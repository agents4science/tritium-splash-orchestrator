"""MLP inner composition: DAG validity, template wiring, condition gates."""

import json
import re

from src.agents.orchestrator import OrchestratorAgent
from src.condition import ConditionEvaluator
from src.config import get_config
from src.inner_loop import (
    COMPOSITION_BUILDERS,
    build_beck_inner_composition,
    build_mlp_inner_composition,
    select_composition,
)

STEP_REF = re.compile(r"\{\{\s*steps\.([a-zA-Z0-9_-]+)\.")
PARAM_REF = re.compile(r"\{\{\s*parameters\.([a-zA-Z0-9_]+)\s*\}\}")


def _mlp(parameters=None):
    return build_mlp_inner_composition("test-flow", parameters or {})


def test_registry_has_exactly_beck_and_mlp():
    assert set(COMPOSITION_BUILDERS) == {"beck", "mlp"}
    assert COMPOSITION_BUILDERS["beck"][0] is build_beck_inner_composition
    assert COMPOSITION_BUILDERS["mlp"][0] is build_mlp_inner_composition


def test_select_composition_precedence(clean_config):
    config = get_config()
    assert config.workflow.composition == "beck"

    name, builder, _ = select_composition({}, config)
    assert (name, builder) == ("beck", build_beck_inner_composition)

    name, builder, _ = select_composition({"composition": "mlp"}, config)
    assert (name, builder) == ("mlp", build_mlp_inner_composition)

    # Unknown names degrade gracefully (LLM-merged constraints must not
    # fail every flow).
    name, builder, _ = select_composition({"composition": "bogus"}, config)
    assert (name, builder) == ("beck", build_beck_inner_composition)


def test_mlp_dag_topologically_sorts(clean_config):
    composition = _mlp()
    ordered = OrchestratorAgent()._topological_sort(composition["steps"])
    assert len(ordered) == len(composition["steps"])
    seen = set()
    for step in ordered:
        for dep in step.get("depends_on", []):
            assert dep in seen, f"{step['id']} ran before its dependency {dep}"
        seen.add(step["id"])


def test_mlp_template_references_target_declared_steps_and_params(clean_config):
    composition = _mlp()
    blob = json.dumps(composition["steps"])
    step_ids = {step["id"] for step in composition["steps"]}
    declared_params = set(composition["parameters"])

    referenced_steps = set(STEP_REF.findall(blob))
    assert referenced_steps <= step_ids, referenced_steps - step_ids

    referenced_params = set(PARAM_REF.findall(blob))
    assert referenced_params <= declared_params, referenced_params - declared_params


def test_mlp_step_references_only_upstream_outputs(clean_config):
    """A step's templates may only reference steps it (transitively) depends on."""
    composition = _mlp()
    deps = {s["id"]: set(s.get("depends_on", [])) for s in composition["steps"]}

    def transitive(step_id):
        out, frontier = set(), set(deps[step_id])
        while frontier:
            current = frontier.pop()
            if current not in out:
                out.add(current)
                frontier |= deps[current]
        return out

    for step in composition["steps"]:
        blob = json.dumps({"inputs": step.get("inputs"), "condition": step.get("condition")})
        for referenced in STEP_REF.findall(blob):
            assert referenced in transitive(step["id"]), (
                f"step {step['id']} references {referenced} without depending on it"
            )


def _conditions_by_id(composition):
    return {s["id"]: s["condition"] for s in composition["steps"] if s.get("condition")}


def test_conditional_steps_have_skip_defaults(clean_config):
    composition = _mlp()
    for step in composition["steps"]:
        if step.get("condition"):
            assert step.get("skip_defaults"), f"{step['id']} has condition but no skip_defaults"


def test_training_condition_semantics(clean_config):
    condition = _conditions_by_id(_mlp())["mace-training"]

    def evaluate(new_labels, model_exists):
        context = {
            "parameters": {},
            "steps": {"dataset-status": {"outputs": {"new_labels": new_labels, "model_exists": model_exists}}},
        }
        result, reason = ConditionEvaluator(context).evaluate(condition)
        assert "failed" not in reason.lower(), reason
        return result

    assert evaluate(new_labels=0, model_exists=True) is False  # steady state: skip retrain
    assert evaluate(new_labels=3, model_exists=True) is True   # new labels: retrain
    assert evaluate(new_labels=0, model_exists=False) is True  # bootstrap: train


def test_al_selection_condition_semantics(clean_config):
    condition = _conditions_by_id(_mlp())["al-selection"]

    def evaluate(fraction, threshold):
        context = {
            "parameters": {"al_uncertainty_threshold": threshold},
            "steps": {"md-production": {"outputs": {"high_uncertainty_fraction": fraction}}},
        }
        result, reason = ConditionEvaluator(context).evaluate(condition)
        assert "failed" not in reason.lower(), reason
        return result

    assert evaluate(0.5, 0.25) is True
    assert evaluate(0.1, 0.25) is False


def test_delta_condition_semantics(clean_config):
    condition = _conditions_by_id(_mlp())["mp2-delta"]

    def evaluate(enabled):
        context = {"parameters": {"enable_delta_learning": enabled}, "steps": {}}
        result, reason = ConditionEvaluator(context).evaluate(condition)
        assert "failed" not in reason.lower(), reason
        return result

    assert evaluate(False) is False
    assert evaluate(True) is True


def test_pure_template_resolving_to_none_yields_none(clean_config):
    """A skipped step's None skip_default must resolve to None, not leak the
    raw template string into pass-through aggregation outputs."""
    orchestrator = OrchestratorAgent()
    context = {
        "parameters": {},
        "steps": {"mace-training": {"outputs": {"model_force_mae": None}}},
    }
    resolved = orchestrator._resolve_templates(
        "{{ steps.mace-training.outputs.model_force_mae }}", context
    )
    assert resolved is None

    # Genuinely missing paths still pass through unchanged (agents guard
    # with their own _resolved() helper).
    missing = orchestrator._resolve_templates("{{ steps.nope.outputs.x }}", context)
    assert missing == "{{ steps.nope.outputs.x }}"

    # Non-None values resolve as before, including falsy ones.
    context["steps"]["mace-training"]["outputs"]["committee_size"] = 0
    assert (
        orchestrator._resolve_templates(
            "{{ steps.mace-training.outputs.committee_size }}", context
        )
        == 0
    )


def test_neutron_multiplier_dropped_when_absent(clean_config):
    def shift_inputs(parameters):
        composition = _mlp(parameters)
        (step,) = [s for s in composition["steps"] if s["id"] == "shift-neutronics"]
        return step["inputs"]

    assert "neutron_multiplier" not in shift_inputs({})
    assert "neutron_multiplier" in shift_inputs({"neutron_multiplier": "Be"})


def test_mlp_parameters_pick_up_workflow_config(clean_config, tmp_path):
    from conftest import write_config

    write_config(
        clean_config,
        "workflow:\n  al_uncertainty_threshold: 0.4\n  enable_delta_learning: true\n",
    )
    composition = _mlp()
    assert composition["parameters"]["al_uncertainty_threshold"]["default"] == 0.4
    assert composition["parameters"]["enable_delta_learning"]["default"] is True

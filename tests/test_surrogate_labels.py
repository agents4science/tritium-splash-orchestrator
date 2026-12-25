"""Results a surrogate supplied must say so, from the backend to the report."""

import json
from unittest.mock import Mock

import pytest

from src.agents.chemistry import ChemistryAgent
from src.agents.evaluator import EvaluatorAgent
from src.agents.neutronics import NeutronicsAgent
from src.backends.globus_chemistry import GlobusChemistryBackend
from src.backends.globus_neutronics import GlobusNeutronicsBackend
from src.campaign import CampaignState
from src.config import get_config
from src.flow_runner import _enforce_result_size
from src.inner_loop import execute_flow_on_stack
from src.report import generate_report, load_campaign
from src.workflows.runner import print_beck_summary

pytestmark = pytest.mark.usefixtures("stub_env")

SECRET_ERROR = "worker failed in /private/worker/path"
REMOTE_ERROR = {"status": "error", "error": SECRET_ERROR, "tbr": 0.0}
OPENMC_OK = {
    "status": "completed",
    "tbr": 1.12,
    "tbr_uncertainty": 0.01,
    "heat_transport_efficiency": 1.02,
    "neutron_leakage": 0.154,
}
MACE_OK = {
    "status": "completed",
    "t2_yield": 0.16,
    "species_distribution": {"T2": 0.16, "TF": 0.62, "T+": 0.1, "T0": 0.12},
    "retention_fraction": 0.6,
    "dft_accuracy": 0.95,
    "dft_uncertainty": 0.02,
    "binding_energies_ev": {"T-F": -4.5},
    "nn_trained": True,
}


def _remote(backend, result):
    """Give a Globus backend an executor that returns ``result``."""
    backend._executor = Mock()
    backend._executor.submit.return_value.result.return_value = result
    return backend


def _neutronics_agent(result):
    agent = NeutronicsAgent()
    agent._backend = _remote(GlobusNeutronicsBackend(endpoint_id="test-endpoint"), result)
    return agent


def _chemistry_agent(result):
    agent = ChemistryAgent()
    agent._backend = _remote(GlobusChemistryBackend(endpoint_id="test-endpoint"), result)
    return agent


async def _transport(agent):
    geometry = await agent.create_geometry("spherical", 100, 50, "FLiBe")
    return await agent.run_transport(geometry["outputs"]["geometry_id"], particles=10)


async def test_openmc_error_is_labelled_surrogate():
    response = await _transport(_neutronics_agent(REMOTE_ERROR))
    metrics = response["metrics"]
    assert metrics["backend"] == "surrogate"
    assert metrics["requested_backend"] == "splash_neutronics"
    assert metrics["surrogate_reason"] == "remote_error"
    assert SECRET_ERROR not in json.dumps(response)


async def test_openmc_success_keeps_its_label():
    metrics = (await _transport(_neutronics_agent(OPENMC_OK)))["metrics"]
    assert metrics["backend"] == "splash_neutronics"
    assert "requested_backend" not in metrics
    assert "surrogate_reason" not in metrics


async def test_label_does_not_stick_to_the_next_result():
    agent = _neutronics_agent(REMOTE_ERROR)
    assert (await _transport(agent))["metrics"]["backend"] == "surrogate"
    _remote(agent._backend, OPENMC_OK)
    assert (await _transport(agent))["metrics"]["backend"] == "splash_neutronics"


@pytest.mark.parametrize(
    ("result", "reason"),
    [
        (REMOTE_ERROR, "remote_error"),
        ({**MACE_OK, "nn_trained": False, "dft_accuracy": 0.89}, "mace_unavailable"),
        (MACE_OK, "mace_not_evaluated"),
    ],
)
async def test_remote_chemistry_says_why_it_is_surrogate(result, reason):
    response = await _chemistry_agent(result).analyze_retention("FLiBe", 900.0)
    metrics = response["metrics"]
    assert metrics["backend"] == "surrogate"
    assert metrics["requested_backend"] == "splash_chemistry"
    assert metrics["surrogate_reason"] == reason
    assert SECRET_ERROR not in json.dumps(response)


async def test_other_chemistry_actions_are_labelled():
    agent = _chemistry_agent(REMOTE_ERROR)
    reaction = await agent.predict_reaction(
        [{"formula": "Be", "concentration": 0.005}, {"formula": "TF", "concentration": 0.5}],
        {"temperature_k": 900.0},
    )
    binding = await agent.compute_binding_energies(["T-F"], "FLiBe", 900.0)
    for response in (reaction, binding):
        assert response["metrics"]["backend"] == "surrogate"
        assert response["metrics"]["requested_backend"] == "splash_chemistry"
        assert response["metrics"]["surrogate_reason"]


async def test_chosen_surrogate_is_not_called_a_substitution():
    for response in (
        await _transport(NeutronicsAgent()),
        await ChemistryAgent().analyze_retention("FLiBe", 900.0),
    ):
        assert response["metrics"]["backend"] == "surrogate"
        assert "requested_backend" not in response["metrics"]
        assert "surrogate_reason" not in response["metrics"]


def _step(backend, outputs, **metrics):
    return {"status": "completed", "outputs": outputs, "metrics": {"backend": backend, **metrics}}


SUBSTITUTED = _step(
    "surrogate",
    {"tbr": 1.1},
    requested_backend="splash_neutronics",
    surrogate_reason="remote_error",
)
STEPS = {"screening-neutronics": {"requested_backend": "splash_neutronics", "reason": "remote_error"}}


async def _flow(step_results):
    stack = Mock(stack_id="s", launch_records=[], flows_executed=0)

    async def execute_composition(**_):
        return {"status": "completed", "step_results": step_results}

    stack.orchestrator.execute_composition = execute_composition
    return await execute_flow_on_stack(stack, {}, {}, config=get_config())


async def test_flow_provenance_lists_substituted_steps():
    flow = await _flow({"screening-neutronics": SUBSTITUTED})
    assert flow["provenance"]["surrogate_steps"] == STEPS

    clean = await _flow({"screening-neutronics": _step("surrogate", {"tbr": 1.1})})
    assert "surrogate_steps" not in clean["provenance"]


async def test_label_survives_a_truncated_flow():
    flow = await _flow({"screening-neutronics": SUBSTITUTED})
    small = _enforce_result_size(flow, max_bytes=1, verbose=False)
    assert "stage_results" not in small
    assert small["provenance"]["surrogate_steps"] == STEPS

    scan = EvaluatorAgent._neutronics_provenance_from_results([small])
    assert scan == {"backends": ["surrogate"], "synthetic": True}


def test_surrogate_chemistry_does_not_taint_real_neutronics():
    scan = EvaluatorAgent._neutronics_provenance_from_results
    chemistry = _step("surrogate", {"t2_yield": 0.2})
    neutronics = _step("openmc", {"tbr": 1.1})
    flow = {"stage_results": {"screening-neutronics": neutronics, "t2-analysis": chemistry}}
    assert scan([flow]) == {"backends": ["openmc"], "synthetic": False}
    assert scan([{"stage_results": {"t2-analysis": chemistry}}]) is None

    custom = {"stage_results": {"my-neutronics": _step("surrogate", {"tbr": 1.1})}}
    assert scan([custom])["synthetic"] is True


def _report(tmp_path, cycles, best):
    """Save a campaign with one result per cycle and read its report back."""
    campaign = CampaignState.create("maximize TBR")
    for provenance in cycles:
        campaign.add_iteration(
            parameters={},
            composition_id="c",
            execution_id="e",
            result={"status": "completed", "outputs": {"tbr": 1.1}, "provenance": provenance},
            analysis={},
        )
    campaign.best_result = campaign.history[best]["result"]
    campaign.best_parameters = {}
    text = generate_report(load_campaign(campaign.save(tmp_path)))
    progress, _, winner = text.partition("BEST RESULT")
    return campaign.get_summary(), progress, winner


def test_report_and_summary_name_the_substituted_step(tmp_path, capsys):
    summary, progress, winner = _report(tmp_path, [{"surrogate_steps": STEPS}], best=0)
    assert summary["best_surrogate_steps"] == STEPS
    print_beck_summary({"summary": summary})
    for text in (progress, winner, capsys.readouterr().out):
        assert "SURROGATE" in text
        assert "screening-neutronics" in text


def test_report_separates_a_clean_winner_from_a_substituted_cycle(tmp_path, capsys):
    summary, progress, winner = _report(tmp_path, [{"surrogate_steps": STEPS}, {}], best=1)
    assert "SURROGATE" in progress
    assert "SURROGATE" not in winner
    assert "best_surrogate_steps" not in summary
    print_beck_summary({"summary": summary})
    assert "SURROGATE" not in capsys.readouterr().out


def test_report_is_quiet_for_older_records(tmp_path):
    summary, progress, winner = _report(tmp_path, [{}], best=0)
    assert "best_surrogate_steps" not in summary
    assert "SURROGATE" not in progress + winner

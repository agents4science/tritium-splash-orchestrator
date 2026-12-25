"""Shared inner-flow executor for candidate evaluations.

Two inner-loop compositions are available, selected via the ``composition``
constraint (CLI: ``--inner-composition``, config: ``workflow.composition``):

- ``beck``: the original heuristic/surrogate flow (regression/fallback path)
- ``mlp``: the collaborator-code pipeline — MACE fine-tuning from pretrained
  foundation models, MD transport (LAMMPS/openMM), SHIFT-table neutronics,
  committee-based active learning across campaign cycles, optional MP2 delta

Flows execute on a stack of topical Academy agents
({orchestrator, data, neutronics, chemistry, quantum}). The stack can be
launched per-flow (:func:`execute_inner_flow`, one-shot paths) or reused
across flows and cycles by the pooled flow runner
(:func:`launch_inner_stack` + :func:`execute_flow_on_stack`) so backends and
loaded models stay warm.
"""

from __future__ import annotations

import json
import time
import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .agents.chemistry import ChemistryAgent
from .agents.data import DataAgent
from .agents.neutronics import NeutronicsAgent
from .agents.orchestrator import OrchestratorAgent
from .agents.quantum import QuantumAgent
from .config import SplashConfig, get_config
from .runtime import AcademyRuntimeFactory
from .telemetry import wrap_handle


def build_beck_inner_composition(flow_id: str, parameters: dict[str, Any]) -> dict[str, Any]:
    """Build the topical-agent Beck inner-loop composition."""

    composition = {
        "version": "1.0.0",
        "id": f"beck-inner-flow-{flow_id}",
        "name": "Beck Candidate Inner Flow",
        "description": "Candidate topical-agent flow for tritium breeding evaluation",
        "parameters": {
            "molten_salt": {"type": "string", "default": parameters.get("molten_salt", "FLiBe")},
            "temperature_k": {"type": "number", "default": parameters.get("temperature_k", 850)},
            "li6_enrichment": {
                "type": "number",
                "default": parameters.get("li6_enrichment", 0.3),
            },
            "blanket_thickness_cm": {
                "type": "number",
                "default": parameters.get("blanket_thickness_cm", 50),
            },
            "be_concentration": {
                "type": "number",
                "default": parameters.get("be_concentration", 0.005),
            },
            "neutron_multiplier": {
                "type": "string",
                "default": parameters.get("neutron_multiplier"),
            },
            "dft_accuracy_threshold": {
                "type": "number",
                "default": parameters.get("dft_accuracy_threshold", 0.95),
            },
            "max_clusters": {"type": "integer", "default": parameters.get("max_clusters", 5)},
        },
        "steps": [
            {
                "id": "mstdb-query",
                "name": "Query Candidate Salts",
                "service": "data",
                "action": "query_materials",
                "inputs": {
                    "constraints": {
                        "phase": "molten salt",
                        "min_lithium_density": 0.2,
                    }
                },
                "timeout_seconds": 60,
            },
            {
                "id": "geometry-setup",
                "name": "Create Blanket Geometry",
                "service": "neutronics",
                "action": "create_geometry",
                "depends_on": ["mstdb-query"],
                "inputs": {
                    "geometry_type": "cylindrical_blanket",
                    "inner_radius_cm": 100,
                    "thickness_cm": "{{ parameters.blanket_thickness_cm }}",
                    "material": "{{ parameters.molten_salt }}",
                },
                "timeout_seconds": 120,
            },
            {
                "id": "screening-neutronics",
                "name": "Initial Neutronics Screening",
                "service": "neutronics",
                "action": "run_transport",
                "depends_on": ["geometry-setup"],
                "inputs": {
                    "geometry_id": "{{ steps.geometry-setup.outputs.geometry_id }}",
                    "source_energy_mev": 14.1,
                    "particles": 100000,
                    "tallies": ["tritium_production", "heat_deposition", "neutron_flux"],
                    "li6_enrichment": "{{ parameters.li6_enrichment }}",
                    "temperature_k": "{{ parameters.temperature_k }}",
                    "neutron_multiplier": "{{ parameters.neutron_multiplier }}",
                },
                "timeout_seconds": 600,
            },
            {
                "id": "chemistry-retention",
                "name": "Analyze Tritium Retention",
                "service": "chemistry",
                "action": "analyze_retention",
                "depends_on": ["screening-neutronics"],
                "inputs": {
                    "material": "{{ parameters.molten_salt }}",
                    "temperature_k": "{{ parameters.temperature_k }}",
                    "screening_results": "{{ steps.screening-neutronics.outputs }}",
                },
                "timeout_seconds": 300,
            },
            {
                "id": "quantum-selection",
                "name": "Select Quantum Clusters",
                "service": "quantum",
                "action": "select_clusters",
                "depends_on": ["chemistry-retention"],
                "condition": (
                    "{{ steps.chemistry-retention.outputs.accuracy }} "
                    "< {{ parameters.dft_accuracy_threshold }}"
                ),
                "skip_defaults": {
                    "clusters": [],
                    "cluster_count": 0,
                    "skipped": True,
                },
                "inputs": {
                    "material": "{{ parameters.molten_salt }}",
                    "max_clusters": "{{ parameters.max_clusters }}",
                    "selection_criteria": "energy_variance",
                },
                "timeout_seconds": 300,
            },
            {
                "id": "energy-corrections",
                "name": "Aggregate Quantum Corrections",
                "service": "quantum",
                "action": "compute_energy_corrections",
                "depends_on": ["quantum-selection"],
                "inputs": {
                    "vqe_results": [],
                    "aggregation": "weighted_average",
                },
                "timeout_seconds": 300,
            },
            {
                "id": "t2-analysis",
                "name": "Analyze Tritium Species",
                "service": "chemistry",
                "action": "analyze_retention",
                "depends_on": ["chemistry-retention", "energy-corrections"],
                "inputs": {
                    "material": "{{ parameters.molten_salt }}",
                    "temperature_k": "{{ parameters.temperature_k }}",
                    "screening_results": "{{ steps.screening-neutronics.outputs }}",
                },
                "timeout_seconds": 300,
            },
            {
                "id": "additive-analysis",
                "name": "Evaluate Additive Materials",
                "service": "chemistry",
                "action": "predict_reaction",
                "depends_on": ["t2-analysis"],
                "condition": "{{ steps.t2-analysis.outputs.t2_yield }} < 0.85",
                "skip_defaults": {
                    "products": [],
                    "additive_applied": False,
                },
                "inputs": {
                    "reactants": [
                        {"formula": "TF", "concentration": 0.5},
                        {"formula": "Be", "concentration": "{{ parameters.be_concentration }}"},
                    ],
                    "conditions": {
                        "temperature_k": "{{ parameters.temperature_k }}",
                        "pressure_pa": 101325,
                    },
                },
                "timeout_seconds": 300,
            },
            {
                "id": "final-aggregation",
                "name": "Aggregate Final Results",
                "service": "orchestrator",
                "action": "aggregate_results",
                "depends_on": [
                    "screening-neutronics",
                    "t2-analysis",
                    "energy-corrections",
                    "additive-analysis",
                ],
                "inputs": {
                    "tritium_produced": "{{ steps.screening-neutronics.outputs.tbr }}",
                    "tritium_retained": "{{ steps.t2-analysis.outputs.retention_fraction }}",
                    "heat_transport_efficiency": (
                        "{{ steps.screening-neutronics.outputs.heat_transport_efficiency }}"
                    ),
                    "neutron_leakage": "{{ steps.screening-neutronics.outputs.neutron_leakage }}",
                    "t2_yield": "{{ steps.t2-analysis.outputs.t2_yield }}",
                    "quantum_correction": (
                        "{{ steps.energy-corrections.outputs.average_correction_kcal_mol }}"
                    ),
                    "formula": "tbr = tritium_produced",
                },
                "timeout_seconds": 60,
            },
        ],
    }
    if parameters.get("neutron_multiplier") is None:
        for step in composition["steps"]:
            if step["id"] == "screening-neutronics":
                step["inputs"].pop("neutron_multiplier", None)
                break
    return composition


def build_mlp_inner_composition(flow_id: str, parameters: dict[str, Any]) -> dict[str, Any]:
    """Build the collaborator-code MLP inner-loop composition.

    DAG (``*`` = conditional with skip_defaults)::

        salt-properties ──────────────► md-production ──► retention-crosscheck
        dataset-status ─► mace-training* ─┘   │  └► al-selection*
        geometry-setup ─► shift-neutronics    │
        mace-training ──► mp2-delta*          ▼
        (all) ──────────────────────► final-aggregation

    Active learning iterates across outer campaign cycles: md-production
    flags uncertain frames → al-selection queues them (pending dataset) →
    next cycle's dataset-status DFT-labels them → conditional retrain.
    """
    config = get_config()
    composition = {
        "version": "1.0.0",
        "id": f"mlp-inner-flow-{flow_id}",
        "name": "MLP Candidate Inner Flow",
        "description": (
            "Collaborator-code pipeline: SHIFT neutronics, MACE fine-tuning with "
            "committee active learning, MD tritium transport, optional MP2 delta"
        ),
        "parameters": {
            "molten_salt": {"type": "string", "default": parameters.get("molten_salt", "FLiBe")},
            "temperature_k": {"type": "number", "default": parameters.get("temperature_k", 900)},
            "li6_enrichment": {
                "type": "number",
                "default": parameters.get("li6_enrichment", 0.3),
            },
            "blanket_thickness_cm": {
                "type": "number",
                "default": parameters.get("blanket_thickness_cm", 50),
            },
            "neutron_multiplier": {
                "type": "string",
                "default": parameters.get("neutron_multiplier"),
            },
            "n_md_steps": {"type": "integer", "default": parameters.get("n_md_steps", 10000)},
            "al_uncertainty_threshold": {
                "type": "number",
                "default": parameters.get(
                    "al_uncertainty_threshold", config.workflow.al_uncertainty_threshold
                ),
            },
            "enable_delta_learning": {
                "type": "boolean",
                "default": parameters.get(
                    "enable_delta_learning", config.workflow.enable_delta_learning
                ),
            },
            "n_committee": {"type": "integer", "default": parameters.get("n_committee", 3)},
            "dataset_tag": {
                "type": "string",
                "default": parameters.get("dataset_tag", "tritium-flibe"),
            },
            "base_model_path": {
                "type": "string",
                "default": parameters.get("base_model_path"),
            },
        },
        "steps": [
            {
                "id": "salt-properties",
                "name": "Local Salt Property Lookup",
                "service": "data",
                "action": "get_material_properties",
                "inputs": {"material_id": "{{ parameters.molten_salt }}"},
                "timeout_seconds": 60,
            },
            {
                "id": "dataset-status",
                "name": "Label Pending AL Configs / Dataset Status",
                "service": "chemistry",
                "action": "generate_training_data",
                "inputs": {
                    "dataset_tag": "{{ parameters.dataset_tag }}",
                    "material": "{{ parameters.molten_salt }}",
                    "temperature_k": "{{ parameters.temperature_k }}",
                },
                "timeout_seconds": 3600,
            },
            {
                "id": "mace-training",
                "name": "Fine-tune MACE Committee",
                "service": "chemistry",
                "action": "train_potential",
                "depends_on": ["dataset-status"],
                "condition": (
                    "{{ steps.dataset-status.outputs.new_labels }} > 0 or "
                    "{{ steps.dataset-status.outputs.model_exists }} == False"
                ),
                "skip_defaults": {
                    "model_manifests": [],
                    "trained": False,
                    "model_force_mae": None,
                    "committee_size": 0,
                },
                "inputs": {
                    "dataset_manifest": "{{ steps.dataset-status.outputs.dataset_manifest }}",
                    "dataset_tag": "{{ parameters.dataset_tag }}",
                    "n_committee": "{{ parameters.n_committee }}",
                    "base_model_path": "{{ parameters.base_model_path }}",
                },
                "timeout_seconds": 14400,
            },
            {
                "id": "md-production",
                "name": "Production MD Tritium Transport",
                "service": "chemistry",
                "action": "run_md",
                "depends_on": ["mace-training", "salt-properties"],
                "inputs": {
                    "model_manifests": "{{ steps.mace-training.outputs.model_manifests }}",
                    "fallback_model_manifests": (
                        "{{ steps.dataset-status.outputs.model_manifests }}"
                    ),
                    "material": "{{ parameters.molten_salt }}",
                    "temperature_k": "{{ parameters.temperature_k }}",
                    "n_steps": "{{ parameters.n_md_steps }}",
                    "uncertainty_threshold": "{{ parameters.al_uncertainty_threshold }}",
                },
                "timeout_seconds": 14400,
            },
            {
                "id": "al-selection",
                "name": "Queue Active-Learning Configs",
                "service": "chemistry",
                "action": "select_active_learning_configs",
                "depends_on": ["md-production"],
                "condition": (
                    "{{ steps.md-production.outputs.high_uncertainty_fraction }} > "
                    "{{ parameters.al_uncertainty_threshold }}"
                ),
                "skip_defaults": {
                    "n_selected": 0,
                    "selected": False,
                    "pending_manifest": None,
                },
                "inputs": {
                    "uncertain_configs": "{{ steps.md-production.outputs.uncertain_configs }}",
                    "dataset_tag": "{{ parameters.dataset_tag }}",
                },
                "timeout_seconds": 120,
            },
            {
                "id": "geometry-setup",
                "name": "Create Blanket Geometry",
                "service": "neutronics",
                "action": "create_geometry",
                "inputs": {
                    "geometry_type": "cylindrical_blanket",
                    "inner_radius_cm": 100,
                    "thickness_cm": "{{ parameters.blanket_thickness_cm }}",
                    "material": "{{ parameters.molten_salt }}",
                },
                "timeout_seconds": 120,
            },
            {
                "id": "shift-neutronics",
                "name": "SHIFT-Table Neutronics",
                "service": "neutronics",
                "action": "run_transport",
                "depends_on": ["geometry-setup"],
                "inputs": {
                    "geometry_id": "{{ steps.geometry-setup.outputs.geometry_id }}",
                    "source_energy_mev": 14.1,
                    "particles": 100000,
                    "tallies": ["tritium_production", "heat_deposition", "neutron_flux"],
                    "li6_enrichment": "{{ parameters.li6_enrichment }}",
                    "temperature_k": "{{ parameters.temperature_k }}",
                    "neutron_multiplier": "{{ parameters.neutron_multiplier }}",
                },
                "timeout_seconds": 600,
            },
            {
                "id": "retention-crosscheck",
                "name": "Retention Sanity Crosscheck",
                "service": "chemistry",
                "action": "analyze_retention",
                "depends_on": ["shift-neutronics", "md-production"],
                "inputs": {
                    "material": "{{ parameters.molten_salt }}",
                    "temperature_k": "{{ parameters.temperature_k }}",
                    "screening_results": "{{ steps.shift-neutronics.outputs }}",
                },
                "timeout_seconds": 300,
            },
            {
                "id": "mp2-delta",
                "name": "MP2 Delta-Learning Corrections",
                "service": "quantum",
                "action": "compute_delta_corrections",
                "depends_on": ["mace-training"],
                "condition": "{{ parameters.enable_delta_learning }} == True",
                "skip_defaults": {
                    "delta_applied": False,
                    "average_correction_ev": 0,
                    "n_clusters": 0,
                },
                "inputs": {
                    "material": "{{ parameters.molten_salt }}",
                    "method": "mp2",
                },
                "timeout_seconds": 3600,
            },
            {
                "id": "final-aggregation",
                "name": "Aggregate Final Results",
                "service": "orchestrator",
                "action": "aggregate_results",
                "depends_on": [
                    "shift-neutronics",
                    "md-production",
                    "al-selection",
                    "retention-crosscheck",
                    "mp2-delta",
                ],
                # No formula → pass-through aggregation of all inputs.
                "inputs": {
                    "tbr": "{{ steps.shift-neutronics.outputs.tbr }}",
                    "heat_transport_efficiency": (
                        "{{ steps.shift-neutronics.outputs.heat_transport_efficiency }}"
                    ),
                    "neutron_leakage": "{{ steps.shift-neutronics.outputs.neutron_leakage }}",
                    "tritium_diffusivity_cm2_s": (
                        "{{ steps.md-production.outputs.tritium_diffusivity_cm2_s }}"
                    ),
                    "retention_fraction": (
                        "{{ steps.md-production.outputs.retention_fraction }}"
                    ),
                    "t2_yield": "{{ steps.md-production.outputs.t2_yield }}",
                    "high_uncertainty_fraction": (
                        "{{ steps.md-production.outputs.high_uncertainty_fraction }}"
                    ),
                    "model_force_mae": "{{ steps.mace-training.outputs.model_force_mae }}",
                    "dataset_version": "{{ steps.dataset-status.outputs.dataset_version }}",
                    "n_al_selected": "{{ steps.al-selection.outputs.n_selected }}",
                    "retention_crosscheck": (
                        "{{ steps.retention-crosscheck.outputs.retention_fraction }}"
                    ),
                    "delta_correction_ev": (
                        "{{ steps.mp2-delta.outputs.average_correction_ev }}"
                    ),
                },
                "timeout_seconds": 60,
            },
        ],
    }
    if parameters.get("neutron_multiplier") is None:
        for step in composition["steps"]:
            if step["id"] == "shift-neutronics":
                step["inputs"].pop("neutron_multiplier", None)
                break
    return composition


def _normalise_outputs(execution_result: dict[str, Any]) -> dict[str, Any]:
    steps = execution_result.get("step_results", {})
    final = steps.get("final-aggregation", {}).get("outputs", {})
    screening = steps.get("screening-neutronics", {}).get("outputs", {})
    chemistry = steps.get("t2-analysis", {}).get("outputs", {})
    quantum = steps.get("energy-corrections", {}).get("outputs", {})
    additives = steps.get("additive-analysis", {}).get("outputs", {})

    return {
        "tbr": final.get("tbr", screening.get("tbr", 0)),
        "heat_transport_efficiency": final.get(
            "heat_transport_efficiency",
            screening.get("heat_transport_efficiency", 0),
        ),
        "neutron_leakage": final.get("neutron_leakage", screening.get("neutron_leakage", 1)),
        "t2_yield": additives.get("t2_yield", chemistry.get("t2_yield", 0)),
        "dft_accuracy": chemistry.get("accuracy", 0),
        "quantum_correction_kcal_mol": quantum.get("average_correction_kcal_mol", 0),
        "additive_applied": additives.get("additive_applied", False),
    }


def _normalise_mlp_outputs(execution_result: dict[str, Any]) -> dict[str, Any]:
    steps = execution_result.get("step_results", {})
    final = steps.get("final-aggregation", {}).get("outputs", {})
    neutronics = steps.get("shift-neutronics", {}).get("outputs", {})
    md = steps.get("md-production", {}).get("outputs", {})
    training = steps.get("mace-training", {}).get("outputs", {})
    dataset = steps.get("dataset-status", {}).get("outputs", {})

    return {
        "tbr": final.get("tbr", neutronics.get("tbr", 0)),
        "heat_transport_efficiency": final.get(
            "heat_transport_efficiency",
            neutronics.get("heat_transport_efficiency", 0),
        ),
        "neutron_leakage": final.get("neutron_leakage", neutronics.get("neutron_leakage", 1)),
        "t2_yield": final.get("t2_yield", md.get("t2_yield", 0)),
        "tritium_diffusivity_cm2_s": final.get(
            "tritium_diffusivity_cm2_s", md.get("tritium_diffusivity_cm2_s", 0)
        ),
        "retention_fraction": final.get(
            "retention_fraction", md.get("retention_fraction", 0)
        ),
        "high_uncertainty_fraction": final.get(
            "high_uncertainty_fraction", md.get("high_uncertainty_fraction", 0)
        ),
        "model_force_mae": final.get("model_force_mae") or training.get("model_force_mae") or 0,
        "dataset_version": final.get("dataset_version", dataset.get("dataset_version", 0)),
        "n_al_selected": final.get("n_al_selected", 0),
        "delta_correction_ev": final.get("delta_correction_ev", 0),
    }


#: Inner-loop composition registry: name → (builder, output normaliser).
COMPOSITION_BUILDERS: dict[str, tuple[Any, Any]] = {
    "beck": (build_beck_inner_composition, _normalise_outputs),
    "mlp": (build_mlp_inner_composition, _normalise_mlp_outputs),
}


def select_composition(
    merged_parameters: dict[str, Any],
    config: SplashConfig,
) -> tuple[str, Any, Any]:
    """Resolve the inner-loop composition (warn + fall back on bad values).

    The coordinator merges LLM-suggested parameters into constraints between
    cycles, so an unknown composition name must degrade gracefully rather
    than fail every flow.
    """
    name = str(
        merged_parameters.get("composition") or config.workflow.composition or "beck"
    ).lower()
    if name not in COMPOSITION_BUILDERS:
        print(f"[InnerLoop] WARNING: unknown composition {name!r}, falling back to 'beck'")
        name = "beck"
    builder, normaliser = COMPOSITION_BUILDERS[name]
    return name, builder, normaliser


# ---------------------------------------------------------------------------
# Agent stacks (per-flow or persistent/pooled)
# ---------------------------------------------------------------------------


@dataclass
class InnerAgentStack:
    """A launched set of topical agents that can execute inner flows."""

    stack_id: str
    orchestrator: Any
    handles: dict[str, Any]
    launch_records: list = field(default_factory=list)
    flows_executed: int = 0


async def launch_inner_stack(
    runtime: AcademyRuntimeFactory,
    manager: Any,
    stack_id: str = "stack-0",
) -> InnerAgentStack:
    """Launch one stack of topical agents and wire them to an orchestrator."""
    from academy.handle import Handle

    records_before = len(runtime.launch_records)

    raw_orchestrator = await runtime.launch_agent(manager, "orchestrator", OrchestratorAgent)
    # Handles from manager.launch resolve their exchange from the ambient
    # task context. Persistent stacks are driven from many contexts (flows
    # run inside ExpGenerationAgent actions across cycles), so pin the
    # orchestrator handle to this stack's exchange client explicitly.
    orchestrator = wrap_handle(
        Handle(
            raw_orchestrator.agent_id,
            exchange=manager.exchange_client,
            ignore_context=True,
        ),
        "orchestrator",
    )
    data = wrap_handle(await runtime.launch_agent(manager, "data", DataAgent), "data")
    neutronics = wrap_handle(
        await runtime.launch_agent(manager, "neutronics", NeutronicsAgent),
        "neutronics",
    )
    chemistry = wrap_handle(
        await runtime.launch_agent(manager, "chemistry", ChemistryAgent),
        "chemistry",
    )
    quantum = wrap_handle(
        await runtime.launch_agent(manager, "quantum", QuantumAgent),
        "quantum",
    )

    await orchestrator.register_service("data", data)
    await orchestrator.register_service("neutronics", neutronics)
    await orchestrator.register_service("chemistry", chemistry)
    await orchestrator.register_service("quantum", quantum)

    exchange = runtime.config.exchange
    if exchange.type != "local":
        await orchestrator.set_discovery_config(
            exchange_type=exchange.type,
            host=exchange.host,
            port=exchange.port,
            url=exchange.url,
            auth=exchange.auth,
        )

    return InnerAgentStack(
        stack_id=stack_id,
        orchestrator=orchestrator,
        handles={
            "orchestrator": orchestrator,
            "data": data,
            "neutronics": neutronics,
            "chemistry": chemistry,
            "quantum": quantum,
        },
        launch_records=[
            {**record.__dict__, "stack_id": stack_id}
            for record in runtime.launch_records[records_before:]
        ],
    )


async def execute_flow_on_stack(
    stack: InnerAgentStack,
    parameters: dict[str, Any],
    objectives: dict[str, Any],
    constraints: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    config: SplashConfig | None = None,
) -> dict[str, Any]:
    """Execute one candidate flow on an (optionally persistent) agent stack."""
    started = time.time()
    constraints = constraints or {}
    metadata = metadata or {}
    flow_id = metadata.get("flow_id") or str(uuid.uuid4())
    merged_parameters = {**constraints, **parameters}
    config = config or get_config()

    composition_name, builder, normaliser = select_composition(merged_parameters, config)
    composition = builder(flow_id, merged_parameters)

    base = {
        "flow_id": flow_id,
        "cycle": metadata.get("cycle_number", 1),
        "parameters": merged_parameters,
        "objectives": objectives,
        "provenance": {
            "runner": metadata.get("runner", "local_academy"),
            "flow_id": flow_id,
            "composition": composition_name,
            "stack_id": stack.stack_id,
            "metadata": metadata,
            "agents": stack.launch_records,
        },
    }

    try:
        execution = await stack.orchestrator.execute_composition(
            composition=composition,
            parameters=merged_parameters,
        )
        stack.flows_executed += 1
        status = "completed" if execution.get("status") == "completed" else "error"
        # The exchange can drop both execution and stage_results for large flows.
        # Keep just the source labels alongside the surviving output values.
        steps = execution.get("step_results") or {}
        substitutions = {}
        for step_id, step in steps.items():
            metrics = step.get("metrics") or {}
            if metrics.get("surrogate_reason") and metrics.get("requested_backend"):
                substitutions[step_id] = {
                    "requested_backend": metrics["requested_backend"],
                    "reason": metrics["surrogate_reason"],
                }
        if substitutions:
            base["provenance"]["surrogate_steps"] = substitutions
        return {
            **base,
            "status": status,
            "stage_results": steps,
            "outputs": normaliser(execution),
            "execution": execution,
            "errors": [execution.get("error")] if execution.get("error") else [],
            "timing": {"duration_s": round(time.time() - started, 3)},
        }
    except Exception as exc:
        return {
            **base,
            "status": "error",
            "stage_results": {},
            "outputs": {},
            "errors": [str(exc)],
            "error": str(exc),
            "timing": {"duration_s": round(time.time() - started, 3)},
        }


async def execute_inner_flow(
    parameters: dict[str, Any],
    objectives: dict[str, Any],
    constraints: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    config: SplashConfig | None = None,
) -> dict[str, Any]:
    """Execute a single candidate flow with a fresh per-flow agent stack.

    One-shot path (subprocess/remote jobs, direct composition runs). Campaign
    runs go through the pooled runner, which reuses persistent stacks via
    launch_inner_stack/execute_flow_on_stack.
    """
    started = time.time()
    metadata = metadata or {}
    flow_id = metadata.get("flow_id") or str(uuid.uuid4())
    config = deepcopy(config or get_config())
    runtime = AcademyRuntimeFactory(config=config)

    try:
        async with await runtime.create_manager() as manager:
            stack = await launch_inner_stack(runtime, manager, stack_id=f"flow-{flow_id[:8]}")
            return await execute_flow_on_stack(
                stack=stack,
                parameters=parameters,
                objectives=objectives,
                constraints=constraints,
                metadata={**metadata, "flow_id": flow_id},
                config=config,
            )
    except Exception as exc:
        return {
            "status": "error",
            "flow_id": flow_id,
            "cycle": metadata.get("cycle_number", 1),
            "parameters": {**(constraints or {}), **parameters},
            "objectives": objectives,
            "stage_results": {},
            "outputs": {},
            "errors": [str(exc)],
            "error": str(exc),
            "timing": {"duration_s": round(time.time() - started, 3)},
            "provenance": {
                "runner": metadata.get("runner", "local_academy"),
                "flow_id": flow_id,
                "metadata": metadata,
                "agents": [record.__dict__ for record in runtime.launch_records],
            },
        }


async def execute_inner_flow_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return await execute_inner_flow(
        parameters=payload.get("parameters", {}),
        objectives=payload.get("objectives", {}),
        constraints=payload.get("constraints", {}),
        metadata=payload.get("metadata", {}),
    )


async def execute_inner_flow_json(payload_json: str) -> dict[str, Any]:
    return await execute_inner_flow_payload(json.loads(payload_json))


def inner_flow_cli(payload_json: str) -> int:
    import asyncio

    result = asyncio.run(execute_inner_flow_json(payload_json))
    print(json.dumps(result, default=str))
    return 0 if result.get("status") == "completed" else 1


def load_inner_payload_from_file(path: str | Path) -> dict[str, Any]:
    with open(path) as f:
        return json.load(f)

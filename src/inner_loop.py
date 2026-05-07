"""Shared inner-flow executor for candidate Beck evaluations."""

from __future__ import annotations

import json
import time
import uuid
from copy import deepcopy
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


async def execute_inner_flow(
    parameters: dict[str, Any],
    objectives: dict[str, Any],
    constraints: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    config: SplashConfig | None = None,
) -> dict[str, Any]:
    """Execute a single candidate flow through the topical Academy agents."""

    started = time.time()
    constraints = constraints or {}
    metadata = metadata or {}
    flow_id = metadata.get("flow_id") or str(uuid.uuid4())
    merged_parameters = {**constraints, **parameters}
    config = deepcopy(config or get_config())

    composition = build_beck_inner_composition(flow_id, merged_parameters)
    runtime = AcademyRuntimeFactory(config=config)

    try:
        async with await runtime.create_manager() as manager:
            orchestrator = wrap_handle(
                await runtime.launch_agent(manager, "orchestrator", OrchestratorAgent),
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

            exchange = config.exchange
            if exchange.type != "local":
                await orchestrator.set_discovery_config(
                    exchange_type=exchange.type,
                    host=exchange.host,
                    port=exchange.port,
                    url=exchange.url,
                    auth=exchange.auth,
                )

            execution = await orchestrator.execute_composition(
                composition=composition,
                parameters=merged_parameters,
            )

        status = "completed" if execution.get("status") == "completed" else "error"
        return {
            "status": status,
            "flow_id": flow_id,
            "cycle": metadata.get("cycle_number", 1),
            "parameters": merged_parameters,
            "objectives": objectives,
            "stage_results": execution.get("step_results", {}),
            "outputs": _normalise_outputs(execution),
            "execution": execution,
            "errors": [execution.get("error")] if execution.get("error") else [],
            "timing": {"duration_s": round(time.time() - started, 3)},
            "provenance": {
                "runner": metadata.get("runner", "local_academy"),
                "flow_id": flow_id,
                "metadata": metadata,
                "agents": [record.__dict__ for record in runtime.launch_records],
            },
        }
    except Exception as exc:
        return {
            "status": "error",
            "flow_id": flow_id,
            "cycle": metadata.get("cycle_number", 1),
            "parameters": merged_parameters,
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

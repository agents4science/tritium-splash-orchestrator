"""Workflow runner for executing Splash compositions using Academy agents."""

import json
from pathlib import Path
from typing import Any

from academy.exchange import LocalExchangeFactory
from academy.manager import Manager

from ..agents import ChemistryAgent, NeutronicsAgent, OrchestratorAgent


async def run_composition(
    composition: dict,
    parameters: dict | None = None,
) -> dict:
    """Execute a workflow composition using Academy agents.

    Sets up the agent infrastructure, launches WG service agents,
    registers them with the orchestrator, and executes the composition.

    Args:
        composition: Workflow composition dict conforming to composition.schema.json
        parameters: Optional runtime parameter overrides

    Returns:
        Execution result with step outputs and provenance

    Example:
        >>> import asyncio
        >>> from workflows import run_composition
        >>>
        >>> composition = {
        ...     "version": "1.0.0",
        ...     "id": "test-123",
        ...     "name": "Simple Test",
        ...     "steps": [...]
        ... }
        >>> result = asyncio.run(run_composition(composition))
    """
    print("\n" + "=" * 60)
    print("SPLASH WORKFLOW EXECUTION")
    print("=" * 60)
    print(f"Composition: {composition.get('name', 'unnamed')}")
    print(f"Version: {composition.get('version', 'unknown')}")
    print("=" * 60 + "\n")

    # Create Academy manager with local exchange (for development)
    async with await Manager.from_exchange_factory(
        factory=LocalExchangeFactory(),
    ) as manager:
        # Launch the orchestrator (hub)
        print("[Runner] Launching Orchestrator agent...")
        orchestrator = await manager.launch(OrchestratorAgent)

        # Launch WG service agents (spokes)
        print("[Runner] Launching Neutronics agent...")
        neutronics = await manager.launch(NeutronicsAgent)

        print("[Runner] Launching Chemistry agent...")
        chemistry = await manager.launch(ChemistryAgent)

        # Register services with orchestrator
        print("[Runner] Registering services with orchestrator...")
        await orchestrator.register_service("neutronics", neutronics)
        await orchestrator.register_service("chemistry", chemistry)

        # Check health of all services
        print("\n[Runner] Health check...")
        orch_health = await orchestrator.health()
        print(f"  Orchestrator: {orch_health['status']}")
        print(f"  Registered services: {orch_health['registered_services']}")

        # Execute the composition
        print("\n[Runner] Executing composition...\n")
        result = await orchestrator.execute_composition(
            composition=composition,
            parameters=parameters,
        )

        return result


async def run_composition_file(
    composition_path: str | Path,
    parameters: dict | None = None,
) -> dict:
    """Execute a workflow composition from a JSON file.

    Args:
        composition_path: Path to composition JSON file
        parameters: Optional runtime parameter overrides

    Returns:
        Execution result with step outputs and provenance
    """
    path = Path(composition_path)

    if not path.exists():
        raise FileNotFoundError(f"Composition file not found: {path}")

    print(f"[Runner] Loading composition from: {path}")

    with open(path) as f:
        composition = json.load(f)

    return await run_composition(composition, parameters)


def print_execution_summary(result: dict) -> None:
    """Print a human-readable summary of execution results.

    Args:
        result: Execution result from run_composition
    """
    print("\n" + "=" * 60)
    print("EXECUTION SUMMARY")
    print("=" * 60)

    print(f"\nExecution ID: {result.get('execution_id', 'unknown')[:8]}...")
    print(f"Status: {result.get('status', 'unknown').upper()}")

    if "started_at" in result:
        print(f"Started: {result['started_at']}")
    if "completed_at" in result:
        print(f"Completed: {result['completed_at']}")

    if result.get("error"):
        print(f"\nError: {result['error']}")

    step_results = result.get("step_results", {})
    if step_results:
        print(f"\nStep Results ({len(step_results)} steps):")
        print("-" * 40)

        for step_id, step_result in step_results.items():
            status = step_result.get("status", "unknown")
            status_icon = "✓" if status == "completed" else "✗"
            print(f"\n  {status_icon} {step_id}: {status}")

            outputs = step_result.get("outputs", {})
            if outputs:
                for key, value in outputs.items():
                    if isinstance(value, float):
                        print(f"      {key}: {value:.4f}")
                    else:
                        print(f"      {key}: {value}")

    # Final TBR result if available
    tbr_step = step_results.get("tbr-calculation", {})
    tbr_outputs = tbr_step.get("outputs", {})
    if "tbr" in tbr_outputs:
        print("\n" + "=" * 60)
        print(f"TRITIUM BREEDING RATIO: {tbr_outputs['tbr']:.4f}")
        if tbr_outputs["tbr"] > 1.0:
            print("Status: SELF-SUFFICIENT (TBR > 1.0)")
        else:
            print("Status: NOT SELF-SUFFICIENT (TBR < 1.0)")
        print("=" * 60)

    print()

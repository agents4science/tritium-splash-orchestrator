"""Workflow runner for executing Splash compositions using Academy agents."""

import json
from pathlib import Path
from typing import Any

from academy.exchange import LocalExchangeFactory
from academy.manager import Manager

from ..agents import (
    ChemistryAgent,
    DataAgent,
    DirectorAgent,
    NeutronicsAgent,
    OrchestratorAgent,
    QuantumAgent,
)
from ..telemetry import trace_workflow, wrap_handle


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
        # Wrap entire workflow in a parent trace span
        async with trace_workflow(
            f"workflow.{composition.get('name', 'unnamed')}",
            {
                "composition.id": composition.get("id", "unknown"),
                "composition.version": composition.get("version", "unknown"),
            },
        ):
            # Launch the orchestrator (hub)
            print("[Runner] Launching Orchestrator agent...")
            orchestrator = wrap_handle(await manager.launch(OrchestratorAgent), "orchestrator")

            # Launch WG service agents (spokes)
            print("[Runner] Launching Neutronics agent...")
            neutronics = wrap_handle(await manager.launch(NeutronicsAgent), "neutronics")

            print("[Runner] Launching Chemistry agent...")
            chemistry = wrap_handle(await manager.launch(ChemistryAgent), "chemistry")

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


async def plan_workflow(
    objective: str,
    constraints: dict | None = None,
    verbose: bool = True,
    log_llm: bool = True,
) -> dict:
    """Use LLM to generate a workflow composition from an objective.

    Queries the Data service for available materials to inform planning.

    Args:
        objective: High-level goal (e.g., "maximize TBR for Li4SiO4")
        constraints: Optional constraints (materials, temperature range, etc.)
        verbose: Enable verbose output
        log_llm: Log full LLM prompts and responses

    Returns:
        Generated composition dict
    """
    async with await Manager.from_exchange_factory(
        factory=LocalExchangeFactory(),
    ) as manager:
        # Launch Director and Data agents
        director = wrap_handle(await manager.launch(DirectorAgent), "director")
        data = wrap_handle(await manager.launch(DataAgent), "data")

        # Configure director and register services
        await director.configure(verbose=verbose, log_llm=log_llm)
        await director.set_data_service(data)

        result = await director.plan_workflow(objective, constraints)
        return result


async def run_with_analysis(
    composition: dict,
    parameters: dict | None = None,
    objective: str | None = None,
    verbose: bool = True,
    log_llm: bool = True,
) -> dict:
    """Execute a workflow and analyze the results with LLM.

    Args:
        composition: Workflow composition
        parameters: Optional parameter overrides
        objective: Goal for analysis context
        verbose: Enable verbose output
        log_llm: Log full LLM prompts and responses

    Returns:
        Dict with execution result and analysis
    """
    async with await Manager.from_exchange_factory(
        factory=LocalExchangeFactory(),
    ) as manager:
        # Launch all agents
        orchestrator = wrap_handle(await manager.launch(OrchestratorAgent), "orchestrator")
        neutronics = wrap_handle(await manager.launch(NeutronicsAgent), "neutronics")
        chemistry = wrap_handle(await manager.launch(ChemistryAgent), "chemistry")
        data = wrap_handle(await manager.launch(DataAgent), "data")
        director = wrap_handle(await manager.launch(DirectorAgent), "director")

        # Configure director and register services
        await director.configure(verbose=verbose, log_llm=log_llm)
        await orchestrator.register_service("neutronics", neutronics)
        await orchestrator.register_service("chemistry", chemistry)
        await orchestrator.register_service("data", data)
        await director.set_data_service(data)

        # Execute composition
        execution_result = await orchestrator.execute_composition(
            composition=composition,
            parameters=parameters,
        )

        # Analyze results
        analysis = await director.analyze_results(
            execution_result=execution_result,
            objective=objective,
        )

        return {
            "execution": execution_result,
            "analysis": analysis,
        }


async def run_campaign(
    objective: str,
    constraints: dict | None = None,
    base_composition_path: str | None = None,
    campaign_dir: str = "campaigns",
    verbose: bool = True,
    log_llm: bool = True,
) -> dict:
    """Run an autonomous optimization campaign.

    Iteratively plans, executes, and analyzes workflows until the
    objective is achieved or constraints are exhausted.

    Args:
        objective: Goal to achieve (e.g., "achieve TBR > 1.1")
        constraints: Limits (max_iterations, parameter ranges, etc.)
        base_composition_path: Optional starting composition to modify
        campaign_dir: Directory for campaign state persistence
        verbose: Enable verbose output
        log_llm: Log full LLM prompts and responses

    Returns:
        Campaign result with final state and best parameters
    """
    async with await Manager.from_exchange_factory(
        factory=LocalExchangeFactory(),
    ) as manager:
        # Wrap entire campaign in a parent trace span
        async with trace_workflow(
            f"campaign.{objective[:30]}",
            {
                "campaign.objective": objective,
                "campaign.max_iterations": constraints.get("max_iterations", 10) if constraints else 10,
            },
        ):
            # Launch all agents
            if verbose:
                print("[Runner] Launching agents for campaign...")
            orchestrator = wrap_handle(await manager.launch(OrchestratorAgent), "orchestrator")
            neutronics = wrap_handle(await manager.launch(NeutronicsAgent), "neutronics")
            chemistry = wrap_handle(await manager.launch(ChemistryAgent), "chemistry")
            data = wrap_handle(await manager.launch(DataAgent), "data")
            director = wrap_handle(await manager.launch(DirectorAgent), "director")

            # Configure director and register services
            await director.configure(verbose=verbose, log_llm=log_llm)
            await orchestrator.register_service("neutronics", neutronics)
            await orchestrator.register_service("chemistry", chemistry)
            await orchestrator.register_service("data", data)

            # Register orchestrator and data service with director
            await director.set_orchestrator(orchestrator)
            await director.set_data_service(data)

            # Run the campaign
            result = await director.run_campaign(
                objective=objective,
                constraints=constraints,
                campaign_dir=campaign_dir,
                base_composition_path=base_composition_path,
            )

            return result


def print_analysis(analysis: dict) -> None:
    """Print LLM analysis in human-readable format."""
    print("\n" + "=" * 60)
    print("LLM ANALYSIS")
    print("=" * 60)

    if "error" in analysis:
        print(f"\nError: {analysis['error']}")
        return

    print(f"\nSummary: {analysis.get('summary', 'N/A')}")
    print(f"Objective achieved: {analysis.get('objective_achieved', 'unknown')}")
    print(f"Confidence: {analysis.get('confidence', 'N/A')}")

    findings = analysis.get("key_findings", [])
    if findings:
        print("\nKey findings:")
        for f in findings:
            print(f"  - {f}")

    recommendations = analysis.get("recommendations", [])
    if recommendations:
        print("\nRecommendations:")
        for r in recommendations:
            print(f"  - {r}")

    suggested = analysis.get("suggested_parameters", {})
    if suggested:
        print(f"\nSuggested parameters for next run: {suggested}")

    print()


async def run_beck_workflow(
    multi_objective: dict | None = None,
    constraints: dict | None = None,
    campaign_dir: str = "campaigns",
    verbose: bool = True,
    log_llm: bool = True,
    parallel: int = 1,
    preset: str = "default",
) -> dict:
    """Run Beck's cyclic tritium breeding optimization workflow.

    Implements the 6-stage cyclic workflow with multi-objective optimization:
    1. Screening (MSTDB/Vista query + neutronics)
    2. HPC Chemistry (SuperSalt DFT + NN training)
    3. Quantum corrections (conditional)
    4. Quantum-enhanced ML (conditional)
    5. T2 optimization
    6. Cycle decision

    Args:
        multi_objective: Multi-objective specification (defaults to Beck's weights)
        constraints: Campaign constraints (max_cycles, thresholds, etc.)
        campaign_dir: Directory for state persistence
        verbose: Enable verbose output
        log_llm: Log full LLM prompts and responses
        parallel: Number of parallel evaluations per cycle (default: 1)
        preset: Parameter preset - 'default' (original Li2BeF4) or 'AL' (Atomic
                Landscape - variable FLiBe composition with Li/Be/F fractions and
                extended Li-6 enrichment range from natural 7% to 100%)

    Returns:
        Campaign result with Pareto front and best configuration
    """
    # Default multi-objective specification from Beck's document
    if multi_objective is None:
        multi_objective = {
            "objectives": [
                {
                    "name": "tritium_production",
                    "metric": "outputs.tbr",
                    "direction": "maximize",
                    "weight": 0.5,
                    "threshold": 1.0,
                    "constraint_type": "hard",
                },
                {
                    "name": "heat_transport",
                    "metric": "outputs.heat_transport_efficiency",
                    "direction": "maximize",
                    "weight": 0.3,
                },
                {
                    "name": "neutron_shielding",
                    "metric": "outputs.neutron_leakage",
                    "direction": "minimize",
                    "weight": 0.2,
                },
            ],
            "aggregation": "weighted_sum",
        }

    constraints = constraints or {}
    constraints.setdefault("max_cycles", 10)

    print("\n" + "=" * 60)
    print("BECK'S CYCLIC TRITIUM BREEDING OPTIMIZATION")
    print("=" * 60)
    print(f"Preset: {preset}")
    if preset == "AL":
        print("  Atomic Landscape - exploring FLiBe composition space:")
        print("  - Variable Li (25-35 at%), Be (10-30 at%), F (balance)")
        print("  - Li-6 enrichment: 7% (natural) to 100%")
        print("  - Models Li-7 + n (14 MeV) threshold reaction contributions")
    print(f"Objectives: {len(multi_objective.get('objectives', []))} weighted objectives")
    print(f"Max cycles: {constraints.get('max_cycles')}")
    print("=" * 60 + "\n")

    async with await Manager.from_exchange_factory(
        factory=LocalExchangeFactory(),
    ) as manager:
        # Wrap campaign in trace span
        async with trace_workflow(
            "beck.cyclic_optimization",
            {
                "beck.max_cycles": constraints.get("max_cycles", 10),
                "beck.objectives": str([o["name"] for o in multi_objective.get("objectives", [])]),
            },
        ):
            # Launch all agents including quantum
            if verbose:
                print("[Runner] Launching agents for Beck workflow...")
            orchestrator = wrap_handle(await manager.launch(OrchestratorAgent), "orchestrator")
            neutronics = wrap_handle(await manager.launch(NeutronicsAgent), "neutronics")
            chemistry = wrap_handle(await manager.launch(ChemistryAgent), "chemistry")
            quantum = wrap_handle(await manager.launch(QuantumAgent), "quantum")
            data = wrap_handle(await manager.launch(DataAgent), "data")
            director = wrap_handle(await manager.launch(DirectorAgent), "director")

            # Configure director logging
            await director.configure(verbose=verbose, log_llm=log_llm)

            # Register services with orchestrator
            print("[Runner] Registering services...")
            await orchestrator.register_service("neutronics", neutronics)
            await orchestrator.register_service("chemistry", chemistry)
            await orchestrator.register_service("quantum", quantum)
            await orchestrator.register_service("data", data)

            # Configure director
            await director.set_orchestrator(orchestrator)
            await director.set_data_service(data)

            # Run Beck campaign
            result = await director.run_beck_campaign(
                multi_objective=multi_objective,
                constraints=constraints,
                campaign_dir=campaign_dir,
                parallel=parallel,
                preset=preset,
            )

            return result


def print_beck_summary(result: dict) -> None:
    """Print Beck workflow result in human-readable format."""
    print("\n" + "=" * 60)
    print("BECK WORKFLOW RESULT")
    print("=" * 60)

    summary = result.get("summary", {})
    print(f"\nStatus: {summary.get('status', 'unknown')}")
    print(f"Cycles completed: {summary.get('iteration', 0)}")

    # Multi-objective scores
    if "best_scores" in summary:
        print("\nBest objective scores:")
        for name, value in summary["best_scores"].items():
            if value is not None:
                print(f"  {name}: {value:.4f}")

    if "weighted_score" in summary:
        print(f"\nWeighted score: {summary['weighted_score']:.4f}")

    # Pareto front
    pareto_size = result.get("pareto_front_size") or len(result.get("pareto_front", []))
    if pareto_size:
        print(f"\nPareto front size: {pareto_size}")

    # Best parameters
    if summary.get("best_parameters"):
        print(f"\nBest parameters: {summary['best_parameters']}")

    # TBR result
    best_tbr = summary.get("best_tbr")
    if best_tbr is not None:
        print("\n" + "-" * 40)
        print(f"TRITIUM BREEDING RATIO: {best_tbr:.4f}")
        if best_tbr > 1.0:
            print("Status: SELF-SUFFICIENT (TBR > 1.0)")
        else:
            print("Status: NOT SELF-SUFFICIENT (TBR < 1.0)")
        print("-" * 40)

    print(f"\nState saved to: {result.get('state_path', 'N/A')}")
    print()

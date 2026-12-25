"""Workflow runner for executing Splash compositions using Academy agents."""

import json
from pathlib import Path
from typing import Any

from academy.exchange import LocalExchangeFactory
from academy.manager import Manager

from ..agents import (
    ChemistryAgent,
    CoordinatorAgent,
    DataAgent,
    DirectorAgent,
    EvaluatorAgent,
    ExpGenerationAgent,
    NeutronicsAgent,
    OrchestratorAgent,
    QuantumAgent,
)
from ..report import format_surrogate_steps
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

            print("[Runner] Launching Data agent...")
            data = wrap_handle(await manager.launch(DataAgent), "data")

            print("[Runner] Launching Quantum agent...")
            quantum = wrap_handle(await manager.launch(QuantumAgent), "quantum")

            # Register services with orchestrator
            print("[Runner] Registering services with orchestrator...")
            await orchestrator.register_service("neutronics", neutronics)
            await orchestrator.register_service("chemistry", chemistry)
            await orchestrator.register_service("data", data)
            await orchestrator.register_service("quantum", quantum)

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
        evaluator = wrap_handle(
            await manager.launch(EvaluatorAgent(verbose=verbose, log_llm=log_llm)),
            "evaluator",
        )

        await orchestrator.register_service("neutronics", neutronics)
        await orchestrator.register_service("chemistry", chemistry)
        await orchestrator.register_service("data", data)

        # Execute composition
        execution_result = await orchestrator.execute_composition(
            composition=composition,
            parameters=parameters,
        )

        analysis = await evaluator.analyze_results(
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
    """Compatibility wrapper for the coordinator/evaluator campaign path."""
    constraints = dict(constraints or {})
    constraints.setdefault("objective_description", objective)
    if "max_iterations" in constraints and "max_cycles" not in constraints:
        constraints["max_cycles"] = constraints["max_iterations"]
    return await run_coordinator_campaign(
        constraints=constraints,
        campaign_dir=campaign_dir,
        n_parallel=1,
        verbose=verbose,
        log_llm=log_llm,
    )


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

    .. deprecated::
        The CLI no longer calls this function. Use run_coordinator_campaign() instead,
        which routes through CoordinatorAgent → ExpGenerationAgent →
        topical inner flows → EvaluatorAgent.
        This function remains for direct programmatic callers only.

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
    return await run_coordinator_campaign(
        objectives=multi_objective,
        constraints=constraints,
        campaign_dir=campaign_dir,
        n_parallel=parallel,
        preset=preset,
        verbose=verbose,
        log_llm=log_llm,
    )

#: Objectives for the MLP (collaborator-code) inner composition — adds the
#: tritium transport objective the MD pipeline can actually measure.
DEFAULT_MLP_OBJECTIVES = {
    "description": "MLP pipeline multi-objective tritium breeding optimization",
    "aggregation": "weighted_sum",
    "objectives": [
        {
            "name": "tritium_production",
            "metric": "outputs.tbr",
            "direction": "maximize",
            "weight": 0.4,
            "threshold": 1.0,
            "constraint_type": "hard",
        },
        {
            "name": "tritium_transport",
            "metric": "outputs.tritium_diffusivity_cm2_s",
            "direction": "maximize",
            "weight": 0.2,
        },
        {
            "name": "heat_transport",
            "metric": "outputs.heat_transport_efficiency",
            "direction": "maximize",
            "weight": 0.2,
        },
        {
            "name": "neutron_shielding",
            "metric": "outputs.neutron_leakage",
            "direction": "minimize",
            "weight": 0.2,
        },
    ],
}

#: Fallback search space for the MLP composition (used when the scientist
#: has not submitted a VISTA-derived campaign config).
DEFAULT_MLP_SEARCH_SPACE = {
    "li6_enrichment": [0.1, 0.9],
    "temperature_k": [800, 1000],
    "blanket_thickness_cm": [30, 70],
}


async def run_coordinator_campaign(
    search_space: dict | None = None,
    objectives: dict | None = None,
    constraints: dict | None = None,
    campaign_dir: str = "campaigns",
    n_parallel: int = 1,
    preset: str = "default",
    composition: str | None = None,
    verbose: bool = True,
    log_llm: bool = False,
    execution_backend: str | None = None,
    genesis_runner_type: str | None = None,
    vista_backend_type: str | None = None,
    genesis_runner_kwargs: dict | None = None,
    vista_backend_kwargs: dict | None = None,
    resume_from: str | Path | None = None,
    dry_run: bool = False,
) -> dict:
    """Run a campaign using the new CoordinatorAgent architecture.

    Launches the full agent stack:
      CoordinatorAgent → ExpGenerationAgent → topical inner flows → EvaluatorAgent

    This is the primary entry point for the new campaign coordination layer.
    The ``--beck`` CLI flag routes through this function.

    Args:
        search_space: Parameter ranges for the search — typically the
                      scientist-submitted, VISTA-derived campaign config
                      (``--campaign-config``). Falls back to built-in defaults.
                      Example: {"li6_enrichment": [0.07, 1.0], "temperature_k": [700, 1000]}
        objectives: Multi-objective specification. Defaults to Beck's
                    3-objective spec (or the MLP spec for composition="mlp").
        constraints: Campaign limits (max_cycles, dft_accuracy_threshold, etc.)
        campaign_dir: Directory for CampaignState JSON files
        n_parallel: Number of parallel inner-loop flows per round (also sizes
                    the persistent agent-stack pool)
        preset: Physics parameter preset ("default" or "AL")
        composition: Inner-loop composition ("beck" or "mlp"); None →
                     workflow.composition from config
        verbose: Enable verbose output
        log_llm: Log full LLM prompts/responses
        execution_backend: "local", "globus_compute", or "mcp_genesis"
        vista_backend_type: "stub" (LLM-based) or "responses" (OpenAI-compliant
                            VISTA responses API); None → vista.mode from config
        genesis_runner_kwargs: Extra kwargs for the Genesis Runner constructor
        vista_backend_kwargs: Extra kwargs for the VISTA-Backend constructor

    Returns:
        Campaign result dict compatible with print_beck_summary():
        {campaign_id, campaign_status, summary, pareto_front, state_path, ...}
    """
    from ..config import get_config
    from ..flow_runner import create_flow_runner
    from ..backends.vista_backend import create_vista_backend
    from ..llm_fallback import create_llm

    config = get_config()

    # Resume: rebuild the saved CampaignState and default objectives /
    # search space / composition from it. The state travels to the
    # coordinator by value (plain dict) via resume_state.
    resume_state: dict | None = None
    if resume_from is not None:
        from dataclasses import asdict
        from ..campaign import CampaignState

        saved = CampaignState.load(Path(resume_from))
        resume_state = asdict(saved)
        objectives = objectives or saved.multi_objective
        search_space = search_space or saved.search_space
        if composition is None:
            composition = (saved.constraints or {}).get("composition")

    composition = composition or config.workflow.composition
    if vista_backend_type is None:
        vista_backend_type = config.vista.mode

    # Default objectives
    if objectives is None and composition == "mlp":
        objectives = DEFAULT_MLP_OBJECTIVES
    elif objectives is None:
        objectives = {
            "description": "Beck tritium breeding multi-objective optimization",
            "aggregation": "weighted_sum",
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
        }

    # Fallback search space when no scientist-submitted config is given
    if search_space is None:
        if composition == "mlp":
            search_space = dict(DEFAULT_MLP_SEARCH_SPACE)
        elif preset == "AL":
            search_space = {
                "li6_enrichment": [0.07, 1.0],
                "temperature_k": [800, 950],
                "li_at_fraction": [0.25, 0.35],
                "be_at_fraction": [0.10, 0.30],
                "blanket_thickness_cm": [30, 70],
            }
        else:
            search_space = {
                "li6_enrichment": [0.1, 0.9],
                "temperature_k": [750, 950],
                "be_concentration": [0.001, 0.015],
                "blanket_thickness_cm": [30, 70],
            }

    constraints = dict(constraints or {})
    if resume_state is None:
        constraints.setdefault("max_cycles", 10)
        constraints.setdefault("preset", preset)
        # Rides the constraints channel into every inner flow (see inner_loop).
        constraints.setdefault("composition", composition)
        # execution.flow_timeout_s from splash.yaml applies unless CLI/campaign
        # config already set one; the coordinator applies a composition-aware
        # last-resort default when this is also unset.
        if "flow_timeout_s" not in constraints and config.execution.flow_timeout_s is not None:
            constraints["flow_timeout_s"] = config.execution.flow_timeout_s
    # On resume only caller-explicit constraints pass through — the saved
    # campaign's constraints are the base and defaults were baked in when
    # the campaign first started (coordinator merges saved <- explicit).

    print("\n" + "=" * 60)
    print("SPLASH COORDINATOR CAMPAIGN")
    print("=" * 60)
    print(f"Preset: {preset}, parallel: {n_parallel}, composition: {composition}")
    backend = execution_backend or genesis_runner_type or config.execution.backend
    print(f"Execution backend: {backend}, VISTA Backend: {vista_backend_type}")
    if resume_state is not None:
        print(f"Resuming campaign {resume_state.get('id', '?')[:8]} from iteration {resume_state.get('iteration', 0)}")
    print(f"Max cycles: {constraints.get('max_cycles', (resume_state or {}).get('constraints', {}).get('max_cycles', 10))}")
    print("=" * 60 + "\n")

    llm = create_llm(verbose=verbose)
    runner = create_flow_runner(
        backend,
        config=config,
        verbose=verbose,
        log_llm=log_llm,
        pool_size=n_parallel,
        **(genesis_runner_kwargs or {}),
    )
    vista = create_vista_backend(
        vista_backend_type,
        llm=llm,
        verbose=verbose,
        **(vista_backend_kwargs or {}),
    )

    # Dry run: validate + probe, never launch agents or submit jobs.
    if dry_run:
        report_fn = getattr(runner, "dry_run_report", None)
        if report_fn is not None:
            return await report_fn()
        return {
            "status": "dry_run",
            "note": f"runner {type(runner).__name__} has no dry-run support; config validated",
        }

    # Start the persistent stack pool from this task context, not from
    # inside an agent action (whose child tasks die when the action returns).
    start = getattr(runner, "start", None)
    if start is not None:
        await start()

    try:
        async with await Manager.from_exchange_factory(LocalExchangeFactory()) as manager:
            if verbose:
                print("[Runner] Launching coordinator stack agents…")

            coordinator = wrap_handle(
                await manager.launch(CoordinatorAgent(campaign_dir=campaign_dir, verbose=verbose)),
                "coordinator",
            )
            exp_gen = wrap_handle(
                await manager.launch(
                    ExpGenerationAgent(
                        llm=llm,
                        flow_runner=runner,
                        vista_backend=vista,
                        verbose=verbose,
                        log_llm=log_llm,
                    )
                ),
                "exp_generation",
            )
            evaluator = wrap_handle(
                await manager.launch(
                    EvaluatorAgent(llm=llm, verbose=verbose, log_llm=log_llm)
                ),
                "evaluator",
            )

            # Wire up the coordinator
            await coordinator.register_exp_generation(exp_gen)
            await coordinator.register_evaluator(evaluator)

            # Start the campaign (non-blocking — coordinator runs the loop internally)
            start_result = await coordinator.start_campaign(
                search_space=search_space,
                objectives=objectives,
                constraints=constraints,
                n_parallel=n_parallel,
                preset=preset,
                resume_state=resume_state,
            )

            if start_result.get("status") == "error":
                return {"status": "error", "error": start_result.get("error")}

            campaign_id = start_result["campaign_id"]
            print(f"[Runner] Campaign {campaign_id[:8]} started, polling for completion…")

            # Poll until campaign finishes (or is externally stopped)
            import asyncio as _asyncio
            while True:
                await _asyncio.sleep(2)
                status = await coordinator.get_status(campaign_id)
                camp_status = status.get("status", "running")
                if camp_status in ("converged", "completed", "failed", "paused"):
                    break
                if verbose:
                    iteration = status.get("iteration", 0)
                    print(f"[Runner] Campaign {campaign_id[:8]}: cycle {iteration}, status={camp_status}")

            final = await coordinator.get_status(campaign_id)
            campaign_status = final.get("status", "unknown")
            summary = final.get("summary", {})

            # Build a result dict compatible with print_beck_summary()
            from pathlib import Path as _Path
            state_path = str(_Path(campaign_dir) / f"campaign-{campaign_id}.json")
            return {
                "status": "success",
                "campaign_id": campaign_id,
                "campaign_status": campaign_status,
                "summary": summary,
                "pareto_front": final.get("pareto_front", []),
                "state_path": state_path,
            }
    finally:
        # Shut down the persistent agent-stack pool (no-op for runners
        # without a close method).
        close = getattr(runner, "close", None)
        if close is not None:
            await close()


def print_beck_summary(result: dict) -> None:
    """Print Beck workflow result in human-readable format."""
    print("\n" + "=" * 60)
    print("BECK WORKFLOW RESULT")
    print("=" * 60)

    summary = result.get("summary", {})
    print(f"\nStatus: {summary.get('status', 'unknown')}")
    print(f"Cycles completed: {summary.get('iteration', 0)}")
    for line in format_surrogate_steps(summary.get("best_surrogate_steps") or {}):
        print(line)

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

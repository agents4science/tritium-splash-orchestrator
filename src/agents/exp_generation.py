"""ExpGenerationAgent — experiment generation and flow launching.

Sits between CoordinatorAgent and the inner physics loops. Given the current
search space and campaign history it:

1. Queries VISTABackendClient for parameter suggestions
   (falls back to LLM-based Latin-hypercube sampling when unavailable)
2. Generates N parallel parameter sets
3. Submits each as an independent flow via FlowRunnerClient
4. Collects and returns all flow results

Architecture position:

    CoordinatorAgent
         │  generate_and_launch(search_space, history, n, ...)
         ▼
    ExpGenerationAgent ──► VISTABackendClient (or LLM fallback)
         │ submit_flow(params) × N
         ▼
    FlowRunnerClient (LocalAcademy, GlobusComputeAcademy, or MCPGenesis)
         │ execute_inner_flow
         ▼
    OrchestratorAgent + topical agents (inner physics flow)
"""

from __future__ import annotations

import asyncio
import random
from typing import Any

from academy.agent import Agent, Handle, action

from ..flow_runner import FlowRunnerClient, create_flow_runner
from ..backends.vista_backend import VISTABackendClient, create_vista_backend
from ..llm_fallback import LLMProvider, create_llm


class ExpGenerationAgent(Agent):
    """Generates experiment parameter sets and launches inner-loop flows.

    Workflow for each campaign round:
        1. generate_experiments() → list of parameter dicts
        2. launch_flows(parameter_sets) → list of job IDs
        3. get_flow_results(job_ids) → list of result dicts

    Or use the convenience action:
        generate_and_launch(search_space, history, n_experiments) → list of results

    Flow runner integration:
        By default uses LocalAcademyFlowRunner (in-process) for development.
        Configure execution.backend for local, Globus Compute, or MCP Genesis execution.

    VISTA-Backend integration:
        By default uses VISTABackendStub (LLM-based) as a stand-in.
        Set vista_type="http" and provide base_url when the real API is available.
    """

    def __init__(
        self,
        llm: LLMProvider | None = None,
        flow_runner: FlowRunnerClient | None = None,
        genesis_runner: FlowRunnerClient | None = None,
        vista_backend: VISTABackendClient | None = None,
        verbose: bool = True,
        log_llm: bool = False,
    ) -> None:
        super().__init__()
        self._llm = llm or create_llm(verbose=verbose)
        self._runner: FlowRunnerClient = flow_runner or genesis_runner or create_flow_runner("local")
        self._vista: VISTABackendClient = vista_backend or create_vista_backend("stub", llm=self._llm)
        self._verbose = verbose
        self._log_llm = log_llm

    # ------------------------------------------------------------------
    # Public actions
    # ------------------------------------------------------------------

    @action
    async def generate_and_launch(
        self,
        search_space: dict[str, Any],
        campaign_history: list[dict],
        objectives: dict[str, Any],
        constraints: dict[str, Any] | None = None,
        n_experiments: int = 1,
        preset: str = "default",
        cycle_number: int = 1,
    ) -> list[dict]:
        """Generate parameter sets, launch flows, and return all results.

        This is the primary action called by CoordinatorAgent each round.

        Args:
            search_space: Parameter ranges, e.g. {"li6_enrichment": [0.07, 1.0]}
            campaign_history: All prior IterationRecord dicts (for VISTA context)
            objectives: Multi-objective specification
            constraints: Campaign thresholds/limits
            n_experiments: Number of parallel flows to run this round
            preset: Parameter preset ("default" or "AL")
            cycle_number: Current cycle number (affects exploration factor)

        Returns:
            List of n_experiments result dicts, one per inner-loop flow.
        """
        constraints = constraints or {}

        # Step 1: Generate parameter sets
        param_sets = await self.generate_experiments(
            search_space=search_space,
            campaign_history=campaign_history,
            objectives=objectives,
            constraints=constraints,
            n_experiments=n_experiments,
            preset=preset,
            cycle_number=cycle_number,
        )

        # Step 2: Launch flows in parallel
        job_ids = await self.launch_flows(
            parameter_sets=param_sets,
            objectives=objectives,
            constraints=constraints,
            cycle_number=cycle_number,
        )

        # Step 3: Collect results, resubmitting failed flows per retry policy
        results = await self._collect_with_retries(
            job_ids=job_ids,
            param_sets=param_sets,
            objectives=objectives,
            constraints=constraints,
            cycle_number=cycle_number,
            timeout_s=float(constraints.get("flow_timeout_s", 3600)),
        )

        return results

    async def _collect_with_retries(
        self,
        job_ids: list[str],
        param_sets: list[dict[str, Any]],
        objectives: dict[str, Any],
        constraints: dict[str, Any],
        cycle_number: int,
        timeout_s: float,
    ) -> list[dict[str, Any]]:
        """Collect flow results, resubmitting failures with bounded backoff.

        Runner-agnostic flow-level retries (the retry policy lives here so
        every FlowRunnerClient implementation benefits). Timeouts are only
        retried when ``retry_on_timeout`` is set — a flow that exhausted a
        long timeout usually indicates a sizing problem, not a transient one.
        Policy keys resolve constraint value > execution config default.
        """
        from ..config import get_config

        exec_cfg = get_config().execution
        max_retries = int(constraints.get("max_flow_retries", exec_cfg.max_flow_retries))
        backoff = float(constraints.get("retry_backoff_s", exec_cfg.retry_backoff_s))
        retry_on_timeout = bool(constraints.get("retry_on_timeout", exec_cfg.retry_on_timeout))

        results = list(await self.get_flow_results(job_ids=job_ids, timeout_s=timeout_s))

        for i, result in enumerate(results):
            attempt = 0
            while (
                result.get("status") == "error"
                and attempt < max_retries
                and (retry_on_timeout or not _is_timeout_error(result))
            ):
                wait = backoff * (2 ** attempt)
                if self._verbose:
                    print(
                        f"[ExpGen] Flow {i + 1} failed ({str(result.get('error', ''))[:80]}); "
                        f"retrying in {wait:.0f}s (attempt {attempt + 1}/{max_retries})"
                    )
                await asyncio.sleep(wait)
                new_job = await self._runner.submit_flow(
                    parameters=param_sets[i],
                    objectives=objectives,
                    constraints=constraints,
                    metadata={
                        "flow_index": i + 1,
                        "cycle_number": cycle_number,
                        "retry_of": result.get("job_id"),
                        "attempt": attempt + 1,
                    },
                )
                result = (await self.get_flow_results(job_ids=[new_job], timeout_s=timeout_s))[0]
                attempt += 1
            if attempt:
                result = dict(result)
                result["attempts"] = attempt
            results[i] = result

        return results

    @action
    async def generate_experiments(
        self,
        search_space: dict[str, Any],
        campaign_history: list[dict],
        objectives: dict[str, Any],
        constraints: dict[str, Any] | None = None,
        n_experiments: int = 1,
        preset: str = "default",
        cycle_number: int = 1,
    ) -> list[dict[str, Any]]:
        """Generate parameter sets for the next round of experiments.

        First tries VISTA-Backend for a suggestion. Additional variations are
        generated via Latin-hypercube-like sampling around the best known point.

        Args:
            search_space: Parameter name → [min, max] or scalar
            campaign_history: Prior iteration records
            objectives: Multi-objective spec (for VISTA context)
            constraints: Current base parameter values and thresholds
            n_experiments: Number of parameter sets to generate
            preset: "default" or "AL" (Atomic Landscape)
            cycle_number: Affects exploration/exploitation balance

        Returns:
            List of n_experiments parameter dicts
        """
        constraints = constraints or {}
        context = {
            "objective": objectives.get("description", "optimize tritium breeding"),
            "preset": preset,
            "cycle_number": cycle_number,
            "objectives": objectives.get("objectives", []),
        }

        param_sets: list[dict[str, Any]] = []

        # Get first suggestion from VISTA-Backend
        if self._verbose:
            print(f"[ExpGen] Querying VISTA-Backend for suggestion (cycle {cycle_number})…")
        try:
            suggestion = await self._vista.get_parameter_suggestion(
                search_space=search_space,
                history=campaign_history,
                context=context,
            )
            base_params = {**constraints, **suggestion.get("parameters", {})}
            param_sets.append(base_params)
            if self._verbose:
                reasoning = suggestion.get("reasoning", "")
                print(f"[ExpGen] VISTA suggestion: {suggestion.get('parameters', {})} — {reasoning[:60]}")
        except Exception as exc:
            if self._verbose:
                print(f"[ExpGen] VISTA-Backend unavailable ({exc}), using midpoint")
            base_params = {**constraints, **_midpoint_of_search_space(search_space)}
            param_sets.append(base_params)

        # Generate remaining variations via LHS-like sampling
        if n_experiments > 1:
            variations = _generate_variations(
                base_params=base_params,
                search_space=search_space,
                num_variations=n_experiments - 1,
                cycle_number=cycle_number,
                preset=preset,
            )
            param_sets.extend(variations)

        if self._verbose and n_experiments > 1:
            print(f"[ExpGen] Generated {len(param_sets)} parameter sets for cycle {cycle_number}")

        return param_sets

    @action
    async def launch_flows(
        self,
        parameter_sets: list[dict[str, Any]],
        objectives: dict[str, Any],
        constraints: dict[str, Any] | None = None,
        cycle_number: int = 1,
    ) -> list[str]:
        """Submit all parameter sets as parallel inner flows.

        Args:
            parameter_sets: List of parameter dicts to evaluate
            objectives: Multi-objective specification
            constraints: Optional thresholds

        Returns:
            List of job IDs (one per parameter set)
        """
        constraints = constraints or {}

        if self._verbose:
            print(f"[ExpGen] Launching {len(parameter_sets)} flow(s) via flow runner…")

        # Submit all flows concurrently
        job_ids = await asyncio.gather(*[
            self._runner.submit_flow(
                parameters=params,
                objectives=objectives,
                constraints=constraints,
                metadata={"flow_index": idx + 1, "cycle_number": cycle_number},
            )
            for idx, params in enumerate(parameter_sets)
        ])

        return list(job_ids)

    @action
    async def get_flow_results(
        self,
        job_ids: list[str],
        timeout_s: float = 3600.0,
    ) -> list[dict[str, Any]]:
        """Await all flows and return their results.

        Args:
            job_ids: Job IDs returned by launch_flows()
            timeout_s: Per-flow timeout in seconds

        Returns:
            List of result dicts, one per job ID.
            Failed flows are included as {status: "error", error: <msg>}.
        """
        if self._verbose:
            print(f"[ExpGen] Awaiting {len(job_ids)} flow result(s)…")

        async def _safe_get(job_id: str) -> dict:
            try:
                return await self._runner.get_result(job_id, timeout_s=timeout_s)
            except Exception as exc:
                return {"status": "error", "error": str(exc), "job_id": job_id}

        results = await asyncio.gather(*[_safe_get(jid) for jid in job_ids])

        n_ok = sum(1 for r in results if r.get("status") != "error")
        if self._verbose:
            print(f"[ExpGen] {n_ok}/{len(job_ids)} flows completed successfully")

        return list(results)

    @action
    async def health(self) -> dict:
        """Health check."""
        return {
            "status": "healthy",
            "service": "exp_generation",
            "llm_provider": self._llm.name,
            "runner_type": type(self._runner).__name__,
            "vista_type": type(self._vista).__name__,
        }


# ---------------------------------------------------------------------------
# Parameter generation helpers
# (migrated / adapted from DirectorAgent._generate_parameter_variations)
# ---------------------------------------------------------------------------

#: Default parameter ranges for each preset
_PARAM_RANGES: dict[str, dict[str, tuple[float, float]]] = {
    "default": {
        "li6_enrichment": (0.1, 0.9),
        "temperature_k": (750.0, 950.0),
        "be_concentration": (0.001, 0.015),
        "blanket_thickness_cm": (30.0, 70.0),
    },
    "AL": {
        "li6_enrichment": (0.07, 1.0),
        "temperature_k": (800.0, 950.0),
        "li_at_fraction": (0.25, 0.35),
        "be_at_fraction": (0.10, 0.30),
        "blanket_thickness_cm": (30.0, 70.0),
    },
}

#: Decimal places for each parameter when rounding
_ROUNDING: dict[str, int] = {
    "temperature_k": 0,
    "li6_enrichment": 2,
    "be_concentration": 4,
    "li_at_fraction": 2,
    "be_at_fraction": 2,
    "blanket_thickness_cm": 1,
}


def _is_timeout_error(result: dict) -> bool:
    """True when a flow error result reflects a per-flow timeout."""
    err = str(result.get("error", "")).lower()
    return "timeout" in err or "timed out" in err


def _generate_variations(
    base_params: dict[str, Any],
    search_space: dict[str, Any],
    num_variations: int,
    cycle_number: int,
    preset: str = "default",
) -> list[dict[str, Any]]:
    """Generate LHS-like parameter variations around base_params.

    Uses the search_space ranges when provided; falls back to preset defaults.
    Exploration factor narrows as cycle_number increases (exploitation bias).
    """
    # Build effective ranges from the union of search_space and preset
    # defaults: scientist-submitted (VISTA-derived) search spaces may define
    # parameters the presets don't know about, and those must vary too.
    preset_ranges = _PARAM_RANGES.get(preset, _PARAM_RANGES["default"])
    ranges: dict[str, tuple[float, float]] = dict(preset_ranges)
    for param, ss in search_space.items():
        try:
            if isinstance(ss, (list, tuple)) and len(ss) == 2:
                ranges[param] = (float(ss[0]), float(ss[1]))
            elif isinstance(ss, dict) and "min" in ss:
                ranges[param] = (float(ss["min"]), float(ss.get("max", ss["min"])))
        except (TypeError, ValueError):
            continue  # categorical/non-numeric entries are not varied here

    # Exploration factor: starts at 1.0, narrows toward 0.3 by cycle 7
    exploration_factor = max(0.3, 1.0 - cycle_number * 0.1)

    variations: list[dict[str, Any]] = []
    for _ in range(num_variations):
        var = base_params.copy()
        for param, (low, high) in ranges.items():
            base_val = base_params.get(param)
            if base_val is None:
                var[param] = random.uniform(low, high)
            else:
                range_width = (high - low) * exploration_factor
                var_low = max(low, float(base_val) - range_width / 2)
                var_high = min(high, float(base_val) + range_width / 2)
                var[param] = random.uniform(var_low, var_high)

            # Apply rounding
            decimals = _ROUNDING.get(param, 2)
            if decimals == 0:
                var[param] = round(var[param])
            else:
                var[param] = round(var[param], decimals)

        variations.append(var)

    return variations


def _midpoint_of_search_space(search_space: dict[str, Any]) -> dict[str, Any]:
    """Return midpoint values for each search space parameter."""
    result: dict[str, Any] = {}
    for param, bounds in search_space.items():
        if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
            result[param] = (bounds[0] + bounds[1]) / 2
        elif isinstance(bounds, dict) and "min" in bounds:
            lo = bounds["min"]
            hi = bounds.get("max", lo)
            result[param] = (lo + hi) / 2
    return result

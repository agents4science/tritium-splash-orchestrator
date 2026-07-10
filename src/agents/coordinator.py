"""CoordinatorAgent — outer campaign loop for the new architecture.

Receives the initial search space from VISTA-UI, drives the campaign, and
reports results/monitoring back. Coordinates ExpGenerationAgent and
EvaluatorAgent, managing campaign state across rounds.

Architecture position:

    VISTA-UI ──► start_campaign(search_space, objectives, constraints)
                         │
                  CoordinatorAgent (outer loop)
                    │            ▲
                    ▼            │ evaluate(results, history)
              ExpGenerationAgent │
              (generate + launch)│
                    │            │
                    ▼            │
              Inner flows (topical agents × N)
                         results ┘
                    ▼
              EvaluatorAgent
                    │
                    └── decision → CoordinatorAgent → next round or stop
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

from academy.agent import Agent, Handle, action

from ..campaign import CampaignState


class CoordinatorAgent(Agent):
    """Outer campaign loop coordinator.

    Manages one or more concurrent optimization campaigns. Each campaign:
      1. Initialises CampaignState with the search space and objectives
      2. Calls ExpGenerationAgent.generate_and_launch() to run N inner-loop flows
      3. Calls EvaluatorAgent.evaluate() on the batch of results
      4. Acts on the evaluator's decision: continue, converge, or fail
      5. Persists state after every round
      6. Repeats until convergence, failure, or max_cycles

    VISTA-UI integration:
        VISTA-UI calls start_campaign() via the orchestrator API (see
        apis/orchestrator.openapi.yaml). It can then poll get_status() to
        monitor progress, and call stop_campaign() to pause early.
    """

    def __init__(
        self,
        campaign_dir: str = "campaigns",
        verbose: bool = True,
    ) -> None:
        super().__init__()
        self._campaign_dir = Path(campaign_dir)
        self._verbose = verbose
        # Active campaigns: campaign_id → CampaignState
        self._campaigns: dict[str, CampaignState] = {}
        # Academy handles to collaborating agents (set via register_* actions)
        self._exp_gen: Handle | None = None
        self._evaluator: Handle | None = None

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    @action
    async def register_exp_generation(self, exp_gen: Handle) -> dict:
        """Register the ExpGenerationAgent handle."""
        self._exp_gen = exp_gen
        return {"status": "registered", "agent": "exp_generation"}

    @action
    async def register_evaluator(self, evaluator: Handle) -> dict:
        """Register the EvaluatorAgent handle."""
        self._evaluator = evaluator
        return {"status": "registered", "agent": "evaluator"}

    # ------------------------------------------------------------------
    # Campaign lifecycle
    # ------------------------------------------------------------------

    @action
    async def start_campaign(
        self,
        search_space: dict[str, Any],
        objectives: dict[str, Any],
        constraints: dict[str, Any] | None = None,
        n_parallel: int = 1,
        preset: str = "default",
        campaign_id: str | None = None,
        resume_state: dict[str, Any] | None = None,
    ) -> dict:
        """Start a new optimization campaign.

        This is the primary entry point called by VISTA-UI (via the
        orchestrator HTTP API) or directly from run_coordinator_campaign().

        Args:
            search_space: Parameter ranges, e.g.
                          {"li6_enrichment": [0.07, 1.0], "temperature_k": [700, 1000]}
            objectives: Multi-objective specification:
                        {aggregation: "weighted_sum",
                         objectives: [{name, metric, direction, weight, threshold?}]}
            constraints: Campaign limits — max_cycles, dft_accuracy_threshold,
                         t2_yield_threshold, tbr_threshold, flow_timeout_s, etc.
            n_parallel: Number of parallel inner-loop flows per round
            preset: Physics parameter preset ("default" or "AL")
            campaign_id: Optional ID (auto-generated if not provided)
            resume_state: Saved CampaignState as a plain dict (asdict). When
                          given, the campaign continues with its original id,
                          history, Pareto front, and iteration counter instead
                          of starting fresh; caller-supplied constraints
                          override the saved ones.

        Returns:
            {campaign_id, status: "started"}
        """
        if self._exp_gen is None or self._evaluator is None:
            return {
                "status": "error",
                "error": "ExpGenerationAgent and EvaluatorAgent must be registered first",
            }

        constraints = dict(constraints or {})

        resumed: CampaignState | None = None
        if resume_state:
            resumed = CampaignState.load_dict(resume_state)
            # Saved constraints are the base; caller-explicit values override.
            merged = dict(resumed.constraints or {})
            merged.update(constraints)
            constraints = merged

        constraints.setdefault("max_cycles", 10)
        constraints.setdefault("dft_accuracy_threshold", 0.95)
        constraints.setdefault("t2_yield_threshold", 0.85)
        constraints.setdefault("tbr_threshold", 1.05)
        # Composition-aware last-resort timeout: mlp flows (DFT labeling +
        # MACE training + MD) budget ~10h end-to-end; beck surrogate flows ~1h.
        constraints.setdefault(
            "flow_timeout_s",
            36000.0 if str(constraints.get("composition", "")).lower() == "mlp" else 3600.0,
        )

        constraints.setdefault("max_iterations", constraints["max_cycles"])

        if resumed is not None:
            campaign = resumed
            campaign.status = "running"
            campaign.convergence_reason = None
            # Raising --max-cycles on resume extends the run.
            constraints["max_iterations"] = max(
                int(constraints.get("max_iterations", 0)), int(constraints["max_cycles"])
            )
            campaign.constraints = constraints
            if objectives:
                campaign.multi_objective = objectives
            if not search_space:
                search_space = campaign.search_space or {}
            campaign.search_space = search_space or campaign.search_space
            print(
                f"[Coordinator] Resuming campaign {campaign.id[:8]} at iteration "
                f"{campaign.iteration} ({len(campaign.history)} recorded cycles)"
            )
        else:
            campaign = CampaignState.create(
                objective=objectives.get("description", "multi-objective tritium breeding optimization"),
                constraints=constraints,
            )
            if campaign_id:
                campaign.id = campaign_id
            campaign.multi_objective = objectives
            campaign.search_space = search_space

        self._campaigns[campaign.id] = campaign
        self._campaign_dir.mkdir(parents=True, exist_ok=True)

        print(f"\n{'='*60}")
        print(f"[Coordinator] Starting campaign {campaign.id[:8]}")
        print(f"[Coordinator] Objectives: {len(objectives.get('objectives', []))}")
        print(f"[Coordinator] Max cycles: {constraints['max_cycles']}, parallel: {n_parallel}")
        print(f"{'='*60}\n")

        # Run the campaign loop in the background (non-blocking for VISTA-UI)
        asyncio.create_task(
            self._run_campaign_loop(
                campaign=campaign,
                search_space=search_space,
                n_parallel=n_parallel,
                preset=preset,
            )
        )

        return {"campaign_id": campaign.id, "status": "started"}

    @action
    async def get_status(self, campaign_id: str) -> dict:
        """Return the current status of a campaign (for VISTA-UI polling).

        Args:
            campaign_id: ID returned by start_campaign()

        Returns:
            Campaign status dict with iteration, best result, Pareto front, etc.
        """
        campaign = self._campaigns.get(campaign_id)
        if campaign is None:
            # Try loading from disk
            state_path = self._campaign_dir / f"campaign-{campaign_id}.json"
            if state_path.exists():
                campaign = CampaignState.load(state_path)
                self._campaigns[campaign_id] = campaign
            else:
                return {"status": "not_found", "campaign_id": campaign_id}

        summary = campaign.get_summary()
        return {
            "campaign_id": campaign_id,
            "status": campaign.status,
            "iteration": campaign.iteration,
            "best_parameters": campaign.best_parameters,
            "pareto_front": campaign.pareto_front,
            "summary": summary,
        }

    @action
    async def stop_campaign(self, campaign_id: str) -> dict:
        """Pause a running campaign.

        Args:
            campaign_id: ID of the campaign to pause

        Returns:
            Confirmation dict
        """
        campaign = self._campaigns.get(campaign_id)
        if campaign is None:
            return {"status": "not_found", "campaign_id": campaign_id}

        campaign.status = "paused"
        campaign.save(self._campaign_dir)
        print(f"[Coordinator] Campaign {campaign_id[:8]} paused at iteration {campaign.iteration}")
        return {"status": "paused", "campaign_id": campaign_id, "iteration": campaign.iteration}

    @action
    async def health(self) -> dict:
        """Health check."""
        return {
            "status": "healthy",
            "service": "coordinator",
            "active_campaigns": len(self._campaigns),
            "has_exp_gen": self._exp_gen is not None,
            "has_evaluator": self._evaluator is not None,
        }

    # ------------------------------------------------------------------
    # Campaign loop (internal)
    # ------------------------------------------------------------------

    async def _run_campaign_loop(
        self,
        campaign: CampaignState,
        search_space: dict[str, Any],
        n_parallel: int,
        preset: str,
    ) -> None:
        """Drive the outer campaign loop until convergence, failure, or max cycles."""
        constraints = campaign.constraints
        objectives = campaign.multi_objective or {}
        max_cycles = constraints.get("max_cycles", 10)

        # Bounded tolerance for evaluator-declared retryable failures
        # (e.g. every flow in a cycle hit a transient HPC error).
        from ..config import get_config

        try:
            _default_max_failed = get_config().execution.max_failed_cycles
        except Exception:
            _default_max_failed = 2
        max_failed_cycles = int(constraints.get("max_failed_cycles", _default_max_failed))
        consecutive_failed = 0

        # Resume continues the numbering: a campaign with N recorded
        # iterations picks up at cycle N+1 (fresh campaigns start at 1).
        cycle = int(campaign.iteration)
        while campaign.can_continue() and cycle < max_cycles:
            cycle += 1

            if campaign.status == "paused":
                if self._verbose:
                    print(f"[Coordinator] Campaign {campaign.id[:8]} paused — stopping loop")
                break

            print(f"\n[Coordinator] === Cycle {cycle}/{max_cycles} ===")

            # ----- Step 1: generate + launch -----
            try:
                batch_results: list[dict] = await self._exp_gen.generate_and_launch(
                    search_space=search_space,
                    campaign_history=campaign.history,
                    objectives=objectives,
                    constraints=constraints,
                    n_experiments=n_parallel,
                    preset=preset,
                    cycle_number=cycle,
                )
            except Exception as exc:
                print(f"[Coordinator] ExpGeneration failed: {exc}")
                campaign.mark_failed(f"ExpGeneration error: {exc}")
                break

            # ----- Step 2: evaluate -----
            try:
                evaluation: dict = await self._evaluator.evaluate(
                    new_results=batch_results,
                    campaign_history=campaign.history,
                    objectives=objectives,
                    constraints=constraints,
                    cycle_number=cycle,
                )
            except Exception as exc:
                print(f"[Coordinator] Evaluation failed: {exc}")
                campaign.mark_failed(f"Evaluation error: {exc}")
                break

            # ----- Step 3: record iteration -----
            evaluation_record = dict(evaluation)
            evaluation_record["raw_results"] = batch_results
            # Record the best of THIS cycle's flows (not the campaign-wide
            # best, which is tracked via state_patch) so history entries
            # always describe work the cycle actually did.
            campaign.add_iteration(
                parameters=evaluation.get("cycle_best_parameters")
                or evaluation.get("best_parameters", {}),
                composition_id=f"coordinator-cycle-{cycle}",
                execution_id=str(uuid.uuid4()),
                result=evaluation.get("cycle_best_result")
                or evaluation.get("best_result", {}),
                analysis=evaluation_record,
            )

            decision = evaluation.get("decision", "running")

            # Bounded tolerance: an evaluator-declared *retryable* failure
            # (all flows in the cycle unusable — typically transient HPC
            # errors) does not kill the campaign until max_failed_cycles
            # consecutive occurrences. The failure status is stripped from
            # the state patch so the campaign stays runnable; the evaluator
            # remains the sole owner of what "failed" means.
            tolerated_failure = False
            state_patch = dict(evaluation.get("state_patch", {}))
            if (
                decision == "failed"
                and evaluation.get("retryable")
                and consecutive_failed + 1 < max_failed_cycles
            ):
                tolerated_failure = True
                consecutive_failed += 1
                state_patch.pop("status", None)
                state_patch.pop("convergence_reason", None)
                print(
                    f"[Coordinator] Cycle {cycle} produced no usable flows "
                    f"(tolerated {consecutive_failed}/{max_failed_cycles}): "
                    f"{str(evaluation.get('reason', ''))[:120]}"
                )
            elif decision != "failed":
                consecutive_failed = 0

            self._apply_evaluation_patch(campaign, state_patch)

            # Persist after every cycle
            campaign.save(self._campaign_dir)

            # ----- Step 4: act on decision -----
            if decision == "converged":
                print(f"[Coordinator] Campaign converged: {campaign.best_parameters}")
                break
            elif decision == "failed" and not tolerated_failure:
                print(f"[Coordinator] Campaign failed: {evaluation.get('reason')}")
                break
            elif decision == "paused":
                print(f"[Coordinator] Campaign paused: {evaluation.get('reason')}")
                break

            # Update constraints with LLM-suggested parameter adjustments
            next_params = evaluation.get("next_cycle_parameters", {})
            if next_params:
                constraints.update(next_params)
                if self._verbose:
                    print(f"[Coordinator] Next cycle params: {next_params}")

        else:
            # Exited while loop without break → max_cycles reached
            if campaign.status == "running":
                campaign.status = "paused"
                campaign.convergence_reason = "Coordinator stopped after scheduled cycles"

        # Final save
        final_path = campaign.save(self._campaign_dir)
        print(f"\n[Coordinator] Campaign {campaign.id[:8]} done: {campaign.status}")
        print(f"[Coordinator] Iterations: {campaign.iteration}, state: {final_path}")

    def _apply_evaluation_patch(self, campaign: CampaignState, patch: dict) -> None:
        """Apply evaluator-owned campaign state updates."""
        if not patch:
            return
        for key, value in patch.items():
            if key == "status" and value == "running":
                campaign.status = "running"
            elif hasattr(campaign, key):
                setattr(campaign, key, value)

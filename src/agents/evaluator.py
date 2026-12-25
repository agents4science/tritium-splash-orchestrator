"""EvaluatorAgent — contextualizes inner-loop results within a campaign.

Receives the results of the latest batch of inner-loop evaluations together
with the full campaign history. Uses LLM reasoning (via the existing
LLMProvider abstraction, optionally wrapped as a LangChain agent) to produce:

  - Objective scores for each result
  - Updated Pareto front
  - A narrative summary
  - A continuation recommendation: "continue" | "converge" | "fail"
  - Suggested parameter adjustments for the next round

This agent sits between the inner loop and CoordinatorAgent in the new
campaign coordination architecture:

    InnerLoopAgent(s) → EvaluatorAgent → CoordinatorAgent
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from academy.agent import Agent, action

from ..llm_fallback import LLMProvider, create_llm
from ..prompts import (
    BECK_CYCLE_DECISION_PROMPT,
    ANALYSIS_SYSTEM_PROMPT,
    format_beck_cycle_prompt,
    format_analysis_prompt,
)

#: Sentinel for "resolve the SHIFT neutronics cross-check lazily on first use".
#: Distinct from ``None``, which means "explicitly disabled / injected as off".
_NEUTRONICS_EVAL_UNSET = object()


class EvaluatorAgent(Agent):
    """Evaluates inner-loop results and recommends campaign continuation strategy.

    For each round of experiments the evaluator:
    1. Scores each result against the multi-objective specification
    2. Selects the best result (weighted score or Pareto dominance)
    3. Calls the LLM to synthesize results + history into a narrative recommendation
    4. Returns a decision: "continue" | "converge" | "fail"

    LangChain integration:
        When langchain is available the LLM call is routed through a
        LangChain agent that has access to domain-specific tools.
        Falls back to the existing LLMProvider abstraction otherwise.
    """

    def __init__(
        self,
        llm: LLMProvider | None = None,
        verbose: bool = True,
        log_llm: bool = False,
        neutronics_eval: Any = _NEUTRONICS_EVAL_UNSET,
    ) -> None:
        super().__init__()
        self._llm = llm or create_llm(verbose=verbose)
        self._verbose = verbose
        self._log_llm = log_llm
        self._llm_call_count = 0
        # SHIFT neutronics cross-check: an instance, ``None`` (disabled), or the
        # UNSET sentinel (resolve via create_neutronics_eval() on first use).
        self._neutronics_eval = neutronics_eval

    # ------------------------------------------------------------------
    # Public actions
    # ------------------------------------------------------------------

    @action
    async def evaluate(
        self,
        new_results: list[dict],
        campaign_history: list[dict],
        objectives: dict,
        constraints: dict | None = None,
        cycle_number: int = 1,
    ) -> dict:
        """Evaluate a batch of inner-loop results within the campaign context.

        Args:
            new_results: List of result dicts from InnerLoopAgent.run_inner_loop().
                         Each must have at minimum: {parameters, outputs, status}.
            campaign_history: Full list of prior IterationRecord dicts from CampaignState.
            objectives: Multi-objective specification:
                        {aggregation: ..., objectives: [{name, metric, direction, weight, ...}]}
            constraints: Campaign constraints (thresholds, max_cycles, etc.)
            cycle_number: Current cycle number (for logging / LLM context)

        Returns:
            Evaluation dict:
            {
              decision: "running" | "converged" | "failed" | "paused",
              reason: str,
              best_result: dict,
              best_parameters: dict,
              objective_scores: dict,          # scores for best result
              all_scores: list[dict],          # scores for every result
              next_cycle_parameters: dict,     # suggested param adjustments
              summary: str,                    # narrative from LLM
              pareto_front_size: int,
            }
        """
        constraints = constraints or {}

        if not new_results:
            # retryable: the coordinator may tolerate a bounded number of
            # empty cycles (transient infrastructure failures) before failing.
            return {
                "decision": "failed",
                "retryable": True,
                "reason": "No results provided",
                "best_result": {},
                "best_parameters": {},
                "objective_scores": {},
                "all_scores": [],
                "next_cycle_parameters": {},
                "summary": "No results to evaluate.",
                "pareto_front_size": 0,
                "state_patch": {"status": "failed", "convergence_reason": "No results provided"},
            }

        classified = [self._classify_result(r, objectives) for r in new_results]
        usable_results = [r for r, c in zip(new_results, classified) if c["usable"]]
        min_successful = int(constraints.get("min_successful_flows", 1))
        if len(usable_results) < max(1, min_successful):
            failures = [
                c.get("reason", "unknown failure") for c in classified if not c["usable"]
            ]
            if not usable_results:
                reason = f"All {len(new_results)} inner flows failed or were unusable: {failures}"
            else:
                reason = (
                    f"Only {len(usable_results)}/{len(new_results)} inner flows usable "
                    f"(min_successful_flows={min_successful}): {failures}"
                )
            return {
                "decision": "failed",
                "retryable": True,
                "reason": reason,
                "best_result": {},
                "best_parameters": {},
                "objective_scores": {},
                "all_scores": classified,
                "next_cycle_parameters": {},
                "summary": reason,
                "pareto_front_size": 0,
                "state_patch": {"status": "failed", "convergence_reason": reason},
            }

        all_scores = [
            self._extract_objective_scores(r, objectives) for r in usable_results
        ]

        best_idx = self._select_best(all_scores, objectives)
        best_result = usable_results[best_idx]
        best_scores = all_scores[best_idx]
        best_params = best_result.get("parameters", {})

        # Additional, informational SHIFT neutronics cross-check. Computed here
        # so the per-flow ratios can be surfaced to the LLM, but it never feeds
        # into scoring, best-selection, the Pareto front, or the decision.
        neutronics_block, neutronics_per_usable = self._neutronics_crosscheck(
            usable_results, best_idx
        )

        # Informational neutronics data provenance: which backends served this
        # cycle's neutronics steps, and whether any of them are synthetic.
        # None when the flows carried no recognizable neutronics step.
        neutronics_provenance = self._neutronics_provenance_from_results(
            usable_results
        )
        if (
            neutronics_provenance is not None
            and neutronics_provenance.get("synthetic")
            and self._verbose
        ):
            print(
                f"[Evaluator] WARNING cycle {cycle_number}: neutronics served by "
                f"SYNTHETIC data ({', '.join(neutronics_provenance['backends'])}) "
                "— TBR values are NOT SHIFT transport data"
            )

        parallel_summary = self._build_parallel_summary(
            usable_results, all_scores, best_idx, objectives, neutronics_per_usable
        )

        llm_decision = await self._llm_evaluate(
            cycle_number=cycle_number,
            best_result=best_result,
            objective_scores=best_scores,
            objectives=objectives,
            constraints=constraints,
            campaign_history=campaign_history,
            parallel_summary=parallel_summary,
        )

        decision = llm_decision.get("decision", "continue_cycle")
        reason = llm_decision.get("reason", "")
        next_params = llm_decision.get("next_cycle_parameters", {})

        max_cycles = int(constraints.get("max_cycles", constraints.get("max_iterations", 10)))
        if decision in {"continue", "continue_cycle", "running"}:
            decision = "converged" if cycle_number >= max_cycles else "running"
            if cycle_number >= max_cycles and not reason:
                reason = "Maximum cycle count reached"
        elif decision in {"converge", "converged"}:
            decision = "converged"
        elif decision in {"fail", "failed"}:
            decision = "failed"
        elif decision == "paused":
            decision = "paused"
        else:
            decision = "running"

        if self._verbose:
            print(
                f"[Evaluator] Cycle {cycle_number}: {decision} — {reason[:80]}"
                + (f"  (best score across {len(usable_results)} usable evals)" if len(usable_results) > 1 else "")
            )

        historical_results = [
            h.get("result", {})
            for h in campaign_history
            if isinstance(h.get("result"), dict) and h.get("result")
        ]
        historical_parameters = [
            h.get("parameters", {})
            for h in campaign_history
            if isinstance(h.get("result"), dict) and h.get("result")
        ]
        prior_pairs = list(zip(historical_results, historical_parameters))
        current_pairs = [(r, r.get("parameters", {})) for r in usable_results]
        best_overall_result, best_overall_params, best_overall_scores = self._select_best_overall(
            prior_pairs + current_pairs,
            objectives,
            fallback=(best_result, best_params, best_scores),
        )
        pareto_front = self._build_pareto_front(prior_pairs + current_pairs, objectives)
        weighted_score = self._weighted_sum(best_overall_scores, objectives.get("objectives", []))
        summary = reason or llm_decision.get("summary") or "Evaluation completed."
        state_patch = {
            "status": decision,
            "best_result": best_overall_result,
            "best_parameters": best_overall_params,
            "pareto_front": pareto_front,
            "convergence_reason": summary if decision in {"converged", "failed", "paused"} else None,
        }
        if neutronics_provenance is not None:
            state_patch["neutronics_provenance"] = neutronics_provenance

        # Map each usable result to its SHIFT cross-check entry (by identity)
        # so the returned all_scores list can carry it alongside the scores.
        neutronics_by_id = {
            id(r): entry
            for r, entry in zip(usable_results, neutronics_per_usable)
            if entry is not None
        }

        evaluation = {
            "decision": decision,
            "reason": summary,
            "best_result": best_overall_result,
            "best_parameters": best_overall_params,
            # Best of THIS cycle's flows only — the coordinator records these
            # as the iteration result so per-cycle history reflects what
            # actually ran (the campaign-wide best lives in state_patch).
            "cycle_best_result": best_result,
            "cycle_best_parameters": best_params,
            "cycle_best_scores": best_scores,
            "objective_scores": best_overall_scores,
            "all_scores": [
                {
                    **c,
                    "scores": self._extract_objective_scores(r, objectives) if c["usable"] else {},
                    **(
                        {"neutronics": neutronics_by_id[id(r)]}
                        if id(r) in neutronics_by_id
                        else {}
                    ),
                }
                for r, c in zip(new_results, classified)
            ],
            "next_cycle_parameters": next_params,
            "summary": summary,
            "pareto_front_size": len(pareto_front),
            "pareto_front": pareto_front,
            "weighted_score": weighted_score,
            # Informational SHIFT neutronics cross-check (see _neutronics_crosscheck).
            "neutronics_eval": neutronics_block,
            "state_patch": state_patch,
        }
        # Additive key: present only when the flows carried a recognizable
        # neutronics step, so evaluations without one are byte-identical.
        if neutronics_provenance is not None:
            evaluation["neutronics_provenance"] = neutronics_provenance
        return evaluation

    @action
    async def analyze_results(
        self,
        execution_result: dict,
        objective: str | None = None,
    ) -> dict:
        """Analyze a completed composition execution."""
        objective = objective or "Analyze the workflow results"
        response = await self._reason(
            ANALYSIS_SYSTEM_PROMPT,
            format_analysis_prompt(objective, execution_result),
            max_tokens=1024,
        )
        try:
            return _parse_json_response(response)
        except (json.JSONDecodeError, ValueError):
            outputs = {}
            for step_result in execution_result.get("step_results", {}).values():
                outputs.update(step_result.get("outputs", {}))
            tbr = outputs.get("tbr") or outputs.get("tritium_production_rate")
            achieved = bool(tbr is not None and float(tbr) >= 1.0)
            return {
                "summary": "Workflow completed; structured LLM analysis was unavailable.",
                "objective_achieved": achieved,
                "confidence": 0.5,
                "key_findings": [f"TBR={tbr}" if tbr is not None else "No TBR output found"],
                "recommendations": [],
                "suggested_parameters": {},
            }

    @action
    async def health(self) -> dict:
        """Health check."""
        return {
            "status": "healthy",
            "service": "evaluator",
            "llm_provider": self._llm.name,
            "llm_calls": self._llm_call_count,
        }

    # ------------------------------------------------------------------
    # Evaluation helpers
    # ------------------------------------------------------------------

    def _classify_result(self, result: dict, objectives: dict) -> dict:
        status = result.get("status", "unknown")
        if status in {"error", "failed"}:
            return {
                "usable": False,
                "status": status,
                "reason": result.get("error") or result.get("errors") or "flow failed",
                "flow_id": result.get("flow_id") or result.get("job_id"),
            }
        try:
            self._extract_objective_scores(result, objectives)
        except Exception as exc:
            return {
                "usable": False,
                "status": status,
                "reason": f"objective extraction failed: {exc}",
                "flow_id": result.get("flow_id") or result.get("job_id"),
            }
        return {
            "usable": True,
            "status": status,
            "reason": "usable",
            "flow_id": result.get("flow_id") or result.get("job_id"),
        }

    def _extract_objective_scores(
        self,
        result: dict,
        objectives: dict,
    ) -> dict[str, float]:
        """Extract per-objective scores from a single inner-loop result."""
        outputs = result.get("outputs", {})
        scores: dict[str, float] = {}

        for obj in objectives.get("objectives", []):
            name = obj["name"]
            metric_path = obj.get("metric", "")

            # Resolve metric path (e.g. "outputs.tbr" or shorthand names)
            value = self._resolve_metric(result, outputs, metric_path, name)
            scores[name] = value

        return scores

    def _resolve_metric(
        self, result: dict, outputs: dict, metric_path: str, obj_name: str
    ) -> float:
        """Resolve a dotted metric path or well-known objective name."""
        # Well-known shorthand names
        shorthands: dict[str, str] = {
            "tritium_production": "tbr",
            "heat_transport": "heat_transport_efficiency",
            "neutron_shielding": "neutron_leakage",
        }

        # Try dotted path (e.g. "outputs.tbr")
        if metric_path:
            parts = metric_path.split(".")
            execution_steps = result.get("execution", {}).get("step_results", {})
            node: Any = {
                **result,
                "outputs": outputs,
                "steps": execution_steps or result.get("stage_results", {}),
            }
            for part in parts:
                if isinstance(node, dict):
                    node = node.get(part, None)
                else:
                    node = None
                    break
            if node is not None:
                return float(node)

        # Try shorthand or direct field lookup
        key = shorthands.get(obj_name, obj_name)
        return float(outputs.get(key, 0.0))

    def _select_best(
        self, all_scores: list[dict[str, float]], objectives: dict
    ) -> int:
        """Return the best result index for the configured aggregation."""
        obj_list = objectives.get("objectives", [])
        if not obj_list:
            return 0

        aggregation = objectives.get("aggregation", "weighted_sum")
        if aggregation == "pareto":
            return self._select_pareto_representative(all_scores, obj_list)
        if aggregation == "lexicographic":
            return self._select_lexicographic(all_scores, obj_list)

        best_idx = 0
        best_weighted = float("-inf")

        for idx, scores in enumerate(all_scores):
            weighted = self._weighted_sum(scores, obj_list)
            if weighted > best_weighted:
                best_weighted = weighted
                best_idx = idx

        return best_idx

    def _weighted_sum(self, scores: dict[str, float], obj_list: list[dict]) -> float:
        weighted = 0.0
        for obj in obj_list:
            name = obj["name"]
            weight = float(obj.get("weight", 1.0))
            direction = obj.get("direction", "maximize")
            raw = scores.get(name, 0.0)
            weighted += weight * (raw if direction == "maximize" else -raw)
        return weighted

    def _select_lexicographic(self, all_scores: list[dict[str, float]], obj_list: list[dict]) -> int:
        best_idx = 0
        for idx in range(1, len(all_scores)):
            if self._lexicographic_better(all_scores[idx], all_scores[best_idx], obj_list):
                best_idx = idx
        return best_idx

    def _select_pareto_representative(
        self,
        all_scores: list[dict[str, float]],
        obj_list: list[dict],
    ) -> int:
        non_dominated = []
        for idx, scores in enumerate(all_scores):
            dominated = any(
                other_idx != idx and self._pareto_dominates(other, scores, obj_list)
                for other_idx, other in enumerate(all_scores)
            )
            if not dominated:
                non_dominated.append(idx)
        if not non_dominated:
            return 0
        return max(non_dominated, key=lambda i: self._weighted_sum(all_scores[i], obj_list))

    def _pareto_dominates(
        self,
        left: dict[str, float],
        right: dict[str, float],
        obj_list: list[dict],
    ) -> bool:
        strictly_better = False
        for obj in obj_list:
            name = obj["name"]
            lval = left.get(name, 0.0)
            rval = right.get(name, 0.0)
            if obj.get("direction") == "minimize":
                if lval > rval:
                    return False
                if lval < rval:
                    strictly_better = True
            else:
                if lval < rval:
                    return False
                if lval > rval:
                    strictly_better = True
        return strictly_better

    def _lexicographic_better(
        self,
        left: dict[str, float],
        right: dict[str, float],
        obj_list: list[dict],
    ) -> bool:
        for obj in obj_list:
            name = obj["name"]
            lval = left.get(name, 0.0)
            rval = right.get(name, 0.0)
            if obj.get("direction") == "minimize":
                lval, rval = -lval, -rval
            if lval > rval:
                return True
            if lval < rval:
                return False
        return False

    def _select_best_overall(
        self,
        pairs: list[tuple[dict, dict]],
        objectives: dict,
        fallback: tuple[dict, dict, dict[str, float]],
    ) -> tuple[dict, dict, dict[str, float]]:
        valid = []
        for result, params in pairs:
            if result.get("status") in {"error", "failed"}:
                continue
            scores = self._extract_objective_scores(result, objectives)
            valid.append((result, params, scores))
        if not valid:
            return fallback
        idx = self._select_best([scores for _, _, scores in valid], objectives)
        return valid[idx]

    def _build_pareto_front(
        self,
        pairs: list[tuple[dict, dict]],
        objectives: dict,
    ) -> list[dict]:
        obj_list = objectives.get("objectives", [])
        if not obj_list:
            return []

        candidates = []
        for result, params in pairs:
            if result.get("status") in {"error", "failed"}:
                continue
            scores = self._extract_objective_scores(result, objectives)
            candidates.append({"result": result, "parameters": params, "scores": scores})

        front = []
        for idx, candidate in enumerate(candidates):
            dominated = any(
                other_idx != idx
                and self._pareto_dominates(other["scores"], candidate["scores"], obj_list)
                for other_idx, other in enumerate(candidates)
            )
            if not dominated:
                front.append({
                    "scores": candidate["scores"],
                    "parameters": candidate["parameters"],
                    "flow_id": candidate["result"].get("flow_id"),
                })
        return front

    def _build_parallel_summary(
        self,
        results: list[dict],
        all_scores: list[dict[str, float]],
        best_idx: int,
        objectives: dict,
        neutronics: list[dict | None] | None = None,
    ) -> list[dict] | None:
        """Build per-variation summary list for LLM context."""
        if len(results) <= 1:
            return None

        obj_list = objectives.get("objectives", [])
        summary = []
        for idx, (result, scores) in enumerate(zip(results, all_scores)):
            weighted = self._weighted_sum(scores, obj_list)
            entry = {
                "variation": idx + 1,
                "parameters": result.get("parameters", {}),
                "scores": scores,
                "weighted_score": round(weighted, 4),
                "is_best": idx == best_idx,
            }
            if neutronics and idx < len(neutronics) and neutronics[idx]:
                ratio = neutronics[idx].get("shift_tritium_ratio")
                if ratio is not None:
                    entry["shift_tritium_ratio"] = ratio
            summary.append(entry)
        return summary

    # ------------------------------------------------------------------
    # SHIFT neutronics cross-check (additional, informational)
    # ------------------------------------------------------------------

    @staticmethod
    def _neutronics_provenance_from_results(results: list[dict]) -> dict | None:
        """Scan results' ``stage_results`` for the neutronics backends used.

        Chemistry, quantum and data steps also use the name ``surrogate``.
        Require a neutronics step ID or TBR output for that ambiguous label.
        The compact flow provenance survives removal of detailed stage results.

        Returns ``{"backends": sorted list, "synthetic": bool}`` or ``None``
        when no neutronics step was found. Purely informational — never feeds
        into scoring, best-selection, or the decision.
        """
        neutronics_step_ids = {"screening-neutronics", "shift-neutronics"}
        backends: set[str] = set()
        found = False
        for result in results or []:
            provenance = result.get("provenance")
            substitutions = provenance.get("surrogate_steps") if isinstance(provenance, dict) else None
            if isinstance(substitutions, dict) and any(
                isinstance(s, dict) and s.get("requested_backend") == "splash_neutronics"
                for s in substitutions.values()
            ):
                found = True
                backends.add("surrogate")
            stage_results = result.get("stage_results")
            if not isinstance(stage_results, dict):
                continue
            for step_id, step in stage_results.items():
                if not isinstance(step, dict):
                    continue
                metrics = step.get("metrics")
                backend = ""
                if isinstance(metrics, dict):
                    backend = str(metrics.get("backend") or "")
                outputs = step.get("outputs") or {}
                is_neutronics = (
                    step_id in neutronics_step_ids
                    or backend.startswith("shift")
                    or backend in {"openmc", "splash_neutronics"}
                    or (backend == "surrogate" and "tbr" in outputs)
                )
                if not is_neutronics:
                    continue
                found = True
                if backend:
                    backends.add(backend)
        if not found:
            return None
        backend_list = sorted(backends)
        synthetic = any(
            "synthetic" in b or b == "surrogate" for b in backend_list
        )
        return {"backends": backend_list, "synthetic": synthetic}

    def _get_neutronics_eval(self) -> Any:
        """Return the SHIFT cross-check adapter (resolved lazily, cached).

        ``None`` means the cross-check is disabled or unavailable; the result
        (including a ``None`` outcome) is cached so resolution runs once.
        """
        if self._neutronics_eval is _NEUTRONICS_EVAL_UNSET:
            try:
                from ..neutronics_eval import create_neutronics_eval

                self._neutronics_eval = create_neutronics_eval(verbose=self._verbose)
            except Exception as exc:
                if self._verbose:
                    print(f"[Evaluator] SHIFT cross-check unavailable: {exc}")
                self._neutronics_eval = None
        return self._neutronics_eval

    def _neutronics_crosscheck(
        self,
        usable_results: list[dict],
        best_idx: int,
    ) -> tuple[dict, list[dict | None]]:
        """Cross-check each usable result against the SHIFT tritium ratio.

        Returns ``(block, per_result)`` where ``block`` is the top-level
        ``neutronics_eval`` summary and ``per_result`` is aligned with
        ``usable_results``. Purely informational: any failure disables the
        check for this batch and leaves the rest of evaluation untouched.
        """
        evaluator = self._get_neutronics_eval()
        if evaluator is None:
            return (
                {"enabled": False, "reason": "SHIFT cross-check disabled or unavailable"},
                [None] * len(usable_results),
            )

        per_result: list[dict | None] = []
        results_out: list[dict] = []
        try:
            for result in usable_results:
                entry = evaluator.evaluate_result(
                    result.get("parameters", {}), result.get("outputs", {})
                )
                per_result.append(entry)
                results_out.append({"flow_id": result.get("flow_id"), **entry})
        except Exception as exc:
            if self._verbose:
                print(f"[Evaluator] SHIFT cross-check failed ({exc}); skipping for this batch")
            return (
                {"enabled": False, "reason": f"cross-check error: {exc}"},
                [None] * len(usable_results),
            )

        best_block = None
        if 0 <= best_idx < len(per_result) and per_result[best_idx] is not None:
            best_block = dict(per_result[best_idx])
            try:
                best_block["flux_profile"] = evaluator.flux_profile(
                    best_block["li6_used"], best_block["be_multiplier_used"]
                )
            except Exception as exc:
                if self._verbose:
                    print(f"[Evaluator] SHIFT flux profile unavailable: {exc}")

        block = {
            "enabled": True,
            "source": getattr(evaluator, "source", None),
            "provenance": getattr(evaluator, "provenance", "shift-h5"),
            "results": results_out,
            "best": best_block,
        }
        return block, per_result

    # ------------------------------------------------------------------
    # LLM reasoning  (migrated from DirectorAgent._plan_beck_next_cycle)
    # ------------------------------------------------------------------

    async def _llm_evaluate(
        self,
        cycle_number: int,
        best_result: dict,
        objective_scores: dict[str, float],
        objectives: dict,
        constraints: dict,
        campaign_history: list[dict],
        parallel_summary: list[dict] | None,
    ) -> dict:
        """Call LLM to decide whether to continue, converge, or fail."""
        user_prompt = format_beck_cycle_prompt(
            cycle_number=cycle_number,
            stage_results=best_result.get("stage_results", {}),
            multi_objective=objectives,
            objective_scores=objective_scores,
            constraints=constraints,
            history=campaign_history,
            parallel_results=parallel_summary,
        )

        response = await self._reason(
            BECK_CYCLE_DECISION_PROMPT, user_prompt, max_tokens=1024
        )

        try:
            return _parse_json_response(response)
        except (json.JSONDecodeError, ValueError):
            # Graceful fallback
            if cycle_number >= constraints.get("max_cycles", 10):
                return {
                    "decision": "converged",
                    "reason": "Max cycles reached",
                    "next_cycle_parameters": {},
                }
            return {
                "decision": "continue",
                "reason": "Could not parse LLM response; continuing",
                "next_cycle_parameters": {},
            }

    async def _reason(self, system: str, user: str, max_tokens: int = 1024) -> str:
        """Async LLM call via the existing LLMProvider abstraction."""
        import time

        self._llm_call_count += 1
        call_id = self._llm_call_count

        if self._verbose:
            print(f"[Evaluator] Calling {self._llm.name} (call #{call_id})…")

        start = time.time()
        response = await asyncio.to_thread(
            self._llm.complete,
            system=system,
            user=user,
            max_tokens=max_tokens,
        )
        elapsed_ms = (time.time() - start) * 1000

        if self._log_llm:
            print(f"[Evaluator LLM #{call_id}] {len(response)} chars in {elapsed_ms:.0f}ms")

        return response


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_json_response(text: str) -> dict:
    """Parse JSON from an LLM response, handling markdown code fences."""
    text = text.strip()
    match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if match:
        return json.loads(match.group(1))
    start = text.find("{")
    if start != -1:
        depth = 0
        for i, char in enumerate(text[start:], start):
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return json.loads(text[start : i + 1])
    return json.loads(text)

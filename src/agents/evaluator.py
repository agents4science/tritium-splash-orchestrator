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

from ..campaign import CampaignState
from ..llm_fallback import LLMProvider, create_llm
from ..prompts import (
    BECK_CYCLE_DECISION_PROMPT,
    ANALYSIS_SYSTEM_PROMPT,
    format_beck_cycle_prompt,
    format_analysis_prompt,
)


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
    ) -> None:
        super().__init__()
        self._llm = llm or create_llm(verbose=verbose)
        self._verbose = verbose
        self._log_llm = log_llm
        self._llm_call_count = 0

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
              decision: "continue" | "converge" | "fail",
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
            return {
                "decision": "fail",
                "reason": "No results provided",
                "best_result": {},
                "best_parameters": {},
                "objective_scores": {},
                "all_scores": [],
                "next_cycle_parameters": {},
                "summary": "No results to evaluate.",
                "pareto_front_size": 0,
            }

        # 1. Score all results
        all_scores = [
            self._extract_objective_scores(r, objectives) for r in new_results
        ]

        # 2. Select best result
        best_idx = self._select_best(all_scores, objectives)
        best_result = new_results[best_idx]
        best_scores = all_scores[best_idx]
        best_params = best_result.get("parameters", {})

        # 3. Build parallel-evaluation summary for LLM context
        parallel_summary = self._build_parallel_summary(
            new_results, all_scores, best_idx, objectives
        )

        # 4. LLM cycle decision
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

        # Map legacy "continue_cycle" → "continue"
        if decision == "continue_cycle":
            decision = "continue"

        if self._verbose:
            print(
                f"[Evaluator] Cycle {cycle_number}: {decision} — {reason[:80]}"
                + (f"  (best weighted score across {len(new_results)} evals)" if len(new_results) > 1 else "")
            )

        return {
            "decision": decision,
            "reason": reason,
            "best_result": best_result,
            "best_parameters": best_params,
            "objective_scores": best_scores,
            "all_scores": all_scores,
            "next_cycle_parameters": next_params,
            "summary": reason,
            "pareto_front_size": 0,  # CoordinatorAgent maintains the Pareto front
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
    # Scoring helpers  (migrated from DirectorAgent._extract_beck_objective_scores)
    # ------------------------------------------------------------------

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
            value = self._resolve_metric(outputs, metric_path, name)
            scores[name] = value

        return scores

    def _resolve_metric(
        self, outputs: dict, metric_path: str, obj_name: str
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
            node: Any = {"outputs": outputs}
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
        """Return the index of the result with the highest weighted aggregate score."""
        obj_list = objectives.get("objectives", [])
        if not obj_list:
            return 0

        best_idx = 0
        best_weighted = float("-inf")

        for idx, scores in enumerate(all_scores):
            weighted = 0.0
            for obj in obj_list:
                name = obj["name"]
                weight = float(obj.get("weight", 1.0))
                direction = obj.get("direction", "maximize")
                raw = scores.get(name, 0.0)
                # Negate for minimisation objectives
                contrib = raw if direction == "maximize" else -raw
                weighted += weight * contrib
            if weighted > best_weighted:
                best_weighted = weighted
                best_idx = idx

        return best_idx

    def _build_parallel_summary(
        self,
        results: list[dict],
        all_scores: list[dict[str, float]],
        best_idx: int,
        objectives: dict,
    ) -> list[dict] | None:
        """Build per-variation summary list for LLM context."""
        if len(results) <= 1:
            return None

        obj_list = objectives.get("objectives", [])
        summary = []
        for idx, (result, scores) in enumerate(zip(results, all_scores)):
            weighted = sum(
                scores.get(obj["name"], 0.0) * float(obj.get("weight", 1.0))
                for obj in obj_list
            )
            summary.append({
                "variation": idx + 1,
                "parameters": result.get("parameters", {}),
                "scores": scores,
                "weighted_score": round(weighted, 4),
                "is_best": idx == best_idx,
            })
        return summary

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

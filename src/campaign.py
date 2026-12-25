"""Campaign state management for autonomous optimization loops."""

import json
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass
class IterationRecord:
    """Record of a single iteration in a campaign."""

    iteration: int
    parameters: dict
    composition_id: str
    execution_id: str
    result: dict
    analysis: dict
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "IterationRecord":
        return cls(**data)


@dataclass
class TraceEntry:
    """A single trace entry for agent/LLM activity logging."""

    timestamp: str
    entry_type: str  # "agent_action", "llm_call", "stage_start", "stage_end"
    cycle: int | None = None
    stage: str | None = None

    # For agent actions
    agent: str | None = None
    action: str | None = None
    parameters: dict | None = None
    result_summary: str | None = None
    duration_ms: float | None = None

    # For LLM calls
    llm_provider: str | None = None
    system_prompt: str | None = None
    user_prompt: str | None = None
    response: str | None = None
    token_estimate: int | None = None

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v is not None}

    @classmethod
    def from_dict(cls, data: dict) -> "TraceEntry":
        return cls(**data)


@dataclass
class CampaignState:
    """Persistent state for an autonomous optimization campaign.

    Tracks the objective, constraints, history of iterations,
    and current best result for resumable campaigns.

    Supports both single-objective (TBR maximization) and multi-objective
    optimization with weighted aggregation or Pareto dominance.
    """

    id: str
    objective: str
    constraints: dict
    status: str  # "running", "converged", "failed", "paused"
    iteration: int = 0
    history: list[dict] = field(default_factory=list)
    best_result: dict | None = None
    best_parameters: dict | None = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    convergence_reason: str | None = None
    # Multi-objective optimization support
    multi_objective: dict | None = None  # {objectives: [...], aggregation: "weighted_sum"}
    pareto_front: list[dict] = field(default_factory=list)  # Non-dominated solutions
    # Detailed trace log for agent/LLM activity
    trace_log: list[dict] = field(default_factory=list)
    # Search space the campaign explores (persisted so --resume can continue
    # without the original --campaign-config).
    search_space: dict | None = None
    # Campaign JSON schema version. External consumers (e.g. VISTA reads
    # campaign-*.json from the filesystem) rely on additive-only evolution;
    # bump this on any non-additive change.
    schema_version: int = 1
    # Informational neutronics data provenance for the campaign
    # ({"backends": [...], "synthetic": bool}); set via evaluator state_patch.
    neutronics_provenance: dict | None = None

    @classmethod
    def create(
        cls,
        objective: str,
        constraints: dict | None = None,
    ) -> "CampaignState":
        """Create a new campaign."""
        return cls(
            id=str(uuid.uuid4())[:8],
            objective=objective,
            constraints=constraints or {},
            status="running",
        )

    @classmethod
    def load(cls, path: Path) -> "CampaignState":
        """Load campaign state from JSON file.

        Key-filtered for compatibility: older JSONs missing newer fields get
        dataclass defaults; newer JSONs with unknown fields load cleanly.
        """
        with open(path) as f:
            data = json.load(f)
        return cls.load_dict(data)

    @classmethod
    def load_dict(cls, data: dict) -> "CampaignState":
        """Rebuild a CampaignState from a plain dict (same key filter as load)."""
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in data.items() if k in known})

    def save(self, directory: Path) -> Path:
        """Save campaign state to JSON file."""
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)

        self.updated_at = datetime.now(timezone.utc).isoformat()

        path = directory / f"campaign-{self.id}.json"
        with open(path, "w") as f:
            json.dump(asdict(self), f, indent=2, default=str)

        return path

    def add_iteration(
        self,
        parameters: dict,
        composition_id: str,
        execution_id: str,
        result: dict,
        analysis: dict,
    ) -> None:
        """Record an iteration."""
        self.iteration += 1

        record = IterationRecord(
            iteration=self.iteration,
            parameters=parameters,
            composition_id=composition_id,
            execution_id=execution_id,
            result=result,
            analysis=analysis,
        )

        self.history.append(record.to_dict())

        # Best-result and Pareto updates are evaluator-owned in the new
        # architecture. Coordinator applies evaluator-returned state patches.

    def _is_better(self, result: dict) -> bool:
        """Check if result is better than current best.

        Supports multi-objective optimization with configurable aggregation.
        Falls back to single-objective TBR maximization if multi_objective not set.
        """
        if self.best_result is None:
            return True

        # Multi-objective mode
        if self.multi_objective:
            return self._is_better_multi(result)

        # Legacy single-objective TBR mode
        new_tbr = self._extract_tbr(result)
        best_tbr = self._extract_tbr(self.best_result)

        if new_tbr is None:
            return False
        if best_tbr is None:
            return True

        return new_tbr > best_tbr

    def _is_better_multi(self, result: dict) -> bool:
        """Multi-objective comparison using configured aggregation."""
        objectives = self.multi_objective.get("objectives", [])
        aggregation = self.multi_objective.get("aggregation", "weighted_sum")

        new_scores = self._extract_objective_scores(result, objectives)
        best_scores = self._extract_objective_scores(self.best_result, objectives)

        if aggregation == "weighted_sum":
            return self._weighted_sum(new_scores, objectives) > self._weighted_sum(best_scores, objectives)
        elif aggregation == "pareto":
            return self._pareto_dominates(new_scores, best_scores, objectives)
        elif aggregation == "lexicographic":
            return self._lexicographic_better(new_scores, best_scores, objectives)

        # Default to weighted sum
        return self._weighted_sum(new_scores, objectives) > self._weighted_sum(best_scores, objectives)

    def _extract_objective_scores(self, result: dict, objectives: list[dict]) -> dict[str, float | None]:
        """Extract metric values for each objective from result."""
        scores = {}
        for obj in objectives:
            metric_path = obj["metric"].split(".")
            value = self._resolve_metric_path(result, metric_path)
            scores[obj["name"]] = value
        return scores

    def _resolve_metric_path(self, result: dict, path: list[str]) -> float | None:
        """Resolve metric path like ['steps', 'neutronics', 'outputs', 'tbr']."""
        value = result
        for key in path:
            if isinstance(value, dict) and key in value:
                value = value[key]
            else:
                return None
        return value if isinstance(value, (int, float)) else None

    def _weighted_sum(self, scores: dict[str, float | None], objectives: list[dict]) -> float:
        """Calculate weighted sum of normalized objectives."""
        total = 0.0
        for obj in objectives:
            value = scores.get(obj["name"])
            if value is None:
                continue
            # Normalize direction (minimize -> negate)
            if obj.get("direction") == "minimize":
                value = -value
            total += obj.get("weight", 1.0) * value
        return total

    def _pareto_dominates(
        self,
        new_scores: dict[str, float | None],
        best_scores: dict[str, float | None],
        objectives: list[dict],
    ) -> bool:
        """Check if new solution Pareto-dominates best.

        A solution dominates another if it is at least as good in all
        objectives and strictly better in at least one.
        """
        dominated_in_one = False
        for obj in objectives:
            new_val = new_scores.get(obj["name"])
            best_val = best_scores.get(obj["name"])

            if new_val is None or best_val is None:
                continue

            if obj.get("direction") == "minimize":
                if new_val > best_val:
                    return False  # Worse in this objective
                if new_val < best_val:
                    dominated_in_one = True
            else:  # maximize
                if new_val < best_val:
                    return False  # Worse in this objective
                if new_val > best_val:
                    dominated_in_one = True

        return dominated_in_one

    def _lexicographic_better(
        self,
        new_scores: dict[str, float | None],
        best_scores: dict[str, float | None],
        objectives: list[dict],
    ) -> bool:
        """Lexicographic comparison: compare by first objective, then second, etc."""
        for obj in objectives:
            new_val = new_scores.get(obj["name"])
            best_val = best_scores.get(obj["name"])

            if new_val is None or best_val is None:
                continue

            # Normalize for direction
            if obj.get("direction") == "minimize":
                new_val, best_val = -new_val, -best_val

            if new_val > best_val:
                return True
            if new_val < best_val:
                return False

        return False  # Equal in all objectives

    def check_constraints_met(self, result: dict) -> tuple[bool, list[str]]:
        """Check if hard constraints are satisfied.

        Returns:
            Tuple of (all_met: bool, violations: list of violation descriptions)
        """
        if not self.multi_objective:
            return True, []

        violations = []
        for obj in self.multi_objective.get("objectives", []):
            if obj.get("constraint_type") != "hard":
                continue

            threshold = obj.get("threshold")
            if threshold is None:
                continue

            metric_path = obj["metric"].split(".")
            value = self._resolve_metric_path(result, metric_path)
            if value is None:
                continue

            if obj.get("direction") == "maximize" and value < threshold:
                violations.append(f"{obj['name']}: {value:.4f} < {threshold} (required)")
            elif obj.get("direction") == "minimize" and value > threshold:
                violations.append(f"{obj['name']}: {value:.4f} > {threshold} (required)")

        return len(violations) == 0, violations

    def update_pareto_front(self, result: dict, parameters: dict) -> bool:
        """Update Pareto front with new solution if non-dominated.

        Returns:
            True if solution was added to Pareto front
        """
        if not self.multi_objective:
            return False

        objectives = self.multi_objective.get("objectives", [])
        new_scores = self._extract_objective_scores(result, objectives)

        # Check if dominated by any existing solution
        for existing in self.pareto_front:
            existing_scores = existing.get("scores", {})
            if self._pareto_dominates(existing_scores, new_scores, objectives):
                return False  # New solution is dominated

        # Remove any solutions dominated by the new one
        self.pareto_front = [
            existing for existing in self.pareto_front
            if not self._pareto_dominates(new_scores, existing.get("scores", {}), objectives)
        ]

        # Add new solution
        self.pareto_front.append({
            "scores": new_scores,
            "parameters": parameters,
            "iteration": self.iteration,
        })

        return True

    def _extract_tbr(self, result: dict) -> float | None:
        """Extract TBR value from result dict."""
        # Try various paths where TBR might be stored
        if "tbr" in result:
            return result["tbr"]
        if "outputs" in result and "tbr" in result["outputs"]:
            return result["outputs"]["tbr"]
        if "step_results" in result:
            tbr_step = result["step_results"].get("tbr-calculation", {})
            outputs = tbr_step.get("outputs", {})
            if "tbr" in outputs:
                return outputs["tbr"]
        return None

    def add_trace(
        self,
        entry_type: str,
        cycle: int | None = None,
        stage: str | None = None,
        agent: str | None = None,
        action: str | None = None,
        parameters: dict | None = None,
        result_summary: str | None = None,
        duration_ms: float | None = None,
        llm_provider: str | None = None,
        system_prompt: str | None = None,
        user_prompt: str | None = None,
        response: str | None = None,
        token_estimate: int | None = None,
    ) -> None:
        """Add a trace entry to the log."""
        entry = TraceEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            entry_type=entry_type,
            cycle=cycle,
            stage=stage,
            agent=agent,
            action=action,
            parameters=parameters,
            result_summary=result_summary,
            duration_ms=duration_ms,
            llm_provider=llm_provider,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response=response,
            token_estimate=token_estimate,
        )
        self.trace_log.append(entry.to_dict())

    def add_llm_trace(
        self,
        provider: str,
        system_prompt: str,
        user_prompt: str,
        response: str,
        cycle: int | None = None,
        stage: str | None = None,
        duration_ms: float | None = None,
    ) -> None:
        """Convenience method to add an LLM call trace."""
        # Estimate tokens (rough: 4 chars per token)
        total_chars = len(system_prompt) + len(user_prompt) + len(response)
        token_estimate = total_chars // 4

        self.add_trace(
            entry_type="llm_call",
            cycle=cycle,
            stage=stage,
            llm_provider=provider,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            response=response,
            token_estimate=token_estimate,
            duration_ms=duration_ms,
        )

    def add_agent_trace(
        self,
        agent: str,
        action: str,
        parameters: dict | None = None,
        result_summary: str | None = None,
        cycle: int | None = None,
        stage: str | None = None,
        duration_ms: float | None = None,
    ) -> None:
        """Convenience method to add an agent action trace."""
        self.add_trace(
            entry_type="agent_action",
            cycle=cycle,
            stage=stage,
            agent=agent,
            action=action,
            parameters=parameters,
            result_summary=result_summary,
            duration_ms=duration_ms,
        )

    def add_stage_trace(
        self,
        stage: str,
        event: str,  # "start" or "end"
        cycle: int | None = None,
        result_summary: str | None = None,
    ) -> None:
        """Convenience method to add a stage start/end trace."""
        self.add_trace(
            entry_type=f"stage_{event}",
            cycle=cycle,
            stage=stage,
            result_summary=result_summary,
        )

    def get_trace_summary(self) -> dict:
        """Get summary statistics of trace log."""
        llm_calls = [t for t in self.trace_log if t.get("entry_type") == "llm_call"]
        agent_actions = [t for t in self.trace_log if t.get("entry_type") == "agent_action"]

        total_tokens = sum(t.get("token_estimate", 0) for t in llm_calls)
        total_llm_time = sum(t.get("duration_ms", 0) for t in llm_calls)

        return {
            "total_entries": len(self.trace_log),
            "llm_calls": len(llm_calls),
            "agent_actions": len(agent_actions),
            "estimated_tokens": total_tokens,
            "llm_time_ms": total_llm_time,
        }

    def mark_converged(self, reason: str) -> None:
        """Mark campaign as successfully converged."""
        self.status = "converged"
        self.convergence_reason = reason

    def mark_failed(self, reason: str) -> None:
        """Mark campaign as failed."""
        self.status = "failed"
        self.convergence_reason = reason

    def mark_paused(self) -> None:
        """Mark campaign as paused (can be resumed)."""
        self.status = "paused"

    def can_continue(self) -> bool:
        """Check if campaign can continue."""
        if self.status in ("converged", "failed"):
            return False

        max_iterations = self.constraints.get("max_iterations", 100)
        if self.iteration >= max_iterations:
            return False

        return True

    def get_summary(self) -> dict:
        """Get a summary of campaign progress."""
        summary = {
            "id": self.id,
            "objective": self.objective,
            "status": self.status,
            "iteration": self.iteration,
            "best_tbr": self._extract_tbr(self.best_result) if self.best_result else None,
            "best_parameters": self.best_parameters,
            "constraints": self.constraints,
        }

        provenance = (self.best_result or {}).get("provenance")
        if isinstance(provenance, dict) and provenance.get("surrogate_steps"):
            summary["best_surrogate_steps"] = provenance["surrogate_steps"]

        # Add multi-objective info if configured
        if self.multi_objective and self.best_result:
            objectives = self.multi_objective.get("objectives", [])
            summary["best_scores"] = self._extract_objective_scores(self.best_result, objectives)
            summary["weighted_score"] = self._weighted_sum(summary["best_scores"], objectives)
            summary["pareto_front_size"] = len(self.pareto_front)

        return summary

    def to_prompt_context(self) -> str:
        """Format campaign state for LLM context."""
        lines = [
            f"Campaign ID: {self.id}",
            f"Objective: {self.objective}",
            f"Status: {self.status}",
            f"Iteration: {self.iteration}",
            f"Constraints: {json.dumps(self.constraints)}",
        ]

        if self.multi_objective:
            lines.append("\nMulti-objective configuration:")
            lines.append(f"  Aggregation: {self.multi_objective.get('aggregation', 'weighted_sum')}")
            for obj in self.multi_objective.get("objectives", []):
                constraint = f" (threshold: {obj['threshold']})" if obj.get("threshold") else ""
                lines.append(f"  - {obj['name']}: {obj['direction']} (weight={obj.get('weight', 1.0)}){constraint}")

        if self.best_result:
            best_tbr = self._extract_tbr(self.best_result)
            lines.append(f"\nBest TBR so far: {best_tbr}")
            lines.append(f"Best parameters: {json.dumps(self.best_parameters)}")

            if self.multi_objective:
                objectives = self.multi_objective.get("objectives", [])
                scores = self._extract_objective_scores(self.best_result, objectives)
                lines.append(f"Best objective scores: {json.dumps(scores)}")
                lines.append(f"Weighted score: {self._weighted_sum(scores, objectives):.4f}")

        if self.pareto_front:
            lines.append(f"\nPareto front size: {len(self.pareto_front)}")

        if self.history:
            lines.append("\nRecent history:")
            for record in self.history[-3:]:
                tbr = self._extract_tbr(record.get("result", {}))
                params = record.get("parameters", {})
                lines.append(f"  Iteration {record['iteration']}: TBR={tbr}, params={params}")

        return "\n".join(lines)


def list_campaigns(directory: Path) -> list[dict]:
    """List all campaigns in a directory."""
    directory = Path(directory)
    if not directory.exists():
        return []

    campaigns = []
    for path in directory.glob("campaign-*.json"):
        try:
            state = CampaignState.load(path)
            campaigns.append({
                "path": str(path),
                **state.get_summary(),
            })
        except Exception as e:
            campaigns.append({
                "path": str(path),
                "error": str(e),
            })

    return sorted(campaigns, key=lambda x: x.get("updated_at", ""), reverse=True)

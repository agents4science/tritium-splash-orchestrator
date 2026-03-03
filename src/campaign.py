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
class CampaignState:
    """Persistent state for an autonomous optimization campaign.

    Tracks the objective, constraints, history of iterations,
    and current best result for resumable campaigns.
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
        """Load campaign state from JSON file."""
        with open(path) as f:
            data = json.load(f)
        return cls(**data)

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

        # Update best if this is better
        if self._is_better(result):
            self.best_result = result
            self.best_parameters = parameters

    def _is_better(self, result: dict) -> bool:
        """Check if result is better than current best.

        For TBR optimization, higher is better.
        """
        if self.best_result is None:
            return True

        new_tbr = self._extract_tbr(result)
        best_tbr = self._extract_tbr(self.best_result)

        if new_tbr is None:
            return False
        if best_tbr is None:
            return True

        return new_tbr > best_tbr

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
        return {
            "id": self.id,
            "objective": self.objective,
            "status": self.status,
            "iteration": self.iteration,
            "best_tbr": self._extract_tbr(self.best_result) if self.best_result else None,
            "best_parameters": self.best_parameters,
            "constraints": self.constraints,
        }

    def to_prompt_context(self) -> str:
        """Format campaign state for LLM context."""
        lines = [
            f"Campaign ID: {self.id}",
            f"Objective: {self.objective}",
            f"Status: {self.status}",
            f"Iteration: {self.iteration}",
            f"Constraints: {json.dumps(self.constraints)}",
        ]

        if self.best_result:
            best_tbr = self._extract_tbr(self.best_result)
            lines.append(f"Best TBR so far: {best_tbr}")
            lines.append(f"Best parameters: {json.dumps(self.best_parameters)}")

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

"""Base class for autonomous agents with LLM-powered decision making.

Autonomous agents can:
1. Consult an LLM to decide how to process work
2. Maintain stateful memory of jobs and outcomes
3. Learn from experience to improve over time

Example usage:
    class ChemistryAgent(AutonomousAgent):
        async def decide_batch_strategy(self, jobs: list[dict]) -> str:
            return await self.consult_llm(
                "Given these chemistry jobs, should I batch them or run sequentially?",
                context={"jobs": jobs, "history": self.get_recent_outcomes()}
            )
"""

import json
import os
from abc import abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from academy.agent import Agent, action


@dataclass
class JobRecord:
    """Record of a completed job for learning."""
    job_id: str
    job_type: str
    parameters: dict
    outcome: str  # "success", "failure", "timeout"
    duration_s: float
    resources_used: dict
    error_message: str | None = None
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())


@dataclass
class AgentMemory:
    """Persistent memory for an autonomous agent."""
    agent_name: str
    job_history: list[JobRecord] = field(default_factory=list)
    learned_patterns: dict = field(default_factory=dict)
    performance_stats: dict = field(default_factory=dict)

    def add_job(self, record: JobRecord):
        """Add a job to history, keeping last 1000."""
        self.job_history.append(record)
        if len(self.job_history) > 1000:
            self.job_history = self.job_history[-1000:]
        self._update_stats(record)

    def _update_stats(self, record: JobRecord):
        """Update performance statistics."""
        job_type = record.job_type
        if job_type not in self.performance_stats:
            self.performance_stats[job_type] = {
                "total": 0, "success": 0, "failure": 0,
                "avg_duration": 0.0
            }
        stats = self.performance_stats[job_type]
        stats["total"] += 1
        stats[record.outcome] = stats.get(record.outcome, 0) + 1
        # Running average of duration
        n = stats["total"]
        stats["avg_duration"] = (stats["avg_duration"] * (n-1) + record.duration_s) / n

    def get_success_rate(self, job_type: str) -> float:
        """Get success rate for a job type."""
        stats = self.performance_stats.get(job_type, {})
        total = stats.get("total", 0)
        if total == 0:
            return 0.0
        return stats.get("success", 0) / total

    def get_recent_failures(self, job_type: str, limit: int = 10) -> list[JobRecord]:
        """Get recent failures for analysis."""
        failures = [
            j for j in reversed(self.job_history)
            if j.job_type == job_type and j.outcome == "failure"
        ]
        return failures[:limit]

    def to_dict(self) -> dict:
        """Serialize to dict for persistence."""
        return {
            "agent_name": self.agent_name,
            "job_history": [
                {
                    "job_id": j.job_id,
                    "job_type": j.job_type,
                    "parameters": j.parameters,
                    "outcome": j.outcome,
                    "duration_s": j.duration_s,
                    "resources_used": j.resources_used,
                    "error_message": j.error_message,
                    "timestamp": j.timestamp,
                }
                for j in self.job_history
            ],
            "learned_patterns": self.learned_patterns,
            "performance_stats": self.performance_stats,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "AgentMemory":
        """Deserialize from dict."""
        memory = cls(agent_name=data["agent_name"])
        memory.job_history = [
            JobRecord(**j) for j in data.get("job_history", [])
        ]
        memory.learned_patterns = data.get("learned_patterns", {})
        memory.performance_stats = data.get("performance_stats", {})
        return memory


class AutonomousAgent(Agent):
    """Base class for agents with LLM-powered autonomous decision making.

    Subclasses should:
    1. Call super().__init__() in their __init__
    2. Use self.consult_llm() for decisions
    3. Call self.record_job_outcome() after jobs complete
    """

    def __init__(self, agent_name: str):
        super().__init__()
        self._agent_name = agent_name
        self._memory = AgentMemory(agent_name=agent_name)
        self._llm = None
        # Default to project storage on Eagle filesystem
        self._state_dir = Path(os.environ.get(
            "SPLASH_AGENT_STATE_DIR",
            "/eagle/projects/AuroraGPT/foster/Splash/agent_state"
        ))
        self._load_state()

    def _get_llm(self):
        """Lazy-load LLM client."""
        if self._llm is None:
            from ...llm_fallback import create_llm
            self._llm = create_llm(verbose=False)
            print(f"[{self._agent_name}] LLM: {self._llm.name}")
        return self._llm

    def _load_state(self):
        """Load persisted state if available."""
        state_file = self._state_dir / f"{self._agent_name}_memory.json"
        if state_file.exists():
            try:
                with open(state_file) as f:
                    data = json.load(f)
                self._memory = AgentMemory.from_dict(data)
                jobs = len(self._memory.job_history)
                stats = self._memory.performance_stats
                print(f"[{self._agent_name}] Restored state: {jobs} jobs in history")
                for job_type, s in stats.items():
                    rate = s.get("success", 0) / s.get("total", 1) * 100
                    print(f"[{self._agent_name}]   {job_type}: {s['total']} jobs, {rate:.0f}% success")
            except Exception as e:
                print(f"[{self._agent_name}] Could not load state: {e}")
        else:
            print(f"[{self._agent_name}] Starting fresh (no prior state)")

    def _save_state(self):
        """Persist current state."""
        self._state_dir.mkdir(parents=True, exist_ok=True)
        state_file = self._state_dir / f"{self._agent_name}_memory.json"
        try:
            with open(state_file, "w") as f:
                json.dump(self._memory.to_dict(), f, indent=2)
        except Exception as e:
            print(f"[{self._agent_name}] Could not save state: {e}")

    async def consult_llm(
        self,
        question: str,
        context: dict | None = None,
        max_tokens: int = 500,
    ) -> str:
        """Consult the LLM for a decision.

        Args:
            question: The decision question to ask
            context: Relevant context (job details, history, etc.)
            max_tokens: Maximum response length

        Returns:
            LLM's response/recommendation
        """
        llm = self._get_llm()

        system_prompt = f"""You are an autonomous {self._agent_name} agent running on HPC.
Your role is to make tactical decisions about job execution, resource allocation,
and error recovery. Be concise and actionable.

Performance stats: {json.dumps(self._memory.performance_stats, indent=2)}
"""

        user_prompt = question
        if context:
            user_prompt += f"\n\nContext:\n{json.dumps(context, indent=2)}"

        try:
            response = llm.complete(
                system=system_prompt,
                user=user_prompt,
                max_tokens=max_tokens,
            )
            return response
        except Exception as e:
            print(f"[{self._agent_name}] LLM error: {e}")
            return f"Error consulting LLM: {e}"

    def record_job_outcome(
        self,
        job_id: str,
        job_type: str,
        parameters: dict,
        outcome: str,
        duration_s: float,
        resources_used: dict | None = None,
        error_message: str | None = None,
    ):
        """Record a job outcome for learning.

        Call this after every job completes (success or failure).
        """
        record = JobRecord(
            job_id=job_id,
            job_type=job_type,
            parameters=parameters,
            outcome=outcome,
            duration_s=duration_s,
            resources_used=resources_used or {},
            error_message=error_message,
        )
        self._memory.add_job(record)
        self._save_state()

    def get_success_rate(self, job_type: str) -> float:
        """Get historical success rate for a job type."""
        return self._memory.get_success_rate(job_type)

    def get_recent_failures(self, job_type: str, limit: int = 10) -> list[dict]:
        """Get recent failures for a job type."""
        failures = self._memory.get_recent_failures(job_type, limit)
        return [
            {"parameters": f.parameters, "error": f.error_message}
            for f in failures
        ]

    @action
    async def get_agent_stats(self) -> dict:
        """Get agent performance statistics."""
        return {
            "agent": self._agent_name,
            "total_jobs": len(self._memory.job_history),
            "performance": self._memory.performance_stats,
            "learned_patterns": self._memory.learned_patterns,
        }

    @action
    async def clear_history(self) -> dict:
        """Clear job history (for testing)."""
        self._memory.job_history = []
        self._memory.performance_stats = {}
        self._save_state()
        return {"status": "cleared"}

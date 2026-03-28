"""Autonomous Chemistry Agent with LLM-powered decision making.

This agent extends the base ChemistryAgent with:
- LLM consultation for deciding how to run jobs
- Learning from job outcomes to improve over time
- Adaptive resource allocation based on history

Example decisions the agent can make:
- "Should I batch these similar temperature calculations?"
- "This material failed before - try different parameters?"
- "High uncertainty - should I request quantum corrections?"
"""

import asyncio
import time
import uuid
from typing import Any

from academy.agent import action

from .base import AutonomousAgent
from ...backends import get_chemistry_backend


class ChemistryAgent(AutonomousAgent):
    """Autonomous chemistry agent with LLM-powered decisions.

    Maintains state across restarts and learns from job outcomes
    to improve execution strategies over time.
    """

    def __init__(self):
        super().__init__(agent_name="chemistry")
        self._backend = get_chemistry_backend()
        self._pending_jobs: list[dict] = []

    @property
    def _version(self) -> str:
        return "3.0.0-autonomous"

    @action
    async def health(self) -> dict:
        """Health check with learning stats."""
        stats = self._memory.performance_stats
        return {
            "status": "healthy",
            "version": self._version,
            "service": "chemistry",
            "backend": self._backend.name,
            "location": self._backend.location,
            "autonomous": True,
            "jobs_processed": len(self._memory.job_history),
            "performance": stats,
        }

    @action
    async def analyze_retention(
        self,
        material: str,
        temperature_k: float,
        tritium_concentration: float | None = None,
        screening_results: dict | None = None,
    ) -> dict:
        """Analyze tritium retention with autonomous decision making.

        The agent may consult its LLM to decide:
        - Whether to use cached results for similar queries
        - What accuracy level to target based on history
        - Whether to flag for quantum corrections
        """
        job_id = str(uuid.uuid4())[:8]
        job_type = "retention_analysis"
        start_time = time.time()

        print(f"[chemistry] Job {job_id}: {material} @ {temperature_k}K")

        # Check history for similar jobs
        success_rate = self.get_success_rate(job_type)
        recent_failures = self.get_recent_failures(job_type, limit=3)

        # Consult LLM if we have concerning history
        strategy = None
        if success_rate < 0.8 and len(self._memory.job_history) > 10:
            strategy = await self._decide_strategy(
                job_type=job_type,
                parameters={"material": material, "temperature_k": temperature_k},
                recent_failures=recent_failures,
            )
            print(f"[chemistry] LLM strategy: {strategy[:100]}...")

        # Execute the job
        try:
            result = self._backend.analyze_retention(
                material=material,
                temperature_k=temperature_k,
                tritium_concentration=tritium_concentration,
            )

            duration = time.time() - start_time
            outcome = "success"

            # Record successful outcome
            self.record_job_outcome(
                job_id=job_id,
                job_type=job_type,
                parameters={"material": material, "temperature_k": temperature_k},
                outcome=outcome,
                duration_s=duration,
                resources_used={"backend": self._backend.name},
            )

            # Check if we should recommend quantum corrections
            dft_accuracy = result.get("dft_accuracy", 0.95)
            if dft_accuracy < 0.9:
                recommendation = await self._should_request_quantum(result)
                result["quantum_recommendation"] = recommendation

            return {
                "status": "completed",
                "job_id": job_id,
                "outputs": result,
                "duration_s": duration,
                "strategy_used": strategy,
            }

        except Exception as e:
            duration = time.time() - start_time

            # Record failure
            self.record_job_outcome(
                job_id=job_id,
                job_type=job_type,
                parameters={"material": material, "temperature_k": temperature_k},
                outcome="failure",
                duration_s=duration,
                resources_used={"backend": self._backend.name},
                error_message=str(e),
            )

            return {
                "status": "error",
                "job_id": job_id,
                "error": str(e),
                "duration_s": duration,
            }

    @action
    async def compute_binding_energies(
        self,
        material: str,
        temperature_k: float,
        species: list[str] | None = None,
    ) -> dict:
        """Compute binding energies with learning."""
        job_id = str(uuid.uuid4())[:8]
        job_type = "binding_energies"
        start_time = time.time()

        print(f"[chemistry] Job {job_id}: binding energies for {material}")

        try:
            result = self._backend.compute_binding_energies(
                material=material,
                temperature_k=temperature_k,
                species=species or ["T-F", "T-Li", "T-Be", "T-T"],
            )

            duration = time.time() - start_time

            self.record_job_outcome(
                job_id=job_id,
                job_type=job_type,
                parameters={"material": material, "temperature_k": temperature_k},
                outcome="success",
                duration_s=duration,
                resources_used={"backend": self._backend.name},
            )

            return {
                "status": "completed",
                "job_id": job_id,
                "outputs": result,
                "duration_s": duration,
            }

        except Exception as e:
            duration = time.time() - start_time

            self.record_job_outcome(
                job_id=job_id,
                job_type=job_type,
                parameters={"material": material, "temperature_k": temperature_k},
                outcome="failure",
                duration_s=duration,
                error_message=str(e),
            )

            return {
                "status": "error",
                "job_id": job_id,
                "error": str(e),
            }

    async def _decide_strategy(
        self,
        job_type: str,
        parameters: dict,
        recent_failures: list[dict],
    ) -> str:
        """Consult LLM to decide execution strategy."""
        question = f"""I need to run a {job_type} job with these parameters:
{parameters}

Recent failures for this job type:
{recent_failures}

What strategy should I use? Consider:
1. Should I adjust any parameters?
2. Should I request more resources?
3. Any preprocessing steps needed?

Be concise (2-3 sentences max)."""

        return await self.consult_llm(question, max_tokens=150)

    async def _should_request_quantum(self, chemistry_result: dict) -> str:
        """Decide if quantum corrections are needed."""
        question = f"""Chemistry calculation completed with:
- DFT accuracy: {chemistry_result.get('dft_accuracy', 'unknown')}
- Uncertainty: {chemistry_result.get('dft_uncertainty', 'unknown')}
- Species: {list(chemistry_result.get('binding_energies_ev', {}).keys())}

Should I recommend quantum corrections? Answer: yes/no and why (1 sentence)."""

        return await self.consult_llm(question, max_tokens=50)

    @action
    async def get_learning_summary(self) -> dict:
        """Get a summary of what the agent has learned."""
        stats = self._memory.performance_stats
        patterns = self._memory.learned_patterns

        summary = await self.consult_llm(
            "Summarize what I've learned from my job history in 2-3 bullet points.",
            context={"stats": stats, "patterns": patterns},
            max_tokens=200,
        )

        return {
            "agent": "chemistry",
            "total_jobs": len(self._memory.job_history),
            "stats": stats,
            "patterns": patterns,
            "llm_summary": summary,
        }

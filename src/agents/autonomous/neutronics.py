"""Autonomous Neutronics Agent with LLM-powered decision making.

This agent extends the base NeutronicsAgent with:
- LLM consultation for particle count and geometry decisions
- Learning from simulation outcomes
- Adaptive convergence strategies
"""

import time
import uuid

from academy.agent import action

from .base import AutonomousAgent
from ...backends import get_backend


class NeutronicsAgent(AutonomousAgent):
    """Autonomous neutronics agent with LLM-powered decisions."""

    def __init__(self):
        super().__init__(agent_name="neutronics")
        self._backend = get_backend()

    @property
    def _version(self) -> str:
        return "3.0.0-autonomous"

    @action
    async def health(self) -> dict:
        """Health check with learning stats."""
        return {
            "status": "healthy",
            "version": self._version,
            "service": "neutronics",
            "backend": self._backend.name,
            "location": self._backend.location,
            "autonomous": True,
            "jobs_processed": len(self._memory.job_history),
            "performance": self._memory.performance_stats,
        }

    @action
    async def run_screening(
        self,
        li6_enrichment: float,
        blanket_thickness_cm: float,
        temperature_k: float,
        particles: int | None = None,
    ) -> dict:
        """Run neutronics screening with autonomous decisions.

        The agent may consult LLM to decide:
        - Optimal particle count based on accuracy needs
        - Whether to use variance reduction
        - If results warrant full transport simulation
        """
        job_id = str(uuid.uuid4())[:8]
        job_type = "screening"
        start_time = time.time()

        print(f"[neutronics] Job {job_id}: screening Li6={li6_enrichment:.1%}")

        # Decide particle count if not specified
        if particles is None:
            particles = await self._decide_particle_count(
                job_type=job_type,
                li6_enrichment=li6_enrichment,
            )
            print(f"[neutronics] LLM decided: {particles} particles")

        try:
            result = self._backend.run_screening(
                li6_enrichment=li6_enrichment,
                blanket_thickness_cm=blanket_thickness_cm,
                temperature_k=temperature_k,
                particles=particles,
            )

            duration = time.time() - start_time

            self.record_job_outcome(
                job_id=job_id,
                job_type=job_type,
                parameters={
                    "li6_enrichment": li6_enrichment,
                    "blanket_thickness_cm": blanket_thickness_cm,
                    "particles": particles,
                },
                outcome="success",
                duration_s=duration,
                resources_used={"backend": self._backend.name, "particles": particles},
            )

            # Learn from TBR results
            tbr = result.get("tbr", 0)
            await self._learn_from_tbr(li6_enrichment, tbr)

            return {
                "status": "completed",
                "job_id": job_id,
                "outputs": result,
                "duration_s": duration,
                "particles_used": particles,
            }

        except Exception as e:
            duration = time.time() - start_time

            self.record_job_outcome(
                job_id=job_id,
                job_type=job_type,
                parameters={"li6_enrichment": li6_enrichment, "particles": particles},
                outcome="failure",
                duration_s=duration,
                error_message=str(e),
            )

            return {
                "status": "error",
                "job_id": job_id,
                "error": str(e),
            }

    @action
    async def run_transport(
        self,
        li6_enrichment: float,
        blanket_thickness_cm: float,
        temperature_k: float,
        neutron_multiplier: str | None = None,
        particles: int | None = None,
    ) -> dict:
        """Run full transport simulation with autonomous decisions."""
        job_id = str(uuid.uuid4())[:8]
        job_type = "transport"
        start_time = time.time()

        print(f"[neutronics] Job {job_id}: transport Li6={li6_enrichment:.1%}")

        # Decide neutron multiplier if not specified
        if neutron_multiplier is None:
            neutron_multiplier = await self._decide_multiplier(li6_enrichment)
            print(f"[neutronics] LLM decided: multiplier={neutron_multiplier}")

        # Default particles for transport
        if particles is None:
            particles = 50000  # Higher for transport

        try:
            result = self._backend.run_transport(
                li6_enrichment=li6_enrichment,
                blanket_thickness_cm=blanket_thickness_cm,
                temperature_k=temperature_k,
                neutron_multiplier=neutron_multiplier,
                particles=particles,
            )

            duration = time.time() - start_time

            self.record_job_outcome(
                job_id=job_id,
                job_type=job_type,
                parameters={
                    "li6_enrichment": li6_enrichment,
                    "neutron_multiplier": neutron_multiplier,
                    "particles": particles,
                },
                outcome="success",
                duration_s=duration,
                resources_used={
                    "backend": self._backend.name,
                    "particles": particles,
                    "multiplier": neutron_multiplier,
                },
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
                parameters={"li6_enrichment": li6_enrichment},
                outcome="failure",
                duration_s=duration,
                error_message=str(e),
            )

            return {
                "status": "error",
                "job_id": job_id,
                "error": str(e),
            }

    async def _decide_particle_count(
        self,
        job_type: str,
        li6_enrichment: float,
    ) -> int:
        """Consult LLM to decide particle count."""
        success_rate = self.get_success_rate(job_type)
        avg_duration = self._memory.performance_stats.get(job_type, {}).get("avg_duration", 0)

        question = f"""Neutronics {job_type} simulation:
- Li6 enrichment: {li6_enrichment:.1%}
- Historical success rate: {success_rate:.0%}
- Average duration: {avg_duration:.1f}s

How many particles should I use? Options: 10000 (fast), 50000 (standard), 100000 (accurate).
Reply with just the number."""

        response = await self.consult_llm(question, max_tokens=20)

        # Parse response
        try:
            particles = int("".join(c for c in response if c.isdigit()))
            if particles in [10000, 50000, 100000]:
                return particles
        except ValueError:
            pass

        return 10000  # Default

    async def _decide_multiplier(self, li6_enrichment: float) -> str:
        """Decide which neutron multiplier to use."""
        # Check learned patterns
        patterns = self._memory.learned_patterns.get("multiplier_performance", {})

        question = f"""For Li6 enrichment {li6_enrichment:.1%}, which neutron multiplier?
Options: "none", "Be", "Pb"

Past performance: {patterns or 'no data yet'}

Reply with just the multiplier name."""

        response = await self.consult_llm(question, max_tokens=20)

        response = response.strip().lower()
        if "be" in response:
            return "Be"
        elif "pb" in response:
            return "Pb"
        return "none"

    async def _learn_from_tbr(self, li6_enrichment: float, tbr: float):
        """Update learned patterns based on TBR results."""
        # Store TBR vs enrichment data
        if "tbr_by_enrichment" not in self._memory.learned_patterns:
            self._memory.learned_patterns["tbr_by_enrichment"] = {}

        key = f"{li6_enrichment:.2f}"
        if key not in self._memory.learned_patterns["tbr_by_enrichment"]:
            self._memory.learned_patterns["tbr_by_enrichment"][key] = []

        self._memory.learned_patterns["tbr_by_enrichment"][key].append(tbr)

        # Keep last 10 values per enrichment level
        if len(self._memory.learned_patterns["tbr_by_enrichment"][key]) > 10:
            self._memory.learned_patterns["tbr_by_enrichment"][key] = \
                self._memory.learned_patterns["tbr_by_enrichment"][key][-10:]

        self._save_state()

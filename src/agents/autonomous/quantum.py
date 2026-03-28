"""Autonomous Quantum Agent with LLM-powered decision making.

This agent extends the base QuantumAgent with:
- LLM consultation for basis set and method selection
- Learning which clusters need corrections
- Adaptive convergence strategies for CCSD(T)
"""

import time
import uuid

from academy.agent import action

from .base import AutonomousAgent
from ...backends import get_quantum_backend


class QuantumAgent(AutonomousAgent):
    """Autonomous quantum agent with LLM-powered decisions."""

    def __init__(self):
        super().__init__(agent_name="quantum")
        self._backend = get_quantum_backend()

    @property
    def _version(self) -> str:
        return "3.0.0-autonomous"

    @action
    async def health(self) -> dict:
        """Health check with learning stats."""
        return {
            "status": "healthy",
            "version": self._version,
            "service": "quantum",
            "backend": self._backend.name,
            "location": self._backend.location,
            "autonomous": True,
            "jobs_processed": len(self._memory.job_history),
            "performance": self._memory.performance_stats,
        }

    @action
    async def compute_corrections(
        self,
        binding_energies: dict[str, float],
        accuracy_threshold: float = 0.95,
        current_accuracy: float = 0.90,
        basis: str | None = None,
        method: str | None = None,
    ) -> dict:
        """Compute quantum corrections with autonomous decisions.

        The agent may consult LLM to decide:
        - Which basis set to use based on accuracy needs
        - Whether to skip certain clusters
        - How to handle convergence issues
        """
        job_id = str(uuid.uuid4())[:8]
        job_type = "corrections"
        start_time = time.time()

        print(f"[quantum] Job {job_id}: corrections for {len(binding_energies)} species")

        # Skip if accuracy is already sufficient
        if current_accuracy >= accuracy_threshold:
            print(f"[quantum] Skipping: accuracy {current_accuracy:.2f} >= {accuracy_threshold:.2f}")
            return {
                "status": "skipped",
                "job_id": job_id,
                "reason": "accuracy_sufficient",
                "corrected_binding_energies_ev": binding_energies,
            }

        # Decide basis set if not specified
        if basis is None:
            basis = await self._decide_basis_set(
                current_accuracy=current_accuracy,
                target_accuracy=accuracy_threshold,
            )
            print(f"[quantum] LLM decided: basis={basis}")

        if method is None:
            method = "ccsd_t"

        try:
            result = self._backend.compute_corrections(
                binding_energies=binding_energies,
                accuracy_threshold=accuracy_threshold,
                current_accuracy=current_accuracy,
                basis=basis,
                method=method,
            )

            duration = time.time() - start_time

            self.record_job_outcome(
                job_id=job_id,
                job_type=job_type,
                parameters={
                    "n_species": len(binding_energies),
                    "basis": basis,
                    "method": method,
                },
                outcome="success",
                duration_s=duration,
                resources_used={
                    "backend": self._backend.name,
                    "basis": basis,
                    "method": method,
                },
            )

            # Learn from corrections
            await self._learn_from_corrections(binding_energies, result, basis)

            return {
                "status": "completed",
                "job_id": job_id,
                "outputs": result,
                "duration_s": duration,
                "basis_used": basis,
                "method_used": method,
            }

        except Exception as e:
            duration = time.time() - start_time

            self.record_job_outcome(
                job_id=job_id,
                job_type=job_type,
                parameters={"basis": basis, "method": method},
                outcome="failure",
                duration_s=duration,
                error_message=str(e),
            )

            # Try to recover with simpler basis
            if basis != "cc-pvdz":
                print(f"[quantum] Retrying with simpler basis...")
                return await self.compute_corrections(
                    binding_energies=binding_energies,
                    accuracy_threshold=accuracy_threshold,
                    current_accuracy=current_accuracy,
                    basis="cc-pvdz",
                    method=method,
                )

            return {
                "status": "error",
                "job_id": job_id,
                "error": str(e),
            }

    @action
    async def select_clusters(
        self,
        binding_energies: dict[str, float],
        uncertainty: float,
    ) -> dict:
        """Select which clusters need quantum corrections."""
        job_id = str(uuid.uuid4())[:8]

        # Consult LLM based on learned patterns
        patterns = self._memory.learned_patterns.get("cluster_importance", {})

        question = f"""Given binding energies {binding_energies} and uncertainty {uncertainty:.3f},
which clusters most need quantum corrections?

Past importance data: {patterns or 'no data yet'}

List the cluster names that need corrections, or 'all' if all need it."""

        response = await self.consult_llm(question, max_tokens=100)

        if "all" in response.lower():
            selected = list(binding_energies.keys())
        else:
            selected = [k for k in binding_energies.keys() if k in response]
            if not selected:
                selected = list(binding_energies.keys())

        return {
            "status": "completed",
            "job_id": job_id,
            "selected_clusters": selected,
            "reasoning": response,
        }

    async def _decide_basis_set(
        self,
        current_accuracy: float,
        target_accuracy: float,
    ) -> str:
        """Consult LLM to decide basis set."""
        gap = target_accuracy - current_accuracy
        success_rate = self.get_success_rate("corrections")

        question = f"""Quantum CCSD(T) calculation:
- Current accuracy: {current_accuracy:.2f}
- Target accuracy: {target_accuracy:.2f}
- Gap to close: {gap:.2f}
- Historical success rate: {success_rate:.0%}

Which basis set? Options:
- cc-pvdz: fast, less accurate
- cc-pvtz: balanced
- cc-pvqz: slow, most accurate

Reply with just the basis set name."""

        response = await self.consult_llm(question, max_tokens=20)

        response = response.strip().lower()
        if "pvqz" in response or "qz" in response:
            return "cc-pvqz"
        elif "pvtz" in response or "tz" in response:
            return "cc-pvtz"
        return "cc-pvdz"

    async def _learn_from_corrections(
        self,
        original: dict[str, float],
        result: dict,
        basis: str,
    ):
        """Learn which clusters benefit most from corrections."""
        corrected = result.get("corrected_binding_energies_ev", {})

        if "cluster_importance" not in self._memory.learned_patterns:
            self._memory.learned_patterns["cluster_importance"] = {}

        for species in original:
            if species in corrected:
                delta = abs(corrected[species] - original[species])
                key = f"{species}_{basis}"

                if key not in self._memory.learned_patterns["cluster_importance"]:
                    self._memory.learned_patterns["cluster_importance"][key] = []

                self._memory.learned_patterns["cluster_importance"][key].append(delta)

                # Keep last 20 values
                if len(self._memory.learned_patterns["cluster_importance"][key]) > 20:
                    self._memory.learned_patterns["cluster_importance"][key] = \
                        self._memory.learned_patterns["cluster_importance"][key][-20:]

        self._save_state()

    @action
    async def get_recommended_basis(self, species: list[str]) -> dict:
        """Get recommended basis set based on learned patterns."""
        patterns = self._memory.learned_patterns.get("cluster_importance", {})

        question = f"""Based on past quantum corrections for these species: {species}

Historical correction magnitudes: {patterns}

What basis set do you recommend for optimal cost/accuracy? Explain briefly."""

        response = await self.consult_llm(question, max_tokens=150)

        return {
            "species": species,
            "recommendation": response,
            "patterns_used": patterns,
        }

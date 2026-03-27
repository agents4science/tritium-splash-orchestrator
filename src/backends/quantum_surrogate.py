"""Surrogate quantum backend using BeckPhysicsModel.

This backend wraps the existing BeckPhysicsModel to provide instant,
deterministic quantum correction calculations. Use this for:
- Local development without quantum chemistry software
- Unit testing with predictable results
- Quick optimization iterations

The surrogate model provides physically-motivated corrections that
reduce DFT systematic errors in T-F binding energies.
"""

import uuid

from .quantum_base import QuantumBackend, QuantumResult, ClusterResult
from ..physics_model import get_physics_model


class SurrogateQuantumBackend(QuantumBackend):
    """Surrogate quantum using BeckPhysicsModel.

    Provides instant, deterministic results for development and testing.
    """

    def __init__(self, seed: int | None = None):
        """Initialize surrogate backend.

        Args:
            seed: Random seed for reproducibility (passed to physics model)
        """
        self._physics = get_physics_model(seed)

    @property
    def name(self) -> str:
        return "surrogate"

    @property
    def location(self) -> str:
        return "local"

    def is_available(self) -> bool:
        """Surrogate is always available - no external dependencies."""
        return True

    def select_clusters(
        self,
        material: str,
        max_clusters: int = 5,
        selection_criteria: str = "energy_variance",
    ) -> list[dict]:
        """Generate representative clusters using physics model."""
        clusters = []
        for i in range(min(max_clusters, 5)):
            cluster_id = str(uuid.uuid4())[:8]

            # Consistent cluster properties based on physics model
            base_atoms = 12
            atoms = base_atoms + int(self._physics._random() * 8)
            electrons = atoms * 6  # ~6 electrons per atom on average

            # DFT energy with systematic error
            dft_energy = -150.0 + (self._physics._random() - 0.5) * 10

            # Selection score based on criteria
            if selection_criteria == "energy_variance":
                selection_score = 0.7 + self._physics._random() * 0.3
            else:
                selection_score = 0.5 + self._physics._random() * 0.5

            clusters.append({
                "cluster_id": cluster_id,
                "atoms": atoms,
                "electrons": electrons,
                "dft_energy_hartree": round(dft_energy, 4),
                "selection_score": round(selection_score, 4),
                "contains_tf_bond": True,
            })

        return clusters

    def run_single_cluster(
        self,
        cluster: dict,
        method: str = "CCSD(T)",
    ) -> ClusterResult:
        """Run surrogate quantum calculation for a single cluster."""
        cluster_id = cluster.get("cluster_id", str(uuid.uuid4())[:8])
        dft_energy = cluster.get("dft_energy_hartree", -150.0)

        # Use physics model for consistent corrections
        c = self._physics.constants
        correction_hartree = -c.quantum_correlation_factor * (1 + 0.2 * self._physics._random())

        energy = dft_energy + correction_hartree

        # Convergence - mostly succeeds
        converged = self._physics._random() > 0.15

        return ClusterResult(
            cluster_id=cluster_id,
            energy_hartree=round(energy, 6),
            energy_correction_hartree=round(correction_hartree, 6),
            energy_correction_ev=round(correction_hartree * 27.2114, 4),
            converged=converged,
            method=method,
            iterations=int(50 + self._physics._random() * 50),
            compute_time_s=0.0,
        )

    def compute_corrections(
        self,
        chemistry_results: dict,
        accuracy_threshold: float = 0.95,
        max_clusters: int = 5,
    ) -> QuantumResult:
        """Compute quantum corrections using BeckPhysicsModel."""
        # Use the physics model's quantum_corrections method
        result = self._physics.quantum_corrections(
            chemistry_results=chemistry_results,
            accuracy_threshold=accuracy_threshold,
            max_clusters=max_clusters,
        )

        # Generate cluster results for consistency
        cluster_results = []
        if result.applied:
            for i in range(result.cluster_count):
                cluster_results.append(ClusterResult(
                    cluster_id=str(uuid.uuid4())[:8],
                    energy_hartree=-150.0 + i * 0.1,
                    energy_correction_hartree=result.energy_correction_ev / 27.2114,
                    energy_correction_ev=result.energy_correction_ev,
                    converged=(i < result.converged_clusters),
                    method="surrogate",
                    iterations=50,
                    compute_time_s=0.0,
                ))

        return QuantumResult(
            applied=result.applied,
            skip_reason=result.skip_reason,
            energy_correction_ev=result.energy_correction_ev,
            corrected_binding_energies_ev=result.corrected_binding_energies_ev,
            uncertainty_reduction=result.uncertainty_reduction,
            cluster_count=result.cluster_count,
            converged_clusters=result.converged_clusters,
            cluster_results=cluster_results,
            compute_time_s=0.0,
        )

"""Abstract interface for quantum computation backends.

This module defines the interface that all quantum backends must implement,
enabling a configurable backend architecture for switching between surrogate
physics models and real quantum chemistry calculations (PySCF, Qiskit, etc.).

The quantum backend handles:
- Cluster selection for quantum calculations
- VQE/CCSD energy calculations
- Energy correction aggregation
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class ClusterResult:
    """Result from a single cluster quantum calculation."""

    cluster_id: str
    """Unique identifier for the cluster."""

    energy_hartree: float
    """Computed energy in Hartree."""

    energy_correction_hartree: float
    """Correction relative to reference (DFT/HF)."""

    energy_correction_ev: float
    """Correction in eV."""

    converged: bool
    """Whether the calculation converged."""

    method: str
    """Method used (VQE, CCSD, CCSD(T), FCI)."""

    iterations: int = 0
    """Number of iterations/amplitudes."""

    compute_time_s: float = 0.0
    """Wall-clock time for computation."""


@dataclass
class QuantumResult:
    """Standardized result from quantum energy corrections.

    All backends return this data structure to ensure consistent
    interface regardless of the underlying computation method.
    """

    applied: bool
    """Whether quantum corrections were applied."""

    skip_reason: str | None
    """Reason for skipping (if not applied)."""

    energy_correction_ev: float
    """Average energy correction in eV."""

    corrected_binding_energies_ev: dict[str, float]
    """Updated binding energies after correction."""

    uncertainty_reduction: float
    """Factor by which uncertainty is reduced."""

    cluster_count: int
    """Number of clusters computed."""

    converged_clusters: int
    """Number of clusters that converged."""

    cluster_results: list[ClusterResult] = field(default_factory=list)
    """Individual cluster results."""

    compute_time_s: float = 0.0
    """Total wall-clock time for all computations."""


class QuantumBackend(ABC):
    """Abstract base class for quantum computation backends.

    Implementations:
    - SurrogateQuantumBackend: Uses BeckPhysicsModel for fast results
    - PySCFQuantumBackend: Uses PySCF for CCSD(T)/FCI calculations

    Example:
        >>> from src.backends import get_quantum_backend
        >>> backend = get_quantum_backend()
        >>> result = backend.compute_corrections(chemistry_results)
        >>> print(f"T-F correction: {result.energy_correction_ev:.3f} eV")
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Backend identifier for logging and status reporting."""
        pass

    @property
    @abstractmethod
    def location(self) -> str:
        """Where this backend runs (e.g., 'local', 'Sophia @ ALCF')."""
        pass

    @abstractmethod
    def compute_corrections(
        self,
        chemistry_results: dict,
        accuracy_threshold: float = 0.95,
        max_clusters: int = 5,
    ) -> QuantumResult:
        """Compute quantum energy corrections for binding energies.

        This is the main entry point that orchestrates cluster selection,
        quantum calculations, and aggregation.

        Args:
            chemistry_results: Chemistry stage results with binding energies
            accuracy_threshold: Skip if DFT accuracy exceeds this
            max_clusters: Maximum number of clusters to compute

        Returns:
            QuantumResult with corrected binding energies
        """
        pass

    @abstractmethod
    def run_single_cluster(
        self,
        cluster: dict,
        method: str = "CCSD(T)",
    ) -> ClusterResult:
        """Run quantum calculation for a single cluster.

        Args:
            cluster: Cluster specification with atoms, geometry
            method: Calculation method (VQE, CCSD, CCSD(T), FCI)

        Returns:
            ClusterResult with energy and convergence info
        """
        pass

    @abstractmethod
    def select_clusters(
        self,
        material: str,
        max_clusters: int = 5,
        selection_criteria: str = "energy_variance",
    ) -> list[dict]:
        """Select representative clusters for quantum calculations.

        Args:
            material: Material formula (e.g., "FLiBe")
            max_clusters: Maximum number of clusters
            selection_criteria: Selection method

        Returns:
            List of cluster specifications
        """
        pass

    @abstractmethod
    def is_available(self) -> bool:
        """Check if this backend is available (dependencies installed).

        Returns:
            True if backend can be used, False otherwise
        """
        pass

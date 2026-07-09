"""Abstract interface for delta-learning correction backends.

Delta backends compute high-level corrections (MP2 vs the DFT baseline) on
extracted clusters, used to refine the MLFF after primary training. This is
deliberately a separate abstract base class from QuantumBackend — the
existing quantum implementations (surrogate/pyscf/globus) serve the Beck
quantum-correction path and must not grow new abstract methods.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class DeltaCorrectionResult:
    """Standardized result from a delta-learning correction run."""

    corrections: list[dict]
    """Per-cluster corrections: {config_index, delta_energy_ev, ...}."""

    average_correction_ev: float
    """Mean energy correction across clusters."""

    method: str
    """Correction method (e.g. 'mp2', 'ornl-delta')."""

    n_clusters: int = 0
    """Clusters evaluated."""

    stub: bool = False
    """True when produced by a fallback stub rather than a real code."""

    metrics: dict[str, Any] = field(default_factory=dict)
    """Extra metrics (basis, convergence)."""

    compute_time_s: float = 0.0
    """Wall-clock time for computation."""


class DeltaLearningBackend(ABC):
    """Abstract base class for delta-learning backends.

    Implementations:
    - SurrogateDeltaBackend: Gaussian synthetic corrections (fallback stub)
    - PySCFMP2DeltaBackend: interim real MP2 on extracted clusters
    - (future) ORNL delta-learning code adapter, same signature
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Backend identifier for logging and status reporting."""

    @property
    @abstractmethod
    def location(self) -> str:
        """Where this backend runs."""

    @abstractmethod
    def compute_delta_labels(
        self,
        configurations: list[dict],
        base_model_manifest: dict | None = None,
        method: str = "mp2",
    ) -> DeltaCorrectionResult:
        """Compute high-level corrections for extracted clusters.

        Args:
            configurations: Cluster configuration dicts (by value)
            base_model_manifest: MLFF checkpoint the corrections refine
            method: Correction method identifier

        Returns:
            DeltaCorrectionResult with per-cluster corrections
        """

    @abstractmethod
    def is_available(self) -> bool:
        """Check if this backend is available (dependencies installed)."""

"""Abstract interface for machine-learned force-field training backends.

MLFF backends fine-tune an interatomic potential (committee of K models for
query-by-committee uncertainty) from the labeled dataset in the artifact
store, and register the resulting checkpoints back into the store.

Data movement contract (src/artifacts.py): datasets and checkpoints are
referenced by manifest; checkpoints are site-local, so training and MD must
be co-located on one site.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class TrainingResult:
    """Standardized result from an MLFF training/fine-tuning run."""

    model_manifests: list[dict]
    """Artifact manifests for each committee member checkpoint."""

    committee_size: int
    """Number of committee members trained."""

    val_mae_ev_per_a: float
    """Validation force MAE (eV/Å) averaged over the committee."""

    dataset_version: int
    """Version of the dataset the committee was trained on."""

    base_model: str | None = None
    """Foundation checkpoint fine-tuned from (e.g. 'mace-mp-0'), if any."""

    stub: bool = False
    """True when produced by a fallback stub rather than a real trainer."""

    metrics: dict[str, Any] = field(default_factory=dict)
    """Extra per-member metrics (losses, epochs, device)."""

    compute_time_s: float = 0.0
    """Wall-clock time for computation."""


class MLFFBackend(ABC):
    """Abstract base class for MLFF training backends.

    Implementations:
    - SurrogateMLFFBackend: JSON pseudo-checkpoints (fallback stub)
    - MACETrainingBackend: mace-torch run_train, fine-tuning from pretrained
      MACE foundation models by default
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Backend identifier for logging and status reporting."""

    @property
    @abstractmethod
    def location(self) -> str:
        """Where this backend runs (e.g., 'local', 'Perlmutter @ NERSC')."""

    @abstractmethod
    def train(
        self,
        dataset_manifest: dict | None,
        tag: str = "tritium-flibe",
        base_model_path: str | None = None,
        n_committee: int = 3,
        hyperparameters: dict[str, Any] | None = None,
    ) -> TrainingResult:
        """Train/fine-tune a committee of force fields.

        Args:
            dataset_manifest: Artifact manifest of the labeled dataset
                              (None → train from base model only / bootstrap)
            tag: Artifact tag for the resulting checkpoints
            base_model_path: Foundation checkpoint to fine-tune from
                             (None → backend default, e.g. mace-mp)
            n_committee: Committee size (seed-varied members) — powers
                         query-by-committee uncertainty in active learning
            hyperparameters: Backend-specific training overrides

        Returns:
            TrainingResult with one manifest per committee member
        """

    @abstractmethod
    def evaluate(
        self,
        model_manifests: list[dict],
        configurations: list[dict],
    ) -> dict[str, Any]:
        """Evaluate committee predictions (and disagreement) on configurations.

        Returns:
            {"per_frame_uncertainty": [...], "mean_uncertainty": float, ...}
        """

    @abstractmethod
    def is_available(self) -> bool:
        """Check if this backend is available (dependencies installed)."""

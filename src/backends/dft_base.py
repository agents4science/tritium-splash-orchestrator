"""Abstract interface for DFT labeling backends.

DFT backends label atomic configurations (energies + per-atom forces) for
machine-learned force-field training. They are the "oracle" of the active
learning loop: uncertain configurations flagged during MD are sent here, and
the labels feed the next MACE fine-tune.

Configurations and labels are plain dicts (JSON-serializable) so they can be
passed between agents by value — see ``src/artifacts.py`` for the data
movement contract.

Configuration dict schema::

    {
        "symbols": ["Li", "Be", "F", ...],
        "positions": [[x, y, z], ...],     # Angstrom
        "cell": [[ax, ay, az], [bx, ...], [cx, ...]],
        "pbc": true,
        # added by labeling:
        "energy_ev": float,
        "forces_ev_a": [[fx, fy, fz], ...],
        "provenance": "cp2k/2024.1",
    }
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, ClassVar


@dataclass
class DFTLabelingResult:
    """Standardized result from a batch DFT labeling run."""

    labels: list[dict]
    """Labeled configurations (by value; see configuration dict schema)."""

    n_labeled: int
    """Number of configurations successfully labeled."""

    n_failed: int
    """Configurations that failed SCF/setup (recorded, not fatal)."""

    provenance: str
    """Code identifier, e.g. 'cp2k/2024.1' or 'surrogate'."""

    stub: bool = False
    """True when produced by a fallback stub rather than a real code."""

    failures: list[dict] = field(default_factory=list)
    """Failure records: {index, error}."""

    compute_time_s: float = 0.0
    """Wall-clock time for computation."""


class DFTBackend(ABC):
    """Abstract base class for DFT labeling backends.

    Implementations:
    - SurrogateDFTBackend: synthetic labels (fallback stub)
    - CP2KDFTBackend: CP2K via the ASE calculator (open source; AMD + NVIDIA)
    - VASPDFTBackendStub: VASP slot (licensed; NVIDIA GPUs only)
    """

    compatible_gpu_vendors: ClassVar[set[str] | None] = None
    """GPU vendors this code supports, or None for any (incl. CPU)."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Backend identifier for logging and status reporting."""

    @property
    @abstractmethod
    def location(self) -> str:
        """Where this backend runs (e.g., 'local', 'Frontier @ OLCF')."""

    @abstractmethod
    def label_configurations(
        self,
        configurations: list[dict],
        material: str = "FLiBe",
        options: dict[str, Any] | None = None,
    ) -> DFTLabelingResult:
        """Label configurations with energies and forces.

        Args:
            configurations: Configuration dicts (see module docstring schema)
            material: Material label for physics defaults (spin, charge)
            options: Backend-specific overrides (functional, cutoff, ...)

        Returns:
            DFTLabelingResult with labels passed by value
        """

    @abstractmethod
    def generate_configurations(
        self,
        material: str,
        temperature_k: float,
        n_configs: int = 8,
        seed: int | None = None,
    ) -> list[dict]:
        """Generate initial (unlabeled) configurations for bootstrapping."""

    @abstractmethod
    def is_available(self) -> bool:
        """Check if this backend is available (dependencies installed)."""

"""Abstract interface for molecular dynamics backends.

MD backends run production dynamics with the trained MLFF committee and
report tritium transport observables plus the active-learning signal
(committee disagreement per frame). Trajectories stay site-local; only
extracted uncertain frames travel by value (see src/artifacts.py).
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class MDResult:
    """Standardized result from a production MD run."""

    diffusivities_cm2_s: dict[str, float]
    """Einstein/MSD self-diffusivities per species (e.g. T, Li, Be, F)."""

    tritium_diffusivity_cm2_s: float
    """Tritium self-diffusivity — the headline transport observable."""

    retention_fraction: float
    """Fraction of tritium retained in the salt (0-1)."""

    t2_yield: float
    """Fraction of tritium as extractable T2 gas (0-1)."""

    high_uncertainty_fraction: float
    """Fraction of trajectory frames above the committee-disagreement
    threshold — the active-learning trigger signal."""

    uncertain_configs: list[dict] = field(default_factory=list)
    """Extracted high-uncertainty frames (small, passed by value) for the
    pending active-learning dataset."""

    trajectory_manifest: dict | None = None
    """Artifact manifest of the (site-local) trajectory, if persisted."""

    n_steps: int = 0
    """MD steps simulated."""

    temperature_k: float = 0.0
    """Simulation temperature."""

    stub: bool = False
    """True when produced by a fallback stub rather than a real MD engine."""

    metrics: dict[str, Any] = field(default_factory=dict)
    """Engine metrics (timing breakdown, device, model versions)."""

    compute_time_s: float = 0.0
    """Wall-clock time for computation."""


class MDBackend(ABC):
    """Abstract base class for MD backends.

    Implementations:
    - SurrogateMDBackend: Arrhenius/Einstein synthetic transport (fallback stub)
    - LAMMPSMDBackend: LAMMPS with pair_style mace (ML-MACE/Kokkos)
    - OpenMMMDBackend: openmm-ml MLPotential('mace')

    Committee uncertainty is engine-independent: frames are post-evaluated
    with all K committee models (force std → per-frame uncertainty), so
    every engine produces identical active-learning signals.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Backend identifier for logging and status reporting."""

    @property
    @abstractmethod
    def location(self) -> str:
        """Where this backend runs (e.g., 'local', 'Frontier @ OLCF')."""

    @abstractmethod
    def run_md(
        self,
        model_manifests: list[dict],
        material: str = "FLiBe",
        temperature_k: float = 900.0,
        n_steps: int = 10000,
        ensemble: str = "nvt",
        uncertainty_threshold: float = 0.25,
        options: dict[str, Any] | None = None,
    ) -> MDResult:
        """Run production MD with the supplied MLFF committee.

        Args:
            model_manifests: Committee checkpoint manifests (first member
                             drives dynamics; all members score uncertainty)
            material: Salt composition label
            temperature_k: Target temperature
            n_steps: MD steps
            ensemble: 'nvt' or 'npt'
            uncertainty_threshold: Per-frame committee-disagreement threshold
                                   for flagging active-learning candidates
            options: Engine-specific overrides (timestep, dump stride, ...)

        Returns:
            MDResult with transport observables and the AL signal
        """

    @abstractmethod
    def is_available(self) -> bool:
        """Check if this backend is available (dependencies installed)."""

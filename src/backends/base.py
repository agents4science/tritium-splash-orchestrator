"""Abstract interface for neutronics computation backends.

This module defines the interface that all neutronics backends must implement,
enabling a configurable backend architecture for switching between surrogate
physics models and real Monte Carlo codes like OpenMC.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class TransportResult:
    """Standardized result from neutron transport calculation.

    All backends return this data structure to ensure consistent
    interface regardless of the underlying computation method.
    """

    tbr: float
    """Tritium Breeding Ratio - key metric for fuel self-sufficiency."""

    tbr_uncertainty: float
    """Statistical uncertainty in TBR (1-sigma)."""

    heat_transport_efficiency: float
    """Heat score. OpenMC reports blanket energy deposition divided by source energy."""

    neutron_leakage: float
    """OpenMC reports net outward neutrons per source neutron, which can exceed one."""

    li_density_g_cm3: float
    """Lithium density in the blanket material."""

    needs_multiplier: bool
    """True if TBR < 1.0 and neutron multiplier is recommended."""

    neutron_flux_profile: list[float] | None = None
    """Normalized flux vs depth (optional)."""

    compute_time_s: float = 0.0
    """Wall-clock time for computation."""

    particles_simulated: int = 0
    """Number of particle histories (for Monte Carlo)."""

    surrogate_reason: str | None = field(default=None, kw_only=True)
    """Why a surrogate supplied this result in place of the requested backend."""


class NeutronicsBackend(ABC):
    """Abstract base class for neutronics computation backends.

    Implementations:
    - SurrogateBackend: Uses BeckPhysicsModel for fast, deterministic results
    - OpenMCBackend: Uses real Monte Carlo neutron transport

    Example:
        >>> from src.backends import get_backend
        >>> backend = get_backend()  # Uses SPLASH_NEUTRONICS_BACKEND env var
        >>> geometry = backend.create_geometry("spherical", 100, 50, "FLiBe")
        >>> result = backend.run_transport(geometry, 14.1, 1000, 0.35, 850, None)
        >>> print(f"TBR: {result.tbr:.3f}")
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
    def create_geometry(
        self,
        geometry_type: str,
        inner_radius_cm: float | None,
        thickness_cm: float | None,
        material: str,
    ) -> dict:
        """Create simulation geometry definition.

        Args:
            geometry_type: Type of geometry ("spherical", "cylindrical_blanket", "slab")
            inner_radius_cm: Inner radius for cylindrical/spherical
            thickness_cm: Blanket thickness
            material: Material specification (e.g., "FLiBe", "Li4SiO4")

        Returns:
            Geometry definition dict to pass to run_transport
        """
        pass

    @abstractmethod
    def run_transport(
        self,
        geometry: dict,
        source_energy_mev: float,
        particles: int,
        li6_enrichment: float,
        temperature_k: float,
        neutron_multiplier: str | None,
    ) -> TransportResult:
        """Run neutron transport simulation and compute TBR.

        Args:
            geometry: Geometry definition from create_geometry
            source_energy_mev: Neutron source energy (14.1 MeV for D-T)
            particles: Number of particle histories to simulate
            li6_enrichment: Li-6 fraction (0.075 natural, up to 0.95)
            temperature_k: Operating temperature in Kelvin
            neutron_multiplier: Optional multiplier ("Be", "Pb", or None)

        Returns:
            TransportResult with TBR and related metrics
        """
        pass

    @abstractmethod
    def calculate_criticality(
        self,
        geometry: dict,
        cycles: int,
        particles_per_cycle: int,
    ) -> dict:
        """Calculate k-effective for the geometry.

        For fusion blankets, k-eff should be well below 1.0 (subcritical).

        Args:
            geometry: Geometry definition
            cycles: Number of fission cycles
            particles_per_cycle: Particles per cycle

        Returns:
            Dict with k_effective and std_dev
        """
        pass

    @abstractmethod
    def is_available(self) -> bool:
        """Check if this backend is available (dependencies installed).

        Returns:
            True if backend can be used, False otherwise
        """
        pass

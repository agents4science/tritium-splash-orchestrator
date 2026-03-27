"""Surrogate backend using BeckPhysicsModel for fast development and testing.

This backend wraps the existing BeckPhysicsModel to provide instant,
deterministic neutronics calculations. Use this for:
- Local development without HPC resources
- Unit testing with predictable results
- Quick optimization iterations

The surrogate model has physically-motivated behavior with discoverable
optima, enabling meaningful optimization even without real Monte Carlo.
"""

from .base import NeutronicsBackend, TransportResult
from ..physics_model import get_physics_model, BeckPhysicsModel


class SurrogateBackend(NeutronicsBackend):
    """Surrogate neutronics using BeckPhysicsModel.

    Provides instant, deterministic results for development and testing.
    The physics model has realistic trade-offs and discoverable optima.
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

    def create_geometry(
        self,
        geometry_type: str,
        inner_radius_cm: float | None,
        thickness_cm: float | None,
        material: str,
    ) -> dict:
        """Create geometry definition.

        For the surrogate, we just store parameters - no actual geometry
        construction is needed since the physics model uses analytical formulas.
        """
        # Calculate volume based on geometry type
        inner_radius_cm = inner_radius_cm or 100.0
        thickness_cm = thickness_cm or 50.0

        if geometry_type == "cylindrical_blanket":
            outer_radius = inner_radius_cm + thickness_cm
            # Volume per unit length (cm)
            volume = 3.14159 * (outer_radius**2 - inner_radius_cm**2)
        elif geometry_type == "spherical":
            outer_radius = inner_radius_cm + thickness_cm
            volume = (4 / 3) * 3.14159 * (outer_radius**3 - inner_radius_cm**3)
        else:
            # Slab geometry: 1m x 1m x thickness
            volume = thickness_cm * 100 * 100

        return {
            "geometry_type": geometry_type,
            "inner_radius_cm": inner_radius_cm,
            "thickness_cm": thickness_cm,
            "material": material,
            "volume_cm3": volume,
        }

    def run_transport(
        self,
        geometry: dict,
        source_energy_mev: float,
        particles: int,
        li6_enrichment: float,
        temperature_k: float,
        neutron_multiplier: str | None,
    ) -> TransportResult:
        """Run surrogate transport calculation.

        Uses BeckPhysicsModel.screening() for physics calculations.
        Results are deterministic and instant (~0 compute time).
        """
        thickness_cm = geometry.get("thickness_cm", 50.0)

        # Use physics model for consistent, optimizable results
        screening = self._physics.screening(
            li6_enrichment=li6_enrichment,
            temperature_k=temperature_k,
            blanket_thickness_cm=thickness_cm,
            neutron_multiplier=neutron_multiplier,
        )

        return TransportResult(
            tbr=screening.tbr,
            tbr_uncertainty=screening.tbr_uncertainty,
            heat_transport_efficiency=screening.heat_transport_efficiency,
            neutron_leakage=screening.neutron_leakage,
            li_density_g_cm3=screening.li_density_g_cm3,
            needs_multiplier=screening.needs_multiplier,
            neutron_flux_profile=screening.neutron_flux_profile,
            particles_simulated=particles,
            compute_time_s=0.0,  # Instant
        )

    def calculate_criticality(
        self,
        geometry: dict,
        cycles: int,
        particles_per_cycle: int,
    ) -> dict:
        """Calculate k-effective (subcritical for fusion blanket).

        Fusion blankets are deeply subcritical - k-eff should be ~0.1-0.2.
        """
        # Use physics model RNG for consistent results
        k_eff = 0.15 + (self._physics._random() - 0.5) * 0.02
        std_dev = 0.001 / (cycles**0.5)

        return {
            "k_effective": round(k_eff, 5),
            "std_dev": round(std_dev, 6),
        }

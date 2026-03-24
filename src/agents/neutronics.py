"""Neutronics Working Group agent for neutron transport and tritium production.

This agent provides neutronics calculations using the BeckPhysicsModel
for consistent, physically-motivated results that enable meaningful
optimization in the Beck cyclic workflow.

The dummy physics includes:
- Li-6 enrichment effects on TBR (optimal ~35%)
- Temperature/density effects
- Thickness saturation effects
- Trade-offs between TBR, heat transport, and neutron leakage
"""

import asyncio
import uuid

from academy.agent import Agent, action

from ..physics_model import get_physics_model


class NeutronicsAgent(Agent):
    """Neutronics service agent providing Monte Carlo transport simulations.

    Uses BeckPhysicsModel for consistent dummy physics that allows
    the optimization workflow to demonstrate real convergence behavior.
    """

    def __init__(self):
        super().__init__()
        self._version = "1.0.0"
        self._geometries: dict[str, dict] = {}
        self._physics = get_physics_model()

    @action
    async def health(self) -> dict:
        """Health check endpoint."""
        return {
            "status": "healthy",
            "version": self._version,
            "service": "neutronics",
        }

    @action
    async def create_geometry(
        self,
        geometry_type: str,
        inner_radius_cm: float | None = None,
        thickness_cm: float | None = None,
        material: str = "Li4SiO4",
    ) -> dict:
        """Create simulation geometry for neutron transport.

        Args:
            geometry_type: Type of geometry (cylindrical_blanket, spherical, slab)
            inner_radius_cm: Inner radius for cylindrical/spherical geometries
            thickness_cm: Blanket thickness
            material: Breeding material specification

        Returns:
            Geometry definition with unique ID
        """
        print(f"[Neutronics] Creating {geometry_type} geometry with {material}")

        await asyncio.sleep(0.2)

        geometry_id = str(uuid.uuid4())

        # Calculate volume based on geometry type
        if geometry_type == "cylindrical_blanket":
            outer_radius = inner_radius_cm + thickness_cm
            # Volume per unit length
            volume = 3.14159 * (outer_radius**2 - inner_radius_cm**2)
        elif geometry_type == "spherical":
            outer_radius = inner_radius_cm + thickness_cm
            volume = (4/3) * 3.14159 * (outer_radius**3 - inner_radius_cm**3)
        else:
            volume = thickness_cm * 100 * 100  # slab 1m x 1m

        geometry = {
            "geometry_id": geometry_id,
            "geometry_type": geometry_type,
            "inner_radius_cm": inner_radius_cm,
            "thickness_cm": thickness_cm,
            "material": material,
            "volume_cm3": volume,
        }

        self._geometries[geometry_id] = geometry

        result = {
            "status": "completed",
            "outputs": {
                "geometry_id": geometry_id,
                "cell_count": int(1000 + 4000 * self._physics._random()),
                "volume_cm3": round(volume, 2),
            },
        }

        print(f"[Neutronics] Created geometry {geometry_id[:8]}...")
        return result

    @action
    async def run_transport(
        self,
        geometry_id: str,
        source_energy_mev: float = 14.1,
        particles: int = 1000000,
        tallies: list[str] | None = None,
        li6_enrichment: float | None = None,
        temperature_k: float | None = None,
        neutron_multiplier: str | None = None,
    ) -> dict:
        """Run Monte Carlo neutron transport simulation.

        Uses BeckPhysicsModel for consistent results that enable optimization.

        Args:
            geometry_id: ID of geometry created by create_geometry
            source_energy_mev: Neutron source energy (14.1 MeV for D-T fusion)
            particles: Number of particle histories to simulate
            tallies: List of quantities to tally (tritium_production, heat_deposition, etc.)
            li6_enrichment: Li-6 enrichment fraction (0.075 natural, optimal ~0.35)
            temperature_k: Operating temperature in Kelvin
            neutron_multiplier: Optional multiplier ("Be", "Pb", or None)

        Returns:
            Tally results from transport simulation including TBR
        """
        tallies = tallies or ["tritium_production"]

        print(f"[Neutronics] Running transport with {particles:,} particles")
        print(f"[Neutronics] Source energy: {source_energy_mev} MeV")
        print(f"[Neutronics] Tallies: {tallies}")

        # Simulate longer computation for Monte Carlo
        sim_time = min(2.0, particles / 1000000)
        await asyncio.sleep(sim_time)

        # Get geometry info
        geometry = self._geometries.get(geometry_id, {})
        thickness_cm = geometry.get("thickness_cm", 50.0)
        volume = geometry.get("volume_cm3", 1e6)

        # Use defaults if not provided
        li6_enrichment = li6_enrichment if li6_enrichment is not None else 0.075
        temperature_k = temperature_k if temperature_k is not None else 800.0

        # Use physics model for consistent, optimizable results
        screening_result = self._physics.screening(
            li6_enrichment=li6_enrichment,
            temperature_k=temperature_k,
            blanket_thickness_cm=thickness_cm,
            neutron_multiplier=neutron_multiplier,
        )

        # Statistical uncertainty from Monte Carlo (scales with particle count)
        statistical_error = 1.0 / (particles ** 0.5)

        outputs = {
            "tritium_production_rate": round(screening_result.tbr, 4),
            "tbr": round(screening_result.tbr, 4),
            "statistical_uncertainty": round(statistical_error * 100, 2),
            "heat_transport_efficiency": round(screening_result.heat_transport_efficiency, 4),
            "neutron_leakage": round(screening_result.neutron_leakage, 4),
            "li_density_g_cm3": round(screening_result.li_density_g_cm3, 4),
            "needs_multiplier": screening_result.needs_multiplier,
        }

        if "heat_deposition" in tallies:
            # Heat deposition scales with volume and TBR
            heat_deposition = volume * 0.001 * source_energy_mev * screening_result.tbr
            outputs["heat_deposition_w"] = round(heat_deposition, 2)

        if "neutron_flux" in tallies:
            outputs["neutron_flux"] = round(particles / volume * 1e10, 2)
            outputs["neutron_flux_profile"] = screening_result.neutron_flux_profile

        result = {
            "status": "completed",
            "outputs": outputs,
            "metrics": {
                "particles_simulated": particles,
                "compute_time_s": sim_time,
                "geometry_id": geometry_id,
            },
        }

        print(f"[Neutronics] TBR: {outputs['tbr']:.4f} +/- {outputs['statistical_uncertainty']:.2f}%")
        print(f"[Neutronics] Heat transport: {outputs['heat_transport_efficiency']:.2f}, Leakage: {outputs['neutron_leakage']:.2f}")
        return result

    @action
    async def calculate_criticality(
        self,
        geometry_id: str,
        cycles: int = 100,
        particles_per_cycle: int = 10000,
    ) -> dict:
        """Calculate k-effective for geometry.

        Args:
            geometry_id: ID of geometry
            cycles: Number of fission cycles
            particles_per_cycle: Particles per cycle

        Returns:
            k-effective and statistical uncertainty
        """
        print(f"[Neutronics] Running criticality calculation")

        await asyncio.sleep(0.5)

        # For a fusion blanket, k-eff should be well below 1
        # Use physics model's internal RNG for consistency
        k_eff = 0.15 + (self._physics._random() - 0.5) * 0.02
        std_dev = 0.001 / (cycles ** 0.5)

        return {
            "status": "completed",
            "outputs": {
                "k_effective": round(k_eff, 5),
                "std_dev": round(std_dev, 6),
            },
        }

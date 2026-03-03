"""Neutronics Working Group agent for neutron transport and tritium production."""

import asyncio
import random
import uuid

from academy.agent import Agent, action


class NeutronicsAgent(Agent):
    """Neutronics service agent providing Monte Carlo transport simulations.

    This agent simulates the Neutronics WG's computational services
    for neutron transport and tritium breeding calculations.
    """

    def __init__(self):
        super().__init__()
        self._version = "1.0.0"
        self._geometries: dict[str, dict] = {}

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
                "cell_count": random.randint(1000, 5000),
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
    ) -> dict:
        """Run Monte Carlo neutron transport simulation.

        Args:
            geometry_id: ID of geometry created by create_geometry
            source_energy_mev: Neutron source energy (14.1 MeV for D-T fusion)
            particles: Number of particle histories to simulate
            tallies: List of quantities to tally (tritium_production, heat_deposition, etc.)

        Returns:
            Tally results from transport simulation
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
        material = geometry.get("material", "Li4SiO4")
        volume = geometry.get("volume_cm3", 1e6)

        # Dummy physics:
        # Li-6 + n -> T + He-4 (main breeding reaction)
        # Li-7 + n -> T + He-4 + n (threshold reaction at high energy)

        # Tritium production rate depends on Li content and neutron flux
        li6_enrichment = 0.075 if "Li4SiO4" in material else 0.05
        base_tbr = 1.1 + li6_enrichment * 2

        # Statistical uncertainty from Monte Carlo
        statistical_error = 1.0 / (particles ** 0.5)

        tritium_production_rate = base_tbr * (1 + random.gauss(0, statistical_error))
        heat_deposition = volume * 0.001 * source_energy_mev  # Simplified

        outputs = {
            "tritium_production_rate": round(tritium_production_rate, 4),
            "statistical_uncertainty": round(statistical_error * 100, 2),
        }

        if "heat_deposition" in tallies:
            outputs["heat_deposition_w"] = round(heat_deposition, 2)

        if "neutron_flux" in tallies:
            outputs["neutron_flux"] = round(particles / volume * 1e10, 2)

        result = {
            "status": "completed",
            "outputs": outputs,
            "metrics": {
                "particles_simulated": particles,
                "compute_time_s": sim_time,
                "geometry_id": geometry_id,
            },
        }

        print(f"[Neutronics] TBR: {outputs['tritium_production_rate']} +/- {outputs['statistical_uncertainty']}%")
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
        k_eff = 0.15 + random.gauss(0, 0.01)
        std_dev = 0.001 / (cycles ** 0.5)

        return {
            "status": "completed",
            "outputs": {
                "k_effective": round(k_eff, 5),
                "std_dev": round(std_dev, 6),
            },
        }

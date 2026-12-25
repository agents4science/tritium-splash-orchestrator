"""Neutronics Working Group agent for neutron transport and tritium production.

This agent provides neutronics calculations using a configurable backend:
- Surrogate: BeckPhysicsModel for fast development/testing (default)
- OpenMC: Real Monte Carlo neutron transport (for HPC/production)

Backend selection via environment variable:
    SPLASH_NEUTRONICS_BACKEND=surrogate|openmc

For OpenMC, also set:
    OPENMC_CROSS_SECTIONS=/path/to/cross_sections.xml

Example (local development):
    python -m src.main --beck --max-cycles 5

Example (Polaris HPC):
    export SPLASH_NEUTRONICS_BACKEND=openmc
    python -m src.main --beck --max-cycles 5
"""

import asyncio
import uuid

from academy.agent import Agent, action

from ..backends import backend_metrics, get_backend


class NeutronicsAgent(Agent):
    """Neutronics service agent providing Monte Carlo transport simulations.

    Uses a configurable backend (surrogate or OpenMC) for calculations.
    The backend is selected via SPLASH_NEUTRONICS_BACKEND environment variable.
    """

    def __init__(self):
        super().__init__()
        self._version = "2.0.0"
        self._geometries: dict[str, dict] = {}
        self._backend = get_backend()
        self._computation_count = 0
        self._last_tbr: float | None = None

    @action
    async def health(self) -> dict:
        """Health check endpoint with computation stats."""
        return {
            "status": "healthy",
            "version": self._version,
            "service": "neutronics",
            "backend": self._backend.name,
            "computations": self._computation_count,
            "last_tbr": self._last_tbr,
        }

    @action
    async def create_geometry(
        self,
        geometry_type: str,
        inner_radius_cm: float | None = None,
        thickness_cm: float | None = None,
        material: str = "FLiBe",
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
        print(f"[Neutronics] Backend: {self._backend.name}")

        await asyncio.sleep(0.2)

        geometry_id = str(uuid.uuid4())

        # Use backend to create geometry
        geometry = self._backend.create_geometry(
            geometry_type=geometry_type,
            inner_radius_cm=inner_radius_cm,
            thickness_cm=thickness_cm,
            material=material,
        )
        geometry["geometry_id"] = geometry_id

        self._geometries[geometry_id] = geometry

        result = {
            "status": "completed",
            "outputs": {
                "geometry_id": geometry_id,
                "cell_count": int(geometry.get("volume_cm3", 1e6) / 200),
                "volume_cm3": round(geometry.get("volume_cm3", 0), 2),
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

        Uses the configured backend (surrogate or OpenMC) for calculations.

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
        print(f"[Neutronics] Backend: {self._backend.name}")
        print(f"[Neutronics] Source energy: {source_energy_mev} MeV")
        print(f"[Neutronics] Tallies: {tallies}")

        # Get geometry info
        geometry = self._geometries.get(geometry_id, {})

        # Use defaults if not provided
        li6_enrichment = li6_enrichment if li6_enrichment is not None else 0.075
        temperature_k = temperature_k if temperature_k is not None else 800.0

        # Run transport using backend
        if self._backend.name == "openmc":
            # OpenMC is CPU-intensive, run in executor
            from ..backends.openmc_backend import run_transport_async

            result = await run_transport_async(
                self._backend,
                geometry,
                source_energy_mev,
                particles,
                li6_enrichment,
                temperature_k,
                neutron_multiplier,
            )
        else:
            # Surrogate is fast, add small delay to simulate
            await asyncio.sleep(0.2)
            result = self._backend.run_transport(
                geometry,
                source_energy_mev,
                particles,
                li6_enrichment,
                temperature_k,
                neutron_multiplier,
            )

        # Compute statistical error percentage
        if result.tbr > 0:
            statistical_error = result.tbr_uncertainty / result.tbr * 100
        else:
            statistical_error = 100.0

        outputs = {
            "tritium_production_rate": round(result.tbr, 4),
            "tbr": round(result.tbr, 4),
            "statistical_uncertainty": round(statistical_error, 2),
            "heat_transport_efficiency": round(result.heat_transport_efficiency, 4),
            "neutron_leakage": round(result.neutron_leakage, 4),
            "li_density_g_cm3": round(result.li_density_g_cm3, 4),
            "needs_multiplier": result.needs_multiplier,
        }

        if "heat_deposition" in tallies and result.neutron_flux_profile:
            # Estimate heat deposition from flux profile
            volume = geometry.get("volume_cm3", 1e6)
            heat_deposition = volume * 0.001 * source_energy_mev * result.tbr
            outputs["heat_deposition_w"] = round(heat_deposition, 2)

        if "neutron_flux" in tallies and result.neutron_flux_profile:
            outputs["neutron_flux_profile"] = result.neutron_flux_profile

        response = {
            "status": "completed",
            "outputs": outputs,
            "metrics": {
                "particles_simulated": result.particles_simulated,
                "compute_time_s": result.compute_time_s,
                "geometry_id": geometry_id,
                **backend_metrics(self._backend.name, result),
            },
        }

        # Track for monitoring
        self._computation_count += 1
        self._last_tbr = outputs['tbr']

        print(
            f"[Neutronics] TBR: {outputs['tbr']:.4f} "
            f"+/- {outputs['statistical_uncertainty']:.2f}%"
        )
        print(
            f"[Neutronics] Heat transport: {outputs['heat_transport_efficiency']:.2f}, "
            f"Leakage: {outputs['neutron_leakage']:.2f}"
        )
        return response

    @action
    async def calculate_criticality(
        self,
        geometry_id: str,
        cycles: int = 100,
        particles_per_cycle: int = 10000,
    ) -> dict:
        """Calculate k-effective for geometry.

        For fusion blankets, k-effective should be well below 1.0 (subcritical).

        Args:
            geometry_id: ID of geometry
            cycles: Number of fission cycles
            particles_per_cycle: Particles per cycle

        Returns:
            k-effective and statistical uncertainty
        """
        print(f"[Neutronics] Running criticality calculation")
        print(f"[Neutronics] Backend: {self._backend.name}")

        await asyncio.sleep(0.5)

        geometry = self._geometries.get(geometry_id, {})
        result = self._backend.calculate_criticality(
            geometry, cycles, particles_per_cycle
        )

        return {
            "status": "completed",
            "outputs": {
                "k_effective": result["k_effective"],
                "std_dev": result["std_dev"],
            },
        }

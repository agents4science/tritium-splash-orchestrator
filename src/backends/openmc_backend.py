"""OpenMC backend for real Monte Carlo neutron transport simulations.

This backend uses OpenMC for accurate neutron transport calculations,
suitable for production runs on HPC systems like Argonne's Polaris.

Installation:
    pip install openmc

Nuclear Data Setup:
    # Download ENDF/B-VIII.0 data (~5 GB)
    # Option 1: Using OpenMC's download utility
    python -c "import openmc.data; openmc.data.download_endf_chain('/path/to/data')"

    # Option 2: Download pre-built HDF5 library
    # See: https://openmc.org/official-data-libraries/

    # Set environment variable
    export OPENMC_CROSS_SECTIONS=/path/to/cross_sections.xml

Example (Polaris HPC):
    module load openmc
    export SPLASH_NEUTRONICS_BACKEND=openmc
    python -m src.main --beck --max-cycles 5

References:
    - OpenMC Python API: https://docs.openmc.org/en/stable/pythonapi/
    - Tritium breeding example: https://github.com/fusion-energy/openmc_workshop
"""

import asyncio
import math
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from .base import NeutronicsBackend, TransportResult

if TYPE_CHECKING:
    import openmc


class OpenMCBackend(NeutronicsBackend):
    """Real Monte Carlo neutron transport using OpenMC.

    This backend provides accurate TBR calculations using full Monte Carlo
    simulation. It requires OpenMC to be installed and nuclear data to be
    available.

    Attributes:
        _executor: Thread pool for running synchronous OpenMC in async context
        _cross_sections: Path to cross_sections.xml nuclear data file
    """

    # Thread pool for running synchronous OpenMC in async context
    _executor = ThreadPoolExecutor(max_workers=2)

    def __init__(self, cross_sections_path: str | None = None):
        """Initialize OpenMC backend.

        Args:
            cross_sections_path: Path to cross_sections.xml. If None, uses
                                 OPENMC_CROSS_SECTIONS environment variable.
        """
        self._cross_sections = cross_sections_path or os.environ.get(
            "OPENMC_CROSS_SECTIONS"
        )
        self._openmc = None  # Lazy import

    @property
    def name(self) -> str:
        return "openmc"

    @property
    def location(self) -> str:
        return "local"

    def is_available(self) -> bool:
        """Check if OpenMC is installed and nuclear data is accessible."""
        try:
            import openmc

            # Check if cross sections are configured
            if self._cross_sections and os.path.isfile(self._cross_sections):
                return True
            # Check environment variable
            env_path = os.environ.get("OPENMC_CROSS_SECTIONS")
            if env_path and os.path.isfile(env_path):
                return True
            return False
        except ImportError:
            return False

    def _get_openmc(self):
        """Lazy import of OpenMC to allow graceful degradation."""
        if self._openmc is None:
            import openmc

            self._openmc = openmc
            if self._cross_sections:
                openmc.config["cross_sections"] = self._cross_sections
        return self._openmc

    def create_geometry(
        self,
        geometry_type: str,
        inner_radius_cm: float | None,
        thickness_cm: float | None,
        material: str,
    ) -> dict:
        """Create OpenMC geometry definition.

        Returns a dict with geometry parameters. Actual OpenMC geometry
        objects are constructed in run_transport to avoid serialization issues.

        Args:
            geometry_type: Type of geometry (spherical, cylindrical_blanket, slab)
            inner_radius_cm: Inner radius in cm
            thickness_cm: Blanket thickness in cm
            material: Material specification (e.g., "FLiBe")

        Returns:
            Dict with geometry parameters
        """
        inner_radius_cm = inner_radius_cm or 100.0
        thickness_cm = thickness_cm or 50.0

        # Calculate volume for reporting
        if geometry_type == "spherical":
            outer_r = inner_radius_cm + thickness_cm
            volume = (4 / 3) * math.pi * (outer_r**3 - inner_radius_cm**3)
        elif geometry_type == "cylindrical_blanket":
            outer_r = inner_radius_cm + thickness_cm
            # Volume per cm of length
            volume = math.pi * (outer_r**2 - inner_radius_cm**2) * 100
        else:
            # Slab: 1m x 1m x thickness
            volume = thickness_cm * 100 * 100

        return {
            "geometry_type": geometry_type,
            "inner_radius_cm": inner_radius_cm,
            "thickness_cm": thickness_cm,
            "outer_radius_cm": inner_radius_cm + thickness_cm,
            "material": material,
            "volume_cm3": volume,
        }

    def _build_flibe_material(
        self,
        li6_enrichment: float,
        temperature_k: float,
        li_at_fraction: float | None = None,
        be_at_fraction: float | None = None,
    ) -> "openmc.Material":
        """Build FLiBe material with specified Li-6 enrichment and composition.

        Supports two modes:
        1. Default (li_at_fraction=None): Fixed Li2BeF4 stoichiometry
           - Li: 2/7 = 28.6 at%
           - Be: 1/7 = 14.3 at%
           - F:  4/7 = 57.1 at%

        2. AL preset (li_at_fraction, be_at_fraction specified): Variable composition
           - Li: 25-35 at% (Al Geist's recommended range)
           - Be: 10-30 at% (Al Geist's recommended range)
           - F:  balance (typically ~57 at%)

        Args:
            li6_enrichment: Li-6 fraction (0.07 = natural, up to 1.0 = pure Li-6)
            temperature_k: Operating temperature in Kelvin
            li_at_fraction: Optional Li atomic fraction (for AL preset)
            be_at_fraction: Optional Be atomic fraction (for AL preset)

        Returns:
            Tuple of (OpenMC Material object, density in g/cm3)
        """
        openmc = self._get_openmc()

        flibe = openmc.Material(name="FLiBe")

        # Li-6/Li-7 with specified enrichment
        li6_fraction = li6_enrichment
        li7_fraction = 1.0 - li6_enrichment

        if li_at_fraction is not None and be_at_fraction is not None:
            # AL preset: Variable FLiBe composition
            # F fraction is the balance to sum to 1.0
            f_at_fraction = 1.0 - li_at_fraction - be_at_fraction

            # Validate composition
            if f_at_fraction < 0.4 or f_at_fraction > 0.7:
                # Fluorine should be around 50-60% for a valid FLiBe
                # Clamp to reasonable range
                f_at_fraction = max(0.4, min(0.65, f_at_fraction))
                # Renormalize
                total = li_at_fraction + be_at_fraction + f_at_fraction
                li_at_fraction /= total
                be_at_fraction /= total
                f_at_fraction /= total

            flibe.add_nuclide("Li6", li6_fraction * li_at_fraction, "ao")
            flibe.add_nuclide("Li7", li7_fraction * li_at_fraction, "ao")
            flibe.add_element("Be", be_at_fraction, "ao")
            flibe.add_element("F", f_at_fraction, "ao")
        else:
            # Default: Fixed Li2BeF4 stoichiometry
            # Atom fractions: Li2BeF4 = 2 Li + 1 Be + 4 F = 7 atoms total
            flibe.add_nuclide("Li6", li6_fraction * 2 / 7, "ao")
            flibe.add_nuclide("Li7", li7_fraction * 2 / 7, "ao")
            flibe.add_element("Be", 1 / 7, "ao")
            flibe.add_element("F", 4 / 7, "ao")

        # Density calculation based on temperature
        # FLiBe density ~1.94 g/cm3 at 800K, decreases with temperature
        base_density = 1.94  # g/cm3 at reference temp
        temp_coeff = 0.0003  # density reduction per K above 800K
        density = base_density * (1 - temp_coeff * (temperature_k - 800))
        density = max(1.6, min(2.1, density))  # Clamp to physical range

        flibe.set_density("g/cm3", density)
        flibe.temperature = temperature_k

        return flibe, density

    def _build_multiplier_material(
        self,
        multiplier_type: str,
    ) -> "openmc.Material":
        """Build neutron multiplier material (Be or Pb).

        Args:
            multiplier_type: "Be" or "Pb"

        Returns:
            OpenMC Material object
        """
        openmc = self._get_openmc()

        if multiplier_type == "Be":
            mult = openmc.Material(name="Be_multiplier")
            mult.add_element("Be", 1.0)
            mult.set_density("g/cm3", 1.85)
        else:  # Pb
            mult = openmc.Material(name="Pb_multiplier")
            mult.add_element("Pb", 1.0)
            mult.set_density("g/cm3", 11.34)

        return mult

    def _build_model(
        self,
        geometry_params: dict,
        li6_enrichment: float,
        temperature_k: float,
        neutron_multiplier: str | None,
        source_energy_mev: float,
        particles: int,
        li_at_fraction: float | None = None,
        be_at_fraction: float | None = None,
    ):
        """Build complete OpenMC model: materials, geometry, settings, tallies.

        Creates a simple spherical shell model for proof of concept.
        More complex geometries can be added later.

        Args:
            geometry_params: Dict from create_geometry
            li6_enrichment: Li-6 fraction
            temperature_k: Operating temperature
            neutron_multiplier: Optional "Be" or "Pb"
            source_energy_mev: Source neutron energy (14.1 for D-T)
            particles: Number of particle histories
            li_at_fraction: Optional Li atomic fraction (for AL preset)
            be_at_fraction: Optional Be atomic fraction (for AL preset)

        Returns:
            Tuple of (model, flibe_material, blanket_cell)
        """
        openmc = self._get_openmc()

        inner_r = geometry_params.get("inner_radius_cm", 100)
        thickness = geometry_params.get("thickness_cm", 50)
        outer_r = inner_r + thickness

        # === Materials ===
        flibe, flibe_density = self._build_flibe_material(
            li6_enrichment, temperature_k, li_at_fraction, be_at_fraction
        )
        materials = [flibe]

        # Optional neutron multiplier layer (5 cm thick)
        mult_thickness = 5.0
        if neutron_multiplier:
            mult_mat = self._build_multiplier_material(neutron_multiplier)
            materials.append(mult_mat)

        mats = openmc.Materials(materials)

        # === Geometry ===
        # Simple spherical shell model
        inner_sphere = openmc.Sphere(r=inner_r)
        outer_sphere = openmc.Sphere(r=outer_r, boundary_type="vacuum")

        # Build cells based on multiplier presence
        if neutron_multiplier:
            # Multiplier layer between inner void and blanket
            mult_outer = openmc.Sphere(r=inner_r + mult_thickness)

            void_cell = openmc.Cell(name="void", region=-inner_sphere)
            mult_cell = openmc.Cell(
                name="multiplier",
                fill=materials[1],  # Be or Pb
                region=+inner_sphere & -mult_outer,
            )
            blanket_cell = openmc.Cell(
                name="blanket",
                fill=flibe,
                region=+mult_outer & -outer_sphere,
            )
            universe = openmc.Universe(cells=[void_cell, mult_cell, blanket_cell])
        else:
            void_cell = openmc.Cell(name="void", region=-inner_sphere)
            blanket_cell = openmc.Cell(
                name="blanket",
                fill=flibe,
                region=+inner_sphere & -outer_sphere,
            )
            universe = openmc.Universe(cells=[void_cell, blanket_cell])

        geometry = openmc.Geometry(universe)

        # === Settings ===
        settings = openmc.Settings()
        settings.run_mode = "fixed source"
        settings.temperature = {"method": "interpolation"}
        settings.batches = max(10, particles // 100)  # At least 10 batches
        settings.particles = min(particles // settings.batches, 10000)
        settings.output = {"tallies": True}

        # Point source at center with D-T fusion energy
        source = openmc.IndependentSource()
        source.space = openmc.stats.Point((0, 0, 0))
        source.energy = openmc.stats.Discrete([source_energy_mev * 1e6], [1.0])
        source.particle = "neutron"
        settings.source = [source]

        # === Tallies ===
        tallies = openmc.Tallies()

        # TBR tally: tritium production from (n,Xt) reactions
        cell_filter = openmc.CellFilter(blanket_cell)

        tbr_tally = openmc.Tally(name="TBR")
        tbr_tally.filters = [cell_filter]
        tbr_tally.scores = ["(n,Xt)"]  # Tritium production
        tallies.append(tbr_tally)

        # Include secondary photon energy at its point of origin in neutron-only runs.
        heat_tally = openmc.Tally(name="heating")
        heat_tally.filters = [cell_filter]
        heat_tally.scores = ["heating-local"]
        tallies.append(heat_tally)

        # Leakage tally (current through outer surface)
        surface_filter = openmc.SurfaceFilter(outer_sphere)
        leakage_tally = openmc.Tally(name="leakage")
        leakage_tally.filters = [surface_filter]
        leakage_tally.scores = ["current"]
        tallies.append(leakage_tally)

        # Create model
        model = openmc.Model(geometry, mats, settings, tallies)

        return model, flibe, blanket_cell, flibe_density

    def run_transport(
        self,
        geometry: dict,
        source_energy_mev: float,
        particles: int,
        li6_enrichment: float,
        temperature_k: float,
        neutron_multiplier: str | None,
        li_at_fraction: float | None = None,
        be_at_fraction: float | None = None,
    ) -> TransportResult:
        """Run OpenMC fixed-source simulation.

        Builds the model, runs the simulation in a temp directory,
        and extracts TBR from the statepoint file.

        Args:
            geometry: Geometry dict from create_geometry
            source_energy_mev: Source neutron energy (14.1 MeV for D-T)
            particles: Number of particle histories
            li6_enrichment: Li-6 fraction
            temperature_k: Operating temperature
            neutron_multiplier: Optional "Be" or "Pb"
            li_at_fraction: Optional Li atomic fraction (for AL preset)
            be_at_fraction: Optional Be atomic fraction (for AL preset)

        Returns:
            TransportResult with TBR and metrics
        """
        if not math.isfinite(source_energy_mev) or source_energy_mev <= 0:
            raise ValueError("source_energy_mev must be positive and finite")
        start_time = time.time()
        openmc = self._get_openmc()

        # Build model
        model, flibe, blanket_cell, flibe_density = self._build_model(
            geometry,
            li6_enrichment,
            temperature_k,
            neutron_multiplier,
            source_energy_mev,
            particles,
            li_at_fraction,
            be_at_fraction,
        )

        # OpenMC silently scores zero for nuclides without local heating data.
        library = openmc.data.DataLibrary.from_xml()
        missing = []
        for nuclide in flibe.nuclides:
            if nuclide.percent == 0:
                continue
            entry = library.get_by_material(nuclide.name)
            if entry is None or 901 not in openmc.data.IncidentNeutron.from_hdf5(entry["path"]):
                missing.append(nuclide.name)
        if missing:
            raise RuntimeError(f"Missing heating-local data (MT=901) for {', '.join(missing)}")

        # Run in a temporary directory to avoid file conflicts
        with tempfile.TemporaryDirectory() as tmpdir:
            sp_file = model.run(cwd=tmpdir)

            # Read results from statepoint
            with openmc.StatePoint(sp_file) as sp:
                tbr_tally = sp.get_tally(name="TBR")
                tbr_mean = float(tbr_tally.mean.sum())
                tbr_std = float(tbr_tally.std_dev.sum())

                heat_tally = sp.get_tally(name="heating")
                heating = float(heat_tally.mean.sum())

                leakage_tally = sp.get_tally(name="leakage")
                # Net current at the outer vacuum surface is already per source neutron.
                leakage = float(leakage_tally.mean.sum())

        compute_time = time.time() - start_time

        total_particles = model.settings.batches * model.settings.particles

        # Heating is in eV per source neutron. Reaction energy can push the ratio above one.
        heat_efficiency = heating / (source_energy_mev * 1e6)

        # Li density from FLiBe material (~23% of FLiBe mass is Li)
        li_density = flibe_density * 0.23

        return TransportResult(
            tbr=tbr_mean,
            tbr_uncertainty=tbr_std,
            heat_transport_efficiency=heat_efficiency,
            neutron_leakage=leakage,
            li_density_g_cm3=li_density,
            needs_multiplier=(tbr_mean < 1.0),
            neutron_flux_profile=None,  # Could add radial flux profile
            particles_simulated=total_particles,
            compute_time_s=compute_time,
        )

    def calculate_criticality(
        self,
        geometry: dict,
        cycles: int,
        particles_per_cycle: int,
    ) -> dict:
        """Calculate k-effective using eigenvalue calculation.

        For fusion blankets, k-eff should be well below 1.0 (deeply subcritical).
        This method returns a nominal subcritical value.

        A full implementation would build geometry with fissile material
        and run an eigenvalue calculation.

        Args:
            geometry: Geometry dict
            cycles: Number of fission cycles
            particles_per_cycle: Particles per cycle

        Returns:
            Dict with k_effective and std_dev
        """
        # Fusion blankets are deeply subcritical
        # Full eigenvalue calculation not needed for TBR optimization
        return {
            "k_effective": 0.15,
            "std_dev": 0.001,
            "note": "Fusion blanket is deeply subcritical",
        }


# Async wrapper for integration with Academy agents
async def run_transport_async(
    backend: OpenMCBackend,
    geometry: dict,
    source_energy_mev: float,
    particles: int,
    li6_enrichment: float,
    temperature_k: float,
    neutron_multiplier: str | None,
    li_at_fraction: float | None = None,
    be_at_fraction: float | None = None,
) -> TransportResult:
    """Run OpenMC transport asynchronously using thread pool.

    OpenMC is synchronous and CPU-intensive, so we run it in a thread pool
    to avoid blocking the async event loop.

    Args:
        backend: OpenMCBackend instance
        geometry: Geometry dict
        source_energy_mev: Source neutron energy
        particles: Number of particles
        li6_enrichment: Li-6 fraction
        temperature_k: Temperature
        neutron_multiplier: Optional multiplier
        li_at_fraction: Optional Li atomic fraction (for AL preset)
        be_at_fraction: Optional Be atomic fraction (for AL preset)

    Returns:
        TransportResult from the simulation
    """
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        backend._executor,
        lambda: backend.run_transport(
            geometry,
            source_energy_mev,
            particles,
            li6_enrichment,
            temperature_k,
            neutron_multiplier,
            li_at_fraction,
            be_at_fraction,
        ),
    )

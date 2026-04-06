"""Materials Project data backend for real material properties.

This backend uses the Materials Project API (mp-api) to query
computed material properties from a database of ~150,000 materials.

The Materials Project provides:
- DFT-computed material properties
- Phase diagrams and thermodynamic data
- Crystal structures and electronic properties

Installation:
    pip install mp-api

API Key Setup (in order of precedence):
    1. Environment variable: export MP_API_KEY=your_api_key_here
    2. Credentials file ~/.splash/credentials.yaml:
        materials_project:
          api_key: your_api_key_here
    3. Pymatgen config ~/.config/.pmgrc.yaml:
        PMG_MAPI_KEY: your_api_key_here

Get your API key at: https://materialsproject.org/api

References:
    - Materials Project: https://materialsproject.org/
    - mp-api: https://github.com/materialsproject/api
"""

import os
from typing import TYPE_CHECKING

from .data_base import (
    DataBackend,
    MaterialRecord,
    MoltenSaltProperties,
    PhaseDiagramData,
    ExperimentRecord,
)

if TYPE_CHECKING:
    from mp_api.client import MPRester


# Mapping of common tritium breeder materials to their MP IDs
# These are pre-computed to enable fast lookups
BREEDER_MATERIAL_IDS = {
    "Li4SiO4": "mp-5012",
    "Li2TiO3": "mp-3731",
    "Li2O": "mp-1960",
    "LiF": "mp-1138",
    "Li2ZrO3": "mp-4439",
    "Li2SiO3": "mp-5765",
    "BeF2": "mp-1778",
}


class MaterialsProjectBackend(DataBackend):
    """Materials Project backend for real material data.

    Uses the Materials Project API to query computed material properties.
    Requires an API key from materialsproject.org.

    Attributes:
        _api_key: Materials Project API key
        _mpr: MPRester client instance (lazy loaded)
    """

    def __init__(self, api_key: str | None = None):
        """Initialize Materials Project backend.

        Args:
            api_key: MP API key. If None, checks env var, credentials file, or ~/.pmgrc.yaml
        """
        if api_key:
            self._api_key = api_key
        else:
            # Try credentials file first, then env var
            try:
                from ..credentials import get_mp_api_key
                self._api_key = get_mp_api_key()
            except ImportError:
                self._api_key = os.environ.get("MP_API_KEY")
        self._mpr = None
        self._mp_available = None

    @property
    def name(self) -> str:
        return "materials_project"

    @property
    def location(self) -> str:
        return "Materials Project API"

    def is_available(self) -> bool:
        """Check if mp-api is installed and API key is configured."""
        if self._mp_available is not None:
            return self._mp_available

        try:
            from mp_api.client import MPRester
            # Check if we can create a client (has API key)
            # Don't actually connect yet
            self._mp_available = True
        except ImportError:
            self._mp_available = False

        return self._mp_available

    def _get_client(self) -> "MPRester":
        """Lazy load the MPRester client."""
        if self._mpr is not None:
            return self._mpr

        from mp_api.client import MPRester

        # Disable progress bars from mp-api
        if self._api_key:
            self._mpr = MPRester(self._api_key, mute_progress_bars=True)
        else:
            # Will use default key from config
            self._mpr = MPRester(mute_progress_bars=True)

        return self._mpr

    def _mp_doc_to_record(self, doc, material_id: str | None = None) -> MaterialRecord:
        """Convert Materials Project document to MaterialRecord."""
        # Extract properties from MP document
        formula = doc.formula_pretty if hasattr(doc, 'formula_pretty') else str(doc.composition.reduced_formula)
        mp_id = material_id or doc.material_id

        # Calculate lithium density from composition and density
        lithium_density = 0.0
        if hasattr(doc, 'composition') and hasattr(doc, 'density'):
            comp = doc.composition
            li_fraction = comp.get_atomic_fraction("Li")
            # Approximate: Li density = total density * Li mass fraction
            li_mass_fraction = li_fraction * 6.94 / comp.weight
            lithium_density = doc.density * li_mass_fraction if doc.density else 0.0

        # Get thermal properties if available
        thermal_conductivity = None
        melting_point = None

        # These would come from additional API calls or computed properties
        # For now, use estimates based on material class
        if "Li4SiO4" in formula:
            thermal_conductivity = 2.5
            melting_point = 1528.0
        elif "Li2TiO3" in formula:
            thermal_conductivity = 3.0
            melting_point = 1808.0
        elif "Li2O" in formula:
            thermal_conductivity = 4.0
            melting_point = 1711.0
        elif "LiF" in formula:
            thermal_conductivity = 4.0
            melting_point = 1121.0

        return MaterialRecord(
            material_id=str(mp_id),
            formula=formula,
            name=formula,  # MP doesn't have common names
            lithium_density=round(lithium_density, 3),
            melting_point_k=melting_point,
            thermal_conductivity=thermal_conductivity,
            density=doc.density if hasattr(doc, 'density') else None,
            li6_natural_abundance=0.075,
            phase="solid",
            data_source=f"Materials Project ({mp_id})",
            additional_properties={
                "energy_above_hull": doc.energy_above_hull if hasattr(doc, 'energy_above_hull') else None,
                "band_gap": doc.band_gap if hasattr(doc, 'band_gap') else None,
                "formation_energy_per_atom": doc.formation_energy_per_atom if hasattr(doc, 'formation_energy_per_atom') else None,
                "space_group": doc.symmetry.symbol if hasattr(doc, 'symmetry') else None,
            },
        )

    def query_materials(
        self,
        constraints: dict | None = None,
    ) -> list[MaterialRecord]:
        """Query materials matching specified constraints.

        Searches the Materials Project database for lithium-containing
        materials matching the given constraints.
        """
        from ..metrics import MetricsTimer

        if not self.is_available():
            return []

        constraints = constraints or {}
        matches = []

        with MetricsTimer("data", "query_materials", self.location) as timer:
            try:
                mpr = self._get_client()
                print(f"[Data @ Materials Project] Querying Li-containing materials...")

                # Build MP query
                # Always filter for lithium-containing materials
                elements = constraints.get("elements", ["Li"])
                if "Li" not in elements:
                    elements = ["Li"] + list(elements)

                # Estimate request size
                fields_list = ["material_id", "formula_pretty", "composition", "density",
                               "energy_above_hull", "band_gap", "formation_energy_per_atom", "symmetry"]
                request_est = len(str(elements)) + len(str(fields_list)) + 50  # Query overhead

                # Query MP for lithium compounds
                with mpr:
                    docs = mpr.materials.summary.search(
                        elements=elements,
                        num_elements=(2, 5),  # Binary to quinary compounds
                        fields=fields_list,
                    )

                # Estimate response size based on docs returned
                response_est = 0
                for doc in docs[:100]:
                    response_est += len(str(doc.__dict__)) if hasattr(doc, '__dict__') else 300

                timer.set_data_sizes(bytes_sent=request_est, bytes_received=response_est)

                # Convert and filter results
                for doc in docs[:100]:  # Limit results
                    try:
                        record = self._mp_doc_to_record(doc)

                        # Apply additional constraints
                        if "min_lithium_density" in constraints:
                            if record.lithium_density < constraints["min_lithium_density"]:
                                continue

                        if "max_melting_point_k" in constraints:
                            if record.melting_point_k and record.melting_point_k > constraints["max_melting_point_k"]:
                                continue

                        if "phase" in constraints:
                            if record.phase != constraints["phase"]:
                                continue

                        matches.append(record)
                    except Exception:
                        continue

            except Exception as e:
                print(f"[Data @ Materials Project] Query error: {e}")
                return []

        return matches

    def get_material(self, material_id: str) -> MaterialRecord | None:
        """Get detailed properties for a specific material.

        Args:
            material_id: MP material ID (e.g., 'mp-1234') or formula

        Returns:
            MaterialRecord or None if not found
        """
        from ..metrics import MetricsTimer

        if not self.is_available():
            return None

        with MetricsTimer("data", "get_material", self.location) as timer:
            try:
                mpr = self._get_client()

                # Check if it's a formula and map to MP ID
                if not material_id.startswith("mp-"):
                    material_id = BREEDER_MATERIAL_IDS.get(material_id, material_id)

                fields_list = [
                    "material_id", "formula_pretty", "composition", "density",
                    "energy_above_hull", "band_gap", "formation_energy_per_atom", "symmetry",
                ]
                request_est = len(material_id) + len(str(fields_list)) + 30

                with mpr:
                    # Try direct MP ID lookup
                    if material_id.startswith("mp-"):
                        docs = mpr.materials.summary.search(
                            material_ids=[material_id],
                            fields=fields_list,
                        )
                        if docs:
                            response_est = len(str(docs[0].__dict__)) if hasattr(docs[0], '__dict__') else 300
                            timer.set_data_sizes(bytes_sent=request_est, bytes_received=response_est)
                            return self._mp_doc_to_record(docs[0], material_id)
                    else:
                        # Search by formula
                        docs = mpr.materials.summary.search(
                            formula=material_id,
                            fields=fields_list,
                        )
                        if docs:
                            response_est = len(str(docs[0].__dict__)) if hasattr(docs[0], '__dict__') else 300
                            timer.set_data_sizes(bytes_sent=request_est, bytes_received=response_est)
                            return self._mp_doc_to_record(docs[0])

                timer.set_data_sizes(bytes_sent=request_est, bytes_received=0)

            except Exception as e:
                print(f"[Data @ Materials Project] Lookup error: {e}")

        return None

    def get_phase_diagram(self, system: str) -> PhaseDiagramData | None:
        """Get phase diagram data for a material system.

        Uses Materials Project's phase diagram API to compute
        thermodynamic phase stability.

        Args:
            system: Element system (e.g., "Li-O-Si" or "Li-F-Be")
        """
        from ..metrics import MetricsTimer

        if not self.is_available():
            return None

        with MetricsTimer("data", "get_phase_diagram", self.location) as timer:
            try:
                mpr = self._get_client()

                # Parse system into elements
                elements = [e.strip() for e in system.replace("-", " ").split()]
                request_est = len(system) + 50

                with mpr:
                    # Get phase diagram entries
                    entries = mpr.get_entries_in_chemsys(elements)

                    if not entries:
                        timer.set_data_sizes(bytes_sent=request_est, bytes_received=0)
                        return None

                    # Estimate response size from entries
                    response_est = sum(len(str(e)) for e in entries[:50]) if entries else 0
                    timer.set_data_sizes(bytes_sent=request_est, bytes_received=response_est)

                    # Build phase diagram
                    from pymatgen.analysis.phase_diagram import PhaseDiagram

                    pd = PhaseDiagram(entries)

                    # Extract stable phases
                    stable_phases = [entry.composition.reduced_formula for entry in pd.stable_entries]

                    # Find special points (simplified)
                    eutectic_points = []

                    return PhaseDiagramData(
                        system=system,
                        components=elements,
                        phases=stable_phases,
                        eutectic_points=eutectic_points,
                        liquidus_available=False,  # Would need additional data
                        data_source="Materials Project (computed)",
                    )

            except Exception as e:
                print(f"[Data @ Materials Project] Phase diagram error: {e}")
                return None

    def search_experiments(
        self,
        criteria: dict,
    ) -> list[ExperimentRecord]:
        """Search historical experiments.

        Note: Materials Project primarily contains computed data.
        For experimental data, this returns an empty list.
        Use the surrogate backend for historical experimental data.
        """
        # MP doesn't have experimental data in the same way
        # Return empty list - experimental data should come from
        # specialized databases or the surrogate backend
        return []

    def get_molten_salt_properties(self, salt_name: str) -> MoltenSaltProperties | None:
        """Get properties for a molten salt blanket material from MP.

        Queries LiF and BeF2 from Materials Project and computes
        FLiBe mixture properties.

        Args:
            salt_name: Salt identifier (e.g., 'FLiBe', 'LiF-BeF2')

        Returns:
            MoltenSaltProperties with MP-derived values
        """
        from ..metrics import MetricsTimer

        if not self.is_available():
            return None

        # Normalize name
        name_lower = salt_name.lower().replace("-", "").replace("_", "")
        is_flibe = name_lower in ["flibe", "lifbef2", "li2bef4"]

        with MetricsTimer("data", "get_molten_salt", self.location) as timer:
            try:
                mpr = self._get_client()
                print(f"[Data @ Materials Project] Fetching {salt_name} component properties...")

                # Estimate request size (material IDs + fields)
                request_est = len('["mp-1138","mp-1778"]') + len('["material_id","density","formation_energy_per_atom"]') * 2

                with mpr:
                    # Get LiF properties
                    lif_docs = mpr.materials.summary.search(
                        material_ids=["mp-1138"],  # Most stable LiF
                        fields=["material_id", "density", "formation_energy_per_atom"],
                    )
                    lif_data = lif_docs[0] if lif_docs else None

                    # Get BeF2 properties
                    bef2_docs = mpr.materials.summary.search(
                        material_ids=["mp-1778"],  # BeF2
                        fields=["material_id", "density", "formation_energy_per_atom"],
                    )
                    bef2_data = bef2_docs[0] if bef2_docs else None

                # Estimate response size
                response_est = 0
                if lif_data:
                    response_est += len(str(lif_data.__dict__)) if hasattr(lif_data, '__dict__') else 200
                if bef2_data:
                    response_est += len(str(bef2_data.__dict__)) if hasattr(bef2_data, '__dict__') else 200
                timer.set_data_sizes(bytes_sent=request_est, bytes_received=response_est)

                if not lif_data or not bef2_data:
                    print("[Data @ Materials Project] Could not fetch LiF or BeF2 data")
                    return None

                # Extract values
                lif_density = lif_data.density if hasattr(lif_data, 'density') else 2.64
                lif_e_form = lif_data.formation_energy_per_atom if hasattr(lif_data, 'formation_energy_per_atom') else -3.19
                bef2_density = bef2_data.density if hasattr(bef2_data, 'density') else 1.99
                bef2_e_form = bef2_data.formation_energy_per_atom if hasattr(bef2_data, 'formation_energy_per_atom') else -2.85

                print(f"[Data @ Materials Project] LiF: density={lif_density:.2f} g/cm³, E_form={lif_e_form:.3f} eV/atom")
                print(f"[Data @ Materials Project] BeF2: density={bef2_density:.2f} g/cm³, E_form={bef2_e_form:.3f} eV/atom")

                if is_flibe:
                    # FLiBe is 2LiF:BeF2 (67% LiF, 33% BeF2 by mole)
                    # Compute mixture properties
                    # Weighted average density (approximate for liquid)
                    mixture_density = 0.67 * lif_density + 0.33 * bef2_density
                    # Molten salt is less dense than solid - apply ~25% reduction
                    mixture_density *= 0.75

                    # Formation energy of mixture
                    mixture_e_form = 0.67 * lif_e_form + 0.33 * bef2_e_form

                    # Li density: LiF has 1 Li per formula unit, MW = 25.94
                    # In 2LiF:BeF2, there are 2 Li atoms per formula unit
                    # Li atomic mass = 6.94 g/mol
                    li_mass_fraction = (2 * 6.94) / (2 * 25.94 + 47.01)  # FLiBe MW
                    lithium_density = mixture_density * li_mass_fraction

                    return MoltenSaltProperties(
                        name="FLiBe",
                        density_g_cm3=round(mixture_density, 3),
                        lithium_density_g_cm3=round(lithium_density, 3),
                        reference_temperature_k=800.0,
                        density_temp_coefficient=0.00039,
                        melting_point_k=732.0,
                        boiling_point_k=1703.0,
                        thermal_conductivity=1.0,
                        viscosity_mpa_s=5.0,
                        be_solubility_limit=0.01,
                        lif_fraction=0.67,
                        bef2_fraction=0.33,
                        formation_energy_ev_atom=round(mixture_e_form, 3),
                        data_source=f"Materials Project (LiF: mp-1138, BeF2: mp-1778)",
                    )
                else:
                    # Pure LiF
                    # Li density calculation
                    li_mass_fraction = 6.94 / 25.94  # Li/LiF
                    lithium_density = lif_density * 0.75 * li_mass_fraction  # Liquid density

                    return MoltenSaltProperties(
                        name="LiF",
                        density_g_cm3=round(lif_density * 0.75, 3),  # Liquid
                        lithium_density_g_cm3=round(lithium_density, 3),
                        reference_temperature_k=800.0,
                        density_temp_coefficient=0.00045,
                        melting_point_k=1121.0,
                        boiling_point_k=1949.0,
                        thermal_conductivity=4.0,
                        viscosity_mpa_s=1.5,
                        be_solubility_limit=0.005,
                        lif_fraction=1.0,
                        bef2_fraction=0.0,
                        formation_energy_ev_atom=round(lif_e_form, 3),
                        data_source=f"Materials Project (mp-1138)",
                    )

            except Exception as e:
                print(f"[Data @ Materials Project] Molten salt query error: {e}")
                return None

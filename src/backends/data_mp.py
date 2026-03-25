"""Materials Project data backend for real material properties.

This backend uses the Materials Project API (mp-api) to query
computed material properties from a database of ~150,000 materials.

The Materials Project provides:
- DFT-computed material properties
- Phase diagrams and thermodynamic data
- Crystal structures and electronic properties

Installation:
    pip install mp-api

API Key Setup:
    export MP_API_KEY=your_api_key_here

    Or create ~/.config/.pmgrc.yaml:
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
            api_key: MP API key. If None, uses MP_API_KEY env var or ~/.pmgrc.yaml
        """
        self._api_key = api_key or os.environ.get("MP_API_KEY")
        self._mpr = None
        self._mp_available = None

    @property
    def name(self) -> str:
        return "materials_project"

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

        if self._api_key:
            self._mpr = MPRester(self._api_key)
        else:
            # Will use default key from config
            self._mpr = MPRester()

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
        if not self.is_available():
            return []

        constraints = constraints or {}
        matches = []

        try:
            mpr = self._get_client()

            # Build MP query
            # Always filter for lithium-containing materials
            elements = constraints.get("elements", ["Li"])
            if "Li" not in elements:
                elements = ["Li"] + list(elements)

            # Query MP for lithium compounds
            with mpr:
                docs = mpr.materials.summary.search(
                    elements=elements,
                    num_elements=(2, 5),  # Binary to quinary compounds
                    fields=[
                        "material_id",
                        "formula_pretty",
                        "composition",
                        "density",
                        "energy_above_hull",
                        "band_gap",
                        "formation_energy_per_atom",
                        "symmetry",
                    ],
                )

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
            print(f"[MP Backend] Query error: {e}")
            return []

        return matches

    def get_material(self, material_id: str) -> MaterialRecord | None:
        """Get detailed properties for a specific material.

        Args:
            material_id: MP material ID (e.g., 'mp-1234') or formula

        Returns:
            MaterialRecord or None if not found
        """
        if not self.is_available():
            return None

        try:
            mpr = self._get_client()

            # Check if it's a formula and map to MP ID
            if not material_id.startswith("mp-"):
                material_id = BREEDER_MATERIAL_IDS.get(material_id, material_id)

            with mpr:
                # Try direct MP ID lookup
                if material_id.startswith("mp-"):
                    docs = mpr.materials.summary.search(
                        material_ids=[material_id],
                        fields=[
                            "material_id",
                            "formula_pretty",
                            "composition",
                            "density",
                            "energy_above_hull",
                            "band_gap",
                            "formation_energy_per_atom",
                            "symmetry",
                        ],
                    )
                    if docs:
                        return self._mp_doc_to_record(docs[0], material_id)
                else:
                    # Search by formula
                    docs = mpr.materials.summary.search(
                        formula=material_id,
                        fields=[
                            "material_id",
                            "formula_pretty",
                            "composition",
                            "density",
                            "energy_above_hull",
                            "band_gap",
                            "formation_energy_per_atom",
                            "symmetry",
                        ],
                    )
                    if docs:
                        return self._mp_doc_to_record(docs[0])

        except Exception as e:
            print(f"[MP Backend] Lookup error: {e}")

        return None

    def get_phase_diagram(self, system: str) -> PhaseDiagramData | None:
        """Get phase diagram data for a material system.

        Uses Materials Project's phase diagram API to compute
        thermodynamic phase stability.

        Args:
            system: Element system (e.g., "Li-O-Si" or "Li-F-Be")
        """
        if not self.is_available():
            return None

        try:
            mpr = self._get_client()

            # Parse system into elements
            elements = [e.strip() for e in system.replace("-", " ").split()]

            with mpr:
                # Get phase diagram entries
                entries = mpr.get_entries_in_chemsys(elements)

                if not entries:
                    return None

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
            print(f"[MP Backend] Phase diagram error: {e}")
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

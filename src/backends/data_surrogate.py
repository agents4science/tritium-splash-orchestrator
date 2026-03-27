"""Surrogate data backend using in-memory material catalog.

This backend uses a curated in-memory catalog of breeder materials
for fast, deterministic queries. Use this for:
- Local development without API keys
- Unit testing with predictable results
- Offline operation

The catalog includes key tritium breeding materials from
70 years of molten salt and ceramic breeder research.
"""

from .data_base import (
    DataBackend,
    MaterialRecord,
    MoltenSaltProperties,
    PhaseDiagramData,
    ExperimentRecord,
)


# Molten salt properties for blanket materials
MOLTEN_SALT_CATALOG = {
    "FLiBe": MoltenSaltProperties(
        name="FLiBe",
        density_g_cm3=1.94,
        lithium_density_g_cm3=0.28,
        reference_temperature_k=800.0,
        density_temp_coefficient=0.00039,  # ~0.039% per K
        melting_point_k=732.0,
        boiling_point_k=1703.0,
        thermal_conductivity=1.0,
        viscosity_mpa_s=5.0,
        be_solubility_limit=0.01,  # ~1% Be solubility
        lif_fraction=0.67,  # 2LiF:BeF2
        bef2_fraction=0.33,
        formation_energy_ev_atom=-3.18,  # From LiF + BeF2
        data_source="ORNL-MSR-Program + Bessmann-2019",
    ),
    "LiF-BeF2": MoltenSaltProperties(
        name="LiF-BeF2",
        density_g_cm3=1.94,
        lithium_density_g_cm3=0.28,
        reference_temperature_k=800.0,
        density_temp_coefficient=0.00039,
        melting_point_k=732.0,
        boiling_point_k=1703.0,
        thermal_conductivity=1.0,
        viscosity_mpa_s=5.0,
        be_solubility_limit=0.01,
        lif_fraction=0.67,
        bef2_fraction=0.33,
        formation_energy_ev_atom=-3.18,
        data_source="ORNL-MSR-Program",
    ),
    "LiF": MoltenSaltProperties(
        name="LiF",
        density_g_cm3=2.64,
        lithium_density_g_cm3=0.54,
        reference_temperature_k=800.0,
        density_temp_coefficient=0.00045,
        melting_point_k=1121.0,
        boiling_point_k=1949.0,
        thermal_conductivity=4.0,
        viscosity_mpa_s=1.5,
        be_solubility_limit=0.005,  # Lower Be solubility without BeF2
        lif_fraction=1.0,
        bef2_fraction=0.0,
        formation_energy_ev_atom=-3.19,
        data_source="CRC Handbook",
    ),
}


# Curated material catalog for tritium breeding applications
MATERIAL_CATALOG = {
    "Li4SiO4": MaterialRecord(
        material_id="Li4SiO4",
        formula="Li4SiO4",
        name="Lithium Orthosilicate",
        lithium_density=0.51,
        melting_point_k=1528,
        thermal_conductivity=2.5,
        density=2.39,
        li6_natural_abundance=0.075,
        phase="solid",
        data_source="Bessmann-ORNL-2019",
        additional_properties={
            "crystal_system": "monoclinic",
            "space_group": "P21/m",
        },
    ),
    "Li2TiO3": MaterialRecord(
        material_id="Li2TiO3",
        formula="Li2TiO3",
        name="Lithium Metatitanate",
        lithium_density=0.43,
        melting_point_k=1808,
        thermal_conductivity=3.0,
        density=3.43,
        li6_natural_abundance=0.075,
        phase="solid",
        data_source="Bessmann-ORNL-2019",
        additional_properties={
            "crystal_system": "monoclinic",
            "space_group": "C2/c",
        },
    ),
    "Li2O": MaterialRecord(
        material_id="Li2O",
        formula="Li2O",
        name="Lithium Oxide",
        lithium_density=0.94,
        melting_point_k=1711,
        thermal_conductivity=4.0,
        density=2.01,
        li6_natural_abundance=0.075,
        phase="solid",
        data_source="Bessmann-ORNL-2019",
        additional_properties={
            "crystal_system": "cubic",
            "space_group": "Fm-3m",
        },
    ),
    "FLiBe": MaterialRecord(
        material_id="FLiBe",
        formula="Li2BeF4",
        name="Lithium Fluoride - Beryllium Fluoride",
        lithium_density=0.28,
        melting_point_k=732,
        thermal_conductivity=1.0,
        density=1.94,
        li6_natural_abundance=0.075,
        phase="molten salt",
        data_source="Bessmann-ORNL-2019",
        additional_properties={
            "viscosity_pa_s": 0.005,
            "heat_capacity_j_kg_k": 2380,
        },
    ),
    "LiF": MaterialRecord(
        material_id="LiF",
        formula="LiF",
        name="Lithium Fluoride",
        lithium_density=0.54,
        melting_point_k=1121,
        thermal_conductivity=4.0,
        density=2.64,
        li6_natural_abundance=0.075,
        phase="solid",
        data_source="Bessmann-ORNL-2019",
        additional_properties={
            "crystal_system": "cubic",
            "space_group": "Fm-3m",
        },
    ),
    "Li2ZrO3": MaterialRecord(
        material_id="Li2ZrO3",
        formula="Li2ZrO3",
        name="Lithium Zirconate",
        lithium_density=0.38,
        melting_point_k=1888,
        thermal_conductivity=2.0,
        density=4.15,
        li6_natural_abundance=0.075,
        phase="solid",
        data_source="Computed",
        additional_properties={
            "crystal_system": "monoclinic",
        },
    ),
}

# Phase diagram data
PHASE_DIAGRAMS = {
    "Li2O-SiO2": PhaseDiagramData(
        system="Li2O-SiO2",
        components=["Li2O", "SiO2"],
        phases=["Li2O", "Li4SiO4", "Li2SiO3", "Li2Si2O5", "SiO2"],
        eutectic_points=[
            {"composition": "Li4SiO4-Li2SiO3", "temperature_k": 1297},
            {"composition": "Li2SiO3-Li2Si2O5", "temperature_k": 1306},
        ],
        liquidus_available=True,
        data_source="Kracek-1930, Revised Bessmann-2019",
    ),
    "LiF-BeF2": PhaseDiagramData(
        system="LiF-BeF2",
        components=["LiF", "BeF2"],
        phases=["LiF", "Li2BeF4", "LiBeF3", "BeF2"],
        eutectic_points=[
            {"composition": "2LiF-BeF2 (FLiBe)", "temperature_k": 732, "mol_fraction_BeF2": 0.33},
        ],
        liquidus_available=True,
        data_source="ORNL-MSR-Program",
    ),
    "Li-F-Be": PhaseDiagramData(
        system="Li-F-Be",
        components=["Li", "F", "Be"],
        phases=["LiF", "BeF2", "Li2BeF4", "LiBeF3"],
        eutectic_points=[
            {"composition": "FLiBe", "temperature_k": 732},
        ],
        liquidus_available=True,
        data_source="ORNL-MSR-Program",
    ),
}

# Historical experimental data
EXPERIMENTS = [
    ExperimentRecord(
        experiment_id="EXP-1987-001",
        material="Li4SiO4",
        property_measured="tritium_retention",
        value=0.12,
        unit="fraction",
        temperature_k=773,
        reference="Tanaka et al., J. Nucl. Mater. 1987",
        year=1987,
    ),
    ExperimentRecord(
        experiment_id="EXP-1995-042",
        material="Li2TiO3",
        property_measured="tritium_retention",
        value=0.18,
        unit="fraction",
        temperature_k=773,
        reference="Penzhorn et al., Fusion Eng. Des. 1995",
        year=1995,
    ),
    ExperimentRecord(
        experiment_id="EXP-2001-015",
        material="Li4SiO4",
        property_measured="thermal_conductivity",
        value=2.5,
        unit="W/(m·K)",
        temperature_k=800,
        reference="Zhu et al., J. Nucl. Mater. 2001",
        year=2001,
    ),
    ExperimentRecord(
        experiment_id="EXP-1968-MSR",
        material="FLiBe",
        property_measured="tritium_solubility",
        value=2.3e-4,
        unit="mol/cm³",
        temperature_k=923,
        reference="Briggs, ORNL-4344, 1968",
        year=1968,
    ),
    ExperimentRecord(
        experiment_id="EXP-2015-ITER",
        material="Li4SiO4",
        property_measured="tbr",
        value=1.05,
        unit="ratio",
        temperature_k=773,
        reference="Fischer et al., Fusion Eng. Des. 2015",
        year=2015,
    ),
]


class SurrogateDataBackend(DataBackend):
    """Surrogate data backend using in-memory catalogs.

    Provides instant, deterministic results for development and testing.
    """

    def __init__(self):
        """Initialize surrogate backend with curated catalogs."""
        self._materials = MATERIAL_CATALOG
        self._phase_diagrams = PHASE_DIAGRAMS
        self._experiments = EXPERIMENTS
        self._molten_salts = MOLTEN_SALT_CATALOG

    @property
    def name(self) -> str:
        return "surrogate"

    @property
    def location(self) -> str:
        return "local"

    def is_available(self) -> bool:
        """Surrogate is always available - no external dependencies."""
        return True

    def query_materials(
        self,
        constraints: dict | None = None,
    ) -> list[MaterialRecord]:
        """Query materials matching specified constraints."""
        constraints = constraints or {}
        matches = []

        for material_id, record in self._materials.items():
            # Apply filters
            if "min_lithium_density" in constraints:
                if record.lithium_density < constraints["min_lithium_density"]:
                    continue

            if "max_melting_point_k" in constraints:
                if record.melting_point_k and record.melting_point_k > constraints["max_melting_point_k"]:
                    continue

            if "phase" in constraints:
                if record.phase != constraints["phase"]:
                    continue

            if "elements" in constraints:
                # Check if formula contains required elements
                required = set(constraints["elements"])
                # Simple element check (not a full parser)
                formula = record.formula
                if not all(elem in formula for elem in required):
                    continue

            matches.append(record)

        return matches

    def get_material(self, material_id: str) -> MaterialRecord | None:
        """Get detailed properties for a specific material."""
        return self._materials.get(material_id)

    def get_phase_diagram(self, system: str) -> PhaseDiagramData | None:
        """Get phase diagram data for a material system."""
        # Direct lookup
        if system in self._phase_diagrams:
            return self._phase_diagrams[system]

        # Try to match by components
        for key, diagram in self._phase_diagrams.items():
            # Check if system components match
            system_parts = set(system.replace("-", " ").split())
            key_parts = set(key.replace("-", " ").split())
            if system_parts == key_parts:
                return diagram

        return None

    def search_experiments(
        self,
        criteria: dict,
    ) -> list[ExperimentRecord]:
        """Search historical experiments matching criteria."""
        matches = []

        for exp in self._experiments:
            if "material" in criteria:
                if exp.material != criteria["material"]:
                    continue

            if "property" in criteria:
                if exp.property_measured != criteria["property"]:
                    continue

            if "year_min" in criteria:
                if exp.year and exp.year < criteria["year_min"]:
                    continue

            if "year_max" in criteria:
                if exp.year and exp.year > criteria["year_max"]:
                    continue

            matches.append(exp)

        return matches

    def get_molten_salt_properties(self, salt_name: str) -> MoltenSaltProperties | None:
        """Get properties for a molten salt blanket material.

        Args:
            salt_name: Salt identifier (e.g., 'FLiBe', 'LiF-BeF2')

        Returns:
            MoltenSaltProperties or None if not found
        """
        # Direct lookup
        if salt_name in self._molten_salts:
            return self._molten_salts[salt_name]

        # Try case-insensitive match
        for key, props in self._molten_salts.items():
            if key.lower() == salt_name.lower():
                return props

        return None

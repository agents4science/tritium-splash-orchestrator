"""Data Working Group agent for material catalogs and experimental data."""

import asyncio

from academy.agent import Agent, action


# Dummy material catalog (in reality, would query ORNL databases)
MATERIAL_CATALOG = {
    "Li4SiO4": {
        "name": "Lithium Orthosilicate",
        "formula": "Li4SiO4",
        "lithium_density": 0.51,  # g/cm³
        "melting_point_k": 1528,
        "thermal_conductivity": 2.5,  # W/m·K
        "li6_natural_abundance": 0.075,
        "data_source": "Bessmann-ORNL-2019",
    },
    "Li2TiO3": {
        "name": "Lithium Metatitanate",
        "formula": "Li2TiO3",
        "lithium_density": 0.43,
        "melting_point_k": 1808,
        "thermal_conductivity": 3.0,
        "li6_natural_abundance": 0.075,
        "data_source": "Bessmann-ORNL-2019",
    },
    "Li2O": {
        "name": "Lithium Oxide",
        "formula": "Li2O",
        "lithium_density": 0.94,
        "melting_point_k": 1711,
        "thermal_conductivity": 4.0,
        "li6_natural_abundance": 0.075,
        "data_source": "Bessmann-ORNL-2019",
    },
    "FLiBe": {
        "name": "Lithium Fluoride - Beryllium Fluoride",
        "formula": "Li2BeF4",
        "lithium_density": 0.28,
        "melting_point_k": 732,
        "thermal_conductivity": 1.0,
        "li6_natural_abundance": 0.075,
        "phase": "molten salt",
        "data_source": "Bessmann-ORNL-2019",
    },
}


class DataAgent(Agent):
    """Data service agent providing material catalogs and experimental data.

    This agent simulates the Data WG's services for querying historical
    experimental data and material property catalogs compiled from 70 years
    of molten salt and breeder material research.
    """

    def __init__(self):
        super().__init__()
        self._version = "1.0.0"
        self._catalog = MATERIAL_CATALOG

    @action
    async def health(self) -> dict:
        """Health check endpoint."""
        return {
            "status": "healthy",
            "version": self._version,
            "service": "data",
            "catalog_size": len(self._catalog),
        }

    @action
    async def query_materials(
        self,
        constraints: dict | None = None,
    ) -> dict:
        """Query materials matching specified constraints.

        Args:
            constraints: Filter criteria such as:
                - min_lithium_density: Minimum lithium density (g/cm³)
                - max_melting_point_k: Maximum melting point (K)
                - phase: "solid" or "molten salt"

        Returns:
            List of matching materials with their properties
        """
        print(f"[Data] Querying materials with constraints: {constraints}")

        await asyncio.sleep(0.2)

        constraints = constraints or {}
        matches = []

        for material_id, props in self._catalog.items():
            # Apply filters
            if "min_lithium_density" in constraints:
                if props["lithium_density"] < constraints["min_lithium_density"]:
                    continue
            if "max_melting_point_k" in constraints:
                if props["melting_point_k"] > constraints["max_melting_point_k"]:
                    continue
            if "phase" in constraints:
                mat_phase = props.get("phase", "solid")
                if mat_phase != constraints["phase"]:
                    continue

            matches.append({"id": material_id, **props})

        print(f"[Data] Found {len(matches)} matching materials")

        return {
            "status": "completed",
            "query": constraints,
            "outputs": {
                "materials": matches,
                "count": len(matches),
            },
        }

    @action
    async def get_material_properties(
        self,
        material_id: str,
    ) -> dict:
        """Get detailed properties for a specific material.

        Args:
            material_id: Material identifier (e.g., "Li4SiO4")

        Returns:
            Full property record from the catalog
        """
        print(f"[Data] Looking up properties for {material_id}")

        await asyncio.sleep(0.1)

        if material_id not in self._catalog:
            return {
                "status": "error",
                "error": f"Material '{material_id}' not found in catalog",
            }

        props = self._catalog[material_id]

        return {
            "status": "completed",
            "material_id": material_id,
            "outputs": props,
            "provenance": {
                "source": props.get("data_source", "unknown"),
                "catalog_version": self._version,
            },
        }

    @action
    async def get_phase_diagram(
        self,
        system: str,
    ) -> dict:
        """Get phase diagram data for a material system.

        Args:
            system: Material system (e.g., "Li2O-SiO2" or "LiF-BeF2")

        Returns:
            Phase diagram data including phase boundaries and invariant points
        """
        print(f"[Data] Retrieving phase diagram for {system}")

        await asyncio.sleep(0.3)

        # Dummy phase diagram data
        if "Li2O" in system and "SiO2" in system:
            return {
                "status": "completed",
                "system": system,
                "outputs": {
                    "phases": ["Li2O", "Li4SiO4", "Li2SiO3", "SiO2"],
                    "eutectic_points": [
                        {"composition": "Li4SiO4", "temperature_k": 1528},
                    ],
                    "liquidus_data": "available",
                },
                "provenance": {"source": "Bessmann-ORNL-2019"},
            }
        elif "LiF" in system or "BeF2" in system:
            return {
                "status": "completed",
                "system": system,
                "outputs": {
                    "phases": ["LiF", "BeF2", "Li2BeF4"],
                    "eutectic_points": [
                        {"composition": "Li2BeF4", "temperature_k": 732},
                    ],
                    "liquidus_data": "available",
                },
                "provenance": {"source": "Bessmann-ORNL-2019"},
            }
        else:
            return {
                "status": "completed",
                "system": system,
                "outputs": {
                    "phases": [],
                    "message": "Phase diagram not available for this system",
                },
            }

    @action
    async def search_experiments(
        self,
        criteria: dict,
    ) -> dict:
        """Search historical experiments matching criteria.

        Args:
            criteria: Search criteria such as:
                - material: Material formula
                - property: Property measured (e.g., "tritium_retention")
                - year_min: Minimum publication year

        Returns:
            List of matching experimental records
        """
        print(f"[Data] Searching experiments with criteria: {criteria}")

        await asyncio.sleep(0.2)

        # Dummy experimental data
        experiments = [
            {
                "id": "EXP-1987-001",
                "material": "Li4SiO4",
                "property": "tritium_retention",
                "value": 0.12,
                "temperature_k": 773,
                "reference": "Tanaka et al., J. Nucl. Mater. 1987",
            },
            {
                "id": "EXP-1995-042",
                "material": "Li2TiO3",
                "property": "tritium_retention",
                "value": 0.18,
                "temperature_k": 773,
                "reference": "Penzhorn et al., Fusion Eng. Des. 1995",
            },
            {
                "id": "EXP-2001-015",
                "material": "Li4SiO4",
                "property": "thermal_conductivity",
                "value": 2.5,
                "temperature_k": 800,
                "reference": "Zhu et al., J. Nucl. Mater. 2001",
            },
        ]

        # Filter by criteria
        matches = []
        for exp in experiments:
            if "material" in criteria and exp["material"] != criteria["material"]:
                continue
            if "property" in criteria and exp["property"] != criteria["property"]:
                continue
            matches.append(exp)

        print(f"[Data] Found {len(matches)} matching experiments")

        return {
            "status": "completed",
            "query": criteria,
            "outputs": {
                "experiments": matches,
                "count": len(matches),
            },
        }

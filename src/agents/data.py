"""Data Working Group agent for material catalogs and experimental data.

This agent provides data services using a configurable backend:
- Surrogate: In-memory catalog for fast development/testing (default)
- Materials Project: Real material database via mp-api (for production)

Backend selection via environment variable:
    SPLASH_DATA_BACKEND=surrogate|mp

For Materials Project backend:
    MP_API_KEY=your_api_key_here
"""

import asyncio

from academy.agent import Agent, action

from ..backends import get_data_backend


class DataAgent(Agent):
    """Data service agent providing material catalogs and experimental data.

    Uses a configurable backend (surrogate or Materials Project) for queries.
    The backend is selected via SPLASH_DATA_BACKEND environment variable.

    Provides access to:
    - Material property catalogs (density, thermal conductivity, etc.)
    - Phase diagram data for material systems
    - Historical experimental data from 70 years of breeder research
    """

    def __init__(self):
        super().__init__()
        self._version = "2.0.0"
        self._backend = get_data_backend()

    @action
    async def health(self) -> dict:
        """Health check endpoint."""
        return {
            "status": "healthy",
            "version": self._version,
            "service": "data",
            "backend": self._backend.name,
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
                - elements: Required elements (e.g., ["Li", "O"])

        Returns:
            List of matching materials with their properties
        """
        print(f"[Data] Querying materials with constraints: {constraints}")
        print(f"[Data] Backend: {self._backend.name}")

        # Simulate query time for surrogate
        if self._backend.name == "surrogate":
            await asyncio.sleep(0.2)

        # Use backend for query
        records = self._backend.query_materials(constraints)

        # Convert records to dict format
        matches = []
        for record in records:
            matches.append({
                "id": record.material_id,
                "name": record.name,
                "formula": record.formula,
                "lithium_density": record.lithium_density,
                "melting_point_k": record.melting_point_k,
                "thermal_conductivity": record.thermal_conductivity,
                "li6_natural_abundance": record.li6_natural_abundance,
                "phase": record.phase,
                "data_source": record.data_source,
            })

        print(f"[Data] Found {len(matches)} matching materials")

        return {
            "status": "completed",
            "query": constraints,
            "outputs": {
                "materials": matches,
                "count": len(matches),
            },
            "metrics": {
                "backend": self._backend.name,
            },
        }

    @action
    async def get_material_properties(
        self,
        material_id: str,
    ) -> dict:
        """Get detailed properties for a specific material.

        Args:
            material_id: Material identifier (e.g., "Li4SiO4" or "mp-1234")

        Returns:
            Full property record from the catalog
        """
        print(f"[Data] Looking up properties for {material_id}")
        print(f"[Data] Backend: {self._backend.name}")

        if self._backend.name == "surrogate":
            await asyncio.sleep(0.1)

        # Use backend for lookup
        record = self._backend.get_material(material_id)

        if record is None:
            return {
                "status": "error",
                "error": f"Material '{material_id}' not found in catalog",
            }

        return {
            "status": "completed",
            "material_id": record.material_id,
            "outputs": {
                "name": record.name,
                "formula": record.formula,
                "lithium_density": record.lithium_density,
                "melting_point_k": record.melting_point_k,
                "thermal_conductivity": record.thermal_conductivity,
                "density": record.density,
                "li6_natural_abundance": record.li6_natural_abundance,
                "phase": record.phase,
                "additional_properties": record.additional_properties,
            },
            "provenance": {
                "source": record.data_source,
                "catalog_version": self._version,
                "backend": self._backend.name,
            },
        }

    @action
    async def get_phase_diagram(
        self,
        system: str,
    ) -> dict:
        """Get phase diagram data for a material system.

        Args:
            system: Material system (e.g., "Li2O-SiO2" or "LiF-BeF2" or "Li-F-Be")

        Returns:
            Phase diagram data including phase boundaries and invariant points
        """
        print(f"[Data] Retrieving phase diagram for {system}")
        print(f"[Data] Backend: {self._backend.name}")

        if self._backend.name == "surrogate":
            await asyncio.sleep(0.3)

        # Use backend for phase diagram
        diagram = self._backend.get_phase_diagram(system)

        if diagram is None:
            return {
                "status": "completed",
                "system": system,
                "outputs": {
                    "phases": [],
                    "message": "Phase diagram not available for this system",
                },
            }

        return {
            "status": "completed",
            "system": diagram.system,
            "outputs": {
                "components": diagram.components,
                "phases": diagram.phases,
                "eutectic_points": diagram.eutectic_points,
                "liquidus_data": "available" if diagram.liquidus_available else "not available",
            },
            "provenance": {
                "source": diagram.data_source,
                "backend": self._backend.name,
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
                - year_max: Maximum publication year

        Returns:
            List of matching experimental records
        """
        print(f"[Data] Searching experiments with criteria: {criteria}")
        print(f"[Data] Backend: {self._backend.name}")

        if self._backend.name == "surrogate":
            await asyncio.sleep(0.2)

        # Use backend for search
        records = self._backend.search_experiments(criteria)

        # Convert records to dict format
        matches = []
        for record in records:
            matches.append({
                "id": record.experiment_id,
                "material": record.material,
                "property": record.property_measured,
                "value": record.value,
                "unit": record.unit,
                "temperature_k": record.temperature_k,
                "reference": record.reference,
                "year": record.year,
            })

        print(f"[Data] Found {len(matches)} matching experiments")

        return {
            "status": "completed",
            "query": criteria,
            "outputs": {
                "experiments": matches,
                "count": len(matches),
            },
            "metrics": {
                "backend": self._backend.name,
            },
        }

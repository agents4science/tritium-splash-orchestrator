"""Abstract interface for material data backends.

This module defines the interface that all data backends must implement,
enabling a configurable backend architecture for switching between surrogate
catalogs and real materials databases (Materials Project, AFLOW, etc.).

The data backend handles:
- Material property queries
- Phase diagram retrieval
- Experimental data searches
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class MaterialRecord:
    """Standardized material property record."""

    material_id: str
    """Unique identifier (e.g., 'mp-1234' or 'Li4SiO4')."""

    formula: str
    """Chemical formula."""

    name: str
    """Common name."""

    lithium_density: float
    """Lithium density in g/cm³."""

    melting_point_k: float | None
    """Melting point in Kelvin."""

    thermal_conductivity: float | None
    """Thermal conductivity in W/(m·K)."""

    density: float | None = None
    """Bulk density in g/cm³."""

    li6_natural_abundance: float = 0.075
    """Natural Li-6 isotopic abundance."""

    phase: str = "solid"
    """Phase at room temperature (solid, liquid, molten salt)."""

    data_source: str = "unknown"
    """Data provenance."""

    additional_properties: dict = field(default_factory=dict)
    """Additional computed or experimental properties."""


@dataclass
class PhaseDiagramData:
    """Phase diagram information for a material system."""

    system: str
    """System description (e.g., 'Li2O-SiO2')."""

    components: list[str]
    """Component phases."""

    phases: list[str]
    """Stable phases in the system."""

    eutectic_points: list[dict]
    """Eutectic compositions and temperatures."""

    liquidus_available: bool = False
    """Whether liquidus curve data is available."""

    data_source: str = "unknown"
    """Data provenance."""


@dataclass
class ExperimentRecord:
    """Historical experimental data record."""

    experiment_id: str
    """Unique identifier."""

    material: str
    """Material formula."""

    property_measured: str
    """Property measured (e.g., 'tritium_retention')."""

    value: float
    """Measured value."""

    unit: str = ""
    """Unit of measurement."""

    temperature_k: float | None = None
    """Temperature of measurement."""

    reference: str = ""
    """Literature reference."""

    year: int | None = None
    """Publication year."""


class DataBackend(ABC):
    """Abstract base class for material data backends.

    Implementations:
    - SurrogateDataBackend: Uses in-memory catalog for fast results
    - MaterialsProjectBackend: Uses Materials Project API

    Example:
        >>> from src.backends import get_data_backend
        >>> backend = get_data_backend()
        >>> materials = backend.query_materials(min_lithium_density=0.4)
        >>> print(f"Found {len(materials)} materials")
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Backend identifier for logging and status reporting."""
        pass

    @abstractmethod
    def query_materials(
        self,
        constraints: dict | None = None,
    ) -> list[MaterialRecord]:
        """Query materials matching specified constraints.

        Args:
            constraints: Filter criteria such as:
                - min_lithium_density: Minimum lithium density (g/cm³)
                - max_melting_point_k: Maximum melting point (K)
                - phase: "solid" or "molten salt"
                - elements: Required elements (e.g., ["Li", "O"])

        Returns:
            List of matching MaterialRecord objects
        """
        pass

    @abstractmethod
    def get_material(self, material_id: str) -> MaterialRecord | None:
        """Get detailed properties for a specific material.

        Args:
            material_id: Material identifier

        Returns:
            MaterialRecord or None if not found
        """
        pass

    @abstractmethod
    def get_phase_diagram(self, system: str) -> PhaseDiagramData | None:
        """Get phase diagram data for a material system.

        Args:
            system: Material system (e.g., "Li2O-SiO2" or "Li-F-Be")

        Returns:
            PhaseDiagramData or None if not available
        """
        pass

    @abstractmethod
    def search_experiments(
        self,
        criteria: dict,
    ) -> list[ExperimentRecord]:
        """Search historical experiments matching criteria.

        Args:
            criteria: Search criteria such as:
                - material: Material formula
                - property: Property measured
                - year_min: Minimum publication year

        Returns:
            List of matching ExperimentRecord objects
        """
        pass

    @abstractmethod
    def is_available(self) -> bool:
        """Check if this backend is available.

        Returns:
            True if backend can be used, False otherwise
        """
        pass

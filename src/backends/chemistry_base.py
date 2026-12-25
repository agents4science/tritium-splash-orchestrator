"""Abstract interface for chemistry computation backends.

This module defines the interface that all chemistry backends must implement,
enabling a configurable backend architecture for switching between surrogate
physics models and real atomistic calculations (MACE, DFT, etc.).

The chemistry backend handles:
- Tritium species distribution (T2, TF, T+, T0)
- Binding energy calculations
- Be + TF → T2 + BeF2 reaction kinetics
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class ChemistryResult:
    """Standardized result from chemistry calculations.

    All backends return this data structure to ensure consistent
    interface regardless of the underlying computation method.
    """

    t2_yield: float
    """Fraction of tritium as extractable T2 gas (0-1)."""

    species_distribution: dict[str, float]
    """Distribution of tritium species: {T2, TF, T+, T0} fractions."""

    retention_fraction: float
    """Fraction of tritium retained in the salt (0-1)."""

    release_rate: float
    """Tritium release rate (1/s)."""

    dft_accuracy: float
    """Estimated accuracy of DFT/ML predictions (0-1)."""

    dft_uncertainty: float
    """Uncertainty in predictions."""

    binding_energies_ev: dict[str, float]
    """Binding energies for tritium species (eV)."""

    nn_trained: bool = True
    """Whether neural network surrogate was used."""

    compute_time_s: float = 0.0
    """Wall-clock time for computation."""

    surrogate_reason: str | None = field(default=None, kw_only=True)
    """Why a surrogate supplied this result in place of the requested backend."""


@dataclass
class AdditiveResult:
    """Result from Be additive reaction calculation."""

    applied: bool
    """Whether additives were evaluated."""

    additive: str
    """Additive used (e.g., 'Be')."""

    concentration: float
    """Additive concentration."""

    t2_yield: float
    """Improved T2 yield after reaction."""

    reaction_extent: float
    """Fraction of TF converted to T2."""

    species_distribution: dict[str, float]
    """Updated species fractions after reaction."""

    solubility_limited: bool
    """Whether concentration hit solubility limit."""

    compute_time_s: float = 0.0
    """Wall-clock time for computation."""


class ChemistryBackend(ABC):
    """Abstract base class for chemistry computation backends.

    Implementations:
    - SurrogateChemistryBackend: Uses BeckPhysicsModel for fast results
    - MACEChemistryBackend: Uses MACE neural network potential

    Example:
        >>> from src.backends.chemistry import get_chemistry_backend
        >>> backend = get_chemistry_backend()
        >>> result = backend.analyze_retention("FLiBe", 850.0, screening_data)
        >>> print(f"T2 yield: {result.t2_yield:.2%}")
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Backend identifier for logging and status reporting."""
        pass

    @property
    @abstractmethod
    def location(self) -> str:
        """Where this backend runs (e.g., 'local', 'Sophia @ ALCF')."""
        pass

    @abstractmethod
    def analyze_retention(
        self,
        material: str,
        temperature_k: float,
        screening_results: dict | None = None,
        material_properties: dict | None = None,
    ) -> ChemistryResult:
        """Analyze tritium retention and species distribution.

        Computes the equilibrium distribution of tritium species in the
        molten salt, along with binding energies and DFT accuracy estimates.

        Args:
            material: Material specification (e.g., "FLiBe")
            temperature_k: Operating temperature in Kelvin
            screening_results: Optional neutronics screening results
            material_properties: Optional material properties from data backend
                (density, formation energy, thermal conductivity, etc.)

        Returns:
            ChemistryResult with species distribution and metrics
        """
        pass

    @abstractmethod
    def compute_binding_energies(
        self,
        species: list[str],
        material: str,
        temperature_k: float,
    ) -> dict[str, float]:
        """Compute binding energies for tritium species.

        Args:
            species: List of species (e.g., ["T-F", "T-Li", "T-Be"])
            material: Host material
            temperature_k: Temperature in Kelvin

        Returns:
            Dict mapping species to binding energy in eV
        """
        pass

    @abstractmethod
    def compute_additive_reaction(
        self,
        temperature_k: float,
        be_concentration: float,
        chemistry_results: ChemistryResult | dict,
        quantum_corrections: dict | None = None,
    ) -> AdditiveResult:
        """Compute Be + TF → T2 + BeF2 reaction.

        This is Beck's key insight: beryllium acts as a getter to convert
        bound TF to extractable T2 gas.

        Args:
            temperature_k: Operating temperature
            be_concentration: Beryllium concentration (0-0.01)
            chemistry_results: Baseline chemistry results
            quantum_corrections: Optional quantum energy corrections

        Returns:
            AdditiveResult with improved T2 yield
        """
        pass

    @abstractmethod
    def is_available(self) -> bool:
        """Check if this backend is available (dependencies installed).

        Returns:
            True if backend can be used, False otherwise
        """
        pass

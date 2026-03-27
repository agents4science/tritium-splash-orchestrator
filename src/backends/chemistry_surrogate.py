"""Surrogate chemistry backend using BeckPhysicsModel.

This backend wraps the existing BeckPhysicsModel to provide instant,
deterministic chemistry calculations. Use this for:
- Local development without atomistic simulation software
- Unit testing with predictable results
- Quick optimization iterations

The surrogate model has physically-motivated behavior with realistic
temperature dependence and Be additive kinetics.
"""

from .chemistry_base import ChemistryBackend, ChemistryResult, AdditiveResult
from ..physics_model import get_physics_model


class SurrogateChemistryBackend(ChemistryBackend):
    """Surrogate chemistry using BeckPhysicsModel.

    Provides instant, deterministic results for development and testing.
    """

    def __init__(self, seed: int | None = None):
        """Initialize surrogate backend.

        Args:
            seed: Random seed for reproducibility (passed to physics model)
        """
        self._physics = get_physics_model(seed)

    @property
    def name(self) -> str:
        return "surrogate"

    @property
    def location(self) -> str:
        return "local"

    def is_available(self) -> bool:
        """Surrogate is always available - no external dependencies."""
        return True

    def analyze_retention(
        self,
        material: str,
        temperature_k: float,
        screening_results: dict | None = None,
        material_properties: dict | None = None,
    ) -> ChemistryResult:
        """Analyze tritium retention using BeckPhysicsModel.chemistry()."""
        # Default screening data if not provided
        screening_data = screening_results or {"li_density_g_cm3": 0.45}

        # Use lithium density from material properties if available
        if material_properties:
            li_density = material_properties.get("lithium_density_g_cm3")
            if li_density is not None:
                screening_data = screening_data.copy()
                screening_data["li_density_g_cm3"] = li_density
                print(f"[Surrogate] Using Li density from MP: {li_density:.3f} g/cm³")

        # Use physics model
        result = self._physics.chemistry(
            temperature_k=temperature_k,
            screening_results=screening_data,
            material=material,
        )

        return ChemistryResult(
            t2_yield=result.t2_yield,
            species_distribution=result.species_distribution,
            retention_fraction=result.retention_fraction,
            release_rate=result.release_rate,
            dft_accuracy=result.dft_accuracy,
            dft_uncertainty=result.dft_uncertainty,
            binding_energies_ev=result.binding_energies_ev,
            nn_trained=result.nn_trained,
            compute_time_s=0.0,
        )

    def compute_binding_energies(
        self,
        species: list[str],
        material: str,
        temperature_k: float,
    ) -> dict[str, float]:
        """Compute binding energies using BeckPhysicsModel."""
        # Get full chemistry result
        result = self._physics.chemistry(
            temperature_k=temperature_k,
            screening_results={"li_density_g_cm3": 0.45},
            material=material,
        )

        # Filter to requested species
        binding_energies = {}
        for s in species:
            if s in result.binding_energies_ev:
                binding_energies[s] = result.binding_energies_ev[s]
            else:
                # Default for unknown species
                binding_energies[s] = -2.0 + self._physics._random() * 0.5

        return binding_energies

    def compute_additive_reaction(
        self,
        temperature_k: float,
        be_concentration: float,
        chemistry_results: ChemistryResult | dict,
        quantum_corrections: dict | None = None,
    ) -> AdditiveResult:
        """Compute Be + TF reaction using BeckPhysicsModel.additives()."""
        # Convert ChemistryResult to dict if needed
        if isinstance(chemistry_results, ChemistryResult):
            chem_dict = {
                "t2_yield": chemistry_results.t2_yield,
                "species_distribution": chemistry_results.species_distribution,
                "binding_energies_ev": chemistry_results.binding_energies_ev,
            }
        else:
            chem_dict = chemistry_results

        # Use physics model
        result = self._physics.additives(
            temperature_k=temperature_k,
            be_concentration=be_concentration,
            chemistry_results=chem_dict,
            quantum_results=quantum_corrections,
            t2_threshold=1.0,  # Set high so we always compute (skip only if T2 >= 100%)
        )

        return AdditiveResult(
            applied=result.applied,
            additive=result.additive,
            concentration=result.concentration,
            t2_yield=result.t2_yield,
            reaction_extent=result.reaction_extent,
            species_distribution=result.species_distribution,
            solubility_limited=result.solubility_limited,
            compute_time_s=0.0,
        )

"""Chemistry Working Group agent for tritium retention and reaction modeling.

This agent provides chemistry calculations using a configurable backend:
- Surrogate: BeckPhysicsModel for fast development/testing (default)
- MACE: Neural network potential with Arrhenius kinetics (for HPC/production)

Backend selection via environment variable:
    SPLASH_CHEMISTRY_BACKEND=surrogate|mace

For MACE with a custom model:
    MACE_MODEL_PATH=/path/to/mace_model.pt

The chemistry backend handles:
- Temperature-dependent tritium species distribution (T0, T+, TF, T2)
- DFT/ML accuracy estimates with systematic errors
- Be additive reactions for T2 production: 2TF + Be → T2 + BeF2
- Binding energy calculations for tritium species
"""

import asyncio

from academy.agent import Agent, action

from ..backends import get_chemistry_backend


class ChemistryAgent(Agent):
    """Chemistry service agent providing tritium chemistry analysis.

    Uses a configurable backend (surrogate or MACE) for calculations.
    The backend is selected via SPLASH_CHEMISTRY_BACKEND environment variable.
    """

    def __init__(self):
        super().__init__()
        self._version = "2.0.0"
        self._backend = get_chemistry_backend()
        self._computation_count = 0
        self._last_t2_yield: float | None = None

    @action
    async def health(self) -> dict:
        """Health check endpoint with computation stats."""
        return {
            "status": "healthy",
            "version": self._version,
            "service": "chemistry",
            "backend": self._backend.name,
            "computations": self._computation_count,
            "last_t2_yield": self._last_t2_yield,
        }

    @action
    async def analyze_retention(
        self,
        material: str,
        temperature_k: float,
        tritium_concentration: float | None = None,
        screening_results: dict | None = None,
    ) -> dict:
        """Analyze tritium retention and species distribution in breeding materials.

        Uses the configured backend to compute:
        - Tritium species distribution (T0, T+, TF, T2)
        - Retention fraction and release rate
        - DFT/ML accuracy estimates
        - Binding energies for tritium species

        Args:
            material: Material formula (e.g., "FLiBe", "Li4SiO4")
            temperature_k: Operating temperature in Kelvin
            tritium_concentration: Tritium concentration from neutronics (atoms/cm³)
            screening_results: Optional results from neutronics screening stage

        Returns:
            Retention analysis results including species distribution and accuracy
        """
        print(f"[Chemistry] Analyzing tritium retention in {material} at {temperature_k}K")
        print(f"[Chemistry] Backend: {self._backend.name}")

        # Simulate computation time for surrogate
        if self._backend.name == "surrogate":
            await asyncio.sleep(0.5)

        # Use backend for calculations
        chemistry_result = self._backend.analyze_retention(
            material=material,
            temperature_k=temperature_k,
            screening_results=screening_results,
        )

        result = {
            "status": "completed",
            "material": material,
            "temperature_k": temperature_k,
            "outputs": {
                "retention_fraction": round(chemistry_result.retention_fraction, 4),
                "release_rate": round(chemistry_result.release_rate, 6),
                "t2_yield": round(chemistry_result.t2_yield, 4),
                "species_distribution": {
                    k: round(v, 4) for k, v in chemistry_result.species_distribution.items()
                },
                "accuracy": round(chemistry_result.dft_accuracy, 4),
                "uncertainty": round(chemistry_result.dft_uncertainty, 4),
                "binding_energies_ev": {
                    k: round(v, 3) for k, v in chemistry_result.binding_energies_ev.items()
                },
                "nn_trained": chemistry_result.nn_trained,
            },
            "metrics": {
                "compute_time_ms": int(chemistry_result.compute_time_s * 1000),
                "backend": self._backend.name,
            },
        }

        # Track for monitoring
        self._computation_count += 1
        self._last_t2_yield = result['outputs']['t2_yield']

        print(f"[Chemistry] T2 yield: {result['outputs']['t2_yield']:.2%}")
        print(f"[Chemistry] Species: {result['outputs']['species_distribution']}")
        print(f"[Chemistry] DFT accuracy: {result['outputs']['accuracy']:.2f}")
        return result

    @action
    async def predict_reaction(
        self,
        reactants: list[dict],
        conditions: dict,
        quantum_corrections: dict | None = None,
    ) -> dict:
        """Predict reaction rates and products, especially for Be + TF → T2.

        Uses the configured backend to compute the key reaction:
        2TF + Be → T2 + BeF2

        Args:
            reactants: List of reactant specifications with formula and concentration
            conditions: Reaction conditions (temperature_k, pressure_pa)
            quantum_corrections: Optional quantum energy corrections

        Returns:
            Predicted products and reaction extent
        """
        print(f"[Chemistry] Predicting reaction for {len(reactants)} reactants")
        print(f"[Chemistry] Backend: {self._backend.name}")

        if self._backend.name == "surrogate":
            await asyncio.sleep(0.3)

        temperature_k = conditions.get("temperature_k", 800)

        # Find Be and TF concentrations
        be_concentration = 0.0
        tf_concentration = 0.0
        for reactant in reactants:
            formula = reactant.get("formula", "")
            conc = reactant.get("concentration", 0.0)
            if formula == "Be":
                be_concentration = conc
            elif formula == "TF":
                tf_concentration = conc

        # Check if this is the Be + TF reaction
        if be_concentration > 0 and tf_concentration > 0:
            # First get baseline chemistry
            baseline = self._backend.analyze_retention(
                material="FLiBe",
                temperature_k=temperature_k,
                screening_results=None,
            )

            # Then compute additive reaction
            additives_result = self._backend.compute_additive_reaction(
                temperature_k=temperature_k,
                be_concentration=be_concentration,
                chemistry_results=baseline,
                quantum_corrections=quantum_corrections,
            )

            return {
                "status": "completed",
                "outputs": {
                    "products": [
                        {"formula": "T2", "yield_fraction": round(additives_result.t2_yield, 4)},
                        {"formula": "BeF2", "yield_fraction": round(additives_result.reaction_extent, 4)},
                    ],
                    "reaction_extent": round(additives_result.reaction_extent, 4),
                    "t2_yield": round(additives_result.t2_yield, 4),
                    "species_distribution": {
                        k: round(v, 4) for k, v in additives_result.species_distribution.items()
                    },
                    "solubility_limited": additives_result.solubility_limited,
                    "additive": additives_result.additive,
                    "additive_applied": additives_result.applied,
                },
                "metrics": {
                    "compute_time_ms": int(additives_result.compute_time_s * 1000),
                    "backend": self._backend.name,
                },
            }

        # Generic reaction prediction for other cases
        return {
            "status": "completed",
            "outputs": {
                "products": [
                    {"formula": "unknown", "yield_fraction": 0.0},
                ],
                "rate_constant": 1.2e-3 * (temperature_k / 300),
                "additive_applied": False,
            },
            "metrics": {
                "backend": self._backend.name,
            },
        }

    @action
    async def compute_binding_energies(
        self,
        species: list[str],
        material: str,
        temperature_k: float,
    ) -> dict:
        """Compute binding energies for tritium species.

        Args:
            species: List of species to compute (e.g., ["T-F", "T-Li", "T-Be"])
            material: Host material
            temperature_k: Temperature in Kelvin

        Returns:
            Binding energies in eV for each species
        """
        print(f"[Chemistry] Computing binding energies for {species} in {material}")
        print(f"[Chemistry] Backend: {self._backend.name}")

        if self._backend.name == "surrogate":
            await asyncio.sleep(0.3)

        # Get binding energies from backend
        binding_energies = self._backend.compute_binding_energies(
            species=species,
            material=material,
            temperature_k=temperature_k,
        )

        # Also get accuracy estimate
        chemistry_result = self._backend.analyze_retention(
            material=material,
            temperature_k=temperature_k,
            screening_results=None,
        )

        return {
            "status": "completed",
            "outputs": {
                "binding_energies_ev": {
                    k: round(v, 4) for k, v in binding_energies.items()
                },
                "dft_accuracy": round(chemistry_result.dft_accuracy, 4),
                "uncertainty": round(chemistry_result.dft_uncertainty, 4),
            },
            "metrics": {
                "backend": self._backend.name,
            },
        }

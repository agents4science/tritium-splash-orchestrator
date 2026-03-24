"""Chemistry Working Group agent for tritium retention and reaction modeling.

This agent provides chemistry calculations using the BeckPhysicsModel
for consistent, physically-motivated results that enable meaningful
optimization in the Beck cyclic workflow.

The dummy physics includes:
- Temperature-dependent tritium species distribution (T0, T+, TF, T2)
- DFT accuracy estimates with systematic errors
- Be additive reactions for T2 production: 2TF + Be → T2 + BeF2
- Binding energy calculations for tritium species
"""

import asyncio

from academy.agent import Agent, action

from ..physics_model import get_physics_model, ScreeningResult


class ChemistryAgent(Agent):
    """Chemistry service agent providing tritium chemistry analysis.

    Uses BeckPhysicsModel for consistent dummy physics that allows
    the optimization workflow to demonstrate real convergence behavior.
    """

    def __init__(self):
        super().__init__()
        self._version = "1.0.0"
        self._physics = get_physics_model()

    @action
    async def health(self) -> dict:
        """Health check endpoint."""
        return {
            "status": "healthy",
            "version": self._version,
            "service": "chemistry",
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

        Uses BeckPhysicsModel to compute:
        - Tritium species distribution (T0, T+, TF, T2)
        - Retention fraction and release rate
        - DFT accuracy estimates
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

        # Simulate DFT/NN computation time
        await asyncio.sleep(0.5)

        # Convert screening results to ScreeningResult if provided as dict
        if screening_results is not None:
            if isinstance(screening_results, dict):
                # Create a minimal ScreeningResult-like dict
                screening_data = screening_results
            else:
                screening_data = screening_results
        else:
            # Create dummy screening result
            screening_data = {"li_density_g_cm3": 0.45}

        # Use physics model for consistent results
        chemistry_result = self._physics.chemistry(
            temperature_k=temperature_k,
            screening_results=screening_data,
            material=material,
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
                "compute_time_ms": 500,
                "model_version": "beck-physics-v1",
            },
        }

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

        Uses BeckPhysicsModel to compute the key reaction:
        2TF + Be → T2 + BeF2

        Args:
            reactants: List of reactant specifications with formula and concentration
            conditions: Reaction conditions (temperature_k, pressure_pa)
            quantum_corrections: Optional quantum energy corrections

        Returns:
            Predicted products and reaction extent
        """
        print(f"[Chemistry] Predicting reaction for {len(reactants)} reactants")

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
            # Create a dummy chemistry result for the additives calculation
            dummy_chemistry = {
                "t2_yield": 0.25,  # Base T2 before additives
                "species_distribution": {"TF": tf_concentration, "T2": 0.25, "T+": 0.1, "T0": 0.1},
                "binding_energies_ev": {"T-F": -4.5, "T-Be": -2.1},
            }

            # Use physics model for Be additive reaction
            additives_result = self._physics.additives(
                temperature_k=temperature_k,
                be_concentration=be_concentration,
                chemistry_results=dummy_chemistry,
                quantum_results=quantum_corrections,
                t2_threshold=0.0,  # Always compute additives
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

        await asyncio.sleep(0.3)

        # Use chemistry model to get binding energies
        chemistry_result = self._physics.chemistry(
            temperature_k=temperature_k,
            screening_results={"li_density_g_cm3": 0.45},
            material=material,
        )

        # Filter to requested species
        binding_energies = {}
        for s in species:
            if s in chemistry_result.binding_energies_ev:
                binding_energies[s] = round(chemistry_result.binding_energies_ev[s], 4)
            else:
                # Default value for unknown species
                binding_energies[s] = round(-2.0 + self._physics._random() * 0.5, 4)

        return {
            "status": "completed",
            "outputs": {
                "binding_energies_ev": binding_energies,
                "dft_accuracy": round(chemistry_result.dft_accuracy, 4),
                "uncertainty": round(chemistry_result.dft_uncertainty, 4),
            },
        }

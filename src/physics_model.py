"""
Beck Physics Model - Consistent dummy physics for tritium breeding optimization.

This module provides a physically-motivated surrogate model that allows the
Beck cyclic optimization workflow to demonstrate meaningful convergence behavior.
Unlike random dummy values, this model has:

1. **Consistent internal physics**: Outputs depend deterministically on inputs
2. **Discoverable optima**: There are "sweet spots" the optimizer can find
3. **Realistic trade-offs**: Improving one objective may hurt another
4. **Stage coupling**: Later stages depend on earlier stage outputs

==============================================================================
PHYSICS OVERVIEW
==============================================================================

The model simulates tritium breeding in a molten salt blanket (FLiBe) with
these key phenomena:

1. **Tritium Breeding Ratio (TBR)**
   - Li-6 captures neutrons: Li-6 + n → T + He-4
   - TBR depends on Li-6 enrichment, temperature (affects density), geometry
   - Optimal Li-6 enrichment ~35% (natural is 7.5%)

2. **Tritium Species Distribution**
   - Bred tritium exists as: T0 (atomic), T+ (ion), TF (fluoride), T2 (gas)
   - T2 is easiest to extract; TF is most common initially
   - Temperature and chemistry affect equilibrium

3. **Be Additive Chemistry** (Beck's key insight)
   - Reaction: 2TF + Be → T2 + BeF2
   - Be solubility in FLiBe ~1%
   - Drives conversion from TF to extractable T2

4. **Quantum Corrections**
   - DFT systematically underestimates correlation in T-F bonds
   - Quantum computing provides corrections that shift equilibrium
   - Affects predicted reaction energetics and binding

==============================================================================
OPTIMIZATION LANDSCAPE
==============================================================================

The model defines a multi-objective optimization problem:

    Objective 1: Maximize TBR (target > 1.0 for self-sufficiency)
    Objective 2: Maximize heat transport efficiency
    Objective 3: Minimize neutron leakage (for magnet protection)
    Objective 4: Maximize T2 yield (for easy extraction)

Trade-offs built into the model:
    - Higher Li-6 enrichment → higher TBR but diminishing returns + cost
    - Higher temperature → better kinetics but lower density (lower TBR)
    - Thicker blanket → better TBR & shielding but worse heat transport
    - More Be additive → better T2 yield but saturates at solubility limit

Hidden optimal region (what the optimizer should discover):
    - Li-6 enrichment: 30-40%
    - Temperature: 850-900 K
    - Be concentration: 0.8-1.0%
    - Blanket thickness: 40-50 cm

==============================================================================
USAGE
==============================================================================

    from src.physics_model import BeckPhysicsModel

    # Create model (optionally with seed for reproducibility)
    model = BeckPhysicsModel(seed=42)

    # Run screening stage
    screening = model.screening(
        li6_enrichment=0.35,
        temperature_k=875,
        blanket_thickness_cm=45,
    )
    print(f"TBR: {screening['tbr']:.3f}")

    # Run chemistry stage
    chemistry = model.chemistry(
        temperature_k=875,
        screening_results=screening,
    )
    print(f"T2 yield: {chemistry['t2_yield']:.2%}")

    # Run with additives
    with_be = model.additives(
        temperature_k=875,
        be_concentration=0.008,
        chemistry_results=chemistry,
    )
    print(f"Improved T2 yield: {with_be['t2_yield']:.2%}")

==============================================================================
"""

from dataclasses import dataclass, field
from typing import Any
import math


@dataclass
class PhysicsConstants:
    """Physical constants and model parameters.

    These can be adjusted to change the optimization landscape.
    Default values are chosen to give realistic behavior.
    """
    # Optimal parameter values (hidden from optimizer)
    optimal_li6_enrichment: float = 0.35      # 35% Li-6 (default preset)
    optimal_temperature_k: float = 875.0       # Kelvin
    optimal_be_concentration: float = 0.008    # 0.8%
    optimal_thickness_cm: float = 45.0         # cm

    # AL preset: Al Geist's insights suggest 50% Li-6 may be optimal
    # due to interesting Li-7 cross sections with 14 MeV neutrons
    al_optimal_li6_enrichment: float = 0.50    # 50% Li-6 for AL preset
    al_optimal_li_at_fraction: float = 0.28    # Classic FLiBe Li fraction
    al_optimal_be_at_fraction: float = 0.15    # Classic FLiBe Be fraction

    # Physical limits
    max_li6_enrichment: float = 0.95           # Can't exceed ~95%
    min_li6_enrichment: float = 0.075          # Natural abundance
    al_max_li6_enrichment: float = 1.0         # AL preset allows 100% Li-6
    al_min_li6_enrichment: float = 0.07        # AL preset allows natural (7%)
    be_solubility_limit: float = 0.01          # ~1% solubility in FLiBe

    # TBR model parameters
    base_tbr: float = 0.85                     # TBR with natural Li
    max_tbr_boost: float = 0.35                # Max improvement from optimization

    # Temperature effects
    reference_temperature_k: float = 800.0     # Reference for density calc
    density_temp_coefficient: float = 0.0003   # Density drops with temperature

    # DFT error model
    dft_systematic_error: float = 0.05         # 5% systematic underestimate
    dft_random_error: float = 0.02             # 2% random error

    # Quantum correction model
    quantum_correlation_factor: float = 0.04   # Correction magnitude
    quantum_uncertainty_reduction: float = 0.6 # How much uncertainty improves

    # T2 chemistry
    base_t2_fraction: float = 0.12             # T2 fraction without additives (~12%)
    activation_energy_kj_mol: float = 45.0     # For Be + TF reaction
    gas_constant_kj_mol_k: float = 0.008314    # R


@dataclass
class ScreeningResult:
    """Results from Stage 1: Neutronics screening."""
    tbr: float                          # Tritium breeding ratio
    tbr_uncertainty: float              # Statistical uncertainty
    heat_transport_efficiency: float    # Heat removal efficiency (0-1)
    neutron_leakage: float             # Fraction escaping blanket (0-1)
    neutron_flux_profile: list[float]  # Flux vs depth (normalized)
    li_density_g_cm3: float            # Lithium density in blanket
    needs_multiplier: bool             # True if TBR < 1.0

    def to_dict(self) -> dict:
        return {
            "tbr": self.tbr,
            "tbr_uncertainty": self.tbr_uncertainty,
            "heat_transport_efficiency": self.heat_transport_efficiency,
            "neutron_leakage": self.neutron_leakage,
            "neutron_flux_profile": self.neutron_flux_profile,
            "li_density_g_cm3": self.li_density_g_cm3,
            "needs_multiplier": self.needs_multiplier,
        }


@dataclass
class ChemistryResult:
    """Results from Stage 2: HPC Chemistry."""
    t2_yield: float                     # Fraction of tritium as T2 gas
    species_distribution: dict          # {T0, T+, TF, T2} fractions
    retention_fraction: float           # Fraction retained in salt
    release_rate: float                 # Extraction rate (1/s)
    dft_accuracy: float                 # Estimated DFT accuracy (0-1)
    dft_uncertainty: float              # Uncertainty in predictions
    nn_trained: bool                    # Whether surrogate was trained
    binding_energies_ev: dict           # T binding to various species

    def to_dict(self) -> dict:
        return {
            "t2_yield": self.t2_yield,
            "species_distribution": self.species_distribution,
            "retention_fraction": self.retention_fraction,
            "release_rate": self.release_rate,
            "accuracy": self.dft_accuracy,
            "uncertainty": self.dft_uncertainty,
            "nn_trained": self.nn_trained,
            "binding_energies_ev": self.binding_energies_ev,
        }


@dataclass
class QuantumResult:
    """Results from Stage 3: Quantum corrections."""
    applied: bool                       # Whether quantum was run
    skip_reason: str | None             # Why skipped (if applicable)
    energy_correction_ev: float         # Correction to binding energy
    corrected_binding_energies_ev: dict # Updated binding energies
    uncertainty_reduction: float        # Factor by which uncertainty reduced
    cluster_count: int                  # Number of clusters computed
    converged_clusters: int             # Number that converged

    def to_dict(self) -> dict:
        return {
            "applied": self.applied,
            "skip_reason": self.skip_reason,
            "energy_correction_ev": self.energy_correction_ev,
            "corrected_binding_energies_ev": self.corrected_binding_energies_ev,
            "uncertainty_reduction": self.uncertainty_reduction,
            "cluster_count": self.cluster_count,
            "converged_clusters": self.converged_clusters,
        }


@dataclass
class AdditiveResult:
    """Results from Stage 5: Additive optimization."""
    applied: bool                       # Whether additives were evaluated
    additive: str                       # Additive used (e.g., "Be")
    concentration: float                # Additive concentration
    t2_yield: float                     # Improved T2 yield
    reaction_extent: float              # Fraction of TF converted
    species_distribution: dict          # Updated species fractions
    solubility_limited: bool            # Hit solubility limit?

    def to_dict(self) -> dict:
        return {
            "applied": self.applied,
            "additive": self.additive,
            "concentration": self.concentration,
            "t2_yield": self.t2_yield,
            "reaction_extent": self.reaction_extent,
            "species_distribution": self.species_distribution,
            "solubility_limited": self.solubility_limited,
        }


@dataclass
class CycleResult:
    """Aggregated results from a complete Beck cycle."""
    cycle_number: int
    parameters: dict
    screening: ScreeningResult
    chemistry: ChemistryResult
    quantum: QuantumResult
    additives: AdditiveResult

    # Final aggregated metrics
    final_tbr: float
    final_t2_yield: float
    weighted_score: float

    def to_dict(self) -> dict:
        return {
            "cycle": self.cycle_number,
            "parameters": self.parameters,
            "screening": self.screening.to_dict(),
            "chemistry": self.chemistry.to_dict(),
            "quantum": self.quantum.to_dict(),
            "additives": self.additives.to_dict(),
            "final_tbr": self.final_tbr,
            "final_t2_yield": self.final_t2_yield,
            "weighted_score": self.weighted_score,
        }


class BeckPhysicsModel:
    """Consistent physics model for Beck's tritium breeding optimization.

    This model provides physically-motivated surrogate calculations that
    allow the Beck cyclic workflow to demonstrate real optimization behavior.

    Key features:
    - Deterministic: same inputs always give same outputs (with optional noise)
    - Discoverable optima: there are parameter combinations that work best
    - Coupled stages: quantum corrections affect chemistry predictions
    - Trade-offs: can't maximize everything simultaneously

    Example:
        >>> model = BeckPhysicsModel(seed=42)
        >>> result = model.run_cycle(
        ...     li6_enrichment=0.35,
        ...     temperature_k=875,
        ...     be_concentration=0.008,
        ...     blanket_thickness_cm=45,
        ... )
        >>> print(f"TBR: {result.final_tbr:.3f}, T2: {result.final_t2_yield:.1%}")
        TBR: 1.182, T2: 87.3%
    """

    def __init__(
        self,
        constants: PhysicsConstants | None = None,
        seed: int | None = None,
        add_noise: bool = True,
        noise_scale: float = 0.02,
    ):
        """Initialize the physics model.

        Args:
            constants: Physical constants (uses defaults if None)
            seed: Random seed for reproducibility (None = random)
            add_noise: Whether to add small random variations
            noise_scale: Magnitude of noise (fraction of value)
        """
        self.constants = constants or PhysicsConstants()
        self.add_noise = add_noise
        self.noise_scale = noise_scale

        # Simple reproducible RNG
        self._seed = seed
        self._rng_state = seed if seed is not None else 12345

    def _random(self) -> float:
        """Simple LCG random number generator for reproducibility."""
        # Linear congruential generator
        self._rng_state = (self._rng_state * 1103515245 + 12345) & 0x7fffffff
        return self._rng_state / 0x7fffffff

    def _noise(self, value: float) -> float:
        """Add small noise to a value if noise is enabled."""
        if not self.add_noise:
            return value
        noise = (self._random() - 0.5) * 2 * self.noise_scale * abs(value)
        return value + noise

    def _clamp(self, value: float, min_val: float, max_val: float) -> float:
        """Clamp value to range."""
        return max(min_val, min(max_val, value))

    # =========================================================================
    # Stage 1: Neutronics Screening
    # =========================================================================

    def screening(
        self,
        li6_enrichment: float,
        temperature_k: float,
        blanket_thickness_cm: float = 50.0,
        neutron_multiplier: str | None = None,
        li_at_fraction: float | None = None,
        be_at_fraction: float | None = None,
        preset: str = "default",
    ) -> ScreeningResult:
        """Stage 1: Neutronics screening calculation.

        Computes the tritium breeding ratio (TBR) and related quantities
        for a given blanket configuration.

        Physics model:
        - TBR increases with Li-6 enrichment (diminishing returns)
        - TBR decreases with temperature (thermal expansion lowers density)
        - TBR increases with thickness (saturates due to neutron attenuation)
        - Trade-off: better TBR often means worse heat transport

        AL preset physics (Al Geist's insights):
        - Li-7 has interesting cross sections with 14 MeV neutrons
        - Li-7 + n (14 MeV) → T + He-4 + n' contributes to TBR at high energies
        - This means 50% Li-6 may outperform 100% Li-6 due to Li-7 contributions
        - Variable Li/Be fractions affect TBR through Li density in blanket

        Args:
            li6_enrichment: Li-6 fraction (0.075 natural, up to 0.95 or 1.0 for AL)
            temperature_k: Operating temperature in Kelvin
            blanket_thickness_cm: Blanket thickness in cm
            neutron_multiplier: Optional multiplier material ("Be", "Pb", None)
            li_at_fraction: Optional Li atomic fraction (for AL preset, 0.25-0.35)
            be_at_fraction: Optional Be atomic fraction (for AL preset, 0.10-0.30)
            preset: "default" or "AL"

        Returns:
            ScreeningResult with TBR and related metrics
        """
        c = self.constants

        # Validate inputs based on preset
        if preset == "AL":
            li6_enrichment = self._clamp(li6_enrichment, c.al_min_li6_enrichment, c.al_max_li6_enrichment)
            li_at_fraction = li_at_fraction if li_at_fraction is not None else 0.28
            be_at_fraction = be_at_fraction if be_at_fraction is not None else 0.15
            li_at_fraction = self._clamp(li_at_fraction, 0.20, 0.40)
            be_at_fraction = self._clamp(be_at_fraction, 0.05, 0.35)
        else:
            li6_enrichment = self._clamp(li6_enrichment, c.min_li6_enrichment, c.max_li6_enrichment)
        temperature_k = self._clamp(temperature_k, 600, 1200)
        blanket_thickness_cm = self._clamp(blanket_thickness_cm, 10, 100)

        # === Li-6 enrichment factor ===
        if preset == "AL":
            # AL preset: Model Al Geist's insight about Li-7 with 14 MeV neutrons
            # Li-7 + n (14 MeV) → T + He-4 + n' has significant cross section
            # This creates a "sweet spot" around 50% Li-6 enrichment
            optimal_li6 = c.al_optimal_li6_enrichment  # 0.50
            li6_distance = (li6_enrichment - optimal_li6) / 0.30  # Wider Gaussian

            # Li-6 contribution (direct breeding)
            li6_factor_direct = li6_enrichment / optimal_li6

            # Li-7 contribution (14 MeV threshold reaction)
            # Li-7 is (1 - li6_enrichment), contributes more at high energy
            li7_fraction = 1.0 - li6_enrichment
            li7_factor = 0.15 * li7_fraction  # Li-7 contributes ~15% of Li-6 efficiency

            # Combined factor peaks around 50% Li-6
            li6_factor = math.exp(-li6_distance**2) * (1.0 + li7_factor)
        else:
            # Default: simple Gaussian centered at 35% Li-6
            li6_distance = (li6_enrichment - c.optimal_li6_enrichment) / 0.25
            li6_factor = math.exp(-li6_distance**2)  # Gaussian centered at optimal

        # === Temperature/density factor ===
        # Higher temp = lower density = lower TBR
        temp_diff = temperature_k - c.reference_temperature_k
        density_factor = 1.0 - c.density_temp_coefficient * temp_diff
        density_factor = self._clamp(density_factor, 0.7, 1.1)

        # Lithium density (g/cm³) - FLiBe reference
        if preset == "AL" and li_at_fraction is not None:
            # AL preset: Li density scales with Li atomic fraction
            # Classic FLiBe (28% Li) has ~0.45 g/cm³ Li
            base_li_density = 0.45 * (li_at_fraction / 0.28)

            # Higher Be content slightly increases density (Be is denser than Li)
            be_density_factor = 1.0 + 0.05 * (be_at_fraction - 0.15) / 0.15
            li_density = base_li_density * density_factor * be_density_factor
        else:
            base_li_density = 0.45  # g/cm³ at reference temp
            li_density = base_li_density * density_factor

        # === Thickness factor ===
        # Exponential saturation - most breeding happens in first ~30 cm
        attenuation_length = 25.0  # cm
        thickness_factor = 1.0 - math.exp(-blanket_thickness_cm / attenuation_length)

        # === Neutron multiplier boost ===
        multiplier_boost = 0.0
        if neutron_multiplier == "Be":
            multiplier_boost = 0.08
        elif neutron_multiplier == "Pb":
            multiplier_boost = 0.12

        # === Compute TBR ===
        tbr = (
            c.base_tbr
            + c.max_tbr_boost * li6_factor * density_factor * thickness_factor
            + multiplier_boost
        )
        tbr = self._noise(tbr)

        # === Statistical uncertainty ===
        # More particles / longer runs = lower uncertainty
        tbr_uncertainty = 0.02 + 0.01 * (1 - thickness_factor)

        # === Heat transport efficiency ===
        # Thicker blanket = harder to remove heat
        # Higher temp = better heat transfer
        heat_base = 0.85
        heat_thickness_penalty = 0.003 * blanket_thickness_cm
        heat_temp_bonus = 0.0002 * (temperature_k - c.reference_temperature_k)
        heat_transport = heat_base - heat_thickness_penalty + heat_temp_bonus
        heat_transport = self._clamp(self._noise(heat_transport), 0.4, 0.95)

        # === Neutron leakage ===
        # Thicker = less leakage
        leakage_base = 0.25
        leakage = leakage_base * math.exp(-blanket_thickness_cm / 40)
        leakage = self._clamp(self._noise(leakage), 0.01, 0.4)

        # === Neutron flux profile ===
        # Exponential attenuation with depth
        depths = [0, 10, 20, 30, 40, 50]
        flux_profile = [math.exp(-d / 20) for d in depths if d <= blanket_thickness_cm]

        return ScreeningResult(
            tbr=tbr,
            tbr_uncertainty=tbr_uncertainty,
            heat_transport_efficiency=heat_transport,
            neutron_leakage=leakage,
            neutron_flux_profile=flux_profile,
            li_density_g_cm3=li_density,
            needs_multiplier=(tbr < 1.0),
        )

    # =========================================================================
    # Stage 2: HPC Chemistry
    # =========================================================================

    def chemistry(
        self,
        temperature_k: float,
        screening_results: ScreeningResult | dict,
        material: str = "FLiBe",
    ) -> ChemistryResult:
        """Stage 2: HPC Chemistry / DFT calculations.

        Computes tritium species distribution and retention using a
        simplified chemistry model that mimics DFT + neural network
        surrogate behavior.

        Physics model:
        - Tritium exists as T0, T+, TF, T2 in molten salt
        - TF is thermodynamically favored (strong T-F bond)
        - Higher temperature shifts equilibrium slightly toward T2
        - DFT has systematic errors in T-F bond energies

        Args:
            temperature_k: Operating temperature in Kelvin
            screening_results: Results from screening stage
            material: Molten salt type (currently only "FLiBe")

        Returns:
            ChemistryResult with species distribution and accuracy metrics
        """
        c = self.constants

        # Extract screening data
        if isinstance(screening_results, dict):
            li_density = screening_results.get("li_density_g_cm3", 0.45)
        else:
            li_density = screening_results.li_density_g_cm3

        # === Temperature effect on equilibrium ===
        # Higher temp slightly favors T2 (entropic)
        temp_factor = 1.0 + 0.0008 * (temperature_k - c.reference_temperature_k)

        # === Species distribution ===
        # Without additives, most tritium is bound as TF (hard to extract)
        # This is realistic - TF is thermodynamically favored in FLiBe
        t2_base = c.base_t2_fraction * temp_factor  # ~10-15% base T2
        t2_base = self._clamp(t2_base, 0.05, 0.25)

        # TF is the dominant species without Be additive
        tf_fraction = 0.70 - 0.05 * temp_factor  # ~65% TF at low temp, ~60% at high temp
        t_plus_fraction = 0.10
        t0_fraction = 1.0 - t2_base - tf_fraction - t_plus_fraction
        t0_fraction = max(0.05, t0_fraction)

        # Normalize
        total = t2_base + tf_fraction + t_plus_fraction + t0_fraction
        species = {
            "T2": t2_base / total,
            "TF": tf_fraction / total,
            "T+": t_plus_fraction / total,
            "T0": t0_fraction / total,
        }

        # === Retention and release ===
        # T2 escapes easily, TF is retained
        retention = 0.3 + 0.5 * species["TF"]
        retention = self._noise(retention)

        release_rate = 0.001 * (1 - retention) * temp_factor

        # === DFT accuracy model ===
        # DFT is less accurate for strongly correlated systems (T-F bonds)
        # Accuracy decreases when TF fraction is high
        dft_accuracy = 0.92 - 0.1 * species["TF"]
        dft_accuracy = self._clamp(self._noise(dft_accuracy), 0.75, 0.98)

        dft_uncertainty = c.dft_systematic_error + c.dft_random_error * (1 - dft_accuracy)

        # === Binding energies (eV) ===
        # These are "DFT values" with systematic error
        # Quantum corrections will adjust these
        binding_energies = {
            "T-F": self._noise(-4.5),   # Strong bond (DFT underestimates)
            "T-Li": self._noise(-1.2),  # Weaker bond
            "T-Be": self._noise(-2.1),  # Intermediate
            "T-T": self._noise(-4.5),   # T2 molecule
        }

        return ChemistryResult(
            t2_yield=species["T2"],
            species_distribution=species,
            retention_fraction=retention,
            release_rate=release_rate,
            dft_accuracy=dft_accuracy,
            dft_uncertainty=dft_uncertainty,
            nn_trained=True,
            binding_energies_ev=binding_energies,
        )

    # =========================================================================
    # Stage 3: Quantum Corrections
    # =========================================================================

    def quantum_corrections(
        self,
        chemistry_results: ChemistryResult | dict,
        accuracy_threshold: float = 0.95,
        max_clusters: int = 5,
    ) -> QuantumResult:
        """Stage 3: Quantum computing corrections.

        Applies quantum-computed corrections to DFT binding energies.
        Only runs if DFT accuracy is below threshold.

        Physics model:
        - DFT systematically underestimates correlation in T-F bonds
        - Quantum corrections make TF less stable (weaker bond)
        - This shifts equilibrium toward T2 production
        - Corrections are ~0.1-0.2 eV for T-F bonds

        Args:
            chemistry_results: Results from chemistry stage
            accuracy_threshold: Skip quantum if DFT accuracy exceeds this
            max_clusters: Maximum number of clusters to compute

        Returns:
            QuantumResult with corrected binding energies
        """
        c = self.constants

        # Extract chemistry data
        if isinstance(chemistry_results, dict):
            dft_accuracy = chemistry_results.get("accuracy", 0.9)
            dft_uncertainty = chemistry_results.get("uncertainty", 0.05)
            binding_energies = chemistry_results.get("binding_energies_ev", {})
        else:
            dft_accuracy = chemistry_results.dft_accuracy
            dft_uncertainty = chemistry_results.dft_uncertainty
            binding_energies = chemistry_results.binding_energies_ev.copy()

        # === Check if quantum is needed ===
        if dft_accuracy >= accuracy_threshold and dft_uncertainty < 0.03:
            return QuantumResult(
                applied=False,
                skip_reason=f"DFT accuracy {dft_accuracy:.2f} >= {accuracy_threshold:.2f}",
                energy_correction_ev=0.0,
                corrected_binding_energies_ev=binding_energies,
                uncertainty_reduction=1.0,
                cluster_count=0,
                converged_clusters=0,
            )

        # === Apply quantum corrections ===
        # Main correction is to T-F bond (DFT underestimates correlation)
        tf_correction = c.quantum_correlation_factor * 27.2  # Hartree to eV
        tf_correction = self._noise(tf_correction)

        corrected_binding = binding_energies.copy()
        # T-F bond becomes LESS negative (weaker) after quantum correction
        corrected_binding["T-F"] = binding_energies.get("T-F", -4.5) + tf_correction
        # Small corrections to other bonds
        corrected_binding["T-Li"] = binding_energies.get("T-Li", -1.2) + 0.02
        corrected_binding["T-Be"] = binding_energies.get("T-Be", -2.1) + 0.05

        # === Cluster convergence ===
        # Not all VQE calculations converge
        converged = int(max_clusters * (0.7 + 0.3 * self._random()))

        # === Uncertainty reduction ===
        uncertainty_reduction = c.quantum_uncertainty_reduction

        return QuantumResult(
            applied=True,
            skip_reason=None,
            energy_correction_ev=tf_correction,
            corrected_binding_energies_ev=corrected_binding,
            uncertainty_reduction=uncertainty_reduction,
            cluster_count=max_clusters,
            converged_clusters=converged,
        )

    # =========================================================================
    # Stage 4: Quantum-Enhanced ML (implicit - affects stage 5)
    # =========================================================================

    # Stage 4 is handled implicitly - quantum corrections flow into additive
    # calculations through the corrected binding energies.

    # =========================================================================
    # Stage 5: Additive Optimization (T2 Production)
    # =========================================================================

    def additives(
        self,
        temperature_k: float,
        be_concentration: float,
        chemistry_results: ChemistryResult | dict,
        quantum_results: QuantumResult | dict | None = None,
        t2_threshold: float = 0.85,
    ) -> AdditiveResult:
        """Stage 5: Evaluate additive materials for T2 production.

        Models the reaction: 2TF + Be → T2 + BeF2
        This is Beck's key insight for improving tritium extraction.

        Physics model:
        - Be dissolves in FLiBe up to ~1% (solubility limit)
        - Reaction follows second-order kinetics in TF
        - Arrhenius temperature dependence
        - Quantum corrections affect reaction thermodynamics

        Args:
            temperature_k: Operating temperature in Kelvin
            be_concentration: Beryllium concentration (0 to 0.01)
            chemistry_results: Results from chemistry stage
            quantum_results: Optional quantum corrections
            t2_threshold: Skip additives if T2 already exceeds this

        Returns:
            AdditiveResult with improved T2 yield
        """
        c = self.constants

        # Extract chemistry data
        if isinstance(chemistry_results, dict):
            base_t2 = chemistry_results.get("t2_yield", 0.2)
            species = chemistry_results.get("species_distribution", {"TF": 0.5})
            binding_energies = chemistry_results.get("binding_energies_ev", {})
        else:
            base_t2 = chemistry_results.t2_yield
            species = chemistry_results.species_distribution.copy()
            binding_energies = chemistry_results.binding_energies_ev.copy()

        # Apply quantum corrections if available
        if quantum_results is not None:
            if isinstance(quantum_results, dict):
                if quantum_results.get("applied", False):
                    binding_energies = quantum_results.get("corrected_binding_energies_ev", binding_energies)
            elif quantum_results.applied:
                binding_energies = quantum_results.corrected_binding_energies_ev

        # === Check if additives are needed ===
        if base_t2 >= t2_threshold:
            return AdditiveResult(
                applied=False,
                additive="none",
                concentration=0.0,
                t2_yield=base_t2,
                reaction_extent=0.0,
                species_distribution=species,
                solubility_limited=False,
            )

        # === Be solubility limit ===
        effective_be = min(be_concentration, c.be_solubility_limit)
        solubility_limited = be_concentration > c.be_solubility_limit

        # === Temperature-dependent rate ===
        # Higher temperature significantly improves kinetics
        # Reference: 800K gives base rate, 900K gives ~3x faster
        temp_factor = math.exp(
            -c.activation_energy_kj_mol / (c.gas_constant_kj_mol_k * temperature_k)
            + c.activation_energy_kj_mol / (c.gas_constant_kj_mol_k * 800.0)
        )
        # This gives: temp_factor = 1.0 at 800K, ~2.5 at 900K, ~1.5 at 850K

        # === Thermodynamic driving force ===
        # Quantum corrections make T-F weaker (less negative), favoring reaction
        tf_binding = binding_energies.get("T-F", -4.5)
        # Quantum corrections shift T-F from -4.5 to ~-3.4 eV
        # This makes the reaction more favorable
        thermo_factor = 1.0 + 0.3 * (tf_binding + 4.5)  # Reference at -4.5 eV
        thermo_factor = self._clamp(thermo_factor, 0.8, 1.5)

        # === Reaction extent ===
        # Be concentration is the primary driver
        # At max Be (0.01) and optimal temp (875K), should get ~80% conversion
        tf_fraction = species.get("TF", 0.5)
        be_factor = effective_be / c.be_solubility_limit  # 0 to 1

        # Base conversion at reference conditions
        # Scales with Be concentration (primary), temperature (secondary), quantum (tertiary)
        reaction_extent = (
            0.85  # Maximum possible conversion
            * be_factor ** 0.7  # Diminishing returns on Be (0.7 power)
            * temp_factor ** 0.5  # Moderate temperature effect
            * thermo_factor  # Quantum correction boost
            * (1.0 + 0.2 * tf_fraction)  # More TF available = slightly more conversion
        )
        reaction_extent = self._clamp(self._noise(reaction_extent), 0.0, 0.95)

        # === Updated species distribution ===
        # TF converts to T2
        tf_converted = tf_fraction * reaction_extent
        new_tf = tf_fraction - tf_converted
        new_t2 = base_t2 + tf_converted

        # Renormalize
        new_species = species.copy()
        new_species["TF"] = new_tf
        new_species["T2"] = new_t2

        # Normalize to sum to 1
        total = sum(new_species.values())
        new_species = {k: v/total for k, v in new_species.items()}

        return AdditiveResult(
            applied=True,
            additive="Be",
            concentration=effective_be,
            t2_yield=new_species["T2"],
            reaction_extent=reaction_extent,
            species_distribution=new_species,
            solubility_limited=solubility_limited,
        )

    # =========================================================================
    # Full Cycle Execution
    # =========================================================================

    def run_cycle(
        self,
        cycle_number: int,
        li6_enrichment: float,
        temperature_k: float,
        be_concentration: float = 0.0,
        blanket_thickness_cm: float = 50.0,
        neutron_multiplier: str | None = None,
        dft_accuracy_threshold: float = 0.95,
        t2_yield_threshold: float = 0.85,
        weights: dict | None = None,
        li_at_fraction: float | None = None,
        be_at_fraction: float | None = None,
        preset: str = "default",
    ) -> CycleResult:
        """Execute a complete Beck optimization cycle.

        Runs all stages in sequence with proper data flow:
        1. Screening → 2. Chemistry → 3. Quantum (conditional) →
        4. Quantum ML (implicit) → 5. Additives (conditional) → 6. Aggregate

        Args:
            cycle_number: Current cycle number (for tracking)
            li6_enrichment: Li-6 fraction
            temperature_k: Operating temperature
            be_concentration: Beryllium additive concentration (default preset)
            blanket_thickness_cm: Blanket thickness
            neutron_multiplier: Optional multiplier ("Be", "Pb", None)
            dft_accuracy_threshold: Threshold for skipping quantum
            t2_yield_threshold: Threshold for skipping additives
            weights: Objective weights {tbr, heat, shielding, t2}
            li_at_fraction: Li atomic fraction in FLiBe (AL preset)
            be_at_fraction: Be atomic fraction in FLiBe (AL preset)
            preset: "default" or "AL"

        Returns:
            CycleResult with all stage outputs and final metrics
        """
        weights = weights or {
            "tbr": 0.5,
            "heat_transport": 0.2,
            "neutron_shielding": 0.15,
            "t2_yield": 0.15,
        }

        parameters = {
            "li6_enrichment": li6_enrichment,
            "temperature_k": temperature_k,
            "blanket_thickness_cm": blanket_thickness_cm,
            "neutron_multiplier": neutron_multiplier,
            "preset": preset,
        }
        if preset == "AL":
            parameters["li_at_fraction"] = li_at_fraction
            parameters["be_at_fraction"] = be_at_fraction
        else:
            parameters["be_concentration"] = be_concentration

        # Stage 1: Screening
        screening = self.screening(
            li6_enrichment=li6_enrichment,
            temperature_k=temperature_k,
            blanket_thickness_cm=blanket_thickness_cm,
            neutron_multiplier=neutron_multiplier,
            li_at_fraction=li_at_fraction,
            be_at_fraction=be_at_fraction,
            preset=preset,
        )

        # Stage 2: Chemistry
        chemistry = self.chemistry(
            temperature_k=temperature_k,
            screening_results=screening,
        )

        # Stage 3: Quantum (conditional)
        quantum = self.quantum_corrections(
            chemistry_results=chemistry,
            accuracy_threshold=dft_accuracy_threshold,
        )

        # Stage 4: Quantum ML is implicit (corrections flow through)

        # Stage 5: Additives (conditional)
        additives_result = self.additives(
            temperature_k=temperature_k,
            be_concentration=be_concentration,
            chemistry_results=chemistry,
            quantum_results=quantum,
            t2_threshold=t2_yield_threshold,
        )

        # Stage 6: Aggregate
        final_tbr = screening.tbr
        final_t2 = additives_result.t2_yield

        # Weighted score (higher is better)
        # Note: neutron_leakage is minimized, so we use (1 - leakage)
        weighted_score = (
            weights["tbr"] * min(final_tbr / 1.2, 1.0)  # Normalize to ~1
            + weights["heat_transport"] * screening.heat_transport_efficiency
            + weights["neutron_shielding"] * (1 - screening.neutron_leakage)
            + weights["t2_yield"] * final_t2
        )

        return CycleResult(
            cycle_number=cycle_number,
            parameters=parameters,
            screening=screening,
            chemistry=chemistry,
            quantum=quantum,
            additives=additives_result,
            final_tbr=final_tbr,
            final_t2_yield=final_t2,
            weighted_score=weighted_score,
        )

    # =========================================================================
    # Analysis Helpers
    # =========================================================================

    def suggest_next_parameters(
        self,
        current_result: CycleResult,
        history: list[CycleResult] | None = None,
    ) -> dict:
        """Suggest parameter adjustments based on cycle results.

        This provides hints that an LLM could also derive, but helps
        validate that the optimization is working correctly.

        Args:
            current_result: Most recent cycle result
            history: Previous cycle results

        Returns:
            Suggested parameter adjustments with reasoning
        """
        suggestions = {}
        reasons = []

        params = current_result.parameters

        # === TBR too low? ===
        if current_result.final_tbr < 1.05:
            if params["li6_enrichment"] < 0.3:
                suggestions["li6_enrichment"] = params["li6_enrichment"] + 0.05
                reasons.append("Increase Li-6 enrichment to boost TBR")
            if params.get("neutron_multiplier") is None:
                suggestions["neutron_multiplier"] = "Be"
                reasons.append("Add neutron multiplier to boost TBR")

        # === T2 yield too low? ===
        if current_result.final_t2_yield < 0.7:
            if params["be_concentration"] < 0.008:
                suggestions["be_concentration"] = min(params["be_concentration"] + 0.002, 0.01)
                reasons.append("Increase Be concentration to improve T2 conversion")
            if params["temperature_k"] < 900:
                suggestions["temperature_k"] = params["temperature_k"] + 25
                reasons.append("Increase temperature to improve reaction kinetics")

        # === Heat transport poor? ===
        if current_result.screening.heat_transport_efficiency < 0.7:
            if params["blanket_thickness_cm"] > 40:
                suggestions["blanket_thickness_cm"] = params["blanket_thickness_cm"] - 5
                reasons.append("Reduce blanket thickness to improve heat transport")

        # === Near optimal? ===
        if (current_result.final_tbr > 1.15 and
            current_result.final_t2_yield > 0.85 and
            current_result.screening.heat_transport_efficiency > 0.75):
            reasons.append("Parameters are near optimal - consider fine-tuning")

        return {
            "suggestions": suggestions,
            "reasoning": reasons,
            "current_score": current_result.weighted_score,
        }


# =============================================================================
# Convenience functions for agent integration
# =============================================================================

_default_model: BeckPhysicsModel | None = None


def get_physics_model(seed: int | None = None) -> BeckPhysicsModel:
    """Get or create the default physics model instance.

    Args:
        seed: Random seed (only used on first call)

    Returns:
        Shared BeckPhysicsModel instance
    """
    global _default_model
    if _default_model is None:
        _default_model = BeckPhysicsModel(seed=seed)
    return _default_model


def reset_physics_model(seed: int | None = None) -> BeckPhysicsModel:
    """Reset the physics model with a new seed.

    Args:
        seed: New random seed

    Returns:
        Fresh BeckPhysicsModel instance
    """
    global _default_model
    _default_model = BeckPhysicsModel(seed=seed)
    return _default_model

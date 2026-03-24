# Beck Physics Model

> Part of the [Splash Orchestrator](../README.md) project. See also: [Beck's Cyclic Tritium Optimization](../README.md#beck).

This document describes the `BeckPhysicsModel` - a consistent dummy physics model that enables the Beck cyclic workflow to demonstrate real optimization behavior.

## Purpose

The previous implementation used random values for each stage output, which meant:
- The optimization had nothing to "learn"
- Parameters had no effect on outputs
- Cycles couldn't converge toward an optimum
- The LLM couldn't reason about cause-and-effect

The `BeckPhysicsModel` provides **physically-motivated surrogate calculations** with:
- Deterministic outputs (same inputs → same outputs)
- Discoverable optima (parameter sweet spots)
- Realistic trade-offs between objectives
- Stage coupling (later stages depend on earlier results)

## Physics Overview

### Tritium Breeding in FLiBe Molten Salt

The model simulates tritium breeding with these key phenomena:

1. **Tritium Breeding Ratio (TBR)**
   - Reaction: Li-6 + n → T + He-4
   - Depends on Li-6 enrichment, temperature, blanket geometry
   - Must exceed 1.0 for fuel self-sufficiency

2. **Tritium Species Distribution**
   - T2 (gas) - easiest to extract, most desirable
   - TF (fluoride) - most common initially, strongly bound
   - T+ (ion) and T0 (atomic) - intermediate forms

3. **Be Additive Chemistry** (Beck's key insight)
   ```
   2 TF + Be → T2 + BeF2
   ```
   - Converts hard-to-extract TF into extractable T2
   - Be solubility limit in FLiBe: ~1%

4. **Quantum Corrections**
   - DFT systematically underestimates T-F bond correlation
   - Quantum computing provides energy corrections
   - Makes TF less stable → shifts equilibrium toward T2

## Optimization Landscape

### Objectives (Multi-Objective)

| Objective | Weight | Direction | Constraint |
|-----------|--------|-----------|------------|
| TBR | 0.5 | Maximize | Hard: > 1.0 |
| Heat Transport | 0.3 | Maximize | - |
| Neutron Shielding | 0.2 | Maximize | - |
| T2 Yield | (implicit) | Maximize | - |

### Trade-offs

The model encodes realistic trade-offs:

| Change | Effect | Side Effect |
|--------|--------|-------------|
| ↑ Li-6 enrichment | ↑ TBR | Diminishing returns above 40% |
| ↑ Temperature | ↑ T2 kinetics | ↓ Density → ↓ TBR |
| ↑ Blanket thickness | ↑ TBR, ↑ shielding | ↓ Heat transport |
| ↑ Be concentration | ↑ T2 yield | Saturates at 1% solubility |

### Hidden Optimum

The model has a "ground truth" optimal region that the optimizer should discover:

| Parameter | Optimal Range |
|-----------|---------------|
| Li-6 enrichment | 30-40% |
| Temperature | 850-900 K |
| Be concentration | 0.8-1.0% |
| Blanket thickness | 40-50 cm |

## Stage Implementation

### Stage 1: Screening (Neutronics)

```python
result = physics.screening(
    li6_enrichment=0.35,    # Li-6 fraction
    temperature_k=875,       # Operating temperature
    blanket_thickness_cm=45, # Blanket thickness
    neutron_multiplier="Be"  # Optional: "Be", "Pb", or None
)
```

**Outputs:**
- `tbr`: Tritium breeding ratio (target > 1.0)
- `heat_transport_efficiency`: Heat removal efficiency (0-1)
- `neutron_leakage`: Fraction escaping (minimize)
- `li_density_g_cm3`: Lithium density
- `needs_multiplier`: Whether TBR < 1.0

**Physics:**
- Li-6 factor peaks at ~35% enrichment (Gaussian)
- Temperature reduces density (thermal expansion)
- Thickness saturates (neutron attenuation length ~25 cm)

### Stage 2: Chemistry (DFT + NN)

```python
result = physics.chemistry(
    temperature_k=875,
    screening_results=screening_result,
    material="FLiBe"
)
```

**Outputs:**
- `t2_yield`: Fraction of tritium as T2 (before additives)
- `species_distribution`: {T2, TF, T+, T0} fractions
- `dft_accuracy`: Estimated DFT accuracy (0-1)
- `dft_uncertainty`: Uncertainty in predictions
- `binding_energies_ev`: T-F, T-Li, T-Be, T-T binding

**Physics:**
- Higher temperature slightly favors T2 (entropic)
- DFT accuracy depends on TF fraction (correlation errors)
- Binding energies have systematic DFT error

### Stage 3: Quantum Corrections (Conditional)

```python
result = physics.quantum_corrections(
    chemistry_results=chemistry_result,
    accuracy_threshold=0.95,
    max_clusters=5
)
```

**Skipped if:** DFT accuracy ≥ 0.95 AND uncertainty < 0.03

**Outputs:**
- `applied`: Whether quantum ran
- `energy_correction_ev`: Correction to T-F binding
- `corrected_binding_energies_ev`: Updated binding energies
- `uncertainty_reduction`: Factor of improvement

**Physics:**
- Corrects T-F bond by ~1 eV (makes TF less stable)
- Reduces systematic DFT error
- Affects downstream additive calculations

### Stage 4: Quantum-Enhanced ML

Implicit stage - quantum corrections flow into additive calculations.

### Stage 5: Additive Optimization

```python
result = physics.additives(
    temperature_k=875,
    be_concentration=0.008,  # 0.8%
    chemistry_results=chemistry_result,
    quantum_results=quantum_result,  # Optional
    t2_threshold=0.85
)
```

**Skipped if:** T2 yield already ≥ threshold

**Outputs:**
- `t2_yield`: Improved T2 yield after Be reaction
- `reaction_extent`: Fraction of TF converted
- `solubility_limited`: Hit Be solubility limit?

**Physics:**
- Arrhenius kinetics for Be + TF reaction
- Quantum corrections improve thermodynamics
- Limited by Be solubility (~1%)

## Example: Optimization Trajectory

```
Cycle 1: li6=0.20, temp=800K, be=0.000
  → TBR=1.02, T2=22%, Score=0.71
  LLM: "Low TBR, increase Li-6; low T2, add Be"

Cycle 2: li6=0.30, temp=825K, be=0.004
  → TBR=1.11, T2=45%, Score=0.82
  LLM: "TBR improving, T2 still low, increase Be"

Cycle 3: li6=0.35, temp=850K, be=0.008
  → TBR=1.16, T2=78%, Score=0.91
  LLM: "Near optimal, fine-tune temperature"

Cycle 4: li6=0.35, temp=875K, be=0.008
  → TBR=1.18, T2=87%, Score=0.94
  LLM: "Converged - objectives met"
```

## LLM Integration

The LLM receives domain context that explains:
- Tritium chemistry (T2, TF, etc.)
- The Be + TF → T2 reaction
- Trade-offs and optimal ranges

See `src/prompts.py` `DOMAIN_CONTEXT` for the full prompt.

Example LLM reasoning:
```
"T2 yield is only 25%, with most tritium as TF.
The Be + TF → T2 reaction can convert TF to extractable T2.
Recommend: increase be_concentration to 0.008 (near solubility limit).
Also increase temperature to 875K for better kinetics."
```

## File Locations

- **Model**: `src/physics_model.py`
- **Usage in agents**:
  - `src/agents/neutronics.py` - Stage 1
  - `src/agents/chemistry.py` - Stage 2
  - `src/agents/quantum.py` - Stage 3
  - `src/agents/director.py` - Beck cycle orchestration
- **Prompts**: `src/prompts.py` - Domain context for LLM

## Customization

The physics constants can be adjusted to change the optimization landscape:

```python
from src.physics_model import PhysicsConstants, BeckPhysicsModel

custom_constants = PhysicsConstants(
    optimal_li6_enrichment=0.40,  # Change optimal Li-6
    optimal_temperature_k=900,    # Change optimal temp
    be_solubility_limit=0.015,    # Increase Be solubility
)

model = BeckPhysicsModel(constants=custom_constants)
```

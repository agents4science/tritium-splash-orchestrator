# Beck's Cyclic Tritium Optimization Workflow

> Part of the [Splash Orchestrator](../README.md) project. See also: [Beck's Cyclic Tritium Optimization](../README.md#beck) in the main README.

![Beck Workflow Diagram](beck-workflow-diagram.png)

## Table of Contents

- [Narrative Description](#narrative-description)
- [The Problem](#the-problem)
- [Workflow Overview](#workflow-overview)
- [Column 1: Phase Diagrams / Neutronics](#column-1-phase-diagrams--neutronics)
- [Column 2: Chemistry](#column-2-chemistry)
- [Column 3: Quantum](#column-3-quantum)
- [The Cycle](#the-cycle)
- [Decision Points (Rounded Nodes)](#decision-points-rounded-nodes)
- [Summary](#summary)
- [How LLMs Are Used](#how-llms-are-used)

---

## Narrative Description

This document provides a detailed explanation of each stage in Beck's cyclic workflow for optimizing tritium breeding in fusion reactor blankets. The workflow spans three scientific domains—Phase Diagrams/Neutronics, Chemistry, and Quantum Computing—and iterates until tritium extraction targets are met.

---

## The Problem

Fusion reactors consume tritium fuel, but tritium is extremely scarce (global supply ~25 kg). For fusion to be viable, reactors must **breed their own tritium** from lithium in the blanket surrounding the plasma. The key challenge is that bred tritium exists in multiple chemical forms, and most of it gets trapped as tritium fluoride (TF), which is difficult to extract. Beck's workflow addresses this by systematically optimizing the breeding and extraction process.

---

## Workflow Overview

The workflow cycles through three columns (domains), with each iteration refining parameters until the system achieves adequate tritium extraction:

```
┌─────────────────┐     ┌─────────────────┐     ┌─────────────────┐
│   PHASE DIAGRAMS│     │    CHEMISTRY    │     │     QUANTUM     │
│   / NEUTRONICS  │────▶│                 │────▶│                 │
└─────────────────┘     └─────────────────┘     └─────────────────┘
        ▲                                               │
        └───────────────────────────────────────────────┘
                        (cycle back if needed)
```

---

## Column 1: Phase Diagrams / Neutronics

This column handles material selection and neutron physics calculations.

### Node: "Molten salt composition, Temperature, Molten salt properties, MSTDB, Neutronics"

**What it does**: This is the entry point. The system queries the Molten Salt Thermodynamic Database (MSTDB) for candidate materials, specifies operating conditions (composition, temperature), and retrieves thermophysical properties needed for downstream calculations.

**Key inputs**:
- Molten salt type (e.g., FLiBe = Li₂BeF₄)
- Operating temperature (typically 700-1000 K)
- Li-6 enrichment level (natural 7.5%, can enrich to 90%+)

**Key outputs**:
- Material properties (density, thermal conductivity, viscosity)
- Phase stability information
- Initial parameters for neutronics simulation

### Node: "Predict properties, Predict tritium production"

**What it does**: Runs neutronics calculations (Monte Carlo neutron transport) to predict the Tritium Breeding Ratio (TBR)—how much tritium is produced per tritium consumed. Also predicts heat deposition and neutron leakage.

**The physics**: Neutrons from the D-T fusion reaction (14.1 MeV) enter the blanket and undergo reactions:
- **Li-6 + n → T + He-4** (primary breeding reaction)
- **Li-7 + n → T + He-4 + n** (requires fast neutrons)

**Key outputs**:
- TBR (must be > 1.0 for self-sufficiency)
- Heat transport score (in OpenMC, estimated blanket energy deposition divided by source energy)
- Neutron leakage (in OpenMC, net outward neutrons per source neutron)

### Node: "Assess viability based on property and tritium" (rounded corners)

**What it does**: A decision point that evaluates whether the current configuration meets basic viability criteria. Rounded corners indicate this is an assessment/decision node.

**Decision logic**:
- If TBR < 1.0 → **Not viable** (reactor consumes more tritium than it produces)
- If TBR is marginal (1.0-1.05) → May need neutron multiplier (Be or Pb)
- If properties are unsuitable → Try different material or conditions

**If NOT OK**: Loop back to the first node with modified parameters (different temperature, enrichment, or material).

**If OK**: Proceed to Chemistry column for detailed tritium behavior analysis.

---

## Column 2: Chemistry

This column models the detailed chemistry of tritium species in the molten salt.

### Node: "Add tritium species, affinities?"

**What it does**: Introduces tritium chemistry into the model. Tritium in molten salt exists in multiple forms with different extraction difficulties:

| Species | Name | Extraction Difficulty |
|---------|------|----------------------|
| T₂ | Tritium gas | **Easy** - bubbles out |
| TF | Tritium fluoride | **Hard** - strongly bound |
| T⁺ | Tritium ion | Intermediate |
| T⁰ | Atomic tritium | Reactive intermediate |

**The challenge**: Most bred tritium initially forms TF, which is tightly bound in the salt. The goal is to convert TF to extractable T₂.

**Affinities**: The binding energies (affinities) of tritium to different species determine the equilibrium distribution. DFT (Density Functional Theory) calculations provide these values, but DFT has systematic errors for polar bonds like T-F.

### Node: "Compute properties vs MSTDB" (rounded corners)

**What it does**: Validates computed properties against experimental data in MSTDB. This is a quality check to ensure the computational models are accurate.

**If NOT OK**: The dashed arrow leads back to refine the NN/ML models with better training data.

**If OK**: Continue developing models.

### Node: "Over composition range, develop NN/ML models for MD simulation"

**What it does**: Trains neural network potentials (e.g., using MACE or similar frameworks) that can rapidly predict energies and forces for molecular dynamics simulations.

**Why neural networks?**:
- DFT is accurate but slow (hours per configuration)
- NN potentials trained on DFT data are fast (milliseconds)
- Enables long MD simulations to sample tritium behavior

**The connection to Quantum column**: Cluster configurations from this stage are sent to quantum computing for high-accuracy corrections. The corrected energies improve the NN training data.

---

## Column 3: Quantum

This column provides high-accuracy energy corrections using quantum computing.

### Node: "Utilize IBM/QC hardware and algs to compute energies"

**What it does**: Runs quantum algorithms (VQE, ADAPT-VQE) on representative atomic clusters to compute energies more accurately than classical DFT.

**Why quantum computing?**:
- DFT systematically underestimates electron correlation in polar bonds
- T-F bond energies are ~5% too weak in DFT
- Quantum computers can capture correlation effects exactly
- This matters because small energy errors → large equilibrium errors

**Cluster configurations**: Small atomic clusters (10-20 atoms) extracted from MD trajectories, chosen to be representative of the T-F bonding environment.

### Node: "Assemble E data and compute affinity correction" (rounded corners)

**What it does**: Aggregates quantum energy results from multiple clusters and computes a correction factor for the DFT-derived binding energies.

**The correction**: Typically ~1 eV adjustment to T-F binding energy, making TF less stable relative to T₂. This shifts the predicted equilibrium toward more extractable tritium.

**Feedback to Chemistry**: The "improve" arrow sends corrected energies back to retrain the NN potentials with better data.

### Node: "Assess T₂ production"

**What it does**: Evaluates the predicted T₂ yield given the corrected chemistry. This is where we see how much of the bred tritium will actually be extractable as gas.

**Typical values**:
- Without optimization: 10-15% T₂ (most tritium trapped as TF)
- Target: >85% T₂ for practical extraction

### Node: "Additives such as Be?" (rounded corners)

**What it does**: If T₂ yield is insufficient, considers adding beryllium (Be) as a chemical additive.

**Beck's key insight**: The reaction
```
2 TF + Be → T₂ + BeF₂
```
converts trapped TF into extractable T₂. Beryllium acts as a chemical "getter" for fluorine.

**Constraints**:
- Be solubility in FLiBe is ~1%
- Higher temperature improves reaction kinetics
- Must balance against other effects (density, corrosion)

### Node: "END"

**What it does**: Termination point when T₂ yield meets targets.

**If NOT OK** (T₂ still insufficient): The long arrow loops back to the beginning to try different base conditions—perhaps a different salt composition, temperature, or Li-6 enrichment that provides a better starting point for optimization.

---

## The Cycle

The workflow is **cyclic** because:

1. **Initial screening may fail** → Try different materials or conditions
2. **Chemistry validation may fail** → Retrain models with better data
3. **Quantum corrections improve chemistry** → Update NN potentials
4. **T₂ yield may be insufficient** → Add Be or change base conditions

Each cycle refines the solution until all criteria are met:
- TBR > 1.0 (self-sufficiency)
- T₂ yield > 85% (practical extraction)
- Properties compatible with reactor operation

---

## Decision Points (Rounded Nodes)

Nodes with rounded corners are **assessment/decision points** where the workflow branches:

| Node | Decision | If OK | If Not OK |
|------|----------|-------|-----------|
| Assess viability | Is TBR acceptable? | → Chemistry | ← Retry neutronics |
| Compute vs MSTDB | Do models match data? | → Continue | ← Retrain models |
| Assemble E data | Are corrections ready? | → Assess T₂ | ← More quantum runs |
| Additives | Is T₂ sufficient? | → END | ← Cycle back |

---

## Summary

Beck's workflow is a **closed-loop optimization** that:

1. **Screens** materials and conditions using neutronics
2. **Models** tritium chemistry with ML-accelerated simulations
3. **Corrects** binding energies using quantum computing
4. **Optimizes** T₂ extraction using chemical additives
5. **Iterates** until extraction targets are achieved

The key innovation is the integration of quantum computing to correct systematic DFT errors in T-F bond energies, which significantly improves predictions of tritium speciation and enables better optimization of extraction efficiency.

---

## How LLMs Are Used

The new architecture separates LLM usage across three agents, each responsible for a distinct decision in the optimization loop.

### EvaluatorAgent — Cycle Decision

After each round of inner-loop results, the **EvaluatorAgent** uses an LLM to analyze results and decide:

- **converge**: All objectives met—TBR > 1.05, T₂ yield > 85%, DFT accuracy > 95%
- **continue**: Progress made but targets not yet reached; try refined parameters
- **fail**: Maximum cycles reached without meeting objectives

The LLM receives the current-round objective scores, the full campaign history, and the multi-objective spec. It responds with structured JSON: `{decision, reason, next_cycle_parameters}`.

### ExpGenerationAgent — Parameter Selection

Before each round, the **ExpGenerationAgent** calls VISTA-Backend (a future external model) to select the next parameter points. In development, a **VISTABackendStub** uses an LLM with `CAMPAIGN_SYSTEM_PROMPT` to generate suggestions. Latin Hypercube-style perturbations around the current best fill out the batch for parallel exploration.

### Topical Inner Flow — Per-Candidate Execution

Within each inner-loop run, the configured **FlowRunnerClient** launches an isolated
`OrchestratorAgent` plus the topical agents:

- `DataAgent` provides material records and provenance
- `NeutronicsAgent` computes tritium production and heat metrics
- `ChemistryAgent` computes tritium speciation and retention
- `QuantumAgent` computes or approximates binding-energy corrections

The inner flow returns raw outputs, per-step outputs, status, errors, timing,
parameters, and provenance. It does not score objectives or make convergence
decisions; that responsibility belongs to `EvaluatorAgent`.

### Parameter Recommendations

When continuing to another round, the EvaluatorAgent LLM recommends parameter adjustments:

- Increase Li-6 enrichment to improve TBR
- Raise temperature for better T₂ kinetics
- Add beryllium up to solubility limit for TF→T₂ conversion
- Adjust blanket thickness for heat transport vs. shielding trade-offs

### Further Reading

- **[System Architecture](architecture.md)**: Full agent descriptions and production readiness
- **[Example Campaign Report](../examples/sample-output/beck-campaign-report.md)**: Full LLM prompts and responses from a real optimization run
- **[Source: prompts.py](../src/prompts.py)**: LLM prompt templates
- **[Source: evaluator.py](../src/agents/evaluator.py)**: EvaluatorAgent LLM decision logic
- **[Source: exp_generation.py](../src/agents/exp_generation.py)**: ExpGenerationAgent parameter selection
- **[Source: inner_loop.py](../src/inner_loop.py)**: Shared topical-agent inner-flow implementation
- **[Source: flow_runner.py](../src/flow_runner.py)**: Local, Globus Compute, and MCP Genesis flow runners

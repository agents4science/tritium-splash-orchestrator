# Splash System Architecture

This document describes the architecture of the Splash autonomous science orchestration system for fusion energy research, with a focus on tritium breeding optimization.

## Table of Contents

- [Overview](#overview)
- [Agent Components](#agent-components)
  - [1. DirectorAgent](#1-directoragent) - LLM-powered orchestration
  - [2. OrchestratorAgent](#2-orchestratoragent) - Workflow execution engine
  - [3. NeutronicsAgent](#3-neutronicsagent) - TBR calculations
  - [4. ChemistryAgent](#4-chemistryagent) - Tritium chemistry
  - [5. QuantumAgent](#5-quantumagent) - Quantum corrections
  - [6. DataAgent](#6-dataagent) - Material catalogs
- [BeckPhysicsModel](#beckphysicsmodel) - Surrogate physics
  - [Design Principles](#design-principles)
  - [Methods](#methods)
  - [Optimization Landscape](#optimization-landscape)
  - [Key Chemistry: The Beryllium Additive Reaction](#key-chemistry-the-beryllium-additive-reaction)
- [Data Flow in Beck's Cyclic Workflow](#data-flow-in-becks-cyclic-workflow)
- [Production Readiness Summary](#production-readiness-summary)
- [Running the System](#running-the-system)
- [Configuration](#configuration)
- [File Structure](#file-structure)

---

## Overview

Splash uses the **Academy agent framework** with a hub-and-spoke pattern. The system consists of 6 main agents plus a physics model that provides consistent surrogate computations for development and demonstration.

```
                    ┌─────────────┐
                    │  Director   │  LLM-powered orchestration
                    └──────┬──────┘
                           │
                    ┌──────▼──────┐
                    │ Orchestrator│  Workflow execution engine
                    └──────┬──────┘
           ┌───────────────┼───────────────┐
           │               │               │
    ┌──────▼──────┐ ┌──────▼──────┐ ┌──────▼──────┐
    │ Neutronics  │ │  Chemistry  │ │   Quantum   │
    └─────────────┘ └─────────────┘ └─────────────┘
           │               │               │
           └───────────────┼───────────────┘
                    ┌──────▼──────┐
                    │    Data     │  Material catalogs
                    └─────────────┘
```

## Agent Components

### 1. DirectorAgent

**Location**: `src/agents/director.py`

**Purpose**: LLM-powered intelligent orchestration that makes high-level decisions about workflow planning, adaptation, and optimization campaigns.

#### Methods

| Method | Description |
|--------|-------------|
| `configure(verbose, log_llm)` | Configure logging settings |
| `set_orchestrator(handle)` | Register the orchestrator agent |
| `set_data_service(handle)` | Register the data service agent |
| `plan_workflow(objective, constraints)` | Use LLM to generate a workflow composition from a high-level objective |
| `on_step_complete(step, result, context)` | Callback after each workflow step for adaptive control |
| `analyze_results(execution_result, objective)` | Use LLM to analyze completed workflow results |
| `run_campaign(objective, constraints)` | Run an autonomous optimization campaign |
| `run_beck_campaign(multi_objective, constraints)` | Run Beck's 6-stage cyclic tritium optimization workflow |

#### Implementation Status

| Aspect | Status |
|--------|--------|
| LLM integration | **Production-ready** - calls OpenAI/Anthropic APIs |
| Decision logic | **Production-ready** - threshold-based with LLM reasoning |
| Campaign state persistence | **Production-ready** - JSON files in `campaigns/` |
| Trace logging | **Production-ready** - detailed execution traces |

---

### 2. OrchestratorAgent

**Location**: `src/agents/orchestrator.py`

**Purpose**: Central workflow execution engine that parses compositions, resolves dependencies, dispatches to working group services, and aggregates results with provenance tracking.

#### Methods

| Method | Description |
|--------|-------------|
| `health()` | Health check endpoint |
| `register_service(name, handle)` | Register a working group service agent |
| `execute_composition(composition, parameters, director)` | Execute a workflow composition |

#### Key Features

- **Dependency Resolution**: Topological sort of workflow steps based on `depends_on` declarations
- **Template Resolution**: Substitutes `{{ parameters.x }}` and `{{ steps.y.outputs.z }}` expressions
- **Conditional Execution**: Evaluates step conditions to skip unnecessary computations
- **Adaptive Control**: Optional director callbacks for runtime workflow modification
- **Provenance Tracking**: Records all activities with timestamps and agent attributions

#### Implementation Status

**Fully production-ready** - no dummy implementations. All workflow orchestration logic is complete and functional.

---

### 3. NeutronicsAgent

**Location**: `src/agents/neutronics.py`

**Purpose**: Monte Carlo neutron transport simulations for tritium breeding ratio (TBR) calculations.

#### Methods

| Method | Description |
|--------|-------------|
| `health()` | Health check endpoint |
| `create_geometry(type, inner_radius, thickness, material)` | Create simulation geometry (cylindrical, spherical, slab) |
| `run_transport(geometry_id, source_energy, particles, tallies, li6_enrichment, temperature_k, neutron_multiplier)` | Run Monte Carlo neutron transport simulation |
| `calculate_criticality(geometry_id, cycles, particles_per_cycle)` | Calculate k-effective for a geometry |

#### Production vs Surrogate Implementation

**Production Implementation** (not yet implemented):
- Interface with OpenMC or MCNP Monte Carlo codes
- Run millions of particle histories
- Read nuclear cross-section databases (ENDF/B)
- Execution time: hours to days on HPC clusters

**Current Surrogate Implementation** (`BeckPhysicsModel.screening()`):
- Closed-form TBR calculation based on physics principles
- Li-6 enrichment effect with optimal at ~35%
- Temperature/density coupling
- Thickness saturation effects
- Execution time: ~200ms

---

### 4. ChemistryAgent

**Location**: `src/agents/chemistry.py`

**Purpose**: Tritium retention modeling and species distribution analysis using density functional theory (DFT) and neural network potentials.

#### Methods

| Method | Description |
|--------|-------------|
| `health()` | Health check endpoint |
| `analyze_retention(material, temperature_k, tritium_concentration, screening_results)` | Analyze tritium species distribution (T2, TF, T+, T0) |
| `predict_reaction(reactants, conditions, quantum_corrections)` | Predict reaction rates, especially Be + TF -> T2 |
| `compute_binding_energies(species, material, temperature_k)` | Calculate binding energies for tritium-containing species |

#### Production vs Surrogate Implementation

**Production Implementation** (not yet implemented):
- DFT calculations using VASP, Gaussian, or similar
- Neural network potential training on DFT data
- Molecular dynamics simulations for configuration sampling
- Execution time: days on supercomputers

**Current Surrogate Implementation** (`BeckPhysicsModel.chemistry()`):
- Temperature-dependent species distribution model
- Base T2 fraction ~12-15%, TF ~65%
- DFT accuracy modeled as 85-90% with systematic errors
- Realistic binding energies (~4.5 eV for T-F bond)
- Execution time: ~500ms

---

### 5. QuantumAgent

**Location**: `src/agents/quantum.py`

**Purpose**: High-accuracy energy corrections using quantum computing algorithms (VQE, ADAPT-VQE) to correct systematic DFT errors.

#### Methods

| Method | Description |
|--------|-------------|
| `health()` | Health check endpoint |
| `select_clusters(material, dft_results, max_clusters, selection_criteria)` | Select representative atomic clusters from MD trajectories |
| `run_vqe(cluster, ansatz, optimizer, max_iterations, shots)` | Run Variational Quantum Eigensolver |
| `run_adapt_vqe(cluster, operator_pool, gradient_threshold, max_operators)` | Run ADAPT-VQE with iterative ansatz growth |
| `compute_energy_corrections(vqe_results, aggregation)` | Aggregate quantum corrections from multiple clusters |
| `estimate_resources(cluster, ansatz)` | Estimate quantum resources (qubits, depth, shots) |

#### Production vs Surrogate Implementation

**Production Implementation** (not yet implemented):
- Execute on quantum hardware (IBM Quantum, IonQ, Rigetti)
- Run thousands of parameterized quantum circuits
- Classical optimization of variational parameters
- Execution time: hours; significant cost per run

**Current Surrogate Implementation** (`BeckPhysicsModel.quantum_corrections()`):
- Conditional on DFT accuracy being below threshold (95%)
- Applies ~1 eV correction to T-F binding energy
- Models the physical effect: DFT underestimates correlation in polar bonds
- Correction makes TF less stable, shifting equilibrium toward T2
- Execution time: ~1 second

---

### 6. DataAgent

**Location**: `src/agents/data.py`

**Purpose**: Material property catalogs and experimental data lookups, representing 70 years of molten salt and breeder material research.

#### Methods

| Method | Description |
|--------|-------------|
| `health()` | Health check endpoint |
| `query_materials(constraints)` | Query materials by constraints (min density, max melting point, phase) |
| `get_material_properties(material_id)` | Get detailed properties for a specific material |
| `get_phase_diagram(system)` | Get phase diagram data for a material system |
| `search_experiments(criteria)` | Search historical experimental records |

#### Production vs Surrogate Implementation

**Production Implementation** (not yet implemented):
- Query ORNL's MSTDB (Molten Salt Thermodynamic Database)
- Access IAEA nuclear data libraries
- Search published experimental literature
- Real-time database queries

**Current Surrogate Implementation**:
- Hardcoded catalog of 4 materials:
  - Li4SiO4 (Lithium Orthosilicate)
  - Li2TiO3 (Lithium Metatitanate)
  - Li2O (Lithium Oxide)
  - FLiBe (Lithium Fluoride - Beryllium Fluoride molten salt)
- Static phase diagram data for Li2O-SiO2 and LiF-BeF2 systems
- Sample experimental records
- Execution time: ~200ms

---

## BeckPhysicsModel

**Location**: `src/physics_model.py`

**Purpose**: Provides consistent, physically-motivated surrogate physics for all working group agents, enabling meaningful optimization behavior without requiring actual HPC resources.

### Design Principles

1. **Deterministic**: Same inputs produce same outputs (with optional seeded randomness for noise)
2. **Discoverable Optima**: The optimizer can find "sweet spots" in parameter space
3. **Realistic Trade-offs**: Improving one objective may hurt another
4. **Stage Coupling**: Later stages depend on earlier stage outputs

### Methods

| Method | Returns | Description |
|--------|---------|-------------|
| `screening(li6_enrichment, temperature_k, blanket_thickness_cm, neutron_multiplier)` | `ScreeningResult` | TBR, heat transport efficiency, neutron leakage |
| `chemistry(temperature_k, screening_results, material)` | `ChemistryResult` | T2 yield, species distribution, DFT accuracy, binding energies |
| `quantum_corrections(chemistry_results, accuracy_threshold)` | `QuantumResult` | Energy corrections for T-F bonds |
| `additives(temperature_k, be_concentration, chemistry_results, quantum_results, t2_threshold)` | `AdditivesResult` | T2 yield after beryllium addition |

### Optimization Landscape

The model defines a multi-objective optimization problem:

| Objective | Target | Weight |
|-----------|--------|--------|
| Tritium Breeding Ratio (TBR) | > 1.0 (self-sufficiency) | 0.5 |
| Heat Transport Efficiency | Maximize | 0.3 |
| Neutron Leakage | Minimize | 0.2 |
| T2 Yield | > 85% (extraction) | Threshold |

#### Parameter Optima and Trade-offs

| Parameter | Optimal Range | Effect of Increasing |
|-----------|---------------|---------------------|
| Li-6 enrichment | 30-40% | Higher TBR (diminishing returns above 40%) |
| Temperature | 850-900 K | Better T2 kinetics, but lower density (lower TBR) |
| Be concentration | 0.8-1.0% | Better T2 yield (saturates at 1% solubility limit) |
| Blanket thickness | 40-50 cm | Better TBR and shielding, but worse heat transport |

### Key Chemistry: The Beryllium Additive Reaction

Beck's key insight for tritium extraction:

```
2 TF + Be → T2 + BeF2
```

| Condition | T2 Yield |
|-----------|----------|
| Without Be additive | ~12-15% (most tritium trapped as TF) |
| With 0.8% Be | ~74-77% (most TF converted to extractable T2) |

The physics model implements this with Arrhenius kinetics:

```python
# Temperature-dependent reaction rate (normalized to reference)
temp_factor = exp(-Ea/(R*T) + Ea/(R*T_ref))

# Reaction extent based on Be concentration
reaction_extent = 0.85 * be_factor^0.7 * temp_factor^0.5 * thermo_factor
```

---

## Data Flow in Beck's Cyclic Workflow

```
┌─────────────────────────────────────────────────────────────────┐
│                         BECK CYCLE                               │
├─────────────────────────────────────────────────────────────────┤
│                                                                  │
│  ┌──────────┐    ┌───────────┐    ┌─────────┐    ┌──────────┐  │
│  │ Stage 1  │───▶│  Stage 2  │───▶│ Stage 3 │───▶│ Stage 4  │  │
│  │Screening │    │ Chemistry │    │ Quantum │    │Quantum-ML│  │
│  └──────────┘    └───────────┘    └─────────┘    └──────────┘  │
│       │               │               │               │         │
│       │               │               │               │         │
│       ▼               ▼               ▼               ▼         │
│     TBR          Species dist.   Energy corr.    Improved      │
│     Heat eff.    DFT accuracy    T-F binding     accuracy      │
│     Leakage      Binding E                                      │
│                                                                  │
│                          │                                       │
│                          ▼                                       │
│                   ┌─────────────┐                                │
│                   │   Stage 5   │                                │
│                   │Optimization │                                │
│                   └──────┬──────┘                                │
│                          │                                       │
│                          ▼                                       │
│                   ┌─────────────┐                                │
│                   │  Stage 5b   │  (if T2 < threshold)          │
│                   │  Additives  │                                │
│                   └──────┬──────┘                                │
│                          │                                       │
│                          ▼                                       │
│                   ┌─────────────┐                                │
│                   │   Stage 6   │                                │
│                   │  Decision   │  (LLM reasoning)              │
│                   └──────┬──────┘                                │
│                          │                                       │
│            ┌─────────────┼─────────────┐                        │
│            ▼             ▼             ▼                        │
│       CONVERGED    CONTINUE      FAILED                         │
│       (success)    (next cycle)  (give up)                      │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

### Stage Descriptions

1. **Screening**: Neutronics Monte Carlo for TBR, heat transport, leakage
2. **Chemistry**: DFT + neural network for tritium species distribution
3. **Quantum**: VQE/ADAPT-VQE for energy corrections (conditional on DFT accuracy < 95%)
4. **Quantum-ML**: Retrain NN potentials with quantum corrections (conditional on Stage 3)
5. **Optimization**: Aggregate results, compute T2 yield
5b. **Additives**: Apply Be additive if T2 < threshold (conditional)
6. **Decision**: LLM analyzes results and decides next action

---

## Production Readiness Summary

| Component | Status | Notes |
|-----------|--------|-------|
| DirectorAgent | **Production-ready** | Real LLM integration, campaign management |
| OrchestratorAgent | **Production-ready** | Full workflow execution engine |
| NeutronicsAgent | Surrogate | Needs OpenMC/MCNP integration |
| ChemistryAgent | Surrogate | Needs VASP/Gaussian integration |
| QuantumAgent | Surrogate | Needs IBM Quantum/IonQ integration |
| DataAgent | Surrogate | Needs MSTDB database integration |
| BeckPhysicsModel | Development tool | Enables testing without HPC |

The **Director** and **Orchestrator** are production-ready. The **working group agents** use the `BeckPhysicsModel` as a surrogate that enables the system to demonstrate meaningful optimization behavior without requiring actual HPC resources or quantum computers.

---

## Running the System

### Basic Beck Workflow

```bash
python -m src.main --beck --max-cycles 5
```

### With Trace Logging

```bash
python -m src.main --beck --max-cycles 5
python -m src.report -t  # View execution timeline
```

### Full LLM Logging

```bash
python -m src.main --beck --max-cycles 5
python -m src.report -l  # View full LLM prompts/responses
```

### Generate Complete Report

```bash
python -m src.report -a  # All details: verbose + trace + LLM
```

---

## Configuration

### Environment Variables

| Variable | Description |
|----------|-------------|
| `OPENAI_API_KEY` | OpenAI API key for LLM calls |
| `ANTHROPIC_API_KEY` | Anthropic API key (alternative) |

### CLI Options

| Option | Description |
|--------|-------------|
| `--beck` | Run Beck's cyclic workflow |
| `--max-cycles N` | Maximum optimization cycles |
| `--quiet` | Suppress verbose output |
| `--no-log-llm` | Don't log LLM prompts/responses |
| `--telemetry` | Enable OpenTelemetry tracing |

---

## File Structure

```
src/
├── agents/
│   ├── __init__.py
│   ├── director.py      # LLM-powered orchestration
│   ├── orchestrator.py  # Workflow execution
│   ├── neutronics.py    # TBR calculations
│   ├── chemistry.py     # Tritium chemistry
│   ├── quantum.py       # Quantum corrections
│   └── data.py          # Material catalogs
├── physics_model.py     # Surrogate physics
├── campaign.py          # Campaign state management
├── prompts.py           # LLM prompt templates
├── report.py            # Report generation
├── main.py              # CLI entry point
└── workflows/
    └── runner.py        # Workflow runners

campaigns/               # Saved campaign states (JSON)
Docs/                    # Documentation
```

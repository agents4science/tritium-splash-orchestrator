# Splash System Architecture

> Part of the [Splash Orchestrator](../README.md) project.

This document describes the architecture of the Splash autonomous science orchestration system for fusion energy research, with a focus on tritium breeding optimization.

## Table of Contents

- [Overview](#overview)
- [Campaign Coordination Layer (New)](#campaign-coordination-layer-new)
  - [CoordinatorAgent](#coordinatoragent)
  - [ExpGenerationAgent](#expgenerationagent)
  - [EvaluatorAgent](#evaluatoragent)
- [Backends](#backends)
  - [VISTABackend](#vistabackend)
  - [GenesisRunner](#genesisrunner)
- [Inner Loop: Physics Agents](#inner-loop-physics-agents)
  - [1. DirectorAgent (Inner Loop)](#1-directoragent-inner-loop)
  - [2. OrchestratorAgent](#2-orchestratoragent)
  - [3. NeutronicsAgent](#3-neutronicsagent)
  - [4. ChemistryAgent](#4-chemistryagent)
  - [5. QuantumAgent](#5-quantumagent)
  - [6. DataAgent](#6-dataagent)
- [BeckPhysicsModel](#beckphysicsmodel)
- [Beck's Cyclic Workflow](#becks-cyclic-workflow)
- [Production Readiness Summary](#production-readiness-summary)
- [Running the System](#running-the-system)
- [Configuration](#configuration)
- [File Structure](#file-structure)

---

## Overview

Splash uses the **Academy agent framework** in a two-layer architecture:

1. **Campaign Coordination Layer** — drives the outer optimization loop, interfaces with VISTA-UI and VISTA-Backend, launches batches of parallel inner-loop runs, and evaluates results to decide when to continue or converge.

2. **Inner Loop** — executes the 6-stage Beck physics pipeline (neutronics → chemistry → quantum → T₂ optimization → additives → cycle decision) for a single parameter set.

```
VISTA-UI ──── POST /campaigns ────► CoordinatorAgent
                                          │
                           ┌──────────────┤
                           ▼              │
                  ExpGenerationAgent      │ (polls, reports)
                       │      ▲           │
                       │      │           ▼
               VISTABackendStub     VISTA-UI (monitoring)
                       │
                       ▼ (submit N flows in parallel)
              GenesisRunnerClient (MCP → Slurm  |  local in-process)
                       │
            ┌──────────┴──────────┐
            ▼                     ▼  (parallel)
      DirectorAgent         DirectorAgent ...
      (inner loop)          (inner loop)
      stages 1-5            stages 1-5
            │                     │
            └──────────┬──────────┘
                       ▼
              EvaluatorAgent
              (scores + LLM decision)
                       │
                       ▼
              CoordinatorAgent
              (next round or converge)
```

### Inner-Loop Hub-and-Spoke

Within a single inner-loop run, DirectorAgent orchestrates the physics agents in a hub-and-spoke pattern:

```
                    ┌─────────────┐
                    │   Director  │  inner-loop coordinator (stages 1-5)
                    └──────┬──────┘
                           │
                    ┌──────▼──────┐
                    │ Orchestrator│  workflow execution engine
                    └──────┬──────┘
           ┌───────────────┼───────────────┐
           │               │               │
    ┌──────▼──────┐ ┌──────▼──────┐ ┌──────▼──────┐
    │ Neutronics  │ │  Chemistry  │ │   Quantum   │
    └─────────────┘ └─────────────┘ └─────────────┘
           │               │               │
           └───────────────┼───────────────┘
                    ┌──────▼──────┐
                    │    Data     │  material catalogs
                    └─────────────┘
```

---

## Campaign Coordination Layer (New)

### CoordinatorAgent

**Location**: `src/agents/coordinator.py`

**Purpose**: Drives the outer optimization campaign loop. Receives search space and objectives from VISTA-UI, manages campaign state, and orchestrates the ExpGeneration → InnerLoop → Evaluator cycle until convergence or failure.

#### Actions

| Action | Description |
|--------|-------------|
| `register_exp_generation(handle)` | Register the ExpGenerationAgent handle |
| `register_evaluator(handle)` | Register the EvaluatorAgent handle |
| `start_campaign(search_space, objectives, constraints, n_parallel, preset)` | Start a discovery campaign; returns immediately with `campaign_id` |
| `get_status(campaign_id)` | Poll campaign status for VISTA-UI |
| `stop_campaign(campaign_id)` | Pause a running campaign after the current round completes |

#### Key Behavior

- `start_campaign()` creates a `CampaignState` and starts `_run_campaign_loop()` as a background asyncio task, returning immediately to the VISTA-UI caller.
- The loop: calls `exp_gen.generate_and_launch()` → awaits results → calls `evaluator.evaluate()` → updates campaign state → saves to disk.
- Terminates when `EvaluatorAgent` returns `"converge"` or `"fail"`, max cycles is reached, or `stop_campaign()` is called.
- Campaign state is persisted to JSON in `campaigns/` after each round.

---

### ExpGenerationAgent

**Location**: `src/agents/exp_generation.py`

**Purpose**: Generates the next batch of parameter sets to evaluate and launches parallel inner-loop flows via GenesisRunner.

#### Actions

| Action | Description |
|--------|-------------|
| `generate_experiments(search_space, campaign_history, n_experiments, preset, cycle_number)` | Return `list[dict]` of parameter sets to evaluate next |
| `launch_flows(parameter_sets, objectives, constraints)` | Submit each parameter set to GenesisRunner; return `list[job_id]` |
| `get_flow_results(job_ids, timeout_s)` | Await all job results; return `list[dict]` |
| `generate_and_launch(search_space, campaign_history, objectives, constraints, n_experiments, preset, cycle_number)` | Convenience: generate → launch → collect (one round) |

#### Parameter Generation Strategy

1. **VISTA-Backend first**: Calls `VISTABackendClient.get_parameter_suggestion()` with the full history and search space.
2. **LLM fallback**: If VISTA-Backend is unavailable (stub mode), uses Latin Hypercube-style sampling with perturbation around the current best, guided by the LLM via `CAMPAIGN_SYSTEM_PROMPT`.
3. **Diversity**: Subsequent experiments in a batch use wider random perturbations to balance exploration and exploitation.

#### Presets

| Preset | Description | Search Space |
|--------|-------------|--------------|
| `default` | Original Li₂BeF₄ fixed composition | `li6_enrichment`, `temperature_k`, `be_concentration`, `blanket_thickness_cm` |
| `AL` | Atomic Landscape — variable FLiBe composition | Adds `li_at_fraction`, `be_at_fraction` |

---

### EvaluatorAgent

**Location**: `src/agents/evaluator.py`

**Purpose**: Scores a batch of inner-loop results against the campaign objectives, updates the Pareto front, and uses an LLM to synthesize results into a continue/converge/fail decision and parameter recommendations.

#### Actions

| Action | Description |
|--------|-------------|
| `evaluate(new_results, campaign_history, objectives, constraints, cycle_number)` | Score results, update Pareto front, return `{decision, reason, best_result, best_parameters, objective_scores, all_scores, next_cycle_parameters, summary, pareto_front_size}` |

#### Scoring Logic

- Extracts named metrics from result dicts using dotted paths (e.g., `outputs.tbr`).
- Applies `direction: maximize/minimize` and `weight` to produce a per-result weighted score.
- Hard-constraint objectives (`constraint_type: hard`, `threshold`) can override the decision.
- Best result is selected by weighted score; Pareto front is updated.

#### LLM Decision

After scoring, the LLM receives the current-round scores, campaign history, and objectives and returns structured JSON:
```json
{
  "decision": "continue" | "converge" | "fail",
  "reason": "...",
  "next_cycle_parameters": { "li6_enrichment": 0.35, ... }
}
```

---

## Backends

### VISTABackend

**Location**: `src/backends/vista_backend.py`

**Purpose**: Interface to the VISTA-Backend parameter suggestion service. In development, uses an LLM stub; in production, will call the real VISTA-Backend HTTP API.

```
VISTABackendClient (Protocol)
├── VISTABackendStub        — LLM-based suggestions (development)
└── VISTABackendHTTPClient  — Real VISTA-Backend API (future)
```

`create_vista_backend(backend_type="stub", **kwargs)` returns the appropriate implementation.

---

### GenesisRunner

**Location**: `src/backends/genesis_runner.py`

**Purpose**: Interface for launching inner-loop physics flows, either in-process (local dev) or via MCP → Slurm (production on DOE HPC).

```
GenesisRunnerClient (Protocol)
├── LocalGenesisRunner   — runs DirectorAgent in-process via Academy Manager
└── MCPGenesisRunner     — submits Slurm jobs via Genesis Runner MCP server
```

| Method | Description |
|--------|-------------|
| `submit_flow(parameters, objectives, constraints)` | Submit a single inner-loop run; returns `job_id` |
| `get_result(job_id, timeout_s)` | Await and return the result dict |

`LocalGenesisRunner` uses `asyncio.create_task()` so multiple flows run concurrently. `MCPGenesisRunner` polls the MCP server's `get_job_status` tool until the job completes or times out.

`create_genesis_runner(runner_type="local", **kwargs)` returns the appropriate implementation.

---

## Inner Loop: Physics Agents

### 1. DirectorAgent (Inner Loop)

**Location**: `src/agents/director.py`

**Purpose**: Coordinates the 6-stage Beck physics pipeline for a single parameter set. Formerly the monolithic campaign controller; now the inner-loop executor exposed via the `run_inner_loop` action.

#### Key Actions

| Action | Description |
|--------|-------------|
| `run_inner_loop(parameters, objectives, constraints)` | Execute stages 1-5 of the Beck cycle for a single parameter set; return result dict |
| `plan_workflow(objective, constraints)` | LLM-generated workflow composition (legacy) |
| `on_step_complete(step, result, context)` | Adaptive control callback (legacy) |
| `run_beck_campaign(multi_objective, constraints)` | Legacy outer-loop entry point (preserved for backward compat) |

#### Inner-Loop Stages

| Stage | Description |
|-------|-------------|
| 1. screening | Neutronics: TBR calculation, viability gate |
| 2. chemistry | HPC chemistry: T species distribution, DFT accuracy |
| 3. quantum_corrections | Quantum: binding energy corrections (if DFT accuracy < threshold) |
| 4. quantum_ml | Quantum-enhanced ML parameter optimization |
| 5. optimization / additives | T₂ yield optimization with Be additives |

`run_inner_loop()` creates an ephemeral `CampaignState`, runs `_execute_beck_cycle()`, and returns the result dict. The outer campaign state is managed by `CoordinatorAgent`.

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

---

### 3. NeutronicsAgent

**Location**: `src/agents/neutronics.py`

**Purpose**: Monte Carlo neutron transport simulations for tritium breeding ratio (TBR) calculations.

#### Methods

| Method | Description |
|--------|-------------|
| `health()` | Health check endpoint |
| `create_geometry(type, inner_radius, thickness, material)` | Create simulation geometry |
| `run_transport(geometry_id, source_energy, particles, tallies, li6_enrichment, temperature_k, neutron_multiplier)` | Run Monte Carlo neutron transport simulation |
| `calculate_criticality(geometry_id, cycles, particles_per_cycle)` | Calculate k-effective for a geometry |

#### Production vs Surrogate

**Production** (OpenMC/MCNP): Monte Carlo with millions of particle histories, real nuclear cross-sections (ENDF/B). Hours to days on HPC.

**Current Surrogate** (`BeckPhysicsModel.screening()`): Closed-form TBR with Li-6 enrichment effect, temperature/density coupling, thickness saturation. ~200ms.

---

### 4. ChemistryAgent

**Location**: `src/agents/chemistry.py`

**Purpose**: Tritium retention modeling and species distribution analysis using DFT and neural network potentials.

#### Methods

| Method | Description |
|--------|-------------|
| `health()` | Health check endpoint |
| `analyze_retention(material, temperature_k, tritium_concentration, screening_results)` | Analyze tritium species distribution (T₂, TF, T⁺, T⁰) |
| `predict_reaction(reactants, conditions, quantum_corrections)` | Predict reaction rates (Be + TF → T₂) |
| `compute_binding_energies(species, material, temperature_k)` | Calculate binding energies |

#### Production vs Surrogate

**Production** (MACE/VASP): DFT + neural network potentials, molecular dynamics. Days on supercomputers.

**Current Surrogate** (`BeckPhysicsModel.chemistry()`): Temperature-dependent species distribution, DFT accuracy ~85-90%, realistic binding energies. ~500ms.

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

#### Production vs Surrogate

**Production** (IBM Quantum/IonQ): Parameterized quantum circuits, classical optimization of variational parameters. Hours; significant cost per run.

**Current Surrogate** (`BeckPhysicsModel.quantum_corrections()`): Conditional on DFT accuracy < 95%; applies ~1 eV T-F binding correction. ~1 second.

---

### 6. DataAgent

**Location**: `src/agents/data.py`

**Purpose**: Material property catalogs and experimental data lookups (70 years of molten salt and breeder material research).

#### Methods

| Method | Description |
|--------|-------------|
| `health()` | Health check endpoint |
| `query_materials(constraints)` | Query materials by constraints |
| `get_material_properties(material_id)` | Detailed properties for a specific material |
| `get_phase_diagram(system)` | Phase diagram data for a material system |
| `search_experiments(criteria)` | Search historical experimental records |

#### Production vs Surrogate

**Production** (Materials Project API): ~150,000 computed material properties, ORNL MSTDB, IAEA nuclear data libraries.

**Current Surrogate**: In-memory catalog of 4 materials (Li₄SiO₄, Li₂TiO₃, Li₂O, FLiBe) with static phase diagram data. ~200ms.

---

## BeckPhysicsModel

**Location**: `src/physics_model.py`

**Purpose**: Provides consistent, physically-motivated surrogate physics for all working group agents, enabling meaningful optimization behavior without requiring actual HPC resources.

### Methods

| Method | Returns | Description |
|--------|---------|-------------|
| `screening(li6_enrichment, temperature_k, blanket_thickness_cm, neutron_multiplier)` | `ScreeningResult` | TBR, heat transport efficiency, neutron leakage |
| `chemistry(temperature_k, screening_results, material)` | `ChemistryResult` | T₂ yield, species distribution, DFT accuracy, binding energies |
| `quantum_corrections(chemistry_results, accuracy_threshold)` | `QuantumResult` | Energy corrections for T-F bonds |
| `additives(temperature_k, be_concentration, chemistry_results, quantum_results, t2_threshold)` | `AdditivesResult` | T₂ yield after beryllium addition |

### Optimization Landscape

| Objective | Target | Weight |
|-----------|--------|--------|
| Tritium Breeding Ratio (TBR) | > 1.0 (self-sufficiency) | 0.5 |
| Heat Transport Efficiency | Maximize | 0.3 |
| Neutron Leakage | Minimize | 0.2 |
| T₂ Yield | > 85% (extraction) | Threshold |

| Parameter | Optimal Range | Effect |
|-----------|---------------|--------|
| Li-6 enrichment | 30-40% | Higher TBR (diminishing returns above 40%) |
| Temperature | 850-900 K | Better T₂ kinetics, lower density |
| Be concentration | 0.8-1.0% | Better T₂ yield (saturates at 1% solubility limit) |
| Blanket thickness | 40-50 cm | Better TBR and shielding, worse heat transport |

---

## Beck's Cyclic Workflow

For a detailed explanation of each stage and the data flow between domains, see:

- **[Beck Workflow Narrative](beck-workflow-narrative.md)** — Comprehensive explanation of the workflow diagram
- **[Beck Workflow Diagram](beck-workflow-diagram.png)** — Visual representation

The inner-loop pipeline is implemented in `DirectorAgent._execute_beck_cycle()` and exposed via the `run_inner_loop` action. The outer optimization campaign is driven by `CoordinatorAgent`.

---

## Production Readiness Summary

### Campaign Coordination Layer

| Component | Status | Notes |
|-----------|--------|-------|
| CoordinatorAgent | **Production-ready** | Campaign loop, state persistence, VISTA-UI interface |
| ExpGenerationAgent | **Production-ready** | LHS sampling, parallel flow launch, VISTA-Backend stub |
| EvaluatorAgent | **Production-ready** | Pareto scoring, LLM decisions |
| VISTABackendStub | Development stub | Replace with `VISTABackendHTTPClient` when API is available |
| LocalGenesisRunner | **Production-ready** | In-process flow launch for development/testing |
| MCPGenesisRunner | Partial | MCP session wiring pending; Slurm polling logic complete |
| OpenAPI spec | **Complete** | `apis/orchestrator.openapi.yaml` — VISTA-UI contract |

### Inner-Loop Physics

| Component | Status | Notes |
|-----------|--------|-------|
| DirectorAgent (inner loop) | **Production-ready** | `run_inner_loop` action, real LLM integration |
| OrchestratorAgent | **Production-ready** | Full workflow execution engine |
| NeutronicsAgent | Surrogate | Needs OpenMC/MCNP integration |
| ChemistryAgent | Surrogate | Needs VASP/MACE integration |
| QuantumAgent | Surrogate | Needs IBM Quantum/IonQ integration |
| DataAgent | Surrogate | Needs MSTDB database integration |
| BeckPhysicsModel | Development tool | Enables testing without HPC |

---

## Running the System

### New Coordinator Campaign (recommended)

```bash
# Start a campaign via the new coordination layer
python -c "
import asyncio
from src.workflows.runner import run_coordinator_campaign
asyncio.run(run_coordinator_campaign(preset='default', max_cycles=5, n_parallel=2))
"
```

### Legacy Beck Workflow (backward compatible)

```bash
python -m src.main --beck --max-cycles 5
```

### With Trace Logging

```bash
python -m src.main --beck --max-cycles 5
python -m src.report -t  # View execution timeline
```

---

## Configuration

### Environment Variables

| Variable | Description |
|----------|-------------|
| `OPENAI_API_KEY` | OpenAI API key for LLM calls |
| `ANTHROPIC_API_KEY` | Anthropic API key (alternative) |
| `SPLASH_NEUTRONICS_BACKEND` | `surrogate` (default) or `openmc` |
| `SPLASH_CHEMISTRY_BACKEND` | `surrogate` (default) or `mace` |
| `SPLASH_QUANTUM_BACKEND` | `surrogate` (default) or `pyscf` |
| `SPLASH_DATA_BACKEND` | `surrogate` (default) or `mp` |
| `MP_API_KEY` | Materials Project API key |

### Campaign Presets

| Preset | Description | CLI |
|--------|-------------|-----|
| `default` | Li₂BeF₄ fixed composition, 4 parameters | `preset="default"` |
| `AL` | Atomic Landscape, variable FLiBe, 5 parameters | `preset="AL"` |

---

## File Structure

```
src/
├── agents/
│   ├── __init__.py
│   ├── coordinator.py    # Outer campaign loop (new)
│   ├── exp_generation.py # Parameter generation + flow launch (new)
│   ├── evaluator.py      # Scoring + LLM decision (new)
│   ├── director.py       # Inner-loop executor (6-stage Beck pipeline)
│   ├── orchestrator.py   # Workflow execution engine
│   ├── neutronics.py     # TBR calculations
│   ├── chemistry.py      # Tritium chemistry
│   ├── quantum.py        # Quantum corrections
│   └── data.py           # Material catalogs
├── backends/
│   ├── vista_backend.py  # VISTA-Backend interface + stub (new)
│   ├── genesis_runner.py # GenesisRunner interface + local/MCP impls (new)
│   ├── base.py           # Neutronics backend interface
│   ├── surrogate_backend.py
│   ├── openmc_backend.py
│   ├── chemistry_base.py
│   ├── chemistry_surrogate.py
│   ├── chemistry_mace.py
│   ├── quantum_base.py
│   ├── quantum_surrogate.py
│   ├── quantum_pyscf.py
│   ├── data_base.py
│   ├── data_surrogate.py
│   └── data_mp.py
├── workflows/
│   └── runner.py         # run_coordinator_campaign() + legacy run_beck_workflow()
├── physics_model.py      # BeckPhysicsModel (surrogate physics)
├── prompts.py            # LLM system prompts
├── campaign.py           # CampaignState persistence
├── telemetry.py          # OpenTelemetry instrumentation (optional)
└── main.py               # CLI entry point

apis/
├── orchestrator.openapi.yaml  # VISTA-UI campaign API (new)
├── data.openapi.yaml
├── chemistry.openapi.yaml
└── neutronics.openapi.yaml

campaigns/               # Saved campaign states (JSON)
Docs/                    # Documentation
```

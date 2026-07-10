# Splash System Architecture

> Part of the [Splash Orchestrator](../README.md) project.

This document describes the architecture of the Splash autonomous science orchestration system for fusion energy research, with a focus on tritium breeding optimization.

## Table of Contents

- [Overview](#overview)
- [Campaign Coordination Layer (New)](#campaign-coordination-layer-new)
  - [CoordinatorAgent](#coordinatoragent)
  - [ExpGenerationAgent](#expgenerationagent)
  - [EvaluatorAgent](#evaluatoragent)
- [Flow Runners and Backends](#flow-runners-and-backends)
  - [VISTABackend](#vistabackend)
  - [FlowRunnerClient](#flowrunnerclient)
- [Inner Loop: Physics Agents](#inner-loop-physics-agents)
  - [1. OrchestratorAgent](#1-orchestratoragent)
  - [2. NeutronicsAgent](#2-neutronicsagent)
  - [3. ChemistryAgent](#3-chemistryagent)
  - [4. QuantumAgent](#4-quantumagent)
  - [5. DataAgent](#5-dataagent)
  - [6. DirectorAgent](#6-directoragent)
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

2. **Inner Loop** — launches topical Academy agents and executes the Beck physics composition (data → neutronics → chemistry → quantum → T2/additive analysis) for a single parameter set.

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
              FlowRunnerClient
              (local | Globus Compute Academy | MCP Genesis)
                       │
            ┌──────────┴──────────┐
            ▼                     ▼  (parallel)
      Orchestrator +       Orchestrator + ...
      topical agents       topical agents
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

Within a single inner-loop run, `OrchestratorAgent` dispatches to topical agents in a hub-and-spoke pattern:

```
                    ┌─────────────┐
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

**Purpose**: Generates the next batch of parameter sets to evaluate and launches parallel candidate flows through the configured `FlowRunnerClient`.

#### Actions

| Action | Description |
|--------|-------------|
| `generate_experiments(search_space, campaign_history, n_experiments, preset, cycle_number)` | Return `list[dict]` of parameter sets to evaluate next |
| `launch_flows(parameter_sets, objectives, constraints)` | Submit each parameter set to the configured flow runner; return `list[job_id]` |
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

## Flow Runners and Backends

### VISTABackend

**Location**: `src/backends/vista_backend.py`

**Purpose**: VISTA's relationship to the campaign has two halves, neither of which touches the inner loop:

1. **Entry point = scientist-submitted config.** The scientist explores FLiBe/molten-salt compositions interactively in VISTA and submits the resulting search space as a JSON/YAML campaign config (`--campaign-config examples/mlp/campaign-flibe.yaml`). There is no programmatic "get initial search space" call.
2. **Per-cycle callback.** ExpGenerationAgent calls back to VISTA via an **OpenAI-compliant responses API** to refine candidates each cycle.

```
VISTABackendClient (Protocol)
├── VISTABackendStub        — LLM-based suggestions (stand-in until the endpoint exists)
├── VISTAResponsesBackend   — OpenAI-compliant VISTA responses API (vista.mode: responses)
└── VISTABackendHTTPClient  — legacy bespoke API client
```

`create_vista_backend(backend_type=None, **kwargs)` resolves the mode from `vista.mode` in splash.yaml when not given.

---

### FlowRunnerClient

**Location**: `src/flow_runner.py`

**Purpose**: Neutral interface for launching candidate inner flows. The Genesis Runner names remain as compatibility aliases, but the primary contract is `FlowRunnerClient`.

```
FlowRunnerClient (Protocol)
├── PooledAcademyFlowRunner         — N persistent topical-agent stacks (campaign default)
├── LocalAcademyFlowRunner          — fresh agents per flow (one-shot paths)
├── GlobusComputeAcademyFlowRunner  — pooled persistent stacks via Academy + Globus Compute
├── MCPGenesisRunner                — submits whole-flow Slurm jobs via Genesis Runner MCP
└── RestBatchFlowRunner             — RESERVED (not implemented): facility REST batch APIs
                                      (OLCF S3M, NERSC SF-API)
```

| Method | Description |
|--------|-------------|
| `submit_flow(parameters, objectives, constraints, metadata)` | Submit a single candidate flow; returns `job_id` |
| `get_result(job_id, timeout_s)` | Await and return the result dict |
| `cancel(job_id)` | Best-effort cancellation |
| `health()` | Runner health/status |

`PooledAcademyFlowRunner` (the default for local campaign execution) launches `n_parallel` persistent stacks once and reuses them for every flow of every cycle until campaign end. Persistence keeps backend state warm across cycles — loaded MLFF models, MD engines, and the chemistry agent's artifact-store handles — which the MLP active-learning loop depends on. `LocalAcademyFlowRunner` keeps the original fresh-agents-per-flow behavior for one-shot paths.

`GlobusComputeAcademyFlowRunner` subclasses the pooled runner: it uses Academy `Manager(..., executors=...)` with Globus Compute executors for YAML-selected agent placements, keeps the same persistent stacks across cycles, supports `--dry-run` (validate config, report placement, probe endpoints — no agents launched), and truncates oversized results at 8 MB.

`MCPGenesisRunner` is functional: it opens a real MCP session (SSE or streamable HTTP, optional bearer auth via `SPLASH_MCP_AUTH_TOKEN`), submits whole-flow Slurm jobs that invoke `python -m src.main --inner-loop-json '<payload>' --result-json <path>`, reads results through a result-file contract (JSON result file, with a stdout last-line fallback), and resubmits failed jobs per the retry policy.

Failed flows across all runners are governed by the `execution` retry policy (`max_flow_retries`, `retry_backoff_s`, `retry_on_timeout`, `min_successful_flows`, `max_failed_cycles`): the evaluator marks failures as retryable or not, and the coordinator tolerates a bounded number of retryable-failed cycles before failing the campaign.

---

## MLP Inner Composition (Collaborator Codes)

**Location**: `src/inner_loop.py` (`build_mlp_inner_composition`), selected via `--inner-composition mlp` or `workflow.composition: mlp`.

Replaces the Beck heuristics with the production physics codes:

| Step | Service.action | Code |
|------|----------------|------|
| `salt-properties` | data.get_material_properties | local MSTDB-style catalog |
| `dataset-status` | chemistry.generate_training_data | CP2K (or VASP) labels pending AL configs, bumps dataset version |
| `mace-training`* | chemistry.train_potential | MACE fine-tune from pretrained mace-mp foundation models, K-member committee |
| `md-production` | chemistry.run_md | LAMMPS (`pair_style mace`) or openMM (`openmm-ml`) tritium transport |
| `al-selection`* | chemistry.select_active_learning_configs | committee-uncertainty frame selection |
| `geometry-setup` → `shift-neutronics` | neutronics.run_transport | SHIFT table interpolation |
| `retention-crosscheck` | chemistry.analyze_retention | sanity metric vs. MD retention |
| `mp2-delta`* | quantum.compute_delta_corrections | PySCF MP2 (interim) → ORNL delta code |
| `final-aggregation` | orchestrator.aggregate_results | pass-through |

(* = conditional with `skip_defaults`.)

**Active learning across cycles** (query-by-committee): cycle 1 bootstraps from the pretrained foundation checkpoint; MD frames are post-evaluated by all K committee members (engine-independent, `src/backends/md_analysis.py`); frames above `al_uncertainty_threshold` are farthest-point-sampled into the pending queue; the next cycle's `dataset-status` DFT-labels them (atomic claim — parallel flows pool into one batch) and the conditional retrain fires on `new_labels > 0`. Convergence: `high_uncertainty_fraction` below threshold skips selection and retraining.

**Artifact contract** (`src/artifacts.py`): manifests travel by value, payloads stay with their owner; small data (AL configs, DFT labels) goes by value; large payloads (checkpoints, trajectories) are site-local — training and MD must be co-located (the backend factory warns when `backends.mlff.site != backends.md.site`).

Fallback stubs (loudly marked, `stub: True` in results) stand in for every code that is unavailable: synthetic DFT labels, pseudo-checkpoints, Arrhenius MD transport, a Beck-derived synthetic SHIFT table, and Gaussian delta corrections. Real codes drop in behind the same abstract base classes (`dft_base`, `mlff_base`, `md_base`, `delta_base`).

**Neutronics provenance surfacing**: `SHIFTNeutronicsBackend` reports whether it is running on a real ORNL table or the synthetic fallback (`is_available()` / provenance fields). The evaluator prints a per-cycle SYNTHETIC warning when applicable and records a top-level `neutronics_provenance` field in each evaluation and in the persisted campaign JSON. `src/neutronics_eval.py` provides an independent cross-check against a SHIFT evaluation table (with `axes_covered` / `ignored_parameters` / `saturated` flags). SHIFT tables load from JSON or HDF5 (`SHIFT_TABLE_PATH`); the `.h5` layout and the asks to ORNL are documented in `Docs/data-requests/`.

**Quantum-features store** (`src/backends/quantum_features.py`): a schema-only interface (`QuantumFeaturesProtocol`, JSON/HDF5 `QuantumFeaturesTable`) for precomputed quantum features such as T2-fraction corrections. No production data ships with the repo — `create_quantum_features_store()` returns `None` until a table path is configured (`quantum_features` config block, `SPLASH_QUANTUM_FEATURES_PATH`). `QuantumAgent` exposes `query_features` / `get_t2_ratio` actions and prefixes `compute_delta_corrections` with a precomputed-delta preamble when the store is enabled. Purely informational; never affects scoring or decisions.

---

## Inner Loop: Physics Agents

### 1. OrchestratorAgent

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
- **Provenance**: Records step activities and agent boundaries for every candidate flow

### 6. DirectorAgent

**Location**: `src/agents/director.py`

**Purpose**: Retained for legacy planning and adaptive-control compatibility. It does not own Beck campaign evaluation or scoring.

#### Key Actions

| Action | Description |
|--------|-------------|
| `run_inner_loop(parameters, objectives, constraints)` | Compatibility wrapper around the shared topical-agent inner flow |
| `plan_workflow(objective, constraints)` | LLM-generated workflow composition (legacy) |
| `on_step_complete(step, result, context)` | Adaptive control callback (legacy) |
| `run_beck_campaign(multi_objective, constraints)` | Deprecated notice; use CoordinatorAgent |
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

The inner-loop pipeline is implemented in `src/inner_loop.py` and executed by `OrchestratorAgent` plus topical agents. The outer optimization campaign is driven by `CoordinatorAgent`.

---

## Production Readiness Summary

### Campaign Coordination Layer

| Component | Status | Notes |
|-----------|--------|-------|
| CoordinatorAgent | **Production-ready** | Campaign loop, retry/resume policy, state persistence (schema_version 1), VISTA-UI interface |
| ExpGenerationAgent | **Production-ready** | LHS sampling, parallel flow launch, VISTA-Backend fallback |
| EvaluatorAgent | **Production-ready** | Pareto scoring, retryable-failure classification, neutronics-provenance surfacing, LLM decisions |
| VISTABackendStub | Development stub | LLM-based stand-in; `VISTAResponsesBackend` (OpenAI-compliant responses API) exists for `vista.mode: responses`; integration path in `Docs/vista-integration.md` |
| PooledAcademyFlowRunner | **Production-ready** | Campaign default; persistent stacks keep MLP state warm across cycles |
| LocalAcademyFlowRunner | **Production-ready** | Fresh-agents-per-flow launch for one-shot paths |
| GlobusComputeAcademyFlowRunner | Pooled, dry-run ready | Persistent remote stacks through Globus Compute executors; `--dry-run` probing; 8 MB result truncation |
| MCPGenesisRunner | **Functional** | Real MCP session (SSE/streamable-HTTP, `SPLASH_MCP_AUTH_TOKEN`), result-file contract, Slurm resubmission |
| RestBatchFlowRunner | Reserved | Not implemented; slot for facility REST batch APIs (OLCF S3M, NERSC SF-API) |
| OpenAPI spec | **Complete** | `apis/orchestrator.openapi.yaml` — VISTA-UI contract (spec-only; see `Docs/vista-integration.md`) |

### Inner-Loop Physics

| Component | Status | Notes |
|-----------|--------|-------|
| OrchestratorAgent | **Production-ready** | Full workflow execution engine; AST-whitelisted formula evaluation |
| DirectorAgent | Compatibility | Legacy planning/adaptive-control wrapper only |
| NeutronicsAgent | Surrogate default + SHIFT interpolation | OpenMC backend available; SHIFT table backend integrated but runs on a **synthetic** table until ORNL delivers a real one (loudly flagged, provenance recorded) |
| ChemistryAgent | Surrogate default + MLP backends integrated | CP2K labeling (local + remote Globus dispatch), MACE committee training (offline checkpoint staging, parallel members), LAMMPS/openMM MD with checkpoint-restart; awaiting first real HPC runs. VASP remains a stub (licensed, NVIDIA-only) |
| QuantumAgent | Surrogate default + MP2 delta | PySCF MP2 delta corrections integrated; quantum-features store is schema-only pending collaborator data. IBM Quantum/IonQ out of scope |
| DataAgent | Surrogate | Materials Project backend available; MSTDB database integration out of scope |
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
| `ARGONNE_API_KEY` | Argonne ALCF Inference Service key (per-call Globus token refresh also supported) |
| `ARGONNE_BASE_URL` | ALCF inference endpoint (default `https://inference.alcf.anl.gov/v1`) |
| `ARGONNE_MODEL` | Model served by the ALCF Inference Service |
| `SPLASH_LLM_TIMEOUT_S` | Per-call LLM timeout in seconds (default 120) |
| `SPLASH_LLM_RESILIENT` | Set `0` to disable the retry/backoff/failover LLM wrapper |
| `SPLASH_NEUTRONICS_BACKEND` | `surrogate` (default) or `openmc` |
| `SPLASH_NEUTRONICS_TYPE` | Neutronics backend type override (e.g. `shift`) |
| `SHIFT_TABLE_PATH` | Path to a SHIFT interpolation table (JSON or HDF5); synthetic fallback if unset |
| `SPLASH_CHEMISTRY_BACKEND` | `surrogate` (default) or `mace` |
| `SPLASH_QUANTUM_BACKEND` | `surrogate` (default) or `pyscf` |
| `SPLASH_QUANTUM_FEATURES` | Kill-switch for the quantum-features store (`off`/`false`/`0`/`no` disables) |
| `SPLASH_QUANTUM_FEATURES_PATH` | Path to a quantum-features table (JSON or HDF5); store disabled if unset |
| `SPLASH_DATA_BACKEND` | `surrogate` (default) or `mp` |
| `MP_API_KEY` | Materials Project API key |
| `SPLASH_MCP_AUTH_TOKEN` | Bearer token for the Genesis Runner MCP session |
| `SPLASH_GLOBUS_TRANSFER_REFRESH_TOKEN` | Globus Transfer refresh token (enables the cross-site artifact transfer adapter) |
| `SPLASH_GLOBUS_CLIENT_ID` | Globus Native App client UUID for the transfer adapter |
| `MACE_OFFLINE` | Forbid foundation-checkpoint downloads; require a locally staged checkpoint |
| `SPLASH_ARTIFACTS_RECOVER` | Set `1` to quarantine a corrupt artifact index and start fresh (default: raise) |

### Execution Block (`splash.yaml`)

```yaml
execution:
  backend: local            # local | globus_compute | mcp_genesis (rest_batch reserved)
  flow_timeout_s: 36000     # per-flow timeout; CLI --flow-timeout overrides
  max_flow_retries: 1       # resubmissions per failed flow (0 disables)
  retry_backoff_s: 30.0     # sleep = retry_backoff_s * 2**attempt
  retry_on_timeout: false   # per-flow timeouts are NOT retried by default
  min_successful_flows: 1   # cycle usable iff >= this many flows completed
  max_failed_cycles: 2      # consecutive retryable-failed cycles before campaign fails
```

### Quantum Features Block (`splash.yaml`)

```yaml
quantum_features:
  enabled: true             # SPLASH_QUANTUM_FEATURES env overrides
  path: null                # JSON/HDF5 table; store resolves to None until set
```

### Site Keys (`sites.<name>` in `splash.yaml` / `configs/*.yaml`)

Beyond endpoint/account/queue, each site may declare:

- `gpu_vendor` — `nvidia` | `amd` | `intel`; drives placement validation (e.g. VASP on AMD/Intel is a hard error)
- `transfer_collection` / `transfer_base_path` — Globus collection UUID and POSIX root for the cross-site artifact transfer adapter (`src/transfer.py`)
- `rest_api_url` — reserved for the future `rest_batch` execution backend
- Per-stage `dft` / `mlff` / `md` / `delta` blocks with backend-specific options

Environment endpoint overrides **merge** into configured sites rather than replacing them.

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
│   ├── director.py       # Legacy planning/adaptive-control compatibility
│   ├── orchestrator.py   # Workflow execution engine
│   ├── neutronics.py     # TBR calculations
│   ├── chemistry.py      # Tritium chemistry
│   ├── quantum.py        # Quantum corrections
│   └── data.py           # Material catalogs
├── backends/
│   ├── vista_backend.py  # VISTA-Backend stub + OpenAI-compliant responses client
│   ├── genesis_runner.py # Compatibility exports for flow_runner.py
│   ├── base.py           # Neutronics backend interface
│   ├── surrogate_backend.py
│   ├── openmc_backend.py
│   ├── shift_backend.py  # SHIFT-table neutronics backend
│   ├── shift_interp.py   # SHIFT table interpolation (JSON/HDF5)
│   ├── chemistry_base.py
│   ├── chemistry_surrogate.py
│   ├── chemistry_mace.py
│   ├── dft_base.py       # DFT labeling interface
│   ├── dft_cp2k.py       # CP2K labeling
│   ├── dft_surrogate.py  # Synthetic labels fallback
│   ├── globus_dft.py     # Remote CP2K labeling via Globus Compute (labels by value)
│   ├── mlff_base.py      # MLFF training interface
│   ├── mlff_mace.py      # MACE committee fine-tuning
│   ├── mlff_surrogate.py # Pseudo-checkpoint fallback
│   ├── md_base.py        # MD engine interface
│   ├── md_lammps.py      # LAMMPS pair_style mace
│   ├── md_openmm.py      # openMM / openmm-ml
│   ├── md_surrogate.py   # Arrhenius transport fallback
│   ├── md_analysis.py    # Engine-independent committee frame analysis
│   ├── delta_base.py     # Delta-correction interface
│   ├── quantum_mp2_delta.py  # PySCF MP2 delta corrections
│   ├── quantum_features.py   # Precomputed quantum-features store (schema-only)
│   ├── quantum_base.py
│   ├── quantum_surrogate.py
│   ├── quantum_pyscf.py
│   ├── data_base.py
│   ├── data_surrogate.py
│   └── data_mp.py
├── compute/
│   └── endpoint_config.py # SITE_ENDPOINT_CONFIGS registry + write_endpoint_config
├── flow_runner.py        # Local, pooled, Globus Compute, and MCP flow runners (+ reserved rest_batch)
├── inner_loop.py         # Shared topical-agent inner flows (beck + mlp compositions)
├── artifacts.py          # Versioned artifact store (manifests by value, payloads site-local)
├── transfer.py           # Globus Transfer adapter (cross-site artifact fallback)
├── neutronics_eval.py    # SHIFT evaluation-table cross-check
├── runtime.py            # Academy exchange/executor/placement helper
├── workflows/
│   └── runner.py         # run_coordinator_campaign() + legacy run_beck_workflow()
├── physics_model.py      # BeckPhysicsModel (surrogate physics)
├── prompts.py            # LLM system prompts
├── campaign.py           # CampaignState persistence (schema_version 1)
├── telemetry.py          # OpenTelemetry instrumentation (optional)
└── main.py               # CLI entry point

apis/
├── orchestrator.openapi.yaml  # VISTA-UI campaign API (new)
├── data.openapi.yaml
├── chemistry.openapi.yaml
└── neutronics.openapi.yaml

configs/                 # Per-site configs: perlmutter, polaris, sophia, frontier, aurora, lux, ...
scripts/hpc/             # Per-site setup scripts (install | build-notes | stage-checkpoints | config | endpoint | preflight)
tests/                   # Pytest suite (185 tests; run in CI)
campaigns/               # Saved campaign states (JSON)
Docs/                    # Documentation
├── vista-integration.md # VISTA <-> SPLASH integration sketch
└── data-requests/       # ORNL data asks (SHIFT table, eval h5, quantum features)
```

# Splash Orchestrator

**Contracts + Reference Implementation for Autonomous Scientific Workflows**

---

<em>
         
This repository provides **draft material** relevant to a SPLASH implementation that combines campaign, orchestration, and topical science agents:
* **API Contracts** — JSON Schemas for workflow composition, evaluation, and provenance, plus OpenAPI specs for each domain service (Data, Neutronics, Chemistry), enabling independent teams to develop against stable interfaces
* **Working Reference Implementation** — Academy-based multi-agent system with campaign agents (`CoordinatorAgent`, `ExpGenerationAgent`, `EvaluatorAgent`), an Orchestrator for inner workflows, topical science agents, and legacy Director planning compatibility
* **Reference Implementations for Five Execution Modes** - Simple workflow execution, LLM-generated plans, post-hoc analysis, autonomous optimization campaigns that iterate until objectives are met, and [BECK: Bridging Energy, Computation, and Knowledge](#beck)

</em>

---

## What is Splash?

**Splash** (which could be an acronym for "Self-driving Plasma Laboratory for Accelerated Scientific Hypotheses"!) is an autonomous science initiative for fusion energy research. The goal is to accelerate the design and optimization of fusion systems—particularly tritium breeding blankets—by orchestrating AI-driven workflows across multiple scientific domains.

Fusion reactors require tritium fuel, but tritium is scarce. Breeding tritium from lithium within the reactor blanket is essential for fusion viability. Optimizing blanket designs requires tightly coupled simulations spanning neutronics (neutron transport), chemistry (tritium retention and release), and materials science (structural integrity under irradiation). These domains have traditionally operated in silos with incompatible tools and data formats.

Splash changes this by providing a unified orchestration layer that coordinates heterogeneous scientific services while preserving each domain's autonomy and expertise.

## What's in This Repository?

This repository provides **two complementary components**:

### 1. API Contracts (schemas/, apis/)

Canonical interface definitions that enable independent Working Groups to develop services without tight coupling:

- **Composition schema** ([`schemas/composition.schema.json`](schemas/composition.schema.json)): How workflows are defined—steps, dependencies, parameters, and data flow
- **Evaluation schema** ([`schemas/evaluation.schema.json`](schemas/evaluation.schema.json)): How results are reported back from workflow execution
- **Provenance schema** ([`schemas/provenance.schema.json`](schemas/provenance.schema.json)): How execution is audited for reproducibility
- **OpenAPI specs** ([`apis/`](apis/)): Service-specific endpoints for [Data](apis/data.openapi.yaml), [Chemistry](apis/chemistry.openapi.yaml), and [Neutronics](apis/neutronics.openapi.yaml)

Contracts make integration failures visible at PR time, not production time.

### 2. Reference Implementation (src/)

A working orchestration system built on [Academy](https://github.com/agents4science/academy), demonstrating:

- **Campaign coordination layer** ([`src/agents/coordinator.py`](src/agents/coordinator.py), [`exp_generation.py`](src/agents/exp_generation.py), [`evaluator.py`](src/agents/evaluator.py)): Three new agents drive the outer optimization loop—Coordinator manages campaign state, ExpGeneration selects parameters and launches parallel inner-loop flows, Evaluator scores results and decides when to converge
- **Multi-agent coordination** ([`src/agents/orchestrator.py`](src/agents/orchestrator.py)): Orchestrator dispatches to domain services ([`data.py`](src/agents/data.py), [`neutronics.py`](src/agents/neutronics.py), [`chemistry.py`](src/agents/chemistry.py), [`quantum.py`](src/agents/quantum.py))
- **LLM-powered intelligence** ([`src/agents/evaluator.py`](src/agents/evaluator.py), [`src/agents/exp_generation.py`](src/agents/exp_generation.py)): Evaluator owns scoring, Pareto/frontier updates, analysis summaries, and continue/converge/fail decisions; ExpGeneration owns parameter suggestions and flow submission
- **Campaign management** ([`src/campaign.py`](src/campaign.py)): Iterative experiments with state persistence
- **Configurable backends** ([`src/backends/`](src/backends/), [`src/flow_runner.py`](src/flow_runner.py)): Pluggable physics engines stay separate from execution backends; candidate flows can run locally, through Academy on Globus Compute, or through Genesis Runner MCP/Slurm

The reference implementation includes both surrogate physics models (fast, deterministic) and interfaces to production simulation codes for HPC deployment.

## Vision

The patterns explored here—schema-driven composition, explicit provenance, LLM-guided optimization—are applicable beyond fusion to any domain requiring coordinated autonomous experimentation. This work contributes to the broader vision of autonomous discovery where AI agents propose hypotheses, design experiments, execute simulations, and iterate—with minimal human intervention but full auditability.

## Repository Structure

```
.
├── README.md
├── CONTRIBUTING.md
├── schemas/
│   ├── composition.schema.json      # Workflow composition format
│   ├── evaluation.schema.json       # Evaluation bundle format
│   └── provenance.schema.json       # Provenance tracking format
├── apis/
│   ├── orchestrator.openapi.yaml    # Campaign API for VISTA-UI (new)
│   ├── data.openapi.yaml            # Data service API (owned by Data WG)
│   ├── chemistry.openapi.yaml       # Chemistry service API (owned by Chemistry WG)
│   └── neutronics.openapi.yaml      # Neutronics service API (owned by Neutronics WG)
├── src/
│   ├── agents/                      # Academy agent implementations
│   │   ├── coordinator.py           # Outer campaign loop (new)
│   │   ├── exp_generation.py        # Parameter generation + parallel flow launch (new)
│   │   ├── evaluator.py             # Result scoring + LLM decision (new)
│   │   ├── orchestrator.py          # Workflow orchestration hub (inner loop)
│   │   ├── director.py              # Legacy planning/adaptive-control compatibility
│   │   ├── data.py                  # Data WG service
│   │   ├── neutronics.py            # Neutronics WG service
│   │   ├── chemistry.py             # Chemistry WG service
│   │   └── quantum.py               # Quantum WG service
│   ├── backends/                    # Pluggable physics backends
│   │   ├── vista_backend.py         # VISTA-Backend stub + OpenAI-compliant responses client
│   │   ├── genesis_runner.py        # Compatibility exports for flow_runner.py
│   │   ├── base.py                  # Neutronics backend interface
│   │   ├── surrogate_backend.py     # BeckPhysicsModel wrapper
│   │   ├── openmc_backend.py        # OpenMC Monte Carlo
│   │   ├── shift_backend.py         # SHIFT-table neutronics backend
│   │   ├── shift_interp.py          # SHIFT table interpolation (JSON/HDF5)
│   │   ├── chemistry_base.py        # Chemistry backend interface
│   │   ├── chemistry_surrogate.py   # Chemistry surrogate
│   │   ├── chemistry_mace.py        # MACE neural network potential
│   │   ├── dft_base.py / dft_cp2k.py / dft_surrogate.py       # DFT labeling (CP2K + fallback)
│   │   ├── globus_dft.py            # Remote CP2K labeling via Globus Compute
│   │   ├── mlff_base.py / mlff_mace.py / mlff_surrogate.py    # MLFF committee training (MACE + fallback)
│   │   ├── md_base.py / md_lammps.py / md_openmm.py / md_surrogate.py  # MD transport engines
│   │   ├── md_analysis.py           # Engine-independent committee frame analysis
│   │   ├── delta_base.py / quantum_mp2_delta.py               # Delta-learning corrections (PySCF MP2 + fallback)
│   │   ├── quantum_features.py      # Precomputed quantum-features store (schema-only)
│   │   ├── quantum_base.py          # Quantum backend interface
│   │   ├── quantum_surrogate.py     # Quantum surrogate
│   │   ├── quantum_pyscf.py         # PySCF CCSD(T)
│   │   ├── data_base.py             # Data backend interface
│   │   ├── data_surrogate.py        # In-memory material catalog
│   │   └── data_mp.py               # Materials Project API
│   ├── workflows/                   # Workflow execution
│   │   └── runner.py                # run_coordinator_campaign() + legacy run_beck_workflow()
│   ├── flow_runner.py               # Local, pooled, Globus Compute, and MCP flow runners
│   ├── inner_loop.py                 # Shared topical-agent inner flows (beck + mlp compositions)
│   ├── artifacts.py                  # Versioned artifact store (manifests by value, payloads site-local)
│   ├── transfer.py                   # Globus Transfer adapter for cross-site artifact fallback
│   ├── neutronics_eval.py            # SHIFT evaluation-table cross-check
│   ├── runtime.py                    # Academy exchange/executor/placement factory
│   ├── physics_model.py             # BeckPhysicsModel (surrogate physics)
│   ├── prompts.py                   # LLM system prompts
│   ├── campaign.py                  # Campaign state persistence
│   ├── telemetry.py                 # OpenTelemetry instrumentation (optional)
│   └── main.py                      # CLI entry point
├── configs/                         # Per-site configs (perlmutter, polaris, sophia, frontier, aurora, lux, ...)
├── scripts/hpc/                     # Per-site setup scripts (install | config | endpoint | preflight ...)
├── tests/                           # Pytest suite (185 tests; run in CI)
├── examples/
│   ├── golden/                      # Canonical valid compositions
│   ├── mlp/                         # MLP campaign configs (e.g. campaign-flibe.yaml)
│   └── sample-output/               # Example CLI output
├── docker-compose.yml               # Jaeger for trace visualization
├── Docs/
│   ├── architecture.md              # System architecture documentation
│   ├── beck-physics-model.md        # Physics model documentation
│   ├── beck-workflow-diagram.png    # Beck workflow visualization
│   ├── vista-integration.md         # VISTA <-> SPLASH integration sketch
│   ├── data-requests/               # ORNL data asks (SHIFT tables, eval h5, quantum features)
│   └── ...                          # Additional documentation
└── campaigns/                       # Saved campaign states (JSON)
```

## Quick Start

```bash
# Clone and install
git clone https://github.com/agents4science/tritium-splash-orchestrator.git
cd tritium-splash-orchestrator
pip install -e .

# Run BECK cyclic tritium optimization (the main demonstration)
python -m src.main --beck --max-cycles 5
```

<a id="beck"></a>

## BECK: Bridging Energy, Computation, and Knowledge

**BECK** (**B**ridging **E**nergy, **C**omputation, and **K**nowledge) is the primary demonstration of Splash—a sophisticated multi-stage optimization loop for tritium breeding. It coordinates four scientific domains (Neutronics, Chemistry, Quantum, Additive optimization) across two architectural layers:

**Campaign coordination layer**: A `CoordinatorAgent` receives a search space and objectives, calls `ExpGenerationAgent` to select the next batch of parameter points (via VISTA-Backend or LLM sampling), launches parallel candidate flows through the configured flow runner, and calls `EvaluatorAgent` to score results and decide whether to continue or converge.

**Inner loop**: Each candidate flow launches `OrchestratorAgent` plus the topical agents (`DataAgent`, `NeutronicsAgent`, `ChemistryAgent`, `QuantumAgent`) and executes the Beck physics pipeline for a single parameter set. `DirectorAgent` is retained only for legacy planning/adaptive-control compatibility.

![Beck Workflow Diagram](Docs/beck-workflow-diagram.png)

```bash
# Run with default settings (surrogate physics, mock LLM)
python -m src.main --beck --max-cycles 5
```

**What happens**: The coordinator requests parameter sets from VISTA-Backend (or falls back to LLM sampling), launches them in parallel through `FlowRunnerClient`, collects raw results including failures, and passes the full batch to the evaluator. The evaluator validates results, scores objectives, updates the Pareto front, and uses an LLM to decide whether to continue, converge, or fail.

### Key CLI Flags

| Flag | Description |
|------|-------------|
| `--beck` | Run the cyclic optimization campaign (the main demonstration) |
| `--max-cycles N` | Maximum campaign cycles (default 10) |
| `--parallel N` / `-j N` | Parallel candidate flows per cycle |
| `--inner-composition {beck,mlp}` | Inner-loop composition: `beck` (heuristic surrogate flow) or `mlp` (collaborator-code pipeline: CP2K labels, MACE fine-tuning with active learning, LAMMPS/openMM MD, SHIFT-table neutronics) |
| `--campaign-config FILE` | JSON/YAML campaign config submitted by the scientist (search space, objectives, constraints, composition, preset, max_cycles, parallel) — typically derived from VISTA exploration, e.g. `examples/mlp/campaign-flibe.yaml` |
| `--flow-timeout SECONDS` | Per-flow timeout; overrides campaign-config and `execution.flow_timeout_s` (defaults: 36000 for `mlp`, 3600 for `beck`) |
| `--resume PATH` | Resume a saved campaign state file — continues the **same** campaign id, history, and Pareto front, appending new cycles to the same campaign JSON |
| `--dry-run` | Validate remote execution config, report agent placement, and probe endpoints without launching agents or submitting jobs |
| `--check-sites` | Probe HPC sites at startup for availability |
| `--preset {default,AL}` | Search-space preset (`AL` = Atomic Landscape, variable FLiBe composition) |

Precedence for shared settings: explicit CLI value > campaign-config value > `splash.yaml` config > built-in default.

### Using a Real LLM

By default, Splash uses a mock LLM that returns "continue" decisions. To enable intelligent optimization, set an API key:

```bash
# OpenAI (GPT-4 recommended for best results)
export OPENAI_API_KEY=sk-...
export OPENAI_MODEL=gpt-4          # or gpt-4o-mini for lower cost
python -m src.main --beck --max-cycles 5

# Anthropic
export ANTHROPIC_API_KEY=sk-ant-...
python -m src.main --beck --max-cycles 5
```

### Using Real Physics Backends

For production-quality results, enable real simulation backends:

```bash
# MACE neural network chemistry (95% DFT accuracy)
export SPLASH_CHEMISTRY_BACKEND=mace

# Materials Project data (real computed properties)
export SPLASH_DATA_BACKEND=mp
export MP_API_KEY=...  # from materialsproject.org

# PySCF quantum corrections (CCSD(T))
export SPLASH_QUANTUM_BACKEND=pyscf

# Full production run
python -m src.main --beck --max-cycles 5
```

See [Configurable Physics Backends](#configurable-physics-backends) for details on each backend.

**Documentation**:
- **[Beck Workflow Narrative](Docs/beck-workflow-narrative.md)**: Detailed explanation of each stage
- **[Beck Physics Model](Docs/beck-physics-model.md)**: Surrogate model documentation
- **[Example Campaign Report](examples/sample-output/beck-campaign-report.md)**: Full run with LLM reasoning
- **[Backend Comparison Report](BACKEND_COMPARISON_REPORT.md)**: Comparison of MACE, PySCF, Materials Project backends and GPT-4 vs GPT-4o-mini

### Potential Next Steps

The current implementation is a working prototype. Key areas for development:

**Scientific Validation**
- Get domain expert review (Beck, others) of the physics model and optimization logic
- Validate that surrogate model behavior aligns with real physics
- Review LLM prompts for scientific accuracy and appropriate domain context

**HPC Integration**
- Site configs and setup scripts now cover six sites (Perlmutter, Polaris, Sophia, Frontier, Aurora, Lux) — first real runs per site remain to be executed (see [HPC Site Configurations](#hpc-site-configurations))
- Enable LBNL and OLCF to run components as part of multi-site demo
- The Argonne ALCF Inference Service (`https://inference.alcf.anl.gov/v1`) is wired as an LLM provider with per-call token refresh; OpenAI/Anthropic remain alternatives

**Architecture**
- ~~Implement `MCPGenesisRunner` MCP session initialization~~ — done: real MCP session (SSE/streamable-HTTP), result-file contract, and Slurm resubmission are in place
- VISTA integration: `VISTAResponsesBackend` (OpenAI-compliant responses API) exists; the concrete integration path against VISTA's actual code is sketched in [Docs/vista-integration.md](Docs/vista-integration.md)
- Align data sources and codes with broader Splash project components (real SHIFT tables and quantum-features data are pending ORNL delivery — see [Docs/data-requests/](Docs/data-requests/))

**Testing**
- Validate physics outputs against known benchmarks
- A 185-test pytest suite (`tests/`, run in CI) covers the MLP DAG, artifact store, backend fallbacks, SHIFT interpolation, and campaign spine; scientific-correctness benchmarks are still open

---

## Other Execution Modes

Splash also supports simpler execution modes for development and exploration.

### Simple Workflow

Run a single workflow without optimization:

```bash
python -m src.main
python -m src.main --param temperature_kelvin=850
```

### LLM Planning

Let an LLM design a workflow from a natural language objective:

```bash
python -m src.main --plan "maximize TBR for Li4SiO4 blanket"
```

### Execution with Analysis

Run a workflow and have an LLM interpret results:

```bash
python -m src.main --analyze
```

### Generic Campaign

Run an autonomous optimization loop for any objective:

```bash
python -m src.main --campaign "achieve TBR > 1.1" --max-iterations 5
```

See [examples/sample-output/](examples/sample-output/) for sample outputs from each mode.

## Configurable Physics Backends

Splash uses a pluggable backend architecture that allows the same workflow code to run with either **surrogate physics** (fast, for development) or **real simulation codes** (accurate, for production/HPC).

### Available Backends

| Agent | Surrogate (Default) | Production Backend | Environment Variable |
|-------|--------------------|--------------------|---------------------|
| **Neutronics** | BeckPhysicsModel | OpenMC (Monte Carlo) | `SPLASH_NEUTRONICS_BACKEND` |
| **Chemistry** | BeckPhysicsModel | MACE (Neural Network Potential) | `SPLASH_CHEMISTRY_BACKEND` |
| **Quantum** | BeckPhysicsModel | PySCF (CCSD(T)) | `SPLASH_QUANTUM_BACKEND` |
| **Data** | In-memory catalog | Materials Project API | `SPLASH_DATA_BACKEND` |

### Local Development (Default)

By default, all agents use fast surrogate backends with the BeckPhysicsModel:

```bash
# Uses surrogate backends (instant, deterministic)
python -m src.main --beck --max-cycles 5
```

### HPC/Production Mode

For production runs on HPC systems like Polaris at Argonne, enable real simulation codes:

```bash
# Configure all backends for production
export SPLASH_NEUTRONICS_BACKEND=openmc
export SPLASH_CHEMISTRY_BACKEND=mace
export SPLASH_QUANTUM_BACKEND=pyscf
export SPLASH_DATA_BACKEND=mp

# Additional configuration
export OPENMC_CROSS_SECTIONS=/path/to/cross_sections.xml
export MACE_MODEL_PATH=/path/to/mace_model.pt
export MP_API_KEY=your_materials_project_api_key

# Run with real physics
python -m src.main --beck --max-cycles 5
```

### Installing Backend Dependencies

Each backend has optional dependencies:

```bash
# Neutronics (OpenMC Monte Carlo)
pip install .[openmc]

# Chemistry (MACE neural network potential)
pip install .[chemistry]

# Quantum (PySCF coupled-cluster)
pip install .[quantum]

# Data (Materials Project API)
pip install .[data]

# All production backends
pip install .[openmc,chemistry,quantum,data]
```

### Backend Details

**Neutronics (OpenMC)**
- Real Monte Carlo neutron transport simulation
- Computes TBR from (n,Xt) tritium production tallies
- Requires local heating data (MT=901) for each blanket nuclide in use.
  The [OpenMC ENDF/B-VIII.0 library](https://openmc.org/data/) includes
  these data for FLiBe. The full download is several GB.
- Runs in ThreadPoolExecutor for async compatibility

The local backend and Globus worker keep the requested FLiBe temperature
and use OpenMC's [statistical interpolation](https://docs.openmc.org/en/stable/methods/cross_sections.html#temperature-treatment)
between adjacent cross-section tables. For example, at 850 K the standard
ENDF/B-VIII.0 library supplies the 600 K and 900 K tables. On each machine
running OpenMC, point `OPENMC_CROSS_SECTIONS` to a `cross_sections.xml`
whose data cover the campaign temperature range for each blanket nuclide.

OpenMC already [normalizes tallies per source particle](https://docs.openmc.org/en/stable/usersguide/tallies.html#normalization-of-tally-results).
The local and Globus backends use two dimensionless scores.

- `neutron_leakage` is the net outward neutron current through the outer
  vacuum surface per source neutron.
- `heat_transport_efficiency` keeps its historical field name. It measures
  blanket energy deposition per source neutron divided by that neutron's
  initial energy, both in eV. The local model uses the specified energy.
  The Globus worker simulates a fixed 14.1 MeV source.

Both scores can exceed one because reactions can produce additional
neutrons or release energy. The neutron-only model uses
[`heating-local`](https://docs.openmc.org/en/stable/methods/energy_deposition.html),
which counts secondary photon energy where the photons originate. This can
overestimate deposition in thin blankets where photons escape. The score
does not measure how much heat a coolant can extract.

In a local comparison with coupled neutron and photon transport, the
neutron-only estimate was about 7% higher for a 10 cm blanket and 1%
higher for a 50 cm blanket. These differences apply to that example
only. Each run used OpenMC 0.16.0, ENDF/B-VIII.0, 30,000 source neutrons
at 14.1 MeV, and a spherical FLiBe blanket at 900 K with a 100 cm inner
radius and 30% Li-6 enrichment.

Start a fresh campaign when switching from the old OpenMC normalization.
Previously saved heat and leakage scores are on a different scale.

**Chemistry (MACE)**
- Multi-Atomic Cluster Expansion neural network potential
- Arrhenius kinetics for Be + TF → T2 + BeF2 reaction
- Boltzmann equilibrium for tritium species distribution
- Falls back to reference DFT values if model not available

**Quantum (PySCF)**
- CCSD(T) "gold standard" quantum chemistry
- Computes correlation energy corrections to DFT binding energies
- More accurate than current NISQ quantum computers for these system sizes
- Provides corrections that weaken T-F bonds → favors T2 production

**Data (Materials Project)**
- Access to ~150,000 computed material properties
- Phase diagram data from DFT thermodynamics
- Requires free API key from materialsproject.org

### Automatic Fallback

If a production backend is requested but not available (missing dependencies or configuration), Splash automatically falls back to the surrogate with a warning:

```
[Backend] WARNING: OpenMC not available, falling back to surrogate
[Backend] Using surrogate neutronics backend
```

## MLP Inner Composition (Collaborator Codes)

`--inner-composition mlp` (or `workflow.composition: mlp`) replaces the Beck heuristics with the production physics pipeline: CP2K DFT labeling → MACE committee fine-tuning → LAMMPS/openMM tritium-transport MD → committee-uncertainty active-learning selection, plus SHIFT-table neutronics and an optional MP2 delta-correction step. Every real code has a loudly-marked surrogate fallback (`stub: true` in results) so the full loop runs anywhere:

| Stage | Real backend | Surrogate fallback | Config key |
|-------|--------------|--------------------|------------|
| DFT labeling | CP2K (`dft_cp2k.py`, local or remote via `globus_dft.py`) | Synthetic labels | `backends.dft` |
| MLFF training | MACE committee fine-tune (`mlff_mace.py`) | Pseudo-checkpoints | `backends.mlff` |
| MD transport | LAMMPS `pair_style mace` / openMM (`md_lammps.py`, `md_openmm.py`) | Arrhenius transport | `backends.md` |
| Delta corrections | PySCF MP2 (`quantum_mp2_delta.py`) | Gaussian corrections | `backends.delta` |
| Neutronics | SHIFT table interpolation (`shift_interp.py`, JSON/HDF5 via `SHIFT_TABLE_PATH`) | Beck-derived synthetic table | `neutronics.type: shift` |

Notes:

- **Neutronics provenance is surfaced, not hidden**: when the synthetic SHIFT table is in use, the evaluator prints a per-cycle SYNTHETIC warning and records `neutronics_provenance` in each evaluation and in the campaign JSON. An independent cross-check against a SHIFT evaluation table lives in `src/neutronics_eval.py` (see `neutronics-eval/`). Real tables are pending ORNL delivery ([Docs/data-requests/](Docs/data-requests/)).
- **Quantum-features store** (`src/backends/quantum_features.py`): a schema-only slot for precomputed quantum features (T2-fraction corrections, JSON/HDF5). No data ships with the repo — the store resolves to disabled until the Quantum WG delivers a table ([Docs/data-requests/quantum-features-request.md](Docs/data-requests/quantum-features-request.md)). Purely informational; never affects scoring.
- **Artifact contract** (`src/artifacts.py`): manifests travel by value; large payloads (checkpoints, trajectories) stay site-local, so MLFF training and MD must be co-located. `src/transfer.py` provides an optional Globus Transfer fallback for cross-site resolution.

See [Docs/architecture.md](Docs/architecture.md#mlp-inner-composition-collaborator-codes) for the full step table and active-learning loop description.

## Execution Backends (Flow Runners)

Candidate inner flows are launched through a `FlowRunnerClient` selected by `execution.backend`:

| Runner | Backend key | Status | Notes |
|--------|-------------|--------|-------|
| `PooledAcademyFlowRunner` | `local` (default) | Ready | N persistent topical-agent stacks reused across cycles; keeps MLFF models and artifact-store state warm for the active-learning loop |
| `LocalAcademyFlowRunner` | `local` (one-shot paths) | Ready | Fresh agents per flow |
| `GlobusComputeAcademyFlowRunner` | `globus_compute` | Ready (pooled) | Persistent stacks on Globus Compute endpoints; supports `--dry-run` endpoint probing and 8 MB result-size truncation |
| `MCPGenesisRunner` | `mcp_genesis` | Functional | Real MCP session (SSE/streamable-HTTP, `SPLASH_MCP_AUTH_TOKEN`); whole-flow Slurm jobs with a result-file contract (`--result-json`, stdout last-line fallback) and automatic resubmission |
| `RestBatchFlowRunner` | `rest_batch` | Reserved | Not yet implemented — will target facility REST batch APIs (OLCF S3M, NERSC SF-API) |

## HPC Site Configurations

Per-site configs live in `configs/` and matching setup scripts in `scripts/hpc/`:

| Site | Facility | Config | Setup script | Notes |
|------|----------|--------|--------------|-------|
| Perlmutter | NERSC | `configs/perlmutter.yaml` | `setup_perlmutter.sh` | NVIDIA; CUDA builds |
| Polaris | ALCF | `configs/polaris.yaml` | `setup_polaris.sh` | NVIDIA |
| Sophia | ALCF | `configs/sophia.yaml` | `setup_sophia.sh` | NVIDIA; also hosts the Redis-distributed demo |
| Frontier | OLCF | `configs/frontier.yaml` | `setup_frontier.sh` | AMD (ROCm); user-managed endpoint |
| Aurora | ALCF | `configs/aurora.yaml` | `setup_aurora.sh` | Intel; GPU (xpu) attempt is experimental — falls back to CPU |
| Lux | OLCF | `configs/lux.yaml` | `setup_lux.sh` | Env-gated pending OLCF user docs |

Each setup script supports `install | build-notes | stage-checkpoints | config | endpoint | preflight` subcommands. All site configs declare `gpu_vendor` and per-stage `dft`/`mlff`/`md`/`delta` blocks; `validate_config` fail-fasts on invalid placements (e.g. VASP on an AMD/Intel site, remote MLFF/MD without a chemistry placement, MLFF/MD not co-located). Frontier/Aurora/Lux configs reference environment variables (endpoint UUIDs, accounts) and fail loudly until those are exported.

## Distributed Execution

Splash supports distributed execution where agents run on different machines and communicate via a shared message exchange. This enables:

- **Physics agents on HPC**: Run compute-intensive neutronics, chemistry, and quantum agents on HPC systems with GPU access
- **Campaign agents locally**: Keep coordination, parameter generation, and evaluation on your workstation for easy debugging and API access
- **Scalable architecture**: Add more physics agents or run on multiple HPC systems

### Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────────┐
│                           Redis Exchange                                 │
│                    (Message broker on HPC login node)                    │
│                         localhost:6379                                   │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │
        ┌───────────────────────┼───────────────────────┐
        │                       │                       │
        ▼                       ▼                       ▼
┌───────────────┐      ┌───────────────┐      ┌───────────────┐
│    Runner     │      │    Worker     │      │    Worker     │
│  (Terminal 1) │      │  (Terminal 2) │      │   (Optional)  │
├───────────────┤      ├───────────────┤      ├───────────────┤
│ • Coordinator │      │ • Neutronics  │      │ • More agents │
│ • ExpGen/Eval │      │ • Chemistry   │      │   on other    │
│ • Orchestrator│      │ • Quantum     │      │   nodes       │
│ • Data        │      │               │      │               │
└───────────────┘      └───────────────┘      └───────────────┘
     Local                  HPC                    HPC
```

**Key Concepts:**

1. **Exchange**: A Redis server that all agents connect to for message passing. Agents don't communicate directly—they send messages through the exchange.

2. **Runner**: Starts the campaign and orchestration agents (`CoordinatorAgent`, `ExpGenerationAgent`, `EvaluatorAgent`, `OrchestratorAgent`, `DataAgent`) and initiates workflows. The evaluator uses LLM support for analysis and continuation decisions when a real provider is configured.

3. **Worker**: Starts "compute" agents (Neutronics, Chemistry, Quantum) that perform physics calculations. These can run on HPC nodes with access to GPUs and simulation codes.

4. **Handle Passing**: When the worker starts, it connects to the exchange and registers its agents with the orchestrator by passing their handles. This allows the orchestrator to dispatch work to remote agents.

### Running Distributed on Sophia (ALCF)

**Prerequisites:**
- SSH access to Sophia login node
- OpenAI, Anthropic, or Argonne credentials for evaluator and parameter-generation LLM calls, unless using the mock provider

**Step 1: Start Redis on the login node**

```bash
ssh sophia.alcf.anl.gov
cd /path/to/tritium-splash-orchestrator

# Start Redis and generate config
./scripts/hpc/setup_sophia.sh start
```

**Step 2: Run in two terminals (same login node)**

```bash
# Terminal 1 - Start the Runner (campaign + orchestration + data agents)
export SPLASH_CONFIG=configs/distributed.yaml
export OPENAI_API_KEY="sk-..."
python -m src.distributed_main --beck

# Terminal 2 - Start the Worker (Neutronics + Chemistry + Quantum)
export SPLASH_CONFIG=configs/distributed.yaml
python -m src.distributed.worker --agents neutronics,chemistry,quantum
```

**Or use the convenience script:**

```bash
export OPENAI_API_KEY="sk-..."
./scripts/hpc/setup_sophia.sh run
```

### Configuration

The distributed config (`configs/distributed.yaml`) specifies:

```yaml
# Where agents run as processes
agents:
  coordinator: local      # Runs in the Runner process
  exp_generation: local   # Runs in the Runner process
  evaluator: local        # Runs in the Runner process
  orchestrator: local     # Runs in the Runner process
  data: local             # Runs in the Runner process
  neutronics: sophia      # Runs in the Worker process on HPC
  chemistry: sophia       # Runs in the Worker process on HPC
  quantum: sophia         # Runs in the Worker process on HPC

# Message exchange (all agents connect here)
exchange:
  type: redis
  host: localhost      # Use localhost when on same node
  port: 6379
```

### Startup Sequence

Understanding the startup order helps with debugging:

1. **Redis starts** - The message exchange must be running first
2. **Runner starts** - Launches campaign, Orchestrator, and Data agents
3. **Runner registers Orchestrator** - Stores orchestrator's ID in Redis so workers can find it
4. **Runner waits** - "Waiting for remote agents to register..."
5. **Worker starts** - Launches Neutronics, Chemistry, Quantum agents
6. **Worker finds Orchestrator** - Looks up orchestrator ID in Redis
7. **Worker registers agents** - Calls `orchestrator.register_service()` for each physics agent
8. **Runner proceeds** - All agents registered, workflow begins

### Troubleshooting

**"Waiting for remote agents" hangs forever**
- Check that Worker is running and connected to same Redis
- Verify config uses same `exchange.host` and `exchange.port`
- Clear stale keys: `./scripts/hpc/setup_sophia.sh clean`

**Academy+Redis hangs with full hostname**
- Use `localhost` instead of `sophia-login-01.pub.alcf.anl.gov`
- This is a known DNS/routing issue on some HPC systems

**"Mailbox terminated" error**
- Stale orchestrator registration from a previous run
- Fix: `redis-cli DEL splash.orchestrator`

**OpenAI API errors not serializing**
- Ensure `OPENAI_API_KEY` is set in the Runner terminal
- API errors can't be pickled over Redis, causing cryptic failures

### Cross-Node Execution

To run workers on different nodes (e.g., compute nodes), you need the full hostname:

```bash
# Generate config with full hostname
SPLASH_USE_HOSTNAME=1 ./scripts/hpc/setup_sophia.sh config

# Then start Redis, Runner, and Workers on their respective nodes
```

Note: Cross-node requires Redis to be accessible from all nodes (firewall/network configuration).

### Viewing Campaign Reports

After running a campaign, use the report generator to view results:

```bash
# Basic report of latest campaign
python -m src.report

# With execution timeline (agents, stages, LLM calls)
python -m src.report -t

# With full LLM prompts and responses
python -m src.report -l

# All details
python -m src.report -a

# Specific campaign by ID
python -m src.report 9bc1d6ec

# Save to file
python -m src.report -o report.txt
```

The report shows:
- Campaign summary and status
- Optimization progress table (parameters and results per cycle)
- Best result with all outputs
- Tritium species distribution visualization
- Pareto front of non-dominated solutions
- Execution trace summary (LLM calls, agent actions, timing)
- Full LLM prompts/responses (with `-l` flag)

### LLM Provider Selection

Splash auto-selects an LLM provider based on available API keys:

1. **OpenAI** (if `OPENAI_API_KEY` is set)
2. **Anthropic** (if `ANTHROPIC_API_KEY` is set)
3. **Argonne ALCF Inference Service** (if `ARGONNE_API_KEY` or Globus tokens available; endpoint `https://inference.alcf.anl.gov/v1`, overridable via `ARGONNE_BASE_URL`/`ARGONNE_MODEL`)
4. **Mock** (fallback for testing without API access)

Providers are wrapped in a resilient chain with per-call timeout, retry/backoff, and failover to the next available provider (`SPLASH_LLM_TIMEOUT_S` tunes the timeout; `SPLASH_LLM_RESILIENT=0` disables the wrapper).

## Observability (OpenTelemetry)

Splash includes optional OpenTelemetry instrumentation for tracing agent interactions. When enabled, you can visualize the full call hierarchy—campaigns, iterations, workflows, and individual agent calls—in tools like Jaeger.

### Quick Start

```bash
# Install telemetry dependencies
pip install .[telemetry]

# Start Jaeger
docker compose up -d
# View traces at http://localhost:16686

# Run with tracing enabled
python -m src.main --telemetry
```

### Enabling Telemetry

Telemetry is **disabled by default**. Enable it via:

- **CLI flag**: `python -m src.main --telemetry`
- **Environment variable**: `SPLASH_TELEMETRY=true python -m src.main`

Configure the collector endpoint (default `localhost:4317`):
- **CLI**: `--otel-endpoint http://collector:4317`
- **Environment**: `OTEL_EXPORTER_OTLP_ENDPOINT=http://collector:4317`

### What You'll See

Traces show the full execution hierarchy:

```
campaign.achieve TBR > 1.1
├── campaign.iteration.1
│   ├── orchestrator.execute_composition
│   │   ├── neutronics.create_geometry
│   │   ├── neutronics.run_transport
│   │   └── chemistry.analyze_retention
│   └── director.analyze_results
├── campaign.iteration.2
│   └── ...
└── campaign.iteration.3
    └── ...
```

Each span includes relevant attributes (iteration number, TBR values, parameters) for debugging and performance analysis.

### Graceful Fallback

If OpenTelemetry packages aren't installed, Splash runs normally with a warning message—no code changes required.

## Schema Validation

```bash
# Validate a composition against schema (requires ajv-cli)
npx ajv validate -s schemas/composition.schema.json -d your-composition.json

# Validate the golden example
npx ajv validate -s schemas/composition.schema.json -d examples/golden/tritium-breeding-workflow.json
```

## Working Groups

| WG | Domain | Responsibilities |
|----|--------|------------------|
| **Orchestrator** | System integration | Workflow execution, dependency resolution, provenance tracking, cross-WG coordination |
| **Data** | Data curation | Historical experimental data, material property catalogs, phase diagrams, queryable models |
| **Neutronics** | Nuclear physics | Neutron transport (Monte Carlo), criticality calculations, tritium production rates, radiation dose |
| **Chemistry** | Molecular science | Tritium retention/release modeling, diffusion coefficients, chemical reaction kinetics |
| **Materials** | Structural engineering | Irradiation damage, thermal-mechanical stress, lifetime predictions |

Each WG operates autonomously but commits to the shared contract. The Orchestrator WG has no special authority over domain science—only over integration concerns.

## Example Workflow

The [golden example](examples/golden/tritium-breeding-workflow.json) demonstrates a Tritium Breeding Ratio (TBR) analysis:

```
┌─────────────────┐
│ Define Blanket  │  (Neutronics WG)
│    Geometry     │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│  Run Neutron    │  (Neutronics WG)
│   Transport     │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│ Analyze Tritium │  (Chemistry WG)
│   Retention     │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│  Calculate TBR  │  (Orchestrator)
│   & Aggregate   │
└─────────────────┘
```

This workflow crosses WG boundaries seamlessly because all services speak the same contract language.

## Getting Involved

1. **Propose a Schema Change**: Open an issue describing your use case, then submit a PR per [CONTRIBUTING.md](CONTRIBUTING.md)
2. **Add a New Service**: Implement the contract in `orchestrator_api_contract.md`, add your OpenAPI spec to `apis/`, and submit for review


## Documentation

- **[Architecture](Docs/architecture.md)**: System architecture, agent components, methods, and production vs surrogate implementations
- [Campaign architecture diagram](Docs/splash-architecture-diagram.pdf) and [figure generator](Docs/splash-architecture-diagram.py)
- [Two-site Beck demo](examples/splash_demo/README.md) with remote Academy agents, a resource watchdog and surrogate physics
- [SPLASH extension points](Docs/extension-points.md) covers available interfaces, reserved settings and site examples
- **[Beck Workflow Narrative](Docs/beck-workflow-narrative.md)**: Detailed explanation of each stage in the BECK cyclic optimization workflow
- **[Beck Physics Model](Docs/beck-physics-model.md)**: Detailed documentation of the surrogate physics model
- **[Backend Comparison Report](BACKEND_COMPARISON_REPORT.md)**: Historical comparison of physics backends and LLM evaluation paths with results
- **[Example Campaign Report](examples/sample-output/beck-campaign-report.md)**: Generated via `python -m src.report -a`
- **[HPC Deployment Plan](Docs/HPC_DEPLOYMENT_PLAN.md)**: 4-week implementation plan for production deployment (with dated status updates)
- **[VISTA Integration Sketch](Docs/vista-integration.md)**: The subprocess-skill contract VISTA relies on today and the candidate future integration seams
- **[Data Requests](Docs/data-requests/)**: Concrete asks to ORNL collaborators (SHIFT interpolation table, SHIFT evaluation h5, quantum-features table)
- **[Governance](Docs/GOVERNANCE.md)**: Schema ownership, change processes, and versioning

## Acknowledgments

Splash is a collaborative effort across Oak Ridge National Laboratory, Argonne National Laboratory, Lawrence Berkeley National Laboratory, and partner institutions, supported by the U.S. Department of Energy.

## Contact

For questions, contact the Orchestrator WG lead.

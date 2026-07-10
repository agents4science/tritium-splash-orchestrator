# 4-Week Plan: Splash HPC Deployment

## Current State

- Working prototype with surrogate physics models (BeckPhysicsModel) and real backend stubs (OpenMC, MACE, PySCF, Materials Project)
- Two-layer Academy multi-agent architecture:
  - **Campaign coordination layer**: `CoordinatorAgent`, `ExpGenerationAgent`, `EvaluatorAgent` — drives the outer optimization loop, selects parameters, evaluates results, manages Pareto front
  - **Inner loop**: `OrchestratorAgent` plus topical agents (Data, Neutronics, Chemistry, Quantum) — executes the Beck physics pipeline per parameter set
- LLM-powered decisions are concentrated in `EvaluatorAgent` (continue/converge/fail and analysis summaries) and `ExpGenerationAgent` (parameter selection via VISTA-Backend fallback)
- `FlowRunnerClient` selects local Academy execution, Academy on Globus Compute, or `MCPGenesisRunner` whole-flow jobs
- Campaign REST API spec for VISTA-UI in `apis/orchestrator.openapi.yaml`
- JSON Schema contracts defining inner-loop service interfaces

## Target State

- Production system running real simulations on HPC (Frontier, ALCF)
- Real data services connected to ORNL molten salt databases
- End-to-end demo: autonomous TBR optimization with real physics

---

## Week 1: Interface Contracts & Environment Setup

### Goal

Lock down APIs between groups; establish HPC development environments.

| Working Group | Deliverables |
|---------------|--------------|
| **Orchestrator (Ian)** | Finalize OpenAPI specs with all WGs; deploy Academy exchange on ALCF login node; document authentication requirements |
| **Data (Ana)** | Define query API for Bessmann databases; provide sample data exports in agreed format; specify access patterns |
| **Neutronics-Chemistry (Al)** | Document Shift code interface (inputs/outputs); define job submission requirements (nodes, walltime, modules); specify output parsing |
| **Quantum (Tom)** | Define DFT/quantum interface; specify what inputs needed from Chemistry; document IBM Quantum access path |

### Integration Milestone

- All OpenAPI specs in `apis/` directory reviewed and approved
- Test harness can call each WG's stub endpoint
- HPC accounts and allocations confirmed for all participants

---

## Week 2: Service Implementation (Parallel Development)

### Goal

Each WG implements their real service behind the agreed API.

| Working Group | Deliverables |
|---------------|--------------|
| **Orchestrator** | HPC job submission wrapper (Slurm/PBS); async execution with status polling; result retrieval from scratch filesystems |
| **Data** | Connect `query_materials` to ORNL database; implement `get_phase_diagram` with real data; deploy on persistent endpoint |
| **Neutronics-Chemistry** | Wrap Shift code with API layer; implement `run_transport` → job submit → poll → parse results; test on 10-node allocation |
| **Quantum** | Implement SuperSalt DFT wrapper; queue management for IBM Quantum; mock fallback for testing |

### Integration Milestone

- Each service independently testable via `curl` or Python client
- Orchestrator can submit a single Neutronics job and retrieve results
- Data service returns real material properties for Li4SiO4, Li2TiO3

---

## Week 3: End-to-End Integration

### Goal

Connect all services through Orchestrator; run complete workflows.

| Working Group | Deliverables |
|---------------|--------------|
| **Orchestrator** | Wire real services into runner; handle HPC job failures/retries; implement timeout and error handling; campaign state recovery |
| **Data** | Performance tuning for repeated queries; caching layer for catalog data |
| **Neutronics-Chemistry** | Validate TBR outputs against known benchmarks; tune particle counts for accuracy vs. runtime; integrate Chemistry retention model |
| **Quantum** | Connect to Neutronics-Chemistry pipeline; validate binding affinity outputs |

### Integration Milestone

- Golden workflow runs end-to-end with real physics (not dummy)
- TBR result validated against published Li4SiO4 data
- Single campaign iteration completes in < 30 minutes

---

## Week 4: Demo Preparation & Hardening

### Goal

Robust demo-ready system; documentation complete.

| Working Group | Deliverables |
|---------------|--------------|
| **Orchestrator** | Demo script with narration points; monitoring dashboard (optional); failure recovery tested; documentation complete |
| **Data** | Populate catalog with all candidate materials; provenance links to source papers |
| **Neutronics-Chemistry** | 3+ material configurations validated; performance benchmarks documented |
| **Quantum** | Demo-ready binding affinity calculation; fallback to classical if quantum queue delays |

### Integration Milestone

- Full BECK demo: `--beck --max-cycles 10` runs autonomously through the campaign coordination layer, launches parallel inner loops through the selected execution backend, and converges on a Pareto-optimal parameter set
- VISTA-UI can start, poll, and stop campaigns via `POST /campaigns` REST API
- Demo rehearsal with all WG leads
- System handles interruption and resumes gracefully (campaign state persisted to JSON)

---

## Key Dependencies

```
Week 1          Week 2              Week 3              Week 4
  │               │                   │                   │
  ▼               ▼                   ▼                   ▼
┌─────────┐   ┌─────────────┐   ┌─────────────┐   ┌─────────────┐
│ Schemas │──▶│ Parallel    │──▶│ Integration │──▶│ Demo        │
│ locked  │   │ development │   │ testing     │   │ rehearsal   │
└─────────┘   └─────────────┘   └─────────────┘   └─────────────┘
                    │                   │
                    │                   │
              Data service         Neutronics must
              must be live         return real TBR
              for Orchestrator     for Evaluator to
              testing              make decisions
```

## Risk Mitigation

| Risk | Mitigation |
|------|------------|
| HPC queue delays | Reserve dedicated allocation for integration testing; implement mock fallback |
| Database access issues | Data WG provides static JSON export as backup |
| LLM rate limits | Use ALCF-hosted models; implement caching for repeated prompts |
| Cross-site auth | Start with single-site (ORNL or ALCF); add federation later |

## Site Notes for the MLP Pipeline (Collaborator Codes)

The MLP inner composition (`--inner-composition mlp`) runs CP2K → MACE
fine-tuning → LAMMPS/openMM MD plus SHIFT-table neutronics. Per-facility
notes (see `splash.yaml.example` for the `gpu_vendor` site fields):

| Site | GPU vendor | CP2K | MACE (torch) | LAMMPS pair_style mace |
|------|-----------|------|--------------|------------------------|
| Frontier (OLCF) | amd | ROCm/HIP build | ROCm torch | Kokkos/HIP build with ML-MACE |
| Perlmutter (NERSC) | nvidia | CUDA build | CUDA torch | Kokkos/CUDA build with ML-MACE |
| Aurora (ALCF) | intel | SYCL support partial → run CPU | torch XPU experimental → prefer CPU | CPU |
| Polaris/Sophia (ALCF) | nvidia | CUDA build | CUDA torch | Kokkos/CUDA |

Deployment constraints:

- **VASP is licensed and NVIDIA-only** — `backends.dft.type: vasp` on an
  AMD/Intel site warns and falls back. Use CP2K on Frontier.
- **Co-locate training and MD** (`backends.mlff.site == backends.md.site`):
  MLFF checkpoints are site-local artifacts; only manifests and small
  payloads (AL configs, DFT labels) cross sites by value.
- **CP2K execution** is driven by `CP2K_COMMAND` (e.g.
  `srun cp2k_shell.psmp`); remote labeling uses the Globus Compute pattern
  with extxyz-by-value payloads, well under result-size limits for AL batch
  sizes.
- **SHIFT** is export-controlled; deploy either the ORNL interpolator
  package or a pre-generated table via `SHIFT_TABLE_PATH`. The synthetic
  fallback table is for development only.
- Install extras: `pip install 'splash-orchestrator[mlp,cp2k,md]'`
  (mace-torch, ase, lammps, openmm/openmm-ml).

## Success Criteria

1. **Autonomous campaign completes**: CoordinatorAgent drives multiple rounds; ExpGenerationAgent selects parameters via VISTA-Backend or LLM; EvaluatorAgent converges on a Pareto-optimal result
2. **Parallel inner loops on HPC**: Globus Compute or MCPGenesisRunner submits N concurrent candidate flows per round; results are collected and evaluated as a batch
3. **Real physics**: TBR values match published experimental data within 10%
4. **VISTA-UI integration**: Campaign started via `POST /campaigns`, monitored via `GET /campaigns/{id}`, stopped via `POST /campaigns/{id}/stop`
5. **Resilience**: System recovers from job failure or interruption; campaign state reloaded from JSON
6. **Provenance**: Every result traceable to input parameters and code versions

---

## Status update (2026-07-09)

The plan above is retained as written for historical context. Since it was
drafted, the following has landed on the `new_arch` branch, and several
original assumptions have deliberately diverged.

### Diverged from the original plan (by design)

- **Live SHIFT service → interpolation tables.** SHIFT is export-controlled,
  so the plan's "wrap Shift code with API layer" became a table-interpolation
  backend (`src/backends/shift_interp.py`, JSON/HDF5 via `SHIFT_TABLE_PATH`).
  A synthetic development table serves until ORNL delivers a real one; runs on
  the synthetic table are loudly flagged and `neutronics_provenance` is
  recorded in evaluations and campaign JSON. The concrete asks to ORNL are in
  `Docs/data-requests/shift-table-request.md` and
  `Docs/data-requests/shift-eval-h5-request.md`.
- **IBM Quantum / SuperSalt absent — out of scope.** The Week 2 quantum
  deliverables (SuperSalt DFT wrapper, IBM Quantum queue management) were
  descoped. The quantum slot is filled by PySCF MP2 delta corrections plus a
  schema-only precomputed quantum-features store
  (`src/backends/quantum_features.py`; ask in
  `Docs/data-requests/quantum-features-request.md`).
- **VISTA REST server → integration sketch.** VISTA re-implemented campaigns
  natively and consumes SPLASH as a read-only subprocess skill rather than
  through `POST /campaigns`. The REST spec (`apis/orchestrator.openapi.yaml`)
  remains spec-only; the real integration seams and their blockers are
  documented in `Docs/vista-integration.md`.
- **MSTDB data-backend integration** remains a plan-level gap (DataAgent still
  runs the surrogate catalog or Materials Project).

### Completed since the original plan

- **MCP runner functional**: `MCPGenesisRunner` now opens a real MCP session
  (SSE/streamable-HTTP, `SPLASH_MCP_AUTH_TOKEN`), uses a result-file contract
  (`--result-json` with stdout fallback), and resubmits failed Slurm jobs.
- **Six-site matrix**: configs and setup scripts for Perlmutter, Polaris,
  Sophia, Frontier, Aurora (GPU attempt experimental), and Lux (env-gated
  pending OLCF docs), with `gpu_vendor`-aware placement validation and
  per-stage `dft`/`mlff`/`md`/`delta` blocks.
- **Retry/resume hardening**: per-flow timeouts wired end-to-end
  (`--flow-timeout`, `execution.flow_timeout_s`), a flow retry policy
  (`max_flow_retries`, `min_successful_flows`, `max_failed_cycles`), and a
  real `--resume` that continues the same campaign id, history, and Pareto
  front.
- **Quantum-features schema slot**: interface + JSON/HDF5 table format landed;
  no production data ships until the collaborator delivery.
- **ORNL data-request docs**: `Docs/data-requests/` records the exact table
  formats and validation expectations this plan depends on.

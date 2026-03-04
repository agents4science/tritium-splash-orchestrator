# 4-Week Plan: Splash HPC Deployment

## Current State

- Working prototype with dummy physics models
- Academy multi-agent architecture (Director, Orchestrator, Data, Neutronics, Chemistry)
- LLM-powered planning and autonomous campaigns
- JSON Schema contracts defining interfaces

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

- Full demo: `--campaign "achieve TBR > 1.1"` runs autonomously, tries multiple materials, converges
- Demo rehearsal with all WG leads
- System handles interruption and resumes gracefully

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
              for Orchestrator     for Director to
              testing              make decisions
```

## Risk Mitigation

| Risk | Mitigation |
|------|------------|
| HPC queue delays | Reserve dedicated allocation for integration testing; implement mock fallback |
| Database access issues | Data WG provides static JSON export as backup |
| LLM rate limits | Use ALCF-hosted models; implement caching for repeated prompts |
| Cross-site auth | Start with single-site (ORNL or ALCF); add federation later |

## Success Criteria

1. **Autonomous campaign completes**: Director queries Data, plans workflow, submits Neutronics jobs, analyzes results, iterates
2. **Real physics**: TBR values match published experimental data within 10%
3. **Resilience**: System recovers from job failure or interruption
4. **Provenance**: Every result traceable to input parameters and code versions

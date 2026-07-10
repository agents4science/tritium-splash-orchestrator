# Running Splash on ALCF Polaris

This directory contains scripts for running Splash tritium optimization on ALCF Polaris.

## Quick Start

### 1. Set up Polaris (one-time)

SSH to Polaris and run the setup script:

```bash
ssh <username>@polaris.alcf.anl.gov
# Upload or git clone this repo
cd TritiumSplash2026/scripts/polaris
bash setup_endpoint.sh <YOUR_ALCF_PROJECT>
```

The script will:
- Create a conda environment with dependencies
- Configure a Globus Compute endpoint
- Output the endpoint UUID

### 2. Set endpoint UUID locally

```bash
export GLOBUS_COMPUTE_ENDPOINT=<uuid-from-step-1>
```

### 3. Run from local machine

```bash
# Test connection
python scripts/polaris/run_on_polaris.py --test-only

# Quick run (2 cycles)
python scripts/polaris/run_on_polaris.py --max-cycles 2

# Full optimization with GPT-4
OPENAI_API_KEY=xxx python scripts/polaris/run_on_polaris.py --max-cycles 10 --use-gpt4

# With Materials Project data
MP_API_KEY=xxx python scripts/polaris/run_on_polaris.py --use-mp-data
```

## Alternative: Direct PBS Submission

If you prefer to run directly on Polaris without Globus Compute:

```bash
ssh <username>@polaris.alcf.anl.gov
cd TritiumSplash2026/scripts/polaris
ALCF_PROJECT=<your_project> qsub splash_job.pbs
```

## Files

- `setup_endpoint.sh` - One-time setup script for Polaris
- `run_on_polaris.py` - Local launcher using Globus Compute
- `splash_job.pbs` - Direct PBS job submission script

## Architecture

The campaign coordination layer runs locally and can submit parallel inner-loop physics runs to Polaris through the configured execution backend. Globus Compute is the primary Academy remote-agent path; MCP Genesis remains available for whole-flow scheduler jobs.

```
Local Machine                              Polaris
┌────────────────────────────────┐        ┌──────────────────────────────────────┐
│  CoordinatorAgent              │        │  OrchestratorAgent per flow           │
│  ExpGenerationAgent            │        │  ├─ OpenMC neutronics (CPU)           │
│  EvaluatorAgent                │ ─────► │  ├─ MACE chemistry (A100 GPU)        │
│  VISTABackend stub / LLM calls │ ◄───── │  └─ PySCF quantum (CPU)              │
└────────────────────────────────┘        │  (N runs in parallel per round)       │
                                          └──────────────────────────────────────┘
```

- **Local**: Campaign state, parameter selection, convergence decisions, LLM calls
- **Polaris**: Physics computation (neutronics, chemistry, quantum) per parameter set
- **Flow runner**: `GlobusComputeAcademyFlowRunner` launches configured Academy agents on the Polaris endpoint; `MCPGenesisRunner` submits whole-flow jobs when using MCP/scheduler integration

## Environment Variables

| Variable | Description | Required |
|----------|-------------|----------|
| `GLOBUS_COMPUTE_ENDPOINT` | Endpoint UUID from Polaris | Yes |
| `OPENAI_API_KEY` | For GPT-4 optimization | Optional |
| `MP_API_KEY` | For Materials Project data | Optional |

## Troubleshooting

### Endpoint not responding
1. SSH to Polaris and check endpoint status:
   ```bash
   globus-compute-endpoint list
   globus-compute-endpoint start splash-polaris
   ```

2. Check endpoint logs:
   ```bash
   cat ~/.globus_compute/splash-polaris/logs/endpoint.log
   ```

### Jobs not running
1. Check PBS queue:
   ```bash
   qstat -u $USER
   ```

2. Check for allocation issues:
   ```bash
   myprojects
   ```

### Nuclear data not found
Ensure `OPENMC_CROSS_SECTIONS` is set in the worker_init section of the endpoint config.

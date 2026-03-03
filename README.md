# Splash Orchestration API Contracts

## What is Splash?

**Splash** (Self-driving Plasma Laboratory for Accelerated Scientific Hypotheses) is an autonomous science initiative for fusion energy research. The goal is to accelerate the design and optimization of fusion systems—particularly tritium breeding blankets—by orchestrating AI-driven workflows across multiple scientific domains.

Fusion reactors require tritium fuel, but tritium is scarce. Breeding tritium from lithium within the reactor blanket is essential for fusion viability. Optimizing blanket designs requires tightly coupled simulations spanning neutronics (neutron transport), chemistry (tritium retention and release), and materials science (structural integrity under irradiation). These domains have traditionally operated in silos with incompatible tools and data formats.

Splash changes this by providing a unified orchestration layer that coordinates heterogeneous scientific services while preserving each domain's autonomy and expertise.

## Why This Repository?

This repository defines the **canonical API contracts** for inter-service communication in Splash. It is the single source of truth that enables:

- **Independent WG development**: Each Working Group (Chemistry, Neutronics, Materials, etc.) owns their service implementation and can evolve it independently—as long as they honor the contract.
- **System coherence**: The Orchestrator can compose multi-step workflows across services without tight coupling to implementation details.
- **Reproducibility**: Standardized provenance tracking ensures every workflow execution can be audited and reproduced.
- **Onboarding**: New services and WGs can integrate by implementing the contract, not by understanding the entire system.

Without explicit contracts, distributed systems drift. Contracts make integration failures visible at PR time, not production time.

## Vision

Splash aims to be **the first open contract for heterogeneous AI-orchestrated scientific workflows**. The patterns established here—schema-driven composition, explicit provenance, governance-controlled evolution—are applicable beyond fusion to any domain requiring coordinated autonomous experimentation.

This aligns with the broader DOE vision of self-driving laboratories where AI agents propose hypotheses, design experiments, execute simulations, and iterate—all with minimal human intervention but full auditability.

## Purpose

- Define stable, versioned interfaces between heterogeneous scientific services
- Enable independent development by WGs while maintaining system coherence
- Establish provenance and reproducibility standards for AI-orchestrated workflows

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
│   ├── chemistry.openapi.yaml       # Chemistry service API (owned by Chemistry WG)
│   └── neutronics.openapi.yaml      # Neutronics service API (owned by Neutronics WG)
├── src/
│   ├── agents/                      # Academy agent implementations
│   │   ├── orchestrator.py          # Workflow orchestration hub
│   │   ├── director.py              # LLM-powered intelligent controller
│   │   ├── neutronics.py            # Neutronics WG service (dummy)
│   │   └── chemistry.py             # Chemistry WG service (dummy)
│   ├── workflows/                   # Workflow execution
│   │   └── runner.py                # Agent launcher and campaign runner
│   ├── prompts.py                   # LLM system prompts
│   ├── campaign.py                  # Campaign state persistence
│   └── main.py                      # CLI entry point
├── examples/
│   ├── golden/                      # Canonical valid compositions
│   └── sample-output/               # Example CLI output
└── Docs/                            # Reference documentation
```

## Governance Model

### Ownership

| Asset | Owner |
|-------|-------|
| `composition.schema.json` | Orchestrator WG |
| `evaluation.schema.json` | Orchestrator WG |
| `provenance.schema.json` | Orchestrator WG |
| `orchestrator.openapi.yaml` | Orchestrator WG |
| `<service>.openapi.yaml` | Respective Service WG |

### Change Process

All changes require:
1. A Pull Request
2. Approval from **at least 1 Orchestrator WG member**
3. Approval from **at least 1 affected WG member** (if the change impacts their service)

This ensures no unilateral drift while enabling WGs to evolve their own interfaces.

### Versioning

- Schemas use semantic versioning (`major.minor.patch`)
- Breaking changes require major version bump and migration guide
- APIs follow OpenAPI 3.x specification

## Quick Start

1. Clone this repository
2. Install dependencies: `pip install academy-py`
3. Run the golden example: `python -m src.main`

## Running Splash

Splash supports multiple execution modes, from simple workflow execution to fully autonomous optimization campaigns.

### Mode 1: Standard Execution

Run a predefined workflow composition:

```bash
# Run the golden example
python -m src.main

# Run with parameter overrides
python -m src.main --param temperature_kelvin=850 --param blanket_material=Li2TiO3

# Output as JSON
python -m src.main --json
```

See [examples/sample-output/standard-execution.md](examples/sample-output/standard-execution.md) for sample output.

### Mode 2: Planning (LLM generates workflow)

Generate a workflow composition from a high-level objective:

```bash
python -m src.main --plan "maximize TBR for Li4SiO4 blanket"
```

The LLM designs a multi-step workflow based on the objective. See [examples/sample-output/planning-mode.md](examples/sample-output/planning-mode.md) for sample output.

### Mode 3: Execution with Analysis

Run a workflow and have the LLM interpret the results:

```bash
python -m src.main --analyze
```

After execution, the LLM provides scientific interpretation and recommendations. See [examples/sample-output/analysis-mode.md](examples/sample-output/analysis-mode.md) for sample output.

### Mode 4: Autonomous Campaign

Run an iterative optimization loop until the objective is achieved:

```bash
python -m src.main --campaign "achieve TBR > 1.1" --max-iterations 5
```

The Director agent plans, executes, analyzes, and iterates automatically. Campaign state is persisted to `campaigns/` for resumption. See [examples/sample-output/campaign-mode.md](examples/sample-output/campaign-mode.md) for sample output.

### LLM Provider Selection

Splash auto-selects an LLM provider based on available API keys:

1. **OpenAI** (if `OPENAI_API_KEY` is set)
2. **Anthropic** (if `ANTHROPIC_API_KEY` is set)
3. **Argonne ALCF** (if `ARGONNE_API_KEY` or Globus tokens available)
4. **Mock** (fallback for testing without API access)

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

1. **Join a Working Group**: Contact the relevant WG lead to participate in domain-specific development
2. **Propose a Schema Change**: Open an issue describing your use case, then submit a PR per [CONTRIBUTING.md](CONTRIBUTING.md)
3. **Add a New Service**: Implement the contract in `orchestrator_api_contract.md`, add your OpenAPI spec to `apis/`, and submit for review


## Acknowledgments

Splash is a collaborative effort across Oak Ridge National Laboratory, Argonne National Laboratory, Lawrence Berkeley National Laboratory, and partner institutions, supported by the U.S. Department of Energy.

## Contact

For questions about governance or onboarding, contact the Orchestrator WG lead.

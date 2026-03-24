# Splash Orchestrator

**Contracts + Reference Implementation for Autonomous Scientific Workflows**

---

<em>
         
This repository provides **draft material** relevant to a SPLASH implementation that combines Data, Neutronics, Chemistry, Director, and Orchestrator agents:
* **API Contracts** — JSON Schemas for workflow composition, evaluation, and provenance, plus OpenAPI specs for each domain service (Data, Neutronics, Chemistry), enabling independent teams to develop against stable interfaces
* **Working Reference Implementation** — Academy-based multi-agent system with an Orchestrator (executes workflows), Director (LLM-powered planning and optimization), and domain service agents with dummy physics models
* **Reference Implementations for Five Execution Modes** - Simple workflow execution, LLM-generated plans, post-hoc analysis, autonomous optimization campaigns that iterate until objectives are met, and "Beck's Cyclic Tritium Optimization"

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

- **Multi-agent coordination** ([`src/agents/orchestrator.py`](src/agents/orchestrator.py)): Orchestrator dispatches to domain services ([`data.py`](src/agents/data.py), [`neutronics.py`](src/agents/neutronics.py), [`chemistry.py`](src/agents/chemistry.py))
- **LLM-powered intelligence** ([`src/agents/director.py`](src/agents/director.py)): Planning, adaptive control, and autonomous optimization
- **Campaign management** ([`src/campaign.py`](src/campaign.py)): Iterative experiments with state persistence

The reference implementation uses dummy physics models—real WG services would implement actual simulations.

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
│   ├── data.openapi.yaml            # Data service API (owned by Data WG)
│   ├── chemistry.openapi.yaml       # Chemistry service API (owned by Chemistry WG)
│   └── neutronics.openapi.yaml      # Neutronics service API (owned by Neutronics WG)
├── src/
│   ├── agents/                      # Academy agent implementations
│   │   ├── orchestrator.py          # Workflow orchestration hub
│   │   ├── director.py              # LLM-powered intelligent controller
│   │   ├── data.py                  # Data WG service (dummy)
│   │   ├── neutronics.py            # Neutronics WG service (dummy)
│   │   └── chemistry.py             # Chemistry WG service (dummy)
│   ├── workflows/                   # Workflow execution
│   │   └── runner.py                # Agent launcher and campaign runner
│   ├── prompts.py                   # LLM system prompts
│   ├── campaign.py                  # Campaign state persistence
│   ├── telemetry.py                 # OpenTelemetry instrumentation (optional)
│   └── main.py                      # CLI entry point
├── examples/
│   ├── golden/                      # Canonical valid compositions
│   └── sample-output/               # Example CLI output
├── docker-compose.yml               # Jaeger for trace visualization
├── Docs/
│   ├── architecture.md              # System architecture documentation
│   ├── beck-physics-model.md        # Physics model documentation
│   ├── beck-workflow-diagram.png    # Beck workflow visualization
│   └── ...                          # Additional documentation
└── campaigns/                       # Saved campaign states (JSON)
```

## Quick Start

1. Clone this repository
2. Install dependencies: `pip install academy-py`
3. Run the golden example: `python -m src.main`

## Running Splash

Splash supports multiple execution modes, from simple workflow execution to fully autonomous optimization campaigns.

### Mode 1: Simple Workflow Example

The easiest way to see Splash in action is to run the included example workflow. This workflow analyzes a lithium orthosilicate (Li4SiO4) tritium breeding blanket: it sets up the geometry, runs a neutron transport simulation, analyzes tritium retention in the material, and computes the overall Tritium Breeding Ratio (TBR). You can override parameters like temperature or material to explore different configurations.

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

Instead of writing a workflow composition by hand, describe your scientific objective in natural language and let an LLM design the workflow for you. The Director agent analyzes your objective, selects appropriate simulation steps from available services, determines the correct execution order, and generates a valid composition JSON. This is useful when you know *what* you want to achieve (e.g., "find optimal blanket thickness") but not the exact sequence of simulations needed to get there.

```bash
python -m src.main --plan "maximize TBR for Li4SiO4 blanket"
```

See [examples/sample-output/planning-mode.md](examples/sample-output/planning-mode.md) for sample output.

### Mode 3: Execution with Analysis

Run a workflow and then have an LLM interpret the results in scientific context. After the simulation completes, the Director agent examines all outputs—tritium production rates, retention fractions, breeding ratios—and provides a plain-language explanation of what the numbers mean physically. It assesses whether objectives were met, identifies potential issues (e.g., high retention limiting TBR), and suggests concrete parameter changes for improvement. This bridges the gap between raw simulation output and actionable scientific insight.

```bash
python -m src.main --analyze
```

See [examples/sample-output/analysis-mode.md](examples/sample-output/analysis-mode.md) for sample output.

### Mode 4: Autonomous Campaign

Run a fully autonomous optimization loop where the LLM iteratively refines parameters to achieve a target objective. The Director agent starts with an initial configuration, runs the simulation, analyzes results, and decides what to try next—adjusting temperature, enrichment levels, or material choices based on observed trends. This continues until the objective is met (e.g., TBR exceeds 1.1) or the iteration limit is reached. Campaign state is saved to JSON files, allowing interrupted campaigns to be resumed later.

```bash
python -m src.main --campaign "achieve TBR > 1.1" --max-iterations 5
```

See [examples/sample-output/campaign-mode.md](examples/sample-output/campaign-mode.md) for sample output.

### Mode 5: Beck's Cyclic Tritium Optimization

Run Tom Beck's multi-stage cyclic workflow for tritium breeding optimization. This workflow implements a sophisticated optimization loop across three scientific domains—Phase Diagrams/Neutronics, Chemistry, and Quantum Computing—with conditional stage execution and multi-objective optimization.

![Beck Workflow Diagram](Docs/beck-workflow-diagram.png)

The workflow cycles through:
1. **Screening**: Query MSTDB for candidate molten salts, run neutronics, check TBR threshold
2. **Chemistry**: Develop NN/ML models via SuperSalt/MACE, run MD simulations
3. **Quantum** (conditional): If DFT accuracy is insufficient, run VQE/ADAPT-VQE for energy corrections
4. **T₂ Optimization**: Assess tritium species production, evaluate additives (e.g., Be) if needed
5. **Cycle Decision**: Converge, continue exploring, or fail

```bash
# Run Beck's cyclic optimization
python -m src.main --beck --max-cycles 5

# With custom parameters
python -m src.main --beck --max-cycles 10 --param temperature_k=950
```

Features:
- **Conditional execution**: Quantum stages skip if DFT accuracy is sufficient
- **Multi-objective optimization**: Weighted objectives for tritium production, heat transport, and neutron shielding
- **Pareto front tracking**: Maintains non-dominated solutions across cycles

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
3. **Argonne ALCF** (if `ARGONNE_API_KEY` or Globus tokens available)
4. **Mock** (fallback for testing without API access)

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
- **[Beck Workflow Narrative](Docs/beck-workflow-narrative.md)**: Detailed explanation of each stage in Beck's cyclic optimization workflow
- **[Beck Physics Model](Docs/beck-physics-model.md)**: Detailed documentation of the surrogate physics model
- **[Example Campaign Report](examples/sample-output/beck-campaign-report.txt)**: Sample output from the report generator
- **[HPC Deployment Plan](Docs/HPC_DEPLOYMENT_PLAN.md)**: 4-week implementation plan for production deployment
- **[Governance](Docs/GOVERNANCE.md)**: Schema ownership, change processes, and versioning

## Acknowledgments

Splash is a collaborative effort across Oak Ridge National Laboratory, Argonne National Laboratory, Lawrence Berkeley National Laboratory, and partner institutions, supported by the U.S. Department of Energy.

## Contact

For questions, contact the Orchestrator WG lead.

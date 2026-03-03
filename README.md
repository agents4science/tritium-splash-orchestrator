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
│   ├── orchestrator.openapi.yaml    # Orchestrator API (owned by Orchestrator WG)
│   ├── chemistry.openapi.yaml       # Chemistry service API (owned by Chemistry WG)
│   └── neutronics.openapi.yaml      # Neutronics service API (owned by Neutronics WG)
├── examples/
│   └── golden/                      # Canonical valid examples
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
2. Review `schemas/composition.schema.json` for workflow format
3. See `examples/golden/` for valid composition examples
4. Consult your WG's OpenAPI file in `apis/`

## Validation

```bash
# Validate a composition against schema (requires ajv-cli)
npx ajv validate -s schemas/composition.schema.json -d your-composition.json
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

## License

[TBD - Argonne/DOE license terms]

## Acknowledgments

Splash is a collaborative effort across Argonne National Laboratory and partner institutions, supported by the U.S. Department of Energy.

## Contact

For questions about governance or onboarding, contact the Orchestrator WG lead.

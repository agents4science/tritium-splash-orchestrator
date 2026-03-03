# Splash Orchestration API Contracts

This repository defines the canonical API contracts for the Splash autonomous science orchestration system. It serves as the single source of truth for inter-service communication between the Orchestrator and domain-specific Working Groups (WGs).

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

- **Orchestrator WG**: System integration, workflow execution, provenance
- **Chemistry WG**: Molecular simulation, reaction modeling
- **Neutronics WG**: Neutron transport, reactor physics
- *(Additional WGs to be added)*

## License

[TBD - Argonne/DOE license terms]

## Contact

For questions about governance or onboarding, contact the Orchestrator WG lead.

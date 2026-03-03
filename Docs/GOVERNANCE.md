# Proposed Governance Model

This document outlines a proposed governance structure for the Splash project. It is intended as a starting point for discussion among Working Groups.

## Ownership

| Asset | Owner |
|-------|-------|
| `composition.schema.json` | Orchestrator WG |
| `evaluation.schema.json` | Orchestrator WG |
| `provenance.schema.json` | Orchestrator WG |
| `orchestrator.openapi.yaml` | Orchestrator WG |
| `<service>.openapi.yaml` | Respective Service WG |

## Change Process

All changes require:
1. A Pull Request
2. Approval from **at least 1 Orchestrator WG member**
3. Approval from **at least 1 affected WG member** (if the change impacts their service)

This ensures no unilateral drift while enabling WGs to evolve their own interfaces.

## Versioning

- Schemas use semantic versioning (`major.minor.patch`)
- Breaking changes require major version bump and migration guide
- APIs follow OpenAPI 3.x specification

## Rationale

Without explicit contracts and governance, distributed systems drift. This model:

- **Preserves autonomy**: Each WG owns their service implementation and can evolve it independently
- **Ensures coherence**: The Orchestrator can compose workflows without tight coupling to implementations
- **Makes failures visible**: Integration issues surface at PR time, not production time
- **Enables onboarding**: New services integrate by implementing the contract, not by understanding the entire system

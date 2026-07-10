# Orchestrator API Contract

> **Status note**: the campaign REST surface described here remains
> **spec-only** — no HTTP server ships in this repository. The concrete
> integration sketch against VISTA's actual API (the subprocess-skill
> contract VISTA relies on today, plus the candidate REST/MCP seams and
> their blockers) lives in [Docs/vista-integration.md](Docs/vista-integration.md).

This document defines two contracts:

1. **Campaign API** — between VISTA-UI and the Splash campaign coordination layer (CoordinatorAgent)
2. **Inner-loop API** — between the inner-loop OrchestratorAgent and domain Working Group (WG) services

## Overview

Splash uses a two-layer architecture. The **campaign coordination layer** exposes a REST API for VISTA-UI to start, monitor, and stop optimization campaigns. Internally, the **OrchestratorAgent** dispatches physics work to domain WG services via the inner-loop contract defined below.

## System Communication Model

```
VISTA-UI
   │
   │  POST /campaigns  (apis/orchestrator.openapi.yaml)
   ▼
┌──────────────────────────────────────────────────────────────────┐
│                   Campaign Coordination Layer                     │
│  CoordinatorAgent → ExpGenerationAgent → EvaluatorAgent          │
│                            │                                      │
│    FlowRunnerClient: local | Globus Compute | MCP Genesis         │
└──────────────────────────────┬───────────────────────────────────┘
                               │  (one inner-loop run per parameter set)
                               ▼
┌─────────────────────────────────────────────────────────────────┐
│                    Inner-Loop (per run)                          │
│                       OrchestratorAgent                         │
│  - Receives compositions                                        │
│  - Resolves step dependencies                                   │
│  - Dispatches actions to services                               │
│  - Aggregates results                                           │
│  - Maintains provenance                                         │
└──────────────┬──────────────┬──────────────┬───────────────────┘
               │              │              │
               ▼              ▼              ▼
        ┌──────────┐   ┌──────────┐   ┌──────────┐
        │Chemistry │   │Neutronics│   │Data /    │
        │    WG    │   │    WG    │   │Quantum WG│
        └──────────┘   └──────────┘   └──────────┘
```

## Campaign API (VISTA-UI ↔ CoordinatorAgent)

The campaign REST API is defined in **`apis/orchestrator.openapi.yaml`**. Key endpoints:

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/campaigns` | Start a campaign; returns `campaign_id` immediately |
| `GET` | `/campaigns/{id}` | Poll status, best parameters, Pareto front |
| `GET` | `/campaigns/{id}/results` | Full iteration history and Pareto front |
| `POST` | `/campaigns/{id}/stop` | Pause after current round completes |
| `GET` | `/health` | Service health and active campaign count |

See `apis/orchestrator.openapi.yaml` for full schema definitions including `StartCampaignRequest`, `MultiObjectiveSpec`, `CampaignStatus`, and `CampaignResults`.

## Contract Requirements

### What the Orchestrator Guarantees

1. **Valid Compositions**: All dispatched requests conform to `composition.schema.json`
2. **Dependency Resolution**: Steps only execute after their dependencies complete
3. **Idempotent Retries**: Retries use same request ID for idempotency
4. **Provenance Tracking**: All interactions logged per `provenance.schema.json`
5. **Timeout Enforcement**: Requests cancelled after specified timeout

### What WG Services Must Provide

1. **OpenAPI Specification**: Document all endpoints in `apis/<service>.openapi.yaml`
2. **Standard Response Format**: Use evaluation bundle format for results
3. **Idempotency Support**: Handle duplicate request IDs gracefully
4. **Health Endpoint**: Provide `GET /health` returning service status
5. **Error Codes**: Use standard error format (see below)

## Standard Interfaces

### Health Check

All services MUST implement:

```yaml
GET /health
Response 200:
  {
    "status": "healthy" | "degraded" | "unhealthy",
    "version": "string",
    "timestamp": "ISO8601"
  }
```

### Action Invocation

Orchestrator invokes service actions via:

```yaml
POST /actions/{action_name}
Headers:
  X-Request-ID: uuid        # For idempotency
  X-Composition-ID: uuid    # Parent composition
  X-Step-ID: string         # Current step
Content-Type: application/json
Body: { ...inputs from composition step }
```

### Standard Response

```yaml
Response 200/202:
  {
    "request_id": "uuid",
    "status": "completed" | "accepted" | "failed",
    "outputs": { ...service-specific outputs },
    "artifacts": [
      {
        "name": "string",
        "uri": "string",
        "content_type": "string"
      }
    ],
    "metrics": { ...optional metrics }
  }
```

### Error Response

```yaml
Response 4xx/5xx:
  {
    "error": {
      "code": "string",      # Machine-readable code
      "message": "string",   # Human-readable message
      "details": { }         # Optional additional context
    },
    "request_id": "uuid"
  }
```

### Standard Error Codes

| Code | HTTP Status | Meaning | Retryable |
|------|-------------|---------|-----------|
| `invalid_input` | 400 | Request validation failed | No |
| `not_found` | 404 | Resource not found | No |
| `conflict` | 409 | Resource state conflict | Maybe |
| `timeout` | 408 | Operation timed out | Yes |
| `resource_exhausted` | 429 | Rate/quota exceeded | Yes |
| `internal_error` | 500 | Unexpected service error | Maybe |
| `unavailable` | 503 | Service temporarily unavailable | Yes |

## Authentication & Authorization

*TBD: To be defined based on deployment environment (internal Argonne vs. broader DOE)*

Placeholder approach:
- Services trust Orchestrator-signed JWTs
- JWT contains composition ID, user context, permitted actions

## Versioning

- API versions in URL path: `/v1/actions/...`
- Schema versions in request body
- Services SHOULD support N-1 version for migration period

## Async Operations

For long-running actions:

1. Service returns `202 Accepted` with `operation_id`
2. Orchestrator polls `GET /operations/{operation_id}`
3. Service returns status until completion

```yaml
GET /operations/{operation_id}
Response:
  {
    "operation_id": "uuid",
    "status": "running" | "completed" | "failed",
    "progress": 0.0-1.0,      # Optional
    "outputs": { },            # When completed
    "error": { }               # When failed
  }
```

## Example: Chemistry Service Actions

| Action | Description | Inputs | Outputs |
|--------|-------------|--------|---------|
| `analyze_retention` | Tritium retention analysis | material, temperature_k, concentration | retention_fraction, diffusion_rate |
| `predict_reaction` | Reaction rate prediction | reactants, conditions | products, rate_constant |
| `optimize_process` | Process optimization | objective, constraints | optimal_params, convergence |

## Example: Neutronics Service Actions

| Action | Description | Inputs | Outputs |
|--------|-------------|--------|---------|
| `create_geometry` | Define simulation geometry | geometry_type, dimensions, material | geometry_id |
| `run_transport` | Monte Carlo transport | geometry_id, source, particles, tallies | tally_results |
| `calculate_criticality` | k-effective calculation | geometry_id, source | k_effective, std_dev |

## Change Process

Changes to this contract require:
1. PR to this repository
2. Approval from Orchestrator WG
3. Approval from affected WG(s)
4. Minimum 1-week notice for breaking changes

See [CONTRIBUTING.md](./CONTRIBUTING.md) for full process.

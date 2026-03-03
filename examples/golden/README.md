# Golden Examples

This directory contains canonical, validated workflow compositions that serve as:

1. **Reference implementations** — Show WG developers what real compositions look like
2. **Validation test cases** — CI runs these against schemas to catch breaking changes
3. **Documentation by example** — Often clearer than prose descriptions

---

## tritium-breeding-workflow.json

Calculates the **Tritium Breeding Ratio (TBR)** for a fusion blanket design.

### Why TBR Matters

Fusion reactors consume tritium fuel, but tritium is extremely scarce (global supply ~25 kg). For fusion to be viable, reactors must **breed** tritium from lithium in the blanket surrounding the plasma. TBR > 1.0 means the reactor produces more tritium than it consumes—essential for fuel self-sufficiency.

### Workflow Steps

```
┌─────────────────────┐
│   geometry-setup    │  Neutronics WG
│   (create_geometry) │
└──────────┬──────────┘
           │
           ▼
┌─────────────────────┐
│  neutron-transport  │  Neutronics WG
│   (run_transport)   │
└──────────┬──────────┘
           │
           ▼
┌─────────────────────┐
│  chemistry-analysis │  Chemistry WG
│ (analyze_retention) │
└──────────┬──────────┘
           │
           ▼
┌─────────────────────┐
│   tbr-calculation   │  Orchestrator
│ (aggregate_results) │
└─────────────────────┘
```

| Step | Service | What It Does |
|------|---------|--------------|
| `geometry-setup` | Neutronics | Defines a cylindrical Li₄SiO₄ blanket (100 cm inner radius, 50 cm thick) |
| `neutron-transport` | Neutronics | Runs Monte Carlo simulation (1M particles) to compute tritium production rate |
| `chemistry-analysis` | Chemistry | Models how much tritium gets trapped vs. released at operating temperature |
| `tbr-calculation` | Orchestrator | Combines results: `TBR = production × (1 - retention)` |

### Key Schema Features Demonstrated

#### Cross-Service Dependencies

```json
"depends_on": ["neutron-transport"]
```

Steps can depend on steps from different WG services. The Orchestrator resolves the DAG and executes in correct order.

#### Data Flow via Templating

```json
"tritium_concentration": "{{ steps.neutron-transport.outputs.tritium_production_rate }}"
```

Outputs from one step flow as inputs to subsequent steps using `{{ }}` template syntax.

#### Global Parameters

```json
"parameters": {
  "blanket_material": { "type": "string", "default": "Li4SiO4" },
  "neutron_energy_mev": { "type": "number", "default": 14.1 },
  "temperature_kelvin": { "type": "number", "default": 773.0 }
}
```

Parameters can be overridden at runtime without modifying the workflow definition.

#### Retry Policies

```json
"retry": {
  "max_attempts": 3,
  "backoff_seconds": 10,
  "retry_on": ["timeout", "resource_exhausted"]
}
```

Expensive steps (like Monte Carlo transport) can automatically retry on transient failures.

#### Timeouts

Each step has explicit timeout bounds:
- `geometry-setup`: 5 minutes
- `neutron-transport`: 1 hour (computationally intensive)
- `chemistry-analysis`: 30 minutes
- `tbr-calculation`: 1 minute (aggregation only)

### Scientific Context

This isn't a toy example—it reflects real fusion engineering:

| Parameter | Value | Rationale |
|-----------|-------|-----------|
| **Li₄SiO₄** | Blanket material | Lithium orthosilicate is a leading solid breeder candidate for ITER and DEMO |
| **14.1 MeV** | Neutron energy | Characteristic energy of neutrons from D-T fusion: D + T → He⁴ (3.5 MeV) + n (14.1 MeV) |
| **773 K** | Temperature | ~500°C is a realistic blanket operating temperature balancing tritium release vs. material limits |
| **1M particles** | Monte Carlo | Sufficient for ~1% statistical uncertainty in tritium production tallies |

### Running This Example

Validate against schema:

```bash
npx ajv validate -s ../../schemas/composition.schema.json -d tritium-breeding-workflow.json
```

Expected output: `tritium-breeding-workflow.json valid`

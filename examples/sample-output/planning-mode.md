# Planning Mode

Describe your objective in natural language and let the legacy Director planning path design the workflow. This compatibility mode queries the Data service for available materials, then generates a composition JSON tailored to your goal.

```mermaid
flowchart LR
    A[Objective] --> B[Legacy Director planner]
    B --> C[Data Service]
    C -->|Available Materials| B
    B --> D[LLM Reasoning]
    D --> E[Generated Composition]
```

**Command:**
```bash
python -m src.main --plan "maximize TBR for Li4SiO4 blanket"
```

**Sample Output:**

```
[Main] Planning workflow for: maximize TBR for Li4SiO4 blanket
Using Anthropic provider
[Director] Data service registered

[Director] Planning workflow for: maximize TBR for Li4SiO4 blanket
[Director] Querying data service for available materials...
[Data] Querying materials with constraints: {}
[Data] Found 4 matching materials
[Director] Found 4 materials in catalog
[Director] Calling anthropic/claude-3-haiku-20240307...
[Director] Response received (1847 chars)
[Director] Generated composition: Optimize Li4SiO4 Blanket TBR
[Director] Steps: ['geometry-setup', 'baseline-transport', 'high-temp-analysis', 'enriched-transport', 'compare-results']

============================================================
GENERATED COMPOSITION
============================================================
Name: Optimize Li4SiO4 Blanket TBR
Description: Multi-configuration study to maximize tritium breeding ratio for Li4SiO4 ceramic breeder blanket
Steps: ['geometry-setup', 'baseline-transport', 'high-temp-analysis', 'enriched-transport', 'compare-results']

Full composition:
{
  "version": "1.0.0",
  "id": "f47ac10b-58cc-4372-a567-0e02b2c3d479",
  "name": "Optimize Li4SiO4 Blanket TBR",
  "description": "Multi-configuration study to maximize tritium breeding ratio for Li4SiO4 ceramic breeder blanket",
  "parameters": {
    "base_material": {
      "type": "string",
      "default": "Li4SiO4",
      "description": "Primary breeding material"
    },
    "li6_enrichment": {
      "type": "number",
      "default": 0.075,
      "description": "Li-6 isotopic fraction (natural = 0.075)"
    },
    "temperature_kelvin": {
      "type": "number",
      "default": 773.0,
      "description": "Operating temperature"
    },
    "blanket_thickness_cm": {
      "type": "number",
      "default": 50,
      "description": "Blanket thickness"
    }
  },
  "steps": [
    {
      "id": "geometry-setup",
      "name": "Define Optimized Blanket Geometry",
      "service": "neutronics",
      "action": "create_geometry",
      "inputs": {
        "geometry_type": "cylindrical_blanket",
        "inner_radius_cm": 100,
        "thickness_cm": "{{ parameters.blanket_thickness_cm }}",
        "material": "{{ parameters.base_material }}"
      },
      "timeout_seconds": 300
    },
    {
      "id": "baseline-transport",
      "name": "Baseline Neutron Transport",
      "service": "neutronics",
      "action": "run_transport",
      "depends_on": ["geometry-setup"],
      "inputs": {
        "geometry_id": "{{ steps.geometry-setup.outputs.geometry_id }}",
        "source_energy_mev": 14.1,
        "particles": 2000000,
        "tallies": ["tritium_production", "heat_deposition", "neutron_flux"]
      },
      "timeout_seconds": 3600
    },
    {
      "id": "high-temp-analysis",
      "name": "High Temperature Retention Analysis",
      "service": "chemistry",
      "action": "analyze_retention",
      "depends_on": ["baseline-transport"],
      "inputs": {
        "material": "{{ parameters.base_material }}",
        "temperature_k": 900,
        "tritium_concentration": "{{ steps.baseline-transport.outputs.tritium_production_rate }}"
      },
      "timeout_seconds": 1800
    },
    {
      "id": "enriched-transport",
      "name": "Li-6 Enriched Transport",
      "service": "neutronics",
      "action": "run_transport",
      "depends_on": ["geometry-setup"],
      "inputs": {
        "geometry_id": "{{ steps.geometry-setup.outputs.geometry_id }}",
        "source_energy_mev": 14.1,
        "particles": 2000000,
        "tallies": ["tritium_production"]
      },
      "timeout_seconds": 3600
    },
    {
      "id": "compare-results",
      "name": "Compare Configurations",
      "service": "orchestrator",
      "action": "aggregate_results",
      "depends_on": ["baseline-transport", "high-temp-analysis", "enriched-transport"],
      "inputs": {
        "baseline_tbr": "{{ steps.baseline-transport.outputs.tritium_production_rate }}",
        "retention_at_900k": "{{ steps.high-temp-analysis.outputs.retention_fraction }}",
        "enriched_tbr": "{{ steps.enriched-transport.outputs.tritium_production_rate }}",
        "formula": "best_tbr = max(baseline_tbr, enriched_tbr) * (1 - retention_at_900k)"
      },
      "timeout_seconds": 60
    }
  ]
}
```

## What the Legacy Planner Did

1. **Queried the Data service** for available materials in the catalog
2. **Received material options**: Li4SiO4, Li2TiO3, Li2O, FLiBe (with properties like lithium density, melting point)
3. **Included catalog context** in the LLM prompt for informed planning

## What the LLM Considered

The LLM designed a workflow that:

1. **Tests multiple configurations** - baseline vs. Li-6 enriched
2. **Optimizes temperature** - analyzes retention at 900K (higher than default 773K)
3. **Uses more particles** - 2M instead of 1M for better statistics
4. **Compares results** - aggregates to find best TBR

This demonstrates the LLM's domain knowledge about:
- Li-6 enrichment increases tritium production
- Higher temperature reduces tritium retention
- More particles improve Monte Carlo accuracy

# Simple Workflow Example

Run a predefined workflow composition from a JSON file. The Orchestrator launches domain agents, resolves dependencies, and executes steps in order. No LLM involvement—purely mechanical execution.

```mermaid
flowchart LR
    A[Composition JSON] --> B[Orchestrator]
    B --> C[Neutronics Agent]
    B --> D[Chemistry Agent]
    C --> E[Results]
    D --> E
    E --> F[TBR Calculation]
```

**Command:**
```bash
python -m src.main
```

**Sample Output:**

```
============================================================
SPLASH WORKFLOW EXECUTION
============================================================
Composition: Tritium Breeding Ratio Analysis
Version: 1.0.0
============================================================

[Runner] Launching Orchestrator agent...
[Runner] Launching Neutronics agent...
[Runner] Launching Chemistry agent...
[Runner] Registering services with orchestrator...

[Runner] Health check...
  Orchestrator: healthy
  Registered services: ['neutronics', 'chemistry']

[Runner] Executing composition...

============================================================
[Orchestrator] Starting execution: 06d186c6...
[Orchestrator] Composition: Tritium Breeding Ratio Analysis
============================================================

[Orchestrator] Resolved parameters: {'blanket_material': 'Li4SiO4', 'neutron_energy_mev': 14.1, 'temperature_kelvin': 773.0}
[Orchestrator] Execution order: ['geometry-setup', 'neutron-transport', 'chemistry-analysis', 'tbr-calculation']

[Orchestrator] Executing step: geometry-setup
[Orchestrator] Resolved inputs for geometry-setup: {'geometry_type': 'cylindrical_blanket', 'inner_radius_cm': 100, 'thickness_cm': 50, 'material': 'Li4SiO4'}
[Neutronics] Creating cylindrical_blanket geometry with Li4SiO4
[Neutronics] Created geometry 5010b71b...
[Orchestrator] Step geometry-setup completed

[Orchestrator] Executing step: neutron-transport
[Orchestrator] Resolved inputs for neutron-transport: {'geometry_id': '5010b71b-...', 'source_energy_mev': 14.1, 'particles': 1000000, 'tallies': ['tritium_production', 'heat_deposition']}
[Neutronics] Running transport with 1,000,000 particles
[Neutronics] Source energy: 14.1 MeV
[Neutronics] Tallies: ['tritium_production', 'heat_deposition']
[Neutronics] TBR: 1.2145 +/- 0.1%
[Orchestrator] Step neutron-transport completed

[Orchestrator] Executing step: chemistry-analysis
[Orchestrator] Resolved inputs for chemistry-analysis: {'material': 'Li4SiO4', 'temperature_k': 773.0, 'tritium_concentration': 1.2145}
[Chemistry] Analyzing tritium retention in Li4SiO4 at 773.0K
[Chemistry] Retention fraction: 0.1243
[Orchestrator] Step chemistry-analysis completed

[Orchestrator] Executing step: tbr-calculation
[Orchestrator] Aggregating: tbr = tritium_produced * (1 - tritium_retained)
[Orchestrator] Variables: {'tritium_produced': 1.2145, 'tritium_retained': 0.1243}
[Orchestrator] Step tbr-calculation completed

============================================================
[Orchestrator] Execution completed: 06d186c6...
============================================================

============================================================
EXECUTION SUMMARY
============================================================

Execution ID: 06d186c6...
Status: COMPLETED
Started: 2026-03-03T17:45:23.456789+00:00
Completed: 2026-03-03T17:45:27.891234+00:00

Step Results (4 steps):
----------------------------------------

  ✓ geometry-setup: completed
      geometry_id: 5010b71b-1234-5678-abcd-ef1234567890
      cell_count: 3847
      volume_cm3: 47123.89

  ✓ neutron-transport: completed
      tritium_production_rate: 1.2145
      statistical_uncertainty: 0.1
      heat_deposition_w: 662.5

  ✓ chemistry-analysis: completed
      retention_fraction: 0.1243
      diffusion_rate: 0.0043
      release_rate: 0.8757

  ✓ tbr-calculation: completed
      tbr: 1.0635
      tritium_produced: 1.2145
      tritium_retained: 0.1243

============================================================
TRITIUM BREEDING RATIO: 1.0635
Status: SELF-SUFFICIENT (TBR > 1.0)
============================================================
```

## With Parameter Overrides

**Command:**
```bash
python -m src.main --param temperature_kelvin=900 --param blanket_material=Li2TiO3
```

This runs the same workflow but with different blanket material and operating temperature.

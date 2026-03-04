# Autonomous Campaign

Fully autonomous optimization loop. The Director queries available materials, plans a workflow, executes it, analyzes results, and decides what to try next—repeating until the objective is achieved or iteration limit reached. Campaign state is persisted for resumption.

```mermaid
flowchart TB
    A[Objective] --> B[Director]
    B --> C[Query Data Service]
    C --> D[Plan Iteration]
    D --> E[Execute via Orchestrator]
    E --> F[Analyze Results]
    F --> G{Objective Met?}
    G -->|No| H[Adjust Parameters]
    H --> D
    G -->|Yes| I[Campaign Complete]
```

**Command:**
```bash
python -m src.main --campaign "achieve TBR > 1.1" --max-iterations 5
```

**Sample Output:**

```
[Main] Starting campaign: achieve TBR > 1.1
[Main] Constraints: {'max_iterations': 5}
[Runner] Launching agents for campaign...
Using Anthropic provider
[Director] Data service registered

============================================================
[Director] Starting campaign: a3f7b2c1
[Director] Objective: achieve TBR > 1.1
[Director] Max iterations: 5
============================================================

[Director] === Iteration 1 ===
[Director] Querying data service for available materials...
[Data] Querying materials with constraints: {}
[Data] Found 4 matching materials
[Director] Found 4 materials in catalog
[Director] Calling anthropic/claude-3-haiku-20240307...
[Director] Response received (423 chars)
[Director] Executing with parameters: {'temperature_kelvin': 773.0, 'blanket_material': 'Li4SiO4'}

============================================================
[Orchestrator] Starting execution: iter1-9a8b7c6d...
[Orchestrator] Composition: Tritium Breeding Ratio Analysis
============================================================

[... workflow execution ...]

[Orchestrator] Execution completed: iter1-9a8b7c6d...

[Director] Analyzing execution results...
[Director] Analysis complete. Objective achieved: False

[Director] === Iteration 2 ===
[Director] Calling anthropic/claude-3-haiku-20240307...
[Director] Response received (512 chars)

Decision: plan
Reason: TBR 1.047 is below target 1.1. Increasing temperature should reduce retention.
Next parameters: {'temperature_kelvin': 873}

[Director] Executing with parameters: {'temperature_kelvin': 873}

============================================================
[Orchestrator] Starting execution: iter2-2d3e4f5g...
============================================================

[... workflow execution ...]

[Chemistry] Analyzing tritium retention in Li4SiO4 at 873.0K
[Chemistry] Retention fraction: 0.0892

[Orchestrator] Execution completed: iter2-2d3e4f5g...

[Director] Analyzing execution results...
[Director] Analysis complete. Objective achieved: False
TBR: 1.078

[Director] === Iteration 3 ===
[Director] Calling anthropic/claude-3-haiku-20240307...

Decision: plan
Reason: TBR improving (1.047 → 1.078). Continue increasing temperature and try Li-6 enrichment.
Next parameters: {'temperature_kelvin': 923, 'li6_enrichment': 0.30}
Convergence metric: 0.78

[Director] Executing with parameters: {'temperature_kelvin': 923, 'li6_enrichment': 0.30}

[... workflow execution ...]

[Neutronics] TBR: 1.342 +/- 0.1%
[Chemistry] Retention fraction: 0.0654

[Director] Analysis complete. Objective achieved: True
TBR: 1.254

[Director] === Iteration 4 ===
[Director] Calling anthropic/claude-3-haiku-20240307...

Decision: converged
Reason: TBR of 1.254 exceeds target of 1.1 with comfortable margin. Objective achieved.
Convergence metric: 1.0
Iteration notes: Li-6 enrichment to 30% combined with 923K temperature yields optimal TBR.

============================================================
[Director] Campaign complete: converged
[Director] Iterations: 3
[Director] Best TBR: 1.254
[Director] Best parameters: {'temperature_kelvin': 923, 'li6_enrichment': 0.30}
[Director] State saved to: campaigns/campaign-a3f7b2c1.json
============================================================

============================================================
CAMPAIGN RESULT
============================================================
Status: converged
Iterations: 3
Best TBR: 1.254
Best parameters: {'temperature_kelvin': 923, 'li6_enrichment': 0.3}
State saved to: campaigns/campaign-a3f7b2c1.json
```

## Campaign State File

The campaign state is persisted to `campaigns/campaign-a3f7b2c1.json`:

```json
{
  "id": "a3f7b2c1",
  "objective": "achieve TBR > 1.1",
  "constraints": {"max_iterations": 5},
  "status": "converged",
  "iteration": 3,
  "history": [
    {
      "iteration": 1,
      "parameters": {"temperature_kelvin": 773.0, "blanket_material": "Li4SiO4"},
      "result": {"status": "completed", "tbr": 1.047},
      "timestamp": "2026-03-03T18:01:23.456789+00:00"
    },
    {
      "iteration": 2,
      "parameters": {"temperature_kelvin": 873},
      "result": {"status": "completed", "tbr": 1.078},
      "timestamp": "2026-03-03T18:02:45.123456+00:00"
    },
    {
      "iteration": 3,
      "parameters": {"temperature_kelvin": 923, "li6_enrichment": 0.30},
      "result": {"status": "completed", "tbr": 1.254},
      "timestamp": "2026-03-03T18:04:12.789012+00:00"
    }
  ],
  "best_result": {"status": "completed", "tbr": 1.254},
  "best_parameters": {"temperature_kelvin": 923, "li6_enrichment": 0.30},
  "convergence_reason": "TBR of 1.254 exceeds target of 1.1 with comfortable margin. Objective achieved.",
  "created_at": "2026-03-03T18:00:00.000000+00:00",
  "updated_at": "2026-03-03T18:04:15.000000+00:00"
}
```

## What the Director Did

1. **Queried the Data service** at the start of the campaign to get available materials
2. **Received catalog**: Li4SiO4, Li2TiO3, Li2O, FLiBe with properties (lithium density, melting points)
3. **Used catalog context** when deciding which materials and parameters to try
4. **Iteratively optimized** based on results and available options

## What the Director Learned

Across iterations, the Director discovered:

| Iteration | Temperature | Li-6 Enrichment | TBR | Action |
|-----------|-------------|-----------------|-----|--------|
| 1 | 773 K | 7.5% (natural) | 1.047 | Continue |
| 2 | 873 K | 7.5% | 1.078 | Continue |
| 3 | 923 K | 30% | 1.254 | **Converged** |

Key insights:
- Higher temperature reduces tritium retention
- Li-6 enrichment dramatically increases breeding
- Combined optimization achieves 20% margin above target

## Resuming a Campaign

If a campaign is interrupted, it can be resumed:

```bash
python -m src.main --resume campaigns/campaign-a3f7b2c1.json
```

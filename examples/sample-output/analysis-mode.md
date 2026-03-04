# Execution with Analysis

Run a workflow and then have the LLM interpret the results scientifically. After execution, the Director examines outputs and provides plain-language findings, assessment of objectives, and recommendations for improvement.

```mermaid
flowchart LR
    A[Composition] --> B[Orchestrator]
    B --> C[Execute Workflow]
    C --> D[Results]
    D --> E[Director]
    E --> F[LLM Analysis]
    F --> G[Findings & Recommendations]
```

**Command:**
```bash
python -m src.main --analyze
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
[Runner] Launching Data agent...
[Runner] Launching Director agent...
[Runner] Registering services with orchestrator...
[Director] Data service registered

[... workflow execution output same as standard mode ...]

============================================================
[Orchestrator] Execution completed: 7b3f9a2e...
============================================================

[Director] Analyzing execution results...
[Director] Calling anthropic/claude-3-haiku-20240307...
[Director] Response received (892 chars)
[Director] Analysis complete. Objective achieved: True

============================================================
EXECUTION SUMMARY
============================================================

Execution ID: 7b3f9a2e...
Status: COMPLETED

Step Results (4 steps):
----------------------------------------

  ✓ geometry-setup: completed
      geometry_id: a1b2c3d4-...
      volume_cm3: 47123.89

  ✓ neutron-transport: completed
      tritium_production_rate: 1.1847
      statistical_uncertainty: 0.1
      heat_deposition_w: 662.5

  ✓ chemistry-analysis: completed
      retention_fraction: 0.1156
      diffusion_rate: 0.0043

  ✓ tbr-calculation: completed
      tbr: 1.0477

============================================================
TRITIUM BREEDING RATIO: 1.0477
Status: SELF-SUFFICIENT (TBR > 1.0)
============================================================

============================================================
LLM ANALYSIS
============================================================

Summary: The Li4SiO4 blanket configuration achieves a marginally self-sufficient TBR of 1.048, with 11.6% tritium retention at 773K operating temperature. The neutronics simulation shows adequate tritium production but retention losses limit the effective breeding ratio.

Objective achieved: True
Confidence: 0.75

Key findings:
  - Li4SiO4 at 773K shows acceptable tritium retention (11.6%)
  - Baseline TBR of 1.18 reduced to 1.05 after retention losses
  - Statistical uncertainty of 0.1% indicates reliable Monte Carlo results
  - Heat deposition of 662.5W is within typical blanket thermal limits

Recommendations:
  - Increase operating temperature to 850-900K to reduce retention fraction
  - Consider Li-6 enrichment (30-60%) to boost tritium production
  - Add beryllium neutron multiplier for additional TBR margin
  - Increase blanket thickness from 50cm to 60cm for more breeding volume

Suggested parameters for next run: {'temperature_kelvin': 873, 'li6_enrichment': 0.3}
```

## What the LLM Analyzed

The analysis considers:

1. **Scientific interpretation** - Explains what the numbers mean physically
2. **Objective assessment** - Whether TBR > 1.0 was achieved
3. **Confidence level** - How reliable the conclusion is
4. **Key findings** - Specific insights from the data
5. **Recommendations** - Actionable next steps for improvement
6. **Suggested parameters** - Concrete values for the next run

This provides researchers with expert-level interpretation of simulation results without manual analysis.

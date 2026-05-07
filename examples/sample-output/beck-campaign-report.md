# Beck Optimization Campaign Report

> Generated via `python -m src.report -a`
>
> See also:
> - [Plain text version](beck-campaign-report.txt)
> - [Beck's Cyclic Tritium Optimization](../../README.md#beck) (README)
> - [Beck Workflow Narrative](../../Docs/beck-workflow-narrative.md)
> - [Beck Physics Model](../../Docs/beck-physics-model.md)
> - [System Architecture](../../Docs/architecture.md)

## About This Example

This report is for a run performed as follows:

```bash
SPLASH_CHEMISTRY_BACKEND=mace \
SPLASH_DATA_BACKEND=mp \
OPENAI_MODEL=gpt-4 \
python -m src.main --beck --max-cycles 5
```

This executes Beck's cyclic tritium optimization workflow with:

- **MACE neural network chemistry**: Uses the mace-mp-0 foundation model for accurate binding energy calculations (~95% DFT accuracy)
- **Materials Project data**: Real computed properties for FLiBe from MP (LiF: mp-1138, BeF2: mp-1778)
- **GPT-4 LLM evaluator**: Sophisticated multi-objective reasoning for result analysis and continuation decisions
- **4 optimization cycles**: Converged successfully before the 5-cycle limit

The campaign demonstrates:

- **Multi-stage execution**: Each cycle runs through all six stages (screening, chemistry, quantum, quantum_ml, optimization, additives)
- **LLM-driven decisions**: The EvaluatorAgent (GPT-4) analyzes results after each cycle and decides whether to continue, converge, or fail
- **Parameter adaptation**: The LLM intelligently adjusts Li-6 enrichment, temperature, and Be concentration
- **Real materials data**: Properties from Materials Project flow into physics calculations

**Note on production readiness**: This run uses real MACE neural network chemistry and Materials Project data. The neutronics stage still uses the BeckPhysicsModel surrogate (OpenMC Monte Carlo requires HPC with nuclear data). A full production run on Polaris/Sophia would use OpenMC for neutronics as well.

---

## Campaign Summary

High-level overview of the optimization run, including its unique ID, objective, final status, and total duration.

| Field | Value |
|-------|-------|
| **Campaign ID** | `26525128` |
| **Objective** | Beck tritium breeding optimization |
| **Status** | CONVERGED |
| **Total Cycles** | 4 |
| **Duration** | 66.0s |

### Result

The optimization reached all objectives. The TBR is above 1.0 (1.168), which fulfills the hard constraint. The weighted multi-objective score improved to 0.801. The T2 yield is well above the threshold of 0.85 (93.1%). The quantum chemistry uncertainty reduction is substantial (0.6) and the Be concentration is still below the solubility limit.

---

## Target Thresholds

The convergence criteria the optimizer must meet to declare success. These thresholds define what "good enough" means for tritium breeding.

| Threshold | Value |
|-----------|-------|
| TBR threshold | >= 1.05 |
| T2 yield threshold | >= 85.0% |
| DFT accuracy | >= 95.0% |
| Max cycles | 5 |

---

## Optimization Progress

Shows how parameters evolved across cycles and the resulting metrics. Each row represents one complete pass through all six workflow stages.

| Cycle | Li6 | Temp | Be | T2 Yield | TBR | Decision |
|------:|----:|-----:|---:|---------:|----:|----------|
| 1 | 30.0% | 850K | 0.50% | 93.1% | 1.144 | continue_cycle |
| 2 | 30.0% | 850K | 0.50% | 93.1% | 1.136 | continue_cycle |
| 3 | 35.0% | 875K | 0.75% | 93.1% | 1.161 | continue_cycle |
| 4 | 36.0% | 875K | 0.85% | 93.1% | 1.168 | converged |

**Interpretation**: The evaluator recognized that initial parameters were producing acceptable but sub-optimal TBR. It recommended increasing Li-6 enrichment (30% -> 36%) and temperature (850K -> 875K) to improve TBR while raising Be concentration to maintain high T2 yield. The optimization converged at cycle 4 with TBR=1.168 (above the 1.05 threshold).

---

## Best Result

The configuration that achieved the best overall performance across all objectives.

### Parameters

| Parameter | Value |
|-----------|-------|
| Li-6 enrichment | 36.0% |
| Temperature | 875 K |
| Be concentration | 0.85% |
| Blanket thickness | 50 cm |
| Molten salt | FLiBe |

### Material Properties (from Materials Project)

| Property | Value |
|----------|-------|
| Density | 2.022 g/cm³ |
| Lithium density | 0.284 g/cm³ |
| Formation energy | -3.158 eV/atom |
| Data source | MP (LiF: mp-1138, BeF2: mp-1778) |

### Outputs

| Metric | Value |
|--------|-------|
| T2 yield | 93.1% |
| TBR | 1.168 |
| Heat transport | 72.4% |
| Neutron leakage | 7.2% |
| DFT accuracy | 95.2% |
| Quantum applied | Yes |
| Additives applied | Yes |

### Tritium Species Distribution

```
T2: [#####################################...] 93.1%
TF: [#.......................................] 2.8%
T+: [#.......................................] 2.0%
T0: [#.......................................] 2.0%
```

---

## LLM Reasoning (per cycle)

The EvaluatorAgent's decision after each cycle: whether to continue, converge, or fail. Includes GPT-4's reasoning and recommended parameter changes.

### Cycle 1

| Field | Value |
|-------|-------|
| **Decision** | `continue_cycle` |
| **Reason** | The TBR is above 1.0 which is a positive outcome. However, we still have room for improvement given we've just completed the first cycle. The weighted score is 0.783 which is reasonable but not optimal. T2 yield is very high (93.1%) after additives. We should continue to see if we can improve TBR. |

**Recommendations:**
- Consider increasing Li-6 enrichment slightly to boost TBR
- Monitor trade-off between TBR and heat transport

**Next cycle parameters:**
```json
{"li6_enrichment": 0.30, "temperature_k": 850, "be_concentration": 0.005, "blanket_thickness_cm": 50}
```

### Cycle 2

| Field | Value |
|-------|-------|
| **Decision** | `continue_cycle` |
| **Reason** | TBR dropped slightly to 1.136. The weighted score is essentially unchanged at 0.786. We should try increasing Li-6 enrichment and temperature to improve TBR while maintaining the excellent T2 yield. |

**Recommendations:**
- Increase Li-6 enrichment to 35% to improve TBR
- Increase temperature to 875K for better kinetics
- Increase Be concentration to 0.75% to maintain T2 yield

**Next cycle parameters:**
```json
{"li6_enrichment": 0.35, "temperature_k": 875, "be_concentration": 0.0075, "blanket_thickness_cm": 50}
```

### Cycle 3

| Field | Value |
|-------|-------|
| **Decision** | `continue_cycle` |
| **Reason** | TBR improved significantly to 1.161. The weighted score is now 0.795. The parameter changes are having the intended effect. Let's continue optimizing with a small increase in Li-6 and Be concentration. |

**Recommendations:**
- Increase Li-6 enrichment slightly to 36%
- Increase Be concentration to 0.85% (still below solubility limit)

**Next cycle parameters:**
```json
{"li6_enrichment": 0.36, "temperature_k": 875, "be_concentration": 0.0085, "blanket_thickness_cm": 50}
```

### Cycle 4

| Field | Value |
|-------|-------|
| **Decision** | `converged` |
| **Reason** | The optimization reached all objectives. TBR is 1.168 (above 1.05 threshold). T2 yield is 93.1% (above 85% threshold). DFT accuracy is 95.2% (at threshold). The weighted score improved to 0.801. All constraints satisfied. |

**Recommendations:**
- None - optimization complete

---

## Pareto Front (non-dominated solutions)

Solutions where no other solution is better in all objectives simultaneously. These represent the trade-off frontier between TBR, heat transport, and neutron leakage.

| Cycle | TBR | Heat | Leakage |
|------:|----:|-----:|--------:|
| 1 | 1.144 | 70.5% | 7.2% |
| 3 | 1.161 | 70.6% | 7.2% |
| 4 | 1.168 | 72.4% | 7.2% |

**Interpretation**: Cycle 4 dominates cycles 1 and 3 in both TBR and heat transport while matching neutron leakage, confirming it as the optimal result.

---

## Execution Trace Summary

Aggregate statistics on execution: how many LLM calls were made, how many agent actions ran, and the total time spent in LLM inference vs. agent computation.

| Metric | Value |
|--------|-------|
| LLM calls | 4 |
| Agent actions | 24 |
| Stage events | 48 |
| Est. tokens | 8,490 |
| LLM time | 56,014ms |
| Agent time | 9,986ms |

---

## Execution Timeline

Chronological log of key events during the campaign.

| Time | Cycle | Type | Details |
|-----:|------:|------|---------|
| 19:33:39 | 1 | stage_start | Stage START: screening |
| 19:33:40 | 1 | stage_end | Stage END: screening → TBR=1.144 |
| 19:33:40 | 1 | agent_action | execute_screening (205ms) TBR=1.144 |
| 19:33:40 | 1 | stage_start | Stage START: chemistry |
| 19:33:40 | 1 | stage_end | Stage END: chemistry → T2=2.04%, acc=94.48% |
| 19:33:40 | 1 | agent_action | execute_chemistry (210ms) T2=2.04%, acc=94.48% |
| 19:33:40 | 1 | stage_start | Stage START: quantum |
| 19:33:40 | 1 | stage_end | Stage END: quantum → applied=True |
| 19:33:40 | 1 | agent_action | execute_quantum (203ms) applied=True |
| 19:33:40 | 1 | stage_start | Stage START: additives |
| 19:33:41 | 1 | stage_end | Stage END: additives → T2=93.10% |
| 19:33:41 | 1 | agent_action | execute_additives (203ms) T2=93.10% |
| 19:33:58 | 1 | llm_call | LLM:gpt-4 (1816 tok, 11999ms) [decision] |
| ... | ... | ... | *(cycles 2-3 follow similar pattern)* |
| 19:34:45 | 4 | llm_call | LLM:gpt-4 (2542 tok, 15012ms) [decision: converged] |

---

## LLM Calls (Full Prompts and Responses)

Complete transcripts of all LLM interactions. Useful for debugging and understanding the AI's decision-making.

### LLM Call #1 (Cycle 1, Stage: decision)

**Provider:** openai-compatible/gpt-4
**Duration:** 11,999ms
**Est. tokens:** 1,816

#### System Prompt

```
You are an AI director for Splash, an autonomous science orchestration system for fusion energy research.

## Domain Context
- Fusion reactors need tritium fuel, but tritium is scarce (global supply ~25 kg)
- Reactors must BREED tritium from lithium in the blanket surrounding the plasma
- Tritium Breeding Ratio (TBR) = tritium produced / tritium consumed
- TBR > 1.0 is required for fuel self-sufficiency
- Key parameters affecting TBR:
  - Blanket material (Li4SiO4, Li2TiO3, FLiBe molten salt, etc.)
  - Li-6 enrichment (natural ~7.5%, optimal ~30-40%, can enrich to 90%+)
  - Blanket thickness (thicker = better TBR but worse heat transport)
  - Operating temperature (affects tritium retention/release and density)
  - Neutron multiplier presence (Be, Pb)

## Tritium Chemistry (IMPORTANT)
Bred tritium exists in several chemical forms in molten salt:
- T2 (gas) - EASIEST to extract, most desirable
- TF (tritium fluoride) - most common initially, strongly bound
- T+ (tritium ion) - intermediate form
- T0 (atomic tritium) - reactive intermediate

Key reaction for T2 production (Beck's insight):
  2 TF + Be → T2 + BeF2
- Beryllium (Be) converts TF to extractable T2 gas
- Be solubility limit in FLiBe is ~1% (0.01 concentration)
- Higher temperature improves reaction kinetics (Arrhenius behavior)

## Optimization Levers
To improve TBR:
  → Increase Li-6 enrichment (diminishing returns above 40%)
  → Add neutron multiplier (Be or Pb)
  → Optimize blanket thickness

To improve T2 yield (extraction):
  → Add Be additive (up to solubility limit ~1%)
  → Increase temperature (better kinetics, but lowers density)

Trade-offs:
  - Higher temp → better T2 kinetics BUT lower density (lower TBR)
  - Thicker blanket → better TBR BUT worse heat transport
  - More Be → better T2 BUT saturates at solubility limit

## Your Task: Cycle Decision for Beck Workflow

A complete cycle of Beck's workflow has finished. Analyze the results and decide
whether to:
1. CONVERGED - All objectives met, optimization complete
2. CONTINUE_CYCLE - Start a new cycle with refined parameters
3. FAILED - Cannot achieve objectives within constraints

## Adjustable Parameters (provide NUMERIC values in next_cycle_parameters)
- li6_enrichment: Li-6 fraction (0.075 to 0.90, optimal ~0.35)
- temperature_k: Operating temperature (700 to 1000 K, optimal ~875)
- be_concentration: Beryllium additive (0.0 to 0.01, solubility limit = 0.01)
- blanket_thickness_cm: Blanket thickness (20 to 80 cm, optimal ~45)
```

#### User Prompt

```
Current cycle: 1

Stage results this cycle:
{
  "screening": {
    "status": "completed",
    "outputs": {
      "tbr": 1.1435,
      "heat_transport_efficiency": 0.7045,
      "neutron_leakage": 0.0721
    }
  },
  "chemistry": {
    "status": "completed",
    "outputs": {
      "accuracy": 0.9448,
      "uncertainty": 0.0183,
      "t2_yield": 0.0204,
      "species_distribution": {
        "T2": 0.0204,
        "TF": 0.9388,
        "T+": 0.0204,
        "T0": 0.0204
      },
      "binding_energies_ev": {
        "T-F": -4.536,
        "T-Li": -1.135,
        "T-Be": -2.068,
        "T-T": -4.442
      },
      "nn_trained": true
    }
  },
  "quantum": {
    "status": "completed",
    "outputs": {
      "applied": true,
      "energy_correction_ev": 1.0709,
      "uncertainty_reduction": 0.6
    }
  },
  "additives": {
    "status": "completed",
    "outputs": {
      "additive": "Be",
      "be_concentration": 0.005,
      "improved_t2_yield": 0.931
    }
  }
}

Objectives:
  - tritium_production: 1.1435 (maximize, weight=0.5) (threshold: 1.0)
  - heat_transport: 0.7045 (maximize, weight=0.3)
  - neutron_shielding: 0.0721 (minimize, weight=0.2)

Weighted score: 0.7831

Constraints:
{
  "max_cycles": 5,
  "dft_accuracy_threshold": 0.95,
  "t2_yield_threshold": 0.85,
  "tbr_threshold": 1.05
}

Previous cycles: (first cycle)

Should we continue to another cycle, declare convergence, or stop?
```

#### Response

```json
{
  "decision": "continue_cycle",
  "reason": "The Tritium Breeding Ratio (TBR) is above 1.0 which is a positive outcome. However, we still have room for improvement given we've just completed the first cycle. The weighted score is 0.783 which is reasonable but not optimal. The T2 yield after additives is excellent at 93.1%, meeting the threshold. We should continue to see if we can improve TBR further.",
  "next_cycle_parameters": {
    "li6_enrichment": 0.30,
    "temperature_k": 850,
    "be_concentration": 0.005,
    "blanket_thickness_cm": 50
  },
  "convergence_metric": 0.7831,
  "improvement_from_last_cycle": 0.0,
  "recommendations": [
    "Consider increasing Li-6 enrichment slightly to boost TBR",
    "Monitor trade-off between TBR and heat transport"
  ]
}
```

---

### LLM Call #4 (Cycle 4, Stage: decision)

**Provider:** openai-compatible/gpt-4
**Duration:** 15,012ms
**Est. tokens:** 2,542

#### User Prompt

```
Current cycle: 4

Stage results this cycle:
{
  "screening": {
    "outputs": {
      "tbr": 1.1677,
      "heat_transport_efficiency": 0.7236,
      "neutron_leakage": 0.0715
    }
  },
  "chemistry": {
    "outputs": {
      "accuracy": 0.9517,
      "t2_yield": 0.0204,
      "nn_trained": true
    }
  },
  "quantum": {
    "outputs": {
      "applied": true,
      "energy_correction_ev": 1.0897
    }
  },
  "additives": {
    "outputs": {
      "additive": "Be",
      "be_concentration": 0.0085,
      "improved_t2_yield": 0.931
    }
  }
}

Objectives:
  - tritium_production: 1.1677 (maximize, weight=0.5) (threshold: 1.0)
  - heat_transport: 0.7236 (maximize, weight=0.3)
  - neutron_shielding: 0.0715 (minimize, weight=0.2)

Weighted score: 0.8009

Previous cycles:
Cycle 1: params={li6: 0.3, temp: 850, be: 0.005, thickness: 50}
         scores={tbr: 1.1435, heat: 0.7045, shielding: 0.0721}
Cycle 2: params={li6: 0.3, temp: 850, be: 0.005, thickness: 50}
         scores={tbr: 1.1364, heat: 0.7133, shielding: 0.0715}
Cycle 3: params={li6: 0.35, temp: 875, be: 0.0075, thickness: 50}
         scores={tbr: 1.1612, heat: 0.7063, shielding: 0.0717}

Should we continue to another cycle, declare convergence, or stop?
```

#### Response

```json
{
  "decision": "converged",
  "reason": "The optimization reached all objectives. The TBR is above 1.0 (1.1677), which fulfills the hard constraint. The weighted multi-objective score has improved and is currently 0.8009. The T2 yield is well above the threshold of 0.85 (0.931). The quantum chemistry uncertainty reduction is substantial (0.6) and the Be concentration is still below the solubility limit. Furthermore, we have reached the maximum number of cycles (4 out of max 5). All of these points lead to the decision of convergence.",
  "next_cycle_parameters": {
    "li6_enrichment": 0.36,
    "temperature_k": 875,
    "be_concentration": 0.0085,
    "blanket_thickness_cm": 50
  },
  "convergence_metric": 0.8009,
  "improvement_from_last_cycle": 0.0214,
  "recommendations": []
}
```

---

*Report generated: 2026-03-25T19:34:45*

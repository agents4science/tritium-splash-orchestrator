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
python -m src.main --beck --max-cycles 2
```

This executes Beck's cyclic tritium optimization workflow with a 2-cycle limit. The run demonstrates:

- **Multi-stage execution**: Each cycle runs through all six stages (screening, chemistry, quantum, quantum_ml, optimization, additives)
- **LLM-driven decisions**: The DirectorAgent (using GPT-4o-mini) analyzes results after each cycle and decides whether to continue, converge, or fail
- **Parameter adaptation**: The LLM recommends parameter changes between cycles (Li-6 enrichment, temperature, Be concentration)
- **Execution tracing**: Full logging of agent actions, stage events, and LLM prompts/responses

**Note on surrogate physics**: The domain agents (Neutronics, Chemistry, Quantum, Data) use dummy implementations with the `BeckPhysicsModel`—a surrogate that produces physically-motivated results without requiring actual HPC simulations or quantum hardware. The surrogate has discoverable optima and realistic trade-offs, enabling meaningful optimization behavior. See [Beck Physics Model](../../Docs/beck-physics-model.md) for details. The DirectorAgent and OrchestratorAgent are production-ready with real LLM integration.

The campaign "failed" because it reached the max cycles limit before achieving the TBR threshold of 1.05—a realistic outcome that shows the optimization attempting to improve but running out of iterations. With more cycles allowed, the optimizer would continue refining parameters.

---

## Campaign Summary

High-level overview of the optimization run, including its unique ID, objective, final status, and total duration.

| Field | Value |
|-------|-------|
| **Campaign ID** | `2d7b3ab2` |
| **Objective** | Beck tritium breeding optimization |
| **Status** | FAILED |
| **Total Cycles** | 2 |
| **Duration** | 14.9s |

### Result

Although TBR is above the hard constraint of 1.0, it has not reached the TBR threshold of 1.05 for self-sufficiency. Other objectives have not shown enough improvement to justify another cycle given the max cycles limit has been reached.

---

## Target Thresholds

The convergence criteria the optimizer must meet to declare success. These thresholds define what "good enough" means for tritium breeding.

| Threshold | Value |
|-----------|-------|
| TBR threshold | >= 1.05 |
| T2 yield threshold | >= 85.0% |
| DFT accuracy | >= 95.0% |
| Max cycles | 2 |

---

## Optimization Progress

Shows how parameters evolved across cycles and the resulting metrics. Each row represents one complete pass through all six workflow stages.

| Cycle | Li6 | Temp | Be | T2 Yield | TBR | Decision |
|------:|----:|-----:|---:|---------:|----:|----------|
| 1 | 30.0% | 850K | 0.50% | 73.6% | 1.143 | continue_cycle |
| 2 | 35.0% | 875K | 1.00% | 74.2% | 1.126 | failed |

---

## Best Result

The configuration that achieved the best overall performance across all objectives. This may not be the final cycle if a previous iteration scored higher.

### Parameters

| Parameter | Value |
|-----------|-------|
| Li-6 enrichment | 30.0% |
| Temperature | 850 K |
| Be concentration | 0.50% |
| Blanket thickness | 50 cm |
| Molten salt | FLiBe |

### Outputs

| Metric | Value |
|--------|-------|
| T2 yield | 73.6% |
| TBR | 1.1435 |
| Heat transport | 70.5% |
| Neutron leakage | 7.2% |
| DFT accuracy | 85.6% |
| Quantum applied | Yes |
| Additives applied | Yes |

### Tritium Species Distribution

```
T2: [#############################...........] 73.6%
TF: [#.......................................] 3.7%
T+: [####....................................] 10.0%
T0: [#####...................................] 12.7%
```

---

## LLM Reasoning (per cycle)

The DirectorAgent's decision after each cycle: whether to continue, converge, or fail. Includes the LLM's reasoning and recommended parameter changes for the next iteration.

### Cycle 1

| Field | Value |
|-------|-------|
| **Decision** | `continue_cycle` |
| **Reason** | While TBR is above 1.0, it does not meet the stringent requirement of > 1.05. The weighted multi-objective score is decent but not above a threshold for convergence. Additionally, we are only on the first cycle and have room for improvement within the two-cycle limit. |

**Recommendations:**
- Increase Li-6 enrichment to 35% for better TBR.
- Increase operating temperature to improve T2 yield and kinetics.
- Increase beryllium concentration to the solubility limit to maximize T2 extraction.

**Next cycle parameters:**
```json
{"li6_enrichment": 0.35, "temperature_k": 875, "be_concentration": 0.01, "blanket_thickness_cm": 45}
```

### Cycle 2

| Field | Value |
|-------|-------|
| **Decision** | `failed` |
| **Reason** | Although TBR is above the hard constraint of 1.0, it has not reached the TBR threshold of 1.05 for self-sufficiency. Other objectives have not shown enough improvement to justify another cycle given the max cycles limit has been reached. |

**Recommendations:**
- Increase Li-6 enrichment to enhance TBR.
- Reassess blanket thickness for better performance in future iterations.

---

## Pareto Front (non-dominated solutions)

Solutions where no other solution is better in all objectives simultaneously. These represent the trade-off frontier between TBR, heat transport, and neutron leakage.

| Cycle | TBR | Heat | Leakage |
|------:|----:|-----:|--------:|
| 1 | 1.1435 | 70.5% | 7.2% |
| 2 | 1.1264 | 73.4% | 8.2% |

---

## Execution Trace Summary

Aggregate statistics on execution: how many LLM calls were made, how many agent actions ran, and the total time spent in LLM inference vs. agent computation.

| Metric | Value |
|--------|-------|
| LLM calls | 2 |
| Agent actions | 12 |
| Stage events | 24 |
| Est. tokens | 3,394 |
| LLM time | 12,448ms |
| Agent time | 2,428ms |

---

## Execution Timeline

Chronological log of all events during the campaign: stage starts/ends, agent actions with durations, and LLM calls with token counts.

| Time | Cycle | Type | Details |
|-----:|------:|------|---------|
| 01:41:23 | 1 | stage_start | Stage START: screening |
| 01:41:23 | 1 | stage_end | Stage END: screening → TBR=1.143 |
| 01:41:23 | 1 | agent_action | execute_screening (201ms) TBR=1.143 |
| 01:41:23 | 1 | stage_start | Stage START: chemistry |
| 01:41:23 | 1 | stage_end | Stage END: chemistry → T2=12.48%, acc=85.58% |
| 01:41:23 | 1 | agent_action | execute_chemistry (201ms) T2=12.48%, acc=85.58% |
| 01:41:23 | 1 | stage_start | Stage START: quantum |
| 01:41:24 | 1 | stage_end | Stage END: quantum → applied=True |
| 01:41:24 | 1 | agent_action | execute_quantum (201ms) applied=True |
| 01:41:24 | 1 | stage_start | Stage START: quantum_ml |
| 01:41:24 | 1 | stage_end | Stage END: quantum_ml → completed |
| 01:41:24 | 1 | agent_action | execute_quantum_ml (201ms) completed |
| 01:41:24 | 1 | stage_start | Stage START: optimization |
| 01:41:24 | 1 | stage_end | Stage END: optimization → TBR=1.000, T2=12.48% |
| 01:41:24 | 1 | agent_action | execute_optimization (201ms) TBR=1.000, T2=12.48% |
| 01:41:24 | 1 | stage_start | Stage START: additives |
| 01:41:24 | 1 | stage_end | Stage END: additives → T2=73.59% |
| 01:41:24 | 1 | agent_action | execute_additives (202ms) T2=73.59% |
| 01:41:31 | 1 | llm_call | LLM:gpt-4o-mini (1661 tok, 6491ms) [decision] |
| 01:41:31 | 2 | stage_start | Stage START: screening |
| 01:41:31 | 2 | stage_end | Stage END: screening → TBR=1.126 |
| 01:41:31 | 2 | agent_action | execute_screening (206ms) TBR=1.126 |
| 01:41:31 | 2 | stage_start | Stage START: chemistry |
| 01:41:31 | 2 | stage_end | Stage END: chemistry → T2=12.72%, acc=86.56% |
| 01:41:31 | 2 | agent_action | execute_chemistry (201ms) T2=12.72%, acc=86.56% |
| 01:41:31 | 2 | stage_start | Stage START: quantum |
| 01:41:31 | 2 | stage_end | Stage END: quantum → applied=True |
| 01:41:31 | 2 | agent_action | execute_quantum (201ms) applied=True |
| 01:41:31 | 2 | stage_start | Stage START: quantum_ml |
| 01:41:32 | 2 | stage_end | Stage END: quantum_ml → completed |
| 01:41:32 | 2 | agent_action | execute_quantum_ml (210ms) completed |
| 01:41:32 | 2 | stage_start | Stage START: optimization |
| 01:41:32 | 2 | stage_end | Stage END: optimization → TBR=1.000, T2=12.72% |
| 01:41:32 | 2 | agent_action | execute_optimization (201ms) TBR=1.000, T2=12.72% |
| 01:41:32 | 2 | stage_start | Stage START: additives |
| 01:41:32 | 2 | stage_end | Stage END: additives → T2=74.19% |
| 01:41:32 | 2 | agent_action | execute_additives (201ms) T2=74.19% |
| 01:41:38 | 2 | llm_call | LLM:gpt-4o-mini (1733 tok, 5957ms) [decision] |

---

## LLM Calls (Full Prompts and Responses)

Complete transcripts of all LLM interactions, including the system prompt (domain context and instructions), user prompt (current results and history), and the model's JSON response. Useful for debugging and understanding the AI's decision-making.

### LLM Call #1 (Cycle 1, Stage: decision)

**Provider:** openai-compatible/gpt-4o-mini
**Duration:** 6,491ms
**Est. tokens:** 1,661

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
      "neutron_leakage": 0.0721,
      "li_density_g_cm3": 0.4432,
      "needs_multiplier": false
    }
  },
  "chemistry": {
    "status": "completed",
    "outputs": {
      "accuracy": 0.8558,
      "uncertainty": 0.0529,
      "t2_yield": 0.1248,
      "species_distribution": {
        "T2": 0.1248,
        "TF": 0.648,
        "T+": 0.1,
        "T0": 0.1272
      }
    }
  },
  "quantum": {
    "status": "completed",
    "outputs": {
      "applied": true,
      "energy_correction_ev": 1.0825,
      "uncertainty_reduction": 0.6
    }
  },
  "additives": {
    "status": "completed",
    "outputs": {
      "additive": "Be",
      "additive_applied": true,
      "be_concentration": 0.005,
      "improved_t2_yield": 0.7359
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
  "max_cycles": 2,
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
  "reason": "While TBR is above 1.0, it does not meet the stringent requirement of > 1.05. The weighted multi-objective score is decent but not above a threshold for convergence. Additionally, we are only on the first cycle and have room for improvement within the two-cycle limit.",
  "next_cycle_parameters": {
    "li6_enrichment": 0.35,
    "temperature_k": 875,
    "be_concentration": 0.01,
    "blanket_thickness_cm": 45
  },
  "convergence_metric": 0.7831,
  "improvement_from_last_cycle": 0.0,
  "recommendations": [
    "Increase Li-6 enrichment to 35% for better TBR.",
    "Increase operating temperature to improve T2 yield and kinetics.",
    "Increase beryllium concentration to the solubility limit to maximize T2 extraction."
  ]
}
```

---

### LLM Call #2 (Cycle 2, Stage: decision)

**Provider:** openai-compatible/gpt-4o-mini
**Duration:** 5,957ms
**Est. tokens:** 1,733

#### User Prompt

```
Current cycle: 2

Stage results this cycle:
{
  "screening": {
    "outputs": {
      "tbr": 1.1264,
      "heat_transport_efficiency": 0.7342,
      "neutron_leakage": 0.0821
    }
  },
  "chemistry": {
    "outputs": {
      "accuracy": 0.8656,
      "t2_yield": 0.1272
    }
  },
  "quantum": {
    "outputs": {
      "applied": true,
      "energy_correction_ev": 1.0969
    }
  },
  "additives": {
    "outputs": {
      "additive": "Be",
      "be_concentration": 0.01,
      "improved_t2_yield": 0.7419
    }
  }
}

Objectives:
  - tritium_production: 1.1264 (maximize, weight=0.5) (threshold: 1.0)
  - heat_transport: 0.7342 (maximize, weight=0.3)
  - neutron_shielding: 0.0821 (minimize, weight=0.2)

Weighted score: 0.7835

Previous cycles:
Cycle 1: params={li6: 0.3, temp: 850, be: 0.005, thickness: 50}
         scores={tbr: 1.1435, heat: 0.7045, shielding: 0.0721}

Should we continue to another cycle, declare convergence, or stop?
```

#### Response

```json
{
  "decision": "failed",
  "reason": "Although TBR is above the hard constraint of 1.0, it has not reached the TBR threshold of 1.05 for self-sufficiency. Other objectives have not shown enough improvement to justify another cycle given the max cycles limit has been reached.",
  "next_cycle_parameters": {
    "li6_enrichment": 0.35,
    "temperature_k": 875,
    "be_concentration": 0.01,
    "blanket_thickness_cm": 45
  },
  "convergence_metric": 0.7835,
  "improvement_from_last_cycle": -0.0222,
  "recommendations": [
    "Increase Li-6 enrichment to enhance TBR.",
    "Reassess blanket thickness for better performance in future iterations."
  ]
}
```

---

*Report generated: 2026-03-23T20:43:49*

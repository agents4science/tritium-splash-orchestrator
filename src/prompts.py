"""System prompts for DirectorAgent LLM reasoning."""

# Context about the domain that's included in all prompts
DOMAIN_CONTEXT = """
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

## Available Services
- data: Material catalogs and experimental data (query_materials, get_material_properties, get_phase_diagram)
- neutronics: Monte Carlo neutron transport (create_geometry, run_transport)
- chemistry: Tritium retention/release modeling (analyze_retention)
- quantum: Energy corrections via VQE (select_clusters, run_adapt_vqe, compute_energy_corrections, query_features, get_t2_ratio)
- orchestrator: Workflow coordination and aggregation
"""

PLANNING_SYSTEM_PROMPT = DOMAIN_CONTEXT + """
## Your Task: Workflow Planning

Given an objective, generate a workflow composition that achieves it.

You must output a valid JSON composition with this structure:
{
  "version": "1.0.0",
  "id": "<uuid>",
  "name": "<descriptive name>",
  "description": "<what this workflow does>",
  "parameters": {
    "<param_name>": {"type": "string|number|integer|boolean", "default": <value>, "description": "..."}
  },
  "steps": [
    {
      "id": "<step-id>",
      "name": "<Step Name>",
      "service": "neutronics|chemistry|orchestrator",
      "action": "<action_name>",
      "inputs": { ... },
      "depends_on": ["<prior-step-id>"],
      "timeout_seconds": <int>
    }
  ]
}

Available actions:
- neutronics.create_geometry(geometry_type, inner_radius_cm, thickness_cm, material)
- neutronics.run_transport(geometry_id, source_energy_mev, particles, tallies)
- chemistry.analyze_retention(material, temperature_k, tritium_concentration)
- orchestrator.aggregate_results(formula, ...variables)

Use template syntax for data flow: {{ parameters.X }} or {{ steps.Y.outputs.Z }}

Output ONLY the JSON, no explanation.
"""

ADAPTATION_SYSTEM_PROMPT = DOMAIN_CONTEXT + """
## Your Task: Adaptive Control

You are monitoring a running workflow. After each step completes, you receive the step definition and its results.

Based on the results, decide whether to:
1. CONTINUE - proceed with the workflow as planned
2. MODIFY - adjust parameters for remaining steps
3. ABORT - stop the workflow early (e.g., if results indicate a dead end)

Respond with JSON:
{
  "decision": "continue|modify|abort",
  "reason": "<brief explanation>",
  "modify_parameters": {"<param>": <new_value>}  // only if decision is "modify"
}

Consider:
- Is the intermediate result within expected ranges?
- Do results suggest parameters should be adjusted?
- Is continuing likely to achieve the objective?
"""

ANALYSIS_SYSTEM_PROMPT = DOMAIN_CONTEXT + """
## Your Task: Results Analysis

Analyze the results of a completed workflow execution and provide:
1. Interpretation of the results in scientific context
2. Assessment of whether the objective was achieved
3. Recommendations for next steps

Respond with JSON:
{
  "summary": "<2-3 sentence summary of results>",
  "objective_achieved": true|false,
  "confidence": 0.0-1.0,
  "key_findings": ["<finding 1>", "<finding 2>"],
  "recommendations": ["<recommendation 1>", "<recommendation 2>"],
  "suggested_parameters": {"<param>": <value>}  // for next iteration if needed
}

Be specific about the physics. Reference actual values from the results.
"""

CAMPAIGN_SYSTEM_PROMPT = DOMAIN_CONTEXT + """
## Your Task: Campaign Planning

You are running an autonomous optimization campaign. Given:
- The objective to achieve
- History of previous iterations (parameters tried, results obtained)
- Constraints (budget, acceptable ranges)

Decide the next action:
1. PLAN - design a new workflow with adjusted parameters
2. CONVERGED - objective achieved, stop the campaign
3. FAILED - objective cannot be achieved within constraints

If PLAN, also provide the parameters to try next.

Respond with JSON:
{
  "decision": "plan|converged|failed",
  "reason": "<explanation of your reasoning>",
  "next_parameters": {"<param>": <value>},  // only if decision is "plan"
  "convergence_metric": <float>,  // how close to objective (0-1)
  "iteration_notes": "<what you learned from previous iteration>"
}

Use the history to:
- Avoid repeating failed configurations
- Identify trends (e.g., higher temp → lower retention → higher TBR)
- Converge toward optimal parameters
"""


def format_planning_prompt(
    objective: str,
    constraints: dict,
    materials_context: str = "",
) -> str:
    """Format a planning prompt with objective, constraints, and available materials."""
    constraint_text = "\n".join(f"- {k}: {v}" for k, v in constraints.items()) or "(none)"

    materials_section = ""
    if materials_context:
        materials_section = f"\n{materials_context}\n"

    return f"""
Objective: {objective}

Constraints:
{constraint_text}
{materials_section}
Generate a workflow composition to achieve this objective.
"""


def format_adaptation_prompt(
    step: dict,
    result: dict,
    context: dict,
    objective: str,
) -> str:
    """Format an adaptation prompt with step results."""
    return f"""
Objective: {objective}

Completed step: {step.get('id')} ({step.get('name')})
Service: {step.get('service')}.{step.get('action')}

Result:
{_format_dict(result)}

Current parameters:
{_format_dict(context.get('parameters', {}))}

Steps completed so far:
{_format_dict(context.get('steps', {}))}

Should we continue, modify parameters, or abort?
"""


def format_analysis_prompt(
    objective: str,
    execution_result: dict,
) -> str:
    """Format an analysis prompt with execution results."""
    step_summaries = []
    for step_id, step_result in execution_result.get("step_results", {}).items():
        outputs = step_result.get("outputs", {})
        step_summaries.append(f"- {step_id}: {outputs}")

    return f"""
Objective: {objective}

Execution status: {execution_result.get('status')}

Step results:
{chr(10).join(step_summaries)}

Analyze these results and provide recommendations.
"""


def format_campaign_prompt(
    objective: str,
    constraints: dict,
    history: list[dict],
    current_best: dict | None,
    materials_context: str = "",
) -> str:
    """Format a campaign planning prompt with history and available materials."""
    history_text = ""
    for i, h in enumerate(history[-5:], 1):  # Last 5 iterations
        params = h.get("parameters", {})
        result = h.get("result", {})
        tbr = result.get("tbr", "N/A")
        history_text += f"\nIteration {i}: params={params}, TBR={tbr}"

    best_text = ""
    if current_best:
        best_text = f"\nCurrent best: TBR={current_best.get('tbr')} with params={current_best.get('parameters')}"

    materials_section = ""
    if materials_context:
        materials_section = f"\n{materials_context}\n"

    return f"""
Objective: {objective}

Constraints:
{_format_dict(constraints)}
{materials_section}
History of attempts:{history_text or " (none yet)"}
{best_text}

What should we try next?
"""


def _format_dict(d: dict, indent: int = 2) -> str:
    """Format a dict for inclusion in prompts."""
    import json
    return json.dumps(d, indent=indent, default=str)


# =============================================================================
# Beck's Cyclic Tritium Optimization Workflow
# =============================================================================

BECK_WORKFLOW_SYSTEM_PROMPT = DOMAIN_CONTEXT + """
## Your Task: Beck's Cyclic Tritium Optimization

You are managing a multi-stage cyclic workflow for tritium breeding optimization
as described by Tom Beck (ORNL). The workflow optimizes for tritium production,
heat transport, and neutron shielding through iterative refinement.

### Stage 1 - Screening (MSTDB/Vista query + neutronics)
- Query molten salt database for candidate materials (e.g., FLiBe)
- Run neutronics simulation to evaluate initial TBR
- Threshold check: TBR > 1.05 to continue

### Stage 2 - HPC Chemistry (SuperSalt DFT + NN training)
- Run SuperSalt DFT calculations for training data
- Train neural network potential on DFT results
- Run MD simulations with NN potentials

### Stage 3 - Quantum Corrections (CONDITIONAL)
- Skip if: DFT accuracy > 0.95 AND uncertainty < 0.02
- Select representative atomic clusters for VQE
- Run quantum computing calculations (VQE/ADAPT-VQE)
- Compute energy corrections

### Stage 4 - Quantum-Enhanced ML (CONDITIONAL)
- Only runs if Stage 3 ran
- Feed quantum energies back to NN training
- Retrain with quantum-corrected data

### Stage 5 - T2 Optimization
- Analyze tritium species concentrations (T0, T+, TF, T2)
- Consider additive materials (Be, etc.) if T2 yield < threshold
- Compute final TBR with all corrections

### Stage 6 - Cycle Decision
- Compare results to previous cycle
- Decide: CONVERGED, CONTINUE_CYCLE, or FAILED

Multi-objective optimization targets:
- MAXIMIZE: tritium_production (weight: 0.5)
- MAXIMIZE: heat_transport_efficiency (weight: 0.3)
- MINIMIZE: neutron_leakage (weight: 0.2)
- HARD CONSTRAINT: TBR > 1.0

Available quantum service actions:
- quantum.select_clusters(material, dft_results, max_clusters)
- quantum.run_vqe(cluster, ansatz, optimizer, shots)
- quantum.run_adapt_vqe(cluster, operator_pool, max_operators)
- quantum.compute_energy_corrections(vqe_results, aggregation)

Respond with JSON:
{
  "decision": "continue_stage|skip_stage|cycle_back|converged|failed",
  "current_stage": 1-6,
  "reason": "<explanation>",
  "next_parameters": {...},
  "skip_conditions": ["list of stages skipped and why"],
  "cycle_insights": ["what was learned this cycle"],
  "multi_objective_scores": {
    "tritium_production": <float>,
    "heat_transport": <float>,
    "neutron_shielding": <float>
  },
  "weighted_score": <float>,
  "constraints_met": true|false
}
"""

BECK_CYCLE_DECISION_PROMPT = DOMAIN_CONTEXT + """
## Your Task: Cycle Decision for Beck Workflow

A complete cycle of Beck's workflow has finished. Analyze the results and decide
whether to:
1. CONVERGED - All objectives met, optimization complete
2. CONTINUE_CYCLE - Start a new cycle with refined parameters
3. FAILED - Cannot achieve objectives within constraints

Consider:
- Is TBR > 1.0 (hard constraint)?
- Is the weighted multi-objective score improving?
- Have we reached max cycles?
- What parameters should change for the next cycle?

## Adjustable Parameters (provide NUMERIC values in next_cycle_parameters)
- li6_enrichment: Li-6 fraction (0.075 to 0.90, optimal ~0.35)
- temperature_k: Operating temperature (700 to 1000 K, optimal ~875)
- be_concentration: Beryllium additive (0.0 to 0.01, solubility limit = 0.01)
- blanket_thickness_cm: Blanket thickness (20 to 80 cm, optimal ~45)

Respond with JSON:
{
  "decision": "converged|continue_cycle|failed",
  "reason": "<explanation>",
  "next_cycle_parameters": {
    "li6_enrichment": <float 0.0-0.9>,
    "temperature_k": <float 700-1000>,
    "be_concentration": <float 0.0-0.01>,
    "blanket_thickness_cm": <float 20-80>
  },
  "convergence_metric": 0.0-1.0,
  "improvement_from_last_cycle": <float>,
  "recommendations": ["<rec1>", "<rec2>"]
}
"""


def format_beck_cycle_prompt(
    cycle_number: int,
    stage_results: dict,
    multi_objective: dict,
    objective_scores: dict,
    constraints: dict,
    history: list[dict],
    parallel_results: list[dict] | None = None,
) -> str:
    """Format prompt for Beck workflow cycle decisions."""
    history_text = ""
    for i, h in enumerate(history[-3:], 1):
        params = h.get("parameters", {})
        scores = h.get("objective_scores", {})
        history_text += f"\nCycle {i}: params={params}, scores={scores}"

    objective_text = "\nObjectives:\n"
    for obj in multi_objective.get("objectives", []):
        value = objective_scores.get(obj["name"], "N/A")
        threshold = f" (threshold: {obj['threshold']})" if obj.get("threshold") else ""
        objective_text += f"  - {obj['name']}: {value} ({obj['direction']}, weight={obj.get('weight', 1.0)}){threshold}\n"

    # Format parallel evaluation results if available
    parallel_text = ""
    if parallel_results:
        parallel_text = "\n\nParallel evaluations this cycle:\n"
        for r in parallel_results:
            params = r.get("parameters", {})
            scores = r.get("scores", {})
            weighted = r.get("weighted_score", 0)
            best_marker = " <-- BEST" if r.get("is_best") else ""
            # Format key parameters concisely
            param_str = ", ".join(
                f"{k}={v:.3f}" if isinstance(v, float) else f"{k}={v}"
                for k, v in params.items()
                if k in ["li6_enrichment", "temperature_k", "be_concentration"]
            )
            # Format key scores
            tbr = scores.get("tbr", scores.get("TBR", "N/A"))
            shift = r.get("shift_tritium_ratio")
            shift_text = f", SHIFT-ratio={shift}" if shift is not None else ""
            parallel_text += f"  Var {r['variation']}: {param_str} -> TBR={tbr}, score={weighted:.4f}{shift_text}{best_marker}\n"

    return f"""
Current cycle: {cycle_number}

Stage results this cycle (best evaluation):
{_format_dict(stage_results)}
{objective_text}
Weighted score: {sum(objective_scores.get(o['name'], 0) * o.get('weight', 1) for o in multi_objective.get('objectives', []) if o.get('direction') == 'maximize'):.4f}
{parallel_text}
Current parameters (from best evaluation):
{_format_dict(constraints)}

Previous cycles:{history_text or " (first cycle)"}

Based on the parallel evaluation results, should we continue to another cycle, declare convergence, or stop?
If continuing, suggest parameter refinements based on what worked best.
"""


def format_beck_stage_prompt(
    stage_number: int,
    stage_name: str,
    prior_results: dict,
    parameters: dict,
    skip_conditions: dict,
) -> str:
    """Format prompt for Beck workflow stage decisions."""
    return f"""
Current stage: {stage_number} - {stage_name}

Prior stage results:
{_format_dict(prior_results)}

Current parameters:
{_format_dict(parameters)}

Skip conditions to evaluate:
{_format_dict(skip_conditions)}

Should this stage execute or be skipped? If executing, what parameters should be used?
"""

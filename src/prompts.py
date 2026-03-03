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
  - Blanket material (Li4SiO4, Li2TiO3, etc.)
  - Li-6 enrichment (natural ~7.5%, can enrich to 90%+)
  - Blanket thickness
  - Operating temperature (affects tritium retention/release)
  - Neutron multiplier presence (Be, Pb)

## Available Services
- data: Material catalogs and experimental data (query_materials, get_material_properties, get_phase_diagram)
- neutronics: Monte Carlo neutron transport (create_geometry, run_transport)
- chemistry: Tritium retention/release modeling (analyze_retention)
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

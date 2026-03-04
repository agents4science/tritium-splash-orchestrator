"""Director agent for intelligent workflow orchestration."""

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

from academy.agent import Agent, Handle, action

from ..campaign import CampaignState
from ..telemetry import get_tracer
from ..llm_fallback import LLMProvider, create_llm
from ..prompts import (
    ADAPTATION_SYSTEM_PROMPT,
    ANALYSIS_SYSTEM_PROMPT,
    CAMPAIGN_SYSTEM_PROMPT,
    PLANNING_SYSTEM_PROMPT,
    format_adaptation_prompt,
    format_analysis_prompt,
    format_campaign_prompt,
    format_planning_prompt,
)


class DirectorAgent(Agent):
    """LLM-powered director for intelligent workflow orchestration.

    Provides three modes of intelligence:
    1. Planning: Generate workflows from high-level objectives
    2. Adaptation: Monitor and adjust during execution
    3. Campaigns: Autonomous iteration until objective achieved
    """

    def __init__(self, llm: LLMProvider | None = None, verbose: bool = True):
        super().__init__()
        self._llm = llm or create_llm(verbose=verbose)
        self._verbose = verbose
        self._orchestrator: Handle | None = None
        self._data_service: Handle | None = None
        self._current_objective: str | None = None
        self._available_materials: list[dict] | None = None

    async def _reason(self, system: str, user: str, max_tokens: int = 2048) -> str:
        """Call LLM for reasoning (wraps sync call in thread)."""
        if self._verbose:
            print(f"[Director] Calling {self._llm.name}...")

        response = await asyncio.to_thread(
            self._llm.complete,
            system=system,
            user=user,
            max_tokens=max_tokens,
        )

        if self._verbose:
            print(f"[Director] Response received ({len(response)} chars)")

        return response

    def _parse_json_response(self, response: str) -> dict:
        """Parse JSON from LLM response, handling markdown code blocks."""
        # Strip markdown code blocks if present
        text = response.strip()
        if text.startswith("```json"):
            text = text[7:]
        elif text.startswith("```"):
            text = text[3:]
        if text.endswith("```"):
            text = text[:-3]

        return json.loads(text.strip())

    @action
    async def set_orchestrator(self, orchestrator: Handle) -> dict:
        """Register the orchestrator for workflow execution.

        Args:
            orchestrator: Handle to OrchestratorAgent

        Returns:
            Confirmation
        """
        self._orchestrator = orchestrator
        return {"status": "registered"}

    @action
    async def set_data_service(self, data_service: Handle) -> dict:
        """Register the data service for material catalog queries.

        Args:
            data_service: Handle to DataAgent

        Returns:
            Confirmation
        """
        self._data_service = data_service
        print("[Director] Data service registered")
        return {"status": "registered"}

    async def _fetch_available_materials(self, constraints: dict | None = None) -> list[dict]:
        """Query the data service for available materials.

        Args:
            constraints: Optional filter constraints

        Returns:
            List of available materials with properties
        """
        if not self._data_service:
            print("[Director] No data service available, using defaults")
            return []

        print("[Director] Querying data service for available materials...")
        result = await self._data_service.query_materials(constraints=constraints or {})

        if result.get("status") == "completed":
            materials = result.get("outputs", {}).get("materials", [])
            print(f"[Director] Found {len(materials)} materials in catalog")
            self._available_materials = materials
            return materials

        print(f"[Director] Data query failed: {result}")
        return []

    def _format_materials_context(self, materials: list[dict]) -> str:
        """Format materials list for LLM context."""
        if not materials:
            return "No material catalog available. Use common breeder materials like Li4SiO4, Li2TiO3."

        lines = ["Available materials from catalog:"]
        for mat in materials:
            props = []
            if "lithium_density" in mat:
                props.append(f"Li density: {mat['lithium_density']} g/cm³")
            if "melting_point_k" in mat:
                props.append(f"melting point: {mat['melting_point_k']}K")
            if "phase" in mat:
                props.append(mat["phase"])

            lines.append(f"  - {mat.get('id', mat.get('formula', 'unknown'))}: {', '.join(props)}")

        return "\n".join(lines)

    # =========================================================================
    # Mode 1: Planning
    # =========================================================================

    @action
    async def plan_workflow(
        self,
        objective: str,
        constraints: dict | None = None,
    ) -> dict:
        """Generate a workflow composition to achieve an objective.

        Uses LLM to design a workflow based on the objective and constraints.
        Queries the data service for available materials to inform planning.

        Args:
            objective: High-level goal (e.g., "maximize TBR for Li4SiO4")
            constraints: Optional constraints (materials, temperature range, etc.)

        Returns:
            Generated composition dict
        """
        constraints = constraints or {}
        self._current_objective = objective

        print(f"\n[Director] Planning workflow for: {objective}")

        # Query available materials from data service
        materials = await self._fetch_available_materials()
        materials_context = self._format_materials_context(materials)

        user_prompt = format_planning_prompt(objective, constraints, materials_context)
        response = await self._reason(PLANNING_SYSTEM_PROMPT, user_prompt)

        try:
            composition = self._parse_json_response(response)

            # Ensure required fields
            if "id" not in composition:
                composition["id"] = str(uuid.uuid4())
            if "version" not in composition:
                composition["version"] = "1.0.0"

            print(f"[Director] Generated composition: {composition.get('name', 'unnamed')}")
            print(f"[Director] Steps: {[s['id'] for s in composition.get('steps', [])]}")

            return {
                "status": "success",
                "composition": composition,
            }

        except json.JSONDecodeError as e:
            print(f"[Director] Failed to parse LLM response as JSON: {e}")
            return {
                "status": "error",
                "error": f"Invalid JSON from LLM: {e}",
                "raw_response": response,
            }

    # =========================================================================
    # Mode 2: Adaptive Control
    # =========================================================================

    @action
    async def on_step_complete(
        self,
        step: dict,
        result: dict,
        context: dict,
    ) -> dict:
        """Callback invoked after each workflow step completes.

        Analyzes the result and decides whether to continue, modify, or abort.

        Args:
            step: Step definition that just completed
            result: Step execution result
            context: Current execution context (parameters, prior outputs)

        Returns:
            Decision dict with 'decision', 'reason', and optionally 'modify_parameters'
        """
        if not self._current_objective:
            # No active objective, just continue
            return {"decision": "continue", "reason": "No objective set"}

        print(f"\n[Director] Analyzing step result: {step.get('id')}")

        user_prompt = format_adaptation_prompt(
            step=step,
            result=result,
            context=context,
            objective=self._current_objective,
        )

        response = await self._reason(ADAPTATION_SYSTEM_PROMPT, user_prompt, max_tokens=512)

        try:
            decision = self._parse_json_response(response)
            print(f"[Director] Decision: {decision.get('decision')} - {decision.get('reason', '')[:50]}")
            return decision

        except json.JSONDecodeError:
            # Default to continue if we can't parse
            return {"decision": "continue", "reason": "Could not parse LLM response"}

    # =========================================================================
    # Mode 3: Analysis
    # =========================================================================

    @action
    async def analyze_results(
        self,
        execution_result: dict,
        objective: str | None = None,
    ) -> dict:
        """Analyze completed workflow results and provide recommendations.

        Args:
            execution_result: Full execution result from orchestrator
            objective: Optional objective (uses current if not provided)

        Returns:
            Analysis dict with summary, findings, and recommendations
        """
        objective = objective or self._current_objective or "Analyze the results"

        print(f"\n[Director] Analyzing execution results...")

        user_prompt = format_analysis_prompt(objective, execution_result)
        response = await self._reason(ANALYSIS_SYSTEM_PROMPT, user_prompt, max_tokens=1024)

        try:
            analysis = self._parse_json_response(response)
            print(f"[Director] Analysis complete. Objective achieved: {analysis.get('objective_achieved')}")
            return analysis

        except json.JSONDecodeError as e:
            return {
                "status": "error",
                "error": f"Invalid JSON from LLM: {e}",
                "raw_response": response,
            }

    # =========================================================================
    # Mode 4: Autonomous Campaign
    # =========================================================================

    @action
    async def run_campaign(
        self,
        objective: str,
        constraints: dict | None = None,
        campaign_dir: str = "campaigns",
        base_composition_path: str | None = None,
    ) -> dict:
        """Run an autonomous optimization campaign.

        Iteratively plans, executes, and analyzes workflows until the
        objective is achieved or constraints are exhausted.

        Args:
            objective: Goal to achieve (e.g., "achieve TBR > 1.1")
            constraints: Limits (max_iterations, parameter ranges, etc.)
            campaign_dir: Directory for campaign state persistence
            base_composition_path: Optional starting composition to modify

        Returns:
            Campaign result with final state and best parameters
        """
        if not self._orchestrator:
            return {"status": "error", "error": "No orchestrator registered"}

        constraints = constraints or {}
        constraints.setdefault("max_iterations", 10)

        self._current_objective = objective
        campaign_path = Path(campaign_dir)

        # Create campaign state
        campaign = CampaignState.create(objective, constraints)
        print(f"\n{'='*60}")
        print(f"[Director] Starting campaign: {campaign.id}")
        print(f"[Director] Objective: {objective}")
        print(f"[Director] Max iterations: {constraints.get('max_iterations')}")
        print(f"{'='*60}\n")

        # Load base composition if provided
        base_composition = None
        if base_composition_path:
            with open(base_composition_path) as f:
                base_composition = json.load(f)

        # Campaign loop
        while campaign.can_continue():
            iteration_num = campaign.iteration + 1
            print(f"\n[Director] === Iteration {iteration_num} ===")

            # Run iteration (optionally wrapped in trace span)
            should_break = await self._run_iteration(
                campaign, base_composition, objective, constraints, campaign_path, iteration_num
            )
            if should_break:
                break

        # Final save
        final_path = campaign.save(campaign_path)

        print(f"\n{'='*60}")
        print(f"[Director] Campaign complete: {campaign.status}")
        print(f"[Director] Iterations: {campaign.iteration}")
        if campaign.best_result:
            best_tbr = campaign._extract_tbr(campaign.best_result)
            print(f"[Director] Best TBR: {best_tbr}")
            print(f"[Director] Best parameters: {campaign.best_parameters}")
        print(f"[Director] State saved to: {final_path}")
        print(f"{'='*60}\n")

        return {
            "status": "success",
            "campaign_status": campaign.status,
            "summary": campaign.get_summary(),
            "state_path": str(final_path),
        }

    async def _run_iteration(
        self,
        campaign: CampaignState,
        base_composition: dict | None,
        objective: str,
        constraints: dict,
        campaign_path: Path,
        iteration_num: int,
    ) -> bool:
        """Run a single campaign iteration, optionally traced.

        Returns True if the campaign loop should break.
        """
        tracer = get_tracer()

        if tracer:
            with tracer.start_as_current_span(f"campaign.iteration.{iteration_num}") as span:
                span.set_attribute("iteration", iteration_num)
                span.set_attribute("objective", objective)
                return await self._execute_iteration(
                    campaign, base_composition, objective, constraints, campaign_path, span
                )
        else:
            return await self._execute_iteration(
                campaign, base_composition, objective, constraints, campaign_path, None
            )

    async def _execute_iteration(
        self,
        campaign: CampaignState,
        base_composition: dict | None,
        objective: str,
        constraints: dict,
        campaign_path: Path,
        span,
    ) -> bool:
        """Execute a single campaign iteration. Returns True if should break."""
        # Decide what to try next
        next_action = await self._plan_next_iteration(campaign, base_composition)

        if next_action.get("decision") == "converged":
            campaign.mark_converged(next_action.get("reason", "Objective achieved"))
            return True

        if next_action.get("decision") == "failed":
            campaign.mark_failed(next_action.get("reason", "Cannot achieve objective"))
            return True

        # Get parameters and plan workflow
        parameters = next_action.get("next_parameters", {})
        if span:
            span.set_attribute("parameters", str(parameters))

        if base_composition:
            # Modify base composition with new parameters
            composition = self._apply_parameters(base_composition, parameters)
        else:
            # Generate new composition
            plan_result = await self.plan_workflow(objective, {**constraints, **parameters})
            if plan_result.get("status") != "success":
                print(f"[Director] Planning failed: {plan_result.get('error')}")
                return False  # Continue to next iteration
            composition = plan_result["composition"]

        # Execute workflow
        print(f"[Director] Executing with parameters: {parameters}")
        execution_result = await self._orchestrator.execute_composition(
            composition=composition,
            parameters=parameters,
            director=None,  # Don't use adaptive control during campaign
        )

        # Analyze results
        analysis = await self.analyze_results(execution_result, objective)

        # Record iteration
        campaign.add_iteration(
            parameters=parameters,
            composition_id=composition.get("id", "unknown"),
            execution_id=execution_result.get("execution_id", "unknown"),
            result=self._extract_result_summary(execution_result),
            analysis=analysis,
        )

        # Add result to span if available
        if span:
            tbr = campaign._extract_tbr(self._extract_result_summary(execution_result))
            if tbr:
                span.set_attribute("tbr", tbr)
            span.set_attribute("objective_achieved", analysis.get("objective_achieved", False))

        # Save state after each iteration
        campaign.save(campaign_path)

        # Check if objective achieved based on analysis
        if analysis.get("objective_achieved"):
            campaign.mark_converged("Objective achieved per analysis")
            return True

        return False

    async def _plan_next_iteration(
        self,
        campaign: CampaignState,
        base_composition: dict | None,
    ) -> dict:
        """Use LLM to decide what to try next in the campaign."""
        # Get materials context (use cached if available)
        if self._available_materials is None:
            await self._fetch_available_materials()
        materials_context = self._format_materials_context(self._available_materials or [])

        user_prompt = format_campaign_prompt(
            objective=campaign.objective,
            constraints=campaign.constraints,
            history=campaign.history,
            current_best={
                "tbr": campaign._extract_tbr(campaign.best_result) if campaign.best_result else None,
                "parameters": campaign.best_parameters,
            } if campaign.best_result else None,
            materials_context=materials_context,
        )

        response = await self._reason(CAMPAIGN_SYSTEM_PROMPT, user_prompt, max_tokens=1024)

        try:
            return self._parse_json_response(response)
        except json.JSONDecodeError:
            # Default to trying with slightly modified parameters
            return {
                "decision": "plan",
                "reason": "Could not parse LLM response, trying default parameters",
                "next_parameters": {},
            }

    def _apply_parameters(self, composition: dict, parameters: dict) -> dict:
        """Apply parameter overrides to a composition."""
        import copy
        result = copy.deepcopy(composition)

        # Update default values in parameters section
        for key, value in parameters.items():
            if key in result.get("parameters", {}):
                result["parameters"][key]["default"] = value

        # Generate new ID for this variant
        result["id"] = str(uuid.uuid4())

        return result

    def _extract_result_summary(self, execution_result: dict) -> dict:
        """Extract key metrics from execution result."""
        summary = {
            "status": execution_result.get("status"),
            "execution_id": execution_result.get("execution_id"),
        }

        # Extract TBR if available
        step_results = execution_result.get("step_results", {})
        tbr_step = step_results.get("tbr-calculation", {})
        if "outputs" in tbr_step:
            summary["tbr"] = tbr_step["outputs"].get("tbr")
            summary["outputs"] = tbr_step["outputs"]

        return summary

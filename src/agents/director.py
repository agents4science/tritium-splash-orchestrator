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
    BECK_CYCLE_DECISION_PROMPT,
    BECK_WORKFLOW_SYSTEM_PROMPT,
    CAMPAIGN_SYSTEM_PROMPT,
    PLANNING_SYSTEM_PROMPT,
    format_adaptation_prompt,
    format_analysis_prompt,
    format_beck_cycle_prompt,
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

    # =========================================================================
    # Mode 5: Beck's Cyclic Workflow
    # =========================================================================

    @action
    async def run_beck_campaign(
        self,
        multi_objective: dict,
        constraints: dict | None = None,
        campaign_dir: str = "campaigns",
        base_composition_path: str | None = None,
    ) -> dict:
        """Run Beck's cyclic tritium breeding optimization workflow.

        Implements the 6-stage cyclic workflow described by Tom Beck:
        1. Screening (MSTDB query + neutronics)
        2. HPC Chemistry (SuperSalt DFT + NN training)
        3. Quantum corrections (conditional)
        4. Quantum-enhanced ML (conditional on Stage 3)
        5. T2 optimization
        6. Cycle decision

        Args:
            multi_objective: Multi-objective specification with weighted objectives
            constraints: Campaign constraints (max_cycles, thresholds, etc.)
            campaign_dir: Directory for state persistence
            base_composition_path: Optional base workflow composition

        Returns:
            Campaign result with Pareto front and best configuration
        """
        if not self._orchestrator:
            return {"status": "error", "error": "No orchestrator registered"}

        constraints = constraints or {}
        constraints.setdefault("max_cycles", 10)
        constraints.setdefault("dft_accuracy_threshold", 0.95)
        constraints.setdefault("t2_yield_threshold", 0.85)
        constraints.setdefault("tbr_threshold", 1.05)

        campaign_path = Path(campaign_dir)

        # Create campaign with multi-objective support
        campaign = CampaignState.create(
            objective="Beck tritium breeding optimization",
            constraints=constraints,
        )
        campaign.multi_objective = multi_objective

        print(f"\n{'='*60}")
        print(f"[Director] Starting Beck campaign: {campaign.id}")
        print(f"[Director] Multi-objective optimization with {len(multi_objective.get('objectives', []))} objectives")
        print(f"[Director] Max cycles: {constraints.get('max_cycles')}")
        print(f"{'='*60}\n")

        # Load base composition if provided
        base_composition = None
        if base_composition_path:
            with open(base_composition_path) as f:
                base_composition = json.load(f)

        cycle = 0
        cycle_history = []

        while cycle < constraints["max_cycles"] and campaign.can_continue():
            cycle += 1
            print(f"\n[Director] === Beck Cycle {cycle} ===")

            # Execute all stages for this cycle
            cycle_result = await self._execute_beck_cycle(
                campaign=campaign,
                cycle_number=cycle,
                constraints=constraints,
                base_composition=base_composition,
            )

            # Extract objective scores
            objective_scores = self._extract_beck_objective_scores(
                cycle_result, multi_objective
            )

            # Check hard constraints
            constraints_met, violations = campaign.check_constraints_met(cycle_result)
            if not constraints_met:
                print(f"[Director] Hard constraints violated: {violations}")

            # Decide on next cycle
            cycle_decision = await self._plan_beck_next_cycle(
                campaign=campaign,
                cycle_number=cycle,
                cycle_result=cycle_result,
                objective_scores=objective_scores,
                multi_objective=multi_objective,
                constraints=constraints,
                history=cycle_history,
            )

            # Record cycle
            cycle_history.append({
                "cycle": cycle,
                "parameters": cycle_result.get("parameters", {}),
                "objective_scores": objective_scores,
                "decision": cycle_decision.get("decision"),
            })

            # Add to campaign iteration tracking
            campaign.add_iteration(
                parameters=cycle_result.get("parameters", {}),
                composition_id=f"beck-cycle-{cycle}",
                execution_id=str(uuid.uuid4()),
                result=cycle_result,
                analysis=cycle_decision,
            )

            # Save state
            campaign.save(campaign_path)

            # Check cycle decision
            if cycle_decision.get("decision") == "converged":
                campaign.mark_converged(cycle_decision.get("reason", "Objectives achieved"))
                break
            elif cycle_decision.get("decision") == "failed":
                campaign.mark_failed(cycle_decision.get("reason", "Cannot achieve objectives"))
                break

            # Update parameters for next cycle
            if cycle_decision.get("next_cycle_parameters"):
                constraints.update(cycle_decision["next_cycle_parameters"])

        # Final save
        final_path = campaign.save(campaign_path)

        print(f"\n{'='*60}")
        print(f"[Director] Beck campaign complete: {campaign.status}")
        print(f"[Director] Cycles: {cycle}")
        print(f"[Director] Pareto front size: {len(campaign.pareto_front)}")
        if campaign.best_result:
            print(f"[Director] Best parameters: {campaign.best_parameters}")
        print(f"[Director] State saved to: {final_path}")
        print(f"{'='*60}\n")

        return {
            "status": "success",
            "campaign_status": campaign.status,
            "summary": campaign.get_summary(),
            "pareto_front": campaign.pareto_front,
            "cycle_history": cycle_history,
            "state_path": str(final_path),
        }

    async def _execute_beck_cycle(
        self,
        campaign: CampaignState,
        cycle_number: int,
        constraints: dict,
        base_composition: dict | None,
    ) -> dict:
        """Execute a single Beck cycle with all 6 stages."""
        tracer = get_tracer()
        stage_results = {}
        parameters = {
            "temperature_k": constraints.get("temperature_k", 900),
            "molten_salt": constraints.get("molten_salt", "FLiBe"),
        }

        # Stage 1: Screening
        print(f"[Director] Stage 1: Screening")
        if tracer:
            with tracer.start_as_current_span(f"beck.cycle.{cycle_number}.screening"):
                stage_results["screening"] = await self._execute_beck_stage(
                    stage=1, stage_name="screening", parameters=parameters
                )
        else:
            stage_results["screening"] = await self._execute_beck_stage(
                stage=1, stage_name="screening", parameters=parameters
            )

        # Check screening threshold
        screening_tbr = stage_results["screening"].get("outputs", {}).get("tbr", 0)
        if screening_tbr < constraints.get("tbr_threshold", 1.05):
            print(f"[Director] Screening TBR {screening_tbr} below threshold, but continuing")

        # Stage 2: HPC Chemistry
        print(f"[Director] Stage 2: HPC Chemistry")
        stage_results["chemistry"] = await self._execute_beck_stage(
            stage=2, stage_name="chemistry", parameters=parameters,
            prior_results=stage_results.get("screening", {})
        )

        # Stage 3: Quantum (conditional)
        dft_accuracy = stage_results["chemistry"].get("outputs", {}).get("accuracy", 0.9)
        dft_uncertainty = stage_results["chemistry"].get("outputs", {}).get("uncertainty", 0.05)

        accuracy_threshold = constraints.get("dft_accuracy_threshold", 0.95)
        uncertainty_threshold = 0.02
        if self._should_run_quantum(dft_accuracy, dft_uncertainty, constraints):
            # Explain why quantum is needed
            reasons = []
            if dft_accuracy < accuracy_threshold:
                reasons.append(f"accuracy {dft_accuracy:.2f} < {accuracy_threshold}")
            if dft_uncertainty > uncertainty_threshold:
                reasons.append(f"uncertainty {dft_uncertainty:.2f} > {uncertainty_threshold}")
            print(f"[Director] Stage 3: Quantum Corrections ({', '.join(reasons)})")
            stage_results["quantum"] = await self._execute_beck_stage(
                stage=3, stage_name="quantum", parameters=parameters,
                prior_results=stage_results.get("chemistry", {})
            )
        else:
            print(f"[Director] Stage 3: SKIPPED (DFT accuracy {dft_accuracy:.2f} >= {accuracy_threshold}, uncertainty {dft_uncertainty:.2f} <= {uncertainty_threshold})")
            stage_results["quantum"] = {"status": "skipped", "reason": "DFT accuracy sufficient"}

        # Stage 4: Quantum ML (conditional on Stage 3)
        if stage_results["quantum"].get("status") != "skipped":
            print(f"[Director] Stage 4: Quantum-Enhanced ML")
            stage_results["quantum_ml"] = await self._execute_beck_stage(
                stage=4, stage_name="quantum_ml", parameters=parameters,
                prior_results=stage_results.get("quantum", {})
            )
        else:
            print(f"[Director] Stage 4: SKIPPED (Stage 3 was skipped)")
            stage_results["quantum_ml"] = {"status": "skipped", "reason": "Quantum stage skipped"}

        # Stage 5: T2 Optimization
        print(f"[Director] Stage 5: T2 Optimization")
        stage_results["optimization"] = await self._execute_beck_stage(
            stage=5, stage_name="optimization", parameters=parameters,
            prior_results={
                "chemistry": stage_results.get("chemistry", {}),
                "quantum_ml": stage_results.get("quantum_ml", {}),
            }
        )

        # Check T2 yield for additives
        t2_yield = stage_results["optimization"].get("outputs", {}).get("t2_yield", 0.8)
        if t2_yield < constraints.get("t2_yield_threshold", 0.85):
            print(f"[Director] T2 yield {t2_yield:.2f} below threshold, evaluating additives")
            stage_results["additives"] = await self._execute_beck_stage(
                stage=5, stage_name="additives", parameters=parameters,
                prior_results=stage_results.get("optimization", {})
            )
        else:
            stage_results["additives"] = {"status": "skipped", "reason": "T2 yield sufficient"}

        # Aggregate final results
        return {
            "status": "completed",
            "cycle": cycle_number,
            "parameters": parameters,
            "stage_results": stage_results,
            "outputs": self._aggregate_beck_outputs(stage_results),
        }

    async def _execute_beck_stage(
        self,
        stage: int,
        stage_name: str,
        parameters: dict,
        prior_results: dict | None = None,
    ) -> dict:
        """Execute a single Beck workflow stage.

        In the full implementation, this would dispatch to actual services.
        For now, returns simulated results.
        """
        import random

        # Simulate stage execution
        await asyncio.sleep(0.2)

        if stage_name == "screening":
            return {
                "status": "completed",
                "outputs": {
                    "tbr": 1.05 + random.uniform(0, 0.1),
                    "heat_transport_efficiency": 0.7 + random.uniform(0, 0.2),
                    "neutron_leakage": 0.1 + random.uniform(0, 0.1),
                },
            }
        elif stage_name == "chemistry":
            return {
                "status": "completed",
                "outputs": {
                    "accuracy": 0.85 + random.uniform(0, 0.15),
                    "uncertainty": 0.01 + random.uniform(0, 0.04),
                    "nn_trained": True,
                },
            }
        elif stage_name == "quantum":
            return {
                "status": "completed",
                "outputs": {
                    "energy_correction_kcal_mol": -2.5 + random.uniform(-1, 1),
                    "cluster_count": random.randint(3, 5),
                    "converged_clusters": random.randint(2, 5),
                },
            }
        elif stage_name == "quantum_ml":
            return {
                "status": "completed",
                "outputs": {
                    "improved_accuracy": 0.92 + random.uniform(0, 0.05),
                    "retrained": True,
                },
            }
        elif stage_name == "optimization":
            return {
                "status": "completed",
                "outputs": {
                    "t2_yield": 0.75 + random.uniform(0, 0.2),
                    "tbr": 1.08 + random.uniform(0, 0.1),
                    "tritium_species": {"T0": 0.1, "T+": 0.15, "TF": 0.5, "T2": 0.25},
                },
            }
        elif stage_name == "additives":
            return {
                "status": "completed",
                "outputs": {
                    "additive": "Be",
                    "improved_t2_yield": 0.85 + random.uniform(0, 0.1),
                    "reaction_extent": 0.7 + random.uniform(0, 0.2),
                },
            }
        else:
            return {"status": "completed", "outputs": {}}

    def _should_run_quantum(
        self,
        dft_accuracy: float,
        dft_uncertainty: float,
        constraints: dict,
    ) -> bool:
        """Determine if quantum stage should run based on DFT accuracy."""
        accuracy_threshold = constraints.get("dft_accuracy_threshold", 0.95)
        uncertainty_threshold = 0.02  # Fixed threshold for uncertainty

        # Run quantum if DFT is not accurate enough
        return dft_accuracy < accuracy_threshold or dft_uncertainty > uncertainty_threshold

    def _aggregate_beck_outputs(self, stage_results: dict) -> dict:
        """Aggregate outputs from all Beck stages into final result."""
        outputs = {}

        # Get final TBR from optimization or screening
        optimization = stage_results.get("optimization", {}).get("outputs", {})
        screening = stage_results.get("screening", {}).get("outputs", {})

        outputs["tbr"] = optimization.get("tbr") or screening.get("tbr", 0)
        outputs["heat_transport_efficiency"] = screening.get("heat_transport_efficiency", 0)
        outputs["neutron_leakage"] = screening.get("neutron_leakage", 0)
        outputs["t2_yield"] = optimization.get("t2_yield", 0)

        # Note which stages ran
        outputs["quantum_applied"] = stage_results.get("quantum", {}).get("status") != "skipped"
        outputs["additives_applied"] = stage_results.get("additives", {}).get("status") != "skipped"

        return outputs

    def _extract_beck_objective_scores(
        self,
        cycle_result: dict,
        multi_objective: dict,
    ) -> dict:
        """Extract objective scores from Beck cycle result."""
        outputs = cycle_result.get("outputs", {})
        scores = {}

        for obj in multi_objective.get("objectives", []):
            name = obj["name"]
            # Map objective names to output fields
            if name == "tritium_production":
                scores[name] = outputs.get("tbr", 0)
            elif name == "heat_transport":
                scores[name] = outputs.get("heat_transport_efficiency", 0)
            elif name == "neutron_shielding":
                # Neutron leakage is minimized, so we want low values
                scores[name] = outputs.get("neutron_leakage", 1)
            else:
                scores[name] = outputs.get(name, 0)

        return scores

    async def _plan_beck_next_cycle(
        self,
        campaign: CampaignState,
        cycle_number: int,
        cycle_result: dict,
        objective_scores: dict,
        multi_objective: dict,
        constraints: dict,
        history: list[dict],
    ) -> dict:
        """Use LLM to decide whether to continue to next Beck cycle."""
        user_prompt = format_beck_cycle_prompt(
            cycle_number=cycle_number,
            stage_results=cycle_result.get("stage_results", {}),
            multi_objective=multi_objective,
            objective_scores=objective_scores,
            constraints=constraints,
            history=history,
        )

        response = await self._reason(
            BECK_CYCLE_DECISION_PROMPT, user_prompt, max_tokens=1024
        )

        try:
            return self._parse_json_response(response)
        except json.JSONDecodeError:
            # Default: continue if not at max cycles
            if cycle_number >= constraints.get("max_cycles", 10):
                return {"decision": "converged", "reason": "Max cycles reached"}
            return {
                "decision": "continue_cycle",
                "reason": "Could not parse LLM response, continuing",
                "next_cycle_parameters": {},
            }

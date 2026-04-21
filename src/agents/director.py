"""Director agent for intelligent workflow orchestration.

Uses configurable physics backends for chemistry, quantum, and neutronics
calculations. Backend selection is controlled by environment variables:
- SPLASH_NEUTRONICS_BACKEND=surrogate|openmc
- SPLASH_CHEMISTRY_BACKEND=surrogate|mace
- SPLASH_QUANTUM_BACKEND=surrogate|pyscf

The BeckPhysicsModel is still used for screening (neutronics) when
the surrogate backend is selected.
"""

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

from academy.agent import Agent, Handle, action

from ..backends import (
    get_backend,
    get_chemistry_backend,
    get_quantum_backend,
    get_data_backend,
)
try:
    from ..config import get_sites_for_backend
except ImportError:
    def get_sites_for_backend(backend_type):  # type: ignore[misc]
        return []

# Site-specific backend factory helpers — implemented in config/backends as available.
# These functions may not yet be present; fall back to default backends when absent.
def _noop_create_backend_for_site(site_name):  # type: ignore[return]
    """Fallback: return None so callers use the default backend."""
    return None


try:
    from ..backends import create_chemistry_backend_for_site
except ImportError:
    create_chemistry_backend_for_site = _noop_create_backend_for_site  # type: ignore[assignment]

try:
    from ..backends import create_quantum_backend_for_site
except ImportError:
    create_quantum_backend_for_site = _noop_create_backend_for_site  # type: ignore[assignment]

try:
    from ..backends import create_neutronics_backend_for_site
except ImportError:
    create_neutronics_backend_for_site = _noop_create_backend_for_site  # type: ignore[assignment]

try:
    from ..config import get_available_sites
except ImportError:
    def get_available_sites():  # type: ignore[misc]
        return None

try:
    from ..backends import get_online_sites
except ImportError:
    def get_online_sites(sites, verbose=False):  # type: ignore[misc]
        """Fallback: assume all configured sites are online."""
        return sites or []
from ..campaign import CampaignState
from ..telemetry import get_tracer
from ..llm_fallback import LLMProvider, create_llm
from ..physics_model import BeckPhysicsModel, get_physics_model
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
    """Inner-loop coordinator for the Beck physics pipeline.

    Executes the multi-stage tritium breeding simulation (stages 1-5):
    1. Screening (neutronics / TBR)
    2. HPC Chemistry (DFT / MACE)
    3. Quantum Corrections (conditional)
    4. Quantum-Enhanced ML (conditional)
    5. T2 Optimization + Be additives (conditional)

    Primary entrypoint for the new campaign coordination layer:
        run_inner_loop(parameters, objectives, constraints) → result dict

    Also retains backward-compatible actions:
    - plan_workflow: Generate compositions from objectives (planning mode)
    - on_step_complete: Adaptive control during composition execution
    - run_campaign: Generic autonomous campaign (legacy)
    - run_beck_campaign: Beck's cyclic optimization campaign (legacy)

    New campaigns should be driven by CoordinatorAgent, which calls
    run_inner_loop via ExpGenerationAgent / GenesisRunner.
    """

    def __init__(
        self,
        llm: LLMProvider | None = None,
        verbose: bool = True,
        log_llm: bool = True,
    ):
        super().__init__()
        self._llm = llm or create_llm(verbose=verbose)
        self._verbose = verbose
        self._log_llm = log_llm
        self._llm_call_count = 0
        self._orchestrator: Handle | None = None
        self._data_service: Handle | None = None
        self._physics = get_physics_model()  # For screening/neutronics
        self._chemistry_backend = get_chemistry_backend()
        self._quantum_backend = get_quantum_backend()
        self._neutronics_backend = get_backend()
        self._data_backend = get_data_backend()
        self._current_objective: str | None = None
        self._available_materials: list[dict] | None = None
        self._material_properties: dict | None = None  # Cached MP properties
        self._current_campaign = None  # Active campaign for monitoring
        self._site_backends: dict[str, dict] = {}  # Cache for site-specific backends

    def _get_backends_for_site(self, site_name: str | None) -> dict:
        """Get backends for a specific site, with caching.

        Args:
            site_name: Name of site (e.g., 'sophia', 'polaris') or None for default

        Returns:
            Dict with 'chemistry', 'quantum', 'neutronics' backend instances
        """
        if site_name is None:
            return {
                'chemistry': self._chemistry_backend,
                'quantum': self._quantum_backend,
                'neutronics': self._neutronics_backend,
            }

        # Check cache
        if site_name in self._site_backends:
            return self._site_backends[site_name]

        # Create backends for this site
        backends = {}
        chemistry = create_chemistry_backend_for_site(site_name)
        if chemistry:
            backends['chemistry'] = chemistry
        else:
            backends['chemistry'] = self._chemistry_backend  # Fallback

        quantum = create_quantum_backend_for_site(site_name)
        if quantum:
            backends['quantum'] = quantum
        else:
            backends['quantum'] = self._quantum_backend  # Fallback

        neutronics = create_neutronics_backend_for_site(site_name)
        if neutronics:
            backends['neutronics'] = neutronics
        else:
            backends['neutronics'] = self._neutronics_backend  # Fallback

        self._site_backends[site_name] = backends
        return backends

    @action
    async def health(self) -> dict:
        """Health check endpoint with detailed status."""
        status = {
            "status": "healthy",
            "service": "director",
            "llm_provider": self._llm.name,
            "llm_calls": self._llm_call_count,
            "has_orchestrator": self._orchestrator is not None,
            "has_data_service": self._data_service is not None,
            "current_objective": self._current_objective,
        }

        # Add campaign info if available
        if hasattr(self, '_current_campaign') and self._current_campaign:
            campaign = self._current_campaign
            status["campaign"] = {
                "id": campaign.id[:8] if hasattr(campaign, 'id') else None,
                "iteration": getattr(campaign, 'iteration', 0),
                "status": getattr(campaign, 'status', 'unknown'),
                "best_tbr": campaign._extract_tbr(campaign.best_result) if hasattr(campaign, 'best_result') and campaign.best_result else None,
            }

        return status

    async def _reason(
        self,
        system: str,
        user: str,
        max_tokens: int = 2048,
        campaign: "CampaignState | None" = None,
        cycle: int | None = None,
        stage: str | None = None,
    ) -> str:
        """Call LLM for reasoning (wraps sync call in thread).

        Args:
            system: System prompt
            user: User prompt
            max_tokens: Max tokens for response
            campaign: Optional campaign to log trace to
            cycle: Optional cycle number for trace context
            stage: Optional stage name for trace context
        """
        import time

        self._llm_call_count += 1
        call_id = self._llm_call_count

        if self._verbose:
            print(f"[Director] Calling {self._llm.name} (call #{call_id})...")

        if self._log_llm:
            print(f"\n{'='*60}")
            print(f"[LLM Call #{call_id}] Provider: {self._llm.name}")
            print(f"{'='*60}")
            print(f"[LLM Call #{call_id}] SYSTEM PROMPT:")
            print(f"{'-'*40}")
            print(system)
            print(f"{'-'*40}")
            print(f"[LLM Call #{call_id}] USER PROMPT:")
            print(f"{'-'*40}")
            print(user)
            print(f"{'-'*40}")

        start_time = time.time()
        response = await asyncio.to_thread(
            self._llm.complete,
            system=system,
            user=user,
            max_tokens=max_tokens,
        )
        duration_s = time.time() - start_time
        duration_ms = duration_s * 1000

        # Record LLM call in metrics
        from ..metrics import record_computation
        record_computation(
            agent="llm",
            operation=stage or "reasoning",
            site=self._llm.name,
            compute_time_s=duration_s,
            bytes_sent=len(system) + len(user),
            bytes_received=len(response),
        )

        if self._log_llm:
            print(f"[LLM Call #{call_id}] RESPONSE ({len(response)} chars, {duration_ms:.0f}ms):")
            print(f"{'-'*40}")
            print(response)
            print(f"{'='*60}\n")
        elif self._verbose:
            print(f"[Director] Response received ({len(response)} chars, {duration_ms:.0f}ms)")

        # Log to campaign trace if provided
        if campaign:
            campaign.add_llm_trace(
                provider=self._llm.name,
                system_prompt=system,
                user_prompt=user,
                response=response,
                cycle=cycle,
                stage=stage,
                duration_ms=duration_ms,
            )

        return response

    def _parse_json_response(self, response: str) -> dict:
        """Parse JSON from LLM response, handling markdown code blocks and surrounding text."""
        import re

        text = response.strip()

        # Try to find JSON in markdown code block first
        code_block_match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.DOTALL)
        if code_block_match:
            return json.loads(code_block_match.group(1))

        # Try to find standalone JSON object
        json_match = re.search(r'\{[^{}]*"decision"[^{}]*\}', text, re.DOTALL)
        if json_match:
            # Found a simple JSON, but we need the full nested structure
            # Find the opening brace and match to closing
            start = text.find('{')
            if start != -1:
                depth = 0
                for i, char in enumerate(text[start:], start):
                    if char == '{':
                        depth += 1
                    elif char == '}':
                        depth -= 1
                        if depth == 0:
                            return json.loads(text[start:i+1])

        # Fallback: try to parse the whole thing
        return json.loads(text)

    @action
    async def configure(self, verbose: bool = True, log_llm: bool = True) -> dict:
        """Configure director logging settings.

        Args:
            verbose: Enable verbose output
            log_llm: Log full LLM prompts and responses

        Returns:
            Confirmation
        """
        self._verbose = verbose
        self._log_llm = log_llm
        return {"status": "configured", "verbose": verbose, "log_llm": log_llm}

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
    # (Modes 3 & 4 — Analysis and Autonomous Campaign — moved to EvaluatorAgent
    #  and CoordinatorAgent respectively in the new campaign coordination layer.)
    # =========================================================================

    # kept here for backward-compat callers that bypass the new coordinator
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
        self._current_campaign = campaign  # Track for monitoring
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
    # Inner Loop Entrypoint (used by ExpGenerationAgent / GenesisRunner)
    # =========================================================================

    @action
    async def run_inner_loop(
        self,
        parameters: dict,
        objectives: dict,
        constraints: dict | None = None,
    ) -> dict:
        """Run the inner physics loop (Beck stages 1-5) for a single parameter set.

        This is the action exposed to ExpGenerationAgent and GenesisRunner.
        It runs neutronics screening → HPC chemistry → quantum corrections
        (conditional) → quantum-enhanced ML (conditional) → T2 optimization.
        Stage 6 (cycle decision) is handled by EvaluatorAgent.

        Args:
            parameters: Physics parameters (li6_enrichment, temperature_k, etc.)
            objectives: Multi-objective specification (passed through for context)
            constraints: Optional thresholds (dft_accuracy_threshold, etc.)

        Returns:
            Cycle result dict: {status, cycle, parameters, stage_results, outputs}
        """
        constraints = constraints or {}
        constraints.setdefault("dft_accuracy_threshold", 0.95)
        constraints.setdefault("t2_yield_threshold", 0.85)
        constraints.setdefault("tbr_threshold", 1.05)

        # Merge top-level parameters into constraints so _execute_beck_cycle
        # can pull them via constraints.get(...)
        merged = {**constraints, **parameters}

        # Create a lightweight campaign state just to satisfy the tracing interface
        from ..campaign import CampaignState
        ephemeral_campaign = CampaignState.create(
            objective="inner_loop",
            constraints=merged,
        )

        result = await self._execute_beck_cycle(
            campaign=ephemeral_campaign,
            cycle_number=1,
            constraints=merged,
            base_composition=None,
            site=parameters.get("site"),
        )
        return result

    # =========================================================================
    # Mode 5: Beck's Cyclic Workflow (kept for backward compatibility)
    # New campaigns should use CoordinatorAgent which calls run_inner_loop.
    # =========================================================================

    @action
    async def run_beck_campaign(
        self,
        multi_objective: dict,
        constraints: dict | None = None,
        campaign_dir: str = "campaigns",
        base_composition_path: str | None = None,
        parallel: int = 1,
        preset: str = "default",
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
            parallel: Number of parallel parameter evaluations per cycle
            preset: Parameter preset - 'default' or 'AL' (Al Geist's FLiBe study)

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
        self._current_campaign = campaign  # Track for monitoring

        # Get available sites for distributed execution
        # Check chemistry backend as primary (most computationally intensive)
        configured_sites = get_sites_for_backend("chemistry")

        # Filter to only online sites
        if configured_sites and parallel > 1:
            print(f"[Director] Checking site availability...")
            available_sites = get_online_sites(configured_sites, verbose=True)
            if not available_sites:
                print(f"[Director] WARNING: No sites online, using default backend")
                available_sites = [None]
        elif configured_sites:
            # For single evaluation, just use first configured site
            available_sites = configured_sites[:1]
        else:
            available_sites = [None]  # Use default backend

        print(f"\n{'='*60}")
        print(f"[Director] Starting Beck campaign: {campaign.id}")
        print(f"[Director] Multi-objective optimization with {len(multi_objective.get('objectives', []))} objectives")
        print(f"[Director] Max cycles: {constraints.get('max_cycles')}")
        if parallel > 1:
            print(f"[Director] Parallel evaluations per cycle: {parallel}")
            if len(available_sites) > 1:
                print(f"[Director] Distributing across online sites: {available_sites}")
            elif available_sites[0]:
                print(f"[Director] Running on site: {available_sites[0]}")
            else:
                print(f"[Director] Running on default backend (no remote sites available)")
        print(f"{'='*60}\n")

        # Load base composition if provided
        base_composition = None
        if base_composition_path:
            with open(base_composition_path) as f:
                base_composition = json.load(f)

        cycle = 0
        cycle_history = []
        total_evaluations = 0

        # Apply preset-specific parameter defaults and ranges
        constraints["preset"] = preset

        if preset == "AL":
            # Atomic Landscape (AL) preset:
            # Explores the full FLiBe composition space (not fixed Li2BeF4)
            # - Li: 25-35 at% (classic FLiBe is 28%)
            # - Be: 10-30 at% (classic FLiBe is 15%)
            # - F: balance to ~57 at%
            # - Li-6 enrichment: 7% (natural) to 100%
            # Models Li-7 threshold reaction: Li-7 + n (14 MeV) → T + He-4 + n'
            constraints.setdefault("li6_enrichment", 0.50)  # Start at 50% (optimal due to Li-7)
            constraints.setdefault("temperature_k", 875)
            constraints.setdefault("li_at_fraction", 0.28)  # Atomic fraction of Li in FLiBe
            constraints.setdefault("be_at_fraction", 0.15)  # Atomic fraction of Be in FLiBe
            constraints.setdefault("blanket_thickness_cm", 50)
            # Note: be_concentration is not used in AL mode - we use be_at_fraction instead
            print(f"[Director] Using AL preset (Atomic Landscape - variable FLiBe composition)")
        else:
            # Default preset: original Li2BeF4 with fixed composition
            # Only varies Li-6 enrichment, temperature, and Be additive concentration
            constraints.setdefault("li6_enrichment", 0.3)
            constraints.setdefault("temperature_k", 850)
            constraints.setdefault("be_concentration", 0.005)
            constraints.setdefault("blanket_thickness_cm", 50)

        while cycle < constraints["max_cycles"] and campaign.can_continue():
            cycle += 1

            if parallel > 1:
                # Parallel evaluation: generate variations and run concurrently
                print(f"\n[Director] === Beck Cycle {cycle} ({parallel} parallel evaluations) ===")

                # Generate parameter variations
                variations = self._generate_parameter_variations(
                    base_constraints=constraints,
                    num_variations=parallel,
                    cycle_number=cycle,
                )

                # Assign sites in round-robin fashion
                def get_site_for_variation(idx: int) -> str | None:
                    if not available_sites or available_sites == [None]:
                        return None
                    return available_sites[idx % len(available_sites)]

                # Run all variations concurrently, distributed across sites
                async def run_variation(var_constraints: dict, var_idx: int) -> dict:
                    site = get_site_for_variation(var_idx)
                    site_label = f" @ {site}" if site else ""
                    if self._verbose and var_idx > 0:
                        print(f"[Director] Variation {var_idx + 1}{site_label}: "
                              f"li6={var_constraints.get('li6_enrichment', 0.3):.2f}, "
                              f"T={var_constraints.get('temperature_k', 850)}K")
                    return await self._execute_beck_cycle(
                        campaign=campaign,
                        cycle_number=cycle,
                        constraints=var_constraints,
                        base_composition=base_composition,
                        site=site,
                    )

                # Execute all variations in parallel
                variation_results = await asyncio.gather(*[
                    run_variation(var, idx) for idx, var in enumerate(variations)
                ])
                total_evaluations += len(variation_results)

                # Extract scores for all variations
                all_scores = []
                for result in variation_results:
                    scores = self._extract_beck_objective_scores(result, multi_objective)
                    all_scores.append(scores)

                    # Add each evaluation to campaign for Pareto tracking
                    campaign.add_iteration(
                        parameters=result.get("parameters", {}),
                        composition_id=f"beck-cycle-{cycle}-var",
                        execution_id=str(uuid.uuid4()),
                        result=result,
                        analysis={"decision": "evaluated"},
                    )

                # Find best result (highest weighted score)
                best_idx = 0
                best_weighted = float('-inf')
                for idx, scores in enumerate(all_scores):
                    weighted = sum(
                        scores.get(obj["name"], 0) * obj.get("weight", 1.0)
                        for obj in multi_objective.get("objectives", [])
                    )
                    if weighted > best_weighted:
                        best_weighted = weighted
                        best_idx = idx

                cycle_result = variation_results[best_idx]
                objective_scores = all_scores[best_idx]

                # Use winning parameters as baseline for next cycle
                winning_params = cycle_result.get("parameters", {})
                # Include both default and AL preset parameters
                param_keys = [
                    "li6_enrichment", "temperature_k", "blanket_thickness_cm",
                    "be_concentration",  # default preset
                    "li_at_fraction", "be_at_fraction",  # AL preset
                ]
                for key in param_keys:
                    if key in winning_params:
                        constraints[key] = winning_params[key]

                # Build parallel results summary for LLM
                parallel_summary = []
                for idx, (result, scores) in enumerate(zip(variation_results, all_scores)):
                    params = result.get("parameters", {})
                    weighted = sum(
                        scores.get(obj["name"], 0) * obj.get("weight", 1.0)
                        for obj in multi_objective.get("objectives", [])
                    )
                    parallel_summary.append({
                        "variation": idx + 1,
                        "parameters": params,
                        "scores": scores,
                        "weighted_score": weighted,
                        "is_best": idx == best_idx,
                    })

                print(f"[Director] Best of {parallel}: variation {best_idx + 1} "
                      f"(weighted score: {best_weighted:.4f})")

            else:
                # Sequential evaluation (original behavior)
                print(f"\n[Director] === Beck Cycle {cycle} ===")
                parallel_summary = None  # No parallel results in sequential mode

                cycle_result = await self._execute_beck_cycle(
                    campaign=campaign,
                    cycle_number=cycle,
                    constraints=constraints,
                    base_composition=base_composition,
                )
                total_evaluations += 1

                objective_scores = self._extract_beck_objective_scores(
                    cycle_result, multi_objective
                )

            # Check hard constraints
            constraints_met, violations = campaign.check_constraints_met(cycle_result)
            if not constraints_met:
                print(f"[Director] Hard constraints violated: {violations}")

            # Decide on next cycle (using best result from parallel evaluations)
            cycle_decision = await self._plan_beck_next_cycle(
                campaign=campaign,
                cycle_number=cycle,
                cycle_result=cycle_result,
                objective_scores=objective_scores,
                multi_objective=multi_objective,
                constraints=constraints,
                history=cycle_history,
                parallel_results=parallel_summary,
            )

            # Record cycle (best result if parallel)
            cycle_history.append({
                "cycle": cycle,
                "parameters": cycle_result.get("parameters", {}),
                "objective_scores": objective_scores,
                "decision": cycle_decision.get("decision"),
                "evaluations": parallel if parallel > 1 else 1,
            })

            # Add best result to campaign iteration tracking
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
        if parallel > 1:
            print(f"[Director] Total evaluations: {total_evaluations}")
        print(f"[Director] Pareto front size: {len(campaign.pareto_front)}")
        if campaign.best_result:
            print(f"[Director] Best parameters: {campaign.best_parameters}")
        print(f"[Director] State saved to: {final_path}")
        print(f"{'='*60}\n")

        return {
            "status": "success",
            "campaign_id": campaign.id,
            "campaign_status": campaign.status,
            "summary": campaign.get_summary(),
            "pareto_front": campaign.pareto_front,
            "cycle_history": cycle_history,
            "total_evaluations": total_evaluations,
            "state_path": str(final_path),
        }

    def _fetch_material_properties(self, molten_salt: str) -> dict:
        """Fetch material properties from data backend.

        Returns a dict with density, lithium_density, formation_energy, etc.
        Uses cached values if available.
        """
        # Check cache
        if self._material_properties and self._material_properties.get("name") == molten_salt:
            return self._material_properties

        # Fetch from data backend
        props = self._data_backend.get_molten_salt_properties(molten_salt)

        if props:
            self._material_properties = {
                "name": props.name,
                "density_g_cm3": props.density_g_cm3,
                "lithium_density_g_cm3": props.lithium_density_g_cm3,
                "reference_temperature_k": props.reference_temperature_k,
                "density_temp_coefficient": props.density_temp_coefficient,
                "melting_point_k": props.melting_point_k,
                "be_solubility_limit": props.be_solubility_limit,
                "formation_energy_ev_atom": props.formation_energy_ev_atom,
                "data_source": props.data_source,
            }
            if self._verbose:
                print(f"[Director] Material properties from {props.data_source}:")
                print(f"           density={props.density_g_cm3:.3f} g/cm³, "
                      f"Li_density={props.lithium_density_g_cm3:.3f} g/cm³, "
                      f"E_form={props.formation_energy_ev_atom:.3f} eV/atom")
        else:
            # Fallback to hardcoded defaults
            self._material_properties = {
                "name": molten_salt,
                "density_g_cm3": 1.94,
                "lithium_density_g_cm3": 0.28,
                "reference_temperature_k": 800.0,
                "density_temp_coefficient": 0.00039,
                "melting_point_k": 732.0,
                "be_solubility_limit": 0.01,
                "formation_energy_ev_atom": -3.18,
                "data_source": "hardcoded",
            }

        return self._material_properties

    async def _execute_beck_cycle(
        self,
        campaign: CampaignState,
        cycle_number: int,
        constraints: dict,
        base_composition: dict | None,
        site: str | None = None,
    ) -> dict:
        """Execute a single Beck cycle with all 6 stages.

        Args:
            campaign: Campaign state
            cycle_number: Current cycle number
            constraints: Parameter constraints
            base_composition: Optional base composition
            site: Optional site name for distributed execution (e.g., 'sophia', 'polaris')

        Returns:
            Cycle result dict
        """
        tracer = get_tracer()
        stage_results = {}

        # Get backends for this site (or default)
        backends = self._get_backends_for_site(site)

        # Extract all adjustable parameters from constraints
        # These are updated by LLM's next_cycle_parameters between cycles
        parameters = {
            "li6_enrichment": constraints.get("li6_enrichment", 0.3),
            "temperature_k": constraints.get("temperature_k", 850),
            "be_concentration": constraints.get("be_concentration", 0.005),
            "blanket_thickness_cm": constraints.get("blanket_thickness_cm", 50),
            "neutron_multiplier": constraints.get("neutron_multiplier"),
            "molten_salt": constraints.get("molten_salt", "FLiBe"),
            "dft_accuracy_threshold": constraints.get("dft_accuracy_threshold", 0.95),
            "t2_yield_threshold": constraints.get("t2_yield_threshold", 0.85),
            "site": site,  # Track which site this ran on
        }

        # Fetch material properties from data backend
        material_props = self._fetch_material_properties(parameters["molten_salt"])
        parameters["material_properties"] = material_props

        site_label = f" @ {site}" if site else ""
        if self._verbose:
            print(f"[Director] Cycle {cycle_number} parameters{site_label}: li6={parameters['li6_enrichment']:.2f}, "
                  f"T={parameters['temperature_k']}K, Be={parameters['be_concentration']:.4f}")

        # Stage 1: Screening
        print(f"[Director] Stage 1: Screening{site_label}")
        if tracer:
            with tracer.start_as_current_span(f"beck.cycle.{cycle_number}.screening"):
                stage_results["screening"] = await self._execute_beck_stage(
                    stage=1, stage_name="screening", parameters=parameters,
                    campaign=campaign, cycle=cycle_number, backends=backends
                )
        else:
            stage_results["screening"] = await self._execute_beck_stage(
                stage=1, stage_name="screening", parameters=parameters,
                campaign=campaign, cycle=cycle_number, backends=backends
            )

        # Check screening threshold
        screening_tbr = stage_results["screening"].get("outputs", {}).get("tbr", 0)
        if screening_tbr < constraints.get("tbr_threshold", 1.05):
            print(f"[Director] Screening TBR {screening_tbr} below threshold, but continuing")

        # Stage 2: HPC Chemistry
        print(f"[Director] Stage 2: HPC Chemistry{site_label}")
        stage_results["chemistry"] = await self._execute_beck_stage(
            stage=2, stage_name="chemistry", parameters=parameters,
            prior_results=stage_results.get("screening", {}),
            campaign=campaign, cycle=cycle_number, backends=backends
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
            print(f"[Director] Stage 3: Quantum Corrections{site_label} ({', '.join(reasons)})")
            stage_results["quantum"] = await self._execute_beck_stage(
                stage=3, stage_name="quantum", parameters=parameters,
                prior_results=stage_results.get("chemistry", {}),
                campaign=campaign, cycle=cycle_number, backends=backends
            )
        else:
            print(f"[Director] Stage 3: SKIPPED (DFT accuracy {dft_accuracy:.2f} >= {accuracy_threshold}, uncertainty {dft_uncertainty:.2f} <= {uncertainty_threshold})")
            stage_results["quantum"] = {"status": "skipped", "reason": "DFT accuracy sufficient"}

        # Stage 4: Quantum ML (conditional on Stage 3)
        if stage_results["quantum"].get("status") != "skipped":
            print(f"[Director] Stage 4: Quantum-Enhanced ML{site_label}")
            stage_results["quantum_ml"] = await self._execute_beck_stage(
                stage=4, stage_name="quantum_ml", parameters=parameters,
                prior_results=stage_results.get("quantum", {}),
                campaign=campaign, cycle=cycle_number, backends=backends
            )
        else:
            print(f"[Director] Stage 4: SKIPPED (Stage 3 was skipped)")
            stage_results["quantum_ml"] = {"status": "skipped", "reason": "Quantum stage skipped"}

        # Stage 5: T2 Optimization
        print(f"[Director] Stage 5: T2 Optimization{site_label}")
        stage_results["optimization"] = await self._execute_beck_stage(
            stage=5, stage_name="optimization", parameters=parameters,
            prior_results={
                "chemistry": stage_results.get("chemistry", {}),
                "quantum_ml": stage_results.get("quantum_ml", {}),
            },
            campaign=campaign, cycle=cycle_number, backends=backends
        )

        # Check T2 yield for additives
        t2_yield = stage_results["optimization"].get("outputs", {}).get("t2_yield", 0.8)
        if t2_yield < constraints.get("t2_yield_threshold", 0.85):
            print(f"[Director] T2 yield {t2_yield:.2f} below threshold, evaluating additives")
            stage_results["additives"] = await self._execute_beck_stage(
                stage=5, stage_name="additives", parameters=parameters,
                prior_results=stage_results,  # Pass all results so we can access chemistry & quantum
                campaign=campaign, cycle=cycle_number, backends=backends
            )
            # Log the improved T2 yield
            improved_t2 = stage_results["additives"].get("outputs", {}).get("improved_t2_yield", 0)
            print(f"[Director] After Be additive: T2 yield = {improved_t2:.2%}")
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

    def _generate_parameter_variations(
        self,
        base_constraints: dict,
        num_variations: int,
        cycle_number: int,
    ) -> list[dict]:
        """Generate parameter variations for parallel evaluation.

        Creates variations by perturbing key parameters around base values.
        Uses Latin hypercube-like sampling for better coverage.

        Args:
            base_constraints: Base parameter values
            num_variations: Number of variations to generate
            cycle_number: Current cycle (affects variation range)

        Returns:
            List of constraint dicts, each a variation of base
        """
        import random

        preset = base_constraints.get("preset", "default")

        # Define parameter ranges based on preset
        if preset == "AL":
            # Atomic Landscape (AL) preset - explores FLiBe composition space:
            # - Li-6 enrichment: 7% (natural) to 100%
            # - Li atomic fraction: 25-35% (classic is 28%)
            # - Be atomic fraction: 10-30% (classic is 15%)
            # - Temperature: 800-950 K
            param_ranges = {
                "li6_enrichment": (0.07, 1.0),  # Natural Li to pure Li-6
                "temperature_k": (800, 950),
                "li_at_fraction": (0.25, 0.35),  # Al: Li 25-35 at%
                "be_at_fraction": (0.10, 0.30),  # Al: Be 10-30 at%
                "blanket_thickness_cm": (30, 70),
            }
            # Rounding config for AL parameters
            rounding = {
                "temperature_k": 0,  # Round to integer
                "li6_enrichment": 2,  # 2 decimal places
                "li_at_fraction": 2,
                "be_at_fraction": 2,
                "blanket_thickness_cm": 1,
            }
        else:
            # Default preset: original Li2BeF4 with fixed composition
            param_ranges = {
                "li6_enrichment": (0.1, 0.9),  # 10-90% Li-6
                "temperature_k": (750, 950),
                "be_concentration": (0.001, 0.015),  # Be additive
                "blanket_thickness_cm": (30, 70),
            }
            rounding = {
                "temperature_k": 0,
                "li6_enrichment": 2,
                "be_concentration": 4,
                "blanket_thickness_cm": 1,
            }

        variations = []

        # First variation is always the base
        variations.append(base_constraints.copy())

        # Generate remaining variations
        for i in range(1, num_variations):
            var = base_constraints.copy()

            # Vary each parameter
            for param, (low, high) in param_ranges.items():
                base_val = base_constraints.get(param)
                if base_val is not None:
                    # Sample within range, biased toward base value
                    # As cycles progress, narrow the range (exploitation vs exploration)
                    exploration_factor = max(0.3, 1.0 - cycle_number * 0.1)
                    range_width = (high - low) * exploration_factor

                    # Center around base value
                    var_low = max(low, base_val - range_width / 2)
                    var_high = min(high, base_val + range_width / 2)

                    var[param] = random.uniform(var_low, var_high)

                    # Round appropriately
                    decimals = rounding.get(param, 2)
                    if decimals == 0:
                        var[param] = round(var[param])
                    else:
                        var[param] = round(var[param], decimals)

            variations.append(var)

        return variations

    async def _execute_beck_stage(
        self,
        stage: int,
        stage_name: str,
        parameters: dict,
        prior_results: dict | None = None,
        campaign: "CampaignState | None" = None,
        cycle: int | None = None,
        backends: dict | None = None,
    ) -> dict:
        """Execute a single Beck workflow stage using BeckPhysicsModel.

        Uses consistent physics model so optimization can converge to
        actual optima rather than random values.

        Args:
            stage: Stage number (1-6)
            stage_name: Stage name (screening, chemistry, quantum, etc.)
            parameters: Execution parameters
            prior_results: Results from prior stages
            campaign: Campaign state for tracing
            cycle: Cycle number
            backends: Optional dict with 'chemistry', 'quantum', 'neutronics' backends
                     If not provided, uses self._*_backend defaults
        """
        import time

        start_time = time.time()

        # Use provided backends or fall back to defaults
        chemistry_backend = backends.get('chemistry', self._chemistry_backend) if backends else self._chemistry_backend
        quantum_backend = backends.get('quantum', self._quantum_backend) if backends else self._quantum_backend

        # Log stage start
        if campaign:
            campaign.add_stage_trace(stage=stage_name, event="start", cycle=cycle)

        # Simulate stage execution time
        await asyncio.sleep(0.2)

        # Extract parameters with defaults
        li6_enrichment = parameters.get("li6_enrichment", 0.3)
        temperature_k = parameters.get("temperature_k", 850)
        be_concentration = parameters.get("be_concentration", 0.005)
        blanket_thickness_cm = parameters.get("blanket_thickness_cm", 50)
        neutron_multiplier = parameters.get("neutron_multiplier")

        if stage_name == "screening":
            # Stage 1: Neutronics screening
            physics_result = self._physics.screening(
                li6_enrichment=li6_enrichment,
                temperature_k=temperature_k,
                blanket_thickness_cm=blanket_thickness_cm,
                neutron_multiplier=neutron_multiplier,
            )
            result = {
                "status": "completed",
                "outputs": {
                    "tbr": round(physics_result.tbr, 4),
                    "heat_transport_efficiency": round(physics_result.heat_transport_efficiency, 4),
                    "neutron_leakage": round(physics_result.neutron_leakage, 4),
                    "li_density_g_cm3": round(physics_result.li_density_g_cm3, 4),
                    "needs_multiplier": physics_result.needs_multiplier,
                },
            }

        elif stage_name == "chemistry":
            # Stage 2: HPC Chemistry / DFT - uses configurable backend
            screening_data = prior_results.get("screening", {}).get("outputs", {})
            material_props = parameters.get("material_properties", {})
            chemistry_result = chemistry_backend.analyze_retention(
                material=parameters.get("molten_salt", "FLiBe"),
                temperature_k=temperature_k,
                screening_results=screening_data,
                material_properties=material_props,
            )
            result = {
                "status": "completed",
                "outputs": {
                    "accuracy": round(chemistry_result.dft_accuracy, 4),
                    "uncertainty": round(chemistry_result.dft_uncertainty, 4),
                    "t2_yield": round(chemistry_result.t2_yield, 4),
                    "species_distribution": {k: round(v, 4) for k, v in chemistry_result.species_distribution.items()},
                    "binding_energies_ev": {k: round(v, 3) for k, v in chemistry_result.binding_energies_ev.items()},
                    "nn_trained": chemistry_result.nn_trained,
                },
            }

        elif stage_name == "quantum":
            # Stage 3: Quantum corrections - uses configurable backend
            chemistry_data = prior_results.get("chemistry", {}).get("outputs", {})
            accuracy_threshold = parameters.get("dft_accuracy_threshold", 0.95)
            quantum_result = quantum_backend.compute_corrections(
                chemistry_results=chemistry_data,
                accuracy_threshold=accuracy_threshold,
            )
            result = {
                "status": "completed",
                "skipped": not quantum_result.applied,
                "skip_reason": quantum_result.skip_reason,
                "outputs": {
                    "applied": quantum_result.applied,
                    "energy_correction_ev": round(quantum_result.energy_correction_ev, 4),
                    "corrected_binding_energies_ev": {
                        k: round(v, 3) for k, v in quantum_result.corrected_binding_energies_ev.items()
                    },
                    "uncertainty_reduction": round(quantum_result.uncertainty_reduction, 4),
                    "cluster_count": quantum_result.cluster_count,
                    "converged_clusters": quantum_result.converged_clusters,
                },
            }

        elif stage_name == "quantum_ml":
            # Stage 4: Quantum-enhanced ML (implicit - corrections flow through)
            quantum_data = prior_results.get("quantum", {}).get("outputs", {})
            applied = quantum_data.get("applied", False)

            if not applied:
                result = {
                    "status": "completed",
                    "skipped": True,
                    "skip_reason": "Quantum stage was skipped",
                    "outputs": {"retrained": False},
                }
            else:
                # Improved accuracy from quantum corrections
                chemistry_data = prior_results.get("chemistry", {}).get("outputs", {})
                base_accuracy = chemistry_data.get("accuracy", 0.9)
                improved_accuracy = min(0.98, base_accuracy + 0.05)

                result = {
                    "status": "completed",
                    "outputs": {
                        "improved_accuracy": round(improved_accuracy, 4),
                        "retrained": True,
                    },
                }

        elif stage_name == "optimization":
            # Stage 5: T2 optimization (before additives)
            chemistry_data = prior_results.get("chemistry", {}).get("outputs", {})
            screening_data = prior_results.get("screening", {}).get("outputs", {})

            result = {
                "status": "completed",
                "outputs": {
                    "t2_yield": chemistry_data.get("t2_yield", 0.25),
                    "tbr": screening_data.get("tbr", 1.0),
                    "tritium_species": chemistry_data.get("species_distribution", {}),
                },
            }

        elif stage_name == "additives":
            # Stage 5b: Additive optimization (Be for T2 production) - uses backend
            chemistry_data = prior_results.get("chemistry", {}).get("outputs", {})
            quantum_data = prior_results.get("quantum", {}).get("outputs", {})

            # Use chemistry backend for additive reaction with the existing chemistry data
            additive_result = self._chemistry_backend.compute_additive_reaction(
                temperature_k=temperature_k,
                be_concentration=be_concentration,
                chemistry_results=chemistry_data,  # Pass existing chemistry results
                quantum_corrections=quantum_data if quantum_data.get("applied") else None,
            )
            result = {
                "status": "completed",
                "outputs": {
                    "additive": additive_result.additive,
                    "additive_applied": additive_result.applied,
                    "be_concentration": round(additive_result.concentration, 4),
                    "improved_t2_yield": round(additive_result.t2_yield, 4),
                    "reaction_extent": round(additive_result.reaction_extent, 4),
                    "species_distribution": {k: round(v, 4) for k, v in additive_result.species_distribution.items()},
                    "solubility_limited": additive_result.solubility_limited,
                },
            }

        else:
            result = {"status": "completed", "outputs": {}}

        # Log stage end with result summary
        if campaign:
            duration_ms = (time.time() - start_time) * 1000
            outputs = result.get("outputs", {})
            # Create a brief summary of key outputs
            summary_parts = []
            if "tbr" in outputs:
                summary_parts.append(f"TBR={outputs['tbr']:.3f}")
            if "t2_yield" in outputs:
                summary_parts.append(f"T2={outputs['t2_yield']:.2%}")
            if "improved_t2_yield" in outputs:
                summary_parts.append(f"T2={outputs['improved_t2_yield']:.2%}")
            if "accuracy" in outputs:
                summary_parts.append(f"acc={outputs['accuracy']:.2%}")
            if "applied" in outputs:
                summary_parts.append(f"applied={outputs['applied']}")
            summary = ", ".join(summary_parts) if summary_parts else "completed"

            campaign.add_stage_trace(
                stage=stage_name,
                event="end",
                cycle=cycle,
                result_summary=summary,
            )
            campaign.add_agent_trace(
                agent="DirectorAgent",
                action=f"execute_{stage_name}",
                parameters=parameters,
                result_summary=summary,
                cycle=cycle,
                stage=stage_name,
                duration_ms=duration_ms,
            )

        return result

    def _should_run_quantum(
        self,
        dft_accuracy: float,
        dft_uncertainty: float,
        constraints: dict,
    ) -> bool:
        """Determine if quantum stage should run based on DFT accuracy."""
        # Check config for always_run_quantum setting
        try:
            from ..config import get_workflow_config
            workflow_config = get_workflow_config()
            if workflow_config.always_run_quantum:
                return True
            accuracy_threshold = workflow_config.dft_accuracy_threshold
            uncertainty_threshold = workflow_config.uncertainty_threshold
        except ImportError:
            accuracy_threshold = constraints.get("dft_accuracy_threshold", 0.95)
            uncertainty_threshold = 0.02

        # Run quantum if DFT is not accurate enough
        return dft_accuracy < accuracy_threshold or dft_uncertainty > uncertainty_threshold

    def _aggregate_beck_outputs(self, stage_results: dict) -> dict:
        """Aggregate outputs from all Beck stages into final result."""
        outputs = {}

        # Get results from each stage
        screening = stage_results.get("screening", {}).get("outputs", {})
        chemistry = stage_results.get("chemistry", {}).get("outputs", {})
        quantum = stage_results.get("quantum", {}).get("outputs", {})
        optimization = stage_results.get("optimization", {}).get("outputs", {})
        additives = stage_results.get("additives", {}).get("outputs", {})

        # TBR from screening (doesn't change)
        outputs["tbr"] = screening.get("tbr", 0)
        outputs["heat_transport_efficiency"] = screening.get("heat_transport_efficiency", 0)
        outputs["neutron_leakage"] = screening.get("neutron_leakage", 0)

        # T2 yield - use additives result if applied, otherwise chemistry
        if additives.get("additive_applied"):
            outputs["t2_yield"] = additives.get("improved_t2_yield", 0)
            outputs["species_distribution"] = additives.get("species_distribution", {})
        else:
            outputs["t2_yield"] = chemistry.get("t2_yield", optimization.get("t2_yield", 0))
            outputs["species_distribution"] = chemistry.get("species_distribution", {})

        # DFT/quantum accuracy
        outputs["dft_accuracy"] = chemistry.get("accuracy", 0)
        outputs["quantum_applied"] = quantum.get("applied", False)
        if quantum.get("applied"):
            outputs["energy_correction_ev"] = quantum.get("energy_correction_ev", 0)

        # Additive info
        outputs["additives_applied"] = additives.get("additive_applied", False)
        if additives.get("additive_applied"):
            outputs["additive"] = additives.get("additive", "none")
            outputs["be_concentration"] = additives.get("be_concentration", 0)
            outputs["reaction_extent"] = additives.get("reaction_extent", 0)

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
        parallel_results: list[dict] | None = None,
    ) -> dict:
        """Use LLM to decide whether to continue to next Beck cycle."""
        user_prompt = format_beck_cycle_prompt(
            cycle_number=cycle_number,
            stage_results=cycle_result.get("stage_results", {}),
            multi_objective=multi_objective,
            objective_scores=objective_scores,
            constraints=constraints,
            history=history,
            parallel_results=parallel_results,
        )

        response = await self._reason(
            BECK_CYCLE_DECISION_PROMPT, user_prompt, max_tokens=1024,
            campaign=campaign, cycle=cycle_number, stage="decision"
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

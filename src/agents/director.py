"""Director agent for legacy planning and adaptive-control compatibility.

The Director no longer owns Beck campaign evaluation, scoring, Pareto logic,
or convergence decisions. New campaigns are coordinated by CoordinatorAgent
and evaluated by EvaluatorAgent. The Director remains available for:

- plan_workflow: generate a composition from a high-level objective
- on_step_complete: legacy adaptive-control callback
- run_inner_loop: compatibility wrapper around the shared topical-agent flow
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Any

from academy.agent import Agent, Handle, action

from ..backends import get_data_backend
from ..llm_fallback import LLMProvider, create_llm
from ..metrics import record_computation
from ..prompts import (
    ADAPTATION_SYSTEM_PROMPT,
    PLANNING_SYSTEM_PROMPT,
    format_adaptation_prompt,
    format_planning_prompt,
)


class DirectorAgent(Agent):
    """Legacy planner/adaptive controller.

    Beck campaign execution is intentionally delegated to the
    CoordinatorAgent/ExpGenerationAgent/EvaluatorAgent path.
    """

    def __init__(
        self,
        llm: LLMProvider | None = None,
        verbose: bool = True,
        log_llm: bool = True,
    ) -> None:
        super().__init__()
        self._llm = llm or create_llm(verbose=verbose)
        self._verbose = verbose
        self._log_llm = log_llm
        self._llm_call_count = 0
        self._orchestrator: Handle | None = None
        self._data_service: Handle | None = None
        self._data_backend = get_data_backend()
        self._current_objective: str | None = None
        self._available_materials: list[dict] | None = None

    @action
    async def health(self) -> dict:
        return {
            "status": "healthy",
            "service": "director",
            "role": "legacy_planning_adaptive_control",
            "llm_provider": self._llm.name,
            "llm_calls": self._llm_call_count,
            "has_orchestrator": self._orchestrator is not None,
            "has_data_service": self._data_service is not None,
            "current_objective": self._current_objective,
        }

    @action
    async def configure(self, verbose: bool = True, log_llm: bool = True) -> dict:
        self._verbose = verbose
        self._log_llm = log_llm
        return {"status": "configured", "verbose": verbose, "log_llm": log_llm}

    @action
    async def set_orchestrator(self, orchestrator: Handle) -> dict:
        self._orchestrator = orchestrator
        return {"status": "registered"}

    @action
    async def set_data_service(self, data_service: Handle) -> dict:
        self._data_service = data_service
        if self._verbose:
            print("[Director] Data service registered")
        return {"status": "registered"}

    @action
    async def plan_workflow(
        self,
        objective: str,
        constraints: dict | None = None,
    ) -> dict:
        """Generate a workflow composition to achieve an objective."""

        constraints = constraints or {}
        self._current_objective = objective
        if self._verbose:
            print(f"\n[Director] Planning workflow for: {objective}")

        materials = await self._fetch_available_materials()
        user_prompt = format_planning_prompt(
            objective,
            constraints,
            self._format_materials_context(materials),
        )
        response = await self._reason(PLANNING_SYSTEM_PROMPT, user_prompt)

        try:
            composition = self._parse_json_response(response)
            composition.setdefault("id", str(uuid.uuid4()))
            composition.setdefault("version", "1.0.0")
            return {"status": "success", "composition": composition}
        except json.JSONDecodeError as exc:
            return {
                "status": "error",
                "error": f"Invalid JSON from LLM: {exc}",
                "raw_response": response,
            }

    @action
    async def on_step_complete(
        self,
        step: dict,
        result: dict,
        context: dict,
    ) -> dict:
        """Legacy adaptive-control callback after a workflow step completes."""

        if not self._current_objective:
            return {"decision": "continue", "reason": "No objective set"}

        user_prompt = format_adaptation_prompt(
            step=step,
            result=result,
            context=context,
            objective=self._current_objective,
        )
        response = await self._reason(ADAPTATION_SYSTEM_PROMPT, user_prompt, max_tokens=512)

        try:
            return self._parse_json_response(response)
        except json.JSONDecodeError:
            return {"decision": "continue", "reason": "Could not parse LLM response"}

    @action
    async def run_inner_loop(
        self,
        parameters: dict,
        objectives: dict,
        constraints: dict | None = None,
    ) -> dict:
        """Compatibility wrapper around the shared topical-agent inner flow."""

        from ..inner_loop import execute_inner_flow

        return await execute_inner_flow(
            parameters=parameters,
            objectives=objectives,
            constraints=constraints or {},
            metadata={"runner": "director_compat", "flow_id": str(uuid.uuid4())},
        )

    @action
    async def run_campaign(
        self,
        objective: str,
        constraints: dict | None = None,
        campaign_dir: str = "campaigns",
        base_composition_path: str | None = None,
    ) -> dict:
        """Deprecated compatibility endpoint."""

        return {
            "status": "deprecated",
            "error": (
                "DirectorAgent.run_campaign no longer owns campaign evaluation. "
                "Use run_coordinator_campaign or CoordinatorAgent.start_campaign."
            ),
        }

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
        """Deprecated compatibility endpoint."""

        return {
            "status": "deprecated",
            "error": (
                "DirectorAgent.run_beck_campaign no longer owns Beck campaign evaluation. "
                "Use run_coordinator_campaign or CoordinatorAgent.start_campaign."
            ),
        }

    async def _fetch_available_materials(self, constraints: dict | None = None) -> list[dict]:
        if self._data_service:
            try:
                result = await self._data_service.query_materials(constraints=constraints or {})
                if result.get("status") == "completed":
                    materials = result.get("outputs", {}).get("materials", [])
                    self._available_materials = materials
                    return materials
            except Exception as exc:
                if self._verbose:
                    print(f"[Director] Data service query failed: {exc}")

        try:
            materials = [
                record.__dict__
                for record in self._data_backend.query_materials(constraints or {})
            ]
            self._available_materials = materials
            return materials
        except Exception:
            return []

    def _format_materials_context(self, materials: list[dict]) -> str:
        if not materials:
            return "No material catalog available. Use common breeder materials like FLiBe."

        lines = ["Available materials from catalog:"]
        for mat in materials[:10]:
            label = mat.get("id") or mat.get("formula") or mat.get("name") or "unknown"
            props = []
            if "lithium_density" in mat:
                props.append(f"Li density: {mat['lithium_density']} g/cm3")
            if "melting_point_k" in mat:
                props.append(f"melting point: {mat['melting_point_k']}K")
            if "phase" in mat:
                props.append(str(mat["phase"]))
            lines.append(f"  - {label}: {', '.join(props) if props else 'properties available'}")
        return "\n".join(lines)

    async def _reason(
        self,
        system: str,
        user: str,
        max_tokens: int = 2048,
    ) -> str:
        import time

        self._llm_call_count += 1
        call_id = self._llm_call_count
        if self._verbose:
            print(f"[Director] Calling {self._llm.name} (call #{call_id})")

        start_time = time.time()
        response = await asyncio.to_thread(
            self._llm.complete,
            system=system,
            user=user,
            max_tokens=max_tokens,
        )
        duration_s = time.time() - start_time
        record_computation(
            agent="llm",
            operation="director_reasoning",
            site=self._llm.name,
            compute_time_s=duration_s,
            bytes_sent=len(system) + len(user),
            bytes_received=len(response),
        )

        if self._log_llm:
            print(f"[Director LLM #{call_id}] {len(response)} chars")
        return response

    def _parse_json_response(self, response: str) -> dict:
        text = response.strip()
        match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
        if match:
            return json.loads(match.group(1))
        start = text.find("{")
        if start != -1:
            depth = 0
            for i, char in enumerate(text[start:], start):
                if char == "{":
                    depth += 1
                elif char == "}":
                    depth -= 1
                    if depth == 0:
                        return json.loads(text[start : i + 1])
        return json.loads(text)

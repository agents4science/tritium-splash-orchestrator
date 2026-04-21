"""VISTA-Backend client interface and implementations.

VISTA-Backend is an external service that recommends experiment parameterizations
based on a search space, prior history, and domain context. When available, it
replaces the LLM-based parameter generation in ExpGenerationAgent.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class VISTABackendClient(Protocol):
    """Interface to the VISTA Backend for parameter suggestions.

    VISTA-Backend accepts a search space, prior history, and domain context,
    and returns a suggested parameterization for the next experiment.
    """

    async def get_parameter_suggestion(
        self,
        search_space: dict[str, Any],
        history: list[dict],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        """Get the next parameter suggestion from VISTA-Backend.

        Args:
            search_space: Parameter names mapped to their ranges or allowed values.
                          Example: {"li6_enrichment": [0.07, 1.0], "temperature_k": [700, 1000]}
            history: List of prior experiment records with 'parameters' and 'scores' keys.
            context: Domain-specific context (objectives, thresholds, preset, etc.)

        Returns:
            Dict with at minimum a 'parameters' key containing suggested values.
            Example: {"parameters": {"li6_enrichment": 0.35, "temperature_k": 875}, "reasoning": "..."}
        """
        ...


class VISTABackendStub:
    """Development stub for VISTA-Backend.

    Uses the existing LLM-based parameter generation as a placeholder until the
    real VISTA-Backend API is available. Wraps the logic originally in
    DirectorAgent._plan_next_iteration() and _generate_parameter_variations().
    """

    def __init__(self, llm: Any | None = None, verbose: bool = True) -> None:
        from ..llm_fallback import create_llm
        self._llm = llm or create_llm(verbose=verbose)
        self._verbose = verbose

    async def get_parameter_suggestion(
        self,
        search_space: dict[str, Any],
        history: list[dict],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        """Generate next parameters using LLM reasoning as VISTA-Backend stand-in."""
        from ..prompts import CAMPAIGN_SYSTEM_PROMPT

        objective = context.get("objective", "optimize tritium breeding")
        preset = context.get("preset", "default")

        # Format recent history for LLM (last 5 entries)
        history_lines: list[str] = []
        for i, record in enumerate(history[-5:], 1):
            params = record.get("parameters", {})
            scores = record.get("objective_scores", record.get("scores", {}))
            history_lines.append(f"  Eval {i}: params={params}, scores={scores}")
        history_str = "\n".join(history_lines) if history_lines else "  No prior history"

        user_prompt = f"""Campaign objective: {objective}
Preset: {preset}

Search space (parameter name → [min, max] or allowed values):
{json.dumps(search_space, indent=2)}

Prior experiment history (most recent last):
{history_str}

Additional context:
{json.dumps(context, indent=2)}

Based on the search space and history, recommend the next parameter set to evaluate.
Return a JSON object:
{{
  "parameters": {{<param_name>: <value>, ...}},
  "reasoning": "<brief explanation of why these values were chosen>"
}}"""

        try:
            response = await asyncio.to_thread(
                self._llm.complete,
                system=CAMPAIGN_SYSTEM_PROMPT,
                user=user_prompt,
                max_tokens=512,
            )
            result = _parse_json_response(response)
            if "parameters" not in result:
                # LLM returned something else; wrap it
                result = {"parameters": result, "reasoning": "direct parameter dict from LLM"}
            return result
        except Exception as e:
            if self._verbose:
                print(f"[VISTABackendStub] LLM suggestion failed ({e}), using midpoint fallback")
            return _midpoint_suggestion(search_space)


class VISTABackendHTTPClient:
    """HTTP client for the real VISTA-Backend API.

    To be implemented when the VISTA-Backend API is available. The API will
    accept: search_space, history, context and return parameter suggestions.

    Usage (future):
        client = VISTABackendHTTPClient(base_url="https://vista-backend.example.com")
        suggestion = await client.get_parameter_suggestion(search_space, history, context)
    """

    def __init__(self, base_url: str, api_key: str | None = None) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key

    async def get_parameter_suggestion(
        self,
        search_space: dict[str, Any],
        history: list[dict],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        """Call VISTA-Backend HTTP API for a parameter suggestion."""
        try:
            import aiohttp
        except ImportError:
            raise ImportError(
                "aiohttp is required for VISTABackendHTTPClient. "
                "Install it with: pip install aiohttp"
            )

        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        payload = {
            "search_space": search_space,
            "history": history,
            "context": context,
        }

        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{self._base_url}/suggest",
                json=payload,
                headers=headers,
            ) as resp:
                resp.raise_for_status()
                return await resp.json()


def create_vista_backend(
    backend_type: str = "stub",
    **kwargs: Any,
) -> VISTABackendClient:
    """Factory function to create a VISTA-Backend client.

    Args:
        backend_type: "stub" for LLM-based dev stub, "http" for real API
        **kwargs: Arguments passed to the client constructor

    Returns:
        VISTABackendClient instance
    """
    if backend_type == "stub":
        return VISTABackendStub(**kwargs)
    elif backend_type == "http":
        return VISTABackendHTTPClient(**kwargs)
    else:
        raise ValueError(
            f"Unknown VISTA backend type: {backend_type!r}. Use 'stub' or 'http'."
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_json_response(text: str) -> dict:
    """Parse JSON from an LLM response, handling markdown code fences."""
    text = text.strip()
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


def _midpoint_suggestion(search_space: dict[str, Any]) -> dict[str, Any]:
    """Return the midpoint of each parameter range as a fallback suggestion."""
    parameters: dict[str, Any] = {}
    for param, bounds in search_space.items():
        if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
            lo, hi = bounds[0], bounds[1]
            parameters[param] = (lo + hi) / 2
        elif isinstance(bounds, dict):
            lo = bounds.get("min", 0)
            hi = bounds.get("max", lo)
            parameters[param] = (lo + hi) / 2
        else:
            parameters[param] = bounds
    return {"parameters": parameters, "reasoning": "midpoint fallback (no LLM available)"}

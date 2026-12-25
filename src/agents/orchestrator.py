"""Orchestrator agent for coordinating multi-service scientific workflows."""

import asyncio
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from academy.agent import Agent, Handle, action

from ..condition import ConditionEvaluator
from ..telemetry import get_tracer

#: Sentinel distinguishing "path missing from context" from "path resolves
#: to None" during template resolution.
_UNRESOLVED = object()


def _safe_eval_arithmetic(expr: str, variables: dict[str, Any]) -> float:
    """Evaluate a pure-arithmetic formula over named variables.

    AST-whitelisted replacement for eval(): only numeric constants, variable
    names, + - * / ** and unary minus are allowed — a formula can never call
    code. Name resolution beats the old textual substitution, which also
    mis-substituted overlapping variable names.
    """
    import ast

    allowed_binops = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)

    def _walk(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return _walk(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float)):
                return float(node.value)
            raise ValueError(f"non-numeric constant {node.value!r}")
        if isinstance(node, ast.Name):
            if node.id in variables:
                return float(variables[node.id])
            raise ValueError(f"unknown variable {node.id!r}")
        if isinstance(node, ast.BinOp) and isinstance(node.op, allowed_binops):
            left, right = _walk(node.left), _walk(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return left / right
            return left ** right
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            value = _walk(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        raise ValueError(f"disallowed expression element: {type(node).__name__}")

    return _walk(ast.parse(expr, mode="eval"))


def _get_service_classes() -> dict:
    """Get service name to agent class mapping.

    Deferred import to avoid circular dependency.
    """
    from . import NeutronicsAgent, ChemistryAgent, QuantumAgent, DataAgent
    return {
        "neutronics": NeutronicsAgent,
        "chemistry": ChemistryAgent,
        "quantum": QuantumAgent,
        "data": DataAgent,
    }


class OrchestratorAgent(Agent):
    """Central orchestrator for Splash workflow execution.

    Implements the Hub-and-Spoke pattern: receives compositions,
    resolves dependencies, dispatches to WG service agents,
    and aggregates results with full provenance tracking.
    """

    def __init__(self):
        super().__init__()
        self._version = "1.0.0"
        self._services: dict[str, Handle] = {}
        self._executions: dict[str, dict] = {}
        self._execution_count = 0
        self._current_execution_id: str | None = None
        self._current_step: str | None = None
        self._completed_steps: list[str] = []
        self._discovery_config = None  # Exchange config for on-demand discovery
        self._discovery_manager = None  # Persistent manager for discovery

    @action
    async def health(self) -> dict:
        """Health check endpoint with execution status."""
        status = {
            "status": "healthy",
            "version": self._version,
            "service": "orchestrator",
            "registered_services": list(self._services.keys()),
            "execution_count": self._execution_count,
            "active_executions": len([e for e in self._executions.values() if e.get("status") == "running"]),
        }

        # Add current execution info
        if self._current_execution_id:
            status["current_execution"] = {
                "id": self._current_execution_id[:8],
                "step": self._current_step,
                "completed_steps": len(self._completed_steps),
            }

        return status

    @action
    async def set_discovery_config(
        self,
        exchange_type: str,
        host: str | None = None,
        port: int | None = None,
        url: str | None = None,
        auth: str | None = None,
    ) -> dict:
        """Configure on-demand agent discovery.

        This allows the orchestrator to discover agents that haven't
        registered yet (e.g., after orchestrator restart).

        Args:
            exchange_type: Type of exchange (redis, cloud, http)
            host: Redis/HTTP host
            port: Redis/HTTP port
            url: Cloud exchange URL
            auth: Cloud exchange auth method

        Returns:
            Configuration confirmation
        """
        self._discovery_config = {
            "type": exchange_type,
            "host": host,
            "port": port,
            "url": url,
            "auth": auth,
        }
        print(f"[Orchestrator] Discovery configured for {exchange_type}")
        return {"status": "configured", "exchange_type": exchange_type}

    async def _ensure_discovery_manager(self) -> bool:
        """Ensure the discovery manager is initialized.

        Returns:
            True if manager is ready, False otherwise
        """
        if self._discovery_manager is not None:
            return True

        if not self._discovery_config:
            return False

        try:
            from academy.exchange import RedisExchangeFactory
            from academy.exchange.cloud.client import HttpExchangeFactory
            from academy.manager import Manager

            from ..config import DEFAULT_EXCHANGE_URL

            # Create exchange factory based on config
            config = self._discovery_config
            if config["type"] == "redis":
                factory = RedisExchangeFactory(
                    hostname=config["host"],
                    port=config["port"],
                )
            elif config["type"] == "cloud":
                factory = HttpExchangeFactory(
                    config["url"] or DEFAULT_EXCHANGE_URL,
                    auth_method=config["auth"] or "globus",
                )
            elif config["type"] == "http":
                url = f"http://{config['host']}:{config['port']}"
                factory = HttpExchangeFactory(url, ssl_verify=False)
            else:
                print(f"[Orchestrator] Unknown exchange type: {config['type']}")
                return False

            # Create persistent manager for discovery
            self._discovery_manager = await Manager.from_exchange_factory(factory)
            await self._discovery_manager.__aenter__()
            print(f"[Orchestrator] Discovery manager initialized ({config['type']})")
            return True

        except Exception as e:
            print(f"[Orchestrator] Failed to initialize discovery manager: {e}")
            return False

    async def _discover_service(self, service_name: str) -> Handle | None:
        """Discover a service agent on-demand.

        Args:
            service_name: Name of the service to discover

        Returns:
            Handle to the service, or None if not found
        """
        service_classes = _get_service_classes()
        agent_class = service_classes.get(service_name)
        if not agent_class:
            return None

        if not await self._ensure_discovery_manager():
            return None

        try:
            agent_ids = await self._discovery_manager.exchange_client.discover(agent_class)
            if agent_ids:
                handle = self._discovery_manager.get_handle(agent_ids[0])
                print(f"[Orchestrator] Discovered {service_name} agent on-demand")
                return handle
            else:
                print(f"[Orchestrator] No {service_name} agent found via discovery")

        except Exception as e:
            print(f"[Orchestrator] Failed to discover {service_name}: {e}")

        return None

    @action
    async def register_service(self, service_name: str, service: Handle) -> dict:
        """Register a WG service agent for workflow dispatch.

        Args:
            service_name: Service identifier (e.g., "chemistry", "neutronics")
            service: Handle to the service agent

        Returns:
            Registration confirmation
        """
        self._services[service_name] = service
        print(f"[Orchestrator] Registered service: {service_name}")

        # Verify service health
        try:
            health = await service.health()
            return {
                "status": "registered",
                "service": service_name,
                "service_health": health,
            }
        except Exception as e:
            return {
                "status": "registered_with_warning",
                "service": service_name,
                "warning": f"Health check failed: {e}",
            }

    @action
    async def execute_composition(
        self,
        composition: dict,
        parameters: dict | None = None,
        director: Handle | None = None,
    ) -> dict:
        """Execute a workflow composition.

        Parses the composition, resolves the step dependency graph,
        executes steps in topological order, and returns aggregated results.

        Args:
            composition: Workflow composition conforming to composition.schema.json
            parameters: Runtime parameter overrides
            director: Optional DirectorAgent handle for adaptive control callbacks

        Returns:
            Execution results with provenance
        """
        execution_id = str(uuid.uuid4())
        composition_id = composition.get("id", str(uuid.uuid4()))
        parameters = parameters or {}

        print(f"\n{'='*60}")
        print(f"[Orchestrator] Starting execution: {execution_id[:8]}...")
        print(f"[Orchestrator] Composition: {composition.get('name', 'unnamed')}")
        print(f"{'='*60}\n")

        # Initialize execution record
        execution = {
            "execution_id": execution_id,
            "composition_id": composition_id,
            "status": "running",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "step_results": {},
            "provenance": {
                "agents": [],
                "activities": [],
            },
        }
        self._executions[execution_id] = execution
        self._execution_count += 1
        self._current_execution_id = execution_id
        self._current_step = None
        self._completed_steps = []

        # Merge default parameters with runtime overrides
        resolved_params = {}
        for name, param_def in composition.get("parameters", {}).items():
            if name in parameters:
                resolved_params[name] = parameters[name]
            elif "default" in param_def:
                resolved_params[name] = param_def["default"]
            elif param_def.get("required", False):
                return self._execution_error(
                    execution, f"Missing required parameter: {name}"
                )

        print(f"[Orchestrator] Resolved parameters: {resolved_params}")

        # Build dependency graph and get execution order
        steps = composition.get("steps", [])
        try:
            execution_order = self._topological_sort(steps)
        except ValueError as e:
            return self._execution_error(execution, str(e))

        print(f"[Orchestrator] Execution order: {[s['id'] for s in execution_order]}")

        # Execute steps in order
        context = {
            "parameters": resolved_params,
            "steps": {},
        }

        for step in execution_order:
            step_id = step["id"]
            self._current_step = step_id
            print(f"\n[Orchestrator] Executing step: {step_id}")

            # Check condition before execution
            condition = step.get("condition")
            if condition:
                evaluator = ConditionEvaluator(context)
                should_execute, reason = evaluator.evaluate(condition)

                if not should_execute:
                    print(f"[Orchestrator] Skipping step {step_id}: condition not met")
                    print(f"[Orchestrator]   Condition: {condition}")
                    print(f"[Orchestrator]   Reason: {reason}")

                    # Use skip_defaults if provided, otherwise empty outputs
                    skip_outputs = step.get("skip_defaults", {})
                    context["steps"][step_id] = {"outputs": skip_outputs, "skipped": True}
                    execution["step_results"][step_id] = {
                        "status": "skipped",
                        "skip_reason": reason,
                        "condition": condition,
                        "outputs": skip_outputs,
                    }
                    continue

            try:
                result = await self._execute_step(step, context, execution)
                context["steps"][step_id] = {"outputs": result.get("outputs", {})}
                execution["step_results"][step_id] = {
                    "status": "completed",
                    "outputs": result.get("outputs", {}),
                    "metrics": result.get("metrics", {}),
                }
                self._completed_steps.append(step_id)
                print(f"[Orchestrator] Step {step_id} completed")

                # Director callback for adaptive control
                if director:
                    try:
                        decision = await director.on_step_complete(
                            step=step,
                            result=result,
                            context=context,
                        )

                        if decision.get("decision") == "abort":
                            print(f"[Orchestrator] Director aborted: {decision.get('reason')}")
                            execution["status"] = "aborted"
                            execution["abort_reason"] = decision.get("reason")
                            execution["completed_at"] = datetime.now(timezone.utc).isoformat()
                            return execution

                        if decision.get("modify_parameters"):
                            print(f"[Orchestrator] Director modified parameters: {decision['modify_parameters']}")
                            context["parameters"].update(decision["modify_parameters"])

                    except Exception as e:
                        print(f"[Orchestrator] Director callback failed: {e}")
                        # Continue execution even if director fails

            except Exception as e:
                print(f"[Orchestrator] Step {step_id} failed: {e}")
                execution["step_results"][step_id] = {
                    "status": "failed",
                    "error": str(e),
                }
                execution["status"] = "failed"
                execution["completed_at"] = datetime.now(timezone.utc).isoformat()
                return execution

        # All steps completed
        execution["status"] = "completed"
        execution["completed_at"] = datetime.now(timezone.utc).isoformat()
        self._current_execution_id = None
        self._current_step = None

        print(f"\n{'='*60}")
        print(f"[Orchestrator] Execution completed: {execution_id[:8]}...")
        print(f"{'='*60}\n")

        return execution

    async def _execute_step(
        self,
        step: dict,
        context: dict,
        execution: dict,
    ) -> dict:
        """Execute a single workflow step.

        Args:
            step: Step definition from composition
            context: Current execution context with parameters and prior results
            execution: Execution record for provenance

        Returns:
            Step execution result
        """
        service_name = step["service"]
        action_name = step["action"]
        step_id = step["id"]

        # Handle orchestrator's own actions
        if service_name == "orchestrator":
            return await self._execute_local_action(action_name, step, context)

        # Get service handle (try discovery if not registered)
        service = self._services.get(service_name)
        if not service:
            # Try on-demand discovery
            service = await self._discover_service(service_name)
            if service:
                # Cache for future use
                self._services[service_name] = service
            else:
                raise ValueError(f"Service not registered and not discoverable: {service_name}")

        # Resolve input templates
        inputs = self._resolve_templates(step.get("inputs", {}), context)
        print(f"[Orchestrator] Resolved inputs for {step_id}: {inputs}")

        # Record provenance
        activity_id = f"{execution['execution_id']}/{step_id}"
        execution["provenance"]["activities"].append({
            "id": activity_id,
            "type": action_name,
            "agent_id": service_name,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "inputs": inputs,
        })

        # Dispatch to service
        action_method = getattr(service, action_name, None)
        if action_method is None:
            raise ValueError(f"Action not found: {service_name}.{action_name}")

        # Handle timeout
        timeout = step.get("timeout_seconds", 300)

        # Wrap call in trace span if telemetry enabled
        tracer = get_tracer()
        if tracer:
            with tracer.start_as_current_span(f"{service_name}.{action_name}") as span:
                span.set_attribute("service.name", service_name)
                span.set_attribute("action.name", action_name)
                span.set_attribute("step.id", step_id)
                try:
                    result = await asyncio.wait_for(action_method(**inputs), timeout=timeout)
                    span.set_attribute("action.success", True)
                    return result
                except asyncio.TimeoutError:
                    span.set_attribute("action.success", False)
                    span.set_attribute("error.type", "timeout")
                    raise TimeoutError(f"Step {step_id} timed out after {timeout}s")
                except Exception as e:
                    span.set_attribute("action.success", False)
                    span.record_exception(e)
                    raise
        else:
            try:
                result = await asyncio.wait_for(action_method(**inputs), timeout=timeout)
            except asyncio.TimeoutError:
                raise TimeoutError(f"Step {step_id} timed out after {timeout}s")
            return result

    async def _execute_local_action(
        self,
        action_name: str,
        step: dict,
        context: dict,
    ) -> dict:
        """Execute an orchestrator-local action (e.g., aggregate_results).

        Args:
            action_name: Name of the local action
            step: Step definition
            context: Execution context

        Returns:
            Action result
        """
        inputs = self._resolve_templates(step.get("inputs", {}), context)

        if action_name == "aggregate_results":
            # Simple aggregation: evaluate formula if provided
            formula = inputs.get("formula", "")
            result_vars = {k: v for k, v in inputs.items() if k != "formula"}

            print(f"[Orchestrator] Aggregating: {formula}")
            print(f"[Orchestrator] Variables: {result_vars}")

            aggregated = {}
            if formula and "=" in formula:
                # Parse "tbr = tritium_produced * (1 - tritium_retained)"
                var_name, expr = formula.split("=", 1)
                var_name = var_name.strip()
                try:
                    value = _safe_eval_arithmetic(expr.strip(), result_vars)
                    aggregated[var_name] = round(value, 4)
                except Exception as e:
                    aggregated["formula_error"] = str(e)

            aggregated.update(result_vars)

            return {
                "status": "completed",
                "outputs": aggregated,
            }

        raise ValueError(f"Unknown orchestrator action: {action_name}")

    def _resolve_templates(self, obj: Any, context: dict) -> Any:
        """Resolve {{ template }} expressions in inputs.

        Supports:
            {{ parameters.name }} - Global parameters
            {{ steps.step_id.outputs.field }} - Prior step outputs

        Args:
            obj: Object potentially containing template strings
            context: Context with parameters and step results

        Returns:
            Object with templates resolved
        """
        if isinstance(obj, str):
            # Pattern to match {{ path.to.value }}
            pattern = r"\{\{\s*([^}]+?)\s*\}\}"

            # Check if entire string is a single template
            full_match = re.fullmatch(pattern, obj)
            if full_match:
                path = full_match.group(1).strip().split(".")
                value = self._resolve_path(path, context)
                if value is not _UNRESOLVED:
                    # A path that exists but holds None (e.g. a skipped
                    # step's skip_default) resolves to None — leaking the
                    # raw template string would pollute pass-through
                    # aggregation outputs and campaign state.
                    return value
                return obj  # Return original if path is missing

            # Otherwise, replace templates within the string
            def replace_template(match: re.Match) -> str:
                path = match.group(1).strip().split(".")
                value = self._resolve_path(path, context)
                if value is not _UNRESOLVED and value is not None:
                    return str(value)
                return match.group(0)  # Return original if unresolved

            return re.sub(pattern, replace_template, obj)

        elif isinstance(obj, dict):
            return {k: self._resolve_templates(v, context) for k, v in obj.items()}

        elif isinstance(obj, list):
            return [self._resolve_templates(item, context) for item in obj]

        return obj

    def _resolve_path(self, path: list[str], context: dict) -> Any:
        """Resolve a dot-separated path in the context.

        Args:
            path: List of keys like ["parameters", "temperature_k"]
            context: Context dict to resolve against

        Returns:
            Resolved value (which may legitimately be None), or _UNRESOLVED
            if the path does not exist in the context
        """
        value = context
        try:
            for key in path:
                value = value[key]
            return value
        except (KeyError, TypeError):
            return _UNRESOLVED

    def _topological_sort(self, steps: list[dict]) -> list[dict]:
        """Sort steps by dependency order.

        Args:
            steps: List of step definitions

        Returns:
            Steps in execution order

        Raises:
            ValueError: If circular dependency detected
        """
        # Build adjacency list
        step_map = {s["id"]: s for s in steps}
        in_degree = {s["id"]: 0 for s in steps}
        graph = {s["id"]: [] for s in steps}

        for step in steps:
            for dep in step.get("depends_on", []):
                if dep not in step_map:
                    raise ValueError(f"Unknown dependency: {dep}")
                graph[dep].append(step["id"])
                in_degree[step["id"]] += 1

        # Kahn's algorithm
        queue = [sid for sid, deg in in_degree.items() if deg == 0]
        result = []

        while queue:
            current = queue.pop(0)
            result.append(step_map[current])

            for neighbor in graph[current]:
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        if len(result) != len(steps):
            raise ValueError("Circular dependency detected in workflow")

        return result

    def _execution_error(self, execution: dict, message: str) -> dict:
        """Record execution error and return failure result."""
        execution["status"] = "failed"
        execution["error"] = message
        execution["completed_at"] = datetime.now(timezone.utc).isoformat()
        print(f"[Orchestrator] ERROR: {message}")
        return execution

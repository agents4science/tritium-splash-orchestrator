"""Distributed workflow runner using Academy RedisExchangeFactory.

This module provides workflow execution with physics agents distributed
across HPC systems via Redis-based message exchange.

The DistributedAgentSystem manages:
- Local agents (Director, Orchestrator, Data) running in-process
- Remote agents (Neutronics, Chemistry, Quantum) running on HPC workers
- Communication between all agents via shared Redis exchange
"""

import asyncio
import json
from typing import Any

import redis
from academy.exchange import RedisExchangeFactory, HttpExchangeFactory
from academy.manager import Manager

from ..agents import (
    DataAgent,
    DirectorAgent,
    OrchestratorAgent,
)
from ..config import get_config, SplashConfig
from ..telemetry import wrap_handle


class DistributedAgentSystem:
    """Manages distributed agent deployment across local and remote sites.

    This system:
    1. Creates a Redis-backed exchange for all agent communication
    2. Launches local agents (Director, Orchestrator, Data)
    3. Waits for remote agents to register from HPC workers
    4. Wires up Handle connections between all agents

    Usage:
        async with DistributedAgentSystem(config) as system:
            result = await system.run_beck_workflow(...)
    """

    def __init__(self, config: SplashConfig | None = None):
        """Initialize distributed agent system.

        Args:
            config: Splash configuration. If None, loads from default location.
        """
        self.config = config or get_config()
        self.manager = None
        self.agents: dict[str, Any] = {}
        self._shutdown_event = asyncio.Event()

    async def __aenter__(self):
        """Set up the distributed agent system."""
        await self._create_manager()
        await self._launch_local_agents()
        await self._discover_remote_agents()
        await self._wire_handles()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Clean shutdown of all agents and manager."""
        if self.manager:
            await self.manager.__aexit__(exc_type, exc_val, exc_tb)

    async def _create_manager(self):
        """Create the exchange-backed manager."""
        exchange_config = self.config.exchange

        if exchange_config.type == "redis":
            print(f"[Distributed] Connecting to Redis at {exchange_config.host}:{exchange_config.port}")
            factory = RedisExchangeFactory(
                hostname=exchange_config.host,
                port=exchange_config.port,
            )
            self.manager = await Manager.from_exchange_factory(factory)
            await self.manager.__aenter__()

        elif exchange_config.type == "http":
            url = f"http://{exchange_config.host}:{exchange_config.port}"
            print(f"[Distributed] Connecting to HTTP exchange at {url}")
            factory = HttpExchangeFactory(
                url=url,
                ssl_verify=False,  # For local/trusted environments
            )
            self.manager = await Manager.from_exchange_factory(factory)
            await self.manager.__aenter__()

        else:
            raise ValueError(f"Unsupported exchange type: {exchange_config.type}")

        print("[Distributed] Connected to exchange")

    async def _launch_local_agents(self):
        """Launch agents configured for local execution."""
        agents_config = self.config.agents

        # Always launch locally: Director, Orchestrator, Data
        local_agents = []
        if agents_config.director == "local":
            local_agents.append(("director", DirectorAgent))
        if agents_config.orchestrator == "local":
            local_agents.append(("orchestrator", OrchestratorAgent))
        if agents_config.data == "local":
            local_agents.append(("data", DataAgent))

        for name, agent_class in local_agents:
            print(f"[Distributed] Launching {name} agent locally...", flush=True)
            handle = await self.manager.launch(agent_class)
            self.agents[name] = wrap_handle(handle, name)
            print(f"[Distributed] {name} agent launched successfully", flush=True)

            # Register orchestrator in Redis so workers can find it
            if name == "orchestrator":
                await self._register_orchestrator(handle)

        print(f"[Distributed] Launched {len(local_agents)} local agents", flush=True)

    async def _register_orchestrator(self, handle):
        """Register orchestrator in Redis so workers can find and connect."""
        print("[Distributed] Registering orchestrator in Redis...", flush=True)
        try:
            exchange_config = self.config.exchange
            r = redis.Redis(
                host=exchange_config.host,
                port=exchange_config.port,
                decode_responses=True,
            )

            agent_id = object.__getattribute__(handle, 'agent_id')
            orchestrator_info = {
                "name": "orchestrator",
                "uid": str(agent_id.uid),
                "status": "ready",
            }
            r.set("splash.orchestrator", json.dumps(orchestrator_info))
            # Verify it was written
            verify = r.get("splash.orchestrator")
            print(f"[Distributed] Registered orchestrator in Redis: {orchestrator_info}", flush=True)
            print(f"[Distributed] Verified Redis key: {verify is not None}", flush=True)
        except Exception as e:
            print(f"[Distributed] ERROR registering orchestrator: {e}", flush=True)
            raise

    async def _discover_remote_agents(self):
        """Discover worker agents from Redis and register them with orchestrator.

        Workers store their agent info in Redis (splash.agents.*).
        We poll for these, create handles using our manager, and register
        them with the orchestrator.
        """
        from uuid import UUID
        from academy.handle import AgentId

        agents_config = self.config.agents
        expected_remote = []

        if agents_config.neutronics != "local":
            expected_remote.append("neutronics")
        if agents_config.chemistry != "local":
            expected_remote.append("chemistry")
        if agents_config.quantum != "local":
            expected_remote.append("quantum")

        if not expected_remote:
            print("[Distributed] No remote agents expected")
            return

        print(f"[Distributed] Waiting for remote agents: {expected_remote}", flush=True)

        orchestrator = self.agents.get("orchestrator")
        if not orchestrator:
            raise RuntimeError("Orchestrator not available for agent discovery")

        # Connect to Redis
        exchange_config = self.config.exchange
        r = redis.Redis(
            host=exchange_config.host,
            port=exchange_config.port,
            decode_responses=True,
        )

        # Wait for worker agents to appear in Redis
        timeout = 120
        start_time = asyncio.get_event_loop().time()
        discovered = {}

        while len(discovered) < len(expected_remote):
            if asyncio.get_event_loop().time() - start_time > timeout:
                missing = [a for a in expected_remote if a not in discovered]
                raise TimeoutError(
                    f"Timeout waiting for remote agents: {missing}. "
                    f"Ensure HPC worker is running with --agents {','.join(missing)}"
                )

            # Check for each expected agent in Redis
            for agent_name in expected_remote:
                if agent_name in discovered:
                    continue

                key = f"splash.agents.{agent_name}"
                agent_info_str = r.get(key)
                if agent_info_str:
                    agent_info = json.loads(agent_info_str)
                    print(f"[Distributed] Found {agent_name} in Redis: {agent_info}", flush=True)

                    # Create handle using our manager
                    uid_str = agent_info.get("uid")
                    agent_class_name = agent_info.get("agent_name", f"{agent_name.title()}Agent")

                    if uid_str:
                        try:
                            agent_id = AgentId(uid=UUID(uid_str), name=agent_class_name)
                            handle = self.manager.get_handle(agent_id)
                            print(f"[Distributed] Created handle for {agent_name}: {handle}", flush=True)

                            # Register with orchestrator
                            result = await orchestrator.register_service(agent_name, handle)
                            print(f"[Distributed] Registered {agent_name} with orchestrator: {result}", flush=True)
                            discovered[agent_name] = handle
                        except Exception as e:
                            print(f"[Distributed] Failed to create handle for {agent_name}: {e}", flush=True)
                            import traceback
                            traceback.print_exc()

            if len(discovered) < len(expected_remote):
                missing = [a for a in expected_remote if a not in discovered]
                print(f"[Distributed] Still waiting for: {missing}", flush=True)
                await asyncio.sleep(3)

        print(f"[Distributed] All {len(expected_remote)} remote agents discovered and registered", flush=True)

    async def _wire_handles(self):
        """Connect local agents via Handles for inter-agent communication.

        Note: Remote physics agents register themselves with the orchestrator
        via handle passing in worker._register_agents(). Here we only wire
        up the local agents (data, director).
        """
        orchestrator = self.agents.get("orchestrator")
        director = self.agents.get("director")

        if not orchestrator:
            raise RuntimeError("Orchestrator agent not available")

        # Register local data agent with orchestrator
        if "data" in self.agents:
            print("[Distributed] Registering data service with orchestrator")
            await orchestrator.register_service("data", self.agents["data"])

        # Configure director if available
        if director:
            print("[Distributed] Configuring director with orchestrator")
            await director.set_orchestrator(orchestrator)
            if "data" in self.agents:
                await director.set_data_service(self.agents["data"])

        print("[Distributed] Agent wiring complete")

    async def health_check(self) -> dict:
        """Check health of all agents."""
        results = {}
        for name, agent in self.agents.items():
            try:
                health = await asyncio.wait_for(agent.health(), timeout=10)
                results[name] = health
            except Exception as e:
                results[name] = {"status": "error", "error": str(e)}
        return results

    async def run_beck_workflow(
        self,
        multi_objective: dict | None = None,
        constraints: dict | None = None,
        campaign_dir: str = "campaigns",
        verbose: bool = True,
        log_llm: bool = True,
    ) -> dict:
        """Run Beck workflow using distributed agents.

        Args:
            multi_objective: Multi-objective specification
            constraints: Campaign constraints
            campaign_dir: Directory for state persistence
            verbose: Enable verbose output
            log_llm: Log LLM prompts and responses

        Returns:
            Campaign result dict
        """
        director = self.agents.get("director")
        if not director:
            raise RuntimeError("Director agent not available")

        # Configure director
        await director.configure(verbose=verbose, log_llm=log_llm)

        # Default multi-objective if not specified
        if multi_objective is None:
            multi_objective = {
                "objectives": [
                    {
                        "name": "tbr",
                        "metric": "outputs.tbr",
                        "direction": "maximize",
                        "weight": 0.4,
                        "threshold": 1.0,
                        "constraint_type": "hard",
                    },
                    {
                        "name": "tritium_release_rate",
                        "metric": "outputs.tritium_release_rate",
                        "direction": "maximize",
                        "weight": 0.3,
                    },
                    {
                        "name": "energy_efficiency",
                        "metric": "outputs.energy_efficiency",
                        "direction": "maximize",
                        "weight": 0.3,
                    },
                ],
                "aggregation": "weighted_sum",
            }

        # Run the campaign
        result = await director.run_beck_campaign(
            multi_objective=multi_objective,
            constraints=constraints or {},
            campaign_dir=campaign_dir,
        )

        return result


async def run_distributed_beck_workflow(
    config: SplashConfig | None = None,
    multi_objective: dict | None = None,
    constraints: dict | None = None,
    campaign_dir: str = "campaigns",
    verbose: bool = True,
    log_llm: bool = True,
) -> dict:
    """Run Beck workflow with distributed agents.

    Convenience function that creates and manages DistributedAgentSystem.

    Args:
        config: Splash configuration (loads default if None)
        multi_objective: Multi-objective specification
        constraints: Campaign constraints
        campaign_dir: Directory for state persistence
        verbose: Enable verbose output
        log_llm: Log LLM prompts and responses

    Returns:
        Campaign result dict
    """
    async with DistributedAgentSystem(config) as system:
        # Health check before running
        print("\n[Distributed] Running health check...")
        health = await system.health_check()
        for name, status in health.items():
            status_str = status.get("status", "unknown")
            print(f"  {name}: {status_str}")

        # Run workflow
        print("\n[Distributed] Starting Beck workflow...\n")
        result = await system.run_beck_workflow(
            multi_objective=multi_objective,
            constraints=constraints,
            campaign_dir=campaign_dir,
            verbose=verbose,
            log_llm=log_llm,
        )

        return result

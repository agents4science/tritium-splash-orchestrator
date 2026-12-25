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

import redis as redis_client
from academy.exchange import RedisExchangeFactory, HttpExchangeFactory
from academy.manager import Manager

from ..agents import (
    DataAgent,
    DirectorAgent,
    OrchestratorAgent,
)
from ..config import DEFAULT_EXCHANGE_URL, SplashConfig, get_config
from ..telemetry import wrap_handle


class DistributedAgentSystem:
    """Manages distributed agent deployment across local and remote sites.

    This system:
    1. Creates a Redis-backed exchange for all agent communication
    2. Launches local agents (Director, Orchestrator, Data)
    3. Optionally waits for remote agents to be discoverable
    4. Wires up Handle connections between all agents

    Usage:
        async with DistributedAgentSystem(config) as system:
            result = await system.run_beck_workflow(...)
    """

    def __init__(self, config: SplashConfig | None = None, wait_for_agents: bool = True):
        """Initialize distributed agent system.

        Args:
            config: Splash configuration. If None, loads from default location.
            wait_for_agents: If True, wait for remote agents before proceeding.
                           If False, agents will be discovered on-demand.
        """
        self.config = config or get_config()
        self.wait_for_agents = wait_for_agents
        self.manager = None
        self.agents: dict[str, Any] = {}
        self._shutdown_event = asyncio.Event()
        self._redis = None  # Redis client for agent discovery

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

            # Create Redis client for agent discovery registration
            self._redis = redis_client.Redis(
                host=exchange_config.host,
                port=exchange_config.port,
                decode_responses=True,
            )

        elif exchange_config.type == "http":
            url = f"http://{exchange_config.host}:{exchange_config.port}"
            print(f"[Distributed] Connecting to HTTP exchange at {url}")
            factory = HttpExchangeFactory(
                url=url,
                ssl_verify=False,  # For local/trusted environments
            )
            self.manager = await Manager.from_exchange_factory(factory)
            await self.manager.__aenter__()

        elif exchange_config.type == "cloud":
            # Academy's hosted cloud exchange with Globus auth
            url = getattr(exchange_config, 'url', DEFAULT_EXCHANGE_URL)
            auth = getattr(exchange_config, 'auth', 'globus')
            print(f"[Distributed] Connecting to cloud exchange at {url} (auth: {auth})")
            factory = HttpExchangeFactory(
                url,
                auth_method=auth,
            )
            self.manager = await Manager.from_exchange_factory(factory)
            await self.manager.__aenter__()

        else:
            raise ValueError(f"Unsupported exchange type: {exchange_config.type}")

        print("[Distributed] Connected to exchange")

    def _register_agent_for_discovery(self, name: str, handle) -> None:
        """Register an agent in Redis so workers can discover it by name.

        Academy's name= parameter doesn't create a Redis discovery entry,
        so we manually store the agent_id under splash.{name}.
        """
        if not self._redis:
            return

        try:
            # Get the agent_id from the handle
            agent_id = object.__getattribute__(handle, 'agent_id')
            agent_info = {
                "name": name,
                "uid": str(agent_id.uid),
                "agent_name": agent_id.name,
                "status": "ready",
            }
            key = f"splash.{name}"
            self._redis.set(key, json.dumps(agent_info))
            self._redis.expire(key, 3600)  # 1 hour TTL
            print(f"[Distributed] Registered {name} in Redis: {key}", flush=True)
        except Exception as e:
            print(f"[Distributed] Warning: Failed to register {name} in Redis: {e}")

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
            # Use name= parameter for identification
            handle = await self.manager.launch(agent_class, name=name)
            self.agents[name] = wrap_handle(handle, name)
            # Register in Redis for worker discovery (not needed for cloud exchange)
            if self._redis:
                self._register_agent_for_discovery(name, handle)
            print(f"[Distributed] {name} agent launched with name='{name}'", flush=True)

        print(f"[Distributed] Launched {len(local_agents)} local agents", flush=True)

    async def _discover_remote_agents(self):
        """Wait for remote agents to be discoverable, or note they'll be discovered on-demand.

        If wait_for_agents is True, polls the exchange until all expected
        remote agents are discoverable. Otherwise, just logs that agents
        will be discovered on-demand during workflow execution.
        """
        from ..agents import NeutronicsAgent, ChemistryAgent, QuantumAgent

        # Agent classes for discovery
        AGENT_CLASSES = {
            "neutronics": NeutronicsAgent,
            "chemistry": ChemistryAgent,
            "quantum": QuantumAgent,
        }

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

        if not self.wait_for_agents:
            print(f"[Distributed] Remote agents will be discovered on-demand: {expected_remote}", flush=True)
            print("[Distributed] Ensure workers are running before starting workflows")
            return

        print(f"[Distributed] Waiting for remote agents: {expected_remote}", flush=True)

        # Wait for agents to be discoverable via the exchange
        timeout = 120
        start_time = asyncio.get_event_loop().time()
        discovered = set()

        while True:
            elapsed = asyncio.get_event_loop().time() - start_time
            if elapsed > timeout:
                missing = [a for a in expected_remote if a not in discovered]
                raise TimeoutError(
                    f"Timeout waiting for remote agents: {missing}. "
                    f"Ensure HPC worker is running with --agents {','.join(missing)}"
                )

            # Try to discover each expected agent
            for agent_name in expected_remote:
                if agent_name in discovered:
                    continue

                agent_class = AGENT_CLASSES.get(agent_name)
                if not agent_class:
                    continue

                try:
                    agent_ids = await self.manager.exchange_client.discover(agent_class)
                    if agent_ids:
                        discovered.add(agent_name)
                        print(f"[Distributed] Discovered {agent_name} agent", flush=True)
                except Exception as e:
                    pass  # Agent not yet available

            # Check if all expected agents are discovered
            if discovered >= set(expected_remote):
                print(f"[Distributed] All {len(expected_remote)} remote agents discovered", flush=True)
                return

            missing = [a for a in expected_remote if a not in discovered]
            print(f"[Distributed] Waiting for: {missing} (discovered: {list(discovered)})", flush=True)
            await asyncio.sleep(3)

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

        # Enable on-demand discovery for orchestrator (allows restart resilience)
        print("[Distributed] Configuring orchestrator for on-demand discovery")
        exchange_config = self.config.exchange
        await orchestrator.set_discovery_config(
            exchange_type=exchange_config.type,
            host=getattr(exchange_config, 'host', None),
            port=getattr(exchange_config, 'port', None),
            url=getattr(exchange_config, 'url', None),
            auth=getattr(exchange_config, 'auth', None),
        )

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
    wait_for_agents: bool = True,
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
        wait_for_agents: If True, wait for remote agents before starting.
                        If False, agents will be discovered on-demand.

    Returns:
        Campaign result dict
    """
    async with DistributedAgentSystem(config, wait_for_agents=wait_for_agents) as system:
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

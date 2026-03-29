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
from pathlib import Path
from typing import Any

import redis
from academy.exchange import RedisExchangeFactory, HttpExchangeFactory
from academy.exchange.cloud import spawn_http_exchange
from academy.handle import AgentId
from academy.manager import Manager

from ..agents import (
    ChemistryAgent,
    DataAgent,
    DirectorAgent,
    NeutronicsAgent,
    OrchestratorAgent,
    QuantumAgent,
)
from ..config import get_config, SplashConfig
from ..telemetry import wrap_handle


# Agent class registry
AGENT_CLASSES = {
    "director": DirectorAgent,
    "orchestrator": OrchestratorAgent,
    "data": DataAgent,
    "neutronics": NeutronicsAgent,
    "chemistry": ChemistryAgent,
    "quantum": QuantumAgent,
}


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
            print(f"[Distributed] Launching {name} agent locally...")
            handle = await self.manager.launch(agent_class)
            self.agents[name] = wrap_handle(handle, name)

        print(f"[Distributed] Launched {len(local_agents)} local agents")

    async def _discover_remote_agents(self):
        """Wait for HPC workers to register their agents.

        Remote agents register themselves with the exchange when they start.
        We wait for all expected remote agents to become available.
        """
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

        print(f"[Distributed] Waiting for remote agents: {expected_remote}")

        # Wait for each remote agent with timeout
        timeout = 60  # seconds
        start_time = asyncio.get_event_loop().time()

        for agent_name in expected_remote:
            while agent_name not in self.agents:
                if asyncio.get_event_loop().time() - start_time > timeout:
                    raise TimeoutError(
                        f"Timeout waiting for remote agent '{agent_name}'. "
                        f"Ensure HPC worker is running with --agents {agent_name}"
                    )

                # Try to get handle from registry
                handle = await self._get_registered_agent(agent_name)
                if handle:
                    self.agents[agent_name] = wrap_handle(handle, agent_name)
                    print(f"[Distributed] Discovered remote agent: {agent_name}")
                else:
                    await asyncio.sleep(1)

        print(f"[Distributed] All {len(expected_remote)} remote agents discovered")

    async def _get_registered_agent(self, agent_name: str) -> Any:
        """Get a registered agent handle from Redis registry.

        The worker process registers agents in Redis.
        This method queries Redis and then gets a handle via Academy.
        """
        registry_key = f"splash.agents.{agent_name}"
        exchange_config = self.config.exchange

        try:
            # Check Redis for agent registration
            r = redis.Redis(
                host=exchange_config.host,
                port=exchange_config.port,
                decode_responses=True,
            )

            print(f"[Distributed] Checking Redis for {registry_key}...")
            agent_info_str = r.get(registry_key)
            print(f"[Distributed] Redis returned: {agent_info_str}")
            if not agent_info_str:
                return None

            agent_info = json.loads(agent_info_str)
            print(f"[Distributed] Parsed agent_info: {agent_info}")

            # Reconstruct AgentId from stored uid
            from uuid import UUID
            uid_str = agent_info.get("uid")
            print(f"[Distributed] uid_str: {uid_str}")
            if not uid_str:
                print(f"[Distributed] No uid in agent_info")
                return None

            agent_id = AgentId(uid=UUID(uid_str), name=agent_info.get("agent_name"))
            print(f"[Distributed] Created AgentId: {agent_id}")

            # Get handle using Academy's get_handle
            print(f"[Distributed] Calling manager.get_handle...")
            handle = await self.manager.get_handle(agent_id)
            print(f"[Distributed] Got handle: {handle}")
            return handle

        except Exception as e:
            import traceback
            print(f"[Distributed] Error getting agent {agent_name}: {e}")
            traceback.print_exc()
            return None

    async def _wire_handles(self):
        """Connect agents via Handles for inter-agent communication."""
        orchestrator = self.agents.get("orchestrator")
        director = self.agents.get("director")

        if not orchestrator:
            raise RuntimeError("Orchestrator agent not available")

        # Register all physics agents with orchestrator
        for service_name in ["neutronics", "chemistry", "quantum", "data"]:
            if service_name in self.agents:
                print(f"[Distributed] Registering {service_name} with orchestrator")
                await orchestrator.register_service(service_name, self.agents[service_name])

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
                    {"name": "tbr", "target": "maximize", "weight": 0.4},
                    {"name": "tritium_release_rate", "target": "maximize", "weight": 0.3},
                    {"name": "energy_efficiency", "target": "maximize", "weight": 0.3},
                ],
                "constraints": constraints or {},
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

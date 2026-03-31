"""HPC worker process that hosts physics agents.

This module runs on HPC systems (Sophia/Polaris) and hosts physics agents
that make autonomous decisions about computations.

Usage on HPC:
    # Start all physics agents
    python -m src.distributed.worker --agents neutronics,chemistry,quantum

    # Start specific agents
    python -m src.distributed.worker --agents chemistry,quantum

    # With custom config
    python -m src.distributed.worker --config configs/distributed.yaml --agents neutronics

The worker:
1. Connects to the exchange (Redis or HTTP)
2. Launches the specified agents
3. Registers agents so the orchestrator can discover them
4. Runs until shutdown signal (Ctrl+C)
"""

import argparse
import asyncio
import json
import signal
import sys
from typing import Any

print("[Worker] Importing redis...", flush=True)
import redis

print("[Worker] Importing academy.exchange...", flush=True)
from academy.exchange import RedisExchangeFactory, HttpExchangeFactory

print("[Worker] Importing academy.manager...", flush=True)
from academy.manager import Manager

print("[Worker] Importing physics agents...", flush=True)
# Import physics agents directly to avoid loading DirectorAgent
# (DirectorAgent pulls in LLM dependencies that can hang on HPC)
from ..agents.neutronics import NeutronicsAgent
from ..agents.chemistry import ChemistryAgent
from ..agents.quantum import QuantumAgent

print("[Worker] Importing config...", flush=True)
from ..config import get_config, SplashConfig

print("[Worker] Imports complete", flush=True)


# Agent classes available on HPC workers
WORKER_AGENT_CLASSES = {
    "neutronics": NeutronicsAgent,
    "chemistry": ChemistryAgent,
    "quantum": QuantumAgent,
}


class AgentWorker:
    """Runs physics agents on HPC.

    The worker process:
    1. Connects to the shared exchange (Redis or HTTP)
    2. Launches specified agents
    3. Registers agents with discovery service
    4. Processes requests until shutdown

    Agents run with full autonomy - they can make internal decisions
    about computation strategies, accuracy levels, and when to
    trigger related computations.
    """

    def __init__(
        self,
        agents: list[str],
        config: SplashConfig | None = None,
    ):
        """Initialize the agent worker.

        Args:
            agents: List of agent names to launch (e.g., ["neutronics", "chemistry"])
            config: Configuration. If None, loads from default location.
        """
        self.agent_names = agents
        self.config = config or get_config()
        self.manager = None
        self.agents: dict[str, Any] = {}
        self._shutdown_event = asyncio.Event()

    async def run(self):
        """Run the worker process.

        Connects to exchange, launches agents, and runs until shutdown.
        """
        # Set up signal handlers for graceful shutdown
        loop = asyncio.get_event_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, self._handle_shutdown)

        try:
            await self._connect_to_exchange()
            await self._launch_agents()
            await self._register_agents()

            print(f"\n[Worker] Running {len(self.agents)} agents. Press Ctrl+C to stop.\n")

            # Run until shutdown signal
            await self._shutdown_event.wait()

        finally:
            await self._shutdown()

    def _handle_shutdown(self):
        """Handle shutdown signal."""
        print("\n[Worker] Shutdown signal received...")
        self._shutdown_event.set()

    async def _connect_to_exchange(self):
        """Connect to the exchange (Redis or HTTP)."""
        exchange_config = self.config.exchange

        if exchange_config.type == "redis":
            print(f"[Worker] Connecting to Redis at {exchange_config.host}:{exchange_config.port}")
            factory = RedisExchangeFactory(
                hostname=exchange_config.host,
                port=exchange_config.port,
            )

        elif exchange_config.type == "http":
            url = f"http://{exchange_config.host}:{exchange_config.port}"
            print(f"[Worker] Connecting to HTTP exchange at {url}")
            factory = HttpExchangeFactory(
                url=url,
                ssl_verify=False,  # For local/trusted environments
            )

        else:
            raise ValueError(
                f"Worker requires 'redis' or 'http' exchange, got: {exchange_config.type}"
            )

        self.manager = await Manager.from_exchange_factory(factory)
        await self.manager.__aenter__()
        print("[Worker] Connected to exchange")

    async def _launch_agents(self):
        """Launch the requested agents."""
        for name in self.agent_names:
            if name not in WORKER_AGENT_CLASSES:
                print(f"[Worker] Warning: Unknown agent '{name}', skipping")
                continue

            agent_class = WORKER_AGENT_CLASSES[name]
            print(f"[Worker] Launching {name} agent...")

            handle = await self.manager.launch(agent_class)
            self.agents[name] = handle

            # Health check
            health = await handle.health()
            backend = health.get("backend", "unknown")
            print(f"[Worker] {name} agent ready (backend: {backend})")

        print(f"[Worker] Launched {len(self.agents)} agents")

    async def _register_agents(self):
        """Register agents with the orchestrator via handle passing.

        The orchestrator registers itself in Redis. We look it up,
        get a handle to it, and call register_service() to pass our handles.
        This is the correct Academy pattern for cross-process agent discovery.
        """
        exchange_config = self.config.exchange

        # Connect to Redis to find the orchestrator
        r = redis.Redis(
            host=exchange_config.host,
            port=exchange_config.port,
            decode_responses=True,
        )

        # Wait for orchestrator to be available
        print("[Worker] Looking for orchestrator in Redis...")
        max_attempts = 30
        orchestrator_handle = None

        for attempt in range(max_attempts):
            orchestrator_info_str = r.get("splash.orchestrator")
            if orchestrator_info_str:
                orchestrator_info = json.loads(orchestrator_info_str)
                print(f"[Worker] Found orchestrator: {orchestrator_info}")

                # Reconstruct AgentId and get handle
                from uuid import UUID
                from academy.handle import AgentId

                uid_str = orchestrator_info.get("uid")
                if uid_str:
                    orchestrator_id = AgentId(uid=UUID(uid_str), name="OrchestratorAgent")
                    try:
                        # manager.get_handle() is sync, not a coroutine
                        orchestrator_handle = self.manager.get_handle(orchestrator_id)
                        print(f"[Worker] Got orchestrator handle: {orchestrator_handle}")
                        break
                    except Exception as e:
                        print(f"[Worker] Failed to get orchestrator handle: {e}")

            print(f"[Worker] Waiting for orchestrator... (attempt {attempt + 1}/{max_attempts})")
            await asyncio.sleep(2)

        if not orchestrator_handle:
            print("[Worker] WARNING: Could not connect to orchestrator. Agents will run standalone.")
            # Still store in Redis as fallback
            await self._register_agents_in_redis(r)
            return

        # Register each physics agent with the orchestrator
        for name, handle in self.agents.items():
            print(f"[Worker] Registering {name} with orchestrator...")
            try:
                result = await orchestrator_handle.register_service(name, handle)
                print(f"[Worker] Registered {name}: {result}")
            except Exception as e:
                print(f"[Worker] Failed to register {name} with orchestrator: {e}")
                import traceback
                traceback.print_exc()

        print(f"[Worker] Registered {len(self.agents)} agents with orchestrator")

    async def _register_agents_in_redis(self, r):
        """Fallback: store agent info in Redis for discovery."""
        for name, handle in self.agents.items():
            registry_key = f"splash.agents.{name}"
            print(f"[Worker] Storing {name} in Redis as '{registry_key}'")

            try:
                agent_id = object.__getattribute__(handle, 'agent_id')
                agent_info = {
                    "name": name,
                    "uid": str(agent_id.uid),
                    "agent_name": agent_id.name,
                    "status": "ready",
                }
                r.set(registry_key, json.dumps(agent_info))
                r.expire(registry_key, 300)
                print(f"[Worker] Stored {name}: {agent_info}")
            except Exception as e:
                print(f"[Worker] Failed to store {name}: {e}")

    async def _shutdown(self):
        """Clean shutdown of agents and manager."""
        print("[Worker] Shutting down...")

        # Unregister agents
        for name in self.agents:
            registry_key = f"splash.agents.{name}"
            if hasattr(self.manager, 'unregister'):
                try:
                    await self.manager.unregister(registry_key)
                except Exception:
                    pass

        # Close manager
        if self.manager:
            await self.manager.__aexit__(None, None, None)

        print("[Worker] Shutdown complete")


def parse_args() -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="Run physics agents on HPC",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Start all physics agents
  python -m src.distributed.worker --agents neutronics,chemistry,quantum

  # Start specific agents
  python -m src.distributed.worker --agents chemistry

  # With custom config
  python -m src.distributed.worker --config configs/distributed.yaml --agents neutronics
""",
    )

    parser.add_argument(
        "--agents",
        required=True,
        help="Comma-separated list of agents to launch (neutronics,chemistry,quantum)",
    )

    parser.add_argument(
        "--config", "-c",
        metavar="FILE",
        help="Path to config file (default: distributed.yaml)",
    )

    return parser.parse_args()


async def start_agent_worker(
    agents: list[str],
    config: SplashConfig | None = None,
):
    """Start the agent worker process.

    Args:
        agents: List of agent names to launch
        config: Configuration (loads default if None)
    """
    worker = AgentWorker(agents, config)
    await worker.run()


def main():
    """CLI entry point for the worker."""
    args = parse_args()

    # Set config if specified
    if args.config:
        import os
        os.environ["SPLASH_CONFIG"] = args.config

    # Parse agent list
    agents = [a.strip() for a in args.agents.split(",")]
    agents = [a for a in agents if a]  # Remove empty strings

    if not agents:
        print("Error: No agents specified")
        sys.exit(1)

    print(f"[Worker] Starting with agents: {agents}")

    # Run the worker
    asyncio.run(start_agent_worker(agents))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Monitor running SPLASH agents.

Connects to the exchange and polls agent health status.

Usage:
    # Monitor agents using cloud exchange
    python -m src.monitor -c configs/cloud.yaml

    # Monitor with Redis exchange
    python -m src.monitor -c configs/local-distributed.yaml

    # Continuous monitoring (refresh every 2 seconds)
    python -m src.monitor -c configs/cloud.yaml --watch

    # One-shot status check
    python -m src.monitor -c configs/cloud.yaml --once
"""

import argparse
import asyncio
import os
import sys
from datetime import datetime

from academy.exchange import RedisExchangeFactory
from academy.exchange.cloud.client import HttpExchangeFactory
from academy.manager import Manager

from .config import DEFAULT_EXCHANGE_URL, get_config
from .agents import (
    DirectorAgent,
    OrchestratorAgent,
    DataAgent,
    NeutronicsAgent,
    ChemistryAgent,
    QuantumAgent,
)


# All agent classes we might want to monitor
AGENT_CLASSES = {
    "director": DirectorAgent,
    "orchestrator": OrchestratorAgent,
    "data": DataAgent,
    "neutronics": NeutronicsAgent,
    "chemistry": ChemistryAgent,
    "quantum": QuantumAgent,
}


class AgentMonitor:
    """Monitor for SPLASH agents."""

    def __init__(self, config=None):
        self.config = config or get_config()
        self.manager = None
        self.discovered_agents = {}  # name -> (agent_id, handle)

    async def connect(self):
        """Connect to the exchange."""
        exchange_config = self.config.exchange

        if exchange_config.type == "redis":
            print(f"[Monitor] Connecting to Redis at {exchange_config.host}:{exchange_config.port}")
            factory = RedisExchangeFactory(
                hostname=exchange_config.host,
                port=exchange_config.port,
            )
        elif exchange_config.type == "cloud":
            url = getattr(exchange_config, 'url', DEFAULT_EXCHANGE_URL)
            auth = getattr(exchange_config, 'auth', 'globus')
            print(f"[Monitor] Connecting to cloud exchange at {url}")
            factory = HttpExchangeFactory(url, auth_method=auth)
        elif exchange_config.type == "http":
            url = f"http://{exchange_config.host}:{exchange_config.port}"
            print(f"[Monitor] Connecting to HTTP exchange at {url}")
            factory = HttpExchangeFactory(url, ssl_verify=False)
        else:
            raise ValueError(f"Unsupported exchange type: {exchange_config.type}")

        self.manager = await Manager.from_exchange_factory(factory)
        await self.manager.__aenter__()
        print("[Monitor] Connected to exchange")

    async def disconnect(self):
        """Disconnect from the exchange."""
        if self.manager:
            await self.manager.__aexit__(None, None, None)

    async def discover_agents(self):
        """Discover all running agents."""
        exchange = self.manager.exchange_client
        self.discovered_agents = {}

        for name, agent_class in AGENT_CLASSES.items():
            try:
                agent_ids = await exchange.discover(agent_class)
                if agent_ids:
                    agent_id = agent_ids[0]
                    handle = self.manager.get_handle(agent_id)
                    self.discovered_agents[name] = (agent_id, handle)
            except Exception as e:
                pass  # Agent not running

        return self.discovered_agents

    async def get_agent_status(self, name: str, handle) -> dict:
        """Get status from a single agent."""
        try:
            health = await asyncio.wait_for(handle.health(), timeout=5.0)
            return {"status": "ok", "health": health}
        except asyncio.TimeoutError:
            return {"status": "timeout"}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    async def get_all_status(self) -> dict:
        """Get status from all discovered agents."""
        results = {}
        for name, (agent_id, handle) in self.discovered_agents.items():
            results[name] = await self.get_agent_status(name, handle)
            results[name]["agent_id"] = str(agent_id.uid)[:8]
        return results

    def print_status(self, status: dict, clear: bool = False):
        """Print status in a nice format."""
        if clear:
            # Clear screen
            print("\033[2J\033[H", end="")

        timestamp = datetime.now().strftime("%H:%M:%S")
        print(f"\n{'='*60}")
        print(f"  SPLASH Agent Monitor  [{timestamp}]")
        print(f"{'='*60}\n")

        if not status:
            print("  No agents discovered.\n")
            print("  Make sure the runner and worker are running.")
            return

        # Group by type
        local_agents = ["director", "orchestrator", "data"]
        physics_agents = ["neutronics", "chemistry", "quantum"]

        print("  Local Agents:")
        for name in local_agents:
            self._print_agent_line(name, status.get(name))

        print("\n  Physics Agents:")
        for name in physics_agents:
            self._print_agent_line(name, status.get(name))

        print()

    def _print_agent_line(self, name: str, info: dict | None):
        """Print a single agent status line."""
        if info is None:
            print(f"    {name:15} [ -- ] not running")
            return

        status = info.get("status", "unknown")
        agent_id = info.get("agent_id", "????????")

        if status == "ok":
            health = info.get("health", {})
            # Extract interesting fields from health
            details = []
            if "llm_calls" in health:
                details.append(f"llm_calls={health['llm_calls']}")
            if "backend" in health:
                details.append(f"backend={health['backend']}")
            if "registered_services" in health:
                services = health["registered_services"]
                details.append(f"services={len(services)}")
            if "has_orchestrator" in health:
                details.append(f"has_orch={health['has_orchestrator']}")

            detail_str = ", ".join(details) if details else "healthy"
            print(f"    {name:15} [ OK ] {agent_id}  {detail_str}")
        elif status == "timeout":
            print(f"    {name:15} [SLOW] {agent_id}  (timeout)")
        else:
            error = info.get("error", "unknown error")[:30]
            print(f"    {name:15} [FAIL] {agent_id}  {error}")


async def run_monitor(config, watch: bool = False, interval: float = 2.0):
    """Run the monitor."""
    monitor = AgentMonitor(config)

    try:
        await monitor.connect()

        while True:
            await monitor.discover_agents()
            status = await monitor.get_all_status()
            monitor.print_status(status, clear=watch)

            if not watch:
                break

            await asyncio.sleep(interval)

    except KeyboardInterrupt:
        print("\n[Monitor] Interrupted")
    finally:
        await monitor.disconnect()


def parse_args():
    parser = argparse.ArgumentParser(
        description="Monitor SPLASH agents",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--config", "-c",
        help="Path to config file",
    )
    parser.add_argument(
        "--local", "-l",
        action="store_true",
        help="Use local Redis (localhost:6379)",
    )
    parser.add_argument(
        "--cloud",
        action="store_true",
        help="Use Academy cloud exchange (default)",
    )
    parser.add_argument(
        "--watch", "-w",
        action="store_true",
        help="Continuous monitoring mode",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="One-shot status check (default)",
    )
    parser.add_argument(
        "--interval", "-i",
        type=float,
        default=2.0,
        help="Refresh interval in seconds (default: 2.0)",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    # Determine exchange configuration
    if args.config:
        os.environ["SPLASH_CONFIG"] = args.config
        config = get_config()
        config.monitoring.validate()
        config.exchange.validate_auth()
    elif args.local:
        # Use local Redis
        from dataclasses import dataclass

        @dataclass
        class LocalExchange:
            type: str = "redis"
            host: str = "localhost"
            port: int = 6379

        @dataclass
        class LocalConfig:
            exchange: LocalExchange = None

            def __post_init__(self):
                self.exchange = LocalExchange()

        config = LocalConfig()
    else:
        # Default to cloud exchange
        from dataclasses import dataclass

        @dataclass
        class CloudExchange:
            type: str = "cloud"
            url: str = DEFAULT_EXCHANGE_URL
            auth: str = "globus"

        @dataclass
        class CloudConfig:
            exchange: CloudExchange = None

            def __post_init__(self):
                self.exchange = CloudExchange()

        config = CloudConfig()

    asyncio.run(run_monitor(config, watch=args.watch, interval=args.interval))


if __name__ == "__main__":
    main()

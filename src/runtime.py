"""Academy runtime construction for local and remote agent execution."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from academy.manager import Manager

from .config import DEFAULT_EXCHANGE_URL, ExchangeConfig, SiteConfig, SplashConfig


def create_exchange_factory(exchange: ExchangeConfig, *, force_cloud: bool = False):
    """Create an Academy exchange factory from SPLASH config."""

    exchange.validate_auth()
    exchange_type = "cloud" if force_cloud and exchange.type == "local" else exchange.type

    if exchange_type == "local":
        from academy.exchange import LocalExchangeFactory

        return LocalExchangeFactory()

    if exchange_type == "redis":
        from academy.exchange import RedisExchangeFactory

        return RedisExchangeFactory(hostname=exchange.host, port=exchange.port)

    if exchange_type == "http":
        from academy.exchange.cloud.client import HttpExchangeFactory

        url = exchange.url or f"http://{exchange.host}:{exchange.port}"
        return HttpExchangeFactory(url, ssl_verify=False)

    if exchange_type == "cloud":
        from academy.exchange.cloud.client import HttpExchangeFactory

        return HttpExchangeFactory(
            exchange.url or DEFAULT_EXCHANGE_URL,
            auth_method=exchange.auth or "globus",
        )

    raise ValueError(f"Unknown exchange type: {exchange.type!r}")


def create_globus_executor(site: SiteConfig):
    """Create a Globus Compute executor for an execution site."""

    if not site.endpoint:
        raise ValueError(f"Site {site.name!r} has no Globus Compute endpoint")

    try:
        from globus_compute_sdk import Executor
        from globus_compute_sdk.serialize import ComputeSerializer, DillCode
    except ImportError as exc:
        raise ImportError(
            "globus-compute-sdk is required for Globus Compute execution. "
            "Install with: pip install 'splash-orchestrator[hpc]'"
        ) from exc

    # By-reference pickling: Academy submits academy.manager._run_agent_on_worker,
    # which needs its module globals. CombinedCode deserializes the source-text
    # variant first and fails with NameError (log_context) on the worker.
    serializer = ComputeSerializer(strategy_code=DillCode())
    return Executor(
        endpoint_id=site.endpoint,
        user_endpoint_config=site.user_endpoint_config or None,
        serializer=serializer,
    )


@dataclass
class LaunchRecord:
    agent: str
    site: str
    endpoint: str | None
    exchange_type: str
    executor: str


@dataclass
class AcademyRuntimeFactory:
    """Creates Academy managers and launches agents using placement config."""

    config: SplashConfig
    force_cloud_exchange: bool = False
    launch_records: list[LaunchRecord] = field(default_factory=list)

    def placement_dict(self) -> dict[str, str]:
        placement = self.config.agents
        return {
            "coordinator": placement.coordinator,
            "exp_generation": placement.exp_generation,
            "evaluator": placement.evaluator,
            "director": placement.director,
            "orchestrator": placement.orchestrator,
            "data": placement.data,
            "neutronics": placement.neutronics,
            "chemistry": placement.chemistry,
            "quantum": placement.quantum,
        }

    def remote_globus_agents(self) -> list[str]:
        placements = self.placement_dict()
        result = []
        for agent, site_name in placements.items():
            site = self.config.sites.get(site_name)
            if site and site.kind == "globus_compute":
                result.append(agent)
        return result

    def exchange_factory(self):
        force_cloud = self.force_cloud_exchange or bool(self.remote_globus_agents())
        return create_exchange_factory(self.config.exchange, force_cloud=force_cloud)

    def executor_map(self) -> dict[str, Any]:
        executors: dict[str, Any] = {}
        placed_sites = set(self.placement_dict().values())
        if self.config.execution.backend == "globus_compute":
            placed_sites.add(self.config.execution.default_site)
        for site_name, site in self.config.sites.items():
            if site_name in placed_sites and site.kind == "globus_compute":
                executors[site_name] = create_globus_executor(site)
        return executors

    async def create_manager(self) -> Manager:
        return await Manager.from_exchange_factory(
            self.exchange_factory(),
            executors=self.executor_map() or None,
        )

    async def launch_agent(self, manager: Manager, agent_name: str, agent: Any):
        site_name = self.placement_dict().get(agent_name, "local")
        site = self.config.sites.get(site_name)
        if site is None:
            raise ValueError(f"Agent {agent_name!r} is placed on undefined site {site_name!r}")

        kwargs: dict[str, Any] = {"name": agent_name}
        executor_label = "event_loop"
        if site.kind == "globus_compute":
            kwargs["executor"] = site_name
            if site.submit_kwargs:
                kwargs["submit_kwargs"] = site.submit_kwargs
            executor_label = site_name
        elif site.kind == "mcp_genesis":
            raise ValueError(
                f"Agent-level placement on MCP site {site_name!r} is not supported; "
                "select execution.backend=mcp_genesis for whole-flow jobs"
            )

        handle = await manager.launch(agent, **kwargs)
        self.launch_records.append(
            LaunchRecord(
                agent=agent_name,
                site=site_name,
                endpoint=site.endpoint[:8] if site.endpoint else None,
                exchange_type=self.config.exchange.type,
                executor=executor_label,
            )
        )
        return handle

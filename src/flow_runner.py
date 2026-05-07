"""Unified candidate flow runner interface and implementations."""

from __future__ import annotations

import asyncio
import json
import uuid
from copy import deepcopy
from typing import Any, Protocol, runtime_checkable

from .config import SplashConfig, get_config, validate_config
from .inner_loop import execute_inner_flow


@runtime_checkable
class FlowRunnerClient(Protocol):
    """Neutral protocol for candidate inner-flow execution."""

    async def submit_flow(
        self,
        parameters: dict[str, Any],
        objectives: dict[str, Any],
        constraints: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        ...

    async def get_result(self, job_id: str, timeout_s: float = 3600.0) -> dict[str, Any]:
        ...

    async def cancel(self, job_id: str) -> dict[str, Any]:
        ...

    async def health(self) -> dict[str, Any]:
        ...


# Backward-compatible name for older imports.
GenesisRunnerClient = FlowRunnerClient


class LocalAcademyFlowRunner:
    """Runs candidate flows in-process using local Academy agents by default."""

    def __init__(
        self,
        config: SplashConfig | None = None,
        verbose: bool = True,
        log_llm: bool = False,
    ) -> None:
        self._config = deepcopy(config or get_config())
        self._verbose = verbose
        self._log_llm = log_llm
        self._pending: dict[str, asyncio.Task[dict[str, Any]]] = {}

    async def submit_flow(
        self,
        parameters: dict[str, Any],
        objectives: dict[str, Any],
        constraints: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        job_id = str(uuid.uuid4())
        flow_metadata = {
            "job_id": job_id,
            "flow_id": (metadata or {}).get("flow_id", job_id),
            "runner": "local_academy",
            **(metadata or {}),
        }
        self._pending[job_id] = asyncio.create_task(
            execute_inner_flow(
                parameters=parameters,
                objectives=objectives,
                constraints=constraints or {},
                metadata=flow_metadata,
                config=self._config,
            )
        )

        if self._verbose:
            print(f"[LocalAcademyFlowRunner] Submitted flow {job_id[:8]}")
        return job_id

    async def get_result(self, job_id: str, timeout_s: float = 3600.0) -> dict[str, Any]:
        task = self._pending.get(job_id)
        if task is None:
            raise KeyError(f"Unknown job_id: {job_id!r}")
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout=timeout_s)
        except asyncio.TimeoutError as exc:
            raise TimeoutError(f"Flow {job_id[:8]} did not complete within {timeout_s}s") from exc
        finally:
            self._pending.pop(job_id, None)

    async def cancel(self, job_id: str) -> dict[str, Any]:
        task = self._pending.pop(job_id, None)
        if task is None:
            return {"status": "not_found", "job_id": job_id}
        task.cancel()
        return {"status": "cancelled", "job_id": job_id}

    async def health(self) -> dict[str, Any]:
        return {
            "status": "healthy",
            "runner": type(self).__name__,
            "pending": len(self._pending),
        }


# Backward-compatible class name.
LocalGenesisRunner = LocalAcademyFlowRunner


class GlobusComputeAcademyFlowRunner(LocalAcademyFlowRunner):
    """Runs candidate flows through Academy with Globus Compute placement.

    The execution still uses the same inner-flow executor. The difference is
    the supplied config: remote agent placements are launched by
    AcademyRuntimeFactory with Globus Compute executors.
    """

    def __init__(
        self,
        config: SplashConfig | None = None,
        verbose: bool = True,
        log_llm: bool = False,
    ) -> None:
        config = deepcopy(config or get_config())
        config.execution.backend = "globus_compute"
        validate_config(config)
        super().__init__(config=config, verbose=verbose, log_llm=log_llm)

    async def submit_flow(
        self,
        parameters: dict[str, Any],
        objectives: dict[str, Any],
        constraints: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        metadata = {"runner": "globus_compute_academy", **(metadata or {})}
        return await super().submit_flow(parameters, objectives, constraints, metadata)


class MCPGenesisRunner:
    """Genesis Runner client via MCP Slurm tools, behind FlowRunnerClient."""

    def __init__(
        self,
        server_url: str,
        account: str | None = None,
        partition: str | None = None,
        poll_interval_s: float = 30.0,
        verbose: bool = True,
        log_llm: bool = False,
        python: str = "python",
    ) -> None:
        self._server_url = server_url.rstrip("/")
        self._account = account
        self._partition = partition
        self._poll_interval = poll_interval_s
        self._verbose = verbose
        self._python = python
        self._session: Any | None = None

    async def _get_session(self) -> Any:
        if self._session is not None:
            return self._session
        try:
            import mcp  # noqa: F401
        except ImportError as exc:
            raise ImportError(
                "The 'mcp' package is required for MCPGenesisRunner. "
                "Install with: pip install 'splash-orchestrator[campaign]'"
            ) from exc
        raise NotImplementedError(
            "MCPGenesisRunner MCP session initialization is deployment-specific. "
            "Configure an MCP transport and assign self._session before submitting jobs."
        )

    async def submit_flow(
        self,
        parameters: dict[str, Any],
        objectives: dict[str, Any],
        constraints: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        session = await self._get_session()
        payload = json.dumps(
            {
                "parameters": parameters,
                "objectives": objectives,
                "constraints": constraints or {},
                "metadata": {"runner": "mcp_genesis", **(metadata or {})},
            }
        )
        result = await session.call_tool(
            "submit_slurm_job",
            arguments={
                "script": f"{self._python} -m src.main --inner-loop-json \"$FLOW_PARAMS\"",
                "env": {"FLOW_PARAMS": payload},
                "account": self._account,
                "partition": self._partition,
            },
        )
        job_id = result.get("job_id") or result.get("jobid")
        if not job_id:
            raise RuntimeError(f"Genesis Runner did not return job_id: {result}")
        if self._verbose:
            print(f"[MCPGenesisRunner] Submitted Slurm job {job_id}")
        return str(job_id)

    async def get_result(self, job_id: str, timeout_s: float = 3600.0) -> dict[str, Any]:
        import time

        session = await self._get_session()
        deadline = time.monotonic() + timeout_s
        terminal = {"COMPLETED", "DONE", "FAILED", "CANCELLED", "TIMEOUT", "NODE_FAIL"}
        success = {"COMPLETED", "DONE"}

        while time.monotonic() < deadline:
            status = await session.call_tool("get_job_status", arguments={"job_id": job_id})
            state = str(status.get("state", "UNKNOWN")).upper()
            if state in success:
                output = await session.call_tool("get_job_output", arguments={"job_id": job_id})
                stdout = output.get("stdout", "")
                try:
                    return json.loads(stdout)
                except json.JSONDecodeError as exc:
                    raise RuntimeError(
                        f"Slurm job {job_id} stdout is not valid JSON: {exc}\n"
                        f"stdout: {stdout[:500]}"
                    ) from exc
            if state in terminal:
                stderr = status.get("stderr", "")
                raise RuntimeError(f"Slurm job {job_id} terminated with state {state}: {stderr}")
            if self._verbose:
                print(
                    f"[MCPGenesisRunner] Job {job_id} state={state}; "
                    f"polling again in {self._poll_interval}s"
                )
            await asyncio.sleep(self._poll_interval)

        raise TimeoutError(f"Slurm job {job_id} did not complete within {timeout_s}s")

    async def cancel(self, job_id: str) -> dict[str, Any]:
        session = await self._get_session()
        return await session.call_tool("cancel_job", arguments={"job_id": job_id})

    async def health(self) -> dict[str, Any]:
        return {
            "status": "healthy",
            "runner": type(self).__name__,
            "server_url": self._server_url,
        }


def create_flow_runner(
    execution_backend: str | None = None,
    config: SplashConfig | None = None,
    **kwargs: Any,
) -> FlowRunnerClient:
    """Create a flow runner from execution backend config."""

    config = deepcopy(config or get_config())
    backend = (execution_backend or config.execution.backend).replace("-", "_")

    if backend == "local":
        return LocalAcademyFlowRunner(config=config, **kwargs)

    if backend == "globus_compute":
        return GlobusComputeAcademyFlowRunner(config=config, **kwargs)

    if backend in {"mcp", "mcp_genesis"}:
        selected_site = config.sites.get(config.execution.default_site)
        if selected_site is None:
            raise ValueError(f"Execution site {config.execution.default_site!r} is not defined")
        if not selected_site.mcp_server_url:
            raise ValueError(
                f"MCP Genesis execution requires mcp_server_url for site {selected_site.name!r}"
            )
        return MCPGenesisRunner(
            server_url=selected_site.mcp_server_url,
            account=selected_site.account,
            partition=selected_site.partition,
            poll_interval_s=config.execution.poll_interval_s,
            python=selected_site.python,
            **kwargs,
        )

    raise ValueError(
        f"Unknown execution backend: {execution_backend!r}. "
        "Use local, globus_compute, or mcp_genesis."
    )


def create_genesis_runner(runner_type: str = "local", **kwargs: Any) -> FlowRunnerClient:
    """Backward-compatible factory for legacy callers."""

    if runner_type == "mcp":
        runner_type = "mcp_genesis"
    return create_flow_runner(runner_type, **kwargs)

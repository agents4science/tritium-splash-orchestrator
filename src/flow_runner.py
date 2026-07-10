"""Unified candidate flow runner interface and implementations."""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from copy import deepcopy
from typing import Any, Protocol, runtime_checkable

from .config import SplashConfig, get_config, validate_config
from .runtime import AcademyRuntimeFactory

# Note: inner_loop imports are deferred inside methods. inner_loop imports
# the agent classes, and src.agents.exp_generation imports this module, so a
# top-level import here would be circular.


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


#: Ceiling for flow-result payloads travelling through remote exchanges
#: (Globus Compute / cloud exchange payload limits sit around 10 MB).
MAX_RESULT_BYTES = 8_000_000

#: Result keys dropped (in order) when a flow result exceeds the ceiling.
#: ``outputs`` and ``provenance`` always survive — they feed the evaluator.
_TRUNCATION_ORDER = ("execution", "stage_results")


def _enforce_result_size(
    result: dict[str, Any],
    max_bytes: int = MAX_RESULT_BYTES,
    verbose: bool = True,
) -> dict[str, Any]:
    """Drop bulky detail keys from oversized flow results, loudly."""
    try:
        size = len(json.dumps(result, default=str))
    except (TypeError, ValueError):
        return result
    if size <= max_bytes:
        return result

    result = dict(result)
    dropped: list[str] = []
    for key in _TRUNCATION_ORDER:
        if key in result:
            result.pop(key)
            dropped.append(key)
            if len(json.dumps(result, default=str)) <= max_bytes:
                break
    result["truncated"] = {"dropped": dropped, "original_bytes": size}
    if verbose:
        print(
            f"[FlowRunner] WARNING: flow result was {size} bytes (> {max_bytes}); "
            f"dropped {dropped} — outputs/provenance retained"
        )
    return result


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
        from .inner_loop import execute_inner_flow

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
        except TimeoutError as exc:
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


class PooledAcademyFlowRunner:
    """Runs candidate flows on N persistent topical-agent stacks.

    One Academy manager and ``pool_size`` stacks of
    {orchestrator, data, neutronics, chemistry, quantum} are launched lazily
    on the first submission and reused for every flow of every campaign
    cycle until :meth:`close`. Persistence keeps backend state warm across
    cycles — loaded MLFF models, MD engines, and the chemistry agent's
    artifact-store handles — which the MLP active-learning loop depends on.

    Stacks honour the configured AgentPlacementConfig, so a stack's
    chemistry agent can live on a remote site while its orchestrator stays
    local; the pool manages handles, not processes.
    """

    def __init__(
        self,
        config: SplashConfig | None = None,
        pool_size: int | None = None,
        verbose: bool = True,
        log_llm: bool = False,
    ) -> None:
        self._config = deepcopy(config or get_config())
        self._pool_size = max(1, pool_size or self._config.execution.max_parallel_flows)
        self._verbose = verbose
        self._log_llm = log_llm
        self._pending: dict[str, asyncio.Task[dict[str, Any]]] = {}
        self._init_lock = asyncio.Lock()
        self._runtime: AcademyRuntimeFactory | None = None
        self._manager: Any = None
        self._stacks: asyncio.Queue | None = None
        self._closed = False

    async def start(self) -> None:
        """Launch the persistent stacks now.

        Call from the campaign's own task context before handing the runner
        to an agent: a pool created lazily inside an agent action would have
        its background tasks torn down when that action returns.
        """
        await self._ensure_pool()

    async def _ensure_pool(self) -> asyncio.Queue:
        from .inner_loop import launch_inner_stack

        async with self._init_lock:
            if self._stacks is not None:
                return self._stacks
            if self._closed:
                raise RuntimeError("PooledAcademyFlowRunner is closed")

            self._runtime = AcademyRuntimeFactory(config=self._config)
            self._manager = await self._runtime.create_manager()
            await self._manager.__aenter__()

            queue: asyncio.Queue = asyncio.Queue()
            for index in range(self._pool_size):
                stack = await launch_inner_stack(
                    self._runtime, self._manager, stack_id=f"stack-{index}"
                )
                await queue.put(stack)
            if self._verbose:
                print(
                    f"[PooledAcademyFlowRunner] Launched {self._pool_size} persistent "
                    "agent stack(s)"
                )
            self._stacks = queue
            return queue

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
            "runner": "pooled_academy",
            **(metadata or {}),
        }
        self._pending[job_id] = asyncio.create_task(
            self._run_flow(parameters, objectives, constraints or {}, flow_metadata)
        )
        if self._verbose:
            print(f"[PooledAcademyFlowRunner] Submitted flow {job_id[:8]}")
        return job_id

    async def _run_flow(
        self,
        parameters: dict[str, Any],
        objectives: dict[str, Any],
        constraints: dict[str, Any],
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        from .inner_loop import execute_flow_on_stack

        queue = await self._ensure_pool()
        stack = await queue.get()
        try:
            return await execute_flow_on_stack(
                stack=stack,
                parameters=parameters,
                objectives=objectives,
                constraints=constraints,
                metadata=metadata,
                config=self._config,
            )
        finally:
            queue.put_nowait(stack)

    async def get_result(self, job_id: str, timeout_s: float = 3600.0) -> dict[str, Any]:
        task = self._pending.get(job_id)
        if task is None:
            raise KeyError(f"Unknown job_id: {job_id!r}")
        try:
            result = await asyncio.wait_for(asyncio.shield(task), timeout=timeout_s)
            return _enforce_result_size(result, verbose=self._verbose)
        except TimeoutError as exc:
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
            "pool_size": self._pool_size,
            "pool_started": self._stacks is not None,
        }

    async def close(self) -> None:
        """Cancel outstanding flows and shut down the persistent stacks."""
        if self._closed:
            return
        self._closed = True
        for task in self._pending.values():
            task.cancel()
        self._pending.clear()
        if self._manager is not None:
            try:
                await self._manager.__aexit__(None, None, None)
            except Exception as exc:
                if self._verbose:
                    print(f"[PooledAcademyFlowRunner] Shutdown warning: {exc}")
            self._manager = None
        self._stacks = None


class GlobusComputeAcademyFlowRunner(PooledAcademyFlowRunner):
    """Runs candidate flows through Academy with Globus Compute placement.

    Pooled (not per-flow): persistent stacks keep remotely-placed agents —
    and their loaded MLFF committees / MD engines / artifact-store handles —
    warm across cycles, which the MLP active-learning loop depends on, and
    avoid re-launching a full agent stack through Globus Compute per flow.
    Remote agent placements are honoured by AcademyRuntimeFactory with
    Globus Compute executors per the configured AgentPlacementConfig.
    """

    def __init__(
        self,
        config: SplashConfig | None = None,
        pool_size: int | None = None,
        verbose: bool = True,
        log_llm: bool = False,
        dry_run: bool = False,
    ) -> None:
        config = deepcopy(config or get_config())
        config.execution.backend = "globus_compute"
        validate_config(config)
        self._dry_run = dry_run
        super().__init__(config=config, pool_size=pool_size, verbose=verbose, log_llm=log_llm)

    async def submit_flow(
        self,
        parameters: dict[str, Any],
        objectives: dict[str, Any],
        constraints: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        metadata = {"runner": "globus_compute_academy", **(metadata or {})}
        return await super().submit_flow(parameters, objectives, constraints, metadata)

    async def dry_run_report(self) -> dict[str, Any]:
        """Validate remote execution config and probe endpoints WITHOUT
        launching agents or submitting jobs."""
        from .config import check_site_availability, get_agent_placement_dict

        validate_config(self._config)

        placement = get_agent_placement_dict()
        table: list[dict[str, Any]] = []
        for agent_name, site_name in placement.items():
            site = self._config.sites.get(site_name)
            table.append(
                {
                    "agent": agent_name,
                    "site": site_name,
                    "kind": getattr(site, "kind", "?"),
                    "endpoint": getattr(site, "endpoint", None),
                    "gpu_vendor": getattr(site, "gpu_vendor", None),
                }
            )

        if self._verbose:
            print("[GlobusRunner] Dry run — agent placement:")
            for row in table:
                endpoint = (row["endpoint"] or "-")[:13]
                print(
                    f"  {row['agent']:<15} -> {row['site']:<12} "
                    f"({row['kind']}, endpoint {endpoint}, gpu {row['gpu_vendor']})"
                )

        probes = check_site_availability(timeout=30.0, verbose=self._verbose)
        return {
            "status": "dry_run",
            "exchange": self._config.exchange.type,
            "pool_size": self._pool_size,
            "placement": table,
            "sites": probes,
        }


class MCPGenesisRunner:
    """Genesis Runner client via MCP Slurm tools, behind FlowRunnerClient.

    Session: connects to ``server_url`` with the python ``mcp`` SDK —
    URLs ending in ``/sse`` use the SSE transport, everything else uses
    streamable HTTP. Optional bearer auth from ``SPLASH_MCP_AUTH_TOKEN``.

    Result contract: each submitted job writes its inner-loop result JSON to
    ``<workdir>/splash-runs/<run-id>/result.json`` (via ``--result-json``);
    stdout is only a fallback (scanned from the last line for a JSON object,
    so stray prints from physics modules cannot corrupt parsing).

    Resubmission: jobs terminating in FAILED/TIMEOUT/NODE_FAIL (never
    CANCELLED — that is user intent) are resubmitted with the same payload up
    to ``max_resubmits`` times, under the remaining deadline.
    """

    REQUIRED_TOOLS = {"submit_slurm_job", "get_job_status"}

    def __init__(
        self,
        server_url: str,
        account: str | None = None,
        partition: str | None = None,
        poll_interval_s: float = 30.0,
        verbose: bool = True,
        log_llm: bool = False,
        python: str = "python",
        workdir: str | None = None,
        max_resubmits: int = 1,
    ) -> None:
        self._server_url = server_url.rstrip("/")
        self._account = account
        self._partition = partition
        self._poll_interval = poll_interval_s
        self._verbose = verbose
        self._python = python
        self._workdir = workdir or "$HOME"
        self._max_resubmits = int(max_resubmits)
        self._session: Any | None = None
        self._session_cm: Any | None = None
        self._transport_cm: Any | None = None
        self._tools: set[str] = set()
        self._jobs: dict[str, dict[str, Any]] = {}
        token = os.environ.get("SPLASH_MCP_AUTH_TOKEN")
        self._headers: dict[str, str] | None = (
            {"Authorization": f"Bearer {token}"} if token else None
        )

    async def _get_session(self) -> Any:
        if self._session is not None:
            return self._session
        try:
            from mcp import ClientSession
        except ImportError as exc:
            raise ImportError(
                "The 'mcp' package is required for MCPGenesisRunner. "
                "Install with: pip install 'splash-orchestrator[campaign]'"
            ) from exc

        if self._server_url.endswith("/sse"):
            from mcp.client.sse import sse_client as transport
        else:
            from mcp.client.streamable_http import streamablehttp_client as transport

        self._transport_cm = transport(self._server_url, headers=self._headers)
        streams = await self._transport_cm.__aenter__()
        read, write = streams[0], streams[1]
        self._session_cm = ClientSession(read, write)
        self._session = await self._session_cm.__aenter__()
        await self._session.initialize()

        tools = {t.name for t in (await self._session.list_tools()).tools}
        missing = self.REQUIRED_TOOLS - tools
        if missing:
            raise RuntimeError(
                f"MCP server at {self._server_url} lacks required tools: {sorted(missing)}"
            )
        self._tools = tools
        if self._verbose:
            print(f"[MCPGenesisRunner] Connected to {self._server_url} (tools: {sorted(tools)})")
        return self._session

    async def close(self) -> None:
        """Unwind the MCP session and transport (safe to call repeatedly)."""
        for cm_attr in ("_session_cm", "_transport_cm"):
            cm = getattr(self, cm_attr)
            if cm is not None:
                try:
                    await cm.__aexit__(None, None, None)
                except Exception as exc:
                    if self._verbose:
                        print(f"[MCPGenesisRunner] Error closing {cm_attr}: {type(exc).__name__}: {exc}")
                setattr(self, cm_attr, None)
        self._session = None

    @staticmethod
    def _tool_result_to_dict(result: Any) -> dict[str, Any]:
        """Normalize an MCP CallToolResult (or a plain dict in tests) to a dict."""
        if isinstance(result, dict):
            return result
        structured = getattr(result, "structuredContent", None)
        if isinstance(structured, dict):
            return structured
        for block in getattr(result, "content", []) or []:
            text = getattr(block, "text", None)
            if text:
                try:
                    parsed = json.loads(text)
                    if isinstance(parsed, dict):
                        return parsed
                except json.JSONDecodeError:
                    return {"text": text}
        return {}

    def _result_path_for(self, run_id: str) -> str:
        return f"{self._workdir}/splash-runs/{run_id}/result.json"

    async def _submit_script(self, script: str, env: dict[str, str]) -> str:
        session = await self._get_session()
        result = self._tool_result_to_dict(
            await session.call_tool(
                "submit_slurm_job",
                arguments={
                    "script": script,
                    "env": env,
                    "account": self._account,
                    "partition": self._partition,
                },
            )
        )
        job_id = result.get("job_id") or result.get("jobid")
        if not job_id:
            raise RuntimeError(f"Genesis Runner did not return job_id: {result}")
        return str(job_id)

    async def submit_flow(
        self,
        parameters: dict[str, Any],
        objectives: dict[str, Any],
        constraints: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        import uuid as _uuid

        payload = json.dumps(
            {
                "parameters": parameters,
                "objectives": objectives,
                "constraints": constraints or {},
                "metadata": {"runner": "mcp_genesis", **(metadata or {})},
            }
        )
        run_id = str(_uuid.uuid4())[:8]
        result_path = self._result_path_for(run_id)
        script = (
            'mkdir -p "$(dirname "$FLOW_RESULT_PATH")" && '
            f'{self._python} -m src.main --inner-loop-json "$FLOW_PARAMS" '
            '--result-json "$FLOW_RESULT_PATH"'
        )
        env = {"FLOW_PARAMS": payload, "FLOW_RESULT_PATH": result_path}

        job_id = await self._submit_script(script, env)
        self._jobs[job_id] = {
            "script": script,
            "env": env,
            "result_path": result_path,
            "resubmits": 0,
        }
        if self._verbose:
            print(f"[MCPGenesisRunner] Submitted Slurm job {job_id} (result: {result_path})")
        return job_id

    async def _read_result(self, session: Any, job_id: str) -> dict[str, Any]:
        """Fetch a completed job's result: result file first, stdout fallback."""
        job = self._jobs.get(job_id, {})
        result_path = job.get("result_path")

        if result_path and "read_file" in self._tools:
            try:
                file_result = self._tool_result_to_dict(
                    await session.call_tool("read_file", arguments={"path": result_path})
                )
                content = file_result.get("content") or file_result.get("text") or ""
                if content:
                    parsed = json.loads(content)
                    parsed.setdefault("_mcp", {})
                    parsed["_mcp"].update({"job_id": job_id, "result_path": result_path})
                    return parsed
            except Exception as exc:
                if self._verbose:
                    print(
                        f"[MCPGenesisRunner] result file read failed ({exc}); "
                        "falling back to stdout"
                    )

        if "get_job_output" in self._tools or not result_path:
            output = self._tool_result_to_dict(
                await session.call_tool("get_job_output", arguments={"job_id": job_id})
            )
            stdout = output.get("stdout", "")
            # Scan from the END for the first JSON-parsable line — stray
            # prints from physics modules must not corrupt result parsing.
            for line in reversed(stdout.splitlines()):
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    parsed = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(parsed, dict):
                    parsed.setdefault("_mcp", {})
                    parsed["_mcp"].update({"job_id": job_id, "result_path": result_path})
                    return parsed
            raise RuntimeError(
                f"Slurm job {job_id} produced no parsable JSON result "
                f"(checked result file {result_path!r} and stdout)"
            )

        raise RuntimeError(
            f"Slurm job {job_id} completed but no result could be retrieved; "
            f"fetch {result_path} manually from the site"
        )

    async def get_result(self, job_id: str, timeout_s: float = 3600.0) -> dict[str, Any]:
        import time

        session = await self._get_session()
        deadline = time.monotonic() + timeout_s
        success = {"COMPLETED", "DONE"}
        resubmittable = {"FAILED", "TIMEOUT", "NODE_FAIL"}
        terminal = success | resubmittable | {"CANCELLED"}
        current_job = job_id

        while time.monotonic() < deadline:
            status = self._tool_result_to_dict(
                await session.call_tool("get_job_status", arguments={"job_id": current_job})
            )
            state = str(status.get("state", "UNKNOWN")).upper()
            if state in success:
                return await self._read_result(session, current_job)
            if state in terminal:
                job = self._jobs.get(current_job, {})
                if state in resubmittable and job.get("resubmits", 0) < self._max_resubmits:
                    new_job = await self._submit_script(job["script"], job["env"])
                    self._jobs[new_job] = {
                        **job,
                        "resubmits": job.get("resubmits", 0) + 1,
                        "resubmit_of": current_job,
                    }
                    print(
                        f"[MCPGenesisRunner] Job {current_job} {state}; resubmitted as "
                        f"{new_job} ({self._jobs[new_job]['resubmits']}/{self._max_resubmits})"
                    )
                    current_job = new_job
                    continue
                stderr = status.get("stderr", "")
                raise RuntimeError(
                    f"Slurm job {current_job} terminated with state {state}: {stderr}"
                )
            if self._verbose:
                print(
                    f"[MCPGenesisRunner] Job {current_job} state={state}; "
                    f"polling again in {self._poll_interval}s"
                )
            await asyncio.sleep(self._poll_interval)

        raise TimeoutError(f"Slurm job {current_job} did not complete within {timeout_s}s")

    async def cancel(self, job_id: str) -> dict[str, Any]:
        session = await self._get_session()
        return self._tool_result_to_dict(
            await session.call_tool("cancel_job", arguments={"job_id": job_id})
        )

    async def health(self) -> dict[str, Any]:
        return {
            "status": "healthy",
            "runner": type(self).__name__,
            "server_url": self._server_url,
            "connected": self._session is not None,
            "tools": sorted(self._tools),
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
        # Campaigns reuse persistent agent stacks across flows and cycles;
        # pool_size (when given) tracks the campaign's parallelism.
        pool_size = kwargs.pop("pool_size", None)
        return PooledAcademyFlowRunner(config=config, pool_size=pool_size, **kwargs)

    if backend == "globus_compute":
        # Pooled for the same reason as local campaigns: warm remote stacks.
        pool_size = kwargs.pop("pool_size", None)
        return GlobusComputeAcademyFlowRunner(config=config, pool_size=pool_size, **kwargs)

    kwargs.pop("pool_size", None)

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
            workdir=selected_site.workdir,
            max_resubmits=config.execution.max_flow_retries,
            **kwargs,
        )

    if backend == "rest_batch":
        raise NotImplementedError(
            "RestBatchFlowRunner is a reserved slot, not yet implemented. It will "
            "submit flow job scripts through facility REST batch APIs (OLCF S3M, "
            "NERSC Superfacility API) using SiteConfig.rest_api_url with a bearer "
            "token read from the env var named by SiteConfig.rest_token_env. "
            "Token acquisition reuses the Globus Native App refresh-token machinery "
            "prototyped in ~/vista/scripts/get_olcf_token.py, and results come back "
            "via the same result-file contract as MCPGenesisRunner: the job script "
            "runs `python -m src.main --inner-loop-json ... --result-json <path>` "
            "and the runner reads the JSON result file (never job stdout)."
        )

    raise ValueError(
        f"Unknown execution backend: {execution_backend!r}. "
        "Use local, globus_compute, or mcp_genesis (rest_batch is reserved, "
        "not yet implemented)."
    )


def create_genesis_runner(runner_type: str = "local", **kwargs: Any) -> FlowRunnerClient:
    """Backward-compatible factory for legacy callers."""

    if runner_type == "mcp":
        runner_type = "mcp_genesis"
    return create_flow_runner(runner_type, **kwargs)

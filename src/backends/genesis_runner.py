"""Genesis Runner client interface and implementations.

Genesis Runner is an MCP server for Slurm on DOE machines. It provides tools
to submit and monitor inner-loop physics simulation jobs. ExpGenerationAgent
uses this to launch parallel parameter evaluations on HPC.

Two implementations:
- LocalGenesisRunner: runs InnerLoopAgent (DirectorAgent) in-process (dev/CI)
- MCPGenesisRunner:   connects to the Genesis Runner MCP server via Slurm (HPC)
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class GenesisRunnerClient(Protocol):
    """Interface to the Genesis Runner MCP server.

    Genesis Runner submits inner-loop physics flows as Slurm jobs on DOE HPC
    machines and polls for completion, returning structured result dicts.
    """

    async def submit_flow(
        self,
        parameters: dict[str, Any],
        objectives: dict[str, Any],
        constraints: dict[str, Any] | None = None,
    ) -> str:
        """Submit an inner-loop physics flow.

        Args:
            parameters: Physics simulation parameters
                        (li6_enrichment, temperature_k, be_concentration, etc.)
            objectives: Multi-objective specification (same schema as run_beck_campaign)
            constraints: Optional thresholds/limits (dft_accuracy_threshold, etc.)

        Returns:
            Opaque job ID string for use with get_result()
        """
        ...

    async def get_result(self, job_id: str, timeout_s: float = 3600.0) -> dict[str, Any]:
        """Retrieve the result of a submitted flow.

        Args:
            job_id: Job ID returned by submit_flow()
            timeout_s: Maximum wait time before raising TimeoutError

        Returns:
            Flow result dict matching InnerLoopAgent.run_inner_loop() output schema:
            {status, cycle, parameters, stage_results, outputs}

        Raises:
            TimeoutError: Job did not complete within timeout_s
            RuntimeError: Job failed or was cancelled
            KeyError: Unknown job_id
        """
        ...


# ---------------------------------------------------------------------------
# Local (in-process) implementation — for development and CI
# ---------------------------------------------------------------------------

class LocalGenesisRunner:
    """Development stub that runs DirectorAgent.run_inner_loop() in-process.

    No Slurm or HPC required. Suitable for local testing and CI.
    Each submitted flow runs as an asyncio Task within the same process.
    """

    def __init__(self, verbose: bool = True, log_llm: bool = False) -> None:
        self._verbose = verbose
        self._log_llm = log_llm
        self._pending: dict[str, asyncio.Task[dict]] = {}

    async def submit_flow(
        self,
        parameters: dict[str, Any],
        objectives: dict[str, Any],
        constraints: dict[str, Any] | None = None,
    ) -> str:
        """Launch an inner-loop flow in-process and return a local job ID."""
        job_id = str(uuid.uuid4())

        task: asyncio.Task[dict] = asyncio.create_task(
            self._run_inner_loop(parameters, objectives, constraints or {})
        )
        self._pending[job_id] = task

        if self._verbose:
            li6 = parameters.get("li6_enrichment", "?")
            temp = parameters.get("temperature_k", "?")
            print(
                f"[LocalGenesisRunner] Submitted flow {job_id[:8]} — "
                f"li6={li6}, T={temp}K"
            )

        return job_id

    async def get_result(self, job_id: str, timeout_s: float = 3600.0) -> dict[str, Any]:
        """Await and return the result of an in-process flow."""
        task = self._pending.get(job_id)
        if task is None:
            raise KeyError(f"Unknown job_id: {job_id!r}")

        try:
            result = await asyncio.wait_for(asyncio.shield(task), timeout=timeout_s)
        except asyncio.TimeoutError:
            raise TimeoutError(
                f"Flow {job_id[:8]} did not complete within {timeout_s}s"
            )
        finally:
            self._pending.pop(job_id, None)

        return result

    async def _run_inner_loop(
        self,
        parameters: dict[str, Any],
        objectives: dict[str, Any],
        constraints: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute a single inner-loop using DirectorAgent inside a temporary Manager."""
        from academy.exchange import LocalExchangeFactory
        from academy.manager import Manager

        from ..agents.director import DirectorAgent

        async with await Manager.from_exchange_factory(LocalExchangeFactory()) as manager:
            handle = await manager.launch(
                DirectorAgent(verbose=self._verbose, log_llm=self._log_llm)
            )
            result: dict = await handle.run_inner_loop(
                parameters=parameters,
                objectives=objectives,
                constraints=constraints,
            )
        return result


# ---------------------------------------------------------------------------
# MCP (Genesis Runner) implementation — for HPC / Slurm
# ---------------------------------------------------------------------------

class MCPGenesisRunner:
    """Production Genesis Runner client via MCP protocol (Slurm on DOE machines).

    The Genesis Runner MCP server exposes Slurm tools that this client wraps:
    - submit_slurm_job(script, env, account, partition) → {job_id}
    - get_job_status(job_id) → {state, ...}
    - get_job_output(job_id) → {stdout, stderr}
    - cancel_job(job_id) → {status}

    The inner-loop script is invoked as:
        python -m src.main --inner-loop-json '<JSON payload>'

    which prints a single-line JSON result to stdout on completion.

    Usage:
        runner = MCPGenesisRunner(
            server_url="http://genesis-runner.doe.gov:8080",
            account="fusion-project",
            partition="gpu",
        )
        job_id = await runner.submit_flow(parameters, objectives)
        result = await runner.get_result(job_id)
    """

    def __init__(
        self,
        server_url: str,
        account: str | None = None,
        partition: str | None = None,
        poll_interval_s: float = 30.0,
        verbose: bool = True,
    ) -> None:
        self._server_url = server_url.rstrip("/")
        self._account = account
        self._partition = partition
        self._poll_interval = poll_interval_s
        self._verbose = verbose
        self._session: Any | None = None  # mcp.ClientSession, lazily initialized

    async def _get_session(self) -> Any:
        """Lazily connect to the Genesis Runner MCP server."""
        if self._session is not None:
            return self._session
        try:
            import mcp  # noqa: F401  — presence check
        except ImportError:
            raise ImportError(
                "The 'mcp' package is required for MCPGenesisRunner. "
                "Install it with: pip install 'splash-orchestrator[campaign]'"
            )
        # MCP transport configuration depends on how genesis-runner is deployed.
        # Placeholder: real integration will use mcp.ClientSession with the
        # appropriate transport (SSE, WebSocket, or stdio).
        raise NotImplementedError(
            "MCPGenesisRunner MCP session initialization is not yet implemented. "
            "Configure the transport for your Genesis Runner deployment and "
            "initialise self._session with a connected mcp.ClientSession."
        )

    async def submit_flow(
        self,
        parameters: dict[str, Any],
        objectives: dict[str, Any],
        constraints: dict[str, Any] | None = None,
    ) -> str:
        """Submit an inner-loop flow via the Genesis Runner MCP server."""
        import json as _json

        session = await self._get_session()

        payload = _json.dumps({
            "parameters": parameters,
            "objectives": objectives,
            "constraints": constraints or {},
        })

        result = await session.call_tool(
            "submit_slurm_job",
            arguments={
                "script": "python -m src.main --inner-loop-json \"$FLOW_PARAMS\"",
                "env": {"FLOW_PARAMS": payload},
                "account": self._account,
                "partition": self._partition,
            },
        )

        job_id = result.get("job_id") or result.get("jobid")
        if not job_id:
            raise RuntimeError(
                f"Genesis Runner did not return a job_id in response: {result}"
            )

        if self._verbose:
            print(f"[MCPGenesisRunner] Submitted Slurm job {job_id}")

        return str(job_id)

    async def get_result(self, job_id: str, timeout_s: float = 3600.0) -> dict[str, Any]:
        """Poll the MCP server until the Slurm job completes, then return result."""
        import json as _json
        import time

        session = await self._get_session()
        deadline = time.monotonic() + timeout_s

        _TERMINAL_STATES = {"COMPLETED", "DONE", "FAILED", "CANCELLED", "TIMEOUT", "NODE_FAIL"}
        _SUCCESS_STATES = {"COMPLETED", "DONE"}

        while time.monotonic() < deadline:
            status = await session.call_tool(
                "get_job_status", arguments={"job_id": job_id}
            )
            state = str(status.get("state", "UNKNOWN")).upper()

            if state in _SUCCESS_STATES:
                output = await session.call_tool(
                    "get_job_output", arguments={"job_id": job_id}
                )
                stdout = output.get("stdout", "")
                try:
                    return _json.loads(stdout)
                except _json.JSONDecodeError as exc:
                    raise RuntimeError(
                        f"Slurm job {job_id} stdout is not valid JSON: {exc}\n"
                        f"stdout: {stdout[:500]}"
                    ) from exc

            if state in _TERMINAL_STATES:
                stderr = status.get("stderr", "")
                raise RuntimeError(f"Slurm job {job_id} terminated with state {state}: {stderr}")

            if self._verbose:
                print(
                    f"[MCPGenesisRunner] Job {job_id} state={state}; "
                    f"polling again in {self._poll_interval}s…"
                )
            await asyncio.sleep(self._poll_interval)

        raise TimeoutError(
            f"Slurm job {job_id} did not complete within {timeout_s}s"
        )


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

def create_genesis_runner(
    runner_type: str = "local",
    **kwargs: Any,
) -> GenesisRunnerClient:
    """Factory function to create a Genesis Runner client.

    Args:
        runner_type: "local" for in-process (dev/CI), "mcp" for Slurm via MCP
        **kwargs: Arguments forwarded to the runner constructor

    Returns:
        GenesisRunnerClient instance
    """
    if runner_type == "local":
        return LocalGenesisRunner(**kwargs)
    elif runner_type == "mcp":
        return MCPGenesisRunner(**kwargs)
    else:
        raise ValueError(
            f"Unknown genesis runner type: {runner_type!r}. Use 'local' or 'mcp'."
        )

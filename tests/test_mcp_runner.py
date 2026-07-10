"""MCPGenesisRunner: session wiring, result-file contract, resubmission.

Covers Phase 1.4 of the production bridge plan. The runner previously raised
NotImplementedError on session init and parsed inner-loop results from raw
job stdout (corrupted by any stray print). Now: real MCP SDK session,
results written to <workdir>/splash-runs/<run>/result.json via --result-json,
stdout scanned from the END as a fallback, and FAILED/TIMEOUT/NODE_FAIL jobs
resubmitted (never CANCELLED).
"""

import json

import pytest

from src.flow_runner import MCPGenesisRunner

OBJECTIVES = {"objectives": [{"name": "tbr", "metric": "outputs.tbr", "direction": "maximize"}]}


class FakeSession:
    """Scripted MCP session: records call_tool invocations, plays back statuses."""

    def __init__(self, status_sequences=None, stdout="", read_file_content=None):
        self.calls: list[tuple[str, dict]] = []
        self._submit_count = 0
        # job_id -> list of states to play back (last state repeats)
        self._status_sequences = status_sequences or {}
        self._stdout = stdout
        self._read_file_content = read_file_content
        self._status_cursor: dict[str, int] = {}

    async def call_tool(self, name, arguments=None):
        arguments = arguments or {}
        self.calls.append((name, arguments))
        if name == "submit_slurm_job":
            self._submit_count += 1
            return {"job_id": f"slurm-{self._submit_count}"}
        if name == "get_job_status":
            job = arguments["job_id"]
            seq = self._status_sequences.get(job, ["COMPLETED"])
            i = self._status_cursor.get(job, 0)
            state = seq[min(i, len(seq) - 1)]
            self._status_cursor[job] = i + 1
            return {"state": state, "stderr": "boom" if state in ("FAILED", "NODE_FAIL") else ""}
        if name == "get_job_output":
            return {"stdout": self._stdout}
        if name == "read_file":
            if self._read_file_content is None:
                raise RuntimeError("no such file")
            return {"content": self._read_file_content}
        if name == "cancel_job":
            return {"status": "cancelled"}
        raise AssertionError(f"unexpected tool {name}")


def _runner(session, tools=None, **kwargs) -> MCPGenesisRunner:
    runner = MCPGenesisRunner(
        server_url="http://fake:8000/mcp",
        poll_interval_s=0.01,
        verbose=False,
        **kwargs,
    )
    runner._session = session
    runner._tools = tools if tools is not None else {
        "submit_slurm_job", "get_job_status", "get_job_output", "read_file", "cancel_job",
    }
    return runner


async def test_submit_script_contains_result_json_flag():
    session = FakeSession()
    runner = _runner(session, workdir="/scratch/user")
    job_id = await runner.submit_flow(parameters={"x": 1}, objectives=OBJECTIVES)
    assert job_id == "slurm-1"
    name, args = session.calls[0]
    assert name == "submit_slurm_job"
    assert "--result-json" in args["script"]
    assert args["env"]["FLOW_RESULT_PATH"].startswith("/scratch/user/splash-runs/")
    assert args["env"]["FLOW_RESULT_PATH"].endswith("/result.json")
    payload = json.loads(args["env"]["FLOW_PARAMS"])
    assert payload["parameters"] == {"x": 1}
    assert payload["metadata"]["runner"] == "mcp_genesis"


async def test_get_result_prefers_result_file():
    result = {"status": "completed", "outputs": {"tbr": 1.23}}
    session = FakeSession(read_file_content=json.dumps(result))
    runner = _runner(session)
    job_id = await runner.submit_flow(parameters={}, objectives=OBJECTIVES)
    out = await runner.get_result(job_id, timeout_s=5)
    assert out["outputs"]["tbr"] == 1.23
    assert out["_mcp"]["job_id"] == job_id
    # read_file was used; stdout was never requested.
    assert any(name == "read_file" for name, _ in session.calls)
    assert not any(name == "get_job_output" for name, _ in session.calls)


async def test_stdout_fallback_parses_last_json_line():
    noise = "\n".join(
        [
            "[Backend] Neutronics: surrogate @ local",
            '{"partial": "not the result", "status": "log-line"}',
            "loading model...",
            json.dumps({"status": "completed", "outputs": {"tbr": 1.11}}),
            "",
        ]
    )
    session = FakeSession(stdout=noise)
    runner = _runner(session, tools={"submit_slurm_job", "get_job_status", "get_job_output"})
    job_id = await runner.submit_flow(parameters={}, objectives=OBJECTIVES)
    out = await runner.get_result(job_id, timeout_s=5)
    assert out["outputs"]["tbr"] == 1.11


async def test_resubmits_on_node_fail_once():
    session = FakeSession(
        status_sequences={"slurm-1": ["RUNNING", "NODE_FAIL"], "slurm-2": ["COMPLETED"]},
        read_file_content=json.dumps({"status": "completed", "outputs": {"tbr": 1.0}}),
    )
    runner = _runner(session, max_resubmits=1)
    job_id = await runner.submit_flow(parameters={}, objectives=OBJECTIVES)
    out = await runner.get_result(job_id, timeout_s=10)
    assert out["status"] == "completed"
    submits = [c for c in session.calls if c[0] == "submit_slurm_job"]
    assert len(submits) == 2  # original + resubmission
    # The resubmission reuses the same script and env payload.
    assert submits[0][1]["script"] == submits[1][1]["script"]
    assert submits[0][1]["env"] == submits[1][1]["env"]


async def test_resubmission_exhaustion_raises():
    session = FakeSession(
        status_sequences={"slurm-1": ["FAILED"], "slurm-2": ["FAILED"]},
    )
    runner = _runner(session, max_resubmits=1)
    job_id = await runner.submit_flow(parameters={}, objectives=OBJECTIVES)
    with pytest.raises(RuntimeError, match="FAILED"):
        await runner.get_result(job_id, timeout_s=10)
    submits = [c for c in session.calls if c[0] == "submit_slurm_job"]
    assert len(submits) == 2


async def test_cancelled_jobs_are_never_resubmitted():
    session = FakeSession(status_sequences={"slurm-1": ["CANCELLED"]})
    runner = _runner(session, max_resubmits=3)
    job_id = await runner.submit_flow(parameters={}, objectives=OBJECTIVES)
    with pytest.raises(RuntimeError, match="CANCELLED"):
        await runner.get_result(job_id, timeout_s=10)
    submits = [c for c in session.calls if c[0] == "submit_slurm_job"]
    assert len(submits) == 1


async def test_inner_loop_writes_result_json(stub_env, tmp_path, monkeypatch, capsys):
    """python -m src.main --inner-loop-json ... --result-json <path> writes the file."""
    import sys

    from src.main import main

    result_path = tmp_path / "runs" / "result.json"
    payload = json.dumps(
        {
            "parameters": {"li6_enrichment": 0.5, "temperature_k": 875},
            "objectives": OBJECTIVES,
            "constraints": {"composition": "beck"},
            "metadata": {},
        }
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["src.main", "--inner-loop-json", payload, "--result-json", str(result_path)],
    )
    exit_code = await main()
    assert exit_code == 0
    written = json.loads(result_path.read_text())
    assert written.get("status") == "completed"
    # stdout still carries the JSON as the final fallback channel
    out_lines = [l for l in capsys.readouterr().out.splitlines() if l.strip().startswith("{")]
    assert out_lines, "result JSON missing from stdout"

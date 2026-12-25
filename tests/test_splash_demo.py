"""Exercise the two-site example without Globus credentials or live endpoints."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from src.config import load_config, validate_config
from src.runtime import AcademyRuntimeFactory

DEMO = Path(__file__).resolve().parents[1] / "examples" / "splash_demo"
BASIC = DEMO / "configs" / "stellar-perlmutter.yaml"
SCALED = DEMO / "configs" / "stellar-perlmutter-scale.yaml"


@pytest.fixture
def driver(monkeypatch, clean_config):
    for name in (
        "GLOBUS_COMPUTE_ENDPOINT",
        "SPLASH_EXECUTION_BACKEND",
        "SPLASH_SITE",
        "SPLASH_MCP_SERVER_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("STELLAR_AI_GLOBUS_ENDPOINT", "stellar-test")
    monkeypatch.setenv("PERLMUTTER_GLOBUS_ENDPOINT", "perlmutter-test")
    monkeypatch.syspath_prepend(str(DEMO / "bin"))
    import scale_run

    return scale_run


@pytest.mark.parametrize("path", [BASIC, SCALED])
def test_demo_placement_and_sampler_agree(driver, monkeypatch, path):
    monkeypatch.setenv("SPLASH_CONFIG", str(path))
    config = load_config(reload=True)
    validate_config(config)
    runtime = AcademyRuntimeFactory(config)
    assert config.exchange.url == "https://exchange.academy-agents.org/v1"
    assert config.workflow.always_run_quantum
    assert set(runtime.remote_globus_agents()) == {"neutronics", "chemistry", "quantum"}
    assert config.agents.neutronics == "stellar-ai"
    assert config.agents.chemistry == ("stellar-ai" if path == SCALED else "perlmutter")
    assert config.agents.quantum == "perlmutter"
    assert driver.load_sites(path) == {
        name: (site.endpoint, site.user_endpoint_config or None)
        for name, site in config.sites.items()
        if site.kind == "globus_compute"
    }
    if path == SCALED:
        width = config.execution.max_parallel_flows
        assert config.sites["stellar-ai"].user_endpoint_config == {"max_workers": 2 * width + 1}
        assert config.sites["perlmutter"].user_endpoint_config == {
            "max_workers_per_node": width,
            "blas_threads": 1,
        }


@pytest.mark.parametrize("name", ["STELLAR_AI_GLOBUS_ENDPOINT", "PERLMUTTER_GLOBUS_ENDPOINT"])
def test_demo_requires_explicit_endpoints(driver, monkeypatch, name):
    monkeypatch.delenv(name)
    for path in (BASIC, SCALED):
        monkeypatch.setenv("SPLASH_CONFIG", str(path))
        with pytest.raises(ValueError, match=name):
            validate_config(load_config(reload=True))
        with pytest.raises(ValueError, match="Missing endpoint"):
            driver.load_sites(path)


@pytest.mark.parametrize("breach", [False, True])
def test_scale_run_records_each_window_once(driver, monkeypatch, tmp_path, breach):
    window = {
        "reason": "limit" if breach else "window",
        "peak": {"procs": 2, "rss_gb": 0.1, "gc_cpu_s": 0.5},
        "own_cpu_s_end": 0.5,
    }
    executor = MagicMock()
    executor.__enter__.return_value = executor
    executor.submit.side_effect = [
        Mock(done=lambda: True, result=Mock(return_value=value)) for value in (window, {}, {}, {})
    ]
    monkeypatch.setitem(
        sys.modules, "globus_compute_sdk", SimpleNamespace(Executor=lambda **kw: executor)
    )
    serializer = SimpleNamespace(CombinedCode=object, ComputeSerializer=Mock())
    monkeypatch.setitem(sys.modules, "globus_compute_sdk.serialize", serializer)
    monkeypatch.setattr(driver, "DEMO", tmp_path)
    monkeypatch.setattr(sys, "argv", ["scale_run.py", str(SCALED), "2", "3", "trial"])
    proc = Mock(returncode=-15 if breach else 0)
    proc.poll.return_value = None if breach else 0
    start = Mock(return_value=proc)
    monkeypatch.setattr(driver.subprocess, "Popen", start)

    assert driver.main() == proc.returncode
    assert start.call_args.kwargs["cwd"] == DEMO.parents[1]
    assert start.call_args.args[0][:3] == [sys.executable, "-m", "src.main"]
    assert start.call_args.kwargs["env"]["SPLASH_LLM_PROVIDER"] == "mock"
    assert proc.terminate.called == breach
    report = json.loads((tmp_path / "runs/trial-usage.json").read_text())
    assert report["stellar_windows"] == [window]
    assert report["stellar_peak"]["windows"] == 1
    assert ("killed_by_watchdog" in report) == breach
    with pytest.raises(SystemExit, match="new TAG"):
        driver.main()

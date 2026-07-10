"""Globus runner pooling, dry-run, and result-size guardrails (Phase 1.5).

The Globus Compute runner must pool persistent stacks (warm MLP state across
cycles) instead of launching a fresh agent stack per flow, expose a dry-run
report that never launches agents, and oversized flow results must be
truncated (dropping detail keys, never outputs/provenance) before crossing
remote exchanges.
"""

import json

from src.flow_runner import (
    MAX_RESULT_BYTES,
    GlobusComputeAcademyFlowRunner,
    PooledAcademyFlowRunner,
    _enforce_result_size,
)

from tests.conftest import write_config


def test_globus_runner_is_pooled():
    assert issubclass(GlobusComputeAcademyFlowRunner, PooledAcademyFlowRunner)
    assert hasattr(GlobusComputeAcademyFlowRunner, "_ensure_pool")
    assert hasattr(GlobusComputeAcademyFlowRunner, "close")


def test_result_truncation_drops_execution_first():
    big = "x" * (MAX_RESULT_BYTES + 1000)
    result = {
        "status": "completed",
        "outputs": {"tbr": 1.2},
        "provenance": {"agents": []},
        "execution": {"blob": big},
        "stage_results": {"small": 1},
    }
    out = _enforce_result_size(result, verbose=False)
    assert "execution" not in out
    assert "stage_results" in out  # dropping execution was enough
    assert out["outputs"] == {"tbr": 1.2}
    assert out["provenance"] == {"agents": []}
    assert out["truncated"]["dropped"] == ["execution"]
    assert out["truncated"]["original_bytes"] > MAX_RESULT_BYTES


def test_result_truncation_noop_for_small_results():
    result = {"status": "completed", "outputs": {"tbr": 1.2}, "execution": {"a": 1}}
    out = _enforce_result_size(result, verbose=False)
    assert out is result  # untouched, same object
    assert "truncated" not in out


def test_result_truncation_drops_both_when_needed():
    big = "x" * (MAX_RESULT_BYTES + 1000)
    result = {
        "status": "completed",
        "outputs": {"tbr": 1.2},
        "execution": {"blob": big},
        "stage_results": {"blob": big},
    }
    out = _enforce_result_size(result, verbose=False)
    assert out["truncated"]["dropped"] == ["execution", "stage_results"]
    assert len(json.dumps(out, default=str)) <= MAX_RESULT_BYTES


async def test_dry_run_reports_placement_without_launch(clean_config, tmp_path, monkeypatch):
    """dry_run_report validates config, tabulates placement, probes sites —
    and never builds the agent pool."""
    cfg = tmp_path / "globus.yaml"
    write_config(
        cfg,
        """
execution:
  backend: globus_compute
  default_site: fakesite
exchange:
  type: cloud
agents:
  chemistry: fakesite
sites:
  fakesite:
    kind: globus_compute
    facility: TEST
    gpu_vendor: nvidia
    endpoint: 00000000-0000-0000-0000-000000000000
""",
    )

    import src.config as config_mod

    monkeypatch.setattr(
        config_mod,
        "check_site_availability",
        lambda timeout=30.0, verbose=True: {
            "fakesite": {"available": False, "error": "probe skipped in test"}
        },
    )

    runner = GlobusComputeAcademyFlowRunner(verbose=False)
    report = await runner.dry_run_report()

    assert report["status"] == "dry_run"
    assert report["exchange"] == "cloud"
    chem_row = next(r for r in report["placement"] if r["agent"] == "chemistry")
    assert chem_row["site"] == "fakesite"
    assert chem_row["gpu_vendor"] == "nvidia"
    assert report["sites"]["fakesite"]["available"] is False
    # The pool was never started.
    assert runner._stacks is None

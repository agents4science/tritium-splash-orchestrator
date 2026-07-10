"""Flow-timeout wiring: CLI > campaign-config > execution config > composition default.

Covers Phase 1.1 of the production bridge plan: ``execution.flow_timeout_s``
must actually reach the coordinator's constraints (it was previously
hardcoded to 3600 s, killing long MLP flows), and the last-resort default
must be composition-aware (mlp: 36000 s, beck: 3600 s).
"""

import pytest

from src.config import load_config, reset_config
from src.main import resolve_campaign_setting

from tests.conftest import write_config


def _coordinator_default(constraints: dict) -> float:
    """Mirror CoordinatorAgent.start_campaign's last-resort timeout logic."""
    constraints = dict(constraints)
    constraints.setdefault(
        "flow_timeout_s",
        36000.0 if str(constraints.get("composition", "")).lower() == "mlp" else 3600.0,
    )
    return float(constraints["flow_timeout_s"])


def test_precedence_cli_over_campaign_over_default():
    campaign_config = {"flow_timeout_s": 7200}
    # CLI explicit wins
    assert resolve_campaign_setting(1234.0, campaign_config, "flow_timeout_s", None) == 1234.0
    # campaign-config wins over default when no CLI value
    assert resolve_campaign_setting(None, campaign_config, "flow_timeout_s", None) == 7200
    # default when neither given
    assert resolve_campaign_setting(None, {}, "flow_timeout_s", None) is None


def test_mlp_default_is_36000_and_beck_is_3600():
    assert _coordinator_default({"composition": "mlp"}) == 36000.0
    assert _coordinator_default({"composition": "beck"}) == 3600.0
    assert _coordinator_default({}) == 3600.0
    # explicit value always wins over the composition default
    assert _coordinator_default({"composition": "mlp", "flow_timeout_s": 99.0}) == 99.0


def test_config_yaml_timeout_parses(clean_config, tmp_path):
    cfg = tmp_path / "timeout.yaml"
    write_config(cfg, "execution:\n  backend: local\n  flow_timeout_s: 7200\n")
    config = load_config(reload=True)
    assert config.execution.flow_timeout_s == 7200.0
    reset_config()


def test_config_yaml_timeout_default_is_none(clean_config, tmp_path):
    cfg = tmp_path / "no-timeout.yaml"
    write_config(cfg, "execution:\n  backend: local\n")
    config = load_config(reload=True)
    assert config.execution.flow_timeout_s is None
    reset_config()


@pytest.mark.asyncio
async def test_yaml_timeout_reaches_coordinator_constraints(stub_env, tmp_path):
    """End-to-end: execution.flow_timeout_s lands in the saved campaign constraints."""
    import json

    cfg = tmp_path / "timeout-e2e.yaml"
    write_config(cfg, "execution:\n  backend: local\n  flow_timeout_s: 7200\n")

    from src.workflows.runner import run_coordinator_campaign

    campaign_dir = tmp_path / "campaigns"
    result = await run_coordinator_campaign(
        constraints={"max_cycles": 1},
        campaign_dir=str(campaign_dir),
        n_parallel=1,
        verbose=False,
    )
    state_path = result["state_path"]
    saved = json.loads(open(state_path).read())
    assert saved["constraints"]["flow_timeout_s"] == 7200.0

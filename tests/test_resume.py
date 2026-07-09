"""--resume continues the SAME campaign (id, history, Pareto front, iteration).

Covers Phase 1.2 of the production bridge plan. Previously handle_resume
loaded the saved state and then started a brand-new empty campaign,
discarding all prior history.
"""

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from src.campaign import CampaignState


def _make_saved_campaign(tmp_path: Path, iterations: int = 2) -> Path:
    """Write a plausible paused campaign JSON with prior history."""
    campaign = CampaignState.create(
        objective="test tritium optimization",
        constraints={
            "max_cycles": iterations,
            "max_iterations": iterations,
            "preset": "default",
            "composition": "beck",
            "flow_timeout_s": 3600.0,
            "dft_accuracy_threshold": 0.95,
            "t2_yield_threshold": 0.85,
            "tbr_threshold": 1.05,
        },
    )
    campaign.multi_objective = {
        "description": "test",
        "aggregation": "weighted_sum",
        "objectives": [
            {"name": "tritium_production", "metric": "outputs.tbr", "direction": "maximize", "weight": 1.0}
        ],
    }
    campaign.search_space = {"li6_enrichment": [0.1, 0.9], "temperature_k": [750, 950]}
    for i in range(iterations):
        campaign.add_iteration(
            parameters={"li6_enrichment": 0.3 + 0.1 * i},
            composition_id=f"coordinator-cycle-{i + 1}",
            execution_id=f"exec-{i}",
            result={"outputs": {"tbr": 1.0 + 0.05 * i}},
            analysis={"decision": "continue"},
        )
    campaign.pareto_front = [
        {"scores": {"tritium_production": 1.05}, "parameters": {"li6_enrichment": 0.4}, "iteration": 2}
    ]
    campaign.mark_paused()
    return campaign.save(tmp_path)


def test_load_ignores_unknown_keys(tmp_path):
    path = _make_saved_campaign(tmp_path)
    data = json.loads(path.read_text())
    data["future_field_from_v2"] = {"x": 1}
    path.write_text(json.dumps(data))
    state = CampaignState.load(path)
    assert state.iteration == 2
    assert not hasattr(state, "future_field_from_v2") or "future_field_from_v2" not in asdict(state)


def test_load_old_json_without_new_fields(tmp_path):
    path = _make_saved_campaign(tmp_path)
    data = json.loads(path.read_text())
    for newer in ("search_space", "schema_version", "neutronics_provenance"):
        data.pop(newer, None)
    path.write_text(json.dumps(data))
    state = CampaignState.load(path)
    assert state.search_space is None
    assert state.schema_version == 1
    assert state.neutronics_provenance is None


def test_saved_campaign_carries_schema_version(tmp_path):
    path = _make_saved_campaign(tmp_path)
    data = json.loads(path.read_text())
    assert data["schema_version"] == 1
    assert data["search_space"]["li6_enrichment"] == [0.1, 0.9]


@pytest.mark.asyncio
async def test_resume_preserves_id_history_pareto(stub_env, tmp_path):
    """Resume with a raised max_cycles runs exactly one more cycle on the same campaign."""
    from src.workflows.runner import run_coordinator_campaign

    campaign_dir = tmp_path / "campaigns"
    campaign_dir.mkdir()
    state_path = _make_saved_campaign(campaign_dir)
    original = json.loads(state_path.read_text())

    result = await run_coordinator_campaign(
        constraints={"max_cycles": 3},
        campaign_dir=str(campaign_dir),
        n_parallel=1,
        verbose=False,
        resume_from=state_path,
    )

    assert result["campaign_id"] == original["id"]
    resumed = json.loads(Path(result["state_path"]).read_text())
    assert resumed["id"] == original["id"]
    assert resumed["iteration"] == 3
    assert len(resumed["history"]) == 3
    # The first two history entries are the originals, untouched.
    assert resumed["history"][0] == original["history"][0]
    assert resumed["history"][1] == original["history"][1]
    # Search space survived the round trip.
    assert resumed["search_space"] == original["search_space"]


@pytest.mark.asyncio
async def test_resume_without_new_cycles_is_noop(stub_env, tmp_path):
    """Resume without raising max_cycles has nothing to run and preserves history."""
    from src.workflows.runner import run_coordinator_campaign

    campaign_dir = tmp_path / "campaigns"
    campaign_dir.mkdir()
    state_path = _make_saved_campaign(campaign_dir)
    original = json.loads(state_path.read_text())

    result = await run_coordinator_campaign(
        campaign_dir=str(campaign_dir),
        n_parallel=1,
        verbose=False,
        resume_from=state_path,
    )

    resumed = json.loads(Path(result["state_path"]).read_text())
    assert resumed["id"] == original["id"]
    assert resumed["iteration"] == original["iteration"]
    assert resumed["history"] == original["history"]

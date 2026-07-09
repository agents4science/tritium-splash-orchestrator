"""Per-cycle history recording and campaign-config/CLI precedence."""

from src.agents.evaluator import EvaluatorAgent
from src.main import resolve_campaign_setting

OBJECTIVES = {
    "objectives": [
        {"name": "tbr", "metric": "outputs.tbr", "direction": "maximize", "weight": 1.0}
    ],
    "aggregation": "weighted_sum",
}


def _flow(flow_id: str, tbr: float, **params) -> dict:
    return {
        "status": "completed",
        "flow_id": flow_id,
        "parameters": {"li6_enrichment": 0.5, **params},
        "outputs": {"tbr": tbr},
    }


async def test_evaluator_returns_cycle_best_distinct_from_global_best(stub_env):
    """The campaign-wide best lives in best_result/state_patch; the cycle's
    own best is exposed separately so the coordinator can record what the
    cycle actually ran (regression: history duplicated prior cycles' flows)."""
    evaluator = EvaluatorAgent(verbose=False)

    history = [
        {
            "iteration": 1,
            "parameters": {"li6_enrichment": 0.7},
            "result": _flow("cycle1-champion", tbr=1.5, li6_enrichment=0.7),
        }
    ]
    new_results = [_flow("cycle2-a", tbr=1.1), _flow("cycle2-b", tbr=1.2)]

    evaluation = await evaluator.evaluate(
        new_results=new_results,
        campaign_history=history,
        objectives=OBJECTIVES,
        constraints={"max_cycles": 10},
        cycle_number=2,
    )

    # Global best is still the cycle-1 champion...
    assert evaluation["best_result"]["flow_id"] == "cycle1-champion"
    assert evaluation["state_patch"]["best_result"]["flow_id"] == "cycle1-champion"
    # ...but the cycle record must be this cycle's own best flow.
    assert evaluation["cycle_best_result"]["flow_id"] == "cycle2-b"
    assert evaluation["cycle_best_scores"]["tbr"] == 1.2


async def test_evaluator_cycle_best_when_cycle_beats_history(stub_env):
    evaluator = EvaluatorAgent(verbose=False)
    evaluation = await evaluator.evaluate(
        new_results=[_flow("cycle2-winner", tbr=2.0)],
        campaign_history=[
            {"iteration": 1, "parameters": {}, "result": _flow("cycle1", tbr=1.5)}
        ],
        objectives=OBJECTIVES,
        constraints={"max_cycles": 10},
        cycle_number=2,
    )
    assert evaluation["cycle_best_result"]["flow_id"] == "cycle2-winner"
    assert evaluation["best_result"]["flow_id"] == "cycle2-winner"


def test_resolve_campaign_setting_precedence():
    file_config = {"max_cycles": 6, "parallel": 2}

    # Explicit CLI value wins over the campaign-config file.
    assert resolve_campaign_setting(3, file_config, "max_cycles", 10) == 3
    # No CLI flag -> the scientist-submitted file value applies.
    assert resolve_campaign_setting(None, file_config, "max_cycles", 10) == 6
    # Neither -> built-in default.
    assert resolve_campaign_setting(None, {}, "max_cycles", 10) == 10
    # Falsy-but-explicit CLI values still win (e.g. -j 0 is "explicit").
    assert resolve_campaign_setting(0, file_config, "parallel", 1) == 0

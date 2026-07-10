"""SHIFT neutronics cross-check: adapter behavior + evaluator integration.

The adapter wraps the unmodified ORNL ``ShiftFlibeProcessor`` over the real
pre-generated SHIFT data shipped in ``neutronics-eval/``. These tests require
h5py + scipy (the ORNL deliverable's dependencies).
"""

import importlib.util
import sys
import types
from pathlib import Path

import pytest

pytest.importorskip("h5py")
pytest.importorskip("scipy")

from src.agents.evaluator import EvaluatorAgent
from src.neutronics_eval import (
    AXES_COVERED,
    IGNORED_PARAMETERS,
    NOMINAL_BE_AT_FRACTION,
    ShiftH5NeutronicsEval,
    create_neutronics_eval,
)

H5_PATH = "neutronics-eval/neutronics_isotopics.h5"

OBJECTIVES = {
    "objectives": [
        {"name": "tbr", "metric": "outputs.tbr", "direction": "maximize", "weight": 1.0}
    ],
    "aggregation": "weighted_sum",
}


def _raw_processor():
    """Load the ORNL processor directly to compute ground-truth values."""
    spec = importlib.util.spec_from_file_location(
        "sp_ref", "neutronics-eval/shift_processor.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.ShiftFlibeProcessor(H5_PATH)


def _flow(flow_id: str, tbr: float, **params) -> dict:
    return {
        "status": "completed",
        "flow_id": flow_id,
        "parameters": {"li6_enrichment": 0.5, **params},
        "outputs": {"tbr": tbr},
    }


# ---------------------------------------------------------------------------
# Adapter
# ---------------------------------------------------------------------------


def test_grid_node_matches_raw_table():
    """At a grid node the adapter reproduces the raw ORNL tritium ratio."""
    adapter = ShiftH5NeutronicsEval(H5_PATH)
    raw = _raw_processor()
    expected = round(float(raw.tritium_ratio_interp(0.5, 1.0)), 6)

    entry = adapter.evaluate_result(
        {"li6_enrichment": 0.5}, {"tbr": 1.4}  # be defaults to nominal 1.0
    )
    assert entry["shift_tritium_ratio"] == expected
    assert entry["predicted_tbr"] == 1.4
    assert entry["tbr_discrepancy"] == round(1.4 - expected, 6)
    assert entry["clamped"] is False
    assert entry["provenance"] == "shift-h5"


def test_midgrid_query_is_bounded_by_neighbors():
    adapter = ShiftH5NeutronicsEval(H5_PATH)
    raw = _raw_processor()
    tr = raw.tritium_ratio
    # li6 0.35 sits between axis nodes 0.2 (idx1) and 0.5 (idx2);
    # be 1.05 between 1.0 (idx1) and 1.1 (idx2).
    neighbors = [tr[1, 1], tr[1, 2], tr[2, 1], tr[2, 2]]

    entry = adapter.evaluate_result(
        {"li6_enrichment": 0.35, "be_density_multiplier": 1.05}, {"tbr": 1.3}
    )
    value = entry["shift_tritium_ratio"]
    assert min(neighbors) <= value <= max(neighbors)
    assert entry["clamped"] is False


def test_out_of_domain_clamps_instead_of_raising():
    """Raw scipy interpolator raises out of domain; the adapter clamps."""
    adapter = ShiftH5NeutronicsEval(H5_PATH)
    raw = _raw_processor()
    corner = round(float(raw.tritium_ratio_interp(0.07, 1.4)), 6)

    entry = adapter.evaluate_result(
        {"li6_enrichment": 0.05, "be_density_multiplier": 2.0}, {"tbr": 1.0}
    )
    assert entry["clamped"] is True
    assert len(entry["clamp_warnings"]) == 2
    assert entry["li6_used"] == 0.07
    assert entry["be_multiplier_used"] == 1.4
    # Clamped to the (0.07, 1.4) grid corner.
    assert entry["shift_tritium_ratio"] == corner


def test_be_multiplier_mapping_precedence():
    adapter = ShiftH5NeutronicsEval(H5_PATH)

    # 1. explicit be_density_multiplier wins
    e1 = adapter.evaluate_result(
        {"li6_enrichment": 0.5, "be_density_multiplier": 1.2, "be_at_fraction": 0.5},
        {"tbr": 1.0},
    )
    assert e1["be_multiplier_used"] == 1.2

    # 1b. legacy be_multiplier key also honored
    e1b = adapter.evaluate_result(
        {"li6_enrichment": 0.5, "be_multiplier": 1.1}, {"tbr": 1.0}
    )
    assert e1b["be_multiplier_used"] == 1.1

    # 2. be_at_fraction maps to ratio vs nominal FLiBe (1/7) -> 1.0
    e2 = adapter.evaluate_result(
        {"li6_enrichment": 0.5, "be_at_fraction": NOMINAL_BE_AT_FRACTION}, {"tbr": 1.0}
    )
    assert e2["be_multiplier_used"] == pytest.approx(1.0)

    # 3. nothing specified -> nominal 1.0
    e3 = adapter.evaluate_result({"li6_enrichment": 0.5}, {"tbr": 1.0})
    assert e3["be_multiplier_used"] == 1.0


def test_flux_profile_covers_all_cells():
    adapter = ShiftH5NeutronicsEval(H5_PATH)
    raw = _raw_processor()
    profile = adapter.flux_profile(0.5, 1.0)
    assert len(profile["positions_cm"]) == int(raw.num_cells)
    assert len(profile["flux"]) == int(raw.num_cells)
    # Flux is highest at the front of the blanket and falls off with depth.
    assert profile["flux"][0] > profile["flux"][-1]
    assert all(f > 0 for f in profile["flux"])


def test_missing_predicted_tbr_yields_none_discrepancy():
    adapter = ShiftH5NeutronicsEval(H5_PATH)
    entry = adapter.evaluate_result({"li6_enrichment": 0.5}, {})
    assert entry["predicted_tbr"] is None
    assert entry["tbr_discrepancy"] is None
    assert entry["shift_tritium_ratio"] > 0


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


def test_factory_returns_none_for_missing_path(clean_config):
    assert create_neutronics_eval(h5_path="/nonexistent/shift.h5", verbose=False) is None


def test_factory_returns_none_when_disabled_by_env(clean_config, monkeypatch):
    monkeypatch.setenv("SPLASH_NEUTRONICS_EVAL", "off")
    assert create_neutronics_eval(verbose=False) is None


def test_factory_returns_adapter_by_default(clean_config):
    adapter = create_neutronics_eval(verbose=False)
    assert isinstance(adapter, ShiftH5NeutronicsEval)
    assert Path(adapter.source).exists()


# ---------------------------------------------------------------------------
# Evaluator integration
# ---------------------------------------------------------------------------


async def test_evaluator_attaches_neutronics_block(stub_env):
    evaluator = EvaluatorAgent(verbose=False)
    results = [
        _flow("flow-a", tbr=1.1, li6_enrichment=0.5),
        _flow("flow-b", tbr=1.3, li6_enrichment=0.8),
    ]
    evaluation = await evaluator.evaluate(
        new_results=results,
        campaign_history=[],
        objectives=OBJECTIVES,
        constraints={"max_cycles": 10},
        cycle_number=1,
    )

    block = evaluation["neutronics_eval"]
    assert block["enabled"] is True
    assert block["provenance"] == "shift-h5"
    assert len(block["results"]) == 2
    assert {r["flow_id"] for r in block["results"]} == {"flow-a", "flow-b"}
    # The cycle-best flow carries an interpolated flux profile.
    assert block["best"]["flux_profile"]["flux"]

    # Every usable result also carries its own cross-check in all_scores.
    usable = [s for s in evaluation["all_scores"] if s["usable"]]
    assert usable and all("neutronics" in s for s in usable)
    assert all(s["neutronics"]["shift_tritium_ratio"] > 0 for s in usable)


async def test_neutronics_disabled_leaves_evaluation_unchanged(stub_env):
    """Regression guard: turning the cross-check off must not alter any existing
    evaluation output — only the informational neutronics_eval block differs."""
    results_on = [
        _flow("flow-a", tbr=1.1, li6_enrichment=0.5),
        _flow("flow-b", tbr=1.3, li6_enrichment=0.8),
    ]
    results_off = [
        _flow("flow-a", tbr=1.1, li6_enrichment=0.5),
        _flow("flow-b", tbr=1.3, li6_enrichment=0.8),
    ]
    kwargs = dict(
        campaign_history=[],
        objectives=OBJECTIVES,
        constraints={"max_cycles": 10},
        cycle_number=1,
    )

    on = await EvaluatorAgent(verbose=False).evaluate(new_results=results_on, **kwargs)
    off = await EvaluatorAgent(verbose=False, neutronics_eval=None).evaluate(
        new_results=results_off, **kwargs
    )

    assert on["neutronics_eval"]["enabled"] is True
    assert off["neutronics_eval"]["enabled"] is False

    for key in (
        "decision",
        "reason",
        "best_result",
        "best_parameters",
        "cycle_best_result",
        "cycle_best_parameters",
        "cycle_best_scores",
        "objective_scores",
        "pareto_front",
        "pareto_front_size",
        "weighted_score",
        "state_patch",
        "next_cycle_parameters",
    ):
        assert on[key] == off[key], f"{key} changed when neutronics toggled"

    # all_scores identical once the additive 'neutronics' key is stripped.
    def strip(scores):
        return [{k: v for k, v in s.items() if k != "neutronics"} for s in scores]

    assert strip(on["all_scores"]) == strip(off["all_scores"])

    # These flows carry no stage_results → no neutronics_provenance key.
    assert "neutronics_provenance" not in on
    assert "neutronics_provenance" not in on["state_patch"]


# ---------------------------------------------------------------------------
# Data adequacy: axis coverage, saturation, resolution cascade
# ---------------------------------------------------------------------------


def test_thickness_temperature_collapse_is_documented_behavior():
    """The ORNL eval table has no thickness/temperature axes: results that
    differ only in those parameters get the SAME tritium ratio. Known,
    flagged behavior (see the module docstring's third adaptation bullet)."""
    adapter = ShiftH5NeutronicsEval(H5_PATH)
    base = {"li6_enrichment": 0.5, "be_density_multiplier": 1.1}
    entries = [
        adapter.evaluate_result(
            {**base, "blanket_thickness_cm": thk, "temperature_k": temp},
            {"tbr": 1.2},
        )
        for thk, temp in ((30.0, 750.0), (50.0, 850.0), (70.0, 950.0))
    ]

    # The collapse: identical ratio across the thickness/temperature sweep.
    assert len({e["shift_tritium_ratio"] for e in entries}) == 1

    # ...and it is flagged on every result.
    for entry in entries:
        assert entry["axes_covered"] == list(AXES_COVERED)
        assert sorted(entry["ignored_parameters"]) == sorted(IGNORED_PARAMETERS)
        assert entry["saturated"] is False  # mid-grid query

    # Flags reflect only the parameters actually present in the query.
    no_extras = adapter.evaluate_result({"li6_enrichment": 0.5}, {"tbr": 1.2})
    assert no_extras["ignored_parameters"] == []


def test_al_be_fraction_saturates_at_grid_edge():
    """AL preset: be_at_fraction ∈ [0.10, 0.30] maps to be_mult ∈ [0.70, 2.10],
    which pins to the [0.9, 1.4] grid edges — no gradient information there."""
    adapter = ShiftH5NeutronicsEval(H5_PATH)

    high = adapter.evaluate_result(
        {"li6_enrichment": 0.5, "be_at_fraction": 0.30}, {"tbr": 1.2}
    )
    assert high["be_multiplier_used"] == 1.4
    assert high["clamped"] is True
    assert high["saturated"] is True

    low = adapter.evaluate_result(
        {"li6_enrichment": 0.5, "be_at_fraction": 0.10}, {"tbr": 1.2}
    )
    assert low["be_multiplier_used"] == 0.9
    assert low["saturated"] is True

    mid = adapter.evaluate_result(
        {"li6_enrichment": 0.35, "be_density_multiplier": 1.05}, {"tbr": 1.2}
    )
    assert mid["clamped"] is False
    assert mid["saturated"] is False


def test_ornl_interpolator_package_is_preferred(monkeypatch, tmp_path):
    """Simulation-path cascade: ORNL package > table file > synthetic stub."""
    from src.backends.shift_interp import (
        ShiftTable,
        SyntheticShiftTable,
        create_shift_interpolator,
    )

    table_path = Path(__file__).parent / "fixtures" / "shift_table_fixture.json"
    monkeypatch.setenv("SHIFT_TABLE_PATH", str(table_path))

    class _FakeInterpolator:
        def domain(self):
            return {}

        def interpolate(self, *args, **kwargs):
            return {}

    fake_pkg = types.ModuleType("shift_interpolator")
    fake_pkg.Interpolator = _FakeInterpolator
    monkeypatch.setitem(sys.modules, "shift_interpolator", fake_pkg)

    # 1. With the ORNL package importable it wins, even over a table file.
    assert isinstance(create_shift_interpolator(verbose=False), _FakeInterpolator)

    # 2. Without it, the cascade falls to the table file...
    monkeypatch.setitem(sys.modules, "shift_interpolator", None)  # ImportError
    resolved = create_shift_interpolator(verbose=False)
    assert type(resolved) is ShiftTable

    # 3. ...and finally to the loudly-marked synthetic stub.
    monkeypatch.setenv("SHIFT_TABLE_PATH", str(tmp_path / "missing.json"))
    assert isinstance(create_shift_interpolator(verbose=False), SyntheticShiftTable)


# ---------------------------------------------------------------------------
# Evaluator neutronics-provenance surfacing
# ---------------------------------------------------------------------------


def _flow_with_stage(flow_id: str, tbr: float, backend: str, **params) -> dict:
    flow = _flow(flow_id, tbr, **params)
    flow["stage_results"] = {
        "screening-neutronics": {
            "status": "completed",
            "outputs": {"tbr": tbr},
            "metrics": {"backend": backend},
        }
    }
    return flow


def test_neutronics_provenance_scan_classifies_backends():
    scan = EvaluatorAgent._neutronics_provenance_from_results
    assert scan([]) is None
    assert scan([_flow("f0", 1.0)]) is None  # no stage_results at all

    synthetic = scan([_flow_with_stage("f1", 1.1, "shift[synthetic-beck]")])
    assert synthetic == {"backends": ["shift[synthetic-beck]"], "synthetic": True}

    real = scan([_flow_with_stage("f2", 1.2, "shift[ornl-package]")])
    assert real == {"backends": ["shift[ornl-package]"], "synthetic": False}

    assert scan([_flow_with_stage("f3", 1.0, "surrogate")])["synthetic"] is True
    assert scan([_flow_with_stage("f4", 1.0, "openmc")])["synthetic"] is False


async def test_evaluator_surfaces_synthetic_neutronics_provenance(stub_env, capsys):
    evaluator = EvaluatorAgent(verbose=True)
    results = [
        _flow_with_stage("flow-a", 1.1, "shift[synthetic-beck]", li6_enrichment=0.5)
    ]
    evaluation = await evaluator.evaluate(
        new_results=results,
        campaign_history=[],
        objectives=OBJECTIVES,
        constraints={"max_cycles": 10},
        cycle_number=3,
    )

    prov = evaluation["neutronics_provenance"]
    assert prov == {"backends": ["shift[synthetic-beck]"], "synthetic": True}
    assert evaluation["state_patch"]["neutronics_provenance"] == prov

    out = capsys.readouterr().out
    assert "WARNING cycle 3" in out
    assert "SYNTHETIC" in out
    assert "NOT SHIFT transport data" in out

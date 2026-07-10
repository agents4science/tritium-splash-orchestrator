"""SHIFT interpolation: table math, domain clamping, backend integration."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from src.backends.base import TransportResult
from src.backends.shift_backend import SHIFTNeutronicsBackend
from src.backends.shift_interp import (
    ShiftInterpolatorProtocol,
    ShiftTable,
    SyntheticShiftTable,
    create_shift_interpolator,
)


@pytest.fixture(scope="module")
def table():
    return SyntheticShiftTable(seed=42)


def test_synthetic_table_satisfies_protocol(table):
    assert isinstance(table, ShiftInterpolatorProtocol)
    domain = table.domain()
    assert set(domain) == {"li6_enrichment", "thickness_cm", "temperature_k", "multipliers"}
    assert domain["multipliers"] == ["none", "Be", "Pb"]


def test_interpolation_reproduces_grid_nodes_exactly(table):
    """At grid nodes the trilinear weights collapse — values must match."""
    domain = table.domain()
    raw = table._table["values"]["none"]
    for i, li6 in enumerate(domain["li6_enrichment"]):
        for j, thickness in enumerate(domain["thickness_cm"]):
            for k, temp in enumerate(domain["temperature_k"]):
                result = table.interpolate(li6, thickness, temp)
                assert result["tbr"] == pytest.approx(raw["tbr"][i][j][k], abs=1e-6)
                assert result["clamped"] is False


def test_interpolation_between_nodes_is_bounded(table):
    """Linear interpolation along one axis stays between the node values."""
    domain = table.domain()
    li6_axis = domain["li6_enrichment"]
    thickness, temp = domain["thickness_cm"][2], domain["temperature_k"][2]
    for lo, hi in zip(li6_axis, li6_axis[1:]):
        mid = (lo + hi) / 2
        tbr_lo = table.interpolate(lo, thickness, temp)["tbr"]
        tbr_hi = table.interpolate(hi, thickness, temp)["tbr"]
        tbr_mid = table.interpolate(mid, thickness, temp)["tbr"]
        assert min(tbr_lo, tbr_hi) - 1e-6 <= tbr_mid <= max(tbr_lo, tbr_hi) + 1e-6


def test_out_of_domain_clamps_with_warning(table):
    """Tables interpolate, never extrapolate: clamp + flag."""
    domain = table.domain()
    result = table.interpolate(li6_enrichment=1.5, thickness_cm=10.0, temperature_k=850.0)
    assert result["clamped"] is True
    assert len(result["clamp_warnings"]) == 2  # li6 high, thickness low

    boundary = table.interpolate(
        domain["li6_enrichment"][-1], domain["thickness_cm"][0], 850.0
    )
    assert result["tbr"] == pytest.approx(boundary["tbr"], abs=1e-6)


def test_unknown_multiplier_falls_back_to_none(table):
    assert table.interpolate(0.5, 50.0, 850.0, multiplier="Xe")["multiplier"] == "none"
    assert table.interpolate(0.5, 50.0, 850.0, multiplier="Be")["multiplier"] == "Be"


def test_table_save_load_roundtrip(table, tmp_path):
    path = tmp_path / "shift-table.json"
    table.save(path)
    loaded = ShiftTable.load(path)
    assert loaded.provenance == "synthetic-beck"
    assert loaded.interpolate(0.42, 47.0, 880.0) == table.interpolate(0.42, 47.0, 880.0)


def test_create_interpolator_prefers_table_path(table, tmp_path, monkeypatch):
    path = tmp_path / "shift-table.json"
    table.save(path)
    monkeypatch.setenv("SHIFT_TABLE_PATH", str(path))
    interpolator = create_shift_interpolator(verbose=False)
    assert type(interpolator) is ShiftTable

    monkeypatch.setenv("SHIFT_TABLE_PATH", str(tmp_path / "missing.json"))
    assert isinstance(create_shift_interpolator(verbose=False), SyntheticShiftTable)


def test_backend_run_transport_returns_complete_result(table):
    backend = SHIFTNeutronicsBackend(interpolator=table)
    geometry = backend.create_geometry("cylindrical_blanket", 100.0, 55.0, "FLiBe")
    assert geometry["thickness_cm"] == 55.0

    result = backend.run_transport(
        geometry=geometry,
        source_energy_mev=14.1,
        particles=100_000,
        li6_enrichment=0.5,
        temperature_k=850.0,
        neutron_multiplier=None,
    )
    assert isinstance(result, TransportResult)
    assert result.tbr > 0
    assert result.tbr_uncertainty >= 0
    assert 0 <= result.heat_transport_efficiency <= 1
    assert 0 <= result.neutron_leakage <= 1
    assert result.li_density_g_cm3 > 0
    assert result.needs_multiplier == (result.tbr < 1.0)

    keff = backend.calculate_criticality(geometry, cycles=100, particles_per_cycle=1000)
    assert keff["k_effective"] < 1.0


def test_factory_selects_shift_backend(clean_config):
    from conftest import write_config
    from src.backends import get_backend

    write_config(
        clean_config,
        "backends:\n  neutronics:\n    type: shift\n    site: local\n",
    )
    backend = get_backend()
    assert isinstance(backend, SHIFTNeutronicsBackend)
    assert backend.name.startswith("shift")


# ---------------------------------------------------------------------------
# HDF5 tables + provenance (committed synthetic fixtures — NOT SHIFT data)
# ---------------------------------------------------------------------------

FIXTURE_DIR = Path(__file__).parent / "fixtures"
JSON_FIXTURE = FIXTURE_DIR / "shift_table_fixture.json"
H5_FIXTURE = FIXTURE_DIR / "shift_table_fixture.h5"


def test_fixture_generator_matches_committed_json():
    """Regenerating the fixture must reproduce the committed JSON exactly."""
    spec = importlib.util.spec_from_file_location(
        "make_shift_table_fixture", FIXTURE_DIR / "make_shift_table_fixture.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.build_table() == json.loads(JSON_FIXTURE.read_text())
    assert "synthetic" in module.build_table()["provenance"]


def test_h5_and_json_fixture_twins_are_equal():
    pytest.importorskip("h5py")
    json_table = ShiftTable.load(JSON_FIXTURE)
    h5_table = ShiftTable.load(H5_FIXTURE)

    assert h5_table.provenance == json_table.provenance
    assert h5_table.provenance == "synthetic-fixture (NOT SHIFT DATA)"
    assert h5_table.domain() == json_table.domain()
    for query in ((0.1, 30.0, 750.0), (0.5, 50.0, 850.0), (0.9, 70.0, 950.0)):
        for mult in (None, "Be"):
            assert h5_table.interpolate(*query, multiplier=mult) == json_table.interpolate(
                *query, multiplier=mult
            )


def test_h5_save_load_roundtrip_preserves_provenance(table, tmp_path):
    pytest.importorskip("h5py")
    path = tmp_path / "shift-table.h5"
    table.save(path)
    loaded = ShiftTable.load(path)
    assert loaded.provenance == "synthetic-beck"
    assert loaded.domain() == table.domain()
    assert loaded.interpolate(0.42, 47.0, 880.0) == table.interpolate(0.42, 47.0, 880.0)


def test_h5_without_h5py_raises_informative_error(monkeypatch, tmp_path):
    """Missing h5py must point at the [neutronics] extra, not crash cryptically."""
    monkeypatch.setitem(sys.modules, "h5py", None)  # forces ImportError on import
    with pytest.raises(ImportError, match=r"\[neutronics\]"):
        ShiftTable.load(tmp_path / "whatever.h5")


def test_is_available_reflects_data_reality(table):
    # Synthetic fallback: backend works but is NOT real SHIFT data.
    synthetic = SHIFTNeutronicsBackend(interpolator=table)
    assert synthetic.provenance == "synthetic-beck"
    assert synthetic.is_available() is False

    # A real table file counts as available.
    real = SHIFTNeutronicsBackend(
        interpolator=ShiftTable(
            {**table._table, "provenance": "shift/1.0 2026-07-01 flibe-cyl"}
        )
    )
    assert real.provenance == "shift/1.0 2026-07-01 flibe-cyl"
    assert real.is_available() is True

    # The ORNL interpolator package exposes no provenance attribute — treated
    # as real SHIFT data ("ornl-package").
    class _OrnlLike:
        def domain(self):
            return {}

        def interpolate(self, *args, **kwargs):
            return {}

    ornl = SHIFTNeutronicsBackend(interpolator=_OrnlLike())
    assert ornl.provenance == "ornl-package"
    assert ornl.is_available() is True


def test_factory_prints_table_provenance(monkeypatch, capsys):
    monkeypatch.setenv("SHIFT_TABLE_PATH", str(JSON_FIXTURE))
    interpolator = create_shift_interpolator(verbose=True)
    out = capsys.readouterr().out
    assert type(interpolator) is ShiftTable
    assert "provenance: synthetic-fixture (NOT SHIFT DATA)" in out
    # Synthetic provenance triggers the loud extra warning line.
    assert "NOT SHIFT transport data" in out

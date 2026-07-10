#!/usr/bin/env python3
"""Generate the committed quantum-features test fixtures (JSON + HDF5 twins).

SYNTHETIC DATA — NOT collaborator quantum results. Every value below comes
from a deterministic analytic formula chosen only to make interpolation tests
exact and monotonic; the provenance string says so loudly. Never use these
fixtures as physics.

Rerunnable: writes byte-identical files on every run (JSON is sorted+indented;
the HDF5 writer uses ``track_times=False``), so ``git status`` stays clean
after regeneration. The ``.h5`` twin is only written when h5py is importable.

Usage:
    python tests/fixtures/make_quantum_features_fixture.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

FIXTURE_DIR = Path(__file__).resolve().parent
JSON_PATH = FIXTURE_DIR / "quantum_features_fixture.json"
H5_PATH = FIXTURE_DIR / "quantum_features_fixture.h5"

PROVENANCE = "synthetic-fixture"

#: Fixture grid axes (temperature_k x be_at_fraction; 0.142857 ~ nominal 1/7).
TEMPERATURES = [800.0, 900.0]
BE_AT_FRACTIONS = [0.10, 0.142857, 0.30]

NOMINAL_BE = 1.0 / 7.0


# --- Deterministic analytic formulas (fixed; tests assert against these) ----

def t2(t: float, be: float) -> float:
    return 0.10 + 0.0002 * (t - 800.0) + 0.10 * be


def tf(t: float, be: float) -> float:
    return 0.65 - 0.0003 * (t - 800.0) - 0.20 * be


def t_plus(t: float, be: float) -> float:
    return 0.10


def t0(t: float, be: float) -> float:
    return 1.0 - t2(t, be) - tf(t, be) - t_plus(t, be)


def bond_tf(t: float, be: float) -> float:
    return -4.5 + 0.001 * (t - 800.0)


def bond_tli(t: float, be: float) -> float:
    return -1.2


def bond_tbe(t: float, be: float) -> float:
    return -2.1 - 0.5 * (be - NOMINAL_BE)


def bond_tt(t: float, be: float) -> float:
    return -4.5


def delta_correction(t: float, be: float) -> float:
    return -0.04 + 0.0001 * (t - 800.0) - 0.01 * (be - NOMINAL_BE)


def dft_accuracy(t: float, be: float) -> float:
    return 0.90 - 0.10 * be


def _grid(fn) -> list[list[float]]:
    """Evaluate a formula on the [temperature][be_at_fraction] grid, 6dp."""
    return [[round(fn(t, be), 6) for be in BE_AT_FRACTIONS] for t in TEMPERATURES]


def build_table() -> dict:
    """Quantum-features table (schema documented on QuantumFeaturesTable)."""
    return {
        "schema_version": 1,
        "axes": {
            "temperature_k": TEMPERATURES,
            "be_at_fraction": BE_AT_FRACTIONS,
        },
        "datasets": {
            "species_fractions": {
                "T2": _grid(t2),
                "TF": _grid(tf),
                "T+": _grid(t_plus),
                "T0": _grid(t0),
            },
            "binding_energies_ev": {
                "T-F": _grid(bond_tf),
                "T-Li": _grid(bond_tli),
                "T-Be": _grid(bond_tbe),
                "T-T": _grid(bond_tt),
            },
            "delta_correction_ev": _grid(delta_correction),
            "dft_accuracy": _grid(dft_accuracy),
        },
        "metadata": {
            "provenance": PROVENANCE,
            "delta_correction_convention": "mlp-delta",
            "delta_correction_method": "mp2",
        },
    }


def main() -> None:
    print(f"WARNING: writing SYNTHETIC fixture tables — provenance {PROVENANCE!r}")
    table = build_table()

    JSON_PATH.write_text(json.dumps(table, indent=2, sort_keys=True) + "\n")
    print(f"wrote {JSON_PATH}")

    try:
        from src.backends.quantum_features import _write_h5_features
        import h5py  # noqa: F401
    except ImportError as exc:
        print(f"h5py not importable ({exc}); skipping {H5_PATH}")
        return
    _write_h5_features(table, H5_PATH)
    print(f"wrote {H5_PATH}")


if __name__ == "__main__":
    main()

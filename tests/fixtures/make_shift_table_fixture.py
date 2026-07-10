#!/usr/bin/env python3
"""Generate the committed SHIFT-table test fixtures (JSON + HDF5 twins).

SYNTHETIC DATA — NOT SHIFT transport results. Every value below is a literal
hand-written number chosen only to make interpolation tests deterministic;
the provenance string says so loudly. Never use these fixtures as physics.

Rerunnable: writes byte-identical files on every run (JSON is sorted+indented;
the HDF5 writer uses ``track_times=False``), so ``git status`` stays clean
after regeneration. The ``.h5`` twin is only written when h5py is importable.

Usage:
    python tests/fixtures/make_shift_table_fixture.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

FIXTURE_DIR = Path(__file__).resolve().parent
JSON_PATH = FIXTURE_DIR / "shift_table_fixture.json"
H5_PATH = FIXTURE_DIR / "shift_table_fixture.h5"

PROVENANCE = "synthetic-fixture (NOT SHIFT DATA)"


def build_table() -> dict:
    """Literal 2x2x2 SHIFT-shaped table. Axes: li6 x thickness x temperature."""
    return {
        "axes": {
            "li6_enrichment": [0.1, 0.9],
            "thickness_cm": [30.0, 70.0],
            "temperature_k": [750.0, 950.0],
        },
        "multipliers": ["none", "Be"],
        "values": {
            "none": {
                # [li6][thickness][temperature]
                "tbr": [[[0.80, 0.82], [0.90, 0.92]], [[1.10, 1.12], [1.20, 1.22]]],
                "tbr_std": [
                    [[0.004, 0.004], [0.005, 0.005]],
                    [[0.006, 0.006], [0.007, 0.007]],
                ],
                "heat_deposition_frac": [
                    [[0.70, 0.71], [0.74, 0.75]],
                    [[0.78, 0.79], [0.82, 0.83]],
                ],
                "neutron_leakage": [
                    [[0.20, 0.19], [0.14, 0.13]],
                    [[0.10, 0.09], [0.06, 0.05]],
                ],
            },
            "Be": {
                "tbr": [[[0.95, 0.97], [1.05, 1.07]], [[1.25, 1.27], [1.35, 1.37]]],
                "tbr_std": [
                    [[0.004, 0.004], [0.005, 0.005]],
                    [[0.006, 0.006], [0.007, 0.007]],
                ],
                "heat_deposition_frac": [
                    [[0.72, 0.73], [0.76, 0.77]],
                    [[0.80, 0.81], [0.84, 0.85]],
                ],
                "neutron_leakage": [
                    [[0.16, 0.15], [0.11, 0.10]],
                    [[0.08, 0.07], [0.05, 0.04]],
                ],
            },
        },
        "flux_profile": {
            "none": [1.0e14, 6.0e13, 3.0e13, 1.5e13],
            "Be": [1.2e14, 7.0e13, 3.5e13, 1.8e13],
        },
        "provenance": PROVENANCE,
        "schema_version": 1,
    }


def main() -> None:
    print(f"WARNING: writing SYNTHETIC fixture tables — provenance {PROVENANCE!r}")
    table = build_table()

    JSON_PATH.write_text(json.dumps(table, indent=2, sort_keys=True) + "\n")
    print(f"wrote {JSON_PATH}")

    try:
        from src.backends.shift_interp import _write_h5_table
        import h5py  # noqa: F401
    except ImportError as exc:
        print(f"h5py not importable ({exc}); skipping {H5_PATH}")
        return
    _write_h5_table(table, H5_PATH)
    print(f"wrote {H5_PATH}")


if __name__ == "__main__":
    main()

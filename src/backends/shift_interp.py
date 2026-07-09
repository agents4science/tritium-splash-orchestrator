"""SHIFT table interpolation for neutronics.

SHIFT itself is export-controlled; ORNL provide a Python interpolator over
pre-generated SHIFT tables. This module defines:

- :class:`ShiftInterpolatorProtocol` — the interface the ORNL adapter must
  satisfy (and that we implement locally over table files)
- :class:`ShiftTable` — pure-python trilinear interpolation over a JSON grid
  (axes: li6_enrichment × thickness_cm × temperature_k, one slice per
  neutron multiplier)
- :class:`SyntheticShiftTable` — FALLBACK STUB grid generated from
  BeckPhysicsModel, persisted as an artifact and loudly marked

Resolution order in the neutronics backend factory:
    ORNL interpolator package → SHIFT_TABLE_PATH table file → synthetic stub

Tables are *interpolated, never extrapolated*: out-of-domain queries are
clamped to the grid boundary and a warning is recorded in the result.
"""

from __future__ import annotations

import bisect
import json
import os
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class ShiftInterpolatorProtocol(Protocol):
    """Interface for SHIFT table interpolators (incl. the ORNL package)."""

    def domain(self) -> dict[str, Any]:
        """Return grid axes: {li6_enrichment: [...], thickness_cm: [...],
        temperature_k: [...], multipliers: [...]}."""
        ...

    def interpolate(
        self,
        li6_enrichment: float,
        thickness_cm: float,
        temperature_k: float,
        multiplier: str | None = None,
    ) -> dict[str, Any]:
        """Interpolate tallies at a query point.

        Returns:
            {tbr, tbr_std, heat_deposition_frac, neutron_leakage,
             flux_profile, clamped: bool, clamp_warnings: [...]}
        """
        ...


class ShiftTable:
    """Trilinear interpolation over a JSON SHIFT table.

    Table file schema::

        {
            "axes": {
                "li6_enrichment": [...sorted...],
                "thickness_cm": [...],
                "temperature_k": [...]
            },
            "multipliers": ["none", "Be", "Pb"],
            "values": {
                "<multiplier>": {
                    "tbr": [[[...]]],            # [li6][thickness][temp]
                    "tbr_std": [[[...]]],
                    "heat_deposition_frac": [[[...]]],
                    "neutron_leakage": [[[...]]]
                }
            },
            "flux_profile": {"<multiplier>": [...]},   # optional
            "provenance": "shift/<version> or synthetic"
        }
    """

    def __init__(self, table: dict[str, Any]):
        self._table = table
        self._axes = {name: list(values) for name, values in table["axes"].items()}
        for name, values in self._axes.items():
            if sorted(values) != values:
                raise ValueError(f"SHIFT table axis {name!r} is not sorted")

    @classmethod
    def load(cls, path: str | Path) -> ShiftTable:
        with open(path) as f:
            return cls(json.load(f))

    def save(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            json.dump(self._table, f)

    @property
    def provenance(self) -> str:
        return self._table.get("provenance", "unknown")

    def domain(self) -> dict[str, Any]:
        return {
            **{name: list(values) for name, values in self._axes.items()},
            "multipliers": list(self._table["multipliers"]),
        }

    def interpolate(
        self,
        li6_enrichment: float,
        thickness_cm: float,
        temperature_k: float,
        multiplier: str | None = None,
    ) -> dict[str, Any]:
        mult_key = multiplier or "none"
        if mult_key not in self._table["values"]:
            mult_key = "none"

        query = {
            "li6_enrichment": li6_enrichment,
            "thickness_cm": thickness_cm,
            "temperature_k": temperature_k,
        }
        clamp_warnings = []
        coords = {}
        for axis, value in query.items():
            grid = self._axes[axis]
            clamped = min(max(value, grid[0]), grid[-1])
            if clamped != value:
                clamp_warnings.append(
                    f"{axis}={value} outside table domain [{grid[0]}, {grid[-1]}]; clamped"
                )
            coords[axis] = clamped

        slices = self._table["values"][mult_key]
        result: dict[str, Any] = {
            tally: round(self._trilinear(slices[tally], coords), 6)
            for tally in ("tbr", "tbr_std", "heat_deposition_frac", "neutron_leakage")
        }
        result["flux_profile"] = self._table.get("flux_profile", {}).get(mult_key)
        result["clamped"] = bool(clamp_warnings)
        result["clamp_warnings"] = clamp_warnings
        result["multiplier"] = mult_key
        result["provenance"] = self.provenance
        return result

    def _trilinear(self, grid: list, coords: dict[str, float]) -> float:
        (i0, i1, wi) = _bracket(self._axes["li6_enrichment"], coords["li6_enrichment"])
        (j0, j1, wj) = _bracket(self._axes["thickness_cm"], coords["thickness_cm"])
        (k0, k1, wk) = _bracket(self._axes["temperature_k"], coords["temperature_k"])

        def at(i: int, j: int, k: int) -> float:
            return float(grid[i][j][k])

        c00 = at(i0, j0, k0) * (1 - wi) + at(i1, j0, k0) * wi
        c01 = at(i0, j0, k1) * (1 - wi) + at(i1, j0, k1) * wi
        c10 = at(i0, j1, k0) * (1 - wi) + at(i1, j1, k0) * wi
        c11 = at(i0, j1, k1) * (1 - wi) + at(i1, j1, k1) * wi
        c0 = c00 * (1 - wj) + c10 * wj
        c1 = c01 * (1 - wj) + c11 * wj
        return c0 * (1 - wk) + c1 * wk


def _bracket(grid: list[float], value: float) -> tuple[int, int, float]:
    """Find bounding indices and interpolation weight for a clamped value."""
    if value <= grid[0]:
        return 0, 0, 0.0
    if value >= grid[-1]:
        return len(grid) - 1, len(grid) - 1, 0.0
    hi = bisect.bisect_right(grid, value)
    lo = hi - 1
    weight = (value - grid[lo]) / (grid[hi] - grid[lo])
    return lo, hi, weight


class SyntheticShiftTable(ShiftTable):
    """FALLBACK STUB: SHIFT-shaped table generated from BeckPhysicsModel.

    Used only until the ORNL interpolator package or a real SHIFT table
    (SHIFT_TABLE_PATH) is available. Every interpolation result carries
    ``provenance: 'synthetic-beck'``.
    """

    DEFAULT_AXES = {
        "li6_enrichment": [0.075, 0.2, 0.35, 0.5, 0.7, 0.9, 1.0],
        "thickness_cm": [20.0, 35.0, 50.0, 65.0, 80.0],
        "temperature_k": [700.0, 775.0, 850.0, 925.0, 1000.0],
    }
    MULTIPLIERS = ["none", "Be", "Pb"]

    def __init__(self, seed: int | None = 42, axes: dict | None = None):
        from ..physics_model import BeckPhysicsModel

        print("[Backend] SHIFT table: synthetic-beck (FALLBACK STUB — not SHIFT data)")
        model = BeckPhysicsModel(seed=seed)
        axes = axes or self.DEFAULT_AXES
        values: dict[str, dict[str, list]] = {}
        flux_profiles: dict[str, list] = {}
        for mult in self.MULTIPLIERS:
            mult_arg = None if mult == "none" else mult
            tallies = {t: [] for t in ("tbr", "tbr_std", "heat_deposition_frac", "neutron_leakage")}
            for li6 in axes["li6_enrichment"]:
                planes = {t: [] for t in tallies}
                for thickness in axes["thickness_cm"]:
                    rows = {t: [] for t in tallies}
                    for temp in axes["temperature_k"]:
                        screening = model.screening(
                            li6_enrichment=li6,
                            temperature_k=temp,
                            blanket_thickness_cm=thickness,
                            neutron_multiplier=mult_arg,
                        )
                        rows["tbr"].append(screening.tbr)
                        rows["tbr_std"].append(screening.tbr_uncertainty)
                        rows["heat_deposition_frac"].append(screening.heat_transport_efficiency)
                        rows["neutron_leakage"].append(screening.neutron_leakage)
                        flux_profiles.setdefault(mult, screening.neutron_flux_profile)
                    for tally in tallies:
                        rows[tally] = [round(v, 6) for v in rows[tally]]
                        planes[tally].append(rows[tally])
                for tally in tallies:
                    tallies[tally].append(planes[tally])
            values[mult] = tallies

        super().__init__(
            {
                "axes": axes,
                "multipliers": self.MULTIPLIERS,
                "values": values,
                "flux_profile": flux_profiles,
                "provenance": "synthetic-beck",
            }
        )


def create_shift_interpolator(
    table_path: str | None = None,
    verbose: bool = True,
) -> ShiftInterpolatorProtocol:
    """Resolve a SHIFT interpolator.

    Resolution order:
    1. ORNL interpolator package (``shift_interpolator``), when installed
    2. Table file from ``table_path`` or the SHIFT_TABLE_PATH env var
    3. SyntheticShiftTable fallback stub (loudly marked)
    """
    try:
        import shift_interpolator  # type: ignore[import-not-found]

        if verbose:
            print("[Backend] SHIFT: ORNL interpolator package")
        return shift_interpolator.Interpolator()
    except ImportError:
        pass

    path = table_path or os.environ.get("SHIFT_TABLE_PATH")
    if path and Path(path).exists():
        if verbose:
            print(f"[Backend] SHIFT: table file {path}")
        return ShiftTable.load(path)
    if path and verbose:
        print(f"[Backend] WARNING: SHIFT_TABLE_PATH={path} not found, using synthetic table")

    return SyntheticShiftTable()

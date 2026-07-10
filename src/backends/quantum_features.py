"""Precomputed quantum-features table interface (schema-only + fixture).

The Quantum Computing Working Group will deliver high-accuracy molecular
features for the FLiBe tritium system — species fractions, binding energies,
delta corrections, and DFT-accuracy estimates — gridded on temperature and
composition. This module defines the interface, file schemas, and factory for
that delivery. **No production data ships with the repo**: until collaborators
deliver a table, :func:`create_quantum_features_store` returns ``None`` (see
``Docs/data-requests/quantum-features-request.md``). The committed test
fixture (``tests/fixtures/quantum_features_fixture.*``) carries provenance
``synthetic-fixture`` and is never served in production.

The "t2 ratios" ask is the molecular T₂ species fraction (tritium leaving the
salt as T₂ vs TF/T⁺/T⁰) — not a CC amplitude diagnostic.

Data contract
-------------

Axes: ``temperature_k`` × ``be_at_fraction`` (canonical composition key;
nominal Li₂BeF₄ = 1/7 — matches ``neutronics_eval.NOMINAL_BE_AT_FRACTION``;
``be_concentration`` is a different quantity — the bridge helper
:func:`be_at_fraction_from_parameters` maps campaign parameters here), plus an
optional third axis ``li6_enrichment``. Datasets (any subset allowed; missing
datasets are reported as ``None``):

- ``species_fractions`` {T2, TF, T+, T0} — dimensionless, sum ≈ 1;
  **T2 is the requested ratio**.
- ``binding_energies_ev`` {T-F, T-Li, T-Be, T-T} — eV, convention
  ``negative-bound`` (Beck baseline T-F ≈ −4.5).
- ``delta_correction_ev`` — MUST carry metadata tags
  ``delta_correction_convention ∈ {beck-tf-weakening (+~1.09 eV added to T-F),
  mlp-delta (−~0.04 eV MP2-vs-DFT label)}`` and
  ``delta_correction_method ∈ {mp2, ccsd, ccsd(t), experiment}`` — the repo
  has BOTH sign conventions; consumers check the tag.
- ``dft_accuracy`` — 0–1.
- ``provenance`` (metadata) — REQUIRED: the constructor raises without it;
  synthetic tables must contain the substring ``synthetic``.

JSON table file schema::

    {
        "schema_version": 1,
        "axes": {
            "temperature_k": [...sorted...],
            "be_at_fraction": [...sorted...],
            "li6_enrichment": [...optional third axis...]
        },
        "datasets": {
            "species_fractions": {
                "T2": [[...]], "TF": [[...]], "T+": [[...]], "T0": [[...]]
            },
            "binding_energies_ev": {
                "T-F": [[...]], "T-Li": [[...]], "T-Be": [[...]], "T-T": [[...]]
            },
            "delta_correction_ev": [[...]],
            "dft_accuracy": [[...]]
        },
        "metadata": {
            "provenance": "<code/version date> (REQUIRED)",
            "delta_correction_convention": "mlp-delta | beck-tf-weakening",
            "delta_correction_method": "mp2 | ccsd | ccsd(t) | experiment"
        }
    }

Array nesting order = axes declaration order (``[temperature][be]`` for two
axes, ``[temperature][be][li6]`` for three).

HDF5 layout (mirrors the JSON schema)::

    root attrs:
        schema_version                 int  (currently 1)
        provenance                     str  (REQUIRED)
        delta_correction_convention    str  (with delta_correction_ev)
        delta_correction_method        str  (with delta_correction_ev)
        <any other metadata key>       str
    /axes/temperature_k                float64 [n_tmp]   (sorted ascending)
    /axes/be_at_fraction               float64 [n_be]
    /axes/li6_enrichment               float64 [n_li6]   (optional)
    /datasets/species_fractions/<sp>   float64 [n_tmp, n_be(, n_li6)]
    /datasets/binding_energies_ev/<bd> float64 [n_tmp, n_be(, n_li6)]
    /datasets/delta_correction_ev      float64 [n_tmp, n_be(, n_li6)]
    /datasets/dft_accuracy             float64 [n_tmp, n_be(, n_li6)]

Tables are *interpolated, never extrapolated*: out-of-domain queries are
clamped to the grid boundary and a warning is recorded in the result.

Future consumers (documented, not wired)
----------------------------------------

The store is reachable today via the QuantumAgent actions ``query_features``
and ``get_t2_ratio``, and optionally serves ``compute_delta_corrections`` when
``workflow.prefer_precomputed_delta`` is enabled. An optional
``quantum-features-lookup`` composition step (a pure table lookup inside the
inner loop) is a documented future extension — no composition requires it
today. ChemistryAgent is deliberately NOT wired to the store
(single-provenance principle); it is a documented future consumer.
"""

from __future__ import annotations

import itertools
import json
import os
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .shift_interp import _bracket

#: Nominal beryllium atom fraction in FLiBe (Li2BeF4: 2 Li + 1 Be + 4 F).
#: Matches ``src.neutronics_eval.NOMINAL_BE_AT_FRACTION``.
NOMINAL_BE_AT_FRACTION = 1.0 / 7.0

#: Default lithium-6 enrichment (natural-abundance-adjacent campaign floor)
#: applied when a 3-axis table is queried without ``li6_enrichment``.
DEFAULT_LI6_ENRICHMENT = 0.075

#: Axes in canonical declaration (= array nesting) order.
_AXIS_ORDER = ("temperature_k", "be_at_fraction", "li6_enrichment")

#: Grouped datasets: {dataset name: canonical member keys (informational)}.
_GROUPED_DATASETS = {
    "species_fractions": ("T2", "TF", "T+", "T0"),
    "binding_energies_ev": ("T-F", "T-Li", "T-Be", "T-T"),
}

#: Scalar (single-grid) datasets.
_SCALAR_DATASETS = ("delta_correction_ev", "dft_accuracy")


def be_at_fraction_from_parameters(parameters: dict | None) -> float:
    """Bridge campaign parameters to the canonical ``be_at_fraction`` key.

    First match wins:

    1. explicit ``be_at_fraction`` parameter
    2. ``be_density_multiplier`` / ``be_multiplier`` → multiplier × nominal
       FLiBe Be at-fraction (1/7)
    3. otherwise nominal, ``1/7``
    """
    parameters = parameters or {}
    if parameters.get("be_at_fraction") is not None:
        return float(parameters["be_at_fraction"])
    for key in ("be_density_multiplier", "be_multiplier"):
        if parameters.get(key) is not None:
            return float(parameters[key]) * NOMINAL_BE_AT_FRACTION
    return NOMINAL_BE_AT_FRACTION


@runtime_checkable
class QuantumFeaturesProtocol(Protocol):
    """Interface for quantum-features stores (incl. future collaborator code)."""

    def domain(self) -> dict[str, Any]:
        """Return grid axes: {temperature_k: [...], be_at_fraction: [...],
        li6_enrichment: [... when present], datasets: [...]}."""
        ...

    def query(
        self,
        temperature_k: float,
        be_at_fraction: float | None = None,
        li6_enrichment: float | None = None,
        species: list[str] | None = None,
    ) -> dict[str, Any]:
        """Interpolate features at a query point.

        Flat dict, NEVER raises: out-of-domain queries are clamped and
        flagged; internal errors return ``{"available": False, "error": …}``.
        """
        ...


class QuantumFeaturesTable:
    """Multilinear interpolation over a JSON or HDF5 quantum-features table.

    ``load``/``save`` dispatch on file suffix: ``.h5``/``.hdf5`` use the HDF5
    layout in the module docstring (requires h5py); any other suffix uses the
    JSON schema. Interpolation is pure python over 2–3 axes (no numpy);
    values are rounded to 6 decimal places like :class:`ShiftTable`.
    """

    def __init__(self, table: dict[str, Any]):
        self._table = table
        axes_in = table.get("axes", {}) or {}
        for required in ("temperature_k", "be_at_fraction"):
            if required not in axes_in:
                raise ValueError(
                    f"quantum-features table is missing required axis {required!r}"
                )
        unknown = set(axes_in) - set(_AXIS_ORDER)
        if unknown:
            raise ValueError(
                f"quantum-features table has unknown axes {sorted(unknown)}; "
                f"expected a subset of {list(_AXIS_ORDER)}"
            )
        self._axis_names = [name for name in _AXIS_ORDER if name in axes_in]
        self._axes = {
            name: [float(v) for v in axes_in[name]] for name in self._axis_names
        }
        for name, values in self._axes.items():
            if sorted(values) != values:
                raise ValueError(f"quantum-features table axis {name!r} is not sorted")

        metadata = table.get("metadata", {}) or {}
        if not metadata.get("provenance"):
            raise ValueError(
                "quantum-features table metadata must include 'provenance' "
                "(e.g. '<code>/<version> <date>'; synthetic tables must "
                "contain the substring 'synthetic')"
            )
        self._metadata = metadata

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    @classmethod
    def load(cls, path: str | Path) -> "QuantumFeaturesTable":
        path = Path(path)
        if path.suffix.lower() in {".h5", ".hdf5"}:
            return cls(_read_h5_features(path))
        with open(path) as f:
            return cls(json.load(f))

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix.lower() in {".h5", ".hdf5"}:
            _write_h5_features(self._table, path)
            return
        with open(path, "w") as f:
            json.dump(self._table, f)

    # ------------------------------------------------------------------
    # Protocol surface
    # ------------------------------------------------------------------

    @property
    def provenance(self) -> str:
        return str(self._metadata.get("provenance", "unknown"))

    @property
    def metadata(self) -> dict[str, Any]:
        return dict(self._metadata)

    def domain(self) -> dict[str, Any]:
        datasets = self._table.get("datasets", {}) or {}
        return {
            **{name: list(values) for name, values in self._axes.items()},
            "datasets": sorted(datasets),
        }

    def query(
        self,
        temperature_k: float,
        be_at_fraction: float | None = None,
        li6_enrichment: float | None = None,
        species: list[str] | None = None,
    ) -> dict[str, Any]:
        """Interpolate all available datasets at a query point (never raises)."""
        try:
            return self._query(temperature_k, be_at_fraction, li6_enrichment, species)
        except Exception as exc:  # noqa: BLE001 — protocol: never raise
            return {"available": False, "error": f"{type(exc).__name__}: {exc}"}

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _query(
        self,
        temperature_k: float,
        be_at_fraction: float | None,
        li6_enrichment: float | None,
        species: list[str] | None,
    ) -> dict[str, Any]:
        defaults_used: dict[str, float] = {}
        notes: list[str] = []

        if be_at_fraction is None:
            be_at_fraction = NOMINAL_BE_AT_FRACTION
            defaults_used["be_at_fraction"] = round(NOMINAL_BE_AT_FRACTION, 6)

        query = {
            "temperature_k": float(temperature_k),
            "be_at_fraction": float(be_at_fraction),
        }
        if "li6_enrichment" in self._axes:
            if li6_enrichment is None:
                li6_enrichment = DEFAULT_LI6_ENRICHMENT
                defaults_used["li6_enrichment"] = DEFAULT_LI6_ENRICHMENT
            query["li6_enrichment"] = float(li6_enrichment)
        elif li6_enrichment is not None:
            notes.append(
                f"li6_enrichment={li6_enrichment} ignored: table has no "
                "li6_enrichment axis"
            )

        clamp_warnings: list[str] = []
        coords: dict[str, float] = {}
        for axis in self._axis_names:
            value = query[axis]
            grid = self._axes[axis]
            clamped = min(max(value, grid[0]), grid[-1])
            if clamped != value:
                clamp_warnings.append(
                    f"{axis}={value} outside table domain "
                    f"[{grid[0]}, {grid[-1]}]; clamped"
                )
            coords[axis] = clamped

        brackets = [_bracket(self._axes[axis], coords[axis]) for axis in self._axis_names]

        datasets = self._table.get("datasets", {}) or {}

        def interp(grid: list) -> float:
            """Multilinear interpolation over the bracketed corners."""
            total = 0.0
            corner_axes = (((lo, 1.0 - w), (hi, w)) for lo, hi, w in brackets)
            for corner in itertools.product(*corner_axes):
                weight = 1.0
                value: Any = grid
                for index, axis_weight in corner:
                    weight *= axis_weight
                    value = value[index]
                if weight:
                    total += weight * float(value)
            return round(total, 6)

        species_fractions: dict[str, float] | None = None
        if "species_fractions" in datasets:
            species_fractions = {
                name: interp(grid)
                for name, grid in datasets["species_fractions"].items()
            }
        t2_fraction = (
            species_fractions.get("T2") if species_fractions is not None else None
        )

        binding_energies: dict[str, float] | None = None
        if "binding_energies_ev" in datasets:
            binding_energies = {
                name: interp(grid)
                for name, grid in datasets["binding_energies_ev"].items()
            }

        delta_correction = (
            interp(datasets["delta_correction_ev"])
            if "delta_correction_ev" in datasets
            else None
        )
        dft_accuracy = (
            interp(datasets["dft_accuracy"]) if "dft_accuracy" in datasets else None
        )

        species_out = species_fractions
        if species is not None and species_fractions is not None:
            requested = [species] if isinstance(species, str) else list(species)
            species_out = {
                name: value
                for name, value in species_fractions.items()
                if name in requested
            }

        return {
            "available": True,
            "species_fractions": species_out,
            "t2_fraction": t2_fraction,
            "binding_energies_ev": binding_energies,
            "delta_correction_ev": delta_correction,
            "delta_correction_convention": (
                self._metadata.get("delta_correction_convention")
                if delta_correction is not None
                else None
            ),
            "delta_correction_method": (
                self._metadata.get("delta_correction_method")
                if delta_correction is not None
                else None
            ),
            "dft_accuracy": dft_accuracy,
            "temperature_k_used": round(coords["temperature_k"], 6),
            "be_at_fraction_used": round(coords["be_at_fraction"], 6),
            "li6_enrichment_used": (
                round(coords["li6_enrichment"], 6)
                if "li6_enrichment" in coords
                else None
            ),
            "clamped": bool(clamp_warnings),
            "clamp_warnings": clamp_warnings + notes,
            "defaults_used": defaults_used,
            "provenance": self.provenance,
        }


# ---------------------------------------------------------------------------
# HDF5 twins (layout documented in the module docstring)
# ---------------------------------------------------------------------------


def _import_h5py():
    """Import h5py lazily with an actionable error message."""
    try:
        import h5py
    except ImportError as exc:
        raise ImportError(
            "h5py is required to read/write .h5/.hdf5 quantum-features tables; "
            "install it with: pip install -e '.[neutronics]'"
        ) from exc
    return h5py


def _read_h5_features(path: str | Path) -> dict[str, Any]:
    """Read an HDF5 quantum-features table into the JSON-schema dict."""
    h5py = _import_h5py()

    def _as_str(value: Any) -> str:
        return value.decode() if isinstance(value, bytes) else str(value)

    with h5py.File(path, "r") as f:
        metadata = {
            key: _as_str(f.attrs[key]) for key in f.attrs if key != "schema_version"
        }
        table: dict[str, Any] = {
            "schema_version": int(f.attrs.get("schema_version", 1)),
            "axes": {
                _as_str(axis): [float(v) for v in f["axes"][axis][()]]
                for axis in f["axes"]
            },
            "datasets": {},
            "metadata": metadata,
        }
        groups = f.get("datasets", {})
        for name in groups:
            node = groups[name]
            if hasattr(node, "keys"):  # grouped dataset (per-species grids)
                table["datasets"][_as_str(name)] = {
                    _as_str(member): node[member][()].tolist() for member in node
                }
            else:  # scalar dataset (single grid)
                table["datasets"][_as_str(name)] = node[()].tolist()
    return table


def _write_h5_features(table: dict[str, Any], path: str | Path) -> None:
    """Write an HDF5 quantum-features table.

    ``track_times=False`` keeps files byte-deterministic for fixtures.
    """
    h5py = _import_h5py()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    axes_in = table.get("axes", {}) or {}
    with h5py.File(path, "w") as f:
        f.attrs["schema_version"] = int(table.get("schema_version", 1))
        for key, value in (table.get("metadata", {}) or {}).items():
            f.attrs[key] = str(value)
        axes = f.create_group("axes")
        for axis in _AXIS_ORDER:
            if axis in axes_in:
                axes.create_dataset(
                    axis,
                    data=[float(v) for v in axes_in[axis]],
                    dtype="float64",
                    track_times=False,
                )
        datasets = f.create_group("datasets")
        for name, payload in (table.get("datasets", {}) or {}).items():
            if isinstance(payload, dict):  # grouped dataset
                group = datasets.create_group(str(name))
                for member, grid in payload.items():
                    group.create_dataset(
                        str(member), data=grid, dtype="float64", track_times=False
                    )
            else:
                datasets.create_dataset(
                    str(name), data=payload, dtype="float64", track_times=False
                )


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


def create_quantum_features_store(
    path: str | None = None,
    verbose: bool = True,
) -> QuantumFeaturesTable | None:
    """Resolve a quantum-features store, or ``None`` if unavailable.

    Returns ``None`` (with a one-line note) when the store is disabled in
    config, no table path is configured, or the table is missing/unloadable —
    the interface is schema-only until collaborators deliver data. Path
    resolution order:
        arg > ``SPLASH_QUANTUM_FEATURES_PATH`` env > config
        ``quantum_features.path`` > ``None``.
    Kill-switch: ``SPLASH_QUANTUM_FEATURES`` in {off, false, 0, no}.
    """
    # Config / env gate.
    enabled = True
    config_path: str | None = None
    try:
        from ..config import get_config

        cfg = getattr(get_config(), "quantum_features", None)
        if cfg is not None:
            enabled = bool(cfg.enabled)
            config_path = cfg.path
    except Exception:
        pass

    env_flag = os.environ.get("SPLASH_QUANTUM_FEATURES")
    if env_flag is not None and env_flag.strip().lower() in {"off", "false", "0", "no"}:
        enabled = False

    if not enabled:
        if verbose:
            print("[QuantumFeatures] store disabled by config")
        return None

    resolved = (
        path
        or os.environ.get("SPLASH_QUANTUM_FEATURES_PATH")
        or config_path
    )
    if not resolved:
        if verbose:
            print(
                "[QuantumFeatures] no table configured — awaiting collaborator "
                "data (see Docs/data-requests/quantum-features-request.md)"
            )
        return None
    if not Path(resolved).exists():
        if verbose:
            print(
                f"[QuantumFeatures] table not found at {resolved} — awaiting "
                "collaborator data (see Docs/data-requests/quantum-features-request.md)"
            )
        return None

    try:
        store = QuantumFeaturesTable.load(resolved)
    except Exception as exc:
        if verbose:
            print(
                f"[QuantumFeatures] failed to load table ({exc}) — awaiting "
                "collaborator data (see Docs/data-requests/quantum-features-request.md)"
            )
        return None

    if verbose:
        print(f"[QuantumFeatures] table {resolved} (provenance: {store.provenance})")
        if "synthetic" in store.provenance:
            print(
                "[QuantumFeatures] WARNING: table provenance is SYNTHETIC — "
                "values are NOT collaborator quantum data"
            )
    return store

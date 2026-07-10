"""SHIFT neutronics cross-check for the EvaluatorAgent flow.

ORNL delivered a Python interpolator (SHIFT itself is export-controlled) over
pre-generated SHIFT transport results for the FLiBe blanket: the code in
``neutronics-eval/shift_processor.py`` and the data in
``neutronics-eval/neutronics_isotopics.h5``. The table is gridded on

    lithium-6 enrichment  ∈ {0.07, 0.2, 0.5, 0.8, 1.0}
    beryllium density multiplier ∈ {0.9, 1.0, 1.1, 1.2, 1.4}

and yields, among other tallies, the *tritium ratio* — tritium atoms produced
per source neutron, a transport-grounded TBR proxy.

This module wraps the **unmodified** ORNL ``ShiftFlibeProcessor`` and exposes it
to :class:`~src.agents.evaluator.EvaluatorAgent` as an *additional, purely
informational* evaluation. For every inner-loop result the evaluator already
scores, we also interpolate the SHIFT tritium ratio at that result's parameters
and report the discrepancy against the result's own predicted TBR. None of the
evaluator's existing scoring, best-selection, or decision logic depends on it.

Three deliberate adaptations of the raw ORNL interface:

* **Clamp, never extrapolate.** ``RegularGridInterpolator`` raises on
  out-of-domain queries; the repo convention (see :class:`ShiftTable`) is to
  clamp to the grid boundary and record a warning. We clamp before querying.
* **Robust flux profile.** ``ShiftFlibeProcessor.flux_interp`` indexes the flux
  array via ``searchsorted`` on position, which runs off the end at the last
  cell center. We instead interpolate each cell's flux slice over
  (enrichment, multiplier) directly — the same interpolation, indexed by cell
  number — so a full profile can be reported without a boundary crash.
* **Thickness/temperature collapse.** The ORNL table is gridded on
  (li6_enrichment, be_multiplier) ONLY: the campaign's other search dimensions
  — ``blanket_thickness_cm`` and ``temperature_k`` — are silently ignored by
  the interpolation, so two results differing only in thickness or temperature
  receive the *same* SHIFT tritium ratio. This is known, flagged behavior:
  every result carries ``axes_covered`` / ``ignored_parameters`` so consumers
  can see the collapse, and ``saturated`` flags queries pinned to a grid
  boundary (no gradient information). An extended table has been requested —
  see ``Docs/data-requests/shift-eval-h5-request.md``.

Beryllium multiplier mapping from result parameters (first match wins):

    1. explicit ``be_density_multiplier`` / ``be_multiplier`` parameter
    2. ``be_at_fraction`` present → ratio to nominal FLiBe (Li2BeF4) Be
       at-fraction (1/7), i.e. ``be_at_fraction / (1/7)``
    3. otherwise nominal, ``1.0``
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from typing import Any

#: Default location of the ORNL deliverable in the repo.
DEFAULT_H5_PATH = "neutronics-eval/neutronics_isotopics.h5"

#: Nominal beryllium atom fraction in FLiBe (Li2BeF4: 2 Li + 1 Be + 4 F).
NOMINAL_BE_AT_FRACTION = 1.0 / 7.0

#: Search-space axes the ORNL eval table actually covers.
AXES_COVERED = ("li6_enrichment", "be_multiplier")

#: Campaign parameters the table has NO axis for — silently collapsed
#: (see the "thickness/temperature collapse" adaptation in the module docstring).
IGNORED_PARAMETERS = ("blanket_thickness_cm", "temperature_k")


def _load_processor_class(h5_path: Path):
    """Import ``ShiftFlibeProcessor`` from the ORNL file beside the h5 data.

    The deliverable lives in a hyphenated folder (``neutronics-eval``) that
    cannot be imported as a normal package, so we load the module by path. The
    ORNL file is treated as authoritative and is never modified.
    """
    processor_path = h5_path.parent / "shift_processor.py"
    if not processor_path.exists():
        raise FileNotFoundError(f"ORNL shift_processor.py not found at {processor_path}")
    spec = importlib.util.spec_from_file_location(
        "_ornl_shift_processor", processor_path
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load module spec from {processor_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.ShiftFlibeProcessor


class ShiftH5NeutronicsEval:
    """Adapter over the ORNL :class:`ShiftFlibeProcessor` for the evaluator.

    Interpolates the SHIFT tritium ratio (and, on request, the neutron flux
    profile) at an inner-loop result's parameters, clamping out-of-domain
    queries to the table boundary.
    """

    def __init__(self, h5_path: str | Path):
        self._h5_path = Path(h5_path)
        processor_cls = _load_processor_class(self._h5_path)
        self._processor = processor_cls(str(self._h5_path))

        # Grid bounds for clamping (interpolate, never extrapolate).
        li6 = self._processor.lithium6_enrichments
        be = self._processor.beryllium_multipliers
        self._li6_bounds = (float(li6.min()), float(li6.max()))
        self._be_bounds = (float(be.min()), float(be.max()))

    @property
    def source(self) -> str:
        return str(self._h5_path)

    @property
    def provenance(self) -> str:
        return "shift-h5"

    # ------------------------------------------------------------------
    # Parameter mapping
    # ------------------------------------------------------------------

    @staticmethod
    def _be_multiplier_from_parameters(parameters: dict) -> float:
        """Map result parameters to a beryllium density multiplier."""
        for key in ("be_density_multiplier", "be_multiplier"):
            if parameters.get(key) is not None:
                return float(parameters[key])
        if parameters.get("be_at_fraction") is not None:
            return float(parameters["be_at_fraction"]) / NOMINAL_BE_AT_FRACTION
        return 1.0

    def _clamp(self, li6: float, be_mult: float) -> tuple[float, float, list[str]]:
        warnings: list[str] = []
        lo, hi = self._li6_bounds
        li6_c = min(max(li6, lo), hi)
        if li6_c != li6:
            warnings.append(
                f"li6_enrichment={li6} outside SHIFT domain [{lo}, {hi}]; clamped"
            )
        lo, hi = self._be_bounds
        be_c = min(max(be_mult, lo), hi)
        if be_c != be_mult:
            warnings.append(
                f"be_multiplier={be_mult} outside SHIFT domain [{lo}, {hi}]; clamped"
            )
        return li6_c, be_c, warnings

    # ------------------------------------------------------------------
    # Evaluation
    # ------------------------------------------------------------------

    def evaluate_result(self, parameters: dict, outputs: dict) -> dict[str, Any]:
        """Cross-check one inner-loop result against the SHIFT tritium ratio.

        Returns a flat, JSON-serialisable dict; never raises for in-range or
        out-of-range queries (the latter are clamped and flagged).
        """
        parameters = parameters or {}
        outputs = outputs or {}

        li6 = float(parameters.get("li6_enrichment", 0.5))
        be_mult = self._be_multiplier_from_parameters(parameters)
        li6_c, be_c, warnings = self._clamp(li6, be_mult)

        shift_ratio = float(self._processor.tritium_ratio_interp(li6_c, be_c))

        predicted = outputs.get("tbr")
        predicted_tbr = float(predicted) if predicted is not None else None
        discrepancy = (
            round(predicted_tbr - shift_ratio, 6) if predicted_tbr is not None else None
        )

        # A query sitting ON a grid boundary (after clamping) carries no
        # gradient information along that axis — flag it as saturated.
        saturated = li6_c in self._li6_bounds or be_c in self._be_bounds

        return {
            "shift_tritium_ratio": round(shift_ratio, 6),
            "predicted_tbr": predicted_tbr,
            "tbr_discrepancy": discrepancy,
            "li6_used": round(li6_c, 6),
            "be_multiplier_used": round(be_c, 6),
            "clamped": bool(warnings),
            "clamp_warnings": warnings,
            # Axis-coverage flags (see the thickness/temperature-collapse
            # adaptation in the module docstring).
            "axes_covered": list(AXES_COVERED),
            "ignored_parameters": [p for p in IGNORED_PARAMETERS if p in parameters],
            "saturated": saturated,
            "provenance": self.provenance,
        }

    def flux_profile(self, li6_enrichment: float, be_mult: float) -> dict[str, list]:
        """Interpolated neutron-flux profile (n/cm^2-s) along the blanket.

        Interpolates each spatial cell's flux slice over (enrichment,
        multiplier) at the cell centers, clamping the query to the grid.
        """
        from scipy.interpolate import RegularGridInterpolator

        li6_c, be_c, _ = self._clamp(li6_enrichment, be_mult)
        proc = self._processor
        centers = 0.5 * (proc.cell_edges[1:] + proc.cell_edges[:-1])
        axes = (proc.lithium6_enrichments, proc.beryllium_multipliers)

        flux: list[float] = []
        for cell in range(int(proc.num_cells)):
            interp = RegularGridInterpolator(axes, proc.flux[cell, :, :])
            flux.append(round(float(interp((li6_c, be_c))), 4))

        return {
            "positions_cm": [round(float(c), 3) for c in centers],
            "flux": flux,
        }


def create_neutronics_eval(
    h5_path: str | None = None,
    verbose: bool = True,
) -> ShiftH5NeutronicsEval | None:
    """Resolve a SHIFT neutronics evaluator, or ``None`` if unavailable.

    Returns ``None`` (with a one-line note) when the cross-check is disabled in
    config, the h5/processor files are missing, or h5py/scipy are not importable.
    Path resolution order:
        arg > ``SPLASH_NEUTRONICS_EVAL_H5`` env > config ``neutronics_eval.h5_path``
        > :data:`DEFAULT_H5_PATH`.
    """
    # Config / env gate.
    enabled = True
    config_h5: str | None = None
    try:
        from .config import get_config

        cfg = getattr(get_config(), "neutronics_eval", None)
        if cfg is not None:
            enabled = bool(cfg.enabled)
            config_h5 = cfg.h5_path
    except Exception:
        pass

    env_flag = os.environ.get("SPLASH_NEUTRONICS_EVAL")
    if env_flag is not None and env_flag.strip().lower() in {"off", "false", "0", "no"}:
        enabled = False

    if not enabled:
        if verbose:
            print("[NeutronicsEval] SHIFT cross-check disabled by config")
        return None

    path = (
        h5_path
        or os.environ.get("SPLASH_NEUTRONICS_EVAL_H5")
        or config_h5
        or DEFAULT_H5_PATH
    )
    if not Path(path).exists():
        if verbose:
            print(f"[NeutronicsEval] SHIFT data not found at {path}; cross-check disabled")
        return None

    try:
        import h5py  # noqa: F401
        import scipy  # noqa: F401
    except ImportError as exc:
        if verbose:
            print(f"[NeutronicsEval] {exc.name} not installed; SHIFT cross-check disabled")
        return None

    try:
        evaluator = ShiftH5NeutronicsEval(path)
    except Exception as exc:
        if verbose:
            print(f"[NeutronicsEval] failed to load SHIFT data ({exc}); cross-check disabled")
        return None

    if verbose:
        print(f"[NeutronicsEval] SHIFT tritium-ratio cross-check enabled ({path})")
    return evaluator

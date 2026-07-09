"""Engine-independent MD post-processing.

These helpers operate on trajectory *frames* expressed as the plain
configuration dicts defined in ``dft_base.py``, so LAMMPS, openMM, and the
stub all produce identical observables and active-learning signals:

- Einstein-relation (MSD) self-diffusivities per species
- coordination-based tritium retention / T2-yield estimates
- committee uncertainty: frames re-evaluated with all K MACE committee
  members, per-frame max force standard deviation
- diverse uncertain-frame selection (farthest point sampling)
"""

from __future__ import annotations

import math
import random
from typing import Any

_KB_EV = 8.617333e-5  # Boltzmann constant (eV/K)

# Approximate liquid densities (g/cm^3) and molar masses for box sizing.
_SALT_DENSITY = {"FLiBe": 1.94, "FLiNaK": 2.02}
_ATOMIC_MASS = {"Li": 6.94, "Be": 9.012, "F": 19.0, "Na": 22.99, "K": 39.1, "T": 3.016, "H": 1.008}

_SALT_FORMULA_UNITS = {
    "FLiBe": [("Li", 2), ("Be", 1), ("F", 4)],
    "FLiNaK": [("Li", 1), ("Na", 1), ("K", 1), ("F", 3)],
}


def build_initial_structure(
    material: str = "FLiBe",
    n_formula_units: int = 8,
    temperature_k: float = 900.0,
    n_tritium: int = 2,
    seed: int | None = None,
    min_distance_a: float = 1.6,
) -> dict:
    """Build a randomized liquid-like starting configuration at salt density."""
    rng = random.Random(seed)
    formula = _SALT_FORMULA_UNITS.get(material, _SALT_FORMULA_UNITS["FLiBe"])
    symbols: list[str] = []
    for element, count in formula:
        symbols.extend([element] * (count * n_formula_units))
    symbols.extend(["T"] * n_tritium)

    mass_g = sum(_ATOMIC_MASS.get(s, 10.0) for s in symbols) / 6.022e23
    density = _SALT_DENSITY.get(material, 1.94)
    # Mild thermal expansion relative to the ~900 K reference density.
    density *= 1.0 - 2.5e-4 * (temperature_k - 900.0)
    volume_cm3 = mass_g / density
    box = (volume_cm3 ** (1.0 / 3.0)) * 1e8  # cm → Angstrom

    positions: list[list[float]] = []
    for _ in symbols:
        for _attempt in range(200):
            candidate = [rng.uniform(0, box) for _ in range(3)]
            if all(
                _min_image_distance(candidate, other, box) >= min_distance_a
                for other in positions
            ):
                break
        positions.append(candidate)

    return {
        "symbols": symbols,
        "positions": positions,
        "cell": [[box, 0.0, 0.0], [0.0, box, 0.0], [0.0, 0.0, box]],
        "pbc": True,
        "temperature_k": temperature_k,
    }


def _min_image_distance(a: list[float], b: list[float], box: float) -> float:
    total = 0.0
    for ai, bi in zip(a, b):
        d = ai - bi
        d -= box * round(d / box)
        total += d * d
    return math.sqrt(total)


def compute_msd_diffusivities(
    frames: list[dict],
    frame_interval_fs: float,
) -> dict[str, float]:
    """Einstein-relation self-diffusivities (cm^2/s) per species.

    Uses the slope of MSD(t) between the trajectory midpoint and end
    (skipping the ballistic/early regime): D = MSD / (6 t).
    Positions must be unwrapped or displacements small vs the box.
    """
    if len(frames) < 3:
        return {}

    symbols = frames[0]["symbols"]
    reference = frames[0]["positions"]
    species_indices: dict[str, list[int]] = {}
    for i, symbol in enumerate(symbols):
        species_indices.setdefault(symbol, []).append(i)

    def msd_at(frame: dict) -> dict[str, float]:
        out = {}
        positions = frame["positions"]
        for species, indices in species_indices.items():
            total = 0.0
            for i in indices:
                total += sum((positions[i][k] - reference[i][k]) ** 2 for k in range(3))
            out[species] = total / len(indices)
        return out

    mid_index = len(frames) // 2
    msd_mid = msd_at(frames[mid_index])
    msd_end = msd_at(frames[-1])
    dt_fs = (len(frames) - 1 - mid_index) * frame_interval_fs
    if dt_fs <= 0:
        return {}

    diffusivities = {}
    for species in species_indices:
        slope_a2_fs = (msd_end[species] - msd_mid[species]) / dt_fs
        # Å^2/fs → cm^2/s: 1e-16 cm^2 / 1e-15 s = 0.1
        diffusivities[species] = max(0.0, slope_a2_fs / 6.0 * 0.1)
    return diffusivities


def estimate_retention_t2(frames: list[dict], cutoff_tf_a: float = 1.2, cutoff_tt_a: float = 1.0) -> tuple[float, float]:
    """Coordination-based tritium speciation over the trajectory tail.

    A tritium within ``cutoff_tf_a`` of a fluorine counts as bound TF
    (retained); a T-T pair within ``cutoff_tt_a`` counts as extractable T2.

    Returns:
        (retention_fraction, t2_yield)
    """
    tail = frames[len(frames) // 2 :] or frames
    bound = 0
    t2 = 0
    total = 0
    for frame in tail:
        symbols = frame["symbols"]
        positions = frame["positions"]
        box = frame["cell"][0][0] if frame.get("cell") else None
        t_indices = [i for i, s in enumerate(symbols) if s in ("T", "H")]
        f_indices = [i for i, s in enumerate(symbols) if s == "F"]
        for i in t_indices:
            total += 1
            if any(_distance(positions[i], positions[j], box) < cutoff_tf_a for j in f_indices):
                bound += 1
            elif any(
                j != i and _distance(positions[i], positions[j], box) < cutoff_tt_a
                for j in t_indices
            ):
                t2 += 1
    if total == 0:
        return 0.5, 0.1
    return bound / total, t2 / total


def _distance(a: list[float], b: list[float], box: float | None) -> float:
    if box:
        return _min_image_distance(a, b, box)
    return math.sqrt(sum((ai - bi) ** 2 for ai, bi in zip(a, b)))


def committee_uncertainty(
    frames: list[dict],
    model_paths: list[str],
    device: str | None = None,
) -> list[float]:
    """Per-frame max force standard deviation across MACE committee members.

    Engine-independent: works on dumped frames from any MD engine. Requires
    mace-torch + ase.
    """
    from mace.calculators import MACECalculator

    calculators = [
        MACECalculator(model_paths=path, device=device or _default_device())
        for path in model_paths
    ]
    uncertainties = []
    for frame in frames:
        atoms = atoms_from_config(frame)
        member_forces = []
        for calc in calculators:
            atoms.calc = calc
            member_forces.append(atoms.get_forces())
        if len(member_forces) < 2:
            uncertainties.append(0.0)
            continue
        n_atoms = len(frame["symbols"])
        max_std = 0.0
        for i in range(n_atoms):
            for k in range(3):
                values = [forces[i][k] for forces in member_forces]
                mean = sum(values) / len(values)
                var = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
                max_std = max(max_std, math.sqrt(var))
        uncertainties.append(max_std)
    return uncertainties


def select_uncertain_frames(
    frames: list[dict],
    uncertainties: list[float],
    threshold: float,
    max_n: int = 8,
) -> list[dict]:
    """Pick a diverse subset of above-threshold frames (farthest point sampling
    on frame index — frames far apart in time are structurally decorrelated)."""
    flagged = [
        (i, u) for i, u in enumerate(uncertainties) if u > threshold and i < len(frames)
    ]
    if not flagged:
        return []
    if len(flagged) <= max_n:
        chosen = flagged
    else:
        # Greedy farthest-point sampling over frame indices, seeded at the
        # most uncertain frame.
        chosen = [max(flagged, key=lambda t: t[1])]
        remaining = [t for t in flagged if t is not chosen[0]]
        while len(chosen) < max_n and remaining:
            best = max(remaining, key=lambda t: min(abs(t[0] - c[0]) for c in chosen))
            chosen.append(best)
            remaining.remove(best)
    selected = []
    for index, uncertainty in sorted(chosen):
        config = dict(frames[index])
        config["committee_uncertainty"] = round(float(uncertainty), 4)
        config["frame_index"] = index
        selected.append(config)
    return selected


# ----------------------------------------------------------------------
# ASE conversions (require ase, imported lazily)
# ----------------------------------------------------------------------

def atoms_from_config(config: dict) -> Any:
    """Configuration dict → ase.Atoms (tritium mapped to mass-3 hydrogen)."""
    from ase import Atoms

    symbols = ["H" if s == "T" else s for s in config["symbols"]]
    atoms = Atoms(
        symbols=symbols,
        positions=config["positions"],
        cell=config.get("cell"),
        pbc=config.get("pbc", True),
    )
    masses = atoms.get_masses()
    for i, symbol in enumerate(config["symbols"]):
        if symbol == "T":
            masses[i] = _ATOMIC_MASS["T"]
    atoms.set_masses(masses)
    return atoms


def config_from_atoms(atoms: Any, tritium_indices: set[int] | None = None) -> dict:
    """ase.Atoms → configuration dict (mass-3 hydrogens reported as T)."""
    symbols = list(atoms.get_chemical_symbols())
    masses = atoms.get_masses()
    for i, symbol in enumerate(symbols):
        is_tritium = (tritium_indices and i in tritium_indices) or (
            symbol == "H" and abs(masses[i] - _ATOMIC_MASS["T"]) < 0.1
        )
        if is_tritium:
            symbols[i] = "T"
    return {
        "symbols": symbols,
        "positions": [list(map(float, row)) for row in atoms.get_positions()],
        "cell": [list(map(float, row)) for row in atoms.get_cell()],
        "pbc": bool(atoms.pbc.any()),
    }


def _default_device() -> str:
    try:
        import torch

        if torch.cuda.is_available():
            return "cuda"
        if getattr(torch, "xpu", None) and torch.xpu.is_available():  # Aurora (experimental)
            return "xpu"
    except ImportError:
        pass
    return "cpu"

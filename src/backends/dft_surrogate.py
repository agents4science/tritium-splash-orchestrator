"""Fallback-stub DFT backend producing synthetic labels.

This is a TEMPORARY FALLBACK for CI and for environments without CP2K/VASP.
The synthetic labels are deterministic and smooth so MLFF-training plumbing
behaves sensibly, but they carry no physics — every result is tagged
``stub: True`` and announced loudly at construction.
"""

from __future__ import annotations

import math
import random
import time
from typing import Any

from .dft_base import DFTBackend, DFTLabelingResult

# Per-element cohesive-energy-like constants (eV/atom) for the synthetic model.
_ELEMENT_ENERGY_EV = {"Li": -1.63, "Be": -3.32, "F": -2.70, "T": -1.10, "H": -1.10}

# FLiBe-ish stoichiometry used when synthesizing configurations.
_SALT_COMPOSITIONS = {
    "FLiBe": [("Li", 2), ("Be", 1), ("F", 4), ("T", 1)],
    "FLiNaK": [("Li", 1), ("F", 4), ("T", 1)],
}


def synthesize_salt_configurations(
    material: str,
    temperature_k: float,
    n_configs: int = 8,
    seed: int | None = None,
) -> list[dict]:
    """Build small randomized molten-salt configurations (unlabeled)."""
    rng = random.Random(seed)
    stoichiometry = _SALT_COMPOSITIONS.get(material, _SALT_COMPOSITIONS["FLiBe"])
    symbols: list[str] = []
    for element, count in stoichiometry:
        symbols.extend([element] * count)

    # Thermal expansion: hotter salt → slightly larger box.
    box = 6.0 * (1.0 + 1e-4 * (temperature_k - 800.0))
    configs = []
    for _ in range(n_configs):
        positions = [
            [rng.uniform(0.0, box), rng.uniform(0.0, box), rng.uniform(0.0, box)]
            for _ in symbols
        ]
        configs.append(
            {
                "symbols": list(symbols),
                "positions": positions,
                "cell": [[box, 0.0, 0.0], [0.0, box, 0.0], [0.0, 0.0, box]],
                "pbc": True,
                "temperature_k": temperature_k,
            }
        )
    return configs


def _synthetic_label(config: dict, rng: random.Random) -> tuple[float, list[list[float]]]:
    """Deterministic smooth energy/forces for a configuration."""
    symbols = config["symbols"]
    positions = config["positions"]
    energy = sum(_ELEMENT_ENERGY_EV.get(s, -2.0) for s in symbols)
    # Add a smooth positional term so identical stoichiometries differ.
    for pos in positions:
        energy += 0.01 * math.sin(pos[0] + 2 * pos[1] + 3 * pos[2])
    energy += rng.gauss(0.0, 0.005)
    forces = [
        [
            -0.01 * math.cos(pos[0]) + rng.gauss(0.0, 0.002),
            -0.02 * math.cos(2 * pos[1]) + rng.gauss(0.0, 0.002),
            -0.03 * math.cos(3 * pos[2]) + rng.gauss(0.0, 0.002),
        ]
        for pos in positions
    ]
    return energy, forces


class SurrogateDFTBackend(DFTBackend):
    """Synthetic DFT labeling (FALLBACK STUB — no physics)."""

    compatible_gpu_vendors = None

    def __init__(self, seed: int | None = None, provenance: str = "surrogate"):
        self._seed = seed
        self._provenance = provenance
        print(f"[Backend] DFT: {self.name} @ local (FALLBACK STUB — synthetic labels)")

    @property
    def name(self) -> str:
        return "surrogate"

    @property
    def location(self) -> str:
        return "local"

    def is_available(self) -> bool:
        return True

    def label_configurations(
        self,
        configurations: list[dict],
        material: str = "FLiBe",
        options: dict[str, Any] | None = None,
    ) -> DFTLabelingResult:
        start = time.time()
        rng = random.Random(self._seed)
        labels = []
        for config in configurations:
            labeled = dict(config)
            energy, forces = _synthetic_label(config, rng)
            labeled["energy_ev"] = round(energy, 6)
            labeled["forces_ev_a"] = [[round(f, 6) for f in row] for row in forces]
            labeled["provenance"] = self._provenance
            labels.append(labeled)
        return DFTLabelingResult(
            labels=labels,
            n_labeled=len(labels),
            n_failed=0,
            provenance=self._provenance,
            stub=True,
            compute_time_s=time.time() - start,
        )

    def generate_configurations(
        self,
        material: str,
        temperature_k: float,
        n_configs: int = 8,
        seed: int | None = None,
    ) -> list[dict]:
        return synthesize_salt_configurations(
            material=material,
            temperature_k=temperature_k,
            n_configs=n_configs,
            seed=seed if seed is not None else self._seed,
        )


class VASPDFTBackendStub(SurrogateDFTBackend):
    """VASP slot (FALLBACK STUB — VASP is licensed and NVIDIA-only).

    Carries the real VASP GPU compatibility constraint so site placement
    is validated now; swap in an ASE-VASP implementation when a license
    and ``ASE_VASP_COMMAND`` are available.
    """

    compatible_gpu_vendors = {"nvidia"}

    def __init__(self, seed: int | None = None):
        super().__init__(seed=seed, provenance="vasp-stub")

    @property
    def name(self) -> str:
        return "vasp-stub"

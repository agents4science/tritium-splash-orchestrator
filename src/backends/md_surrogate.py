"""Fallback-stub MD backend with Arrhenius/Einstein synthetic transport.

TEMPORARY FALLBACK for CI and environments without LAMMPS/openMM. Transport
observables follow simple Arrhenius laws so the optimizer sees smooth,
temperature-dependent physics; the committee-disagreement signal decays with
the checkpoint's ``trained_on_version`` so active learning visibly converges.
"""

from __future__ import annotations

import math
import random
import time
from typing import Any

from .dft_surrogate import synthesize_salt_configurations
from .md_base import MDBackend, MDResult

_KB_EV = 8.617333e-5  # Boltzmann constant (eV/K)

# Arrhenius parameters per species: (D0 cm^2/s, Ea eV) — molten-FLiBe-like.
_ARRHENIUS = {
    "T": (1.4e-3, 0.32),
    "Li": (9.0e-4, 0.36),
    "Be": (3.0e-4, 0.45),
    "F": (6.0e-4, 0.40),
}


class SurrogateMDBackend(MDBackend):
    """Synthetic MD transport (FALLBACK STUB — no real dynamics)."""

    def __init__(self, seed: int | None = None):
        self._seed = seed
        print(f"[Backend] MD: {self.name} @ local (FALLBACK STUB — Arrhenius transport)")

    @property
    def name(self) -> str:
        return "surrogate"

    @property
    def location(self) -> str:
        return "local"

    def is_available(self) -> bool:
        return True

    def run_md(
        self,
        model_manifests: list[dict],
        material: str = "FLiBe",
        temperature_k: float = 900.0,
        n_steps: int = 10000,
        ensemble: str = "nvt",
        uncertainty_threshold: float = 0.25,
        options: dict[str, Any] | None = None,
    ) -> MDResult:
        start = time.time()
        rng = random.Random(self._seed)

        diffusivities = {}
        for species, (d0, ea) in _ARRHENIUS.items():
            d = d0 * math.exp(-ea / (_KB_EV * max(temperature_k, 1.0)))
            diffusivities[species] = d * (1.0 + rng.gauss(0.0, 0.02))

        # Retention drops and T2 yield rises with temperature (kinetics win).
        temp_factor = max(0.5, min(1.5, (temperature_k - 700.0) / 150.0))
        retention = max(0.2, min(0.9, 0.72 - 0.18 * temp_factor + rng.gauss(0.0, 0.01)))
        t2_yield = max(0.05, min(0.4, 0.12 * temp_factor + rng.gauss(0.0, 0.005)))

        # AL signal: committee disagreement decays as the fine-tuning dataset
        # grows (trained_on_version baked into stub checkpoints). No model at
        # all (pretrained-bootstrap cycle) → maximum uncertainty.
        dataset_version = -1
        for manifest in model_manifests or []:
            dataset_version = max(
                dataset_version,
                int(manifest.get("metadata", {}).get("trained_on_version", 0)),
            )
        if dataset_version < 0:
            mean_uncertainty = 0.6
        else:
            mean_uncertainty = max(0.02, 0.5 * (0.5 ** dataset_version))

        n_frames = max(10, n_steps // 1000)
        per_frame = [mean_uncertainty * (0.7 + 0.6 * rng.random()) for _ in range(n_frames)]
        flagged = [u for u in per_frame if u > uncertainty_threshold]
        high_fraction = len(flagged) / n_frames

        uncertain_configs: list[dict] = []
        if flagged:
            uncertain_configs = synthesize_salt_configurations(
                material=material,
                temperature_k=temperature_k,
                n_configs=min(len(flagged), 8),
                seed=rng.randint(0, 2**31),
            )
            for config, uncertainty in zip(uncertain_configs, flagged):
                config["committee_uncertainty"] = round(uncertainty, 4)

        return MDResult(
            diffusivities_cm2_s={k: round(v, 9) for k, v in diffusivities.items()},
            tritium_diffusivity_cm2_s=round(diffusivities["T"], 9),
            retention_fraction=round(retention, 4),
            t2_yield=round(t2_yield, 4),
            high_uncertainty_fraction=round(high_fraction, 4),
            uncertain_configs=uncertain_configs,
            trajectory_manifest=None,
            n_steps=n_steps,
            temperature_k=temperature_k,
            stub=True,
            metrics={
                "ensemble": ensemble,
                "mean_uncertainty": round(mean_uncertainty, 4),
                "dataset_version": dataset_version,
            },
            compute_time_s=time.time() - start,
        )

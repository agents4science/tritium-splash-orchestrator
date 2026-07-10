"""Fallback-stub MLFF training backend.

TEMPORARY FALLBACK for CI and environments without mace-torch. "Checkpoints"
are small JSON documents registered in the artifact store; the recorded
``dataset_version`` makes downstream stub MD uncertainty shrink as the
dataset grows, so active learning visibly converges in tests.
"""

from __future__ import annotations

import random
import time
from typing import Any

from ..artifacts import get_artifact_store
from .mlff_base import MLFFBackend, TrainingResult


class SurrogateMLFFBackend(MLFFBackend):
    """Synthetic MLFF training (FALLBACK STUB — no real model)."""

    def __init__(self, seed: int | None = None):
        self._seed = seed
        print(f"[Backend] MLFF: {self.name} @ local (FALLBACK STUB — pseudo-checkpoints)")

    @property
    def name(self) -> str:
        return "surrogate"

    @property
    def location(self) -> str:
        return "local"

    def is_available(self) -> bool:
        return True

    def train(
        self,
        dataset_manifest: dict | None,
        tag: str = "tritium-flibe",
        base_model_path: str | None = None,
        n_committee: int = 3,
        hyperparameters: dict[str, Any] | None = None,
    ) -> TrainingResult:
        start = time.time()
        store = get_artifact_store()

        dataset_version = 0
        n_configs = 0
        if dataset_manifest:
            dataset_version = int(dataset_manifest.get("version", 0))
            n_configs = int(dataset_manifest.get("metadata", {}).get("n_configs", 0))

        # Synthetic learning curve: MAE shrinks with dataset growth.
        val_mae = round(max(0.02, 0.20 * (0.6 ** dataset_version)), 4)

        rng = random.Random(self._seed)
        manifests = []
        for member in range(n_committee):
            checkpoint = {
                "kind": "surrogate-mlff-checkpoint",
                "member": member,
                "seed": rng.randint(0, 2**31),
                "trained_on_version": dataset_version,
                "n_train_configs": n_configs,
                "base_model": base_model_path or "mace-mp-0 (stub reference)",
                "val_mae_ev_per_a": val_mae,
            }
            manifest = store.register_json(
                kind="mlff_model",
                tag=f"{tag}-m{member}",
                obj=checkpoint,
                lineage={
                    "dataset": dataset_manifest.get("artifact_id") if dataset_manifest else None,
                    "trainer": self.name,
                },
                metadata={
                    "stub": True,
                    "member": member,
                    "trained_on_version": dataset_version,
                    "val_mae_ev_per_a": val_mae,
                },
            )
            manifests.append(manifest.to_dict())

        return TrainingResult(
            model_manifests=manifests,
            committee_size=n_committee,
            val_mae_ev_per_a=val_mae,
            dataset_version=dataset_version,
            base_model=base_model_path or "mace-mp-0 (stub reference)",
            stub=True,
            metrics={"n_train_configs": n_configs},
            compute_time_s=time.time() - start,
        )

    def evaluate(
        self,
        model_manifests: list[dict],
        configurations: list[dict],
    ) -> dict[str, Any]:
        # Disagreement shrinks with the dataset version baked into the checkpoints.
        version = 0
        for manifest in model_manifests:
            version = max(version, int(manifest.get("metadata", {}).get("trained_on_version", 0)))
        base = max(0.02, 0.5 * (0.5 ** version))
        rng = random.Random(self._seed)
        per_frame = [round(base * (0.8 + 0.4 * rng.random()), 4) for _ in configurations]
        mean = sum(per_frame) / len(per_frame) if per_frame else 0.0
        return {
            "per_frame_uncertainty": per_frame,
            "mean_uncertainty": round(mean, 4),
            "stub": True,
        }

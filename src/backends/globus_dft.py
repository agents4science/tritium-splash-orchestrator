"""Globus Compute backend for remote CP2K DFT labeling.

Tier-2 remote dispatch for the MLP pipeline: DFT labels are small
by-value payloads (energies/forces JSON — the extxyz-equivalent promised in
Docs/HPC_DEPLOYMENT_PLAN.md), so a locally-placed ChemistryAgent may farm
labeling out to a GPU/CPU site without violating the artifact contract.

MLFF training and MD get NO such dispatch: their checkpoints/trajectories
are site-local artifacts, so they only run remotely via whole-ChemistryAgent
placement (``agents.chemistry: <site>``) — see validate_config, which fails
fast on inconsistent configurations.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from .dft_base import DFTBackend, DFTLabelingResult

if TYPE_CHECKING:
    from globus_compute_sdk import Executor


class GlobusDFTBackend(DFTBackend):
    """CP2K DFT labeling on a remote site via Globus Compute.

    Submits :func:`src.compute.functions.run_cp2k_labeling`; the endpoint
    venv must have splash-orchestrator installed plus ase and a working
    CP2K_COMMAND (site setup scripts arrange this).
    """

    compatible_gpu_vendors = None  # CP2K runs on any vendor (and CPU)

    def __init__(
        self,
        endpoint_id: str,
        site_name: str = "remote",
        user_endpoint_config: dict[str, Any] | None = None,
    ) -> None:
        self._endpoint_id = endpoint_id
        self._site_name = site_name
        self._user_endpoint_config = user_endpoint_config or {}
        self._executor: Executor | None = None

    @property
    def name(self) -> str:
        return f"cp2k@{self._site_name}"

    @property
    def location(self) -> str:
        return f"{self._site_name.capitalize()} (Globus Compute)"

    def is_available(self) -> bool:
        if not self._endpoint_id:
            return False
        try:
            from globus_compute_sdk import Executor  # noqa: F401

            return True
        except ImportError:
            return False

    def _get_executor(self) -> "Executor":
        if self._executor is not None:
            return self._executor

        from globus_compute_sdk import Executor
        from globus_compute_sdk.serialize import CombinedCode, ComputeSerializer

        self._executor = Executor(
            endpoint_id=self._endpoint_id,
            user_endpoint_config=self._user_endpoint_config or None,
        )
        self._executor.serializer = ComputeSerializer(strategy_code=CombinedCode())
        return self._executor

    def label_configurations(
        self,
        configurations: list[dict],
        material: str = "FLiBe",
        options: dict[str, Any] | None = None,
    ) -> DFTLabelingResult:
        from src.compute.functions import run_cp2k_labeling

        executor = self._get_executor()
        print(
            f"[{self.location}] Submitting CP2K labeling of "
            f"{len(configurations)} configs (endpoint {self._endpoint_id[:8]}...)"
        )
        start = time.time()
        future = executor.submit(
            run_cp2k_labeling,
            configurations=configurations,
            material=material,
            options=options or {},
        )
        remote = future.result()
        elapsed = time.time() - start

        if remote.get("status") == "error":
            # Recorded, not fatal — mirrors CP2KDFTBackend per-config failures.
            return DFTLabelingResult(
                labels=[],
                n_labeled=0,
                n_failed=len(configurations),
                provenance=f"{remote.get('provenance', 'cp2k')}@{self._site_name}",
                stub=False,
                failures=[{"index": -1, "error": remote.get("error", "remote error")}],
                compute_time_s=elapsed,
            )

        return DFTLabelingResult(
            labels=remote.get("labels", []),
            n_labeled=int(remote.get("n_labeled", 0)),
            n_failed=int(remote.get("n_failed", 0)),
            provenance=f"{remote.get('provenance', 'cp2k')}@{self._site_name}",
            stub=bool(remote.get("stub", False)),
            failures=remote.get("failures", []),
            compute_time_s=elapsed,
        )

    def generate_configurations(
        self,
        material: str,
        temperature_k: float,
        n_configs: int = 8,
        seed: int | None = None,
    ) -> list[dict]:
        # Bootstrapping configs are cheap and deterministic — generate locally.
        from .dft_surrogate import synthesize_salt_configurations

        return synthesize_salt_configurations(
            material=material,
            temperature_k=temperature_k,
            n_configs=n_configs,
            seed=seed,
        )

"""Globus Compute backend for remote PySCF quantum calculations on Polaris.

This backend submits quantum chemistry calculations to a Globus Compute
endpoint running on Polaris, where PySCF CCSD(T) can run efficiently.

Setup:
    export GLOBUS_COMPUTE_ENDPOINT=<your-endpoint-uuid>
    export SPLASH_QUANTUM_BACKEND=globus

Usage:
    from src.backends import get_quantum_backend
    backend = get_quantum_backend()  # Returns GlobusQuantumBackend
    result = backend.compute_corrections(chemistry_results, ...)
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from .quantum_base import QuantumBackend, QuantumResult

if TYPE_CHECKING:
    from concurrent.futures import Future
    from globus_compute_sdk import Executor


class GlobusQuantumBackend(QuantumBackend):
    """Globus Compute backend for PySCF on Polaris.

    Submits CCSD(T) calculations to a remote HPC system via
    Globus Compute.
    """

    def __init__(
        self,
        endpoint_id: str | None = None,
        basis: str = "cc-pvdz",
        method: str = "ccsd_t",
    ):
        """Initialize Globus Compute quantum backend.

        Args:
            endpoint_id: Globus Compute endpoint UUID
            basis: Basis set for calculations
            method: QC method (ccsd_t, ccsd, mp2)
        """
        self._endpoint_id = endpoint_id or os.environ.get("GLOBUS_COMPUTE_ENDPOINT")
        self._executor = None
        self._basis = basis
        self._method = method

    @property
    def name(self) -> str:
        return "globus_pyscf"

    def is_available(self) -> bool:
        """Check if Globus Compute is available."""
        if not self._endpoint_id:
            return False

        try:
            from globus_compute_sdk import Executor
            return True
        except ImportError:
            return False

    def _get_executor(self) -> "Executor":
        """Get or create Globus Compute executor."""
        if self._executor is not None:
            return self._executor

        from globus_compute_sdk import Executor

        self._executor = Executor(endpoint_id=self._endpoint_id)
        return self._executor

    def compute_corrections(
        self,
        chemistry_results: dict,
        accuracy_threshold: float = 0.95,
    ) -> QuantumResult:
        """Compute quantum corrections using remote PySCF on Polaris."""
        from src.compute.functions import run_pyscf_quantum

        # Check if we need corrections
        current_accuracy = chemistry_results.get("accuracy", 0.90)
        current_uncertainty = chemistry_results.get("uncertainty", 0.05)

        if current_accuracy >= accuracy_threshold and current_uncertainty <= 0.02:
            return QuantumResult(
                applied=False,
                skip_reason=f"Accuracy {current_accuracy:.2%} >= {accuracy_threshold:.2%}",
                energy_correction_ev=0.0,
                corrected_binding_energies_ev=chemistry_results.get(
                    "binding_energies_ev", {}
                ),
                uncertainty_reduction=0.0,
                cluster_count=0,
                converged_clusters=0,
            )

        executor = self._get_executor()

        binding_energies = chemistry_results.get("binding_energies_ev", {})

        print(f"[Globus] Submitting PySCF to endpoint {self._endpoint_id[:8]}...")

        future = executor.submit(
            run_pyscf_quantum,
            binding_energies=binding_energies,
            accuracy_threshold=accuracy_threshold,
            current_accuracy=current_accuracy,
            basis=self._basis,
            method=self._method,
        )

        result = future.result()

        if result.get("status") == "error":
            print(f"[Globus] PySCF error: {result.get('error')}")
            return QuantumResult(
                applied=False,
                skip_reason=f"Remote error: {result.get('error')}",
                energy_correction_ev=0.0,
                corrected_binding_energies_ev=binding_energies,
                uncertainty_reduction=0.0,
                cluster_count=0,
                converged_clusters=0,
            )

        if result.get("status") == "skipped":
            return QuantumResult(
                applied=False,
                skip_reason=result.get("skip_reason", "Skipped"),
                energy_correction_ev=0.0,
                corrected_binding_energies_ev=binding_energies,
                uncertainty_reduction=0.0,
                cluster_count=0,
                converged_clusters=0,
            )

        method_used = result.get("method", "pyscf")
        print(f"[Globus] PySCF completed ({method_used}): "
              f"correction={result['energy_correction_ev']:.3f} eV")

        return QuantumResult(
            applied=True,
            skip_reason=None,
            energy_correction_ev=result["energy_correction_ev"],
            corrected_binding_energies_ev=result["corrected_binding_energies_ev"],
            uncertainty_reduction=result["uncertainty_reduction"],
            cluster_count=result.get("cluster_count", 0),
            converged_clusters=result.get("converged_clusters", 0),
            compute_time_s=result.get("compute_time_s", 0.0),
        )

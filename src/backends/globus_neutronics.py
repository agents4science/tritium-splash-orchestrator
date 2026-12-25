"""Globus Compute backend for remote OpenMC neutronics on Polaris.

This backend submits neutronics calculations to a Globus Compute
endpoint running on Polaris at ALCF, where OpenMC can run with
real nuclear cross-section data.

Setup:
    export GLOBUS_COMPUTE_ENDPOINT=<your-endpoint-uuid>
    export SPLASH_NEUTRONICS_BACKEND=globus

Usage:
    from src.backends import get_neutronics_backend
    backend = get_neutronics_backend()  # Returns GlobusNeutronicsBackend
    result = backend.run_transport(li6_enrichment=0.30, ...)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .base import NeutronicsBackend, TransportResult
from ..metrics import MetricsTimer, record_computation

if TYPE_CHECKING:
    from concurrent.futures import Future
    from globus_compute_sdk import Executor


@dataclass
class GlobusNeutronicsResult(TransportResult):
    """Extended result with Globus Compute metadata."""

    endpoint_id: str = ""
    task_id: str = ""
    remote_status: str = ""


class GlobusNeutronicsBackend(NeutronicsBackend):
    """Globus Compute backend for OpenMC on Polaris.

    Submits neutronics calculations to a remote HPC system via
    Globus Compute. The actual OpenMC simulation runs on Polaris.

    Attributes:
        _endpoint_id: UUID of the Globus Compute endpoint
        _executor: Cached executor instance
        _particles: Number of particles per batch
        _batches: Total number of batches
    """

    def __init__(
        self,
        endpoint_id: str | None = None,
        particles: int = 10000,
        batches: int = 50,
        site_name: str = "HPC",
    ):
        """Initialize Globus Compute neutronics backend.

        Args:
            endpoint_id: Globus Compute endpoint UUID. If None, uses
                GLOBUS_COMPUTE_ENDPOINT environment variable.
            particles: Particles per batch (default 10000)
            batches: Total batches (default 50)
            site_name: Name of the HPC site (e.g., "polaris", "sophia")
        """
        self._endpoint_id = endpoint_id or os.environ.get("GLOBUS_COMPUTE_ENDPOINT")
        self._executor = None
        self._particles = particles
        self._batches = batches
        self._site_name = site_name

    @property
    def name(self) -> str:
        return "splash_neutronics"

    @property
    def location(self) -> str:
        return f"{self._site_name.capitalize()} @ ALCF"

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
        from globus_compute_sdk.serialize import ComputeSerializer, CombinedCode

        # Try to get config from site configuration first
        user_config = {}
        try:
            from ..config import get_config
            config = get_config()
            # Find matching site by endpoint
            for site in config.sites.values():
                if site.endpoint == self._endpoint_id:
                    if site.account:
                        user_config["account"] = site.account
                    if site.queue:
                        user_config["queue"] = site.queue
                    if site.config_key:
                        user_config["config_key"] = site.config_key
                    break
        except ImportError:
            pass

        # Fall back to environment variables
        if not user_config:
            account = os.environ.get("GLOBUS_COMPUTE_ACCOUNT")
            queue = os.environ.get("GLOBUS_COMPUTE_QUEUE", "by-gpu")
            config_key = os.environ.get("GLOBUS_COMPUTE_CONFIG_KEY")

            if account:
                user_config["account"] = account
            if queue:
                user_config["queue"] = queue
            if config_key:
                user_config["config_key"] = config_key

        self._executor = Executor(
            endpoint_id=self._endpoint_id,
            user_endpoint_config=user_config if user_config else None,
        )
        self._executor.serializer = ComputeSerializer(strategy_code=CombinedCode())
        return self._executor

    def run_transport(
        self,
        geometry: dict,
        source_energy_mev: float,
        particles: int,
        li6_enrichment: float,
        temperature_k: float,
        neutron_multiplier: str | None,
    ) -> TransportResult:
        """Run neutronics calculation on remote HPC via Globus Compute.

        Submits the OpenMC simulation to the remote endpoint and
        waits for the result.
        """
        import json
        import time
        from src.compute.functions import run_openmc_neutronics

        executor = self._get_executor()

        # Extract geometry parameters
        blanket_thickness_cm = geometry.get("thickness_cm", 50.0)

        # Prepare input for size tracking
        input_data = {
            "li6_enrichment": li6_enrichment,
            "blanket_thickness_cm": blanket_thickness_cm,
            "temperature_k": temperature_k,
            "particles": particles,
            "batches": self._batches,
        }
        bytes_sent = len(json.dumps(input_data).encode())

        # Submit to Globus Compute
        print(f"[{self.location}] Submitting OpenMC neutronics (endpoint {self._endpoint_id[:8]}...)")

        start_time = time.time()
        future = executor.submit(
            run_openmc_neutronics,
            li6_enrichment=li6_enrichment,
            blanket_thickness_cm=blanket_thickness_cm,
            temperature_k=temperature_k,
            particles=particles,
            batches=self._batches,
        )

        # Wait for result
        result = future.result()
        compute_time = time.time() - start_time
        bytes_received = len(json.dumps(result).encode()) if result else 0

        # Record metrics
        record_computation(
            agent="neutronics",
            operation="run_transport",
            site=self.location,
            compute_time_s=compute_time,
            bytes_sent=bytes_sent,
            bytes_received=bytes_received,
            success=result.get("status") != "error",
            error=result.get("error") if result.get("status") == "error" else None,
        )

        if result.get("status") == "error":
            error_msg = result.get('error', 'Unknown error')
            print(f"[{self.location}] ERROR: {error_msg}")
            print(f"[{self.location}] Falling back to surrogate physics model (NOT real neutronics)")
            # Use surrogate for fallback
            from .surrogate_backend import SurrogateBackend
            surrogate = SurrogateBackend()
            geometry = surrogate.create_geometry("spherical", 100, blanket_thickness_cm, "FLiBe")
            fallback = surrogate.run_transport(
                geometry=geometry,
                source_energy_mev=14.1,
                particles=self._particles,
                li6_enrichment=li6_enrichment,
                temperature_k=temperature_k,
                neutron_multiplier=None,
            )
            fallback.surrogate_reason = "remote_error"
            return fallback

        status = result.get("status", "unknown")
        if status == "completed":
            print(f"[{self.location}] OpenMC completed: TBR={result['tbr']:.3f} ({result.get('particles', 0)} particles)")
        else:
            print(f"[{self.location}] Neutronics completed (fallback): TBR={result['tbr']:.3f}")

        return GlobusNeutronicsResult(
            tbr=result["tbr"],
            tbr_uncertainty=result.get("tbr_uncertainty", 0.01),
            heat_transport_efficiency=result.get("heat_transport_efficiency", 0.7),
            neutron_leakage=result.get("neutron_leakage", 0.1),
            li_density_g_cm3=result.get("li_density_g_cm3", 0.28),
            needs_multiplier=(result["tbr"] < 1.05),
            endpoint_id=self._endpoint_id,
            task_id=str(future.task_id) if hasattr(future, "task_id") else "",
            remote_status=result.get("status", "unknown"),
        )

    def run_transport_async(
        self,
        geometry: dict,
        source_energy_mev: float,
        particles: int,
        li6_enrichment: float,
        temperature_k: float,
        neutron_multiplier: str | None,
    ) -> "Future":
        """Submit neutronics calculation without waiting.

        Returns a Future that can be awaited later.
        """
        from src.compute.functions import run_openmc_neutronics

        executor = self._get_executor()
        blanket_thickness_cm = geometry.get("thickness_cm", 50.0)

        return executor.submit(
            run_openmc_neutronics,
            li6_enrichment=li6_enrichment,
            blanket_thickness_cm=blanket_thickness_cm,
            temperature_k=temperature_k,
            particles=particles,
            batches=self._batches,
        )

    def create_geometry(self, *args, **kwargs) -> dict:
        """Return the geometry parameter dict; OpenMC builds the model remotely.

        run_transport() reads thickness_cm from this dict, and the agent adds
        fields to it, so it must not be None.
        """
        from .surrogate_backend import SurrogateBackend

        return SurrogateBackend().create_geometry(*args, **kwargs)

    def calculate_criticality(self, *args, **kwargs) -> float:
        """Criticality calculation not implemented for fixed-source."""
        return 1.0

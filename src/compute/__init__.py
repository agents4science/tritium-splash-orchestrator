"""Globus Compute integration for remote HPC execution.

This module provides distributed execution of expensive physics computations
(OpenMC, MACE, PySCF) on Polaris at Argonne via Globus Compute.

Architecture:
    Local Machine          Polaris (via Globus Compute)
    ┌─────────────┐       ┌──────────────────────────┐
    │  Director   │       │  OpenMC neutronics       │
    │  LLM calls  │  ───► │  MACE chemistry          │
    │  Orchestr.  │  ◄─── │  PySCF quantum           │
    └─────────────┘       └──────────────────────────┘

Setup:
    1. Install: pip install globus-compute-sdk
    2. Login: globus-compute-endpoint login
    3. Configure endpoint: globus-compute-endpoint configure polaris
    4. Start endpoint on Polaris: globus-compute-endpoint start polaris
    5. Set endpoint UUID: export GLOBUS_COMPUTE_ENDPOINT=<uuid>

Usage:
    from src.compute import get_executor, submit_neutronics

    with get_executor() as executor:
        future = submit_neutronics(executor, li6_enrichment=0.30, ...)
        result = future.result()
"""

import os
import warnings

# Suppress Globus Compute SDK warning about Python/Dill version differences
# We handle this via CombinedCode serializer and subprocess execution
warnings.filterwarnings(
    "ignore",
    message="Environment differences detected",
    category=UserWarning,
    module="globus_compute_sdk"
)
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from globus_compute_sdk import Executor

# Environment variable for endpoint UUID
ENDPOINT_ENV_VAR = "GLOBUS_COMPUTE_ENDPOINT"

# Environment variable for PBS/scheduler account (e.g., for Sophia MEP)
ACCOUNT_ENV_VAR = "GLOBUS_COMPUTE_ACCOUNT"

# Default endpoint (set after configuring on Polaris)
DEFAULT_ENDPOINT = None


def get_endpoint_id() -> str | None:
    """Get the Globus Compute endpoint UUID from environment."""
    return os.environ.get(ENDPOINT_ENV_VAR, DEFAULT_ENDPOINT)


def get_user_endpoint_config() -> dict | None:
    """Get user endpoint config (e.g., PBS account) from environment."""
    account = os.environ.get(ACCOUNT_ENV_VAR)
    if account:
        return {"account": account}
    return None


def is_available() -> bool:
    """Check if Globus Compute is available and configured."""
    try:
        import globus_compute_sdk
        endpoint_id = get_endpoint_id()
        return endpoint_id is not None
    except ImportError:
        return False


def get_executor() -> "Executor":
    """Get a Globus Compute executor for the configured endpoint.

    Returns:
        Executor configured for the Polaris endpoint

    Raises:
        RuntimeError: If endpoint is not configured
        ImportError: If globus-compute-sdk is not installed
    """
    from globus_compute_sdk import Executor
    from globus_compute_sdk.serialize import ComputeSerializer, CombinedCode

    endpoint_id = get_endpoint_id()
    if not endpoint_id:
        raise RuntimeError(
            f"Globus Compute endpoint not configured. "
            f"Set {ENDPOINT_ENV_VAR} environment variable."
        )

    user_config = get_user_endpoint_config()
    executor = Executor(endpoint_id=endpoint_id, user_endpoint_config=user_config)
    # Use CombinedCode serializer for cross-Python-version compatibility
    # (sends source code instead of bytecode)
    executor.serializer = ComputeSerializer(strategy_code=CombinedCode())
    return executor


# Import remote functions for convenient access
from .functions import (
    run_openmc_neutronics,
    run_mace_chemistry,
    run_pyscf_quantum,
)

__all__ = [
    "get_executor",
    "get_endpoint_id",
    "get_user_endpoint_config",
    "is_available",
    "run_openmc_neutronics",
    "run_mace_chemistry",
    "run_pyscf_quantum",
]

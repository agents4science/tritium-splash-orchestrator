"""Neutronics computation backends with configurable selection.

This module provides a pluggable backend system for neutronics calculations,
allowing the same workflow code to run with either surrogate physics (fast,
for development) or real Monte Carlo (accurate, for production/HPC).

Usage:
    from src.backends import get_backend

    # Uses SPLASH_NEUTRONICS_BACKEND environment variable (default: surrogate)
    backend = get_backend()

    # Or configure explicitly
    configure_backend("openmc")
    backend = get_backend()

Environment Variables:
    SPLASH_NEUTRONICS_BACKEND: "surrogate" (default) or "openmc"
    OPENMC_CROSS_SECTIONS: Path to OpenMC nuclear data (required for OpenMC)

Example (local development):
    export SPLASH_NEUTRONICS_BACKEND=surrogate
    python -m src.main --beck --max-cycles 5

Example (Polaris HPC):
    module load openmc
    export SPLASH_NEUTRONICS_BACKEND=openmc
    export OPENMC_CROSS_SECTIONS=/path/to/cross_sections.xml
    python -m src.main --beck --max-cycles 5
"""

import os
from typing import Literal

from .base import NeutronicsBackend, TransportResult
from .surrogate_backend import SurrogateBackend

__all__ = [
    "NeutronicsBackend",
    "TransportResult",
    "SurrogateBackend",
    "get_backend",
    "configure_backend",
    "is_openmc_available",
]

# Module-level state
_configured_backend: str | None = None
_backend_instance: NeutronicsBackend | None = None


def is_openmc_available() -> bool:
    """Check if OpenMC is installed and nuclear data is configured.

    Returns:
        True if OpenMC can be used, False otherwise
    """
    try:
        from .openmc_backend import OpenMCBackend

        return OpenMCBackend().is_available()
    except ImportError:
        return False


def configure_backend(
    backend: Literal["surrogate", "openmc", "auto"] = "auto",
    **kwargs,
) -> str:
    """Configure which backend to use.

    Args:
        backend: Backend name, or "auto" to detect based on availability
        **kwargs: Backend-specific configuration (passed to backend init)

    Returns:
        Name of the configured backend
    """
    global _configured_backend, _backend_instance

    if backend == "auto":
        # Use OpenMC if available, otherwise fall back to surrogate
        backend = "openmc" if is_openmc_available() else "surrogate"

    _configured_backend = backend
    _backend_instance = None  # Reset cached instance

    return backend


def get_backend(backend: str | None = None) -> NeutronicsBackend:
    """Get or create the configured backend instance.

    Backend selection priority:
    1. Explicit `backend` argument
    2. Value set by configure_backend()
    3. SPLASH_NEUTRONICS_BACKEND environment variable
    4. Default: "surrogate"

    Args:
        backend: Override backend selection (None = use configured/env)

    Returns:
        NeutronicsBackend instance
    """
    global _backend_instance

    # Determine which backend to use
    backend_name = (
        backend
        or _configured_backend
        or os.environ.get("SPLASH_NEUTRONICS_BACKEND", "surrogate").lower()
    )

    # Return cached instance if same backend
    if _backend_instance is not None and _backend_instance.name == backend_name:
        return _backend_instance

    # Create new instance
    if backend_name == "openmc":
        try:
            from .openmc_backend import OpenMCBackend

            _backend_instance = OpenMCBackend()
            if not _backend_instance.is_available():
                print(
                    "[Backend] WARNING: OpenMC requested but not available "
                    "(missing library or nuclear data), falling back to surrogate"
                )
                _backend_instance = SurrogateBackend()
        except ImportError:
            print(
                "[Backend] WARNING: OpenMC backend not found, "
                "falling back to surrogate"
            )
            _backend_instance = SurrogateBackend()
    else:
        _backend_instance = SurrogateBackend()

    print(f"[Backend] Using {_backend_instance.name} neutronics backend")
    return _backend_instance


def reset_backend() -> None:
    """Reset backend instance (useful for testing).

    Clears the cached backend instance so the next get_backend() call
    will create a fresh instance.
    """
    global _backend_instance, _configured_backend
    _backend_instance = None
    _configured_backend = None

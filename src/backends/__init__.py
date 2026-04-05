"""Configurable backends for neutronics, chemistry, quantum, and data.

This module provides pluggable backend systems for physics calculations,
allowing the same workflow code to run with either surrogate physics (fast,
for development) or real simulation codes (accurate, for production/HPC).

Configuration:
    Backends are configured via splash.yaml or environment variables.
    Each backend has two settings:
    - type: What code to run (surrogate, real, or specific: openmc, mace, pyscf, mp)
    - site: Where to run it (local, sophia, polaris)

    See src/config.py for full configuration documentation.

Example splash.yaml:
    backends:
      neutronics:
        type: real
        site: sophia
      chemistry:
        type: real
        site: sophia

Example environment variables:
    SPLASH_NEUTRONICS_TYPE=real
    SPLASH_NEUTRONICS_SITE=sophia
    SPLASH_CHEMISTRY_TYPE=real
    SPLASH_CHEMISTRY_SITE=sophia

Legacy environment variables (still supported):
    SPLASH_NEUTRONICS_BACKEND=globus  # Maps to type=real, site=sophia
    GLOBUS_COMPUTE_ENDPOINT=<uuid>
"""

import os
from typing import Literal

# Configuration
from ..config import (
    get_config,
    get_backend_config,
    get_site_config,
    is_remote,
    reset_config,
    load_config,
)

# Neutronics backends
from .base import NeutronicsBackend, TransportResult
from .surrogate_backend import SurrogateBackend

# Chemistry backends
from .chemistry_base import ChemistryBackend, ChemistryResult, AdditiveResult
from .chemistry_surrogate import SurrogateChemistryBackend

# Quantum backends
from .quantum_base import QuantumBackend, QuantumResult, ClusterResult
from .quantum_surrogate import SurrogateQuantumBackend

# Data backends
from .data_base import DataBackend, MaterialRecord, PhaseDiagramData, ExperimentRecord
from .data_surrogate import SurrogateDataBackend

__all__ = [
    # Neutronics
    "NeutronicsBackend",
    "TransportResult",
    "SurrogateBackend",
    "get_backend",
    "configure_backend",
    "is_openmc_available",
    "is_globus_available",
    "reset_backend",
    # Chemistry
    "ChemistryBackend",
    "ChemistryResult",
    "AdditiveResult",
    "SurrogateChemistryBackend",
    "get_chemistry_backend",
    "configure_chemistry_backend",
    "is_mace_available",
    "reset_chemistry_backend",
    # Quantum
    "QuantumBackend",
    "QuantumResult",
    "ClusterResult",
    "SurrogateQuantumBackend",
    "get_quantum_backend",
    "configure_quantum_backend",
    "is_pyscf_available",
    "reset_quantum_backend",
    # Data
    "DataBackend",
    "MaterialRecord",
    "PhaseDiagramData",
    "ExperimentRecord",
    "SurrogateDataBackend",
    "get_data_backend",
    "configure_data_backend",
    "is_mp_available",
    "reset_data_backend",
]


# =============================================================================
# Availability Checks
# =============================================================================

def is_globus_available() -> bool:
    """Check if Globus Compute is available and endpoint is configured."""
    try:
        from globus_compute_sdk import Executor
        config = get_config()
        return len(config.sites) > 0
    except ImportError:
        return False


def is_openmc_available() -> bool:
    """Check if OpenMC is installed and nuclear data is configured."""
    try:
        from .openmc_backend import OpenMCBackend
        return OpenMCBackend().is_available()
    except ImportError:
        return False


def is_mace_available() -> bool:
    """Check if MACE is installed."""
    try:
        import mace
        return True
    except ImportError:
        return False


def is_pyscf_available() -> bool:
    """Check if PySCF is installed."""
    try:
        import pyscf
        return True
    except ImportError:
        return False


def is_mp_available() -> bool:
    """Check if Materials Project API is available."""
    try:
        from mp_api.client import MPRester
        return True
    except ImportError:
        return False


# =============================================================================
# Neutronics Backend Management
# =============================================================================

_neutronics_backend_instance: NeutronicsBackend | None = None


def configure_backend(
    backend_type: Literal["surrogate", "real", "openmc", "auto"] = "auto",
    site: Literal["local", "sophia", "polaris"] = "local",
) -> tuple[str, str]:
    """Configure which neutronics backend to use.

    Args:
        backend_type: What code to run
        site: Where to run it

    Returns:
        Tuple of (resolved_type, resolved_site)
    """
    global _neutronics_backend_instance
    _neutronics_backend_instance = None

    if backend_type == "auto":
        if site != "local" and is_globus_available():
            backend_type = "real"
        elif is_openmc_available():
            backend_type = "openmc"
        else:
            backend_type = "surrogate"

    # Store in environment for consistency
    os.environ["SPLASH_NEUTRONICS_TYPE"] = backend_type
    os.environ["SPLASH_NEUTRONICS_SITE"] = site
    reset_config()

    return backend_type, site


def get_backend() -> NeutronicsBackend:
    """Get or create the configured neutronics backend instance.

    Configuration priority:
    1. Environment variables (SPLASH_NEUTRONICS_TYPE, SPLASH_NEUTRONICS_SITE)
    2. Config file (splash.yaml)
    3. Defaults (surrogate, local)
    """
    global _neutronics_backend_instance

    if _neutronics_backend_instance is not None:
        return _neutronics_backend_instance

    config = get_backend_config("neutronics")
    backend_type = config.type
    site = config.site

    # Normalize "real" to specific backend
    if backend_type == "real":
        backend_type = "openmc"

    # Remote execution
    if site != "local":
        site_config = get_site_config(site)
        if site_config and site_config.endpoint:
            try:
                from .globus_neutronics import GlobusNeutronicsBackend
                _neutronics_backend_instance = GlobusNeutronicsBackend(
                    endpoint_id=site_config.endpoint,
                    site_name=site,
                )
                if _neutronics_backend_instance.is_available():
                    print(f"[Backend] Neutronics: openmc @ {site}")
                    return _neutronics_backend_instance
                else:
                    print(f"[Backend] WARNING: Globus Compute not available for {site}, falling back to surrogate")
            except ImportError:
                print("[Backend] WARNING: Globus Compute SDK not found, falling back to surrogate")
        else:
            print(f"[Backend] WARNING: Site '{site}' not configured, falling back to surrogate")

    # Local execution
    if backend_type == "openmc":
        try:
            from .openmc_backend import OpenMCBackend
            _neutronics_backend_instance = OpenMCBackend()
            if _neutronics_backend_instance.is_available():
                print("[Backend] Neutronics: openmc @ local")
                return _neutronics_backend_instance
            else:
                print("[Backend] WARNING: OpenMC not available, falling back to surrogate")
        except ImportError:
            print("[Backend] WARNING: OpenMC not found, falling back to surrogate")

    # Fallback to surrogate
    _neutronics_backend_instance = SurrogateBackend()
    print("[Backend] Neutronics: surrogate @ local")
    return _neutronics_backend_instance


def reset_backend() -> None:
    """Reset neutronics backend instance."""
    global _neutronics_backend_instance
    _neutronics_backend_instance = None


# =============================================================================
# Chemistry Backend Management
# =============================================================================

_chemistry_backend_instance: ChemistryBackend | None = None


def configure_chemistry_backend(
    backend_type: Literal["surrogate", "real", "mace", "auto"] = "auto",
    site: Literal["local", "sophia", "polaris"] = "local",
) -> tuple[str, str]:
    """Configure which chemistry backend to use."""
    global _chemistry_backend_instance
    _chemistry_backend_instance = None

    if backend_type == "auto":
        if site != "local" and is_globus_available():
            backend_type = "real"
        elif is_mace_available():
            backend_type = "mace"
        else:
            backend_type = "surrogate"

    os.environ["SPLASH_CHEMISTRY_TYPE"] = backend_type
    os.environ["SPLASH_CHEMISTRY_SITE"] = site
    reset_config()

    return backend_type, site


def get_chemistry_backend() -> ChemistryBackend:
    """Get or create the configured chemistry backend instance."""
    global _chemistry_backend_instance

    if _chemistry_backend_instance is not None:
        return _chemistry_backend_instance

    config = get_backend_config("chemistry")
    backend_type = config.type
    site = config.site

    if backend_type == "real":
        backend_type = "mace"

    # Remote execution
    if site != "local":
        site_config = get_site_config(site)
        if site_config and site_config.endpoint:
            try:
                from .globus_chemistry import GlobusChemistryBackend
                _chemistry_backend_instance = GlobusChemistryBackend(
                    endpoint_id=site_config.endpoint,
                    site_name=site,
                )
                if _chemistry_backend_instance.is_available():
                    print(f"[Backend] Chemistry: mace @ {site}")
                    return _chemistry_backend_instance
                else:
                    print(f"[Backend] WARNING: Globus Compute not available for {site}, falling back to surrogate")
            except ImportError:
                print("[Backend] WARNING: Globus Compute SDK not found, falling back to surrogate")
        else:
            print(f"[Backend] WARNING: Site '{site}' not configured, falling back to surrogate")

    # Local execution
    if backend_type == "mace":
        try:
            from .chemistry_mace import MACEChemistryBackend
            _chemistry_backend_instance = MACEChemistryBackend()
            if _chemistry_backend_instance.is_available():
                print("[Backend] Chemistry: mace @ local")
                return _chemistry_backend_instance
            else:
                print("[Backend] WARNING: MACE not available, falling back to surrogate")
        except ImportError:
            print("[Backend] WARNING: MACE not found, falling back to surrogate")

    # Fallback
    _chemistry_backend_instance = SurrogateChemistryBackend()
    print("[Backend] Chemistry: surrogate @ local")
    return _chemistry_backend_instance


def reset_chemistry_backend() -> None:
    """Reset chemistry backend instance."""
    global _chemistry_backend_instance
    _chemistry_backend_instance = None


# =============================================================================
# Quantum Backend Management
# =============================================================================

_quantum_backend_instance: QuantumBackend | None = None


def configure_quantum_backend(
    backend_type: Literal["surrogate", "real", "pyscf", "auto"] = "auto",
    site: Literal["local", "sophia", "polaris"] = "local",
) -> tuple[str, str]:
    """Configure which quantum backend to use."""
    global _quantum_backend_instance
    _quantum_backend_instance = None

    if backend_type == "auto":
        if site != "local" and is_globus_available():
            backend_type = "real"
        elif is_pyscf_available():
            backend_type = "pyscf"
        else:
            backend_type = "surrogate"

    os.environ["SPLASH_QUANTUM_TYPE"] = backend_type
    os.environ["SPLASH_QUANTUM_SITE"] = site
    reset_config()

    return backend_type, site


def get_quantum_backend() -> QuantumBackend:
    """Get or create the configured quantum backend instance."""
    global _quantum_backend_instance

    if _quantum_backend_instance is not None:
        return _quantum_backend_instance

    config = get_backend_config("quantum")
    backend_type = config.type
    site = config.site

    if backend_type == "real":
        backend_type = "pyscf"

    # Remote execution
    if site != "local":
        site_config = get_site_config(site)
        if site_config and site_config.endpoint:
            try:
                from .globus_quantum import GlobusQuantumBackend
                _quantum_backend_instance = GlobusQuantumBackend(
                    endpoint_id=site_config.endpoint,
                    site_name=site,
                )
                if _quantum_backend_instance.is_available():
                    print(f"[Backend] Quantum: pyscf @ {site}")
                    return _quantum_backend_instance
                else:
                    print(f"[Backend] WARNING: Globus Compute not available for {site}, falling back to surrogate")
            except ImportError:
                print("[Backend] WARNING: Globus Compute SDK not found, falling back to surrogate")
        else:
            print(f"[Backend] WARNING: Site '{site}' not configured, falling back to surrogate")

    # Local execution
    if backend_type == "pyscf":
        try:
            from .quantum_pyscf import PySCFQuantumBackend
            _quantum_backend_instance = PySCFQuantumBackend()
            if _quantum_backend_instance.is_available():
                print("[Backend] Quantum: pyscf @ local")
                return _quantum_backend_instance
            else:
                print("[Backend] WARNING: PySCF not available, falling back to surrogate")
        except ImportError:
            print("[Backend] WARNING: PySCF not found, falling back to surrogate")

    # Fallback
    _quantum_backend_instance = SurrogateQuantumBackend()
    print("[Backend] Quantum: surrogate @ local")
    return _quantum_backend_instance


def reset_quantum_backend() -> None:
    """Reset quantum backend instance."""
    global _quantum_backend_instance
    _quantum_backend_instance = None


# =============================================================================
# Data Backend Management
# =============================================================================

_data_backend_instance: DataBackend | None = None


def configure_data_backend(
    backend_type: Literal["surrogate", "real", "mp", "auto"] = "auto",
    site: Literal["local"] = "local",  # Data is always local (API calls)
) -> tuple[str, str]:
    """Configure which data backend to use."""
    global _data_backend_instance
    _data_backend_instance = None

    if backend_type == "auto":
        backend_type = "mp" if is_mp_available() else "surrogate"

    os.environ["SPLASH_DATA_TYPE"] = backend_type
    os.environ["SPLASH_DATA_SITE"] = site
    reset_config()

    return backend_type, site


def get_data_backend() -> DataBackend:
    """Get or create the configured data backend instance."""
    global _data_backend_instance

    if _data_backend_instance is not None:
        return _data_backend_instance

    config = get_backend_config("data")
    backend_type = config.type

    if backend_type in ("real", "mp"):
        try:
            from .data_mp import MaterialsProjectBackend
            _data_backend_instance = MaterialsProjectBackend()
            if _data_backend_instance.is_available():
                print("[Backend] Data: materials_project @ local")
                return _data_backend_instance
            else:
                print("[Backend] WARNING: Materials Project not available, falling back to surrogate")
        except ImportError:
            print("[Backend] WARNING: mp-api not found, falling back to surrogate")

    # Fallback
    _data_backend_instance = SurrogateDataBackend()
    print("[Backend] Data: surrogate @ local")
    return _data_backend_instance


def reset_data_backend() -> None:
    """Reset data backend instance."""
    global _data_backend_instance
    _data_backend_instance = None


# =============================================================================
# Convenience Functions
# =============================================================================

def reset_all_backends() -> None:
    """Reset all backend instances and configuration."""
    reset_backend()
    reset_chemistry_backend()
    reset_quantum_backend()
    reset_data_backend()
    reset_config()

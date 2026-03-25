"""Configurable backends for neutronics, chemistry, quantum, and data.

This module provides pluggable backend systems for physics calculations,
allowing the same workflow code to run with either surrogate physics (fast,
for development) or real simulation codes (accurate, for production/HPC).

Neutronics Backends:
    - surrogate: BeckPhysicsModel (default, instant)
    - openmc: Real Monte Carlo neutron transport
    - globus: OpenMC on Polaris via Globus Compute

Chemistry Backends:
    - surrogate: BeckPhysicsModel (default, instant)
    - mace: MACE neural network potential with Arrhenius kinetics
    - globus: MACE on Polaris GPUs via Globus Compute

Quantum Backends:
    - surrogate: BeckPhysicsModel (default, instant)
    - pyscf: PySCF CCSD(T) for accurate energy corrections
    - globus: PySCF on Polaris via Globus Compute

Data Backends:
    - surrogate: In-memory catalog (default, instant)
    - mp: Materials Project API for real material data

Usage:
    from src.backends import (
        get_backend, get_chemistry_backend,
        get_quantum_backend, get_data_backend
    )

    # Neutronics (uses SPLASH_NEUTRONICS_BACKEND env var)
    neutronics = get_backend()

    # Chemistry (uses SPLASH_CHEMISTRY_BACKEND env var)
    chemistry = get_chemistry_backend()

    # Quantum (uses SPLASH_QUANTUM_BACKEND env var)
    quantum = get_quantum_backend()

    # Data (uses SPLASH_DATA_BACKEND env var)
    data = get_data_backend()

Environment Variables:
    SPLASH_NEUTRONICS_BACKEND: "surrogate" (default), "openmc", or "globus"
    SPLASH_CHEMISTRY_BACKEND: "surrogate" (default), "mace", or "globus"
    SPLASH_QUANTUM_BACKEND: "surrogate" (default), "pyscf", or "globus"
    SPLASH_DATA_BACKEND: "surrogate" (default) or "mp"
    GLOBUS_COMPUTE_ENDPOINT: UUID of Globus Compute endpoint (for "globus" backends)
    OPENMC_CROSS_SECTIONS: Path to OpenMC nuclear data
    MACE_MODEL_PATH: Path to MACE model checkpoint
    MP_API_KEY: Materials Project API key

Example (local development):
    python -m src.main --beck --max-cycles 5

Example (local with MACE):
    SPLASH_CHEMISTRY_BACKEND=mace python -m src.main --beck --max-cycles 5

Example (Polaris via Globus Compute):
    export GLOBUS_COMPUTE_ENDPOINT=<your-endpoint-uuid>
    export SPLASH_NEUTRONICS_BACKEND=globus
    export SPLASH_CHEMISTRY_BACKEND=globus
    export SPLASH_QUANTUM_BACKEND=globus
    python -m src.main --beck --max-cycles 5
"""

import os
from typing import Literal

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
# Globus Compute Availability
# =============================================================================

def is_globus_available() -> bool:
    """Check if Globus Compute is available and endpoint is configured."""
    try:
        from src.compute import is_available
        return is_available()
    except ImportError:
        return False

# =============================================================================
# Neutronics Backend Management
# =============================================================================

_configured_neutronics_backend: str | None = None
_neutronics_backend_instance: NeutronicsBackend | None = None


def is_openmc_available() -> bool:
    """Check if OpenMC is installed and nuclear data is configured."""
    try:
        from .openmc_backend import OpenMCBackend
        return OpenMCBackend().is_available()
    except ImportError:
        return False


def configure_backend(
    backend: Literal["surrogate", "openmc", "globus", "auto"] = "auto",
    **kwargs,
) -> str:
    """Configure which neutronics backend to use."""
    global _configured_neutronics_backend, _neutronics_backend_instance

    if backend == "auto":
        if is_globus_available():
            backend = "globus"
        elif is_openmc_available():
            backend = "openmc"
        else:
            backend = "surrogate"

    _configured_neutronics_backend = backend
    _neutronics_backend_instance = None
    return backend


def get_backend(backend: str | None = None) -> NeutronicsBackend:
    """Get or create the configured neutronics backend instance.

    Backend selection priority:
    1. Explicit `backend` argument
    2. Value set by configure_backend()
    3. SPLASH_NEUTRONICS_BACKEND environment variable
    4. Default: "surrogate"
    """
    global _neutronics_backend_instance

    backend_name = (
        backend
        or _configured_neutronics_backend
        or os.environ.get("SPLASH_NEUTRONICS_BACKEND", "surrogate").lower()
    )

    if _neutronics_backend_instance is not None and _neutronics_backend_instance.name == backend_name:
        return _neutronics_backend_instance

    if backend_name == "globus":
        try:
            from .globus_neutronics import GlobusNeutronicsBackend
            _neutronics_backend_instance = GlobusNeutronicsBackend()
            if not _neutronics_backend_instance.is_available():
                print("[Backend] WARNING: Globus Compute not available, falling back to surrogate")
                _neutronics_backend_instance = SurrogateBackend()
        except ImportError:
            print("[Backend] WARNING: Globus Compute SDK not found, falling back to surrogate")
            _neutronics_backend_instance = SurrogateBackend()
    elif backend_name == "openmc":
        try:
            from .openmc_backend import OpenMCBackend
            _neutronics_backend_instance = OpenMCBackend()
            if not _neutronics_backend_instance.is_available():
                print("[Backend] WARNING: OpenMC not available, falling back to surrogate")
                _neutronics_backend_instance = SurrogateBackend()
        except ImportError:
            print("[Backend] WARNING: OpenMC not found, falling back to surrogate")
            _neutronics_backend_instance = SurrogateBackend()
    else:
        _neutronics_backend_instance = SurrogateBackend()

    print(f"[Backend] Using {_neutronics_backend_instance.name} neutronics backend")
    return _neutronics_backend_instance


def reset_backend() -> None:
    """Reset neutronics backend instance."""
    global _neutronics_backend_instance, _configured_neutronics_backend
    _neutronics_backend_instance = None
    _configured_neutronics_backend = None


# =============================================================================
# Chemistry Backend Management
# =============================================================================

_configured_chemistry_backend: str | None = None
_chemistry_backend_instance: ChemistryBackend | None = None


def is_mace_available() -> bool:
    """Check if MACE is installed."""
    try:
        import mace
        return True
    except ImportError:
        return False


def configure_chemistry_backend(
    backend: Literal["surrogate", "mace", "globus", "auto"] = "auto",
    **kwargs,
) -> str:
    """Configure which chemistry backend to use."""
    global _configured_chemistry_backend, _chemistry_backend_instance

    if backend == "auto":
        if is_globus_available():
            backend = "globus"
        elif is_mace_available():
            backend = "mace"
        else:
            backend = "surrogate"

    _configured_chemistry_backend = backend
    _chemistry_backend_instance = None
    return backend


def get_chemistry_backend(backend: str | None = None) -> ChemistryBackend:
    """Get or create the configured chemistry backend instance.

    Backend selection priority:
    1. Explicit `backend` argument
    2. Value set by configure_chemistry_backend()
    3. SPLASH_CHEMISTRY_BACKEND environment variable
    4. Default: "surrogate"
    """
    global _chemistry_backend_instance

    backend_name = (
        backend
        or _configured_chemistry_backend
        or os.environ.get("SPLASH_CHEMISTRY_BACKEND", "surrogate").lower()
    )

    if _chemistry_backend_instance is not None and _chemistry_backend_instance.name == backend_name:
        return _chemistry_backend_instance

    if backend_name == "globus":
        try:
            from .globus_chemistry import GlobusChemistryBackend
            _chemistry_backend_instance = GlobusChemistryBackend()
            if not _chemistry_backend_instance.is_available():
                print("[Backend] WARNING: Globus Compute not available, falling back to surrogate")
                _chemistry_backend_instance = SurrogateChemistryBackend()
        except ImportError:
            print("[Backend] WARNING: Globus Compute SDK not found, falling back to surrogate")
            _chemistry_backend_instance = SurrogateChemistryBackend()
    elif backend_name == "mace":
        try:
            from .chemistry_mace import MACEChemistryBackend
            _chemistry_backend_instance = MACEChemistryBackend()
            if not _chemistry_backend_instance.is_available():
                print("[Backend] WARNING: MACE not available, falling back to surrogate")
                _chemistry_backend_instance = SurrogateChemistryBackend()
        except ImportError:
            print("[Backend] WARNING: MACE not found, falling back to surrogate")
            _chemistry_backend_instance = SurrogateChemistryBackend()
    else:
        _chemistry_backend_instance = SurrogateChemistryBackend()

    print(f"[Backend] Using {_chemistry_backend_instance.name} chemistry backend")
    return _chemistry_backend_instance


def reset_chemistry_backend() -> None:
    """Reset chemistry backend instance."""
    global _chemistry_backend_instance, _configured_chemistry_backend
    _chemistry_backend_instance = None
    _configured_chemistry_backend = None


# =============================================================================
# Quantum Backend Management
# =============================================================================

_configured_quantum_backend: str | None = None
_quantum_backend_instance: QuantumBackend | None = None


def is_pyscf_available() -> bool:
    """Check if PySCF is installed."""
    try:
        import pyscf
        return True
    except ImportError:
        return False


def configure_quantum_backend(
    backend: Literal["surrogate", "pyscf", "globus", "auto"] = "auto",
    **kwargs,
) -> str:
    """Configure which quantum backend to use."""
    global _configured_quantum_backend, _quantum_backend_instance

    if backend == "auto":
        if is_globus_available():
            backend = "globus"
        elif is_pyscf_available():
            backend = "pyscf"
        else:
            backend = "surrogate"

    _configured_quantum_backend = backend
    _quantum_backend_instance = None
    return backend


def get_quantum_backend(backend: str | None = None) -> QuantumBackend:
    """Get or create the configured quantum backend instance.

    Backend selection priority:
    1. Explicit `backend` argument
    2. Value set by configure_quantum_backend()
    3. SPLASH_QUANTUM_BACKEND environment variable
    4. Default: "surrogate"
    """
    global _quantum_backend_instance

    backend_name = (
        backend
        or _configured_quantum_backend
        or os.environ.get("SPLASH_QUANTUM_BACKEND", "surrogate").lower()
    )

    if _quantum_backend_instance is not None and _quantum_backend_instance.name == backend_name:
        return _quantum_backend_instance

    if backend_name == "globus":
        try:
            from .globus_quantum import GlobusQuantumBackend
            _quantum_backend_instance = GlobusQuantumBackend()
            if not _quantum_backend_instance.is_available():
                print("[Backend] WARNING: Globus Compute not available, falling back to surrogate")
                _quantum_backend_instance = SurrogateQuantumBackend()
        except ImportError:
            print("[Backend] WARNING: Globus Compute SDK not found, falling back to surrogate")
            _quantum_backend_instance = SurrogateQuantumBackend()
    elif backend_name == "pyscf":
        try:
            from .quantum_pyscf import PySCFQuantumBackend
            _quantum_backend_instance = PySCFQuantumBackend()
            if not _quantum_backend_instance.is_available():
                print("[Backend] WARNING: PySCF not available, falling back to surrogate")
                _quantum_backend_instance = SurrogateQuantumBackend()
        except ImportError:
            print("[Backend] WARNING: PySCF not found, falling back to surrogate")
            _quantum_backend_instance = SurrogateQuantumBackend()
    else:
        _quantum_backend_instance = SurrogateQuantumBackend()

    print(f"[Backend] Using {_quantum_backend_instance.name} quantum backend")
    return _quantum_backend_instance


def reset_quantum_backend() -> None:
    """Reset quantum backend instance."""
    global _quantum_backend_instance, _configured_quantum_backend
    _quantum_backend_instance = None
    _configured_quantum_backend = None


# =============================================================================
# Data Backend Management
# =============================================================================

_configured_data_backend: str | None = None
_data_backend_instance: DataBackend | None = None


def is_mp_available() -> bool:
    """Check if Materials Project API is available."""
    try:
        from mp_api.client import MPRester
        return True
    except ImportError:
        return False


def configure_data_backend(
    backend: Literal["surrogate", "mp", "auto"] = "auto",
    **kwargs,
) -> str:
    """Configure which data backend to use."""
    global _configured_data_backend, _data_backend_instance

    if backend == "auto":
        backend = "mp" if is_mp_available() else "surrogate"

    _configured_data_backend = backend
    _data_backend_instance = None
    return backend


def get_data_backend(backend: str | None = None) -> DataBackend:
    """Get or create the configured data backend instance.

    Backend selection priority:
    1. Explicit `backend` argument
    2. Value set by configure_data_backend()
    3. SPLASH_DATA_BACKEND environment variable
    4. Default: "surrogate"
    """
    global _data_backend_instance

    backend_name = (
        backend
        or _configured_data_backend
        or os.environ.get("SPLASH_DATA_BACKEND", "surrogate").lower()
    )

    if _data_backend_instance is not None and _data_backend_instance.name == backend_name:
        return _data_backend_instance

    if backend_name == "mp":
        try:
            from .data_mp import MaterialsProjectBackend
            _data_backend_instance = MaterialsProjectBackend()
            if not _data_backend_instance.is_available():
                print("[Backend] WARNING: Materials Project not available, falling back to surrogate")
                _data_backend_instance = SurrogateDataBackend()
        except ImportError:
            print("[Backend] WARNING: mp-api not found, falling back to surrogate")
            _data_backend_instance = SurrogateDataBackend()
    else:
        _data_backend_instance = SurrogateDataBackend()

    print(f"[Backend] Using {_data_backend_instance.name} data backend")
    return _data_backend_instance


def reset_data_backend() -> None:
    """Reset data backend instance."""
    global _data_backend_instance, _configured_data_backend
    _data_backend_instance = None
    _configured_data_backend = None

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
    get_agent_placement,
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

# Quantum-features precomputed table (schema-only interface + fixture)
from .quantum_features import create_quantum_features_store

# MLP pipeline backends (DFT labeling, MLFF training, MD, delta learning)
from .dft_base import DFTBackend, DFTLabelingResult
from .mlff_base import MLFFBackend, TrainingResult
from .md_base import MDBackend, MDResult
from .delta_base import DeltaLearningBackend, DeltaCorrectionResult

__all__ = [
    "backend_metrics",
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
    # Quantum-features table (schema-only)
    "create_quantum_features_store",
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
    # DFT labeling
    "DFTBackend",
    "DFTLabelingResult",
    "get_dft_backend",
    "reset_dft_backend",
    # MLFF training
    "MLFFBackend",
    "TrainingResult",
    "get_mlff_backend",
    "reset_mlff_backend",
    # MD
    "MDBackend",
    "MDResult",
    "get_md_backend",
    "reset_md_backend",
    # Delta learning
    "DeltaLearningBackend",
    "DeltaCorrectionResult",
    "get_delta_backend",
    "reset_delta_backend",
]


def backend_metrics(requested_backend: str, result: TransportResult | ChemistryResult) -> dict[str, str]:
    """Describe the individual result without changing the shared backend."""
    if result.surrogate_reason is None:
        return {"backend": requested_backend}
    return {
        "backend": "surrogate",
        "requested_backend": requested_backend,
        "surrogate_reason": result.surrogate_reason,
    }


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
    backend_type: Literal["surrogate", "real", "openmc", "shift", "auto"] = "auto",
    site: str = "local",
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
    config.validate_selection("neutronics")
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
    if backend_type == "shift":
        from .shift_backend import SHIFTNeutronicsBackend
        _neutronics_backend_instance = SHIFTNeutronicsBackend(
            table_path=get_backend_config("neutronics").options.get("table_path"),
        )
        print(f"[Backend] Neutronics: {_neutronics_backend_instance.name} @ local")
        return _neutronics_backend_instance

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
    site: str = "local",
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
    site: str = "local",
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
    backend_type: Literal["surrogate", "real", "mp", "mstdb", "auto"] = "auto",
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
    config.validate_selection("data")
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
# DFT Labeling Backend Management (MLP pipeline)
# =============================================================================

_dft_backend_instance: DFTBackend | None = None


def _site_gpu_vendor(site: str) -> str:
    site_config = get_site_config(site)
    return getattr(site_config, "gpu_vendor", "none") if site_config else "none"


def _device_for_vendor(vendor: str) -> str | None:
    """Default torch device string per site GPU vendor.

    ROCm torch masquerades as cuda; Intel PVC uses torch.xpu (experimental
    for mace-torch — Aurora configs may override with options.device).
    """
    return {"nvidia": "cuda", "amd": "cuda", "intel": "xpu"}.get(vendor)


def get_dft_backend() -> DFTBackend:
    """Get or create the configured DFT labeling backend instance."""
    global _dft_backend_instance

    if _dft_backend_instance is not None:
        return _dft_backend_instance

    config = get_backend_config("dft")
    backend_type = config.type
    site = config.site

    if backend_type == "real":
        backend_type = "cp2k"

    if backend_type == "vasp":
        from .dft_surrogate import VASPDFTBackendStub
        vendor = _site_gpu_vendor(site)
        supported = VASPDFTBackendStub.compatible_gpu_vendors or {vendor}
        if vendor == "none":
            # Undeclared vendor: warn but allow — validate_config escalates
            # only DECLARED amd/intel sites to a hard error.
            print(
                f"[Backend] WARNING: site {site!r} declares no gpu_vendor; VASP "
                "requires NVIDIA GPUs — proceeding with the VASP stub. Set "
                f"sites.{site}.gpu_vendor to enforce the guard."
            )
            _dft_backend_instance = VASPDFTBackendStub()
            print(f"[Backend] DFT: vasp-stub @ {site}")
            return _dft_backend_instance
        if vendor not in supported:
            print(
                f"[Backend] WARNING: VASP supports GPU vendors "
                f"{sorted(VASPDFTBackendStub.compatible_gpu_vendors)} but site "
                f"{site!r} has gpu_vendor={vendor!r}; falling back to surrogate DFT"
            )
        else:
            _dft_backend_instance = VASPDFTBackendStub()
            print(f"[Backend] DFT: vasp-stub @ {site}")
            return _dft_backend_instance

    # Tier-2 remote dispatch: DFT labels travel by value, so a locally-placed
    # ChemistryAgent may farm labeling to a remote endpoint. When the
    # ChemistryAgent itself is placed ON the site, the in-process CP2K branch
    # below is correct — remote dispatch would double-hop.
    if (
        backend_type == "cp2k"
        and site != "local"
        and get_agent_placement().chemistry != site
    ):
        site_config = get_site_config(site)
        if site_config and site_config.endpoint:
            try:
                from .globus_dft import GlobusDFTBackend
                backend = GlobusDFTBackend(
                    endpoint_id=site_config.endpoint,
                    site_name=site,
                    user_endpoint_config=site_config.user_endpoint_config,
                )
                if backend.is_available():
                    _dft_backend_instance = backend
                    print(f"[Backend] DFT: cp2k @ {site} (Globus Compute dispatch)")
                    return _dft_backend_instance
                print(f"[Backend] WARNING: Globus Compute not available for {site}, falling back to local CP2K/surrogate")
            except ImportError:
                print("[Backend] WARNING: Globus Compute SDK not found, falling back to local CP2K/surrogate")
        else:
            print(f"[Backend] WARNING: Site {site!r} has no endpoint for DFT dispatch, falling back to local CP2K/surrogate")

    if backend_type == "cp2k":
        try:
            from .dft_cp2k import CP2KDFTBackend
            backend = CP2KDFTBackend(options=config.options)
            if backend.is_available():
                _dft_backend_instance = backend
                print(f"[Backend] DFT: cp2k @ {site}")
                return _dft_backend_instance
            print("[Backend] WARNING: CP2K not available (need ase + CP2K_COMMAND), falling back to surrogate")
        except ImportError:
            print("[Backend] WARNING: ase not found, falling back to surrogate DFT")

    from .dft_surrogate import SurrogateDFTBackend
    _dft_backend_instance = SurrogateDFTBackend()
    return _dft_backend_instance


def reset_dft_backend() -> None:
    """Reset DFT backend instance."""
    global _dft_backend_instance
    _dft_backend_instance = None


# =============================================================================
# MLFF Training Backend Management (MLP pipeline)
# =============================================================================

_mlff_backend_instance: MLFFBackend | None = None


def get_mlff_backend() -> MLFFBackend:
    """Get or create the configured MLFF training backend instance."""
    global _mlff_backend_instance

    if _mlff_backend_instance is not None:
        return _mlff_backend_instance

    config = get_backend_config("mlff")
    backend_type = config.type
    site = config.site

    if backend_type == "real":
        backend_type = "mace"

    # Training and MD checkpoints are site-local: warn when they diverge.
    md_site = get_backend_config("md").site
    if site != md_site:
        print(
            f"[Backend] WARNING: mlff site ({site!r}) != md site ({md_site!r}); "
            "checkpoints are site-local — co-locate training and MD"
        )

    if backend_type == "mace":
        try:
            from .mlff_mace import MACETrainingBackend
            device = config.options.get("device") or _device_for_vendor(_site_gpu_vendor(site))
            backend = MACETrainingBackend(device=device, options=config.options)
            if backend.is_available():
                _mlff_backend_instance = backend
                print(f"[Backend] MLFF: mace @ {site} (device: {device or 'auto'})")
                return _mlff_backend_instance
            print("[Backend] WARNING: mace-torch not available, falling back to surrogate MLFF")
        except ImportError:
            print("[Backend] WARNING: mace-torch not found, falling back to surrogate MLFF")

    from .mlff_surrogate import SurrogateMLFFBackend
    _mlff_backend_instance = SurrogateMLFFBackend()
    return _mlff_backend_instance


def reset_mlff_backend() -> None:
    """Reset MLFF backend instance."""
    global _mlff_backend_instance
    _mlff_backend_instance = None


# =============================================================================
# MD Backend Management (MLP pipeline)
# =============================================================================

_md_backend_instance: MDBackend | None = None


def get_md_backend() -> MDBackend:
    """Get or create the configured MD backend instance."""
    global _md_backend_instance

    if _md_backend_instance is not None:
        return _md_backend_instance

    config = get_backend_config("md")
    backend_type = config.type
    site = config.site

    if backend_type == "real":
        backend_type = "lammps"

    if backend_type == "lammps":
        try:
            from .md_lammps import LAMMPSMDBackend
            backend = LAMMPSMDBackend(options=config.options)
            if backend.is_available():
                _md_backend_instance = backend
                print(f"[Backend] MD: lammps @ {site}")
                return _md_backend_instance
            print("[Backend] WARNING: LAMMPS (ML-MACE) not available, falling back to surrogate MD")
        except ImportError:
            print("[Backend] WARNING: lammps module not found, falling back to surrogate MD")

    if backend_type == "openmm":
        try:
            from .md_openmm import OpenMMMDBackend
            backend = OpenMMMDBackend(options=config.options)
            if backend.is_available():
                _md_backend_instance = backend
                print(f"[Backend] MD: openmm @ {site}")
                return _md_backend_instance
            print("[Backend] WARNING: openmm-ml not available, falling back to surrogate MD")
        except ImportError:
            print("[Backend] WARNING: openmm not found, falling back to surrogate MD")

    from .md_surrogate import SurrogateMDBackend
    _md_backend_instance = SurrogateMDBackend()
    return _md_backend_instance


def reset_md_backend() -> None:
    """Reset MD backend instance."""
    global _md_backend_instance
    _md_backend_instance = None


# =============================================================================
# Delta-Learning Backend Management (MLP pipeline)
# =============================================================================

_delta_backend_instance: DeltaLearningBackend | None = None


def get_delta_backend() -> DeltaLearningBackend:
    """Get or create the configured delta-learning backend instance."""
    global _delta_backend_instance

    if _delta_backend_instance is not None:
        return _delta_backend_instance

    config = get_backend_config("delta")
    backend_type = config.type

    if backend_type in ("real", "mp2", "pyscf"):
        from .quantum_mp2_delta import PySCFMP2DeltaBackend
        backend = PySCFMP2DeltaBackend(
            basis=config.options.get("basis", "sto-3g"),
        )
        if backend.is_available():
            _delta_backend_instance = backend
            print("[Backend] Delta: pyscf-mp2 @ local")
            return _delta_backend_instance
        print("[Backend] WARNING: PySCF not available, falling back to surrogate delta")

    if backend_type == "ornl_delta":
        # ORNL delta-learning code adapter slot — same signature, lower
        # priority per the collaborator email.
        print("[Backend] WARNING: ORNL delta code not yet integrated, falling back to surrogate delta")

    from .quantum_mp2_delta import SurrogateDeltaBackend
    _delta_backend_instance = SurrogateDeltaBackend()
    return _delta_backend_instance


def reset_delta_backend() -> None:
    """Reset delta-learning backend instance."""
    global _delta_backend_instance
    _delta_backend_instance = None


# =============================================================================
# Convenience Functions
# =============================================================================

def reset_all_backends() -> None:
    """Reset all backend instances and configuration."""
    reset_backend()
    reset_chemistry_backend()
    reset_quantum_backend()
    reset_data_backend()
    reset_dft_backend()
    reset_mlff_backend()
    reset_md_backend()
    reset_delta_backend()
    reset_config()

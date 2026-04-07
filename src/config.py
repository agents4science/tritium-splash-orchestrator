"""Configuration management for SPLASH.

Supports configuration via:
1. Config file (splash.yaml or ~/.splash/config.yaml)
2. Environment variables (override config file)

Config File Structure:
    backends:
      neutronics:
        type: real      # surrogate | real | openmc
        site: sophia    # local | sophia | polaris
      chemistry:
        type: real      # surrogate | real | mace
        site: sophia
      quantum:
        type: real      # surrogate | real | pyscf
        site: sophia
      data:
        type: real      # surrogate | real | mp
        site: local

    sites:
      sophia:
        endpoint: <uuid>
        account: APSDataAnalysis
        queue: by-gpu
        config_key: null  # optional
      polaris:
        endpoint: <uuid>
        account: <account>

Environment Variables (override config file):
    SPLASH_NEUTRONICS_TYPE: surrogate | real
    SPLASH_NEUTRONICS_SITE: local | sophia
    SPLASH_CHEMISTRY_TYPE: surrogate | real
    SPLASH_CHEMISTRY_SITE: local | sophia
    SPLASH_QUANTUM_TYPE: surrogate | real
    SPLASH_QUANTUM_SITE: local | sophia
    SPLASH_DATA_TYPE: surrogate | real
    SPLASH_CONFIG: path to config file

    # Legacy (still supported, maps to type=real, site=globus endpoint)
    SPLASH_NEUTRONICS_BACKEND: surrogate | globus
    GLOBUS_COMPUTE_ENDPOINT: endpoint UUID
    GLOBUS_COMPUTE_ACCOUNT: PBS account
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

# Optional YAML support
try:
    import yaml
    YAML_AVAILABLE = True
except ImportError:
    YAML_AVAILABLE = False


BackendType = Literal["surrogate", "real", "openmc", "mace", "pyscf", "mp"]
SiteName = Literal["local", "sophia", "polaris", "perlmutter"]


@dataclass
class SiteConfig:
    """Configuration for a remote execution site."""
    name: str
    endpoint: str
    account: str | None = None
    queue: str = "by-gpu"
    config_key: str | None = None


@dataclass
class BackendConfig:
    """Configuration for a single backend."""
    type: BackendType = "surrogate"
    site: SiteName = "local"


@dataclass
class WorkflowConfig:
    """Configuration for workflow behavior."""
    dft_accuracy_threshold: float = 0.95
    uncertainty_threshold: float = 0.02
    always_run_quantum: bool = False  # If True, skip threshold checks


ExchangeType = Literal["local", "redis", "http", "cloud"]


@dataclass
class ExchangeConfig:
    """Configuration for distributed agent exchange."""
    type: ExchangeType = "local"
    host: str = "localhost"
    port: int = 6379
    # Cloud exchange settings
    url: str = "https://exchange.academy-agents.org"
    auth: str = "globus"


@dataclass
class AgentPlacementConfig:
    """Configuration for where each agent runs."""
    director: SiteName = "local"
    orchestrator: SiteName = "local"
    data: SiteName = "local"
    neutronics: SiteName = "local"
    chemistry: SiteName = "local"
    quantum: SiteName = "local"


@dataclass
class SplashConfig:
    """Complete SPLASH configuration."""

    # Backend configurations
    neutronics: BackendConfig = field(default_factory=BackendConfig)
    chemistry: BackendConfig = field(default_factory=BackendConfig)
    quantum: BackendConfig = field(default_factory=BackendConfig)
    data: BackendConfig = field(default_factory=BackendConfig)

    # Workflow settings
    workflow: WorkflowConfig = field(default_factory=WorkflowConfig)

    # Distributed execution settings
    exchange: ExchangeConfig = field(default_factory=ExchangeConfig)
    agents: AgentPlacementConfig = field(default_factory=AgentPlacementConfig)

    # Site configurations
    sites: dict[str, SiteConfig] = field(default_factory=dict)

    def get_site(self, name: str) -> SiteConfig | None:
        """Get site configuration by name."""
        return self.sites.get(name)


# Global config instance
_config: SplashConfig | None = None


def _find_config_file() -> Path | None:
    """Find config file in standard locations."""
    # Check environment variable first
    env_path = os.environ.get("SPLASH_CONFIG")
    if env_path:
        path = Path(env_path)
        if path.exists():
            return path

    # Check current directory
    local_path = Path("splash.yaml")
    if local_path.exists():
        return local_path

    # Check home directory
    home_path = Path.home() / ".splash" / "config.yaml"
    if home_path.exists():
        return home_path

    return None


def _load_yaml_config(path: Path) -> dict:
    """Load configuration from YAML file."""
    if not YAML_AVAILABLE:
        print(f"[Config] Warning: PyYAML not installed, cannot load {path}")
        return {}

    with open(path) as f:
        return yaml.safe_load(f) or {}


def _parse_backend_config(data: dict, name: str) -> BackendConfig:
    """Parse backend configuration from dict."""
    backend_data = data.get("backends", {}).get(name, {})
    return BackendConfig(
        type=backend_data.get("type", "surrogate"),
        site=backend_data.get("site", "local"),
    )


def _parse_workflow_config(data: dict) -> WorkflowConfig:
    """Parse workflow configuration from dict."""
    workflow_data = data.get("workflow", {})
    return WorkflowConfig(
        dft_accuracy_threshold=workflow_data.get("dft_accuracy_threshold", 0.95),
        uncertainty_threshold=workflow_data.get("uncertainty_threshold", 0.02),
        always_run_quantum=workflow_data.get("always_run_quantum", False),
    )


def _parse_sites(data: dict) -> dict[str, SiteConfig]:
    """Parse site configurations from dict."""
    sites = {}
    sites_data = data.get("sites", {})

    for name, site_data in sites_data.items():
        if isinstance(site_data, dict):
            sites[name] = SiteConfig(
                name=name,
                endpoint=site_data.get("endpoint", ""),
                account=site_data.get("account"),
                queue=site_data.get("queue", "by-gpu"),
                config_key=site_data.get("config_key"),
            )

    return sites


def _parse_exchange_config(data: dict) -> ExchangeConfig:
    """Parse exchange configuration from dict."""
    exchange_data = data.get("exchange", {})
    return ExchangeConfig(
        type=exchange_data.get("type", "local"),
        host=exchange_data.get("host", "localhost"),
        port=exchange_data.get("port", 6379),
    )


def _parse_agents_config(data: dict) -> AgentPlacementConfig:
    """Parse agent placement configuration from dict."""
    agents_data = data.get("agents", {})
    return AgentPlacementConfig(
        director=agents_data.get("director", "local"),
        orchestrator=agents_data.get("orchestrator", "local"),
        data=agents_data.get("data", "local"),
        neutronics=agents_data.get("neutronics", "local"),
        chemistry=agents_data.get("chemistry", "local"),
        quantum=agents_data.get("quantum", "local"),
    )


def _apply_env_overrides(config: SplashConfig) -> None:
    """Apply environment variable overrides to config."""

    # Backend type overrides
    for backend_name in ["neutronics", "chemistry", "quantum", "data"]:
        backend = getattr(config, backend_name)

        # New-style env vars: SPLASH_NEUTRONICS_TYPE, SPLASH_NEUTRONICS_SITE
        type_env = os.environ.get(f"SPLASH_{backend_name.upper()}_TYPE")
        site_env = os.environ.get(f"SPLASH_{backend_name.upper()}_SITE")

        if type_env:
            backend.type = type_env.lower()
        if site_env:
            backend.site = site_env.lower()

        # Legacy env vars: SPLASH_NEUTRONICS_BACKEND=globus
        legacy_env = os.environ.get(f"SPLASH_{backend_name.upper()}_BACKEND")
        if legacy_env:
            if legacy_env.lower() == "globus":
                backend.type = "real"
                backend.site = "sophia"  # Default remote site
            elif legacy_env.lower() == "surrogate":
                backend.type = "surrogate"
                backend.site = "local"
            else:
                # Specific backend name (openmc, mace, pyscf, mp)
                backend.type = legacy_env.lower()

    # Site overrides from legacy env vars
    endpoint = os.environ.get("GLOBUS_COMPUTE_ENDPOINT")
    account = os.environ.get("GLOBUS_COMPUTE_ACCOUNT")
    queue = os.environ.get("GLOBUS_COMPUTE_QUEUE", "by-gpu")
    config_key = os.environ.get("GLOBUS_COMPUTE_CONFIG_KEY")

    if endpoint:
        # Create/update sophia site from env vars
        config.sites["sophia"] = SiteConfig(
            name="sophia",
            endpoint=endpoint,
            account=account,
            queue=queue,
            config_key=config_key,
        )


def load_config(reload: bool = False) -> SplashConfig:
    """Load and return the SPLASH configuration.

    Configuration is loaded once and cached. Use reload=True to force reload.

    Priority (highest to lowest):
    1. Environment variables
    2. Config file (splash.yaml or ~/.splash/config.yaml)
    3. Defaults (surrogate, local)
    """
    global _config

    if _config is not None and not reload:
        return _config

    # Start with defaults
    config = SplashConfig()

    # Load from config file if available
    config_path = _find_config_file()
    if config_path:
        print(f"[Config] Loading from {config_path}")
        data = _load_yaml_config(config_path)

        config.neutronics = _parse_backend_config(data, "neutronics")
        config.chemistry = _parse_backend_config(data, "chemistry")
        config.quantum = _parse_backend_config(data, "quantum")
        config.data = _parse_backend_config(data, "data")
        config.workflow = _parse_workflow_config(data)
        config.exchange = _parse_exchange_config(data)
        config.agents = _parse_agents_config(data)
        config.sites = _parse_sites(data)

    # Apply environment variable overrides
    _apply_env_overrides(config)

    _config = config
    return config


def get_config() -> SplashConfig:
    """Get the current configuration (loads if not already loaded)."""
    return load_config()


def reset_config() -> None:
    """Reset configuration to force reload on next access."""
    global _config
    _config = None


def get_backend_config(backend_name: str) -> BackendConfig:
    """Get configuration for a specific backend."""
    config = get_config()
    return getattr(config, backend_name, BackendConfig())


def get_site_config(site_name: str) -> SiteConfig | None:
    """Get configuration for a specific site."""
    config = get_config()
    return config.get_site(site_name)


def get_workflow_config() -> WorkflowConfig:
    """Get workflow configuration."""
    config = get_config()
    return config.workflow


def is_remote(backend_name: str) -> bool:
    """Check if a backend is configured to run remotely."""
    backend = get_backend_config(backend_name)
    return backend.site != "local"


def get_endpoint_for_backend(backend_name: str) -> str | None:
    """Get the Globus Compute endpoint for a backend."""
    backend = get_backend_config(backend_name)
    if backend.site == "local":
        return None

    site = get_site_config(backend.site)
    return site.endpoint if site else None


def get_exchange_config() -> ExchangeConfig:
    """Get exchange configuration for distributed execution."""
    config = get_config()
    return config.exchange


def get_agent_placement() -> AgentPlacementConfig:
    """Get agent placement configuration."""
    config = get_config()
    return config.agents


def get_agent_placement_dict() -> dict[str, str]:
    """Get agent placement as simple dict."""
    placement = get_agent_placement()
    return {
        "director": placement.director,
        "orchestrator": placement.orchestrator,
        "data": placement.data,
        "neutronics": placement.neutronics,
        "chemistry": placement.chemistry,
        "quantum": placement.quantum,
    }


# Site availability tracking
_available_sites: dict[str, bool] | None = None


def _ping_function() -> str:
    """Simple function to test endpoint connectivity."""
    return "pong"


def check_site_availability(timeout: float = 30.0, verbose: bool = True) -> dict[str, dict]:
    """Probe all configured sites to check availability.

    Submits a simple ping function to each Globus Compute endpoint and
    waits for a response. Sites that don't respond within the timeout
    are marked as unavailable.

    Args:
        timeout: Maximum seconds to wait for each site (default: 30)
        verbose: Print status messages during probing

    Returns:
        Dict mapping site name to status:
        {
            "polaris": {"available": True, "latency_ms": 1234, "endpoint": "..."},
            "sophia": {"available": False, "error": "timeout", "endpoint": "..."},
        }
    """
    global _available_sites

    config = get_config()
    results = {}

    if not config.sites:
        if verbose:
            print("[Sites] No remote sites configured")
        return results

    try:
        from globus_compute_sdk import Executor
        from globus_compute_sdk.serialize import ComputeSerializer, CombinedCode
        from concurrent.futures import TimeoutError as FuturesTimeoutError
        import time
        import warnings
    except ImportError:
        if verbose:
            print("[Sites] Globus Compute SDK not installed, skipping site checks")
        return results

    # Suppress Globus SDK warnings about Python/Dill version mismatches
    warnings.filterwarnings("ignore", module="globus_compute_sdk")

    # Create serializer matching what the backends use
    serializer = ComputeSerializer(strategy_code=CombinedCode())

    if verbose:
        print(f"[Sites] Probing {len(config.sites)} site(s) with {timeout}s timeout...")

    for site_name, site_config in config.sites.items():
        if not site_config.endpoint:
            results[site_name] = {
                "available": False,
                "error": "no endpoint configured",
                "endpoint": None,
            }
            continue

        endpoint_short = site_config.endpoint[:8] + "..."
        if verbose:
            print(f"[Sites]   {site_name} ({endpoint_short})...", end=" ", flush=True)

        start_time = time.time()
        try:
            # Build user_endpoint_config from site settings
            user_endpoint_config = {}
            if site_config.account:
                user_endpoint_config["account"] = site_config.account
            if site_config.queue:
                user_endpoint_config["queue"] = site_config.queue
            if site_config.config_key:
                user_endpoint_config["config_key"] = site_config.config_key

            with Executor(
                endpoint_id=site_config.endpoint,
                user_endpoint_config=user_endpoint_config if user_endpoint_config else None,
                serializer=serializer,
            ) as executor:
                future = executor.submit(_ping_function)
                result = future.result(timeout=timeout)

                latency_ms = (time.time() - start_time) * 1000
                results[site_name] = {
                    "available": result == "pong",
                    "latency_ms": round(latency_ms),
                    "endpoint": site_config.endpoint,
                }
                if verbose:
                    print(f"OK ({latency_ms:.0f}ms)")

        except FuturesTimeoutError:
            results[site_name] = {
                "available": False,
                "error": f"timeout ({timeout}s)",
                "endpoint": site_config.endpoint,
            }
            if verbose:
                print(f"TIMEOUT")

        except Exception as e:
            # Classify common errors for cleaner display
            error_str = str(e).lower()
            if "timeout" in error_str:
                error_msg = "timeout"
            elif "connection" in error_str and "refused" in error_str:
                error_msg = "connection refused"
            elif "unauthorized" in error_str or "401" in error_str:
                error_msg = "auth failed"
            elif "not found" in error_str or "404" in error_str:
                error_msg = "endpoint not found"
            elif "offline" in error_str:
                error_msg = "endpoint offline"
            else:
                # Extract just the exception type for unknown errors
                error_msg = type(e).__name__
            results[site_name] = {
                "available": False,
                "error": error_msg,
                "endpoint": site_config.endpoint,
            }
            if verbose:
                print(f"ERROR: {error_msg}")

    # Cache results
    _available_sites = {name: r["available"] for name, r in results.items()}

    return results


def get_available_sites() -> dict[str, bool] | None:
    """Get cached site availability results.

    Returns None if check_site_availability() hasn't been called yet.
    """
    return _available_sites


def is_site_available(site_name: str) -> bool:
    """Check if a specific site is available.

    Returns True if:
    - Site availability hasn't been checked yet (optimistic)
    - Site was checked and is available

    Returns False only if site was checked and found unavailable.
    """
    if _available_sites is None:
        return True  # Optimistic if not checked
    return _available_sites.get(site_name, True)


def get_fallback_site(preferred_site: str) -> str:
    """Get the best available site, falling back if preferred is unavailable.

    Args:
        preferred_site: The site to use if available

    Returns:
        preferred_site if available, otherwise first available site,
        otherwise "local" as final fallback.
    """
    if _available_sites is None:
        return preferred_site  # Not checked, use preferred

    if _available_sites.get(preferred_site, False):
        return preferred_site

    # Find first available site
    for site_name, available in _available_sites.items():
        if available:
            return site_name

    return "local"  # Final fallback

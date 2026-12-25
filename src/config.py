"""Configuration management for SPLASH.

The configuration separates physics backends from flow execution backends:

- physics backends: surrogate, real, openmc, mace, pyscf, mp
- execution backends: local, globus_compute, mcp_genesis

Remote execution is opt-in. A missing config file yields a fully local
configuration suitable for development and CI.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

try:
    import yaml

    YAML_AVAILABLE = True
except ImportError:
    YAML_AVAILABLE = False


DEFAULT_EXCHANGE_URL = "https://exchange.academy-agents.org/v1"

BackendType = Literal[
    "surrogate",
    "real",
    "openmc",
    "mace",
    "pyscf",
    "mp",
    "mstdb",
    # Collaborator-code pipeline backends (MLP inner loop)
    "shift",
    "cp2k",
    "vasp",
    "lammps",
    "openmm",
    "mp2",
    "ornl_delta",
]
GpuVendor = Literal["nvidia", "amd", "intel", "none"]
# "rest_batch" is a reserved slot for the future facility-REST runner
# (OLCF S3M / NERSC Superfacility API); create_flow_runner raises
# NotImplementedError for it today.
REST_BATCH_RESERVED = (
    "RestBatchFlowRunner is reserved for facility REST job submission, "
    "including Integrated Research Infrastructure (IRI), and is not implemented yet."
)
ExecutionBackend = Literal["local", "globus_compute", "mcp_genesis", "rest_batch"]
ExchangeType = Literal["local", "redis", "http", "cloud"]
SiteKind = Literal["local", "globus_compute", "mcp_genesis", "rest_batch"]


@dataclass
class SiteConfig:
    """Configuration for an execution site."""

    name: str
    kind: SiteKind = "globus_compute"
    facility: str = "other"
    gpu_vendor: GpuVendor = "none"
    system: str | None = None
    endpoint: str | None = None
    mcp_server_url: str | None = None
    scheduler: str = "local"
    account: str | None = None
    queue: str | None = None
    partition: str | None = None
    constraint: str | None = None
    config_key: str | None = None
    worker_init: str | None = None
    workdir: str | None = None
    python: str = "python"
    # Cross-site artifact fetch (fallback path — see src/transfer.py):
    # Globus Transfer collection UUID + the POSIX prefix of the collection
    # root that corresponds to this site's artifact-store root.
    transfer_collection: str | None = None
    transfer_base_path: str | None = None
    # Future facility-REST batch runner (OLCF S3M / NERSC SF-API). Parsed and
    # carried today; consumed by RestBatchFlowRunner when it lands.
    rest_api_url: str | None = None
    rest_token_env: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    user_endpoint_config: dict[str, Any] = field(default_factory=dict)
    submit_kwargs: dict[str, Any] = field(default_factory=dict)

    @property
    def display_label(self) -> str:
        system = (self.system or self.name).capitalize()
        facility = self.facility.upper() if self.facility else "other"
        return f"{system} @ {facility}" if facility != "OTHER" else system


@dataclass
class BackendConfig:
    """Configuration for a physics backend."""

    type: BackendType = "surrogate"
    site: str = "local"
    options: dict[str, Any] = field(default_factory=dict)

    def validate_selection(self, domain: str) -> None:
        """Block reserved selections before a factory substitutes a different backend."""
        if domain == "data" and self.type == "mstdb":
            raise NotImplementedError(
                "backends.data.type=mstdb is reserved for molten-salt data "
                "and is not implemented yet"
            )
        if domain == "neutronics" and self.type == "shift" and self.site != "local":
            raise NotImplementedError(
                "Remote dispatch for backends.neutronics.type=shift is not implemented. "
                "Use site=local on a worker with the table installed."
            )


@dataclass
class WorkflowConfig:
    """Configuration for workflow behavior."""

    dft_accuracy_threshold: float = 0.95
    uncertainty_threshold: float = 0.02
    always_run_quantum: bool = False
    composition: str = "beck"
    al_uncertainty_threshold: float = 0.25
    enable_delta_learning: bool = False
    # Serve delta corrections from the precomputed quantum-features table when
    # one is available and its convention/method match (default OFF: the live
    # delta path is byte-identical when False).
    prefer_precomputed_delta: bool = False


@dataclass
class ArtifactsConfig:
    """Configuration for the per-site artifact store."""

    dir: str = "artifacts"


@dataclass
class NeutronicsEvalConfig:
    """Configuration for the SHIFT neutronics cross-check in the evaluator.

    An additional, informational evaluation that interpolates ORNL SHIFT
    pre-generated transport data; never affects scoring or decisions.
    """

    enabled: bool = True
    h5_path: str = "neutronics-eval/neutronics_isotopics.h5"


@dataclass
class QuantumFeaturesConfig:
    """Configuration for the precomputed quantum-features table.

    Schema-only interface: no production data ships with the repo, so ``path``
    defaults to ``None`` and the store factory resolves to ``None`` until the
    quantum WG delivers a table (see
    ``Docs/data-requests/quantum-features-request.md``). Purely informational:
    never affects scoring or decisions.
    """

    enabled: bool = True
    path: str | None = None


@dataclass
class VistaConfig:
    """Configuration for the VISTA per-cycle callback.

    The scientist submits the initial search space as a campaign config; the
    outer loop then calls back to VISTA via an OpenAI-compliant responses API
    for per-cycle candidate refinement.
    """

    mode: str = "stub"  # stub | responses
    base_url: str = ""
    model: str = "vista"
    api_key_env: str = "VISTA_API_KEY"


@dataclass
class MonitoringConfig:
    """Reserved general-purpose campaign agent, separate from status polling."""

    agent: str = "none"
    action: str = "report"
    skills_dir: str | None = None

    def validate(self) -> None:
        if self.agent not in ("none", "general"):
            raise ValueError("monitoring.agent must be none or general")
        if self.action not in ("report", "ask", "repair", "steer"):
            raise ValueError("monitoring.action must be report, ask, repair or steer")
        if self.skills_dir is not None and (
            not isinstance(self.skills_dir, str) or not self.skills_dir.strip()
        ):
            raise ValueError("monitoring.skills_dir must be a path or null")
        if self.agent == "general":
            raise NotImplementedError(
                "monitoring.agent=general is reserved for diagnosis and steering "
                "and is not implemented yet"
            )


@dataclass
class ExecutionConfig:
    """Configuration for candidate flow execution.

    ``flow_timeout_s`` is ``None`` when unset so the coordinator can apply a
    composition-aware default (mlp flows budget ~10h; beck ~1h). Precedence:
    --flow-timeout CLI > campaign-config > this value > composition default.
    """

    backend: ExecutionBackend = "local"
    default_site: str = "local"
    flow_timeout_s: float | None = None
    poll_interval_s: float = 30.0
    max_parallel_flows: int = 1
    # Retry policy (all overridable per-campaign via same-named constraint keys)
    max_flow_retries: int = 1        # resubmissions per failed flow (0 disables)
    retry_backoff_s: float = 30.0    # sleep = retry_backoff_s * 2**attempt
    retry_on_timeout: bool = False   # per-flow timeouts are NOT retried by default
    min_successful_flows: int = 1    # cycle usable iff >= this many flows completed
    max_failed_cycles: int = 2       # consecutive retryable-failed cycles before campaign fails
    adapt_to: list[str] = field(default_factory=list)
    full_fidelity: bool = False

    def validate_extensions(self) -> None:
        if not isinstance(self.full_fidelity, bool):
            raise ValueError("execution.full_fidelity must be true or false")
        if self.full_fidelity:
            raise NotImplementedError(
                "execution.full_fidelity is reserved for multi-site runs without "
                "surrogate physics and is not implemented yet"
            )

        metrics = ("time_to_decision", "data_movement", "provenance")
        if not isinstance(self.adapt_to, list) or any(m not in metrics for m in self.adapt_to):
            raise ValueError(f"execution.adapt_to must be a list drawn from {', '.join(metrics)}")
        if self.adapt_to:
            raise NotImplementedError(
                "execution.adapt_to is reserved for campaign decisions based on live metrics "
                "and is not implemented yet"
            )


@dataclass
class ExchangeConfig:
    """Configuration for Academy agent exchange."""

    type: ExchangeType = "local"
    host: str = "localhost"
    port: int = 6379
    url: str = DEFAULT_EXCHANGE_URL
    auth: str = "globus"

    def validate_auth(self) -> None:
        if self.auth == "amsc":
            raise NotImplementedError(
                "exchange.auth=amsc is reserved for AmSC single sign-on "
                "and is not implemented yet"
            )


@dataclass
class AgentPlacementConfig:
    """Configuration for where each Academy agent runs."""

    coordinator: str = "local"
    exp_generation: str = "local"
    evaluator: str = "local"
    director: str = "local"
    orchestrator: str = "local"
    data: str = "local"
    neutronics: str = "local"
    chemistry: str = "local"
    quantum: str = "local"


@dataclass
class SplashConfig:
    """Complete SPLASH configuration."""

    neutronics: BackendConfig = field(default_factory=BackendConfig)
    chemistry: BackendConfig = field(default_factory=BackendConfig)
    quantum: BackendConfig = field(default_factory=BackendConfig)
    data: BackendConfig = field(default_factory=BackendConfig)

    # MLP inner-loop pipeline backends (DFT labeling, MLFF training, MD, delta)
    dft: BackendConfig = field(default_factory=BackendConfig)
    mlff: BackendConfig = field(default_factory=BackendConfig)
    md: BackendConfig = field(default_factory=BackendConfig)
    delta: BackendConfig = field(default_factory=BackendConfig)

    workflow: WorkflowConfig = field(default_factory=WorkflowConfig)
    execution: ExecutionConfig = field(default_factory=ExecutionConfig)
    exchange: ExchangeConfig = field(default_factory=ExchangeConfig)
    agents: AgentPlacementConfig = field(default_factory=AgentPlacementConfig)
    artifacts: ArtifactsConfig = field(default_factory=ArtifactsConfig)
    neutronics_eval: NeutronicsEvalConfig = field(default_factory=NeutronicsEvalConfig)
    quantum_features: QuantumFeaturesConfig = field(default_factory=QuantumFeaturesConfig)
    vista: VistaConfig = field(default_factory=VistaConfig)
    sites: dict[str, SiteConfig] = field(default_factory=dict)
    monitoring: MonitoringConfig = field(default_factory=MonitoringConfig)

    def __post_init__(self) -> None:
        self.sites.setdefault(
            "local",
            SiteConfig(
                name="local",
                kind="local",
                facility="local",
                system="local",
                scheduler="local",
            ),
        )

    def get_site(self, name: str) -> SiteConfig | None:
        return self.sites.get(name)


_config: SplashConfig | None = None


def _find_config_file() -> Path | None:
    env_path = os.environ.get("SPLASH_CONFIG")
    if env_path:
        path = Path(env_path)
        if path.exists():
            return path

    local_path = Path("splash.yaml")
    if local_path.exists():
        return local_path

    home_path = Path.home() / ".splash" / "config.yaml"
    if home_path.exists():
        return home_path

    return None


def _load_yaml_config(path: Path) -> dict:
    if not YAML_AVAILABLE:
        print(f"[Config] Warning: PyYAML not installed, cannot load {path}")
        return {}

    with open(path) as f:
        return yaml.safe_load(f) or {}


_ENV_REF = re.compile(r"\$\{([^}:]+)(?::-(.*?))?\}")


def _expand_env(value: Any, *, strict: bool = False) -> Any:
    """Expand ${VAR} and ${VAR:-default} references in config values."""

    if isinstance(value, str):

        def replace(match: re.Match[str]) -> str:
            name = match.group(1)
            default = match.group(2)
            env_value = os.environ.get(name)
            if env_value is not None:
                return env_value
            if default is not None:
                return default
            if strict:
                raise ValueError(f"Missing required environment variable: {name}")
            return match.group(0)

        return _ENV_REF.sub(replace, value)

    if isinstance(value, dict):
        return {k: _expand_env(v, strict=strict) for k, v in value.items()}

    if isinstance(value, list):
        return [_expand_env(v, strict=strict) for v in value]

    return value


def _parse_backend_config(data: dict, name: str) -> BackendConfig:
    backend_data = data.get("backends", {}).get(name, {})
    return BackendConfig(
        type=backend_data.get("type", "surrogate"),
        site=backend_data.get("site", "local"),
        options=dict(backend_data.get("options", {}) or {}),
    )


def _parse_workflow_config(data: dict) -> WorkflowConfig:
    workflow_data = data.get("workflow", {})
    return WorkflowConfig(
        dft_accuracy_threshold=workflow_data.get("dft_accuracy_threshold", 0.95),
        uncertainty_threshold=workflow_data.get("uncertainty_threshold", 0.02),
        always_run_quantum=workflow_data.get("always_run_quantum", False),
        composition=workflow_data.get("composition", "beck"),
        al_uncertainty_threshold=float(workflow_data.get("al_uncertainty_threshold", 0.25)),
        enable_delta_learning=workflow_data.get("enable_delta_learning", False),
        prefer_precomputed_delta=bool(workflow_data.get("prefer_precomputed_delta", False)),
    )


def _parse_artifacts_config(data: dict) -> ArtifactsConfig:
    artifacts_data = data.get("artifacts", {})
    return ArtifactsConfig(dir=artifacts_data.get("dir", "artifacts"))


def _parse_neutronics_eval_config(data: dict) -> NeutronicsEvalConfig:
    eval_data = data.get("neutronics_eval", {}) or {}
    return NeutronicsEvalConfig(
        enabled=bool(eval_data.get("enabled", True)),
        h5_path=eval_data.get("h5_path", "neutronics-eval/neutronics_isotopics.h5"),
    )


def _parse_quantum_features_config(data: dict) -> QuantumFeaturesConfig:
    features_data = data.get("quantum_features", {}) or {}
    return QuantumFeaturesConfig(
        enabled=bool(features_data.get("enabled", True)),
        path=features_data.get("path"),
    )


def _parse_vista_config(data: dict) -> VistaConfig:
    vista_data = _expand_env(data.get("vista", {}) or {})
    return VistaConfig(
        mode=vista_data.get("mode", "stub"),
        base_url=vista_data.get("base_url", ""),
        model=vista_data.get("model", "vista"),
        api_key_env=vista_data.get("api_key_env", "VISTA_API_KEY"),
    )


def _normalise_backend(name: str) -> ExecutionBackend:
    value = name.replace("-", "_")
    if value == "mcp":
        value = "mcp_genesis"
    if value not in {"local", "globus_compute", "mcp_genesis", "rest_batch"}:
        raise ValueError(
            f"Unknown execution backend {name!r}; expected local, globus_compute, "
            "mcp_genesis, or rest_batch"
        )
    return value  # type: ignore[return-value]


def _parse_execution_config(data: dict) -> ExecutionConfig:
    execution_data = data.get("execution", {})
    raw_timeout = execution_data.get("flow_timeout_s")
    return ExecutionConfig(
        backend=_normalise_backend(execution_data.get("backend", "local")),
        default_site=execution_data.get("default_site", "local"),
        flow_timeout_s=float(raw_timeout) if raw_timeout is not None else None,
        poll_interval_s=float(execution_data.get("poll_interval_s", 30.0)),
        max_parallel_flows=int(execution_data.get("max_parallel_flows", 1)),
        max_flow_retries=int(execution_data.get("max_flow_retries", 1)),
        retry_backoff_s=float(execution_data.get("retry_backoff_s", 30.0)),
        retry_on_timeout=bool(execution_data.get("retry_on_timeout", False)),
        min_successful_flows=int(execution_data.get("min_successful_flows", 1)),
        max_failed_cycles=int(execution_data.get("max_failed_cycles", 2)),
        adapt_to=execution_data.get("adapt_to", []),
        full_fidelity=execution_data.get("full_fidelity", False),
    )


def _infer_site_kind(name: str, site_data: dict) -> SiteKind:
    if name == "local":
        return "local"
    if site_data.get("kind"):
        return _normalise_backend(str(site_data["kind"]))  # type: ignore[return-value]
    if site_data.get("mcp_server_url"):
        return "mcp_genesis"
    return "globus_compute"


def _parse_sites(data: dict) -> dict[str, SiteConfig]:
    sites = {
        "local": SiteConfig(
            name="local",
            kind="local",
            facility="local",
            system="local",
            scheduler="local",
        )
    }

    for name, raw_site_data in data.get("sites", {}).items():
        if not isinstance(raw_site_data, dict):
            continue
        site_data = _expand_env(raw_site_data)
        kind = _infer_site_kind(name, site_data)
        user_endpoint_config = dict(site_data.get("user_endpoint_config", {}) or {})
        submit_kwargs = dict(site_data.get("submit_kwargs", {}) or {})

        # Preserve legacy top-level fields for Globus endpoint config.
        for key in ("account", "queue", "partition", "constraint", "config_key"):
            if site_data.get(key) is not None and key not in user_endpoint_config:
                user_endpoint_config[key] = site_data[key]

        sites[name] = SiteConfig(
            name=name,
            kind=kind,
            facility=site_data.get("facility", "other"),
            gpu_vendor=site_data.get("gpu_vendor", "none"),
            system=site_data.get("system", name),
            endpoint=site_data.get("endpoint"),
            mcp_server_url=site_data.get("mcp_server_url"),
            scheduler=site_data.get("scheduler", "local" if kind == "local" else "slurm"),
            account=site_data.get("account"),
            queue=site_data.get("queue"),
            partition=site_data.get("partition"),
            constraint=site_data.get("constraint"),
            config_key=site_data.get("config_key"),
            worker_init=site_data.get("worker_init"),
            workdir=site_data.get("workdir"),
            python=site_data.get("python", "python"),
            env=dict(site_data.get("env", {}) or {}),
            user_endpoint_config=user_endpoint_config,
            submit_kwargs=submit_kwargs,
            transfer_collection=site_data.get("transfer_collection"),
            transfer_base_path=site_data.get("transfer_base_path"),
            rest_api_url=site_data.get("rest_api_url"),
            rest_token_env=site_data.get("rest_token_env"),
        )

    return sites


def _parse_exchange_config(data: dict) -> ExchangeConfig:
    exchange_data = data.get("exchange", {})
    return ExchangeConfig(
        type=exchange_data.get("type", "local"),
        host=exchange_data.get("host", "localhost"),
        port=int(exchange_data.get("port", 6379)),
        url=exchange_data.get("url", DEFAULT_EXCHANGE_URL),
        auth=exchange_data.get("auth", "globus"),
    )


def _parse_agents_config(data: dict) -> AgentPlacementConfig:
    agents_data = data.get("agents", {})
    return AgentPlacementConfig(
        coordinator=agents_data.get("coordinator", "local"),
        exp_generation=agents_data.get("exp_generation", "local"),
        evaluator=agents_data.get("evaluator", "local"),
        director=agents_data.get("director", "local"),
        orchestrator=agents_data.get("orchestrator", "local"),
        data=agents_data.get("data", "local"),
        neutronics=agents_data.get("neutronics", "local"),
        chemistry=agents_data.get("chemistry", "local"),
        quantum=agents_data.get("quantum", "local"),
    )


def _apply_env_overrides(config: SplashConfig) -> None:
    for backend_name in ["neutronics", "chemistry", "quantum", "data", "dft", "mlff", "md", "delta"]:
        backend = getattr(config, backend_name)

        type_env = os.environ.get(f"SPLASH_{backend_name.upper()}_TYPE")
        site_env = os.environ.get(f"SPLASH_{backend_name.upper()}_SITE")
        legacy_env = os.environ.get(f"SPLASH_{backend_name.upper()}_BACKEND")

        if type_env:
            backend.type = type_env.lower()
        if site_env:
            backend.site = site_env.lower()
        if legacy_env:
            if legacy_env.lower() == "globus":
                backend.type = "real"
                backend.site = config.execution.default_site
            elif legacy_env.lower() == "surrogate":
                backend.type = "surrogate"
                backend.site = "local"
            else:
                backend.type = legacy_env.lower()

    backend_env = os.environ.get("SPLASH_EXECUTION_BACKEND")
    site_env = os.environ.get("SPLASH_SITE")
    if backend_env:
        config.execution.backend = _normalise_backend(backend_env)
    if site_env:
        config.execution.default_site = site_env

    neutronics_eval_env = os.environ.get("SPLASH_NEUTRONICS_EVAL")
    if neutronics_eval_env is not None:
        config.neutronics_eval.enabled = (
            neutronics_eval_env.strip().lower() not in {"off", "false", "0", "no"}
        )
    neutronics_eval_h5 = os.environ.get("SPLASH_NEUTRONICS_EVAL_H5")
    if neutronics_eval_h5:
        config.neutronics_eval.h5_path = neutronics_eval_h5

    quantum_features_env = os.environ.get("SPLASH_QUANTUM_FEATURES")
    if quantum_features_env is not None:
        config.quantum_features.enabled = (
            quantum_features_env.strip().lower() not in {"off", "false", "0", "no"}
        )
    quantum_features_path = os.environ.get("SPLASH_QUANTUM_FEATURES_PATH")
    if quantum_features_path:
        config.quantum_features.path = quantum_features_path

    # Env endpoint overrides MERGE into the existing SiteConfig — replacing
    # it wholesale silently dropped gpu_vendor/facility/partition/worker_init
    # (and with them the VASP gpu-vendor guard).
    endpoint = os.environ.get("GLOBUS_COMPUTE_ENDPOINT")
    account = os.environ.get("GLOBUS_COMPUTE_ACCOUNT")
    queue = os.environ.get("GLOBUS_COMPUTE_QUEUE")
    config_key = os.environ.get("GLOBUS_COMPUTE_CONFIG_KEY")
    if endpoint:
        site_name = config.execution.default_site
        site = config.sites.get(site_name) or SiteConfig(name=site_name, system=site_name)
        site.kind = "globus_compute"
        site.endpoint = endpoint
        for key, value in (("account", account), ("queue", queue), ("config_key", config_key)):
            if value:
                setattr(site, key, value)
                site.user_endpoint_config[key] = value
        config.sites[site_name] = site

    mcp_url = os.environ.get("SPLASH_MCP_SERVER_URL")
    if mcp_url:
        site_name = config.execution.default_site
        site = config.sites.get(site_name) or SiteConfig(name=site_name, system=site_name)
        site.kind = "mcp_genesis"
        site.mcp_server_url = mcp_url
        config.sites[site_name] = site


def load_config(reload: bool = False) -> SplashConfig:
    """Load and cache the SPLASH configuration."""

    global _config
    if _config is not None and not reload:
        return _config

    config = SplashConfig()
    config_path = _find_config_file()
    if config_path:
        print(f"[Config] Loading from {config_path}")
        data = _load_yaml_config(config_path)

        config.neutronics = _parse_backend_config(data, "neutronics")
        config.chemistry = _parse_backend_config(data, "chemistry")
        config.quantum = _parse_backend_config(data, "quantum")
        config.data = _parse_backend_config(data, "data")
        config.dft = _parse_backend_config(data, "dft")
        config.mlff = _parse_backend_config(data, "mlff")
        config.md = _parse_backend_config(data, "md")
        config.delta = _parse_backend_config(data, "delta")
        config.workflow = _parse_workflow_config(data)
        config.execution = _parse_execution_config(data)
        config.exchange = _parse_exchange_config(data)
        config.agents = _parse_agents_config(data)
        config.artifacts = _parse_artifacts_config(data)
        config.neutronics_eval = _parse_neutronics_eval_config(data)
        config.quantum_features = _parse_quantum_features_config(data)
        config.vista = _parse_vista_config(data)
        config.sites = _parse_sites(data)
        monitoring = data.get("monitoring", {})
        if monitoring is None:
            monitoring = {}
        if not isinstance(monitoring, dict):
            raise ValueError("monitoring must be a mapping")
        try:
            config.monitoring = MonitoringConfig(**monitoring)
        except TypeError as e:
            raise ValueError("Expected monitoring.agent, action and/or skills_dir") from e

    _apply_env_overrides(config)
    _config = config
    return config


def get_config() -> SplashConfig:
    return load_config()


def reset_config() -> None:
    global _config
    _config = None


def get_backend_config(backend_name: str) -> BackendConfig:
    return getattr(get_config(), backend_name, BackendConfig())


def get_site_config(site_name: str) -> SiteConfig | None:
    return get_config().get_site(site_name)


def get_workflow_config() -> WorkflowConfig:
    return get_config().workflow


def get_quantum_features_config() -> QuantumFeaturesConfig:
    return get_config().quantum_features


def get_vista_config() -> VistaConfig:
    return get_config().vista


def get_execution_config() -> ExecutionConfig:
    return get_config().execution


def is_remote(backend_name: str) -> bool:
    return get_backend_config(backend_name).site != "local"


def get_endpoint_for_backend(backend_name: str) -> str | None:
    backend = get_backend_config(backend_name)
    if backend.site == "local":
        return None
    site = get_site_config(backend.site)
    return site.endpoint if site else None


def get_exchange_config() -> ExchangeConfig:
    return get_config().exchange


def get_agent_placement() -> AgentPlacementConfig:
    return get_config().agents


def get_agent_placement_dict() -> dict[str, str]:
    placement = get_agent_placement()
    return {
        "coordinator": placement.coordinator,
        "exp_generation": placement.exp_generation,
        "evaluator": placement.evaluator,
        "director": placement.director,
        "orchestrator": placement.orchestrator,
        "data": placement.data,
        "neutronics": placement.neutronics,
        "chemistry": placement.chemistry,
        "quantum": placement.quantum,
    }


def get_sites_for_backend(backend_name: str) -> list[str]:
    site = get_backend_config(backend_name).site
    return [] if site == "local" else [site]


def update_config_from_cli(args: Any) -> SplashConfig:
    """Apply CLI overrides to the cached config and return it."""

    config = load_config(reload=True)

    if getattr(args, "monitor_agent", None) is not None:
        config.monitoring.agent = args.monitor_agent

    backend = getattr(args, "execution_backend", None)
    if backend:
        config.execution.backend = _normalise_backend(backend)

    site = getattr(args, "site", None)
    if site:
        config.execution.default_site = site

    if getattr(args, "globus_endpoint", None):
        site_name = config.execution.default_site
        site_config = config.sites.get(site_name) or SiteConfig(name=site_name)
        site_config.kind = "globus_compute"
        site_config.endpoint = args.globus_endpoint
        config.sites[site_name] = site_config

    if getattr(args, "mcp_server_url", None):
        site_name = config.execution.default_site
        site_config = config.sites.get(site_name) or SiteConfig(name=site_name, kind="mcp_genesis")
        site_config.kind = "mcp_genesis"
        site_config.mcp_server_url = args.mcp_server_url
        config.sites[site_name] = site_config

    for attr, field_name in [
        ("account", "account"),
        ("queue", "queue"),
        ("partition", "partition"),
        ("config_key", "config_key"),
    ]:
        value = getattr(args, attr, None)
        if value:
            site_config = config.sites.setdefault(
                config.execution.default_site,
                SiteConfig(name=config.execution.default_site),
            )
            setattr(site_config, field_name, value)
            site_config.user_endpoint_config[field_name] = value

    exchange_type = getattr(args, "exchange", None)
    if exchange_type:
        config.exchange.type = exchange_type
    exchange_url = getattr(args, "exchange_url", None)
    if exchange_url:
        config.exchange.url = exchange_url

    for placement in getattr(args, "agent_placement", None) or []:
        if "=" not in placement:
            raise ValueError(f"Invalid --agent-placement {placement!r}; expected AGENT=SITE")
        agent, placement_site = placement.split("=", 1)
        if not hasattr(config.agents, agent):
            raise ValueError(f"Unknown agent in --agent-placement: {agent}")
        setattr(config.agents, agent, placement_site)

    remote_agents = getattr(args, "remote_agents", None)
    if remote_agents:
        for agent in [a.strip() for a in remote_agents.split(",") if a.strip()]:
            if not hasattr(config.agents, agent):
                raise ValueError(f"Unknown agent in --remote-agents: {agent}")
            setattr(config.agents, agent, config.execution.default_site)

    validate_config(config)
    global _config
    _config = config
    return config


def validate_config(config: SplashConfig | None = None) -> None:
    """Validate selected execution settings."""

    config = config or get_config()
    config.data.validate_selection("data")
    config.neutronics.validate_selection("neutronics")
    config.monitoring.validate()
    config.execution.validate_extensions()
    config.exchange.validate_auth()
    if config.execution.backend == "rest_batch":
        raise NotImplementedError(REST_BATCH_RESERVED)
    selected_site = config.sites.get(config.execution.default_site)

    _validate_mlp_backend_placement(config)

    if config.execution.backend == "local":
        return

    if selected_site is None:
        raise ValueError(f"Execution site {config.execution.default_site!r} is not defined")

    if config.execution.backend == "globus_compute":
        if selected_site.kind != "globus_compute":
            raise ValueError(
                f"Site {selected_site.name!r} is kind={selected_site.kind}, not globus_compute"
            )
        # Check every endpoint the runtime will construct, including non-default
        # placements. Leave unused site templates free to contain placeholders.
        for name in dict.fromkeys([selected_site.name, *vars(config.agents).values()]):
            site = config.sites.get(name)
            if site is None:
                raise ValueError(f"Agent placement site {name!r} is not defined")
            if site.kind != "globus_compute":
                continue
            if not isinstance(site.endpoint, str) or not site.endpoint.strip():
                raise ValueError(
                    f"Globus Compute execution requires an endpoint for site {name!r}"
                )
            _ensure_no_unexpanded_env(site.endpoint, f"sites.{name}.endpoint")

    if config.execution.backend == "mcp_genesis":
        if selected_site.kind != "mcp_genesis":
            raise ValueError(
                f"Site {selected_site.name!r} is kind={selected_site.kind}, not mcp_genesis"
            )
        if not selected_site.mcp_server_url:
            raise ValueError(
                f"MCP Genesis execution requires mcp_server_url for site {selected_site.name!r}"
            )
        _ensure_no_unexpanded_env(
            selected_site.mcp_server_url,
            f"sites.{selected_site.name}.mcp_server_url",
        )

    placement = config.agents
    placement_dict = {
        "coordinator": placement.coordinator,
        "exp_generation": placement.exp_generation,
        "evaluator": placement.evaluator,
        "director": placement.director,
        "orchestrator": placement.orchestrator,
        "data": placement.data,
        "neutronics": placement.neutronics,
        "chemistry": placement.chemistry,
        "quantum": placement.quantum,
    }
    remote_globus_agents = [
        agent
        for agent, site_name in placement_dict.items()
        if (site := config.sites.get(site_name)) and site.kind == "globus_compute"
    ]
    if remote_globus_agents and config.exchange.type == "local":
        raise ValueError(
            "Remote Globus Compute agent placement requires exchange.type to be cloud, "
            "http, or redis; local exchange cannot cross processes/sites"
        )


def _validate_mlp_backend_placement(config: SplashConfig) -> None:
    """Fail fast on MLP backend/site combinations that cannot work.

    MLFF checkpoints and MD trajectories are site-local artifacts, so:
      * real mlff and md must share a site (co-location);
      * a real mlff/md on a non-local site requires the ChemistryAgent to be
        placed on that same site (they run in-process in the ChemistryAgent —
        there is no per-backend remote dispatch for them);
      * real remote dft needs either chemistry placement on the site or a
        Globus Compute endpoint (labels-by-value dispatch);
      * VASP on a site DECLARED amd/intel is a config error (NVIDIA-only).
    """
    mlff, md, dft = config.mlff, config.md, config.dft

    if mlff.type != "surrogate" and md.type != "surrogate" and mlff.site != md.site:
        raise ValueError(
            f"backends.mlff.site ({mlff.site!r}) must equal backends.md.site "
            f"({md.site!r}) — MLFF checkpoints are site-local; co-locate training and MD"
        )

    for name, backend in (("mlff", mlff), ("md", md)):
        if (
            backend.type != "surrogate"
            and backend.site != "local"
            and config.agents.chemistry != backend.site
        ):
            raise ValueError(
                f"backends.{name}.site={backend.site!r} requires agents.chemistry: "
                f"{backend.site} (mlff/md run in-process in the ChemistryAgent; "
                "there is no per-backend remote dispatch for them)"
            )

    if dft.type != "surrogate" and dft.site != "local":
        site = config.sites.get(dft.site)
        if config.agents.chemistry != dft.site and not (site and site.endpoint):
            raise ValueError(
                f"backends.dft.site={dft.site!r} requires either agents.chemistry: "
                f"{dft.site} or a Globus Compute endpoint on sites.{dft.site} "
                "(labels-by-value dispatch)"
            )

    if dft.type == "vasp":
        site = config.sites.get(dft.site)
        vendor = getattr(site, "gpu_vendor", "none") if site else "none"
        if vendor in ("amd", "intel"):
            raise ValueError(
                f"backends.dft.type=vasp on site {dft.site!r} (gpu_vendor={vendor}): "
                "VASP is licensed and NVIDIA-only; use cp2k on this site"
            )


def _ensure_no_unexpanded_env(value: str, field_name: str) -> None:
    match = _ENV_REF.search(value)
    if match:
        raise ValueError(
            f"{field_name} references unset environment variable {match.group(1)!r}"
        )


_available_sites: dict[str, bool] | None = None


def _ping_function() -> str:
    return "pong"


def check_site_availability(timeout: float = 30.0, verbose: bool = True) -> dict[str, dict]:
    """Probe configured Globus Compute sites."""

    global _available_sites
    config = get_config()
    results: dict[str, dict] = {}
    globus_sites = {
        name: site
        for name, site in config.sites.items()
        if name != "local" and site.kind == "globus_compute"
    }

    if not globus_sites:
        if verbose:
            print("[Sites] No Globus Compute sites configured")
        return results

    try:
        from concurrent.futures import TimeoutError as FuturesTimeoutError
        import time
        import warnings

        from globus_compute_sdk import Executor
        from globus_compute_sdk.serialize import CombinedCode, ComputeSerializer
    except ImportError:
        if verbose:
            print("[Sites] Globus Compute SDK not installed, skipping site checks")
        return results

    warnings.filterwarnings("ignore", module="globus_compute_sdk")
    serializer = ComputeSerializer(strategy_code=CombinedCode())

    if verbose:
        print(f"[Sites] Probing {len(globus_sites)} Globus Compute site(s)...")

    for site_name, site_config in globus_sites.items():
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
            with Executor(
                endpoint_id=site_config.endpoint,
                user_endpoint_config=site_config.user_endpoint_config or None,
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
                print("TIMEOUT")
        except Exception as exc:
            error_str = str(exc).lower()
            if "timeout" in error_str:
                error_msg = "timeout"
            elif "unauthorized" in error_str or "401" in error_str:
                error_msg = "auth failed"
            elif "not found" in error_str or "404" in error_str:
                error_msg = "endpoint not found"
            elif "offline" in error_str:
                error_msg = "endpoint offline"
            else:
                error_msg = type(exc).__name__
            results[site_name] = {
                "available": False,
                "error": error_msg,
                "endpoint": site_config.endpoint,
            }
            if verbose:
                print(f"ERROR: {error_msg}")

    _available_sites = {name: r["available"] for name, r in results.items()}
    return results


def get_available_sites() -> dict[str, bool] | None:
    return _available_sites


def is_site_available(site_name: str) -> bool:
    if _available_sites is None:
        return True
    return _available_sites.get(site_name, True)


def get_fallback_site(preferred_site: str) -> str:
    if is_site_available(preferred_site):
        return preferred_site
    if _available_sites:
        for site, available in _available_sites.items():
            if available:
                return site
    return "local"

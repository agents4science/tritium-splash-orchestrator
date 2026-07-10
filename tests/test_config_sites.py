"""Config parsing: new backend domains, gpu_vendor sites, workflow knobs."""

from pathlib import Path

import pytest
import yaml
from conftest import write_config

from src.config import get_config

ALL_BACKEND_DOMAINS = ["neutronics", "chemistry", "quantum", "data", "dft", "mlff", "md", "delta"]

CONFIGS_DIR = Path(__file__).resolve().parents[1] / "configs"

# Host-environment vars that would leak into site-config loading.
_LEAKY_ENV_VARS = (
    "GLOBUS_COMPUTE_ENDPOINT",
    "GLOBUS_COMPUTE_ACCOUNT",
    "GLOBUS_COMPUTE_QUEUE",
    "GLOBUS_COMPUTE_CONFIG_KEY",
    "SPLASH_MCP_SERVER_URL",
    "SPLASH_EXECUTION_BACKEND",
    "SPLASH_SITE",
    "PERLMUTTER_GLOBUS_ENDPOINT",
    "POLARIS_GLOBUS_ENDPOINT",
    "FRONTIER_GLOBUS_ENDPOINT",
    "AURORA_GLOBUS_ENDPOINT",
    "LUX_GLOBUS_ENDPOINT",
    "NERSC_ACCOUNT",
    "ALCF_PROJECT",
    "OLCF_PROJECT",
    "LUX_PARTITION",
    "SPLASH_ROOT",
)

# Site -> env vars its config strictly requires (no ${VAR:-default} fallback).
SITE_MATRIX: dict[str, dict[str, str]] = {
    "perlmutter": {},
    "polaris": {},
    "sophia": {},
    "frontier": {
        "FRONTIER_GLOBUS_ENDPOINT": "11111111-2222-3333-4444-555555555555",
        "OLCF_PROJECT": "FUS123",
    },
    "aurora": {
        "AURORA_GLOBUS_ENDPOINT": "66666666-7777-8888-9999-aaaaaaaaaaaa",
        "ALCF_PROJECT": "AuroraProj",
    },
    "lux": {
        "LUX_GLOBUS_ENDPOINT": "bbbbbbbb-cccc-dddd-eeee-ffffffffffff",
        "OLCF_PROJECT": "FUS123",
    },
}

# Strictly env-gated sites: the endpoint has NO default, so validation must
# fail fast until the operator exports it.
STRICT_ENDPOINT_ENV = {
    "frontier": "FRONTIER_GLOBUS_ENDPOINT",
    "aurora": "AURORA_GLOBUS_ENDPOINT",
    "lux": "LUX_GLOBUS_ENDPOINT",
}


def _isolate_site_env(monkeypatch):
    for var in _LEAKY_ENV_VARS:
        monkeypatch.delenv(var, raising=False)


def test_minimal_config_defaults(clean_config):
    config = get_config()
    for domain in ALL_BACKEND_DOMAINS:
        backend = getattr(config, domain)
        assert backend.type == "surrogate", f"{domain} should default to surrogate"
        assert backend.site == "local"
    assert config.workflow.composition == "beck"
    assert config.workflow.enable_delta_learning is False
    assert config.artifacts.dir == "artifacts"


def test_frontier_site_parses_with_amd_gpu_vendor(clean_config):
    write_config(
        clean_config,
        "sites:\n"
        "  frontier:\n"
        "    kind: globus_compute\n"
        "    facility: OLCF\n"
        "    system: frontier\n"
        "    scheduler: slurm\n"
        "    gpu_vendor: amd\n"
        "  polaris:\n"
        "    kind: local\n",
    )
    config = get_config()
    frontier = config.sites["frontier"]
    assert frontier.facility == "OLCF"
    assert frontier.scheduler == "slurm"
    assert frontier.gpu_vendor == "amd"
    # gpu_vendor is opt-in; unspecified sites default to none.
    assert config.sites["polaris"].gpu_vendor == "none"


def test_new_backend_sections_parse(clean_config):
    write_config(
        clean_config,
        "backends:\n"
        "  dft:\n    type: cp2k\n    site: frontier\n"
        "  mlff:\n    type: mace\n    site: frontier\n"
        "  md:\n    type: lammps\n    site: frontier\n"
        "  delta:\n    type: mp2\n    site: local\n"
        "sites:\n"
        "  frontier:\n    kind: local\n    gpu_vendor: amd\n",
    )
    config = get_config()
    assert (config.dft.type, config.dft.site) == ("cp2k", "frontier")
    assert (config.mlff.type, config.mlff.site) == ("mace", "frontier")
    assert (config.md.type, config.md.site) == ("lammps", "frontier")
    assert (config.delta.type, config.delta.site) == ("mp2", "local")


def test_env_overrides_cover_new_domains(clean_config, monkeypatch):
    monkeypatch.setenv("SPLASH_MD_TYPE", "lammps")
    monkeypatch.setenv("SPLASH_MD_SITE", "frontier")
    monkeypatch.setenv("SPLASH_DFT_TYPE", "vasp")
    from src.config import reset_config

    reset_config()
    config = get_config()
    assert config.md.type == "lammps"
    assert config.md.site == "frontier"
    assert config.dft.type == "vasp"


def test_workflow_section_knobs(clean_config):
    write_config(
        clean_config,
        "workflow:\n"
        "  composition: mlp\n"
        "  al_uncertainty_threshold: 0.35\n"
        "  enable_delta_learning: true\n",
    )
    config = get_config()
    assert config.workflow.composition == "mlp"
    assert config.workflow.al_uncertainty_threshold == 0.35
    assert config.workflow.enable_delta_learning is True


def test_artifacts_section(clean_config, tmp_path):
    write_config(clean_config, f"artifacts:\n  dir: {tmp_path / 'store'}\n")
    assert get_config().artifacts.dir == str(tmp_path / "store")


def test_globus_endpoint_env_merges_preserving_gpu_vendor(clean_config, monkeypatch):
    """GLOBUS_COMPUTE_ENDPOINT must merge into the yaml site, not replace it
    (replacing dropped gpu_vendor and disabled the VASP guard)."""
    write_config(
        clean_config,
        "execution:\n"
        "  backend: local\n"
        "  default_site: frontier\n"
        "sites:\n"
        "  frontier:\n"
        "    kind: globus_compute\n"
        "    facility: OLCF\n"
        "    gpu_vendor: amd\n"
        "    partition: batch\n"
        "    worker_init: module load rocm\n"
        "    endpoint: 00000000-0000-0000-0000-000000000000\n",
    )
    monkeypatch.setenv("GLOBUS_COMPUTE_ENDPOINT", "11111111-1111-1111-1111-111111111111")
    monkeypatch.setenv("GLOBUS_COMPUTE_ACCOUNT", "FUS123")
    from src.config import reset_config

    reset_config()
    site = get_config().sites["frontier"]
    assert site.endpoint == "11111111-1111-1111-1111-111111111111"
    assert site.account == "FUS123"
    # Pre-existing yaml fields survive the env override.
    assert site.gpu_vendor == "amd"
    assert site.partition == "batch"
    assert site.facility == "OLCF"
    assert site.worker_init == "module load rocm"


@pytest.mark.parametrize("site", sorted(SITE_MATRIX))
def test_site_yaml_matrix_loads(clean_config, monkeypatch, site):
    """Every shipped site config loads + validates once its envs are set."""
    from src.config import load_config, validate_config

    _isolate_site_env(monkeypatch)
    for var, value in SITE_MATRIX[site].items():
        monkeypatch.setenv(var, value)
    monkeypatch.setenv("SPLASH_CONFIG", str(CONFIGS_DIR / f"{site}.yaml"))

    config = load_config(reload=True)
    validate_config(config)  # must not raise

    assert config.execution.backend == "globus_compute"
    assert config.execution.default_site == site
    assert config.execution.flow_timeout_s == 36000
    assert config.execution.max_parallel_flows == 4
    assert config.exchange.type == "cloud"
    # gpu_vendor is declared on every HPC site (VASP guard relies on it).
    assert config.sites[site].gpu_vendor != "none"
    # Placement: control-plane agents local, physics agents on-site.
    assert config.agents.coordinator == "local"
    assert config.agents.exp_generation == "local"
    assert config.agents.evaluator == "local"
    assert config.agents.data == "local"
    assert config.agents.orchestrator == site
    assert config.agents.chemistry == site
    assert config.agents.quantum == site
    assert config.agents.neutronics == site


@pytest.mark.parametrize("site", sorted(STRICT_ENDPOINT_ENV))
def test_env_gated_sites_fail_fast_without_envs(clean_config, monkeypatch, site):
    """frontier/aurora/lux endpoints are strict ${ENV} gates: validation must
    raise the exact 'references unset environment variable' error until the
    operator exports them."""
    from src.config import load_config, validate_config

    _isolate_site_env(monkeypatch)
    monkeypatch.setenv("SPLASH_CONFIG", str(CONFIGS_DIR / f"{site}.yaml"))

    config = load_config(reload=True)
    with pytest.raises(ValueError, match="references unset environment variable"):
        validate_config(config)


def test_endpoint_template_registry_parses(tmp_path):
    """Every site endpoint template must be valid YAML with the expected
    accelerator counts; write_endpoint_config writes the file."""
    from src.compute.endpoint_config import SITE_ENDPOINT_CONFIGS, write_endpoint_config

    expected_accelerators = {
        "perlmutter": 4,
        "polaris": 4,
        "frontier": 8,
        "sophia": 8,
        "lux": 8,
        "aurora": 12,
    }
    assert set(expected_accelerators) <= set(SITE_ENDPOINT_CONFIGS)

    for site, template in SITE_ENDPOINT_CONFIGS.items():
        parsed = yaml.safe_load(template)
        assert isinstance(parsed, dict), f"{site} template did not parse to a mapping"
        assert "engine" in parsed, f"{site} template missing engine block"
        if site in expected_accelerators:
            assert parsed["engine"]["available_accelerators"] == expected_accelerators[site], site

    dest = tmp_path / "endpoints" / "config.yaml"
    written = write_endpoint_config("frontier", dest)
    assert written == dest
    assert dest.exists()
    parsed = yaml.safe_load(dest.read_text())
    assert parsed["engine"]["provider"]["type"] == "SlurmProvider"

    with pytest.raises(KeyError):
        write_endpoint_config("not-a-site", tmp_path / "nope.yaml")


def test_rest_batch_reserved_slot(clean_config):
    """rest_batch parses as a site kind with rest_api_url/rest_token_env, and
    create_flow_runner names the future RestBatchFlowRunner."""
    write_config(
        clean_config,
        "execution:\n"
        "  backend: local\n"
        "sites:\n"
        "  nersc-sfapi:\n"
        "    kind: rest_batch\n"
        "    facility: NERSC\n"
        "    rest_api_url: https://api.nersc.gov/api/v1.2\n"
        "    rest_token_env: SFAPI_TOKEN\n",
    )
    config = get_config()
    site = config.sites["nersc-sfapi"]
    assert site.kind == "rest_batch"
    assert site.rest_api_url == "https://api.nersc.gov/api/v1.2"
    assert site.rest_token_env == "SFAPI_TOKEN"

    from src.flow_runner import create_flow_runner

    with pytest.raises(NotImplementedError, match="RestBatchFlowRunner"):
        create_flow_runner("rest_batch", config=config)


def test_mcp_url_env_preserves_site_fields(clean_config, monkeypatch):
    write_config(
        clean_config,
        "execution:\n"
        "  backend: local\n"
        "  default_site: genesis\n"
        "sites:\n"
        "  genesis:\n"
        "    kind: globus_compute\n"
        "    facility: OTHERLAB\n"
        "    gpu_vendor: nvidia\n"
        "    workdir: /scratch/splash\n",
    )
    monkeypatch.setenv("SPLASH_MCP_SERVER_URL", "http://gateway:8000/mcp")
    from src.config import reset_config

    reset_config()
    site = get_config().sites["genesis"]
    assert site.kind == "mcp_genesis"
    assert site.mcp_server_url == "http://gateway:8000/mcp"
    assert site.gpu_vendor == "nvidia"
    assert site.facility == "OTHERLAB"
    assert site.workdir == "/scratch/splash"

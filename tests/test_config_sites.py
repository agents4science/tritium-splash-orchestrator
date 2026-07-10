"""Config parsing: new backend domains, gpu_vendor sites, workflow knobs."""

from conftest import write_config

from src.config import get_config

ALL_BACKEND_DOMAINS = ["neutronics", "chemistry", "quantum", "data", "dft", "mlff", "md", "delta"]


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

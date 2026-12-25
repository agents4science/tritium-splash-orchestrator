"""Offline checks for the SPLASH configuration and campaign entry points."""

import sys
from pathlib import Path

import pytest
from conftest import write_config

from src import llm_fallback, main
from src.backends import get_backend, get_data_backend
from src.config import (
    ExchangeConfig,
    get_config,
    load_config,
    update_config_from_cli,
    validate_config,
)
from src.runtime import AcademyRuntimeFactory, create_exchange_factory

CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def test_cloud_exchange_url(clean_config):
    default = "https://exchange.academy-agents.org/v1"
    assert ExchangeConfig().url == default
    write_config(clean_config, "exchange: {type: cloud}\n")
    assert get_config().exchange.url == default
    write_config(clean_config, "exchange: {type: cloud, url: https://example.org/custom}\n")
    assert get_config().exchange.url == "https://example.org/custom"


@pytest.mark.parametrize("provider", ["exaserve", "amsc"])
async def test_reserved_provider_fails_before_credentials(provider, monkeypatch, capsys):
    def unexpected(*args, **kwargs):
        pytest.fail("A reserved provider must stop before credential lookup or dispatch")

    monkeypatch.setattr(llm_fallback, "_get_argonne_api_key", unexpected)
    monkeypatch.setattr(main, "handle_beck", unexpected)
    with pytest.raises(NotImplementedError, match=provider):
        llm_fallback.create_llm(provider=provider)
    monkeypatch.setattr(sys, "argv", ["splash", "--beck", "--dry-run", "--provider", provider])
    assert await main.main() == 1
    assert provider in capsys.readouterr().out
    monkeypatch.setenv("SPLASH_LLM_PROVIDER", provider.upper())
    monkeypatch.setattr(sys, "argv", ["splash", "--beck"])
    assert await main.main() == 1
    assert provider in capsys.readouterr().out
    with pytest.raises(NotImplementedError, match=provider):
        llm_fallback.create_llm()


@pytest.mark.parametrize("action", ["report", "ask", "repair", "steer"])
def test_general_monitor_is_reserved(action, clean_config):
    write_config(
        clean_config,
        f"monitoring: {{agent: general, action: {action}, skills_dir: example-skills}}\n",
    )
    config = get_config()
    assert config.monitoring.action == action
    assert config.monitoring.skills_dir == "example-skills"
    with pytest.raises(NotImplementedError, match="monitoring.agent=general"):
        validate_config(config)


async def test_monitor_cli_override(clean_config, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["splash", "--monitor-agent", "general"])
    assert await main.main() == 1
    assert "monitoring.agent=general" in capsys.readouterr().out
    write_config(clean_config, "monitoring: {agent: general, action: repair, skills_dir: skills}\n")
    monkeypatch.setattr(sys, "argv", ["splash", "--monitor-agent", "none"])
    assert update_config_from_cli(main.parse_args()).monitoring.agent == "none"


def test_empty_monitor_section_is_disabled(clean_config):
    write_config(clean_config, "monitoring:\n")
    validate_config()
    assert get_config().monitoring.agent == "none"


@pytest.mark.parametrize(
    "invalid",
    ["[]", "{agent: other}", "{action: run}", "{skills_dir: 3}", "{x: 1}"],
)
def test_invalid_monitor_options(clean_config, invalid):
    write_config(clean_config, f"monitoring: {invalid}\n")
    with pytest.raises(ValueError, match="monitoring"):
        validate_config()


def test_adaptive_metrics_are_reserved(clean_config):
    metrics = ["time_to_decision", "data_movement", "provenance"]
    write_config(clean_config, f"execution: {{adapt_to: {metrics}}}\n")
    assert get_config().execution.adapt_to == metrics
    with pytest.raises(NotImplementedError, match="execution.adapt_to"):
        validate_config()


@pytest.mark.parametrize("invalid", ["provenance", "[unknown]", "null", "[{}]"])
def test_invalid_adaptive_metrics(clean_config, invalid):
    write_config(clean_config, f"execution: {{adapt_to: {invalid}}}\n")
    with pytest.raises(ValueError, match="execution.adapt_to"):
        validate_config()


def test_amsc_auth_is_reserved(clean_config):
    write_config(clean_config, "exchange: {type: cloud, auth: amsc}\n")
    config = get_config()
    with pytest.raises(NotImplementedError, match="exchange.auth=amsc"):
        validate_config(config)
    with pytest.raises(NotImplementedError, match="exchange.auth=amsc"):
        create_exchange_factory(config.exchange)


async def test_reserved_facility_runner_stops_before_probes(clean_config, monkeypatch, capsys):
    write_config(clean_config, "execution: {backend: rest_batch}\n")
    monkeypatch.delenv("SPLASH_EXECUTION_BACKEND", raising=False)
    monkeypatch.delenv("SPLASH_LLM_PROVIDER", raising=False)
    monkeypatch.setattr(sys, "argv", ["splash", "--beck", "--dry-run"])
    assert await main.main() == 1
    assert "RestBatchFlowRunner" in capsys.readouterr().out


@pytest.fixture
def isolated_sites(clean_config, monkeypatch):
    for name in (
        "GLOBUS_COMPUTE_ENDPOINT",
        "SPLASH_EXECUTION_BACKEND",
        "SPLASH_SITE",
        "SPLASH_MCP_SERVER_URL",
        "STELLAR_AI_GLOBUS_ENDPOINT",
    ):
        monkeypatch.delenv(name, raising=False)


def test_stellar_ai_template(isolated_sites, monkeypatch):
    monkeypatch.setenv("SPLASH_CONFIG", str(CONFIGS / "stellar-ai.yaml"))
    with pytest.raises(ValueError, match="STELLAR_AI_GLOBUS_ENDPOINT"):
        validate_config()
    monkeypatch.setenv("STELLAR_AI_GLOBUS_ENDPOINT", "stellar-test")
    config = load_config(reload=True)
    validate_config(config)
    assert config.sites["stellar-ai"].endpoint == "stellar-test"
    assert config.agents.neutronics == "stellar-ai"
    assert AcademyRuntimeFactory(config).remote_globus_agents() == ["neutronics"]


def test_full_fidelity_must_not_fall_back_to_surrogates(clean_config):
    assert get_config().execution.full_fidelity is False
    write_config(clean_config, "execution: {full_fidelity: true}\n")
    with pytest.raises(NotImplementedError, match="execution.full_fidelity"):
        validate_config()
    write_config(clean_config, 'execution: {full_fidelity: "false"}\n')
    with pytest.raises(ValueError, match="execution.full_fidelity"):
        validate_config()


def test_four_site_template_checks_each_placement(isolated_sites, monkeypatch):
    monkeypatch.setenv("SPLASH_CONFIG", str(CONFIGS / "four-site.yaml"))
    placements = {
        "neutronics": "stellar-ai",
        "quantum": "perlmutter",
        "chemistry": "frontier",
        "orchestrator": "aurora",
    }
    endpoints = {
        site: site.upper().replace("-", "_") + "_GLOBUS_ENDPOINT" for site in placements.values()
    }
    for site, name in endpoints.items():
        monkeypatch.setenv(name, f"{site}-test")
    config = load_config(reload=True)
    validate_config(config)
    runtime = AcademyRuntimeFactory(config)
    actual = runtime.placement_dict()
    assert {role: actual[role] for role in runtime.remote_globus_agents()} == placements
    for site, name in endpoints.items():
        assert config.sites[site].endpoint == f"{site}-test"
        with monkeypatch.context() as missing:
            missing.delenv(name)
            with pytest.raises(ValueError, match=name):
                validate_config(load_config(reload=True))


def test_mstdb_does_not_return_surrogate_data(clean_config):
    write_config(clean_config, "backends: {data: {type: mstdb}}\n")
    with pytest.raises(NotImplementedError, match="mstdb"):
        validate_config()
    with pytest.raises(NotImplementedError, match="mstdb"):
        get_data_backend()


def test_remote_table_does_not_dispatch_transport(clean_config):
    write_config(
        clean_config,
        "backends: {neutronics: {type: shift, site: remote}}\n"
        "sites: {remote: {kind: globus_compute, endpoint: example}}\n",
    )
    with pytest.raises(NotImplementedError, match="type=shift"):
        validate_config()
    with pytest.raises(NotImplementedError, match="type=shift"):
        get_backend()


def test_beck_notes_only_flag_ineffective_settings(clean_config):
    config = get_config()
    assert main._beck_config_notes(config, 2, {}) == []
    config.execution.max_parallel_flows = 4
    config.execution.min_successful_flows = 2
    assert main._beck_config_notes(config, 4, {"min_successful_flows": 2}) == []
    config.workflow.always_run_quantum = True
    config.agents.evaluator = "remote"
    config.sites["local"].transfer_collection = "example"
    notes = main._beck_config_notes(config, 1, {})
    assert len(notes) == 5
    for name in (
        "always_run_quantum",
        "max_parallel_flows",
        "min_successful_flows",
        "agents.evaluator",
        "artifact store",
    ):
        assert sum(name in note for note in notes) == 1

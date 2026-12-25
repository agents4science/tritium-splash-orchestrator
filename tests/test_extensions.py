"""Offline checks for the SPLASH configuration and campaign entry points."""

from conftest import write_config

from src.config import ExchangeConfig, get_config


def test_cloud_exchange_url(clean_config):
    default = "https://exchange.academy-agents.org/v1"
    assert ExchangeConfig().url == default
    write_config(clean_config, "exchange: {type: cloud}\n")
    assert get_config().exchange.url == default
    write_config(clean_config, "exchange: {type: cloud, url: https://example.org/custom}\n")
    assert get_config().exchange.url == "https://example.org/custom"

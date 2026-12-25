"""Globus agent launch must preserve Academy's module globals."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.config import SiteConfig
from src.runtime import create_globus_executor


def test_agent_executor_uses_dill_code(monkeypatch):
    """Exercise the executor wiring even in installs without the HPC extra."""
    executor = Mock()
    serializer = Mock()
    dill_code = object()
    strategies = SimpleNamespace(
        ComputeSerializer=serializer, DillCode=lambda: dill_code, CombinedCode=object
    )
    monkeypatch.setitem(sys.modules, "globus_compute_sdk", SimpleNamespace(Executor=executor))
    monkeypatch.setitem(sys.modules, "globus_compute_sdk.serialize", strategies)

    opts = {"max_workers": 3}
    site = SiteConfig(name="test", endpoint="test-endpoint", user_endpoint_config=opts)
    create_globus_executor(site)
    serializer.assert_called_once_with(strategy_code=dill_code)
    executor.assert_called_once_with(
        endpoint_id=site.endpoint, user_endpoint_config=opts, serializer=serializer.return_value
    )


def test_round_trip_academy_worker(monkeypatch):
    """Use the real serializer without creating a client or submitting any work."""
    sdk = pytest.importorskip("globus_compute_sdk")
    from academy.manager import _run_agent_on_worker

    monkeypatch.setattr(sdk, "Executor", lambda **kwargs: kwargs["serializer"])
    serializer = create_globus_executor(SiteConfig(name="test", endpoint="test-endpoint"))
    worker = serializer.deserialize(serializer.serialize(_run_agent_on_worker))
    assert worker is _run_agent_on_worker

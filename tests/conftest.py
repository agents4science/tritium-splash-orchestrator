"""Shared fixtures: isolated artifact store, clean config, all-stub backends."""

import os

import pytest

from src.artifacts import ArtifactStore, reset_artifact_store
from src.backends import reset_all_backends
from src.config import reset_config


@pytest.fixture
def tmp_artifact_store(tmp_path, monkeypatch):
    """Isolated artifact store rooted in a temp dir."""
    monkeypatch.setenv("SPLASH_ARTIFACTS_DIR", str(tmp_path / "artifacts"))
    reset_artifact_store()
    yield ArtifactStore(root=tmp_path / "artifacts")
    reset_artifact_store()


@pytest.fixture
def clean_config(tmp_path, monkeypatch):
    """Reset config/backends and isolate from any local splash.yaml."""
    config_file = tmp_path / "splash-test.yaml"
    config_file.write_text("execution:\n  backend: local\n")
    monkeypatch.setenv("SPLASH_CONFIG", str(config_file))
    # Backend env overrides from the host environment must not leak in.
    for name in ("NEUTRONICS", "CHEMISTRY", "QUANTUM", "DATA", "DFT", "MLFF", "MD", "DELTA"):
        monkeypatch.delenv(f"SPLASH_{name}_TYPE", raising=False)
        monkeypatch.delenv(f"SPLASH_{name}_SITE", raising=False)
        monkeypatch.delenv(f"SPLASH_{name}_BACKEND", raising=False)
    reset_all_backends()
    yield config_file
    reset_all_backends()
    reset_config()


@pytest.fixture
def stub_env(clean_config, tmp_artifact_store, monkeypatch):
    """All-stub environment with mock LLM, suitable for end-to-end flows."""
    monkeypatch.setenv("SPLASH_LLM_PROVIDER", "mock")
    yield tmp_artifact_store


def write_config(path, body: str) -> None:
    path.write_text(body)
    reset_config()
    reset_all_backends()
    os.environ["SPLASH_CONFIG"] = str(path)

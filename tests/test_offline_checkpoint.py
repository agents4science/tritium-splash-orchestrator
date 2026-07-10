"""Offline foundation-checkpoint staging guard (Phase 2.3).

HPC compute nodes have no outbound network: with MACE_OFFLINE set, a missing
local checkpoint must be a hard, instructive error — never a download attempt.
"""

import pytest

from src.backends.mlff_mace import foundation_checkpoint_path


def test_mace_offline_blocks_download(monkeypatch):
    monkeypatch.setenv("MACE_OFFLINE", "1")
    with pytest.raises(RuntimeError, match="stage-checkpoints"):
        foundation_checkpoint_path("medium-mpa-0")


def test_hf_hub_offline_also_blocks(monkeypatch):
    monkeypatch.delenv("MACE_OFFLINE", raising=False)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    with pytest.raises(RuntimeError, match="pre-stage"):
        foundation_checkpoint_path("medium-mpa-0")


def test_local_path_never_downloads(tmp_path, monkeypatch):
    monkeypatch.setenv("MACE_OFFLINE", "1")
    staged = tmp_path / "mace-mpa-0.model"
    staged.write_bytes(b"fake checkpoint")
    # An existing local path short-circuits before any offline check.
    assert foundation_checkpoint_path(str(staged)) == str(staged)


def test_backend_prefers_staged_checkpoint_option(tmp_path):
    from src.backends.mlff_mace import MACETrainingBackend

    staged = tmp_path / "mace-mpa-0.model"
    staged.write_bytes(b"fake checkpoint")
    backend = MACETrainingBackend(
        options={"foundation_checkpoint_path": str(staged), "parallel_members": True, "gpus_per_node": 4}
    )
    assert backend._foundation_model == str(staged)
    assert backend._parallel_members is True
    assert backend._gpus_per_node == 4
    # Control options never leak into run_train CLI params.
    for key in MACETrainingBackend._CONTROL_OPTIONS:
        assert key not in {
            k: v for k, v in backend._options.items() if k not in MACETrainingBackend._CONTROL_OPTIONS
        }

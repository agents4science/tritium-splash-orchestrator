"""Tier-2 remote DFT dispatch + MLP placement validation (Phase 2).

DFT labels travel by value, so a locally-placed ChemistryAgent may dispatch
labeling through Globus Compute. MLFF/MD never dispatch per-backend —
validate_config fails fast instead.
"""

import pytest

from src.backends.globus_dft import GlobusDFTBackend
from src.config import get_config, load_config, validate_config

from tests.conftest import write_config


class _FakeFuture:
    def __init__(self, value):
        self._value = value

    def result(self):
        return self._value


class _FakeExecutor:
    def __init__(self, value):
        self.value = value
        self.submitted = []

    def submit(self, fn, **kwargs):
        self.submitted.append((fn.__name__, kwargs))
        return _FakeFuture(self.value)


def test_labels_roundtrip_through_fake_executor():
    backend = GlobusDFTBackend(endpoint_id="0000-fake", site_name="frontier")
    backend._executor = _FakeExecutor(
        {
            "status": "completed",
            "labels": [{"symbols": ["Li"], "energy_ev": -1.0}],
            "n_labeled": 1,
            "n_failed": 0,
            "provenance": "cp2k/2025.1",
            "stub": False,
            "failures": [],
            "compute_time_s": 4.2,
        }
    )
    result = backend.label_configurations([{"symbols": ["Li"], "positions": [[0, 0, 0]]}])
    assert result.n_labeled == 1
    assert result.provenance == "cp2k/2025.1@frontier"
    assert result.stub is False
    fn_name, kwargs = backend._executor.submitted[0]
    assert fn_name == "run_cp2k_labeling"
    assert kwargs["material"] == "FLiBe"


def test_remote_error_is_recorded_not_fatal():
    backend = GlobusDFTBackend(endpoint_id="0000-fake", site_name="frontier")
    backend._executor = _FakeExecutor(
        {"status": "error", "error": "CP2K not available on the endpoint"}
    )
    result = backend.label_configurations([{"symbols": ["Li"], "positions": [[0, 0, 0]]}])
    assert result.n_labeled == 0
    assert result.n_failed == 1
    assert "CP2K not available" in result.failures[0]["error"]


def test_generate_configurations_is_local_and_deterministic():
    backend = GlobusDFTBackend(endpoint_id="0000-fake", site_name="frontier")
    a = backend.generate_configurations("FLiBe", 900.0, n_configs=2, seed=7)
    b = backend.generate_configurations("FLiBe", 900.0, n_configs=2, seed=7)
    assert a == b
    assert len(a) == 2


# ---------------------------------------------------------------------------
# validate_config fail-fast trio
# ---------------------------------------------------------------------------


def _load(clean_config, body: str):
    write_config(clean_config, body)
    return load_config(reload=True)


def test_validate_rejects_mlff_md_site_mismatch(clean_config):
    config = _load(
        clean_config,
        "backends:\n"
        "  mlff: {type: mace, site: frontier}\n"
        "  md: {type: lammps, site: perlmutter}\n"
        "agents:\n"
        "  chemistry: frontier\n"
        "sites:\n"
        "  frontier: {kind: globus_compute, gpu_vendor: amd}\n"
        "  perlmutter: {kind: globus_compute, gpu_vendor: nvidia}\n",
    )
    with pytest.raises(ValueError, match="mlff.site.*must equal.*md.site"):
        validate_config(config)


def test_validate_requires_chemistry_placement_for_remote_mlff(clean_config):
    config = _load(
        clean_config,
        "backends:\n"
        "  mlff: {type: mace, site: frontier}\n"
        "  md: {type: lammps, site: frontier}\n"
        "sites:\n"
        "  frontier: {kind: globus_compute, gpu_vendor: amd}\n",
    )
    with pytest.raises(ValueError, match="requires agents.chemistry"):
        validate_config(config)


def test_validate_accepts_colocated_chemistry_placement(clean_config):
    config = _load(
        clean_config,
        "backends:\n"
        "  mlff: {type: mace, site: frontier}\n"
        "  md: {type: lammps, site: frontier}\n"
        "agents:\n"
        "  chemistry: frontier\n"
        "exchange:\n"
        "  type: local\n"
        "sites:\n"
        "  frontier: {kind: globus_compute, gpu_vendor: amd, endpoint: 0000-fake}\n",
    )
    # MLP placement is consistent — no error (the exchange guard only fires
    # for remote execution backends, and this config stays execution: local).
    validate_config(config)


def test_validate_vasp_declared_amd_fails(clean_config):
    config = _load(
        clean_config,
        "backends:\n"
        "  dft: {type: vasp, site: frontier}\n"
        "agents:\n"
        "  chemistry: frontier\n"
        "sites:\n"
        "  frontier: {kind: globus_compute, gpu_vendor: amd, endpoint: 0000-fake}\n",
    )
    with pytest.raises(ValueError, match="NVIDIA-only"):
        validate_config(config)


def test_validate_remote_dft_needs_placement_or_endpoint(clean_config):
    config = _load(
        clean_config,
        "backends:\n"
        "  dft: {type: cp2k, site: frontier}\n"
        "sites:\n"
        "  frontier: {kind: globus_compute, gpu_vendor: amd}\n",
    )
    with pytest.raises(ValueError, match="dft.site"):
        validate_config(config)


def test_transfer_adapter_called_on_cross_site_miss(tmp_artifact_store):
    """resolve() consults the installed adapter before failing cross-site."""
    from src.artifacts import ArtifactManifest

    store = tmp_artifact_store

    class _FakeAdapter:
        def __init__(self):
            self.calls = []

        def fetch(self, manifest, dest_root):
            self.calls.append((manifest.tag, str(dest_root)))
            staged = dest_root / "staged.bin"
            staged.write_bytes(b"payload")
            return staged

    adapter = _FakeAdapter()
    store.set_transfer_adapter(adapter)
    manifest = ArtifactManifest(
        artifact_id="a1",
        kind="mlff_model",
        tag="committee-m0",
        version=1,
        site="frontier",
        uri="file:///lustre/frontier/splash/artifacts/model.model",
        sha256="0" * 64,
        n_bytes=7,
        created_at=0.0,
    )
    path = store.resolve(manifest)
    assert path.read_bytes() == b"payload"
    assert adapter.calls == [("committee-m0", str(store.root))]

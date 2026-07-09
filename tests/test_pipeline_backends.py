"""Pipeline backend stubs: ABC conformance, GPU-vendor guard, factory fallback."""

import importlib.util

from conftest import write_config

from src.backends import (
    get_delta_backend,
    get_dft_backend,
    get_md_backend,
    get_mlff_backend,
    reset_all_backends,
)
from src.backends.delta_base import DeltaLearningBackend
from src.backends.dft_base import DFTBackend
from src.backends.dft_cp2k import CP2KDFTBackend
from src.backends.dft_surrogate import SurrogateDFTBackend, VASPDFTBackendStub
from src.backends.md_base import MDBackend, MDResult
from src.backends.md_surrogate import SurrogateMDBackend
from src.backends.mlff_base import MLFFBackend, TrainingResult
from src.backends.mlff_surrogate import SurrogateMLFFBackend
from src.backends.quantum_mp2_delta import PySCFMP2DeltaBackend, SurrogateDeltaBackend


def test_stub_backends_conform_to_their_abcs():
    cases = [
        (SurrogateDFTBackend(), DFTBackend),
        (VASPDFTBackendStub(), DFTBackend),
        (SurrogateMLFFBackend(), MLFFBackend),
        (SurrogateMDBackend(), MDBackend),
        (SurrogateDeltaBackend(), DeltaLearningBackend),
    ]
    for backend, abc in cases:
        assert isinstance(backend, abc)
        assert backend.is_available() is True
        assert isinstance(backend.name, str) and backend.name
        assert isinstance(backend.location, str) and backend.location


def test_gpu_vendor_declarations():
    # VASP is licensed and NVIDIA-only; CP2K and the surrogate run anywhere
    # (incl. Frontier's AMD GPUs) per the collaborator emails.
    assert VASPDFTBackendStub.compatible_gpu_vendors == {"nvidia"}
    assert CP2KDFTBackend.compatible_gpu_vendors is None
    assert SurrogateDFTBackend.compatible_gpu_vendors is None


def test_surrogate_dft_labels_all_configs():
    backend = SurrogateDFTBackend(seed=1)
    configs = backend.generate_configurations("FLiBe", 900.0, n_configs=3)
    assert len(configs) == 3
    for config in configs:
        assert config["symbols"] and len(config["positions"]) == len(config["symbols"])
        assert config["pbc"] is True

    result = backend.label_configurations(configs)
    assert result.n_labeled == 3 and result.n_failed == 0
    assert result.stub is True
    for label in result.labels:
        assert isinstance(label["energy_ev"], float)
        assert len(label["forces_ev_a"]) == len(label["symbols"])

    vasp_label = VASPDFTBackendStub().label_configurations(configs).labels[0]
    assert vasp_label["provenance"] == "vasp-stub"


def test_surrogate_mlff_trains_committee_and_registers_checkpoints(tmp_artifact_store):
    dataset = tmp_artifact_store.seed_synthetic_dataset(tag="mlff-test", n_configs=4)
    result = SurrogateMLFFBackend(seed=0).train(dataset.to_dict(), tag="mlff-test", n_committee=2)
    assert isinstance(result, TrainingResult)
    assert result.committee_size == 2 and len(result.model_manifests) == 2
    assert result.dataset_version == dataset.version
    assert result.stub is True
    assert tmp_artifact_store.latest("mlff_model", "mlff-test-m0") is not None
    assert tmp_artifact_store.latest("mlff_model", "mlff-test-m1") is not None


def test_surrogate_md_uncertainty_decays_with_dataset_version():
    backend = SurrogateMDBackend(seed=0)

    def run(version):
        manifests = [{"metadata": {"trained_on_version": version}}]
        return backend.run_md(manifests, temperature_k=900.0, n_steps=10000)

    bootstrap = backend.run_md([], temperature_k=900.0, n_steps=10000)
    v0, v3 = run(0), run(3)

    for result in (bootstrap, v0, v3):
        assert isinstance(result, MDResult)
        assert result.tritium_diffusivity_cm2_s > 0
        assert result.stub is True
    # No committee at all (pretrained bootstrap) is the most uncertain;
    # disagreement then decays as the fine-tuning dataset grows.
    assert bootstrap.metrics["mean_uncertainty"] >= v0.metrics["mean_uncertainty"]
    assert v3.metrics["mean_uncertainty"] < v0.metrics["mean_uncertainty"]
    assert v3.high_uncertainty_fraction <= v0.high_uncertainty_fraction
    # Flagged frames carry the configs that feed the pending AL queue.
    if v0.high_uncertainty_fraction > 0:
        assert v0.uncertain_configs
        assert "committee_uncertainty" in v0.uncertain_configs[0]


def test_surrogate_delta_corrections_shape():
    configs = SurrogateDFTBackend(seed=2).generate_configurations("FLiBe", 900.0, n_configs=3)
    result = SurrogateDeltaBackend(seed=0).compute_delta_labels(configs)
    assert result.n_clusters == 3 and len(result.corrections) == 3
    assert result.method == "mp2" and result.stub is True
    assert result.average_correction_ev != 0


def test_dft_factory_blocks_vasp_on_amd_site(clean_config, capsys):
    write_config(
        clean_config,
        "backends:\n"
        "  dft:\n    type: vasp\n    site: frontier\n"
        "sites:\n"
        "  frontier:\n    kind: local\n    gpu_vendor: amd\n",
    )
    backend = get_dft_backend()
    assert type(backend) is SurrogateDFTBackend  # not the VASP stub
    assert "falling back to surrogate DFT" in capsys.readouterr().out


def test_dft_factory_allows_vasp_on_nvidia_site(clean_config):
    write_config(
        clean_config,
        "backends:\n"
        "  dft:\n    type: vasp\n    site: polaris\n"
        "sites:\n"
        "  polaris:\n    kind: local\n    gpu_vendor: nvidia\n",
    )
    assert type(get_dft_backend()) is VASPDFTBackendStub


def test_dft_factory_env_override_falls_back_without_cp2k(clean_config, monkeypatch):
    monkeypatch.setenv("SPLASH_DFT_TYPE", "cp2k")
    # No CP2K binary on PATH in CI: availability check must fail closed.
    monkeypatch.setenv("CP2K_COMMAND", "cp2k-binary-that-does-not-exist")
    reset_all_backends()
    assert type(get_dft_backend()) is SurrogateDFTBackend


def test_mlff_and_md_factories_default_to_surrogate(clean_config):
    assert type(get_mlff_backend()) is SurrogateMLFFBackend
    assert type(get_md_backend()) is SurrogateMDBackend


def test_md_factory_falls_back_when_lammps_missing(clean_config, monkeypatch):
    if importlib.util.find_spec("lammps") is not None:
        import pytest

        pytest.skip("lammps installed; fallback path not exercised")
    monkeypatch.setenv("SPLASH_MD_TYPE", "lammps")
    reset_all_backends()
    assert type(get_md_backend()) is SurrogateMDBackend


def test_delta_factory_default_and_mp2_selection(clean_config, monkeypatch):
    assert type(get_delta_backend()) is SurrogateDeltaBackend

    monkeypatch.setenv("SPLASH_DELTA_TYPE", "mp2")
    reset_all_backends()
    backend = get_delta_backend()
    if importlib.util.find_spec("pyscf") is not None:
        assert type(backend) is PySCFMP2DeltaBackend
    else:
        assert type(backend) is SurrogateDeltaBackend

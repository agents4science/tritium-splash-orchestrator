"""Artifact store: versioning, lineage, pending-queue claims, concurrency."""

import json
import subprocess
import sys
from pathlib import Path

from src.artifacts import ArtifactManifest, ArtifactStore

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_register_json_bumps_version_per_kind_tag(tmp_artifact_store):
    store = tmp_artifact_store
    m1 = store.register_json("dataset", "flibe", {"configs": [1]})
    m2 = store.register_json("dataset", "flibe", {"configs": [1, 2]})
    other_tag = store.register_json("dataset", "other", {"configs": []})
    other_kind = store.register_json("mlff_model", "flibe", {"ckpt": 0})

    assert (m1.version, m2.version) == (1, 2)
    assert other_tag.version == 1
    assert other_kind.version == 1
    assert store.latest("dataset", "flibe").artifact_id == m2.artifact_id


def test_get_and_history(tmp_artifact_store):
    store = tmp_artifact_store
    manifests = [store.register_json("dataset", tag, {"i": i}) for i, tag in enumerate(["b", "a", "a"])]

    fetched = store.get(manifests[0].artifact_id)
    assert fetched is not None
    assert fetched.tag == "b"
    assert store.get("nonexistent-id") is None

    history = store.history("dataset")
    assert [(m.tag, m.version) for m in history] == [("a", 1), ("a", 2), ("b", 1)]
    assert [m.version for m in store.history("dataset", "a")] == [1, 2]


def test_claim_pending_consumes_exactly_once(tmp_artifact_store):
    store = tmp_artifact_store
    store.register_json("pending_configs", "flibe", {"configs": [1]}, metadata={"consumed": False})
    store.register_json("pending_configs", "flibe", {"configs": [2]}, metadata={"consumed": False})
    store.register_json("pending_configs", "other", {"configs": [3]}, metadata={"consumed": False})

    claimed = store.claim_pending("pending_configs", "flibe")
    assert len(claimed) == 2
    # Second claim sees everything already consumed.
    assert store.claim_pending("pending_configs", "flibe") == []
    # Other tags are untouched.
    assert len(store.claim_pending("pending_configs", "other")) == 1


def test_update_metadata(tmp_artifact_store):
    store = tmp_artifact_store
    manifest = store.register_json("dataset", "flibe", {"configs": []})
    updated = store.update_metadata(manifest.artifact_id, n_configs=5, note="x")
    assert updated.metadata["n_configs"] == 5
    assert store.get(manifest.artifact_id).metadata["note"] == "x"
    assert store.update_metadata("nonexistent-id", a=1) is None


def test_resolve_and_load_json_roundtrip(tmp_artifact_store):
    store = tmp_artifact_store
    payload = {"configs": [{"symbols": ["Li", "F"]}], "n_configs": 1}
    manifest = store.register_json("dataset", "flibe", payload)

    path = store.resolve(manifest)
    assert path.exists()
    assert store.load_json(manifest) == payload
    # Manifests also resolve from their dict form (template-machinery path).
    assert store.load_json(manifest.to_dict()) == payload


def test_register_file_preserves_suffix_and_content(tmp_artifact_store, tmp_path):
    store = tmp_artifact_store
    src = tmp_path / "traj.extxyz"
    src.write_text("3\nLattice\nLi 0 0 0\n")
    manifest = store.register_file("trajectory", "flibe", src)
    assert manifest.uri.endswith("flibe-v1.extxyz")
    assert store.resolve(manifest).read_text() == src.read_text()
    assert manifest.n_bytes == len(src.read_bytes())


def test_lineage_recorded(tmp_artifact_store):
    store = tmp_artifact_store
    dataset = store.register_json("dataset", "flibe", {"configs": []})
    model = store.register_json(
        "mlff_model", "flibe-m0", {"ckpt": 1}, lineage={"dataset": dataset.artifact_id}
    )
    assert store.get(model.artifact_id).lineage["dataset"] == dataset.artifact_id


def test_seed_synthetic_dataset(tmp_artifact_store):
    store = tmp_artifact_store
    manifest = store.seed_synthetic_dataset(tag="seed-test", n_configs=4)
    assert manifest.metadata["synthetic"] is True
    data = store.load_json(manifest)
    assert data["n_configs"] == 4
    for config in data["configs"]:
        assert config["symbols"] and len(config["positions"]) == len(config["symbols"])
        assert "energy_ev" in config and len(config["forces_ev_a"]) == len(config["symbols"])


def test_manifest_dict_roundtrip_ignores_unknown_keys(tmp_artifact_store):
    manifest = tmp_artifact_store.register_json("dataset", "flibe", {})
    data = manifest.to_dict()
    data["future_field"] = "ignored"
    assert ArtifactManifest.from_dict(data).artifact_id == manifest.artifact_id


_WORKER_SCRIPT = """
import sys
sys.path.insert(0, {repo!r})
from src.artifacts import ArtifactStore
store = ArtifactStore(root={root!r})
for i in range({n}):
    store.register_json("dataset", "concurrent", {{"worker": {worker}, "i": i}})
"""


def test_concurrent_registration_keeps_index_consistent(tmp_path):
    """Parallel flows on one host share the store; the flock must hold."""
    root = str(tmp_path / "artifacts")
    n_workers, n_each = 4, 5
    procs = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                _WORKER_SCRIPT.format(repo=str(REPO_ROOT), root=root, n=n_each, worker=w),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        for w in range(n_workers)
    ]
    for proc in procs:
        _, stderr = proc.communicate(timeout=120)
        assert proc.returncode == 0, stderr.decode()

    with open(Path(root) / "index.json") as f:
        index = json.load(f)
    entries = [e for e in index["artifacts"] if e["tag"] == "concurrent"]
    assert len(entries) == n_workers * n_each
    versions = sorted(e["version"] for e in entries)
    assert versions == list(range(1, n_workers * n_each + 1))


def test_corrupt_index_raises(tmp_artifact_store, monkeypatch):
    """A corrupt index must fail loudly, never silently forget artifacts."""
    import pytest as _pytest

    monkeypatch.delenv("SPLASH_ARTIFACTS_RECOVER", raising=False)
    store = tmp_artifact_store
    store.register_json(kind="dataset", tag="corruption-probe", obj={"x": 1})
    store._index_path.write_text("{ this is not json")
    with _pytest.raises(RuntimeError, match="Artifact index corrupt"):
        store.latest("dataset", "corruption-probe")


def test_corrupt_index_recover_env_quarantines(tmp_artifact_store, monkeypatch):
    store = tmp_artifact_store
    store.register_json(kind="dataset", tag="corruption-probe", obj={"x": 1})
    store._index_path.write_text("{ this is not json")
    monkeypatch.setenv("SPLASH_ARTIFACTS_RECOVER", "1")
    assert store.latest("dataset", "corruption-probe") is None  # fresh index
    quarantined = list(store.root.glob("index.json.corrupt-*"))
    assert len(quarantined) == 1

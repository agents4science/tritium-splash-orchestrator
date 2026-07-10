"""Artifact store for datasets, model checkpoints, and physics tables.

Design contract for distributed deployments (agents may live on different
sites with no shared filesystem):

1. **Manifests travel by value; payloads stay with their owner.** Step
   outputs and agent messages never carry a bare path — they carry an
   :class:`ArtifactManifest` dict (``artifact_id``, ``kind``, ``version``,
   ``site``, ``uri``, ``sha256``, ``n_bytes``, ``lineage``). Manifests are
   plain JSON and flow through the orchestrator template machinery untouched.
2. **Small data goes by value.** Active-learning configurations and DFT
   labels are embedded directly in step outputs, keeping cross-agent traffic
   independent of any filesystem (and under remote-executor result limits).
3. **Large payloads (checkpoints, trajectories) are site-local by design.**
   Producers and consumers of large artifacts (MLFF training ↔ MD) must be
   co-located on the same site; :meth:`ArtifactStore.resolve` has a same-site
   fast path now and a transfer-adapter slot for cross-site fetch later.

The on-disk layout is ``<root>/index.json`` plus ``<root>/<kind>/`` payload
directories. Index updates use an exclusive lock file + atomic rename, which
is sufficient because a single store is only ever shared by co-located
processes.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

try:
    import fcntl

    _FCNTL_AVAILABLE = True
except ImportError:  # pragma: no cover - non-POSIX platforms
    _FCNTL_AVAILABLE = False


@dataclass
class ArtifactManifest:
    """Reference to an artifact payload, safe to pass between agents by value."""

    artifact_id: str
    kind: str
    tag: str
    version: int
    site: str
    uri: str
    sha256: str
    n_bytes: int
    created_at: float
    lineage: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ArtifactManifest:
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})


class ArtifactStore:
    """Per-site local artifact store with versioned, lineage-tracked entries."""

    def __init__(self, root: str | Path | None = None, site: str = "local") -> None:
        if root is None:
            root = os.environ.get("SPLASH_ARTIFACTS_DIR") or _root_from_config()
        self.root = Path(root)
        self.site = site
        self.root.mkdir(parents=True, exist_ok=True)
        self._index_path = self.root / "index.json"
        self._lock_path = self.root / "index.lock"
        self._transfer: Any = None

    def set_transfer_adapter(self, adapter: Any) -> None:
        """Install a cross-site fetch adapter (see src/transfer.py).

        Fires only on a manifest-resolution MISS; co-location stays the
        default data-movement contract.
        """
        self._transfer = adapter

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def register_json(
        self,
        kind: str,
        tag: str,
        obj: Any,
        lineage: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ArtifactManifest:
        """Register a JSON-serializable payload as a new artifact version."""
        payload = json.dumps(obj, default=str).encode()
        return self._register_bytes(kind, tag, payload, ".json", lineage, metadata)

    def register_file(
        self,
        kind: str,
        tag: str,
        src_path: str | Path,
        lineage: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ArtifactManifest:
        """Copy an existing file into the store as a new artifact version."""
        src = Path(src_path)
        payload = src.read_bytes()
        return self._register_bytes(kind, tag, payload, src.suffix or ".bin", lineage, metadata)

    def _register_bytes(
        self,
        kind: str,
        tag: str,
        payload: bytes,
        suffix: str,
        lineage: dict[str, Any] | None,
        metadata: dict[str, Any] | None,
    ) -> ArtifactManifest:
        with self._locked_index() as index:
            version = 1 + max(
                (e["version"] for e in index["artifacts"] if e["kind"] == kind and e["tag"] == tag),
                default=0,
            )
            artifact_id = str(uuid.uuid4())
            rel_path = Path(kind) / f"{tag}-v{version}{suffix}"
            dest = self.root / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(dest.suffix + ".tmp")
            tmp.write_bytes(payload)
            tmp.replace(dest)

            manifest = ArtifactManifest(
                artifact_id=artifact_id,
                kind=kind,
                tag=tag,
                version=version,
                site=self.site,
                uri=f"file://{dest.resolve()}",
                sha256=hashlib.sha256(payload).hexdigest(),
                n_bytes=len(payload),
                created_at=time.time(),
                lineage=dict(lineage or {}),
                metadata=dict(metadata or {}),
            )
            index["artifacts"].append(manifest.to_dict())
        return manifest

    # ------------------------------------------------------------------
    # Lookup
    # ------------------------------------------------------------------

    def get(self, artifact_id: str) -> ArtifactManifest | None:
        for entry in self._read_index()["artifacts"]:
            if entry["artifact_id"] == artifact_id:
                return ArtifactManifest.from_dict(entry)
        return None

    def latest(self, kind: str, tag: str) -> ArtifactManifest | None:
        candidates = [
            e
            for e in self._read_index()["artifacts"]
            if e["kind"] == kind and e["tag"] == tag
        ]
        if not candidates:
            return None
        return ArtifactManifest.from_dict(max(candidates, key=lambda e: e["version"]))

    def history(self, kind: str, tag: str | None = None) -> list[ArtifactManifest]:
        entries = [
            e
            for e in self._read_index()["artifacts"]
            if e["kind"] == kind and (tag is None or e["tag"] == tag)
        ]
        entries.sort(key=lambda e: (e["tag"], e["version"]))
        return [ArtifactManifest.from_dict(e) for e in entries]

    def claim_pending(self, kind: str, tag: str) -> list[ArtifactManifest]:
        """Atomically take ownership of all unconsumed artifacts of (kind, tag).

        Marks them consumed under the index lock, so concurrent flows of the
        same cycle cannot double-label the same pending batch (batch-mode
        active learning: exactly one flow merges the cycle's pool).
        """
        claimed: list[ArtifactManifest] = []
        with self._locked_index() as index:
            for entry in index["artifacts"]:
                if (
                    entry["kind"] == kind
                    and entry["tag"] == tag
                    and not entry.get("metadata", {}).get("consumed")
                ):
                    entry.setdefault("metadata", {})["consumed"] = True
                    claimed.append(ArtifactManifest.from_dict(entry))
        return claimed

    def update_metadata(self, artifact_id: str, **updates: Any) -> ArtifactManifest | None:
        with self._locked_index() as index:
            for entry in index["artifacts"]:
                if entry["artifact_id"] == artifact_id:
                    entry.setdefault("metadata", {}).update(updates)
                    return ArtifactManifest.from_dict(entry)
        return None

    # ------------------------------------------------------------------
    # Payload access
    # ------------------------------------------------------------------

    def resolve(self, manifest: ArtifactManifest | dict[str, Any]) -> Path:
        """Resolve a manifest to a local payload path.

        Same-site ``file://`` URIs resolve directly. Cross-site manifests
        require a transfer adapter (e.g. Globus Transfer), which is not yet
        wired in — co-locate producers and consumers of large artifacts.
        """
        if isinstance(manifest, dict):
            manifest = ArtifactManifest.from_dict(manifest)
        if manifest.uri.startswith("file://"):
            path = Path(manifest.uri[len("file://"):])
            if path.exists():
                return path
        if manifest.site != self.site:
            if self._transfer is not None:
                print(
                    f"[Artifacts] Cross-site fetch {manifest.kind}/{manifest.tag} "
                    f"v{manifest.version} from {manifest.site}"
                )
                return self._transfer.fetch(manifest, self.root)
            raise FileNotFoundError(
                f"Artifact {manifest.kind}/{manifest.tag} v{manifest.version} lives on site "
                f"{manifest.site!r}; cross-site transfer is not configured. Co-locate the "
                "producing and consuming backends on one site, or set "
                "sites.<site>.transfer_collection plus SPLASH_GLOBUS_TRANSFER_REFRESH_TOKEN."
            )
        raise FileNotFoundError(f"Artifact payload missing: {manifest.uri}")

    def load_json(self, manifest: ArtifactManifest | dict[str, Any]) -> Any:
        with open(self.resolve(manifest)) as f:
            return json.load(f)

    # ------------------------------------------------------------------
    # Index handling
    # ------------------------------------------------------------------

    def _read_index(self) -> dict[str, Any]:
        if not self._index_path.exists():
            return {"artifacts": []}
        try:
            with open(self._index_path) as f:
                return json.load(f)
        except json.JSONDecodeError as exc:
            # Silently returning an empty index would forget every artifact
            # and let the next write overwrite the (recoverable) file.
            if os.environ.get("SPLASH_ARTIFACTS_RECOVER") == "1":
                quarantine = self._index_path.with_name(
                    f"index.json.corrupt-{int(time.time())}"
                )
                self._index_path.rename(quarantine)
                print(
                    f"[Artifacts] WARNING: corrupt index quarantined to {quarantine}; "
                    "starting a fresh index"
                )
                return {"artifacts": []}
            raise RuntimeError(
                f"Artifact index corrupt: {self._index_path} ({exc}). "
                "Set SPLASH_ARTIFACTS_RECOVER=1 to quarantine it and start fresh."
            ) from exc

    @contextmanager
    def _locked_index(self):
        self.root.mkdir(parents=True, exist_ok=True)
        lock_file = open(self._lock_path, "w")
        try:
            if _FCNTL_AVAILABLE:
                fcntl.flock(lock_file, fcntl.LOCK_EX)
            index = self._read_index()
            yield index
            tmp = self._index_path.with_suffix(".json.tmp")
            with open(tmp, "w") as f:
                json.dump(index, f, indent=2, default=str)
            tmp.replace(self._index_path)
        finally:
            if _FCNTL_AVAILABLE:
                fcntl.flock(lock_file, fcntl.LOCK_UN)
            lock_file.close()

    # ------------------------------------------------------------------
    # Test/CI helpers
    # ------------------------------------------------------------------

    def seed_synthetic_dataset(self, tag: str = "tritium-flibe", n_configs: int = 8) -> ArtifactManifest:
        """Seed a tiny synthetic labeled dataset (CI/testing only).

        Real campaigns start from a pretrained MACE foundation checkpoint and
        grow the fine-tuning dataset through active learning.
        """
        from .backends.dft_surrogate import synthesize_salt_configurations

        configs = synthesize_salt_configurations(
            material="FLiBe", temperature_k=900.0, n_configs=n_configs, seed=42
        )
        for i, config in enumerate(configs):
            config["energy_ev"] = -4.2 * len(config["symbols"]) + 0.01 * i
            config["forces_ev_a"] = [[0.0, 0.0, 0.0] for _ in config["symbols"]]
            config["provenance"] = "synthetic-seed"
        return self.register_json(
            kind="dataset",
            tag=tag,
            obj={"configs": configs, "n_configs": len(configs)},
            lineage={"source": "seed_synthetic_dataset"},
            metadata={"synthetic": True, "n_configs": len(configs)},
        )


def _root_from_config() -> str:
    try:
        from .config import get_config

        return get_config().artifacts.dir
    except Exception:
        return "artifacts"


_store: ArtifactStore | None = None


def get_artifact_store() -> ArtifactStore:
    """Get or create the process-wide artifact store."""
    global _store
    root = os.environ.get("SPLASH_ARTIFACTS_DIR") or _root_from_config()
    if _store is None or str(_store.root) != str(Path(root)):
        _store = ArtifactStore(root=root)
        # Optional cross-site fetch fallback (env + config gated; see
        # src/transfer.py — None unless explicitly configured).
        try:
            from .transfer import create_transfer_adapter

            adapter = create_transfer_adapter()
            if adapter is not None:
                _store.set_transfer_adapter(adapter)
                print("[Artifacts] Globus Transfer cross-site fetch enabled")
        except Exception:
            pass
    return _store


def reset_artifact_store() -> None:
    global _store
    _store = None

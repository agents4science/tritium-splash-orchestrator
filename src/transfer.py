"""Globus Transfer adapter for cross-site artifact resolution.

Fills the transfer-adapter slot in :class:`src.artifacts.ArtifactStore`:
by default large payloads (datasets, MLFF checkpoints, trajectories) stay
site-local and only manifests travel; when a manifest resolution MISSES
because the payload lives on another site, this adapter can fetch it via
Globus Transfer — it is a fallback, never the primary data path.

Configuration:
    sites.<name>.transfer_collection   Globus collection UUID for the site
    sites.<name>.transfer_base_path    POSIX prefix of the collection root
                                       corresponding to that site's artifact
                                       store root
    SPLASH_GLOBUS_TRANSFER_REFRESH_TOKEN   refresh token (Native App flow —
                                       the working acquisition pattern lives
                                       in the VISTA repo's
                                       scripts/get_olcf_token.py)
    SPLASH_GLOBUS_CLIENT_ID            Native App client UUID

The adapter is wired by ``get_artifact_store()`` only when the token env is
set AND both the local and at least one remote site define
``transfer_collection`` — otherwise resolution keeps today's fail-fast
behavior (co-locate producers and consumers).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .artifacts import ArtifactManifest
    from .config import SiteConfig

REFRESH_TOKEN_ENV = "SPLASH_GLOBUS_TRANSFER_REFRESH_TOKEN"
CLIENT_ID_ENV = "SPLASH_GLOBUS_CLIENT_ID"


class GlobusTransferAdapter:
    """Fetch a remote artifact payload through Globus Transfer."""

    def __init__(
        self,
        sites: dict[str, "SiteConfig"],
        local_site: str,
        refresh_token_env: str = REFRESH_TOKEN_ENV,
        client_id_env: str = CLIENT_ID_ENV,
    ) -> None:
        self._sites = sites
        self._local_site = local_site
        self._refresh_token_env = refresh_token_env
        self._client_id_env = client_id_env
        self._client: Any = None

    def is_configured(self) -> bool:
        local = self._sites.get(self._local_site)
        return bool(
            os.environ.get(self._refresh_token_env)
            and local is not None
            and getattr(local, "transfer_collection", None)
        )

    def _get_client(self):
        if self._client is not None:
            return self._client
        import globus_sdk

        refresh_token = os.environ.get(self._refresh_token_env)
        client_id = os.environ.get(self._client_id_env)
        if not refresh_token or not client_id:
            raise RuntimeError(
                f"Globus Transfer adapter needs {self._refresh_token_env} and "
                f"{self._client_id_env} set (Native App refresh-token flow; see "
                "the VISTA repo's scripts/get_olcf_token.py for the pattern)"
            )
        auth_client = globus_sdk.NativeAppAuthClient(client_id)
        authorizer = globus_sdk.RefreshTokenAuthorizer(refresh_token, auth_client)
        self._client = globus_sdk.TransferClient(authorizer=authorizer)
        return self._client

    def fetch(
        self,
        manifest: "ArtifactManifest",
        dest_root: Path,
        timeout_s: float = 600.0,
    ) -> Path:
        """Transfer one artifact payload from its home site to dest_root.

        Maps the manifest's ``file://`` URI onto the source collection via
        the source site's ``transfer_base_path``, submits a checksummed
        transfer, and waits for completion.
        """
        import globus_sdk

        source_site = self._sites.get(manifest.site)
        local_site = self._sites.get(self._local_site)
        if source_site is None or not source_site.transfer_collection:
            raise RuntimeError(
                f"Site {manifest.site!r} defines no transfer_collection; cannot fetch "
                f"{manifest.kind}/{manifest.tag} v{manifest.version}"
            )
        if local_site is None or not local_site.transfer_collection:
            raise RuntimeError(
                f"Local site {self._local_site!r} defines no transfer_collection"
            )

        src_abs = manifest.uri[len("file://"):]
        src_base = source_site.transfer_base_path or "/"
        if not src_abs.startswith(src_base):
            raise RuntimeError(
                f"Artifact path {src_abs} is outside site {manifest.site!r}'s "
                f"transfer_base_path {src_base}"
            )
        src_collection_path = src_abs[len(src_base):].lstrip("/")

        suffix = Path(src_abs).suffix
        dest_rel = Path(manifest.kind) / f"{manifest.tag}-v{manifest.version}{suffix}"
        dest_abs = Path(dest_root) / dest_rel
        dest_abs.parent.mkdir(parents=True, exist_ok=True)
        dest_base = local_site.transfer_base_path or str(dest_root)
        dest_collection_path = str(dest_abs)[len(dest_base):].lstrip("/") if str(
            dest_abs
        ).startswith(dest_base) else str(dest_rel)

        client = self._get_client()
        task_data = globus_sdk.TransferData(
            client,
            source_endpoint=source_site.transfer_collection,
            destination_endpoint=local_site.transfer_collection,
            verify_checksum=True,
        )
        task_data.add_item(src_collection_path, dest_collection_path)
        task = client.submit_transfer(task_data)
        task_id = task["task_id"]
        print(
            f"[Transfer] Globus transfer {task_id[:8]}… "
            f"{manifest.site}:{src_collection_path} -> {self._local_site}:{dest_collection_path}"
        )
        done = client.task_wait(task_id, timeout=int(timeout_s), polling_interval=10)
        if not done:
            raise TimeoutError(
                f"Globus transfer {task_id} did not complete within {timeout_s}s"
            )
        if not dest_abs.exists():
            raise FileNotFoundError(
                f"Globus transfer {task_id} completed but {dest_abs} is missing — "
                "check transfer_base_path mappings"
            )
        return dest_abs


def create_transfer_adapter() -> GlobusTransferAdapter | None:
    """Build an adapter from config/env, or None when not configured."""
    if not os.environ.get(REFRESH_TOKEN_ENV):
        return None
    try:
        from .config import get_config

        config = get_config()
    except Exception:
        return None
    local_site = config.execution.default_site
    remote_with_collection = [
        name
        for name, site in config.sites.items()
        if name != local_site and site.transfer_collection
    ]
    adapter = GlobusTransferAdapter(sites=config.sites, local_site=local_site)
    if not adapter.is_configured() or not remote_with_collection:
        return None
    return adapter

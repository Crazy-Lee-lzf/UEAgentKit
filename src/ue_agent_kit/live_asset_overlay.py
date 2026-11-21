"""0-3.3 slice 1: session-scoped canonical overlay for live-refreshed assets.

This is the storage-and-proof foundation for in-process index refresh.  It answers
one question: given what the Editor Bridge just reported about a saved asset, is
that report strong enough to be treated as fresher than the frozen index?

It is deliberately **not** wired into the offline read paths yet.  See
``docs/INDEX_LIVE_HOT_UPDATE_DESIGN_20261105.md`` for the remaining work (read-path
audit, non-Blueprint canonical readers, user-save detection).  Until that wiring
lands, this module cannot change what any query returns.

Design constraints it preserves:

* the immutable SQLite index is never written -- the overlay lives in memory for
  the life of one MCP session;
* a bad record can only ever affect the single asset it names;
* nothing here sets ``snapshot-refresh-restart-required``; refreshing one asset
  must never cost an Editor restart.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

OVERLAY_SCHEMA_VERSION = "ueak.liveassetoverlay/1.0"
MAX_OVERLAY_ENTRIES = 64
BLUEPRINT_CLASS = "/Script/Engine.Blueprint"
DATATABLE_CLASS = "/Script/Engine.DataTable"
MATERIAL_INSTANCE_CONSTANT_CLASS = "/Script/Engine.MaterialInstanceConstant"
DATA_ASSET_CLASS = "/Script/Engine.DataAsset"
WORLD_CLASS = "/Script/Engine.World"
SUPPORTED_OVERLAY_CLASSES = frozenset(
    {
        BLUEPRINT_CLASS,
        DATATABLE_CLASS,
        MATERIAL_INSTANCE_CONSTANT_CLASS,
        DATA_ASSET_CLASS,
    }
)

_BP_FALLBACK_BRIDGE_ERROR_CODES = frozenset(
    {
        "blueprint-graph-context-asset-unavailable",
        "blueprint-graph-context-not-blueprint",
        "live-editor-asset-not-blueprint",
        "live-editor-method-unsupported",
        "live-editor-unsupported-asset",
    }
)


def is_supported_overlay_class(asset_class: str) -> bool:
    """Return True for non-World single-file /Game asset classes supported in the overlay."""
    if not isinstance(asset_class, str):
        return False
    normalized = asset_class.strip()
    if not normalized or normalized == WORLD_CLASS:
        return False
    if normalized in SUPPORTED_OVERLAY_CLASSES:
        return True
    return normalized.startswith("/Script/") or (
        normalized.startswith("/Game/") and normalized.endswith("_C")
    )


class LiveOverlayError(ValueError):
    """A refused overlay operation, carrying a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def package_file_for_object_path(project_path: Path, asset_path: str) -> Path:
    """Map one exact /Game Object Path to its on-disk ``.uasset`` file.

    Only plain single-file packages are supported.  World Partition external
    actors and other multi-file packages are refused rather than guessed at.
    """
    if not isinstance(asset_path, str) or not asset_path.startswith("/Game/"):
        raise LiveOverlayError(
            "live-index-refresh-invalid-asset",
            "asset_path must be one exact /Game Object Path.",
        )
    if "." not in asset_path or "\\" in asset_path or ":" in asset_path:
        raise LiveOverlayError(
            "live-index-refresh-invalid-asset",
            "asset_path must be a Package.Object path with no separators or drive prefix.",
        )
    package, _separator, _object = asset_path.partition(".")
    relative = package[len("/Game/") :]
    parts = relative.split("/")
    if not relative or any(part in ("", ".", "..") for part in parts):
        raise LiveOverlayError(
            "live-index-refresh-invalid-asset",
            "asset_path must not contain empty, '.' or '..' segments.",
        )
    return project_path.resolve().parent / "Content" / Path(*parts).with_suffix(".uasset")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalize_inspect_asset_live_payload(
    payload: dict[str, Any],
    *,
    asset_path: str,
    disk_sha256: str,
) -> tuple[str, dict[str, Any]]:
    """Normalize a Bridge ``editor.inspectAssetLive`` response for proof checks.

    Two Bridge inspect payload shapes are supported:
    1. Canonical inspect payloads carrying a ``context`` dict (validated verbatim
       by ``build_overlay_record``).
    2. Live Editor C++ ``editor.inspectAssetLive`` payloads carrying
       ``assetRegistry`` + ``memory`` without ``context``, proved against
       ``assetRegistry.found == True``, ``memory.packageDirty == False``, and
       the verified on-disk ``.uasset`` SHA-256.
    """
    if "context" in payload:
        context = payload.get("context")
        asset_class = str(context.get("assetClass", "")) if isinstance(context, dict) else ""
        return asset_class, payload
    registry = payload.get("assetRegistry")
    memory = payload.get("memory")
    if not isinstance(registry, dict) or not isinstance(memory, dict):
        return "", payload
    if payload.get("available") is False or registry.get("found") is not True:
        return "", {**payload, "available": False}
    if payload.get("readOnly") is False:
        return "", {**payload, "readOnly": False}
    package_dirty = payload["packageDirty"] if "packageDirty" in payload else memory.get("packageDirty")
    if package_dirty is not False:
        return "", {**payload, "available": True, "readOnly": True, "packageDirty": True}
    registry_class = str(registry.get("classPath") or "").strip()
    memory_class = str(memory.get("classPath") or "").strip()
    if registry_class and memory_class and registry_class != memory_class:
        raise LiveOverlayError(
            "live-index-refresh-identity-drift",
            f"AssetRegistry reported {registry_class!r} while loaded memory reported {memory_class!r}.",
        )
    asset_class = registry_class or memory_class
    revision_value = ""
    raw_revision = payload.get("revision")
    if isinstance(raw_revision, dict):
        revision_value = str(raw_revision.get("value", ""))
    elif isinstance(raw_revision, str):
        revision_value = raw_revision
    elif "diskRevision" in payload:
        revision_value = str(payload.get("diskRevision") or "")
    elif disk_sha256:
        revision_value = f"sha256:{disk_sha256}"
    return asset_class, {
        "available": True,
        "readOnly": True,
        "packageDirty": False,
        "editorSessionId": str(payload.get("editorSessionId", "")),
        "context": {
            "schemaVersion": "ueak.liveassetinspect/1.0",
            "assetPath": asset_path,
            "assetClass": asset_class,
            "packageName": str(registry.get("packageName") or asset_path.rsplit(".", 1)[0]),
            "assetName": str(registry.get("assetName") or ""),
            "revision": {"scheme": "file-sha256", "value": revision_value},
            "assetRegistry": dict(registry),
            "memory": dict(memory),
        },
    }


def build_overlay_record(
    *,
    asset_path: str,
    asset_class: str,
    expected_class: str,
    bridge_canonical: dict[str, Any],
    disk_sha256: str,
    editor_session_id: str,
    captured_at_utc: str,
) -> dict[str, Any]:
    """Prove one bridge report and turn it into an overlay record.

    Every refusal is a precise code; nothing is silently accepted.
    """
    if bridge_canonical.get("available") is not True:
        raise LiveOverlayError(
            "live-index-refresh-unavailable",
            "The Bridge did not report an available canonical record for this asset.",
        )
    if bridge_canonical.get("readOnly") is not True:
        raise LiveOverlayError(
            "live-index-refresh-not-readonly",
            "The Bridge did not mark the canonical record as read-only.",
        )
    if bridge_canonical.get("packageDirty") is not False:
        raise LiveOverlayError(
            "live-index-refresh-package-dirty",
            "The package is dirty; save it before refreshing the index so the "
            "overlay cannot describe unsaved memory as disk state.",
        )
    if asset_class == WORLD_CLASS:
        raise LiveOverlayError(
            "live-index-refresh-unsupported-class",
            "World and level packages cannot be installed in the live asset overlay.",
        )
    if expected_class and asset_class != expected_class:
        raise LiveOverlayError(
            "live-index-refresh-identity-drift",
            f"The Bridge reported class {asset_class!r} but the index records "
            f"{expected_class!r}.",
        )
    if not is_supported_overlay_class(asset_class):
        raise LiveOverlayError(
            "live-index-refresh-unsupported-class",
            f"Asset class {asset_class!r} is not supported in the live asset overlay.",
        )
    context = bridge_canonical.get("context")
    if not isinstance(context, dict):
        raise LiveOverlayError(
            "live-index-refresh-no-canonical",
            "The Bridge report has no canonical context object.",
        )
    revision = context.get("revision")
    bridge_revision = ""
    if isinstance(revision, dict):
        bridge_revision = str(revision.get("value", ""))
    if not disk_sha256 or bridge_revision != f"sha256:{disk_sha256}":
        # The whole point of the overlay is that it describes what is on disk.
        # If the two readings disagree we cannot tell which one is stale.
        raise LiveOverlayError(
            "live-index-refresh-stale-proof",
            "The Bridge revision and the on-disk SHA-256 disagree; refusing to "
            "install an overlay record that cannot be proven fresh.",
        )
    return {
        "schemaVersion": OVERLAY_SCHEMA_VERSION,
        "assetPath": asset_path,
        "assetClass": asset_class,
        "revision": f"sha256:{disk_sha256}",
        "canonical": context,
        "editorSessionId": editor_session_id,
        "capturedAtUtc": captured_at_utc,
        "source": "live-editor-canonical",
        "indexFresh": False,
        "overlayUpdated": True,
        # Refreshing one asset must never require an Editor or MCP restart.
        "restartRequired": False,
    }


def prove_and_install(
    *,
    project_path: Any,
    asset_path: str,
    expected_class: str = "",
    call_method: Any,
    captured_at_utc: str,
    overlay: LiveAssetOverlay | None = None,
) -> dict[str, Any]:
    """Prove one saved asset against the live Bridge and install its record.

    This is the single refresh core: the explicit tool, read-path auto-refresh,
    and post-save refresh all call it, so the proof checks (including bridge
    revision == disk sha256 and clean package state) are enforced in one place.
    """
    if not str(project_path):
        raise LiveOverlayError(
            "live-index-refresh-no-project",
            "The live Editor service has no fixed project path.",
        )
    project = Path(str(project_path))
    package_file = package_file_for_object_path(project, asset_path)
    if not package_file.is_file():
        raise LiveOverlayError(
            "live-index-refresh-asset-file-missing",
            "There is no package file on disk for this asset path.",
        )
    disk_sha256 = sha256_file(package_file)
    strict_expected_class = expected_class
    if expected_class == BLUEPRINT_CLASS:
        payload = call_method(
            "editor.getBlueprintGraphContext",
            {"assetPath": asset_path, "offset": 0, "limit": 1},
        )
    elif expected_class:
        if not is_supported_overlay_class(expected_class):
            raise LiveOverlayError(
                "live-index-refresh-unsupported-class",
                f"Asset class {expected_class!r} is not supported in the live asset overlay.",
            )
        payload = call_method("editor.inspectAssetLive", {"assetPath": asset_path})
    else:
        try:
            payload = call_method(
                "editor.getBlueprintGraphContext",
                {"assetPath": asset_path, "offset": 0, "limit": 1},
            )
            strict_expected_class = BLUEPRINT_CLASS
        except Exception as exc:
            if getattr(exc, "code", "") not in _BP_FALLBACK_BRIDGE_ERROR_CODES:
                raise
            payload = call_method("editor.inspectAssetLive", {"assetPath": asset_path})
            strict_expected_class = ""
    if not isinstance(payload, dict):
        raise LiveOverlayError(
            "live-index-refresh-no-canonical",
            "The Editor Bridge returned no canonical object for this asset.",
        )
    asset_class, normalized_payload = _normalize_inspect_asset_live_payload(
        payload,
        asset_path=asset_path,
        disk_sha256=disk_sha256,
    )
    record = build_overlay_record(
        asset_path=asset_path,
        asset_class=asset_class,
        expected_class=strict_expected_class,
        bridge_canonical=normalized_payload,
        disk_sha256=disk_sha256,
        editor_session_id=str(normalized_payload.get("editorSessionId", "")),
        captured_at_utc=captured_at_utc,
    )
    target_overlay = overlay if overlay is not None else get_session_overlay()
    return target_overlay.install(record)


class LiveAssetOverlay:
    """One MCP session's overlay, bounded and dropped on generation change."""

    def __init__(self, max_entries: int = MAX_OVERLAY_ENTRIES) -> None:
        if not isinstance(max_entries, int) or max_entries < 1:
            raise ValueError("max_entries must be a positive integer.")
        self._max_entries = max_entries
        self._records: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []

    def install(self, record: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(record, dict):
            raise ValueError("record must be a dict.")
        asset_path = record.get("assetPath")
        if not isinstance(asset_path, str) or not asset_path:
            raise ValueError("record must carry a non-empty assetPath.")
        if asset_path in self._records:
            self._order.remove(asset_path)
        self._records[asset_path] = dict(record)
        self._order.append(asset_path)
        while len(self._order) > self._max_entries:
            self._records.pop(self._order.pop(0), None)
        return self._records[asset_path]

    def get(self, asset_path: str) -> dict[str, Any] | None:
        record = self._records.get(asset_path)
        return dict(record) if record is not None else None

    def drop_session(self, editor_session_id: str) -> int:
        """Drop every record captured under a different Editor session."""
        stale = [
            path
            for path, record in self._records.items()
            if str(record.get("editorSessionId", "")) != editor_session_id
        ]
        for path in stale:
            self._records.pop(path, None)
            if path in self._order:
                self._order.remove(path)
        return len(stale)

    def clear(self) -> int:
        count = len(self._records)
        self._records.clear()
        self._order.clear()
        return count

    def stats(self) -> dict[str, Any]:
        sessions = sorted(
            {str(record.get("editorSessionId", "")) for record in self._records.values()}
        )
        return {
            "schemaVersion": OVERLAY_SCHEMA_VERSION,
            "entryCount": len(self._records),
            "maxEntries": self._max_entries,
            "editorSessionIds": sessions,
            "assetPaths": list(self._order),
        }

_SESSION_OVERLAY = LiveAssetOverlay()


def get_session_overlay() -> LiveAssetOverlay:
    """The MCP process's overlay: one process serves one fixed project."""
    return _SESSION_OVERLAY


def reset_session_overlay() -> LiveAssetOverlay:
    """Test-only: drop every record and hand back the fresh store."""
    _SESSION_OVERLAY.clear()
    return _SESSION_OVERLAY

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from .database import connect_database, get_schema_version, utc_now_iso
from .memory_schema import CURRENT_MEMORY_SCHEMA_VERSION, MEMORY_MIGRATIONS
from .text_search import build_search_text, expand_query_term, has_cjk, project_cjk


_MEMORY_ID_PATTERN = re.compile(r"^mem_[0-9a-f]{32}$")
_SUBSTRING_TERM_SPLIT = re.compile(r"[\s,，。;；:：!！?？、]+")
MAX_SUBSTRING_TERMS = 8
MAX_SUBSTRING_QUERY_CHARS = 200
MAX_SUBSTRING_SCAN_RECORDS = 2_000
MAX_SUBSTRING_SCAN_CEILING = 10_000
MAX_SUBSTRING_CHUNK_RECORDS = 250
DEFAULT_SUBSTRING_DEADLINE_MS = 120
# ``search_text`` is a duplicate, CJK-expanded projection of the five original
# indexed columns. Weighting it zero in bm25 prevents the duplicate text from
# dominating ASCII relevance while preserving the historical ranked order
# (asserted by the v6-vs-v7 tests; absolute BM25 magnitudes drift slightly
# because the FTS table gained a column). CJK-only substring matches rank 0.0
# and fall back to the existing recency / record-id tie-break; mixed ASCII+CJK
# terms still rank by their ASCII part.
_MEMORY_FTS_BM25_WEIGHTS = "1.0, 1.0, 1.0, 1.0, 1.0, 0.0"
_V6_REQUIRED_TABLES = frozenset(
    {
        "memory_schema_migrations",
        "memory_records",
        "memory_scopes",
        "memory_revisions",
        "memory_artifacts",
        "memory_relations",
        "memory_status_events",
        "memory_records_fts",
        "knowledge_nodes",
        "active_work_items",
        "active_work_node_links",
        "active_work_asset_links",
        "active_work_todos",
        "memory_evidence_chains",
        "memory_l0_events",
        "memory_embeddings",
        "memory_context_state",
        "memory_context_entries",
    }
)
_V6_REQUIRED_RECORD_COLUMNS = frozenset(
    {
        "record_id",
        "project_key",
        "record_type",
        "subject_key",
        "title",
        "body",
        "source_kind",
        "source_ref",
        "confidence",
        "status",
        "content_sha256",
        "evidence_sha256",
        "created_at_utc",
        "observed_at_utc",
        "updated_at_utc",
        "superseded_by_record_id",
        "details_json",
        "node_id",
    }
)
_V6_REQUIRED_FTS_TRIGGERS = frozenset(
    {"memory_records_ai", "memory_records_ad", "memory_records_au"}
)
_MEMORY_FTS_COLUMNS = (
    "subject_key",
    "title",
    "body",
    "source_ref",
    "details_json",
    "search_text",
)
_CONFLICT_DETECTABLE_TYPES = {
    "projectFact",
    "projectRule",
    "decisionRecord",
    "knownIssue",
}


class MemoryRecordType(StrEnum):
    PROJECT_FACT = "projectFact"
    PROJECT_RULE = "projectRule"
    DECISION_RECORD = "decisionRecord"
    KNOWN_ISSUE = "knownIssue"
    TASK_RECORD = "taskRecord"
    RUNTIME_EVIDENCE = "runtimeEvidence"


class MemorySourceKind(StrEnum):
    USER_CONFIRMED = "user-confirmed"
    TOOL_OBSERVED = "tool-observed"
    MODEL_INFERRED = "model-inferred"


class MemoryStatus(StrEnum):
    VALID = "valid"
    STALE = "stale"
    CONFLICTED = "conflicted"
    SUPERSEDED = "superseded"
    UNVERIFIED = "unverified"


class MemoryScopeType(StrEnum):
    PROJECT = "project"
    ASSET = "asset"
    SYMBOL = "symbol"
    GRAPH = "graph"
    NODE = "node"
    DATA_TABLE_ROW = "dataTableRow"
    LOG = "log"
    FILE = "file"
    EXTERNAL = "external"


class MemoryRelationKind(StrEnum):
    CONFLICTS_WITH = "conflictsWith"
    SUPERSEDES = "supersedes"
    SUPPORTS = "supports"
    DERIVED_FROM = "derivedFrom"


@dataclass(frozen=True)
class MemoryScope:
    scope_type: MemoryScopeType | str
    scope_key: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MemoryRevision:
    asset_path: str
    revision: str
    revision_stable: bool = True


@dataclass(frozen=True)
class MemoryArtifact:
    artifact_kind: str
    artifact_ref: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MemoryRelation:
    relation_kind: MemoryRelationKind
    target_record_id: str
    created_at_utc: str
    details: dict[str, Any]


@dataclass(frozen=True)
class MemoryRecordDraft:
    project_key: str
    record_type: MemoryRecordType | str
    subject_key: str
    title: str
    body: str
    source_kind: MemorySourceKind | str
    source_ref: str = ""
    confidence: float = 1.0
    observed_at_utc: str = ""
    scopes: Sequence[MemoryScope] = ()
    revision_set: Sequence[MemoryRevision] = ()
    artifacts: Sequence[MemoryArtifact] = ()
    details: dict[str, Any] = field(default_factory=dict)
    record_id: str = ""
    node_id: str = ""


@dataclass(frozen=True)
class MemoryRecord:
    record_id: str
    project_key: str
    record_type: MemoryRecordType
    subject_key: str
    title: str
    body: str
    source_kind: MemorySourceKind
    source_ref: str
    confidence: float
    status: MemoryStatus
    content_sha256: str
    evidence_sha256: str
    created_at_utc: str
    observed_at_utc: str
    updated_at_utc: str
    superseded_by_record_id: str
    node_id: str
    scopes: tuple[MemoryScope, ...]
    revision_set: tuple[MemoryRevision, ...]
    artifacts: tuple[MemoryArtifact, ...]
    relations: tuple[MemoryRelation, ...]
    details: dict[str, Any]
    hit_count: int = 0
    last_used_at_utc: str = ""
    archived_at_utc: str = ""
    similar_existing_records: tuple[dict[str, Any], ...] = field(default=(), compare=False)
    length_warning: str = field(default="", compare=False)


WRITE_BODY_LENGTH_WARNING_THRESHOLD = 1500
MAX_SIMILAR_EXISTING_RECORDS = 3


@dataclass(frozen=True)
class MemoryAlias:
    alias_id: str
    project_key: str
    alias: str
    alias_lower: str
    canonical: str
    scope_roots: tuple[str, ...]
    notes: str
    created_at_utc: str
    updated_at_utc: str

    def to_payload(self) -> dict[str, Any]:
        return {
            "aliasId": self.alias_id,
            "projectKey": self.project_key,
            "alias": self.alias,
            "aliasLower": self.alias_lower,
            "canonical": self.canonical,
            "scopeRoots": list(self.scope_roots),
            "notes": self.notes,
            "createdAtUtc": self.created_at_utc,
            "updatedAtUtc": self.updated_at_utc,
        }


@dataclass(frozen=True)
class RevisionInvalidationResult:
    checked_record_ids: tuple[str, ...]
    stale_record_ids: tuple[str, ...]
    reasons: dict[str, dict[str, Any]]
    # record_id -> asset paths the index knows but carries no revision for, so
    # the comparison could neither confirm nor refute them (status unchanged).
    unverifiable: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class MemorySearchHit:
    record: MemoryRecord
    rank: float


@dataclass(frozen=True)
class MemoryBoundedSearchOutcome:
    """Result of a bounded search: FTS first, CJK literal substring fallback.

    ``mode`` is ``fts`` or ``cjk-substring``. The fallback is intentionally
    explicit so callers can report provenance instead of pretending the FTS
    index matched.
    """

    hits: tuple[MemorySearchHit, ...]
    mode: str
    scanned: int = 0
    scan_limit: int = 0
    truncated: bool = False
    timed_out: bool = False
    query_clipped: bool = False


_ALLOWED_STATUS_TRANSITIONS = {
    MemoryStatus.VALID: {
        MemoryStatus.STALE,
        MemoryStatus.CONFLICTED,
        MemoryStatus.SUPERSEDED,
        # An in-place edit invalidates the evidence the record was verified on.
        MemoryStatus.UNVERIFIED,
    },
    MemoryStatus.UNVERIFIED: {
        MemoryStatus.VALID,
        MemoryStatus.STALE,
        MemoryStatus.CONFLICTED,
        MemoryStatus.SUPERSEDED,
    },
    MemoryStatus.CONFLICTED: {
        MemoryStatus.VALID,
        MemoryStatus.STALE,
        MemoryStatus.SUPERSEDED,
        MemoryStatus.UNVERIFIED,
    },
    MemoryStatus.STALE: {
        MemoryStatus.VALID,
        MemoryStatus.SUPERSEDED,
        MemoryStatus.UNVERIFIED,
    },
    MemoryStatus.SUPERSEDED: set(),
}


def _quote_sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _sqlite_object_names(connection: sqlite3.Connection, object_type: str) -> set[str]:
    return {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = ?", (object_type,)
        )
    }


def _table_columns(connection: sqlite3.Connection, table_name: str) -> tuple[str, ...]:
    return tuple(str(row[1]) for row in connection.execute(f"PRAGMA table_info({table_name})"))


def _assert_migration_start_state(connection: sqlite3.Connection, current_version: int) -> None:
    """Fail closed before touching a partial or inconsistent Memory database.

    A database with ``user_version = 0`` but Memory tables already present is
    not a fresh database and cannot be safely initialized by v1. A database at
    v6 must have every v6 table/column/trigger; a partially deleted v6 file is
    rejected instead of being silently repaired, and the caller is told to
    restore a v6 backup.
    """
    tables = _sqlite_object_names(connection, "table")
    if current_version == 0 and tables & _V6_REQUIRED_TABLES:
        raise RuntimeError(
            "Project Memory database has tables but no schema version; refusing to initialize "
            "over a partial database. Restore a backup instead."
        )
    if current_version not in {6, 7}:
        return
    missing_tables = sorted(_V6_REQUIRED_TABLES - tables)
    record_columns = set(_table_columns(connection, "memory_records"))
    required_record_columns = (
        _V6_REQUIRED_RECORD_COLUMNS | {"search_text"}
        if current_version == 7
        else _V6_REQUIRED_RECORD_COLUMNS
    )
    missing_columns = sorted(required_record_columns - record_columns)
    triggers = _sqlite_object_names(connection, "trigger")
    missing_triggers = sorted(_V6_REQUIRED_FTS_TRIGGERS - triggers)
    applied_versions = {
        int(row[0])
        for row in connection.execute("SELECT version FROM memory_schema_migrations")
    }
    missing_versions = sorted(set(range(1, current_version + 1)) - applied_versions)
    if current_version == 6 and "search_text" in record_columns:
        missing_columns.append("unexpected-column:search_text")
    if current_version == 7:
        fts_columns = set(_table_columns(connection, "memory_records_fts"))
        for col in _MEMORY_FTS_COLUMNS:
            if col not in fts_columns:
                missing_columns.append(f"fts-column:{col}")
    missing = [
        *(f"table:{name}" for name in missing_tables),
        *(f"column:{name}" for name in missing_columns),
        *(f"trigger:{name}" for name in missing_triggers),
        *(f"migration:{version}" for version in missing_versions),
    ]
    if missing:
        raise RuntimeError(
            f"Project Memory schema {current_version} is incomplete; refusing to migrate. "
            "Missing or inconsistent objects: "
            + ", ".join(missing)
            + f". Restore the v{current_version} backup and re-run the migration."
        )


def assert_memory_schema_current(connection: sqlite3.Connection) -> None:
    """Validate the current v8 physical shape (CJK FTS5 + aliases + usage/archival columns)."""
    version = get_schema_version(connection)
    if version != CURRENT_MEMORY_SCHEMA_VERSION:
        raise RuntimeError(
            f"Project Memory schema {version} does not match supported "
            f"schema {CURRENT_MEMORY_SCHEMA_VERSION}."
        )
    record_columns = set(_table_columns(connection, "memory_records"))
    if "search_text" not in record_columns:
        raise RuntimeError("Project Memory FTS5 schema is incomplete: search_text column is missing.")
    for v8_col in ("hit_count", "last_used_at_utc", "archived_at_utc"):
        if v8_col not in record_columns:
            raise RuntimeError(f"Project Memory schema 8 is incomplete: {v8_col} column is missing.")
    tables = _sqlite_object_names(connection, "table")
    if "memory_aliases" not in tables:
        raise RuntimeError("Project Memory schema 8 is incomplete: memory_aliases table is missing.")
    fts_columns = set(_table_columns(connection, "memory_records_fts"))
    missing_fts_columns = [name for name in _MEMORY_FTS_COLUMNS if name not in fts_columns]
    if missing_fts_columns:
        raise RuntimeError(
            "Project Memory FTS5 schema is incomplete. Missing columns: "
            + ", ".join(missing_fts_columns)
        )
    trigger_rows = connection.execute(
        "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND name IN "
        "('memory_records_ai', 'memory_records_ad', 'memory_records_au')"
    ).fetchall()
    trigger_sql = {str(row[0]): str(row[1] or "") for row in trigger_rows}
    for name in sorted(_V6_REQUIRED_FTS_TRIGGERS):
        if name not in trigger_sql:
            raise RuntimeError(f"Project Memory FTS5 schema is incomplete: trigger {name} is missing.")
        if "search_text" not in trigger_sql[name].lower():
            raise RuntimeError(
                f"Project Memory FTS5 trigger {name} does not include search_text; schema is stale."
            )


def apply_memory_migrations(connection: sqlite3.Connection) -> int:
    current_version = get_schema_version(connection)
    if current_version > CURRENT_MEMORY_SCHEMA_VERSION:
        raise RuntimeError(
            "Project Memory schema "
            f"{current_version} is newer than supported schema {CURRENT_MEMORY_SCHEMA_VERSION}."
        )
    _assert_migration_start_state(connection, current_version)

    for migration in MEMORY_MIGRATIONS:
        if migration.version <= current_version:
            continue
        description = _quote_sql_literal(migration.description)
        applied_at = _quote_sql_literal(utc_now_iso())
        # No COMMIT here: the optional Python hook must run in the same
        # transaction as the schema statements. A crash or hook error rolls
        # back the schema, data projection, migration row, and user_version
        # together, leaving the previous (v6) database intact.
        script = (
            "BEGIN IMMEDIATE;\n"
            + migration.sql
            + "\n"
            + "INSERT INTO memory_schema_migrations(version, description, applied_at_utc) "
            + f"VALUES ({migration.version}, {description}, {applied_at});\n"
            + f"PRAGMA user_version = {migration.version};\n"
        )
        try:
            connection.executescript(script)
            if migration.apply is not None:
                migration.apply(connection)
            connection.commit()
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise
        current_version = migration.version

    if current_version != CURRENT_MEMORY_SCHEMA_VERSION:
        raise RuntimeError(
            "Project Memory migration stopped at schema "
            f"{current_version}; expected {CURRENT_MEMORY_SCHEMA_VERSION}."
        )
    assert_memory_schema_current(connection)
    if current_version >= 2:
        _backfill_evidence_sha256(connection)
    return current_version


def assert_memory_fts_available(connection: sqlite3.Connection) -> None:
    row = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'memory_records_fts'"
    ).fetchone()
    if row is None:
        raise RuntimeError("Project Memory FTS5 schema is incomplete.")
    assert_memory_schema_current(connection)


@contextmanager
def open_project_memory_database(
    path: Path,
    *,
    readonly: bool = False,
    immutable: bool = False,
) -> Iterator[sqlite3.Connection]:
    """Open a Project Memory database, migrating writable opens to schema v7.

    ``readonly=True`` uses SQLite ``mode=ro``. Project Memory databases are
    created in WAL mode, and a read-only connection may still need to create or
    write the ``-shm``/``-wal`` sidecars (and therefore needs a writable
    containing directory) when the database was not cleanly checkpointed. Pass
    ``immutable=True`` only for a frozen file with no concurrent writers (for
    example a backup on read-only media); it disables WAL sidecar access.
    ``immutable`` is rejected without ``readonly``.
    """
    connection = connect_database(path, readonly=readonly, immutable=immutable)
    try:
        if readonly:
            version = get_schema_version(connection)
            if version != CURRENT_MEMORY_SCHEMA_VERSION:
                raise RuntimeError(
                    f"Project Memory schema {version} does not match supported schema "
                    f"{CURRENT_MEMORY_SCHEMA_VERSION}."
                )
            assert_memory_schema_current(connection)
        else:
            apply_memory_migrations(connection)
            assert_memory_fts_available(connection)
        yield connection
    finally:
        connection.close()


def _require_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")
    return value.strip()


def _enum_value(value: Any, enum_type: type[StrEnum], field_name: str) -> StrEnum:
    try:
        return enum_type(value)
    except (TypeError, ValueError) as exc:
        allowed = ", ".join(item.value for item in enum_type)
        raise ValueError(f"{field_name} must be one of: {allowed}.") from exc


def _canonical_json(value: Any, field_name: str) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be strict JSON-serializable.") from exc


def _normalize_details(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{field_name} must be one JSON object.")
    _canonical_json(value, field_name)
    return dict(value)


def _read_json(value: str) -> dict[str, Any]:
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise RuntimeError("Stored Project Memory details must contain one JSON object.")
    return parsed


def _normalize_utc(value: str, field_name: str) -> str:
    if not value:
        return utc_now_iso()
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field_name} must be an ISO-8601 timestamp.") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field_name} must include a timezone.")
    return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _new_record_id() -> str:
    return "mem_" + uuid.uuid4().hex


def _normalize_record_id(value: str) -> str:
    record_id = value or _new_record_id()
    if not _MEMORY_ID_PATTERN.fullmatch(record_id):
        raise ValueError("record_id must match mem_<32 lowercase hex characters>.")
    return record_id


def _normalize_scopes(scopes: Sequence[MemoryScope]) -> tuple[MemoryScope, ...]:
    normalized: list[MemoryScope] = []
    seen: set[tuple[str, str]] = set()
    for index, scope in enumerate(scopes):
        if not isinstance(scope, MemoryScope):
            raise ValueError(f"scopes[{index}] must be a MemoryScope.")
        scope_type = _enum_value(scope.scope_type, MemoryScopeType, f"scopes[{index}].scope_type")
        scope_key = _require_text(scope.scope_key, f"scopes[{index}].scope_key")
        key = (scope_type.value, scope_key)
        if key in seen:
            raise ValueError("scopes must not contain duplicate type/key pairs.")
        seen.add(key)
        details = _normalize_details(scope.details, f"scopes[{index}].details")
        normalized.append(MemoryScope(scope_type, scope_key, details))
    return tuple(normalized)


def _is_valid_revision_anchor_path(asset_path: str) -> bool:
    if "\\" in asset_path or "\x00" in asset_path:
        return False
    if re.match(r"^[A-Za-z]:", asset_path):
        return False
    parts = asset_path.split("/")
    if ".." in parts or "." in parts:
        return False
    if asset_path.startswith("/Game/"):
        return len(asset_path) > len("/Game/") and all(bool(part) for part in parts[1:])
    if asset_path.startswith("Source/"):
        return len(asset_path) > len("Source/") and all(bool(part) for part in parts)
    return False


def _normalize_revisions(revisions: Sequence[MemoryRevision]) -> tuple[MemoryRevision, ...]:
    normalized: list[MemoryRevision] = []
    seen: set[str] = set()
    for index, revision in enumerate(revisions):
        if not isinstance(revision, MemoryRevision):
            raise ValueError(f"revision_set[{index}] must be a MemoryRevision.")
        asset_path = _require_text(revision.asset_path, f"revision_set[{index}].asset_path")
        if not _is_valid_revision_anchor_path(asset_path):
            raise ValueError(
                f"revision_set[{index}].asset_path must start with /Game/ or be a safe relative POSIX Source/... path."
            )
        revision_value = _require_text(revision.revision, f"revision_set[{index}].revision")
        if asset_path in seen:
            raise ValueError("revision_set must not contain duplicate asset paths.")
        seen.add(asset_path)
        if not isinstance(revision.revision_stable, bool):
            raise ValueError(f"revision_set[{index}].revision_stable must be boolean.")
        normalized.append(MemoryRevision(asset_path, revision_value, revision.revision_stable))
    return tuple(sorted(normalized, key=lambda item: item.asset_path.casefold()))


def _normalize_artifacts(artifacts: Sequence[MemoryArtifact]) -> tuple[MemoryArtifact, ...]:
    normalized: list[MemoryArtifact] = []
    seen: set[tuple[str, str]] = set()
    for index, artifact in enumerate(artifacts):
        if not isinstance(artifact, MemoryArtifact):
            raise ValueError(f"artifacts[{index}] must be a MemoryArtifact.")
        artifact_kind = _require_text(artifact.artifact_kind, f"artifacts[{index}].artifact_kind")
        artifact_ref = _require_text(artifact.artifact_ref, f"artifacts[{index}].artifact_ref")
        key = (artifact_kind, artifact_ref)
        if key in seen:
            raise ValueError("artifacts must not contain duplicate kind/ref pairs.")
        seen.add(key)
        details = _normalize_details(artifact.details, f"artifacts[{index}].details")
        normalized.append(MemoryArtifact(artifact_kind, artifact_ref, details))
    return tuple(normalized)


def _initial_status(
    source_kind: MemorySourceKind,
    revisions: Sequence[MemoryRevision],
) -> MemoryStatus:
    if source_kind == MemorySourceKind.USER_CONFIRMED:
        return MemoryStatus.VALID
    if source_kind == MemorySourceKind.TOOL_OBSERVED and revisions and all(
        revision.revision_stable for revision in revisions
    ):
        return MemoryStatus.VALID
    return MemoryStatus.UNVERIFIED


def _content_sha256(
    *,
    record_type: MemoryRecordType,
    subject_key: str,
    title: str,
    body: str,
    scopes: Sequence[MemoryScope],
    details: dict[str, Any],
) -> str:
    payload = {
        "recordType": record_type.value,
        "subjectKey": subject_key,
        "title": title,
        "body": body,
        "scopes": [
            {
                "scopeType": MemoryScopeType(scope.scope_type).value,
                "scopeKey": scope.scope_key,
                "details": scope.details,
            }
            for scope in scopes
        ],
        "details": details,
    }
    canonical = _canonical_json(payload, "record content")
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _evidence_sha256(
    *,
    project_key: str,
    content_sha256: str,
    source_kind: MemorySourceKind,
    source_ref: str,
    confidence: float,
    revisions: Sequence[MemoryRevision],
    artifacts: Sequence[MemoryArtifact],
) -> str:
    payload = {
        "projectKey": project_key,
        "contentSha256": content_sha256,
        "sourceKind": source_kind.value,
        "sourceRef": source_ref,
        "confidence": confidence,
        "revisionSet": [
            {
                "assetPath": revision.asset_path,
                "revision": revision.revision,
                "revisionStable": revision.revision_stable,
            }
            for revision in sorted(revisions, key=lambda item: item.asset_path.casefold())
        ],
        "artifacts": [
            {
                "artifactKind": artifact.artifact_kind,
                "artifactRef": artifact.artifact_ref,
                "details": artifact.details,
            }
            for artifact in sorted(
                artifacts,
                key=lambda item: (item.artifact_kind.casefold(), item.artifact_ref.casefold()),
            )
        ],
    }
    canonical = _canonical_json(payload, "record evidence")
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record_provenance_digest(
    *,
    project_key: str,
    record_type: MemoryRecordType | str,
    subject_key: str,
    title: str,
    body: str,
    source_kind: MemorySourceKind | str,
    source_ref: str,
    confidence: float,
    scopes: Sequence[MemoryScope],
    revisions: Sequence[MemoryRevision],
    artifacts: Sequence[MemoryArtifact],
    details: dict[str, Any],
) -> tuple[str, str]:
    """Narrow M3 helper: canonical (content, evidence) digests for one record.

    M3 uses this to prove that an existing deterministic L1 record still
    matches the exact expected rule output before reusing it. The digests are
    identical in construction to the values ``create_memory_record`` stores, so
    a mismatch means the stored record was produced by a different rule output
    or was modified after creation.
    """
    content = _content_sha256(
        record_type=MemoryRecordType(record_type),
        subject_key=subject_key,
        title=title,
        body=body,
        scopes=scopes,
        details=details,
    )
    evidence = _evidence_sha256(
        project_key=project_key,
        content_sha256=content,
        source_kind=MemorySourceKind(source_kind),
        source_ref=source_ref,
        confidence=confidence,
        revisions=revisions,
        artifacts=artifacts,
    )
    return content, evidence


def _backfill_evidence_sha256(connection: sqlite3.Connection) -> None:
    rows = connection.execute(
        """
        SELECT
            record_id,
            project_key,
            source_kind,
            source_ref,
            confidence,
            content_sha256
        FROM memory_records
        WHERE evidence_sha256 = ''
        ORDER BY record_id
        """
    ).fetchall()
    if not rows:
        return
    with connection:
        for row in rows:
            record_id = str(row[0])
            digest = _evidence_sha256(
                project_key=str(row[1]),
                content_sha256=str(row[5]),
                source_kind=MemorySourceKind(str(row[2])),
                source_ref=str(row[3]),
                confidence=float(row[4]),
                revisions=_load_revisions(connection, record_id),
                artifacts=_load_artifacts(connection, record_id),
            )
            connection.execute(
                "UPDATE memory_records SET evidence_sha256 = ? WHERE record_id = ?",
                (digest, record_id),
            )


def _insert_status_event(
    connection: sqlite3.Connection,
    *,
    record_id: str,
    from_status: str,
    to_status: MemoryStatus,
    reason: str,
    changed_at_utc: str,
    details: dict[str, Any] | None = None,
) -> None:
    connection.execute(
        """
        INSERT INTO memory_status_events(
            record_id,
            from_status,
            to_status,
            reason,
            changed_at_utc,
            details_json
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            record_id,
            from_status,
            to_status.value,
            reason,
            changed_at_utc,
            _canonical_json(details or {}, "status event details"),
        ),
    )


def _transition_status(
    connection: sqlite3.Connection,
    *,
    record_id: str,
    to_status: MemoryStatus,
    reason: str,
    details: dict[str, Any] | None = None,
    changed_at_utc: str | None = None,
) -> bool:
    row = connection.execute(
        "SELECT status FROM memory_records WHERE record_id = ?",
        (record_id,),
    ).fetchone()
    if row is None:
        raise KeyError(f"Project Memory record not found: {record_id}")
    from_status = MemoryStatus(str(row[0]))
    if from_status == to_status:
        return False
    if to_status not in _ALLOWED_STATUS_TRANSITIONS[from_status]:
        raise ValueError(f"Project Memory status cannot transition from {from_status} to {to_status}.")
    timestamp = changed_at_utc or utc_now_iso()
    connection.execute(
        "UPDATE memory_records SET status = ?, updated_at_utc = ? WHERE record_id = ?",
        (to_status.value, timestamp, record_id),
    )
    _insert_status_event(
        connection,
        record_id=record_id,
        from_status=from_status.value,
        to_status=to_status,
        reason=_require_text(reason, "reason"),
        changed_at_utc=timestamp,
        details=details,
    )
    return True


def _insert_relation(
    connection: sqlite3.Connection,
    *,
    from_record_id: str,
    relation_kind: MemoryRelationKind,
    to_record_id: str,
    created_at_utc: str,
    details: dict[str, Any] | None = None,
) -> None:
    connection.execute(
        """
        INSERT OR IGNORE INTO memory_relations(
            from_record_id,
            relation_kind,
            to_record_id,
            created_at_utc,
            details_json
        ) VALUES (?, ?, ?, ?, ?)
        """,
        (
            from_record_id,
            relation_kind.value,
            to_record_id,
            created_at_utc,
            _canonical_json(details or {}, "relation details"),
        ),
    )


def create_memory_record(
    connection: sqlite3.Connection,
    draft: MemoryRecordDraft,
) -> MemoryRecord:
    if not isinstance(draft, MemoryRecordDraft):
        raise TypeError("draft must be a MemoryRecordDraft.")

    record_id = _normalize_record_id(draft.record_id)
    project_key = _require_text(draft.project_key, "project_key")
    record_type = _enum_value(draft.record_type, MemoryRecordType, "record_type")
    subject_key = _require_text(draft.subject_key, "subject_key")
    title = _require_text(draft.title, "title")
    body = _require_text(draft.body, "body")
    source_kind = _enum_value(draft.source_kind, MemorySourceKind, "source_kind")
    if not isinstance(draft.source_ref, str):
        raise ValueError("source_ref must be a string.")
    source_ref = draft.source_ref.strip()
    confidence = float(draft.confidence)
    if not math.isfinite(confidence) or confidence < 0.0 or confidence > 1.0:
        raise ValueError("confidence must be a finite number between 0.0 and 1.0.")
    scopes = _normalize_scopes(draft.scopes)
    revisions = _normalize_revisions(draft.revision_set)
    artifacts = _normalize_artifacts(draft.artifacts)
    details = _normalize_details(draft.details, "details")
    details_json = _canonical_json(details, "details")
    if not isinstance(draft.node_id, str):
        raise ValueError("node_id must be a string.")
    node_id = draft.node_id.strip()
    if node_id:
        node_row = connection.execute(
            "SELECT project_key FROM knowledge_nodes WHERE node_id = ?",
            (node_id,),
        ).fetchone()
        if node_row is None:
            raise KeyError(f"Knowledge node not found: {node_id}")
        if str(node_row[0]) != project_key:
            raise ValueError("Knowledge node and memory record must use the same project_key.")
    timestamp = utc_now_iso()
    observed_at_utc = _normalize_utc(draft.observed_at_utc, "observed_at_utc")
    status = _initial_status(source_kind, revisions)
    content_sha256 = _content_sha256(
        record_type=record_type,
        subject_key=subject_key,
        title=title,
        body=body,
        scopes=scopes,
        details=details,
    )
    evidence_sha256 = _evidence_sha256(
        project_key=project_key,
        content_sha256=content_sha256,
        source_kind=source_kind,
        source_ref=source_ref,
        confidence=confidence,
        revisions=revisions,
        artifacts=artifacts,
    )
    search_text = build_search_text(
        subject_key=subject_key,
        title=title,
        body=body,
        source_ref=source_ref,
        details_json=details_json,
    )

    with connection:
        connection.execute(
            """
            INSERT INTO memory_records(
                record_id,
                project_key,
                record_type,
                subject_key,
                title,
                body,
                source_kind,
                source_ref,
                confidence,
                status,
                content_sha256,
                evidence_sha256,
                created_at_utc,
                observed_at_utc,
                updated_at_utc,
                details_json,
                node_id,
                search_text
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record_id,
                project_key,
                record_type.value,
                subject_key,
                title,
                body,
                source_kind.value,
                source_ref,
                confidence,
                status.value,
                content_sha256,
                evidence_sha256,
                timestamp,
                observed_at_utc,
                timestamp,
                details_json,
                node_id or None,
                search_text,
            ),
        )
        for ordinal, scope in enumerate(scopes):
            connection.execute(
                """
                INSERT INTO memory_scopes(record_id, ordinal, scope_type, scope_key, details_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    record_id,
                    ordinal,
                    MemoryScopeType(scope.scope_type).value,
                    scope.scope_key,
                    _canonical_json(scope.details, "scope details"),
                ),
            )
        for ordinal, revision in enumerate(revisions):
            connection.execute(
                """
                INSERT INTO memory_revisions(
                    record_id,
                    ordinal,
                    asset_path,
                    revision,
                    revision_stable
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    record_id,
                    ordinal,
                    revision.asset_path,
                    revision.revision,
                    1 if revision.revision_stable else 0,
                ),
            )
        for ordinal, artifact in enumerate(artifacts):
            connection.execute(
                """
                INSERT INTO memory_artifacts(
                    record_id,
                    ordinal,
                    artifact_kind,
                    artifact_ref,
                    details_json
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    record_id,
                    ordinal,
                    artifact.artifact_kind,
                    artifact.artifact_ref,
                    _canonical_json(artifact.details, "artifact details"),
                ),
            )
        _insert_status_event(
            connection,
            record_id=record_id,
            from_status="",
            to_status=status,
            reason="record-created",
            changed_at_utc=timestamp,
            details={"sourceKind": source_kind.value},
        )

        if record_type.value in _CONFLICT_DETECTABLE_TYPES:
            conflicts = connection.execute(
                """
                SELECT record_id
                FROM memory_records
                WHERE project_key = ?
                  AND record_type = ?
                  AND subject_key = ?
                  AND record_id <> ?
                  AND content_sha256 <> ?
                  AND status IN ('valid', 'unverified', 'conflicted')
                ORDER BY created_at_utc, record_id
                """,
                (
                    project_key,
                    record_type.value,
                    subject_key,
                    record_id,
                    content_sha256,
                ),
            ).fetchall()
            if conflicts:
                _transition_status(
                    connection,
                    record_id=record_id,
                    to_status=MemoryStatus.CONFLICTED,
                    reason="conflicting-record-created",
                    details={"subjectKey": subject_key},
                    changed_at_utc=timestamp,
                )
                for conflict in conflicts:
                    conflict_id = str(conflict[0])
                    _transition_status(
                        connection,
                        record_id=conflict_id,
                        to_status=MemoryStatus.CONFLICTED,
                        reason="conflicting-record-created",
                        details={"conflictingRecordId": record_id, "subjectKey": subject_key},
                        changed_at_utc=timestamp,
                    )
                    relation_details = {"subjectKey": subject_key}
                    _insert_relation(
                        connection,
                        from_record_id=record_id,
                        relation_kind=MemoryRelationKind.CONFLICTS_WITH,
                        to_record_id=conflict_id,
                        created_at_utc=timestamp,
                        details=relation_details,
                    )
                    _insert_relation(
                        connection,
                        from_record_id=conflict_id,
                        relation_kind=MemoryRelationKind.CONFLICTS_WITH,
                        to_record_id=record_id,
                        created_at_utc=timestamp,
                        details=relation_details,
                    )

    created = get_memory_record(connection, record_id)
    similar = find_similar_active_records(
        connection,
        created,
        limit=MAX_SIMILAR_EXISTING_RECORDS,
    )
    length_warning = (
        f"Record body length ({len(created.body)} chars) exceeds recommended "
        f"{WRITE_BODY_LENGTH_WARNING_THRESHOLD} chars; consider keeping records focused."
        if len(created.body) > WRITE_BODY_LENGTH_WARNING_THRESHOLD
        else ""
    )
    return replace(
        created,
        similar_existing_records=similar,
        length_warning=length_warning,
    )


def find_similar_active_records(
    connection: sqlite3.Connection,
    record: MemoryRecord,
    *,
    limit: int = MAX_SIMILAR_EXISTING_RECORDS,
) -> tuple[dict[str, Any], ...]:
    """Return up to ``limit`` active unarchived records sharing scope + record_type with ``record``."""
    if limit < 1:
        return ()
    non_project_scopes = [
        (MemoryScopeType(scope.scope_type).value, scope.scope_key)
        for scope in record.scopes
        if MemoryScopeType(scope.scope_type) != MemoryScopeType.PROJECT
    ]
    target_scopes = non_project_scopes or [
        (MemoryScopeType(scope.scope_type).value, scope.scope_key)
        for scope in record.scopes
    ]
    if not target_scopes:
        return ()
    scope_predicates = " OR ".join("(s.scope_type = ? AND s.scope_key = ?)" for _ in target_scopes)
    params: list[Any] = [
        record.project_key,
        record.record_type.value,
        record.record_id,
    ]
    for scope_type, scope_key in target_scopes:
        params.extend((scope_type, scope_key))
    params.append(limit)
    try:
        rows = connection.execute(
            f"""
            SELECT DISTINCT
                r.record_id,
                r.title,
                r.subject_key,
                r.status,
                r.updated_at_utc
            FROM memory_records AS r
            JOIN memory_scopes AS s ON s.record_id = r.record_id
            WHERE r.project_key = ?
              AND r.record_type = ?
              AND r.record_id <> ?
              AND r.status IN ('valid', 'unverified', 'conflicted')
              AND COALESCE(r.archived_at_utc, '') = ''
              AND ({scope_predicates})
            ORDER BY r.updated_at_utc DESC, r.record_id ASC
            LIMIT ?
            """,
            params,
        ).fetchall()
    except sqlite3.OperationalError:
        return ()
    return tuple(
        {
            "recordId": str(row[0]),
            "title": str(row[1]),
            "subjectKey": str(row[2]),
            "status": str(row[3]),
        }
        for row in rows
    )


def _load_scopes(connection: sqlite3.Connection, record_id: str) -> tuple[MemoryScope, ...]:
    rows = connection.execute(
        """
        SELECT scope_type, scope_key, details_json
        FROM memory_scopes
        WHERE record_id = ?
        ORDER BY ordinal
        """,
        (record_id,),
    ).fetchall()
    return tuple(
        MemoryScope(MemoryScopeType(str(row[0])), str(row[1]), _read_json(str(row[2])))
        for row in rows
    )


def _load_revisions(connection: sqlite3.Connection, record_id: str) -> tuple[MemoryRevision, ...]:
    rows = connection.execute(
        """
        SELECT asset_path, revision, revision_stable
        FROM memory_revisions
        WHERE record_id = ?
        ORDER BY ordinal
        """,
        (record_id,),
    ).fetchall()
    return tuple(MemoryRevision(str(row[0]), str(row[1]), bool(row[2])) for row in rows)


def _load_artifacts(connection: sqlite3.Connection, record_id: str) -> tuple[MemoryArtifact, ...]:
    rows = connection.execute(
        """
        SELECT artifact_kind, artifact_ref, details_json
        FROM memory_artifacts
        WHERE record_id = ?
        ORDER BY ordinal
        """,
        (record_id,),
    ).fetchall()
    return tuple(
        MemoryArtifact(str(row[0]), str(row[1]), _read_json(str(row[2]))) for row in rows
    )


def _load_relations(connection: sqlite3.Connection, record_id: str) -> tuple[MemoryRelation, ...]:
    rows = connection.execute(
        """
        SELECT relation_kind, to_record_id, created_at_utc, details_json
        FROM memory_relations
        WHERE from_record_id = ?
        ORDER BY relation_kind, to_record_id
        """,
        (record_id,),
    ).fetchall()
    return tuple(
        MemoryRelation(
            MemoryRelationKind(str(row[0])),
            str(row[1]),
            str(row[2]),
            _read_json(str(row[3])),
        )
        for row in rows
    )


def get_memory_record(connection: sqlite3.Connection, record_id: str) -> MemoryRecord:
    normalized_id = _require_text(record_id, "record_id")
    try:
        row = connection.execute(
            """
            SELECT
                record_id,
                project_key,
                record_type,
                subject_key,
                title,
                body,
                source_kind,
                source_ref,
                confidence,
                status,
                content_sha256,
                evidence_sha256,
                created_at_utc,
                observed_at_utc,
                updated_at_utc,
                COALESCE(superseded_by_record_id, ''),
                COALESCE(node_id, ''),
                details_json,
                COALESCE(hit_count, 0),
                COALESCE(last_used_at_utc, ''),
                COALESCE(archived_at_utc, '')
            FROM memory_records
            WHERE record_id = ?
            """,
            (normalized_id,),
        ).fetchone()
    except sqlite3.OperationalError as exc:
        if "hit_count" not in str(exc):
            raise
        legacy_row = connection.execute(
            """
            SELECT
                record_id,
                project_key,
                record_type,
                subject_key,
                title,
                body,
                source_kind,
                source_ref,
                confidence,
                status,
                content_sha256,
                evidence_sha256,
                created_at_utc,
                observed_at_utc,
                updated_at_utc,
                COALESCE(superseded_by_record_id, ''),
                COALESCE(node_id, ''),
                details_json
            FROM memory_records
            WHERE record_id = ?
            """,
            (normalized_id,),
        ).fetchone()
        row = (*legacy_row, 0, "", "") if legacy_row is not None else None
    if row is None:
        raise KeyError(f"Project Memory record not found: {normalized_id}")
    scopes = _load_scopes(connection, normalized_id)
    revisions = _load_revisions(connection, normalized_id)
    artifacts = _load_artifacts(connection, normalized_id)
    details = _read_json(str(row[17]))
    record = MemoryRecord(
        record_id=str(row[0]),
        project_key=str(row[1]),
        record_type=MemoryRecordType(str(row[2])),
        subject_key=str(row[3]),
        title=str(row[4]),
        body=str(row[5]),
        source_kind=MemorySourceKind(str(row[6])),
        source_ref=str(row[7]),
        confidence=float(row[8]),
        status=MemoryStatus(str(row[9])),
        content_sha256=str(row[10]),
        evidence_sha256=str(row[11]),
        created_at_utc=str(row[12]),
        observed_at_utc=str(row[13]),
        updated_at_utc=str(row[14]),
        superseded_by_record_id=str(row[15]),
        node_id=str(row[16]),
        scopes=scopes,
        revision_set=revisions,
        artifacts=artifacts,
        relations=_load_relations(connection, normalized_id),
        details=details,
        hit_count=int(row[18]),
        last_used_at_utc=str(row[19]),
        archived_at_utc=str(row[20]),
    )
    expected_content = _content_sha256(
        record_type=record.record_type,
        subject_key=record.subject_key,
        title=record.title,
        body=record.body,
        scopes=record.scopes,
        details=record.details,
    )
    if record.content_sha256 != expected_content:
        raise RuntimeError(f"Project Memory content digest mismatch for record {normalized_id}.")
    expected_evidence = _evidence_sha256(
        project_key=record.project_key,
        content_sha256=record.content_sha256,
        source_kind=record.source_kind,
        source_ref=record.source_ref,
        confidence=record.confidence,
        revisions=record.revision_set,
        artifacts=record.artifacts,
    )
    if record.evidence_sha256 != expected_evidence:
        raise RuntimeError(f"Project Memory evidence digest mismatch for record {normalized_id}.")
    return record


def list_memory_records(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    record_types: Sequence[MemoryRecordType | str] = (),
    statuses: Sequence[MemoryStatus | str] = (),
    subject_key: str = "",
    limit: int = 100,
) -> tuple[MemoryRecord, ...]:
    normalized_project = _require_text(project_key, "project_key")
    if limit < 1 or limit > 500:
        raise ValueError("limit must be between 1 and 500.")
    clauses = ["project_key = ?"]
    parameters: list[Any] = [normalized_project]
    if record_types:
        normalized_types = [
            _enum_value(value, MemoryRecordType, "record_types").value for value in record_types
        ]
        clauses.append("record_type IN (" + ",".join("?" for _ in normalized_types) + ")")
        parameters.extend(normalized_types)
    if statuses:
        normalized_statuses = [
            _enum_value(value, MemoryStatus, "statuses").value for value in statuses
        ]
        clauses.append("status IN (" + ",".join("?" for _ in normalized_statuses) + ")")
        parameters.extend(normalized_statuses)
    if subject_key:
        clauses.append("subject_key = ?")
        parameters.append(_require_text(subject_key, "subject_key"))
    parameters.append(limit)
    rows = connection.execute(
        "SELECT record_id FROM memory_records WHERE "
        + " AND ".join(clauses)
        + " ORDER BY updated_at_utc DESC, record_id LIMIT ?",
        parameters,
    ).fetchall()
    return tuple(get_memory_record(connection, str(row[0])) for row in rows)


def _fts_match_query(query: str) -> str:
    """Build the FTS5 expression for a user query.

    ASCII terms keep the historical quoted-token form. CJK runs are expanded to
    a character-spaced phrase (``护甲`` -> ``"护 甲"``) so a substring matches a
    longer source run; the reversed ``"甲 护"`` remains a different phrase and
    does not match. Mixed terms are split into independent ASCII/CJK fragments
    joined with ``AND``.
    """
    normalized = _require_text(query, "query")
    terms = re.findall(r"[\w./:-]+", normalized, flags=re.UNICODE)
    if not terms:
        raise ValueError("query must contain at least one searchable token.")
    fragments = [fragment for fragment in map(expand_query_term, terms) if fragment]
    if not fragments:
        raise ValueError("query must contain at least one searchable token.")
    return " AND ".join(fragments)


def search_memory_records(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    query: str,
    record_types: Sequence[MemoryRecordType | str] = (),
    statuses: Sequence[MemoryStatus | str] = (
        MemoryStatus.VALID,
        MemoryStatus.UNVERIFIED,
        MemoryStatus.CONFLICTED,
    ),
    scope_type: MemoryScopeType | str | None = None,
    scope_key: str = "",
    limit: int = 20,
    include_archived: bool = False,
) -> tuple[MemorySearchHit, ...]:
    normalized_project = _require_text(project_key, "project_key")
    if limit < 1 or limit > 100:
        raise ValueError("limit must be between 1 and 100.")
    clauses = ["r.project_key = ?"]
    if not include_archived:
        clauses.append("COALESCE(r.archived_at_utc, '') = ''")
    parameters: list[Any] = [_fts_match_query(query), normalized_project]
    if record_types:
        normalized_types = [
            _enum_value(value, MemoryRecordType, "record_types").value for value in record_types
        ]
        clauses.append("r.record_type IN (" + ",".join("?" for _ in normalized_types) + ")")
        parameters.extend(normalized_types)
    if statuses:
        normalized_statuses = [
            _enum_value(value, MemoryStatus, "statuses").value for value in statuses
        ]
        clauses.append("r.status IN (" + ",".join("?" for _ in normalized_statuses) + ")")
        parameters.extend(normalized_statuses)
    if scope_type is not None:
        normalized_scope_type = _enum_value(scope_type, MemoryScopeType, "scope_type")
        scope_clause = (
            "EXISTS (SELECT 1 FROM memory_scopes AS s "
            "WHERE s.record_id = r.record_id AND s.scope_type = ?"
        )
        parameters.append(normalized_scope_type.value)
        if scope_key:
            scope_clause += " AND s.scope_key = ?"
            parameters.append(_require_text(scope_key, "scope_key"))
        scope_clause += ")"
        clauses.append(scope_clause)
    elif scope_key:
        raise ValueError("scope_key requires scope_type.")
    parameters.append(limit)
    rows = connection.execute(
        "SELECT r.record_id, bm25(memory_records_fts, "
        + _MEMORY_FTS_BM25_WEIGHTS
        + ") AS rank "
        "FROM memory_records_fts "
        "JOIN memory_records AS r ON r.rowid = memory_records_fts.rowid "
        "WHERE memory_records_fts MATCH ? AND "
        + " AND ".join(clauses)
        + " ORDER BY rank, r.updated_at_utc DESC, r.record_id LIMIT ?",
        parameters,
    ).fetchall()
    return tuple(
        MemorySearchHit(get_memory_record(connection, str(row[0])), float(row[1])) for row in rows
    )


def _contains_cjk(value: str) -> bool:
    return has_cjk(value)


def _substring_search_scan(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    needles: Sequence[str],
    record_types: Sequence[MemoryRecordType | str],
    statuses: Sequence[MemoryStatus | str],
    scope_type: MemoryScopeType | str | None,
    scope_key: str,
    limit: int,
    scan_limit: int,
    deadline_ms: int,
    include_archived: bool = False,
) -> tuple[list[str], int, bool, bool]:
    """Literal substring scan over a bounded window of the newest records.

    The query never reaches SQL as a pattern: rows are fetched with keyset
    pagination and matched in Python, so ``%``/``_`` have no wildcard meaning
    and no user text is interpolated into SQL. Every term must appear (AND),
    which keeps mixed Chinese/ASCII queries such as ``DT_ItemRarity 背包``
    usable. ``scan_limit`` and ``deadline_ms`` are hard bounds checked between
    chunks.
    """
    clauses = ["r.project_key = ?"]
    if not include_archived:
        clauses.append("COALESCE(r.archived_at_utc, '') = ''")
    parameters: list[Any] = [project_key]
    if record_types:
        normalized_types = [
            _enum_value(value, MemoryRecordType, "record_types").value for value in record_types
        ]
        clauses.append("r.record_type IN (" + ",".join("?" for _ in normalized_types) + ")")
        parameters.extend(normalized_types)
    if statuses:
        normalized_statuses = [
            _enum_value(value, MemoryStatus, "statuses").value for value in statuses
        ]
        clauses.append("r.status IN (" + ",".join("?" for _ in normalized_statuses) + ")")
        parameters.extend(normalized_statuses)
    if scope_type is not None:
        normalized_scope = _enum_value(scope_type, MemoryScopeType, "scope_type").value
        scope_clause = (
            "EXISTS (SELECT 1 FROM memory_scopes AS s "
            "WHERE s.record_id = r.record_id AND s.scope_type = ?"
        )
        parameters.append(normalized_scope)
        if scope_key:
            scope_clause += " AND s.scope_key = ?"
            parameters.append(_require_text(scope_key, "scope_key"))
        scope_clause += ")"
        clauses.append(scope_clause)
    elif scope_key:
        raise ValueError("scope_key requires scope_type.")
    base_where = " AND ".join(clauses)

    deadline = time.monotonic() + max(0, deadline_ms) / 1000.0
    immediate_timeout = deadline_ms <= 0
    matched: list[str] = []
    scanned = 0
    timed_out = False
    truncated = False
    cursor: tuple[str, str] | None = None
    while not immediate_timeout and scanned < scan_limit and len(matched) < limit:
        if time.monotonic() > deadline:
            timed_out = True
            break
        chunk = min(MAX_SUBSTRING_CHUNK_RECORDS, scan_limit - scanned)
        sql = (
            "SELECT r.record_id, r.subject_key, r.title, r.body, r.updated_at_utc "
            "FROM memory_records AS r WHERE " + base_where
        )
        chunk_parameters = list(parameters)
        if cursor is not None:
            sql += (
                " AND (r.updated_at_utc < ? "
                "OR (r.updated_at_utc = ? AND r.record_id < ?))"
            )
            chunk_parameters.extend([cursor[0], cursor[0], cursor[1]])
        sql += " ORDER BY r.updated_at_utc DESC, r.record_id DESC LIMIT ?"
        chunk_parameters.append(chunk)
        rows = connection.execute(sql, chunk_parameters).fetchall()
        if not rows:
            break
        for row in rows:
            scanned += 1
            # Use the same NFKC projection as the indexed search_text so
            # full-width/half-width variants do not behave differently in the
            # fallback path. The scan stays a literal Python substring test.
            haystack = project_cjk(f"{row[1]}\n{row[2]}\n{row[3]}").casefold()
            if all(term in haystack for term in needles):
                matched.append(str(row[0]))
                if len(matched) >= limit:
                    break
        cursor = (str(rows[-1][4]), str(rows[-1][0]))
        if len(matched) >= limit:
            break
        if len(rows) < chunk:
            break
    if immediate_timeout:
        timed_out = True
    if scanned >= scan_limit and len(matched) < limit:
        truncated = True
    return matched, scanned, truncated, timed_out


def search_memory_records_bounded(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    query: str,
    record_types: Sequence[MemoryRecordType | str] = (),
    statuses: Sequence[MemoryStatus | str] = (
        MemoryStatus.VALID,
        MemoryStatus.UNVERIFIED,
        MemoryStatus.CONFLICTED,
    ),
    scope_type: MemoryScopeType | str | None = None,
    scope_key: str = "",
    limit: int = 20,
    scan_limit: int = MAX_SUBSTRING_SCAN_RECORDS,
    deadline_ms: int = DEFAULT_SUBSTRING_DEADLINE_MS,
    include_archived: bool = False,
) -> MemoryBoundedSearchOutcome:
    """FTS5 search with a bounded CJK literal-substring fallback.

    FTS5's ``unicode61`` tokenizer stores a whole CJK run as a single token, so
    Chinese phrases such as ``背包格子颜色`` cannot match a longer body run.
    When (and only when) FTS returns no hit for a query containing CJK text, a
    literal substring scan over the newest ``scan_limit`` records is used.

    Safety boundaries:
    * the FTS5 index must exist and match the schema, otherwise the call is
      rejected instead of silently scanning the table;
    * only records already filtered by project/type/status/scope are scanned;
    * the scan is capped by record count and wall-clock deadline
      (``deadline_ms=0`` disables the scan and reports ``timed_out``);
    * the query is a literal (never a SQL LIKE pattern) and is length-capped;
    * superseded/stale records stay excluded through the default statuses.
    """
    assert_memory_fts_available(connection)
    if isinstance(scan_limit, bool) or not isinstance(scan_limit, int):
        raise ValueError("scan_limit must be an integer.")
    if scan_limit < 1 or scan_limit > MAX_SUBSTRING_SCAN_CEILING:
        raise ValueError(f"scan_limit must be between 1 and {MAX_SUBSTRING_SCAN_CEILING}.")
    if isinstance(deadline_ms, bool) or not isinstance(deadline_ms, int):
        raise ValueError("deadline_ms must be an integer.")
    if deadline_ms < 0:
        raise ValueError("deadline_ms must not be negative.")
    fts_hits = search_memory_records(
        connection,
        project_key=project_key,
        query=query,
        record_types=record_types,
        statuses=statuses,
        scope_type=scope_type,
        scope_key=scope_key,
        limit=limit,
        include_archived=include_archived,
    )
    if fts_hits:
        return MemoryBoundedSearchOutcome(
            hits=fts_hits,
            mode="fts",
            scan_limit=scan_limit,
        )
    normalized = _require_text(query, "query").strip()
    if not _contains_cjk(normalized):
        return MemoryBoundedSearchOutcome(hits=(), mode="fts", scan_limit=scan_limit)
    clipped = len(normalized) > MAX_SUBSTRING_QUERY_CHARS
    bounded_query = normalized[:MAX_SUBSTRING_QUERY_CHARS] if clipped else normalized
    terms = [term for term in _SUBSTRING_TERM_SPLIT.split(bounded_query) if term]
    needles = tuple(
        project_cjk(term).casefold() for term in (terms or [bounded_query])[:MAX_SUBSTRING_TERMS]
    )
    needles = tuple(needle for needle in needles if needle)
    matched_ids, scanned, truncated, timed_out = _substring_search_scan(
        connection,
        project_key=project_key,
        needles=needles,
        record_types=record_types,
        statuses=statuses,
        scope_type=scope_type,
        scope_key=scope_key,
        limit=limit,
        scan_limit=scan_limit,
        deadline_ms=deadline_ms,
        include_archived=include_archived,
    )
    hits = tuple(
        MemorySearchHit(get_memory_record(connection, record_id), 0.0)
        for record_id in matched_ids
    )
    return MemoryBoundedSearchOutcome(
        hits=hits,
        mode="cjk-substring",
        scanned=scanned,
        scan_limit=scan_limit,
        truncated=truncated,
        timed_out=timed_out,
        query_clipped=clipped,
    )


def mark_memory_record_superseded(
    connection: sqlite3.Connection,
    *,
    record_id: str,
    replacement_record_id: str,
    reason: str,
) -> MemoryRecord:
    current = get_memory_record(connection, record_id)
    replacement = get_memory_record(connection, replacement_record_id)
    if current.record_id == replacement.record_id:
        raise ValueError("A Project Memory record cannot supersede itself.")
    if current.project_key != replacement.project_key:
        raise ValueError("Superseded and replacement records must use the same project_key.")
    if current.record_type != replacement.record_type:
        raise ValueError("Superseded and replacement records must use the same record_type.")
    if current.subject_key != replacement.subject_key:
        raise ValueError("Superseded and replacement records must use the same subject_key.")
    if replacement.status == MemoryStatus.SUPERSEDED:
        raise ValueError("The replacement Project Memory record is already superseded.")
    timestamp = utc_now_iso()
    with connection:
        _transition_status(
            connection,
            record_id=current.record_id,
            to_status=MemoryStatus.SUPERSEDED,
            reason=reason,
            details={"replacementRecordId": replacement.record_id},
            changed_at_utc=timestamp,
        )
        connection.execute(
            "UPDATE memory_records SET superseded_by_record_id = ? WHERE record_id = ?",
            (replacement.record_id, current.record_id),
        )
        _insert_relation(
            connection,
            from_record_id=replacement.record_id,
            relation_kind=MemoryRelationKind.SUPERSEDES,
            to_record_id=current.record_id,
            created_at_utc=timestamp,
            details={"reason": _require_text(reason, "reason")},
        )
    return get_memory_record(connection, current.record_id)


def update_memory_record(
    connection: sqlite3.Connection,
    *,
    record_id: str,
    title: str | None = None,
    body: str | None = None,
    details: dict[str, Any] | None = None,
    scopes: Sequence[MemoryScope] | None = None,
    confidence: float | None = None,
    source_ref: str | None = None,
    revision_set: Sequence[MemoryRevision] | None = None,
    artifacts: Sequence[MemoryArtifact] | None = None,
    reason: str = "record-updated",
    updated_at_utc: str = "",
) -> MemoryRecord:
    """Correct a record in place instead of supersede-and-recreate.

    Identity fields (record_type, subject_key, source_kind) are deliberately not
    parameters: changing one is a new assertion and belongs on
    create_memory_record plus mark_memory_record_superseded. ``None`` keeps a
    field, ``()`` / ``{}`` clears it. Any change downgrades the record to
    ``unverified``: the stored evidence no longer supports the stored content, so
    the record must not keep claiming validity.
    """
    current = get_memory_record(connection, _normalize_record_id(record_id))
    if current.status == MemoryStatus.SUPERSEDED:
        raise ValueError("A superseded Project Memory record cannot be updated.")

    next_title = current.title if title is None else _require_text(title, "title")
    next_body = current.body if body is None else _require_text(body, "body")
    next_details = current.details if details is None else _normalize_details(details, "details")
    next_scopes = current.scopes if scopes is None else _normalize_scopes(scopes)
    next_revisions = current.revision_set if revision_set is None else _normalize_revisions(revision_set)
    next_artifacts = current.artifacts if artifacts is None else _normalize_artifacts(artifacts)
    if source_ref is None:
        next_source_ref = current.source_ref
    else:
        if not isinstance(source_ref, str):
            raise ValueError("source_ref must be a string.")
        next_source_ref = source_ref.strip()
    next_confidence = current.confidence if confidence is None else float(confidence)
    if not math.isfinite(next_confidence) or next_confidence < 0.0 or next_confidence > 1.0:
        raise ValueError("confidence must be a finite number between 0.0 and 1.0.")

    changed: list[str] = []
    if next_title != current.title:
        changed.append("title")
    if next_body != current.body:
        changed.append("body")
    if next_details != current.details:
        changed.append("details")
    if next_scopes != current.scopes:
        changed.append("scopes")
    if next_revisions != current.revision_set:
        changed.append("revision_set")
    if next_artifacts != current.artifacts:
        changed.append("artifacts")
    if next_source_ref != current.source_ref:
        changed.append("source_ref")
    if next_confidence != current.confidence:
        changed.append("confidence")
    if not changed:
        raise ValueError("update_memory_record requires at least one changed field.")

    content_sha256 = _content_sha256(
        record_type=current.record_type,
        subject_key=current.subject_key,
        title=next_title,
        body=next_body,
        scopes=next_scopes,
        details=next_details,
    )
    evidence_sha256 = _evidence_sha256(
        project_key=current.project_key,
        content_sha256=content_sha256,
        source_kind=current.source_kind,
        source_ref=next_source_ref,
        confidence=next_confidence,
        revisions=next_revisions,
        artifacts=next_artifacts,
    )
    details_json = _canonical_json(next_details, "details")
    timestamp = _normalize_utc(updated_at_utc, "updated_at_utc") if updated_at_utc else utc_now_iso()
    with connection:
        connection.execute(
            """
            UPDATE memory_records
            SET title = ?,
                body = ?,
                source_ref = ?,
                confidence = ?,
                content_sha256 = ?,
                evidence_sha256 = ?,
                updated_at_utc = ?,
                details_json = ?,
                search_text = ?
            WHERE record_id = ?
            """,
            (
                next_title,
                next_body,
                next_source_ref,
                next_confidence,
                content_sha256,
                evidence_sha256,
                timestamp,
                details_json,
                build_search_text(
                    subject_key=current.subject_key,
                    title=next_title,
                    body=next_body,
                    source_ref=next_source_ref,
                    details_json=details_json,
                ),
                current.record_id,
            ),
        )
        if next_scopes != current.scopes:
            connection.execute("DELETE FROM memory_scopes WHERE record_id = ?", (current.record_id,))
            for ordinal, scope in enumerate(next_scopes):
                connection.execute(
                    """
                    INSERT INTO memory_scopes(record_id, ordinal, scope_type, scope_key, details_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        current.record_id,
                        ordinal,
                        MemoryScopeType(scope.scope_type).value,
                        scope.scope_key,
                        _canonical_json(scope.details, "scope details"),
                    ),
                )
        if next_revisions != current.revision_set:
            connection.execute("DELETE FROM memory_revisions WHERE record_id = ?", (current.record_id,))
            for ordinal, revision in enumerate(next_revisions):
                connection.execute(
                    """
                    INSERT INTO memory_revisions(record_id, ordinal, asset_path, revision, revision_stable)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        current.record_id,
                        ordinal,
                        revision.asset_path,
                        revision.revision,
                        1 if revision.revision_stable else 0,
                    ),
                )
        if next_artifacts != current.artifacts:
            connection.execute("DELETE FROM memory_artifacts WHERE record_id = ?", (current.record_id,))
            for ordinal, artifact in enumerate(next_artifacts):
                connection.execute(
                    """
                    INSERT INTO memory_artifacts(
                        record_id, ordinal, artifact_kind, artifact_ref, details_json
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        current.record_id,
                        ordinal,
                        artifact.artifact_kind,
                        artifact.artifact_ref,
                        _canonical_json(artifact.details, "artifact details"),
                    ),
                )
        if current.status != MemoryStatus.UNVERIFIED:
            _transition_status(
                connection,
                record_id=current.record_id,
                to_status=MemoryStatus.UNVERIFIED,
                reason=_require_text(reason, "reason"),
                details={
                    "previousStatus": current.status.value,
                    "changedFields": changed,
                },
                changed_at_utc=timestamp,
            )
    return get_memory_record(connection, current.record_id)


def confirm_memory_record(
    connection: sqlite3.Connection,
    *,
    record_id: str,
    reason: str = "re-asserted",
    confirmed_at_utc: str = "",
) -> MemoryRecord:
    """Re-assert an existing record, restoring ``valid`` without a supersede.

    `update_memory_record` rewrites a record as ``unverified`` and automatic
    conflict detection writes ``conflicted``; without this the only way back to
    ``valid`` was create-plus-supersede, which loses the record's relations.
    """
    current = get_memory_record(connection, _normalize_record_id(record_id))
    if current.status == MemoryStatus.VALID:
        return current
    if current.status == MemoryStatus.SUPERSEDED:
        raise ValueError("A superseded Project Memory record cannot be confirmed.")
    if current.status == MemoryStatus.STALE:
        raise ValueError(
            "A stale Project Memory record cannot be confirmed: its revision set no longer "
            "matches the index. Update the revisions first, or re-index."
        )
    timestamp = (
        _normalize_utc(confirmed_at_utc, "confirmed_at_utc") if confirmed_at_utc else utc_now_iso()
    )
    with connection:
        _transition_status(
            connection,
            record_id=current.record_id,
            to_status=MemoryStatus.VALID,
            reason=_require_text(reason, "reason"),
            details={"previousStatus": current.status.value},
            changed_at_utc=timestamp,
        )
    return get_memory_record(connection, current.record_id)


def invalidate_memory_revisions(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    current_revisions: Mapping[str, str],
    unrevisioned_asset_paths: Sequence[str] = (),
) -> RevisionInvalidationResult:
    """Mark records whose stable Revision Set no longer matches the index.

    ``unrevisioned_asset_paths`` names assets the index knows about but holds
    no revision for (for example a registry-only catalogue row). Such a path is
    neither missing nor mismatched: the comparison cannot decide it, so it is
    reported as unverifiable and never by itself turns a record stale.
    """
    normalized_project = _require_text(project_key, "project_key")
    normalized_current: dict[str, str] = {}
    for asset_path, revision in current_revisions.items():
        # The index is not /Game/-only: a code-profile row carries a
        # project-relative source path such as Source/Game/Public/Hero.h.
        # Requiring the asset prefix rejected every such key up front, so
        # `memory validate` raised ValueError on any index that had a code index,
        # before it ever looked at a record.
        normalized_asset = _require_text(asset_path, "current_revisions asset path")
        normalized_revision = _require_text(revision, f"current_revisions[{normalized_asset}]")
        normalized_current[normalized_asset] = normalized_revision
    if isinstance(unrevisioned_asset_paths, str):
        raise ValueError("unrevisioned_asset_paths must be a sequence of asset paths.")
    unrevisioned: set[str] = set()
    for asset_path in unrevisioned_asset_paths:
        normalized_asset = _require_text(asset_path, "unrevisioned asset path")
        if normalized_asset not in normalized_current:
            unrevisioned.add(normalized_asset)

    rows = connection.execute(
        """
        SELECT r.record_id, v.asset_path, v.revision
        FROM memory_records AS r
        JOIN memory_revisions AS v ON v.record_id = r.record_id
        WHERE r.project_key = ?
          AND r.status NOT IN ('stale', 'superseded')
          AND v.revision_stable = 1
        ORDER BY r.record_id, v.ordinal
        """,
        (normalized_project,),
    ).fetchall()
    expected_by_record: dict[str, list[tuple[str, str]]] = {}
    for row in rows:
        expected_by_record.setdefault(str(row[0]), []).append((str(row[1]), str(row[2])))

    checked = tuple(sorted(expected_by_record))
    stale_ids: list[str] = []
    reasons: dict[str, dict[str, Any]] = {}
    unverifiable: dict[str, tuple[str, ...]] = {}
    with connection:
        for record_id, expected_revisions in expected_by_record.items():
            missing: list[str] = []
            mismatched: list[dict[str, str]] = []
            undecided: list[str] = []
            for asset_path, expected_revision in expected_revisions:
                current_revision = normalized_current.get(asset_path)
                if current_revision is None:
                    if asset_path in unrevisioned:
                        undecided.append(asset_path)
                    else:
                        missing.append(asset_path)
                elif current_revision != expected_revision:
                    mismatched.append(
                        {
                            "assetPath": asset_path,
                            "expectedRevision": expected_revision,
                            "currentRevision": current_revision,
                        }
                    )
            if undecided:
                unverifiable[record_id] = tuple(undecided)
            if not missing and not mismatched:
                continue
            detail: dict[str, Any] = {"missingAssetPaths": missing, "mismatchedRevisions": mismatched}
            if undecided:
                detail["unverifiableAssetPaths"] = undecided
            _transition_status(
                connection,
                record_id=record_id,
                to_status=MemoryStatus.STALE,
                reason="revision-set-mismatch",
                details=detail,
            )
            stale_ids.append(record_id)
            reasons[record_id] = detail
    return RevisionInvalidationResult(checked, tuple(sorted(stale_ids)), reasons, unverifiable)


def invalidate_asset_revision(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    asset_path: str,
    current_revision: str,
) -> RevisionInvalidationResult:
    """Mark active records referencing ``asset_path`` stale when its revision changed.

    Inspects only the named asset's revision rows so records anchored strictly to
    other assets (or multi-asset revision sets whose other assets were not
    re-scanned) are never treated as missing.
    """
    normalized_project = _require_text(project_key, "project_key")
    normalized_asset = _require_text(asset_path, "asset_path")
    normalized_revision = _require_text(current_revision, "current_revision")

    rows = connection.execute(
        """
        SELECT r.record_id, v.revision
        FROM memory_records AS r
        JOIN memory_revisions AS v ON v.record_id = r.record_id
        WHERE r.project_key = ?
          AND r.status NOT IN ('stale', 'superseded')
          AND v.revision_stable = 1
          AND v.asset_path = ?
        ORDER BY r.record_id, v.ordinal
        """,
        (normalized_project, normalized_asset),
    ).fetchall()

    expected_by_record: dict[str, list[str]] = {}
    for row in rows:
        expected_by_record.setdefault(str(row[0]), []).append(str(row[1]))

    checked = tuple(sorted(expected_by_record))
    stale_ids: list[str] = []
    reasons: dict[str, dict[str, Any]] = {}
    with connection:
        for record_id, expected_revisions in expected_by_record.items():
            mismatched = [
                {
                    "assetPath": normalized_asset,
                    "expectedRevision": expected_revision,
                    "currentRevision": normalized_revision,
                }
                for expected_revision in expected_revisions
                if expected_revision != normalized_revision
            ]
            if not mismatched:
                continue
            detail: dict[str, Any] = {
                "missingAssetPaths": [],
                "mismatchedRevisions": mismatched,
                "trigger": "live-asset-save",
            }
            _transition_status(
                connection,
                record_id=record_id,
                to_status=MemoryStatus.STALE,
                reason="revision-set-mismatch",
                details=detail,
            )
            stale_ids.append(record_id)
            reasons[record_id] = detail
    return RevisionInvalidationResult(checked, tuple(sorted(stale_ids)), reasons, {})


def increment_memory_record_hits(
    connection: sqlite3.Connection,
    record_ids: Sequence[str],
    *,
    project_key: str,
    used_at_utc: str = "",
) -> None:
    """Increment ``hit_count`` and update ``last_used_at_utc`` without altering record digests."""
    normalized_project = _require_text(project_key, "project_key")
    unique_ids: list[str] = []
    for item in record_ids:
        if isinstance(item, str) and item.strip():
            cleaned = item.strip()
            if cleaned not in unique_ids:
                unique_ids.append(cleaned)
    if not unique_ids:
        return
    timestamp = _normalize_utc(used_at_utc, "used_at_utc") if used_at_utc else utc_now_iso()
    placeholders = ",".join("?" for _ in unique_ids)
    with connection:
        connection.execute(
            f"""
            UPDATE memory_records
            SET hit_count = COALESCE(hit_count, 0) + 1,
                last_used_at_utc = ?
            WHERE project_key = ?
              AND record_id IN ({placeholders})
            """,
            [timestamp, normalized_project, *unique_ids],
        )


def _normalize_alias_scope_roots(scope_roots: Sequence[str] | None) -> tuple[str, ...]:
    if scope_roots is None:
        return ()
    if isinstance(scope_roots, str):
        raise ValueError("scope_roots must be a sequence of path strings.")
    normalized: list[str] = []
    for index, raw in enumerate(scope_roots):
        cleaned = _require_text(raw, f"scope_roots[{index}]")
        if cleaned != "/Game" and cleaned.endswith("/"):
            cleaned = cleaned.rstrip("/")
        if not _is_valid_revision_anchor_path(cleaned):
            raise ValueError(
                f"scope_roots[{index}] must start with /Game/ or be a safe relative POSIX Source/... path."
            )
        if cleaned not in normalized:
            normalized.append(cleaned)
    return tuple(normalized)


def _row_to_memory_alias(row: Sequence[Any]) -> MemoryAlias:
    raw_roots = json.loads(str(row[5] or "[]"))
    if not isinstance(raw_roots, list):
        raise RuntimeError("Stored memory_aliases.scope_roots_json must decode to a JSON array.")
    return MemoryAlias(
        alias_id=str(row[0]),
        project_key=str(row[1]),
        alias=str(row[2]),
        alias_lower=str(row[3]),
        canonical=str(row[4]),
        scope_roots=tuple(str(item) for item in raw_roots if str(item).strip()),
        notes=str(row[6] or ""),
        created_at_utc=str(row[7]),
        updated_at_utc=str(row[8]),
    )


def upsert_memory_alias(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    alias: str,
    canonical: str,
    scope_roots: Sequence[str] | None = None,
    notes: str = "",
) -> MemoryAlias:
    normalized_project = _require_text(project_key, "project_key")
    normalized_alias = _require_text(alias, "alias")
    alias_lower = project_cjk(normalized_alias).casefold()
    normalized_canonical = _require_text(canonical, "canonical")
    normalized_roots = _normalize_alias_scope_roots(scope_roots)
    if not isinstance(notes, str):
        raise ValueError("notes must be a string.")
    normalized_notes = notes.strip()
    roots_json = json.dumps(list(normalized_roots), ensure_ascii=False, separators=(",", ":"))
    timestamp = utc_now_iso()
    alias_id = (
        "alias_"
        + hashlib.sha256(f"{normalized_project}:{alias_lower}".encode("utf-8")).hexdigest()[:32]
    )
    with connection:
        existing = connection.execute(
            """
            SELECT alias_id, created_at_utc
            FROM memory_aliases
            WHERE project_key = ? AND alias_lower = ?
            """,
            (normalized_project, alias_lower),
        ).fetchone()
        if existing is not None:
            alias_id = str(existing[0])
            created_at = str(existing[1])
            connection.execute(
                """
                UPDATE memory_aliases
                SET alias = ?,
                    canonical = ?,
                    scope_roots_json = ?,
                    notes = ?,
                    updated_at_utc = ?
                WHERE alias_id = ?
                """,
                (
                    normalized_alias,
                    normalized_canonical,
                    roots_json,
                    normalized_notes,
                    timestamp,
                    alias_id,
                ),
            )
        else:
            created_at = timestamp
            connection.execute(
                """
                INSERT INTO memory_aliases(
                    alias_id,
                    project_key,
                    alias,
                    alias_lower,
                    canonical,
                    scope_roots_json,
                    notes,
                    created_at_utc,
                    updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    alias_id,
                    normalized_project,
                    normalized_alias,
                    alias_lower,
                    normalized_canonical,
                    roots_json,
                    normalized_notes,
                    created_at,
                    timestamp,
                ),
            )
    row = connection.execute(
        """
        SELECT
            alias_id,
            project_key,
            alias,
            alias_lower,
            canonical,
            scope_roots_json,
            notes,
            created_at_utc,
            updated_at_utc
        FROM memory_aliases
        WHERE alias_id = ?
        """,
        (alias_id,),
    ).fetchone()
    if row is None:
        raise RuntimeError(f"Failed to load persisted Memory alias {alias_id}.")
    return _row_to_memory_alias(row)


def list_memory_aliases(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    query: str = "",
) -> tuple[MemoryAlias, ...]:
    normalized_project = _require_text(project_key, "project_key")
    if not isinstance(query, str):
        raise ValueError("query must be a string.")
    rows = connection.execute(
        """
        SELECT
            alias_id,
            project_key,
            alias,
            alias_lower,
            canonical,
            scope_roots_json,
            notes,
            created_at_utc,
            updated_at_utc
        FROM memory_aliases
        WHERE project_key = ?
        ORDER BY alias_lower ASC, alias_id ASC
        """,
        (normalized_project,),
    ).fetchall()
    items = tuple(_row_to_memory_alias(row) for row in rows)
    needle = project_cjk(query.strip()).casefold() if query.strip() else ""
    if not needle:
        return items
    return tuple(
        item
        for item in items
        if needle in item.alias_lower
        or needle in project_cjk(item.canonical).casefold()
        or needle in project_cjk(item.notes).casefold()
        or any(needle in root.casefold() for root in item.scope_roots)
    )


def delete_memory_alias(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    alias: str,
) -> bool:
    normalized_project = _require_text(project_key, "project_key")
    normalized_alias = _require_text(alias, "alias")
    alias_lower = project_cjk(normalized_alias).casefold()
    with connection:
        cursor = connection.execute(
            "DELETE FROM memory_aliases WHERE project_key = ? AND alias_lower = ?",
            (normalized_project, alias_lower),
        )
    return int(cursor.rowcount or 0) > 0


def match_memory_aliases(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    text: str,
) -> tuple[MemoryAlias, ...]:
    normalized_project = _require_text(project_key, "project_key")
    if not isinstance(text, str) or not text.strip():
        return ()
    normalized_text = project_cjk(text.strip()).casefold()
    if not normalized_text:
        return ()
    aliases = list_memory_aliases(connection, project_key=normalized_project)
    ordered = sorted(aliases, key=lambda item: (-len(item.alias_lower), item.alias_lower))
    matched: list[MemoryAlias] = []
    for item in ordered:
        if item.alias_lower and item.alias_lower in normalized_text:
            matched.append(item)
    return tuple(matched)


_HINT_TYPE_PRIORITY: dict[str, int] = {
    MemoryRecordType.PROJECT_RULE.value: 0,
    MemoryRecordType.KNOWN_ISSUE.value: 1,
    MemoryRecordType.DECISION_RECORD.value: 2,
    MemoryRecordType.PROJECT_FACT.value: 3,
}


def get_memory_hints_for_paths(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    paths: Sequence[str],
    max_hints: int = 3,
    record_hit: bool = False,
    candidate_limit: int = 128,
    deadline_ms: float = 150.0,
) -> list[dict[str, str]]:
    """Fast exact/parent-prefix scope lookup on active unarchived ``valid`` records.

    Purely read-only by default (``record_hit=False``) so R0 read tools never mutate the
    SQLite memory database. Candidate discovery is bounded by SQL pre-filtering on
    ``memory_scopes`` / ``memory_revisions``, ``candidate_limit``, and a monotonic
    ``deadline_ms`` budget.

    Ordering priority:
    1. Exact asset/file scope match over parent directory prefix match.
    2. ``projectRule > knownIssue > decisionRecord > projectFact`` (excludes ``taskRecord`` and ``runtimeEvidence``).
    3. ``updated_at_utc DESC, record_id ASC``.

    Returns at most ``max_hints`` compact entries of shape ``{"id", "type", "title"}``.
    """
    import time

    normalized_project = _require_text(project_key, "project_key")
    if isinstance(max_hints, bool) or not isinstance(max_hints, int) or max_hints < 1:
        return []
    if isinstance(paths, str):
        raw_paths: Sequence[str] = (paths,)
    elif isinstance(paths, Sequence):
        raw_paths = paths
    else:
        return []

    exact_keys: set[str] = set()
    parent_keys: set[str] = set()
    pkg_prefixes: set[str] = set()
    for raw in raw_paths:
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip()
        if not cleaned:
            continue
        lowered = cleaned.casefold()
        pkg = lowered.split(".", 1)[0].rstrip("/")
        if not pkg:
            continue
        exact_keys.add(lowered)
        exact_keys.add(pkg)
        pkg_prefixes.add(pkg)
        if pkg.startswith("/game/"):
            parts = pkg.split("/")
            # parts: ["", "game", "dir1", ..., "asset"] -> exclude bare "/game"
            for depth in range(3, len(parts)):
                parent_keys.add("/".join(parts[:depth]))
        elif pkg.startswith("source/"):
            parts = pkg.split("/")
            for depth in range(2, len(parts)):
                parent_keys.add("/".join(parts[:depth]))

    if not exact_keys:
        return []

    deadline = time.monotonic() + max(0.0, float(deadline_ms)) / 1000.0
    effective_limit = max(1, min(int(candidate_limit), 512))
    lookup_keys = sorted(exact_keys | parent_keys)
    key_placeholders = ",".join("?" for _ in lookup_keys)
    sorted_prefixes = sorted(pkg_prefixes)
    like_clauses_scope = " OR ".join("LOWER(TRIM(s.scope_key)) LIKE ?" for _ in sorted_prefixes)
    like_clauses_rev = " OR ".join("LOWER(TRIM(rv.asset_path)) LIKE ?" for _ in sorted_prefixes)
    like_params = [f"{prefix}.%" for prefix in sorted_prefixes]

    scope_where = f"LOWER(TRIM(s.scope_key)) IN ({key_placeholders})"
    if like_clauses_scope:
        scope_where = f"({scope_where} OR {like_clauses_scope})"
    rev_where = f"LOWER(TRIM(rv.asset_path)) IN ({key_placeholders})"
    if like_clauses_rev:
        rev_where = f"({rev_where} OR {like_clauses_rev})"

    rows = connection.execute(
        f"""
        SELECT
            r.record_id,
            r.record_type,
            r.title,
            r.updated_at_utc
        FROM memory_records AS r
        WHERE r.project_key = ?
          AND r.status = 'valid'
          AND COALESCE(r.archived_at_utc, '') = ''
          AND r.record_type IN ('projectRule', 'knownIssue', 'decisionRecord', 'projectFact')
          AND (
              EXISTS (
                  SELECT 1 FROM memory_scopes AS s
                  WHERE s.record_id = r.record_id
                    AND {scope_where}
              )
              OR EXISTS (
                  SELECT 1 FROM memory_revisions AS rv
                  WHERE rv.record_id = r.record_id
                    AND {rev_where}
              )
          )
        ORDER BY r.updated_at_utc DESC, r.record_id ASC
        LIMIT ?
        """,
        (
            normalized_project,
            *lookup_keys,
            *like_params,
            *lookup_keys,
            *like_params,
            effective_limit,
        ),
    ).fetchall()
    if not rows or time.monotonic() >= deadline:
        return []

    candidate_ids = [str(row[0]) for row in rows]
    placeholders = ",".join("?" for _ in candidate_ids)
    scope_rows = connection.execute(
        f"""
        SELECT record_id, scope_type, scope_key
        FROM memory_scopes
        WHERE record_id IN ({placeholders})
        """,
        candidate_ids,
    ).fetchall()
    revision_rows = connection.execute(
        f"""
        SELECT record_id, asset_path
        FROM memory_revisions
        WHERE record_id IN ({placeholders})
        """,
        candidate_ids,
    ).fetchall()

    paths_by_record: dict[str, set[str]] = {}
    for srow in scope_rows:
        rid = str(srow[0])
        stype = str(srow[1])
        skey = str(srow[2]).strip().casefold()
        if not skey:
            continue
        if stype in {"asset", "file"} or skey.startswith("/game/") or skey.startswith("source/"):
            bucket = paths_by_record.setdefault(rid, set())
            bucket.add(skey)
            bucket.add(skey.split(".", 1)[0].rstrip("/"))
    for rrow in revision_rows:
        rid = str(rrow[0])
        apath = str(rrow[1]).strip().casefold()
        if not apath:
            continue
        bucket = paths_by_record.setdefault(rid, set())
        bucket.add(apath)
        bucket.add(apath.split(".", 1)[0].rstrip("/"))

    # Order rows by updated_at_utc DESC, record_id ASC first so recency index is deterministic.
    scored: list[tuple[tuple[int, int, int], dict[str, str]]] = []
    for recency_index, row in enumerate(rows):
        rid = str(row[0])
        rtype = str(row[1])
        title = str(row[2])
        rec_paths = paths_by_record.get(rid)
        if not rec_paths:
            continue
        if rec_paths & exact_keys:
            match_tier = 2
        elif rec_paths & parent_keys:
            match_tier = 1
        else:
            continue
        sort_key = (
            -match_tier,
            _HINT_TYPE_PRIORITY.get(rtype, 99),
            recency_index,
        )
        scored.append(
            (
                sort_key,
                {
                    "id": rid,
                    "type": rtype,
                    "title": title,
                },
            )
        )

    if not scored:
        return []
    scored.sort(key=lambda item: item[0])
    selected = [item[1] for item in scored[:max_hints]]
    if record_hit and selected:
        try:
            increment_memory_record_hits(
                connection,
                [item["id"] for item in selected],
                project_key=normalized_project,
            )
        except Exception:
            pass
    return selected


def _parse_iso_utc(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def maintain_project_memory(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    archive_task_days: int = 30,
    dry_run: bool = False,
    now_utc: str = "",
) -> dict[str, Any]:
    """Archive old ``taskRecord``/``runtimeEvidence`` rows (no physical DELETE) and compute health summary."""
    normalized_project = _require_text(project_key, "project_key")
    if isinstance(archive_task_days, bool) or not isinstance(archive_task_days, int) or archive_task_days < 0:
        raise ValueError("archive_task_days must be a non-negative integer.")
    if not isinstance(dry_run, bool):
        raise ValueError("dry_run must be boolean.")

    if now_utc:
        now_dt = _parse_iso_utc(_normalize_utc(now_utc, "now_utc"))
        assert now_dt is not None
    else:
        now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    cutoff_dt = now_dt - timedelta(days=archive_task_days)

    ephemeral_rows = connection.execute(
        """
        SELECT record_id, updated_at_utc, created_at_utc
        FROM memory_records
        WHERE project_key = ?
          AND record_type IN ('taskRecord', 'runtimeEvidence')
          AND COALESCE(archived_at_utc, '') = ''
        ORDER BY created_at_utc ASC, record_id ASC
        """,
        (normalized_project,),
    ).fetchall()

    archive_candidate_ids: list[str] = []
    for row in ephemeral_rows:
        rid = str(row[0])
        ts_dt = _parse_iso_utc(str(row[2] or "")) or _parse_iso_utc(str(row[1] or ""))
        if ts_dt is None:
            continue
        if (archive_task_days == 0 and ts_dt <= cutoff_dt) or (archive_task_days > 0 and ts_dt < cutoff_dt):
            archive_candidate_ids.append(rid)

    if not dry_run and archive_candidate_ids:
        placeholders = ",".join("?" for _ in archive_candidate_ids)
        with connection:
            connection.execute(
                f"""
                UPDATE memory_records
                SET archived_at_utc = ?
                WHERE project_key = ?
                  AND record_id IN ({placeholders})
                """,
                [now_iso, normalized_project, *archive_candidate_ids],
            )

    counts_by_status = {
        str(row[0]): int(row[1])
        for row in connection.execute(
            """
            SELECT status, COUNT(*)
            FROM memory_records
            WHERE project_key = ?
            GROUP BY status
            ORDER BY status
            """,
            (normalized_project,),
        ).fetchall()
    }
    conflicted_ids = [
        str(row[0])
        for row in connection.execute(
            """
            SELECT record_id
            FROM memory_records
            WHERE project_key = ?
              AND status = 'conflicted'
              AND COALESCE(archived_at_utc, '') = ''
            ORDER BY updated_at_utc DESC, record_id ASC
            """,
            (normalized_project,),
        ).fetchall()
    ]
    stale_ids = [
        str(row[0])
        for row in connection.execute(
            """
            SELECT record_id
            FROM memory_records
            WHERE project_key = ?
              AND status = 'stale'
              AND COALESCE(archived_at_utc, '') = ''
            ORDER BY updated_at_utc DESC, record_id ASC
            """,
            (normalized_project,),
        ).fetchall()
    ]
    orphan_fact_count = int(
        connection.execute(
            """
            SELECT COUNT(*)
            FROM memory_records AS r
            WHERE r.project_key = ?
              AND r.record_type = 'projectFact'
              AND r.status IN ('valid', 'unverified', 'conflicted')
              AND COALESCE(r.archived_at_utc, '') = ''
              AND COALESCE(r.node_id, '') = ''
              AND NOT EXISTS (
                  SELECT 1 FROM memory_scopes AS s
                  WHERE s.record_id = r.record_id AND s.scope_type <> 'project'
              )
              AND NOT EXISTS (
                  SELECT 1 FROM memory_revisions AS v
                  WHERE v.record_id = r.record_id
              )
            """,
            (normalized_project,),
        ).fetchone()[0]
    )
    long_record_count = int(
        connection.execute(
            """
            SELECT COUNT(*)
            FROM memory_records
            WHERE project_key = ?
              AND status IN ('valid', 'unverified', 'conflicted')
              AND COALESCE(archived_at_utc, '') = ''
              AND length(body) > ?
            """,
            (normalized_project, WRITE_BODY_LENGTH_WARNING_THRESHOLD),
        ).fetchone()[0]
    )
    zero_hit_record_count = int(
        connection.execute(
            """
            SELECT COUNT(*)
            FROM memory_records
            WHERE project_key = ?
              AND status IN ('valid', 'unverified', 'conflicted')
              AND COALESCE(archived_at_utc, '') = ''
              AND COALESCE(hit_count, 0) = 0
            """,
            (normalized_project,),
        ).fetchone()[0]
    )
    alias_count = int(
        connection.execute(
            "SELECT COUNT(*) FROM memory_aliases WHERE project_key = ?",
            (normalized_project,),
        ).fetchone()[0]
    )
    archived_count = int(
        connection.execute(
            """
            SELECT COUNT(*)
            FROM memory_records
            WHERE project_key = ?
              AND COALESCE(archived_at_utc, '') <> ''
            """,
            (normalized_project,),
        ).fetchone()[0]
    )
    return {
        "projectKey": normalized_project,
        "dryRun": dry_run,
        "archiveTaskDays": archive_task_days,
        "countsByStatus": counts_by_status,
        "conflictedIds": conflicted_ids,
        "staleIds": stale_ids,
        "orphanFactCount": orphan_fact_count,
        "longRecordCount": long_record_count,
        "zeroHitRecordCount": zero_hit_record_count,
        "aliasCount": alias_count,
        "archivedCount": archived_count,
        "newlyArchivedIds": archive_candidate_ids,
        "newlyArchivedCount": len(archive_candidate_ids),
    }

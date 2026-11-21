from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from .active_work import (
    WorkItem,
    WorkItemDraft,
    WorkStatus,
    add_work_todo,
    block_work_item,
    cancel_work_item,
    complete_work_item,
    complete_work_todo,
    create_work_item,
    get_work_item,
    list_work_items,
    reopen_work_todo,
    resume_work_item,
    set_work_links,
    set_work_next_action,
    start_work_item,
)
from .database import get_metadata, get_schema_version, open_database
from .memory_context import (
    INJECTION_MAX_CONTENT_CHARS,
    INJECTION_MAX_ESTIMATED_TOKENS,
    TOC_DEFAULT_MAX_CHARS,
    ContextBudget,
    RecallBudget,
    build_memory_context,
    build_memory_toc,
    evidence_payload,
    expand_memory_node,
    get_injection_context,
)
from .memory_tasks import TaskOutcomeDraft, build_task_outcome_record
from .memory_tree import (
    KnowledgeNode,
    KnowledgeNodeDraft,
    KnowledgeNodeType,
    attach_memory_record_to_node,
    create_knowledge_node,
    delete_knowledge_node,
    detach_memory_record_from_node,
    get_knowledge_node,
    get_knowledge_node_by_path,
    list_knowledge_nodes,
    update_knowledge_node,
)
from .project_memory import (
    MemoryAlias,
    MemoryRecord,
    MemoryRecordDraft,
    MemoryRecordType,
    MemoryScopeType,
    MemorySearchHit,
    MemoryStatus,
    RevisionInvalidationResult,
    confirm_memory_record,
    create_memory_record,
    delete_memory_alias,
    get_memory_hints_for_paths,
    get_memory_record,
    increment_memory_record_hits,
    invalidate_asset_revision,
    invalidate_memory_revisions,
    list_memory_aliases,
    list_memory_records,
    maintain_project_memory,
    mark_memory_record_superseded,
    match_memory_aliases,
    open_project_memory_database,
    search_memory_records_bounded,
    update_memory_record,
    upsert_memory_alias,
)


class ProjectMemoryServiceError(RuntimeError):
    def __init__(self, code: str, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


@dataclass(frozen=True)
class ProjectMemoryStatus:
    project_key: str
    database_path: Path
    schema_version: int
    record_count: int
    node_count: int
    active_work_count: int
    counts_by_type: dict[str, int]
    counts_by_status: dict[str, int]


@dataclass(frozen=True)
class ProjectMemoryIndexValidation:
    project_key: str
    index_database_path: Path
    indexed_asset_count: int
    invalidation: RevisionInvalidationResult
    unrevisioned_asset_count: int = 0


@dataclass(frozen=True)
class MemorySearchResult:
    """Explicit Memory Search result with inspectable retrieval provenance.

    ``retrieval_mode`` is ``fts`` or ``cjk-substring``.
    """

    hits: tuple[MemorySearchHit, ...]
    retrieval_mode: str
    substring_fallback: bool = False
    scan_limited: bool = False
    timed_out: bool = False
    scanned_records: int = 0
    query_clipped: bool = False

    def __iter__(self):
        return iter(self.hits)

    def to_payload(self) -> dict[str, Any]:
        return {
            "retrievalMode": self.retrieval_mode,
            "substringFallback": self.substring_fallback,
            "scanLimited": self.scan_limited,
            "timedOut": self.timed_out,
            "scannedRecords": self.scanned_records,
            "queryClipped": self.query_clipped,
        }


class ProjectMemoryService:
    def __init__(self, *, database_path: Path, project_key: str) -> None:
        normalized_project = project_key.strip() if isinstance(project_key, str) else ""
        if not normalized_project:
            raise ValueError("project_key must be a non-empty string.")
        self.database_path = database_path.expanduser().resolve()
        self.project_key = normalized_project

    def status(self) -> ProjectMemoryStatus:
        with open_project_memory_database(self.database_path) as connection:
            record_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM memory_records WHERE project_key = ?",
                    (self.project_key,),
                ).fetchone()[0]
            )
            node_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM knowledge_nodes WHERE project_key = ?",
                    (self.project_key,),
                ).fetchone()[0]
            )
            active_work_count = int(
                connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM active_work_items
                    WHERE project_key = ? AND status IN ('planned', 'in_progress', 'blocked')
                    """,
                    (self.project_key,),
                ).fetchone()[0]
            )
            type_rows = connection.execute(
                """
                SELECT record_type, COUNT(*)
                FROM memory_records
                WHERE project_key = ?
                GROUP BY record_type
                ORDER BY record_type
                """,
                (self.project_key,),
            ).fetchall()
            status_rows = connection.execute(
                """
                SELECT status, COUNT(*)
                FROM memory_records
                WHERE project_key = ?
                GROUP BY status
                ORDER BY status
                """,
                (self.project_key,),
            ).fetchall()
            return ProjectMemoryStatus(
                project_key=self.project_key,
                database_path=self.database_path,
                schema_version=get_schema_version(connection),
                record_count=record_count,
                node_count=node_count,
                active_work_count=active_work_count,
                counts_by_type={str(row[0]): int(row[1]) for row in type_rows},
                counts_by_status={str(row[0]): int(row[1]) for row in status_rows},
            )

    def add_record(self, draft: MemoryRecordDraft) -> MemoryRecord:
        if not isinstance(draft, MemoryRecordDraft):
            raise TypeError("draft must be a MemoryRecordDraft.")
        self._assert_project_key(draft.project_key, code="memory-project-mismatch")
        with open_project_memory_database(self.database_path) as connection:
            return create_memory_record(connection, draft)

    def record_task_outcome(self, draft: TaskOutcomeDraft) -> MemoryRecord:
        record_draft = build_task_outcome_record(
            project_key=self.project_key,
            draft=draft,
        )
        return self.add_record(record_draft)

    def get_record(self, record_id: str, *, record_hit: bool = True) -> MemoryRecord:
        with open_project_memory_database(self.database_path) as connection:
            record = get_memory_record(connection, record_id)
            self._assert_fixed_project(record)
            if record_hit:
                increment_memory_record_hits(
                    connection,
                    (record.record_id,),
                    project_key=self.project_key,
                )
                record = get_memory_record(connection, record.record_id)
            return record

    def get_records(
        self,
        record_ids: Sequence[str],
        *,
        record_hit: bool = True,
    ) -> tuple[MemoryRecord, ...]:
        if isinstance(record_ids, str) or not isinstance(record_ids, Sequence):
            raise ValueError("record_ids must be a sequence of record IDs.")
        cleaned_ids: list[str] = []
        for index, raw_id in enumerate(record_ids):
            if not isinstance(raw_id, str) or not raw_id.strip():
                raise ValueError(f"record_ids[{index}] must be a non-empty string.")
            cleaned_ids.append(raw_id.strip())
        if not cleaned_ids:
            raise ValueError("record_ids must contain at least one record ID.")
        if len(cleaned_ids) > 8:
            raise ValueError("record_ids must not exceed 8 entries.")
        with open_project_memory_database(self.database_path) as connection:
            records: list[MemoryRecord] = []
            for rid in cleaned_ids:
                rec = get_memory_record(connection, rid)
                self._assert_fixed_project(rec)
                records.append(rec)
            if record_hit:
                increment_memory_record_hits(
                    connection,
                    cleaned_ids,
                    project_key=self.project_key,
                )
                records = [get_memory_record(connection, rid) for rid in cleaned_ids]
            return tuple(records)

    def list_records(
        self,
        *,
        record_types: Sequence[MemoryRecordType | str] = (),
        statuses: Sequence[MemoryStatus | str] = (),
        subject_key: str = "",
        limit: int = 100,
    ) -> tuple[MemoryRecord, ...]:
        with open_project_memory_database(self.database_path) as connection:
            return list_memory_records(
                connection,
                project_key=self.project_key,
                record_types=record_types,
                statuses=statuses,
                subject_key=subject_key,
                limit=limit,
            )

    def search_records(
        self,
        *,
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
    ) -> MemorySearchResult:
        """Bounded Project Memory record search using FTS5 and CJK literal-substring fallback."""
        with open_project_memory_database(self.database_path) as connection:
            outcome = search_memory_records_bounded(
                connection,
                project_key=self.project_key,
                query=query,
                record_types=record_types,
                statuses=statuses,
                scope_type=scope_type,
                scope_key=scope_key,
                limit=limit,
                include_archived=include_archived,
            )
        return MemorySearchResult(
            hits=outcome.hits,
            retrieval_mode=outcome.mode,
            substring_fallback=outcome.mode == "cjk-substring",
            scan_limited=outcome.truncated,
            timed_out=outcome.timed_out,
            scanned_records=outcome.scanned,
            query_clipped=outcome.query_clipped,
        )

    def update_record(
        self,
        *,
        record_id: str,
        title: str | None = None,
        body: str | None = None,
        details: dict[str, Any] | None = None,
        confidence: float | None = None,
        source_ref: str | None = None,
        reason: str = "record-updated",
    ) -> MemoryRecord:
        with open_project_memory_database(self.database_path) as connection:
            self._assert_fixed_project(get_memory_record(connection, record_id))
            return update_memory_record(
                connection,
                record_id=record_id,
                title=title,
                body=body,
                details=details,
                confidence=confidence,
                source_ref=source_ref,
                reason=reason,
            )

    def confirm_record(self, *, record_id: str, reason: str = "re-asserted") -> MemoryRecord:
        with open_project_memory_database(self.database_path) as connection:
            self._assert_fixed_project(get_memory_record(connection, record_id))
            return confirm_memory_record(connection, record_id=record_id, reason=reason)

    def mark_superseded(
        self,
        *,
        record_id: str,
        replacement_record_id: str,
        reason: str,
    ) -> MemoryRecord:
        with open_project_memory_database(self.database_path) as connection:
            current = get_memory_record(connection, record_id)
            replacement = get_memory_record(connection, replacement_record_id)
            self._assert_fixed_project(current)
            self._assert_fixed_project(replacement)
            return mark_memory_record_superseded(
                connection,
                record_id=record_id,
                replacement_record_id=replacement_record_id,
                reason=reason,
            )

    def create_node(self, draft: KnowledgeNodeDraft) -> KnowledgeNode:
        if not isinstance(draft, KnowledgeNodeDraft):
            raise TypeError("draft must be a KnowledgeNodeDraft.")
        self._assert_project_key(draft.project_key, code="memory-node-project-mismatch")
        with open_project_memory_database(self.database_path) as connection:
            return create_knowledge_node(connection, draft)

    def get_node(self, *, node_id: str = "", path: str = "") -> KnowledgeNode:
        if bool(node_id) == bool(path):
            raise ValueError("Exactly one of node_id or path must be provided.")
        with open_project_memory_database(self.database_path) as connection:
            if node_id:
                return get_knowledge_node(
                    connection,
                    node_id=node_id,
                    project_key=self.project_key,
                )
            return get_knowledge_node_by_path(
                connection,
                project_key=self.project_key,
                path=path,
            )

    def list_nodes(self, *, parent_node_id: str | None = None, limit: int = 100) -> tuple[KnowledgeNode, ...]:
        with open_project_memory_database(self.database_path) as connection:
            return list_knowledge_nodes(
                connection,
                project_key=self.project_key,
                parent_node_id=parent_node_id,
                limit=limit,
            )

    def update_node(
        self,
        *,
        node_id: str,
        path: str | None = None,
        parent_node_id: str | None = None,
        node_type: KnowledgeNodeType | str | None = None,
        title: str | None = None,
        summary: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> KnowledgeNode:
        with open_project_memory_database(self.database_path) as connection:
            return update_knowledge_node(
                connection,
                project_key=self.project_key,
                node_id=node_id,
                path=path,
                parent_node_id=parent_node_id,
                node_type=node_type,
                title=title,
                summary=summary,
                details=details,
            )

    def delete_node(self, *, node_id: str) -> None:
        with open_project_memory_database(self.database_path) as connection:
            delete_knowledge_node(
                connection,
                project_key=self.project_key,
                node_id=node_id,
            )

    def attach_record(self, *, record_id: str, node_id: str) -> MemoryRecord:
        with open_project_memory_database(self.database_path) as connection:
            attach_memory_record_to_node(
                connection,
                project_key=self.project_key,
                record_id=record_id,
                node_id=node_id,
            )
            return get_memory_record(connection, record_id)

    def detach_record(self, *, record_id: str) -> MemoryRecord:
        with open_project_memory_database(self.database_path) as connection:
            detach_memory_record_from_node(
                connection,
                project_key=self.project_key,
                record_id=record_id,
            )
            return get_memory_record(connection, record_id)

    def create_work(self, draft: WorkItemDraft) -> WorkItem:
        if not isinstance(draft, WorkItemDraft):
            raise TypeError("draft must be a WorkItemDraft.")
        self._assert_project_key(draft.project_key, code="memory-work-project-mismatch")
        with open_project_memory_database(self.database_path) as connection:
            return create_work_item(connection, draft)

    def get_work(self, work_item_id: str) -> WorkItem:
        with open_project_memory_database(self.database_path) as connection:
            return get_work_item(
                connection,
                work_item_id=work_item_id,
                project_key=self.project_key,
            )

    def list_work(
        self,
        *,
        statuses: Sequence[WorkStatus | str] = (
            WorkStatus.PLANNED,
            WorkStatus.IN_PROGRESS,
            WorkStatus.BLOCKED,
        ),
        node_ids: Sequence[str] = (),
        asset_paths: Sequence[str] = (),
        query: str = "",
        limit: int = 50,
    ) -> tuple[WorkItem, ...]:
        with open_project_memory_database(self.database_path) as connection:
            return list_work_items(
                connection,
                project_key=self.project_key,
                statuses=statuses,
                node_ids=node_ids,
                asset_paths=asset_paths,
                query=query,
                limit=limit,
            )

    def start_work(self, *, work_item_id: str) -> WorkItem:
        with open_project_memory_database(self.database_path) as connection:
            return start_work_item(
                connection,
                project_key=self.project_key,
                work_item_id=work_item_id,
            )

    def add_todo(self, *, work_item_id: str, text: str) -> WorkItem:
        with open_project_memory_database(self.database_path) as connection:
            return add_work_todo(
                connection,
                project_key=self.project_key,
                work_item_id=work_item_id,
                text=text,
            )

    def complete_todo(self, *, work_item_id: str, todo_id: str) -> WorkItem:
        with open_project_memory_database(self.database_path) as connection:
            return complete_work_todo(
                connection,
                project_key=self.project_key,
                work_item_id=work_item_id,
                todo_id=todo_id,
            )

    def reopen_todo(self, *, work_item_id: str, todo_id: str) -> WorkItem:
        with open_project_memory_database(self.database_path) as connection:
            return reopen_work_todo(
                connection,
                project_key=self.project_key,
                work_item_id=work_item_id,
                todo_id=todo_id,
            )

    def set_next_action(self, *, work_item_id: str, next_action: str) -> WorkItem:
        with open_project_memory_database(self.database_path) as connection:
            return set_work_next_action(
                connection,
                project_key=self.project_key,
                work_item_id=work_item_id,
                next_action=next_action,
            )

    def block_work(
        self,
        *,
        work_item_id: str,
        blocked_reason: str,
        next_action: str | None = None,
    ) -> WorkItem:
        with open_project_memory_database(self.database_path) as connection:
            return block_work_item(
                connection,
                project_key=self.project_key,
                work_item_id=work_item_id,
                blocked_reason=blocked_reason,
                next_action=next_action,
            )

    def resume_work(self, *, work_item_id: str, next_action: str | None = None) -> WorkItem:
        with open_project_memory_database(self.database_path) as connection:
            return resume_work_item(
                connection,
                project_key=self.project_key,
                work_item_id=work_item_id,
                next_action=next_action,
            )

    def complete_work(self, *, work_item_id: str) -> WorkItem:
        with open_project_memory_database(self.database_path) as connection:
            return complete_work_item(
                connection,
                project_key=self.project_key,
                work_item_id=work_item_id,
            )

    def cancel_work(self, *, work_item_id: str) -> WorkItem:
        with open_project_memory_database(self.database_path) as connection:
            return cancel_work_item(
                connection,
                project_key=self.project_key,
                work_item_id=work_item_id,
            )

    def set_work_links(
        self,
        *,
        work_item_id: str,
        node_ids: Sequence[str],
        asset_paths: Sequence[str],
    ) -> WorkItem:
        with open_project_memory_database(self.database_path) as connection:
            return set_work_links(
                connection,
                project_key=self.project_key,
                work_item_id=work_item_id,
                node_ids=node_ids,
                asset_paths=asset_paths,
            )

    def get_context(
        self,
        *,
        query: str = "",
        node_path: str = "",
        asset_paths: Sequence[str] = (),
        detail_level: int = 1,
        budget: ContextBudget = ContextBudget(),
        recall_budget: RecallBudget = RecallBudget(),
        start_deadline: float | None = None,
    ) -> dict[str, Any]:
        with open_project_memory_database(self.database_path) as connection:
            return build_memory_context(
                connection,
                project_key=self.project_key,
                query=query,
                node_path=node_path,
                asset_paths=asset_paths,
                detail_level=detail_level,
                budget=budget,
                recall_budget=recall_budget,
                start_deadline=start_deadline,
            )

    def search_records_fts(
        self,
        *,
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
    ) -> MemorySearchResult:
        """Bounded record search for internal request paths (alias of search_records)."""
        return self.search_records(
            query=query,
            record_types=record_types,
            statuses=statuses,
            scope_type=scope_type,
            scope_key=scope_key,
            limit=limit,
        )

    def get_injection_context(
        self,
        *,
        query: str = "",
        asset_paths: Sequence[str] = (),
        asset_classes: Sequence[str] = (),
        index_snapshot_id: str = "",
        max_chars: int = INJECTION_MAX_CONTENT_CHARS,
        max_estimated_tokens: int = INJECTION_MAX_ESTIMATED_TOKENS,
    ) -> dict[str, Any]:
        """Real-time bounded automatic injection query against live ``memory_records`` + ``memory_scopes``."""
        with open_project_memory_database(self.database_path) as connection:
            return get_injection_context(
                connection,
                project_key=self.project_key,
                query=query,
                asset_paths=asset_paths,
                asset_classes=asset_classes,
                index_snapshot_id=index_snapshot_id,
                max_chars=max_chars,
                max_estimated_tokens=max_estimated_tokens,
            )

    def expand_node(
        self,
        *,
        path: str,
        detail_level: int = 1,
        depth: int = 1,
        budget: ContextBudget = ContextBudget(),
    ) -> dict[str, Any]:
        with open_project_memory_database(self.database_path) as connection:
            return expand_memory_node(
                connection,
                project_key=self.project_key,
                path=path,
                detail_level=detail_level,
                depth=depth,
                budget=budget,
            )

    def get_evidence(self, record_id: str) -> dict[str, Any]:
        record = self.get_record(record_id, record_hit=False)
        return evidence_payload(record)

    def get_toc(self, *, max_chars: int = TOC_DEFAULT_MAX_CHARS) -> dict[str, Any]:
        with open_project_memory_database(self.database_path) as connection:
            return build_memory_toc(
                connection,
                project_key=self.project_key,
                max_chars=max_chars,
            )

    def upsert_alias(
        self,
        *,
        alias: str,
        canonical: str,
        scope_roots: Sequence[str] | None = None,
        notes: str = "",
    ) -> MemoryAlias:
        with open_project_memory_database(self.database_path) as connection:
            return upsert_memory_alias(
                connection,
                project_key=self.project_key,
                alias=alias,
                canonical=canonical,
                scope_roots=scope_roots,
                notes=notes,
            )

    def list_aliases(self, *, query: str = "") -> tuple[MemoryAlias, ...]:
        with open_project_memory_database(self.database_path) as connection:
            return list_memory_aliases(
                connection,
                project_key=self.project_key,
                query=query,
            )

    def delete_alias(self, *, alias: str) -> bool:
        with open_project_memory_database(self.database_path) as connection:
            return delete_memory_alias(
                connection,
                project_key=self.project_key,
                alias=alias,
            )

    def match_aliases(self, text: str) -> tuple[MemoryAlias, ...]:
        with open_project_memory_database(self.database_path) as connection:
            return match_memory_aliases(
                connection,
                project_key=self.project_key,
                text=text,
            )

    def get_hints_for_paths(
        self,
        paths: Sequence[str],
        *,
        max_hints: int = 3,
    ) -> list[dict[str, str]]:
        if not self.database_path.is_file():
            return []
        with open_project_memory_database(self.database_path, readonly=True) as connection:
            return get_memory_hints_for_paths(
                connection,
                project_key=self.project_key,
                paths=paths,
                max_hints=max_hints,
                record_hit=False,
            )

    def maintain(
        self,
        *,
        index_database_path: Path | None = None,
        archive_task_days: int = 30,
        dry_run: bool = False,
        now_utc: str = "",
    ) -> dict[str, Any]:
        validation_payload: dict[str, Any] | None = None
        if index_database_path is not None and not dry_run:
            validation = self.validate_against_index(index_database_path)
            validation_payload = {
                "indexedAssetCount": validation.indexed_asset_count,
                "unrevisionedAssetCount": validation.unrevisioned_asset_count,
                "checkedRecordIds": list(validation.invalidation.checked_record_ids),
                "staleRecordIds": list(validation.invalidation.stale_record_ids),
                "reasons": validation.invalidation.reasons,
            }
        with open_project_memory_database(self.database_path) as connection:
            summary = maintain_project_memory(
                connection,
                project_key=self.project_key,
                archive_task_days=archive_task_days,
                dry_run=dry_run,
                now_utc=now_utc,
            )
        if validation_payload is not None:
            summary["indexValidation"] = validation_payload
        return summary

    def validate_against_index(self, index_database_path: Path) -> ProjectMemoryIndexValidation:
        resolved_index = index_database_path.expanduser().resolve()
        with open_database(
            resolved_index,
            readonly=True,
            migrate=False,
            immutable=True,
        ) as index_connection:
            index_project_key = get_metadata(index_connection, "project_key", "")
            if index_project_key != self.project_key:
                raise ProjectMemoryServiceError(
                    "memory-index-project-mismatch",
                    "The index database does not match the fixed Project Memory project.",
                    details={
                        "expectedProjectKey": self.project_key,
                        "actualProjectKey": index_project_key,
                    },
                )
            revision_rows = index_connection.execute(
                """
                SELECT asset_path, revision_value
                FROM assets
                WHERE revision_value <> ''
                ORDER BY asset_path
                """,
            ).fetchall()
            # A registry-only catalogue row exists in the index but carries no
            # revision. It must not read as "missing": the asset is there, the
            # comparison simply cannot decide it.
            unrevisioned_rows = index_connection.execute(
                """
                SELECT asset_path
                FROM assets
                WHERE revision_value IS NULL OR revision_value = ''
                ORDER BY asset_path
                """,
            ).fetchall()
        current_revisions = {str(row[0]): str(row[1]) for row in revision_rows}
        unrevisioned_asset_paths = tuple(
            str(row[0]) for row in unrevisioned_rows if row[0] and str(row[0]).strip()
        )
        with open_project_memory_database(self.database_path) as memory_connection:
            invalidation = invalidate_memory_revisions(
                memory_connection,
                project_key=self.project_key,
                current_revisions=current_revisions,
                unrevisioned_asset_paths=unrevisioned_asset_paths,
            )
        return ProjectMemoryIndexValidation(
            project_key=self.project_key,
            index_database_path=resolved_index,
            indexed_asset_count=len(current_revisions),
            invalidation=invalidation,
            unrevisioned_asset_count=len(unrevisioned_asset_paths),
        )

    def invalidate_asset_revision(
        self,
        asset_path: str,
        current_revision: str,
    ) -> RevisionInvalidationResult:
        if not self.database_path.exists():
            return RevisionInvalidationResult((), (), {}, {})
        with open_project_memory_database(self.database_path) as memory_connection:
            return invalidate_asset_revision(
                memory_connection,
                project_key=self.project_key,
                asset_path=asset_path,
                current_revision=current_revision,
            )

    def _assert_project_key(self, project_key: str, *, code: str) -> None:
        actual = project_key.strip() if isinstance(project_key, str) else ""
        if actual != self.project_key:
            raise ProjectMemoryServiceError(
                code,
                "Project Memory input does not match the fixed project.",
                details={"expectedProjectKey": self.project_key, "actualProjectKey": project_key},
            )

    def _assert_fixed_project(self, record: MemoryRecord) -> None:
        if record.project_key != self.project_key:
            raise ProjectMemoryServiceError(
                "memory-record-project-mismatch",
                "The Project Memory record belongs to another project.",
                details={
                    "expectedProjectKey": self.project_key,
                    "actualProjectKey": record.project_key,
                    "recordId": record.record_id,
                },
            )

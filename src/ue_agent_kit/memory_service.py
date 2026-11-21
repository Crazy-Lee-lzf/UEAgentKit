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
    ContextBudget,
    RecallBudget,
    build_memory_context,
    evidence_payload,
    expand_memory_node,
)
from .memory_distill import (
    DistillationBudget,
    DistillationResult,
    MemoryDistillationService,
)
from .memory_l0 import (
    MemoryEvidenceChain,
    MemoryEvidenceChainDraft,
    MemoryL0CaptureService,
    MemoryL0Event,
)
from .memory_tasks import TaskOutcomeDraft, build_task_outcome_record
from .memory_injection import (
    MemoryContextBuildResult,
    MemoryContextMaintenanceResult,
    build_memory_context_snapshot,
    get_injection_context,
    maintain_memory_context_snapshot,
)
from .memory_preflight import MemoryPreflightResult, preflight_memory_context
from .memory_vector import (
    get_shared_provider,
    hybrid_search_memory_records,
)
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
    MemoryRecord,
    MemoryRecordDraft,
    MemoryRecordType,
    MemoryScopeType,
    MemorySearchHit,
    MemoryStatus,
    RevisionInvalidationResult,
    confirm_memory_record,
    create_memory_record,
    get_memory_record,
    invalidate_memory_revisions,
    list_memory_records,
    mark_memory_record_superseded,
    open_project_memory_database,
    search_memory_records_bounded,
    update_memory_record,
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
    l0_event_count: int
    pending_l0_event_count: int
    evidence_chain_count: int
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

    ``retrieval_mode`` is ``fts`` or ``hybrid``. ``vector_fallback`` carries a
    stable reason code when vector mode was unavailable; it never contains
    exception text or model filesystem paths.
    """

    hits: tuple[MemorySearchHit, ...]
    retrieval_mode: str
    vector_available: bool
    vector_fallback: str
    query_embedding_count: int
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
            "vectorAvailable": self.vector_available,
            "vectorFallback": self.vector_fallback,
            "queryEmbeddingCount": self.query_embedding_count,
            "corpusEmbeddingCount": 0,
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
            l0_event_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM memory_l0_events WHERE project_key = ?",
                    (self.project_key,),
                ).fetchone()[0]
            )
            pending_l0_event_count = int(
                connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM memory_l0_events
                    WHERE project_key = ? AND distilled = 0
                    """,
                    (self.project_key,),
                ).fetchone()[0]
            )
            evidence_chain_count = int(
                connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM memory_evidence_chains
                    WHERE project_key = ?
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
                l0_event_count=l0_event_count,
                pending_l0_event_count=pending_l0_event_count,
                evidence_chain_count=evidence_chain_count,
                counts_by_type={str(row[0]): int(row[1]) for row in type_rows},
                counts_by_status={str(row[0]): int(row[1]) for row in status_rows},
            )

    def l0_capture_service(self, *, artifact_root: Path) -> MemoryL0CaptureService:
        return MemoryL0CaptureService(
            database_path=self.database_path,
            project_key=self.project_key,
            artifact_root=artifact_root,
        )

    def list_l0_events(
        self,
        *,
        event_kinds: Sequence[str] = (),
        change_set_id: str = "",
        distilled: bool | None = None,
        limit: int = 50,
    ) -> tuple[MemoryL0Event, ...]:
        return self.l0_capture_service(
            artifact_root=self.database_path.parent
        ).list_events(
            event_kinds=event_kinds,
            change_set_id=change_set_id,
            distilled=distilled,
            limit=limit,
        )

    def get_l0_event(self, event_id: str) -> MemoryL0Event:
        return self.l0_capture_service(
            artifact_root=self.database_path.parent
        ).get_event(event_id)

    def create_evidence_chain(
        self,
        draft: MemoryEvidenceChainDraft,
    ) -> MemoryEvidenceChain:
        return self.l0_capture_service(
            artifact_root=self.database_path.parent
        ).create_evidence_chain(draft)

    def get_evidence_chain(self, chain_id: str) -> MemoryEvidenceChain:
        return self.l0_capture_service(
            artifact_root=self.database_path.parent
        ).get_evidence_chain(chain_id)

    def list_evidence_chains(
        self,
        *,
        limit: int = 50,
    ) -> tuple[MemoryEvidenceChain, ...]:
        return self.l0_capture_service(
            artifact_root=self.database_path.parent
        ).list_evidence_chains(limit=limit)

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

    def get_record(self, record_id: str) -> MemoryRecord:
        with open_project_memory_database(self.database_path) as connection:
            record = get_memory_record(connection, record_id)
            self._assert_fixed_project(record)
            return record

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
    ) -> MemorySearchResult:
        """Explicit Memory Search: hybrid (FTS5 + optional vector + RRF) when the
        optional local vector stack is available, otherwise a deterministic FTS
        fallback with a stable reason code. Automatic Task Context recall never
        uses this method and stays FTS-only in M4."""
        with open_project_memory_database(self.database_path) as connection:
            provider, fallback_reason = get_shared_provider()
            if provider is None:
                outcome = search_memory_records_bounded(
                    connection,
                    project_key=self.project_key,
                    query=query,
                    record_types=record_types,
                    statuses=statuses,
                    scope_type=scope_type,
                    scope_key=scope_key,
                    limit=limit,
                )
                return MemorySearchResult(
                    hits=outcome.hits,
                    retrieval_mode=outcome.mode,
                    vector_available=False,
                    vector_fallback=fallback_reason,
                    query_embedding_count=0,
                    substring_fallback=outcome.mode == "cjk-substring",
                    scan_limited=outcome.truncated,
                    timed_out=outcome.timed_out,
                    scanned_records=outcome.scanned,
                    query_clipped=outcome.query_clipped,
                )
            outcome = hybrid_search_memory_records(
                connection,
                provider=provider,
                project_key=self.project_key,
                query=query,
                record_types=record_types,
                statuses=statuses,
                scope_type=scope_type,
                scope_key=scope_key,
                limit=limit,
            )
            return MemorySearchResult(
                hits=outcome.hits,
                retrieval_mode=outcome.retrieval_mode,
                vector_available=outcome.vector_available,
                vector_fallback=outcome.vector_fallback,
                query_embedding_count=outcome.query_embedding_count,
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
        """Model-free bounded record search for internal request paths.

        Uses FTS5 plus the bounded CJK literal-substring fallback; it never
        loads the optional vector model. Task Context risk/correlation metadata
        uses this method so automatic Task Context stays model-free, while
        Explicit Memory Search keeps using :meth:`search_records` (hybrid when
        available).
        """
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
            )
        return MemorySearchResult(
            hits=outcome.hits,
            retrieval_mode=outcome.mode,
            vector_available=False,
            vector_fallback="fts-only-internal-request-path",
            query_embedding_count=0,
            substring_fallback=outcome.mode == "cjk-substring",
            scan_limited=outcome.truncated,
            timed_out=outcome.timed_out,
            scanned_records=outcome.scanned,
            query_clipped=outcome.query_clipped,
        )

    def get_injection_context(
        self,
        *,
        query: str = "",
        asset_classes: Sequence[str] = (),
        index_snapshot_id: str = "",
    ) -> dict[str, Any]:
        """Read the current persisted L3/L2 snapshot for automatic injection.

        Request-path only: never distills, never loads a vector model, never
        rebuilds. Stale/missing snapshots return empty text with a stable reason.
        """
        with open_project_memory_database(self.database_path) as connection:
            return get_injection_context(
                connection,
                project_key=self.project_key,
                query=query,
                asset_classes=asset_classes,
                index_snapshot_id=index_snapshot_id,
            )

    def build_context(
        self,
        *,
        index_database: Path,
        max_l2_groups: int = 8,
        max_l3_entries: int = 48,
    ) -> MemoryContextBuildResult:
        """Offline deterministic L2/L3 snapshot build for this project."""
        return build_memory_context_snapshot(
            memory_database=self.database_path,
            project_key=self.project_key,
            index_database=index_database,
            max_l2_groups=max_l2_groups,
            max_l3_entries=max_l3_entries,
        )

    def maintain_context(
        self,
        *,
        index_database: Path,
        max_l2_groups: int = 8,
        max_l3_entries: int = 48,
        enabled: bool = False,
    ) -> MemoryContextMaintenanceResult:
        """Explicit, opt-in offline maintenance of the persisted context snapshot.

        This is not called by any request path. The caller must pass
        ``enabled=True`` (the CLI requires ``--enable-context-maintenance``).
        It only rebuilds when the stored source generation or index snapshot is
        stale, and leaves the previous snapshot intact on any failure.
        """
        return maintain_memory_context_snapshot(
            memory_database=self.database_path,
            project_key=self.project_key,
            index_database=index_database,
            max_l2_groups=max_l2_groups,
            max_l3_entries=max_l3_entries,
            enabled=enabled,
        )

    def preflight_context(
        self,
        *,
        index_database: Path,
        enabled: bool = False,
        include_text: bool = False,
        query: str = "",
    ) -> MemoryPreflightResult:
        """Explicit Session/Goal preflight: maintain, then bounded read-only L2/L3.

        The host must pass fixed Memory/Index paths and projectKey from its own
        configuration. ``include_text`` defaults to False so diagnostics do not
        carry sensitive L2/L3 text; a host that injects context must opt in and
        keep that text out of logs. ``query`` is optional Goal/task text for
        persisted L2 recipe matching only. No request path calls this method.
        """
        return preflight_memory_context(
            memory_database=self.database_path,
            index_database=index_database,
            project_key=self.project_key,
            enabled=enabled,
            include_text=include_text,
            query=query,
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
        record = self.get_record(record_id)
        return evidence_payload(record)

    def distillation_service(
        self,
        *,
        artifact_root: Path,
        index_database: Path,
        policy_path: Path,
        budget: DistillationBudget = DistillationBudget(),
    ) -> MemoryDistillationService:
        return MemoryDistillationService(
            memory_database=self.database_path,
            project_key=self.project_key,
            artifact_root=artifact_root,
            index_database=index_database,
            policy_path=policy_path,
            budget=budget,
        )

    def distill_l0(
        self,
        *,
        artifact_root: Path,
        index_database: Path,
        policy_path: Path,
        max_events: int = 100,
        budget: DistillationBudget = DistillationBudget(),
    ) -> DistillationResult:
        return self.distillation_service(
            artifact_root=artifact_root,
            index_database=index_database,
            policy_path=policy_path,
            budget=budget,
        ).distill(max_events=max_events)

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

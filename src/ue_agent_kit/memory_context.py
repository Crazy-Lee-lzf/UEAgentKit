from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Sequence

from .active_work import WorkItem, WorkStatus, list_work_items
from .memory_tree import (
    KnowledgeNode,
    expand_knowledge_tree,
    get_knowledge_node,
    get_knowledge_node_by_path,
    search_knowledge_nodes,
)
from .project_memory import (
    MemoryRecord,
    MemoryScopeType,
    MemoryStatus,
    get_memory_record,
    list_memory_aliases,
    search_memory_records_bounded,
)


MIN_CONTEXT_CHARS = 512
MAX_CONTEXT_CHARS = 100_000
MAX_CONTEXT_NODES = 100
MAX_CONTEXT_RECORDS = 200
MAX_CONTEXT_DEPTH = 16
RECALL_MAX_ITEMS = 5
RECALL_MAX_CONTENT_CHARS = 2_000
RECALL_MAX_ESTIMATED_TOKENS = 800
RECALL_DEADLINE_MS = 300
RECALL_PROGRESS_HANDLER_STEPS = 1_000
INJECTION_MAX_ESTIMATED_TOKENS = 800
INJECTION_MAX_CONTENT_CHARS = 3_200
INJECTION_L2_MAX_CONTENT_CHARS = 1_600
INJECTION_TITLE_MAX_CHARS = 160
INJECTION_L3_BODY_MAX_CHARS = 320
INJECTION_L2_BODY_MAX_CHARS = 240
INJECTION_CANDIDATE_POOL_LIMIT = 200
_INJECTABLE_RECORD_TYPES = (
    "projectRule",
    "knownIssue",
    "decisionRecord",
    "projectFact",
)
_L3_RECORD_TYPES = frozenset({"projectRule", "knownIssue", "decisionRecord"})
_INJECTION_TYPE_PRIORITY = {
    "projectRule": 4,
    "knownIssue": 3,
    "decisionRecord": 2,
    "projectFact": 1,
}
_INJECTION_TOKEN_SPLIT = re.compile(r"[\s,，。;；:：!！?？、/.\-_]+")
DEFAULT_CONTEXT_STATUSES = (
    MemoryStatus.VALID,
    MemoryStatus.UNVERIFIED,
    MemoryStatus.CONFLICTED,
)
ACTIVE_WORK_STATUSES = (
    WorkStatus.PLANNED,
    WorkStatus.IN_PROGRESS,
    WorkStatus.BLOCKED,
)


@dataclass(frozen=True)
class ContextBudget:
    max_chars: int = 8_000
    max_nodes: int = 12
    max_records: int = 20
    max_depth: int = 2

    def validated(self) -> ContextBudget:
        if isinstance(self.max_chars, bool) or not isinstance(self.max_chars, int):
            raise ValueError("max_chars must be an integer.")
        if self.max_chars < MIN_CONTEXT_CHARS or self.max_chars > MAX_CONTEXT_CHARS:
            raise ValueError(
                f"max_chars must be between {MIN_CONTEXT_CHARS} and {MAX_CONTEXT_CHARS}."
            )
        if isinstance(self.max_nodes, bool) or not isinstance(self.max_nodes, int):
            raise ValueError("max_nodes must be an integer.")
        if self.max_nodes < 1 or self.max_nodes > MAX_CONTEXT_NODES:
            raise ValueError(f"max_nodes must be between 1 and {MAX_CONTEXT_NODES}.")
        if isinstance(self.max_records, bool) or not isinstance(self.max_records, int):
            raise ValueError("max_records must be an integer.")
        if self.max_records < 0 or self.max_records > MAX_CONTEXT_RECORDS:
            raise ValueError(f"max_records must be between 0 and {MAX_CONTEXT_RECORDS}.")
        if isinstance(self.max_depth, bool) or not isinstance(self.max_depth, int):
            raise ValueError("max_depth must be an integer.")
        if self.max_depth < 0 or self.max_depth > MAX_CONTEXT_DEPTH:
            raise ValueError(f"max_depth must be between 0 and {MAX_CONTEXT_DEPTH}.")
        return self


@dataclass(frozen=True)
class RecallBudget:
    """Hard server-side ceilings for automatic Memory recall.

    Automatic recall includes `ue_memory_get_context` and the Memory section
    of Task Context. Explicit progressive reads such as `ue_memory_expand_node`
    remain bounded by :class:ContextBudget and are not capped by these values.
    """

    max_items: int = RECALL_MAX_ITEMS
    max_content_chars: int = RECALL_MAX_CONTENT_CHARS
    max_estimated_tokens: int = RECALL_MAX_ESTIMATED_TOKENS
    deadline_ms: int = RECALL_DEADLINE_MS

    def effective(self) -> RecallBudget:
        """Return a normalized budget that can only tighten the frozen ceilings."""
        if isinstance(self.max_items, bool) or not isinstance(self.max_items, int):
            raise ValueError("max_items must be an integer.")
        if self.max_items < 0:
            raise ValueError("max_items must not be negative.")
        if isinstance(self.max_content_chars, bool) or not isinstance(self.max_content_chars, int):
            raise ValueError("max_content_chars must be an integer.")
        if self.max_content_chars < 0:
            raise ValueError("max_content_chars must not be negative.")
        if isinstance(self.max_estimated_tokens, bool) or not isinstance(self.max_estimated_tokens, int):
            raise ValueError("max_estimated_tokens must be an integer.")
        if self.max_estimated_tokens < 0:
            raise ValueError("max_estimated_tokens must not be negative.")
        if isinstance(self.deadline_ms, bool) or not isinstance(self.deadline_ms, int):
            raise ValueError("deadline_ms must be an integer.")
        if self.deadline_ms < 1:
            raise ValueError("deadline_ms must be at least 1.")
        return RecallBudget(
            max_items=min(self.max_items, RECALL_MAX_ITEMS),
            max_content_chars=min(self.max_content_chars, RECALL_MAX_CONTENT_CHARS),
            max_estimated_tokens=min(self.max_estimated_tokens, RECALL_MAX_ESTIMATED_TOKENS),
            deadline_ms=min(self.deadline_ms, RECALL_DEADLINE_MS),
        )



def validate_detail_level(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("detail_level must be an integer between 0 and 4.")
    if value < 0 or value > 4:
        raise ValueError("detail_level must be an integer between 0 and 4.")
    return value

def estimate_tokens(character_count: int) -> int:
    if character_count <= 0:
        return 0
    return math.ceil(character_count / 4)


def _serialized_chars(value: Any) -> int:
    return len(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def _summary_line(value: str, limit: int = 160) -> str:
    normalized = " ".join(value.split())
    if len(normalized) <= limit:
        return normalized
    return normalized[: max(0, limit - 1)].rstrip() + "…"


def _record_payload(record: MemoryRecord, detail_level: int) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "recordId": record.record_id,
        "recordType": record.record_type.value,
        "subjectKey": record.subject_key,
        "title": record.title,
        "status": record.status.value,
        "nodeId": record.node_id,
        "summary": _summary_line(record.body),
    }
    if detail_level >= 3:
        payload.update(
            {
                "body": record.body,
                "sourceKind": record.source_kind.value,
                "confidence": record.confidence,
                "contentSha256": record.content_sha256,
                "createdAtUtc": record.created_at_utc,
                "observedAtUtc": record.observed_at_utc,
                "updatedAtUtc": record.updated_at_utc,
                "supersededByRecordId": record.superseded_by_record_id,
                "scopes": [
                    {
                        "scopeType": MemoryScopeType(scope.scope_type).value,
                        "scopeKey": scope.scope_key,
                        "details": scope.details,
                    }
                    for scope in record.scopes
                ],
                "relations": [
                    {
                        "relationKind": relation.relation_kind.value,
                        "targetRecordId": relation.target_record_id,
                        "createdAtUtc": relation.created_at_utc,
                        "details": relation.details,
                    }
                    for relation in record.relations
                ],
                "details": record.details,
            }
        )
    if detail_level >= 4:
        payload["evidence"] = {
            "sourceKind": record.source_kind.value,
            "sourceRef": record.source_ref,
            "confidence": record.confidence,
            "evidenceSha256": record.evidence_sha256,
            "revisionSet": [
                {
                    "assetPath": revision.asset_path,
                    "revision": revision.revision,
                    "revisionStable": revision.revision_stable,
                }
                for revision in record.revision_set
            ],
            "artifacts": [
                {
                    "artifactKind": artifact.artifact_kind,
                    "artifactRef": artifact.artifact_ref,
                    "details": artifact.details,
                }
                for artifact in record.artifacts
            ],
        }
    return payload


def evidence_payload(record: MemoryRecord) -> dict[str, Any]:
    return {
        "recordId": record.record_id,
        "projectKey": record.project_key,
        "recordType": record.record_type.value,
        "title": record.title,
        "status": record.status.value,
        "nodeId": record.node_id,
        "contentSha256": record.content_sha256,
        "evidenceSha256": record.evidence_sha256,
        "source": {
            "sourceKind": record.source_kind.value,
            "sourceRef": record.source_ref,
            "confidence": record.confidence,
            "observedAtUtc": record.observed_at_utc,
        },
        "revisionSet": [
            {
                "assetPath": revision.asset_path,
                "revision": revision.revision,
                "revisionStable": revision.revision_stable,
            }
            for revision in record.revision_set
        ],
        "artifacts": [
            {
                "artifactKind": artifact.artifact_kind,
                "artifactRef": artifact.artifact_ref,
                "details": artifact.details,
            }
            for artifact in record.artifacts
        ],
    }


def _work_payload(work: WorkItem, detail_level: int) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "workItemId": work.work_item_id,
        "title": work.title,
        "status": work.status.value,
        "priority": work.priority,
        "nextAction": work.next_action,
    }
    if detail_level >= 1:
        payload.update(
            {
                "description": work.description,
                "blockedReason": work.blocked_reason,
                "owner": work.owner,
                "updatedAtUtc": work.updated_at_utc,
            }
        )
    if detail_level >= 2:
        payload.update(
            {
                "nodeIds": list(work.node_ids),
                "assetPaths": list(work.asset_paths),
                "todos": [
                    {
                        "todoId": todo.todo_id,
                        "text": todo.text,
                        "createdAtUtc": todo.created_at_utc,
                        "completedAtUtc": todo.completed_at_utc,
                    }
                    for todo in work.todos
                ],
                "details": work.details,
            }
        )
    return payload


def _node_counts(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    node_id: str,
) -> tuple[int, tuple[str, ...]]:
    child_count = int(
        connection.execute(
            "SELECT COUNT(*) FROM knowledge_nodes WHERE project_key = ? AND parent_node_id = ?",
            (project_key, node_id),
        ).fetchone()[0]
    )
    rows = connection.execute(
        """
        SELECT DISTINCT work.status
        FROM active_work_node_links AS link
        JOIN active_work_items AS work ON work.work_item_id = link.work_item_id
        WHERE work.project_key = ?
          AND link.node_id = ?
          AND work.status IN ('planned', 'in_progress', 'blocked')
        ORDER BY work.status
        """,
        (project_key, node_id),
    ).fetchall()
    return child_count, tuple(str(row[0]) for row in rows)


def _node_payload(
    connection: sqlite3.Connection,
    *,
    node: KnowledgeNode,
    depth: int,
    detail_level: int,
    record_ids: Sequence[str],
) -> dict[str, Any]:
    child_count, work_statuses = _node_counts(
        connection,
        project_key=node.project_key,
        node_id=node.node_id,
    )
    payload: dict[str, Any] = {
        "nodeId": node.node_id,
        "path": node.path,
        "parentNodeId": node.parent_node_id,
        "nodeType": node.node_type.value,
        "title": node.title,
        "summaryLine": _summary_line(node.summary),
        "depth": depth,
        "childCount": child_count,
        "hasActiveWork": bool(work_statuses),
        "activeWorkStatuses": list(work_statuses),
    }
    if detail_level >= 1:
        payload["summary"] = node.summary
    if detail_level >= 2:
        payload.update(
            {
                "implementationOverview": str(node.details.get("implementationOverview", "")),
                "recordIds": list(record_ids),
                "details": node.details,
            }
        )
    return payload


def _project_profile(connection: sqlite3.Connection, project_key: str) -> dict[str, Any]:
    root = connection.execute(
        "SELECT title, summary FROM knowledge_nodes WHERE project_key = ? AND path = '/project'",
        (project_key,),
    ).fetchone()
    node_count = int(
        connection.execute(
            "SELECT COUNT(*) FROM knowledge_nodes WHERE project_key = ?",
            (project_key,),
        ).fetchone()[0]
    )
    record_count = int(
        connection.execute(
            "SELECT COUNT(*) FROM memory_records WHERE project_key = ?",
            (project_key,),
        ).fetchone()[0]
    )
    active_work_count = int(
        connection.execute(
            """
            SELECT COUNT(*)
            FROM active_work_items
            WHERE project_key = ? AND status IN ('planned', 'in_progress', 'blocked')
            """,
            (project_key,),
        ).fetchone()[0]
    )
    return {
        "projectKey": project_key,
        "title": str(root[0]) if root is not None else project_key,
        "summary": _summary_line(str(root[1])) if root is not None else "",
        "rootPath": "/project",
        "nodeCount": node_count,
        "recordCount": record_count,
        "activeWorkCount": active_work_count,
    }


def _record_ids_by_node(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    node_ids: Sequence[str],
    statuses: Sequence[MemoryStatus] = DEFAULT_CONTEXT_STATUSES,
    limit: int,
) -> tuple[str, ...]:
    if not node_ids or limit <= 0:
        return ()
    normalized_statuses = [status.value for status in statuses]
    rows = connection.execute(
        "SELECT record_id FROM memory_records WHERE project_key = ? AND node_id IN ("
        + ",".join("?" for _ in node_ids)
        + ") AND status IN ("
        + ",".join("?" for _ in normalized_statuses)
        + ") ORDER BY updated_at_utc DESC, record_id LIMIT ?",
        [project_key, *node_ids, *normalized_statuses, limit],
    ).fetchall()
    return tuple(str(row[0]) for row in rows)


def _record_ids_by_assets(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    asset_paths: Sequence[str],
    limit: int,
) -> tuple[str, ...]:
    if not asset_paths or limit <= 0:
        return ()
    placeholders = ",".join("?" for _ in asset_paths)
    rows = connection.execute(
        "SELECT record.record_id "
        "FROM memory_records AS record "
        "WHERE record.project_key = ? "
        "AND record.status IN ('valid', 'unverified', 'conflicted') "
        "AND ("
        "EXISTS (SELECT 1 FROM memory_scopes AS scope "
        "WHERE scope.record_id = record.record_id "
        "AND scope.scope_type = 'asset' AND scope.scope_key IN ("
        + placeholders
        + ")) OR EXISTS (SELECT 1 FROM memory_revisions AS revision "
        "WHERE revision.record_id = record.record_id AND revision.asset_path IN ("
        + placeholders
        + "))) "
        "ORDER BY record.updated_at_utc DESC, record.record_id LIMIT ?",
        [project_key, *asset_paths, *asset_paths, limit],
    ).fetchall()
    return tuple(str(row[0]) for row in rows)


def _query_record_ids(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    query: str,
    limit: int,
) -> tuple[str, ...]:
    if not query or limit <= 0:
        return ()
    try:
        outcome = search_memory_records_bounded(
            connection,
            project_key=project_key,
            query=query,
            statuses=DEFAULT_CONTEXT_STATUSES,
            limit=min(limit, 100),
            scan_limit=1_000,
            deadline_ms=100,
        )
    except ValueError:
        return ()
    return tuple(hit.record.record_id for hit in outcome.hits)


def _ordered_unique(values: Sequence[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return tuple(result)


def _nodes_by_assets(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    asset_paths: Sequence[str],
    limit: int,
) -> tuple[KnowledgeNode, ...]:
    if not asset_paths or limit <= 0:
        return ()
    placeholders = ",".join("?" for _ in asset_paths)
    rows = connection.execute(
        "SELECT DISTINCT matched.node_id FROM ("
        "SELECT record.node_id AS node_id FROM memory_records AS record "
        "WHERE record.project_key = ? AND record.node_id IS NOT NULL "
        "AND record.status IN ('valid', 'unverified', 'conflicted') AND ("
        "EXISTS (SELECT 1 FROM memory_scopes AS scope "
        "WHERE scope.record_id = record.record_id "
        "AND scope.scope_type = 'asset' AND scope.scope_key IN ("
        + placeholders
        + ")) OR EXISTS (SELECT 1 FROM memory_revisions AS revision "
        "WHERE revision.record_id = record.record_id AND revision.asset_path IN ("
        + placeholders
        + "))) UNION SELECT node_link.node_id AS node_id "
        "FROM active_work_node_links AS node_link "
        "JOIN active_work_items AS work ON work.work_item_id = node_link.work_item_id "
        "JOIN active_work_asset_links AS asset_link ON asset_link.work_item_id = work.work_item_id "
        "WHERE work.project_key = ? AND work.status IN ('planned', 'in_progress', 'blocked') "
        "AND asset_link.asset_path IN ("
        + placeholders
        + ")) AS matched "
        "JOIN knowledge_nodes AS node ON node.node_id = matched.node_id "
        "WHERE node.project_key = ? ORDER BY length(node.path), node.path LIMIT ?",
        [project_key, *asset_paths, *asset_paths, project_key, *asset_paths, project_key, limit],
    ).fetchall()
    return tuple(
        get_knowledge_node(connection, node_id=str(row[0]), project_key=project_key) for row in rows
    )


def _nodes_for_context(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    query: str,
    node_path: str,
    asset_paths: Sequence[str],
    max_nodes: int,
    max_depth: int,
    state: dict[str, Any] | None = None,
    allow_root_fallback: bool = True,
) -> tuple[tuple[KnowledgeNode, int], ...]:
    if state is not None and state.get("deadlineExceeded"):
        return ()
    if node_path:
        return expand_knowledge_tree(
            connection,
            project_key=project_key,
            path=node_path,
            max_depth=max_depth,
            max_nodes=max_nodes,
        )
    candidates: list[KnowledgeNode] = []
    if state is not None and state.get("deadlineExceeded"):
        return ()
    if query:
        candidates.extend(
            search_knowledge_nodes(
                connection,
                project_key=project_key,
                query=query,
                limit=max_nodes,
            )
        )
    if state is not None and state.get("deadlineExceeded"):
        return tuple((candidate, candidate.path.count("/") - 1) for candidate in candidates[:max_nodes])
    if asset_paths and len(candidates) < max_nodes:
        candidates.extend(
            _nodes_by_assets(
                connection,
                project_key=project_key,
                asset_paths=asset_paths,
                limit=max_nodes - len(candidates),
            )
        )
    if state is not None and state.get("deadlineExceeded"):
        return tuple((candidate, candidate.path.count("/") - 1) for candidate in candidates[:max_nodes])
    if candidates:
        unique: dict[str, KnowledgeNode] = {}
        for node in candidates:
            unique.setdefault(node.node_id, node)
        return tuple(
            (node, node.path.count("/") - 1) for node in list(unique.values())[:max_nodes]
        )
    if not allow_root_fallback:
        return ()
    try:
        root = get_knowledge_node_by_path(
            connection,
            project_key=project_key,
            path="/project",
        )
    except KeyError:
        return ()
    return ((root, 0),)


def _related_work_items(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    node_ids: Sequence[str],
    asset_paths: Sequence[str],
    query: str,
    limit: int,
    state: dict[str, Any] | None = None,
) -> tuple[WorkItem, ...]:
    batches: list[tuple[WorkItem, ...]] = []
    if state is not None and state.get("deadlineExceeded"):
        return ()
    if node_ids:
        batches.append(
            list_work_items(
                connection,
                project_key=project_key,
                statuses=ACTIVE_WORK_STATUSES,
                node_ids=node_ids,
                limit=limit,
            )
        )
    if asset_paths:
        batches.append(
            list_work_items(
                connection,
                project_key=project_key,
                statuses=ACTIVE_WORK_STATUSES,
                asset_paths=asset_paths,
                limit=limit,
            )
        )
    if query:
        batches.append(
            list_work_items(
                connection,
                project_key=project_key,
                statuses=ACTIVE_WORK_STATUSES,
                query=query,
                limit=limit,
            )
        )
    if state is not None and state.get("deadlineExceeded"):
        return ()
    if not batches:
        batches.append(
            list_work_items(
                connection,
                project_key=project_key,
                statuses=ACTIVE_WORK_STATUSES,
                limit=limit,
            )
        )
    unique: dict[str, WorkItem] = {}
    for batch in batches:
        for work in batch:
            unique.setdefault(work.work_item_id, work)
    items = list(unique.values())
    items.sort(key=lambda work: work.work_item_id)
    items.sort(key=lambda work: work.updated_at_utc, reverse=True)
    items.sort(key=lambda work: work.priority, reverse=True)
    return tuple(items[:limit])


def _append_with_budget(
    response: dict[str, Any],
    *,
    collection: str,
    item: dict[str, Any],
    max_chars: int,
) -> bool:
    response[collection].append(item)
    if _serialized_chars(response) <= max_chars:
        return True
    response[collection].pop()
    return False


def _set_usage(response: dict[str, Any]) -> int:
    response.setdefault("usage", {"usedChars": 0, "estimatedTokens": 0})
    for _ in range(8):
        used_chars = _serialized_chars(response)
        usage = {
            "usedChars": used_chars,
            "estimatedTokens": estimate_tokens(used_chars),
        }
        if response["usage"] == usage:
            return used_chars
        response["usage"] = usage
    return _serialized_chars(response)


def _add_next_action(response: dict[str, Any], action: dict[str, Any]) -> None:
    reason = action.get("reason", "")
    if any(item.get("reason") == reason for item in response["nextActions"]):
        return
    response["nextActions"].append(action)


def _finalize_context_budget(response: dict[str, Any], max_chars: int) -> dict[str, Any]:
    while _set_usage(response) > max_chars:
        response["truncated"] = True
        if response["records"]:
            removed = response["records"].pop()
            _add_next_action(
                response,
                {
                    "tool": (
                        "ue_memory(action=\"get_evidence\")"
                        if response["detailLevel"] >= 3
                        else "ue_memory(action=\"get\")"
                    ),
                    "reason": "record-budget-truncated",
                    "arguments": {"record_id": removed["recordId"]},
                },
            )
            continue
        if response["activeWork"]:
            removed = response["activeWork"].pop()
            _add_next_action(
                response,
                {
                    "tool": "ue_memory_write",
                    "reason": "active-work-budget-truncated",
                    "arguments": {
                        "action": "get",
                        "payload": {"workItemId": removed["workItemId"]},
                    },
                },
            )
            continue
        if response["nodes"]:
            removed = response["nodes"].pop()
            _add_next_action(
                response,
                {
                    "tool": "ue_memory",
                    "reason": "node-budget-truncated",
                    "arguments": {
                        "action": "expand_node",
                        "path": removed["path"],
                        "detail_level": response["detailLevel"],
                    },
                },
            )
            continue
        if len(response["nextActions"]) > 1:
            response["nextActions"].pop()
            continue
        if response["projectProfile"].get("summary"):
            response["projectProfile"]["summary"] = ""
            continue
        if "tokenEstimateRule" in response["budget"]:
            response["budget"].pop("tokenEstimateRule")
            continue
        raise ValueError("max_chars is too small for the fixed context response envelope.")
    _set_usage(response)
    return response


def _recalled_item_count(response: dict[str, Any]) -> int:
    return len(response.get("nodes", [])) + len(response.get("activeWork", [])) + len(response.get("records", []))


def _recalled_content_chars(response: dict[str, Any]) -> int:
    if _recalled_item_count(response) == 0:
        return 0
    return _serialized_chars(
        {
            "nodes": response.get("nodes", []),
            "activeWork": response.get("activeWork", []),
            "records": response.get("records", []),
        }
    )


def _finalize_recall_budget(
    response: dict[str, Any],
    limits: RecallBudget,
) -> dict[str, Any]:
    """Trim an automatic recall context to the hard M1 item/content/token ceilings.

    The structured envelope is preserved; only recalled items (nodes + activeWork
    + records) are trimmed. Trimming follows deterministic insertion order:
    records last, then active work, then nodes. The final estimated token count
    covers the complete structured context envelope.
    """
    reasons: list[str] = response.setdefault("truncationReasons", [])
    if _recalled_item_count(response) > limits.max_items:
        response["truncated"] = True
        if "recall-item-budget-truncated" not in reasons:
            reasons.append("recall-item-budget-truncated")
        while _recalled_item_count(response) > limits.max_items:
            if response["records"]:
                removed = response["records"].pop()
                _add_next_action(
                    response,
                    {
                        "tool": "ue_memory",
                        "reason": "recall-item-budget-truncated",
                        "arguments": {"action": "get_evidence" if response["detailLevel"] >= 3 else "get", "record_id": removed["recordId"]},
                    },
                )
                continue
            if response["activeWork"]:
                removed = response["activeWork"].pop()
                _add_next_action(
                    response,
                    {
                        "tool": "ue_memory_write",
                        "reason": "recall-item-budget-truncated",
                        "arguments": {
                            "action": "get",
                            "payload": {"workItemId": removed["workItemId"]},
                        },
                    },
                )
                continue
            if response["nodes"]:
                removed = response["nodes"].pop()
                _add_next_action(
                    response,
                    {
                        "tool": "ue_memory",
                        "reason": "recall-item-budget-truncated",
                        "arguments": {
                            "action": "expand_node",
                            "path": removed["path"],
                            "detail_level": response["detailLevel"],
                        },
                    },
                )
                continue
            break

    if _recalled_content_chars(response) > limits.max_content_chars:
        response["truncated"] = True
        if "recall-content-budget-truncated" not in reasons:
            reasons.append("recall-content-budget-truncated")
        while _recalled_content_chars(response) > limits.max_content_chars:
            if response["records"]:
                removed = response["records"].pop()
                _add_next_action(
                    response,
                    {
                        "tool": "ue_memory",
                        "reason": "recall-content-budget-truncated",
                        "arguments": {"action": "get_evidence" if response["detailLevel"] >= 3 else "get", "record_id": removed["recordId"]},
                    },
                )
                continue
            if response["activeWork"]:
                removed = response["activeWork"].pop()
                _add_next_action(
                    response,
                    {
                        "tool": "ue_memory_write",
                        "reason": "recall-content-budget-truncated",
                        "arguments": {
                            "action": "get",
                            "payload": {"workItemId": removed["workItemId"]},
                        },
                    },
                )
                continue
            if response["nodes"]:
                removed = response["nodes"].pop()
                _add_next_action(
                    response,
                    {
                        "tool": "ue_memory",
                        "reason": "recall-content-budget-truncated",
                        "arguments": {
                            "action": "expand_node",
                            "path": removed["path"],
                            "detail_level": response["detailLevel"],
                        },
                    },
                )
                continue
            break

    # Keep the final complete envelope within the estimated-token ceiling. The
    # accounting fields themselves are part of that envelope, so settle them before
    # evaluating the cap and after every deterministic trim.
    if _set_recall_usage(response) > limits.max_estimated_tokens:
        response["truncated"] = True
        if "recall-token-budget-truncated" not in reasons:
            reasons.append("recall-token-budget-truncated")
        while _set_recall_usage(response) > limits.max_estimated_tokens:
            if response["records"]:
                removed = response["records"].pop()
                _add_next_action(
                    response,
                    {
                        "tool": "ue_memory",
                        "reason": "recall-token-budget-truncated",
                        "arguments": {"action": "get_evidence" if response["detailLevel"] >= 3 else "get", "record_id": removed["recordId"]},
                    },
                )
                continue
            if response["activeWork"]:
                removed = response["activeWork"].pop()
                _add_next_action(
                    response,
                    {
                        "tool": "ue_memory_write",
                        "reason": "recall-token-budget-truncated",
                        "arguments": {
                            "action": "get",
                            "payload": {"workItemId": removed["workItemId"]},
                        },
                    },
                )
                continue
            if response["nodes"]:
                removed = response["nodes"].pop()
                _add_next_action(
                    response,
                    {
                        "tool": "ue_memory",
                        "reason": "recall-token-budget-truncated",
                        "arguments": {
                            "action": "expand_node",
                            "path": removed["path"],
                            "detail_level": response["detailLevel"],
                        },
                    },
                )
                continue
            if response["nextActions"]:
                response["nextActions"].pop()
                continue
            break
    _set_recall_usage(response)
    return response

def _set_recall_usage(response: dict[str, Any]) -> int:
    """Set exact final-envelope recall metrics and return estimated tokens.

    `usage` and the top-level `estimatedTokens` field are part of the serialized
    response, so they are iterated to a stable value instead of being computed
    before the accounting fields are added.
    """
    response["recalledItemCount"] = _recalled_item_count(response)
    response["contentChars"] = _recalled_content_chars(response)
    response.setdefault("estimatedTokens", 0)
    for _ in range(12):
        _set_usage(response)
        estimated = int(response["usage"]["estimatedTokens"])
        if response["estimatedTokens"] == estimated:
            return estimated
        response["estimatedTokens"] = estimated
    _set_usage(response)
    response["estimatedTokens"] = int(response["usage"]["estimatedTokens"])
    _set_usage(response)
    return int(response["usage"]["estimatedTokens"])


def _install_deadline_handler(
    connection: sqlite3.Connection,
    deadline_seconds: float,
    state: dict[str, Any],
) -> None:
    def progress_handler() -> int:
        if state.get("deadlineExceeded"):
            return 1
        if time.monotonic() > deadline_seconds:
            state["deadlineExceeded"] = True
            return 1
        return 0

    connection.set_progress_handler(progress_handler, RECALL_PROGRESS_HANDLER_STEPS)


def _recall_budget_payload(requested: RecallBudget, effective: RecallBudget) -> dict[str, Any]:
    return {
        "requested": {
            "maxItems": requested.max_items,
            "maxContentChars": requested.max_content_chars,
            "maxEstimatedTokens": requested.max_estimated_tokens,
            "deadlineMs": requested.deadline_ms,
        },
        "effective": {
            "maxItems": effective.max_items,
            "maxContentChars": effective.max_content_chars,
            "maxEstimatedTokens": effective.max_estimated_tokens,
            "deadlineMs": effective.deadline_ms,
        },
    }


def _deadline_truncated_response(
    *,
    project_key: str,
    detail_level: int,
    requested_limits: RecallBudget,
    effective_limits: RecallBudget,
    context_budget: ContextBudget,
    query: str,
    node_path: str,
    asset_paths: Sequence[str],
    elapsed_ms: float,
) -> dict[str, Any]:
    """Return an empty bounded recall with explicit deadline truncation metadata."""
    response: dict[str, Any] = {
        "schemaVersion": "1.0",
        "projectProfile": {"projectKey": project_key, "title": project_key, "summary": "", "rootPath": "/project"},
        "detailLevel": detail_level,
        "budget": {
            "maxChars": context_budget.max_chars,
            "maxNodes": context_budget.max_nodes,
            "maxRecords": context_budget.max_records,
            "maxDepth": context_budget.max_depth,
            "tokenEstimateRule": "approximately 4 chars per token",
        },
        "nodes": [],
        "activeWork": [],
        "records": [],
        "truncated": True,
        "truncationReasons": ["recall-deadline"],
        "nextActions": [],
        "usage": {"usedChars": 0, "estimatedTokens": 0},
        "recallBudget": _recall_budget_payload(requested_limits, effective_limits),
    }
    response["elapsedMs"] = round(elapsed_ms, 3)
    _set_recall_usage(response)
    return response

def build_memory_context(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    query: str = "",
    node_path: str = "",
    asset_paths: Sequence[str] = (),
    detail_level: int = 1,
    budget: ContextBudget = ContextBudget(),
    recall_budget: RecallBudget | None = None,
    start_deadline: float | None = None,
) -> dict[str, Any]:
    normalized_project = project_key.strip() if isinstance(project_key, str) else ""
    if not normalized_project:
        raise ValueError("project_key must be a non-empty string.")
    if not isinstance(query, str):
        raise ValueError("query must be a string.")
    if not isinstance(node_path, str):
        raise ValueError("node_path must be a string.")
    normalized_assets: list[str] = []
    seen_assets: set[str] = set()
    for index, asset_path in enumerate(asset_paths):
        if not isinstance(asset_path, str) or not asset_path.strip().startswith("/Game/"):
            raise ValueError(f"asset_paths[{index}] must start with /Game/.")
        normalized_asset = asset_path.strip()
        if normalized_asset in seen_assets:
            raise ValueError("asset_paths must not contain duplicates.")
        seen_assets.add(normalized_asset)
        normalized_assets.append(normalized_asset)
    level = validate_detail_level(detail_level)
    limits = budget.validated()
    recall_limits = recall_budget.effective() if recall_budget is not None else None

    state: dict[str, Any] = {"deadlineExceeded": False}
    started = time.perf_counter()
    if recall_limits is not None:
        deadline_seconds = (
            start_deadline
            if start_deadline is not None
            else time.monotonic() + recall_limits.deadline_ms / 1000.0
        )
        _install_deadline_handler(connection, deadline_seconds, state)
        if time.monotonic() > deadline_seconds:
            state["deadlineExceeded"] = True

    try:
        if recall_limits is not None and not query.strip() and not node_path.strip() and not normalized_assets:
            node_pairs = ()
        else:
            node_pairs = _nodes_for_context(
                connection,
                project_key=normalized_project,
                query=query.strip(),
                node_path=node_path.strip(),
                asset_paths=normalized_assets,
                max_nodes=limits.max_nodes,
                max_depth=limits.max_depth,
                state=state,
                allow_root_fallback=recall_limits is None,
            )
        if recall_limits is not None and state.get("deadlineExceeded"):
            return _deadline_truncated_response(
                project_key=normalized_project,
                detail_level=level,
                requested_limits=recall_budget,
                effective_limits=recall_limits,
                context_budget=limits,
                query=query,
                node_path=node_path,
                asset_paths=normalized_assets,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
            )
        node_ids = tuple(node.node_id for node, _ in node_pairs)
        record_ids = _ordered_unique(
            [
                *_record_ids_by_node(
                    connection,
                    project_key=normalized_project,
                    node_ids=node_ids,
                    limit=limits.max_records,
                ),
                *_record_ids_by_assets(
                    connection,
                    project_key=normalized_project,
                    asset_paths=normalized_assets,
                    limit=limits.max_records,
                ),
                *_query_record_ids(
                    connection,
                    project_key=normalized_project,
                    query=query.strip(),
                    limit=limits.max_records,
                ),
            ]
        )[: limits.max_records]
        if recall_limits is not None and state.get("deadlineExceeded"):
            return _deadline_truncated_response(
                project_key=normalized_project,
                detail_level=level,
                requested_limits=recall_budget,
                effective_limits=recall_limits,
                context_budget=limits,
                query=query,
                node_path=node_path,
                asset_paths=normalized_assets,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
            )
        records = [get_memory_record(connection, record_id) for record_id in record_ids]
        records_by_node: dict[str, list[str]] = {}
        for record in records:
            if record.node_id:
                records_by_node.setdefault(record.node_id, []).append(record.record_id)

        work_items = _related_work_items(
            connection,
            project_key=normalized_project,
            node_ids=node_ids,
            asset_paths=normalized_assets,
            query=query.strip(),
            limit=min(50, limits.max_nodes + limits.max_records + 5),
            state=state,
        )
        if recall_limits is not None and state.get("deadlineExceeded"):
            return _deadline_truncated_response(
                project_key=normalized_project,
                detail_level=level,
                requested_limits=recall_budget,
                effective_limits=recall_limits,
                context_budget=limits,
                query=query,
                node_path=node_path,
                asset_paths=normalized_assets,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
            )

        response: dict[str, Any] = {
            "schemaVersion": "1.0",
            "projectProfile": _project_profile(connection, normalized_project),
            "detailLevel": level,
            "budget": {
                "maxChars": limits.max_chars,
                "maxNodes": limits.max_nodes,
                "maxRecords": limits.max_records,
                "maxDepth": limits.max_depth,
                "tokenEstimateRule": "approximately 4 chars per token",
            },
            "nodes": [],
            "activeWork": [],
            "records": [],
            "truncated": False,
            "truncationReasons": [],
            "nextActions": [],
            "usage": {"usedChars": 0, "estimatedTokens": 0},
        }
        if recall_limits is not None:
            response["recallBudget"] = _recall_budget_payload(recall_budget, recall_limits)

        omitted_node_path = ""
        for node, depth in node_pairs:
            if recall_limits is not None and state.get("deadlineExceeded"):
                break
            item = _node_payload(
                connection,
                node=node,
                depth=depth,
                detail_level=level,
                record_ids=records_by_node.get(node.node_id, ()),
            )
            if not _append_with_budget(
                response,
                collection="nodes",
                item=item,
                max_chars=limits.max_chars,
            ):
                omitted_node_path = node.path
                response["truncated"] = True
                break

        omitted_work_id = ""
        for work in work_items:
            if recall_limits is not None and state.get("deadlineExceeded"):
                break
            item = _work_payload(work, level)
            if not _append_with_budget(
                response,
                collection="activeWork",
                item=item,
                max_chars=limits.max_chars,
            ):
                omitted_work_id = work.work_item_id
                response["truncated"] = True
                break

        omitted_record_id = ""
        if level >= 2:
            for record in records:
                if recall_limits is not None and state.get("deadlineExceeded"):
                    break
                item = _record_payload(record, level)
                if not _append_with_budget(
                    response,
                    collection="records",
                    item=item,
                    max_chars=limits.max_chars,
                ):
                    omitted_record_id = record.record_id
                    response["truncated"] = True
                    break

        if recall_limits is not None and state.get("deadlineExceeded"):
            response["truncated"] = True
            if "recall-deadline" not in response["truncationReasons"]:
                response["truncationReasons"].append("recall-deadline")

        if omitted_node_path:
            response["nextActions"].append(
                {
                    "tool": "ue_memory",
                    "reason": "node-budget-truncated",
                    "arguments": {
                        "action": "expand_node","path": omitted_node_path, "detail_level": level},
                }
            )
        if omitted_work_id:
            response["nextActions"].append(
                {
                    "tool": "ue_memory_write",
                    "reason": "active-work-budget-truncated",
                    "arguments": {
                        "action": "get",
                        "payload": {"workItemId": omitted_work_id},
                    },
                }
            )
        if omitted_record_id:
            response["nextActions"].append(
                {
                    "tool": "ue_memory",
                    "reason": "record-budget-truncated",
                    "arguments": {"action": "get_evidence" if level >= 3 else "get", "record_id": omitted_record_id},
                }
            )
        if not response["truncated"] and level < 4 and records:
            response["nextActions"].append(
                {
                    "tool": "ue_memory",
                    "reason": "evidence-available-on-demand",
                    "arguments": {
                        "action": "get_evidence","record_id": records[0].record_id},
                }
            )

        if recall_limits is not None:
            return _finalize_recall_budget(response, recall_limits)
        return _finalize_context_budget(response, limits.max_chars)
    except sqlite3.OperationalError:
        if recall_limits is not None and state.get("deadlineExceeded"):
            return _deadline_truncated_response(
                project_key=normalized_project,
                detail_level=level,
                requested_limits=recall_budget,
                effective_limits=recall_limits,
                context_budget=limits,
                query=query,
                node_path=node_path,
                asset_paths=normalized_assets,
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
            )
        raise
    finally:
        if recall_limits is not None:
            connection.set_progress_handler(None, 0)

def expand_memory_node(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    path: str,
    detail_level: int = 1,
    depth: int = 1,
    budget: ContextBudget = ContextBudget(),
) -> dict[str, Any]:
    limits = budget.validated()
    if depth < 0 or depth > limits.max_depth:
        raise ValueError(f"depth must be between 0 and the budget max_depth ({limits.max_depth}).")
    adjusted = ContextBudget(
        max_chars=limits.max_chars,
        max_nodes=limits.max_nodes,
        max_records=limits.max_records,
        max_depth=depth,
    )
    return build_memory_context(
        connection,
        project_key=project_key,
        node_path=path,
        detail_level=detail_level,
        budget=adjusted,
    )


def get_injection_context(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    query: str = "",
    asset_paths: Sequence[str] = (),
    asset_classes: Sequence[str] = (),
    index_snapshot_id: str = "",
    max_chars: int = INJECTION_MAX_CONTENT_CHARS,
    max_estimated_tokens: int = INJECTION_MAX_ESTIMATED_TOKENS,
    deadline_ms: int = RECALL_DEADLINE_MS,
) -> dict[str, Any]:
    """Direct real-time bounded query against live ``memory_records`` + ``memory_scopes``.

    Queries ``status = 'valid'`` records directly so newly written rules, known
    issues, decisions, and findings appear immediately with zero offline build step.
    Excludes ephemeral ``taskRecord`` and ``runtimeEvidence`` by default, prioritizes
    scope matches (``asset_paths`` / parent directories / ``asset_classes``), record
    type priority (``projectRule`` / ``knownIssue`` / ``decisionRecord`` over
    ``projectFact``), and FTS5/CJK query matches, and enforces a strict time and
    token/char budget (300ms / ~800 estimated tokens / 3200 chars).
    """
    _ = index_snapshot_id
    normalized_project = project_key.strip() if isinstance(project_key, str) else ""
    if not normalized_project:
        raise ValueError("project_key must be a non-empty string.")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int):
        raise ValueError("max_chars must be an integer.")
    if isinstance(max_estimated_tokens, bool) or not isinstance(max_estimated_tokens, int):
        raise ValueError("max_estimated_tokens must be an integer.")
    if isinstance(deadline_ms, bool) or not isinstance(deadline_ms, int) or deadline_ms < 0:
        raise ValueError("deadline_ms must be a non-negative integer.")

    effective_max_chars = max(0, min(max_chars, INJECTION_MAX_CONTENT_CHARS))
    effective_max_tokens = max(0, min(max_estimated_tokens, INJECTION_MAX_ESTIMATED_TOKENS))
    effective_deadline_ms = min(deadline_ms, RECALL_DEADLINE_MS)
    deadline = time.monotonic() + (effective_deadline_ms / 1000.0)
    deadline_exceeded = False

    def _time_exhausted() -> bool:
        nonlocal deadline_exceeded
        if effective_deadline_ms == 0 or time.monotonic() >= deadline:
            deadline_exceeded = True
            return True
        return False

    if _time_exhausted():
        return {
            "available": False,
            "stale": False,
            "reason": "recall-deadline-exceeded",
            "snapshotId": "",
            "injectionHash": "",
            "text": "",
            "l3Count": 0,
            "l2Count": 0,
            "totalL3Count": 0,
            "totalL2Count": 0,
            "contentChars": 0,
            "estimatedTokens": 0,
            "truncated": True,
            "budgetExhausted": True,
            "recordIds": [],
        }

    exact_asset_keys: set[str] = set()
    parent_dir_prefixes: set[str] = set()
    parent_dir_exact: set[str] = set()
    for raw_path in asset_paths or ():
        if not isinstance(raw_path, str):
            continue
        cleaned = raw_path.strip()
        if not cleaned:
            continue
        lowered = cleaned.casefold()
        pkg = lowered.split(".", 1)[0].rstrip("/")
        exact_asset_keys.add(lowered)
        exact_asset_keys.add(pkg)
        if pkg.startswith("/game/"):
            parts = pkg.split("/")
            # parts: ["", "game", "dir1", ..., "asset"]
            for depth in range(3, len(parts)):
                folder = "/".join(parts[:depth])
                parent_dir_exact.add(folder)
                parent_dir_prefixes.add(folder + "/")

    target_classes: set[str] = set()
    for raw_class in asset_classes or ():
        if not isinstance(raw_class, str):
            continue
        cleaned = raw_class.strip()
        if not cleaned:
            continue
        lowered = cleaned.casefold()
        target_classes.add(lowered)
        short_name = lowered.rsplit(".", 1)[-1].rsplit("/", 1)[-1]
        if short_name:
            target_classes.add(short_name)

    cleaned_query = query.strip() if isinstance(query, str) else ""
    fts_rank_by_id: dict[str, int] = {}
    if cleaned_query:
        try:
            fts_outcome = search_memory_records_bounded(
                connection,
                project_key=normalized_project,
                query=cleaned_query,
                record_types=_INJECTABLE_RECORD_TYPES,
                statuses=(MemoryStatus.VALID,),
                limit=50,
            )
            fts_rank_by_id = {
                hit.record.record_id: idx for idx, hit in enumerate(fts_outcome.hits)
            }
        except ValueError:
            fts_rank_by_id = {}

    query_tokens = tuple(
        dict.fromkeys(
            tok
            for tok in _INJECTION_TOKEN_SPLIT.split(cleaned_query.casefold())
            if len(tok) >= 2
        )
    )

    rows = connection.execute(
        """
        SELECT record_id, record_type, subject_key, title, body, source_kind,
               confidence, updated_at_utc, details_json
        FROM memory_records
        WHERE project_key = ?
          AND status = 'valid'
          AND COALESCE(archived_at_utc, '') = ''
          AND record_type IN ('projectRule', 'knownIssue', 'decisionRecord', 'projectFact')
        ORDER BY
          CASE record_type
            WHEN 'projectRule' THEN 0
            WHEN 'knownIssue' THEN 1
            WHEN 'decisionRecord' THEN 2
            WHEN 'projectFact' THEN 3
            ELSE 4
          END,
          updated_at_utc DESC,
          record_id ASC
        LIMIT ?
        """,
        (normalized_project, INJECTION_CANDIDATE_POOL_LIMIT),
    ).fetchall()

    seen_ids = {str(row["record_id"]) for row in rows}
    missing_fts_ids = [rid for rid in fts_rank_by_id if rid not in seen_ids]
    if missing_fts_ids:
        placeholders = ", ".join("?" for _ in missing_fts_ids)
        extra_rows = connection.execute(
            f"""
            SELECT record_id, record_type, subject_key, title, body, source_kind,
                   confidence, updated_at_utc, details_json
            FROM memory_records
            WHERE project_key = ?
              AND status = 'valid'
              AND COALESCE(archived_at_utc, '') = ''
              AND record_id IN ({placeholders})
            """,
            (normalized_project, *missing_fts_ids),
        ).fetchall()
        rows = [*rows, *extra_rows]

    if not rows:
        return {
            "available": False,
            "stale": False,
            "reason": "no-valid-memory-records",
            "snapshotId": "",
            "injectionHash": "",
            "text": "",
            "l3Count": 0,
            "l2Count": 0,
            "totalL3Count": 0,
            "totalL2Count": 0,
            "contentChars": 0,
            "estimatedTokens": 0,
            "truncated": False,
            "recordIds": [],
        }

    candidate_ids = [str(row["record_id"]) for row in rows]
    id_placeholders = ", ".join("?" for _ in candidate_ids)
    scope_rows = connection.execute(
        f"""
        SELECT record_id, scope_type, scope_key, details_json
        FROM memory_scopes
        WHERE record_id IN ({id_placeholders})
        ORDER BY record_id, scope_type, scope_key
        """,
        candidate_ids,
    ).fetchall()
    revision_rows = connection.execute(
        f"""
        SELECT record_id, asset_path
        FROM memory_revisions
        WHERE record_id IN ({id_placeholders})
        ORDER BY record_id, asset_path
        """,
        candidate_ids,
    ).fetchall()

    scopes_by_record: dict[str, list[tuple[str, str, dict[str, Any]]]] = {}
    for srow in scope_rows:
        rid = str(srow["record_id"])
        stype = str(srow["scope_type"])
        skey = str(srow["scope_key"])
        try:
            sdetails = json.loads(str(srow["details_json"] or "{}"))
        except (TypeError, ValueError):
            sdetails = {}
        if not isinstance(sdetails, dict):
            sdetails = {}
        scopes_by_record.setdefault(rid, []).append((stype, skey, sdetails))

    revisions_by_record: dict[str, list[str]] = {}
    for rrow in revision_rows:
        revisions_by_record.setdefault(str(rrow["record_id"]), []).append(
            str(rrow["asset_path"])
        )

    scored_candidates: list[tuple[tuple[int, int, int, int, int], dict[str, Any]]] = []
    total_l3 = 0
    total_l2 = 0

    for row in rows:
        if _time_exhausted():
            break
        record_id = str(row["record_id"])
        record_type = str(row["record_type"])
        subject_key = str(row["subject_key"])
        title = str(row["title"])
        body = str(row["body"])
        try:
            details = json.loads(str(row["details_json"] or "{}"))
        except (TypeError, ValueError):
            details = {}
        if not isinstance(details, dict):
            details = {}

        record_asset_paths: set[str] = set()
        record_classes: set[str] = set()

        detail_asset = details.get("assetPath")
        if isinstance(detail_asset, str) and detail_asset.strip():
            lowered_asset = detail_asset.strip().casefold()
            record_asset_paths.add(lowered_asset)
            record_asset_paths.add(lowered_asset.split(".", 1)[0].rstrip("/"))

        detail_class = details.get("assetClass")
        if isinstance(detail_class, str) and detail_class.strip():
            lowered_class = detail_class.strip().casefold()
            record_classes.add(lowered_class)
            record_classes.add(lowered_class.rsplit(".", 1)[-1].rsplit("/", 1)[-1])

        for rev_path in revisions_by_record.get(record_id, ()):
            if rev_path:
                lowered_rev = rev_path.strip().casefold()
                record_asset_paths.add(lowered_rev)
                record_asset_paths.add(lowered_rev.split(".", 1)[0].rstrip("/"))

        for stype, skey, sdetails in scopes_by_record.get(record_id, ()):
            cleaned_skey = skey.strip().casefold()
            if stype in {"asset", "file"} or cleaned_skey.startswith("/game/") or cleaned_skey.startswith("source/"):
                record_asset_paths.add(cleaned_skey)
                record_asset_paths.add(cleaned_skey.split(".", 1)[0].rstrip("/"))
            s_class = sdetails.get("assetClass")
            if isinstance(s_class, str) and s_class.strip():
                lowered_sc = s_class.strip().casefold()
                record_classes.add(lowered_sc)
                record_classes.add(lowered_sc.rsplit(".", 1)[-1].rsplit("/", 1)[-1])
            if stype in {"symbol", "asset"} and cleaned_skey and not cleaned_skey.startswith("/game/"):
                record_classes.add(cleaned_skey)
                record_classes.add(cleaned_skey.rsplit(".", 1)[-1].rsplit("/", 1)[-1])

        scope_tier = 0
        if exact_asset_keys and (record_asset_paths & exact_asset_keys):
            scope_tier = 3
        else:
            parent_matched = False
            if parent_dir_prefixes or parent_dir_exact:
                for rec_path in record_asset_paths:
                    if rec_path in parent_dir_exact or any(
                        rec_path.startswith(prefix) for prefix in parent_dir_prefixes
                    ):
                        parent_matched = True
                        break
                    is_dir_scope = (
                        (rec_path.startswith("/game/") and rec_path.count("/") >= 2)
                        or (rec_path.startswith("source/") and rec_path.count("/") >= 1)
                    )
                    if is_dir_scope:
                        rec_prefix = rec_path.rstrip("/") + "/"
                        if any(req.startswith(rec_prefix) for req in exact_asset_keys):
                            parent_matched = True
                            break
            class_matched = bool(target_classes and (record_classes & target_classes))
            if parent_matched or class_matched:
                scope_tier = 2
            elif not record_asset_paths or not exact_asset_keys:
                scope_tier = 1
            else:
                scope_tier = 0

        fts_hit = 1 if record_id in fts_rank_by_id else 0
        fts_rank = fts_rank_by_id.get(record_id, 10_000)
        searchable_blob = f"{subject_key} {title} {body}".casefold()
        token_overlap = sum(1 for tok in query_tokens if tok in searchable_blob)

        is_l3 = record_type in _L3_RECORD_TYPES
        if not is_l3:
            # For projectFact (L2), require scope match or query match when a
            # query or target scope was supplied.
            has_filter = bool(cleaned_query or exact_asset_keys or target_classes)
            if has_filter and scope_tier < 2 and fts_hit == 0 and token_overlap == 0:
                continue

        if is_l3:
            total_l3 += 1
        else:
            total_l2 += 1

        sort_key = (
            -scope_tier,
            -_INJECTION_TYPE_PRIORITY.get(record_type, 0),
            -fts_hit,
            -token_overlap,
            fts_rank,
        )
        scored_candidates.append(
            (
                sort_key,
                {
                    "record_id": record_id,
                    "record_type": record_type,
                    "layer": "L3" if is_l3 else "L2",
                    "title": title,
                    "body": body,
                },
            )
        )

    if not scored_candidates:
        return {
            "available": False,
            "stale": False,
            "reason": "no-valid-memory-records",
            "snapshotId": "",
            "injectionHash": "",
            "text": "",
            "l3Count": 0,
            "l2Count": 0,
            "totalL3Count": 0,
            "totalL2Count": 0,
            "contentChars": 0,
            "estimatedTokens": 0,
            "truncated": False,
            "recordIds": [],
        }

    scored_candidates.sort(key=lambda item: item[0])

    selected_lines: list[str] = []
    selected_record_ids: list[str] = []
    l3_count = 0
    l2_count = 0
    l2_chars = 0
    truncated = deadline_exceeded

    for _, candidate in scored_candidates:
        if _time_exhausted():
            truncated = True
            break
        layer = candidate["layer"]
        record_type = candidate["record_type"]
        body_limit = (
            INJECTION_L3_BODY_MAX_CHARS
            if layer == "L3"
            else INJECTION_L2_BODY_MAX_CHARS
        )
        clean_title = _summary_line(candidate["title"], limit=INJECTION_TITLE_MAX_CHARS)
        clean_body = _summary_line(candidate["body"], limit=body_limit)
        if clean_title and clean_body:
            line = f"{layer}: [{record_type}] {clean_title}: {clean_body}"
        elif clean_title:
            line = f"{layer}: [{record_type}] {clean_title}"
        elif clean_body:
            line = f"{layer}: [{record_type}] {clean_body}"
        else:
            continue

        new_length = (
            sum(len(existing) for existing in selected_lines)
            + len(selected_lines)
            + len(line)
        )
        new_tokens = estimate_tokens(new_length)
        if new_length > effective_max_chars or new_tokens > effective_max_tokens:
            truncated = True
            break
        if layer == "L2" and (l2_chars + len(line)) > INJECTION_L2_MAX_CONTENT_CHARS:
            truncated = True
            continue

        selected_lines.append(line)
        selected_record_ids.append(candidate["record_id"])
        if layer == "L3":
            l3_count += 1
        else:
            l2_count += 1
            l2_chars += len(line)

    if not selected_lines:
        return {
            "available": False,
            "stale": False,
            "reason": "budget-exhausted" if truncated else "no-valid-memory-records",
            "snapshotId": "",
            "injectionHash": "",
            "text": "",
            "l3Count": 0,
            "l2Count": 0,
            "totalL3Count": total_l3,
            "totalL2Count": total_l2,
            "contentChars": 0,
            "estimatedTokens": 0,
            "truncated": truncated,
            "recordIds": [],
        }

    text = "\n".join(selected_lines)
    content_chars = len(text)
    estimated_tokens = estimate_tokens(content_chars)
    injection_hash = "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
    return {
        "available": True,
        "stale": False,
        "reason": "",
        "snapshotId": "realtime",
        "injectionHash": injection_hash,
        "text": text,
        "l3Count": l3_count,
        "l2Count": l2_count,
        "totalL3Count": total_l3,
        "totalL2Count": total_l2,
        "contentChars": content_chars,
        "estimatedTokens": estimated_tokens,
        "truncated": truncated,
        "budgetExhausted": deadline_exceeded,
        "recordIds": selected_record_ids,
    }


TOC_DEFAULT_MAX_CHARS = 2_000
TOC_MAX_CHARS_CEILING = 2_000


def build_memory_toc(
    connection: sqlite3.Connection,
    *,
    project_key: str,
    max_chars: int = TOC_DEFAULT_MAX_CHARS,
) -> dict[str, Any]:
    """Build a bounded <= 2000-char (~500-token) Project Memory Table of Contents (TOC).

    Includes:
    - Top 1-2 levels of ``knowledge_nodes`` (depth <= 2 under ``/project``) with active record counts.
    - Active ``projectRule`` titles and IDs.
    - Registered business ``aliases``.
    """
    normalized_project = project_key.strip() if isinstance(project_key, str) else ""
    if not normalized_project:
        raise ValueError("project_key must be a non-empty string.")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int):
        raise ValueError("max_chars must be an integer.")
    if max_chars < 100 or max_chars > TOC_MAX_CHARS_CEILING:
        raise ValueError(f"max_chars must be between 100 and {TOC_MAX_CHARS_CEILING}.")

    node_rows = connection.execute(
        """
        SELECT
            n.node_id,
            n.path,
            n.node_type,
            n.title,
            (
                SELECT COUNT(*)
                FROM memory_records AS r
                WHERE r.project_key = n.project_key
                  AND r.node_id = n.node_id
                  AND r.status IN ('valid', 'unverified', 'conflicted')
                  AND COALESCE(r.archived_at_utc, '') = ''
            ) AS direct_active_count,
            (
                SELECT COUNT(*)
                FROM memory_records AS r
                JOIN knowledge_nodes AS sub ON sub.node_id = r.node_id
                WHERE r.project_key = n.project_key
                  AND r.status IN ('valid', 'unverified', 'conflicted')
                  AND COALESCE(r.archived_at_utc, '') = ''
                  AND (sub.path = n.path OR sub.path LIKE n.path || '/%')
            ) AS subtree_active_count
        FROM knowledge_nodes AS n
        WHERE n.project_key = ?
        ORDER BY length(n.path) - length(replace(n.path, '/', '')) ASC, n.path ASC
        """,
        (normalized_project,),
    ).fetchall()

    all_nodes: list[dict[str, Any]] = []
    for row in node_rows:
        path = str(row[1])
        # /project is depth 0 (1 slash); /project/a is depth 1 (2 slashes); /project/a/b is depth 2 (3 slashes).
        if path.count("/") > 3:
            continue
        all_nodes.append(
            {
                "nodeId": str(row[0]),
                "path": path,
                "nodeType": str(row[2]),
                "title": _summary_line(str(row[3]), limit=80),
                "activeRecordCount": int(row[4]),
                "subtreeActiveRecordCount": int(row[5]),
            }
        )

    rule_rows = connection.execute(
        """
        SELECT record_id, title, status
        FROM memory_records
        WHERE project_key = ?
          AND record_type = 'projectRule'
          AND status IN ('valid', 'unverified', 'conflicted')
          AND COALESCE(archived_at_utc, '') = ''
        ORDER BY
          CASE status
            WHEN 'valid' THEN 0
            WHEN 'unverified' THEN 1
            ELSE 2
          END,
          updated_at_utc DESC,
          record_id ASC
        """,
        (normalized_project,),
    ).fetchall()
    all_rules = [
        {
            "recordId": str(row[0]),
            "title": _summary_line(str(row[1]), limit=100),
            "status": str(row[2]),
        }
        for row in rule_rows
    ]

    alias_objects = list_memory_aliases(connection, project_key=normalized_project)
    all_aliases = [
        {
            "alias": item.alias,
            "canonical": item.canonical,
            "scopeRoots": list(item.scope_roots),
        }
        for item in alias_objects
    ]

    selected_nodes: list[dict[str, Any]] = []
    selected_rules: list[dict[str, Any]] = []
    selected_aliases: list[dict[str, Any]] = []
    truncated = False

    def _measure() -> int:
        return len(
            json.dumps(
                {
                    "nodes": selected_nodes,
                    "projectRules": selected_rules,
                    "aliases": selected_aliases,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )

    # Reserve compact space for each section so aliases, rules, and top-level nodes are all represented.
    for alias_entry in all_aliases:
        selected_aliases.append(alias_entry)
        if _measure() > max_chars:
            selected_aliases.pop()
            truncated = True
            break

    for rule_entry in all_rules:
        selected_rules.append(rule_entry)
        if _measure() > max_chars:
            selected_rules.pop()
            truncated = True
            break

    for node_entry in all_nodes:
        selected_nodes.append(node_entry)
        if _measure() > max_chars:
            selected_nodes.pop()
            truncated = True
            break

    content_chars = _measure()
    return {
        "projectKey": normalized_project,
        "nodes": selected_nodes,
        "nodeCount": len(selected_nodes),
        "totalNodeCount": len(all_nodes),
        "projectRules": selected_rules,
        "projectRuleCount": len(selected_rules),
        "totalProjectRuleCount": len(all_rules),
        "aliases": selected_aliases,
        "aliasCount": len(selected_aliases),
        "totalAliasCount": len(all_aliases),
        "maxChars": max_chars,
        "contentChars": content_chars,
        "estimatedTokens": estimate_tokens(content_chars),
        "truncated": truncated,
    }

"""Consolidated MCP tools (A0 / P1).

One tool per family instead of one tool per verb.  Each consolidated tool is a
thin dispatcher: it validates the action, builds the payload with the same
builder the original tool uses, and forwards to the same bridge call.  No
behaviour is re-implemented here.

The payload builders live in this module so both surfaces stay identical: the
per-verb PIE tools call them, and ``ue_pie`` dispatches to them.

When the consolidated surface is active, the replaced names are never
registered (see ``CONSOLIDATED_REPLACED_TOOLS``), so a client never sees both.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Literal

PIE_ACTIONS: dict[str, str] = {
    "state": "ue_get_pie_state",
    "worlds": "ue_get_pie_world_contexts",
    "list_actors": "ue_list_pie_actors",
    "inspect_actor": "ue_inspect_pie_actor",
    "scalars": "ue_get_pie_scalars",
    "list_properties": "ue_list_pie_object_properties",
    "read_properties": "ue_read_pie_object_properties",
}

_PIE_ACTION_ALIASES = {
    "world_contexts": "worlds",
    "actors": "list_actors",
    "properties": "list_properties",
}


def pie_state_params() -> dict[str, Any]:
    return {}


def pie_world_contexts_params(max_contexts: int = 16) -> dict[str, Any]:
    return {"maxContexts": max_contexts}


def pie_list_actors_params(
    *,
    world_context_id: str = "",
    pie_instance_id: int = -1,
    offset: int = 0,
    limit: int = 50,
    name_contains: str = "",
    class_contains: str = "",
    tag_contains: str = "",
    world_path: str = "",
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "offset": offset,
        "limit": limit,
        "nameContains": name_contains,
        "classContains": class_contains,
        "tagContains": tag_contains,
        "worldPath": world_path,
    }
    if world_context_id:
        params["worldContextId"] = world_context_id
    else:
        params["pieInstanceId"] = pie_instance_id
    return params


def pie_inspect_actor_params(
    *,
    pie_instance_id: int,
    actor_path: str = "",
    actor_guid: str = "",
    actor_name: str = "",
    actor_label: str = "",
    actor_class_path: str = "",
    world_path: str = "",
    max_components: int = 64,
    max_assets_per_component: int = 8,
) -> dict[str, Any]:
    return {
        "pieInstanceId": pie_instance_id,
        "actorPath": actor_path,
        "actorGuid": actor_guid,
        "actorName": actor_name,
        "actorLabel": actor_label,
        "actorClassPath": actor_class_path,
        "worldPath": world_path,
        "maxComponents": max_components,
        "maxAssetsPerComponent": max_assets_per_component,
    }


def pie_scalars_params(
    *,
    pie_instance_id: int,
    property_names: list[str],
    actor_path: str = "",
    actor_guid: str = "",
    actor_name: str = "",
    actor_label: str = "",
    component_path: str = "",
    component_name: str = "",
    component_class_path: str = "",
    world_path: str = "",
    max_string_chars: int = 256,
) -> dict[str, Any]:
    return {
        "pieInstanceId": pie_instance_id,
        "actorPath": actor_path,
        "actorGuid": actor_guid,
        "actorName": actor_name,
        "actorLabel": actor_label,
        "componentPath": component_path,
        "componentName": component_name,
        "componentClassPath": component_class_path,
        "worldPath": world_path,
        "propertyNames": property_names,
        "maxStringChars": max_string_chars,
    }


def _object_identity_params(
    *,
    pie_instance_id: int,
    actor_path: str = "",
    actor_guid: str = "",
    actor_name: str = "",
    actor_label: str = "",
    actor_class_path: str = "",
    object_path: str = "",
    component_path: str = "",
    component_name: str = "",
    component_class_path: str = "",
    world_path: str = "",
) -> dict[str, Any]:
    params: dict[str, Any] = {"pieInstanceId": pie_instance_id}
    for field, value in (
        ("actorPath", actor_path),
        ("actorGuid", actor_guid),
        ("actorName", actor_name),
        ("actorLabel", actor_label),
        ("actorClassPath", actor_class_path),
        ("objectPath", object_path),
        ("componentPath", component_path),
        ("componentName", component_name),
        ("componentClassPath", component_class_path),
        ("worldPath", world_path),
    ):
        if value:
            params[field] = value
    return params


def pie_list_object_properties_params(
    *,
    pie_instance_id: int,
    actor_path: str = "",
    actor_guid: str = "",
    actor_name: str = "",
    actor_label: str = "",
    actor_class_path: str = "",
    object_path: str = "",
    component_path: str = "",
    component_name: str = "",
    component_class_path: str = "",
    world_path: str = "",
    name_contains: str = "",
    max_properties: int = 128,
) -> dict[str, Any]:
    params = _object_identity_params(
        pie_instance_id=pie_instance_id,
        actor_path=actor_path,
        actor_guid=actor_guid,
        actor_name=actor_name,
        actor_label=actor_label,
        actor_class_path=actor_class_path,
        object_path=object_path,
        component_path=component_path,
        component_name=component_name,
        component_class_path=component_class_path,
        world_path=world_path,
    )
    params["maxProperties"] = max_properties
    if name_contains:
        params["nameContains"] = name_contains
    return params


def pie_read_object_properties_params(
    *,
    pie_instance_id: int,
    property_names: list[str],
    actor_path: str = "",
    actor_guid: str = "",
    actor_name: str = "",
    actor_label: str = "",
    actor_class_path: str = "",
    object_path: str = "",
    component_path: str = "",
    component_name: str = "",
    component_class_path: str = "",
    world_path: str = "",
    offset: int = 0,
    limit: int = 50,
    max_string_chars: int = 256,
) -> dict[str, Any]:
    params = _object_identity_params(
        pie_instance_id=pie_instance_id,
        actor_path=actor_path,
        actor_guid=actor_guid,
        actor_name=actor_name,
        actor_label=actor_label,
        actor_class_path=actor_class_path,
        object_path=object_path,
        component_path=component_path,
        component_name=component_name,
        component_class_path=component_class_path,
        world_path=world_path,
    )
    params["propertyNames"] = property_names
    params["offset"] = offset
    params["limit"] = limit
    params["maxStringChars"] = max_string_chars
    return params


def _resolve_action(action: str, actions: dict[str, str], aliases: dict[str, str], tool: str) -> str:
    key = aliases.get(action, action)
    if key not in actions:
        raise ValueError(
            f"{tool}: unknown action {action!r}; expected one of {sorted(actions)}."
        )
    return key


def _pie_params(action: str, raw: dict[str, Any]) -> dict[str, Any]:
    """Build the replaced tool's payload for one action."""

    if action == "state":
        return pie_state_params()
    if action == "worlds":
        return pie_world_contexts_params(max_contexts=int(raw.get("max_contexts", 16)))
    if action == "list_actors":
        return pie_list_actors_params(
            world_context_id=str(raw.get("world_context_id") or ""),
            pie_instance_id=int(raw.get("pie_instance_id", -1)),
            offset=int(raw.get("offset", 0)),
            limit=int(raw.get("limit", 50)),
            name_contains=str(raw.get("name_contains") or ""),
            class_contains=str(raw.get("class_contains") or ""),
            tag_contains=str(raw.get("tag_contains") or ""),
            world_path=str(raw.get("world_path") or ""),
        )
    if action == "inspect_actor":
        return pie_inspect_actor_params(
            pie_instance_id=int(raw.get("pie_instance_id", -1)),
            actor_path=str(raw.get("actor_path") or ""),
            actor_guid=str(raw.get("actor_guid") or ""),
            actor_name=str(raw.get("actor_name") or ""),
            actor_label=str(raw.get("actor_label") or ""),
            actor_class_path=str(raw.get("actor_class_path") or ""),
            world_path=str(raw.get("world_path") or ""),
            max_components=int(raw.get("max_components", 64)),
            max_assets_per_component=int(raw.get("max_assets_per_component", 8)),
        )
    identity = {
        "pie_instance_id": int(raw.get("pie_instance_id", -1)),
        "actor_path": str(raw.get("actor_path") or ""),
        "actor_guid": str(raw.get("actor_guid") or ""),
        "actor_name": str(raw.get("actor_name") or ""),
        "actor_label": str(raw.get("actor_label") or ""),
        "actor_class_path": str(raw.get("actor_class_path") or ""),
        "object_path": str(raw.get("object_path") or ""),
        "component_path": str(raw.get("component_path") or ""),
        "component_name": str(raw.get("component_name") or ""),
        "component_class_path": str(raw.get("component_class_path") or ""),
        "world_path": str(raw.get("world_path") or ""),
    }
    if action == "list_properties":
        return pie_list_object_properties_params(
            name_contains=str(raw.get("name_contains") or ""),
            max_properties=int(raw.get("max_properties", 128)),
            **identity,
        )
    names = [str(name) for name in (raw.get("property_names") or [])]
    if not names:
        raise ValueError(f"ue_pie(action={action!r}) needs property_names.")
    if action == "scalars":
        return pie_scalars_params(
            pie_instance_id=identity["pie_instance_id"],
            property_names=names,
            actor_path=identity["actor_path"],
            actor_guid=identity["actor_guid"],
            actor_name=identity["actor_name"],
            actor_label=identity["actor_label"],
            component_path=identity["component_path"],
            component_name=identity["component_name"],
            component_class_path=identity["component_class_path"],
            world_path=identity["world_path"],
            max_string_chars=int(raw.get("max_string_chars", 256)),
        )
    return pie_read_object_properties_params(
        property_names=names,
        offset=int(raw.get("offset", 0)),
        limit=int(raw.get("limit", 50)),
        max_string_chars=int(raw.get("max_string_chars", 256)),
        **identity,
    )


def register_consolidated_tools(
    *,
    server: Any,
    live_editor_service: Any,
    read_annotations: Any,
    error_response: Any,
) -> None:
    """Register one tool per consolidated family on the real server."""

    @server.tool(annotations=read_annotations)
    def ue_pie(
        action: str,
        world_context_id: str = "",
        pie_instance_id: int = -1,
        world_path: str = "",
        offset: int = 0,
        limit: int = 50,
        name_contains: str = "",
        class_contains: str = "",
        tag_contains: str = "",
        actor_path: str = "",
        actor_guid: str = "",
        actor_name: str = "",
        actor_label: str = "",
        actor_class_path: str = "",
        component_name: str = "",
        component_path: str = "",
        component_class_path: str = "",
        object_path: str = "",
        property_names: list[str] | None = None,
        max_contexts: int = 16,
        max_components: int = 64,
        max_assets_per_component: int = 8,
        max_properties: int = 128,
        max_string_chars: int = 256,
    ) -> dict[str, Any]:
        """One read-only PIE entry point: state, worlds, actors, one actor, scalars, or reflected properties of any object."""

        raw = {
            "world_context_id": world_context_id,
            "pie_instance_id": pie_instance_id,
            "world_path": world_path,
            "offset": offset,
            "limit": limit,
            "name_contains": name_contains,
            "class_contains": class_contains,
            "tag_contains": tag_contains,
            "actor_path": actor_path,
            "actor_guid": actor_guid,
            "actor_name": actor_name,
            "actor_label": actor_label,
            "actor_class_path": actor_class_path,
            "component_name": component_name,
            "component_path": component_path,
            "component_class_path": component_class_path,
            "object_path": object_path,
            "property_names": property_names or [],
            "max_contexts": max_contexts,
            "max_components": max_components,
            "max_assets_per_component": max_assets_per_component,
            "max_properties": max_properties,
            "max_string_chars": max_string_chars,
        }
        try:
            resolved = _resolve_action(action, PIE_ACTIONS, _PIE_ACTION_ALIASES, "ue_pie")
            target = PIE_ACTIONS[resolved]
            params = _pie_params(resolved, raw)
            result = (
                live_editor_service.call_tool(target, params)
                if params
                else live_editor_service.call_tool(target)
            )
            if isinstance(result, dict):
                result = dict(result)
                result.setdefault("action", resolved)
            return result
        except (ValueError, RuntimeError) as exc:
            return error_response("ue_pie", exc, read_only=True)


DATATABLE_ACTIONS: dict[str, str] = {
    "set_cell": "setDataTableCell",
    "set_row_fields": "setDataTableRowFields",
    "add_row": "addDataTableRow",
    "remove_row": "removeDataTableRow",
    "rename_row": "renameDataTableRow",
}

_DATATABLE_ACTION_ALIASES = {
    "cell": "set_cell",
    "row_fields": "set_row_fields",
    "add": "add_row",
    "remove": "remove_row",
    "rename": "rename_row",
}


def datatable_change(
    action: str,
    *,
    row_name: str,
    field_name: str = "",
    value: Any = None,
    values: dict[str, Any] | None = None,
    new_row_name: str = "",
) -> dict[str, Any]:
    """The prepared-change kwargs one DataTable edit needs: operation, target, value.

    This mirrors what the five per-verb tools sent to
    ``workflow_service.prepare_high_level_change`` before they were consolidated.
    """

    if action == "set_cell":
        if not field_name:
            raise ValueError("ue_datatable(action='set_cell') needs field_name.")
        if value is None:
            raise ValueError("ue_datatable(action='set_cell') needs value.")
        return {
            "operation": "setDataTableCell",
            "target": {"rowName": row_name, "fieldName": field_name},
            "value": value,
        }
    if action == "set_row_fields":
        if not values:
            raise ValueError(
                "ue_datatable(action='set_row_fields') needs a non-empty values object."
            )
        return {
            "operation": "setDataTableRowFields",
            "target": {"rowName": row_name},
            "value": dict(values),
        }
    if action == "add_row":
        return {
            "operation": "addDataTableRow",
            "target": {"rowName": row_name},
            "value": dict(values or {}),
        }
    if action == "remove_row":
        return {
            "operation": "removeDataTableRow",
            "target": {"rowName": row_name},
            "value": True,
        }
    if not new_row_name:
        raise ValueError("ue_datatable(action='rename_row') needs new_row_name.")
    return {
        "operation": "renameDataTableRow",
        "target": {"rowName": row_name, "newRowName": new_row_name},
        "value": True,
    }


def register_datatable_tool(
    *,
    server: Any,
    workflow_service: Any,
    planning_annotations: Any,
    error_response: Any,
) -> None:
    """Register ``ue_datatable`` where the five per-verb tools used to sit.

    It is registered from the workflow module so the client-visible order keeps
    following TOOL_REGISTRY.
    """

    @server.tool(annotations=planning_annotations)
    def ue_datatable(
        action: str,
        asset_path: str,
        row_name: str,
        field_name: str = "",
        value: Any = None,
        values: dict[str, Any] | None = None,
        new_row_name: str = "",
        mode: str = "Plan",
        description: str = "",
    ) -> dict[str, Any]:
        """One policy-gated DataTable row edit: set_cell, set_row_fields, add_row, remove_row, rename_row (Plan)."""

        try:
            resolved = _resolve_action(
                action, DATATABLE_ACTIONS, _DATATABLE_ACTION_ALIASES, "ue_datatable"
            )
            change = datatable_change(
                resolved,
                row_name=row_name,
                field_name=field_name,
                value=value,
                values=values,
                new_row_name=new_row_name,
            )
            result = workflow_service.prepare_high_level_change(
                tool_name="ue_datatable",
                mode=mode,
                asset_path=asset_path,
                description=description,
                **change,
            )
            if isinstance(result, dict):
                result = dict(result)
                result.setdefault("action", resolved)
            return result
        except (FileNotFoundError, OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            return error_response("ue_datatable", exc, read_only=False)


# action -> the parameters the historical per-verb tool accepted.  The facade
# passes only the ones the caller actually supplied, so every default stays the
# original tool's default.
MEMORY_READ_ACTIONS: dict[str, tuple[str, ...]] = {
    "search": (
        "query",
        "record_types",
        "statuses",
        "scope_type",
        "scope_key",
        "limit",
        "detail",
        "max_chars",
        "include_history",
    ),
    "get": ("record_id", "record_ids"),
    "toc": ("max_chars",),
    "aliases": ("query",),
    "get_context": (
        "query",
        "node_path",
        "asset_paths",
        "detail_level",
        "budget_chars",
        "max_nodes",
        "max_records",
        "max_depth",
    ),
    "expand_node": (
        "path",
        "detail_level",
        "depth",
        "budget_chars",
        "max_nodes",
        "max_records",
        "max_depth",
    ),
    "get_evidence": ("record_id",),
}

MEMORY_READ_REQUIRED: dict[str, tuple[str, ...]] = {
    "search": ("query",),
    "expand_node": ("path",),
    "get_evidence": ("record_id",),
}

MEMORY_WRITE_ACTIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "add_rule": (
        "ue_memory_add_rule",
        (
            "subject_key",
            "title",
            "body",
            "source_ref",
            "confidence",
            "observed_at_utc",
            "scopes",
            "revision_set",
            "artifacts",
            "details",
        ),
    ),
    "record_finding": (
        "ue_memory_record_finding",
        (
            "record_type",
            "subject_key",
            "title",
            "body",
            "source_kind",
            "source_ref",
            "confidence",
            "observed_at_utc",
            "scopes",
            "revision_set",
            "artifacts",
            "details",
        ),
    ),
    "record_task": (
        "ue_memory_record_task",
        (
            "task_key",
            "title",
            "conclusion",
            "outcome",
            "patch_ref",
            "backup_manifest_ref",
            "validation_evidence_ref",
            "revision_set",
            "scopes",
            "confidence",
            "observed_at_utc",
            "patch_details",
            "backup_manifest_details",
            "validation_evidence_details",
            "details",
        ),
    ),
    "mark_superseded": (
        "ue_memory_mark_superseded",
        ("record_id", "replacement_record_id", "reason"),
    ),
    "validate": ("ue_memory_validate", ()),
    "set_alias": (
        "ue_memory_set_alias",
        ("alias", "canonical", "scope_roots", "notes", "payload"),
    ),
    "delete_alias": (
        "ue_memory_delete_alias",
        ("alias", "payload"),
    ),
}

MEMORY_WRITE_REQUIRED: dict[str, tuple[str, ...]] = {
    "add_rule": ("subject_key", "title", "body"),
    "record_finding": ("record_type", "subject_key", "title", "body"),
    "record_task": (
        "task_key",
        "title",
        "conclusion",
        "outcome",
        "patch_ref",
        "backup_manifest_ref",
        "validation_evidence_ref",
        "revision_set",
    ),
    "mark_superseded": ("record_id", "replacement_record_id", "reason"),
}

MEMORY_KNOWLEDGE_ACTIONS: tuple[str, ...] = (
    "create_node",
    "update_node",
    "delete_node",
    "attach_record",
    "detach_record",
    "add_record",
    "update_record",
    "confirm_record",
)

MEMORY_WORK_ACTIONS: tuple[str, ...] = (
    "plan",
    "start",
    "get",
    "add_todo",
    "complete_todo",
    "reopen_todo",
    "set_next_action",
    "block",
    "resume",
    "complete",
    "cancel",
    "set_links",
)

_MEMORY_READ_HANDLERS = {name: f"ue_memory_{name}" for name in MEMORY_READ_ACTIONS}


def _memory_read_call(raw: dict[str, Any], action: str) -> tuple[str, dict[str, Any]]:
    if action not in MEMORY_READ_ACTIONS:
        raise ValueError(
            f"ue_memory: unknown action {action!r}; expected one of "
            f"{sorted(MEMORY_READ_ACTIONS)}."
        )
    if action == "get" and raw.get("record_id") is None and raw.get("record_ids") is None:
        raise ValueError("ue_memory(action='get') needs record_id or record_ids.")
    for required in MEMORY_READ_REQUIRED.get(action, ()):
        if raw.get(required) is None:
            raise ValueError(f"ue_memory(action={action!r}) needs {required}.")
    params = {
        name: raw[name]
        for name in MEMORY_READ_ACTIONS[action]
        if raw.get(name) is not None
    }
    return _MEMORY_READ_HANDLERS[action], params


def _memory_write_call(
    raw: dict[str, Any], action: str
) -> tuple[str, dict[str, Any]]:
    if action in MEMORY_KNOWLEDGE_ACTIONS:
        return "ue_memory_update_knowledge", {"action": action, "payload": raw.get("payload") or {}}
    if action in MEMORY_WORK_ACTIONS:
        return "ue_memory_update_work", {"action": action, "payload": raw.get("payload") or {}}
    if action not in MEMORY_WRITE_ACTIONS:
        raise ValueError(
            f"ue_memory_write: unknown action {action!r}; expected one of "
            f"{sorted(MEMORY_WRITE_ACTIONS) + list(MEMORY_KNOWLEDGE_ACTIONS) + list(MEMORY_WORK_ACTIONS)}."
        )
    if action == "set_alias":
        payload_obj = raw.get("payload") if isinstance(raw.get("payload"), dict) else {}
        if raw.get("alias") is None and not payload_obj.get("alias"):
            raise ValueError("ue_memory_write(action='set_alias') needs alias.")
        if raw.get("canonical") is None and not payload_obj.get("canonical"):
            raise ValueError("ue_memory_write(action='set_alias') needs canonical.")
    elif action == "delete_alias":
        payload_obj = raw.get("payload") if isinstance(raw.get("payload"), dict) else {}
        if raw.get("alias") is None and not payload_obj.get("alias"):
            raise ValueError("ue_memory_write(action='delete_alias') needs alias.")
    for required in MEMORY_WRITE_REQUIRED.get(action, ()):
        if raw.get(required) is None:
            raise ValueError(f"ue_memory_write(action={action!r}) needs {required}.")
    handler, accepted = MEMORY_WRITE_ACTIONS[action]
    params = {name: raw[name] for name in accepted if raw.get(name) is not None}
    return handler, params


def register_memory_read_tool(
    *,
    server: Any,
    handlers: dict[str, Any],
    read_annotations: Any,
    error_response: Any,
) -> None:
    """Register ``ue_memory`` in front of the read-only memory actions."""

    @server.tool(annotations=read_annotations)
    def ue_memory(
        action: str,
        query: str | None = None,
        record_id: str | None = None,
        record_ids: list[str] | None = None,
        path: str | None = None,
        node_path: str | None = None,
        record_types: list[str] | None = None,
        statuses: list[str] | None = None,
        scope_type: str | None = None,
        scope_key: str | None = None,
        asset_paths: list[str] | None = None,
        detail_level: int | None = None,
        depth: int | None = None,
        budget_chars: int | None = None,
        max_nodes: int | None = None,
        max_records: int | None = None,
        max_depth: int | None = None,
        limit: int | None = None,
        detail: str | None = None,
        max_chars: int | None = None,
        include_history: bool | None = None,
    ) -> dict[str, Any]:
        """One read-only Project Memory entry point: search, get, toc, aliases, get_context, expand_node, get_evidence."""

        try:
            handler_name, params = _memory_read_call(locals(), action)
            return _normalize_facade_result(handlers[handler_name](**params), "ue_memory", action)
        except (TypeError, ValueError, RuntimeError) as exc:
            return error_response("ue_memory", exc, read_only=True)


def register_memory_write_tool(
    *,
    server: Any,
    handlers: dict[str, Any],
    planning_annotations: Any,
    error_response: Any,
) -> None:
    """Register ``ue_memory_write`` in front of the write-side memory actions."""

    @server.tool(annotations=planning_annotations)
    def ue_memory_write(
        action: str,
        payload: dict[str, Any] | None = None,
        subject_key: str | None = None,
        title: str | None = None,
        body: str | None = None,
        record_type: str | None = None,
        source_kind: str | None = None,
        source_ref: str | None = None,
        confidence: float | None = None,
        observed_at_utc: str | None = None,
        scopes: list[dict[str, Any]] | None = None,
        revision_set: list[dict[str, Any]] | None = None,
        artifacts: list[dict[str, Any]] | None = None,
        details: dict[str, Any] | None = None,
        task_key: str | None = None,
        conclusion: str | None = None,
        outcome: str | None = None,
        patch_ref: str | None = None,
        backup_manifest_ref: str | None = None,
        validation_evidence_ref: str | None = None,
        patch_details: dict[str, Any] | None = None,
        backup_manifest_details: dict[str, Any] | None = None,
        validation_evidence_details: dict[str, Any] | None = None,
        record_id: str | None = None,
        replacement_record_id: str | None = None,
        reason: str | None = None,
        alias: str | None = None,
        canonical: str | None = None,
        scope_roots: list[str] | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        """One Project Memory write entry point: add_rule, record_finding, record_task, mark_superseded, validate, set_alias, delete_alias, and the knowledge/work sub-actions."""

        try:
            handler_name, params = _memory_write_call(locals(), action)
            return _normalize_facade_result(handlers[handler_name](**params), "ue_memory_write", action)
        except (TypeError, ValueError, RuntimeError) as exc:
            return error_response("ue_memory_write", exc, read_only=False)


ASSET_PROPERTY_ACTIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "set": (
        "ue_set_asset_property",
        ("asset_path", "property_path", "value", "mode", "description"),
    ),
    "set_reference": (
        "ue_set_asset_reference_property",
        ("asset_path", "property_path", "value", "mode", "description"),
    ),
    "set_structured": (
        "ue_set_asset_structured_property",
        ("asset_path", "property_path", "value", "mode", "description"),
    ),
    "apply": ("ue_apply_asset_property_live", ("plan_id", "confirmation", "change_set_id")),
    "undo": (
        "ue_undo_asset_property_live",
        ("asset_path", "transaction_id", "editor_session_id", "change_set_id"),
    ),
    "discard": (
        "ue_discard_asset_property_live",
        ("asset_path", "transaction_id", "editor_session_id", "change_set_id"),
    ),
}

ASSET_PROPERTY_REQUIRED: dict[str, tuple[str, ...]] = {
    "set": ("asset_path", "property_path", "value"),
    "set_reference": ("asset_path", "property_path"),
    "set_structured": ("asset_path", "property_path", "value"),
    "apply": ("plan_id", "confirmation"),
    "undo": ("asset_path", "transaction_id", "editor_session_id"),
    "discard": ("asset_path", "transaction_id", "editor_session_id"),
}


def _asset_property_call(
    raw: dict[str, Any], action: str
) -> tuple[str, dict[str, Any]]:
    if action not in ASSET_PROPERTY_ACTIONS:
        raise ValueError(
            f"ue_asset_property: unknown action {action!r}; expected one of "
            f"{sorted(ASSET_PROPERTY_ACTIONS)}."
        )
    for required in ASSET_PROPERTY_REQUIRED.get(action, ()):
        if raw.get(required) is None:
            raise ValueError(f"ue_asset_property(action={action!r}) needs {required}.")
    handler, accepted = ASSET_PROPERTY_ACTIONS[action]
    params = {
        name: raw[name]
        for name in accepted
        if raw.get(name) is not None or (name == "value" and action == "set_reference")
    }
    return handler, params


def register_asset_property_tool(
    *,
    server: Any,
    handlers: dict[str, Any],
    annotations: Any,
    error_response: Any,
) -> None:
    """Register ``ue_asset_property`` in front of the six asset-property tools.

    ``set_reference`` keeps an explicit ``value=None`` meaningful: it clears the
    reference, so the facade forwards it instead of treating it as omitted.
    """

    @server.tool(annotations=annotations)
    def ue_asset_property(
        action: str,
        asset_path: str | None = None,
        property_path: str | None = None,
        value: Any = None,
        mode: str = "Plan",
        description: str | None = None,
        plan_id: str | None = None,
        confirmation: str | None = None,
        change_set_id: str | None = None,
        transaction_id: str | None = None,
        editor_session_id: str | None = None,
    ) -> dict[str, Any]:
        """One asset-property entry point: set, set_reference, set_structured (Plan), apply, undo, discard.

        set_reference takes `null` or `{referenceType, path}` where the path must
        already resolve to an existing object or class; the write never creates
        objects or Instanced sub-objects.
        """

        try:
            handler_name, params = _asset_property_call(locals(), action)
            return _normalize_facade_result(handlers[handler_name](**params), "ue_asset_property", action)
        except (TypeError, ValueError, RuntimeError) as exc:
            return error_response("ue_asset_property", exc, read_only=False)


LIVE_WRITE_ACTIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "plan_batch": ("ue_plan_live_write_batch", ("assets", "description")),
    "apply_batch": (
        "ue_apply_live_write_batch",
        ("batch_plan_id", "confirmation", "change_set_id"),
    ),
    "recover_batch": (
        "ue_recover_live_write_batch",
        ("batch_execution_id", "mode", "confirmation"),
    ),
    "verify": ("ue_verify_live_write", ("asset_path", "live_apply_receipt", "change_set_id")),
    "verify_fast": (
        "ue_verify_live_write_fast",
        ("asset_path", "live_apply_receipt", "change_set_id"),
    ),
    "verify_checkpoint": (
        "ue_verify_live_write_checkpoint",
        ("checkpoint_id", "change_set_id", "asset_path"),
    ),
}

LIVE_WRITE_REQUIRED: dict[str, tuple[str, ...]] = {
    "plan_batch": ("assets",),
    "apply_batch": ("batch_plan_id", "confirmation", "change_set_id"),
    "recover_batch": ("batch_execution_id",),
    "verify": ("asset_path",),
    "verify_fast": ("asset_path",),
    "verify_checkpoint": ("checkpoint_id",),
}


def _live_write_call(raw: dict[str, Any], action: str) -> tuple[str, dict[str, Any]]:
    if action not in LIVE_WRITE_ACTIONS:
        raise ValueError(
            f"ue_live_write: unknown action {action!r}; expected one of "
            f"{sorted(LIVE_WRITE_ACTIONS)}."
        )
    for required in LIVE_WRITE_REQUIRED.get(action, ()):
        if raw.get(required) is None:
            raise ValueError(f"ue_live_write(action={action!r}) needs {required}.")
    handler, accepted = LIVE_WRITE_ACTIONS[action]
    params = {name: raw[name] for name in accepted if raw.get(name) is not None}
    return handler, params


def register_live_write_tool(
    *,
    server: Any,
    handlers: dict[str, Any],
    annotations: Any,
    error_response: Any,
) -> None:
    """Register ``ue_live_write`` in front of the six live-write tools.

    The caller passes the destructive annotations: the family can apply a batch,
    save, recover and roll back.
    """

    @server.tool(annotations=annotations)
    def ue_live_write(
        action: str,
        assets: list[dict[str, Any]] | None = None,
        description: str | None = None,
        batch_plan_id: str | None = None,
        confirmation: str | None = None,
        change_set_id: str | None = None,
        batch_execution_id: str | None = None,
        mode: str | None = None,
        asset_path: str | None = None,
        live_apply_receipt: str | None = None,
        checkpoint_id: str | None = None,
    ) -> dict[str, Any]:
        """One live-write entry point: plan_batch, apply_batch, recover_batch, verify, verify_fast, verify_checkpoint."""

        try:
            handler_name, params = _live_write_call(locals(), action)
            return _normalize_facade_result(handlers[handler_name](**params), "ue_live_write", action)
        except (TypeError, ValueError, RuntimeError) as exc:
            return error_response("ue_live_write", exc, read_only=False)


CHANGE_SET_ACTIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "create": ("ue_create_change_set", ("title", "task_id")),
    "get": ("ue_get_change_set", ("change_set_id",)),
    "save_checkpoint": (
        "ue_save_change_set_checkpoint",
        ("batch_execution_id", "mode", "confirmation"),
    ),
    "verify_checkpoint": (
        "ue_verify_change_set_checkpoint",
        ("checkpoint_set_id",),
    ),
}

CHANGE_SET_REQUIRED: dict[str, tuple[str, ...]] = {
    "create": (),
    "get": ("change_set_id",),
    "save_checkpoint": ("batch_execution_id", "mode"),
    "verify_checkpoint": ("checkpoint_set_id",),
}


def _change_set_call(raw: dict[str, Any], action: str) -> tuple[str, dict[str, Any]]:
    if action not in CHANGE_SET_ACTIONS:
        raise ValueError(
            f"ue_change_set: unknown action {action!r}; expected one of "
            f"{sorted(CHANGE_SET_ACTIONS)}."
        )
    for required in CHANGE_SET_REQUIRED.get(action, ()):
        if raw.get(required) is None:
            raise ValueError(f"ue_change_set(action={action!r}) needs {required}.")
    handler, accepted = CHANGE_SET_ACTIONS[action]
    params = {name: raw[name] for name in accepted if raw.get(name) is not None}
    return handler, params


def register_change_set_tool(
    *,
    server: Any,
    handlers: dict[str, Any],
    planning_annotations: Any,
    error_response: Any,
) -> None:
    """Register ``ue_change_set`` in front of create/get and the checkpoint pair.

    The checkpoint handlers come from the workflow registrar through the shared
    handler sink, so the facade can reach both modules' implementations.
    """

    @server.tool(annotations=planning_annotations)
    def ue_change_set(
        action: str,
        title: str | None = None,
        task_id: str | None = None,
        change_set_id: str | None = None,
        batch_execution_id: str | None = None,
        mode: str | None = None,
        confirmation: str | None = None,
        checkpoint_set_id: str | None = None,
    ) -> dict[str, Any]:
        """One Change Set entry point: create, get, save_checkpoint, verify_checkpoint."""

        try:
            handler_name, params = _change_set_call(locals(), action)
            return _normalize_facade_result(handlers[handler_name](**params), "ue_change_set", action)
        except (TypeError, ValueError, RuntimeError) as exc:
            return error_response("ue_change_set", exc, read_only=False)


PATCH_ACTIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "plan": (
        "ue_plan_patch",
        ("asset_path", "operation", "target", "value", "description"),
    ),
    "state": ("ue_get_asset_state", ("asset_path",)),
    "refresh_index": ("ue_refresh_asset_index", ("asset_path", "mode")),
}

PATCH_REQUIRED: dict[str, tuple[str, ...]] = {
    "plan": ("asset_path", "operation"),
    "state": ("asset_path",),
    "refresh_index": ("asset_path",),
}


def _patch_call(raw: dict[str, Any], action: str) -> tuple[str, dict[str, Any]]:
    if action not in PATCH_ACTIONS:
        raise ValueError(
            f"ue_patch: unknown action {action!r}; expected one of "
            f"{sorted(PATCH_ACTIONS)}."
        )
    for required in PATCH_REQUIRED.get(action, ()):
        if raw.get(required) is None:
            raise ValueError(f"ue_patch(action={action!r}) needs {required}.")
    handler, accepted = PATCH_ACTIONS[action]
    params = {name: raw[name] for name in accepted if raw.get(name) is not None}
    return handler, params


def register_patch_tool(
    *,
    server: Any,
    handlers: dict[str, Any],
    annotations: Any,
    error_response: Any,
) -> None:
    """Register ``ue_patch`` in front of plan plus asset-state and index-refresh helpers.

    The caller passes the destructive annotations: index refresh can switch the
    active snapshot pointer on disk.
    """

    @server.tool(annotations=annotations)
    def ue_patch(
        action: str,
        asset_path: str | None = None,
        operation: str | None = None,
        target: dict[str, Any] | None = None,
        value: Any = None,
        description: str | None = None,
        mode: str | None = None,
    ) -> dict[str, Any]:
        """One patch entry point: plan, state, refresh_index."""

        try:
            handler_name, params = _patch_call(locals(), action)
            return _normalize_facade_result(handlers[handler_name](**params), "ue_patch", action)
        except (TypeError, ValueError, RuntimeError) as exc:
            return error_response("ue_patch", exc, read_only=False)


SET_PROPERTY_ACTIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "blueprint_default": (
        "ue_set_blueprint_default",
        ("asset_path", "variable_name", "value", "mode", "description"),
    ),
    "component_property": (
        "ue_set_component_property",
        ("asset_path", "component_name", "property_path", "value", "mode", "description"),
    ),
    "pin_default": (
        "ue_set_pin_default",
        ("asset_path", "graph_guid", "node_guid", "pin_name", "value", "mode", "description"),
    ),
    "material_parameter": (
        "ue_set_material_parameter",
        ("asset_path", "parameter_name", "parameter_type", "value", "mode", "description"),
    ),
}

SET_PROPERTY_REQUIRED: dict[str, tuple[str, ...]] = {
    "blueprint_default": ("asset_path", "variable_name", "value"),
    "component_property": ("asset_path", "component_name", "property_path", "value"),
    "pin_default": ("asset_path", "graph_guid", "node_guid", "pin_name", "value"),
    "material_parameter": ("asset_path", "parameter_name", "parameter_type", "value"),
}

BLUEPRINT_EDIT_ACTIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "move_node": (
        "ue_move_blueprint_node",
        (
            "asset_path",
            "graph_guid",
            "node_guid",
            "x",
            "y",
            "expected_x",
            "expected_y",
            "expected_dirty",
        ),
    ),
    "move_nodes": (
        "ue_move_blueprint_nodes",
        ("asset_path", "graph_guid", "nodes", "edit_session_token"),
    ),
    "begin_session": (
        "ue_begin_blueprint_edit_session",
        ("asset_path", "graph_guid", "experimental"),
    ),
    "end_session": (
        "ue_end_blueprint_edit_session",
        ("edit_session_token", "mode"),
    ),
    "save": (
        "ue_save_authorized_asset",
        ("asset_path", "mode", "save_receipt", "confirmation", "change_set_id", "verification_mode"),
    ),
    "preview_patch": (
        "ue_preview_blueprint_patch_experimental",
        ("asset_path", "graph_guid", "operations"),
    ),
    "apply_patch": (
        "ue_apply_blueprint_patch_experimental",
        ("plan_id", "asset_path", "graph_guid", "operations", "confirmation"),
    ),
    "create_function": (
        "ue_blueprint_create_function",
        (
            "asset_path",
            "function_name",
            "inputs",
            "outputs",
            "is_pure",
            "is_const",
            "access_specifier",
            "category",
            "tooltip",
        ),
    ),
    "edit_function": (
        "ue_blueprint_edit_function",
        (
            "asset_path",
            "function_name",
            "graph_guid",
            "add_inputs",
            "remove_inputs",
            "add_outputs",
            "remove_outputs",
            "is_pure",
            "is_const",
            "access_specifier",
            "category",
            "tooltip",
        ),
    ),
    "remove_function": (
        "ue_blueprint_remove_function",
        ("asset_path", "function_name", "graph_guid"),
    ),
    "create_local_variable": (
        "ue_blueprint_create_local_variable",
        (
            "asset_path",
            "name",
            "variable_type",
            "function_name",
            "graph_guid",
            "container_type",
            "value_type",
            "default_value",
        ),
    ),
    "remove_local_variable": (
        "ue_blueprint_remove_local_variable",
        ("asset_path", "name", "function_name", "graph_guid"),
    ),
    "add_component": (
        "ue_blueprint_add_component",
        (
            "asset_path",
            "component_class",
            "component_name",
            "parent_component_name",
            "attach_socket_name",
            "is_scene_root",
        ),
    ),
    "remove_component": (
        "ue_blueprint_remove_component",
        ("asset_path", "component_name", "promote_children", "reparent_children_to"),
    ),
    "reparent_component": (
        "ue_blueprint_reparent_component",
        ("asset_path", "component_name", "new_parent_component_name", "attach_socket_name"),
    ),
    "add_interface": (
        "ue_blueprint_add_interface",
        ("asset_path", "interface_class"),
    ),
    "remove_interface": (
        "ue_blueprint_remove_interface",
        ("asset_path", "interface_class", "preserve_functions"),
    ),
}

BLUEPRINT_EDIT_REQUIRED: dict[str, tuple[str, ...]] = {
    "move_node": ("asset_path", "graph_guid", "node_guid", "x", "y", "expected_x", "expected_y", "expected_dirty"),
    "move_nodes": ("asset_path", "graph_guid", "nodes"),
    "begin_session": ("asset_path", "graph_guid"),
    "end_session": ("edit_session_token",),
    "save": ("asset_path",),
    "preview_patch": ("asset_path", "graph_guid", "operations"),
    "apply_patch": ("plan_id", "asset_path", "graph_guid", "operations"),
    "create_function": ("asset_path", "function_name"),
    "edit_function": ("asset_path",),
    "remove_function": ("asset_path",),
    "create_local_variable": ("asset_path", "name", "variable_type"),
    "remove_local_variable": ("asset_path", "name"),
    "add_component": ("asset_path", "component_class", "component_name"),
    "remove_component": ("asset_path", "component_name"),
    "reparent_component": ("asset_path", "component_name"),
    "add_interface": ("asset_path", "interface_class"),
    "remove_interface": ("asset_path", "interface_class"),
}


def _normalize_facade_result(result: Any, facade_tool: str, action: str) -> Any:
    """Ensure facade responses always advertise the public facade tool name and action."""
    if isinstance(result, dict):
        normalized = dict(result)
        if "tool" in normalized:
            normalized["tool"] = facade_tool
        normalized.setdefault("action", action)
        return normalized
    return result


def _dispatch_with_required(
    raw: dict[str, Any],
    action: str,
    actions: dict[str, tuple[str, tuple[str, ...]]],
    required: dict[str, tuple[str, ...]],
    tool: str,
) -> tuple[str, dict[str, Any]]:
    if action not in actions:
        raise ValueError(
            f"{tool}: unknown action {action!r}; expected one of {sorted(actions)}."
        )
    for name in required.get(action, ()):
        if raw.get(name) is None:
            raise ValueError(f"{tool}(action={action!r}) needs {name}.")
    handler, accepted = actions[action]
    params = {name: raw[name] for name in accepted if raw.get(name) is not None}
    return handler, params


def register_set_property_tool(
    *,
    server: Any,
    handlers: dict[str, Any],
    planning_annotations: Any,
    error_response: Any,
) -> None:
    """Register ``ue_set_property`` over the four policy-gated property writers."""

    @server.tool(annotations=planning_annotations)
    def ue_set_property(
        action: str,
        asset_path: str | None = None,
        variable_name: str | None = None,
        value: Any = None,
        mode: str = "Plan",
        description: str | None = None,
        component_name: str | None = None,
        property_path: str | None = None,
        graph_guid: str | None = None,
        node_guid: str | None = None,
        pin_name: str | None = None,
        parameter_name: str | None = None,
        parameter_type: str | None = None,
    ) -> dict[str, Any]:
        """One property entry point (Plan): blueprint_default, component_property, pin_default, material_parameter."""

        try:
            handler_name, params = _dispatch_with_required(
                locals(), action, SET_PROPERTY_ACTIONS, SET_PROPERTY_REQUIRED, "ue_set_property"
            )
            return _normalize_facade_result(handlers[handler_name](**params), "ue_set_property", action)
        except (TypeError, ValueError, RuntimeError) as exc:
            return error_response("ue_set_property", exc, read_only=False)


def register_blueprint_edit_tool(
    *,
    server: Any,
    handlers: dict[str, Any],
    annotations: Any,
    error_response: Any,
) -> None:
    """Register ``ue_blueprint_edit`` over move, session and authorized save."""

    @server.tool(annotations=annotations)
    def ue_blueprint_edit(
        action: str,
        asset_path: str | None = None,
        graph_guid: str | None = None,
        node_guid: str | None = None,
        x: int | None = None,
        y: int | None = None,
        expected_x: int | None = None,
        expected_y: int | None = None,
        expected_dirty: bool | None = None,
        nodes: list[dict[str, Any]] | None = None,
        edit_session_token: str | None = None,
        experimental: bool | None = None,
        mode: str | None = None,
        save_receipt: str | None = None,
        confirmation: str | None = None,
        change_set_id: str | None = None,
        verification_mode: str | None = None,
        operations: list[dict[str, Any]] | None = None,
        plan_id: str | None = None,
        function_name: str | None = None,
        inputs: list[dict[str, Any]] | None = None,
        outputs: list[dict[str, Any]] | None = None,
        add_inputs: list[dict[str, Any]] | None = None,
        remove_inputs: list[str] | None = None,
        add_outputs: list[dict[str, Any]] | None = None,
        remove_outputs: list[str] | None = None,
        is_pure: bool | None = None,
        is_const: bool | None = None,
        access_specifier: str | None = None,
        category: str | None = None,
        tooltip: str | None = None,
        name: str | None = None,
        variable_type: str | None = None,
        container_type: str | None = None,
        value_type: str | None = None,
        default_value: str | None = None,
        component_class: str | None = None,
        component_name: str | None = None,
        parent_component_name: str | None = None,
        new_parent_component_name: str | None = None,
        attach_socket_name: str | None = None,
        is_scene_root: bool | None = None,
        promote_children: bool | None = None,
        reparent_children_to: str | None = None,
        interface_class: str | None = None,
        preserve_functions: bool | None = None,
    ) -> dict[str, Any]:
        """One Blueprint edit entry point: move_node, move_nodes, begin_session, end_session, save, preview_patch, apply_patch, create_function, edit_function, remove_function, create_local_variable, remove_local_variable, add_component, remove_component, reparent_component, add_interface, remove_interface."""

        try:
            handler_name, params = _dispatch_with_required(
                locals(), action, BLUEPRINT_EDIT_ACTIONS, BLUEPRINT_EDIT_REQUIRED, "ue_blueprint_edit"
            )
            if handler_name not in handlers:
                raise ValueError(
                    f"ue_blueprint_edit(action={action!r}) requires Blueprint structural edit opt-in "
                    "(--mode dev or --enable-experimental-graphpatch-edit)."
                )
            return _normalize_facade_result(handlers[handler_name](**params), "ue_blueprint_edit", action)
        except (TypeError, ValueError, RuntimeError) as exc:
            return error_response("ue_blueprint_edit", exc, read_only=False)


def register_save_asset_tool(
    *,
    server: Any,
    handlers: dict[str, Any],
    annotations: Any,
    error_response: Any,
) -> None:
    """Register ``ue_save_asset`` as the top-level R3 authorized-save entry point."""

    @server.tool(annotations=annotations)
    def ue_save_asset(
        asset_path: str,
        mode: Literal["Preview", "Commit"] = "Preview",
        save_receipt: str = "",
        confirmation: str = "",
        change_set_id: str = "",
        verification_mode: Literal["immediate", "checkpoint", "resident"] = "resident",
    ) -> dict[str, Any]:
        """Save one dirty loaded asset via Preview + confirmation; defaults to resident verification (0 subprocesses)."""

        try:
            result = handlers["ue_save_authorized_asset"](
                asset_path=asset_path,
                mode=mode,
                save_receipt=save_receipt,
                confirmation=confirmation,
                change_set_id=change_set_id,
                verification_mode=verification_mode,
            )
            if isinstance(result, dict) and result.get("tool") == "ue_save_authorized_asset":
                result = dict(result)
                result["tool"] = "ue_save_asset"
            return result
        except (TypeError, ValueError, RuntimeError) as exc:
            return error_response("ue_save_asset", exc, read_only=False)


__all__ = [
    "ASSET_PROPERTY_ACTIONS",
    "ASSET_PROPERTY_REQUIRED",
    "CHANGE_SET_ACTIONS",
    "CHANGE_SET_REQUIRED",
    "BLUEPRINT_EDIT_ACTIONS",
    "BLUEPRINT_EDIT_REQUIRED",
    "DATATABLE_ACTIONS",
    "LIVE_WRITE_ACTIONS",
    "LIVE_WRITE_REQUIRED",
    "MEMORY_KNOWLEDGE_ACTIONS",
    "MEMORY_READ_ACTIONS",
    "MEMORY_READ_REQUIRED",
    "MEMORY_WORK_ACTIONS",
    "MEMORY_WRITE_ACTIONS",
    "MEMORY_WRITE_REQUIRED",
    "PATCH_ACTIONS",
    "PATCH_REQUIRED",
    "PIE_ACTIONS",
    "SET_PROPERTY_ACTIONS",
    "SET_PROPERTY_REQUIRED",
    "datatable_change",
    "pie_inspect_actor_params",
    "pie_list_actors_params",
    "pie_list_object_properties_params",
    "pie_read_object_properties_params",
    "pie_scalars_params",
    "pie_state_params",
    "pie_world_contexts_params",
    "register_asset_property_tool",
    "register_blueprint_edit_tool",
    "register_save_asset_tool",
    "register_change_set_tool",
    "register_patch_tool",
    "register_set_property_tool",
    "register_consolidated_tools",
    "register_datatable_tool",
    "register_live_write_tool",
    "register_memory_read_tool",
    "register_memory_write_tool",
]

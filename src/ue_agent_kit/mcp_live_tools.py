from __future__ import annotations

import json
import re
from typing import Any, Literal

from .editor_bridge import LiveEditorBridgeService, LiveEditorError
from .mcp_consolidated_tools import (
    pie_inspect_actor_params,
    pie_list_actors_params,
    pie_list_object_properties_params,
    pie_read_object_properties_params,
    pie_scalars_params,
    pie_world_contexts_params,
)

MAX_GRAPH_CONTEXT_BYTES = 700 * 1024
GRAPH_CONTEXT_TOOL_NAME = "ue_get_focused_blueprint_graph_context"
_GUID_PATTERN = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)
_MAX_CONTEXT_OFFSET = 1000000
_MAX_CONTEXT_LIMIT = 500


def _attach_live_memory_hints(
    response: Any,
    memory_service: Any,
    paths: tuple[str, ...] | list[str],
) -> Any:
    if memory_service is None or not isinstance(response, dict):
        return response
    if response.get("ok") is False:
        return response
    try:
        hints = memory_service.get_hints_for_paths(paths, max_hints=3)
        if hints:
            response = dict(response)
            response["memoryHints"] = hints
    except Exception:
        pass
    return response


def _extract_compile_error_paths(response: Any, requested_asset_path: str) -> list[str]:
    if not isinstance(response, dict):
        return []
    inner = response.get("result") if isinstance(response.get("result"), dict) else response
    if not isinstance(inner, dict):
        return []
    paths: list[str] = []
    loaded_bps = inner.get("loadedBlueprints")
    if isinstance(loaded_bps, list):
        for item in loaded_bps:
            if not isinstance(item, dict):
                continue
            status = str(item.get("status", "")).strip().casefold()
            has_issue = (
                status not in {"uptodate", "up_to_date", "up-to-date", "ok", "clean"}
                or int(item.get("errorCount", 0) or 0) > 0
                or int(item.get("warningCount", 0) or 0) > 0
                or item.get("hasErrors") is True
            )
            if not has_issue:
                continue
            for key in ("assetPath", "blueprintPath", "objectPath", "packageName"):
                val = item.get(key)
                if isinstance(val, str) and val.startswith("/Game/") and val not in paths:
                    paths.append(val)
    diagnostics = inner.get("diagnostics") or inner.get("items")
    if isinstance(diagnostics, list):
        for diag in diagnostics:
            if not isinstance(diag, dict):
                continue
            for key in ("assetPath", "blueprintPath", "objectPath"):
                val = diag.get(key)
                if isinstance(val, str) and val.startswith("/Game/") and val not in paths:
                    paths.append(val)
            msg = diag.get("message")
            if isinstance(msg, str) and "/Game/" in msg:
                for match in re.findall(r"/Game/[A-Za-z0-9_./]+", msg):
                    cleaned = match.rstrip(".")
                    if cleaned not in paths:
                        paths.append(cleaned)
    diag_count = int(inner.get("diagnosticCount", 0) or 0) + int(inner.get("matchedDiagnosticCount", 0) or 0)
    if (
        isinstance(requested_asset_path, str)
        and requested_asset_path.startswith("/Game/")
        and (diag_count > 0 or bool(paths))
        and requested_asset_path not in paths
    ):
        paths.insert(0, requested_asset_path)
    return paths


def register_live_read_tools(
    *,
    server: Any,
    live_editor_service: LiveEditorBridgeService,
    index_service: Any,
    audit_report_root: Any,
    read_annotations: Any,
    tool_annotations_type: Any,
    error_response: Any,
    pure_live: bool = False,
    memory_service: Any = None,
) -> None:
    @server.tool(annotations=read_annotations)
    def ue_editor_status() -> dict[str, Any]:
        """Return fixed-project Live Editor availability, version, session, PIE, level, and Dirty summary."""
        return {
            "schemaVersion": "1.0",
            "tool": "ue_editor_status",
            "ok": True,
            "readOnly": True,
            "source": "live-editor-memory",
            "result": live_editor_service.status(),
        }

    @server.tool(annotations=read_annotations)
    def ue_get_selection() -> dict[str, Any]:
        """Return the bounded Actor, Component, Asset, and Object selection from the fixed Editor session."""
        try:
            return live_editor_service.call_tool("ue_get_selection")
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_get_selection", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_get_open_assets() -> dict[str, Any]:
        """Return assets currently opened in registered asset editors in the fixed Editor session."""
        try:
            return live_editor_service.call_tool("ue_get_open_assets")
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_get_open_assets", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_get_dirty_assets() -> dict[str, Any]:
        """Return bounded Dirty /Game packages and their Asset Registry paths from Editor memory."""
        try:
            return live_editor_service.call_tool("ue_get_dirty_assets")
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_get_dirty_assets", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_get_current_level() -> dict[str, Any]:
        """Return the fixed Editor world, persistent/current level, World Partition, and Dirty state."""
        try:
            return live_editor_service.call_tool("ue_get_current_level")
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_get_current_level", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_get_pie_state() -> dict[str, Any]:
        """Return whether the fixed Editor is stopped, playing, or simulating in editor."""
        try:
            return live_editor_service.call_tool("ue_get_pie_state")
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_get_pie_state", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_get_pie_world_contexts(max_contexts: int = 16) -> dict[str, Any]:
        """List bounded live PIE worlds with unique PIE instance ids and Server/Client identification."""
        try:
            return live_editor_service.call_tool(
                "ue_get_pie_world_contexts",
                pie_world_contexts_params(max_contexts=max_contexts),
            )
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_get_pie_world_contexts", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_list_pie_actors(
        world_context_id: str = "",
        pie_instance_id: int = -1,
        offset: int = 0,
        limit: int = 50,
        name_contains: str = "",
        class_contains: str = "",
        tag_contains: str = "",
        world_path: str = "",
    ) -> dict[str, Any]:
        """List a bounded page of Actors inside exactly one PIE world (Server/Client kept apart), filtered by name/class/tag and ordered by object path."""
        try:
            params = pie_list_actors_params(
                world_context_id=world_context_id,
                pie_instance_id=pie_instance_id,
                offset=offset,
                limit=limit,
                name_contains=name_contains,
                class_contains=class_contains,
                tag_contains=tag_contains,
                world_path=world_path,
            )
            return live_editor_service.call_tool("ue_list_pie_actors", params)
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_list_pie_actors", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_inspect_pie_actor(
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
        """Inspect one exact-world PIE Actor (path, class, transform, NetRole) plus bounded component class/path/assets."""
        try:
            return live_editor_service.call_tool(
                "ue_inspect_pie_actor",
                pie_inspect_actor_params(
                    pie_instance_id=pie_instance_id,
                    actor_path=actor_path,
                    actor_guid=actor_guid,
                    actor_name=actor_name,
                    actor_label=actor_label,
                    actor_class_path=actor_class_path,
                    world_path=world_path,
                    max_components=max_components,
                    max_assets_per_component=max_assets_per_component,
                ),
            )
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_inspect_pie_actor", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_get_pie_scalars(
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
        """Read up to 8 named immediate scalar fields from one exact PIE Actor or owned Component (read-only)."""
        try:
            return live_editor_service.call_tool(
                "ue_get_pie_scalars",
                pie_scalars_params(
                    pie_instance_id=pie_instance_id,
                    property_names=property_names,
                    actor_path=actor_path,
                    actor_guid=actor_guid,
                    actor_name=actor_name,
                    actor_label=actor_label,
                    component_path=component_path,
                    component_name=component_name,
                    component_class_path=component_class_path,
                    world_path=world_path,
                    max_string_chars=max_string_chars,
                ),
            )
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_get_pie_scalars", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_list_pie_object_properties(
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
        """List reflected properties of one exact PIE object with kind and per-type support; no Edit/BlueprintVisible gate."""
        try:
            params = pie_list_object_properties_params(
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
                name_contains=name_contains,
                max_properties=max_properties,
            )
            return live_editor_service.call_tool("ue_list_pie_object_properties", params)
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_list_pie_object_properties", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_read_pie_object_properties(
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
        """Read up to 16 named reflected property values from one exact PIE object; containers are paged and object references are identity only."""
        try:
            params = pie_read_object_properties_params(
                pie_instance_id=pie_instance_id,
                property_names=property_names,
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
                offset=offset,
                limit=limit,
                max_string_chars=max_string_chars,
            )
            return live_editor_service.call_tool("ue_read_pie_object_properties", params)
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_read_pie_object_properties", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_get_output_log(
        category: str = "",
        minimum_verbosity: Literal[
            "fatal",
            "error",
            "warning",
            "display",
            "log",
            "verbose",
            "veryverbose",
        ] = "log",
        keyword: str = "",
        since_sequence: int = 0,
        since_utc: str = "",
        until_utc: str = "",
        pie_session_id: int = -1,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Read bounded current-session Output Log entries using category, severity, text, UTC, PIE, and sequence filters."""
        try:
            return live_editor_service.call_tool(
                "ue_get_output_log",
                {
                    "category": category,
                    "minimumVerbosity": minimum_verbosity,
                    "keyword": keyword,
                    "sinceSequence": since_sequence,
                    "sinceUtc": since_utc,
                    "untilUtc": until_utc,
                    "pieSessionId": pie_session_id,
                    "limit": limit,
                },
            )
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_get_output_log", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_get_compile_errors(
        asset_path: str = "",
        since_sequence: int = 0,
        pie_session_id: int = -1,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Return captured compiler-related warnings/errors plus current loaded Blueprint compile status."""
        try:
            response = live_editor_service.call_tool(
                "ue_get_compile_errors",
                {
                    "assetPath": asset_path,
                    "sinceSequence": since_sequence,
                    "pieSessionId": pie_session_id,
                    "limit": limit,
                },
            )
            error_paths = _extract_compile_error_paths(response, asset_path)
            if error_paths:
                response = _attach_live_memory_hints(response, memory_service, error_paths)
            return response
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_get_compile_errors", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_inspect_asset_live(asset_path: str) -> dict[str, Any]:
        """Inspect one exact /Game asset in Asset Registry and current Editor memory without loading or modifying it."""
        try:
            response = live_editor_service.call_tool(
                "ue_inspect_asset_live",
                {"assetPath": asset_path},
            )
            return _attach_live_memory_hints(response, memory_service, (asset_path,))
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_inspect_asset_live", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_get_niagara_module_stack(
        system_path: str,
        include_inputs: bool = True,
        max_modules: int = 128,
        max_inputs_per_module: int = 32,
    ) -> dict[str, Any]:
        """Read a Niagara System's real Module Stack by execution stage with module order and input value sources, read-only."""
        try:
            if (
                not isinstance(system_path, str)
                or not system_path.startswith("/Game/")
                or "\\" in system_path
                or ".." in system_path
                or ":" in system_path
                or any(ord(character) < 32 for character in system_path)
            ):
                raise LiveEditorError(
                    "live-editor-invalid-parameters",
                    "system_path must be one exact /Game package or object path.",
                )
            if not isinstance(include_inputs, bool):
                raise LiveEditorError(
                    "live-editor-invalid-parameters",
                    "include_inputs must be a boolean.",
                )
            if type(max_modules) is not int or not 1 <= max_modules <= 1024:
                raise LiveEditorError(
                    "live-editor-invalid-parameters",
                    "max_modules must be an integer in [1, 1024].",
                )
            if type(max_inputs_per_module) is not int or not 0 <= max_inputs_per_module <= 256:
                raise LiveEditorError(
                    "live-editor-invalid-parameters",
                    "max_inputs_per_module must be an integer in [0, 256].",
                )
            return live_editor_service.call_tool(
                "ue_get_niagara_module_stack",
                {
                    "systemPath": system_path,
                    "includeInputs": include_inputs,
                    "maxModules": max_modules,
                    "maxInputsPerModule": max_inputs_per_module,
                },
            )
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_get_niagara_module_stack", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_get_blueprint_graph_selection() -> dict[str, Any]:
        """Return the focused Graph and bounded selected Nodes from the most recently active ordinary Blueprint Editor."""
        try:
            return live_editor_service.call_tool("ue_get_blueprint_graph_selection")
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_get_blueprint_graph_selection", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_get_blueprint_graph_layout_preflight() -> dict[str, Any]:
        """Read the exact focused Blueprint graph revision, fingerprint, node IDs, and positions for layout planning only."""
        try:
            return live_editor_service.call_tool("ue_get_blueprint_graph_layout_preflight")
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            return error_response("ue_get_blueprint_graph_layout_preflight", exc, read_only=True)

    @server.tool(annotations=read_annotations)
    def ue_get_focused_blueprint_graph_context() -> dict[str, Any]:
        """Return the exact focused ordinary Blueprint graph canonical context, read-only, without opening or focusing assets."""
        try:
            payload = live_editor_service.call_tool(GRAPH_CONTEXT_TOOL_NAME)
            result = payload.get("result")
            if not isinstance(result, dict):
                raise LiveEditorError(
                    "live-editor-invalid-response",
                    "The Editor Bridge returned an invalid graph context object.",
                )
            if result.get("available") is not True:
                raise LiveEditorError(
                    str(result.get("reasonCode") or "blueprint-graph-context-unavailable"),
                    str(result.get("reason") or "No focused ordinary Blueprint graph is available."),
                )
            if result.get("readOnly") is not True:
                raise LiveEditorError(
                    "blueprint-graph-context-not-readonly",
                    "The Editor Bridge did not mark the graph context as read-only.",
                )
            encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
            if len(encoded) > MAX_GRAPH_CONTEXT_BYTES:
                raise LiveEditorError(
                    "blueprint-graph-context-too-large",
                    "The focused graph context exceeds the 700 KiB read-only boundary.",
                )
            payload["writeAuthorized"] = False
            payload["editorVerified"] = False
            payload["contextOnly"] = True
            return payload
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            response = error_response(GRAPH_CONTEXT_TOOL_NAME, exc, read_only=True)
            response["writeAuthorized"] = False
            response["editorVerified"] = False
            response["contextOnly"] = True
            return response

    @server.tool(annotations=read_annotations)
    def ue_get_blueprint_graph_context(
        asset_path: str,
        graph_guid: str = "",
        offset: int = 0,
        limit: int = 200,
    ) -> dict[str, Any]:
        """Read any Blueprint's canonical graph context by asset path (optional graph, paginated nodes) without opening or focusing it."""
        try:
            if (
                not isinstance(asset_path, str)
                or not asset_path.startswith("/Game/")
                or "." not in asset_path
                or "\\" in asset_path
                or ".." in asset_path
                or ":" in asset_path
                or any(ord(character) < 32 for character in asset_path)
            ):
                raise LiveEditorError(
                    "live-editor-invalid-parameters",
                    "asset_path must be one exact /Game Object Path.",
                )
            if graph_guid:
                if (
                    not isinstance(graph_guid, str)
                    or _GUID_PATTERN.fullmatch(graph_guid) is None
                ):
                    raise LiveEditorError(
                        "live-editor-invalid-parameters",
                        "graph_guid must be one canonical lowercase hyphenated GUID.",
                    )
            if type(offset) is not int or not 0 <= offset <= _MAX_CONTEXT_OFFSET:
                raise LiveEditorError(
                    "live-editor-invalid-parameters",
                    f"offset must be an integer in [0, {_MAX_CONTEXT_OFFSET}].",
                )
            if type(limit) is not int or not 1 <= limit <= _MAX_CONTEXT_LIMIT:
                raise LiveEditorError(
                    "live-editor-invalid-parameters",
                    f"limit must be an integer in [1, {_MAX_CONTEXT_LIMIT}].",
                )
            request: dict[str, Any] = {
                "assetPath": asset_path,
                "offset": offset,
                "limit": limit,
            }
            if graph_guid:
                request["graphGuid"] = graph_guid
            payload = live_editor_service.call_method(
                "editor.getBlueprintGraphContext", request
            )
            # call_method returns the bridge's result object directly; only call_tool
            # wraps it under a "result" key. Reading payload["result"] here always
            # yielded None and surfaced live-editor-invalid-response for every asset.
            result = payload
            if not isinstance(result, dict):
                raise LiveEditorError(
                    "live-editor-invalid-response",
                    "The Editor Bridge returned an invalid graph context object.",
                )
            if result.get("available") is not True:
                raise LiveEditorError(
                    str(result.get("reasonCode") or "blueprint-graph-context-unavailable"),
                    str(result.get("reason") or "The graph context is unavailable."),
                )
            if result.get("readOnly") is not True:
                raise LiveEditorError(
                    "blueprint-graph-context-not-readonly",
                    "The Editor Bridge did not mark the graph context as read-only.",
                )
            encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
            if len(encoded) > MAX_GRAPH_CONTEXT_BYTES:
                raise LiveEditorError(
                    "blueprint-graph-context-too-large",
                    "The graph context exceeds the 700 KiB read-only boundary.",
                )
            payload["writeAuthorized"] = False
            payload["editorVerified"] = False
            payload["contextOnly"] = True
            return _attach_live_memory_hints(payload, memory_service, (asset_path,))
        except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError) as exc:
            response = error_response("ue_get_blueprint_graph_context", exc, read_only=True)
            response["writeAuthorized"] = False
            response["editorVerified"] = False
            response["contextOnly"] = True
            return response

    # Pure-live mode exposes only the bounded read set above: graph-layout
    # preview and the retarget readers are deliberately not registered.
    if pure_live:
        return

    from .mcp_graph_layout_preview import register_graph_layout_preview_tool

    register_graph_layout_preview_tool(
        server=server,
        live_editor_service=live_editor_service,
        read_annotations=read_annotations,
        error_response=error_response,
    )

    # Retarget read-only tools keep the live-read group order matching the
    # Tool Registry while living in their own module.
    from .mcp_retarget_tools import register_retarget_tools

    register_retarget_tools(
        server=server,
        live_editor_service=live_editor_service,
        index_service=index_service,
        report_root=audit_report_root,
        read_annotations=read_annotations,
        tool_annotations_type=tool_annotations_type,
        error_response=error_response,
    )

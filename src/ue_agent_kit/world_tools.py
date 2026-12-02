"""Live World / World Partition / Level Instance / HLOD MCP facades (Phase P0-A).

Registers two domain facades:
  - ``ue_world`` (R0, live-read): bounded read-only inspection via ``editor.world.inspect``
  - ``ue_world_edit`` (R2/R3, live-action): World Settings, World Partition, Level Instance,
    HLOD Layer, cross-map batch editing, and explicit R3 OFPA/map save via
    ``editor.world.previewEdit``, ``editor.world.applyEdit``, and ``editor.world.save``.

Security invariants:
  - All paths must stay under authorized ``/Game/`` content (and obey WritePolicy roots
    when a workflow service is active).
  - Edits run inside atomic ``FScopedTransaction`` in Editor memory and NEVER auto-save.
  - ``save_map`` is an explicit R3 action requiring ``commit_enabled`` and an exact
    confirmation token returned by its ``dry_run=True`` preview.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable

from .editor_bridge import LiveEditorError

WORLD_INSPECT_TOOL_NAME = "ue_world"
WORLD_EDIT_TOOL_NAME = "ue_world_edit"

WORLD_INSPECT_METHOD = "editor.world.inspect"
WORLD_PREVIEW_EDIT_METHOD = "editor.world.previewEdit"
WORLD_APPLY_EDIT_METHOD = "editor.world.applyEdit"
WORLD_SAVE_METHOD = "editor.world.save"

MAX_REQUEST_BYTES = 128 * 1024
MAX_BATCH_MAPS = 64

WORLD_READ_ACTIONS: tuple[str, ...] = (
    "list_maps",
    "inspect_world",
    "inspect_world_partition",
    "inspect_level_instances",
    "inspect_data_layers",
    "inspect_hlod_config",
)

WORLD_EDIT_ACTIONS: tuple[str, ...] = (
    "set_world_settings",
    "configure_world_partition",
    "edit_level_instance",
    "batch_edit_level_instances",
    "add_level_instance",
    "remove_level_instance",
    "manage_hlod_layer",
    "configure_hlod_layer",
    "batch_configure_maps",
    "save_map",
)

_GUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}$"
)


class WorldToolError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _check_game_path(value: Any, label: str, *, allow_empty: bool = False) -> str:
    if value is None or value == "":
        if allow_empty:
            return ""
        raise WorldToolError("world-invalid-parameters", f"{label} must be a non-empty /Game/ path.")
    if (
        not isinstance(value, str)
        or len(value) > 512
        or not value.startswith("/Game/")
        or "\\" in value
        or ".." in value
        or ":" in value
        or any(ord(ch) < 32 or ord(ch) == 0x7F for ch in value)
    ):
        raise WorldToolError(
            "world-invalid-parameters",
            f"{label} must be an authorized /Game/... path without traversal or control characters.",
        )
    return value.strip()


def _check_path_prefix(value: Any, label: str) -> str:
    if value is None or value == "":
        return "/Game"
    if (
        not isinstance(value, str)
        or len(value) > 512
        or not (value == "/Game" or value.startswith("/Game/"))
        or "\\" in value
        or ".." in value
        or ":" in value
        or any(ord(ch) < 32 or ord(ch) == 0x7F for ch in value)
    ):
        raise WorldToolError(
            "world-invalid-parameters",
            f"{label} must stay within /Game.",
        )
    return value.strip()


def _check_guid(value: Any, label: str) -> str:
    if not isinstance(value, str) or _GUID_RE.fullmatch(value.strip()) is None:
        raise WorldToolError("world-invalid-parameters", f"{label} must be a valid GUID string.")
    return value.strip()


def _check_payload_size(payload: dict[str, Any]) -> None:
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_REQUEST_BYTES:
        raise WorldToolError(
            "world-request-too-large",
            f"World tool payload exceeds {MAX_REQUEST_BYTES} bytes.",
        )


def _check_write_policy_path(workflow_service: Any | None, path: str, label: str) -> None:
    if workflow_service is None or not path:
        return
    policy = getattr(workflow_service, "policy", None)
    if policy is None:
        return
    allow_roots = getattr(policy, "allow_roots", None) or ()
    if not allow_roots:
        return
    pkg_part = path.split(".", 1)[0]
    for root in allow_roots:
        norm_root = str(root).rstrip("/")
        if pkg_part == norm_root or pkg_part.startswith(norm_root + "/"):
            return
    raise WorldToolError(
        "world-policy-root-rejected",
        f"{label} '{path}' is outside the active WritePolicy allow_roots ({', '.join(allow_roots)}).",
    )


def _save_confirmation_phrase(packages: list[str]) -> str:
    digest = hashlib.sha256("\n".join(sorted(packages)).encode("utf-8")).hexdigest()[:12]
    return f"SAVE WORLD {len(packages)} {digest}"


def build_world_inspect_params(
    *,
    action: str,
    map_path: str = "",
    path_prefix: str = "/Game",
    name_contains: str = "",
    include_references: bool = False,
    include_all_world_settings: bool = False,
    world_settings_properties: list[str] | None = None,
    include_actor_desc_summary: bool = True,
    label_contains: str = "",
    world_asset_contains: str = "",
    behavior_filter: str = "",
    check_conflicts: bool = True,
    include_nested: bool = False,
    max_depth: int = 2,
    hlod_layer_paths: list[str] | None = None,
    follow_parent_chain: bool = True,
    offset: int = 0,
    limit: int = 100,
) -> dict[str, Any]:
    if action not in WORLD_READ_ACTIONS:
        raise WorldToolError(
            "world-unsupported-action",
            f"Unknown ue_world action '{action}'. Expected one of: {', '.join(WORLD_READ_ACTIONS)}.",
        )
    if offset < 0 or limit < 1 or limit > 500:
        raise WorldToolError(
            "world-invalid-parameters",
            "offset must be >= 0 and limit must be between 1 and 500.",
        )

    params: dict[str, Any] = {"action": action}
    if action == "list_maps":
        params["pathPrefix"] = _check_path_prefix(path_prefix, "path_prefix")
        if name_contains:
            params["nameContains"] = name_contains
        params["includeReferences"] = bool(include_references)
        params["offset"] = int(offset)
        params["limit"] = int(limit)
    elif action == "inspect_world":
        if map_path:
            params["mapPath"] = _check_game_path(map_path, "map_path")
        params["includeAllWorldSettings"] = bool(include_all_world_settings)
        if world_settings_properties:
            params["worldSettingsProperties"] = list(world_settings_properties)
    elif action == "inspect_world_partition":
        if map_path:
            params["mapPath"] = _check_game_path(map_path, "map_path")
        params["includeActorDescSummary"] = bool(include_actor_desc_summary)
    elif action == "inspect_level_instances":
        if map_path:
            params["mapPath"] = _check_game_path(map_path, "map_path")
        if label_contains:
            params["labelContains"] = label_contains
        if world_asset_contains:
            params["worldAssetContains"] = world_asset_contains
        if behavior_filter:
            params["behaviorFilter"] = behavior_filter
        params["checkConflicts"] = bool(check_conflicts)
        params["includeNested"] = bool(include_nested)
        params["maxDepth"] = max(1, min(int(max_depth), 5))
        params["offset"] = int(offset)
        params["limit"] = int(limit)
    elif action == "inspect_data_layers":
        if map_path:
            params["mapPath"] = _check_game_path(map_path, "map_path")
    elif action == "inspect_hlod_config":
        if map_path:
            params["mapPath"] = _check_game_path(map_path, "map_path")
        if hlod_layer_paths:
            params["hlodLayerPaths"] = [
                _check_game_path(p, f"hlod_layer_paths[{idx}]")
                for idx, p in enumerate(hlod_layer_paths)
            ]
        params["followParentChain"] = bool(follow_parent_chain)

    _check_payload_size(params)
    return params


def build_world_edit_params(
    *,
    action: str,
    workflow_service: Any | None = None,
    map_path: str = "",
    map_paths: list[str] | None = None,
    properties: dict[str, Any] | None = None,
    enable_streaming: bool | None = None,
    default_hlod_layer: Any = ...,
    runtime_hash_class: str = "",
    server_streaming_mode: str = "",
    server_streaming_out_mode: str = "",
    data_layers_logic_operator: str = "",
    allow_showing_hlods_in_editor: bool | None = None,
    partitions: list[dict[str, Any]] | None = None,
    actor_guid: str = "",
    actor_guids: list[str] | None = None,
    label: str = "",
    label_contains: str = "",
    world_asset: str = "",
    world_asset_contains: str = "",
    current_behavior: str = "",
    runtime_behavior: str = "",
    hlod_layer: Any = ...,
    is_spatially_loaded: bool | None = None,
    runtime_grid: str | None = None,
    location: dict[str, float] | None = None,
    rotation: dict[str, float] | None = None,
    mode: str = "",
    asset_path: str = "",
    source_asset_path: str = "",
    layer_type: str = "",
    parent_layer: Any = ...,
    cell_size: int | None = None,
    loading_range: float | None = None,
    builder_settings: dict[str, Any] | None = None,
    force: bool = False,
    source_map_path: str = "",
    discover_sublevels: bool = False,
    path_prefix: str = "",
    world_settings: dict[str, Any] | None = None,
    world_partition: dict[str, Any] | None = None,
    level_instances: dict[str, Any] | None = None,
    landscape_hlod: dict[str, Any] | None = None,
    stop_on_error: bool = False,
    include_world_package: bool = True,
    include_external_actors: bool = True,
    asset_paths: list[str] | None = None,
) -> dict[str, Any]:
    if action not in WORLD_EDIT_ACTIONS:
        raise WorldToolError(
            "world-unsupported-action",
            f"Unknown ue_world_edit action '{action}'. Expected one of: {', '.join(WORLD_EDIT_ACTIONS)}.",
        )

    params: dict[str, Any] = {"action": action}

    if map_path:
        checked = _check_game_path(map_path, "map_path")
        _check_write_policy_path(workflow_service, checked, "map_path")
        params["mapPath"] = checked

    if map_paths:
        if len(map_paths) > MAX_BATCH_MAPS:
            raise WorldToolError(
                "world-limit-exceeded",
                f"map_paths supports at most {MAX_BATCH_MAPS} entries.",
            )
        checked_maps: list[str] = []
        for idx, raw in enumerate(map_paths):
            checked = _check_game_path(raw, f"map_paths[{idx}]")
            _check_write_policy_path(workflow_service, checked, f"map_paths[{idx}]")
            checked_maps.append(checked)
        params["mapPaths"] = checked_maps

    if action == "set_world_settings":
        if not isinstance(properties, dict) or not properties:
            raise WorldToolError(
                "world-invalid-parameters",
                "set_world_settings requires a non-empty properties object.",
            )
        params["properties"] = properties

    elif action == "configure_world_partition":
        if enable_streaming is not None:
            params["enableStreaming"] = bool(enable_streaming)
        if default_hlod_layer is not ...:
            params["defaultHLODLayer"] = (
                None
                if default_hlod_layer is None or default_hlod_layer == ""
                else _check_game_path(default_hlod_layer, "default_hlod_layer")
            )
        if runtime_hash_class:
            params["runtimeHashClass"] = runtime_hash_class
        if server_streaming_mode:
            params["serverStreamingMode"] = server_streaming_mode
        if server_streaming_out_mode:
            params["serverStreamingOutMode"] = server_streaming_out_mode
        if data_layers_logic_operator:
            params["dataLayersLogicOperator"] = data_layers_logic_operator
        if allow_showing_hlods_in_editor is not None:
            params["allowShowingHLODsInEditor"] = bool(allow_showing_hlods_in_editor)
        if partitions is not None:
            params["partitions"] = partitions

    elif action in {"edit_level_instance", "batch_edit_level_instances"}:
        if actor_guid:
            params["actorGuid"] = _check_guid(actor_guid, "actor_guid")
        if actor_guids:
            params["actorGuids"] = [
                _check_guid(g, f"actor_guids[{idx}]") for idx, g in enumerate(actor_guids)
            ]
        if label_contains:
            params["labelContains"] = label_contains
        if world_asset_contains:
            params["worldAssetContains"] = world_asset_contains
        if current_behavior:
            params["currentBehavior"] = current_behavior
        if runtime_behavior:
            params["runtimeBehavior"] = runtime_behavior
        if world_asset:
            params["worldAsset"] = _check_game_path(world_asset, "world_asset")
        if hlod_layer is not ...:
            params["hlodLayer"] = (
                None
                if hlod_layer is None or hlod_layer == ""
                else _check_game_path(hlod_layer, "hlod_layer")
            )
        if is_spatially_loaded is not None:
            params["isSpatiallyLoaded"] = bool(is_spatially_loaded)
        if runtime_grid is not None:
            params["runtimeGrid"] = runtime_grid
        if properties:
            params["properties"] = properties

    elif action == "add_level_instance":
        params["worldAsset"] = _check_game_path(world_asset, "world_asset")
        if label:
            params["label"] = label
        if runtime_behavior:
            params["runtimeBehavior"] = runtime_behavior
        if hlod_layer is not ...:
            params["hlodLayer"] = (
                None
                if hlod_layer is None or hlod_layer == ""
                else _check_game_path(hlod_layer, "hlod_layer")
            )
        if is_spatially_loaded is not None:
            params["isSpatiallyLoaded"] = bool(is_spatially_loaded)
        if runtime_grid is not None:
            params["runtimeGrid"] = runtime_grid
        if location is not None:
            params["location"] = location
        if rotation is not None:
            params["rotation"] = rotation

    elif action == "remove_level_instance":
        params["actorGuid"] = _check_guid(actor_guid, "actor_guid")

    elif action in {"manage_hlod_layer", "configure_hlod_layer"}:
        effective_mode = mode or ("configure" if action == "configure_hlod_layer" else "")
        if effective_mode not in {"create", "duplicate", "configure", "delete"}:
            raise WorldToolError(
                "world-invalid-parameters",
                "mode must be one of: create, duplicate, configure, delete.",
            )
        params["mode"] = effective_mode
        checked_asset = _check_game_path(asset_path, "asset_path")
        _check_write_policy_path(workflow_service, checked_asset, "asset_path")
        params["assetPath"] = checked_asset
        if source_asset_path:
            params["sourceAssetPath"] = _check_game_path(source_asset_path, "source_asset_path")
        if layer_type:
            params["layerType"] = layer_type
        if parent_layer is not ...:
            params["parentLayer"] = (
                None
                if parent_layer is None or parent_layer == ""
                else _check_game_path(parent_layer, "parent_layer")
            )
        if is_spatially_loaded is not None:
            params["isSpatiallyLoaded"] = bool(is_spatially_loaded)
        if cell_size is not None:
            params["cellSize"] = int(cell_size)
        if loading_range is not None:
            params["loadingRange"] = float(loading_range)
        if builder_settings:
            params["builderSettings"] = builder_settings
        if force:
            params["force"] = True

    elif action == "batch_configure_maps":
        if source_map_path:
            params["sourceMapPath"] = _check_game_path(source_map_path, "source_map_path")
        params["discoverSublevels"] = bool(discover_sublevels)
        if path_prefix:
            params["pathPrefix"] = _check_path_prefix(path_prefix, "path_prefix")
        if world_settings:
            params["worldSettings"] = world_settings
        if world_partition:
            params["worldPartition"] = world_partition
        if level_instances:
            params["levelInstances"] = level_instances
        if landscape_hlod:
            params["landscapeHlod"] = landscape_hlod
        params["stopOnError"] = bool(stop_on_error)

    elif action == "save_map":
        params["includeWorldPackage"] = bool(include_world_package)
        params["includeExternalActors"] = bool(include_external_actors)
        if actor_guids:
            params["actorGuids"] = [
                _check_guid(g, f"actor_guids[{idx}]") for idx, g in enumerate(actor_guids)
            ]
        if asset_paths:
            if len(asset_paths) > MAX_BATCH_MAPS:
                raise WorldToolError(
                    "world-limit-exceeded",
                    f"asset_paths supports at most {MAX_BATCH_MAPS} entries.",
                )
            checked_assets: list[str] = []
            for idx, raw in enumerate(asset_paths):
                checked = _check_game_path(raw, f"asset_paths[{idx}]")
                _check_write_policy_path(workflow_service, checked, f"asset_paths[{idx}]")
                checked_assets.append(checked)
            params["assetPaths"] = checked_assets

    _check_payload_size(params)
    return params


def register_world_read_tools(
    *,
    server: Any,
    live_editor_service: Any,
    read_annotations: Any,
    error_response: Callable[[str, str, dict[str, Any] | None], dict[str, Any]],
) -> None:
    """Register the R0 ``ue_world`` live inspection facade."""

    @server.tool(
        name=WORLD_INSPECT_TOOL_NAME,
        description=(
            "Read-only Live Editor inspection for Worlds, World Settings, World Partition "
            "(both RuntimeHashSet and RuntimeSpatialHash), Level Instances (including unloaded "
            "WP descriptors and parent/child streaming conflicts), DataLayers, and HLOD Layers. "
            "Actions: list_maps, inspect_world, inspect_world_partition, inspect_level_instances, "
            "inspect_data_layers, inspect_hlod_config."
        ),
        annotations=read_annotations,
    )
    def ue_world(
        action: str,
        map_path: str = "",
        path_prefix: str = "/Game",
        name_contains: str = "",
        include_references: bool = False,
        include_all_world_settings: bool = False,
        world_settings_properties: list[str] | None = None,
        include_actor_desc_summary: bool = True,
        label_contains: str = "",
        world_asset_contains: str = "",
        behavior_filter: str = "",
        check_conflicts: bool = True,
        include_nested: bool = False,
        max_depth: int = 2,
        hlod_layer_paths: list[str] | None = None,
        follow_parent_chain: bool = True,
        offset: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        try:
            params = build_world_inspect_params(
                action=action,
                map_path=map_path,
                path_prefix=path_prefix,
                name_contains=name_contains,
                include_references=include_references,
                include_all_world_settings=include_all_world_settings,
                world_settings_properties=world_settings_properties,
                include_actor_desc_summary=include_actor_desc_summary,
                label_contains=label_contains,
                world_asset_contains=world_asset_contains,
                behavior_filter=behavior_filter,
                check_conflicts=check_conflicts,
                include_nested=include_nested,
                max_depth=max_depth,
                hlod_layer_paths=hlod_layer_paths,
                follow_parent_chain=follow_parent_chain,
                offset=offset,
                limit=limit,
            )
            return live_editor_service.call(WORLD_INSPECT_METHOD, params)
        except WorldToolError as exc:
            return error_response(exc.code, exc.message, {"action": action})
        except LiveEditorError as exc:
            return error_response(exc.code, exc.message, {"action": action})


def register_world_edit_tools(
    *,
    server: Any,
    live_editor_service: Any,
    workflow_service: Any | None,
    tool_annotations_type: Any,
    error_response: Callable[[str, str, dict[str, Any] | None], dict[str, Any]],
) -> None:
    """Register the R2/R3 ``ue_world_edit`` facade for World/WP/LevelInstance/HLOD edits & save."""

    destructive_annotations = tool_annotations_type(
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=False,
        openWorldHint=False,
    )

    @server.tool(
        name=WORLD_EDIT_TOOL_NAME,
        description=(
            "Live Editor World/Map structural editing and explicit OFPA-aware map save. "
            "Requires [UEAgentKit] WorldStructuralEdit=True in DefaultEngine.ini. "
            "Memory edits run inside atomic FScopedTransaction and NEVER auto-save; pass "
            "dry_run=True to preview diffs first. Actions: set_world_settings, "
            "configure_world_partition, edit_level_instance, batch_edit_level_instances, "
            "add_level_instance, remove_level_instance, manage_hlod_layer, configure_hlod_layer, "
            "batch_configure_maps, save_map (R3 explicit save: run dry_run=True first to obtain "
            "exact confirmation phrase)."
        ),
        annotations=destructive_annotations,
    )
    def ue_world_edit(
        action: str,
        dry_run: bool = False,
        confirmation: str = "",
        map_path: str = "",
        map_paths: list[str] | None = None,
        properties: dict[str, Any] | None = None,
        enable_streaming: bool | None = None,
        default_hlod_layer: str | None = None,
        clear_default_hlod_layer: bool = False,
        runtime_hash_class: str = "",
        server_streaming_mode: str = "",
        server_streaming_out_mode: str = "",
        data_layers_logic_operator: str = "",
        allow_showing_hlods_in_editor: bool | None = None,
        partitions: list[dict[str, Any]] | None = None,
        actor_guid: str = "",
        actor_guids: list[str] | None = None,
        label: str = "",
        label_contains: str = "",
        world_asset: str = "",
        world_asset_contains: str = "",
        current_behavior: str = "",
        runtime_behavior: str = "",
        hlod_layer: str | None = None,
        clear_hlod_layer: bool = False,
        is_spatially_loaded: bool | None = None,
        runtime_grid: str | None = None,
        location: dict[str, float] | None = None,
        rotation: dict[str, float] | None = None,
        mode: str = "",
        asset_path: str = "",
        source_asset_path: str = "",
        layer_type: str = "",
        parent_layer: str | None = None,
        clear_parent_layer: bool = False,
        cell_size: int | None = None,
        loading_range: float | None = None,
        builder_settings: dict[str, Any] | None = None,
        force: bool = False,
        source_map_path: str = "",
        discover_sublevels: bool = False,
        path_prefix: str = "",
        world_settings: dict[str, Any] | None = None,
        world_partition: dict[str, Any] | None = None,
        level_instances: dict[str, Any] | None = None,
        landscape_hlod: dict[str, Any] | None = None,
        stop_on_error: bool = False,
        include_world_package: bool = True,
        include_external_actors: bool = True,
        asset_paths: list[str] | None = None,
    ) -> dict[str, Any]:
        try:
            resolved_default_hlod: Any = (
                None if clear_default_hlod_layer else (default_hlod_layer if default_hlod_layer is not None else ...)
            )
            resolved_hlod: Any = (
                None if clear_hlod_layer else (hlod_layer if hlod_layer is not None else ...)
            )
            resolved_parent_layer: Any = (
                None if clear_parent_layer else (parent_layer if parent_layer is not None else ...)
            )

            params = build_world_edit_params(
                action=action,
                workflow_service=workflow_service,
                map_path=map_path,
                map_paths=map_paths,
                properties=properties,
                enable_streaming=enable_streaming,
                default_hlod_layer=resolved_default_hlod,
                runtime_hash_class=runtime_hash_class,
                server_streaming_mode=server_streaming_mode,
                server_streaming_out_mode=server_streaming_out_mode,
                data_layers_logic_operator=data_layers_logic_operator,
                allow_showing_hlods_in_editor=allow_showing_hlods_in_editor,
                partitions=partitions,
                actor_guid=actor_guid,
                actor_guids=actor_guids,
                label=label,
                label_contains=label_contains,
                world_asset=world_asset,
                world_asset_contains=world_asset_contains,
                current_behavior=current_behavior,
                runtime_behavior=runtime_behavior,
                hlod_layer=resolved_hlod,
                is_spatially_loaded=is_spatially_loaded,
                runtime_grid=runtime_grid,
                location=location,
                rotation=rotation,
                mode=mode,
                asset_path=asset_path,
                source_asset_path=source_asset_path,
                layer_type=layer_type,
                parent_layer=resolved_parent_layer,
                cell_size=cell_size,
                loading_range=loading_range,
                builder_settings=builder_settings,
                force=force,
                source_map_path=source_map_path,
                discover_sublevels=discover_sublevels,
                path_prefix=path_prefix,
                world_settings=world_settings,
                world_partition=world_partition,
                level_instances=level_instances,
                landscape_hlod=landscape_hlod,
                stop_on_error=stop_on_error,
                include_world_package=include_world_package,
                include_external_actors=include_external_actors,
                asset_paths=asset_paths,
            )

            if action == "save_map":
                preview_params = dict(params)
                preview_params["dryRun"] = True
                preview = live_editor_service.call(WORLD_SAVE_METHOD, preview_params)
                dirty_pkgs = [
                    str(entry.get("packageName", ""))
                    for entry in preview.get("packages", [])
                    if isinstance(entry, dict) and entry.get("packageName")
                ]
                expected_confirmation = _save_confirmation_phrase(dirty_pkgs)
                if dry_run or not confirmation:
                    result = dict(preview)
                    result["requiredConfirmation"] = expected_confirmation
                    return result
                if workflow_service is not None and not getattr(
                    getattr(workflow_service, "config", None), "commit_enabled", False
                ):
                    return error_response(
                        "commit-tools-disabled",
                        "Explicit map save requires --enable-commit-tools (or --mode dev).",
                        {"action": action},
                    )
                if confirmation.strip() != expected_confirmation:
                    return error_response(
                        "world-save-confirmation-mismatch",
                        (
                            f"Save confirmation mismatch. Re-run with dry_run=True and pass "
                            f"confirmation='{expected_confirmation}'."
                        ),
                        {"expectedConfirmation": expected_confirmation, "dirtyPackageCount": len(dirty_pkgs)},
                    )
                apply_params = dict(params)
                apply_params["dryRun"] = False
                return live_editor_service.call(WORLD_SAVE_METHOD, apply_params)

            rpc_method = WORLD_PREVIEW_EDIT_METHOD if dry_run else WORLD_APPLY_EDIT_METHOD
            return live_editor_service.call(rpc_method, params)
        except WorldToolError as exc:
            return error_response(exc.code, exc.message, {"action": action})
        except LiveEditorError as exc:
            return error_response(exc.code, exc.message, {"action": action})

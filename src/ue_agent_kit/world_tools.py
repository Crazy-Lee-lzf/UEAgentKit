"""Live World / World Partition / Level Instance / DataLayer / HLOD / Actor MCP facades (Phase P0-A + P0-B).

Registers two domain facades:
  - ``ue_world`` (R0, live-read): bounded read-only inspection via ``editor.world.inspect``
  - ``ue_world_edit`` (R2/R3, live-action): World Settings, World Partition, Level Instance,
    HLOD Layer, Map lifecycle (create/duplicate with OFPA/open/close), Actor & Component CRUD/batch
    (including unloaded WP External Actors), DataLayer management, classic Sublevels, cross-map
    batch editing, and explicit R3 OFPA/map save via ``editor.world.previewEdit``,
    ``editor.world.applyEdit``, and ``editor.world.save``.

Security invariants:
  - All write paths must stay under authorized ``/Game/`` content (and obey WritePolicy roots
    when a workflow service is active).
  - Memory edits run inside atomic ``FScopedTransaction`` in Editor memory and NEVER auto-save.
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
WORLD_READ_TIMEOUT_SECONDS = 30.0
WORLD_HEAVY_TIMEOUT_SECONDS = 120.0
_HEAVY_WORLD_ACTIONS = frozenset(
    {
        "analyze_hlod",
        "inspect_world_partition",
        "create_map",
        "duplicate_map",
        "open_map",
        "close_map",
        "save_map",
        "batch_configure_maps",
        "batch_edit_actors",
        "batch_edit_level_instances",
    }
)


def _call_world_rpc(
    live_editor_service: Any,
    method: str,
    params: dict[str, Any],
    *,
    action: str = "",
) -> dict[str, Any]:
    timeout = WORLD_HEAVY_TIMEOUT_SECONDS if action in _HEAVY_WORLD_ACTIONS else WORLD_READ_TIMEOUT_SECONDS
    return live_editor_service.call_method(method, params, timeout_seconds=timeout)

WORLD_READ_ACTIONS: tuple[str, ...] = (
    "list_maps",
    "inspect_world",
    "inspect_world_partition",
    "inspect_level_instances",
    "inspect_data_layers",
    "inspect_hlod_config",
    "query_actors",
    "inspect_actor",
    "analyze_hlod",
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
    "create_map",
    "duplicate_map",
    "open_map",
    "close_map",
    "release_external_actors",
    "spawn_actor",
    "duplicate_actor",
    "delete_actor",
    "set_actor_properties",
    "batch_edit_actors",
    "manage_data_layer",
    "assign_data_layers",
    "manage_sublevel",
    "save_map",
)

_GUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}$"
)


class WorldToolError(Exception):
    def __init__(self, code: str, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details: dict[str, Any] = dict(details) if details else {}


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
    if isinstance(policy, dict):
        allow_roots = policy.get("allow_roots") or policy.get("allowRoots") or ()
    else:
        allow_roots = getattr(policy, "allow_roots", None) or getattr(policy, "allowRoots", None) or ()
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


def _check_template_map_path(value: Any, label: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 512
        or not (value.startswith("/Game/") or value.startswith("/Engine/Maps/Templates/"))
        or "\\" in value
        or ".." in value
        or ":" in value
        or any(ord(ch) < 32 or ord(ch) == 0x7F for ch in value)
    ):
        raise WorldToolError(
            "world-invalid-parameters",
            f"{label} must be under /Game/ or /Engine/Maps/Templates/ without traversal or control characters.",
        )
    return value.strip()


def _check_readable_asset_path(value: Any, label: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 512
        or not (value.startswith("/Game/") or value.startswith("/Engine/"))
        or "\\" in value
        or ".." in value
        or ":" in value
        or any(ord(ch) < 32 or ord(ch) == 0x7F for ch in value)
    ):
        raise WorldToolError(
            "world-invalid-parameters",
            f"{label} must be a valid /Game/ or /Engine/ asset path.",
        )
    return value.strip()


def _check_actor_path(value: Any, label: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 1024
        or "\\" in value
        or ".." in value
        or any(ord(ch) < 32 or ord(ch) == 0x7F for ch in value)
    ):
        raise WorldToolError("world-invalid-parameters", f"{label} must be a valid actor object path.")
    return value.strip()


def _apply_actor_filter_dict(params: dict[str, Any], filters: dict[str, Any] | None) -> None:
    if not filters:
        return
    if not isinstance(filters, dict):
        raise WorldToolError("world-invalid-parameters", "filters must be a JSON object.")
    mapping = {
        "class_filter": "classFilter",
        "classFilter": "classFilter",
        "name_contains": "nameContains",
        "nameContains": "nameContains",
        "label_contains": "labelContains",
        "labelContains": "labelContains",
        "folder_prefix": "folderPrefix",
        "folderPrefix": "folderPrefix",
        "data_layer": "dataLayerFilter",
        "data_layer_filter": "dataLayerFilter",
        "dataLayerFilter": "dataLayerFilter",
        "hlod_layer": "hlodLayerFilter",
        "hlod_layer_filter": "hlodLayerFilter",
        "hlodLayerFilter": "hlodLayerFilter",
        "runtime_grid": "runtimeGridFilter",
        "runtime_grid_filter": "runtimeGridFilter",
        "runtimeGridFilter": "runtimeGridFilter",
        "is_spatially_loaded": "isSpatiallyLoadedFilter",
        "isSpatiallyLoadedFilter": "isSpatiallyLoadedFilter",
        "include_unloaded": "includeUnloaded",
        "includeUnloaded": "includeUnloaded",
        "bounds_min": "boundsMin",
        "boundsMin": "boundsMin",
        "bounds_max": "boundsMax",
        "boundsMax": "boundsMax",
    }
    for key, val in filters.items():
        if key not in mapping:
            raise WorldToolError("world-invalid-parameters", f"Unsupported filter key '{key}'.")
        if val is not None:
            params[mapping[key]] = val


def _apply_actor_edit_fields(
    params: dict[str, Any],
    *,
    transform: dict[str, Any] | None,
    transform_delta: dict[str, Any] | None,
    label: str,
    folder_path: str | None,
    tags: list[str] | None,
    static_mesh: Any,
    materials: list[dict[str, Any]] | None,
    is_spatially_loaded: bool | None,
    runtime_grid: str | None,
    hlod_layer: Any,
    include_in_hlod: bool | None,
    apply_hlod_to_components: bool | None,
    hlod_batching_policy: str,
    add_data_layers: list[str] | None,
    remove_data_layers: list[str] | None,
    data_layers: list[str] | None,
    properties: dict[str, Any] | None,
    component_properties: list[dict[str, Any]] | None,
) -> None:
    if transform is not None:
        params["transform"] = transform
    if transform_delta is not None:
        params["transformDelta"] = transform_delta
    if label:
        params["label"] = label
    if folder_path is not None:
        params["folderPath"] = folder_path
    if tags is not None:
        params["tags"] = list(tags)
    if static_mesh is not ...:
        params["staticMesh"] = (
            None
            if static_mesh is None or static_mesh == ""
            else _check_readable_asset_path(static_mesh, "static_mesh")
        )
    if materials is not None:
        validated_mats: list[dict[str, Any]] = []
        for idx, entry in enumerate(materials):
            if not isinstance(entry, dict):
                raise WorldToolError("world-invalid-parameters", f"materials[{idx}] must be an object.")
            mat_entry = dict(entry)
            raw_mp = mat_entry.get("materialPath") or mat_entry.get("material_path") or ""
            if raw_mp:
                mat_entry["materialPath"] = _check_readable_asset_path(raw_mp, f"materials[{idx}].materialPath")
                mat_entry.pop("material_path", None)
            if "slot_index" in mat_entry and "slotIndex" not in mat_entry:
                mat_entry["slotIndex"] = mat_entry.pop("slot_index")
            validated_mats.append(mat_entry)
        params["materials"] = validated_mats
    if is_spatially_loaded is not None:
        params["isSpatiallyLoaded"] = bool(is_spatially_loaded)
    if runtime_grid is not None:
        params["runtimeGrid"] = runtime_grid
    if hlod_layer is not ...:
        params["hlodLayer"] = (
            None
            if hlod_layer is None or hlod_layer == ""
            else _check_game_path(hlod_layer, "hlod_layer")
        )
    if include_in_hlod is not None:
        params["includeInHLOD"] = bool(include_in_hlod)
    if apply_hlod_to_components is not None:
        params["applyHlodToComponents"] = bool(apply_hlod_to_components)
    if hlod_batching_policy:
        params["hlodBatchingPolicy"] = hlod_batching_policy
    if add_data_layers:
        params["addDataLayers"] = list(add_data_layers)
    if remove_data_layers:
        params["removeDataLayers"] = list(remove_data_layers)
    if data_layers:
        params["dataLayers"] = list(data_layers)
    if properties:
        params["properties"] = properties
    if component_properties is not None:
        params["componentProperties"] = component_properties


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
    include_cells: bool = False,
    include_actor_descs: bool = False,
    cell_limit: int = 200,
    label_contains: str = "",
    world_asset_contains: str = "",
    behavior_filter: str = "",
    check_conflicts: bool = True,
    include_nested: bool = False,
    max_depth: int = 2,
    hlod_layer_paths: list[str] | None = None,
    follow_parent_chain: bool = True,
    class_filter: str = "",
    folder_prefix: str = "",
    data_layer: str = "",
    hlod_layer: str = "",
    runtime_grid: str = "",
    is_spatially_loaded: bool | None = None,
    include_in_hlod: bool | None = None,
    include_loaded: bool = True,
    include_unloaded: bool = True,
    only_dirty: bool = False,
    bounds_min: dict[str, float] | None = None,
    bounds_max: dict[str, float] | None = None,
    property_filter: dict[str, Any] | None = None,
    include_property_values: list[str] | None = None,
    actor_guid: str = "",
    actor_path: str = "",
    actor_name: str = "",
    actor_label: str = "",
    load_temporarily: bool = False,
    include_all_properties: bool = False,
    property_names: list[str] | None = None,
    component_name: str = "",
    include_component_properties: bool = False,
    component_property_names: list[str] | None = None,
    inspect_actor_objects: bool = True,
    include_source_mappings: bool = True,
    include_coverage: bool = True,
    include_resource_stats: bool = True,
    cross_cell_threshold: float = 1.5,
    max_inspect_load_count: int = 128,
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
        params["includeCells"] = bool(include_cells)
        params["includeActorDescs"] = bool(include_actor_descs)
        params["cellLimit"] = max(1, min(int(cell_limit), 500))
        params["offset"] = int(offset)
        params["limit"] = int(limit)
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
    elif action == "query_actors":
        if map_path:
            params["mapPath"] = _check_game_path(map_path, "map_path")
        params["includeLoaded"] = bool(include_loaded)
        params["includeUnloaded"] = bool(include_unloaded)
        if class_filter:
            params["classFilter"] = class_filter
        if name_contains:
            params["nameContains"] = name_contains
        if label_contains:
            params["labelContains"] = label_contains
        if folder_prefix:
            params["folderPrefix"] = folder_prefix
        if data_layer:
            params["dataLayer"] = data_layer
        if hlod_layer:
            params["hlodLayer"] = hlod_layer
        if runtime_grid:
            params["runtimeGrid"] = runtime_grid
        if is_spatially_loaded is not None:
            params["isSpatiallyLoaded"] = bool(is_spatially_loaded)
        if include_in_hlod is not None:
            params["includeInHLOD"] = bool(include_in_hlod)
        params["onlyDirty"] = bool(only_dirty)
        if bounds_min is not None:
            params["boundsMin"] = bounds_min
        if bounds_max is not None:
            params["boundsMax"] = bounds_max
        if property_filter is not None:
            params["propertyFilter"] = property_filter
        if include_property_values:
            params["includePropertyValues"] = list(include_property_values)
        params["offset"] = int(offset)
        params["limit"] = int(limit)
    elif action == "inspect_actor":
        if map_path:
            params["mapPath"] = _check_game_path(map_path, "map_path")
        if actor_guid:
            params["actorGuid"] = _check_guid(actor_guid, "actor_guid")
        if actor_path:
            params["actorPath"] = _check_actor_path(actor_path, "actor_path")
        if actor_name:
            params["actorName"] = actor_name
        if actor_label:
            params["actorLabel"] = actor_label
        if not (actor_guid or actor_path or actor_name or actor_label):
            raise WorldToolError(
                "world-invalid-parameters",
                "inspect_actor requires at least one of actor_guid, actor_path, actor_name, or actor_label.",
            )
        params["loadTemporarily"] = bool(load_temporarily)
        params["includeAllProperties"] = bool(include_all_properties)
        if property_names:
            params["propertyNames"] = list(property_names)
        if component_name:
            params["componentName"] = component_name
        params["includeComponentProperties"] = bool(include_component_properties)
        if component_property_names:
            params["componentPropertyNames"] = list(component_property_names)
    elif action == "analyze_hlod":
        if map_path:
            params["mapPath"] = _check_game_path(map_path, "map_path")
        if hlod_layer:
            params["hlodLayer"] = hlod_layer
        if data_layer:
            params["dataLayer"] = data_layer
        if not 1.0 <= float(cross_cell_threshold) <= 16.0:
            raise WorldToolError(
                "world-invalid-parameters",
                "cross_cell_threshold must be between 1.0 and 16.0.",
            )
        params["inspectActorObjects"] = bool(inspect_actor_objects)
        params["includeSourceMappings"] = bool(include_source_mappings)
        params["includeCoverage"] = bool(include_coverage)
        params["includeResourceStats"] = bool(include_resource_stats)
        params["crossCellThreshold"] = float(cross_cell_threshold)
        params["maxInspectLoadCount"] = max(0, min(int(max_inspect_load_count), 500))
        params["offset"] = int(offset)
        params["limit"] = int(limit)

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
    release_pinned_actors: bool = True,
    asset_paths: list[str] | None = None,
    # P0-B map lifecycle, actor/component, DataLayer & sublevel parameters
    dest_map_path: str = "",
    template_map_path: str = "",
    world_partition_enabled: bool = False,
    allow_discard_current_unsaved: bool = False,
    open_after: bool = True,
    duplicate_hlod_layers: bool = False,
    force_release_dirty: bool = False,
    sublevel_path: str = "",
    streaming_class: str = "",
    initially_loaded: bool | None = None,
    initially_visible: bool | None = None,
    should_be_loaded: bool | None = None,
    editor_visible: bool | None = None,
    actor_class: str = "",
    actor_path: str = "",
    actor_paths: list[str] | None = None,
    actor_name: str = "",
    actor_label: str = "",
    actor_labels: list[str] | None = None,
    load_unloaded: bool = True,
    transform: dict[str, Any] | None = None,
    transform_delta: dict[str, Any] | None = None,
    transforms: list[dict[str, Any]] | None = None,
    offset_step: dict[str, float] | None = None,
    count: int | None = None,
    label_prefix: str = "",
    folder_path: str | None = None,
    tags: list[str] | None = None,
    static_mesh: Any = ...,
    materials: list[dict[str, Any]] | None = None,
    include_in_hlod: bool | None = None,
    apply_hlod_to_components: bool | None = None,
    hlod_batching_policy: str = "",
    component_properties: list[dict[str, Any]] | None = None,
    data_layer: str = "",
    data_layers: list[str] | None = None,
    add_data_layers: list[str] | None = None,
    remove_data_layers: list[str] | None = None,
    data_layer_type: str = "",
    initial_runtime_state: str = "",
    load_filter: str = "",
    supports_actor_filters: bool | None = None,
    add_instance_to_world: bool = True,
    reuse_existing_asset: bool = True,
    is_locked: bool | None = None,
    parent_data_layer: Any = ...,
    delete_asset: bool = False,
    filters: dict[str, Any] | None = None,
    max_actors: int | None = None,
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
        effective_label = label or actor_label
        if effective_label:
            params["label"] = effective_label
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

    elif action == "create_map":
        checked_map = _check_game_path(map_path, "map_path")
        _check_write_policy_path(workflow_service, checked_map, "map_path")
        params["mapPath"] = checked_map
        params["worldPartition"] = bool(world_partition_enabled)
        if template_map_path:
            params["templateMapPath"] = _check_template_map_path(template_map_path, "template_map_path")
        params["allowDiscardCurrentUnsaved"] = bool(allow_discard_current_unsaved)
        params["openAfterCreate"] = bool(open_after)

    elif action == "duplicate_map":
        checked_src = _check_game_path(source_map_path, "source_map_path")
        checked_dest = _check_game_path(dest_map_path, "dest_map_path")
        _check_write_policy_path(workflow_service, checked_dest, "dest_map_path")
        params["sourceMapPath"] = checked_src
        params["destMapPath"] = checked_dest
        params["duplicateHlodLayers"] = bool(duplicate_hlod_layers)
        params["allowDiscardCurrentUnsaved"] = bool(allow_discard_current_unsaved)
        params["openAfterDuplicate"] = bool(open_after)

    elif action == "open_map":
        params["mapPath"] = _check_game_path(map_path, "map_path")
        params["allowDiscardCurrentUnsaved"] = bool(allow_discard_current_unsaved)

    elif action == "close_map":
        if sublevel_path:
            params["sublevelPath"] = _check_game_path(sublevel_path, "sublevel_path")
        params["allowDiscardCurrentUnsaved"] = bool(allow_discard_current_unsaved)

    elif action == "release_external_actors":
        if actor_guids:
            params["actorGuids"] = [_check_guid(g, f"actor_guids[{idx}]") for idx, g in enumerate(actor_guids)]
        params["forceReleaseDirty"] = bool(force_release_dirty)

    elif action == "spawn_actor":
        if not actor_class or not actor_class.strip():
            raise WorldToolError("world-invalid-parameters", "spawn_actor requires actor_class.")
        params["actorClass"] = actor_class.strip()
        if sublevel_path:
            params["sublevelPath"] = _check_game_path(sublevel_path, "sublevel_path")
        _apply_actor_edit_fields(
            params,
            transform=transform,
            transform_delta=None,
            label=label or actor_label,
            folder_path=folder_path,
            tags=tags,
            static_mesh=static_mesh,
            materials=materials,
            is_spatially_loaded=is_spatially_loaded,
            runtime_grid=runtime_grid,
            hlod_layer=hlod_layer,
            include_in_hlod=include_in_hlod,
            apply_hlod_to_components=apply_hlod_to_components,
            hlod_batching_policy=hlod_batching_policy,
            add_data_layers=add_data_layers,
            remove_data_layers=None,
            data_layers=data_layers,
            properties=properties,
            component_properties=component_properties,
        )

    elif action == "duplicate_actor":
        if actor_guid:
            params["actorGuid"] = _check_guid(actor_guid, "actor_guid")
        if actor_path:
            params["actorPath"] = _check_actor_path(actor_path, "actor_path")
        if actor_name:
            params["actorName"] = actor_name
        if actor_label:
            params["actorLabel"] = actor_label
        if not (actor_guid or actor_path or actor_name or actor_label):
            raise WorldToolError(
                "world-invalid-parameters",
                "duplicate_actor requires actor_guid, actor_path, actor_name, or actor_label.",
            )
        if count is not None:
            params["count"] = int(count)
        if offset_step is not None:
            params["offsetStep"] = offset_step
        if transforms is not None:
            params["transforms"] = transforms
        if label_prefix:
            params["labelPrefix"] = label_prefix
        _apply_actor_edit_fields(
            params,
            transform=None,
            transform_delta=None,
            label="",
            folder_path=folder_path,
            tags=tags,
            static_mesh=...,
            materials=None,
            is_spatially_loaded=is_spatially_loaded,
            runtime_grid=runtime_grid,
            hlod_layer=hlod_layer,
            include_in_hlod=include_in_hlod,
            apply_hlod_to_components=apply_hlod_to_components,
            hlod_batching_policy=hlod_batching_policy,
            add_data_layers=add_data_layers,
            remove_data_layers=None,
            data_layers=data_layers,
            properties=properties,
            component_properties=component_properties,
        )

    elif action == "delete_actor":
        if actor_guid:
            params["actorGuid"] = _check_guid(actor_guid, "actor_guid")
        if actor_path:
            params["actorPath"] = _check_actor_path(actor_path, "actor_path")
        if actor_name:
            params["actorName"] = actor_name
        if actor_label:
            params["actorLabel"] = actor_label
        if actor_guids:
            params["actorGuids"] = [_check_guid(g, f"actor_guids[{idx}]") for idx, g in enumerate(actor_guids)]
        if actor_paths:
            params["actorPaths"] = [_check_actor_path(p, f"actor_paths[{idx}]") for idx, p in enumerate(actor_paths)]
        if actor_labels:
            params["actorLabels"] = list(actor_labels)
        if not any(k in params for k in ("actorGuid", "actorPath", "actorName", "actorLabel", "actorGuids", "actorPaths", "actorLabels")):
            raise WorldToolError(
                "world-invalid-parameters",
                "delete_actor requires an actor selector (actor_guid/actor_path/actor_name/actor_label or list).",
            )

    elif action == "set_actor_properties":
        if actor_guid:
            params["actorGuid"] = _check_guid(actor_guid, "actor_guid")
        if actor_path:
            params["actorPath"] = _check_actor_path(actor_path, "actor_path")
        if actor_name:
            params["actorName"] = actor_name
        if actor_label:
            params["actorLabel"] = actor_label
        if not (actor_guid or actor_path or actor_name or actor_label):
            raise WorldToolError(
                "world-invalid-parameters",
                "set_actor_properties requires actor_guid, actor_path, actor_name, or actor_label.",
            )
        params["loadUnloaded"] = bool(load_unloaded)
        _apply_actor_edit_fields(
            params,
            transform=transform,
            transform_delta=transform_delta,
            label=label,
            folder_path=folder_path,
            tags=tags,
            static_mesh=static_mesh,
            materials=materials,
            is_spatially_loaded=is_spatially_loaded,
            runtime_grid=runtime_grid,
            hlod_layer=hlod_layer,
            include_in_hlod=include_in_hlod,
            apply_hlod_to_components=apply_hlod_to_components,
            hlod_batching_policy=hlod_batching_policy,
            add_data_layers=add_data_layers,
            remove_data_layers=remove_data_layers,
            data_layers=data_layers,
            properties=properties,
            component_properties=component_properties,
        )

    elif action == "batch_edit_actors":
        if actor_guids:
            params["actorGuids"] = [_check_guid(g, f"actor_guids[{idx}]") for idx, g in enumerate(actor_guids)]
        if actor_paths:
            params["actorPaths"] = [_check_actor_path(p, f"actor_paths[{idx}]") for idx, p in enumerate(actor_paths)]
        _apply_actor_filter_dict(params, filters)
        if max_actors is not None:
            params["maxActors"] = int(max_actors)
        _apply_actor_edit_fields(
            params,
            transform=transform,
            transform_delta=transform_delta,
            label="",
            folder_path=folder_path,
            tags=tags,
            static_mesh=static_mesh,
            materials=materials,
            is_spatially_loaded=is_spatially_loaded,
            runtime_grid=runtime_grid,
            hlod_layer=hlod_layer,
            include_in_hlod=include_in_hlod,
            apply_hlod_to_components=apply_hlod_to_components,
            hlod_batching_policy=hlod_batching_policy,
            add_data_layers=add_data_layers,
            remove_data_layers=remove_data_layers,
            data_layers=data_layers,
            properties=properties,
            component_properties=component_properties,
        )

    elif action == "manage_data_layer":
        if mode not in {"create", "configure", "delete"}:
            raise WorldToolError("world-invalid-parameters", "manage_data_layer mode must be create, configure, or delete.")
        params["mode"] = mode
        if asset_path:
            checked_dl = _check_game_path(asset_path, "asset_path")
            _check_write_policy_path(workflow_service, checked_dl, "asset_path")
            params["assetPath"] = checked_dl
        if data_layer:
            params["dataLayer"] = data_layer
        if data_layer_type:
            params["dataLayerType"] = data_layer_type
        if initial_runtime_state:
            params["initialRuntimeState"] = initial_runtime_state
        if load_filter:
            params["loadFilter"] = load_filter
        if supports_actor_filters is not None:
            params["supportsActorFilters"] = bool(supports_actor_filters)
        if mode == "create":
            params["addInstanceToWorld"] = bool(add_instance_to_world)
            params["reuseExistingAsset"] = bool(reuse_existing_asset)
        if initially_visible is not None:
            params["initiallyVisible"] = bool(initially_visible)
        if is_locked is not None:
            params["isLocked"] = bool(is_locked)
        if parent_data_layer is not ...:
            params["parentDataLayer"] = "" if parent_data_layer is None else str(parent_data_layer)
        if delete_asset:
            params["deleteAsset"] = True

    elif action == "assign_data_layers":
        effective_mode = mode or "add"
        if effective_mode not in {"add", "remove", "replace"}:
            raise WorldToolError("world-invalid-parameters", "assign_data_layers mode must be add, remove, or replace.")
        params["mode"] = effective_mode
        if data_layers is not None:
            params["dataLayers"] = list(data_layers)
        if actor_guids:
            params["actorGuids"] = [_check_guid(g, f"actor_guids[{idx}]") for idx, g in enumerate(actor_guids)]
        if actor_paths:
            params["actorPaths"] = [_check_actor_path(p, f"actor_paths[{idx}]") for idx, p in enumerate(actor_paths)]
        _apply_actor_filter_dict(params, filters)

    elif action == "manage_sublevel":
        if mode not in {"add", "create", "remove", "configure", "move_actors"}:
            raise WorldToolError(
                "world-invalid-parameters",
                "manage_sublevel mode must be one of: add, create, remove, configure, move_actors.",
            )
        params["mode"] = mode
        if sublevel_path:
            if sublevel_path.lower() == "persistentlevel" and mode == "move_actors":
                params["sublevelPath"] = "PersistentLevel"
            else:
                checked_sub = _check_game_path(sublevel_path, "sublevel_path")
                if mode == "create":
                    _check_write_policy_path(workflow_service, checked_sub, "sublevel_path")
                params["sublevelPath"] = checked_sub
        if streaming_class:
            params["streamingClass"] = streaming_class
        if transform is not None:
            params["transform"] = transform
        if initially_loaded is not None:
            params["initiallyLoaded"] = bool(initially_loaded)
        if initially_visible is not None:
            params["initiallyVisible"] = bool(initially_visible)
        if should_be_loaded is not None:
            params["shouldBeLoaded"] = bool(should_be_loaded)
        if editor_visible is not None:
            params["editorVisible"] = bool(editor_visible)
        if actor_guids:
            params["actorGuids"] = [_check_guid(g, f"actor_guids[{idx}]") for idx, g in enumerate(actor_guids)]
        if actor_paths:
            params["actorPaths"] = [_check_actor_path(p, f"actor_paths[{idx}]") for idx, p in enumerate(actor_paths)]
        _apply_actor_filter_dict(params, filters)

    elif action == "save_map":
        params["includeWorldPackage"] = bool(include_world_package)
        params["includeExternalActors"] = bool(include_external_actors)
        params["releasePinnedActors"] = bool(release_pinned_actors)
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
    error_response: Callable[..., dict[str, Any]],
) -> None:
    """Register the R0 ``ue_world`` live inspection facade."""

    @server.tool(
        name=WORLD_INSPECT_TOOL_NAME,
        description=(
            "Read-only Live Editor inspection for Worlds, World Settings, World Partition "
            "(both RuntimeHashSet and RuntimeSpatialHash, including Cell distribution & ActorDescs), "
            "Level Instances (including unloaded WP descriptors and parent/child streaming conflicts), "
            "DataLayers, HLOD Layers, and loaded/unloaded Actors & Components. "
            "Actions: list_maps, inspect_world, inspect_world_partition, inspect_level_instances, "
            "inspect_data_layers, inspect_hlod_config, query_actors, inspect_actor, analyze_hlod."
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
        include_cells: bool = False,
        include_actor_descs: bool = False,
        cell_limit: int = 200,
        label_contains: str = "",
        world_asset_contains: str = "",
        behavior_filter: str = "",
        check_conflicts: bool = True,
        include_nested: bool = False,
        max_depth: int = 2,
        hlod_layer_paths: list[str] | None = None,
        follow_parent_chain: bool = True,
        class_filter: str = "",
        folder_prefix: str = "",
        data_layer: str = "",
        hlod_layer: str = "",
        runtime_grid: str = "",
        is_spatially_loaded: bool | None = None,
        include_in_hlod: bool | None = None,
        include_loaded: bool = True,
        include_unloaded: bool = True,
        only_dirty: bool = False,
        bounds_min: dict[str, float] | None = None,
        bounds_max: dict[str, float] | None = None,
        property_filter: dict[str, Any] | None = None,
        include_property_values: list[str] | None = None,
        actor_guid: str = "",
        actor_path: str = "",
        actor_name: str = "",
        actor_label: str = "",
        load_temporarily: bool = False,
        include_all_properties: bool = False,
        property_names: list[str] | None = None,
        component_name: str = "",
        include_component_properties: bool = False,
        component_property_names: list[str] | None = None,
        inspect_actor_objects: bool = True,
        include_source_mappings: bool = True,
        include_coverage: bool = True,
        include_resource_stats: bool = True,
        cross_cell_threshold: float = 1.5,
        max_inspect_load_count: int = 128,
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
                include_cells=include_cells,
                include_actor_descs=include_actor_descs,
                cell_limit=cell_limit,
                label_contains=label_contains,
                world_asset_contains=world_asset_contains,
                behavior_filter=behavior_filter,
                check_conflicts=check_conflicts,
                include_nested=include_nested,
                max_depth=max_depth,
                hlod_layer_paths=hlod_layer_paths,
                follow_parent_chain=follow_parent_chain,
                class_filter=class_filter,
                folder_prefix=folder_prefix,
                data_layer=data_layer,
                hlod_layer=hlod_layer,
                runtime_grid=runtime_grid,
                is_spatially_loaded=is_spatially_loaded,
                include_in_hlod=include_in_hlod,
                include_loaded=include_loaded,
                include_unloaded=include_unloaded,
                only_dirty=only_dirty,
                bounds_min=bounds_min,
                bounds_max=bounds_max,
                property_filter=property_filter,
                include_property_values=include_property_values,
                actor_guid=actor_guid,
                actor_path=actor_path,
                actor_name=actor_name,
                actor_label=actor_label,
                load_temporarily=load_temporarily,
                include_all_properties=include_all_properties,
                property_names=property_names,
                component_name=component_name,
                include_component_properties=include_component_properties,
                component_property_names=component_property_names,
                inspect_actor_objects=inspect_actor_objects,
                include_source_mappings=include_source_mappings,
                include_coverage=include_coverage,
                include_resource_stats=include_resource_stats,
                cross_cell_threshold=cross_cell_threshold,
                max_inspect_load_count=max_inspect_load_count,
                offset=offset,
                limit=limit,
            )
            return _call_world_rpc(live_editor_service, WORLD_INSPECT_METHOD, params, action=action)
        except WorldToolError as exc:
            details = dict(exc.details)
            details.setdefault("action", action)
            return error_response(
                WORLD_INSPECT_TOOL_NAME,
                WorldToolError(exc.code, exc.message, details=details),
                read_only=True,
            )
        except LiveEditorError as exc:
            details = dict(exc.details)
            details.setdefault("action", action)
            return error_response(
                WORLD_INSPECT_TOOL_NAME,
                LiveEditorError(exc.code, str(exc), details=details),
                read_only=True,
            )
        except (ValueError, TypeError, RuntimeError) as exc:
            return error_response(WORLD_INSPECT_TOOL_NAME, exc, read_only=True)


def register_world_edit_tools(
    *,
    server: Any,
    live_editor_service: Any,
    workflow_service: Any | None,
    tool_annotations_type: Any,
    error_response: Callable[..., dict[str, Any]],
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
            "batch_configure_maps, create_map, duplicate_map, open_map, close_map, "
            "release_external_actors, spawn_actor, duplicate_actor, delete_actor, "
            "set_actor_properties, batch_edit_actors, manage_data_layer, assign_data_layers, "
            "manage_sublevel, save_map (R3 explicit save: run dry_run=True first to obtain "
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
        release_pinned_actors: bool = True,
        asset_paths: list[str] | None = None,
        dest_map_path: str = "",
        template_map_path: str = "",
        world_partition_enabled: bool = False,
        allow_discard_current_unsaved: bool = False,
        open_after: bool = True,
        duplicate_hlod_layers: bool = False,
        force_release_dirty: bool = False,
        sublevel_path: str = "",
        streaming_class: str = "",
        initially_loaded: bool | None = None,
        initially_visible: bool | None = None,
        should_be_loaded: bool | None = None,
        editor_visible: bool | None = None,
        actor_class: str = "",
        actor_path: str = "",
        actor_paths: list[str] | None = None,
        actor_name: str = "",
        actor_label: str = "",
        actor_labels: list[str] | None = None,
        load_unloaded: bool = True,
        transform: dict[str, Any] | None = None,
        transform_delta: dict[str, Any] | None = None,
        transforms: list[dict[str, Any]] | None = None,
        offset_step: dict[str, float] | None = None,
        count: int | None = None,
        label_prefix: str = "",
        folder_path: str | None = None,
        tags: list[str] | None = None,
        static_mesh: str | None = None,
        clear_static_mesh: bool = False,
        materials: list[dict[str, Any]] | None = None,
        include_in_hlod: bool | None = None,
        apply_hlod_to_components: bool | None = None,
        hlod_batching_policy: str = "",
        component_properties: list[dict[str, Any]] | None = None,
        data_layer: str = "",
        data_layers: list[str] | None = None,
        add_data_layers: list[str] | None = None,
        remove_data_layers: list[str] | None = None,
        data_layer_type: str = "",
        initial_runtime_state: str = "",
        load_filter: str = "",
        supports_actor_filters: bool | None = None,
        add_instance_to_world: bool = True,
        reuse_existing_asset: bool = True,
        is_locked: bool | None = None,
        parent_data_layer: str | None = None,
        clear_parent_data_layer: bool = False,
        delete_asset: bool = False,
        filters: dict[str, Any] | None = None,
        max_actors: int | None = None,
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
            resolved_static_mesh: Any = (
                None if clear_static_mesh else (static_mesh if static_mesh is not None else ...)
            )
            resolved_parent_dl: Any = (
                None if clear_parent_data_layer else (parent_data_layer if parent_data_layer is not None else ...)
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
                release_pinned_actors=release_pinned_actors,
                asset_paths=asset_paths,
                dest_map_path=dest_map_path,
                template_map_path=template_map_path,
                world_partition_enabled=world_partition_enabled,
                allow_discard_current_unsaved=allow_discard_current_unsaved,
                open_after=open_after,
                duplicate_hlod_layers=duplicate_hlod_layers,
                force_release_dirty=force_release_dirty,
                sublevel_path=sublevel_path,
                streaming_class=streaming_class,
                initially_loaded=initially_loaded,
                initially_visible=initially_visible,
                should_be_loaded=should_be_loaded,
                editor_visible=editor_visible,
                actor_class=actor_class,
                actor_path=actor_path,
                actor_paths=actor_paths,
                actor_name=actor_name,
                actor_label=actor_label,
                actor_labels=actor_labels,
                load_unloaded=load_unloaded,
                transform=transform,
                transform_delta=transform_delta,
                transforms=transforms,
                offset_step=offset_step,
                count=count,
                label_prefix=label_prefix,
                folder_path=folder_path,
                tags=tags,
                static_mesh=resolved_static_mesh,
                materials=materials,
                include_in_hlod=include_in_hlod,
                apply_hlod_to_components=apply_hlod_to_components,
                hlod_batching_policy=hlod_batching_policy,
                component_properties=component_properties,
                data_layer=data_layer,
                data_layers=data_layers,
                add_data_layers=add_data_layers,
                remove_data_layers=remove_data_layers,
                data_layer_type=data_layer_type,
                initial_runtime_state=initial_runtime_state,
                load_filter=load_filter,
                supports_actor_filters=supports_actor_filters,
                add_instance_to_world=add_instance_to_world,
                reuse_existing_asset=reuse_existing_asset,
                is_locked=is_locked,
                parent_data_layer=resolved_parent_dl,
                delete_asset=delete_asset,
                filters=filters,
                max_actors=max_actors,
            )

            if action == "save_map":
                preview_params = dict(params)
                preview_params["dryRun"] = True
                preview = _call_world_rpc(live_editor_service, WORLD_SAVE_METHOD, preview_params, action=action)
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
                    raise WorldToolError(
                        "commit-tools-disabled",
                        "Explicit map save requires --enable-commit-tools (or --mode dev).",
                        details={"action": action},
                    )
                if confirmation.strip() != expected_confirmation:
                    raise WorldToolError(
                        "world-save-confirmation-mismatch",
                        (
                            f"Save confirmation mismatch. Re-run with dry_run=True and pass "
                            f"confirmation='{expected_confirmation}'."
                        ),
                        details={
                            "action": action,
                            "expectedConfirmation": expected_confirmation,
                            "dirtyPackageCount": len(dirty_pkgs),
                        },
                    )
                apply_params = dict(params)
                apply_params["dryRun"] = False
                return _call_world_rpc(live_editor_service, WORLD_SAVE_METHOD, apply_params, action=action)

            rpc_method = WORLD_PREVIEW_EDIT_METHOD if dry_run else WORLD_APPLY_EDIT_METHOD
            return _call_world_rpc(live_editor_service, rpc_method, params, action=action)
        except WorldToolError as exc:
            details = dict(exc.details)
            details.setdefault("action", action)
            return error_response(
                WORLD_EDIT_TOOL_NAME,
                WorldToolError(exc.code, exc.message, details=details),
                read_only=False,
            )
        except LiveEditorError as exc:
            details = dict(exc.details)
            details.setdefault("action", action)
            return error_response(
                WORLD_EDIT_TOOL_NAME,
                LiveEditorError(exc.code, str(exc), details=details),
                read_only=False,
            )
        except (ValueError, TypeError, RuntimeError) as exc:
            return error_response(WORLD_EDIT_TOOL_NAME, exc, read_only=False)

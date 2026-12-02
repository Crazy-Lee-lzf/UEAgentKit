from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ToolGroup = Literal["query", "memory", "live-read", "live-action", "realtime", "workflow", "source-control"]
AnnotationKind = Literal["read", "planning", "destructive"]
RiskTier = Literal["R0", "R1", "R2", "R3"]


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    group: ToolGroup
    annotation: AnnotationKind
    live_method: str = ""
    high_level_change: bool = False
    risk_tier: RiskTier = "R0"
    requires_workflow: bool = False
    experimental: bool = False
    experimental_gate: str = ""

    @property
    def read_only(self) -> bool:
        return self.annotation == "read"

    @property
    def destructive(self) -> bool:
        return self.annotation == "destructive"

    @property
    def idempotent(self) -> bool:
        return self.annotation == "read"


TOOL_REGISTRY: tuple[ToolDefinition, ...] = (
    ToolDefinition("ue_pie", "live-read", "read", risk_tier="R0"),
    ToolDefinition("ue_get_capabilities", "query", "read", risk_tier="R0"),
    ToolDefinition("ue_get_project_status", "query", "read", risk_tier="R0"),
    ToolDefinition("ue_search", "query", "read", risk_tier="R0"),
    ToolDefinition("ue_get_asset", "query", "read", risk_tier="R0"),
    ToolDefinition("ue_get_subprocess_ledger", "query", "read", risk_tier="R0"),
    ToolDefinition("ue_find_references", "query", "read", risk_tier="R0"),
    ToolDefinition("ue_find_world_actors", "query", "read", risk_tier="R0"),
    ToolDefinition("ue_find_world_partition_actors", "query", "read", risk_tier="R0"),
    ToolDefinition("ue_get_world_summary", "query", "read", risk_tier="R0"),
    ToolDefinition("ue_analyze_change_impact", "query", "read", risk_tier="R0"),
    ToolDefinition("ue_analyze_semantic_diff", "query", "read", risk_tier="R0"),
    ToolDefinition("ue_build_verification_plan", "query", "read", risk_tier="R0"),
    ToolDefinition("ue_evaluate_trust_verdict", "query", "read", risk_tier="R0"),
    ToolDefinition("ue_preview_graph_patch", "query", "read", risk_tier="R0"),
    ToolDefinition("ue_get_task_context", "query", "read", risk_tier="R0"),
    ToolDefinition("ue_memory", "memory", "read", risk_tier="R0"),
    ToolDefinition("ue_memory_search", "memory", "read", risk_tier="R0"),
    ToolDefinition("ue_memory_get", "memory", "read", risk_tier="R0"),
    ToolDefinition("ue_memory_write", "memory", "planning", risk_tier="R1"),
    ToolDefinition("ue_memory_add_rule", "memory", "planning", risk_tier="R1"),
    ToolDefinition("ue_memory_record_finding", "memory", "planning", risk_tier="R1"),
    ToolDefinition("ue_memory_record_task", "memory", "planning", risk_tier="R1"),
    ToolDefinition("ue_memory_mark_superseded", "memory", "planning", risk_tier="R1"),
    ToolDefinition("ue_memory_validate", "memory", "planning", risk_tier="R1"),
    ToolDefinition("ue_memory_get_context", "memory", "read", risk_tier="R0"),
    ToolDefinition("ue_memory_expand_node", "memory", "read", risk_tier="R0"),
    ToolDefinition("ue_memory_get_evidence", "memory", "read", risk_tier="R0"),
    ToolDefinition("ue_memory_update_knowledge", "memory", "planning", risk_tier="R1"),
    ToolDefinition("ue_memory_update_work", "memory", "planning", risk_tier="R1"),
    ToolDefinition("ue_editor_status", "live-read", "read", "editor.status", risk_tier="R0"),
    ToolDefinition("ue_get_selection", "live-read", "read", "editor.getSelection", risk_tier="R0"),
    ToolDefinition("ue_get_open_assets", "live-read", "read", "editor.getOpenAssets", risk_tier="R0"),
    ToolDefinition("ue_get_dirty_assets", "live-read", "read", "editor.getDirtyAssets", risk_tier="R0"),
    ToolDefinition("ue_get_current_level", "live-read", "read", "editor.getCurrentLevel", risk_tier="R0"),
    ToolDefinition("ue_get_pie_state", "live-read", "read", "editor.getPieState", risk_tier="R0"),
    ToolDefinition("ue_get_pie_world_contexts", "live-read", "read", "editor.getPieWorldContexts", risk_tier="R0"),
    ToolDefinition("ue_list_pie_actors", "live-read", "read", "editor.listPieActors", risk_tier="R0"),
    ToolDefinition("ue_inspect_pie_actor", "live-read", "read", "editor.inspectPieActor", risk_tier="R0"),
    ToolDefinition("ue_get_pie_scalars", "live-read", "read", "editor.getPieScalars", risk_tier="R0"),
    ToolDefinition(
        "ue_list_pie_object_properties",
        "live-read",
        "read",
        "editor.listPieObjectProperties",
        risk_tier="R0",
    ),
    ToolDefinition(
        "ue_read_pie_object_properties",
        "live-read",
        "read",
        "editor.readPieObjectProperties",
        risk_tier="R0",
    ),
    ToolDefinition("ue_get_output_log", "live-read", "read", "editor.getOutputLog", risk_tier="R0"),
    ToolDefinition("ue_get_compile_errors", "live-read", "read", "editor.getCompileErrors", risk_tier="R0"),
    ToolDefinition("ue_inspect_asset_live", "live-read", "read", "editor.inspectAssetLive", risk_tier="R0"),
    ToolDefinition("ue_get_niagara_module_stack", "live-read", "read", "editor.getNiagaraModuleStack", risk_tier="R0"),
    ToolDefinition(
        "ue_get_blueprint_graph_selection",
        "live-read",
        "read",
        "editor.getBlueprintGraphSelection",
        risk_tier="R0",
    ),
    ToolDefinition(
        "ue_get_blueprint_graph_layout_preflight",
        "live-read",
        "read",
        "editor.getBlueprintGraphLayoutPreflight",
        risk_tier="R0",
    ),
    ToolDefinition(
        "ue_get_focused_blueprint_graph_context",
        "live-read",
        "read",
        "editor.getFocusedBlueprintGraphContext",
        risk_tier="R0",
    ),
    ToolDefinition(
        "ue_get_blueprint_graph_context",
        "live-read",
        "read",
        "editor.getBlueprintGraphContext",
        risk_tier="R0",
    ),
    ToolDefinition(
        "ue_preview_blueprint_graph_layout",
        "live-read",
        "read",
        risk_tier="R0",
    ),
    # Node-spawn phase A: thin read-only wrapper over native.invoke +
    # graph.nodeRegistry.catalog.  Registered with the other live read tools.
    ToolDefinition("ue_search_node_actions", "live-read", "read", risk_tier="R0"),
    ToolDefinition("ue_world", "live-read", "read", "editor.world.inspect", risk_tier="R0"),
    ToolDefinition("ue_open_asset", "live-action", "planning", "editor.openAsset", risk_tier="R0"),
    ToolDefinition("ue_focus_asset", "live-action", "planning", "editor.focusAsset", risk_tier="R0"),
    ToolDefinition("ue_sync_content_browser", "live-action", "planning", "editor.syncContentBrowser", risk_tier="R0"),
    ToolDefinition("ue_focus_actor", "live-action", "planning", "editor.focusActor", risk_tier="R0"),
    ToolDefinition("ue_compile_blueprint", "live-action", "planning", "editor.compileBlueprint", risk_tier="R0"),
    ToolDefinition("ue_validate_asset", "live-action", "planning", "editor.validateAsset", risk_tier="R0"),
    ToolDefinition("ue_validate_folder", "live-action", "planning", "editor.validateFolder", risk_tier="R0"),
    ToolDefinition("ue_run_automation_test", "live-action", "planning", "editor.runAutomationTest", risk_tier="R0"),
    ToolDefinition(
        "ue_set_niagara_module_input",
        "live-action",
        "planning",
        "editor.setNiagaraModuleInput",
        risk_tier="R1",
        requires_workflow=True,
    ),
    ToolDefinition(
        "ue_refresh_asset_index_live",
        "live-action",
        "planning",
        "editor.getBlueprintGraphContext",
        risk_tier="R0",
    ),
    ToolDefinition("ue_get_editor_context", "realtime", "read", "editor.getEditorContext", risk_tier="R0"),
    ToolDefinition("ue_start_batch_task", "realtime", "planning", "editor.batchTask.start", risk_tier="R0"),
    ToolDefinition("ue_get_batch_task", "realtime", "read", "editor.batchTask.status", risk_tier="R0"),
    ToolDefinition("ue_cancel_batch_task", "realtime", "planning", "editor.batchTask.cancel", risk_tier="R0"),
    ToolDefinition(
        "ue_apply_blueprint_graph_layout_experimental",
        "live-action",
        "destructive",
        risk_tier="R2",
        experimental=True,
        experimental_gate="graph_layout_apply",
    ),
    ToolDefinition(
        "ue_save_blueprint_graph_layout_experimental",
        "live-action",
        "destructive",
        risk_tier="R3",
        experimental=True,
        experimental_gate="graph_layout_apply",
    ),
    ToolDefinition(
        "ue_focus_blueprint_graph",
        "live-action",
        "planning",
        risk_tier="R0",
        experimental=True,
        experimental_gate="graphpatch_edit",
    ),
    ToolDefinition(
        "ue_preview_blueprint_patch_experimental",
        "live-read",
        "read",
        risk_tier="R0",
        experimental=True,
        experimental_gate="graphpatch_edit",
    ),
    ToolDefinition(
        "ue_apply_blueprint_patch_experimental",
        "live-action",
        "destructive",
        risk_tier="R2",
        experimental=True,
        experimental_gate="graphpatch_edit",
    ),
    ToolDefinition(
        "ue_save_blueprint_patch_experimental",
        "live-action",
        "destructive",
        risk_tier="R3",
        experimental=True,
        experimental_gate="graphpatch_edit",
    ),
    ToolDefinition("ue_set_property", "live-action", "planning", high_level_change=True, risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_set_blueprint_default", "live-action", "planning", high_level_change=True, risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_set_component_property", "live-action", "planning", high_level_change=True, risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_set_pin_default", "live-action", "planning", high_level_change=True, risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_asset_property", "live-action", "destructive", high_level_change=True, risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_set_asset_property", "live-action", "planning", high_level_change=True, risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_apply_asset_property_live", "live-action", "destructive", risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_undo_asset_property_live", "live-action", "destructive", risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_discard_asset_property_live", "live-action", "destructive", risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_set_asset_reference_property", "live-action", "planning", high_level_change=True, risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_set_asset_structured_property", "live-action", "planning", high_level_change=True, risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_set_material_parameter", "live-action", "planning", high_level_change=True, risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_datatable", "live-action", "planning", high_level_change=True, risk_tier="R2", requires_workflow=True),
    ToolDefinition("ue_set_datatable_cell", "live-action", "planning", high_level_change=True, risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_set_datatable_row_fields", "live-action", "planning", high_level_change=True, risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_add_datatable_row", "live-action", "planning", high_level_change=True, risk_tier="R2", requires_workflow=True),
    ToolDefinition("ue_remove_datatable_row", "live-action", "planning", high_level_change=True, risk_tier="R2", requires_workflow=True),
    ToolDefinition("ue_rename_datatable_row", "live-action", "planning", high_level_change=True, risk_tier="R2", requires_workflow=True),
    ToolDefinition("ue_patch", "workflow", "destructive", risk_tier="R2", requires_workflow=True),
    ToolDefinition("ue_plan_patch", "workflow", "planning", risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_live_write", "live-action", "destructive", risk_tier="R2", requires_workflow=True),
    ToolDefinition("ue_plan_live_write_batch", "live-action", "planning", risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_apply_live_write_batch", "live-action", "destructive", risk_tier="R2", requires_workflow=True),
    ToolDefinition("ue_save_change_set_checkpoint", "live-action", "destructive", risk_tier="R3", requires_workflow=True),
    ToolDefinition("ue_verify_change_set_checkpoint", "live-action", "read", risk_tier="R0", requires_workflow=True),
    ToolDefinition("ue_recover_live_write_batch", "live-action", "destructive", risk_tier="R2", requires_workflow=True),
    ToolDefinition("ue_verify_live_write", "live-action", "planning", risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_verify_live_write_fast", "live-action", "read", risk_tier="R0", requires_workflow=True),
    ToolDefinition("ue_verify_live_write_checkpoint", "live-action", "read", risk_tier="R0", requires_workflow=True),
    ToolDefinition("ue_get_asset_state", "workflow", "read", risk_tier="R0", requires_workflow=True),
    ToolDefinition("ue_refresh_asset_index", "workflow", "planning", risk_tier="R2", requires_workflow=True),
    ToolDefinition("ue_blueprint_edit", "live-action", "destructive", risk_tier="R3", requires_workflow=True),
    ToolDefinition("ue_begin_blueprint_edit_session", "live-action", "destructive", risk_tier="R2", requires_workflow=True),
    ToolDefinition("ue_end_blueprint_edit_session", "live-action", "destructive", risk_tier="R2", requires_workflow=True),
    ToolDefinition("ue_move_blueprint_node", "live-action", "destructive", risk_tier="R2", requires_workflow=True),
    ToolDefinition("ue_move_blueprint_nodes", "live-action", "destructive", risk_tier="R2", requires_workflow=True),
    ToolDefinition("ue_save_authorized_asset", "live-action", "destructive", risk_tier="R3", requires_workflow=True),
    ToolDefinition("ue_save_asset", "live-action", "destructive", risk_tier="R3", requires_workflow=True),
    ToolDefinition("ue_change_set", "live-action", "planning", risk_tier="R3", requires_workflow=True),
    ToolDefinition("ue_create_change_set", "live-action", "planning", risk_tier="R1", requires_workflow=True),
    ToolDefinition("ue_get_change_set", "live-action", "read", risk_tier="R0", requires_workflow=True),
    ToolDefinition(
        "ue_world_edit",
        "live-action",
        "destructive",
        "editor.world.applyEdit",
        risk_tier="R3",
        requires_workflow=True,
    ),
    ToolDefinition("ue_source_control_status", "source-control", "read", risk_tier="R0"),
    ToolDefinition("ue_source_control_prepare_write", "source-control", "planning", risk_tier="R3"),
    ToolDefinition("ue_source_control_changelists", "source-control", "read", risk_tier="R0"),
    ToolDefinition("ue_source_control_prepare_changelist", "source-control", "planning", risk_tier="R3"),
    ToolDefinition("ue_source_control_resolve_status", "source-control", "read", risk_tier="R0"),
    ToolDefinition("ue_source_control_resolve_text", "source-control", "planning", risk_tier="R3"),
)

TOOL_DEFINITIONS_BY_NAME = {definition.name: definition for definition in TOOL_REGISTRY}

# Tools that one consolidated tool replaces.  When the consolidated surface is
# on, the replaced names are never registered or advertised, so a client never
# sees both.  Defined before the name lists below because they filter on it.
CONSOLIDATED_REPLACED_TOOLS: dict[str, tuple[str, ...]] = {
    "ue_datatable": (
        "ue_set_datatable_cell",
        "ue_set_datatable_row_fields",
        "ue_add_datatable_row",
        "ue_remove_datatable_row",
        "ue_rename_datatable_row",
    ),
    "ue_blueprint_edit": (
        "ue_begin_blueprint_edit_session",
        "ue_end_blueprint_edit_session",
        "ue_move_blueprint_node",
        "ue_move_blueprint_nodes",
        "ue_save_authorized_asset",
    ),
    "ue_patch": (
        "ue_plan_patch",
        "ue_get_asset_state",
        "ue_refresh_asset_index",
    ),
    "ue_change_set": (
        "ue_create_change_set",
        "ue_get_change_set",
        "ue_save_change_set_checkpoint",
        "ue_verify_change_set_checkpoint",
    ),
    "ue_live_write": (
        "ue_plan_live_write_batch",
        "ue_apply_live_write_batch",
        "ue_recover_live_write_batch",
        "ue_verify_live_write",
        "ue_verify_live_write_fast",
        "ue_verify_live_write_checkpoint",
    ),
    "ue_set_property": (
        "ue_set_blueprint_default",
        "ue_set_component_property",
        "ue_set_pin_default",
        "ue_set_material_parameter",
    ),
    "ue_asset_property": (
        "ue_set_asset_property",
        "ue_set_asset_reference_property",
        "ue_set_asset_structured_property",
        "ue_apply_asset_property_live",
        "ue_undo_asset_property_live",
        "ue_discard_asset_property_live",
    ),
    "ue_memory": (
        "ue_memory_search",
        "ue_memory_get",
        "ue_memory_get_context",
        "ue_memory_expand_node",
        "ue_memory_get_evidence",
    ),
    "ue_memory_write": (
        "ue_memory_add_rule",
        "ue_memory_record_finding",
        "ue_memory_record_task",
        "ue_memory_mark_superseded",
        "ue_memory_validate",
        "ue_memory_update_knowledge",
        "ue_memory_update_work",
    ),
    "ue_pie": (
        "ue_get_pie_state",
        "ue_get_pie_world_contexts",
        "ue_list_pie_actors",
        "ue_inspect_pie_actor",
        "ue_get_pie_scalars",
        "ue_list_pie_object_properties",
        "ue_read_pie_object_properties",
    ),
}

CONSOLIDATED_TOOL_NAMES: tuple[str, ...] = tuple(CONSOLIDATED_REPLACED_TOOLS)


def replaced_tool_names() -> frozenset[str]:
    """Every tool name a consolidated tool takes over."""

    return frozenset(name for names in CONSOLIDATED_REPLACED_TOOLS.values() for name in names)


QUERY_TOOL_NAMES = [definition.name for definition in TOOL_REGISTRY if definition.group == "query"]
MEMORY_TOOL_NAMES = [
    definition.name
    for definition in TOOL_REGISTRY
    if definition.group == "memory" and definition.name not in replaced_tool_names()
]
LIVE_EDITOR_TOOL_NAMES = [
    definition.name
    for definition in TOOL_REGISTRY
    if definition.group in {"live-read", "live-action", "realtime"}
    and not definition.requires_workflow
    and not definition.experimental
    and definition.name not in replaced_tool_names()
]
WORKFLOW_TOOL_NAMES = [definition.name for definition in TOOL_REGISTRY if definition.requires_workflow]
SOURCE_CONTROL_TOOL_NAMES = [
    definition.name for definition in TOOL_REGISTRY if definition.group == "source-control"
]
HIGH_LEVEL_WRITE_TOOL_NAMES = [
    definition.name
    for definition in TOOL_REGISTRY
    if definition.high_level_change and definition.name not in replaced_tool_names()
]
LIVE_EDITOR_METHODS = {
    definition.name: definition.live_method
    for definition in TOOL_REGISTRY
    if definition.group in {"live-read", "live-action", "realtime"}
    and not definition.experimental
    and definition.live_method
}


def _experimental_gate_enabled(
    definition: ToolDefinition,
    *,
    live_editor_enabled: bool,
    experimental_graph_layout_apply: bool,
    experimental_graphpatch_edit: bool,
) -> bool:
    if not definition.experimental:
        return True
    if not live_editor_enabled:
        return False
    if definition.experimental_gate == "graph_layout_apply":
        return experimental_graph_layout_apply
    if definition.experimental_gate == "graphpatch_edit":
        return experimental_graphpatch_edit
    return False


def tool_definitions_for_mode(
    *,
    live_editor_enabled: bool,
    workflow_enabled: bool,
    memory_enabled: bool = False,
    source_control_enabled: bool = False,
    experimental_graph_layout_apply: bool = False,
    experimental_graphpatch_edit: bool = False,
) -> list[ToolDefinition]:
    enabled_groups: set[ToolGroup] = {"query"}
    if memory_enabled:
        enabled_groups.add("memory")
    if live_editor_enabled:
        enabled_groups.update({"live-read", "live-action", "realtime"})
    if workflow_enabled:
        enabled_groups.add("workflow")
    if source_control_enabled:
        enabled_groups.add("source-control")
    return [
        definition
        for definition in TOOL_REGISTRY
        if _experimental_gate_enabled(
            definition,
            live_editor_enabled=live_editor_enabled,
            experimental_graph_layout_apply=experimental_graph_layout_apply,
            experimental_graphpatch_edit=experimental_graphpatch_edit,
        )
        and (
            (definition.group in enabled_groups and not definition.requires_workflow)
            or (
                workflow_enabled
                and definition.requires_workflow
                and (not definition.live_method or live_editor_enabled)
            )
        )
    ]


ToolProfile = Literal["core", "read", "live", "live-write", "full"]

TOOL_PROFILE_NAMES: tuple[ToolProfile, ...] = ("core", "read", "live", "live-write", "full")

# A profile is an UPPER BOUND on the tool groups a session may see.  It never
# enables a group that the run flags left off: the effective set is
# profile groups intersected with what the server actually registered.
TOOL_PROFILE_GROUPS: dict[ToolProfile, frozenset[ToolGroup]] = {
    "core": frozenset({"query"}),
    "read": frozenset({"query", "memory"}),
    "live": frozenset({"query", "memory", "live-read", "realtime"}),
    "live-write": frozenset({"query", "memory", "live-read", "live-action", "realtime"}),
    "full": frozenset(
        {"query", "memory", "live-read", "live-action", "realtime", "workflow", "source-control"}
    ),
}


def profile_groups(profile: str) -> frozenset[ToolGroup]:
    """The tool groups one profile may expose.  Unknown profiles are rejected."""

    groups = TOOL_PROFILE_GROUPS.get(profile)  # type: ignore[arg-type]
    if groups is None:
        raise ValueError(
            f"Unknown tool profile {profile!r}; expected one of {TOOL_PROFILE_NAMES}."
        )
    return groups


def tool_group_for_name(name: str) -> ToolGroup | None:
    """The registry group of one tool name, or None when the registry does not know it."""

    definition = TOOL_DEFINITIONS_BY_NAME.get(name)
    return definition.group if definition is not None else None


def tool_profile_allows(profile: str, tool_name: str) -> bool:
    """Whether a profile may expose one tool.

    Tools the registry does not know (experimental surfaces registered outside it,
    legacy helpers) are allowed: the profile must not silently hide them.
    """

    group = tool_group_for_name(tool_name)
    if group is None:
        return True
    return group in profile_groups(profile)


TOOL_GROUP_NAMES: tuple[ToolGroup, ...] = (
    "query",
    "memory",
    "realtime",
    "live-read",
    "live-action",
    "workflow",
    "source-control",
)


def parse_tool_groups(spec: str) -> frozenset[ToolGroup]:
    """Turn a comma-separated ``--tool-groups`` value into a validated group set.

    The five profiles are presets over these same groups, so an explicit list is
    only a finer-grained way to say the same thing; it is not a second mechanism.
    An empty selection is rejected instead of silently meaning "nothing".
    """

    groups: set[ToolGroup] = set()
    for raw in spec.split(","):
        name = raw.strip().lower()
        if not name:
            continue
        if name not in TOOL_GROUP_NAMES:
            raise ValueError(
                f"Unknown tool group {name!r}; expected a comma-separated subset of "
                f"{', '.join(TOOL_GROUP_NAMES)}."
            )
        groups.add(name)  # type: ignore[arg-type]
    if not groups:
        raise ValueError(
            f"--tool-groups needs at least one of: {', '.join(TOOL_GROUP_NAMES)}."
        )
    return frozenset(groups)


def resolve_tool_selection(
    profile: str | None, groups: str | None = None
) -> frozenset[ToolGroup] | None:
    """The group set a session exposes; an explicit group list wins over a profile.

    ``None`` means "no bound": every group the run flags enabled stays visible.
    """

    if groups is not None:
        return parse_tool_groups(groups)
    if profile is None:
        return None
    return profile_groups(profile)


def tool_group_is_allowed(
    selection: frozenset[ToolGroup] | None, tool_name: str
) -> bool:
    """Whether a resolved selection may expose one tool.

    ``None`` keeps everything, and names the registry does not know stay visible
    for the same reason ``tool_profile_allows`` keeps them.
    """

    if selection is None:
        return True
    group = tool_group_for_name(tool_name)
    if group is None:
        return True
    return group in selection


def tool_names_for_profile(
    profile: str,
    *,
    live_editor_enabled: bool = False,
    workflow_enabled: bool = False,
    memory_enabled: bool = False,
    source_control_enabled: bool = False,
    experimental_graph_layout_apply: bool = False,
    experimental_graphpatch_edit: bool = False,
) -> list[str]:
    """Mode-filtered tool names, further narrowed by one profile."""

    allowed = profile_groups(profile)
    return [
        name
        for name in tool_names_for_mode(
            live_editor_enabled=live_editor_enabled,
            workflow_enabled=workflow_enabled,
            memory_enabled=memory_enabled,
            source_control_enabled=source_control_enabled,
            experimental_graph_layout_apply=experimental_graph_layout_apply,
            experimental_graphpatch_edit=experimental_graphpatch_edit,
        )
        if (tool_group_for_name(name) or "query") in allowed
    ]


def tool_names_for_mode(
    *,
    live_editor_enabled: bool = False,
    workflow_enabled: bool = False,
    memory_enabled: bool = False,
    source_control_enabled: bool = False,
    experimental_graph_layout_apply: bool = False,
    experimental_graphpatch_edit: bool = False,
) -> list[str]:
    return [
        definition.name
        for definition in tool_definitions_for_mode(
            live_editor_enabled=live_editor_enabled,
            workflow_enabled=workflow_enabled,
            memory_enabled=memory_enabled,
            source_control_enabled=source_control_enabled,
            experimental_graph_layout_apply=experimental_graph_layout_apply,
            experimental_graphpatch_edit=experimental_graphpatch_edit,
        )
    ]


def consolidated_tool_names_for_mode(
    *,
    live_editor_enabled: bool = False,
    workflow_enabled: bool = False,
    memory_enabled: bool = False,
    source_control_enabled: bool = False,
    experimental_graph_layout_apply: bool = False,
    experimental_graphpatch_edit: bool = False,
) -> list[str]:
    """Registered names for one mode with every replaced per-verb name removed.

    This is what an unprofiled server exposes: the mode filter, minus the names a
    consolidated tool took over, in registry order.
    """

    replaced = replaced_tool_names()
    return [
        name
        for name in tool_names_for_mode(
            live_editor_enabled=live_editor_enabled,
            workflow_enabled=workflow_enabled,
            memory_enabled=memory_enabled,
            source_control_enabled=source_control_enabled,
            experimental_graph_layout_apply=experimental_graph_layout_apply,
            experimental_graphpatch_edit=experimental_graphpatch_edit,
        )
        if name not in replaced
    ]


def effective_tool_names_for_profile(
    profile: str,
    *,
    live_editor_enabled: bool = False,
    workflow_enabled: bool = False,
    memory_enabled: bool = False,
    source_control_enabled: bool = False,
    experimental_graph_layout_apply: bool = False,
    experimental_graphpatch_edit: bool = False,
) -> list[str]:
    """What a client actually receives: profile minus replaced names plus consolidated tools."""

    return effective_tool_names_for_selection(
        profile_groups(profile),
        live_editor_enabled=live_editor_enabled,
        workflow_enabled=workflow_enabled,
        memory_enabled=memory_enabled,
        source_control_enabled=source_control_enabled,
        experimental_graph_layout_apply=experimental_graph_layout_apply,
        experimental_graphpatch_edit=experimental_graphpatch_edit,
    )


def effective_tool_names_for_selection(
    selection: frozenset[ToolGroup] | None,
    *,
    live_editor_enabled: bool = False,
    workflow_enabled: bool = False,
    memory_enabled: bool = False,
    source_control_enabled: bool = False,
    experimental_graph_layout_apply: bool = False,
    experimental_graphpatch_edit: bool = False,
) -> list[str]:
    """What a client receives for a resolved group selection (``None`` keeps everything)."""

    names: list[str] = []
    for name in consolidated_tool_names_for_mode(
        live_editor_enabled=live_editor_enabled,
        workflow_enabled=workflow_enabled,
        memory_enabled=memory_enabled,
        source_control_enabled=source_control_enabled,
        experimental_graph_layout_apply=experimental_graph_layout_apply,
        experimental_graphpatch_edit=experimental_graphpatch_edit,
    ):
        if tool_group_is_allowed(selection, name):
            names.append(name)
    return names


def _tool_descriptor(definition: ToolDefinition) -> dict[str, object]:
    descriptor: dict[str, object] = {
        "name": definition.name,
        "readOnly": definition.read_only,
        "destructive": definition.destructive,
        "riskTier": definition.risk_tier,
    }
    if definition.experimental:
        descriptor["experimental"] = True
    return descriptor


def tool_descriptors_for_mode(
    *,
    live_editor_enabled: bool,
    workflow_enabled: bool,
    memory_enabled: bool = False,
    source_control_enabled: bool = False,
    experimental_graph_layout_apply: bool = False,
    experimental_graphpatch_edit: bool = False,
) -> list[dict[str, object]]:
    """Descriptors for what a client can actually call: replaced names excluded."""

    replaced = replaced_tool_names()
    return [
        _tool_descriptor(definition)
        for definition in tool_definitions_for_mode(
            live_editor_enabled=live_editor_enabled,
            workflow_enabled=workflow_enabled,
            memory_enabled=memory_enabled,
            source_control_enabled=source_control_enabled,
            experimental_graph_layout_apply=experimental_graph_layout_apply,
            experimental_graphpatch_edit=experimental_graphpatch_edit,
        )
        if definition.name not in replaced
    ]

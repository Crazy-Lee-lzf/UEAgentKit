from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .agent_api import (
    MAX_MCP_GRAPH_LIMIT,
    MAX_MCP_NODE_LIMIT,
    MAX_MCP_REFERENCE_LIMIT,
    MAX_MCP_SEARCH_LIMIT,
    MAX_MCP_SYMBOL_LIMIT,
    IndexQueryService,
    IndexSnapshotError,
)
from .animation_scale_fix_batch import (
    MAX_BATCH_SCALE_FIX_ASSETS,
    MAX_BATCH_SCALE_FIX_PLANS,
    MAX_BATCH_LIVE_STEP,
    MAX_BATCH_SAVE_STEP,
    MAX_BATCH_VERIFY_STEP,
    MAX_BATCH_INDEX_REFRESH_STEP,
    MAX_BATCH_ROLLBACK_STEP,
    SUPPORTED_BATCH_CLASSIFICATIONS,
)
from .agent_workflow import (
    PatchWorkflowConfig,
    PatchWorkflowService,
    WorkflowError,
)
from .workflow_common import subprocess_workflow_enabled_for_project
from .change_sets import register_change_set_tools
from .config import (
    DEFAULT_DATABASE,
    DEFAULT_MEMORY_DATABASE,
    resolve_project_policy,
)
from .doc_catalog import build_default_doc_catalog
from .editor_bridge import (
    LiveEditorBridgeConfig,
    LiveEditorBridgeService,
    LiveEditorError,
)
from .impact_analysis import (
    MAX_IMPACT_CONSUMERS,
    MAX_IMPACT_DEPTH,
    MAX_IMPACT_EDGES,
    MAX_IMPACT_PATHS,
    MAX_IMPACT_TARGETS,
    ImpactAnalysisError,
    SUPPORTED_SUBJECT_KINDS,
    UNSUPPORTED_SUBJECT_KINDS,
)
from .index_snapshot import apply_editor_freshness
from .mcp_live_action_tools import register_live_action_tools
from .mcp_live_tools import GRAPH_CONTEXT_TOOL_NAME, register_live_read_tools
from .mcp_pure_live_tools import (
    PURE_LIVE_READ_TOOL_NAMES,
    register_pure_live_meta_tools,
)
from .mcp_graph_layout_test_only import register_graph_layout_test_only_tool
from .mcp_graph_layout_p8_test_only import register_graph_layout_p8_test_only_tool
from .mcp_graph_layout_experimental import register_graph_layout_experimental_tools
from .mcp_patch_experimental import register_patch_experimental_tools
from .mcp_node_spawn_read import (
    NODE_ACTION_SEARCH_TOOL_NAME,
    register_node_spawn_read_tools,
)
from .mcp_focus_blueprint_graph_experimental import register_focus_blueprint_graph_tool
from .experimental_patch import (
    APPLY_TOOL_NAME as EXPERIMENTAL_PATCH_APPLY_TOOL_NAME,
    PREVIEW_TOOL_NAME as EXPERIMENTAL_PATCH_PREVIEW_TOOL_NAME,
    SAVE_TOOL_NAME as EXPERIMENTAL_PATCH_SAVE_TOOL_NAME,
    PatchError,
)
from .experimental_graph_layout import (
    APPLY_TOOL_NAME as EXPERIMENTAL_APPLY_TOOL_NAME,
    SAVE_TOOL_NAME as EXPERIMENTAL_SAVE_TOOL_NAME,
)
from .p7_test_only import APPLY_TOOL_NAME, FIXED_ASSET_PATH, FIXED_PROJECT_PATH, is_fixed_project
from .p8_test_only import (
    APPLY_TOOL_NAME as P8_APPLY_TOOL_NAME,
    FIXED_ASSET_PATH as P8_FIXED_ASSET_PATH,
    FIXED_PROJECT_PATH as P8_FIXED_PROJECT_PATH,
    is_fixed_project as is_fixed_p8_project,
)
from .mcp_memory_tools import register_memory_tools
from .mcp_graph_patch_tools import (
    GRAPH_PATCH_PREVIEW_TOOL_NAME,
    register_graph_patch_tools,
)
from .mcp_consolidated_tools import register_consolidated_tools
from .mcp_query_tools import register_query_tools
from .mcp_realtime_tools import register_realtime_tools
from .mcp_source_control_tools import register_source_control_tools
from .mcp_workflow_tools import register_workflow_tools
from .realtime_tasks import register_batch_task_tools
from .memory_service import ProjectMemoryService, ProjectMemoryServiceError
from .patches import get_operation_registry
from .query_protocol import (
    DEFAULT_OUTPUT_TOKEN_BUDGET,
    MAX_OUTPUT_TOKEN_BUDGET,
    MIN_OUTPUT_TOKEN_BUDGET,
    ContinuationTokenError,
)
from .semantic_diff import (
    MAX_SEMANTIC_DIFF_ASSETS,
    MAX_SEMANTIC_DIFF_CHANGES,
    MAX_SEMANTIC_DIFF_GAPS,
    MAX_SEMANTIC_DIFF_UNCHANGED,
    SEMANTIC_DIFF_SCHEMA_VERSION,
)
from .semantic_diff_workflow import SemanticDiffEvidenceError
from .verification_trust import (
    ASSERTION_FAMILIES,
    ASSERTION_REQUIREMENTS,
    ASSERTION_STATUSES,
    MAX_EXTRA_VALIDATION_ASSETS,
    MAX_REQUIRED_AUTOMATION_TESTS,
    MAX_VERIFICATION_ASSERTIONS,
    MAX_VERIFICATION_ASSETS,
    MAX_VERIFICATION_EVIDENCE_REFS,
    TRUST_VERDICT_STATES,
    VERIFICATION_RULE_VERSION,
    VERIFICATION_TRUST_SCHEMA_VERSION,
    VerificationTrustError,
)
from .source_control import P4SourceControlService
from .tool_registry import (
    HIGH_LEVEL_WRITE_TOOL_NAMES,
    TOOL_GROUP_NAMES,
    TOOL_PROFILE_NAMES,
    LIVE_EDITOR_TOOL_NAMES,
    MEMORY_TOOL_NAMES,
    SOURCE_CONTROL_TOOL_NAMES,
    TOOL_DEFINITIONS_BY_NAME,
    ToolGroup,
    resolve_tool_selection,
    tool_descriptors_for_mode,
    tool_group_is_allowed,
    replaced_tool_names,
)
from .snapshot_lifecycle import (
    FrozenSessionSnapshot,
    SnapshotLifecycleError,
    freeze_active_snapshot,
    resolve_active_snapshot,
)
from .task_context import (
    MAX_CANDIDATE_SEARCH_TERMS,
    MAX_CORRELATION_LINKS,
    MAX_TASK_CONTEXT_ASSETS,
    MAX_TASK_CONTEXT_CANDIDATES,
    TASK_CONTEXT_SCHEMA_VERSION,
    TaskContextService,
    register_task_context_tools,
)

try:
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations
except ModuleNotFoundError as exc:  # pragma: no cover - exercised in dependency-free installs
    FastMCP = None  # type: ignore[assignment,misc]
    ToolAnnotations = None  # type: ignore[assignment,misc]
    _MCP_IMPORT_ERROR: ModuleNotFoundError | None = exc
else:
    _MCP_IMPORT_ERROR = None


MCP_SERVER_NAME = "UE Agent Kit"
TOOL_ROOT = Path(__file__).resolve().parents[2]
STRICT_MEMORY_ARGUMENT_TOOL_NAMES = (
    "ue_memory",
    "ue_memory_write",
    "ue_memory_list_l0_events",
    "ue_memory_get_l0_event",
    "ue_memory_get_context",
    "ue_memory_expand_node",
    "ue_memory_get_evidence",
    "ue_memory_update_knowledge",
    "ue_memory_update_work",
)
STRICT_TASK_CONTEXT_ARGUMENT_TOOL_NAMES = ("ue_get_task_context",)
STRICT_IMPACT_ARGUMENT_TOOL_NAMES = ("ue_analyze_change_impact",)
STRICT_SEMANTIC_DIFF_ARGUMENT_TOOL_NAMES = ("ue_analyze_semantic_diff",)
STRICT_VERIFICATION_TRUST_ARGUMENT_TOOL_NAMES = (
    "ue_build_verification_plan",
    "ue_evaluate_trust_verdict",
)
STRICT_SOURCE_CONTROL_ARGUMENT_TOOL_NAMES = (
    "ue_source_control_status",
    "ue_source_control_prepare_write",
    "ue_source_control_changelists",
    "ue_source_control_prepare_changelist",
    "ue_source_control_resolve_status",
    "ue_source_control_resolve_text",
)


def _enforce_strict_tool_arguments(server: Any, tool_names: Sequence[str]) -> None:
    tool_manager = getattr(server, "_tool_manager", None)
    if tool_manager is None:
        raise RuntimeError("FastMCP Tool Manager is unavailable.")
    for tool_name in tool_names:
        tool = tool_manager.get_tool(tool_name)
        if tool is None:
            # A tool profile may have left this tool unregistered; strictness
            # only applies to tools the client can actually call.
            continue
        argument_model = getattr(getattr(tool, "fn_metadata", None), "arg_model", None)
        if argument_model is None:
            raise RuntimeError(f"FastMCP argument model is unavailable for {tool_name}.")
        argument_model.model_config = {
            **argument_model.model_config,
            "extra": "forbid",
        }
        argument_model.model_rebuild(force=True)
        tool.parameters = argument_model.model_json_schema()


def _server_instructions(
    write_tools_enabled: bool,
    commit_enabled: bool,
    live_editor_enabled: bool,
    memory_enabled: bool,
) -> str:
    base = (
        "Use ue_get_capabilities to inspect the active server contract and ue_get_project_status for the fixed "
        "project and index state. Use ue_search to locate assets or symbols, ue_get_asset for one exact asset path, "
        "and ue_find_references for dependency and Blueprint reference edges. "
        "Use ue_get_task_context with the task query and explicit target asset paths to obtain bounded Index, "
        "Revision, Memory, and Live Editor facts plus deterministic risks in one request; its correlation "
        "section deterministically joins Active Work, an explicitly requested Change Set, the Live Editor "
        "session, and Memory Evidence without model inference or persistence. "
        "Use ue_analyze_change_impact with exact /Game target paths for asset-level analysis, or "
        "with a safe project-relative indexed source owner plus subject_kind=code-symbol and an exact "
        "cpp:type stable ID for Code Knowledge analysis. The bounded reverse-reference result includes "
        "direct and indirect consumers, validation targets, and deterministic risks; static references "
        "never prove runtime breakage. "
        "Use ue_analyze_semantic_diff only with an explicit change_set_id to align Plan intent with "
        "live, persisted, or independently verified evidence; it is read-only, never discovers private "
        "Change Sets, and does not issue an R3 trust verdict. "
        "Use ue_build_verification_plan and ue_evaluate_trust_verdict only with an explicit change_set_id; "
        "they are read-only, deterministic, never ingest arbitrary evidence, and never auto-execute Compile, "
        "Validation, Automation, Save, Verify, rollback, or a Writer. A verified verdict is scoped to the "
        "generated plan and does not claim universal gameplay, visual, performance, or runtime correctness. "
        "For a persistent real write, first create a Change Set, then pass the same change_set_id through write, "
        "authorized save, independent verify, verified Semantic Diff, Verification Plan, every missing Required "
        "evidence action, and Trust Verdict. For an exact-rollback task, independently verify the transient write "
        "and complete rollback before optional actions that can load the asset. Once independent evidence proves "
        "package bytes, canonical state, frozen revision, dirty state, and package inventory exactly match the "
        "baseline, the rollback task is successful: do not evaluate Trust against the transient Change Set revision, "
        "and report trustVerdict not-evaluated. Harness cleanup is not Agent recovery. Do not refresh the frozen "
        "asset index or "
        "restart the MCP server before that scoped verdict; captured Compile, Validation, and Automation evidence is "
        "session-local and must be re-run after a restart. Persistence verified is not Trust verified. Stale, Dirty, "
        "policy-blocked, or Required-evidence-missing work is not successful merely because the block was detected. "
    )
    live_text = (
        "The ue_editor_*, ue_get_*, bounded Batch Task, and journaled Change Set live tools operate "
        "on the fixed local Unreal Editor Bridge; they never accept endpoints, tokens, filesystem "
        "paths, arbitrary UObject calls, Console commands, Python, or Shell. "
        if live_editor_enabled
        else "Live Editor access is not configured. "
    )
    memory_text = (
        "The ue_memory / ue_memory_write tools use one persistent database and Project Key fixed at server startup; "
        "Tool arguments cannot select another database or project. Query valid Project Memory before "
        "planning related work and never treat stale or superseded records as current facts. "
        if memory_enabled
        else "Persistent Project Memory is not configured. "
    )
    memory_workflow_text = (
        'After ue_patch(action="verify") succeeds or ue_patch(action="rollback") completes a verified Commit, call '
        "ue_memory_write with memoryTaskEvidence.arguments unchanged; never invent or edit "
        "its Patch, Backup Manifest, Validation Evidence, or Revision references. "
        if memory_enabled and write_tools_enabled
        else ""
    )
    if not write_tools_enabled:
        return (
            "Read-only access to the UE Agent Kit SQLite index. "
            + base
            + live_text
            + memory_text
            + ("This server cannot execute shell commands or write assets.")
        )
    commit_text = (
        "Explicit Commit and rollback Commit are enabled, but each requires a successful prior Dry Run, "
        "a one-time session receipt, and an exact confirmation phrase."
        if commit_enabled
        else "Planning, Dry Run, and independent verification are enabled; Commit and rollback Commit are disabled."
    )
    return (
        "Fixed-project UE Agent Kit workflow. "
        + base
        + live_text
        + memory_text
        + "Prefer ue_set_property, ue_asset_property, and ue_datatable for common Blueprint, asset, Material Instance, and DataTable changes. "
        "They create a strict Plan by default and may run Plan plus Dry Run, but never Commit. Use ue_patch(action=\"apply\") only "
        "with the returned planId and one-time Dry Run receipt. When a request contains multiple W4 operations "
        "(setAssetProperty, setVariableDefault, setComponentProperty, setPinDefault), prefer the read-only "
        "ue_live_write(action=\"plan_batch\") planner. The low-level ue_patch(action=\"plan\") remains available for "
        "registered Operations not covered by a high-level Tool. Tool arguments cannot choose filesystem paths, policies, projects, "
        "engines, databases, Editor Bridge endpoints, or arbitrary Unreal commands. "
        + memory_workflow_text
        + commit_text
    )


def _server_mode(
    write_tools_enabled: bool,
    commit_enabled: bool,
    memory_enabled: bool = False,
) -> str:
    if not write_tools_enabled:
        return "fixed-project-memory" if memory_enabled else "read-only"
    return "fixed-project-commit" if commit_enabled else "fixed-project-dry-run"


def _read_engine_status(workflow_service: PatchWorkflowService | None) -> dict[str, Any]:
    if workflow_service is None:
        return {"configured": False, "state": "unavailable"}
    build_version = workflow_service.config.engine_root / "Engine" / "Build" / "Build.version"
    try:
        payload = json.loads(build_version.read_text(encoding="utf-8-sig"))
        major = int(payload["MajorVersion"])
        minor = int(payload["MinorVersion"])
        patch = int(payload["PatchVersion"])
    except (FileNotFoundError, OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return {"configured": True, "state": "unknown"}
    return {
        "configured": True,
        "state": "available",
        "version": f"{major}.{minor}.{patch}",
        "changelist": payload.get("Changelist"),
        "compatibleChangelist": payload.get("CompatibleChangelist"),
        "isLicenseeVersion": payload.get("IsLicenseeVersion"),
    }


def _selection_visible_names(
    names: Sequence[str], selection: frozenset[ToolGroup] | None
) -> list[str]:
    """The subset of ``names`` one group selection lets a client call (None keeps all)."""

    if selection is None:
        return list(names)
    return [name for name in names if tool_group_is_allowed(selection, name)]


def _capabilities_response(
    workflow_service: PatchWorkflowService | None,
    live_editor_service: LiveEditorBridgeService | None,
    memory_service: ProjectMemoryService | None,
    source_control_service: P4SourceControlService | None = None,
    *,
    p7_test_only_graph_layout_apply: bool = False,
    p8_test_only_graph_layout_apply: bool = False,
    experimental_graph_layout_apply: bool = False,
    experimental_graphpatch_edit: bool = False,
    tool_profile: str | None = None,
    tool_selection: frozenset[ToolGroup] | None = None,
    tool_groups_spec: str | None = None,
    live_editor_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    write_tools_enabled = workflow_service is not None
    commit_enabled = bool(workflow_service and workflow_service.config.commit_enabled)
    live_editor_enabled = live_editor_service is not None
    memory_enabled = memory_service is not None
    source_control_enabled = source_control_service is not None
    # ue_pie lives in the live-read group, so the selection can hide it too.
    pie_visible = bool(
        live_editor_enabled and tool_group_is_allowed(tool_selection, "ue_pie")
    )
    # The memory hand-off only exists when both ends are callable: the workflow
    # tools that produce the evidence and the facade that records it.
    memory_handoff = bool(
        memory_enabled
        and write_tools_enabled
        and tool_group_is_allowed(tool_selection, "ue_memory_write")
        and tool_group_is_allowed(tool_selection, "ue_patch")
    )
    experimental_registered = bool(live_editor_enabled and experimental_graph_layout_apply)
    observed_capabilities = (
        live_editor_status.get("capabilities")
        if isinstance(live_editor_status, dict) and live_editor_status.get("state") == "available"
        else []
    )
    experimental_plugin_opt_in = bool(
        isinstance(observed_capabilities, list)
        and "editor.applyBlueprintGraphLayoutExperimental" in observed_capabilities
        and "editor.saveBlueprintGraphLayoutExperimental" in observed_capabilities
    )
    atomic_patch_registered = bool(live_editor_enabled and experimental_graphpatch_edit)
    atomic_patch_plugin_opt_in = bool(
        isinstance(observed_capabilities, list)
        and "editor.previewBlueprintPatchExperimental" in observed_capabilities
        and "editor.applyBlueprintPatchExperimental" in observed_capabilities
        and "editor.saveBlueprintPatchExperimental" in observed_capabilities
    )
    memory_status = memory_service.status() if memory_service is not None else None
    verification_evidence_status = (
        workflow_service.verification_evidence_store.status()
        if workflow_service is not None
        else {
            "persistent": False,
            "arbitraryIngest": False,
            "projectBound": True,
            "bounded": True,
            "recordCount": 0,
            "maxRecords": 256,
            "capturedTools": [],
        }
    )
    return {
        "schemaVersion": "1.0",
        "tool": "ue_get_capabilities",
        "ok": True,
        "readOnly": True,
        "toolProfile": "custom" if tool_groups_spec else tool_profile,
        "toolGroups": (
            [name for name in TOOL_GROUP_NAMES if name in tool_selection]
            if tool_selection is not None
            else None
        ),
        "server": {
            "name": MCP_SERVER_NAME,
            "version": __version__,
            "transport": "stdio",
            "mode": _server_mode(write_tools_enabled, commit_enabled, memory_enabled),
        },
        "tools": (
            [
                descriptor
                for descriptor in tool_descriptors_for_mode(
                    live_editor_enabled=live_editor_enabled,
                    workflow_enabled=write_tools_enabled,
                    memory_enabled=memory_enabled,
                    source_control_enabled=source_control_enabled,
                )
                if tool_group_is_allowed(tool_selection, str(descriptor["name"]))
            ]
            + (
                [
                    {
                        "name": APPLY_TOOL_NAME,
                        "readOnly": False,
                        "destructive": True,
                    }
                ]
                if live_editor_enabled and p7_test_only_graph_layout_apply
                else []
            )
            + (
                [
                    {
                        "name": EXPERIMENTAL_APPLY_TOOL_NAME,
                        "readOnly": False,
                        "destructive": True,
                        "experimental": True,
                    },
                    {
                        "name": EXPERIMENTAL_SAVE_TOOL_NAME,
                        "readOnly": False,
                        "destructive": True,
                        "experimental": True,
                    },
                ]
                if live_editor_enabled and experimental_graph_layout_apply
                else []
            )
            + (
                [
                    {
                        "name": EXPERIMENTAL_PATCH_PREVIEW_TOOL_NAME,
                        "readOnly": True,
                        "destructive": False,
                        "experimental": True,
                    },
                    {
                        "name": EXPERIMENTAL_PATCH_APPLY_TOOL_NAME,
                        "readOnly": False,
                        "destructive": True,
                        "experimental": True,
                    },
                    {
                        "name": EXPERIMENTAL_PATCH_SAVE_TOOL_NAME,
                        "readOnly": False,
                        "destructive": False,
                        "experimental": True,
                    },
                ]
                if live_editor_enabled and experimental_graphpatch_edit
                else []
            )
        ),
        "operations": {
            "available": write_tools_enabled,
            "items": get_operation_registry() if write_tools_enabled else [],
        },
        "codeKnowledge": {
            "supported": True,
            "sourceProfile": "code",
            "sourceAssetClass": "CppSourceFile",
            "sourceSemanticKinds": ["class", "struct", "enum"],
            "sourceReferenceKinds": ["inherits", "include"],
            "reflectionSupported": True,
            "reflectionKinds": ["class", "struct", "enum", "function", "property"],
            "reflectionReferenceKinds": ["inherits", "implements"],
            "impactSubjectKind": "code-symbol",
            "impactTrustedReferenceKinds": ["inherits", "include", "implements"],
            "queryTools": ["ue_search", "ue_get_asset", "ue_find_references", "ue_analyze_change_impact"],
            "workflowScript": "scripts/RunCodeKnowledge.ps1",
            "fullCppParser": False,
            "callGraph": False,
        },
        "sourceControl": {
            "configured": source_control_enabled,
            "advisory": True,
            "tools": _selection_visible_names(SOURCE_CONTROL_TOOL_NAMES, tool_selection) if source_control_enabled else [],
            "submitCapability": False,
            "revertCapability": False,
            "deleteCapability": False,
            "arbitraryCommandExecution": False,
            "shellPassthrough": False,
            "providerUnavailableDegradesToAdvisory": True,
            "pendingChangelistPreparation": source_control_enabled,
            "boundedTextResolve": source_control_enabled,
            "binaryAutomaticResolve": False,
        },
        "liveEditor": {
            "configured": live_editor_enabled,
            "transport": "localhost-tcp" if live_editor_enabled else "unavailable",
            "tools": _selection_visible_names(LIVE_EDITOR_TOOL_NAMES, tool_selection) if live_editor_enabled else [],
            "source": "editor-memory" if live_editor_enabled else "unavailable",
            "fixedProject": live_editor_enabled,
            "fixedEndpoint": live_editor_enabled,
            "projectVersionHandshake": live_editor_enabled,
            "arbitraryEndpointArguments": False,
            "arbitraryUObject": False,
            "arbitraryConsole": False,
            "arbitraryPython": False,
            "arbitraryShell": False,
            "writeSupported": bool(live_editor_enabled and write_tools_enabled and commit_enabled),
            "assetWriteSupported": bool(live_editor_enabled and write_tools_enabled and commit_enabled),
            "editorActions": {
                "available": live_editor_enabled,
                "tools": [
                    "ue_open_asset",
                    "ue_focus_asset",
                    "ue_sync_content_browser",
                    "ue_focus_actor",
                    "ue_compile_blueprint",
                    "ue_validate_asset",
                    "ue_validate_folder",
                    "ue_run_automation_test",
                ]
                if live_editor_enabled
                else [],
                "saveSupported": bool(live_editor_enabled and write_tools_enabled and commit_enabled),
                "pieSupported": False,
                "assetPathsAreExactGameObjectPaths": True,
                "actorIdentity": "current-editor-world-actor-guid",
                "folderValidationMaxAssets": 500,
                "returnedValidationIssueLimit": 200,
                "automationExactTestNameOnly": True,
                "automationSingleParticipantOnly": True,
                "automationTimeoutSecondsMax": 300,
                "automationReturnedEntryLimit": 200,
                "validationEvidenceSchemaVersion": "1.0",
                "validationEvidenceProjectBound": True,
                "validationEvidenceRevisionSetBound": True,
                "automationRevisionCoverage": "not-applicable",
            },
            "pieRuntimeInspection": {
                "available": pie_visible,
                "readOnly": True,
                "requiresDatabase": False,
                "serverStartupRequiresIndexDatabase": True,
                "requiresPieStopped": False,
                "pieControlSupported": False,
                "tool": "ue_pie" if pie_visible else "",
                "actions": ["worlds", "inspect_actor"] if pie_visible else [],
                "bridgeMethods": [
                    "editor.getPieWorldContexts",
                    "editor.inspectPieActor",
                ]
                if live_editor_enabled
                else [],
                "maxWorldContexts": 32,
                "maxActorComponents": 128,
                "maxComponentAssets": 32,
                "maxAmbiguousCandidates": 8,
                "actorIdentityFields": ["actorPath", "actorGuid", "actorName", "actorLabel"],
                "actorIdentityPolicy": "exactly-one-field-and-reject-ambiguous-names",
                "serverClientIdentification": True,
                "errorCodes": [
                    "pie-not-running",
                    "pie-instance-not-found",
                    "pie-instance-stale",
                    "pie-instance-ambiguous",
                    "pie-world-stale",
                    "pie-actor-not-found",
                    "pie-actor-ambiguous",
                    "pie-actor-stale",
                    "pie-actor-scan-truncated",
                    "pie-context-scan-truncated",
                    "pie-invalid-parameters",
                ],
            },
            "pieScalarInspection": {
                "available": pie_visible,
                "tool": "ue_pie" if pie_visible else "",
                "action": "scalars" if pie_visible else "",
                "bridgeMethod": "editor.getPieScalars" if pie_visible else "",
                "readOnly": True,
                "requiresDatabase": False,
                "source": "pie-live",
                "maxProperties": 8,
                "maxPropertyNameChars": 64,
                "defaultStringChars": 256,
                "maxStringChars": 512,
                "supportedTypes": [
                    "bool",
                    "int32",
                    "int64",
                    "uint32",
                    "uint8",
                    "float32",
                    "float64",
                    "name",
                    "string",
                    "enum",
                ],
                "rejects": [
                    "dotted-paths",
                    "arrays",
                    "maps",
                    "sets",
                    "structs",
                    "text",
                    "object-references",
                    "methods",
                    "native-private",
                    "deprecated",
                    "not-edit-or-blueprint-visible",
                ],
                "identityPolicy": "exact-pie-instance-and-single-actor-identity",
                "componentPolicy": "at-most-one-owned-component-path-or-name-with-optional-class-check",
                "perPropertyStatus": ["ok", "unknown", "not-exposed", "unsupported-type"],
                "propertyProvenance": {
                    "onlyForResolvedProperties": True,
                    "fields": [
                        "declaringClassPath",
                        "declaringClassName",
                        "declaringClassKind",
                        "declaringClassPathTruncated",
                        "declaringBlueprintPath",
                        "declaringBlueprintPathTruncated",
                    ],
                    "kinds": ["native", "blueprint", "unknown"],
                    "source": "UE reflection: FProperty::GetOwnerClass()",
                    "policy": (
                        "reflected declaring owner class only; no filesystem path, no source-file "
                        "guessing, no raw object address; blueprint asset path only when "
                        "UClass::ClassGeneratedBy is a UBlueprint"
                    ),
                    "maxClassPathChars": 512,
                },
                "errorCodes": [
                    "pie-component-not-found",
                    "pie-component-ambiguous",
                    "pie-component-stale",
                ],
            },
            "authorizedSave": {
                "available": bool(live_editor_enabled and write_tools_enabled),
                "tool": "ue_blueprint_edit" if write_tools_enabled else "",
                "action": "save" if write_tools_enabled else "",
                "commitEnabled": bool(live_editor_enabled and commit_enabled),
                "modes": ["Preview", "Commit"],
                "singleExactLoadedAssetOnly": True,
                "dirtyPackageRequired": True,
                "mapsSupported": False,
                "policyRequired": True,
                "revisionRequired": True,
                "oneTimeReceiptRequired": True,
                "exactConfirmationRequired": True,
                "backupBeforeSave": True,
                "verificationModes": ["resident", "checkpoint", "immediate"],
                "defaultVerificationMode": "resident",
                "residentSaveStartsUnrealProcess": False,
                "independentVerification": True,
                "independentVerificationRequiresExplicitMode": True,
                "saveAllSupported": False,
            },
            "graphSelection": {
                "available": live_editor_enabled,
                "tool": "ue_get_blueprint_graph_selection" if live_editor_enabled else "",
                "scope": "ordinary-blueprint-editor",
                "materialEditorSupported": False,
                "niagaraEditorSupported": False,
                "controlRigEditorSupported": False,
                "editingSupported": False,
                "maxSelectedNodes": 100,
            },
            "graphLayoutPreflight": {
                "available": live_editor_enabled,
                "tool": "ue_get_blueprint_graph_layout_preflight" if live_editor_enabled else "",
                "bridgeMethod": "editor.getBlueprintGraphLayoutPreflight" if live_editor_enabled else "",
                "readOnly": True,
                "selectionPolicy": "most-recently-active-blueprint-editor",
                "scope": "focused-graph-tab",
                "opensOrFocusesAssets": False,
                "writesBlueprint": False,
                "savesPackages": False,
                "maxReturnedNodes": 512,
                "truncationReported": True,
                "writeToolRegistered": False,
                "storage": "live-editor-memory",
            },
            "graphLayoutPreview": {
                "available": live_editor_enabled,
                "tool": "ue_preview_blueprint_graph_layout" if live_editor_enabled else "",
                "bridgeMethods": [
                    "editor.getBlueprintGraphLayoutPreflight",
                    "editor.getFocusedBlueprintGraphContext",
                ]
                if live_editor_enabled
                else [],
                "readOnly": True,
                "selectionPolicy": "most-recently-active-blueprint-editor",
                "scope": "focused-graph-tab",
                "modes": ["full", "selection", "incremental"],
                "canonicalAlgorithm": "python-p0-layout",
                "opensOrFocusesAssets": False,
                "writesBlueprint": False,
                "savesPackages": False,
                "requiresCleanPackage": True,
                "requiresPieStopped": True,
                "completeGraphOnly": True,
                "maxContextBytes": 716800,
                "sameProcessEvidenceOnly": True,
                "acceptanceEligible": False,
            },
            "p7TestOnlyGraphLayoutApply": {
                "available": bool(live_editor_enabled and p7_test_only_graph_layout_apply),
                "registered": bool(live_editor_enabled and p7_test_only_graph_layout_apply),
                "tool": APPLY_TOOL_NAME if live_editor_enabled and p7_test_only_graph_layout_apply else "",
                "bridgeMethod": "editor.applyBlueprintGraphLayoutTestOnly"
                if live_editor_enabled and p7_test_only_graph_layout_apply
                else "",
                "readOnly": False,
                "destructive": True,
                "testOnly": True,
                "fixedProject": str(FIXED_PROJECT_PATH),
                "fixedAsset": FIXED_ASSET_PATH,
                "publicGeneralWrite": False,
                "acceptsProjectParameter": False,
                "acceptsAssetPathParameter": False,
                "acceptsSaveParameter": False,
                "acceptsCompileParameter": False,
                "explicitConfirmation": True,
                "undoRedoVerifiedInCall": True,
                "autoSave": False,
                "requiresExplicitSeparateSave": True,
            },
            "p8TestOnlyGraphLayoutApply": {
                "available": bool(live_editor_enabled and p8_test_only_graph_layout_apply),
                "registered": bool(live_editor_enabled and p8_test_only_graph_layout_apply),
                "tool": P8_APPLY_TOOL_NAME if live_editor_enabled and p8_test_only_graph_layout_apply else "",
                "bridgeMethod": "editor.applyBlueprintGraphLayoutP8TestOnly"
                if live_editor_enabled and p8_test_only_graph_layout_apply
                else "",
                "readOnly": False,
                "destructive": True,
                "testOnly": True,
                "fixedProject": str(P8_FIXED_PROJECT_PATH),
                "fixedAsset": P8_FIXED_ASSET_PATH,
                "publicGeneralWrite": False,
                "acceptsProjectParameter": False,
                "acceptsAssetPathParameter": False,
                "acceptsSaveParameter": False,
                "acceptsCompileParameter": False,
                "explicitConfirmation": True,
                "undoRedoVerifiedInCall": True,
                "autoSave": False,
                "requiresExplicitSeparateSave": True,
            },
            "experimentalGraphLayoutApply": {
                "available": bool(experimental_registered and experimental_plugin_opt_in),
                "registered": experimental_registered,
                "pluginCapabilityObserved": experimental_plugin_opt_in,
                "applyTool": EXPERIMENTAL_APPLY_TOOL_NAME if experimental_registered else "",
                "saveTool": EXPERIMENTAL_SAVE_TOOL_NAME if experimental_registered else "",
                "bridgeMethods": [
                    "editor.applyBlueprintGraphLayoutExperimental",
                    "editor.saveBlueprintGraphLayoutExperimental",
                ]
                if experimental_registered
                else [],
                "readOnly": False,
                "destructive": True,
                "experimental": True,
                "productionDefault": False,
                "productionEnabled": False,
                "productionApprovalRequired": False,
                "authorizationModel": (
                    "project-level experimental opt-in plus exact per-call confirmation; "
                    "this does not claim OwnerTrust/T10 production enablement"
                ),
                "explicitOptIn": {
                    "serverFlag": "--enable-experimental-graph-layout-apply",
                    "projectConfig": "[UEAgentKit] ExperimentalGraphLayoutApply=True",
                    "requiresRunningEditorCapability": True,
                },
                "sourcePreviewTool": "ue_preview_blueprint_graph_layout",
                "requiresCompletePreviewResult": True,
                "acceptsCallerBuiltRequest": False,
                "modes": ["full", "selection", "incremental"],
                "exactFocusedGraphOnly": True,
                "requiresCleanPackage": True,
                "requiresPieStopped": True,
                "requiresCurrentRevisionAndFingerprint": True,
                "saveRequiresPostApplyGraphFingerprint": True,
                "explicitApplyConfirmation": "APPLY EXPERIMENTAL LAYOUT <planId>",
                "explicitSaveConfirmation": "SAVE EXPERIMENTAL LAYOUT <layoutHash>",
                "undoRedoVerifiedInCall": True,
                "singleTransaction": True,
                "autoSave": False,
                "requiresExplicitSeparateSave": True,
                "saveReadback": "asset-sha256+live-layout-hash+package-revision",
                "independentReloadVerified": False,
                "maxRequestBytes": 61440,
            },
            "experimentalAtomicPatch": {
                "available": bool(atomic_patch_registered and atomic_patch_plugin_opt_in),
                "registered": atomic_patch_registered,
                "pluginCapabilityObserved": atomic_patch_plugin_opt_in,
                "previewTool": EXPERIMENTAL_PATCH_PREVIEW_TOOL_NAME if atomic_patch_registered else "",
                "applyTool": EXPERIMENTAL_PATCH_APPLY_TOOL_NAME if atomic_patch_registered else "",
                "saveTool": EXPERIMENTAL_PATCH_SAVE_TOOL_NAME if atomic_patch_registered else "",
                "bridgeMethods": [
                    "editor.previewBlueprintPatchExperimental",
                    "editor.applyBlueprintPatchExperimental",
                    "editor.saveBlueprintPatchExperimental",
                ]
                if atomic_patch_registered
                else [],
                "readOnlyPreview": True,
                "destructiveApply": True,
                "experimental": True,
                "productionDefault": False,
                "productionEnabled": False,
                "productionApprovalRequired": False,
                "authorizationModel": (
                    "project-level experimental opt-in plus one exact per-patch "
                    "confirmation; every operation in the patch is applied inside one "
                    "Editor transaction and any failure rolls the whole patch back"
                ),
                "explicitOptIn": {
                    "serverFlag": "--enable-experimental-graphpatch-edit",
                    "projectConfig": "[UEAgentKit] ExperimentalGraphPatchEdit=True",
                    "requiresRunningEditorCapability": True,
                },
                "requiresCompletePreviewResult": True,
                "acceptsCallerBuiltRequest": False,
                "migratedKinds": [
                    "setPinDefault",
                    "createVariable",
                    "createNode",
                    "connect",
                    "disconnect",
                    "rewirePin",
                    "removeNode",
                ],
                "reservedKinds": [],
                "rejectsUnknownKinds": True,
                "maxOperations": 16,
                "refusesDuplicateOperationIds": True,
                "refusesDuplicateTargets": True,
                "perOperationResults": True,
                "perOperationResultsOnFailure": True,
                "rollsBackEveryAppliedOperationOnFailure": True,
                "writeOccurredFalseOnFailure": True,
                "requiresCleanPackage": True,
                "requiresPieStopped": True,
                "exactFocusedGraphOnly": True,
                "bindsPlanIdToLiveBeforeValuesAndFingerprints": True,
                "explicitApplyConfirmation": "SET EXPERIMENTAL BLUEPRINT PATCH <planId>",
                "explicitSaveConfirmation": "SAVE EXPERIMENTAL BLUEPRINT PATCH <planId>",
                "saveRequiresPostApplyFingerprintAndCounts": True,
                "undoRedoVerifiedInCall": True,
                "singleTransaction": True,
                "autoSave": False,
                "compiled": False,
                "requiresExplicitSeparateSave": True,
                "maxRequestBytes": 61440,
            },
            "editorContext": {
                "available": live_editor_enabled,
                "tool": "ue_get_editor_context" if live_editor_enabled else "",
                "readOnly": True,
                "singleRequestAggregation": True,
                "truncatedSectionsReported": True,
                "stageTimingsReported": True,
                "durationMsReported": True,
                "suggestedNextActions": True,
            },
            "animationScaleAudit": {
                "available": live_editor_enabled,
                "startTool": "ue_start_animation_scale_audit" if live_editor_enabled else "",
                "statusTool": "ue_get_animation_scale_audit" if live_editor_enabled else "",
                "cancelTool": "ue_cancel_animation_scale_audit" if live_editor_enabled else "",
                "reportTool": "ue_export_animation_scale_audit_report" if live_editor_enabled else "",
                "sourceTool": "ue_diagnose_animation_scale" if live_editor_enabled else "",
                "readOnlyAssets": True,
                "reportFormat": "json",
                "reportWorkRootBound": True,
                "reportArbitraryPathArguments": False,
                "explicitLoadIfNeeded": True,
                "candidateSources": ["explicit-list", "immutable-index-path-prefix"],
                "indexCandidateClass": "/Script/Engine.AnimSequence",
                "detailClassificationFilters": [
                    "normal",
                    "scale-too-small",
                    "scale-too-large",
                    "root-lock-candidate",
                    "root-track-candidate",
                    "root-motion-review",
                    "additive-requires-base-pose",
                    "unsupported-composite",
                    "load-failed",
                ],
                "detailSortOrders": ["processed-order", "asset-path", "classification"],
                "maxAssets": 1000,
                "maxBatchSize": 8,
                "maxPageSize": 50,
                "pollAdvancesOneBatch": True,
                "savesPackages": False,
            },
            "retargetPostprocess": {
                "available": bool(live_editor_enabled and write_tools_enabled),
                "startTool": "ue_animation_retarget"
                if live_editor_enabled and write_tools_enabled
                else "",
                "statusTool": "ue_animation_retarget"
                if live_editor_enabled and write_tools_enabled
                else "",
                "planTool": "ue_animation_retarget"
                if live_editor_enabled and write_tools_enabled
                else "",
                "reopenTool": "ue_animation_retarget"
                if live_editor_enabled and write_tools_enabled
                else "",
                "actions": {
                    "start": "start_postprocess",
                    "status": "get_postprocess",
                    "plan": "plan_postprocess",
                    "reopen": "reopen_postprocess",
                    "refreshIndex": "refresh_postprocess_index",
                }
                if live_editor_enabled and write_tools_enabled
                else {},
                "source": "exact-completed-retarget-batch-outputs",
                "acceptedRetargetStates": ["completed", "saved"],
                "animSequenceAuditTool": "ue_diagnose_animation_scale",
                "assetWrites": False,
                "workRootPlanOnly": True,
                "autoApplyAllowed": False,
                "requiresUserReview": True,
                "scaleFixCandidateClassifications": ["root-lock-candidate", "root-track-candidate"],
                "referenceOutputTypes": ["BlendSpace", "AimOffset", "AnimMontage"],
                "referenceAssetMutationImplemented": False,
                "requiresRetargetOutputIndexRefreshBeforeP2Plan": True,
                "indexRefreshTool": "ue_animation_retarget"
                if live_editor_enabled and write_tools_enabled
                else "",
                "indexRefreshModes": ["Preview", "Apply"],
                "indexRefreshRequiresSavedAndVerified": True,
                "indexRefreshEligibleClassifications": ["root-lock-candidate", "root-track-candidate"],
                "indexRefreshAtomicPairedGeneration": True,
                "indexRefreshApplyRequiresRestart": True,
                "p2Workflow": "animation-scale-fix-batch",
            },
            "batchTasks": {
                "available": live_editor_enabled,
                "startTool": "ue_start_batch_task" if live_editor_enabled else "",
                "statusTool": "ue_get_batch_task" if live_editor_enabled else "",
                "cancelTool": "ue_cancel_batch_task" if live_editor_enabled else "",
                "concurrentTasks": 1,
                "operations": ["scanCurrentWorld"],
                "maxActors": 10000,
                "maxComponentsPerActor": 500,
                "maxDetailedActors": 200,
                "maxActorClassesReported": 50,
                "timeoutSecondsMax": 300,
                "frameStepped": True,
                "cancellable": True,
                "worldInvalidationDetected": True,
                "loadsAssets": False,
                "savesPackages": False,
                "modifiesSelection": False,
                "perActorMcpCalls": False,
            },
            "liveWriteChangeSets": {
                "available": bool(live_editor_enabled and write_tools_enabled),
                "createTool": "ue_change_set" if live_editor_enabled and write_tools_enabled else "",
                "getTool": "ue_change_set" if live_editor_enabled and write_tools_enabled else "",
                "actions": {
                    "create": "create",
                    "get": "get",
                    "saveCheckpoint": "save_checkpoint",
                    "verifyCheckpoint": "verify_checkpoint",
                }
                if live_editor_enabled and write_tools_enabled
                else {},
                "maxChangeSets": 50,
                "maxReceiptsPerChangeSet": 100,
                "journaled": True,
                "workRootBound": True,
                "bindableTools": [
                    "ue_asset_property",
                    "ue_blueprint_edit",
                    "ue_live_write",
                ],
            },
        },
        "projectMemory": {
            "configured": memory_enabled,
            "persistent": memory_enabled,
            "fixedProject": memory_enabled,
            "fixedDatabase": memory_enabled,
            "projectKey": memory_service.project_key if memory_service is not None else "",
            "schemaVersion": memory_status.schema_version if memory_status is not None else None,
            "recordCount": memory_status.record_count if memory_status is not None else 0,
            "nodeCount": memory_status.node_count if memory_status is not None else 0,
            "activeWorkCount": memory_status.active_work_count if memory_status is not None else 0,
            "l0EventCount": memory_status.l0_event_count if memory_status is not None else 0,
            "pendingL0EventCount": (memory_status.pending_l0_event_count if memory_status is not None else 0),
            "evidenceChainCount": (memory_status.evidence_chain_count if memory_status is not None else 0),
            "tools": _selection_visible_names(MEMORY_TOOL_NAMES, tool_selection) if memory_enabled else [],
            "recordTypes": [
                "projectFact",
                "projectRule",
                "decisionRecord",
                "knownIssue",
                "taskRecord",
                "runtimeEvidence",
            ],
            "sourceKinds": ["user-confirmed", "tool-observed", "model-inferred"],
            "statuses": ["valid", "stale", "conflicted", "superseded", "unverified"],
            "knowledgeNodeTypes": [
                "project",
                "system",
                "feature",
                "component",
                "entity",
                "implementation",
            ],
            "activeWorkStatuses": ["planned", "in_progress", "blocked", "done", "cancelled"],
            "progressiveContextLevels": [0, 1, 2, 3, 4],
            "contextTokenEstimateRule": "approximately 4 chars per token",
            "revisionAware": True,
            "workflowEvidenceHandoff": memory_handoff,
            "workflowEvidenceSourceTools": (
                ['ue_patch(action="verify")', 'ue_patch(action="rollback")']
                if memory_handoff
                else []
            ),
            "workflowEvidenceTargetTool": ("ue_memory_write" if memory_handoff else ""),
            "workflowEvidenceTargetAction": ("record_task" if memory_handoff else ""),
            "workflowEvidenceArgumentsPath": (
                "memoryTaskEvidence.arguments" if memory_handoff else ""
            ),
            "vectorDatabase": False,
            "arbitraryDatabaseArguments": False,
            "arbitraryProjectArguments": False,
        },
        "animationScaleFixBatch": {
            "available": write_tools_enabled,
            "planningOnly": False,
            "planTool": "ue_animation_scale_fix" if write_tools_enabled else "",
            "getTool": "ue_animation_scale_fix" if write_tools_enabled else "",
            "applyTool": "ue_animation_scale_fix" if write_tools_enabled else "",
            "saveTool": "ue_animation_scale_fix" if write_tools_enabled else "",
            "verifyTool": "ue_animation_scale_fix" if write_tools_enabled else "",
            "indexRefreshTool": "ue_animation_scale_fix" if write_tools_enabled else "",
            "rollbackTool": "ue_animation_scale_fix" if write_tools_enabled else "",
            "undoTool": "ue_animation_scale_fix" if write_tools_enabled else "",
            "actions": {
                "plan": "plan_batch",
                "get": "get",
                "apply": "apply",
                "save": "save",
                "verify": "verify",
                "refreshIndex": "refresh_index",
                "rollback": "rollback",
                "undo": "undo",
            }
            if write_tools_enabled
            else {},
            "sourceReportTool": "ue_export_animation_scale_audit_report",
            "maxAssets": MAX_BATCH_SCALE_FIX_ASSETS,
            "maxSessionPlans": MAX_BATCH_SCALE_FIX_PLANS,
            "maxLiveStep": MAX_BATCH_LIVE_STEP,
            "maxSaveStep": MAX_BATCH_SAVE_STEP,
            "maxVerifyStep": MAX_BATCH_VERIFY_STEP,
            "maxIndexRefreshStep": MAX_BATCH_INDEX_REFRESH_STEP,
            "maxRollbackStep": MAX_BATCH_ROLLBACK_STEP,
            "supportedClassifications": sorted(SUPPORTED_BATCH_CLASSIFICATIONS),
            "expectedFinalScaleDefault": "audit-root-skeleton-reference-component-scale",
            "explicitFinalScaleOverrides": True,
            "duplicateAssetsRejected": True,
            "unsupportedSelectedClassificationRejected": True,
            "childPlansUseSingleAssetPolicyAndRevisionValidation": True,
            "liveApplyAvailable": bool(write_tools_enabled and live_editor_enabled and commit_enabled),
            "saveAvailable": bool(write_tools_enabled and live_editor_enabled and commit_enabled),
            "verifyAvailable": bool(write_tools_enabled and live_editor_enabled and commit_enabled),
            "indexRefreshAvailable": bool(write_tools_enabled and live_editor_enabled and commit_enabled),
            "undoAvailable": bool(write_tools_enabled and live_editor_enabled and commit_enabled),
            "liveApplyConfirmation": "LIVE APPLY BATCH <batchPlanId>",
            "saveConfirmation": "SAVE BATCH <batchPlanId>",
            "indexRefreshConfirmation": "REFRESH BATCH <batchPlanId>",
            "undoConfirmation": "UNDO BATCH <batchPlanId>",
            "persistedRollbackAvailable": bool(write_tools_enabled and commit_enabled),
            "rollbackConfirmation": "ROLLBACK BATCH <batchPlanId>",
            "rollbackDryRunWritesDisk": False,
            "rollbackCommitRequiresEditorClosed": True,
            "indexRefreshPreviewMaxAssets": MAX_BATCH_INDEX_REFRESH_STEP,
            "indexRefreshAtomicPairedGeneration": True,
            "indexRefreshApplyRequiresRestart": True,
            "getAdvancesWrites": False,
            "changeSetBound": True,
        },
        "highLevelChanges": {
            "available": write_tools_enabled,
            "tools": HIGH_LEVEL_WRITE_TOOL_NAMES if write_tools_enabled else [],
            "modes": ["Plan", "DryRun"],
            "defaultMode": "Plan",
            "commitSupportedDirectly": False,
            "commitUsesApplyReceiptWorkflow": True,
        },
        "assetState": {
            "available": write_tools_enabled,
            "tool": "ue_patch" if write_tools_enabled else "",
            "action": "state" if write_tools_enabled else "",
            "sources": ["editor-memory", "disk-package", "revision-export", "sqlite"],
            "memoryOptional": True,
            "memoryRevisionAvailable": False,
            "memoryCleanIsRevisionProof": False,
            "persistentRevisionsUseSha256": True,
            "readOnly": True,
        },
        "snapshotRefresh": {
            "available": write_tools_enabled,
            "tool": "ue_patch" if write_tools_enabled else "",
            "action": "refresh_index" if write_tools_enabled else "",
            "modes": ["Preview", "Apply"],
            "singleExactAsset": True,
            "policyAuthorized": True,
            "pairedGeneration": True,
            "atomicPointerSwitch": True,
            "currentSessionFrozen": True,
            "restartRequiredAfterApply": True,
            "arbitraryPaths": False,
        },
        "taskContext": {
            "available": True,
            "tool": "ue_get_task_context",
            "schemaVersion": TASK_CONTEXT_SCHEMA_VERSION,
            "readOnly": True,
            "queryRequired": True,
            "maxAssets": MAX_TASK_CONTEXT_ASSETS,
            "sources": [
                "immutable-sqlite-index",
                "sqlite-revision-export-disk-sha256",
                "project-memory",
                "project-memory-active-work",
                "live-editor-memory",
                "change-set-journal",
            ],
            "sourceAvailability": {
                "index": True,
                "revisionFreshness": write_tools_enabled,
                "memory": memory_enabled,
                "liveEditor": live_editor_enabled,
                "changeSet": write_tools_enabled,
            },
            "unavailableSectionsDegrade": True,
            "risksAreDeterministicOnly": True,
            "modelInference": False,
            "autoRelevantAssetExpansion": True,
            "relevantAssets": {
                "available": True,
                "deterministic": True,
                "source": "immutable-sqlite-index",
                "maxAssets": MAX_TASK_CONTEXT_CANDIDATES,
                "maxSearchTerms": MAX_CANDIDATE_SEARCH_TERMS,
                "symbolSupplement": True,
                "codeProfileSupplement": True,
                "profiles": ["default-non-code", "code"],
                "targetPathKinds": [
                    "game-object-path",
                    "project-relative-indexed-path",
                ],
                "modelInference": False,
            },
            "crossSourceCorrelation": {
                "available": True,
                "deterministic": True,
                "modelInference": False,
                "readOnly": True,
                "persistent": False,
                "sources": [
                    "project-memory-active-work",
                    "change-set-journal",
                    "live-editor-memory",
                    "project-memory",
                ],
                "maxLinks": MAX_CORRELATION_LINKS,
                "changeSetExplicitOnly": True,
                "changeSetAutoDiscovery": False,
            },
            "outputBudgetBounded": True,
            "evidenceOnDemand": True,
        },
        "impactAnalysis": {
            "available": True,
            "tool": "ue_analyze_change_impact",
            "readOnly": True,
            "deterministic": True,
            "modelInference": False,
            "direction": "consumer-to-target",
            "method": "reverse-reference-bfs-exact-key",
            "source": "immutable-sqlite-index",
            "maxTargets": MAX_IMPACT_TARGETS,
            "maxDepth": MAX_IMPACT_DEPTH,
            "defaultDepth": 2,
            "supportsIndirect": True,
            "supportsValidationTargets": True,
            "supportsRuntimeSensitivityClassification": False,
            "runtimeSensitivityState": "not-proven-with-current-evidence",
            "maxConsumers": MAX_IMPACT_CONSUMERS,
            "maxEdges": MAX_IMPACT_EDGES,
            "maxPaths": MAX_IMPACT_PATHS,
            "subjectKinds": list(SUPPORTED_SUBJECT_KINDS),
            "unsupportedSubjectKinds": list(UNSUPPORTED_SUBJECT_KINDS),
            "highFanoutThreshold": 15,
        },
        "semanticDiff": {
            "available": True,
            "workflowEvidenceAvailable": write_tools_enabled,
            "tool": "ue_analyze_semantic_diff",
            "schemaVersion": SEMANTIC_DIFF_SCHEMA_VERSION,
            "readOnly": True,
            "deterministic": True,
            "modelInference": False,
            "changeSetExplicitOnly": True,
            "changeSetAutoDiscovery": False,
            "stages": ["auto", "live", "persisted", "verified"],
            "verifiedStageIsTrustVerdict": False,
            "domains": {
                "blueprintNarrowWrite": ["property", "component", "pin-default"],
                "dataAssetProperty": ["scalar", "object-class-ref", "soft-ref", "struct", "array", "set", "map"],
                "dataTable": ["cell", "row-fields", "row-add", "row-remove", "row-rename"],
                "materialInstance": ["scalar", "vector", "texture", "static-switch"],
            },
            "maxAssets": MAX_SEMANTIC_DIFF_ASSETS,
            "maxChanges": MAX_SEMANTIC_DIFF_CHANGES,
            "maxUnchangedCriticalFields": MAX_SEMANTIC_DIFF_UNCHANGED,
            "maxAnalysisGaps": MAX_SEMANTIC_DIFF_GAPS,
        },
        "verificationTrust": {
            "available": True,
            "workflowEvidenceAvailable": write_tools_enabled,
            "schemaVersion": VERIFICATION_TRUST_SCHEMA_VERSION,
            "ruleVersion": VERIFICATION_RULE_VERSION,
            "readOnly": True,
            "deterministic": True,
            "modelInference": False,
            "changeSetExplicitOnly": True,
            "changeSetAutoDiscovery": False,
            "planTool": "ue_build_verification_plan",
            "verdictTool": "ue_evaluate_trust_verdict",
            "verdictStates": list(TRUST_VERDICT_STATES),
            "assertionStatuses": list(ASSERTION_STATUSES),
            "assertionRequirements": list(ASSERTION_REQUIREMENTS),
            "assertionFamilies": list(ASSERTION_FAMILIES),
            "autoExecutesValidation": False,
            "autoExecutesCompile": False,
            "autoExecutesAutomation": False,
            "autoExecutesSaveOrVerify": False,
            "verifiedMeansUniversalCorrectness": False,
            "evidenceCapture": {
                **verification_evidence_status,
                "available": bool(write_tools_enabled and live_editor_enabled),
                "restartBehavior": "session-local-evidence-cleared-rerun-registered-tools",
            },
            "indexRefreshTiming": "after-scoped-trust-verdict",
            "maxAssets": MAX_VERIFICATION_ASSETS,
            "maxAssertions": MAX_VERIFICATION_ASSERTIONS,
            "maxEvidenceRefs": MAX_VERIFICATION_EVIDENCE_REFS,
            "maxAutomationTests": MAX_REQUIRED_AUTOMATION_TESTS,
            "maxExtraValidationAssets": MAX_EXTRA_VALIDATION_ASSETS,
            "maxImpactDepth": 2,
        },
        "limits": {
            "searchResults": MAX_MCP_SEARCH_LIMIT,
            "assetSymbols": MAX_MCP_SYMBOL_LIMIT,
            "assetReferences": MAX_MCP_REFERENCE_LIMIT,
            "assetGraphs": MAX_MCP_GRAPH_LIMIT,
            "assetNodes": MAX_MCP_NODE_LIMIT,
            "referenceTraversalDepth": 3,
            "outputTokenBudgetMinimum": MIN_OUTPUT_TOKEN_BUDGET,
            "outputTokenBudgetDefault": DEFAULT_OUTPUT_TOKEN_BUDGET,
            "outputTokenBudgetMaximum": MAX_OUTPUT_TOKEN_BUDGET,
            "singleAssetPerPatch": 1,
            "singleOperationPerAsset": 1,
            "liveSelectionItems": 200,
            "liveOpenAssets": 200,
            "liveDirtyPackages": 200,
            "liveLogEntries": 100,
            "liveLogBufferEntries": 4096,
            "liveLogEntryCharacters": 1024,
            "liveCompileBlueprintStates": 100,
            "liveBlueprintSelectedNodes": 100,
            "liveAssetPathLength": 512,
            "liveBatchConcurrentTasks": 1,
            "liveAnimationScaleAuditMaxAssets": 1000,
            "liveAnimationScaleAuditMaxBatchSize": 8,
            "liveAnimationScaleAuditMaxPageSize": 50,
            "liveBatchMaxActors": 10000,
            "liveBatchMaxComponentsPerActor": 500,
            "liveBatchMaxDetailedActors": 200,
            "liveBatchMaxActorClasses": 50,
            "liveBatchTimeoutSecondsMax": 300,
            "liveChangeSets": 50,
            "liveChangeSetMaxReceipts": 100,
            "memorySearchResults": 100,
            "taskContextMaxAssets": MAX_TASK_CONTEXT_ASSETS,
            "impactTargets": MAX_IMPACT_TARGETS,
            "impactDepth": MAX_IMPACT_DEPTH,
            "impactConsumers": MAX_IMPACT_CONSUMERS,
            "impactEdges": MAX_IMPACT_EDGES,
            "impactPaths": MAX_IMPACT_PATHS,
            "semanticDiffAssets": MAX_SEMANTIC_DIFF_ASSETS,
            "semanticDiffChanges": MAX_SEMANTIC_DIFF_CHANGES,
            "semanticDiffUnchangedCriticalFields": MAX_SEMANTIC_DIFF_UNCHANGED,
            "semanticDiffAnalysisGaps": MAX_SEMANTIC_DIFF_GAPS,
            "verificationAssets": MAX_VERIFICATION_ASSETS,
            "verificationAssertions": MAX_VERIFICATION_ASSERTIONS,
            "verificationEvidenceRefs": MAX_VERIFICATION_EVIDENCE_REFS,
            "verificationAutomationTests": MAX_REQUIRED_AUTOMATION_TESTS,
            "verificationExtraValidationAssets": MAX_EXTRA_VALIDATION_ASSETS,
        },
        "responseContract": {
            "schemaVersion": "1.0",
            "errorFields": ["code", "message", "retryable", "details", "suggestedAction"],
            "pagination": {
                "offsetCompatible": True,
                "continuationTokens": True,
                "continuationTokensOpaque": True,
                "continuationTokensSessionLocal": True,
                "continuationTokensBoundToIndexSnapshot": True,
            },
            "assetSections": ["identity", "summary", "metadata", "symbols", "references", "graphs", "nodes"],
            "outputTokenBudget": True,
            "liveSource": "live-editor-memory",
            "diagnostics": {
                "fields": ["diagnosticId", "reportId", "stage", "exitCode", "stdoutTail", "stderrTail"],
                "localPathsRedacted": True,
                "reportPathsExposed": False,
            },
        },
        "freshness": {
            "available": write_tools_enabled,
            "sources": ["sqlite", "revision-export", "disk-package"] if write_tools_enabled else ["sqlite"],
            "states": ["fresh", "stale", "partial", "unavailable", "unknown"],
            "indexSnapshotStates": ["fresh", "stale", "unknown"],
            "indexSnapshotFields": [
                "indexSnapshotState",
                "exportSnapshotState",
                "indexSnapshotReasons",
                "lastExportUtc",
                "databasePath",
                "manifestMatches",
            ],
            "planRequiresFreshIndex": write_tools_enabled,
            "commitMarksFixedSnapshotsStale": write_tools_enabled,
            "rollbackMayRestoreFreshState": write_tools_enabled,
            "singleAssetRefreshAvailable": write_tools_enabled,
            "pairedSnapshotGeneration": write_tools_enabled,
            "newSessionRequiredAfterRefresh": write_tools_enabled,
            "liveEditorMemorySeparate": live_editor_enabled,
        },
        "safety": {
            "fixedServerConfiguration": True,
            "fixedProjectMemoryConfiguration": memory_enabled,
            "arbitrarySql": False,
            "arbitraryShell": False,
            "arbitraryFilesystem": False,
            "arbitraryConsole": False,
            "arbitraryPython": False,
            "arbitraryUObject": False,
            "dryRunRequiredForCommit": True,
            "oneTimeReceiptRequired": True,
            "explicitConfirmationRequired": True,
            "unboundedSaveAll": False,
        },
        "session": {
            "plansPersistent": False,
            "receiptsPersistent": False,
            "liveEditorConnectionPersistent": False,
            "workflowSnapshotFrozen": write_tools_enabled,
            "refreshInvalidatesWorkflowRecords": write_tools_enabled,
            "projectMemoryPersistent": memory_enabled,
        },
    }


def _project_status_response(
    index_service: IndexQueryService,
    workflow_service: PatchWorkflowService | None,
    live_editor_service: LiveEditorBridgeService | None,
    memory_service: ProjectMemoryService | None,
) -> dict[str, Any]:
    index_status = index_service.check()
    index_metadata = index_status.get("indexMetadata", {})
    write_tools_enabled = workflow_service is not None
    commit_enabled = bool(workflow_service and workflow_service.config.commit_enabled)
    workflow_status = workflow_service.status() if workflow_service is not None else None
    freshness_reader = getattr(workflow_service, "freshness_status", None) if workflow_service is not None else None
    freshness_status = (
        freshness_reader()
        if callable(freshness_reader)
        else {
            "state": "unknown",
            "indexFresh": None,
            "indexStale": None,
            "reason": "Revision Export and disk Package comparison is unavailable in this server mode.",
        }
    )
    snapshot = apply_editor_freshness(
        dict(index_status.get("indexSnapshot", {})),
        freshness_status,
    )
    index_status["indexSnapshot"] = snapshot
    index_metadata = dict(index_metadata)
    index_metadata.update(
        {
            "indexSnapshotState": snapshot.get("state", "unknown"),
            "indexSnapshotReasons": snapshot.get("reasons", []),
            "exportSnapshotState": snapshot.get("exportSnapshotState", "unknown"),
            "editorStateCompared": snapshot.get("editorStateCompared", False),
            "lastExportUtc": snapshot.get("lastExportUtc", ""),
            "databasePath": snapshot.get("databasePath", ""),
            "lastDatabasePath": snapshot.get("lastDatabasePath", ""),
            "databasePathMatches": snapshot.get("databasePathMatches"),
            "manifestMatches": snapshot.get("manifestMatches"),
        }
    )
    live_editor_status = (
        live_editor_service.status()
        if live_editor_service is not None
        else {
            "configured": False,
            "state": "unavailable",
            "reasonCode": "live-editor-disabled",
            "reason": "Live Editor Bridge is not enabled for this MCP Server.",
            "retryable": False,
        }
    )
    project_key = str(index_status.get("projectKey", ""))
    if workflow_status:
        project_name = str(workflow_status.get("projectName", project_key))
    elif live_editor_service is not None:
        project_name = live_editor_service.config.project_name
    else:
        project_name = project_key
    memory_status = memory_service.status() if memory_service is not None else None
    return {
        "schemaVersion": "1.0",
        "tool": "ue_get_project_status",
        "ok": True,
        "readOnly": True,
        "serverVersion": __version__,
        "serverMode": _server_mode(
            write_tools_enabled,
            commit_enabled,
            memory_service is not None,
        ),
        "project": {
            "projectKey": project_key,
            "projectName": project_name,
            "fixedProject": (write_tools_enabled or live_editor_service is not None or memory_service is not None),
        },
        "engine": _read_engine_status(workflow_service),
        "indexSnapshot": snapshot,
        "database": {
            "configured": True,
            "state": "available",
            "schemaVersion": index_status.get("databaseSchemaVersion"),
            "immutable": bool(index_metadata.get("immutable")),
            "quiescent": bool(index_metadata.get("quiescent")),
            "lastIndexedAtUtc": index_metadata.get("lastIndexedAtUtc", ""),
            "lastExportUtc": index_metadata.get("lastExportUtc", ""),
            "databasePath": index_metadata.get("databasePath", ""),
            "lastDatabasePath": index_metadata.get("lastDatabasePath", ""),
            "databasePathMatches": index_metadata.get("databasePathMatches"),
            "indexSnapshotState": index_metadata.get("indexSnapshotState", "unknown"),
            "indexSnapshotReasons": index_metadata.get("indexSnapshotReasons", []),
            "exportSnapshotState": index_metadata.get("exportSnapshotState", "unknown"),
            "editorStateCompared": index_metadata.get("editorStateCompared", False),
            "manifestMatches": index_metadata.get("manifestMatches"),
            "manifestSchemaVersion": index_metadata.get("manifestSchemaVersion", ""),
            "exporterVersion": index_metadata.get("exporterVersion", ""),
            "profile": index_metadata.get("profile", ""),
            "stats": index_status.get("stats", {}),
        },
        "codeKnowledge": index_status.get(
            "codeKnowledge",
            {
                "available": False,
                "profile": "code",
                "assetClass": "CppSourceFile",
                "assets": 0,
                "types": 0,
                "functions": 0,
                "properties": 0,
                "references": {"include": 0, "inherits": 0, "implements": 0},
                "lastCodeIndexedAtUtc": "",
                "reflection": {
                    "imported": False,
                    "lastIndexedAtUtc": "",
                    "project": "",
                    "schemaVersion": "",
                    "exporterVersion": "",
                    "matchedTypes": 0,
                    "unmatchedTypes": 0,
                },
            },
        ),
        "projectMemory": {
            "configured": memory_status is not None,
            "state": "available" if memory_status is not None else "unavailable",
            "projectKey": memory_status.project_key if memory_status is not None else "",
            "schemaVersion": memory_status.schema_version if memory_status is not None else None,
            "recordCount": memory_status.record_count if memory_status is not None else 0,
            "nodeCount": memory_status.node_count if memory_status is not None else 0,
            "activeWorkCount": memory_status.active_work_count if memory_status is not None else 0,
            "l0EventCount": memory_status.l0_event_count if memory_status is not None else 0,
            "pendingL0EventCount": (memory_status.pending_l0_event_count if memory_status is not None else 0),
            "evidenceChainCount": (memory_status.evidence_chain_count if memory_status is not None else 0),
            "countsByType": memory_status.counts_by_type if memory_status is not None else {},
            "countsByStatus": memory_status.counts_by_status if memory_status is not None else {},
        },
        "revisionExport": {
            "configured": write_tools_enabled,
            "state": "available" if write_tools_enabled else "unavailable",
        },
        "workflow": workflow_status
        or {
            "available": False,
            "writeToolsEnabled": False,
            "commitToolsEnabled": False,
        },
        "freshness": freshness_status,
        "liveEditor": live_editor_status,
        "taskContext": {
            "available": True,
            "tool": "ue_get_task_context",
            "revisionFreshness": write_tools_enabled,
            "memory": memory_service is not None,
            "liveEditor": live_editor_service is not None,
            "changeSet": write_tools_enabled,
            "relevantAssets": {
                "maxAssets": MAX_TASK_CONTEXT_CANDIDATES,
                "deterministic": True,
                "codeProfileSupplement": True,
                "targetPathKinds": [
                    "game-object-path",
                    "project-relative-indexed-path",
                ],
            },
            "crossSourceCorrelation": {
                "available": True,
                "maxLinks": MAX_CORRELATION_LINKS,
                "changeSetExplicitOnly": True,
            },
        },
        "impactAnalysis": {
            "available": True,
            "tool": "ue_analyze_change_impact",
            "readOnly": True,
            "deterministic": True,
            "modelInference": False,
            "method": "reverse-reference-bfs-exact-key",
            "maxTargets": MAX_IMPACT_TARGETS,
            "maxDepth": MAX_IMPACT_DEPTH,
            "defaultDepth": 2,
            "maxConsumers": MAX_IMPACT_CONSUMERS,
            "maxEdges": MAX_IMPACT_EDGES,
            "maxPaths": MAX_IMPACT_PATHS,
            "supportsIndirect": True,
            "supportsValidationTargets": True,
            "supportsRuntimeSensitivityClassification": False,
            "runtimeSensitivityState": "not-proven-with-current-evidence",
        },
        "semanticDiff": {
            "available": True,
            "workflowEvidenceAvailable": write_tools_enabled,
            "tool": "ue_analyze_semantic_diff",
            "schemaVersion": SEMANTIC_DIFF_SCHEMA_VERSION,
            "readOnly": True,
            "deterministic": True,
            "modelInference": False,
            "changeSetExplicitOnly": True,
            "changeSetAutoDiscovery": False,
            "stages": ["auto", "live", "persisted", "verified"],
        },
        "verificationTrust": {
            "available": True,
            "workflowEvidenceAvailable": write_tools_enabled,
            "schemaVersion": VERIFICATION_TRUST_SCHEMA_VERSION,
            "ruleVersion": VERIFICATION_RULE_VERSION,
            "planTool": "ue_build_verification_plan",
            "verdictTool": "ue_evaluate_trust_verdict",
            "readOnly": True,
            "deterministic": True,
            "modelInference": False,
            "changeSetExplicitOnly": True,
            "changeSetAutoDiscovery": False,
            "autoExecutesLiveActions": False,
            "verifiedMeansUniversalCorrectness": False,
            "evidenceCapture": (
                workflow_service.verification_evidence_store.status()
                if workflow_service is not None
                else {
                    "persistent": False,
                    "arbitraryIngest": False,
                    "projectBound": True,
                    "bounded": True,
                    "recordCount": 0,
                    "maxRecords": 256,
                    "capturedTools": [],
                }
            ),
        },
    }


_RETRYABLE_ERROR_CODES = {
    "index-not-quiescent",
    "filesystem-error",
    "database-error",
    "workflow-timeout",
    "dry-run-failed",
    "commit-failed",
    "verify-export-failed",
    "rollback-dry-run-failed",
    "rollback-commit-failed",
    "workflow-report-missing",
    "live-editor-unavailable",
    "live-editor-timeout",
    "live-editor-connection-closed",
    "live-editor-batch-task-busy",
    "live-editor-batch-task-failed",
}

# Transport failures that can happen *after* a mutating request was written to the
# Editor Bridge socket.  For a destructive Tool the Editor may already have applied
# the change, so the outcome is indeterminate and an automatic retry can duplicate
# or mask a write.  Read-only and non-destructive Tools keep the plain retryable
# behaviour: repeating ue_open_asset / ue_validate_asset is harmless.
_INDETERMINATE_WRITE_ERROR_CODES = frozenset(
    {
        "live-editor-timeout",
        "live-editor-connection-closed",
    }
)

_INDETERMINATE_WRITE_SUGGESTION = (
    "Do not repeat this write. The Editor may have applied it before the transport failed: "
    'read the current asset state (ue_get_dirty_assets, ue_patch(action="state"), '
    'ue_live_write(action="verify_fast")) and undo or discard the transaction before retrying.'
)


def _is_destructive_tool(tool: str) -> bool:
    definition = TOOL_DEFINITIONS_BY_NAME.get(tool)
    return bool(definition is not None and definition.destructive)


def _suggested_action(code: str) -> str:
    exact = {
        "database-not-found": "Check the fixed --database configuration and rebuild the index if it was moved.",
        "index-not-quiescent": "Finish indexing, close every SQLite writer, then retry with a quiescent snapshot.",
        "invalid-arguments": "Correct the Tool arguments using the published input schema and retry.",
        "invalid-continuation-token": "Restart pagination from the first request and use a continuation Token returned by this server session.",
        "database-error": "Validate the immutable index and rebuild it if the database is damaged or incompatible.",
        "filesystem-error": "Check access to the fixed server resources, then retry.",
        "workflow-timeout": "Check the Unreal process state and retry after the fixed workflow is responsive.",
        "commit-disabled": "Restart the server with explicitly authorized Commit tools and a Commit-enabled Policy.",
        "index-stale": "Refresh the target asset export and immutable SQLite index, then create a new plan.",
        "index-freshness-unavailable": "Restore the fixed Revision Export or package file so all Revision sources can be compared.",
        "policy-rejected": "Review the fixed Project Write Policy authorization for this exact asset, operation, and target.",
        "revision-conflict": "Refresh the Revision Export and immutable SQLite index, then create a new plan from the current Revision.",
        "dirty-package": "Save or discard the Dirty package, rebuild the fixed Revision snapshot, and create a new plan.",
        "ue-process-crashed": "Inspect the sanitized diagnostic and Unreal log tail, fix the crash cause, then repeat from a new Plan.",
        "workflow-report-missing": "Inspect the diagnosticId and Unreal process output; repeat the workflow only after confirming why no report was created.",
        "workflow-report-invalid": "Inspect the reportId and diagnostic details; fix the producer or corrupted report before retrying.",
        "live-editor-unavailable": "Start the fixed Unreal Editor project with the UE Agent Kit plugin enabled, then retry.",
        "live-editor-timeout": "Check whether the fixed Unreal Editor is responsive, then retry the read-only request.",
        "live-editor-connection-closed": "Retry after the fixed Unreal Editor Bridge publishes a new active session descriptor.",
        "live-editor-version-mismatch": "Use matching UE Agent Kit plugin and MCP Server versions, then restart both sessions.",
        "live-editor-project-mismatch": "Start the exact project fixed at MCP Server startup; endpoint arguments cannot override it.",
        "live-editor-authentication-failed": "Restart the Editor and MCP Server so a new local authenticated session is negotiated.",
        "live-editor-capability-unavailable": "Use only the registered Live Editor capabilities reported by ue_get_capabilities.",
        "live-editor-invalid-parameters": "Use the bounded Live Editor Tool schema and an exact /Game Object Path where required.",
        "live-editor-batch-task-busy": "Poll the active Batch Task with ue_get_batch_task; only one task runs at a time.",
        "live-editor-batch-task-not-found": "Start a Batch Task with ue_start_batch_task and use its returned taskId for status or cancel.",
        "live-editor-batch-task-world-invalidated": "Restart the Batch Task after the World or session stabilized.",
        "live-editor-batch-task-timeout": "Restart the Batch Task with a larger timeoutSeconds or a smaller scan bound.",
        "live-editor-batch-task-failed": "Retry with a smaller bounded scan after reviewing the sanitized task error.",
        "change-set-invalid": 'Use the exact changeSetId returned by ue_change_set(action="create").',
        "change-set-not-found": 'Create a fresh Change Set with ue_change_set(action="create") and use its exact changeSetId.',
        "change-set-full": "Finish or revert the Change Set first; a Change Set holds at most 100 bound receipts.",
        "change-set-transaction-not-member": "Bind the live write to the Change Set at apply time before reverting, saving, or verifying it.",
        "snapshot-refresh-restart-required": "Restart the MCP server so the new paired snapshot generation becomes the frozen session snapshot.",
        "memory-project-mismatch": "Use the Project Memory service fixed to the active index Project Key.",
        "memory-record-project-mismatch": "Use a record ID that belongs to the fixed Project Memory project.",
        "memory-index-project-mismatch": "Validate against the index configured for the same fixed Project Key.",
        "memory-record-not-found": "Search the fixed Project Memory database for a current record ID, then retry.",
        "asset-state-invalid-asset": "Use one exact /Game Object Path from the fixed project.",
        "snapshot-refresh-invalid-asset": "Use one exact policy-authorized /Game Object Path.",
        "snapshot-refresh-revision-mismatch": "Save or revert the asset, then retry after its disk Package Revision is stable.",
        "snapshot-refresh-disk-space": "Free disk space under the fixed workflow root before retrying snapshot refresh.",
        "live-editor-asset-dirty": "Save or revert the target asset in Unreal Editor before refreshing its disk-backed index record.",
        "unsupported-impact-subject": "Use subject_kind asset-level, blueprint-symbol, or code-symbol, or repeat the analysis without a structured subject.",
        "impact-subject-not-found": "Pass the exact symbol stable ID as reported by ue_search or ue_get_asset symbols.",
        "impact-subject-asset-mismatch": "Use the exact indexed asset/source path that owns the structured subject.",
        "impact-subject-kind-mismatch": "Use a symbol stable ID whose owner profile matches the requested subject_kind.",
        "insufficient-evidence": "Use an explicit Change Set with bound operations and retain its fixed Workflow evidence artifacts.",
        "semantic-diff-stage-unavailable": "Request one of the availableStages reported in details, or complete save and independent verify first.",
        "semantic-diff-evidence-stale": "Refresh or independently verify the exact affected assets before re-running Semantic Diff.",
        "verification-trust-invalid-arguments": "Use the strict R3 request schema with one explicit Change Set and bounded exact inputs.",
        "verification-plan-empty-change-set": "Bind at least one controlled operation to the explicit Change Set before building its Verification Plan.",
    }
    if code in exact:
        return exact[code]
    if "receipt" in code or code.endswith("-not-found") or code.endswith("-consumed"):
        return "Repeat the required planning or Dry Run step in the current MCP session to obtain a fresh receipt."
    if "policy" in code or code in {"commit-not-allowed", "patch-plan-rejected", "patch-validation-failed"}:
        return "Review the fixed Project Write Policy and target authorization before creating a new plan."
    if "revision" in code or code in {"asset-not-indexed", "plan-tampered"}:
        return "Refresh the Revision Export and SQLite index, then create a new plan from the current asset Revision."
    return "Review the sanitized error details and fixed server configuration before retrying."


def _error_response(tool: str, error: Exception, *, read_only: bool) -> dict[str, Any]:
    message = str(error)
    details: dict[str, Any] = {}
    if isinstance(error, WorkflowError):
        code = error.code
        details = error.details
    elif isinstance(error, SnapshotLifecycleError):
        code = error.code
        details = error.details
    elif isinstance(error, LiveEditorError):
        code = error.code
        details = error.details
    elif isinstance(error, ProjectMemoryServiceError):
        code = error.code
        details = error.details
    elif isinstance(error, FileNotFoundError):
        code = "database-not-found"
        message = "The configured UE Agent Kit database was not found."
    elif isinstance(error, OSError):
        code = "filesystem-error"
        message = "A configured UE Agent Kit resource could not be accessed."
    elif isinstance(error, IndexSnapshotError):
        code = "index-not-quiescent"
    elif isinstance(error, ContinuationTokenError):
        code = "invalid-continuation-token"
    elif isinstance(error, ImpactAnalysisError):
        code = error.code
    elif isinstance(error, SemanticDiffEvidenceError):
        code = error.code
        details = error.details
    elif isinstance(error, VerificationTrustError):
        code = error.code
    elif isinstance(error, PatchError):
        # 0-3.4: a client-side refusal of the atomic patch keeps its exact code
        # instead of collapsing to the generic envelope code.
        code = error.code
    elif isinstance(error, ValueError):
        code = "invalid-arguments"
    elif isinstance(error, sqlite3.Error):
        code = "database-error"
    else:
        code = "ue-agent-kit-error"
    indeterminate = _is_destructive_tool(tool) and code in _INDETERMINATE_WRITE_ERROR_CODES
    if indeterminate:
        details = dict(details) if isinstance(details, dict) else {}
        details.setdefault("indeterminate", True)
        details.setdefault("dispatchState", "unknown")
        suggested_action = _INDETERMINATE_WRITE_SUGGESTION
    else:
        suggested_action = _suggested_action(code)
    response: dict[str, Any] = {
        "schemaVersion": "1.0",
        "tool": tool,
        "ok": False,
        "readOnly": read_only,
        "error": {
            "code": code,
            "type": type(error).__name__,
            "message": message,
            "retryable": code in _RETRYABLE_ERROR_CODES and not indeterminate,
            "details": details,
            "suggestedAction": suggested_action,
        },
    }
    return response


def _pure_live_server_instructions() -> str:
    return (
        "Pure-live mode: this server has no SQLite index and exposes only bounded, read-only "
        "Live Editor tools. Use ue_get_capabilities for the exact exposed tool list. Offline "
        "search/reference, Project Memory, workflow, write, source-control, and graph-edit tools "
        "are intentionally absent. Every fact comes from the fixed local Unreal Editor Bridge; "
        "when the Editor is unavailable the read tools return a clear error instead of cached or "
        "offline data."
    )


def _create_pure_live_mcp_server(
    *,
    database_path: Path | None,
    workflow_config: PatchWorkflowConfig | None,
    workflow_service: PatchWorkflowService | None,
    live_editor_service: LiveEditorBridgeService | None,
    memory_service: ProjectMemoryService | None,
    source_control_service: P4SourceControlService | None,
    p7_test_only_graph_layout_apply: bool,
    p8_test_only_graph_layout_apply: bool,
    experimental_graph_layout_apply: bool,
    experimental_graphpatch_edit: bool,
):
    """Bounded, explicitly opt-in pure-live server (no index, no SQLite).

    The surface is fixed (see ``PURE_LIVE_READ_TOOL_NAMES``); ``--tool-profile``
    is not applied here because there is nothing further to narrow.
    """
    if database_path is not None:
        raise ValueError("--pure-live does not accept --database; no index is opened in this mode.")
    if live_editor_service is None:
        raise ValueError("--pure-live requires --enable-live-editor and a fixed --project.")
    if workflow_config is not None or workflow_service is not None:
        raise ValueError("--pure-live does not support write/workflow tools.")
    if memory_service is not None:
        raise ValueError("--pure-live does not support Project Memory.")
    if source_control_service is not None:
        raise ValueError("--pure-live does not support source-control tools.")
    if (
        p7_test_only_graph_layout_apply
        or p8_test_only_graph_layout_apply
        or experimental_graph_layout_apply
        or experimental_graphpatch_edit
    ):
        raise ValueError("--pure-live does not support experimental graph tools.")

    server = FastMCP(
        MCP_SERVER_NAME,
        instructions=_pure_live_server_instructions(),
        json_response=True,
    )

    # No profile here: the pure-live surface is already fixed, so the proxy only
    # applies the consolidation hiding.
    registration_server: Any = _GroupFilteredServer(server, None)
    read_annotations = ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
    # Same consolidation as the indexed server: one ue_pie entry point replaces
    # the seven per-verb PIE tools, which stay hidden here as well.
    register_consolidated_tools(
        server=registration_server,
        live_editor_service=live_editor_service,
        read_annotations=read_annotations,
        error_response=_error_response,
    )
    register_pure_live_meta_tools(
        server=registration_server,
        live_editor_service=live_editor_service,
        server_name=MCP_SERVER_NAME,
        server_version=__version__,
        read_annotations=read_annotations,
        exposed_tools=PURE_LIVE_READ_TOOL_NAMES,
    )
    register_live_read_tools(
        server=registration_server,
        live_editor_service=live_editor_service,
        index_service=None,
        audit_report_root=None,
        read_annotations=read_annotations,
        tool_annotations_type=ToolAnnotations,
        error_response=_error_response,
        pure_live=True,
    )
    _enforce_strict_tool_arguments(server, (GRAPH_CONTEXT_TOOL_NAME,))
    return server


class _GroupFilteredServer:
    """Registers only the tool groups one selection allows, then delegates.

    The selection is an upper bound: a registrar that is not reached registers
    nothing, and no group becomes enabled that the run flags left off.  A
    ``None`` selection keeps every group and only applies the consolidation hiding.
    """

    def __init__(self, server: Any, selection: frozenset[ToolGroup] | None) -> None:
        self._server = server
        self._selection = selection
        self._hidden = replaced_tool_names()

    def __getattr__(self, item: str) -> Any:
        return getattr(self._server, item)

    def tool(self, *args: Any, **kwargs: Any) -> Any:
        decorator = self._server.tool(*args, **kwargs)

        def register(func: Any) -> Any:
            if func.__name__ in self._hidden:
                return func
            if not tool_group_is_allowed(self._selection, func.__name__):
                return func
            return decorator(func)

        return register


def create_mcp_server(
    database_path: Path | None,
    *,
    workflow_config: PatchWorkflowConfig | None = None,
    workflow_service: PatchWorkflowService | None = None,
    live_editor_service: LiveEditorBridgeService | None = None,
    memory_service: ProjectMemoryService | None = None,
    source_control_service: P4SourceControlService | None = None,
    audit_report_root: Path | None = None,
    p7_test_only_graph_layout_apply: bool = False,
    p8_test_only_graph_layout_apply: bool = False,
    experimental_graph_layout_apply: bool = False,
    experimental_graphpatch_edit: bool = False,
    experimental_node_spawn: bool = False,
    pure_live: bool = False,
    tool_profile: str | None = None,
    tool_groups: str | None = None,
):
    if FastMCP is None or ToolAnnotations is None:
        raise RuntimeError(
            "MCP support is not installed. Run scripts\\setup_python.cmd -WithMcp "
            "or install the mcp optional dependency."
        ) from _MCP_IMPORT_ERROR

    # Both knobs resolve to the same thing: a set of tool groups.  An explicit
    # list wins over the profile preset, and an unknown group name fails here
    # rather than silently shrinking the surface.
    selection = resolve_tool_selection(tool_profile, tool_groups)

    if pure_live:
        if tool_groups is not None:
            raise ValueError(
                "--tool-groups needs the indexed surface; --pure-live keeps its fixed "
                "read-only set."
            )
        return _create_pure_live_mcp_server(
            database_path=database_path,
            workflow_config=workflow_config,
            workflow_service=workflow_service,
            live_editor_service=live_editor_service,
            memory_service=memory_service,
            source_control_service=source_control_service,
            p7_test_only_graph_layout_apply=p7_test_only_graph_layout_apply,
            p8_test_only_graph_layout_apply=p8_test_only_graph_layout_apply,
            experimental_graph_layout_apply=experimental_graph_layout_apply,
            experimental_graphpatch_edit=experimental_graphpatch_edit,
        )
    if database_path is None:
        raise ValueError("A fixed index database path is required unless --pure-live is set.")

    index_service = IndexQueryService(database_path)
    # 0-3.6: a missing index must not block startup when only bridge-native
    # writes are needed.  Project Memory genuinely requires the index, so that
    # path still fails closed.
    try:
        index_status = index_service.check()
    except FileNotFoundError:  # 0-3.6: absent index degrades; corrupt still fails
        if memory_service is not None:
            raise
        index_status = {"state": "unavailable", "reason": "index-unavailable"}
    if memory_service is not None and memory_service.project_key != str(index_status.get("projectKey", "")):
        raise ValueError("Project Memory and index services must use the same fixed project")
    if workflow_service is not None and workflow_config is not None:
        raise ValueError("Provide workflow_config or workflow_service, not both.")
    if workflow_service is None and workflow_config is not None:
        # 0-3.5: the workflow group cold-starts UnrealEditor-Cmd.exe, so it only
        # exists when both gates are open.  With either gate off the service is
        # not constructed at all and the group is not registered.
        if not workflow_config.subprocess_enabled:
            workflow_config = None
        else:
            workflow_service = PatchWorkflowService(index_service, workflow_config)
    if workflow_service is not None and memory_service is not None:
        bind_capture = getattr(
            workflow_service,
            "bind_memory_l0_capture_service",
            None,
        )
        work_root = getattr(workflow_service.config, "work_root", None)
        if callable(bind_capture) and isinstance(work_root, Path):
            capture_service = memory_service.l0_capture_service(artifact_root=work_root)
            bind_capture(capture_service)
    if live_editor_service is not None:
        if audit_report_root is None:
            audit_report_root = (
                getattr(workflow_service.config, "work_root", TOOL_ROOT / "Output" / "McpWorkflow")
                if workflow_service is not None
                else TOOL_ROOT / "Output" / "McpWorkflow"
            )
        audit_report_root = audit_report_root.expanduser().resolve()
        output_root = (TOOL_ROOT / "Output").resolve()
        try:
            audit_report_root.relative_to(output_root)
        except ValueError as exc:
            raise ValueError("Animation audit report root must be inside the UE Agent Kit Output directory") from exc
        if audit_report_root == output_root:
            raise ValueError("Animation audit report root must be a child of the UE Agent Kit Output directory")
    else:
        audit_report_root = None
    if (
        workflow_service is not None
        and live_editor_service is not None
        and workflow_service.config.project_path.resolve() != live_editor_service.config.project_path.resolve()
    ):
        raise ValueError("Workflow and Live Editor services must use the same fixed project")
    write_tools_enabled = workflow_service is not None
    commit_enabled = bool(workflow_service and workflow_service.config.commit_enabled)
    live_editor_enabled = live_editor_service is not None
    memory_enabled = memory_service is not None
    if p7_test_only_graph_layout_apply:
        if live_editor_service is None:
            raise ValueError("--enable-p7-test-only-graph-layout-apply requires --enable-live-editor")
        if not is_fixed_project(live_editor_service.config.project_path):
            raise ValueError("P7 test-only graph layout is restricted to the exact disposable P7AutomationHost project")
    if p8_test_only_graph_layout_apply:
        if live_editor_service is None:
            raise ValueError("--enable-p8-test-only-graph-layout-apply requires --enable-live-editor")
        if not is_fixed_p8_project(live_editor_service.config.project_path):
            raise ValueError("P8 test-only graph layout is restricted to the exact disposable P8AutomationHost project")
    if experimental_graph_layout_apply and live_editor_service is None:
        raise ValueError("--enable-experimental-graph-layout-apply requires --enable-live-editor")
    if experimental_graphpatch_edit and live_editor_service is None:
        raise ValueError("--enable-experimental-graphpatch-edit requires --enable-live-editor")
    if experimental_node_spawn and live_editor_service is None:
        raise ValueError("--enable-experimental-node-spawn requires --enable-live-editor")
    if experimental_node_spawn and not experimental_graphpatch_edit:
        # The only write entry for an actionId is the existing patch createNode;
        # enabling the spawn key without that tool family would expose nothing.
        raise ValueError("--enable-experimental-node-spawn requires --enable-experimental-graphpatch-edit")
    server = FastMCP(
        MCP_SERVER_NAME,
        instructions=_server_instructions(
            write_tools_enabled,
            commit_enabled,
            live_editor_enabled,
            memory_enabled,
        ),
        json_response=True,
    )

    # A selection narrows what gets registered; None keeps every group and only
    # applies the consolidation hiding performed by the proxy.
    registration_server: Any = _GroupFilteredServer(server, selection)

    read_annotations = ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )

    # The consolidated Live Editor façade is registered first so the client-visible
    # order matches TOOL_REGISTRY (it is the entry point for PIE reads).
    if live_editor_service is not None:
        register_consolidated_tools(
            server=registration_server,
            live_editor_service=live_editor_service,
            read_annotations=read_annotations,
            error_response=_error_response,
        )

    register_query_tools(
        server=registration_server,
        index_service=index_service,
        workflow_service=workflow_service,
        live_editor_service=live_editor_service,
        read_annotations=read_annotations,
        error_response=_error_response,
        capabilities_response=lambda workflow, live: _capabilities_response(
            workflow,
            live,
            memory_service,
            source_control_service,
            p7_test_only_graph_layout_apply=p7_test_only_graph_layout_apply,
            p8_test_only_graph_layout_apply=p8_test_only_graph_layout_apply,
            experimental_graph_layout_apply=experimental_graph_layout_apply,
            experimental_graphpatch_edit=experimental_graphpatch_edit,
            tool_profile=tool_profile,
            tool_selection=selection,
            tool_groups_spec=tool_groups,
            live_editor_status=(
                live.status()
                if (experimental_graph_layout_apply or experimental_graphpatch_edit) and live is not None
                else None
            ),
        ),
        project_status_response=lambda index, workflow, live: _project_status_response(
            index,
            workflow,
            live,
            memory_service,
        ),
    )
    register_graph_patch_tools(server=registration_server, read_annotations=read_annotations)
    _enforce_strict_tool_arguments(server, (GRAPH_PATCH_PREVIEW_TOOL_NAME,))
    _enforce_strict_tool_arguments(server, STRICT_IMPACT_ARGUMENT_TOOL_NAMES)
    _enforce_strict_tool_arguments(server, STRICT_SEMANTIC_DIFF_ARGUMENT_TOOL_NAMES)
    _enforce_strict_tool_arguments(server, STRICT_VERIFICATION_TRUST_ARGUMENT_TOOL_NAMES)
    register_task_context_tools(
        server=registration_server,
        task_context_service=TaskContextService(
            index_service=index_service,
            memory_service=memory_service,
            live_editor_service=live_editor_service,
            workflow_service=workflow_service,
            freshness_tracker=(getattr(workflow_service, "freshness", None) if workflow_service is not None else None),
            doc_catalog=build_default_doc_catalog(
                tool_root=TOOL_ROOT,
                cache_directory=database_path.parent,
            ),
        ),
        read_annotations=read_annotations,
        error_response=_error_response,
    )
    _enforce_strict_tool_arguments(server, STRICT_TASK_CONTEXT_ARGUMENT_TOOL_NAMES)
    if source_control_service is not None:
        register_source_control_tools(
            server=registration_server,
            source_control_service=source_control_service,
            read_annotations=read_annotations,
            tool_annotations_type=ToolAnnotations,
            error_response=_error_response,
        )
        _enforce_strict_tool_arguments(server, STRICT_SOURCE_CONTROL_ARGUMENT_TOOL_NAMES)
    if memory_service is not None:
        register_memory_tools(
            server=registration_server,
            memory_service=memory_service,
            index_database_path=index_service.database_path,
            read_annotations=read_annotations,
            tool_annotations_type=ToolAnnotations,
            error_response=_error_response,
        )
        _enforce_strict_tool_arguments(server, STRICT_MEMORY_ARGUMENT_TOOL_NAMES)
    if live_editor_service is not None:
        register_live_read_tools(
            server=registration_server,
            live_editor_service=live_editor_service,
            index_service=index_service,
            audit_report_root=audit_report_root,
            read_annotations=read_annotations,
            tool_annotations_type=ToolAnnotations,
            error_response=_error_response,
        )
        # Phase A read surface: one thin wrapper over native.invoke +
        # graph.nodeRegistry.catalog.  Registered whenever a live Editor is
        # configured -- it is read-only and the registry itself defaults to
        # shadow mode.
        register_node_spawn_read_tools(
            server=registration_server,
            live_editor_service=live_editor_service,
            read_annotations=read_annotations,
            error_response=_error_response,
        )
        _enforce_strict_tool_arguments(server, (NODE_ACTION_SEARCH_TOOL_NAME,))
        _enforce_strict_tool_arguments(server, (GRAPH_CONTEXT_TOOL_NAME,))
        register_live_action_tools(
            server=registration_server,
            live_editor_service=live_editor_service,
            verification_evidence_store=(
                workflow_service.verification_evidence_store if workflow_service is not None else None
            ),
            tool_annotations_type=ToolAnnotations,
            error_response=_error_response,
        )
        register_realtime_tools(
            server=registration_server,
            live_editor_service=live_editor_service,
            read_annotations=read_annotations,
            error_response=_error_response,
        )
        register_batch_task_tools(
            server=registration_server,
            live_editor_service=live_editor_service,
            read_annotations=read_annotations,
            tool_annotations_type=ToolAnnotations,
            error_response=_error_response,
        )
        if p7_test_only_graph_layout_apply:
            register_graph_layout_test_only_tool(
                server=registration_server,
                live_editor_service=live_editor_service,
                tool_annotations_type=ToolAnnotations,
                error_response=_error_response,
            )
        if p8_test_only_graph_layout_apply:
            register_graph_layout_p8_test_only_tool(
                server=registration_server,
                live_editor_service=live_editor_service,
                tool_annotations_type=ToolAnnotations,
                error_response=_error_response,
            )
        if experimental_graph_layout_apply:
            register_graph_layout_experimental_tools(
                server=registration_server,
                live_editor_service=live_editor_service,
                tool_annotations_type=ToolAnnotations,
                error_response=_error_response,
            )
            _enforce_strict_tool_arguments(
                server,
                (EXPERIMENTAL_APPLY_TOOL_NAME, EXPERIMENTAL_SAVE_TOOL_NAME),
            )
        if experimental_graphpatch_edit:
            register_focus_blueprint_graph_tool(
                server=registration_server,
                live_editor_service=live_editor_service,
                tool_annotations_type=ToolAnnotations,
                error_response=_error_response,
            )
            _enforce_strict_tool_arguments(server, ("ue_focus_blueprint_graph",))
            register_patch_experimental_tools(
                server=registration_server,
                live_editor_service=live_editor_service,
                tool_annotations_type=ToolAnnotations,
                error_response=_error_response,
                node_spawn_enabled=experimental_node_spawn,
            )
            _enforce_strict_tool_arguments(
                server,
                (
                    EXPERIMENTAL_PATCH_PREVIEW_TOOL_NAME,
                    EXPERIMENTAL_PATCH_APPLY_TOOL_NAME,
                    EXPERIMENTAL_PATCH_SAVE_TOOL_NAME,
                ),
            )
    if workflow_service is not None:
        # Shared sink: ue_change_set reaches the checkpoint tools that the
        # workflow registrar owns.
        consolidated_handlers: dict[str, Any] = {}
        register_workflow_tools(
            server=registration_server,
            workflow_service=workflow_service,
            read_annotations=read_annotations,
            tool_annotations_type=ToolAnnotations,
            error_response=_error_response,
            handler_sink=consolidated_handlers,
        )
        register_change_set_tools(
            server=registration_server,
            workflow_service=workflow_service,
            read_annotations=read_annotations,
            tool_annotations_type=ToolAnnotations,
            error_response=_error_response,
            handler_sink=consolidated_handlers,
        )

    return server


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ue-agent-mcp",
        description="Run UE Agent Kit MCP over local stdio.",
    )
    parser.add_argument(
        "--database",
        type=Path,
        default=None,
        help=(
            "Immutable read-only SQLite index path. Required unless --pure-live is set. "
            f"Default in index mode: {DEFAULT_DATABASE}"
        ),
    )
    parser.add_argument(
        "--pure-live",
        action="store_true",
        help=(
            "Explicit opt-in pure-live mode: no SQLite index is opened or created and only a "
            "bounded read-only Live Editor tool set is registered. Requires --enable-live-editor "
            "and --project."
        ),
    )
    parser.add_argument("--enable-project-memory", action="store_true")
    parser.add_argument(
        "--memory-database",
        type=Path,
        default=None,
        help=f"Persistent Project Memory SQLite path. Default when enabled: {DEFAULT_MEMORY_DATABASE}",
    )
    parser.add_argument("--enable-write-tools", action="store_true")
    parser.add_argument("--enable-commit-tools", action="store_true")
    parser.add_argument("--enable-live-editor", action="store_true")
    parser.add_argument(
        "--tool-profile",
        choices=list(TOOL_PROFILE_NAMES),
        default="core",
        help=(
            "Upper bound on the tool groups this session exposes. "
            "core=query only, read=+memory, live=+live-read/realtime, "
            "live-write=+live-action, full=everything the flags allow. "
            "Default: core."
        ),
    )
    parser.add_argument(
        "--tool-groups",
        default=None,
        metavar="GROUPS",
        help=(
            "Comma-separated tool groups to expose, overriding --tool-profile. "
            f"Available: {', '.join(TOOL_GROUP_NAMES)}. "
            "Example: --tool-groups query,memory,workflow"
        ),
    )
    parser.add_argument(
        "--enable-subprocess-workflow",
        action="store_true",
        help=(
            "Opt in to the workflow tools that cold-start UnrealEditor-Cmd.exe. "
            "The project must also set [UEAgentKit] SubprocessWorkflow=True in "
            "Config/DefaultEngine.ini."
        ),
    )
    parser.add_argument(
        "--enable-p7-test-only-graph-layout-apply",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--enable-p8-test-only-graph-layout-apply",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--enable-experimental-graph-layout-apply",
        action="store_true",
        help=(
            "Opt in to the general experimental Blueprint graph-layout Apply/Save tools. "
            "The running Editor project must also set "
            "[UEAgentKit] ExperimentalGraphLayoutApply=True."
        ),
    )
    parser.add_argument(
        "--enable-experimental-graphpatch-edit",
        action="store_true",
        help=(
            "Opt in to the bounded experimental Blueprint createNode/connectPins tools. "
            "The running Editor project must also set "
            "[UEAgentKit] ExperimentalGraphPatchEdit=True."
        ),
    )
    parser.add_argument(
        "--enable-experimental-node-spawn",
        action="store_true",
        help=(
            "Opt in to Action Registry node creation through the existing patch "
            "createNode operation (actionId). Requires --enable-experimental-graphpatch-edit. "
            "The running Editor project must also set "
            "[UEAgentKit] ExperimentalNodeSpawn=True."
        ),
    )
    parser.add_argument("--enable-source-control", action="store_true")
    parser.add_argument("--engine-root", type=Path)
    parser.add_argument("--project", dest="project_path", type=Path)
    parser.add_argument("--policy", dest="policy_path", type=Path)
    parser.add_argument(
        "--policy-profile",
        default=None,
        help=(
            "Project-level Policy profile to resolve from --project when --policy "
            "is omitted (e.g. 'animation-write'). Ignored when --policy is explicit."
        ),
    )
    parser.add_argument("--revision-export", type=Path)
    parser.add_argument("--work-root", type=Path, default=TOOL_ROOT / "Output" / "McpWorkflow")
    parser.add_argument("--backup-root", type=Path, default=TOOL_ROOT / "Backups" / "McpWorkflow")
    parser.add_argument("--process-timeout-seconds", type=int, default=1800)
    parser.add_argument("--live-editor-timeout-seconds", type=float, default=2.0)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate fixed configuration and print status without starting MCP.",
    )
    return parser


def _build_workflow_config(args: argparse.Namespace) -> PatchWorkflowConfig | None:
    if args.enable_commit_tools and not args.enable_write_tools:
        raise ValueError("--enable-commit-tools requires --enable-write-tools")
    if not args.enable_write_tools:
        configured = [args.engine_root, args.policy_path, args.revision_export]
        if any(item is not None for item in configured):
            raise ValueError("Engine, Policy, and Revision Export paths require --enable-write-tools")
        if args.project_path is not None and not args.enable_live_editor:
            raise ValueError("--project without write tools requires --enable-live-editor")
        return None
    required = {
        "--engine-root": args.engine_root,
        "--project": args.project_path,
        "--policy": args.policy_path,
    }
    # 0-3.6 live-only write: with a live Editor the in-Editor object is the gate
    # for bridge-native writes, so the offline Revision Export is optional.
    # Patch-based writes still require it and refuse at use time with
    # revision-export-required instead of blocking startup.  --policy stays
    # mandatory: it is the write-scope boundary, not a convenience input.
    if not args.enable_live_editor:
        required["--revision-export"] = args.revision_export
    missing = [name for name, value in required.items() if value is None]
    if missing:
        raise ValueError(
            "Missing fixed workflow arguments: "
            + ", ".join(missing)
            + "\nThe fixed project, engine and Policy are decided at startup, never per tool call."
            "\nExample:"
            "\n  .venv\\Scripts\\python.exe scripts\\ue-agent-mcp.py --enable-write-tools"
            " --enable-subprocess-workflow --tool-profile full"
            '\n    --project "<PROJECT_ROOT>\\ProjectName.uproject" --engine-root "<UE_5.6>"'
            '\n    --policy "config\\write-policy.example.json"'
            '\n    --database ".data\\ue_agent_kit.sqlite3"'
            '\n    --revision-export "Output\\AssetCatalog"'
            "\nThe Revision Export is the -Output directory that RunExport.ps1 or"
            " RunAssetCatalog.ps1 wrote (verify it with scripts\\ValidateExport.py --output <dir>);"
            " patch writes refuse without one. With --enable-live-editor it is optional at"
            " startup, and patch writes then refuse at use time instead."
        )
    if not 60 <= args.process_timeout_seconds <= 7200:
        raise ValueError("--process-timeout-seconds must be from 60 through 7200")
    return PatchWorkflowConfig(
        tool_root=TOOL_ROOT,
        engine_root=args.engine_root,
        project_path=args.project_path,
        policy_path=args.policy_path,
        revision_export=args.revision_export,
        work_root=args.work_root,
        backup_root=args.backup_root,
        commit_enabled=args.enable_commit_tools,
        process_timeout_seconds=args.process_timeout_seconds,
        # 0-3.5 double gate: the CLI flag is only half of it; the project ini
        # must also say SubprocessWorkflow=True.
        subprocess_enabled=bool(getattr(args, "enable_subprocess_workflow", False))
        and subprocess_workflow_enabled_for_project(args.project_path),
    )


def _build_live_editor_service(args: argparse.Namespace) -> LiveEditorBridgeService | None:
    if not args.enable_live_editor:
        return None
    if args.project_path is None:
        raise ValueError("--enable-live-editor requires --project")
    if getattr(args, "enable_p7_test_only_graph_layout_apply", False):
        if not is_fixed_project(args.project_path):
            raise ValueError("P7 test-only graph layout is restricted to the exact disposable P7AutomationHost project")
    if getattr(args, "enable_p8_test_only_graph_layout_apply", False):
        if not is_fixed_p8_project(args.project_path):
            raise ValueError("P8 test-only graph layout is restricted to the exact disposable P8AutomationHost project")
    return LiveEditorBridgeService(
        LiveEditorBridgeConfig(
            project_path=args.project_path,
            timeout_seconds=args.live_editor_timeout_seconds,
            policy_path=args.policy_path,
        ),
        server_version=__version__,
    )


def _resolve_policy_argument(args: argparse.Namespace) -> None:
    """Auto-resolve the project-level Policy when --policy was omitted.

    Resolution only applies to the write-tools path (Policy is irrelevant in
    read-only mode) and requires --project. An explicit --policy always wins.
    """
    if args.policy_path is not None:
        return
    if not args.enable_write_tools:
        return
    if args.project_path is None:
        return
    args.policy_path = resolve_project_policy(args.project_path, profile=args.policy_profile)


def _validate_pure_live_arguments(args: argparse.Namespace) -> None:
    """Reject every option that would need an index, workflow, memory, or writes."""
    if args.database is not None:
        raise ValueError("--pure-live does not accept --database; no index is opened in this mode.")
    if not args.enable_live_editor:
        raise ValueError("--pure-live requires --enable-live-editor.")
    if args.project_path is None:
        raise ValueError("--pure-live requires --project with an exact .uproject path.")
    rejected = {
        "--enable-write-tools": args.enable_write_tools,
        "--enable-commit-tools": args.enable_commit_tools,
        "--enable-project-memory": args.enable_project_memory,
        "--enable-source-control": args.enable_source_control,
        "--enable-p7-test-only-graph-layout-apply": getattr(args, "enable_p7_test_only_graph_layout_apply", False),
        "--enable-p8-test-only-graph-layout-apply": getattr(args, "enable_p8_test_only_graph_layout_apply", False),
        "--enable-experimental-graph-layout-apply": getattr(args, "enable_experimental_graph_layout_apply", False),
        "--enable-experimental-graphpatch-edit": getattr(args, "enable_experimental_graphpatch_edit", False),
        "--enable-experimental-node-spawn": getattr(args, "enable_experimental_node_spawn", False),
    }
    enabled = [name for name, value in rejected.items() if value]
    if enabled:
        raise ValueError("--pure-live does not support " + ", ".join(enabled) + ".")
    paths = {
        "--engine-root": args.engine_root,
        "--policy": args.policy_path,
        "--policy-profile": args.policy_profile,
        "--revision-export": args.revision_export,
        "--memory-database": args.memory_database,
    }
    configured = [name for name, value in paths.items() if value]
    if configured:
        raise ValueError("--pure-live does not support " + ", ".join(configured) + ".")


def _run_pure_live(args: argparse.Namespace) -> int:
    """Explicit opt-in pure-live startup: no index, no SQLite, bounded read-only tools."""
    try:
        _validate_pure_live_arguments(args)
        live_editor_service = _build_live_editor_service(args)
        if live_editor_service is None:
            raise ValueError("--pure-live requires --enable-live-editor.")
        if args.check:
            payload: dict[str, Any] = {
                "schemaVersion": "1.0",
                "tool": "ue_agent_kit_mcp_status",
                "ok": True,
                "mode": "pure-live",
                "index": {
                    "configured": False,
                    "required": False,
                    "opened": False,
                    "state": "not-opened",
                },
                "writeToolsEnabled": False,
                "commitToolsEnabled": False,
                "liveEditorEnabled": True,
                "projectMemoryEnabled": False,
                "sourceControlEnabled": False,
                "liveEditor": live_editor_service.status(),
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        server = create_mcp_server(
            None,
            live_editor_service=live_editor_service,
            pure_live=True,
        )
        server.run(transport="stdio")
        return 0
    except (LiveEditorError, FileNotFoundError, OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        print(
            json.dumps(_error_response("ue_agent_kit_mcp", exc, read_only=False), ensure_ascii=False),
            file=sys.stderr,
        )
        return 2 if isinstance(exc, FileNotFoundError) else 1


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "pure_live", False):
        return _run_pure_live(args)
    frozen_snapshot: FrozenSessionSnapshot | None = None
    try:
        _resolve_policy_argument(args)
        base_workflow_config = _build_workflow_config(args)
        live_editor_service = _build_live_editor_service(args)
        workflow_config: PatchWorkflowConfig | None = None
        database_path = args.database if args.database is not None else DEFAULT_DATABASE
        if base_workflow_config is not None:
            if base_workflow_config.revision_export is None:
                # 0-3.6 live-only write: without a Revision Export there is no
                # offline snapshot generation to resolve, validate or freeze.
                # Bridge-native writes run against the live Editor; patch-based
                # writes refuse at use time with revision-export-required.
                workflow_config = base_workflow_config
            else:
                active_snapshot = resolve_active_snapshot(
                    database_path,
                    base_workflow_config.revision_export,
                    base_workflow_config.work_root,
                    base_workflow_config.project_path.stem,
                )
                validation_index = IndexQueryService(active_snapshot.database)
                validation_config = replace(
                    base_workflow_config,
                    revision_export=active_snapshot.revision_export,
                    active_snapshot=active_snapshot,
                )
                PatchWorkflowService(
                    validation_index,
                    validation_config,
                    live_editor_service=live_editor_service,
                )
                frozen_snapshot = freeze_active_snapshot(active_snapshot)
                database_path = frozen_snapshot.database
                workflow_config = replace(
                    base_workflow_config,
                    revision_export=frozen_snapshot.revision_export,
                    active_snapshot=active_snapshot,
                )

        index_service = IndexQueryService(database_path)
        # 0-3.6: a machine without an index must still start.  Offline queries
        # report index-unavailable instead of killing the server; Project Memory
        # genuinely needs the index, so that path still fails closed.
        try:
            index_status = index_service.check()
        except FileNotFoundError as exc:  # 0-3.6: absent index only
            if args.enable_project_memory:
                raise
            index_status = {
                "state": "unavailable",
                "reason": "index-unavailable",
                "detail": str(exc)[:200],
                "database": str(database_path),
            }
        memory_service: ProjectMemoryService | None = None
        if args.enable_project_memory:
            project_key = str(index_status.get("projectKey", "")).strip()
            if not project_key:
                raise ValueError("The fixed index has no valid Project Key for Project Memory.")
            memory_service = ProjectMemoryService(
                database_path=args.memory_database or DEFAULT_MEMORY_DATABASE,
                project_key=project_key,
            )
            memory_service.status()
        elif args.memory_database is not None:
            raise ValueError("--memory-database requires --enable-project-memory")
        workflow_service = (
            PatchWorkflowService(
                index_service,
                workflow_config,
                live_editor_service=live_editor_service,
            )
            if workflow_config is not None
            else None
        )
        source_control_service: P4SourceControlService | None = None
        if args.enable_source_control:
            source_control_service = P4SourceControlService(
                project_root=args.project_path,
                audit_report_root=args.work_root,
            )
        if args.check:
            checked_selection = resolve_tool_selection(args.tool_profile, args.tool_groups)
            payload: dict[str, Any] = {
                "schemaVersion": "1.0",
                "tool": "ue_agent_kit_mcp_status",
                "ok": True,
                "index": index_status,
                "writeToolsEnabled": workflow_service is not None,
                "commitToolsEnabled": bool(workflow_service and workflow_service.config.commit_enabled),
                "liveEditorEnabled": live_editor_service is not None,
                "projectMemoryEnabled": memory_service is not None,
                "sourceControlEnabled": source_control_service is not None,
                "toolSelection": {
                    "profile": "custom" if args.tool_groups else args.tool_profile,
                    "groups": [
                        name
                        for name in TOOL_GROUP_NAMES
                        if name in (checked_selection or frozenset())
                    ],
                },
            }
            if workflow_service is not None:
                payload["workflow"] = workflow_service.status()
            if live_editor_service is not None:
                payload["liveEditor"] = live_editor_service.status()
            if memory_service is not None:
                memory_status = memory_service.status()
                payload["projectMemory"] = {
                    "projectKey": memory_status.project_key,
                    "schemaVersion": memory_status.schema_version,
                    "recordCount": memory_status.record_count,
                    "nodeCount": memory_status.node_count,
                    "activeWorkCount": memory_status.active_work_count,
                    "l0EventCount": memory_status.l0_event_count,
                    "pendingL0EventCount": memory_status.pending_l0_event_count,
                    "evidenceChainCount": memory_status.evidence_chain_count,
                    "countsByType": memory_status.counts_by_type,
                    "countsByStatus": memory_status.counts_by_status,
                }
            if source_control_service is not None:
                payload["sourceControl"] = source_control_service.provider_capabilities()
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        server = create_mcp_server(
            database_path,
            workflow_service=workflow_service,
            live_editor_service=live_editor_service,
            memory_service=memory_service,
            source_control_service=source_control_service,
            audit_report_root=args.work_root,
            p7_test_only_graph_layout_apply=bool(getattr(args, "enable_p7_test_only_graph_layout_apply", False)),
            p8_test_only_graph_layout_apply=bool(getattr(args, "enable_p8_test_only_graph_layout_apply", False)),
            experimental_graph_layout_apply=bool(getattr(args, "enable_experimental_graph_layout_apply", False)),
            experimental_graphpatch_edit=bool(getattr(args, "enable_experimental_graphpatch_edit", False)),
            experimental_node_spawn=bool(getattr(args, "enable_experimental_node_spawn", False)),
            tool_profile=getattr(args, "tool_profile", None),
            tool_groups=getattr(args, "tool_groups", None),
        )
        server.run(transport="stdio")
        return 0
    except (
        LiveEditorError,
        SnapshotLifecycleError,
        WorkflowError,
        FileNotFoundError,
        OSError,
        ValueError,
        RuntimeError,
        sqlite3.Error,
    ) as exc:
        print(
            json.dumps(_error_response("ue_agent_kit_mcp", exc, read_only=False), ensure_ascii=False),
            file=sys.stderr,
        )
        return 2 if isinstance(exc, FileNotFoundError) else 1
    finally:
        if frozen_snapshot is not None:
            frozen_snapshot.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())

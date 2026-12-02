from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ue_agent_kit.tool_registry import (  # noqa: E402
    LIVE_EDITOR_METHODS,
    LIVE_EDITOR_TOOL_NAMES,
    QUERY_TOOL_NAMES,
    TOOL_DEFINITIONS_BY_NAME,
    TOOL_REGISTRY,
    replaced_tool_names,
    tool_descriptors_for_mode,
    tool_names_for_mode,
)

EXPECTED_MEMORY_TOOLS = [
    "ue_memory",
    "ue_memory_search",
    "ue_memory_get",
    "ue_memory_write",
    "ue_memory_add_rule",
    "ue_memory_record_finding",
    "ue_memory_record_task",
    "ue_memory_mark_superseded",
    "ue_memory_validate",
    "ue_memory_get_context",
    "ue_memory_expand_node",
    "ue_memory_get_evidence",
    "ue_memory_update_knowledge",
    "ue_memory_update_work",
]


EXPECTED_ALL_TOOLS = [
    "ue_pie",
    "ue_get_capabilities",
    "ue_get_project_status",
    "ue_search",
    "ue_get_asset",
    "ue_get_subprocess_ledger",
    "ue_find_references",
    "ue_find_world_actors",
    "ue_find_world_partition_actors",
    "ue_get_world_summary",
    "ue_analyze_change_impact",
    "ue_analyze_semantic_diff",
    "ue_build_verification_plan",
    "ue_evaluate_trust_verdict",
    "ue_preview_graph_patch",
    "ue_get_task_context",
    "ue_editor_status",
    "ue_get_selection",
    "ue_get_open_assets",
    "ue_get_dirty_assets",
    "ue_get_current_level",
    "ue_get_pie_state",
    "ue_get_pie_world_contexts",
    "ue_list_pie_actors",
    "ue_inspect_pie_actor",
    "ue_get_pie_scalars",
    "ue_list_pie_object_properties",
    "ue_read_pie_object_properties",
    "ue_get_output_log",
    "ue_get_compile_errors",
    "ue_inspect_asset_live",
    "ue_get_niagara_module_stack",
    "ue_get_blueprint_graph_selection",
    "ue_get_blueprint_graph_layout_preflight",
    "ue_get_focused_blueprint_graph_context",
    "ue_get_blueprint_graph_context",
    "ue_preview_blueprint_graph_layout",
    "ue_search_node_actions",
    "ue_world",
    "ue_open_asset",
    "ue_focus_asset",
    "ue_sync_content_browser",
    "ue_focus_actor",
    "ue_compile_blueprint",
    "ue_validate_asset",
    "ue_validate_folder",
    "ue_run_automation_test",
    "ue_set_niagara_module_input",
    "ue_refresh_asset_index_live",
    "ue_get_editor_context",
    "ue_start_batch_task",
    "ue_get_batch_task",
    "ue_cancel_batch_task",
    "ue_set_property",
    "ue_set_blueprint_default",
    "ue_set_component_property",
    "ue_set_pin_default",
    "ue_asset_property",
    "ue_set_asset_property",
    "ue_apply_asset_property_live",
    "ue_undo_asset_property_live",
    "ue_discard_asset_property_live",
    "ue_set_asset_reference_property",
    "ue_set_asset_structured_property",
    "ue_set_material_parameter",
    "ue_datatable",
    "ue_set_datatable_cell",
    "ue_set_datatable_row_fields",
    "ue_add_datatable_row",
    "ue_remove_datatable_row",
    "ue_rename_datatable_row",
    "ue_patch",
    "ue_plan_patch",
    "ue_live_write",
    "ue_plan_live_write_batch",
    "ue_apply_live_write_batch",
    "ue_save_change_set_checkpoint",
    "ue_verify_change_set_checkpoint",
    "ue_recover_live_write_batch",
    "ue_verify_live_write",
    "ue_verify_live_write_fast",
    "ue_verify_live_write_checkpoint",
    "ue_get_asset_state",
    "ue_refresh_asset_index",
    "ue_blueprint_edit",
    "ue_begin_blueprint_edit_session",
    "ue_end_blueprint_edit_session",
    "ue_move_blueprint_node",
    "ue_move_blueprint_nodes",
    "ue_save_authorized_asset",
    "ue_save_asset",
    "ue_change_set",
    "ue_create_change_set",
    "ue_get_change_set",
    "ue_world_edit",
]


class ToolRegistryTests(unittest.TestCase):
    def test_mode_counts_and_public_order_are_stable(self) -> None:
        self.assertEqual(
            tool_names_for_mode(live_editor_enabled=True, workflow_enabled=True),
            EXPECTED_ALL_TOOLS,
        )
        self.assertEqual(len(tool_names_for_mode()), 15)
        self.assertEqual(len(tool_names_for_mode()), 15)
        self.assertEqual(len(tool_names_for_mode(live_editor_enabled=True)), 52)
        self.assertEqual(len(tool_names_for_mode(workflow_enabled=True)), 56)
        self.assertEqual(
            tool_names_for_mode(memory_enabled=True),
            QUERY_TOOL_NAMES + EXPECTED_MEMORY_TOOLS,
        )
        self.assertEqual(len(tool_names_for_mode(memory_enabled=True)), 29)
        self.assertEqual(
            len(tool_names_for_mode(live_editor_enabled=True, memory_enabled=True)),
            66,
        )
        self.assertEqual(
            len(tool_names_for_mode(workflow_enabled=True, memory_enabled=True)),
            70,
        )
        self.assertEqual(
            len(
                tool_names_for_mode(
                    live_editor_enabled=True,
                    workflow_enabled=True,
                    memory_enabled=True,
                )
            ),
            109,
        )

    def test_mcp_registration_and_editor_readers_remain_split(self) -> None:
        mcp_root = ROOT / "src" / "ue_agent_kit"
        self.assertNotIn("@server.tool", (mcp_root / "mcp_server.py").read_text(encoding="utf-8"))
        for filename in (
            "mcp_query_tools.py",
            "mcp_memory_tools.py",
            "mcp_live_tools.py",
            "mcp_live_action_tools.py",
            "mcp_realtime_tools.py",
            "mcp_workflow_tools.py",
        ):
            self.assertIn("@server.tool", (mcp_root / filename).read_text(encoding="utf-8"), filename)

        private_root = ROOT / "Plugin" / "UEAgentKit" / "Source" / "UEAgentKitEditor" / "Private"
        core = (private_root / "EditorBridge.cpp").read_text(encoding="utf-8")
        handlers = {
            "BuildStatusResult": "EditorBridgeStatusHandlers.cpp",
            "BuildOutputLogResult": "EditorBridgeDiagnosticHandlers.cpp",
            "BuildInspectAssetLiveResult": "EditorBridgeAssetHandlers.cpp",
            "BuildBlueprintGraphSelectionResult": "EditorBridgeGraphHandlers.cpp",
            "BuildBlueprintGraphLayoutPreflightResult": "EditorBridgeGraphHandlers.cpp",
            "BuildEditorContextResult": "EditorBridgeContextHandlers.cpp",
            "TryStartBatchTask": "EditorBridgeBatchTaskHandlers.cpp",
            "BuildBatchTaskStatusResult": "EditorBridgeBatchTaskHandlers.cpp",
            "BuildBatchTaskCancelResult": "EditorBridgeBatchTaskHandlers.cpp",
            "TryOpenAssetResult": "EditorBridgeNavigationHandlers.cpp",
            "TryCompileBlueprintResult": "EditorBridgeValidationHandlers.cpp",
            "TryStartAutomationTest": "EditorBridgeAutomationHandlers.cpp",
            "TrySaveAuthorizedAssetResult": "EditorBridgeSaveHandlers.cpp",
            "TryApplyAssetPropertyLiveResult": "EditorBridgeWriteHandlers.cpp",
            "TryUndoAssetPropertyLiveResult": "EditorBridgeWriteHandlers.cpp",
            "TryDiscardAssetPropertyLiveResult": "EditorBridgeWriteHandlers.cpp",
            "RevertLiveWriteTransaction": "EditorBridgeWriteHandlers.cpp",
        }
        for symbol, filename in handlers.items():
            self.assertNotIn(f"FUEAgentKitEditorBridge::{symbol}", core, symbol)
            self.assertIn(
                f"FUEAgentKitEditorBridge::{symbol}",
                (private_root / filename).read_text(encoding="utf-8"),
                filename,
            )
        manager_cpp = (private_root / "EditorBridgeBatchTaskManager.cpp").read_text(encoding="utf-8")
        for symbol in (
            "FBatchTaskManager::Tick",
            "FBatchTaskManager::StartScanCurrentWorld",
            "FBatchTaskManager::Status",
            "FBatchTaskManager::Cancel",
            "FBatchTaskManager::BuildSnapshot",
        ):
            self.assertIn(symbol, manager_cpp, symbol)
            self.assertNotIn(f"FUEAgentKitEditorBridge::{symbol}", manager_cpp, symbol)

    def test_registry_drives_live_methods_annotations_and_descriptors(self) -> None:
        names = [definition.name for definition in TOOL_REGISTRY]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(names), set(TOOL_DEFINITIONS_BY_NAME))
        self.assertEqual(
            [
                name
                for name in LIVE_EDITOR_METHODS
                if name not in replaced_tool_names() and not TOOL_DEFINITIONS_BY_NAME[name].requires_workflow
            ],
            [
                name
                for name in LIVE_EDITOR_TOOL_NAMES
                if name
                not in {
                    "ue_preview_blueprint_graph_layout",
                    # Read-only Action Registry search: it calls native.invoke
                    # directly, so it has no 1:1 bridge method of its own.
                    "ue_search_node_actions",
                    # Consolidated dispatcher: several bridge calls behind one tool.
                    "ue_pie",
                }
            ],
        )
        self.assertEqual(
            TOOL_DEFINITIONS_BY_NAME["ue_get_editor_context"].live_method,
            "editor.getEditorContext",
        )
        self.assertTrue(TOOL_DEFINITIONS_BY_NAME["ue_get_editor_context"].read_only)
        self.assertEqual(
            TOOL_DEFINITIONS_BY_NAME["ue_get_editor_context"].group,
            "realtime",
        )
        self.assertTrue(TOOL_DEFINITIONS_BY_NAME["ue_get_task_context"].read_only)
        self.assertEqual(TOOL_DEFINITIONS_BY_NAME["ue_get_task_context"].group, "query")
        self.assertIn("ue_get_task_context", tool_names_for_mode())
        self.assertEqual(TOOL_DEFINITIONS_BY_NAME["ue_get_task_context"].live_method, "")
        self.assertTrue(TOOL_DEFINITIONS_BY_NAME["ue_analyze_semantic_diff"].read_only)
        self.assertEqual(TOOL_DEFINITIONS_BY_NAME["ue_analyze_semantic_diff"].group, "query")
        self.assertEqual(TOOL_DEFINITIONS_BY_NAME["ue_analyze_semantic_diff"].live_method, "")
        for tool_name in ("ue_build_verification_plan", "ue_evaluate_trust_verdict"):
            with self.subTest(tool=tool_name):
                definition = TOOL_DEFINITIONS_BY_NAME[tool_name]
                self.assertTrue(definition.read_only)
                self.assertTrue(definition.idempotent)
                self.assertFalse(definition.destructive)
                self.assertEqual(definition.group, "query")
                self.assertEqual(definition.live_method, "")
                self.assertIn(tool_name, tool_names_for_mode())
        self.assertEqual(
            TOOL_DEFINITIONS_BY_NAME["ue_start_batch_task"].live_method,
            "editor.batchTask.start",
        )
        self.assertEqual(
            TOOL_DEFINITIONS_BY_NAME["ue_get_batch_task"].live_method,
            "editor.batchTask.status",
        )
        self.assertEqual(
            TOOL_DEFINITIONS_BY_NAME["ue_cancel_batch_task"].live_method,
            "editor.batchTask.cancel",
        )
        self.assertEqual(TOOL_DEFINITIONS_BY_NAME["ue_start_batch_task"].group, "realtime")
        self.assertEqual(TOOL_DEFINITIONS_BY_NAME["ue_get_batch_task"].group, "realtime")
        self.assertEqual(TOOL_DEFINITIONS_BY_NAME["ue_cancel_batch_task"].group, "realtime")
        self.assertTrue(TOOL_DEFINITIONS_BY_NAME["ue_get_batch_task"].read_only)
        self.assertFalse(TOOL_DEFINITIONS_BY_NAME["ue_start_batch_task"].read_only)
        self.assertFalse(TOOL_DEFINITIONS_BY_NAME["ue_cancel_batch_task"].read_only)
        self.assertNotIn("ue_get_editor_context", tool_names_for_mode(workflow_enabled=True))
        self.assertIn(
            "ue_get_editor_context",
            tool_names_for_mode(live_editor_enabled=True, workflow_enabled=True),
        )
        self.assertIn("ue_start_batch_task", tool_names_for_mode(live_editor_enabled=True, workflow_enabled=True))
        self.assertNotIn("ue_start_batch_task", tool_names_for_mode(workflow_enabled=True))
        self.assertEqual(
            [
                name
                for name in LIVE_EDITOR_TOOL_NAMES
                if name
                not in {
                    "ue_get_editor_context",
                    "ue_start_batch_task",
                    "ue_get_batch_task",
                    "ue_cancel_batch_task",
                    "ue_preview_blueprint_graph_layout",
                    "ue_search_node_actions",
                }
            ],
            [
                definition.name
                for definition in TOOL_REGISTRY
                if definition.group in {"live-read", "live-action"}
                and not definition.requires_workflow
                and not definition.experimental
                and definition.name not in replaced_tool_names()
                and definition.name not in {
                    "ue_preview_blueprint_graph_layout",
                    "ue_search_node_actions",
                }
            ],
        )
        descriptors = tool_descriptors_for_mode(
            live_editor_enabled=True,
            workflow_enabled=True,
        )
        self.assertEqual(
            [item["name"] for item in descriptors],
            [name for name in EXPECTED_ALL_TOOLS if name not in replaced_tool_names()],
        )
        self.assertTrue(TOOL_DEFINITIONS_BY_NAME["ue_get_asset_state"].read_only)
        self.assertTrue(TOOL_DEFINITIONS_BY_NAME["ue_patch"].destructive)
        self.assertTrue(TOOL_DEFINITIONS_BY_NAME["ue_apply_asset_property_live"].destructive)
        self.assertFalse(TOOL_DEFINITIONS_BY_NAME["ue_verify_live_write"].read_only)
        self.assertFalse(TOOL_DEFINITIONS_BY_NAME["ue_open_asset"].read_only)
        self.assertFalse(TOOL_DEFINITIONS_BY_NAME["ue_validate_folder"].destructive)
        self.assertTrue(TOOL_DEFINITIONS_BY_NAME["ue_save_authorized_asset"].destructive)
        self.assertTrue(TOOL_DEFINITIONS_BY_NAME["ue_memory_search"].read_only)
        self.assertTrue(TOOL_DEFINITIONS_BY_NAME["ue_memory_get"].read_only)
        self.assertFalse(TOOL_DEFINITIONS_BY_NAME["ue_memory_add_rule"].read_only)
        self.assertFalse(TOOL_DEFINITIONS_BY_NAME["ue_memory_validate"].destructive)
        memory_descriptors = tool_descriptors_for_mode(
            live_editor_enabled=False,
            workflow_enabled=False,
            memory_enabled=True,
        )
        self.assertEqual(
            [item["name"] for item in memory_descriptors],
            QUERY_TOOL_NAMES
            + [name for name in EXPECTED_MEMORY_TOOLS if name not in replaced_tool_names()],
        )

    def test_live_action_handlers_keep_bounded_execution_surface(self) -> None:
        private_root = ROOT / "Plugin" / "UEAgentKit" / "Source" / "UEAgentKitEditor" / "Private"
        navigation = (private_root / "EditorBridgeNavigationHandlers.cpp").read_text(encoding="utf-8")
        validation = (private_root / "EditorBridgeValidationHandlers.cpp").read_text(encoding="utf-8")
        automation = (private_root / "EditorBridgeAutomationHandlers.cpp").read_text(encoding="utf-8")
        save = (private_root / "EditorBridgeSaveHandlers.cpp").read_text(encoding="utf-8")
        core = (private_root / "EditorBridge.cpp").read_text(encoding="utf-8")
        live_write = (private_root / "EditorBridgeWriteHandlers.cpp").read_text(encoding="utf-8")
        live_common = (private_root / "LiveWriteOperationCommon.cpp").read_text(encoding="utf-8")
        live_registry = (private_root / "LiveWriteOperationRegistry.cpp").read_text(encoding="utf-8")
        live_property = (private_root / "LiveWritePropertyOperations.cpp").read_text(encoding="utf-8")
        live_material = (private_root / "LiveWriteMaterialOperations.cpp").read_text(encoding="utf-8")
        live_data_table = (private_root / "LiveWriteDataTableOperations.cpp").read_text(encoding="utf-8")
        live_modules = live_write + live_common + live_registry + live_property + live_material + live_data_table
        combined = navigation + validation + automation
        for forbidden in (
            "LoadObject",
            "StaticLoadObject",
            "UPackage::SavePackage",
            "SavePackage",
            "ConsoleCommand",
            "ProcessEvent",
            "CallFunctionByName",
        ):
            self.assertNotIn(forbidden, combined)
        for required in (
            "OpenEditorForAsset",
            "FindEditorForAsset",
            "SyncBrowserToObjects",
            "MoveViewportCamerasToActor",
            "CompileBlueprint",
            "ValidateAssetsWithSettings",
            "FPlatformProcess::CreateProc",
            "FPlatformProcess::TerminateProc",
            "UnrealEditor-Cmd.exe",
            "UEAgentKitAutomationChild",
            "Automation RunTests %s;Quit",
            "ReportExportPath",
            "FJsonSerializer::Deserialize",
            'TEXT("saved")',
        ):
            self.assertIn(required, combined)

        build_rules = (
            ROOT / "Plugin" / "UEAgentKit" / "Source" / "UEAgentKitEditor" / "UEAgentKitEditor.Build.cs"
        ).read_text(encoding="utf-8")
        plugin_descriptor = (ROOT / "Plugin" / "UEAgentKit" / "UEAgentKit.uplugin").read_text(encoding="utf-8")
        self.assertIn("UPackage::SavePackage", save)
        self.assertNotIn("SaveAll", save)
        self.assertNotIn("PromptForCheckoutAndSave", save)
        reference_helpers = live_property.split("bool SetAssetReferenceFromJson(", 1)[1]
        scalar_section = live_property.split("bool TryApplyScalarPropertyLive(", 1)[1].split(
            "bool TryApplyReferencePropertyLive(", 1
        )[0]
        # Reference verification is documented to load the target for class validation;
        # the scalar live-write path must remain free of arbitrary object loading.
        self.assertIn("StaticLoadObject", reference_helpers)
        self.assertIn("LoadObject<UClass>", reference_helpers)
        self.assertNotIn("LoadObject", scalar_section)
        self.assertNotIn("StaticLoadObject", scalar_section)
        self.assertNotIn("SavePackage", live_modules)
        live_write_frame = (private_root / "LiveWriteTransaction.cpp").read_text(encoding="utf-8")
        self.assertIn("FScopedTransaction", live_write_frame)
        self.assertIn("Asset->Modify()", live_write_frame)
        self.assertIn("MarkPackageDirty", live_write_frame)
        self.assertIn("CaptureSnapshot", live_write_frame)
        self.assertIn("IO->RestoreSnapshot()", live_write_frame)
        self.assertIn("IO->NotifyRestored()", live_write_frame)
        self.assertIn("IO->NotifyChanged()", live_write_frame)
        self.assertIn("Property->ArrayDim != 1", live_property)
        self.assertIn("Live Editor writes do not support native fixed-array properties.", live_property)
        self.assertIn("RunLiveWriteTransaction", live_modules)
        # The per-target change notification policy lives in the handler IO classes:
        # scalar/reference/structured notify via PostEditChangeProperty, material
        # parameters via the Material Editing Library (which already marks Dirty and
        # refreshes the material instance).
        self.assertIn("PostEditChangeProperty", live_property)
        self.assertIn("TryApplyMaterialParameterLive", live_material)
        self.assertIn("SetMaterialInstanceScalarParameterValue", live_material)
        self.assertIn("SetMaterialInstanceStaticSwitchParameterValue", live_material)
        self.assertIn("live-editor-write-material-parameter-not-found", live_material)
        self.assertIn("TryApplyDataTableLive", live_data_table)
        self.assertIn("DataTable->AddRow", live_data_table)
        self.assertIn("live-editor-write-data-table-row-not-found", live_data_table)
        self.assertIn("FLiveWriteOperationRegistry::Get()", live_write)
        self.assertNotIn("Operation.Equals(TEXT(", live_write)
        self.assertEqual(
            live_property.count("Registry.Register({TEXT(")
            + live_material.count("Registry.Register({TEXT(")
            + live_data_table.count("Registry.Register({TEXT("),
            12,
        )
        self.assertIn("RegisterPropertyLiveWriteOperations", live_registry)
        self.assertIn("RegisterMaterialLiveWriteOperations", live_registry)
        self.assertIn("RegisterDataTableLiveWriteOperations", live_registry)
        public_root = ROOT / "Plugin" / "UEAgentKit" / "Source" / "UEAgentKitEditor" / "Public"
        registry_header = (private_root / "LiveWriteOperationRegistry.h").read_text(encoding="utf-8")
        bridge_header = (public_root / "EditorBridge.h").read_text(encoding="utf-8")
        bridge_core = (private_root / "EditorBridge.cpp").read_text(encoding="utf-8")
        self.assertIn("TSharedPtr<FJsonObject> Target", registry_header)
        self.assertIn("TArray<FString> RequiredTargetFields", registry_header)
        self.assertIn('TryGetField(TEXT("target"))', bridge_core)
        bridge_status = (private_root / "EditorBridgeStatusHandlers.cpp").read_text(encoding="utf-8")
        self.assertIn('SetStringField(TEXT("developmentLine"), DevelopmentLine)', bridge_status)
        self.assertIn('TEXT("propertyPath")', bridge_core)
        apply_declaration = bridge_header.split("bool TryApplyAssetPropertyLiveResult(", 1)[1].split(");", 1)[0]
        self.assertIn("const TSharedPtr<FJsonObject>& Target", apply_declaration)
        self.assertNotIn("const FString& PropertyPath", apply_declaration)
        self.assertNotIn("const FString& ParameterName", apply_declaration)
        self.assertNotIn("const FString& RowName", apply_declaration)
        # Keep the live-write handler bounded while allowing the exact
        # transaction-chain safety guards and the transactionId plumbing for
        # retained Material/DataTable fast verify.  The per-asset read logic
        # itself lives in EditorBridgeRetainedLiveWrite.cpp (asserted read-only
        # by test_live_fast_verify_contract), so only the dispatch grows here.
        self.assertLess(len(live_write), 24700)

        # Explicit Undo/Discard must reuse the committed Editor transaction and the
        # retained pre-write snapshot; it must never save the package.
        self.assertIn("GEditor->UndoTransaction", live_write)
        self.assertIn("GetUndoContext(false)", live_write)
        self.assertIn("FLiveWriteTransactionRecord", live_write)
        self.assertIn("LiveWriteTransactionRecords", live_write)
        self.assertIn("TMap<FString, TMap<FGuid", bridge_header)
        self.assertIn("live-editor-write-undo-not-found", live_write)
        self.assertIn("live-editor-write-undo-stack-mismatch", live_write)
        self.assertIn("live-editor-write-undo-package-saved", live_write)
        self.assertIn("live-editor-write-undo-session-mismatch", live_write)
        self.assertIn("live-editor-write-undo-target-changed", live_write)
        self.assertIn("live-editor-write-undo-failed", live_write)
        self.assertIn("live-editor-write-undo-verify-failed", live_write)
        self.assertIn("Record->AfterValue", live_write)
        self.assertNotIn("SavePackage", live_write)
        noop_branch = live_write_frame.split("IO->SemanticEqual(BeforeValue, AfterValue))", 1)[
            1
        ]  # A no-op must restore the captured snapshot before restoring the Dirty flag
        # and cancelling the transaction, because the apply path may already have
        # cleared and rebuilt containers or parameter entries for identical values.
        self.assertLess(
            noop_branch.index("IO->RestoreSnapshot()"),
            noop_branch.index("Transaction.Cancel()"),
        )
        self.assertLess(
            noop_branch.index("Context.Package->SetDirtyFlag(bPackageDirtyBefore)"),
            noop_branch.index("Transaction.Cancel()"),
        )
        self.assertIn('"DataValidation"', build_rules)
        self.assertIn('"Name": "DataValidation"', plugin_descriptor)

        # The aggregated Editor Context handler must remain read-only: it may only
        # compose existing builders and bounded log queries, never load, save,
        # modify selection, execute commands, or expose arbitrary paths.
        context_handler = (private_root / "EditorBridgeContextHandlers.cpp").read_text(encoding="utf-8")
        for forbidden in (
            "LoadObject",
            "StaticLoadObject",
            "UPackage::SavePackage",
            "SavePackage",
            "ConsoleCommand",
            "ProcessEvent",
            "CallFunctionByName",
            "SetSelected",
            "ClearSelection",
            "MarkPackageDirty",
            "FScopedTransaction",
        ):
            self.assertNotIn(forbidden, context_handler)
        for required in (
            "BuildStatusResult",
            "BuildCurrentLevelResult",
            "BuildSelectionResult",
            "BuildOpenAssetsResult",
            "BuildDirtyAssetsResult",
            "BuildBlueprintGraphSelectionResult",
            "BuildCompileErrorsResult",
            "BuildOutputLogResult",
            "durationMs",
            "stageDurationsMs",
            "nextActions",
        ):
            self.assertIn(required, context_handler)

        # The Batch Task manager and its scan handler must remain read-only and
        # frame-stepped: bounded actor/component limits, progress, cancel, and
        # world/session invalidation, with no asset loading, save, or selection.
        batch_manager = (private_root / "EditorBridgeBatchTaskManager.cpp").read_text(encoding="utf-8")
        batch_handlers = (private_root / "EditorBridgeBatchTaskHandlers.cpp").read_text(encoding="utf-8")
        batch_manager_header = (private_root / "EditorBridgeBatchTaskManager.h").read_text(encoding="utf-8")
        for forbidden in (
            "LoadObject",
            "StaticLoadObject",
            "UPackage::SavePackage",
            "SavePackage",
            "ConsoleCommand",
            "ProcessEvent",
            "CallFunctionByName",
            "SetSelected",
            "ClearSelection",
            "MarkPackageDirty",
            "FScopedTransaction",
        ):
            self.assertNotIn(forbidden, batch_manager + batch_handlers)
        for required in (
            "World->GetLevels()",
            "TWeakObjectPtr<ULevel>",
            "GetComponents()",
            "MaxActorSlotsPerTick",
            "MaxTickBudgetSeconds",
            "MaxDetailPageItems",
            "IsValid(Actor)",
            "live-editor-batch-task-world-invalidated",
            "live-editor-batch-task-timeout",
            "completedPercent",
            "estimatedRemainingSeconds",
            "bActorLimitReached",
            "ComponentLimitActorCount",
            "MaxDetailedActors",
            "MaxActorClassesReported",
            "MaxConcurrentTasks",
            "live-editor-batch-task-busy",
            "live-editor-batch-task-not-found",
            'TEXT("scanCurrentWorld")',
            "IsSafeTaskId",
        ):
            self.assertIn(required, batch_manager + batch_handlers + batch_manager_header)
        self.assertNotIn("TArray<AActor*>", batch_manager_header)
        self.assertNotIn("TActorIterator", batch_manager)
        for method in (
            "editor.batchTask.start",
            "editor.batchTask.status",
            "editor.batchTask.cancel",
        ):
            self.assertIn(f'TEXT("{method}")', core)
            self.assertNotIn(f'TEXT("{method}")', batch_manager + batch_handlers)

        # Change Sets are journaled under the fixed Work Root and must never accept
        # client-supplied paths, shell, Python, Console, SQL, or arbitrary writes.
        change_set_module = (ROOT / "src" / "ue_agent_kit" / "change_sets.py").read_text(encoding="utf-8")
        for forbidden in (
            "subprocess",
            "os.system",
            "shell=True",
            "sqlite3",
            "eval(",
            "exec(",
            "Path(",
            "open(",
            "resolve(",
        ):
            self.assertNotIn(forbidden, change_set_module)
        for required in (
            "ChangeSetError",
            "MAX_CHANGE_SETS",
            "MAX_CHANGE_SET_RECEIPTS",
            "MAX_CHANGE_SET_ID_LENGTH",
            "serialize_change_set_record",
            "deserialize_change_set_record",
            "validate_change_set_id",
            "change-set-invalid",
            "register_change_set_tools",
            "ue_create_change_set",
            "ue_get_change_set",
            "workflow_service.create_change_set",
            "workflow_service.get_change_set",
        ):
            self.assertIn(required, change_set_module)
        workflow_module = (ROOT / "src" / "ue_agent_kit" / "mcp_workflow_tools.py").read_text(encoding="utf-8")
        self.assertEqual(
            workflow_module.count('change_set_id: str = ""'),
            8,
        )
        workflow_service_module = (ROOT / "src" / "ue_agent_kit" / "agent_workflow.py").read_text(encoding="utf-8")
        for code in (
            "change-set-not-found",
            "change-set-full",
            "change-set-transaction-not-member",
        ):
            self.assertIn(code, workflow_service_module)
        self.assertIn("_load_change_set_journal", workflow_service_module)

    def test_risk_tiers_are_valid_and_surfaced_in_descriptors(self) -> None:
        for definition in TOOL_REGISTRY:
            self.assertIn(definition.risk_tier, {"R0", "R1", "R2", "R3"}, definition.name)
        descriptors = tool_descriptors_for_mode(
            live_editor_enabled=True,
            workflow_enabled=True,
            memory_enabled=True,
            source_control_enabled=True,
        )
        by_name = {item["name"]: item for item in descriptors}
        self.assertEqual(by_name["ue_get_capabilities"]["riskTier"], "R0")
        self.assertEqual(by_name["ue_asset_property"]["riskTier"], "R1")
        self.assertEqual(by_name["ue_datatable"]["riskTier"], "R2")
        self.assertEqual(by_name["ue_blueprint_edit"]["riskTier"], "R3")
        self.assertEqual(by_name["ue_source_control_prepare_write"]["riskTier"], "R3")
        self.assertEqual(TOOL_DEFINITIONS_BY_NAME["ue_save_authorized_asset"].risk_tier, "R3")
        self.assertEqual(TOOL_DEFINITIONS_BY_NAME["ue_patch"].risk_tier, "R2")
        self.assertTrue(TOOL_DEFINITIONS_BY_NAME["ue_save_blueprint_patch_experimental"].destructive)
        self.assertTrue(TOOL_DEFINITIONS_BY_NAME["ue_set_niagara_module_input"].requires_workflow)

    def test_experimental_blueprint_tools_registered_in_single_source_of_truth(self) -> None:
        from ue_agent_kit.tool_registry import tool_names_for_mode

        expected = {
            "ue_apply_blueprint_graph_layout_experimental": ("R2", True, False),
            "ue_save_blueprint_graph_layout_experimental": ("R3", True, False),
            "ue_focus_blueprint_graph": ("R0", False, True),
            "ue_preview_blueprint_patch_experimental": ("R0", False, True),
            "ue_apply_blueprint_patch_experimental": ("R2", False, True),
            "ue_save_blueprint_patch_experimental": ("R3", False, True),
        }
        default_names = set(tool_names_for_mode(live_editor_enabled=True, workflow_enabled=True))
        both_names = set(
            tool_names_for_mode(
                live_editor_enabled=True,
                workflow_enabled=True,
                experimental_graph_layout_apply=True,
                experimental_graphpatch_edit=True,
            )
        )
        descriptors = tool_descriptors_for_mode(
            live_editor_enabled=True,
            workflow_enabled=True,
            experimental_graph_layout_apply=True,
            experimental_graphpatch_edit=True,
        )
        by_name = {item["name"]: item for item in descriptors}
        for name, (tier, is_layout, is_patch) in expected.items():
            definition = TOOL_DEFINITIONS_BY_NAME[name]
            self.assertTrue(definition.experimental)
            self.assertEqual(definition.risk_tier, tier)
            self.assertNotIn(name, default_names)
            self.assertIn(name, both_names)
            self.assertTrue(by_name[name]["experimental"])
            self.assertEqual(by_name[name]["riskTier"], tier)
            layout_only = set(
                tool_names_for_mode(
                    live_editor_enabled=True,
                    experimental_graph_layout_apply=True,
                )
            )
            patch_only = set(
                tool_names_for_mode(
                    live_editor_enabled=True,
                    experimental_graphpatch_edit=True,
                )
            )
            self.assertEqual(name in layout_only, is_layout)
            self.assertEqual(name in patch_only, is_patch)


if __name__ == "__main__":
    unittest.main()

"""Unit tests for Phase P0-A World/HLOD MCP facades (ue_world & ue_world_edit)."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ue_agent_kit.editor_bridge import LiveEditorError  # noqa: E402
from ue_agent_kit.tool_registry import (  # noqa: E402
    TOOL_DEFINITIONS_BY_NAME,
    consolidated_tool_names_for_mode,
)
from ue_agent_kit.world_tools import (  # noqa: E402
    WORLD_APPLY_EDIT_METHOD,
    WORLD_EDIT_TOOL_NAME,
    WORLD_INSPECT_METHOD,
    WORLD_INSPECT_TOOL_NAME,
    WORLD_PREVIEW_EDIT_METHOD,
    WORLD_SAVE_METHOD,
    _save_confirmation_phrase,
    register_world_edit_tools,
    register_world_read_tools,
)


class _DummyServer:
    def __init__(self) -> None:
        self.tools: dict[str, Any] = {}

    def tool(self, *, name: str, description: str, annotations: Any) -> Any:
        def _decorator(fn: Any) -> Any:
            self.tools[name] = fn
            return fn

        return _decorator


class _DummyLiveEditorService:
    def __init__(self, responses: dict[str, Any] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.timeouts: list[float | None] = []
        self.responses = responses or {}
        self.raise_error: LiveEditorError | None = None

    def call_method(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        payload = params or {}
        self.calls.append((method, payload))
        self.timeouts.append(timeout_seconds)
        if self.raise_error is not None:
            raise self.raise_error
        val = self.responses.get(method)
        if callable(val):
            return val(payload)
        if isinstance(val, dict):
            return dict(val)
        return {"ok": True, "method": method, "params": payload}


def _dummy_error(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": False, "error": {"code": code, "message": message}}
    if details:
        out["error"]["details"] = details
    return out


def _make_annotations(**kwargs: Any) -> dict[str, Any]:
    return dict(kwargs)


class WorldToolsTests(unittest.TestCase):
    def _setup_tools(
        self,
        *,
        responses: dict[str, Any] | None = None,
        allow_roots: tuple[str, ...] = ("/Game",),
        commit_enabled: bool = True,
    ) -> tuple[_DummyServer, _DummyLiveEditorService]:
        server = _DummyServer()
        live = _DummyLiveEditorService(responses=responses)
        workflow = types.SimpleNamespace(
            policy=types.SimpleNamespace(allow_roots=allow_roots),
            config=types.SimpleNamespace(commit_enabled=commit_enabled),
        )
        register_world_read_tools(
            server=server,
            live_editor_service=live,
            read_annotations=_make_annotations(readOnlyHint=True),
            error_response=_dummy_error,
        )
        register_world_edit_tools(
            server=server,
            live_editor_service=live,
            workflow_service=workflow,
            tool_annotations_type=_make_annotations,
            error_response=_dummy_error,
        )
        return server, live

    def test_registry_entries_and_tiers(self) -> None:
        self.assertIn(WORLD_INSPECT_TOOL_NAME, TOOL_DEFINITIONS_BY_NAME)
        self.assertIn(WORLD_EDIT_TOOL_NAME, TOOL_DEFINITIONS_BY_NAME)
        self.assertEqual(TOOL_DEFINITIONS_BY_NAME[WORLD_INSPECT_TOOL_NAME].group, "live-read")
        self.assertEqual(TOOL_DEFINITIONS_BY_NAME[WORLD_INSPECT_TOOL_NAME].risk_tier, "R0")
        self.assertEqual(TOOL_DEFINITIONS_BY_NAME[WORLD_EDIT_TOOL_NAME].group, "live-action")
        self.assertEqual(TOOL_DEFINITIONS_BY_NAME[WORLD_EDIT_TOOL_NAME].risk_tier, "R3")
        self.assertTrue(TOOL_DEFINITIONS_BY_NAME[WORLD_EDIT_TOOL_NAME].requires_workflow)

        live_only = consolidated_tool_names_for_mode(live_editor_enabled=True, workflow_enabled=False)
        self.assertIn(WORLD_INSPECT_TOOL_NAME, live_only)
        self.assertNotIn(WORLD_EDIT_TOOL_NAME, live_only)

        live_write = consolidated_tool_names_for_mode(live_editor_enabled=True, workflow_enabled=True)
        self.assertIn(WORLD_INSPECT_TOOL_NAME, live_write)
        self.assertIn(WORLD_EDIT_TOOL_NAME, live_write)

    def test_ue_world_read_actions_and_validation(self) -> None:
        server, live = self._setup_tools()
        ue_world = server.tools[WORLD_INSPECT_TOOL_NAME]

        res = ue_world(action="list_maps", path_prefix="/Game/Maps", include_references=True, limit=25)
        self.assertTrue(res["ok"])
        method, params = live.calls[-1]
        self.assertEqual(method, WORLD_INSPECT_METHOD)
        self.assertEqual(params["action"], "list_maps")
        self.assertEqual(params["pathPrefix"], "/Game/Maps")
        self.assertTrue(params["includeReferences"])
        self.assertEqual(params["limit"], 25)

        res = ue_world(
            action="inspect_level_instances",
            map_path="/Game/Maps/OpenV1.OpenV1",
            behavior_filter="Embedded",
            include_nested=True,
            max_depth=3,
        )
        self.assertTrue(res["ok"])
        _, params = live.calls[-1]
        self.assertEqual(params["mapPath"], "/Game/Maps/OpenV1.OpenV1")
        self.assertEqual(params["behaviorFilter"], "Embedded")
        self.assertTrue(params["includeNested"])
        self.assertEqual(params["maxDepth"], 3)

        bad_engine = ue_world(action="inspect_world", map_path="/Engine/Maps/Entry")
        self.assertFalse(bad_engine["ok"])
        self.assertEqual(bad_engine["error"]["code"], "world-invalid-parameters")

        bad_action = ue_world(action="does_not_exist")
        self.assertFalse(bad_action["ok"])
        self.assertEqual(bad_action["error"]["code"], "world-unsupported-action")

    def test_ue_world_edit_preview_and_apply_routing(self) -> None:
        server, live = self._setup_tools()
        ue_world_edit = server.tools[WORLD_EDIT_TOOL_NAME]

        # Dry run routes to editor.world.previewEdit
        ue_world_edit(
            action="configure_world_partition",
            dry_run=True,
            map_path="/Game/Maps/Sub01",
            enable_streaming=True,
            default_hlod_layer="/Game/HLOD/HLOD_L0.HLOD_L0",
            partitions=[{"action": "upsert", "name": "MainGrid", "cellSize": 25600, "loadingRange": 51200}],
        )
        method, params = live.calls[-1]
        self.assertEqual(method, WORLD_PREVIEW_EDIT_METHOD)
        self.assertEqual(params["action"], "configure_world_partition")
        self.assertEqual(params["defaultHLODLayer"], "/Game/HLOD/HLOD_L0.HLOD_L0")
        self.assertTrue(params["enableStreaming"])

        # Apply routes to editor.world.applyEdit and supports clearing HLOD layer
        ue_world_edit(
            action="configure_world_partition",
            dry_run=False,
            map_path="/Game/Maps/Sub01",
            clear_default_hlod_layer=True,
        )
        method, params = live.calls[-1]
        self.assertEqual(method, WORLD_APPLY_EDIT_METHOD)
        self.assertIsNone(params["defaultHLODLayer"])

    def test_ue_world_edit_batch_and_level_instances(self) -> None:
        server, live = self._setup_tools()
        ue_world_edit = server.tools[WORLD_EDIT_TOOL_NAME]

        ue_world_edit(
            action="batch_edit_level_instances",
            map_path="/Game/Maps/Container",
            world_asset_contains="/Game/Maps/Sub",
            runtime_behavior="Standalone",
            hlod_layer="/Game/HLOD/HLOD_Sub.HLOD_Sub",
        )
        method, params = live.calls[-1]
        self.assertEqual(method, WORLD_APPLY_EDIT_METHOD)
        self.assertEqual(params["runtimeBehavior"], "Standalone")
        self.assertEqual(params["hlodLayer"], "/Game/HLOD/HLOD_Sub.HLOD_Sub")

        ue_world_edit(
            action="batch_configure_maps",
            dry_run=True,
            source_map_path="/Game/Maps/Container",
            discover_sublevels=True,
            path_prefix="/Game/Maps/Subs",
            world_partition={"defaultHLODLayer": "/Game/HLOD/HLOD_L0.HLOD_L0"},
        )
        method, params = live.calls[-1]
        self.assertEqual(method, WORLD_PREVIEW_EDIT_METHOD)
        self.assertTrue(params["discoverSublevels"])
        self.assertEqual(params["sourceMapPath"], "/Game/Maps/Container")

    def test_ue_world_edit_enforces_write_policy_allow_roots(self) -> None:
        server, _ = self._setup_tools(allow_roots=("/Game/AllowedMaps",))
        ue_world_edit = server.tools[WORLD_EDIT_TOOL_NAME]

        res = ue_world_edit(
            action="set_world_settings",
            map_path="/Game/OtherMaps/Forbidden",
            properties={"KillZ": -5000.0},
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"]["code"], "world-policy-root-rejected")

    def test_ue_world_edit_save_map_requires_exact_confirmation_and_commit_gate(self) -> None:
        dirty_packages = ["/Game/Maps/Sub01", "/Game/__ExternalActors__/Maps/Container/A/BC/DEF"]

        def _save_handler(params: dict[str, Any]) -> dict[str, Any]:
            if params.get("dryRun"):
                return {
                    "action": "save-world-packages",
                    "dryRun": True,
                    "saved": False,
                    "dirtyPackageCount": len(dirty_packages),
                    "packages": [{"packageName": p} for p in dirty_packages],
                }
            return {
                "action": "save-world-packages",
                "dryRun": False,
                "saved": True,
                "savedPackageCount": len(dirty_packages),
            }

        server, live = self._setup_tools(responses={WORLD_SAVE_METHOD: _save_handler}, commit_enabled=True)
        ue_world_edit = server.tools[WORLD_EDIT_TOOL_NAME]

        # Preview returns requiredConfirmation
        preview = ue_world_edit(action="save_map", dry_run=True, map_path="/Game/Maps/Sub01")
        expected = _save_confirmation_phrase(dirty_packages)
        self.assertEqual(preview["requiredConfirmation"], expected)
        self.assertFalse(preview["saved"])

        # Wrong confirmation is refused before real save
        bad = ue_world_edit(action="save_map", dry_run=False, map_path="/Game/Maps/Sub01", confirmation="WRONG")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["error"]["code"], "world-save-confirmation-mismatch")

        # Exact confirmation executes save
        ok = ue_world_edit(action="save_map", dry_run=False, map_path="/Game/Maps/Sub01", confirmation=expected)
        self.assertTrue(ok["saved"])
        self.assertEqual(live.calls[-1][0], WORLD_SAVE_METHOD)
        self.assertFalse(live.calls[-1][1]["dryRun"])

        # commit_enabled=False refuses explicit save
        ro_server, _ = self._setup_tools(responses={WORLD_SAVE_METHOD: _save_handler}, commit_enabled=False)
        refused = ro_server.tools[WORLD_EDIT_TOOL_NAME](
            action="save_map",
            dry_run=False,
            map_path="/Game/Maps/Sub01",
            confirmation=expected,
        )
        self.assertFalse(refused["ok"])
        self.assertEqual(refused["error"]["code"], "commit-tools-disabled")

    def test_p0b_world_read_query_and_inspect_actor_and_wp_cells(self) -> None:
        server, live = self._setup_tools()
        ue_world = server.tools[WORLD_INSPECT_TOOL_NAME]

        res = ue_world(
            action="inspect_world_partition",
            map_path="/Game/Maps/OpenWorld",
            include_cells=True,
            include_actor_descs=True,
            cell_limit=150,
            offset=10,
            limit=50,
        )
        self.assertTrue(res["ok"])
        _, params = live.calls[-1]
        self.assertTrue(params["includeCells"])
        self.assertTrue(params["includeActorDescs"])
        self.assertEqual(params["cellLimit"], 150)

        res = ue_world(
            action="query_actors",
            map_path="/Game/Maps/OpenWorld",
            class_filter="StaticMeshActor",
            folder_prefix="Props/",
            data_layer="DL_Gameplay",
            hlod_layer="<default>",
            bounds_min={"x": 0.0, "y": 0.0, "z": -500.0},
            bounds_max={"x": 10000.0, "y": 10000.0, "z": 5000.0},
            property_filter={"path": "bHidden", "equals": False},
            include_unloaded=True,
        )
        self.assertTrue(res["ok"])
        _, params = live.calls[-1]
        self.assertEqual(params["classFilter"], "StaticMeshActor")
        self.assertEqual(params["folderPrefix"], "Props/")
        self.assertEqual(params["dataLayer"], "DL_Gameplay")
        self.assertEqual(params["boundsMax"]["x"], 10000.0)

        res = ue_world(
            action="inspect_actor",
            actor_label="HeroCube",
            load_temporarily=True,
            include_all_properties=True,
            component_name="StaticMeshComponent0",
        )
        self.assertTrue(res["ok"])
        _, params = live.calls[-1]
        self.assertEqual(params["actorLabel"], "HeroCube")
        self.assertTrue(params["loadTemporarily"])
        self.assertEqual(params["componentName"], "StaticMeshComponent0")

        missing_sel = ue_world(action="inspect_actor")
        self.assertFalse(missing_sel["ok"])
        self.assertEqual(missing_sel["error"]["code"], "world-invalid-parameters")

    def test_p0b_map_lifecycle_and_template_policy(self) -> None:
        server, live = self._setup_tools(allow_roots=("/Game/TestMaps",))
        ue_world_edit = server.tools[WORLD_EDIT_TOOL_NAME]

        # Engine OpenWorld template allowed as read-only template source
        res = ue_world_edit(
            action="create_map",
            dry_run=True,
            map_path="/Game/TestMaps/OW_New",
            template_map_path="/Engine/Maps/Templates/OpenWorld",
        )
        self.assertTrue(res["ok"])
        method, params = live.calls[-1]
        self.assertEqual(method, WORLD_PREVIEW_EDIT_METHOD)
        self.assertEqual(params["templateMapPath"], "/Engine/Maps/Templates/OpenWorld")

        # Non-template /Engine path rejected
        bad_tpl = ue_world_edit(
            action="create_map",
            map_path="/Game/TestMaps/OW_Bad",
            template_map_path="/Engine/Maps/Entry",
        )
        self.assertFalse(bad_tpl["ok"])
        self.assertEqual(bad_tpl["error"]["code"], "world-invalid-parameters")

        # duplicate_map enforces WritePolicy on dest_map_path
        bad_dest = ue_world_edit(
            action="duplicate_map",
            source_map_path="/Game/TestMaps/OW_New",
            dest_map_path="/Game/OtherMaps/ForbiddenCopy",
        )
        self.assertFalse(bad_dest["ok"])
        self.assertEqual(bad_dest["error"]["code"], "world-policy-root-rejected")

        ok_dup = ue_world_edit(
            action="duplicate_map",
            source_map_path="/Game/TestMaps/OW_New",
            dest_map_path="/Game/TestMaps/OW_Copy",
            duplicate_hlod_layers=True,
        )
        self.assertTrue(ok_dup["ok"])
        _, params = live.calls[-1]
        self.assertEqual(params["destMapPath"], "/Game/TestMaps/OW_Copy")
        self.assertTrue(params["duplicateHlodLayers"])

    def test_p0b_actors_datalayers_and_sublevels_routing(self) -> None:
        server, live = self._setup_tools()
        ue_world_edit = server.tools[WORLD_EDIT_TOOL_NAME]

        res = ue_world_edit(
            action="spawn_actor",
            actor_class="StaticMeshActor",
            label="TestMesh",
            static_mesh="/Engine/BasicShapes/Cube.Cube",
            materials=[{"slot_index": 0, "material_path": "/Engine/BasicShapes/BasicShapeMaterial"}],
            transform={"location": {"x": 100.0, "y": 200.0, "z": 0.0}},
            is_spatially_loaded=True,
            include_in_hlod=True,
        )
        self.assertTrue(res["ok"])
        _, params = live.calls[-1]
        self.assertEqual(params["actorClass"], "StaticMeshActor")
        self.assertEqual(params["materials"][0]["slotIndex"], 0)
        self.assertEqual(params["materials"][0]["materialPath"], "/Engine/BasicShapes/BasicShapeMaterial")

        res = ue_world_edit(
            action="batch_edit_actors",
            dry_run=True,
            filters={"class_filter": "StaticMeshActor", "folder_prefix": "Props/", "include_unloaded": True},
            hlod_layer="/Game/HLOD/HLOD_L0.HLOD_L0",
            include_in_hlod=False,
        )
        self.assertTrue(res["ok"])
        method, params = live.calls[-1]
        self.assertEqual(method, WORLD_PREVIEW_EDIT_METHOD)
        self.assertEqual(params["classFilter"], "StaticMeshActor")
        self.assertTrue(params["includeUnloaded"])

        bad_filter = ue_world_edit(
            action="batch_edit_actors",
            filters={"unknown_key": 123},
            include_in_hlod=True,
        )
        self.assertFalse(bad_filter["ok"])
        self.assertEqual(bad_filter["error"]["code"], "world-invalid-parameters")

        res = ue_world_edit(
            action="manage_data_layer",
            mode="create",
            asset_path="/Game/DataLayers/DL_Env",
            data_layer_type="Runtime",
            initial_runtime_state="Activated",
        )
        self.assertTrue(res["ok"])
        _, params = live.calls[-1]
        self.assertEqual(params["dataLayerType"], "Runtime")
        self.assertEqual(params["initialRuntimeState"], "Activated")

        res = ue_world_edit(
            action="assign_data_layers",
            mode="add",
            data_layers=["/Game/DataLayers/DL_Env"],
            filters={"folder_prefix": "Props/"},
        )
        self.assertTrue(res["ok"])
        _, params = live.calls[-1]
        self.assertEqual(params["dataLayers"], ["/Game/DataLayers/DL_Env"])
        self.assertEqual(params["folderPrefix"], "Props/")

        res = ue_world_edit(
            action="manage_sublevel",
            mode="create",
            sublevel_path="/Game/Maps/SubClassic",
            streaming_class="AlwaysLoaded",
        )
        self.assertTrue(res["ok"])
        _, params = live.calls[-1]
        self.assertEqual(params["sublevelPath"], "/Game/Maps/SubClassic")
        self.assertEqual(params["streamingClass"], "AlwaysLoaded")

        res = ue_world_edit(
            action="release_external_actors",
            map_path="/Game/Maps/OpenWorld",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(live.calls[-1][1]["action"], "release_external_actors")

    def test_p1_analyze_hlod_routing_and_validation(self) -> None:
        server, live = self._setup_tools()
        ue_world = server.tools[WORLD_INSPECT_TOOL_NAME]

        res = ue_world(
            action="analyze_hlod",
            map_path="/Game/Maps/OpenWorld",
            hlod_layer="HLOD_L0",
            data_layer="DL_Env",
            cross_cell_threshold=2.0,
            max_inspect_load_count=64,
            offset=0,
            limit=50,
        )
        self.assertTrue(res["ok"])
        method, params = live.calls[-1]
        self.assertEqual(method, WORLD_INSPECT_METHOD)
        self.assertEqual(params["action"], "analyze_hlod")
        self.assertEqual(params["hlodLayer"], "HLOD_L0")
        self.assertEqual(params["dataLayer"], "DL_Env")
        self.assertEqual(params["crossCellThreshold"], 2.0)
        self.assertEqual(params["maxInspectLoadCount"], 64)

        bad_threshold = ue_world(action="analyze_hlod", cross_cell_threshold=0.5)
        self.assertFalse(bad_threshold["ok"])
        self.assertEqual(bad_threshold["error"]["code"], "world-invalid-parameters")

    def test_live_bridge_call_method_timeout_error_and_label_fallback(self) -> None:
        server, live = self._setup_tools()
        ue_world = server.tools[WORLD_INSPECT_TOOL_NAME]
        ue_world_edit = server.tools[WORLD_EDIT_TOOL_NAME]

        # Heavy actions must use >= 120s timeout so real Open World OFPA ops never hit 2s default.
        ue_world_edit(
            action="duplicate_map",
            source_map_path="/Game/Maps/OpenWorld",
            dest_map_path="/Game/Maps/OpenWorld_Copy",
        )
        self.assertGreaterEqual(live.timeouts[-1] or 0.0, 120.0)

        # add_level_instance and spawn_actor accept actor_label as fallback for label.
        ue_world_edit(
            action="add_level_instance",
            world_asset="/Game/Maps/SubA",
            actor_label="LI_FallbackLabel",
        )
        self.assertEqual(live.calls[-1][1]["label"], "LI_FallbackLabel")

        ue_world_edit(
            action="spawn_actor",
            actor_class="/Script/Engine.StaticMeshActor",
            actor_label="Actor_FallbackLabel",
        )
        self.assertEqual(live.calls[-1][1]["label"], "Actor_FallbackLabel")

        # LiveEditorError has str(exc), not .message — both facades must return structured error dicts.
        live.raise_error = LiveEditorError("world-invalid-parameters", "Bridge rejected request.")
        read_err = ue_world(action="inspect_world")
        self.assertFalse(read_err["ok"])
        self.assertEqual(read_err["error"]["code"], "world-invalid-parameters")
        self.assertIn("Bridge rejected request.", read_err["error"]["message"])

        edit_err = ue_world_edit(action="set_world_settings", properties={"KillZ": -5000})
        self.assertFalse(edit_err["ok"])
        self.assertEqual(edit_err["error"]["code"], "world-invalid-parameters")
        self.assertIn("Bridge rejected request.", edit_err["error"]["message"])

    def test_write_policy_supports_dict_shaped_allow_roots(self) -> None:
        from types import SimpleNamespace

        from ue_agent_kit.world_tools import WorldToolError, _check_write_policy_path

        wf_dict = SimpleNamespace(policy={"allowRoots": ["/Game/AllowedMaps"]})
        _check_write_policy_path(wf_dict, "/Game/AllowedMaps/Sub01", "map_path")
        with self.assertRaises(WorldToolError) as ctx:
            _check_write_policy_path(wf_dict, "/Game/Forbidden/MapA", "map_path")
        self.assertEqual(ctx.exception.code, "world-policy-root-rejected")


if __name__ == "__main__":
    unittest.main()

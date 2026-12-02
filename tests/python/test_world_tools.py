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
        self.responses = responses or {}
        self.raise_error: LiveEditorError | None = None

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((method, params))
        if self.raise_error is not None:
            raise self.raise_error
        val = self.responses.get(method)
        if callable(val):
            return val(params)
        if isinstance(val, dict):
            return dict(val)
        return {"ok": True, "method": method, "params": params}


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


if __name__ == "__main__":
    unittest.main()

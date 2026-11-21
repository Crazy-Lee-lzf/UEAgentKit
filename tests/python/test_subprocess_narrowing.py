"""0-3.5: the workflow subprocess group is default-off, ledgered, and no fallback.

Four guards:
1. registration -- the group only exists when both gates are open;
2. refusal      -- a blocked attempt is ``workflow-subprocess-disabled`` and never runs;
3. allow        -- with the gates open the runner is called and the ledger has a pid;
4. no fallback  -- a failing new-path patch keeps its own error code and spawns nothing.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

TOOL_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = TOOL_ROOT / "src"
TESTS_ROOT = Path(__file__).resolve().parent
for directory in (str(SRC_ROOT), str(TESTS_ROOT)):
    if directory not in sys.path:
        sys.path.insert(0, directory)

from test_indexer_queries import make_generic_asset, write_export  # noqa: E402

from ue_agent_kit.agent_api import IndexQueryService  # noqa: E402
from ue_agent_kit.agent_workflow import PatchWorkflowConfig, PatchWorkflowService, WorkflowError  # noqa: E402
from ue_agent_kit.database import open_database  # noqa: E402
from ue_agent_kit.editor_bridge import LiveEditorError  # noqa: E402
from ue_agent_kit.indexer import build_index  # noqa: E402
from ue_agent_kit.mcp_server import create_mcp_server  # noqa: E402
from ue_agent_kit.patches import synthesize_dev_policy  # noqa: E402
from ue_agent_kit.subprocess_ledger import get_session_ledger, reset_session_ledger  # noqa: E402
from ue_agent_kit.workflow_common import (  # noqa: E402
    ProcessResult,
    subprocess_workflow_enabled_for_project,
)

ASSET = "/Game/N1/BP_A.BP_A"
DISABLED_CODE = "workflow-subprocess-disabled"


class _FakeRunner:
    def __init__(self, pid: int = 4242, error: BaseException | None = None) -> None:
        self.pid = pid
        self.error = error
        self.calls: list[list[str]] = []

    def __call__(self, arguments: list[str], cwd: Path, timeout_seconds: int) -> ProcessResult:
        self.calls.append(list(arguments))
        if self.error is not None:
            raise self.error
        return ProcessResult(0, "stdout", "", 12.5, self.pid)


def _layout(root: Path) -> dict[str, Path]:
    tool_root = root / "Tool"
    engine_root = root / "Engine"
    project_root = root / "Project"
    (tool_root / "scripts").mkdir(parents=True)
    (tool_root / "Output").mkdir()
    (tool_root / "Backups").mkdir()
    for script in ("RunAssetCatalog.ps1",):
        (tool_root / "scripts" / script).write_text("", encoding="utf-8")
    binaries = engine_root / "Engine" / "Binaries" / "Win64"
    binaries.mkdir(parents=True)
    (binaries / "UnrealEditor-Cmd.exe").write_bytes(b"")
    project_path = project_root / "Game.uproject"
    project_path.parent.mkdir(parents=True)
    project_path.write_bytes(b"{}")
    policy_path = project_root / "policy.json"
    policy_path.write_text(
        json.dumps({"schemaVersion": "1.0", "allowedProjectNames": ["Game"]}),
        encoding="utf-8",
    )
    return {
        "tool_root": tool_root,
        "engine_root": engine_root,
        "project_path": project_path,
        "policy_path": policy_path,
        "work_root": tool_root / "Output" / "McpWorkflow",
        "backup_root": tool_root / "Backups" / "McpBackup",
    }


def _config(paths: dict[str, Path], *, enabled: bool) -> PatchWorkflowConfig:
    return PatchWorkflowConfig(
        tool_root=paths["tool_root"],
        engine_root=paths["engine_root"],
        project_path=paths["project_path"],
        policy_path=paths["policy_path"],
        revision_export=None,
        work_root=paths["work_root"],
        backup_root=paths["backup_root"],
        subprocess_enabled=enabled,
    )


def _index(database_path: Path) -> IndexQueryService:
    export_root = database_path.parent / "export"
    write_export(export_root, [make_generic_asset()])
    with open_database(database_path) as connection:
        build_index(connection, export_root, database_path)
    return IndexQueryService(database_path)


class SubprocessWorkflowGateTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_session_ledger()
        self._tmp = tempfile.TemporaryDirectory(prefix="ueak_subprocess_")
        self.root = Path(self._tmp.name)
        self.paths = _layout(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()
        reset_session_ledger()

    def test_registration_requires_both_gates(self) -> None:
        index = _index(self.root / "index" / "ueak.sqlite3")
        disabled = create_mcp_server(
            self.root / "index" / "ueak.sqlite3",
            workflow_config=_config(self.paths, enabled=False),
        )
        disabled_names = {tool.name for tool in asyncio.run(disabled.list_tools())}
        self.assertNotIn("ue_set_property", disabled_names)
        self.assertNotIn("ue_patch", disabled_names)
        self.assertIn("ue_get_subprocess_ledger", disabled_names)

        enabled = create_mcp_server(
            self.root / "index" / "ueak.sqlite3",
            workflow_config=_config(self.paths, enabled=True),
        )
        enabled_names = {tool.name for tool in asyncio.run(enabled.list_tools())}
        self.assertIn("ue_set_property", enabled_names)
        self.assertIn("ue_patch", enabled_names)
        self.assertGreater(len(enabled_names), len(disabled_names))
        self.assertIsNotNone(index)

    def test_disabled_gate_blocks_before_the_command_line(self) -> None:
        runner = _FakeRunner()
        service = PatchWorkflowService(
            _index(self.root / "index" / "ueak.sqlite3"),
            _config(self.paths, enabled=False),
            process_runner=runner,
        )
        with self.assertRaises(WorkflowError) as raised:
            service._run_script("RunAssetCatalog.ps1", [], stage="plan", report_path=self.root / "r.json")
        self.assertEqual(raised.exception.code, DISABLED_CODE)
        self.assertIn("--enable-subprocess-workflow", str(raised.exception))
        self.assertEqual(runner.calls, [])
        stats = get_session_ledger().stats()
        self.assertEqual(stats["spawnedCount"], 0)
        self.assertEqual(stats["blockedCount"], 1)
        self.assertEqual(stats["entries"][0]["outcome"], "blocked")
        self.assertEqual(stats["entries"][0]["errorCode"], DISABLED_CODE)
        self.assertIsNone(stats["entries"][0]["pid"])

    def test_enabled_gate_records_a_spawn_with_pid(self) -> None:
        runner = _FakeRunner(pid=999)
        service = PatchWorkflowService(
            _index(self.root / "index" / "ueak.sqlite3"),
            _config(self.paths, enabled=True),
            process_runner=runner,
        )
        result = service._run_script(
            "RunAssetCatalog.ps1",
            [],
            stage="plan",
            report_path=self.root / "r.json",
        )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(len(runner.calls), 1)
        stats = get_session_ledger().stats()
        self.assertEqual(stats["spawnedCount"], 1)
        self.assertEqual(stats["blockedCount"], 0)
        entry = stats["entries"][0]
        self.assertEqual(entry["outcome"], "spawned")
        self.assertEqual(entry["pid"], 999)
        self.assertEqual(entry["commandlet"], "plan")
        self.assertEqual(entry["errorCode"], "")

    def test_ini_gate_requires_an_explicit_true(self) -> None:
        ini = self.paths["project_path"].parent / "Config" / "DefaultEngine.ini"
        ini.parent.mkdir(parents=True)
        self.assertFalse(subprocess_workflow_enabled_for_project(self.paths["project_path"]))
        ini.write_text("[UEAgentKit]\nSubprocessWorkflow=False\n", encoding="utf-8")
        self.assertFalse(subprocess_workflow_enabled_for_project(self.paths["project_path"]))
        ini.write_text("[UEAgentKit]\nSubprocessWorkflow=True\n", encoding="utf-8")
        self.assertTrue(subprocess_workflow_enabled_for_project(self.paths["project_path"]))


class _Server:
    def __init__(self) -> None:
        self.tools: dict[str, Any] = {}

    def tool(self, *, annotations: Any = None):
        def decorator(function):
            self.tools[function.__name__] = function
            return function

        return decorator


class _LiveEditor:
    """A live Editor whose patch Apply is fault-injected."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def status(self) -> dict[str, Any]:
        return {
            "state": "available",
            "capabilities": [
                "editor.previewBlueprintPatchExperimental",
                "editor.applyBlueprintPatchExperimental",
                "editor.saveBlueprintPatchExperimental",
            ],
        }

    def call_method(self, method: str, params: Any = None, *, timeout_seconds: Any = None) -> dict[str, Any]:
        self.calls.append(method)
        raise LiveEditorError("graph-patch-plan-stale", "Injected stale plan.")


def _error_response(tool: str, exc: BaseException, *, read_only: bool) -> dict[str, Any]:
    return {
        "ok": False,
        "tool": tool,
        "readOnly": read_only,
        "error": {"code": getattr(exc, "code", "error"), "message": str(exc)},
    }


class _Annotations:
    def __init__(self, **kwargs: Any) -> None:
        for key, value in kwargs.items():
            setattr(self, key, value)


class NoFallbackTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_session_ledger()

    def tearDown(self) -> None:
        reset_session_ledger()

    def test_failing_patch_keeps_its_code_and_spawns_nothing(self) -> None:
        from ue_agent_kit.mcp_patch_experimental import (
            APPLY_TOOL_NAME,
            register_patch_experimental_tools,
        )

        server = _Server()
        register_patch_experimental_tools(
            server=server,
            live_editor_service=_LiveEditor(),
            tool_annotations_type=_Annotations,
            error_response=_error_response,
        )
        response = server.tools[APPLY_TOOL_NAME](
            plan_id="sha256:" + "a" * 64,
            asset_path=ASSET,
            graph_guid="11111111-2222-4333-8444-555555555555",
            operations=[
                {
                    "opId": "p1",
                    "kind": "setPinDefault",
                    "nodeGuid": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
                    "pinName": "A",
                    "pinGuid": "11111111-2222-4333-8444-555555555555",
                    "type": "bool",
                    "value": "true",
                }
            ],
            confirmation="SET EXPERIMENTAL BLUEPRINT PATCH " + "sha256:" + "a" * 64,
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "graph-patch-plan-stale")
        stats = get_session_ledger().stats()
        self.assertEqual(stats["count"], 0)
        self.assertEqual(stats["spawnedCount"], 0)


class _ResidentFakeBridge:
    supports_live_asset_inspect = True

    def __init__(self, project_path: Path, asset_path: str, asset_class: str, on_save: Any = None) -> None:
        from types import SimpleNamespace

        self.config = SimpleNamespace(project_path=project_path)
        self.asset_path = asset_path
        self.asset_class = asset_class
        self.dirty = False
        self.on_save = on_save

    def status(self) -> dict[str, Any]:
        return {
            "state": "available",
            "pieState": "stopped",
            "sessionId": "session-4b",
            "processId": 4321,
        }

    def call_tool(self, tool_name: str, params: dict[str, Any]) -> dict[str, Any]:
        if tool_name == "ue_inspect_asset_live":
            return {
                "ok": True,
                "result": {
                    "assetRegistry": {
                        "found": True,
                        "assetPath": self.asset_path,
                        "packageName": self.asset_path.rsplit(".", 1)[0],
                        "classPath": self.asset_class,
                    },
                    "memory": {
                        "loaded": True,
                        "packageDirty": self.dirty,
                        "state": "loaded-unsaved" if self.dirty else "loaded-saved",
                    },
                },
            }
        raise AssertionError(f"unexpected bridge tool call: {tool_name}")

    def call_method(self, method: str, params: dict[str, Any] | None = None, **_: Any) -> dict[str, Any]:
        if method == "editor.inspectAssetLive":
            return {
                "assetPath": self.asset_path,
                "editorSessionId": "session-4b",
                "pieSessionId": 0,
                "pieState": "stopped",
                "assetRegistry": {
                    "found": True,
                    "assetPath": self.asset_path,
                    "packageName": self.asset_path.rsplit(".", 1)[0],
                    "classPath": self.asset_class,
                },
                "memory": {
                    "loaded": True,
                    "packageDirty": self.dirty,
                    "classPath": self.asset_class,
                    "state": "loaded-unsaved" if self.dirty else "loaded-saved",
                },
            }
        if method == "editor.applyAssetPropertyLive":
            self.dirty = True
            return {
                "action": "apply-asset-property-live",
                "operation": "setAssetProperty",
                "assetPath": self.asset_path,
                "valueKind": "scalar",
                "beforeValue": False,
                "afterValue": True,
                "changed": True,
                "transactionRecorded": True,
                "transactionId": "11111111-1111-4111-8111-111111111111",
                "packageDirtyAfter": True,
                "saved": False,
                "editorSessionId": "session-4b",
            }
        if method == "editor.verifyAssetPropertyLiveFast":
            return {
                "targetResolved": True,
                "editorSessionId": "session-4b",
                "value": True,
            }
        if method == "editor.saveAuthorizedAsset":
            if self.on_save is not None:
                self.on_save()
            self.dirty = False
            return {
                "action": "save-authorized-asset",
                "assetPath": self.asset_path,
                "saved": True,
                "editorSessionId": "session-4b",
            }
        raise AssertionError(f"unexpected bridge method: {method}")


class LiveDecoupledWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_session_ledger()
        self._tmp = tempfile.TemporaryDirectory(prefix="ueak_4b_")
        self.root = Path(self._tmp.name)
        self.paths = _layout(self.root)
        asset = make_generic_asset()
        asset["projectName"] = "Game"
        self.asset_path = asset["assetPath"]
        self.asset_class = asset["assetClass"]
        package_rel = asset["packageName"].removeprefix("/Game/") + ".uasset"
        self.package_file = self.paths["project_path"].parent / "Content" / package_rel
        self.package_file.parent.mkdir(parents=True, exist_ok=True)
        self.package_file.write_bytes(b"before-save-bytes")
        import hashlib

        before_rev = "sha256:" + hashlib.sha256(b"before-save-bytes").hexdigest()
        asset["revision"] = {"available": True, "packageDirty": False, "value": before_rev}
        self.export_root = self.root / "export"
        write_export(self.export_root, [asset])
        self.db_path = self.root / "index" / "ueak.sqlite3"
        with open_database(self.db_path) as connection:
            build_index(connection, self.export_root, self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()
        reset_session_ledger()

    def test_live_write_and_resident_save_work_without_subprocess_workflow(self) -> None:
        bridge = _ResidentFakeBridge(
            self.paths["project_path"],
            self.asset_path,
            self.asset_class,
            on_save=lambda: self.package_file.write_bytes(b"after-resident-save"),
        )
        config = PatchWorkflowConfig(
            tool_root=self.paths["tool_root"],
            engine_root=None,
            project_path=self.paths["project_path"],
            policy_path=None,
            revision_export=self.export_root,
            work_root=self.paths["work_root"],
            backup_root=self.paths["backup_root"],
            commit_enabled=True,
            subprocess_enabled=False,
            inline_policy=synthesize_dev_policy("Game", commit_enabled=True),
            require_engine_binaries=False,
        )
        server = create_mcp_server(
            self.db_path,
            workflow_config=config,
            live_editor_service=bridge,
            tool_profile="live-write",
        )
        names = {tool.name for tool in asyncio.run(server.list_tools())}
        for expected in (
            "ue_asset_property",
            "ue_set_property",
            "ue_datatable",
            "ue_live_write",
            "ue_change_set",
            "ue_blueprint_edit",
            "ue_save_asset",
        ):
            self.assertIn(expected, names)
        self.assertNotIn("ue_patch", names)

        _, capabilities = asyncio.run(server.call_tool("ue_get_capabilities", {}))
        self.assertEqual(capabilities["liveEditor"]["authorizedSave"]["tool"], "ue_save_asset")
        self.assertIn("ue_save_asset", {item["name"] for item in capabilities["tools"]})

        _, planned = asyncio.run(
            server.call_tool(
                "ue_asset_property",
                {
                    "action": "set",
                    "asset_path": self.asset_path,
                    "property_path": "BoolValue",
                    "value": True,
                },
            )
        )
        self.assertTrue(planned["ok"], planned)
        plan_id = planned["planId"]

        _, applied = asyncio.run(
            server.call_tool(
                "ue_asset_property",
                {
                    "action": "apply",
                    "plan_id": plan_id,
                    "confirmation": f"LIVE APPLY {plan_id}",
                },
            )
        )
        self.assertTrue(applied["ok"], applied)
        self.assertEqual(applied["nextActions"][0]["tool"], "ue_save_asset")

        _, preview = asyncio.run(
            server.call_tool("ue_save_asset", {"asset_path": self.asset_path, "mode": "Preview"})
        )
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(preview["verificationMode"], "resident")
        save_receipt = preview["saveReceipt"]

        _, saved = asyncio.run(
            server.call_tool(
                "ue_save_asset",
                {
                    "asset_path": self.asset_path,
                    "mode": "Commit",
                    "save_receipt": save_receipt,
                    "confirmation": f"SAVE {save_receipt}",
                },
            )
        )
        self.assertTrue(saved["ok"], saved)
        self.assertTrue(saved["saved"])
        self.assertEqual(saved["tool"], "ue_save_asset")
        self.assertEqual(saved["childUnrealProcessCount"], 0)
        self.assertEqual(get_session_ledger().stats()["spawnedCount"], 0)

    def test_immediate_save_checkpoint_verify_and_refresh_still_require_subprocess(self) -> None:
        bridge = _ResidentFakeBridge(
            self.paths["project_path"],
            self.asset_path,
            self.asset_class,
        )
        bridge.dirty = True
        config = PatchWorkflowConfig(
            tool_root=self.paths["tool_root"],
            engine_root=self.paths["engine_root"],
            project_path=self.paths["project_path"],
            policy_path=None,
            revision_export=self.export_root,
            work_root=self.paths["work_root"],
            backup_root=self.paths["backup_root"],
            commit_enabled=True,
            subprocess_enabled=False,
            inline_policy=synthesize_dev_policy("Game", commit_enabled=True),
        )
        server = create_mcp_server(
            self.db_path,
            workflow_config=config,
            live_editor_service=bridge,
            tool_profile="full",
        )
        _, preview = asyncio.run(
            server.call_tool(
                "ue_save_asset",
                {
                    "asset_path": self.asset_path,
                    "mode": "Preview",
                    "verification_mode": "immediate",
                },
            )
        )
        self.assertTrue(preview["ok"], preview)
        save_receipt = preview["saveReceipt"]
        _, immediate_res = asyncio.run(
            server.call_tool(
                "ue_save_asset",
                {
                    "asset_path": self.asset_path,
                    "mode": "Commit",
                    "save_receipt": save_receipt,
                    "confirmation": f"SAVE {save_receipt}",
                    "verification_mode": "immediate",
                },
            )
        )
        self.assertFalse(immediate_res["ok"])
        self.assertEqual(immediate_res["error"]["code"], DISABLED_CODE)
        self.assertEqual(self.package_file.read_bytes(), b"before-save-bytes")

        _, refresh_res = asyncio.run(
            server.call_tool(
                "ue_patch",
                {"action": "refresh_index", "asset_path": self.asset_path, "mode": "Apply"},
            )
        )
        self.assertFalse(refresh_res["ok"])
        self.assertEqual(refresh_res["error"]["code"], DISABLED_CODE)

        _, ledger = asyncio.run(server.call_tool("ue_get_subprocess_ledger", {}))
        self.assertEqual(ledger["spawnedCount"], 0)
        self.assertGreaterEqual(ledger["blockedCount"], 2)


if __name__ == "__main__":
    unittest.main()

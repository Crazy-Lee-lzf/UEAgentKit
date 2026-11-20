from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


TOOL_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = TOOL_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ue_agent_kit import mcp_server  # noqa: E402
from ue_agent_kit.agent_workflow import PatchWorkflowService  # noqa: E402
from ue_agent_kit.workflow_common import (  # noqa: E402
    PatchWorkflowConfig,
    WorkflowError,
)


class MissingWorkflowArgumentsTests(unittest.TestCase):
    """DEF-06: a startup failure must say which flag is missing and how to pass it."""

    def test_missing_fixed_arguments_are_named_with_a_runnable_example(self) -> None:
        args = mcp_server.build_parser().parse_args(["--enable-write-tools"])
        with self.assertRaises(ValueError) as raised:
            mcp_server._build_workflow_config(args)
        message = str(raised.exception)
        for flag in ("--engine-root", "--project", "--policy", "--revision-export"):
            self.assertIn(flag, message)
        self.assertIn("ue-agent-mcp.py --enable-write-tools", message)
        self.assertIn("--tool-profile", message)
        self.assertIn("ValidateExport.py", message)

    def test_live_editor_startup_does_not_require_a_revision_export(self) -> None:
        args = mcp_server.build_parser().parse_args(
            [
                "--enable-write-tools",
                "--enable-live-editor",
                "--engine-root",
                "C:/UE",
                "--project",
                "C:/Game/Game.uproject",
                "--policy",
                "C:/Game/policy.json",
            ]
        )
        config = mcp_server._build_workflow_config(args)
        self.assertIsNotNone(config)
        assert config is not None
        self.assertIsNone(config.revision_export)

    def test_patch_writes_still_require_a_revision_export(self) -> None:
        args = mcp_server.build_parser().parse_args(
            [
                "--enable-write-tools",
                "--engine-root",
                "C:/UE",
                "--project",
                "C:/Game/Game.uproject",
                "--policy",
                "C:/Game/policy.json",
            ]
        )
        with self.assertRaises(ValueError) as raised:
            mcp_server._build_workflow_config(args)
        self.assertIn("--revision-export", str(raised.exception))


class WorkflowConfigDiagnosticsTests(unittest.TestCase):
    """The startup config check must name the file that is actually wrong."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ueak_wf_diag_")
        self.root = Path(self.temporary.name)
        self.tool_root = self.root / "tool"
        (self.tool_root / "scripts").mkdir(parents=True)
        for name in ("RunPatch.ps1", "RunRollback.ps1", "RunAssetCatalog.ps1"):
            (self.tool_root / "scripts" / name).write_text("# fixture\n", encoding="utf-8")
        (self.tool_root / "Output").mkdir()
        (self.tool_root / "Backups").mkdir()
        self.engine_root = self.root / "UE_5.6"
        editor = self.engine_root / "Engine" / "Binaries" / "Win64"
        editor.mkdir(parents=True)
        (editor / "UnrealEditor-Cmd.exe").write_bytes(b"fixture")
        self.project_path = self.root / "Game" / "Game.uproject"
        self.project_path.parent.mkdir()
        self.project_path.write_text("{}", encoding="utf-8")
        self.policy_path = self.root / "policy.json"
        self.policy_path.write_text("{}", encoding="utf-8")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def config(self, **overrides: object) -> PatchWorkflowConfig:
        values: dict[str, object] = {
            "tool_root": self.tool_root,
            "engine_root": self.engine_root,
            "project_path": self.project_path,
            "policy_path": self.policy_path,
            "revision_export": None,
            "work_root": self.tool_root / "Output" / "McpWorkflow",
            "backup_root": self.tool_root / "Backups" / "McpWorkflow",
        }
        values.update(overrides)
        return PatchWorkflowConfig(**values)  # type: ignore[arg-type]

    def test_missing_revision_export_names_the_path_and_how_to_produce_one(self) -> None:
        missing = self.root / "Output" / "AssetCatalog"
        with self.assertRaises(WorkflowError) as raised:
            PatchWorkflowService(object(), self.config(revision_export=missing))  # type: ignore[arg-type]
        self.assertEqual(raised.exception.code, "workflow-config-invalid")
        message = str(raised.exception)
        self.assertIn(str(missing), message)
        self.assertIn("ValidateExport.py", message)
        self.assertIn("-Output directory", message)

    def test_missing_tool_script_names_the_file(self) -> None:
        (self.tool_root / "scripts" / "RunPatch.ps1").unlink()
        with self.assertRaises(WorkflowError) as raised:
            PatchWorkflowService(object(), self.config())  # type: ignore[arg-type]
        self.assertIn("RunPatch.ps1", str(raised.exception))

    def test_valid_configuration_still_builds_the_service(self) -> None:
        export_root = self.root / "Output" / "AssetCatalog"
        export_root.mkdir(parents=True)
        (export_root / "manifest.json").write_text(
            json.dumps({"projectName": "Game"}),
            encoding="utf-8",
        )
        service = PatchWorkflowService(  # type: ignore[arg-type]
            _StubIndexService("Game"),
            self.config(revision_export=export_root),
        )
        self.assertEqual(service.config.revision_export, export_root.resolve())
        self.assertEqual(service.project_name, "Game")


class _StubIndexService:
    """Only `check()` is reached during startup validation."""

    def __init__(self, project_key: str) -> None:
        self._project_key = project_key

    def check(self) -> dict[str, str]:
        return {"projectKey": self._project_key}


if __name__ == "__main__":
    unittest.main()

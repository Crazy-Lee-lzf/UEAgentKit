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
from ue_agent_kit.database import open_database, quiesce_database, set_metadata  # noqa: E402


class ModePresetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ueak_modes_")
        self.root = Path(self.temporary.name)
        self.project_dir = self.root / "ModeGame"
        self.project_dir.mkdir()
        self.uproject = self.project_dir / "ModeGame.uproject"
        self.uproject.write_text("{}", encoding="utf-8")
        self.db_path = self.root / "index.sqlite3"
        with open_database(self.db_path) as connection:
            set_metadata(connection, "project_key", "ModeGame")
            connection.commit()
        quiesce_database(self.db_path)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_read_mode_preset(self) -> None:
        args = mcp_server.build_parser().parse_args(["--mode", "read"])
        inline = mcp_server._apply_mode_preset(args)
        self.assertIsNone(inline)
        self.assertTrue(args.enable_project_memory)
        self.assertFalse(args.enable_live_editor)
        self.assertFalse(args.enable_write_tools)
        self.assertEqual(args.tool_profile, "read")

    def test_live_mode_preset(self) -> None:
        args = mcp_server.build_parser().parse_args(["--mode", "live", "--project", str(self.uproject)])
        inline = mcp_server._apply_mode_preset(args)
        self.assertIsNone(inline)
        self.assertTrue(args.enable_project_memory)
        self.assertTrue(args.enable_live_editor)
        self.assertFalse(args.enable_write_tools)
        self.assertEqual(args.tool_profile, "live")

    def test_dev_mode_synthesizes_directory_policy_without_engine_root(self) -> None:
        args = mcp_server.build_parser().parse_args(
            ["--mode", "dev", "--project", str(self.uproject), "--allow-root", "/Game/Data"]
        )
        inline = mcp_server._apply_mode_preset(args)
        self.assertIsNotNone(inline)
        assert inline is not None
        self.assertEqual(inline["policyMode"], "directory")
        self.assertEqual(inline["allowedProjectNames"], ["ModeGame"])
        self.assertEqual(inline["allowedAssetRoots"], ["/Game/Data"])
        self.assertTrue(inline["commitEnabled"])
        self.assertTrue(args.enable_live_editor)
        self.assertTrue(args.enable_write_tools)
        self.assertTrue(args.enable_commit_tools)
        self.assertTrue(args.enable_experimental_graphpatch_edit)
        self.assertTrue(args.enable_experimental_node_spawn)
        self.assertEqual(args.tool_profile, "live-write")

        config = mcp_server._build_workflow_config(args, inline_policy=inline)
        self.assertIsNotNone(config)
        assert config is not None
        self.assertIsNone(config.policy_path)
        self.assertIsNone(config.engine_root)
        self.assertFalse(config.require_engine_binaries)
        self.assertFalse(config.subprocess_enabled)

    def test_dev_mode_tool_profile_and_policy_overrides(self) -> None:
        strict_policy = self.root / "strict.json"
        strict_policy.write_text('{"schemaVersion":"1.0"}', encoding="utf-8")
        args = mcp_server.build_parser().parse_args(
            [
                "--mode",
                "dev",
                "--project",
                str(self.uproject),
                "--policy",
                str(strict_policy),
                "--tool-profile",
                "full",
            ]
        )
        inline = mcp_server._apply_mode_preset(args)
        self.assertIsNone(inline)
        self.assertEqual(args.tool_profile, "full")
        self.assertEqual(args.policy_path, strict_policy)

    def test_ci_mode_stays_read_only_and_rejects_directory_policy(self) -> None:
        args = mcp_server.build_parser().parse_args(["--mode", "ci"])
        mcp_server._apply_mode_preset(args)
        self.assertFalse(args.enable_write_tools)
        self.assertFalse(args.enable_commit_tools)
        self.assertEqual(args.tool_profile, "core")

        dir_policy = self.root / "dir.json"
        dir_policy.write_text(
            json.dumps({"schemaVersion": "1.0", "policyMode": "directory"}),
            encoding="utf-8",
        )
        with self.assertRaises(ValueError):
            mcp_server._assert_ci_strict_policy(dir_policy)

    def test_dev_mode_check_runs_without_policy_or_engine_root(self) -> None:
        code = mcp_server.main(
            [
                "--mode",
                "dev",
                "--project",
                str(self.uproject),
                "--database",
                str(self.db_path),
                "--check",
            ]
        )
        self.assertEqual(code, 0)

    def test_capabilities_and_list_tools_match_registry_with_experimental_and_dev_mode(self) -> None:
        import asyncio
        from types import SimpleNamespace
        from ue_agent_kit.patches import synthesize_dev_policy
        from ue_agent_kit.tool_registry import TOOL_DEFINITIONS_BY_NAME
        from ue_agent_kit.workflow_common import PatchWorkflowConfig

        class _LiveStub:
            def __init__(self, project_path: Path) -> None:
                self.config = SimpleNamespace(project_path=project_path)

            def status(self) -> dict[str, object]:
                return {
                    "state": "available",
                    "pieState": "stopped",
                    "capabilities": [
                        "editor.previewBlueprintPatchExperimental",
                        "editor.applyBlueprintPatchExperimental",
                        "editor.saveBlueprintPatchExperimental",
                        "editor.applyBlueprintGraphLayoutExperimental",
                        "editor.saveBlueprintGraphLayoutExperimental",
                    ],
                }

        work_root = TOOL_ROOT / "Output" / "_tmp_4c_test"
        backup_root = TOOL_ROOT / "Backups" / "_tmp_4c_test"
        try:
            config = PatchWorkflowConfig(
                tool_root=TOOL_ROOT,
                engine_root=None,
                project_path=self.uproject,
                policy_path=None,
                revision_export=None,
                work_root=work_root,
                backup_root=backup_root,
                commit_enabled=True,
                subprocess_enabled=False,
                inline_policy=synthesize_dev_policy("ModeGame", commit_enabled=True),
                require_engine_binaries=False,
            )
            for profile, exp_layout, exp_patch in (
                ("live-write", False, True),
                ("full", True, True),
                ("live", False, False),
            ):
                with self.subTest(profile=profile, exp_layout=exp_layout, exp_patch=exp_patch):
                    server = mcp_server.create_mcp_server(
                        self.db_path,
                        workflow_config=config,
                        live_editor_service=_LiveStub(self.uproject),  # type: ignore[arg-type]
                        tool_profile=profile,
                        experimental_graph_layout_apply=exp_layout,
                        experimental_graphpatch_edit=exp_patch,
                    )
                    listed = [tool.name for tool in asyncio.run(server.list_tools())]
                    self.assertTrue(all(name in TOOL_DEFINITIONS_BY_NAME for name in listed))
                    _, capabilities = asyncio.run(server.call_tool("ue_get_capabilities", {}))
                    advertised = [entry["name"] for entry in capabilities["tools"]]
                    self.assertEqual(listed, advertised)
        finally:
            import shutil

            shutil.rmtree(work_root, ignore_errors=True)
            shutil.rmtree(backup_root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

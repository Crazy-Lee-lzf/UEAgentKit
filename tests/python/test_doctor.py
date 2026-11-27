from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

TOOL_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = TOOL_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ue_agent_kit import cli  # noqa: E402
from ue_agent_kit.database import open_database, quiesce_database, set_metadata  # noqa: E402
from ue_agent_kit.doctor import run_doctor  # noqa: E402
from ue_agent_kit.memory_schema import CURRENT_MEMORY_SCHEMA_VERSION  # noqa: E402


def _make_index_db(path: Path, *, project_key: str = "DoctorGame") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open_database(path) as connection:
        set_metadata(connection, "project_key", project_key)
        connection.commit()
    quiesce_database(path)


def _make_memory_db(path: Path, *, schema_version: int = CURRENT_MEMORY_SCHEMA_VERSION) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE memory_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        connection.execute("CREATE TABLE memory_records (record_id TEXT PRIMARY KEY)")
        connection.execute(
            "INSERT INTO memory_meta (key, value) VALUES ('schema_version', ?)",
            (str(schema_version),),
        )
        connection.execute("PRAGMA journal_mode=DELETE")
        connection.commit()
    finally:
        connection.close()


class DoctorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ueak_doctor_")
        self.root = Path(self.temporary.name)
        self.project_dir = self.root / "DoctorGame"
        self.project_dir.mkdir()
        self.uproject = self.project_dir / "DoctorGame.uproject"
        self.uproject.write_text(
            json.dumps({"FileVersion": 3, "Plugins": [{"Name": "UEAgentKit", "Enabled": True}]}),
            encoding="utf-8",
        )
        plugin_dir = self.project_dir / "Plugins" / "UEAgentKit"
        plugin_dir.mkdir(parents=True)
        (plugin_dir / "UEAgentKit.uplugin").write_text(
            json.dumps({"FileVersion": 3, "VersionName": "0.10.0"}),
            encoding="utf-8",
        )
        binaries_dir = plugin_dir / "Binaries" / "Win64"
        binaries_dir.mkdir(parents=True)
        (binaries_dir / "UnrealEditor-UEAgentKitEditor.dll").write_bytes(b"MZ")
        (binaries_dir / "UnrealEditor-UEAgentKitEditorTests.dll").write_bytes(b"MZ")
        config_dir = self.project_dir / "Config"
        config_dir.mkdir()
        (config_dir / "DefaultEngine.ini").write_text(
            "[UEAgentKit]\nSubprocessWorkflow=False\nExperimentalGraphPatchEdit=True\n",
            encoding="utf-8",
        )
        self.db_path = self.root / "index.sqlite3"
        self.memory_db_path = self.root / "memory.sqlite3"
        _make_index_db(self.db_path, project_key="DoctorGame")
        _make_memory_db(self.memory_db_path)
        self.policy_path = self.root / "policy.json"
        self.policy_path.write_text(
            json.dumps(
                {
                    "schemaVersion": "1.0",
                    "policyMode": "directory",
                    "validationEnabled": True,
                    "commitEnabled": True,
                    "allowedProjectNames": ["DoctorGame"],
                    "allowedAssetRoots": ["/Game"],
                    "allowedOperations": ["setAssetProperty"],
                    "requireRevision": True,
                    "rejectDirtyPackages": True,
                    "maxAssetsPerPatch": 8,
                    "maxOperationsPerAsset": 16,
                    "maxValueBytes": 16384,
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_doctor_reports_structured_checks_without_mutating_dbs(self) -> None:
        report = run_doctor(
            project_path=self.uproject,
            database=self.db_path,
            memory_database=self.memory_db_path,
            policy_path=self.policy_path,
        )
        self.assertTrue(report["readOnly"])
        self.assertTrue(report["ok"])
        by_id = {item["id"]: item for item in report["checks"]}
        self.assertEqual(by_id["python_sqlite"]["status"], "ok")
        self.assertEqual(by_id["index_database"]["status"], "ok")
        self.assertEqual(by_id["memory_database"]["status"], "ok")
        self.assertEqual(by_id["project_and_plugin"]["status"], "ok")
        self.assertTrue(by_id["project_and_plugin"]["details"]["editorDllFound"])
        self.assertTrue(by_id["project_and_plugin"]["details"]["editorTestsDllFound"])
        self.assertEqual(by_id["default_engine_ini"]["status"], "ok")
        self.assertTrue(by_id["default_engine_ini"]["details"]["switches"]["ExperimentalGraphPatchEdit"])
        self.assertFalse(by_id["default_engine_ini"]["details"]["switches"]["BlueprintStructuralEdit"])
        self.assertFalse(by_id["default_engine_ini"]["details"]["switches"]["SubprocessWorkflow"])
        self.assertEqual(by_id["policy"]["status"], "ok")
        self.assertEqual(by_id["live_editor_bridge"]["status"], "warn")
        self.assertFalse(self.memory_db_path.with_name(f"{self.memory_db_path.name}-wal").exists())

    def test_doctor_reports_failures_and_fix_hints(self) -> None:
        bad_memory = self.root / "old_memory.sqlite3"
        _make_memory_db(bad_memory, schema_version=1)
        bad_policy = self.root / "bad_policy.json"
        bad_policy.write_text("{not valid json", encoding="utf-8")
        missing_db = self.root / "missing.sqlite3"

        report = run_doctor(
            project_path=self.uproject,
            database=missing_db,
            memory_database=bad_memory,
            policy_path=bad_policy,
        )
        self.assertFalse(report["ok"])
        self.assertEqual(report["status"], "fail")
        by_id = {item["id"]: item for item in report["checks"]}
        self.assertEqual(by_id["index_database"]["status"], "fail")
        self.assertEqual(by_id["memory_database"]["status"], "fail")
        self.assertEqual(by_id["policy"]["status"], "fail")
        for key in ("index_database", "memory_database", "policy"):
            self.assertTrue(by_id[key]["fix"])

    def test_cli_doctor_exit_codes(self) -> None:
        args = cli.build_parser().parse_args(
            [
                "doctor",
                "--project",
                str(self.uproject),
                "--database",
                str(self.db_path),
                "--memory-database",
                str(self.memory_db_path),
                "--policy",
                str(self.policy_path),
            ]
        )
        payload, exit_code = cli.run(args)
        self.assertEqual(exit_code, 0)
        self.assertEqual(payload["command"], "ue-agent doctor")

        fail_args = cli.build_parser().parse_args(
            ["doctor", "--database", str(self.root / "absent.sqlite3")]
        )
        fail_payload, fail_exit = cli.run(fail_args)
        self.assertEqual(fail_exit, 1)
        self.assertFalse(fail_payload["ok"])

    def test_doctor_warns_when_plugin_dlls_are_missing(self) -> None:
        dll_path = (
            self.project_dir
            / "Plugins"
            / "UEAgentKit"
            / "Binaries"
            / "Win64"
            / "UnrealEditor-UEAgentKitEditor.dll"
        )
        dll_path.unlink()
        report = run_doctor(
            project_path=self.uproject,
            database=self.db_path,
            memory_database=self.memory_db_path,
            policy_path=self.policy_path,
        )
        by_id = {item["id"]: item for item in report["checks"]}
        self.assertEqual(by_id["project_and_plugin"]["status"], "warn")
        self.assertFalse(by_id["project_and_plugin"]["details"]["editorDllFound"])
        self.assertTrue(by_id["project_and_plugin"]["fix"])


    def test_doctor_accepts_unified_blueprint_structural_edit_ini_switch(self) -> None:
        (self.project_dir / "Config" / "DefaultEngine.ini").write_text(
            "[UEAgentKit]\nBlueprintStructuralEdit=True\nExperimentalNodeSpawn=True\n",
            encoding="utf-8",
        )
        report = run_doctor(
            project_path=self.uproject,
            database=self.db_path,
            memory_database=self.memory_db_path,
            policy_path=self.policy_path,
        )
        by_id = {item["id"]: item for item in report["checks"]}
        self.assertEqual(by_id["default_engine_ini"]["status"], "ok")
        self.assertTrue(by_id["default_engine_ini"]["details"]["switches"]["BlueprintStructuralEdit"])


if __name__ == "__main__":
    unittest.main()

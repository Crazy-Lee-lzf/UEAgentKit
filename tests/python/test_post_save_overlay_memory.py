"""Commit 4D: post-Resident-Save live overlay refresh + targeted Memory invalidation."""

from __future__ import annotations

import asyncio
import hashlib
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
from test_subprocess_narrowing import _ResidentFakeBridge, _layout  # noqa: E402

from ue_agent_kit.agent_api import IndexQueryService  # noqa: E402
from ue_agent_kit.agent_workflow import PatchWorkflowConfig  # noqa: E402
from ue_agent_kit.database import open_database  # noqa: E402
from ue_agent_kit.indexer import build_index  # noqa: E402
from ue_agent_kit.live_asset_overlay import (  # noqa: E402
    DATATABLE_CLASS,
    MATERIAL_INSTANCE_CONSTANT_CLASS,
    get_session_overlay,
    reset_session_overlay,
)
from ue_agent_kit.mcp_server import create_mcp_server  # noqa: E402
from ue_agent_kit.memory_service import ProjectMemoryService  # noqa: E402
from ue_agent_kit.patches import synthesize_dev_policy  # noqa: E402
from ue_agent_kit.project_memory import (  # noqa: E402
    MemoryRecordDraft,
    MemoryRecordType,
    MemoryRevision,
    MemoryScope,
    MemoryScopeType,
    MemorySourceKind,
    MemoryStatus,
)
from ue_agent_kit.subprocess_ledger import get_session_ledger, reset_session_ledger  # noqa: E402


def _make_non_bp_bridge(
    project_path: Path,
    asset_path: str,
    asset_class: str,
    *,
    on_save: Any = None,
) -> _ResidentFakeBridge:
    return _ResidentFakeBridge(
        project_path,
        asset_path,
        asset_class,
        on_save=on_save,
    )


class PostSaveOverlayAndMemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        reset_session_ledger()
        reset_session_overlay()
        self._tmp = tempfile.TemporaryDirectory(prefix="ueak_4d_")
        self.root = Path(self._tmp.name)
        self.paths = _layout(self.root)

        asset = make_generic_asset()
        asset["projectName"] = "Game"
        asset["assetPath"] = "/Game/Data/DT_HeroStats.DT_HeroStats"
        asset["packageName"] = "/Game/Data/DT_HeroStats"
        asset["assetName"] = "DT_HeroStats"
        asset["assetClass"] = DATATABLE_CLASS
        self.asset_path = asset["assetPath"]
        self.asset_class = asset["assetClass"]
        self.package_file = self.paths["project_path"].parent / "Content" / "Data" / "DT_HeroStats.uasset"
        self.package_file.parent.mkdir(parents=True, exist_ok=True)
        self.before_bytes = b"datatable-v1"
        self.after_bytes = b"datatable-v2"
        self.package_file.write_bytes(self.before_bytes)
        self.before_rev = "sha256:" + hashlib.sha256(self.before_bytes).hexdigest()
        self.after_rev = "sha256:" + hashlib.sha256(self.after_bytes).hexdigest()
        asset["revision"] = {"available": True, "packageDirty": False, "value": self.before_rev}

        other_asset = make_generic_asset()
        other_asset["projectName"] = "Game"
        other_asset["assetPath"] = "/Game/Materials/MI_Unrelated.MI_Unrelated"
        other_asset["packageName"] = "/Game/Materials/MI_Unrelated"
        other_asset["assetName"] = "MI_Unrelated"
        other_asset["assetClass"] = MATERIAL_INSTANCE_CONSTANT_CLASS
        other_rev = "sha256:" + hashlib.sha256(b"material-v1").hexdigest()
        other_asset["revision"] = {"available": True, "packageDirty": False, "value": other_rev}
        self.other_asset_path = other_asset["assetPath"]
        self.other_rev = other_rev

        self.export_root = self.root / "export"
        write_export(self.export_root, [asset, other_asset])
        self.db_path = self.root / "index" / "ueak.sqlite3"
        with open_database(self.db_path) as connection:
            build_index(connection, self.export_root, self.db_path)
        self.project_key = str(IndexQueryService(self.db_path).check()["projectKey"])
        self.memory_db_path = self.root / "memory" / "memory.sqlite3"
        self.memory_service = ProjectMemoryService(
            database_path=self.memory_db_path,
            project_key=self.project_key,
        )

    def tearDown(self) -> None:
        reset_session_overlay()
        reset_session_ledger()
        self._tmp.cleanup()

    def _add_memory_record(
        self,
        *,
        subject_key: str,
        asset_path: str,
        revision: str,
        extra_revisions: tuple[MemoryRevision, ...] = (),
    ) -> str:
        draft = MemoryRecordDraft(
            project_key=self.project_key,
            record_type=MemoryRecordType.PROJECT_FACT,
            subject_key=subject_key,
            title=f"Fact for {subject_key}",
            body=f"Observed {asset_path} at {revision}.",
            source_kind=MemorySourceKind.USER_CONFIRMED,
            source_ref="test:post-save-hook",
            confidence=0.95,
            scopes=(
                MemoryScope(MemoryScopeType.PROJECT, self.project_key),
                MemoryScope(MemoryScopeType.ASSET, asset_path, {"assetClass": "Test"}),
            ),
            revision_set=(
                MemoryRevision(asset_path=asset_path, revision=revision, revision_stable=True),
                *extra_revisions,
            ),
        )
        return self.memory_service.add_record(draft).record_id

    def test_resident_save_refreshes_overlay_zero_spawns_and_invalidates_matching_memory(self) -> None:
        stale_target_id = self._add_memory_record(
            subject_key="dt:hero:old-rev",
            asset_path=self.asset_path,
            revision=self.before_rev,
        )
        multi_asset_id = self._add_memory_record(
            subject_key="dt:hero:plus-mi",
            asset_path=self.asset_path,
            revision=self.before_rev,
            extra_revisions=(
                MemoryRevision(
                    asset_path=self.other_asset_path,
                    revision=self.other_rev,
                    revision_stable=True,
                ),
            ),
        )
        already_current_id = self._add_memory_record(
            subject_key="dt:hero:new-rev",
            asset_path=self.asset_path,
            revision=self.after_rev,
        )
        unrelated_id = self._add_memory_record(
            subject_key="mi:unrelated:v1",
            asset_path=self.other_asset_path,
            revision=self.other_rev,
        )

        bridge = _make_non_bp_bridge(
            self.paths["project_path"],
            self.asset_path,
            self.asset_class,
            on_save=lambda: self.package_file.write_bytes(self.after_bytes),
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
            memory_service=self.memory_service,
            tool_profile="live-write",
        )

        _, planned = asyncio.run(
            server.call_tool(
                "ue_asset_property",
                {
                    "action": "set",
                    "asset_path": self.asset_path,
                    "property_path": "MaxHealth",
                    "value": True,
                },
            )
        )
        self.assertTrue(planned["ok"], planned)

        _, applied = asyncio.run(
            server.call_tool(
                "ue_asset_property",
                {
                    "action": "apply",
                    "plan_id": planned["planId"],
                    "confirmation": f"LIVE APPLY {planned['planId']}",
                },
            )
        )
        self.assertTrue(applied["ok"], applied)

        _, preview = asyncio.run(
            server.call_tool(
                "ue_save_asset",
                {
                    "asset_path": self.asset_path,
                    "mode": "Preview",
                    "verification_mode": "resident",
                },
            )
        )
        self.assertTrue(preview["ok"], preview)
        save_receipt = preview["saveReceipt"]

        _, saved = asyncio.run(
            server.call_tool(
                "ue_save_asset",
                {
                    "asset_path": self.asset_path,
                    "mode": "Commit",
                    "save_receipt": save_receipt,
                    "confirmation": f"SAVE {save_receipt}",
                    "verification_mode": "resident",
                },
            )
        )
        self.assertTrue(saved["ok"], saved)
        self.assertTrue(saved["saved"])
        self.assertEqual(saved["childUnrealProcessCount"], 0)
        self.assertEqual(get_session_ledger().stats()["spawnedCount"], 0)

        # Post-save live overlay auto-refresh
        self.assertTrue(saved["overlayRefreshed"])
        overlay_record = get_session_overlay().get(self.asset_path)
        self.assertIsNotNone(overlay_record)
        self.assertEqual(overlay_record["assetClass"], DATATABLE_CLASS)
        self.assertEqual(overlay_record["revision"], self.after_rev)

        _, get_asset_res = asyncio.run(
            server.call_tool(
                "ue_get_asset",
                {
                    "asset_path": self.asset_path,
                    "sections": ["overlay"],
                },
            )
        )
        self.assertTrue(get_asset_res["ok"], get_asset_res)
        self.assertEqual(get_asset_res["source"], "overlay")
        self.assertFalse(get_asset_res["overlay"]["overlayStale"])
        self.assertEqual(get_asset_res["overlay"]["revision"], self.after_rev)

        # Targeted incremental Memory invalidation
        invalidated_ids = set(saved["memoryInvalidatedRecordIds"])
        self.assertEqual(invalidated_ids, {stale_target_id, multi_asset_id})
        self.assertEqual(
            self.memory_service.get_record(stale_target_id, record_hit=False).status,
            MemoryStatus.STALE,
        )
        self.assertEqual(
            self.memory_service.get_record(multi_asset_id, record_hit=False).status,
            MemoryStatus.STALE,
        )
        self.assertEqual(
            self.memory_service.get_record(already_current_id, record_hit=False).status,
            MemoryStatus.VALID,
        )
        self.assertEqual(
            self.memory_service.get_record(unrelated_id, record_hit=False).status,
            MemoryStatus.VALID,
        )

    def test_invalidate_asset_revision_noop_without_memory_db_file(self) -> None:
        fresh_memory = ProjectMemoryService(
            database_path=self.root / "absent" / "memory.sqlite3",
            project_key=self.project_key,
        )
        result = fresh_memory.invalidate_asset_revision(self.asset_path, self.after_rev)
        self.assertEqual(result.checked_record_ids, ())
        self.assertEqual(result.stale_record_ids, ())
        self.assertFalse(fresh_memory.database_path.exists())

    def test_post_save_verification_failure_consumes_receipt_and_surfaces_recovery_details(self) -> None:
        from ue_agent_kit.agent_workflow import PatchWorkflowService
        from ue_agent_kit.workflow_common import WorkflowError

        bridge = _make_non_bp_bridge(
            self.paths["project_path"],
            self.asset_path,
            self.asset_class,
            on_save=lambda: self.package_file.write_bytes(self.after_bytes),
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
            subprocess_enabled=True,
            inline_policy=synthesize_dev_policy("Game", commit_enabled=True),
            require_engine_binaries=False,
        )
        workflow = PatchWorkflowService(
            IndexQueryService(self.db_path),
            config,
            live_editor_service=bridge,
            memory_service=self.memory_service,
        )
        workflow._export_refresh_candidate = lambda *args, **kwargs: {  # type: ignore[method-assign]
            "revision": "sha256:0000000000000000000000000000000000000000000000000000000000000000"
        }
        workflow._assert_subprocess_enabled = lambda *args, **kwargs: None  # type: ignore[method-assign]
        preview = workflow.save_authorized_asset(
            self.asset_path,
            mode="Preview",
            verification_mode="immediate",
        )
        with self.assertRaises(WorkflowError) as ctx:
            workflow.save_authorized_asset(
                self.asset_path,
                mode="Commit",
                save_receipt=preview["saveReceipt"],
                confirmation=f"SAVE {preview['saveReceipt']}",
                verification_mode="immediate",
            )
        self.assertEqual(ctx.exception.code, "authorized-save-verification-failed")
        self.assertTrue(ctx.exception.details.get("savedOnDisk"))
        self.assertEqual(ctx.exception.details.get("backupId"), preview["saveReceipt"])
        self.assertEqual(ctx.exception.details.get("backupManifestId"), "manifest.json")
        self.assertIn(
            str(preview["saveReceipt"]),
            str(ctx.exception.details.get("backupDirectory", "")),
        )
        self.assertEqual(ctx.exception.details.get("backupFileName"), self.package_file.name)
        hint = str(ctx.exception.details.get("recoveryHint", ""))
        self.assertIn("ue_live_write", hint)
        self.assertIn("copy", hint)
        self.assertNotIn("ue-agent patch rollback", hint)
        # Even if the package becomes dirty again, replaying the same receipt fails cleanly
        # as save-receipt-invalid (consumed), NOT backup-exists.
        bridge.dirty = True
        with self.assertRaises(WorkflowError) as retry_ctx:
            workflow.save_authorized_asset(
                self.asset_path,
                mode="Commit",
                save_receipt=preview["saveReceipt"],
                confirmation=f"SAVE {preview['saveReceipt']}",
                verification_mode="immediate",
            )
        self.assertEqual(retry_ctx.exception.code, "save-receipt-invalid")


if __name__ == "__main__":
    unittest.main()

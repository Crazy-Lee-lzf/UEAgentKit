from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path


TOOL_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = TOOL_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ue_agent_kit.database import open_database, set_metadata  # noqa: E402
from ue_agent_kit.memory_service import (  # noqa: E402
    ProjectMemoryService,
    ProjectMemoryServiceError,
)
from ue_agent_kit.project_memory import (  # noqa: E402
    MemoryRecordDraft,
    MemoryRecordType,
    MemoryRevision,
    MemoryScope,
    MemoryScopeType,
    MemorySourceKind,
    MemoryStatus,
    create_memory_record,
    invalidate_memory_revisions,
    open_project_memory_database,
)


PROJECT = "测试项目"
OTHER_PROJECT = "其他项目"
ASSET = "/Game/Characters/BP_Player.BP_Player"


class ProjectMemoryServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ueak_memory_service_")
        root = Path(self.temporary.name)
        self.memory_path = root / "memory.sqlite3"
        self.index_path = root / "index.sqlite3"
        self.service = ProjectMemoryService(database_path=self.memory_path, project_key=PROJECT)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def draft(
        self,
        *,
        project_key: str = PROJECT,
        record_type: MemoryRecordType = MemoryRecordType.PROJECT_FACT,
        subject_key: str = "asset:player:max-health",
        title: str = "Player max health",
        body: str = "Player max health is 100.",
        source_kind: MemorySourceKind = MemorySourceKind.USER_CONFIRMED,
        scopes: tuple[MemoryScope, ...] = (MemoryScope(MemoryScopeType.ASSET, ASSET),),
        revision_set: tuple[MemoryRevision, ...] = (),
    ) -> MemoryRecordDraft:
        return MemoryRecordDraft(
            project_key=project_key,
            record_type=record_type,
            subject_key=subject_key,
            title=title,
            body=body,
            source_kind=source_kind,
            source_ref="test",
            scopes=scopes,
            revision_set=revision_set,
        )

    def write_index(
        self,
        *,
        project_key: str = PROJECT,
        revision: str = "sha256:a",
        include_code_profile: bool = False,
        unrevisioned_assets: tuple[str, ...] = (),
    ) -> None:
        with open_database(self.index_path) as connection:
            set_metadata(connection, "project_key", project_key)
            connection.execute("DELETE FROM assets")
            connection.execute(
                """
                INSERT INTO assets(
                    asset_path,
                    asset_name,
                    package_name,
                    revision_value,
                    schema_version,
                    exporter_version,
                    profile,
                    canonical_sha256,
                    canonical_relpath,
                    indexed_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ASSET,
                    "BP_Player",
                    "/Game/Characters/BP_Player",
                    revision,
                    "1.1",
                    "0.5.5",
                    "index",
                    "canonical",
                    "canonical/player.json",
                    "2026-07-29T00:00:00.000Z",
                ),
            )
            if include_code_profile:
                connection.execute(
                    """
                    INSERT INTO assets(
                        asset_path,
                        asset_name,
                        package_name,
                        revision_value,
                        schema_version,
                        exporter_version,
                        profile,
                        canonical_sha256,
                        canonical_relpath,
                        indexed_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "Source/Game/Public/Hero.h",
                        "Hero",
                        "Source/Game/Public/Hero",
                        "sha256:code",
                        "1.1",
                        "0.5.5",
                        "code",
                        "canonical/hero.json",
                        "canonical/hero.json",
                        "2026-07-29T00:00:00.000Z",
                    ),
                )
            for unrevisioned_path in unrevisioned_assets:
                asset_name = unrevisioned_path.rsplit(".", 1)[-1]
                package_name = unrevisioned_path.rsplit(".", 1)[0]
                connection.execute(
                    """
                    INSERT INTO assets(
                        asset_path,
                        asset_name,
                        package_name,
                        revision_value,
                        schema_version,
                        exporter_version,
                        profile,
                        canonical_sha256,
                        canonical_relpath,
                        indexed_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        unrevisioned_path,
                        asset_name,
                        package_name,
                        "",
                        "1.1",
                        "0.9.0",
                        "asset-index",
                        "canonical-reg",
                        "canonical/registry.json",
                        "2026-11-21T00:00:00.000Z",
                    ),
                )
            connection.commit()
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def test_status_initializes_database_and_reports_counts(self) -> None:
        empty = self.service.status()
        self.assertEqual(empty.project_key, PROJECT)
        self.assertEqual(empty.record_count, 0)
        self.assertEqual(empty.counts_by_type, {})
        self.assertEqual(empty.counts_by_status, {})

        record = self.service.add_record(self.draft())
        status = self.service.status()
        self.assertEqual(status.record_count, 1)
        self.assertEqual(status.counts_by_type, {MemoryRecordType.PROJECT_FACT.value: 1})
        self.assertEqual(status.counts_by_status, {MemoryStatus.VALID.value: 1})
        self.assertEqual(self.service.get_record(record.record_id).record_id, record.record_id)

    def test_add_record_rejects_non_fixed_project(self) -> None:
        with self.assertRaisesRegex(TypeError, "MemoryRecordDraft"):
            self.service.add_record(object())  # type: ignore[arg-type]
        with self.assertRaisesRegex(ProjectMemoryServiceError, "fixed project") as raised:
            self.service.add_record(self.draft(project_key=OTHER_PROJECT))
        self.assertEqual(raised.exception.code, "memory-project-mismatch")
        self.assertFalse(self.memory_path.exists())

    def test_get_record_rejects_record_from_another_project(self) -> None:
        with open_project_memory_database(self.memory_path) as connection:
            other = create_memory_record(connection, self.draft(project_key=OTHER_PROJECT))
        with self.assertRaisesRegex(ProjectMemoryServiceError, "another project") as raised:
            self.service.get_record(other.record_id)
        self.assertEqual(raised.exception.code, "memory-record-project-mismatch")

    def test_search_is_fixed_project_filtered_and_supports_scope(self) -> None:
        expected = self.service.add_record(self.draft())
        with open_project_memory_database(self.memory_path) as connection:
            create_memory_record(
                connection,
                self.draft(project_key=OTHER_PROJECT, body="Player max health is 999."),
            )

        result = self.service.search_records(
            query="max health",
            scope_type=MemoryScopeType.ASSET,
            scope_key=ASSET,
        )
        self.assertEqual([hit.record.record_id for hit in result.hits], [expected.record_id])
        self.assertIsInstance(result.hits[0].rank, float)
        self.assertEqual(result.retrieval_mode, "fts")
        quoted = self.service.search_records(query='max "health"')
        self.assertEqual([hit.record.record_id for hit in quoted.hits], [expected.record_id])
        with self.assertRaisesRegex(ValueError, "searchable token"):
            self.service.search_records(query='""')

    def test_search_excludes_stale_by_default_but_can_include_it(self) -> None:
        record = self.service.add_record(
            self.draft(
                source_kind=MemorySourceKind.TOOL_OBSERVED,
                revision_set=(MemoryRevision(ASSET, "sha256:a"),),
            )
        )
        with open_project_memory_database(self.memory_path) as connection:
            invalidate_memory_revisions(
                connection,
                project_key=PROJECT,
                current_revisions={ASSET: "sha256:b"},
            )

        self.assertEqual(self.service.search_records(query="max health").hits, ())
        result = self.service.search_records(query="max health", statuses=(MemoryStatus.STALE,))
        self.assertEqual([hit.record.record_id for hit in result.hits], [record.record_id])

    def test_validate_against_index_marks_mismatched_revision_stale(self) -> None:
        record = self.service.add_record(
            self.draft(
                source_kind=MemorySourceKind.TOOL_OBSERVED,
                revision_set=(MemoryRevision(ASSET, "sha256:a"),),
            )
        )
        self.write_index(revision="sha256:a")
        matching = self.service.validate_against_index(self.index_path)
        self.assertEqual(matching.indexed_asset_count, 1)
        self.assertEqual(matching.invalidation.checked_record_ids, (record.record_id,))
        self.assertEqual(matching.invalidation.stale_record_ids, ())

        self.write_index(revision="sha256:b")
        mismatched = self.service.validate_against_index(self.index_path)
        self.assertEqual(mismatched.invalidation.stale_record_ids, (record.record_id,))
        self.assertEqual(self.service.get_record(record.record_id).status, MemoryStatus.STALE)

    def test_validate_against_index_tolerates_code_profile_revisions(self) -> None:
        # DEF-13: the revision map comes from the whole index, and a code-profile
        # row's path is a project-relative source file, not /Game/. Validating the
        # map up front with a /Game/ prefix check raised ValueError on any index
        # that had a code index -- before a single record was examined.
        record = self.service.add_record(
            self.draft(
                source_kind=MemorySourceKind.TOOL_OBSERVED,
                revision_set=(MemoryRevision(ASSET, "sha256:a"),),
            )
        )
        self.write_index(revision="sha256:a", include_code_profile=True)

        matching = self.service.validate_against_index(self.index_path)

        self.assertEqual(matching.indexed_asset_count, 2)
        self.assertEqual(matching.invalidation.checked_record_ids, (record.record_id,))
        self.assertEqual(matching.invalidation.stale_record_ids, ())
        self.assertEqual(self.service.get_record(record.record_id).status, MemoryStatus.VALID)

    def test_validate_against_index_keeps_registry_only_records_valid_as_unverifiable(self) -> None:
        # DEF-13 second half: -RegistryOnly catalogue rows sit in assets with an
        # empty revision_value. validate_against_index must report them as
        # unverifiable rather than marking records referencing them stale as missing.
        registry_only_asset = "/Game/Config/DT_Weapons.DT_Weapons"
        missing_asset = "/Game/Config/DT_Deleted.DT_Deleted"
        dt_record = self.service.add_record(
            self.draft(
                subject_key="asset:dt-weapons",
                source_kind=MemorySourceKind.TOOL_OBSERVED,
                revision_set=(MemoryRevision(registry_only_asset, "sha256:dt1"),),
            )
        )
        missing_record = self.service.add_record(
            self.draft(
                subject_key="asset:dt-deleted",
                source_kind=MemorySourceKind.TOOL_OBSERVED,
                revision_set=(MemoryRevision(missing_asset, "sha256:gone"),),
            )
        )
        self.write_index(revision="sha256:a", unrevisioned_assets=(registry_only_asset,))

        result = self.service.validate_against_index(self.index_path)

        self.assertEqual(result.indexed_asset_count, 1)
        self.assertEqual(result.unrevisioned_asset_count, 1)
        self.assertEqual(result.invalidation.stale_record_ids, (missing_record.record_id,))
        self.assertEqual(
            result.invalidation.unverifiable,
            {dt_record.record_id: (registry_only_asset,)},
        )
        self.assertEqual(self.service.get_record(dt_record.record_id).status, MemoryStatus.VALID)
        self.assertEqual(self.service.get_record(missing_record.record_id).status, MemoryStatus.STALE)

    def test_validate_against_index_rejects_other_project(self) -> None:
        self.write_index(project_key=OTHER_PROJECT)
        with self.assertRaisesRegex(ProjectMemoryServiceError, "does not match") as raised:
            self.service.validate_against_index(self.index_path)
        self.assertEqual(raised.exception.code, "memory-index-project-mismatch")
        self.assertFalse(self.memory_path.exists())

    def test_service_supersede_keeps_fixed_project_boundary(self) -> None:
        first = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.TASK_RECORD,
                subject_key="task:memory-service",
                body="Old result.",
            )
        )
        replacement = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.TASK_RECORD,
                subject_key="task:memory-service",
                body="New result.",
            )
        )
        superseded = self.service.mark_superseded(
            record_id=first.record_id,
            replacement_record_id=replacement.record_id,
            reason="result-updated",
        )
        self.assertEqual(superseded.status, MemoryStatus.SUPERSEDED)
        self.assertEqual(superseded.superseded_by_record_id, replacement.record_id)

    def test_realtime_get_injection_context_prioritizes_scopes_types_and_query(self) -> None:
        fact = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.PROJECT_FACT,
                subject_key="fact:combat:general",
                title="General combat fact",
                body="General combat fact matching damage query.",
                source_kind=MemorySourceKind.USER_CONFIRMED,
                scopes=(MemoryScope(MemoryScopeType.PROJECT, PROJECT),),
            )
        )
        rule_global = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.PROJECT_RULE,
                subject_key="rule:global",
                title="Global project rule",
                body="Always validate before saving packages.",
                source_kind=MemorySourceKind.USER_CONFIRMED,
                scopes=(MemoryScope(MemoryScopeType.PROJECT, PROJECT),),
            )
        )
        issue_scoped = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.KNOWN_ISSUE,
                subject_key="issue:hero",
                title="BP_PlayerCharacter known issue",
                body="Known issue on BP_PlayerCharacter replication.",
                source_kind=MemorySourceKind.USER_CONFIRMED,
                scopes=(MemoryScope(MemoryScopeType.ASSET, ASSET, {"assetClass": "Blueprint"}),),
            )
        )
        decision_dir = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.DECISION_RECORD,
                subject_key="decision:characters-dir",
                title="Characters folder decision",
                body="All /Game/Characters assets share the base pawn interface.",
                source_kind=MemorySourceKind.USER_CONFIRMED,
                scopes=(MemoryScope(MemoryScopeType.ASSET, "/Game/Characters"),),
            )
        )

        payload = self.service.get_injection_context(
            query="damage",
            asset_paths=(ASSET,),
            asset_classes=("Blueprint",),
        )
        self.assertTrue(payload["available"])
        self.assertFalse(payload["stale"])
        self.assertFalse(payload["truncated"])
        self.assertEqual(payload["l3Count"], 3)
        self.assertEqual(payload["l2Count"], 1)
        self.assertEqual(
            payload["recordIds"],
            [
                issue_scoped.record_id,
                decision_dir.record_id,
                rule_global.record_id,
                fact.record_id,
            ],
        )

    def test_realtime_get_injection_context_excludes_stale_superseded_and_ephemeral(self) -> None:
        valid_rule = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.PROJECT_RULE,
                subject_key="rule:keep",
                title="Active rule",
                body="Keep this active rule.",
                source_kind=MemorySourceKind.USER_CONFIRMED,
            )
        )
        stale_candidate = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.KNOWN_ISSUE,
                subject_key="issue:stale",
                title="Stale known issue",
                body="Should become stale and be excluded.",
                source_kind=MemorySourceKind.TOOL_OBSERVED,
                revision_set=(MemoryRevision(ASSET, "sha256:old"),),
            )
        )
        with open_project_memory_database(self.memory_path) as connection:
            invalidate_memory_revisions(
                connection,
                project_key=PROJECT,
                current_revisions={ASSET: "sha256:new"},
            )
        self.assertEqual(self.service.get_record(stale_candidate.record_id).status, MemoryStatus.STALE)

        old_decision = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.DECISION_RECORD,
                subject_key="decision:replace",
                title="Old decision",
                body="Superseded decision body.",
                source_kind=MemorySourceKind.USER_CONFIRMED,
            )
        )
        new_decision = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.DECISION_RECORD,
                subject_key="decision:replace",
                title="New decision",
                body="Replacement decision body.",
                source_kind=MemorySourceKind.USER_CONFIRMED,
            )
        )
        self.service.mark_superseded(
            record_id=old_decision.record_id,
            replacement_record_id=new_decision.record_id,
            reason="superseded",
        )
        self.service.confirm_record(record_id=new_decision.record_id, reason="confirmed")

        # Unverified model-inferred record, taskRecord, and runtimeEvidence must be excluded.
        self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.PROJECT_FACT,
                subject_key="fact:unverified",
                title="Unverified fact",
                body="Model inferred unverified fact.",
                source_kind=MemorySourceKind.MODEL_INFERRED,
            )
        )
        self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.TASK_RECORD,
                subject_key="task:ephemeral",
                title="Completed task record",
                body="Task record body must not auto-inject.",
                source_kind=MemorySourceKind.USER_CONFIRMED,
            )
        )
        self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.RUNTIME_EVIDENCE,
                subject_key="evidence:ephemeral",
                title="Runtime evidence log",
                body="Runtime evidence body must not auto-inject.",
                source_kind=MemorySourceKind.USER_CONFIRMED,
            )
        )

        payload = self.service.get_injection_context(query="decision rule")
        self.assertTrue(payload["available"])
        self.assertEqual(
            set(payload["recordIds"]),
            {valid_rule.record_id, new_decision.record_id},
        )
        self.assertNotIn("Stale known issue", payload["text"])
        self.assertNotIn("Superseded decision body", payload["text"])
        self.assertNotIn("Unverified fact", payload["text"])
        self.assertNotIn("Task record body", payload["text"])
        self.assertNotIn("Runtime evidence body", payload["text"])

    def test_realtime_get_injection_context_enforces_strict_token_and_char_budget(self) -> None:
        for index in range(15):
            self.service.add_record(
                self.draft(
                    record_type=MemoryRecordType.PROJECT_RULE,
                    subject_key=f"rule:budget:{index:02d}",
                    title=f"Budget rule {index:02d}",
                    body=("Strict token budget verification sentence. " * 8) + f"#{index:02d}",
                    source_kind=MemorySourceKind.USER_CONFIRMED,
                )
            )
        default_payload = self.service.get_injection_context()
        self.assertTrue(default_payload["available"])
        self.assertTrue(default_payload["truncated"])
        self.assertLessEqual(default_payload["contentChars"], 3200)
        self.assertLessEqual(default_payload["estimatedTokens"], 800)

        tight_payload = self.service.get_injection_context(max_chars=400, max_estimated_tokens=100)
        self.assertTrue(tight_payload["available"])
        self.assertTrue(tight_payload["truncated"])
        self.assertLessEqual(tight_payload["contentChars"], 400)
        self.assertLessEqual(tight_payload["estimatedTokens"], 100)
        self.assertEqual(tight_payload["l3Count"], 1)

    def test_v7_database_with_populated_legacy_tables_opens_and_queries_cleanly(self) -> None:
        rule = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.PROJECT_RULE,
                subject_key="rule:v7-compat",
                title="v7 backward compatibility rule",
                body="Existing v7 databases with legacy tables must open with zero data loss.",
                source_kind=MemorySourceKind.USER_CONFIRMED,
            )
        )
        with open_project_memory_database(self.memory_path) as connection:
            connection.execute(
                """
                INSERT INTO memory_evidence_chains(
                    chain_id, project_key, hypothesis, context_json, verdict,
                    confidence, created_at_utc, verified_at_utc
                ) VALUES ('chain_legacy', ?, 'hyp', '{}', 'inconclusive', 'medium',
                          '2026-09-01T00:00:00Z', '')
                """,
                (PROJECT,),
            )
            connection.execute(
                """
                INSERT INTO memory_l0_events(
                    event_id, project_key, event_kind, occurred_at_utc, source_ref,
                    artifact_ref, artifact_digest, lifecycle_state, outcome,
                    asset_paths_json, change_set_id, hypothesis_id, details_json, distilled
                ) VALUES ('l0_legacy', ?, 'live_write', '2026-09-01T00:00:00Z', 'src',
                          'art.json', 'sha256:00', 'applied', 'success', '[]', '', 'chain_legacy', '{}', 0)
                """,
                (PROJECT,),
            )
            connection.execute(
                """
                INSERT INTO memory_embeddings(
                    record_id, model_id, dim, content_sha256, embedding, created_at_utc, updated_at_utc
                ) VALUES (?, 'legacy-model', 4, ?, ?, '2026-09-01T00:00:00Z', '2026-09-01T00:00:00Z')
                """,
                (rule.record_id, rule.content_sha256, b"\x00" * 16),
            )
            connection.execute(
                """
                INSERT INTO memory_context_state(
                    project_key, source_generation, built_generation, snapshot_id,
                    index_snapshot_id, source_digest, built_at_utc
                ) VALUES (?, 3, 3, 'ctxsnap_legacy', 'sha256:idx', 'sha256:src', '2026-09-01T00:00:00Z')
                """,
                (PROJECT,),
            )
            connection.execute(
                """
                INSERT INTO memory_context_entries(
                    entry_id, project_key, layer, context_key, ordinal, title, body,
                    match_json, source_bindings_json, content_sha256
                ) VALUES ('ctx_legacy', ?, 'L3', 'key_legacy', 0, 'legacy', 'legacy body',
                          '{}', '[]', 'sha256:entry')
                """,
                (PROJECT,),
            )
            connection.commit()

        reopened = ProjectMemoryService(database_path=self.memory_path, project_key=PROJECT)
        status = reopened.status()
        self.assertEqual(status.schema_version, 8)
        self.assertEqual(status.record_count, 1)
        injected = reopened.get_injection_context(query="compatibility")
        self.assertTrue(injected["available"])
        self.assertIn("v7 backward compatibility rule", injected["text"])
        with open_project_memory_database(self.memory_path) as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM memory_l0_events").fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM memory_context_entries").fetchone()[0],
                1,
            )

    def test_v7_to_v8_lossless_migration_preserves_digests_and_audit_report(self) -> None:
        import sqlite3
        from ue_agent_kit.memory_reports import build_memory_audit_report
        from ue_agent_kit.memory_schema import MEMORY_MIGRATIONS

        v7_path = Path(self.temporary.name) / "genuine-v7.sqlite3"
        raw = sqlite3.connect(v7_path)
        try:
            for migration in MEMORY_MIGRATIONS:
                if migration.version > 7:
                    continue
                raw.executescript(migration.sql)
                if migration.apply is not None:
                    migration.apply(raw)
                raw.execute(
                    "INSERT INTO memory_schema_migrations(version, description, applied_at_utc) VALUES (?, ?, ?)",
                    (migration.version, migration.description, "2026-10-01T00:00:00Z"),
                )
                raw.execute(f"PRAGMA user_version = {migration.version}")
                raw.commit()
            created = create_memory_record(
                raw,
                self.draft(
                    record_type=MemoryRecordType.PROJECT_RULE,
                    subject_key="rule:v7-migration-audit",
                    title="V7 migration audit rule",
                    body="Must survive v7->v8 migration with identical digests.",
                    source_kind=MemorySourceKind.USER_CONFIRMED,
                ),
            )
            before_events = raw.execute(
                "SELECT event_id, record_id, from_status, to_status, reason FROM memory_status_events ORDER BY event_id"
            ).fetchall()
            self.assertEqual(int(raw.execute("PRAGMA user_version").fetchone()[0]), 7)
        finally:
            raw.close()

        v7_service = ProjectMemoryService(database_path=v7_path, project_key=PROJECT)
        status = v7_service.status()
        self.assertEqual(status.schema_version, 8)
        loaded = v7_service.get_record(created.record_id, record_hit=False)
        self.assertEqual(loaded.record_id, created.record_id)
        self.assertEqual(loaded.content_sha256, created.content_sha256)
        self.assertEqual(loaded.evidence_sha256, created.evidence_sha256)
        self.assertEqual(loaded.hit_count, 0)
        self.assertEqual(loaded.last_used_at_utc, "")
        self.assertEqual(loaded.archived_at_utc, "")

        with open_project_memory_database(v7_path) as connection:
            after_events = [
                tuple(row)
                for row in connection.execute(
                    "SELECT event_id, record_id, from_status, to_status, reason FROM memory_status_events ORDER BY event_id"
                ).fetchall()
            ]
            self.assertEqual(after_events, [tuple(row) for row in before_events])
            tables = {
                str(row[0])
                for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            }
            self.assertIn("memory_aliases", tables)

        report = build_memory_audit_report(v7_service)
        self.assertEqual(report["memorySchemaVersion"], 8)
        self.assertTrue(report["integrity"]["allRecordDigestsVerified"])
        self.assertEqual(report["recordCount"], 1)

    def test_cpp_source_revision_anchors_validate_against_code_profile_index(self) -> None:
        cpp_path = "Source/Game/Public/Hero.h"
        for invalid_path in (
            "Source/../Secret.h",
            "Source\\Game\\Public\\Hero.h",
            "C:/Source/Game/Public/Hero.h",
            "Source/",
            "Plugins/Other/File.h",
        ):
            with self.subTest(invalid_path=invalid_path):
                with self.assertRaisesRegex(ValueError, "/Game/|Source/"):
                    self.service.add_record(
                        self.draft(
                            subject_key="code:invalid",
                            source_kind=MemorySourceKind.TOOL_OBSERVED,
                            revision_set=(MemoryRevision(invalid_path, "sha256:code"),),
                        )
                    )

        code_record = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.PROJECT_FACT,
                subject_key="code:hero-header",
                title="AHero header contract",
                body="Hero.h defines the primary combat attribute set.",
                source_kind=MemorySourceKind.TOOL_OBSERVED,
                scopes=(MemoryScope(MemoryScopeType.FILE, cpp_path),),
                revision_set=(MemoryRevision(cpp_path, "sha256:code"),),
            )
        )
        self.assertEqual(code_record.status, MemoryStatus.VALID)
        self.assertEqual(code_record.revision_set[0].asset_path, cpp_path)

        self.write_index(revision="sha256:a", include_code_profile=True)
        matching = self.service.validate_against_index(self.index_path)
        self.assertIn(code_record.record_id, matching.invalidation.checked_record_ids)
        self.assertEqual(matching.invalidation.stale_record_ids, ())
        self.assertEqual(self.service.get_record(code_record.record_id).status, MemoryStatus.VALID)

        with open_database(self.index_path) as connection:
            connection.execute(
                "UPDATE assets SET revision_value = 'sha256:code-v2' WHERE asset_path = ?",
                (cpp_path,),
            )
            connection.commit()
        mismatched = self.service.validate_against_index(self.index_path)
        self.assertEqual(mismatched.invalidation.stale_record_ids, (code_record.record_id,))
        self.assertEqual(self.service.get_record(code_record.record_id).status, MemoryStatus.STALE)

    def test_batch_get_records_increments_hit_count_without_changing_digests(self) -> None:
        first = self.service.add_record(
            self.draft(subject_key="hit:1", title="First hit record", body="First body.")
        )
        second = self.service.add_record(
            self.draft(subject_key="hit:2", title="Second hit record", body="Second body.")
        )
        self.assertEqual(first.hit_count, 0)
        self.assertEqual(second.hit_count, 0)

        fetched = self.service.get_records((first.record_id, second.record_id))
        self.assertEqual(len(fetched), 2)
        self.assertEqual(fetched[0].hit_count, 1)
        self.assertEqual(fetched[1].hit_count, 1)
        self.assertTrue(fetched[0].last_used_at_utc)
        self.assertEqual(fetched[0].content_sha256, first.content_sha256)
        self.assertEqual(fetched[0].evidence_sha256, first.evidence_sha256)

        again = self.service.get_record(first.record_id)
        self.assertEqual(again.hit_count, 2)
        self.assertEqual(again.content_sha256, first.content_sha256)

        with self.assertRaisesRegex(ValueError, "8"):
            self.service.get_records([first.record_id] * 9)

    def test_aliases_crud_matching_and_toc_generation(self) -> None:
        saved = self.service.upsert_alias(
            alias="盔甲",
            canonical="Genmech",
            scope_roots=("/Game/Characters/Genmech", "Source/Game/Public/Genmech.h"),
            notes="Genmech armor assets",
        )
        self.assertEqual(saved.alias, "盔甲")
        self.assertEqual(saved.canonical, "Genmech")
        self.assertEqual(
            saved.scope_roots,
            ("/Game/Characters/Genmech", "Source/Game/Public/Genmech.h"),
        )

        updated = self.service.upsert_alias(
            alias="盔甲",
            canonical="BP_Genmech",
            scope_roots=("/Game/Characters/Genmech",),
            notes="Updated canonical",
        )
        self.assertEqual(updated.alias_id, saved.alias_id)
        self.assertEqual(updated.canonical, "BP_Genmech")

        self.assertEqual(len(self.service.list_aliases()), 1)
        self.assertEqual(len(self.service.list_aliases(query="Genmech")), 1)
        matched = self.service.match_aliases("请帮我检查盔甲蓝图的材质参数")
        self.assertEqual([item.canonical for item in matched], ["BP_Genmech"])

        self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.PROJECT_RULE,
                subject_key="rule:genmech",
                title="Genmech material rule",
                body="Always use MI_Genmech master instance.",
            )
        )
        toc = self.service.get_toc(max_chars=2000)
        self.assertLessEqual(toc["contentChars"], 2000)
        self.assertEqual(toc["projectRuleCount"], 1)
        self.assertEqual(toc["aliasCount"], 1)
        self.assertEqual(toc["aliases"][0]["alias"], "盔甲")

        self.assertTrue(self.service.delete_alias(alias="盔甲"))
        self.assertFalse(self.service.delete_alias(alias="盔甲"))
        self.assertEqual(self.service.list_aliases(), ())

    def test_add_record_attaches_similar_existing_records_and_length_warning(self) -> None:
        first = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.KNOWN_ISSUE,
                subject_key="issue:first",
                title="First asset issue",
                body="First issue on the shared asset scope.",
                scopes=(MemoryScope(MemoryScopeType.ASSET, ASSET),),
            )
        )
        self.assertEqual(first.similar_existing_records, ())
        self.assertEqual(first.length_warning, "")

        long_body = "A" * 1600
        second = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.KNOWN_ISSUE,
                subject_key="issue:second",
                title="Second asset issue",
                body=long_body,
                scopes=(MemoryScope(MemoryScopeType.ASSET, ASSET),),
            )
        )
        self.assertEqual(len(second.similar_existing_records), 1)
        self.assertEqual(second.similar_existing_records[0]["recordId"], first.record_id)
        self.assertIn("1500", second.length_warning)

    def test_get_hints_for_paths_prioritizes_exact_scope_and_type_and_increments_hits(self) -> None:
        target_asset = "/Game/Characters/Genmech/BP_Genmech.BP_Genmech"
        parent_dir = "/Game/Characters/Genmech"

        # Exact asset knownIssue vs exact asset projectRule vs parent dir projectRule vs exact projectFact
        exact_fact = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.PROJECT_FACT,
                subject_key="genmech:fact",
                title="Genmech fact",
                body="Genmech uses skeletal mesh.",
                scopes=(MemoryScope(MemoryScopeType.ASSET, target_asset),),
            )
        )
        exact_issue = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.KNOWN_ISSUE,
                subject_key="genmech:issue",
                title="Genmech known issue",
                body="Genmech socket offset bug.",
                scopes=(MemoryScope(MemoryScopeType.ASSET, target_asset),),
            )
        )
        exact_rule = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.PROJECT_RULE,
                subject_key="genmech:rule",
                title="Genmech exact rule",
                body="Genmech rule body.",
                scopes=(MemoryScope(MemoryScopeType.ASSET, target_asset),),
            )
        )
        parent_rule = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.PROJECT_RULE,
                subject_key="genmech:parent-rule",
                title="Genmech folder rule",
                body="All Genmech assets follow folder convention.",
                scopes=(MemoryScope(MemoryScopeType.ASSET, parent_dir),),
            )
        )
        # Ephemeral runtimeEvidence and archived records must be excluded.
        ephemeral = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.RUNTIME_EVIDENCE,
                subject_key="genmech:runtime",
                title="Ephemeral log",
                body="Should not appear in hints.",
                scopes=(MemoryScope(MemoryScopeType.ASSET, target_asset),),
            )
        )
        archived_rule = self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.PROJECT_RULE,
                subject_key="genmech:archived-rule",
                title="Archived rule",
                body="Archived rule should not appear.",
                scopes=(MemoryScope(MemoryScopeType.ASSET, target_asset),),
            )
        )
        with open_project_memory_database(self.memory_path) as connection:
            connection.execute(
                "UPDATE memory_records SET archived_at_utc = '2026-11-21T00:00:00Z' WHERE record_id = ?",
                (archived_rule.record_id,),
            )
            connection.commit()

        hints = self.service.get_hints_for_paths((target_asset,), max_hints=3)
        self.assertEqual(len(hints), 3)
        for hint in hints:
            self.assertEqual(set(hint.keys()), {"id", "type", "title"})
        # Exact matches (rule > issue > fact) rank ahead of parent folder rule.
        self.assertEqual(
            [h["id"] for h in hints],
            [exact_rule.record_id, exact_issue.record_id, exact_fact.record_id],
        )
        self.assertNotIn(ephemeral.record_id, [h["id"] for h in hints])
        self.assertNotIn(archived_rule.record_id, [h["id"] for h in hints])

        # Parent folder match works when querying another asset under the same folder.
        sibling_hints = self.service.get_hints_for_paths(
            ("/Game/Characters/Genmech/BP_Other.BP_Other",),
            max_hints=3,
        )
        self.assertEqual([h["id"] for h in sibling_hints], [parent_rule.record_id])

        # Unrelated path returns empty list.
        self.assertEqual(
            self.service.get_hints_for_paths(("/Game/UI/WBP_Main.WBP_Main",)),
            [],
        )

        # R0 read-only piggyback hints must NOT mutate SQLite hit_count.
        self.assertEqual(
            self.service.get_record(exact_rule.record_id, record_hit=False).hit_count,
            0,
        )

    def test_get_injection_context_enforces_recall_deadline(self) -> None:
        from ue_agent_kit.memory_context import get_injection_context
        from ue_agent_kit.project_memory import open_project_memory_database

        self.service.add_record(
            self.draft(
                record_type=MemoryRecordType.PROJECT_RULE,
                subject_key="rule:deadline-check",
                title="Deadline test rule",
                body="Always bound recall.",
            )
        )
        with open_project_memory_database(self.service.database_path, readonly=True) as conn:
            result = get_injection_context(
                conn,
                project_key=self.service.project_key,
                query="deadline",
                deadline_ms=0,
            )
        self.assertFalse(result["available"])
        self.assertEqual(result["reason"], "recall-deadline-exceeded")
        self.assertTrue(result["truncated"])
        self.assertTrue(result["budgetExhausted"])


if __name__ == "__main__":
    unittest.main()

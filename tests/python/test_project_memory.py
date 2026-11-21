from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path


TOOL_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = TOOL_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ue_agent_kit.memory_schema import (  # noqa: E402
    CURRENT_MEMORY_SCHEMA_VERSION,
    MEMORY_MIGRATIONS,
)
from ue_agent_kit.project_memory import (  # noqa: E402
    MemoryArtifact,
    MemoryRecordDraft,
    MemoryRecordType,
    MemoryRelationKind,
    MemoryRevision,
    MemoryScope,
    MemoryScopeType,
    MemorySourceKind,
    MemoryStatus,
    _content_sha256,
    _evidence_sha256,
    confirm_memory_record,
    create_memory_record,
    get_memory_record,
    invalidate_memory_revisions,
    list_memory_records,
    mark_memory_record_superseded,
    open_project_memory_database,
    update_memory_record,
)


PROJECT = "测试项目"
ASSET = "/Game/Characters/BP_Player.BP_Player"


class ProjectMemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ueak_memory_")
        self.database_path = Path(self.temporary.name) / "中文目录" / "memory.sqlite3"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def draft(
        self,
        *,
        record_type: MemoryRecordType = MemoryRecordType.PROJECT_FACT,
        subject_key: str = "asset:player:max-health",
        body: str = "玩家默认生命值为 100。",
        source_kind: MemorySourceKind = MemorySourceKind.USER_CONFIRMED,
        revision_set: tuple[MemoryRevision, ...] = (),
    ) -> MemoryRecordDraft:
        return MemoryRecordDraft(
            project_key=PROJECT,
            record_type=record_type,
            subject_key=subject_key,
            title="玩家生命值",
            body=body,
            source_kind=source_kind,
            source_ref="conversation:user-confirmation",
            confidence=0.95,
            scopes=(
                MemoryScope(MemoryScopeType.PROJECT, PROJECT),
                MemoryScope(MemoryScopeType.ASSET, ASSET, {"assetClass": "Blueprint"}),
            ),
            revision_set=revision_set,
            artifacts=(
                MemoryArtifact(
                    "validationEvidence",
                    "Output/Validation/player-health.json",
                    {"result": "passed"},
                ),
            ),
            details={"owner": "design"},
        )

    def test_schema_migration_and_fts_round_trip(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            self.assertEqual(
                int(connection.execute("PRAGMA user_version").fetchone()[0]),
                CURRENT_MEMORY_SCHEMA_VERSION,
            )
            record = create_memory_record(connection, self.draft())
            matches = connection.execute(
                "SELECT title FROM memory_records_fts WHERE memory_records_fts MATCH ?",
                ("玩家生命值",),
            ).fetchall()
            self.assertEqual([str(row[0]) for row in matches], [record.title])

        with open_project_memory_database(self.database_path, readonly=True) as connection:
            self.assertEqual(get_memory_record(connection, record.record_id).body, record.body)

    def test_user_confirmed_record_is_valid_and_round_trips_bindings(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            record = create_memory_record(connection, self.draft())

            self.assertRegex(record.record_id, r"^mem_[0-9a-f]{32}$")
            self.assertEqual(record.record_type, MemoryRecordType.PROJECT_FACT)
            self.assertEqual(record.source_kind, MemorySourceKind.USER_CONFIRMED)
            self.assertEqual(record.status, MemoryStatus.VALID)
            self.assertEqual(record.scopes[1].scope_type, MemoryScopeType.ASSET)
            self.assertEqual(record.scopes[1].details, {"assetClass": "Blueprint"})
            self.assertEqual(record.artifacts[0].artifact_kind, "validationEvidence")
            self.assertEqual(record.details, {"owner": "design"})
            self.assertTrue(record.content_sha256.startswith("sha256:"))
            self.assertTrue(record.evidence_sha256.startswith("sha256:"))

    def test_evidence_digest_covers_sources_revisions_and_artifacts(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            base = self.draft(
                source_kind=MemorySourceKind.TOOL_OBSERVED,
                revision_set=(MemoryRevision(ASSET, "sha256:a"),),
            )
            first = create_memory_record(connection, base)
            second = create_memory_record(
                connection,
                replace(
                    base,
                    source_ref="validation:second-run",
                    artifacts=(
                        MemoryArtifact(
                            "validationEvidence",
                            "Output/Validation/player-health-second.json",
                            {"result": "passed"},
                        ),
                    ),
                ),
            )

            self.assertEqual(first.content_sha256, second.content_sha256)
            self.assertNotEqual(first.evidence_sha256, second.evidence_sha256)
            self.assertRegex(first.evidence_sha256, r"^sha256:[0-9a-f]{64}$")
            self.assertEqual(first.status, MemoryStatus.VALID)
            self.assertEqual(second.status, MemoryStatus.VALID)

    def test_schema_v1_migration_backfills_evidence_digest(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database_path)
        try:
            connection.executescript(MEMORY_MIGRATIONS[0].sql)
            connection.execute(
                "INSERT INTO memory_schema_migrations(version, description, applied_at_utc) VALUES (1, ?, ?)",
                (MEMORY_MIGRATIONS[0].description, "2026-07-29T00:00:00Z"),
            )
            connection.execute("PRAGMA user_version = 1")
            record_id = "mem_" + "0" * 32
            connection.execute(
                """
                INSERT INTO memory_records(
                    record_id, project_key, record_type, subject_key, title, body,
                    source_kind, source_ref, confidence, status, content_sha256,
                    created_at_utc, observed_at_utc, updated_at_utc, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record_id,
                    PROJECT,
                    "projectFact",
                    "asset:player:legacy",
                    "Legacy player fact",
                    "Legacy record body.",
                    "tool-observed",
                    "legacy:index",
                    1.0,
                    "valid",
                    _content_sha256(
                        record_type=MemoryRecordType.PROJECT_FACT,
                        subject_key="asset:player:legacy",
                        title="Legacy player fact",
                        body="Legacy record body.",
                        scopes=(),
                        details={},
                    ),
                    "2026-07-29T00:00:00Z",
                    "2026-07-29T00:00:00Z",
                    "2026-07-29T00:00:00Z",
                    "{}",
                ),
            )
            connection.execute(
                """
                INSERT INTO memory_revisions(record_id, ordinal, asset_path, revision, revision_stable)
                VALUES (?, 0, ?, ?, 1)
                """,
                (record_id, ASSET, "sha256:a"),
            )
            connection.execute(
                """
                INSERT INTO memory_artifacts(record_id, ordinal, artifact_kind, artifact_ref, details_json)
                VALUES (?, 0, 'validationEvidence', 'validation:legacy', '{}')
                """,
                (record_id,),
            )
            connection.commit()
        finally:
            connection.close()

        with open_project_memory_database(self.database_path) as migrated:
            self.assertEqual(
                int(migrated.execute("PRAGMA user_version").fetchone()[0]),
                CURRENT_MEMORY_SCHEMA_VERSION,
            )
            record = get_memory_record(migrated, record_id)
            self.assertRegex(record.evidence_sha256, r"^sha256:[0-9a-f]{64}$")
            self.assertEqual(
                migrated.execute(
                    "SELECT evidence_sha256 FROM memory_records WHERE record_id = ?",
                    (record_id,),
                ).fetchone()[0],
                record.evidence_sha256,
            )

    def test_schema_v2_migration_preserves_all_legacy_memory_data(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        first_id = "mem_" + "1" * 32
        second_id = "mem_" + "2" * 32
        scope = MemoryScope(MemoryScopeType.ASSET, ASSET, {"assetClass": "Blueprint"})
        revision = MemoryRevision(ASSET, "sha256:legacy")
        artifact = MemoryArtifact("validationEvidence", "validation:legacy", {"result": "passed"})
        first_content = _content_sha256(
            record_type=MemoryRecordType.PROJECT_FACT,
            subject_key="asset:player:legacy",
            title="Legacy player fact",
            body="Legacy record body.",
            scopes=(scope,),
            details={"owner": "legacy"},
        )
        first_evidence = _evidence_sha256(
            project_key=PROJECT,
            content_sha256=first_content,
            source_kind=MemorySourceKind.TOOL_OBSERVED,
            source_ref="legacy:index",
            confidence=1.0,
            revisions=(revision,),
            artifacts=(artifact,),
        )
        second_content = _content_sha256(
            record_type=MemoryRecordType.DECISION_RECORD,
            subject_key="decision:legacy",
            title="Legacy decision",
            body="Keep the legacy behavior.",
            scopes=(),
            details={},
        )
        second_evidence = _evidence_sha256(
            project_key=PROJECT,
            content_sha256=second_content,
            source_kind=MemorySourceKind.USER_CONFIRMED,
            source_ref="legacy:user",
            confidence=0.9,
            revisions=(),
            artifacts=(),
        )

        connection = sqlite3.connect(self.database_path)
        try:
            connection.executescript(MEMORY_MIGRATIONS[0].sql)
            connection.executescript(MEMORY_MIGRATIONS[1].sql)
            for migration in MEMORY_MIGRATIONS[:2]:
                connection.execute(
                    "INSERT INTO memory_schema_migrations(version, description, applied_at_utc) VALUES (?, ?, ?)",
                    (migration.version, migration.description, "2026-07-29T00:00:00Z"),
                )
            connection.execute("PRAGMA user_version = 2")
            connection.executemany(
                """
                INSERT INTO memory_records(
                    record_id, project_key, record_type, subject_key, title, body,
                    source_kind, source_ref, confidence, status, content_sha256,
                    evidence_sha256, created_at_utc, observed_at_utc, updated_at_utc,
                    details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    (
                        first_id, PROJECT, "projectFact", "asset:player:legacy",
                        "Legacy player fact", "Legacy record body.", "tool-observed",
                        "legacy:index", 1.0, "conflicted", first_content, first_evidence,
                        "2026-07-29T00:00:00Z", "2026-07-29T00:00:00Z",
                        "2026-07-29T00:00:00Z", '{"owner":"legacy"}',
                    ),
                    (
                        second_id, PROJECT, "decisionRecord", "decision:legacy",
                        "Legacy decision", "Keep the legacy behavior.", "user-confirmed",
                        "legacy:user", 0.9, "valid", second_content, second_evidence,
                        "2026-07-29T00:00:01Z", "2026-07-29T00:00:01Z",
                        "2026-07-29T00:00:01Z", "{}",
                    ),
                ),
            )
            connection.execute(
                "INSERT INTO memory_scopes(record_id, ordinal, scope_type, scope_key, details_json) VALUES (?, 0, 'asset', ?, ?)",
                (first_id, ASSET, '{"assetClass":"Blueprint"}'),
            )
            connection.execute(
                "INSERT INTO memory_revisions(record_id, ordinal, asset_path, revision, revision_stable) VALUES (?, 0, ?, ?, 1)",
                (first_id, ASSET, "sha256:legacy"),
            )
            connection.execute(
                "INSERT INTO memory_artifacts(record_id, ordinal, artifact_kind, artifact_ref, details_json) VALUES (?, 0, 'validationEvidence', 'validation:legacy', ?)",
                (first_id, '{"result":"passed"}'),
            )
            connection.execute(
                "INSERT INTO memory_relations(from_record_id, relation_kind, to_record_id, created_at_utc, details_json) VALUES (?, 'supports', ?, ?, ?)",
                (first_id, second_id, "2026-07-29T00:00:02Z", '{"reason":"legacy"}'),
            )
            connection.executemany(
                "INSERT INTO memory_status_events(record_id, from_status, to_status, reason, changed_at_utc, details_json) VALUES (?, '', ?, 'legacy-import', ?, '{}')",
                (
                    (first_id, "conflicted", "2026-07-29T00:00:00Z"),
                    (second_id, "valid", "2026-07-29T00:00:01Z"),
                ),
            )
            connection.commit()
        finally:
            connection.close()

        with open_project_memory_database(self.database_path) as migrated:
            self.assertEqual(
                int(migrated.execute("PRAGMA user_version").fetchone()[0]),
                CURRENT_MEMORY_SCHEMA_VERSION,
            )
            first = get_memory_record(migrated, first_id)
            second = get_memory_record(migrated, second_id)
            self.assertEqual(first.node_id, "")
            self.assertEqual(first.content_sha256, first_content)
            self.assertEqual(first.evidence_sha256, first_evidence)
            self.assertEqual(first.status, MemoryStatus.CONFLICTED)
            self.assertEqual(first.scopes, (scope,))
            self.assertEqual(first.revision_set, (revision,))
            self.assertEqual(first.artifacts, (artifact,))
            self.assertEqual(first.relations[0].target_record_id, second.record_id)
            self.assertEqual(first.relations[0].details, {"reason": "legacy"})
            self.assertEqual(second.content_sha256, second_content)
            self.assertEqual(second.evidence_sha256, second_evidence)
            self.assertEqual(
                [int(row[0]) for row in migrated.execute("SELECT version FROM memory_schema_migrations ORDER BY version")],
                list(range(1, CURRENT_MEMORY_SCHEMA_VERSION + 1)),
            )
            self.assertEqual(migrated.execute("SELECT COUNT(*) FROM memory_records").fetchone()[0], 2)
            self.assertEqual(migrated.execute("SELECT COUNT(*) FROM memory_status_events").fetchone()[0], 2)

        with open_project_memory_database(self.database_path) as reopened:
            self.assertEqual(
                int(reopened.execute("PRAGMA user_version").fetchone()[0]),
                CURRENT_MEMORY_SCHEMA_VERSION,
            )
            self.assertEqual(
                reopened.execute(
                    "SELECT COUNT(*) FROM memory_schema_migrations"
                ).fetchone()[0],
                CURRENT_MEMORY_SCHEMA_VERSION,
            )
            self.assertEqual(reopened.execute("SELECT COUNT(*) FROM knowledge_nodes").fetchone()[0], 0)
            self.assertEqual(reopened.execute("SELECT COUNT(*) FROM active_work_items").fetchone()[0], 0)
            self.assertEqual(reopened.execute("SELECT COUNT(*) FROM memory_l0_events").fetchone()[0], 0)
            self.assertEqual(reopened.execute("SELECT COUNT(*) FROM memory_evidence_chains").fetchone()[0], 0)

    def test_content_digest_rejects_record_tampering(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            record = create_memory_record(connection, self.draft())
            connection.execute(
                "UPDATE memory_records SET body = ? WHERE record_id = ?",
                ("Tampered body.", record.record_id),
            )
            connection.commit()
            with self.assertRaisesRegex(RuntimeError, "content digest mismatch"):
                get_memory_record(connection, record.record_id)

    def test_evidence_digest_rejects_artifact_tampering(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            record = create_memory_record(connection, self.draft())
            connection.execute(
                "UPDATE memory_artifacts SET artifact_ref = ? WHERE record_id = ?",
                ("validation:tampered", record.record_id),
            )
            connection.commit()
            with self.assertRaisesRegex(RuntimeError, "evidence digest mismatch"):
                get_memory_record(connection, record.record_id)

    def test_model_inferred_record_starts_unverified(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            record = create_memory_record(
                connection,
                self.draft(source_kind=MemorySourceKind.MODEL_INFERRED),
            )
            self.assertEqual(record.status, MemoryStatus.UNVERIFIED)

    def test_tool_observation_requires_stable_revision_to_start_valid(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            stable = create_memory_record(
                connection,
                self.draft(
                    source_kind=MemorySourceKind.TOOL_OBSERVED,
                    revision_set=(MemoryRevision(ASSET, "sha256:a", True),),
                ),
            )
            unstable = create_memory_record(
                connection,
                self.draft(
                    record_type=MemoryRecordType.RUNTIME_EVIDENCE,
                    subject_key="run:automation:player",
                    body="Automation 测试通过。",
                    source_kind=MemorySourceKind.TOOL_OBSERVED,
                    revision_set=(MemoryRevision(ASSET, "session:dirty", False),),
                ),
            )

            self.assertEqual(stable.status, MemoryStatus.VALID)
            self.assertEqual(unstable.status, MemoryStatus.UNVERIFIED)

    def test_matching_revision_remains_valid(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            record = create_memory_record(
                connection,
                self.draft(
                    source_kind=MemorySourceKind.TOOL_OBSERVED,
                    revision_set=(MemoryRevision(ASSET, "sha256:a", True),),
                ),
            )
            result = invalidate_memory_revisions(
                connection,
                project_key=PROJECT,
                current_revisions={ASSET: "sha256:a"},
            )

            self.assertEqual(result.checked_record_ids, (record.record_id,))
            self.assertEqual(result.stale_record_ids, ())
            self.assertEqual(get_memory_record(connection, record.record_id).status, MemoryStatus.VALID)

    def test_revision_mismatch_marks_record_stale_and_records_reason(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            record = create_memory_record(
                connection,
                self.draft(
                    source_kind=MemorySourceKind.TOOL_OBSERVED,
                    revision_set=(MemoryRevision(ASSET, "sha256:a", True),),
                ),
            )
            result = invalidate_memory_revisions(
                connection,
                project_key=PROJECT,
                current_revisions={ASSET: "sha256:b"},
            )

            self.assertEqual(result.stale_record_ids, (record.record_id,))
            self.assertEqual(
                result.reasons[record.record_id]["mismatchedRevisions"][0],
                {
                    "assetPath": ASSET,
                    "expectedRevision": "sha256:a",
                    "currentRevision": "sha256:b",
                },
            )
            self.assertEqual(get_memory_record(connection, record.record_id).status, MemoryStatus.STALE)
            event = connection.execute(
                """
                SELECT from_status, to_status, reason
                FROM memory_status_events
                WHERE record_id = ?
                ORDER BY event_id DESC
                LIMIT 1
                """,
                (record.record_id,),
            ).fetchone()
            self.assertEqual(tuple(event), ("valid", "stale", "revision-set-mismatch"))

    def test_conflicting_records_coexist_without_overwrite(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            first = create_memory_record(connection, self.draft(body="玩家生命值为 100。"))
            second = create_memory_record(connection, self.draft(body="玩家生命值为 120。"))

            first = get_memory_record(connection, first.record_id)
            second = get_memory_record(connection, second.record_id)
            self.assertEqual(first.status, MemoryStatus.CONFLICTED)
            self.assertEqual(second.status, MemoryStatus.CONFLICTED)
            self.assertNotEqual(first.content_sha256, second.content_sha256)
            self.assertEqual(len(list_memory_records(connection, project_key=PROJECT)), 2)
            self.assertEqual(first.relations[0].relation_kind, MemoryRelationKind.CONFLICTS_WITH)
            self.assertEqual(first.relations[0].target_record_id, second.record_id)
            self.assertEqual(second.relations[0].target_record_id, first.record_id)

    def test_task_records_do_not_auto_conflict(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            first = create_memory_record(
                connection,
                self.draft(
                    record_type=MemoryRecordType.TASK_RECORD,
                    subject_key="task:memory-schema",
                    body="任务尚未开始。",
                ),
            )
            second = create_memory_record(
                connection,
                self.draft(
                    record_type=MemoryRecordType.TASK_RECORD,
                    subject_key="task:memory-schema",
                    body="任务正在进行。",
                ),
            )

            self.assertEqual(first.status, MemoryStatus.VALID)
            self.assertEqual(second.status, MemoryStatus.VALID)
            self.assertEqual(first.relations, ())
            self.assertEqual(second.relations, ())

    def test_supersede_preserves_both_records_and_links_replacement(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            first = create_memory_record(
                connection,
                self.draft(
                    record_type=MemoryRecordType.TASK_RECORD,
                    subject_key="task:memory-schema",
                    body="旧任务结论。",
                ),
            )
            replacement = create_memory_record(
                connection,
                self.draft(
                    record_type=MemoryRecordType.TASK_RECORD,
                    subject_key="task:memory-schema",
                    body="新任务结论。",
                ),
            )
            superseded = mark_memory_record_superseded(
                connection,
                record_id=first.record_id,
                replacement_record_id=replacement.record_id,
                reason="task-result-updated",
            )

            self.assertEqual(superseded.status, MemoryStatus.SUPERSEDED)
            self.assertEqual(superseded.superseded_by_record_id, replacement.record_id)
            replacement = get_memory_record(connection, replacement.record_id)
            self.assertEqual(replacement.relations[0].relation_kind, MemoryRelationKind.SUPERSEDES)
            self.assertEqual(replacement.relations[0].target_record_id, first.record_id)
            self.assertEqual(len(list_memory_records(connection, project_key=PROJECT)), 2)

    def test_invalid_drafts_are_rejected_before_storage(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            with self.assertRaisesRegex(ValueError, "confidence"):
                create_memory_record(
                    connection,
                    MemoryRecordDraft(
                        project_key=PROJECT,
                        record_type=MemoryRecordType.PROJECT_FACT,
                        subject_key="fact:x",
                        title="x",
                        body="x",
                        source_kind=MemorySourceKind.USER_CONFIRMED,
                        confidence=1.1,
                    ),
                )
            with self.assertRaisesRegex(ValueError, "finite number"):
                create_memory_record(
                    connection,
                    MemoryRecordDraft(
                        project_key=PROJECT,
                        record_type=MemoryRecordType.PROJECT_FACT,
                        subject_key="fact:nan",
                        title="x",
                        body="x",
                        source_kind=MemorySourceKind.USER_CONFIRMED,
                        confidence=float("nan"),
                    ),
                )
            with self.assertRaisesRegex(ValueError, "/Game/"):
                create_memory_record(
                    connection,
                    self.draft(
                        revision_set=(MemoryRevision("C:/Asset.uasset", "sha256:a"),),
                    ),
                )
            with self.assertRaisesRegex(ValueError, "must be boolean"):
                create_memory_record(
                    connection,
                    self.draft(
                        revision_set=(MemoryRevision(ASSET, "sha256:a", "false"),),  # type: ignore[arg-type]
                    ),
                )
            with self.assertRaisesRegex(ValueError, "one JSON object"):
                create_memory_record(
                    connection,
                    MemoryRecordDraft(
                        project_key=PROJECT,
                        record_type=MemoryRecordType.PROJECT_FACT,
                        subject_key="fact:details",
                        title="x",
                        body="x",
                        source_kind=MemorySourceKind.USER_CONFIRMED,
                        details=[],  # type: ignore[arg-type]
                    ),
                )
            with self.assertRaisesRegex(ValueError, "duplicate"):
                create_memory_record(
                    connection,
                    MemoryRecordDraft(
                        project_key=PROJECT,
                        record_type=MemoryRecordType.PROJECT_RULE,
                        subject_key="rule:x",
                        title="x",
                        body="x",
                        source_kind=MemorySourceKind.USER_CONFIRMED,
                        scopes=(
                            MemoryScope(MemoryScopeType.PROJECT, PROJECT),
                            MemoryScope(MemoryScopeType.PROJECT, PROJECT),
                        ),
                    ),
                )
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM memory_records").fetchone()[0], 0)

    def test_newer_memory_schema_is_rejected(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            connection.execute(f"PRAGMA user_version = {CURRENT_MEMORY_SCHEMA_VERSION + 1}")
            connection.commit()

        with self.assertRaises(RuntimeError):
            with open_project_memory_database(self.database_path):
                pass

    def test_readonly_open_rejects_uninitialized_database(self) -> None:
        path = Path(self.temporary.name) / "uninitialized.sqlite3"
        sqlite3.connect(path).close()
        with self.assertRaises(RuntimeError):
            with open_project_memory_database(path, readonly=True):
                pass

    def _events(self, connection, record_id: str) -> list[tuple[str, str, dict]]:
        rows = connection.execute(
            """
            SELECT from_status, to_status, details_json
            FROM memory_status_events
            WHERE record_id = ?
            ORDER BY event_id
            """,
            (record_id,),
        ).fetchall()
        return [(str(row[0]), str(row[1]), json.loads(str(row[2]))) for row in rows]

    def test_confirm_record_restores_valid_after_an_edit(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            record = create_memory_record(connection, self.draft())
            self.assertEqual(record.status, MemoryStatus.VALID)

            updated = update_memory_record(
                connection,
                record_id=record.record_id,
                body="玩家默认生命值为 120。",
                reason="corrected-after-playtest",
            )

            self.assertEqual(updated.status, MemoryStatus.UNVERIFIED)
            self.assertEqual(updated.body, "玩家默认生命值为 120。")
            self.assertNotEqual(updated.content_sha256, record.content_sha256)
            self.assertNotEqual(updated.evidence_sha256, record.evidence_sha256)
            self.assertEqual(
                [(from_status, to_status) for from_status, to_status, _ in self._events(connection, record.record_id)],
                [("", "valid"), ("valid", "unverified")],
            )
            self.assertEqual(self._events(connection, record.record_id)[-1][2]["previousStatus"], "valid")
            self.assertEqual(self._events(connection, record.record_id)[-1][2]["changedFields"], ["body"])

            confirmed = confirm_memory_record(connection, record_id=record.record_id)

            self.assertEqual(confirmed.status, MemoryStatus.VALID)
            self.assertEqual(confirmed.body, updated.body)
            self.assertEqual(
                [to_status for _, to_status, _ in self._events(connection, record.record_id)],
                ["valid", "unverified", "valid"],
            )

    def test_update_record_clears_details_and_requires_a_real_change(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            record = create_memory_record(connection, self.draft())
            with self.assertRaisesRegex(ValueError, "at least one changed field"):
                update_memory_record(connection, record_id=record.record_id, title=record.title)
            cleared = update_memory_record(connection, record_id=record.record_id, details={})
            self.assertEqual(cleared.details, {})
            self.assertEqual(cleared.status, MemoryStatus.UNVERIFIED)

    def test_update_record_rejects_a_superseded_record(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            original = create_memory_record(connection, self.draft(body="玩家默认生命值为 100。"))
            replacement = create_memory_record(
                connection,
                self.draft(body="玩家默认生命值为 150。"),
            )
            mark_memory_record_superseded(
                connection,
                record_id=original.record_id,
                replacement_record_id=replacement.record_id,
                reason="replaced",
            )
            with self.assertRaisesRegex(ValueError, "superseded"):
                update_memory_record(connection, record_id=original.record_id, body="玩家默认生命值为 130。")

    def test_invalidate_revisions_accepts_code_profile_paths(self) -> None:
        # DEF-13: a code-profile index row's path is a project-relative source
        # file. Passing the whole index map must not be rejected up front, and the
        # comparison must still find a real mismatch on an /Game/ asset.
        with open_project_memory_database(self.database_path) as connection:
            record = create_memory_record(
                connection,
                self.draft(
                    source_kind=MemorySourceKind.TOOL_OBSERVED,
                    revision_set=(MemoryRevision(ASSET, "sha256:a"),),
                ),
            )
            matching = invalidate_memory_revisions(
                connection,
                project_key=PROJECT,
                current_revisions={ASSET: "sha256:a", "Source/Game/Public/Hero.h": "sha256:code"},
            )
            self.assertEqual(matching.checked_record_ids, (record.record_id,))
            self.assertEqual(matching.stale_record_ids, ())

            mismatched = invalidate_memory_revisions(
                connection,
                project_key=PROJECT,
                current_revisions={ASSET: "sha256:b", "Source/Game/Public/Hero.h": "sha256:code"},
            )
            self.assertEqual(mismatched.stale_record_ids, (record.record_id,))
            self.assertEqual(
                get_memory_record(connection, record.record_id).status,
                MemoryStatus.STALE,
            )

    def test_invalidate_revisions_treats_unrevisioned_assets_as_unverifiable_not_missing(self) -> None:
        # DEF-13 second half: a registry-only row exists in the index without a
        # revision_value. It must neither masquerade as a verified match nor
        # turn a record stale as "missing", while a real absence or mismatch
        # must still invalidate the record.
        unrevisioned_asset = "/Game/Data/DT_Weapons.DT_Weapons"
        absent_asset = "/Game/Data/DT_Removed.DT_Removed"
        with open_project_memory_database(self.database_path) as connection:
            only_unrevisioned = create_memory_record(
                connection,
                self.draft(
                    subject_key="asset:dt-weapons",
                    source_kind=MemorySourceKind.TOOL_OBSERVED,
                    revision_set=(MemoryRevision(unrevisioned_asset, "sha256:dt1"),),
                ),
            )
            mixed_mismatch = create_memory_record(
                connection,
                self.draft(
                    subject_key="asset:mixed",
                    source_kind=MemorySourceKind.TOOL_OBSERVED,
                    revision_set=(
                        MemoryRevision(unrevisioned_asset, "sha256:dt1"),
                        MemoryRevision(ASSET, "sha256:a"),
                    ),
                ),
            )
            genuinely_missing = create_memory_record(
                connection,
                self.draft(
                    subject_key="asset:removed",
                    source_kind=MemorySourceKind.TOOL_OBSERVED,
                    revision_set=(MemoryRevision(absent_asset, "sha256:gone"),),
                ),
            )

            with self.assertRaisesRegex(ValueError, "sequence"):
                invalidate_memory_revisions(
                    connection,
                    project_key=PROJECT,
                    current_revisions={ASSET: "sha256:b"},
                    unrevisioned_asset_paths=unrevisioned_asset,
                )

            result = invalidate_memory_revisions(
                connection,
                project_key=PROJECT,
                current_revisions={ASSET: "sha256:b"},
                unrevisioned_asset_paths=(unrevisioned_asset, ASSET),
            )

            self.assertNotIn(only_unrevisioned.record_id, result.stale_record_ids)
            self.assertEqual(
                result.unverifiable[only_unrevisioned.record_id],
                (unrevisioned_asset,),
            )
            self.assertEqual(
                get_memory_record(connection, only_unrevisioned.record_id).status,
                MemoryStatus.VALID,
            )

            self.assertIn(mixed_mismatch.record_id, result.stale_record_ids)
            self.assertEqual(
                result.unverifiable[mixed_mismatch.record_id],
                (unrevisioned_asset,),
            )
            self.assertEqual(
                result.reasons[mixed_mismatch.record_id]["unverifiableAssetPaths"],
                [unrevisioned_asset],
            )
            self.assertEqual(
                result.reasons[mixed_mismatch.record_id]["missingAssetPaths"],
                [],
            )
            self.assertEqual(
                len(result.reasons[mixed_mismatch.record_id]["mismatchedRevisions"]),
                1,
            )
            self.assertEqual(
                get_memory_record(connection, mixed_mismatch.record_id).status,
                MemoryStatus.STALE,
            )

            self.assertIn(genuinely_missing.record_id, result.stale_record_ids)
            self.assertEqual(
                result.reasons[genuinely_missing.record_id]["missingAssetPaths"],
                [absent_asset],
            )
            self.assertEqual(
                get_memory_record(connection, genuinely_missing.record_id).status,
                MemoryStatus.STALE,
            )

    def test_confirm_record_is_idempotent_and_rejects_stale(self) -> None:
        with open_project_memory_database(self.database_path) as connection:
            record = create_memory_record(
                connection,
                self.draft(
                    source_kind=MemorySourceKind.TOOL_OBSERVED,
                    revision_set=(MemoryRevision(ASSET, "sha256:a"),),
                ),
            )
            self.assertEqual(record.status, MemoryStatus.VALID)
            self.assertEqual(confirm_memory_record(connection, record_id=record.record_id).status, MemoryStatus.VALID)
            self.assertEqual(len(self._events(connection, record.record_id)), 1)

            invalidate_memory_revisions(
                connection,
                project_key=PROJECT,
                current_revisions={ASSET: "sha256:b"},
            )
            self.assertEqual(get_memory_record(connection, record.record_id).status, MemoryStatus.STALE)
            with self.assertRaisesRegex(ValueError, "stale"):
                confirm_memory_record(connection, record_id=record.record_id)
            self.assertEqual(get_memory_record(connection, record.record_id).status, MemoryStatus.STALE)


if __name__ == "__main__":
    unittest.main()

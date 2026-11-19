from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

TOOL_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = TOOL_ROOT / "src"
TEST_ROOT = TOOL_ROOT / "tests" / "python"
for path in (SRC_ROOT, TEST_ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from test_indexer_queries import ASSET_A, ASSET_B, make_asset, write_export  # noqa: E402
from test_world_index_v2 import load_world_document  # noqa: E402
from ue_agent_kit.database import open_database  # noqa: E402
from ue_agent_kit.indexer import build_index, read_changed_path_attestation  # noqa: E402


def _asset(path: str, revision: str = "a" * 64, profile: str = "logic") -> dict[str, Any]:
    return make_asset(path, profile=profile, revision=revision, rich=False)


def _manifest_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rewrite_manifest(export_root: Path, update) -> dict[str, Any]:
    path = export_root / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    update(manifest)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


class IncrementalBatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ueak_incremental_")
        self.root = Path(self.temporary.name)
        self.export_root = self.root / "export"
        self.database_path = self.root / "index" / "index.sqlite3"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_batched_writes_use_bounded_commits_and_savepoints(self) -> None:
        assets = [_asset(f"/Game/Batch/BP_{i}.BP_{i}") for i in range(5)]
        write_export(self.export_root, assets)
        statements: list[str] = []
        with open_database(self.database_path) as connection:
            connection.set_trace_callback(lambda sql: statements.append(sql.strip().split(None, 1)[0].upper()))
            result = build_index(connection, self.export_root, self.database_path, batch_size=2)
            count = connection.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
        self.assertEqual((result.added, result.failed, count), (5, 0, 5))
        self.assertLessEqual(statements.count("COMMIT"), 4)
        self.assertGreaterEqual(statements.count("SAVEPOINT"), 5)
        self.assertGreaterEqual(statements.count("RELEASE"), 5)

    def test_asset_failure_rolls_back_only_its_savepoint(self) -> None:
        assets = [_asset("/Game/Batch/BP_Good.BP_Good"), _asset("/Game/Batch/BP_Bad.BP_Bad")]
        write_export(self.export_root, assets)
        original_insert = sys.modules["ue_agent_kit.indexer"]._insert_references

        def failing_insert(connection, asset_id, canonical):
            if canonical.get("assetPath") == "/Game/Batch/BP_Bad.BP_Bad":
                raise RuntimeError("synthetic reference failure")
            return original_insert(connection, asset_id, canonical)

        with open_database(self.database_path) as connection:
            with mock.patch("ue_agent_kit.indexer._insert_references", side_effect=failing_insert):
                result = build_index(connection, self.export_root, self.database_path)
            remaining = connection.execute("SELECT asset_path FROM assets ORDER BY asset_path").fetchall()
            failed_symbols = connection.execute(
                "SELECT COUNT(*) FROM symbols WHERE asset_id IN (SELECT id FROM assets WHERE asset_path = ?)",
                ("/Game/Batch/BP_Bad.BP_Bad",),
            ).fetchone()[0]
        self.assertEqual((result.added, result.failed), (1, 1))
        self.assertEqual([row[0] for row in remaining], ["/Game/Batch/BP_Good.BP_Good"])
        self.assertEqual(failed_symbols, 0)

    def test_broken_recorded_paths_scan_canonical_tree_once_per_build(self) -> None:
        assets = [_asset(f"/Game/Batch/BP_{i}.BP_{i}") for i in range(8)]
        write_export(self.export_root, assets)
        _rewrite_manifest(
            self.export_root,
            lambda payload: [entry.__setitem__("jsonPath", "") for entry in payload["assets"]],
        )
        reads: list[Path] = []
        original_load = sys.modules["ue_agent_kit.indexer"]._load_json

        def counted_load(path: Path):
            if "canonical" in path.parts:
                reads.append(path)
            return original_load(path)

        with open_database(self.database_path) as connection:
            with mock.patch("ue_agent_kit.indexer._load_json", side_effect=counted_load):
                result = build_index(connection, self.export_root, self.database_path)
        self.assertEqual((result.added, result.failed), (8, 0))
        self.assertLessEqual(len(reads), 2 * len(assets) + 1)

    def test_world_failure_rolls_back_asset_and_world_rows_together(self) -> None:
        world = load_world_document()
        generic = make_asset(
            "/Game/Batch/BP_Good.BP_Good",
            profile="logic",
            revision="a" * 64,
            rich=False,
            project_name=str(world["projectName"]),
        )
        write_export(self.export_root, [generic, world])
        original_insert = sys.modules["ue_agent_kit.world_index_v2"]._insert_row

        def failing_insert(connection: sqlite3.Connection, table: str, *args: Any, **kwargs: Any) -> None:
            if table == "world_v2_actors":
                raise RuntimeError("synthetic world actor failure")
            original_insert(connection, table, *args, **kwargs)

        with open_database(self.database_path) as connection:
            with mock.patch("ue_agent_kit.world_index_v2._insert_row", side_effect=failing_insert):
                result = build_index(connection, self.export_root, self.database_path)
            asset_paths = [row[0] for row in connection.execute("SELECT asset_path FROM assets")]
            has_world_table = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'world_v2_worlds'"
            ).fetchone() is not None
            world_rows = (
                connection.execute("SELECT COUNT(*) FROM world_v2_worlds").fetchone()[0]
                if has_world_table
                else 0
            )
        self.assertEqual((result.added, result.failed), (1, 1))
        self.assertEqual(asset_paths, ["/Game/Batch/BP_Good.BP_Good"])
        self.assertEqual(world_rows, 0)

    def test_changed_path_fast_path_reads_only_listed_assets(self) -> None:
        assets = [_asset(f"/Game/Batch/BP_{i}.BP_{i}") for i in range(3)]
        write_export(self.export_root, assets)
        with open_database(self.database_path) as connection:
            first = build_index(connection, self.export_root, self.database_path)
            manifest_sha = _manifest_sha(self.export_root / "manifest.json")
            changed = {"/Game/Batch/BP_1.BP_1"}
            reads: list[Path] = []
            original_load = sys.modules["ue_agent_kit.indexer"]._load_json

            def counted_load(path: Path):
                if "canonical" in path.parts:
                    reads.append(path)
                return original_load(path)

            with mock.patch("ue_agent_kit.indexer._load_json", side_effect=counted_load):
                second = build_index(
                    connection,
                    self.export_root,
                    self.database_path,
                    changed_asset_paths=changed,
                    expected_manifest_sha256=manifest_sha,
                    changed_path_source="unit-test",
                )
        self.assertEqual((first.added, first.failed), (3, 0))
        self.assertEqual((second.added, second.updated, second.skipped), (0, 0, 3))
        self.assertEqual(second.fast_path_skips, 2)
        self.assertEqual(second.strict_full_checks, 1)
        self.assertEqual(len(reads), 1)

    def test_invalid_changed_path_provenance_fails_closed(self) -> None:
        write_export(self.export_root, [_asset(ASSET_A)])
        with open_database(self.database_path) as connection:
            with self.assertRaises(RuntimeError):
                build_index(
                    connection,
                    self.export_root,
                    self.database_path,
                    changed_asset_paths={ASSET_A},
                    expected_manifest_sha256="0" * 64,
                )
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM assets").fetchone()[0], 0)

    def test_strict_mode_still_detects_unlisted_canonical_change(self) -> None:
        write_export(self.export_root, [_asset(ASSET_A), _asset(ASSET_B)])
        with open_database(self.database_path) as connection:
            build_index(connection, self.export_root, self.database_path)
            canonical = next((self.export_root / "canonical").rglob("*.json"))
            data = json.loads(canonical.read_text(encoding="utf-8-sig"))
            data["revision"]["value"] = "b" * 64
            canonical.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            strict = build_index(connection, self.export_root, self.database_path)
        self.assertEqual((strict.updated, strict.skipped, strict.failed), (1, 1, 0))
        self.assertEqual(strict.fast_path_skips, 0)
        self.assertEqual(strict.strict_full_checks, 2)

    def test_manifest_digest_fast_path_skips_only_entries_with_attestation(self) -> None:
        assets = [_asset(f"/Game/Batch/BP_{i}.BP_{i}") for i in range(3)]
        write_export(self.export_root, assets)
        with open_database(self.database_path) as connection:
            build_index(connection, self.export_root, self.database_path)
            _rewrite_manifest(
                self.export_root,
                lambda payload: payload["assets"][0].__setitem__(
                    "canonicalSha256",
                    hashlib.sha256(Path(payload["assets"][0]["jsonPath"]).read_bytes()).hexdigest(),
                ),
            )
            digest = _manifest_sha(self.export_root / "manifest.json")
            reads: list[Path] = []
            original_load = sys.modules["ue_agent_kit.indexer"]._load_json

            def counted_load(path: Path):
                if "canonical" in path.parts:
                    reads.append(path)
                return original_load(path)

            with mock.patch("ue_agent_kit.indexer._load_json", side_effect=counted_load):
                result = build_index(connection, self.export_root, self.database_path)
        self.assertEqual(result.fast_path_skips, 1)
        self.assertEqual(result.strict_full_checks, 2)
        self.assertEqual(len(reads), 2)
        self.assertTrue(digest)

    def test_manifest_profile_change_disables_fast_skip(self) -> None:
        asset = _asset("/Game/Batch/BP_Profile.BP_Profile")
        write_export(self.export_root, [asset])
        with open_database(self.database_path) as connection:
            initial = build_index(connection, self.export_root, self.database_path)
            self.assertEqual(initial.added, 1)
            _rewrite_manifest(
                self.export_root,
                lambda payload: (
                    payload.__setitem__("profile", "different-export-profile"),
                    payload["assets"][0].__setitem__(
                        "canonicalSha256",
                        hashlib.sha256(Path(payload["assets"][0]["jsonPath"]).read_bytes()).hexdigest(),
                    ),
                ),
            )
            second = build_index(connection, self.export_root, self.database_path)
        self.assertEqual(second.fast_path_skips, 0)
        self.assertEqual(second.strict_full_checks, 1)
        self.assertEqual(second.skipped, 1)

    def test_read_changed_path_attestation_requires_provenance(self) -> None:
        attestation = self.root / "changed.json"
        attestation.write_text(json.dumps({"changedAssetPaths": [ASSET_A]}), encoding="utf-8")
        with self.assertRaises(ValueError):
            read_changed_path_attestation(attestation, export_root=self.export_root)
        attestation.write_text(
            json.dumps(
                {
                    "schemaVersion": "1.0",
                    "manifestSha256": "a" * 64,
                    "exportRoot": str(self.export_root),
                    "changedAssetPaths": [ASSET_A],
                }
            ),
            encoding="utf-8",
        )
        paths, digest, _ = read_changed_path_attestation(attestation, export_root=self.export_root)
        self.assertEqual(paths, {ASSET_A})
        self.assertEqual(digest, "a" * 64)


DUP_FIRST = "/Game/BluePrint/BP_Door.BP_Door"
DUP_SECOND = "/Game/BulePrint/BP_Door.BP_Door"


class IndexUniqueConflictTests(unittest.TestCase):
    """A shared stable id or graph key must not fail the asset that repeats it.

    `references_table.stable_id` and `symbols.stable_id` are globally UNIQUE and
    `graphs` is UNIQUE(asset_id, guid, name), so a duplicated/redirected package
    and an Anim Blueprint state machine both produce keys two owners share.
    """

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ueak_conflict_")
        self.root = Path(self.temporary.name)
        self.export_root = self.root / "export"
        self.database_path = self.root / "index" / "index.sqlite3"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_shared_reference_id_keeps_the_first_owner_and_does_not_fail(self) -> None:
        first = _asset(DUP_FIRST)
        second = _asset(DUP_SECOND)
        shared_ids = [reference["id"] for reference in first["references"]]
        for reference, stable_id in zip(second["references"], shared_ids):
            reference["id"] = stable_id
        write_export(self.export_root, [first, second])
        with open_database(self.database_path) as connection:
            result = build_index(connection, self.export_root, self.database_path)
            rows = connection.execute(
                """
                SELECT a.asset_path, COUNT(r.id)
                FROM assets AS a
                LEFT JOIN references_table AS r ON r.asset_id = a.id
                GROUP BY a.asset_path
                ORDER BY a.asset_path
                """
            ).fetchall()
        self.assertEqual((result.added, result.failed), (2, 0))
        self.assertEqual([tuple(row) for row in rows], [(DUP_FIRST, 1), (DUP_SECOND, 0)])

    def test_shared_symbol_id_keeps_the_first_owner_and_does_not_fail(self) -> None:
        first = _asset(DUP_FIRST)
        second = _asset(DUP_SECOND)
        shared_ids = [symbol["id"] for symbol in first["symbols"]]
        for symbol, stable_id in zip(second["symbols"], shared_ids):
            symbol["id"] = stable_id
        write_export(self.export_root, [first, second])
        with open_database(self.database_path) as connection:
            result = build_index(connection, self.export_root, self.database_path)
            rows = connection.execute(
                """
                SELECT a.asset_path, COUNT(s.id)
                FROM assets AS a
                LEFT JOIN symbols AS s ON s.asset_id = a.id
                GROUP BY a.asset_path
                ORDER BY a.asset_path
                """
            ).fetchall()
        self.assertEqual((result.added, result.failed), (2, 0))
        self.assertEqual([tuple(row) for row in rows], [(DUP_FIRST, 2), (DUP_SECOND, 0)])

    def test_repeated_graph_key_merges_nodes_instead_of_aborting(self) -> None:
        asset = _asset("/Game/InfimaGames/ABP_LPSP_FP.ABP_LPSP_FP")
        machine_guid = "77777777-7777-7777-7777-777777777777"
        asset["graphs"] = [
            {
                "guid": machine_guid,
                "name": "StateMachine",
                "kind": "state-machine",
                "schema": "/Script/BlueprintGraph.EdGraphSchema_K2",
                "nodes": [
                    {
                        "guid": "aaaaaaaa-0000-0000-0000-000000000001",
                        "name": "K2Node_StateEntry",
                        "class": "/Script/BlueprintGraph.K2Node_StateEntry",
                        "title": "Entry",
                        "comment": "",
                        "pins": [],
                    }
                ],
            },
            {
                "guid": machine_guid,
                "name": "StateMachine",
                "kind": "transition",
                "schema": "/Script/BlueprintGraph.EdGraphSchema_K2",
                "nodes": [
                    {
                        "guid": "aaaaaaaa-0000-0000-0000-000000000002",
                        "name": "K2Node_TransitionResult",
                        "class": "/Script/BlueprintGraph.K2Node_TransitionResult",
                        "title": "Result",
                        "comment": "",
                        "pins": [],
                    },
                    {
                        "guid": "aaaaaaaa-0000-0000-0000-000000000003",
                        "name": "K2Node_CallFunction",
                        "class": "/Script/BlueprintGraph.K2Node_CallFunction",
                        "title": "Can transition",
                        "comment": "",
                        "pins": [],
                    },
                ],
            },
        ]
        write_export(self.export_root, [asset])
        with open_database(self.database_path) as connection:
            result = build_index(connection, self.export_root, self.database_path)
            graphs = connection.execute("SELECT guid, name, node_count FROM graphs").fetchall()
            node_rows = connection.execute("SELECT COUNT(*), COUNT(DISTINCT graph_id) FROM nodes").fetchone()
        self.assertEqual((result.added, result.failed), (1, 0))
        self.assertEqual([tuple(row) for row in graphs], [(machine_guid, "StateMachine", 3)])
        self.assertEqual(tuple(node_rows), (3, 1))
        self.assertEqual((result.assets[0].graphs, result.assets[0].nodes), (1, 3))

    def test_repeated_node_key_is_counted_once(self) -> None:
        asset = _asset("/Game/InfimaGames/ABP_NodeDup.ABP_NodeDup")
        node = {
            "guid": "bbbbbbbb-0000-0000-0000-000000000001",
            "name": "K2Node_CallFunction_0",
            "class": "/Script/BlueprintGraph.K2Node_CallFunction",
            "title": "重复节点",
            "comment": "",
            "pins": [],
        }
        asset["graphs"][0]["nodes"] = [dict(node), dict(node)]
        write_export(self.export_root, [asset])
        with open_database(self.database_path) as connection:
            result = build_index(connection, self.export_root, self.database_path)
            graph = connection.execute("SELECT node_count FROM graphs").fetchone()
            node_rows = connection.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
        self.assertEqual((result.added, result.failed), (1, 0))
        self.assertEqual((graph[0], node_rows, result.assets[0].nodes), (1, 1, 1))


REGISTRY_ONLY_ASSET = "/Game/GameConfig/DT_Music.DT_Music"


def _registry_only(asset: dict[str, Any]) -> dict[str, Any]:
    """Downgrade a canonical to what an -RegistryOnly export writes."""
    downgraded = dict(asset)
    downgraded["profile"] = "asset-index"
    downgraded["revision"] = {
        "strategy": "package-stat-v1",
        "available": False,
        "packageDirty": False,
        "value": "",
        "packageGuid": "",
        "fileSize": 1234,
        "modifiedUtc": "2026-11-01T00:00:00.000Z",
        "contentSha256": "",
    }
    return downgraded


class RegistryOnlyDowngradeTests(unittest.TestCase):
    """A registry-only catalogue must not overwrite a detailed row.

    `assets.asset_path` is UNIQUE, so the nightly registry-only pass and the
    detailed Blueprint/GameConfig exports share one row per asset. Importing the
    revision-less pass over a row that already has a revision rewrites the
    profile and blanks assetDetails, which is pure data loss.
    """

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ueak_registry_only_")
        self.root = Path(self.temporary.name)
        self.database_path = self.root / "index" / "index.sqlite3"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_registry_only_import_keeps_the_revisioned_row(self) -> None:
        detailed_root = self.root / "detailed"
        registry_root = self.root / "registry"
        write_export(detailed_root, [_asset(REGISTRY_ONLY_ASSET)])
        write_export(registry_root, [_registry_only(_asset(REGISTRY_ONLY_ASSET))])
        with open_database(self.database_path) as connection:
            first = build_index(connection, detailed_root, self.database_path)
            second = build_index(connection, registry_root, self.database_path)
            row = connection.execute(
                "SELECT profile, revision_value, canonical_sha256 FROM assets WHERE asset_path = ?",
                (REGISTRY_ONLY_ASSET,),
            ).fetchone()
        self.assertEqual((first.added, second.skipped, second.updated, second.failed), (1, 1, 0, 0))
        self.assertEqual(second.assets[0].reason, "keep-revisioned-row-over-registry-only")
        self.assertEqual(row["profile"], "logic")
        self.assertEqual(row["revision_value"], "sha256:" + "a" * 64)

    def test_registry_only_import_still_creates_an_unknown_asset(self) -> None:
        registry_root = self.root / "registry"
        write_export(registry_root, [_registry_only(_asset(REGISTRY_ONLY_ASSET))])
        with open_database(self.database_path) as connection:
            result = build_index(connection, registry_root, self.database_path)
            row = connection.execute(
                "SELECT profile, revision_value FROM assets WHERE asset_path = ?",
                (REGISTRY_ONLY_ASSET,),
            ).fetchone()
        self.assertEqual((result.added, result.skipped, result.failed), (1, 0, 0))
        self.assertEqual((row["profile"], row["revision_value"]), ("asset-index", ""))

    def test_force_still_overrides_the_registry_only_guard(self) -> None:
        detailed_root = self.root / "detailed"
        registry_root = self.root / "registry"
        write_export(detailed_root, [_asset(REGISTRY_ONLY_ASSET)])
        write_export(registry_root, [_registry_only(_asset(REGISTRY_ONLY_ASSET))])
        with open_database(self.database_path) as connection:
            build_index(connection, detailed_root, self.database_path)
            forced = build_index(connection, registry_root, self.database_path, force=True)
            row = connection.execute(
                "SELECT profile FROM assets WHERE asset_path = ?",
                (REGISTRY_ONLY_ASSET,),
            ).fetchone()
        self.assertEqual((forced.updated, forced.skipped, forced.failed), (1, 0, 0))
        self.assertEqual(row["profile"], "asset-index")


if __name__ == "__main__":
    unittest.main()

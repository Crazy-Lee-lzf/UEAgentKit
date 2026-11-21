from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

TOOL_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = TOOL_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ue_agent_kit.memory_service import ProjectMemoryService  # noqa: E402
from ue_agent_kit.project_memory import (  # noqa: E402
    MemoryRecordDraft,
    create_memory_record,
    open_project_memory_database,
)

PROJECT = "测试项目"


class CjkServiceSearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory(prefix="ueak_cjk_v7_search_")
        self.root = Path(self._temporary.name)
        self.database_path = self.root / "memory" / "project-memory.sqlite3"
        with open_project_memory_database(self.database_path) as connection:
            self.han_id = (
                _create(
                    connection,
                    subject="design.armor",
                    title="护甲升级链",
                    body="AK47护甲升级后获得额外减伤。",
                ).record_id
            )
            self.english_id = (
                _create(
                    connection,
                    subject="design.inventory",
                    title="Inventory slot color",
                    body="Inventory slot color uses the rarity table.",
                ).record_id
            )
        self.service = ProjectMemoryService(
            database_path=self.database_path,
            project_key=PROJECT,
        )

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def _ids(self, query: str, **kwargs) -> list[str]:
        result = self.service.search_records(query=query, limit=10, **kwargs)
        return [hit.record.record_id for hit in result.hits]

    def test_service_cjk_substring_is_a_normal_fts_hit(self) -> None:
        result = self.service.search_records(query="护甲", limit=10)
        self.assertEqual([hit.record.record_id for hit in result.hits], [self.han_id])
        self.assertEqual(result.retrieval_mode, "fts")
        self.assertFalse(result.substring_fallback)
        self.assertEqual(result.scanned_records, 0)

    def test_service_reverse_and_pure_ascii_behavior(self) -> None:
        self.assertEqual(self._ids("甲护"), [])
        self.assertEqual(self._ids("inventory"), [self.english_id])
        self.assertEqual(self._ids("AK47护甲"), [self.han_id])


def _create(
    connection,
    *,
    subject: str,
    title: str,
    body: str,
):
    return create_memory_record(
        connection,
        MemoryRecordDraft(
            project_key=PROJECT,
            record_type="projectFact",
            subject_key=subject,
            title=title,
            body=body,
            source_kind="user-confirmed",
        ),
    )


if __name__ == "__main__":
    unittest.main(verbosity=2)

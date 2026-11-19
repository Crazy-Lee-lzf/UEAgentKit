from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from typing import Any
from unittest import mock


TOOL_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = TOOL_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ue_agent_kit.doc_catalog import (  # noqa: E402
    DOC_CATALOG_SCHEMA_VERSION,
    MAX_DOC_POINTERS,
    DocCatalog,
    DocCatalogConfig,
    DocRoot,
    build_default_doc_catalog,
    discover_doc_roots,
    doc_query_terms,
)
from ue_agent_kit.task_context import TaskContextService  # noqa: E402

POINTER_FIELDS = {
    "path",
    "root",
    "relativePath",
    "title",
    "kind",
    "score",
    "matchedTerms",
    "matchedHeadings",
    "sizeBytes",
    "modifiedUtc",
}

MARKDOWN_BODY = """# 护甲升级链设计

护甲升级链共三级，每一级需要不同的材料。

## 蓝图导出分块

夜间任务按块导出。
"""


def _write_markdown(path: Path, title: str, headings: tuple[str, ...]) -> None:
    lines = [f"# {title}", "", "正文不应进入指针。"]
    for heading in headings:
        lines.extend(["", f"## {heading}", "", "细节。"])
    path.write_text("\n".join(lines), encoding="utf-8")


def _write_workbook(path: Path, *, title: str, sheets: tuple[str, ...], strings: tuple[str, ...]) -> None:
    def sheet_xml(name: str, sheet_id: int) -> str:
        return (
            '<sheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            f'name="{name}" sheetId="{sheet_id}"/>'
        )

    workbook = (
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheets>'
        + "".join(sheet_xml(name, index + 1) for index, name in enumerate(sheets))
        + "</sheets></workbook>"
    )
    shared = (
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        + "".join(f"<si><t>{value}</t></si>" for value in strings)
        + "</sst>"
    )
    core = (
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{title}</dc:title></cp:coreProperties>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/sharedStrings.xml", shared)
        archive.writestr("docProps/core.xml", core)


class DocCatalogTests(unittest.TestCase):
    """Pointers only: the catalog must never turn a document into index content."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ueak_doc_catalog_")
        self.root = Path(self.temporary.name)
        self.docs = self.root / "docs"
        self.docs.mkdir()
        (self.docs / "armor.md").write_text(MARKDOWN_BODY, encoding="utf-8")
        _write_markdown(self.docs / "build.md", "构建与运行", ("Profile 选择", "Tool Groups"))
        (self.docs / "quick.txt").write_text("快速开始\n第二行。\n", encoding="utf-8")
        _write_workbook(
            self.docs / "numbers.xlsx",
            title="装备数值表",
            sheets=("关卡配置", "掉落表"),
            strings=("护甲升级链", "关卡ID"),
        )
        (self.docs / "reference.pdf").write_bytes(b"%PDF-1.4 fixture")
        self.cache_path = self.root / "cache" / "doc_catalog.json"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def catalog(self, *, recursive: bool = True) -> DocCatalog:
        return DocCatalog(
            DocCatalogConfig(
                roots=(DocRoot("docs", self.docs, recursive),),
                cache_path=self.cache_path,
            )
        )

    def test_manifest_counts_kinds_and_reports_unreadable_tail(self) -> None:
        manifest = self.catalog().manifest()
        self.assertEqual(manifest["schemaVersion"], DOC_CATALOG_SCHEMA_VERSION)
        self.assertEqual(manifest["fileCount"], 4)
        self.assertEqual(
            manifest["kindCounts"],
            {"markdown": 2, "spreadsheet": 1, "text": 1},
        )
        self.assertEqual(manifest["unsupportedKindCounts"], {".pdf": 1})
        self.assertEqual([record["relativePath"] for record in manifest["files"]], [
            "armor.md",
            "build.md",
            "numbers.xlsx",
            "quick.txt",
        ])

    def test_pointers_carry_paths_and_labels_never_body_text(self) -> None:
        pointers, terms = self.catalog().search("护甲升级链")
        self.assertIn("护甲升级链", terms)
        self.assertTrue(pointers)
        top = pointers[0]
        self.assertEqual(set(top), POINTER_FIELDS)
        self.assertEqual(top["relativePath"], "armor.md")
        self.assertEqual(top["kind"], "markdown")
        self.assertTrue(top["path"].endswith("armor.md"))
        body_sentence = "护甲升级链共三级，每一级需要不同的材料。"
        self.assertIn(body_sentence, MARKDOWN_BODY)
        self.assertNotIn(body_sentence, json.dumps(pointers, ensure_ascii=False))

    def test_sheet_names_and_shared_strings_are_searchable(self) -> None:
        catalog = self.catalog()
        pointers, _ = catalog.search("掉落表")
        self.assertEqual([pointer["relativePath"] for pointer in pointers], ["numbers.xlsx"])
        self.assertEqual(pointers[0]["title"], "装备数值表")
        self.assertIn("掉落表", pointers[0]["matchedHeadings"])

    def test_query_terms_split_asset_paths_and_shingle_cjk(self) -> None:
        self.assertEqual(doc_query_terms(""), ())
        self.assertEqual(doc_query_terms("/Game/Genmech/Thing.Thing"), ("game", "genmech", "thing.thing"))
        terms = doc_query_terms("护甲升级链")
        self.assertEqual(terms, ("护甲升级链", "护甲", "甲升", "升级", "级链"))
        mixed = doc_query_terms("Tool 护甲")
        self.assertEqual(mixed[0], "tool")
        self.assertLessEqual(len(mixed), 12)

    def test_cache_reparses_only_the_changed_file(self) -> None:
        first = self.catalog()
        self.assertEqual(first.manifest()["fileCount"], 4)
        self.assertTrue(self.cache_path.is_file())

        (self.docs / "armor.md").write_text(MARKDOWN_BODY + "\n## 新增章节\n", encoding="utf-8")
        parsed: list[str] = []
        original = sys.modules["ue_agent_kit.doc_catalog"].parse_document

        def counted(path: Path) -> tuple[str, list[str]]:
            parsed.append(path.name)
            return original(path)

        with mock.patch("ue_agent_kit.doc_catalog.parse_document", side_effect=counted):
            second = self.catalog().manifest()

        self.assertEqual(parsed, ["armor.md"])
        self.assertEqual(second["fileCount"], 4)
        records = {record["relativePath"]: record for record in second["files"]}
        # The cached heading list for an untouched file still arrives.
        self.assertIn("Profile 选择", records["build.md"]["headings"])
        self.assertIn("新增章节", records["armor.md"]["headings"])

    def test_corrupt_cache_degrades_to_a_full_scan(self) -> None:
        catalog = self.catalog()
        expected = catalog.manifest()
        self.cache_path.write_text("{ this is not json", encoding="utf-8")
        recovered = self.catalog().manifest()
        self.assertEqual(recovered["fileCount"], expected["fileCount"])
        self.assertEqual(
            [record["relativePath"] for record in recovered["files"]],
            [record["relativePath"] for record in expected["files"]],
        )

    def test_section_reports_missing_roots_and_an_empty_corpus(self) -> None:
        empty = DocCatalog(DocCatalogConfig(roots=()))
        self.assertEqual(empty.section("护甲")["reason"], "doc-catalog-no-roots")

        empty_root = self.root / "empty"
        empty_root.mkdir()
        no_documents = DocCatalog(DocCatalogConfig(roots=(DocRoot("empty", empty_root, True),)))
        self.assertEqual(no_documents.section("护甲")["reason"], "doc-catalog-empty")

    def test_section_is_bounded_and_carries_no_content(self) -> None:
        for index in range(MAX_DOC_POINTERS + 3):
            _write_markdown(self.docs / f"armor-{index}.md", f"护甲方案 {index}", ("护甲",))
        section = self.catalog().section("护甲")
        self.assertTrue(section["included"])
        self.assertEqual(section["source"], "document-pointer-catalog")
        self.assertEqual(section["pointerCount"], MAX_DOC_POINTERS)
        self.assertEqual(len(section["pointers"]), MAX_DOC_POINTERS)
        self.assertFalse(section["truncated"])
        self.assertIn("Pointers only", section["note"])
        self.assertNotIn("正文不应进入指针", json.dumps(section, ensure_ascii=False))

    def test_task_context_includes_the_section_and_shrinks_it_under_budget(self) -> None:
        catalog = self.catalog()
        service = TaskContextService(index_service=object(), doc_catalog=catalog)
        section = service._build_doc_pointers("护甲", ())
        self.assertIsNotNone(section)
        assert section is not None
        self.assertTrue(section["included"])
        self.assertGreater(section["pointerCount"], 0)

        detached = TaskContextService(index_service=object())
        self.assertIsNone(detached._build_doc_pointers("护甲", ()))

        response: dict[str, Any] = {"docPointers": section}
        pointer_count = section["pointerCount"]
        reasons: list[str] = []
        self.assertTrue(service._trim_next(response, reasons))
        self.assertTrue(response["docPointers"]["truncated"])
        self.assertEqual(response["docPointers"]["pointerCount"], pointer_count - 1)
        self.assertEqual(reasons, ["doc-pointers"])


class DocCatalogRootDiscoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ueak_doc_roots_")
        self.root = Path(self.temporary.name)
        self.tool_root = self.root / "depot" / "UEAgentKit"
        (self.tool_root / "docs").mkdir(parents=True)
        (self.tool_root / "docs" / "index.md").write_text("# Docs\n", encoding="utf-8")
        self._previous = {
            name: sys.modules["ue_agent_kit.doc_catalog"].os.environ.get(name)
            for name in ("UEAK_DOC_ROOTS", "UEAK_DOC_CATALOG_DISABLE")
        }
        for name in ("UEAK_DOC_ROOTS", "UEAK_DOC_CATALOG_DISABLE"):
            sys.modules["ue_agent_kit.doc_catalog"].os.environ.pop(name, None)

    def tearDown(self) -> None:
        for name, value in self._previous.items():
            if value is None:
                sys.modules["ue_agent_kit.doc_catalog"].os.environ.pop(name, None)
            else:
                sys.modules["ue_agent_kit.doc_catalog"].os.environ[name] = value
        self.temporary.cleanup()

    def test_discovery_starts_with_the_tool_docs_tree(self) -> None:
        roots = discover_doc_roots(tool_root=self.tool_root)
        self.assertEqual(roots[0].label, "tool-docs")
        self.assertTrue(roots[0].recursive)

    def test_environment_roots_replace_discovery(self) -> None:
        extra = self.root / "elsewhere"
        extra.mkdir()
        (extra / "note.md").write_text("# Note\n", encoding="utf-8")
        with mock.patch.dict(
            sys.modules["ue_agent_kit.doc_catalog"].os.environ,
            {"UEAK_DOC_ROOTS": str(extra)},
        ):
            roots = discover_doc_roots(tool_root=self.tool_root)
        self.assertEqual([root.label for root in roots], ["env[0]"])
        self.assertEqual(roots[0].path, extra.resolve())

    def test_disable_variable_turns_the_catalog_off(self) -> None:
        with mock.patch.dict(
            sys.modules["ue_agent_kit.doc_catalog"].os.environ,
            {"UEAK_DOC_CATALOG_DISABLE": "1"},
        ):
            self.assertIsNone(build_default_doc_catalog(tool_root=self.tool_root))
        catalog = build_default_doc_catalog(tool_root=self.tool_root)
        self.assertIsNotNone(catalog)


if __name__ == "__main__":
    unittest.main()

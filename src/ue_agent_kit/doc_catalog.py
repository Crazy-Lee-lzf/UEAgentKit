"""Document pointer catalog: keep design documents reachable without indexing them.

The Unreal index holds assets, C++ symbols and reflection data only; design
documents are deliberately **not** ingested. This module supplies the cheap half
step that keeps them reachable anyway:

* scan a small set of configured document roots,
* retain only path, title, a bounded list of headings/snippets and file metadata,
* score those records against the Task Context query terms,
* return *pointers* (absolute file path plus the labels that matched),

so the caller opens the file itself. Pointers, not an index.

Scanned kinds cover the bulk of a design depot: Markdown, plain text, and OOXML
archives (``.xlsx`` / ``.xlsm`` / ``.docx`` / ``.pptx``) parsed with the standard
library only -- no third-party dependency, no network. For a workbook the sheet
names and the leading shared strings are kept, which is where a design sheet's
searchable vocabulary lives. The unreadable tail (``.pdf``, legacy binary
``.ppt`` / ``.doc``, ``.xmind``) is counted and reported instead of being
silently ignored.

Design rules:

* the index database is never opened, read or written here;
* whole document bodies never enter a response -- only paths and labels;
* archive members are read through a hard byte budget, so a 64 MB workbook
  cannot stall a query;
* identical inputs produce identical, stably ordered output;
* no network access and no model inference;
* the JSON cache under ``.data/`` is a pure optimisation: deleting it costs one
  re-parse, and a corrupt cache degrades to a full scan instead of failing.
"""

from __future__ import annotations

import io
import json
import os
import re
import zipfile
import zlib
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

DOC_CATALOG_SCHEMA_VERSION = "1.1"
DOC_CATALOG_CACHE_NAME = "doc_catalog.json"

MAX_DOC_POINTERS = 5
# Roots are cheap to walk (a directory listing each); the cap only exists to
# stop a pathological configuration. It must stay above what a real depot
# produces -- tool docs, then Doc/, Doc/* and the loose files of several
# ancestors -- so the repository-level white paper is never the one dropped.
MAX_DOC_ROOTS = 16
MAX_DOC_QUERY_TERMS = 12
MAX_DOC_ASCII_TERMS = 8
MAX_DOC_CJK_TERMS = 8
MAX_DOC_HEADINGS = 72
MAX_DOC_MATCHED_HEADINGS = 3
MAX_DOC_HEADING_CHARS = 160
MAX_DOC_SCAN_ENTRIES = 40000
MAX_DOC_ROOT_ANCESTORS = 6

# A design depot keeps its documents in three families: plain text, OOXML
# archives (xlsx/docx/pptx are zip + XML), and a long tail this module cannot
# read without a third-party dependency (pdf, legacy binary ppt/doc, xmind).
# Only the first two are scanned; the rest are counted so the response can say
# what was left out instead of implying the corpus is fully covered.
TEXT_DOC_SUFFIXES = frozenset({".md", ".txt"})
MARKDOWN_SUFFIX = ".md"
ARCHIVE_DOC_SUFFIXES = frozenset({".xlsx", ".xlsm", ".docx", ".pptx"})
DOC_SUFFIXES = TEXT_DOC_SUFFIXES | ARCHIVE_DOC_SUFFIXES
UNSUPPORTED_DOC_SUFFIXES = frozenset({".pdf", ".ppt", ".doc", ".xmind"})
DOC_KIND_BY_SUFFIX = {
    ".md": "markdown",
    ".txt": "text",
    ".xlsx": "spreadsheet",
    ".xlsm": "spreadsheet",
    ".docx": "document",
    ".pptx": "slides",
}

# The byte cap applies only to plain-text documents. OOXML archives are read
# through bounded member reads instead, because a design spreadsheet is
# routinely 5 MB compressed and far larger uncompressed.
MAX_DOC_FILE_BYTES = 8 * 1024 * 1024
MAX_ARCHIVE_MEMBER_BYTES = 512 * 1024
MAX_ARCHIVE_TEXT_SNIPPETS = 24
MAX_SPREADSHEET_SHEETS = 24

DOC_TITLE_WEIGHT = 6
DOC_PATH_WEIGHT = 4
DOC_HEADING_WEIGHT = 3
DOC_HEADING_HITS_PER_TERM = 3

_SKIP_DIRECTORIES = frozenset({".git", ".venv", "__pycache__", "node_modules", ".idea"})

_ASCII_WORD = re.compile(r"[a-z0-9][a-z0-9_.\-]*")
_CJK_RUN = re.compile("[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")

ENV_DOC_ROOTS = "UEAK_DOC_ROOTS"
ENV_DOC_DISABLE = "UEAK_DOC_CATALOG_DISABLE"


def _has_doc_suffix(name: str) -> bool:
    return Path(name).suffix.lower() in DOC_SUFFIXES


def _document_label(path: Path) -> str:
    """Relative path used when a pointer has no natural relative form."""
    return path.name


@dataclass(frozen=True)
class DocRoot:
    """One configured document root.

    ``recursive`` distinguishes a document tree (``Doc/2200``) from a directory
    that merely holds a few loose design files next to their own folders (the
    repository root, which carries the single-file white paper).
    """

    label: str
    path: Path
    recursive: bool = True


@dataclass(frozen=True)
class DocCatalogConfig:
    roots: tuple[DocRoot, ...]
    cache_path: Path | None = None
    max_pointers: int = MAX_DOC_POINTERS


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _mtime_iso(value: float) -> str:
    return datetime.fromtimestamp(int(value), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def discover_doc_roots(
    *,
    tool_root: Path,
    extra_roots: Sequence[DocRoot] = (),
) -> tuple[DocRoot, ...]:
    """Resolve the default document roots for one UEAgentKit checkout.

    Order is stable and each resolved path is added at most once:

    1. the tool's own ``docs/`` tree,
    2. every child of each ancestor ``Doc/`` directory (for example a project
       ``Doc/2200`` and a repository-level ``Doc/2200`` -- both can exist in one
       depot and both carry documents worth reaching),
    3. every ancestor that holds loose top-level documents, scanned
       non-recursively, so single-file design documents such as a project white
       paper are picked up without pulling in the whole tree.

    ``MAX_DOC_ROOT_ANCESTORS`` levels so a deep checkout can never reach a drive
    root; the ascent additionally stops at the highest ancestor that owns a
    ``Doc/`` directory, which is the depot boundary.

    ``UEAK_DOC_ROOTS`` (``os.pathsep``-separated absolute paths) replaces the
    discovered set entirely when it is set and non-empty.
    """
    roots: list[DocRoot] = []
    seen: set[Path] = set()

    def add(label: str, path: Path, recursive: bool) -> None:
        try:
            resolved = path.expanduser().resolve()
        except (OSError, ValueError, RuntimeError):
            return
        if resolved in seen or not resolved.exists():
            return
        seen.add(resolved)
        roots.append(DocRoot(label=label, path=resolved, recursive=recursive))

    configured = os.environ.get(ENV_DOC_ROOTS, "").strip()
    if configured:
        for index, entry in enumerate(configured.split(os.pathsep)):
            entry = entry.strip()
            if not entry:
                continue
            candidate = Path(entry)
            add(f"env[{index}]", candidate, candidate.is_dir())
        for root in extra_roots:
            add(root.label, root.path, root.recursive)
        return tuple(roots[:MAX_DOC_ROOTS])

    add("tool-docs", tool_root / "docs", True)

    # The depot root is the highest ancestor that owns a Doc/ directory; stop
    # there. Without that boundary the ascent would happily adopt whatever
    # unrelated directory happens to sit above the checkout (a temp directory,
    # for instance) just because it holds a loose document.
    ancestors = tuple(tool_root.parents)[:MAX_DOC_ROOT_ANCESTORS]
    with_doc_directory = [
        index for index, ancestor in enumerate(ancestors) if (ancestor / "Doc").is_dir()
    ]
    considered = ancestors[: with_doc_directory[-1] + 1] if with_doc_directory else ancestors[:1]

    for ancestor in considered:
        doc_directory = ancestor / "Doc"
        if doc_directory.is_dir():
            try:
                children = sorted(
                    (child for child in doc_directory.iterdir() if child.is_dir()),
                    key=lambda item: item.name,
                )
            except OSError:
                children = []
            for child in children:
                add(f"{ancestor.name}/Doc/{child.name}", child, True)
            # Documents also sit directly in Doc/ next to those subdirectories.
            add(f"{ancestor.name}/Doc", doc_directory, False)
        try:
            has_loose_documents = any(
                entry.is_file() and _has_doc_suffix(entry.name)
                for entry in ancestor.iterdir()
            )
        except OSError:
            has_loose_documents = False
        if has_loose_documents:
            add(f"{ancestor.name}-root", ancestor, False)

    for root in extra_roots:
        add(root.label, root.path, root.recursive)

    return tuple(roots[:MAX_DOC_ROOTS])


def default_doc_catalog_config(
    *,
    tool_root: Path,
    cache_directory: Path | None = None,
    extra_roots: Sequence[DocRoot] = (),
) -> DocCatalogConfig:
    """Build the default configuration; ``cache_directory`` defaults to no cache."""
    cache_path: Path | None = None
    if cache_directory is not None:
        cache_path = Path(cache_directory) / DOC_CATALOG_CACHE_NAME
    return DocCatalogConfig(
        roots=discover_doc_roots(tool_root=tool_root, extra_roots=extra_roots),
        cache_path=cache_path,
    )


def doc_query_terms(text: str) -> tuple[str, ...]:
    """Extract deterministic search terms from a query.

    ASCII words are taken whole (lower-cased); ``/`` is a separator so that an
    asset path such as ``/Game/Genmech/Thing.Thing`` contributes ``game``,
    ``genmech`` and ``thing.thing`` instead of one unmatchable fragment. CJK text
    has no word boundaries, so each run contributes the full run plus its
    two-character shingles. ASCII terms are kept ahead of CJK ones because they
    are the reliable anchors in a mixed query.
    """
    if not isinstance(text, str) or not text.strip():
        return ()

    lowered = text.lower()
    ascii_terms: list[str] = []
    cjk_terms: list[str] = []
    seen: set[str] = set()

    def remember(bucket: list[str], term: str) -> None:
        if not term or term in seen:
            return
        seen.add(term)
        bucket.append(term)

    for match in _ASCII_WORD.finditer(lowered):
        term = match.group(0).strip("_./-")
        if len(term) >= 2:
            remember(ascii_terms, term)

    for match in _CJK_RUN.finditer(lowered):
        run = match.group(0)
        remember(cjk_terms, run)
        for index in range(len(run) - 1):
            remember(cjk_terms, run[index : index + 2])

    terms = ascii_terms[:MAX_DOC_ASCII_TERMS] + cjk_terms[:MAX_DOC_CJK_TERMS]
    return tuple(terms[:MAX_DOC_QUERY_TERMS])


def _parse_markdown(path: Path) -> tuple[str, list[str]]:
    """Return ``(title, headings)`` from ATX headings only; never raises on content."""
    title = ""
    headings: list[str] = []
    try:
        handle = path.open("r", encoding="utf-8-sig", errors="replace")
    except (OSError, ValueError):
        return "", []
    with handle:
        for raw in handle:
            line = raw.strip()
            if not line.startswith("#"):
                continue
            marker = len(line) - len(line.lstrip("#"))
            if marker < 1 or marker > 6:
                continue
            text = line[marker:].strip().strip("#").strip()
            if not text:
                continue
            if len(text) > MAX_DOC_HEADING_CHARS:
                text = text[:MAX_DOC_HEADING_CHARS]
            if marker == 1:
                if not title:
                    title = text
                continue
            if len(headings) < MAX_DOC_HEADINGS:
                headings.append(text)
    return title, headings


def _local_name(tag: Any) -> str:
    """Return an XML tag without its ``{namespace}`` prefix."""
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _read_archive_member(archive: zipfile.ZipFile, name: str) -> bytes | None:
    """Read at most ``MAX_ARCHIVE_MEMBER_BYTES`` of one archive member.

    OOXML parts are far larger than the fingerprints this catalog keeps, so the
    read is bounded at the source: a truncated XML document still yields every
    element parsed before the cut, which is exactly the leading content wanted
    (header rows, sheet names, first paragraphs).
    """
    try:
        info = archive.getinfo(name)
    except KeyError:
        return None
    if info.file_size <= 0:
        return None
    try:
        with archive.open(info) as handle:
            return handle.read(MAX_ARCHIVE_MEMBER_BYTES)
    except (OSError, zipfile.BadZipFile, zlib.error, RuntimeError, ValueError):
        return None


def _collect_xml_texts(raw: bytes, local_names: frozenset[str], limit: int) -> list[str]:
    """Collect the text of the first ``limit`` matching elements, never raising.

    Elements are deliberately left in the tree: clearing a child while parsing
    would empty its parent's ``itertext()`` before the parent is reached, which
    silently drops every value held in a nested run (``<si><t>`` in a workbook,
    ``<w:p><w:r><w:t>`` in a document).
    """
    collected: list[str] = []
    try:
        for _, element in ElementTree.iterparse(io.BytesIO(raw), events=("end",)):
            if _local_name(element.tag) not in local_names:
                continue
            text = "".join(element.itertext()).strip()
            if not text:
                continue
            if len(text) > MAX_DOC_HEADING_CHARS:
                text = text[:MAX_DOC_HEADING_CHARS]
            if text not in collected:
                collected.append(text)
                if len(collected) >= limit:
                    break
    except (ElementTree.ParseError, ValueError, zlib.error):
        # A truncated member is expected; whatever was parsed already stands.
        pass
    return collected


def _collect_attribute_values(raw: bytes, local_name: str, attribute: str, limit: int) -> list[str]:
    """Collect one attribute from the first ``limit`` matching elements."""
    collected: list[str] = []
    try:
        for _, element in ElementTree.iterparse(io.BytesIO(raw), events=("end",)):
            if _local_name(element.tag) != local_name:
                continue
            value = element.get(attribute)
            if not value:
                continue
            value = value.strip()
            if value and value not in collected:
                collected.append(value[:MAX_DOC_HEADING_CHARS])
                if len(collected) >= limit:
                    break
    except (ElementTree.ParseError, ValueError, zlib.error):
        pass
    return collected


def _archive_title(archive: zipfile.ZipFile) -> str:
    """Return the OOXML document title, or an empty string."""
    raw = _read_archive_member(archive, "docProps/core.xml")
    if not raw:
        return ""
    titles = _collect_xml_texts(raw, frozenset({"title"}), 1)
    return titles[0] if titles else ""


def _parse_spreadsheet(path: Path) -> tuple[str, list[str]]:
    """Return ``(title, headings)`` for an xlsx/xlsm workbook.

    Headings are the sheet names followed by the leading shared strings. The
    shared-string table is written in first-seen order, so its head is the
    header row of the first sheet -- the most searchable content in the file.
    """
    try:
        with zipfile.ZipFile(path) as archive:
            title = _archive_title(archive) or path.stem
            headings: list[str] = []
            workbook = _read_archive_member(archive, "xl/workbook.xml")
            if workbook:
                headings.extend(
                    _collect_attribute_values(
                        workbook, "sheet", "name", MAX_SPREADSHEET_SHEETS
                    )
                )
            shared = _read_archive_member(archive, "xl/sharedStrings.xml")
            if shared:
                snippets = _collect_xml_texts(shared, frozenset({"si"}), MAX_ARCHIVE_TEXT_SNIPPETS)
                headings.extend(snippet for snippet in snippets if snippet not in headings)
    except (OSError, zipfile.BadZipFile, RuntimeError, ValueError, zlib.error):
        return path.stem, []
    return title, headings[:MAX_DOC_HEADINGS]


def _parse_ooxml_text(path: Path) -> tuple[str, list[str]]:
    """Return ``(title, headings)`` for a docx/pptx archive.

    Paragraph runs are used as headings: they give the pointer catalog keyword
    coverage and a useful "matched here" label without storing any body text.
    """
    try:
        with zipfile.ZipFile(path) as archive:
            title = _archive_title(archive) or path.stem
            headings: list[str] = []
            if path.suffix.lower() == ".docx":
                raw = _read_archive_member(archive, "word/document.xml")
                if raw:
                    headings.extend(
                        _collect_xml_texts(raw, frozenset({"p"}), MAX_ARCHIVE_TEXT_SNIPPETS)
                    )
            else:
                names = sorted(
                    name
                    for name in archive.namelist()
                    if name.startswith("ppt/slides/slide") and name.endswith(".xml")
                )
                for name in names[:MAX_ARCHIVE_TEXT_SNIPPETS]:
                    raw = _read_archive_member(archive, name)
                    if not raw:
                        continue
                    headlines = _collect_xml_texts(raw, frozenset({"t"}), 1)
                    headings.extend(item for item in headlines if item not in headings)
    except (OSError, zipfile.BadZipFile, RuntimeError, ValueError, zlib.error):
        return path.stem, []
    return title, headings[:MAX_DOC_HEADINGS]


def _parse_text(path: Path) -> tuple[str, list[str]]:
    """Return ``(title, headings)`` for a plain .txt file."""
    try:
        with path.open("r", encoding="utf-8-sig", errors="replace") as handle:
            for raw in handle:
                line = raw.strip()
                if line:
                    return line[:MAX_DOC_HEADING_CHARS], []
    except (OSError, ValueError):
        pass
    return path.stem, []


def parse_document(path: Path) -> tuple[str, list[str]]:
    """Dispatch to the parser for one document, never raising."""
    suffix = path.suffix.lower()
    if suffix == MARKDOWN_SUFFIX:
        title, headings = _parse_markdown(path)
        return title or path.stem, headings
    if suffix == ".txt":
        return _parse_text(path)
    if suffix in {".xlsx", ".xlsm"}:
        return _parse_spreadsheet(path)
    if suffix in {".docx", ".pptx"}:
        return _parse_ooxml_text(path)
    return path.stem, []


def _iter_documents(
    root: DocRoot,
    budget: list[int],
    unsupported: dict[str, int] | None = None,
) -> Iterable[Path]:
    """Yield scannable documents under one root, consuming a shared entry budget.

    A root may also point straight at a single document, which lets a
    deployment name one loose design file (a white paper, for example) without
    adding the whole directory that happens to contain it. Files in the
    unreadable tail (pdf, legacy ppt/doc, xmind) are counted into
    ``unsupported`` so the response can report them honestly.
    """

    def note(name: str) -> bool:
        suffix = Path(name).suffix.lower()
        if suffix in DOC_SUFFIXES:
            return True
        if unsupported is not None and suffix in UNSUPPORTED_DOC_SUFFIXES:
            unsupported[suffix] = unsupported.get(suffix, 0) + 1
        return False

    if root.path.is_file():
        if _has_doc_suffix(root.path.name):
            budget[0] -= 1
            if budget[0] >= 0:
                yield root.path
        elif unsupported is not None:
            note(root.path.name)
        return

    if root.recursive:
        for directory, subdirectories, filenames in os.walk(root.path):
            subdirectories[:] = sorted(
                name
                for name in subdirectories
                if name not in _SKIP_DIRECTORIES and not name.startswith(".")
            )
            for name in sorted(filenames):
                budget[0] -= 1
                if budget[0] < 0:
                    return
                if note(name):
                    yield Path(directory) / name
        return

    try:
        entries = sorted(root.path.iterdir(), key=lambda item: item.name)
    except OSError:
        return
    for entry in entries:
        if not note(entry.name):
            continue
        try:
            if not entry.is_file():
                continue
        except OSError:
            continue
        budget[0] -= 1
        if budget[0] < 0:
            return
        yield entry


class DocCatalog:
    """Read-only document pointer catalog backed by an optional JSON cache."""

    def __init__(self, config: DocCatalogConfig) -> None:
        self.config = config
        self._manifest: dict[str, Any] | None = None

    # -- cache ---------------------------------------------------------------

    def _write_cache(self, manifest: dict[str, Any]) -> None:
        """Best-effort cache write: a failure must never fail a read-only query."""
        cache_path = self.config.cache_path
        if cache_path is None:
            return
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = cache_path.with_suffix(cache_path.suffix + ".tmp")
            temporary.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
            temporary.replace(cache_path)
        except (OSError, ValueError, TypeError):
            return

    # -- manifest ------------------------------------------------------------

    def _validate_manifest(self, manifest: dict[str, Any]) -> dict[str, Any] | None:
        """Return the manifest when its schema still matches, else ``None``.

        Root changes do not invalidate the cache on their own: records are keyed
        by absolute path, so adding or removing a root simply means the added
        files are parsed and the removed ones are ignored.
        """
        schema = manifest.get("schemaVersion")
        if schema != DOC_CATALOG_SCHEMA_VERSION:
            return None
        files = manifest.get("files")
        if not isinstance(files, list):
            return None
        return manifest

    def _read_manifest(self) -> dict[str, Any] | None:
        """Read the manifest from the cache when it is present and usable."""
        cache_path = self.config.cache_path
        if cache_path is None:
            return None
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        return self._validate_manifest(payload)

    def manifest(self, *, force: bool = False) -> dict[str, Any]:
        """Return the current manifest, scanning at most once per instance.

        The cache only ever supplies previously parsed titles and headings for
        files whose size and mtime still match; everything else is re-read, so a
        stale cache can never change the answer, only the work it costs.
        """
        if self._manifest is not None and not force:
            return self._manifest

        cached = self._read_manifest()
        previous: dict[str, dict[str, Any]] = {}
        if cached is not None:
            for record in cached["files"]:
                if isinstance(record, dict) and isinstance(record.get("path"), str):
                    previous[record["path"]] = record
        budget = [MAX_DOC_SCAN_ENTRIES]
        records: list[dict[str, Any]] = []
        unsupported: dict[str, int] = {}

        for root in self.config.roots:
            for path in _iter_documents(root, budget, unsupported):
                try:
                    stat = path.stat()
                except OSError:
                    continue
                key = path.as_posix()
                modified = _mtime_iso(stat.st_mtime)
                suffix = path.suffix.lower()
                if suffix in TEXT_DOC_SUFFIXES and stat.st_size > MAX_DOC_FILE_BYTES:
                    continue
                prior = previous.get(key)
                if (
                    isinstance(prior, dict)
                    and prior.get("sizeBytes") == stat.st_size
                    and prior.get("modifiedUtc") == modified
                    and isinstance(prior.get("headings"), list)
                ):
                    title = str(prior.get("title") or path.stem)
                    headings = [str(item) for item in prior["headings"][:MAX_DOC_HEADINGS]]
                else:
                    title, headings = parse_document(path)
                    title = title or path.stem
                try:
                    relative = path.relative_to(root.path).as_posix()
                except ValueError:
                    relative = path.name
                if relative in {"", "."}:
                    # The root is the file itself; keep a readable identifier.
                    relative = _document_label(path)
                records.append(
                    {
                        "path": key,
                        "root": root.label,
                        "relativePath": relative,
                        "title": title,
                        "headings": headings,
                        "kind": DOC_KIND_BY_SUFFIX.get(suffix, "file"),
                        "sizeBytes": int(stat.st_size),
                        "modifiedUtc": modified,
                    }
                )

        records.sort(key=lambda record: (record["root"], record["relativePath"], record["path"]))
        kinds: dict[str, int] = {}
        for record in records:
            kind = str(record.get("kind", "file"))
            kinds[kind] = kinds.get(kind, 0) + 1
        manifest: dict[str, Any] = {
            "schemaVersion": DOC_CATALOG_SCHEMA_VERSION,
            "generatedAtUtc": _utc_now_iso(),
            "roots": [root.path.as_posix() for root in self.config.roots],
            "rootLabels": [root.label for root in self.config.roots],
            "fileCount": len(records),
            "kindCounts": dict(sorted(kinds.items())),
            "unsupportedKindCounts": dict(sorted(unsupported.items())),
            "truncatedScan": budget[0] < 0,
            "files": records,
        }
        self._manifest = manifest
        self._write_cache(manifest)
        return manifest

    # -- search --------------------------------------------------------------

    def search(
        self,
        query: str,
        *,
        asset_paths: Sequence[str] = (),
        limit: int | None = None,
    ) -> tuple[list[dict[str, Any]], tuple[str, ...]]:
        """Return ``(pointers, queryTerms)`` ordered by score then path."""
        combined = " ".join([query, *[str(item) for item in asset_paths]])
        terms = doc_query_terms(combined)
        if not terms:
            return [], ()

        records = self.manifest().get("files", [])
        pointers: list[dict[str, Any]] = []

        for record in records:
            if not isinstance(record, dict):
                continue
            title = str(record.get("title", "")).lower()
            relative = str(record.get("relativePath", "")).lower()
            headings = [str(item) for item in record.get("headings", []) if isinstance(item, str)]
            lowered_headings = [item.lower() for item in headings]

            score = 0
            matched_terms: list[str] = []
            matched_headings: list[str] = []

            for term in terms:
                weight = 0
                if term in title:
                    weight += DOC_TITLE_WEIGHT
                if term in relative:
                    weight += DOC_PATH_WEIGHT
                here = [
                    headings[index]
                    for index, heading in enumerate(lowered_headings)
                    if term in heading
                ]
                if here:
                    weight += DOC_HEADING_WEIGHT * min(len(here), DOC_HEADING_HITS_PER_TERM)
                    for heading in here:
                        if heading in matched_headings:
                            continue
                        if len(matched_headings) >= MAX_DOC_MATCHED_HEADINGS:
                            break
                        matched_headings.append(heading)
                if weight:
                    score += weight
                    matched_terms.append(term)

            if score <= 0:
                continue
            pointers.append(
                {
                    "path": str(record.get("path", "")),
                    "root": str(record.get("root", "")),
                    "relativePath": str(record.get("relativePath", "")),
                    "title": str(record.get("title", "")),
                    "kind": str(record.get("kind", "file")),
                    "score": score,
                    "matchedTerms": matched_terms[:MAX_DOC_QUERY_TERMS],
                    "matchedHeadings": matched_headings,
                    "sizeBytes": int(record.get("sizeBytes", 0) or 0),
                    "modifiedUtc": str(record.get("modifiedUtc", "")),
                }
            )

        pointers.sort(
            key=lambda item: (-int(item["score"]), item["root"], item["relativePath"])
        )
        maximum = self.config.max_pointers if limit is None else max(0, int(limit))
        return pointers[:maximum], terms

    def section(
        self,
        query: str,
        *,
        asset_paths: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Build the Task Context ``docPointers`` section."""
        root_labels = [root.label for root in self.config.roots]
        try:
            pointers, terms = self.search(query, asset_paths=asset_paths)
            manifest = self.manifest()
        except (OSError, ValueError, RuntimeError, TypeError) as exc:
            return {
                "included": False,
                "reason": f"doc-catalog-unavailable:{type(exc).__name__}",
                "roots": root_labels,
            }

        file_count = int(manifest.get("fileCount", 0) or 0)
        if not root_labels:
            return {"included": False, "reason": "doc-catalog-no-roots", "roots": []}
        if not file_count:
            return {"included": False, "reason": "doc-catalog-empty", "roots": root_labels}

        section: dict[str, Any] = {
            "included": True,
            "source": "document-pointer-catalog",
            "schemaVersion": DOC_CATALOG_SCHEMA_VERSION,
            "roots": root_labels,
            "fileCount": file_count,
            "kindCounts": manifest.get("kindCounts", {}),
            "queryTerms": list(terms),
            "pointerCount": len(pointers),
            "truncated": False,
            "pointers": pointers,
            "note": (
                "Pointers only; open the file to read its content. Documents are "
                "not part of the SQLite index. Scanned kinds: "
                + ", ".join(sorted(set(DOC_KIND_BY_SUFFIX.values()))) + "."
            ),
        }
        unsupported = manifest.get("unsupportedKindCounts") or {}
        if unsupported:
            section["unsupportedKindCounts"] = unsupported
        if manifest.get("truncatedScan"):
            section["truncatedScan"] = True
        return section


def build_default_doc_catalog(
    *,
    tool_root: Path,
    cache_directory: Path | None = None,
) -> DocCatalog | None:
    """Return the default catalog, or ``None`` when disabled by the environment.

    ``UEAK_DOC_CATALOG_DISABLE`` accepts the usual truthy spellings so a
    deployment can turn document pointers off without a code change.
    """
    if os.environ.get(ENV_DOC_DISABLE, "").strip().lower() in {"1", "true", "yes", "on"}:
        return None
    config = default_doc_catalog_config(
        tool_root=Path(tool_root),
        cache_directory=cache_directory,
    )
    if not config.roots:
        return None
    return DocCatalog(config)

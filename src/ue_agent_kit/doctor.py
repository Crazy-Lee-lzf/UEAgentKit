"""Read-only environment diagnostics for ``ue-agent doctor``."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Literal

from . import __version__
from .agent_api import IndexQueryService, IndexSnapshotError
from .config import (
    DEFAULT_DATABASE,
    DEFAULT_MEMORY_DATABASE,
    TOOL_ROOT,
    resolve_project_policy,
)
from .editor_bridge import LiveEditorBridgeConfig, LiveEditorBridgeService, LiveEditorError
from .memory_schema import CURRENT_MEMORY_SCHEMA_VERSION
from .patches import validate_policy_document
from .schema import CURRENT_SCHEMA_VERSION

CheckStatus = Literal["ok", "warn", "fail"]

_INI_SWITCH_KEYS: tuple[str, ...] = (
    "SubprocessWorkflow",
    "BlueprintStructuralEdit",
    "WorldStructuralEdit",
    "ExperimentalGraphLayoutApply",
    "ExperimentalGraphPatchEdit",
    "ExperimentalNodeSpawn",
)


def _check_entry(
    check_id: str,
    status: CheckStatus,
    message: str,
    *,
    fix: str = "",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": check_id,
        "status": status,
        "message": message,
        "fix": fix,
    }
    if details:
        entry["details"] = details
    return entry


def _check_python_sqlite() -> dict[str, Any]:
    py_version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info < (3, 11):
        return _check_entry(
            "python_sqlite",
            "fail",
            f"Python {py_version} is below the required 3.11+ runtime.",
            fix="Install Python 3.11-3.14 (on Windows, invoke with `py -3.12`) and re-run scripts\\setup_python.cmd.",
            details={"pythonVersion": py_version, "sqliteVersion": sqlite3.sqlite_version},
        )
    fts5_ok = False
    fts5_error = ""
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE VIRTUAL TABLE _ueak_fts_probe USING fts5(content)")
        fts5_ok = True
    except sqlite3.DatabaseError as exc:
        fts5_error = str(exc)
    finally:
        conn.close()
    if not fts5_ok:
        return _check_entry(
            "python_sqlite",
            "fail",
            f"SQLite FTS5 extension is unavailable ({fts5_error}).",
            fix="Use an official Python 3.11-3.14 distribution compiled with SQLite FTS5 enabled.",
            details={"pythonVersion": py_version, "sqliteVersion": sqlite3.sqlite_version},
        )
    mcp_installed = importlib.util.find_spec("mcp") is not None
    if not mcp_installed:
        return _check_entry(
            "python_sqlite",
            "warn",
            f"Python {py_version} + SQLite {sqlite3.sqlite_version} (FTS5) ready, but the `mcp` package is missing.",
            fix="Run scripts\\setup_python.cmd -WithMcp (or `pip install mcp jsonschema`).",
            details={
                "pythonVersion": py_version,
                "sqliteVersion": sqlite3.sqlite_version,
                "fts5Available": True,
                "mcpInstalled": False,
            },
        )
    return _check_entry(
        "python_sqlite",
        "ok",
        f"Python {py_version}, SQLite {sqlite3.sqlite_version} (FTS5), and `mcp` are ready.",
        details={
            "pythonVersion": py_version,
            "sqliteVersion": sqlite3.sqlite_version,
            "fts5Available": True,
            "mcpInstalled": True,
        },
    )


def _check_index_database(database: Path | None) -> dict[str, Any]:
    explicit = database is not None
    target = (database or DEFAULT_DATABASE).expanduser().resolve()
    if not target.is_file():
        status: CheckStatus = "fail" if explicit else "warn"
        return _check_entry(
            "index_database",
            status,
            f"Index database does not exist: {target}",
            fix="Run scripts\\BuildIndex.cmd -Project <Project.uproject> -Output <ExportDir> -Database <DbPath> or run MCP in --mode dev / --pure-live.",
            details={"path": str(target), "explicit": explicit, "exists": False},
        )
    try:
        info = IndexQueryService(target).check()
    except (IndexSnapshotError, sqlite3.DatabaseError, OSError, ValueError) as exc:
        return _check_entry(
            "index_database",
            "fail",
            f"Index database is not healthy or not quiescent: {exc}",
            fix=f"Ensure no writer holds {target.name}, or rebuild with `ue-agent index build --rebuild --database \"{target}\" <ExportDir>`.",
            details={
                "path": str(target),
                "explicit": explicit,
                "exists": True,
                "expectedSchemaVersion": CURRENT_SCHEMA_VERSION,
            },
        )
    schema_ver = info.get("databaseSchemaVersion")
    asset_count = (info.get("stats") or {}).get("assets", 0)
    return _check_entry(
        "index_database",
        "ok",
        f"Index database is quiescent (schema v{schema_ver}, project {info.get('projectKey')!r}, {asset_count} assets).",
        details={"path": str(target), "explicit": explicit, "exists": True, **info},
    )


def _check_memory_database(memory_database: Path | None) -> dict[str, Any]:
    explicit = memory_database is not None
    target = (memory_database or DEFAULT_MEMORY_DATABASE).expanduser().resolve()
    if not target.is_file():
        return _check_entry(
            "memory_database",
            "warn",
            f"Project Memory database has not been initialized yet: {target}",
            fix=f"Initialize on first run with `--enable-project-memory` (or `ue-agent memory status --memory-database \"{target}\" --project-key <ProjectName>`).",
            details={
                "path": str(target),
                "explicit": explicit,
                "exists": False,
                "expectedSchemaVersion": CURRENT_MEMORY_SCHEMA_VERSION,
            },
        )
    sidecars = [str(target.with_name(f"{target.name}{suffix}")) for suffix in ("-wal", "-shm", "-journal") if target.with_name(f"{target.name}{suffix}").exists()]
    try:
        connection = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
        try:
            row = connection.execute(
                "SELECT value FROM memory_meta WHERE key = 'schema_version'"
            ).fetchone()
            schema_version = int(row[0]) if row is not None else 0
            count_row = connection.execute("SELECT COUNT(*) FROM memory_records").fetchone()
            record_count = int(count_row[0]) if count_row is not None else 0
        finally:
            connection.close()
    except (sqlite3.DatabaseError, ValueError, TypeError, OSError) as exc:
        return _check_entry(
            "memory_database",
            "fail",
            f"Project Memory database could not be read: {exc}",
            fix=f"Inspect or reinitialize the Project Memory database at {target}.",
            details={"path": str(target), "explicit": explicit, "exists": True},
        )
    if schema_version != CURRENT_MEMORY_SCHEMA_VERSION:
        return _check_entry(
            "memory_database",
            "fail",
            f"Project Memory schema is v{schema_version}; expected v{CURRENT_MEMORY_SCHEMA_VERSION}.",
            fix="Run a writable `ue-agent memory status` command or start MCP with `--enable-project-memory` to run schema migrations.",
            details={
                "path": str(target),
                "explicit": explicit,
                "schemaVersion": schema_version,
                "expectedSchemaVersion": CURRENT_MEMORY_SCHEMA_VERSION,
            },
        )
    if sidecars:
        return _check_entry(
            "memory_database",
            "warn",
            f"Project Memory schema is v{schema_version} ({record_count} records), with active SQLite journal/WAL files present.",
            fix="Close active writers when taking backups of the Project Memory SQLite file.",
            details={
                "path": str(target),
                "schemaVersion": schema_version,
                "recordCount": record_count,
                "sidecars": sidecars,
            },
        )
    return _check_entry(
        "memory_database",
        "ok",
        f"Project Memory database schema v{schema_version} is valid ({record_count} records).",
        details={
            "path": str(target),
            "explicit": explicit,
            "schemaVersion": schema_version,
            "recordCount": record_count,
        },
    )


def _read_uplugin_version(path: Path) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return ""
    value = data.get("VersionName") if isinstance(data, dict) else ""
    return str(value) if isinstance(value, str) else ""


def _check_project_and_plugin(
    project_path: Path | None,
    engine_root: Path | None,
) -> dict[str, Any]:
    if project_path is None:
        return _check_entry(
            "project_and_plugin",
            "warn",
            "No --project (.uproject) path supplied; skipped project and plugin verification.",
            fix="Pass `--project <PathToProject.uproject>` to check plugin installation, INI switches, and Editor Bridge liveness.",
        )
    resolved_project = project_path.expanduser().resolve()
    if resolved_project.suffix.casefold() != ".uproject" or not resolved_project.is_file():
        return _check_entry(
            "project_and_plugin",
            "fail",
            f"Project path is missing or does not reference a .uproject file: {resolved_project}",
            fix="Pass the exact existing `<ProjectName>.uproject` file via `--project`.",
            details={"projectPath": str(resolved_project)},
        )
    try:
        project_json = json.loads(resolved_project.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        return _check_entry(
            "project_and_plugin",
            "fail",
            f"Failed to parse .uproject JSON: {exc}",
            fix=f"Repair invalid JSON in {resolved_project}.",
            details={"projectPath": str(resolved_project)},
        )
    if not isinstance(project_json, dict):
        return _check_entry(
            "project_and_plugin",
            "fail",
            f".uproject root must be a JSON object: {resolved_project}",
            fix=f"Verify {resolved_project} is a valid Unreal .uproject descriptor.",
            details={"projectPath": str(resolved_project)},
        )

    project_root = resolved_project.parent
    candidates = [
        project_root / "Plugins" / "UEAgentKit" / "UEAgentKit.uplugin",
    ]
    resolved_engine: Path | None = None
    if engine_root is not None:
        resolved_engine = engine_root.expanduser().resolve()
        candidates.extend(
            [
                resolved_engine / "Engine" / "Plugins" / "UEAgentKit" / "UEAgentKit.uplugin",
                resolved_engine / "Engine" / "Plugins" / "Marketplace" / "UEAgentKit" / "UEAgentKit.uplugin",
            ]
        )
    found_uplugin = next((candidate for candidate in candidates if candidate.is_file()), None)
    plugins_list = project_json.get("Plugins")
    enabled_in_uproject = False
    listed_in_uproject = False
    if isinstance(plugins_list, list):
        for entry in plugins_list:
            if isinstance(entry, dict) and entry.get("Name") == "UEAgentKit":
                listed_in_uproject = True
                enabled_in_uproject = entry.get("Enabled") is True
                break

    repo_uplugin = TOOL_ROOT / "Plugin" / "UEAgentKit" / "UEAgentKit.uplugin"
    repo_version = _read_uplugin_version(repo_uplugin)
    plugin_version = _read_uplugin_version(found_uplugin) if found_uplugin is not None else ""

    editor_dll_found = False
    editor_tests_dll_found = False
    if found_uplugin is not None:
        binaries_win64 = found_uplugin.parent / "Binaries" / "Win64"
        editor_dll_found = (binaries_win64 / "UnrealEditor-UEAgentKitEditor.dll").is_file()
        editor_tests_dll_found = (binaries_win64 / "UnrealEditor-UEAgentKitEditorTests.dll").is_file()

    details: dict[str, Any] = {
        "projectPath": str(resolved_project),
        "projectName": resolved_project.stem,
        "pluginManifestFound": str(found_uplugin) if found_uplugin is not None else "",
        "pluginVersion": plugin_version,
        "repoPluginVersion": repo_version,
        "listedInUproject": listed_in_uproject,
        "enabledInUproject": enabled_in_uproject,
        "editorDllFound": editor_dll_found,
        "editorTestsDllFound": editor_tests_dll_found,
    }
    if resolved_engine is not None:
        cmd_exe = resolved_engine / "Engine" / "Binaries" / "Win64" / "UnrealEditor-Cmd.exe"
        details["engineRoot"] = str(resolved_engine)
        details["unrealEditorCmdFound"] = cmd_exe.is_file()
        if not cmd_exe.is_file():
            return _check_entry(
                "project_and_plugin",
                "fail",
                f"UnrealEditor-Cmd.exe not found under --engine-root: {cmd_exe}",
                fix="Pass the root directory of Unreal Engine 5.6+ via `--engine-root`.",
                details=details,
            )

    if found_uplugin is None and not enabled_in_uproject:
        return _check_entry(
            "project_and_plugin",
            "fail",
            f"UEAgentKit plugin was not found in {project_root / 'Plugins' / 'UEAgentKit'} and is not enabled in {resolved_project.name}.",
            fix=f"Install/copy `Plugin/UEAgentKit` into `{project_root / 'Plugins' / 'UEAgentKit'}` (or run scripts\\InstallPluginToProject.cmd) and build with `scripts\\BuildPluginDirect.cmd`.",
            details=details,
        )
    if listed_in_uproject and not enabled_in_uproject:
        return _check_entry(
            "project_and_plugin",
            "fail",
            f"UEAgentKit is listed in {resolved_project.name} with Enabled=false.",
            fix=f"Set \"Enabled\": true for UEAgentKit in {resolved_project}.",
            details=details,
        )
    if found_uplugin is not None and repo_version and plugin_version and plugin_version != repo_version:
        return _check_entry(
            "project_and_plugin",
            "warn",
            f"Project plugin version {plugin_version} differs from repo version {repo_version}.",
            fix="Re-sync and rebuild the UEAgentKit plugin (`scripts\\BuildPluginDirect.cmd`) so C++ bridge matches Python MCP.",
            details=details,
        )
    if found_uplugin is not None and (not editor_dll_found or not editor_tests_dll_found):
        missing_dlls = []
        if not editor_dll_found:
            missing_dlls.append("UnrealEditor-UEAgentKitEditor.dll")
        if not editor_tests_dll_found:
            missing_dlls.append("UnrealEditor-UEAgentKitEditorTests.dll")
        return _check_entry(
            "project_and_plugin",
            "warn",
            f"UEAgentKit plugin manifest is present, but compiled binary missing: {', '.join(missing_dlls)}.",
            fix="Build the dual-module plugin via `scripts\\BuildPluginDirect.cmd` and copy/install into the project Plugins/UEAgentKit directory.",
            details=details,
        )
    return _check_entry(
        "project_and_plugin",
        "ok",
        f"Project {resolved_project.stem!r} is valid and UEAgentKit plugin is configured.",
        details=details,
    )


def _check_live_editor_bridge(project_path: Path | None) -> dict[str, Any]:
    if project_path is None:
        return _check_entry(
            "live_editor_bridge",
            "warn",
            "Skipped Editor Bridge probe because --project was omitted.",
            fix="Pass `--project <PathToProject.uproject>` to inspect `Saved/UEAgentKit/EditorBridge.json`.",
        )
    resolved_project = project_path.expanduser().resolve()
    if resolved_project.suffix.casefold() != ".uproject" or not resolved_project.is_file():
        return _check_entry(
            "live_editor_bridge",
            "warn",
            "Skipped Editor Bridge probe because --project is not a readable .uproject file.",
            fix="Fix `--project` first.",
        )
    descriptor_path = resolved_project.parent / "Saved" / "UEAgentKit" / "EditorBridge.json"
    if not descriptor_path.is_file():
        return _check_entry(
            "live_editor_bridge",
            "warn",
            f"Live Editor Bridge descriptor not found: {descriptor_path}",
            fix="Open the project in Unreal Editor with the UEAgentKit plugin enabled to bring the localhost Editor Bridge online.",
            details={"descriptorPath": str(descriptor_path), "exists": False},
        )
    try:
        bridge = LiveEditorBridgeService(
            LiveEditorBridgeConfig(project_path=resolved_project, timeout_seconds=1.5),
            server_version=__version__,
        )
        status = bridge.status()
    except (LiveEditorError, FileNotFoundError, OSError, ValueError) as exc:
        return _check_entry(
            "live_editor_bridge",
            "warn",
            f"Live Editor Bridge check reported an error: {exc}",
            fix="Restart Unreal Editor cleanly or verify plugin version compatibility.",
            details={"descriptorPath": str(descriptor_path), "exists": True},
        )
    if status.get("state") == "available":
        return _check_entry(
            "live_editor_bridge",
            "ok",
            f"Live Editor Bridge is online (pid={status.get('processId')}, pieState={status.get('pieState')}, capabilities={len(status.get('capabilities', []))}).",
            details={"descriptorPath": str(descriptor_path), **status},
        )
    reason_code = str(status.get("reasonCode", "live-editor-unavailable"))
    fix_hint = "Ensure Unreal Editor is running for this exact project path."
    if reason_code == "live-editor-version-mismatch":
        fix_hint = f"Rebuild/reinstall plugin to match MCP server version {__version__} (`scripts\\BuildPluginDirect.cmd`)."
    elif reason_code == "live-editor-unavailable":
        fix_hint = "Stale EditorBridge.json or Unreal Editor is closed; launch Unreal Editor for this project."
    check_status: CheckStatus = "fail" if reason_code in {"live-editor-version-mismatch", "live-editor-project-mismatch", "live-editor-protocol-error"} else "warn"
    return _check_entry(
        "live_editor_bridge",
        check_status,
        f"Live Editor Bridge is not reachable ({reason_code}): {status.get('reason', '')}",
        fix=fix_hint,
        details={"descriptorPath": str(descriptor_path), **status},
    )


def _check_default_engine_ini(project_path: Path | None) -> dict[str, Any]:
    if project_path is None:
        return _check_entry(
            "default_engine_ini",
            "warn",
            "Skipped Config/DefaultEngine.ini [UEAgentKit] inspection because --project was omitted.",
            fix="Pass `--project <PathToProject.uproject>` to inspect project opt-in switches.",
        )
    resolved_project = project_path.expanduser().resolve()
    project_root = resolved_project if resolved_project.is_dir() else resolved_project.parent
    ini_path = project_root / "Config" / "DefaultEngine.ini"
    switches: dict[str, bool] = {key: False for key in _INI_SWITCH_KEYS}
    key_lookup = {key.lower(): key for key in _INI_SWITCH_KEYS}
    if not ini_path.is_file():
        return _check_entry(
            "default_engine_ini",
            "warn",
            f"Config/DefaultEngine.ini not found at {ini_path}; all [UEAgentKit] switches are effectively False.",
            fix="No INI opt-in is needed for `--mode dev` live writes. Add `[UEAgentKit]` switches only for subprocess or experimental opt-in.",
            details={"iniPath": str(ini_path), "exists": False, "switches": switches},
        )
    in_section = False
    try:
        text = ini_path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        return _check_entry(
            "default_engine_ini",
            "fail",
            f"Unable to read {ini_path}: {exc}",
            fix=f"Check file permissions on {ini_path}.",
            details={"iniPath": str(ini_path)},
        )
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_section = line[1:-1].strip().lower() == "ueagentkit"
            continue
        if not in_section or "=" not in line:
            continue
        key, _separator, value = line.partition("=")
        canonical = key_lookup.get(key.strip().lower())
        if canonical is not None:
            switches[canonical] = value.strip().strip('"').lower() in {"true", "1"}
    if (
        switches["ExperimentalNodeSpawn"]
        and not switches["ExperimentalGraphPatchEdit"]
        and not switches["BlueprintStructuralEdit"]
    ):
        return _check_entry(
            "default_engine_ini",
            "warn",
            "DefaultEngine.ini enables ExperimentalNodeSpawn=True while neither BlueprintStructuralEdit nor ExperimentalGraphPatchEdit is enabled (node spawn has no active patch gate).",
            fix="Set `BlueprintStructuralEdit=True` (recommended) or `ExperimentalGraphPatchEdit=True` in `[UEAgentKit]`, or disable `ExperimentalNodeSpawn`.",
            details={"iniPath": str(ini_path), "exists": True, "switches": switches},
        )
    enabled = [name for name, state in switches.items() if state]
    summary = ", ".join(f"{name}=True" for name in enabled) if enabled else "all opt-in switches False (safe default)"
    return _check_entry(
        "default_engine_ini",
        "ok",
        f"Config/DefaultEngine.ini [UEAgentKit] parsed: {summary}.",
        details={"iniPath": str(ini_path), "exists": True, "switches": switches},
    )


def _check_policy(policy_path: Path | None, project_path: Path | None) -> dict[str, Any]:
    resolved_policy: Path | None = policy_path.expanduser().resolve() if policy_path is not None else None
    source = "explicit" if resolved_policy is not None else "none"
    if resolved_policy is None and project_path is not None and project_path.expanduser().is_file():
        try:
            mapped = resolve_project_policy(project_path)
        except ValueError as exc:
            return _check_entry(
                "policy",
                "fail",
                f"Project policy manifest lookup failed: {exc}",
                fix="Fix config/projects/manifest.json or pass an explicit `--policy <Policy.json>`.",
                details={"source": "manifest"},
            )
        if mapped is not None:
            resolved_policy = mapped
            source = "project-manifest"
    if resolved_policy is None:
        return _check_entry(
            "policy",
            "warn",
            "No --policy specified and no project policy mapping found in config/projects/manifest.json.",
            fix="Use `--mode dev` to synthesize an in-memory directory-scoped policy, or pass `--policy config\\write-policy.example.json` for strict / CI mode.",
            details={"source": source},
        )
    if not resolved_policy.is_file():
        return _check_entry(
            "policy",
            "fail",
            f"Policy file does not exist: {resolved_policy}",
            fix="Pass an existing Policy JSON file via `--policy`.",
            details={"policyPath": str(resolved_policy), "source": source, "exists": False},
        )
    try:
        raw = json.loads(resolved_policy.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        return _check_entry(
            "policy",
            "fail",
            f"Policy JSON could not be parsed: {exc}",
            fix=f"Fix JSON syntax errors in {resolved_policy}.",
            details={"policyPath": str(resolved_policy), "source": source},
        )
    if not isinstance(raw, dict):
        return _check_entry(
            "policy",
            "fail",
            f"Policy JSON root must be an object: {resolved_policy}",
            fix=f"Replace {resolved_policy} with a valid Policy JSON object.",
            details={"policyPath": str(resolved_policy), "source": source},
        )
    normalized, errors = validate_policy_document(raw)
    if errors:
        return _check_entry(
            "policy",
            "fail",
            f"Policy validation failed with {len(errors)} error(s): {errors[0]['code']}: {errors[0]['message']}",
            fix=f"Fix the Policy errors in {resolved_policy} (e.g. compare against config\\write-policy.example.json).",
            details={
                "policyPath": str(resolved_policy),
                "source": source,
                "policyMode": normalized.get("policyMode", "strict"),
                "errors": errors,
            },
        )
    if project_path is not None and project_path.expanduser().stem not in normalized["allowedProjectNames"]:
        return _check_entry(
            "policy",
            "warn",
            f"Policy is valid ({normalized['policyMode']} mode), but project {project_path.expanduser().stem!r} is not in allowedProjectNames.",
            fix=f"Add {project_path.expanduser().stem!r} to `allowedProjectNames` in {resolved_policy}, or select the matching Policy.",
            details={
                "policyPath": str(resolved_policy),
                "source": source,
                "policyMode": normalized["policyMode"],
                "commitEnabled": normalized["commitEnabled"],
                "allowedAssetRoots": normalized["allowedAssetRoots"],
            },
        )
    return _check_entry(
        "policy",
        "ok",
        f"Policy is valid (policyMode={normalized['policyMode']}, commitEnabled={normalized['commitEnabled']}, roots={normalized['allowedAssetRoots']}).",
        details={
            "policyPath": str(resolved_policy),
            "source": source,
            "policyMode": normalized["policyMode"],
            "commitEnabled": normalized["commitEnabled"],
            "allowedAssetRoots": normalized["allowedAssetRoots"],
        },
    )


def run_doctor(
    *,
    project_path: Path | None = None,
    database: Path | None = None,
    memory_database: Path | None = None,
    policy_path: Path | None = None,
    engine_root: Path | None = None,
) -> dict[str, Any]:
    """Run all read-only environment checks and return structured JSON report."""
    checks = [
        _check_python_sqlite(),
        _check_index_database(database),
        _check_memory_database(memory_database),
        _check_project_and_plugin(project_path, engine_root),
        _check_live_editor_bridge(project_path),
        _check_default_engine_ini(project_path),
        _check_policy(policy_path, project_path),
    ]
    counts = {
        "ok": sum(1 for item in checks if item["status"] == "ok"),
        "warn": sum(1 for item in checks if item["status"] == "warn"),
        "fail": sum(1 for item in checks if item["status"] == "fail"),
    }
    overall: CheckStatus = (
        "fail" if counts["fail"] > 0 else ("warn" if counts["warn"] > 0 else "ok")
    )
    return {
        "schemaVersion": "1.0",
        "command": "ue-agent doctor",
        "toolVersion": __version__,
        "readOnly": True,
        "status": overall,
        "ok": overall != "fail",
        "summary": counts,
        "checks": checks,
    }


__all__ = ["run_doctor"]

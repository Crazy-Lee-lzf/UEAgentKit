# UE Agent Kit

> **TL;DR**
> 1. **What it is**: A local MCP Server and two-module Unreal Editor plugin built for the **full Agent + UE daily development loop** (assets, Blueprints, DataTables, DataAssets, Material Instances, C++ code indexing, and Project Memory; PIE remains read-only diagnostics).
> 2. **Safety model**: Every operation is classified across **R0–R3 risk tiers**—read-only by default, writes strictly scoped to authorized `/Game/` roots, in-memory Editor mutations wrapped in atomic `FScopedTransaction` (Undo-safe), **never auto-saved**, with explicit backup-backed Save and human-in-the-loop Perforce submission.
> 3. **Ergonomic startup**: One-flag presets (`--mode read|live|dev|ci`), `ue-agent doctor` diagnostics, and a compact **67-tool MCP surface** (including 10 consolidated domain facades) filtered by tool profile.

[中文文档](README.md) · [Docs Map](docs/README.md) · [5-Minute Quickstart](docs/AGENT_QUICKSTART_EN.md) · [Tool Catalog](docs/TOOL_CATALOG.md)

Current version: **0.9.0** (`pyproject.toml` and `Plugin/UEAgentKit/UEAgentKit.uplugin` stay aligned at `0.9.0`; the repository incorporates ongoing 0.10 consolidation architecture updates ahead of the next versioned release decision).

- **Verified baseline**: Unreal Engine 5.6 / Windows x64 / Python 3.11–3.14
- **Forward compatibility**: C++ plugin source maintains forward compatibility with Unreal Engine 5.7 (**not yet tested on UE 5.7**; do not claim UE 5.7 verification)

---

## What Do You Want to Do?

| Goal | Recommended Command / Mode | Read Next |
|---|---|---|
| **Check whether your environment is ready** | `.venv\Scripts\python.exe scripts\ue-agent.py doctor --project "<PROJECT_ROOT>\ProjectName.uproject"` | [Build & Run](docs/BUILD_AND_RUN.md) |
| **Daily local development (Live edits + Undo + explicit Save)** | `scripts\ue-agent-mcp.py --mode dev --project "<PROJECT_ROOT>\ProjectName.uproject" --allow-root /Game` | [Agent Quickstart](docs/AGENT_QUICKSTART_EN.md) |
| **Live Editor & PIE inspection only (zero SQLite setup)** | `scripts\ue-agent-mcp.py --pure-live --enable-live-editor --project "<PROJECT_ROOT>\ProjectName.uproject"` | [Query Modes & Live Overlay](docs/QUERY_MODES_OFFLINE_LIVE_AUTO.md) |
| **Read-only index search + Project Memory** | `scripts\ue-agent-mcp.py --mode read --database ".data\ue_agent_kit.sqlite3"` | [Memory Architecture](docs/MEMORY_ARCHITECTURE_EN.md) |
| **Strict CI / per-field allowlist writes** | `scripts\ue-agent-mcp.py --mode ci --enable-write-tools --policy "<STRICT_POLICY_JSON>" ...` | [Project-Level Config](docs/PROJECT_LEVEL_CONFIG.md) |
| **Inspect exact exposed tools & boundaries** | Call read-only `ue_get_capabilities` | [MCP Tool Catalog](docs/TOOL_CATALOG.md) |

---

## 3-Minute Quickstart

```powershell
# 1. Create Python venv with MCP support
scripts\setup_python.cmd -WithMcp

# 2. Direct-build the two-module Editor plugin (UEAgentKitEditor + UEAgentKitEditorTests)
scripts\BuildPluginDirect.cmd -EngineRoot "<UE_5.6>"

# 3. Enable the plugin in your project and run read-only diagnostics
.venv\Scripts\python.exe scripts\ue-agent.py doctor --project "<PROJECT_ROOT>\ProjectName.uproject"

# 4. Launch MCP in daily dev mode (with Unreal Editor open on that project)
scripts\RunMcp.cmd -Mode dev -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" -AllowRoot /Game
```

> Note: `--mode dev` enables Live Editor, atomic in-memory writes, and explicit Save using an in-memory `/Game`-scoped `directory` Policy; **no pre-built SQLite index or Revision Export is required**. If you also add `--enable-project-memory`, export an asset catalog and run `ue-agent.py index build` to initialize `.data\ue_agent_kit.sqlite3` (see [Build & Run](docs/BUILD_AND_RUN.md)).

---

## Architecture & R0–R3 Safety Model

```text
  MCP Client (Claude Code / Codex / Cursor / Antigravity)
        │  stdio (bounded by --tool-profile / --mode; inspect via ue_get_capabilities)
        ▼
  Python MCP Server (ue-agent-mcp.py)
   ├── [R0] Query & Context     SQLite FTS5 Index + LiveAssetOverlay + Task Context + Impact/Diff/Trust
   ├── [R0/R1] Memory v8        Real-time bounded SQLite recall + Read Piggyback Hints + Aliases + Maintain
   └── [R1/R2/R3] Write/Save/SC WritePolicy (directory|strict) -> Live Editor Bridge (TCP) -> Save/Backup
        │
        ▼  Optional read-only export & independent verification subprocesses (dual opt-in only)
  UE 5.6 Editor Plugin
   ├── UEAgentKitEditor        Live Bridge + Asset/BP/DataTable/Material/Niagara + Read-only PIE & Export Commandlets
   └── UEAgentKitEditorTests   Pure C++ Automation Tests (isolated from production runtime)
```

| Risk Tier | Representative Tools | Runtime Guarantees |
|---|---|---|
| **R0 (Read-Only / Diagnostics)** | `ue_search`, `ue_get_asset`, `ue_get_task_context`, `ue_pie`, `ue_inspect_asset_live`, `ue_compile_blueprint`, `ue_validate_*`, `ue_memory` | Bounded pagination, no project-file writes (Memory `hit_count` usage counters excepted); PIE stays strictly read-only. |
| **R1 (Single-Asset In-Memory / Memory Write)** | `ue_set_property`, `ue_asset_property`, `ue_set_niagara_module_input`, `ue_memory_write` | Scoped `directory` or `strict` Policy + atomic `FScopedTransaction` (Undo-safe) + automatic readback verification + **never auto-saved**. |
| **R2 (Structural / Batch / Snapshot Ops)** | `ue_datatable`, `ue_live_write`, `ue_patch`, `ue_apply_blueprint_patch_experimental`, `ue_apply_blueprint_graph_layout_experimental` | Registered bounded domain Operations with Preview/Apply, batch rollback, or dual experimental opt-in gates; **still never auto-saved**. |
| **R3 (Explicit Save / SC Prep)** | `ue_save_asset`, `ue_blueprint_edit(action="save")`, `ue_change_set`, `ue_source_control_prepare_*` / `resolve_text` | One-time receipt + exact confirmation phrase + backup recovery point + verification (`resident` / `checkpoint` / `immediate`); P4 `submit` / `revert` / `delete` and binary resolve remain human-only. |

**Permanent non-goals**: no arbitrary UObject reflection calls, no arbitrary Python/Shell/Console execution, no `/Engine` or read-only plugin content writes, and no automatic `Save All`. Legacy offline disk-patching Commandlets (`AssetPatchCommandlet`, `BlueprintPatchCommandlet`) and specialized animation tool families have been removed.

---

## Documentation Map

| Document | Purpose |
|---|---|
| [docs/README.md](docs/README.md) | Complete index grouped by audience and workflow |
| [docs/AGENT_QUICKSTART_EN.md](docs/AGENT_QUICKSTART_EN.md) | Client setup, `--mode` presets, and first daily-dev closed loop |
| [docs/PROJECT_STATUS_EN.md](docs/PROJECT_STATUS_EN.md) | Verified current capabilities, removals, and scope limits |
| [docs/TOOL_CATALOG.md](docs/TOOL_CATALOG.md) | All 67 exposed MCP tools, 10 consolidated facades, profiles, and safety rules |
| [docs/BUILD_AND_RUN.md](docs/BUILD_AND_RUN.md) | Two-module plugin build, index export, `ue-agent` CLI, and troubleshooting |
| [docs/MEMORY_ARCHITECTURE_EN.md](docs/MEMORY_ARCHITECTURE_EN.md) | Project Memory v8 real-time recall, aliases, hygiene, and revision anchors |
| [docs/DEVELOPER_WORKFLOWS_EN.md](docs/DEVELOPER_WORKFLOWS_EN.md) | Blueprint, DataTable, DataAsset, Material, C++, PIE, and P4 workflows |
| [docs/PROJECT_LEVEL_CONFIG.md](docs/PROJECT_LEVEL_CONFIG.md) | `directory` vs `strict` Policy, project manifests, and INI gates |
| [docs/ROADMAP_EN.md](docs/ROADMAP_EN.md) | Current consolidation baseline, next validation milestones, permanent boundaries |
| [spec/MCP_SERVER.md](spec/MCP_SERVER.md) | Machine contracts (MCP, Live Bridge, Patch Schema, Memory v8, Freshness) |

---

## Contributor Checks

```powershell
py -3.12 -m ruff check src tests scripts
py -3.12 -m pytest tests/python -q
py -3.12 scripts\ValidateRelease.py --expected-version 0.9.0 --require-release-docs --skip-tests
```

See [CHANGELOG.md](CHANGELOG.md) and [0.9.0 Release Notes](docs/RELEASE_0.9.0_EN.md).

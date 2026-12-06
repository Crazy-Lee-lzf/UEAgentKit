# UE Agent Kit

**Give AI coding agents accurate visibility and bounded, Undo-safe editing inside Unreal Engine projects.**

[中文 README](README.md) · [0.10.0 Release Notes](docs/RELEASE_0.10.0_EN.md) · [5-Minute Quickstart](docs/AGENT_QUICKSTART_EN.md) · [MCP Tool Catalog](docs/TOOL_CATALOG.md) · [Docs Map](docs/README.md)

Current version: **0.10.0** · Verified baseline: **Unreal Engine 5.6 / 5.7 (built and automation-tested on UE 5.6.1 & UE 5.7.4 / Windows x64) · Python 3.11–3.14** · [MIT License](LICENSE)

> **0.11.0 preview branch note:** this branch adds **World Partition / Level / HLOD P0+P1 workflows (`ue_world`, `ue_world_edit`, and standalone Commandlet orchestrator `scripts/hlod_build.py`)** plus Blueprint structural editing B1–B4 on top of `0.10.0` (version stays `0.10.0` until release cut). Treat [`docs/TOOL_CATALOG.md`](docs/TOOL_CATALOG.md), [`spec/`](spec/), and live `ue_get_capabilities` as the authoritative reference.

---

## Why UE Agent Kit?

AI coding agents (Claude Code, Codex, Cursor, Antigravity) handle C++ source well, yet hit a wall on real Unreal Engine projects:

- `.uasset` binaries hide Blueprint graphs, DataTable rows, DataAsset references, and Material Instance parameters;
- Text search misses cross-asset/Blueprint/C++ dependency chains and cannot see live unsaved Editor state, compile errors, or PIE runtime state;
- Unrestricted scripting or raw disk patching risks corrupting binary packages with no clean Undo or audit trail.

**UE Agent Kit** pairs a **local Python MCP Server** with a **two-module C++ Unreal Editor plugin**, turning static assets, Blueprint semantics, C++ reflection, live Editor state, and project memory into one bounded, verifiable development loop.

---

## Architecture: Three Orthogonal Fact Sources

```text
  AI Coding Agent (Claude Code / Codex / Cursor / Antigravity)
        │  MCP over stdio (surface bounded by --mode / --tool-profile)
        ▼
  UE Agent Kit MCP Server (Python)
   ├── Cold · Static Index       SQLite FTS5 + read-only exporters (Assets / Blueprints / C++ / Reflection)
   ├── Warm · Project Memory v8  Bounded real-time SQLite recall (300ms / 3200 chars) + Aliases + Read-only Hints
   └── Hot  · Live Editor Bridge Localhost TCP bridge to running Editor (Live Read / Read-only PIE / Atomic Writes)
        │
        ▼
  Unreal Engine 5.6 / 5.7 Editor Plugin
   ├── UEAgentKitEditor       Runtime plugin (Live Bridge / Read-only Diagnostics / World & HLOD / Atomic Writes / Read-only Exporters)
   └── UEAgentKitEditorTests  Isolated pure C++ Automation Tests module (decoupled from production runtime)
```

---

## 3-Minute Quickstart

### 1. Set Up Python and Build the Plugin

```powershell
# Create a Python 3.11–3.14 virtual environment with MCP dependencies
scripts\setup_python.cmd -WithMcp

# Build both Editor modules for UE 5.6 or UE 5.7 (UEAgentKitEditor + UEAgentKitEditorTests)
scripts\BuildPluginDirect.cmd -EngineRoot "<UE_5.6_OR_5.7>"
```

### 2. Enable in Your Project and Run Diagnostics

Install the compiled plugin into `<PROJECT_ROOT>\Plugins\UEAgentKit` (see `scripts\InstallProjectPlugin.cmd` and `scripts\EnableProjectPlugin.cmd`), launch Unreal Editor, and run the read-only health check:

```powershell
.venv\Scripts\python.exe scripts\ue-agent.py doctor --project "<PROJECT_ROOT>\ProjectName.uproject"
```

`doctor` verifies Python/FTS5, index DB, memory DB, `.uproject` + dual-module DLLs, Live Editor Bridge connectivity, `DefaultEngine.ini`, and `WritePolicy`, returning exact `fix` actions for any warning or failure.

### 3. Launch the MCP Server (`--mode` Presets)

```powershell
# Daily local dev (recommended): Live reads + Undo-safe writes + explicit Save, zero offline setup
scripts\RunMcp.cmd -Mode dev -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" -AllowRoot /Game
```

| Mode | Best For | Behavior |
|---|---|---|
| `--mode dev` | **Daily local development** | Enables Live Editor + atomic in-memory edits + explicit Save using an in-memory `/Game` directory Policy; **no pre-built SQLite index required** |
| `--mode live` | **Read-only Editor & PIE diagnostics** | Indexed search + Project Memory v8 + Live Editor & PIE inspection; zero write tools exposed |
| `--mode read` | **Offline research & memory** | SQLite FTS5 index search, impact analysis, and Project Memory v8 without a running Editor |
| `--mode ci` | **Controlled automation / CI** | Enforces `policyMode: "strict"` per-field allowlists |
| `--pure-live` | **Zero-SQLite instant attach** | Exposes a fixed 16-tool Live read-only + PIE surface with no database files |

> To enable persistent cross-session knowledge (`--enable-project-memory`) or whole-project impact analysis, run the read-only exporters and `ue-agent.py index build` as described in [Build & Run](docs/BUILD_AND_RUN.md).

---

## What You Can Do Today

| Area | Capabilities |
|---|---|
| **Whole-Project Asset & Code Search** | Asset catalog, Blueprint Graph/Node/Pin & variable usage, specialized DataTable/DataAsset/Material/Mesh/Niagara readers, C++ source & UE reflection index, forward/reverse reference graph, and change-impact analysis |
| **Live Editor & Multi-Asset Overlay** | Selection, open/dirty packages, Blueprint compile & error capture, asset/folder validation, exact Automation Tests; `LiveAssetOverlay` merges live Editor state for Blueprint, DataTable, DataAsset, and MaterialInstanceConstant |
| **PIE Runtime Inspector (Read-Only)** | Consolidated `ue_pie`: Server/Client worlds, paged actor queries, components/Transform/NetRole, and reflected `UPROPERTY` inspection with declaring-class provenance and explicit hop-by-hop reference traversal |
| **Bounded Live Single-Track Writes** | Blueprint defaults / component properties / pin defaults, DataAsset scalar/reference/structured properties (including `/Game/..._C`), DataTable row CRUD, Material Instance parameters, Niagara Local inputs, and multi-asset atomic batches |
| **World Partition & HLOD (0.11.0-preview)** | `ue_world` read-only inspection (maps, WP grids/cells, unloaded OFPA actors, DataLayers, LevelInstances, multi-tier HLOD coverage & empty-shell/stale-ref/cross-cell diagnostics); `ue_world_edit` transactional map/actor/component/DataLayer/LevelInstance/WP/multi-tier HLODLayer edits with explicit `save_map`; standalone `scripts/hlod_build.py` Commandlet queue runner with host/process RAM gates & checkpoints |
| **Blueprint Structural Editing (0.11.0-preview)** | Unified project INI gate `[UEAgentKit] BlueprintStructuralEdit=True` (enabled by default in `--mode dev`, backward-compatible with legacy experimental flags): continuous multi-turn dirty-package graph patching, high-frequency K2 nodes/events/full variable types & containers, functions & local variables, Actor SCS component tree & Blueprint interfaces via `ue_blueprint_edit`, plus bounded graph layout Apply |
| **Project Memory v8** | Lean SQLite real-time memory with zero vector/mount overhead: 300ms bounded recall in `ue_get_task_context`, read-only piggyback `memoryHints`, business `aliases`, C++ `Source/...` revision anchors, `ue-agent memory maintain`, and local Knowledge Web UI |
| **Perforce Advisory Helpers (Opt-In)** | Read-only status/CL/lock inspection, exact `p4 edit`, changelist preparation, and bounded plain-text `resolve -am` (never executes `submit`, `revert`, `delete`, or binary resolves) |

---

## Safety Model: R0–R3 Risk Tiers & Non-Negotiable Invariants

All **69 exposed MCP tools** (including 12 domain facades: 10 replacing 52 legacy per-verb names plus `ue_world` / `ue_world_edit`) declare their `riskTier` in `ue_get_capabilities`:

| Risk Tier | Count | Scope | Runtime Guardrails |
|---|---:|---|---|
| **R0 (Read-Only / Diagnostics)** | 51 | Search, impact, PIE, `ue_world`, live inspection, compile, validation, `ue_memory` | Bounded pagination, never modifies project files (only `ue_memory(action="get")` records usage hits in the memory DB) |
| **R1 (Single-Asset In-Memory / Memory Write)** | 4 | `ue_set_property`, `ue_asset_property`, `ue_set_niagara_module_input`, `ue_memory_write` | Write opt-in + `WritePolicy` (`directory` / `strict`) scope + atomic `FScopedTransaction` Undo, **never auto-saved** |
| **R2 (Structural / Batch / Snapshot)** | 5 | `ue_datatable`, `ue_live_write`, `ue_patch`, experimental graph/layout Apply | Bounded Operations + batch recovery or dual experimental gates, **never auto-saved** |
| **R3 (Explicit Save / Structural Edit / SC Prep)** | 9 | `ue_save_asset`, `ue_blueprint_edit`, `ue_world_edit`, `ue_change_set`, experimental Save, `ue_source_control_prepare_*` / `resolve_text` | One-time receipt + exact confirmation phrase + backup recovery point + post-save overlay refresh & targeted memory invalidation |

**Permanent non-goals**:
- No arbitrary UObject reflection invocation and no arbitrary Python / Shell / UE Console execution;
- Never mutates `/Engine`, read-only plugin content, or cross-project assets;
- Never executes automatic `Save All`; offline `.uasset` patching Commandlets have been completely removed;
- Perforce `submit`, `revert`, `delete`, and binary `.uasset`/`.umap` conflict resolution remain human-only.

---

## Documentation Map

| Topic | Docs |
|---|---|
| **Onboarding & Setup** | [Agent Quickstart](docs/AGENT_QUICKSTART_EN.md) · [Build & Run](docs/BUILD_AND_RUN.md) |
| **Release & Capabilities** | [0.10.0 Release Notes](docs/RELEASE_0.10.0_EN.md) · [Project Status](docs/PROJECT_STATUS_EN.md) · [MCP Tool Catalog](docs/TOOL_CATALOG.md) |
| **Daily Workflows & Blueprints** | [Developer Workflows](docs/DEVELOPER_WORKFLOWS_EN.md) · [Blueprint Agent E2E Usage](docs/BLUEPRINT_AGENT_E2E_USAGE_EN.md) · [AI Usage](docs/AI_USAGE.md) |
| **Memory, Overlay & Policies** | [Project Memory v8 Architecture](docs/MEMORY_ARCHITECTURE_EN.md) · [Project-Level Config & Policy](docs/PROJECT_LEVEL_CONFIG.md) · [Query Modes & Live Overlay](docs/QUERY_MODES_OFFLINE_LIVE_AUTO.md) |
| **Contracts & Roadmap** | [MCP Server Spec](spec/MCP_SERVER.md) · [Roadmap](docs/ROADMAP_EN.md) · [Changelog](CHANGELOG.md) · [Full Docs Index](docs/README.md) |

---

## Contributor Verification

```powershell
py -3.12 -m ruff check src tests scripts benchmarks
py -3.12 -m pytest tests/python -q
py -3.12 scripts\ValidateRelease.py --expected-version 0.10.0 --require-release-docs --skip-tests
```

UE Agent Kit is released under the [MIT License](LICENSE). It is an independent open-source project and is not affiliated with, sponsored by, or endorsed by Epic Games, Inc. Unreal and Unreal Engine are trademarks or registered trademarks of Epic Games, Inc.

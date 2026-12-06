# UE Agent Kit Current Status & Capabilities

> **TL;DR**
> 1. **Current release**: **0.10.0** (`pyproject.toml` and `UEAgentKit.uplugin` aligned), built around **Live Editor single-track writes, R0–R3 risk tiers, a split two-module UE plugin, and Project Memory v8**.
> 2. **Removed legacy paths**: Offline disk-patching Commandlets (`AssetPatchCommandlet`, `BlueprintPatchCommandlet`, `RunPatch.*`, `RunRollback.*`), the 5 specialized animation families (plus `IKRig`), and legacy Memory vector/mount/L0 subsystems have been removed.
> 3. **Verification scope**: Verified baseline is **Unreal Engine 5.6 / 5.7 (built and automation-tested on UE 5.6.1 & UE 5.7.4 / Windows x64, with real UE 5.7.4 World Partition / multi-tier HLOD / PIE streaming verification) · Python 3.11–3.14**.

[中文现状](PROJECT_STATUS.md) · [MCP Tool Catalog](TOOL_CATALOG.md) · [Build & Run](BUILD_AND_RUN.md)

---

## 1. Consolidation Summary

| Area | Current Implementation | What Changed |
|---|---|---|
| **Write Track** | **Live Editor single-track**: in-memory edits run via Live Editor TCP Bridge inside atomic `FScopedTransaction` (Undo-safe); saves are always explicit R3 calls. | Removed offline disk-patching Commandlets (`AssetPatchCommandlet`, `BlueprintPatchCommandlet`, `RunPatch`, `RunRollback`). |
| **Plugin Modules** | Split into `UEAgentKitEditor` (runtime) and `UEAgentKitEditorTests` (pure C++ Automation Tests). | Production editor integration is isolated from C++ test fixtures. |
| **Offline Commandlets** | **Read-only export/indexing only**: `AssetCatalogExport`, `BlueprintContextExport`, `ReflectionExport` (plus isolated `WriteFixturePlan`). | No offline asset mutation path; exports feed SQLite indexing and optional independent verification. |
| **MCP Tool Surface** | 121 definitions in registry, 52 legacy per-verb names replaced, **69 exposed tools** (including 12 domain facades), gated by 5 profiles and **R0–R3 risk tiers**. | Replaces fragmented per-verb sprawl to reduce context bloat and approval ambiguity. |
| **WritePolicy** | Supports `policyMode: "directory" \| "strict"`; `--mode dev` synthesizes an in-memory `/Game`-scoped directory policy; supports Blueprint DataAsset classes (`/Game/..._C`). | Daily local dev no longer requires hand-authored per-field JSON allowlists; CI preserves strict enforcement. |
| **Project Memory** | **Schema v8**: bounded real-time SQLite recall (300ms / 3200 chars), read-only `memoryHints`, business `aliases`, `Source/...` revision anchors, `ue-agent memory maintain`. | Removed `memory_mount`, embedding/vector backfill, `memory_l0`, `memory_distill`, and `memory_preflight`; lossless migration from v4–v7 with fail-closed v6/v7 checks. |
| **Live Overlay** | `LiveAssetOverlay` merges live Editor state for `Blueprint`, `DataTable`, `DataAsset` (`/Game/..._C`), and `MaterialInstanceConstant`, refreshing on save and invalidating affected memory records. | Extends live-over-index freshness beyond Blueprints to common data and material assets. |

---

## 2. Capability Matrix & Scope

| Domain | Status | Guardrails & Requirements |
|---|---|---|
| **SQLite Read-Only Index & Search** | **Available (R0)** | Reads `.data/ue_agent_kit.sqlite3` produced by `RunAssetCatalog` / `RunCodeKnowledge` / `RunReflectionExport`; `--pure-live` and `--mode dev` can start without an index. |
| **C++ Code & Reflection Index** | **Available (R0)** | Indexes `Source/` and UE reflection exports for symbols, inheritance, and `#include` edges; no full Clang AST or runtime dispatch claim. |
| **Live Editor Inspection & Actions** | **Available (R0)** | Selection, open/dirty assets, compile Blueprint, validate asset/folder, run exact Automation Test, and `LiveAssetOverlay`. |
| **PIE Runtime Diagnostics** | **Available (Read-Only, R0)** | `ue_pie` inspects Server/Client worlds, actors, transforms, NetRole, components, and bounded scalars with declaring class provenance; **never mutates or controls PIE lifecycle**. |
| **Property / DataTable / Material / Niagara Edits** | **Available (Opt-In, R1/R2)** | `ue_set_property`, `ue_asset_property`, `ue_datatable`, `ue_live_write`, `ue_set_niagara_module_input`; atomic `FScopedTransaction`, **never auto-saved**. |
| **Explicit Save & Verification** | **Available (R3)** | Top-level `ue_save_asset` (defaults to `verification_mode="resident"` without spawning an offline UE process) and `ue_change_set` checkpoints with backup recovery points. |
| **Blueprint Structural Editing & Layout Apply** | **Opt-In (R0/R2/R3)** | Unified project INI gate `[UEAgentKit] BlueprintStructuralEdit=True` (backward-compatible with legacy `ExperimentalGraphPatchEdit`/`ExperimentalNodeSpawn`); enabled by default in `--mode dev`. Exposes continuous multi-turn dirty-package graph patching, high-frequency K2 nodes (Macros, Make/BreakStruct, Select, Promotable, Knot, Latent, WorldContext), custom/inherited events, full K2 variable types & containers, functions/local variables, SCS component tree, and Blueprint interfaces via `ue_blueprint_edit` and atomic patches. |
| **World / World Partition / Level Instance / DataLayer / HLOD / Actor Editing & Diagnostics (P0 + P1)** | **Opt-In (R0/R3)** | `ue_world` (R0, always-on read-only) inspects maps & sublevel references, WorldSettings, World Partition (dual `RuntimeHashSet`/`RuntimeSpatialHash` + cell/ActorDesc distribution), Level Instances & streaming conflicts, DataLayers, HLOD layers, loaded/unloaded actors & components, and `analyze_hlod` diagnostics (source actor mappings, coverage & missing buckets, empty shells/invalid refs/duplicate proxies/cross-cell merges, mesh/material/texture/size stats, and 5-stage diagnostics); `ue_world_edit` requires `[UEAgentKit] WorldStructuralEdit=True` for transactional P0 edits and explicit R3 OFPA-aware `save_map` (never auto-saves); standalone CLI `scripts/hlod_build.py` orchestrates offline HLOD Commandlet queues with batching, checkpoints, RAM/private-bytes gates, and 5-stage log parsing. |
| **Project Memory v8** | **Available (R0/R1)** | Requires `--enable-project-memory` (or `--mode read\|live`) and a valid index `projectKey`; includes local read-only Knowledge Web UI. |
| **Perforce Advisory Helpers** | **Available (Opt-In, R0/R3)** | Read-only status/changelist inspection, write preparation, and bounded text conflict resolution; **P4 submit / revert / delete and binary `.uasset`/`.umap` resolve stay human-only**. |

---

## 3. Startup Presets & Diagnostics

- **`ue-agent doctor`**: Runs 7 read-only checks (Python/FTS5, index DB, memory DB, project/plugin binaries, Live Editor Bridge, `DefaultEngine.ini`, Policy).
- **`ue-agent-mcp.py --mode` presets**:
  - `--mode read`: Indexed search + Project Memory (`tool_profile="read"`).
  - `--mode live`: Indexed search + Project Memory + Live Editor read-only & PIE (`tool_profile="live"`).
  - `--mode dev`: Live Editor + atomic in-memory edits + explicit Save with synthesized `/Game` directory policy (customizable via repeatable `--allow-root`), no `--policy` or `--engine-root` required unless enabling `--enable-subprocess-workflow`.
  - `--mode ci`: Controlled automation preset; rejects non-strict policies (`policyMode != "strict"`).
  - `--pure-live`: Fixed 16-tool Live read-only surface with zero SQLite setup.

---

## 4. Platform Baseline & Out-of-Scope Boundaries

- **Verified environment**: **Unreal Engine 5.6 / 5.7 (UE 5.6.1 & UE 5.7.4 / Windows x64) / Python 3.11–3.14**.
- **Permanent non-goals**: Arbitrary procedural environment/terrain art authoring, Material/Niagara graph rewiring, arbitrary UObject reflection calls, and arbitrary Python/Shell/Console execution.
- **Independent subprocess verification**: Optional via `ue_save_asset(..., verification_mode="immediate")` or `ue_live_write(action="verify")` when dual-enabled (`SubprocessWorkflow=True` in INI + `--enable-subprocess-workflow`); resident verification stays default for fast daily iteration.

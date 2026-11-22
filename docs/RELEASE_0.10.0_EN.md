# UE Agent Kit 0.10.0 Release Notes

[中文发布说明](RELEASE_0.10.0.md) · [Project Status](PROJECT_STATUS_EN.md) · [MCP Tool Catalog](TOOL_CATALOG.md) · [CHANGELOG](../CHANGELOG.md)

Release date: **2026-11-22** · Verified baseline: **Unreal Engine 5.6 / Windows x64 / Python 3.11–3.14** (source maintains UE 5.7 forward compatibility; not yet tested on UE 5.7)

---

## Summary

**0.10.0** consolidates UE Agent Kit around a leaner, lower-friction architecture: **Live Editor single-track writes, R0–R3 risk tiers, real-time Project Memory v8, and a split two-module C++ Editor plugin**. Legacy offline disk-patching Commandlets, specialized animation sub-suites, and heavy offline memory pipelines have been removed while upgrading daily developer ergonomics.

---

## Highlights

### 1. Live Editor Single-Track Writes & R0–R3 Risk Tiers

- **Unified risk contract**: All **67 exposed MCP tools** (including 10 domain facades) publish `riskTier` (`R0`: 50, `R1`: 4, `R2`: 5, `R3`: 8) in `ue_get_capabilities`, with `capabilities.tools` strictly matching `list_tools()` (including the 6 opt-in experimental Blueprint tools).
- **Directory policy & startup presets**: `WritePolicy` adds `policyMode: "directory" | "strict"` and `/Game/..._C` Blueprint DataAsset support. New `ue-agent-mcp.py --mode read|live|dev|ci` (with repeatable `--allow-root`) and `RunMcp.ps1 -Mode` presets let local developers start without hand-authored per-field JSON allowlists or pre-built indexes.
- **Top-level `ue_save_asset` (R3)**: Live Editor memory edits and resident Save are decoupled from `SubprocessWorkflow` (`verification_mode="resident"` defaults to zero child UE processes). Post-save verification failures immediately consume the single-use receipt and surface backup paths and recovery guidance.
- **Hardened Niagara write gate & facade consistency**: `ue_set_niagara_module_input` (R1) now requires write opt-in and `WritePolicy` validation; all delegating facades normalize their response `"tool"` field to the public facade name.
- **`ue-agent doctor`**: Read-only 7-point diagnostic covering Python/FTS5, index DB, memory DB, `.uproject` + dual-module plugin DLLs, Live Editor Bridge, `DefaultEngine.ini`, and `WritePolicy`, with concrete `fix` guidance.

### 2. Project Memory Schema v8 (Real-Time & Lean)

- **Lossless v4–v7 -> v8 migration**: Preserves legacy tables without dropping data and adds fail-closed v6/v7 start-state integrity checks before migration.
- **Bounded real-time SQLite recall**: Replaces offline precomputation/mounting with direct **300ms / 3200-char (~800-token)** real-time recall in `ue_get_task_context`.
- **Passive + active retrieval**: Key read tools (`ue_get_asset`, `ue_inspect_asset_live`, `ue_get_blueprint_graph_context`, `ue_get_compile_errors`) attach purely read-only `memoryHints` without mutating the SQLite DB; `ue_memory` adds business `aliases`, compact `search` cards, `toc` (<=2000 chars), batch `get` (up to 8 records), C++ `Source/...` revision anchors, write hygiene checks, and `ue-agent memory maintain`.

### 3. Multi-Asset `LiveAssetOverlay` & Post-Save Refresh

- Extended `LiveAssetOverlay` beyond Blueprints to cover `DataTable`, `DataAsset`, and `MaterialInstanceConstant` via `editor.inspectAssetLive` + disk SHA-256.
- `ue_save_asset` automatically refreshes the session overlay (`overlayRefreshed`) and invalidates affected memory records (`memoryInvalidatedRecordIds`) with zero subprocess spawns.

### 4. Dual-Module C++ Plugin Split & Post-0.9.0 Reliability Fixes

- Split 25 pure C++ Automation Test translation units out of `UEAgentKitEditor` into `UEAgentKitEditorTests` (keeping all `UCLASS`/`USTRUCT` fixtures in `UEAgentKitEditor` so `/Script/UEAgentKitEditor.*` paths remain intact), substantially shrinking the runtime editor DLL.
- Includes all post-0.9.0 fixes: duplicate unique-key import tolerance, post-write `quiesce_database`, chunked & `-RegistryOnly` export without downgrading revisioned rows, structured object references (`Object`/`Class`/`SoftObject`/`SoftClass`), distinguishing unrevisioned index rows in `memory validate`, and guarding `FMeshNaniteSettings::bPreserveArea` behind `UE_VERSION_NEWER_THAN_OR_EQUAL(5, 7, 0)`.

### 5. Documentation & Contract Overhaul

- Rewrote `README.md`, `README_EN.md`, and core `docs/` / `spec/` documents for scannability and 0.10.0 accuracy; archived `0.4.4`–`0.9.0` release notes under `docs/releases/`.

---

## Breaking Changes & Removals

1. **Removed offline disk-patching Commandlets**: Deleted `AssetPatchCommandlet`, `BlueprintPatchCommandlet`, `scripts/RunPatch.*`, and `scripts/RunRollback.*`. Offline Commandlets remain read-only exporters (`AssetCatalogExport`, `BlueprintContextExport`, `ReflectionExport`).
2. **Removed 5 specialized animation families & `IKRig` dependency**: Deleted Retarget Postprocess, Animation Scale Fix, Additive Animation Diagnosis/Evaluation/BasePoseFix, Character Ground Contact, and Skeletal Secondary Motion (general read-only animation asset readers remain).
3. **Removed legacy offline Memory subsystems**: Deleted `memory_mount/`, `memory_vector` / `backfill-embeddings`, `memory_l0`, `memory_distill`, `memory_injection`, and `memory_preflight`.
4. **Removed legacy P7–P9 test-only layout channels and `PythonScriptPlugin` dependency**.
5. **Tightened `ue_set_niagara_module_input` gate**: Now requires write opt-in and `WritePolicy` authorization instead of being exposed on read-only live sessions.

---

## Verification Scope & Known Limits

- **Verified**: Full Python unit test suite on Windows x64 / Python 3.12, `ruff`, `ValidateRelease.py --expected-version 0.10.0 --require-release-docs`, and UE 5.6.1 Direct Build for both plugin modules (`UEAgentKitEditor` + `UEAgentKitEditorTests`).
- **Not yet verified**: Native UE 5.7 compilation/runtime (source carries forward-compat guards only); run live UE Editor acceptance smoke tests against your target project when installing the new dual-module DLLs.
- **Unchanged boundaries**: PIE remains read-only; asset create/duplicate/rename/delete, general level editing, arbitrary Python/Shell/Console/UObject reflection execution, and automatic `Save All` remain out of scope in 0.10.0.

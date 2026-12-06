# Changelog

All notable changes to UE Agent Kit are documented here.

## Unreleased

- **World Partition / Level / HLOD Inspection, Editing & Build Orchestration (Phases P0-A, P0-B & P1):**
  - Added read-only `ue_world` (`editor.world.inspect`, R0) and transactional `ue_world_edit` (`editor.world.previewEdit` / `editor.world.applyEdit` / `editor.world.save`, R3, gated by `[UEAgentKit] WorldStructuralEdit=True`) domain facades, bringing the consolidated MCP surface to 69 exposed tools across 12 facades.
  - **Phase P0-A:** Live inspection and atomic `FScopedTransaction` editing of WorldSettings, World Partition (dual `UWorldPartitionRuntimeHashSet` / `UWorldPartitionRuntimeSpatialHash` support), Level Instances (including unloaded `FLevelInstanceActorDesc` inspection and `Embedded` ↔ `Standalone` runtime behavior switching), DataLayers, HLOD Layers (including multi-tier parent chains and builder settings), cross-map batch configuration (up to 64 maps), and explicit R3 OFPA-aware `save_map` (`.umap`, `__ExternalActors__`, `__ExternalObjects__`, and associated `/Game/` assets; never auto-saves).
  - **Phase P0-B:** Map lifecycle (`create_map`, `duplicate_map` with OFPA external actor/object cloning, `open_map`, `close_map` with dirty-package protection), unloaded WP External Actor pinning & release (`release_external_actors`), Actor & Component CRUD/batch (`spawn_actor`, `duplicate_actor`, `delete_actor`, `set_actor_properties`, `batch_edit_actors`, `query_actors`, `inspect_actor`), DataLayer CRUD & assignment (`manage_data_layer`, `assign_data_layers`), classic Sublevels (`manage_sublevel`), and WP Cell / ActorDesc spatial distribution (`inspect_world_partition`).
  - **Phase P1 (`analyze_hlod` + standalone HLOD Commandlet CLI):** Added `ue_world(action="analyze_hlod")` for HLOD ↔ source actor mapping (recognizing both standard actors and lower-tier child `AWorldPartitionHLOD` GUIDs in multi-tier chains), spatial coverage & missing-region buckets, empty-shell/invalid-ref/duplicate-proxy/cross-cell merge anomaly detection, mesh/material/texture/size resource statistics, and 5-stage (`Setup`/`Load`/`Gather`/`Filter`/`Build`) diagnostics; added standalone Python CLI `scripts/hlod_build.py` (`ue_agent_kit.hlod_build_runner`) for multi-map/per-layer `WorldPartitionBuilderCommandlet` queuing, batching, checkpoints, Win32 host/process RAM gates, and 5-stage log parsing (always passes `-SkipSubmit` / `-nop4`).
- **UE 5.7 Compatibility & Dual-Engine Verification:**
  - Eliminated all 21 UE 5.7 `C4996` deprecation warnings while keeping full UE 5.6 compatibility; verified clean dual-engine builds and C++ Automation Tests on both **UE 5.6.1** and **UE 5.7.4** (Windows x64), plus real UE 5.7.4 live World Partition / 3-tier HLOD / PIE streaming validation.
- **MCP Server Error Handling & Transport Reliability:**
  - Fixed a signature mismatch in `world_tools.py` where `ue_world` and `ue_world_edit` error paths invoked `mcp_server._error_response` with 3 positional arguments (`TypeError`), aligning them with the canonical `(tool, error, *, read_only)` envelope and engaging indeterminate-write protection for destructive `ue_world_edit` timeouts/disconnects.
  - Preserved exact error codes in `mcp_server._error_response` for `WorldToolError` (including `details`), `BlueprintStructEditError`, `ChangeSetError`, and `LiveOverlayError` instead of collapsing to generic fallback codes.
  - Fixed `LiveEditorBridgeService._write_message` to loop until all bytes are sent on unbuffered `SocketIO` streams, preventing partial-write truncation on large RPC payloads.
- **Blueprint Structural Editing (Phases B1–B4, pure-C++ Unreal Editor APIs):**
  - **Phase B1 (Continuous multi-turn graph patching & unified gate):** Allowed dirty Blueprint packages during atomic graph patching so Agents can iterate across multiple patches before explicit Save; added direct `(assetPath, graphGuid)` graph resolution across `UbergraphPages` and `FunctionGraphs` without requiring Slate tab focus; generalized `removeNode` to any removable K2 node (up to 16 nodes / 16 incident edges per patch); added `connect(replaceExisting=true)` with full rollback & Undo/Redo verification; raised patch bounds (`MaxOperations=64`, `MaxNodesPerApply=32`, `MaxConnectionsPerApply=64`, `MaxConnectionsPerNode=16`, `MAX_REQUEST_BYTES=128KiB`); unified the opt-in gate under `[UEAgentKit] BlueprintStructuralEdit=True` (backward-compatible with legacy `ExperimentalGraphPatchEdit`/`ExperimentalNodeSpawn`), enabled it by default in `--mode dev`, and surfaced `preview_patch`/`apply_patch` on `ue_blueprint_edit`.
  - **Phase B2 (High-frequency K2 nodes, events & full variable system):** Enabled `actionId` spawning for `macro`, `special` (`Select`/`PromotableOperator`/`Knot`/`Branch`), `makeStruct`, `breakStruct`, WorldContext functions (`PrintString`, `GetPlayerController`, etc.), and EventGraph Latent functions (`Delay`); added `createCustomEvent` (with typed parameters, `isCallInEditor`, and same-patch `tempId` wiring) and `createEvent` (inherited/interface `FUNC_BlueprintEvent` overrides); added shared `UEAgentKitK2PinType` supporting all K2 primitive/struct/enum/object/class/soft/interface types and `Array`/`Set`/`Map` containers, variable metadata (`instanceEditable`/`exposeOnSpawn`/`category`/`tooltip`), widened `variable_get`/`variable_set`, and `removeVariable` with active-use guard.
  - **Phase B3 (Blueprint functions & local variables):** Added single Bridge RPC `editor.applyBlueprintStructEdit` and `ue_blueprint_edit` facade actions `create_function`, `edit_function`, `remove_function` (with active-use and protected/inherited guards), `create_local_variable`, and `remove_local_variable`, plus local variable support for `variable_get`/`variable_set` nodes inside FunctionGraphs.
  - **Phase B4 (Actor SCS component tree, Blueprint interfaces & live inspection):** Extended `editor.applyBlueprintStructEdit` and `ue_blueprint_edit` with `add_component`, `remove_component` (child protection + `promote_children`/`reparent_children_to`), `reparent_component` (with cycle detection), `add_interface`, and `remove_interface`; enriched `ue_inspect_asset_live` Blueprint output additively with `ubergraphPages`, `functionGraphs`, `implementedInterfaces`, and `components` (SCS hierarchy). Zero additional top-level MCP tools added.

## 0.10.0 — Live Editor single-track writes, R0–R3 risk tiers, Memory v8, and dual-module plugin (2026-11-22)

See the [0.10.0 release notes](docs/RELEASE_0.10.0_EN.md) ([中文](docs/RELEASE_0.10.0.md)).

- Tolerated shared unique keys during index import. `references_table.stable_id` and `symbols.stable_id` are globally unique, so a redirected or duplicated package (both `/Game/BluePrint/BP_X` and `/Game/BulePrint/BP_X`) aborted the second asset with `UNIQUE constraint failed`; `graphs` is `UNIQUE(asset_id, guid, name)`, so an Anim Blueprint whose State Machine guid is reused by its Transition / Default sub-graphs aborted the whole asset. The first owner keeps the row, a repeated graph key reuses the existing row and attaches later nodes to it, every returned count is the real rowcount, and `graphs.node_count` is written once after the merge. Targeted conflict clauses rather than `OR IGNORE`, so a NOT NULL or foreign-key violation still fails loudly.
- Added `quiesce_database` and called it from `index build`, `index code`, and `index reflection`. Writers enable WAL but the read side rejects any database that still carries a `-wal`/`-shm`/`-journal` sidecar, so a write command left the next `ue_get_*` call failing with `index-not-quiescent`. The command JSON reports a `quiesce` block; a failed quiesce is visible without changing the index command's exit code.
- Added `-Offset` / `-Limit` to `BlueprintContextExport` and `-RegistryOnly` to `AssetCatalogExport`, plus passthrough in `RunExport.ps1` / `RunAssetCatalog.ps1`. Chunked export sorts by object path before slicing, so consecutive chunks neither overlap nor skip an asset; `-RegistryOnly` catalogues a whole tree without loading a single asset and says so in `revision.strategy` (`package-stat-v1`) and `assetReaderStatus` (`not-handled`). Both default to the previous behaviour.
- Stopped a registry-only catalogue from downgrading a detailed index row. `assets.asset_path` is unique, so the revision-less nightly pass used to rewrite a `logic` row as `asset-index` and blank the `assetDetails` a full rebuild had just written. `_should_skip` now keeps the revisioned row (`keep-revisioned-row-over-registry-only`); `--force` still overrides.
- Added in-place Project Memory revision: `update_record` / `confirm_record`. `unverified -> valid` and `conflicted -> valid` were legal transitions with no caller, so a record downgraded by an edit or by conflict detection could only come back by create-plus-supersede, losing its stable id and relations. `update_record` edits content and evidence fields (identity fields stay immutable), always downgrades to `unverified` and records `previousStatus` / `changedFields`; `confirm_record` restores `valid`, is idempotent on `valid`, and refuses `stale` / `superseded`.
- Added `complete_todo` / `reopen_todo` for Active Work. `active_work_todos.completed_at_utc` existed since schema v3 with no writer, so a TODO could never be ticked off. Both are idempotent, distinguish "unknown id" from "another work item owns it", allow a `done` work item and refuse a `cancelled` one.
- Added a document pointer catalog (`ue-agent docs build` / `docs search`, and an optional `docPointers` section in `ue_get_task_context`). Design documents stay out of the SQLite index; the catalog keeps paths, titles and matched headings only, never document bodies, and reads OOXML through a bounded-member budget with the standard library alone. The Section is omitted entirely when no catalog is configured.
- Gave each read-only `UnrealEditor-Cmd` child its own loopback port. Every export / independent-verify subprocess starts a new commandlet process that re-runs the project module set; a project plugin holding a fixed local HTTP port made the child fail to bind and exit 1. `RunAssetCatalog` / `RunExport` / `RunReflectionExport` now pass `-MCPPort=<free port>` by default, `-McpPort <n>` pins it and `-McpPort off` suppresses it, so read-only exports work with the Editor open. Projects without such a plugin ignore the flag.
- Made `index reflection` tolerate a reflected child whose global `symbols.stable_id` the code index already owns in another file. The reimport cleanup only removes this asset's children, so the plain `INSERT` aborted the whole type with `UNIQUE constraint failed` (50 symbols, `valid=false` in a real export). The code index row stays authoritative, the collision is counted as `duplicateSymbols` with a `duplicate-child-symbols:<n>` warning, and the type now imports.
- Stopped `memory validate` from rejecting a code-profile index before it looked at a record. The revision map comes from the whole index, and a code row's path is a project-relative source file, so requiring `/Game/` on every key raised `ValueError` on any index that had a code index. Records' own revision sets stay `/Game/`-only.
- Made the write-tools startup failure actionable. `Missing fixed workflow arguments` now lists the missing flags and prints a runnable example; the Revision Export error names the directory and how to produce one; and the configuration check names the specific file that is wrong instead of "A configured workflow file does not exist."
- Stopped a stale AssetRegistry entry from failing a whole export chunk. `BlueprintContextExport` now drops entries whose package is no longer on disk, after slicing so chunk boundaries stay stable, lists them in `manifest.json` as `staleRegistryAssets` / `staleRegistryCount`, and never counts them as asset failures -- two moved files used to abort an entire nightly chunk. A chunk that is entirely stale still exits 2 with a message saying why. A full export on a healthy project produced the same four assets with `staleRegistryCount: 0`, so the guard does not drop valid assets.
- Documented Fast Resident Verify's actual coverage. It already re-reads the retained live-write record of any operation (material parameters, DataTable rows) when the receipt carries a transactionId, and already keeps the bridge's `live-fast-verify-*` code instead of collapsing it; the tool description and the no-receipt refusal now say which four operations work without one.
- Added `ue-agent memory list` / `confirm` / `resolve`. Conflict detection marks every active record of one subject as `conflicted`, including a replacement created to fix the problem, so closing a conflict used to need hand-written SQL or the MCP session. `list` filters by status without a search query, `confirm` re-asserts one record, and `resolve` retires the sibling records into a chosen survivor and confirms it (`--dry-run` previews which ids would be superseded).
- Taught the structured value model about object references. A Struct/Array/Set/Map value could not express an `FObjectProperty` field at all: a struct containing one was "unsupported", so `set_structured` and the Reader skipped the whole property. Such a field now carries `{referenceType, path}` for Object / Class / SoftObject / SoftClass, mirrored from the live-write reference contract and against the field's own class constraint. The reference must already exist -- the hard kinds are loaded and `IsA`-checked, soft kinds must name an existing package (`/Script/` module classes excepted), and subobject paths, a mismatched `referenceType` or an unknown target are refused. Nothing here creates an object or an Instanced sub-object. The schema reports the four `scalarType`s with a `classPath` constraint.
- Stopped `memory validate` from falsely marking records stale when the index holds a registry-only row with an empty `revision_value`. Previously every unrevisioned non-Blueprint asset (DataTable, Material, etc.) was treated as missing from the index; `invalidate_memory_revisions` now distinguishes assets present in the index without a revision from truly absent assets, leaves their records' status unchanged, and surfaces them via `unrevisionedAssetCount` and `unverifiable` in CLI and MCP responses (while still invalidating any record that also has a genuine mismatch or missing asset).
- Replaced remaining pre-consolidation tool names in `ue_get_capabilities`, server instructions, error suggestions, `nextStep`, and machine-callable `nextActions` / `nextExpansions`. `authorizedSave`, `liveWriteChangeSets`, `projectMemory.workflowEvidenceSourceTools`, `assetState`, `snapshotRefresh`, and workflow next-action hints now point at the registered facades (`ue_save_asset`, `ue_blueprint_edit`, `ue_change_set`, `ue_patch`, `ue_live_write`) with explicit `action` values instead of hidden per-verb names such as `ue_save_authorized_asset` or `ue_get_change_set`.
- Guarded `FMeshNaniteSettings::bPreserveArea` in `MeshAssetReaders.cpp` behind `UE_VERSION_NEWER_THAN_OR_EQUAL(5, 7, 0)` (falling back to `ShapePreservation == ENaniteShapePreservation::PreserveArea` on UE 5.7+ while keeping UE 5.6 behaviour unchanged; UE 5.6 remains the tested baseline).
- **0.10 Architecture Consolidation (Live Editor single-track writes, R0–R3 gates, Memory v8, dual-module C++ plugin):**
  - Converged all asset/Blueprint mutations onto **Live Editor single-track writes** inside atomic `FScopedTransaction`; removed offline disk-patching Commandlets (`AssetPatchCommandlet`, `BlueprintPatchCommandlet`, `RunPatch.*`, `RunRollback.*`), the 5 specialized animation families (Retarget, ScaleFix, Additive, GroundContact, SecondaryMotion + `IKRig` dependency), and obsolete P7–P9 test-only layout channels / `PythonScriptPlugin` dependency. Retained the 3 read-only offline export Commandlets (`AssetCatalogExport`, `BlueprintContextExport`, `ReflectionExport`).
  - Split pure C++ Automation Tests out of `UEAgentKitEditor` into a dedicated `UEAgentKitEditorTests` Editor module while keeping all `UCLASS`/`USTRUCT`/Commandlet fixtures in `UEAgentKitEditor`.
  - Upgraded the security and startup model to **R0–R3 risk tiers** (`ue_get_capabilities.tools[].riskTier`), `policyMode: "directory" | "strict"` with `/Game/..._C` Blueprint DataAsset support, `--mode read|live|dev|ci` + `--allow-root` presets, `ue-agent doctor` read-only diagnostics (including dual-module DLL checks), top-level R3 `ue_save_asset` (decoupled from `SubprocessWorkflow` in default `resident` mode, with post-save failure receipt consumption and recovery details), and write/policy gating on `ue_set_niagara_module_input`. Registered all 6 experimental Blueprint patch/layout/focus tools in `TOOL_REGISTRY` and normalized facade response `tool` fields to always echo the public facade name.
  - Slimmed and upgraded **Project Memory to Schema v8** (lossless v7 → v8 migration with fail-closed v6/v7 start-state verification): removed `memory_mount/`, `memory_vector`, `memory_l0`, `memory_distill`, `memory_injection`, and `memory_preflight`; added bounded real-time SQLite recall (`300ms` deadline / `3200 chars` / `~800 tokens`) in `ue_get_task_context`, purely read-only piggyback `memoryHints` on read tools, business `aliases`, compact `search` cards, batch `get`, `toc`, `Source/...` C++ revision anchors, and `ue-agent memory maintain`.
  - Extended `LiveAssetOverlay` to `DataTable`, `DataAsset`, and `MaterialInstanceConstant` and hooked post-save overlay refresh + targeted incremental Memory revision invalidation (`childUnrealProcessCount == 0`).
  - Reorganized and rewrote public documentation (`README*.md`, `docs/`, `spec/`) and archived historical release notes (`0.4.4`–`0.8.0` and `0.9.0_PREVIEW`) under `docs/releases/`.

## 0.9.0 — Blueprint atomic patch, PIE inspector, Niagara stack, and a bounded tool surface (released 2026-11-19)

0.9.0 promotes the Developer Preview line to a stable release. See the [0.9.0 release notes](docs/releases/RELEASE_0.9.0_EN.md). The `0.9.0.dev1` Developer Preview remains published as its own prerelease.

- **Breaking for MCP clients:** 81 per-verb tool names are gone. Twelve family entry points replace them (below), and sessions now expose a bounded, selected subset of groups instead of every tool.

- Replaced the five standalone Blueprint writers with one atomic cross-writer patch: `createNode`, `connect`, `disconnect`, `setPinDefault`, `createVariable`, `rewirePin`, and `removeNode` run in one Editor transaction with per-operation results, rollback of already-applied work, and Undo/Redo verification. Save remains a separate explicit action.
- Added Action Registry node creation: `createNode` accepts an `actionId` from `ue_search_node_actions` and can create `K2Node_CallFunction` (engine, project, or Blueprint-defined functions) and `K2Node_DynamicCast`. Search reports `canCreate` / `rejectReason`; latent, world-context, variadic, and binding-dependent spawners are refused.
- Added wildcard endpoint connections for `Select` / `PromotableOperator`; the K2 schema derives the type during the write and `resolvedPins` returns the post-connection pins. Special nodes are still not creatable through `createNode`.
- Added live-only write startup: bridge-native writes can run against a live Editor without an index or Revision Export; patch-based writes still require a Revision Export and report the missing evidence explicitly.
- Added a session-scoped live index overlay with on-disk change detection. `ue_get_asset` re-proves an overlay record when the package changed and reports `overlayStale` / `staleCause` instead of returning stale data. `ue_refresh_asset_index_live` refreshes one Blueprint without writing the index or restarting.
- Allowed users and agents to edit the same graph through position batches and edit sessions: a dirty package is accepted, conflicts are checked per named node, and rollback restores only Agent-written nodes the user has not changed.
- Made the `workflow` group default-off behind the MCP `--enable-subprocess-workflow` flag and the project `[UEAgentKit] SubprocessWorkflow=True` setting. With either gate off the group is not registered; every spawn attempt is recorded in a bounded session ledger exposed by `ue_get_subprocess_ledger`.
- Added the read-only PIE runtime inspector as one entry point, `ue_pie(action=...)`: `state`, `worlds`, `list_actors`, `inspect_actor`, `scalars`, `list_properties`, `read_properties`. `list_actors` pages through one exact PIE world with name/class/tag filters; `scalars` / `list_properties` / `read_properties` read any reflected `UPROPERTY` (scalars, structs, paged Array/Map/Set, object references as identity); `objectRef.path` works as the next hop so a chain is walked one explicit call at a time. Unsupported types report `unsupported-type` with a reason instead of a value.
- Added Niagara module stack support: `ue_get_niagara_module_stack` returns modules in real execution order with each input source (Local/Linked/Dynamic), and `ue_set_niagara_module_input` edits Local Float/Int/Bool/Vector/Color values in one transaction with Undo/Redo, no auto-save, and no writes to the shared Module Script asset.
- Removed the standalone pin-default / variable / rewire / node-remove preview, apply, save, and one-click tools plus the graph-edit shell from the MCP surface.
- Collapsed twelve families of per-verb tools into single `action` entry points: `ue_pie`, `ue_datatable`, `ue_memory`, `ue_memory_write`, `ue_patch`, `ue_change_set`, `ue_live_write`, `ue_asset_property`, `ue_set_property`, `ue_animation_scale_fix`, `ue_animation_retarget`, and `ue_blueprint_edit`. Eighty-one names are no longer registered or advertised; arguments, defaults, Plan/Dry Run receipts, and result shapes are unchanged, and a successful call echoes its `action`.
- Added `--tool-profile` (`core` / `read` / `live` / `live-write` / `full`, default `core`) as an upper bound on the tool groups a session exposes, and `--tool-groups` to name groups directly when no preset fits. A profile never enables a group the run flags left off, `ue_get_capabilities` reports `toolProfile` and `toolGroups`, and the advertised list always equals what is registered. The largest surface drops from 137 tools to 74 (≈20.0k → ≈14.6k definition tokens); the default `core` profile exposes 15 (≈3.0k).

## 0.9.0.dev1 — Developer Preview 1 (published 2026-10-30)

DP1 is published as the `v0.9.0-dev1` prerelease. See the [DP1 release notes](docs/releases/RELEASE_0.9.0_PREVIEW_EN.md).

- Added default-off, double-opt-in bounded Blueprint structure tools: GraphEdit with eight allowlisted node types, typed unlinked pin defaults, top-level user-variable creation, single-edge rewire, and isolated allowlisted node removal. Each family uses Preview → exact plan/confirmation → Apply → explicit Save, never auto-saves or compiles, and remains outside the project Write Policy allowlist.
- Added the corresponding Agent-facing focus/preflight helpers, read-only fresh-process reload verification, and end-to-end MCP evidence. These are preview capabilities, not a production default.
- Added Project Memory schema v7 with a CJK-expanded `search_text` projection and external-content FTS5 rebuild, so Han/Kana/Hangul substrings such as `护甲` inside `护甲升级链` are recalled without changing the ASCII search API or ranked order. The v6→v7 migration is transactional, verifies with `quick_check`, fails closed on partial/newer schemas, and preserves v6 backups, embeddings, context snapshots, and linked data.
- Validated the UE 5.6.1 integrated candidate: constrained CallFunction, same-Blueprint Pure Function calls with native-tested int literals, indexless pure-Live MCP, and PIE scalar inspection with native declaring-class provenance. Included in DP1.
- Clarified public documentation so the stable v0.8.0 Write Policy boundary is not presented as covering the experimental tools.

## 0.8.0 — agent workflow, memory, knowledge web, and P4 collaboration

- Completed the resident Writer workflow with bounded multi-operation/multi-asset planning, Fast Verify, Checkpoint Strong Verify, explicit Save, recovery, Semantic Diff, and evidence-gated Trust.
- Added Task Context, relevant-asset discovery, reverse-reference Impact Analysis, Change Sets, Verification Plans, and Trust Verdicts.
- Added the read-only Knowledge Web for navigating project assets, references, symbols, Memory, and verification evidence.
- Completed required Project Memory capabilities through deterministic L0 capture, L1 distillation, FTS5 plus optional Vector/RRF hybrid recall, and persisted L2/L3 context injection.
- Added opt-in P4 support for status/mapping/locks/revisions, exact-file checkout, strict safe sync, pending changelist preparation, exact-file reopen, bounded text resolve, and durable audit receipts.
- Preserved the source-control safety boundary: Agent-side P4 Submit, Revert, and P4-managed Delete remain unavailable; `.uasset/.umap` are not automatically content-resolved.
- Sanitized public P4 capability evidence and normalized Windows launcher line endings so a fresh clone no longer depends on private environment metadata or local Git attributes.
- Removed internal planning/handoff material from the public release tree and refocused README/status/roadmap/release documentation on product users.

## 0.7.0 — realtime editor and layered memory foundation

- Refactored Live Editor Write into a registry-driven architecture intended to scale beyond the current 12 Operations: generic JSON `target` requests, central asset requirements, separate Property/Material/DataTable domain executors, and a shared Transaction/Evidence layer replace the former monolithic hard-coded dispatcher while retaining legacy flattened Target fields for compatibility.
- Added metadata-driven Python Live Write dispatch and independent verification through `OperationSpec`, eliminating the duplicate 12-operation whitelist and per-kind Target branching.
- Added a fixed-work-root Live Apply Journal with strict startup recovery, exact `liveApplyReceipt` verification, truthful `journalPersisted` reporting, and automatic closeout after Undo/Discard or successful independent Verify.
- Added Fast and Full Live Write regression suites and explicit status version semantics: published protocol/package version 0.7.0 and release line 0.7.0.

- Documented the adopted layered Project Memory architecture: arbitrary-depth Knowledge Tree, separate Active Work/TODO, five-level progressive disclosure, server-enforced token budgets, MCP-primary/thin-Skill usage, and one-local-MCP-per-developer plus shared knowledge-service collaboration.

- Added current project-status and roadmap documents covering implemented reads/writes, explicit gaps, Live Editor Write priorities, Context/Analysis, and collaboration direction.

- Added the first Policy/Revision-gated Live Editor Write path: `ue_apply_asset_property_live` applies one existing `setAssetProperty` Plan to an already open, clean non-Blueprint asset inside the running Editor, records an Undo transaction, marks the package Dirty, and never saves automatically.
- Added a real UE5.6 live-write regression that keeps ordinary `UnrealEditor.exe` running, rejects an invalid confirmation, changes the in-memory scalar value, reports Dirty/Undo evidence, and proves both the `.uasset` SHA-256 and immutable SQLite index remain unchanged.
- Extended the same `ue_apply_asset_property_live` Tool to Data Asset reference properties: `setAssetReferenceProperty` Plans now apply Object, Class, SoftObject, and SoftClass top-level references (including JSON null clears) to already open, clean Data Assets inside the running Editor, with the same Undo/Dirty/no-save behavior, an explicit Bridge Operation, and full failure restore. This capability is included in 0.7.0 and retains the same no-auto-save, Policy, Revision, Undo, and failure-restoration boundaries.
- Added a declarative reference live-write fixture plan (`reference_live_write_plan.json`), a real UE5.6 reference live-write regression harness (`TestMcpLiveReferenceWrite`), and Python contract coverage proving the Bridge receives the explicit Operation and passes reference JSON values through unchanged.
- Extended the same Tool to Data Asset structured properties: `setAssetStructuredProperty` Plans now apply top-level Struct, Array, Set, and Map values to already open, clean Data Assets inside the running Editor. The Bridge reuses the existing StructuredPropertyJson GetKind/BuildSchema/ExportValue/ImportValue/CanonicalJson/JsonEqual/BuildDiff path (no second serialization layer), snapshots the property, imports, read-backs, and verifies the value, then records Undo, marks Dirty, and reports `structuredKind`/`structuredSchema`/`diff`/`diffTruncated`; failures restore the value and the prior Dirty state and cancel the Transaction, and a no-op apply creates neither Dirty nor Undo. Fixed arrays (ArrayDim != 1), nested property paths, and non-structured properties are rejected during Plan validation or at the Bridge.
- Added a declarative structured live-write fixture plan (`structured_live_write_plan.json`), a real UE5.6 structured live-write regression harness (`TestMcpLiveStructuredWrite`) covering Plan rejections, confirmation rejection, no-op behavior, Struct/Array/Set/Map success cases, and a Dirty-package Bridge rejection while proving disk `.uasset` SHA-256, SQLite, and Revision Export hashes all remain unchanged, plus Python unit and executable smoke-contract coverage.
- Fixed the structured live-write no-op path to restore the deep-copied property snapshot (`Backup.Restore`) before restoring the prior Package Dirty state and cancelling the Transaction, so a no-op apply is strictly side-effect free even when Array/Set/Map container instances were rebuilt by `ImportValue`; added real UE5.6 no-op coverage for Struct, Array, Set, and Map values with `ue_inspect_asset_live` package-clean re-check and `.uasset`/SQLite/Revision hash invariance.
- Fixed an intermittent consecutive-run startup race where a previous UnrealEditor/MCP child-process teardown could leave the next MCP stdio server failing before session initialization (`McpError: Connection closed`): harnesses now confirm the Editor process has fully exited before removing the Session Descriptor, and the MCP client retries only startup-phase failures that occur before an MCP session was established (never once Tool/Plan/Apply/assertion execution began).
- Added a unified consecutive-run regression entry `TestMcpLiveWriteRegression` that runs the Scalar, Reference, and Structured live-write harnesses in order, checks each sub-test's real exit code, and preserves the failing sub-test's Output/Backups and log summary.

## 0.6.0 — revision-aware project memory

- Hardened release packaging to remove UAT `Intermediate`, `Saved`, `DerivedDataCache`, and `HostProject` directories and reject unexpected or incomplete plugin package contents before ZIP creation.
- Added a real UE5.6 Workflow-to-Memory regression that persists verified Commit and rollback Task Records, invalidates the superseded Commit Revision after rollback, verifies the Memory audit digest, restores the package SHA-256, and leaves the immutable index unchanged.
- Added a verified Workflow-to-Memory evidence handoff: `ue_verify_asset` now returns exact `ue_memory_record_task` arguments derived from the Patch digest, Backup Manifest, independent validation report, and final Revision.
- Added the same evidence handoff for verified rollback Commit results, producing `outcome=rolledBack` with the restored Revision and rollback validation report IDs.
- Added fixed-project Memory CLI status/search/get/validate commands and portable audit export with verified record digests and a stable snapshot SHA-256.
- Fixed the Windows CLI JSON transport to emit UTF-8 on redirected stdout/stderr, including non-ASCII Project Keys.
- Added evidence-bound Task Records that require a final outcome, Patch, Backup Manifest, Validation Evidence, and stable Revision Set.
- Added Project Memory Schema v2 with evidence-bound SHA-256 digests, v1 backfill, and read-time tamper detection for semantic content, Revision Sets, and Artifact bindings.
- Added the first Revision-aware Project Memory storage layer with an independent SQLite/FTS5 schema, six record types, source/status provenance, Scope/Revision/Artifact bindings, conflict coexistence, explicit supersede links, and automatic Revision-to-stale invalidation.
- Added a fixed-project Memory Service with FTS and Scope filtering, project-isolated reads/writes, status statistics, and direct validation against the current SQLite asset revisions.
- Added six opt-in fixed-project MCP Memory tools for search, exact read, user-confirmed rules, observed/inferred findings, explicit supersede, and Revision validation without exposing database or project path arguments.

## 0.5.5 — daily-development consolidation

- Added a portable release validator, Python 3.11/3.12 GitHub Actions matrix, package-build gate, and uploaded Python distribution artifact.
- Routed UAT BuildPlugin through the same resolved AutoSDK/MSVC toolchain used by the validated Direct Build path.
- Placed the Python wheel at the release root so manifest and SHA-256 entries resolve directly from the published directory.
- Added single-asset atomic transactions containing 1–32 compatible operations, with complete pre-validation, duplicate-target rejection, one backup, one Blueprint compile/save, process-discard Dry Run semantics, and whole-package rollback.
- Extended backup manifests with ordered per-operation targets, before/after values, and exact authorization-key evidence while preserving schema 1.0 compatibility for existing single-operation manifests.
- Preserved multi-field DataTable authorization evidence for single-operation row-field and row-add manifests.
- Added a real UE5.6 Data Asset and Blueprint transaction regression covering Dry Run, Commit, one backup, independent reload, manifest verification, whole-transaction rollback, and exact final Revision recovery.
- Added project/session/time-bound `validationEvidence` to Data Validation and exact Automation Test results.
- Added deterministically ordered Asset Revision Sets with before/after Package SHA-256, Dirty-state provenance, stability checks, and explicit complete/partial coverage.
- Marked asset-unspecified Automation evidence as `not-applicable` instead of inventing revisions, while recording isolated child-process provenance.
- Unified Scalar, Vector, Texture, and Static Switch Material Instance reports under a native-JSON `materialParameter` state/diff contract, including Override, source, Expression GUID, rollback metadata, and full-state rollback gates.
- Upgraded the Material Instance reader to version 2 with `override` and `expressionGuid` metadata for Scalar, Vector, Texture, and Static Switch overrides.
- Added a reproducible real UE5.6 four-parameter Dry Run/Commit/independent-export/rollback regression using declarative duplicate fixtures and exact final Revision recovery.
- Added the authenticated localhost Live Editor Bridge, live state/log/diagnostic/inspection tools, Blueprint Graph selection, bounded Daily Actions, exact-name Automation Tests, and Policy/Revision/session-bound authorized one-asset saves.
- Added immutable single-asset index refresh, paired Revision Export/SQLite generations, four-source asset state, and frozen workflow-session semantics.
- Centralized Tool Registry ownership and split MCP and Editor Bridge handlers by responsibility.
- Added atomic `setDataTableRowFields`, controlled DataTable row add/remove/rename, full-table restoration, and exact Searchable Name reference-impact gates at both Plan and UE execution time.
- Added `setAssetReferenceProperty` for Object/Class and Soft Object/Class Data Asset properties with exact reference authorization and `null` clearing.
- Added `setAssetStructuredProperty` for top-level Struct, Array, Set, and Map Data Asset properties with recursive schema, Canonical ordering, deep restoration, and structured diffs.
- Expanded high-level safe-write entry points to 12 and registered Patch Operations to 16.
- Current server modes are Offline 5, Live 23, Workflow 25, and Combined 43 tools.
- Current regression baseline is Ruff plus 202 Python tests, 16 example Patch schemas, three schema meta-validations, UE5.6 Direct Build and UAT BuildPlugin packaging, and real Blueprint/Data Asset/Material/DataTable Dry Run, Commit, independent reload, transaction, and rollback chains.

## 0.5.1 — MCP usability, freshness, and diagnostics

- Added a multi-client compatibility matrix covering the official Python MCP SDK, raw newline-delimited JSON-RPC stdio, Claude Code Tool Schema requirements, and standard structured-content/text-fallback response contracts.
- Added six high-level MCP safe-change tools for Blueprint defaults, component properties, pin defaults, generic asset properties, Material Instance parameters, and DataTable cells.
- Added `Plan` and `DryRun` high-level modes while keeping Commit exclusively behind the existing one-time receipt and exact-confirmation workflow.
- Added separate `policy-rejected`, `revision-conflict`, `dirty-package`, `ue-process-crashed`, `workflow-report-missing`, and `workflow-report-invalid` diagnostics.
- Added redacted `diagnosticId`, `reportId`, stage, exit-code, and process-output tails without exposing local report paths.
- Added three-source freshness comparison across immutable SQLite, Revision Export Canonical data, and current project package SHA-256.
- Required `fresh` target state before creating a Patch Plan, with separate `index-stale` and `index-freshness-unavailable` errors.
- Marked SQLite and Revision Export snapshots stale after Commit, preserved stale through independent verification, and cleared it only after exact verified rollback.
- Added bounded project freshness summaries to `ue_get_project_status` without exposing local package or snapshot paths.
- Documented the staged single-asset refresh and new-session immutable snapshot reload design.
- Added `ue_get_capabilities` for active Tool, Operation, limit, response-contract, and safety discovery.
- Added `ue_get_project_status` for fixed project, Engine, immutable index, workflow, freshness, and Live Editor state.
- Standardized MCP errors with `code`, `message`, `retryable`, `details`, and `suggestedAction` while retaining `type` for compatibility.
- Added index build metadata to the read-only status contract and fixed the Python package version reported by MCP.
- Extended unit, stdio, and real UE5.6 workflow coverage for the new protocol contract.
- Added opaque session-local continuation tokens bound to one Tool and immutable SQLite snapshot while retaining offset compatibility.
- Added accurate `limit + 1` pagination, Path Prefix filters, and bounded output Token Budgets with explicit truncation reasons.
- Added selective `ue_get_asset` sections with independent Symbol, Reference, Graph, and Node continuations.
- Added outgoing, incoming, and bidirectional reference queries with bounded depth 1-3 and project-only filtering.
- Added stable validation for Unreal paths, Symbol IDs, Graph GUIDs, Node GUIDs, and invalid continuation tokens.

## 0.5.0 — Fixed-project MCP workflow

- Added `ue_plan_patch`, `ue_dry_run_patch`, `ue_apply_patch`, `ue_verify_asset`, and `ue_rollback_patch` to the existing three read-only query tools.
- Added fixed server configuration for Database, Engine, Project, Policy, Revision Export, work root, and backup root; tool calls cannot replace these paths.
- Added digest locking for stored plans and Policy files.
- Added one-time dry-run receipts and exact confirmation phrases for both Commit and rollback Commit.
- Added independent Unreal reload verification after Commit and rollback.
- Added real MCP client integration coverage with final package SHA-256 restoration and unchanged immutable SQLite index files.
- Preserved the default three-tool read-only server mode.

## 0.4.4 — Safe write regression hardening

Release baseline: `daea768`

- Added reproducible Dirty Package rejection before property mutation.
- Added real package-sidecar rejection using a temporary `.uexp` fixture.
- Added save-failure injection after backup creation and verified disk protection, raw backup availability, and absence of a success manifest.
- Expanded the scalar rejection matrix from six to nine zero-write failure paths.
- Verified 11/11 scalar dry runs, 11/11 commits, nine expected failures, independent reloads, and final fixture reset.

## 0.4.3 — Complete scalar regression

- Added a native scalar Data Asset fixture.
- Covered Bool, Byte, Int32, Int64, Float, Double, String, Name, Text, `FEnumProperty`, and enum-backed Byte properties.
- Added sequential commit, backup manifest, independent reload, and reset verification.

## 0.4.2 — Reproducible write fixtures

- Added declarative Write Fixture Plans.
- Added safe Create/Reset behavior, source-class checks, target-root restrictions, plan revision locking, and independent UE reload verification.

## 0.4.1 — Auditable rollback

- Added automatic backup manifests after successful commits.
- Added validation-only rollback dry runs and explicit atomic restore.
- Added pre-rollback safety copies, revision conflict checks, receipts, and independent UE verification.

## 0.4.0 — Common non-Blueprint writes

- Added safe DataTable cell writes.
- Added Material Instance Global Scalar, Vector, Texture, and Static Switch parameter writes.
- Added generic scalar asset-property writes with policy, revision, backup, and dry-run protections.

## 0.3.x — Blueprint patch baseline

- Added policy-gated Blueprint patch validation and execution.
- Added variable defaults, component properties, pin defaults, and Blueprint descriptions.
- Expanded coverage to normal, Widget, Anim, Actor Component, Function Library, Macro Library, Interface, and Control Rig Blueprints.

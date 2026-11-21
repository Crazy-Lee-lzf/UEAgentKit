# Project Memory v8 Architecture

> **TL;DR**
> 1. **Lean SQLite real-time recall**: Project Memory **Schema v8** drops offline vector embeddings, L0 distillation, and external mount packs in favor of **bounded real-time SQLite recall (300ms / 3200 chars / ~800 tokens)**.
> 2. **Memory delivered where agents look**: `ue_get_task_context` pulls live relevant rules; `ue_get_asset`, `ue_inspect_asset_live`, `ue_get_blueprint_graph_context`, and `ue_get_compile_errors` passively piggyback `memoryHints`; and `ue_search` surfaces `memoryAliasHints`.
> 3. **Self-invalidating facts**: Records bind to `/Game/...` SHA-256 asset revisions and `Source/...` C++ fingerprints; explicit `ue_save_asset` or `ue-agent memory validate` automatically marks affected records `stale`.

[中文架构说明](MEMORY_ARCHITECTURE.md) · [CLI & Knowledge UI](BUILD_AND_RUN.md) · [Memory Spec](../spec/PROJECT_MEMORY.md)

---

## 1. Consolidation Summary (v7 -> v8)

Previous subsystems (`memory_mount`, embedding/vector backfill, `memory_l0`, `memory_distill`, `memory_injection`, and `memory_preflight`) have been removed. Schema **v8** applies a **lossless upgrade**: legacy tables remain in existing SQLite files untouched so upgrades never lose history.

Design goal: **Every durable project rule stays grounded in UE asset/code revisions, stays within strict output budgets, and surfaces without separate search ceremonies.**

---

## 2. Core Model & Anchors

| Dimension | Specification |
|---|---|
| **6 Record Types** | `projectRule`, `knownIssue`, `decisionRecord`, `projectFact`, `taskRecord`, `runtimeEvidence` |
| **3 Source Kinds** | `user-confirmed`, `tool-observed`, `model-inferred` |
| **5 Lifecycle Statuses** | `valid`, `stale`, `conflicted`, `superseded`, `unverified` |
| **Dual Revision Anchors** | Unreal `/Game/...` asset SHA-256 revisions + `Source/...` C++ file fingerprints |
| **Business Aliases (v8)** | `memory_aliases` maps domain/team terminology to canonical prefixes or `/Game/...` / `Source/...` roots |

---

## 3. Three Retrieval Channels

```text
  During Agent Execution:
   ├── 1. Task Startup: ue_get_task_context(query, asset_paths)
   │      └─ Bounded real-time recall: <= 300ms, <= 3200 chars (~800 tokens)
   │
   ├── 2. Passive Piggyback on Reads (zero extra tool calls):
   │      ├─ ue_get_asset / ue_inspect_asset_live              ──> memoryHints
   │      ├─ ue_get_blueprint_graph_context / compile_errors   ──> memoryHints
   │      └─ ue_search                                         ──> memoryAliasHints
   │
   └── 3. Explicit Drill-Down: ue_memory
          ├─ action="toc"      Directory overview (<= 2000 chars)
          ├─ action="search"   Compact cards by default (limit=8, max_chars=4000, include_history=False)
          ├─ action="get"      Single record_id or batched record_ids (max 8)
          └─ action="aliases"  Inspect registered domain-to-asset aliases
```

---

## 4. Write Hygiene, Telemetry & Maintenance

1. **Write Hygiene**: `ue_memory_write` warns when body length exceeds **1500 chars** (`lengthWarning`) and returns up to **3 `similarExistingRecords`** so agents update or supersede rather than duplicate facts.
2. **Telemetry & Soft Archival (v8)**:Tracks `hit_count`, `last_used_at_utc`, and `archived_at_utc` (no physical `DELETE`; archived ephemeral records stay auditable).
3. **Post-Save Targeted Invalidation**: After `ue_save_asset` writes a package, the post-save hook invalidates matching records and reports `memoryInvalidatedRecordIds`.
4. **Maintenance CLI**:
   ```powershell
   # Dry-run archival candidates & health counters
   .venv\Scripts\python.exe scripts\ue-agent.py memory maintain --dry-run

   # Archive old taskRecord/runtimeEvidence (>30d) + validate against static index
   .venv\Scripts\python.exe scripts\ue-agent.py memory maintain --index-database .data\ue_agent_kit.sqlite3 --archive-task-days 30
   ```
   Reports `countsByStatus`, `conflictedIds`, `staleIds`, `orphanFactCount`, `longRecordCount`, `zeroHitRecordCount`, `aliasCount`, `archivedCount`, and `newlyArchivedCount`.

---

## 5. Local Knowledge Web UI (Human Review)

Read-only browser viewer bound strictly to loopback `127.0.0.1`:

```powershell
.venv\Scripts\python.exe scripts\ue-agent.py knowledge-view `
  --database .data\ue_agent_kit.sqlite3 `
  --memory-database .data\ue_agent_memory.sqlite3 `
  --port 8765
```

Exposes `/api/aliases` (`q` / `query` filtering) alongside health summary counters (`archivedCount`, `zeroHitCount`, alias counts).

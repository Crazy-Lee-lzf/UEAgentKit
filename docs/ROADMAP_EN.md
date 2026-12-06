# UE Agent Kit Roadmap

> **TL;DR**: UE Agent Kit has completed its **Live Editor single-track write + R0–R3 risk tiers + Project Memory v8** consolidation and landed **Blueprint Structural Editing (B1–B4)**, **World Partition / Level / HLOD workflows (P0+P1)**, and **dual-engine UE 5.6.1 / 5.7.4 verification** on `0.11.0-preview`. Next up: Phase P2/P3 declarative test-scene & runtime streaming/benchmark workflows and the `0.11.0` release cut.

Current version: **0.10.0** (`pyproject.toml` and `Plugin/UEAgentKit/UEAgentKit.uplugin` aligned; see [0.10.0 Release Notes](RELEASE_0.10.0_EN.md)).

[中文路线图](ROADMAP.md) · [Project Status](PROJECT_STATUS_EN.md) · [Docs Map](README.md)

---

## Architectural Spine: Three Orthogonal Fact Sources

| Layer | Source of Truth | Latency & Freshness Profile | Capabilities |
|---|---|---|---|
| **Hot (Live Editor)** | Running Unreal Editor memory over localhost TCP Bridge | Millisecond-level, includes unsaved edits & focus | Selection, compile errors, `LiveAssetOverlay`, read-only PIE, Undo-safe `FScopedTransaction` edits |
| **Warm (Memory v8)** | Project-bound SQLite Memory | Bounded real-time recall (300ms / 3200-char cap) | Rules, known issues, business aliases, read-only piggyback `memoryHints`, post-save targeted invalidation |
| **Cold (Static Index)** | Read-only SQLite FTS5 + offline exporters | Whole-project dependency & C++ symbol graph | `ue_search`, `ue_analyze_change_impact`, semantic diff, verification plans, trust verdicts |

---

## Evolution Phases

| Phase | Status | Key Deliverables |
|---|---|---|
| **0.4–0.9.0 Baseline** | Released | Read-only asset/C++/reflection indexing, Live Editor Bridge, read-only PIE, DataTable/Material/Niagara writes, advisory P4, experimental atomic Blueprint patch |
| **0.10.0 Consolidation** | Current Release | Removed offline write Commandlets and specialized animation families; split plugin into `UEAgentKitEditor` + `UEAgentKitEditorTests`; consolidated MCP surface to 67 exposed tools / 10 facades; R0–R3 risk tiers & `--mode dev/read/live/ci`; `policyMode: "directory"`; Project Memory v8 real-time recall & multi-asset `LiveAssetOverlay`; `ue-agent doctor` |
| **0.11 Blueprint Structural & World/HLOD (Preview)** | Preview (`0.11.0-preview`) | **Blueprint structural editing Phases B1–B4** (continuous multi-turn dirty-package patching, high-frequency K2 nodes/events/full variable types & containers, functions & local variables, Actor SCS component tree & Blueprint interfaces behind `[UEAgentKit] BlueprintStructuralEdit=True`) and **World Partition / Level / HLOD Phases P0+P1** (`ue_world`, `ue_world_edit`, `analyze_hlod`, standalone Commandlet runner `scripts/hlod_build.py` behind `[UEAgentKit] WorldStructuralEdit=True`) are implemented and verified across **both UE 5.6.1 and UE 5.7.4 builds/Automation Tests plus real UE 5.7.4 WP/multi-tier HLOD/PIE streaming runs**; next: Phase P2/P3 (declarative test scenes & runtime streaming/benchmark capture) and `0.11.0` release cut |

---

## Permanent Safety Boundaries (Non-Goals)

1. **Read-only by default**: writes, saves, and experimental graph edits require explicit startup opt-ins.
2. **No arbitrary escape hatches**: never expose arbitrary UObject reflection invocation, Python, shell, or UE console execution.
3. **Authorized `/Game/` scope only**: reject `/Engine` and read-only plugin content; keep in-memory mutations inside atomic `FScopedTransaction` blocks with Undo.
4. **Never auto-Save All**: Package saves stay explicit, single-asset/checkpointed actions with backup recovery points.
5. **Human ownership of final VCS state**: P4 `submit`, `revert`, `delete`, and binary `.uasset`/`.umap` conflict resolution remain human-only actions.

# UE Agent Kit Roadmap

> **TL;DR**: UE Agent Kit has completed its consolidation from heavy offline patching commandlets into a **Live Editor single-track write architecture + R0–R3 risk tiers + real-time Project Memory v8**. The next focus is real-Editor closed-loop verification (including first real UE 5.7 testing), not adding disconnected meta-tools.

Current version: **0.9.0** (`pyproject.toml` and `Plugin/UEAgentKit/UEAgentKit.uplugin` remain at `0.9.0`; the current tree integrates the 0.10 consolidation architecture ahead of the next release decision).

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
| **0.10 Consolidation (Current Tree)** | Landed in source | Removed offline write Commandlets and specialized animation families; split plugin into `UEAgentKitEditor` + `UEAgentKitEditorTests`; consolidated MCP surface to 67 exposed tools / 10 facades; R0–R3 risk tiers & `--mode dev/read/live/ci`; `policyMode: "directory"`; Project Memory v8 real-time recall & multi-asset `LiveAssetOverlay`; `ue-agent doctor` |
| **Next Validation & Polish** | Planned | **Full UE 5.6 live-Editor acceptance re-verification + UE 5.7 real-Editor testing**; targeted daily-dev workflow ergonomics driven by real development bottlenecks; formal version bump only upon release decision |

---

## Permanent Safety Boundaries (Non-Goals)

1. **Read-only by default**: writes, saves, and experimental graph edits require explicit startup opt-ins.
2. **No arbitrary escape hatches**: never expose arbitrary UObject reflection invocation, Python, shell, or UE console execution.
3. **Authorized `/Game/` scope only**: reject `/Engine` and read-only plugin content; keep in-memory mutations inside atomic `FScopedTransaction` blocks with Undo.
4. **Never auto-Save All**: Package saves stay explicit, single-asset/checkpointed actions with backup recovery points.
5. **Human ownership of final VCS state**: P4 `submit`, `revert`, `delete`, and binary `.uasset`/`.umap` conflict resolution remain human-only actions.

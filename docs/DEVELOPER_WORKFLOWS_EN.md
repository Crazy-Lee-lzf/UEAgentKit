# Developer Daily Workflows

> **TL;DR**
> 1. **Standard mutation loop**: inspect context (`ue_get_task_context` / `ue_get_asset`) -> Plan (`ue_set_property` / `ue_datatable` / `ue_asset_property`) -> live atomic Apply -> compile/validate -> explicit `ue_save_asset`.
> 2. **Coordinated multi-asset edits**: group receipts under `ue_change_set` with `save_checkpoint` / `verify_checkpoint`, backed by per-call Undo and full-batch rollback.
> 3. **C++, PIE & Perforce boundaries**: static index links C++ symbols to Blueprint consumers, PIE stays strictly read-only diagnostics, and P4 submit/revert/binary resolve stay human-owned.

[中文工作流](DEVELOPER_WORKFLOWS.md) · [MCP Tool Catalog](TOOL_CATALOG.md) · [Agent Quickstart](AGENT_QUICKSTART_EN.md)

---

## 1. Blueprint Variable / Component / Pin Default Edits

```text
  ue_get_asset / ue_inspect_asset_live      (read state + LiveOverlay + memoryHints)
       │
  ue_set_property(action="blueprint_default" | "component_property" | "pin_default")
       │                                    (produces policy-checked plan + confirmation)
  ue_asset_property(action="apply", plan_id=..., confirmation=...)
       │                                    (atomic FScopedTransaction, never auto-saved)
  ue_compile_blueprint + ue_validate_asset  (compile + asset validation)
       │
  ue_save_asset(asset_path=..., mode="Preview" -> "Commit")
                                            (backup point + resident verify + Overlay/Memory refresh)
```

- Undo or discard any un-saved live transaction via `ue_asset_property(action="undo" | "discard")` (or `Ctrl+Z` inside Unreal Editor).
- When editing several properties across Blueprints, prefer `ue_live_write(action="plan_batch")` + `apply_batch` for single-batch rollback guarantees.

---

## 2. DataTable Row & Cell Mutations

Use `ue_datatable` for all five DataTable operations, then apply via `ue_asset_property` / `ue_live_write` and save with `ue_save_asset`:

| Task | `ue_datatable` `action` | Key Parameters |
|---|---|---|
| Edit one cell | `set_cell` | `asset_path`, `row_name`, `column_name`, `value` |
| Edit multiple columns in one row | `set_row_fields` | `asset_path`, `row_name`, `fields` |
| Add a row | `add_row` | `asset_path`, `row_name`, `fields` |
| Remove a row | `remove_row` | `asset_path`, `row_name` |
| Rename a row | `rename_row` | `asset_path`, `row_name`, `new_row_name` |

> `LiveAssetOverlay` serves live unsaved `DataTable` edits immediately through `ue_get_asset` and `ue_inspect_asset_live`.

---

## 3. DataAssets (`/Game/..._C`), Material Instances & Niagara

- **Material Instance parameters**: `ue_set_property(action="material_parameter")` (`scalar` / `vector` / `texture` / `staticSwitch`) -> `ue_asset_property(action="apply")` -> `ue_save_asset`.
- **DataAssets & Blueprint DataAsset subclasses (`/Game/..._C`)**:
  - Scalars: `ue_asset_property(action="set")`
  - Object/Class/Soft references: `ue_asset_property(action="set_reference")` (checked against `allowedReferenceRoots` / `allowedReferenceClasses`, including `/Game/..._C`)
  - Struct / Array / Set / Map: `ue_asset_property(action="set_structured")`
- **Niagara modules**: inspect via `ue_get_niagara_module_stack`, modify inputs with `ue_set_niagara_module_input` (R1 transaction), and explicitly save via `ue_save_asset`.

---

## 4. C++ Code Knowledge & Impact Analysis

1. Refresh code symbols after C++ edits: `scripts\RunCodeKnowledge.cmd -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject"` (pass `-CodeOnly` for source-only refresh).
2. Before altering base C++ headers or Blueprint interfaces, call `ue_analyze_change_impact` to traverse reverse references (`inherits`, `include`, `implements`) and gather recommended validation targets.
3. Anchor durable architectural decisions to `Source/...` paths in Project Memory so source changes highlight outdated records.

---

## 5. Read-Only PIE Diagnostics

While PIE runs in Unreal Editor, `ue_pie` exposes read-only runtime telemetry (never starting/stopping PIE or mutating runtime state):

| Step | `ue_pie` `action` | Purpose |
|---|---|---|
| World topology | `state` / `worlds` | Distinguish Server and Client PIE world contexts |
| Actor discovery | `list_actors` / `inspect_actor` | Transform, NetRole, and owned component tree |
| Scalar telemetry | `scalars` / `list_properties` / `read_properties` | Read bounded scalar fields with reflected declaring class provenance |

Pair with `ue_get_output_log` to capture errors and log persistent findings via `ue_memory_write`.

---

## 6. Perforce (P4) Collaboration Boundaries

With `--enable-source-control`, responsibilities stay strictly split:
- **Agent-assisted**: read-only `ue_source_control_status` / `changelists` / `resolve_status` (R0); `ue_source_control_prepare_write` / `prepare_changelist` / bounded text `resolve_text` (R3).
- **Human-only forever**: `p4 submit`, `p4 revert`, `p4 delete`, and binary `.uasset`/`.umap` conflict resolution.

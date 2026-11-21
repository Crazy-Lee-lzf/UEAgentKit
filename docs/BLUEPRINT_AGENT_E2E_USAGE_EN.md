# Blueprint End-to-End Writes & Graph Editing

> **TL;DR**
> 1. **Standard property & pin edits**: Variable defaults, component properties, and pin defaults use `ue_set_property` + `ue_asset_property` (or `ue_live_write` batching) + explicit `ue_save_asset`—available in normal write setups (`--mode dev`).
> 2. **Experimental node/wire & layout mutations**: GraphPatch (`createNode`, `connect`, `disconnect`, `rewirePin`, `removeNode`) and Layout Apply/Save are **default off** and require **both MCP server flags and `[UEAgentKit]` project INI flags**.
> 3. **Atomic transactions**: Every mutation executes inside one Unreal `FScopedTransaction`. Any failure in a multi-operation Blueprint patch rolls the entire patch back (`writeOccurred=false`) and **never auto-saves**.

[中文指南](BLUEPRINT_AGENT_E2E_USAGE.md) · [MCP Tool Catalog](TOOL_CATALOG.md) · [Project Config](PROJECT_LEVEL_CONFIG.md)

---

## 1. Standard Blueprint Property Loop

1. **Inspect**: `ue_get_asset` / `ue_get_blueprint_graph_context` / `ue_get_focused_blueprint_graph_context`.
2. **Plan**: `ue_set_property(action="blueprint_default" | "component_property" | "pin_default")` or `ue_live_write(action="plan_batch")`.
3. **Apply in memory**: `ue_asset_property(action="apply", ...)` or `ue_live_write(action="apply_batch", ...)` (Undo-safe; never saves `.uasset`).
4. **Compile & validate**: `ue_compile_blueprint` -> `ue_get_compile_errors` -> `ue_validate_asset`.
5. **Explicit Save**: `ue_save_asset(asset_path=..., mode="Preview")` -> copy exact confirmation -> `ue_save_asset(..., mode="Commit", verification_mode="resident")`.

---

## 2. Experimental GraphPatch & Layout Apply (Dual Opt-In)

### Opt-In Gates (`Config/DefaultEngine.ini` `[UEAgentKit]` + Server CLI)

| Capability | MCP Server Flag | Project INI Setting |
|---|---|---|
| Atomic Blueprint Patch | `--enable-experimental-graphpatch-edit` | `ExperimentalGraphPatchEdit=True` |
| General Action Registry node spawn | `--enable-experimental-node-spawn` (add-on) | `ExperimentalNodeSpawn=True` |
| Graph Layout Apply/Save | `--enable-experimental-graph-layout-apply` | `ExperimentalGraphLayoutApply=True` |

Verify availability first via `ue_get_capabilities` (`experimentalAtomicPatch.available` / `experimentalGraphLayoutApply.available`).

### Supported Atomic Patch Operations (Max `16` per patch)

- `setPinDefault`, `createVariable`, `createNode` (primitives, plus `actionId` from `ue_search_node_actions` when `ExperimentalNodeSpawn` is enabled), `connect`, `disconnect`, `rewirePin`, `removeNode`.

### Execution Flow

```text
  1. ue_focus_blueprint_graph / focus graph tab in Editor
  2. ue_preview_blueprint_patch_experimental   [R0: binds live fingerprints -> planId + confirmation]
  3. ue_apply_blueprint_patch_experimental     [R2: single FScopedTransaction, full rollback on failure]
  4. ue_compile_blueprint + ue_validate_asset
  5. ue_save_blueprint_patch_experimental      [R3: explicit save with post-apply fingerprint check]
```

Example read-only preview payload (`ue_preview_blueprint_patch_experimental`):

```json
{
  "tool": "ue_preview_blueprint_patch_experimental",
  "arguments": {
    "asset_path": "/Game/Blueprints/BP_ExampleActor.BP_ExampleActor",
    "graph_guid": "<GRAPH_GUID>",
    "operations": [
      {
        "opId": "create-branch",
        "kind": "createNode",
        "tempId": "n_branch",
        "nodeType": "branch",
        "x": 320,
        "y": 0
      }
    ]
  }
}
```

For layout projection and Apply/Save details, see [`spec/graph-contracts/EXPERIMENTAL_MCP_APPLY.md`](../spec/graph-contracts/EXPERIMENTAL_MCP_APPLY.md).

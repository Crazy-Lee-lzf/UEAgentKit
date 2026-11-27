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

## 2. Blueprint Structural Editing (GraphPatch, Functions, SCS Components & Interfaces)

### Unified Opt-In Gates (`Config/DefaultEngine.ini` `[UEAgentKit]` + Server CLI)

| Capability | MCP Server Flag | Project INI Setting |
|---|---|---|
| Blueprint structural editing (GraphPatch + Action Registry node spawn + Functions/SCS/Interfaces) | Enabled by default in `--mode dev`, or explicit `--enable-experimental-graphpatch-edit --enable-experimental-node-spawn` | **`BlueprintStructuralEdit=True`** (backward-compatible with legacy `ExperimentalGraphPatchEdit=True` / `ExperimentalNodeSpawn=True`) |
| Graph Layout Apply/Save | `--enable-experimental-graph-layout-apply` | `ExperimentalGraphLayoutApply=True` |

Verify availability via `ue_get_capabilities`, and read graph GUIDs (`ubergraphPages`, `functionGraphs`), SCS `components`, and `implementedInterfaces` directly from `ue_inspect_asset_live`.

### Supported Atomic Patch Operations (Max `64` ops / `32` nodes / `64` edges / `16` variables or removals per patch)

- **Continuous multi-turn editing**: dirty Blueprints are accepted across consecutive patches without intermediate saves, and `(assetPath, graphGuid)` resolves unfocused EventGraphs and FunctionGraphs directly.
- **10 operation kinds**: `setPinDefault`, `createVariable`, `removeVariable`, `createNode` (primitives, full-type member & function-local `variable_get`/`variable_set`, and `actionId` covering `callFunction` incl. WorldContext and EventGraph Latent actions like `Delay`, `cast`, `macro`, `special`, `makeStruct`, `breakStruct`), `createCustomEvent`, `createEvent`, `connect` (with optional `replaceExisting: true`), `disconnect`, `rewirePin`, and generalized `removeNode` (up to 16 incident edges).

### Structural Facade Actions (`ue_blueprint_edit`)

- **Functions & locals**: `create_function`, `edit_function`, `remove_function`, `create_local_variable`, `remove_local_variable`.
- **Actor SCS component tree**: `add_component`, `remove_component`, `reparent_component`.
- **Blueprint interfaces**: `add_interface`, `remove_interface`.

### Execution Flow

```text
  1. ue_inspect_asset_live / ue_get_blueprint_graph_context
  2. ue_blueprint_edit(action="create_function" | "add_component" | "add_interface" | ...) [optional]
  3. ue_blueprint_edit(action="preview_patch", ...)   [R0: binds live fingerprints -> planId + confirmation]
  4. ue_blueprint_edit(action="apply_patch", ...)     [R2: single FScopedTransaction, multi-turn dirty OK]
  5. ue_compile_blueprint + ue_validate_asset
  6. ue_save_asset(asset_path, mode="Preview" -> "Commit") [R3: explicit single-package save]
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

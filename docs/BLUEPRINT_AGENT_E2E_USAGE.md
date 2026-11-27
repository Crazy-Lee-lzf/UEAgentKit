# Blueprint 端到端写入与图编辑指南

> **TL;DR（三句话看懂）**
> 1. **日常改值走稳定路径**：变量默认值、组件属性、Pin 默认值通过 `ue_set_property` + `ue_asset_property`（或 `ue_live_write` 批量）与 `ue_save_asset` 完成，只需要常规写权限（如 `--mode dev`）。
> 2. **节点增删改连与自动布局走实验门禁**：`createNode` / `connect` / `disconnect` / `rewirePin` / `removeNode` 与布局 Apply 默认全部关闭，需要 **MCP 启动参数 + 目标工程 `[UEAgentKit]` INI 双开启**。
> 3. **原子事务保障**：所有内存写入均包在单个 Editor `FScopedTransaction` 中，多操作 Patch 任一步失败即整批回滚且 `writeOccurred=false`，**绝不自动 Save**。

[English Guide](BLUEPRINT_AGENT_E2E_USAGE_EN.md) · [MCP 工具目录](TOOL_CATALOG.md) · [项目级配置](PROJECT_LEVEL_CONFIG.md)

---

## 一、稳定链路：属性、组件与 Pin 默认值（日常推荐）

日常开发（`--mode dev` 或 `--enable-write-tools --enable-commit-tools`）即可直接使用：

1. **读取图与变量状态**：`ue_get_asset` / `ue_get_blueprint_graph_context` / `ue_get_focused_blueprint_graph_context`。
2. **生成改值计划**：
   - 单项更改：`ue_set_property(action="blueprint_default" | "component_property" | "pin_default", ...)`
   - 多项合并：`ue_live_write(action="plan_batch", assets=[...])`
3. **原子写入 Editor 内存**：`ue_asset_property(action="apply", ...)` 或 `ue_live_write(action="apply_batch", ...)`（返回 `liveApplyReceipt`，可随时 `undo`）。
4. **编译与校验**：`ue_compile_blueprint` -> `ue_get_compile_errors` -> `ue_validate_asset`。
5. **显式保存**：`ue_save_asset(asset_path=..., mode="Preview")` -> 复制精确确认短语 -> `ue_save_asset(..., mode="Commit", verification_mode="resident")`。

---

## 二、蓝图结构编辑：节点、连线、变量、函数、组件树与接口

### 1. 开启条件（统一门禁）

| 能力 | MCP 命令行参数 | 目标工程 `Config/DefaultEngine.ini`（`[UEAgentKit]`） |
|---|---|---|
| 蓝图结构编辑（原子图 Patch + 通用节点生成 + 函数/组件/接口） | `--mode dev` 默认开启；或显式传 `--enable-experimental-graphpatch-edit --enable-experimental-node-spawn` | **`BlueprintStructuralEdit=True`**（同时兼容旧 `ExperimentalGraphPatchEdit=True` / `ExperimentalNodeSpawn=True`） |
| 布局坐标 Apply & Save | `--enable-experimental-graph-layout-apply` | `ExperimentalGraphLayoutApply=True` |

> 开启后先调用 `ue_get_capabilities` 确认 `experimentalAtomicPatch.available == true`，并可通过 `ue_inspect_asset_live` 直接读取蓝图的 `ubergraphPages` / `functionGraphs`（含 `graphGuid`）、`components`（SCS 组件树）与 `implementedInterfaces`。

### 2. 原子 GraphPatch 支持的操作（单批上限 `64` 个操作 / `32` 节点 / `64` 连线 / `16` 变量或删除）

- **支持连续多轮编辑**：同一蓝图在已处于 Dirty 状态时可直接发起下一轮 `preview_patch` -> `apply_patch`，无需每轮先 Save；支持按 `(assetPath, graphGuid)` 直接定位未聚焦的 EventGraph 或 FunctionGraph。
- **操作种类（10 种）**：
  - `setPinDefault`
  - `createVariable` / `removeVariable`（支持全量 K2 基础类型、常用 Struct 简写如 `vector`/`rotator`/`transform`、`struct:`/`enum:`/`object:`/`class:`/`softobject:`/`softclass:`/`interface:`、`array<T>`/`set<T>`/`map<K,V>` 及 `instanceEditable`/`exposeOnSpawn`/`category`/`tooltip` 元数据；`removeVariable` 含引用保护）
  - `createNode`（支持 primitive 节点、全类型成员与函数局部变量 `variable_get`/`variable_set`，以及 `ue_search_node_actions` 返回的 `actionId`：包含 `callFunction` 含 WorldContext 与 EventGraph 上的 Latent 如 `Delay`、`cast`、`macro`、`special` 如 `Select`/`PromotableOperator`/`Knot`/`Branch`、`makeStruct`、`breakStruct`）
  - `createCustomEvent` / `createEvent`（在 EventGraph 上创建带参数 CustomEvent 或重写父级/接口 Event，支持 `tempId` 同批直接连线）
  - `connect`（支持 `replaceExisting: true` 原子替换已有连线并可回滚）/ `disconnect` / `rewirePin`
  - `removeNode`（泛化删除任意可删 K2 节点，单节点最多 16 条关联边）

### 3. 结构编辑动作（通过 `ue_blueprint_edit` Facade 调用）

所有结构操作均通过统一 RPC `editor.applyBlueprintStructEdit` 在单个 `FScopedTransaction` 中完成，**绝不自动 Save**：

- **函数与局部变量**：`create_function`、`edit_function`、`remove_function`（含引用保护、拒绝删除 `UserConstructionScript` 与继承重写）、`create_local_variable`、`remove_local_variable`（含引用保护）
- **Actor 组件树（SCS）**：`add_component`（支持 `parent_component_name`/`attach_socket_name`/`is_scene_root`）、`remove_component`（含子节点保护，支持 `promote_children`/`reparent_children_to`）、`reparent_component`（含环路检测）
- **蓝图接口**：`add_interface`（返回新生成接口函数的 `graphGuid`）、`remove_interface`（支持 `preserve_functions`）

### 4. 调用节奏（Preview -> 确认 Apply -> 编译 -> 显式 Save）

```text
  1. ue_inspect_asset_live(asset_path) / ue_get_blueprint_graph_context(asset_path, graph_guid)
  2. ue_blueprint_edit(action="create_function" | "add_component" | "add_interface" | ...)   （可选结构准备）
  3. ue_blueprint_edit(action="preview_patch", ...)   （或 ue_preview_blueprint_patch_experimental，R0）
  4. ue_blueprint_edit(action="apply_patch", ...)     （或 ue_apply_blueprint_patch_experimental，R2，可连续多轮）
  5. ue_compile_blueprint + ue_validate_asset         （确认编译 0 报错）
  6. ue_save_asset(asset_path, mode="Preview" -> "Commit")  （R3：统一显式单包保存）
```

调用示例（只读预览 `ue_preview_blueprint_patch_experimental`）：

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

> 布局优化同理：`ue_get_blueprint_graph_layout_preflight` -> `ue_preview_blueprint_graph_layout` ->（若已双开启）`ue_apply_blueprint_graph_layout_experimental` -> `ue_save_blueprint_graph_layout_experimental`。具体协议细节见 [`spec/graph-contracts/EXPERIMENTAL_MCP_APPLY.md`](../spec/graph-contracts/EXPERIMENTAL_MCP_APPLY.md)。

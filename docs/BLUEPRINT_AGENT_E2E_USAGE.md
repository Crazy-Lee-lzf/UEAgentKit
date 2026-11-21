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

## 二、实验性链路：蓝图节点拓扑原子修改（默认关闭）

### 1. 开启条件（双门禁）

| 能力 | MCP 命令行参数 | 目标工程 `Config/DefaultEngine.ini`（`[UEAgentKit]`） |
|---|---|---|
| 原子图 Patch 读写 | `--enable-experimental-graphpatch-edit` | `ExperimentalGraphPatchEdit=True` |
| 按 ActionId 生成通用节点 | `--enable-experimental-node-spawn`（附加） | `ExperimentalNodeSpawn=True` |
| 布局坐标 Apply & Save | `--enable-experimental-graph-layout-apply` | `ExperimentalGraphLayoutApply=True` |

> 开启后先调用 `ue_get_capabilities` 确认 `experimentalAtomicPatch.available == true` 或 `experimentalGraphLayoutApply.available == true`。

### 2. 原子 GraphPatch 支持的操作（单批上限 `16` 个）

- `setPinDefault`
- `createVariable`
- `createNode`（已知 primitive 节点；开启 `ExperimentalNodeSpawn` 后支持从 `ue_search_node_actions` 查询得到的 `actionId`）
- `connect` / `disconnect` / `rewirePin`
- `removeNode`

### 3. 调用节奏（Preview -> 确认 Apply -> 编译 -> 显式 Save）

```text
  1. ue_focus_blueprint_graph(asset_path, graph_guid)  （或先在 Editor 打开聚焦对应图表）
  2. ue_preview_blueprint_patch_experimental(...)      （R0：绑定当前值与指纹，生成 planId 与确认短语）
  3. ue_apply_blueprint_patch_experimental(...)        （R2：整批单个 FScopedTransaction；任一步失败全部回滚）
  4. ue_compile_blueprint + ue_validate_asset          （确认编译 0 报错）
  5. ue_save_blueprint_patch_experimental(...)         （R3：需独立确认，仅写当前授权资产）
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

# 开发者日常工作流指南

> **TL;DR（三句话看懂）**
> 1. **标准改值节奏**：查上下文（`ue_get_task_context` / `ue_get_asset`）-> 生成 Plan（`ue_set_property` / `ue_datatable` / `ue_asset_property`）-> Live 事务 Apply -> 编译/校验 -> `ue_save_asset` 显式保存。
> 2. **多资产协同不乱盘**：用 `ue_change_set` 串起一批修改，按需做 `save_checkpoint` / `verify_checkpoint`，全程保留精准 Undo 与失败整批回滚。
> 3. **代码与运行态联动**：C++ 源码与反射通过索引关联影响面，PIE 严格只读排查逻辑问题，Perforce 只协助准备与受限文本解冲突（提交永远由人把关）。

[English Workflows](DEVELOPER_WORKFLOWS_EN.md) · [MCP 工具目录](TOOL_CATALOG.md) · [AI Agent 上手指南](AGENT_QUICKSTART.md)

---

## 一、工作流 1：修改蓝图变量 / 组件 / Pin 默认值并保存

```text
  ue_get_asset / ue_inspect_asset_live      (读当前值 + LiveOverlay + memoryHints)
       │
  ue_set_property(action="blueprint_default" | "component_property" | "pin_default")
       │                                    (生成受 Policy 保护的 Plan 与 confirmation)
  ue_asset_property(action="apply", plan_id=..., confirmation=...)
       │                                    (Editor FScopedTransaction 原子改内存，不自动 Save)
  ue_compile_blueprint + ue_validate_asset  (编译并校验)
       │
  ue_save_asset(asset_path=..., mode="Preview" -> "Commit")
                                            (备份恢复点 + resident 验证 + 刷新 Overlay/Memory)
```

- 不满意内存修改时，可直接调用 `ue_asset_property(action="undo")` 或 `discard`（也可在 Unreal Editor 内按 `Ctrl+Z`）。
- 一次需要改多个 Blueprint 变量 / 组件 / Pin / 通用属性时，优先使用 `ue_live_write(action="plan_batch")` + `apply_batch`，失败会自动整批回滚。

---

## 二、工作流 2：DataTable 数值与增删改行

使用 `ue_datatable` 统一覆盖全部 5 种行/单元格操作，再走 `ue_live_write` / `ue_asset_property` 应用与 `ue_save_asset` 保存：

| 需求 | `ue_datatable` `action` | 关键参数 |
|---|---|---|
| 修改单个单元格 | `set_cell` | `asset_path`、`row_name`、`column_name`、`value` |
| 一次修改同行多个字段 | `set_row_fields` | `asset_path`、`row_name`、`fields` |
| 新增一行 | `add_row` | `asset_path`、`row_name`、`fields` |
| 删除一行 | `remove_row` | `asset_path`、`row_name` |
| 重命名行 | `rename_row` | `asset_path`、`row_name`、`new_row_name` |

> `LiveAssetOverlay` 支持对在编辑器里未保存的 `DataTable` 直接读取实时行数据，修改后可立即用 `ue_get_asset` 或 `ue_inspect_asset_live` 复查。

---

## 三、工作流 3：DataAsset（含 `/Game/..._C`）与材质实例调参

- **材质实例**：使用 `ue_set_property(action="material_parameter")`（指定 `parameter_type`: `scalar` / `vector` / `texture` / `staticSwitch`）-> `ue_asset_property(action="apply")` -> `ue_save_asset`。
- **DataAsset 与自定义蓝图数据资产（`/Game/..._C`）**：
  - 标量/基础属性：`ue_asset_property(action="set")`
  - 资产/类/软引用：`ue_asset_property(action="set_reference")`（受 `allowedReferenceRoots` / `allowedReferenceClasses` 约束，支持 `/Game/..._C`）
  - Struct / Array / Set / Map：`ue_asset_property(action="set_structured")`
- **Niagara 模块输入**：使用 `ue_inspect_asset_live` / `ue_get_niagara_module_stack` 检查模块栈，再通过 `ue_set_niagara_module_input`（R1 事务保护）调节输入并显式 `ue_save_asset`。

---

## 四、工作流 4：C++ 源码、影响面与记忆锚点联动

1. **构建代码知识**：日常修改 C++ 后运行 `scripts\RunCodeKnowledge.cmd -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject"`（纯源码刷新可加 `-CodeOnly`）。
2. **改前影响面评估**：调用 `ue_analyze_change_impact`，沿着 `inherits` / `include` / `implements` 反向引用图找出受牵连的 Blueprint 子类与校验资产列表。
3. **跨 Session 经验绑定代码修订**：写入重要架构约束时，可通过 `Source/...` 路径绑定源码 Revision 锚点；以后源码变化可追踪过期记录。

---

## 五、工作流 5：PIE 只读运行态排错

在 Editor 中手动启动 PIE 后，Agent 可调用 `ue_pie` 做只读排查（绝不控制 PIE 启停或写入游戏状态）：

| 排查阶段 | `ue_pie` `action` | 重点观察 |
|---|---|---|
| 检查状态与端侧拓扑 | `state` / `worlds` | Server / Client WorldContext 区分 |
| 定位目标 Actor | `list_actors` / `inspect_actor` | Transform、NetRole、所属组件列表 |
| 读取关键变量与所属类 | `scalars` / `list_properties` / `read_properties` | 支持常见标量（含 `declaringClassPath` 反射来源） |

若出现蓝图运行异常，可配合 `ue_get_output_log` 抓取运行时日志并记录为 `runtimeEvidence` / `knownIssue` 记忆。

---

## 六、工作流 6：Perforce（P4）多人协作分工

启用 `--enable-source-control` 时，Agent 与人类遵循清晰的职责分界：

- **Agent 可协助**：
  - `ue_source_control_status` / `ue_source_control_changelists` / `ue_source_control_resolve_status`（R0 只读状态查询）
  - `ue_source_control_prepare_write` / `ue_source_control_prepare_changelist`（R3 检查并准备 Pending Changelist / Checkout）
  - `ue_source_control_resolve_text`（R3 受限纯文本冲突解决）
- **永远由人亲自执行**：
  - `p4 submit`、`p4 revert`、`p4 delete`
  - `.uasset` / `.umap` 二进制资产冲突的最终裁决

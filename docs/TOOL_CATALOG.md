# UE Agent Kit MCP 工具目录

> **TL;DR（三句话看懂）**
> 1. **精简工具面**：注册表共有 121 项定义，其中 52 个旧单动词工具已被聚合替代，含 **12 个领域 Facade**（含新增的 `ue_world` / `ue_world_edit`），MCP 客户端实际可见上限为 **69 个工具**（不含实验性工具时为 **63 个**）。
> 2. **双重裁剪维度**：运行期可见工具由 **7 个 Tool Group（对应 5 档 `--tool-profile`）** 与 **R0–R3 风险分级** 共同决定；任何时候请先调用 `ue_get_capabilities` 获取本会话准确能力与风险声明。
> 3. **安全契约不变**：`R1/R2` 写入只在原子 `FScopedTransaction` 内改内存且**不自动 Save**，`R3` Save 需要 Preview 收据与精确确认短语，不提供任意 UObject / Python / Shell / Console 执行。

[快速上手](AGENT_QUICKSTART.md) · [项目状态](PROJECT_STATUS.md) · [MCP Server 规范](../spec/MCP_SERVER.md)

---

## 一、Tool Profile 与 Tool Group 总览

在未启用实验性图编辑开关（`--enable-experimental-graphpatch-edit` / `--enable-experimental-graph-layout-apply`）时与启用全部标志时的暴露数量对比：

| `--tool-profile` | 包含的 Tool Group | 常规暴露工具数 | 开启实验性开关后 | 典型用途 |
|---|---|---|---|---|
| `core` | `query` | **15** | 15 | 仅只读 SQLite 索引检索、影响面与语义分析 |
| `read` | `core` + `memory` | **17** | 17 | 只读索引 + Project Memory v8 读写维护 |
| `live` | `read` + `live-read` + `realtime` | **38** | 39 | 日常只读观察、PIE 诊断、World/WP/HLOD 检查与 Editor 上下文聚合 |
| `live-write` | `live` + `live-action` | **56** | 62 | `--mode dev` 默认档：含原子改值、蓝图/世界结构编辑、校验、编译与显式 Save |
| `full` | `live-write` + `workflow` + `source-control` | **63** | 69 | 含 `ue_patch`（离线计划/索引刷新）与 Perforce 辅助工具 |
| `--pure-live` | 固定白名单（无需索引） | **16** | 16 | 零 SQLite 纯实时 Live Editor + PIE 只读诊断 |

> 提示：可用 `--tool-groups` 按逗号精确覆盖档位（例如 `--tool-groups query,memory,live-read`）。
> `RunMcp.ps1` 在未传 `-Mode` 时默认 `-ToolProfile live-write`；`ue-agent-mcp.py` 在未传 `--mode` 时默认 `--tool-profile core`。

---

## 二、R0–R3 风险分级统计

全部 69 个可暴露工具按风险分级分布如下（`ue_get_capabilities.tools[].riskTier` 字段实时返回）：

| 风险等级 | 数量 | 含义 | 包含工具 |
|---|---|---|---|
| **R0** | **51** | 只读查询、只读诊断、编译与校验（不改资产文件） | 全部 `query` (15)、`ue_memory` (1)、全部 `realtime` (4)、全部 `live-read` (18)、8 个 R0 `live-action` + `ue_refresh_asset_index_live` + `ue_focus_blueprint_graph` (10)、3 个 R0 `source-control` |
| **R1** | **4** | 单资产内存改值 / 记忆写入（可 Undo，不自动 Save） | `ue_memory_write`、`ue_set_niagara_module_input`、`ue_set_property`、`ue_asset_property` |
| **R2** | **5** | 结构变更 / 批量内存修改 / 索引快照更新 / 实验性图 Apply（不自动 Save） | `ue_datatable`、`ue_live_write`、`ue_patch`、`ue_apply_blueprint_graph_layout_experimental`、`ue_apply_blueprint_patch_experimental` |
| **R3** | **9** | 显式 Package Save、检验点落盘、世界结构编辑含显式保存或 P4 工作区准备 | `ue_save_asset`、`ue_blueprint_edit`、`ue_world_edit`、`ue_change_set`、`ue_save_blueprint_graph_layout_experimental`、`ue_save_blueprint_patch_experimental`、`ue_source_control_prepare_write`、`ue_source_control_prepare_changelist`、`ue_source_control_resolve_text` |

---

## 三、12 个领域 Facade 工具速查

以下 12 个聚合 Facade 工具（其中前 10 个替代了 52 个旧单动词接口，另新增地图/World Partition/HLOD 领域双 Facade），调用时均通过 `action` 参数分发：

| Facade 工具 | 所属分组 | 风险 | 支持的 `action` 值（按代码精确校验） | 说明 |
|---|---|---|---|---|
| `ue_pie` | `live-read` | R0 | `state`, `worlds`, `list_actors`, `inspect_actor`, `scalars`, `list_properties`, `read_properties` | PIE 运行期严格只读诊断（含声明类来源） |
| `ue_world` | `live-read` | R0 | `list_maps`, `inspect_world`, `inspect_world_partition`, `inspect_level_instances`, `inspect_data_layers`, `inspect_hlod_config`, `query_actors`, `inspect_actor`, `analyze_hlod` | Live 地图只读检查：子关卡引用、WorldSettings、World Partition（双适配 `RuntimeHashSet`/`RuntimeSpatialHash` + Cell/ActorDesc 分布）、Level Instance 嵌套与流送冲突、DataLayer、HLOD 配置、已加载/未加载 Actor 与 Component 多条件检索及 HLOD 产物深度分析与异常诊断 |
| `ue_memory` | `memory` | R0 | `search`, `get`, `toc`, `aliases`, `get_context`, `expand_node`, `get_evidence` | Project Memory v8 检索、批量读取（最多 8 条）与别名列表 |
| `ue_memory_write` | `memory` | R1 | `add_rule`, `record_finding`, `record_task`, `mark_superseded`, `validate`, `set_alias`, `delete_alias`, 知识树 (`create_node`/`update_node`/`delete_node`/`attach_record`/`detach_record`/`add_record`/`update_record`/`confirm_record`), 工作流 (`plan`/`start`/`get`/`add_todo`/`complete_todo`/`reopen_todo`/`set_next_action`/`block`/`resume`/`complete`/`cancel`/`set_links`) | 写入/修订/确认记忆、维护业务别名与 Work Item |
| `ue_set_property` | `live-action` | R1 | `blueprint_default`, `component_property`, `pin_default`, `material_parameter` | 最常用的蓝图/组件/Pin/材质单参数 Plan 工具 |
| `ue_asset_property` | `live-action` | R1 | `set`, `set_reference`, `set_structured`, `apply`, `undo`, `discard` | 通用 UObject 标量/引用/结构化属性 Plan 与 Live 事务 Apply/Undo/Discard |
| `ue_datatable` | `live-action` | R2 | `set_cell`, `set_row_fields`, `add_row`, `remove_row`, `rename_row` | DataTable 行与单元格 Plan |
| `ue_live_write` | `live-action` | R2 | `plan_batch`, `apply_batch`, `recover_batch`, `verify`, `verify_fast`, `verify_checkpoint` | 批量 Plan/Apply/整批恢复与独立验证 |
| `ue_blueprint_edit` | `live-action` | R3 | `move_node`, `move_nodes`, `begin_session`, `end_session`, `save`, `preview_patch`, `apply_patch`, `create_function`, `edit_function`, `remove_function`, `create_local_variable`, `remove_local_variable`, `add_component`, `remove_component`, `reparent_component`, `add_interface`, `remove_interface` | 蓝图结构编辑统一入口：节点布局/会话、原子图 Patch 预览与应用、函数/局部变量、Actor SCS 组件树与实现接口（原子事务，绝不自动 Save） |
| `ue_world_edit` | `live-action` | R3 | `set_world_settings`, `configure_world_partition`, `edit_level_instance`, `batch_edit_level_instances`, `add_level_instance`, `remove_level_instance`, `manage_hlod_layer`, `configure_hlod_layer`, `batch_configure_maps`, `create_map`, `duplicate_map`, `open_map`, `close_map`, `release_external_actors`, `spawn_actor`, `duplicate_actor`, `delete_actor`, `set_actor_properties`, `batch_edit_actors`, `manage_data_layer`, `assign_data_layers`, `manage_sublevel`, `save_map` | 完整地图/WP/Level Instance（含 `Embedded`↔`Standalone`）/HLOD Layer/地图生命周期与 OFPA 复制/Actor 与 Component 批量读写（含未加载 External Actor 钉住与释放）/DataLayer 管理/经典 Sublevel/跨图批量配置（均支持 `dry_run` 预览与原子 `FScopedTransaction`，绝不自动 Save）及显式 R3 保存（`save_map` 需 Preview 确认码） |
| `ue_change_set` | `live-action` | R3 | `create`, `get`, `save_checkpoint`, `verify_checkpoint` | 多资产变更集日志、检查点保存与独立检验 |
| `ue_patch` | `workflow` | R2 | `plan`, `state`, `refresh_index` | 底层 Patch Plan（用于高层工具未覆盖的 Operation）、多源状态与快照刷新 |

---

## 四、按分组列出全部 69 个暴露工具

### 1. `query`（15 个，均为 R0）

| 工具名 | 用途说明 |
|---|---|
| `ue_get_capabilities` | 获取当前会话工具列表、`riskTier`、支持 Operation、限制上限与特性开关 |
| `ue_get_project_status` | 获取工程路径、SQLite 索引状态、新鲜度、Memory 与 Bridge 概览 |
| `ue_search` | 全文检索资产、符号、C++ 文件/符号，并发起 Memory `memoryAliasHints` 扩展 |
| `ue_get_asset` | 获取资产详情，若与 Live Editor 重合则自动融合 `LiveAssetOverlay` 并附带 `memoryHints` |
| `ue_get_task_context` | 按自然语言任务自动聚合相关资产、C++ 代码关联、变更风险与有界实时 Memory 召回 |
| `ue_find_references` | 查询静态资产/符号/代码引用边 |
| `ue_find_world_actors` | 查询静态索引中的关卡 Actor |
| `ue_find_world_partition_actors` | 查询 World Partition 数据层与空间网格中的 Actor |
| `ue_get_world_summary` | 获取索引中指定地图的摘要统计 |
| `ue_analyze_change_impact` | 基于反向引用 BFS 计算受影响的直接/间接消费方与建议校验资产 |
| `ue_analyze_semantic_diff` | 跨 Live/Persisted/Verified 阶段计算语义字段级 Diff |
| `ue_build_verification_plan` | 基于变更内容生成只读推荐验证计划（编译/资产校验/Automation Test） |
| `ue_evaluate_trust_verdict` | 汇总本次会话实际捕获到的验证证据，输出确定性可信结论 |
| `ue_preview_graph_patch` | 离线只读预览 GraphPatch IR（不连 Editor 也不改资产） |
| `ue_get_subprocess_ledger` | 查看本会话内部通过只读/校验子进程执行的日志台账 |

### 2. `memory`（2 个）

| 工具名 | 风险 | 用途说明 |
|---|---|---|
| `ue_memory` | R0 | 只读查询、目录树 `toc`、批量 `get`、业务 `aliases` 与结构化上下文 |
| `ue_memory_write` | R1 | 新增规则/发现/任务记录、管理别名、更新知识节点与 Work Item |

### 3. `realtime`（4 个，均为 R0）

| 工具名 | 依赖 Bridge | 用途说明 |
|---|---|---|
| `ue_get_editor_context` | `editor.getEditorContext` | 单次聚合选区、打开资产、脏包、当前关卡、聚焦蓝图与输出日志（带耗时与建议下一步） |
| `ue_start_batch_task` | `editor.batchTask.start` | 在当前编辑器世界启动有界分帧异步扫描任务（如 `scanCurrentWorld`） |
| `ue_get_batch_task` | `editor.batchTask.status` | 轮询分帧扫描任务进度与结果 |
| `ue_cancel_batch_task` | `editor.batchTask.cancel` | 取消正在运行的分帧扫描任务 |

### 4. `live-read`（18 个，均为 R0）

- **编辑器与资产状态**：`ue_editor_status`、`ue_get_selection`、`ue_get_open_assets`、`ue_get_dirty_assets`、`ue_get_current_level`、`ue_get_output_log`、`ue_get_compile_errors`
- **资产与栈实时检查**：`ue_inspect_asset_live`（支持 `Blueprint` / `DataTable` / `DataAsset` / `MaterialInstanceConstant`，附带 `memoryHints`）、`ue_get_niagara_module_stack`
- **地图与 World Partition 实时检查**：`ue_world`（含 9 个只读 action：地图列表与引用、WorldSettings、World Partition 与 Cell/ActorDesc 分布、Level Instance 嵌套与冲突、DataLayer、HLOD 配置、已加载/未加载 Actor 与 Component 查询检查及 `analyze_hlod` 产物深度诊断）
- **PIE 只读诊断**：`ue_pie`（含 7 个只读 action）
- **蓝图图上下文与布局预检**：`ue_get_blueprint_graph_selection`、`ue_get_blueprint_graph_layout_preflight`、`ue_get_focused_blueprint_graph_context`、`ue_get_blueprint_graph_context`、`ue_preview_blueprint_graph_layout`、`ue_search_node_actions`
- **实验性图预览**（需 `--enable-experimental-graphpatch-edit`）：`ue_preview_blueprint_patch_experimental`

### 5. `live-action`（23 个）

| 分类 | 工具与风险 | 说明 |
|---|---|---|
| **R0 编辑辅助与校验** | `ue_open_asset`、`ue_focus_asset`、`ue_sync_content_browser`、`ue_focus_actor`、`ue_compile_blueprint`、`ue_validate_asset`、`ue_validate_folder`、`ue_run_automation_test`、`ue_refresh_asset_index_live` | 导航、编译、数据校验与触发已知精确名称的原生测试，均不保存 `.uasset` |
| **R1 单资产/参数改值** | `ue_set_property`、`ue_asset_property`、`ue_set_niagara_module_input` | 均依赖 `--enable-write-tools` 与 `WritePolicy` 作用域校验，在原子 `FScopedTransaction` 内改内存，不自动 Save |
| **R2 结构/批量内存改值** | `ue_datatable`、`ue_live_write` | 批量或结构修改并在事务失败时整批回滚 |
| **R3 显式保存与结构编辑** | `ue_save_asset`、`ue_blueprint_edit`、`ue_world_edit`、`ue_change_set` | `ue_save_asset` 为单资产顶层 Save 入口；`ue_world_edit` 需工程开启 `[UEAgentKit] WorldStructuralEdit=True`，其中编辑动作均不自动 Save，仅显式 `save_map` 需 Preview 确认码落盘（支持 OFPA External Actors/Objects） |
| **实验性图与布局写入** | `ue_focus_blueprint_graph` [R0]、`ue_apply_blueprint_graph_layout_experimental` [R2]、`ue_save_blueprint_graph_layout_experimental` [R3]、`ue_apply_blueprint_patch_experimental` [R2]、`ue_save_blueprint_patch_experimental` [R3] | 默认全部隐藏，必须服务侧参数与 `[UEAgentKit]` INI **双开启** |

### 6. `workflow`（1 个）

- `ue_patch`（`R2`，`requires_workflow=True`）：提供 `plan`（覆盖 `OPERATION_REGISTRY` 中全部 16 种 Operation）、`state`（四源状态对照）与 `refresh_index`（刷新指定单资产离线索引快照；需要双开启子进程工作流）。

### 7. `source-control`（6 个，需 `--enable-source-control`）

- **R0 只读**：`ue_source_control_status`、`ue_source_control_changelists`、`ue_source_control_resolve_status`
- **R3 准备/文本解决**：`ue_source_control_prepare_write`、`ue_source_control_prepare_changelist`、`ue_source_control_resolve_text`
- 永不提供 P4 `submit` / `revert` / `delete` 或二进制内容自动 resolve。

---

## 五、16 个 `--pure-live` 固定只读工具

当以 `--pure-live --enable-live-editor --project <uproject>` 启动时，服务器不打开任何 SQLite 数据库，仅注册下列 16 个只读工具：

`ue_get_capabilities`、`ue_get_project_status`、`ue_editor_status`、`ue_get_selection`、`ue_get_open_assets`、`ue_get_dirty_assets`、`ue_get_current_level`、`ue_pie`、`ue_get_output_log`、`ue_get_compile_errors`、`ue_inspect_asset_live`、`ue_get_niagara_module_stack`、`ue_get_blueprint_graph_selection`、`ue_get_blueprint_graph_layout_preflight`、`ue_get_focused_blueprint_graph_context`、`ue_get_blueprint_graph_context`。

---

## 六、Agent 安全调用守则

1. **先读再写**：修改前先看 `ue_get_capabilities` 与 `ue_get_asset`（或 `ue_inspect_asset_live`），不要凭旧路径或模型记忆猜属性名。
2. **禁止裸造确认码**：Apply 与 Save 的 `confirmation` 必须严格复制对应 Preview/Apply 返回的精确短语与一次性收据（`planId` / `saveReceipt`）。
3. **验证不等于 Save 成功**：Save 成功不代表逻辑无误；涉及蓝图务必跑 `ue_compile_blueprint`，涉及资产合规跑 `ue_validate_asset`，必要时跑 `ue_run_automation_test` 并查看 `ue_evaluate_trust_verdict`。
4. **控制返回体积**：查询类工具均设有硬上限与默认紧凑模式（如 `ue_memory(action="search")` 默认 `limit=8`、`max_chars=4000`），避免一次拉全库。

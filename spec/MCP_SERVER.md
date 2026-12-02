# UEAgentKit MCP Server 1.0 契约

> **摘要**
> 1. **固定配置与启动预设**：`ue-agent-mcp.py` 采用不可变启动绑定（工程、索引、Policy、Memory 均在进程启动时固定），支持 `--mode read|live|dev|ci`、可选 `--allow-root` 与 `--pure-live`。
> 2. **精简工具面与风险分级**：注册表共 **121** 项定义，**52** 个旧单动词接口已由聚合 Facade 接管，现含 **12 个领域 Facade**（含 `ue_world` / `ue_world_edit`），按 `--tool-profile` / `--tool-groups` 最多暴露 **69 个工具**（不含实验开关时 **63 个**），并在 `ue_get_capabilities.tools[].riskTier` 声明 **R0–R3** 风险等级。
> 3. **双轨分离与按需子进程**：Live Editor 内存写入与顶层 `ue_save_asset`（默认 `verification_mode="resident"`）无需 `SubprocessWorkflow=True`；仅独立子进程验证（`immediate` / `verify`）与快照刷新（`ue_patch(action="refresh_index")`）受双门禁约束。

---

## 1. 启动入口与 `--mode` 预设

正式入口：`scripts/ue-agent-mcp.py`（包装脚本：`scripts/RunMcp.ps1` / `scripts/RunMcp.cmd`）。

| 启动选项 | 说明 | 默认工具档位（未显式传 `--tool-profile` 时） | Policy / 索引要求 |
|---|---|---|---|
| **未传 `--mode`** | 手动按 `--enable-*` 开关组合 | `ue-agent-mcp.py`: `core`；`RunMcp.ps1`: `live-write` | 至少需索引或明确 `--pure-live` |
| `--mode read` | 开启 `enable_project_memory` | `read`（17 工具） | 需有效 SQLite 索引（含 `projectKey`） |
| `--mode live` | 开启 `enable_project_memory` + `enable_live_editor` | `live`（38 / 39 工具） | 需 SQLite 索引 + `--project` + 运行中 Editor |
| `--mode dev` | 开启 Live Bridge + Write + Commit；支持重复 `--allow-root`（默认 `/Game`） | `live-write`（56 / 62 工具；加 `--enable-subprocess-workflow` 时升为 `full`） | 无需离线 Policy 与 `--engine-root`（内存中合成 `directory` Policy）；缺省索引文件不阻断启动，仅加 `--enable-project-memory` 时需要索引 |
| `--mode ci` | 按显式开关组合开启能力 | 随开关自动匹配 `core`/`read`/`live-write`/`full` | 若传入 `--policy`，强制校验 `policyMode == "strict"`，禁止 `directory` |
| `--pure-live` | 纯实时只读，禁止一切数据库/写入/Memory/实验标志 | 固定 **16** 个只读工具 | 仅需 `--enable-live-editor` 与 `--project`；不打开也不创建 SQLite |

- `--check`：校验全部启动绑定、检查索引/Policy/Bridge/Memory 状态并向 stdout 打印 `ue_agent_kit_mcp_status` JSON 后退出，不进入 stdio 传输循环。
- 参数严格防呆：所有工具参数禁止指定磁盘路径、工程路径、数据库路径、Bridge 端口或任意 UObject/Python/Shell/Console 命令。

---

## 2. 工具分组、Profile 与 R0–R3 风险分级

### 2.1 Profile 与分组映射

| `--tool-profile` | 包含分组 | 常规暴露数（实验关） | 开启实验开关暴露数 |
|---|---|---|---|
| `core` | `query` | **15** | 15 |
| `read` | `query`, `memory` | **17** | 17 |
| `live` | `query`, `memory`, `live-read`, `realtime` | **38** | 39 |
| `live-write` | 以上 + `live-action` | **56** | 62 |
| `full` | 以上 + `workflow`, `source-control` | **63** | 69 |

可使用 `--tool-groups` 以逗号分隔显式覆盖 Profile（可选值：`query`, `memory`, `live-read`, `realtime`, `live-action`, `workflow`, `source-control`）。

### 2.2 R0–R3 风险等级契约（暴露 69 项分布）

| 风险等级 | 暴露数量 | 语义与执行期不变量 |
|---|---|---|
| **R0** | **51** | 只读检索、实时状态读取、世界/WP/HLOD 检查、PIE 诊断、影响面/Diff/Plan 预览、蓝图编译、资产校验与已知精确名 Automation Test（不落盘修改）。 |
| **R1** | **4** | `ue_memory_write`（记忆库写入）、`ue_set_niagara_module_input`、`ue_set_property`、`ue_asset_property`。均受写开关与 Policy 作用域约束，单资产原子 `FScopedTransaction` 改内存 / 规划，**不自动 Save**。 |
| **R2** | **5** | `ue_datatable`、`ue_live_write`、`ue_patch`、`ue_apply_blueprint_graph_layout_experimental`、`ue_apply_blueprint_patch_experimental`。结构化或批量原子事务、索引快照刷新或实验图 Apply，失败整批回滚，**不自动 Save**。 |
| **R3** | **9** | `ue_save_asset`、`ue_blueprint_edit`、`ue_world_edit`、`ue_change_set`、`ue_save_blueprint_graph_layout_experimental`、`ue_save_blueprint_patch_experimental`、`ue_source_control_prepare_write`、`ue_source_control_prepare_changelist`、`ue_source_control_resolve_text`。显式保存需一次性收据/确认码与备份或显式预览；P4 永不提供 `submit` / `revert` / `delete`。 |

---

## 3. 12 个领域 Facade 工具清单

旧版 52 个零散单动词名称保留在历史映射表（`replaced_tool_names()`），永不再注册到 MCP 工具列表；当前对外提供以下 12 个领域 Facade：

- `ue_pie` [`live-read`, R0]：`state`, `worlds`, `list_actors`, `inspect_actor`, `scalars`, `list_properties`, `read_properties`
- `ue_world` [`live-read`, R0]：`list_maps`, `inspect_world`, `inspect_world_partition`, `inspect_level_instances`, `inspect_data_layers`, `inspect_hlod_config`, `query_actors`, `inspect_actor`, `analyze_hlod`
- `ue_memory` [`memory`, R0]：`search`, `get`, `toc`, `aliases`, `get_context`, `expand_node`, `get_evidence`
- `ue_memory_write` [`memory`, R1]：`add_rule`, `record_finding`, `record_task`, `mark_superseded`, `validate`, `set_alias`, `delete_alias`, 知识节点操作（`create_node` 等 8 项）, Work 操作（`plan` 等 12 项）
- `ue_set_property` [`live-action`, R1]：`blueprint_default`, `component_property`, `pin_default`, `material_parameter`
- `ue_asset_property` [`live-action`, R1]：`set`, `set_reference`, `set_structured`, `apply`, `undo`, `discard`
- `ue_datatable` [`live-action`, R2]：`set_cell`, `set_row_fields`, `add_row`, `remove_row`, `rename_row`
- `ue_live_write` [`live-action`, R2]：`plan_batch`, `apply_batch`, `recover_batch`, `verify`, `verify_fast`, `verify_checkpoint`
- `ue_blueprint_edit` [`live-action`, R3]：`move_node`, `move_nodes`, `begin_session`, `end_session`, `save`, `preview_patch`, `apply_patch`, `create_function`, `edit_function`, `remove_function`, `create_local_variable`, `remove_local_variable`, `add_component`, `remove_component`, `reparent_component`, `add_interface`, `remove_interface`
- `ue_world_edit` [`live-action`, R3]：`set_world_settings`, `configure_world_partition`, `edit_level_instance`, `batch_edit_level_instances`, `add_level_instance`, `remove_level_instance`, `manage_hlod_layer`, `configure_hlod_layer`, `batch_configure_maps`, `create_map`, `duplicate_map`, `open_map`, `close_map`, `release_external_actors`, `spawn_actor`, `duplicate_actor`, `delete_actor`, `set_actor_properties`, `batch_edit_actors`, `manage_data_layer`, `assign_data_layers`, `manage_sublevel`, `save_map`
- `ue_change_set` [`live-action`, R3]：`create`, `get`, `save_checkpoint`, `verify_checkpoint`
- `ue_patch` [`workflow`, R2]：`plan`, `state`, `refresh_index`

---

## 4. 能力发现与统一响应契约

### 4.1 `ue_get_capabilities`

Agent 调用工具前应先读取 `ue_get_capabilities`，重点字段包括：
- `tools[]`：仅包含当前可见工具，每项包含 `{name, readOnly, destructive, riskTier, experimental?}`（与 `list_tools()` 严格一致，包含已启用的 6 个实验性图编辑/布局工具）。
- `operations`：`{available, items}`。`available` 表示本次会话是否启用写工具；`items` 为当前可用 WritePolicy 下注册的 Operation 列表（未启用写工具时为空）。
- `liveEditor.authorizedSave`：声明 `tool: "ue_save_asset"`、`verificationModes: ["resident", "checkpoint", "immediate"]`、`defaultVerificationMode: "resident"`、`saveAllSupported: false`。
- `safety`：`fixedServerConfiguration: true`、`arbitrarySql/Shell/Filesystem/Console/Python/UObject: false`、`unboundedSaveAll: false`。

### 4.2 `ue_save_asset` 与独立验证契约

- 顶层入口 `ue_save_asset`（R3）：接受 `asset_path`、`mode="Preview" | "Commit"`、`save_receipt`、`confirmation`、`change_set_id` 与 `verification_mode="resident" | "checkpoint" | "immediate"`（默认 `"resident"`）。
- `resident` 模式在常驻 Live Editor + Python 流程内完成单包写盘、恢复点备份、Overlay 刷新与 Memory 失效，**不拉起独立子进程**。
- `immediate` 模式与 `ue_live_write(action="verify")` 仅在同时开启 `--enable-subprocess-workflow` 与目标工程 `[UEAgentKit] SubprocessWorkflow=True` 时执行独立 UE 子进程重载验证。

### 4.3 引用与结构化属性写入边界

- `ue_asset_property(action="set_reference")` 对应 `setAssetReferenceProperty`，仅接受 `null` 或 `{referenceType, path}`，用于写入 Data Asset 顶层 Object / Class / Soft Object / Soft Class 引用（同时支持 `/Script/...` 与 `/Game/..._C`）。**The path must already resolve to an existing object or class**：该操作从不创建新 UObject，也不构造 Instanced sub-object。
- `ue_asset_property(action="set_structured")` 对应 `setAssetStructuredProperty`，用于按完整稳定格式替换顶层 Struct / Array / Set / Map。

### 4.4 结构化错误对象

所有失败均返回确定性错误信封，包含 `code`、`message`、`retryable`、`details`、`suggestedAction`，不泄漏本地绝对敏感路径与进程堆栈。

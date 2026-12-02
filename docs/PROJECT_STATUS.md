# UE Agent Kit 当前能力与项目状态

> **TL;DR（三句话看懂）**
> 1. **当前版本**：**0.10.0**（`pyproject.toml` 与 `UEAgentKit.uplugin` 一致），采用 **Live Editor 单轨写入 + R0–R3 风险分级 + 双模块插件 + Project Memory v8** 架构。
> 2. **已移除的历史路径**：离线写盘 Commandlet（`AssetPatchCommandlet` / `BlueprintPatchCommandlet` / `RunPatch.*` / `RunRollback.*`）、5 组专用动画算法工具（及 `IKRig` 依赖），以及 Memory 离线向量/挂载层均已下线。
> 3. **验证口径**：当前已验证基线为 **Unreal Engine 5.6 / Windows x64 / Python 3.11–3.14**；源码保持对 **UE 5.7 的向前兼容设计**（尚未在 UE 5.7 实测验收）。

[English Status](PROJECT_STATUS_EN.md) · [MCP 工具目录](TOOL_CATALOG.md) · [构建与运行](BUILD_AND_RUN.md)

---

## 一、核心架构整合摘要

| 维度 | 当前事实实现 | 与早期版本的差异 |
|---|---|---|
| **写盘轨道** | **Live Editor 单轨写入**：通过运行中的 Editor TCP Bridge 在原子 `FScopedTransaction` 内修改内存，支持精准 Undo；Save 永远由显式 R3 工具触发。 | 彻底移除离线写盘 Commandlet（`AssetPatchCommandlet` / `BlueprintPatchCommandlet` / `RunPatch` / `RunRollback`）。 |
| **插件模块** | `UEAgentKitEditor`（生产运行期）+ `UEAgentKitEditorTests`（纯 C++ 自动化测试）。 | 自动化测试代码从生产模块解耦，生产与调试职责清晰分离。 |
| **离线 Commandlet** | **仅保留只读导出**：`AssetCatalogExport`、`BlueprintContextExport`、`ReflectionExport`（以及隔离测试专用的 `WriteFixturePlan`）。 | 不再新增离线改资产落盘路径；导出数据仅用于 SQLite 检索与独立校验。 |
| **MCP 工具面** | 注册表定义 121 项，聚合替代 52 个旧单动词工具，**对外暴露 69 个 MCP 工具**（含 12 个领域 Facade），按 5 档 `--tool-profile` 与 **R0–R3 风险分级**裁剪。 | 替代了旧版扁平全量暴露的碎片工具，显著降低 Agent 上下文开销与审批歧义。 |
| **授权策略** | `WritePolicy` 支持 `policyMode: "directory" \| "strict"`；`--mode dev` 默认在内存合成以 `/Game` 为界的 `directory` Policy；支持 Blueprint DataAsset `/Game/..._C`。 | 不再强制要求日常本地开发先手写逐字段 JSON 白名单；CI 保留 `strict` 强制检查。 |
| **记忆系统** | **Project Memory Schema v8**：纯 SQLite 实时有界召回（300ms / 3200 字符）、`memoryHints` 随读附带（纯只读不改盘）、业务 `aliases`、`Source/...` 锚点、`ue-agent memory maintain`。 | 移除了 `memory_mount`、向量 Embedding 回填、`memory_l0` / `distill` / `preflight` 等离线重组件；v4–v7 旧库无损迁移（含 v6/v7 完整性校验）。 |
| **Live Overlay** | `LiveAssetOverlay` 覆盖 `Blueprint`、`DataTable`、`DataAsset`（含 `/Game/..._C`）与 `MaterialInstanceConstant`，并在显式 Save 后自动刷新与失效相关记忆。 | 从仅覆盖蓝图扩展至常用数据与材质资产，减少“改完立即查不到最新值”的幻觉。 |

---

## 二、能力矩阵与可用边界

| 能力领域 | 当前状态 | 关键边界与前置要求 |
|---|---|---|
| **SQLite 只读索引与检索** | **可用（R0）** | 依赖 `RunAssetCatalog` / `RunCodeKnowledge` / `RunReflectionExport` 导出的 `.data/ue_agent_kit.sqlite3`；无索引时也可用 `--pure-live` 或 `--mode dev` 启动。 |
| **C++ 代码与反射索引** | **可用（R0）** | 解析 `Source/` 与 UE 反射导出；仅做静态继承/包含/实现与符号检索，不宣称全量 Clang AST 或运行时分派。 |
| **Live Editor 读取与行为** | **可用（R0）** | 支持编辑器状态、选区、打开/脏资产、编译蓝图、Asset/Folder 校验、运行指定 Automation Test 与 `LiveAssetOverlay`。 |
| **PIE 运行期诊断** | **可用（严格只读，R0）** | `ue_pie` 支持 Server/Client World、Actor、Transform、NetRole、组件与受限标量（含声明类来源）；**不支持启动/停止 PIE 或注入输入/改值**。 |
| **DataTable / DataAsset / 材质 / 蓝图属性** | **可用（需启用写入，R1/R2）** | `ue_set_property`、`ue_asset_property`、`ue_datatable`、`ue_live_write`、`ue_set_niagara_module_input`；在 Editor 原子事务内执行，**不自动 Save**。 |
| **显式 Save 与独立验证** | **可用（R3）** | 顶层 `ue_save_asset`（默认 `verification_mode="resident"` 不拉起子进程）与 `ue_change_set` 检验点；单包备份、恢复点与按需独立进程验证。 |
| **蓝图结构编辑与自动布局** | **需开启开关（R0/R2/R3）** | 统一工程开关 `[UEAgentKit] BlueprintStructuralEdit=True`（向后兼容旧 `ExperimentalGraphPatchEdit`/`ExperimentalNodeSpawn`）；`--mode dev` 默认启用蓝图结构编辑。通过 `ue_blueprint_edit` Facade 与原子 Patch 支持连续多轮脏包编辑、高频 K2 节点（宏/Make&BreakStruct/Select/Promotable/Knot/Latent/WorldContext）、自定义与继承事件、全类型与容器变量、函数/局部变量、SCS 组件树与蓝图接口。 |
| **地图 / World Partition / Level Instance / DataLayer / HLOD / Actor 编辑（P0-A + P0-B）** | **需开启开关（R0/R3）** | `ue_world`（R0，常开只读）支持地图与子关卡引用、WorldSettings、World Partition（双适配 `RuntimeHashSet`/`RuntimeSpatialHash` 及 Cell/ActorDesc 分布）、Level Instance 嵌套与流送冲突、DataLayer、HLOD 层级及已加载/未加载 Actor 与 Component 多条件查询；`ue_world_edit` 需工程开启 `[UEAgentKit] WorldStructuralEdit=True`，支持 WorldSettings、WP 流送与分区、Level Instance（含未加载实例 `Embedded`↔`Standalone` 切换）、HLOD Layer、跨图批量配置、地图创建/复制（含 OFPA）/开关、Actor & Component 批量读写（含未加载 External Actor 钉住与保存后释放）、DataLayer 增删改与归属分配、经典 Sublevel 管理（均支持 `dry_run` 预览与原子事务，绝不自动 Save）及显式 R3 保存（`save_map` 需 Preview 确认码）。 |
| **Project Memory v8** | **可用（R0/R1）** | 需 `--enable-project-memory`（或 `--mode read|live`）与有效索引构建出的 `projectKey`；支持 Knowledge Web UI 本地只读浏览。 |
| **Perforce 协作辅助** | **可用（需启用源控，R0/R3）** | 支持只读状态/变更列表查看、按需准备写入与受限纯文本冲突解决；**P4 submit / revert / delete 与二进制 `.uasset`/`.umap` resolve 永远由人执行**。 |

---

## 三、启动预设与诊断工具

- **`ue-agent doctor`**：只读一键体检 7 项环境状态（Python/FTS5、资产索引库、记忆库、工程与插件双模块、`LiveEditorBridge` 连通性、`DefaultEngine.ini` 与 `WritePolicy`）。
- **`ue-agent-mcp.py --mode` 预设**：
  - `--mode read`：索引检索 + Project Memory（`tool_profile="read"`）。
  - `--mode live`：索引检索 + Project Memory + Live Editor 只读与 PIE（`tool_profile="live"`）。
  - `--mode dev`：Live Editor + 原子内存读写 + 显式 Save，可选 `--allow-root` 指定 `/Game/...` 授权根目录（默认 `/Game`），无需预先配置 `--policy` 与 `--engine-root`（除非开启 `--enable-subprocess-workflow`）。
  - `--mode ci`：受控自动化模式；若显式传入 `--policy`，强制校验 `policyMode == "strict"`。
  - `--pure-live`：零 SQLite、零索引纯实时只读模式，仅暴露固定 16 个 Live 只读工具。

---

## 四、已知范围限制与版本口径

- **引擎与平台**：已验证基线为 **UE 5.6 / Windows x64**（编辑器需提前启用 `UEAgentKit` 插件并打开目标工程才可建立 Live Bridge）；UE 5.7 保持源码向前兼容，**未在 UE 5.7 实测前不宣称支持认证**。
- **不涵盖内容**：通用关卡（Level）世界大纲任意批量建模、Material/Niagara 图节点拓扑重构、任意 UObject 方法反射、任意 Python/Shell/Console 执行。
- **独立校验**：当开启 `SubprocessWorkflow=True`（INI）+ `--enable-subprocess-workflow` 时，可通过 `ue_save_asset(..., verification_mode="immediate")` 或 `ue_live_write(action="verify")` 启动独立 UE 进程重载校验；日常开发默认使用 `resident` 常驻校验以节省重启耗时。

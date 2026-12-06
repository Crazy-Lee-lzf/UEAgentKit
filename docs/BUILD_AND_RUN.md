# 构建、导出与运行手册

> **TL;DR（三句话看懂）**
> 1. **双模块编译**：`BuildPluginDirect.cmd` 会为目标 UE 5.6 / 5.7 工程编译出 `UEAgentKitEditor`（生产运行）与 `UEAgentKitEditorTests`（自动化测试）两枚 DLL（已在 UE 5.6.1 与 UE 5.7.4 / Windows x64 实测通过）。
> 2. **三件套命令**：`setup_python.cmd -WithMcp` 装 Python 环境、`ue-agent.py doctor` 做 7 项只读体检、`RunMcp.cmd -Mode dev` 或 `ue-agent-mcp.py --mode ...` 启动服务。
> 3. **离线只读分离**：离线 Commandlet 仅保留只读导出（`AssetCatalogExport` / `BlueprintContextExport` / `ReflectionExport`）；旧的离线写盘脚本 `RunPatch.*` / `RunRollback.*` 已全部移除。

[快速上手](AGENT_QUICKSTART.md) · [MCP 工具目录](TOOL_CATALOG.md) · [项目级配置](PROJECT_LEVEL_CONFIG.md)

---

## 一、环境与版本要求

| 组件 | 当前要求 / 基线 | 说明 |
|---|---|---|
| **操作系统** | Windows x64 | 脚本与插件均在 Win64 下验证 |
| **Unreal Engine** | **UE 5.6 / 5.7（已验证基线）** | 已在 **UE 5.6.1** 与 **UE 5.7.4** / Windows x64 完成构建与自动化测试 |
| **Python** | **3.11 – 3.14** | 需支持 SQLite FTS5；使用 `scripts\setup_python.cmd -WithMcp` 初始化 `.venv` |
| **构建工具链** | Visual Studio 2022 + MSVC | 仅编译插件 C++ 时需要；纯查询索引可脱离 VS |

---

## 二、安装、构建与体检（日常必跑）

### 1. 初始化 Python 环境

```powershell
scripts\setup_python.cmd -WithMcp
```

### 2. 编译插件（双模块）

Direct Build 仅编译 `UEAgentKit` 插件自身的两个 Editor 模块，不触发全量引擎重编：

```powershell
scripts\BuildPluginDirect.cmd -EngineRoot "<UE_5.6_OR_5.7>"
```

预期产物位于插件输出目录下：
- `UnrealEditor-UEAgentKitEditor.dll`（运行期 Live Bridge、只读查询、资产/蓝图/DataTable/材质/Niagara 编辑与导出 Commandlet）
- `UnrealEditor-UEAgentKitEditorTests.dll`（纯 C++ Automation Tests，与生产逻辑解耦）

若需打包独立可分发插件副本或挂载到工程 `Plugins/UEAgentKit`：
- 安装到工程或引擎：`scripts\InstallProjectPlugin.cmd` / `scripts\InstallEnginePlugin.cmd`
- 在 `.uproject` 启停插件：`scripts\EnableProjectPlugin.cmd` / `scripts\DisableProjectPlugin.cmd`

### 3. 一键环境自检（`ue-agent doctor`）

```powershell
.venv\Scripts\python.exe scripts\ue-agent.py doctor `
  --project "<PROJECT_ROOT>\ProjectName.uproject" `
  --engine-root "<UE_5.6>"
```

`doctor` 为**纯只读诊断**，依次核对以下 7 项并在异常项中给出 `fix` 修复建议：
1. `python_sqlite`（Python 版本与 SQLite FTS5 可用性）
2. `index_database`（资产/代码 SQLite 索引库存在性与 Schema v2 状态）
3. `memory_database`（Project Memory v8 库状态与工程绑定）
4. `project_and_plugin`（`.uproject` 启用状态与双模块 DLL 完整性）
5. `live_editor_bridge`（`localhost` Bridge 握手端口与运行中 Editor 状态）
6. `default_engine_ini`（`[UEAgentKit]` 下各开关是否一致）
7. `policy`（自动解析到的 `WritePolicy` 或 `--policy` 文件校验）

---

## 三、构建只读索引与导出资产（按需）

如果只做 `--pure-live` 或轻量 `--mode dev`（不需要历史记忆、全局引用搜索与影响面分析），可跳过本节。若启用 Project Memory、跨资产影响面分析或 `strict` CI 模式，请构建 `.data\ue_agent_kit.sqlite3`：

```powershell
# 1. 只读导出项目资产目录（AssetCatalogExport）
scripts\RunAssetCatalog.cmd `
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" `
  -EngineRoot "<UE_5.6>" `
  -Root /Game

# 2. 导入到不可变 SQLite Schema v2 索引库
.venv\Scripts\python.exe scripts\ue-agent.py index build Output\AssetCatalog `
  --project-key ProjectName `
  --database .data\ue_agent_kit.sqlite3

# 3. 索引 C++ Source/ 与 Unreal 反射导出（ReflectionExport）
scripts\RunCodeKnowledge.cmd `
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" `
  -EngineRoot "<UE_5.6>"

# 可选：若只要深入导出某目录蓝图图结构与引脚详情
scripts\RunExport.cmd `
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" `
  -EngineRoot "<UE_5.6>" `
  -Root /Game/Blueprints `
  -Profile logic
```

校验导出完整性：

```powershell
.venv\Scripts\python.exe scripts\ValidateExport.py --output Output\AssetCatalog
.venv\Scripts\python.exe scripts\ue-agent.py index stats --database .data\ue_agent_kit.sqlite3
```

---

## 四、启动 MCP Server

### 方式 1：使用 `--mode` 预设（推荐）

| 模式 | 命令行等价组合 | 典型场景 |
|---|---|---|
| `--mode read` | 开启 Memory + `tool_profile=read` | 离线分析代码、资产引用与项目知识库 |
| `--mode live` | 开启 Memory + Live Bridge + `tool_profile=live` | 连上打开的 Editor 读状态、查 PIE 与 Live Overlay |
| `--mode dev` | 开启 Live Bridge + Write + Commit + 内存合成 `directory` Policy + `tool_profile=live-write` | 日常本地开发闭环，支持 `--allow-root /Game/SubDir` 收窄目录 |
| `--mode ci` | 根据显式开关选工具集，且若传 `--policy` 则要求 `policyMode == "strict"` | 受控自动化 / 严格白名单验证 |

```powershell
# 推荐：PowerShell / CMD 包装脚本（需先跑过 setup_python.cmd -WithMcp）
scripts\RunMcp.cmd -Mode dev -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" -AllowRoot /Game

# 或直接用 venv python（支持全部完整开关，包括 --enable-source-control / 实验性开关）
.venv\Scripts\python.exe scripts\ue-agent-mcp.py `
  --mode dev `
  --project "<PROJECT_ROOT>\ProjectName.uproject" `
  --allow-root /Game `
  --database .data\ue_agent_kit.sqlite3 `
  --enable-project-memory
```

> 使用 `--check` 可在不动进程的情况下校验参数并输出当前模式配置 JSON。
> 若需启用 Perforce 辅助工具或实验性蓝图图修改，请直接通过 `ue-agent-mcp.py` 传入 `--enable-source-control`、`--enable-experimental-graphpatch-edit` 或 `--enable-experimental-graph-layout-apply`（后两者还须在工程 `[UEAgentKit]` INI 中开启）。

---

## 五、`ue-agent` CLI 常用命令速查

| 命令 | 作用 |
|---|---|
| `ue-agent doctor --project <uproject>` | 7 项只读环境自检 |
| `ue-agent index build <export> --database <db>` | 导入只读导出生成 SQLite 索引（加 `--rebuild` 升级老库） |
| `ue-agent index code <project_root> --database <db>` | 仅刷新 `Source/` C++ 符号索引 |
| `ue-agent index reflection <reflection_dir> --database <db>` | 导入 `ReflectionExport` 结果 |
| `ue-agent search assets <query>` / `search symbols <query>` | CLI 查询资产与符号 |
| `ue-agent asset <asset_path>` / `references` | CLI 查看资产明细与静态引用边 |
| `ue-agent memory status\|search\|get\|list\|confirm\|resolve\|validate\|export` | 查询、确认、修订校验与审计导出 Project Memory |
| `ue-agent memory alias set\|list\|delete` | 管理项目业务别名（例如 `盔甲 -> Genmech`） |
| `ue-agent memory maintain [--index-database <db>] [--archive-task-days 30] [--dry-run]` | 归档陈旧任务记录、按需校对修订并输出记忆健康指标 |
| `ue-agent knowledge-view [--database <db>] [--memory-database <mdb>]` | 启动本地只读 Knowledge Web UI（仅监听 `127.0.0.1`） |
| `ue-agent source-control status <paths...>` | 只读查看 Perforce 状态（最多 16 条精确路径） |
| `py -3.12 scripts\hlod_build.py --engine-root <UE> --project <uproject> --maps <map...>` | 独立编排离线 `WorldPartitionBuilderCommandlet` HLOD 构建（支持多图队列、按层构建、断点续跑、内存门禁与 5 阶段日志解析，永传 `-SkipSubmit -nop4`） |

---

## 六、常见故障排查

| 现象 | 原因与处理 |
|---|---|
| **`Live Editor Bridge unavailable`** | 先用目标工程启动 UE 5.6 Editor 并确认 `UEAgentKit` 插件已启用；运行 `ue-agent doctor` 检查握手端口与工程路径是否一致。 |
| **`--mode dev` 加 `--enable-project-memory` 启动报缺索引** | `--mode dev` 本身不需要索引，但开启 Project Memory 需要固定索引中的 `projectKey`；请先导出并运行 `ue-agent index build`。 |
| **`ue_patch` 返回 `revision-export-required`** | `--mode dev` 未传 `--revision-export` 时，Bridge 原生写工具可用，`ue_patch` 会拒绝；日常改值优先用 `ue_set_property` / `ue_asset_property` / `ue_datatable`。 |
| **需要独立子进程验证（`verification_mode="immediate"`）报受阻** | 检查服务端是否传了 `--enable-subprocess-workflow` 且目标工程 `Config/DefaultEngine.ini` 包含 `[UEAgentKit]` `SubprocessWorkflow=True`；日常开发保持默认 `resident` 即可。 |
| **出现编码 / CRLF 格式报错** | 本仓库所有受跟踪文本文件采用 UTF-8 无 BOM + CRLF，提交前检查 `git diff --check`。 |

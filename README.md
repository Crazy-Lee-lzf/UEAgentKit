# UE Agent Kit

**让 AI Coding Agent 真正看懂、查准、并在安全边界内修改 Unreal Engine 工程。**

[English](README_EN.md) · [0.10.0 发布说明](docs/RELEASE_0.10.0.md) · [5 分钟快速上手](docs/AGENT_QUICKSTART.md) · [MCP 工具目录](docs/TOOL_CATALOG.md) · [文档导航](docs/README.md)

当前版本 **0.10.0** · 验证基线：**Unreal Engine 5.6 / 5.7（已于 UE 5.6.1 与 UE 5.7.4 / Windows x64 构建与自动化测试通过） · Python 3.11–3.14** · [MIT License](LICENSE)

> **0.11.0 预览分支说明**：本分支在 `0.10.0` 基线上新增了 **World Partition / 关卡 / HLOD 全链路能力（P0+P1：`ue_world`、`ue_world_edit` 与独立 Commandlet 编排脚本 `scripts/hlod_build.py`）** 及蓝图结构编辑 B1–B4；版本号仍保持 `0.10.0` 待正式发版统一升级。完整工具与契约以 [`docs/TOOL_CATALOG.md`](docs/TOOL_CATALOG.md)、[`spec/`](spec/) 与运行期 `ue_get_capabilities` 为准。

---

## 为什么需要 UE Agent Kit？

现代 AI Coding Agent（Claude Code、Codex、Cursor、Antigravity）很擅长读写 C++ 源码，但面对 Unreal Engine 工程时往往“半盲”：

- `.uasset` 是二进制文件，Agent 看不见蓝图节点连线、DataTable 行值、DataAsset 引用或材质参数；
- 静态 grep 找不到跨蓝图/资产/C++ 的真实引用链，也读不到运行中 Editor 的未保存状态、编译报错和 PIE 运行态；
- 通用脚本执行或无约束改盘风险过高，一次误操作可能污染几十个二进制包且无法回滚。

**UE Agent Kit** 用一套 **本地 MCP Server（Python）+ 双模块 UE Editor 插件（C++）** 补齐这块短板——把资产、蓝图、C++ 符号、实时编辑器状态和项目记忆整合成有界、可校验、可 Undo 的开发闭环。

---

## 核心架构：三源融合

```text
  AI Coding Agent (Claude Code / Codex / Cursor / Antigravity)
        │  MCP over stdio（按 --mode / --tool-profile 按需裁剪工具面）
        ▼
  UE Agent Kit MCP Server (Python)
   ├── 冷层 · 静态索引     SQLite FTS5 + 只读导出（资产/蓝图/C++/反射/反向引用）
   ├── 温层 · Project Memory v8  实时有界召回（300ms / 3200 字符）+ 业务别名 + 只读 Hints
   └── 热层 · Live Editor Bridge  localhost TCP 连接运行中 Editor（实时观测 / PIE 只读 / 事务写入）
        │
        ▼
  Unreal Engine 5.6 / 5.7 Editor Plugin
   ├── UEAgentKitEditor       生产运行期模块（Live Bridge / 只读诊断 / World & HLOD / 原子写入 / 只读导出 Commandlet）
   └── UEAgentKitEditorTests  独立纯 C++ Automation Test 模块（与运行期解耦）
```

---

## 3 分钟快速开始

### 1. 安装依赖并编译插件

```powershell
# 创建 Python 3.11–3.14 虚拟环境并安装 MCP 依赖
scripts\setup_python.cmd -WithMcp

# 编译双模块插件（支持 UE 5.6 或 UE 5.7，产出 UEAgentKitEditor + UEAgentKitEditorTests）
scripts\BuildPluginDirect.cmd -EngineRoot "<UE_5.6_OR_5.7>"
```

### 2. 在目标工程启用插件并跑一键体检

将编译产物安装到目标工程 `Plugins/UEAgentKit`（可使用 `scripts\InstallProjectPlugin.cmd` + `scripts\EnableProjectPlugin.cmd`），打开 UE Editor，然后执行只读体检：

```powershell
.venv\Scripts\python.exe scripts\ue-agent.py doctor --project "<PROJECT_ROOT>\ProjectName.uproject"
```

`doctor` 会依次检查 Python/FTS5、索引库、记忆库、`.uproject` 与双模块 DLL、Live Editor Bridge、`DefaultEngine.ini` 及 `WritePolicy`，并给出精确的 `fix` 修复指引。

### 3. 启动 MCP Server（按场景选 `--mode`）

```powershell
# 日常本地开发（推荐）：Live 读写 + 原子 Undo + 显式 Save，零离线配置即可启动
scripts\RunMcp.cmd -Mode dev -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" -AllowRoot /Game
```

| 模式 | 典型场景 | 关键特征 |
|---|---|---|
| `--mode dev` | **个人日常本地开发** | 启用 Live Editor + 原子内存改值 + 显式 Save；内存自动合成 `/Game` 目录级 Policy，**不要求先建离线索引** |
| `--mode live` | **日常只读观察 + PIE 诊断** | 索引检索 + Project Memory v8 + Live Editor 只读与 PIE 检查，完全不暴露写入工具 |
| `--mode read` | **无 Editor 离线检索与记忆** | 仅暴露 SQLite 索引检索、影响面分析与 Project Memory v8 |
| `--mode ci` | **自动化 / 严格审批环境** | 强制要求 `policyMode: "strict"` 逐字段白名单 Policy |
| `--pure-live` | **零索引极速接入** | 不依赖任何 SQLite 文件，固定暴露 16 个纯实时只读 + PIE 工具 |

> 需要跨会话持久化知识（`--enable-project-memory`）或全局引用/影响面分析时，按 [构建与运行手册](docs/BUILD_AND_RUN.md) 执行一次只读导出与 `ue-agent.py index build` 即可。

---

## 它现在能做什么？

| 领域 | 核心能力 |
|---|---|
| **资产与代码全局检索** | 资产目录、蓝图 Graph/Node/Pin/变量读写、DataTable/DataAsset/Material/Mesh/Niagara 专用读取、C++ 源码与 UE 反射索引、正反向引用与变更影响面分析 |
| **实时编辑器与 Live Overlay** | 当前选区、打开/脏资产、编译蓝图与报错读取、资产/目录校验、精确名称 Automation Test；`LiveAssetOverlay` 自动融合 Blueprint / DataTable / DataAsset / MaterialInstance 的实时内存状态 |
| **PIE 运行期诊断（只读）** | 聚合工具 `ue_pie`：查看 Server/Client World、分页检索 Actor、检查组件/Transform/NetRole 与任意反射 `UPROPERTY`（含声明类来源与引用链逐跳查看） |
| **受控 Live 单轨写入** | 蓝图默认值 / 组件属性 / Pin 默认值、DataAsset 标量/引用/结构化属性（支持 `/Game/..._C`）、DataTable 增删改重命名行、材质实例参数、Niagara Local 输入、多资产批量事务与整批恢复 |
| **World Partition 与 HLOD（0.11.0-preview）** | `ue_world` 只读巡检（地图、WP 网格/Cell、OFPA 未加载 Actor、DataLayer、LevelInstance、多级 HLOD 覆盖率与空壳/失效引用/跨格合并诊断）；`ue_world_edit` 事务化编辑地图/Actor/组件/DataLayer/LevelInstance/WP/多级 HLODLayer 与显式 `save_map`；独立 CLI `scripts/hlod_build.py` 编排多图/分层 HLOD Commandlet 构建、内存门禁与断点续跑 |
| **蓝图结构编辑（0.11.0-preview）** | 统一工程门禁 `[UEAgentKit] BlueprintStructuralEdit=True`（`--mode dev` 默认启用，向后兼容旧实验开关）：通过 `ue_blueprint_edit` 与原子 Patch 支持连续多轮脏包编辑、高频 K2 节点/事件/全类型与容器变量、函数与局部变量、Actor SCS 组件树与蓝图接口，以及可控布局 Apply |
| **Project Memory v8** | 零向量/零外挂的纯 SQLite 实时记忆：任务上下文 300ms 有界召回、关键 Read 工具随读附带只读 `memoryHints`、中文/业务别名 `aliases`、C++ `Source/...` 修订锚点、`ue-agent memory maintain` 与本地 Knowledge Web UI |
| **Perforce 协作辅助（opt-in）** | 只读状态/CL/锁检查、精确 `p4 edit`、建 CL、受限纯文本 `resolve -am`（永不代执行 `submit` / `revert` / `delete` 或二进制 resolve） |

---

## 安全模型：R0–R3 风险分级与永久边界

UE Agent Kit 将全部 **69 个对外 MCP 工具**（含 12 个领域聚合 Facade，其中 10 个替代了 52 个旧碎片单动词工具，另新增 `ue_world` / `ue_world_edit`）按 4 级风险声明在 `ue_get_capabilities` 中：

| 风险级别 | 数量 | 覆盖范围 | 执行期保护 |
|---|---:|---|---|
| **R0（只读 / 诊断）** | 51 | 检索、影响面、PIE、`ue_world`、Live 状态、编译蓝图、资产校验、`ue_memory` | 有界分页，不修改工程文件（仅 `ue_memory(action="get")` 记录记忆库使用计数） |
| **R1（单资产内存改值 / 记忆写入）** | 4 | `ue_set_property`、`ue_asset_property`、`ue_set_niagara_module_input`、`ue_memory_write` | 写开关 + `WritePolicy`（`directory` / `strict`）作用域校验 + 原子 `FScopedTransaction` 可 Undo，**不自动 Save** |
| **R2（结构变更 / 批量 / 快照）** | 5 | `ue_datatable`、`ue_live_write`、`ue_patch`、实验性图/布局 Apply | 有界领域 Operation + 整批回滚或双实验门禁，**不自动 Save** |
| **R3（显式 Save / 结构编辑 / 源控准备）** | 9 | `ue_save_asset`、`ue_blueprint_edit`、`ue_world_edit`、`ue_change_set`、实验性 Save、`ue_source_control_prepare_*` / `resolve_text` | 一次性收据 + 精确确认短语 + 单包备份恢复点 + Post-Save Overlay 刷新与精准记忆失效 |

**永久禁止项（绝不为便利放宽）**：
- 不提供任意 UObject 反射方法调用，不提供任意 Python / Shell / UE Console 执行；
- 拒绝写入 `/Engine`、只读插件内容或跨工程资产；
- 绝不自动 `Save All`，且已彻底移除离线改写 `.uasset` 的 Commandlet；
- Perforce `submit` / `revert` / `delete` 与 `.uasset`/`.umap` 二进制冲突裁决永远由人执行。

---

## 文档导航

| 主题 | 文档 |
|---|---|
| **首次接入与快速上手** | [AI Agent 快速上手](docs/AGENT_QUICKSTART.md) · [构建与运行手册](docs/BUILD_AND_RUN.md) |
| **能力边界与工具参考** | [0.10.0 发布说明](docs/RELEASE_0.10.0.md) · [当前能力状态](docs/PROJECT_STATUS.md) · [MCP 工具目录](docs/TOOL_CATALOG.md) |
| **日常开发与蓝图实践** | [开发者日常工作流](docs/DEVELOPER_WORKFLOWS.md) · [Blueprint 端到端用法](docs/BLUEPRINT_AGENT_E2E_USAGE.md) · [AI 使用手册](docs/AI_USAGE.md) |
| **记忆、索引与安全配置** | [Project Memory v8 架构](docs/MEMORY_ARCHITECTURE.md) · [项目级配置与 Policy](docs/PROJECT_LEVEL_CONFIG.md) · [查询模式与 Live Overlay](docs/QUERY_MODES_OFFLINE_LIVE_AUTO.md) |
| **机器契约与演进路线** | [MCP Server 规范](spec/MCP_SERVER.md) · [路线图](docs/ROADMAP.md) · [完整变更日志](CHANGELOG.md) · [全部文档索引](docs/README.md) |

---

## 仓库贡献者自检

```powershell
py -3.12 -m ruff check src tests scripts benchmarks
py -3.12 -m pytest tests/python -q
py -3.12 scripts\ValidateRelease.py --expected-version 0.10.0 --require-release-docs --skip-tests
```

UE Agent Kit 基于 [MIT License](LICENSE) 开源，是独立社区项目，与 Epic Games, Inc. 无隶属、赞助或背书关系。Unreal 与 Unreal Engine 是 Epic Games, Inc. 的商标或注册商标。

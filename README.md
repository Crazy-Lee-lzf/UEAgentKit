# UE Agent Kit

> **TL;DR（三句话看懂）**
> 1. **定位**：面向 **Agent + Unreal Engine 完整日常开发闭环** 的本地 MCP Server 与双模块 UE 编辑器插件（覆盖资产、蓝图、DataTable、DataAsset、Material Instance、C++ 代码索引与 Project Memory；PIE 保持只读诊断）。
> 2. **安全模型**：所有操作按 **R0–R3 风险分级**管控——默认只读、仅允许授权 `/Game/` 目录写入、Editor 内存在原子 `FScopedTransaction` 中可 Undo、**绝不自动 Save**、Save 与 P4 交付显式可控。
> 3. **开箱即用**：提供 `--mode read|live|dev|ci` 一键预设、`ue-agent doctor` 环境诊断与精简后的 **67 个 MCP 工具**（含 10 个聚合 Facade，默认档位按需暴露）。

[English README](README_EN.md) · [文档总导航](docs/README.md) · [5 分钟快速上手](docs/AGENT_QUICKSTART.md) · [工具目录](docs/TOOL_CATALOG.md)

当前版本 **0.9.0**（版本基线以 `pyproject.toml` 与 `Plugin/UEAgentKit/UEAgentKit.uplugin` 为准；当前代码库已整合 0.10 架构精简与实时闭环能力，未作发布决策前保持 `0.9.0` 版本号）。

- **验证基线**：Unreal Engine 5.6 / Windows x64 / Python 3.11–3.14
- **向前兼容**：C++ 插件源码保持对 Unreal Engine 5.7 的向前兼容设计（**尚未在 UE 5.7 实测验收**，请勿宣称已通过 5.7 验证）

---

## 我想做什么？（场景直达）

| 你的目标 | 推荐模式 / 命令 | 下一步阅读 |
|---|---|---|
| **先查项目环境是否就绪** | `.venv\Scripts\python.exe scripts\ue-agent.py doctor --project "<PROJECT_ROOT>\ProjectName.uproject"` | [构建与运行](docs/BUILD_AND_RUN.md) |
| **日常本地开发（Live 读写 + Undo + 显式 Save）** | `scripts\ue-agent-mcp.py --mode dev --project "<PROJECT_ROOT>\ProjectName.uproject" --allow-root /Game` | [AI Agent 快速上手](docs/AGENT_QUICKSTART.md) |
| **只看实时编辑器与 PIE（无需索引）** | `scripts\ue-agent-mcp.py --pure-live --enable-live-editor --project "<PROJECT_ROOT>\ProjectName.uproject"` | [查询模式与 Live Overlay](docs/QUERY_MODES_OFFLINE_LIVE_AUTO.md) |
| **只读索引检索 + Project Memory** | `scripts\ue-agent-mcp.py --mode read --database ".data\ue_agent_kit.sqlite3"` | [Project Memory 架构](docs/MEMORY_ARCHITECTURE.md) |
| **严格受控 CI / 逐字段白名单写入** | `scripts\ue-agent-mcp.py --mode ci --enable-write-tools --policy "<STRICT_POLICY_JSON>" ...` | [项目级配置与 Policy](docs/PROJECT_LEVEL_CONFIG.md) |
| **浏览全部 MCP 工具与能力边界** | 调用只读工具 `ue_get_capabilities` | [MCP 工具目录](docs/TOOL_CATALOG.md) |

---

## 3 分钟快速开始

```powershell
# 1. 创建 Python 虚拟环境并安装依赖（含 MCP）
scripts\setup_python.cmd -WithMcp

# 2. 编译双模块 Editor 插件（输出 UEAgentKitEditor + UEAgentKitEditorTests）
scripts\BuildPluginDirect.cmd -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" -EngineRoot "<UE_5.6>"

# 3. 在工程启用插件并运行只读体检（验证 Python / SQLite / 插件 / Live Bridge / INI / Policy）
.venv\Scripts\python.exe scripts\ue-agent.py doctor --project "<PROJECT_ROOT>\ProjectName.uproject"

# 4. 启动日常开发模式 MCP Server（先打开对应的 UE 编辑器实例）
scripts\RunMcp.cmd -Mode dev -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" -AllowRoot /Game
```

> 说明：`--mode dev` 默认启用 Live Editor、原子内存修改与显式 Save，并在内存中合成以 `/Game` 为作用域的 `directory` Policy；**不要求预先构建离线 SQLite 资产索引或 Revision Export**。若同时需要跨 Session 持久化知识（`--enable-project-memory`），请先导出资产目录并用 `ue-agent.py index build` 构建 `.data\ue_agent_kit.sqlite3`（见 [构建与运行](docs/BUILD_AND_RUN.md)）。

---

## 架构与安全模型一览

```text
  MCP Client (Claude Code / Codex / Cursor / Antigravity)
        │  stdio (工具集按 --tool-profile / --mode 裁剪，支持 ue_get_capabilities 自省)
        ▼
  Python MCP Server (ue-agent-mcp.py)
   ├── [R0] 查询与上下文   SQLite 索引 (FTS5) + LiveAssetOverlay + Task Context + Impact/Diff/Trust
   ├── [R0/R1] Project Memory v8   实时有界召回 + Read Piggyback Hints + 业务别名 + 维护工具
   └── [R1/R2/R3] 写/保存/源控     WritePolicy (directory|strict) -> Live Editor Bridge (TCP) -> Save/Backup
        │
        ▼  仅在显式开启 --enable-subprocess-workflow + DefaultEngine.ini 时可选调用只读导出/独立验证进程
  UE 5.6 Editor Plugin
   ├── UEAgentKitEditor        Live Bridge + Asset/Blueprint/DataTable/Material/Niagara + PIE 只读 + 只读导出 Commandlet
   └── UEAgentKitEditorTests   纯原生自动化测试模块（不随生产运行加载）
```

### R0–R3 风险分级与不可突破边界

| 风险级别 | 代表能力 | 关键约束与保护 |
|---|---|---|
| **R0（只读 / 诊断）** | `ue_search`、`ue_get_asset`、`ue_get_task_context`、`ue_pie`、`ue_inspect_asset_live`、`ue_compile_blueprint`、`ue_validate_*`、`ue_memory` | 有界分页、不落盘修改；PIE 运行期严格只读。 |
| **R1（单资产内存改值 / 记忆写入）** | `ue_set_property`、`ue_asset_property`、`ue_set_niagara_module_input`、`ue_memory_write`、`ue_patch` | `directory` 或 `strict` Policy 作用域保护 + Editor `FScopedTransaction` 原子事务（可精准 Undo）+ 自动回读校验 + **不自动 Save**。 |
| **R2（结构变更 / 批量内存修改）** | `ue_datatable`、`ue_live_write`、`ue_apply_blueprint_patch_experimental`、`ue_apply_blueprint_graph_layout_experimental` | 显式注册的有界领域 Operation，带 Preview/Apply、整批回滚或实验性双门禁保护，**仍不自动 Save**。 |
| **R3（显式 Save / 源控准备）** | `ue_save_asset`、`ue_blueprint_edit(action="save")`、`ue_change_set`、`ue_source_control_prepare_*` / `resolve_text` | 需要一次性收据 + 精确确认短语 + 备份恢复点 + 按需验证（`resident` / `checkpoint` / `immediate`）；P4 `submit` / `revert` / `delete` 与二进制 resolve 永远由人执行。 |

**永久禁止项**：不提供任意 UObject 反射调用、任意 Python / Shell / 控制台命令执行、跨工程路径参数选择、Engine/只读插件内容写入或全盘 `Save All`；已彻底移除离线写盘 Commandlet（`AssetPatchCommandlet`、`BlueprintPatchCommandlet`）与专用动画算法族。

---

## 核心文档地图

| 文档 | 用途 |
|---|---|
| [docs/README.md](docs/README.md) | 按角色与主题组织的完整文档导航 |
| [docs/AGENT_QUICKSTART.md](docs/AGENT_QUICKSTART.md) | 客户端接入配置、`--mode` 预设选择与首个开发闭环 |
| [docs/PROJECT_STATUS.md](docs/PROJECT_STATUS.md) | 当前版本事实能力、已移除组件说明与验证范围 |
| [docs/TOOL_CATALOG.md](docs/TOOL_CATALOG.md) | 全部 67 个 MCP 工具、10 个聚合 Facade、档位矩阵与安全调用规则 |
| [docs/BUILD_AND_RUN.md](docs/BUILD_AND_RUN.md) | 双模块插件编译、索引构建、`ue-agent` CLI 与故障排查 |
| [docs/MEMORY_ARCHITECTURE.md](docs/MEMORY_ARCHITECTURE.md) | Project Memory v8 实时召回、别名、防膨胀维护与修订锚点 |
| [docs/DEVELOPER_WORKFLOWS.md](docs/DEVELOPER_WORKFLOWS.md) | 蓝图/DataTable/DataAsset/材质/C++/PIE/P4 日常工作流示例 |
| [docs/PROJECT_LEVEL_CONFIG.md](docs/PROJECT_LEVEL_CONFIG.md) | `directory` vs `strict` Policy、自动解析 manifest 与项目 INI 开关 |
| [docs/ROADMAP.md](docs/ROADMAP.md) | 当前架构演进阶段、待验证重点与长期非目标 |
| [spec/MCP_SERVER.md](spec/MCP_SERVER.md) | 机器契约索引（MCP、Bridge、Patch Schema、Memory v8、Freshness） |

---

## 开发与校验（仓库贡献者）

```powershell
py -3.12 -m ruff check src tests scripts
py -3.12 -m pytest tests/python -q
py -3.12 scripts\ValidateRelease.py --expected-version 0.9.0 --require-release-docs --skip-tests
```

详见 [CHANGELOG.md](CHANGELOG.md) 与 [0.9.0 发布说明](docs/RELEASE_0.9.0.md)。

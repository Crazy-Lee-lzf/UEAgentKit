# UE Agent Kit 文档导航

> **TL;DR**：这里按**使用场景与读者角色**索引全套公开文档。初次使用先看 **快速入门**，日常开发调工具查 **工具与工作流**，调整安全边界或理解记忆/契约再读 **架构与规范**。

[返回中文 README](../README.md) · [English README](../README_EN.md)

---

## 1. 快速入门（首次部署与体检）

| 文档 | 适合谁 | 核心内容 |
|---|---|---|
| [AI Agent 快速上手（中文）](AGENT_QUICKSTART.md) | 接入 Claude / Codex / Cursor / Antigravity | `--mode dev` 一键启动、`ue-agent doctor` 体检与首个修改闭环 |
| [Agent Quickstart (EN)](AGENT_QUICKSTART_EN.md) | 英文使用者 / MCP 集成 | Client JSON config、`--mode` presets、read -> edit -> verify -> save |
| [构建、导出与运行手册](BUILD_AND_RUN.md) | 工程配置与引擎构建负责人 | 编译 `UEAgentKitEditor` + `UEAgentKitEditorTests`、只读导出、`ue-agent` CLI |
| [当前版本能力与状态（中文）](PROJECT_STATUS.md) | 评估功能边界与架构现状 | 0.10.0 基线 + 0.11.0-preview（蓝图 B1–B4 / World & HLOD P0+P1）、R0–R3 风险分级、UE 5.6 / 5.7 验证范围 |
| [Project Status (EN)](PROJECT_STATUS_EN.md) | 英文现状总览 | Live single-track architecture、World/HLOD P0+P1、Memory v8、UE 5.6 / 5.7 baseline |

---

## 2. 日常 Agent 使用与工具参考

| 文档 | 适合谁 | 核心内容 |
|---|---|---|
| [MCP 工具目录（TOOL_CATALOG）](TOOL_CATALOG.md) | Agent Prompt 设计 / 安全审批 | 69 个暴露工具、12 个聚合 Facade、5 档 Profile、R0–R3 矩阵与调用守则 |
| [开发者日常工作流（中文）](DEVELOPER_WORKFLOWS.md) | 游戏逻辑 / 美术 / 程序日常协作 | 蓝图改值与图编辑、DataTable、DataAsset、材质、C++、PIE 与 P4 |
| [Developer Workflows (EN)](DEVELOPER_WORKFLOWS_EN.md) | 英文日常场景示例 | End-to-end recipes across Blueprint, Data, C++, PIE, and Perforce |
| [Agent 使用手册（AI_USAGE）](AI_USAGE.md) | 优化 Agent 推理与上下文预算 | `ue_get_task_context`、Read `memoryHints`、`LiveAssetOverlay`、验证证据链 |
| [Blueprint 端到端写入与图编辑（中文）](BLUEPRINT_AGENT_E2E_USAGE.md) | 蓝图节点创建 / 连线 / 布局实验 | `ue_set_property`、`ue_blueprint_edit`、原子 GraphPatch 预览/应用/保存 |
| [Blueprint Agent E2E Usage (EN)](BLUEPRINT_AGENT_E2E_USAGE_EN.md) | 英文蓝图端到端指南 | Property/pin writes + opt-in experimental graph patch & layout apply |

---

## 3. 架构、记忆、配置与策略

| 文档 | 适合谁 | 核心内容 |
|---|---|---|
| [Project Memory 架构（中文）](MEMORY_ARCHITECTURE.md) | 知识库维护与记忆调试 | Schema v8、实时有界召回、`memoryHints`、业务别名、`memory maintain` |
| [Memory Architecture (EN)](MEMORY_ARCHITECTURE_EN.md) | 英文记忆架构文档 | Real-time SQLite recall, `Source/...` anchors, write hygiene, Knowledge Web UI |
| [项目级配置与 WritePolicy](PROJECT_LEVEL_CONFIG.md) | 安全策略配置与自动化集成 | `policyMode: "directory" \| "strict"`、零参数 Policy 解析、INI 开关 |
| [查询模式与 LiveAssetOverlay](QUERY_MODES_OFFLINE_LIVE_AUTO.md) | 理解“磁盘索引 vs 实时内存”融合 | 离线 SQLite、`--pure-live` 与 Blueprint/DataTable/DataAsset/Material Overlay |
| [C++ 代码知识与反射索引](CODE_KNOWLEDGE.md) | 跨蓝图与 C++ 的影响面分析 | `Source/...` 索引、`ReflectionExport` 与 `ue_analyze_change_impact` |
| [跨资产引用与路径安全策略](REFERENCE_POLICY.md) | 引用属性修改安全审校 | `/Game/..._C` 类白名单、`allowedReferenceRoots` 与引用合法性校验 |
| [索引 Schema v2 与 Memory v8 迁移](INDEX_SCHEMA_V2_MIGRATION.md) | 老版本数据库升级 | 索引 `index build --rebuild` 原子切换与 Memory v7 -> v8 无损升级 |
| [路线图（中文）](ROADMAP.md) / [Roadmap (EN)](ROADMAP_EN.md) | 了解演进方向与边界 | 三源融合（Static/Live/Memory）、冷热分层演进与永久安全不变量 |

---

## 4. 机器契约与 Schema（`spec/`）

| 规范文档 | 覆盖范围 |
|---|---|
| [spec/MCP_SERVER.md](../spec/MCP_SERVER.md) | MCP 启动预设、工具裁剪、R0–R3 能力声明与错误契约 |
| [spec/PROJECT_MEMORY.md](../spec/PROJECT_MEMORY.md) | Project Memory Schema v8、实时召回、别名、写入卫生与修订失效 |
| [spec/LIVE_EDITOR_BRIDGE.md](../spec/LIVE_EDITOR_BRIDGE.md) | Live Editor TCP Bridge 方法集、并发/PIE 保护与 Overlay 检查协议 |
| [spec/PATCH_SCHEMA.md](../spec/PATCH_SCHEMA.md) | 16 项 Patch Operation、[`patch.schema.json`](../spec/patch.schema.json) 与 Policy 校验规则 |
| [spec/INDEX_FRESHNESS.md](../spec/INDEX_FRESHNESS.md) | 四态新鲜度判定、Overlay 叠加与显式 Save 后刷新语义 |
| [spec/BACKUP_AND_ROLLBACK.md](../spec/BACKUP_AND_ROLLBACK.md) | 单文件包备份、Restore Point、[`backup-manifest.schema.json`](../spec/backup-manifest.schema.json) 与验证 |
| [spec/BPCTX_FORMAT.md](../spec/BPCTX_FORMAT.md) | 只读离线蓝图/资产导出格式与 Revision 口径 |
| [spec/WRITE_FIXTURE_PLAN.md](../spec/WRITE_FIXTURE_PLAN.md) | 隔离测试工程 Fixture 重置规范与 [`write-fixture-plan.schema.json`](../spec/write-fixture-plan.schema.json) |
| [spec/graph-contracts/README.md](../spec/graph-contracts/README.md) | 蓝图布局投影与实验性 Graph Apply 契约（含 [EXPERIMENTAL_MCP_APPLY.md](../spec/graph-contracts/EXPERIMENTAL_MCP_APPLY.md)） |

---

## 5. 发布说明与版本归档

当前稳定发布（保留于 `docs/`）：
- [UE Agent Kit 0.10.0 发布说明（中文）](RELEASE_0.10.0.md)
- [UE Agent Kit 0.10.0 Release Notes (EN)](RELEASE_0.10.0_EN.md)
- [完整变更日志 CHANGELOG.md](../CHANGELOG.md)

历史版本发布说明已归档至 [`docs/releases/`](releases/)（涵盖 `0.4.4` 至 `0.9.0` 及 `0.9.0 Developer Preview 1`）。

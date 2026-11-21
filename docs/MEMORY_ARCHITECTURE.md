# Project Memory v8 架构指南

> **TL;DR（三句话看懂）**
> 1. **纯 SQLite 实时记忆**：Project Memory **Schema v8** 摒弃了向量 Embedding、L0 蒸馏与外挂挂载包，专注用 **有界实时召回（300ms / 3200 字符，约 800 token）** 直接给 Agent 送上当前任务真正需要的坑位与规则。
> 2. **把知识自动送到手边**：除了主动检索，`ue_get_task_context` 会实时附带上下文记忆；`ue_get_asset`、`ue_inspect_asset_live`、`ue_get_blueprint_graph_context`、`ue_get_compile_errors` 会被动顺带 `memoryHints`；`ue_search` 会通过业务 `aliases` 扩展搜索提示。
> 3. **会腐败的记忆自动失效**：每条事实可绑定 `/Game/...` 资产 Revision 与 `Source/...` C++ 文件指纹；当 `ue_save_asset` 保存或运行 `ue-agent memory validate` 时，改动过的资产对应记忆自动标为 `stale`。

[English Architecture](MEMORY_ARCHITECTURE_EN.md) · [Knowledge UI 与 CLI](BUILD_AND_RUN.md) · [Memory 契约规范](../spec/PROJECT_MEMORY.md)

---

## 一、从重型管线到实时闭环（v7 -> v8 精简）

旧版设计中的 `memory_mount`、向量回填（`memory_vector`）、`memory_l0`、`memory_distill`、`memory_injection` 与 `memory_preflight` 已在架构整合中**全部移除**。SQLite 升级到 **Schema v8** 时采用**无损增量迁移**：旧版遗留表仍保留在库中不被破坏性删除，现有数据库可平滑打开继续使用。

核心设计原则：**记忆必须有工程事实锚点、有输出字数预算、有防膨胀写入门卫、且在底层资产变更后诚实失效。**

---

## 二、记忆数据模型与两类事实来源

Project Memory 严格区分知识记录、结构树与工作任务：

| 维度 | 说明 |
|---|---|
| **6 种记录类型** | `projectRule`（规则）、`knownIssue`（已知坑）、`decisionRecord`（架构决策）、`projectFact`（项目事实）、`taskRecord`（任务结论）、`runtimeEvidence`（运行态证据） |
| **3 种来源分级** | `user-confirmed`（人工确认，高权重）、`tool-observed`（工具观察证据）、`model-inferred`（模型推断，受信任边界约束） |
| **5 种生命周期状态** | `valid` -> `stale`（修订过期）/ `conflicted`（同主题冲突）/ `superseded`（被明确替代）/ `unverified` |
| **双锚点校验** | 支持绑定 Unreal `/Game/...` 资产 SHA-256 Revision 与 `Source/...` C++ 源码文件指纹 |
| **业务别名表（v8 新增）** | `memory_aliases`：把业务词（如中文玩法名/简称）映射到资产前缀、`/Game/...` 或 `Source/...` 作用域根目录 |

---

## 三、Agent 获取记忆的三条通道

```text
  Agent 工作流中：
   ├── 1. 任务规划入口：ue_get_task_context(query, asset_paths)
   │      └─ 触发 300ms 期限 / <= 3200 字符（约 800 token）的实时召回
   │
   ├── 2. 读资产/编译排错时（零额外调用成本）：
   │      ├─ ue_get_asset / ue_inspect_asset_live       ──> 被动附带 memoryHints
   │      ├─ ue_get_blueprint_graph_context / compile_errors ──> 被动附带 memoryHints
   │      └─ ue_search                                   ──> 自动匹配别名返回 memoryAliasHints
   │
   └── 3. 显式按需深入检索：ue_memory
          ├─ action="toc"          先看 <=2000 字符知识目录地图
          ├─ action="search"       默认返回紧凑卡片（limit=8, max_chars=4000, include_history=False）
          ├─ action="get"          支持单条 record_id 或批量 record_ids（最多 8 条）
          └─ action="aliases"      查询业务术语与命名映射
```

---

## 四、写入卫生、命中统计与防膨胀维护

为了防止长期运行把记忆库写成“垃圾场”：

1. **写入门卫（Write Hygiene）**：通过 `ue_memory_write` 写入时，若正文超过 **1500 字符**会返回 `lengthWarning`；若库中已存在相似记录，最多附带 **3 条 `similarExistingRecords`** 提示，引导 Agent 优先使用 `mark_superseded` 或更新原记录，而不是重复堆砌。
2. **命中与新鲜度字段（v8 新增）**：每次记忆被召回/读取会累计 `hit_count` 与 `last_used_at_utc`；支持逻辑归档字段 `archived_at_utc`（不做物理 `DELETE`，保留审计可追溯性）。
3. **Save 后定向失效**：`ue_save_asset` 成功落盘后，Post-Save Hook 会自动按资产路径检查关联记忆并立即失效过期条目，在返回值中给出 `memoryInvalidatedRecordIds`。
4. **轻量维护 CLI**：
   ```powershell
   # 预览 30 天前完成的 taskRecord / runtimeEvidence 归档候选 + 健康报告
   .venv\Scripts\python.exe scripts\ue-agent.py memory maintain --dry-run

   # 执行归档，并对照最新静态索引批量校验 Revision 过期条目
   .venv\Scripts\python.exe scripts\ue-agent.py memory maintain --index-database .data\ue_agent_kit.sqlite3 --archive-task-days 30
   ```
   输出包含：`countsByStatus`、`conflictedIds`、`staleIds`、`orphanFactCount`、`longRecordCount`、`zeroHitRecordCount`、`aliasCount`、`archivedCount` 与本次 `newlyArchivedCount`。

---

## 五、本地 Knowledge Web UI（人类审校面板）

用于开发团队可视化浏览知识树、审计状态变更、维护别名与健康指标（严格只读、仅绑定 `127.0.0.1`）：

```powershell
.venv\Scripts\python.exe scripts\ue-agent.py knowledge-view `
  --database .data\ue_agent_kit.sqlite3 `
  --memory-database .data\ue_agent_memory.sqlite3 `
  --port 8765
```

Web API 包含 `/api/aliases`（支持 `q` / `query` 过滤）以及记忆数据库健康计数（`archivedCount`、`zeroHitCount` 等）。

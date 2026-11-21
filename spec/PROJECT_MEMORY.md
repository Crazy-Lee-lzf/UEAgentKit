# Project Memory Schema v8 与实时记忆契约

> **摘要**
> 1. **Schema v8 无损升级**：当前记忆库版本 `CURRENT_MEMORY_SCHEMA_VERSION = 8`；在保留旧版 v4–v6 历史表（零破坏迁移）的前提下新增使用度统计字段（`hit_count`、`last_used_at_utc`、`archived_at_utc`）与 `memory_aliases` 表；运行时不依赖向量回填、L0 蒸馏或外挂 Mount 包。
> 2. **三路有界获取**：`ue_get_task_context` 内置 300ms / 3200 字符（约 800 token）实时召回；关键 Read 工具被动附带纯只读 `memoryHints` / `memoryAliasHints`；`ue_memory` 提供紧凑卡片分页、目录 `toc`（<= 2000 字符）与批量 `get`（最多 8 条）。
> 3. **写入卫生与双锚点失效**：`ue_memory_write` 返回相似查重（最多 3 条）与 >1500 字符长度提醒；绑定 `/Game/...` 与 `Source/...` 修订锚点，在 `ue_save_asset` 后定向标为 `stale`。

---

## 1. 数据模型与 Schema v8

### 1.1 记录类型、来源与状态枚举

- **记录类型（6）**：`projectFact`、`projectRule`、`decisionRecord`、`knownIssue`、`taskRecord`、`runtimeEvidence`
- **来源分级（3）**：`user-confirmed`、`tool-observed`、`model-inferred`
- **状态机（5）**：`valid`、`stale`、`conflicted`、`superseded`、`unverified`
- **范围类型（9）**：`project`、`asset`、`symbol`、`graph`、`node`、`dataTableRow`、`log`、`file`、`external`

### 1.2 v8 新增字段与表

- `memory_records` 扩展列：
  - `hit_count INTEGER`：记录在实时召回或读取命中时的累计次数
  - `last_used_at_utc TEXT`：最近一次命中 UTC 时间
  - `archived_at_utc TEXT`：软归档 UTC 时间（`maintain` 只做逻辑归档，绝不物理 `DELETE`）
- `memory_aliases` 表：
  - 列：`alias_id`, `project_key`, `alias`, `alias_lower`, `canonical`, `scope_roots_json`, `notes`, `created_at_utc`, `updated_at_utc`
  - 唯一约束：`UNIQUE(project_key, alias_lower)`
- **历史兼容保障**：早期表（`memory_embeddings`、`memory_l0_events`、`memory_context_entries`、`memory_context_state` 等）在升级时保留原表不动，确保旧数据库无损打开。

---

## 2. 实时召回与被动 `memoryHints` 契约

### 2.1 `ue_get_task_context` 实时召回预算

`ue_get_task_context` 在有界预算内执行纯 SQLite 检索（不依赖外挂服务或 Embedding）：
- `RECALL_DEADLINE_MS = 300`（使用 SQLite `set_progress_handler` 在预算内截断）
- `RECALL_MAX_ITEMS = 5`
- `RECALL_MAX_CONTENT_CHARS = 2000`
- `RECALL_MAX_ESTIMATED_TOKENS = 800`

### 2.2 被动随读 Hints 与别名扩展

以下高频只读工具在启用 Project Memory 时自动附带紧凑记忆提示：
- `ue_get_asset`、`ue_inspect_asset_live`、`ue_get_blueprint_graph_context`、`ue_get_compile_errors` -> 返回 `memoryHints`
- `ue_search` -> 匹配 `memory_aliases` 时返回 `memoryAliasHints`

### 2.3 `ue_memory` 读取预算与默认参数

| `action` | 默认/上限约束 | 说明 |
|---|---|---|
| `toc` | `max_chars` 上限 `2000` | 返回分层知识目录摘要 |
| `search` | 默认 `limit=8`、`max_chars=4000`、`include_history=False` | 默认输出紧凑卡片视图，避免历史废旧条目淹没上下文 |
| `get` | 支持单 `record_id` 或 `record_ids`（单批最多 **8** 条） | 批量拉取完整正文与修订/范围详情 |
| `aliases` | 可选 `query` 过滤 | 查询项目业务别名与作用域根 |

---

## 3. 写入卫生、双修订锚点与维护

### 3.1 `ue_memory_write` 写入卫生反馈

- 写入 `add_rule` / `record_finding` /知识记录后，返回可附带：
  - `lengthWarning`：当正文长度 `> 1500` 字符（`WRITE_BODY_LENGTH_WARNING_THRESHOLD = 1500`）时触发提示，建议拆分或提炼；
  - `similarExistingRecords`：最多返回 **3** 条相似已有记录（`MAX_SIMILAR_EXISTING_RECORDS = 3`），引导合并或 `mark_superseded`。
- 别名管理：`set_alias` / `delete_alias`。

### 3.2 `/Game/...` 与 `Source/...` 双锚点及 Save 后定向失效

- `memory_revisions` 支持绑定 `/Game/...` 资产 SHA-256 Revision 与 `Source/...` C++ 源码文件指纹。
- 每次 `ue_save_asset` 成功写盘后，Post-Save Hook 触发定向修订校验，将受影响记录标为 `stale` 并在保存返回中列出 `memoryInvalidatedRecordIds`。
- 使用 `ue_live_write(action="verify")` 产出的 `memoryTaskEvidence.arguments` 可原样传入 `ue_memory_write(action="record_task")` 绑定可审计证据。

### 3.3 `ue-agent memory maintain` 与 Knowledge Web UI

- CLI：`ue-agent memory maintain [--memory-database ...] [--index-database ...] [--archive-task-days 30] [--dry-run]`
  - 将超过指定天数的 `taskRecord` / `runtimeEvidence` 软标记 `archived_at_utc`；可选对照静态索引校验过期 Revision；输出 `countsByStatus`、`conflictedIds`、`staleIds`、`orphanFactCount`、`longRecordCount`、`zeroHitRecordCount`、`aliasCount`、`archivedCount`、`newlyArchivedCount`。
- 别名管理 CLI：`ue-agent memory alias set|list|delete`。
- Knowledge Web UI（`ue-agent knowledge-view`，仅绑定 `127.0.0.1`）：只读展示记录与树节点，提供 `/api/aliases`（支持 `q` / `query`）并在状态载荷包含 `archivedCount` 与 `zeroHitCount`。

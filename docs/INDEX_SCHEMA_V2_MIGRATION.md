# SQLite 索引 Schema v2 与 Project Memory Schema v8 迁移指南

> **TL;DR（三句话看懂）**
> 1. **资产索引库（当前 `Schema v2`）**：禁止原地篡改 FTS 表结构；老库升级只需带 `--rebuild` 重新执行 `ue-agent index build`，通过后台建新库 + `quick_check` + 原子切换完成无停机升级。
> 2. **记忆库（当前 `Schema v8`）**：**自动无损增量升级**；从 v4/v5/v6/v7 打开即可平滑升至 v8（新增 `hit_count` / `last_used_at_utc` / `archived_at_utc` 与 `memory_aliases` 表），旧版本遗留表完全保留不删除。
> 3. **升级前先体检**：运行 `ue-agent doctor --project <uproject>` 可立即查看索引库与记忆库的当前 Schema 版本和兼容状态。

[构建与运行](BUILD_AND_RUN.md) · [Memory v8 架构](MEMORY_ARCHITECTURE.md) · [Project Memory 契约](../spec/PROJECT_MEMORY.md)

---

## 一、资产/代码索引库升级（`Schema v2`）

当前 SQLite 资产与代码索引库版本为 **`CURRENT_SCHEMA_VERSION = 2`**。

如果发现既有 `.sqlite3` 索引仍为 v1 或 FTS5 结构需要重建，请使用 `--rebuild`：

```powershell
.venv\Scripts\python.exe scripts\ue-agent.py index build Output\AssetCatalog `
  --database .data\ue_agent_kit.sqlite3 `
  --project-key ProjectName `
  --rebuild
```

`--rebuild` 机制保证：
1. 绝不直接对旧索引做破坏性原地 `ALTER`；
2. 先在同目录临时构建完整的 Schema v2 数据库；
3. 自动执行 SQLite `PRAGMA quick_check`、FTS 完整性检查与真实检索探针；
4. 全数通过后再执行原子文件替换（`os.replace`）并执行 `quiesce_database`。

---

## 二、Project Memory 记忆库升级（`Schema v8`）

当前 Project Memory 数据库版本为 **`CURRENT_MEMORY_SCHEMA_VERSION = 8`**。

| 版本跨度 | 核心变化 | 兼容性与升级行为 |
|---|---|---|
| **v1 – v3** | 基础记录、范围、修订、关系、审计与证据链 | 全量增量迁移 |
| **v4 – v6** | 知识树 `knowledge_nodes`、Active Work `active_work_*`、`memory_context_*` / 遗留上下文表 | 无损保留；v8 继续读取主记录与知识/工作流表 |
| **v7** | FTS5 触发器同步与索引优化 | 无损升级至 v8 |
| **v8（当前）** | 新增 `memory_records` 使用度字段（`hit_count`、`last_used_at_utc`、`archived_at_utc`）与 `memory_aliases` 业务别名表；移除对离线向量/L0/挂载服务的运行时依赖 | **打开库时自动无损迁移**：旧表结构保留在文件中不做 `DROP`，原有有效记忆、规则与 Task 历史零丢失 |

### 升级后的推荐操作

1. **备份（可选但建议）**：升级前先导出一份便携审计快照：
   ```powershell
   .venv\Scripts\python.exe scripts\ue-agent.py memory export --memory-database .data\ue_agent_memory.sqlite3 --output Output\memory-backup.json
   ```
2. **执行一次轻量检查与维护**：
   ```powershell
   .venv\Scripts\python.exe scripts\ue-agent.py memory status --memory-database .data\ue_agent_memory.sqlite3
   .venv\Scripts\python.exe scripts\ue-agent.py memory maintain --memory-database .data\ue_agent_memory.sqlite3 --dry-run
   ```
   打开数据库时即已完成 v8 迁移，`maintain --dry-run` 会只读汇报当前状态分布、冲突与归档候选数。

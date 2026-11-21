# Revision-aware Project Memory

## 1. 存储边界

Project Memory 使用独立的可写 SQLite 数据库，例如：

```text
<WorkRoot>/memory.sqlite3
```

它不得存放在 `index.sqlite3` 中。项目索引属于可冻结、可替换的只读 Snapshot；Project Memory 必须跨索引重建和 Snapshot 切换持续存在。

首版只使用 SQLite 和 FTS5，不引入向量数据库。Memory 数据库拥有独立的 Schema Version 和迁移记录，不复用索引数据库的 `PRAGMA user_version` 生命周期。

## 2. 记录类型

Schema v1 支持六类记录：

```text
projectFact
projectRule
decisionRecord
knownIssue
taskRecord
runtimeEvidence
```

- `projectFact`：项目事实，例如资产结构、配置值和已确认行为。
- `projectRule`：必须持续遵守的项目规范和安全约束。
- `decisionRecord`：已做出的技术或产品决策及其原因。
- `knownIssue`：已确认问题、影响、规避方式和状态。
- `taskRecord`：任务目标、进度、产物和最终结论。
- `runtimeEvidence`：Automation、Data Validation、日志或其他运行证据。

## 3. 统一字段

每条记录必须包含：

```text
recordId
projectKey
recordType
subjectKey
title
body
sourceKind
confidence
status
createdAtUtc
observedAtUtc
updatedAtUtc
```

可选关联包括：

```text
scopes
revisionSet
artifacts
relations
details
```

`recordId` 使用 `mem_<32 lowercase hex>`，创建后保持稳定。`subjectKey` 是同一逻辑问题的稳定主题键，用于冲突检测，但不具有唯一约束，因此冲突结论可以并存。

## 4. 来源

```text
user-confirmed
tool-observed
model-inferred
```

初始状态规则：

- `user-confirmed` 默认 `valid`。
- `tool-observed` 只有在携带非空且全部稳定的 Revision Set 时默认 `valid`；否则为 `unverified`。
- `model-inferred` 默认 `unverified`。

来源和状态必须分开存储。模型推断不能伪装成用户确认或工具观测。

## 5. Scope

一条记录可以绑定多个 Scope：

```text
project
asset
symbol
graph
node
dataTableRow
log
file
external
```

同一记录内不允许重复的 `scopeType + scopeKey`。

## 6. Revision Set

Revision Set 由以下字段组成：

```text
assetPath
revision
revisionStable
```

- `assetPath` 必须是 `/Game/...` Object Path。
- 同一记录内每个 Asset Path 最多出现一次。
- 只有 `revisionStable=true` 的绑定参与自动失效判断。
- 不稳定 Revision 可以保留为运行上下文，但不会被当作长期有效证据。

当当前索引中的稳定 Revision 缺失或与记录绑定值不一致时，记录自动转为 `stale`。自动失效不会删除记录，也不会自动恢复为 `valid`。

## 7. 状态机

```text
valid
stale
conflicted
superseded
unverified
```

允许的转换：

```text
valid       -> stale | conflicted | superseded | unverified
unverified  -> valid | stale | conflicted | superseded
conflicted  -> valid | stale | superseded | unverified
stale       -> valid | superseded | unverified
superseded  -> terminal
```

`* -> unverified` 只由就地修订（§22）产生：内容或证据被改写后，记录不再声称 `valid`。
`unverified -> valid` 与 `conflicted -> valid` 由重新确认（§22）产生，不需要新建记录再 supersede。

每次状态变化写入 `memory_status_events`，保留原状态、目标状态、原因、时间和结构化细节。

## 8. 冲突并存

以下类型参与自动冲突检测：

```text
projectFact
projectRule
decisionRecord
knownIssue
```

当同一 `projectKey + recordType + subjectKey` 下存在语义内容哈希不同的活动记录时：

1. 不覆盖或删除任何记录。
2. 所有冲突记录转为 `conflicted`。
3. 双向写入 `conflictsWith` Relation。
4. 来源、置信度和 Revision Set 继续独立保留。

`taskRecord` 和 `runtimeEvidence` 表示时序过程和证据，不自动按相同 Subject 判定冲突。

## 9. Supersede

显式替代要求旧记录和新记录具有相同的：

```text
projectKey
recordType
subjectKey
```

旧记录转为 `superseded`，保存 `supersededByRecordId`；新记录增加指向旧记录的 `supersedes` Relation。Supersede 不删除历史记录。

## 10. Artifact 关联

Artifact 用于连接：

```text
Patch
Backup Manifest
Validation Evidence
Automation Report
Log
External Document
```

首版 Artifact 只保存 `artifactKind`、`artifactRef` 和结构化 `details`，不复制外部文件内容。

## 11. Schema v2 表

```text
memory_schema_migrations
memory_records
memory_scopes
memory_revisions
memory_artifacts
memory_relations
memory_status_events
memory_records_fts
```

Schema v2 在 `memory_records` 中增加 `evidence_sha256`。打开可写数据库时会自动把 Schema v1 记录迁移到 v2，并基于现有 Source、Revision Set 和 Artifact 绑定回填摘要。

两个摘要职责不同：

- `contentSha256`：覆盖 Record Type、Subject、Title、Body、Scope 与 details，用于语义内容比较和冲突检测。
- `evidenceSha256`：覆盖 Project Key、`contentSha256`、Source、Confidence、Revision Set 与 Artifact 绑定，用于审计证据完整性。

读取记录时会重新计算两个摘要。正文、Scope、details、Revision 或 Artifact 被数据库外部修改后，读取会以摘要不匹配失败；状态迁移和 Supersede 关系不改变这两个摘要。

## 12. 首个实现边界

Schema v1 和 Python Storage API 提供：

- 创建、读取和筛选记录。
- 来源驱动的初始状态。
- Scope、Revision 和 Artifact 绑定。
- 冲突并存。
- 显式 Supersede。
- Revision Set 自动标记 Stale。
- FTS5 基础索引。

首个实现不包含 MCP Tool、向量检索、自动摘要、自动从对话提取记忆或跨项目数据库选择。这些能力在存储契约稳定后逐项增加。
## 13. 固定工程 Memory Service

`ProjectMemoryService` 在创建时固定：

```text
memory.sqlite3
projectKey
```

之后的创建、读取、查询、Supersede 和 Revision 校验都不能切换项目。Service 提供：

- 初始化与状态统计。
- 固定 Project Key 的记录创建和精确读取。
- FTS5 查询，以及 Record Type、Status 和 Scope 过滤。
- 默认查询 `valid`、`unverified` 和 `conflicted`，避免把 `stale` 或 `superseded` 当作当前事实。
- 读取固定索引数据库中的 `metadata.project_key` 与 `assets.revision_value`。
- 当索引 Project Key 不匹配时拒绝校验，不创建或修改 Memory 数据库。
- 当索引 Revision 缺失或变化时调用统一失效规则。

Service 仍不接受来自 Agent 的任意数据库路径。MCP 接入时，Memory 路径和 Project Key 必须由 Server 固定配置提供。

## 14. MCP Tool 契约

Project Memory 默认关闭。Server 只有在启动时显式配置 `--enable-project-memory` 后才注册这两个入口：

```text
ue_memory(action="search")
ue_memory(action="get")
ue_memory_write(action="add_rule")
ue_memory_write(action="record_finding")
ue_memory_write(action="record_task")
ue_memory_write(action="mark_superseded")
ue_memory_write(action="validate")
```

固定边界：

- Memory 数据库路径只在 Server 启动时配置，Tool 参数不能传入或覆盖。
- Project Key 从已验证的固定 SQLite 索引读取，Tool 参数不能选择其他项目。
- `ue_memory_write(action="add_rule")` 固定写入 `projectRule + user-confirmed`，仅应在用户明确确认规则后调用。
- `ue_memory_write(action="record_finding")` 只接受 `tool-observed` 或 `model-inferred`，不能伪装成用户确认。
- `ue_memory_write(action="record_task")` 固定写入 `taskRecord + tool-observed`，要求最终结论、完整三类 Artifact 和至少一个稳定 Revision。
- Finding 类型只允许 `projectFact`、`decisionRecord`、`knownIssue` 和 `runtimeEvidence`。
- `ue_memory(action="search")` 默认排除 `stale` 与 `superseded`，需要审计历史时必须显式请求对应状态。
- `ue_memory_write(action="validate")` 只读取 Server 固定索引中的 Revision，并可能把不匹配记录持久化为 `stale`。
- Memory 写入不修改 Unreal Asset，但属于持久化状态变化，因此 annotations 不是 Read Only，也不是 Destructive。

启用 Memory 后的 Tool 数量：

```text
Offline + Memory   17
Live + Memory      39
Workflow + Memory  43
Combined + Memory  65
```

0.8.0 未启用 Memory 时的 Offline/Live/Workflow-only/Live+Workflow Tool 数量为 10/43/67/100；启用固定 Project Memory 后为 24/57/81/114。opt-in Source Control 在每种模式上额外增加 6 个 Tool。0.6.0 的历史低层 Memory API 保持兼容读取。

## 15. Task Outcome 契约

`ue_memory_write(action="record_task")` 用于保存一个已经结束并形成最终结论的工作任务，而不是保存进行中的临时计划。记录固定为：

```text
recordType = taskRecord
sourceKind = tool-observed
status = valid
```

允许的终态：

```text
succeeded
failed
rolledBack
cancelled
```

每条 Task Outcome 必须同时绑定：

```text
patch
backupManifest
validationEvidence
至少一个 revisionStable=true 的 Revision
非空最终结论
```

Artifact 只保存稳定 ID 或工程相对引用，不复制文件内容，也不接受盘符绝对路径、POSIX 绝对路径或 `..` 父目录穿越。Project Scope 自动补全并且必须匹配 Server 固定 Project Key。

Task Outcome 是不可变审计记录。后续出现新的最终结论时创建新记录，并通过 `ue_memory_write(action="mark_superseded")` 显式取代旧记录；不得原地覆盖历史证据。

## 16. CLI 与审计导出

现有 `ue-agent` CLI 提供：

```text
memory status
memory search
memory list          # 按状态/类型/主题列出，不需要搜索词
memory get
memory confirm       # 把 unverified / conflicted 重新确认为 valid
memory resolve       # 把同一主题的兄弟记录 retired 掉并确认幸存者（--dry-run 可预览）
memory validate
memory export
```

`memory list` / `memory confirm` / `memory resolve` 是 MCP 三个 action 的 CLI 对应物，用于没有 MCP 会话时的收口。`resolve` 的组合语义：目标记录必须是活动状态（`superseded` / `stale` 直接拒绝，避免把矛盾埋掉），先按 `projectKey + recordType + subjectKey` 找到其他活动兄弟记录并逐个 supersede 到目标，再 confirm 目标；`--dry-run` 只输出 `supersededRecordIds` 不改状态。

每个子命令都要求固定 `--memory-database` 与 `--project-key`，也可以通过 `UEAK_MEMORY_DATABASE` 和 `UEAK_PROJECT_KEY` 提供默认值。CLI 不接受 SQL、数据库表名或任意查询表达式。 空库或旧 Schema 首次打开时允许执行受控建库、Migration 和证据摘要回填；已经处于当前 Schema 时，`status`、`search`、`list`、`get` 和 `export` 不改变业务记录或状态。

`memory validate` 额外读取固定 `--index-database`，只比较 `assets.revision_value` 并更新 Memory Status，不修改索引。比较用的 Revision 映射来自索引的**全部 profile**：code profile 行的 `asset_path` 是项目相对源文件路径（例如 `Source/Game/Public/Hero.h`），不是 `/Game/...`，因此映射本身不要求资产前缀；只有记录自身的 Revision Set 仍限定 `/Game/...`（§6）。对于索引中存在但 `revision_value` 为空的行（例如 `-RegistryOnly` 导出的目录行），比对既不伪装为匹配也不当作缺失标 `stale`，而是按 `unverifiable` 单独回报（输出含 `unrevisionedAssetCount` 与 `unverifiable`），记录状态保持不变；同一记录若另含真正缺失或 revision 不一致的资产，仍会标 `stale` 并在原因里附带 `unverifiableAssetPaths`。`memory export` 生成 Schema 1.0 审计 JSON：

```text
projectKey
memorySchemaVersion
recordCount / statusEventCount
countsByType / countsByStatus
records[]
statusEvents[]
integrity.allRecordDigestsVerified
integrity.snapshotSha256
```

导出前逐条重新验证 `contentSha256` 与 `evidenceSha256`。任何记录被数据库外部篡改时导出失败。`snapshotSha256` 不包含 `generatedAtUtc`，因此相同数据会生成相同摘要。报告不包含 Memory DB、Index DB 或本机工作目录的绝对路径。

为了避免静默截断，默认最大值为 10,000 条 Record 和 100,000 条 Status Event；超过上限时整体失败，不生成部分审计快照。


CLI 的 stdout/stderr 在入口处固定为 UTF-8，确保 Windows 管道、中文 Project Key 和 JSON 调用方不依赖系统代码页。`scripts\TestMemoryCli.cmd` 使用独立子进程验证该协议边界。

## 17. Workflow Evidence Handoff

成功的 `ue_patch(action="verify")` 会返回：

```json
{
  "memoryTaskEvidence": {
    "schemaVersion": "1.0",
    "tool": "ue_memory_write",
    "arguments": {
      "action": "record_task",
      "task_key": "patch:<planId>",
      "title": "Verified patch <planId>",
      "conclusion": "...",
      "outcome": "succeeded",
      "patch_ref": "patch:<patchDigest>",
      "backup_manifest_ref": "backup-manifest:<manifestId>",
      "validation_evidence_ref": "validation-evidence:<reportId>",
      "revision_set": [
        {
          "assetPath": "/Game/...",
          "revision": "sha256:...",
          "revisionStable": true
        }
      ]
    }
  }
}
```

`arguments` 已包含 `action`，可以直接作为 `ue_memory_write` 的参数对象。启用 Workflow 与 Project Memory 时，Agent 应把该对象原样传入目标 Tool，不得修改或自行构造 Patch、Backup Manifest、Validation Evidence 与 Revision 引用。

证据来源：

- `patch_ref` 来自已 Commit Plan 的 Canonical Patch SHA-256。
- `backup_manifest_ref` 来自 Commit 创建并验证存在的 Backup Manifest ID。
- `validation_evidence_ref` 来自独立 UE 重载导出的脱敏 `reportId`。
- `revision_set` 来自独立重载后与 Commit 目标一致的最终 SHA-256 Revision。

证据包不持久化一次性 `applyReceipt`，也不包含 Work Root、Backup Root、Project Path 或报告文件的绝对路径。只有独立验证成功后才生成 `outcome=succeeded` 的证据包；Dry Run、Commit 未验证或验证失败时不会生成成功 Task Evidence。

成功的 rollback Commit 使用相同外层结构，但 `task_key=rollback:<planId>`、`outcome=rolledBack`、Revision Set 绑定恢复后的 pre-Commit Revision，Validation Artifact 同时记录脱敏 rollback Report ID 与独立 verification Report ID。rollback Dry Run、确认失败、恢复失败或 Revision 不匹配时不生成 rolledBack Evidence。

`scripts\TestMcpWorkflow.cmd` 的真实 UE5.6 回归会在同一固定工程会话中记录 succeeded 与 rolledBack Task，随后运行 `ue_memory_write(action="validate")`：Commit 后 Revision 在 rollback 后必须变为 `stale`，恢复 Revision 对应的 rolledBack Record 必须保持 `valid`。回归同时验证 Audit Snapshot SHA-256、Package SHA-256 恢复和 immutable Index 零修改。

## 18. Schema v3：Knowledge Tree 与 Active Work

0.8.0 在早期平面记录库之上提供固定项目 Knowledge Tree、Active Work、确定性 L0/L1、可选 Hybrid Recall 与持久化 L2/L3 Context。核心结构包括：

```text
knowledge_nodes
memory_records.node_id
active_work_items
active_work_node_links
active_work_asset_links
active_work_todos
```

Knowledge Node 约束：

- Path 为规范化绝对路径，例如 `/project/combat/weapons`。
- 同一 `project_key + path` 唯一，根节点固定为 `/project`。
- Parent 必须属于同一项目，不允许环。
- 节点类型为 `project/system/feature/component/entity/implementation`。
- 有子节点、绑定 Memory Record 或绑定 Active Work 时拒绝删除。
- 现有六类 Record 继续保存知识性质、来源、状态、Revision 和 Evidence；`node_id` 只负责可选归属与导航。

Active Work 约束：

- 状态为 `planned/in_progress/blocked/done/cancelled`。
- 支持 `plan/start/add_todo/set_next_action/block/resume/complete/cancel/set_links`。
- Work Item 可通过正规化关联表绑定多个 Knowledge Node 和多个 `/Game/...` Asset Path。
- TODO、阻塞原因和下一步不写入长期知识 Record；完成后的稳定结论再进入 Knowledge Tree 或 Memory Record。

Schema v2 数据库可原地迁移到 v3。迁移保持旧 Record ID、内容摘要、Evidence 摘要、Scope、Revision Set、Artifact、Relation 和状态不变；旧记录保持 `node_id IS NULL`，不会被自动猜测分类。新数据库直接创建 v3，重复打开迁移是幂等的。

## 19. 渐进式披露与预算

Context Service 实现五级披露：

```text
Level 0  Node Path、标题、最小元数据与状态
Level 1  节点摘要
Level 2  实现概览与相关有效记录摘要
Level 3  完整 Record 正文和 Details
Level 4  原始 Evidence、Revision 与 Artifact
```

默认只读取低 Detail Level，并由 Service 强制：

- 最大节点数、记录数和展开深度。
- `maxChars` 硬预算，以及约 `4 chars ≈ 1 token` 的确定性近似。
- 默认包含 `valid/unverified/conflicted`，过滤 `stale/superseded`。
- 截断时返回 `truncated=true`、实际预算用量和结构化 `nextActions`。
- Asset 过滤同时识别 `memory_scopes(scope_type='asset')` 与 `memory_revisions.asset_path`。

该预算只是可重复的容量估算，不等同于模型分词器的精确 Token 数。

## 20. MCP 高层入口与兼容性

Schema v3 新增五个固定项目高层动作，由 `ue_memory` / `ue_memory_write` 的 action 暴露：

```text
ue_memory(action="get_context")
ue_memory(action="expand_node")
ue_memory(action="get_evidence")
ue_memory_write(action=<knowledge sub-action>)
ue_memory_write(action=<work sub-action>)
```

- `ue_memory(action="get_context")` 按 Query、Node Path、Asset Path、Detail Level 和 Budget 组装 Project Profile、Knowledge Nodes、Active Work、少量有效 Record 与 `nextActions`。
- `ue_memory(action="expand_node")` 按精确 Path、Depth 和 Detail Level 展开。
- `ue_memory(action="get_evidence")` 只按精确 Record ID 返回 Evidence/Artifact，不做模糊猜测。
- `ue_memory_write(action=<knowledge sub-action>)` 通过明确 Action 管理 Node、Record 绑定和稳定知识。
- `ue_memory_write(action=<work sub-action>)` 通过明确 Action 管理 Active Work 生命周期和关联。

这两个入口的顶层参数使用严格 Schema，未知参数会被 FastMCP 拒绝；不得提交数据库路径、Project Key、缓存键、任意 SQL 或 Revision SHA。原有 per-verb memory Tool 的语义由对应 action 原样保留，但不再单独注册。

审计导出保留 Schema v2 的 `records`、`statusEvents` 和原有计数字段，并追加 `knowledgeNodes`、`activeWork`、Node/Work/TODO 数量。多人共享 Knowledge Service、账号权限、团队 Scope 与乐观并发仍属于后续阶段。

## 21. 多人协作部署方向

多人协作不共用一个可直接控制所有 UE 编辑器的中央 MCP。推荐架构为：

```text
每名开发者：Local Agent → Local MCP → Local UEAgentKit Plugin / UE Editor
整个团队：Local MCP → Shared Knowledge Service
```

本地 MCP 保留 Editor Session、Dirty、PIE、Output Log、Workspace、Policy、Receipt 与未保存内存状态。共享服务保存 Project/Team Knowledge Tree、公共规则与决策、Known Issue、团队 Active Work、负责人、Changelist 和审计引用。

Scope 计划分为：

```text
/project/...   项目共享
/team/...      团队共享
/user/...      个人私有
/session/...   当前本地会话
```

共享层使用 PostgreSQL 或等价服务端数据库与 API；本地 SQLite 继续用于资产索引、缓存、个人和 Session 数据。禁止把一个可写 SQLite 文件放在 NAS 后由多人直接并发访问。共享节点更新使用 `nodeId + expectedRevision` 乐观并发，冲突时返回 `knowledge-conflict`，不允许静默 Last Write Wins。

## 22. 就地修订与重新确认

0.9.0 之前 `unverified -> valid` 与 `conflicted -> valid` 的迁移一直存在，但没有任何调用者：一条记录一旦因编辑或冲突被降级，就只能"新建 + supersede"才能恢复 `valid`，代价高且丢失原有关系。`active_work_todos.completed_at_utc` 自 v3 起就存在，但没有任何写入者，投影里的完成时间永远为空。

两个入口补齐这些写入者，不改变 schema：

```text
ue_memory_write(action="update_record")      # payload: recordId + 任一可改字段 + reason
ue_memory_write(action="confirm_record")     # payload: recordId + 可选 reason
ue_memory_write(action="complete_todo")      # payload: workItemId + todoId
ue_memory_write(action="reopen_todo")        # payload: workItemId + todoId
```

`update_record` 的约束：

- 身份字段不可改：`recordType`、`subjectKey`、`sourceKind`。改身份等于新断言，必须走 `add_record` + `mark_superseded`。
- 可改：`title`、`body`、`details`、`confidence`、`sourceRef`。省略表示保持不变，显式空值表示清空。
- `superseded` 记录拒绝修改；至少一个字段真的发生变化，否则报错。
- Content 摘要与 Evidence 摘要按新值重算，记录无条件转为 `unverified`，状态事件写入 `previousStatus` 与 `changedFields`。
- 未暴露 `scopes` / `revisionSet` / `artifacts`：Revision Set 属于证据，改写证据应通过索引重新校验而不是手改。

`confirm_record` 的约束：

- 只允许 `unverified` 或 `conflicted` 转回 `valid`；`valid` 幂等返回且不写事件。
- `stale` 拒绝：Revision 与索引已经矛盾，确认会掩盖问题，应先修 Revision Set 或重跑索引校验。
- `superseded` 拒绝：已永久退休。

`complete_todo` / `reopen_todo` 的约束：

- 写或清 `active_work_todos.completed_at_utc`，同时刷新 `active_work_items.updated_at_utc`。
- `todoId` 必须是 `todo_<32 位小写 hex>` 且属于指定 Work Item；未知 id 与"属于另一个 Work Item"是两种可区分的错误。
- 幂等：已完成再完成不重写时间戳；未完成再重开直接返回。
- `done` 状态的 Work Item 允许勾选（终态不等于冻结未完成的 TODO）；`cancelled` 拒绝（已放弃的工作没有进度可记）。

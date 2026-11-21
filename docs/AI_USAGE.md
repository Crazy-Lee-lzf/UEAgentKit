# AI Agent 实战使用手册（Prompt 与上下文最佳实践）

> **TL;DR（三句话看懂）**
> 1. **开局三连不要全库乱翻**：`ue_get_capabilities` -> `ue_get_task_context(query, asset_paths)` -> 按需 `ue_search` / `ue_get_asset`。
> 2. **善用自动推送的记忆信号**：不要每步都重新盲搜 Memory；`ue_get_asset` / `ue_inspect_asset_live` / `ue_get_compile_errors` 会被动附带 `memoryHints`，`ue_search` 会返回 `memoryAliasHints`。
> 3. **永远区分“已改内存”、“已保存”与“已独立验证”**：未经过 `ue_compile_blueprint` / `ue_validate_asset` / `ue_evaluate_trust_verdict` 的修改不得宣称任务彻底验证完成。

[快速上手](AGENT_QUICKSTART.md) · [MCP 工具目录](TOOL_CATALOG.md) · [Memory v8 架构](MEMORY_ARCHITECTURE.md)

---

## 一、推荐工具调用主循环

| 阶段 | 首选工具 | 目的与注意点 |
|---|---|---|
| **1. 了解权限边界** | `ue_get_capabilities` | 确认当前 Session 开了哪些组、`riskTier` 分布与实验开关是否真正在 Editor 生效。 |
| **2. 任务冷启动上下文** | `ue_get_task_context` | 单次聚合：相关资产/C++ 文件、静态影响提示、Active Work、以及 300ms 有界实时 Project Memory 召回。 |
| **3. 精准读取资产** | `ue_get_asset` / `ue_inspect_asset_live` / `ue_get_editor_context` | 若 Blueprint / DataTable / DataAsset / MaterialInstance 在 Editor 有未保存改动，`LiveAssetOverlay` 自动覆盖旧快照，并顺带返回 `memoryHints`。 |
| **4. 深入查规则/坑** | `ue_memory(action="toc" \| "search" \| "get" \| "aliases")` | `search` 默认返回紧凑卡片（`limit=8, max_chars=4000`）；需要完整正文再用 `get(record_ids=[...])` 批量取（最多 8 条）。 |
| **5. 规划与改值（R1/R2）** | `ue_set_property` / `ue_asset_property` / `ue_datatable` / `ue_live_write` | 严禁瞎猜字段路径与属性名；批量多改优先 `ue_live_write(action="plan_batch")`；必须原样复制 Plan 返回的确认短语。 |
| **6. 检查与验证** | `ue_compile_blueprint` / `ue_validate_asset` / `ue_run_automation_test` / `ue_evaluate_trust_verdict` | 仅在当前会话实际跑通校验拿到证据时才宣称验证通过。 |
| **7. 显式保存（R3）** | `ue_save_asset` | 先 `mode="Preview"` 取收据与确认短语，再 `Commit`；默认 `verification_mode="resident"` 轻量校验，Post-Save 自动更新 Overlay 并失效旧记忆。 |
| **8. 沉淀高质量记忆** | `ue_memory_write` | 注意 `similarExistingRecords` 与 1500 字符 `lengthWarning`：优先更新或 `mark_superseded` 旧记录，附带 `/Game/...` 或 `Source/...` Revision 锚点。 |

---

## 二、常见反模式（请避免）

| 反模式 | 为什么不好 | 正确做法 |
|---|---|---|
| 一上来连续调用 10 次 `ue_get_selection` / `ue_get_open_assets` | 浪费 RTT 与上下文 | 用一次 `ue_get_editor_context` 聚合选区、打开资产、脏包、聚焦图与日志 |
| 明明知道改过但又立刻用离线静态检索 | 离线索引尚未导出更新，易出现读旧值幻觉 | 看 `ue_get_asset`（自动走 `LiveAssetOverlay`）或直接 `ue_inspect_asset_live` |
| 用 `ue_memory(action="search", include_history=True)` 拉全库 | 挤占宝贵 token 预算 | 先 `toc` 或默认紧凑 `search`，确认 ID 后再 `get(record_ids=[...])` |
| 重复新增同类 `projectFact` 导致冲突 | 形成大量冗余/冲突记录 | 观察 `ue_memory_write` 返回的 `similarExistingRecords`，用 `mark_superseded` 收敛 |
| Save 成功就报告“全部功能正常” | Save 只保证包成功写盘，不代表蓝图编译通过、引用不坏、游戏逻辑正确 | 必须结合 `ue_compile_blueprint`、`ue_validate_asset`、`ue_analyze_semantic_diff` 与独立验证证据报告结果与剩余未验证边界 |

# UEAgentKit Index Freshness 与 LiveAssetOverlay 契约

> **摘要**
> 1. **诚实区分静态与实时**：SQLite 索引代表冻结的只读导出快照，状态明确标记为 `fresh`、`stale`、`partial`、`unavailable` 或 `unknown`；任何时候不把未刷新索引伪装成最新磁盘状态。
> 2. **多资产 `LiveAssetOverlay`**：`ue_get_asset` 在接通 Live Editor Bridge 时，自动对 **`Blueprint`、`DataTable`、`DataAsset`（含 `/Game/..._C`）与 `MaterialInstanceConstant`**（排除 `World`）叠加 `editor.inspectAssetLive` 内存状态与磁盘 SHA-256 Revision 比较。
> 3. **Save 后无子进程保鲜**：`ue_save_asset` 落盘后由 Post-Save Hook 直接刷新本地 Overlay（返回 `overlayRefreshed`）并触发 Project Memory 定向修订失效（返回 `memoryInvalidatedRecordIds`），不拉起外部导出进程。

---

## 1. 四源状态判定与状态枚举

查询工具（`ue_get_project_status`、`ue_patch(action="state")`）按以下四类源交叉核对状态：
1. `sqlite`：不可变静态索引快照与导出时间；
2. `revision-export`：开启写工作流时的基线导出；
3. `disk-package`：`.uasset` 单包实时 SHA-256 文件摘要；
4. `editor-memory`：运行中 Unreal Editor 是否已打开且处于 Dirty 状态。

- 资产新鲜度枚举：`fresh`、`stale`、`partial`、`unavailable`、`unknown`
- 索引快照状态：`fresh`、`stale`、`unknown`

---

## 2. 多资产 `LiveAssetOverlay` 规则

| 规则项 | 行为定义 |
|---|---|
| **覆盖资产类** | `Blueprint`、`DataTable`、`MaterialInstanceConstant`、`DataAsset`（原生 `/Script/*` 子类及 `/Game/*_C` Blueprint DataAsset）；显式排除 `World` |
| **实时拉取路径** | 对 Blueprint 同时兼顾图上下文与 `editor.inspectAssetLive`；对其余支持类调用 `editor.inspectAssetLive` 并结合磁盘包 SHA-256 检测漂移 |
| **响应标识** | 当 Editor 内存处于 Dirty 或磁盘 SHA-256 较索引更新时，合并最新默认值/表行/材质参数，并明确标注 Live Overlay 来源与时间戳 |
| **失败降级** | Live Bridge 不可达或资产未加载时，回退静态索引并如实返回 `unavailable`/索引状态，绝不静默伪造 live 结论 |

---

## 3. Save 后刷新与按需离线快照重构

1. **Post-Save Hook（常驻零子进程）**：
   每次 `ue_save_asset` 或 `ue_change_set(action="save_checkpoint")` 成功保存资产后，自动执行 `_post_save_overlay_and_memory`：
   - 刷新本地 `LiveAssetOverlay` 状态 -> `overlayRefreshed`；
   - 按资产路径触发 Project Memory 修订失效 -> `memoryInvalidatedRecordIds`。
2. **显式刷新离线 SQLite 快照（双门禁可选）**：
   若需要把单资产变动写回持久化 `.sqlite3` 索引文件供后续会话使用，在同时开启 `SubprocessWorkflow=True`（INI）与 `--enable-subprocess-workflow` 时可调用 `ue_patch(action="refresh_index")`，按“新生成对偶快照 + 原子指针切换 + 新开会话生效”原则运行（当前会话仍持有冻结只读快照）。

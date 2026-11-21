# UEAgentKit 备份与回滚契约

> **摘要**
> 1. **先备份后写盘**：任何受控写入落盘（`ue_save_asset` / `ue_change_set`）必须在写入目标 `.uasset` 前生成备份恢复点并记录精确 SHA-256。
> 2. **固定 Manifest 契约**：恢复点清单严格遵循 [`backup-manifest.schema.json`](backup-manifest.schema.json)，只允许操作已授权的单文件 `.uasset`（拒绝 `.uexp` / `.ubulk` / `.uptnl` / `.m.ubulk` / `.upayload` 等 Sidecar）。
> 3. **安全演练与独立重载**：回滚入口为 `ue-agent patch rollback`（默认 `DryRun`，显式 `--mode Commit` 才恢复），离线旧命令脚本 `RunRollback.*` / `RunPatch.*` 已随离线写盘轨道一并移除。

---

## 1. 恢复点生成边界

- 执行 `ue_save_asset(mode="Commit")` 或 `ue_change_set(action="save_checkpoint")` 时，在落盘前对目标单文件 `.uasset` 备份至受控 `BackupRoot`。
- 不允许由工具参数任意指定工程目录外路径或执行跨目录批量清理；恢复点保留备份前文件 SHA-256 与保存后新 SHA-256 供追溯。
- 在 Live Editor 尚未保存前，首选利用 Editor 原子事务 Undo / `ue_asset_property(action="undo" | "discard")` 撤销，无需触碰磁盘备份。

---

## 2. Backup Manifest 与回滚 CLI

清单 Schema 位于 [`backup-manifest.schema.json`](backup-manifest.schema.json)，核心检查项包括：
- Manifest SHA-256 完整性绑定；
- `projectName`、`allowedAssetRoots` 与目标单文件 `.uasset` 精确路径核对；
- 回滚前检查运行态锁/Policy 匹配，默认仅运行不写盘的 `DryRun` 验证。

CLI 标准流程：

```powershell
# 1. 从 Commit 报告生成可审计 Manifest（按需）
.venv\Scripts\python.exe scripts\ue-agent.py patch manifest `
  --patch <PATCH_JSON> --policy <POLICY_JSON> --report <COMMIT_REPORT_JSON> --backup-root <BACKUP_ROOT>

# 2. 先 DryRun 预检，再显式 Commit 恢复
.venv\Scripts\python.exe scripts\ue-agent.py patch rollback `
  --manifest <MANIFEST_JSON> --policy <POLICY_JSON> --project <UPROJECT> --backup-root <BACKUP_ROOT> --mode DryRun

.venv\Scripts\python.exe scripts\ue-agent.py patch rollback `
  --manifest <MANIFEST_JSON> --policy <POLICY_JSON> --project <UPROJECT> --backup-root <BACKUP_ROOT> --mode Commit

# 3. 用独立只读导出验证恢复后的资产 Revision 与可加载性
.venv\Scripts\python.exe scripts\ue-agent.py patch verify-rollback `
  --rollback-report <ROLLBACK_REPORT_JSON> --export <EXPORT_DIR>
```

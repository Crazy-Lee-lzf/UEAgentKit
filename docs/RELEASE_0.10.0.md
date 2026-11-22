# UE Agent Kit 0.10.0 发布说明

[English Release Notes](RELEASE_0.10.0_EN.md) · [当前能力状态](PROJECT_STATUS.md) · [MCP 工具目录](TOOL_CATALOG.md) · [CHANGELOG](../CHANGELOG.md)

发布日期：**2026-11-22** · 运行环境：**Unreal Engine 5.6 / Windows x64 / Python 3.11–3.14**（源码保持 UE 5.7 向前兼容，尚未在 UE 5.7 实测验收）

---

## 版本摘要

**0.10.0** 是一次以**架构收敛、降阻提效与可维护性重塑**为核心的版本升级。本版本正式将产品收敛到 **Live Editor 单轨写入 + R0–R3 风险分级 + Project Memory v8 实时记忆 + 双模块 C++ 插件**，大幅削减历史离线写盘和特化实验包袱，同时显著降低了日常本地开发的接入成本。

---

## 核心变更

### 1. Live Editor 单轨写入与 R0–R3 安全门禁

- **风险分级契约**：全部 **67 个对外 MCP 工具**（含 10 个领域聚合 Facade）在 `ue_get_capabilities` 中统一声明 `riskTier`（R0=50 / R1=4 / R2=5 / R3=8），并保持 `capabilities.tools` 与 `list_tools()` 严格一致（含 6 个实验性蓝图工具）。
- **目录级授权与一键预设**：`WritePolicy` 新增 `policyMode: "directory" | "strict"`，支持蓝图派生 DataAsset（`/Game/..._C`）；新增 `ue-agent-mcp.py --mode read|live|dev|ci`（配合 `--allow-root`）与 `RunMcp.ps1 -Mode`，个人开发无需先手写逐字段 JSON 白名单或预先构建离线索引即可接入。
- **独立顶层保存 `ue_save_asset`（R3）**：Live Editor 内存改值与常驻 Save 解耦 `SubprocessWorkflow`（默认 `verification_mode="resident"`，零子进程）；落盘失败/后验异常时立即消费一次性收据并回报完整备份路径与恢复指引。
- **Niagara 写入补齐门禁**：`ue_set_niagara_module_input`（R1）统一纳入写开关与 `WritePolicy` 作用域校验；所有 Facade 响应统一归一化 `"tool"` 为对外注册名。
- **一键只读体检 `ue-agent doctor`**：检查 Python/FTS5、资产索引、记忆库、工程与双模块插件 DLL、Live Editor Bridge、`DefaultEngine.ini` 与 `WritePolicy`，输出精确 `fix` 修复建议。

### 2. Project Memory Schema v8（轻量实时化）

- **无损迁移与 fail-closed 校验**：SQLite 数据库从 v4–v7 无损升级至 **Schema v8**（保留历史表不 `DROP`），新增 v6/v7 迁移起点完整性校验。
- **实时有界召回**：移除离线预计算与挂载体系，改为 `ue_get_task_context` 直接在 SQLite 上执行 **300ms / 3200 字符（约 800 token）** 有界实时召回。
- **被动与主动双通道**：关键 Read 工具（`ue_get_asset`、`ue_inspect_asset_live`、`ue_get_blueprint_graph_context`、`ue_get_compile_errors`）自动附带**纯只读、不改盘**的紧凑 `memoryHints`；`ue_memory` 新增业务别名 `aliases`、紧凑 `search` 卡片、目录 `toc`（<=2000 字符）与批量 `get`（最多 8 条）；支持 C++ `Source/...` 修订锚点、写入防重/长度告警与 `ue-agent memory maintain`（`status`/`compact`/`archive-stale`/`vacuum`）维护命令。

### 3. 多资产 `LiveAssetOverlay` 与 Save 后闭环刷新

- `LiveAssetOverlay` 从仅覆盖 Blueprint 扩展到 `DataTable`、`DataAsset` 与 `MaterialInstanceConstant`（结合 `editor.inspectAssetLive` 与磁盘 SHA-256）。
- `ue_save_asset` 成功后自动刷新会话内 Overlay（`overlayRefreshed`）并精准失效关联记忆记录（`memoryInvalidatedRecordIds`），全程零子进程。

### 4. 双模块 C++ 插件拆分与深度瘦身

- 将 25 个纯 C++ Automation Test `.cpp` 从 `UEAgentKitEditor` 迁出至独立模块 **`UEAgentKitEditorTests`**（保留 `UCLASS`/`USTRUCT` 夹具在主模块，保证 `/Script/UEAgentKitEditor.*` 路径零破坏），生产主 DLL 体积较 0.9.0 基线显著缩减。
- 纳入 0.9.0 之后全部稳定性修复：共享唯一键导入容错、索引写入后 `quiesce_database`、分块与 `-RegistryOnly` 导出不降级、结构化属性对象引用（Object/Class/SoftObject/SoftClass）、`memory validate` 区分无修订行与缺失资产、以及 `FMeshNaniteSettings::bPreserveArea` 的 `UE_VERSION_NEWER_THAN_OR_EQUAL(5, 7, 0)` 向前兼容保护。

### 5. 公开文档与契约全面重整

- 重写 `README.md` / `README_EN.md` 及核心 `docs/` / `spec/`，清理过时文档并将 `0.4.4`–`0.9.0` 历史发布说明归档至 `docs/releases/`。

---

## 破坏性变更与移除项

1. **移除离线写盘 Commandlet 轨道**：删除 `AssetPatchCommandlet`、`BlueprintPatchCommandlet`、`scripts/RunPatch.*`、`scripts/RunRollback.*`。离线 Commandlet 仅保留只读导出（`AssetCatalogExport`、`BlueprintContextExport`、`ReflectionExport`）。
2. **移除 5 组专用动画算法工具及 `IKRig` 强依赖**：移除 Retarget Postprocess、Animation Scale Fix、Additive Animation Diagnosis/Evaluation/BasePoseFix、Character Ground Contact、Skeletal Secondary Motion（保留通用动画资产只读 Reader）。
3. **移除重型离线 Memory 子系统**：删除 `memory_mount/`、`memory_vector` / `backfill-embeddings`、`memory_l0`、`memory_distill`、`memory_injection`、`memory_preflight`。
4. **移除遗留 P7–P9 测试布局通道与 `PythonScriptPlugin` 依赖**。
5. **`ue_set_niagara_module_input` 门禁收紧**：不再对只读 `--enable-live-editor` 会话暴露，需开启写开关并通过 `WritePolicy` 校验。

---

## 验证范围与已知限制

- **本版已验证**：Windows x64 / Python 3.12 全量 Python 单测、`ruff`、`ValidateRelease.py --expected-version 0.10.0 --require-release-docs`、以及 UE 5.6.1 Direct Build 双模块插件编译（`UEAgentKitEditor` + `UEAgentKitEditorTests`）。
- **尚未验证**：UE 5.7 原生引擎编译与运行（源码已做向前兼容保护，待在真实 UE 5.7 环境实测）；新双模块 DLL 的完整真机 UE Editor 交互冒烟请结合目标工程执行。
- **延续不变的边界**：PIE 保持只读诊断；暂不提供资产创建/复制/重命名/删除、通用关卡写入、任意 Python/Shell/Console/UObject 反射执行及自动 `Save All`。

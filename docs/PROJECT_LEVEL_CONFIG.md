# 项目级配置、WritePolicy 与 INI 门禁

> **TL;DR（三句话看懂）**
> 1. **两种 Policy 模式**：`policyMode: "directory"`（按 `/Game/...` 目录边界授权，适合日常开发；支持 `--mode dev --allow-root` 零配置内存合成）与 `policyMode: "strict"`（逐字段 / 逐类白名单，**CI 模式强制要求**）。
> 2. **零参数 Policy 自动解析**：省略 `--policy` 时，服务器按 `<ProjectDir>/Config/UEAgentKit/manifest.json` -> 工具仓 `config/projects/manifest.json` 顺序解析默认或 `--policy-profile` 指定策略。
> 3. **双门禁保护**：子进程独立校验、实验性 Blueprint 图修改与自动布局均要求 **MCP 启动参数 + 目标工程 `[UEAgentKit]` INI 双重开启**。

[快速上手](AGENT_QUICKSTART.md) · [引用安全策略](REFERENCE_POLICY.md) · [Patch Schema 规范](../spec/PATCH_SCHEMA.md)

---

## 一、`policyMode`: `directory` vs `strict`

| 对比项 | `policyMode: "directory"` | `policyMode: "strict"` |
|---|---|---|
| **典型用途** | 本地日常开发、`--mode dev` | CI 自动化校验、生产受控写入 |
| **目录范围限制** | 强制限制在 `allowedAssetRoots`（必须为 `/Game/...`） | 强制限制在 `allowedAssetRoots` |
| **类与字段白名单** | `allowedAssetClasses` 可为空（放开授权目录内可写类），且不强制逐字段列举 | **强制校验** `allowedAssetClasses`、`allowedAssetProperties` / `allowedMaterialParameters` / `allowedDataTableFields` |
| **`--mode ci` 允许度** | **拒绝**（`--mode ci` 显式报错禁止 `directory` 模式） | 允许 |
| **Blueprint DataAsset** | 支持 `/Game/Path/Asset.Asset_C` 类路径 | 支持 `/Script/...` 与 `/Game/..._C` 显式列举 |

### 示例 A：`directory` Policy（可直接用于项目自管 JSON，也可由 `--mode dev --allow-root /Game` 自动合成）

```json
{
  "schemaVersion": "1.0",
  "policyMode": "directory",
  "validationEnabled": true,
  "commitEnabled": true,
  "allowedProjectNames": ["MyGame"],
  "allowedAssetRoots": ["/Game/Gameplay", "/Game/UI"],
  "allowedReferenceRoots": ["/Game"],
  "allowedOperations": [
    "setVariableDefault",
    "setComponentProperty",
    "setPinDefault",
    "setBlueprintDescription",
    "setAssetProperty",
    "setAssetReferenceProperty",
    "setAssetStructuredProperty",
    "setMaterialInstanceScalarParameter",
    "setMaterialInstanceVectorParameter",
    "setMaterialInstanceTextureParameter",
    "setMaterialInstanceStaticSwitchParameter",
    "setDataTableCell",
    "setDataTableRowFields",
    "addDataTableRow",
    "removeDataTableRow",
    "renameDataTableRow"
  ],
  "allowedAssetClasses": [],
  "allowedAssetProperties": [],
  "allowedMaterialParameters": [],
  "allowedDataTableFields": [],
  "requireRevision": true,
  "rejectDirtyPackages": true,
  "maxAssetsPerPatch": 16,
  "maxOperationsPerAsset": 16,
  "maxValueBytes": 65536
}
```

> 注意：即使 `commitEnabled: false` 或 `policyMode: "directory"`，`allowedOperations` 也必须是非空唯一数组且每项都属于已注册 Operation。需要更严格的 `strict` 示例可参考 [`config/write-policy.example.json`](../config/write-policy.example.json)。

---

## 二、零参数 Policy 自动解析（`manifest.json`）

当未使用 `--mode dev` 合成内存策略、且未显式传 `--policy` 时，只要开启 `--enable-write-tools` 并传入 `--project`，服务端会按以下顺序查找并加载策略：

1. `<ProjectRoot>/Config/UEAgentKit/manifest.json`（推荐放在项目仓库内由团队维护）
2. `<TOOL_ROOT>/config/projects/manifest.json`（工具仓内置回退映射）

`manifest.json` 示例（详见 [`config/projects/manifest.json`](../config/projects/manifest.json)）：

```json
{
  "schemaVersion": "1.0",
  "projects": {
    "MyGame": {
      "default": "dev-directory.json",
      "profiles": {
        "read": "ci-readonly.json",
        "ci-strict": "ci-strict.json"
      }
    }
  }
}
```

使用时仅传 `--policy-profile ci-strict` 即可切换对应文件；显式传入 `--policy` 时永远覆盖自动解析。

---

## 三、Unreal 工程侧 `[UEAgentKit]` INI 双门禁开关

以下高风险或重资源能力在运行期遵循 **双门禁**（目标工程 `Config/DefaultEngine.ini` + MCP 命令行参数同时启用才生效）：

| 能力 | 工程 INI（`[UEAgentKit]`） | MCP Server 启动开关 | 说明 |
|---|---|---|---|
| **独立验证/刷新索引子进程** | `SubprocessWorkflow=True` | `--enable-subprocess-workflow` | 仅当需要 `verification_mode="immediate"` 或 `ue_patch(action="refresh_index")` 拉起 `UnrealEditor-Cmd.exe` 时开启；日常 `resident` Save 不需要 |
| **蓝图结构编辑（统一开关，0.11.0-preview）** | `BlueprintStructuralEdit=True` | `--mode dev` 默认启用（或 `--enable-experimental-graphpatch-edit --enable-experimental-node-spawn`） | 统一解锁 `ue_blueprint_edit` 的原子图 Patch（含 Action Registry 节点、事件、变量）、函数/局部变量、SCS 组件树与蓝图接口（向后兼容旧 `ExperimentalGraphPatchEdit` / `ExperimentalNodeSpawn`） |
| **地图 / World Partition / HLOD 结构编辑（0.11.0-preview）** | `WorldStructuralEdit=True` | `--mode dev` 或 `--enable-write-tools --enable-live-editor`（`save_map` 另需 `--enable-commit-tools`） | 解锁 `ue_world_edit`（WorldSettings、WP、LevelInstance、DataLayer、HLODLayer、地图生命周期、Actor/Component 批量编辑与显式 `save_map`）；只读巡检 `ue_world` 无需此开关 |
| **实验性蓝图自动布局落盘** | `ExperimentalGraphLayoutApply=True` | `--enable-experimental-graph-layout-apply` | 允许将 `LayoutPlan` 坐标写回活跃蓝图编辑器并保存 |

`Config/DefaultEngine.ini` 配置示例（仅在需要开启的测试或开发工程中配置）：

```ini
[UEAgentKit]
SubprocessWorkflow=False
BlueprintStructuralEdit=False
WorldStructuralEdit=False
ExperimentalGraphLayoutApply=False
```

> 可运行 `ue-agent doctor --project "<PROJECT_ROOT>\ProjectName.uproject"` 一键检查工程 INI 开关与实际策略是否一致。

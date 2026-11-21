# UEAgentKit Patch Schema 1.0 与 WritePolicy 契约

> **摘要**
> 1. **Live 单轨执行与 Schema 延续**：[`patch.schema.json`](patch.schema.json) 继续作为所有受控修改请求的标准描述与校验契约；修改一律通过 Live Editor Bridge 在原子 `FScopedTransaction` 中执行（已移除离线写盘 Commandlet）。
> 2. **双模式 `WritePolicy`**：支持 `policyMode: "strict"`（CI 强制，需显式类与逐字段白名单）与 `policyMode: "directory"`（日常开发按 `/Game/...` 授权根目录约束）；全面支持 `/Game/..._C` Blueprint DataAsset 类路径。
> 3. **16 项已注册 Operation**：覆盖蓝图默认/组件/Pin/描述、通用标量/引用/结构化属性、材质实例参数与 DataTable 单元格/行编辑。

---

## 1. Patch Schema 与示例校验

- 机器 Schema 位于 [`patch.schema.json`](patch.schema.json)（`schemaVersion: "1.0"`）。
- 仓库内 16 个示例补丁位于 `examples/patches/*.json`，随 `scripts/ValidateRelease.py` 与单元测试持续验证。
- 每份 Patch 绑定单一 `projectName` 与目标资产的 `expectedAssetPath` / `expectedRevision`，严禁通配符批量改写多个未声明资产。

---

## 2. 已注册 Operation 列表（16 项）

| 分类 | Operation | 对应首选高层工具 | `LIVE_WRITE_OPERATION_REGISTRY` 支持 |
|---|---|---|---|
| **Blueprint** | `setVariableDefault`, `setComponentProperty`, `setPinDefault` | `ue_set_property` | 是 |
| **Blueprint 元数据** | `setBlueprintDescription` | `ue_patch(action="plan")` | 仅 Plan / Schema（无 live 改值入口） |
| **通用 UObject 属性** | `setAssetProperty`, `setAssetReferenceProperty`, `setAssetStructuredProperty` | `ue_asset_property` | 是 |
| **MaterialInstanceConstant** | `setMaterialInstanceScalarParameter`, `setMaterialInstanceVectorParameter`, `setMaterialInstanceTextureParameter`, `setMaterialInstanceStaticSwitchParameter` | `ue_set_property(action="material_parameter")` | 是 |
| **DataTable** | `setDataTableCell`, `setDataTableRowFields`, `addDataTableRow`, `removeDataTableRow`, `renameDataTableRow` | `ue_datatable` | 是 |

---

## 3. WritePolicy 校验契约（`directory` vs `strict`）

Policy 文档核心字段与规则（由 `patches.validate_policy_document` 执行）：

| 字段 | 规则 |
|---|---|
| `schemaVersion` | 必须为 `"1.0"` |
| `policyMode` | `"strict"`（默认）或 `"directory"`；`--mode ci` 下拒绝 `"directory"` |
| `validationEnabled` / `commitEnabled` | 布尔值；`commitEnabled=true` 才允许显式保存落盘 |
| `allowedProjectNames` | 非空唯一项目名数组，启动时匹配目标 `.uproject` 文件名 |
| `allowedAssetRoots` | 非空唯一 `/Game` 目录前缀数组；**严禁 `/Engine` 或只读插件目录** |
| `allowedOperations` | 非空唯一数组，所有条目必须存在于 `OPERATION_REGISTRY` |
| `allowedAssetClasses` | `"strict"` 模式要求非空数组；`"directory"` 模式允许为 `[]`；格式支持 `/Script/Module.Class` 或 `/Game/Pkg.Asset_C` |
| `allowedAssetProperties` | `<ClassPath>#<Property.Path>` 格式（同样支持 `/Game/..._C#Property.Path`）；`"strict"` 模式用于限制 `setAsset*Property` |
| `allowedMaterialParameters` | `<ClassPath>#<Scalar\|Vector\|Texture\|StaticSwitch>#<ParamName>` |
| `allowedDataTableFields` | `/Script/Engine.DataTable#<RowStructPath>#<ColumnName>` |
| `allowedReferenceRoots` / `allowedReferenceClasses` | 约束对象/软引用写入目标；`allowedReferenceClasses` 支持 `/Script/...` 与 `/Game/..._C` |
| `maxAssetsPerPatch` / `maxOperationsPerAsset` / `maxValueBytes` | 正整数上限护栏（如单值不超过 64 KiB） |

> 参考模板见 [`config/write-policy.example.json`](../config/write-policy.example.json) 与项目级自动解析说明 [`docs/PROJECT_LEVEL_CONFIG.md`](../docs/PROJECT_LEVEL_CONFIG.md)。

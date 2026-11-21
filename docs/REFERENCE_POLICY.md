# 跨资产引用与路径安全策略（WritePolicy）

> **TL;DR（三句话看懂）**
> 1. **只写 `/Game/` 授权目录**：所有 Policy 强制拒绝 `/Engine`、插件只读内容与 `/Game/` 之外路径。
> 2. **支持 Blueprint DataAsset 类（`/Game/..._C`）**：无论资产类型还是引用类型校验，均支持原生类（`/Script/...`）与蓝图生成类（`/Game/Package.Asset_C`）。
> 3. **双模式协同**：日常 `--mode dev` 使用 `policyMode: "directory"` 免去逐字段登记；`strict` 模式与引用写入继续受 `allowedReferenceRoots` / `allowedReferenceClasses` 严格把关。

[项目级配置](PROJECT_LEVEL_CONFIG.md) · [Patch Schema 规范](../spec/PATCH_SCHEMA.md) · [安全边界示例](../config/write-policy.example.json)

---

## 一、核心安全校验规则

| 校验项 | 含义与合法格式 | 说明 |
|---|---|---|
| **`allowedAssetRoots`** | 非空唯一字符串数组，每项必须以 `/Game` 开头 | 决定允许修改哪些目录下的资产；禁止 `/Engine` 或插件目录 |
| **`allowedAssetClasses`** | 原生类 `/Script/Module.Class` 或蓝图类 `/Game/Pkg.Asset_C` | `strict` 模式必填；`directory` 模式可留空数组 `[]` |
| **`allowedReferenceRoots`** | 合法 `/Game/...` 目录前缀数组 | 执行 `setAssetReferenceProperty` 或含引用的结构化写入时，目标引用路径必须落入此白名单前缀下（可空数组禁止跨引用） |
| **`allowedReferenceClasses`** | `/Script/Module.Class` 或 `/Game/Pkg.Asset_C` | 可选限制目标被引用对象的类；空或未设置时按类路径合法性与引擎规则检查 |
| **`allowedAssetProperties`** | `<ClassPath>#<Property.Path>` | `strict` 模式下针对 `setAssetProperty` / `setAssetReferenceProperty` / `setAssetStructuredProperty` 的逐属性白名单 |
| **`allowedDataTableFields`** | `/Script/Engine.DataTable#<StructPath>#<Column>` | `strict` 模式下限制可改的 DataTable 行结构字段 |

---

## 二、引用写入为什么需要独立白名单？

资产间的硬引用/软引用（Object、Class、SoftObject、SoftClass）容易把测试/未审核资源链入主流程或触发意外 Cook 依赖：

1. 通过 `ue_asset_property(action="set_reference", ...)` 写入任何引用时，Live Bridge 与 Python Policy 会同时核对：
   - 被修改资产本身在 `allowedAssetRoots` 内；
   - 被引用的目标路径（若非置空 `None`）落入 `allowedReferenceRoots`（绝不引用 `/Engine` 临时对象或未授权目录）；
   - 目标对象可由编辑器安全解析且类路径符合 `allowedReferenceClasses`（若配置）。
2. 在 `--mode dev` 默认合成的目录策略中，`allowedReferenceRoots` 默认沿用授权的 `--allow-root`（默认为 `["/Game"]`），方便日常联调；在 `--mode ci` 下必须配置严格的 `strict` Policy JSON，显式收窄引用目录与目标类。

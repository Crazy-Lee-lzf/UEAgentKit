# UEAgentKit Live Editor Bridge 1.0 契约

> **摘要**
> 1. **双模块插件边界**：Bridge 运行时位于 `UEAgentKitEditor`（生产编辑模块），与纯原生测试模块 `UEAgentKitEditorTests` 解耦；当前已验证基线为 **UE 5.6 / 5.7（已于 UE 5.6.1 与 UE 5.7.4 / Windows x64 构建与自动化测试通过）**。
> 2. **固定端口发现与强工程握手**：插件启动时写 `<ProjectDir>/Saved/UEAgentKit/EditorBridge.json`，Python 客户端在每次调用前校验协议版本、`projectName`、`projectPathHash`（`sha1:`）与超时边界（默认 2s）。
> 3. **单轨写入核心 RPC**：支持 `editor.inspectAssetLive`（覆盖 Blueprint / DataTable / DataAsset / MaterialInstanceConstant）、原子事务写入、`editor.saveAuthorizedAsset`、只读 PIE 诊断与受双门禁保护的实验性 Graph/Layout 接口。

---

## 1. 模块布局与验证基线

- **插件描述**：[`Plugin/UEAgentKit/UEAgentKit.uplugin`](../Plugin/UEAgentKit/UEAgentKit.uplugin)
  - `UEAgentKitEditor`：运行期 Editor 模块（Live Bridge 服务、只读观察、PIE 只读诊断、资产/蓝图/DataTable/材质/Niagara 编辑与只读导出 Commandlet）。
  - `UEAgentKitEditorTests`：纯 C++ Automation Tests 模块，不承载生产业务链路。
- **平台口径**：已验证 **UE 5.6 / 5.7（UE 5.6.1 与 UE 5.7.4 / Win64）**；改动 C++ 时需保持 UE 5.6 与 UE 5.7 双引擎兼容编译。
- **离线写盘已移除**：不存在 `AssetPatchCommandlet` 或 `BlueprintPatchCommandlet`；实时写入一律通过本 Bridge 在运行中的 Editor 主线程 `FScopedTransaction` 内完成。

---

## 2. 发现描述符与安全握手

插件监听 `127.0.0.1` 动态回环端口，并将只读描述符写入：
`<ProjectDir>/Saved/UEAgentKit/EditorBridge.json`

关键字段与硬限制：
- `DESCRIPTOR_SCHEMA_VERSION = "1.0"`、`PROTOCOL_SCHEMA_VERSION = "1.0"`
- `MAX_DESCRIPTOR_BYTES = 64 KiB`、`MAX_RESPONSE_BYTES = 1 MiB`
- 工程身份校验：`projectName` + `projectPathHash`（`sha1:` 规范化 `.uproject` 路径哈希），拒绝跨工程串连。
- MCP 工具参数永不接受自定义主机/端口或 Bridge URL；客户端只在启动阶段由 `--project` 推导绑定。

---

## 3. 核心 `editor.*` RPC 方法族

### 3.1 只读编辑态与上下文聚合

| 方法名 | 对应能力与说明 |
|---|---|
| `editor.status` | 握手健康、工程标识、插件已开启 capability 列表（含实验开关态） |
| `editor.getEditorContext` | 单次聚合选区、打开资产、脏包、当前关卡、聚焦蓝图与输出日志 |
| `editor.getSelection` / `getOpenAssets` / `getDirtyAssets` / `getCurrentLevel` | 细粒度只读编辑态快照 |
| `editor.getOutputLog` / `editor.getCompileErrors` | 有界日志环与蓝图编译错误快照 |
| `editor.inspectAssetLive` | 统一 Live 资产检查，支持 **Blueprint**、**DataTable**、**DataAsset**（`/Script/*` 及 `/Game/..._C`）与 **MaterialInstanceConstant**（供 `LiveAssetOverlay` 使用） |
| `editor.getNiagaraModuleStack` | 读取 Niagara 发射器/系统模块输入栈 |
| `editor.getBlueprintGraphSelection` / `getBlueprintGraphContext` / `getFocusedBlueprintGraphContext` | 读取普通蓝图图表节点、连线、引脚与选区（仅支持普通 Blueprint 编辑器） |
| `editor.getBlueprintGraphLayoutPreflight` / `getFocusedBlueprintGraphLayoutProjection` | 布局预览与完整性预检 |
| `editor.world.inspect` | 地图只读检查（`list_maps`、`inspect_world`、`inspect_world_partition` 含 Cell/ActorDesc 分布、`inspect_level_instances`、`inspect_data_layers`、`inspect_hlod_config`、`query_actors`、`inspect_actor`、`analyze_hlod` 产物覆盖率/空壳/无效引用/重复代理/跨地块合并与分阶段诊断，支持双 Hash 适配与未加载 External Actor / `FLevelInstanceActorDesc` 只读检查） |
| `editor.batchTask.start` / `status` / `cancel` | 当前世界分帧有界扫描任务（如 `scanCurrentWorld`） |

### 3.2 导航、校验与只读测试（R0）

- `editor.openAsset` / `editor.focusAsset` / `editor.syncContentBrowser` / `editor.focusActor`
- `editor.compileBlueprint` / `editor.validateAsset` / `editor.validateFolder` / `editor.runAutomationTest`（精确测试名，单参与者）

### 3.3 PIE 运行期只读诊断（R0）

- `editor.getPieState`、`editor.getPieWorldContexts`、`editor.listPieActors`、`editor.inspectPieActor`、`editor.getPieScalars`、`editor.listPieObjectProperties`、`editor.readPieObjectProperties`
- 严格只读：不启停 PIE、不注入输入、不支持写内存或调用任意 UFunction；属性读取附带反射声明类 `declaringClassPath`（源自 `FProperty::GetOwnerClass()`）。

### 3.4 原子内存修改与显式 Save（R1–R3）

- **单/多属性与 Niagara**：`editor.applyAssetPropertyLive`、`editor.undoAssetPropertyLive`、`editor.discardAssetPropertyLive`、`editor.verifyAssetPropertyLiveFast`、`editor.setNiagaraModuleInput`
- **节点坐标移动**：`editor.beginBlueprintEditSession`、`editor.moveBlueprintNode`、`editor.moveBlueprintNodes`、`editor.endBlueprintEditSession`
- **显式授权保存（R3）**：`editor.saveAuthorizedAsset`（强制校验单包 `/Game/` 路径、包脏状态与确认收据，**永不 Save All**）
- **蓝图结构编辑与布局（统一门禁 `[UEAgentKit] BlueprintStructuralEdit=True`，向后兼容旧实验开关）**：
  - `editor.focusBlueprintGraph`
  - `editor.previewBlueprintPatchExperimental` / `editor.applyBlueprintPatchExperimental` / `editor.saveBlueprintPatchExperimental`（支持 10 种原子操作、多轮脏包连续修改、`replaceExisting` 换线与泛化删节点）
  - `editor.applyBlueprintStructEdit`（覆盖 `createFunction`、`editFunctionSignature`、`removeFunction`、`createLocalVariable`、`removeLocalVariable`、`addComponent`、`removeComponent`、`reparentComponent`、`addInterface`、`removeInterface`）
  - `editor.applyBlueprintGraphLayoutExperimental` / `editor.saveBlueprintGraphLayoutExperimental`
  - `editor.inspectAssetLive` 针对 Blueprint 额外返回 `ubergraphPages`、`functionGraphs`、`implementedInterfaces` 与 `components`（SCS 组件树）。
- **地图 / World Partition / Level Instance / DataLayer / HLOD / Actor 结构编辑（统一门禁 `[UEAgentKit] WorldStructuralEdit=True`）**：
  - `editor.world.previewEdit` / `editor.world.applyEdit`：覆盖 P0-A（`set_world_settings`、`configure_world_partition` 双适配 `RuntimeHashSet`/`RuntimeSpatialHash`、`edit_level_instance`/`batch_edit_level_instances` 含未加载实例 `Embedded`↔`Standalone` 切换、`add_level_instance`/`remove_level_instance`、`manage_hlod_layer`/`configure_hlod_layer`、`batch_configure_maps` 最多 64 图）与 P0-B（`create_map`/`duplicate_map` 含 OFPA External Actors/Objects、`open_map`/`close_map` 带脏包保护、`release_external_actors`、`spawn_actor`/`duplicate_actor`/`delete_actor`、`set_actor_properties`/`batch_edit_actors` 含未加载 External Actor 引用钉住、`manage_data_layer`/`assign_data_layers`、`manage_sublevel`），均运行在原子 `FScopedTransaction` 内且不自动 Save。
  - `editor.world.save`：显式 R3 地图包保存（支持 `.umap`、OFPA `__ExternalActors__` / `__ExternalObjects__` 及关联 `/Game/` 资产，支持 `dryRun=true` 预览脏包列表与保存后自动释放已钉住的干净 External Actor 引用，绝不 Save All）。

> 运行安全不变量：任何时候 PIE 处于运行态时拒绝持久化或破坏性资产修改；每次写入均在单次 `FScopedTransaction` 中完成并自动校验可读回。

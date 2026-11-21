# 查询模式与 LiveAssetOverlay 说明

> **TL;DR（三句话看懂）**
> 1. **离线索引 + 实时覆盖 = 真实上下文**：`ue_get_asset` 在保留静态 SQLite 引用与符号结构的同时，自动通过 **`LiveAssetOverlay`** 拉取 `Blueprint`、`DataTable`、`DataAsset`（含 `/Game/..._C`）与 `MaterialInstanceConstant` 在 Editor 内存里的最新未保存修改。
> 2. **三档查询路径各司其职**：全库索引模式（离线+在线）、`--mode dev` 轻量实时模式（无索引也可先改后查），以及 `--pure-live`（零 SQLite 16 工具纯诊断）。
> 3. **Save 后自动保鲜**：每次 `ue_save_asset` 成功落盘，Post-Save Hook 会即时刷新 Overlay 并对受影响记忆做定向失效，不再依赖拉起离线 Commandlet。

[工具目录](TOOL_CATALOG.md) · [构建与运行](BUILD_AND_RUN.md) · [新鲜度契约](../spec/INDEX_FRESHNESS.md)

---

## 一、四种查询与感知形态对比

| 形态 | 需要 SQLite 索引吗？ | 需要运行中 UE Editor 吗？ | 擅长回答的问题 |
|---|---|---|---|
| **纯静态索引（`--mode read`）** | **需要** | 不需要 | 全工程搜索、反向引用链 `ue_find_references`、`ue_analyze_change_impact`、C++ 符号 |
| **索引 + Live 融合（`--mode live` / `dev` + DB）** | **需要** | **需要** | 上述静态图谱 **+** `LiveAssetOverlay` 未保存变量/表行/材质实时值 **+** PIE 只读 |
| **轻量开发直连（`--mode dev` 无 DB）** | 不需要 | **需要** | Live Bridge 读写、编译、资产校验、Atom 事务、显式 Save 与 `resident` 验证 |
| **极简纯实时（`--pure-live`）** | 绝不打开 | **需要** | 快速只读观察当前编辑器选区、打开资产、报错与 PIE 状态（固定 16 个工具） |

---

## 二、`LiveAssetOverlay` 工作原理

当 MCP Server 同时接通 Live Editor Bridge 时，`ue_get_asset` 与内部上下文融合会自动执行如下覆盖（Overlay）逻辑：

```text
  ue_get_asset(asset_path)
    ├── 1. 读取静态 SQLite 索引快照（资产元信息、C++ 继承/引用关系）
    └── 2. 若 asset_path 属于可覆盖类型且当前非 World：
           ├── 支持类：Blueprint / DataTable / MaterialInstanceConstant / DataAsset (/Script/* 及 /Game/*_C)
           ├── 调用 Bridge: editor.inspectAssetLive + 检查磁盘包 SHA-256 Revision
           ├── 若检测到 Editor 内存脏状态或磁盘包 SHA-256 较索引更新：
           │      └─ 将最新变量默认值、组件属性、DataTable 行或材质参数叠加到响应并标记 overlay 状态
           └── 附带实时 Project Memory 命中的 memoryHints
```

这解决了过去“在编辑器改了值但尚未重跑离线导出时，Agent 读 `ue_get_asset` 却读回旧快照”的常见问题。

---

## 三、Save 后的零子进程保鲜闭环

1. **写入内存**：`ue_asset_property` / `ue_live_write` / `ue_set_property` 改完资产后，Editor 包变为 Dirty；`LiveAssetOverlay` 即可实时反映最新值。
2. **显式保存（`ue_save_asset`）**：默认 `verification_mode="resident"` 直接在常驻流程完成写盘与校验，**不冷启动外部 `UnrealEditor-Cmd.exe`**。
3. **Post-Save Hook 自动响应**：
   - 刷新本地 `LiveAssetOverlay` 缓存并返回 `overlayRefreshed`；
   - 按变更资产路径触发 Project Memory 定向修订检查并返回 `memoryInvalidatedRecordIds`。
4. **独立离线重载（按需）**：仅在明确需要双进程冷加载认证时，才使用 `verification_mode="immediate"` 或 `ue_patch(action="refresh_index")`（受 `SubprocessWorkflow=True` + `--enable-subprocess-workflow` 双门禁约束）。

# UE Agent Kit 路线图

> **TL;DR**：UE Agent Kit 已完成 **Live Editor 单轨写入 + R0–R3 风险分级 + Project Memory v8** 整合，并在 `0.11.0-preview` 落地了 **蓝图结构编辑 B1–B4**、**World Partition / 关卡 / HLOD 全链路（P0+P1）** 与 **UE 5.6.1 / 5.7.4 双引擎验证**。下一步重点是 Phase P2/P3 自动化场景与流送/性能评测闭环，随后统一收口发布 `0.11.0`。

当前版本 **0.10.0**（版本基线以 `pyproject.toml` 与 `Plugin/UEAgentKit/UEAgentKit.uplugin` 为准；详见 [0.10.0 发布说明](RELEASE_0.10.0.md)）。

[English Roadmap](ROADMAP_EN.md) · [当前能力状态](PROJECT_STATUS.md) · [文档导航](README.md)

---

## 架构主线：三源融合与冷热分层

AI-Native UE 开发环境围绕三类**正交且互补的事实源**运转：

| 层次 | 事实源 | 适用耗时 / 精度特征 | 对应能力 |
|---|---|---|---|
| **热层（Live）** | 运行中的 Unreal Editor 内存（TCP Bridge） | 毫秒级，反映未保存修改与当前焦距 | 选中状态、编译错误、LiveAssetOverlay、PIE 只读观测、`FScopedTransaction` 写入 |
| **温层（Project Memory v8）** | 本地项目 SQLite 记忆库 | 毫秒级有界召回（300ms / 3200 字符上限） | 架构规则、已知坑、业务别名、随 Read 附带只读 Hints、Post-Save 自动失效 |
| **冷层（Static Index）** | SQLite FTS5 + 离线只读导出 | 全量工程结构、反向引用图、C++ 符号 | `ue_search`、影响面分析 `ue_analyze_change_impact`、语义 Diff、信任 Verdict |

---

## 演进阶段总览

| 阶段 | 状态 | 核心交付 |
|---|---|---|
| **0.4–0.9.0 基线** | 已发布 | 离线只读索引（Blueprint/Asset/C++/Reflection）、Live Editor Bridge、PIE 只读、DataTable/Material/Niagara、P4 协助与原子 GraphPatch 原型 |
| **0.10.0 架构整合** | 当前发布 | 移除离线写盘 Commandlet 与专用动画族；双模块插件（`UEAgentKitEditor` + `UEAgentKitEditorTests`）；工具面整合为 67 个工具 / 10 个聚合 Facade；R0–R3 风险分级与 `--mode dev/read/live/ci`；`policyMode: "directory"`；Project Memory v8 实时召回与多资产 `LiveAssetOverlay`；`ue-agent doctor` |
| **0.11 蓝图结构编辑与 World/HLOD（预览分支）** | 预览中（`0.11.0-preview`） | **蓝图结构编辑 B1–B4**（多轮脏包编辑、高频 K2 节点/事件/全类型与容器变量、函数与局部变量、Actor SCS 组件树与蓝图接口，统一 `[UEAgentKit] BlueprintStructuralEdit=True` 门禁）与 **World Partition / 关卡 / HLOD P0+P1**（`ue_world`、`ue_world_edit`、`analyze_hlod`、独立 Commandlet 编排 CLI `scripts/hlod_build.py`，统一 `[UEAgentKit] WorldStructuralEdit=True` 门禁）均已落地，并完成 **UE 5.6.1 与 UE 5.7.4 双引擎构建及自动化测试 + UE 5.7.4 真机 WP/多级 HLOD/PIE 流送实测**；后续推进 Phase P2/P3（声明式测试场景与运行期流送/性能采集）并准备 `0.11.0` 发版 |

---

## 永久安全边界（不会放宽的非目标）

无论工具与自动化如何扩展，以下运行时不变量保持长期有效：

1. **默认只读**：写操作、Package Save 与实验性图修改必须显式启用，不把全工程写权限设为默认。
2. **绝不提供万能逃生口**：不暴露任意 UObject 反射方法调用，不暴露任意 Python / Shell / UE Console 执行。
3. **只写授权 `/Game/` 目录**：拒绝 `/Engine` 与只读插件内容，内存修改始终包在原子 `FScopedTransaction` 内支持 Undo。
4. **绝不自动 Save All**：`Save` 永远是带恢复点备份与显式确认的独立动作。
5. **人机分工**：Perforce `submit` / `revert` / `delete` 与二进制 `.uasset`/`.umap` 冲突裁决永远由开发者本人执行。

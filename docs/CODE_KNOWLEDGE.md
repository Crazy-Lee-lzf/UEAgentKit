# C++ 代码知识与 Unreal 反射索引

> **TL;DR（三句话看懂）**
> 1. **一库打通 C++ 与蓝图**：`RunCodeKnowledge.cmd` 解析工程 `Source/` 下的 C++ 头文件/源码并与 `ReflectionExport` 反射导出合并，写入统一的 `.data\ue_agent_kit.sqlite3`（使用 `profile="code"` 区分）。
> 2. **支撑影响面分析与记忆锚点**：静态继承/实现/`#include` 引用边让 `ue_analyze_change_impact` 能够沿反向引用图找到受影响的蓝图消费者；`Source/...` 路径也能作为 Project Memory 的修订锚点。
> 3. **诚实边界**：面向 UE 宏观结构、符号、继承与反射元数据检索，**不是全量 Clang AST 编译器，也不推断虚函数/委托运行时动态分派**。

[构建与运行](BUILD_AND_RUN.md) · [MCP 工具目录](TOOL_CATALOG.md) · [Memory v8 架构](MEMORY_ARCHITECTURE.md)

---

## 一、构建代码与反射索引

```powershell
# 完整流程：索引 Source/ C++ 源码 + 运行 UE ReflectionExport 并合并
scripts\RunCodeKnowledge.cmd `
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" `
  -EngineRoot "<UE_5.6>"

# 仅改了 C++ 头文件/源码、不想拉起 UE 做反射导出时：
scripts\RunCodeKnowledge.cmd `
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" `
  -CodeOnly
```

底层对应的两个细粒度 CLI 命令：
- `ue-agent.py index code <project_root> --database <db>`（支持重复传入 `--source-root`，默认 `Source`）
- `ue-agent.py index reflection <reflection_dir> --database <db>`（导入 `RunReflectionExport.cmd` 产物 `reflection.json`）

---

## 二、索引内容与检索边界

| 数据维度 | 覆盖范围 | 明确不宣称范围 |
|---|---|---|
| **C++ 源码符号（`CppSourceFile`）** | `class` / `struct` / `enum` 定义、`inherits` 继承关系、`include` 依赖边 | 不做全量宏展开与模板实例化求值 |
| **UE 反射导出（`ReflectionExport`）** | `UCLASS` / `USTRUCT` / `UENUM` / `UFUNCTION` / `UPROPERTY` 及 `inherits` / `implements` | 仅限 UE 反射可见类型；不含非反射私有实现细节 |
| **Profile 隔离** | 代码资产在库中标记为 `profile="code"`；常规 `ue_search` 默认查非代码资产，需传 `profile="code"` 或通过 `ue_get_task_context` 自动补充 | 不污染纯策划/美术资产检索排序 |
| **影响面分析（`ue_analyze_change_impact`）** | 从受改动的 C++ 符号或资产出发，按反向引用 BFS（`defaultDepth=2`）列出消费方与建议验证目标 | 仅基于静态可证引用边；`supportsRuntimeSensitivityClassification` 明确标为 `false` |
| **Memory `Source/...` 锚点** | Project Memory 记录可绑定 `Source/...` 文件指纹，与 `/Game/...` 资产 Revision 同等待遇 | 源码锚点基于文件指纹变化判定，不替代人工代码 Review |

---

## 三、常用 Agent 配合方式

- **改 C++ 基类 / UPROPERTY 前**：先调用 `ue_get_task_context`（自动关联资产与 `Source/` 代码片段），再跑 `ue_analyze_change_impact` 看有哪些蓝图子类可能受影响。
- **改完 C++ 后**：重新运行 `RunCodeKnowledge.cmd`（或 `-CodeOnly`）刷新符号与指纹；对关键规则利用 `ue_memory_write` 挂载 `Source/...` 锚点记录架构约束。

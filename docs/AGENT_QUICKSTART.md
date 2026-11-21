# AI Agent 快速上手指南

> **TL;DR（三句话看懂）**
> 1. **最省心启动路径**：`setup_python.cmd -WithMcp` -> `BuildPluginDirect.cmd` 编译插件 -> `ue-agent doctor` 体检 -> `--mode dev` 启动。
> 2. **日常开发默认无需折腾**：`--mode dev --allow-root /Game` 自带 Live Editor 读写、Undo 事务与显式保存权限，**不强制提前构建资产索引或手写白名单 Policy**。
> 3. **标准 Agent 工作节奏**：`ue_get_capabilities`（确认权限）-> `ue_get_task_context` / `ue_search`（摸清上下文与记忆）-> 改内存 -> `ue_compile_blueprint` / `ue_validate_asset` -> `ue_save_asset`（独立确认后保存）。

[English Quickstart](AGENT_QUICKSTART_EN.md) · [MCP 工具目录](TOOL_CATALOG.md) · [构建与运行手册](BUILD_AND_RUN.md)

---

## 一、按场景选择启动模式

| 场景 | 推荐参数 | 是否需要 UE Editor 在运行 | 是否需要预先构建索引 `.sqlite3` |
|---|---|---|---|
| **纯实时只读 / PIE 诊断** | `--pure-live --enable-live-editor --project <uproject>` | **需要** | 否（16 个固定只读工具） |
| **日常本地开发（最常用）** | `--mode dev --project <uproject> --allow-root /Game` | **需要** | 否（若额外加 `--enable-project-memory` 则需要） |
| **只读索引 + Project Memory** | `--mode read --database .data\ue_agent_kit.sqlite3` | 否 | **需要** |
| **索引 + 记忆 + Live 只读** | `--mode live --project <uproject> --database .data\ue_agent_kit.sqlite3` | **需要** | **需要** |
| **严格受控 CI / 白名单写入** | `--mode ci --enable-write-tools --policy <strict.json> --engine-root <UE_5.6> --project <uproject> --database ... --revision-export ...` | 视需求而定 | **需要** |

---

## 二、4 步完成环境与插件安装

```powershell
# Step 1：初始化 Python 虚拟环境（Windows 需 Python 3.11–3.14）
scripts\setup_python.cmd -WithMcp

# Step 2：直接构建双模块插件到目标 UE 5.6 工程（UEAgentKitEditor + UEAgentKitEditorTests）
scripts\BuildPluginDirect.cmd `
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" `
  -EngineRoot "<UE_5.6>"

# Step 3：确保工程开启 UEAgentKit 插件（重启一次 Editor 生效），执行环境自检
scripts\EnableProjectPlugin.cmd -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject"
.venv\Scripts\python.exe scripts\ue-agent.py doctor --project "<PROJECT_ROOT>\ProjectName.uproject"

# Step 4：（可选）构建全工程只读索引，供跨资产搜索、影响面分析与 Project Memory 使用
scripts\RunAssetCatalog.cmd -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" -EngineRoot "<UE_5.6>" -Root /Game
.venv\Scripts\python.exe scripts\ue-agent.py index build Output\AssetCatalog --project-key ProjectName --database .data\ue_agent_kit.sqlite3
scripts\RunCodeKnowledge.cmd -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" -EngineRoot "<UE_5.6>"
```

> 使用 `ue-agent doctor` 出现红色/异常项时，请按输出的 `suggestedAction` 修复后再接入 MCP 客户端。

---

## 三、在 MCP 客户端中配置

大多数支持 stdio MCP Server 的客户端（Claude Code / Codex / Cursor / Antigravity）通用配置如下（请使用绝对路径）：

### 方案 A：日常开发模式（`--mode dev`，推荐个人开发使用）

```json
{
  "mcpServers": {
    "ue-agent-kit": {
      "command": "<TOOL_ROOT>\\.venv\\Scripts\\python.exe",
      "args": [
        "<TOOL_ROOT>\\scripts\\ue-agent-mcp.py",
        "--mode", "dev",
        "--project", "<PROJECT_ROOT>\\ProjectName.uproject",
        "--allow-root", "/Game"
      ]
    }
  }
}
```

### 方案 B：日常开发 + Project Memory + C++/资产索引（完整体验）

先运行 `RunAssetCatalog` 构建好 `.data\ue_agent_kit.sqlite3`，再加入 `--database` 与 `--enable-project-memory`：

```json
{
  "mcpServers": {
    "ue-agent-kit": {
      "command": "<TOOL_ROOT>\\.venv\\Scripts\\python.exe",
      "args": [
        "<TOOL_ROOT>\\scripts\\ue-agent-mcp.py",
        "--mode", "dev",
        "--project", "<PROJECT_ROOT>\\ProjectName.uproject",
        "--allow-root", "/Game",
        "--database", "<TOOL_ROOT>\\.data\\ue_agent_kit.sqlite3",
        "--enable-project-memory"
      ]
    }
  }
}
```

### 方案 C：零索引纯实时只读（`--pure-live`，仅诊断 / 查 PIE）

```json
{
  "mcpServers": {
    "ue-agent-kit": {
      "command": "<TOOL_ROOT>\\.venv\\Scripts\\python.exe",
      "args": [
        "<TOOL_ROOT>\\scripts\\ue-agent-mcp.py",
        "--pure-live",
        "--enable-live-editor",
        "--project", "<PROJECT_ROOT>\\ProjectName.uproject"
      ]
    }
  }
}
```

> 启动前可用 `--check` 参数干跑验证参数与服务状态（不启动 stdio 循环）：
> `.venv\Scripts\python.exe scripts\ue-agent-mcp.py --mode dev --project "<PROJECT_ROOT>\ProjectName.uproject" --check`

---

## 四、Agent 首个日常开发闭环

```text
  1. 能力握手      ue_get_capabilities() / ue_editor_status()
        │
  2. 上下文与定位  ue_get_task_context(query="...", asset_paths=[...])
        │          └─ 自动返回相关资产、影响面提醒、C++/索引关联与实时 Memory Hints
  3. 读取实态      ue_get_asset(...) + ue_inspect_asset_live(...)
        │          └─ 若资产已在 Editor 打开修改，自动通过 LiveAssetOverlay 叠加最新值
  4. 原子内存修改  ue_set_property / ue_asset_property / ue_datatable -> apply
        │          └─ 包在 Editor FScopedTransaction 内（不自动 Save，不满意可随时 Undo）
  5. 编译与校验    ue_compile_blueprint / ue_validate_asset / ue_get_output_log
        │
  6. 显式保存      ue_save_asset(mode="Preview") -> 核对确认短语 -> ue_save_asset(mode="Commit")
        │          └─ 先备份后写盘，Post-Save 自动刷新 Overlay 并使过时记忆记录失效
  7. 沉淀经验      ue_memory_write(action="record_task" | "record_finding")
```

> 需要修改规则与避坑指南？可继续阅读 [开发者日常工作流](DEVELOPER_WORKFLOWS.md) 与 [Agent 使用技巧](AI_USAGE.md)。

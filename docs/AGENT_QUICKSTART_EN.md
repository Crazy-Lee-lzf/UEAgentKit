# AI Agent Quickstart Guide

> **TL;DR**
> 1. **Fastest setup path**: `setup_python.cmd -WithMcp` -> `BuildPluginDirect.cmd` -> `ue-agent doctor` -> launch with `--mode dev`.
> 2. **Zero-ceremony daily dev**: `--mode dev --allow-root /Game` enables Live Editor reads, Undo-safe in-memory mutations, and explicit Save **without requiring a pre-built SQLite index or hand-written allowlist Policy**.
> 3. **Standard Agent loop**: `ue_get_capabilities` -> `ue_get_task_context` / `ue_search` -> in-memory edit -> compile/validate -> `ue_save_asset`.

[中文快速上手](AGENT_QUICKSTART.md) · [MCP Tool Catalog](TOOL_CATALOG.md) · [Build & Run Manual](BUILD_AND_RUN.md)

---

## 1. Choose a Startup Preset

| Goal | Recommended Flags | Running UE Editor Required? | Pre-Built `.sqlite3` Index Required? |
|---|---|---|---|
| **Live-only & PIE inspection** | `--pure-live --enable-live-editor --project <uproject>` | **Yes** | No (fixed 16 read-only tools) |
| **Daily local development (default pick)** | `--mode dev --project <uproject> --allow-root /Game` | **Yes** | No (required only if adding `--enable-project-memory`) |
| **Indexed search + Project Memory** | `--mode read --database .data\ue_agent_kit.sqlite3` | No | **Yes** |
| **Index + Memory + Live Read/PIE** | `--mode live --project <uproject> --database .data\ue_agent_kit.sqlite3` | **Yes** | **Yes** |
| **Strict CI / allowlist enforcement** | `--mode ci --enable-write-tools --policy <strict.json> --engine-root <UE_5.6> --project <uproject> --database ... --revision-export ...` | Optional | **Yes** |

---

## 2. Four-Step Installation

```powershell
# Step 1: Create Python 3.11–3.14 venv with MCP support
scripts\setup_python.cmd -WithMcp

# Step 2: Build both plugin modules (UEAgentKitEditor + UEAgentKitEditorTests)
scripts\BuildPluginDirect.cmd `
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" `
  -EngineRoot "<UE_5.6>"

# Step 3: Enable the plugin in your .uproject (restart Editor if already open) & verify health
scripts\EnableProjectPlugin.cmd -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject"
.venv\Scripts\python.exe scripts\ue-agent.py doctor --project "<PROJECT_ROOT>\ProjectName.uproject"

# Step 4 (Optional): Build the read-only SQLite index for impact analysis & Project Memory
scripts\RunAssetCatalog.cmd -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" -EngineRoot "<UE_5.6>" -Root /Game
.venv\Scripts\python.exe scripts\ue-agent.py index build Output\AssetCatalog --project-key ProjectName --database .data\ue_agent_kit.sqlite3
scripts\RunCodeKnowledge.cmd -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" -EngineRoot "<UE_5.6>"
```

---

## 3. Configure Your MCP Client

Use absolute paths in Claude Code, Codex, Cursor, or Antigravity:

### Option A: Daily Dev Mode (`--mode dev`, quickest local loop)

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

### Option B: Daily Dev + Index + Project Memory (Full Loop)

Run `RunAssetCatalog` once first so `.data\ue_agent_kit.sqlite3` exists, then add `--database` and `--enable-project-memory`:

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

### Option C: Zero-Index Live & PIE Read-Only (`--pure-live`)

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

> Validate configuration without entering stdio transport by appending `--check`:
> `.venv\Scripts\python.exe scripts\ue-agent-mcp.py --mode dev --project "<PROJECT_ROOT>\ProjectName.uproject" --check`

---

## 4. Standard Daily Closed Loop

```text
  1. Handshake      ue_get_capabilities() / ue_editor_status()
        │
  2. Context        ue_get_task_context(query="...", asset_paths=[...])
        │           └─ Bounded real-time Memory recall + relevant assets + code links
  3. Inspect        ue_get_asset(...) + ue_inspect_asset_live(...)
        │           └─ LiveAssetOverlay merges unsaved Editor memory automatically
  4. Mutate Memory  ue_set_property / ue_asset_property / ue_datatable -> apply
        │           └─ Atomic FScopedTransaction (Undo-safe, never auto-saved)
  5. Verify         ue_compile_blueprint / ue_validate_asset / ue_get_output_log
        │
  6. Save           ue_save_asset(mode="Preview") -> exact confirmation -> Commit
        │           └─ Backup point + post-save Overlay refresh + Memory invalidation
  7. Record         ue_memory_write(action="record_task" | "record_finding")
```

Next: read [Developer Workflows](DEVELOPER_WORKFLOWS_EN.md) or [AI Usage Guide](AI_USAGE.md).

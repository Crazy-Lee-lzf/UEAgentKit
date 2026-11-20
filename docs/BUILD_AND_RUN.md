# 构建与运行

本文面向从 GitHub 获取 UE Agent Kit 并接入 Unreal Engine 5.6 项目的用户。

当前版本：**0.9.0**。

## 1. 环境要求

```text
Windows 10 / 11
Unreal Engine 5.6
Visual Studio 2022 C++ Toolchain
PowerShell 5.1+
Python 3.11–3.14（0.8.0 已发布版为 3.11–3.12）
P4 CLI（仅启用 Source Control 时需要）
```

UE Agent Kit 是 Editor-only 插件，不用于打包后的游戏运行时。

## 2. Clone 与 Python 环境

```bash
git clone git@github.com:Crazy-Lee-lzf/UEAgentKit.git
cd UEAgentKit
```

创建 Python 环境并安装 MCP 依赖：

```bat
scripts\setup_python.cmd -WithMcp
```

项目虚拟环境位于：

```text
<TOOL_ROOT>\.venv
```

不要从其它机器或旧工作目录复制 `.venv`。

## 3. 构建 UE5.6 Plugin

该入口使用 UAT 编译和打包，不再依赖目录链接。

```bat
scripts\BuildPluginDirect.cmd -EngineRoot "<UE_5.6>"
```

默认输出：

```text
<TOOL_ROOT>\Build\Compiled\UEAgentKit
```

成功后至少应存在：

```text
Build\Compiled\UEAgentKit\UEAgentKit.uplugin
Build\Compiled\UEAgentKit\Binaries\Win64\UnrealEditor-UEAgentKitEditor.dll
```

## 4. 安装到项目

### 使用源码 Plugin

适合首次接入和调试。此模式是**一次性复制**，不会与源码目录自动同步；源码更新后需先移除之前由脚本安装的副本，再重新安装。

```bat
scripts\InstallProjectPlugin.cmd ^
  -Mode Source ^
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject"
```

### 使用编译后的 Package

```bat
scripts\InstallProjectPlugin.cmd ^
  -Mode Package ^
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject"
```

安装脚本现在**复制插件文件**，不再创建目录链接。目标目录已存在时会拒绝覆盖；移除操作仅删除带有管理标记的安装副本，旧版链接不会被自动清理。

构建直接使用 Visual Studio 已安装的 MSVC 工具链，不创建编译器目录映射，也不清理 VS 安装目录。

## 5. 导出资产

### 普通资产

```bat
scripts\RunAssetCatalog.cmd ^
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" ^
  -Root "/Game" ^
  -Output "Output\AssetCatalog"
```

导出单个资产：

```bat
scripts\RunAssetCatalog.cmd ^
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" ^
  -Asset "/Game/Environment/SM_Wall" ^
  -Output "Output\SingleAsset"
```

### Blueprint 语义

```bat
scripts\RunExport.cmd ^
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" ^
  -Root "/Game" ^
  -Profile full ^
  -Format both ^
  -Output "Output\Blueprints"
```

单个 Blueprint：

```bat
scripts\RunExport.cmd ^
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" ^
  -Asset "/Game/Characters/BP_Player" ^
  -Profile logic ^
  -Format both
```

### 分块导出与只看注册表

整棵树一次性导出在真实项目里代价很高：夜间增量会把几千个 Blueprint 重复导出多遍，全量目录又会把 8 万个资产全部加载并算一遍内容哈希。两个参数分别解决这两件事。

按块导出 Blueprint（命令件先按 Object Path 排序再切片，所以相邻块不会重叠也不会漏）：

```bat
scripts\RunExport.cmd -ProjectPath "<PROJECT>.uproject" -Root "/Game" -Offset 0 -Limit 600 -Output "Output\Chunk0"
scripts\RunExport.cmd -ProjectPath "<PROJECT>.uproject" -Root "/Game" -Offset 600 -Limit 600 -Output "Output\Chunk1"
```

- `-Offset` / `-Limit` 默认都是 0，表示不限制；不带这两个参数时输出与以前逐字节一致。切片后为空沿用既有的 `No Blueprint assets found.` 退出码 2。
- 资产文件被移走或删除、AssetRegistry 还留着旧条目时，导出器不再把它当资产失败：先按 `manifest.json` 的 `staleRegistryAssets` 单独列出，再继续导出其余资产，`assetCount` / `successCount` 只描述真正尝试过的资产。这样一个块不会因为两条陈旧条目整晚中止；若整块都是陈旧条目，退出码仍是 2 并说明原因。
- 只导出资产目录、不加载资产：`scripts\RunAssetCatalog.cmd -Root "/Game" -RegistryOnly -Output "Output\AssetCatalog"`。此时 `revision.strategy` 变成 `package-stat-v1`（只有文件大小与 mtime，没有内容哈希），`assetReaderStatus` 是 `not-handled`，`assetDetails` 为空；`assetRegistry` 段与 `dependencies` 与默认导出完全一致。

> 注意：registry-only 输出不带 revision，**不能覆盖已有详细行**。索引侧已按此规则处理（入站 revision 为空且库中行有 revision 时跳过，理由为 `keep-revisioned-row-over-registry-only`）；如果要让某批资产改用详细数据，用详细导出而不是再加 `--force`。另外全量目录导出不要带 `-IncludeBlueprints`，否则蓝图行会先被目录覆盖、再被分块导出覆盖一次。

**查看当前索引更新时间：** 两个导出脚本现在都会在结束时输出索引数据库路径、项目标识、最近索引构建时间（last_indexed_at_utc）和最近资产记录更新时间（MAX(assets.indexed_at_utc)）。如果 MCP 使用了自定义数据库，导出时必须传入相同的 -Database：

    scripts\RunExport.cmd -ProjectPath "<PROJECT>.uproject" -Asset "/Game/BP_Player" -Database "<INDEX>.sqlite3"
    scripts\RunAssetCatalog.cmd -ProjectPath "<PROJECT>.uproject" -Root "/Game" -Database "<INDEX>.sqlite3"

未指定时默认读取 <TOOL_ROOT>\.data\ue_agent_kit.sqlite3，与 RunMcp.cmd 默认值一致。数据库不存在或不可读会明确显示不可用，且不会创建数据库。**导出文件不会自动刷新 SQLite 索引**，后续仍需执行 scripts\ue-agent.cmd index build <EXPORT_DIRECTORY>；时间戳本身不能证明单个 Blueprint 节点已经同步。使用固定快照的 MCP 还需按既有快照生命周期重新加载新一代索引。

## 6. 建立 SQLite 索引

```bat
scripts\ue-agent.cmd index build Output\AssetCatalog
scripts\ue-agent.cmd index build Output\Blueprints
scripts\ue-agent.cmd index stats
```

索引构建默认是严格模式：逐个读取 Canonical、重新计算 SHA-256，并校验 revision/schema/exporter/profile。`--batch-size N`（默认 100）只改变 SQLite 提交批次，不减少逐资产校验；每个资产仍有独立 savepoint，失败资产会回滚，不会留下半条资产或 World V2 行。

当 exporter manifest 的资产条目带有 `canonicalSha256`（也接受 `canonical_sha256`）时，Python 索引器可将其作为候选快速过滤：只有 manifest、schema/exporter 身份和 DB 中 canonical SHA 都一致才跳过 Canonical 读取/哈希。旧 manifest 没有该字段时自动走严格全量校验。真实 `AssetCatalogExport` 0.8.0 现在只为成功且已完整写盘的 Canonical 文件写入该字段，值是该文件原始 bytes 的 SHA-256；ReaderFailed、写盘失败或哈希失败不会写可信 hash。外部变更集是更显式的快速路径，必须提供 manifest 指纹和 exportRoot：

```json
{
  "schemaVersion": "1.0",
  "manifestSha256": "<manifest.json 的 sha256，可带 sha256: 前缀>",
  "exportRoot": "<本次导出的绝对路径>",
  "changedAssetPaths": ["/Game/Characters/BP_Player.BP_Player"],
  "source": "CI changed-file list"
}
```

```bat
scripts\ue-agent.cmd index build Output\AssetCatalog --changed-path-file changed.json
```

该文件是显式信任输入：未列出的非 World 资产会被视为未变化；World 资产仍会读取 Canonical 并事务性校验/修复 World V2。指纹不匹配时构建直接失败，不会静默降级。若不能保证变更集完整，不要传该参数，使用默认严格模式（或 `--no-manifest-digest` 明确关闭 manifest 摘要快速路径）。

`index build` 完成后会记录 manifest SHA-256、export UTC、数据库路径和构建模式。`ue_get_project_status` 返回 `indexSnapshotState`（`fresh|stale|unknown`）、`exportSnapshotState`、`indexSnapshotReasons`、`lastExportUtc` 和 `databasePath`。冷 SQLite 只能证明“索引与记录的导出快照一致”，看不到 Editor 当前 PackageRevision，因此默认 `indexSnapshotState=unknown` 并带 `editor-state-not-compared`；只有结合 live/Revision freshness 才会报告 `fresh`。manifest 被重建、数据库被复制到另一路径或构建不完整时会报告 `stale`，不会伪造 `fresh`。

查询示例：

```bat
scripts\ue-agent.cmd search assets Door
scripts\ue-agent.cmd search assets --class StaticMesh
scripts\ue-agent.cmd search symbols MaxWalkSpeed
scripts\ue-agent.cmd references --target-asset /Game/Characters/BP_Player.BP_Player
```

### 写命令结束后的库收尾

`index build` / `index code` / `index reflection` 结束时会自动把库收敛回单文件状态：checkpoint WAL、`journal_mode=delete`、删掉残留的 `-wal` / `-shm` / `-journal`，并把结果写进命令 JSON 的 `quiesce` 段（`journalMode`、`checkpointed`、`sidecarsRemoved`）。

因为读端（MCP 的 `ue_get_*`）拒绝任何还带 sidecar 的库，写命令不做这一步的话，下一次读会直接报 `index-not-quiescent`。收尾失败不会改变索引命令自己的退出码，但会在 `quiesce.error` 里给出原因（`database-not-found` / `quiesce-failed` / `sidecar-removal-failed`），按它处理即可。

## 7. 验证导出

```bat
python scripts\ValidateAssetCatalog.py ^
  --output Output\AssetCatalog ^
  --expect-exporter 0.8.0
```

### 作为 Revision Export 使用

Patch 类写入需要一个 Revision Export，用来在 Commit 前证明"改之前磁盘上是什么"。没有单独的制作步骤：**`RunExport.cmd` / `RunAssetCatalog.cmd` 的 `-Output` 目录就是**，只要它包含：

```text
<EXPORT>\manifest.json      projectName 必须与 .uproject 文件名一致
<EXPORT>\canonical\...      每个资产的 Canonical JSON
<EXPORT>\bpctx\...          Blueprint 语义（-Format bpctx/both 时）
```

启动时还会核对 SQLite 索引的 projectKey 与这个 `projectName` 相同，不一致直接拒绝启动。用法：

```bat
scripts\RunAssetCatalog.cmd -ProjectPath "<PROJECT>.uproject" -Root "/Game" -Output "Output\AssetCatalog"
.venv\Scripts\python.exe scripts\ue-agent-mcp.py ^
  --enable-write-tools ^
  --enable-subprocess-workflow ^
  --tool-profile full ^
  --project "<PROJECT>.uproject" --engine-root "<UE_5.6>" --policy "<POLICY_JSON>" ^
  --revision-export "Output\AssetCatalog"
```

Blueprint patch 的 Revision Export 用 `ValidateExport.py` 检查，普通资产用 `ValidateAssetCatalog.py`；两者都只读，不改导出内容。只开 `--enable-live-editor` 而不给 `--revision-export` 也能启动，但 patch 类写入会在调用时以 `revision-export-required` 拒绝——这是 live-only 写与 patch 写的分界，不是配置错误。

## 8. 启动 MCP

### 只读与 Pure Live

检查固定 SQLite 数据库：

```bat
scripts\RunMcp.cmd ^
  -Database "<TOOL_ROOT>\.data\ue_agent_kit.sqlite3" ^
  -Check
```

启动本地 stdio MCP：

```bat
scripts\RunMcp.cmd -Database "<TOOL_ROOT>\.data\ue_agent_kit.sqlite3"
```

启用 Project Memory：

```bat
scripts\RunMcp.cmd ^
  -Database "<TOOL_ROOT>\.data\ue_agent_kit.sqlite3" ^
  -EnableProjectMemory ^
  -MemoryDatabase "<TOOL_ROOT>\.data\ue_agent_kit_memory.sqlite3"
```

在 Live Editor 上做只读查询（无索引、无 SQLite）：

```bat
scripts\RunMcp.cmd ^
  -EnableLiveEditor ^
  -PureLive ^
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject"
```

### 写入 / 实验 / P4

`RunMcp.cmd` 只封装只读与 Pure Live。写入、实验和 P4 需要直接启动 Python 模块；固定项目、Policy 和数据库仍然在启动时确定。注意：`RunMcp.cmd -EnableWriteTools` 不会传 `--enable-subprocess-workflow`，因此启动后仍然没有 `workflow` 组；写入请使用下面的直启命令。

稳定写入（示例为没有索引 / Revision Export 的 live-only 启动）：

```bat
.venv\Scripts\python.exe scripts\ue-agent-mcp.py ^
  --enable-write-tools ^
  --enable-live-editor ^
  --enable-subprocess-workflow ^
  --tool-profile full ^
  --project "<PROJECT_ROOT>\ProjectName.uproject" ^
  --engine-root "<UE_5.6>" ^
  --policy "<POLICY_JSON>" ^
  --database "<TOOL_ROOT>\.data\ue_agent_kit.sqlite3"
```

`--tool-profile` 不能省：默认档位是 `core`（只有 query 组），没有它启动出来就没有写入工具。

项目 `Config/DefaultEngine.ini` 同时需要：

```ini
[UEAgentKit]
SubprocessWorkflow=True
```

`--enable-subprocess-workflow` 与 ini 缺一不可；否则 `workflow` 组不会注册。若机器上有 Revision Export，追加 `--revision-export "<REVISION_EXPORT>"`；patch 类写入在缺少它时会以 `revision-export-required` 拒绝。`--policy` 始终必填。

实验 Blueprint 结构写入：

```bat
.venv\Scripts\python.exe scripts\ue-agent-mcp.py ^
  --enable-live-editor ^
  --enable-experimental-graphpatch-edit ^
  --enable-experimental-node-spawn ^
  --tool-profile live-write ^
  --project "<PROJECT_ROOT>\ProjectName.uproject" ^
  --database "<TOOL_ROOT>\.data\ue_agent_kit.sqlite3"
```

项目 ini 同时需要 `ExperimentalGraphPatchEdit=True`；使用 Action Registry 创建节点时再加 `ExperimentalNodeSpawn=True`。这两个开关只对隔离测试工程使用。

P4 / Source Control：

```bat
.venv\Scripts\python.exe scripts\ue-agent-mcp.py ^
  --enable-source-control ^
  --tool-profile full ^
  --project "<PROJECT_ROOT>\ProjectName.uproject" ^
  --database "<TOOL_ROOT>\.data\ue_agent_kit.sqlite3"
```

实际可用 Tool 以 `ue_get_capabilities` 返回值为准。不同启动模式会启用不同的 Offline / Live / Workflow / Memory / Source Control Tool 集合。

档位只覆盖常见组合；需要其它组合时用 `--tool-groups` 点名分组，它覆盖 `--tool-profile`。
例如只做写入流程、不要 Editor 只读面：

```bat
.venv\Scripts\python.exe scripts\ue-agent-mcp.py ^
  --enable-write-tools ^
  --enable-subprocess-workflow ^
  --tool-groups query,workflow ^
  ...其余参数同上...
```

完整 MCP 契约见 [`../spec/MCP_SERVER.md`](../spec/MCP_SERVER.md)。

## 9. 固定真实项目

Live Editor、Writer 和 Source Control 模式都应在服务器启动时固定目标项目，不让单个 Tool 调用任意替换 Project / Database / Policy / Work Root。

建议首次真实项目接入顺序：

```text
Read-only audit
→ 导出资产 / Blueprint
→ 建立 SQLite 索引
→ 启动只读 MCP
→ 检查 P4 mapping（如使用 P4）
→ 创建项目专属 Write Policy
→ 选择测试资产
→ Plan / Dry Run
→ 显式 Apply / Save / Verify
```

项目级配置说明见 [`PROJECT_LEVEL_CONFIG.md`](PROJECT_LEVEL_CONFIG.md)。

## 10. Write Policy

仓库提供：

```text
config\write-policy.example.json
```

真实项目应创建自己的 Policy，至少限制：

- `allowedProjectNames`
- `allowedAssetRoots`
- `allowedOperations`
- `allowedAssetClasses`
- 对应属性 / Material 参数 / DataTable 字段 / Reference 白名单

第一次接入不要直接允许整个 `/Game` 写入。

## 11. Patch / Dry Run / Commit

只读预校验：

```bat
scripts\ue-agent.cmd patch validate ^
  --patch <PATCH_JSON> ^
  --policy <POLICY_JSON> ^
  --export <REVISION_EXPORT> ^
  --report <VALIDATION_REPORT>
```

Dry Run：

```bat
scripts\RunPatch.cmd ^
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" ^
  -Patch "<PATCH_JSON>" ^
  -Policy "<POLICY_JSON>" ^
  -RevisionExport "<REVISION_EXPORT>" ^
  -Mode DryRun
```

Commit 需要命令行显式选择并且 Policy 中允许 Commit：

```bat
scripts\RunPatch.cmd ^
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" ^
  -Patch "<PATCH_JSON>" ^
  -Policy "<POLICY_JSON>" ^
  -RevisionExport "<REVISION_EXPORT>" ^
  -Mode Commit ^
  -BackupDir "Backups\Patches"
```

成功 Commit 会生成外部备份与 Backup Manifest。完整格式见 [`../spec/BACKUP_AND_ROLLBACK.md`](../spec/BACKUP_AND_ROLLBACK.md)。

**编辑器开着也能跑。** 每次落盘都会新起一个 `UnrealEditor-Cmd`，而它会重新加载工程的全部模块；如果工程里有插件占用固定端口（例如 UELLMToolkit 固定监听 `127.0.0.1:3000`），子进程就会 `HttpListener unable to bind` 然后 exit 1——补丁其实是成功的，但调用方只看到通用失败。四个命令件脚本（`RunPatch` / `RunAssetCatalog` / `RunExport` / `RunReflectionExport`）现在默认给子进程一个自己挑的空闲回环端口：

```bat
:: 默认 auto：自动挑一个空闲端口，编辑器可以继续保持打开
scripts\RunPatch.cmd ... -Mode DryRun
:: 需要固定端口（例如防火墙/日志对齐）
scripts\RunPatch.cmd ... -McpPort 34567
:: 明确不传（依赖工程自身默认行为）
scripts\RunPatch.cmd ... -McpPort off
```

端口只是透传给命令件；工程没有该插件时它被 UE 当作无关参数忽略，行为与以前一致。

## 12. Rollback

默认先 Dry Run：

```bat
scripts\RunRollback.cmd ^
  -ProjectPath "<PROJECT_ROOT>\ProjectName.uproject" ^
  -Manifest "<BACKUP_MANIFEST>" ^
  -Policy "<POLICY_JSON>" ^
  -BackupRoot "<BACKUP_ROOT>" ^
  -Mode DryRun
```

确认后使用 `-Mode Commit`。Rollback 会重新校验当前 Revision、Backup hash 和项目状态，并在恢复后执行独立验证。

## 13. P4 / Source Control

Source Control 默认关闭。启用后可读取 mapping/opened/lock/have/head，并在严格范围内进行 checkout、safe sync、pending changelist、reopen 和普通文本 resolve。

产品边界：

```text
P4 Submit          人工执行
P4 Revert          人工执行
P4-managed Delete  人工执行
.uasset/.umap      不自动做内容 Resolve
```

## 14. Release Validation

从源码构建或贡献代码时可运行：

```bat
python scripts\ValidateRelease.py --require-release-docs
```

该检查覆盖版本一致性、Schema、示例 Patch 和 Ruff。GitHub Actions 对 0.9.0 开发线在 Python 3.11–3.14 上运行同类验证；已发布 0.8.0 验证为 3.11–3.12。`--require-release-docs` 还会检查当前版本的 Release Notes 与文档索引链接。

正式 Windows Release 打包：

```bat
scripts\BuildRelease.cmd -EngineRoot "<UE_5.6>"
```

输出包含 UE5.6 Win64 Plugin ZIP、Python wheel、`SHA256SUMS.txt` 和 `release-manifest.json`。

## 15. 可安全重建的本地目录

以下目录不是 GitHub 源码的一部分，可以按需重新生成：

```text
.venv\
Build\Compiled\
Build\DirectHost\
Output\
.data\
Backups\
```

其中 `.data` 和 `Backups` 可能包含你自己的项目索引、Memory 和恢复证据，删除前应确认不再需要。

## 16. 文档指针目录

设计文档不进 SQLite 索引（它们不属于资产、符号或反射数据）。要找"某个参数写在哪份文档里"，用 `docs` 子命令：它只返回**指针**（绝对路径、标题、少量命中标题），正文永远不进响应，需要内容就自己打开那个文件。

```bat
scripts\ue-agent.cmd docs build
scripts\ue-agent.cmd docs search 蓝图导出分块
scripts\ue-agent.cmd docs search 伤害 --asset /Game/Characters/BP_Player.BP_Player --limit 3
```

- 扫描范围默认是工具自身 `docs\`，加上各级祖先目录的 `Doc\`（递归）与散落文档目录（非递归）。`--root <dir>` 可重复指定，完全替换自动发现。
- 支持 `.md` `.txt` `.xlsx` `.xlsm` `.docx` `.pptx`；表格取 sheet 名与表头字符串，Word/PPT 取段落。`.pdf` `.ppt` `.doc` `.xmind` 读不了，只计数并在 `unsupportedKindCounts` 里如实报告。
- 缓存默认写到 `.data\doc_catalog.json`（`--cache` 覆盖）。缓存只是优化：删掉只是重新解析一遍，内容损坏会退化为全量扫描而不是报错；只有 `size` 与 `mtime` 都相同的文件才复用已解析结果。
- `UEAK_DOC_ROOTS`（`;` 分隔的绝对路径）替换自动发现；`UEAK_DOC_CATALOG_DISABLE=1` 关闭该功能。
- MCP 的 `ue_get_task_context` 会把命中结果作为可选的 `docPointers` 段返回，同样只有指针；未配置目录时该段不出现。

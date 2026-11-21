param(
    [ValidateSet("", "read", "live", "dev", "ci")]
    [string]$Mode = "",
    [string[]]$AllowRoot = @(),
    [string]$Database = "",
    [switch]$EnableProjectMemory,
    [string]$MemoryDatabase = "",
    [switch]$EnableWriteTools,
    [switch]$EnableCommitTools,
    [switch]$EnableLiveEditor,
    [switch]$EnableSubprocessWorkflow,
    [string]$EngineRoot = "",
    [string]$ProjectPath = "",
    [string]$Policy = "",
    [string]$PolicyProfile = "",
    [string]$RevisionExport = "",
    [string]$WorkRoot = "",
    [string]$BackupRoot = "",
    [ValidateRange(60, 7200)]
    [int]$ProcessTimeoutSeconds = 1800,
    [ValidateRange(0.1, 600.0)]
    [double]$LiveEditorTimeoutSeconds = 2.0,
    [ValidateSet("core", "read", "live", "live-write", "full")]
    [string]$ToolProfile = "live-write",
    [string]$ToolGroups = "",
    [switch]$PureLive,
    [switch]$Check
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "Common.ps1")

$ToolRoot = Get-UeakToolRoot
$VenvPython = Join-Path $ToolRoot ".venv\Scripts\python.exe"
$EntryPoint = Join-Path $PSScriptRoot "ue-agent-mcp.py"

if ($PureLive)
{
    if (![string]::IsNullOrWhiteSpace($Mode) -or $AllowRoot.Count -gt 0)
    {
        throw "PureLive does not accept Mode or AllowRoot."
    }
    # Explicit opt-in: bounded read-only Live Editor tools, no index, no SQLite.
    if (!$EnableLiveEditor)
    {
        throw "PureLive requires EnableLiveEditor."
    }
    if (![string]::IsNullOrWhiteSpace($ToolGroups))
    {
        throw "PureLive keeps a fixed read-only tool set; ToolGroups needs the indexed surface."
    }
    if ($EnableWriteTools -or $EnableCommitTools -or $EnableProjectMemory)
    {
        throw "PureLive supports read-only live tools only."
    }
    if (
        ![string]::IsNullOrWhiteSpace($Database) -or
        ![string]::IsNullOrWhiteSpace($MemoryDatabase) -or
        ![string]::IsNullOrWhiteSpace($EngineRoot) -or
        ![string]::IsNullOrWhiteSpace($Policy) -or
        ![string]::IsNullOrWhiteSpace($PolicyProfile) -or
        ![string]::IsNullOrWhiteSpace($RevisionExport) -or
        ![string]::IsNullOrWhiteSpace($WorkRoot) -or
        ![string]::IsNullOrWhiteSpace($BackupRoot)
    )
    {
        throw "PureLive does not accept Database, MemoryDatabase, Engine, Policy, PolicyProfile, RevisionExport, WorkRoot, or BackupRoot."
    }
    if ([string]::IsNullOrWhiteSpace($ProjectPath))
    {
        throw "PureLive requires ProjectPath."
    }

    Assert-UeakPath -Path $VenvPython -Description "project Python environment" -PathType File
    Assert-UeakPath -Path $EntryPoint -Description "MCP entry point" -PathType File
    $ProjectPath = Resolve-UeakProjectPath -ProjectPath $ProjectPath
    $Arguments = @(
        $EntryPoint,
        "--pure-live",
        "--enable-live-editor",
        "--tool-profile", $ToolProfile,
        "--project", $ProjectPath,
        "--live-editor-timeout-seconds", [string]$LiveEditorTimeoutSeconds
    )
    if ($Check)
    {
        $Arguments += "--check"
    }

    & $VenvPython -c "import mcp"
    if ($LASTEXITCODE -ne 0)
    {
        throw "MCP dependency is not installed. Run scripts\setup_python.cmd -WithMcp."
    }

    # Do not write informational text to stdout: stdio is the MCP protocol transport.
    & $VenvPython @Arguments
    exit $LASTEXITCODE
}

$EffectiveMemory = $EnableProjectMemory.IsPresent -or ($Mode -eq "read") -or ($Mode -eq "live")
$EffectiveLiveEditor = $EnableLiveEditor.IsPresent -or ($Mode -eq "live") -or ($Mode -eq "dev")
$EffectiveWriteTools = $EnableWriteTools.IsPresent -or ($Mode -eq "dev")
$EffectiveCommitTools = $EnableCommitTools.IsPresent -or ($Mode -eq "dev")

if ([string]::IsNullOrWhiteSpace($Database))
{
    $Database = Join-Path $ToolRoot ".data\ue_agent_kit.sqlite3"
}
$Database = [System.IO.Path]::GetFullPath($Database)

Assert-UeakPath -Path $VenvPython -Description "project Python environment" -PathType File
Assert-UeakPath -Path $EntryPoint -Description "MCP entry point" -PathType File
if ($Mode -ne "dev" -or $EffectiveMemory -or (Test-Path -LiteralPath $Database))
{
    if ($Mode -ne "dev" -or $EffectiveMemory)
    {
        Assert-UeakPath -Path $Database -Description "UE Agent Kit SQLite index" -PathType File
    }
}

if ($EnableCommitTools -and !$EffectiveWriteTools)
{
    throw "EnableCommitTools requires EnableWriteTools."
}

if ([string]::IsNullOrWhiteSpace($Mode))
{
    $Arguments = @($EntryPoint, "--database", $Database, "--tool-profile", $ToolProfile)
}
else
{
    $Arguments = @($EntryPoint, "--database", $Database, "--mode", $Mode)
    if ($PSBoundParameters.ContainsKey("ToolProfile"))
    {
        $Arguments += @("--tool-profile", $ToolProfile)
    }
}
foreach ($RootItem in $AllowRoot)
{
    if (![string]::IsNullOrWhiteSpace($RootItem))
    {
        $Arguments += @("--allow-root", $RootItem)
    }
}
if (![string]::IsNullOrWhiteSpace($ToolGroups))
{
    # An explicit group list overrides the profile preset on the server side.
    $Arguments += @("--tool-groups", $ToolGroups)
}
if ($EffectiveMemory)
{
    if ([string]::IsNullOrWhiteSpace($MemoryDatabase))
    {
        $MemoryDatabase = Join-Path $ToolRoot ".data\ue_agent_kit_memory.sqlite3"
    }
    $MemoryDatabase = [System.IO.Path]::GetFullPath($MemoryDatabase)
    $Arguments += @(
        "--enable-project-memory",
        "--memory-database", $MemoryDatabase
    )
}
elseif (![string]::IsNullOrWhiteSpace($MemoryDatabase))
{
    throw "MemoryDatabase requires EnableProjectMemory."
}
if ($EffectiveWriteTools -or $EffectiveLiveEditor)
{
    $ProjectPath = Resolve-UeakProjectPath -ProjectPath $ProjectPath
}
if ($EffectiveWriteTools)
{
    if ($Mode -ne "dev" -or ![string]::IsNullOrWhiteSpace($EngineRoot) -or $EnableSubprocessWorkflow)
    {
        $EngineRoot = Resolve-UeakEngineRoot -EngineRoot $EngineRoot
    }
    if (![string]::IsNullOrWhiteSpace($RevisionExport))
    {
        $RevisionExport = [System.IO.Path]::GetFullPath($RevisionExport)
        Assert-UeakPath -Path $RevisionExport -Description "Revision Export" -PathType Directory
    }
    elseif (!$EffectiveLiveEditor)
    {
        throw "RevisionExport is required when EnableWriteTools is set without EnableLiveEditor."
    }
    if (![string]::IsNullOrWhiteSpace($Policy))
    {
        $Policy = [System.IO.Path]::GetFullPath($Policy)
        Assert-UeakPath -Path $Policy -Description "write policy JSON" -PathType File
    }
    # When -Policy is omitted in non-dev modes, ue-agent-mcp.py resolves a
    # project-level Policy from --project + --policy-profile. In -Mode dev it
    # synthesizes an in-memory directory-scoped Policy.
    if ([string]::IsNullOrWhiteSpace($WorkRoot))
    {
        $WorkRoot = Join-Path $ToolRoot "Output\McpWorkflow"
    }
    else
    {
        $WorkRoot = [System.IO.Path]::GetFullPath($WorkRoot)
    }
    if ([string]::IsNullOrWhiteSpace($BackupRoot))
    {
        $BackupRoot = Join-Path $ToolRoot "Backups\McpWorkflow"
    }
    else
    {
        $BackupRoot = [System.IO.Path]::GetFullPath($BackupRoot)
    }
    $Arguments += @(
        "--enable-write-tools",
        "--project", $ProjectPath,
        "--work-root", $WorkRoot,
        "--backup-root", $BackupRoot,
        "--process-timeout-seconds", [string]$ProcessTimeoutSeconds
    )
    if (![string]::IsNullOrWhiteSpace($EngineRoot))
    {
        $Arguments += @("--engine-root", $EngineRoot)
    }
    if (![string]::IsNullOrWhiteSpace($RevisionExport))
    {
        $Arguments += @("--revision-export", $RevisionExport)
    }
    if (![string]::IsNullOrWhiteSpace($Policy))
    {
        $Arguments += @("--policy", $Policy)
    }
    if (![string]::IsNullOrWhiteSpace($PolicyProfile))
    {
        $Arguments += @("--policy-profile", $PolicyProfile)
    }
    if ($EffectiveCommitTools)
    {
        $Arguments += "--enable-commit-tools"
    }
    if ($EnableSubprocessWorkflow)
    {
        $Arguments += "--enable-subprocess-workflow"
    }
}

if ($EffectiveLiveEditor)
{
    $Arguments += @(
        "--enable-live-editor",
        "--live-editor-timeout-seconds", [string]$LiveEditorTimeoutSeconds
    )
    if (!$EffectiveWriteTools)
    {
        $Arguments += @("--project", $ProjectPath)
    }
}

if (
    !$EffectiveWriteTools -and (
        ![string]::IsNullOrWhiteSpace($EngineRoot) -or
        ![string]::IsNullOrWhiteSpace($Policy) -or
        ![string]::IsNullOrWhiteSpace($PolicyProfile) -or
        ![string]::IsNullOrWhiteSpace($RevisionExport) -or
        ![string]::IsNullOrWhiteSpace($WorkRoot) -or
        ![string]::IsNullOrWhiteSpace($BackupRoot)
    )
)
{
    throw "Engine, Policy, PolicyProfile, RevisionExport, WorkRoot, and BackupRoot require EnableWriteTools or -Mode dev."
}
if (!$EffectiveWriteTools -and !$EffectiveLiveEditor -and ![string]::IsNullOrWhiteSpace($ProjectPath))
{
    throw "ProjectPath requires EnableWriteTools, EnableLiveEditor, or -Mode live/dev."
}

& $VenvPython -c "import mcp"
if ($LASTEXITCODE -ne 0)
{
    throw "MCP dependency is not installed. Run scripts\setup_python.cmd -WithMcp."
}

if ($Check)
{
    $Arguments += "--check"
}

# Do not write informational text to stdout: stdio is the MCP protocol transport.
& $VenvPython @Arguments
exit $LASTEXITCODE

Set-StrictMode -Version Latest

$script:UeakToolRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))

function Get-UeakToolRoot
{
    return $script:UeakToolRoot
}

function Get-UeakFreeTcpPort
{
    # Ask the OS for an unused loopback port.  A small window remains between this
    # call and the child process binding it; the failure mode in that window is the
    # one we already have today, so no retry loop is warranted.
    $Listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    $Listener.Start()
    try
    {
        return [int]$Listener.LocalEndpoint.Port
    }
    finally
    {
        $Listener.Stop()
    }
}

function Get-UeakCommandletPortArgument
{
    [CmdletBinding()]
    param(
        [string]$McpPort = "auto"
    )

    # Every UnrealEditor-Cmd child re-runs the whole project module set, including
    # any plugin that opens a fixed local HTTP/MCP port.  With the interactive
    # Editor already owning that port the commandlet cannot bind, exits 1, and the
    # caller sees a generic failure even though the patch itself was fine.
    # `-MCPPort` is read by UELLMToolkit (UnrealClaudeModule.cpp) and ignored by
    # projects that do not have it, so handing the child its own loopback port keeps
    # the write chain usable while the Editor stays open.  "auto" picks a free port,
    # "off" passes nothing, and an explicit number pins it.
    $Value = "$McpPort".Trim()
    if ([string]::IsNullOrWhiteSpace($Value))
    {
        $Value = "auto"
    }
    if ($Value -in @("off", "none", "disable"))
    {
        return @()
    }

    $Port = 0
    if ($Value -eq "auto")
    {
        $Port = Get-UeakFreeTcpPort
    }
    elseif (-not [int]::TryParse($Value, [ref]$Port) -or $Port -lt 1 -or $Port -gt 65535)
    {
        throw "McpPort must be 'auto', 'off', or a TCP port between 1 and 65535 (got '$McpPort')."
    }

    Write-Host "Commandlet MCP port: $Port"
    return @("-MCPPort=$Port")
}

function Assert-UeakPath
{
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,

        [Parameter(Mandatory = $true)]
        [string]$Description,

        [ValidateSet("Any", "File", "Directory")]
        [string]$PathType = "Any"
    )

    $Exists = switch ($PathType)
    {
        "File" { Test-Path -LiteralPath $Path -PathType Leaf }
        "Directory" { Test-Path -LiteralPath $Path -PathType Container }
        default { Test-Path -LiteralPath $Path }
    }

    if (!$Exists)
    {
        throw "$Description not found: $Path"
    }
}

function Get-UeakUniquePaths
{
    param(
        [Parameter(Mandatory = $true)]
        [AllowNull()]
        [AllowEmptyCollection()]
        [AllowEmptyString()]
        [string[]]$Paths
    )

    $Seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($Path in $Paths)
    {
        if ([string]::IsNullOrWhiteSpace($Path))
        {
            continue
        }

        try
        {
            $FullPath = [System.IO.Path]::GetFullPath($Path.Trim().Trim('"'))
        }
        catch
        {
            continue
        }

        if ($Seen.Add($FullPath))
        {
            $FullPath
        }
    }
}

function Test-UeakEngineRoot
{
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path
    )

    return (Test-Path -LiteralPath (Join-Path $Path "Engine\Build\BatchFiles\Build.bat") -PathType Leaf) -and
        (Test-Path -LiteralPath (Join-Path $Path "Engine\Binaries\Win64\UnrealEditor-Cmd.exe") -PathType Leaf)
}

function Get-UeakEpicLauncherEngineRoots
{
    $CommonApplicationData = $env:ProgramData
    if ([string]::IsNullOrWhiteSpace($CommonApplicationData))
    {
        try
        {
            $CommonApplicationData = [Environment]::GetFolderPath([Environment+SpecialFolder]::CommonApplicationData)
        }
        catch
        {
            $CommonApplicationData = ""
        }
    }
    if ([string]::IsNullOrWhiteSpace($CommonApplicationData) -and $env:SystemDrive)
    {
        $CommonApplicationData = Join-Path $env:SystemDrive "ProgramData"
    }
    if ([string]::IsNullOrWhiteSpace($CommonApplicationData) -and (Test-Path -LiteralPath "C:\ProgramData" -PathType Container))
    {
        $CommonApplicationData = "C:\ProgramData"
    }
    if ([string]::IsNullOrWhiteSpace($CommonApplicationData))
    {
        return
    }

    $LauncherFile = Join-Path $CommonApplicationData "Epic\UnrealEngineLauncher\LauncherInstalled.dat"
    if (!(Test-Path -LiteralPath $LauncherFile -PathType Leaf))
    {
        return
    }

    try
    {
        $LauncherData = Get-Content -LiteralPath $LauncherFile -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($Installation in @($LauncherData.InstallationList))
        {
            if ($Installation.InstallLocation)
            {
                [string]$Installation.InstallLocation
            }
        }
    }
    catch
    {
        Write-Verbose "Failed to parse Epic Launcher installation data: $($_.Exception.Message)"
    }
}

function Get-UeakRegistryEngineRoots
{
    $Keys = @(
        "HKLM:\SOFTWARE\EpicGames\Unreal Engine\5.6",
        "HKLM:\SOFTWARE\WOW6432Node\EpicGames\Unreal Engine\5.6"
    )

    foreach ($Key in $Keys)
    {
        try
        {
            $Properties = Get-ItemProperty -LiteralPath $Key -ErrorAction Stop
            if ($Properties.InstalledDirectory)
            {
                [string]$Properties.InstalledDirectory
            }
        }
        catch
        {
        }
    }

    try
    {
        $BuildsKey = "HKCU:\SOFTWARE\Epic Games\Unreal Engine\Builds"
        if (Test-Path -LiteralPath $BuildsKey)
        {
            $Properties = Get-ItemProperty -LiteralPath $BuildsKey
            foreach ($Property in $Properties.PSObject.Properties)
            {
                if ($Property.Name -notmatch '^PS' -and $Property.Value -is [string])
                {
                    [string]$Property.Value
                }
            }
        }
    }
    catch
    {
    }
}

function Get-UeakCommonEngineRoots
{
    param(
        [string]$EngineVersion = "5.6"
    )

    $RelativeCandidates = @(
        "Epic Games\UE_$EngineVersion",
        "EPICGAME\UE_$EngineVersion",
        "UnrealEngine\UE_$EngineVersion",
        "UE_$EngineVersion"
    )

    foreach ($Drive in Get-PSDrive -PSProvider FileSystem -ErrorAction SilentlyContinue)
    {
        foreach ($RelativePath in $RelativeCandidates)
        {
            Join-Path $Drive.Root $RelativePath
        }
    }
}

function Resolve-UeakEngineRoot
{
    param(
        [string]$EngineRoot = "",
        [string]$EngineVersion = "5.6"
    )

    $ExplicitCandidates = @(
        $EngineRoot,
        $env:UEAK_ENGINE_ROOT,
        $env:UE_ENGINE_ROOT
    )

    foreach ($Candidate in Get-UeakUniquePaths -Paths $ExplicitCandidates)
    {
        if (Test-UeakEngineRoot -Path $Candidate)
        {
            return $Candidate
        }

        throw "Configured Unreal Engine root is invalid: $Candidate"
    }

    $AutoCandidates = @()
    $AutoCandidates += @(Get-UeakRegistryEngineRoots)
    $AutoCandidates += @(Get-UeakEpicLauncherEngineRoots)
    $AutoCandidates += @(Get-UeakCommonEngineRoots -EngineVersion $EngineVersion)

    foreach ($Candidate in Get-UeakUniquePaths -Paths $AutoCandidates)
    {
        if (!(Test-UeakEngineRoot -Path $Candidate))
        {
            continue
        }

        $BuildVersionFile = Join-Path $Candidate "Engine\Build\Build.version"
        if (Test-Path -LiteralPath $BuildVersionFile -PathType Leaf)
        {
            try
            {
                $BuildVersion = Get-Content -LiteralPath $BuildVersionFile -Raw -Encoding UTF8 | ConvertFrom-Json
                $DetectedVersion = "$($BuildVersion.MajorVersion).$($BuildVersion.MinorVersion)"
                if ($DetectedVersion -ne $EngineVersion)
                {
                    continue
                }
            }
            catch
            {
                Write-Verbose "Could not parse Build.version under $Candidate"
            }
        }

        return $Candidate
    }

    throw "Unreal Engine $EngineVersion was not found. Pass -EngineRoot or set UEAK_ENGINE_ROOT."
}

function Get-UeakMsvcToolchainFromRoot
{
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path
    )

    if (!(Test-Path -LiteralPath $Path -PathType Container))
    {
        return $null
    }

    $DirectCompiler = Join-Path $Path "bin\Hostx64\x64\cl.exe"
    if (Test-Path -LiteralPath $DirectCompiler -PathType Leaf)
    {
        return Get-Item -LiteralPath $Path
    }

    $Candidates = @()
    foreach ($Directory in Get-ChildItem -LiteralPath $Path -Directory -ErrorAction SilentlyContinue)
    {
        $Compiler = Join-Path $Directory.FullName "bin\Hostx64\x64\cl.exe"
        if (Test-Path -LiteralPath $Compiler -PathType Leaf)
        {
            $Candidates += $Directory
        }
    }

    return $Candidates |
        Sort-Object { try { [version]$_.Name } catch { [version]"0.0" } } -Descending |
        Select-Object -First 1
}

function Get-UeakVsWhereInstallations
{
    $VsWhereCandidates = @()
    $VsWhereCommand = Get-Command vswhere.exe -ErrorAction SilentlyContinue
    if ($VsWhereCommand)
    {
        $VsWhereCandidates += $VsWhereCommand.Source
    }

    if (${env:ProgramFiles(x86)})
    {
        $VsWhereCandidates += Join-Path ${env:ProgramFiles(x86)} "Microsoft Visual Studio\Installer\vswhere.exe"
    }

    foreach ($VsWhere in Get-UeakUniquePaths -Paths $VsWhereCandidates)
    {
        if (!(Test-Path -LiteralPath $VsWhere -PathType Leaf))
        {
            continue
        }

        try
        {
            $Output = & $VsWhere -all -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
            foreach ($Line in @($Output))
            {
                if (![string]::IsNullOrWhiteSpace($Line))
                {
                    $Line.Trim()
                }
            }
        }
        catch
        {
            Write-Verbose "vswhere failed: $($_.Exception.Message)"
        }
    }
}

function Get-UeakCommonMsvcRoots
{
    $Candidates = @()

    if ($env:VSINSTALLDIR)
    {
        $Candidates += Join-Path $env:VSINSTALLDIR "VC\Tools\MSVC"
    }

    foreach ($Installation in Get-UeakVsWhereInstallations)
    {
        $Candidates += Join-Path $Installation "VC\Tools\MSVC"
    }

    foreach ($Drive in Get-PSDrive -PSProvider FileSystem -ErrorAction SilentlyContinue)
    {
        foreach ($ProgramDirectory in @("Program Files (x86)", "Program Files"))
        {
            $VsRoot = Join-Path $Drive.Root "$ProgramDirectory\Microsoft Visual Studio"
            if (!(Test-Path -LiteralPath $VsRoot -PathType Container))
            {
                continue
            }

            foreach ($YearDirectory in Get-ChildItem -LiteralPath $VsRoot -Directory -ErrorAction SilentlyContinue)
            {
                foreach ($EditionDirectory in Get-ChildItem -LiteralPath $YearDirectory.FullName -Directory -ErrorAction SilentlyContinue)
                {
                    $Candidates += Join-Path $EditionDirectory.FullName "VC\Tools\MSVC"
                }
            }
        }
    }

    return Get-UeakUniquePaths -Paths $Candidates
}

function Resolve-UeakMsvcToolchain
{
    param(
        [string]$MsvcToolsRoot = ""
    )

    $ConfiguredCandidates = @(
        $MsvcToolsRoot,
        $env:UEAK_MSVC_TOOLS_ROOT
    )

    foreach ($Candidate in Get-UeakUniquePaths -Paths $ConfiguredCandidates)
    {
        $Toolchain = Get-UeakMsvcToolchainFromRoot -Path $Candidate
        if ($Toolchain)
        {
            return $Toolchain
        }

        throw "Configured MSVC tools path does not contain an x64 compiler: $Candidate"
    }

    $Toolchains = @()
    foreach ($Candidate in Get-UeakCommonMsvcRoots)
    {
        $Toolchain = Get-UeakMsvcToolchainFromRoot -Path $Candidate
        if ($Toolchain)
        {
            $Toolchains += $Toolchain
        }
    }

    $Selected = $Toolchains |
        Sort-Object { try { [version]$_.Name } catch { [version]"0.0" } } -Descending |
        Select-Object -First 1

    if ($Selected)
    {
        return $Selected
    }

    throw "An x64 MSVC toolchain was not found. Pass -MsvcToolsRoot or set UEAK_MSVC_TOOLS_ROOT."
}

function Resolve-UeakProjectPath
{
    param(
        [string]$ProjectPath = ""
    )

    $ConfiguredCandidates = @(
        $ProjectPath,
        $env:UEAK_PROJECT_PATH
    )

    foreach ($Candidate in Get-UeakUniquePaths -Paths $ConfiguredCandidates)
    {
        Assert-UeakPath -Path $Candidate -Description "Unreal project file" -PathType File
        if ([System.IO.Path]::GetExtension($Candidate) -ne ".uproject")
        {
            throw "Project path must point to a .uproject file: $Candidate"
        }

        return $Candidate
    }

    $CurrentProjects = @(Get-ChildItem -LiteralPath (Get-Location).Path -Filter *.uproject -File -ErrorAction SilentlyContinue)
    if ($CurrentProjects.Count -eq 1)
    {
        return $CurrentProjects[0].FullName
    }

    throw "Project path was not provided. Pass -ProjectPath or set UEAK_PROJECT_PATH."
}

function Test-UeakPythonVersion
{
    param(
        [Parameter(Mandatory = $true)]
        [string]$PythonExecutable
    )

    if (!(Test-Path -LiteralPath $PythonExecutable -PathType Leaf))
    {
        return $false
    }

    try
    {
        & $PythonExecutable -c "import sys; raise SystemExit(0 if (3, 11) <= sys.version_info[:2] < (3, 15) else 1)"
        return $LASTEXITCODE -eq 0
    }
    catch
    {
        return $false
    }
}

function Resolve-UeakPythonExecutable
{
    param(
        [string]$PythonExecutable = ""
    )

    $ConfiguredCandidates = @(
        $PythonExecutable,
        $env:UEAK_PYTHON
    )

    foreach ($Candidate in Get-UeakUniquePaths -Paths $ConfiguredCandidates)
    {
        if (Test-UeakPythonVersion -PythonExecutable $Candidate)
        {
            return $Candidate
        }

        throw "Configured Python must be CPython 3.11 through 3.14: $Candidate"
    }

    $PythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($PythonCommand -and (Test-UeakPythonVersion -PythonExecutable $PythonCommand.Source))
    {
        return $PythonCommand.Source
    }

    $PyLauncher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($PyLauncher)
    {
        foreach ($Version in @("3.14", "3.13", "3.12", "3.11"))
        {
            try
            {
                $Resolved = & $PyLauncher.Source "-$Version" -c "import sys; print(sys.executable)"
                if ($LASTEXITCODE -eq 0 -and $Resolved)
                {
                    $ResolvedPath = [string]$Resolved | Select-Object -First 1
                    if (Test-UeakPythonVersion -PythonExecutable $ResolvedPath.Trim())
                    {
                        return $ResolvedPath.Trim()
                    }
                }
            }
            catch
            {
            }
        }
    }

    throw "CPython 3.11 through 3.14 was not found. Pass -PythonExecutable or set UEAK_PYTHON."
}

function Test-UeakRequirementFileHasPackages
{
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path
    )

    if (!(Test-Path -LiteralPath $Path -PathType Leaf))
    {
        return $false
    }

    foreach ($Line in Get-Content -LiteralPath $Path -Encoding UTF8)
    {
        $Trimmed = $Line.Trim()
        if ($Trimmed -and !$Trimmed.StartsWith("#"))
        {
            return $true
        }
    }

    return $false
}

function Assert-UeakNoReparsePath
{
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path
    )
    # Path.GetFullPath does not follow links; inspect every existing component.
    $Cursor = [System.IO.Path]::GetFullPath($Path)
    while (![string]::IsNullOrEmpty($Cursor))
    {
        # Get-Item detects links even when their targets are unavailable.
        $Item = $null
        try
        {
            $Item = Get-Item -LiteralPath $Cursor -Force -ErrorAction Stop
        }
        catch [System.Management.Automation.ItemNotFoundException]
        {
        }
        if ($null -ne $Item -and
            (($Item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0))
        {
            throw "Refusing a reparse-point path: $Cursor"
        }
        $Parent = [System.IO.Path]::GetDirectoryName($Cursor)
        if ([string]::IsNullOrEmpty($Parent) -or $Parent -eq $Cursor)
        {
            break
        }
        $Cursor = $Parent
    }
}

function Assert-UeakPlainTree
{
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path
    )
    Assert-UeakNoReparsePath -Path $Path
    if (!(Test-Path -LiteralPath $Path))
    {
        return
    }
    # Inspect immediate entries before descending; never enumerate a link target.
    $Pending = New-Object System.Collections.Stack
    $Pending.Push([System.IO.Path]::GetFullPath($Path))
    while ($Pending.Count -gt 0)
    {
        $Current = [string]$Pending.Pop()
        $Item = Get-Item -LiteralPath $Current -Force -ErrorAction Stop
        if (($Item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0)
        {
            throw "Refusing to traverse reparse point: $Current"
        }
        if ($Item.PSIsContainer)
        {
            foreach ($Child in Get-ChildItem -LiteralPath $Current -Force -ErrorAction Stop)
            {
                if (($Child.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0)
                {
                    throw "Refusing a tree containing reparse point: $($Child.FullName)"
                }
                $Pending.Push($Child.FullName)
            }
        }
    }
}

function Assert-UeakUnderDirectory
{
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [string]$AllowedRoot
    )
    $Root = [System.IO.Path]::GetFullPath($AllowedRoot).TrimEnd([char]'\', [char]'/')
    $Full = [System.IO.Path]::GetFullPath($Path)
    $Prefix = $Root + [System.IO.Path]::DirectorySeparatorChar
    if (!$Full.StartsWith($Prefix, [System.StringComparison]::OrdinalIgnoreCase))
    {
        throw "Refusing operation outside permitted directory: $Full"
    }
    Assert-UeakNoReparsePath -Path $Root
    Assert-UeakNoReparsePath -Path $Full
}

function Remove-UeakSafeDirectory
{
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [string]$AllowedRoot
    )
    Assert-UeakUnderDirectory -Path $Path -AllowedRoot $AllowedRoot
    if (Test-Path -LiteralPath $Path)
    {
        Assert-UeakPlainTree -Path $Path
        Remove-Item -LiteralPath $Path -Recurse -Force -ErrorAction Stop
    }
}

function Remove-UeakSafeFile
{
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [string]$AllowedRoot
    )
    Assert-UeakUnderDirectory -Path $Path -AllowedRoot $AllowedRoot
    if (Test-Path -LiteralPath $Path)
    {
        Assert-UeakPlainTree -Path $Path
        Remove-Item -LiteralPath $Path -Force -ErrorAction Stop
    }
}

# Non-fatal diagnostics: export scripts must work even when Python/index is missing.
function Show-UeakIndexUpdateStatus
{
    param([Parameter(Mandatory = $true)][string]$Database)

    $Helper = Join-Path (Get-UeakToolRoot) "tools\index_update_status.py"
    if (!(Test-Path -LiteralPath $Helper -PathType Leaf))
    {
        Write-Warning "Index timestamp helper is missing: $Helper"
        return
    }

    try
    {
        $PythonExecutable = Resolve-UeakPythonExecutable
    }
    catch
    {
        Write-Warning "Cannot inspect SQLite index: $($_.Exception.Message)"
        Write-Host "Index database : $Database"
        return
    }

    [System.IO.Directory]::Delete($LinkPath, $false)
    return $true
}
# Non-fatal diagnostics: export scripts must work even when Python/index is missing.
function Show-UeakIndexUpdateStatus
{
    param([Parameter(Mandatory = $true)][string]$Database)

    $Helper = Join-Path (Get-UeakToolRoot) "tools\index_update_status.py"
    if (!(Test-Path -LiteralPath $Helper -PathType Leaf))
    {
        Write-Warning "Index timestamp helper is missing: $Helper"
        return
    }

    try
    {
        $PythonExecutable = Resolve-UeakPythonExecutable
    }
    catch
    {
        Write-Warning "Cannot inspect SQLite index: $($_.Exception.Message)"
        Write-Host "Index database : $Database"
        return
    }

    & $PythonExecutable $Helper --database $Database
    if ($LASTEXITCODE -ne 0)
    {
        Write-Warning "Index timestamp inspection failed (export result is unaffected)."
    }
}

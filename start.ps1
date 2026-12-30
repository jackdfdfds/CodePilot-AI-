param(
    [ValidateRange(1024, 65535)][int]$Port = 8765,
    [switch]$Offline,
    [switch]$Rebuild
)

$ErrorActionPreference = "Stop"
$PreviousEncoding = $env:PYTHONUTF8
$ModelKeys = @{}
foreach ($Name in @('DEEPSEEK_API_KEY', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'DASHSCOPE_API_KEY', 'ZHIPUAI_API_KEY', 'MOONSHOT_API_KEY')) {
    $ModelKeys[$Name] = [Environment]::GetEnvironmentVariable($Name, 'Process')
}

function Restore-CodePilotKeys {
    foreach ($Name in $ModelKeys.Keys) {
        [Environment]::SetEnvironmentVariable($Name, $ModelKeys[$Name], 'Process')
    }
}
$env:PYTHONUTF8 = "1"
$PythonExe = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"

function Invoke-CodePilotStep {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed ($LASTEXITCODE)" }
}

Push-Location -LiteralPath $PSScriptRoot
try {
    # Only the server needs the model keys. Keep them out of dependency and build processes.
    foreach ($Name in $ModelKeys.Keys) {
        [Environment]::SetEnvironmentVariable($Name, $null, 'Process')
    }
    $NewEnv = -not (Test-Path -LiteralPath $PythonExe)
    if ($NewEnv) {
        Invoke-CodePilotStep "python" @("-m", "venv", ".venv")
    }
    $FastApi = Join-Path $PSScriptRoot ".venv\Lib\site-packages\fastapi\__init__.py"
    $Upgrade = $NewEnv -or $Rebuild -or -not (Test-Path -LiteralPath $FastApi)
    if (-not $Upgrade) {
        # Verify pinned retrieval packages on upgrades without importing native libraries.
        $Probe = "import importlib.metadata as m,pathlib; installed={d.name.lower():d.version for d in m.distributions()}; req=pathlib.Path('backend/requirements.in').read_text().splitlines(); raise SystemExit(any(installed.get(k)!=v for k,v in (s.split('==') for s in req if '==' in s)))"
        & $PythonExe -B -c $Probe
        $Upgrade = $LASTEXITCODE -ne 0
    }
    if ($Upgrade) {
        if (Get-Command uv -ErrorAction SilentlyContinue) {
            Invoke-CodePilotStep "uv" @("pip", "install", "--python", $PythonExe, "-r", "backend/requirements.txt")
        } else {
            Invoke-CodePilotStep $PythonExe @("-m", "pip", "install", "-r", "backend/requirements.txt")
        }
    }
    # A checkout can contain an older frontend/dist from a previous release.
    $Index = Get-Item -LiteralPath "frontend/dist/index.html" -ErrorAction SilentlyContinue
    $Manifests = Get-Item -LiteralPath "frontend/package.json", "frontend/package-lock.json"
    $Sources = Get-ChildItem -LiteralPath "frontend/src", "frontend/public" -File -Recurse
    $Sources += Get-Item -LiteralPath "frontend/index.html", "frontend/vite.config.ts"
    $Changed = $Index -and (($Sources + $Manifests) | Where-Object { $_.LastWriteTimeUtc -gt $Index.LastWriteTimeUtc } | Select-Object -First 1)
    if ($Rebuild -or -not $Index -or $Changed) {
        $Installed = Get-Item -LiteralPath "frontend/node_modules/.package-lock.json" -ErrorAction SilentlyContinue
        $Update = $Installed -and ($Manifests | Where-Object { $_.LastWriteTimeUtc -gt $Installed.LastWriteTimeUtc } | Select-Object -First 1)
        Push-Location -LiteralPath "frontend"
        try {
            if ($Rebuild -or -not $Installed -or $Update) {
                Invoke-CodePilotStep "npm.cmd" @("ci", "--ignore-scripts", "--no-audit", "--no-fund")
            }
            Invoke-CodePilotStep "npm.cmd" @("run", "build")
        } finally {
            Pop-Location
        }
    }
    $ServerArgs = @("run.py", "--port", "$Port")
    if ($Offline) {
        $ServerArgs += "--offline"
    } else {
        Restore-CodePilotKeys
    }
    Invoke-CodePilotStep $PythonExe $ServerArgs
} finally {
    Restore-CodePilotKeys
    $env:PYTHONUTF8 = $PreviousEncoding
    Pop-Location
}

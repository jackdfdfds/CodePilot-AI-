param(
    [ValidateRange(1024, 65535)][int]$Port = 8765,
    [switch]$Offline,
    [switch]$Rebuild
)

$ErrorActionPreference = "Stop"
$PreviousEncoding = $env:PYTHONUTF8
$ModelKey = $env:DEEPSEEK_API_KEY
$env:PYTHONUTF8 = "1"
$PythonExe = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"

function Invoke-CodePilotStep {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed ($LASTEXITCODE)" }
}

Push-Location -LiteralPath $PSScriptRoot
try {
    # Only the server needs the model key. Keep it out of dependency and build processes.
    $env:DEEPSEEK_API_KEY = $null
    $NewEnv = -not (Test-Path -LiteralPath $PythonExe)
    if ($NewEnv) {
        Invoke-CodePilotStep "python" @("-m", "venv", ".venv")
    }
    $FastApi = Join-Path $PSScriptRoot ".venv\Lib\site-packages\fastapi\__init__.py"
    if ($NewEnv -or $Rebuild -or -not (Test-Path -LiteralPath $FastApi)) {
        if (Get-Command uv -ErrorAction SilentlyContinue) {
            Invoke-CodePilotStep "uv" @("pip", "install", "--python", $PythonExe, "-r", "backend/requirements.txt")
        } else {
            Invoke-CodePilotStep $PythonExe @("-m", "pip", "install", "-r", "backend/requirements.txt")
        }
    }
    if ($Rebuild -or -not (Test-Path -LiteralPath "frontend/dist/index.html")) {
        Push-Location -LiteralPath "frontend"
        try {
            Invoke-CodePilotStep "npm.cmd" @("ci", "--ignore-scripts", "--no-audit", "--no-fund")
            Invoke-CodePilotStep "npm.cmd" @("run", "build")
        } finally {
            Pop-Location
        }
    }
    $ServerArgs = @("run.py", "--port", "$Port")
    if ($Offline) {
        $ServerArgs += "--offline"
    } else {
        $env:DEEPSEEK_API_KEY = $ModelKey
    }
    Invoke-CodePilotStep $PythonExe $ServerArgs
} finally {
    $env:DEEPSEEK_API_KEY = $ModelKey
    $env:PYTHONUTF8 = $PreviousEncoding
    Pop-Location
}

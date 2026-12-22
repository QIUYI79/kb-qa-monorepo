param(
    [string]$Python = "",
    [int]$Port = 8001
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

if (-not $Python) {
    $venvPython = Join-Path $root ".venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPython) {
        $Python = $venvPython
    } else {
        $Python = "python"
    }
}

Push-Location $root
try {
    & $Python -m uvicorn interview_agent.server:app --host 127.0.0.1 --port $Port
}
finally {
    Pop-Location
}
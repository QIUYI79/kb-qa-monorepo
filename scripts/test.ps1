param(
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

# NOTE (keep this file ASCII-only: Windows PowerShell 5.1 reads BOM-less .ps1 as ANSI):
# If -Python is a relative path (e.g. .\.venv\Scripts\python.exe), resolve it against
# the repo root first. Below we Push-Location into services/kb-qa, where the relative
# path no longer resolves (CommandNotFoundException).
if ($Python -match '[\\/]' -and -not ([System.IO.Path]::IsPathRooted($Python))) {
    $candidate = Join-Path $root $Python
    if (Test-Path -LiteralPath $candidate) {
        $Python = (Resolve-Path -LiteralPath $candidate).Path
    }
}

Push-Location $root
try {
    & $Python -m pytest packages/agent_runtime/tests agents/interview_agent/tests evals/tests -q
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    Push-Location (Join-Path $root "services/kb-qa")
    try {
        & $Python -m pytest -m "not e2e" -o addopts="" -q
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    finally {
        Pop-Location
    }
}
finally {
    Pop-Location
}
param(
    [string]$BindHost = "0.0.0.0",
    [int]$Port = 8080,
    [int]$Workers = 1
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Uvicorn = Join-Path $RepoRoot ".venv\Scripts\uvicorn.exe"

if (-not (Test-Path $Uvicorn)) {
    throw "Virtual environment uvicorn not found at $Uvicorn. Run 'python -m venv .venv' and '.\.venv\Scripts\pip install -r requirements-server.txt' first."
}

Push-Location $RepoRoot
try {
    & $Uvicorn server.app:app --host $BindHost --port $Port --workers $Workers
} finally {
    Pop-Location
}

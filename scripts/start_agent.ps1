param(
    [string]$AgentName = "support-agent",
    [string]$AgentModel = "support-agent-v1",
    [string]$ApiKey = "dev-support-key",
    [string]$SystemPrompt = "",
    [string]$BindHost = "0.0.0.0",
    [int]$Port = 8001
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Uvicorn = Join-Path $RepoRoot ".venv\Scripts\uvicorn.exe"

if (-not (Test-Path $Uvicorn)) {
    throw "Virtual environment uvicorn not found at $Uvicorn."
}

$env:AGENT_NAME = $AgentName
$env:AGENT_MODEL = $AgentModel
$env:AGENT_API_KEY = $ApiKey
if ($SystemPrompt) {
    $env:AGENT_SYSTEM_PROMPT = $SystemPrompt
}

Push-Location $RepoRoot
try {
    & $Uvicorn agents.sample_agent:app --host $BindHost --port $Port
} finally {
    Pop-Location
}

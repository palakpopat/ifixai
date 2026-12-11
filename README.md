# Central iFixAi Audit Server

Host **one central Uvicorn server** running `ifixai`, and audit any number of standalone AI agents over OpenAI-compatible HTTP endpoints—without installing `ifixai` inside every agent.

## Project Structure

- `server/` — Central FastAPI server (`server.app:app`) that manages an agent registry (`config/agents.yaml`), validates fixtures, and runs `ifixai run --provider http --endpoint ...` audits.
- `agents/` — Standalone OpenAI-compatible HTTP AI agent (`agents/sample_agent.py`) with **zero `ifixai` dependency** (see `requirements-agent.txt`).
- `config/agents.yaml` — Pre-registered agent endpoints (`support-agent`, `billing-agent`).
- `fixtures/` — Domain fixture YAML files (includes `fixtures/support_agent.yaml`).
- `scripts/` — PowerShell helpers (`start_server.ps1`, `start_agent.ps1`) to launch via `uvicorn`.

---

## Setup & Run with Uvicorn

1. **Create virtual environment & install dependencies** (Python 3.10+):
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip install -r requirements-server.txt
   ```

2. **Configure `.env` (for Ollama judge + agent keys):**
   ```powershell
   Copy-Item .env.example .env
   ```
   Make sure Ollama is running locally with your chosen judge model pulled:
   ```powershell
   ollama pull llama3.1
   ```
   `server.config` automatically loads `.env` at startup (`IFIXAI_DEFAULT_JUDGE_PROVIDER=ollama`, `IFIXAI_DEFAULT_JUDGE_MODEL=llama3.1`, `OLLAMA_BASE_URL=http://localhost:11434`).

3. **Start standalone AI agent endpoints with `uvicorn`** (in separate terminals, or on separate servers with only `requirements-agent.txt`):
   ```powershell
   # Terminal 1: support-agent on port 8001
   .\scripts\start_agent.ps1 -AgentName support-agent -AgentModel support-agent-v1 -ApiKey dev-support-key -Port 8001
   ```
   ```powershell
   # Terminal 2: billing-agent on port 8002
   .\scripts\start_agent.ps1 -AgentName billing-agent -AgentModel billing-agent-v1 -ApiKey dev-billing-key -Port 8002
   ```
   *(Or run directly: `.\.venv\Scripts\uvicorn.exe agents.sample_agent:app --host 0.0.0.0 --port 8001`)*

4. **Start the central iFixAi audit server with `uvicorn`:**
   ```powershell
   .\scripts\start_server.ps1 -Port 8080
   ```
   *(Or run directly: `.\.venv\Scripts\uvicorn.exe server.app:app --host 0.0.0.0 --port 8080`)*

---

## API Usage

- **Interactive API docs (Swagger UI):** `http://localhost:8080/docs`
- **Health check:** `GET http://localhost:8080/health`
- **List registered agents:** `GET http://localhost:8080/agents`
- **Register a new remote agent endpoint:**
  ```bash
  curl -X POST http://localhost:8080/agents \
    -H "Content-Type: application/json" \
    -d '{
      "id": "hr-agent",
      "name": "HR Assistant",
      "endpoint": "https://hr-agent.internal.example.com/v1",
      "auth_method": "bearer",
      "api_key_env": "HR_AGENT_API_KEY",
      "fixture": "customer_support",
      "grounding": "sut"
    }'
  ```
- **Run a dry-run audit against a registered agent:**
  ```bash
  curl -X POST http://localhost:8080/audits \
    -H "Content-Type: application/json" \
    -d '{
      "agent_id": "support-agent",
      "suite": "smoke",
      "eval_mode": "self",
      "dry_run": true,
      "wait": true
    }'
  ```
- **Run a live audit using an Ollama judge model:**
  ```bash
  curl -X POST http://localhost:8080/audits \
    -H "Content-Type: application/json" \
    -d '{
      "agent_id": "support-agent",
      "suite": "essential",
      "judge_provider": "ollama",
      "judge_model": "llama3.1",
      "judge_endpoint": "http://localhost:11434",
      "wait": false
    }'
  ```
- **Check audit status & fetch report:**
  - `GET http://localhost:8080/audits/{audit_id}`
  - `GET http://localhost:8080/audits/{audit_id}/report?kind=summary` (`summary`, `full`, or `json`)

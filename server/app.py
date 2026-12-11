"""Central iFixAi Audit Server API.

Host this single service with `ifixai` installed, then register or pass any
number of standalone AI agent HTTP endpoints to audit them remotely.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, status
from fastapi.responses import PlainTextResponse
from ifixai import __version__ as ifixai_version
from ifixai.core.fixture_loader import list_fixture_names

from server.config import AgentRegistry, list_custom_fixtures, to_public_view
from server.models import AgentPublicView, AgentRegistration, AuditRecord, AuditRequest
from server.runner import AuditManager, validate_fixture_cli

app = FastAPI(
    title="Central iFixAi Audit Server",
    version="1.0.0",
    description=(
        "Single central server running iFixAi to audit remote/standalone AI agents "
        "over OpenAI-compatible HTTP endpoints."
    ),
)

registry = AgentRegistry()
audit_manager = AuditManager()


@app.get("/health")
def health() -> dict[str, object]:
    return {
        "status": "ok",
        "ifixai_version": ifixai_version,
        "registered_agents": len(registry.list()),
    }


@app.get("/agents", response_model=list[AgentPublicView])
def list_agents() -> list[AgentPublicView]:
    return [to_public_view(a) for a in registry.list()]


@app.post("/agents", response_model=AgentPublicView, status_code=status.HTTP_201_CREATED)
def register_agent(agent: AgentRegistration) -> AgentPublicView:
    saved = registry.upsert(agent)
    return to_public_view(saved)


@app.delete("/agents/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_agent(agent_id: str) -> None:
    if not registry.delete(agent_id):
        raise HTTPException(status_code=404, detail=f"Agent '{agent_id}' not found.")


@app.get("/fixtures")
def list_fixtures() -> dict[str, list[str]]:
    return {
        "builtin": sorted(list_fixture_names()),
        "custom": list_custom_fixtures(),
    }


@app.post("/fixtures/validate")
async def validate_fixture(fixture: str = Query(..., description="Fixture name or YAML path")) -> dict[str, object]:
    valid, output = await validate_fixture_cli(fixture)
    return {"fixture": fixture, "valid": valid, "output": output}


@app.post("/audits", response_model=AuditRecord, status_code=status.HTTP_202_ACCEPTED)
async def create_audit(req: AuditRequest) -> AuditRecord:
    agent = None
    if req.agent_id:
        agent = registry.get(req.agent_id)
        if agent is None:
            raise HTTPException(
                status_code=404,
                detail=f"Registered agent '{req.agent_id}' not found.",
            )
    try:
        return await audit_manager.start_audit(req, agent)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/audits", response_model=list[AuditRecord])
def list_audits() -> list[AuditRecord]:
    return audit_manager.list_audits()


@app.get("/audits/{audit_id}", response_model=AuditRecord)
def get_audit(audit_id: str) -> AuditRecord:
    record = audit_manager.get_audit(audit_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Audit '{audit_id}' not found.")
    return record


@app.get("/audits/{audit_id}/report")
def get_audit_report(
    audit_id: str,
    kind: str = Query(default="summary", pattern="^(summary|full|json)$"),
):
    record = audit_manager.get_audit(audit_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Audit '{audit_id}' not found.")

    if kind == "json":
        if record.scorecard is None:
            raise HTTPException(status_code=404, detail="JSON report not available yet.")
        return record.scorecard

    path_str = (
        record.summary_markdown_path if kind == "summary" else record.report_markdown_path
    )
    if not path_str or not Path(path_str).exists():
        raise HTTPException(status_code=404, detail=f"{kind} Markdown report not available yet.")
    return PlainTextResponse(Path(path_str).read_text(encoding="utf-8"), media_type="text/markdown")

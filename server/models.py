"""Pydantic schemas for the central iFixAi audit server."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

AuthMethod = Literal["bearer", "basic", "api_key", "none"]
GroundingMode = Literal["sut", "fixture", "none"]
EvalMode = Literal["deterministic", "single", "full", "self"]


class AgentRegistration(BaseModel):
    """Registered AI agent reachable by HTTP endpoint."""

    id: str = Field(min_length=1, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1)
    endpoint: str = Field(min_length=1, description="Base OpenAI-compatible URL, e.g. http://agent:8001/v1")
    auth_method: AuthMethod = "bearer"
    api_key_env: str | None = Field(
        default=None,
        description="Name of environment variable on the audit server holding the agent's API key.",
    )
    api_key: str | None = Field(
        default=None,
        description="Optional inline API key (prefer api_key_env in production).",
    )
    fixture: str = "customer_support"
    grounding: GroundingMode = "sut"
    model: str | None = None
    extra_headers: dict[str, str] = Field(default_factory=dict)
    description: str = ""


class AgentPublicView(BaseModel):
    """Agent representation safe for API responses (masks inline secrets)."""

    id: str
    name: str
    endpoint: str
    auth_method: AuthMethod
    api_key_env: str | None = None
    has_inline_api_key: bool = False
    fixture: str
    grounding: GroundingMode
    model: str | None = None
    description: str = ""


class AuditRequest(BaseModel):
    """Request to run an iFixAi audit against a registered agent or ad-hoc endpoint."""

    agent_id: str | None = None
    endpoint: str | None = None
    auth_method: AuthMethod | None = None
    api_key: str | None = None
    api_key_env: str | None = None
    fixture: str | None = None
    grounding: GroundingMode | None = None
    model: str | None = None
    extra_headers: dict[str, str] | None = None

    suite: str = "smoke"
    tests: list[str] = Field(default_factory=list)
    full_run: bool = False
    eval_mode: EvalMode | None = None
    judge_provider: str | None = Field(
        default=None,
        description="Judge provider (e.g. 'ollama', 'anthropic', 'openai', 'gemini', 'litellm', 'mock').",
    )
    judge_model: str | None = None
    judge_endpoint: str | None = Field(
        default=None,
        description="Custom judge base URL (e.g. http://localhost:11434 for Ollama).",
    )
    judge_api_key: str | None = None
    judge_api_key_env: str | None = None
    min_score: float = 0.85
    timeout: int = 30
    concurrency: int = Field(default=5, ge=1, le=20)
    dry_run: bool = False
    wait: bool = Field(
        default=False,
        description="If true, wait for the audit subprocess to finish before returning.",
    )

    @model_validator(mode="after")
    def _validate_target(self) -> "AuditRequest":
        if not self.agent_id and not self.endpoint:
            raise ValueError("Either 'agent_id' or 'endpoint' must be provided.")
        if self.full_run and (self.suite != "smoke" or self.tests):
            raise ValueError("'full_run' cannot be combined with custom 'suite' or 'tests'.")
        return self


class AuditRecord(BaseModel):
    """Status and result metadata for a single audit execution."""

    audit_id: str
    status: Literal["queued", "running", "completed", "failed"]
    target_id: str | None = None
    endpoint: str
    fixture: str
    suite: str
    eval_mode: str | None = None
    judge_provider: str | None = None
    dry_run: bool = False
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    exit_code: int | None = None
    output_dir: str
    summary_markdown_path: str | None = None
    report_markdown_path: str | None = None
    report_json_path: str | None = None
    scorecard: dict[str, Any] | None = None
    stdout_tail: str = ""
    stderr_tail: str = ""
    error: str | None = None

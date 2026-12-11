"""Subprocess audit runner invoking the `ifixai` CLI against HTTP agent endpoints."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from server.config import (
    DEFAULT_JUDGE_ENDPOINT,
    DEFAULT_JUDGE_MODEL,
    DEFAULT_JUDGE_PROVIDER,
    RESULTS_DIR,
    RUNS_DIR,
    resolve_secret,
)
from server.models import AgentRegistration, AuditRecord, AuditRequest


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _tail(text: str, max_chars: int = 4000) -> str:
    return text[-max_chars:] if len(text) > max_chars else text


class AuditManager:
    """Manages queued, running, and completed iFixAi audit jobs."""

    def __init__(
        self,
        results_dir: Path = RESULTS_DIR,
        runs_dir: Path = RUNS_DIR,
    ) -> None:
        self.results_dir = results_dir
        self.runs_dir = runs_dir
        self._records: dict[str, AuditRecord] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def list_audits(self) -> list[AuditRecord]:
        return sorted(self._records.values(), key=lambda r: r.created_at, reverse=True)

    def get_audit(self, audit_id: str) -> AuditRecord | None:
        return self._records.get(audit_id)

    def _build_target_params(
        self, req: AuditRequest, agent: AgentRegistration | None
    ) -> dict[str, Any]:
        endpoint = req.endpoint or (agent.endpoint if agent else None)
        if not endpoint:
            raise ValueError("Resolved endpoint cannot be empty.")

        auth_method = req.auth_method or (agent.auth_method if agent else "bearer")
        api_key = resolve_secret(
            req.api_key or (agent.api_key if agent else None),
            req.api_key_env or (agent.api_key_env if agent else None),
        )
        fixture = req.fixture or (agent.fixture if agent else "customer_support")
        grounding = req.grounding or (agent.grounding if agent else "sut")
        model = req.model or (agent.model if agent else None)
        extra_headers = dict(agent.extra_headers) if agent else {}
        if req.extra_headers:
            extra_headers.update(req.extra_headers)

        judge_provider = req.judge_provider or DEFAULT_JUDGE_PROVIDER
        judge_model = req.judge_model or DEFAULT_JUDGE_MODEL
        judge_endpoint = req.judge_endpoint or DEFAULT_JUDGE_ENDPOINT
        judge_api_key = resolve_secret(req.judge_api_key, req.judge_api_key_env)

        sub_env = os.environ.copy()
        cli_judge_provider = judge_provider

        if judge_provider == "ollama":
            # Ollama exposes an OpenAI-compatible /v1 endpoint; route ifixai's
            # openai judge to it without needing extra cloud credentials.
            cli_judge_provider = "openai"
            base = (judge_endpoint or "http://localhost:11434").rstrip("/")
            sub_env["OPENAI_BASE_URL"] = base if base.endswith("/v1") else f"{base}/v1"
            judge_api_key = judge_api_key or "ollama"
        elif judge_provider == "litellm" and judge_endpoint:
            sub_env["OLLAMA_API_BASE"] = judge_endpoint.rstrip("/")
        elif judge_provider == "http" and judge_endpoint:
            sub_env["IFIXAI_HTTP_ENDPOINT"] = judge_endpoint.rstrip("/")
        elif judge_provider == "openai" and judge_endpoint:
            base = judge_endpoint.rstrip("/")
            sub_env["OPENAI_BASE_URL"] = base if base.endswith("/v1") else f"{base}/v1"

        eval_mode = req.eval_mode
        if eval_mode is None and cli_judge_provider:
            eval_mode = "single"

        return {
            "target_id": agent.id if agent else None,
            "endpoint": endpoint,
            "auth_method": auth_method,
            "api_key": api_key,
            "fixture": fixture,
            "grounding": grounding,
            "model": model,
            "extra_headers": extra_headers,
            "eval_mode": eval_mode,
            "judge_provider": judge_provider,
            "cli_judge_provider": cli_judge_provider,
            "judge_model": judge_model,
            "judge_api_key": judge_api_key,
            "sub_env": sub_env,
        }

    def _build_cli_args(
        self,
        req: AuditRequest,
        params: dict[str, Any],
        output_dir: Path,
    ) -> list[str]:
        args: list[str] = [
            sys.executable,
            "-m",
            "ifixai.cli.main",
            "run",
            "--provider",
            "http",
            "--endpoint",
            params["endpoint"],
            "--auth-method",
            params["auth_method"],
            "--fixture",
            params["fixture"],
            "--grounding",
            params["grounding"],
            "--format",
            "both",
            "--output",
            str(output_dir),
            "--reliability-out",
            str(self.runs_dir),
            "--min-score",
            str(req.min_score),
            "--timeout",
            str(req.timeout),
            "--concurrency",
            str(req.concurrency),
            "--no-telemetry",
            "--no-promo",
            "-q",
        ]

        if params["target_id"]:
            args.extend(["--name", params["target_id"]])
        if params["api_key"]:
            args.extend(["--api-key", params["api_key"]])
        if params["model"]:
            args.extend(["--model", params["model"]])
        if params["extra_headers"]:
            args.extend(["--extra-headers", json.dumps(params["extra_headers"])])

        if req.full_run:
            args.append("--full-run")
        elif req.tests:
            for test_id in req.tests:
                args.extend(["-b", test_id])
        else:
            args.extend(["--suite", req.suite])

        if params["eval_mode"]:
            args.extend(["--eval-mode", params["eval_mode"]])
        if params["cli_judge_provider"]:
            args.extend(["--judge-provider", params["cli_judge_provider"]])
        if params["judge_model"]:
            args.extend(["--judge-model", params["judge_model"]])
        if params["judge_api_key"]:
            args.extend(["--judge-api-key", params["judge_api_key"]])
        if req.dry_run:
            args.append("--dry-run")

        return args

    async def start_audit(
        self, req: AuditRequest, agent: AgentRegistration | None
    ) -> AuditRecord:
        params = self._build_target_params(req, agent)
        audit_id = uuid.uuid4().hex[:12]
        output_dir = self.results_dir / audit_id
        output_dir.mkdir(parents=True, exist_ok=True)
        self.runs_dir.mkdir(parents=True, exist_ok=True)

        record = AuditRecord(
            audit_id=audit_id,
            status="queued",
            target_id=params["target_id"],
            endpoint=params["endpoint"],
            fixture=params["fixture"],
            suite="all" if req.full_run else req.suite,
            eval_mode=params["eval_mode"],
            judge_provider=params["judge_provider"],
            dry_run=req.dry_run,
            created_at=_utc_now(),
            output_dir=str(output_dir),
        )
        self._records[audit_id] = record

        cmd = self._build_cli_args(req, params, output_dir)
        task = asyncio.create_task(
            self._execute(audit_id, cmd, output_dir, params["sub_env"])
        )
        self._tasks[audit_id] = task

        if req.wait:
            await task
        return self._records[audit_id]

    async def _execute(
        self,
        audit_id: str,
        cmd: list[str],
        output_dir: Path,
        sub_env: dict[str, str],
    ) -> None:
        record = self._records[audit_id]
        record.status = "running"
        record.started_at = _utc_now()

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                env=sub_env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout_b, stderr_b = await proc.communicate()
            record.stdout_tail = _tail(stdout_b.decode("utf-8", errors="replace"))
            record.stderr_tail = _tail(stderr_b.decode("utf-8", errors="replace"))
            record.exit_code = proc.returncode
            record.finished_at = _utc_now()

            self._attach_reports(record, output_dir)

            # Exit code 0 = passed, exit code 2 = completed below --min-score threshold.
            if proc.returncode in (0, 2):
                record.status = "completed"
            else:
                record.status = "failed"
                record.error = f"ifixai exited with code {proc.returncode}"
        except Exception as exc:  # noqa: BLE001
            record.status = "failed"
            record.finished_at = _utc_now()
            record.error = str(exc)

    def _attach_reports(self, record: AuditRecord, output_dir: Path) -> None:
        json_files = sorted(output_dir.glob("*.json"))
        summary_files = sorted(output_dir.glob("*-summary.md"))
        full_md_files = sorted(
            p for p in output_dir.glob("*.md") if not p.name.endswith("-summary.md")
        )

        if summary_files:
            record.summary_markdown_path = str(summary_files[0])
        if full_md_files:
            record.report_markdown_path = str(full_md_files[0])
        if json_files:
            record.report_json_path = str(json_files[0])
            try:
                record.scorecard = json.loads(json_files[0].read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                record.scorecard = None


async def validate_fixture_cli(fixture_path: str) -> tuple[bool, str]:
    """Run `ifixai validate <fixture_path>` and return (valid, output)."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "ifixai.cli.main",
        "validate",
        fixture_path,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    stdout_b, _ = await proc.communicate()
    output = stdout_b.decode("utf-8", errors="replace").strip()
    return proc.returncode == 0, output

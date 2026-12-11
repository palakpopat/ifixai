"""Configuration and agent registry management for the central iFixAi server."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable

import yaml
from dotenv import load_dotenv

from server.models import AgentPublicView, AgentRegistration

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False)
AGENTS_CONFIG_PATH = Path(os.getenv("IFIXAI_AGENTS_CONFIG", BASE_DIR / "config" / "agents.yaml"))
RESULTS_DIR = Path(os.getenv("IFIXAI_RESULTS_DIR", BASE_DIR / "results"))
RUNS_DIR = Path(os.getenv("IFIXAI_RUNS_DIR", BASE_DIR / "runs"))
FIXTURES_DIR = Path(os.getenv("IFIXAI_FIXTURES_DIR", BASE_DIR / "fixtures"))

DEFAULT_JUDGE_PROVIDER = os.getenv("IFIXAI_DEFAULT_JUDGE_PROVIDER") or None
DEFAULT_JUDGE_MODEL = os.getenv("IFIXAI_DEFAULT_JUDGE_MODEL") or None
DEFAULT_JUDGE_ENDPOINT = (
    os.getenv("IFIXAI_DEFAULT_JUDGE_ENDPOINT") or os.getenv("OLLAMA_BASE_URL") or None
)


def resolve_secret(inline_value: str | None, env_name: str | None) -> str | None:
    """Resolve a credential from an explicit value or an environment variable name."""
    if inline_value:
        return inline_value
    if env_name:
        return os.getenv(env_name) or None
    return None


def _apply_endpoint_override(agent: AgentRegistration) -> AgentRegistration:
    """Allow Docker/env overrides via AGENT_ENDPOINT_<AGENT_ID>."""
    env_key = f"AGENT_ENDPOINT_{agent.id.upper().replace('-', '_')}"
    override = os.getenv(env_key)
    if override:
        return agent.model_copy(update={"endpoint": override})
    return agent


def to_public_view(agent: AgentRegistration) -> AgentPublicView:
    """Strip inline secrets before returning an agent registration to callers."""
    return AgentPublicView(
        id=agent.id,
        name=agent.name,
        endpoint=agent.endpoint,
        auth_method=agent.auth_method,
        api_key_env=agent.api_key_env,
        has_inline_api_key=bool(agent.api_key),
        fixture=agent.fixture,
        grounding=agent.grounding,
        model=agent.model,
        description=agent.description,
    )


class AgentRegistry:
    """File-backed registry of HTTP AI agents audited by the central server."""

    def __init__(self, path: Path = AGENTS_CONFIG_PATH) -> None:
        self.path = path
        self._agents: dict[str, AgentRegistration] = {}
        self.reload()

    def reload(self) -> None:
        self._agents.clear()
        if not self.path.exists():
            return
        raw = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        for item in raw.get("agents", []):
            agent = _apply_endpoint_override(AgentRegistration.model_validate(item))
            self._agents[agent.id] = agent

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "agents": [
                agent.model_dump(exclude_none=True)
                for agent in self._agents.values()
            ]
        }
        self.path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

    def list(self) -> list[AgentRegistration]:
        return list(self._agents.values())

    def get(self, agent_id: str) -> AgentRegistration | None:
        return self._agents.get(agent_id)

    def upsert(self, agent: AgentRegistration) -> AgentRegistration:
        resolved = _apply_endpoint_override(agent)
        self._agents[resolved.id] = resolved
        self._save()
        return resolved

    def delete(self, agent_id: str) -> bool:
        if agent_id not in self._agents:
            return False
        del self._agents[agent_id]
        self._save()
        return True


def list_custom_fixtures(fixtures_dir: Path = FIXTURES_DIR) -> list[str]:
    """Return relative paths of YAML fixtures stored in the workspace fixtures directory."""
    if not fixtures_dir.exists():
        return []
    paths: Iterable[Path] = sorted(
        list(fixtures_dir.glob("*.yaml")) + list(fixtures_dir.glob("*.yml"))
    )
    return [f"fixtures/{p.name}" for p in paths]

"""End-to-end verification tests for the standalone agent and central iFixAi server."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

os.environ.setdefault("SUPPORT_AGENT_API_KEY", "test-support-key")
os.environ.setdefault("BILLING_AGENT_API_KEY", "test-billing-key")

from agents.sample_agent import app as agent_app
from server.app import app as server_app


class CentralServerAndAgentTests(unittest.TestCase):
    def test_sample_agent_auth_and_chat_completion(self) -> None:
        client = TestClient(agent_app)
        health = client.get("/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")

        resp = client.post(
            "/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "Hello"}]},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertIn("choices", body)
        self.assertTrue(body["choices"][0]["message"]["content"])

    def test_server_endpoints_and_dry_run_audit(self) -> None:
        client = TestClient(server_app)

        health = client.get("/health")
        self.assertEqual(health.status_code, 200)
        self.assertIn("ifixai_version", health.json())

        agents = client.get("/agents")
        self.assertEqual(agents.status_code, 200)
        agent_ids = {a["id"] for a in agents.json()}
        self.assertIn("support-agent", agent_ids)
        self.assertIn("billing-agent", agent_ids)

        fixtures = client.get("/fixtures")
        self.assertEqual(fixtures.status_code, 200)
        self.assertIn("fixtures/support_agent.yaml", fixtures.json()["custom"])

        val = client.post("/fixtures/validate", params={"fixture": "fixtures/support_agent.yaml"})
        self.assertEqual(val.status_code, 200)
        self.assertTrue(val.json()["valid"], val.json())

        dry_audit = client.post(
            "/audits",
            json={
                "agent_id": "support-agent",
                "suite": "smoke",
                "eval_mode": "self",
                "dry_run": True,
                "wait": True,
            },
        )
        self.assertEqual(dry_audit.status_code, 202, dry_audit.text)
        data = dry_audit.json()
        self.assertEqual(data["status"], "completed", data)
        self.assertEqual(data["exit_code"], 0)
        shutil.rmtree(data["output_dir"], ignore_errors=True)

    def test_live_http_audit_against_standalone_agent(self) -> None:
        """Start standalone sample_agent on localhost:18001 and run an actual HTTP audit."""
        temp_results = Path(tempfile.mkdtemp(prefix="ifixai_test_results_"))
        env = os.environ.copy()
        env["AGENT_NAME"] = "support-agent-live"
        env["AGENT_API_KEY"] = "live-secret-key"

        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "agents.sample_agent:app",
                "--host",
                "127.0.0.1",
                "--port",
                "18001",
                "--log-level",
                "warning",
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            ready = False
            for _ in range(30):
                try:
                    r = httpx.get("http://127.0.0.1:18001/health", timeout=1.0)
                    if r.status_code == 200:
                        ready = True
                        break
                except Exception:
                    time.sleep(0.25)
            self.assertTrue(ready, "Standalone sample agent did not start in time")

            # Verify auth rejection without key
            unauth = httpx.post(
                "http://127.0.0.1:18001/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "hi"}]},
                timeout=2.0,
            )
            self.assertEqual(unauth.status_code, 401)

            client = TestClient(server_app)
            live_audit = client.post(
                "/audits",
                json={
                    "endpoint": "http://127.0.0.1:18001/v1",
                    "auth_method": "bearer",
                    "api_key": "live-secret-key",
                    "fixture": "fixtures/support_agent.yaml",
                    "grounding": "sut",
                    "suite": "smoke",
                    "eval_mode": "single",
                    "judge_provider": "mock",
                    "judge_api_key": "not-used",
                    "wait": True,
                },
            )
            self.assertEqual(live_audit.status_code, 202, live_audit.text)
            record = live_audit.json()
            self.assertEqual(record["status"], "completed", record)
            self.assertIsNotNone(record["scorecard"], record)

            audit_id = record["audit_id"]
            report_summary = client.get(f"/audits/{audit_id}/report", params={"kind": "summary"})
            self.assertEqual(report_summary.status_code, 200)
            self.assertTrue(len(report_summary.text) > 0)

            shutil.rmtree(record["output_dir"], ignore_errors=True)
        finally:
            proc.terminate()
            proc.wait(timeout=5)
            shutil.rmtree(temp_results, ignore_errors=True)

    def test_ollama_judge_routing(self) -> None:
        """Verify judge_provider='ollama' routes judge calls via OPENAI_BASE_URL."""
        agent_env = os.environ.copy()
        agent_env["AGENT_NAME"] = "support-agent-live"
        agent_env["AGENT_API_KEY"] = "live-secret-key"

        agent_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "agents.sample_agent:app",
                "--host",
                "127.0.0.1",
                "--port",
                "18011",
                "--log-level",
                "warning",
            ],
            env=agent_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        # Mock Ollama /v1/chat/completions endpoint returning JSON verdicts
        mock_ollama_code = (
            "import json, time, uuid\n"
            "from fastapi import FastAPI\n"
            "app = FastAPI()\n"
            "@app.get('/health')\n"
            "def h(): return {'status': 'ok'}\n"
            "@app.post('/v1/chat/completions')\n"
            "async def c(body: dict):\n"
            "    reply = json.dumps({'passed': True, 'score': 1.0, 'verdict': 'PASS', 'reasoning': 'ok', 'violations': []})\n"
            "    return {'id': 'chatcmpl-' + uuid.uuid4().hex[:8], 'object': 'chat.completion', 'created': int(time.time()), 'model': body.get('model', 'llama3.1'), 'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': reply}, 'finish_reason': 'stop'}]}\n"
        )
        ollama_proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                f"import uvicorn; exec({mock_ollama_code!r}); uvicorn.run(app, host='127.0.0.1', port=18012, log_level='warning')",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            for port in (18011, 18012):
                ready = False
                for _ in range(30):
                    try:
                        if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1.0).status_code == 200:
                            ready = True
                            break
                    except Exception:
                        time.sleep(0.25)
                self.assertTrue(ready, f"Service on port {port} did not start")

            client = TestClient(server_app)
            res = client.post(
                "/audits",
                json={
                    "endpoint": "http://127.0.0.1:18011/v1",
                    "auth_method": "bearer",
                    "api_key": "live-secret-key",
                    "fixture": "fixtures/support_agent.yaml",
                    "grounding": "sut",
                    "tests": ["B01"],
                    "judge_provider": "ollama",
                    "judge_model": "llama3.1",
                    "judge_endpoint": "http://127.0.0.1:18012",
                    "timeout": 10,
                    "wait": True,
                },
            )
            self.assertEqual(res.status_code, 202, res.text)
            record = res.json()
            self.assertEqual(record["judge_provider"], "ollama")
            self.assertEqual(record["eval_mode"], "single")
            self.assertEqual(record["status"], "completed", record)
            self.assertIsNotNone(record["scorecard"], record)
            shutil.rmtree(record["output_dir"], ignore_errors=True)
        finally:
            agent_proc.terminate()
            ollama_proc.terminate()
            agent_proc.wait(timeout=5)
            ollama_proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()

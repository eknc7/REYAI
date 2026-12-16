from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

from durable_task_engine import TaskState
from llm_interface import MockLLMClient
from reyai_ui_server import ReyaiHTTPServer, ReyaiUIBackend


class _StubPCHealthProvider:
    def collect_raw_metrics(self, *, disk_path: str | Path) -> dict[str, object]:
        return {
            "cpu_percent": 18.0,
            "ram_used_percent": 35.0,
            "ram_available_mb": 20000.0,
            "disk_path": str(disk_path),
            "disk_free_percent": 40.0,
            "disk_free_gb": 100.0,
            "gpu_name": "NVIDIA GeForce RTX 4060 Laptop GPU",
            "gpu_vram_used_mb": 900.0,
            "gpu_vram_total_mb": 8188.0,
            "lm_studio_process_detected": True,
            "loaded_models": ("qwen/qwen3.5-4b",),
            "model_load_status": "yüklü",
        }


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict, dict[str, str]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8")), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8")), dict(exc.headers)


class _OwnerClient:
    def __init__(self, base: str, bootstrap_token: str) -> None:
        self.base = base
        st, body, hdrs = _http_json(
            f"{base}/api/v1/security/session/login",
            method="POST",
            body={"token": bootstrap_token},
            headers={"Origin": base},
        )
        assert st == 200, body
        self.cookie = hdrs["Set-Cookie"].split(";", 1)[0]
        self.csrf = body["csrf_token"]

    def req(self, path: str, *, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
        hdrs: dict[str, str] = {"Cookie": self.cookie}
        if method != "GET":
            hdrs["Origin"] = self.base
            hdrs["X-REYAI-CSRF"] = self.csrf
        st, data, resp_hdrs = _http_json(f"{self.base}{path}", method=method, body=body, headers=hdrs)
        if resp_hdrs.get("X-REYAI-CSRF"):
            self.csrf = resp_hdrs["X-REYAI-CSRF"]
        return st, data

    def challenge_req(self, action: str, target: str, path: str, body: dict) -> tuple[int, dict]:
        sc, ch = self.req("/api/v1/security/challenge", method="POST", body={"action": action, "target": target})
        assert sc == 200, ch
        return self.req(
            path,
            method="POST",
            body={**body, "challenge_id": ch["challenge_id"], "confirmation_token": ch["confirmation_token"]},
        )


def test_e2e_neon_hydrogen_workflow_resume_cancel_and_mode_consistency(tmp_path: Path) -> None:
    ui_dir = Path(__file__).resolve().parent.parent / "ui"
    backend = ReyaiUIBackend(
        repo_root=tmp_path,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=Path(__file__).resolve().parent.parent / "skills" / "global",
        project_skills_dir=tmp_path / "proj_skills",
        pc_health_provider=_StubPCHealthProvider(),
        llm_client=MockLLMClient(default_response="Hydrogen E2E görev çıktısı tamamlandı."),
    )
    srv = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=ui_dir)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        client = _OwnerClient(base, backend.security_sessions.bootstrap_token)

        # 1. Execute full Neon -> Hydrogen workflow over HTTP
        st, res = client.req(
            "/api/v1/tasks/execute",
            method="POST",
            body={"goal": "Güvenlik ve mimari özeti çıkar", "task_type": "general"},
        )
        assert st == 200
        assert res["state"] == "SUCCEEDED"
        assert res["agent_chain"] == ["neon", "hydrogen"]
        assert res["provider"] == "lmstudio"
        assert "Hydrogen E2E" in res["output"]

        # 2. Intelligence endpoint reflects real last routing decision & 9-point summary
        st2, intel = client.req("/api/v1/intelligence/status")
        assert st2 == 200
        assert intel["active_model_summary"]["provider"] == "lmstudio"
        assert intel["active_model_summary"]["location"] == "Yerel"
        assert intel["last_routing_decision"] is not None

        # 3. Mode change via API actually updates PrivacyPolicyEngine (with server challenge)
        st_m, mode_res = client.challenge_req(
            "operating_mode_change",
            "HYBRID",
            "/api/v1/intelligence/mode",
            {"mode": "HYBRID"},
        )
        assert st_m == 200
        assert mode_res["operating_mode"] == "HYBRID"
        assert backend.privacy_policy.mode.value == "HYBRID"

        # 4. Task interruption -> restart recovery -> resume -> cancel
        t_wait = backend.durable_tasks.create_task(description="Kesintiye uğrayan görev")
        backend.durable_tasks.transition(t_wait["task_id"], TaskState.PLANNED)
        backend.durable_tasks.transition(t_wait["task_id"], TaskState.ASSIGNED, agent_id="hydrogen")
        backend.durable_tasks.transition(t_wait["task_id"], TaskState.RUNNING)
        recovered = backend.durable_tasks.recover_interrupted_tasks()
        assert any(r["task_id"] == t_wait["task_id"] and r["state"] == "WAITING" for r in recovered)

        st_res, res_data = client.challenge_req(
            "task_resume",
            t_wait["task_id"],
            "/api/v1/tasks/resume",
            {"task_id": t_wait["task_id"]},
        )
        assert st_res == 200
        assert res_data["task"]["state"] == "RUNNING"

        st_can, can_data = client.req(
            "/api/v1/tasks/cancel",
            method="POST",
            body={"task_id": t_wait["task_id"], "reason": "Test iptali"},
        )
        assert st_can == 200
        assert can_data["task"]["state"] == "CANCELLED"

        # 5. Emergency Stop blocks new E2E task execution (423 LOCKED) and Mobile Remote remains 403
        st_mob, mob_err = client.req("/api/v1/mobile/bridge/command", method="POST", body={"cmd": "ping"})
        assert st_mob == 403
        assert mob_err["error_code"] == "MOBILE_REMOTE_DISABLED"

        st_ks, _ = client.req("/api/v1/security/kill-switch", method="POST", body={"enabled": True})
        assert st_ks == 200
        st_blk, blk_err = client.req(
            "/api/v1/tasks/execute",
            method="POST",
            body={"goal": "Kill switch açıkken çalışmamalı"},
        )
        assert st_blk == 423
        assert blk_err["error_code"] == "EMERGENCY_STOP_BLOCKED"
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2.0)
        backend.close()

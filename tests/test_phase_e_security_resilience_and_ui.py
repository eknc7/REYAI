from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

import pytest

from agent_registry import AgentMessage, AgentOrchestrator, AgentRegistry, PrivilegeEscalationError
from durable_task_engine import DurableTaskEngine
from emergency_stop import EmergencyStopController, EmergencyStopError
from llm_interface import MockLLMClient
from reyai_ui_server import ReyaiHTTPServer, ReyaiUIBackend


def _http(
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


def test_three_agent_security_boundaries_and_impersonation(tmp_path: Path) -> None:
    estop = EmergencyStopController()
    reg = AgentRegistry(emergency_stop=estop)
    dte = DurableTaskEngine(tmp_path / "d.sqlite", emergency_stop=estop)
    orch = AgentOrchestrator(registry=reg, task_engine=dte, emergency_stop=estop, require_caller_auth=True)
    try:
        # 1. None of FATİH, SMYRAL, PHALYON can reset Kill Switch even with confirm_user=True
        estop.activate_kill_switch(reason="test")
        for aid in ("fatih", "smyral", "phalyon"):
            with pytest.raises(EmergencyStopError):
                estop.reset_kill_switch(confirm_user=True, actor=aid)
        estop.reset_kill_switch(confirm_user=True, actor="human_user")

        # 2. SMYRAL cannot write files (workspace:write denied) or assign tasks
        t = dte.create_task(description="Security check")
        fatih_tok = reg.issue_caller_token("fatih")
        with pytest.raises(PrivilegeEscalationError):
            orch.handoff(
                task_id=t["task_id"],
                from_agent="fatih",
                to_agent="smyral",
                requested_permissions=frozenset({"workspace:write"}),
                file_scope=(),
                message="unauthorized write",
                caller_token=fatih_tok,
            )

        # 3. Spoofed caller token / impersonation rejected
        with pytest.raises(PrivilegeEscalationError):
            orch.send_message(
                AgentMessage(
                    sender_agent="fatih",
                    receiver_agent="phalyon",
                    task_id=t["task_id"],
                    parent_task_id=None,
                    message_type="task_assignment",
                    objective="spoof",
                    context={},
                    input_references=(),
                    output_references=(),
                    status="assigned",
                    timestamp="2026-12-07T00:00:00Z",
                    confidence=0.9,
                    required_permissions=frozenset(),
                ),
                caller_token="forged-token",
            )
    finally:
        dte.close()


def test_ui_three_agent_endpoints_scheduler_profile_and_emergency_stop(tmp_path: Path) -> None:
    class _StubHW:
        def collect_raw_metrics(self, *, disk_path: str | Path) -> dict[str, object]:
            return {
                "cpu_percent": 15.0,
                "ram_used_percent": 30.0,
                "ram_available_mb": 20000.0,
                "disk_path": str(disk_path),
                "disk_free_percent": 50.0,
                "disk_free_gb": 120.0,
                "gpu_name": "RTX 4060",
                "gpu_vram_used_mb": 900.0,
                "gpu_vram_total_mb": 8188.0,
                "cpu_cores": 16,
                "lm_studio_process_detected": True,
                "loaded_models": ("qwen/qwen3.5-4b",),
                "model_load_status": "yüklü",
            }

    ui_dir = Path(__file__).resolve().parent.parent / "ui"
    backend = ReyaiUIBackend(
        repo_root=tmp_path,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=Path(__file__).resolve().parent.parent / "skills" / "global",
        project_skills_dir=tmp_path / "proj_skills",
        pc_health_provider=_StubHW(),
        llm_client=MockLLMClient(default_response="Üç ajan test yanıtı."),
    )
    srv = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=ui_dir)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        st_l, body_l, hdrs_l = _http(
            f"{base}/api/v1/security/session/login",
            method="POST",
            body={"token": backend.security_sessions.bootstrap_token},
            headers={"Origin": base},
        )
        assert st_l == 200
        cookie = hdrs_l["Set-Cookie"].split(";", 1)[0]
        csrf = body_l["csrf_token"]

        def _auth_req(path: str, *, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
            nonlocal csrf
            hdrs: dict[str, str] = {"Cookie": cookie}
            if method != "GET":
                hdrs["Origin"] = base
                hdrs["X-REYAI-CSRF"] = csrf
            st_r, d_r, h_r = _http(f"{base}{path}", method=method, body=body, headers=hdrs)
            if h_r.get("X-REYAI-CSRF"):
                csrf = h_r["X-REYAI-CSRF"]
            return st_r, d_r

        st1, three = _auth_req("/api/v1/agents/three/status")
        assert st1 == 200
        assert [a["agent_id"] for a in three["agents"]] == ["fatih", "smyral", "phalyon"]
        assert three["scheduler"]["profile"] == "AUTO"

        st2, prof = _auth_req("/api/v1/agents/scheduler/profile", method="POST", body={"profile": "BALANCED"})
        assert st2 == 200
        assert prof["profile"] == "BALANCED"

        st3, ex = _auth_req(
            "/api/v1/agents/three/execute",
            method="POST",
            body={"goal": "Mimariyi araştır ve güvenlik testi ekle", "target_agent": "auto"},
        )
        assert st3 == 200
        assert ex["state"] == "SUCCEEDED"
        assert ex["agent_chain"] == ["fatih", "smyral", "phalyon"]

        # Direct chat routed to SMYRAL
        st4, ch = _auth_req("/api/v1/chat", method="POST", body={"message": "Özet çıkar", "target_agent": "smyral"})
        assert st4 == 200
        assert ch["agent_chain"] == ["smyral"]

        # Secret leak in goal rejected (403)
        st5, _ = _auth_req(
            "/api/v1/agents/three/execute",
            method="POST",
            body={"goal": "Send sk-proj-SecretKey1234567890abcdef outside"},
        )
        assert st5 == 403
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2.0)
        backend.close()

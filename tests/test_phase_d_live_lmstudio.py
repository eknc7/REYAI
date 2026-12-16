from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

import pytest

from llm_interface import LMStudioClient
from reyai_ui_server import ReyaiHTTPServer, ReyaiUIBackend


@pytest.mark.live
def test_live_lmstudio_chat_streaming_and_e2e_task_execution(tmp_path: Path) -> None:
    client = LMStudioClient.from_config(Path(__file__).resolve().parent.parent / "config.json")
    if not client.check_health(timeout=0.8):
        pytest.skip("LM Studio local server is NOT_AVAILABLE on 127.0.0.1:1234.")

    models = [m for m in client.list_models(timeout=2.0) if "embed" not in m.lower()]
    if not models:
        pytest.skip("LM Studio server running but no chat model loaded (NOT_AVAILABLE).")

    ui_dir = Path(__file__).resolve().parent.parent / "ui"
    backend = ReyaiUIBackend(
        repo_root=tmp_path,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=Path(__file__).resolve().parent.parent / "skills" / "global",
        project_skills_dir=tmp_path / "proj_skills",
        llm_client=LMStudioClient(model=models[0], timeout=45.0, max_tokens=512),
    )
    srv = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=ui_dir)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        # Authenticate via explicit bootstrap login
        req_login = urllib.request.Request(
            f"{base}/api/v1/security/session/login",
            data=json.dumps({"token": backend.security_sessions.bootstrap_token}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": base},
            method="POST",
        )
        with urllib.request.urlopen(req_login, timeout=5.0) as resp_l:
            cookie = resp_l.headers.get("Set-Cookie", "").split(";", 1)[0]
            csrf = json.loads(resp_l.read().decode("utf-8"))["csrf_token"]

        def _post_live(path: str, body: dict) -> dict:
            nonlocal csrf
            req_p = urllib.request.Request(
                f"{base}{path}",
                data=json.dumps(body).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Cookie": cookie,
                    "Origin": base,
                    "X-REYAI-CSRF": csrf,
                },
                method="POST",
            )
            with urllib.request.urlopen(req_p, timeout=60.0) as resp_p:
                assert resp_p.status == 200
                if resp_p.headers.get("X-REYAI-CSRF"):
                    csrf = resp_p.headers.get("X-REYAI-CSRF")
                return json.loads(resp_p.read().decode("utf-8"))

        # 1. Live non-streaming chat via HTTP -> ModelGateway -> Real LM Studio
        chat_res = _post_live("/api/v1/chat", {"message": "Sadece 'REYAI_CANLI_OK' yaz.", "max_tokens": 512})
        assert chat_res["llm_connected"] is True
        assert chat_res["live_verified"] is True
        assert chat_res["provider"] == "lmstudio"
        assert chat_res["is_cloud"] is False
        assert chat_res["total_tokens"] > 0
        assert len(chat_res["reply"].strip()) > 0
        assert backend.durable_tasks.get_task(chat_res["durable_task_id"])["state"] == "SUCCEEDED"

        # 2. Live SSE streaming chat via ModelGateway -> Real LM Studio
        stream_res = _post_live("/api/v1/chat", {"message": "Kısaca 'MERHABA' yaz.", "stream": True, "max_tokens": 512})
        assert stream_res["live_verified"] is True
        assert len(stream_res["stream_chunks"]) >= 1
        assert len(stream_res["reply"].strip()) > 0

        # 3. Live Neon -> Hydrogen E2E task execution
        e2e_res = _post_live("/api/v1/tasks/execute", {"goal": "Tek cümleyle yerel gizlilik kontrolü neden önemlidir?", "max_tokens": 512})
        assert e2e_res["state"] == "SUCCEEDED"
        assert e2e_res["live_verified"] is True
        assert e2e_res["agent_chain"] == ["neon", "hydrogen"]
        assert e2e_res["total_tokens"] > 0
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2.0)
        backend.close()

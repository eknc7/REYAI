from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

import pytest

from llm_interface import LMStudioClient
from reyai_ui_server import ReyaiHTTPServer, ReyaiUIBackend


@pytest.mark.live
def test_live_lmstudio_three_agent_fatih_smyral_phalyon_workflow(tmp_path: Path) -> None:
    client = LMStudioClient.from_config(Path(__file__).resolve().parent.parent / "config.json")
    if not client.check_health(timeout=0.8):
        pytest.skip("LM Studio local server is NOT_AVAILABLE on 127.0.0.1:1234.")
    models = [m for m in client.list_models(timeout=2.0) if "embed" not in m.lower()]
    if not models:
        pytest.skip("LM Studio server running but no chat model loaded.")

    ui_dir = Path(__file__).resolve().parent.parent / "ui"
    backend = ReyaiUIBackend(
        repo_root=tmp_path,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=Path(__file__).resolve().parent.parent / "skills" / "global",
        project_skills_dir=tmp_path / "proj_skills",
        llm_client=LMStudioClient(model=models[0], timeout=60.0, max_tokens=512),
    )
    # Assign the live loaded local model to all 3 agents so shared-model local execution runs smoothly
    for aid in ("fatih", "smyral", "phalyon"):
        backend.agent_registry.reassign_model(aid, model=models[0], provider="lmstudio")

    srv = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=ui_dir)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        req_login = urllib.request.Request(
            f"{base}/api/v1/security/session/login",
            data=json.dumps({"token": backend.security_sessions.bootstrap_token}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": base},
            method="POST",
        )
        with urllib.request.urlopen(req_login, timeout=5.0) as resp_l:
            cookie = resp_l.headers.get("Set-Cookie", "").split(";", 1)[0]
            csrf = json.loads(resp_l.read().decode("utf-8"))["csrf_token"]

        req = urllib.request.Request(
            f"{base}/api/v1/agents/three/execute",
            data=json.dumps(
                {
                    "goal": "Yerel gizlilik kontrolünün avantajlarını araştır ve kısa bir Python doğrulama fonksiyonu tasarla.",
                    "target_agent": "auto",
                    "max_tokens": 512,
                }
            ).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Cookie": cookie,
                "Origin": base,
                "X-REYAI-CSRF": csrf,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=120.0) as resp:
            assert resp.status == 200
            res = json.loads(resp.read().decode("utf-8"))

        assert res["state"] == "SUCCEEDED"
        assert res["live_verified"] is True
        assert res["agent_chain"] == ["fatih", "smyral", "phalyon"]
        assert res["verification"]["verified"] is True
        assert res["total_tokens"] > 0
        assert len(res["messages"]) == 4
        assert len(res["final_output"].strip()) > 0
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2.0)
        backend.close()

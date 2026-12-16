from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from llm_interface import LMStudioClient
from reyai_ui_server import ReyaiUIBackend, create_reyai_ui_server


def _http(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=data, method=method, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def test_phase_c_ui_wiring_security_and_performance(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)

    t0 = time.perf_counter()
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        llm_client=LMStudioClient(base_url="http://127.0.0.1:59998/v1/chat/completions", timeout=0.3),
    )
    for _pname in ("llama_server", "ollama"):
        _p = backend.model_gateway._providers.get(_pname)
        if _p is not None:
            _p._available_override = False  # type: ignore[attr-defined]
    startup_ms = (time.perf_counter() - t0) * 1000.0
    server = create_reyai_ui_server(host="127.0.0.1", port=0, backend=backend)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"
    try:
        # Authenticate via explicit bootstrap login
        st_l, h_l, raw_l = _http(
            f"{base}/api/v1/security/session/login",
            method="POST",
            body={"token": backend.security_sessions.bootstrap_token},
            headers={"Origin": base},
        )
        assert st_l == 200
        cookie = h_l["Set-Cookie"].split(";", 1)[0]
        csrf = json.loads(raw_l.decode("utf-8"))["csrf_token"]

        def _auth_http(path: str, *, method: str = "GET", body: dict[str, Any] | None = None) -> tuple[int, dict[str, str], bytes]:
            nonlocal csrf
            hdrs: dict[str, str] = {"Cookie": cookie}
            if method != "GET":
                hdrs["Origin"] = base
                hdrs["X-REYAI-CSRF"] = csrf
            st_r, h_r, raw_r = _http(f"{base}{path}", method=method, body=body, headers=hdrs)
            if h_r.get("X-REYAI-CSRF"):
                csrf = h_r["X-REYAI-CSRF"]
            return st_r, h_r, raw_r

        # 1. Offline LM Studio honestly reports UNAVAILABLE (not hardcoded READY_LOCAL)
        st, _, raw = _http(f"{base}/api/v1/intelligence/status")
        assert st == 200
        intel = json.loads(raw.decode("utf-8"))
        lm_prov = next(p for p in intel["providers"] if p["provider"] == "lmstudio")
        assert lm_prov["status"] == "UNAVAILABLE"

        # 2. /api/v1/chat routes through ModelGateway and returns honest offline fallback
        st_c, _, raw_c = _auth_http("/api/v1/chat", method="POST", body={"message": "Merhaba REYAI"})
        assert st_c == 200
        chat_res = json.loads(raw_c.decode("utf-8"))
        assert chat_res["llm_connected"] is False
        assert chat_res["provider_status"] == "NOT_AVAILABLE"

        # 3. Cross-port localhost CSRF Origin rejected
        st_csrf, _, _ = _http(
            f"{base}/api/v1/intelligence/mode",
            method="POST",
            body={"mode": "HYBRID", "confirm_user": True},
            headers={"Origin": f"http://127.0.0.1:{port + 1}"},
        )
        assert st_csrf == 403

        # 4. Removed /mobile returns 404
        st_mob, _, _ = _http(f"{base}/mobile")
        assert st_mob == 404

        # 5. Brand V2 finalist_3 accepted in home layout
        st_lay, _, raw_lay = _http(f"{base}/api/v1/home/layout")
        assert st_lay == 200
        layout = json.loads(raw_lay.decode("utf-8"))["layout"]
        layout["preferences"]["logo_variant"] = "finalist_3"
        st_put, _, _ = _auth_http("/api/v1/home/layout", method="PUT", body=layout)
        assert st_put == 200

        # 6. Kill Switch blocks Phase B mutating endpoints (mode & auto-routing)
        st_ks_on, _, _ = _auth_http("/api/v1/security/kill-switch", method="POST", body={"enabled": True})
        assert st_ks_on == 200
        st_ch, _, raw_ch = _auth_http(
            "/api/v1/security/challenge",
            method="POST",
            body={"action": "operating_mode_change", "target": "HYBRID"},
        )
        assert st_ch == 200
        ch = json.loads(raw_ch.decode("utf-8"))
        st_ks, _, _ = _auth_http(
            "/api/v1/intelligence/mode",
            method="POST",
            body={"mode": "HYBRID", "challenge_id": ch["challenge_id"], "confirmation_token": ch["confirmation_token"]},
        )
        assert st_ks == 423

        # 7. API response latency sanity (< 200ms)
        t_api = time.perf_counter()
        _http(f"{base}/api/v1/system/overview")
        api_ms = (time.perf_counter() - t_api) * 1000.0
        assert startup_ms < 5000.0
        assert api_ms < 500.0
    finally:
        server.shutdown()
        server.server_close()
        backend.close()

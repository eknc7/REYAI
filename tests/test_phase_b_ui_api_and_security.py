from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from llm_interface import MockLLMClient
from reyai_ui_server import ReyaiUIBackend, create_reyai_ui_server


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=data, method=method, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8")), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8")), dict(exc.headers)


class _OwnerSession:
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

    def req(self, path: str, *, method: str = "GET", body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        hdrs: dict[str, str] = {"Cookie": self.cookie}
        if method != "GET":
            hdrs["Origin"] = self.base
            hdrs["X-REYAI-CSRF"] = self.csrf
        st, data, resp_hdrs = _http_json(f"{self.base}{path}", method=method, body=body, headers=hdrs)
        if resp_hdrs.get("X-REYAI-CSRF"):
            self.csrf = resp_hdrs["X-REYAI-CSRF"]
        return st, data

    def challenge_req(
        self, action: str, target: str, path: str, body: dict[str, Any], *, method: str = "POST"
    ) -> tuple[int, dict[str, Any]]:
        sc, ch = self.req("/api/v1/security/challenge", method="POST", body={"action": action, "target": target})
        assert sc == 200, ch
        return self.req(
            path,
            method=method,
            body={**body, "challenge_id": ch["challenge_id"], "confirmation_token": ch["confirmation_token"]},
        )


class _StubHealthProvider:
    def collect_raw_metrics(self, *, disk_path: str | Path) -> dict[str, Any]:
        return {
            "cpu_percent": 15.0,
            "ram_used_percent": 40.0,
            "ram_available_mb": 8192.0,
            "disk_free_percent": 60.0,
            "disk_free_gb": 250.0,
            "gpu_name": "Test GPU",
            "gpu_vram_used_mb": 1024.0,
            "gpu_vram_total_mb": 8192.0,
            "lm_studio_process_detected": False,
            "loaded_models": (),
            "model_load_status": "kapalı",
        }


def test_phase_b_ui_api_endpoints_and_secret_non_disclosure(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "project_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        pc_health_provider=_StubHealthProvider(),
        llm_client=MockLLMClient(default_response="OK"),
    )
    server = create_reyai_ui_server(host="127.0.0.1", port=0, backend=backend)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        client = _OwnerSession(base, backend.security_sessions.bootstrap_token)
        st, intel = client.req("/api/v1/intelligence/status")
        assert st == 200
        assert intel["operating_mode"] == "LOCAL"

        # Switching to HYBRID without server challenge is rejected
        st_deny, _ = client.req(
            "/api/v1/intelligence/mode",
            method="POST",
            body={"mode": "HYBRID", "confirm_user": False},
        )
        assert st_deny == 403

        st_ok, mode_res = client.challenge_req(
            "operating_mode_change",
            "HYBRID",
            "/api/v1/intelligence/mode",
            {"mode": "HYBRID"},
        )
        assert st_ok == 200
        assert mode_res["operating_mode"] == "HYBRID"

        # Store API key in DPAPI SecretVault; verify /api/v1/settings/providers NEVER returns raw secret
        secret_val = "sk-test-never-disclose-9876543210"
        st_k, k_res = client.challenge_req(
            "provider_key_change",
            "openai_api_key",
            "/api/v1/settings/providers/key",
            {"key_name": "openai_api_key", "api_key": secret_val},
        )
        assert st_k == 200
        assert k_res["status"] == "CONFIGURED_NOT_LIVE_VERIFIED"

        st_p, p_res = client.req("/api/v1/settings/providers")
        assert st_p == 200
        assert secret_val not in json.dumps(p_res)

        # Agents, tools, telemetry endpoints
        assert client.req("/api/v1/agents/status")[0] == 200
        assert client.req("/api/v1/tools/status")[0] == 200
        assert client.req("/api/v1/telemetry/summary")[0] == 200

        # Mobile remote command remains fail-closed 403
        st_mob, mob_res = client.req("/api/v1/mobile/bridge/command", method="POST", body={"cmd": "status"})
        assert st_mob == 403
        assert mob_res["error_code"] == "MOBILE_REMOTE_DISABLED"
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_ui_files_have_zero_innerhtml_or_eval() -> None:
    ui_dir = Path(__file__).resolve().parent.parent / "ui"
    for p in list(ui_dir.rglob("*.js")) + list(ui_dir.rglob("*.html")):
        txt = p.read_text(encoding="utf-8")
        for forbidden in (".innerHTML", ".outerHTML", ".insertAdjacentHTML", "eval("):
            assert forbidden not in txt, f"Forbidden {forbidden} in {p}"

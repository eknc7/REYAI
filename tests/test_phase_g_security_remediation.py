from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from llm_interface import LMStudioClient
from reyai_ui_server import LocalSecuritySessionManager, ReyaiUIBackend, create_reyai_ui_server


class _StubHealthProvider:
    def collect_raw_metrics(self, *, disk_path: str | Path) -> dict[str, Any]:
        return {
            "cpu_percent": 15.0,
            "ram_used_percent": 35.0,
            "ram_available_mb": 12000.0,
            "disk_free_percent": 65.0,
            "disk_free_gb": 300.0,
            "gpu_name": "Stub GPU",
            "gpu_vram_used_mb": 500.0,
            "gpu_vram_total_mb": 8192.0,
            "lm_studio_process_detected": False,
            "loaded_models": (),
            "model_load_status": "kapalı",
        }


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


def _http_raw(url: str, *, headers: dict[str, str] | None = None) -> tuple[int, str, dict[str, str]]:
    req = urllib.request.Request(url, method="GET", headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8"), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8"), dict(exc.headers)


def _start_server(tmp_path: Path, *, llm_client: LMStudioClient | None = None) -> tuple[ReyaiUIBackend, Any, str]:
    backend = ReyaiUIBackend(
        repo_root=Path(__file__).resolve().parent.parent,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        pc_health_provider=_StubHealthProvider(),
        llm_client=llm_client or LMStudioClient(base_url="http://127.0.0.1:59997/v1/chat/completions", timeout=0.3),
    )
    server = create_reyai_ui_server(backend=backend, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return backend, server, f"http://{host}:{port}"


def _acquire_owner_headers(base: str, bootstrap_token: str) -> dict[str, str]:
    st_idx, _, idx_headers = _http_raw(f"{base}/")
    assert st_idx == 200
    assert "Set-Cookie" not in idx_headers
    st_login, login_body, login_headers = _http_json(
        f"{base}/api/v1/security/session/login",
        method="POST",
        body={"token": bootstrap_token},
        headers={"Origin": base},
    )
    assert st_login == 200, login_body
    cookie_hdr = login_headers.get("Set-Cookie", "")
    assert "HttpOnly" in cookie_hdr
    assert "SameSite=Strict" in cookie_hdr
    sid_cookie = cookie_hdr.split(";", 1)[0]
    st_sess, sess_body, _ = _http_json(
        f"{base}/api/v1/security/session",
        headers={"Cookie": sid_cookie},
    )
    assert st_sess == 200
    return {
        "Cookie": sid_cookie,
        "X-REYAI-CSRF": sess_body["csrf_token"],
        "Origin": base,
    }


def test_g1_kill_switch_and_read_only_5_layer_auth(tmp_path: Path) -> None:
    backend, server, base = _start_server(tmp_path)
    try:
        # Unauthenticated session endpoint fails closed
        st_no_sess, _, _ = _http_json(f"{base}/api/v1/security/session")
        assert st_no_sess == 401

        # Obtain legitimate owner headers via explicit login (GET / must not auto-issue session)
        owner_headers = _acquire_owner_headers(base, backend.security_sessions.bootstrap_token)

        # Activate both kill switch & read-only using authenticated owner session
        st_on, _, hdr_on = _http_json(
            f"{base}/api/v1/security/kill-switch",
            method="POST",
            body={"enabled": True},
            headers=owner_headers,
        )
        assert st_on == 200
        owner_headers["X-REYAI-CSRF"] = hdr_on["X-REYAI-CSRF"]
        st_ro_on, _, hdr_ro = _http_json(
            f"{base}/api/v1/security/read-only",
            method="POST",
            body={"enabled": True},
            headers=owner_headers,
        )
        assert st_ro_on == 200
        owner_headers["X-REYAI-CSRF"] = hdr_ro["X-REYAI-CSRF"]

        # 1. Unauthenticated confirm_user=True is rejected
        st_1, _, _ = _http_json(
            f"{base}/api/v1/security/kill-switch",
            method="POST",
            body={"enabled": False, "confirm_user": True},
            headers={"Origin": base},
        )
        assert st_1 == 401
        assert backend.emergency_stop.is_kill_switch_active is True

        # 2. Unauthenticated read-only disable confirm_user=True is rejected
        st_2, _, _ = _http_json(
            f"{base}/api/v1/security/read-only",
            method="POST",
            body={"enabled": False, "confirm_user": True},
            headers={"Origin": base},
        )
        assert st_2 == 401
        assert backend.emergency_stop.is_read_only_mode is True

        # 3. Non-owner role is rejected
        viewer = backend.security_sessions.create_session(role="viewer", actor="viewer_user")
        st_3, _, _ = _http_json(
            f"{base}/api/v1/security/kill-switch",
            method="POST",
            body={"enabled": False, "confirm_user": True},
            headers={
                "Cookie": f"reyai_sid={viewer['sid']}",
                "X-REYAI-CSRF": viewer["csrf_token"],
                "Origin": base,
            },
        )
        assert st_3 == 403

        # 4. Missing/invalid CSRF rejected
        st_4, _, _ = _http_json(
            f"{base}/api/v1/security/challenge",
            method="POST",
            body={"action": "kill_switch_disable"},
            headers={"Cookie": owner_headers["Cookie"], "Origin": base, "X-REYAI-CSRF": "wrong"},
        )
        assert st_4 == 403

        # 5. Missing Origin or cross-origin rejected
        st_5a, _, _ = _http_json(
            f"{base}/api/v1/security/challenge",
            method="POST",
            body={"action": "kill_switch_disable"},
            headers={"Cookie": owner_headers["Cookie"], "X-REYAI-CSRF": owner_headers["X-REYAI-CSRF"]},
        )
        assert st_5a == 403
        st_5b, _, _ = _http_json(
            f"{base}/api/v1/security/challenge",
            method="POST",
            body={"action": "kill_switch_disable"},
            headers={**owner_headers, "Origin": "http://evil.example:9999"},
        )
        assert st_5b == 403

        # 6. Raw confirm_user=True without challenge rejected even with valid session+CSRF+Origin
        st_6, _, hdr_6 = _http_json(
            f"{base}/api/v1/security/kill-switch",
            method="POST",
            body={"enabled": False, "confirm_user": True},
            headers=owner_headers,
        )
        assert st_6 == 403
        assert backend.emergency_stop.is_kill_switch_active is True
        owner_headers["X-REYAI-CSRF"] = hdr_6["X-REYAI-CSRF"]

        # 7. Action mismatch rejected
        st_ch_ro, ch_ro, hdr_ch1 = _http_json(
            f"{base}/api/v1/security/challenge",
            method="POST",
            body={"action": "read_only_disable"},
            headers=owner_headers,
        )
        assert st_ch_ro == 200
        owner_headers["X-REYAI-CSRF"] = hdr_ch1["X-REYAI-CSRF"]
        st_7, _, hdr_7 = _http_json(
            f"{base}/api/v1/security/kill-switch",
            method="POST",
            body={
                "enabled": False,
                "challenge_id": ch_ro["challenge_id"],
                "confirmation_token": ch_ro["confirmation_token"],
            },
            headers=owner_headers,
        )
        assert st_7 == 403
        owner_headers["X-REYAI-CSRF"] = hdr_7["X-REYAI-CSRF"]

        # 8. Valid read-only disable succeeds
        st_8, _, hdr_8 = _http_json(
            f"{base}/api/v1/security/read-only",
            method="POST",
            body={
                "enabled": False,
                "challenge_id": ch_ro["challenge_id"],
                "confirmation_token": ch_ro["confirmation_token"],
            },
            headers=owner_headers,
        )
        assert st_8 == 200
        assert backend.emergency_stop.is_read_only_mode is False
        owner_headers["X-REYAI-CSRF"] = hdr_8["X-REYAI-CSRF"]

        # 9. Valid kill-switch disable succeeds once, replay fails
        st_ch_ks, ch_ks, hdr_ch2 = _http_json(
            f"{base}/api/v1/security/challenge",
            method="POST",
            body={"action": "kill_switch_disable"},
            headers=owner_headers,
        )
        assert st_ch_ks == 200
        owner_headers["X-REYAI-CSRF"] = hdr_ch2["X-REYAI-CSRF"]
        st_9a, _, hdr_9a = _http_json(
            f"{base}/api/v1/security/kill-switch",
            method="POST",
            body={
                "enabled": False,
                "challenge_id": ch_ks["challenge_id"],
                "confirmation_token": ch_ks["confirmation_token"],
            },
            headers=owner_headers,
        )
        assert st_9a == 200
        assert backend.emergency_stop.is_kill_switch_active is False
        owner_headers["X-REYAI-CSRF"] = hdr_9a["X-REYAI-CSRF"]

        # Re-enable and attempt replay with consumed challenge
        _, _, hdr_re = _http_json(
            f"{base}/api/v1/security/kill-switch",
            method="POST",
            body={"enabled": True},
            headers=owner_headers,
        )
        owner_headers["X-REYAI-CSRF"] = hdr_re["X-REYAI-CSRF"]
        st_9b, _, _ = _http_json(
            f"{base}/api/v1/security/kill-switch",
            method="POST",
            body={
                "enabled": False,
                "challenge_id": ch_ks["challenge_id"],
                "confirmation_token": ch_ks["confirmation_token"],
            },
            headers=owner_headers,
        )
        assert st_9b == 403

        # Verify failed auth attempts were logged
        events_text = (tmp_path / "logs" / "agent_events.jsonl").read_text(encoding="utf-8")
        assert "security.auth_failed" in events_text
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_g1_expired_challenge_rejected() -> None:
    mgr = LocalSecuritySessionManager(challenge_ttl_sec=0.05)
    sess = mgr.create_session(role="owner", actor="owner")
    ch = mgr.issue_challenge(sid=sess["sid"], action="kill_switch_disable")
    time.sleep(0.08)
    ok, reason = mgr.consume_challenge(
        sid=sess["sid"],
        action="kill_switch_disable",
        challenge_id=ch["challenge_id"],
        confirmation_token=ch["confirmation_token"],
    )
    assert ok is False
    assert reason == "challenge_expired"


def test_g2_offline_three_agent_chat_and_reconnect(tmp_path: Path) -> None:
    backend, server, base = _start_server(tmp_path)
    try:
        owner_headers = _acquire_owner_headers(base, backend.security_sessions.bootstrap_token)

        # Force all local providers offline
        lm = backend.model_gateway._providers.get("lmstudio")
        assert lm is not None
        lm._available_override = False  # type: ignore[attr-defined]
        for _pname in ("llama_server", "ollama"):
            _p = backend.model_gateway._providers.get(_pname)
            if _p is not None:
                _p._available_override = False  # type: ignore[attr-defined]

        # All target_agent modes return structured HTTP 200 offline payload (never HTTP 500)
        for target in ("fatih", "smyral", "phalyon", "auto"):
            st, body, hdrs = _http_json(
                f"{base}/api/v1/chat",
                method="POST",
                body={"message": f"Merhaba {target}", "target_agent": target},
                headers=owner_headers,
            )
            assert st == 200
            owner_headers["X-REYAI-CSRF"] = hdrs["X-REYAI-CSRF"]
            assert body["llm_connected"] is False
            assert body["live_verified"] is False
            assert body["provider_status"] == "NOT_AVAILABLE"
            assert body["offline_reason_code"] == "LOCAL_LLM_OFFLINE"
            assert body["can_retry"] is True
            assert body["queued_task_id"] is not None

        # Verify durable tasks exist in WAITING state
        tasks = backend.durable_tasks.list_tasks(limit=20)
        waiting = [t for t in tasks if t["state"] == "WAITING"]
        assert len(waiting) >= 4

        # queue_if_offline=False skips creating queued task
        st_nq, body_nq, hdrs_nq = _http_json(
            f"{base}/api/v1/chat",
            method="POST",
            body={"message": "Kuyruksuz dene", "target_agent": "fatih", "queue_if_offline": False},
            headers=owner_headers,
        )
        assert st_nq == 200
        owner_headers["X-REYAI-CSRF"] = hdrs_nq["X-REYAI-CSRF"]
        assert body_nq["queued_task_id"] is None

        # Reconnect while offline -> connected=False
        st_r1, r1, hdrs_r1 = _http_json(
            f"{base}/api/v1/intelligence/reconnect",
            method="POST",
            body={},
            headers=owner_headers,
        )
        assert st_r1 == 200
        owner_headers["X-REYAI-CSRF"] = hdrs_r1["X-REYAI-CSRF"]
        assert r1["connected"] is False
        assert r1["provider_status"] == "UNAVAILABLE"

        # Simulate LM Studio coming back online -> reconnect succeeds
        lm._available_override = True  # type: ignore[attr-defined]
        st_r2, r2, hdrs_r2 = _http_json(
            f"{base}/api/v1/intelligence/reconnect",
            method="POST",
            body={},
            headers=owner_headers,
        )
        assert st_r2 == 200
        owner_headers["X-REYAI-CSRF"] = hdrs_r2["X-REYAI-CSRF"]
        assert r2["connected"] is True
        assert r2["provider_status"] == "READY_LOCAL"
    finally:
        server.shutdown()
        server.server_close()
        backend.close()

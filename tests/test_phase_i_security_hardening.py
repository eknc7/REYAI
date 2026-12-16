from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from agent_registry import AgentMessage, PrivilegeEscalationError
from emergency_stop import EmergencyStopError
from llm_interface import MockLLMClient
from permissions import AccessDeniedError
from reyai_ui_server import (
    EndpointRateLimiter,
    LocalSecuritySessionManager,
    ReyaiHTTPServer,
    ReyaiUIBackend,
)


class _StubHealthProvider:
    def collect_raw_metrics(self, *, disk_path: str | Path) -> dict[str, Any]:
        return {
            "cpu_percent": 12.0,
            "ram_used_percent": 32.0,
            "ram_available_mb": 16384.0,
            "disk_free_percent": 60.0,
            "disk_free_gb": 250.0,
            "gpu_name": "Stub GPU",
            "gpu_vram_used_mb": 600.0,
            "gpu_vram_total_mb": 8192.0,
            "lm_studio_process_detected": False,
            "loaded_models": (),
            "model_load_status": "kapalı",
        }


def _http_raw_req(
    url: str,
    *,
    method: str = "GET",
    raw_body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, str, dict[str, str]]:
    req = urllib.request.Request(url, data=raw_body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, resp.read().decode("utf-8"), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8"), dict(exc.headers)


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    st, raw, hdrs = _http_raw_req(url, method=method, raw_body=data, headers=req_headers)
    return st, json.loads(raw), hdrs


def _start_server(
    tmp_path: Path,
    *,
    rate_limiter: EndpointRateLimiter | None = None,
) -> tuple[ReyaiUIBackend, ReyaiHTTPServer, str]:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        pc_health_provider=_StubHealthProvider(),
        llm_client=MockLLMClient(default_response="Phase I verified response."),
        rate_limiter=rate_limiter,
    )
    server = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=repo_root / "ui")
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    return backend, server, base


def _login_owner(base: str, bootstrap_token: str, *, extra_headers: dict[str, str] | None = None) -> dict[str, str]:
    hdrs = {"Origin": base, **(extra_headers or {})}
    st, body, resp_hdrs = _http_json(
        f"{base}/api/v1/security/session/login",
        method="POST",
        body={"token": bootstrap_token},
        headers=hdrs,
    )
    assert st == 200, body
    cookie = resp_hdrs["Set-Cookie"].split(";", 1)[0]
    return {"Cookie": cookie, "X-REYAI-CSRF": body["csrf_token"], "Origin": base}


# ---------------------------------------------------------------------------
# 1. AUDIT-SEC-01: Complete Mutation Endpoint Auth, CSRF & Spoof Matrix
# ---------------------------------------------------------------------------

MUTATION_ENDPOINTS: list[tuple[str, str, dict[str, Any]]] = [
    ("PUT", "/api/v1/home/layout", {"widgets": [{"id": "tasks_hero", "visible": True, "size": "2x1"}]}),
    ("POST", "/api/v1/skills", {"name": "x-skill", "description": "Valid test description length > 20", "scope": "project"}),
    ("PUT", "/api/v1/skills/secure-development", {"description": "Tamper attempt"}),
    ("POST", "/api/v1/skills/select", {"task_text": "test"}),
    ("POST", "/api/v1/skills/secure-development/status", {"status": "inactive"}),
    ("POST", "/api/v1/learn/run", {"topic": "test"}),
    ("POST", "/api/v1/learn/proposals/lp-123/approve", {"user_approved": True}),
    ("POST", "/api/v1/learn/proposals/lp-123/reject", {"reason": "no"}),
    ("POST", "/api/v1/tasks/plan", {"goal": "test plan"}),
    ("POST", "/api/v1/tasks/execute", {"goal": "test exec"}),
    ("POST", "/api/v1/tasks/resume", {"task_id": "t-1", "confirm_user": True}),
    ("POST", "/api/v1/tasks/cancel", {"task_id": "t-1"}),
    ("POST", "/api/v1/agents/three/execute", {"goal": "test 3 agents"}),
    ("POST", "/api/v1/agents/scheduler/profile", {"profile": "BALANCED"}),
    ("POST", "/api/v1/chat", {"message": "hello"}),
    ("POST", "/api/v1/security/challenge", {"action": "kill_switch_disable"}),
    ("POST", "/api/v1/security/read-only", {"enabled": True}),
    ("POST", "/api/v1/security/kill-switch", {"enabled": True}),
    ("POST", "/api/v1/security/session/logout", {}),
    ("POST", "/api/v1/security/session/refresh", {}),
    ("POST", "/api/v1/security/session/revoke-all", {}),
    ("POST", "/api/v1/intelligence/mode", {"mode": "HYBRID", "confirm_user": True}),
    ("POST", "/api/v1/intelligence/reconnect", {}),
    ("POST", "/api/v1/intelligence/auto-routing", {"enabled": False}),
    ("POST", "/api/v1/settings/providers/key", {"key_name": "openai_api_key", "api_key": "sk-test-1234567890"}),
    ("POST", "/api/v1/settings/providers/config", {"provider": "lmstudio", "enabled": True}),
    ("POST", "/api/v1/cloud/budget", {"daily_limit_usd": 10.0, "confirm_user": True}),
]


def test_audit_sec_01_all_mutation_endpoints_fail_closed_matrix(tmp_path: Path) -> None:
    backend, server, base = _start_server(
        tmp_path,
        rate_limiter=EndpointRateLimiter({"login": (100, 60.0), "challenge": (200, 60.0), "mutation": (1000, 60.0)}),
    )
    try:
        # 1. Unauthenticated requests with valid Origin must fail 401 on EVERY mutation endpoint
        for method, path, body in MUTATION_ENDPOINTS:
            st, res, _ = _http_json(f"{base}{path}", method=method, body=body, headers={"Origin": base})
            assert st == 401, f"Expected 401 for {method} {path}, got {st}: {res}"
            assert res["error_code"] == "AUTH_REQUIRED"

        # Mobile bridge command is ALWAYS 403 fail-closed
        st_mob, mob_res, _ = _http_json(
            f"{base}/api/v1/mobile/bridge/command",
            method="POST",
            body={"cmd": "status"},
            headers={"Origin": base},
        )
        assert st_mob == 403 and mob_res["error_code"] == "MOBILE_REMOTE_DISABLED"

        # 2. Request security checks across representative & secondary endpoints
        owner = _login_owner(base, backend.security_sessions.bootstrap_token)
        probe_routes = [
            ("POST", "/api/v1/intelligence/mode", {"mode": "HYBRID"}),
            ("POST", "/api/v1/cloud/budget", {"daily_limit_usd": 10.0}),
            ("POST", "/api/v1/settings/providers/key", {"key_name": "openai_api_key", "api_key": "sk-12345"}),
            ("POST", "/api/v1/settings/providers/config", {"provider": "lmstudio", "enabled": True}),
            ("POST", "/api/v1/tasks/resume", {"task_id": "t-1"}),
            ("POST", "/api/v1/chat", {"message": "hi"}),
            ("PUT", "/api/v1/home/layout", {"widgets": [{"id": "tasks_hero", "visible": True, "size": "2x1"}]}),
        ]

        for method, path, body in probe_routes:
            # Missing Origin -> 403 ORIGIN_REQUIRED
            st_mo, r_mo, _ = _http_json(
                f"{base}{path}",
                method=method,
                body=body,
                headers={"Cookie": owner["Cookie"], "X-REYAI-CSRF": owner["X-REYAI-CSRF"]},
            )
            assert st_mo == 403 and r_mo["error_code"] == "ORIGIN_REQUIRED"

            # Wrong Origin -> 403 CSRF_ORIGIN_BLOCKED
            st_wo, r_wo, _ = _http_json(
                f"{base}{path}",
                method=method,
                body=body,
                headers={**owner, "Origin": "http://evil.example"},
            )
            assert st_wo == 403 and r_wo["error_code"] == "CSRF_ORIGIN_BLOCKED"

            # Spoofed Referer -> 403 REFERER_BLOCKED
            st_ref, r_ref, _ = _http_json(
                f"{base}{path}",
                method=method,
                body=body,
                headers={**owner, "Referer": "http://evil.example/steal"},
            )
            assert st_ref == 403 and r_ref["error_code"] == "REFERER_BLOCKED"

            # Wrong Content-Type -> 415 UNSUPPORTED_CONTENT_TYPE
            st_ct, raw_ct, _ = _http_raw_req(
                f"{base}{path}",
                method=method,
                raw_body=b"mode=HYBRID",
                headers={
                    "Cookie": owner["Cookie"],
                    "X-REYAI-CSRF": owner["X-REYAI-CSRF"],
                    "Origin": base,
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            assert st_ct == 415 and json.loads(raw_ct)["error_code"] == "UNSUPPORTED_CONTENT_TYPE"

            # Malformed JSON -> 400 INVALID_JSON
            st_js, raw_js, _ = _http_raw_req(
                f"{base}{path}",
                method=method,
                raw_body=b"{not-valid-json",
                headers={
                    "Cookie": owner["Cookie"],
                    "X-REYAI-CSRF": owner["X-REYAI-CSRF"],
                    "Origin": base,
                    "Content-Type": "application/json",
                },
            )
            assert st_js == 400 and json.loads(raw_js)["error_code"] == "INVALID_JSON"

            # Missing / invalid CSRF -> 403 CSRF_INVALID
            st_nc, r_nc, _ = _http_json(
                f"{base}{path}",
                method=method,
                body=body,
                headers={"Cookie": owner["Cookie"], "Origin": base, "X-REYAI-CSRF": "invalid-csrf"},
            )
            assert st_nc == 403 and r_nc["error_code"] == "CSRF_INVALID"

        # 3. Privilege-spoof fields in JSON body MUST be rejected (403 PRIVILEGE_SPOOF_REJECTED)
        for spoof_field in ("agent_id", "role", "permission", "permissions", "authorized", "is_admin", "bypass_auth", "caller_token"):
            st_sp, r_sp, _ = _http_json(
                f"{base}/api/v1/chat",
                method="POST",
                body={"message": "hi", spoof_field: "owner"},
                headers=owner,
            )
            assert st_sp == 403 and r_sp["error_code"] == "PRIVILEGE_SPOOF_REJECTED"

        # 4. CSRF token rotation: old CSRF token cannot be reused
        old_csrf = owner["X-REYAI-CSRF"]
        st_ok, _, hdr_ok = _http_json(
            f"{base}/api/v1/intelligence/auto-routing",
            method="POST",
            body={"enabled": True},
            headers=owner,
        )
        assert st_ok == 200
        new_csrf = hdr_ok["X-REYAI-CSRF"]
        assert new_csrf != old_csrf

        st_reuse, r_reuse, _ = _http_json(
            f"{base}/api/v1/intelligence/auto-routing",
            method="POST",
            body={"enabled": False},
            headers={"Cookie": owner["Cookie"], "Origin": base, "X-REYAI-CSRF": old_csrf},
        )
        assert st_reuse == 403 and r_reuse["error_code"] == "CSRF_REUSED"
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


# ---------------------------------------------------------------------------
# 2. AUDIT-SEC-02: Session Lifecycle, Fixation, Expiry, Logout & Multi-Tab
# ---------------------------------------------------------------------------

def test_audit_sec_02_no_auto_session_and_full_session_lifecycle(tmp_path: Path) -> None:
    backend, server, base = _start_server(
        tmp_path,
        rate_limiter=EndpointRateLimiter({"login": (5, 60.0), "challenge": (30, 60.0), "mutation": (100, 60.0)}),
    )
    try:
        # 1 & 2. Anonymous GET / and GET /index.html do NOT issue cookies or create sessions
        for static_path in ("/", "/index.html"):
            st, _, hdrs = _http_raw_req(f"{base}{static_path}")
            assert st == 200
            assert "Set-Cookie" not in hdrs
        assert len(backend.security_sessions._sessions) == 0

        # 3. Anonymous GET /api/v1/security/session -> 401
        st_s0, r_s0, _ = _http_json(f"{base}/api/v1/security/session")
        assert st_s0 == 401 and r_s0["error_code"] == "AUTH_REQUIRED"

        # 4. Forged session cookie -> 401
        st_fake, r_fake, _ = _http_json(
            f"{base}/api/v1/security/session",
            headers={"Cookie": "reyai_sid=forged_12345"},
        )
        assert st_fake == 401 and r_fake["error_code"] == "AUTH_REQUIRED"

        # 5. Wrong bootstrap token -> 401; brute force triggers 429 RATE_LIMITED
        for _ in range(5):
            st_bad, r_bad, _ = _http_json(
                f"{base}/api/v1/security/session/login",
                method="POST",
                body={"token": "wrong-token"},
                headers={"Origin": base},
            )
            assert st_bad == 401 and r_bad["error_code"] == "INVALID_CREDENTIALS"
        st_429, r_429, _ = _http_json(
            f"{base}/api/v1/security/session/login",
            method="POST",
            body={"token": "wrong-token"},
            headers={"Origin": base},
        )
        assert st_429 == 429 and r_429["error_code"] == "RATE_LIMITED"

        # Reset login rate limit for valid login test
        backend.rate_limiter._events.clear()

        # 6. Session fixation blocked: pre-supplied sid is NOT adopted
        fixed_sid = "attacker_fixed_session_id"
        owner = _login_owner(
            base,
            backend.security_sessions.bootstrap_token,
            extra_headers={"Cookie": f"reyai_sid={fixed_sid}"},
        )
        assert fixed_sid not in owner["Cookie"]
        assert backend.security_sessions.get_session(fixed_sid) is None

        # Bootstrap token must NEVER appear in logs or HTTP responses
        events_txt = (tmp_path / "logs" / "agent_events.jsonl").read_text(encoding="utf-8")
        tasks_txt = (tmp_path / "logs" / "tasks.jsonl").read_text(encoding="utf-8")
        assert backend.security_sessions.bootstrap_token not in events_txt
        assert backend.security_sessions.bootstrap_token not in tasks_txt

        # 7. Multi-tab consistency & session refresh rotation
        st_tab2, b_tab2, _ = _http_json(
            f"{base}/api/v1/security/session",
            headers={"Cookie": owner["Cookie"]},
        )
        assert st_tab2 == 200 and b_tab2["authenticated"] is True
        old_cookie = owner["Cookie"]

        st_ref, b_ref, h_ref = _http_json(
            f"{base}/api/v1/security/session/refresh",
            method="POST",
            body={},
            headers=owner,
        )
        assert st_ref == 200
        new_cookie = h_ref["Set-Cookie"].split(";", 1)[0]
        assert new_cookie != old_cookie
        # Old sid immediately invalidated
        st_old, _, _ = _http_json(f"{base}/api/v1/security/session", headers={"Cookie": old_cookie})
        assert st_old == 401

        owner = {"Cookie": new_cookie, "X-REYAI-CSRF": b_ref["csrf_token"], "Origin": base}

        # 8. Logout invalidates session across all tabs and purges pending challenges
        st_ch, ch_body, h_ch = _http_json(
            f"{base}/api/v1/security/challenge",
            method="POST",
            body={"action": "kill_switch_disable"},
            headers=owner,
        )
        assert st_ch == 200
        owner["X-REYAI-CSRF"] = h_ch["X-REYAI-CSRF"]

        st_out, _, _ = _http_json(
            f"{base}/api/v1/security/session/logout",
            method="POST",
            body={},
            headers=owner,
        )
        assert st_out == 200
        st_after, _, _ = _http_json(f"{base}/api/v1/security/session", headers={"Cookie": new_cookie})
        assert st_after == 401
        assert ch_body["challenge_id"] not in backend.security_sessions._challenges

        # 9. Revoke-all requires challenge and kills all sessions
        owner2 = _login_owner(base, backend.security_sessions.bootstrap_token)
        other_sess = backend.security_sessions.create_session(role="operator", actor="op_1")
        st_ra_no, _, h_ra_no = _http_json(
            f"{base}/api/v1/security/session/revoke-all",
            method="POST",
            body={},
            headers=owner2,
        )
        assert st_ra_no == 403
        owner2["X-REYAI-CSRF"] = h_ra_no["X-REYAI-CSRF"]
        st_ch2, ch2, h_ch2 = _http_json(
            f"{base}/api/v1/security/challenge",
            method="POST",
            body={"action": "sessions_revoke_all"},
            headers=owner2,
        )
        assert st_ch2 == 200
        owner2["X-REYAI-CSRF"] = h_ch2["X-REYAI-CSRF"]
        st_ra_ok, b_ra_ok, _ = _http_json(
            f"{base}/api/v1/security/session/revoke-all",
            method="POST",
            body={"challenge_id": ch2["challenge_id"], "confirmation_token": ch2["confirmation_token"]},
            headers=owner2,
        )
        assert st_ra_ok == 200 and b_ra_ok["revoked_count"] >= 2
        assert backend.security_sessions.get_session(other_sess["sid"]) is None
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_session_ttl_expiry_and_role_scope_isolation(tmp_path: Path) -> None:
    mgr = LocalSecuritySessionManager(session_ttl_sec=0.05, max_session_lifetime_sec=0.1)
    s = mgr.create_session(role="owner", actor="owner")
    assert mgr.get_session(s["sid"]) is not None
    time.sleep(0.08)
    assert mgr.get_session(s["sid"]) is None

    backend, server, base = _start_server(tmp_path)
    try:
        viewer = backend.security_sessions.create_session(role="viewer", actor="viewer_1")
        operator = backend.security_sessions.create_session(role="operator", actor="op_1")

        # Viewer cannot mutate anything
        st_v, r_v, _ = _http_json(
            f"{base}/api/v1/chat",
            method="POST",
            body={"message": "hello"},
            headers={"Cookie": f"reyai_sid={viewer['sid']}", "X-REYAI-CSRF": viewer["csrf_token"], "Origin": base},
        )
        assert st_v == 403 and r_v["error_code"] == "FORBIDDEN_SCOPE"

        # Operator CAN run normal chat & CAN activate emergency kill switch
        st_op_chat, _, h_op1 = _http_json(
            f"{base}/api/v1/chat",
            method="POST",
            body={"message": "operator chat"},
            headers={"Cookie": f"reyai_sid={operator['sid']}", "X-REYAI-CSRF": operator["csrf_token"], "Origin": base},
        )
        assert st_op_chat == 200
        op_csrf = h_op1["X-REYAI-CSRF"]

        # Operator CANNOT change operating mode, secrets, budget, or disable kill switch
        for path, body in (
            ("/api/v1/intelligence/mode", {"mode": "HYBRID"}),
            ("/api/v1/settings/providers/key", {"key_name": "openai_api_key", "api_key": "sk-123"}),
            ("/api/v1/cloud/budget", {"daily_limit_usd": 100}),
            ("/api/v1/agents/scheduler/profile", {"profile": "HIGH_PERFORMANCE"}),
            ("/api/v1/security/kill-switch", {"enabled": False}),
        ):
            st_op_deny, r_op_deny, h_op_d = _http_json(
                f"{base}{path}",
                method="POST",
                body=body,
                headers={"Cookie": f"reyai_sid={operator['sid']}", "X-REYAI-CSRF": op_csrf, "Origin": base},
            )
            assert st_op_deny == 403 and r_op_deny["error_code"] == "FORBIDDEN_ROLE"
            if h_op_d.get("X-REYAI-CSRF"):
                op_csrf = h_op_d["X-REYAI-CSRF"]

        # Operator CAN activate emergency kill switch even if mutation rate limit is exhausted
        backend.rate_limiter._limits["mutation"] = (0, 60.0)
        st_op_ks, _, _ = _http_json(
            f"{base}/api/v1/security/kill-switch",
            method="POST",
            body={"enabled": True, "reason": "operator emergency"},
            headers={"Cookie": f"reyai_sid={operator['sid']}", "X-REYAI-CSRF": op_csrf, "Origin": base},
        )
        assert st_op_ks == 200
        assert backend.emergency_stop.is_kill_switch_active is True
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


# ---------------------------------------------------------------------------
# 3. Critical Operations: Challenge Target Binding & Replay Rejection
# ---------------------------------------------------------------------------

def test_critical_operations_require_target_bound_single_use_challenge(tmp_path: Path) -> None:
    backend, server, base = _start_server(tmp_path)
    try:
        owner = _login_owner(base, backend.security_sessions.bootstrap_token)

        def _req(method: str, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            st, res, hdrs = _http_json(f"{base}{path}", method=method, body=body, headers=owner)
            if hdrs.get("X-REYAI-CSRF"):
                owner["X-REYAI-CSRF"] = hdrs["X-REYAI-CSRF"]
            return st, res

        # 1. Raw confirm_user=True / user_approved=True rejected across all critical operations
        for method, path, body in (
            ("POST", "/api/v1/intelligence/mode", {"mode": "HYBRID", "confirm_user": True}),
            ("POST", "/api/v1/cloud/budget", {"daily_limit_usd": 99.0, "confirm_user": True}),
            ("POST", "/api/v1/tasks/resume", {"task_id": "t-1", "confirm_user": True}),
            ("POST", "/api/v1/learn/proposals/lp-1/approve", {"user_approved": True}),
            ("POST", "/api/v1/skills", {"name": "g-skill", "description": "Global skill test description >= 20", "scope": "global", "user_approved": True}),
            ("PUT", "/api/v1/skills/secure-development", {"description": "Tamper", "user_approved": True}),
            ("POST", "/api/v1/skills/secure-development/status", {"status": "inactive", "user_approved": True}),
            ("POST", "/api/v1/settings/providers/key", {"key_name": "openai_api_key", "api_key": "sk-123456"}),
            ("POST", "/api/v1/settings/providers/config", {"provider": "lmstudio", "enabled": False}),
        ):
            st, res = _req(method, path, body)
            assert st == 403 and res["error_code"] == "CHALLENGE_REQUIRED", f"{method} {path} -> {st} {res}"

        # 2. Target binding: challenge for HYBRID rejected on CLOUD_PRIORITY
        st_c, ch = _req("POST", "/api/v1/security/challenge", {"action": "operating_mode_change", "target": "HYBRID"})
        assert st_c == 200
        st_mm, r_mm = _req(
            "POST",
            "/api/v1/intelligence/mode",
            {"mode": "CLOUD_PRIORITY", "challenge_id": ch["challenge_id"], "confirmation_token": ch["confirmation_token"]},
        )
        assert st_mm == 403 and r_mm["error_code"] == "CHALLENGE_REQUIRED"

        # Valid target succeeds once, replay fails
        st_ok, _ = _req(
            "POST",
            "/api/v1/intelligence/mode",
            {"mode": "HYBRID", "challenge_id": ch["challenge_id"], "confirmation_token": ch["confirmation_token"]},
        )
        assert st_ok == 200
        st_rep, r_rep = _req(
            "POST",
            "/api/v1/intelligence/mode",
            {"mode": "HYBRID", "challenge_id": ch["challenge_id"], "confirmation_token": ch["confirmation_token"]},
        )
        assert st_rep == 403 and r_rep["error_code"] == "CHALLENGE_REQUIRED"

        # 3. Cross-session challenge theft blocked
        other_owner = backend.security_sessions.create_session(role="owner", actor="other_owner")
        st_c2, ch2 = _req("POST", "/api/v1/security/challenge", {"action": "cloud_budget_update"})
        assert st_c2 == 200
        st_theft, r_theft, _ = _http_json(
            f"{base}/api/v1/cloud/budget",
            method="POST",
            body={
                "daily_limit_usd": 20.0,
                "challenge_id": ch2["challenge_id"],
                "confirmation_token": ch2["confirmation_token"],
            },
            headers={"Cookie": f"reyai_sid={other_owner['sid']}", "X-REYAI-CSRF": other_owner["csrf_token"], "Origin": base},
        )
        assert st_theft == 403 and r_theft["error_code"] == "CHALLENGE_REQUIRED"
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


# ---------------------------------------------------------------------------
# 4. Three-Agent Permission Boundary & Impersonation Re-Verification
# ---------------------------------------------------------------------------

def test_three_agent_isolation_and_message_assignment_guard(tmp_path: Path) -> None:
    ws = tmp_path / "proj"
    ws.mkdir()
    (ws / "sample.py").write_text("x = 1\n", encoding="utf-8")

    backend, server, _ = _start_server(tmp_path)
    backend.permission_manager.allow_dir(ws)
    try:
        f_tok = backend.agent_registry.issue_caller_token("fatih")
        s_tok = backend.agent_registry.issue_caller_token("smyral")
        p_tok = backend.agent_registry.issue_caller_token("phalyon")

        t = backend.durable_tasks.create_task(description="isolation check")

        # SMYRAL cannot edit files or send task_assignment
        with pytest.raises(AccessDeniedError):
            backend.agent_tools.workspace_edit_file(
                agent_id="smyral",
                workspace_dir=ws,
                relative_path="sample.py",
                target_text="x = 1",
                replacement_text="x = 2",
                caller_token=s_tok,
            )
        with pytest.raises(PrivilegeEscalationError):
            backend.agent_orchestrator.send_message(
                AgentMessage(
                    sender_agent="smyral",
                    receiver_agent="phalyon",
                    task_id=t["task_id"],
                    parent_task_id=None,
                    message_type="task_assignment",
                    objective="unauthorized assignment",
                    context={},
                    input_references=(),
                    output_references=(),
                    status="assigned",
                    timestamp="2026-12-07T00:00:00Z",
                    confidence=0.9,
                    required_permissions=frozenset(),
                ),
                caller_token=s_tok,
            )

        # PHALYON cannot perform web research or send rework_request
        with pytest.raises(AccessDeniedError):
            backend.agent_tools.web_search(
                agent_id="phalyon",
                query="reyai",
                allow_web_research=True,
                caller_token=p_tok,
            )
        with pytest.raises(PrivilegeEscalationError):
            backend.agent_orchestrator.send_message(
                AgentMessage(
                    sender_agent="phalyon",
                    receiver_agent="smyral",
                    task_id=t["task_id"],
                    parent_task_id=None,
                    message_type="rework_request",
                    objective="unauthorized rework",
                    context={},
                    input_references=(),
                    output_references=(),
                    status="assigned",
                    timestamp="2026-12-07T00:00:00Z",
                    confidence=0.9,
                    required_permissions=frozenset(),
                ),
                caller_token=p_tok,
            )

        # FATIH cannot edit files or reset kill switch
        with pytest.raises(AccessDeniedError):
            backend.agent_tools.workspace_edit_file(
                agent_id="fatih",
                workspace_dir=ws,
                relative_path="sample.py",
                target_text="x = 1",
                replacement_text="x = 2",
                caller_token=f_tok,
            )
        backend.emergency_stop.activate_kill_switch(reason="test")
        with pytest.raises(EmergencyStopError):
            backend.emergency_stop.reset_kill_switch(confirm_user=True, actor="fatih")
    finally:
        server.shutdown()
        server.server_close()
        backend.close()

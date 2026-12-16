from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from agent_registry import AgentMessage, PrivilegeEscalationError
from agent_tools import _SafePublicRedirectHandler
from llm_interface import MockLLMClient
from permissions import AccessDeniedError
from privacy_policy import OperatingMode
from reyai_ui_server import ReyaiHTTPServer, ReyaiUIBackend


def _make_backend(tmp_path: Path, *, repo_root: Path | None = None) -> ReyaiUIBackend:
    root = repo_root or (tmp_path / "repo")
    root.mkdir(parents=True, exist_ok=True)
    return ReyaiUIBackend(
        repo_root=root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=Path(__file__).resolve().parent.parent / "skills" / "global",
        project_skills_dir=tmp_path / "proj_skills",
        llm_client=MockLLMClient(default_response="Doğrulanmış yanıt."),
    )


def _req(
    base: str,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(f"{base}{path}", data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _req_with_hdrs(
    base: str,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(f"{base}{path}", data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8")), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8")), dict(exc.headers)


def test_audit_a_kill_switch_all_attack_scenarios(tmp_path: Path) -> None:
    backend = _make_backend(tmp_path)
    ui_dir = Path(__file__).resolve().parent.parent / "ui"
    srv = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=ui_dir)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        # Authenticate owner session via bootstrap login
        st_l, b_l, h_l = _req_with_hdrs(
            base,
            "POST",
            "/api/v1/security/session/login",
            {"token": backend.security_sessions.bootstrap_token},
            {"Origin": base},
        )
        assert st_l == 200
        owner_sid = h_l["Set-Cookie"].split(";", 1)[0]
        owner_csrf = b_l["csrf_token"]

        # Activate kill switch
        st_on, _, h_on = _req_with_hdrs(
            base,
            "POST",
            "/api/v1/security/kill-switch",
            {"enabled": True},
            {"Cookie": owner_sid, "X-REYAI-CSRF": owner_csrf, "Origin": base},
        )
        assert st_on == 200
        owner_csrf = h_on["X-REYAI-CSRF"]
        assert backend.emergency_stop.is_kill_switch_active is True

        # 1 & 2: Unauthenticated + confirm_user: true bypass attempt
        s1, b1 = _req(base, "POST", "/api/v1/security/kill-switch", {"enabled": False, "confirm_user": True}, {"Origin": base})
        assert s1 == 401 and b1["error_code"] == "AUTH_REQUIRED"
        assert backend.emergency_stop.is_kill_switch_active is True

        # 3: Fake/invalid session cookie
        s3, b3 = _req(
            base,
            "POST",
            "/api/v1/security/kill-switch",
            {"enabled": False, "confirm_user": True},
            {"Cookie": "reyai_sid=fake_sid_123", "Origin": base},
        )
        assert s3 == 401 and b3["error_code"] == "AUTH_REQUIRED"

        # 4: Expired session
        exp = backend.security_sessions.create_session(role="owner")
        backend.security_sessions._sessions[exp["sid"]]["expires_at"] = 0.0
        s4, b4 = _req(
            base,
            "POST",
            "/api/v1/security/kill-switch",
            {"enabled": False},
            {"Cookie": f"reyai_sid={exp['sid']}", "X-REYAI-CSRF": exp["csrf_token"], "Origin": base},
        )
        assert s4 == 401 and b4["error_code"] == "AUTH_REQUIRED"

        # 5: Unauthorized role (viewer)
        viewer = backend.security_sessions.create_session(role="viewer", actor="guest")
        s5, b5 = _req(
            base,
            "POST",
            "/api/v1/security/challenge",
            {"action": "kill_switch_disable"},
            {"Cookie": f"reyai_sid={viewer['sid']}", "X-REYAI-CSRF": viewer["csrf_token"], "Origin": base},
        )
        assert s5 == 403 and b5["error_code"] == "FORBIDDEN_ROLE"

        # 6: Missing CSRF
        s6, b6 = _req(
            base,
            "POST",
            "/api/v1/security/challenge",
            {"action": "kill_switch_disable"},
            {"Cookie": owner_sid, "Origin": base},
        )
        assert s6 == 403 and b6["error_code"] == "CSRF_INVALID"

        # 7: Invalid Origin
        s7, b7 = _req(
            base,
            "POST",
            "/api/v1/security/challenge",
            {"action": "kill_switch_disable"},
            {"Cookie": owner_sid, "X-REYAI-CSRF": owner_csrf, "Origin": "http://evil.example"},
        )
        assert s7 == 403 and b7["error_code"] == "CSRF_ORIGIN_BLOCKED"

        # 10: Kill switch active blocks protected tools
        p_tok = backend.agent_registry.issue_caller_token("phalyon")
        with pytest.raises(Exception):
            backend.agent_tools.workspace_list_files(
                agent_id="phalyon",
                workspace_dir=backend.repo_root,
                caller_token=p_tok,
            )

        # Valid challenge + disable + replay rejection
        sc, bc, hc = _req_with_hdrs(
            base,
            "POST",
            "/api/v1/security/challenge",
            {"action": "kill_switch_disable"},
            {"Cookie": owner_sid, "X-REYAI-CSRF": owner_csrf, "Origin": base},
        )
        assert sc == 200
        owner_csrf = hc["X-REYAI-CSRF"]
        s_ok, _, h_ok = _req_with_hdrs(
            base,
            "POST",
            "/api/v1/security/kill-switch",
            {
                "enabled": False,
                "challenge_id": bc["challenge_id"],
                "confirmation_token": bc["confirmation_token"],
            },
            {"Cookie": owner_sid, "X-REYAI-CSRF": owner_csrf, "Origin": base},
        )
        assert s_ok == 200
        owner_csrf = h_ok["X-REYAI-CSRF"]
        assert backend.emergency_stop.is_kill_switch_active is False

        # Replay of consumed challenge must fail
        _, _, h_re = _req_with_hdrs(
            base,
            "POST",
            "/api/v1/security/kill-switch",
            {"enabled": True},
            {"Cookie": owner_sid, "X-REYAI-CSRF": owner_csrf, "Origin": base},
        )
        owner_csrf = h_re["X-REYAI-CSRF"]
        s_rep, b_rep = _req(
            base,
            "POST",
            "/api/v1/security/kill-switch",
            {
                "enabled": False,
                "challenge_id": bc["challenge_id"],
                "confirmation_token": bc["confirmation_token"],
            },
            {"Cookie": owner_sid, "X-REYAI-CSRF": owner_csrf, "Origin": base},
        )
        assert s_rep == 403 and b_rep["error_code"] == "CHALLENGE_REQUIRED"
        assert backend.emergency_stop.is_kill_switch_active is True
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2.0)
        backend.close()


def test_audit_d_phalyon_containment_secret_redaction_and_ssrf_redirect(tmp_path: Path) -> None:
    ws = tmp_path / "proj"
    ws.mkdir()
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("TOP_SECRET_OUTSIDE", encoding="utf-8")
    (ws / "secrets.py").write_text('API_KEY = "sk-live-secret1234567890abcdef"\n', encoding="utf-8")
    (ws / "README.md").write_text("# Güvenli Proje\n", encoding="utf-8")

    backend = _make_backend(tmp_path, repo_root=ws)
    try:
        p_tok = backend.agent_registry.issue_caller_token("phalyon")
        s_tok = backend.agent_registry.issue_caller_token("smyral")

        # Symlink escape check (skip if OS privilege disallows symlink creation)
        sym = ws / "escape_link.txt"
        try:
            os.symlink(outside, sym)
            listed = backend.agent_tools.workspace_list_files(agent_id="phalyon", workspace_dir=ws, caller_token=p_tok)
            assert "escape_link.txt" not in listed["files"]
            docs = backend.agent_tools.inspect_project_docs(
                agent_id="smyral", workspace_dir=ws, query="TOP_SECRET_OUTSIDE", caller_token=s_tok
            )
            assert docs["match_count"] == 0
        except OSError:
            pass

        # Outside workspace access blocked for both PHALYON and SMYRAL
        with pytest.raises(AccessDeniedError):
            backend.agent_tools.workspace_list_files(agent_id="phalyon", workspace_dir=tmp_path, caller_token=p_tok)
        with pytest.raises(AccessDeniedError):
            backend.agent_tools.inspect_project_docs(agent_id="smyral", workspace_dir=tmp_path, query="secret", caller_token=s_tok)

        # Path traversal blocked
        with pytest.raises(AccessDeniedError):
            backend.agent_tools.workspace_read_file(
                agent_id="phalyon", workspace_dir=ws, relative_path="../outside_secret.txt", caller_token=p_tok
            )

        # Secret redaction on workspace_read_file
        read_res = backend.agent_tools.workspace_read_file(
            agent_id="phalyon", workspace_dir=ws, relative_path="secrets.py", caller_token=p_tok
        )
        assert "sk-live-secret1234567890abcdef" not in read_res["content"]

        # SSRF redirect guard rejects loopback redirect
        handler = _SafePublicRedirectHandler()
        req = urllib.request.Request("https://example.org/start")
        with pytest.raises(AccessDeniedError):
            handler.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1:1234/v1/models")
    finally:
        backend.close()


def test_audit_e_cross_agent_permission_isolation_and_spoofing_blocked(tmp_path: Path) -> None:
    ws = tmp_path / "proj"
    ws.mkdir()
    (ws / "a.txt").write_text("hello", encoding="utf-8")

    backend = _make_backend(tmp_path, repo_root=ws)
    try:
        s_tok = backend.agent_registry.issue_caller_token("smyral")
        p_tok = backend.agent_registry.issue_caller_token("phalyon")
        f_tok = backend.agent_registry.issue_caller_token("fatih")

        # 1. Calling tool without caller_token on production ReyaiUIBackend must fail
        with pytest.raises(AccessDeniedError):
            backend.agent_tools.workspace_edit_file(
                agent_id="phalyon",
                workspace_dir=ws,
                relative_path="a.txt",
                target_text="hello",
                replacement_text="pwned",
            )

        # 2. Spoofing agent_id='phalyon' with SMYRAL's token must fail
        with pytest.raises(AccessDeniedError):
            backend.agent_tools.workspace_edit_file(
                agent_id="phalyon",
                workspace_dir=ws,
                relative_path="a.txt",
                target_text="hello",
                replacement_text="pwned",
                caller_token=s_tok,
            )

        # 3. Spoofing agent_id='smyral' with PHALYON's token for web_search must fail
        backend.privacy_policy.set_mode(OperatingMode.HYBRID, confirm_user=True)
        with pytest.raises(AccessDeniedError):
            backend.agent_tools.web_search(
                agent_id="smyral",
                query="test",
                allow_web_research=True,
                caller_token=p_tok,
            )

        # 4. FATİH cannot edit workspace files even with FATİH's valid token
        with pytest.raises(AccessDeniedError):
            backend.agent_tools.workspace_edit_file(
                agent_id="fatih",
                workspace_dir=ws,
                relative_path="a.txt",
                target_text="hello",
                replacement_text="pwned",
                caller_token=f_tok,
            )

        # 5. PHALYON cannot handoff tasks or forge FATİH's handoff
        t = backend.durable_tasks.create_task(description="test handoff")
        with pytest.raises(PrivilegeEscalationError):
            backend.agent_orchestrator.handoff(
                task_id=t["task_id"],
                from_agent="phalyon",
                to_agent="smyral",
                requested_permissions=frozenset({"repo:read"}),
                file_scope=(),
                message="hijack",
                caller_token=p_tok,
            )
        with pytest.raises(PrivilegeEscalationError):
            backend.agent_orchestrator.handoff(
                task_id=t["task_id"],
                from_agent="fatih",
                to_agent="smyral",
                requested_permissions=frozenset({"repo:read"}),
                file_scope=(),
                message="forged",
                caller_token=p_tok,
            )

        # 6. AgentMessage permission tampering blocked
        with pytest.raises(PrivilegeEscalationError):
            backend.agent_orchestrator.send_message(
                AgentMessage(
                    sender_agent="smyral",
                    receiver_agent="phalyon",
                    task_id=t["task_id"],
                    parent_task_id=t["task_id"],
                    message_type="task_assignment",
                    objective="escalate",
                    context={},
                    input_references=(),
                    output_references=(),
                    status="assigned",
                    timestamp="2026-12-07T00:00:00Z",
                    confidence=0.9,
                    required_permissions=frozenset({"workspace:write"}),
                ),
                caller_token=s_tok,
            )
    finally:
        backend.close()


def test_audit_b_fatih_rejects_fake_completion_when_tests_fail(tmp_path: Path) -> None:
    ws = tmp_path / "proj"
    ws.mkdir()
    (ws / "calc.py").write_text("def add(a: int, b: int) -> int:\n    return a - b\n", encoding="utf-8")
    (ws / "test_calc.py").write_text("from calc import add\n\ndef test_add() -> None:\n    assert add(2, 3) == 5\n", encoding="utf-8")

    backend = _make_backend(tmp_path, repo_root=ws)
    try:
        # Even though MockLLMClient claims success text, run_tests fails -> FATİH must reject & mark task FAILED
        with pytest.raises(RuntimeError, match="FATİH doğrulaması başarısız"):
            backend.three_agent_coordinator.execute(
                "calc.py testlerini DÜZELT ve çalıştır",
                target_agent="auto",
                workspace_dir=ws,
                run_tests=True,
                test_target="test_calc.py",
            )
        tasks = backend.durable_tasks.list_tasks(limit=10)
        assert any(t["state"] == "FAILED" for t in tasks)
    finally:
        backend.close()

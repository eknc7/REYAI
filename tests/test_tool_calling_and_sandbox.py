"""Unit & HTTP API tests for Item 3: Windows Job Object OS Sandbox & Structured Tool-Calling."""

from __future__ import annotations

import base64
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from agent_registry import AgentRegistry
from agent_tools import AgentToolExecutor
from emergency_stop import EmergencyStopController
from llm_interface import MockLLMClient
from privacy_policy import OperatingMode, PrivacyPolicyEngine
from reyai_ui_server import EndpointRateLimiter, ReyaiHTTPServer, ReyaiUIBackend
from windows_sandbox import (
    SandboxLimits,
    probe_os_sandbox_capabilities,
    run_in_os_sandbox,
    sanitize_subprocess_env,
)


class _StubHW:
    def collect_raw_metrics(self, *, disk_path: str | Path) -> dict[str, Any]:
        return {
            "cpu_percent": 15.0,
            "ram_used_percent": 35.0,
            "ram_total_mb": 32768.0,
            "ram_available_mb": 20480.0,
            "disk_free_percent": 65.0,
            "disk_free_gb": 180.0,
            "gpu_name": "NVIDIA GeForce RTX 4060",
            "gpu_vram_used_mb": 400.0,
            "gpu_vram_total_mb": 8192.0,
            "lm_studio_process_detected": True,
            "loaded_models": ("qwen/qwen3.5-4b",),
            "model_load_status": "hazır",
        }


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip() else {}), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            parsed = {"raw": raw}
        return exc.code, parsed, dict(exc.headers)


def _http_sse(
    url: str,
    *,
    body: dict[str, Any],
    headers: dict[str, str],
) -> tuple[int, list[dict[str, Any]], dict[str, str]]:
    hdrs = dict(headers)
    hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), headers=hdrs, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        events: list[dict[str, Any]] = []
        for line in raw.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload:
                    events.append(json.loads(payload))
        return resp.status, events, dict(resp.headers)


def test_windows_job_object_sandbox_enforces_timeout_env_scrubbing_and_limits(tmp_path: Path) -> None:
    caps = probe_os_sandbox_capabilities()
    if os.name == "nt":
        assert caps["sandbox_mode"] == "windows_job_object"
        assert caps["job_object_available"] is True
        assert caps["kill_on_close"] is True
    else:
        assert caps["sandbox_mode"] == "posix_process_group"

    # 1. Fail-closed invalid command checks
    with pytest.raises(ValueError):
        run_in_os_sandbox([])
    with pytest.raises(ValueError, match="NUL"):
        run_in_os_sandbox([sys.executable, "bad\x00arg"])

    # 2. Secret environment scrubbing strips API keys & tokens while keeping safe vars
    scrubbed = sanitize_subprocess_env(
        {
            "PATH": os.environ.get("PATH", ""),
            "OPENAI_API_KEY": "sk-proj-secret1234567890",
            "ANTHROPIC_API_KEY": "sk-ant-secret",
            "MY_CUSTOM_TOKEN": "tok-xyz",
            "SAFE_MARKER": "hello",
        }
    )
    assert "OPENAI_API_KEY" not in scrubbed
    assert "ANTHROPIC_API_KEY" not in scrubbed
    assert "MY_CUSTOM_TOKEN" not in scrubbed
    assert scrubbed["SAFE_MARKER"] == "hello"

    # 3. Live sandboxed subprocess verifies secret scrubbing & OS Job Object enforcement
    res_ok = run_in_os_sandbox(
        [
            sys.executable,
            "-c",
            "import os; print('SANDBOX_OK', os.environ.get('OPENAI_API_KEY', 'SCRUBBED'))",
        ],
        cwd=tmp_path,
        env={**os.environ, "OPENAI_API_KEY": "sk-should-not-leak"},
        limits=SandboxLimits(timeout_sec=10.0, max_memory_mb=512, max_active_processes=8),
    )
    assert res_ok.returncode == 0
    assert res_ok.timed_out is False
    assert "SANDBOX_OK SCRUBBED" in res_ok.stdout
    assert res_ok.job_enforced is True
    if os.name == "nt":
        assert res_ok.sandbox_mode == "windows_job_object"

    # 4. Timeout terminates child cleanly via TerminateJobObject / killpg
    res_to = run_in_os_sandbox(
        [sys.executable, "-c", "import time; time.sleep(15)"],
        cwd=tmp_path,
        limits=SandboxLimits(timeout_sec=0.6, max_memory_mb=512, max_active_processes=8),
    )
    assert res_to.timed_out is True
    assert res_to.duration_ms < 5000.0


def test_agent_tools_run_workspace_tests_uses_os_sandbox(tmp_path: Path) -> None:
    ws = tmp_path / "mini_ws"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "test_sample.py").write_text("def test_add():\n    assert 2 + 2 == 4\n", encoding="utf-8")

    es = EmergencyStopController(state_path=tmp_path / "es.json")
    pp = PrivacyPolicyEngine(OperatingMode.LOCAL, emergency_stop=es)
    reg = AgentRegistry()
    tools = AgentToolExecutor(
        agent_registry=reg,
        emergency_stop=es,
        privacy_policy=pp,
    )
    res = tools.run_workspace_tests(
        agent_id="phalyon",
        workspace_dir=ws,
        test_target="test_sample.py",
        timeout_sec=20,
    )
    assert res["passed"] is True
    assert res["passed_count"] == 1
    assert res["job_enforced"] is True
    if os.name == "nt":
        assert res["sandbox_mode"] == "windows_job_object"
    audit = tools.get_audit_log(limit=5)
    assert audit and "sandbox=" in audit[-1]["detail"]


def test_chat_structured_tool_calling_math_rag_owner_isolation_and_fail_closed_denial(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    es = EmergencyStopController(state_path=tmp_path / "state" / "emergency_stop.json")

    mock_llm = MockLLMClient(
        model="qwen/qwen3.5-4b",
        default_response="Hesaplanan toplam 14880 TL olup belgede cezai şart 50000 TL olarak geçmektedir [1].",
        tool_calls_sequence=[
            # Round 1: valid math + unauthorized mutating tool + spoofed owner_id attempt
            [
                {"id": "call_math", "function": {"name": "safe_math_eval", "arguments": json.dumps({"expression": "12400 * 1.20"})}},
                {"id": "call_evil", "function": {"name": "delete_all_files", "arguments": json.dumps({"path": "C:\\"})}},
                {"id": "call_spoof", "function": {"name": "search_my_documents", "arguments": json.dumps({"query": "gizli", "owner_id": "owner_b"})}},
            ],
            # Round 2: legitimate owner-bound RAG document search
            [
                {"id": "call_rag", "function": {"name": "search_my_documents", "arguments": json.dumps({"query": "cezai şart", "top_k": 2})}},
            ],
        ],
    )
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        pc_health_provider=_StubHW(),
        llm_client=mock_llm,
        emergency_stop=es,
        rate_limiter=EndpointRateLimiter({"login": (50, 60.0), "challenge": (100, 60.0), "mutation": (500, 60.0)}),
    )
    server = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=repo_root / "ui")
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        sess_a = backend.security_sessions.create_session(role="owner", actor="owner_a")
        sess_b = backend.security_sessions.create_session(role="owner", actor="owner_b")
        hdr_a = {"Cookie": f"reyai_sid={sess_a['sid']}", "X-REYAI-CSRF": sess_a["csrf_token"], "Origin": base}
        hdr_b = {"Cookie": f"reyai_sid={sess_b['sid']}", "X-REYAI-CSRF": sess_b["csrf_token"], "Origin": base}

        def _req(hdr: dict[str, str], method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
            st, data, h = _http_json(f"{base}{path}", method=method, body=body, headers=hdr)
            if h.get("X-REYAI-CSRF"):
                hdr["X-REYAI-CSRF"] = h["X-REYAI-CSRF"]
            return st, data

        # Upload distinct docs for owner_a and owner_b
        st_a, _ = _req(
            hdr_a,
            "POST",
            "/api/v1/knowledge/documents/upload",
            {
                "filename": "kira_a.txt",
                "content_base64": base64.b64encode("Sözleşmede cezai şart 50000 TL olarak belirlenmiştir.".encode("utf-8")).decode("ascii"),
                "scope": "personal",
            },
        )
        assert st_a == 201
        st_b, _ = _req(
            hdr_b,
            "POST",
            "/api/v1/knowledge/documents/upload",
            {
                "filename": "gizli_b.txt",
                "content_base64": base64.b64encode("Owner B gizli cezai şart 999999 TL.".encode("utf-8")).decode("ascii"),
                "scope": "personal",
            },
        )
        assert st_b == 201

        # Trigger structured tool-calling chat as owner_a
        st_chat, ch = _req(
            hdr_a,
            "POST",
            "/api/v1/chat",
            {"message": "12400 TL + %20 KDV kaç TL eder ve belgemde cezai şart nedir?"},
        )
        assert st_chat == 200
        assert "14880" in ch["reply"]
        tcs = ch.get("tool_calls") or []
        assert len(tcs) == 4
        by_id = {t["call_id"]: t for t in tcs}

        # Math succeeded deterministically
        assert by_id["call_math"]["status"] == "ok"
        assert "14880" in by_id["call_math"]["summary"]

        # Unauthorized mutating tool denied fail-closed
        assert by_id["call_evil"]["status"] == "denied"
        assert by_id["call_evil"]["risk_tier"] == "BLOCKED"

        # Spoofed owner_id inside tool arguments denied fail-closed
        assert by_id["call_spoof"]["status"] == "denied"

        # Legitimate RAG tool search found ONLY owner_a's document & merged citation
        assert by_id["call_rag"]["status"] == "ok"
        cites = ch.get("citations") or []
        assert any(c["filename"] == "kira_a.txt" for c in cites)
        assert all(c["filename"] != "gizli_b.txt" for c in cites)

        # Verify model received tool messages in final round and NO owner_b data leaked
        tool_msgs = [m for m in mock_llm.last_messages_passed if m.get("role") == "tool"]
        assert any("14880" in str(m.get("content", "")) for m in tool_msgs)
        assert all("999999" not in str(m.get("content", "")) for m in tool_msgs)

        # /api/v1/tools/status exposes core + PC chat_tools, os_sandbox, and audit records
        st_ts, ts = _req(hdr_a, "GET", "/api/v1/tools/status")
        assert st_ts == 200
        assert len(ts.get("chat_tools") or []) >= 11
        assert "os_sandbox" in ts
        if os.name == "nt":
            assert ts["os_sandbox"]["job_object_available"] is True
        audit_tools = [a["tool_id"] for a in (ts.get("tool_audit_log") or [])]
        assert "chat_tool:safe_math_eval" in audit_tools
        assert "chat_tool:delete_all_files" in audit_tools
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_chat_stream_sse_emits_live_tool_call_events_and_ui_badges(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    es = EmergencyStopController(state_path=tmp_path / "state" / "emergency_stop.json")

    mock_llm = MockLLMClient(
        model="qwen/qwen3.5-4b",
        default_response="25 çarpı 4 eşittir 100.",
        tool_calls_sequence=[
            [{"id": "call_s1", "function": {"name": "safe_math_eval", "arguments": json.dumps({"expression": "25 * 4"})}}],
        ],
    )
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        pc_health_provider=_StubHW(),
        llm_client=mock_llm,
        emergency_stop=es,
        rate_limiter=EndpointRateLimiter({"login": (50, 60.0), "challenge": (100, 60.0), "mutation": (500, 60.0)}),
    )
    server = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=repo_root / "ui")
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        sess = backend.security_sessions.create_session(role="owner", actor="stream_owner")
        hdr = {"Cookie": f"reyai_sid={sess['sid']}", "X-REYAI-CSRF": sess["csrf_token"], "Origin": base}

        st, events, _ = _http_sse(
            f"{base}/api/v1/chat/stream",
            body={"message": "25 * 4 kaç eder?"},
            headers=hdr,
        )
        assert st == 200
        tool_evs = [e for e in events if e.get("type") == "tool_call"]
        delta_evs = [e for e in events if e.get("type") == "delta"]
        done_evs = [e for e in events if e.get("type") == "done"]

        assert len(tool_evs) == 1
        assert tool_evs[0]["tool"]["name"] == "safe_math_eval"
        assert tool_evs[0]["tool"]["status"] == "ok"
        assert "100" in tool_evs[0]["tool"]["summary"]
        assert "100" in "".join(e["text"] for e in delta_evs)
        assert done_evs and len(done_evs[-1].get("tool_calls") or []) == 1

        # UI contract checks
        app_js = (repo_root / "ui" / "app.js").read_text(encoding="utf-8")
        sw_js = (repo_root / "ui" / "sw.js").read_text(encoding="utf-8")
        for expected in ('ev.type === "tool_call"', "badge-tool", "badge-tool-denied", "Araç:"):
            assert expected in app_js
        assert "reyai-desktop-v20" in sw_js
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_pc_use_readonly_auto_mutating_approval_gate_and_windows_sandbox(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    user_work_dir = tmp_path / "pc_workspace"
    user_work_dir.mkdir(parents=True, exist_ok=True)
    sample_file = user_work_dir / "notlar.txt"
    sample_file.write_text("Proje bütçesi 45000 TL.\n", encoding="utf-8")
    env_secret = user_work_dir / ".env"
    env_secret.write_text("SECRET_KEY=super-secret-value\n", encoding="utf-8")
    target_write_file = user_work_dir / "cikti.txt"

    es = EmergencyStopController(state_path=tmp_path / "state" / "emergency_stop.json")
    mock_llm = MockLLMClient(
        model="qwen/qwen3.5-4b",
        default_response="Okuma işlemleri tamamlandı; dosya yazma ve sandbox betiği için onay kartları oluşturuldu.",
        tool_calls_sequence=[
            # Call 1: R0/R1 auto-read + forbidden .env path attempt
            [
                {"id": "pc_ls", "function": {"name": "pc_list_files", "arguments": json.dumps({"path": str(user_work_dir)})}},
                {"id": "pc_rd", "function": {"name": "pc_read_file", "arguments": json.dumps({"path": str(sample_file)})}},
                {"id": "pc_sys", "function": {"name": "pc_system_info", "arguments": json.dumps({"top_n": 3})}},
                {"id": "pc_env", "function": {"name": "pc_read_file", "arguments": json.dumps({"path": str(env_secret)})}},
            ],
        ],
    )
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        pc_health_provider=_StubHW(),
        llm_client=mock_llm,
        emergency_stop=es,
        rate_limiter=EndpointRateLimiter({"login": (50, 60.0), "challenge": (100, 60.0), "mutation": (500, 60.0)}),
    )
    backend.permission_manager.allow_dir(user_work_dir)
    server = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=repo_root / "ui")
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        sess_a = backend.security_sessions.create_session(role="owner", actor="pc_owner_a")
        sess_b = backend.security_sessions.create_session(role="owner", actor="pc_owner_b")
        hdr_a = {"Cookie": f"reyai_sid={sess_a['sid']}", "X-REYAI-CSRF": sess_a["csrf_token"], "Origin": base}
        hdr_b = {"Cookie": f"reyai_sid={sess_b['sid']}", "X-REYAI-CSRF": sess_b["csrf_token"], "Origin": base}

        def _req(hdr: dict[str, str], method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
            st, data, h = _http_json(f"{base}{path}", method=method, body=body, headers=hdr)
            if h.get("X-REYAI-CSRF"):
                hdr["X-REYAI-CSRF"] = h["X-REYAI-CSRF"]
            return st, data

        # 1. R0/R1 read-only tools execute automatically; .env is denied fail-closed
        st1, ch1 = _req(hdr_a, "POST", "/api/v1/chat", {"message": "Dosyalarımı ve sistem kaynaklarını kontrol et."})
        assert st1 == 200
        by_id1 = {t["call_id"]: t for t in (ch1.get("tool_calls") or [])}
        assert by_id1["pc_ls"]["status"] == "ok"
        assert by_id1["pc_rd"]["status"] == "ok"
        assert by_id1["pc_sys"]["status"] == "ok"
        assert by_id1["pc_env"]["status"] == "denied"
        assert by_id1["pc_env"]["risk_tier"] == "BLOCKED"
        assert ch1.get("pending_approvals") == []

        # 2. R2/R3 mutating tools in SSE stream: C:\Windows blocked fail-closed; safe ones emit approval_required cards WITHOUT executing!
        mock_llm._tool_calls_queue.append(
            [
                {"id": "pc_win", "function": {"name": "pc_write_file", "arguments": json.dumps({"path": r"C:\Windows\System32\evil.txt", "content": "x"})}},
                {"id": "pc_wr", "function": {"name": "pc_write_file", "arguments": json.dumps({"path": str(target_write_file), "content": "Onaylı içerik 2026"})}},
                {"id": "pc_sb", "function": {"name": "pc_run_sandbox_script", "arguments": json.dumps({"language": "python", "code": "print('PC_SANDBOX_OK', 6 * 7)", "cwd": str(user_work_dir)})}},
                {"id": "pc_app", "function": {"name": "pc_launch_app", "arguments": json.dumps({"app": "notepad", "target_path": str(sample_file)})}},
            ]
        )
        st2, evs2, h2 = _http_sse(
            f"{base}/api/v1/chat/stream",
            body={"message": "Dosya yaz, sandbox betiği çalıştır ve not defterini aç."},
            headers=hdr_a,
        )
        if h2.get("X-REYAI-CSRF"):
            hdr_a["X-REYAI-CSRF"] = h2["X-REYAI-CSRF"]
        assert st2 == 200
        assert not target_write_file.exists(), "File must NOT be created before explicit user approval!"

        approval_evs = [e["approval"] for e in evs2 if e.get("type") == "approval_required" and e.get("approval")]
        assert len(approval_evs) == 3  # C:\Windows was denied fail-closed and did NOT create an approval card
        by_tool = {a["tool_name"]: a for a in approval_evs}
        assert set(by_tool.keys()) == {"pc_write_file", "pc_run_sandbox_script", "pc_launch_app"}

        # 3. Cross-owner approval attempt MUST be forbidden (403)
        wr_id = by_tool["pc_write_file"]["approval_id"]
        st_x, _ = _req(hdr_b, "POST", f"/api/v1/chat/pc-approvals/{wr_id}/approve", {})
        assert st_x == 403
        assert not target_write_file.exists()

        # 4. Owner approves pc_write_file -> file is created; replay MUST fail!
        st_ap_wr, r_ap_wr = _req(hdr_a, "POST", f"/api/v1/chat/pc-approvals/{wr_id}/approve", {})
        assert st_ap_wr == 200 and r_ap_wr["ok"] is True
        assert target_write_file.read_text(encoding="utf-8") == "Onaylı içerik 2026"
        st_replay, _ = _req(hdr_a, "POST", f"/api/v1/chat/pc-approvals/{wr_id}/approve", {})
        assert st_replay == 400

        # 5. Owner approves pc_run_sandbox_script -> executes inside Windows Job Object Sandbox!
        sb_id = by_tool["pc_run_sandbox_script"]["approval_id"]
        st_ap_sb, r_ap_sb = _req(hdr_a, "POST", f"/api/v1/chat/pc-approvals/{sb_id}/approve", {})
        assert st_ap_sb == 200 and r_ap_sb["ok"] is True
        assert "PC_SANDBOX_OK 42" in (r_ap_sb["result"].get("stdout") or "")
        assert r_ap_sb["result"]["job_enforced"] is True
        if os.name == "nt":
            assert r_ap_sb["result"]["sandbox_mode"] == "windows_job_object"

        # 6. Owner rejects pc_launch_app -> marked rejected & cannot later approve
        app_id = by_tool["pc_launch_app"]["approval_id"]
        st_rej, r_rej = _req(hdr_a, "POST", f"/api/v1/chat/pc-approvals/{app_id}/reject", {"reason": "İstemiyorum"})
        assert st_rej == 200 and r_rej["approval"]["status"] == "rejected"
        assert _req(hdr_a, "POST", f"/api/v1/chat/pc-approvals/{app_id}/approve", {})[0] == 400

        # 7. PC Control mode switching: read_only blocks R2/R3, off blocks all PC tools
        st_ro, r_ro = _req(hdr_a, "POST", "/api/v1/security/pc-control", {"mode": "read_only"})
        assert st_ro == 200 and r_ro["effective_mode"] == "read_only"
        mock_llm._tool_calls_queue.append(
            [{"id": "pc_wr_ro", "function": {"name": "pc_write_file", "arguments": json.dumps({"path": str(user_work_dir / "ro.txt"), "content": "nope"})}}]
        )
        st_ch_ro, ch_ro = _req(hdr_a, "POST", "/api/v1/chat", {"message": "Dosya yaz"})
        assert st_ch_ro == 200
        assert ch_ro["tool_calls"][0]["status"] == "denied"
        assert not (user_work_dir / "ro.txt").exists()

        st_off, r_off = _req(hdr_a, "POST", "/api/v1/security/pc-control", {"mode": "off"})
        assert st_off == 200 and r_off["effective_mode"] == "off"
        mock_llm._tool_calls_queue.append(
            [{"id": "pc_ls_off", "function": {"name": "pc_list_files", "arguments": json.dumps({"path": str(user_work_dir)})}}]
        )
        st_ch_off, ch_off = _req(hdr_a, "POST", "/api/v1/chat", {"message": "Dosyaları listele"})
        assert st_ch_off == 200
        assert ch_off["tool_calls"][0]["status"] == "denied"

        # 8. UI contract checks for approval cards and PC Control setting
        app_js = (repo_root / "ui" / "app.js").read_text(encoding="utf-8")
        styles_css = (repo_root / "ui" / "styles.css").read_text(encoding="utf-8")
        for expected in (
            "İzin Ver (Onayla)",
            "Reddet",
            "approval_required",
            "/api/v1/chat/pc-approvals/",
            "Bilgisayar Kullanım İzni (PC Control)",
            "/api/v1/security/pc-control",
            "pc-control-mode",
        ):
            assert expected in app_js
        assert ".pc-approval-card" in styles_css
        assert ".pc-control-fieldset" in styles_css
    finally:
        server.shutdown()
        server.server_close()
        backend.close()

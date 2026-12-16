from __future__ import annotations

import base64
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from data_governance import SensitivityLevel, TrustLevel
from llm_interface import MockLLMClient
from reyai_ui_server import EndpointRateLimiter, ReyaiHTTPServer, ReyaiUIBackend


class _StubHW:
    def collect_raw_metrics(self, *, disk_path: str | Path) -> dict[str, Any]:
        return {
            "cpu_percent": 14.0,
            "ram_used_percent": 32.0,
            "ram_available_mb": 16384.0,
            "disk_free_percent": 60.0,
            "disk_free_gb": 250.0,
            "gpu_name": "RTX 4060 8GB",
            "gpu_vram_used_mb": 2600.0,
            "gpu_vram_total_mb": 8188.0,
            "lm_studio_process_detected": True,
            "loaded_models": ("qwen/qwen3.5-4b",),
            "model_load_status": "yüklü",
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
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8")), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8")), dict(exc.headers)


def _start_server(tmp_path: Path, llm: MockLLMClient | None = None) -> tuple[ReyaiUIBackend, ReyaiHTTPServer, str, MockLLMClient]:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    mock_llm = llm or MockLLMClient(default_response="Kanıtlı yanıt [1].")
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        pc_health_provider=_StubHW(),
        llm_client=mock_llm,
        rate_limiter=EndpointRateLimiter({"login": (50, 60.0), "challenge": (100, 60.0), "mutation": (500, 60.0)}),
    )
    server = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=repo_root / "ui")
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    return backend, server, f"http://127.0.0.1:{server.server_address[1]}", mock_llm


def test_owner_id_isolation_on_memory_tasks_and_agents_status(tmp_path: Path) -> None:
    backend, server, base, _ = _start_server(tmp_path)
    try:
        sess_a = backend.security_sessions.create_session(role="owner", actor="user_a")
        sess_b = backend.security_sessions.create_session(role="owner", actor="user_b")
        hdr_a = {"Cookie": f"reyai_sid={sess_a['sid']}", "X-REYAI-CSRF": sess_a["csrf_token"], "Origin": base}
        hdr_b = {"Cookie": f"reyai_sid={sess_b['sid']}", "X-REYAI-CSRF": sess_b["csrf_token"], "Origin": base}

        def _req(hdr: dict[str, str], method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
            st, data, h = _http_json(f"{base}{path}", method=method, body=body, headers=hdr)
            if h.get("X-REYAI-CSRF"):
                hdr["X-REYAI-CSRF"] = h["X-REYAI-CSRF"]
            return st, data

        # Populate governed memory record, three-agent workflow (durable_tasks, handoffs, messages, outcomes, history) and event for user_a
        backend.governed_memory.add(
            namespace="knowledge",
            title="User A gizli not",
            content="Sadece user_a görmeli: gizli-proje-42",
            source="test",
            trust_level=TrustLevel.USER_STATED,
            sensitivity=SensitivityLevel.CONFIDENTIAL,
            owner="user_a",
        )
        backend.event_logger.log_event(
            task_id="task-ua-custom",
            agent_name="smyral",
            model_name="mock",
            execution_time=0.1,
            status="ok",
            owner_id="user_a",
        )
        st_ex, _ = _req(hdr_a, "POST", "/api/v1/agents/three/execute", {"goal": "Araştır ve test yaz", "target_agent": "auto", "parallel": False})
        assert st_ex == 200

        # User A sees their own data
        st_am, am = _req(hdr_a, "GET", "/api/v1/memory")
        assert st_am == 200 and len(am["records"]) >= 1
        st_at, at = _req(hdr_a, "GET", "/api/v1/tasks")
        assert st_at == 200 and len(at["durable_tasks"]) >= 1 and len(at["handoffs"]) >= 1 and len(at["outcomes"]) >= 1 and len(at["history"]) >= 1
        st_aa, aa = _req(hdr_a, "GET", "/api/v1/agents/status")
        assert st_aa == 200 and len(aa["durable_tasks"]) >= 1 and len(aa["handoffs"]) >= 1 and len(aa["messages"]) >= 1

        # User B MUST see zero items across all 7 lists
        st_bm, bm = _req(hdr_b, "GET", "/api/v1/memory")
        assert st_bm == 200
        assert bm["records"] == []
        assert bm["layered_count"] == 0

        st_bt, bt = _req(hdr_b, "GET", "/api/v1/tasks")
        assert st_bt == 200
        assert bt["plans"] == []
        assert bt["durable_tasks"] == []
        assert bt["history"] == []
        assert bt["events"] == []
        assert bt["outcomes"] == []
        assert bt["handoffs"] == []

        st_ba, ba = _req(hdr_b, "GET", "/api/v1/agents/status")
        assert st_ba == 200
        assert ba["durable_tasks"] == []
        assert ba["handoffs"] == []
        assert ba["messages"] == []
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_knowledge_ask_routes_through_model_gateway(tmp_path: Path) -> None:
    backend, server, base, _ = _start_server(tmp_path)
    try:
        sess = backend.security_sessions.create_session(role="owner", actor="rag_user")
        hdr = {"Cookie": f"reyai_sid={sess['sid']}", "X-REYAI-CSRF": sess["csrf_token"], "Origin": base}

        def _req(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
            st, data, h = _http_json(f"{base}{path}", method=method, body=body, headers=hdr)
            if h.get("X-REYAI-CSRF"):
                hdr["X-REYAI-CSRF"] = h["X-REYAI-CSRF"]
            return st, data

        doc_b64 = base64.b64encode("Proje teslim tarihi 15 Ocak 2027 olarak belirlendi ve KDV orani %20.".encode("utf-8")).decode("ascii")
        st_up, _ = _req("POST", "/api/v1/knowledge/documents/upload", {"filename": "sozlesme.txt", "content_base64": doc_b64, "scope": "personal"})
        assert st_up == 201

        gw_calls: list[Any] = []
        orig_generate = backend.model_gateway.generate

        def _spy_generate(req: Any, **kwargs: Any) -> Any:
            gw_calls.append(req)
            return orig_generate(req, **kwargs)

        backend.model_gateway.generate = _spy_generate  # type: ignore[method-assign]

        st_ask, res_ask = _req("POST", "/api/v1/knowledge/ask", {"query": "Proje teslim tarihi ve KDV orani nedir?"})
        assert st_ask == 200
        assert res_ask["sufficient_evidence"] is True
        assert res_ask["used_llm"] is True
        assert res_ask["provider"] == "lmstudio"
        assert len(gw_calls) == 1
        assert gw_calls[0].task_id == "kb_ask:rag_user"
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_chat_multi_turn_history_passed_to_model_and_rejects_secrets(tmp_path: Path) -> None:
    backend, server, base, mock_llm = _start_server(tmp_path)
    try:
        sess = backend.security_sessions.create_session(role="owner", actor="chat_user")
        hdr = {"Cookie": f"reyai_sid={sess['sid']}", "X-REYAI-CSRF": sess["csrf_token"], "Origin": base}

        def _req(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
            st, data, h = _http_json(f"{base}{path}", method=method, body=body, headers=hdr)
            if h.get("X-REYAI-CSRF"):
                hdr["X-REYAI-CSRF"] = h["X-REYAI-CSRF"]
            return st, data

        st_ch, ch = _req(
            "POST",
            "/api/v1/chat",
            {
                "message": "Az önce söylediğim proje adı neydi?",
                "history": [
                    {"role": "user", "content": "Proje kod adımız Anadolu-9."},
                    {"role": "assistant", "content": "Anlaşıldı, proje kod adı Anadolu-9."},
                ],
            },
        )
        assert st_ch == 200
        assert ch["history_turns_used"] == 2
        assert len(mock_llm.calls) >= 1
        last_prompt = mock_llm.calls[-1].prompt
        assert "Anadolu-9" in last_prompt
        assert "Az önce söylediğim proje adı neydi?" in last_prompt

        # Secrets inside history MUST be blocked (403)
        st_sec, _ = _req(
            "POST",
            "/api/v1/chat",
            {
                "message": "Devam et",
                "history": [{"role": "user", "content": "API key: sk-proj-1234567890abcdefghijklmnop"}],
            },
        )
        assert st_sec == 403
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_localhost_auto_session_csrf_and_simplified_ui(tmp_path: Path) -> None:
    backend, server, base, _ = _start_server(tmp_path)
    try:
        # Cross-origin auto-session MUST be blocked (403)
        st_evil, d_evil, _ = _http_json(
            f"{base}/api/v1/security/session/local-auto",
            method="POST",
            body={},
            headers={"Origin": "https://evil.example"},
        )
        assert st_evil == 403 and d_evil["error_code"] == "CSRF_ORIGIN_BLOCKED"

        # Missing Origin MUST be blocked (403)
        st_no_orig, d_no_orig, _ = _http_json(
            f"{base}/api/v1/security/session/local-auto",
            method="POST",
            body={},
        )
        assert st_no_orig == 403 and d_no_orig["error_code"] == "ORIGIN_REQUIRED"

        # Valid same-origin localhost auto-session succeeds with HttpOnly SameSite=Strict cookie + CSRF
        st_ok, d_ok, h_ok = _http_json(
            f"{base}/api/v1/security/session/local-auto",
            method="POST",
            body={},
            headers={"Origin": base},
        )
        assert st_ok == 200
        assert d_ok["authenticated"] is True
        assert d_ok["role"] == "owner"
        assert d_ok["csrf_token"]
        set_cookie = h_ok.get("Set-Cookie", "")
        assert "reyai_sid=" in set_cookie
        assert "HttpOnly" in set_cookie
        assert "SameSite=Strict" in set_cookie
        assert h_ok.get("X-Content-Type-Options") == "nosniff"
        assert h_ok.get("X-Frame-Options") == "DENY"

        # Issued session works for authenticated chat with CSRF
        sid_cookie = set_cookie.split(";", 1)[0]
        st_chat, d_chat, _ = _http_json(
            f"{base}/api/v1/chat",
            method="POST",
            body={"message": "Merhaba"},
            headers={"Cookie": sid_cookie, "Origin": base, "X-REYAI-CSRF": d_ok["csrf_token"]},
        )
        assert st_chat == 200 and d_chat["llm_connected"] is True

        # Simplified UI checks: 4 screens, multi-turn history, SSE streaming, no dead jargon, no innerHTML
        ui_js = (Path(__file__).resolve().parent.parent / "ui" / "app.js").read_text(encoding="utf-8")
        for expected in (
            "Sohbet",
            "Belgelerim (RAG)",
            "Becerilerim",
            "Ayarlar & Gizlilik",
            "local-auto",
            "history",
            "/api/v1/chat/stream",
            "getReader",
            "TextDecoder",
            "Düşünüyor...",
        ):
            assert expected in ui_js
        for forbidden in ("ModelFoundry", "Bulut GPU", "Computer Use", "Bootstrap Token", "mobile-bridge", ".innerHTML"):
            assert forbidden not in ui_js
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


class _FakeReasoningStreamClient(MockLLMClient):
    """Test client simulating qwen3.5-4b reasoning_content + split <think>...</think> SSE chunks."""

    def __init__(self) -> None:
        super().__init__(model="qwen/qwen3.5-4b", default_response="fallback")
        self.stream_prompts: list[str] = []

    def iter_generate_stream(
        self,
        prompt: str,
        system_prompt: str = "",
        *,
        cancel_event: Any = None,
        model_override: str | None = None,
        max_tokens_override: int | None = None,
    ):
        self.stream_prompts.append(prompt)
        yield {"type": "reasoning", "text": "GIZLI_REASONING_FIELD_999"}
        yield {"type": "content", "text": "<thi"}
        yield {"type": "content", "text": "nk>GIZLI_INLINE_THINK_888</th"}
        yield {"type": "content", "text": "ink>Merhaba "}
        yield {"type": "content", "text": "dünya!"}
        yield {"type": "done", "model": model_override or self._model, "usage": {"total_tokens": 18}}


def test_chat_stream_sse_filters_think_and_enforces_security(tmp_path: Path) -> None:
    fake_llm = _FakeReasoningStreamClient()
    backend, server, base, _ = _start_server(tmp_path, llm=fake_llm)
    try:
        # 1. Anonymous request -> 401
        st_anon, d_anon, _ = _http_json(
            f"{base}/api/v1/chat/stream",
            method="POST",
            body={"message": "Merhaba"},
            headers={"Origin": base},
        )
        assert st_anon == 401 and d_anon["error_code"] == "AUTH_REQUIRED"

        # Create authenticated session
        sess = backend.security_sessions.create_session(role="owner", actor="stream_user")
        cookie = f"reyai_sid={sess['sid']}"

        # 2. Wrong CSRF token -> 403
        st_csrf, _, _ = _http_json(
            f"{base}/api/v1/chat/stream",
            method="POST",
            body={"message": "Merhaba"},
            headers={"Cookie": cookie, "Origin": base, "X-REYAI-CSRF": "bad-csrf"},
        )
        assert st_csrf == 403

        # 3. Spoofed owner_id -> 403
        st_spoof, d_spoof, _ = _http_json(
            f"{base}/api/v1/chat/stream",
            method="POST",
            body={"message": "Merhaba", "owner_id": "other_user"},
            headers={"Cookie": cookie, "Origin": base, "X-REYAI-CSRF": sess["csrf_token"]},
        )
        assert st_spoof == 403 and d_spoof["error_code"] == "PRIVILEGE_SPOOF_REJECTED"

        # 4. Valid SSE stream with multi-turn history
        req = urllib.request.Request(
            f"{base}/api/v1/chat/stream",
            data=json.dumps(
                {
                    "message": "Beni selamla",
                    "history": [
                        {"sender": "user", "content": "Proje adı Boğaziçi-7"},
                        {"sender": "assistant", "content": "Not edildi: Boğaziçi-7"},
                    ],
                }
            ).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Cookie": cookie,
                "Origin": base,
                "X-REYAI-CSRF": sess["csrf_token"],
            },
        )
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            assert resp.status == 200
            assert "text/event-stream" in (resp.headers.get("Content-Type") or "")
            assert "no-cache" in (resp.headers.get("Cache-Control") or "")
            assert resp.headers.get("X-REYAI-CSRF")
            raw_sse = resp.read().decode("utf-8")

        events = []
        for line in raw_sse.splitlines():
            clean = line.strip()
            if clean.startswith("data:"):
                events.append(json.loads(clean[5:].strip()))

        statuses = [e for e in events if e.get("type") == "status"]
        deltas = [e for e in events if e.get("type") == "delta"]
        dones = [e for e in events if e.get("type") == "done"]

        assert len(statuses) >= 1 and statuses[0]["text"] == "Düşünüyor..."
        joined = "".join(e["text"] for e in deltas)
        assert joined == "Merhaba dünya!"
        assert "GIZLI_REASONING_FIELD_999" not in raw_sse
        assert "GIZLI_INLINE_THINK_888" not in raw_sse
        assert "<think>" not in joined.lower() and "</think>" not in joined.lower()

        assert len(dones) == 1
        assert dones[0]["model"]
        assert isinstance(dones[0]["elapsed_s"], (int, float))
        assert dones[0]["history_turns_used"] == 2

        # Multi-turn history reached the streaming LLM
        assert len(fake_llm.stream_prompts) == 1
        assert "Boğaziçi-7" in fake_llm.stream_prompts[0]
        assert "Beni selamla" in fake_llm.stream_prompts[0]

        # Durable task & history persisted under owner_id='stream_user'
        tasks = backend.list_tasks(owner_id="stream_user")
        assert len(tasks["durable_tasks"]) >= 1
        assert len(tasks["history"]) >= 1
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


class _CaptureStreamClient(MockLLMClient):
    """Captures exact (prompt, system_prompt, max_tokens_override) passed through streaming gateway."""

    def __init__(self) -> None:
        super().__init__(model="qwen/qwen3.5-4b", default_response="Depozito 30.000 TL'dir [1].")
        self.recorded: list[dict[str, Any]] = []

    def iter_generate_stream(
        self,
        prompt: str,
        system_prompt: str = "",
        *,
        cancel_event: Any = None,
        model_override: str | None = None,
        max_tokens_override: int | None = None,
    ):
        self.recorded.append(
            {
                "prompt": prompt,
                "system_prompt": system_prompt,
                "model": model_override,
                "max_tokens": max_tokens_override,
            }
        )
        yield {"type": "content", "text": "Depozito 30.000 TL'dir [1]."}
        yield {"type": "done", "model": model_override or self._model, "usage": {"total_tokens": 14}}


def _read_sse_events(
    url: str,
    *,
    body: dict[str, Any],
    headers: dict[str, str],
) -> tuple[int, dict[str, str], list[dict[str, Any]]]:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", **headers},
    )
    with urllib.request.urlopen(req, timeout=10.0) as resp:
        hdrs = dict(resp.headers)
        raw = resp.read().decode("utf-8")
        events = []
        for line in raw.splitlines():
            clean = line.strip()
            if clean.startswith("data:"):
                events.append(json.loads(clean[5:].strip()))
        return resp.status, hdrs, events


def test_fast_mode_lmstudio_payload_sets_reasoning_effort_none(monkeypatch: Any) -> None:
    from llm_interface import LMStudioClient

    sent_payloads: list[dict[str, Any]] = []

    class _FakeResp:
        def __init__(self, body: bytes) -> None:
            self._lines = body.splitlines(keepends=True)

        def __enter__(self) -> "_FakeResp":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def __iter__(self):
            return iter(self._lines)

        def read(self) -> bytes:
            return b"".join(self._lines)

    class _FakeOpener:
        def open(self, req: urllib.request.Request, timeout: float = 10.0) -> _FakeResp:
            payload = json.loads((req.data or b"{}").decode("utf-8"))
            sent_payloads.append(payload)
            if payload.get("stream"):
                return _FakeResp(
                    b'data: {"choices":[{"delta":{"content":"Merhaba"}}]}\n\ndata: [DONE]\n\n'
                )
            return _FakeResp(
                json.dumps({"choices": [{"message": {"content": "Merhaba"}}]}).encode("utf-8")
            )

    monkeypatch.setattr(urllib.request, "build_opener", lambda *args, **kwargs: _FakeOpener())
    client = LMStudioClient(base_url="http://127.0.0.1:1234/v1/chat/completions", model="qwen/qwen3.5-4b", timeout=120.0)

    ev_fast = list(client.iter_generate_stream("Selam", fast_mode=True))
    assert any(e.get("type") == "content" and e.get("text") == "Merhaba" for e in ev_fast)
    assert sent_payloads[-1].get("reasoning_effort") == "none"

    _ = list(client.iter_generate_stream("Selam", fast_mode=False))
    assert "reasoning_effort" not in sent_payloads[-1]

    out = client.generate("Selam", fast_mode=True)
    assert out == "Merhaba"
    assert sent_payloads[-1].get("reasoning_effort") == "none"


def test_unified_chat_rag_turkish_skill_refusal_and_large_text_auto_rag(tmp_path: Path) -> None:
    capture_llm = _CaptureStreamClient()
    backend, server, base, _ = _start_server(tmp_path, llm=capture_llm)
    try:
        sess = backend.security_sessions.create_session(role="owner", actor="unified_user")
        hdr = {"Cookie": f"reyai_sid={sess['sid']}", "X-REYAI-CSRF": sess["csrf_token"], "Origin": base}

        def _json(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
            st, data, h = _http_json(f"{base}{path}", method=method, body=body, headers=hdr)
            if h.get("X-REYAI-CSRF"):
                hdr["X-REYAI-CSRF"] = h["X-REYAI-CSRF"]
            return st, data

        def _sse(body: dict[str, Any]) -> list[dict[str, Any]]:
            st, h, evs = _read_sse_events(f"{base}/api/v1/chat/stream", body=body, headers=hdr)
            assert st == 200
            if h.get("X-REYAI-CSRF"):
                hdr["X-REYAI-CSRF"] = h["X-REYAI-CSRF"]
            return evs

        # 1. Upload local document
        doc_text = "Kira Sözleşmesi Madde 4: Kira süresi 24 aydır ve depozito tutarı 30.000 TL'dir."
        st_up, r_up = _json(
            "POST",
            "/api/v1/knowledge/documents/upload",
            {
                "filename": "kira_sozlesmesi.txt",
                "content_base64": base64.b64encode(doc_text.encode("utf-8")).decode("ascii"),
                "scope": "personal",
            },
        )
        assert st_up == 201
        doc_id = r_up["doc_id"]

        # 2. Draft and approve Turkish skill ("3 Maddelik Özetçi")
        st_dr, r_dr = _json(
            "POST",
            "/api/v1/skill-builder/draft",
            {
                "name_hint": "3 Maddelik Özetçi",
                "instruction": "Belgeleri tam olarak 3 kısa ve net Türkçe madde halinde özetle.",
                "classification": "general",
                "output_format": "3 numaralı madde",
            },
        )
        assert st_dr == 201
        sk_id = r_dr["skill"]["skill_id"]
        _, ch_ap = _json("POST", "/api/v1/security/challenge", {"action": "skill_builder_approve", "target": sk_id})
        st_ap, _ = _json(
            "POST",
            f"/api/v1/skill-builder/skills/{sk_id}/approve",
            {"challenge_id": ch_ap["challenge_id"], "confirmation_token": ch_ap["confirmation_token"]},
        )
        assert st_ap == 200

        # 3. Skill Mode (3 Maddelik Özetçi) + RAG + Fast Mode default
        evs = _sse(
            {
                "message": "Kira sözleşmesindeki depozito tutarı nedir?",
                "doc_id": doc_id,
                "active_mode": f"skill:{sk_id}",
            }
        )
        done_ev = [e for e in evs if e.get("type") == "done"][-1]
        assert done_ev["fast_mode"] is True
        assert done_ev["active_mode"] == f"skill:{sk_id}"
        assert done_ev["rag_enabled"] is True
        assert done_ev["sufficient_evidence"] is True
        assert any(c["filename"] == "kira_sozlesmesi.txt" and c["page_number"] == 1 for c in done_ev["citations"])
        assert any(s["name"] == "3 Maddelik Özetçi" for s in done_ev["applied_skills"])
        assert len(capture_llm.recorded) == 1
        assert "3 Maddelik Özetçi" in capture_llm.recorded[-1]["system_prompt"]
        assert "30.000 TL" in capture_llm.recorded[-1]["prompt"]
        assert capture_llm.recorded[-1]["max_tokens"] >= 2048

        # 4. No-hallucination guard in Belge Uzmanı mode when focused doc lacks evidence (LLM NOT called)
        calls_before = len(capture_llm.recorded)
        evs_no = _sse(
            {
                "message": "Bu belgede uzay gemisi yakıt fiyatı kaç dolardır?",
                "doc_id": doc_id,
                "active_mode": "document_expert",
            }
        )
        deltas_no = "".join(e["text"] for e in evs_no if e.get("type") == "delta")
        done_no = [e for e in evs_no if e.get("type") == "done"][-1]
        assert "Yüklenen belgelerde buna dair bilgi bulunamadı." in deltas_no
        assert done_no["active_mode"] == "document_expert"
        assert done_no["document_guard_active"] is True
        assert done_no["sufficient_evidence"] is False
        assert done_no["citations"] == []
        assert len(capture_llm.recorded) == calls_before

        # 5. Large text (>3500 chars) automatically indexed into RAG instead of raw-dumped into prompt
        long_text = (
            "Bu uzun raporun önemli noktalarını özetle?\n"
            + ("Yıllık denetim raporu kapsamında finansal kontrol maddesi incelendi ve onaylandı. " * 65)
        )
        assert len(long_text) > 3500
        evs_big = _sse({"message": long_text})
        done_big = [e for e in evs_big if e.get("type") == "done"][-1]
        assert done_big["auto_indexed_doc"] is not None
        assert done_big["auto_indexed_doc"]["chunk_count"] >= 1
        assert len(done_big["citations"]) >= 1
        assert len(capture_llm.recorded[-1]["prompt"]) < len(long_text)

        # 6. UI polish & Faz 3 checks (drag-drop, chat-with-doc, 3 Turkish templates, badges, zero innerHTML)
        ui_js = (Path(__file__).resolve().parent.parent / "ui" / "app.js").read_text(encoding="utf-8")
        for expected in (
            "3 Maddelik Özetçi",
            "Sözleşme/Metin Risk Tarayıcı",
            "Sade Türkçe Düzenleyici",
            "Bu belgeyle sohbet et",
            "dropzone",
            "badge-source",
            "badge-skill",
            "Kapalı (Hızlı)",
        ):
            assert expected in ui_js
        for forbidden in (".innerHTML", ".outerHTML", ".insertAdjacentHTML", "eval("):
            assert forbidden not in ui_js
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_phase5_export_buttons_launcher_gitignore_and_readme() -> None:
    import reyai_launcher

    repo_root = Path(__file__).resolve().parent.parent

    # 1. Copy & Markdown export buttons + SW v6 + zero innerHTML/eval
    ui_js = (repo_root / "ui" / "app.js").read_text(encoding="utf-8")
    for expected in ("Kopyala", "Kopyalandı", "Markdown İndir (.md)", "reyai-yanit-", "formatReplyAsMarkdown", "downloadReplyMarkdown"):
        assert expected in ui_js
    for forbidden in (".innerHTML", ".outerHTML", ".insertAdjacentHTML", "eval("):
        assert forbidden not in ui_js

    sw_js = (repo_root / "ui" / "sw.js").read_text(encoding="utf-8")
    assert "reyai-desktop-v" in sw_js

    # 2. Launcher, VBS, and shortcut files exist & launcher helpers are valid
    assert (repo_root / "reyai_launcher.py").is_file()
    assert (repo_root / "Start_REYAI.vbs").is_file()
    assert (repo_root / "create_desktop_shortcut.py").is_file()
    assert Path(reyai_launcher.find_python_executable(prefer_windowless=False)).is_file()
    assert reyai_launcher.REYAI_HEALTH_URL == "http://127.0.0.1:8765/api/v1/system/health"
    assert reyai_launcher.LMSTUDIO_MODELS_URL == "http://127.0.0.1:1234/v1/models"

    # 3. .gitignore protects all runtime state, binaries, models, logs, caches, vaults, and sqlite files while preserving .gitkeep
    gitignore_lines = {ln.strip() for ln in (repo_root / ".gitignore").read_text(encoding="utf-8").splitlines()}
    for rule in (
        "state/*",
        "state/*.sqlite*",
        "state/*.json",
        "!state/.gitkeep",
        "bin/*",
        "!bin/.gitkeep",
        "logs/",
        "backups/",
        ".venv/",
        "*.gguf",
        "*.part",
        "__pycache__/",
        "*.sqlite",
        "*.sqlite-wal",
        "*.sqlite-shm",
        "*.vault.json",
        ".pytest_cache/",
    ):
        assert rule in gitignore_lines, f"Missing .gitignore rule: {rule}"

    # 4. README.md exists with core product heading, bilingual summary & 3-step one-click instructions
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    assert "REYAI — Yerel Belge (RAG)" in readme
    assert "git clone" in readme
    assert "install.bat" in readme
    assert "Start_REYAI.vbs" in readme
    assert "create_shortcut.ps1" in readme
    assert "create_desktop_shortcut.py" in readme


def test_mode_switcher_routing_rag_filter_security_and_ui(tmp_path: Path) -> None:
    capture_llm = _CaptureStreamClient()
    backend, server, base, _ = _start_server(tmp_path, llm=capture_llm)
    try:
        sess_a = backend.security_sessions.create_session(role="owner", actor="mode_user_a")
        sess_b = backend.security_sessions.create_session(role="owner", actor="mode_user_b")
        hdr_a = {"Cookie": f"reyai_sid={sess_a['sid']}", "X-REYAI-CSRF": sess_a["csrf_token"], "Origin": base}
        hdr_b = {"Cookie": f"reyai_sid={sess_b['sid']}", "X-REYAI-CSRF": sess_b["csrf_token"], "Origin": base}

        def _json(hdr: dict[str, str], method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
            st, data, h = _http_json(f"{base}{path}", method=method, body=body, headers=hdr)
            if h.get("X-REYAI-CSRF"):
                hdr["X-REYAI-CSRF"] = h["X-REYAI-CSRF"]
            return st, data

        def _sse(hdr: dict[str, str], body: dict[str, Any]) -> list[dict[str, Any]]:
            st, h, evs = _read_sse_events(f"{base}/api/v1/chat/stream", body=body, headers=hdr)
            assert st == 200
            if h.get("X-REYAI-CSRF"):
                hdr["X-REYAI-CSRF"] = h["X-REYAI-CSRF"]
            return evs

        # Upload a local document for user A
        doc_text = "Hizmet Sözleşmesi Madde 7: Aylık bakım bedeli 12.500 TL'dir ve fesih bildirimi 30 gündür."
        st_up, r_up = _json(
            hdr_a,
            "POST",
            "/api/v1/knowledge/documents/upload",
            {
                "filename": "hizmet_sozlesmesi.txt",
                "content_base64": base64.b64encode(doc_text.encode("utf-8")).decode("ascii"),
                "scope": "personal",
            },
        )
        assert st_up == 201
        doc_id = r_up["doc_id"]

        # Create & approve TWO skills: one document-requiring, one text-only
        st_d1, r_d1 = _json(
            hdr_a,
            "POST",
            "/api/v1/skill-builder/draft",
            {
                "name_hint": "3 Maddelik Özetçi",
                "instruction": "Verilen belgeyi veya metni incele ve tam olarak 3 kısa, net Türkçe madde halinde özetle.",
                "classification": "general",
                "output_format": "3 numaralı madde",
            },
        )
        assert st_d1 == 201
        sk_doc_id = r_d1["skill"]["skill_id"]
        assert r_d1["skill"]["requires_documents"] is True
        _, ch1 = _json(hdr_a, "POST", "/api/v1/security/challenge", {"action": "skill_builder_approve", "target": sk_doc_id})
        st_a1, _ = _json(
            hdr_a,
            "POST",
            f"/api/v1/skill-builder/skills/{sk_doc_id}/approve",
            {"challenge_id": ch1["challenge_id"], "confirmation_token": ch1["confirmation_token"]},
        )
        assert st_a1 == 200

        st_d2, r_d2 = _json(
            hdr_a,
            "POST",
            "/api/v1/skill-builder/draft",
            {
                "name_hint": "Sade Türkçe Düzenleyici",
                "instruction": "Verilen metni anlamını koruyarak sade, akıcı ve günlük Türkçeye dönüştür.",
                "classification": "general",
                "output_format": "Sadeleştirilmiş akıcı Türkçe metin",
            },
        )
        assert st_d2 == 201
        sk_text_id = r_d2["skill"]["skill_id"]
        assert r_d2["skill"]["requires_documents"] is False
        _, ch2 = _json(hdr_a, "POST", "/api/v1/security/challenge", {"action": "skill_builder_approve", "target": sk_text_id})
        st_a2, _ = _json(
            hdr_a,
            "POST",
            f"/api/v1/skill-builder/skills/{sk_text_id}/approve",
            {"challenge_id": ch2["challenge_id"], "confirmation_token": ch2["confirmation_token"]},
        )
        assert st_a2 == 200

        # Draft (unapproved) skill for fail-closed test
        st_d3, r_d3 = _json(
            hdr_a,
            "POST",
            "/api/v1/skill-builder/draft",
            {
                "name_hint": "Onaysız Taslak",
                "instruction": "Bu taslak onaylanmadığı için asla mod olarak çalışmamalıdır.",
                "classification": "personal",
            },
        )
        assert st_d3 == 201
        sk_draft_id = r_d3["skill"]["skill_id"]

        # 1. DEFAULT / GENERAL MODE: ignores uploaded docs & skills, Yerel Belge Koruması OFF
        evs_gen = _sse(
            hdr_a,
            {
                "message": "Belge nedir ve uzay gemisi yakıtı nasıl çalışır?",
                "active_mode": "general",
                "doc_id": doc_id,  # even if stale doc_id is sent, general mode ignores it
            },
        )
        done_gen = [e for e in evs_gen if e.get("type") == "done"][-1]
        assert done_gen["active_mode"] == "general"
        assert done_gen["active_mode_label"] == "Genel Sohbet"
        assert done_gen["rag_enabled"] is False
        assert done_gen["document_guard_active"] is False
        assert done_gen["sufficient_evidence"] is True
        assert done_gen["citations"] == []
        assert done_gen["applied_skills"] == []
        assert "Aktif Mod: Genel Sohbet" in capture_llm.recorded[-1]["system_prompt"]
        assert "3 Maddelik Özetçi" not in capture_llm.recorded[-1]["system_prompt"]
        assert "12.500 TL" not in capture_llm.recorded[-1]["prompt"]

        # Omitted active_mode without doc_id also defaults to general
        st_def, r_def = _json(hdr_a, "POST", "/api/v1/chat", {"message": "Türkiye'nin başkenti neresidir?"})
        assert st_def == 200
        assert r_def["active_mode"] == "general"
        assert r_def["rag_enabled"] is False
        assert r_def["document_guard_active"] is False
        assert r_def["citations"] == []
        assert r_def["applied_skills"] == []

        # 2. DOCUMENT EXPERT MODE (Belge Uzmanı): RAG ON + citations + Yerel Belge Koruması ON
        evs_doc = _sse(
            hdr_a,
            {
                "message": "Aylık bakım bedeli ve fesih bildirimi süresi nedir?",
                "active_mode": "document_expert",
            },
        )
        done_doc = [e for e in evs_doc if e.get("type") == "done"][-1]
        assert done_doc["active_mode"] == "document_expert"
        assert done_doc["rag_enabled"] is True
        assert done_doc["document_guard_active"] is True
        assert done_doc["sufficient_evidence"] is True
        assert any(c["filename"] == "hizmet_sozlesmesi.txt" and c["page_number"] == 1 for c in done_doc["citations"])
        assert done_doc["applied_skills"] == []
        assert "Belge Uzmanı (Sadece Belge)" in capture_llm.recorded[-1]["system_prompt"]
        assert "12.500 TL" in capture_llm.recorded[-1]["prompt"]

        # Document Expert refuses unrelated question WITHOUT calling LLM
        calls_before = len(capture_llm.recorded)
        evs_doc_refuse = _sse(
            hdr_a,
            {
                "message": "Mars gezegeninde su sıcaklığı kaç derecedir?",
                "active_mode": "document_expert",
            },
        )
        done_refuse = [e for e in evs_doc_refuse if e.get("type") == "done"][-1]
        refusal_txt = "".join(e["text"] for e in evs_doc_refuse if e.get("type") == "delta")
        assert "Yüklenen belgelerde buna dair bilgi bulunamadı." in refusal_txt
        assert done_refuse["model"] == "Yerel Belge Koruması"
        assert done_refuse["sufficient_evidence"] is False
        assert done_refuse["document_guard_active"] is True
        assert len(capture_llm.recorded) == calls_before

        # Document Expert refuses when user has ZERO uploaded documents (user B)
        st_b_doc, r_b_doc = _json(
            hdr_b,
            "POST",
            "/api/v1/chat",
            {"message": "Aylık bakım bedeli nedir?", "active_mode": "document_expert"},
        )
        assert st_b_doc == 200
        assert r_b_doc["sufficient_evidence"] is False
        assert r_b_doc["model_name"] == "Yerel Belge Koruması"
        assert "Yüklenen belgelerde buna dair bilgi bulunamadı." in r_b_doc["reply"]

        # 2b. BUILT-IN MODES 3–6: Özetçi, Kod Asistanı, Ders & Çalışma Koçu, Metin Düzenleyici
        # 3) Özetçi with inline text (no doc reference) -> RAG OFF, 3-bullet system prompt
        evs_sum_inline = _sse(
            hdr_a,
            {
                "message": "Yeni ürün lansmanı 10 Mayıs tarihine alındı, bütçe 50 bin TL oldu ve ekip Cuma günü teslim edecek.",
                "active_mode": "summarizer",
            },
        )
        done_sum_inline = [e for e in evs_sum_inline if e.get("type") == "done"][-1]
        assert done_sum_inline["active_mode"] == "summarizer"
        assert done_sum_inline["active_mode_label"] == "Özetçi"
        assert done_sum_inline["rag_enabled"] is False
        assert done_sum_inline["document_guard_active"] is False
        assert done_sum_inline["citations"] == []
        assert "Aktif Mod: Özetçi" in capture_llm.recorded[-1]["system_prompt"]
        assert "3 net" in capture_llm.recorded[-1]["system_prompt"]

        # 3) Özetçi with uploaded document request -> RAG ON + citation
        evs_sum_doc = _sse(
            hdr_a,
            {
                "message": "Yüklediğim hizmet sözleşmesini özetle",
                "active_mode": "summarizer",
            },
        )
        done_sum_doc = [e for e in evs_sum_doc if e.get("type") == "done"][-1]
        assert done_sum_doc["active_mode"] == "summarizer"
        assert done_sum_doc["rag_enabled"] is True
        assert any(c["filename"] == "hizmet_sozlesmesi.txt" for c in done_sum_doc["citations"])
        assert "12.500 TL" in capture_llm.recorded[-1]["prompt"]

        # 4) Kod Asistanı -> RAG OFF (even with stale doc_id), clean code system prompt
        evs_code = _sse(
            hdr_a,
            {
                "message": "Python ile bir listedeki yinelenen öğeleri sırayı koruyarak kaldır.",
                "active_mode": "code_assistant",
                "doc_id": doc_id,
            },
        )
        done_code = [e for e in evs_code if e.get("type") == "done"][-1]
        assert done_code["active_mode"] == "code_assistant"
        assert done_code["active_mode_label"] == "Kod Asistanı"
        assert done_code["rag_enabled"] is False
        assert done_code["document_guard_active"] is False
        assert done_code["citations"] == []
        assert "Aktif Mod: Kod Asistanı" in capture_llm.recorded[-1]["system_prompt"]
        assert "kod blokları" in capture_llm.recorded[-1]["system_prompt"]
        assert "12.500 TL" not in capture_llm.recorded[-1]["prompt"]

        # 5) Ders & Çalışma Koçu -> RAG OFF, teaching + practice questions system prompt
        evs_coach = _sse(
            hdr_a,
            {
                "message": "Asenkron programlamayı basit örnekle anlat ve 2 pratik soru sor.",
                "active_mode": "study_coach",
            },
        )
        done_coach = [e for e in evs_coach if e.get("type") == "done"][-1]
        assert done_coach["active_mode"] == "study_coach"
        assert done_coach["active_mode_label"] == "Ders & Çalışma Koçu"
        assert done_coach["rag_enabled"] is False
        assert done_coach["document_guard_active"] is False
        assert done_coach["citations"] == []
        assert "Aktif Mod: Ders & Çalışma Koçu" in capture_llm.recorded[-1]["system_prompt"]
        assert "pratik soruları" in capture_llm.recorded[-1]["system_prompt"]

        # 6) Metin Düzenleyici -> RAG OFF, spelling/professionalism system prompt
        evs_edit = _sse(
            hdr_a,
            {
                "message": "merhaba yarın toplantıyı 14e alabilirmiyiz tşk",
                "active_mode": "text_editor",
            },
        )
        done_edit = [e for e in evs_edit if e.get("type") == "done"][-1]
        assert done_edit["active_mode"] == "text_editor"
        assert done_edit["active_mode_label"] == "Metin Düzenleyici"
        assert done_edit["rag_enabled"] is False
        assert done_edit["document_guard_active"] is False
        assert done_edit["citations"] == []
        assert "Aktif Mod: Metin Düzenleyici" in capture_llm.recorded[-1]["system_prompt"]
        assert "imla" in capture_llm.recorded[-1]["system_prompt"]

        # 3a. SKILL MODE (Document-requiring skill): RAG ON + ONLY that skill applied
        evs_sk_doc = _sse(
            hdr_a,
            {
                "message": "Hizmet sözleşmesindeki bakım bedeli ve fesih maddesini özetle.",
                "active_mode": f"skill:{sk_doc_id}",
            },
        )
        done_sk_doc = [e for e in evs_sk_doc if e.get("type") == "done"][-1]
        assert done_sk_doc["active_mode"] == f"skill:{sk_doc_id}"
        assert done_sk_doc["rag_enabled"] is True
        assert [s["name"] for s in done_sk_doc["applied_skills"]] == ["3 Maddelik Özetçi"]
        assert any(c["filename"] == "hizmet_sozlesmesi.txt" for c in done_sk_doc["citations"])
        assert "3 Maddelik Özetçi" in capture_llm.recorded[-1]["system_prompt"]
        assert "Sade Türkçe Düzenleyici" not in capture_llm.recorded[-1]["system_prompt"]

        # 3b. SKILL MODE (Non-document skill): RAG OFF + ONLY that skill applied
        evs_sk_txt = _sse(
            hdr_a,
            {
                "message": "İşbu protokol mündericatı mucibince taraflar mutabık kalmıştır.",
                "active_mode": f"skill:{sk_text_id}",
            },
        )
        done_sk_txt = [e for e in evs_sk_txt if e.get("type") == "done"][-1]
        assert done_sk_txt["active_mode"] == f"skill:{sk_text_id}"
        assert done_sk_txt["rag_enabled"] is False
        assert done_sk_txt["document_guard_active"] is False
        assert done_sk_txt["citations"] == []
        assert [s["name"] for s in done_sk_txt["applied_skills"]] == ["Sade Türkçe Düzenleyici"]
        assert "Sade Türkçe Düzenleyici" in capture_llm.recorded[-1]["system_prompt"]
        assert "3 Maddelik Özetçi" not in capture_llm.recorded[-1]["system_prompt"]
        assert "12.500 TL" not in capture_llm.recorded[-1]["prompt"]

        # 4. FAIL-CLOSED SECURITY CHECKS
        st_inv, _ = _json(hdr_a, "POST", "/api/v1/chat", {"message": "Selam", "active_mode": "unknown_mode"})
        assert st_inv == 400

        st_bad_id, _ = _json(hdr_a, "POST", "/api/v1/chat", {"message": "Selam", "active_mode": "skill:../etc/passwd"})
        assert st_bad_id == 400

        st_draft, _ = _json(hdr_a, "POST", "/api/v1/chat", {"message": "Selam", "active_mode": f"skill:{sk_draft_id}"})
        assert st_draft == 400

        st_cross, _ = _json(hdr_b, "POST", "/api/v1/chat", {"message": "Selam", "active_mode": f"skill:{sk_doc_id}"})
        assert st_cross == 404

        st_sec, _ = _json(
            hdr_a,
            "POST",
            "/api/v1/chat",
            {"message": "Selam", "active_mode": "sk-proj-1234567890abcdefghijklmnop"},
        )
        assert st_sec == 403

        # 5. UI MODE SWITCHER CONTRACT & DOM SAFETY CHECKS
        ui_dir = Path(__file__).resolve().parent.parent / "ui"
        index_html = (ui_dir / "index.html").read_text(encoding="utf-8")
        app_js = (ui_dir / "app.js").read_text(encoding="utf-8")
        styles_css = (ui_dir / "styles.css").read_text(encoding="utf-8")
        icons_js = (ui_dir / "design_system" / "icons.js").read_text(encoding="utf-8")

        for expected in ('id="mode-popover"', 'role="menu"', 'id="dock-mode-pill"', 'data-active-mode="general"'):
            assert expected in index_html
        assert 'id="mode-switcher-bar"' not in index_html
        for expected in (
            'activeMode: "general"',
            "active_mode: modeInfo.id",
            "Genel Sohbet",
            "Belge Uzmanı",
            "Özetçi",
            "Kod Asistanı",
            "Ders & Çalışma Koçu",
            "Metin Düzenleyici",
            "Beceri Modları",
            "renderModeSwitcher",
            "setActiveMode",
            "active-mode-chip",
            "toggleModePopover",
        ):
            assert expected in app_js
        for forbidden in (".innerHTML", ".outerHTML", ".insertAdjacentHTML", "eval("):
            assert forbidden not in app_js
        for expected in ("summary:", "code:", "coach:"):
            assert expected in icons_js
        for expected in (
            '[aria-pressed="true"]',
            'data-mode-kind="general"',
            'data-mode-kind="document_expert"',
            'data-mode-kind="summarizer"',
            'data-mode-kind="code_assistant"',
            'data-mode-kind="study_coach"',
            'data-mode-kind="text_editor"',
            'data-mode-kind="skill"',
            ".mode-info-banner",
            "forced-colors: active",
        ):
            assert expected in styles_css
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_persistent_chat_sessions_structured_messages_and_compaction(tmp_path: Path) -> None:
    from chat_store import ChatSessionStore, build_structured_messages
    from emergency_stop import EmergencyStopController

    es = EmergencyStopController(state_path=tmp_path / "es.json")

    # 1. Context compaction turns long history into structured messages[] + rolling summary
    long_hist = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": f"Tur {i}: " + ("detay " * 80)}
        for i in range(16)
    ]
    msgs, summary, compacted = build_structured_messages(
        system_prompt="Sen REYAI asistanısın.",
        history=long_hist,
        current_user_content="Son soru nedir?",
        max_context_chars=2500,
        keep_recent_turns=4,
    )
    assert compacted is True
    assert summary and summary.startswith("- ") and "Tur 11:" in summary
    assert msgs[0]["role"] == "system" and "Önceki sohbet özeti" in msgs[0]["content"]
    assert msgs[-1] == {"role": "user", "content": "Son soru nedir?"}
    assert all(m["role"] in {"system", "user", "assistant"} for m in msgs)

    # 2. HTTP CRUD + strict owner isolation + SSE stream auto-persistence
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        pc_health_provider=_StubHW(),
        llm_client=MockLLMClient(default_response="Kalıcı yanıt testi başarılı.", model="mock-chat"),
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
            data = json.dumps(body).encode("utf-8") if body is not None else None
            r = urllib.request.Request(f"{base}{path}", data=data, method=method, headers={"Content-Type": "application/json", **hdr})
            try:
                with urllib.request.urlopen(r, timeout=10.0) as resp:
                    if resp.headers.get("X-REYAI-CSRF"):
                        hdr["X-REYAI-CSRF"] = resp.headers["X-REYAI-CSRF"]
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.headers.get("X-REYAI-CSRF"):
                    hdr["X-REYAI-CSRF"] = exc.headers["X-REYAI-CSRF"]
                return exc.code, json.loads(exc.read().decode("utf-8"))

        # Stream a message -> auto-creates persistent SQLite session & saves user + assistant turns
        req_s = urllib.request.Request(
            f"{base}/api/v1/chat/stream",
            data=json.dumps({"message": "Python list comprehension nasıl yazılır?"}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json", **hdr_a},
        )
        with urllib.request.urlopen(req_s, timeout=10.0) as resp_s:
            if resp_s.headers.get("X-REYAI-CSRF"):
                hdr_a["X-REYAI-CSRF"] = resp_s.headers["X-REYAI-CSRF"]
            sse_raw = resp_s.read().decode("utf-8")
        done_evs = [
            json.loads(line[5:].strip())
            for line in sse_raw.splitlines()
            if line.startswith("data:") and '"done"' in line
        ]
        assert done_evs and done_evs[-1].get("session_id")
        chat_sid = done_evs[-1]["session_id"]

        # Owner A lists and loads the saved thread with 2 messages
        st_l, listed = _req(hdr_a, "GET", "/api/v1/chat/sessions")
        assert st_l == 200 and listed["count"] == 1
        assert listed["sessions"][0]["session_id"] == chat_sid
        assert "Python list comprehension" in listed["sessions"][0]["title"]

        st_g, loaded = _req(hdr_a, "GET", f"/api/v1/chat/sessions/{chat_sid}")
        assert st_g == 200
        assert len(loaded["session"]["messages"]) == 2
        assert loaded["session"]["messages"][0]["role"] == "user"
        assert loaded["session"]["messages"][1]["role"] == "assistant"

        # Owner B cannot see or load Owner A's chat session!
        st_lb, listed_b = _req(hdr_b, "GET", "/api/v1/chat/sessions")
        assert st_lb == 200 and listed_b["count"] == 0
        st_gb, _ = _req(hdr_b, "GET", f"/api/v1/chat/sessions/{chat_sid}")
        assert st_gb == 404

        # Rename & delete session
        st_ren, ren = _req(hdr_a, "PATCH", f"/api/v1/chat/sessions/{chat_sid}", {"title": "Python Notları"})
        assert st_ren == 200 and ren["session"]["title"] == "Python Notları"
        st_del, _ = _req(hdr_a, "DELETE", f"/api/v1/chat/sessions/{chat_sid}", {})
        assert st_del == 200
        assert _req(hdr_a, "GET", "/api/v1/chat/sessions")[1]["count"] == 0

        # UI contracts for Items 10 & 11 (Zero-innerHTML Markdown, Stop/Regenerate, Chat History Sidebar)
        ui_dir = repo_root / "ui"
        md_js = (ui_dir / "markdown_dom.js").read_text(encoding="utf-8")
        app_js = (ui_dir / "app.js").read_text(encoding="utf-8")
        index_html = (ui_dir / "index.html").read_text(encoding="utf-8")
        styles_css = (ui_dir / "styles.css").read_text(encoding="utf-8")
        sw_js = (ui_dir / "sw.js").read_text(encoding="utf-8")

        for tok in ("renderMarkdownInto", "renderMarkdownToFragment", "md-code-block", "Kodu Kopyala", "md-table", "isSafeHttpUrl"):
            assert tok in md_js
        for forbidden in (".innerHTML", ".outerHTML", ".insertAdjacentHTML", "eval("):
            assert forbidden not in md_js
            assert forbidden not in app_js
        for tok in (
            "renderMarkdownInto",
            "AbortController",
            "stopActiveChatStream",
            "Durdur",
            "regenerateAssistantReply",
            "Yeniden Üret",
            "renderChatHistorySidebar",
            "/api/v1/chat/sessions",
        ):
            assert tok in app_js
        assert 'id="sb-history"' in index_html
        assert "./markdown_dom.js" in sw_js
        for tok in (".md-code-block", ".md-table", ".sb-history", ".sb-history-item"):
            assert tok in styles_css
    finally:
        server.shutdown()
        server.server_close()
        backend.close()

"""Offline unit tests for live hardware telemetry, tok/s + TTFT + context metadata,
owner-isolated message edit & truncate, Ctrl+K palette & VRAM release UI, and zero-innerHTML security."""

from __future__ import annotations

import json
import re
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

import pc_health_readonly
from chat_store import ChatSessionStore
from emergency_stop import EmergencyStopController, EmergencyStopError
from llm_interface import LMStudioClient, MockLLMClient
from pc_health_readonly import ReadOnlyPCHealthMonitor, collect_live_hardware_telemetry
from reyai_ui_server import EndpointRateLimiter, ReyaiHTTPServer, ReyaiUIBackend


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_hdrs = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=data, method=method, headers=req_hdrs)
    try:
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw) if raw.strip() else {}, dict(resp.headers)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        return exc.code, json.loads(raw) if raw.strip() else {}, dict(exc.headers)


def _http_sse(
    url: str,
    *,
    body: dict[str, Any],
    headers: dict[str, str],
) -> tuple[int, list[dict[str, Any]], dict[str, str]]:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "text/event-stream", **headers},
    )
    with urllib.request.urlopen(req, timeout=10.0) as resp:
        hdrs = dict(resp.headers)
        raw = resp.read().decode("utf-8")
        events = [
            json.loads(line.strip()[5:].strip())
            for line in raw.splitlines()
            if line.strip().startswith("data:")
        ]
        return resp.status, events, hdrs


def _make_fake_psutil(
    *,
    cpu_pct: float = 18.4,
    ram_used_gb: float = 14.2,
    ram_total_gb: float = 31.3,
    ram_pct: float = 45.4,
    cpu_temp_c: float | None = None,
) -> Any:
    gib = 1024.0 ** 3

    class _VM:
        used = int(ram_used_gb * gib)
        total = int(ram_total_gb * gib)
        available = max(0, total - used)
        percent = ram_pct

    ns = types.SimpleNamespace(
        cpu_percent=lambda interval=0.0: cpu_pct,
        virtual_memory=lambda: _VM(),
    )
    if cpu_temp_c is not None:
        ns.sensors_temperatures = lambda: {"coretemp": [types.SimpleNamespace(current=cpu_temp_c)]}
    return ns


def test_live_hardware_telemetry_mock_nvidia_and_psutil_and_thresholds(monkeypatch: Any, tmp_path: Path) -> None:
    captured_cmds: list[list[str]] = []

    def _fake_runner(cmd: list[str]) -> tuple[int, str, str]:
        captured_cmds.append(list(cmd))
        return 0, "NVIDIA GeForce RTX 4060, 42, 5939, 8192, 58\n", ""

    fake_ps = _make_fake_psutil(cpu_pct=18.2, ram_used_gb=14.2, ram_total_gb=31.3, ram_pct=45.4, cpu_temp_c=None)
    data = collect_live_hardware_telemetry(cmd_runner=_fake_runner, psutil_mod=fake_ps)

    assert captured_cmds and captured_cmds[0][0] == "nvidia-smi"
    assert data["ok"] is True
    assert data["read_only"] is True
    assert data["risk_tier"] == "R0"
    assert data["gpu_available"] is True
    assert data["gpu_name"] == "NVIDIA GeForce RTX 4060"
    assert data["gpu_percent"] == 42.0
    assert data["gpu_temp_c"] == 58.0
    assert data["vram_used_gb"] == pytest.approx(5.8, abs=0.05)
    assert data["vram_total_gb"] == pytest.approx(8.0, abs=0.05)
    assert data["cpu_percent"] == 18.2
    assert data["cpu_temp_c"] is None
    assert data["ram_used_gb"] == pytest.approx(14.2, abs=0.05)
    assert data["ram_total_gb"] == pytest.approx(31.3, abs=0.05)
    assert data["alerts"] == {
        "gpu_temp_warn": False,
        "cpu_temp_warn": False,
        "vram_warn": False,
        "ram_warn": False,
    }

    # High temperature (84C) & high VRAM/RAM (>=90%) trigger alert flags
    hot_runner = lambda _cmd: (0, "NVIDIA RTX 4060, 99, 7600, 8192, 84\n", "")
    hot_ps = _make_fake_psutil(cpu_pct=91.0, ram_used_gb=29.5, ram_total_gb=32.0, ram_pct=92.2, cpu_temp_c=82.5)
    hot = collect_live_hardware_telemetry(cmd_runner=hot_runner, psutil_mod=hot_ps)
    assert hot["alerts"]["gpu_temp_warn"] is True
    assert hot["alerts"]["cpu_temp_warn"] is True
    assert hot["alerts"]["vram_warn"] is True
    assert hot["alerts"]["ram_warn"] is True

    # Missing GPU degrades gracefully to None without fabricating values
    no_gpu_runner = lambda _cmd: (1, "", "nvidia-smi not found")
    no_gpu = collect_live_hardware_telemetry(cmd_runner=no_gpu_runner, psutil_mod=fake_ps)
    assert no_gpu["gpu_available"] is False
    assert no_gpu["gpu_percent"] is None
    assert no_gpu["gpu_temp_c"] is None
    assert no_gpu["vram_used_gb"] is None
    assert no_gpu["cpu_percent"] == 18.2

    # Windowless subprocess call uses shell=False
    subproc_calls: list[dict[str, Any]] = []

    def _fake_subproc_run(cmd: list[str], **kwargs: Any) -> Any:
        subproc_calls.append({"cmd": cmd, "kwargs": kwargs})
        return types.SimpleNamespace(returncode=0, stdout="Mock GPU, 25, 2048, 8192, 55\n", stderr="")

    with monkeypatch.context() as mp:
        mp.setattr(pc_health_readonly.subprocess, "run", _fake_subproc_run)
        mp.setattr(pc_health_readonly, "psutil", fake_ps)
        via_default = collect_live_hardware_telemetry()
    assert via_default["gpu_percent"] == 25.0
    assert subproc_calls[0]["kwargs"]["shell"] is False

    # Windows WMI thermal zone CPU temperature parsing (decikelvin & kelvin)
    win_hp = pc_health_readonly._parse_windows_thermal_zone_json(
        '{"Name":"\\\\_TZ.TZ01","Temperature":318,"HighPrecisionTemperature":3182}'
    )
    assert win_hp == pytest.approx(45.1, abs=0.1)
    win_list = pc_health_readonly._parse_windows_thermal_zone_json(
        '[{"Name":"TZ00","Temperature":310,"HighPrecisionTemperature":0},{"Name":"TZ01","Temperature":325,"HighPrecisionTemperature":3255}]'
    )
    assert win_list == pytest.approx(52.4, abs=0.1)
    assert pc_health_readonly._parse_windows_thermal_zone_json("invalid-json") is None
    assert pc_health_readonly._read_windows_cpu_temp(
        cmd_runner=lambda _c: (0, '{"Name":"TZ01","Temperature":320,"HighPrecisionTemperature":3202}', ""),
        use_cache=False,
    ) == pytest.approx(47.1, abs=0.1)

    # Kill-switch blocks ReadOnlyPCHealthMonitor.live_telemetry fail-closed
    es = EmergencyStopController(state_path=tmp_path / "es.json")
    es.activate_kill_switch("test")
    mon = ReadOnlyPCHealthMonitor(emergency_stop=es)
    with pytest.raises(EmergencyStopError):
        mon.live_telemetry(cmd_runner=_fake_runner, psutil_mod=fake_ps)


class _StubHealthyHW:
    def collect_raw_metrics(self, *, disk_path: Any = ".") -> dict[str, Any]:
        return {
            "cpu_percent": 15.0,
            "cpu_cores": 8,
            "ram_total_mb": 32768.0,
            "ram_available_mb": 24576.0,
            "ram_used_percent": 25.0,
            "disk_free_gb": 200.0,
            "disk_free_percent": 50.0,
            "gpu_name": "Mock RTX 4060",
            "gpu_vram_total_mb": 8192.0,
            "gpu_vram_used_mb": 512.0,
            "gpu_utilization_percent": 5.0,
            "loaded_models": ("qwen3.5-9b-mock",),
        }


def test_http_telemetry_speed_context_and_owner_isolated_message_edit(tmp_path: Path, monkeypatch: Any) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    es = EmergencyStopController(state_path=tmp_path / "state" / "emergency_stop.json")
    mock_llm = MockLLMClient(
        model="qwen3.5-9b-mock",
        default_response="Bu yerel modelden gelen hız ölçümlü örnek yanıttır.",
    )
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        pc_health_provider=_StubHealthyHW(),
        llm_client=mock_llm,
        emergency_stop=es,
        rate_limiter=EndpointRateLimiter({"login": (50, 60.0), "challenge": (100, 60.0), "mutation": (500, 60.0)}),
    )
    for _pname in ("llama_server", "ollama"):
        _p = backend.model_gateway._providers.get(_pname)
        if _p is not None:
            _p._available_override = False  # type: ignore[attr-defined]

    server = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=repo_root / "ui")
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        # 1. GET /api/v1/system/telemetry/live returns mocked hardware metrics with strict CSP
        fake_ps = _make_fake_psutil(cpu_pct=21.0, ram_used_gb=12.0, ram_total_gb=32.0, ram_pct=37.5)
        with monkeypatch.context() as mp:
            mp.setattr(
                pc_health_readonly,
                "_run_windowless_readonly",
                lambda _cmd, timeout=1.5: (0, "RTX 4060, 33, 4096, 8192, 61\n", ""),
            )
            mp.setattr(pc_health_readonly, "psutil", fake_ps)
            st_tel, tel_body, tel_hdrs = _http_json(f"{base}/api/v1/system/telemetry/live")
        assert st_tel == 200
        assert tel_body["gpu_percent"] == 33.0
        assert tel_body["gpu_temp_c"] == 61.0
        assert tel_body["vram_used_gb"] == pytest.approx(4.0, abs=0.05)
        assert tel_body["vram_total_gb"] == pytest.approx(8.0, abs=0.05)
        assert tel_body["cpu_percent"] == 21.0
        assert "default-src 'self'" in tel_hdrs.get("Content-Security-Policy", "")

        # Create two distinct owners for strict isolation testing
        owner_a = backend.security_sessions.create_session(role="owner", actor="owner_alpha")
        owner_b = backend.security_sessions.create_session(role="owner", actor="owner_beta")

        def _hdr(sess_obj: dict[str, Any]) -> dict[str, str]:
            return {
                "Cookie": f"reyai_sid={sess_obj['sid']}",
                "X-REYAI-CSRF": sess_obj["csrf_token"],
                "Origin": base,
            }

        def _sync_csrf(sess_obj: dict[str, Any], resp_hdrs: dict[str, str]) -> None:
            nxt = resp_hdrs.get("X-REYAI-CSRF") or resp_hdrs.get("x-reyai-csrf")
            if nxt:
                sess_obj["csrf_token"] = nxt

        # 2. /api/v1/chat returns ttft_ms, tokens_per_sec, context_used_tokens, context_max_tokens
        st_c, chat_body, c_hdrs = _http_json(
            f"{base}/api/v1/chat",
            method="POST",
            body={"message": "Merhaba kısa yanıt ver"},
            headers=_hdr(owner_a),
        )
        _sync_csrf(owner_a, c_hdrs)
        assert st_c == 200
        assert isinstance(chat_body["ttft_ms"], (int, float)) and chat_body["ttft_ms"] >= 0
        assert isinstance(chat_body["tokens_per_sec"], (int, float)) and chat_body["tokens_per_sec"] > 0
        assert isinstance(chat_body["context_used_tokens"], int) and chat_body["context_used_tokens"] > 0
        assert isinstance(chat_body["context_max_tokens"], int) and chat_body["context_max_tokens"] >= 8192

        # 3. /api/v1/chat/stream SSE done returns speed + context metadata and persists them in session
        st_s1, evs1, s1_hdrs = _http_sse(
            f"{base}/api/v1/chat/stream",
            body={"message": "Birinci soru nedir?"},
            headers=_hdr(owner_a),
        )
        _sync_csrf(owner_a, s1_hdrs)
        assert st_s1 == 200
        done1 = [e for e in evs1 if e.get("type") == "done"][-1]
        sid = done1["session_id"]
        msg1_user_id = done1["user_message_id"]
        msg1_asst_id = done1["assistant_message_id"]
        assert sid and msg1_user_id and msg1_asst_id
        assert isinstance(done1["ttft_ms"], (int, float)) and done1["ttft_ms"] >= 0
        assert isinstance(done1["tokens_per_sec"], (int, float)) and done1["tokens_per_sec"] > 0
        assert isinstance(done1["context_used_tokens"], int) and done1["context_used_tokens"] > 0
        assert isinstance(done1["context_max_tokens"], int) and done1["context_max_tokens"] >= 8192

        # Send a second turn in the same session so we can verify truncation after editing turn 1
        st_s2, evs2, s2_hdrs = _http_sse(
            f"{base}/api/v1/chat/stream",
            body={"message": "İkinci soru devamı", "session_id": sid},
            headers=_hdr(owner_a),
        )
        _sync_csrf(owner_a, s2_hdrs)
        assert st_s2 == 200
        done2 = [e for e in evs2 if e.get("type") == "done"][-1]
        assert done2["session_id"] == sid

        st_get, sess_data, _ = _http_json(
            f"{base}/api/v1/chat/sessions/{sid}",
            headers={"Cookie": f"reyai_sid={owner_a['sid']}"},
        )
        assert st_get == 200
        assert len(sess_data["session"]["messages"]) == 4
        assert sess_data["session"]["context_used_tokens"] > 0
        assert sess_data["session"]["last_tokens_per_sec"] > 0
        assert sess_data["session"]["messages"][1]["tokens_per_sec"] > 0

        # 4. Cross-owner PATCH is rejected (404 RESOURCE_NOT_FOUND)
        st_x, x_body, x_hdrs = _http_json(
            f"{base}/api/v1/chat/sessions/{sid}/messages/{msg1_user_id}",
            method="PATCH",
            body={"content": "Yetkisiz düzenleme"},
            headers=_hdr(owner_b),
        )
        _sync_csrf(owner_b, x_hdrs)
        assert st_x == 404
        assert x_body["error_code"] == "RESOURCE_NOT_FOUND"

        # 5. Editing an assistant message is rejected (400 BAD_REQUEST)
        st_asst, _, a_hdrs = _http_json(
            f"{base}/api/v1/chat/sessions/{sid}/messages/{msg1_asst_id}",
            method="PATCH",
            body={"content": "Asistanı düzenle"},
            headers=_hdr(owner_a),
        )
        _sync_csrf(owner_a, a_hdrs)
        assert st_asst == 400

        # 6. Owner A edits message 1 -> messages 2, 3, 4 are truncated cleanly
        st_edit, edit_body, e_hdrs = _http_json(
            f"{base}/api/v1/chat/sessions/{sid}/messages/{msg1_user_id}",
            method="PATCH",
            body={"content": "Düzenlenmiş birinci soru"},
            headers=_hdr(owner_a),
        )
        _sync_csrf(owner_a, e_hdrs)
        assert st_edit == 200
        assert edit_body["ok"] is True
        assert edit_body["edited_message_id"] == msg1_user_id
        assert edit_body["truncated_count"] == 3
        msgs_after = edit_body["session"]["messages"]
        assert len(msgs_after) == 1
        assert msgs_after[0]["message_id"] == msg1_user_id
        assert msgs_after[0]["content"] == "Düzenlenmiş birinci soru"

        # 7. Regenerating after edit appends the new assistant reply without duplicating the user message
        st_regen, evs_regen, r_hdrs = _http_sse(
            f"{base}/api/v1/chat/stream",
            body={
                "message": "Düzenlenmiş birinci soru",
                "session_id": sid,
                "history": [],
                "regenerate": True,
            },
            headers=_hdr(owner_a),
        )
        _sync_csrf(owner_a, r_hdrs)
        assert st_regen == 200
        st_get2, sess_after_regen, _ = _http_json(
            f"{base}/api/v1/chat/sessions/{sid}",
            headers={"Cookie": f"reyai_sid={owner_a['sid']}"},
        )
        assert st_get2 == 200
        final_msgs = sess_after_regen["session"]["messages"]
        assert len(final_msgs) == 2
        assert final_msgs[0]["role"] == "user"
        assert final_msgs[0]["content"] == "Düzenlenmiş birinci soru"
        assert final_msgs[1]["role"] == "assistant"
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_lmstudio_client_stream_parses_llama_cpp_timings_and_usage(monkeypatch: Any) -> None:
    sse_payload = (
        b'data: {"choices":[{"delta":{"content":"Merhaba "}}]}\n\n'
        b'data: {"choices":[{"delta":{"content":"dunya!"}}],"usage":{"prompt_tokens":120,"completion_tokens":30,"total_tokens":150},"timings":{"prompt_ms":145.5,"predicted_per_second":44.2}}\n\n'
        b"data: [DONE]\n\n"
    )

    class _FakeResp:
        def __init__(self, body: bytes) -> None:
            self._lines = body.splitlines(keepends=True)

        def __enter__(self) -> "_FakeResp":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def __iter__(self):
            return iter(self._lines)

    class _FakeOpener:
        def open(self, req: urllib.request.Request, timeout: float = 10.0) -> _FakeResp:
            return _FakeResp(sse_payload)

    with monkeypatch.context() as mp:
        mp.setattr(urllib.request, "build_opener", lambda *args, **kwargs: _FakeOpener())
        client = LMStudioClient(base_url="http://127.0.0.1:1235/v1/chat/completions", model="qwen3.5-9b")
        evs = list(client.iter_generate_stream("Selam"))

    done = [e for e in evs if e.get("type") == "done"][-1]
    assert done["usage"]["prompt_tokens"] == 120
    assert done["usage"]["completion_tokens"] == 30
    assert done["usage"]["total_tokens"] == 150
    assert done["metrics"]["tokens_per_sec"] == 44.2
    assert isinstance(done["metrics"]["ttft_ms"], float) and done["metrics"]["ttft_ms"] >= 0.0


def test_chat_store_edit_rejects_secrets_and_cross_owner(tmp_path: Path) -> None:
    es = EmergencyStopController(state_path=tmp_path / "es.json")
    store = ChatSessionStore(tmp_path / "chat.sqlite", emergency_stop=es)
    try:
        s = store.create_session(owner_id="alice")
        m1 = store.append_message(session_id=s["session_id"], owner_id="alice", role="user", content="Soru 1")
        store.append_message(session_id=s["session_id"], owner_id="alice", role="assistant", content="Yanıt 1")
        with pytest.raises(KeyError):
            store.edit_message_and_truncate(
                session_id=s["session_id"],
                message_id=m1["message_id"],
                owner_id="bob",
                new_content="Çalma",
            )
        with pytest.raises(Exception):
            store.edit_message_and_truncate(
                session_id=s["session_id"],
                message_id=m1["message_id"],
                owner_id="alice",
                new_content="Anahtarım sk-proj-1234567890abcdefghijklmnop",
            )
    finally:
        store.close()


def test_ui_zero_innerhtml_strict_csp_sw_cache_and_new_controls() -> None:
    ui_dir = Path(__file__).resolve().parent.parent / "ui"
    forbidden_re = re.compile(r"(\.innerHTML|\.outerHTML|\.insertAdjacentHTML|document\.write\s*\(|\beval\s*\()")
    for p in list(ui_dir.rglob("*.js")) + list(ui_dir.rglob("*.html")):
        txt = p.read_text(encoding="utf-8")
        assert forbidden_re.search(txt) is None, f"Forbidden DOM injection sink found in {p.name}"

    index_html = (ui_dir / "index.html").read_text(encoding="utf-8")
    for required_id in (
        'id="btn-telemetry-toggle"',
        'id="live-telemetry-strip"',
        'id="btn-top-vram-release"',
        'id="dock-context-indicator"',
        'id="dock-context-text"',
        'id="cmd-palette-dialog"',
        'id="cmd-palette-input"',
        'id="cmd-palette-list"',
    ):
        assert required_id in index_html

    sw_js = (ui_dir / "sw.js").read_text(encoding="utf-8")
    assert 'CACHE_NAME = "reyai-desktop-v20"' in sw_js

    # Modern desktop UI design system & 60 FPS performance contracts
    tokens_css = (ui_dir / "design_system" / "tokens.css").read_text(encoding="utf-8")
    styles_css = (ui_dir / "styles.css").read_text(encoding="utf-8")
    app_js = (ui_dir / "app.js").read_text(encoding="utf-8")

    for tok in ("-apple-system", "#F5F5F7", "#141416", 'data-accent="mor"', 'data-accent="blue"', 'data-accent="graphite"'):
        assert tok in tokens_css
    for tok in (
        "max-width: 780px",
        "content-visibility: auto",
        "contain-intrinsic-size: auto 120px",
        "tabular-nums",
        "backdrop-filter: blur(20px) saturate(180%)",
        ".cmd-palette-kbd",
    ):
        assert tok in styles_css
    for tok in (
        "requestAnimationFrame",
        "scheduleLiveDomFlush",
        "isNearChatBottom",
        "reyai_accent_color",
        "Safir Mavi",
        "Grafit",
        "Mor Reyhan",
        "msg-history-deferred",
    ):
        assert tok in app_js
    assert "Apple Mavisi" not in app_js
    assert "Apple Mavisi" not in tokens_css

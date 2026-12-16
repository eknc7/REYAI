"""Comprehensive offline unit & regression tests for:
- UI Simplification (top bar, removed info banner, compact mode popover, Safir Mavi, user edit contrast)
- Select & Ask ("Seç ve Sor") + Quote Chip
- REYAI v1.5 features:
  1. / Slash Commands
  2. Automatic Context Compaction (/api/v1/chat/sessions/<id>/compact)
  3. Local Persistent Memory SQLite + /api/v1/memory CRUD + system prompt injection
  4. Session Fork (/api/v1/chat/sessions/<id>/fork) & Markdown Export
  5. Screen Snip & Ask (/api/v1/system/screen-snip)
  6. Automatic Watch Folder (watch_folder.py + /api/v1/rag/watch-folders)
  7. System Tray & Non-Admin Global Hotkey (Alt + Space) with graceful fallback
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import re
import shutil
import subprocess
import threading
import time
import types
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

import reyai_launcher
import reyai_tray
from chat_store import ChatSessionStore
from emergency_stop import EmergencyStopController, EmergencyStopError
from llm_interface import MockLLMClient
from personal_knowledge import PersonalKnowledgeEngine
from privacy_policy import OperatingMode, PrivacyPolicyEngine
from reyai_ui_server import EndpointRateLimiter, ReyaiHTTPServer, ReyaiUIBackend
from server.screen_snip import capture_screen_snip
from watch_folder import WatchFolderManager

# Minimal valid 1x1 PNG bytes
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
)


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


class _StubHW:
    def collect_raw_metrics(self, *, disk_path: Any = ".") -> dict[str, Any]:
        return {
            "cpu_percent": 14.0,
            "cpu_cores": 8,
            "ram_total_mb": 32768.0,
            "ram_available_mb": 24000.0,
            "ram_used_percent": 26.0,
            "disk_free_gb": 180.0,
            "disk_free_percent": 48.0,
            "gpu_name": "Mock RTX 4060",
            "gpu_vram_total_mb": 8192.0,
            "gpu_vram_used_mb": 400.0,
            "gpu_utilization_percent": 4.0,
            "loaded_models": ("qwen3.5-mock",),
        }


class _CapturingMockLLM(MockLLMClient):
    """Mock LLM client that captures system prompts sent during chat calls."""

    def __init__(self, *, model: str = "qwen3.5-mock", default_response: str = "Özet yanıt hazır.") -> None:
        super().__init__(model=model, default_response=default_response)
        self.captured_system_prompts: list[str] = []

    def generate(self, prompt: str, *, system_prompt: str | None = None, **kwargs: Any) -> Any:
        if system_prompt:
            self.captured_system_prompts.append(str(system_prompt))
        return super().generate(prompt, system_prompt=system_prompt, **kwargs)


def _start_test_server(tmp_path: Path, llm_client: Any | None = None) -> tuple[ReyaiHTTPServer, ReyaiUIBackend, str]:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    es = EmergencyStopController(state_path=tmp_path / "state" / "emergency_stop.json")
    mock_llm = llm_client or _CapturingMockLLM()
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        pc_health_provider=_StubHW(),
        llm_client=mock_llm,
        emergency_stop=es,
        rate_limiter=EndpointRateLimiter({"login": (100, 60.0), "challenge": (100, 60.0), "mutation": (500, 60.0)}),
    )
    for pname in ("llama_server", "ollama"):
        prov = backend.model_gateway._providers.get(pname)
        if prov is not None:
            prov._available_override = False  # type: ignore[attr-defined]
    server = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=repo_root / "ui")
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    return server, backend, base


def _make_owner_client(backend: ReyaiUIBackend, base: str, actor: str) -> Any:
    sess = backend.security_sessions.create_session(role="owner", actor=actor)
    hdr = {
        "Cookie": f"reyai_sid={sess['sid']}",
        "X-REYAI-CSRF": sess["csrf_token"],
        "Origin": base,
    }

    def req(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        st, data, resp_hdrs = _http_json(f"{base}{path}", method=method, body=body, headers=hdr)
        nxt = resp_hdrs.get("X-REYAI-CSRF") or resp_hdrs.get("x-reyai-csrf")
        if nxt:
            hdr["X-REYAI-CSRF"] = nxt
        return st, data

    return req


# =========================================================================
# 1. UI Simplification, Naming, Contrast, Select & Ask, Slash, Zero-innerHTML
# =========================================================================
def test_ui_simplification_safir_mavi_contrast_select_ask_and_v15_contracts() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    ui_dir = repo_root / "ui"
    index_html = (ui_dir / "index.html").read_text(encoding="utf-8")
    app_js = (ui_dir / "app.js").read_text(encoding="utf-8")
    styles_css = (ui_dir / "styles.css").read_text(encoding="utf-8")
    tokens_css = (ui_dir / "design_system" / "tokens.css").read_text(encoding="utf-8")
    sw_js = (ui_dir / "sw.js").read_text(encoding="utf-8")

    # Zero innerHTML / dangerous DOM injection sinks across all UI files
    forbidden_re = re.compile(r"(\.innerHTML|\.outerHTML|\.insertAdjacentHTML|document\.write\s*\(|\beval\s*\()")
    for p in list(ui_dir.rglob("*.js")) + list(ui_dir.rglob("*.html")):
        assert forbidden_re.search(p.read_text(encoding="utf-8")) is None, f"Forbidden DOM sink in {p.name}"

    # Top bar simplified: removed search input, security-pill, separate models button, top-bar accent button
    for removed_id in ('id="global-cmd"', 'id="security-pill"', 'id="btn-models-advisor"', 'id="btn-accent-toggle"'):
        assert removed_id not in index_html

    # Top bar keeps ONLY: clickable #top-model-pill, VRAM release, Theme toggle, Telemetry toggle
    for kept_id in (
        'id="top-model-pill"',
        'id="btn-top-vram-release"',
        'id="btn-theme-toggle"',
        'id="btn-telemetry-toggle"',
    ):
        assert kept_id in index_html
    assert '<button' in index_html and 'id="top-model-pill"' in index_html

    # Removed chat info banner and removed 6-mode toolbar strip above composer
    assert 'id="mode-switcher-bar"' not in index_html
    assert 'id="active-mode-banner"' not in app_js

    # Mode popover + Select & Ask + Quote Chip + Slash popover + Context compact + Screen snip
    for required_id in (
        'id="mode-popover"',
        'id="dock-mode-pill"',
        'id="selection-ask-btn"',
        'id="dock-quote-chip"',
        'id="slash-cmd-popover"',
        'id="btn-compact-context"',
        'id="btn-dock-screen-snip"',
    ):
        assert required_id in index_html

    # "Apple Mavisi" -> "Safir Mavi" everywhere
    assert "Safir Mavi" in app_js
    assert "Safir Mavi" in tokens_css
    assert "Apple Mavisi" not in app_js
    assert "Apple Mavisi" not in tokens_css
    assert "Apple Mavisi" not in index_html

    # High-contrast user bubble Edit button CSS
    assert ".btn-edit-user-msg" in styles_css
    assert "color: #FFFFFF;" in styles_css

    # All v1.5 JS contracts present
    for expected in (
        "SLASH_COMMANDS",
        "/özetle",
        "/kod",
        "/ingilizce",
        "/hata-ayıkla",
        "/sadeleştir",
        "updateSelectionAskButton",
        "setQuotedSelection",
        "buildQuotedPrompt",
        "compactCurrentSession",
        "/compact",
        "forkSessionAtMessage",
        "/fork",
        "exportChatSessionAsMarkdown",
        "Sohbeti Markdown (.md) Olarak İndir",
        "triggerScreenSnip",
        "/api/v1/system/screen-snip",
        "settings-memory-card",
        "Yerel Hafıza",
        "/api/v1/memory",
        "watch-folders-card",
        "İzlenen Klasörler",
        "/api/v1/rag/watch-folders",
        "Dallandır",
    ):
        assert expected in app_js

    # Service Worker cache version bumped cleanly
    assert 'CACHE_NAME = "reyai-desktop-v20"' in sw_js


def test_js_helpers_select_ask_slash_and_markdown_export_via_node() -> None:
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node executable not available")
    repo_root = Path(__file__).resolve().parent.parent
    app_js = (repo_root / "ui" / "app.js").read_text(encoding="utf-8")

    # Syntax-check all UI JS files via `node --check`
    for js_file in (repo_root / "ui").rglob("*.js"):
        proc = subprocess.run(
            [node_bin, "--check", str(js_file)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, f"Syntax error in {js_file}: {proc.stderr}"

    # Extract pure helper functions from app.js and execute deterministic behavioral tests in Node
    script = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8");

function extractFn(name) {
  const idx = src.indexOf("function " + name + "(");
  if (idx < 0) throw new Error("Missing function " + name);
  let depth = 0, started = false, end = idx;
  for (let i = idx; i < src.length; i++) {
    if (src[i] === "{") { depth++; started = true; }
    else if (src[i] === "}") {
      depth--;
      if (started && depth === 0) { end = i + 1; break; }
    }
  }
  return src.slice(idx, end);
}

const slashStart = src.indexOf("const SLASH_COMMANDS = [");
const slashEnd = src.indexOf("];", slashStart) + 2;
const slashSrc = src.slice(slashStart, slashEnd);

const bundle = [
  slashSrc,
  extractFn("formatQuotePreview"),
  extractFn("buildQuotedPrompt"),
  extractFn("foldTurkishForMatch"),
  extractFn("formatFullChatAsMarkdown"),
  `
  // 1. Quote preview truncates >120 chars cleanly
  const longText = "A".repeat(150);
  const preview = formatQuotePreview(longText, 120);
  if (preview.length !== 123 || !preview.endsWith("...")) throw new Error("Bad preview: " + preview.length);

  // 2. Quoted prompt wraps selected text cleanly
  const prompt = buildQuotedPrompt("Önemli madde 4", "Bunu açıkla");
  if (!prompt.includes("Şu bölüm hakkında:") || !prompt.includes("> Önemli madde 4") || !prompt.includes("Bunu açıkla")) {
    throw new Error("Bad quoted prompt: " + prompt);
  }

  // 3. Turkish-aware slash filtering matches /ozet -> /özetle and /hata -> /hata-ayıkla
  const m1 = SLASH_COMMANDS.filter((c) => foldTurkishForMatch(c.cmd).includes(foldTurkishForMatch("/ozet")));
  if (m1.length !== 1 || m1[0].cmd !== "/özetle") throw new Error("Slash Turkish filter failed");
  const m2 = SLASH_COMMANDS.filter((c) => foldTurkishForMatch(c.cmd).includes(foldTurkishForMatch("/hata")));
  if (m2.length !== 1 || m2[0].cmd !== "/hata-ayıkla") throw new Error("Slash hata filter failed");
  if (SLASH_COMMANDS.length !== 5) throw new Error("Expected 5 built-in slash commands");

  // 4. Full session Markdown export format
  const md = formatFullChatAsMarkdown("Test Sohbeti", [
    { role: "user", content: "Merhaba" },
    { role: "assistant", content: "Selam, nasıl yardımcı olabilirim?" }
  ], "2026-12-17 02:00");
  if (!md.includes("# Test Sohbeti") || !md.includes("## Kullanıcı") || !md.includes("## REYAI")) {
    throw new Error("Bad markdown export: " + md);
  }
  console.log("NODE_HELPERS_OK");
  `
].join("\n\n");

const run = new Function(bundle);
run();
"""
    proc = subprocess.run(
        [node_bin, "-e", script, str(repo_root / "ui" / "app.js")],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert "NODE_HELPERS_OK" in proc.stdout


# =========================================================================
# 2. Local Persistent Memory, Context Compaction & Session Fork (HTTP API)
# =========================================================================
def test_http_local_memory_context_compaction_and_session_fork(tmp_path: Path) -> None:
    mock_llm = _CapturingMockLLM(default_response="Kompakt yanıt üretildi.")
    server, backend, base = _start_test_server(tmp_path, llm_client=mock_llm)
    try:
        req_a = _make_owner_client(backend, base, "owner_alpha")
        req_b = _make_owner_client(backend, base, "owner_beta")

        # --- Local Persistent Memory CRUD + Owner Isolation + Secret Blocking ---
        st_add1, m1 = req_a("POST", "/api/v1/memory", {"content": "Yanıtları kısa ve Türkçe ver."})
        assert st_add1 == 201 and m1["ok"] is True
        mem1_id = m1["memory"]["id"]
        assert m1["memory"]["enabled"] is True

        st_add2, m2 = req_a("POST", "/api/v1/memory", {"content": "Python kodunda tip belirtisi kullan.", "enabled": False})
        assert st_add2 == 201
        mem2_id = m2["memory"]["id"]

        # Secret rejected fail-closed
        st_sec, _ = req_a("POST", "/api/v1/memory", {"content": "API key sk-proj-1234567890abcdefghijklmnop"})
        assert st_sec == 403

        # GET /api/v1/memory preserves legacy fields AND returns owner's user_memories
        st_list_a, list_a = req_a("GET", "/api/v1/memory")
        assert st_list_a == 200
        assert "records" in list_a and "layered_count" in list_a
        assert list_a["memories_count"] == 2

        # Owner B sees 0 memories from Owner A and cannot PATCH/DELETE them
        st_list_b, list_b = req_b("GET", "/api/v1/memory")
        assert st_list_b == 200 and list_b["memories"] == []
        st_xpatch, _ = req_b("PATCH", f"/api/v1/memory/{mem1_id}", {"enabled": False})
        assert st_xpatch == 404
        st_xdel, _ = req_b("DELETE", f"/api/v1/memory/{mem1_id}", {})
        assert st_xdel == 404

        # Chat request automatically injects ONLY enabled memory into system prompt
        st_chat, _ = req_a("POST", "/api/v1/chat", {"message": "Merhaba test", "enable_tools": False})
        assert st_chat == 200
        assert mock_llm.captured_system_prompts
        last_sys = mock_llm.captured_system_prompts[-1]
        assert "Yanıtları kısa ve Türkçe ver." in last_sys
        assert "Python kodunda tip belirtisi kullan." not in last_sys

        # Toggle enabled via PATCH and delete via DELETE
        st_p, p_data = req_a("PATCH", f"/api/v1/memory/{mem2_id}", {"enabled": True})
        assert st_p == 200 and p_data["memory"]["enabled"] is True
        st_d, d_data = req_a("DELETE", f"/api/v1/memory/{mem1_id}", {})
        assert st_d == 200 and d_data["deleted"] is True

        # --- Context Compaction ---
        st_cs, cs = req_a("POST", "/api/v1/chat/sessions", {"title": "Uzun Sohbet"})
        assert st_cs == 201
        sid = cs["session"]["session_id"]
        msg_ids: list[str] = []
        for idx in range(1, 5):
            um = backend.chat_store.append_message(
                session_id=sid, owner_id="owner_alpha", role="user", content=f"Kullanıcı mesajı {idx}"
            )
            am = backend.chat_store.append_message(
                session_id=sid, owner_id="owner_alpha", role="assistant", content=f"Asistan yanıtı {idx}"
            )
            msg_ids.extend([um["message_id"], am["message_id"]])

        # Cross-owner compact rejected (404)
        st_xcmp, _ = req_b("POST", f"/api/v1/chat/sessions/{sid}/compact", {"keep_recent": 4, "use_llm": False})
        assert st_xcmp == 404

        # Owner compacts 8 messages keeping last 4 (deterministic summarizer)
        st_cmp, cmp_data = req_a("POST", f"/api/v1/chat/sessions/{sid}/compact", {"keep_recent": 4, "use_llm": False})
        assert st_cmp == 200
        assert cmp_data["ok"] is True
        assert cmp_data["compacted"] is True
        assert cmp_data["compacted_count"] == 4
        assert cmp_data["kept_count"] == 4
        assert "Kullanıcı mesajı 1" in cmp_data["summary"]
        assert len(cmp_data["session"]["messages"]) == 4
        assert cmp_data["session"]["summary"] == cmp_data["summary"]

        # Compacting again when already <= keep_recent is a clean no-op
        st_cmp2, cmp2 = req_a("POST", f"/api/v1/chat/sessions/{sid}/compact", {"keep_recent": 4, "use_llm": False})
        assert st_cmp2 == 200 and cmp2["compacted"] is False

        # --- Session Fork ---
        target_mid = cmp_data["session"]["messages"][1]["message_id"]
        # Cross-owner fork rejected
        st_xfork, _ = req_b("POST", f"/api/v1/chat/sessions/{sid}/fork", {"message_id": target_mid})
        assert st_xfork == 404

        st_fork, fork_data = req_a("POST", f"/api/v1/chat/sessions/{sid}/fork", {"message_id": target_mid})
        assert st_fork == 201
        assert fork_data["ok"] is True
        assert fork_data["copied_count"] == 2
        forked_sess = fork_data["session"]
        assert forked_sess["session_id"] != sid
        assert forked_sess["title"].endswith("(Dal)")
        assert len(forked_sess["messages"]) == 2
        assert forked_sess["messages"][0]["content"] == "Kullanıcı mesajı 3"
        assert forked_sess["messages"][1]["content"] == "Asistan yanıtı 3"

        # Original session remains untouched (4 messages)
        st_orig, orig_data = req_a("GET", f"/api/v1/chat/sessions/{sid}")
        assert st_orig == 200 and len(orig_data["session"]["messages"]) == 4
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


# =========================================================================
# 3. Screen Snip & Ask (Unit + HTTP API, Headless Mocked)
# =========================================================================
def test_screen_snip_unit_and_http_endpoint(tmp_path: Path) -> None:
    # 1. Cancelled via Esc -> cancelled=True cleanly
    res_cancel = capture_screen_snip(selector_fn=lambda: None)
    assert res_cancel == {"ok": True, "cancelled": True}

    # 2. Valid capture returns Vision-ready PNG data URL
    res_ok = capture_screen_snip(
        selector_fn=lambda: (10, 20, 110, 120),
        grab_fn=lambda bbox: (_TINY_PNG, bbox[2] - bbox[0], bbox[3] - bbox[1]),
    )
    assert res_ok["ok"] is True
    assert res_ok["cancelled"] is False
    assert res_ok["mime_type"] == "image/png"
    assert res_ok["width"] == 100 and res_ok["height"] == 100
    assert res_ok["data_url"].startswith("data:image/png;base64,")

    # 3. HTTP endpoint with mocked backend._screen_snip_fn
    server, backend, base = _start_test_server(tmp_path)
    try:
        req_a = _make_owner_client(backend, base, "snip_owner")
        backend._screen_snip_fn = lambda: res_ok
        st_s, data_s = req_a("POST", "/api/v1/system/screen-snip", {})
        assert st_s == 200
        assert data_s["cancelled"] is False
        assert data_s["data_url"].startswith("data:image/png;base64,")

        backend._screen_snip_fn = lambda: {"ok": True, "cancelled": True}
        st_c, data_c = req_a("POST", "/api/v1/system/screen-snip", {})
        assert st_c == 200 and data_c["cancelled"] is True

        # Kill switch blocks fail-closed
        backend.emergency_stop.activate_kill_switch("test")
        st_blk, _ = req_a("POST", "/api/v1/system/screen-snip", {})
        assert st_blk == 423
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


# =========================================================================
# 4. Automatic Watch Folder (0 MB VRAM RAG, Polling + Debounce + HTTP API)
# =========================================================================
def test_watch_folder_indexing_updates_deletions_security_and_http_api(tmp_path: Path) -> None:
    watch_dir = tmp_path / "watched_notes"
    watch_dir.mkdir(parents=True, exist_ok=True)
    f_md = watch_dir / "proje_notu.md"
    f_py = watch_dir / "ornek.py"
    f_ignored = watch_dir / "ignore.exe"
    f_md.write_text("# REYAI Notu\nProje teslim tarihi 25 Aralık olarak belirlendi.", encoding="utf-8")
    f_py.write_text("def topla(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    f_ignored.write_bytes(b"MZ\x90\x00binary")

    server, backend, base = _start_test_server(tmp_path)
    try:
        req_a = _make_owner_client(backend, base, "wf_owner_a")
        req_b = _make_owner_client(backend, base, "wf_owner_b")

        # 1. Forbidden OS system directory rejected fail-closed (403)
        sys_dir = r"C:\Windows" if os.name == "nt" else "/etc"
        if Path(sys_dir).exists():
            st_sys, _ = req_a("POST", "/api/v1/rag/watch-folders", {"path": sys_dir})
            assert st_sys == 403

        # 2. Add valid folder -> immediately indexes .md & .py, skips .exe
        st_add, add_res = req_a("POST", "/api/v1/rag/watch-folders", {"path": str(watch_dir)})
        assert st_add == 201
        fid = add_res["folder"]["folder_id"]
        assert add_res["folder"]["indexed_count"] == 2
        assert add_res["folder"]["last_indexed_at"] is not None

        # Verify RAG search finds indexed content for owner_a (and NOT owner_b)
        sr_a = backend.knowledge_engine.search("teslim tarihi 25 Aralık", owner_id="wf_owner_a")
        assert len(sr_a["hits"]) >= 1
        sr_b = backend.knowledge_engine.search("teslim tarihi 25 Aralık", owner_id="wf_owner_b")
        assert sr_b["hits"] == []

        # 3. Modify file -> incremental scan updates index
        time.sleep(0.05)
        f_md.write_text("# REYAI Notu\nYeni teslim tarihi 30 Ocak olarak güncellendi.", encoding="utf-8")
        scan_mod = backend.watch_folders.scan_once(owner_id="wf_owner_a", folder_id=fid, bypass_debounce=True)
        assert scan_mod["indexed"] == 1
        sr_updated = backend.knowledge_engine.search("30 Ocak güncellendi", owner_id="wf_owner_a")
        assert len(sr_updated["hits"]) >= 1

        # 4. Delete file from disk -> incremental scan removes it from RAG index
        f_py.unlink()
        scan_del = backend.watch_folders.scan_once(owner_id="wf_owner_a", folder_id=fid, bypass_debounce=True)
        assert scan_del["removed"] == 1
        st_list, list_res = req_a("GET", "/api/v1/rag/watch-folders")
        assert st_list == 200 and list_res["folders"][0]["indexed_count"] == 1

        # 5. Pause & Resume via PATCH; cross-owner blocked (404)
        st_xp, _ = req_b("PATCH", f"/api/v1/rag/watch-folders/{fid}", {"enabled": False})
        assert st_xp == 404
        st_pause, pause_res = req_a("PATCH", f"/api/v1/rag/watch-folders/{fid}", {"enabled": False})
        assert st_pause == 200 and pause_res["folder"]["enabled"] is False
        st_resume, resume_res = req_a("PATCH", f"/api/v1/rag/watch-folders/{fid}", {"enabled": True, "rescan": True})
        assert st_resume == 200 and resume_res["folder"]["enabled"] is True

        # 6. Delete watch folder via DELETE
        st_del, del_res = req_a("DELETE", f"/api/v1/rag/watch-folders/{fid}", {"remove_indexed_docs": True})
        assert st_del == 200 and del_res["deleted"] is True and del_res["removed_docs"] == 1
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


# =========================================================================
# 5. System Tray & Non-Admin Global Hotkey (Alt + Space) + Fallback
# =========================================================================
def test_system_tray_and_global_hotkey_mocked_and_fallback(tmp_path: Path, monkeypatch: Any) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    req_txt = (repo_root / "requirements.txt").read_text(encoding="utf-8")
    assert "pystray" in req_txt
    assert "Pillow" in req_txt

    # 1. Exact 3 required tray menu labels
    assert reyai_tray.TRAY_MENU_LABELS == ("REYAI'yi Aç", "VRAM Boşalt", "Çıkış")

    # 2. Mock Win32 GlobalHotkeyListener (RegisterHotKey -> WM_HOTKEY -> UnregisterHotKey)
    reg_calls: list[tuple[Any, ...]] = []
    unreg_calls: list[tuple[Any, ...]] = []
    activated = threading.Event()

    class _FakeUser32:
        def __init__(self) -> None:
            self._calls = 0

        def RegisterHotKey(self, hwnd: Any, hid: int, mods: int, vk: int) -> int:
            reg_calls.append((hwnd, hid, mods, vk))
            return 1

        def GetMessageW(self, msg_ptr: Any, _hwnd: Any, _min: int, _max: int) -> int:
            self._calls += 1
            if self._calls == 1:
                msg_obj = ctypes.cast(msg_ptr, ctypes.POINTER(reyai_tray._MSG)).contents
                msg_obj.message = reyai_tray.WM_HOTKEY
                msg_obj.wParam = reyai_tray.HOTKEY_ID
                return 1
            return 0  # WM_QUIT

        def UnregisterHotKey(self, hwnd: Any, hid: int) -> int:
            unreg_calls.append((hwnd, hid))
            return 1

        def PostThreadMessageW(self, _tid: int, _msg: int, _w: int, _l: int) -> int:
            return 1

    class _FakeKernel32:
        def GetCurrentThreadId(self) -> int:
            return 12345

    listener = reyai_tray.GlobalHotkeyListener(
        on_activate=lambda: activated.set(),
        user32=_FakeUser32(),
        kernel32=_FakeKernel32(),
    )
    assert listener.start(wait_timeout=2.0) is True
    assert activated.wait(timeout=2.0) is True
    listener.stop()
    assert reg_calls == [(None, reyai_tray.HOTKEY_ID, reyai_tray.MOD_ALT | reyai_tray.MOD_NOREPEAT, reyai_tray.VK_SPACE)]
    assert unreg_calls == [(None, reyai_tray.HOTKEY_ID)]

    # 3. bring_reyai_to_front focuses existing window first, else opens browser window
    opened_urls: list[str] = []
    assert reyai_tray.bring_reyai_to_front(focus_fn=lambda: True, open_window_fn=opened_urls.append) == "focused"
    assert opened_urls == []
    assert reyai_tray.bring_reyai_to_front(focus_fn=lambda: False, open_window_fn=opened_urls.append) == "opened"
    assert opened_urls == [reyai_tray.DEFAULT_REYAI_URL]

    # 4. Mock pystray + Pillow tray menu build & action dispatch
    captured_items: list[tuple[str, Any]] = []
    stopped_flag = {"stopped": False}

    class _FakeMenuItem:
        def __init__(self, text: str, action: Any, default: bool = False) -> None:
            self.text = text
            self.action = action
            self.default = default
            captured_items.append((text, action))

    class _FakeMenu:
        def __init__(self, *items: Any) -> None:
            self.items = items

    class _FakeIcon:
        def __init__(self, name: str, icon: Any, title: str, menu: Any) -> None:
            self.name = name
            self.menu = menu

        def run(self) -> None:
            # Simulate invoking all 3 actions
            for _lbl, fn in captured_items:
                fn(self)

        def stop(self) -> None:
            stopped_flag["stopped"] = True

    fake_pystray = types.SimpleNamespace(Menu=_FakeMenu, MenuItem=_FakeMenuItem, Icon=_FakeIcon)
    fake_pil = types.SimpleNamespace(open=lambda _p: "img_ico", new=lambda *a: "img_new")

    action_hits: list[str] = []
    tray = reyai_tray.ReyaiSystemTray(
        open_window_fn=lambda: action_hits.append("open"),
        release_vram_fn=lambda: action_hits.append("vram"),
        on_exit=lambda: action_hits.append("exit"),
        pystray_mod=fake_pystray,
        pil_image_mod=fake_pil,
        user32=_FakeUser32(),
        kernel32=_FakeKernel32(),
    )
    run_res = tray.run()
    assert run_res["ok"] is True
    assert [lbl for lbl, _ in captured_items] == ["REYAI'yi Aç", "VRAM Boşalt", "Çıkış"]
    assert set(action_hits) == {"open", "vram", "exit"}
    assert action_hits.count("vram") == 1
    assert action_hits.count("exit") == 1
    assert stopped_flag["stopped"] is True

    # 5. Graceful fallback when pystray/Pillow is missing (never crashes launcher)
    monkeypatch.setattr(reyai_tray, "is_tray_available", lambda **kwargs: False)
    fb_res = reyai_launcher.run_tray_if_requested(enable_tray=True)
    assert fb_res is not None and fb_res["fallback"] is True

    # 6. release_vram_via_api works end-to-end against local loopback test server
    server, backend, base = _start_test_server(tmp_path)
    try:
        vram_res = reyai_tray.release_vram_via_api(base_url=base)
        assert vram_res["ok"] is True
        assert vram_res["status"] == 200
    finally:
        server.shutdown()
        server.server_close()
        backend.close()

"""Offline unit tests for Vision (image upload / Ctrl+V + mmproj auto-pairing),
one-click local GGUF deletion (fail-closed + challenge), and Temperature/Context sliders."""

from __future__ import annotations

import base64
import io
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from emergency_stop import EmergencyStopController
from llm_interface import LMStudioClient, MockLLMClient, validate_chat_images
from local_runtime import LlamaServerProcessManager, list_local_gguf_files
from model_advisor import LocalModelManager
from pc_health_readonly import PCHealthSnapshot
from reyai_ui_server import EndpointRateLimiter, ReyaiHTTPServer, ReyaiUIBackend

# Valid 1x1 transparent PNG
_VALID_1X1_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\x0bIDATx\x9cc`\x00\x02\x00\x00\x05\x00\x01"
    b"\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)
_VALID_PNG_DATA_URL = "data:image/png;base64," + base64.b64encode(_VALID_1X1_PNG).decode("ascii")


class _StubHealthyHW:
    def sample(self, disk_path: Any = ".") -> PCHealthSnapshot:
        return PCHealthSnapshot(
            timestamp="2026-10-01T00:00:00Z",
            cpu_percent=10.0,
            cpu_cores=8,
            ram_total_mb=32768.0,
            ram_available_mb=24576.0,
            ram_used_percent=25.0,
            disk_free_gb=200.0,
            disk_free_percent=50.0,
            gpu_name="Mock RTX 4060",
            gpu_vram_total_mb=8192.0,
            gpu_vram_used_mb=512.0,
            gpu_utilization_percent=5.0,
            loaded_models=("qwen2.5-vl-7b",),
        )

    def collect_raw_metrics(self, disk_path: Any = ".") -> dict[str, Any]:
        return {
            "cpu_percent": 10.0,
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
            "loaded_models": ["qwen2.5-vl-7b"],
        }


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


def test_vision_image_validation_and_multimodal_chat_payload(tmp_path: Path, monkeypatch: Any) -> None:
    # 1. Valid PNG passes magic-byte & MIME validation
    res = validate_chat_images([{"name": "hata.png", "data_url": _VALID_PNG_DATA_URL}])
    assert len(res) == 1
    assert res[0]["mime_type"] == "image/png"
    assert res[0]["size_bytes"] == len(_VALID_1X1_PNG)

    # 2. Fail-closed rejections: SVG, spoofed magic bytes, >4 images, invalid base64
    with pytest.raises(ValueError):
        validate_chat_images(["data:image/svg+xml;base64," + base64.b64encode(b"<svg/>").decode("ascii")])
    with pytest.raises(ValueError, match="imzası"):
        validate_chat_images(["data:image/png;base64," + base64.b64encode(b"NOT_A_PNG").decode("ascii")])
    with pytest.raises(ValueError, match="en fazla 4"):
        validate_chat_images([_VALID_PNG_DATA_URL] * 5)
    with pytest.raises(ValueError, match="bozuk"):
        validate_chat_images(["data:image/png;base64,ABC"])

    # 3. OpenAI multimodal content array + temperature reaches LMStudioClient payload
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
                return _FakeResp(b'data: {"choices":[{"delta":{"content":"Ekranda hata yok."}}]}\n\ndata: [DONE]\n\n')
            return _FakeResp(json.dumps({"choices": [{"message": {"content": "Ekranda hata yok."}}]}).encode("utf-8"))

    with monkeypatch.context() as mp:
        mp.setattr(urllib.request, "build_opener", lambda *args, **kwargs: _FakeOpener())
        client = LMStudioClient(base_url="http://127.0.0.1:1234/v1/chat/completions", model="qwen2.5-vl-7b")
        out = client.generate("Bu hatayi coz", images=res, temperature=0.65)
    assert out == "Ekranda hata yok."
    assert sent_payloads[-1]["temperature"] == 0.65
    user_msg = sent_payloads[-1]["messages"][-1]
    assert isinstance(user_msg["content"], list)
    assert user_msg["content"][0] == {"type": "text", "text": "Bu hatayi coz"}
    assert user_msg["content"][1]["type"] == "image_url"
    assert user_msg["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")

    # 4. End-to-end /api/v1/chat/stream with image-only message (empty text -> default prompt)
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    es = EmergencyStopController(state_path=tmp_path / "state" / "emergency_stop.json")
    mock_llm = MockLLMClient(model="qwen2.5-vl-7b", default_response="Görsel incelendi.")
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
        sess = backend.security_sessions.create_session(role="owner", actor="vision_owner")
        hdr = {"Cookie": f"reyai_sid={sess['sid']}", "X-REYAI-CSRF": sess["csrf_token"], "Origin": base}
        st, evs, _ = _http_sse(
            f"{base}/api/v1/chat/stream",
            body={
                "message": "",
                "images": [{"name": "screenshot.png", "data_url": _VALID_PNG_DATA_URL}],
                "temperature": 0.45,
            },
            headers=hdr,
        )
        assert st == 200
        done_ev = [e for e in evs if e.get("type") == "done"][-1]
        assert done_ev["image_count"] == 1
        assert done_ev["temperature"] == 0.45
        assert len(mock_llm.last_images_passed) == 1
        assert mock_llm.last_temperature == 0.45
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_mmproj_auto_pair_local_delete_challenge_and_generation_settings(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    dl_dir = tmp_path / "state" / "model_downloads"
    dl_dir.mkdir(parents=True, exist_ok=True)

    vision_gguf = dl_dir / "qwen2.5-vl-7b-Q4_K_M.gguf"
    mmproj_gguf = dl_dir / "mmproj-qwen2.5-vl-F16.gguf"
    outside_gguf = tmp_path / "outside.gguf"
    vision_gguf.write_bytes(b"GGUF-VISION" * 1024)
    mmproj_gguf.write_bytes(b"GGUF-MMPROJ" * 512)
    outside_gguf.write_bytes(b"GGUF-OUTSIDE")

    # 1. Local discovery pairs mmproj automatically
    discovered = list_local_gguf_files([dl_dir], include_mmproj=False)
    assert len(discovered) == 1
    assert discovered[0]["supports_vision"] is True
    assert discovered[0]["mmproj_filename"] == "mmproj-qwen2.5-vl-F16.gguf"

    # 2. Embedded llama-server passes --mmproj and saved ctx_size
    launched_cmds: list[list[str]] = []
    running_state = {"alive": False}

    class _FakeProc:
        pid = 7777
        stderr = io.BytesIO(b"")

        def poll(self) -> int | None:
            return None if running_state["alive"] else 0

        def terminate(self) -> None:
            running_state["alive"] = False

        def wait(self, timeout: float | None = None) -> int:
            return 0

    def _popen(cmd: list[str]) -> _FakeProc:
        launched_cmds.append(list(cmd))
        running_state["alive"] = True
        return _FakeProc()

    es = EmergencyStopController(state_path=tmp_path / "state" / "emergency_stop.json")
    rt = LlamaServerProcessManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        binary_path=tmp_path / "bin" / "llama-server.exe",
        popen_factory=_popen,
        health_probe=lambda _u, _t: running_state["alive"],
        memory_probe=lambda: {"has_gpu": True, "free_vram_gb": 7.2, "total_vram_gb": 8.0, "free_ram_gb": 24.0, "total_ram_gb": 32.0},
        capability_probe=lambda _p: {"flash_attn_mode": "none"},
    )
    mgr = LocalModelManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        downloads_dir=dl_dir,
        llama_runtime=rt,
        disk_partitions_fn=lambda: [
            {
                "drive": dl_dir.anchor or "C:\\",
                "mountpoint": dl_dir.anchor or "C:\\",
                "fstype": "NTFS",
                "total_gb": 500.0,
                "free_gb": 120.0,
                "default_models_dir": str(dl_dir),
            }
        ],
    )
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        pc_health_provider=_StubHealthyHW(),
        llm_client=MockLLMClient(model="qwen2.5-vl-7b"),
        emergency_stop=es,
        model_manager=mgr,
        llama_runtime=rt,
        rate_limiter=EndpointRateLimiter({"login": (50, 60.0), "challenge": (100, 60.0), "mutation": (500, 60.0)}),
    )
    server = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=repo_root / "ui")
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        sess_o = backend.security_sessions.create_session(role="owner", actor="owner_del")
        sess_v = backend.security_sessions.create_session(role="viewer", actor="viewer_del")
        hdr_o = {"Cookie": f"reyai_sid={sess_o['sid']}", "X-REYAI-CSRF": sess_o["csrf_token"], "Origin": base}
        hdr_v = {"Cookie": f"reyai_sid={sess_v['sid']}", "X-REYAI-CSRF": sess_v["csrf_token"], "Origin": base}

        def _req(hdr: dict[str, str], method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
            st, data, h = _http_json(f"{base}{path}", method=method, body=body, headers=hdr)
            if h.get("X-REYAI-CSRF"):
                hdr["X-REYAI-CSRF"] = h["X-REYAI-CSRF"]
            return st, data

        # 3. Generation settings API (Temperature & Context sliders)
        st_g, gs = _req(hdr_o, "GET", "/api/v1/models/settings")
        assert st_g == 200
        assert gs["ctx_size"] == 8192

        assert _req(hdr_o, "POST", "/api/v1/models/settings", {"temperature": 2.5})[0] == 400
        assert _req(hdr_o, "POST", "/api/v1/models/settings", {"ctx_size": 2048})[0] == 400

        st_s, gs2 = _req(hdr_o, "POST", "/api/v1/models/settings", {"temperature": 0.75, "ctx_size": 16384})
        assert st_s == 200
        assert gs2["temperature"] == 0.75
        assert gs2["ctx_size"] == 16384

        # 4. Launch vision GGUF -> passes --mmproj AND saved --ctx-size 16384
        st_start, r_start = _req(hdr_o, "POST", "/api/v1/models/runtime/start", {"gguf_path": str(vision_gguf)})
        assert st_start == 200
        assert r_start["llama_runtime"]["vision_enabled"] is True
        assert r_start["llama_runtime"]["ctx_size"] == 16384
        assert "--mmproj" in launched_cmds[-1]
        assert str(mmproj_gguf.resolve()) in launched_cmds[-1]
        assert launched_cmds[-1][launched_cmds[-1].index("--ctx-size") + 1] == "16384"

        # 5. Delete security checks: viewer -> 403, missing challenge -> 403, outside file -> 403
        assert _req(hdr_v, "POST", "/api/v1/models/local/delete", {"gguf_path": str(vision_gguf)})[0] == 403
        st_noch, d_noch = _req(hdr_o, "POST", "/api/v1/models/local/delete", {"gguf_path": str(vision_gguf)})
        assert st_noch == 403
        assert d_noch["error_code"] == "CHALLENGE_REQUIRED"

        _, ch_out = _req(hdr_o, "POST", "/api/v1/security/challenge", {"action": "model_gguf_delete", "target": str(outside_gguf)})
        st_out, _ = _req(
            hdr_o,
            "POST",
            "/api/v1/models/local/delete",
            {
                "gguf_path": str(outside_gguf),
                "challenge_id": ch_out["challenge_id"],
                "confirmation_token": ch_out["confirmation_token"],
            },
        )
        assert st_out == 403
        assert outside_gguf.is_file()

        # 6. Owner deletes active GGUF with valid challenge -> stops runtime + deletes file cleanly
        _, ch_ok = _req(hdr_o, "POST", "/api/v1/security/challenge", {"action": "model_gguf_delete", "target": str(vision_gguf)})
        st_del, r_del = _req(
            hdr_o,
            "POST",
            "/api/v1/models/local/delete",
            {
                "gguf_path": str(vision_gguf),
                "challenge_id": ch_ok["challenge_id"],
                "confirmation_token": ch_ok["confirmation_token"],
            },
        )
        assert st_del == 200
        assert r_del["deleted"] is True
        assert r_del["stopped_runtime"] is True
        assert not vision_gguf.exists()

        # 7. Owner deletes mmproj with valid challenge
        _, ch_mm = _req(hdr_o, "POST", "/api/v1/security/challenge", {"action": "model_gguf_delete", "target": str(mmproj_gguf)})
        st_mm, r_mm = _req(
            hdr_o,
            "POST",
            "/api/v1/models/local/delete",
            {
                "gguf_path": str(mmproj_gguf),
                "challenge_id": ch_mm["challenge_id"],
                "confirmation_token": ch_mm["confirmation_token"],
            },
        )
        assert st_mm == 200
        assert r_mm["deleted"] is True
        assert r_mm["was_mmproj"] is True
        assert not mmproj_gguf.exists()
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_ui_contracts_vision_delete_sliders_and_zero_innerhtml() -> None:
    ui_dir = Path(__file__).resolve().parent.parent / "ui"
    index_html = (ui_dir / "index.html").read_text(encoding="utf-8")
    app_js = (ui_dir / "app.js").read_text(encoding="utf-8")
    styles_css = (ui_dir / "styles.css").read_text(encoding="utf-8")
    sw_js = (ui_dir / "sw.js").read_text(encoding="utf-8")

    for src in (index_html, app_js, sw_js):
        for forbidden in (".innerHTML", ".outerHTML", ".insertAdjacentHTML", "document.write(", "eval("):
            assert forbidden not in src

    assert "btn-dock-attach-image" in index_html
    assert "dock-image-strip" in index_html
    assert "dock-image-input" in index_html
    for expected in (
        "addImageFilesToDock",
        "renderDockImageStrip",
        "paste",
        "btn-delete-gguf",
        "model_gguf_delete",
        "/api/v1/models/local/delete",
        "slider-temperature",
        "slider-ctx-size",
        "/api/v1/models/settings",
        "generation-settings-panel",
        "Vision (mmproj)",
    ):
        assert expected in app_js

    assert ".dock-image-strip" in styles_css
    assert "input[type=\"range\"].gen-slider" in styles_css
    assert 'CACHE_NAME = "reyai-desktop-v20"' in sw_js

"""Offline deterministic tests for 4-level reasoning effort modes, dynamic max_tokens/ctx_size,
collapsible thinking stream extraction, and live Hugging Face GGUF search + repo-files + download."""

from __future__ import annotations

import hashlib
import io
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from budget_manager import BudgetManager
from emergency_stop import EmergencyStopController
from llm_interface import LMStudioClient, MockLLMClient
from local_runtime import LlamaServerProcessManager, MIN_CTX_SIZE
from model_advisor import (
    LocalModelManager,
    classify_gguf_hardware_fit,
    extract_gguf_quantization,
    list_hf_repo_gguf_files,
    search_hf_gguf_models,
)
from model_gateway import (
    LMStudioAdapter,
    LlamaServerAdapter,
    ModelGateway,
    ModelRequest,
    OllamaAdapter,
    resolve_reasoning_max_tokens,
)
from privacy_policy import OperatingMode, PrivacyPolicyEngine
from pc_health_readonly import PCHealthSnapshot
from reyai_ui_server import EndpointRateLimiter, ReyaiHTTPServer, ReyaiUIBackend


class _StubHealthyHW:
    def sample(self, disk_path: Any = ".") -> PCHealthSnapshot:
        return PCHealthSnapshot(
            timestamp="2026-10-01T00:00:00Z",
            cpu_percent=12.0,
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
            loaded_models=("qwen3-think-8b",),
        )


class _FakeHTTPResp:
    def __init__(self, payload: bytes, *, status: int = 200, headers: dict[str, str] | None = None) -> None:
        self._buf = io.BytesIO(payload)
        self._lines = payload.splitlines(keepends=True)
        self.status = status
        self.code = status
        self.headers = headers or {"Content-Length": str(len(payload))}

    def __enter__(self) -> "_FakeHTTPResp":
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __iter__(self):
        return iter(self._lines)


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
        events: list[dict[str, Any]] = []
        for line in raw.splitlines():
            clean = line.strip()
            if clean.startswith("data:"):
                events.append(json.loads(clean[5:].strip()))
        return resp.status, events, hdrs


def test_reasoning_effort_adapters_dynamic_max_tokens_and_ctx_floor(tmp_path: Path, monkeypatch: Any) -> None:
    sent_payloads: list[dict[str, Any]] = []

    class _FakeOpener:
        def open(self, req: urllib.request.Request, timeout: float = 10.0) -> _FakeHTTPResp:
            payload = json.loads((req.data or b"{}").decode("utf-8"))
            sent_payloads.append(payload)
            if payload.get("stream"):
                return _FakeHTTPResp(
                    b'data: {"choices":[{"delta":{"reasoning_content":"Adim 1"}}]}\n\n'
                    b'data: {"choices":[{"delta":{"content":"Tamamlandi"}}]}\n\n'
                    b"data: [DONE]\n\n"
                )
            return _FakeHTTPResp(
                json.dumps(
                    {
                        "choices": [
                            {
                                "message": {
                                    "content": "Tamamlandi",
                                    "reasoning_content": "Adim 1",
                                }
                            }
                        ]
                    }
                ).encode("utf-8")
            )

    monkeypatch.setattr(urllib.request, "build_opener", lambda *args, **kwargs: _FakeOpener())

    # 1. Dynamic max_tokens floor verification
    assert resolve_reasoning_max_tokens(512, reasoning_effort="none", fast_mode=True) == 2048
    assert resolve_reasoning_max_tokens(512, reasoning_effort="low", fast_mode=False) == 2048
    assert resolve_reasoning_max_tokens(512, reasoning_effort="medium", fast_mode=False) == 4096
    assert 6144 <= resolve_reasoning_max_tokens(512, reasoning_effort="high", fast_mode=False) <= 8192

    # 2. Invalid reasoning_effort fails closed
    client = LMStudioClient(base_url="http://127.0.0.1:1234/v1/chat/completions", model="qwen3-8b")
    with pytest.raises(ValueError, match="Geçersiz düşünme seviyesi"):
        client.generate("Merhaba", reasoning_effort="ultra")

    # 3. Forward reasoning_effort & dynamic max_tokens across lmstudio, llama_server, and ollama adapters
    adapters = [
        LMStudioAdapter(
            llm_client=LMStudioClient(base_url="http://127.0.0.1:1234/v1/chat/completions", model="qwen3-8b"),
            available=True,
        ),
        LlamaServerAdapter(
            base_url="http://127.0.0.1:1235/v1/chat/completions",
            available=True,
        ),
        OllamaAdapter(
            base_origin="http://127.0.0.1:11434",
            available=True,
            tags_fetcher=lambda _orig, _t: ["qwen3:8b"],
        ),
    ]

    expected_floors = {"none": 2048, "low": 2048, "medium": 4096, "high": 6144}
    for adapter in adapters:
        for effort, min_tok in expected_floors.items():
            req = ModelRequest(
                task_id=f"t-{adapter.provider_name}-{effort}",
                prompt="Test sorusu",
                max_tokens=512,
                fast_mode=(effort == "none"),
                reasoning_effort=effort,
            )
            resp = adapter.invoke(req, model="qwen3-8b")
            assert resp.text == "Tamamlandi"
            assert resp.reasoning_content == "Adim 1"
            assert sent_payloads[-1]["reasoning_effort"] == effort
            assert sent_payloads[-1]["max_tokens"] >= min_tok

            stream_evs = list(adapter.invoke_stream(req, model="qwen3-8b"))
            assert any(ev.get("type") == "reasoning" and ev.get("text") == "Adim 1" for ev in stream_evs)
            assert any(ev.get("type") == "content" and ev.get("text") == "Tamamlandi" for ev in stream_evs)
            assert sent_payloads[-1]["reasoning_effort"] == effort
            assert sent_payloads[-1]["max_tokens"] >= min_tok

    # 4. local_runtime enforces ctx_size >= 8192 even if a smaller value is passed
    es = EmergencyStopController(state_path=tmp_path / "es.json")
    gguf_file = tmp_path / "small-test.gguf"
    gguf_file.write_bytes(b"FAKE-GGUF")
    launched_cmds: list[list[str]] = []

    class _OkProc:
        pid = 4321
        stderr = io.BytesIO(b"")

        def poll(self) -> int | None:
            return None

        def terminate(self) -> None:
            pass

        def wait(self, timeout: float | None = None) -> int:
            return 0

    rt = LlamaServerProcessManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        binary_path=tmp_path / "bin" / "llama-server.exe",
        popen_factory=lambda cmd: (launched_cmds.append(list(cmd)), _OkProc())[1],
        health_probe=lambda _url, _t: True,
        memory_probe=lambda: {"has_gpu": True, "free_vram_gb": 7.0, "total_vram_gb": 8.0, "free_ram_gb": 24.0, "total_ram_gb": 32.0},
        capability_probe=lambda _p: {"flash_attn_mode": "none"},
        ctx_size=2048,
    )
    try:
        assert rt.ctx_size >= MIN_CTX_SIZE == 8192
        rt.start_model(gguf_file, ctx_size=4096, ready_timeout_sec=2.0)
        assert len(launched_cmds) == 1
        ctx_arg = int(launched_cmds[0][launched_cmds[0].index("--ctx-size") + 1])
        assert ctx_arg >= 8192
    finally:
        rt.close()


class _ThinkingStreamClient(MockLLMClient):
    """Emits split <think>...</think> chunks across SSE frames to test thinking extraction."""

    def __init__(self) -> None:
        super().__init__(
            model="qwen3-think-8b",
            default_response="<think>Adım 1: 6 ile 7 çarpılır.</think>Sonuç 42'dir.",
        )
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
        self.recorded.append({"max_tokens": max_tokens_override, "model": model_override})
        for piece in ("<thi", "nk>Adım 1: 6 x 7 = 42.", "</th", "ink>\nNihai yanıt: 42."):
            yield {"type": "content", "text": piece}
        yield {"type": "done", "model": model_override or self._model, "usage": {"total_tokens": 25}}


def test_chat_stream_and_sync_thinking_box_and_persistence(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    es = EmergencyStopController(state_path=tmp_path / "state" / "emergency_stop.json")
    think_llm = _ThinkingStreamClient()
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        pc_health_provider=_StubHealthyHW(),
        llm_client=think_llm,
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
        sess = backend.security_sessions.create_session(role="owner", actor="think_owner")
        hdr = {"Cookie": f"reyai_sid={sess['sid']}", "X-REYAI-CSRF": sess["csrf_token"], "Origin": base}

        # 1. Stream with reasoning_effort="high" -> emits thinking events, clean delta, high max_tokens, and persists thinking
        st, evs, h1 = _http_sse(
            f"{base}/api/v1/chat/stream",
            body={"message": "6 kere 7 kaç eder?", "reasoning_effort": "high"},
            headers=hdr,
        )
        assert st == 200
        if h1.get("X-REYAI-CSRF"):
            hdr["X-REYAI-CSRF"] = h1["X-REYAI-CSRF"]
        thinking_text = "".join(e["text"] for e in evs if e.get("type") == "thinking")
        delta_text = "".join(e["text"] for e in evs if e.get("type") == "delta")
        done_ev = [e for e in evs if e.get("type") == "done"][-1]

        assert "Adım 1: 6 x 7 = 42." in thinking_text
        assert "<think>" not in delta_text and "</think>" not in delta_text
        assert "Nihai yanıt: 42." in delta_text
        assert done_ev["reasoning_effort"] == "high"
        assert done_ev["fast_mode"] is False
        assert "Adım 1: 6 x 7 = 42." in done_ev["thinking"]
        assert think_llm.recorded[-1]["max_tokens"] >= 6144

        # Reload saved session and confirm thinking persisted
        st_s, sess_data, _ = _http_json(f"{base}/api/v1/chat/sessions/{done_ev['session_id']}", headers=hdr)
        assert st_s == 200
        asst_msgs = [m for m in sess_data["session"]["messages"] if m["role"] == "assistant"]
        assert asst_msgs and "Adım 1: 6 x 7 = 42." in asst_msgs[-1]["thinking"]

        # 2. Stream with reasoning_effort="none" -> strips <think> and emits NO thinking events, max_tokens >= 2048
        st2, evs2, h2 = _http_sse(
            f"{base}/api/v1/chat/stream",
            body={"message": "Hızlıca 6 kere 7?", "reasoning_effort": "none"},
            headers=hdr,
        )
        assert st2 == 200
        if h2.get("X-REYAI-CSRF"):
            hdr["X-REYAI-CSRF"] = h2["X-REYAI-CSRF"]
        assert not [e for e in evs2 if e.get("type") == "thinking"]
        done2 = [e for e in evs2 if e.get("type") == "done"][-1]
        assert done2["reasoning_effort"] == "none"
        assert done2["thinking"] == ""
        assert think_llm.recorded[-1]["max_tokens"] >= 2048

        # 3. Non-streaming /api/v1/chat with reasoning_effort="medium" extracts <think> cleanly
        st3, chat_res, _ = _http_json(
            f"{base}/api/v1/chat",
            method="POST",
            body={"message": "6 kere 7?", "reasoning_effort": "medium"},
            headers=hdr,
        )
        assert st3 == 200
        assert chat_res["reasoning_effort"] == "medium"
        assert "Adım 1: 6 ile 7 çarpılır." in chat_res["thinking"]
        assert "<think>" not in chat_res["reply"]
        assert "Sonuç 42" in chat_res["reply"]
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_hf_gguf_search_repo_files_fit_badges_and_range_206_download(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    target_dir = tmp_path / "M_Drive" / "REYAI_Models"
    target_dir.mkdir(parents=True, exist_ok=True)

    payload_bytes = b"GGUF" + (b"0123456789abcdef" * 4096)  # ~64 KB
    payload_sha256 = hashlib.sha256(payload_bytes).hexdigest()

    requested_urls: list[str] = []
    range_headers_seen: list[str | None] = []

    def _mock_http_opener(req: urllib.request.Request, timeout: float = 12.0) -> _FakeHTTPResp:
        url = req.full_url
        requested_urls.append(url)
        if url.startswith("https://huggingface.co/api/models?"):
            items = [
                {
                    "id": "unsloth/Qwen3-8B-GGUF",
                    "downloads": 420000,
                    "likes": 1520,
                    "lastModified": "2026-10-01T00:00:00Z",
                    "tags": ["gguf", "qwen3"],
                    "private": False,
                },
                {
                    "id": "bartowski/Llama-3.1-8B-Instruct-GGUF",
                    "downloads": 310000,
                    "likes": 890,
                    "private": False,
                },
                {
                    "id": "secret-org/Private-GGUF",
                    "downloads": 999999,
                    "private": True,
                },
            ]
            return _FakeHTTPResp(json.dumps(items).encode("utf-8"))

        if url.startswith("https://huggingface.co/api/models/unsloth/Qwen3-8B-GGUF/tree/main"):
            tree = [
                {
                    "type": "file",
                    "path": "Qwen3-8B-Q4_K_M.gguf",
                    "size": int(3.5 * (1024 ** 3)),
                    "lfs": {"size": int(3.5 * (1024 ** 3)), "oid": payload_sha256},
                },
                {
                    "type": "file",
                    "path": "Qwen3-8B-MXFP4.gguf",
                    "size": int(11.2 * (1024 ** 3)),
                    "lfs": {"size": int(11.2 * (1024 ** 3))},
                },
                {
                    "type": "file",
                    "path": "Qwen3-8B-Q8_0.gguf",
                    "size": int(25.0 * (1024 ** 3)),
                    "lfs": {"size": int(25.0 * (1024 ** 3))},
                },
                {
                    "type": "file",
                    "path": "mmproj-BF16.gguf",
                    "size": int(0.8 * (1024 ** 3)),
                },
                {
                    "type": "file",
                    "path": "README.md",
                    "size": 1024,
                },
            ]
            return _FakeHTTPResp(json.dumps(tree).encode("utf-8"))

        if url == "https://huggingface.co/unsloth/Qwen3-8B-GGUF/resolve/main/Qwen3-8B-Q4_K_M.gguf":
            rng = req.headers.get("Range") or req.headers.get("range")
            range_headers_seen.append(rng)
            if rng and rng.startswith("bytes="):
                start = int(rng.split("=", 1)[1].split("-", 1)[0])
                rem = payload_bytes[start:]
                return _FakeHTTPResp(
                    rem,
                    status=206,
                    headers={
                        "Content-Length": str(len(rem)),
                        "Content-Range": f"bytes {start}-{len(payload_bytes) - 1}/{len(payload_bytes)}",
                    },
                )
            return _FakeHTTPResp(payload_bytes, status=200, headers={"Content-Length": str(len(payload_bytes))})

        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    # 1. Pure function tests: quantization parser & hardware fit classifier
    assert extract_gguf_quantization("Qwen3-8B-Q4_K_M.gguf") == "Q4_K_M"
    assert extract_gguf_quantization("model-Q5_K_M.gguf") == "Q5_K_M"
    assert extract_gguf_quantization("gpt-oss-20b-MXFP4.gguf") == "MXFP4"
    assert extract_gguf_quantization("Qwen3-8B-Q8_0.gguf") == "Q8_0"

    assert classify_gguf_hardware_fit(3.5, free_vram_gb=7.2, free_ram_gb=12.0)["fit_label"] == "GPU'ya Tam Sığar"
    assert classify_gguf_hardware_fit(11.2, free_vram_gb=7.2, free_ram_gb=12.0)["fit_label"] == "Hibrit GPU+RAM"
    assert classify_gguf_hardware_fit(25.0, free_vram_gb=7.2, free_ram_gb=12.0)["fit_label"] == "Bellek Yetersiz"

    # 2. HTTP endpoint tests: /api/v1/models/search, /api/v1/models/repo-files, and security validation
    es = EmergencyStopController(state_path=tmp_path / "state" / "emergency_stop.json")
    rt = LlamaServerProcessManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        binary_path=tmp_path / "bin" / "llama-server.exe",
        health_probe=lambda _u, _t: False,
        memory_probe=lambda: {
            "has_gpu": True,
            "free_vram_gb": 7.2,
            "total_vram_gb": 8.0,
            "free_ram_gb": 12.0,
            "total_ram_gb": 16.0,
        },
    )
    mgr = LocalModelManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        http_opener=_mock_http_opener,
        downloads_dir=target_dir,
        llama_runtime=rt,
        disk_partitions_fn=lambda: [
            {
                "drive": target_dir.anchor or "C:\\",
                "mountpoint": target_dir.anchor or "C:\\",
                "fstype": "NTFS",
                "total_gb": 500.0,
                "free_gb": 120.0,
                "default_models_dir": str(target_dir),
            }
        ],
    )
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        llm_client=MockLLMClient(),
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
        sess = backend.security_sessions.create_session(role="owner", actor="hf_owner")
        hdr = {"Cookie": f"reyai_sid={sess['sid']}", "X-REYAI-CSRF": sess["csrf_token"], "Origin": base}

        st_q, res_q, _ = _http_json(f"{base}/api/v1/models/search?q=qwen&limit=15", headers=hdr)
        assert st_q == 200
        assert res_q["count"] == 2  # private repo filtered out
        assert res_q["models"][0]["repo_id"] == "unsloth/Qwen3-8B-GGUF"
        assert any("filter=gguf" in u and "sort=downloads" in u and "direction=-1" in u for u in requested_urls)

        st_f, res_f, _ = _http_json(
            f"{base}/api/v1/models/repo-files?repo_id=unsloth/Qwen3-8B-GGUF",
            headers=hdr,
        )
        assert st_f == 200
        assert res_f["count"] == 4  # includes mmproj, excludes README.md
        assert res_f["has_vision"] is True
        by_name = {f["basename"]: f for f in res_f["files"]}
        assert by_name["mmproj-BF16.gguf"]["is_mmproj"] is True
        assert by_name["mmproj-BF16.gguf"]["fit_code"] == "mmproj"
        assert by_name["Qwen3-8B-Q4_K_M.gguf"]["fit_label"] == "GPU'ya Tam Sığar"
        assert by_name["Qwen3-8B-Q4_K_M.gguf"]["quantization"] == "Q4_K_M"
        assert by_name["Qwen3-8B-Q4_K_M.gguf"]["size_gb"] == 3.5
        assert by_name["Qwen3-8B-Q4_K_M.gguf"]["download_url"] == (
            "https://huggingface.co/unsloth/Qwen3-8B-GGUF/resolve/main/Qwen3-8B-Q4_K_M.gguf"
        )
        assert by_name["Qwen3-8B-MXFP4.gguf"]["fit_label"] == "Hibrit GPU+RAM"
        assert by_name["Qwen3-8B-Q8_0.gguf"]["fit_label"] == "Bellek Yetersiz"

        # Invalid repo_id rejected (fail-closed)
        st_bad, _, _ = _http_json(f"{base}/api/v1/models/repo-files?repo_id=../etc/passwd", headers=hdr)
        assert st_bad == 400

        # 3. Range: 206 resume test on HF GGUF download into selected multi-disk target directory
        part_file = target_dir / "Qwen3-8B-Q4_K_M.gguf.part"
        part_file.write_bytes(payload_bytes[:1024])
        mgr._llama_runtime = None  # focus test on pure Range:206 + SHA-256 download completion
        job = mgr.start_hf_gguf_download(
            repo_id="unsloth/Qwen3-8B-GGUF",
            filename="Qwen3-8B-Q4_K_M.gguf",
            size_bytes=len(payload_bytes),
            expected_sha256=payload_sha256,
            target_dir=str(target_dir),
            run_sync=True,
        )
        assert job["status"] == "completed"
        assert any(h == "bytes=1024-" for h in range_headers_seen)
        final_file = target_dir / "Qwen3-8B-Q4_K_M.gguf"
        assert final_file.is_file()
        assert final_file.read_bytes() == payload_bytes
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_ui_contracts_reasoning_levels_thinking_box_hf_search_and_zero_innerhtml() -> None:
    ui_dir = Path(__file__).resolve().parent.parent / "ui"
    index_html = (ui_dir / "index.html").read_text(encoding="utf-8")
    app_js = (ui_dir / "app.js").read_text(encoding="utf-8")
    styles_css = (ui_dir / "styles.css").read_text(encoding="utf-8")
    sw_js = (ui_dir / "sw.js").read_text(encoding="utf-8")

    # Zero innerHTML / unsafe DOM injection across UI files
    for src in (index_html, app_js, sw_js):
        for forbidden in (".innerHTML", ".outerHTML", ".insertAdjacentHTML", "document.write(", "eval("):
            assert forbidden not in src

    # 4-level reasoning effort UI & persistence
    assert "dock-reasoning-pill" in index_html
    for expected in (
        "Kapalı (Hızlı)",
        "Düşük",
        "Orta",
        "Yüksek",
        "reyai_reasoning_effort",
        "reasoning_effort",
        "Düşünme Süreci",
        "thinking-box",
        "Hugging Face'te GGUF Model Ara",
        "/api/v1/models/search",
        "/api/v1/models/repo-files",
        "btn-hf-download",
    ):
        assert expected in app_js

    assert ".thinking-box" in styles_css
    assert ".hf-repo-card" in styles_css
    assert 'CACHE_NAME = "reyai-desktop-v20"' in sw_js

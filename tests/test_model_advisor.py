"""Tests for Hardware Detection, Smart Model Recommendation, Background Download Progress & Auto-Activation."""

from __future__ import annotations

import io
import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from emergency_stop import EmergencyStopController, ReadOnlyModeError
from llm_interface import MockLLMClient
from model_advisor import (
    MODEL_CATALOG,
    LocalModelManager,
    annotate_disks_for_model,
    compute_file_sha256,
    detect_windows_gpu_fallback,
    normalize_drive_key,
    recommend_models_for_hardware,
    scan_local_disks,
    scan_system_hardware,
)
from local_runtime import LlamaServerProcessManager
from model_gateway import LlamaServerAdapter, LMStudioAdapter, ModelGateway, ModelRequest, OllamaAdapter
from budget_manager import BudgetManager
from privacy_policy import OperatingMode, PrivacyPolicyEngine
from reyai_ui_server import EndpointRateLimiter, ReyaiHTTPServer, ReyaiUIBackend


class _CustomHWProvider:
    def __init__(self, metrics: dict[str, Any]) -> None:
        self._metrics = dict(metrics)

    def collect_raw_metrics(self, *, disk_path: str | Path) -> dict[str, Any]:
        return dict(self._metrics)


class _FakeDownloadProc:
    def __init__(self, output_bytes: bytes, rc: int = 0) -> None:
        self.stdout = io.BytesIO(output_bytes)
        self._rc = rc
        self.terminated = False

    def wait(self) -> int:
        return self._rc

    def terminate(self) -> None:
        self.terminated = True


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


def test_smart_recommendation_tiers_low_medium_high() -> None:
    # 1. Low System: 8 GB RAM, no dedicated GPU -> 1.5B–3B (Q4)
    low_hw = {
        "ram_total_gb": 8.0,
        "gpu_name": "Intel(R) UHD Graphics 620",
        "gpu_vram_total_gb": 1.0,
        "has_dedicated_gpu": False,
        "disk_free_gb": 40.0,
    }
    rec_low = recommend_models_for_hardware(low_hw)
    assert rec_low["tier"] == "low"
    assert rec_low["tier_label"] == "Düşük Sistem"
    assert rec_low["recommended_model"]["model_id"] == "qwen2.5-3b-q4"
    assert rec_low["recommended_model"]["param_size"] in {"1.5B", "3B"}

    # Very tight RAM/disk -> picks ultra-light 1.5B
    tiny_hw = {
        "ram_total_gb": 6.0,
        "gpu_name": None,
        "gpu_vram_total_gb": None,
        "has_dedicated_gpu": False,
        "disk_free_gb": 3.0,
    }
    rec_tiny = recommend_models_for_hardware(tiny_hw)
    assert rec_tiny["tier"] == "low"
    assert rec_tiny["recommended_model"]["model_id"] == "qwen2.5-1.5b-q4"

    # 2. Medium System: 16 GB RAM, 4–6 GB VRAM -> 4B–7B (Q4), primary qwen3.5-4b
    med_hw = {
        "ram_total_gb": 16.0,
        "gpu_name": "NVIDIA GeForce RTX 3060 Laptop GPU",
        "gpu_vram_total_gb": 6.0,
        "has_dedicated_gpu": True,
        "disk_free_gb": 80.0,
    }
    rec_med = recommend_models_for_hardware(med_hw)
    assert rec_med["tier"] == "medium"
    assert rec_med["tier_label"] == "Orta Sistem"
    assert rec_med["recommended_model"]["model_id"] == "qwen3.5-4b-q4"
    assert "qwen3.5-4b" in rec_med["recommended_model"]["lms_model_key"]

    # 3. High System (8 GB VRAM, 16+ GB RAM) -> 8B–14B (Q4/Q5), primary qwen3.5-9b
    high_8gb = {
        "ram_total_gb": 16.0,
        "gpu_name": "NVIDIA GeForce RTX 4060",
        "gpu_vram_total_gb": 8.0,
        "has_dedicated_gpu": True,
        "disk_free_gb": 120.0,
    }
    rec_high_8 = recommend_models_for_hardware(high_8gb)
    assert rec_high_8["tier"] == "high"
    assert rec_high_8["tier_label"] == "Güçlü Sistem"
    assert rec_high_8["recommended_model"]["model_id"] == "qwen3.5-9b-q4"

    # 4. High System (12+ GB VRAM, 32 GB RAM) -> 14B (Q4)
    high_12gb = {
        "ram_total_gb": 32.0,
        "gpu_name": "NVIDIA GeForce RTX 4070",
        "gpu_vram_total_gb": 12.0,
        "has_dedicated_gpu": True,
        "disk_free_gb": 200.0,
    }
    rec_high_12 = recommend_models_for_hardware(high_12gb)
    assert rec_high_12["tier"] == "high"
    assert rec_high_12["recommended_model"]["model_id"] == "qwen2.5-14b-q4"


def test_windows_gpu_wmic_and_cim_fallback() -> None:
    def _wmic_runner(cmd: list[str], timeout: float) -> tuple[int, str, str]:
        if cmd[0] == "wmic":
            return (
                0,
                "Node,AdapterRAM,Name\nPC1,4293918720,AMD Radeon RX 6600\nPC1,1073741824,Intel(R) UHD Graphics\n",
                "",
            )
        return (1, "", "unsupported")

    name, vram_mb = detect_windows_gpu_fallback(_wmic_runner)
    assert name == "AMD Radeon RX 6600"
    assert vram_mb is not None and vram_mb > 4000.0

    # Also test scan_system_hardware using nvidia-smi runner directly
    def _nv_runner(cmd: list[str], timeout: float) -> tuple[int, str, str]:
        if cmd[0] == "nvidia-smi":
            return (0, "NVIDIA GeForce RTX 4060, 8188, 1024\n", "")
        return (1, "", "")

    hw = scan_system_hardware(cmd_runner=_nv_runner)
    assert hw["gpu_name"] == "NVIDIA GeForce RTX 4060"
    assert hw["has_dedicated_gpu"] is True
    assert hw["gpu_vram_total_gb"] is not None and hw["gpu_vram_total_gb"] >= 7.9
    assert hw["disk_free_gb"] is not None and hw["disk_free_gb"] > 0


def test_local_model_manager_download_progress_auto_activate_and_guards(tmp_path: Path) -> None:
    es = EmergencyStopController(state_path=tmp_path / "es.json")
    activated: list[str] = []
    ran_cmds: list[list[str]] = []
    installed_after_get: list[dict[str, Any]] = []

    def _cmd_runner(cmd: list[str], timeout: float) -> tuple[int, str, str]:
        ran_cmds.append(list(cmd))
        if len(cmd) >= 3 and cmd[1] == "ls" and cmd[2] == "--json":
            return (0, json.dumps(installed_after_get), "")
        if len(cmd) >= 3 and cmd[1] == "ps" and cmd[2] == "--json":
            return (0, "[]", "")
        if len(cmd) >= 2 and cmd[1] == "unload":
            return (0, "Unloaded all", "")
        if len(cmd) >= 2 and cmd[1] == "load":
            return (0, "Loaded", "")
        return (0, "", "")

    def _popen_factory(cmd: list[str]) -> _FakeDownloadProc:
        ran_cmds.append(list(cmd))
        installed_after_get.append({"type": "llm", "modelKey": "qwen/qwen3.5-4b"})
        return _FakeDownloadProc(
            b"Searching model...\rDownloading 25.0% (725 MB / 2.9 GB)\rDownloading 78.5%\rDownloading 100%\nDone!\n",
            rc=0,
        )

    mgr = LocalModelManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        on_model_activated=lambda key: activated.append(key),
        cmd_runner=_cmd_runner,
        popen_factory=_popen_factory,
        lms_cli_path=tmp_path / "lms.exe",
    )

    # 1. Non-catalog / injection model_id rejected fail-closed
    with pytest.raises(ValueError, match="Katalogda bulunmayan"):
        mgr.start_download_and_activate("evil; calc.exe", disk_free_gb=50.0, run_sync=True)

    # 2. Insufficient disk space rejected fail-closed
    with pytest.raises(ValueError, match="Yetersiz boş disk"):
        mgr.start_download_and_activate("qwen3.5-4b-q4", disk_free_gb=2.0, run_sync=True)

    # 3. Valid download + auto-activation succeeds and persists active_model.json
    job = mgr.start_download_and_activate("qwen3.5-4b-q4", disk_free_gb=50.0, run_sync=True)
    assert job["status"] == "completed"
    assert job["progress_percent"] == 100.0
    assert job["download_percent"] == 100.0
    assert job["lms_model_key"] == "qwen/qwen3.5-4b"
    assert activated == ["qwen/qwen3.5-4b"]
    assert mgr.get_persisted_active_model() == "qwen/qwen3.5-4b"
    assert any(c[1:3] == ["get", "qwen/qwen3.5-4b@q4_k_m"] for c in ran_cmds)
    assert any(c[1:3] == ["load", "qwen/qwen3.5-4b"] for c in ran_cmds)

    # 4. Read-only mode blocks new downloads fail-closed
    es.enable_read_only_mode(reason="test")
    with pytest.raises(ReadOnlyModeError):
        mgr.start_download_and_activate("qwen2.5-3b-q4", disk_free_gb=50.0, run_sync=True)


def test_http_model_advisor_download_lifecycle_security_and_ui(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    mock_llm = MockLLMClient(model="initial-model")
    es = EmergencyStopController(state_path=tmp_path / "state" / "emergency_stop.json")

    installed_models: list[dict[str, Any]] = []

    def _cmd_runner(cmd: list[str], timeout: float) -> tuple[int, str, str]:
        if len(cmd) >= 3 and cmd[1] == "ls" and cmd[2] == "--json":
            return (0, json.dumps(installed_models), "")
        if len(cmd) >= 3 and cmd[1] == "ps" and cmd[2] == "--json":
            return (0, "[]", "")
        return (0, "OK", "")

    def _popen_factory(cmd: list[str]) -> _FakeDownloadProc:
        installed_models.append({"type": "llm", "modelKey": "qwen/qwen3.5-4b"})
        return _FakeDownloadProc(b"Downloading 40.0%\rDownloading 100.0%\n", rc=0)

    medium_hw = _CustomHWProvider(
        {
            "cpu_percent": 18.0,
            "ram_used_percent": 40.0,
            "ram_total_mb": 16384.0,
            "ram_available_mb": 9830.0,
            "disk_free_percent": 55.0,
            "disk_free_gb": 120.0,
            "gpu_name": "NVIDIA GeForce RTX 3050",
            "gpu_vram_used_mb": 512.0,
            "gpu_vram_total_mb": 4096.0,
            "lm_studio_process_detected": True,
            "loaded_models": (),
            "model_load_status": "hazır",
        }
    )

    backend: ReyaiUIBackend | None = None
    mgr = LocalModelManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        on_model_activated=lambda key: backend._on_local_model_activated(key) if backend else None,
        cmd_runner=_cmd_runner,
        popen_factory=_popen_factory,
        lms_cli_path=tmp_path / "lms.exe",
    )
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        pc_health_provider=medium_hw,
        llm_client=mock_llm,
        emergency_stop=es,
        model_manager=mgr,
        rate_limiter=EndpointRateLimiter({"login": (50, 60.0), "challenge": (100, 60.0), "mutation": (500, 60.0)}),
    )
    server = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=repo_root / "ui")
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    try:
        # 1. Anonymous GET -> 401
        st_anon, _, _ = _http_json(f"{base}/api/v1/models/advisor")
        assert st_anon == 401

        # Create owner + viewer sessions
        sess_owner = backend.security_sessions.create_session(role="owner", actor="local_owner")
        sess_viewer = backend.security_sessions.create_session(role="viewer", actor="viewer_user")
        hdr_o = {"Cookie": f"reyai_sid={sess_owner['sid']}", "X-REYAI-CSRF": sess_owner["csrf_token"], "Origin": base}
        hdr_v = {"Cookie": f"reyai_sid={sess_viewer['sid']}", "X-REYAI-CSRF": sess_viewer["csrf_token"], "Origin": base}

        def _req(hdr: dict[str, str], method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
            st, data, h = _http_json(f"{base}{path}", method=method, body=body, headers=hdr)
            if h.get("X-REYAI-CSRF"):
                hdr["X-REYAI-CSRF"] = h["X-REYAI-CSRF"]
            return st, data

        # 2. Authenticated GET /api/v1/models/advisor returns medium tier & qwen3.5-4b-q4
        st_adv, adv = _req(hdr_o, "GET", "/api/v1/models/advisor?refresh=1")
        assert st_adv == 200
        assert adv["hardware"]["gpu_name"] == "NVIDIA GeForce RTX 3050"
        assert adv["hardware"]["ram_total_gb"] == 16.0
        assert adv["recommendation"]["tier"] == "medium"
        assert adv["recommendation"]["recommended_model"]["model_id"] == "qwen3.5-4b-q4"

        # 3. Viewer role blocked from starting download (403)
        st_v_dl, _ = _req(hdr_v, "POST", "/api/v1/models/download", {"model_id": "recommended"})
        assert st_v_dl == 403

        # 4. Invalid model_id rejected (400)
        st_bad, _ = _req(hdr_o, "POST", "/api/v1/models/download", {"model_id": "nonexistent-model"})
        assert st_bad == 400

        # 5. Start download of recommended model -> 202 Accepted, background completes & auto-activates
        st_dl, r_dl = _req(hdr_o, "POST", "/api/v1/models/download", {"model_id": "recommended"})
        assert st_dl == 202
        assert r_dl["model_id"] == "qwen3.5-4b-q4"

        final_status: dict[str, Any] = {}
        for _ in range(40):
            st_poll, poll_data = _req(hdr_o, "GET", "/api/v1/models/download/status")
            assert st_poll == 200
            final_status = poll_data
            if poll_data["job"]["status"] in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.05)

        assert final_status["job"]["status"] == "completed"
        assert final_status["job"]["progress_percent"] == 100.0
        assert final_status["active_model"] == "qwen/qwen3.5-4b"
        assert mock_llm.model_name == "qwen/qwen3.5-4b"

        # 6. UI contract verification
        ui_dir = repo_root / "ui"
        index_html = (ui_dir / "index.html").read_text(encoding="utf-8")
        app_js = (ui_dir / "app.js").read_text(encoding="utf-8")
        styles_css = (ui_dir / "styles.css").read_text(encoding="utf-8")

        assert 'id="top-model-pill"' in index_html
        assert 'id="btn-models-advisor"' not in index_html
        assert "Modeller / Sistem Tarama" in index_html
        for expected in (
            "Modeller / Sistem Tarama",
            "Önerilen Modeli İndir",
            "/api/v1/models/advisor",
            "/api/v1/models/download",
            "/api/v1/models/download/status",
            "model-progress-bar",
            "model-progress-pct",
            "openModelsAdvisorModal",
        ):
            assert expected in app_js
        for forbidden in (".innerHTML", ".outerHTML", ".insertAdjacentHTML", "eval("):
            assert forbidden not in app_js
        assert ".model-progress-bar" in styles_css
        assert ".recommended-model-card" in styles_css
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


class _FakeRangeResponse:
    """Deterministic chunked HTTP response supporting 206 Partial Content or 200 fallback."""

    def __init__(
        self,
        chunks: list[bytes],
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
        on_chunk_read: Any = None,
    ) -> None:
        self._chunks = list(chunks)
        self._idx = 0
        self.status = status
        self.headers = dict(headers or {})
        self._on_chunk_read = on_chunk_read

    def __enter__(self) -> "_FakeRangeResponse":
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def read(self, _size: int = -1) -> bytes:
        if self._idx >= len(self._chunks):
            return b""
        data = self._chunks[self._idx]
        self._idx += 1
        if self._on_chunk_read is not None:
            self._on_chunk_read(self._idx, data)
        return data


def _wait_until(predicate: Any, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_http_download_pause_resume_with_range_206(tmp_path: Path) -> None:
    es = EmergencyStopController(state_path=tmp_path / "es.json")
    full_payload = b"AAAA" + b"BBBB" + b"CCCC"
    seen_ranges: list[str | None] = []
    first_chunk_written = threading.Event()
    allow_second_chunk = threading.Event()

    def _opener(req: urllib.request.Request, _timeout: float) -> _FakeRangeResponse:
        rng = req.headers.get("Range")
        seen_ranges.append(rng)
        if rng and rng.startswith("bytes="):
            start = int(rng.split("=", 1)[1].split("-", 1)[0])
            rem = full_payload[start:]
            return _FakeRangeResponse(
                [rem[:4], rem[4:]],
                status=206,
                headers={
                    "Content-Length": str(len(rem)),
                    "Content-Range": f"bytes {start}-{len(full_payload) - 1}/{len(full_payload)}",
                },
            )

        def _on_read(idx: int, _data: bytes) -> None:
            if idx == 1:
                first_chunk_written.set()
            elif idx == 2:
                allow_second_chunk.wait(timeout=3.0)

        return _FakeRangeResponse(
            [b"AAAA", b"BBBB", b"CCCC"],
            status=200,
            headers={"Content-Length": str(len(full_payload))},
            on_chunk_read=_on_read,
        )

    mgr = LocalModelManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        http_opener=_opener,
        lms_cli_path=tmp_path / "lms.exe",
    )

    mgr.start_download_and_activate(
        "qwen3.5-4b-q4",
        disk_free_gb=50.0,
        download_url="http://127.0.0.1:9999/qwen3.5-4b.gguf",
    )
    assert first_chunk_written.wait(timeout=3.0)
    # Pause right after first chunk (4 bytes written)
    paused_job = mgr.pause_download()
    allow_second_chunk.set()
    assert paused_job["status"] == "paused"
    assert paused_job["paused"] is True
    assert paused_job["speed_bps"] == 0.0
    assert paused_job["eta_seconds"] is None

    part_file = tmp_path / "state" / "model_downloads" / "qwen3.5-4b-q4.gguf.part"
    assert mgr._worker_paused_event.wait(timeout=3.0)
    assert part_file.is_file() and part_file.stat().st_size >= 4
    saved_bytes = part_file.stat().st_size
    assert saved_bytes in {4, 8}
    assert mgr.get_job_status()["paused"] is True
    assert mgr.get_job_status()["status"] == "paused"
    assert mgr.get_job_status()["speed_bps"] == 0.0
    assert mgr.get_job_status()["eta_seconds"] is None

    # Resume -> must send Range: bytes=<saved_bytes>- and append in 'ab' mode
    resumed = mgr.resume_download()
    assert resumed["paused"] is False
    assert _wait_until(lambda: mgr.get_job_status()["status"] == "completed", timeout=5.0)

    final_job = mgr.get_job_status()
    assert final_job["status"] == "completed"
    assert final_job["paused"] is False
    assert final_job["progress_percent"] == 100.0
    assert seen_ranges[0] is None
    assert seen_ranges[1] == f"bytes={saved_bytes}-"

    final_file = tmp_path / "state" / "model_downloads" / "qwen3.5-4b-q4.gguf"
    assert final_file.is_file()
    assert final_file.read_bytes() == full_payload
    assert not part_file.exists()


def test_http_download_resume_fallback_when_server_lacks_206(tmp_path: Path) -> None:
    es = EmergencyStopController(state_path=tmp_path / "es.json")
    full_payload = b"1111" + b"2222" + b"3333"
    seen_ranges: list[str | None] = []
    first_chunk_written = threading.Event()
    allow_second_chunk = threading.Event()

    def _opener(req: urllib.request.Request, _timeout: float) -> _FakeRangeResponse:
        rng = req.headers.get("Range")
        seen_ranges.append(rng)
        if rng:
            # Simulate server ignoring Range and returning 200 OK with full content
            return _FakeRangeResponse(
                [b"1111", b"2222", b"3333"],
                status=200,
                headers={"Content-Length": str(len(full_payload))},
            )

        def _on_read(idx: int, _data: bytes) -> None:
            if idx == 1:
                first_chunk_written.set()
            elif idx == 2:
                allow_second_chunk.wait(timeout=3.0)

        return _FakeRangeResponse(
            [b"1111", b"2222", b"3333"],
            status=200,
            headers={"Content-Length": str(len(full_payload))},
            on_chunk_read=_on_read,
        )

    mgr = LocalModelManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        http_opener=_opener,
        lms_cli_path=tmp_path / "lms.exe",
    )

    mgr.start_download_and_activate(
        "qwen3.5-4b-q4",
        disk_free_gb=50.0,
        download_url="http://127.0.0.1:9999/no-range.gguf",
    )
    assert first_chunk_written.wait(timeout=3.0)
    mgr.pause_download()
    allow_second_chunk.set()

    part_file = tmp_path / "state" / "model_downloads" / "qwen3.5-4b-q4.gguf.part"
    assert mgr._worker_paused_event.wait(timeout=3.0)
    assert part_file.is_file() and part_file.stat().st_size >= 4

    mgr.resume_download()
    assert _wait_until(lambda: mgr.get_job_status()["status"] == "completed", timeout=5.0)
    assert seen_ranges[1] is not None and seen_ranges[1].startswith("bytes=")

    final_file = tmp_path / "state" / "model_downloads" / "qwen3.5-4b-q4.gguf"
    assert final_file.read_bytes() == full_payload
    assert not part_file.exists()


def test_cancel_while_paused_terminates_and_cleans_part_file(tmp_path: Path) -> None:
    es = EmergencyStopController(state_path=tmp_path / "es.json")
    first_chunk_written = threading.Event()
    allow_second_chunk = threading.Event()

    def _opener(req: urllib.request.Request, _timeout: float) -> _FakeRangeResponse:
        def _on_read(idx: int, _data: bytes) -> None:
            if idx == 1:
                first_chunk_written.set()
            elif idx == 2:
                allow_second_chunk.wait(timeout=3.0)

        return _FakeRangeResponse(
            [b"XXXX", b"YYYY", b"ZZZZ"],
            status=200,
            headers={"Content-Length": "12"},
            on_chunk_read=_on_read,
        )

    mgr = LocalModelManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        http_opener=_opener,
        lms_cli_path=tmp_path / "lms.exe",
    )

    mgr.start_download_and_activate(
        "qwen3.5-4b-q4",
        disk_free_gb=50.0,
        download_url="http://127.0.0.1:9999/cancel-me.gguf",
    )
    assert first_chunk_written.wait(timeout=3.0)
    mgr.pause_download()
    allow_second_chunk.set()

    part_file = tmp_path / "state" / "model_downloads" / "qwen3.5-4b-q4.gguf.part"
    assert mgr._worker_paused_event.wait(timeout=3.0)
    assert part_file.is_file() and mgr.get_job_status()["status"] == "paused"

    cancelled = mgr.cancel_download()
    assert cancelled["status"] == "cancelled"
    assert cancelled["paused"] is False
    assert _wait_until(lambda: not part_file.exists(), timeout=3.0)
    assert not part_file.exists()


def test_http_api_pause_resume_cancel_endpoints_and_ui_button(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    es = EmergencyStopController(state_path=tmp_path / "state" / "emergency_stop.json")

    started_evt = threading.Event()
    release_evt = threading.Event()

    class _SlowProc:
        def __init__(self, final: bool = False) -> None:
            self._final = final
            self.terminated = False
            self.stdout = self

        def read(self, _n: int = 1) -> bytes:
            if not self._final:
                started_evt.set()
                release_evt.wait(timeout=3.0)
                return b""
            if not hasattr(self, "_buf"):
                self._buf = io.BytesIO(b"Downloading 100.0%\n")
            return self._buf.read(1)

        def wait(self) -> int:
            return 0

        def terminate(self) -> None:
            self.terminated = True
            release_evt.set()

    calls = {"n": 0}

    def _popen(cmd: list[str]) -> _SlowProc:
        calls["n"] += 1
        return _SlowProc(final=(calls["n"] >= 2))

    def _cmd_runner(cmd: list[str], timeout: float) -> tuple[int, str, str]:
        if len(cmd) >= 3 and cmd[1] == "ls" and cmd[2] == "--json":
            return (0, json.dumps([{"type": "llm", "modelKey": "qwen/qwen3.5-4b"}] if calls["n"] >= 2 else []), "")
        if len(cmd) >= 3 and cmd[1] == "ps" and cmd[2] == "--json":
            return (0, "[]", "")
        return (0, "OK", "")

    mgr = LocalModelManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        cmd_runner=_cmd_runner,
        popen_factory=_popen,
        lms_cli_path=tmp_path / "lms.exe",
    )
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        llm_client=MockLLMClient(model="initial-model"),
        emergency_stop=es,
        model_manager=mgr,
        rate_limiter=EndpointRateLimiter({"login": (50, 60.0), "challenge": (100, 60.0), "mutation": (500, 60.0)}),
    )
    server = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=repo_root / "ui")
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        sess_o = backend.security_sessions.create_session(role="owner", actor="local_owner")
        sess_v = backend.security_sessions.create_session(role="viewer", actor="viewer_user")
        hdr_o = {"Cookie": f"reyai_sid={sess_o['sid']}", "X-REYAI-CSRF": sess_o["csrf_token"], "Origin": base}
        hdr_v = {"Cookie": f"reyai_sid={sess_v['sid']}", "X-REYAI-CSRF": sess_v["csrf_token"], "Origin": base}

        def _req(hdr: dict[str, str], method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
            st, data, h = _http_json(f"{base}{path}", method=method, body=body, headers=hdr)
            if h.get("X-REYAI-CSRF"):
                hdr["X-REYAI-CSRF"] = h["X-REYAI-CSRF"]
            return st, data

        # Non-owner forbidden on pause & resume
        assert _req(hdr_v, "POST", "/api/v1/models/download/pause", {})[0] == 403
        assert _req(hdr_v, "POST", "/api/v1/models/download/resume", {})[0] == 403

        # Start download -> pause -> verify paused -> resume -> complete
        st_dl, _ = _req(hdr_o, "POST", "/api/v1/models/download", {"model_id": "qwen3.5-4b-q4"})
        assert st_dl == 202
        assert started_evt.wait(timeout=3.0)

        st_p, r_p = _req(hdr_o, "POST", "/api/v1/models/download/pause", {})
        assert st_p == 200
        assert r_p["job"]["status"] == "paused"
        assert r_p["job"]["paused"] is True
        assert "(Duraklatıldı)" in r_p["job"]["stage_label"]

        st_r, r_r = _req(hdr_o, "POST", "/api/v1/models/download/resume", {})
        assert st_r == 200
        assert r_r["job"]["paused"] is False

        assert _wait_until(lambda: _req(hdr_o, "GET", "/api/v1/models/download/status")[1]["job"]["status"] == "completed", timeout=5.0)

        # UI assertions for Pause/Resume controls
        app_js = (repo_root / "ui" / "app.js").read_text(encoding="utf-8")
        for expected in (
            "btn-model-pause-resume",
            "Duraklat",
            "Devam Et",
            "(Duraklatıldı)",
            "/api/v1/models/download/pause",
            "/api/v1/models/download/resume",
        ):
            assert expected in app_js
        assert app_js.index("btn-model-pause-resume") < app_js.index("btn-model-cancel")
    finally:
        release_evt.set()
        server.shutdown()
        server.server_close()
        backend.close()


def test_multi_disk_detection_default_selection_and_space_sufficiency() -> None:
    fake_parts = [
        {"drive": "C:\\", "mountpoint": "C:\\", "fstype": "NTFS", "total_gb": 256.0, "free_gb": 18.4},
        {"drive": "D:\\", "mountpoint": "D:\\", "fstype": "NTFS", "total_gb": 100.0, "free_gb": 3.2},
        {"drive": "M:\\", "mountpoint": "M:\\", "fstype": "NTFS", "total_gb": 500.0, "free_gb": 210.5},
    ]

    disks = scan_local_disks(required_gb=7.3, disk_partitions_fn=lambda: fake_parts)
    assert [d["drive"] for d in disks] == ["C:\\", "D:\\", "M:\\"]
    by_drive = {d["drive"]: d for d in disks}

    # Drive with the most free space (M:\) is auto-selected as default
    assert by_drive["M:\\"]["is_default"] is True
    assert by_drive["M:\\"]["is_selected"] is True
    assert by_drive["C:\\"]["is_default"] is False
    assert by_drive["D:\\"]["is_default"] is False

    # Recommended folder paths & free percentages computed cleanly
    assert by_drive["C:\\"]["default_models_dir"] == "C:\\REYAI_Models"
    assert by_drive["M:\\"]["default_models_dir"] == "M:\\REYAI_Models"
    assert by_drive["M:\\"]["free_percent"] == 42.1

    # Space sufficiency labels for 7.3 GB required model
    assert by_drive["C:\\"]["sufficient_for_selected_model"] is True
    assert by_drive["C:\\"]["space_status_label"] == "Yeterli Alan"
    assert by_drive["D:\\"]["sufficient_for_selected_model"] is False
    assert by_drive["D:\\"]["space_status_label"] == "Yetersiz Alan"
    assert by_drive["M:\\"]["sufficient_for_selected_model"] is True

    # Preferred drive override keeps is_default on M:\ but moves is_selected to C:\
    hw = scan_system_hardware(
        preferred_drive="c:",
        required_disk_gb=7.3,
        disk_partitions_fn=lambda: fake_parts,
        cmd_runner=lambda _c, _t: (1, "", ""),
    )
    assert hw["default_drive"] == "M:\\"
    assert hw["selected_drive"] == "C:\\"
    assert hw["selected_target_dir"] == "C:\\REYAI_Models"
    assert hw["disk_free_gb"] == 18.4
    assert len(hw["disks"]) == 3


def test_custom_target_drive_config_persistence_and_gguf_download_path(tmp_path: Path) -> None:
    es = EmergencyStopController(state_path=tmp_path / "es.json")
    host_drive = normalize_drive_key(tmp_path) or "C:\\"
    alt_drive = "Z:\\" if host_drive != "Z:\\" else "Y:\\"
    fake_parts = [
        {"drive": host_drive, "mountpoint": host_drive, "fstype": "NTFS", "total_gb": 500.0, "free_gb": 120.0},
        {"drive": alt_drive, "mountpoint": alt_drive, "fstype": "NTFS", "total_gb": 200.0, "free_gb": 2.0},
    ]

    custom_target = tmp_path / "custom_drive" / "REYAI_Models"
    payload = b"GGUF-MULTI-DISK-TEST-DATA"

    def _opener(_req: urllib.request.Request, _timeout: float) -> _FakeRangeResponse:
        return _FakeRangeResponse([payload], status=200, headers={"Content-Length": str(len(payload))})

    mgr = LocalModelManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        http_opener=_opener,
        lms_cli_path=tmp_path / "lms.exe",
        disk_partitions_fn=lambda: fake_parts,
    )

    # 1. Path traversal & UNC paths rejected fail-closed
    with pytest.raises(ValueError, match="üst dizin"):
        mgr.set_download_target_config(target_dir=f"{host_drive}models\\..\\evil")
    with pytest.raises(ValueError, match="UNC"):
        mgr.set_download_target_config(target_dir="\\\\fileserver\\share\\models")

    # 2. Persist custom target folder & verify reload on fresh manager instance
    saved = mgr.set_download_target_config(target_drive=host_drive, target_dir=str(custom_target))
    assert saved["target_drive"] == host_drive
    assert Path(saved["target_dir"]) == custom_target

    mgr2 = LocalModelManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        http_opener=_opener,
        lms_cli_path=tmp_path / "lms.exe",
        disk_partitions_fn=lambda: fake_parts,
    )
    loaded_cfg = mgr2.get_download_target_config()
    assert loaded_cfg["target_drive"] == host_drive
    assert Path(loaded_cfg["target_dir"]) == custom_target

    # 3. Downloading onto an insufficient-space drive is rejected fail-closed
    with pytest.raises(ValueError, match="Yetersiz boş disk"):
        mgr2.start_download_and_activate(
            "qwen3.5-4b-q4",
            target_drive=alt_drive,
            download_url="http://127.0.0.1:9999/test.gguf",
            run_sync=True,
        )

    # 4. Downloading with custom target_dir writes GGUF directly into that folder
    job = mgr2.start_download_and_activate(
        "qwen3.5-4b-q4",
        target_drive=host_drive,
        target_dir=str(custom_target),
        download_url="http://127.0.0.1:9999/test.gguf",
        run_sync=True,
    )
    assert job["status"] == "completed"
    assert job["target_drive"] == host_drive
    assert Path(job["target_dir"]) == custom_target
    out_gguf = custom_target / "qwen3.5-4b-q4.gguf"
    assert out_gguf.is_file()
    assert out_gguf.read_bytes() == payload


def test_http_api_multi_disk_advisor_target_selection_and_ui_elements(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    es = EmergencyStopController(state_path=tmp_path / "state" / "emergency_stop.json")

    fake_parts = [
        {"drive": "C:\\", "mountpoint": "C:\\", "fstype": "NTFS", "total_gb": 476.0, "free_gb": 220.0},
        {"drive": "D:\\", "mountpoint": "D:\\", "fstype": "NTFS", "total_gb": 120.0, "free_gb": 2.0},
        {"drive": "M:\\", "mountpoint": "M:\\", "fstype": "NTFS", "total_gb": 465.0, "free_gb": 74.1},
    ]

    def _cmd_runner(cmd: list[str], timeout: float) -> tuple[int, str, str]:
        if len(cmd) >= 3 and cmd[1] == "ls" and cmd[2] == "--json":
            return (0, json.dumps([{"type": "llm", "modelKey": "qwen/qwen3.5-4b"}]), "")
        if len(cmd) >= 3 and cmd[1] == "ps" and cmd[2] == "--json":
            return (0, "[]", "")
        return (0, "OK", "")

    def _popen(cmd: list[str]) -> _FakeDownloadProc:
        return _FakeDownloadProc(b"Downloading 100.0%\n", rc=0)

    mgr = LocalModelManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        cmd_runner=_cmd_runner,
        popen_factory=_popen,
        lms_cli_path=tmp_path / "lms.exe",
        disk_partitions_fn=lambda: fake_parts,
    )
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        llm_client=MockLLMClient(model="initial-model"),
        emergency_stop=es,
        model_manager=mgr,
        rate_limiter=EndpointRateLimiter({"login": (50, 60.0), "challenge": (100, 60.0), "mutation": (500, 60.0)}),
    )
    server = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=repo_root / "ui")
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        sess_o = backend.security_sessions.create_session(role="owner", actor="local_owner")
        sess_v = backend.security_sessions.create_session(role="viewer", actor="viewer_user")
        hdr_o = {"Cookie": f"reyai_sid={sess_o['sid']}", "X-REYAI-CSRF": sess_o["csrf_token"], "Origin": base}
        hdr_v = {"Cookie": f"reyai_sid={sess_v['sid']}", "X-REYAI-CSRF": sess_v["csrf_token"], "Origin": base}

        def _req(hdr: dict[str, str], method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
            st, data, h = _http_json(f"{base}{path}", method=method, body=body, headers=hdr)
            if h.get("X-REYAI-CSRF"):
                hdr["X-REYAI-CSRF"] = h["X-REYAI-CSRF"]
            return st, data

        # 1. GET /api/v1/models/advisor returns all 3 disks with C:\ as largest-free default
        st, adv = _req(hdr_o, "GET", "/api/v1/models/advisor?refresh=1")
        assert st == 200
        disks = adv["hardware"]["disks"]
        assert [d["drive"] for d in disks] == ["C:\\", "D:\\", "M:\\"]
        assert adv["hardware"]["default_drive"] == "C:\\"
        assert adv["download_target"]["target_drive"] == "C:\\"
        assert adv["download_target"]["target_dir"] == "C:\\REYAI_Models"

        # 2. Viewer is forbidden from mutating target drive config
        st_v, _ = _req(hdr_v, "POST", "/api/v1/models/download/target", {"target_drive": "M:\\"})
        assert st_v == 403

        # 3. Owner selects M:\ -> persisted in config & reflected in subsequent advisor scan
        st_t, r_t = _req(hdr_o, "POST", "/api/v1/models/download/target", {"target_drive": "M:\\"})
        assert st_t == 200
        assert r_t["download_target"]["target_drive"] == "M:\\"
        assert r_t["download_target"]["target_dir"] == "M:\\REYAI_Models"

        st_adv2, adv2 = _req(hdr_o, "GET", "/api/v1/models/advisor?refresh=1")
        assert st_adv2 == 200
        assert adv2["hardware"]["selected_drive"] == "M:\\"
        assert adv2["download_target"]["target_drive"] == "M:\\"
        assert adv2["download_target"]["source"] == "config"

        # 4. Download to insufficient-space drive D:\ is rejected with 400 (using non-installed model)
        st_bad, err_bad = _req(
            hdr_o,
            "POST",
            "/api/v1/models/download",
            {"model_id": "qwen2.5-7b-q4", "target_drive": "D:\\"},
        )
        assert st_bad == 400
        assert "Yetersiz boş disk" in err_bad.get("error", "")

        # 5. Download to roomy M:\ succeeds and records target_drive & target_dir on job
        st_ok, r_ok = _req(
            hdr_o,
            "POST",
            "/api/v1/models/download",
            {"model_id": "qwen2.5-7b-q4", "target_drive": "M:\\", "target_dir": "M:\\REYAI_Models"},
        )
        assert st_ok == 202
        assert r_ok["job"]["target_drive"] == "M:\\"
        assert r_ok["job"]["target_dir"] == "M:\\REYAI_Models"
        assert _wait_until(lambda: _req(hdr_o, "GET", "/api/v1/models/download/status")[1]["job"]["status"] == "completed", timeout=5.0)

        # 6. UI contains multi-disk radio selector & space sufficiency badges
        app_js = (repo_root / "ui" / "app.js").read_text(encoding="utf-8")
        for expected in (
            "model-disk-selector",
            "Hedef İndirme Diski",
            "model-target-drive",
            "Yeterli Alan",
            "Yetersiz Alan",
            "/api/v1/models/download/target",
        ):
            assert expected in app_js
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_embedded_llama_server_direct_gguf_download_sha256_and_launch(tmp_path: Path) -> None:
    # Every catalog entry has a direct HuggingFace GGUF URL
    assert all(m.download_url and m.download_url.startswith("https://huggingface.co/") and m.download_url.endswith(".gguf") for m in MODEL_CATALOG)

    es = EmergencyStopController(state_path=tmp_path / "es.json")
    launched_cmds: list[list[str]] = []
    running_state = {"alive": False}

    class _FakeLlamaProc:
        def __init__(self) -> None:
            self.pid = 4242
            self.terminated = False

        def poll(self) -> int | None:
            return None if not self.terminated else 0

        def terminate(self) -> None:
            self.terminated = True
            running_state["alive"] = False

        def wait(self, timeout: float | None = None) -> int:
            return 0

    def _popen_llama(cmd: list[str]) -> _FakeLlamaProc:
        launched_cmds.append(list(cmd))
        running_state["alive"] = True
        return _FakeLlamaProc()

    runtime = LlamaServerProcessManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        binary_path=tmp_path / "bin" / "llama-server.exe",
        popen_factory=_popen_llama,
        health_probe=lambda _url, _t: running_state["alive"],
    )

    payload = b"GGUF-EMBEDDED-LLAMA-SERVER-VALID"
    good_sha = __import__("hashlib").sha256(payload).hexdigest()

    def _opener(_req: urllib.request.Request, _timeout: float) -> _FakeRangeResponse:
        return _FakeRangeResponse([payload], status=200, headers={"Content-Length": str(len(payload))})

    mgr = LocalModelManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        http_opener=_opener,
        llama_runtime=runtime,
    )

    # 1. detect_engine prioritizes embedded llama_server
    eng = mgr.detect_engine()
    assert eng["engine"] == "llama_server"
    assert eng["available"] is True

    # 2. Bad SHA-256 fails closed and deletes .part file without promoting .gguf
    bad_job = mgr.start_download_and_activate(
        "qwen3.5-4b-q4",
        disk_free_gb=50.0,
        expected_sha256="0" * 64,
        run_sync=True,
    )
    assert bad_job["status"] == "failed"
    assert "SHA-256" in (bad_job.get("error") or "")
    assert not (tmp_path / "state" / "model_downloads" / "qwen3.5-4b-q4.gguf").exists()
    assert not (tmp_path / "state" / "model_downloads" / "qwen3.5-4b-q4.gguf.part").exists()

    # 3. Valid SHA-256 promotes .gguf and auto-launches embedded llama-server!
    ok_job = mgr.start_download_and_activate(
        "qwen3.5-4b-q4",
        disk_free_gb=50.0,
        expected_sha256=good_sha,
        run_sync=True,
    )
    assert ok_job["status"] == "completed"
    gguf_file = tmp_path / "state" / "model_downloads" / "qwen3.5-4b-q4.gguf"
    assert gguf_file.is_file()
    assert compute_file_sha256(gguf_file) == good_sha
    assert len(launched_cmds) == 1
    assert "--model" in launched_cmds[0] and str(gguf_file) in launched_cmds[0]
    assert runtime.status()["healthy"] is True
    runtime.close()


def test_model_gateway_multi_local_engine_priority_llama_lmstudio_ollama(tmp_path: Path) -> None:
    es = EmergencyStopController(state_path=tmp_path / "es.json")
    pp = PrivacyPolicyEngine(OperatingMode.LOCAL, emergency_stop=es)
    bm = BudgetManager(tmp_path / "budget.sqlite", emergency_stop=es)
    try:
        gw = ModelGateway(privacy_policy=pp, budget_manager=bm, emergency_stop=es)
        llama_mock = MockLLMClient(default_response="from-llama-server", model="qwen3.5-4b-q4")
        lms_mock = MockLLMClient(default_response="from-lmstudio", model="qwen/qwen3.5-4b")
        ollama_mock = MockLLMClient(default_response="from-ollama", model="qwen3:4b")

        llama_ad = LlamaServerAdapter(llm_client=llama_mock, available=True)
        lms_ad = LMStudioAdapter(llm_client=lms_mock, available=True)
        ollama_ad = OllamaAdapter(llm_client=ollama_mock, available=True)
        gw.register_provider(llama_ad)
        gw.register_provider(lms_ad)
        gw.register_provider(ollama_ad)

        # 1. All 3 ready -> embedded llama_server wins priority
        r1 = gw.generate(ModelRequest(task_id="t1", prompt="Merhaba"))
        assert r1.provider == "llama_server"
        assert r1.text == "from-llama-server"

        # 2. llama_server down -> falls back to lmstudio
        llama_ad._available_override = False
        r2 = gw.generate(ModelRequest(task_id="t2", prompt="Merhaba"))
        assert r2.provider == "lmstudio"
        assert r2.text == "from-lmstudio"

        # 3. Both llama_server & lmstudio down -> seamlessly falls back to Ollama!
        lms_ad._available_override = False
        r3 = gw.generate(ModelRequest(task_id="t3", prompt="Merhaba"))
        assert r3.provider == "ollama"
        assert r3.text == "from-ollama"
    finally:
        bm.close()


def test_http_api_llama_runtime_start_stop_gguf_security_and_ui(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    es = EmergencyStopController(state_path=tmp_path / "state" / "emergency_stop.json")

    # Place a discovered chat GGUF inside nested subdirectory of state/model_downloads
    nested_dir = tmp_path / "state" / "model_downloads" / "qwen"
    nested_dir.mkdir(parents=True, exist_ok=True)
    gguf_file = nested_dir / "local-test-4b.gguf"
    gguf_file.write_bytes(b"GGUF-TEST-MODEL-BYTES")

    # Place an unauthorized GGUF outside allowed model directories
    outside_gguf = tmp_path / "outside_evil.gguf"
    outside_gguf.write_bytes(b"GGUF-OUTSIDE-UNAUTHORIZED")

    launched_cmds: list[list[str]] = []
    running_state = {"alive": False}

    class _FakeLlamaProc:
        def __init__(self) -> None:
            self.pid = 7331
            self.terminated = False

        def poll(self) -> int | None:
            return None if not self.terminated else 0

        def terminate(self) -> None:
            self.terminated = True
            running_state["alive"] = False

        def wait(self, timeout: float | None = None) -> int:
            return 0

    def _popen_llama(cmd: list[str]) -> _FakeLlamaProc:
        launched_cmds.append(list(cmd))
        running_state["alive"] = True
        return _FakeLlamaProc()

    runtime = LlamaServerProcessManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        binary_path=tmp_path / "bin" / "llama-server.exe",
        popen_factory=_popen_llama,
        health_probe=lambda _url, _t: running_state["alive"],
    )
    fake_parts = [
        {"drive": "C:\\", "mountpoint": "C:\\", "fstype": "NTFS", "total_gb": 500.0, "free_gb": 120.0},
    ]
    mgr = LocalModelManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        llama_runtime=runtime,
        disk_partitions_fn=lambda: fake_parts,
    )
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        llm_client=MockLLMClient(model="initial-model"),
        emergency_stop=es,
        model_manager=mgr,
        llama_runtime=runtime,
        rate_limiter=EndpointRateLimiter({"login": (50, 60.0), "challenge": (100, 60.0), "mutation": (500, 60.0)}),
    )
    server = ReyaiHTTPServer(("127.0.0.1", 0), backend, ui_dir=repo_root / "ui")
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        sess_o = backend.security_sessions.create_session(role="owner", actor="local_owner")
        sess_v = backend.security_sessions.create_session(role="viewer", actor="viewer_user")
        hdr_o = {"Cookie": f"reyai_sid={sess_o['sid']}", "X-REYAI-CSRF": sess_o["csrf_token"], "Origin": base}
        hdr_v = {"Cookie": f"reyai_sid={sess_v['sid']}", "X-REYAI-CSRF": sess_v["csrf_token"], "Origin": base}

        def _req(hdr: dict[str, str], method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
            st, data, h = _http_json(f"{base}{path}", method=method, body=body, headers=hdr)
            if h.get("X-REYAI-CSRF"):
                hdr["X-REYAI-CSRF"] = h["X-REYAI-CSRF"]
            return st, data

        # 1. Advisor lists discovered nested GGUF
        st_adv, adv = _req(hdr_o, "GET", "/api/v1/models/advisor?refresh=1")
        assert st_adv == 200
        discovered = adv.get("local_gguf_files") or []
        assert any(Path(item["path"]) == gguf_file.resolve() for item in discovered)
        assert all(Path(item["path"]) != outside_gguf.resolve() for item in discovered)

        # 2. Viewer cannot start or stop runtime
        assert _req(hdr_v, "POST", "/api/v1/models/runtime/start", {"gguf_path": str(gguf_file)})[0] == 403
        assert _req(hdr_v, "POST", "/api/v1/models/runtime/stop", {})[0] == 403

        # 3. Owner cannot start an arbitrary GGUF outside allowed model dirs (fail-closed)
        st_unauth, err_unauth = _req(hdr_o, "POST", "/api/v1/models/runtime/start", {"gguf_path": str(outside_gguf)})
        assert st_unauth == 403
        assert err_unauth.get("error_code") in {"SECURITY_DENIED", "FORBIDDEN"}

        # 4. Owner starts discovered GGUF -> launches embedded llama-server and switches active_model
        st_start, r_start = _req(hdr_o, "POST", "/api/v1/models/runtime/start", {"gguf_path": str(gguf_file)})
        assert st_start == 200
        assert r_start["llama_runtime"]["healthy"] is True
        assert r_start["active_model"] == "local-test-4b"
        assert len(launched_cmds) == 1
        assert "--model" in launched_cmds[0] and str(gguf_file.resolve()) in launched_cmds[0]

        # 5. Owner stops runtime -> releases VRAM cleanly
        st_stop, r_stop = _req(hdr_o, "POST", "/api/v1/models/runtime/stop", {})
        assert st_stop == 200
        assert r_stop["llama_runtime"]["healthy"] is False

        # 6. UI contract check for runtime panel, 120s timeout, GPU loading button, custom target dir, and speed/ETA telemetry
        app_js = (repo_root / "ui" / "app.js").read_text(encoding="utf-8")
        for expected in (
            "llama-runtime-panel",
            "btn-llama-runtime-stop",
            "btn-launch-gguf",
            "input-custom-target-dir",
            "btn-save-target-dir",
            "model-progress-bytes",
            "model-progress-speed",
            "model-progress-eta",
            "/api/v1/models/runtime/start",
            "/api/v1/models/runtime/stop",
            "120000",
            "GPU'ya Yükleniyor...",
            "top-model-pill",
            "active-model-badge",
        ):
            assert expected in app_js
    finally:
        server.shutdown()
        server.server_close()
        backend.close()


def test_llama_runtime_hybrid_offload_memory_guard_flash_attn_and_stderr(tmp_path: Path) -> None:
    from local_runtime import DEFAULT_READY_TIMEOUT_SEC, plan_hybrid_offload

    assert DEFAULT_READY_TIMEOUT_SEC == 120.0

    # 1. 11.28 GB model on RTX 4060 (7.2 GB free VRAM, 31.3 GB free RAM) -> hybrid ~18-24 layers (NOT 999!)
    plan_big = plan_hybrid_offload(
        model_name="gpt-oss-20b-MXFP4.gguf",
        model_size_gb=11.28,
        free_vram_gb=7.2,
        total_vram_gb=8.0,
        free_ram_gb=31.3,
        total_ram_gb=32.0,
        ctx_size=8192,
    )
    assert plan_big["fits"] is True
    assert plan_big["mode"] == "hybrid_gpu_ram"
    assert 18 <= int(plan_big["n_gpu_layers"]) <= 24
    assert plan_big["ram_layers"] > 0

    # 2. Small 3.23 GB model on 7.2 GB free VRAM -> full GPU offload
    plan_small = plan_hybrid_offload(
        model_name="Qwen3.5-4B-Q6_K.gguf",
        model_size_gb=3.23,
        free_vram_gb=7.2,
        total_vram_gb=8.0,
        free_ram_gb=28.0,
        total_ram_gb=32.0,
        ctx_size=8192,
    )
    assert plan_small["fits"] is True
    assert plan_small["mode"] == "full_gpu"
    assert plan_small["n_gpu_layers"] == "999"

    # 3. Insufficient free_vram + free_ram -> clear Turkish warning before launch
    plan_oom = plan_hybrid_offload(
        model_name="gpt-oss-20b-MXFP4.gguf",
        model_size_gb=11.28,
        free_vram_gb=2.0,
        total_vram_gb=4.0,
        free_ram_gb=4.5,
        total_ram_gb=8.0,
        ctx_size=8192,
    )
    assert plan_oom["fits"] is False
    assert "Yetersiz bellek" in plan_oom["error"]

    # 4. Launch passes flash-attn, jinja, parallel, KV q8_0 on hybrid & surfaces stderr last line on crash
    es = EmergencyStopController(state_path=tmp_path / "es.json")
    gguf_file = tmp_path / "gpt-oss-20b-MXFP4.gguf"
    gguf_file.write_bytes(b"FAKE-GGUF-PAYLOAD")
    launched: list[list[str]] = []

    class _CrashingProc:
        def __init__(self) -> None:
            self.pid = 9901
            self.stderr = io.BytesIO(b"loading model...\ncudaMalloc failed: out of memory on GPU 0\n")

        def poll(self) -> int | None:
            return 1

        def terminate(self) -> None:
            pass

        def wait(self, timeout: float | None = None) -> int:
            return 1

    rt = LlamaServerProcessManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        binary_path=tmp_path / "bin" / "llama-server.exe",
        popen_factory=lambda cmd: (launched.append(list(cmd)), _CrashingProc())[1],
        health_probe=lambda _url, _t: False,
        memory_probe=lambda: {
            "has_gpu": True,
            "free_vram_gb": 7.2,
            "total_vram_gb": 8.0,
            "free_ram_gb": 31.3,
            "total_ram_gb": 32.0,
        },
        capability_probe=lambda _p: {
            "flash_attn_mode": "value",
            "supports_jinja": True,
            "supports_cache_type": True,
            "supports_parallel": True,
            "supports_threads": True,
        },
    )
    with pytest.raises(RuntimeError, match="cudaMalloc failed: out of memory"):
        rt.start_model(gguf_file, model_size_gb_override=11.28, ready_timeout_sec=2.0)

    assert len(launched) == 1
    cmd = launched[0]
    ngl_val = int(cmd[cmd.index("-ngl") + 1])
    assert 18 <= ngl_val <= 24
    assert "--flash-attn" in cmd and cmd[cmd.index("--flash-attn") + 1] == "on"
    assert "--jinja" in cmd
    assert "--parallel" in cmd and cmd[cmd.index("--parallel") + 1] == "1"
    assert "--cache-type-k" in cmd and "q8_0" in cmd
    rt.close()


def test_llama_runtime_gateway_sync_and_auto_ready_startup(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    proj_skills = tmp_path / "proj_skills"
    proj_skills.mkdir(parents=True, exist_ok=True)
    es = EmergencyStopController(state_path=tmp_path / "state" / "emergency_stop.json")

    dl_dir = tmp_path / "state" / "model_downloads"
    dl_dir.mkdir(parents=True, exist_ok=True)
    gguf_file = dl_dir / "gpt-oss-20b-MXFP4.gguf"
    gguf_file.write_bytes(b"FAKE-GGUF")

    running_state = {"alive": False}

    class _OkProc:
        pid = 8123

        def poll(self) -> int | None:
            return None if running_state["alive"] else 0

        def terminate(self) -> None:
            running_state["alive"] = False

        def wait(self, timeout: float | None = None) -> int:
            return 0

    def _popen(_cmd: list[str]) -> _OkProc:
        running_state["alive"] = True
        return _OkProc()

    rt = LlamaServerProcessManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        binary_path=tmp_path / "bin" / "llama-server.exe",
        popen_factory=_popen,
        health_probe=lambda _url, _t: running_state["alive"],
        memory_probe=lambda: {"has_gpu": True, "free_vram_gb": 7.0, "total_vram_gb": 8.0, "free_ram_gb": 30.0, "total_ram_gb": 32.0},
    )
    mgr = LocalModelManager(
        state_dir=tmp_path / "state",
        emergency_stop=es,
        llama_runtime=rt,
        disk_partitions_fn=lambda: [{"drive": "C:\\", "mountpoint": "C:\\", "fstype": "NTFS", "total_gb": 500.0, "free_gb": 120.0}],
    )
    backend = ReyaiUIBackend(
        repo_root=repo_root,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        global_skills_dir=repo_root / "skills" / "global",
        project_skills_dir=proj_skills,
        llm_client=MockLLMClient(model="old-lmstudio-model"),
        emergency_stop=es,
        model_manager=mgr,
        llama_runtime=rt,
    )
    try:
        # Simulate LM Studio being offline so auto-ready picks the local GGUF and starts embedded llama-server
        backend.model_gateway._providers["lmstudio"]._available_override = False  # type: ignore[attr-defined]
        backend.model_gateway._providers["llama_server"]._client = MockLLMClient(
            model="gpt-oss-20b-MXFP4",
            default_response="Gömülü llama-server yanıtı!",
        )

        auto_res = backend.ensure_default_local_model_ready(background=False)
        assert auto_res["action"] == "started"
        assert auto_res["provider"] == "llama_server"
        assert auto_res["model"] == "gpt-oss-20b-MXFP4"

        # Intelligence status & subsequent chat automatically reflect llama_server + loaded GGUF alias
        intel = backend.get_intelligence_status()
        assert intel["active_model_summary"]["provider"] == "llama_server"
        assert intel["active_model_summary"]["model"] == "gpt-oss-20b-MXFP4"

        chat_res = backend.chat({"message": "Merhaba test", "_verified_actor": "local_owner"})
        assert chat_res["provider"] == "llama_server"
        assert chat_res["model_name"] == "gpt-oss-20b-MXFP4"
        assert "Gömülü llama-server" in chat_res["reply"]
    finally:
        backend.close()

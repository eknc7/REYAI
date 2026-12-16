"""REYAI Tek Tıkla Masaüstü Başlatıcısı (Windows, penceresiz arka plan akışı).

1. LM Studio yerel sunucusunu (127.0.0.1:1234) kontrol eder; kapalıysa `lms server start` ile başlatır.
2. Yüklü sohbet modeli yoksa `qwen/qwen3.5-4b` (veya diskteki ilk sohbet modeli) yükler.
3. REYAI yerel sunucusunu (127.0.0.1:8765) kontrol eder; kapalıysa arka planda başlatıp 200 OK bekler.
4. Edge veya Chrome'u `--app=http://127.0.0.1:8765` ile bağımsız masaüstü uygulaması penceresi olarak açar.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent
LMSTUDIO_MODELS_URL = "http://127.0.0.1:1234/v1/models"
LLAMA_SERVER_MODELS_URL = "http://127.0.0.1:1235/v1/models"
OLLAMA_TAGS_URL = "http://127.0.0.1:11434/api/tags"
REYAI_BASE_URL = "http://127.0.0.1:8765"
REYAI_HEALTH_URL = f"{REYAI_BASE_URL}/api/v1/system/health"
DEFAULT_CHAT_MODEL = "qwen/qwen3.5-4b"

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)


def _no_proxy_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _win_creation_flags(*, detached: bool = False) -> int:
    if os.name != "nt":
        return 0
    return (CREATE_NO_WINDOW | DETACHED_PROCESS) if detached else CREATE_NO_WINDOW


def _log(message: str) -> None:
    try:
        logs_dir = REPO_ROOT / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        with (logs_dir / "reyai_launcher.log").open("a", encoding="utf-8") as fh:
            fh.write(f"[{ts}] {message}\n")
    except Exception:
        pass


def find_lms_cli() -> str | None:
    """Locate LM Studio CLI (`lms.exe`) if installed."""
    candidates = [
        Path.home() / ".lmstudio" / "bin" / "lms.exe",
        Path.home() / ".lmstudio" / "bin" / "lms",
    ]
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return shutil.which("lms")


def find_python_executable(*, prefer_windowless: bool = True, repo_root: Path | None = None) -> str:
    """Find Python executable, prioritizing project-local `.venv\\Scripts\\pythonw.exe` (windowless)."""
    base_root = Path(repo_root).resolve() if repo_root else REPO_ROOT
    names = ("pythonw.exe", "python.exe") if (os.name == "nt" and prefer_windowless) else ("python.exe", "python")
    search_roots = [
        base_root / ".venv" / "Scripts",
        base_root.parent / ".venv" / "Scripts",
        base_root / ".venv" / "bin",
        base_root.parent / ".venv" / "bin",
    ]
    for folder in search_roots:
        for name in names:
            cand = folder / name
            if cand.is_file():
                return str(cand)
    if os.name == "nt" and prefer_windowless:
        pyw = Path(sys.executable).with_name("pythonw.exe")
        if pyw.is_file():
            return str(pyw)
    return sys.executable


def find_app_browser() -> str | None:
    """Find Edge or Chrome executable on Windows for frameless `--app=` window mode."""
    program_files = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    program_files_x86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    local_app = os.environ.get("LOCALAPPDATA", "")

    candidates = [
        Path(program_files_x86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(program_files) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(program_files) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(program_files_x86) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    if local_app:
        candidates.append(Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe")

    for cand in candidates:
        if cand.is_file():
            return str(cand)
    for name in ("msedge", "chrome", "google-chrome", "chromium"):
        found = shutil.which(name)
        if found:
            return found
    return None


def fetch_lmstudio_models(timeout: float = 2.0) -> tuple[bool, list[str]]:
    """Query local LM Studio `/v1/models` and return (reachable, chat_model_ids)."""
    try:
        req = urllib.request.Request(LMSTUDIO_MODELS_URL, method="GET")
        with _no_proxy_opener().open(req, timeout=timeout) as resp:
            if not (200 <= int(getattr(resp, "status", 200)) < 300):
                return False, []
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        models = [
            str(item["id"])
            for item in (data.get("data") or [])
            if isinstance(item, dict) and item.get("id") and "embed" not in str(item["id"]).lower()
        ]
        return True, models
    except Exception:
        return False, []


def _run_lms_quiet(lms_cli: str, args: list[str], *, timeout: float = 45.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            [lms_cli, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=_win_creation_flags(detached=False),
            check=False,
        )
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        return proc.returncode, out.strip()
    except Exception as exc:
        return 1, str(exc)


def _list_loaded_lms_models(lms_cli: str) -> list[str]:
    rc, out = _run_lms_quiet(lms_cli, ["ps", "--json"], timeout=8.0)
    if rc == 0 and out:
        try:
            parsed = json.loads(out)
            if isinstance(parsed, list):
                ids: list[str] = []
                for item in parsed:
                    if isinstance(item, dict):
                        mid = str(item.get("identifier") or item.get("modelKey") or item.get("path") or "").strip()
                        if mid and "embed" not in mid.lower():
                            ids.append(mid)
                return ids
        except json.JSONDecodeError:
            pass
    return []


def _list_downloaded_lms_models(lms_cli: str) -> list[str]:
    rc, out = _run_lms_quiet(lms_cli, ["ls", "--json"], timeout=10.0)
    if rc == 0 and out:
        try:
            parsed = json.loads(out)
            if isinstance(parsed, list):
                ids: list[str] = []
                for item in parsed:
                    if isinstance(item, dict):
                        if str(item.get("type", "")).lower() == "embedding":
                            continue
                        mid = str(item.get("modelKey") or item.get("path") or "").strip()
                        if mid and "embed" not in mid.lower():
                            ids.append(mid)
                return ids
        except json.JSONDecodeError:
            pass
    return []


def _probe_local_engine_endpoint(url: str, timeout: float = 1.2) -> bool:
    try:
        req = urllib.request.Request(url, method="GET")
        with _no_proxy_opener().open(req, timeout=timeout) as resp:
            return 200 <= int(getattr(resp, "status", 200)) < 300
    except Exception:
        return False


def ensure_lmstudio_ready(
    *,
    preferred_model: str = DEFAULT_CHAT_MODEL,
    wait_timeout: float = 25.0,
) -> dict[str, Any]:
    """Ensure a local model engine is ready (embedded llama-server -> LM Studio -> Ollama)."""
    if _probe_local_engine_endpoint(LLAMA_SERVER_MODELS_URL, timeout=1.0):
        _log("Gomulu llama-server (127.0.0.1:1235) zaten hazir.")
        return {"reachable": True, "engine": "llama_server", "lms_cli": None, "loaded_models": ["llama_server"]}

    reachable, api_models = fetch_lmstudio_models(timeout=1.5)
    lms_cli = find_lms_cli()

    if not reachable and lms_cli:
        _log(f"LM Studio kapali; baslatiliyor: {lms_cli} server start")
        _run_lms_quiet(lms_cli, ["server", "start"], timeout=20.0)
        deadline = time.monotonic() + max(2.0, float(wait_timeout))
        while time.monotonic() < deadline:
            reachable, api_models = fetch_lmstudio_models(timeout=1.5)
            if reachable:
                break
            time.sleep(0.75)

    if not reachable and _probe_local_engine_endpoint(OLLAMA_TAGS_URL, timeout=1.0):
        _log("Yerel Ollama (127.0.0.1:11434) hazir.")
        return {"reachable": True, "engine": "ollama", "lms_cli": lms_cli, "loaded_models": ["ollama"]}

    loaded_models: list[str] = []
    if reachable and lms_cli:
        loaded_models = _list_loaded_lms_models(lms_cli)
        if not loaded_models:
            downloaded = _list_downloaded_lms_models(lms_cli) or api_models
            target = preferred_model
            if downloaded and preferred_model not in downloaded:
                # Prefer qwen3.5 if present, otherwise first non-embed model on disk
                qwen_match = next((m for m in downloaded if "qwen3.5" in m.lower()), None)
                target = qwen_match or downloaded[0]
            _log(f"Yuklu model bulunamadi; yukleniyor: {target}")
            rc, out = _run_lms_quiet(lms_cli, ["load", target, "-y"], timeout=45.0)
            if rc != 0:
                rc, out = _run_lms_quiet(lms_cli, ["load", target], timeout=45.0)
            _log(f"lms load sonuc (rc={rc}): {out[:160]}")
            loaded_models = _list_loaded_lms_models(lms_cli) or ([target] if rc == 0 else [])

    return {
        "reachable": reachable,
        "lms_cli": lms_cli,
        "loaded_models": loaded_models or api_models,
    }


def is_reyai_server_healthy(timeout: float = 1.5) -> bool:
    """Return True if REYAI local HTTP server returns 200 OK on /api/v1/system/health."""
    try:
        req = urllib.request.Request(REYAI_HEALTH_URL, method="GET")
        with _no_proxy_opener().open(req, timeout=timeout) as resp:
            return int(getattr(resp, "status", 0)) == 200
    except Exception:
        return False


def ensure_reyai_server_ready(*, wait_timeout: float = 20.0) -> bool:
    """Start reyai_ui_server.py silently in background if not already running, wait for 200 OK."""
    if is_reyai_server_healthy():
        return True

    py_exe = find_python_executable(prefer_windowless=True)
    server_script = REPO_ROOT / "reyai_ui_server.py"
    logs_dir = REPO_ROOT / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / "reyai_server.log"

    _log(f"REYAI sunucusu baslatiliyor: {py_exe} {server_script}")
    with log_path.open("a", encoding="utf-8") as log_fh:
        subprocess.Popen(
            [py_exe, "-u", str(server_script), "--host", "127.0.0.1", "--port", "8765"],
            cwd=str(REPO_ROOT),
            stdout=log_fh,
            stderr=log_fh,
            stdin=subprocess.DEVNULL,
            creationflags=_win_creation_flags(detached=True),
        )

    deadline = time.monotonic() + max(3.0, float(wait_timeout))
    while time.monotonic() < deadline:
        if is_reyai_server_healthy(timeout=1.5):
            _log("REYAI sunucusu 200 OK ile hazir.")
            return True
        time.sleep(0.4)
    _log("REYAI sunucusu zaman asimi icinde hazir olmadi.")
    return False


def open_reyai_window(url: str = REYAI_BASE_URL) -> str:
    """Open REYAI in a frameless Edge/Chrome `--app=` window, or fallback to default browser."""
    browser = find_app_browser()
    if browser:
        _log(f"Uygulama penceresi aciliyor: {browser} --app={url}")
        subprocess.Popen(
            [browser, f"--app={url}"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_win_creation_flags(detached=True),
        )
        return f"app:{browser}"
    _log(f"Varsayilan tarayici aciliyor: {url}")
    webbrowser.open(url)
    return "webbrowser"


def launch_reyai(
    *,
    no_browser: bool = False,
    skip_lms: bool = False,
    model: str = DEFAULT_CHAT_MODEL,
    enable_tray: bool = False,
) -> dict[str, Any]:
    """Single-instance launcher flow: reuse running 127.0.0.1:8765 server or start silently, then open app window."""
    already_running = is_reyai_server_healthy()
    if already_running:
        _log("REYAI sunucusu (127.0.0.1:8765) zaten arka planda calisiyor; ikinci ornek baslatilmadi.")
        opened = None if no_browser else open_reyai_window(REYAI_BASE_URL)
        tray_res = run_tray_if_requested(enable_tray=enable_tray)
        return {
            "ok": True,
            "already_running": True,
            "server_started": False,
            "window_mode": opened,
            "tray": tray_res,
        }

    if not skip_lms:
        ensure_lmstudio_ready(preferred_model=model)

    ok = ensure_reyai_server_ready()
    if not ok:
        return {"ok": False, "already_running": False, "server_started": False, "window_mode": None, "tray": None}

    opened = None if no_browser else open_reyai_window(REYAI_BASE_URL)
    tray_res = run_tray_if_requested(enable_tray=enable_tray)
    return {
        "ok": True,
        "already_running": False,
        "server_started": True,
        "window_mode": opened,
        "tray": tray_res,
    }


def run_tray_if_requested(*, enable_tray: bool = False) -> dict[str, Any] | None:
    """Start optional System Tray & Alt+Space hotkey loop with graceful fallback if pystray/Pillow missing."""
    if not enable_tray:
        return None
    try:
        from reyai_tray import ReyaiSystemTray, is_tray_available

        if not is_tray_available():
            _log("pystray veya Pillow kurulu degil; standart masaustu penceresi ile devam ediliyor.")
            return {"ok": False, "fallback": True, "reason": "pystray_or_pillow_missing"}
        tray = ReyaiSystemTray(url=REYAI_BASE_URL)
        return tray.run()
    except Exception as exc:
        _log(f"Sistem tepsisi baslatilamadi (fallback): {exc}")
        return {"ok": False, "fallback": True, "reason": str(exc)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="REYAI Tek Tikla Masaustu Baslaticisi")
    parser.add_argument("--no-browser", action="store_true", help="Tarayici penceresini acmadan yalniz servisleri hazirla")
    parser.add_argument("--skip-lms", action="store_true", help="LM Studio kontrolunu atla")
    parser.add_argument("--model", default=DEFAULT_CHAT_MODEL, help="Varsayilan sohbet modeli")
    parser.add_argument("--tray", action="store_true", help="Sistem tepsisi (tray) ve Alt+Space global kisayolunu baslat")
    args = parser.parse_args(argv)

    res = launch_reyai(
        no_browser=args.no_browser,
        skip_lms=args.skip_lms,
        model=args.model,
        enable_tray=args.tray,
    )
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

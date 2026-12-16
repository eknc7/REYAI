"""REYAI Windows System Tray & Non-Admin Global Hotkey (`Alt + Space`).

Provides:
- Non-admin Windows global hotkey (`Alt + Space`) via `ctypes.windll.user32.RegisterHotKey`.
- Minimal System Tray menu with exactly 3 actions: "REYAI'yi Aç", "VRAM Boşalt", "Çıkış".
- Clean headless/dependency-safe fallback: if `pystray` or `Pillow` is absent (or on non-Windows),
  never crashes the desktop launcher. All Win32/GUI calls are injectable for offline unit tests.
"""

from __future__ import annotations

import ctypes
import http.cookiejar
import json
import os
import threading
import urllib.request
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_REYAI_URL = "http://127.0.0.1:8765"

# Win32 Hotkey constants (no admin privileges required)
MOD_ALT = 0x0001
MOD_NOREPEAT = 0x4000
VK_SPACE = 0x20
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
SW_RESTORE = 9
HOTKEY_ID = 0x5245  # 'RE'

TRAY_MENU_LABELS: tuple[str, str, str] = (
    "REYAI'yi Aç",
    "VRAM Boşalt",
    "Çıkış",
)


def is_tray_available(*, pystray_mod: Any = None, pil_image_mod: Any = None) -> bool:
    """Return True if pystray and Pillow (PIL.Image) are importable."""
    try:
        if pystray_mod is None:
            import pystray  # type: ignore[import-untyped]  # noqa: F401
        if pil_image_mod is None:
            from PIL import Image  # type: ignore[import-untyped]  # noqa: F401
        return True
    except Exception:
        return False


def _load_tray_icon_image(pil_image_mod: Any = None) -> Any:
    if pil_image_mod is None:
        from PIL import Image  # type: ignore[import-untyped]

        pil_image_mod = Image
    ico_path = REPO_ROOT / "ui" / "assets" / "brand" / "reyai.ico"
    if ico_path.is_file():
        try:
            return pil_image_mod.open(str(ico_path))
        except Exception:
            pass
    # Fallback crisp Mor Reyhan square icon
    return pil_image_mod.new("RGBA", (64, 64), (88, 86, 214, 255))


def focus_reyai_window(*, user32: Any = None, title_substring: str = "REYAI") -> bool:
    """Bring an existing visible REYAI `--app=` window to the foreground on Windows."""
    if user32 is None:
        if os.name != "nt":
            return False
        try:
            user32 = ctypes.windll.user32
        except Exception:
            return False

    needle = str(title_substring or "REYAI").lower()
    matched_hwnd: list[int] = []

    try:
        enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    except AttributeError:
        # Non-Windows test mock path
        enum_proc_type = None  # type: ignore[assignment]

    def _callback(hwnd: Any, _lparam: Any) -> bool:
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = int(user32.GetWindowTextLengthW(hwnd) or 0)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if needle in buf.value.lower():
                matched_hwnd.append(int(hwnd))
                return False
        except Exception:
            pass
        return True

    try:
        cb = enum_proc_type(_callback) if enum_proc_type is not None else _callback
        user32.EnumWindows(cb, 0)
    except Exception:
        return False

    if not matched_hwnd:
        return False
    hwnd = matched_hwnd[0]
    try:
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def bring_reyai_to_front(
    *,
    url: str = DEFAULT_REYAI_URL,
    focus_fn: Callable[[], bool] | None = None,
    open_window_fn: Callable[[str], Any] | None = None,
) -> str:
    """Focus existing REYAI window if open; otherwise open a fresh `--app=` window."""
    do_focus = focus_fn or focus_reyai_window
    try:
        if do_focus():
            return "focused"
    except Exception:
        pass
    if open_window_fn is None:
        from reyai_launcher import open_reyai_window

        open_window_fn = open_reyai_window
    open_window_fn(url)
    return "opened"


def release_vram_via_api(
    *,
    base_url: str = DEFAULT_REYAI_URL,
    opener: urllib.request.OpenerDirector | None = None,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Stop embedded llama-server via local authenticated loopback API to release GPU VRAM."""
    clean_base = str(base_url or DEFAULT_REYAI_URL).rstrip("/")
    jar = http.cookiejar.CookieJar()
    eff_opener = opener or urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPCookieProcessor(jar),
    )
    try:
        login_req = urllib.request.Request(
            f"{clean_base}/api/v1/security/session/local-auto",
            data=b"{}",
            method="POST",
            headers={"Content-Type": "application/json", "Origin": clean_base},
        )
        with eff_opener.open(login_req, timeout=timeout) as resp:
            csrf = resp.headers.get("X-REYAI-CSRF") or ""
            raw = resp.read().decode("utf-8", errors="replace")
            if not csrf and raw.strip():
                try:
                    csrf = str(json.loads(raw).get("csrf_token") or "")
                except Exception:
                    csrf = ""
        stop_req = urllib.request.Request(
            f"{clean_base}/api/v1/models/runtime/stop",
            data=b"{}",
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Origin": clean_base,
                "X-REYAI-CSRF": csrf,
            },
        )
        with eff_opener.open(stop_req, timeout=timeout) as resp2:
            raw2 = resp2.read().decode("utf-8", errors="replace")
            data = json.loads(raw2) if raw2.strip() else {}
            return {"ok": True, "status": int(getattr(resp2, "status", 200)), "data": data}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("message", ctypes.c_uint),
        ("wParam", ctypes.c_size_t),
        ("lParam", ctypes.c_ssize_t),
        ("time", ctypes.c_uint),
        ("pt_x", ctypes.c_long),
        ("pt_y", ctypes.c_long),
    ]


class GlobalHotkeyListener:
    """Non-admin Windows `Alt + Space` global hotkey listener running on a daemon thread."""

    def __init__(
        self,
        *,
        on_activate: Callable[[], Any],
        user32: Any = None,
        kernel32: Any = None,
        hotkey_id: int = HOTKEY_ID,
        modifiers: int = MOD_ALT | MOD_NOREPEAT,
        vk: int = VK_SPACE,
    ) -> None:
        self.on_activate = on_activate
        self._user32 = user32
        self._kernel32 = kernel32
        self.hotkey_id = int(hotkey_id)
        self.modifiers = int(modifiers)
        self.vk = int(vk)
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self._stop_event = threading.Event()
        self.registered = False
        self._start_ok = False

    def _resolve_win32(self) -> tuple[Any, Any] | None:
        if self._user32 is not None:
            return self._user32, self._kernel32
        if os.name != "nt":
            return None
        try:
            return ctypes.windll.user32, ctypes.windll.kernel32
        except Exception:
            return None

    def start(self, *, wait_timeout: float = 2.0) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return self.registered
        pair = self._resolve_win32()
        if pair is None:
            return False
        self._stop_event.clear()
        self._ready.clear()
        self._start_ok = False
        self._thread = threading.Thread(
            target=self._run_loop,
            args=pair,
            name="reyai-global-hotkey",
            daemon=True,
        )
        self._thread.start()
        self._ready.wait(timeout=wait_timeout)
        return self._start_ok

    def _run_loop(self, user32: Any, kernel32: Any) -> None:
        try:
            if kernel32 is not None and hasattr(kernel32, "GetCurrentThreadId"):
                self._thread_id = int(kernel32.GetCurrentThreadId())
            ok = bool(user32.RegisterHotKey(None, self.hotkey_id, self.modifiers, self.vk))
            self.registered = ok
            self._start_ok = ok
            self._ready.set()
            if not ok:
                return
            msg = _MSG()
            while not self._stop_event.is_set():
                ret = int(user32.GetMessageW(ctypes.byref(msg), None, 0, 0))
                if ret <= 0:
                    break
                if int(msg.message) == WM_HOTKEY and int(msg.wParam) == self.hotkey_id:
                    try:
                        self.on_activate()
                    except Exception:
                        pass
        except Exception:
            self._ready.set()
        finally:
            if self.registered:
                try:
                    user32.UnregisterHotKey(None, self.hotkey_id)
                except Exception:
                    pass
                self.registered = False

    def stop(self) -> None:
        self._stop_event.set()
        pair = self._resolve_win32()
        if pair is not None and self._thread_id is not None:
            user32, _ = pair
            try:
                user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        th = self._thread
        if th is not None and th.is_alive():
            th.join(timeout=2.0)
        self._thread = None


class ReyaiSystemTray:
    """Lightweight REYAI system tray controller with Alt+Space global hotkey."""

    def __init__(
        self,
        *,
        url: str = DEFAULT_REYAI_URL,
        open_window_fn: Callable[[], Any] | None = None,
        release_vram_fn: Callable[[], Any] | None = None,
        on_exit: Callable[[], Any] | None = None,
        pystray_mod: Any = None,
        pil_image_mod: Any = None,
        user32: Any = None,
        kernel32: Any = None,
    ) -> None:
        self.url = str(url or DEFAULT_REYAI_URL)
        self._open_window_fn = open_window_fn or (lambda: bring_reyai_to_front(url=self.url))
        self._release_vram_fn = release_vram_fn or (lambda: release_vram_via_api(base_url=self.url))
        self._on_exit = on_exit
        self._pystray_mod = pystray_mod
        self._pil_image_mod = pil_image_mod
        self._icon: Any = None
        self.hotkey = GlobalHotkeyListener(
            on_activate=self._handle_open,
            user32=user32,
            kernel32=kernel32,
        )

    def _handle_open(self, *_args: Any) -> Any:
        return self._open_window_fn()

    def _handle_vram_release(self, *_args: Any) -> Any:
        return self._release_vram_fn()

    def _handle_exit(self, icon: Any = None, *_args: Any) -> None:
        self.stop()
        target = icon or self._icon
        if target is not None and hasattr(target, "stop"):
            try:
                target.stop()
            except Exception:
                pass
        if self._on_exit is not None:
            try:
                self._on_exit()
            except Exception:
                pass

    def build_icon(self) -> Any:
        pystray = self._pystray_mod
        if pystray is None:
            import pystray as _pystray  # type: ignore[import-untyped]

            pystray = _pystray
        img = _load_tray_icon_image(self._pil_image_mod)
        menu = pystray.Menu(
            pystray.MenuItem(TRAY_MENU_LABELS[0], self._handle_open, default=True),
            pystray.MenuItem(TRAY_MENU_LABELS[1], self._handle_vram_release),
            pystray.MenuItem(TRAY_MENU_LABELS[2], self._handle_exit),
        )
        self._icon = pystray.Icon("REYAI", img, "REYAI — Yerel Yapay Zeka Asistanı", menu)
        return self._icon

    def run(self) -> dict[str, Any]:
        """Start Alt+Space hotkey listener and run the system tray loop (graceful fallback if unavailable)."""
        if not is_tray_available(pystray_mod=self._pystray_mod, pil_image_mod=self._pil_image_mod):
            return {"ok": False, "fallback": True, "reason": "pystray_or_pillow_missing"}
        hotkey_ok = self.hotkey.start()
        try:
            icon = self.build_icon()
            icon.run()
            return {"ok": True, "fallback": False, "hotkey_registered": hotkey_ok}
        finally:
            self.stop()

    def stop(self) -> None:
        self.hotkey.stop()
        if self._icon is not None and hasattr(self._icon, "stop"):
            try:
                self._icon.stop()
            except Exception:
                pass

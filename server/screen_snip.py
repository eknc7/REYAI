"""Lightweight, headless-safe Windows Screen Snip helper for REYAI Vision integration.

Uses `tkinter` translucent area selection + `PIL.ImageGrab` with clean dependency injection
so automated/headless test environments can mock both region selection and image capture.
"""

from __future__ import annotations

import base64
import io
import os
import time
from typing import Any, Callable

MAX_SNIP_PNG_BYTES = 8 * 1024 * 1024  # Matches Vision 8 MB cap


def _enable_windows_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes

        user32 = ctypes.windll.user32
        # Per-Monitor Aware v2 (-4) if available, fallback to SetProcessDPIAware
        if hasattr(user32, "SetProcessDpiAwarenessContext"):
            user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        elif hasattr(user32, "SetProcessDPIAware"):
            user32.SetProcessDPIAware()
    except Exception:
        pass


def _default_tk_select_region(timeout: float = 60.0) -> tuple[int, int, int, int] | None:
    """Open a lightweight translucent fullscreen overlay to select a screen rectangle.

    Pressing Esc or releasing a tiny (<5px) selection returns None (cancelled).
    """
    try:
        import tkinter as tk
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"Ekran kırpma arayüzü (tkinter) kullanılamıyor: {exc}") from exc

    _enable_windows_dpi_awareness()
    result: dict[str, Any] = {"bbox": None, "cancelled": False}
    start_pt: dict[str, int | None] = {"x": None, "y": None}
    rect_id: dict[str, int | None] = {"id": None}

    root = tk.Tk()
    try:
        root.withdraw()
        root.overrideredirect(True)
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        root.geometry(f"{sw}x{sh}+0+0")
        root.attributes("-topmost", True)
        try:
            root.attributes("-alpha", 0.28)
        except Exception:
            pass
        root.configure(bg="#0C0D0F")
        canvas = tk.Canvas(root, cursor="cross", bg="#0C0D0F", highlightthickness=0)
        canvas.pack(fill=tk.BOTH, expand=True)

        canvas.create_text(
            sw // 2,
            38,
            text="REYAI Ekran Kırp & Sor — Bir alan seçin (İptal: Esc)",
            fill="#FFFFFF",
            font=("Segoe UI", 13, "bold"),
        )

        def _cancel(_event: Any = None) -> None:
            result["cancelled"] = True
            result["bbox"] = None
            root.quit()

        def _on_down(event: Any) -> None:
            start_pt["x"] = int(event.x_root)
            start_pt["y"] = int(event.y_root)
            if rect_id["id"] is not None:
                canvas.delete(rect_id["id"])
            rect_id["id"] = canvas.create_rectangle(
                event.x,
                event.y,
                event.x,
                event.y,
                outline="#5856D6",
                width=2,
                fill="#FFFFFF",
                stipple="gray25",
            )

        def _on_move(event: Any) -> None:
            if start_pt["x"] is None or rect_id["id"] is None:
                return
            x0 = start_pt["x"] - root.winfo_rootx()
            y0 = start_pt["y"] - root.winfo_rooty()
            canvas.coords(rect_id["id"], x0, y0, event.x, event.y)

        def _on_up(event: Any) -> None:
            if start_pt["x"] is None or start_pt["y"] is None:
                _cancel()
                return
            x1, y1 = int(start_pt["x"]), int(start_pt["y"])
            x2, y2 = int(event.x_root), int(event.y_root)
            left, right = sorted((x1, x2))
            top, bottom = sorted((y1, y2))
            if (right - left) < 5 or (bottom - top) < 5:
                _cancel()
                return
            result["bbox"] = (left, top, right, bottom)
            root.quit()

        canvas.bind("<ButtonPress-1>", _on_down)
        canvas.bind("<B1-Motion>", _on_move)
        canvas.bind("<ButtonRelease-1>", _on_up)
        canvas.bind("<ButtonPress-3>", _cancel)
        root.bind("<Escape>", _cancel)

        if timeout > 0:
            root.after(int(max(1.0, float(timeout)) * 1000), _cancel)

        root.deiconify()
        root.focus_force()
        root.mainloop()
    finally:
        try:
            root.destroy()
        except Exception:
            pass

    if result["cancelled"] or result["bbox"] is None:
        return None
    return tuple(int(v) for v in result["bbox"])  # type: ignore[return-value]


def _default_pil_grab_png(bbox: tuple[int, int, int, int]) -> tuple[bytes, int, int]:
    """Capture screen region `bbox` via Pillow ImageGrab and return (png_bytes, width, height)."""
    try:
        from PIL import ImageGrab  # type: ignore[import-untyped]
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"Pillow (PIL.ImageGrab) kurulu değil: {exc}") from exc

    # Brief pause so translucent overlay is fully dismissed before capture
    time.sleep(0.08)
    try:
        img = ImageGrab.grab(bbox=bbox, all_screens=True)
    except TypeError:
        img = ImageGrab.grab(bbox=bbox)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    raw = buf.getvalue()
    w, h = img.size
    return raw, int(w), int(h)


def capture_screen_snip(
    *,
    selector_fn: Callable[[], tuple[int, int, int, int] | None] | None = None,
    grab_fn: Callable[[tuple[int, int, int, int]], tuple[bytes, int, int]] | None = None,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Capture a user-selected screen region as a Vision-ready PNG data URL.

    Returns `{"ok": True, "cancelled": True}` cleanly if the user cancels (e.g. Esc).
    """
    select = selector_fn or (lambda: _default_tk_select_region(timeout=timeout))
    grab = grab_fn or _default_pil_grab_png

    bbox = select()
    if bbox is None:
        return {"ok": True, "cancelled": True}

    if not isinstance(bbox, (tuple, list)) or len(bbox) != 4:
        raise ValueError("Geçersiz kırpma koordinatları.")
    left, top, right, bottom = (int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3]))
    if right <= left or bottom <= top:
        return {"ok": True, "cancelled": True}

    png_bytes, width, height = grab((left, top, right, bottom))
    if not png_bytes:
        raise ValueError("Kırpılan ekran görüntüsü boş.")
    if len(png_bytes) > MAX_SNIP_PNG_BYTES:
        raise ValueError("Ekran görüntüsü 8 MB sınırını aşıyor; daha küçük bir alan seçin.")

    b64 = base64.b64encode(png_bytes).decode("ascii")
    ts = time.strftime("%Y%m%d_%H%M%S")
    return {
        "ok": True,
        "cancelled": False,
        "filename": f"ekran_kirpma_{ts}.png",
        "mime_type": "image/png",
        "width": int(width),
        "height": int(height),
        "size_bytes": len(png_bytes),
        "data_url": f"data:image/png;base64,{b64}",
    }

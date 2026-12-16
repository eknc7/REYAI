"""Windows Masaustune tek tikla 'REYAI' kisayolu olusturur."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent


def _resolve_desktop_dir() -> Path:
    if os.name == "nt":
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
            capture_output=True,
            text=True,
            check=False,
        )
        raw = (proc.stdout or "").strip()
        if raw and Path(raw).is_dir():
            return Path(raw)
    return Path.home() / "Desktop"


def _pick_icon_location() -> str:
    ico = REPO_ROOT / "ui" / "assets" / "brand" / "reyai.ico"
    if ico.is_file():
        return f"{ico},0"
    edge_paths = [
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    ]
    for edge in edge_paths:
        if edge.is_file():
            return f"{edge},0"
    return r"%SystemRoot%\System32\shell32.dll,220"


def create_desktop_shortcut(*, desktop_dir: Path | None = None) -> Path:
    """Create REYAI.lnk on the Windows Desktop pointing cleanly to Start_REYAI.vbs."""
    if os.name != "nt":
        raise RuntimeError("Masaustu kisayolu olusturma yalnizca Windows uzerinde desteklenir.")

    vbs_path = (REPO_ROOT / "Start_REYAI.vbs").resolve()
    if not vbs_path.is_file():
        raise FileNotFoundError(f"Start_REYAI.vbs bulunamadi: {vbs_path}")

    target_desktop = (desktop_dir or _resolve_desktop_dir()).resolve()
    target_desktop.mkdir(parents=True, exist_ok=True)
    shortcut_path = target_desktop / "REYAI.lnk"
    icon_loc = _pick_icon_location()

    def _ps_escape(val: str) -> str:
        return val.replace("'", "''")

    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{_ps_escape(str(shortcut_path))}'); "
        "$sc.TargetPath = 'wscript.exe'; "
        "$sc.Arguments = '//B \"Start_REYAI.vbs\"'; "
        f"$sc.WorkingDirectory = '{_ps_escape(str(REPO_ROOT))}'; "
        "$sc.Description = 'REYAI — Yerel Belge (RAG) ve Turkce Kural (Beceri) Motoru'; "
        f"$sc.IconLocation = '{_ps_escape(icon_loc)}'; "
        "$sc.WindowStyle = 7; "
        "$sc.Save();"
    )

    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not shortcut_path.is_file():
        raise RuntimeError(f"Kisayol olusturulamadi: {proc.stderr or proc.stdout}")
    return shortcut_path


def main() -> int:
    lnk = create_desktop_shortcut()
    print(f"REYAI masaustu kisayolu olusturuldu: {lnk}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Unit tests for Windows packaging, installer scripts, Desktop/Start Menu shortcuts, and single-instance launcher."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

import reyai_launcher


def test_github_packaging_requirements_installer_license_and_gitkeep() -> None:
    repo_root = Path(__file__).resolve().parent.parent

    # 1. requirements.txt covers all core runtime packages
    req = (repo_root / "requirements.txt").read_text(encoding="utf-8")
    for pkg in ("psutil", "numpy", "pymupdf", "onnxruntime", "fastembed", "rapidocr-onnxruntime", "Pillow"):
        assert pkg in req

    # 2. One-click Windows installer scripts & launch prompt
    install_bat = (repo_root / "install.bat").read_text(encoding="utf-8")
    install_ps1 = (repo_root / "install.ps1").read_text(encoding="utf-8")
    assert "install.ps1" in install_bat
    assert "requirements.txt" in install_ps1
    assert "ggml-org/llama.cpp" in install_ps1
    assert "create_shortcut.ps1" in install_ps1
    assert "REYAI simdi baslatilsin mi? (E/H)" in install_ps1

    # 3. Start_REYAI.vbs prioritizes project-local .venv\Scripts\pythonw.exe (windowless)
    vbs = (repo_root / "Start_REYAI.vbs").read_text(encoding="utf-8")
    idx_local = vbs.index('BuildPath(scriptDir, ".venv\\Scripts\\pythonw.exe")')
    idx_parent = vbs.index('BuildPath(parentDir, ".venv\\Scripts\\pythonw.exe")')
    assert idx_local < idx_parent

    # 4. MIT LICENSE, empty directory .gitkeep markers, and bilingual README
    lic = (repo_root / "LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in lic
    assert "Permission is hereby granted, free of charge" in lic
    assert (repo_root / "state" / ".gitkeep").is_file()
    assert (repo_root / "bin" / ".gitkeep").is_file()

    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    assert "English Summary" in readme
    assert "git clone" in readme
    assert "install.bat" in readme
    assert "MIT" in readme


def test_reyai_launcher_prioritizes_local_venv_single_instance_and_app_mode(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    # 1. Project-local .venv\Scripts\pythonw.exe beats parent .venv
    parent_venv = tmp_path / ".venv" / "Scripts"
    local_root = tmp_path / "agent_system"
    local_venv = local_root / ".venv" / "Scripts"
    parent_venv.mkdir(parents=True, exist_ok=True)
    local_venv.mkdir(parents=True, exist_ok=True)
    (parent_venv / "pythonw.exe").write_bytes(b"")
    (local_venv / "pythonw.exe").write_bytes(b"")

    picked = Path(reyai_launcher.find_python_executable(prefer_windowless=True, repo_root=local_root))
    if os.name == "nt":
        assert picked == local_venv / "pythonw.exe"

    # 2. Single-instance: if 127.0.0.1:8765 is already healthy, DO NOT start second server; open app window directly
    started_server = {"called": False}
    opened_urls: list[str] = []
    monkeypatch.setattr(reyai_launcher, "is_reyai_server_healthy", lambda timeout=1.5: True)
    monkeypatch.setattr(
        reyai_launcher,
        "ensure_reyai_server_ready",
        lambda **kwargs: (started_server.__setitem__("called", True), True)[1],
    )
    monkeypatch.setattr(
        reyai_launcher,
        "open_reyai_window",
        lambda url=reyai_launcher.REYAI_BASE_URL: (opened_urls.append(url), "app:msedge.exe")[1],
    )
    res = reyai_launcher.launch_reyai(no_browser=False)
    assert res["ok"] is True
    assert res["already_running"] is True
    assert res["server_started"] is False
    assert started_server["called"] is False
    assert opened_urls == [reyai_launcher.REYAI_BASE_URL]

    # 3. Frameless app window (--app=...) when Edge/Chrome exists; webbrowser fallback when absent
    spawned_cmds: list[list[str]] = []
    monkeypatch.setattr(reyai_launcher, "find_app_browser", lambda: r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    monkeypatch.setattr(
        reyai_launcher.subprocess,
        "Popen",
        lambda cmd, **kwargs: (spawned_cmds.append(list(cmd)), object())[1],
    )
    # Restore real open_reyai_window for this check
    monkeypatch.undo()
    monkeypatch.setattr(reyai_launcher, "find_app_browser", lambda: r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    monkeypatch.setattr(
        reyai_launcher.subprocess,
        "Popen",
        lambda cmd, **kwargs: (spawned_cmds.append(list(cmd)), object())[1],
    )
    mode_edge = reyai_launcher.open_reyai_window("http://127.0.0.1:8765")
    assert mode_edge.startswith("app:")
    assert spawned_cmds[-1] == [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        "--app=http://127.0.0.1:8765",
    ]

    wb_urls: list[str] = []
    monkeypatch.setattr(reyai_launcher, "find_app_browser", lambda: None)
    monkeypatch.setattr(reyai_launcher.webbrowser, "open", lambda u: (wb_urls.append(u), True)[1])
    mode_fb = reyai_launcher.open_reyai_window("http://127.0.0.1:8765")
    assert mode_fb == "webbrowser"
    assert wb_urls == ["http://127.0.0.1:8765"]


@pytest.mark.skipif(os.name != "nt", reason="Windows shortcut test requires WScript.Shell")
def test_create_shortcut_ps1_creates_desktop_and_start_menu_shortcuts(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parent.parent
    desk = tmp_path / "Desktop"
    prog = tmp_path / "StartMenuPrograms"

    proc = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(repo_root / "create_shortcut.ps1"),
            "-ProjectRoot",
            str(repo_root),
            "-DesktopDir",
            str(desk),
            "-StartMenuDir",
            str(prog),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    desk_lnk = desk / "REYAI.lnk"
    prog_lnk = prog / "REYAI.lnk"
    assert desk_lnk.is_file()
    assert prog_lnk.is_file()
    ico_path = repo_root / "ui" / "assets" / "brand" / "reyai.ico"
    assert ico_path.is_file() and ico_path.stat().st_size > 1000

    # Inspect shortcut metadata via WScript.Shell
    inspect_cmd = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s1 = $ws.CreateShortcut('{str(desk_lnk)}'); "
        f"$s2 = $ws.CreateShortcut('{str(prog_lnk)}'); "
        "Write-Output ($s1.TargetPath + '|' + $s1.Arguments + '|' + $s1.WorkingDirectory + '|' + $s1.IconLocation); "
        "Write-Output ($s2.TargetPath + '|' + $s2.Arguments + '|' + $s2.WorkingDirectory + '|' + $s2.IconLocation)"
    )
    chk = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", inspect_cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
        check=False,
    )
    assert chk.returncode == 0
    lines = [ln.strip() for ln in chk.stdout.splitlines() if ln.strip()]
    assert len(lines) == 2
    for ln in lines:
        target, args, workdir, icon = ln.split("|", 3)
        assert target.lower().endswith("wscript.exe")
        assert args == '//B "Start_REYAI.vbs"'
        assert Path(workdir).resolve() == repo_root.resolve()
        assert "reyai.ico" in icon.lower()

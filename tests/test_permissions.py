"""permissions.py için erişim kontrolü ve yol kaçışı güvenlik testleri."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from permissions import AccessDeniedError, PermissionManager


def test_read_inside_allowed_dir_passes(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    sub = allowed / "sub"
    sub.mkdir(parents=True)
    target = sub / "notlar.txt"
    target.write_text("merhaba yerel ai", encoding="utf-8")

    pm = PermissionManager(config_path=tmp_path / "config.json")
    pm.allow_dir(allowed)

    assert pm.is_allowed(target) is True
    assert pm.read_file(target) == "merhaba yerel ai"


def test_read_outside_allowed_dir_denied(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("gizli", encoding="utf-8")

    pm = PermissionManager(config_path=tmp_path / "config.json")
    pm.allow_dir(allowed)

    assert pm.is_allowed(outside) is False
    with pytest.raises(AccessDeniedError):
        pm.read_file(outside)


def test_path_traversal_dotdot_denied(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    sub = allowed / "sub"
    sub.mkdir(parents=True)
    secret = tmp_path / "secret.txt"
    secret.write_text("gizli-veri", encoding="utf-8")

    pm = PermissionManager(config_path=tmp_path / "config.json")
    pm.allow_dir(allowed)

    traversal_1 = allowed / ".." / "secret.txt"
    traversal_2 = sub / ".." / ".." / "secret.txt"

    assert pm.is_allowed(traversal_1) is False
    assert pm.is_allowed(traversal_2) is False
    with pytest.raises(AccessDeniedError):
        pm.read_file(traversal_1)
    with pytest.raises(AccessDeniedError):
        pm.read_file(traversal_2)


def test_symlink_or_junction_escape_denied(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    outside_file = outside_dir / "secret.txt"
    outside_file.write_text("gizli-hedef", encoding="utf-8")

    pm = PermissionManager(config_path=tmp_path / "config.json")
    pm.allow_dir(allowed)

    link_path = allowed / "escape_link"
    created_dir_link = False
    try:
        os.symlink(outside_dir, link_path, target_is_directory=True)
        created_dir_link = True
    except OSError:
        res = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_path), str(outside_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, f"Junction oluşturulamadı: {res.stdout} {res.stderr}"
        created_dir_link = True

    assert created_dir_link is True
    escaped_file = link_path / "secret.txt"
    assert pm.is_allowed(escaped_file) is False
    with pytest.raises(AccessDeniedError):
        pm.read_file(escaped_file)


def test_file_symlink_escape_via_realpath_denied(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    fake_link = allowed / "link.txt"
    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("gizli", encoding="utf-8")

    pm = PermissionManager(config_path=tmp_path / "config.json")
    pm.allow_dir(allowed)

    orig_realpath = os.path.realpath

    def fake_realpath(p: str | os.PathLike[str]) -> str:
        if Path(p) == fake_link:
            return str(outside_file)
        return orig_realpath(p)

    monkeypatch.setattr(os.path, "realpath", fake_realpath)
    assert pm.is_allowed(fake_link) is False
    with pytest.raises(AccessDeniedError):
        pm.read_file(fake_link)


def test_config_persistence(tmp_path: Path) -> None:
    allowed = tmp_path / "projeler"
    allowed.mkdir()
    cfg = tmp_path / "config.json"

    pm1 = PermissionManager(config_path=cfg)
    pm1.allow_dir(allowed)

    pm2 = PermissionManager(config_path=cfg)
    assert pm2.list_allowed() == [allowed.resolve()]

"""İzinli klasör ve güvenli dosya okuma yönetimi.

Tüm yollar gerçek yoluna (os.path.realpath / Path.resolve) indirgenir;
'..', symlink ve Windows NTFS junction ile izinli klasör dışına çıkış engellenir.
"""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "config.json"


@dataclass(frozen=True)
class WorkspaceRootPolicy:
    """Proje bazlı izinli çalışma alanı kök tanımı (salt-okunur veya yazılabilir)."""

    project_id: str
    root_path: Path
    access_mode: Literal["read_write", "read_only"]

    def to_dict(self) -> dict[str, str]:
        return {
            "project_id": self.project_id,
            "root_path": str(self.root_path),
            "access_mode": self.access_mode,
        }

_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_WINDOWS_RESERVED_DEVICE_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        "clock$",
        *(f"com{i}" for i in range(0, 10)),
        *(f"lpt{i}" for i in range(0, 10)),
    }
)


class AccessDeniedError(PermissionError):
    """İzinli klasörler dışındaki dosya erişim girişimlerinde fırlatılır."""


def _is_reparse_point(path: Path) -> bool:
    """Symlink veya Windows NTFS junction/reparse point olup olmadığını kontrol eder."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & _FILE_ATTRIBUTE_REPARSE_POINT)


def validate_safe_path_syntax(target: str | Path) -> None:
    """Windows ADS, UNC/cihaz yolu, ayrılmış cihaz adı, NUL baytı ve sondaki nokta/boşluğu reddeder."""
    raw = str(target)
    if not raw or not raw.strip():
        raise AccessDeniedError("Erişim reddedildi: Boş dosya yolu geçersiz.")
    if "\x00" in raw:
        raise AccessDeniedError("Erişim reddedildi: Dosya yolunda NUL baytı yasaktır.")
    if raw.startswith("\\\\") or raw.startswith("//"):
        raise AccessDeniedError(f"Erişim reddedildi: UNC veya cihaz yolu yasaktır: '{target}'.")

    # Drive prefix (ör. C:) dışındaki herhangi bir ':' NTFS Alternate Data Stream (ADS) girişimidir.
    body = raw[2:] if len(raw) >= 2 and raw[0].isalpha() and raw[1] == ":" else raw
    if ":" in body:
        raise AccessDeniedError(f"Erişim reddedildi: NTFS ADS (':') yolu yasaktır: '{target}'.")

    segments = [seg for seg in body.replace("\\", "/").split("/") if seg]
    for seg in segments:
        if seg in {".", ".."}:
            continue
        if seg.endswith(".") or seg.endswith(" "):
            raise AccessDeniedError(
                f"Erişim reddedildi: Sondaki nokta veya boşluk içeren yol bileşeni yasaktır: '{target}'."
            )
        stem = seg.split(".", 1)[0].strip().casefold()
        if stem in _WINDOWS_RESERVED_DEVICE_NAMES:
            raise AccessDeniedError(
                f"Erişim reddedildi: Windows ayrılmış cihaz adı yasaktır: '{target}'."
            )


def _has_reparse_under_root(raw_path: Path, allowed_root: Path) -> bool:
    """İzinli kök altında veya hedefin kendisinde symlink/junction/reparse noktası var mı kontrol eder."""
    expanded = Path(os.path.abspath(os.path.expanduser(str(raw_path))))
    norm_root = os.path.normcase(str(allowed_root))

    # Hedefin kendisi (varsa) reparse noktası olmamalı
    if _is_reparse_point(expanded):
        return True

    # İzinli kökün altındaki her ara segmenti (kök hariç) yürüyerek kontrol et
    try:
        rel = expanded.relative_to(allowed_root)
    except ValueError:
        # Farklı yazım/harf durumu ile eşleşmiş olabilir; üst zinciri normcase ile yürü
        cur = expanded
        while True:
            if os.path.normcase(str(cur)) == norm_root:
                return False
            if _is_reparse_point(cur):
                return True
            parent = cur.parent
            if parent == cur:
                return False
            cur = parent

    cur = allowed_root
    for part in rel.parts:
        cur = cur / part
        if _is_reparse_point(cur):
            return True
    return False


def _resolve_real(path: str | Path) -> Path:
    """Symlink ve '..' bileşenlerini çözerek gerçek mutlak yolu döndürür."""
    expanded = os.path.expanduser(str(path))
    return Path(os.path.realpath(expanded))


def _is_within(child: Path, parent: Path) -> bool:
    """child yolunun parent altında (veya eşit) olup olmadığını güvenli biçimde sınar."""
    norm_child = os.path.normcase(str(child))
    norm_parent = os.path.normcase(str(parent))
    try:
        return os.path.commonpath([norm_parent, norm_child]) == norm_parent
    except ValueError:
        return False


class PermissionManager:
    """İzinli klasör (yazılabilir / salt-okunur) listesini config.json'da saklar ve erişimi denetler."""

    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
        self._allowed_dirs: list[Path] = []
        self._readonly_dirs: list[Path] = []
        self._workspace_policies: dict[str, WorkspaceRootPolicy] = {}
        self._load()

    def _load(self) -> None:
        if not self.config_path.exists():
            self._allowed_dirs = []
            self._readonly_dirs = []
            self._workspace_policies = {}
            return
        data = json.loads(self.config_path.read_text(encoding="utf-8"))
        self._allowed_dirs = self._dedupe_dirs(data.get("allowed_dirs", []))
        self._readonly_dirs = self._dedupe_dirs(data.get("readonly_dirs", []))
        policies: dict[str, WorkspaceRootPolicy] = {}
        raw_ws = data.get("workspace_policies", [])
        if isinstance(raw_ws, list):
            for entry in raw_ws:
                if not isinstance(entry, dict):
                    continue
                pid = str(entry.get("project_id", "")).strip()
                rpath = str(entry.get("root_path", "")).strip()
                mode = str(entry.get("access_mode", "read_only")).strip()
                if pid and rpath and mode in {"read_write", "read_only"}:
                    policies[pid] = WorkspaceRootPolicy(
                        project_id=pid,
                        root_path=_resolve_real(rpath),
                        access_mode=mode,  # type: ignore[arg-type]
                    )
        self._workspace_policies = policies

    @staticmethod
    def _dedupe_dirs(raw_dirs: object) -> list[Path]:
        if not isinstance(raw_dirs, list):
            return []
        loaded: list[Path] = []
        seen: set[str] = set()
        for item in raw_dirs:
            real = _resolve_real(str(item))
            key = os.path.normcase(str(real))
            if key not in seen:
                seen.add(key)
                loaded.append(real)
        return loaded

    def _save(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        existing: dict[str, object] = {}
        if self.config_path.exists():
            try:
                loaded = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    existing = loaded
            except json.JSONDecodeError:
                existing = {}
        existing["allowed_dirs"] = [str(p) for p in self._allowed_dirs]
        if self._readonly_dirs or "readonly_dirs" in existing:
            existing["readonly_dirs"] = [str(p) for p in self._readonly_dirs]
        if self._workspace_policies or "workspace_policies" in existing:
            existing["workspace_policies"] = [pol.to_dict() for pol in self._workspace_policies.values()]
        self.config_path.write_text(
            json.dumps(existing, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def register_workspace(
        self,
        project_id: str,
        path: str | Path,
        *,
        read_only: bool = False,
    ) -> WorkspaceRootPolicy:
        """Proje kimliğine bağlı merkezi salt-okunur veya yazılabilir çalışma alanı kökü kaydeder."""
        pid = str(project_id or "").strip()
        if not pid:
            raise ValueError("project_id boş olamaz.")
        real = self.allow_readonly_dir(path) if read_only else self.allow_dir(path)
        mode: Literal["read_write", "read_only"] = "read_only" if read_only else "read_write"
        pol = WorkspaceRootPolicy(project_id=pid, root_path=real, access_mode=mode)
        self._workspace_policies[pid] = pol
        self._save()
        return pol

    def list_workspaces(self) -> list[WorkspaceRootPolicy]:
        """Kayıtlı proje çalışma alanı politikalarının kopyasını döndürür."""
        return list(self._workspace_policies.values())

    def assert_path_allowed(self, target: str | Path, *, write: bool = False) -> Path:
        """Tüm dosya eylemleri için tek merkezi fail-closed yol güvenlik kapısı."""
        validate_safe_path_syntax(target)
        try:
            raw_path = Path(os.path.expanduser(str(target)))
            abs_path = Path(os.path.abspath(str(raw_path)))
            all_roots = self._allowed_dirs + self._readonly_dirs
            if _is_reparse_point(raw_path) or any(
                _is_within(abs_path, root) and _has_reparse_under_root(raw_path, root)
                for root in all_roots
            ):
                raise AccessDeniedError(
                    f"Güvenlik reddi: '{target}' symlink/junction/reparse noktası içeriyor."
                )
            ok = self.is_writable(target) if write else self.is_allowed(target)
            if not ok:
                scope = "yazılabilir izinli klasörlerin dışında veya salt-okunur" if write else "izinli klasörlerin dışında"
                raise AccessDeniedError(f"Erişim reddedildi: '{target}' {scope}.")
            return _resolve_real(target)
        except AccessDeniedError:
            raise
        except Exception as exc:
            raise AccessDeniedError(f"Erişim reddedildi (fail-closed yol doğrulama hatası): {exc}") from exc

    def allow_dir(self, path: str | Path) -> Path:
        """Verilen klasörü doğrular, gerçek yolunu yazılabilir izinli kök olarak config.json'a ekler."""
        validate_safe_path_syntax(path)
        raw_p = Path(os.path.expanduser(str(path)))
        if _is_reparse_point(raw_p):
            raise AccessDeniedError(f"Erişim reddedildi: Symlink/junction kök dizin izinlendirilemez: '{path}'.")
        real = _resolve_real(path).resolve(strict=True)
        if not real.is_dir():
            raise NotADirectoryError(f"Klasör bulunamadı veya dizin değil: {real}")
        key = os.path.normcase(str(real))
        if all(os.path.normcase(str(existing)) != key for existing in self._allowed_dirs):
            self._allowed_dirs.append(real)
            self._save()
        return real

    def allow_readonly_dir(self, path: str | Path) -> Path:
        """Verilen klasörü salt-okunur izinli kök olarak config.json'a ekler (yazma reddedilir)."""
        validate_safe_path_syntax(path)
        raw_p = Path(os.path.expanduser(str(path)))
        if _is_reparse_point(raw_p):
            raise AccessDeniedError(f"Erişim reddedildi: Symlink/junction kök dizin izinlendirilemez: '{path}'.")
        real = _resolve_real(path).resolve(strict=True)
        if not real.is_dir():
            raise NotADirectoryError(f"Klasör bulunamadı veya dizin değil: {real}")
        key = os.path.normcase(str(real))
        if all(os.path.normcase(str(existing)) != key for existing in self._readonly_dirs):
            self._readonly_dirs.append(real)
            self._save()
        return real

    def list_allowed(self) -> list[Path]:
        """Yazılabilir izinli klasörlerin kopya listesini döndürür."""
        return list(self._allowed_dirs)

    def list_readonly(self) -> list[Path]:
        """Salt-okunur izinli klasörlerin kopya listesini döndürür."""
        return list(self._readonly_dirs)

    def _matched_roots(self, target: str | Path) -> tuple[Path | None, Path | None]:
        """Hedef için en spesifik yazılabilir ve salt-okunur kökleri döndürür; güvenlik ihlalinde (None, None)."""
        try:
            validate_safe_path_syntax(target)
        except AccessDeniedError:
            return None, None
        raw_path = Path(os.path.expanduser(str(target)))
        real_target = _resolve_real(target)

        best_rw: Path | None = None
        for root in self._allowed_dirs:
            if _is_within(real_target, root):
                if _has_reparse_under_root(raw_path, root):
                    return None, None
                if best_rw is None or len(str(root)) > len(str(best_rw)):
                    best_rw = root

        best_ro: Path | None = None
        for root in self._readonly_dirs:
            if _is_within(real_target, root):
                if _has_reparse_under_root(raw_path, root):
                    return None, None
                if best_ro is None or len(str(root)) > len(str(best_ro)):
                    best_ro = root

        return best_rw, best_ro

    def is_allowed(self, target: str | Path) -> bool:
        """Hedef yolun okuma erişimine izinli (yazılabilir veya salt-okunur) kök altında olup olmadığını kontrol eder."""
        if not self._allowed_dirs and not self._readonly_dirs:
            return False
        best_rw, best_ro = self._matched_roots(target)
        return best_rw is not None or best_ro is not None

    def is_writable(self, target: str | Path) -> bool:
        """Hedef yolun yazılabilir izinli kök altında (ve daha dar salt-okunur kök dışında) olduğunu doğrular."""
        if not self._allowed_dirs:
            return False
        best_rw, best_ro = self._matched_roots(target)
        if best_rw is None:
            return False
        if best_ro is not None and len(str(best_ro)) >= len(str(best_rw)):
            return False
        return True

    def read_file(self, target: str | Path, max_bytes: int = 1_000_000) -> str:
        """Yol izinli klasörlerden birinin içindeyse dosyayı salt-okunur biçimde okur."""
        real_target = self.assert_path_allowed(target, write=False)
        if not real_target.exists():
            raise FileNotFoundError(f"Dosya bulunamadı: {real_target}")
        if real_target.is_dir():
            raise IsADirectoryError(f"Hedef bir klasördür, dosya değil: {real_target}")
        size = real_target.stat().st_size
        if size > max_bytes:
            raise ValueError(
                f"Dosya boyutu limiti aşıyor ({size} > {max_bytes} bayt): {real_target}"
            )
        return real_target.read_text(encoding="utf-8", errors="replace")

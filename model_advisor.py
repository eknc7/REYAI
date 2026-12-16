"""REYAI Hardware-Aware Local Model Advisor, Background Downloader & Auto-Activator.

Features:
1. Windows-compatible read-only hardware detection (RAM, GPU model & VRAM via
   psutil + nvidia-smi with WMI/CIM fallback for AMD/Intel GPUs, plus free disk space).
2. Smart 3-tier recommendation engine:
   - Low System   (<= 8 GB RAM / no dedicated GPU): 1.5B–3B (Q4) lightweight models
   - Medium System (16 GB RAM / 4–6 GB VRAM):       4B–7B (Q4) balanced models (e.g. qwen3.5-4b)
   - High System   (16+ GB RAM / 8+ GB VRAM):       8B–14B (Q4/Q5) high-quality models
3. One-click background download & auto-activation for LM Studio (`lms` CLI) with
   Ollama fallback, live percentage progress tracking, disk-space guard, and
   strict catalog allowlist (fail-closed, shell=False).
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from data_governance import assert_no_forbidden_secrets, utc_now_iso
from emergency_stop import EmergencyStopController
from llm_interface import normalize_temperature
from local_runtime import MAX_CTX_SIZE, MIN_CTX_SIZE, list_local_gguf_files
from task_log import redact_secrets

try:
    import psutil  # type: ignore[import-untyped]
except Exception:  # pragma: no cover
    psutil = None  # type: ignore[assignment]


CmdRunnerFn = Callable[[list[str], float], tuple[int, str, str]]
PopenFactoryFn = Callable[[list[str]], Any]
DiskPartitionsFn = Callable[[], list[dict[str, Any]]]


@dataclass(frozen=True)
class ModelCatalogEntry:
    model_id: str
    display_name: str
    tier: str  # "low" | "medium" | "high"
    param_size: str
    quantization: str
    download_size_gb: float
    min_ram_gb: float
    min_vram_gb: float
    lms_get_spec: str
    lms_model_key: str
    lms_aliases: tuple[str, ...]
    ollama_tag: str
    summary: str
    download_url: str | None = None
    sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


MODEL_CATALOG: tuple[ModelCatalogEntry, ...] = (
    ModelCatalogEntry(
        model_id="qwen2.5-1.5b-q4",
        display_name="Qwen 2.5 1.5B Instruct (Q4)",
        tier="low",
        param_size="1.5B",
        quantization="Q4_K_M",
        download_size_gb=1.1,
        min_ram_gb=4.0,
        min_vram_gb=0.0,
        lms_get_spec="qwen2.5-1.5b-instruct@q4_k_m",
        lms_model_key="qwen2.5-1.5b-instruct",
        lms_aliases=("qwen/qwen2.5-1.5b-instruct", "qwen2.5-1.5b-instruct", "qwen2.5-1.5b-q4"),
        ollama_tag="qwen2.5:1.5b",
        summary="En hafif 1.5B (Q4) model; düşük RAM ve harici GPU'suz bilgisayarlarda bile takılmadan çalışır.",
        download_url="https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf",
    ),
    ModelCatalogEntry(
        model_id="qwen2.5-3b-q4",
        display_name="Qwen 2.5 3B Instruct (Q4)",
        tier="low",
        param_size="3B",
        quantization="Q4_K_M",
        download_size_gb=2.0,
        min_ram_gb=6.0,
        min_vram_gb=0.0,
        lms_get_spec="qwen2.5-3b-instruct@q4_k_m",
        lms_model_key="qwen2.5-3b-instruct",
        lms_aliases=("qwen/qwen2.5-3b-instruct", "qwen2.5-3b-instruct", "qwen2.5-3b-q4"),
        ollama_tag="qwen2.5:3b",
        summary="8 GB RAM ve harici GPU'suz sistemler için en dengeli hafif 3B (Q4) Türkçe model.",
        download_url="https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf",
    ),
    ModelCatalogEntry(
        model_id="qwen3.5-4b-q4",
        display_name="Qwen 3.5 4B (Q4)",
        tier="medium",
        param_size="4B",
        quantization="Q4_K_M",
        download_size_gb=2.9,
        min_ram_gb=8.0,
        min_vram_gb=3.5,
        lms_get_spec="qwen/qwen3.5-4b@q4_k_m",
        lms_model_key="qwen/qwen3.5-4b",
        lms_aliases=("qwen/qwen3.5-4b", "qwen3.5-4b", "qwen3.5-4b-q4"),
        ollama_tag="qwen3:4b",
        summary="Orta sistemler (4–6 GB VRAM / 16 GB RAM) için çok hızlı, güncel ve dengeli 4B (Q4) model.",
        download_url="https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/main/Qwen3.5-4B-Q4_K_M.gguf",
    ),
    ModelCatalogEntry(
        model_id="qwen2.5-7b-q4",
        display_name="Qwen 2.5 7B Instruct (Q4)",
        tier="medium",
        param_size="7B",
        quantization="Q4_K_M",
        download_size_gb=4.7,
        min_ram_gb=12.0,
        min_vram_gb=5.5,
        lms_get_spec="qwen2.5-7b-instruct@q4_k_m",
        lms_model_key="qwen2.5-7b-instruct",
        lms_aliases=("qwen/qwen2.5-7b-instruct", "qwen2.5-7b-instruct", "qwen2.5-coder-7b-instruct", "qwen2.5-7b-q4"),
        ollama_tag="qwen2.5:7b",
        summary="6 GB VRAM ve 16 GB RAM sistemlerde güçlü Türkçe anlama, kodlama ve belge analizi.",
        download_url="https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/main/qwen2.5-7b-instruct-q4_k_m.gguf",
    ),
    ModelCatalogEntry(
        model_id="qwen3.5-9b-q4",
        display_name="Qwen 3.5 9B (Q4)",
        tier="high",
        param_size="9B",
        quantization="Q4_K_M",
        download_size_gb=5.8,
        min_ram_gb=15.0,
        min_vram_gb=7.5,
        lms_get_spec="qwen/qwen3.5-9b@q4_k_m",
        lms_model_key="qwen/qwen3.5-9b",
        lms_aliases=("qwen/qwen3.5-9b", "qwen3.5-9b", "qwen3.5-9b-q4"),
        ollama_tag="qwen3:8b",
        summary="Güçlü sistemler (16+ GB RAM / 8+ GB VRAM) için yüksek kaliteli 9B (Q4) model; analiz ve kodlamada üstün.",
        download_url="https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/resolve/main/Qwen3.5-9B-Q4_K_M.gguf",
    ),
    ModelCatalogEntry(
        model_id="qwen2.5-14b-q4",
        display_name="Qwen 2.5 14B Instruct (Q4)",
        tier="high",
        param_size="14B",
        quantization="Q4_K_M",
        download_size_gb=9.0,
        min_ram_gb=24.0,
        min_vram_gb=11.5,
        lms_get_spec="qwen2.5-14b-instruct@q4_k_m",
        lms_model_key="qwen2.5-14b-instruct",
        lms_aliases=("qwen/qwen2.5-14b-instruct", "qwen2.5-14b-instruct", "qwen2.5-14b-q4"),
        ollama_tag="qwen2.5:14b",
        summary="12+ GB VRAM ve 24+ GB RAM sistemlerde maksimum doğruluk ve kapsamlı akıl yürütme sunan 14B (Q4) model.",
        download_url="https://huggingface.co/Qwen/Qwen2.5-14B-Instruct-GGUF/resolve/main/qwen2.5-14b-instruct-q4_k_m.gguf",
    ),
)

MODEL_CATALOG_BY_ID: dict[str, ModelCatalogEntry] = {m.model_id: m for m in MODEL_CATALOG}

_PERCENT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_INTEGRATED_GPU_MARKERS = (
    "intel(r) uhd",
    "intel(r) hd",
    "intel(r) iris",
    "microsoft basic",
    "radeon(tm) graphics",
    "amd radeon graphics",
    "vega 8",
    "vega 7",
    "vega 6",
)
_DISCRETE_GPU_MARKERS = (
    "nvidia",
    "geforce",
    "rtx",
    "gtx",
    "quadro",
    "tesla",
    "radeon rx",
    "radeon pro",
    "intel(r) arc",
    "arc a",
    "arc b",
)

TIER_METADATA: dict[str, dict[str, str]] = {
    "low": {
        "tier": "low",
        "label": "Düşük Sistem",
        "range_label": "1.5B – 3B (Q4) Hafif Modeller",
        "description": "8 GB RAM veya harici ekran kartı bulunmayan sistemlerde akıcı ve kararlı çalışma için hafif modeller seçildi.",
    },
    "medium": {
        "tier": "medium",
        "label": "Orta Sistem",
        "range_label": "4B – 7B (Q4) Dengeli Modeller",
        "description": "16 GB RAM ve 4–6 GB VRAM bandında hız ile yanıt kalitesi arasında en iyi dengeyi sunan modeller seçildi.",
    },
    "high": {
        "tier": "high",
        "label": "Güçlü Sistem",
        "range_label": "8B – 14B (Q4/Q5) Yüksek Kaliteli Modeller",
        "description": "16+ GB RAM ve 8+ GB VRAM donanımınızdan tam verim alan yüksek kaliteli büyük yerel modeller seçildi.",
    },
}


def _default_cmd_runner(cmd: list[str], timeout: float = 5.0) -> tuple[int, str, str]:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        creationflags=creationflags,
    )
    return int(proc.returncode), proc.stdout or "", proc.stderr or ""


def _default_popen_factory(cmd: list[str]) -> subprocess.Popen[bytes]:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        creationflags=creationflags,
    )


def _is_dedicated_gpu(gpu_name: str | None, vram_gb: float | None) -> bool:
    if not gpu_name:
        return False
    low = gpu_name.lower()
    if any(m in low for m in _DISCRETE_GPU_MARKERS):
        return (vram_gb or 0.0) >= 2.0 or "rtx" in low or "gtx" in low or "rx " in low
    if any(m in low for m in _INTEGRATED_GPU_MARKERS):
        return False
    return bool(vram_gb is not None and vram_gb >= 3.5)


def detect_windows_gpu_fallback(cmd_runner: CmdRunnerFn) -> tuple[str | None, float | None]:
    """Fallback GPU/VRAM detection on Windows using WMIC or PowerShell CIM when nvidia-smi is unavailable."""
    # 1. Try WMIC (fast, available on many Windows 10/11 machines)
    try:
        rc, out, _ = cmd_runner(
            ["wmic", "path", "win32_VideoController", "get", "Name,AdapterRAM", "/format:csv"],
            3.0,
        )
        if rc == 0 and out.strip():
            best_name: str | None = None
            best_vram_mb: float | None = None
            for line in out.splitlines():
                clean = line.strip()
                if not clean or clean.lower().startswith("node,"):
                    continue
                parts = [p.strip() for p in clean.split(",")]
                if len(parts) >= 3:
                    raw_ram, name = parts[1], parts[2]
                    if not name:
                        continue
                    vram_mb = round(int(raw_ram) / (1024.0 ** 2), 1) if raw_ram.isdigit() and int(raw_ram) > 0 else None
                    if best_name is None or (vram_mb or 0.0) > (best_vram_mb or 0.0):
                        best_name = name
                        best_vram_mb = vram_mb
            if best_name:
                return best_name, best_vram_mb
    except Exception:
        pass

    # 2. Try PowerShell Get-CimInstance (Windows 11 compatible where wmic is removed)
    try:
        rc, out, _ = cmd_runner(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM | ConvertTo-Json -Compress",
            ],
            4.0,
        )
        if rc == 0 and out.strip():
            parsed = json.loads(out.strip())
            items = parsed if isinstance(parsed, list) else ([parsed] if isinstance(parsed, dict) else [])
            best_name = None
            best_vram_mb = None
            for item in items:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("Name") or "").strip()
                if not name:
                    continue
                raw_ram = item.get("AdapterRAM")
                vram_mb = round(float(raw_ram) / (1024.0 ** 2), 1) if isinstance(raw_ram, (int, float)) and raw_ram > 0 else None
                if best_name is None or (vram_mb or 0.0) > (best_vram_mb or 0.0):
                    best_name = name
                    best_vram_mb = vram_mb
            if best_name:
                return best_name, best_vram_mb
    except Exception:
        pass

    return None, None


_WINDOWS_DRIVE_RE = re.compile(r"^([A-Za-z]):(?:[\\/].*)?$")
_POSIX_PSEUDO_FS = {
    "tmpfs",
    "devtmpfs",
    "proc",
    "sysfs",
    "cgroup",
    "cgroup2",
    "squashfs",
    "overlay",
    "autofs",
    "debugfs",
    "tracefs",
    "fusectl",
    "mqueue",
    "hugetlbfs",
    "pstore",
    "securityfs",
    "configfs",
}
_DEFAULT_MODELS_SUBDIR = "REYAI_Models"
_MIN_DISK_HEADROOM_GB = 1.5


def normalize_drive_key(raw: str | Path | None) -> str | None:
    """Normalize a drive letter or path into a canonical mount key (e.g. 'C:\\' on Windows, '/' on POSIX)."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if len(text) == 1 and text.isalpha():
        return f"{text.upper()}:\\"
    m = _WINDOWS_DRIVE_RE.match(text)
    if m:
        return f"{m.group(1).upper()}:\\"
    if text.startswith("/"):
        norm = os.path.normpath(text)
        return norm if norm else "/"
    return None


def default_models_dir_for_drive(drive: str) -> str:
    """Return the default recommended REYAI models directory for a given drive/mountpoint."""
    norm = normalize_drive_key(drive) or str(drive).strip()
    m = _WINDOWS_DRIVE_RE.match(norm)
    if m:
        return f"{m.group(1).upper()}:\\{_DEFAULT_MODELS_SUBDIR}"
    return str(Path(norm) / _DEFAULT_MODELS_SUBDIR)


def _validate_target_dir_string(raw_dir: str) -> str:
    """Fail-closed validation for user-provided model target directories."""
    text = str(raw_dir or "").strip()
    if not text:
        raise ValueError("Hedef klasör yolu boş olamaz.")
    if "\x00" in text or "\r" in text or "\n" in text:
        raise ValueError("Hedef klasör yolunda geçersiz karakter bulundu.")
    if text.startswith("\\\\") or text.startswith("//"):
        raise ValueError("Ağ (UNC) yolları hedef model klasörü olarak kullanılamaz.")
    parts = [p for p in re.split(r"[\\/]+", text) if p]
    if any(p == ".." for p in parts):
        raise ValueError("Hedef klasör yolunda üst dizin geçişi ('..') engellendi.")
    is_win_abs = bool(_WINDOWS_DRIVE_RE.match(text))
    is_posix_abs = text.startswith("/")
    if not (is_win_abs or is_posix_abs):
        raise ValueError("Hedef klasör tam (mutlak) bir yerel yol olmalıdır (örn. M:\\REYAI_Models).")
    if is_win_abs:
        drive = f"{text[0].upper()}:\\"
        rest = [p for p in re.split(r"[\\/]+", text[2:]) if p and p != "."]
        return drive + "\\".join(rest) if rest else default_models_dir_for_drive(drive)
    return os.path.normpath(text)


def _detect_raw_fixed_partitions() -> list[dict[str, Any]]:
    """Enumerate all fixed local disk partitions using psutil with Windows GetLogicalDrives fallback."""
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()

    if psutil is not None:
        try:
            for part in psutil.disk_partitions(all=False):
                opts_low = str(getattr(part, "opts", "") or "").lower()
                fstype = str(getattr(part, "fstype", "") or "").strip()
                mount = str(getattr(part, "mountpoint", "") or getattr(part, "device", "") or "").strip()
                if not mount:
                    continue
                if os.name == "nt":
                    if "cdrom" in opts_low or "removable" in opts_low or not fstype:
                        continue
                    if opts_low and "fixed" not in opts_low and "rw" not in opts_low:
                        continue
                else:
                    if fstype.lower() in _POSIX_PSEUDO_FS:
                        continue
                key = normalize_drive_key(mount) or mount
                dedupe = key.upper() if os.name == "nt" else key
                if dedupe in seen:
                    continue
                try:
                    usage = shutil.disk_usage(mount)
                except OSError:
                    continue
                if usage.total <= 0:
                    continue
                seen.add(dedupe)
                rows.append(
                    {
                        "drive": key,
                        "mountpoint": mount,
                        "fstype": fstype,
                        "total_bytes": int(usage.total),
                        "free_bytes": int(usage.free),
                        "used_bytes": int(usage.used),
                    }
                )
        except Exception:
            rows = []
            seen.clear()

    if not rows and os.name == "nt":
        try:
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            bitmask = int(kernel32.GetLogicalDrives())
            DRIVE_FIXED = 3
            for idx in range(26):
                if not (bitmask & (1 << idx)):
                    continue
                drive = f"{chr(65 + idx)}:\\"
                if int(kernel32.GetDriveTypeW(drive)) != DRIVE_FIXED:
                    continue
                try:
                    usage = shutil.disk_usage(drive)
                except OSError:
                    continue
                if usage.total <= 0:
                    continue
                rows.append(
                    {
                        "drive": drive,
                        "mountpoint": drive,
                        "fstype": "NTFS",
                        "total_bytes": int(usage.total),
                        "free_bytes": int(usage.free),
                        "used_bytes": int(usage.used),
                    }
                )
        except Exception:
            pass

    if not rows:
        fallback_mount = os.path.abspath(os.sep)
        try:
            usage = shutil.disk_usage(fallback_mount)
            if usage.total > 0:
                key = normalize_drive_key(fallback_mount) or fallback_mount
                rows.append(
                    {
                        "drive": key,
                        "mountpoint": fallback_mount,
                        "fstype": "",
                        "total_bytes": int(usage.total),
                        "free_bytes": int(usage.free),
                        "used_bytes": int(usage.used),
                    }
                )
        except OSError:
            pass

    return rows


def scan_local_disks(
    *,
    required_gb: float | None = None,
    preferred_drive: str | None = None,
    preferred_dir: str | None = None,
    disk_partitions_fn: DiskPartitionsFn | None = None,
) -> list[dict[str, Any]]:
    """Scan all fixed local disks, mark the largest-free drive as default, and compute space sufficiency."""
    raw_items = disk_partitions_fn() if disk_partitions_fn is not None else _detect_raw_fixed_partitions()
    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()

    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_drive = item.get("drive") or item.get("mountpoint") or item.get("device")
        norm_drive = normalize_drive_key(raw_drive) or str(raw_drive or "").strip()
        if not norm_drive:
            continue
        dedupe = norm_drive.upper()
        if dedupe in seen:
            continue

        total_gb: float | None = None
        free_gb: float | None = None
        used_gb: float | None = None
        if item.get("total_bytes") is not None and item.get("free_bytes") is not None:
            tot_b = int(item["total_bytes"])
            free_b = int(item["free_bytes"])
            if tot_b <= 0:
                continue
            total_gb = round(tot_b / (1024.0 ** 3), 2)
            free_gb = round(max(0, free_b) / (1024.0 ** 3), 2)
            used_gb = round(max(0, tot_b - free_b) / (1024.0 ** 3), 2)
        elif item.get("total_gb") is not None and item.get("free_gb") is not None:
            total_gb = round(float(item["total_gb"]), 2)
            free_gb = round(max(0.0, float(item["free_gb"])), 2)
            if total_gb <= 0:
                continue
            used_gb = round(max(0.0, total_gb - free_gb), 2)
        else:
            continue

        seen.add(dedupe)
        free_pct = round(min(100.0, max(0.0, (free_gb / total_gb) * 100.0)), 1) if total_gb > 0 else 0.0
        default_dir = str(item.get("default_models_dir") or default_models_dir_for_drive(norm_drive))
        parsed.append(
            {
                "drive": norm_drive,
                "mountpoint": str(item.get("mountpoint") or norm_drive),
                "fstype": str(item.get("fstype") or ""),
                "total_gb": total_gb,
                "free_gb": free_gb,
                "used_gb": used_gb,
                "free_percent": free_pct,
                "default_models_dir": default_dir,
            }
        )

    parsed.sort(key=lambda d: d["drive"].upper())
    if not parsed:
        return []

    # Default disk = the fixed local drive with the most free space
    default_disk = max(parsed, key=lambda d: (float(d["free_gb"]), -ord(d["drive"][0].upper())))
    default_key = default_disk["drive"].upper()

    norm_pref_drive = normalize_drive_key(preferred_drive)
    if norm_pref_drive is None and preferred_dir:
        norm_pref_drive = normalize_drive_key(preferred_dir)
    pref_key = norm_pref_drive.upper() if norm_pref_drive else None
    matched_pref = any(d["drive"].upper() == pref_key for d in parsed) if pref_key else False
    selected_key = pref_key if matched_pref else default_key

    req_threshold = float(required_gb) if required_gb is not None else 4.0
    result: list[dict[str, Any]] = []
    for d in parsed:
        key_up = d["drive"].upper()
        is_def = key_up == default_key
        is_sel = key_up == selected_key
        target_dir = d["default_models_dir"]
        if is_sel and preferred_dir:
            pref_dir_drive = normalize_drive_key(preferred_dir)
            if pref_dir_drive and pref_dir_drive.upper() == key_up:
                try:
                    target_dir = _validate_target_dir_string(preferred_dir)
                except ValueError:
                    target_dir = d["default_models_dir"]
        sufficient = float(d["free_gb"]) >= req_threshold
        result.append(
            {
                **d,
                "target_dir": target_dir,
                "is_default": is_def,
                "is_selected": is_sel,
                "sufficient_for_selected_model": sufficient,
                "required_gb": round(req_threshold, 1),
                "space_status_label": "Yeterli Alan" if sufficient else "Yetersiz Alan",
            }
        )
    return result


def annotate_disks_for_model(disks: list[dict[str, Any]], *, required_gb: float) -> list[dict[str, Any]]:
    """Recompute per-disk space sufficiency labels for a specific model download size + headroom."""
    req = round(float(required_gb), 1)
    updated: list[dict[str, Any]] = []
    for d in disks:
        sufficient = float(d.get("free_gb") or 0.0) >= req
        updated.append(
            {
                **d,
                "sufficient_for_selected_model": sufficient,
                "required_gb": req,
                "space_status_label": "Yeterli Alan" if sufficient else "Yetersiz Alan",
            }
        )
    return updated


def scan_system_hardware(
    *,
    disk_path: Path | str = ".",
    health_snapshot: Any | None = None,
    cmd_runner: CmdRunnerFn | None = None,
    disk_partitions_fn: DiskPartitionsFn | None = None,
    preferred_drive: str | None = None,
    preferred_dir: str | None = None,
    required_disk_gb: float | None = None,
) -> dict[str, Any]:
    """Collect read-only RAM, GPU/VRAM, CPU, and multi-disk free space metrics (Windows-friendly)."""
    runner = cmd_runner or _default_cmd_runner
    ram_total_mb: float | None = None
    ram_available_mb: float | None = None
    gpu_name: str | None = None
    gpu_vram_total_mb: float | None = None
    gpu_vram_used_mb: float | None = None
    disk_free_gb: float | None = None
    disk_total_gb: float | None = None
    disk_free_percent: float | None = None
    cpu_cores: int | None = os.cpu_count()

    # 1. Start from injected health_snapshot if available (keeps tests deterministic)
    snapshot_had_disk = False
    if health_snapshot is not None:
        ram_total_mb = getattr(health_snapshot, "ram_total_mb", None)
        ram_available_mb = getattr(health_snapshot, "ram_available_mb", None)
        ram_used_pct = getattr(health_snapshot, "ram_used_percent", None)
        if ram_total_mb is None and ram_available_mb is not None and ram_used_pct is not None and ram_used_pct < 99.5:
            ram_total_mb = round(float(ram_available_mb) / max(0.05, 1.0 - float(ram_used_pct) / 100.0), 1)
        gpu_name = getattr(health_snapshot, "gpu_name", None)
        gpu_vram_total_mb = getattr(health_snapshot, "gpu_vram_total_mb", None)
        gpu_vram_used_mb = getattr(health_snapshot, "gpu_vram_used_mb", None)
        disk_free_gb = getattr(health_snapshot, "disk_free_gb", None)
        disk_free_percent = getattr(health_snapshot, "disk_free_percent", None)
        snapshot_had_disk = disk_free_gb is not None
        if getattr(health_snapshot, "cpu_cores", None) is not None:
            cpu_cores = int(getattr(health_snapshot, "cpu_cores"))

    # 2. Fill missing RAM via psutil
    if (ram_total_mb is None or ram_available_mb is None) and psutil is not None:
        try:
            vm = psutil.virtual_memory()
            if ram_total_mb is None:
                ram_total_mb = round(float(vm.total) / (1024.0 ** 2), 1)
            if ram_available_mb is None:
                ram_available_mb = round(float(vm.available) / (1024.0 ** 2), 1)
        except Exception:
            pass

    # 3. Scan ALL fixed local disks (C:\, D:\, M:\, ...)
    disks = scan_local_disks(
        required_gb=required_disk_gb,
        preferred_drive=preferred_drive,
        preferred_dir=preferred_dir,
        disk_partitions_fn=disk_partitions_fn,
    )
    selected_disk = next((d for d in disks if d.get("is_selected")), None) or (disks[0] if disks else None)
    default_disk = next((d for d in disks if d.get("is_default")), None) or selected_disk

    # Prefer active target disk metrics unless an injected health_snapshot explicitly mocked disk metrics
    use_selected_disk = selected_disk is not None and (
        disk_partitions_fn is not None or preferred_drive is not None or preferred_dir is not None or not snapshot_had_disk
    )
    resolved_disk_path = str(Path(disk_path).resolve())
    if use_selected_disk and selected_disk is not None:
        disk_free_gb = float(selected_disk["free_gb"])
        disk_total_gb = float(selected_disk["total_gb"])
        disk_free_percent = float(selected_disk["free_percent"])
        resolved_disk_path = str(selected_disk["target_dir"])
    elif disk_free_gb is None:
        try:
            usage = shutil.disk_usage(str(disk_path))
            if usage.total > 0:
                disk_total_gb = round(usage.total / (1024.0 ** 3), 2)
                disk_free_gb = round(usage.free / (1024.0 ** 3), 2)
                disk_free_percent = round((usage.free / usage.total) * 100.0, 1)
        except OSError:
            pass
    elif disk_free_percent and disk_free_percent > 0:
        disk_total_gb = round(disk_free_gb / (disk_free_percent / 100.0), 2)

    # 4. Fill missing GPU via nvidia-smi -> WMIC/CIM fallback (only when snapshot had no GPU info)
    if gpu_name is None and health_snapshot is None:
        try:
            rc, out, _ = runner(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total,memory.used",
                    "--format=csv,noheader,nounits",
                ],
                2.5,
            )
            if rc == 0 and out.strip():
                parts = [p.strip() for p in out.strip().splitlines()[0].split(",")]
                if len(parts) >= 3:
                    gpu_name = parts[0] or None
                    gpu_vram_total_mb = float(parts[1])
                    gpu_vram_used_mb = float(parts[2])
        except Exception:
            pass

        if gpu_name is None and os.name == "nt":
            gpu_name, gpu_vram_total_mb = detect_windows_gpu_fallback(runner)

    ram_total_gb = round(ram_total_mb / 1024.0, 2) if ram_total_mb is not None else None
    ram_available_gb = round(ram_available_mb / 1024.0, 2) if ram_available_mb is not None else None
    gpu_vram_total_gb = round(gpu_vram_total_mb / 1024.0, 2) if gpu_vram_total_mb is not None else None
    gpu_vram_free_gb = (
        round(max(0.0, gpu_vram_total_mb - gpu_vram_used_mb) / 1024.0, 2)
        if gpu_vram_total_mb is not None and gpu_vram_used_mb is not None
        else gpu_vram_total_gb
    )
    has_dedicated_gpu = _is_dedicated_gpu(gpu_name, gpu_vram_total_gb)

    return {
        "ram_total_mb": ram_total_mb,
        "ram_total_gb": ram_total_gb,
        "ram_available_gb": ram_available_gb,
        "gpu_name": gpu_name,
        "gpu_vram_total_mb": gpu_vram_total_mb,
        "gpu_vram_total_gb": gpu_vram_total_gb,
        "gpu_vram_free_gb": gpu_vram_free_gb,
        "has_dedicated_gpu": has_dedicated_gpu,
        "disk_path": resolved_disk_path,
        "disk_free_gb": disk_free_gb,
        "disk_total_gb": disk_total_gb,
        "disk_free_percent": disk_free_percent,
        "disks": disks,
        "default_drive": default_disk["drive"] if default_disk else None,
        "selected_drive": selected_disk["drive"] if selected_disk else None,
        "selected_target_dir": selected_disk["target_dir"] if selected_disk else resolved_disk_path,
        "cpu_cores": cpu_cores,
        "scanned_at": utc_now_iso(),
    }


def recommend_models_for_hardware(
    hardware: dict[str, Any],
    *,
    installed_keys: set[str] | None = None,
    active_keys: set[str] | None = None,
) -> dict[str, Any]:
    """Classify hardware into low/medium/high tier and pick the most stable local model."""
    ram_gb = float(hardware.get("ram_total_gb") or 0.0)
    vram_gb = float(hardware.get("gpu_vram_total_gb") or 0.0)
    has_dgpu = bool(hardware.get("has_dedicated_gpu", False))
    disk_free_gb = hardware.get("disk_free_gb")
    eff_vram_gb = vram_gb if has_dgpu else 0.0

    # Tier classification matching REYAI rules:
    # - High:   16+ GB RAM (allowing 15.0+ usable reporting) AND 8+ GB VRAM (7.5+ GiB reported)
    # - Medium: 12+ GB RAM AND 4–6 GB VRAM (3.5+ GiB reported)
    # - Low:    <= 8 GB RAM OR no dedicated GPU (< 3.5 GiB VRAM)
    if ram_gb >= 15.0 and eff_vram_gb >= 7.5:
        tier = "high"
    elif ram_gb >= 11.5 and eff_vram_gb >= 3.5:
        tier = "medium"
    else:
        tier = "low"

    # Choose best primary model inside tier
    if tier == "high":
        if ram_gb >= 23.0 and eff_vram_gb >= 11.5 and (disk_free_gb is None or disk_free_gb >= 11.0):
            recommended_id = "qwen2.5-14b-q4"
        else:
            recommended_id = "qwen3.5-9b-q4"
    elif tier == "medium":
        # Default balanced pick for 4-6 GB VRAM is qwen3.5-4b (Q4)
        recommended_id = "qwen3.5-4b-q4"
    else:
        if (ram_gb > 0 and ram_gb < 7.0) or (disk_free_gb is not None and disk_free_gb < 3.5):
            recommended_id = "qwen2.5-1.5b-q4"
        else:
            recommended_id = "qwen2.5-3b-q4"

    norm_installed = {k.strip().lower() for k in (installed_keys or set()) if k and k.strip()}
    norm_active = {k.strip().lower() for k in (active_keys or set()) if k and k.strip()}

    def _matches_any(entry: ModelCatalogEntry, key_set: set[str]) -> bool:
        candidates = {entry.lms_model_key.lower(), *(a.lower() for a in entry.lms_aliases), entry.ollama_tag.lower()}
        for k in key_set:
            if k in candidates or any(c in k or k in c for c in candidates if len(c) >= 6):
                return True
        return False

    catalog_items: list[dict[str, Any]] = []
    recommended_item: dict[str, Any] | None = None
    for entry in MODEL_CATALOG:
        fits_ram = ram_gb <= 0 or ram_gb >= entry.min_ram_gb
        fits_vram = entry.min_vram_gb <= 0.0 or eff_vram_gb >= entry.min_vram_gb
        fits_disk = disk_free_gb is None or float(disk_free_gb) >= (entry.download_size_gb + 1.5)
        is_recommended = entry.model_id == recommended_id
        installed = _matches_any(entry, norm_installed)
        active = _matches_any(entry, norm_active)
        if not fits_disk and not installed:
            fit_status = "low_disk"
            fit_label = "Yetersiz Disk"
        elif fits_ram and fits_vram:
            fit_status = "recommended" if is_recommended else "compatible"
            fit_label = "Önerilen" if is_recommended else "Uyumlu"
        else:
            fit_status = "heavy"
            fit_label = "Donanım Sınırında"

        item = {
            **entry.to_dict(),
            "recommended": is_recommended,
            "installed": installed,
            "active": active,
            "fits_hardware": bool(fits_ram and fits_vram),
            "fits_disk": bool(fits_disk or installed),
            "fit_status": fit_status,
            "fit_label": fit_label,
        }
        catalog_items.append(item)
        if is_recommended:
            recommended_item = item

    tier_info = TIER_METADATA[tier]
    reason_parts = []
    if ram_gb > 0:
        reason_parts.append(f"{ram_gb:.1f} GB RAM")
    if has_dgpu and hardware.get("gpu_name"):
        reason_parts.append(f"{hardware['gpu_name']} ({vram_gb:.1f} GB VRAM)")
    elif hardware.get("gpu_name"):
        reason_parts.append(f"Dahili GPU ({hardware['gpu_name']})")
    else:
        reason_parts.append("Harici GPU tespit edilmedi")
    if disk_free_gb is not None:
        reason_parts.append(f"{float(disk_free_gb):.1f} GB boş disk")

    return {
        "tier": tier,
        "tier_label": tier_info["label"],
        "tier_range": tier_info["range_label"],
        "tier_description": tier_info["description"],
        "summary_reason": " · ".join(reason_parts),
        "recommended_model": recommended_item,
        "catalog": catalog_items,
    }


def _parse_progress_percent(line: str) -> float | None:
    clean = _ANSI_ESCAPE_RE.sub("", line or "")
    matches = _PERCENT_RE.findall(clean)
    if not matches:
        return None
    try:
        val = float(matches[-1])
        if 0.0 <= val <= 100.0:
            return round(val, 1)
    except ValueError:
        return None
    return None


def _parse_content_range_total(header_val: str | None) -> int | None:
    """Parse total byte length from HTTP Content-Range header (e.g. 'bytes 100-199/500')."""
    if not header_val:
        return None
    m = re.search(r"/(\d+)\s*$", str(header_val).strip())
    if not m:
        return None
    try:
        total = int(m.group(1))
        return total if total > 0 else None
    except ValueError:
        return None


def _format_speed_eta(downloaded: int, total: int, speed_bps: float, eta_seconds: float | None) -> str:
    dl_mb = downloaded / (1024.0 * 1024.0)
    parts: list[str] = []
    if total > 0:
        tot_mb = total / (1024.0 * 1024.0)
        parts.append(f"{dl_mb:.1f} MB / {tot_mb:.1f} MB")
    elif downloaded > 0:
        parts.append(f"{dl_mb:.1f} MB")
    if speed_bps > 0:
        speed_mb = speed_bps / (1024.0 * 1024.0)
        parts.append(f"{speed_mb:.1f} MB/sn")
    if eta_seconds is not None and eta_seconds >= 0:
        eta_int = int(round(eta_seconds))
        if eta_int >= 60:
            parts.append(f"Kalan: {eta_int // 60} dk {eta_int % 60} sn")
        else:
            parts.append(f"Kalan: {eta_int} sn")
    return " · ".join(parts)


def compute_file_sha256(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    """Compute hex SHA-256 digest of a file in streaming chunks."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            buf = fh.read(chunk_size)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest().lower()


def verify_file_sha256(path: Path, expected_sha256: str) -> bool:
    clean_expected = str(expected_sha256 or "").strip().lower()
    if not clean_expected:
        return True
    return compute_file_sha256(path) == clean_expected


# -------------------------------------------------------------------------
# Live Hugging Face Hub GGUF Search, File Listing & Hardware Fit Classifier
# -------------------------------------------------------------------------
HF_API_MODELS_URL = "https://huggingface.co/api/models"
HF_WEB_BASE_URL = "https://huggingface.co"
_HF_REPO_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_HF_GGUF_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/\-]{0,200}\.gguf$", re.IGNORECASE)
_HF_QUANT_RE = re.compile(
    r"(?:^|[._\-])((?:UD-)?(?:IQ[1-4]_[A-Z0-9]+|Q[2-8]_(?:K_(?:XXS|XS|S|M|L|XL)|K|0|1)|MXFP4(?:_MOE)?|FP16|F16|BF16|F32))(?:[._\-]|\.gguf$)",
    re.IGNORECASE,
)
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_SPLIT_SHARD_RE = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)


def validate_hf_repo_id(repo_id: str) -> str:
    """Fail-closed validation for Hugging Face 'org/model' repository IDs."""
    clean = str(repo_id or "").strip()
    if not clean:
        raise ValueError("Hugging Face depo kimliği (repo_id) boş olamaz.")
    assert_no_forbidden_secrets(clean, field_name="repo_id")
    if ".." in clean or "\\" in clean or not _HF_REPO_ID_RE.match(clean):
        raise ValueError(f"Geçersiz Hugging Face depo kimliği: {repo_id!r}")
    return clean


def validate_hf_gguf_filename(filename: str) -> str:
    """Fail-closed validation for `.gguf` file paths inside a Hugging Face repository."""
    clean = str(filename or "").strip().lstrip("/")
    if not clean:
        raise ValueError("GGUF dosya adı (filename) boş olamaz.")
    assert_no_forbidden_secrets(clean, field_name="filename")
    if ".." in clean or "\\" in clean or "\x00" in clean or not _HF_GGUF_FILENAME_RE.match(clean):
        raise ValueError(f"Geçersiz GGUF dosya adı: {filename!r}")
    parts = [p for p in clean.split("/") if p]
    if not parts or any(p in {".", ".."} for p in parts):
        raise ValueError(f"Geçersiz GGUF dosya yolu: {filename!r}")
    return "/".join(parts)


def build_hf_gguf_download_url(repo_id: str, filename: str) -> str:
    """Build a strictly pinned https://huggingface.co/{repo_id}/resolve/main/{filename} URL."""
    clean_repo = validate_hf_repo_id(repo_id)
    clean_file = validate_hf_gguf_filename(filename)
    encoded_path = "/".join(urllib.parse.quote(seg, safe="._-") for seg in clean_file.split("/"))
    return f"{HF_WEB_BASE_URL}/{clean_repo}/resolve/main/{encoded_path}"


def extract_gguf_quantization(filename: str) -> str:
    """Extract human-readable quantization tag (Q4_K_M, Q5_K_M, Q6_K, Q8_0, MXFP4, etc.) from filename."""
    base = Path(str(filename or "")).name
    m = _HF_QUANT_RE.search(base)
    if m:
        return m.group(1).upper()
    return "GGUF"


def classify_gguf_hardware_fit(
    size_gb: float,
    *,
    free_vram_gb: float | None = None,
    free_ram_gb: float | None = None,
) -> dict[str, Any]:
    """Compute hardware compatibility badge for a GGUF file from live free VRAM and free RAM."""
    eff_size = max(0.0, float(size_gb or 0.0))
    runtime_overhead_gb = 1.0 if eff_size > 0.05 else 0.0
    vram_reserve_gb = 1.15
    required_total_gb = round(eff_size + runtime_overhead_gb, 2)

    avail_vram = max(0.0, float(free_vram_gb)) if free_vram_gb is not None else 0.0
    avail_ram = max(0.0, float(free_ram_gb)) if free_ram_gb is not None else None
    usable_vram = max(0.0, avail_vram - vram_reserve_gb)

    if free_vram_gb is not None and usable_vram >= 0.35 and eff_size <= usable_vram:
        return {
            "fit_code": "full_gpu",
            "fit_label": "GPU'ya Tam Sığar",
            "fits_memory": True,
            "required_total_gb": required_total_gb,
        }
    if avail_ram is not None and (avail_vram + avail_ram) < required_total_gb:
        return {
            "fit_code": "insufficient_memory",
            "fit_label": "Bellek Yetersiz",
            "fits_memory": False,
            "required_total_gb": required_total_gb,
        }
    return {
        "fit_code": "hybrid_gpu_ram",
        "fit_label": "Hibrit GPU+RAM",
        "fits_memory": True,
        "required_total_gb": required_total_gb,
    }


def _hf_fetch_json(
    url: str,
    *,
    http_opener: Callable[[urllib.request.Request, float], Any] | None = None,
    timeout: float = 12.0,
) -> Any:
    """Fetch JSON from pinned Hugging Face Hub API URLs safely."""
    if not url.startswith(HF_API_MODELS_URL):
        raise ValueError("Yalnızca Hugging Face Hub API uç noktalarına erişilebilir.")
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "REYAI-ModelAdvisor/1.0",
        },
        method="GET",
    )
    try:
        cm = http_opener(req, timeout) if http_opener is not None else urllib.request.urlopen(req, timeout=timeout)
        with cm as resp:
            raw = resp.read()
            text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
            return json.loads(text)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Hugging Face API hatası (HTTP {exc.code}).") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Hugging Face Hub'a bağlanılamadı: {redact_secrets(str(exc.reason))}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError("Hugging Face API geçersiz JSON yanıtı döndürdü.") from exc
    except OSError as exc:
        raise RuntimeError(f"Hugging Face bağlantı hatası: {redact_secrets(str(exc))}") from exc


def search_hf_gguf_models(
    query: str = "",
    *,
    limit: int = 15,
    http_opener: Callable[[urllib.request.Request, float], Any] | None = None,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """Search Hugging Face Hub live for GGUF model repositories sorted by downloads."""
    clean_q = str(query or "").strip()[:120]
    if clean_q:
        assert_no_forbidden_secrets(clean_q, field_name="search_query")
    eff_limit = max(1, min(30, int(limit or 15)))
    params: dict[str, str] = {
        "filter": "gguf",
        "sort": "downloads",
        "direction": "-1",
        "limit": str(eff_limit),
    }
    if clean_q:
        params["search"] = clean_q
    url = f"{HF_API_MODELS_URL}?{urllib.parse.urlencode(params)}"
    raw_items = _hf_fetch_json(url, http_opener=http_opener, timeout=timeout)
    if not isinstance(raw_items, list):
        raw_items = []

    models: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        if item.get("private"):
            continue
        raw_id = str(item.get("id") or item.get("modelId") or "").strip()
        if not raw_id or not _HF_REPO_ID_RE.match(raw_id):
            continue
        author, name = raw_id.split("/", 1)
        tags = [str(t) for t in (item.get("tags") or []) if isinstance(t, str)][:12]
        models.append(
            {
                "repo_id": raw_id,
                "author": author,
                "name": name,
                "downloads": int(item.get("downloads") or 0),
                "likes": int(item.get("likes") or 0),
                "last_modified": str(item.get("lastModified") or item.get("createdAt") or ""),
                "pipeline_tag": str(item.get("pipeline_tag") or ""),
                "gated": bool(item.get("gated", False)),
                "tags": tags,
                "url": f"{HF_WEB_BASE_URL}/{raw_id}",
            }
        )
    return {
        "query": clean_q,
        "limit": eff_limit,
        "count": len(models),
        "models": models,
    }


def list_hf_repo_gguf_files(
    repo_id: str,
    *,
    free_vram_gb: float | None = None,
    total_vram_gb: float | None = None,
    free_ram_gb: float | None = None,
    total_ram_gb: float | None = None,
    http_opener: Callable[[urllib.request.Request, float], Any] | None = None,
    timeout: float = 12.0,
) -> dict[str, Any]:
    """Fetch `.gguf` variants, real file sizes (GB), download URLs, and VRAM/RAM compatibility labels for a HF repo."""
    clean_repo = validate_hf_repo_id(repo_id)
    tree_url = f"{HF_API_MODELS_URL}/{clean_repo}/tree/main?recursive=true"
    try:
        raw = _hf_fetch_json(tree_url, http_opener=http_opener, timeout=timeout)
    except RuntimeError as exc:
        if "HTTP 404" in str(exc):
            blobs_url = f"{HF_API_MODELS_URL}/{clean_repo}?blobs=true"
            raw = _hf_fetch_json(blobs_url, http_opener=http_opener, timeout=timeout)
        else:
            raise

    raw_entries: list[dict[str, Any]] = []
    if isinstance(raw, list):
        raw_entries = [x for x in raw if isinstance(x, dict)]
    elif isinstance(raw, dict) and isinstance(raw.get("siblings"), list):
        raw_entries = [x for x in raw["siblings"] if isinstance(x, dict)]

    files: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in raw_entries:
        etype = str(entry.get("type") or "file").lower()
        if etype not in {"file", ""}:
            continue
        raw_path = str(entry.get("path") or entry.get("rfilename") or "").strip()
        if not raw_path or not raw_path.lower().endswith(".gguf"):
            continue
        low_name = Path(raw_path).name.lower()
        if "imatrix" in low_name:
            continue
        is_mmproj = "mmproj" in low_name
        try:
            clean_path = validate_hf_gguf_filename(raw_path)
        except ValueError:
            continue
        dedupe = clean_path.lower()
        if dedupe in seen:
            continue
        seen.add(dedupe)

        lfs = entry.get("lfs") if isinstance(entry.get("lfs"), dict) else {}
        size_bytes = int(lfs.get("size") or entry.get("size") or 0)
        size_gb = round(size_bytes / (1024.0 ** 3), 2) if size_bytes > 0 else 0.0
        oid = str(lfs.get("oid") or lfs.get("sha256") or "").strip().lower()
        sha256 = oid if _SHA256_HEX_RE.match(oid) else None
        quant = extract_gguf_quantization(clean_path)
        if is_mmproj:
            fit = {
                "fit_code": "mmproj",
                "fit_label": "Görsel Projektör (Vision mmproj)",
                "fits_memory": True,
                "required_total_gb": round(size_gb, 2),
            }
        else:
            fit = classify_gguf_hardware_fit(
                size_gb,
                free_vram_gb=free_vram_gb,
                free_ram_gb=free_ram_gb,
            )
        split_match = _SPLIT_SHARD_RE.search(clean_path)
        files.append(
            {
                "repo_id": clean_repo,
                "filename": clean_path,
                "basename": Path(clean_path).name,
                "quantization": quant,
                "size_bytes": size_bytes,
                "size_gb": size_gb,
                "download_url": build_hf_gguf_download_url(clean_repo, clean_path),
                "sha256": sha256,
                "is_split": bool(split_match),
                "is_mmproj": is_mmproj,
                "fit_code": fit["fit_code"],
                "fit_label": fit["fit_label"],
                "fits_memory": fit["fits_memory"],
                "required_total_gb": fit["required_total_gb"],
            }
        )

    files.sort(key=lambda f: (1 if f["is_mmproj"] else 0, 0 if f["size_bytes"] > 0 else 1, f["size_bytes"], f["basename"].lower()))
    mmproj_files = [f for f in files if f["is_mmproj"]]
    return {
        "repo_id": clean_repo,
        "count": len(files),
        "has_vision": len(mmproj_files) > 0,
        "mmproj_files": mmproj_files,
        "files": files,
        "memory": {
            "free_vram_gb": free_vram_gb,
            "total_vram_gb": total_vram_gb,
            "free_ram_gb": free_ram_gb,
            "total_ram_gb": total_ram_gb,
        },
    }


class LocalModelManager:
    """Manages local engine discovery (LM Studio / Ollama), background downloads with live progress, pause/resume & auto-activation."""

    def __init__(
        self,
        *,
        state_dir: Path,
        emergency_stop: EmergencyStopController,
        on_model_activated: Callable[[str], None] | None = None,
        cmd_runner: CmdRunnerFn | None = None,
        popen_factory: PopenFactoryFn | None = None,
        lms_cli_path: Path | str | None = None,
        ollama_cli_path: Path | str | None = None,
        http_opener: Callable[[urllib.request.Request, float], Any] | None = None,
        downloads_dir: Path | str | None = None,
        disk_partitions_fn: DiskPartitionsFn | None = None,
        llama_runtime: Any | None = None,
    ) -> None:
        self.state_dir = Path(state_dir).resolve()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.downloads_dir = Path(downloads_dir).resolve() if downloads_dir else (self.state_dir / "model_downloads")
        self.active_model_path = self.state_dir / "active_model.json"
        self.download_config_path = self.state_dir / "model_download_config.json"
        self.generation_settings_path = self.state_dir / "generation_settings.json"
        self.emergency_stop = emergency_stop
        self._on_model_activated = on_model_activated
        self._cmd_runner = cmd_runner or _default_cmd_runner
        self._popen_factory = popen_factory or _default_popen_factory
        self._http_opener = http_opener
        self._disk_partitions_fn = disk_partitions_fn
        self._llama_runtime = llama_runtime
        self._lms_override = Path(lms_cli_path) if lms_cli_path else None
        self._ollama_override = Path(ollama_cli_path) if ollama_cli_path else None

        self._lock = threading.RLock()
        self._current_proc: Any | None = None
        self._active_part_path: Path | None = None
        self._cancel_event = threading.Event()
        self._pause_event = threading.Event()
        self._resume_event = threading.Event()
        self._resume_event.set()
        self._worker_paused_event = threading.Event()
        self._job: dict[str, Any] = {
            "job_id": None,
            "model_id": None,
            "display_name": None,
            "lms_model_key": None,
            "engine": None,
            "status": "idle",
            "paused": False,
            "progress_percent": 0.0,
            "download_percent": 0.0,
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "speed_bps": 0.0,
            "eta_seconds": None,
            "part_file": None,
            "target_drive": None,
            "target_dir": None,
            "stage_label": "Hazır",
            "detail": "",
            "started_at": None,
            "updated_at": None,
            "finished_at": None,
            "error": None,
        }

    def detect_engine(self) -> dict[str, Any]:
        """Locate installed local model engines in priority order (embedded llama-server -> LM Studio -> Ollama)."""
        engines_available: list[str] = []
        llama_bin: Path | None = None
        if self._llama_runtime is not None and self._llama_runtime.is_binary_available():
            llama_bin = self._llama_runtime.binary_path()
            engines_available.append("llama_server")

        lms_path: Path | None = None
        if self._lms_override is not None:
            lms_path = self._lms_override
        else:
            home_lms = Path.home() / ".lmstudio" / "bin" / ("lms.exe" if os.name == "nt" else "lms")
            if home_lms.is_file():
                lms_path = home_lms
            else:
                found = shutil.which("lms")
                if found:
                    lms_path = Path(found)
        if lms_path is not None and (self._lms_override is not None or lms_path.is_file()):
            engines_available.append("lmstudio")
        else:
            lms_path = None

        ollama_path: Path | None = None
        if self._ollama_override is not None:
            ollama_path = self._ollama_override
        else:
            found_ol = shutil.which("ollama")
            if found_ol:
                ollama_path = Path(found_ol)
        if ollama_path is not None and (self._ollama_override is not None or ollama_path.is_file()):
            engines_available.append("ollama")
        else:
            ollama_path = None

        if llama_bin is not None:
            return {
                "engine": "llama_server",
                "cli_path": str(llama_bin),
                "available": True,
                "engines_available": engines_available,
                "direct_gguf_supported": True,
            }
        if lms_path is not None:
            return {
                "engine": "lmstudio",
                "cli_path": str(lms_path),
                "available": True,
                "engines_available": engines_available,
                "direct_gguf_supported": True,
            }
        if ollama_path is not None:
            return {
                "engine": "ollama",
                "cli_path": str(ollama_path),
                "available": True,
                "engines_available": engines_available,
                "direct_gguf_supported": True,
            }
        return {
            "engine": "none",
            "cli_path": None,
            "available": False,
            "engines_available": [],
            "direct_gguf_supported": True,
        }

    def list_local_gguf_models(
        self,
        *,
        include_lmstudio_cache: bool = True,
        include_mmproj: bool = False,
    ) -> list[dict[str, Any]]:
        """Scan configured download directories (and optional LM Studio cache) for local `.gguf` files."""
        dirs: list[Path | str] = []
        cfg = self.get_download_target_config()
        if cfg.get("target_dir"):
            dirs.append(str(cfg["target_dir"]))
        dirs.append(self.downloads_dir)
        # Include default REYAI_Models folder on all detected fixed disks & LM Studio cache on real host
        is_isolated_double = (
            self._disk_partitions_fn is not None
            or self._lms_override is not None
            or self._ollama_override is not None
            or self._http_opener is not None
            or self._cmd_runner is not _default_cmd_runner
            or self._popen_factory is not _default_popen_factory
        )
        if not is_isolated_double:
            try:
                for d in scan_local_disks():
                    if d.get("default_models_dir"):
                        dirs.append(str(d["default_models_dir"]))
            except Exception:
                pass
            if include_lmstudio_cache:
                for cand in (
                    Path.home() / ".lmstudio" / "models",
                    Path.home() / ".cache" / "lm-studio" / "models",
                ):
                    if cand.is_dir():
                        dirs.append(cand)
        return list_local_gguf_files(dirs, include_mmproj=include_mmproj)

    def resolve_allowed_gguf_path(self, raw_path: str, *, include_mmproj: bool = False) -> dict[str, Any]:
        """Fail-closed validation: allow operating only on a discovered non-symlink `.gguf` inside allowed model dirs."""
        clean = str(raw_path or "").strip()
        if not clean or "\x00" in clean:
            raise ValueError("Geçerli bir yerel .gguf dosya yolu belirtilmelidir.")
        discovered = self.list_local_gguf_models(include_mmproj=include_mmproj)
        try:
            want = str(Path(clean).resolve())
        except OSError as exc:
            raise ValueError(f"Geçersiz dosya yolu: {exc}") from exc
        want_key = want.lower() if os.name == "nt" else want
        for item in discovered:
            item_key = item["path"].lower() if os.name == "nt" else item["path"]
            if item_key == want_key:
                return item
        raise PermissionError(
            "Güvenlik reddi: Yalnızca REYAI veya yerel model klasörlerinde keşfedilen .gguf dosyaları üzerinde işlem yapılabilir."
        )

    def get_generation_settings(self) -> dict[str, Any]:
        """Read persisted generation controls (temperature & ctx_size) with safe defaults."""
        default_ctx = int(getattr(self._llama_runtime, "ctx_size", MIN_CTX_SIZE) or MIN_CTX_SIZE)
        default_ctx = min(MAX_CTX_SIZE, max(MIN_CTX_SIZE, default_ctx))
        if not self.generation_settings_path.exists():
            return {
                "temperature": 0.2,
                "ctx_size": default_ctx,
                "is_default": True,
                "min_ctx_size": MIN_CTX_SIZE,
                "max_ctx_size": 32768,
                "updated_at": None,
            }
        try:
            raw = json.loads(self.generation_settings_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("invalid")
            temp = normalize_temperature(raw.get("temperature"), default=0.2)
            raw_ctx = int(raw.get("ctx_size") or default_ctx)
            ctx = min(MAX_CTX_SIZE, max(MIN_CTX_SIZE, raw_ctx))
            return {
                "temperature": float(temp if temp is not None else 0.2),
                "ctx_size": ctx,
                "is_default": False,
                "min_ctx_size": MIN_CTX_SIZE,
                "max_ctx_size": 32768,
                "updated_at": raw.get("updated_at"),
            }
        except Exception:
            return {
                "temperature": 0.2,
                "ctx_size": default_ctx,
                "is_default": True,
                "min_ctx_size": MIN_CTX_SIZE,
                "max_ctx_size": 32768,
                "updated_at": None,
            }

    def set_generation_settings(
        self,
        *,
        temperature: float | int | str | None = None,
        ctx_size: int | str | None = None,
    ) -> dict[str, Any]:
        """Validate and persist generation controls (temperature 0.0–2.0, ctx_size >= 8192)."""
        self.emergency_stop.assert_tool_allowed("models.config", is_mutating=True)
        cur = self.get_generation_settings()
        eff_temp = (
            normalize_temperature(temperature)
            if (temperature is not None and str(temperature).strip() != "")
            else float(cur["temperature"])
        )
        if eff_temp is None:
            eff_temp = 0.2
        if ctx_size is not None and str(ctx_size).strip() != "":
            if isinstance(ctx_size, bool):
                raise ValueError("Geçersiz bağlam uzunluğu (ctx_size).")
            try:
                parsed_ctx = int(ctx_size)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Geçersiz bağlam uzunluğu (ctx_size): {ctx_size!r}") from exc
            if parsed_ctx < MIN_CTX_SIZE or parsed_ctx > MAX_CTX_SIZE:
                raise ValueError(f"Bağlam uzunluğu (ctx_size) {MIN_CTX_SIZE} ile {MAX_CTX_SIZE} arasında olmalıdır.")
            eff_ctx = parsed_ctx
        else:
            eff_ctx = int(cur["ctx_size"])

        payload = {
            "temperature": round(float(eff_temp), 2),
            "ctx_size": int(eff_ctx),
            "updated_at": utc_now_iso(),
        }
        tmp = self.generation_settings_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.generation_settings_path)
        if self._llama_runtime is not None:
            self._llama_runtime.ctx_size = eff_ctx
        return {
            **payload,
            "is_default": False,
            "min_ctx_size": MIN_CTX_SIZE,
            "max_ctx_size": 32768,
        }

    def delete_local_gguf(self, raw_path: str) -> dict[str, Any]:
        """Safely delete a discovered local `.gguf` (or `mmproj`) file, stopping runtime first if currently loaded."""
        self.emergency_stop.assert_tool_allowed("models.delete", is_mutating=True)
        allowed = self.resolve_allowed_gguf_path(raw_path, include_mmproj=True)
        target = Path(allowed["path"])
        if target.is_symlink():
            raise PermissionError("Güvenlik reddi: sembolik bağlantılı dosya silinemez.")
        if not target.is_file():
            raise FileNotFoundError(f"Silinecek .gguf dosyası bulunamadı: {target.name}")

        with self._lock:
            part_cur = self._active_part_path
            if self._job["status"] in {"starting", "downloading", "paused", "activating"} and part_cur is not None:
                if part_cur.with_suffix("") == target or part_cur == target:
                    raise ValueError("Bu model şu anda indiriliyor; önce indirmeyi iptal edin.")

        stopped_runtime = False
        if self._llama_runtime is not None:
            rt_status = self._llama_runtime.status()
            act_model = str(rt_status.get("active_model_path") or "").strip().lower()
            act_mmproj = str(rt_status.get("active_mmproj_path") or "").strip().lower()
            target_key = str(target.resolve()).lower()
            if target_key in {act_model, act_mmproj} and rt_status.get("running"):
                self._llama_runtime.stop()
                stopped_runtime = True

        size_bytes = int(allowed.get("size_bytes") or target.stat().st_size)
        target.unlink()
        # Clean up any leftover .part sidecar
        sidecar_part = target.with_name(target.name + ".part")
        if sidecar_part.is_file() and not sidecar_part.is_symlink():
            try:
                sidecar_part.unlink()
            except OSError:
                pass

        return {
            "deleted": True,
            "path": str(target),
            "filename": target.name,
            "model_id": allowed["model_id"],
            "size_bytes": size_bytes,
            "freed_gb": round(size_bytes / (1024.0 ** 3), 2),
            "was_mmproj": bool(allowed.get("is_mmproj", False)),
            "stopped_runtime": stopped_runtime,
        }

    def list_installed_and_active(self) -> dict[str, Any]:
        """Query local engines & local GGUF folders for installed and active LLM keys."""
        eng = self.detect_engine()
        installed: list[str] = []
        active: list[str] = []
        local_ggufs = self.list_local_gguf_models()
        for g in local_ggufs:
            if not g.get("is_embedding") and g["model_id"] not in installed:
                installed.append(g["model_id"])
        if self._llama_runtime is not None and self._llama_runtime.active_model_alias:
            alias = self._llama_runtime.active_model_alias
            if alias not in installed:
                installed.append(alias)
            if self._llama_runtime.check_health(timeout=0.3) and alias not in active:
                active.append(alias)

        if eng["engine"] == "lmstudio" and eng["cli_path"]:
            try:
                rc, out, _ = self._cmd_runner([eng["cli_path"], "ls", "--json"], 4.0)
                if rc == 0 and out.strip():
                    parsed = json.loads(out)
                    if isinstance(parsed, list):
                        for item in parsed:
                            if isinstance(item, dict) and item.get("type", "llm") == "llm" and item.get("modelKey"):
                                mk = str(item["modelKey"])
                                if mk not in installed:
                                    installed.append(mk)
            except Exception:
                pass
            try:
                rc, out, _ = self._cmd_runner([eng["cli_path"], "ps", "--json"], 4.0)
                if rc == 0 and out.strip():
                    parsed = json.loads(out)
                    if isinstance(parsed, list):
                        for item in parsed:
                            if isinstance(item, dict) and item.get("type", "llm") == "llm" and item.get("modelKey"):
                                mk = str(item["modelKey"])
                                if mk not in active:
                                    active.append(mk)
            except Exception:
                pass
        elif eng["engine"] == "ollama" and eng["cli_path"]:
            try:
                rc, out, _ = self._cmd_runner([eng["cli_path"], "list"], 4.0)
                if rc == 0 and out.strip():
                    for line in out.splitlines()[1:]:
                        cols = line.split()
                        if cols and cols[0].strip() not in installed:
                            installed.append(cols[0].strip())
            except Exception:
                pass

        persisted = self.get_persisted_active_model()
        return {
            "engine": eng,
            "installed_keys": installed,
            "active_keys": active,
            "local_gguf_files": local_ggufs,
            "persisted_active_model": persisted,
        }

    def get_persisted_active_model_record(self) -> dict[str, Any] | None:
        if not self.active_model_path.exists():
            return None
        try:
            data = json.loads(self.active_model_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("model_key"):
                return dict(data)
        except Exception:
            return None
        return None

    def get_persisted_active_model(self) -> str | None:
        rec = self.get_persisted_active_model_record()
        if rec and rec.get("model_key"):
            return str(rec["model_key"]).strip()
        return None

    def _persist_active_model(
        self,
        model_key: str,
        *,
        model_id: str | None = None,
        gguf_path: str | None = None,
        engine: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "model_key": str(model_key).strip(),
            "model_id": model_id,
            "updated_at": utc_now_iso(),
        }
        if gguf_path:
            payload["gguf_path"] = str(gguf_path)
        if engine:
            payload["engine"] = str(engine)
        tmp = self.active_model_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.active_model_path)

    def get_download_target_config(self) -> dict[str, Any]:
        """Read persisted user-selected target drive & model download directory."""
        if not self.download_config_path.exists():
            return {"target_drive": None, "target_dir": None, "updated_at": None}
        try:
            data = json.loads(self.download_config_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return {"target_drive": None, "target_dir": None, "updated_at": None}
            raw_drive = data.get("target_drive")
            raw_dir = data.get("target_dir")
            clean_drive = normalize_drive_key(raw_drive) if raw_drive else None
            clean_dir = _validate_target_dir_string(str(raw_dir)) if raw_dir else None
            if clean_drive is None and clean_dir:
                clean_drive = normalize_drive_key(clean_dir)
            return {
                "target_drive": clean_drive,
                "target_dir": clean_dir,
                "updated_at": data.get("updated_at"),
            }
        except Exception:
            return {"target_drive": None, "target_dir": None, "updated_at": None}

    def _persist_download_target_config(self, *, target_drive: str, target_dir: str) -> dict[str, Any]:
        payload = {
            "target_drive": target_drive,
            "target_dir": target_dir,
            "updated_at": utc_now_iso(),
        }
        tmp = self.download_config_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.download_config_path)
        return payload

    @staticmethod
    def _find_matching_disk(disks: list[dict[str, Any]], drive_key: str | None) -> dict[str, Any] | None:
        if not drive_key or not disks:
            return None
        want = drive_key.upper()
        for d in disks:
            if str(d.get("drive") or "").upper() == want:
                return d
        # On POSIX mounts (e.g. '/data' under '/'), match longest mountpoint prefix
        if drive_key.startswith("/"):
            best: dict[str, Any] | None = None
            for d in disks:
                mp = str(d.get("mountpoint") or d.get("drive") or "")
                if mp and (drive_key == mp or drive_key.startswith(mp.rstrip("/") + "/") or mp == "/"):
                    if best is None or len(mp) > len(str(best.get("mountpoint") or "")):
                        best = d
            return best
        return None

    def set_download_target_config(
        self,
        *,
        target_drive: str | None = None,
        target_dir: str | None = None,
        disks: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Validate and persist user-selected target drive and/or directory for model downloads."""
        self.emergency_stop.assert_tool_allowed("models.config", is_mutating=True)
        resolved = self.resolve_download_target(
            target_drive=target_drive,
            target_dir=target_dir,
            disks=disks,
            persist_explicit=True,
            require_explicit=True,
        )
        return resolved

    def resolve_download_target(
        self,
        *,
        target_drive: str | None = None,
        target_dir: str | None = None,
        disks: list[dict[str, Any]] | None = None,
        persist_explicit: bool = False,
        require_explicit: bool = False,
    ) -> dict[str, Any]:
        """Resolve effective model download drive/folder (explicit > saved config > largest free disk)."""
        avail_disks = disks if disks is not None else scan_local_disks(disk_partitions_fn=self._disk_partitions_fn)
        has_explicit = bool((target_drive and str(target_drive).strip()) or (target_dir and str(target_dir).strip()))
        if require_explicit and not has_explicit:
            raise ValueError("Hedef disk (target_drive) veya klasör (target_dir) belirtilmelidir.")

        if has_explicit:
            clean_dir = _validate_target_dir_string(str(target_dir)) if target_dir and str(target_dir).strip() else None
            clean_drive = normalize_drive_key(target_drive) if target_drive and str(target_drive).strip() else None
            if target_drive and str(target_drive).strip() and clean_drive is None:
                raise ValueError(f"Geçersiz hedef sürücü: {target_drive!r}")
            if clean_dir is not None:
                dir_drive = normalize_drive_key(clean_dir)
                if clean_drive and dir_drive and clean_drive.upper() != dir_drive.upper():
                    raise ValueError(
                        f"Hedef klasör ({clean_dir}) seçilen sürücü ({clean_drive}) ile uyuşmuyor."
                    )
                clean_drive = clean_drive or dir_drive
            matched = self._find_matching_disk(avail_disks, clean_drive)
            if avail_disks and matched is None:
                raise ValueError(f"Seçilen yerel disk sistemde bulunamadı: {clean_drive or target_drive!r}")
            resolved_drive = matched["drive"] if matched is not None else (clean_drive or normalize_drive_key(self.downloads_dir) or "")
            resolved_dir = clean_dir or (matched["default_models_dir"] if matched is not None else default_models_dir_for_drive(resolved_drive))
            saved_meta = (
                self._persist_download_target_config(target_drive=resolved_drive, target_dir=resolved_dir)
                if persist_explicit
                else {"updated_at": None}
            )
            return {
                "target_drive": resolved_drive,
                "target_dir": resolved_dir,
                "free_gb": matched.get("free_gb") if matched is not None else None,
                "total_gb": matched.get("total_gb") if matched is not None else None,
                "default_drive": next((d["drive"] for d in avail_disks if d.get("is_default")), resolved_drive),
                "source": "explicit",
                "updated_at": saved_meta.get("updated_at"),
            }

        cfg = self.get_download_target_config()
        if cfg.get("target_drive") or cfg.get("target_dir"):
            matched = self._find_matching_disk(avail_disks, cfg.get("target_drive") or normalize_drive_key(cfg.get("target_dir")))
            if matched is not None:
                resolved_dir = cfg.get("target_dir") or matched["default_models_dir"]
                return {
                    "target_drive": matched["drive"],
                    "target_dir": resolved_dir,
                    "free_gb": matched.get("free_gb"),
                    "total_gb": matched.get("total_gb"),
                    "default_drive": next((d["drive"] for d in avail_disks if d.get("is_default")), matched["drive"]),
                    "source": "config",
                    "updated_at": cfg.get("updated_at"),
                }

        default_disk = next((d for d in avail_disks if d.get("is_default")), None) or (avail_disks[0] if avail_disks else None)
        if default_disk is not None:
            return {
                "target_drive": default_disk["drive"],
                "target_dir": default_disk["default_models_dir"],
                "free_gb": default_disk.get("free_gb"),
                "total_gb": default_disk.get("total_gb"),
                "default_drive": default_disk["drive"],
                "source": "default",
                "updated_at": None,
            }

        return {
            "target_drive": normalize_drive_key(self.downloads_dir),
            "target_dir": str(self.downloads_dir),
            "free_gb": None,
            "total_gb": None,
            "default_drive": normalize_drive_key(self.downloads_dir),
            "source": "fallback",
            "updated_at": None,
        }

    def get_job_status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._job)

    def _update_job(self, **kwargs: Any) -> None:
        with self._lock:
            self._job.update(kwargs)
            self._job["updated_at"] = utc_now_iso()

    def _update_download_progress(self, **kwargs: Any) -> None:
        """Update job fields during active download without clobbering concurrent pause or cancel state."""
        with self._lock:
            if self._cancel_event.is_set() or self._job["status"] == "cancelled":
                return
            if self._pause_event.is_set() or self._job["status"] == "paused":
                # Keep byte/percent counters fresh while preserving paused status and zeroed speed/ETA
                for key in ("downloaded_bytes", "total_bytes", "download_percent", "progress_percent"):
                    if key in kwargs:
                        self._job[key] = kwargs[key]
                self._job["status"] = "paused"
                self._job["paused"] = True
                self._job["speed_bps"] = 0.0
                self._job["eta_seconds"] = None
                self._job["updated_at"] = utc_now_iso()
                return
            self._job.update(kwargs)
            self._job["updated_at"] = utc_now_iso()

    def _cleanup_part_file(self, part_path: Path | None) -> None:
        if part_path is None:
            return
        try:
            if part_path.exists():
                part_path.unlink()
        except OSError:
            pass

    def pause_download(self) -> dict[str, Any]:
        """Pause an active download while preserving partial bytes (.part file) and zeroing speed/ETA."""
        self.emergency_stop.assert_tool_allowed("models.pause", is_mutating=True)
        with self._lock:
            status = self._job["status"]
            if status == "paused":
                return dict(self._job)
            if status not in {"starting", "downloading"}:
                return dict(self._job)
            self._pause_event.set()
            self._resume_event.clear()
            proc = self._current_proc
            if proc is not None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            base_name = self._job.get("display_name") or "Model"
            pct = float(self._job.get("download_percent") or 0.0)
            pct_part = f" %{pct:.1f}" if pct > 0 else ""
            self._job["status"] = "paused"
            self._job["paused"] = True
            self._job["speed_bps"] = 0.0
            self._job["eta_seconds"] = None
            self._job["stage_label"] = f"{base_name} indiriliyor{pct_part} (Duraklatıldı)"
            dl_bytes = int(self._job.get("downloaded_bytes") or 0)
            tot_bytes = int(self._job.get("total_bytes") or 0)
            if dl_bytes > 0:
                self._job["detail"] = _format_speed_eta(dl_bytes, tot_bytes, 0.0, None) + " · Duraklatıldı"
            else:
                self._job["detail"] = "İndirme duraklatıldı; kaldığı yerden devam etmeye hazır."
            self._job["updated_at"] = utc_now_iso()
            return dict(self._job)

    def resume_download(self) -> dict[str, Any]:
        """Resume a paused download from the preserved partial byte offset."""
        self.emergency_stop.assert_tool_allowed("models.resume", is_mutating=True)
        with self._lock:
            if self._cancel_event.is_set() or self._job["status"] in {"idle", "completed", "failed", "cancelled"}:
                return dict(self._job)
            if not self._pause_event.is_set() and self._job["status"] != "paused" and not self._job.get("paused"):
                return dict(self._job)
            base_name = self._job.get("display_name") or "Model"
            self._pause_event.clear()
            self._worker_paused_event.clear()
            self._job["status"] = "downloading"
            self._job["paused"] = False
            self._job["stage_label"] = f"{base_name} indirmeye devam ediliyor..."
            self._job["detail"] = "Kaldığı yerden devam ediliyor..."
            self._job["updated_at"] = utc_now_iso()
            self._resume_event.set()
            return dict(self._job)

    def cancel_download(self) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("models.cancel", is_mutating=True)
        with self._lock:
            if self._job["status"] not in {"starting", "downloading", "paused", "activating"}:
                return dict(self._job)
            self._cancel_event.set()
            self._pause_event.clear()
            self._worker_paused_event.clear()
            self._resume_event.set()
            proc = self._current_proc
            if proc is not None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            part_path = self._active_part_path
            self._active_part_path = None
            self._cleanup_part_file(part_path)
            self._job["status"] = "cancelled"
            self._job["paused"] = False
            self._job["speed_bps"] = 0.0
            self._job["eta_seconds"] = None
            self._job["part_file"] = None
            self._job["stage_label"] = "İndirme kullanıcı tarafından iptal edildi."
            self._job["detail"] = ""
            self._job["finished_at"] = utc_now_iso()
            self._job["updated_at"] = self._job["finished_at"]
            return dict(self._job)

    def start_download_and_activate(
        self,
        model_id: str,
        *,
        disk_free_gb: float | None = None,
        run_sync: bool = False,
        download_url: str | None = None,
        target_drive: str | None = None,
        target_dir: str | None = None,
        disks: list[dict[str, Any]] | None = None,
        prefer_direct_gguf: bool = False,
        expected_sha256: str | None = None,
    ) -> dict[str, Any]:
        """Start background download + auto-activation for an allowlisted catalog model."""
        self.emergency_stop.assert_tool_allowed("models.download", is_mutating=True)
        clean_id = str(model_id or "").strip()
        entry = MODEL_CATALOG_BY_ID.get(clean_id)
        if entry is None:
            raise ValueError(f"Katalogda bulunmayan model reddedildi: {model_id!r}")

        has_explicit_target = bool((target_drive and str(target_drive).strip()) or (target_dir and str(target_dir).strip()))
        saved_cfg = self.get_download_target_config()
        has_saved_target = bool(saved_cfg.get("target_drive") or saved_cfg.get("target_dir"))
        if has_explicit_target or has_saved_target:
            resolved_target = self.resolve_download_target(
                target_drive=target_drive,
                target_dir=target_dir,
                disks=disks,
                persist_explicit=False,
            )
            effective_target_dir = Path(resolved_target["target_dir"])
            effective_target_drive = resolved_target.get("target_drive")
            if disk_free_gb is None and resolved_target.get("free_gb") is not None:
                disk_free_gb = float(resolved_target["free_gb"])
        else:
            effective_target_dir = self.downloads_dir
            effective_target_drive = normalize_drive_key(self.downloads_dir)

        eng = self.detect_engine()
        explicit_url = str(download_url).strip() if download_url and str(download_url).strip() else None
        use_direct_gguf = bool(
            explicit_url
            or prefer_direct_gguf
            or eng["engine"] == "llama_server"
            or (not eng["available"] and entry.download_url)
        )
        eff_url = explicit_url or (entry.download_url if use_direct_gguf else None)
        eff_sha256 = (str(expected_sha256).strip().lower() if expected_sha256 else None) or entry.sha256

        if not eff_url and (not eng["available"] or not eng["cli_path"]):
            raise RuntimeError(
                "Yerel model motoru (gömülü llama-server, LM Studio CLI 'lms' veya Ollama) bulunamadı."
            )

        inv = self.list_installed_and_active() if eng.get("available") else {"installed_keys": [], "active_keys": []}
        installed_lower = {k.lower(): k for k in inv["installed_keys"]}
        local_gguf_candidate = effective_target_dir / f"{entry.model_id}.gguf"
        already_installed_key = None if explicit_url else (
            entry.model_id if (use_direct_gguf and local_gguf_candidate.is_file()) else self._match_installed_key(entry, installed_lower)
        )

        if already_installed_key is None and disk_free_gb is not None:
            required_gb = round(entry.download_size_gb + _MIN_DISK_HEADROOM_GB, 1)
            if float(disk_free_gb) < required_gb:
                drive_hint = f" ({effective_target_drive})" if effective_target_drive else ""
                raise ValueError(
                    f"Yetersiz boş disk alanı{drive_hint}: {entry.display_name} için en az {required_gb:.1f} GB boş alan gerekli "
                    f"(mevcut: {float(disk_free_gb):.1f} GB)."
                )

        if has_explicit_target and effective_target_drive:
            self._persist_download_target_config(
                target_drive=effective_target_drive,
                target_dir=str(effective_target_dir),
            )

        with self._lock:
            if self._job["status"] in {"starting", "downloading", "paused", "activating"}:
                raise ValueError("Devam eden bir model indirme/kurulum işlemi zaten var.")
            self._cancel_event.clear()
            self._pause_event.clear()
            self._worker_paused_event.clear()
            self._resume_event.set()
            self._active_part_path = None
            now = utc_now_iso()
            job_id = f"mdl-{int(os.getpid())}-{abs(hash((clean_id, now))) % 100000:05d}"
            self._job = {
                "job_id": job_id,
                "model_id": entry.model_id,
                "display_name": entry.display_name,
                "lms_model_key": already_installed_key or entry.lms_model_key,
                "engine": eng["engine"] if eng.get("available") else "http",
                "status": "activating" if already_installed_key else "starting",
                "paused": False,
                "progress_percent": 85.0 if already_installed_key else 2.0,
                "download_percent": 100.0 if already_installed_key else 0.0,
                "downloaded_bytes": 0,
                "total_bytes": 0,
                "speed_bps": 0.0,
                "eta_seconds": None,
                "part_file": None,
                "target_drive": effective_target_drive,
                "target_dir": str(effective_target_dir),
                "stage_label": (
                    f"{entry.display_name} zaten indirili — aktif ediliyor..."
                    if already_installed_key
                    else f"{entry.display_name} indirmesi başlatılıyor..."
                ),
                "detail": f"Hedef klasör: {effective_target_dir}" if not already_installed_key else "",
                "started_at": now,
                "updated_at": now,
                "finished_at": None,
                "error": None,
            }
            snapshot = dict(self._job)

        if run_sync:
            self._run_download_worker(
                entry,
                eng,
                already_installed_key,
                download_url=eff_url,
                target_dir=effective_target_dir,
                expected_sha256=eff_sha256,
            )
            return self.get_job_status()

        th = threading.Thread(
            target=self._run_download_worker,
            args=(entry, eng, already_installed_key, eff_url, effective_target_dir, eff_sha256, None),
            name=f"reyai-model-dl-{entry.model_id}",
            daemon=True,
        )
        th.start()
        return snapshot

    def start_hf_gguf_download(
        self,
        *,
        repo_id: str,
        filename: str,
        size_bytes: int = 0,
        size_gb: float | None = None,
        expected_sha256: str | None = None,
        disk_free_gb: float | None = None,
        target_drive: str | None = None,
        target_dir: str | None = None,
        disks: list[dict[str, Any]] | None = None,
        run_sync: bool = False,
    ) -> dict[str, Any]:
        """Download any validated Hugging Face GGUF file with multi-disk targeting and Range:206 pause/resume."""
        self.emergency_stop.assert_tool_allowed("models.download", is_mutating=True)
        clean_repo = validate_hf_repo_id(repo_id)
        clean_file = validate_hf_gguf_filename(filename)
        eff_url = build_hf_gguf_download_url(clean_repo, clean_file)
        safe_basename = Path(clean_file).name
        model_stem = Path(safe_basename).stem
        quant = extract_gguf_quantization(safe_basename)

        eff_size_gb = (
            round(float(size_bytes) / (1024.0 ** 3), 2)
            if int(size_bytes or 0) > 0
            else round(max(0.0, float(size_gb or 0.0)), 2)
        )
        eff_sha256 = str(expected_sha256 or "").strip().lower() or None
        if eff_sha256 and not _SHA256_HEX_RE.match(eff_sha256):
            raise ValueError("Geçersiz SHA-256 özeti.")

        has_explicit_target = bool((target_drive and str(target_drive).strip()) or (target_dir and str(target_dir).strip()))
        saved_cfg = self.get_download_target_config()
        has_saved_target = bool(saved_cfg.get("target_drive") or saved_cfg.get("target_dir"))
        if has_explicit_target or has_saved_target:
            resolved_target = self.resolve_download_target(
                target_drive=target_drive,
                target_dir=target_dir,
                disks=disks,
                persist_explicit=False,
            )
            effective_target_dir = Path(resolved_target["target_dir"])
            effective_target_drive = resolved_target.get("target_drive")
            if disk_free_gb is None and resolved_target.get("free_gb") is not None:
                disk_free_gb = float(resolved_target["free_gb"])
        else:
            effective_target_dir = self.downloads_dir
            effective_target_drive = normalize_drive_key(self.downloads_dir)

        local_gguf_candidate = effective_target_dir / safe_basename
        already_installed_key = model_stem if local_gguf_candidate.is_file() else None

        if already_installed_key is None and disk_free_gb is not None and eff_size_gb > 0:
            required_gb = round(eff_size_gb + _MIN_DISK_HEADROOM_GB, 1)
            if float(disk_free_gb) < required_gb:
                drive_hint = f" ({effective_target_drive})" if effective_target_drive else ""
                raise ValueError(
                    f"Yetersiz boş disk alanı{drive_hint}: {safe_basename} için en az {required_gb:.1f} GB boş alan gerekli "
                    f"(mevcut: {float(disk_free_gb):.1f} GB)."
                )

        if has_explicit_target and effective_target_drive:
            self._persist_download_target_config(
                target_drive=effective_target_drive,
                target_dir=str(effective_target_dir),
            )

        eng = self.detect_engine()
        repo_short = clean_repo.split("/", 1)[1]
        entry = ModelCatalogEntry(
            model_id=model_stem,
            display_name=f"{repo_short} ({quant})",
            tier="medium",
            param_size=quant,
            quantization=quant,
            download_size_gb=eff_size_gb,
            min_ram_gb=0.0,
            min_vram_gb=0.0,
            lms_get_spec=clean_repo,
            lms_model_key=model_stem,
            lms_aliases=(model_stem, safe_basename, clean_repo),
            ollama_tag="",
            summary=f"Hugging Face GGUF ({clean_repo})",
            download_url=eff_url,
            sha256=eff_sha256,
        )

        with self._lock:
            if self._job["status"] in {"starting", "downloading", "paused", "activating"}:
                raise ValueError("Devam eden bir model indirme/kurulum işlemi zaten var.")
            self._cancel_event.clear()
            self._pause_event.clear()
            self._worker_paused_event.clear()
            self._resume_event.set()
            self._active_part_path = None
            now = utc_now_iso()
            job_id = f"hf-{int(os.getpid())}-{abs(hash((clean_repo, clean_file, now))) % 100000:05d}"
            self._job = {
                "job_id": job_id,
                "model_id": entry.model_id,
                "repo_id": clean_repo,
                "filename": safe_basename,
                "display_name": entry.display_name,
                "lms_model_key": already_installed_key or entry.model_id,
                "engine": eng["engine"] if eng.get("available") else "http",
                "status": "activating" if already_installed_key else "starting",
                "paused": False,
                "progress_percent": 85.0 if already_installed_key else 2.0,
                "download_percent": 100.0 if already_installed_key else 0.0,
                "downloaded_bytes": 0,
                "total_bytes": int(size_bytes or 0),
                "speed_bps": 0.0,
                "eta_seconds": None,
                "part_file": None,
                "target_drive": effective_target_drive,
                "target_dir": str(effective_target_dir),
                "stage_label": (
                    f"{entry.display_name} zaten indirili — aktif ediliyor..."
                    if already_installed_key
                    else f"{entry.display_name} indirmesi başlatılıyor..."
                ),
                "detail": f"Hugging Face: {clean_repo} · Hedef: {effective_target_dir}" if not already_installed_key else "",
                "started_at": now,
                "updated_at": now,
                "finished_at": None,
                "error": None,
            }
            snapshot = dict(self._job)

        if run_sync:
            self._run_download_worker(
                entry,
                eng,
                already_installed_key,
                download_url=eff_url,
                target_dir=effective_target_dir,
                expected_sha256=eff_sha256,
                dest_filename=safe_basename,
            )
            return self.get_job_status()

        th = threading.Thread(
            target=self._run_download_worker,
            args=(entry, eng, already_installed_key, eff_url, effective_target_dir, eff_sha256, safe_basename),
            name=f"reyai-hf-dl-{model_stem[:24]}",
            daemon=True,
        )
        th.start()
        return snapshot

    @staticmethod
    def _match_installed_key(entry: ModelCatalogEntry, installed_lower: dict[str, str]) -> str | None:
        candidates = (entry.lms_model_key.lower(), *(a.lower() for a in entry.lms_aliases), entry.ollama_tag.lower())
        for c in candidates:
            if c in installed_lower:
                return installed_lower[c]
        for k_low, orig in installed_lower.items():
            if any(c in k_low for c in candidates if len(c) >= 6):
                return orig
        return None

    def _open_http_stream(self, req: urllib.request.Request, timeout: float = 30.0) -> Any:
        if self._http_opener is not None:
            return self._http_opener(req, timeout)
        return urllib.request.urlopen(req, timeout=timeout)

    def _download_http_with_resume(
        self,
        url: str,
        dest_path: Path,
        *,
        stage_prefix: str,
        chunk_size: int = 65536,
        expected_sha256: str | None = None,
    ) -> bool:
        """Download a model file via HTTP with pause/resume (.part preservation + Range: bytes=N- / 206 fallback)."""
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        part_path = dest_path.with_name(dest_path.name + ".part")
        with self._lock:
            self._active_part_path = part_path
            self._job["part_file"] = str(part_path)

        try:
            while not self._cancel_event.is_set():
                # 1. If paused, wait cleanly until resumed or cancelled without deleting .part
                if self._pause_event.is_set():
                    existing_now = part_path.stat().st_size if part_path.is_file() else int(self._job.get("downloaded_bytes") or 0)
                    with self._lock:
                        if self._pause_event.is_set() and not self._cancel_event.is_set():
                            tot_now = int(self._job.get("total_bytes") or 0)
                            pct_now = round((existing_now / tot_now) * 100.0, 1) if tot_now > 0 else float(self._job.get("download_percent") or 0.0)
                            self._job["status"] = "paused"
                            self._job["paused"] = True
                            self._job["downloaded_bytes"] = existing_now
                            self._job["speed_bps"] = 0.0
                            self._job["eta_seconds"] = None
                            self._job["stage_label"] = f"{stage_prefix} (%{pct_now:.1f}) (Duraklatıldı)"
                            self._job["detail"] = (
                                _format_speed_eta(existing_now, tot_now, 0.0, None) + " · Duraklatıldı"
                                if existing_now > 0
                                else "Duraklatıldı"
                            )
                            self._job["updated_at"] = utc_now_iso()
                            self._worker_paused_event.set()
                    while self._pause_event.is_set() and not self._cancel_event.is_set():
                        self._resume_event.wait(timeout=0.05)
                    self._worker_paused_event.clear()
                    if self._cancel_event.is_set():
                        self._cleanup_part_file(part_path)
                        return False
                    self._update_download_progress(
                        status="downloading",
                        paused=False,
                        stage_label=f"{stage_prefix} (Devam ediliyor...)",
                    )

                existing_size = part_path.stat().st_size if part_path.is_file() else 0
                headers: dict[str, str] = {"User-Agent": "REYAI-ModelDownloader/1.0"}
                if existing_size > 0:
                    headers["Range"] = f"bytes={existing_size}-"

                req = urllib.request.Request(url, headers=headers, method="GET")
                paused_mid_stream = False
                with self._open_http_stream(req, 30.0) as resp:
                    status_code = int(getattr(resp, "status", None) or getattr(resp, "code", 200))
                    resp_headers = getattr(resp, "headers", None) or {}
                    raw_cl = resp_headers.get("Content-Length")
                    content_len = int(raw_cl) if raw_cl and str(raw_cl).strip().isdigit() else 0
                    cr_total = _parse_content_range_total(resp_headers.get("Content-Range"))

                    if existing_size > 0 and status_code == 206:
                        file_mode = "ab"
                        downloaded = existing_size
                        total_bytes = cr_total or (existing_size + content_len if content_len > 0 else 0)
                    else:
                        # Server does not support 206 Partial Content (or starting fresh): restart from byte 0
                        file_mode = "wb"
                        downloaded = 0
                        total_bytes = content_len

                    session_start_bytes = downloaded
                    session_started = time.monotonic()
                    with part_path.open(file_mode) as fh:
                        while True:
                            if self._cancel_event.is_set():
                                break
                            if self._pause_event.is_set():
                                paused_mid_stream = True
                                break
                            chunk = resp.read(chunk_size)
                            if not chunk:
                                break
                            fh.write(chunk)
                            fh.flush()
                            downloaded += len(chunk)
                            elapsed = max(0.001, time.monotonic() - session_started)
                            speed_bps = max(0.0, (downloaded - session_start_bytes) / elapsed)
                            eta_sec = (
                                max(0.0, (total_bytes - downloaded) / speed_bps)
                                if total_bytes > 0 and speed_bps > 0 and downloaded <= total_bytes
                                else None
                            )
                            pct = round(min(100.0, (downloaded / total_bytes) * 100.0), 1) if total_bytes > 0 else 0.0
                            overall = round(5.0 + pct * 0.83, 1)
                            self._update_download_progress(
                                status="downloading",
                                paused=False,
                                downloaded_bytes=downloaded,
                                total_bytes=total_bytes,
                                download_percent=pct,
                                progress_percent=min(88.0, overall),
                                speed_bps=round(speed_bps, 1),
                                eta_seconds=round(eta_sec, 1) if eta_sec is not None else None,
                                stage_label=f"{stage_prefix} (%{pct:.1f})",
                                detail=_format_speed_eta(downloaded, total_bytes, speed_bps, eta_sec),
                            )
                            if self._pause_event.is_set():
                                paused_mid_stream = True
                                break

                if self._cancel_event.is_set():
                    self._cleanup_part_file(part_path)
                    return False
                if paused_mid_stream or self._pause_event.is_set():
                    # Preserve .part file and loop back to wait until resumed or cancelled
                    continue

                # Optional SHA-256 integrity check before promoting .part -> final destination
                if expected_sha256:
                    self._update_job(
                        stage_label=f"{stage_prefix} (SHA-256 doğrulanıyor...)",
                        progress_percent=89.0,
                    )
                    if not verify_file_sha256(part_path, expected_sha256):
                        self._cleanup_part_file(part_path)
                        raise ValueError(
                            f"SHA-256 bütünlük doğrulaması başarısız ({dest_path.name}); bozuk dosya silindi."
                        )

                # Completed cleanly: promote .part -> final destination
                part_path.replace(dest_path)
                with self._lock:
                    self._active_part_path = None
                    self._job["part_file"] = None
                return True

            self._cleanup_part_file(part_path)
            return False
        except Exception:
            if self._cancel_event.is_set():
                self._cleanup_part_file(part_path)
                return False
            raise

    def _stream_cli_progress(self, cmd: list[str], *, stage_prefix: str) -> tuple[int, str]:
        proc = self._popen_factory(cmd)
        with self._lock:
            self._current_proc = proc
        last_line = ""
        buf = bytearray()
        try:
            stdout = getattr(proc, "stdout", None)
            if stdout is not None:
                while True:
                    if self._cancel_event.is_set():
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                        return -1, "İptal edildi"
                    if self._pause_event.is_set():
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                        return -2, "Duraklatıldı"
                    ch = stdout.read(1)
                    if not ch:
                        break
                    if ch in (b"\r", b"\n"):
                        if buf:
                            line = _ANSI_ESCAPE_RE.sub("", buf.decode("utf-8", errors="replace")).strip()
                            buf.clear()
                            if line:
                                last_line = redact_secrets(line)[:180]
                                pct = _parse_progress_percent(line)
                                if pct is not None:
                                    overall = round(5.0 + pct * 0.83, 1)
                                    self._update_download_progress(
                                        status="downloading",
                                        paused=False,
                                        download_percent=pct,
                                        progress_percent=min(88.0, overall),
                                        stage_label=f"{stage_prefix} (%{pct:.1f})",
                                        detail=last_line,
                                    )
                                else:
                                    self._update_download_progress(detail=last_line)
                    else:
                        buf.extend(ch)
                if buf:
                    line = _ANSI_ESCAPE_RE.sub("", buf.decode("utf-8", errors="replace")).strip()
                    if line:
                        last_line = redact_secrets(line)[:180]
            if self._pause_event.is_set():
                return -2, "Duraklatıldı"
            rc = int(proc.wait())
            return rc, last_line
        finally:
            with self._lock:
                if self._current_proc is proc:
                    self._current_proc = None

    def _run_download_worker(
        self,
        entry: ModelCatalogEntry,
        eng: dict[str, Any],
        already_installed_key: str | None,
        download_url: str | None = None,
        target_dir: Path | None = None,
        expected_sha256: str | None = None,
        dest_filename: str | None = None,
    ) -> None:
        cli = str(eng.get("cli_path") or "")
        engine_name = str(eng.get("engine") or "http")
        effective_dir = Path(target_dir) if target_dir is not None else self.downloads_dir
        eff_filename = Path(dest_filename).name if dest_filename else f"{entry.model_id}.gguf"
        dest_gguf = effective_dir / eff_filename
        try:
            resolved_key = already_installed_key
            if resolved_key is None:
                self._update_download_progress(
                    status="downloading",
                    paused=False,
                    progress_percent=5.0,
                    download_percent=0.0,
                    stage_label=f"{entry.display_name} indiriliyor...",
                )
                if download_url:
                    ok_dl = self._download_http_with_resume(
                        download_url,
                        dest_gguf,
                        stage_prefix=f"{entry.display_name} indiriliyor",
                        expected_sha256=expected_sha256,
                    )
                    if self._cancel_event.is_set() or not ok_dl:
                        return
                    resolved_key = entry.model_id if engine_name == "llama_server" else entry.lms_model_key
                else:
                    if engine_name == "lmstudio":
                        cmd = [cli, "get", entry.lms_get_spec, "--gguf", "-y"]
                    else:
                        cmd = [cli, "pull", entry.ollama_tag]

                    while True:
                        rc, last_line = self._stream_cli_progress(cmd, stage_prefix=f"{entry.display_name} indiriliyor")
                        if self._cancel_event.is_set():
                            return
                        if rc == -2 or self._pause_event.is_set():
                            with self._lock:
                                if self._pause_event.is_set() and not self._cancel_event.is_set():
                                    pct_cur = float(self._job.get("download_percent") or 0.0)
                                    self._job["status"] = "paused"
                                    self._job["paused"] = True
                                    self._job["speed_bps"] = 0.0
                                    self._job["eta_seconds"] = None
                                    self._job["stage_label"] = f"{entry.display_name} indiriliyor (%{pct_cur:.1f}) (Duraklatıldı)"
                                    self._job["updated_at"] = utc_now_iso()
                                    self._worker_paused_event.set()
                            while self._pause_event.is_set() and not self._cancel_event.is_set():
                                self._resume_event.wait(timeout=0.05)
                            self._worker_paused_event.clear()
                            if self._cancel_event.is_set():
                                return
                            self._update_download_progress(
                                status="downloading",
                                paused=False,
                                stage_label=f"{entry.display_name} indirmeye devam ediliyor...",
                            )
                            continue
                        if rc != 0:
                            raise RuntimeError(
                                f"Model indirme komutu hata ile sonlandı (kod={rc})"
                                + (f": {last_line}" if last_line else ".")
                            )
                        break

                    # Refresh installed list to obtain exact modelKey assigned by LM Studio
                    inv = self.list_installed_and_active()
                    installed_lower = {k.lower(): k for k in inv["installed_keys"]}
                    resolved_key = self._match_installed_key(entry, installed_lower) or (
                        entry.lms_model_key if engine_name == "lmstudio" else entry.ollama_tag
                    )

            if self._cancel_event.is_set():
                return

            if "mmproj" in eff_filename.lower():
                self._update_job(
                    status="completed",
                    paused=False,
                    download_percent=100.0,
                    progress_percent=100.0,
                    speed_bps=0.0,
                    eta_seconds=None,
                    lms_model_key=eff_filename,
                    stage_label=f"{eff_filename} (Vision mmproj) indirildi!",
                    detail="Görsel projektör kaydedildi; aynı klasördeki Vision modelini başlattığınızda otomatik bağlanır.",
                    finished_at=utc_now_iso(),
                    error=None,
                )
                return

            self._update_job(
                status="activating",
                paused=False,
                download_percent=100.0,
                progress_percent=92.0,
                speed_bps=0.0,
                eta_seconds=None,
                lms_model_key=resolved_key,
                stage_label=f"{entry.display_name} yükleniyor ve aktif ediliyor...",
            )

            if self._llama_runtime is not None and self._llama_runtime.is_binary_available() and dest_gguf.is_file():
                self._llama_runtime.start_model(dest_gguf, alias=entry.model_id)
                resolved_key = entry.model_id
            elif engine_name == "lmstudio" and cli and not download_url:
                # Keep single-model VRAM discipline cleanly before loading the new model
                try:
                    self._cmd_runner([cli, "unload", "--all"], 15.0)
                except Exception:
                    pass
                rc_load, out_load, err_load = self._cmd_runner([cli, "load", resolved_key, "--auto", "-y"], 90.0)
                if rc_load != 0:
                    err_txt = redact_secrets((err_load or out_load or "").strip())[:180]
                    raise RuntimeError(
                        f"Model indirildi ancak LM Studio'da yüklenemedi (kod={rc_load})"
                        + (f": {err_txt}" if err_txt else ".")
                    )

            self._persist_active_model(resolved_key, model_id=entry.model_id)
            if self._on_model_activated is not None:
                self._on_model_activated(resolved_key)

            self._update_job(
                status="completed",
                paused=False,
                download_percent=100.0,
                progress_percent=100.0,
                speed_bps=0.0,
                eta_seconds=None,
                lms_model_key=resolved_key,
                stage_label=f"{entry.display_name} indirildi ve otomatik olarak aktif edildi!",
                detail=f"Aktif model anahtarı: {resolved_key}",
                finished_at=utc_now_iso(),
                error=None,
            )
        except Exception as exc:
            if self._cancel_event.is_set():
                return
            err_msg = redact_secrets(str(exc))[:300]
            self._update_job(
                status="failed",
                paused=False,
                speed_bps=0.0,
                eta_seconds=None,
                stage_label="İndirme / kurulum tamamlanamadı.",
                error=err_msg,
                finished_at=utc_now_iso(),
            )

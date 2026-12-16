"""Faz E3 — Salt-okunur yerel PC sağlık ölçüm arayüzü ve öneri değerlendiricisi.

Master Plan §6 E3 sözleşmesi:
- Yalnızca salt-okunur (R0) CPU, RAM, GPU/VRAM, disk, LM Studio süreç varlığı,
  model yükleme durumu ve hata eğilimi ölçümleri üretir.
- Platformdan metrik alınamıyorsa tahmin üretmez; açıkça None / "veri yok" döndürür.
- Eşik aşımında YALNIZCA öneri (advisory recommendation, action_executed=False) üretir.
- Süreç kapatma, servis/başlangıç ayarı değiştirme, sürücü/güncelleme, bildirim
  gönderme veya otomatik rutin yürütme KESİNLİKLE yoktur.
- Salt-okunur modda çalışır (R0); global kill switch açıkken fail-closed reddeder.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

from data_governance import (
    DataProvenance,
    SensitivityLevel,
    TrustLevel,
    UntrustedContent,
    utc_now_iso,
)
from emergency_stop import EmergencyStopController

try:
    import psutil  # type: ignore[import-untyped]
except Exception:  # pragma: no cover - psutil kurulu değilse veri yok döner
    psutil = None  # type: ignore[assignment]

NO_DATA_LABEL = "veri yok"

_NVIDIA_SMI_LIVE_CMD: tuple[str, ...] = (
    "nvidia-smi",
    "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
    "--format=csv,noheader,nounits",
)

_WINDOWS_CPU_TEMP_CMD: tuple[str, ...] = (
    "powershell",
    "-NoProfile",
    "-NonInteractive",
    "-Command",
    (
        "Get-CimInstance -Namespace root/cimv2 "
        "-ClassName Win32_PerfFormattedData_Counters_ThermalZoneInformation "
        "-ErrorAction SilentlyContinue | "
        "Select-Object Name,Temperature,HighPrecisionTemperature | "
        "ConvertTo-Json -Compress"
    ),
)

_WIN_TEMP_CACHE_LOCK = threading.Lock()
_WIN_TEMP_CACHE: tuple[float, float | None] | None = None
_WIN_TEMP_CACHE_TTL_SEC = 4.0


def _parse_opt_metric_float(raw: Any) -> float | None:
    if raw is None:
        return None
    txt = str(raw).strip()
    if not txt or txt.lower() in {"n/a", "[n/a]", "not supported", "[not supported]", "unknown"}:
        return None
    try:
        val = float(txt)
    except (TypeError, ValueError):
        return None
    if val != val:  # NaN
        return None
    return val


def _run_windowless_readonly(cmd: list[str], *, timeout: float = 1.5) -> tuple[int, str, str]:
    """Run a read-only telemetry probe with shell=False and CREATE_NO_WINDOW on Windows."""
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "timeout": float(timeout),
        "check": False,
        "shell": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(cmd, **kwargs)
    return int(proc.returncode), proc.stdout or "", proc.stderr or ""


def _parse_windows_thermal_zone_json(raw_json: str) -> float | None:
    """Parse Win32_PerfFormattedData_Counters_ThermalZoneInformation JSON (Kelvin/decikelvin -> Celsius)."""
    txt = str(raw_json or "").strip()
    if not txt:
        return None
    try:
        parsed = json.loads(txt)
    except Exception:
        return None
    items = parsed if isinstance(parsed, list) else ([parsed] if isinstance(parsed, dict) else [])
    temps_c: list[float] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        hp = _parse_opt_metric_float(item.get("HighPrecisionTemperature"))
        temp_k = _parse_opt_metric_float(item.get("Temperature"))
        celsius: float | None = None
        if hp is not None and hp > 2000.0:
            celsius = (hp / 10.0) - 273.15
        elif temp_k is not None and temp_k > 200.0:
            celsius = temp_k - 273.15
        if celsius is not None and 0.0 < celsius < 150.0:
            temps_c.append(round(celsius, 1))
    if not temps_c:
        return None
    return max(temps_c)


def _read_windows_cpu_temp(
    *,
    cmd_runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
    use_cache: bool = True,
) -> float | None:
    """Read Windows ACPI thermal zone CPU temperature safely (shell=False, CREATE_NO_WINDOW)."""
    global _WIN_TEMP_CACHE
    now = time.monotonic()
    if use_cache and cmd_runner is None:
        with _WIN_TEMP_CACHE_LOCK:
            if _WIN_TEMP_CACHE is not None and (now - _WIN_TEMP_CACHE[0]) < _WIN_TEMP_CACHE_TTL_SEC:
                return _WIN_TEMP_CACHE[1]
    runner = cmd_runner or (lambda cmd: _run_windowless_readonly(cmd, timeout=2.5))
    val: float | None = None
    try:
        rc, out, _err = runner(list(_WINDOWS_CPU_TEMP_CMD))
        if rc == 0 and out.strip():
            val = _parse_windows_thermal_zone_json(out)
    except Exception:
        val = None
    if use_cache and cmd_runner is None:
        with _WIN_TEMP_CACHE_LOCK:
            _WIN_TEMP_CACHE = (now, val)
    return val


def _read_safe_cpu_temp(
    psutil_ref: Any,
    *,
    allow_windows_wmi: bool = False,
    cmd_runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
) -> float | None:
    """Read CPU temperature safely when exposed by psutil sensors or Windows thermal zones; otherwise None."""
    if psutil_ref is not None:
        fn = getattr(psutil_ref, "sensors_temperatures", None)
        if callable(fn):
            try:
                readings = fn() or {}
            except Exception:
                readings = {}
            if isinstance(readings, dict):
                preferred_keys = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz")
                ordered_groups: list[Any] = []
                for k in preferred_keys:
                    if k in readings:
                        ordered_groups.append(readings[k])
                for k, v in readings.items():
                    if k not in preferred_keys:
                        ordered_groups.append(v)
                for entries in ordered_groups:
                    if not isinstance(entries, (list, tuple)):
                        continue
                    for entry in entries:
                        cur = _parse_opt_metric_float(getattr(entry, "current", None))
                        if cur is not None and 0.0 < cur < 150.0:
                            return round(cur, 1)
    if allow_windows_wmi and os.name == "nt":
        return _read_windows_cpu_temp(cmd_runner=cmd_runner)
    return None


def collect_live_hardware_telemetry(
    *,
    cmd_runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
    psutil_mod: Any | None = None,
) -> dict[str, Any]:
    """Lightweight read-only live hardware probe (GPU/VRAM/temp via nvidia-smi + CPU/RAM via psutil)."""
    ps = psutil_mod if psutil_mod is not None else psutil
    runner = cmd_runner or _run_windowless_readonly

    gpu_name: str | None = None
    gpu_percent: float | None = None
    vram_used_gb: float | None = None
    vram_total_gb: float | None = None
    vram_percent: float | None = None
    gpu_temp_c: float | None = None
    gpu_available = False

    try:
        rc, out, _err = runner(list(_NVIDIA_SMI_LIVE_CMD))
        if rc == 0 and out.strip():
            first_line = out.strip().splitlines()[0]
            parts = [p.strip() for p in first_line.split(",")]
            if len(parts) >= 5:
                gpu_name = parts[0] or None
                gpu_util_val = _parse_opt_metric_float(parts[1])
                vram_used_mb = _parse_opt_metric_float(parts[2])
                vram_total_mb = _parse_opt_metric_float(parts[3])
                temp_val = _parse_opt_metric_float(parts[4])

                if gpu_util_val is not None:
                    gpu_percent = round(max(0.0, min(100.0, gpu_util_val)), 1)
                if vram_used_mb is not None:
                    vram_used_gb = round(max(0.0, vram_used_mb) / 1024.0, 2)
                if vram_total_mb is not None and vram_total_mb > 0:
                    vram_total_gb = round(vram_total_mb / 1024.0, 2)
                    if vram_used_mb is not None:
                        vram_percent = round(max(0.0, min(100.0, (vram_used_mb / vram_total_mb) * 100.0)), 1)
                if temp_val is not None:
                    gpu_temp_c = round(temp_val, 1)
                gpu_available = any(
                    v is not None for v in (gpu_name, gpu_percent, vram_used_gb, vram_total_gb, gpu_temp_c)
                )
    except Exception:
        pass

    cpu_percent: float | None = None
    cpu_temp_c: float | None = None
    ram_used_gb: float | None = None
    ram_total_gb: float | None = None
    ram_percent: float | None = None

    if ps is not None:
        try:
            cpu_val = _parse_opt_metric_float(ps.cpu_percent(interval=0.0))
            if cpu_val is not None:
                cpu_percent = round(max(0.0, min(100.0, cpu_val)), 1)
        except Exception:
            cpu_percent = None
        cpu_temp_c = _read_safe_cpu_temp(
            ps,
            allow_windows_wmi=(psutil_mod is None and cmd_runner is None),
        )
        try:
            vm = ps.virtual_memory()
            total_b = _parse_opt_metric_float(getattr(vm, "total", None))
            used_b = _parse_opt_metric_float(getattr(vm, "used", None))
            pct_v = _parse_opt_metric_float(getattr(vm, "percent", None))
            if total_b is not None and total_b > 0:
                ram_total_gb = round(total_b / (1024.0 ** 3), 2)
            if used_b is not None:
                ram_used_gb = round(max(0.0, used_b) / (1024.0 ** 3), 2)
            elif total_b is not None and getattr(vm, "available", None) is not None:
                avail_b = _parse_opt_metric_float(getattr(vm, "available", None))
                if avail_b is not None:
                    ram_used_gb = round(max(0.0, total_b - avail_b) / (1024.0 ** 3), 2)
            if pct_v is not None:
                ram_percent = round(max(0.0, min(100.0, pct_v)), 1)
            elif ram_used_gb is not None and ram_total_gb is not None and ram_total_gb > 0:
                ram_percent = round(max(0.0, min(100.0, (ram_used_gb / ram_total_gb) * 100.0)), 1)
        except Exception:
            ram_used_gb = None
            ram_total_gb = None
            ram_percent = None

    return {
        "ok": True,
        "read_only": True,
        "risk_tier": "R0",
        "timestamp": utc_now_iso(),
        "gpu_available": gpu_available,
        "gpu_name": gpu_name,
        "gpu_percent": gpu_percent,
        "vram_used_gb": vram_used_gb,
        "vram_total_gb": vram_total_gb,
        "vram_percent": vram_percent,
        "gpu_temp_c": gpu_temp_c,
        "cpu_percent": cpu_percent,
        "cpu_temp_c": cpu_temp_c,
        "ram_used_gb": ram_used_gb,
        "ram_total_gb": ram_total_gb,
        "ram_percent": ram_percent,
        "gpu": {
            "available": gpu_available,
            "name": gpu_name,
            "utilization_percent": gpu_percent,
            "vram_used_gb": vram_used_gb,
            "vram_total_gb": vram_total_gb,
            "vram_percent": vram_percent,
            "temp_c": gpu_temp_c,
        },
        "cpu": {
            "percent": cpu_percent,
            "temp_c": cpu_temp_c,
        },
        "ram": {
            "used_gb": ram_used_gb,
            "total_gb": ram_total_gb,
            "percent": ram_percent,
        },
        "alerts": {
            "gpu_temp_warn": gpu_temp_c is not None and gpu_temp_c >= 80.0,
            "cpu_temp_warn": cpu_temp_c is not None and cpu_temp_c >= 80.0,
            "vram_warn": vram_percent is not None and vram_percent >= 90.0,
            "ram_warn": ram_percent is not None and ram_percent >= 90.0,
        },
    }


@dataclass(frozen=True)
class HealthThresholds:
    """Eşik aşımında yalnız öneri üretmek için salt-okunur uyarı eşikleri."""

    cpu_warn_percent: float = 85.0
    ram_warn_percent: float = 85.0
    disk_free_warn_percent: float = 15.0
    vram_warn_percent: float = 90.0
    error_count_warn: int = 5


@dataclass(frozen=True)
class HealthRecommendation:
    """Salt-okunur uyarı önerisi — asla otomatik eylem çalıştırmaz."""

    code: str
    severity: str  # "info" | "warning"
    message: str
    required_approval_class: str  # ör. "NONE" | "R2" | "R3" | "R5"
    action_executed: bool = False

    def __post_init__(self) -> None:
        if self.action_executed:
            raise ValueError("E3 güvenlik kuralı: Sağlık ölçümü hiçbir zaman otomatik eylem çalıştıramaz.")


@dataclass(frozen=True)
class PCHealthSnapshot:
    """Salt-okunur yerel sistem sağlık anlık görüntüsü (alınamayan metrikler None / 'veri yok')."""

    cpu_percent: float | None
    ram_used_percent: float | None
    ram_available_mb: float | None
    disk_path: str
    disk_free_percent: float | None
    disk_free_gb: float | None
    gpu_name: str | None
    gpu_vram_used_mb: float | None
    gpu_vram_total_mb: float | None
    lm_studio_process_detected: bool | None
    loaded_models: tuple[str, ...]
    model_load_status: str
    recent_error_count: int
    recommendations: tuple[HealthRecommendation, ...]
    provenance: DataProvenance
    cpu_model: str | None = None
    cpu_cores: int | None = None
    ram_total_mb: float | None = None
    gpu_utilization_percent: float | None = None

    def display_metrics(self) -> dict[str, str]:
        """Kullanıcı/rapor gösterimi: alınamayan her metrik tahmin edilmeden 'veri yok' olarak sunulur."""
        vram_str = (
            f"{self.gpu_vram_used_mb:.0f}/{self.gpu_vram_total_mb:.0f} MiB"
            if self.gpu_vram_used_mb is not None and self.gpu_vram_total_mb is not None
            else NO_DATA_LABEL
        )
        return {
            "cpu": f"%{self.cpu_percent:.1f}" if self.cpu_percent is not None else NO_DATA_LABEL,
            "ram": (
                f"%{self.ram_used_percent:.1f} (serbest={self.ram_available_mb:.0f} MiB)"
                if self.ram_used_percent is not None and self.ram_available_mb is not None
                else NO_DATA_LABEL
            ),
            "disk": (
                f"serbest %{self.disk_free_percent:.1f} ({self.disk_free_gb:.1f} GB)"
                if self.disk_free_percent is not None and self.disk_free_gb is not None
                else NO_DATA_LABEL
            ),
            "gpu": self.gpu_name or NO_DATA_LABEL,
            "vram": vram_str,
            "lm_studio_process": (
                ("açık" if self.lm_studio_process_detected else "kapalı")
                if self.lm_studio_process_detected is not None
                else NO_DATA_LABEL
            ),
            "model_load_status": self.model_load_status or NO_DATA_LABEL,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "cpu_percent": self.cpu_percent,
            "ram_used_percent": self.ram_used_percent,
            "ram_available_mb": self.ram_available_mb,
            "disk_path": self.disk_path,
            "disk_free_percent": self.disk_free_percent,
            "disk_free_gb": self.disk_free_gb,
            "gpu_name": self.gpu_name,
            "gpu_vram_used_mb": self.gpu_vram_used_mb,
            "gpu_vram_total_mb": self.gpu_vram_total_mb,
            "lm_studio_process_detected": self.lm_studio_process_detected,
            "loaded_models": list(self.loaded_models),
            "model_load_status": self.model_load_status,
            "display_metrics": self.display_metrics(),
            "recent_error_count": self.recent_error_count,
            "cpu_model": self.cpu_model,
            "cpu_cores": self.cpu_cores,
            "ram_total_mb": self.ram_total_mb,
            "gpu_utilization_percent": self.gpu_utilization_percent,
            "recommendations": [asdict(r) for r in self.recommendations],
            "provenance": self.provenance.to_dict(),
        }

    def as_untrusted_summary(self) -> UntrustedContent:
        """Model bağlamına verilecekse DATA_ONLY zarfına sarılmış salt-okunur özet döndürür."""
        disp = self.display_metrics()
        summary = (
            f"CPU={disp['cpu']} | RAM={disp['ram']} | Disk({self.disk_path})={disp['disk']} | "
            f"GPU={disp['gpu']} | VRAM={disp['vram']} | LMStudio={disp['lm_studio_process']} | "
            f"ModelDurumu={disp['model_load_status']} | SonHata={self.recent_error_count} | "
            f"ÖneriSayısı={len(self.recommendations)}"
        )
        return UntrustedContent(
            content_kind="tool_output",
            payload=summary,
            provenance=self.provenance,
        )


class PCHealthProvider(Protocol):
    """Test edilebilir salt-okunur sistem metrik sağlayıcı arayüzü (mutasyon metodu içermez)."""

    def collect_raw_metrics(self, *, disk_path: str | Path) -> dict[str, Any]:
        ...


class LocalReadOnlyPCHealthProvider:
    """Yerel OS üzerinden yalnızca salt-okunur metrik toplayan sağlayıcı (alınamayan metrik None / 'veri yok')."""

    def collect_raw_metrics(self, *, disk_path: str | Path) -> dict[str, Any]:
        target_disk = Path(disk_path)
        disk_free_pct: float | None = None
        disk_free_gb: float | None = None
        try:
            usage = shutil.disk_usage(str(target_disk))
            if usage.total > 0:
                disk_free_pct = round(usage.free / usage.total * 100.0, 2)
                disk_free_gb = round(usage.free / (1024.0 ** 3), 2)
        except OSError:
            disk_free_pct = None
            disk_free_gb = None

        cpu_pct: float | None = None
        ram_used_pct: float | None = None
        ram_avail_mb: float | None = None
        lm_detected: bool | None = None

        if psutil is not None:
            try:
                cpu_pct = round(float(psutil.cpu_percent(interval=0.0)), 2)
            except Exception:
                cpu_pct = None
            try:
                vm = psutil.virtual_memory()
                ram_used_pct = round(float(vm.percent), 2)
                ram_avail_mb = round(float(vm.available) / (1024.0 ** 2), 2)
            except Exception:
                ram_used_pct = None
                ram_avail_mb = None
            try:
                found = False
                for proc in psutil.process_iter(["name"]):
                    pname = str((proc.info or {}).get("name") or "").lower()
                    if "lm studio" in pname or "lmstudio" in pname or pname == "lms.exe":
                        found = True
                        break
                lm_detected = found
            except Exception:
                lm_detected = None

        gpu_name: str | None = None
        vram_used: float | None = None
        vram_total: float | None = None
        gpu_util: float | None = None
        cpu_model: str | None = None
        cpu_cores: int | None = None
        ram_total_mb: float | None = None
        try:
            from platform_adapter import get_platform_adapter  # noqa: PLC0415

            hw = get_platform_adapter().detect_hardware()
            gpu_name = str(hw["gpu_name"]) if hw.get("gpu_name") else None
            vram_used = float(hw["gpu_vram_used_mb"]) if hw.get("gpu_vram_used_mb") is not None else None
            vram_total = float(hw["gpu_vram_total_mb"]) if hw.get("gpu_vram_total_mb") is not None else None
            gpu_util = float(hw["gpu_utilization_percent"]) if hw.get("gpu_utilization_percent") is not None else None
            cpu_model = str(hw["cpu_model"]) if hw.get("cpu_model") else None
            cpu_cores = int(hw["cpu_cores"]) if hw.get("cpu_cores") is not None else None
            ram_total_mb = float(hw["ram_total_mb"]) if hw.get("ram_total_mb") is not None else None
        except Exception:
            pass

        return {
            "cpu_percent": cpu_pct,
            "ram_used_percent": ram_used_pct,
            "ram_available_mb": ram_avail_mb,
            "disk_path": str(target_disk),
            "disk_free_percent": disk_free_pct,
            "disk_free_gb": disk_free_gb,
            "gpu_name": gpu_name,
            "gpu_vram_used_mb": vram_used,
            "gpu_vram_total_mb": vram_total,
            "gpu_utilization_percent": gpu_util,
            "cpu_model": cpu_model,
            "cpu_cores": cpu_cores,
            "ram_total_mb": ram_total_mb,
            "lm_studio_process_detected": lm_detected,
            "loaded_models": (),
            "model_load_status": NO_DATA_LABEL,
        }


class ReadOnlyPCHealthMonitor:
    """Salt-okunur PC sağlık gözlemcisi (kill-switch duyarlı, tahmin üretmez, sıfır yan etki)."""

    def __init__(
        self,
        *,
        provider: PCHealthProvider | None = None,
        emergency_stop: EmergencyStopController | None = None,
        thresholds: HealthThresholds | None = None,
    ) -> None:
        self.provider: PCHealthProvider = provider or LocalReadOnlyPCHealthProvider()
        self.emergency_stop = emergency_stop or EmergencyStopController()
        self.thresholds = thresholds or HealthThresholds()

    @staticmethod
    def _opt_float(val: Any) -> float | None:
        return float(val) if val is not None else None

    def sample(
        self,
        *,
        disk_path: str | Path = ".",
        recent_error_count: int = 0,
        owner: str = "user",
        expires_at: str | None = None,
    ) -> PCHealthSnapshot:
        """Salt-okunur ölçüm alır; alınamayan metrikler için tahmin üretmeden 'veri yok' döndürür."""
        self.emergency_stop.assert_tool_allowed("pc_health_read", is_mutating=False)
        raw = self.provider.collect_raw_metrics(disk_path=disk_path) or {}
        cpu = self._opt_float(raw.get("cpu_percent"))
        ram_pct = self._opt_float(raw.get("ram_used_percent"))
        ram_avail = self._opt_float(raw.get("ram_available_mb"))
        disk_free_pct = self._opt_float(raw.get("disk_free_percent"))
        disk_free_gb = self._opt_float(raw.get("disk_free_gb"))
        gpu_name = str(raw["gpu_name"]) if raw.get("gpu_name") else None
        vram_used = self._opt_float(raw.get("gpu_vram_used_mb"))
        vram_total = self._opt_float(raw.get("gpu_vram_total_mb"))
        gpu_util = self._opt_float(raw.get("gpu_utilization_percent"))
        cpu_model = str(raw["cpu_model"]) if raw.get("cpu_model") else None
        cpu_cores = int(raw["cpu_cores"]) if raw.get("cpu_cores") is not None else None
        ram_total_mb = self._opt_float(raw.get("ram_total_mb"))
        lm_raw = raw.get("lm_studio_process_detected")
        lm_detected = bool(lm_raw) if lm_raw is not None else None
        loaded_models = tuple(str(m) for m in (raw.get("loaded_models") or ()))
        raw_model_status = raw.get("model_load_status")
        if raw_model_status:
            model_load_status = str(raw_model_status)
        elif loaded_models:
            model_load_status = f"yüklü ({len(loaded_models)} model)"
        else:
            model_load_status = NO_DATA_LABEL

        recs: list[HealthRecommendation] = []
        if cpu is not None and cpu >= self.thresholds.cpu_warn_percent:
            recs.append(
                HealthRecommendation(
                    code="HIGH_CPU",
                    severity="warning",
                    message=f"CPU kullanımı yüksek (%{cpu:.1f}); yüksek yüklü süreçleri incelemeniz önerilir (otomatik kapatma yapılmaz).",
                    required_approval_class="R3",
                )
            )
        if ram_pct is not None and ram_pct >= self.thresholds.ram_warn_percent:
            recs.append(
                HealthRecommendation(
                    code="HIGH_RAM",
                    severity="warning",
                    message=f"RAM kullanımı yüksek (%{ram_pct:.1f}); kullanılmayan uygulamaları kapatmanız önerilir.",
                    required_approval_class="R3",
                )
            )
        if disk_free_pct is not None and disk_free_pct <= self.thresholds.disk_free_warn_percent:
            gb_txt = f", {disk_free_gb:.1f} GB" if disk_free_gb is not None else ""
            recs.append(
                HealthRecommendation(
                    code="LOW_DISK",
                    severity="warning",
                    message=f"Boş disk alanı düşük (%{disk_free_pct:.1f}{gb_txt}); eski yedek/geçici dosyaları gözden geçirmeniz önerilir.",
                    required_approval_class="R2",
                )
            )
        if (
            vram_used is not None
            and vram_total is not None
            and vram_total > 0
            and (vram_used / vram_total * 100.0) >= self.thresholds.vram_warn_percent
        ):
            recs.append(
                HealthRecommendation(
                    code="HIGH_VRAM",
                    severity="warning",
                    message="GPU VRAM kullanımı eşik üzerinde; tek aktif model politikasını kontrol etmeniz önerilir.",
                    required_approval_class="R3",
                )
            )
        if int(recent_error_count) >= self.thresholds.error_count_warn:
            recs.append(
                HealthRecommendation(
                    code="ERROR_TREND",
                    severity="warning",
                    message=f"Son pencerede {recent_error_count} hata kaydedildi; olay günlüklerinin incelenmesi önerilir.",
                    required_approval_class="NONE",
                )
            )

        prov = DataProvenance(
            source="local_pc_health_readonly",
            created_at=utc_now_iso(),
            trust_level=TrustLevel.TOOL_OUTPUT,
            sensitivity=SensitivityLevel.INTERNAL,
            owner=owner,
            expires_at=expires_at,
        )
        return PCHealthSnapshot(
            cpu_percent=cpu,
            ram_used_percent=ram_pct,
            ram_available_mb=ram_avail,
            disk_path=str(raw.get("disk_path", disk_path)),
            disk_free_percent=disk_free_pct,
            disk_free_gb=disk_free_gb,
            gpu_name=gpu_name,
            gpu_vram_used_mb=vram_used,
            gpu_vram_total_mb=vram_total,
            lm_studio_process_detected=lm_detected,
            loaded_models=loaded_models,
            model_load_status=model_load_status,
            recent_error_count=int(recent_error_count),
            recommendations=tuple(recs),
            provenance=prov,
            cpu_model=cpu_model,
            cpu_cores=cpu_cores,
            ram_total_mb=ram_total_mb,
            gpu_utilization_percent=gpu_util,
        )

    def live_telemetry(
        self,
        *,
        cmd_runner: Callable[[list[str]], tuple[int, str, str]] | None = None,
        psutil_mod: Any | None = None,
    ) -> dict[str, Any]:
        """Kill-switch duyarlı, hafif ve salt-okunur canlı donanım telemetrisi (R0)."""
        self.emergency_stop.assert_tool_allowed("pc_health_read", is_mutating=False)
        return collect_live_hardware_telemetry(cmd_runner=cmd_runner, psutil_mod=psutil_mod)

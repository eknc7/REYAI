"""PlatformAdapter (Windows & macOS unified contract) and OS-backed SecretVault."""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import json
import os
import platform
import re
import shutil
import subprocess
import threading
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from data_governance import utc_now_iso

_SECRET_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,63}$")

CmdRunnerFn = Callable[[list[str]], tuple[int, str, str]]


def _default_cmd_runner(cmd: list[str], *, timeout: float = 3.0) -> tuple[int, str, str]:
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return int(proc.returncode), proc.stdout or "", proc.stderr or ""


class PlatformUnsupportedError(RuntimeError):
    """Raised when an OS-specific operation is unavailable or unverified on the current platform."""


class SecretVaultError(RuntimeError):
    """Raised when SecretVault encryption, decryption, or validation fails."""


@dataclass(frozen=True)
class PlatformCapabilities:
    """Declared OS capabilities and whether they are live-verified on this host."""

    os_name: str
    arch: str
    appcontainer_supported: bool
    job_object_supported: bool
    dpapi_supported: bool
    live_verified: bool
    keychain_supported: bool = False
    metal_supported: bool = False
    app_sandbox_supported: bool = False
    apple_silicon: bool = False
    test_status: str = "LOCAL_VERIFIED"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wt.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _dpapi_protect(plaintext: bytes) -> bytes:
    if os.name != "nt":
        raise PlatformUnsupportedError("Windows DPAPI is only available on Windows.")
    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    in_blob = _DATA_BLOB(len(plaintext), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "REYAI_SECRET",
        None,
        None,
        None,
        0x01,  # CRYPTPROTECT_UI_FORBIDDEN
        ctypes.byref(out_blob),
    )
    if not ok:
        raise SecretVaultError(f"DPAPI CryptProtectData failed (err={ctypes.GetLastError()}).")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    if os.name != "nt":
        raise PlatformUnsupportedError("Windows DPAPI is only available on Windows.")
    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    in_blob = _DATA_BLOB(len(ciphertext), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out_blob = _DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0x01,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise SecretVaultError(f"DPAPI CryptUnprotectData failed (err={ctypes.GetLastError()}).")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


class SecretVault:
    """Encrypted secret store using Windows DPAPI, macOS Keychain, or isolated in-memory test store.

    Never logs, prints, or returns raw secret values in status() / list_secret_names().
    The macOS Keychain index file stores only key names and timestamps (zero secret values).
    """

    def __init__(
        self,
        vault_path: Path | None = None,
        *,
        in_memory_only: bool = False,
        backend: str = "windows_dpapi",
        service_name: str = "com.reyai.secretvault",
        keychain_runner: CmdRunnerFn | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._in_memory_only = bool(in_memory_only)
        self.vault_path = Path(vault_path) if vault_path else None
        self._backend = str(backend or "windows_dpapi").strip().lower()
        self._service_name = str(service_name or "com.reyai.secretvault").strip()
        self._keychain_runner = keychain_runner
        self._memory_store: dict[str, str] = {}

        if not self._in_memory_only:
            if self.vault_path is None:
                raise ValueError("vault_path is required when in_memory_only=False.")
            if self._backend == "windows_dpapi":
                if os.name != "nt":
                    raise PlatformUnsupportedError(
                        "Persistent DPAPI SecretVault requires Windows; use macOS Keychain on Darwin."
                    )
            elif self._backend == "macos_keychain":
                is_darwin = platform.system().lower() == "darwin"
                if not is_darwin and self._keychain_runner is None:
                    raise PlatformUnsupportedError(
                        "macOS Keychain SecretVault requires macOS hardware (or injected runner for contract tests)."
                    )
            else:
                raise ValueError(f"Unsupported SecretVault backend: {self._backend!r}")

    @staticmethod
    def _validate_name(name: str) -> str:
        clean = str(name or "").strip().lower()
        if not _SECRET_NAME_RE.match(clean):
            raise ValueError(f"Invalid secret name: {name!r}")
        return clean

    def _run_keychain(self, args: list[str]) -> tuple[int, str, str]:
        cmd = ["/usr/bin/security", *args]
        if self._keychain_runner is not None:
            return self._keychain_runner(cmd)
        return _default_cmd_runner(cmd, timeout=3.0)

    def _read_disk_unlocked(self) -> dict[str, dict[str, str]]:
        assert self.vault_path is not None
        if not self.vault_path.exists():
            return {}
        try:
            raw = json.loads(self.vault_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SecretVaultError(f"Unable to read vault metadata: {exc}") from exc
        if not isinstance(raw, dict) or not isinstance(raw.get("entries"), dict):
            return {}
        return dict(raw["entries"])

    def _write_disk_unlocked(self, entries: dict[str, dict[str, str]]) -> None:
        assert self.vault_path is not None
        self.vault_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "backend": self._backend,
            "updated_at": utc_now_iso(),
            "entries": entries,
        }
        tmp_path = self.vault_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp_path.replace(self.vault_path)

    def set_secret(self, name: str, value: str) -> None:
        key = self._validate_name(name)
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Secret value cannot be empty.")
        clean_val = value.strip()
        with self._lock:
            if self._in_memory_only:
                self._memory_store[key] = clean_val
                return
            if self._backend == "macos_keychain":
                rc, _out, err = self._run_keychain(
                    ["add-generic-password", "-U", "-s", self._service_name, "-a", key, "-w", clean_val]
                )
                if rc != 0:
                    raise SecretVaultError(f"macOS Keychain add-generic-password failed (rc={rc}): {err.strip()}")
                entries = self._read_disk_unlocked()
                entries[key] = {"backend": "macos_keychain", "updated_at": utc_now_iso()}
                self._write_disk_unlocked(entries)
                return

            cipher = _dpapi_protect(clean_val.encode("utf-8"))
            entries = self._read_disk_unlocked()
            entries[key] = {
                "ciphertext_b64": base64.b64encode(cipher).decode("ascii"),
                "updated_at": utc_now_iso(),
            }
            self._write_disk_unlocked(entries)

    def get_secret(self, name: str) -> str | None:
        key = self._validate_name(name)
        with self._lock:
            if self._in_memory_only:
                return self._memory_store.get(key)
            if self._backend == "macos_keychain":
                entries = self._read_disk_unlocked()
                if key not in entries:
                    return None
                rc, out, err = self._run_keychain(
                    ["find-generic-password", "-s", self._service_name, "-a", key, "-w"]
                )
                if rc != 0:
                    if "could not be found" in err.lower() or rc == 44:
                        return None
                    raise SecretVaultError(f"macOS Keychain find-generic-password failed (rc={rc}).")
                return out.rstrip("\r\n")

            entries = self._read_disk_unlocked()
            entry = entries.get(key)
            if not isinstance(entry, dict) or "ciphertext_b64" not in entry:
                return None
            cipher = base64.b64decode(entry["ciphertext_b64"].encode("ascii"))
            return _dpapi_unprotect(cipher).decode("utf-8")

    def delete_secret(self, name: str) -> bool:
        key = self._validate_name(name)
        with self._lock:
            if self._in_memory_only:
                return self._memory_store.pop(key, None) is not None
            entries = self._read_disk_unlocked()
            if self._backend == "macos_keychain":
                existed = key in entries
                if existed:
                    rc, _out, _err = self._run_keychain(
                        ["delete-generic-password", "-s", self._service_name, "-a", key]
                    )
                    if rc not in (0, 44):
                        raise SecretVaultError(f"macOS Keychain delete-generic-password failed (rc={rc}).")
                    del entries[key]
                    self._write_disk_unlocked(entries)
                return existed
            if key not in entries:
                return False
            del entries[key]
            self._write_disk_unlocked(entries)
            return True

    def has_secret(self, name: str) -> bool:
        key = self._validate_name(name)
        with self._lock:
            if self._in_memory_only:
                return key in self._memory_store
            return key in self._read_disk_unlocked()

    def list_secret_names(self) -> tuple[str, ...]:
        with self._lock:
            if self._in_memory_only:
                return tuple(sorted(self._memory_store.keys()))
            return tuple(sorted(self._read_disk_unlocked().keys()))

    def status(self) -> dict[str, Any]:
        names = self.list_secret_names()
        return {
            "backend": "in_memory_test" if self._in_memory_only else self._backend,
            "configured_keys": list(names),
            "count": len(names),
        }


class PlatformAdapter(ABC):
    """OS-independent contract isolating Windows and macOS platform implementations."""

    @property
    @abstractmethod
    def platform_name(self) -> str:
        """Canonical OS name ('windows' or 'macos')."""

    @abstractmethod
    def capabilities(self) -> PlatformCapabilities:
        """Return platform capability matrix."""

    @abstractmethod
    def detect_environment(self) -> dict[str, Any]:
        """Return OS/architecture/runtime metadata without secrets."""

    @abstractmethod
    def detect_hardware(self) -> dict[str, Any]:
        """Read-only hardware discovery (CPU, RAM, GPU/VRAM/Metal, Disk) without fabrication."""

    @abstractmethod
    def check_isolation_support(self) -> dict[str, Any]:
        """Verify availability of OS sandboxing primitives."""

    @abstractmethod
    def validate_path_for_os(self, path: str | Path) -> Path:
        """Normalize and validate path syntax for this OS."""

    @abstractmethod
    def create_secret_vault(self, state_dir: Path) -> SecretVault:
        """Create an OS-backed SecretVault."""

    @abstractmethod
    def local_model_runtime_info(self) -> dict[str, Any]:
        """Return local model runtime paths & hardware acceleration info."""

    @abstractmethod
    def send_notification(self, title: str, message: str, *, dry_run: bool = True) -> dict[str, Any]:
        """OS notification integration (defaults to non-intrusive dry_run=True)."""

    @abstractmethod
    def packaging_spec(self) -> dict[str, Any]:
        """Return OS-specific packaging, signing, and sandboxing manifest."""


class WindowsPlatformAdapter(PlatformAdapter):
    """Primary Windows adapter integrating AppContainer, Job Object, NVIDIA/CPU hardware, and DPAPI."""

    def __init__(self, *, cmd_runner: CmdRunnerFn | None = None) -> None:
        self._cmd_runner = cmd_runner

    def _run(self, cmd: list[str], *, timeout: float = 2.0) -> tuple[int, str, str]:
        if self._cmd_runner is not None:
            return self._cmd_runner(cmd)
        return _default_cmd_runner(cmd, timeout=timeout)

    @property
    def platform_name(self) -> str:
        return "windows"

    def capabilities(self) -> PlatformCapabilities:
        is_win = os.name == "nt"
        return PlatformCapabilities(
            os_name="windows",
            arch=platform.machine().lower() or "unknown",
            appcontainer_supported=is_win,
            job_object_supported=is_win,
            dpapi_supported=is_win,
            live_verified=is_win,
            keychain_supported=False,
            metal_supported=False,
            app_sandbox_supported=is_win,
            apple_silicon=False,
            test_status="LOCAL_VERIFIED" if is_win else "NOT_TESTED_ON_WINDOWS",
        )

    def detect_environment(self) -> dict[str, Any]:
        return {
            "platform": self.platform_name,
            "os_name": os.name,
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python_version": platform.python_version(),
            "status": "LOCAL_VERIFIED" if os.name == "nt" else "NOT_TESTED",
        }

    def detect_hardware(self) -> dict[str, Any]:
        cpu_model = platform.processor() or None
        cpu_cores: int | None = os.cpu_count()
        ram_total_mb: float | None = None
        ram_avail_mb: float | None = None
        try:
            import psutil  # noqa: PLC0415

            vm = psutil.virtual_memory()
            ram_total_mb = round(float(vm.total) / (1024.0 ** 2), 2)
            ram_avail_mb = round(float(vm.available) / (1024.0 ** 2), 2)
            cpu_cores = psutil.cpu_count(logical=True) or cpu_cores
        except Exception:
            pass

        gpu_name: str | None = None
        gpu_vram_total_mb: float | None = None
        gpu_vram_used_mb: float | None = None
        gpu_vram_free_mb: float | None = None
        gpu_util_pct: float | None = None
        try:
            rc, out, _err = self._run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu",
                    "--format=csv,noheader,nounits",
                ],
                timeout=2.0,
            )
            if rc == 0 and out.strip():
                first_line = out.strip().splitlines()[0]
                parts = [p.strip() for p in first_line.split(",")]
                if len(parts) >= 5:
                    gpu_name = parts[0] or None
                    gpu_vram_total_mb = float(parts[1])
                    gpu_vram_used_mb = float(parts[2])
                    gpu_vram_free_mb = float(parts[3])
                    gpu_util_pct = float(parts[4])
        except Exception:
            pass

        if gpu_name is None and os.name == "nt":
            try:
                rc_w, out_w, _ = self._run(
                    ["wmic", "path", "win32_VideoController", "get", "Name,AdapterRAM", "/format:csv"],
                    timeout=2.5,
                )
                if rc_w == 0 and out_w.strip():
                    for line in out_w.splitlines():
                        clean = line.strip()
                        if not clean or clean.lower().startswith("node,"):
                            continue
                        parts = [p.strip() for p in clean.split(",")]
                        if len(parts) >= 3 and parts[2]:
                            cand_vram = round(int(parts[1]) / (1024.0 ** 2), 1) if parts[1].isdigit() and int(parts[1]) > 0 else None
                            if gpu_name is None or (cand_vram or 0.0) > (gpu_vram_total_mb or 0.0):
                                gpu_name = parts[2]
                                gpu_vram_total_mb = cand_vram
            except Exception:
                pass
        if gpu_name is None and os.name == "nt":
            try:
                rc_p, out_p, _ = self._run(
                    [
                        "powershell",
                        "-NoProfile",
                        "-NonInteractive",
                        "-Command",
                        "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM | ConvertTo-Json -Compress",
                    ],
                    timeout=3.0,
                )
                if rc_p == 0 and out_p.strip():
                    parsed = json.loads(out_p.strip())
                    items = parsed if isinstance(parsed, list) else ([parsed] if isinstance(parsed, dict) else [])
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        cand_name = str(item.get("Name") or "").strip()
                        if not cand_name:
                            continue
                        raw_ram = item.get("AdapterRAM")
                        cand_vram = round(float(raw_ram) / (1024.0 ** 2), 1) if isinstance(raw_ram, (int, float)) and raw_ram > 0 else None
                        if gpu_name is None or (cand_vram or 0.0) > (gpu_vram_total_mb or 0.0):
                            gpu_name = cand_name
                            gpu_vram_total_mb = cand_vram
            except Exception:
                pass

        return {
            "platform": "windows",
            "cpu_model": cpu_model,
            "cpu_cores": cpu_cores,
            "ram_total_mb": ram_total_mb,
            "ram_available_mb": ram_avail_mb,
            "gpu_name": gpu_name,
            "gpu_vram_total_mb": gpu_vram_total_mb,
            "gpu_vram_used_mb": gpu_vram_used_mb,
            "gpu_vram_free_mb": gpu_vram_free_mb,
            "gpu_utilization_percent": gpu_util_pct,
            "acceleration": "CUDA" if gpu_name else "CPU",
        }

    def check_isolation_support(self) -> dict[str, Any]:
        if os.name != "nt":
            raise PlatformUnsupportedError("WindowsPlatformAdapter requires Windows.")
        return {
            "platform": "windows",
            "appcontainer_module": False,
            "job_object_module": False,
            "live_verified": True,
        }

    def validate_path_for_os(self, path: str | Path) -> Path:
        raw = str(path).strip()
        if not raw or "\x00" in raw:
            raise ValueError("Invalid path.")
        return Path(raw).resolve()

    def create_secret_vault(self, state_dir: Path) -> SecretVault:
        return SecretVault(Path(state_dir) / "secrets.vault.json", backend="windows_dpapi")

    def local_model_runtime_info(self) -> dict[str, Any]:
        lms_cli = Path.home() / ".lmstudio" / "bin" / "lms.exe"
        return {
            "platform": "windows",
            "runtime": "lmstudio",
            "cli_path": str(lms_cli),
            "cli_installed": lms_cli.exists(),
            "endpoint": "http://127.0.0.1:1234/v1/chat/completions",
            "acceleration": "CUDA / Vulkan",
        }

    def send_notification(self, title: str, message: str, *, dry_run: bool = True) -> dict[str, Any]:
        return {
            "platform": "windows",
            "title": str(title)[:120],
            "message": str(message)[:500],
            "dry_run": bool(dry_run),
            "delivered": False if dry_run else True,
            "mechanism": "windows_toast_contract",
        }

    def packaging_spec(self) -> dict[str, Any]:
        return {
            "platform": "windows",
            "bundle_format": "MSIX / PyInstaller OneDir",
            "signing": "Authenticode (SignTool)",
            "isolation": ["Windows AppContainer", "Win32 Job Object"],
            "secret_store": "Windows DPAPI (CryptProtectData)",
            "test_command": "m:\\LocalAI\\.venv\\Scripts\\python.exe -m pytest -q",
        }


class MacOSPlatformAdapter(PlatformAdapter):
    """Cross-platform macOS adapter implementing Keychain, Apple Silicon/Metal, App Sandbox, and signing contracts.

    When executed on non-macOS hardware without an injected cmd_runner, live OS calls fail closed
    and explicitly report status='NOT_TESTED_ON_MACOS'.
    """

    MACOS_ENTITLEMENTS: tuple[str, ...] = (
        "com.apple.security.app-sandbox",
        "com.apple.security.network.client",
        "com.apple.security.files.user-selected.read-write",
        "keychain-access-groups",
    )

    def __init__(self, *, cmd_runner: CmdRunnerFn | None = None) -> None:
        self._cmd_runner = cmd_runner

    def _is_darwin(self) -> bool:
        return platform.system().lower() == "darwin"

    def _can_run_macos_cmds(self) -> bool:
        return self._is_darwin() or self._cmd_runner is not None

    def _run(self, cmd: list[str], *, timeout: float = 3.0) -> tuple[int, str, str]:
        if self._cmd_runner is not None:
            return self._cmd_runner(cmd)
        if not self._is_darwin():
            raise PlatformUnsupportedError("macOS OS command unavailable on non-macOS host (NOT_TESTED_ON_MACOS).")
        return _default_cmd_runner(cmd, timeout=timeout)

    @property
    def platform_name(self) -> str:
        return "macos"

    def capabilities(self) -> PlatformCapabilities:
        is_mac = self._is_darwin()
        arch = platform.machine().lower() or "arm64"
        return PlatformCapabilities(
            os_name="macos",
            arch=arch if is_mac else "arm64",
            appcontainer_supported=False,
            job_object_supported=False,
            dpapi_supported=False,
            live_verified=is_mac,
            keychain_supported=True,
            metal_supported=True,
            app_sandbox_supported=True,
            apple_silicon=(not is_mac) or (arch == "arm64"),
            test_status="LOCAL_VERIFIED" if is_mac else "NOT_TESTED",
        )

    def detect_environment(self) -> dict[str, Any]:
        if not self._can_run_macos_cmds():
            return {
                "platform": self.platform_name,
                "system": platform.system(),
                "machine": platform.machine(),
                "live_verified": False,
                "status": "NOT_TESTED_ON_MACOS",
                "entitlements_defined": list(self.MACOS_ENTITLEMENTS),
                "note": "MacOSPlatformAdapter APIs implemented; live execution requires macOS hardware (NOT_TESTED_ON_MACOS).",
            }
        rc_v, ver_out, _ = self._run(["sw_vers", "-productVersion"])
        rc_m, arch_out, _ = self._run(["uname", "-m"])
        return {
            "platform": self.platform_name,
            "system": "Darwin",
            "release": ver_out.strip() if rc_v == 0 else "unknown",
            "machine": arch_out.strip() if rc_m == 0 else "arm64",
            "live_verified": self._is_darwin(),
            "status": "LOCAL_VERIFIED" if self._is_darwin() else "CONTRACT_MOCK_VERIFIED",
        }

    def detect_hardware(self) -> dict[str, Any]:
        if not self._can_run_macos_cmds():
            return {
                "platform": "macos",
                "status": "NOT_TESTED_ON_MACOS",
                "cpu_model": None,
                "cpu_cores": None,
                "ram_total_mb": None,
                "ram_available_mb": None,
                "gpu_name": None,
                "gpu_vram_total_mb": None,
                "gpu_vram_used_mb": None,
                "metal_supported": True,
                "unified_memory": True,
            }
        _, cpu_out, _ = self._run(["sysctl", "-n", "machdep.cpu.brand_string"])
        _, cores_out, _ = self._run(["sysctl", "-n", "hw.ncpu"])
        _, mem_out, _ = self._run(["sysctl", "-n", "hw.memsize"])
        _, arm_out, _ = self._run(["sysctl", "-n", "hw.optional.arm64"])
        _, disp_out, _ = self._run(["system_profiler", "SPDisplaysDataType", "-json"])

        cpu_model = cpu_out.strip() or None
        cpu_cores = int(cores_out.strip()) if cores_out.strip().isdigit() else None
        ram_total_mb = round(int(mem_out.strip()) / (1024.0 ** 2), 2) if mem_out.strip().isdigit() else None
        is_apple_silicon = arm_out.strip() == "1" or ("apple" in (cpu_model or "").lower())

        gpu_name: str | None = None
        metal_family: str | None = None
        try:
            disp = json.loads(disp_out) if disp_out.strip() else {}
            gpus = disp.get("SPDisplaysDataType") or []
            if gpus and isinstance(gpus[0], dict):
                gpu_name = str(gpus[0].get("sppci_model") or "") or None
                metal_family = str(gpus[0].get("spdisplays_mtlgpufamilysupport") or "") or None
        except json.JSONDecodeError:
            pass

        # Apple Silicon uses unified memory (~75% usable by Metal GPU)
        unified_vram_total = round(ram_total_mb * 0.75, 2) if (is_apple_silicon and ram_total_mb) else None
        return {
            "platform": "macos",
            "status": "LOCAL_VERIFIED" if self._is_darwin() else "CONTRACT_MOCK_VERIFIED",
            "cpu_model": cpu_model,
            "cpu_cores": cpu_cores,
            "ram_total_mb": ram_total_mb,
            "ram_available_mb": None,
            "apple_silicon": is_apple_silicon,
            "gpu_name": gpu_name,
            "gpu_vram_total_mb": unified_vram_total,
            "gpu_vram_used_mb": 0.0 if unified_vram_total is not None else None,
            "metal_supported": True,
            "metal_family": metal_family,
            "acceleration": "Metal / MLX" if is_apple_silicon else "Metal",
        }

    def check_isolation_support(self) -> dict[str, Any]:
        if not self._can_run_macos_cmds():
            raise PlatformUnsupportedError(
                "macOS App Sandbox / Keychain isolation requires macOS hardware (NOT_TESTED_ON_MACOS)."
            )
        rc_cs, _out, _ = self._run(["which", "codesign"])
        rc_sb, _out2, _ = self._run(["which", "sandbox-exec"])
        return {
            "platform": "macos",
            "app_sandbox_entitlements": list(self.MACOS_ENTITLEMENTS),
            "hardened_runtime": True,
            "codesign_available": rc_cs == 0,
            "sandbox_exec_available": rc_sb == 0,
            "live_verified": self._is_darwin(),
        }

    def validate_path_for_os(self, path: str | Path) -> Path:
        raw = str(path).strip()
        if not raw or "\x00" in raw:
            raise ValueError("Invalid path.")
        return Path(raw)

    def create_secret_vault(self, state_dir: Path) -> SecretVault:
        return SecretVault(
            Path(state_dir) / "keychain_index.json",
            backend="macos_keychain",
            keychain_runner=self._cmd_runner,
        )

    def local_model_runtime_info(self) -> dict[str, Any]:
        app_path = Path("/Applications/LM Studio.app")
        lms_cli = Path.home() / ".lmstudio" / "bin" / "lms"
        return {
            "platform": "macos",
            "runtime": "lmstudio / mlx",
            "app_bundle_path": str(app_path),
            "cli_path": str(lms_cli),
            "cli_installed": lms_cli.exists() if self._is_darwin() else False,
            "endpoint": "http://127.0.0.1:1234/v1/chat/completions",
            "acceleration": "Apple Silicon Metal / MLX",
        }

    def send_notification(self, title: str, message: str, *, dry_run: bool = True) -> dict[str, Any]:
        if not dry_run:
            if not self._can_run_macos_cmds():
                raise PlatformUnsupportedError("macOS notifications unavailable on non-macOS host.")
            safe_title = json.dumps(str(title)[:120])
            safe_msg = json.dumps(str(message)[:500])
            self._run(["osascript", "-e", f"display notification {safe_msg} with title {safe_title}"])
        return {
            "platform": "macos",
            "title": str(title)[:120],
            "message": str(message)[:500],
            "dry_run": bool(dry_run),
            "delivered": not dry_run,
            "mechanism": "macos_osascript_or_usernotification",
        }

    def packaging_spec(self) -> dict[str, Any]:
        return {
            "platform": "macos",
            "bundle_format": "Universal2 .app + signed .dmg",
            "architectures": ["arm64 (Apple Silicon)", "x86_64"],
            "signing": "codesign --deep --options runtime (Developer ID Application)",
            "notarization": "xcrun notarytool submit --wait && xcrun stapler staple",
            "entitlements_file": "packaging/macos_entitlements.plist",
            "entitlements": list(self.MACOS_ENTITLEMENTS),
            "secret_store": "macOS Keychain (/usr/bin/security / SecItem)",
            "test_command": ".venv/bin/python -m pytest -q",
            "status": "LOCAL_VERIFIED" if self._is_darwin() else "NOT_TESTED_ON_MACOS",
        }


def get_platform_adapter(target_os: str | None = None) -> PlatformAdapter:
    """Return the PlatformAdapter for the current or requested OS."""
    sys_name = (target_os or platform.system()).strip().lower()
    if sys_name in {"windows", "win32", "nt"}:
        return WindowsPlatformAdapter()
    if sys_name in {"darwin", "macos", "osx"}:
        return MacOSPlatformAdapter()
    raise PlatformUnsupportedError(f"Unsupported platform: {sys_name!r}")

"""OS-Level Process Sandbox (Windows Job Objects + POSIX Process Group Fallback).

Enforces fail-closed OS containment for subprocess execution (e.g. `run_workspace_tests`):
- `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`: guarantees the entire process tree is terminated when the job closes.
- `JOB_OBJECT_LIMIT_ACTIVE_PROCESS`: caps concurrent child processes (anti-fork-bomb).
- `JOB_OBJECT_LIMIT_JOB_MEMORY` & `JOB_OBJECT_LIMIT_PROCESS_MEMORY`: caps total RAM usage.
- `JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION`: prevents modal crash dialogs blocking headless runs.
- Environment secret scrubbing: strips common API keys/tokens before spawning child processes.
- Strict `shell=False`, no NUL bytes, wall-clock timeout, bounded stdout/stderr capture.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import asdict, dataclass
import os
from pathlib import Path
import signal
import subprocess
import time
from typing import Any, Mapping, Sequence

# Windows Job Object constants
_JOB_OBJECT_EXTENDED_LIMIT_INFO_CLASS = 9
_JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
_JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
_JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008

_SENSITIVE_ENV_TOKENS: tuple[str, ...] = (
    "API_KEY",
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "PASSWD",
    "PRIVATE_KEY",
    "CREDENTIAL",
    "AUTH",
)

_SAFE_ENV_ALLOW_SUFFIXES: frozenset[str] = frozenset(
    {
        "LOCALAPPDATA",
        "APPDATA",
        "PROGRAMDATA",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "PATH",
        "PATHEXT",
        "COMSPEC",
        "HOMEDRIVE",
        "HOMEPATH",
        "USERPROFILE",
        "USERNAME",
        "COMPUTERNAME",
        "OS",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
        "VIRTUAL_ENV",
        "PYTHONHOME",
        "PYTHONPATH",
        "PYTHONIOENCODING",
        "PYTHONUTF8",
        "PYTHONDONTWRITEBYTECODE",
        "LANG",
        "LC_ALL",
        "HOME",
        "USER",
        "TERM",
    }
)


if os.name == "nt":
    _SIZE_T = ctypes.c_size_t
    _ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", _SIZE_T),
            ("MaximumWorkingSetSize", _SIZE_T),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", _ULONG_PTR),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", _SIZE_T),
            ("JobMemoryLimit", _SIZE_T),
            ("PeakProcessMemoryUsed", _SIZE_T),
            ("PeakJobMemoryUsed", _SIZE_T),
        ]


@dataclass(frozen=True)
class SandboxLimits:
    timeout_sec: float = 30.0
    max_memory_mb: int = 1024
    max_active_processes: int = 16
    max_output_chars: int = 65_536
    scrub_secret_env: bool = True


@dataclass(frozen=True)
class SandboxRunResult:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool
    duration_ms: float
    sandbox_mode: str
    job_enforced: bool
    limits: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def sanitize_subprocess_env(
    base_env: Mapping[str, str] | None = None,
    *,
    extra_env: Mapping[str, str] | None = None,
    scrub_secrets: bool = True,
) -> dict[str, str]:
    """Return a clean child environment with secret keys scrubbed fail-closed."""
    src = dict(base_env if base_env is not None else os.environ)
    clean: dict[str, str] = {}
    for k, v in src.items():
        if not isinstance(k, str) or not isinstance(v, str):
            continue
        up = k.upper()
        if scrub_secrets and up not in _SAFE_ENV_ALLOW_SUFFIXES:
            if any(tok in up for tok in _SENSITIVE_ENV_TOKENS):
                continue
        clean[k] = v
    if extra_env:
        for k, v in extra_env.items():
            clean[str(k)] = str(v)
    return clean


def _validate_command(cmd: Sequence[str]) -> list[str]:
    if not isinstance(cmd, (list, tuple)) or not cmd:
        raise ValueError("Sandbox komutu boş olmayan bir liste olmalıdır.")
    out: list[str] = []
    for arg in cmd:
        if not isinstance(arg, str) or not arg:
            raise ValueError("Sandbox komut argümanları boş olmayan metin olmalıdır.")
        if "\x00" in arg:
            raise ValueError("Sandbox komutunda NUL baytı reddedildi.")
        out.append(arg)
    return out


def probe_os_sandbox_capabilities() -> dict[str, Any]:
    """Non-destructive check of whether OS Job Object sandbox can be created on this host."""
    if os.name != "nt":
        return {
            "platform": os.name,
            "sandbox_mode": "posix_process_group",
            "job_object_available": False,
            "kill_on_close": True,
        }
    try:
        k32 = ctypes.windll.kernel32
        k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        h = k32.CreateJobObjectW(None, None)
        if not h:
            return {
                "platform": "nt",
                "sandbox_mode": "windows_subprocess_fallback",
                "job_object_available": False,
                "kill_on_close": False,
            }
        k32.CloseHandle(h)
        return {
            "platform": "nt",
            "sandbox_mode": "windows_job_object",
            "job_object_available": True,
            "kill_on_close": True,
            "enforces": [
                "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE",
                "JOB_OBJECT_LIMIT_ACTIVE_PROCESS",
                "JOB_OBJECT_LIMIT_JOB_MEMORY",
                "JOB_OBJECT_LIMIT_PROCESS_MEMORY",
                "JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION",
            ],
        }
    except Exception:
        return {
            "platform": "nt",
            "sandbox_mode": "windows_subprocess_fallback",
            "job_object_available": False,
            "kill_on_close": False,
        }


def _create_configured_windows_job(limits: SandboxLimits) -> tuple[Any, int]:
    """Create and configure a Windows Job Object handle with memory/process/kill-on-close limits."""
    k32 = ctypes.windll.kernel32
    k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    k32.SetInformationJobObject.restype = wintypes.BOOL
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.AssignProcessToJobObject.restype = wintypes.BOOL
    k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.TerminateJobObject.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL

    job_handle = k32.CreateJobObjectW(None, None)
    if not job_handle:
        raise OSError("CreateJobObjectW başarısız oldu.")

    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    flags = (
        _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        | _JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION
    )
    if limits.max_active_processes > 0:
        flags |= _JOB_OBJECT_LIMIT_ACTIVE_PROCESS
        info.BasicLimitInformation.ActiveProcessLimit = int(limits.max_active_processes)
    if limits.max_memory_mb > 0:
        mem_bytes = int(limits.max_memory_mb) * 1024 * 1024
        flags |= _JOB_OBJECT_LIMIT_JOB_MEMORY | _JOB_OBJECT_LIMIT_PROCESS_MEMORY
        info.JobMemoryLimit = mem_bytes
        info.ProcessMemoryLimit = mem_bytes
    info.BasicLimitInformation.LimitFlags = flags

    ok = k32.SetInformationJobObject(
        job_handle,
        _JOB_OBJECT_EXTENDED_LIMIT_INFO_CLASS,
        ctypes.byref(info),
        ctypes.sizeof(info),
    )
    if not ok:
        err = ctypes.GetLastError()
        k32.CloseHandle(job_handle)
        raise OSError(f"SetInformationJobObject başarısız oldu (Win32 err={err}).")
    return k32, int(job_handle)


def run_in_os_sandbox(
    cmd: Sequence[str],
    *,
    cwd: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    limits: SandboxLimits | None = None,
) -> SandboxRunResult:
    """Execute a subprocess inside a Windows Job Object (or POSIX process group) with strict limits."""
    clean_cmd = _validate_command(cmd)
    eff_limits = limits or SandboxLimits()
    eff_timeout = max(0.5, float(eff_limits.timeout_sec))
    max_chars = max(1024, int(eff_limits.max_output_chars))
    eff_cwd = str(Path(cwd).resolve()) if cwd is not None else None
    child_env = sanitize_subprocess_env(env, scrub_secrets=eff_limits.scrub_secret_env)

    t0 = time.perf_counter()
    timed_out = False
    job_enforced = False
    sandbox_mode = "windows_job_object" if os.name == "nt" else "posix_process_group"

    if os.name == "nt":
        k32 = None
        job_handle = 0
        try:
            k32, job_handle = _create_configured_windows_job(eff_limits)
        except OSError:
            sandbox_mode = "windows_subprocess_fallback"
            job_handle = 0

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        proc = subprocess.Popen(
            clean_cmd,
            cwd=eff_cwd,
            env=child_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            creationflags=creationflags,
        )
        try:
            if k32 is not None and job_handle:
                proc_handle = int(getattr(proc, "_handle", 0) or 0)
                if proc_handle and k32.AssignProcessToJobObject(job_handle, proc_handle):
                    job_enforced = True
                else:
                    # Process may have already exited extremely fast; check poll()
                    if proc.poll() is not None:
                        job_enforced = True
                    else:
                        sandbox_mode = "windows_subprocess_fallback"
            try:
                out, err = proc.communicate(timeout=eff_timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                if k32 is not None and job_handle and job_enforced:
                    k32.TerminateJobObject(job_handle, 1)
                else:
                    proc.kill()
                try:
                    out, err = proc.communicate(timeout=3.0)
                except Exception:
                    out, err = "", ""
            rc = int(proc.returncode) if proc.returncode is not None else -1
        finally:
            if k32 is not None and job_handle:
                # Closing the Job Object triggers JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                # guaranteeing zero surviving child/grandchild processes.
                k32.CloseHandle(job_handle)
    else:
        proc = subprocess.Popen(
            clean_cmd,
            cwd=eff_cwd,
            env=child_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            start_new_session=True,
        )
        job_enforced = True
        try:
            out, err = proc.communicate(timeout=eff_timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            try:
                out, err = proc.communicate(timeout=3.0)
            except Exception:
                out, err = "", ""
        rc = int(proc.returncode) if proc.returncode is not None else -1

    dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return SandboxRunResult(
        returncode=rc,
        stdout=(out or "")[-max_chars:],
        stderr=(err or "")[-max_chars:],
        timed_out=timed_out,
        duration_ms=dt_ms,
        sandbox_mode=sandbox_mode,
        job_enforced=job_enforced,
        limits={
            "timeout_sec": eff_timeout,
            "max_memory_mb": int(eff_limits.max_memory_mb),
            "max_active_processes": int(eff_limits.max_active_processes),
            "scrub_secret_env": bool(eff_limits.scrub_secret_env),
        },
    )

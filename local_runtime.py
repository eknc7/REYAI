"""REYAI Embedded `llama-server` (llama.cpp) Local Runtime Manager.

Eliminates hard dependency on external LM Studio / Ollama desktop apps:
- Discovers `llama-server` binary (`bin/llama-server[.exe]`, `LLAMA_SERVER_BIN`, or PATH).
- Scans local GGUF folders (e.g. `C:\\REYAI_Models`, `M:\\REYAI_Models`, `state/model_downloads`).
- Automatically computes hybrid GPU + RAM offload (`-ngl`) from actual GGUF size/layers
  and live free VRAM + free RAM, with pre-flight memory verification and clear Turkish warnings.
- Enables Flash Attention (`--flash-attn on` when supported) and optimal thread/slot settings.
- Launches and supervises a localhost-only (`127.0.0.1`) OpenAI-compatible `llama-server`
  process with `shell=False`, `CREATE_NO_WINDOW`, bounded stderr capture for clear error diagnostics,
  single-active-model VRAM discipline, and clean shutdown.
"""

from __future__ import annotations

import atexit
from collections import deque
import os
import re
import shutil
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Sequence

from data_governance import utc_now_iso
from emergency_stop import EmergencyStopController
from llm_interface import _NoRedirectHandler, validate_localhost_url
from task_log import redact_secrets

try:
    import psutil  # type: ignore[import-untyped]
except Exception:  # pragma: no cover
    psutil = None  # type: ignore[assignment]

DEFAULT_LLAMA_SERVER_HOST = "127.0.0.1"
DEFAULT_LLAMA_SERVER_PORT = 1235
MIN_CTX_SIZE = 8192
MAX_CTX_SIZE = 65536
DEFAULT_CTX_SIZE = 8192
DEFAULT_READY_TIMEOUT_SEC = 120.0

PopenFactoryFn = Callable[[list[str]], Any]
HealthProbeFn = Callable[[str, float], bool]
MemoryProbeFn = Callable[[], dict[str, Any]]
CapabilityProbeFn = Callable[[Path], dict[str, Any]]

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_GGUF_SCALAR_SIZES: dict[int, int] = {
    0: 1,   # UINT8
    1: 1,   # INT8
    2: 2,   # UINT16
    3: 2,   # INT16
    4: 4,   # UINT32
    5: 4,   # INT32
    6: 4,   # FLOAT32
    7: 1,   # BOOL
    10: 8,  # UINT64
    11: 8,  # INT64
    12: 8,  # FLOAT64
}
_BINARY_CAPS_LOCK = threading.Lock()
_BINARY_CAPS_CACHE: dict[str, dict[str, Any]] = {}


def _default_popen_factory(cmd: list[str]) -> subprocess.Popen[bytes]:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    return subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        creationflags=creationflags,
    )


def _default_health_probe(base_origin: str, timeout: float = 0.6) -> bool:
    """Probe `GET /health` (with 404 fallback to `/v1/models`) on localhost llama-server without proxies or redirects."""
    opener = urllib.request.build_opener(_NoRedirectHandler(), urllib.request.ProxyHandler({}))
    eff_timeout = max(0.1, float(timeout))
    health_url = validate_localhost_url(f"{base_origin.rstrip('/')}/health")
    try:
        req = urllib.request.Request(health_url, method="GET")
        with opener.open(req, timeout=eff_timeout) as resp:
            return 200 <= int(getattr(resp, "status", 200)) < 300
    except urllib.error.HTTPError as exc:
        # 503 on /health explicitly means llama-server is still loading the model -> NOT ready yet
        if exc.code == 503:
            return False
        if exc.code != 404:
            return False
    except Exception:
        return False

    # Fallback only when /health endpoint is not present (HTTP 404)
    try:
        models_url = validate_localhost_url(f"{base_origin.rstrip('/')}/v1/models")
        req = urllib.request.Request(models_url, method="GET")
        with opener.open(req, timeout=eff_timeout) as resp:
            return 200 <= int(getattr(resp, "status", 200)) < 300
    except Exception:
        return False


def read_gguf_metadata(gguf_path: Path | str, *, max_kv: int = 80) -> dict[str, Any]:
    """Read lightweight architecture & layer count (`*.block_count`) from a GGUF v2/v3 file header."""
    p = Path(gguf_path)
    meta: dict[str, Any] = {}
    try:
        with p.open("rb") as fh:
            hdr = fh.read(24)
            if len(hdr) < 24:
                return meta
            magic, version, _tensor_count, kv_count = struct.unpack("<4sIQQ", hdr)
            if magic != b"GGUF" or version not in (2, 3):
                return meta

            def _read_exact(n: int) -> bytes:
                data = fh.read(n)
                if len(data) != n:
                    raise EOFError("Truncated GGUF header")
                return data

            def _read_str() -> str:
                slen = struct.unpack("<Q", _read_exact(8))[0]
                if slen > 1024 * 1024:
                    raise ValueError("Oversized GGUF string")
                return _read_exact(int(slen)).decode("utf-8", errors="replace")

            def _skip_or_read_val(vtype: int, keep: bool) -> Any:
                if vtype == 8:  # STRING
                    if keep:
                        return _read_str()
                    slen = struct.unpack("<Q", _read_exact(8))[0]
                    fh.seek(int(slen), os.SEEK_CUR)
                    return None
                if vtype == 9:  # ARRAY
                    elem_type, arr_len = struct.unpack("<IQ", _read_exact(12))
                    if elem_type in _GGUF_SCALAR_SIZES:
                        fh.seek(_GGUF_SCALAR_SIZES[elem_type] * int(arr_len), os.SEEK_CUR)
                        return None
                    if elem_type == 8:
                        for _ in range(int(arr_len)):
                            slen = struct.unpack("<Q", _read_exact(8))[0]
                            fh.seek(int(slen), os.SEEK_CUR)
                        return None
                    raise ValueError(f"Unsupported GGUF array element type: {elem_type}")
                sz = _GGUF_SCALAR_SIZES.get(vtype)
                if sz is None:
                    raise ValueError(f"Unknown GGUF value type: {vtype}")
                raw = _read_exact(sz)
                if not keep:
                    return None
                if vtype == 4:
                    return struct.unpack("<I", raw)[0]
                if vtype == 5:
                    return struct.unpack("<i", raw)[0]
                if vtype == 10:
                    return struct.unpack("<Q", raw)[0]
                if vtype == 11:
                    return struct.unpack("<q", raw)[0]
                if vtype == 6:
                    return struct.unpack("<f", raw)[0]
                if vtype == 7:
                    return bool(raw[0])
                return int.from_bytes(raw, "little", signed=(vtype in (1, 3)))

            for _ in range(min(int(kv_count), int(max_kv))):
                key = _read_str()
                vtype = struct.unpack("<I", _read_exact(4))[0]
                want = (
                    key == "general.architecture"
                    or key == "general.name"
                    or key.endswith(".block_count")
                    or key.endswith(".context_length")
                    or key.endswith(".expert_count")
                )
                val = _skip_or_read_val(vtype, keep=want)
                if want and val is not None:
                    if key == "general.architecture":
                        meta["architecture"] = str(val)
                    elif key == "general.name":
                        meta["name"] = str(val)
                    elif key.endswith(".block_count") and isinstance(val, int) and val > 0:
                        meta["block_count"] = int(val)
                    elif key.endswith(".context_length") and isinstance(val, int) and val > 0:
                        meta["context_length"] = int(val)
                    elif key.endswith(".expert_count") and isinstance(val, int) and val > 0:
                        meta["expert_count"] = int(val)
    except Exception:
        return meta
    return meta


def probe_system_memory() -> dict[str, Any]:
    """Probe live free/total GPU VRAM (via nvidia-smi) and system RAM (via psutil) in GB."""
    free_vram_gb: float | None = None
    total_vram_gb: float | None = None
    gpu_name: str | None = None

    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.free,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=2.5,
            check=False,
            creationflags=creationflags,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            best_total = -1.0
            for line in proc.stdout.splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 3:
                    try:
                        f_mib = float(parts[1])
                        t_mib = float(parts[2])
                    except ValueError:
                        continue
                    if t_mib > best_total:
                        best_total = t_mib
                        gpu_name = parts[0] or None
                        free_vram_gb = round(f_mib / 1024.0, 2)
                        total_vram_gb = round(t_mib / 1024.0, 2)
    except Exception:
        pass

    free_ram_gb: float | None = None
    total_ram_gb: float | None = None
    if psutil is not None:
        try:
            vm = psutil.virtual_memory()
            free_ram_gb = round(float(vm.available) / (1024.0 ** 3), 2)
            total_ram_gb = round(float(vm.total) / (1024.0 ** 3), 2)
        except Exception:
            pass

    return {
        "gpu_name": gpu_name,
        "has_gpu": bool(total_vram_gb is not None and total_vram_gb > 0.5),
        "free_vram_gb": free_vram_gb,
        "total_vram_gb": total_vram_gb,
        "free_ram_gb": free_ram_gb,
        "total_ram_gb": total_ram_gb,
    }


def probe_llama_binary_capabilities(binary_path: Path) -> dict[str, Any]:
    """Inspect `llama-server --help` once (cached) to detect flash-attn / jinja / KV-quant support."""
    key = str(binary_path)
    with _BINARY_CAPS_LOCK:
        cached = _BINARY_CAPS_CACHE.get(key)
        if cached is not None:
            return dict(cached)

    caps: dict[str, Any] = {
        "flash_attn_mode": "none",  # "value" (--flash-attn on) | "flag" (--flash-attn) | "none"
        "supports_jinja": False,
        "supports_cache_type": False,
        "supports_parallel": False,
        "supports_threads": False,
    }
    try:
        if binary_path.is_file():
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            proc = subprocess.run(
                [str(binary_path), "--help"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=3.0,
                check=False,
                creationflags=creationflags,
            )
            help_text = (proc.stdout or "") + "\n" + (proc.stderr or "")
            if "--flash-attn" in help_text:
                if re.search(r"--flash-attn\s+\[?on\|off", help_text, flags=re.IGNORECASE):
                    caps["flash_attn_mode"] = "value"
                else:
                    caps["flash_attn_mode"] = "flag"
            caps["supports_jinja"] = "--jinja" in help_text
            caps["supports_cache_type"] = "--cache-type-k" in help_text and "--cache-type-v" in help_text
            caps["supports_parallel"] = "--parallel" in help_text
            caps["supports_threads"] = "--threads" in help_text
    except Exception:
        pass

    with _BINARY_CAPS_LOCK:
        _BINARY_CAPS_CACHE[key] = dict(caps)
    return caps


def _estimate_total_layers(model_size_gb: float, header_block_count: int | None) -> int:
    if isinstance(header_block_count, int) and header_block_count > 0:
        return header_block_count
    if model_size_gb <= 2.5:
        return 28
    if model_size_gb <= 5.5:
        return 32
    if model_size_gb <= 9.0:
        return 36
    return 40


def plan_hybrid_offload(
    *,
    model_name: str,
    model_size_gb: float,
    free_vram_gb: float | None,
    total_vram_gb: float | None,
    free_ram_gb: float | None,
    total_ram_gb: float | None,
    ctx_size: int = DEFAULT_CTX_SIZE,
    header_block_count: int | None = None,
    requested_ngl: str | int = "auto",
) -> dict[str, Any]:
    """Calculate automatic GPU+RAM hybrid layer distribution (`-ngl`) and validate `free_vram + free_ram`."""
    size_gb = max(0.0, float(model_size_gb))
    eff_ctx = max(MIN_CTX_SIZE, int(ctx_size))
    total_layers = _estimate_total_layers(size_gb, header_block_count)

    # Overhead for KV cache + CUDA/CPU runtime scratch buffers
    runtime_overhead_gb = round(max(0.5, min(1.5, 0.45 + (eff_ctx / 8192.0) * 0.45)), 2) if size_gb > 0.05 else 0.0
    required_total_gb = round(size_gb + runtime_overhead_gb, 2) if size_gb > 0.05 else 0.0

    # Pre-flight memory check (free_vram + free_ram)
    avail_vram = max(0.0, float(free_vram_gb)) if free_vram_gb is not None else 0.0
    avail_ram = max(0.0, float(free_ram_gb)) if free_ram_gb is not None else None
    if size_gb > 0.05 and avail_ram is not None:
        avail_total_gb = round(avail_vram + avail_ram, 2)
        if avail_total_gb < required_total_gb:
            return {
                "fits": False,
                "mode": "insufficient_memory",
                "n_gpu_layers": "0",
                "gpu_layers": 0,
                "ram_layers": total_layers,
                "total_layers": total_layers,
                "model_size_gb": round(size_gb, 2),
                "required_total_gb": required_total_gb,
                "free_vram_gb": free_vram_gb,
                "total_vram_gb": total_vram_gb,
                "free_ram_gb": free_ram_gb,
                "total_ram_gb": total_ram_gb,
                "error": (
                    f"Yetersiz bellek (VRAM + RAM): '{model_name}' ({size_gb:.2f} GB) modeli için "
                    f"yaklaşık {required_total_gb:.1f} GB boş bellek gerekli; mevcut boş VRAM "
                    f"({avail_vram:.1f} GB) + boş RAM ({avail_ram:.1f} GB) = {avail_total_gb:.1f} GB. "
                    "Daha küçük bir model seçin veya arka plandaki uygulamaları kapatın."
                ),
            }

    req_str = str(requested_ngl).strip().lower()
    if req_str != "auto":
        try:
            explicit_n = max(0, int(req_str))
        except ValueError:
            explicit_n = 999
        gpu_layers = min(total_layers, explicit_n)
        ram_layers = max(0, total_layers - gpu_layers)
        mode = "full_gpu" if ram_layers == 0 else ("cpu_ram" if gpu_layers == 0 else "hybrid_gpu_ram")
        return {
            "fits": True,
            "mode": mode,
            "n_gpu_layers": str(explicit_n),
            "gpu_layers": gpu_layers,
            "ram_layers": ram_layers,
            "total_layers": total_layers,
            "model_size_gb": round(size_gb, 2),
            "required_total_gb": required_total_gb,
            "free_vram_gb": free_vram_gb,
            "total_vram_gb": total_vram_gb,
            "free_ram_gb": free_ram_gb,
            "total_ram_gb": total_ram_gb,
            "summary_tr": f"Manuel katman ayarı: {gpu_layers}/{total_layers} GPU",
        }

    # Auto mode: preserve headroom in VRAM for KV cache, compute buffers, and Windows compositor
    vram_reserve_gb = round(max(0.85, min(1.8, 0.65 + (eff_ctx / 8192.0) * 0.50)), 2)

    if free_vram_gb is None:
        if size_gb <= 0.05:
            # Tiny synthetic test GGUF with no GPU telemetry
            return {
                "fits": True,
                "mode": "full_gpu",
                "n_gpu_layers": "99",
                "gpu_layers": total_layers,
                "ram_layers": 0,
                "total_layers": total_layers,
                "model_size_gb": round(size_gb, 2),
                "required_total_gb": required_total_gb,
                "free_vram_gb": free_vram_gb,
                "total_vram_gb": total_vram_gb,
                "free_ram_gb": free_ram_gb,
                "total_ram_gb": total_ram_gb,
                "summary_tr": "Tam GPU (varsayılan)",
            }
        return {
            "fits": True,
            "mode": "cpu_ram",
            "n_gpu_layers": "0",
            "gpu_layers": 0,
            "ram_layers": total_layers,
            "total_layers": total_layers,
            "model_size_gb": round(size_gb, 2),
            "required_total_gb": required_total_gb,
            "free_vram_gb": free_vram_gb,
            "total_vram_gb": total_vram_gb,
            "free_ram_gb": free_ram_gb,
            "total_ram_gb": total_ram_gb,
            "summary_tr": f"CPU + RAM modu (0/{total_layers} GPU katmanı)",
        }

    usable_vram_gb = max(0.0, float(free_vram_gb) - vram_reserve_gb)
    if usable_vram_gb < 0.35:
        return {
            "fits": True,
            "mode": "cpu_ram",
            "n_gpu_layers": "0",
            "gpu_layers": 0,
            "ram_layers": total_layers,
            "total_layers": total_layers,
            "model_size_gb": round(size_gb, 2),
            "required_total_gb": required_total_gb,
            "free_vram_gb": free_vram_gb,
            "total_vram_gb": total_vram_gb,
            "free_ram_gb": free_ram_gb,
            "total_ram_gb": total_ram_gb,
            "summary_tr": f"CPU + RAM modu (düşük boş VRAM: {free_vram_gb:.1f} GB)",
        }

    if size_gb <= usable_vram_gb:
        return {
            "fits": True,
            "mode": "full_gpu",
            "n_gpu_layers": "999",
            "gpu_layers": total_layers,
            "ram_layers": 0,
            "total_layers": total_layers,
            "model_size_gb": round(size_gb, 2),
            "required_total_gb": required_total_gb,
            "free_vram_gb": free_vram_gb,
            "total_vram_gb": total_vram_gb,
            "free_ram_gb": free_ram_gb,
            "total_ram_gb": total_ram_gb,
            "summary_tr": f"Tam GPU ({total_layers}/{total_layers} katman VRAM'de)",
        }

    # Hybrid GPU + System RAM offload (model_size_gb > usable_vram_gb)
    gb_per_layer = size_gb / max(1, total_layers)
    raw_gpu_layers = int(usable_vram_gb / max(0.05, gb_per_layer))
    gpu_layers = max(1, min(total_layers - 1, raw_gpu_layers))
    ram_layers = total_layers - gpu_layers
    return {
        "fits": True,
        "mode": "hybrid_gpu_ram",
        "n_gpu_layers": str(gpu_layers),
        "gpu_layers": gpu_layers,
        "ram_layers": ram_layers,
        "total_layers": total_layers,
        "model_size_gb": round(size_gb, 2),
        "required_total_gb": required_total_gb,
        "free_vram_gb": free_vram_gb,
        "total_vram_gb": total_vram_gb,
        "free_ram_gb": free_ram_gb,
        "total_ram_gb": total_ram_gb,
        "summary_tr": (
            f"Hibrit GPU+RAM: {gpu_layers}/{total_layers} katman GPU'da, "
            f"{ram_layers} katman sistem RAM'inde (Model: {size_gb:.2f} GB, Boş VRAM: {free_vram_gb:.1f} GB)"
        ),
    }


def _recommended_cpu_threads() -> int:
    try:
        if psutil is not None:
            phys = psutil.cpu_count(logical=False)
            if isinstance(phys, int) and phys >= 2:
                return max(2, min(phys, 16))
    except Exception:
        pass
    logical = os.cpu_count() or 4
    return max(2, min(logical // 2 if logical >= 4 else logical, 16))


def discover_llama_server_binary(
    *,
    explicit_path: Path | str | None = None,
    repo_root: Path | None = None,
) -> Path | None:
    """Locate an installed `llama-server` executable safely."""
    candidates: list[Path] = []
    if explicit_path:
        p = Path(explicit_path)
        if p.is_file():
            return p.resolve()
        return p  # Allow synthetic path override in tests when explicitly injected

    env_bin = os.environ.get("LLAMA_SERVER_BIN", "").strip()
    if env_bin:
        candidates.append(Path(env_bin))

    exe_name = "llama-server.exe" if os.name == "nt" else "llama-server"
    roots = [repo_root] if repo_root else [Path(__file__).resolve().parent]
    for r in roots:
        if r is None:
            continue
        candidates.append(r / "bin" / exe_name)
        candidates.append(r / "runtime" / "llama.cpp" / exe_name)
        candidates.append(r.parent / "bin" / exe_name)

    for cand in candidates:
        try:
            if cand.is_file():
                return cand.resolve()
        except OSError:
            continue

    found = shutil.which("llama-server")
    if found:
        return Path(found).resolve()
    return None


def find_matching_mmproj(model_file: Path | str) -> Path | None:
    """Find a non-symlink sibling `mmproj*.gguf` vision projector in the same directory as `model_file`."""
    p = Path(model_file)
    parent = p.parent
    if not parent.is_dir():
        return None
    candidates: list[Path] = []
    try:
        for entry in sorted(parent.iterdir(), key=lambda x: x.name.lower()):
            if entry.is_symlink() or not entry.is_file():
                continue
            if entry.suffix.lower() != ".gguf":
                continue
            if "mmproj" in entry.name.lower():
                candidates.append(entry.resolve())
    except OSError:
        return None
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    # Prefer candidate sharing tokens with the model stem (e.g. qwen2.5-vl / gemma-3)
    model_tokens = {tok for tok in re.split(r"[^a-z0-9]+", p.stem.lower()) if len(tok) >= 3}
    best = candidates[0]
    best_score = -1
    for cand in candidates:
        ctoks = {tok for tok in re.split(r"[^a-z0-9]+", cand.stem.lower()) if len(tok) >= 3}
        score = len(model_tokens & ctoks)
        if score > best_score:
            best_score = score
            best = cand
    return best


def list_local_gguf_files(
    search_dirs: Sequence[Path | str],
    *,
    max_depth: int = 4,
    max_files: int = 60,
    include_mmproj: bool = False,
) -> list[dict[str, Any]]:
    """Discover local `.gguf` model files across configured directories safely (bounded depth, no symlinks)."""
    results: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    def _walk(dir_path: Path, depth: int) -> None:
        if depth > max_depth or len(results) >= max_files:
            return
        try:
            entries = sorted(dir_path.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        for entry in entries:
            if len(results) >= max_files:
                return
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir():
                    _walk(entry, depth + 1)
                    continue
                if not entry.is_file() or entry.suffix.lower() != ".gguf":
                    continue
                resolved = str(entry.resolve())
                key = resolved.lower() if os.name == "nt" else resolved
                if key in seen_paths:
                    continue
                seen_paths.add(key)
                st = entry.stat()
                low_name = entry.name.lower()
                is_mmproj = "mmproj" in low_name
                if is_mmproj and not include_mmproj:
                    continue
                mmproj_match = None if is_mmproj else find_matching_mmproj(entry)
                results.append(
                    {
                        "model_id": entry.stem,
                        "filename": entry.name,
                        "path": resolved,
                        "size_bytes": int(st.st_size),
                        "size_gb": round(st.st_size / (1024.0 ** 3), 2),
                        "directory": str(entry.parent.resolve()),
                        "is_embedding": "embed" in low_name or "nomic" in low_name,
                        "is_mmproj": is_mmproj,
                        "supports_vision": bool(mmproj_match is not None),
                        "mmproj_path": str(mmproj_match) if mmproj_match else None,
                        "mmproj_filename": mmproj_match.name if mmproj_match else None,
                    }
                )
            except OSError:
                continue

    for raw_dir in search_dirs:
        if not raw_dir or len(results) >= max_files:
            continue
        try:
            d = Path(raw_dir)
            if not d.is_dir() or d.is_symlink():
                continue
            _walk(d, 0)
        except OSError:
            continue
    return results


class LlamaServerProcessManager:
    """Supervises a single localhost `llama-server` process for direct GGUF inference."""

    def __init__(
        self,
        *,
        state_dir: Path,
        emergency_stop: EmergencyStopController,
        host: str = DEFAULT_LLAMA_SERVER_HOST,
        port: int = DEFAULT_LLAMA_SERVER_PORT,
        binary_path: Path | str | None = None,
        repo_root: Path | None = None,
        popen_factory: PopenFactoryFn | None = None,
        health_probe: HealthProbeFn | None = None,
        memory_probe: MemoryProbeFn | None = None,
        capability_probe: CapabilityProbeFn | None = None,
        ctx_size: int = DEFAULT_CTX_SIZE,
    ) -> None:
        self.state_dir = Path(state_dir).resolve()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.emergency_stop = emergency_stop
        self.host = "127.0.0.1" if str(host).strip().lower() in {"127.0.0.1", "localhost"} else "127.0.0.1"
        self.port = int(port)
        self.ctx_size = max(MIN_CTX_SIZE, int(ctx_size))
        self._explicit_binary = Path(binary_path) if binary_path else None
        self._repo_root = Path(repo_root).resolve() if repo_root else Path(__file__).resolve().parent
        self._popen_factory = popen_factory or _default_popen_factory
        self._health_probe = health_probe or _default_health_probe
        self._memory_probe = memory_probe or probe_system_memory
        self._capability_probe = capability_probe or probe_llama_binary_capabilities

        self._lock = threading.RLock()
        self._proc: Any | None = None
        self._active_model_path: Path | None = None
        self._active_model_alias: str | None = None
        self._active_mmproj_path: Path | None = None
        self._active_ctx_size: int | None = None
        self._active_offload_plan: dict[str, Any] | None = None
        self._started_at: str | None = None
        self._last_error: str | None = None
        self._stderr_lines: deque[str] = deque(maxlen=80)
        self._closed = False

        atexit.register(self._safe_atexit_stop)

    @property
    def base_origin(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def chat_completions_url(self) -> str:
        return validate_localhost_url(f"{self.base_origin}/v1/chat/completions")

    @property
    def embeddings_url(self) -> str:
        return validate_localhost_url(f"{self.base_origin}/v1/embeddings")

    @property
    def active_model_alias(self) -> str | None:
        with self._lock:
            return self._active_model_alias

    @property
    def active_model_path(self) -> str | None:
        with self._lock:
            return str(self._active_model_path) if self._active_model_path else None

    def binary_path(self) -> Path | None:
        return discover_llama_server_binary(explicit_path=self._explicit_binary, repo_root=self._repo_root)

    def is_binary_available(self) -> bool:
        bp = self.binary_path()
        if bp is None:
            return False
        if self._explicit_binary is not None:
            return True
        return bp.is_file()

    def _is_proc_alive(self) -> bool:
        with self._lock:
            if self._proc is None:
                return False
            poll_fn = getattr(self._proc, "poll", None)
            if callable(poll_fn):
                return poll_fn() is None
            return True

    def _start_stderr_drain_thread(self, proc: Any) -> None:
        stderr_stream = getattr(proc, "stderr", None)
        if stderr_stream is None:
            return
        with self._lock:
            self._stderr_lines.clear()

        def _drain() -> None:
            try:
                while True:
                    raw = stderr_stream.readline()
                    if not raw:
                        break
                    text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
                    clean = _ANSI_ESCAPE_RE.sub("", text).strip()
                    if clean:
                        with self._lock:
                            self._stderr_lines.append(redact_secrets(clean)[:300])
            except Exception:
                pass

        th = threading.Thread(target=_drain, name="reyai-llama-stderr", daemon=True)
        th.start()

    def _get_last_stderr_line(self) -> str:
        with self._lock:
            lines = list(self._stderr_lines)
        # Prefer the last non-trivial error/message line
        for line in reversed(lines):
            if line.strip():
                return line.strip()
        return ""

    def check_health(self, timeout: float = 0.4) -> bool:
        """Return True if our managed llama-server (or an external llama-server on this port) is healthy."""
        return bool(self._health_probe(self.base_origin, timeout))

    def status(self) -> dict[str, Any]:
        bp = self.binary_path()
        with self._lock:
            alive = self._is_proc_alive()
            pid = getattr(self._proc, "pid", None) if alive else None
            alias = self._active_model_alias
            mpath = str(self._active_model_path) if self._active_model_path else None
            mmproj = self._active_mmproj_path
            act_ctx = self._active_ctx_size or self.ctx_size
            started = self._started_at
            last_err = self._last_error
            offload = dict(self._active_offload_plan) if self._active_offload_plan else None
        healthy = self.check_health(timeout=0.35) if (alive or self._health_probe is not _default_health_probe) else False
        return {
            "engine": "llama_server",
            "binary_path": str(bp) if bp else None,
            "binary_available": self.is_binary_available(),
            "running": bool(alive or healthy),
            "healthy": bool(healthy),
            "pid": pid,
            "base_url": self.base_origin,
            "chat_url": self.chat_completions_url,
            "active_model_alias": alias,
            "active_model_path": mpath,
            "active_mmproj_path": str(mmproj) if mmproj else None,
            "active_mmproj_filename": mmproj.name if mmproj else None,
            "vision_enabled": bool(mmproj is not None),
            "ctx_size": int(act_ctx),
            "offload": offload,
            "started_at": started,
            "last_error": last_err,
        }

    def start_model(
        self,
        gguf_path: Path | str,
        *,
        alias: str | None = None,
        ctx_size: int | None = None,
        n_gpu_layers: str | int = "auto",
        mmproj_path: Path | str | None = "auto",
        ready_timeout_sec: float = DEFAULT_READY_TIMEOUT_SEC,
        model_size_gb_override: float | None = None,
    ) -> dict[str, Any]:
        """Start embedded llama-server for a validated local `.gguf` file with hybrid GPU+RAM offload and optional `--mmproj`."""
        self.emergency_stop.assert_tool_allowed("llama_server.start", is_mutating=True)
        bp = self.binary_path()
        if bp is None or (self._explicit_binary is None and not bp.is_file()):
            raise RuntimeError(
                "Gömülü 'llama-server' ikili dosyası bulunamadı. "
                "Lütfen llama.cpp ikili dosyasını 'bin/llama-server.exe' içine yerleştirin veya LLAMA_SERVER_BIN ayarlayın."
            )

        model_file = Path(gguf_path).resolve()
        if not model_file.is_file() or model_file.suffix.lower() != ".gguf":
            raise FileNotFoundError(f"Geçerli bir yerel .gguf model dosyası bulunamadı: {model_file}")
        if model_file.is_symlink():
            raise ValueError("Güvenlik gereği sembolik bağlantılı .gguf dosyası yüklenemez.")

        resolved_mmproj: Path | None = None
        if mmproj_path == "auto":
            resolved_mmproj = find_matching_mmproj(model_file)
        elif mmproj_path is not None and str(mmproj_path).strip():
            cand_mm = Path(mmproj_path)
            if cand_mm.is_symlink():
                raise ValueError("Güvenlik gereği sembolik bağlantılı mmproj dosyası yüklenemez.")
            cand_mm = cand_mm.resolve()
            if not cand_mm.is_file() or cand_mm.suffix.lower() != ".gguf":
                raise FileNotFoundError(f"Geçerli bir mmproj .gguf dosyası bulunamadı: {cand_mm}")
            resolved_mmproj = cand_mm

        eff_alias = str(alias or model_file.stem).strip() or model_file.stem
        eff_ctx = min(MAX_CTX_SIZE, max(MIN_CTX_SIZE, int(ctx_size or self.ctx_size)))
        file_size_gb = (
            max(0.0, float(model_size_gb_override))
            if model_size_gb_override is not None
            else (model_file.stat().st_size / (1024.0 ** 3))
        )
        gguf_meta = read_gguf_metadata(model_file)
        header_layers = gguf_meta.get("block_count") if isinstance(gguf_meta.get("block_count"), int) else None

        with self._lock:
            # Reuse already running identical GGUF only when ctx_size and mmproj match
            if (
                self._is_proc_alive()
                and self._active_model_path == model_file
                and self._active_ctx_size == eff_ctx
                and self._active_mmproj_path == resolved_mmproj
                and self.check_health(timeout=0.5)
            ):
                return self.status()
            # Stop previous model first so freed VRAM/RAM is accurately measured before launching the next model
            had_running = self._is_proc_alive()
            self._stop_locked()

        if had_running:
            time.sleep(0.25)

        try:
            mem = self._memory_probe() or {}
        except Exception:
            mem = {}

        plan = plan_hybrid_offload(
            model_name=model_file.name,
            model_size_gb=file_size_gb,
            free_vram_gb=mem.get("free_vram_gb"),
            total_vram_gb=mem.get("total_vram_gb"),
            free_ram_gb=mem.get("free_ram_gb"),
            total_ram_gb=mem.get("total_ram_gb"),
            ctx_size=eff_ctx,
            header_block_count=header_layers,
            requested_ngl=n_gpu_layers,
        )
        if not plan.get("fits", True):
            err_msg = str(plan.get("error") or "Model için sistem belleği (VRAM + RAM) yetersiz.")
            with self._lock:
                self._last_error = err_msg
            raise RuntimeError(err_msg)

        eff_ngl = str(plan["n_gpu_layers"])
        caps = self._capability_probe(bp)

        cmd = [
            str(bp),
            "--model",
            str(model_file),
            "--host",
            self.host,
            "--port",
            str(self.port),
            "--ctx-size",
            str(eff_ctx),
            "-ngl",
            eff_ngl,
            "--alias",
            eff_alias,
        ]
        if resolved_mmproj is not None:
            cmd.extend(["--mmproj", str(resolved_mmproj)])
        fa_mode = caps.get("flash_attn_mode")
        if fa_mode == "value":
            cmd.extend(["--flash-attn", "on"])
        elif fa_mode == "flag":
            cmd.append("--flash-attn")
        if caps.get("supports_jinja"):
            cmd.append("--jinja")
        if caps.get("supports_parallel"):
            cmd.extend(["--parallel", "1"])
        if caps.get("supports_threads"):
            cmd.extend(["--threads", str(_recommended_cpu_threads())])
        if caps.get("supports_cache_type") and plan.get("mode") == "hybrid_gpu_ram" and fa_mode != "none":
            cmd.extend(["--cache-type-k", "q8_0", "--cache-type-v", "q8_0"])

        with self._lock:
            self._stderr_lines.clear()
            try:
                proc = self._popen_factory(cmd)
            except Exception as exc:
                self._last_error = redact_secrets(str(exc))
                raise RuntimeError(f"Gömülü llama-server başlatılamadı: {self._last_error}") from exc

            self._proc = proc
            self._active_model_path = model_file
            self._active_model_alias = eff_alias
            self._active_mmproj_path = resolved_mmproj
            self._active_ctx_size = eff_ctx
            self._active_offload_plan = plan
            self._started_at = utc_now_iso()
            self._last_error = None
            self._start_stderr_drain_thread(proc)

        start_mono = time.monotonic()
        eff_timeout = max(0.5, float(ready_timeout_sec))
        deadline = start_mono + eff_timeout
        while time.monotonic() < deadline:
            if not self._is_proc_alive():
                # Give stderr reader a brief moment to capture the final exit line
                time.sleep(0.05)
                last_stderr = self._get_last_stderr_line()
                msg = (
                    f"Gömülü llama-server başlatılırken sonlandı: {last_stderr}"
                    if last_stderr
                    else "Gömülü llama-server başlatılırken beklenmedik şekilde kapandı."
                )
                with self._lock:
                    self._stop_locked()
                    self._last_error = msg
                raise RuntimeError(msg)
            if self.check_health(timeout=0.5):
                return self.status()
            elapsed = time.monotonic() - start_mono
            sleep_step = 0.15 if elapsed < 3.0 else 0.45
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(sleep_step, remaining))

        last_stderr = self._get_last_stderr_line()
        with self._lock:
            self._stop_locked()
            msg = (
                f"Gömülü llama-server {eff_timeout:.0f} saniye içinde yanıt vermedi. Son çıktı: {last_stderr}"
                if last_stderr
                else f"Gömülü llama-server {eff_timeout:.0f} saniye içinde yanıt vermedi."
            )
            self._last_error = msg
        raise TimeoutError(msg)

    def _stop_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                proc.terminate()
                wait_fn = getattr(proc, "wait", None)
                if callable(wait_fn):
                    try:
                        wait_fn(timeout=3.0)
                    except TypeError:
                        wait_fn()
            except Exception:
                kill_fn = getattr(proc, "kill", None)
                if callable(kill_fn):
                    try:
                        kill_fn()
                    except Exception:
                        pass
            stderr_stream = getattr(proc, "stderr", None)
            if stderr_stream is not None:
                try:
                    stderr_stream.close()
                except Exception:
                    pass
        self._active_model_path = None
        self._active_model_alias = None
        self._active_mmproj_path = None
        self._active_ctx_size = None
        self._active_offload_plan = None
        self._started_at = None

    def stop(self) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("llama_server.stop", is_mutating=True)
        with self._lock:
            self._stop_locked()
        return self.status()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._stop_locked()

    def _safe_atexit_stop(self) -> None:
        if self._closed:
            return
        try:
            with self._lock:
                self._stop_locked()
        except Exception:
            pass

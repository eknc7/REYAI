"""Tek-aktif-model garantili LM Studio ModelRouter.

RTX 4060 (8 GB VRAM) sınırında Qwen2.5-Coder-7B-Instruct (~5.1 GB VRAM) ve
Qwen3.5-4B (~5.05 GB VRAM) aynı anda bellekte tutulmaz. Her model geçişinde
önce 'lms unload --all' çalıştırılır, ardından hedef model yüklenir ve
VRAM sınırı doğrulanır.
"""

from __future__ import annotations

import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from llm_interface import DEFAULT_BASE_URL, LLMClient, LMStudioClient

AgentRole = Literal["orchestrator", "coder", "research", "math", "assistant"]

CODER_MODEL_ID = "qwen2.5-coder-7b-instruct"
ASSISTANT_MODEL_ID = "qwen/qwen3.5-4b"
DEFAULT_CONTEXT_LENGTH = 8192
MAX_SAFE_VRAM_MB = 7500
DEFAULT_LMS_EXE = Path.home() / ".lmstudio" / "bin" / "lms.exe"


@dataclass(frozen=True)
class ModelProfile:
    """Bir model için doğrulanmış LM Studio çalıştırma profili."""

    model_id: str
    max_tokens: int
    context_length: int = DEFAULT_CONTEXT_LENGTH


ROLE_PROFILES: dict[AgentRole, ModelProfile] = {
    "orchestrator": ModelProfile(model_id=CODER_MODEL_ID, max_tokens=1024),
    "coder": ModelProfile(model_id=CODER_MODEL_ID, max_tokens=2048),
    "research": ModelProfile(model_id=CODER_MODEL_ID, max_tokens=1536),
    "math": ModelProfile(model_id=CODER_MODEL_ID, max_tokens=1024),
    "assistant": ModelProfile(model_id=ASSISTANT_MODEL_ID, max_tokens=4096),
}


def parse_lms_ps_models(stdout: str) -> list[str]:
    """'lms ps' tablo çıktısından yüklü model kimliklerini çıkarır."""
    if "No models are currently loaded" in stdout:
        return []
    models: list[str] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("IDENTIFIER ") or line.startswith("---"):
            continue
        parts = line.split()
        if parts:
            models.append(parts[0])
    return models


class ModelRouter:
    """Rol bazlı model seçer ve aynı anda en fazla 1 modelin yüklü olmasını sağlar."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 120.0,
        lms_exe: Path | None = None,
        custom_clients: dict[str, LLMClient] | None = None,
        max_vram_mb: int = MAX_SAFE_VRAM_MB,
    ) -> None:
        self.base_url = base_url
        self.timeout = timeout
        self.lms_exe = Path(lms_exe) if lms_exe else DEFAULT_LMS_EXE
        self.custom_clients = dict(custom_clients) if custom_clients else None
        self.max_vram_mb = max_vram_mb
        self._lock = threading.Lock()
        self.loaded_models: set[str] = set()
        self.swap_history: list[dict[str, object]] = []
        self.last_call_meta: dict[str, Any] = {}

    def profile_for_role(self, role: AgentRole) -> ModelProfile:
        if role not in ROLE_PROFILES:
            raise ValueError(f"Geçersiz ajan rolü: {role!r}")
        return ROLE_PROFILES[role]

    def _run_lms(self, args: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.lms_exe), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )

    def get_loaded_models(self) -> list[str]:
        """Gerçek 'lms ps' çıktısından veya test durumundan yüklü modelleri döndürür."""
        if self.custom_clients is not None:
            return sorted(self.loaded_models)
        res = self._run_lms(["ps"], timeout=30)
        if res.returncode != 0:
            return []
        return parse_lms_ps_models(res.stdout)

    @staticmethod
    def get_vram_used_mb() -> int | None:
        """nvidia-smi üzerinden güncel VRAM kullanımını (MiB) okur."""
        try:
            res = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=5,
                check=True,
            )
            return int(res.stdout.strip().splitlines()[0].strip())
        except Exception:
            return None

    def unload_all(self) -> None:
        """Bellekteki tüm modelleri boşaltır."""
        if self.custom_clients is not None:
            self.loaded_models.clear()
            self.swap_history.append({"action": "unload_all", "loaded": []})
            return
        try:
            res = self._run_lms(["unload", "--all"], timeout=60)
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise RuntimeError(f"Modeller boşaltılırken hata oluştu: {exc}") from exc
        if res.returncode != 0:
            raise RuntimeError(f"Modeller boşaltılamadı (kod={res.returncode}): {res.stdout}\n{res.stderr}")
        self.loaded_models.clear()
        self.swap_history.append({"action": "unload_all", "loaded": []})

    def activate_for_role(self, role: AgentRole) -> ModelProfile:
        """Verilen rol için hedef modeli yükler; aynı anda başka model bırakmaz."""
        profile = self.profile_for_role(role)
        target = profile.model_id

        with self._lock:
            if self.custom_clients is not None:
                if self.loaded_models == {target}:
                    return profile
                if self.loaded_models:
                    self.unload_all()
                self.loaded_models = {target}
                self.swap_history.append({"action": "load", "model": target, "loaded": [target]})
                return profile

            current = self.get_loaded_models()
            if current == [target]:
                self.loaded_models = {target}
                return profile

            if current:
                self.unload_all()
                after_unload = self.get_loaded_models()
                if after_unload:
                    raise RuntimeError(
                        f"Önceki modeller boşaltılamadı; tek-model garantisi korunamadı: {after_unload}"
                    )

            try:
                res = self._run_lms(
                    [
                        "load",
                        target,
                        "--gpu",
                        "max",
                        "-c",
                        str(profile.context_length),
                        "--identifier",
                        target,
                        "-y",
                    ],
                    timeout=180,
                )
            except (subprocess.TimeoutExpired, OSError) as exc:
                raise RuntimeError(f"Model yüklenirken zaman aşımı/sistem hatası ({target}): {exc}") from exc
            if res.returncode != 0:
                raise RuntimeError(f"Model yüklenemedi ({target}): {res.stdout}\n{res.stderr}")

            verified = self.get_loaded_models()
            if verified != [target]:
                try:
                    self.unload_all()
                except Exception:
                    pass
                raise RuntimeError(
                    f"Tek-aktif-model doğrulaması başarısız. Beklenen=[{target}], Yüklü={verified}"
                )

            vram_mb = self.get_vram_used_mb()
            if vram_mb is not None and vram_mb > self.max_vram_mb:
                self.unload_all()
                raise RuntimeError(
                    f"VRAM güvenlik sınırı aşıldı ({vram_mb} MiB > {self.max_vram_mb} MiB); model boşaltıldı."
                )

            self.loaded_models = {target}
            self.swap_history.append({"action": "load", "model": target, "vram_mb": vram_mb})
            return profile

    def generate(self, role: AgentRole, prompt: str, system_prompt: str = "") -> str:
        """Rol için uygun tek modeli aktive eder ve yanıt üretir."""
        started = time.perf_counter()
        self.last_call_meta = {}
        profile = self.activate_for_role(role)
        if self.custom_clients is not None:
            client = self.custom_clients.get(profile.model_id)
            if client is None:
                # Yedek olarak herhangi bir ilk test istemcisi varsa
                client = next(iter(self.custom_clients.values()))
            text = client.generate(prompt=prompt, system_prompt=system_prompt)
        else:
            client = LMStudioClient(
                base_url=self.base_url,
                model=profile.model_id,
                timeout=self.timeout,
                max_tokens=profile.max_tokens,
            )
            text = client.generate(prompt=prompt, system_prompt=system_prompt)

        elapsed = round(time.perf_counter() - started, 4)
        usage = getattr(client, "last_usage", None)
        meta: dict[str, Any] = {
            "role": role,
            "model_name": profile.model_id,
            "latency_sec": elapsed,
            "prompt_tokens": usage.get("prompt_tokens") if isinstance(usage, dict) else None,
            "completion_tokens": usage.get("completion_tokens") if isinstance(usage, dict) else None,
            "total_tokens": usage.get("total_tokens") if isinstance(usage, dict) else None,
        }
        self.last_call_meta = meta
        return text

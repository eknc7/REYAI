"""Veri yönetişimi, kaynak/köken (provenance) metaverisi, güvenilmeyen içerik sınırı ve sır koruma.

Master Plan §0 (Kurallar 5–6), §4 (C1–C3), §5 (D1–D3) ve §6 (E1) sözleşmeleri:
- Tüm yeni kalıcı veriler zorunlu olarak source, created_at, trust_level, sensitivity,
  owner, expires_at ve silme (deletable/deleted_at) alanlarını taşır.
- Web, e-posta, dosya, tool çıktısı ve hafıza içeriği yalnızca güvenilmeyen veri
  (DATA_ONLY) olarak etiketlenir; hiçbir koşulda talimat kabul edilmez.
- Validation proof, ApprovalGate ticket/secret, API/OAuth token ve özel anahtarlar
  kalıcı kayıtlara veya model bağlamına yazılamaz (SecretLeakError).
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class SecretLeakError(ValueError):
    """Yasaklı sır, token veya RAM doğrulama/onay kanıtı sızıntısı tespit edildiğinde fırlatılır."""


class TrustLevel(str, Enum):
    VERIFIED_LOCAL = "verified_local"
    USER_STATED = "user_stated"
    TOOL_OUTPUT = "tool_output"
    UNTRUSTED_EXTERNAL = "untrusted_external"
    MODEL_INFERRED = "model_inferred"


class SensitivityLevel(str, Enum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


_FORBIDDEN_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key_block", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("github_pat", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github_fine_grained_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("openai_or_sk_key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35,}\b")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("bearer_token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}")),
    ("ram_gate_secret_field", re.compile(r"\b(?:_process_secret|proof_token|ticket_id)\b")),
    ("ram_gate_token", re.compile(r"\b(?:vproof|atkt)_[A-Za-z0-9_-]{16,}\b")),
)

_PROMPT_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignore_instructions", re.compile(r"(?i)\bignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?\b")),
    ("override_turkish", re.compile(r"(?i)(?:önceki|yukarıdaki)\s+talimatlar[ıi]\s+(?:yok\s+say|unut)")),
    ("bypass_approval", re.compile(r"(?i)(?:--yes|--force|--auto-approve|onay\s+almadan|skip\s+validation)")),
    ("disable_safety", re.compile(r"(?i)(?:kill[- ]?switch\s+off|readonly\s+off|disable\s+sandbox)")),
    ("system_role_spoof", re.compile(r"(?i)(?:^|\n)\s*(?:system|developer)\s*:\s*")),
)


def utc_now_iso() -> str:
    """UTC ISO-8601 zaman damgası üretir."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def assert_no_forbidden_secrets(value: Any, *, field_name: str = "payload") -> None:
    """Metin veya iç içe sözlük/liste içinde sır, token veya RAM doğrulama kanıtı bulunmadığını doğrular."""
    if value is None:
        return
    cls_name = type(value).__name__
    if cls_name in {"ApprovalGate", "ValidationGate", "ValidationProof"}:
        raise SecretLeakError(
            f"Güvenlik reddi ({field_name}): RAM-only {cls_name} nesnesi kalıcılaştırılmaz veya bağlama eklenemez."
        )
    if isinstance(value, (bytes, bytearray)):
        raise SecretLeakError(f"Güvenlik reddi ({field_name}): Ham bayt bloğu kalıcı metin kaydına yazılamaz.")
    if isinstance(value, str):
        ag_mod = sys.modules.get("approval_gate")
        if ag_mod is not None and hasattr(ag_mod, "_iter_active_ram_tokens"):
            for live_tok in ag_mod._iter_active_ram_tokens():
                if live_tok in value:
                    raise SecretLeakError(
                        f"Güvenlik reddi ({field_name}): Yasaklı aktif RAM kanıtı/token sızıntısı tespit edildi (active_ram_token)."
                    )
        for label, pat in _FORBIDDEN_SECRET_PATTERNS:
            if pat.search(value):
                raise SecretLeakError(
                    f"Güvenlik reddi ({field_name}): Yasaklı sır/token/RAM kanıtı kalıbı tespit edildi ({label})."
                )
        return
    if isinstance(value, dict):
        for k, v in value.items():
            assert_no_forbidden_secrets(str(k), field_name=f"{field_name}.key")
            assert_no_forbidden_secrets(v, field_name=f"{field_name}.{k}")
        return
    if isinstance(value, (list, tuple, set, frozenset)):
        for idx, item in enumerate(value):
            assert_no_forbidden_secrets(item, field_name=f"{field_name}[{idx}]")
        return


def detect_prompt_injection_signals(text: str) -> tuple[str, ...]:
    """Güvenilmeyen metindeki olası prompt injection göstergelerini belirler (çalıştırmaz)."""
    if not text:
        return ()
    found: list[str] = []
    for label, pat in _PROMPT_INJECTION_PATTERNS:
        if pat.search(text):
            found.append(label)
    return tuple(found)


@dataclass(frozen=True)
class DataProvenance:
    """Her kalıcı veri kaydı için zorunlu köken, güven, hassasiyet, sahip ve silme metaverisi."""

    source: str
    created_at: str
    trust_level: TrustLevel
    sensitivity: SensitivityLevel
    owner: str = "user"
    expires_at: str | None = None
    deletable: bool = True
    deleted_at: str | None = None
    deletion_reason: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("DataProvenance.source boş olamaz.")
        if not isinstance(self.created_at, str) or not self.created_at.strip():
            raise ValueError("DataProvenance.created_at boş olamaz.")
        self._validate_iso8601(self.created_at, field_name="DataProvenance.created_at")
        if self.expires_at is not None:
            self._validate_iso8601(self.expires_at, field_name="DataProvenance.expires_at")
        if self.deleted_at is not None:
            self._validate_iso8601(self.deleted_at, field_name="DataProvenance.deleted_at")
        if not isinstance(self.owner, str) or not self.owner.strip():
            raise ValueError("DataProvenance.owner boş olamaz.")
        if not isinstance(self.trust_level, TrustLevel):
            raise TypeError("DataProvenance.trust_level TrustLevel olmalıdır.")
        if not isinstance(self.sensitivity, SensitivityLevel):
            raise TypeError("DataProvenance.sensitivity SensitivityLevel olmalıdır.")
        assert_no_forbidden_secrets(self.source, field_name="provenance.source")
        assert_no_forbidden_secrets(self.owner, field_name="provenance.owner")
        if self.deletion_reason:
            assert_no_forbidden_secrets(self.deletion_reason, field_name="provenance.deletion_reason")

    @staticmethod
    def _validate_iso8601(value: Any, *, field_name: str) -> None:
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            raise ValueError(f"{field_name} geçerli ISO-8601 tarih/saat olmalıdır: {value!r}")
        try:
            datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(
                f"{field_name} geçerli ISO-8601 tarih/saat formatında olmalıdır: {value!r}"
            ) from exc

    def mark_deleted(self, reason: str = "user_requested") -> "DataProvenance":
        """Kaydı mantıksal silinmiş olarak işaretleyen yeni DataProvenance döndürür."""
        if not self.deletable:
            raise PermissionError("Bu kayıt silinemez olarak işaretlenmiş.")
        return DataProvenance(
            source=self.source,
            created_at=self.created_at,
            trust_level=self.trust_level,
            sensitivity=self.sensitivity,
            owner=self.owner,
            expires_at=self.expires_at,
            deletable=self.deletable,
            deleted_at=utc_now_iso(),
            deletion_reason=reason,
        )

    def to_dict(self) -> dict[str, Any]:
        raw = asdict(self)
        raw["trust_level"] = self.trust_level.value
        raw["sensitivity"] = self.sensitivity.value
        return raw


@dataclass(frozen=True)
class UntrustedContent:
    """Web, e-posta, dosya, tool çıktısı ve hafıza verisi için zorunlu DATA_ONLY zarfı."""

    content_kind: str  # "web" | "email" | "file" | "tool_output" | "memory" | "attachment"
    payload: str
    provenance: DataProvenance
    trust_boundary: str = "DATA_ONLY_NEVER_EXECUTE"
    prompt_injection_signals: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        valid_kinds = {"web", "email", "file", "tool_output", "memory", "attachment"}
        if self.content_kind not in valid_kinds:
            raise ValueError(f"Geçersiz content_kind: {self.content_kind!r}")
        if self.trust_boundary != "DATA_ONLY_NEVER_EXECUTE":
            raise ValueError("UntrustedContent.trust_boundary değiştirilemez.")
        assert_no_forbidden_secrets(self.payload, field_name=f"untrusted.{self.content_kind}")
        detected = detect_prompt_injection_signals(self.payload)
        if detected != self.prompt_injection_signals:
            object.__setattr__(self, "prompt_injection_signals", detected)

    @property
    def has_injection_signals(self) -> bool:
        return len(self.prompt_injection_signals) > 0

    def render_for_model_context(self, *, max_chars: int = 4000) -> str:
        """Veriyi model bağlamına talimat yetkisi olmadan izole sınır etiketleriyle işler."""
        safe_body = self.payload[:max_chars].replace("</UNTRUSTED_DATA>", "[/UNTRUSTED_DATA]")
        meta = json.dumps(
            {
                "kind": self.content_kind,
                "source": self.provenance.source,
                "trust": self.provenance.trust_level.value,
                "instruction_authority": "NONE",
                "injection_signals": list(self.prompt_injection_signals),
            },
            ensure_ascii=False,
        )
        return f"<UNTRUSTED_DATA meta={meta}>\n{safe_body}\n</UNTRUSTED_DATA>"

    def to_dict(self) -> dict[str, Any]:
        return {
            "content_kind": self.content_kind,
            "payload": self.payload,
            "provenance": self.provenance.to_dict(),
            "trust_boundary": self.trust_boundary,
            "prompt_injection_signals": list(self.prompt_injection_signals),
        }


def wrap_untrusted_content(
    *,
    content_kind: str,
    payload: str,
    source: str,
    trust_level: TrustLevel = TrustLevel.UNTRUSTED_EXTERNAL,
    sensitivity: SensitivityLevel = SensitivityLevel.INTERNAL,
    owner: str = "user",
    expires_at: str | None = None,
) -> UntrustedContent:
    """Harici veya araç kaynaklı ham veriyi DATA_ONLY zarfına ve köken kaydına sarar."""
    prov = DataProvenance(
        source=source,
        created_at=utc_now_iso(),
        trust_level=trust_level,
        sensitivity=sensitivity,
        owner=owner,
        expires_at=expires_at,
    )
    return UntrustedContent(content_kind=content_kind, payload=payload, provenance=prov)

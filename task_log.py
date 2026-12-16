"""Görev ve komut geçmişi JSONL günlük modülü."""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

TaskStatus = Literal["başarılı", "reddedildi", "iptal", "hata"]
VALID_STATUSES: frozenset[str] = frozenset({"başarılı", "reddedildi", "iptal", "hata"})
DEFAULT_LOG_PATH = Path(__file__).resolve().parent / "logs" / "tasks.jsonl"

_SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bwhsec_[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._-]{8,}", re.IGNORECASE),
    re.compile(
        r"(?i)\b(api[_-]?key|x-api-key|x-goog-api-key|access[_-]?token|refresh[_-]?token|client[_-]?secret|private[_-]?key|token|secret|password|webhook[_-]?secret)\b\s*[:=]\s*['\"]?([^\s'\",;]{6,})"
    ),
)
_CONN_STRING_RE = re.compile(
    r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|rediss|amqp|amqps|mssql|sqlserver)://[^\s'\"<>]+",
    re.IGNORECASE,
)
_ODBC_CRED_RE = re.compile(r"(?i)\b(pwd|password|user\s*id|uid)\s*=\s*[^;'\s\"]+")

_PEM_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"
)
_GH_CLASSIC_TOKEN_RE = re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{12,}\b")
_GH_FINE_GRAINED_PAT_RE = re.compile(r"\bgithub_pat_[A-Za-z0-9_]{12,}\b")
_AWS_ACCESS_KEY_RE = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_GEMINI_API_KEY_RE = re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")
_JWT_TOKEN_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
_RAM_PROOF_KV_RE = re.compile(
    r"(?i)['\"]?\b(?:proof_token|ticket_id|_process_secret)\b['\"]?\s*[:=]\s*['\"]?[^\s'\",;}\]]+['\"]?"
)
_RAM_PROOF_IDENT_RE = re.compile(r"(?i)\b(?:proof_token|ticket_id|_process_secret)\b")
_RAM_PROOF_TOKEN_RE = re.compile(r"\b(?:vproof|atkt)_[A-Za-z0-9_-]{16,}\b")


def redact_secrets(text: str) -> str:
    """Log satırlarına yanlışlıkla sızabilecek anahtar/parola/token/RAM kanıtı değerlerini maskeler."""
    redacted = text
    ag_mod = sys.modules.get("approval_gate")
    if ag_mod is not None and hasattr(ag_mod, "_iter_active_ram_tokens"):
        for live_tok in ag_mod._iter_active_ram_tokens():
            if live_tok in redacted:
                redacted = redacted.replace(live_tok, "[REDACTED_RAM_PROOF]")
    redacted = _PEM_PRIVATE_KEY_RE.sub("[REDACTED_PRIVATE_KEY]", redacted)
    redacted = _GH_CLASSIC_TOKEN_RE.sub("[REDACTED_GH_TOKEN]", redacted)
    redacted = _GH_FINE_GRAINED_PAT_RE.sub("[REDACTED_GH_PAT]", redacted)
    redacted = _AWS_ACCESS_KEY_RE.sub("[REDACTED_AWS_KEY]", redacted)
    redacted = _GEMINI_API_KEY_RE.sub("[REDACTED_GOOGLE_KEY]", redacted)
    redacted = _JWT_TOKEN_RE.sub("[REDACTED_JWT]", redacted)
    redacted = _RAM_PROOF_TOKEN_RE.sub("[REDACTED_RAM_PROOF]", redacted)
    redacted = _RAM_PROOF_KV_RE.sub("[REDACTED_RAM_PROOF]", redacted)
    redacted = _RAM_PROOF_IDENT_RE.sub("[REDACTED_RAM_PROOF]", redacted)
    redacted = _CONN_STRING_RE.sub("[REDACTED_CONNECTION_STRING]", redacted)
    redacted = _ODBC_CRED_RE.sub(lambda m: f"{m.group(1)}=[REDACTED]", redacted)
    redacted = _SECRET_PATTERNS[0].sub("[REDACTED_KEY]", redacted)
    redacted = _SECRET_PATTERNS[1].sub("[REDACTED_WEBHOOK_SECRET]", redacted)
    redacted = _SECRET_PATTERNS[2].sub("Bearer [REDACTED]", redacted)
    redacted = _SECRET_PATTERNS[3].sub(lambda m: f"{m.group(1)}=[REDACTED]", redacted)
    return redacted


class TaskLogger:
    """Her komutu zaman damgası, komut ve sonuç ile JSONL dosyasına kaydeder."""

    def __init__(self, log_path: Path | None = None) -> None:
        self.log_path = Path(log_path) if log_path else DEFAULT_LOG_PATH

    def log(
        self,
        command: str,
        status: TaskStatus,
        detail: str = "",
        *,
        owner_id: str | None = None,
    ) -> dict[str, str]:
        """Tek bir komut kaydını logs/tasks.jsonl dosyasına ekler."""
        if status not in VALID_STATUSES:
            raise ValueError(f"Geçersiz durum '{status}'. Beklenen: {sorted(VALID_STATUSES)}")
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        entry: dict[str, str] = {
            "timestamp": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "command": redact_secrets(command),
            "status": status,
        }
        if detail:
            entry["detail"] = redact_secrets(detail)
        if owner_id is not None and str(owner_id).strip():
            entry["owner_id"] = str(owner_id).strip()[:80]
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def read_history(self, limit: int = 20) -> list[dict[str, str]]:
        """Kayıtlı son N görev satırını döndürür."""
        if limit <= 0 or not self.log_path.exists():
            return []
        lines = self.log_path.read_text(encoding="utf-8").splitlines()
        entries: list[dict[str, str]] = []
        for raw in lines[-limit:]:
            stripped = raw.strip()
            if stripped:
                entries.append(json.loads(stripped))
        return entries

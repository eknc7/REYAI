"""Faz B — Global Acil Durdurma (Kill Switch) ve Salt-Okunur Mod denetleyicisi.

Master Plan §11.2 güvenlik garantileri:
- Global kill switch etkinleştiğinde tüm yeni araç/ajan/yazma çağrıları fail-closed
  engellenir ve süreç RAM'indeki tüm ApprovalGate/ValidationGate fişleri anında
  toplu olarak iptal edilir (`revoke_all`).
- Salt-okunur mod etkinleştiğinde R0 okuma/gözlem işlemleri sürerken tüm R2+ dosya
  yazma, değiştirme, geri alma ve uygulama işlemleri engellenir.
- Kill switch veya salt-okunur mod hiçbir zaman LLM/router tarafından kapatılamaz;
  kapatma yalnızca açık insan onayıyla (`confirm_user=True`) mümkündür.
- Durum anlık görüntüleri sır/token içermez.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from permissions import AccessDeniedError

_FORBIDDEN_RESET_ACTORS = frozenset(
    {"fatih", "smyral", "phalyon", "neon", "hydrogen", "carbon", "reviewer", "agent", "llm", "router", "skill"}
)


class EmergencyStopError(AccessDeniedError):
    """Global acil durdurma (kill switch) etkin olduğu için işlem reddedildiğinde fırlatılır."""


class ReadOnlyModeError(EmergencyStopError):
    """Sistem salt-okunur modda olduğu için değiştirici işlem reddedildiğinde fırlatılır."""


@dataclass(frozen=True)
class EmergencyStateSnapshot:
    """Acil durdurma ve salt-okunur modun sırsız, salt-okunur durum özeti."""

    kill_switch_active: bool
    read_only_mode: bool
    reason: str
    activated_at: str | None
    activated_by: str | None


class EmergencyStopController:
    """Thread-safe süreç içi ve isteğe bağlı kalıcı acil durdurma (kill switch) ve salt-okunur mod yöneticisi."""

    def __init__(self, *, state_path: Path | None = None) -> None:
        self._lock = threading.RLock()
        self._state_path = Path(state_path) if state_path is not None else None
        self._kill_switch_active = False
        self._read_only_mode = False
        self._reason = ""
        self._activated_at: str | None = None
        self._activated_by: str | None = None
        self._revokers: list[Callable[[], Any]] = []
        self._audit_log: list[dict[str, Any]] = []
        if self._state_path is not None:
            self._load_state_unlocked()

    def _load_state_unlocked(self) -> None:
        assert self._state_path is not None
        if not self._state_path.exists():
            return
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("EmergencyStop state must be a JSON object")
            self._kill_switch_active = bool(raw.get("kill_switch_active", False))
            self._read_only_mode = bool(raw.get("read_only_mode", False))
            self._reason = str(raw.get("reason") or "")[:300]
            act_at = raw.get("activated_at")
            self._activated_at = str(act_at) if act_at else None
            act_by = raw.get("activated_by")
            self._activated_by = str(act_by)[:80] if act_by else None
            raw_log = raw.get("audit_log")
            if isinstance(raw_log, list):
                self._audit_log = [e for e in raw_log[-500:] if isinstance(e, dict)]
        except Exception:
            # Fail-closed on corrupt/unreadable emergency stop state
            self._kill_switch_active = True
            self._reason = "Corrupt emergency stop state (fail-closed)"
            self._activated_at = datetime.now(timezone.utc).isoformat()
            self._activated_by = "system_fail_closed"

    def _persist_state_unlocked(self) -> None:
        if self._state_path is None:
            return
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "kill_switch_active": self._kill_switch_active,
            "read_only_mode": self._read_only_mode,
            "reason": self._reason,
            "activated_at": self._activated_at,
            "activated_by": self._activated_by,
            "audit_log": self._audit_log[-500:],
        }
        tmp_path = self._state_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp_path.replace(self._state_path)

    def _append_audit_unlocked(self, event: str, *, actor: str, reason: str = "") -> None:
        self._audit_log.append(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "event": event,
                "actor": str(actor)[:80],
                "reason": str(reason)[:300],
            }
        )
        if len(self._audit_log) > 500:
            self._audit_log = self._audit_log[-500:]

    def get_audit_log(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._audit_log)

    def register_revoker(self, callback: Callable[[], Any]) -> None:
        """Kill switch etkinleştiğinde otomatik çağrılacak iptal geri çağrısı kaydeder."""
        if not callable(callback):
            raise TypeError("Revoker callback callable olmalıdır.")
        with self._lock:
            if callback not in self._revokers:
                self._revokers.append(callback)

    def _run_revokers(self) -> None:
        with self._lock:
            callbacks = list(self._revokers)
        for cb in callbacks:
            try:
                cb()
            except Exception as exc:
                with self._lock:
                    self._append_audit_unlocked("revoker_error", actor="system", reason=type(exc).__name__)
                    self._persist_state_unlocked()

    @staticmethod
    def _validate_human_reset_actor(actor: str) -> str:
        clean = str(actor or "").strip()
        low = clean.lower()
        if not clean or low in _FORBIDDEN_RESET_ACTORS or low.startswith("agent:"):
            raise EmergencyStopError(
                f"Güvenlik reddi: Ajan veya otomatik aktör ('{clean}') acil durdurma/salt-okunur modu kapatamaz."
            )
        return clean[:80]

    @property
    def is_kill_switch_active(self) -> bool:
        with self._lock:
            return self._kill_switch_active

    @property
    def is_read_only_mode(self) -> bool:
        with self._lock:
            return self._read_only_mode

    def snapshot(self) -> EmergencyStateSnapshot:
        with self._lock:
            return EmergencyStateSnapshot(
                kill_switch_active=self._kill_switch_active,
                read_only_mode=self._read_only_mode,
                reason=self._reason,
                activated_at=self._activated_at,
                activated_by=self._activated_by,
            )

    @staticmethod
    def _revoke_gates(
        approval_gate: Any | None = None,
        validation_gate: Any | None = None,
    ) -> tuple[int, int]:
        revoked_approvals = 0
        revoked_validations = 0
        if approval_gate is not None and hasattr(approval_gate, "revoke_all"):
            revoked_approvals = int(approval_gate.revoke_all())
        if validation_gate is not None and hasattr(validation_gate, "revoke_all"):
            revoked_validations = int(validation_gate.revoke_all())
        return revoked_approvals, revoked_validations

    def activate_kill_switch(
        self,
        reason: str = "Kullanıcı tarafından acil durdurma etkinleştirildi.",
        *,
        activated_by: str = "user",
        approval_gate: Any | None = None,
        validation_gate: Any | None = None,
    ) -> dict[str, Any]:
        """Global kill switch'i açar ve tüm RAM onay/doğrulama fişlerini toplu iptal eder."""
        clean_reason = str(reason or "Acil durdurma etkinleştirildi.").strip()[:300]
        clean_actor = str(activated_by or "user").strip()[:80]
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._kill_switch_active = True
            self._reason = clean_reason
            self._activated_at = now
            self._activated_by = clean_actor
            self._append_audit_unlocked("kill_switch_activated", actor=clean_actor, reason=clean_reason)
            self._persist_state_unlocked()
            snap = self.snapshot()
        revoked_approvals, revoked_validations = self._revoke_gates(
            approval_gate=approval_gate,
            validation_gate=validation_gate,
        )
        self._run_revokers()
        return {
            "snapshot": snap,
            "revoked_approvals": revoked_approvals,
            "revoked_validations": revoked_validations,
        }

    def reset_kill_switch(self, *, confirm_user: bool = False, actor: str = "user") -> EmergencyStateSnapshot:
        """Kill switch'i yalnızca açık insan doğrulamasıyla (confirm_user=True) kapatır."""
        if not confirm_user:
            raise EmergencyStopError(
                "Güvenlik reddi: Acil durdurma (kill switch) açık kullanıcı onayı olmadan kapatılamaz."
            )
        clean_actor = self._validate_human_reset_actor(actor)
        with self._lock:
            self._kill_switch_active = False
            self._append_audit_unlocked("kill_switch_reset", actor=clean_actor, reason="user_confirmed")
            if not self._read_only_mode:
                self._reason = ""
                self._activated_at = None
                self._activated_by = None
            self._persist_state_unlocked()
            return self.snapshot()

    def enable_read_only_mode(
        self,
        reason: str = "Salt-okunur mod etkinleştirildi.",
        *,
        activated_by: str = "user",
        approval_gate: Any | None = None,
        validation_gate: Any | None = None,
    ) -> dict[str, Any]:
        """Salt-okunur modu etkinleştirir ve bekleyen tüm RAM onay/doğrulama fişlerini iptal eder."""
        clean_reason = str(reason or "Salt-okunur mod etkin.").strip()[:300]
        clean_actor = str(activated_by or "user").strip()[:80]
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._read_only_mode = True
            if not self._kill_switch_active:
                self._reason = clean_reason
                self._activated_at = now
                self._activated_by = clean_actor
            self._append_audit_unlocked("read_only_enabled", actor=clean_actor, reason=clean_reason)
            self._persist_state_unlocked()
            snap = self.snapshot()
        revoked_approvals, revoked_validations = self._revoke_gates(
            approval_gate=approval_gate,
            validation_gate=validation_gate,
        )
        return {
            "snapshot": snap,
            "revoked_approvals": revoked_approvals,
            "revoked_validations": revoked_validations,
        }

    def disable_read_only_mode(self, *, confirm_user: bool = False, actor: str = "user") -> EmergencyStateSnapshot:
        """Salt-okunur modu yalnızca açık insan doğrulamasıyla (confirm_user=True) kapatır."""
        if not confirm_user:
            raise ReadOnlyModeError(
                "Güvenlik reddi: Salt-okunur mod açık kullanıcı onayı olmadan kapatılamaz."
            )
        clean_actor = self._validate_human_reset_actor(actor)
        with self._lock:
            self._read_only_mode = False
            self._append_audit_unlocked("read_only_disabled", actor=clean_actor, reason="user_confirmed")
            if not self._kill_switch_active:
                self._reason = ""
                self._activated_at = None
                self._activated_by = None
            self._persist_state_unlocked()
            return self.snapshot()

    def assert_tool_allowed(self, action: str, *, is_mutating: bool = False) -> None:
        """Kill switch veya salt-okunur mod aktifse işlemi fail-closed reddeder."""
        with self._lock:
            if self._kill_switch_active:
                detail = f" ({self._reason})" if self._reason else ""
                raise EmergencyStopError(
                    f"Acil durdurma (kill switch) etkin: '{action}' işlemi engellendi{detail}."
                )
            if is_mutating and self._read_only_mode:
                detail = f" ({self._reason})" if self._reason else ""
                raise ReadOnlyModeError(
                    f"Salt-okunur mod etkin: '{action}' değiştirici işlemi engellendi{detail}."
                )

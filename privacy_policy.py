"""Central Privacy Policy Engine: 3 Operating Modes, 5-Tier Data Classification & HMAC-Signed Egress Consents."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from data_governance import SecretLeakError, SensitivityLevel, assert_no_forbidden_secrets, utc_now_iso
from task_log import redact_secrets


class OperatingMode(str, Enum):
    LOCAL = "LOCAL"
    HYBRID = "HYBRID"
    CLOUD_PRIORITY = "CLOUD_PRIORITY"


class DataClass(str, Enum):
    GENERAL = "GENERAL"
    NORMAL_PROJECT = "NORMAL_PROJECT"
    PRIVATE_USER = "PRIVATE_USER"
    SENSITIVE = "SENSITIVE"
    CREDENTIALS_AND_SECRETS = "CREDENTIALS_AND_SECRETS"


_DATA_CLASS_RANK: dict[DataClass, int] = {
    DataClass.GENERAL: 0,
    DataClass.NORMAL_PROJECT: 1,
    DataClass.PRIVATE_USER: 2,
    DataClass.SENSITIVE: 3,
    DataClass.CREDENTIALS_AND_SECRETS: 4,
}

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"\b(?:\+?\d{1,3}[\s-]?)?(?:\(?\d{3}\)?[\s-]?)\d{3}[\s-]?\d{4}\b")
_TC_OR_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_TC_KIMLIK_RE = re.compile(r"\b[1-9]\d{10}\b")
_TR_IBAN_RE = re.compile(r"\bTR\d{24}\b", re.IGNORECASE)

_CONSENT_HMAC_KEY: bytes = secrets.token_bytes(32)


def _is_valid_tc_kimlik(digits: str) -> bool:
    if len(digits) != 11 or not digits.isdigit() or digits[0] == "0":
        return False
    nums = [int(ch) for ch in digits]
    d10 = ((sum(nums[0:9:2]) * 7) - sum(nums[1:8:2])) % 10
    if d10 != nums[9]:
        return False
    d11 = sum(nums[:10]) % 10
    return d11 == nums[10]


def _has_pii(text: str) -> bool:
    if _EMAIL_RE.search(text) or _PHONE_RE.search(text) or _TC_OR_SSN_RE.search(text) or _TR_IBAN_RE.search(text):
        return True
    for m in _TC_KIMLIK_RE.finditer(text):
        if _is_valid_tc_kimlik(m.group(0)):
            return True
    return False


def _sign_consent_fields(
    *,
    consent_id: str,
    task_id: str,
    provider: str,
    data_class: DataClass,
    model: str | None,
    payload_sha256: str | None,
    scope: str | None,
    expires_at: str,
    approved_by: str,
    single_use: bool,
) -> str:
    canonical = (
        f"{consent_id}|{task_id}|{provider}|{data_class.value}|"
        f"{model or ''}|{payload_sha256 or ''}|{scope or ''}|"
        f"{expires_at}|{approved_by}|{int(bool(single_use))}"
    ).encode("utf-8")
    return hmac.new(_CONSENT_HMAC_KEY, canonical, hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class EgressConsent:
    """Task-scoped, provider-scoped, data-class-scoped, time-limited, HMAC-signed cloud egress approval."""

    consent_id: str
    task_id: str
    provider: str
    data_class: DataClass
    expires_at: str
    approved_by: str = "user"
    model: str | None = None
    payload_sha256: str | None = None
    scope: str | None = None
    single_use: bool = True
    signature: str = ""

    @classmethod
    def issue(
        cls,
        *,
        task_id: str,
        provider: str,
        data_class: DataClass,
        ttl_seconds: int = 300,
        approved_by: str = "user",
        model: str | None = None,
        payload_sha256: str | None = None,
        scope: str | None = None,
        single_use: bool = True,
    ) -> "EgressConsent":
        if data_class == DataClass.CREDENTIALS_AND_SECRETS:
            raise SecretLeakError("CREDENTIALS_AND_SECRETS can never be approved for cloud egress.")
        clean_cid = f"egress-{uuid.uuid4().hex[:10]}"
        clean_prov = provider.strip().lower()
        clean_model = model.strip() if model else None
        clean_hash = payload_sha256.strip().lower() if payload_sha256 else None
        clean_scope = scope.strip() if scope else None
        exp = (datetime.now(timezone.utc) + timedelta(seconds=max(1, int(ttl_seconds)))).isoformat(
            timespec="seconds"
        )
        sig = _sign_consent_fields(
            consent_id=clean_cid,
            task_id=task_id,
            provider=clean_prov,
            data_class=data_class,
            model=clean_model,
            payload_sha256=clean_hash,
            scope=clean_scope,
            expires_at=exp,
            approved_by=approved_by,
            single_use=single_use,
        )
        return cls(
            consent_id=clean_cid,
            task_id=task_id,
            provider=clean_prov,
            data_class=data_class,
            expires_at=exp,
            approved_by=approved_by,
            model=clean_model,
            payload_sha256=clean_hash,
            scope=clean_scope,
            single_use=bool(single_use),
            signature=sig,
        )

    def verify_signature(self) -> bool:
        if not self.signature:
            return False
        expected = _sign_consent_fields(
            consent_id=self.consent_id,
            task_id=self.task_id,
            provider=self.provider.strip().lower(),
            data_class=self.data_class,
            model=self.model,
            payload_sha256=self.payload_sha256,
            scope=self.scope,
            expires_at=self.expires_at,
            approved_by=self.approved_by,
            single_use=self.single_use,
        )
        return hmac.compare_digest(self.signature, expected)

    def is_valid_for(
        self,
        *,
        task_id: str,
        provider: str,
        data_class: DataClass,
        model: str | None = None,
        payload_sha256: str | None = None,
        scope: str | None = None,
    ) -> bool:
        if not self.verify_signature():
            return False
        if self.task_id != task_id or self.provider != provider.strip().lower():
            return False
        if self.data_class != data_class:
            return False
        if self.model is not None and model is not None and self.model != model.strip():
            return False
        if self.model is not None and model is None:
            return False
        if self.payload_sha256 is not None:
            if payload_sha256 is None or self.payload_sha256 != payload_sha256.strip().lower():
                return False
        if self.scope is not None:
            if scope is None or self.scope != scope.strip():
                return False
        try:
            exp_dt = datetime.fromisoformat(self.expires_at)
        except ValueError:
            return False
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) < exp_dt


@dataclass(frozen=True)
class EgressPreview:
    """Pre-transfer inspection summary shown before any cloud egress."""

    task_id: str
    target_provider: str
    data_class: DataClass
    original_chars: int
    sanitized_chars: int
    pii_redacted_count: int
    estimated_cost_usd: float | None
    summary: str


@dataclass(frozen=True)
class EgressDecision:
    allowed: bool
    mode: OperatingMode
    data_class: DataClass
    reason: str
    requires_user_consent: bool = False


class PrivacyPolicyEngine:
    """Fail-closed privacy & operating-mode governor for all local/cloud data flows."""

    def __init__(
        self,
        initial_mode: OperatingMode = OperatingMode.LOCAL,
        *,
        emergency_stop: Any | None = None,
        state_path: Path | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._mode = initial_mode
        self._emergency_stop = emergency_stop
        self._state_path = Path(state_path) if state_path is not None else None
        self._audit_log: list[dict[str, Any]] = []
        self._active_consents: set[str] = set()
        self._consumed_consents: set[str] = set()
        self._revoked_consents: set[str] = set()
        if self._emergency_stop is not None and hasattr(self._emergency_stop, "register_revoker"):
            self._emergency_stop.register_revoker(self.revoke_all_consents)

    @property
    def mode(self) -> OperatingMode:
        with self._lock:
            return self._mode

    def _append_audit_unlocked(self, entry: dict[str, Any]) -> None:
        self._audit_log.append(entry)
        if len(self._audit_log) > 1000:
            self._audit_log = self._audit_log[-1000:]
        if self._state_path is not None:
            try:
                self._state_path.parent.mkdir(parents=True, exist_ok=True)
                with self._state_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except OSError:
                pass

    def set_mode(self, new_mode: OperatingMode, *, confirm_user: bool = False) -> OperatingMode:
        if self._emergency_stop is not None:
            self._emergency_stop.assert_tool_allowed("privacy.set_mode", is_mutating=True)
        if new_mode != OperatingMode.LOCAL and not confirm_user:
            raise PermissionError(
                f"Switching to {new_mode.value} requires explicit user confirmation (confirm_user=True)."
            )
        with self._lock:
            prev = self._mode
            self._mode = new_mode
            self._append_audit_unlocked(
                {
                    "timestamp": utc_now_iso(),
                    "event": "mode_change",
                    "from": prev.value,
                    "to": new_mode.value,
                }
            )
            return self._mode

    def issue_consent(
        self,
        *,
        task_id: str,
        provider: str,
        data_class: DataClass,
        ttl_seconds: int = 300,
        approved_by: str = "user",
        model: str | None = None,
        payload_sha256: str | None = None,
        scope: str | None = None,
        single_use: bool = True,
    ) -> EgressConsent:
        consent = EgressConsent.issue(
            task_id=task_id,
            provider=provider,
            data_class=data_class,
            ttl_seconds=ttl_seconds,
            approved_by=approved_by,
            model=model,
            payload_sha256=payload_sha256,
            scope=scope,
            single_use=single_use,
        )
        with self._lock:
            self._active_consents.add(consent.consent_id)
        return consent

    def revoke_consent(self, consent_id: str) -> bool:
        with self._lock:
            self._revoked_consents.add(consent_id)
            existed = consent_id in self._active_consents
            self._active_consents.discard(consent_id)
            self._append_audit_unlocked(
                {"timestamp": utc_now_iso(), "event": "consent_revoked", "consent_id": consent_id}
            )
            return existed

    def revoke_all_consents(self) -> int:
        with self._lock:
            count = len(self._active_consents)
            self._revoked_consents.update(self._active_consents)
            self._active_consents.clear()
            self._append_audit_unlocked(
                {"timestamp": utc_now_iso(), "event": "all_consents_revoked", "count": count}
            )
            return count

    @staticmethod
    def classify_data(
        text: str,
        *,
        declared_class: DataClass | None = None,
        sensitivity: SensitivityLevel | None = None,
    ) -> DataClass:
        try:
            assert_no_forbidden_secrets(text, field_name="privacy_classify")
        except SecretLeakError:
            return DataClass.CREDENTIALS_AND_SECRETS

        detected_floor: DataClass | None = DataClass.PRIVATE_USER if _has_pii(text) else None

        candidate: DataClass
        if declared_class is not None:
            candidate = declared_class
        elif sensitivity is not None:
            mapping = {
                SensitivityLevel.PUBLIC: DataClass.GENERAL,
                SensitivityLevel.INTERNAL: DataClass.NORMAL_PROJECT,
                SensitivityLevel.CONFIDENTIAL: DataClass.PRIVATE_USER,
                SensitivityLevel.RESTRICTED: DataClass.SENSITIVE,
            }
            candidate = mapping.get(sensitivity, DataClass.SENSITIVE)
        else:
            # Fail-closed default when classification is unknown
            candidate = DataClass.SENSITIVE

        if detected_floor is not None and _DATA_CLASS_RANK[detected_floor] > _DATA_CLASS_RANK[candidate]:
            return detected_floor
        return candidate

    def prepare_cloud_payload(
        self,
        text: str,
        *,
        task_id: str,
        target_provider: str,
        data_class: DataClass,
        estimated_cost_usd: float | None = None,
    ) -> tuple[str, EgressPreview]:
        assert_no_forbidden_secrets(text, field_name="cloud_payload")
        redacted = redact_secrets(text)
        pii_count = 0
        for pat, repl in (
            (_EMAIL_RE, "[EMAIL_REDACTED]"),
            (_PHONE_RE, "[PHONE_REDACTED]"),
            (_TC_OR_SSN_RE, "[ID_REDACTED]"),
            (_TR_IBAN_RE, "[IBAN_REDACTED]"),
        ):
            redacted, n = pat.subn(repl, redacted)
            pii_count += n

        def _tc_repl(match: re.Match[str]) -> str:
            nonlocal pii_count
            if _is_valid_tc_kimlik(match.group(0)):
                pii_count += 1
                return "[TC_ID_REDACTED]"
            return match.group(0)

        redacted = _TC_KIMLIK_RE.sub(_tc_repl, redacted)

        preview = EgressPreview(
            task_id=task_id,
            target_provider=target_provider,
            data_class=data_class,
            original_chars=len(text),
            sanitized_chars=len(redacted),
            pii_redacted_count=pii_count,
            estimated_cost_usd=estimated_cost_usd,
            summary=f"provider={target_provider}, class={data_class.value}, chars={len(redacted)}, pii_redacted={pii_count}",
        )
        return redacted, preview

    def evaluate_egress(
        self,
        *,
        task_id: str,
        provider: str,
        is_cloud: bool,
        data_class: DataClass,
        consent: EgressConsent | None = None,
        model: str | None = None,
        payload_sha256: str | None = None,
        scope: str | None = None,
        consume: bool = False,
    ) -> EgressDecision:
        current_mode = self.mode
        if data_class == DataClass.CREDENTIALS_AND_SECRETS:
            self._record_egress_denied(task_id=task_id, provider=provider, data_class=data_class, reason="CREDENTIALS_AND_SECRETS")
            raise SecretLeakError(
                "Security rejection: CREDENTIALS_AND_SECRETS cannot be sent to any model prompt or cloud payload."
            )

        if not is_cloud:
            return EgressDecision(
                allowed=True,
                mode=current_mode,
                data_class=data_class,
                reason="Local provider execution allowed.",
            )

        if current_mode == OperatingMode.LOCAL:
            self._record_egress_denied(task_id=task_id, provider=provider, data_class=data_class, reason="LOCAL_MODE_BLOCKED")
            return EgressDecision(
                allowed=False,
                mode=current_mode,
                data_class=data_class,
                reason="LOCAL mode forbids all cloud egress.",
                requires_user_consent=True,
            )

        if data_class in {DataClass.SENSITIVE, DataClass.PRIVATE_USER}:
            if consent is not None:
                with self._lock:
                    if consent.consent_id in self._revoked_consents:
                        self._record_egress_denied(
                            task_id=task_id, provider=provider, data_class=data_class, reason="CONSENT_REVOKED"
                        )
                        return EgressDecision(
                            allowed=False,
                            mode=current_mode,
                            data_class=data_class,
                            reason=f"Egress consent '{consent.consent_id}' was revoked.",
                            requires_user_consent=True,
                        )
                    if consent.consent_id in self._consumed_consents:
                        self._record_egress_denied(
                            task_id=task_id, provider=provider, data_class=data_class, reason="CONSENT_ALREADY_USED"
                        )
                        return EgressDecision(
                            allowed=False,
                            mode=current_mode,
                            data_class=data_class,
                            reason=f"Single-use egress consent '{consent.consent_id}' has already been consumed.",
                            requires_user_consent=True,
                        )
                if consent.is_valid_for(
                    task_id=task_id,
                    provider=provider,
                    data_class=data_class,
                    model=model,
                    payload_sha256=payload_sha256,
                    scope=scope,
                ):
                    with self._lock:
                        if consume and consent.single_use:
                            self._consumed_consents.add(consent.consent_id)
                            self._active_consents.discard(consent.consent_id)
                        self._append_audit_unlocked(
                            {
                                "timestamp": utc_now_iso(),
                                "event": "cloud_egress_approved",
                                "task_id": task_id,
                                "provider": provider,
                                "data_class": data_class.value,
                                "consent_id": consent.consent_id,
                                "consumed": bool(consume and consent.single_use),
                            }
                        )
                    return EgressDecision(
                        allowed=True,
                        mode=current_mode,
                        data_class=data_class,
                        reason=f"Explicit scoped egress consent verified ({consent.consent_id}).",
                    )
            self._record_egress_denied(task_id=task_id, provider=provider, data_class=data_class, reason="MISSING_OR_INVALID_CONSENT")
            return EgressDecision(
                allowed=False,
                mode=current_mode,
                data_class=data_class,
                reason=f"{data_class.value} requires explicit task- and provider-scoped user consent.",
                requires_user_consent=True,
            )

        return EgressDecision(
            allowed=True,
            mode=current_mode,
            data_class=data_class,
            reason=f"{current_mode.value} mode permits {data_class.value} cloud egress.",
        )

    def _record_egress_denied(
        self,
        *,
        task_id: str,
        provider: str,
        data_class: DataClass,
        reason: str,
    ) -> None:
        with self._lock:
            self._append_audit_unlocked(
                {
                    "timestamp": utc_now_iso(),
                    "event": "cloud_egress_denied",
                    "task_id": task_id,
                    "provider": provider,
                    "data_class": data_class.value,
                    "reason": reason,
                }
            )

    def get_audit_log(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._audit_log)

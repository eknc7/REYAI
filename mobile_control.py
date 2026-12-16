"""Fail-Closed Mobile Control Manager (pairing, HMAC sessions, replay protection, emergency disconnect)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

from data_governance import utc_now_iso
from emergency_stop import EmergencyStopController


class MobileSecurityError(PermissionError):
    """Raised when mobile remote control is disabled, unauthorized, replayed, or rate-limited."""


@dataclass(frozen=True)
class PairedDevice:
    device_id: str
    device_name: str
    paired_at: str
    revoked: bool = False


class MobileControlManager:
    """Manages mobile pairing, short-lived HMAC tokens, replay guards, and fail-closed remote state."""

    def __init__(self, *, emergency_stop: EmergencyStopController) -> None:
        self.emergency_stop = emergency_stop
        self._lock = threading.RLock()
        self._remote_control_enabled = False
        self._hmac_key = secrets.token_bytes(32)
        self._pending_challenges: dict[str, tuple[str, float]] = {}
        self._devices: dict[str, PairedDevice] = {}
        self._sessions: dict[str, dict[str, Any]] = {}
        self._seen_nonces: dict[str, float] = {}
        self._rate_window: dict[str, list[float]] = {}
        self._audit_log: list[dict[str, Any]] = []
        if hasattr(self.emergency_stop, "register_revoker"):
            self.emergency_stop.register_revoker(
                lambda: self.emergency_disconnect_all(reason="EmergencyStop kill-switch")
            )

    @property
    def remote_control_enabled(self) -> bool:
        with self._lock:
            return self._remote_control_enabled

    def _audit_unlocked(self, event: str, **fields: Any) -> None:
        self._audit_log.append({"timestamp": utc_now_iso(), "event": event, **fields})
        if len(self._audit_log) > 500:
            self._audit_log = self._audit_log[-500:]

    def get_audit_log(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._audit_log)

    def enable_remote_control(self, *, confirm_user: bool = False) -> bool:
        self.emergency_stop.assert_tool_allowed("mobile.enable_remote_control", is_mutating=True)
        if not confirm_user:
            raise MobileSecurityError("Enabling mobile remote control requires explicit user approval.")
        with self._lock:
            self._remote_control_enabled = True
            self._audit_unlocked("remote_control_enabled")
            return True

    def disable_remote_control(self) -> bool:
        with self._lock:
            self._remote_control_enabled = False
            self._audit_unlocked("remote_control_disabled")
            return True

    def emergency_disconnect_all(self, *, reason: str = "User emergency disconnect") -> int:
        with self._lock:
            count = len(self._sessions)
            self._sessions.clear()
            self._remote_control_enabled = False
            self._audit_unlocked("emergency_disconnect", reason=reason, revoked=count)
            return count

    def create_pairing_challenge(self) -> dict[str, str]:
        self.emergency_stop.assert_tool_allowed("mobile.create_pairing_challenge", is_mutating=True)
        code = f"{secrets.randbelow(900000) + 100000}"
        cid = f"pair-{uuid.uuid4().hex[:8]}"
        with self._lock:
            self._pending_challenges[cid] = (code, time.monotonic() + 180.0)
            self._audit_unlocked("pairing_challenge_created", challenge_id=cid)
        return {"challenge_id": cid, "pairing_code": code}

    def complete_pairing(self, *, challenge_id: str, pairing_code: str, device_name: str) -> tuple[PairedDevice, str]:
        self.emergency_stop.assert_tool_allowed("mobile.complete_pairing", is_mutating=True)
        with self._lock:
            item = self._pending_challenges.pop(challenge_id, None)
            if not item:
                self._audit_unlocked("pairing_failed", reason="invalid_challenge")
                raise MobileSecurityError("Invalid or expired pairing challenge.")
            expected_code, exp = item
            if time.monotonic() > exp or not hmac.compare_digest(expected_code, pairing_code.strip()):
                self._audit_unlocked("pairing_failed", reason="invalid_or_expired_code")
                raise MobileSecurityError("Invalid or expired pairing code.")
            dev_id = f"dev-{uuid.uuid4().hex[:8]}"
            dev = PairedDevice(device_id=dev_id, device_name=device_name.strip()[:60], paired_at=utc_now_iso())
            self._devices[dev_id] = dev

            token_id = f"mob-{uuid.uuid4().hex[:12]}"
            sig = hmac.new(self._hmac_key, f"{token_id}:{dev_id}".encode("utf-8"), hashlib.sha256).hexdigest()
            token = f"{token_id}.{sig}"
            self._sessions[token_id] = {
                "device_id": dev_id,
                "expires_at": time.monotonic() + 900.0,
                "scopes": frozenset({"status:read", "approval:respond"}),
            }
            self._audit_unlocked("device_paired", device_id=dev_id)
            return dev, token

    def revoke_device(self, device_id: str) -> None:
        with self._lock:
            dev = self._devices.get(device_id)
            if dev:
                self._devices[device_id] = PairedDevice(dev.device_id, dev.device_name, dev.paired_at, revoked=True)
            for tid in [k for k, v in self._sessions.items() if v["device_id"] == device_id]:
                del self._sessions[tid]
            self._audit_unlocked("device_revoked", device_id=device_id)

    def authorize_command(self, *, token: str, nonce: str, required_scope: str) -> str:
        self.emergency_stop.assert_tool_allowed("mobile_remote_command", is_mutating=True)
        clean_nonce = str(nonce or "").strip()
        if not clean_nonce:
            raise MobileSecurityError("Nonce cannot be empty.")
        with self._lock:
            if not self._remote_control_enabled:
                self._audit_unlocked("command_denied", reason="MOBILE_REMOTE_DISABLED")
                raise MobileSecurityError("MOBILE_REMOTE_DISABLED: remote control is disabled by default.")
            if "." not in token:
                raise MobileSecurityError("Malformed mobile session token.")
            token_id, sig = token.split(".", 1)
            sess = self._sessions.get(token_id)
            if not sess:
                raise MobileSecurityError("Session revoked or unknown.")
            dev_id = sess["device_id"]
            dev = self._devices.get(dev_id)
            if dev is None or dev.revoked:
                raise MobileSecurityError("Device revoked.")
            expected_sig = hmac.new(self._hmac_key, f"{token_id}:{dev_id}".encode("utf-8"), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(sig, expected_sig):
                self._audit_unlocked("command_denied", device_id=dev_id, reason="invalid_signature")
                raise MobileSecurityError("Invalid session signature.")
            now = time.monotonic()
            if now > sess["expires_at"]:
                del self._sessions[token_id]
                self._audit_unlocked("command_denied", device_id=dev_id, reason="session_expired")
                raise MobileSecurityError("Mobile session expired.")
            # Prune expired nonces and bound size
            if len(self._seen_nonces) > 10000:
                self._seen_nonces = {k: exp for k, exp in self._seen_nonces.items() if exp > now}
            if clean_nonce in self._seen_nonces and self._seen_nonces[clean_nonce] > now:
                self._audit_unlocked("command_denied", device_id=dev_id, reason="replay_detected")
                raise MobileSecurityError("Replay detected: nonce already used.")
            self._seen_nonces[clean_nonce] = now + 900.0

            recent = [t for t in self._rate_window.get(dev_id, []) if now - t < 60.0]
            if len(recent) >= 30:
                self._audit_unlocked("command_denied", device_id=dev_id, reason="rate_limited")
                raise MobileSecurityError("Mobile rate limit exceeded.")
            recent.append(now)
            self._rate_window[dev_id] = recent

            if required_scope not in sess["scopes"]:
                self._audit_unlocked("command_denied", device_id=dev_id, reason="missing_scope")
                raise MobileSecurityError(f"Scope '{required_scope}' not granted to mobile session.")
            self._audit_unlocked("command_authorized", device_id=dev_id, scope=required_scope)
            return dev_id

"""Local security session manager, CSRF rotation, challenge-response store, and sliding-window rate limiter."""

from __future__ import annotations

from collections import deque
import hashlib
import hmac
import secrets
import threading
import time
from typing import Any

from server.constants import ROLE_SCOPES

class EndpointRateLimiter:
    """Thread-safe sliding-window rate limiter keyed by (bucket, client_ip)."""

    DEFAULT_LIMITS: dict[str, tuple[int, float]] = {
        "login": (10, 60.0),
        "challenge": (30, 60.0),
        "mutation": (180, 60.0),
    }

    def __init__(self, limits: dict[str, tuple[int, float]] | None = None) -> None:
        self._lock = threading.Lock()
        self._limits = dict(self.DEFAULT_LIMITS)
        if limits:
            self._limits.update(limits)
        self._events: dict[tuple[str, str], deque[float]] = {}

    def allow(self, bucket: str, client_ip: str) -> tuple[bool, int]:
        max_reqs, window_sec = self._limits.get(bucket, (180, 60.0))
        now = time.monotonic()
        cutoff = now - float(window_sec)
        key = (bucket, client_ip or "unknown")
        with self._lock:
            q = self._events.setdefault(key, deque())
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= max_reqs:
                retry_after = max(1, int(q[0] + window_sec - now) + 1)
                return False, retry_after
            q.append(now)
            return True, 0


class LocalSecuritySessionManager:
    """Server-side local owner session, rotating CSRF token, and HMAC-signed single-use challenge store."""

    DEFAULT_SESSION_TTL_SEC = 12 * 3600
    DEFAULT_MAX_SESSION_LIFETIME_SEC = 24 * 3600
    DEFAULT_CHALLENGE_TTL_SEC = 120
    _MAX_REVOKED_HISTORY = 2048
    _MAX_USED_CSRF_HISTORY = 256

    def __init__(
        self,
        *,
        bootstrap_token: str | None = None,
        session_ttl_sec: float = DEFAULT_SESSION_TTL_SEC,
        max_session_lifetime_sec: float = DEFAULT_MAX_SESSION_LIFETIME_SEC,
        challenge_ttl_sec: float = DEFAULT_CHALLENGE_TTL_SEC,
    ) -> None:
        self._lock = threading.Lock()
        self._secret = secrets.token_bytes(32)
        self._bootstrap_token = str(bootstrap_token) if bootstrap_token is not None else secrets.token_urlsafe(32)
        self._session_ttl_sec = float(session_ttl_sec)
        self._max_session_lifetime_sec = float(max_session_lifetime_sec)
        self._challenge_ttl_sec = float(challenge_ttl_sec)
        self._sessions: dict[str, dict[str, Any]] = {}
        self._revoked_sids: set[str] = set()
        self._revoked_order: deque[str] = deque()
        self._challenges: dict[str, dict[str, Any]] = {}
        self._consumed_challenges: set[str] = set()
        self._consumed_order: deque[str] = deque()

    @property
    def bootstrap_token(self) -> str:
        return self._bootstrap_token

    def verify_bootstrap_token(self, candidate: str | None) -> bool:
        if not candidate or not isinstance(candidate, str):
            return False
        return hmac.compare_digest(self._bootstrap_token, candidate.strip())

    def _record_revoked_sid_unlocked(self, sid: str) -> None:
        if sid in self._revoked_sids:
            return
        self._revoked_sids.add(sid)
        self._revoked_order.append(sid)
        while len(self._revoked_order) > self._MAX_REVOKED_HISTORY:
            old = self._revoked_order.popleft()
            self._revoked_sids.discard(old)

    def _purge_challenges_for_sid_unlocked(self, sid: str) -> None:
        stale_ids = [cid for cid, ch in self._challenges.items() if ch.get("sid") == sid]
        for cid in stale_ids:
            self._challenges.pop(cid, None)

    def create_session(
        self,
        *,
        role: str = "owner",
        actor: str = "local_owner",
        scopes: frozenset[str] | set[str] | None = None,
        _absolute_expires_at: float | None = None,
    ) -> dict[str, Any]:
        clean_role = str(role or "").strip().lower()
        if clean_role not in ROLE_SCOPES:
            raise ValueError(f"Desteklenmeyen oturum rolü: {role!r}")
        base_scopes = ROLE_SCOPES[clean_role]
        eff_scopes = base_scopes if scopes is None else (base_scopes & frozenset(scopes))
        sid = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(32)
        now = time.monotonic()
        abs_exp = _absolute_expires_at if _absolute_expires_at is not None else (now + self._max_session_lifetime_sec)
        exp = min(now + self._session_ttl_sec, abs_exp)
        record = {
            "sid": sid,
            "csrf_token": csrf_token,
            "role": clean_role,
            "actor": str(actor or "local_owner").strip()[:80] or "local_owner",
            "scopes": eff_scopes,
            "created_at": now,
            "expires_at": exp,
            "absolute_expires_at": abs_exp,
            "used_csrf_tokens": set(),
            "used_csrf_order": deque(),
            "revoked": False,
        }
        with self._lock:
            self._sessions[sid] = record
        return {
            "sid": sid,
            "csrf_token": csrf_token,
            "role": clean_role,
            "actor": record["actor"],
            "scopes": eff_scopes,
            "created_at": now,
            "expires_at": exp,
            "absolute_expires_at": abs_exp,
        }

    def get_session(self, sid: str | None) -> dict[str, Any] | None:
        if not sid:
            return None
        clean_sid = str(sid)
        with self._lock:
            if clean_sid in self._revoked_sids:
                return None
            rec = self._sessions.get(clean_sid)
            if rec is None or rec.get("revoked"):
                return None
            now = time.monotonic()
            if now > min(rec["expires_at"], rec["absolute_expires_at"]):
                self._sessions.pop(clean_sid, None)
                self._purge_challenges_for_sid_unlocked(clean_sid)
                return None
            return {
                "sid": rec["sid"],
                "csrf_token": rec["csrf_token"],
                "role": rec["role"],
                "actor": rec["actor"],
                "scopes": rec["scopes"],
                "created_at": rec["created_at"],
                "expires_at": rec["expires_at"],
                "absolute_expires_at": rec["absolute_expires_at"],
            }

    def revoke_session(self, sid: str | None) -> bool:
        if not sid:
            return False
        clean_sid = str(sid)
        with self._lock:
            existed = self._sessions.pop(clean_sid, None) is not None
            self._record_revoked_sid_unlocked(clean_sid)
            self._purge_challenges_for_sid_unlocked(clean_sid)
            return existed

    def revoke_all_sessions(self) -> int:
        with self._lock:
            sids = list(self._sessions.keys())
            for sid in sids:
                self._record_revoked_sid_unlocked(sid)
            self._sessions.clear()
            self._challenges.clear()
            return len(sids)

    def refresh_session(self, old_sid: str | None) -> dict[str, Any] | None:
        if not old_sid:
            return None
        clean_old = str(old_sid)
        with self._lock:
            if clean_old in self._revoked_sids:
                return None
            rec = self._sessions.get(clean_old)
            if rec is None or rec.get("revoked"):
                return None
            now = time.monotonic()
            if now > min(rec["expires_at"], rec["absolute_expires_at"]):
                self._sessions.pop(clean_old, None)
                self._purge_challenges_for_sid_unlocked(clean_old)
                return None
            role = rec["role"]
            actor = rec["actor"]
            scopes = rec["scopes"]
            abs_exp = rec["absolute_expires_at"]
            self._sessions.pop(clean_old, None)
            self._record_revoked_sid_unlocked(clean_old)
            self._purge_challenges_for_sid_unlocked(clean_old)
        return self.create_session(role=role, actor=actor, scopes=scopes, _absolute_expires_at=abs_exp)

    def validate_csrf(self, sid: str | None, csrf_token: str | None) -> bool:
        sess = self.get_session(sid)
        if sess is None or not csrf_token:
            return False
        return hmac.compare_digest(str(sess["csrf_token"]), str(csrf_token))

    def validate_and_rotate_csrf(self, sid: str | None, csrf_token: str | None) -> tuple[bool, str, str | None]:
        if not sid:
            return False, "session_invalid", None
        clean_sid = str(sid)
        with self._lock:
            if clean_sid in self._revoked_sids:
                return False, "session_invalid", None
            rec = self._sessions.get(clean_sid)
            if rec is None or rec.get("revoked"):
                return False, "session_invalid", None
            if time.monotonic() > min(rec["expires_at"], rec["absolute_expires_at"]):
                self._sessions.pop(clean_sid, None)
                self._purge_challenges_for_sid_unlocked(clean_sid)
                return False, "session_invalid", None
            if not csrf_token:
                return False, "csrf_missing", None
            tok_str = str(csrf_token)
            if tok_str in rec["used_csrf_tokens"]:
                return False, "csrf_reused", None
            if not hmac.compare_digest(str(rec["csrf_token"]), tok_str):
                return False, "csrf_invalid", None
            rec["used_csrf_tokens"].add(tok_str)
            rec["used_csrf_order"].append(tok_str)
            while len(rec["used_csrf_order"]) > self._MAX_USED_CSRF_HISTORY:
                old_tok = rec["used_csrf_order"].popleft()
                rec["used_csrf_tokens"].discard(old_tok)
            next_csrf = secrets.token_urlsafe(32)
            rec["csrf_token"] = next_csrf
            return True, "ok", next_csrf

    def issue_challenge(self, *, sid: str, action: str, target_fingerprint: str = "") -> dict[str, Any]:
        sess = self.get_session(sid)
        if sess is None:
            raise PermissionError("Geçerli güvenlik oturumu bulunamadı.")
        challenge_id = secrets.token_urlsafe(24)
        nonce = secrets.token_urlsafe(24)
        now = time.monotonic()
        expires_at = now + self._challenge_ttl_sec
        expires_at_ms = int(expires_at * 1000)
        clean_target = str(target_fingerprint or "").strip()
        msg = f"{challenge_id}|{sid}|{action}|{clean_target}|{nonce}|{expires_at_ms}".encode("utf-8")
        confirmation_token = hmac.new(self._secret, msg, hashlib.sha256).hexdigest()
        with self._lock:
            self._challenges[challenge_id] = {
                "challenge_id": challenge_id,
                "nonce": nonce,
                "confirmation_token": confirmation_token,
                "sid": sid,
                "action": action,
                "target_fingerprint": clean_target,
                "expires_at": expires_at,
                "expires_at_ms": expires_at_ms,
                "used": False,
            }
        return {
            "challenge_id": challenge_id,
            "confirmation_token": confirmation_token,
            "action": action,
            "target": clean_target,
            "expires_in_sec": int(self._challenge_ttl_sec),
        }

    def consume_challenge(
        self,
        *,
        sid: str,
        action: str,
        challenge_id: str | None,
        confirmation_token: str | None,
        target_fingerprint: str = "",
    ) -> tuple[bool, str]:
        if self.get_session(sid) is None:
            return False, "session_invalid"
        if not challenge_id or not confirmation_token:
            return False, "missing_challenge"
        cid = str(challenge_id)
        clean_target = str(target_fingerprint or "").strip()
        with self._lock:
            if cid in self._consumed_challenges:
                return False, "challenge_already_used"
            ch = self._challenges.get(cid)
            if ch is None:
                return False, "unknown_challenge"
            if ch["used"]:
                return False, "challenge_already_used"
            if time.monotonic() > ch["expires_at"]:
                self._challenges.pop(cid, None)
                return False, "challenge_expired"
            if not hmac.compare_digest(str(ch["sid"]), str(sid)):
                return False, "session_mismatch"
            if ch["action"] != action:
                return False, "action_mismatch"
            if not hmac.compare_digest(str(ch["target_fingerprint"]), clean_target):
                return False, "target_mismatch"
            msg = (
                f"{cid}|{ch['sid']}|{ch['action']}|{ch['target_fingerprint']}|"
                f"{ch['nonce']}|{ch['expires_at_ms']}"
            ).encode("utf-8")
            expected = hmac.new(self._secret, msg, hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expected, str(confirmation_token)):
                return False, "invalid_confirmation_token"
            ch["used"] = True
            self._challenges.pop(cid, None)
            self._consumed_challenges.add(cid)
            self._consumed_order.append(cid)
            while len(self._consumed_order) > self._MAX_REVOKED_HISTORY:
                old_cid = self._consumed_order.popleft()
                self._consumed_challenges.discard(old_cid)
            return True, "ok"


class _PayloadTooLargeError(ValueError):
    """Raised when an HTTP request body exceeds MAX_REQUEST_BODY_BYTES."""



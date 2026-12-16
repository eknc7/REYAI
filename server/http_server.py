"""Hardened loopback-only HTTP server and request handler delegating to modular domain routers."""

from __future__ import annotations

import json
import mimetypes
import os
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from data_governance import SecretLeakError
from emergency_stop import EmergencyStopError, ReadOnlyModeError
from permissions import AccessDeniedError
from personal_knowledge import (
    DocumentIngestionError,
    DocumentSecurityError,
    UnsupportedDocumentError,
)
from skill_manager import SECURITY_CRITICAL_SKILLS, SkillError, SkillSecurityError
from task_log import redact_secrets

from server.constants import (
    ALLOWED_BIND_HOSTS,
    CSP_HEADER,
    MAX_CHAT_VISION_BODY_BYTES,
    MAX_REQUEST_BODY_BYTES,
    MAX_UPLOAD_BODY_BYTES,
    _FORBIDDEN_SPOOF_FIELDS,
    _FORBIDDEN_STATIC_SUFFIXES,
    _SUPPORTED_CHALLENGE_ACTIONS,
)
from server.routes_chat import handle_chat_routes
from server.routes_knowledge import handle_knowledge_routes
from server.routes_models import handle_models_routes
from server.security_auth import _PayloadTooLargeError


class ReyaiHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"

    def __init__(
        self,
        server_address: tuple[str, int],
        backend: ReyaiUIBackend,
        ui_dir: Path,
    ) -> None:
        self.backend = backend
        self.ui_dir = ui_dir.resolve()
        super().__init__(server_address, ReyaiRequestHandler)



class ReyaiRequestHandler(BaseHTTPRequestHandler):
    server: ReyaiHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_security_headers(self, *, is_api: bool = False) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP_HEADER)
        if is_api:
            self.send_header("Cache-Control", "no-store")

    def _send_json(self, status: int, data: Any) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        next_csrf = getattr(self, "_next_csrf_header", None)
        set_cookie = getattr(self, "_set_cookie_header", None)
        self._next_csrf_header = None
        self._set_cookie_header = None
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            if set_cookie:
                self.send_header("Set-Cookie", set_cookie)
            if next_csrf:
                self.send_header("X-REYAI-CSRF", next_csrf)
            self._send_security_headers(is_api=True)
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def _send_error_json(self, status: int, error_code: str, message: str) -> None:
        self._send_json(
            status,
            {
                "ok": False,
                "error_code": error_code,
                "error": redact_secrets(message),
            },
        )

    def _validate_host_header(self) -> bool:
        host_hdr = (self.headers.get("Host") or "").strip().lower()
        if not host_hdr:
            return False
        if ":" in host_hdr:
            host_only, port_str = host_hdr.split(":", 1)
            if not port_str.isdigit() or int(port_str) != self.server.server_address[1]:
                return False
        else:
            host_only = host_hdr
        return host_only in ALLOWED_BIND_HOSTS

    def _validate_mutation_origin(self, *, require_origin: bool = True) -> tuple[bool, str]:
        sec_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_site and sec_site not in {"same-origin", "none"}:
            return False, "CSRF_ORIGIN_BLOCKED"
        server_port = self.server.server_address[1]
        origin = (self.headers.get("Origin") or "").strip()
        if require_origin and not origin:
            return False, "ORIGIN_REQUIRED"
        if origin:
            parsed = urllib.parse.urlparse(origin)
            if parsed.scheme.lower() != "http" or (parsed.hostname or "").lower() not in ALLOWED_BIND_HOSTS:
                return False, "CSRF_ORIGIN_BLOCKED"
            if (parsed.port or 80) != server_port:
                return False, "CSRF_ORIGIN_BLOCKED"
        referer = (self.headers.get("Referer") or "").strip()
        if referer:
            r_parsed = urllib.parse.urlparse(referer)
            if r_parsed.scheme.lower() != "http" or (r_parsed.hostname or "").lower() not in ALLOWED_BIND_HOSTS:
                return False, "REFERER_BLOCKED"
            if (r_parsed.port or 80) != server_port:
                return False, "REFERER_BLOCKED"
        return True, "ok"

    def _validate_json_content_type(self) -> bool:
        raw_ct = self.headers.get("Content-Type") or ""
        media_type = raw_ct.split(";", 1)[0].strip().lower()
        return media_type == "application/json"

    def _extract_cookie(self, name: str) -> str | None:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, sep, v = part.strip().partition("=")
            if sep and k.strip() == name:
                return v.strip()
        return None

    @classmethod
    def _collect_spoof_fields(cls, obj: Any, *, allow_chat_history_role: bool = False, in_history_item: bool = False) -> list[str]:
        found: list[str] = []
        if isinstance(obj, dict):
            for k, v in obj.items():
                k_low = str(k).strip().lower()
                if k_low in _FORBIDDEN_SPOOF_FIELDS:
                    if (
                        allow_chat_history_role
                        and in_history_item
                        and k_low == "role"
                        and isinstance(v, str)
                        and v.strip().lower() in {"user", "assistant", "ai"}
                    ):
                        continue
                    found.append(str(k))
                if allow_chat_history_role and k_low == "history" and isinstance(v, list):
                    for item in v:
                        found.extend(cls._collect_spoof_fields(item, allow_chat_history_role=True, in_history_item=True))
                else:
                    found.extend(cls._collect_spoof_fields(v, allow_chat_history_role=False, in_history_item=False))
        elif isinstance(obj, list):
            for item in obj:
                found.extend(cls._collect_spoof_fields(item, allow_chat_history_role=False, in_history_item=False))
        return found

    def _reject_privilege_spoof_fields(self, payload: dict[str, Any], path: str) -> bool:
        spoofed = self._collect_spoof_fields(
            payload,
            allow_chat_history_role=(path in {"/api/v1/chat", "/api/v1/chat/stream"}),
        )
        if not spoofed:
            return False
        remote = self.client_address[0] if self.client_address else "unknown"
        self.server.backend.log_security_event(
            "security.spoof_attempt",
            endpoint=path,
            reason=f"forbidden_fields={','.join(sorted(set(spoofed)))}",
            actor="untrusted_client",
            remote_addr=remote,
            status="denied",
        )
        self._send_error_json(
            HTTPStatus.FORBIDDEN,
            "PRIVILEGE_SPOOF_REJECTED",
            "İstemci tarafından gönderilen yetki/kimlik alanları güvenlik gereği reddedildi.",
        )
        return True

    def _authorize_read(
        self,
        path: str,
        *,
        required_scope: str | None = None,
        owner_only: bool = False,
    ) -> tuple[dict[str, Any] | None, bool]:
        """Enforce session, role, and scope validation on protected read endpoints (no side effects)."""
        backend = self.server.backend
        remote = self.client_address[0] if self.client_address else "unknown"
        sid = self._extract_cookie("reyai_sid")
        sess = backend.security_sessions.get_session(sid)
        if sess is None:
            backend.log_security_auth_failure(endpoint=path, reason="missing_or_invalid_session", remote_addr=remote)
            self._send_error_json(HTTPStatus.UNAUTHORIZED, "AUTH_REQUIRED", "Geçerli yerel güvenlik oturumu gerekli.")
            return None, False
        if owner_only and sess.get("role") != "owner":
            backend.log_security_auth_failure(endpoint=path, reason="insufficient_role", remote_addr=remote)
            self._send_error_json(HTTPStatus.FORBIDDEN, "FORBIDDEN_ROLE", "Bu işlem için sahip (owner) yetkisi gereklidir.")
            return None, False
        if required_scope is not None and required_scope not in sess.get("scopes", frozenset()):
            backend.log_security_auth_failure(
                endpoint=path,
                reason=f"missing_scope:{required_scope}",
                remote_addr=remote,
            )
            self._send_error_json(
                HTTPStatus.FORBIDDEN,
                "FORBIDDEN_SCOPE",
                f"Bu işlem için '{required_scope}' yetki kapsamı gereklidir.",
            )
            return None, False
        return sess, True

    def _authorize_mutation(
        self,
        path: str,
        *,
        required_scope: str | None,
        owner_only: bool = False,
    ) -> tuple[dict[str, Any] | None, bool]:
        """Enforce session, role, scope, and rotating CSRF validation. Returns (session, ok)."""
        backend = self.server.backend
        remote = self.client_address[0] if self.client_address else "unknown"
        sid = self._extract_cookie("reyai_sid")
        sess = backend.security_sessions.get_session(sid)
        if sess is None:
            backend.log_security_auth_failure(endpoint=path, reason="missing_or_invalid_session", remote_addr=remote)
            self._send_error_json(HTTPStatus.UNAUTHORIZED, "AUTH_REQUIRED", "Geçerli yerel güvenlik oturumu gerekli.")
            return None, False
        if owner_only and sess.get("role") != "owner":
            backend.log_security_auth_failure(endpoint=path, reason="insufficient_role", remote_addr=remote)
            self._send_error_json(HTTPStatus.FORBIDDEN, "FORBIDDEN_ROLE", "Bu işlem için sahip (owner) yetkisi gereklidir.")
            return None, False
        if required_scope is not None and required_scope not in sess.get("scopes", frozenset()):
            backend.log_security_auth_failure(
                endpoint=path,
                reason=f"missing_scope:{required_scope}",
                remote_addr=remote,
            )
            self._send_error_json(
                HTTPStatus.FORBIDDEN,
                "FORBIDDEN_SCOPE",
                f"Bu işlem için '{required_scope}' yetki kapsamı gereklidir.",
            )
            return None, False
        csrf = self.headers.get("X-REYAI-CSRF")
        csrf_ok, csrf_reason, next_csrf = backend.security_sessions.validate_and_rotate_csrf(sid, csrf)
        if not csrf_ok:
            backend.log_security_auth_failure(endpoint=path, reason=csrf_reason, remote_addr=remote)
            err_code = "CSRF_REUSED" if csrf_reason == "csrf_reused" else "CSRF_INVALID"
            self._send_error_json(HTTPStatus.FORBIDDEN, err_code, f"Geçersiz veya yeniden kullanılan X-REYAI-CSRF belirteci ({csrf_reason}).")
            return None, False
        self._next_csrf_header = next_csrf
        return sess, True

    def _require_challenge(
        self,
        sess: dict[str, Any],
        path: str,
        payload: dict[str, Any],
        *,
        action: str,
        target_fingerprint: str = "",
    ) -> bool:
        backend = self.server.backend
        remote = self.client_address[0] if self.client_address else "unknown"
        ch_ok, ch_reason = backend.security_sessions.consume_challenge(
            sid=sess["sid"],
            action=action,
            challenge_id=payload.get("challenge_id"),
            confirmation_token=payload.get("confirmation_token"),
            target_fingerprint=target_fingerprint,
        )
        if not ch_ok:
            backend.log_security_event(
                "security.challenge_failed",
                endpoint=path,
                reason=f"{action}:{ch_reason}",
                actor=sess.get("actor", "unknown"),
                remote_addr=remote,
                status="denied",
            )
            self._send_error_json(
                HTTPStatus.FORBIDDEN,
                "CHALLENGE_REQUIRED",
                f"Bu kritik işlem için tek kullanımlık sunucu doğrulaması gereklidir ({ch_reason}).",
            )
            return False
        backend.log_security_event(
            "security.challenge_consumed",
            endpoint=path,
            reason=f"{action}:{target_fingerprint or '*'}",
            actor=sess.get("actor", "unknown"),
            remote_addr=remote,
            status="ok",
        )
        return True

    def _read_json_body(self, *, max_bytes: int = MAX_REQUEST_BODY_BYTES) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length")
        if not raw_len:
            return {}
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Geçersiz Content-Length başlığı.") from exc
        if length < 0:
            raise ValueError("Geçersiz Content-Length başlığı.")
        if length > max_bytes:
            raise _PayloadTooLargeError("İstek gövdesi boyut sınırını aşıyor.")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("JSON gövde bir nesne olmalıdır.")
        return parsed

    def _handle_api(self, method: str, path: str, query: dict[str, list[str]]) -> None:
        backend = self.server.backend
        remote = self.client_address[0] if self.client_address else "unknown"
        is_mutation = method in {"POST", "PUT", "PATCH", "DELETE"}
        try:
            if query:
                query_spoof = {str(k): "" for k in query.keys() if str(k).strip().lower() in _FORBIDDEN_SPOOF_FIELDS}
                if query_spoof and self._reject_privilege_spoof_fields(query_spoof, path):
                    return
            payload: dict[str, Any] = {}
            if is_mutation:
                origin_ok, origin_code = self._validate_mutation_origin(require_origin=True)
                if not origin_ok:
                    backend.log_security_auth_failure(endpoint=path, reason=origin_code.lower(), remote_addr=remote)
                    msg = (
                        "Aynı kaynaklı (same-origin) Origin başlığı zorunludur."
                        if origin_code == "ORIGIN_REQUIRED"
                        else "Çapraz kaynaklı veya geçersiz Origin/Referer mutasyonu reddedildi."
                    )
                    self._send_error_json(HTTPStatus.FORBIDDEN, origin_code, msg)
                    return
                if not self._validate_json_content_type():
                    backend.log_security_auth_failure(endpoint=path, reason="unsupported_content_type", remote_addr=remote)
                    self._send_error_json(
                        HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                        "UNSUPPORTED_CONTENT_TYPE",
                        "Content-Type başlığı 'application/json' olmalıdır.",
                    )
                    return
                if path in {"/api/v1/knowledge/documents/upload", "/api/v1/knowledge/upload"}:
                    body_limit = MAX_UPLOAD_BODY_BYTES
                elif path in {"/api/v1/chat", "/api/v1/chat/stream"}:
                    body_limit = MAX_CHAT_VISION_BODY_BYTES
                else:
                    body_limit = MAX_REQUEST_BODY_BYTES
                payload = self._read_json_body(max_bytes=body_limit)
                if self._reject_privilege_spoof_fields(payload, path):
                    return
                if path == "/api/v1/mobile/bridge/command":
                    self._send_error_json(
                        HTTPStatus.FORBIDDEN,
                        "MOBILE_REMOTE_DISABLED",
                        "Mobil uzaktan komut çalıştırma kapalıdır (fail-closed). Etkinleştirmek için açık kullanıcı onayı zorunludur.",
                    )
                    return
                is_emergency_enable = (
                    path in {"/api/v1/security/kill-switch", "/api/v1/security/read-only"}
                    and bool(payload.get("enabled", True))
                )
                if not is_emergency_enable:
                    bucket = (
                        "login"
                        if path in {"/api/v1/security/session/login", "/api/v1/security/session/local-auto"}
                        else ("challenge" if path == "/api/v1/security/challenge" else "mutation")
                    )
                    allowed, retry_after = backend.rate_limiter.allow(bucket, remote)
                    if not allowed:
                        backend.log_security_event(
                            "security.rate_limited",
                            endpoint=path,
                            reason=f"bucket={bucket};retry_after={retry_after}s",
                            actor="rate_limit",
                            remote_addr=remote,
                            status="denied",
                        )
                        self._send_error_json(
                            HTTPStatus.TOO_MANY_REQUESTS,
                            "RATE_LIMITED",
                            f"Çok fazla istek gönderildi. {retry_after} saniye sonra tekrar deneyin.",
                        )
                        return

            # Domain route dispatchers (Chat, Models, Knowledge/Skill-Builder)
            if handle_chat_routes(self, method, path, query, payload):
                return
            if handle_models_routes(self, method, path, query, payload):
                return
            if handle_knowledge_routes(self, method, path, query, payload):
                return

            # GET routes (strictly read-only)
            if method == "GET":
                if path == "/api/v1/system/overview":
                    self._send_json(HTTPStatus.OK, backend.get_system_overview())
                    return
                if path == "/api/v1/system/health":
                    self._send_json(HTTPStatus.OK, backend.get_system_health())
                    return
                if path == "/api/v1/system/telemetry/live":
                    self._send_json(HTTPStatus.OK, backend.get_live_telemetry())
                    return
                if path == "/api/v1/home/layout":
                    self._send_json(HTTPStatus.OK, backend.get_home_layout())
                    return
                if path == "/api/v1/skills":
                    self._send_json(HTTPStatus.OK, backend.list_skills())
                    return
                if path == "/api/v1/skills/validate":
                    self._send_json(HTTPStatus.OK, backend.validate_skills())
                    return
                if path.startswith("/api/v1/skills/"):
                    name = urllib.parse.unquote(path[len("/api/v1/skills/") :]).strip("/")
                    self._send_json(HTTPStatus.OK, backend.get_skill(name))
                    return
                if path == "/api/v1/learn/proposals":
                    st = (query.get("status") or [None])[0]
                    self._send_json(HTTPStatus.OK, backend.list_learn_proposals(status=st))
                    return
                if path == "/api/v1/tasks":
                    sess, ok = self._authorize_read(path, required_scope="tasks:read")
                    if not ok or sess is None:
                        return
                    self._send_json(HTTPStatus.OK, backend.list_tasks(owner_id=sess["actor"]))
                    return
                if path == "/api/v1/memory":
                    sess, ok = self._authorize_read(path, required_scope="memory:read")
                    if not ok or sess is None:
                        return
                    ns = (query.get("namespace") or [None])[0]
                    self._send_json(HTTPStatus.OK, backend.list_memory(namespace=ns, owner_id=sess["actor"]))
                    return
                if path == "/api/v1/security/status":
                    self._send_json(HTTPStatus.OK, backend.get_security_status())
                    return
                if path == "/api/v1/security/pc-control":
                    self._send_json(HTTPStatus.OK, backend.get_pc_control_status())
                    return
                if path == "/api/v1/security/session":
                    sid = self._extract_cookie("reyai_sid")
                    sess = backend.security_sessions.get_session(sid)
                    if sess is None:
                        backend.log_security_auth_failure(endpoint=path, reason="missing_or_invalid_session", remote_addr=remote)
                        self._send_error_json(HTTPStatus.UNAUTHORIZED, "AUTH_REQUIRED", "Geçerli yerel güvenlik oturumu bulunamadı.")
                        return
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "authenticated": True,
                            "role": sess["role"],
                            "actor": sess["actor"],
                            "scopes": sorted(sess["scopes"]),
                            "csrf_token": sess["csrf_token"],
                            "expires_in_sec": max(0, int(sess["expires_at"] - time.monotonic())),
                        },
                    )
                    return
                if path == "/api/v1/mobile/bridge/status":
                    self._send_json(HTTPStatus.OK, backend.get_mobile_bridge_status())
                    return
                if path == "/api/v1/intelligence/status":
                    self._send_json(HTTPStatus.OK, backend.get_intelligence_status())
                    return
                if path == "/api/v1/settings/providers":
                    self._send_json(HTTPStatus.OK, backend.get_providers_status())
                    return
                if path == "/api/v1/agents/status":
                    sess, ok = self._authorize_read(path, required_scope="agents:read")
                    if not ok or sess is None:
                        return
                    self._send_json(HTTPStatus.OK, backend.get_agents_status(owner_id=sess["actor"]))
                    return
                if path == "/api/v1/agents/three/status":
                    sess, ok = self._authorize_read(path, required_scope="agents:read")
                    if not ok or sess is None:
                        return
                    self._send_json(HTTPStatus.OK, backend.get_three_agent_status(owner_id=sess["actor"]))
                    return
                if path == "/api/v1/tools/status":
                    sess, ok = self._authorize_read(path, required_scope="agents:read")
                    if not ok or sess is None:
                        return
                    self._send_json(HTTPStatus.OK, backend.get_tools_status(owner_id=sess["actor"]))
                    return
                if path == "/api/v1/telemetry/summary":
                    sess, ok = self._authorize_read(path, required_scope="agents:read")
                    if not ok or sess is None:
                        return
                    self._send_json(HTTPStatus.OK, backend.get_telemetry_summary())
                    return

            # PUT routes
            elif method == "PUT":
                if path == "/api/v1/home/layout":
                    sess, ok = self._authorize_mutation(path, required_scope="settings:write")
                    if not ok or sess is None:
                        return
                    self._send_json(HTTPStatus.OK, backend.save_home_layout(payload))
                    return
                if path.startswith("/api/v1/skills/"):
                    sess, ok = self._authorize_mutation(path, required_scope="skills:write", owner_only=True)
                    if not ok or sess is None:
                        return
                    name = urllib.parse.unquote(path[len("/api/v1/skills/") :]).strip("/")
                    sanitized = {k: v for k, v in payload.items() if k != "user_approved"}
                    existing_skill = backend.skill_manager.discover(include_inactive=True).get(name)
                    needs_challenge = (
                        name in SECURITY_CRITICAL_SKILLS
                        or (existing_skill is not None and existing_skill.scope == "global")
                    )
                    if needs_challenge:
                        if not self._require_challenge(
                            sess,
                            path,
                            payload,
                            action="skill_critical_update",
                            target_fingerprint=name,
                        ):
                            return
                        sanitized["user_approved"] = True
                    self._send_json(HTTPStatus.OK, backend.update_skill(name, sanitized))
                    return

            # PATCH routes
            elif method == "PATCH":
                if path == "/api/v1/memory" or path.startswith("/api/v1/memory/"):
                    sess, ok = self._authorize_mutation(path, required_scope="memory:write")
                    if not ok or sess is None:
                        return
                    mem_id = (
                        urllib.parse.unquote(path[len("/api/v1/memory/") :]).strip("/")
                        if path.startswith("/api/v1/memory/")
                        else str(payload.get("id") or "").strip()
                    )
                    if not mem_id or "/" in mem_id:
                        self._send_error_json(HTTPStatus.BAD_REQUEST, "INVALID_PATH", "Geçersiz hafıza kimliği.")
                        return
                    self._send_json(
                        HTTPStatus.OK,
                        backend.update_user_memory(mem_id, owner_id=sess["actor"], payload=payload),
                    )
                    return

            # DELETE routes
            elif method == "DELETE":
                if path == "/api/v1/memory" or path.startswith("/api/v1/memory/"):
                    sess, ok = self._authorize_mutation(path, required_scope="memory:write")
                    if not ok or sess is None:
                        return
                    mem_id = (
                        urllib.parse.unquote(path[len("/api/v1/memory/") :]).strip("/")
                        if path.startswith("/api/v1/memory/")
                        else str(payload.get("id") or "").strip()
                    )
                    if not mem_id or "/" in mem_id:
                        self._send_error_json(HTTPStatus.BAD_REQUEST, "INVALID_PATH", "Geçersiz hafıza kimliği.")
                        return
                    self._send_json(
                        HTTPStatus.OK,
                        backend.delete_user_memory(mem_id, owner_id=sess["actor"]),
                    )
                    return

            # POST routes
            elif method == "POST":
                if path == "/api/v1/security/session/local-auto":
                    if remote not in {"127.0.0.1", "::1"}:
                        backend.log_security_event(
                            "security.local_auto_denied",
                            endpoint=path,
                            reason="non_loopback_remote",
                            actor="anonymous",
                            remote_addr=remote,
                            status="denied",
                        )
                        self._send_error_json(
                            HTTPStatus.FORBIDDEN,
                            "LOOPBACK_ONLY",
                            "Otomatik yerel oturum yalnızca localhost (127.0.0.1) üzerinden kullanılabilir.",
                        )
                        return
                    old_sid = self._extract_cookie("reyai_sid")
                    if old_sid:
                        backend.security_sessions.revoke_session(old_sid)
                    sess = backend.security_sessions.create_session(role="owner", actor="local_owner")
                    self._set_cookie_header = f"reyai_sid={sess['sid']}; HttpOnly; SameSite=Strict; Path=/"
                    self._next_csrf_header = sess["csrf_token"]
                    backend.log_security_event(
                        "security.session_local_auto_success",
                        endpoint=path,
                        reason="localhost_auto_session",
                        actor=sess["actor"],
                        remote_addr=remote,
                        status="ok",
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "authenticated": True,
                            "role": sess["role"],
                            "actor": sess["actor"],
                            "scopes": sorted(sess["scopes"]),
                            "csrf_token": sess["csrf_token"],
                            "expires_in_sec": max(0, int(sess["expires_at"] - time.monotonic())),
                        },
                    )
                    return

                if path == "/api/v1/security/session/login":
                    token = payload.get("token")
                    if not backend.security_sessions.verify_bootstrap_token(token):
                        backend.log_security_event(
                            "security.session_login_failed",
                            endpoint=path,
                            reason="invalid_bootstrap_token",
                            actor="anonymous",
                            remote_addr=remote,
                            status="denied",
                        )
                        self._send_error_json(
                            HTTPStatus.UNAUTHORIZED,
                            "INVALID_CREDENTIALS",
                            "Geçersiz yerel oturum açma belirteci.",
                        )
                        return
                    old_sid = self._extract_cookie("reyai_sid")
                    if old_sid:
                        backend.security_sessions.revoke_session(old_sid)
                    sess = backend.security_sessions.create_session(role="owner", actor="local_owner")
                    self._set_cookie_header = f"reyai_sid={sess['sid']}; HttpOnly; SameSite=Strict; Path=/"
                    self._next_csrf_header = sess["csrf_token"]
                    backend.log_security_event(
                        "security.session_login_success",
                        endpoint=path,
                        reason="bootstrap_token_verified",
                        actor=sess["actor"],
                        remote_addr=remote,
                        status="ok",
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "authenticated": True,
                            "role": sess["role"],
                            "actor": sess["actor"],
                            "scopes": sorted(sess["scopes"]),
                            "csrf_token": sess["csrf_token"],
                            "expires_in_sec": max(0, int(sess["expires_at"] - time.monotonic())),
                        },
                    )
                    return

                if path == "/api/v1/security/session/logout":
                    sess, ok = self._authorize_mutation(path, required_scope=None)
                    if not ok or sess is None:
                        return
                    backend.security_sessions.revoke_session(sess["sid"])
                    self._next_csrf_header = None
                    self._set_cookie_header = "reyai_sid=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
                    backend.log_security_event(
                        "security.session_logout",
                        endpoint=path,
                        reason="user_logout",
                        actor=sess["actor"],
                        remote_addr=remote,
                        status="ok",
                    )
                    self._send_json(HTTPStatus.OK, {"authenticated": False, "logged_out": True})
                    return

                if path == "/api/v1/security/session/refresh":
                    sess, ok = self._authorize_mutation(path, required_scope=None)
                    if not ok or sess is None:
                        return
                    new_sess = backend.security_sessions.refresh_session(sess["sid"])
                    if new_sess is None:
                        self._send_error_json(HTTPStatus.UNAUTHORIZED, "AUTH_REQUIRED", "Oturum yenilenemedi.")
                        return
                    self._set_cookie_header = f"reyai_sid={new_sess['sid']}; HttpOnly; SameSite=Strict; Path=/"
                    self._next_csrf_header = new_sess["csrf_token"]
                    backend.log_security_event(
                        "security.session_refreshed",
                        endpoint=path,
                        reason="sid_and_csrf_rotated",
                        actor=new_sess["actor"],
                        remote_addr=remote,
                        status="ok",
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "authenticated": True,
                            "role": new_sess["role"],
                            "actor": new_sess["actor"],
                            "scopes": sorted(new_sess["scopes"]),
                            "csrf_token": new_sess["csrf_token"],
                            "expires_in_sec": max(0, int(new_sess["expires_at"] - time.monotonic())),
                        },
                    )
                    return

                if path == "/api/v1/security/session/revoke-all":
                    sess, ok = self._authorize_mutation(path, required_scope="security:admin", owner_only=True)
                    if not ok or sess is None:
                        return
                    if not self._require_challenge(sess, path, payload, action="sessions_revoke_all"):
                        return
                    revoked = backend.security_sessions.revoke_all_sessions()
                    self._next_csrf_header = None
                    self._set_cookie_header = "reyai_sid=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
                    backend.log_security_event(
                        "security.sessions_revoked_all",
                        endpoint=path,
                        reason=f"revoked={revoked}",
                        actor=sess["actor"],
                        remote_addr=remote,
                        status="ok",
                    )
                    self._send_json(HTTPStatus.OK, {"authenticated": False, "revoked_count": revoked})
                    return

                if path == "/api/v1/skills":
                    sess, ok = self._authorize_mutation(path, required_scope="skills:write", owner_only=True)
                    if not ok or sess is None:
                        return
                    sanitized = {k: v for k, v in payload.items() if k != "user_approved"}
                    scope = str(sanitized.get("scope", "project")).strip().lower()
                    if scope == "global":
                        skill_name = str(sanitized.get("name", "")).strip()
                        if not self._require_challenge(
                            sess,
                            path,
                            payload,
                            action="skill_global_create",
                            target_fingerprint=skill_name,
                        ):
                            return
                        sanitized["user_approved"] = True
                    self._send_json(HTTPStatus.CREATED, backend.create_skill(sanitized))
                    return

                if path == "/api/v1/skills/select":
                    sess, ok = self._authorize_mutation(path, required_scope="skills:read")
                    if not ok or sess is None:
                        return
                    self._send_json(HTTPStatus.OK, backend.select_skills(payload))
                    return

                if path.startswith("/api/v1/skills/") and path.endswith("/status"):
                    sess, ok = self._authorize_mutation(path, required_scope="skills:write", owner_only=True)
                    if not ok or sess is None:
                        return
                    name = urllib.parse.unquote(path[len("/api/v1/skills/") : -len("/status")]).strip("/")
                    sanitized = {k: v for k, v in payload.items() if k != "user_approved"}
                    target_status = str(sanitized.get("status", "")).strip().lower()
                    if name in SECURITY_CRITICAL_SKILLS and target_status != "active":
                        if not self._require_challenge(
                            sess,
                            path,
                            payload,
                            action="skill_critical_status",
                            target_fingerprint=name,
                        ):
                            return
                        sanitized["user_approved"] = True
                    self._send_json(HTTPStatus.OK, backend.set_skill_status(name, sanitized))
                    return

                if path == "/api/v1/learn/run":
                    sess, ok = self._authorize_mutation(path, required_scope="learn:write")
                    if not ok or sess is None:
                        return
                    self._send_json(HTTPStatus.OK, backend.run_learn(payload))
                    return

                if path.startswith("/api/v1/learn/proposals/") and path.endswith("/approve"):
                    sess, ok = self._authorize_mutation(path, required_scope="learn:approve", owner_only=True)
                    if not ok or sess is None:
                        return
                    pid = urllib.parse.unquote(
                        path[len("/api/v1/learn/proposals/") : -len("/approve")]
                    ).strip("/")
                    prop = backend.learning_engine.get_proposal(pid)
                    needs_sec = bool(prop and prop.get("modifies_security_boundary"))
                    target_fp = f"{pid}:security" if needs_sec else pid
                    if not self._require_challenge(
                        sess,
                        path,
                        payload,
                        action="learn_proposal_approve",
                        target_fingerprint=target_fp,
                    ):
                        return
                    verified_payload = {
                        "user_approved": True,
                        "security_change_confirmed": needs_sec,
                        "conflict_resolution_confirmed": bool(payload.get("conflict_resolution_confirmed", False)),
                    }
                    self._send_json(HTTPStatus.OK, backend.approve_learn_proposal(pid, verified_payload))
                    return

                if path.startswith("/api/v1/learn/proposals/") and path.endswith("/reject"):
                    sess, ok = self._authorize_mutation(path, required_scope="learn:approve", owner_only=True)
                    if not ok or sess is None:
                        return
                    pid = urllib.parse.unquote(
                        path[len("/api/v1/learn/proposals/") : -len("/reject")]
                    ).strip("/")
                    self._send_json(HTTPStatus.OK, backend.reject_learn_proposal(pid, payload))
                    return

                if path == "/api/v1/tasks/plan":
                    sess, ok = self._authorize_mutation(path, required_scope="tasks:write")
                    if not ok or sess is None:
                        return
                    self._send_json(HTTPStatus.CREATED, backend.create_task_plan(payload))
                    return

                if path == "/api/v1/tasks/execute":
                    sess, ok = self._authorize_mutation(path, required_scope="tasks:execute")
                    if not ok or sess is None:
                        return
                    self._send_json(HTTPStatus.OK, backend.execute_task_workflow(payload))
                    return

                if path == "/api/v1/tasks/resume":
                    sess, ok = self._authorize_mutation(path, required_scope="tasks:execute", owner_only=True)
                    if not ok or sess is None:
                        return
                    tid = str(payload.get("task_id", "")).strip()
                    if not self._require_challenge(
                        sess,
                        path,
                        payload,
                        action="task_resume",
                        target_fingerprint=tid,
                    ):
                        return
                    verified_payload = {**payload, "confirm_user": True}
                    self._send_json(HTTPStatus.OK, backend.resume_durable_task(verified_payload))
                    return

                if path == "/api/v1/tasks/cancel":
                    sess, ok = self._authorize_mutation(path, required_scope="tasks:execute")
                    if not ok or sess is None:
                        return
                    self._send_json(HTTPStatus.OK, backend.cancel_durable_task(payload))
                    return

                if path == "/api/v1/agents/three/execute":
                    sess, ok = self._authorize_mutation(path, required_scope="agents:execute")
                    if not ok or sess is None:
                        return
                    self._send_json(HTTPStatus.OK, backend.execute_three_agent_workflow({**payload, "_verified_actor": sess["actor"]}))
                    return

                if path == "/api/v1/agents/scheduler/profile":
                    sess, ok = self._authorize_mutation(path, required_scope="agents:admin", owner_only=True)
                    if not ok or sess is None:
                        return
                    self._send_json(HTTPStatus.OK, backend.set_scheduler_profile(payload))
                    return


                if path == "/api/v1/security/challenge":
                    sess, ok = self._authorize_mutation(path, required_scope="security:admin", owner_only=True)
                    if not ok or sess is None:
                        return
                    action = str(payload.get("action") or "").strip()
                    if action not in _SUPPORTED_CHALLENGE_ACTIONS:
                        self._send_error_json(HTTPStatus.BAD_REQUEST, "INVALID_ACTION", "Desteklenmeyen güvenlik doğrulama eylemi.")
                        return
                    target = str(payload.get("target") or "").strip()
                    ch = backend.security_sessions.issue_challenge(
                        sid=sess["sid"],
                        action=action,
                        target_fingerprint=target,
                    )
                    backend.log_security_event(
                        "security.challenge_issued",
                        endpoint=path,
                        reason=f"{action}:{target or '*'}",
                        actor=sess["actor"],
                        remote_addr=remote,
                        status="ok",
                    )
                    self._send_json(HTTPStatus.OK, ch)
                    return

                if path == "/api/v1/security/pc-control":
                    sess, ok = self._authorize_mutation(path, required_scope="security:admin", owner_only=True)
                    if not ok or sess is None:
                        return
                    self._send_json(HTTPStatus.OK, backend.set_pc_control_mode(payload))
                    return

                if path == "/api/v1/security/read-only":
                    if not bool(payload.get("enabled", True)):
                        sess, ok = self._authorize_mutation(path, required_scope="security:admin", owner_only=True)
                        if not ok or sess is None:
                            return
                        if not self._require_challenge(sess, path, payload, action="read_only_disable"):
                            return
                        verified_payload = {**payload, "confirm_user": True, "_verified_actor": sess["actor"]}
                        self._send_json(HTTPStatus.OK, backend.toggle_read_only(verified_payload))
                        return
                    sess, ok = self._authorize_mutation(path, required_scope="security:emergency")
                    if not ok or sess is None:
                        return
                    verified_payload = {**payload, "_verified_actor": sess["actor"]}
                    self._send_json(HTTPStatus.OK, backend.toggle_read_only(verified_payload))
                    return

                if path == "/api/v1/security/kill-switch":
                    if not bool(payload.get("enabled", True)):
                        sess, ok = self._authorize_mutation(path, required_scope="security:admin", owner_only=True)
                        if not ok or sess is None:
                            return
                        if not self._require_challenge(sess, path, payload, action="kill_switch_disable"):
                            return
                        verified_payload = {**payload, "confirm_user": True, "_verified_actor": sess["actor"]}
                        self._send_json(HTTPStatus.OK, backend.toggle_kill_switch(verified_payload))
                        return
                    sess, ok = self._authorize_mutation(path, required_scope="security:emergency")
                    if not ok or sess is None:
                        return
                    verified_payload = {**payload, "_verified_actor": sess["actor"]}
                    self._send_json(HTTPStatus.OK, backend.toggle_kill_switch(verified_payload))
                    return

                if path == "/api/v1/intelligence/mode":
                    sess, ok = self._authorize_mutation(path, required_scope="security:admin", owner_only=True)
                    if not ok or sess is None:
                        return
                    raw_mode = str(payload.get("mode", "LOCAL")).strip().upper()
                    if raw_mode != "LOCAL":
                        if not self._require_challenge(
                            sess,
                            path,
                            payload,
                            action="operating_mode_change",
                            target_fingerprint=raw_mode,
                        ):
                            return
                        verified_payload = {**payload, "confirm_user": True}
                    else:
                        verified_payload = {**payload, "confirm_user": False}
                    self._send_json(HTTPStatus.OK, backend.set_operating_mode(verified_payload))
                    return


                if path == "/api/v1/intelligence/auto-routing":
                    sess, ok = self._authorize_mutation(path, required_scope="settings:write")
                    if not ok or sess is None:
                        return
                    self._send_json(HTTPStatus.OK, backend.set_auto_routing(payload))
                    return

                if path == "/api/v1/settings/providers/key":
                    sess, ok = self._authorize_mutation(path, required_scope="settings:secrets", owner_only=True)
                    if not ok or sess is None:
                        return
                    key_name = str(payload.get("key_name", "")).strip().lower()
                    if not self._require_challenge(
                        sess,
                        path,
                        payload,
                        action="provider_key_change",
                        target_fingerprint=key_name,
                    ):
                        return
                    self._send_json(HTTPStatus.OK, backend.configure_provider_key(payload))
                    return

                if path == "/api/v1/settings/providers/config":
                    sess, ok = self._authorize_mutation(path, required_scope="settings:write", owner_only=True)
                    if not ok or sess is None:
                        return
                    provider_name = str(payload.get("provider", "")).strip().lower()
                    if not self._require_challenge(
                        sess,
                        path,
                        payload,
                        action="provider_config_change",
                        target_fingerprint=provider_name,
                    ):
                        return
                    self._send_json(HTTPStatus.OK, backend.configure_provider_settings(payload))
                    return

                if path == "/api/v1/system/screen-snip":
                    sess, ok = self._authorize_mutation(path, required_scope="tasks:execute")
                    if not ok or sess is None:
                        return
                    self._send_json(
                        HTTPStatus.OK,
                        backend.capture_screen_snip(owner_id=sess["actor"]),
                    )
                    return

                if path == "/api/v1/memory":
                    sess, ok = self._authorize_mutation(path, required_scope="memory:write")
                    if not ok or sess is None:
                        return
                    self._send_json(
                        HTTPStatus.CREATED,
                        backend.add_user_memory(owner_id=sess["actor"], payload=payload),
                    )
                    return

                if path == "/api/v1/cloud/budget":
                    sess, ok = self._authorize_mutation(path, required_scope="budget:write", owner_only=True)
                    if not ok or sess is None:
                        return
                    if not self._require_challenge(sess, path, payload, action="cloud_budget_update"):
                        return
                    verified_payload = {**payload, "confirm_user": True}
                    self._send_json(HTTPStatus.OK, backend.update_cloud_budget(verified_payload))
                    return


            self._send_error_json(HTTPStatus.NOT_FOUND, "NOT_FOUND", f"API yolu bulunamadı: {path}")
        except _PayloadTooLargeError as exc:
            self._send_error_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "PAYLOAD_TOO_LARGE", str(exc))
        except (EmergencyStopError, ReadOnlyModeError) as exc:
            self._send_error_json(HTTPStatus.LOCKED, "EMERGENCY_STOP_BLOCKED", str(exc))
        except (SkillSecurityError, DocumentSecurityError, AccessDeniedError, SecretLeakError, PermissionError) as exc:
            self._send_error_json(HTTPStatus.FORBIDDEN, "SECURITY_DENIED", str(exc))
        except (KeyError, LookupError, FileNotFoundError) as exc:
            self._send_error_json(HTTPStatus.NOT_FOUND, "RESOURCE_NOT_FOUND", str(exc))
        except json.JSONDecodeError as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "INVALID_JSON", f"Geçersiz JSON gövde: {exc.msg}")
        except (UnsupportedDocumentError, DocumentIngestionError, SkillError, ValueError) as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "BAD_REQUEST", str(exc))
        except TimeoutError as exc:
            self._send_error_json(HTTPStatus.GATEWAY_TIMEOUT, "TIMEOUT", str(exc))
        except Exception as exc:
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, "INTERNAL_ERROR", str(exc))

    def _serve_static(self, rel_path: str) -> None:
        clean = urllib.parse.unquote(rel_path).split("?", 1)[0]
        if clean in {"", "/"}:
            clean = "/index.html"

        parts = [p for p in clean.lstrip("/").split("/") if p]
        if any(p in {".", ".."} or p.startswith(".") for p in parts):
            self._send_error_json(HTTPStatus.FORBIDDEN, "FORBIDDEN_PATH", "Geçersiz dosya yolu.")
            return

        candidate = (self.server.ui_dir / Path(*parts)).resolve()
        try:
            candidate.relative_to(self.server.ui_dir)
        except ValueError:
            self._send_error_json(HTTPStatus.FORBIDDEN, "FORBIDDEN_TRAVERSAL", "Kök dışına erişim engellendi.")
            return

        if candidate.suffix.lower() in _FORBIDDEN_STATIC_SUFFIXES:
            self._send_error_json(HTTPStatus.FORBIDDEN, "FORBIDDEN_EXTENSION", "Kaynak veya veritabanı dosyası sunulamaz.")
            return

        if not candidate.is_file():
            self._send_error_json(HTTPStatus.NOT_FOUND, "FILE_NOT_FOUND", "Dosya bulunamadı.")
            return

        mime, _ = mimetypes.guess_type(str(candidate))
        if candidate.suffix.lower() == ".webmanifest":
            mime = "application/manifest+json"
        elif candidate.suffix.lower() == ".svg":
            mime = "image/svg+xml"
        elif candidate.suffix.lower() == ".js":
            mime = "application/javascript; charset=utf-8"
        elif not mime:
            mime = "application/octet-stream"
        elif mime.startswith("text/") or mime == "application/json":
            mime = f"{mime}; charset=utf-8"

        data = candidate.read_bytes()
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self._send_security_headers(is_api=False)
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def _dispatch(self, method: str) -> None:
        self._next_csrf_header = None
        self._set_cookie_header = None
        if not self._validate_host_header():
            self._send_error_json(HTTPStatus.FORBIDDEN, "INVALID_HOST", "Yalnızca localhost / 127.0.0.1 izinli.")
            return
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/"):
            self._handle_api(method, parsed.path, urllib.parse.parse_qs(parsed.query))
            return
        if method != "GET":
            self._send_error_json(HTTPStatus.METHOD_NOT_ALLOWED, "METHOD_NOT_ALLOWED", "Yalnızca GET desteklenir.")
            return
        self._serve_static(parsed.path)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_PATCH(self) -> None:
        self._dispatch("PATCH")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def do_HEAD(self) -> None:
        if not self._validate_host_header():
            self.send_response(HTTPStatus.FORBIDDEN)
            self._send_security_headers(is_api=False)
            self.end_headers()
            return
        self.send_response(HTTPStatus.OK)
        self._send_security_headers(is_api=False)
        self.end_headers()

    def do_OPTIONS(self) -> None:
        if not self._validate_host_header():
            self.send_response(HTTPStatus.FORBIDDEN)
            self._send_security_headers(is_api=True)
            self.end_headers()
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Allow", "GET, POST, PUT, PATCH, DELETE, HEAD, OPTIONS")
        self._send_security_headers(is_api=True)
        self.end_headers()



"""HTTP route handlers for Chat, SSE Streaming, and Persistent Chat Sessions."""

from __future__ import annotations

import json
import threading
import urllib.parse
from http import HTTPStatus
from typing import Any


def handle_chat_routes(
    handler: Any,
    method: str,
    path: str,
    query: dict[str, list[str]],
    payload: dict[str, Any],
) -> bool:
    """Dispatch `/api/v1/chat*` routes. Returns True if handled."""
    backend = handler.server.backend

    if method == "GET":
        if path == "/api/v1/chat/pc-approvals":
            sess, ok = handler._authorize_read(path, required_scope=None)
            if not ok or sess is None:
                return True
            inc = (query.get("all") or ["0"])[0] in {"1", "true", "yes"}
            handler._send_json(HTTPStatus.OK, backend.list_pc_approvals(owner_id=sess["actor"], include_resolved=inc))
            return True
        if path == "/api/v1/chat/sessions":
            sess, ok = handler._authorize_read(path, required_scope=None)
            if not ok or sess is None:
                return True
            q = (query.get("q") or [None])[0]
            handler._send_json(HTTPStatus.OK, backend.list_chat_sessions(owner_id=sess["actor"], query=q))
            return True
        if path.startswith("/api/v1/chat/sessions/"):
            sess, ok = handler._authorize_read(path, required_scope=None)
            if not ok or sess is None:
                return True
            chat_sid = urllib.parse.unquote(path[len("/api/v1/chat/sessions/") :]).strip("/")
            handler._send_json(HTTPStatus.OK, backend.get_chat_session(chat_sid, owner_id=sess["actor"]))
            return True
        return False

    if method == "PATCH":
        if path.startswith("/api/v1/chat/sessions/") and "/messages/" in path:
            sess, ok = handler._authorize_mutation(path, required_scope="tasks:execute")
            if not ok or sess is None:
                return True
            rest = path[len("/api/v1/chat/sessions/") :]
            sid_part, _, mid_part = rest.partition("/messages/")
            chat_sid = urllib.parse.unquote(sid_part).strip("/")
            msg_id = urllib.parse.unquote(mid_part).strip("/")
            if not chat_sid or not msg_id or "/" in msg_id:
                handler._send_error_json(
                    HTTPStatus.BAD_REQUEST,
                    "INVALID_PATH",
                    "Geçersiz sohbet oturumu veya mesaj kimliği.",
                )
                return True
            handler._send_json(
                HTTPStatus.OK,
                backend.edit_chat_message(chat_sid, msg_id, owner_id=sess["actor"], payload=payload),
            )
            return True
        if path.startswith("/api/v1/chat/sessions/"):
            sess, ok = handler._authorize_mutation(path, required_scope="tasks:execute")
            if not ok or sess is None:
                return True
            chat_sid = urllib.parse.unquote(path[len("/api/v1/chat/sessions/") :]).strip("/")
            handler._send_json(
                HTTPStatus.OK,
                backend.rename_chat_session(chat_sid, owner_id=sess["actor"], payload=payload),
            )
            return True
        return False

    if method == "DELETE":
        if path.startswith("/api/v1/chat/sessions/"):
            sess, ok = handler._authorize_mutation(path, required_scope="tasks:execute")
            if not ok or sess is None:
                return True
            chat_sid = urllib.parse.unquote(path[len("/api/v1/chat/sessions/") :]).strip("/")
            handler._send_json(HTTPStatus.OK, backend.delete_chat_session(chat_sid, owner_id=sess["actor"]))
            return True
        return False

    if method == "POST":
        if path.startswith("/api/v1/chat/pc-approvals/") and path.endswith("/approve"):
            sess, ok = handler._authorize_mutation(path, required_scope="tasks:execute", owner_only=True)
            if not ok or sess is None:
                return True
            aid = urllib.parse.unquote(path[len("/api/v1/chat/pc-approvals/") : -len("/approve")]).strip("/")
            handler._send_json(
                HTTPStatus.OK,
                backend.approve_pc_action(aid, owner_id=sess["actor"], payload=payload),
            )
            return True

        if path.startswith("/api/v1/chat/pc-approvals/") and path.endswith("/reject"):
            sess, ok = handler._authorize_mutation(path, required_scope="tasks:execute", owner_only=True)
            if not ok or sess is None:
                return True
            aid = urllib.parse.unquote(path[len("/api/v1/chat/pc-approvals/") : -len("/reject")]).strip("/")
            handler._send_json(
                HTTPStatus.OK,
                backend.reject_pc_action(aid, owner_id=sess["actor"], payload=payload),
            )
            return True

        if path == "/api/v1/chat":
            sess, ok = handler._authorize_mutation(path, required_scope="tasks:execute")
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.OK, backend.chat({**payload, "_verified_actor": sess["actor"]}))
            return True

        if path == "/api/v1/chat/pc-approvals":
            sess, ok = handler._authorize_read(path, required_scope=None)
            if not ok or sess is None:
                return True
            inc = (query.get("all") or ["0"])[0] in {"1", "true", "yes"}
            handler._send_json(HTTPStatus.OK, backend.list_pc_approvals(owner_id=sess["actor"], include_resolved=inc))
            return True
        if path == "/api/v1/chat/sessions":
            sess, ok = handler._authorize_mutation(path, required_scope="tasks:execute")
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.CREATED, backend.create_chat_session(owner_id=sess["actor"], payload=payload))
            return True

        if path.startswith("/api/v1/chat/sessions/") and path.endswith("/compact"):
            sess, ok = handler._authorize_mutation(path, required_scope="tasks:execute")
            if not ok or sess is None:
                return True
            chat_sid = urllib.parse.unquote(
                path[len("/api/v1/chat/sessions/") : -len("/compact")]
            ).strip("/")
            if not chat_sid or "/" in chat_sid:
                handler._send_error_json(HTTPStatus.BAD_REQUEST, "INVALID_PATH", "Geçersiz sohbet oturumu kimliği.")
                return True
            handler._send_json(
                HTTPStatus.OK,
                backend.compact_chat_session(chat_sid, owner_id=sess["actor"], payload=payload),
            )
            return True

        if path.startswith("/api/v1/chat/sessions/") and path.endswith("/fork"):
            sess, ok = handler._authorize_mutation(path, required_scope="tasks:execute")
            if not ok or sess is None:
                return True
            chat_sid = urllib.parse.unquote(
                path[len("/api/v1/chat/sessions/") : -len("/fork")]
            ).strip("/")
            if not chat_sid or "/" in chat_sid:
                handler._send_error_json(HTTPStatus.BAD_REQUEST, "INVALID_PATH", "Geçersiz sohbet oturumu kimliği.")
                return True
            handler._send_json(
                HTTPStatus.CREATED,
                backend.fork_chat_session(chat_sid, owner_id=sess["actor"], payload=payload),
            )
            return True

        if path == "/api/v1/chat/stream":
            sess, ok = handler._authorize_mutation(path, required_scope="tasks:execute")
            if not ok or sess is None:
                return True
            stream_cancel = threading.Event()
            _, event_iter = backend.prepare_chat_stream(
                {**payload, "_verified_actor": sess["actor"]},
                cancel_event=stream_cancel,
            )
            next_csrf = getattr(handler, "_next_csrf_header", None)
            handler._next_csrf_header = None
            try:
                handler.send_response(HTTPStatus.OK)
                handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
                handler.send_header("Cache-Control", "no-cache")
                handler.send_header("Connection", "keep-alive")
                handler.send_header("X-Accel-Buffering", "no")
                if next_csrf:
                    handler.send_header("X-REYAI-CSRF", next_csrf)
                handler._send_security_headers(is_api=False)
                handler.end_headers()
                handler.close_connection = True
                for ev in event_iter:
                    frame = f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8")
                    handler.wfile.write(frame)
                    handler.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                stream_cancel.set()
                return True
            finally:
                stream_cancel.set()
            return True

    return False

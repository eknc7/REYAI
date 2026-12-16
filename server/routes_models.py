"""HTTP route handlers for Model Advisor, GGUF Downloads, Multi-Disk Target, and Embedded llama-server Runtime."""

from __future__ import annotations

from http import HTTPStatus
from typing import Any


def handle_models_routes(
    handler: Any,
    method: str,
    path: str,
    query: dict[str, list[str]],
    payload: dict[str, Any],
) -> bool:
    """Dispatch `/api/v1/models/*` and `/api/v1/intelligence/reconnect` routes. Returns True if handled."""
    backend = handler.server.backend

    if method == "GET":
        if path == "/api/v1/models/advisor":
            sess, ok = handler._authorize_read(path, required_scope=None)
            if not ok or sess is None:
                return True
            refresh = (query.get("refresh") or ["0"])[0] in {"1", "true", "yes"}
            td = (query.get("target_drive") or [None])[0]
            handler._send_json(HTTPStatus.OK, backend.get_model_advisor(refresh=refresh, target_drive=td))
            return True
        if path == "/api/v1/models/download/status":
            sess, ok = handler._authorize_read(path, required_scope=None)
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.OK, backend.get_model_download_status())
            return True
        if path == "/api/v1/models/search":
            sess, ok = handler._authorize_read(path, required_scope=None)
            if not ok or sess is None:
                return True
            q = (query.get("q") or [""])[0]
            raw_lim = (query.get("limit") or ["15"])[0]
            try:
                limit = int(raw_lim)
            except (TypeError, ValueError):
                limit = 15
            handler._send_json(HTTPStatus.OK, backend.search_hf_gguf_models(query=q, limit=limit))
            return True
        if path == "/api/v1/models/repo-files":
            sess, ok = handler._authorize_read(path, required_scope=None)
            if not ok or sess is None:
                return True
            repo_id = (query.get("repo_id") or [""])[0]
            handler._send_json(HTTPStatus.OK, backend.list_hf_repo_gguf_files(repo_id=repo_id))
            return True
        if path == "/api/v1/models/settings":
            sess, ok = handler._authorize_read(path, required_scope=None)
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.OK, backend.get_generation_settings())
            return True
        return False

    if method == "DELETE":
        if path == "/api/v1/models/local":
            sess, ok = handler._authorize_mutation(path, required_scope="settings:write", owner_only=True)
            if not ok or sess is None:
                return True
            target_fp = str(payload.get("gguf_path") or payload.get("path") or "").strip()
            if not handler._require_challenge(sess, path, payload, action="model_gguf_delete", target_fingerprint=target_fp):
                return True
            handler._send_json(HTTPStatus.OK, backend.delete_local_gguf_model(payload))
            return True
        return False

    if method == "POST":
        if path == "/api/v1/intelligence/reconnect":
            sess, ok = handler._authorize_mutation(path, required_scope="settings:write")
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.OK, backend.reconnect_local_llm())
            return True

        if path == "/api/v1/models/runtime/start":
            sess, ok = handler._authorize_mutation(path, required_scope="settings:write", owner_only=True)
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.OK, backend.start_llama_runtime(payload))
            return True

        if path == "/api/v1/models/runtime/stop":
            sess, ok = handler._authorize_mutation(path, required_scope="settings:write", owner_only=True)
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.OK, backend.stop_llama_runtime())
            return True

        if path == "/api/v1/models/runtime/auto-start":
            sess, ok = handler._authorize_mutation(path, required_scope="settings:write", owner_only=True)
            if not ok or sess is None:
                return True
            bg = bool(payload.get("background", False))
            handler._send_json(HTTPStatus.OK, backend.ensure_default_local_model_ready(background=bg))
            return True

        if path == "/api/v1/models/download/target":
            sess, ok = handler._authorize_mutation(path, required_scope="settings:write", owner_only=True)
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.OK, backend.set_model_download_target(payload))
            return True

        if path == "/api/v1/models/download":
            sess, ok = handler._authorize_mutation(path, required_scope="settings:write", owner_only=True)
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.ACCEPTED, backend.start_model_download(payload))
            return True

        if path == "/api/v1/models/download/pause":
            sess, ok = handler._authorize_mutation(path, required_scope="settings:write", owner_only=True)
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.OK, backend.pause_model_download())
            return True

        if path == "/api/v1/models/download/resume":
            sess, ok = handler._authorize_mutation(path, required_scope="settings:write", owner_only=True)
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.OK, backend.resume_model_download())
            return True

        if path == "/api/v1/models/download/cancel":
            sess, ok = handler._authorize_mutation(path, required_scope="settings:write", owner_only=True)
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.OK, backend.cancel_model_download())
            return True

        if path == "/api/v1/models/settings":
            sess, ok = handler._authorize_mutation(path, required_scope="settings:write")
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.OK, backend.update_generation_settings(payload))
            return True

        if path == "/api/v1/models/local/delete":
            sess, ok = handler._authorize_mutation(path, required_scope="settings:write", owner_only=True)
            if not ok or sess is None:
                return True
            target_fp = str(payload.get("gguf_path") or payload.get("path") or "").strip()
            if not handler._require_challenge(sess, path, payload, action="model_gguf_delete", target_fingerprint=target_fp):
                return True
            handler._send_json(HTTPStatus.OK, backend.delete_local_gguf_model(payload))
            return True

    return False

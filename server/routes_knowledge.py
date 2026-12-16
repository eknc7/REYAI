"""HTTP route handlers for Personal Knowledge (RAG), Document Chunks Inspector, and Natural-Language Skill Builder."""

from __future__ import annotations

import urllib.parse
from http import HTTPStatus
from typing import Any


def handle_knowledge_routes(
    handler: Any,
    method: str,
    path: str,
    query: dict[str, list[str]],
    payload: dict[str, Any],
) -> bool:
    """Dispatch `/api/v1/knowledge/*` and `/api/v1/skill-builder/*` routes. Returns True if handled."""
    backend = handler.server.backend

    if method == "GET":
        if path == "/api/v1/knowledge/documents":
            sess, ok = handler._authorize_read(path, required_scope="knowledge:read")
            if not ok or sess is None:
                return True
            sc = (query.get("scope") or [None])[0]
            handler._send_json(HTTPStatus.OK, backend.list_knowledge_documents(owner_id=sess["actor"], scope=sc))
            return True
        if path.startswith("/api/v1/knowledge/documents/") and path.endswith("/chunks"):
            sess, ok = handler._authorize_read(path, required_scope="knowledge:read")
            if not ok or sess is None:
                return True
            doc_id = urllib.parse.unquote(
                path[len("/api/v1/knowledge/documents/") : -len("/chunks")]
            ).strip("/")
            raw_page = (query.get("page") or [None])[0]
            page_num = int(raw_page) if raw_page is not None and str(raw_page).strip().isdigit() else None
            raw_lim = (query.get("limit") or ["40"])[0]
            lim = int(raw_lim) if str(raw_lim).strip().isdigit() else 40
            handler._send_json(
                HTTPStatus.OK,
                backend.inspect_knowledge_document(
                    owner_id=sess["actor"],
                    doc_id=doc_id,
                    page_number=page_num,
                    limit=lim,
                ),
            )
            return True
        if path == "/api/v1/knowledge/profiles":
            sess, ok = handler._authorize_read(path, required_scope="knowledge:read")
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.OK, backend.get_professional_profile(owner_id=sess["actor"]))
            return True
        if path == "/api/v1/skill-builder/skills":
            sess, ok = handler._authorize_read(path, required_scope="skills:read")
            if not ok or sess is None:
                return True
            cls = (query.get("classification") or [None])[0]
            handler._send_json(HTTPStatus.OK, backend.list_user_skills(owner_id=sess["actor"], classification=cls))
            return True
        if path == "/api/v1/rag/watch-folders":
            sess, ok = handler._authorize_read(path, required_scope="knowledge:read")
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.OK, backend.list_watch_folders(owner_id=sess["actor"]))
            return True
        if path.startswith("/api/v1/skill-builder/skills/"):
            sess, ok = handler._authorize_read(path, required_scope="skills:read")
            if not ok or sess is None:
                return True
            skill_id = urllib.parse.unquote(path[len("/api/v1/skill-builder/skills/") :]).strip("/")
            handler._send_json(HTTPStatus.OK, backend.get_user_skill(owner_id=sess["actor"], skill_id=skill_id))
            return True
        return False

    if method == "PUT":
        if path.startswith("/api/v1/skill-builder/skills/"):
            sess, ok = handler._authorize_mutation(path, required_scope="skills:write", owner_only=True)
            if not ok or sess is None:
                return True
            skill_id = urllib.parse.unquote(path[len("/api/v1/skill-builder/skills/") :]).strip("/")
            existing_sk = backend.skill_builder.get_skill(skill_id, owner_id=sess["actor"])
            if existing_sk.get("status") == "active":
                if not handler._require_challenge(
                    sess,
                    path,
                    payload,
                    action="skill_builder_update",
                    target_fingerprint=skill_id,
                ):
                    return True
            handler._send_json(
                HTTPStatus.OK,
                backend.update_user_skill(owner_id=sess["actor"], skill_id=skill_id, payload=payload),
            )
            return True
        return False

    if method == "PATCH":
        if path.startswith("/api/v1/rag/watch-folders/"):
            sess, ok = handler._authorize_mutation(path, required_scope="knowledge:write")
            if not ok or sess is None:
                return True
            fid = urllib.parse.unquote(path[len("/api/v1/rag/watch-folders/") :]).strip("/")
            if not fid or "/" in fid:
                handler._send_error_json(HTTPStatus.BAD_REQUEST, "INVALID_PATH", "Geçersiz klasör kimliği.")
                return True
            handler._send_json(
                HTTPStatus.OK,
                backend.update_watch_folder(owner_id=sess["actor"], folder_id=fid, payload=payload),
            )
            return True
        return False

    if method == "DELETE":
        if path.startswith("/api/v1/rag/watch-folders/"):
            sess, ok = handler._authorize_mutation(path, required_scope="knowledge:write")
            if not ok or sess is None:
                return True
            fid = urllib.parse.unquote(path[len("/api/v1/rag/watch-folders/") :]).strip("/")
            if not fid or "/" in fid:
                handler._send_error_json(HTTPStatus.BAD_REQUEST, "INVALID_PATH", "Geçersiz klasör kimliği.")
                return True
            handler._send_json(
                HTTPStatus.OK,
                backend.delete_watch_folder(owner_id=sess["actor"], folder_id=fid, payload=payload),
            )
            return True
        if path.startswith("/api/v1/knowledge/documents/"):
            sess, ok = handler._authorize_mutation(path, required_scope="knowledge:write", owner_only=True)
            if not ok or sess is None:
                return True
            doc_id = urllib.parse.unquote(path[len("/api/v1/knowledge/documents/") :]).strip("/")
            if not handler._require_challenge(
                sess,
                path,
                payload,
                action="knowledge_doc_delete",
                target_fingerprint=doc_id,
            ):
                return True
            handler._send_json(HTTPStatus.OK, backend.delete_knowledge_document(owner_id=sess["actor"], doc_id=doc_id))
            return True
        if path.startswith("/api/v1/skill-builder/skills/"):
            sess, ok = handler._authorize_mutation(path, required_scope="skills:write", owner_only=True)
            if not ok or sess is None:
                return True
            skill_id = urllib.parse.unquote(path[len("/api/v1/skill-builder/skills/") :]).strip("/")
            if not handler._require_challenge(
                sess,
                path,
                payload,
                action="skill_builder_delete",
                target_fingerprint=skill_id,
            ):
                return True
            handler._send_json(HTTPStatus.OK, backend.delete_user_skill(owner_id=sess["actor"], skill_id=skill_id))
            return True
        return False

    if method == "POST":
        if path == "/api/v1/rag/watch-folders":
            sess, ok = handler._authorize_mutation(path, required_scope="knowledge:write")
            if not ok or sess is None:
                return True
            handler._send_json(
                HTTPStatus.CREATED,
                backend.add_watch_folder(owner_id=sess["actor"], payload=payload),
            )
            return True

        if path in {"/api/v1/knowledge/documents/upload", "/api/v1/knowledge/upload"}:
            sess, ok = handler._authorize_mutation(path, required_scope="knowledge:write")
            if not ok or sess is None:
                return True
            handler._send_json(
                HTTPStatus.CREATED,
                backend.upload_knowledge_document(owner_id=sess["actor"], payload=payload),
            )
            return True

        if path == "/api/v1/knowledge/documents/import-path":
            sess, ok = handler._authorize_mutation(path, required_scope="knowledge:write", owner_only=True)
            if not ok or sess is None:
                return True
            handler._send_json(
                HTTPStatus.CREATED,
                backend.import_knowledge_path(owner_id=sess["actor"], payload=payload),
            )
            return True

        if path == "/api/v1/knowledge/search":
            sess, ok = handler._authorize_mutation(path, required_scope="knowledge:read")
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.OK, backend.search_knowledge(owner_id=sess["actor"], payload=payload))
            return True

        if path == "/api/v1/knowledge/ask":
            sess, ok = handler._authorize_mutation(path, required_scope="knowledge:read")
            if not ok or sess is None:
                return True
            handler._send_json(HTTPStatus.OK, backend.ask_knowledge(owner_id=sess["actor"], payload=payload))
            return True

        if path == "/api/v1/knowledge/profiles":
            sess, ok = handler._authorize_mutation(path, required_scope="settings:write")
            if not ok or sess is None:
                return True
            handler._send_json(
                HTTPStatus.OK,
                backend.upsert_professional_profile(owner_id=sess["actor"], payload=payload),
            )
            return True

        if path == "/api/v1/skill-builder/draft":
            sess, ok = handler._authorize_mutation(path, required_scope="skills:write")
            if not ok or sess is None:
                return True
            handler._send_json(
                HTTPStatus.CREATED,
                backend.draft_user_skill(owner_id=sess["actor"], payload=payload),
            )
            return True

        if path.startswith("/api/v1/skill-builder/skills/") and path.endswith("/approve"):
            sess, ok = handler._authorize_mutation(path, required_scope="skills:write", owner_only=True)
            if not ok or sess is None:
                return True
            skill_id = urllib.parse.unquote(
                path[len("/api/v1/skill-builder/skills/") : -len("/approve")]
            ).strip("/")
            if not handler._require_challenge(
                sess,
                path,
                payload,
                action="skill_builder_approve",
                target_fingerprint=skill_id,
            ):
                return True
            handler._send_json(HTTPStatus.OK, backend.approve_user_skill(owner_id=sess["actor"], skill_id=skill_id))
            return True

        if path.startswith("/api/v1/skill-builder/skills/") and path.endswith("/status"):
            sess, ok = handler._authorize_mutation(path, required_scope="skills:write", owner_only=True)
            if not ok or sess is None:
                return True
            skill_id = urllib.parse.unquote(
                path[len("/api/v1/skill-builder/skills/") : -len("/status")]
            ).strip("/")
            handler._send_json(
                HTTPStatus.OK,
                backend.set_user_skill_status(owner_id=sess["actor"], skill_id=skill_id, payload=payload),
            )
            return True

    return False

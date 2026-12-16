"""Personal Knowledge (RAG), document chunk inspector, user skill builder, and professional profile mixin."""

from __future__ import annotations

import base64
from typing import Any

from data_governance import SensitivityLevel
from personal_knowledge import MAX_DOCUMENT_BYTES, DocumentIngestionError


class KnowledgeBackendMixin:
    """Personal knowledge documents, RAG search/ask, chunks inspector, and natural-language skills."""

    def inspect_knowledge_document(
        self,
        *,
        owner_id: str,
        doc_id: str,
        page_number: int | None = None,
        limit: int = 40,
    ) -> dict[str, Any]:
        return self.knowledge_engine.inspect_document(
            doc_id,
            owner_id=owner_id,
            page_number=page_number,
            limit=limit,
        )


    # ------------------------------------------------------------------
    # Phase J — Personal Knowledge (RAG) & Natural-Language Skill Builder
    # ------------------------------------------------------------------
    def list_knowledge_documents(self, *, owner_id: str, scope: str | None = None) -> dict[str, Any]:
        docs = self.knowledge_engine.list_documents(owner_id=owner_id, scope=scope)
        return {"documents": docs, "count": len(docs)}

    def upload_knowledge_document(self, *, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        filename = str(payload.get("filename", "")).strip()
        if not filename:
            raise ValueError("filename zorunludur.")
        b64 = payload.get("content_base64")
        txt = payload.get("content_text")
        if isinstance(b64, str) and b64.strip():
            try:
                raw_bytes = base64.b64decode(b64.strip(), validate=True)
            except Exception as exc:
                raise ValueError("Geçersiz content_base64 verisi.") from exc
        elif isinstance(txt, str):
            raw_bytes = txt.encode("utf-8")
        else:
            raise ValueError("content_base64 veya content_text zorunludur.")
        if not raw_bytes:
            raise DocumentIngestionError("Boş dosya yüklenemez.")
        if len(raw_bytes) > MAX_DOCUMENT_BYTES:
            raise DocumentIngestionError(
                f"Dosya boyutu 20 MB sınırını aşıyor ({len(raw_bytes)} > {MAX_DOCUMENT_BYTES} bayt)."
            )
        scope = str(payload.get("scope", "personal")).strip().lower()
        sens = SensitivityLevel(str(payload.get("sensitivity", "confidential")).strip().lower())
        res = self.knowledge_engine.ingest_bytes(
            owner_id=owner_id,
            filename=filename,
            raw_bytes=raw_bytes,
            scope=scope,
            sensitivity=sens,
        )
        self.task_logger.log(
            f"knowledge upload {res['filename']}",
            "başarılı",
            f"status={res['status']} chunks={res['chunk_count']}",
            owner_id=owner_id,
        )
        return res

    def import_knowledge_path(self, *, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        fpath = str(payload.get("file_path", "")).strip()
        if not fpath:
            raise ValueError("file_path zorunludur.")
        scope = str(payload.get("scope", "personal")).strip().lower()
        sens = SensitivityLevel(str(payload.get("sensitivity", "confidential")).strip().lower())
        res = self.knowledge_engine.import_file(
            owner_id=owner_id,
            file_path=fpath,
            scope=scope,
            sensitivity=sens,
        )
        self.task_logger.log(f"knowledge import {res['filename']}", "başarılı", f"status={res['status']}", owner_id=owner_id)
        return res

    def search_knowledge(self, *, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        query = str(payload.get("query", "")).strip()
        scope = payload.get("scope")
        top_k = int(payload.get("top_k") or 5)
        return self.knowledge_engine.search(query, owner_id=owner_id, scope=scope, top_k=top_k)

    def ask_knowledge(self, *, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        query = str(payload.get("query", "")).strip()
        scope = payload.get("scope")
        doc_id = payload.get("doc_id")
        top_k = int(payload.get("top_k") or 5)
        use_llm = bool(payload.get("use_llm", True))
        fast_mode = bool(payload.get("fast_mode", True))
        return self.knowledge_engine.answer_query(
            query,
            owner_id=owner_id,
            scope=scope,
            doc_id=doc_id,
            top_k=top_k,
            model_gateway=self.model_gateway if use_llm else None,
            preferred_provider=payload.get("preferred_provider"),
            preferred_model=payload.get("preferred_model"),
            fast_mode=fast_mode,
        )

    def delete_knowledge_document(self, *, owner_id: str, doc_id: str) -> dict[str, Any]:
        res = self.knowledge_engine.delete_document(doc_id, owner_id=owner_id)
        self.task_logger.log(f"knowledge delete {doc_id}", "başarılı", res.get("filename", ""), owner_id=owner_id)
        return res

    def list_user_skills(self, *, owner_id: str, classification: str | None = None) -> dict[str, Any]:
        items = self.skill_builder.list_skills(owner_id=owner_id, classification=classification, include_inactive=True)
        return {"skills": items, "count": len(items)}

    def get_user_skill(self, *, owner_id: str, skill_id: str) -> dict[str, Any]:
        return {"skill": self.skill_builder.get_skill(skill_id, owner_id=owner_id)}

    def draft_user_skill(self, *, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        instruction = str(payload.get("instruction", "")).strip()
        classification = str(payload.get("classification", "professional")).strip().lower()
        name_hint = payload.get("name_hint")
        output_format = payload.get("output_format")
        docs = payload.get("source_document_ids") or ()
        sk = self.skill_builder.create_draft_from_natural_language(
            owner_id=owner_id,
            instruction=instruction,
            classification=classification,
            name_hint=name_hint,
            source_document_ids=docs,
            output_format=output_format,
        )
        self.task_logger.log(f"skill-builder draft {sk['name']}", "başarılı", sk["classification"], owner_id=owner_id)
        return {"skill": sk}

    def approve_user_skill(self, *, owner_id: str, skill_id: str) -> dict[str, Any]:
        sk = self.skill_builder.approve_and_activate(skill_id, owner_id=owner_id, user_approved=True)
        self.task_logger.log(f"skill-builder approve {skill_id}", "başarılı", sk["name"], owner_id=owner_id)
        return {"skill": sk}

    def update_user_skill(self, *, owner_id: str, skill_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        sk = self.skill_builder.update_skill(
            skill_id,
            owner_id=owner_id,
            description=payload.get("description"),
            purpose=payload.get("purpose"),
            triggers=payload.get("triggers"),
            workflow_steps=payload.get("workflow_steps"),
            output_format=payload.get("output_format"),
            classification=payload.get("classification"),
        )
        self.task_logger.log(f"skill-builder update {skill_id}", "başarılı", f"v{sk['version']}", owner_id=owner_id)
        return {"skill": sk}

    def set_user_skill_status(self, *, owner_id: str, skill_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        status = str(payload.get("status", "")).strip().lower()
        sk = self.skill_builder.set_status(skill_id, owner_id=owner_id, status=status)
        self.task_logger.log(f"skill-builder status {skill_id}", "başarılı", status, owner_id=owner_id)
        return {"skill": sk}

    def delete_user_skill(self, *, owner_id: str, skill_id: str) -> dict[str, Any]:
        res = self.skill_builder.delete_skill(skill_id, owner_id=owner_id)
        self.task_logger.log(f"skill-builder delete {skill_id}", "başarılı", "deleted", owner_id=owner_id)
        return res

    def get_professional_profile(self, *, owner_id: str) -> dict[str, Any]:
        return {"profile": self.skill_builder.get_profile(owner_id=owner_id)}

    def upsert_professional_profile(self, *, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        prof = self.skill_builder.upsert_profile(
            owner_id=owner_id,
            profession=str(payload.get("profession", "")),
            display_title=str(payload.get("display_title", "")),
            working_rules=payload.get("working_rules") or (),
            output_preferences=str(payload.get("output_preferences", "")),
            default_scope=str(payload.get("default_scope", "professional")),
        )
        self.task_logger.log(f"profile upsert {owner_id}", "başarılı", prof["profession"], owner_id=owner_id)
        return {"profile": prof}

    # ------------------------------------------------------------------
    # Automatic Watch Folder (0 MB VRAM CPU/ONNX RAG)
    # ------------------------------------------------------------------
    def list_watch_folders(self, *, owner_id: str) -> dict[str, Any]:
        folders = self.watch_folders.list_folders(owner_id=owner_id)
        return {"folders": folders, "count": len(folders)}

    def add_watch_folder(self, *, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        raw_path = str(payload.get("path") or payload.get("folder_path") or "").strip()
        scope = str(payload.get("scope") or "personal").strip().lower()
        enabled = bool(payload.get("enabled", True))
        scan_now = bool(payload.get("scan_now", True))
        res = self.watch_folders.add_folder(
            owner_id=owner_id,
            path=raw_path,
            scope=scope,
            enabled=enabled,
            scan_now=scan_now,
        )
        self.task_logger.log(
            f"rag watch-folder add {res['folder']['folder_id']}",
            "başarılı",
            res["folder"]["path"][:120],
            owner_id=owner_id,
        )
        return res

    def update_watch_folder(
        self,
        *,
        owner_id: str,
        folder_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        enabled = bool(payload["enabled"]) if "enabled" in payload else None
        rescan = bool(payload.get("rescan", False)) or str(payload.get("action") or "").strip().lower() == "rescan"
        res = self.watch_folders.update_folder(
            folder_id,
            owner_id=owner_id,
            enabled=enabled,
            rescan=rescan,
        )
        self.task_logger.log(
            f"rag watch-folder update {folder_id}",
            "başarılı",
            f"enabled={res['folder']['enabled']} rescan={rescan}",
            owner_id=owner_id,
        )
        return res

    def delete_watch_folder(
        self,
        *,
        owner_id: str,
        folder_id: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        remove_docs = bool((payload or {}).get("remove_indexed_docs", False))
        res = self.watch_folders.delete_folder(
            folder_id,
            owner_id=owner_id,
            remove_indexed_docs=remove_docs,
        )
        self.task_logger.log(
            f"rag watch-folder delete {folder_id}",
            "başarılı",
            f"removed_docs={res.get('removed_docs', 0)}",
            owner_id=owner_id,
        )
        return res



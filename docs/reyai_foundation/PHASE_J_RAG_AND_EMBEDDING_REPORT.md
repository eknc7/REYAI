# PHASE J — RAG & EMBEDDING REPORT (J1–J3)

- **Date:** 2026-12-07
- **Module:** `personal_knowledge.py`
- **Database:** `state/personal_knowledge.sqlite` (`kb_documents`, `kb_chunks`, `kb_embeddings`, `kb_chunks_fts`)

## 1. Document Parsing & Safety Guards (J1)
- **Supported Formats (Stdlib Zero-New-Package):** `.pdf` (pure-Python stream + `/FlateDecode` zlib + `/ToUnicode` CMap + page tracking), `.docx` (`word/document.xml` headings, paragraphs, tables, page breaks), `.xlsx` (`xl/workbook.xml`, `sharedStrings.xml`, `sheet*.xml`), `.csv`, `.txt`, `.md`.
- **Fail-Closed Rejections:**
  - Legacy `.xls`: Raises `UnsupportedDocumentError("UNSUPPORTED_LEGACY_XLS: ...")` because `xlrd` is not installed.
  - Encrypted PDF (`/Encrypt`): Rejected (`DocumentSecurityError`).
  - XXE (`<!DOCTYPE` / `<!ENTITY`): Rejected (`DocumentSecurityError`).
  - Zip-bomb (`> 500` entries or `> 25 MB` uncompressed) & oversize (`> 5 MB` upload, `> 10 MB` zlib stream): Rejected.
  - Image-only PDFs with no extractable text: Honestly marked `no_extractable_text` (`NO_EXTRACTABLE_TEXT` warning).

## 2. Live Embedding Model Verification (J2)
- **Model:** `text-embedding-nomic-embed-text-v1.5` via `http://127.0.0.1:1234/v1/embeddings`.
- **Live Verification:**
  - Direct probe: `HTTP 200`, `dim=768`.
  - Live integration test (`test_phase_j_live_lmstudio_rag_and_skills`): **`PASSED in 11.58s`** using real `text-embedding-nomic-embed-text-v1.5` vectors + real `qwen/qwen3.5-4b` grounded answering (`citations[0].filename == "ik_politikasi.pdf"`, `page_number == 2`, `used_llm == True`).
- **Honest Fallback:** If LM Studio embeddings are unreachable, `embedding_mode` is recorded honestly as `"lexical_only"` (never disguised as live vectors).

## 3. Hybrid Search, Reranking & Citations (J2–J3)
- Combines SQLite float32 cosine similarity + FTS5 BM25 keyword search via Reciprocal Rank Fusion (`RRF, k=60`) and `_rerank_candidates()`.
- **Grounded Answering:** Refuses cleanly (`sufficient_evidence=False`, `citations=[]`) when evidence is insufficient; otherwise wraps chunks in `DATA_ONLY_NEVER_EXECUTE` with `filename`, `page_number`, `section`, and `excerpt`.
- **Lifecycle:** Duplicate `(owner_id, scope, filename, sha256)` -> `duplicate_skipped`; updated content -> atomic `updated`; delete -> cascading removal across `kb_documents`, `kb_chunks`, `kb_embeddings`, and `kb_chunks_fts`.

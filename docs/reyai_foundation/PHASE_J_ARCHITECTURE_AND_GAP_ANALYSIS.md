# PHASE J — ARCHITECTURE & GAP ANALYSIS

- **Date:** 2026-12-07
- **Scope:** Integration of Personal Knowledge (RAG), Natural-Language Skill Builder, Professional Profiles, `/learn` UI, and FATİH/SMYRAL/PHALYON coordination without duplicating existing modules or breaking Phase I security.

## 1. Existing Modules Reused vs Gaps Closed

| Existing Module | Reused Capability | Phase J Gap Identified & Closed |
|---|---|---|
| `data_governance.py` | `UntrustedContent` (`DATA_ONLY_NEVER_EXECUTE`), `detect_prompt_injection_signals`, `assert_no_forbidden_secrets`, `DataProvenance` | Applied to all ingested personal/corporate documents, search chunks, and Skill Builder inputs. |
| `privacy_policy.py` | `OperatingMode` (`LOCAL` / `HYBRID` / `CLOUD_PRIORITY`) | Enforced in `PersonalKnowledgeEngine.answer_query` so personal documents stay on localhost in `LOCAL` mode. |
| `emergency_stop.py` | `EmergencyStopController` | Enforced on `ingest_bytes`, `import_file`, `delete_document`, `search`, `answer_query`, `create_draft`, `approve`, `update`, `delete`. |
| `permissions.py` | `PermissionManager`, `validate_safe_path_syntax`, `_is_reparse_point` | Enforced on local file imports (`import_file`) to block symlink/reparse and path traversal. |
| `skill_manager.py` & `learning_system.py` | Global/Project Markdown skills & 10-step `/learn` proposal pipeline | Kept intact; complemented with `skill_builder.py` for non-technical natural-language personal/professional/corporate skills and profiles. |
| `agent_registry.py`, `agent_tools.py`, `three_agent_runtime.py` | 3-agent orchestration, HMAC `caller_token`, audited tool execution | Added `kb:read` + `knowledge_search` tool + `SkillBuilderEngine` matching into FATİH -> SMYRAL -> PHALYON -> FATİH flow. |
| `model_foundry.py` | Future LoRA/QLoRA contract | Kept untouched (explicitly out of scope for Phase J; never conflated with RAG or Skills). |

## 2. Three Non-Interchangeable Personalization Layers

1. **Layer A — Personal Knowledge (`personal_knowledge.py`, RAG):** Stores factual content from user documents (PDF, DOCX, TXT, MD, CSV, XLSX) with page/section citations.
2. **Layer B — Skills & Professional Rules (`skill_builder.py` + `skill_manager.py`):** Stores *how* REYAI should work (workflow steps, output format, triggers, permission boundaries) taught in natural language.
3. **Layer C — Model Fine-Tuning (`model_foundry.py`, LoRA/QLoRA):** Out of scope in Phase J; reserved for future weight adaptation.

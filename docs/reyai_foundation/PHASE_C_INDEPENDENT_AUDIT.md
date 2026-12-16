# REYAI PHASE C — INDEPENDENT DEEP AUDIT

**Auditor:** Neon (High)  
**Implementer:** Hydrogen (High)  
**Date:** 2026-12-07  
**Scope:** Full line-by-line verification of Phase B modules, live integrations, security boundaries, and real test/runtime behavior in `m:\LocalAI\agent_system`.

---

## 1. Initial Phase B vs Reality Findings

Phase B reported `567 passed, 17 skipped` and `audit_static_production_invariants() == (True, ())`. Both claims were **independently verified true** at Phase C start. However, deep forensic inspection revealed that **many Phase B modules were isolated prototypes or read-only status shells**:

| Module | Phase B Claim | Phase C Forensic Reality at Start | Phase C Disposition |
|---|---|---|---|
| `reyai_ui_server.py` (`chat`) | Wired to `ModelGateway` | **BYPASS (P0):** `chat()` called `self.llm_client.generate()` directly, bypassing `ModelGateway`, `PrivacyPolicyEngine`, `BudgetManager`, and `TelemetryCollector`. | **FIXED:** `chat()` now routes through `ModelGateway.generate()`. |
| `model_gateway.py` (`LMStudioAdapter`) | `READY_LOCAL` | **FALSE POSITIVE (P0):** Hardcoded `available=True`, returning `READY_LOCAL` even when LM Studio was offline. | **FIXED:** Dynamic `/v1/models` health probe returning `UNAVAILABLE` (`NOT_AVAILABLE`) when offline; `live_verified=False` on mocks. |
| `model_gateway.py` (Cloud Adapters) | OpenAI/Anthropic/Gemini ready | **INCOMPLETE (P0/P1):** OpenAI REST `output[].content[].text` unparsed; Anthropic/Gemini lacked streaming; Gemini ignored `tools`; `_default_http_transport` allowed redirects/proxies; `system_prompt`/`tools` not secret-scanned; `prepare_cloud_payload()` dead code. | **FIXED:** All 4 adapters hardened with `_NoRedirectHandler` + `ProxyHandler({})`, SSE parsers, REST fallback, combined secret/PII scanning, and `prepare_cloud_payload()` enforcement. |
| `privacy_policy.py` | 3 modes, 5 data classes | **BYPASSABLE (P0):** Unsigned/forgeable `EgressConsent`, replayable infinitely within TTL, PII didn't floor-upgrade `declared_class=GENERAL`, TC Kimlik/IBAN unredacted, `sk-proj-`/`AIza` regex gaps in `data_governance.py`. | **FIXED:** HMAC-signed `EgressConsent`, single-use consumption, Kill Switch revocation, PII floor (`PRIVATE_USER`), TC Kimlik & IBAN redaction, `sk-`/`AIza`/`JWT` detection. |
| `budget_manager.py` | Hard limits enforced | **TOCTOU RACE + BYPASS (P0):** `check_budget()` + `record_spend()` non-atomic; `NaN`/negative/`0.0` unknown cost bypassed limits. | **FIXED:** `BEGIN IMMEDIATE` `reserve_budget` / `settle_reservation` / `release_reservation`, finite non-negative validation, unknown cost fail-closed. |
| `cloud_compute.py` & `resource_manager.py` | Budget-gated & auto-cleaned | **DISCARDED POLICY (P0/P1):** `resource_policy.evaluate()` return value discarded; `job.command` unscanned; no SQLite job persistence or orphan recovery. | **FIXED:** `ResourceRoutingPolicy` enforced, `job.command` scanned & sanitized, SQLite `cloud_jobs` + `detect_orphaned_resources()` / `reconcile_orphans()`. |
| `durable_task_engine.py` | Crash recovery & file locks | **CRASH + BYPASS (P0):** `recover_interrupted_tasks()` crashed on `VALIDATING -> WAITING`; no `EmergencyStopController`; uncanonicalized lock paths (`..` bypass); no lock TTL. | **FIXED:** `VALIDATING -> WAITING` allowed, `EmergencyStopController` halt revoker, canonical `realpath` locks with TTL, `resume_task()` re-verification. |
| `agent_registry.py` | Privilege-bounded handoffs | **SPOOFABLE (P0):** `from_agent="neon"` spoofable; `task:assign` unchecked; `PermissionManager` bypassed; cyclic delegation allowed; built-in agents overwritable. | **FIXED:** HMAC caller tokens, `task:assign` enforcement, cycle/depth/concurrency/cost guards, `PermissionManager` path validation, atomic lock rollback. |
| `emergency_stop.py` | Kill switch & read-only | **RAM-ONLY + RESETTABLE (P0):** Lost on restart; `confirm_user=True` resettable by any actor; `set_operating_mode`/`set_auto_routing` unchecked. | **FIXED:** Optional persistent `state_path` (fail-closed on corruption), revoker registry, forbidden agent actor rejection, UI endpoint guards. |
| `mcp_and_computer_use.py` | JSON-RPC & `dry_run=True` | **BYPASS (P0):** `MCPBridge.handle_request()` didn't check `emergency_stop` or `resources/read` permissions; `ComputerUseController._dry_run` directly mutable. | **FIXED:** Strict JSON-RPC 2.0 validation, `emergency_stop` + `resource:read` + `UntrustedContent` wrapping, read-only `dry_run` property + app/window scopes. |
| `layered_memory.py` | 8-layer anti-poisoning | **EPHEMERAL + SKILL GAP (P1):** RAM-only; no tombstones; no `project_id` isolation; skill writes could claim `VERIFIED_LOCAL`; dead `"knowledge"` branch. | **FIXED:** SQLite persistence + tombstones, `project_id` isolation, skill trust ceiling (`TOOL_OUTPUT`), `long_term`/`project` sync. |
| `ui/app.js` & `reyai_ui_server.py` | Real UI panels | **GAPS (P1/P2):** `/mobile` broken relative assets; Skills search lost focus; missing `try/catch`; orphaned provider key & budget forms; `finalist_3` missing; lockup `<24px`. | **FIXED:** `/mobile` 301 redirect, Skills grid-only re-render, timeouts + `try/catch`, full Intelligence & Cloud panels, neutral Brand V2 finalists at `24px`. |

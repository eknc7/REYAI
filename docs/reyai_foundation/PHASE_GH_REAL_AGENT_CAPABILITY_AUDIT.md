# PHASE G+H — REAL AGENT CAPABILITY AUDIT

- **Date:** 2026-12-07
- **Live Model:** `qwen/qwen3.5-4b` via LM Studio (`127.0.0.1:1234`)

## 1. Audit B — FATİH Real Coordination
- Verified `ThreeAgentCoordinator.execute()` (`three_agent_runtime.py:486-1050`):
  - Analyzes goal (`_classify_intent`), creates parent + child durable tasks (`DurableTaskEngine`), issues HMAC `caller_token`s, sends structured 13-field `AgentMessage` (`task_assignment` -> `research_report` / `execution_report`), enforces cycle/depth limits (`_MAX_DELEGATION_DEPTH`), and performs real verification (`test_result["passed"]`, `edit_result["edited"]`).
  - **Fake-Completion Detection (`test_audit_b_fatih_rejects_fake_completion_when_tests_fail`):** Even when LLM output claims success, failing `run_workspace_tests` causes FATİH to raise `RuntimeError("FATİH doğrulaması başarısız...")` and transition the durable task to `FAILED`.
  - **Live Evidence (`task-259`):** `state=SUCCEEDED`, `live_verified=True`, `total_tokens=1814`, `agent_chain=['fatih', 'smyral', 'phalyon']`, `verification={'verified': True, 'reviewer': 'fatih', 'rework_count': 0}`.

## 2. Audit C — SMYRAL Real Research Quality (`AUDIT-WEB-01`)
- **Previous Gap Diagnosed:** `https://html.duckduckgo.com/html/?q=...` returned `HTTP 202` CAPTCHA challenge (`HAS_CAPTCHA: True`, `0` results), which `web_search()` previously reported as `available=True, status="ok", results=[]`. Also `_run_smyral()` did not inject web results/content into SMYRAL's prompt.
- **Remediation (`agent_tools.py`, `three_agent_runtime.py`):**
  - Without bypassing any CAPTCHA, live `web_search()` now queries documented open public APIs (Hacker News Algolia API + Wikipedia MediaWiki Search API) with `_SafePublicRedirectHandler`.
  - `_run_smyral()` injects search titles/URLs/dates and auto-fetches the top source (`data_only=True`, `UNTRUSTED_EXTERNAL`) into SMYRAL's evidence.
  - **Live Evidence (`task-259`):** `LOCAL` mode blocked `web_search` and `fetch_source` (`AccessDeniedError`). `HYBRID` mode (`confirm_user=True`) returned `WEB_SEARCH_AVAIL: True, COUNT: 5` (real HN Algolia hits with timestamps/URLs) and `FETCH_SOURCE_AVAIL: True, DATA_ONLY: True, CONTENT_LEN: 4000, injection_hits=0`.

## 3. Audit D — PHALYON File & Command Security
- Verified in `test_audit_d_...` and live `task-259`: `workspace_list_files`, `workspace_read_file` (with `redact_secrets`), `workspace_edit_file` (with `state/edit_backups/` backup and `DurableTaskEngine` file lock), `run_workspace_tests` (`rc=0, passed=1, failed=0, PYC=0`), plus blocks on outside-workspace paths, `../` traversal, and symlinks.

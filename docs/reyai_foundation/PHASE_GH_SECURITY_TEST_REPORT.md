# PHASE G+H — SECURITY TEST REPORT

- **Date:** 2026-12-07
- **Primary Test Files:** `tests/test_phase_g_security_remediation.py`, `tests/test_phase_h_real_agent_execution.py`, `tests/test_reyai_ui_and_skills_integration.py`, `tests/test_phase_c_privacy_and_egress_security.py`

## 1. Security Controls Tested & Verified
1. **Unauthenticated Security Mutation Rejection (`401`):** `POST /api/v1/security/kill-switch` and `/api/v1/security/read-only` with `{"enabled": false, "confirm_user": true}` fail closed without a valid `reyai_sid` cookie.
2. **Role Enforcement (`403`):** Non-owner session (`role="viewer"`) is rejected even with valid CSRF and Origin.
3. **CSRF & Strict Origin (`403`):** Missing/mismatched `X-REYAI-CSRF`, missing `Origin`, or cross-origin `Origin` on `/api/v1/security/challenge` and disable endpoints are rejected.
4. **Single-Use Action-Bound Challenge (`403`):** Raw `confirm_user: true` is ignored; action mismatch (`read_only_disable` vs `kill_switch_disable`), expired challenge (`challenge_expired`), and replay of consumed challenge are rejected.
5. **Security Audit Logging:** Failed authorization attempts are recorded in `logs/agent_events.jsonl` (`security.auth_failed`) and `logs/tasks.jsonl`.
6. **Privacy & SSRF & Injection Guards:** `web_search` and `fetch_source` are blocked in `LOCAL` mode, require explicit `allow_web_research=True` in `HYBRID` mode, block `127.0.0.1` SSRF targets, and flag prompt-injection payloads with `data_only=True`.
7. **Cross-Agent Permission Separation:** `smyral` and `fatih` are blocked (`AccessDeniedError`) from `workspace_edit_file`; `smyral` is blocked from `run_workspace_tests`; `ReadOnlyModeError` blocks mutations while permitting read/list.
8. **Path Traversal & Secret Scanning:** `../escape.py` is rejected (`AccessDeniedError`); `workspace_edit_file` runs `assert_no_forbidden_secrets` before writing.
9. **Static Security Gates:** `audit_static_production_invariants()` returns `(True, ())`; UI DOM XSS grep returns `0` matches.

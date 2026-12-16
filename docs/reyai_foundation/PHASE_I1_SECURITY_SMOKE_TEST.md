# PHASE I.1 — SECURITY SMOKE TEST REPORT (POST-PHASE I)

- **Date:** 2026-12-07
- **Command Run:** `..\.venv\Scripts\python.exe -m pytest -v tests/test_phase_i_security_hardening.py tests/test_phase_g_security_remediation.py tests/test_phase_gh_independent_audit_security.py tests/test_phase_h_real_agent_execution.py tests/test_phase_b_ui_api_and_security.py tests/test_phase_c_ui_and_performance.py tests/test_phase_d_e2e_tasks_and_reliability.py tests/test_phase_e_security_resilience_and_ui.py tests/test_reyai_ui_and_skills_integration.py`
- **Result:** **`28 passed, 0 failed, 0 skipped` in `23.93s`**
- **Static AST Production Gate:** `(True, ())`
- **UI DOM XSS Scan (`ui/**/*.js`, `ui/**/*.html`):** `0` hits

## Verified Security Controls (Non-Live Control-Plane / HTTP Server)

| Control | Test Coverage | Observed Result |
|---|---|---|
| Explicit Bootstrap Login (`POST /api/v1/security/session/login`) | `test_phase_i_security_hardening.py`, `test_phase_g_security_remediation.py`, UI/API suites | **PASS** (`GET /` emits no cookie; valid token issues `HttpOnly; SameSite=Strict` session) |
| Session Validation & Expiry (`GET /api/v1/security/session`) | `test_audit_sec_02_no_auto_session_and_full_session_lifecycle`, `test_session_ttl_expiry_and_role_scope_isolation` | **PASS** (unauthenticated/forged/expired -> `401 AUTH_REQUIRED`) |
| Rotating CSRF (`X-REYAI-CSRF`) | `test_audit_sec_01_all_mutation_endpoints_fail_closed_matrix` | **PASS** (missing/invalid -> `403 CSRF_INVALID`; reuse -> `403 CSRF_REUSED`) |
| Target-Bound HMAC Challenge (`POST /api/v1/security/challenge`) | `test_critical_operations_require_target_bound_single_use_challenge` | **PASS** (raw `confirm_user` / `user_approved` rejected `403 CHALLENGE_REQUIRED`; replay/target-mismatch rejected) |
| Mutation Endpoint Authorization | 27 mutation routes + mobile bridge (`403 MOBILE_REMOTE_DISABLED`) | **PASS** (`401`/`403`/`415`/`400`/`429` enforced) |
| Logout, Refresh & Revoke-All | `test_audit_sec_02_no_auto_session_and_full_session_lifecycle` | **PASS** (immediate session & challenge invalidation) |
| Agent Caller Token & Isolation | `test_audit_e_cross_agent_permission_isolation_and_spoofing_blocked`, `test_three_agent_isolation_and_message_assignment_guard` | **PASS** (spoofing & privilege escalation blocked) |
| Kill Switch Safety | `test_g1_kill_switch_and_read_only_5_layer_auth`, `test_audit_a_kill_switch_all_attack_scenarios` | **PASS** (activation exempt from rate limit; reset requires owner + CSRF + HMAC challenge) |

> **Condition:** Live-model-backed security smoke (`POST /api/v1/chat` and `POST /api/v1/agents/three/execute` against real LM Studio) could not execute because LM Studio (`127.0.0.1:1234`) is offline.

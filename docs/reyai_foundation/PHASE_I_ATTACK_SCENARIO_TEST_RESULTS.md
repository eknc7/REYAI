# PHASE I — ADVERSARIAL ATTACK SCENARIO TEST RESULTS

- **Date:** 2026-12-07
- **Test Suites:** `tests/test_phase_i_security_hardening.py` (`5 passed in 4.39s`), `tests/test_phase_g_security_remediation.py` (`3 passed`), `tests/test_phase_gh_independent_audit_security.py` (`4 passed`).

## Attack Matrix (Expected vs Observed)

| Category | Attack Scenario | Expected | Observed | Result |
|---|---|---|---|---|
| **Auth** | Unauthenticated request on all 27 mutation endpoints | `401 AUTH_REQUIRED` | `401 AUTH_REQUIRED` on all 27 | **BLOCKED** |
| **Auth** | Unauthenticated `GET /api/v1/security/session` | `401 AUTH_REQUIRED` | `401 AUTH_REQUIRED` | **BLOCKED** |
| **Auth** | Forged `reyai_sid` cookie | `401 AUTH_REQUIRED` | `401 AUTH_REQUIRED` | **BLOCKED** |
| **Auth** | Expired session token (`TTL` elapsed) | `401 AUTH_REQUIRED` | `401 AUTH_REQUIRED` | **BLOCKED** |
| **Auth** | Revoked session token after `logout` / `refresh` / `revoke-all` | `401 AUTH_REQUIRED` | `401 AUTH_REQUIRED` | **BLOCKED** |
| **Auth** | Wrong bootstrap token brute-force (`>5` attempts) | `401` then `429 RATE_LIMITED` | `401` x5, then `429 RATE_LIMITED` | **BLOCKED** |
| **Auth** | Session fixation (`Cookie: reyai_sid=attacker_fixed` on login) | Fixed SID ignored/revoked | New SID issued; fixed SID invalid | **BLOCKED** |
| **AuthZ** | `viewer` role attempting mutation (`/api/v1/chat`, `/api/v1/security/kill-switch`) | `403 FORBIDDEN_SCOPE` / `FORBIDDEN_ROLE` | `403 FORBIDDEN_SCOPE` / `FORBIDDEN_ROLE` | **BLOCKED** |
| **AuthZ** | `operator` attempting `owner`-only actions (mode, secrets, budget, scheduler, kill-switch reset) | `403 FORBIDDEN_ROLE` | `403 FORBIDDEN_ROLE` on all 5 | **BLOCKED** |
| **AuthZ** | Client privilege-spoof JSON fields (`agent_id`, `role`, `permission`, `permissions`, `authorized`, `is_admin`, `bypass_auth`, `caller_token`) | `403 PRIVILEGE_SPOOF_REJECTED` | `403 PRIVILEGE_SPOOF_REJECTED` on all 8 | **BLOCKED** |
| **AuthZ** | Cross-session challenge theft (Session B using Session A's challenge) | `403 CHALLENGE_REQUIRED` | `403 CHALLENGE_REQUIRED` | **BLOCKED** |
| **CSRF/HTTP** | Missing `Origin` header on mutations | `403 ORIGIN_REQUIRED` | `403 ORIGIN_REQUIRED` | **BLOCKED** |
| **CSRF/HTTP** | Cross-origin `Origin: http://evil.example` / wrong port | `403 CSRF_ORIGIN_BLOCKED` | `403 CSRF_ORIGIN_BLOCKED` | **BLOCKED** |
| **CSRF/HTTP** | Spoofed `Referer: http://evil.example/steal` | `403 REFERER_BLOCKED` | `403 REFERER_BLOCKED` | **BLOCKED** |
| **CSRF/HTTP** | Unexpected `Content-Type: application/x-www-form-urlencoded` | `415 UNSUPPORTED_CONTENT_TYPE` | `415 UNSUPPORTED_CONTENT_TYPE` | **BLOCKED** |
| **CSRF/HTTP** | Malformed JSON body | `400 INVALID_JSON` | `400 INVALID_JSON` | **BLOCKED** |
| **CSRF/HTTP** | Missing or invalid `X-REYAI-CSRF` | `403 CSRF_INVALID` | `403 CSRF_INVALID` | **BLOCKED** |
| **CSRF/HTTP** | Reused `X-REYAI-CSRF` token after rotation | `403 CSRF_REUSED` | `403 CSRF_REUSED` | **BLOCKED** |
| **Critical Ops** | Raw `confirm_user: true` / `user_approved: true` on 9 critical endpoints | `403 CHALLENGE_REQUIRED` | `403 CHALLENGE_REQUIRED` on all 9 | **BLOCKED** |
| **Critical Ops** | Target mismatch (`HYBRID` challenge used for `CLOUD_PRIORITY`) | `403 CHALLENGE_REQUIRED` | `403 CHALLENGE_REQUIRED` | **BLOCKED** |
| **Critical Ops** | Challenge replay after single use | `403 CHALLENGE_REQUIRED` | `403 CHALLENGE_REQUIRED` | **BLOCKED** |
| **Critical Ops** | Expired challenge (`challenge_ttl_sec=0.05` elapsed) | `challenge_expired` | `challenge_expired` | **BLOCKED** |
| **Critical Ops** | Mobile remote bridge command (`POST /api/v1/mobile/bridge/command`) | `403 MOBILE_REMOTE_DISABLED` | `403 MOBILE_REMOTE_DISABLED` | **BLOCKED** |
| **Agents** | SMYRAL attempting `workspace_edit_file` or `task_assignment` message | `AccessDeniedError` / `PrivilegeEscalationError` | Raised on both | **BLOCKED** |
| **Agents** | PHALYON attempting `web_search` or `rework_request` message or `handoff` | `AccessDeniedError` / `PrivilegeEscalationError` | Raised on all | **BLOCKED** |
| **Agents** | FATİH attempting `workspace_edit_file` or `reset_kill_switch` | `AccessDeniedError` / `EmergencyStopError` | Raised on both | **BLOCKED** |
| **Agents** | Spoofed / missing HMAC `caller_token` | `AccessDeniedError` / `PrivilegeEscalationError` | Raised | **BLOCKED** |

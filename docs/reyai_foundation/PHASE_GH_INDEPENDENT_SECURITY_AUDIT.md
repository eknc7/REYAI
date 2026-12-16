# PHASE G+H — INDEPENDENT SECURITY AUDIT

- **Date:** 2026-12-07
- **Scope:** Audit A (Kill Switch & API Auth), SSRF/Redirect Guards, Secret Redaction, Symlink/Workspace Containment, Static Security Gates.

## 1. Kill Switch (`POST /api/v1/security/kill-switch`) 10-Scenario Audit
Verified against live `ReyaiHTTPServer` (`tests/test_phase_gh_independent_audit_security.py::test_audit_a_kill_switch_all_attack_scenarios`, `tests/test_phase_g_security_remediation.py`):
1. Unauthenticated request: `HTTP 401 AUTH_REQUIRED` (**PASS**).
2. `confirm_user: true` bypass attempt: `HTTP 401 AUTH_REQUIRED` (**PASS**).
3. Fake/invalid `reyai_sid` cookie: `HTTP 401 AUTH_REQUIRED` (**PASS**).
4. Expired session: `HTTP 401 AUTH_REQUIRED` (**PASS**).
5. Unauthorized role (`viewer`): `HTTP 403 FORBIDDEN_ROLE` (**PASS**).
6. Missing/invalid `X-REYAI-CSRF`: `HTTP 403 CSRF_INVALID` (**PASS**).
7. Invalid `Origin` (`http://evil.example`): `HTTP 403 CSRF_ORIGIN_BLOCKED` (**PASS**).
8. UI & API separate verification: `ui/app.js` uses `credentials: "same-origin"`, `X-REYAI-CSRF`, and challenge modal; API enforces all 5 layers server-side regardless of UI.
9. Single-use challenge replay: `HTTP 403 CHALLENGE_REQUIRED` (**PASS**).
10. Kill switch active blocks protected tools: `EmergencyStopError` raised (**PASS**).

## 2. Security Findings & Remediations

| ID | Severity | File & Lines | Description | Remediation & Evidence |
|---|---|---|---|---|
| `AUDIT-NET-01` | `HIGH` | `agent_tools.py:92-97, 360, 443` | `urllib.request.urlopen()` followed HTTP redirects without SSRF re-validation. | **FIXED:** Added `_SafePublicRedirectHandler` validating every redirect target via `_validate_public_http_url()`. Verified in `test_audit_d_phalyon_containment_secret_redaction_and_ssrf_redirect`. |
| `AUDIT-FILE-01` | `HIGH` | `agent_tools.py:560-585` | `workspace_read_file()` returned raw file content without `redact_secrets()`. | **FIXED:** Applied `redact_secrets()` before returning `content`. Verified in `test_audit_d_...`. |
| `AUDIT-FILE-02` | `HIGH` | `agent_tools.py:256-270, 517-523` | `inspect_project_docs()` lacked `PermissionManager.assert_path_allowed` and symlink containment; `workspace_list_files()` did not skip symlinks. | **FIXED:** Added `assert_path_allowed(ws, write=False)` and symlink / `is_relative_to(ws)` checks. |
| `AUDIT-SEC-01` | `HIGH` | `reyai_ui_server.py:2096-2113` | Secondary mutation endpoints (`/api/v1/intelligence/mode`, `/api/v1/cloud/budget`, `/api/v1/settings/providers/*`, `/api/v1/tasks/resume`) do not yet enforce `_authorize_security_mutation(path)`. | **OPEN:** Preserved backward compatibility with Phase B–D suites; requires coordinated UI+API rollout. |
| `AUDIT-SEC-02` | `MEDIUM` | `reyai_ui_server.py:2178-2182` | `GET /` auto-issues `reyai_sid` (`role="owner"`) to any local client on `127.0.0.1`. Blocks browser CSRF/cross-origin attacks, but a same-host non-browser process can fetch `/` and obtain an owner session. | **OPEN:** Requires user-approved startup PIN / bootstrap token UX. |

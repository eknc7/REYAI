# PHASE I — REGRESSION & SYSTEM STABILITY REPORT

- **Date:** 2026-12-07
- **Baseline Compared Against:** Phase G+H (`610 passed, 11 skipped, 6 deselected` in `174.27s`)

## 1. Test Execution Summary

| Suite / Command | Passed | Failed | Skipped | Deselected | Duration | Notes |
|---|---|---|---|---|---|---|
| `pytest -v tests/test_phase_i_security_hardening.py` | **5** | 0 | 0 | 0 | `4.39s` | New Phase I adversarial & session/auth suite |
| `pytest -v` (Phase B–H UI/API/Security 7-file run) | **17** | 0 | 0 | 0 | `11.47s` | Updated legitimate clients for bootstrap login, rotating CSRF, & challenges |
| `pytest -v` (Phase H + Phase E 5-file run) | **16** | 0 | 0 | 0 | `4.42s` | `test_phase_h_real_agent_execution.py` + `test_phase_e_*.py` |
| `pytest -v tests/test_phase_e_live_lmstudio_three_agents.py tests/test_phase_d_live_lmstudio.py` | 0 | 0 | **2** | 0 | `3.40s` | **LM Studio (`127.0.0.1:1234`) offline** (`health: False`) — honestly skipped |
| `pytest -q -m "not live"` (Full Regression) | **613** | 0 | **13** | **6** | `93.97s` | Clean pass after final edits (`+5` Phase I tests vs `610` baseline; `+2` live-dependent tests skipped when LM Studio offline) |

> **Honest Note on Skipped / Deselected Tests:**
> - `6 deselected`: Marked `@pytest.mark.live` excluded by `-m "not live"`.
> - `13 skipped`: `11` baseline environment/optional skips (e.g., macOS-only or external artifact skips) plus `2` LM Studio live tests (`test_phase_d_live_lmstudio.py` and `test_phase_e_live_lmstudio_three_agents.py`) skipped because LM Studio at `127.0.0.1:1234` was offline during Phase I verification. No security tests were skipped or weakened.

## 2. Static & Security Invariant Re-Verification

| Control | Result | Evidence |
|---|---|---|
| AST Production Invariant Gate (`audit_static_production_invariants`) | **PASS (`True, ()`)** | Zero host-runtime fallback or prohibited patterns |
| UI DOM XSS Scan (`ui/**/*.js`, `ui/**/*.html`) | **PASS (`0` hits)** | Zero `.innerHTML`, `.outerHTML`, `.insertAdjacentHTML`, `eval(` |
| SSRF Redirect Guard (`_SafePublicRedirectHandler`) | **PASS** | Verified in `test_phase_gh_independent_audit_security.py` |
| Workspace & Symlink Containment | **PASS** | Verified in `test_phase_gh_independent_audit_security.py` & `test_phase_h_real_agent_execution.py` |
| Secret Redaction (`redact_secrets`) | **PASS** | Verified in `test_phase_b_ui_api_and_security.py` & `test_phase_gh_independent_audit_security.py` |
| HMAC Caller Auth & Agent Isolation | **PASS** | Verified in `test_phase_gh_independent_audit_security.py` & `test_phase_i_security_hardening.py` |
| Emergency Stop & Kill Switch | **PASS** | Verified in `test_phase_g_security_remediation.py`, `test_phase_gh_...`, & `test_phase_i_security_hardening.py` |
| API Auth, AuthZ, CSRF & Session Security | **PASS** | Verified across all 29 mutation routes in `test_phase_i_security_hardening.py` |

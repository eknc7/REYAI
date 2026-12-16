# PHASE G+H — INTEGRATION TEST REPORT

- **Date:** 2026-12-07
- **Runtime:** Python 3.13.15 (`M:\LocalAI\.venv\Scripts\python.exe`), Windows 11, Live LM Studio (`qwen/qwen3.5-4b` on `127.0.0.1:1234`)

## 1. Executed Test Suites & Observed Results

| Suite / Command | Scope | Result | Classification |
|---|---|---|---|
| `pytest tests/test_phase_g_security_remediation.py tests/test_reyai_ui_and_skills_integration.py tests/test_phase_c_privacy_and_egress_security.py -v` | Phase G HTTP auth, offline chat, reconnect, egress security | `8 passed, 0 failed` (`7.21s`) | `VERIFIED_INTEGRATION` |
| `pytest tests/test_phase_g_security_remediation.py tests/test_phase_h_real_agent_execution.py -v` | Phase G + Phase H 5 E2E scenarios (docs, web/SSRF/injection, edit+backup+lock+pytest, cross-agent perms, 3-agent rework) | `8 passed, 0 failed` (`6.00s`) | `VERIFIED_INTEGRATION` (with `MockLLMClient` / injectable `web_fetcher` for offline web tests) |
| `lms server start; lms load "qwen/qwen3.5-4b" -y; pytest -q -m "not live"` | Full regression suite with live LM Studio loaded | `605 passed, 11 skipped, 6 deselected` (`174.57s`) | `VERIFIED_INTEGRATION` + `VERIFIED_LIVE` (LM Studio model loaded) |
| `production_gate.audit_static_production_invariants()` | Static AST invariants (`sys.executable`, job objects, `FileOperations`) | `(True, ())` | `VERIFIED_STATIC` |
| `Select-String -Path "ui\*.js","ui\mobile\*.js" -Pattern "innerHTML\|outerHTML\|insertAdjacentHTML\|eval\("` | UI DOM XSS scan | `0` matches | `VERIFIED_STATIC` |

## 2. Explicit Evidence Boundaries
- **Verified Integration:** Real SQLite (`DurableTaskEngine`, `AgentMetricsStore`, `LayeredMemoryManager`), real HTTP loopback server (`ReyaiHTTPServer`), real filesystem edits/backups, and real `subprocess` `pytest` execution in `test_phase_h_real_agent_execution.py`.
- **Mock-Verified:** `ThreeAgentCoordinator` LLM calls in `test_phase_h_real_agent_execution.py` used `MockLLMClient`, and `web_search`/`fetch_source` HTML responses used an injectable `_fake_fetch` helper (no external internet dependency during CI).
- **Not Tested:** Real macOS hardware execution (`NOT_TESTED_ON_MACOS`), Linux (`NOT_IMPLEMENTED`), and paid cloud LLM/GPU APIs (`NOT_CONFIGURED`).

# PHASE G+H — VALIDATION REMEDIATION REPORT (`VAL-GH-01` & LIVE 3-AGENT)

- **Date:** 2026-12-07
- **Runtime:** Python 3.13.15 (`M:\LocalAI\.venv\Scripts\python.exe`), Windows 11, Live LM Studio (`qwen/qwen3.5-4b` on `127.0.0.1:1234` / `localhost:1234`)
- **Hardware:** `NVIDIA GeForce RTX 4060 Laptop GPU` (`8188 MiB total`, `6409 MiB used`, `1548 MiB free` with `qwen/qwen3.5-4b` loaded)

## 1. `VAL-GH-01` Root Cause & Reproduction
- **Failing Test:** `tests/test_phase_h_real_agent_execution.py::test_h_scenario_3_phalyon_edit_backup_lock_and_pytest` (`assert pass_res["passed"] is True`)
- **Proven Root Cause (Stale `.pyc` Same-Second + Same-Size Cache):**
  - `calc.py` before edit (`return a - b`) and after `workspace_edit_file` (`return a + b`) are both **51 bytes**.
  - `agent_tools.py:run_workspace_tests()` previously ran `[_resolve_python_executable(ws), "-m", "pytest", "-q", ...]` without `-B` or `PYTHONDONTWRITEBYTECODE=1`, and `workspace_edit_file()` overwrote `.py` files without invalidating `__pycache__/<stem>.*.pyc`.
  - When the initial failing `pytest` run and `workspace_edit_file()` completed within the same integer wall-clock second (`int(st_mtime1) == int(st_mtime2)` and `st_size1 == st_size2`), Python's PEP 552 timestamp-based `.pyc` check loaded the stale `calc.cpython-313.pyc` (`-1 == 5`, `AssertionError`).
  - **Deterministic Reproduction Output:** `SAME_SEC_TEST: passed= False rc= 1 int_mtime1= 1796655143 int_mtime2= 1796655143 size1= 51 size2= 51 ... FAILED test_calc.py::test_add - assert -1 == 5`.

## 2. Remediation Implemented (Security & Integrity Preserved)
- **[agent_tools.py](file:///m:/LocalAI/agent_system/agent_tools.py):**
  - Added `_invalidate_pycache_for_file(workspace_root, target_file)` which removes `__pycache__/<stem>.*.pyc` for edited `.py` files after `target.write_text(...)`, with symlink and `is_relative_to(workspace_root.resolve())` containment checks.
  - Updated `run_workspace_tests()` to invoke `[_resolve_python_executable(ws), "-B", "-m", "pytest", "-q", ...]` with `PYTHONDONTWRITEBYTECODE=1` and `PYTEST_CURRENT_TEST` stripped from the child environment.
  - Preserved all backup (`state/edit_backups/`), `DurableTaskEngine` file lock, `PermissionManager`, path-traversal, and secret-scan controls.
- **[tests/test_phase_h_real_agent_execution.py](file:///m:/LocalAI/agent_system/tests/test_phase_h_real_agent_execution.py):**
  - Added `test_h_scenario_3b_phalyon_same_second_same_size_pyc_invalidation` to deterministically verify pre-compiled `.pyc` invalidation under pinned same-second `mtime` and identical byte length.

## 3. `VAL-GH-02` Root Cause & Live Three-Agent Verification (`qwen/qwen3.5-4b`)
- **Why `test_phase_e_live_lmstudio_three_agents.py` Previously Skipped:** `lms server start` had been executed in a non-daemon shell session; when that shell exited on Windows, the child `llmster` process stopped (`Server: OFF`), causing `check_health(timeout=0.8)` to return `False`.
- **Persistent LM Studio Verification (`task-159`):**
  - `LMStudioClient(http://localhost:1234/v1/chat/completions).check_health(0.8)` returned `True` (`0.821s`), listing `['qwen/qwen3.5-4b', 'qwen2.5-coder-7b-instruct', 'text-embedding-nomic-embed-text-v1.5']`.
  - `pytest tests/test_phase_e_live_lmstudio_three_agents.py -v`: **`1 passed in 22.79s`**.
- **Live Phase H End-to-End Verification (Real `LMStudioClient` `qwen/qwen3.5-4b`, NO `MockLLMClient`, NO fake web fetcher):**
  - **FATİH Delegation & Verification:** `state="SUCCEEDED"`, `live_verified=True`, `total_tokens=1339`, `agent_chain=['fatih', 'smyral', 'phalyon']`, `verification={'verified': True, 'reviewer': 'fatih', 'reason': 'FATİH doğrulaması başarılı.', 'rework_count': 0}`, 4 structured messages (`task_assignment`, `research_report`, `execution_report`).
  - **SMYRAL Research Tools:** `LOCAL` mode blocked `web_search` (`AccessDeniedError`); in `HYBRID` mode (requiring `confirm_user=True`), `inspect_project_docs` (`ok matched=0/0`) and live `web_search` (`ok results=0`, real network call without mock) executed and were audited.
  - **PHALYON Engineering Tools:** `workspace_list_files` (`count=3`), `workspace_read_file` (`calc.py L1-2`), `workspace_edit_file` (`calc.py bytes=49`, `1` backup in `state/edit_backups/`), `run_workspace_tests` (`ok rc=0 passed=1 failed=0`, `PYC_COUNT=0`).

## 4. Final Test & Security Gate Results

| Check / Suite | PASS | FAIL | SKIPPED | DESELECTED | NOT RUN | Classification |
|---|---|---|---|---|---|---|
| `pytest tests/test_phase_g_security_remediation.py -v` | 3 | 0 | 0 | 0 | 0 | `VERIFIED_INTEGRATION` |
| `pytest tests/test_phase_h_real_agent_execution.py -v` | 6 | 0 | 0 | 0 | 0 | `VERIFIED_INTEGRATION` (MockLLM / fake fetcher) |
| `pytest tests/test_phase_e_live_lmstudio_three_agents.py -v` | 1 | 0 | 0 | 0 | 0 | `VERIFIED_LIVE` (`qwen/qwen3.5-4b`) |
| `pytest -q -m "not live"` | 606 | 0 | 11 | 6 | 0 | `VERIFIED_INTEGRATION` + `VERIFIED_LIVE` (LM Studio running) |
| `production_gate.audit_static_production_invariants()` | `(True, ())` | — | — | — | — | `VERIFIED_STATIC` |
| UI DOM XSS Scan (`ui/*.js`, `ui/mobile/*.js`) | `0` matches | — | — | — | — | `VERIFIED_STATIC` |

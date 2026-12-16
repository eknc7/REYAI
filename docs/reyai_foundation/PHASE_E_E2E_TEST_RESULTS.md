# REYAI PHASE E — END-TO-END TEST RESULTS

**Execution Environment:** Windows 11 AMD64 (`M:\LocalAI\agent_system`), `m:\LocalAI\.venv\Scripts\python.exe`  
**Live Local Model Loaded:** `qwen/qwen3.5-4b` on LM Studio (`127.0.0.1:1234`, RTX 4060 Laptop GPU)  
**Phase E Suite Alone (`tests/test_phase_e_*.py` with Live LM Studio):** **`9 passed, 0 failed, 0 skipped in 22.76s`**  
**Full Regression + Phase E (`pytest -q -m "not live"` with Live LM Studio):** **`597 passed, 11 skipped, 6 deselected in 147.96s (0:02:27)`** (`0` failed, exit code `0`)

---

## 1. Test Progression (Baseline -> Phase E)

| Stage | Passed | Skipped | Deselected | Failed |
|---|---:|---:|---:|---:|
| Baseline (Stage A) | 546 | 17 | 0 | 0 |
| Phase B (+21) | 567 | 17 | 0 | 0 |
| Phase C (+15) | 582 | 17 | 0 | 0 |
| Phase D (+6) | 588 | 11 | 6 | 0 |
| **Phase E (+9)** | **597** | **11** | **6** | **0** |

> **Honest Reporting:** `11 skipped` and `6 deselected` (legacy Phase 7–10 `@pytest.mark.live` tests expecting `qwen2.5-coder-7b-instruct`) are **not** counted as passed. Mock tests are separated from live LM Studio tests.

---

## 2. Phase E Test Suites (9 Tests — All Passing)

| File | Tests | Classification | Verified Scope |
|---|---:|---|---|
| `tests/test_phase_e_three_agent_identity_and_memory.py` | 2 | `LOCAL_INTEGRATION_VERIFIED` | FATİH/SMYRAL/PHALYON identities, distinct permissions, model reassignment invariance, legacy Neon/Hydrogen aliases, `session` private working memory isolation, `long_term` trust gate |
| `tests/test_phase_e_coordination_and_parallel.py` | 2 | `LOCAL_INTEGRATION_VERIFIED` + `MOCK_VERIFIED` | FATİH -> SMYRAL + PHALYON parallel execution, 13-field `AgentMessage` schema, bounded rework, rejection of unverified output, file lock conflict prevention, single-agent fault isolation |
| `tests/test_phase_e_adaptive_scheduler.py` | 2 | `LOCAL_INTEGRATION_VERIFIED` | `AdaptiveAgentScheduler` (`AUTO`, `LOW_RESOURCE`, `BALANCED`, `HIGH_PERFORMANCE`, OOM guard, queue/wait_reasons, cancel, recovery) + `ModelFoundry` dataset privacy, hardware guard, evaluation gate, versioning & rollback |
| `tests/test_phase_e_security_resilience_and_ui.py` | 2 | `LOCAL_INTEGRATION_VERIFIED` | Kill Switch reset refusal for FATİH/SMYRAL/PHALYON, SMYRAL write denial, caller-token impersonation block, `/api/v1/agents/three/*` & `/api/v1/agents/scheduler/profile`, `/api/v1/chat` agent routing, secret-leak 403 |
| `tests/test_phase_e_live_lmstudio_three_agents.py` | 1 | **`LOCAL_INTEGRATION_VERIFIED` (Live Host LM Studio)** | Real `qwen/qwen3.5-4b` on `127.0.0.1:1234` executing full FATİH -> SMYRAL + PHALYON -> FATİH verification over `ReyaiHTTPServer` (`SUCCEEDED`, `live_verified=True`, `total_tokens > 0`, 4 structured messages) |

---

## 3. Static Invariants & UI DOM Security
- `production_gate.audit_static_production_invariants()`: **`(True, ())`**
- UI DOM XSS grep (`ui/*.js`, `ui/mobile/*.js`): **`0` matches**

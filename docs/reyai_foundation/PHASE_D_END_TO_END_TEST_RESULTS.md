# REYAI PHASE D — END-TO-END TEST RESULTS

**Execution Environment:** Windows 11 AMD64 (`M:\LocalAI\agent_system`), `m:\LocalAI\.venv\Scripts\python.exe`  
**Live Local Model Loaded During Run:** `qwen/qwen3.5-4b` on LM Studio (`127.0.0.1:1234`, RTX 4060 Laptop GPU)  
**Final Verified Run (`pytest -q -m "not live"` with live LM Studio):** **`588 passed, 11 skipped, 6 deselected in 120.69s (0:02:00)`** (`0` failed, exit code `0`)  
**Phase D Suite Alone (`tests/test_phase_d_*.py` with live LM Studio):** **`6 passed, 0 failed, 0 skipped in 44.65s`**

---

## 1. Test Progression (Baseline -> Phase D)

| Stage | Passed | Skipped | Deselected | Failed | Notes |
|---|---:|---:|---:|---:|---|
| Baseline (Stage A) | 546 | 17 | 0 | 0 | Initial baseline |
| Phase B | 567 | 17 | 0 | 0 | +21 Phase B tests |
| Phase C | 582 | 17 | 0 | 0 | +15 Phase C tests |
| **Phase D (Live LM Studio + `-m "not live"`)** | **588** | **11** | **6** | **0** | **+6 Phase D tests** (including `test_phase_d_live_lmstudio.py` passing live!) |

> **Honest Reporting Note:** `11 skipped` + `6 deselected` (legacy Phase 7–10 `@pytest.mark.live` tests expecting `qwen2.5-coder-7b-instruct` raw JSON) are **not** counted as passed. Mock cloud tests are classified as `MOCK_VERIFIED`, never `LIVE_PROVIDER_VERIFIED`.

---

## 2. Phase D Test Suites (6 Tests — All Passing)

| Test File | Tests | Classification | Scope & Verified Assertions |
|---|---:|---|---|
| `tests/test_phase_d_cross_platform_adapters.py` | 2 | `LOCAL_INTEGRATION_VERIFIED` (Windows) / `CONTRACT_MOCK_VERIFIED` + `NOT_TESTED_ON_MACOS` (macOS) | `WindowsPlatformAdapter` & `MacOSPlatformAdapter` contract parity, mocked macOS Keychain round-trip (zero plaintext on disk), mocked Apple Silicon M4 Pro / Metal `sysctl` + `system_profiler` hardware detection, App Sandbox entitlements (`packaging/macos_entitlements.plist`), packaging specs |
| `tests/test_phase_d_hardware_routing_and_providers.py` | 2 | `LOCAL_INTEGRATION_VERIFIED` + `MOCK_VERIFIED` | Hardware-aware routing (4B for simple/fast vs 7B for coding, VRAM < 4.4 GB in LOCAL -> `resource_constrained` without cloud offload, HYBRID consent-gated cloud recommendation), provider enable/disable/preferred_model persistence, `local_llm` vs `cloud_llm` separation |
| `tests/test_phase_d_e2e_tasks_and_reliability.py` | 1 | `LOCAL_INTEGRATION_VERIFIED` | Full 12-step Neon->Hydrogen `POST /api/v1/tasks/execute` (`SUCCEEDED`), `/api/v1/intelligence/status` 9-point `active_model_summary`, `/api/v1/intelligence/mode` backend sync, `WAITING` recovery -> `/api/v1/tasks/resume` -> `/api/v1/tasks/cancel`, `403 MOBILE_REMOTE_DISABLED`, Kill Switch `423 LOCKED` |
| `tests/test_phase_d_live_lmstudio.py` | 1 | **`LOCAL_INTEGRATION_VERIFIED` (Live Host LM Studio)** | Real `LMStudioClient` -> `ReyaiHTTPServer` -> `ModelGateway` -> `qwen/qwen3.5-4b`: non-streaming chat (`live_verified=True`, `SUCCEEDED`), SSE streaming (`stream=True`), and Neon->Hydrogen `execute_task_workflow()` |

---

## 3. Static Security & Measured Performance Benchmarks

| Check / Metric | Measured Output |
|---|---|
| `production_gate.audit_static_production_invariants()` | **`(True, ())`** |
| UI DOM XSS Scan (`ui/*.js`, `ui/mobile/*.js`) | **0 matches** (`.innerHTML`, `.outerHTML`, `.insertAdjacentHTML`, `eval(`) |
| `ReyaiUIBackend` Init (`init_ms`) | `107.13 ms` |
| Live LM Studio Chat (`qwen/qwen3.5-4b`, `301` tokens) | `10667.18 ms`, `reply="REYAI_LIVE_OK"` |
| Live LM Studio SSE Stream | `409` real chunks |
| Live Neon->Hydrogen E2E Task (`581` tokens) | `11.3106 s` (`state="SUCCEEDED"`) |
| `get_intelligence_status()` Cold / Cached | `1539.55 ms` / `1039.05 ms` |
| Live Host Hardware (`hw_display`) | `NVIDIA GeForce RTX 4060 Laptop GPU` (`5808/8188 MiB` VRAM), `15869 MiB` free RAM, `%10.2` CPU |

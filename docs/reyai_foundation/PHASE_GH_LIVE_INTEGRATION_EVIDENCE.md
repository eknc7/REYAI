# PHASE G+H — LIVE INTEGRATION & HARDWARE EVIDENCE

- **Date:** 2026-12-07
- **Hardware:** `NVIDIA GeForce RTX 4060 Laptop GPU` (`8188 MiB total`, `6356 MiB used` with `qwen/qwen3.5-4b`, `1601 MiB free`), `31.31 GiB` RAM (`15.07 GiB` available, `51.9%` used), `16` CPU cores.

## 1. Mock vs Real Classification (Audit F)

| Capability | Classification | Concrete Evidence |
|---|---|---|
| LM Studio (`qwen/qwen3.5-4b` on `127.0.0.1:1234`) | **1. Gerçek canlı entegrasyon** | `test_phase_e_live_lmstudio_three_agents.py`: `1 passed in 22.33s`; live `task-259`: `1814` tokens, `live_verified=True` |
| SMYRAL Live Web Search & Fetch (`HN Algolia` + `fetch_source`) | **1. Gerçek canlı entegrasyon** | `task-259`: `WEB_SEARCH_AVAIL=True, COUNT=5`, `FETCH_SOURCE_AVAIL=True, DATA_ONLY=True, CONTENT_LEN=4000` |
| PHALYON Workspace Edit, Backup & `pytest` | **2. Gerçek uygulama, test ortamında doğrulandı** | Real `AgentToolExecutor` + `DurableTaskEngine` lock + `state/edit_backups/` + real `subprocess` `pytest` in temp workspace |
| Kill Switch 5-Layer HTTP Auth & Spoofing Prevention | **2. Gerçek uygulama, test ortamında doğrulandı** | Real `ReyaiHTTPServer` loopback HTTP + `test_phase_gh_independent_audit_security.py` (`4 passed`) |
| `test_phase_h_real_agent_execution.py` CI Suite | **3. Mock ile doğrulandı** | Uses `MockLLMClient` and injectable `_fake_fetch` for offline CI (`6 passed`) |
| `AdaptiveAgentScheduler` KV-cache / model unload-swap (`F-RES-01`) | **4. Sadece statik olarak incelendi** | Heuristic RAM/VRAM estimation (`effective_parallel_capacity=3`, `oom_guard_active=False`); no live KV-cache swap |
| Cloud LLM/GPU & macOS/Linux Parity | **5. Henüz doğrulanmadı** | Cloud `MOCK_ONLY`/`NOT_CONFIGURED`; macOS `NOT_TESTED_ON_MACOS`; Linux `NOT_IMPLEMENTED` |

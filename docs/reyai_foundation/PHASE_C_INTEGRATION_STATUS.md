# REYAI PHASE C — INTEGRATION & PROVIDER STATUS

| Component / Provider | Classification | Evidence |
|---|---|---|
| `ModelGateway` + `ReyaiUIBackend.chat()` | `LOCAL_INTEGRATION_VERIFIED` | `reyai_ui_server.py:chat()` routes through `ModelGateway.generate()`; tested in `test_phase_c_ui_and_performance.py`. |
| `LMStudioAdapter` & `LMStudioClient` | `NOT_AVAILABLE` (Live host server `OFF`) / `LOCAL_INTEGRATION_VERIFIED` (Health probe & streaming code) | `lms.exe status` -> `Server: OFF`; `http://127.0.0.1:1234/v1/models` unreachable; `LMStudioAdapter.status()` honestly reports `UNAVAILABLE` (`NOT_AVAILABLE`). |
| `OpenAIResponsesAdapter` | `MOCK_VERIFIED` / `NOT_CONFIGURED` | SSE + REST `output[].content[].text` + tool calling verified via mock transport (`test_phase_c_model_gateway_and_providers.py`); no live API key. |
| `AnthropicAdapter` | `MOCK_VERIFIED` / `NOT_CONFIGURED` | Messages API + SSE streaming + `tool_use` verified via mock transport; no live API key. |
| `GeminiAdapter` | `MOCK_VERIFIED` / `NOT_CONFIGURED` | `generateContent` / `streamGenerateContent` + `functionDeclarations` verified via mock transport; no live API key. |
| `CloudComputeManager` (Modal, RunPod, Lambda) | `MOCK_VERIFIED` / `NOT_CONFIGURED` | Budget reservation, isolation, `ResourceRoutingPolicy`, orphan detection verified via mock executor; no live paid account. |
| `PrivacyPolicyEngine` & `BudgetManager` | `LOCAL_INTEGRATION_VERIFIED` | HMAC consents, PII floor, 10 egress attack scenarios, atomic `BEGIN IMMEDIATE` concurrency verified. |
| `DurableTaskEngine` & `AgentRegistry` | `LOCAL_INTEGRATION_VERIFIED` | `VALIDATING` crash recovery, canonical lock TTL, `resume_task()`, caller tokens, cycle/path bounds verified. |
| `EmergencyStopController` | `LOCAL_INTEGRATION_VERIFIED` | Persistent state, revoker callbacks, forbidden agent reset, UI/API blocking (`423 LOCKED`) verified. |
| `MCPBridge`, `ComputerUseController`, `LayeredMemoryManager` | `LOCAL_INTEGRATION_VERIFIED` | JSON-RPC 2.0, `dry_run=True`, 8-layer SQLite tombstones, project isolation, skill trust ceiling verified. |
| `MobileControlManager` & `/mobile/` | `LOCAL_INTEGRATION_VERIFIED` (`403 MOBILE_REMOTE_DISABLED`) | Fail-closed `403` preserved; `/mobile` 301 redirect & Kill Switch banner verified. |
| `MacOSPlatformAdapter` | `NOT_TESTED_ON_MACOS` | Cross-platform stub; hardware unavailable on Windows host. |

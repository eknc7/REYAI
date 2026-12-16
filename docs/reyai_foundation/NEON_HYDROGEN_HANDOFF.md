# NEON + HYDROGEN HANDOFF SPECIFICATION

**From:** Carbon (Extra High — Research, Audit, Architecture)  
**To:** Neon (High — Orchestrator) & Hydrogen (High — Implementer)  
**Baseline:** `546 passed, 17 skipped` (`m:\LocalAI\agent_system` via `m:\LocalAI\.venv\Scripts\python.exe -m pytest -q`)

## 1. Verified Current State
- **VERIFIED_WORKING:** `reyai_ui_server.py`, `ui/`, `ui/mobile/`, `skill_manager.py`, `learning_system.py`, `model_router.py`, `llm_interface.py` (localhost-only), `emergency_stop.py`, `approval_gate.py`, `autonomy_policy.py`, `data_governance.py`, `permissions.py`, `observability.py`, `pc_health_readonly.py`, `project_memory.py`, `task_planner.py`, `windows_appcontainer.py`, `windows_job.py`.
- **PARTIALLY_WORKING:** Live LM Studio inference (not tested against running `127.0.0.1:1234`); Mobile remote control (UI preview + `403 MOBILE_REMOTE_DISABLED` fail-closed).
- **PROTOTYPE_ONLY (`reyai_design_studio/`):** Brand V2 finalists (`finalist_1`, `finalist_2`, `finalist_3` awaiting user approval), 10 desktop / 14 mobile prototype screens.
- **NOT_IMPLEMENTED:** Cloud Model Providers (OpenAI Responses, Anthropic, Gemini), Model Gateway, Cloud Compute Manager (Modal/RunPod/Lambda), Durable Task Engine, Computer Use runtime, OpenTelemetry, `PlatformAdapter` (macOS).

## 2. First 10 Implementation Tasks (Ordered)
1. **T1 (PlatformAdapter):** Extract OS/sandbox/secret abstraction interface from `windows_appcontainer.py` & `windows_job.py` without breaking existing tests.
2. **T2 (Model Gateway Core):** Design & implement `ModelGateway` + `ProviderAdapter` base contract + `LMStudioAdapter` wrapping existing `LMStudioClient`.
3. **T3 (Operating Modes):** Implement `LOCAL`, `HYBRID`, `CLOUD_PRIORITY` mode enforcement integrated with `data_governance.py`.
4. **T4 (Cloud Model Adapters):** Implement `OpenAIResponsesAdapter`, `AnthropicAdapter`, `GeminiAdapter` (API key via Secret Vault, never ChatGPT/Claude web subs).
5. **T5 (Durable Task Engine):** Upgrade `task_planner.py` to SQLite-backed state machine (`CREATED`..`CANCELLED`) with checkpoints, idempotency, and file locks.
6. **T6 (Agent Registry & Handoff):** Implement `AgentRegistry` (Neon, Hydrogen, Reviewer) with strict capability/permission isolation.
7. **T7 (Resource & Cost Manager):** Extend `pc_health_readonly.py` with VRAM/RAM estimation, token/cost accounting, and hard budget limits.
8. **T8 (Cloud Compute Manager):** Implement `CloudComputeManager` with `ModalAdapter` & `RunPodAdapter` (opt-in, budget-gated, auto-shutdown).
9. **T9 (MCP & Computer Use):** Implement MCP client/server bridge and permission-gated Computer Use runtime with `EmergencyStopController`.
10. **T10 (UI & Observability):** Wire Intelligence & Infrastructure, Cloud Management, Approval Center, and OpenTelemetry spans/metrics.

## 3. Parallel vs. Conflicting Work
- **Safe in Parallel:** `T4` (Cloud Adapters) + `T5` (Durable Task Engine) + `T7` (Resource/Cost Manager) once `T2` contracts are merged.
- **Conflict Risk (Serialize):** Any edits to `reyai_ui_server.py`, `ui/app.js`, or `data_governance.py` must be serialized through Neon's file-lock registry.

## 4. Neon & Hydrogen Rules
- **Neon:** Break tasks into small verifiable units, enforce file locks, run `pytest` after every merge, require independent review before marking any phase done.
- **Hydrogen:** Never modify unrelated files, never fake/mock cloud tests as live tests, never bypass `EmergencyStopController` or `403 MOBILE_REMOTE_DISABLED` without explicit user approval.

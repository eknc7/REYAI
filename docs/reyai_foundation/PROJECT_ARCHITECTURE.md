# REYAI — PROJECT ARCHITECTURE

## 1. Eight-Layer Modular Architecture
1. **User Experience Layer (`ui/`, `ui/mobile/`):** Desktop & Mobile PWAs. Zero direct model/infra coupling; communicates strictly via `/api/v1/*`.
2. **Application & API Layer (`reyai_ui_server.py`):** Localhost-only HTTP/SSE server, Host/Origin/CSRF validation, request schema validation, rate limiting, background job dispatch.
3. **Agent Orchestration Layer:** Agent Registry, Lifecycle, Neon (Orchestrator), Hydrogen (Implementer), Independent Reviewer, Handoff Protocol, Durable Task Engine.
4. **Model Layer:** Central Model Gateway, Provider Adapters (`LMStudioAdapter`, `OpenAIResponsesAdapter`, `AnthropicAdapter`, `GeminiAdapter`), Capability Registry, Routing Engine, Fallback & Cost Tracker.
5. **Execution Layer:** Local Execution (`windows_appcontainer.py`, `windows_job.py` behind `PlatformAdapter`), Cloud Execution (`CloudComputeManager`), MCP Client/Server, Browser & Computer Use Runtime.
6. **Memory & Knowledge Layer:** Session, Task, Project (`project_memory.py`), User Preference, Long-Term, Knowledge Store, Skill Knowledge, Source/Evidence Store.
7. **Security Layer:** Central Policy Engine (`permissions.py`, `approval_gate.py`, `autonomy_policy.py`, `data_governance.py`, `emergency_stop.py`), Secret Vault, Audit Log.
8. **Observability Layer (`observability.py`):** Structured JSON logs (secret-redacted), OpenTelemetry traces/metrics, token/cost/hardware telemetry.

## 2. Trust Boundaries & Data Flow
- **UI -> API:** `127.0.0.1` only, `Sec-Fetch-Site` + `Origin` CSRF, `createElement`/`textContent` DOM rendering (no `innerHTML`).
- **Agent -> Tool/Execution:** Least-privilege, task-scoped, time-boxed permissions. Irreversible actions require HITL Approval Gate.
- **Local -> Cloud:** Data Governance classifier (`Public`, `Project`, `Private`, `Sensitive`, `Secret`) blocks `Sensitive`/`Secret` egress unless explicit per-task, per-provider user approval is granted.

## 3. Cross-Platform Strategy (Windows -> macOS / Mac mini)
- Extract `PlatformAdapter` interface for process isolation, resource monitoring, and secret storage:
  - **Windows:** `windows_appcontainer.py`, `windows_job.py`, Windows Credential Manager / DPAPI.
  - **macOS (Future):** `sandbox-exec` / `launchd` / Keychain Services.

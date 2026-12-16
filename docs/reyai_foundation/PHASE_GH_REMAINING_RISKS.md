# PHASE G+H — REMAINING RISKS & HONEST LIMITATIONS

- **Date:** 2026-12-07

| ID | Risk / Gap | Severity | Status | Next Step |
|---|---|---|---|---|
| `AUDIT-SEC-01` | Secondary mutation endpoints (`/api/v1/intelligence/mode`, `/api/v1/cloud/budget`, `/api/v1/settings/providers/*`, `/api/v1/tasks/resume`) lack `_authorize_security_mutation` | `HIGH` | **OPEN** | Coordinated UI+API rollout in next security hardening pass |
| `AUDIT-SEC-02` | `GET /` auto-issues `owner` session cookie to any `127.0.0.1` client | `MEDIUM` | **OPEN** | Add startup bootstrap PIN / token UX with user approval |
| `F-RES-01` | `AdaptiveAgentScheduler` KV-cache / model unload-swap orchestration | `MEDIUM` | **OPEN** | Dedicated Resource Orchestration phase |
| `F-EXT-01` | Document ingestion / vector RAG pipeline | `MEDIUM` | **OPEN** | Dedicated Knowledge/RAG phase |
| `GH-RISK-05` | Cross-platform & Cloud parity | `INFO` | **OPEN** | Windows `LOCAL_VERIFIED`; macOS `NOT_TESTED_ON_MACOS`; Linux `NOT_IMPLEMENTED`; Cloud `NOT_CONFIGURED` |

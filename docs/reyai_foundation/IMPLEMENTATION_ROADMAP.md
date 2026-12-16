# REYAI — IMPLEMENTATION ROADMAP (PHASES 1–21)

| Phase | Name | Dependencies | Key Deliverables | Completion Criteria |
|---|---|---|---|---|
| 1 | Discovery & Audit | None | Verified baseline, module status | `546 passed, 17 skipped` verified *(Done)* |
| 2 | Core Architecture & PlatformAdapter | P1 | `PlatformAdapter` interface | Existing Windows tests pass |
| 3 | Neon/Hydrogen Orchestration | P2 | `AgentRegistry`, handoff protocol | Multi-agent unit & isolation tests pass |
| 4 | Model Gateway & Local Adapter | P2 | `ModelGateway`, `LMStudioAdapter` | Routing & mode tests pass |
| 5 | Local Resource Manager | P4 | VRAM/RAM/CPU estimation | Hardware-aware routing tests pass |
| 6 | Cloud Model Integrations | P4, P5 | OpenAI/Anthropic/Gemini adapters | Mock + opt-in live tests pass |
| 7 | Cloud GPU/CPU Execution | P5, P6 | `CloudComputeManager` (Modal/RunPod) | Budget hard-limit & auto-shutdown tests |
| 8 | Durable Task Engine | P3 | SQLite state machine, checkpoints | Crash-recovery & idempotency tests |
| 9 | Memory & Knowledge Governance | P8 | Layered memory, provenance, anti-poisoning | Memory isolation & conflict tests |
| 10 | Skill Ecosystem Isolation | P9 | Versioned, sandboxed skills | Malicious skill rejection tests |
| 11 | `/learn` Structured Pipeline | P9, P10 | Plan, source verify, skill-draft | `/learn` end-to-end tests |
| 12 | Tools, MCP & Computer Use | P8, P13 | MCP client, Computer Use runtime | Permission & emergency-stop tests |
| 13 | Central Policy Engine | P2 | Unified RBAC/ABAC, HITL gate | OWASP LLM/Agentic security suite |
| 14 | Desktop App Integration | P4–P13 | Bento Home, Infra, Approval Center | CDP UI + API integration tests |
| 15 | Mobile Control App | P13, P14 | Secure pairing, encrypted remote | Replay/rate-limit/revoke tests |
| 16 | Brand V2 & Design System | User Approval | Finalist logo lock, tokens | WCAG + CDP visual audit |
| 17 | Observability | P4–P8 | OpenTelemetry, token/cost metrics | Trace/log redaction tests |
| 18 | Performance & Cross-Platform | P2–P17 | Baseline metrics, macOS readiness | Latency/memory benchmarks |
| 19 | Full Integration & Quality | P14–P18 | End-to-end regression suite | Zero failed tests |
| 20 | Independent Audit | P19 | Security & architecture GO/NO-GO | Independent Auditor GO |
| 21 | Final Delivery | P20 | Release checklist & user handoff | User acceptance |

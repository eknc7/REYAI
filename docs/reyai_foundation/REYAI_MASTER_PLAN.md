# REYAI — MASTER PLAN

**Project:** REYAI (Personal AI Operating Platform — never use PAIOS)  
**Stage:** A — Carbon Extra High (Research, Audit, Master Architecture, Blueprint)  
**Verified Baseline:** `546 passed, 17 skipped` (`m:\LocalAI\agent_system` via `pytest`)

## 1. Core Architectural Principles
1. Modularity & loose coupling
2. Security by design (fail-closed, least privilege, HITL for irreversible actions)
3. Local-first execution (`LOCAL`, `HYBRID`, `CLOUD_PRIORITY` modes)
4. Controlled cloud usage (explicit consent, budget hard-limits, zero silent exfiltration)
5. Model & provider independence (unified Model Gateway)
6. Task-oriented, durable multi-agent orchestration (Neon + Hydrogen + future agents)
7. Verifiable automation, governed memory, and extensible Skill ecosystem
8. Platform-independent core (`Windows` primary, `macOS / Mac mini` ready via `PlatformAdapter`)

## 2. Three Operating Modes
- **LOCAL MODE:** Local models (LM Studio/Ollama), local files, local memory, offline-capable, zero cloud egress.
- **HYBRID MODE:** Local + cloud models routed by task complexity, hardware load, privacy classification, and budget.
- **CLOUD PRIORITY MODE:** User-authorized cloud routing for heavy reasoning while keeping local UI, file access, and privacy boundaries enforced.

## 3. Master Phase Overview (Phases 1–21)
- **Phase 1:** Discovery & Audit *(Completed by Carbon)*
- **Phase 2:** Core Architecture & `PlatformAdapter` (Windows/macOS abstraction)
- **Phase 3:** Neon/Hydrogen Agent Orchestration & Registry
- **Phase 4:** Model Gateway & Provider Adapters (OpenAI Responses, Anthropic, Gemini, LM Studio)
- **Phase 5:** Local Resource Manager (CPU/GPU/RAM/VRAM + routing policy)
- **Phase 6:** Cloud Model Integrations & Cost Accounting
- **Phase 7:** Cloud Compute Manager (Modal / RunPod / Lambda)
- **Phase 8:** Durable Task Engine (SQLite state machine, checkpoints, file locks)
- **Phase 9:** Layered Memory & Knowledge Governance
- **Phase 10:** Skill Ecosystem Isolation & Versioning
- **Phase 11:** `/learn` Structured Learning Pipeline
- **Phase 12:** Tools, MCP & Computer Use Runtime
- **Phase 13:** Central Policy Engine & Security Hardening
- **Phase 14:** Desktop Application Integration (Home Bento, Intelligence & Infrastructure, Approval Center)
- **Phase 15:** Mobile Control App (Secure Pairing, Encrypted Remote Control, Default-Off)
- **Phase 16:** Brand V2 & Design System Integration (pending user finalist approval)
- **Phase 17:** Observability (OpenTelemetry, token/cost telemetry)
- **Phase 18:** Performance Baseline & Cross-Platform Compatibility
- **Phase 19:** Full Integration & Quality Gates
- **Phase 20:** Independent Security & Architecture Audit
- **Phase 21:** Final Verification & User Delivery

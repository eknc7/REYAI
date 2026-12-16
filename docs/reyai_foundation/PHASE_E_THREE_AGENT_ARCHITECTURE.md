# REYAI PHASE E — THREE-AGENT INTELLIGENCE ARCHITECTURE

**Primary Agents:**
1. **FATİH — İstanbul** (`fatih`, `chief_orchestrator`): *"Planla, dağıt, denetle, doğrula ve sonuçlandır."*
2. **SMYRAL — İzmir** (`smyral`, `research_analyst`): *"Araştır, karşılaştır, doğrula ve kanıtla."*
3. **PHALYON — Antalya** (`phalyon`, `engineering_executor`): *"İncele, geliştir, uygula, test et ve teslim et."*

---

## 1. Architectural Separation (Identity vs Runtime vs Model)
- **Agent Identity (`AgentRegistry`):** `agent_id`, `display_name`, `city`, `role`, `motto`, `system_instructions`, `permissions`, `allowed_tools`, `memory_scopes`, `preferred_skills`.
- **Agent Runtime (`ThreeAgentCoordinator` + `AdaptiveAgentScheduler` + `DurableTaskEngine`):** Dynamic hardware-aware concurrency (`1..3` slots), SQLite state persistence, checkpoints, bounded rework (`max_rework_cycles=1`), and recovery.
- **Model Instance (`ModelGateway`):** Local-first (`LMStudioAdapter`, shared `qwen/qwen3.5-4b` or `qwen2.5-coder-7b-instruct`), optional cloud APIs (`OpenAIResponsesAdapter`, `AnthropicAdapter`, `GeminiAdapter`) strictly gated by `PrivacyPolicyEngine` and `BudgetManager`.
- **Invariance Guarantee:** Changing an agent's model (`AgentRegistry.reassign_model()`) does **not** alter its identity, permissions, memory scopes, or motto.

---

## 2. Transition from Legacy Neon / Hydrogen
- Legacy `neon`, `hydrogen`, `carbon`, and `reviewer` identities remain registered with `is_legacy=True` and `LEGACY_AGENT_ALIASES` (`resolve_canonical_agent`) so all Phase B/C/D workflows (`/api/v1/tasks/execute`) continue working with zero regressions.
- All new UI cards, `/api/v1/agents/three/*` endpoints, and Phase E workflows run canonically on **FATİH**, **SMYRAL**, and **PHALYON**.

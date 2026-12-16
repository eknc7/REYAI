# REYAI — SECURITY THREAT MODEL

Aligned with **OWASP Top 10 for LLM Applications** and **OWASP Top 10 for Agentic Applications (ASI01–ASI10)**.

## 1. Central Policy Engine Requirements
- **Least Privilege:** Task-scoped, time-boxed permissions; read access never implies write/delete.
- **HITL Approval Gate:** Mandatory for irreversible deletion, policy changes, privilege escalation, sensitive data egress, budget limit increases, and remote control activation.
- **Emergency Stop (`emergency_stop.py`):** Immediate halt across all agents, tools, Computer Use, and cloud jobs.

## 2. Threat Matrix (Core Risks)
| Threat | Surface | Risk | Preventive Control | Detection / Recovery |
|---|---|---|---|---|
| Prompt / Indirect Injection (LLM01) | Files, web, `/learn` | High | Untrusted data tagging, strict system/data separation | Guardrail scan, task abort |
| Sensitive Data Disclosure (LLM02) | Cloud Model/GPU egress | Critical | `data_governance.py` classifier + per-task approval | Secret redaction, block egress |
| Excessive Agency / Tool Misuse (LLM03, ASI02) | Tools, Computer Use | Critical | JSON schema allowlists, `approval_gate.py`, AppContainer | Audit log, Emergency Stop |
| Memory Poisoning (ASI06) | Long-term / RAG memory | High | Provenance tracking, untrusted memory boundary | Quarantine/rollback memory |
| Insecure Inter-Agent Comm (ASI07) | Neon <-> Hydrogen | High | Signed/authenticated handoffs, no privilege inheritance | Reject unverified messages |
| Unbounded Consumption (LLM10) | Cloud APIs & GPUs | High | Hard daily/monthly budget limits, auto-shutdown | Rate limit, kill-switch |
| Malicious Skills (ASI04) | `skill_manager.py` | High | Skill isolation, integrity hash, no auto-run | Static scan, disable skill |
| Mobile Remote Abuse | `ui/mobile/` bridge | Critical | Default-off (`403 MOBILE_REMOTE_DISABLED`), pairing, replay guard | Session revoke, audit log |

# REYAI PHASE E — SECURITY AUDIT

1. **Emergency Stop Invariant (`emergency_stop.py`):** Added `fatih`, `smyral`, and `phalyon` to `_FORBIDDEN_RESET_ACTORS`; none of the three agents can reset Kill Switch or Read-Only mode even with `confirm_user=True`.
2. **Privilege Separation & Anti-Impersonation (`agent_registry.py`):** SMYRAL lacks `workspace:write`; PHALYON lacks `task:assign`; HMAC caller tokens prevent agent spoofing; cyclic delegation and depth > 6 are rejected.
3. **Memory & Prompt Injection (`layered_memory.py`):** Private `session` working memory is isolated per `agent_id`; unverified/low-confidence entries cannot enter `long_term`; prompt injection signals are quarantined.
4. **ModelFoundry Training Privacy (`model_foundry.py`):** Private user chats, unapproved datasets, secrets, and prompt injections are rejected fail-closed; original base models cannot be overwritten (`overwrite_original=False`).
5. **Static Production AST Gate:** `production_gate.audit_static_production_invariants()` -> **`(True, ())`**.
6. **Preserved Hard Boundaries:** `LOCAL` mode zero cloud egress, `403 MOBILE_REMOTE_DISABLED`, `ComputerUseController` `dry_run=True`, and `ApprovalGate` remain intact.

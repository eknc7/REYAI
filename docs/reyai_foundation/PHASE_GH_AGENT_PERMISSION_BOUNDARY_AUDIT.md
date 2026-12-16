# PHASE G+H — AGENT PERMISSION BOUNDARY AUDIT

- **Date:** 2026-12-07
- **Primary Finding (`AUDIT-PERM-01` — HIGH -> CLOSED):**
  - Previously, `AgentToolExecutor._authorize()` (`agent_tools.py:193-220`) accepted a raw `agent_id` string without verifying `caller_token`, and `ReyaiUIBackend.agent_orchestrator` (`reyai_ui_server.py:499`) did not set `require_caller_auth=True`.
  - **Remediation Applied:**
    - Added `require_caller_token: bool = False` to `AgentToolExecutor.__init__` and `caller_token: str | None = None` to `_authorize()` and all 7 tool methods, verifying `self.agent_registry.verify_caller_token(spec.agent_id, caller_token)`.
    - Enabled `require_caller_token=True` and `require_caller_auth=True` on `ReyaiUIBackend` (`reyai_ui_server.py:499-546`).
    - Updated `ThreeAgentCoordinator` (`three_agent_runtime.py`) to issue and pass `smyral` and `phalyon` HMAC `caller_token`s on every tool call.
- **Adversarial Proof (`tests/test_phase_gh_independent_audit_security.py::test_audit_e_cross_agent_permission_isolation_and_spoofing_blocked`):**
  - Calling `workspace_edit_file(agent_id="phalyon")` without `caller_token` -> `AccessDeniedError` (**PASS**).
  - Spoofing `agent_id="phalyon"` with SMYRAL's `caller_token` -> `AccessDeniedError` (**PASS**).
  - Spoofing `agent_id="smyral"` with PHALYON's `caller_token` for `web_search` -> `AccessDeniedError` (**PASS**).
  - FATİH calling `workspace_edit_file` even with FATİH's own valid token -> `AccessDeniedError` (**PASS**).
  - PHALYON calling `agent_orchestrator.handoff()` or forging FATİH's handoff -> `PrivilegeEscalationError` (**PASS**).
  - `AgentMessage` permission escalation (`workspace:write` attached by `smyral`) -> `PrivilegeEscalationError` (**PASS**).

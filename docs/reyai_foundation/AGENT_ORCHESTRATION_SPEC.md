# AGENT ORCHESTRATION SPEC
`AgentRegistry` tracks ID, role, model, provider, permissions, task bounds, status, cost, and audit log. Agents never inherit each other's privileges. Task lifecycle: `CREATED -> PLANNED -> QUEUED -> ASSIGNED -> RUNNING -> WAITING -> BLOCKED -> VALIDATING -> SUCCEEDED | FAILED | CANCELLED`.

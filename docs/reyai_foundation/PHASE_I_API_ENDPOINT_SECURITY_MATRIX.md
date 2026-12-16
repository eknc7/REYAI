# PHASE I — API ENDPOINT SECURITY MATRIX

- **Date:** 2026-12-07
- **Source Audited:** `reyai_ui_server.py` (`ReyaiRequestHandler._handle_api`, `_serve_static`, `_dispatch`)
- **Total HTTP API Endpoints Inventoried:** `48` API route handlers (`19` `GET /api/v1/*` endpoints: `18` R0 read-only + `1` authenticated `GET /api/v1/security/session`; and `29` mutation/session/command endpoints: `2` `PUT` + `27` `POST`, shown across `31` policy rows below because `kill-switch` and `read-only` separate `enabled=true` vs `enabled=false`), plus static `GET /`, `GET /mobile/`, `HEAD`, `OPTIONS`, and `PATCH`/`DELETE` fail-closed dispatch.

## 1. Read-Only Endpoints (`GET`)

| Endpoint | Method | Action | Auth Required | Side Effects | Test Status |
|---|---|---|---|---|---|
| `/` & `/mobile/` & static assets | `GET` | Serve static UI/PWA files | None | None (no `Set-Cookie`, no session) | **VERIFIED** (`test_audit_sec_02_no_auto_session_and_full_session_lifecycle`) |
| `/api/v1/system/overview` | `GET` | System summary | None (R0) | None | **VERIFIED** |
| `/api/v1/system/health` | `GET` | PC health snapshot (R0) | None (R0) | None | **VERIFIED** |
| `/api/v1/home/layout` | `GET` | Read Home layout preferences | None (R0) | None | **VERIFIED** |
| `/api/v1/skills` | `GET` | List discovered skills | None (R0) | None | **VERIFIED** |
| `/api/v1/skills/validate` | `GET` | Validate skills | None (R0) | None | **VERIFIED** |
| `/api/v1/skills/{name}` | `GET` | Read skill definition | None (R0) | None | **VERIFIED** |
| `/api/v1/learn/proposals` | `GET` | List `/learn` proposals | None (R0) | None | **VERIFIED** |
| `/api/v1/tasks` | `GET` | List plans, history, durable tasks | None (R0) | None | **VERIFIED** |
| `/api/v1/memory` | `GET` | List governed memory (`DATA_ONLY`, redacted) | None (R0) | None | **VERIFIED** |
| `/api/v1/security/status` | `GET` | Security & AST invariant status | None (R0) | None | **VERIFIED** |
| `/api/v1/security/session` | `GET` | Inspect current session + CSRF token | `reyai_sid` cookie (`401` if missing/invalid) | None | **VERIFIED** |
| `/api/v1/mobile/bridge/status` | `GET` | Read mobile bridge status | None (R0) | None | **VERIFIED** |
| `/api/v1/intelligence/status` | `GET` | Read gateway, routing & hardware status | None (R0) | None | **VERIFIED** |
| `/api/v1/settings/providers` | `GET` | Read provider status & vault key names (no secrets) | None (R0) | None | **VERIFIED** |
| `/api/v1/cloud/status` | `GET` | Read cloud compute & budget summary | None (R0) | None | **VERIFIED** |
| `/api/v1/agents/status` | `GET` | Read agent registry & scheduler status | None (R0) | None | **VERIFIED** |
| `/api/v1/agents/three/status` | `GET` | Read 3-agent status & tool audit log | None (R0) | None | **VERIFIED** |
| `/api/v1/tools/status` | `GET` | Read registered tools & audit log | None (R0) | None | **VERIFIED** |
| `/api/v1/telemetry/summary` | `GET` | Read telemetry spans | None (R0) | None | **VERIFIED** |

## 2. Mutation, Session & Command Endpoints (`POST`, `PUT`, `PATCH`, `DELETE`)

All mutation endpoints enforce: **Host header check** + **Origin required & same-origin port** + **Referer check (if present)** + **Content-Type: `application/json`** + **JSON size/schema** + **Privilege-spoof field rejection** + **Rate limiting** (except emergency stop activation).

| # | Endpoint | Method | Action | Auth & Role/Scope | CSRF & Origin/Referer | Challenge Required | Risk | Test Status |
|---|---|---|---|---|---|---|---|---|
| 1 | `/api/v1/security/session/login` | `POST` | Exchange bootstrap token for owner session | Bootstrap token (`401` on invalid) | Origin + Referer + JSON (`login` rate limit) | Bootstrap token | **R3** | **VERIFIED** |
| 2 | `/api/v1/security/session/logout` | `POST` | Revoke current session & bound challenges | Active session (`reyai_sid`) | Rotating CSRF + Origin/Referer | None | **R2** | **VERIFIED** |
| 3 | `/api/v1/security/session/refresh` | `POST` | Rotate `sid` & `csrf_token`, revoke old `sid` | Active session (`reyai_sid`) | Rotating CSRF + Origin/Referer | None | **R2** | **VERIFIED** |
| 4 | `/api/v1/security/session/revoke-all` | `POST` | Revoke all active sessions | `owner` + `security:admin` | Rotating CSRF + Origin/Referer | `sessions_revoke_all` | **R5** | **VERIFIED** |
| 5 | `/api/v1/security/challenge` | `POST` | Issue target-bound HMAC single-use challenge | `owner` + `security:admin` | Rotating CSRF + Origin/Referer (`challenge` rate limit) | N/A | **R3** | **VERIFIED** |
| 6 | `/api/v1/security/kill-switch` (`enabled=true`) | `POST` | Activate global Emergency Stop | `owner` or `operator` (`security:emergency`) | Rotating CSRF + Origin/Referer (rate-limit exempt) | None (immediate) | **R3** | **VERIFIED** |
| 7 | `/api/v1/security/kill-switch` (`enabled=false`) | `POST` | Disable global Emergency Stop | `owner` + `security:admin` | Rotating CSRF + Origin/Referer | `kill_switch_disable` | **R5** | **VERIFIED** |
| 8 | `/api/v1/security/read-only` (`enabled=true`) | `POST` | Enable read-only mode | `owner` or `operator` (`security:emergency`) | Rotating CSRF + Origin/Referer (rate-limit exempt) | None (immediate) | **R3** | **VERIFIED** |
| 9 | `/api/v1/security/read-only` (`enabled=false`) | `POST` | Disable read-only mode | `owner` + `security:admin` | Rotating CSRF + Origin/Referer | `read_only_disable` | **R5** | **VERIFIED** |
| 10 | `/api/v1/intelligence/mode` | `POST` | Change operating mode (`LOCAL`/`HYBRID`/`CLOUD_PRIORITY`) | `owner` + `security:admin` | Rotating CSRF + Origin/Referer | `operating_mode_change` (when `!= LOCAL`) | **R4** | **VERIFIED** |
| 11 | `/api/v1/intelligence/auto-routing` | `POST` | Toggle auto-routing | `settings:write` | Rotating CSRF + Origin/Referer | None | **R2** | **VERIFIED** |
| 12 | `/api/v1/intelligence/reconnect` | `POST` | Re-probe local LM Studio | `settings:write` | Rotating CSRF + Origin/Referer | None | **R1** | **VERIFIED** |
| 13 | `/api/v1/settings/providers/key` | `POST` | Set or delete provider API key in vault | `owner` + `settings:secrets` | Rotating CSRF + Origin/Referer | `provider_key_change` (target=`key_name`) | **R4** | **VERIFIED** |
| 14 | `/api/v1/settings/providers/config` | `POST` | Configure provider enablement/preferences | `owner` + `settings:write` | Rotating CSRF + Origin/Referer | `provider_config_change` (target=`provider`) | **R3** | **VERIFIED** |
| 15 | `/api/v1/cloud/budget` | `POST` | Update daily/monthly cloud budget limits | `owner` + `budget:write` | Rotating CSRF + Origin/Referer | `cloud_budget_update` | **R4** | **VERIFIED** |
| 16 | `/api/v1/home/layout` | `PUT` | Save Home bento layout & theme prefs | `settings:write` | Rotating CSRF + Origin/Referer | None | **R1** | **VERIFIED** |
| 17 | `/api/v1/skills` | `POST` | Create project or global skill | `owner` + `skills:write` | Rotating CSRF + Origin/Referer | `skill_global_create` (when `scope=global`) | **R3** | **VERIFIED** |
| 18 | `/api/v1/skills/{name}` | `PUT` | Update skill | `owner` + `skills:write` | Rotating CSRF + Origin/Referer | `skill_critical_update` (if global/critical) | **R3** | **VERIFIED** |
| 19 | `/api/v1/skills/{name}/status` | `POST` | Enable/disable skill | `owner` + `skills:write` | Rotating CSRF + Origin/Referer | `skill_critical_status` (if critical disable) | **R3** | **VERIFIED** |
| 20 | `/api/v1/skills/select` | `POST` | Run skill selection & privacy routing | `skills:read` | Rotating CSRF + Origin/Referer | None | **R1** | **VERIFIED** |
| 21 | `/api/v1/learn/run` | `POST` | Run `/learn` proposal pipeline | `learn:write` | Rotating CSRF + Origin/Referer | None | **R1** | **VERIFIED** |
| 22 | `/api/v1/learn/proposals/{id}/approve` | `POST` | Persist `/learn` proposal to memory/skills | `owner` + `learn:approve` | Rotating CSRF + Origin/Referer | `learn_proposal_approve` (`{id}` or `{id}:security`) | **R3** | **VERIFIED** |
| 23 | `/api/v1/learn/proposals/{id}/reject` | `POST` | Reject `/learn` proposal | `owner` + `learn:approve` | Rotating CSRF + Origin/Referer | None | **R2** | **VERIFIED** |
| 24 | `/api/v1/tasks/plan` | `POST` | Create multi-session task plan | `tasks:write` | Rotating CSRF + Origin/Referer | None | **R2** | **VERIFIED** |
| 25 | `/api/v1/tasks/execute` | `POST` | Execute Neon->Hydrogen durable workflow | `tasks:execute` | Rotating CSRF + Origin/Referer | None | **R2** | **VERIFIED** |
| 26 | `/api/v1/tasks/resume` | `POST` | Resume interrupted durable task | `owner` + `tasks:execute` | Rotating CSRF + Origin/Referer | `task_resume` (target=`task_id`) | **R3** | **VERIFIED** |
| 27 | `/api/v1/tasks/cancel` | `POST` | Cancel durable task | `tasks:execute` | Rotating CSRF + Origin/Referer | None | **R2** | **VERIFIED** |
| 28 | `/api/v1/agents/three/execute` | `POST` | Execute 3-agent FATİH->SMYRAL->PHALYON flow | `agents:execute` | Rotating CSRF + Origin/Referer | None | **R2** | **VERIFIED** |
| 29 | `/api/v1/agents/scheduler/profile` | `POST` | Change AdaptiveAgentScheduler profile | `owner` + `agents:admin` | Rotating CSRF + Origin/Referer | None | **R3** | **VERIFIED** |
| 30 | `/api/v1/chat` | `POST` | Chat / route to 3-agent coordinator | `tasks:execute` | Rotating CSRF + Origin/Referer | None | **R2** | **VERIFIED** |
| 31 | `/api/v1/mobile/bridge/command` | `POST` | Remote mobile command (DISABLED) | Fail-closed `403` | Origin/Referer + JSON | N/A (always `403 MOBILE_REMOTE_DISABLED`) | **R5** | **VERIFIED** |

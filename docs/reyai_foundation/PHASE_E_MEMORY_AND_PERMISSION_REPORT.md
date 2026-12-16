# REYAI PHASE E — MEMORY & PERMISSION REPORT

## 1. Scoped Memory Architecture (`layered_memory.py`)
- Added `agent_id` column (with backward-compatible SQLite `ALTER TABLE` migration) to `LayeredMemoryEntry`.
- **Shared vs Private Layers:**
  - `global`, `project`, `evidence` (SMYRAL research findings), `task` (PHALYON execution artifacts): shared within `project_id` under `TrustLevel.TOOL_OUTPUT` and `DATA_ONLY` wrapping.
  - `session` (agent private working memory): isolated per `agent_id` — `query(..., requester_agent="phalyon")` cannot read `smyral`'s private `session` entries.
- **Anti-Poisoning & Trust Gate:** `long_term` writes require `user_approved=True` AND reject unverified (`TrustLevel.UNTRUSTED_EXTERNAL`) or low-confidence (`< 0.6`) entries; prompt injection signals are quarantined automatically.

## 2. Separate Agent Permission Profiles (`agent_registry.py`)
- **FATİH:** `repo:read`, `plan:create`, `task:assign`, `task:review`, `code:review`, `agent:coordinate`, `approval:request`, `memory:read_shared`, `memory:write_coordination`.
- **SMYRAL:** `repo:read`, `research:web`, `research:docs`, `data:analyze`, `source:verify`, `memory:read_shared`, `memory:write_research` (**NO `workspace:write`**, **NO `task:assign`**).
- **PHALYON:** `repo:read`, `workspace:write`, `test:run`, `code:debug`, `system:integrate`, `memory:read_shared`, `memory:write_engineering` (**NO `task:assign`**).

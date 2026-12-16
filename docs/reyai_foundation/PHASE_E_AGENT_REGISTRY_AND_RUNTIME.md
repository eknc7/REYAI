# REYAI PHASE E — AGENT REGISTRY & RUNTIME REPORT

## 1. `AgentRegistry` (`agent_registry.py`)
- Added `PRIMARY_AGENT_IDS = ("fatih", "smyral", "phalyon")`, `LEGACY_AGENT_ALIASES`, and `resolve_canonical_agent()`.
- Extended `AgentSpec` with `display_name`, `city`, `motto`, `system_instructions`, `memory_scopes`, `preferred_skills`, `is_legacy`, `current_task_id`, `last_result_summary`, `last_error`, `completed_tasks`, and `failed_tasks`.
- Added `list_primary_agents()`, `list_agents(include_legacy=True)`, `reassign_model()`, and `update_runtime_state()`.

## 2. `AdaptiveAgentScheduler` & `ThreeAgentCoordinator` (`three_agent_runtime.py`)
- **Identity Count = 3**, **Concurrent Agent Count = Dynamic (`1..3`)**.
- Profiles: `AUTO` (default), `LOW_RESOURCE` (max 1), `BALANCED` (up to 2 if hardware fits), `HIGH_PERFORMANCE` (up to 3 ONLY if hardware fits).
- Reserves `2048 MiB` RAM and `768 MiB` VRAM for host OS responsiveness; triggers OOM/saturation guard when CPU >= 90% or free RAM/VRAM falls below safe thresholds, queueing tasks with explicit `wait_reason`.
- Supports shared resident local models safely via serialized/slot-managed execution without requiring 3 simultaneous models in VRAM.
- Includes opt-in local proactive automation hooks (`register_proactive_rule(..., user_approved=True)`) explicitly warning that local schedulers do not run when the PC is powered off.

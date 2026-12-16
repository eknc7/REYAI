from __future__ import annotations

from pathlib import Path

import pytest

from agent_registry import AgentOrchestrator, AgentRegistry, PrivilegeEscalationError
from durable_task_engine import DurableTaskEngine, FileConflictError, InvalidTransitionError, TaskState
from emergency_stop import EmergencyStopController


def test_durable_task_engine_idempotency_recovery_and_file_locks(tmp_path: Path) -> None:
    db = tmp_path / "tasks.sqlite"
    eng = DurableTaskEngine(db)
    try:
        t1 = eng.create_task(description="Build gateway", idempotency_key="idem-gw-1")
        t1_dup = eng.create_task(description="Build gateway", idempotency_key="idem-gw-1")
        assert t1["task_id"] == t1_dup["task_id"]

        eng.transition(t1["task_id"], TaskState.PLANNED)
        eng.transition(t1["task_id"], TaskState.ASSIGNED, agent_id="hydrogen")
        eng.transition(t1["task_id"], TaskState.RUNNING)
        eng.save_checkpoint(t1["task_id"], "step_1", {"files_done": 1})

        # Invalid transition SUCCEEDED directly from CREATED should fail on another task
        t2 = eng.create_task(description="Second task")
        with pytest.raises(InvalidTransitionError):
            eng.transition(t2["task_id"], TaskState.SUCCEEDED)

        # File lock prevents concurrent edit by another task/agent
        eng.acquire_file_lock(file_path="m:\\LocalAI\\agent_system\\model_gateway.py", task_id=t1["task_id"], agent_id="hydrogen")
        with pytest.raises(FileConflictError):
            eng.acquire_file_lock(file_path="m:\\LocalAI\\agent_system\\model_gateway.py", task_id=t2["task_id"], agent_id="other")
    finally:
        eng.close()

    # Simulate restart recovery
    eng2 = DurableTaskEngine(db)
    try:
        recovered = eng2.recover_interrupted_tasks()
        assert len(recovered) == 1
        assert recovered[0]["state"] == TaskState.WAITING.value
        assert recovered[0]["latest_checkpoint"]["step_name"] == "step_1"
    finally:
        eng2.close()


def test_agent_registry_and_privilege_bounded_handoff(tmp_path: Path) -> None:
    eng = DurableTaskEngine(tmp_path / "tasks.sqlite")
    reg = AgentRegistry()
    estop = EmergencyStopController()
    orch = AgentOrchestrator(registry=reg, task_engine=eng, emergency_stop=estop)
    try:
        t = eng.create_task(description="Implement feature")
        ho = orch.handoff(
            task_id=t["task_id"],
            from_agent="neon",
            to_agent="hydrogen",
            requested_permissions=frozenset({"repo:read", "workspace:write"}),
            file_scope=("m:\\LocalAI\\agent_system\\foo.py",),
            message="Implement foo.py safely",
        )
        assert ho.payload_data.trust_boundary == "DATA_ONLY_NEVER_EXECUTE"

        # Cannot escalate beyond recipient's permissions
        with pytest.raises(PrivilegeEscalationError):
            orch.handoff(
                task_id=t["task_id"],
                from_agent="neon",
                to_agent="reviewer",
                requested_permissions=frozenset({"workspace:write"}),
                file_scope=(),
                message="Try write",
            )
    finally:
        eng.close()

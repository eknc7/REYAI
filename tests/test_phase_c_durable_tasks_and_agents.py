from __future__ import annotations

import time
from pathlib import Path

import pytest

from agent_registry import AgentOrchestrator, AgentRegistry, AgentSpec, PrivilegeEscalationError
from durable_task_engine import DurableTaskEngine, FileConflictError, InvalidTransitionError, TaskState
from emergency_stop import EmergencyStopController, EmergencyStopError
from permissions import AccessDeniedError, PermissionManager


def test_durable_task_validating_recovery_reverification_and_canonical_locks(tmp_path: Path) -> None:
    db = tmp_path / "tasks.sqlite"
    estop = EmergencyStopController()
    eng = DurableTaskEngine(db, emergency_stop=estop)
    try:
        t = eng.create_task(description="Validate model", idempotency_key="")
        eng.transition(t["task_id"], TaskState.PLANNED)
        eng.transition(t["task_id"], TaskState.ASSIGNED, agent_id="hydrogen")
        eng.transition(t["task_id"], TaskState.RUNNING)
        eng.transition(t["task_id"], TaskState.VALIDATING)
        eng.save_checkpoint(t["task_id"], "val_step", {"token": "sk-proj-secret1234567890abcdef"})

        # Path canonicalization blocks traversal lock bypass
        eng.acquire_file_lock(
            file_path=str(tmp_path / "ws" / "app.py"),
            task_id=t["task_id"],
            agent_id="hydrogen",
            ttl_sec=0.2,
        )
        t2 = eng.create_task(description="Conflicting task")
        with pytest.raises(FileConflictError):
            eng.acquire_file_lock(
                file_path=str(tmp_path / "ws" / "sub" / ".." / "app.py"),
                task_id=t2["task_id"],
                agent_id="reviewer",
            )
    finally:
        eng.close()

    # Restart recovery: VALIDATING -> WAITING works without crash, releases locks, requires re-verification
    eng2 = DurableTaskEngine(db, emergency_stop=estop)
    try:
        rec = eng2.recover_interrupted_tasks()
        assert len(rec) == 1
        assert rec[0]["state"] == TaskState.WAITING.value
        assert rec[0]["requires_reverification"] is True
        assert "[REDACTED_KEY]" in rec[0]["latest_checkpoint"]["data"]["token"]

        with pytest.raises(PermissionError):
            eng2.transition(t["task_id"], TaskState.RUNNING)
        with pytest.raises(PermissionError):
            eng2.resume_task(t["task_id"], permissions_verified=True, approval_valid=False)

        resumed = eng2.resume_task(t["task_id"], permissions_verified=True, approval_valid=True)
        assert resumed["state"] == TaskState.RUNNING.value

        # EmergencyStop halts active tasks
        estop.activate_kill_switch(reason="halt")
        assert eng2.get_task(t["task_id"])["state"] == TaskState.BLOCKED.value
        with pytest.raises(EmergencyStopError):
            eng2.create_task(description="blocked")
    finally:
        eng2.close()


def test_agent_registry_spoof_cycle_and_path_bounds(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    pm = PermissionManager(config_path=tmp_path / "cfg.json")
    pm.allow_dir(ws)
    estop = EmergencyStopController()
    eng = DurableTaskEngine(tmp_path / "dte.sqlite", emergency_stop=estop)
    reg = AgentRegistry(emergency_stop=estop)
    orch = AgentOrchestrator(
        registry=reg,
        task_engine=eng,
        emergency_stop=estop,
        permission_manager=pm,
        require_caller_auth=True,
    )
    try:
        # Cannot overwrite built-in agent without confirm_user=True
        with pytest.raises(PrivilegeEscalationError):
            reg.register(
                AgentSpec(agent_id="reviewer", role="auditor", model="m", provider="lmstudio", permissions=frozenset({"workspace:write"}))
            )

        t = eng.create_task(description="Feature")
        neon_tok = reg.issue_caller_token("neon")

        # Spoofed caller token rejected
        with pytest.raises(PrivilegeEscalationError):
            orch.handoff(
                task_id=t["task_id"],
                from_agent="neon",
                to_agent="hydrogen",
                requested_permissions=frozenset({"workspace:write"}),
                file_scope=(str(ws / "a.py"),),
                message="spoof",
                caller_token="fake-token",
            )

        # Unauthorized delegation by hydrogen (no task:assign) rejected
        h_tok = reg.issue_caller_token("hydrogen")
        with pytest.raises(PrivilegeEscalationError):
            orch.handoff(
                task_id=t["task_id"],
                from_agent="hydrogen",
                to_agent="reviewer",
                requested_permissions=frozenset({"repo:read"}),
                file_scope=(),
                message="delegate",
                caller_token=h_tok,
            )

        # Out-of-workspace file access rejected
        with pytest.raises(AccessDeniedError):
            orch.handoff(
                task_id=t["task_id"],
                from_agent="neon",
                to_agent="hydrogen",
                requested_permissions=frozenset({"workspace:write"}),
                file_scope=(str(tmp_path / "outside.py"),),
                message="escape",
                caller_token=neon_tok,
            )

        # Valid handoff succeeds
        ho = orch.handoff(
            task_id=t["task_id"],
            from_agent="neon",
            to_agent="hydrogen",
            requested_permissions=frozenset({"workspace:write"}),
            file_scope=(str(ws / "ok.py"),),
            message="safe edit",
            caller_token=neon_tok,
        )
        assert ho.to_agent == "hydrogen"
    finally:
        eng.close()


def test_approval_gate_agent_binding_ttl_and_str_tickets(tmp_path: Path) -> None:
    from approval_gate import ApprovalGate, WritePlan

    gate = ApprovalGate()
    plan = WritePlan(
        operation="create",
        target=str(tmp_path / "sample.py"),
        existed=False,
        base_sha256=None,
        old_content="",
        new_content="x = 1\n",
        diff_text="+++ sample.py\n+x = 1\n",
    )

    gate.grant_for_plan("t_agent", plan, agent_id="hydrogen", ttl_seconds=5.0)
    # Legacy invariant: _grants.values() must remain str ticket IDs
    assert all(isinstance(v, str) for v in gate._grants.values())
    assert gate.has_grant("t_agent", plan, agent_id="hydrogen") is True
    assert gate.consume_for_plan("t_agent", plan, agent_id="reviewer") is False
    assert gate.consume_for_plan("t_agent", plan, agent_id=None) is False
    assert gate.consume_for_plan("t_agent", plan, agent_id="hydrogen") is True
    assert gate.consume_for_plan("t_agent", plan, agent_id="hydrogen") is False

    # TTL expiration
    gate.grant_for_plan("t_ttl", plan, agent_id="hydrogen", ttl_seconds=0.02)
    time.sleep(0.05)
    assert gate.has_grant("t_ttl", plan, agent_id="hydrogen") is False
    assert gate.consume_for_plan("t_ttl", plan, agent_id="hydrogen") is False

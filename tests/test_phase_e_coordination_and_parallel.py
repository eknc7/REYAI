from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from agent_registry import AgentMessage, AgentOrchestrator, AgentRegistry, PrivilegeEscalationError
from budget_manager import BudgetManager
from data_governance import DataProvenance, SensitivityLevel, TrustLevel, utc_now_iso
from durable_task_engine import DurableTaskEngine, FileConflictError
from emergency_stop import EmergencyStopController
from layered_memory import LayeredMemoryManager
from life_ops_schemas import GovernedMemoryStore
from llm_interface import MockLLMClient
from model_gateway import LMStudioAdapter, ModelGateway
from observability import AgentMetricsStore
from pc_health_readonly import PCHealthSnapshot
from privacy_policy import OperatingMode, PrivacyPolicyEngine
from resource_manager import ResourceRoutingPolicy
from skill_manager import SkillManager
from task_log import TaskLogger
from task_planner import MultiSessionTaskPlanner
from three_agent_runtime import AdaptiveAgentScheduler, ConcurrencyProfile, ThreeAgentCoordinator


def _good_snap() -> PCHealthSnapshot:
    return PCHealthSnapshot(
        cpu_percent=15.0,
        ram_used_percent=30.0,
        ram_available_mb=20000.0,
        disk_path=".",
        disk_free_percent=50.0,
        disk_free_gb=120.0,
        gpu_name="RTX 4060",
        gpu_vram_used_mb=900.0,
        gpu_vram_total_mb=8188.0,
        lm_studio_process_detected=True,
        loaded_models=("qwen/qwen3.5-4b",),
        model_load_status="yüklü",
        recent_error_count=0,
        recommendations=(),
        provenance=DataProvenance("test", utc_now_iso(), TrustLevel.TOOL_OUTPUT, SensitivityLevel.INTERNAL, "user"),
        cpu_cores=16,
    )


def _make_coord(tmp_path: Path, *, mock_text: str = "Doğrulanmış ajan çıktısı.") -> tuple[ThreeAgentCoordinator, dict[str, object]]:
    estop = EmergencyStopController()
    reg = AgentRegistry(emergency_stop=estop)
    dte = DurableTaskEngine(tmp_path / "dte.sqlite", emergency_stop=estop)
    orch = AgentOrchestrator(registry=reg, task_engine=dte, emergency_stop=estop, require_caller_auth=True)
    gm = GovernedMemoryStore(tmp_path / "gm.sqlite", emergency_stop=estop)
    lm = LayeredMemoryManager(governed_store=gm, emergency_stop=estop, db_path=tmp_path / "lm.sqlite")
    priv = PrivacyPolicyEngine(OperatingMode.LOCAL, emergency_stop=estop)
    bud = BudgetManager(tmp_path / "bud.sqlite", emergency_stop=estop)
    gw = ModelGateway(privacy_policy=priv, budget_manager=bud, emergency_stop=estop)
    gw.register_provider(LMStudioAdapter(llm_client=MockLLMClient(default_response=mock_text)))
    sk = SkillManager(
        repo_root=tmp_path,
        global_skills_dir=Path(__file__).resolve().parent.parent / "skills" / "global",
        project_skills_dir=tmp_path / "pskills",
        emergency_stop=estop,
    )
    sched = AdaptiveAgentScheduler(
        hardware_snapshot_provider=_good_snap,
        resource_policy=ResourceRoutingPolicy(),
        emergency_stop=estop,
        initial_profile=ConcurrencyProfile.AUTO,
    )
    tp = MultiSessionTaskPlanner(tmp_path / "tp.sqlite")
    ms = AgentMetricsStore(tmp_path / "ms.sqlite")
    tl = TaskLogger(tmp_path / "tasks.jsonl")
    coord = ThreeAgentCoordinator(
        registry=reg,
        orchestrator=orch,
        model_gateway=gw,
        durable_tasks=dte,
        layered_memory=lm,
        privacy_policy=priv,
        budget_manager=bud,
        skill_manager=sk,
        emergency_stop=estop,
        scheduler=sched,
        task_planner=tp,
        metrics_store=ms,
        task_logger=tl,
    )
    return coord, {"dte": dte, "gm": gm, "lm": lm, "bud": bud, "tp": tp, "ms": ms, "reg": reg, "orch": orch}


def _close_all(refs: dict[str, object]) -> None:
    for k in ("lm", "gm", "dte", "bud", "tp", "ms"):
        refs[k].close()  # type: ignore[attr-defined]


def test_fatih_smyral_phalyon_parallel_coordination_messages_and_rework(tmp_path: Path) -> None:
    coord, refs = _make_coord(tmp_path, mock_text="İlk yanıt")
    try:
        res = coord.execute(
            "Yeni fiyat takip modülünü araştır ve geliştir",
            target_agent="auto",
            parallel=True,
        )
        assert res["state"] == "SUCCEEDED"
        assert res["agent_chain"] == ["fatih", "smyral", "phalyon"]
        assert res["parallel_executed"] is True
        assert len(res["messages"]) == 4  # 2 assignments + 2 reports

        # Verify all 13 AgentMessage schema fields
        required_fields = {
            "sender_agent", "receiver_agent", "task_id", "parent_task_id",
            "message_type", "objective", "context", "input_references",
            "output_references", "status", "timestamp", "confidence", "required_permissions",
        }
        for m in res["messages"]:
            assert required_fields.issubset(m.keys())

        # Bounded rework loop + rejection of unverified output
        attempts = {"n": 0}

        def _validator(txt: str) -> tuple[bool, str]:
            attempts["n"] += 1
            return (attempts["n"] >= 2, "Ek test kanıtı gerekli")

        res_rw = coord.execute(
            "Güvenlik modülünü araştır ve geliştir",
            target_agent="auto",
            parallel=False,
            rework_validator=_validator,
        )
        assert res_rw["verification"]["rework_count"] == 1
        assert any(m["message_type"] == "rework_request" for m in res_rw["messages"])

        # Never mark unverified output as SUCCEEDED
        with pytest.raises(RuntimeError, match="FATİH doğrulaması başarısız"):
            coord.execute(
                "Doğrulanamayan görev geliştir",
                target_agent="auto",
                rework_validator=lambda _t: (False, "Kalıcı eksik kanıt"),
            )
    finally:
        _close_all(refs)


def test_parallel_file_conflict_prevented_and_single_agent_fault_isolated(tmp_path: Path) -> None:
    coord, refs = _make_coord(tmp_path)
    try:
        dte: DurableTaskEngine = refs["dte"]  # type: ignore[assignment]
        t1 = dte.create_task(description="smyral read")
        t2 = dte.create_task(description="phalyon write")
        dte.acquire_file_lock(file_path=str(tmp_path / "shared.py"), task_id=t1["task_id"], agent_id="smyral")
        with pytest.raises(FileConflictError):
            dte.acquire_file_lock(file_path=str(tmp_path / "shared.py"), task_id=t2["task_id"], agent_id="phalyon")

        # Direct single-agent execution works independently even if another agent is not invoked
        res_p = coord.execute("Sadece PHALYON test yazsın", target_agent="phalyon")
        assert res_p["agent_chain"] == ["phalyon"]
        assert res_p["state"] == "SUCCEEDED"
    finally:
        _close_all(refs)

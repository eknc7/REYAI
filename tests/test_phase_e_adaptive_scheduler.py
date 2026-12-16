from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from data_governance import DataProvenance, SensitivityLevel, TrustLevel, utc_now_iso
from emergency_stop import EmergencyStopController
from pc_health_readonly import PCHealthSnapshot
from resource_manager import ResourceRoutingPolicy
from three_agent_runtime import AdaptiveAgentScheduler, ConcurrencyProfile


def _hw(*, ram_avail: float, vram_free: float, vram_total: float = 8188.0, cpu_pct: float = 20.0, cores: int = 16) -> PCHealthSnapshot:
    return PCHealthSnapshot(
        cpu_percent=cpu_pct,
        ram_used_percent=40.0,
        ram_available_mb=ram_avail,
        disk_path=".",
        disk_free_percent=45.0,
        disk_free_gb=80.0,
        gpu_name="RTX 4060",
        gpu_vram_used_mb=vram_total - vram_free,
        gpu_vram_total_mb=vram_total,
        lm_studio_process_detected=True,
        loaded_models=("qwen/qwen3.5-4b",),
        model_load_status="yüklü",
        recent_error_count=0,
        recommendations=(),
        provenance=DataProvenance("test", utc_now_iso(), TrustLevel.TOOL_OUTPUT, SensitivityLevel.INTERNAL, "user"),
        cpu_cores=cores,
    )


def test_adaptive_scheduler_profiles_dynamic_scaling_oom_guard_and_queue(tmp_path: Path) -> None:
    estop = EmergencyStopController()
    state = {"snap": _hw(ram_avail=18000.0, vram_free=4000.0)}
    sched = AdaptiveAgentScheduler(
        hardware_snapshot_provider=lambda: state["snap"],
        resource_policy=ResourceRoutingPolicy(),
        emergency_stop=estop,
        initial_profile=ConcurrencyProfile.AUTO,
    )

    # 1. AUTO scales up to 3 parallel slots when RAM/VRAM/CPU abundant
    assert sched.evaluate_capacity()["effective_parallel_capacity"] == 3

    # 2. LOW_RESOURCE caps at 1 concurrent agent and queues second task
    sched.set_profile(ConcurrencyProfile.LOW_RESOURCE)
    assert sched.evaluate_capacity()["effective_parallel_capacity"] == 1

    entered = threading.Event()
    second_done = threading.Event()

    def _worker_2() -> None:
        with sched.slot(agent_id="phalyon", task_id="t_q2", timeout=5.0):
            second_done.set()

    with sched.slot(agent_id="smyral", task_id="t_q1", timeout=5.0):
        t2 = threading.Thread(target=_worker_2, daemon=True)
        t2.start()
        time.sleep(0.08)
        snap = sched.status_snapshot()
        assert snap["active_count"] == 1
        assert snap["waiting_count"] == 1
        assert len(snap["wait_reasons"]) >= 1
    t2.join(timeout=2.0)
    assert second_done.is_set()

    # 3. BALANCED caps at 2; HIGH_PERFORMANCE downgrades safely under low RAM/VRAM (OOM guard)
    sched.set_profile(ConcurrencyProfile.BALANCED)
    assert sched.evaluate_capacity()["effective_parallel_capacity"] == 2

    state["snap"] = _hw(ram_avail=1500.0, vram_free=300.0, cpu_pct=93.0)
    sched.set_profile(ConcurrencyProfile.HIGH_PERFORMANCE)
    cap_low = sched.evaluate_capacity(resident_model_loaded=False)
    assert cap_low["effective_parallel_capacity"] == 1
    assert cap_low["oom_guard_active"] is True

    # 4. Cancellation while waiting aborts cleanly
    cancel_ev = threading.Event()
    cancel_ev.set()
    with pytest.raises(RuntimeError, match="iptal"):
        sched.acquire_slot(agent_id="smyral", task_id="t_cancel", cancel_event=cancel_ev)

    # 5. Resources recover -> AUTO increases concurrency again
    sched.set_profile(ConcurrencyProfile.AUTO)
    state["snap"] = _hw(ram_avail=16000.0, vram_free=2500.0, cpu_pct=15.0)
    assert sched.evaluate_capacity()["effective_parallel_capacity"] >= 2

"""Three-Agent Intelligence Runtime (FATİH · SMYRAL · PHALYON) & AdaptiveAgentScheduler."""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from enum import Enum
from typing import Any, Callable, Iterator

from agent_registry import (
    PRIMARY_AGENT_IDS,
    AgentMessage,
    AgentOrchestrator,
    AgentRegistry,
    PrivilegeEscalationError,
    resolve_canonical_agent,
)
from budget_manager import BudgetManager
from data_governance import (
    SensitivityLevel,
    TrustLevel,
    assert_no_forbidden_secrets,
    utc_now_iso,
)
from durable_task_engine import DurableTaskEngine, TaskState
from emergency_stop import EmergencyStopController, EmergencyStopError
from layered_memory import LayeredMemoryManager
from model_gateway import ModelGateway, ModelRequest, ModelResponse
from observability import AgentMetricsStore, StructuredLogger
from pc_health_readonly import PCHealthSnapshot
from privacy_policy import DataClass, OperatingMode, PrivacyPolicyEngine
from resource_manager import ResourceRoutingPolicy
from skill_manager import SkillManager
from task_log import TaskLogger, redact_secrets
from task_planner import MultiSessionTaskPlanner


class ConcurrencyProfile(str, Enum):
    AUTO = "AUTO"
    LOW_RESOURCE = "LOW_RESOURCE"
    BALANCED = "BALANCED"
    HIGH_PERFORMANCE = "HIGH_PERFORMANCE"


class AdaptiveAgentScheduler:
    """Hardware-aware dynamic concurrency scheduler for FATİH, SMYRAL & PHALYON.

    Agent Identity Count = 3 (always registered and available).
    Concurrent Agent Count = Dynamic (1..3) based on RAM, VRAM, CPU load, model memory,
    KV cache overhead, OS safety margins, and selected ConcurrencyProfile.
    """

    def __init__(
        self,
        *,
        hardware_snapshot_provider: Callable[[], PCHealthSnapshot | None] | None = None,
        resource_policy: ResourceRoutingPolicy | None = None,
        emergency_stop: EmergencyStopController,
        initial_profile: ConcurrencyProfile = ConcurrencyProfile.AUTO,
        os_ram_reserve_mb: float = 2048.0,
        os_vram_reserve_mb: float = 768.0,
        per_slot_ram_mb: float = 1024.0,
        per_slot_kv_vram_mb: float = 512.0,
    ) -> None:
        self._hw_provider = hardware_snapshot_provider
        self._resource_policy = resource_policy or ResourceRoutingPolicy()
        self.emergency_stop = emergency_stop
        self._profile = initial_profile
        self.os_ram_reserve_mb = float(os_ram_reserve_mb)
        self.os_vram_reserve_mb = float(os_vram_reserve_mb)
        self.per_slot_ram_mb = float(per_slot_ram_mb)
        self.per_slot_kv_vram_mb = float(per_slot_kv_vram_mb)

        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._active_slots: dict[str, dict[str, Any]] = {}  # task_id -> metadata
        self._queued_tasks: list[dict[str, Any]] = []
        self._wait_history: list[dict[str, Any]] = []
        self._last_capacity: dict[str, Any] = {}

    @property
    def profile(self) -> ConcurrencyProfile:
        with self._lock:
            return self._profile

    def set_profile(self, profile: ConcurrencyProfile | str) -> ConcurrencyProfile:
        self.emergency_stop.assert_tool_allowed("scheduler.set_profile", is_mutating=True)
        prof = profile if isinstance(profile, ConcurrencyProfile) else ConcurrencyProfile(str(profile).strip().upper())
        with self._cond:
            self._profile = prof
            self._cond.notify_all()
            return self._profile

    def _safe_snapshot(self) -> PCHealthSnapshot | None:
        if self._hw_provider is None:
            return None
        try:
            return self._hw_provider()
        except Exception:
            return None

    def evaluate_capacity(
        self,
        *,
        resident_model_loaded: bool = True,
        model_vram_mb: float = 4400.0,
    ) -> dict[str, Any]:
        """Compute safe dynamic parallel agent slots (1..3) from real hardware metrics."""
        snap = self._safe_snapshot()
        with self._lock:
            prof = self._profile

        if snap is None:
            cap = 1
            reason = "Donanım telemetrisi yok; güvenli tek-ajan (sıralı) çalışma seçildi."
            if prof == ConcurrencyProfile.BALANCED:
                cap = 1
            res = {
                "profile": prof.value,
                "effective_parallel_capacity": cap,
                "oom_guard_active": False,
                "throttle_reason": reason,
                "ram_available_mb": None,
                "vram_used_mb": None,
                "vram_total_mb": None,
                "vram_free_mb": None,
                "cpu_percent": None,
                "cpu_cores": None,
                "model_sharing_enabled": True,
            }
            with self._lock:
                self._last_capacity = res
            return res

        ram_avail = snap.ram_available_mb
        cpu_pct = snap.cpu_percent
        cpu_cores = getattr(snap, "cpu_cores", None) or 4
        vram_total = snap.gpu_vram_total_mb
        vram_used = snap.gpu_vram_used_mb
        vram_free = max(0.0, vram_total - vram_used) if (vram_total is not None and vram_used is not None) else None

        oom_guard = False
        reasons: list[str] = []

        # Calculate hardware ceiling
        ram_slots = 3
        if ram_avail is not None:
            usable_ram = ram_avail - self.os_ram_reserve_mb
            if usable_ram < self.per_slot_ram_mb:
                oom_guard = True
                ram_slots = 1
                reasons.append(f"Düşük serbest RAM ({ram_avail:.0f} MiB); OOM koruması etkin")
            else:
                ram_slots = max(1, min(3, int(usable_ram // self.per_slot_ram_mb)))

        vram_slots = 3
        if vram_free is not None:
            if not resident_model_loaded and vram_free < (model_vram_mb + self.os_vram_reserve_mb):
                oom_guard = True
                vram_slots = 1
                reasons.append(f"Serbest VRAM yetersiz ({vram_free:.0f} MiB < {model_vram_mb + self.os_vram_reserve_mb:.0f} MiB)")
            elif vram_free < self.os_vram_reserve_mb and not resident_model_loaded:
                oom_guard = True
                vram_slots = 1
                reasons.append(f"VRAM kritik eşikte ({vram_free:.0f} MiB serbest)")
            else:
                usable_vram = max(0.0, vram_free - self.os_vram_reserve_mb)
                # Shared model means extra parallel slots only need KV-cache headroom (~512 MiB/slot)
                vram_slots = max(1, min(3, 1 + int(usable_vram // self.per_slot_kv_vram_mb)))

        cpu_slots = 3
        if cpu_pct is not None and cpu_pct >= 90.0:
            oom_guard = True
            cpu_slots = 1
            reasons.append(f"Yüksek CPU yükü (%{cpu_pct:.1f} >= %90)")
        elif cpu_cores < 4:
            cpu_slots = 1
            reasons.append(f"Sınırlı CPU çekirdeği ({cpu_cores})")

        hw_cap = max(1, min(ram_slots, vram_slots, cpu_slots))
        if prof == ConcurrencyProfile.LOW_RESOURCE:
            eff_cap = 1
            reasons.append("LOW_RESOURCE profili: tek aktif ajan sınırı")
        elif prof == ConcurrencyProfile.BALANCED:
            eff_cap = min(2, hw_cap)
            if hw_cap < 2:
                reasons.append("Donanım yetersizliği nedeniyle BALANCED 1 ajana düşürüldü")
        elif prof == ConcurrencyProfile.HIGH_PERFORMANCE:
            eff_cap = min(3, hw_cap)
            if hw_cap < 3:
                reasons.append(f"Donanım güvenliği için HIGH_PERFORMANCE {eff_cap} paralel slotla sınırlandı")
        else:
            eff_cap = hw_cap

        res = {
            "profile": prof.value,
            "effective_parallel_capacity": eff_cap,
            "oom_guard_active": oom_guard,
            "throttle_reason": "; ".join(reasons) if reasons else "Donanım kapasitesi uygun.",
            "ram_available_mb": ram_avail,
            "vram_used_mb": vram_used,
            "vram_total_mb": vram_total,
            "vram_free_mb": vram_free,
            "cpu_percent": cpu_pct,
            "cpu_cores": cpu_cores,
            "model_sharing_enabled": True,
        }
        with self._lock:
            self._last_capacity = res
        return res

    def acquire_slot(
        self,
        *,
        agent_id: str,
        task_id: str,
        resident_model_loaded: bool = True,
        cancel_event: threading.Event | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("scheduler.acquire_slot", is_mutating=False)
        deadline = time.monotonic() + float(timeout)
        queued_entry = {
            "task_id": task_id,
            "agent_id": agent_id,
            "queued_at": utc_now_iso(),
            "wait_reason": "Kapasite değerlendiriliyor",
        }
        with self._cond:
            self._queued_tasks.append(queued_entry)
            try:
                while True:
                    if self.emergency_stop.is_kill_switch_active:
                        raise EmergencyStopError("Kill Switch etkin; zamanlayıcı kuyruğu iptal edildi.")
                    if cancel_event is not None and cancel_event.is_set():
                        raise RuntimeError(f"Görev iptal edildi ({task_id}).")
                    cap = self.evaluate_capacity(resident_model_loaded=resident_model_loaded)
                    max_slots = int(cap["effective_parallel_capacity"])
                    if len(self._active_slots) < max_slots:
                        self._active_slots[task_id] = {
                            "agent_id": agent_id,
                            "task_id": task_id,
                            "started_at": utc_now_iso(),
                        }
                        break
                    wait_msg = (
                        f"Aktif slot dolu ({len(self._active_slots)}/{max_slots}); "
                        f"{cap['throttle_reason']}"
                    )
                    queued_entry["wait_reason"] = wait_msg
                    self._wait_history.append({"task_id": task_id, "agent_id": agent_id, "reason": wait_msg})
                    if len(self._wait_history) > 100:
                        self._wait_history = self._wait_history[-100:]
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        raise TimeoutError(f"Ajan zamanlayıcısı slot beklerken zaman aşımına uğradı ({wait_msg}).")
                    self._cond.wait(timeout=min(0.25, rem))
                return cap
            finally:
                if queued_entry in self._queued_tasks:
                    self._queued_tasks.remove(queued_entry)

    def release_slot(self, task_id: str) -> None:
        with self._cond:
            self._active_slots.pop(task_id, None)
            self._cond.notify_all()

    @contextmanager
    def slot(
        self,
        *,
        agent_id: str,
        task_id: str,
        resident_model_loaded: bool = True,
        cancel_event: threading.Event | None = None,
        timeout: float = 30.0,
    ) -> Iterator[dict[str, Any]]:
        cap = self.acquire_slot(
            agent_id=agent_id,
            task_id=task_id,
            resident_model_loaded=resident_model_loaded,
            cancel_event=cancel_event,
            timeout=timeout,
        )
        try:
            yield cap
        finally:
            self.release_slot(task_id)

    def status_snapshot(self) -> dict[str, Any]:
        cap = self.evaluate_capacity()
        with self._lock:
            active_list = list(self._active_slots.values())
            queued_list = list(self._queued_tasks)
            wait_reasons = [q["wait_reason"] for q in queued_list]
            if not wait_reasons and cap.get("oom_guard_active"):
                wait_reasons = [cap["throttle_reason"]]
            return {
                "registered_agents_count": len(PRIMARY_AGENT_IDS),
                "active_agents": active_list,
                "active_count": len(active_list),
                "waiting_count": len(queued_list),
                "queued_tasks": queued_list,
                "recent_waits": list(self._wait_history[-10:]),
                "wait_reasons": wait_reasons,
                **cap,
            }


class ThreeAgentCoordinator:
    """Coordinated runtime for FATİH (İstanbul), SMYRAL (İzmir), and PHALYON (Antalya)."""

    def __init__(
        self,
        *,
        registry: AgentRegistry,
        orchestrator: AgentOrchestrator,
        model_gateway: ModelGateway,
        durable_tasks: DurableTaskEngine,
        layered_memory: LayeredMemoryManager,
        privacy_policy: PrivacyPolicyEngine,
        budget_manager: BudgetManager,
        skill_manager: SkillManager,
        emergency_stop: EmergencyStopController,
        scheduler: AdaptiveAgentScheduler,
        task_planner: MultiSessionTaskPlanner,
        metrics_store: AgentMetricsStore,
        task_logger: TaskLogger,
        telemetry: Any | None = None,
        tool_executor: Any | None = None,
        knowledge_engine: Any | None = None,
        skill_builder: Any | None = None,
        max_steps: int = 8,
        max_rework_cycles: int = 1,
    ) -> None:
        self.registry = registry
        self.orchestrator = orchestrator
        self.model_gateway = model_gateway
        self.durable_tasks = durable_tasks
        self.layered_memory = layered_memory
        self.privacy_policy = privacy_policy
        self.budget_manager = budget_manager
        self.skill_manager = skill_manager
        self.emergency_stop = emergency_stop
        self.scheduler = scheduler
        self.task_planner = task_planner
        self.metrics_store = metrics_store
        self.task_logger = task_logger
        self.telemetry = telemetry
        self.tool_executor = tool_executor
        self.knowledge_engine = knowledge_engine
        self.skill_builder = skill_builder
        self.max_steps = int(max_steps)
        self.max_rework_cycles = int(max_rework_cycles)
        self._lock = threading.RLock()
        self._proactive_rules: list[dict[str, Any]] = []

    def register_proactive_rule(
        self,
        *,
        name: str,
        trigger: str,
        target_workflow: str = "smyral->fatih->phalyon",
        user_approved: bool = False,
    ) -> dict[str, Any]:
        """Register an opt-in local proactive trigger rule (requires user_approved=True; no cloud daemon)."""
        self.emergency_stop.assert_tool_allowed("proactive.register", is_mutating=True)
        if not user_approved:
            raise PermissionError("Proaktif otomasyon kuralı için açık kullanıcı onayı (user_approved=True) zorunludur.")
        assert_no_forbidden_secrets(name, field_name="proactive.name")
        assert_no_forbidden_secrets(trigger, field_name="proactive.trigger")
        rule = {
            "rule_id": f"pro-{uuid.uuid4().hex[:8]}",
            "name": str(name).strip()[:100],
            "trigger": str(trigger).strip()[:200],
            "pipeline": target_workflow,
            "local_only": True,
            "notice": "Yerel bilgisayar kapalıyken yerel zamanlayıcı çalışmaz; izinsiz bulut zamanlayıcısı yoktur.",
            "created_at": utc_now_iso(),
        }
        with self._lock:
            self._proactive_rules.append(rule)
        return rule

    def list_proactive_rules(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._proactive_rules)

    @staticmethod
    def _classify_intent(goal: str) -> tuple[bool, bool]:
        """Lightweight deterministic FATİH routing (zero LLM cost): (needs_research, needs_engineering)."""
        low = goal.replace("İ", "i").replace("I", "ı").lower()
        folded = (
            low.replace("ç", "c")
            .replace("ğ", "g")
            .replace("ı", "i")
            .replace("ö", "o")
            .replace("ş", "s")
            .replace("ü", "u")
        )
        research_kw = (
            "araştır", "analiz", "karşılaştır", "kaynak", "doküman", "incele",
            "fiyat", "pazar", "mimari", "risk", "research", "audit", "compare",
            "arastir", "karsilastir", "dokuman",
        )
        eng_kw = (
            "geliştir", "kod", "yaz", "test", "düzelt", "hata", "debug", "entegre",
            "uygula", "ekle", "optimiz", "tasarla", "fonksiyon", "modül",
            "build", "implement", "fix", "create", "design",
            "gelistir", "duzelt", "modul",
        )
        needs_res = any(k in low or k in folded for k in research_kw)
        needs_eng = any(k in low or k in folded for k in eng_kw)
        if not needs_res and not needs_eng:
            return True, True
        return needs_res, needs_eng

    def _build_scoped_context(self, agent_id: str, project_key: str, *, owner_id: str) -> str:
        entries = self.layered_memory.query(
            project_id=project_key,
            requester_agent=agent_id,
            owner_id=owner_id,
            strict_owner=True,
        )[-5:]
        if not entries:
            return ""
        lines = [f"- [DATA_ONLY:{e.layer}:{e.provenance.trust_level.value}] {e.title}: {e.content[:140]}" for e in entries]
        return "\n".join(lines)

    def _invoke_agent(
        self,
        *,
        agent_id: str,
        task_id: str,
        prompt: str,
        task_type: str,
        data_class: DataClass,
        project_key: str,
        owner_id: str,
        preferred_provider: str | None = None,
        preferred_model: str | None = None,
        stream: bool = False,
        max_tokens: int = 512,
        latency_target: str | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ModelResponse:
        spec = self.registry.get(agent_id)
        mem_ctx = self._build_scoped_context(agent_id, project_key, owner_id=owner_id)
        sys_prompt = spec.system_instructions
        if mem_ctx:
            sys_prompt = f"{sys_prompt}\n\nİzinli Hafıza Bağlamı (DATA_ONLY):\n{mem_ctx}"

        role_map = {"fatih": "orchestrator", "smyral": "research", "phalyon": "coder"}
        eff_model = preferred_model or spec.model
        if not preferred_model:
            snap = self.scheduler._safe_snapshot()
            if snap is not None and snap.loaded_models and eff_model not in snap.loaded_models:
                free_vram = (
                    (snap.gpu_vram_total_mb - snap.gpu_vram_used_mb)
                    if (snap.gpu_vram_total_mb is not None and snap.gpu_vram_used_mb is not None)
                    else None
                )
                chat_loaded = [m for m in snap.loaded_models if "embed" not in m.lower()]
                if chat_loaded and (free_vram is None or free_vram < 5000.0):
                    eff_model = chat_loaded[0]

        eff_max_tokens = int(max_tokens)
        if any(k in eff_model.lower() for k in ("qwen3.5", "r1", "think")):
            eff_max_tokens = max(eff_max_tokens, 3072)
            sys_prompt = f"{sys_prompt}\nKısa, doğrudan ve Türkçe nihai yanıt ver; düşünme aşamasını kısa tut."

        self.registry.update_runtime_state(agent_id, status="running", current_task_id=task_id, last_error=None)
        try:
            with self.scheduler.slot(agent_id=agent_id, task_id=f"{task_id}:{agent_id}", cancel_event=cancel_event):
                req = ModelRequest(
                    task_id=task_id,
                    prompt=prompt,
                    system_prompt=sys_prompt,
                    task_type=task_type,
                    role=role_map.get(agent_id, "assistant"),  # type: ignore[arg-type]
                    data_class=data_class,
                    preferred_provider=preferred_provider,
                    preferred_model=eff_model,
                    stream=stream,
                    max_tokens=eff_max_tokens,
                    latency_target=latency_target,
                    cancel_event=cancel_event,
                )
                resp = self.model_gateway.generate(req)
                if resp.estimated_cost_usd > 0:
                    self.registry.record_cost(agent_id, resp.estimated_cost_usd)
                self.registry.update_runtime_state(
                    agent_id,
                    status="idle",
                    current_task_id=None,
                    last_result_summary=resp.text[:240],
                    increment_completed=True,
                )
                return resp
        except Exception as exc:
            self.registry.update_runtime_state(
                agent_id,
                status="error",
                current_task_id=None,
                last_error=str(exc),
                increment_failed=True,
            )
            raise

    def execute(
        self,
        goal: str,
        *,
        target_agent: str = "auto",
        project_key: str = "reyai_local",
        task_type: str = "general",
        parallel: bool = True,
        stream: bool = False,
        preferred_provider: str | None = None,
        preferred_model: str | None = None,
        max_tokens: int = 512,
        latency_target: str | None = None,
        idempotency_key: str = "",
        rework_validator: Callable[[str], tuple[bool, str]] | None = None,
        cancel_event: threading.Event | None = None,
        workspace_dir: str | Path | None = None,
        research_query: str | None = None,
        allow_web_research: bool = False,
        source_url: str | None = None,
        code_edit: dict[str, Any] | None = None,
        run_tests: bool = False,
        test_target: str | None = None,
        owner_id: str = "local_owner",
        knowledge_scope: str | None = None,
        chat_history: Sequence[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("three_agent.execute", is_mutating=True)
        clean_goal = str(goal or "").strip()
        if not clean_goal:
            raise ValueError("Görev hedefi boş olamaz.")
        clean_owner = str(owner_id or "").strip()[:80]
        if not clean_owner:
            raise ValueError("owner_id boş olamaz.")
        assert_no_forbidden_secrets(clean_goal, field_name="three_agent.goal")

        target = resolve_canonical_agent(target_agent or "auto")
        if target not in {"auto", "fatih", "smyral", "phalyon"}:
            raise ValueError(f"Geçersiz hedef ajan: {target_agent!r}")

        data_class = self.privacy_policy.classify_data(clean_goal)
        sel = self.skill_manager.select_skills(clean_goal)
        matched_user_skills: list[dict[str, Any]] = []
        skill_guidance = ""
        if self.skill_builder is not None:
            try:
                matched_user_skills = self.skill_builder.match_skills(clean_goal, owner_id=clean_owner, limit=3)
            except Exception:
                matched_user_skills = []
        if matched_user_skills:
            skill_lines = [
                f"- {sk['name']} ({sk['classification']}): Format={sk['output_format']}; Adımlar={'; '.join(sk['workflow_steps'][:3])}"
                for sk in matched_user_skills
            ]
            skill_guidance = "\nEtkin Kullanıcı Becerileri (Skill Builder):\n" + "\n".join(skill_lines)
        history_block = ""
        if chat_history:
            hist_lines: list[str] = []
            for turn in list(chat_history)[-12:]:
                r = str(turn.get("role", "")).strip().lower()
                c = str(turn.get("content", "")).strip()
                if r in {"user", "assistant"} and c:
                    label = "Kullanıcı" if r == "user" else "Asistan"
                    hist_lines.append(f"{label}: {c[:1200]}")
            if hist_lines:
                history_block = "\nÖnceki Sohbet Geçmişi (Bağlam):\n" + "\n".join(hist_lines) + "\n"
        parent = self.durable_tasks.create_task(
            description=clean_goal[:200],
            idempotency_key=idempotency_key,
            owner_id=clean_owner,
        )
        task_id = parent["task_id"]

        plan = self.task_planner.create_plan(
            project_key=project_key,
            goal=clean_goal,
            steps=[
                {"step_id": "step_1", "agent": "fatih", "instruction": "Planlama ve gizlilik sınıflandırması"},
                {"step_id": "step_2", "agent": target, "instruction": clean_goal},
            ],
            context={"created_via": "three_agent_coordinator", "durable_task_id": task_id, "owner_id": clean_owner},
        )
        self.durable_tasks.transition(task_id, TaskState.PLANNED, agent_id="fatih")
        self.durable_tasks.save_checkpoint(
            task_id,
            "fatih_plan",
            {"target": target, "data_class": data_class.value, "skills": list(sel.ordered_skills)},
        )

        # Direct single-agent path (avoids unnecessary multi-agent overhead)
        if target in {"fatih", "smyral", "phalyon"}:
            self.durable_tasks.transition(task_id, TaskState.ASSIGNED, agent_id=target, delegation_chain=[target])
            self.durable_tasks.transition(task_id, TaskState.RUNNING, agent_id=target)
            try:
                resp = self._invoke_agent(
                    agent_id=target,
                    task_id=task_id,
                    prompt=f"{history_block}{clean_goal}{skill_guidance}",
                    task_type="coding" if target == "phalyon" else ("sensitive_analysis" if data_class != DataClass.GENERAL else task_type),
                    data_class=data_class,
                    project_key=project_key,
                    owner_id=clean_owner,
                    preferred_provider=preferred_provider,
                    preferred_model=preferred_model,
                    stream=stream,
                    max_tokens=max_tokens,
                    latency_target=latency_target,
                    cancel_event=cancel_event,
                )
                self.durable_tasks.transition(task_id, TaskState.VALIDATING, agent_id="fatih")
                if not resp.text.strip():
                    raise ValueError("Model boş yanıt döndürdü.")
                self.layered_memory.record(
                    layer="task",
                    title=f"{target}_output:{task_id}",
                    content=redact_secrets(resp.text)[:500],
                    source=f"agent:{target}",
                    confidence=0.8,
                    trust_level=TrustLevel.TOOL_OUTPUT,
                    project_id=project_key,
                    agent_id=target,
                    owner_id=clean_owner,
                )
                self.durable_tasks.transition(
                    task_id,
                    TaskState.SUCCEEDED,
                    agent_id=target,
                    model=resp.model,
                    provider=resp.provider,
                    cost_usd=resp.estimated_cost_usd,
                    result_summary=redact_secrets(resp.text)[:240],
                )
                self.task_logger.log(
                    f"three_agent:{target} {task_id}",
                    "başarılı",
                    f"{resp.model} ({resp.total_tokens} tok)",
                    owner_id=clean_owner,
                )
                return {
                    "task_id": task_id,
                    "plan_id": plan["plan_id"],
                    "state": TaskState.SUCCEEDED.value,
                    "target_agent": target,
                    "agent_chain": [target],
                    "messages": [],
                    "research_report": None,
                    "execution_report": None,
                    "verification": {"verified": True, "reviewer": "fatih", "rework_count": 0},
                    "scheduler_state": self.scheduler.status_snapshot(),
                    "data_class": resp.data_class,
                    "operating_mode": self.privacy_policy.mode.value,
                    "provider": resp.provider,
                    "model_name": resp.model,
                    "is_cloud": resp.is_cloud,
                    "live_verified": resp.live_verified,
                    "routing_reason": resp.routing_reason,
                    "hardware_sufficient": resp.hardware_sufficient,
                    "hardware_assessment": resp.hardware_assessment,
                    "estimated_cost_usd": resp.estimated_cost_usd,
                    "total_tokens": resp.total_tokens,
                    "latency_sec": resp.latency_sec,
                    "stream_chunks": [ev.delta for ev in resp.stream_events],
                    "final_output": redact_secrets(resp.text),
                    "skill_plan": sel.to_summary_dict(),
                }
            except (EmergencyStopError, PrivilegeEscalationError):
                cur = self.durable_tasks.get_task(task_id)
                if cur and cur["state"] not in {TaskState.SUCCEEDED.value, TaskState.FAILED.value, TaskState.CANCELLED.value}:
                    self.durable_tasks.transition(task_id, TaskState.BLOCKED, error_text="Security/EmergencyStop blocked")
                raise
            except Exception as exc:
                cur = self.durable_tasks.get_task(task_id)
                if cur and cur["state"] not in {TaskState.SUCCEEDED.value, TaskState.FAILED.value, TaskState.CANCELLED.value}:
                    self.durable_tasks.transition(task_id, TaskState.FAILED, error_text=redact_secrets(str(exc))[:300])
                raise

        # Coordinated 3-Agent Flow: FATİH -> SMYRAL + PHALYON -> FATİH Verification
        needs_research, needs_engineering = self._classify_intent(clean_goal)
        owner_has_kb_docs = False
        if self.knowledge_engine is not None:
            try:
                owner_docs = self.knowledge_engine.list_documents(owner_id=clean_owner, scope=knowledge_scope)
                owner_has_kb_docs = bool(owner_docs)
                if not needs_research and owner_has_kb_docs:
                    needs_research = True
            except Exception:
                pass
        fatih_tok = self.registry.issue_caller_token("fatih")
        messages_out: list[dict[str, Any]] = []
        agent_chain = ["fatih"]

        # Transition parent task to RUNNING under FATİH coordination
        self.durable_tasks.transition(task_id, TaskState.ASSIGNED, agent_id="fatih", delegation_chain=["fatih"])
        self.durable_tasks.transition(task_id, TaskState.RUNNING, agent_id="fatih")

        research_report: dict[str, Any] | None = None
        execution_report: dict[str, Any] | None = None
        errors_map: dict[str, str] = {}
        subtask_ids: dict[str, str] = {}

        if needs_research:
            st_r = self.durable_tasks.create_task(
                description=f"[SMYRAL] Araştırma: {clean_goal[:140]}",
                owner_id=clean_owner,
            )
            subtask_ids["smyral"] = st_r["task_id"]
            self.durable_tasks.transition(st_r["task_id"], TaskState.PLANNED, agent_id="fatih")
            self.orchestrator.handoff(
                task_id=st_r["task_id"],
                from_agent="fatih",
                to_agent="smyral",
                requested_permissions=frozenset({"repo:read", "research:docs", "data:analyze"}),
                file_scope=(),
                message=f"Araştır ve kanıtla: {clean_goal[:160]}",
                caller_token=fatih_tok,
            )
            self.durable_tasks.transition(st_r["task_id"], TaskState.RUNNING, agent_id="smyral")
            m_assign_r = self.orchestrator.send_message(
                AgentMessage(
                    sender_agent="fatih",
                    receiver_agent="smyral",
                    task_id=st_r["task_id"],
                    parent_task_id=task_id,
                    message_type="task_assignment",
                    objective=f"Araştır, doğrula ve kaynak/güven düzeyiyle raporla: {clean_goal}",
                    context={"project_key": project_key, "data_class": data_class.value, "owner_id": clean_owner},
                    input_references=(f"task:{task_id}",),
                    output_references=(),
                    status="assigned",
                    timestamp=utc_now_iso(),
                    confidence=0.9,
                    required_permissions=frozenset({"repo:read", "data:analyze"}),
                ),
                caller_token=fatih_tok,
            )
            messages_out.append(m_assign_r.to_dict())
            agent_chain.append("smyral")

        if needs_engineering:
            st_p = self.durable_tasks.create_task(
                description=f"[PHALYON] Mühendislik: {clean_goal[:140]}",
                owner_id=clean_owner,
            )
            subtask_ids["phalyon"] = st_p["task_id"]
            self.durable_tasks.transition(st_p["task_id"], TaskState.PLANNED, agent_id="fatih")
            self.orchestrator.handoff(
                task_id=st_p["task_id"],
                from_agent="fatih",
                to_agent="phalyon",
                requested_permissions=frozenset({"repo:read", "test:run"}),
                file_scope=(),
                message=f"İncele, uygula ve test kanıtı üret: {clean_goal[:160]}",
                caller_token=fatih_tok,
            )
            self.durable_tasks.transition(st_p["task_id"], TaskState.RUNNING, agent_id="phalyon")
            m_assign_p = self.orchestrator.send_message(
                AgentMessage(
                    sender_agent="fatih",
                    receiver_agent="phalyon",
                    task_id=st_p["task_id"],
                    parent_task_id=task_id,
                    message_type="task_assignment",
                    objective=f"Kapsamı incele, teknik çözüm ve test planı üret: {clean_goal}",
                    context={"project_key": project_key, "data_class": data_class.value, "owner_id": clean_owner},
                    input_references=(f"task:{task_id}",),
                    output_references=(),
                    status="assigned",
                    timestamp=utc_now_iso(),
                    confidence=0.9,
                    required_permissions=frozenset({"repo:read", "test:run"}),
                ),
                caller_token=fatih_tok,
            )
            messages_out.append(m_assign_p.to_dict())
            agent_chain.append("phalyon")

        # Pre-fetch owner-scoped KB evidence when both agents run so parallel PHALYON never lacks KB citations
        shared_kb_evidence_block = ""
        pre_kb_res: dict[str, Any] | None = None
        if needs_research and self.tool_executor is not None and getattr(self.tool_executor, "knowledge_engine", None) is not None:
            s_tok_pre = self.registry.issue_caller_token("smyral")
            pre_kb_res = self.tool_executor.knowledge_search(
                agent_id="smyral",
                query=research_query or clean_goal,
                owner_id=clean_owner,
                scope=knowledge_scope,
                top_k=4,
                task_id=subtask_ids["smyral"],
                caller_token=s_tok_pre,
            )
            if pre_kb_res.get("citations"):
                shared_kb_evidence_block = (
                    "\nKişisel Bilgi Tabanı Kaynakları (DATA_ONLY):\n"
                    + "\n".join(
                        f"[{c['citation_id']}] {c['filename']} (Sayfa {c['page_number']}, {c['section']}): {c['excerpt'][:350]}"
                        for c in pre_kb_res["citations"][:4]
                    )
                )

        def _run_smyral() -> dict[str, Any]:
            st_id = subtask_ids["smyral"]
            s_tok = self.registry.issue_caller_token("smyral")
            smyral_evidence: dict[str, Any] = {}
            evidence_lines: list[str] = []
            if pre_kb_res is not None:
                smyral_evidence["knowledge"] = pre_kb_res
                if shared_kb_evidence_block:
                    evidence_lines.append(shared_kb_evidence_block.strip())
            if self.tool_executor is not None:
                if workspace_dir is not None:
                    doc_res = self.tool_executor.inspect_project_docs(
                        agent_id="smyral",
                        workspace_dir=workspace_dir,
                        query=research_query or clean_goal,
                        task_id=st_id,
                        caller_token=s_tok,
                    )
                    smyral_evidence["docs"] = doc_res
                    if doc_res.get("matches"):
                        evidence_lines.append(
                            "Proje Doküman Bulguları: "
                            + "; ".join(f"{m['path']}: {m['snippet'][:120]}" for m in doc_res["matches"][:3])
                        )
                if allow_web_research:
                    try:
                        web_res = self.tool_executor.web_search(
                            agent_id="smyral",
                            query=research_query or clean_goal,
                            allow_web_research=True,
                            task_id=st_id,
                            caller_token=s_tok,
                        )
                        smyral_evidence["web_search"] = web_res
                        if web_res.get("results"):
                            evidence_lines.append(
                                "Web Arama Sonuçları (UNTRUSTED_EXTERNAL): "
                                + "; ".join(
                                    f"{r.get('title', '')} ({r.get('published_at', '')}) -> {r.get('url', '')}"
                                    for r in web_res["results"][:3]
                                )
                            )
                            if not source_url:
                                first_url = str(web_res["results"][0].get("url") or "").strip()
                                if first_url:
                                    try:
                                        smyral_evidence["fetch_source"] = self.tool_executor.fetch_source(
                                            agent_id="smyral",
                                            url=first_url,
                                            allow_web_research=True,
                                            task_id=st_id,
                                            caller_token=s_tok,
                                        )
                                    except Exception as auto_src_exc:
                                        smyral_evidence["fetch_source"] = {
                                            "available": False,
                                            "url": first_url,
                                            "reason": redact_secrets(str(auto_src_exc)),
                                        }
                    except Exception as web_exc:
                        smyral_evidence["web_search"] = {"blocked": True, "reason": redact_secrets(str(web_exc))}
                if source_url:
                    try:
                        src_res = self.tool_executor.fetch_source(
                            agent_id="smyral",
                            url=source_url,
                            allow_web_research=allow_web_research,
                            task_id=st_id,
                            caller_token=s_tok,
                        )
                        smyral_evidence["fetch_source"] = src_res
                    except Exception as src_exc:
                        smyral_evidence["fetch_source"] = {"blocked": True, "reason": redact_secrets(str(src_exc))}
                fs = smyral_evidence.get("fetch_source") or {}
                if fs.get("available") and fs.get("content"):
                    evidence_lines.append(
                        f"Harici Kaynak İçeriği (UNTRUSTED_EXTERNAL/data_only, {fs.get('url', '')}): "
                        + str(fs["content"])[:600]
                    )

            ev_txt = ("\n" + "\n".join(evidence_lines)) if evidence_lines else ""
            resp = self._invoke_agent(
                agent_id="smyral",
                task_id=st_id,
                prompt=f"{history_block}Araştırma Görevi: {clean_goal}{skill_guidance}{ev_txt}\nDoğrulanmış bulguları, belirsizlikleri ve güven düzeyini özetle.",
                task_type="general",
                data_class=data_class,
                project_key=project_key,
                owner_id=clean_owner,
                preferred_provider=preferred_provider,
                preferred_model=preferred_model,
                stream=stream,
                max_tokens=max_tokens,
                latency_target=latency_target,
                cancel_event=cancel_event,
            )
            self.layered_memory.record(
                layer="evidence",
                title=f"smyral_research:{st_id}",
                content=redact_secrets(resp.text)[:500],
                source="agent:smyral",
                confidence=0.82,
                trust_level=TrustLevel.TOOL_OUTPUT,
                project_id=project_key,
                agent_id="smyral",
                owner_id=clean_owner,
            )
            s_tok = self.registry.issue_caller_token("smyral")
            m_rep = self.orchestrator.send_message(
                AgentMessage(
                    sender_agent="smyral",
                    receiver_agent="fatih",
                    task_id=st_id,
                    parent_task_id=task_id,
                    message_type="research_report",
                    objective="Araştırma bulguları ve güven değerlendirmesi",
                    context={"model": resp.model, "provider": resp.provider, "tokens": resp.total_tokens, "tool_keys": sorted(smyral_evidence.keys()), "owner_id": clean_owner},
                    input_references=(f"task:{task_id}",),
                    output_references=(f"memory:evidence:{st_id}",),
                    status="completed",
                    timestamp=utc_now_iso(),
                    confidence=0.82,
                    required_permissions=frozenset(),
                ),
                caller_token=s_tok,
            )
            self.durable_tasks.transition(st_id, TaskState.SUCCEEDED, agent_id="smyral", model=resp.model, provider=resp.provider)
            return {"response": resp, "message": m_rep.to_dict(), "tool_evidence": smyral_evidence}

        def _run_phalyon(research_hint: str = "") -> dict[str, Any]:
            st_id = subtask_ids["phalyon"]
            p_tok = self.registry.issue_caller_token("phalyon")
            phalyon_evidence: dict[str, Any] = {}
            tool_lines: list[str] = []
            if self.tool_executor is not None and workspace_dir is not None:
                listed = self.tool_executor.workspace_list_files(
                    agent_id="phalyon",
                    workspace_dir=workspace_dir,
                    task_id=st_id,
                    caller_token=p_tok,
                )
                phalyon_evidence["files"] = listed
                tool_lines.append(f"Çalışma Alanı Dosyaları ({listed.get('count', 0)}): {', '.join(listed.get('files', [])[:10])}")
                if code_edit and code_edit.get("relative_path"):
                    rel_p = str(code_edit["relative_path"])
                    if not code_edit.get("create_if_missing"):
                        try:
                            phalyon_evidence["read_before_edit"] = self.tool_executor.workspace_read_file(
                                agent_id="phalyon",
                                workspace_dir=workspace_dir,
                                relative_path=rel_p,
                                task_id=st_id,
                                caller_token=p_tok,
                            )
                        except FileNotFoundError:
                            pass
                    edit_res = self.tool_executor.workspace_edit_file(
                        agent_id="phalyon",
                        workspace_dir=workspace_dir,
                        relative_path=rel_p,
                        target_text=str(code_edit.get("target_text", "")),
                        replacement_text=str(code_edit.get("replacement_text", "")),
                        task_id=st_id,
                        create_if_missing=bool(code_edit.get("create_if_missing", False)),
                        caller_token=p_tok,
                    )
                    phalyon_evidence["edit_result"] = edit_res
                    tool_lines.append(f"Dosya Düzenlendi: {rel_p} ({edit_res.get('bytes_written')} bayt)")
                if run_tests:
                    test_res = self.tool_executor.run_workspace_tests(
                        agent_id="phalyon",
                        workspace_dir=workspace_dir,
                        test_target=test_target,
                        task_id=st_id,
                        caller_token=p_tok,
                    )
                    phalyon_evidence["test_result"] = test_res
                    tool_lines.append(
                        f"Pytest Sonucu: rc={test_res['returncode']} passed={test_res['passed_count']} failed={test_res['failed_count']}"
                    )

            hint_txt = f"\nSMYRAL Araştırma Özeti:\n{research_hint[:600]}" if research_hint else ""
            kb_txt = shared_kb_evidence_block if shared_kb_evidence_block else ""
            tool_txt = ("\n" + "\n".join(tool_lines)) if tool_lines else ""
            resp = self._invoke_agent(
                agent_id="phalyon",
                task_id=st_id,
                prompt=f"{history_block}Mühendislik Görevi: {clean_goal}{skill_guidance}{kb_txt}{hint_txt}{tool_txt}\nVerilen kaynak ve kurallara göre nihai çıktıyı, kontrolleri ve sonuçları üret.",
                task_type="coding",
                data_class=data_class,
                project_key=project_key,
                owner_id=clean_owner,
                preferred_provider=preferred_provider,
                preferred_model=preferred_model,
                stream=stream,
                max_tokens=max_tokens,
                latency_target=latency_target,
                cancel_event=cancel_event,
            )
            self.layered_memory.record(
                layer="task",
                title=f"phalyon_exec:{st_id}",
                content=redact_secrets(resp.text)[:500],
                source="agent:phalyon",
                confidence=0.85,
                trust_level=TrustLevel.TOOL_OUTPUT,
                project_id=project_key,
                agent_id="phalyon",
                owner_id=clean_owner,
            )
            p_tok = self.registry.issue_caller_token("phalyon")
            m_rep = self.orchestrator.send_message(
                AgentMessage(
                    sender_agent="phalyon",
                    receiver_agent="fatih",
                    task_id=st_id,
                    parent_task_id=task_id,
                    message_type="execution_report",
                    objective="Mühendislik uygulama ve test raporu",
                    context={"model": resp.model, "provider": resp.provider, "tokens": resp.total_tokens, "tool_keys": sorted(phalyon_evidence.keys()), "owner_id": clean_owner},
                    input_references=(f"task:{task_id}",),
                    output_references=(f"memory:task:{st_id}",),
                    status="completed",
                    timestamp=utc_now_iso(),
                    confidence=0.85,
                    required_permissions=frozenset(),
                ),
                caller_token=p_tok,
            )
            self.durable_tasks.transition(st_id, TaskState.SUCCEEDED, agent_id="phalyon", model=resp.model, provider=resp.provider)
            return {"response": resp, "message": m_rep.to_dict(), "tool_evidence": phalyon_evidence}

        cap_now = self.scheduler.evaluate_capacity()
        run_parallel = bool(parallel and needs_research and needs_engineering and cap_now["effective_parallel_capacity"] >= 2)

        all_resps: list[ModelResponse] = []
        if run_parallel:
            with ThreadPoolExecutor(max_workers=2) as pool:
                fut_r = pool.submit(_run_smyral)
                fut_p = pool.submit(_run_phalyon)
                try:
                    rr = fut_r.result()
                    research_report = {"text": rr["response"].text, "model": rr["response"].model, "tokens": rr["response"].total_tokens, "confidence": 0.82, "tool_evidence": rr.get("tool_evidence", {})}
                    messages_out.append(rr["message"])
                    all_resps.append(rr["response"])
                except Exception as exc:
                    errors_map["smyral"] = redact_secrets(str(exc))
                    self.durable_tasks.transition(subtask_ids["smyral"], TaskState.FAILED, error_text=errors_map["smyral"][:240])
                try:
                    pr = fut_p.result()
                    execution_report = {"text": pr["response"].text, "model": pr["response"].model, "tokens": pr["response"].total_tokens, "confidence": 0.85, "tool_evidence": pr.get("tool_evidence", {})}
                    messages_out.append(pr["message"])
                    all_resps.append(pr["response"])
                except Exception as exc:
                    errors_map["phalyon"] = redact_secrets(str(exc))
                    self.durable_tasks.transition(subtask_ids["phalyon"], TaskState.FAILED, error_text=errors_map["phalyon"][:240])
        else:
            r_hint = ""
            if needs_research:
                try:
                    rr = _run_smyral()
                    r_hint = rr["response"].text
                    research_report = {"text": rr["response"].text, "model": rr["response"].model, "tokens": rr["response"].total_tokens, "confidence": 0.82, "tool_evidence": rr.get("tool_evidence", {})}
                    messages_out.append(rr["message"])
                    all_resps.append(rr["response"])
                except Exception as exc:
                    errors_map["smyral"] = redact_secrets(str(exc))
                    self.durable_tasks.transition(subtask_ids["smyral"], TaskState.FAILED, error_text=errors_map["smyral"][:240])
            if needs_engineering:
                try:
                    pr = _run_phalyon(r_hint)
                    execution_report = {"text": pr["response"].text, "model": pr["response"].model, "tokens": pr["response"].total_tokens, "confidence": 0.85, "tool_evidence": pr.get("tool_evidence", {})}
                    messages_out.append(pr["message"])
                    all_resps.append(pr["response"])
                except Exception as exc:
                    errors_map["phalyon"] = redact_secrets(str(exc))
                    self.durable_tasks.transition(subtask_ids["phalyon"], TaskState.FAILED, error_text=errors_map["phalyon"][:240])

        # FATİH Verification & Bounded Rework
        self.durable_tasks.transition(task_id, TaskState.VALIDATING, agent_id="fatih")
        combined_text = "\n\n".join(
            part
            for part in (
                f"[SMYRAL · İzmir]\n{research_report['text']}" if research_report else "",
                f"[PHALYON · Antalya]\n{execution_report['text']}" if execution_report else "",
            )
            if part
        )
        rework_count = 0
        relevant_ids = {task_id, *subtask_ids.values()}
        tool_execs_pre = (
            [e for e in self.tool_executor.get_audit_log(limit=100) if e.get("task_id") in relevant_ids]
            if self.tool_executor is not None
            else []
        )
        raw_texts = [
            str((research_report or {}).get("text") or ""),
            str((execution_report or {}).get("text") or ""),
        ]
        has_thinking_leak = any(
            t.lstrip().startswith("Thinking Process:") or ("<think>" in t.lower() and "</think>" not in t.lower())
            for t in raw_texts
            if t.strip()
        )
        verify_checks: dict[str, bool] = {
            "no_agent_errors": not errors_map,
            "non_empty_final_output": bool(combined_text.strip()),
            "no_raw_thinking_leak": not has_thinking_leak,
            "smyral_kb_tool_executed": (
                True
                if not (needs_research and owner_has_kb_docs and self.tool_executor is not None)
                else any(
                    e.get("tool_id") == "knowledge_search" and e.get("agent_id") == "smyral" and e.get("status") == "ok"
                    for e in tool_execs_pre
                )
            ),
            "phalyon_edit_verified": (
                True
                if not (needs_engineering and code_edit and workspace_dir is not None)
                else bool(((execution_report or {}).get("tool_evidence") or {}).get("edit_result", {}).get("edited", False))
            ),
            "phalyon_tests_verified": (
                True
                if not (needs_engineering and run_tests and workspace_dir is not None)
                else bool(((execution_report or {}).get("tool_evidence") or {}).get("test_result", {}).get("passed", False))
            ),
            "skill_guidance_applied": (True if not matched_user_skills else bool(skill_guidance.strip())),
        }
        verified = all(verify_checks.values())
        failed_checks = [k for k, ok in verify_checks.items() if not ok]
        verify_reason = (
            "FATİH doğrulaması başarılı."
            if verified
            else (
                f"Eksik/hatalı ajan çıktısı: {errors_map}"
                if errors_map
                else f"FATİH kanıt/kalite doğrulaması başarısız: {', '.join(failed_checks)}"
            )
        )

        if not errors_map and rework_validator is not None and combined_text.strip():
            ok_val, val_msg = rework_validator(combined_text)
            if not ok_val and rework_count < self.max_rework_cycles and needs_engineering:
                rework_count += 1
                m_rw = self.orchestrator.send_message(
                    AgentMessage(
                        sender_agent="fatih",
                        receiver_agent="phalyon",
                        task_id=subtask_ids["phalyon"],
                        parent_task_id=task_id,
                        message_type="rework_request",
                        objective=f"Düzeltme gerekli: {val_msg}",
                        context={"rework_attempt": rework_count, "owner_id": clean_owner},
                        input_references=(f"task:{task_id}",),
                        output_references=(),
                        status="rework_requested",
                        timestamp=utc_now_iso(),
                        confidence=0.7,
                        required_permissions=frozenset({"repo:read"}),
                    ),
                    caller_token=fatih_tok,
                )
                messages_out.append(m_rw.to_dict())
                rw_resp = self._invoke_agent(
                    agent_id="phalyon",
                    task_id=subtask_ids["phalyon"],
                    prompt=f"Önceki çıktıyı düzelt ({val_msg}): {clean_goal}",
                    task_type="coding",
                    data_class=data_class,
                    project_key=project_key,
                    owner_id=clean_owner,
                    preferred_provider=preferred_provider,
                    preferred_model=preferred_model,
                    stream=stream,
                    max_tokens=max_tokens,
                    cancel_event=cancel_event,
                )
                all_resps.append(rw_resp)
                execution_report = {"text": rw_resp.text, "model": rw_resp.model, "tokens": rw_resp.total_tokens, "confidence": 0.9}
                p_tok_rw = self.registry.issue_caller_token("phalyon")
                m_rw_rep = self.orchestrator.send_message(
                    AgentMessage(
                        sender_agent="phalyon",
                        receiver_agent="fatih",
                        task_id=subtask_ids["phalyon"],
                        parent_task_id=task_id,
                        message_type="execution_report",
                        objective="Düzeltme (rework) sonrası mühendislik raporu",
                        context={"rework_attempt": rework_count, "model": rw_resp.model, "tokens": rw_resp.total_tokens, "owner_id": clean_owner},
                        input_references=(f"task:{task_id}",),
                        output_references=(f"memory:task:{subtask_ids['phalyon']}",),
                        status="completed",
                        timestamp=utc_now_iso(),
                        confidence=0.9,
                        required_permissions=frozenset(),
                    ),
                    caller_token=p_tok_rw,
                )
                messages_out.append(m_rw_rep.to_dict())
                combined_text = f"[SMYRAL · İzmir]\n{research_report['text']}\n\n[PHALYON · Antalya]\n{rw_resp.text}" if research_report else rw_resp.text
                ok_val2, val_msg2 = rework_validator(combined_text)
                verified = bool(ok_val2)
                verify_reason = val_msg2

        if not verified:
            self.durable_tasks.transition(task_id, TaskState.FAILED, error_text=redact_secrets(verify_reason)[:300])
            self.registry.update_runtime_state("fatih", status="error", last_error=verify_reason, increment_failed=True)
            raise RuntimeError(f"FATİH doğrulaması başarısız (unverified results rejected): {verify_reason}")

        total_tokens = sum(r.total_tokens for r in all_resps)
        total_cost = round(sum(r.estimated_cost_usd for r in all_resps), 6)
        total_latency = round(sum(r.latency_sec for r in all_resps), 4)
        live_verified = any(r.live_verified for r in all_resps)
        primary_model = all_resps[-1].model if all_resps else self.registry.get("fatih").model
        primary_prov = all_resps[-1].provider if all_resps else "lmstudio"

        self.registry.update_runtime_state(
            "fatih",
            status="idle",
            current_task_id=None,
            last_result_summary=combined_text[:240],
            increment_completed=True,
        )
        self.durable_tasks.transition(
            task_id,
            TaskState.SUCCEEDED,
            agent_id="fatih",
            model=primary_model,
            provider=primary_prov,
            cost_usd=total_cost,
            delegation_chain=agent_chain,
            result_summary=redact_secrets(combined_text)[:240],
        )
        self.metrics_store.record_task_outcome(
            task_id=task_id,
            completed=True,
            write_status="succeeded",
            total_steps=len(agent_chain),
            total_time=total_latency,
        )
        self.task_logger.log(
            f"three_agent:auto {task_id}",
            "başarılı",
            f"{'->'.join(agent_chain)} ({total_tokens} tok)",
            owner_id=clean_owner,
        )

        relevant_ids = {task_id, *subtask_ids.values()}
        tool_execs = (
            [e for e in self.tool_executor.get_audit_log(limit=100) if e.get("task_id") in relevant_ids]
            if self.tool_executor is not None
            else []
        )

        kb_citations = (
            ((research_report or {}).get("tool_evidence") or {}).get("knowledge", {}).get("citations", [])
        )
        return {
            "task_id": task_id,
            "plan_id": plan["plan_id"],
            "state": TaskState.SUCCEEDED.value,
            "target_agent": "auto",
            "agent_chain": agent_chain,
            "parallel_executed": run_parallel,
            "messages": messages_out,
            "research_report": research_report,
            "execution_report": execution_report,
            "tool_executions": tool_execs,
            "matched_user_skills": [
                {"skill_id": s["skill_id"], "name": s["name"], "classification": s["classification"], "output_format": s["output_format"]}
                for s in matched_user_skills
            ],
            "knowledge_citations": kb_citations,
            "verification": {
                "verified": True,
                "reviewer": "fatih",
                "reason": verify_reason,
                "checks": verify_checks,
                "rework_count": rework_count,
            },
            "scheduler_state": self.scheduler.status_snapshot(),
            "data_class": data_class.value,
            "operating_mode": self.privacy_policy.mode.value,
            "provider": primary_prov,
            "model_name": primary_model,
            "is_cloud": any(r.is_cloud for r in all_resps),
            "live_verified": live_verified,
            "estimated_cost_usd": total_cost,
            "total_tokens": total_tokens,
            "latency_sec": total_latency,
            "final_output": redact_secrets(combined_text),
            "skill_plan": sel.to_summary_dict(),
        }

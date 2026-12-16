"""REYAI Local-First Web/PWA Backend Facade & CLI Entrypoint (127.0.0.1 only).

Modularized across the `server/` package while preserving 100% backwards-compatible imports
for `ReyaiUIBackend`, `ReyaiHTTPServer`, `ReyaiRequestHandler`, `LocalSecuritySessionManager`,
`EndpointRateLimiter`, `create_reyai_ui_server`, and `main`.
"""

from __future__ import annotations

import argparse
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from agent_registry import AgentOrchestrator, AgentRegistry
from agent_tools import AgentToolExecutor
from approval_gate import ApprovalGate, ValidationGate
from budget_manager import BudgetManager
from chat_store import ChatSessionStore
from data_governance import (
    DataProvenance,
    SecretLeakError,
    SensitivityLevel,
    TrustLevel,
    assert_no_forbidden_secrets,
    utc_now_iso,
)
from durable_task_engine import DurableTaskEngine, TaskState
from emergency_stop import EmergencyStopController, EmergencyStopError, ReadOnlyModeError
from layered_memory import LayeredMemoryManager
from learning_system import LearningEngine, LearningObservation
from life_ops_schemas import GovernedMemoryStore
from llm_interface import LLMClient, LMStudioClient, MockLLMClient
from local_embeddings import HybridEmbeddingChain, LocalOnnxEmbeddingProvider
from local_runtime import LlamaServerProcessManager
from mcp_and_computer_use import (
    DEFAULT_PC_CONTROL_MODE,
    PC_CONTROL_MODES,
    ComputerUseController,
    MCPBridge,
    ToolDescriptor,
    ToolRegistry,
)
from mobile_control import MobileControlManager
from model_advisor import LocalModelManager
from model_gateway import (
    AnthropicAdapter,
    GeminiAdapter,
    LlamaServerAdapter,
    LMStudioAdapter,
    ModelGateway,
    ModelRequest,
    OllamaAdapter,
    OpenAIResponsesAdapter,
    ProviderError,
    _reject_subscription_token,
)
from model_router import ModelRouter
from observability import AgentMetricsStore, StructuredLogger
from pc_health_readonly import PCHealthProvider, PCHealthSnapshot, ReadOnlyPCHealthMonitor
from permissions import AccessDeniedError, PermissionManager
from personal_knowledge import (
    DocumentIngestionError,
    DocumentSecurityError,
    LMStudioEmbeddingClient,
    PersonalKnowledgeEngine,
    UnsupportedDocumentError,
)
from platform_adapter import get_platform_adapter
from privacy_policy import OperatingMode, PrivacyPolicyEngine
from resource_manager import ResourceRoutingPolicy
from skill_builder import SkillBuilderEngine
from skill_manager import (
    SECURITY_CRITICAL_SKILLS,
    SkillError,
    SkillManager,
    SkillSecurityError,
)
from task_log import TaskLogger, redact_secrets
from task_planner import MultiSessionTaskPlanner
from telemetry import TelemetryCollector
from three_agent_runtime import AdaptiveAgentScheduler, ConcurrencyProfile, ThreeAgentCoordinator
from watch_folder import WatchFolderManager
from windows_sandbox import probe_os_sandbox_capabilities

from server.chat_mixin import ChatBackendMixin, _ThinkStreamFilter
from server.chat_tools import PCApprovalStore
from server.screen_snip import capture_screen_snip as _default_capture_screen_snip
from server.constants import (
    ALLOWED_BIND_HOSTS,
    APPROVAL_CARD_SCHEMA_FIELDS,
    BUILTIN_CHAT_MODES,
    CHAT_MODE_CODE_ASSISTANT,
    CHAT_MODE_DOCUMENT_EXPERT,
    CHAT_MODE_GENERAL,
    CHAT_MODE_SKILL_PREFIX,
    CHAT_MODE_STUDY_COACH,
    CHAT_MODE_SUMMARIZER,
    CHAT_MODE_TEXT_EDITOR,
    CSP_HEADER,
    DEFAULT_PORT,
    LARGE_MESSAGE_RAG_THRESHOLD,
    MAX_REQUEST_BODY_BYTES,
    MAX_UPLOAD_BODY_BYTES,
    ROLE_SCOPES,
    WIDGET_REGISTRY,
    _FORBIDDEN_SPOOF_FIELDS,
    _FORBIDDEN_STATIC_SUFFIXES,
    _LAYOUT_RECORD_TITLE,
    _SUPPORTED_CHALLENGE_ACTIONS,
    _VALID_ACCENTS,
    _VALID_LOGOS,
    _VALID_SKILL_MODE_ID_RE,
    _VALID_THEMES,
    _probe_tcp_localhost,
    _split_str_list,
    default_home_layout,
    read_app_version,
    validate_home_layout_payload,
)
from server.http_server import ReyaiHTTPServer, ReyaiRequestHandler
from server.knowledge_mixin import KnowledgeBackendMixin
from server.models_mixin import ModelsBackendMixin
from server.security_auth import (
    EndpointRateLimiter,
    LocalSecuritySessionManager,
    _PayloadTooLargeError,
)


class ReyaiUIBackend(ChatBackendMixin, ModelsBackendMixin, KnowledgeBackendMixin):
    """Thread-safe facade wiring REYAI core Python modules to HTTP/JSON handlers."""

    def __init__(
        self,
        *,
        repo_root: Path | None = None,
        state_dir: Path | None = None,
        logs_dir: Path | None = None,
        global_skills_dir: Path | None = None,
        project_skills_dir: Path | None = None,
        pc_health_provider: PCHealthProvider | None = None,
        llm_client: LLMClient | None = None,
        model_router: ModelRouter | None = None,
        emergency_stop: EmergencyStopController | None = None,
        approval_gate: ApprovalGate | None = None,
        validation_gate: ValidationGate | None = None,
        bootstrap_token: str | None = None,
        rate_limiter: EndpointRateLimiter | None = None,
        model_manager: LocalModelManager | None = None,
        llama_runtime: LlamaServerProcessManager | None = None,
    ) -> None:
        self.repo_root = (repo_root or Path(__file__).resolve().parent).resolve()
        self.state_dir = (state_dir or (self.repo_root / "state")).resolve()
        self.logs_dir = (logs_dir or (self.repo_root / "logs")).resolve()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

        self.emergency_stop = emergency_stop or EmergencyStopController(
            state_path=self.state_dir / "emergency_stop.json"
        )
        self.security_sessions = LocalSecuritySessionManager(bootstrap_token=bootstrap_token)
        self.rate_limiter = rate_limiter or EndpointRateLimiter()
        self.approval_gate = approval_gate or ApprovalGate()
        self.pc_approvals = PCApprovalStore(self.approval_gate)
        self._pc_control_config_path = self.state_dir / "pc_control_settings.json"
        self._pc_control_mode: str = self._load_pc_control_mode()
        self.validation_gate = validation_gate or ValidationGate()
        self.task_logger = TaskLogger(self.logs_dir / "tasks.jsonl")
        self.event_logger = StructuredLogger(self.logs_dir / "agent_events.jsonl")
        self.metrics_store = AgentMetricsStore(self.state_dir / "metrics.sqlite")
        self.task_planner = MultiSessionTaskPlanner(self.state_dir / "task_plans.sqlite")
        self.governed_memory = GovernedMemoryStore(
            self.state_dir / "governed_memory.sqlite",
            emergency_stop=self.emergency_stop,
        )
        self.skill_manager = SkillManager(
            repo_root=self.repo_root,
            global_skills_dir=global_skills_dir,
            project_skills_dir=project_skills_dir,
            registry_path=self.state_dir / "skill_registry.json",
            emergency_stop=self.emergency_stop,
        )
        self.learning_engine = LearningEngine(
            db_path=self.state_dir / "learning_proposals.sqlite",
            governed_memory=self.governed_memory,
            task_logger=self.task_logger,
            event_logger=self.event_logger,
            task_planner=self.task_planner,
            emergency_stop=self.emergency_stop,
        )
        self.health_monitor = ReadOnlyPCHealthMonitor(
            provider=pc_health_provider,
            emergency_stop=self.emergency_stop,
        )
        self.model_router = model_router or ModelRouter()
        self.llm_client: LLMClient = llm_client or LMStudioClient.from_config(
            self.repo_root / "config.json"
        )
        if llm_client is None and isinstance(self.llm_client, LMStudioClient) and self.llm_client.timeout < 60.0:
            self.llm_client.timeout = 60.0

        # Phase B/C Core Platform Engines
        self.platform_adapter = get_platform_adapter()
        self.secret_vault = self.platform_adapter.create_secret_vault(self.state_dir)
        self.privacy_policy = PrivacyPolicyEngine(
            OperatingMode.LOCAL,
            emergency_stop=self.emergency_stop,
            state_path=self.logs_dir / "privacy_audit.jsonl",
        )
        self.budget_manager = BudgetManager(
            self.state_dir / "budget.sqlite",
            emergency_stop=self.emergency_stop,
        )
        self.resource_policy = ResourceRoutingPolicy()
        self.telemetry = TelemetryCollector(
            event_logger=self.event_logger,
            metrics_store=self.metrics_store,
        )
        self._health_cache_lock = threading.Lock()
        self._health_snap_cache: tuple[float, PCHealthSnapshot] | None = None
        self.model_gateway = ModelGateway(
            privacy_policy=self.privacy_policy,
            budget_manager=self.budget_manager,
            emergency_stop=self.emergency_stop,
            event_logger=self.event_logger,
            metrics_store=self.metrics_store,
            telemetry=self.telemetry,
            hardware_snapshot_provider=self._get_cached_health_snapshot,
            resource_policy=self.resource_policy,
            settings_path=self.state_dir / "provider_settings.json",
        )
        is_mock_client = isinstance(self.llm_client, MockLLMClient)
        self.llama_runtime = llama_runtime or LlamaServerProcessManager(
            state_dir=self.state_dir,
            emergency_stop=self.emergency_stop,
            repo_root=self.repo_root,
        )
        self.model_gateway.register_provider(
            LlamaServerAdapter(
                runtime_manager=self.llama_runtime,
                available=(False if is_mock_client and llama_runtime is None else None),
            )
        )
        lm_avail = True if is_mock_client else None
        self.model_gateway.register_provider(
            LMStudioAdapter(model_router=self.model_router, llm_client=self.llm_client, available=lm_avail)
        )
        self.model_gateway.register_provider(
            OllamaAdapter(available=(False if is_mock_client else None))
        )
        self.model_gateway.register_provider(OpenAIResponsesAdapter(vault=self.secret_vault))
        self.model_gateway.register_provider(AnthropicAdapter(vault=self.secret_vault))
        self.model_gateway.register_provider(GeminiAdapter(vault=self.secret_vault))
        self.model_manager = model_manager or LocalModelManager(
            state_dir=self.state_dir,
            emergency_stop=self.emergency_stop,
            on_model_activated=self._on_local_model_activated,
            llama_runtime=self.llama_runtime,
        )
        persisted_mdl = self.model_manager.get_persisted_active_model()
        if persisted_mdl and isinstance(self.llm_client, LMStudioClient):
            self.llm_client._model = persisted_mdl

        self.durable_tasks = DurableTaskEngine(
            self.state_dir / "durable_tasks.sqlite",
            emergency_stop=self.emergency_stop,
        )
        self.durable_tasks.recover_interrupted_tasks()
        self.agent_registry = AgentRegistry(emergency_stop=self.emergency_stop)
        self.agent_orchestrator = AgentOrchestrator(
            registry=self.agent_registry,
            task_engine=self.durable_tasks,
            emergency_stop=self.emergency_stop,
            require_caller_auth=True,
        )
        self.tool_registry = ToolRegistry(emergency_stop=self.emergency_stop)
        self.mcp_bridge = MCPBridge(self.tool_registry)
        if not self.emergency_stop.is_kill_switch_active and not self.emergency_stop.is_read_only_mode:
            self.tool_registry.register(
                ToolDescriptor("system_health_readonly", "Read-only R0 PC health snapshot", {}, frozenset({"system:read"}), "R0"),
                lambda _a: self.get_system_health()["display"],
            )
            self.tool_registry.register(
                ToolDescriptor("skills_list_readonly", "List discovered REYAI skills", {}, frozenset({"skills:read"}), "R0"),
                lambda _a: {"count": len(self.skill_manager.discover(include_inactive=True))},
            )
            self.tool_registry.register(
                ToolDescriptor("budget_summary_readonly", "Read current budget summary", {}, frozenset({"budget:read"}), "R0"),
                lambda _a: self.budget_manager.get_summary(),
            )
            self.mcp_bridge.register_resource(
                "reyai://status/overview",
                lambda: json.dumps({"mode": self.privacy_policy.mode.value, "brand": "REYAI"}, ensure_ascii=False),
            )
        self.computer_use = ComputerUseController(emergency_stop=self.emergency_stop, dry_run=True)
        self.layered_memory = LayeredMemoryManager(
            governed_store=self.governed_memory,
            emergency_stop=self.emergency_stop,
            db_path=self.state_dir / "layered_memory.sqlite",
        )
        self.mobile_control = MobileControlManager(emergency_stop=self.emergency_stop)
        self.adaptive_scheduler = AdaptiveAgentScheduler(
            hardware_snapshot_provider=self._get_cached_health_snapshot,
            resource_policy=self.resource_policy,
            emergency_stop=self.emergency_stop,
            initial_profile=ConcurrencyProfile.AUTO,
        )
        self.permission_manager = PermissionManager(self.state_dir / "permissions.json")
        self.permission_manager.allow_readonly_dir(self.repo_root)
        self.local_embedding_provider = LocalOnnxEmbeddingProvider(
            cache_dir=self.state_dir / "embedding_models",
            enabled=(not is_mock_client),
        )
        self.embedding_chain = HybridEmbeddingChain(
            primary=self.local_embedding_provider,
            fallback=LMStudioEmbeddingClient(),
        )
        self.knowledge_engine = PersonalKnowledgeEngine(
            self.state_dir / "personal_knowledge.sqlite",
            emergency_stop=self.emergency_stop,
            privacy_policy=self.privacy_policy,
            permission_manager=self.permission_manager,
            embedding_provider=self.embedding_chain,
        )
        self.watch_folders = WatchFolderManager(
            self.state_dir / "watch_folders.sqlite",
            knowledge_engine=self.knowledge_engine,
            emergency_stop=self.emergency_stop,
            auto_start=(not is_mock_client),
        )
        self._screen_snip_fn: Any = None
        self.skill_builder = SkillBuilderEngine(
            self.state_dir / "professional_skills.sqlite",
            emergency_stop=self.emergency_stop,
        )
        self.chat_store = ChatSessionStore(
            self.state_dir / "chat_sessions.sqlite",
            emergency_stop=self.emergency_stop,
        )
        self.agent_tools = AgentToolExecutor(
            agent_registry=self.agent_registry,
            emergency_stop=self.emergency_stop,
            privacy_policy=self.privacy_policy,
            permission_manager=self.permission_manager,
            durable_tasks=self.durable_tasks,
            event_logger=self.event_logger,
            state_dir=self.state_dir,
            require_caller_token=True,
            knowledge_engine=self.knowledge_engine,
        )
        self.three_agent_coordinator = ThreeAgentCoordinator(
            registry=self.agent_registry,
            orchestrator=self.agent_orchestrator,
            model_gateway=self.model_gateway,
            durable_tasks=self.durable_tasks,
            layered_memory=self.layered_memory,
            privacy_policy=self.privacy_policy,
            budget_manager=self.budget_manager,
            skill_manager=self.skill_manager,
            emergency_stop=self.emergency_stop,
            scheduler=self.adaptive_scheduler,
            task_planner=self.task_planner,
            metrics_store=self.metrics_store,
            task_logger=self.task_logger,
            telemetry=self.telemetry,
            tool_executor=self.agent_tools,
            knowledge_engine=self.knowledge_engine,
            skill_builder=self.skill_builder,
        )
        self._lock = threading.RLock()

    def close(self) -> None:
        self.watch_folders.close()
        self.llama_runtime.close()
        self.chat_store.close()
        self.skill_builder.close()
        self.knowledge_engine.close()
        self.layered_memory.close()
        self.durable_tasks.close()
        self.budget_manager.close()
        self.learning_engine.close()
        self.governed_memory.close()
        self.metrics_store.close()
        self.task_planner.close()

    # ------------------------------------------------------------------
    # System & Health (R0 Read-Only)
    # ------------------------------------------------------------------
    def _get_cached_health_snapshot(self, max_age_sec: float = 3.0) -> PCHealthSnapshot | None:
        if self.emergency_stop.is_kill_switch_active:
            return None
        now = time.monotonic()
        with self._health_cache_lock:
            if self._health_snap_cache is not None and (now - self._health_snap_cache[0]) < max_age_sec:
                return self._health_snap_cache[1]
        recent_err_count = sum(
            1 for item in self.task_logger.read_history(limit=25) if item.get("status") == "hata"
        )
        snap = self.health_monitor.sample(
            disk_path=str(self.repo_root),
            recent_error_count=recent_err_count,
        )
        with self._health_cache_lock:
            self._health_snap_cache = (now, snap)
        return snap

    def get_live_telemetry(self) -> dict[str, Any]:
        return self.health_monitor.live_telemetry()

    def capture_screen_snip(self, *, owner_id: str | None = None) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("system.screen_snip", is_mutating=False)
        fn = self._screen_snip_fn or _default_capture_screen_snip
        res = fn()
        status_note = "cancelled" if res.get("cancelled") else f"{res.get('width', 0)}x{res.get('height', 0)}"
        self.task_logger.log("system screen-snip", "başarılı", status_note, owner_id=owner_id)
        return res

    def get_system_health(self) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("pc_health_read", is_mutating=False)
        recent_err_count = sum(
            1 for item in self.task_logger.read_history(limit=25) if item.get("status") == "hata"
        )
        snap = self.health_monitor.sample(
            disk_path=str(self.repo_root),
            recent_error_count=recent_err_count,
        )
        with self._health_cache_lock:
            self._health_snap_cache = (time.monotonic(), snap)
        return {
            "snapshot": snap.to_dict(),
            "display": snap.display_metrics(),
            "read_only": True,
            "risk_tier": "R0",
        }

    def get_system_overview(self) -> dict[str, Any]:
        skills_all = self.skill_manager.discover(include_inactive=True)
        active_skills = [s for s in skills_all.values() if s.status == "active"]
        pending_learn = self.learning_engine.list_proposals(status="pending_approval", limit=50)
        plans = self.task_planner.list_plans(limit=15)
        history = self.task_logger.read_history(limit=15)
        sec = self.get_security_status()
        health: dict[str, Any] | None = None
        if not self.emergency_stop.is_kill_switch_active:
            health = self.get_system_health()
        return {
            "timestamp": utc_now_iso(),
            "brand": "REYAI",
            "app_version": read_app_version(self.repo_root),
            "skills_summary": {
                "total": len(skills_all),
                "active": len(active_skills),
                "global": sum(1 for s in skills_all.values() if s.scope == "global"),
                "project": sum(1 for s in skills_all.values() if s.scope == "project"),
            },
            "learn_summary": {
                "pending_approval": len(pending_learn),
                "total_recent": len(self.learning_engine.list_proposals(limit=50)),
            },
            "tasks_summary": {
                "plans_count": len(plans),
                "active_plans": sum(1 for p in plans if p.get("status") in {"pending", "in_progress"}),
                "recent_history_count": len(history),
            },
            "security": sec,
            "health": health,
            "mobile_bridge": self.get_mobile_bridge_status(),
        }

    # ------------------------------------------------------------------
    # Home Layout & Widget Registry (Persisted in GovernedMemoryStore)
    # ------------------------------------------------------------------
    def get_home_layout(self) -> dict[str, Any]:
        records = self.governed_memory.list_records(namespace="preference")[:50]
        layout = default_home_layout()
        persisted = False
        updated_at: str | None = None
        for rec in records:
            if rec.title == _LAYOUT_RECORD_TITLE:
                try:
                    parsed = json.loads(rec.content)
                    layout = validate_home_layout_payload(parsed)
                    persisted = True
                    updated_at = rec.provenance.created_at
                except Exception:
                    pass
                break
        return {
            "layout": layout,
            "registry": list(WIDGET_REGISTRY.values()),
            "persisted": persisted,
            "updated_at": updated_at,
        }

    def save_home_layout(self, payload: Any) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("ui.save_home_layout", is_mutating=True)
        clean_layout = validate_home_layout_payload(payload)
        encoded = json.dumps(clean_layout, ensure_ascii=False)
        with self._lock:
            existing = [
                r
                for r in self.governed_memory.list_records(namespace="preference")[:50]
                if r.title == _LAYOUT_RECORD_TITLE
            ]
            if existing:
                rec = self.governed_memory.correct_record(
                    existing[0].record_id,
                    new_content=encoded,
                    corrected_by="user_ui",
                )
            else:
                rec = self.governed_memory.add(
                    namespace="preference",
                    title=_LAYOUT_RECORD_TITLE,
                    content=encoded,
                    source="reyai_ui:widget_editor",
                    trust_level=TrustLevel.USER_STATED,
                    sensitivity=SensitivityLevel.INTERNAL,
                    owner="user",
                    tags=("ui", "home_layout", "reyai"),
                )
            self.task_logger.log("ui layout save", "başarılı", f"record={rec.record_id}")
        return {
            "layout": clean_layout,
            "registry": list(WIDGET_REGISTRY.values()),
            "persisted": True,
            "record_id": rec.record_id,
            "updated_at": rec.provenance.created_at,
        }

    # ------------------------------------------------------------------
    # Skills Ecosystem
    # ------------------------------------------------------------------
    def list_skills(self) -> dict[str, Any]:
        skills = self.skill_manager.discover(include_inactive=True)
        validations = {r.skill_name: r for r in self.skill_manager.validate_all()}
        conflicts = self.skill_manager.detect_conflicts()
        items = []
        for name, sk in sorted(skills.items()):
            val = validations.get(name)
            items.append(
                {
                    **sk.to_dict(),
                    "is_security_critical": name in SECURITY_CRITICAL_SKILLS,
                    "valid": val.valid if val else True,
                    "issues": [
                        {"severity": i.severity, "code": i.code, "message": i.message}
                        for i in (val.issues if val else ())
                    ],
                }
            )
        return {
            "skills": items,
            "conflicts": [
                {
                    "conflict_type": c.conflict_type,
                    "skill_a": c.skill_a,
                    "skill_b": c.skill_b,
                    "severity": c.severity,
                    "detail": c.detail,
                }
                for c in conflicts
            ],
            "registry": self.skill_manager.get_registry_state(),
        }

    def get_skill(self, skill_name: str) -> dict[str, Any]:
        return self.skill_manager.get_skill_raw(skill_name)

    def create_skill(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Skill yükü JSON nesnesi olmalıdır.")
        skill, validation = self.skill_manager.create_skill(
            name=str(payload.get("name", "")),
            description=str(payload.get("description", "")),
            scope=str(payload.get("scope", "project")).strip().lower(),  # type: ignore[arg-type]
            version=str(payload.get("version", "1.0.0")),
            status=str(payload.get("status", "active")).strip().lower(),  # type: ignore[arg-type]
            category=str(payload.get("category", "general")).strip().lower(),
            risk_tier=str(payload.get("risk_tier", "R1")).strip().upper(),
            privacy_class=str(payload.get("privacy_class", "local_preferred")).strip().lower(),
            requires_user_approval_for=_split_str_list(payload.get("requires_user_approval_for")),
            dependencies=_split_str_list(payload.get("dependencies")),
            optional_collaborators=_split_str_list(payload.get("optional_collaborators")),
            conflicts_with=_split_str_list(payload.get("conflicts_with")),
            triggers=_split_str_list(payload.get("triggers")),
            negative_triggers=_split_str_list(payload.get("negative_triggers")),
            inputs=_split_str_list(payload.get("inputs")) or ("task_request",),
            outputs=_split_str_list(payload.get("outputs")) or ("structured_result",),
            body=payload.get("body"),
            user_approved=bool(payload.get("user_approved", False)),
        )
        self.task_logger.log(f"skills create {skill.name}", "başarılı", f"scope={skill.scope} v{skill.version}")
        return {
            "skill": skill.to_dict(),
            "validation": {
                "valid": validation.valid,
                "issues": [
                    {"severity": i.severity, "code": i.code, "message": i.message}
                    for i in validation.issues
                ],
            },
        }

    def update_skill(self, skill_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Skill güncelleme yükü JSON nesnesi olmalıdır.")
        skill, validation = self.skill_manager.update_skill(
            skill_name,
            description=payload.get("description"),
            version=payload.get("version"),
            status=payload.get("status"),
            category=payload.get("category"),
            risk_tier=payload.get("risk_tier"),
            privacy_class=payload.get("privacy_class"),
            requires_user_approval_for=(
                _split_str_list(payload["requires_user_approval_for"])
                if "requires_user_approval_for" in payload
                else None
            ),
            dependencies=_split_str_list(payload["dependencies"]) if "dependencies" in payload else None,
            optional_collaborators=(
                _split_str_list(payload["optional_collaborators"])
                if "optional_collaborators" in payload
                else None
            ),
            conflicts_with=_split_str_list(payload["conflicts_with"]) if "conflicts_with" in payload else None,
            triggers=_split_str_list(payload["triggers"]) if "triggers" in payload else None,
            negative_triggers=(
                _split_str_list(payload["negative_triggers"]) if "negative_triggers" in payload else None
            ),
            inputs=_split_str_list(payload["inputs"]) if "inputs" in payload else None,
            outputs=_split_str_list(payload["outputs"]) if "outputs" in payload else None,
            body=payload.get("body"),
            user_approved=bool(payload.get("user_approved", False)),
        )
        self.task_logger.log(f"skills update {skill.name}", "başarılı", f"v{skill.version}")
        return {
            "skill": skill.to_dict(),
            "validation": {
                "valid": validation.valid,
                "issues": [
                    {"severity": i.severity, "code": i.code, "message": i.message}
                    for i in validation.issues
                ],
            },
        }

    def set_skill_status(self, skill_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        status = str(payload.get("status", "")).strip().lower()
        user_approved = bool(payload.get("user_approved", False))
        reason = str(payload.get("reason", "UI"))
        res = self.skill_manager.set_skill_status(
            skill_name,
            status=status,  # type: ignore[arg-type]
            user_approved=user_approved,
            reason=reason,
        )
        self.task_logger.log(f"skills status {skill_name} {status}", "başarılı", reason)
        return res

    def validate_skills(self) -> dict[str, Any]:
        results = self.skill_manager.validate_all()
        conflicts = self.skill_manager.detect_conflicts()
        return {
            "valid_count": sum(1 for r in results if r.valid),
            "total_count": len(results),
            "results": [
                {
                    "skill_name": r.skill_name,
                    "file_path": r.file_path,
                    "valid": r.valid,
                    "issues": [
                        {"severity": i.severity, "code": i.code, "message": i.message}
                        for i in r.issues
                    ],
                }
                for r in results
            ],
            "conflicts": [
                {
                    "conflict_type": c.conflict_type,
                    "skill_a": c.skill_a,
                    "skill_b": c.skill_b,
                    "severity": c.severity,
                    "detail": c.detail,
                }
                for c in conflicts
            ],
        }

    def select_skills(self, payload: dict[str, Any]) -> dict[str, Any]:
        task_text = str(payload.get("task_text", "")).strip()
        sens_raw = str(payload.get("sensitivity", "internal")).strip().lower()
        sensitivity = SensitivityLevel(sens_raw)
        plan = self.skill_manager.select_skills(
            task_text,
            sensitivity=sensitivity,
            external_requested=bool(payload.get("external_requested", False)),
            user_approved_external=bool(payload.get("user_approved_external", False)),
        )
        return plan.to_summary_dict()

    # ------------------------------------------------------------------
    # /learn Pipeline
    # ------------------------------------------------------------------
    def list_learn_proposals(self, status: str | None = None) -> dict[str, Any]:
        items = self.learning_engine.list_proposals(status=status, limit=50)
        return {"proposals": items, "count": len(items)}

    def run_learn(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("learn.run", is_mutating=False)
        topic = str(payload.get("topic") or "").strip() or None
        project_key = str(payload.get("project_key") or "").strip() or None
        raw_obs = payload.get("observations")
        observations: list[LearningObservation] | None = None
        if isinstance(raw_obs, list) and raw_obs:
            observations = []
            for item in raw_obs:
                if not isinstance(item, dict):
                    raise ValueError("Her gözlem kaydı nesne olmalıdır.")
                scope_raw = str(item.get("scope", "global")).strip().lower()
                scope_hint = "project" if scope_raw == "project" else "global"
                observations.append(
                    LearningObservation(
                        title=str(item.get("title", "")).strip(),
                        summary=str(item.get("summary", "")).strip(),
                        evidence=str(item.get("evidence", "")).strip(),
                        source=str(item.get("source", "ui:verified_local")).strip() or "ui:verified_local",
                        trust_level=TrustLevel.VERIFIED_LOCAL,
                        sensitivity=SensitivityLevel(
                            str(item.get("sensitivity", "internal")).strip().lower()
                        ),
                        scope_hint=scope_hint,  # type: ignore[arg-type]
                        project_key=str(item.get("project_key") or project_key or "").strip() or None,
                        permanence_rationale=str(item.get("permanence_rationale", "")).strip(),
                        requires_rule_or_skill_change=bool(
                            item.get("requires_rule_or_skill_change", False)
                        ),
                    )
                )
        batch = self.learning_engine.run_learn_pipeline(
            topic=topic,
            project_key=project_key,
            observations=observations,
        )
        self.task_logger.log(
            "/learn run",
            "başarılı",
            f"batch={batch.batch_id} proposals={len(batch.proposals)}",
        )
        return {
            "batch_id": batch.batch_id,
            "created_at": batch.created_at,
            "proposals": [p.to_dict() for p in batch.proposals],
            "deduplicated_count": batch.deduplicated_count,
            "ephemeral_filtered_count": batch.ephemeral_filtered_count,
            "rejected_items": [
                {"title": r.title, "reason_code": r.reason_code, "detail": r.detail}
                for r in batch.rejected_items
            ],
            "markdown_report": batch.markdown_report,
        }

    def approve_learn_proposal(self, proposal_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        res = self.learning_engine.approve_proposal(
            proposal_id,
            user_approved=bool(payload.get("user_approved", False)),
            security_change_confirmed=bool(payload.get("security_change_confirmed", False)),
            conflict_resolution_confirmed=bool(payload.get("conflict_resolution_confirmed", False)),
        )
        self.task_logger.log(f"/learn approve {proposal_id}", "başarılı", str(res.get("persisted_target", "")))
        return res

    def reject_learn_proposal(self, proposal_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        reason = str(payload.get("reason", "user_rejected"))
        res = self.learning_engine.reject_proposal(proposal_id, reason=reason)
        self.task_logger.log(f"/learn reject {proposal_id}", "başarılı", reason)
        return res

    # ------------------------------------------------------------------
    # Tasks, Chat & Governed Memory
    # ------------------------------------------------------------------
    def _owned_task_ids(self, owner_id: str) -> set[str]:
        owned: set[str] = set()
        for t in self.durable_tasks.list_tasks(limit=200, owner_id=owner_id):
            tid = t.get("task_id")
            if tid:
                owned.add(str(tid))
        for p in self.task_planner.list_plans(limit=200):
            ctx = p.get("context") or {}
            if ctx.get("owner_id") == owner_id:
                if p.get("plan_id"):
                    owned.add(str(p["plan_id"]))
                if ctx.get("durable_task_id"):
                    owned.add(str(ctx["durable_task_id"]))
        return owned

    def list_tasks(self, *, owner_id: str | None = None) -> dict[str, Any]:
        if owner_id is not None:
            plans = [
                p
                for p in self.task_planner.list_plans(limit=100)
                if (p.get("context") or {}).get("owner_id") == owner_id
            ][:25]
            durable = self.durable_tasks.list_tasks(limit=25, owner_id=owner_id)
            owned_ids = self._owned_task_ids(owner_id)
            history = [
                h
                for h in self.task_logger.read_history(limit=200)
                if h.get("owner_id") == owner_id
                or (h.get("owner_id") is None and any(tid in str(h.get("command", "")) for tid in owned_ids))
            ][-25:]
            events = [
                ev
                for ev in self.event_logger.read_events(limit=200)
                if ev.get("owner_id") == owner_id
                or (ev.get("owner_id") is None and ev.get("task_id") in owned_ids)
            ][-25:]
            outcomes = [
                oc
                for oc in self.metrics_store.get_recent_task_outcomes(limit=100)
                if oc.get("task_id") in owned_ids
            ][:20]
            handoffs = [
                ho
                for ho in self.agent_orchestrator.get_handoff_log()
                if ho.get("owner_id") == owner_id or ho.get("task_id") in owned_ids
            ][-20:]
        else:
            plans = self.task_planner.list_plans(limit=25)
            history = self.task_logger.read_history(limit=25)
            events = self.event_logger.read_events(limit=25)
            outcomes = self.metrics_store.get_recent_task_outcomes(limit=20)
            durable = self.durable_tasks.list_tasks(limit=25)
            handoffs = self.agent_orchestrator.get_handoff_log()[-20:]
        return {
            "plans": plans,
            "history": history,
            "events": events,
            "outcomes": outcomes,
            "durable_tasks": durable,
            "handoffs": handoffs,
        }

    def execute_task_workflow(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Execute full Neon -> Hydrogen durable task workflow end-to-end."""
        self.emergency_stop.assert_tool_allowed("tasks.execute", is_mutating=True)
        goal = str(payload.get("goal", "")).strip()
        if not goal:
            raise ValueError("Görev hedefi boş olamaz.")
        assert_no_forbidden_secrets(goal, field_name="task_goal")

        project_key = str(payload.get("project_key", "reyai_local")).strip() or "reyai_local"
        task_type = str(payload.get("task_type") or "general").strip() or "general"
        stream = bool(payload.get("stream", False))
        latency_target = payload.get("latency_target")

        owner_id = str(payload.get("_verified_actor") or "local_owner").strip() or "local_owner"
        # 1. DurableTask + MultiSessionTaskPlan
        dtask = self.durable_tasks.create_task(
            description=goal[:200],
            idempotency_key=str(payload.get("idempotency_key") or ""),
            owner_id=owner_id,
        )
        task_id = dtask["task_id"]

        # 2. Neon analyzes goal, selects skills & classifies data
        sel = self.skill_manager.select_skills(goal)
        data_class = self.privacy_policy.classify_data(goal)
        plan = self.task_planner.create_plan(
            project_key=project_key,
            goal=goal,
            steps=[
                {"step_id": "step_1", "agent": "neon", "instruction": f"Analiz ve gizlilik ({data_class.value})"},
                {"step_id": "step_2", "agent": "hydrogen", "instruction": goal},
            ],
            context={"created_via": "reyai_e2e_workflow", "durable_task_id": task_id, "owner_id": owner_id},
        )
        self.durable_tasks.transition(task_id, TaskState.PLANNED, agent_id="neon")
        self.durable_tasks.save_checkpoint(
            task_id,
            "neon_analysis",
            {"skills": list(sel.ordered_skills), "data_class": data_class.value, "plan_id": plan["plan_id"]},
        )

        # 3. Neon hands off to Hydrogen with HMAC caller token
        neon_tok = self.agent_registry.issue_caller_token("neon")
        self.agent_orchestrator.handoff(
            task_id=task_id,
            from_agent="neon",
            to_agent="hydrogen",
            requested_permissions=frozenset({"repo:read"}),
            file_scope=(),
            message=f"Execute task {task_id}: {goal[:120]}",
            caller_token=neon_tok,
        )

        # 4. Hydrogen executes optional R0 health check + ModelGateway inference
        self.durable_tasks.transition(task_id, TaskState.RUNNING, agent_id="hydrogen")
        snap = self._get_cached_health_snapshot()
        hw_disp = snap.display_metrics() if snap is not None else {}

        sys_prompt = (
            "Sen REYAI Hydrogen yürütme ajanısın. Görevi kısa, doğrulanabilir ve Türkçe olarak özetleyip yanıtla. "
            f"Seçilen skilller: {', '.join(sel.ordered_skills) or 'yok'}."
        )
        req = ModelRequest(
            task_id=task_id,
            prompt=goal,
            system_prompt=sys_prompt,
            task_type=task_type,
            role="hydrogen",
            data_class=data_class,
            preferred_provider=payload.get("preferred_provider"),
            preferred_model=payload.get("preferred_model"),
            stream=stream,
            max_tokens=int(payload.get("max_tokens") or 512),
            latency_target=str(latency_target) if latency_target else None,
        )

        try:
            resp = self.model_gateway.generate(req)
            self.durable_tasks.save_checkpoint(
                task_id,
                "hydrogen_execution",
                {"provider": resp.provider, "model": resp.model, "tokens": resp.total_tokens},
            )
            self.durable_tasks.transition(task_id, TaskState.VALIDATING, agent_id="neon")
            if not resp.text.strip():
                raise ValueError("Model boş yanıt döndürdü; doğrulama başarısız.")
            self.durable_tasks.transition(
                task_id,
                TaskState.SUCCEEDED,
                agent_id="neon",
                model=resp.model,
                provider=resp.provider,
                cost_usd=resp.estimated_cost_usd,
                delegation_chain=["neon", "hydrogen"],
                result_summary=redact_secrets(resp.text)[:240],
            )
            self.metrics_store.record_task_outcome(
                task_id=task_id,
                completed=True,
                write_status="succeeded",
                total_steps=4,
                total_time=resp.latency_sec,
            )
            self.task_logger.log(
                f"e2e task {task_id}",
                "başarılı",
                f"{resp.provider}:{resp.model} ({resp.total_tokens} tok)",
                owner_id=owner_id,
            )
            return {
                "task_id": task_id,
                "plan_id": plan["plan_id"],
                "state": TaskState.SUCCEEDED.value,
                "agent_chain": ["neon", "hydrogen"],
                "canonical_agents": ["fatih", "phalyon"],
                "data_class": resp.data_class,
                "operating_mode": self.privacy_policy.mode.value,
                "provider": resp.provider,
                "model_name": resp.model,
                "is_cloud": resp.is_cloud,
                "live_verified": resp.live_verified,
                "routing_reason": resp.routing_reason,
                "hardware_sufficient": resp.hardware_sufficient,
                "hardware_assessment": resp.hardware_assessment,
                "hardware_display": hw_disp,
                "cloud_recommended": resp.cloud_recommended,
                "egress_permitted": resp.egress_permitted,
                "estimated_cost_usd": resp.estimated_cost_usd,
                "prompt_tokens": resp.prompt_tokens,
                "completion_tokens": resp.completion_tokens,
                "total_tokens": resp.total_tokens,
                "latency_sec": resp.latency_sec,
                "stream_chunks": [ev.delta for ev in resp.stream_events],
                "output": redact_secrets(resp.text),
                "skill_plan": sel.to_summary_dict(),
            }
        except (EmergencyStopError, SecretLeakError):
            self.durable_tasks.transition(task_id, TaskState.BLOCKED, error_text="Security/EmergencyStop blocked")
            raise
        except Exception as exc:
            err = redact_secrets(str(exc))
            cur_task = self.durable_tasks.get_task(task_id)
            if cur_task and cur_task.get("state") not in {TaskState.SUCCEEDED.value, TaskState.FAILED.value, TaskState.CANCELLED.value}:
                self.durable_tasks.transition(task_id, TaskState.FAILED, error_text=err[:300])
            self.metrics_store.record_task_outcome(
                task_id=task_id,
                completed=False,
                write_status="failed",
                total_steps=4,
                total_time=0.0,
                error_type=type(exc).__name__,
            )
            self.task_logger.log(f"e2e task {task_id}", "hata", err[:120], owner_id=owner_id)
            raise

    def resume_durable_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("tasks.resume", is_mutating=True)
        task_id = str(payload.get("task_id", "")).strip()
        if not task_id:
            raise ValueError("task_id gerekli.")
        confirm_user = bool(payload.get("confirm_user", False))
        resumed = self.durable_tasks.resume_task(
            task_id,
            permissions_verified=True,
            approval_valid=confirm_user,
        )
        self.task_logger.log(f"task resume {task_id}", "başarılı", resumed["state"])
        return {"task": resumed}

    def cancel_durable_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("tasks.cancel", is_mutating=True)
        task_id = str(payload.get("task_id", "")).strip()
        if not task_id:
            raise ValueError("task_id gerekli.")
        reason = str(payload.get("reason") or "Kullanıcı tarafından iptal edildi.").strip()
        updated = self.durable_tasks.transition(task_id, TaskState.CANCELLED, error_text=reason)
        self.task_logger.log(f"task cancel {task_id}", "başarılı", reason)
        return {"task": updated}

    def create_task_plan(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("tasks.create_plan", is_mutating=True)
        goal = str(payload.get("goal", "")).strip()
        if not goal:
            raise ValueError("Görev hedefi boş olamaz.")
        project_key = str(payload.get("project_key", "reyai_local")).strip() or "reyai_local"
        raw_steps = payload.get("steps")
        if isinstance(raw_steps, list) and raw_steps:
            steps = raw_steps
        else:
            sel = self.skill_manager.select_skills(goal)
            if sel.ordered_skills:
                steps = [
                    {"step_id": f"step_{idx}", "agent": sk, "instruction": f"[{sk}] {goal}"}
                    for idx, sk in enumerate(sel.ordered_skills, 1)
                ]
            else:
                steps = [{"step_id": "step_1", "agent": "orchestrator", "instruction": goal}]
        owner_id = str(payload.get("_verified_actor") or "local_owner").strip() or "local_owner"
        plan = self.task_planner.create_plan(
            project_key=project_key,
            goal=goal,
            steps=steps,
            context={"created_via": "reyai_ui", "owner_id": owner_id},
        )
        self.task_logger.log(f"task plan {plan['plan_id']}", "başarılı", goal[:120], owner_id=owner_id)
        return plan


    def list_memory(self, namespace: str | None = None, *, owner_id: str | None = None) -> dict[str, Any]:
        all_records = self.governed_memory.list_records(
            namespace=namespace,  # type: ignore[arg-type]
        )
        if owner_id is not None:
            records = [r for r in all_records if r.provenance.owner == owner_id][:50]
        else:
            records = all_records[:50]
        layered = self.layered_memory.query(
            include_quarantined=True,
            owner_id=owner_id,
            strict_owner=(owner_id is not None),
        )
        user_memories = (
            self.chat_store.list_user_memories(owner_id=owner_id, limit=100)
            if owner_id is not None
            else []
        )
        return {
            "records": [
                {
                    **r.to_dict(),
                    "content": redact_secrets(r.content),
                    "data_only_envelope": r.as_untrusted_context().to_dict(),
                }
                for r in records
            ],
            "count": len(records),
            "layered_count": len(layered),
            "quarantined_count": sum(1 for e in layered if e.quarantined),
            "memories": user_memories,
            "memories_count": len(user_memories),
        }

    def add_user_memory(self, *, owner_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        content = str(payload.get("content") or "").strip()
        enabled = bool(payload.get("enabled", True))
        mem = self.chat_store.add_user_memory(owner_id=owner_id, content=content, enabled=enabled)
        self.task_logger.log(f"memory add {mem['id']}", "başarılı", mem["content"][:80], owner_id=owner_id)
        return {"ok": True, "memory": mem}

    def update_user_memory(
        self,
        memory_id: str,
        *,
        owner_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        content = payload.get("content") if "content" in payload else None
        enabled = bool(payload["enabled"]) if "enabled" in payload else None
        mem = self.chat_store.update_user_memory(
            memory_id,
            owner_id=owner_id,
            content=str(content) if content is not None else None,
            enabled=enabled,
        )
        self.task_logger.log(
            f"memory update {memory_id}",
            "başarılı",
            f"enabled={mem['enabled']}",
            owner_id=owner_id,
        )
        return {"ok": True, "memory": mem}

    def delete_user_memory(self, memory_id: str, *, owner_id: str) -> dict[str, Any]:
        res = self.chat_store.delete_user_memory(memory_id, owner_id=owner_id)
        self.task_logger.log(f"memory delete {memory_id}", "başarılı", "deleted", owner_id=owner_id)
        return {"ok": True, **res}

    # ------------------------------------------------------------------
    # Security, PC Control & Mobile Bridge (Fail-Closed)
    # ------------------------------------------------------------------
    def _load_pc_control_mode(self) -> str:
        try:
            if self._pc_control_config_path.exists():
                raw = json.loads(self._pc_control_config_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    val = str(raw.get("mode") or "").strip().lower()
                    if val in PC_CONTROL_MODES:
                        return val
        except Exception:
            pass
        return DEFAULT_PC_CONTROL_MODE

    def _save_pc_control_mode(self, mode: str) -> None:
        self._pc_control_config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"schema_version": 1, "mode": mode, "updated_at": utc_now_iso()}
        tmp = self._pc_control_config_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._pc_control_config_path)

    def get_effective_pc_control_mode(self) -> str:
        """Return effective PC Control mode capped fail-closed by EmergencyStop / Read-Only mode."""
        if self.emergency_stop.is_kill_switch_active:
            return "off"
        with self._lock:
            configured = self._pc_control_mode
        if self.emergency_stop.is_read_only_mode and configured == "approved_full":
            return "read_only"
        return configured

    def get_pc_control_status(self) -> dict[str, Any]:
        labels = {
            "off": "Kapalı",
            "read_only": "Yalnızca Okuma (R0/R1)",
            "approved_full": "Onaylı Tam Kontrol (R0/R1 Otomatik · R2/R3 Onay Kartı)",
        }
        with self._lock:
            configured = self._pc_control_mode
        effective = self.get_effective_pc_control_mode()
        return {
            "configured_mode": configured,
            "effective_mode": effective,
            "label": labels.get(effective, effective),
            "options": [
                {"id": "off", "label": "Kapalı", "description": "Tüm PC araçları kapalıdır."},
                {"id": "read_only", "label": "Yalnızca Okuma", "description": "R0/R1 dosya listeleme, okuma ve sistem sorgusu izinli; yazma/komut kapalı."},
                {"id": "approved_full", "label": "Onaylı Tam Kontrol", "description": "R0/R1 otomatik çalışır; R2/R3 işlemler için tek kullanımlık onay kartı gerekir."},
            ],
        }

    def set_pc_control_mode(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("security.pc_control", is_mutating=True)
        raw_mode = str(payload.get("mode") or "").strip().lower()
        if raw_mode not in PC_CONTROL_MODES:
            raise ValueError("Geçersiz PC kontrol kipi. İzinli değerler: 'off', 'read_only', 'approved_full'.")
        with self._lock:
            self._pc_control_mode = raw_mode
            self._save_pc_control_mode(raw_mode)
        if raw_mode != "approved_full":
            self.pc_approvals.revoke_all()
        self.task_logger.log(f"security pc_control {raw_mode}", "başarılı", "UI")
        return self.get_pc_control_status()

    def get_security_status(self) -> dict[str, Any]:
        snap = self.emergency_stop.snapshot()
        return {
            "kill_switch_active": snap.kill_switch_active,
            "read_only_mode": snap.read_only_mode,
            "reason": snap.reason,
            "activated_at": snap.activated_at,
            "activated_by": snap.activated_by,
            "autonomy_model": "B",
            "pc_control": self.get_pc_control_status(),
            "risk_tiers": [
                {"tier": "R0", "label": "Salt-Okunur Gözlem", "policy": "Otonom izinli"},
                {"tier": "R1", "label": "Yerel Analiz / Taslak", "policy": "Güvenli alan içi izinli"},
                {"tier": "R2", "label": "Çalışma Alanı Yazma", "policy": "Onay + Doğrulama"},
                {"tier": "R3", "label": "İzin / Politika / Global Skill", "policy": "Açık kullanıcı onayı zorunlu"},
                {"tier": "R4", "label": "Dış Veri / Hassas Aktarım", "policy": "Yerel sınır veya açık onay"},
                {"tier": "R5", "label": "Yıkıcı / Güvenlik Devre Dışı", "policy": "Çift onay / fail-closed"},
            ],
        }

    def log_security_event(
        self,
        event_type: str,
        *,
        endpoint: str,
        reason: str = "",
        actor: str = "anonymous",
        remote_addr: str = "unknown",
        status: str = "info",
    ) -> None:
        clean_reason = redact_secrets(reason)[:160]
        clean_actor = str(actor or "anonymous")[:60]
        self.event_logger.log_event(
            task_id="security_audit",
            agent_name="security_gate",
            model_name="none",
            execution_time=0.0,
            status=status,
            error_type=f"{event_type}:{endpoint}:{clean_reason}:{clean_actor}:{remote_addr}",
            owner_id=clean_actor,
        )
        self.task_logger.log(
            f"{event_type} {endpoint}",
            "reddedildi" if status == "denied" else "başarılı",
            f"{clean_reason or 'ok'} actor={clean_actor} ({remote_addr})",
            owner_id=clean_actor,
        )

    def log_security_auth_failure(self, *, endpoint: str, reason: str, remote_addr: str = "unknown") -> None:
        self.log_security_event(
            "security.auth_failed",
            endpoint=endpoint,
            reason=reason,
            actor="anonymous",
            remote_addr=remote_addr,
            status="denied",
        )

    def toggle_read_only(self, payload: dict[str, Any]) -> dict[str, Any]:
        enabled = bool(payload.get("enabled", True))
        reason = str(payload.get("reason", "UI güvenlik kontrolü")).strip()
        actor = str(payload.get("_verified_actor") or "local_owner").strip() or "local_owner"
        if enabled:
            res = self.emergency_stop.enable_read_only_mode(
                reason=reason,
                activated_by=actor,
                approval_gate=self.approval_gate,
                validation_gate=self.validation_gate,
            )
            self.pc_approvals.revoke_all()
            self.task_logger.log("security readonly on", "başarılı", reason)
            return {"status": "read_only_enabled", "revoked_approvals": res["revoked_approvals"]}
        confirm_user = bool(payload.get("confirm_user", False))
        self.emergency_stop.disable_read_only_mode(confirm_user=confirm_user, actor=actor)
        self.task_logger.log("security readonly off", "başarılı", f"user confirmed ({actor})")
        return {"status": "read_only_disabled"}

    def toggle_kill_switch(self, payload: dict[str, Any]) -> dict[str, Any]:
        enabled = bool(payload.get("enabled", True))
        reason = str(payload.get("reason", "UI acil durdurma")).strip()
        actor = str(payload.get("_verified_actor") or "local_owner").strip() or "local_owner"
        if enabled:
            res = self.emergency_stop.activate_kill_switch(
                reason=reason,
                activated_by=actor,
                approval_gate=self.approval_gate,
                validation_gate=self.validation_gate,
            )
            self.pc_approvals.revoke_all()
            self.task_logger.log("security kill-switch on", "başarılı", reason)
            return {"status": "kill_switch_active", "revoked_approvals": res["revoked_approvals"]}
        confirm_user = bool(payload.get("confirm_user", False))
        self.emergency_stop.reset_kill_switch(confirm_user=confirm_user, actor=actor)
        self.task_logger.log("security kill-switch off", "başarılı", f"user confirmed ({actor})")
        return {"status": "kill_switch_cleared"}

    def get_mobile_bridge_status(self) -> dict[str, Any]:
        return {
            "architecture_ready": True,
            "remote_control_enabled": self.mobile_control.remote_control_enabled,
            "pairing_enabled": False,
            "requires_explicit_user_approval_to_enable": True,
            "transport_policy": "127.0.0.1 local read-only preview only; remote sockets disabled",
            "approval_card_required_fields": list(APPROVAL_CARD_SCHEMA_FIELDS),
            "pending_approval_count": len(
                self.learning_engine.list_proposals(status="pending_approval", limit=50)
            ),
            "notice": (
                "Mobil uzaktan komut çalıştırma ve cihaz eşleştirme güvenlik gereği KAPALIDIR. "
                "Etkinleştirmek için açık kullanıcı onayı zorunludur."
            ),
        }

    # ------------------------------------------------------------------
    # Phase B/C — Intelligence, Providers, Cloud, Agents, Tools & Telemetry
    # ------------------------------------------------------------------
    def get_intelligence_status(self) -> dict[str, Any]:
        health: dict[str, Any] | None = None
        if not self.emergency_stop.is_kill_switch_active:
            try:
                snap = self._get_cached_health_snapshot()
                if snap is not None:
                    health = {
                        "snapshot": snap.to_dict(),
                        "display": snap.display_metrics(),
                        "read_only": True,
                        "risk_tier": "R0",
                    }
            except Exception:
                health = None
        providers = self.model_gateway.list_providers_status()
        last_route = self.model_gateway.get_last_routing_decision()
        durable = self.durable_tasks.list_tasks(limit=50)
        active_task = next((t for t in durable if t.get("state") in {"RUNNING", "VALIDATING", "ASSIGNED"}), None)
        rt_status = self.llama_runtime.status()
        llama_prov = next((p for p in providers if p.get("provider") == "llama_server"), None)
        llama_ready = bool(rt_status.get("healthy")) or bool(llama_prov and llama_prov.get("status") == "READY_LOCAL")
        llama_models = (llama_prov or {}).get("models") or []
        active_llama_model = (
            rt_status.get("active_model_alias")
            or (llama_models[0]["model_id"] if llama_models else None)
        )
        ready_gguf = None
        if not llama_ready:
            any_local_ready = any((not p.get("is_cloud")) and p.get("status") == "READY_LOCAL" for p in providers)
            if not any_local_ready:
                ready_gguf = self.select_best_local_gguf()

        if llama_ready and active_llama_model:
            offload_info = rt_status.get("offload") or {}
            active_summary = {
                "model": active_llama_model,
                "provider": "llama_server",
                "engine_label": "Gömülü llama-server",
                "location": "Yerel",
                "reason": offload_info.get("summary_tr") or "Gömülü llama-server üzerinde aktif",
                "hardware_sufficient": True,
                "hardware_assessment": offload_info.get("summary_tr") or "Gömülü llama-server aktif.",
                "cloud_recommended": False,
                "egress_permitted": False,
                "estimated_cost_usd": 0.0,
                "task_state": active_task.get("state") if active_task else (durable[0].get("state") if durable else "IDLE"),
            }
        elif last_route:
            active_summary = {
                "model": last_route.get("model"),
                "provider": last_route.get("provider"),
                "engine_label": "Gömülü llama-server" if last_route.get("provider") == "llama_server" else last_route.get("provider"),
                "location": "Bulut" if last_route.get("is_cloud") else "Yerel",
                "reason": last_route.get("reason"),
                "hardware_sufficient": last_route.get("hardware_sufficient", True),
                "hardware_assessment": last_route.get("hardware_assessment", ""),
                "cloud_recommended": last_route.get("cloud_recommended", False),
                "egress_permitted": last_route.get("egress_permitted", False),
                "estimated_cost_usd": last_route.get("cost_usd", 0.0),
                "task_state": active_task.get("state") if active_task else (durable[0].get("state") if durable else "IDLE"),
            }
        else:
            lm = next((p for p in providers if p.get("provider") == "lmstudio"), None)
            lm_models = (lm or {}).get("models") or []
            active_summary = {
                "model": lm_models[0]["model_id"] if lm_models else self.llm_client.model_name,
                "provider": "lmstudio",
                "engine_label": "LM Studio",
                "location": "Yerel",
                "reason": f"{self.privacy_policy.mode.value} modu varsayılanı",
                "hardware_sufficient": True,
                "hardware_assessment": "Henüz görev yönlendirilmedi.",
                "cloud_recommended": False,
                "egress_permitted": self.privacy_policy.mode != OperatingMode.LOCAL,
                "estimated_cost_usd": 0.0,
                "task_state": active_task.get("state") if active_task else "IDLE",
            }
        return {
            "operating_mode": self.privacy_policy.mode.value,
            "mode": self.privacy_policy.mode.value,
            "auto_routing_enabled": self.model_gateway.auto_routing_enabled,
            "platform": self.platform_adapter.capabilities().to_dict(),
            "local_runtime": self.platform_adapter.local_model_runtime_info(),
            "llama_runtime": rt_status,
            "auto_start": self.get_auto_start_status(),
            "ready_gguf_candidate": ready_gguf,
            "packaging_spec": self.platform_adapter.packaging_spec(),
            "providers": providers,
            "last_routing_decision": last_route,
            "routing_history": self.model_gateway.get_routing_history(limit=10),
            "active_model_summary": active_summary,
            "budget": self.budget_manager.get_summary(),
            "health": health,
            "data_classes": [
                "GENERAL",
                "NORMAL_PROJECT",
                "PRIVATE_USER",
                "SENSITIVE",
                "CREDENTIALS_AND_SECRETS",
            ],
            "privacy_audit_count": len(self.privacy_policy.get_audit_log()),
            "security": {
                "kill_switch_active": self.emergency_stop.is_kill_switch_active,
                "read_only_mode": self.emergency_stop.is_read_only_mode,
            },
            "durable_tasks_count": len(durable),
            "layered_memory_count": len(self.layered_memory.query(include_quarantined=True)),
        }

    def set_operating_mode(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("intelligence.set_mode", is_mutating=True)
        raw_mode = str(payload.get("mode", "LOCAL")).strip().upper()
        confirm_user = bool(payload.get("confirm_user", False))
        new_mode = self.privacy_policy.set_mode(OperatingMode(raw_mode), confirm_user=confirm_user)
        self.task_logger.log(f"intelligence mode {new_mode.value}", "başarılı", "UI")
        return {"operating_mode": new_mode.value}

    def set_auto_routing(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("intelligence.set_auto_routing", is_mutating=True)
        enabled = bool(payload.get("enabled", True))
        self.model_gateway.auto_routing_enabled = enabled
        self.task_logger.log(f"intelligence auto-routing {enabled}", "başarılı", "UI")
        return {"auto_routing_enabled": self.model_gateway.auto_routing_enabled}

    def get_providers_status(self) -> dict[str, Any]:
        return {
            "providers": self.model_gateway.list_providers_status(),
            "vault": self.secret_vault.status(),
        }

    def configure_provider_key(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("configure_provider_key", is_mutating=True)
        key_name = str(payload.get("key_name", "")).strip().lower()
        allowed_keys = {
            "openai_api_key",
            "anthropic_api_key",
            "gemini_api_key",
            "modal_token_id",
            "runpod_api_key",
            "lambda_api_key",
        }
        if key_name not in allowed_keys:
            raise ValueError(f"Unsupported provider key name: {key_name!r}")
        action = str(payload.get("action", "set")).strip().lower()
        if action == "delete":
            deleted = self.secret_vault.delete_secret(key_name)
            self.task_logger.log(f"provider key delete {key_name}", "başarılı", "vault")
            return {"key_name": key_name, "deleted": deleted, "status": "NOT_CONFIGURED"}
        val = str(payload.get("api_key", "")).strip()
        if not val:
            raise ValueError("api_key cannot be empty.")
        _reject_subscription_token(val)
        self.secret_vault.set_secret(key_name, val)
        self.task_logger.log(f"provider key set {key_name}", "başarılı", "vault")
        return {"key_name": key_name, "configured": True, "status": "CONFIGURED_NOT_LIVE_VERIFIED"}

    def configure_provider_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("configure_provider_settings", is_mutating=True)
        provider = str(payload.get("provider", "")).strip().lower()
        if not provider:
            raise ValueError("provider zorunludur.")
        enabled = payload.get("enabled")
        preferred_model = payload.get("preferred_model")
        allowed_tasks = _split_str_list(payload["allowed_task_types"]) if "allowed_task_types" in payload else None
        allowed_dc = _split_str_list(payload["allowed_data_classes"]) if "allowed_data_classes" in payload else None
        cfg = self.model_gateway.set_provider_preferences(
            provider,
            enabled=bool(enabled) if enabled is not None else None,
            preferred_model=str(preferred_model) if preferred_model is not None else None,
            allowed_task_types=allowed_tasks,
            allowed_data_classes=allowed_dc,
        )
        self.task_logger.log(f"provider config {provider}", "başarılı", f"enabled={cfg['enabled']}")
        return {"provider": provider, "config": cfg}

    def update_cloud_budget(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("update_cloud_budget", is_mutating=True)
        limits = self.budget_manager.update_limits(
            daily_limit_usd=payload.get("daily_limit_usd"),
            monthly_limit_usd=payload.get("monthly_limit_usd"),
            provider_limits_usd=payload.get("provider_limits_usd"),
            confirm_user=bool(payload.get("confirm_user", False)),
        )
        self.task_logger.log("cloud budget update", "başarılı", f"daily={limits.daily_limit_usd}")
        return {"limits": limits.to_dict(), "summary": self.budget_manager.get_summary()}

    def get_agents_status(self, *, owner_id: str | None = None) -> dict[str, Any]:
        if owner_id is not None:
            owned_ids = self._owned_task_ids(owner_id)
            msgs = [
                m
                for m in self.agent_orchestrator.get_messages(limit=200)
                if (m.get("context") or {}).get("owner_id") == owner_id or m.get("task_id") in owned_ids
            ][-30:]
            durable = self.durable_tasks.list_tasks(limit=25, owner_id=owner_id)
            locks = [lk for lk in self.durable_tasks.list_file_locks() if lk.get("task_id") in owned_ids]
            handoffs = [
                ho
                for ho in self.agent_orchestrator.get_handoff_log()
                if ho.get("owner_id") == owner_id or ho.get("task_id") in owned_ids
            ][-20:]
        else:
            msgs = self.orchestrator_messages_snapshot()
            durable = self.durable_tasks.list_tasks(limit=25)
            locks = self.durable_tasks.list_file_locks()
            handoffs = self.agent_orchestrator.get_handoff_log()[-20:]
        return {
            "primary_agents": self.agent_registry.list_primary_agents(),
            "agents": self.agent_registry.list_agents(include_legacy=True),
            "scheduler": self.adaptive_scheduler.status_snapshot(),
            "messages": msgs,
            "proactive_hooks": self.three_agent_coordinator.list_proactive_rules(),
            "durable_tasks": durable,
            "file_locks": locks,
            "handoffs": handoffs,
        }

    def orchestrator_messages_snapshot(self) -> list[dict[str, Any]]:
        return self.agent_orchestrator.get_messages(limit=30)

    def get_three_agent_status(self, *, owner_id: str | None = None) -> dict[str, Any]:
        msgs = self.agent_orchestrator.get_messages(limit=30)
        if owner_id is not None:
            msgs = [
                m
                for m in msgs
                if (m.get("context") or {}).get("owner_id") == owner_id
            ]
        return {
            "agents": self.agent_registry.list_primary_agents(),
            "scheduler": self.adaptive_scheduler.status_snapshot(),
            "messages": msgs,
            "proactive_hooks": self.three_agent_coordinator.list_proactive_rules(),
            "operating_mode": self.privacy_policy.mode.value,
            "providers": self.model_gateway.list_providers_status(),
            "tool_audit_log": self.agent_tools.get_audit_log(limit=30, owner_id=owner_id),
        }

    def execute_three_agent_workflow(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.three_agent_coordinator.execute(
            str(payload.get("goal") or ""),
            target_agent=str(payload.get("target_agent") or "auto"),
            project_key=str(payload.get("project_key") or "reyai_local"),
            task_type=str(payload.get("task_type") or "general"),
            parallel=bool(payload.get("parallel", True)),
            stream=bool(payload.get("stream", False)),
            preferred_provider=payload.get("preferred_provider"),
            preferred_model=payload.get("preferred_model"),
            max_tokens=int(payload.get("max_tokens") or 512),
            latency_target=payload.get("latency_target"),
            idempotency_key=str(payload.get("idempotency_key") or ""),
            workspace_dir=payload.get("workspace_dir"),
            research_query=payload.get("research_query"),
            allow_web_research=bool(payload.get("allow_web_research", False)),
            source_url=payload.get("source_url"),
            code_edit=payload.get("code_edit") if isinstance(payload.get("code_edit"), dict) else None,
            run_tests=bool(payload.get("run_tests", False)),
            test_target=payload.get("test_target"),
            owner_id=str(payload.get("_verified_actor") or "local_owner"),
            knowledge_scope=payload.get("knowledge_scope"),
        )

    def set_scheduler_profile(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw_profile = str(payload.get("profile") or "AUTO").strip().upper()
        prof = self.adaptive_scheduler.set_profile(raw_profile)
        self.task_logger.log(f"scheduler profile {prof.value}", "başarılı", "UI")
        return {"profile": prof.value, "scheduler": self.adaptive_scheduler.status_snapshot()}

    def get_tools_status(self, *, owner_id: str | None = None) -> dict[str, Any]:
        return {
            "tools": self.tool_registry.list_tools(),
            "chat_tools": self.get_chat_tool_definitions(),
            "pc_control": self.get_pc_control_status(),
            "pending_pc_approvals": self.pc_approvals.list_for_owner(owner_id) if owner_id else [],
            "os_sandbox": probe_os_sandbox_capabilities(),
            "computer_use": self.computer_use.status(),
            "tool_audit_log": self.agent_tools.get_audit_log(limit=30, owner_id=owner_id),
        }

    def get_telemetry_summary(self) -> dict[str, Any]:
        return self.telemetry.summary(limit=25)



def create_reyai_ui_server(
    *,
    host: str = "127.0.0.1",
    port: int = DEFAULT_PORT,
    backend: ReyaiUIBackend | None = None,
    ui_dir: Path | None = None,
) -> ReyaiHTTPServer:
    """Create a hardened local-only REYAI Web/PWA server."""
    clean_host = host.strip().lower()
    if clean_host not in ALLOWED_BIND_HOSTS:
        raise ValueError(
            f"Güvenlik reddi: '{host}' izinli değil. REYAI UI yalnız 127.0.0.1/localhost üzerinde çalışabilir."
        )
    eff_backend = backend or ReyaiUIBackend()
    eff_ui_dir = (ui_dir or (eff_backend.repo_root / "ui")).resolve()
    return ReyaiHTTPServer((clean_host, int(port)), eff_backend, eff_ui_dir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="REYAI Yerel Web/PWA Sunucusu (127.0.0.1)")
    parser.add_argument("--host", default="127.0.0.1", help="Yalnızca 127.0.0.1 veya localhost")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Dinlenecek yerel port")
    parser.add_argument("--no-auto-model", action="store_true", help="Açılışta gömülü llama-server otomatik hazırlığını atla")
    args = parser.parse_args(argv)

    server = create_reyai_ui_server(host=args.host, port=args.port)
    actual_port = server.server_address[1]
    if not args.no_auto_model:
        try:
            server.backend.ensure_default_local_model_ready(background=True)
        except Exception:
            pass
    print(f"REYAI Web/PWA hazir: http://{args.host}:{actual_port}/ (Yerel otomatik oturum aktif)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.backend.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

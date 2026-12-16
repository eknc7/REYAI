from __future__ import annotations

from pathlib import Path

import pytest

from budget_manager import BudgetLimits, BudgetManager
from data_governance import DataProvenance, SensitivityLevel, TrustLevel, utc_now_iso
from emergency_stop import EmergencyStopController
from llm_interface import MockLLMClient
from model_gateway import (
    LMStudioAdapter,
    ModelGateway,
    ModelRequest,
    OpenAIResponsesAdapter,
    ProviderError,
)
from pc_health_readonly import PCHealthSnapshot
from platform_adapter import SecretVault
from privacy_policy import DataClass, EgressConsent, OperatingMode, PrivacyPolicyEngine
from resource_manager import ResourceRoutingPolicy


def _snap(*, ram_avail_mb: float, vram_total_mb: float, vram_used_mb: float, cpu_pct: float = 20.0) -> PCHealthSnapshot:
    return PCHealthSnapshot(
        cpu_percent=cpu_pct,
        ram_used_percent=35.0,
        ram_available_mb=ram_avail_mb,
        disk_path=".",
        disk_free_percent=40.0,
        disk_free_gb=100.0,
        gpu_name="Test GPU",
        gpu_vram_used_mb=vram_used_mb,
        gpu_vram_total_mb=vram_total_mb,
        lm_studio_process_detected=True,
        loaded_models=("qwen/qwen3.5-4b", "qwen2.5-coder-7b-instruct"),
        model_load_status="yüklü",
        recent_error_count=0,
        recommendations=(),
        provenance=DataProvenance(
            source="test_hw",
            created_at=utc_now_iso(),
            trust_level=TrustLevel.TOOL_OUTPUT,
            sensitivity=SensitivityLevel.INTERNAL,
            owner="user",
        ),
        cpu_cores=8,
        gpu_utilization_percent=10.0,
    )


def test_hardware_aware_model_selection_and_local_constraint(tmp_path: Path) -> None:
    privacy = PrivacyPolicyEngine(OperatingMode.LOCAL)
    budget = BudgetManager(tmp_path / "b.sqlite", limits=BudgetLimits(daily_limit_usd=5.0, monthly_limit_usd=50.0))
    estop = EmergencyStopController()
    vault = SecretVault(in_memory_only=True)
    vault.set_secret("openai_api_key", "sk-proj-test-key-1234567890abcdef")

    state = {"snap": _snap(ram_avail_mb=20000.0, vram_total_mb=8188.0, vram_used_mb=900.0)}
    gw = ModelGateway(
        privacy_policy=privacy,
        budget_manager=budget,
        emergency_stop=estop,
        hardware_snapshot_provider=lambda: state["snap"],
        resource_policy=ResourceRoutingPolicy(),
        settings_path=tmp_path / "provider_settings.json",
    )
    try:
        gw.register_provider(LMStudioAdapter(llm_client=MockLLMClient(default_response="ok")))
        gw.register_provider(
            OpenAIResponsesAdapter(vault=vault, transport=lambda u, h, p, t: (200, {}, '{"output_text":"cloud_ok"}'))
        )

        # Simple/fast task picks lighter 4B model
        d_fast = gw.route(ModelRequest(task_id="t1", prompt="selam", task_type="simple", latency_target="fast"))
        assert d_fast.provider == "lmstudio"
        assert "4b" in d_fast.model
        assert d_fast.hardware_sufficient is True

        # Coding task picks 7B model when VRAM allows (~7.2 GB free >= 5.1 GB)
        d_code = gw.route(ModelRequest(task_id="t2", prompt="def foo(): pass", task_type="coding"))
        assert d_code.provider == "lmstudio"
        assert "7b" in d_code.model

        # Insufficient VRAM (< 4.4 GB free) + LOCAL mode -> MUST NOT offload to cloud!
        state["snap"] = _snap(ram_avail_mb=20000.0, vram_total_mb=8188.0, vram_used_mb=7200.0)
        with pytest.raises(ProviderError) as exc_local:
            gw.route(ModelRequest(task_id="t3", prompt="hello", task_type="general"))
        assert exc_local.value.error_kind == "resource_constrained"

        # Switch to HYBRID with GENERAL data + explicit consent -> recommends cloud cleanly
        privacy.set_mode(OperatingMode.HYBRID, confirm_user=True)
        consent = privacy.issue_consent(
            task_id="t4",
            provider="openai",
            data_class=DataClass.GENERAL,
            ttl_seconds=60.0,
        )
        d_hyb = gw.route(ModelRequest(task_id="t4", prompt="hello", task_type="general", data_class=DataClass.GENERAL), consent=consent)
        assert d_hyb.provider == "openai"
        assert d_hyb.cloud_recommended is True
        assert d_hyb.egress_permitted is True
    finally:
        budget.close()


def test_provider_settings_persistence_and_category_separation(tmp_path: Path) -> None:
    privacy = PrivacyPolicyEngine(OperatingMode.HYBRID)
    budget = BudgetManager(tmp_path / "b2.sqlite")
    estop = EmergencyStopController()
    vault = SecretVault(in_memory_only=True)
    vault.set_secret("openai_api_key", "sk-proj-test-key-1234567890abcdef")
    settings_file = tmp_path / "provider_settings.json"

    gw = ModelGateway(
        privacy_policy=privacy,
        budget_manager=budget,
        emergency_stop=estop,
        settings_path=settings_file,
    )
    try:
        gw.register_provider(LMStudioAdapter(llm_client=MockLLMClient(default_response="local")))
        gw.register_provider(
            OpenAIResponsesAdapter(vault=vault, transport=lambda u, h, p, t: (200, {}, '{"output_text":"cloud"}'))
        )

        # Disable OpenAI -> HYBRID routes locally and rejects preferred openai
        gw.set_provider_preferences("openai", enabled=False)
        with pytest.raises(PermissionError):
            gw.route(ModelRequest(task_id="t5", prompt="hi", preferred_provider="openai"))

        statuses = {p["provider"]: p for p in gw.list_providers_status()}
        assert statuses["lmstudio"]["category"] == "local_llm"
        assert statuses["openai"]["category"] == "cloud_llm"
        assert statuses["openai"]["enabled"] is False
        assert settings_file.exists()

        # Reload into new gateway instance -> persisted disabled state survives
        gw2 = ModelGateway(
            privacy_policy=privacy,
            budget_manager=budget,
            emergency_stop=estop,
            settings_path=settings_file,
        )
        assert gw2.get_provider_config("openai")["enabled"] is False
    finally:
        budget.close()

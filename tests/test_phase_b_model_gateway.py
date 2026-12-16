from __future__ import annotations

import json
from pathlib import Path

import pytest

from budget_manager import BudgetLimits, BudgetManager
from emergency_stop import EmergencyStopController, EmergencyStopError
from llm_interface import MockLLMClient
from model_gateway import (
    AnthropicAdapter,
    GeminiAdapter,
    LMStudioAdapter,
    ModelGateway,
    ModelRequest,
    OpenAIResponsesAdapter,
    ProviderError,
    ProviderStatus,
)
from platform_adapter import SecretVault
from privacy_policy import DataClass, EgressConsent, OperatingMode, PrivacyPolicyEngine


def _make_gateway(tmp_path: Path) -> tuple[ModelGateway, SecretVault, PrivacyPolicyEngine, EmergencyStopController]:
    vault = SecretVault(in_memory_only=True)
    privacy = PrivacyPolicyEngine(OperatingMode.LOCAL)
    budget = BudgetManager(tmp_path / "budget.sqlite", limits=BudgetLimits(daily_limit_usd=5.0, monthly_limit_usd=50.0))
    estop = EmergencyStopController()
    gw = ModelGateway(privacy_policy=privacy, budget_manager=budget, emergency_stop=estop)
    return gw, vault, privacy, estop


def test_openai_responses_sse_and_tool_calling(tmp_path: Path) -> None:
    gw, vault, privacy, _ = _make_gateway(tmp_path)
    vault.set_secret("openai_api_key", "sk-test-openai-valid-1234567890")

    sse_body = "\n".join(
        [
            'data: {"type":"response.output_text.delta","delta":"Hello "}',
            'data: {"type":"response.output_text.delta","delta":"REYAI"}',
            'data: {"type":"response.output_item.added","item":{"id":"it1","call_id":"call_1","type":"function_call","name":"get_status"}}',
            'data: {"type":"response.function_call_arguments.delta","item_id":"it1","delta":"{\\"scope\\":\\"local\\"}"}',
            'data: {"type":"response.completed","response":{"usage":{"input_tokens":100,"output_tokens":20,"total_tokens":120}}}',
            "data: [DONE]",
        ]
    )
    adapter = OpenAIResponsesAdapter(vault=vault, transport=lambda u, h, p, t: (200, {}, sse_body))
    assert adapter.status() == ProviderStatus.CONFIGURED_NOT_LIVE_VERIFIED
    gw.register_provider(adapter)
    privacy.set_mode(OperatingMode.HYBRID, confirm_user=True)

    resp = gw.generate(
        ModelRequest(
            task_id="t-sse",
            prompt="Check status",
            task_type="simple",
            data_class=DataClass.GENERAL,
            preferred_provider="openai",
            stream=True,
        )
    )
    assert resp.text == "Hello REYAI"
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "get_status"
    assert resp.tool_calls[0].arguments == {"scope": "local"}
    assert resp.total_tokens == 120
    assert resp.live_verified is False  # Mock transport must never claim live_verified


def test_anthropic_and_gemini_adapters_and_error_taxonomy(tmp_path: Path) -> None:
    gw, vault, privacy, _ = _make_gateway(tmp_path)
    vault.set_secret("anthropic_api_key", "sk-ant-valid-key-1234567890")
    vault.set_secret("gemini_api_key", "AIza-valid-test-key-1234567890")

    anth_body = json.dumps(
        {
            "content": [{"type": "text", "text": "Claude OK"}],
            "usage": {"input_tokens": 50, "output_tokens": 10},
        }
    )
    gem_body = json.dumps(
        {
            "candidates": [{"content": {"parts": [{"text": "Gemini OK"}]}}],
            "usageMetadata": {"promptTokenCount": 40, "candidatesTokenCount": 15, "totalTokenCount": 55},
        }
    )
    gw.register_provider(AnthropicAdapter(vault=vault, transport=lambda u, h, p, t: (200, {}, anth_body)))
    gw.register_provider(GeminiAdapter(vault=vault, transport=lambda u, h, p, t: (200, {}, gem_body)))
    privacy.set_mode(OperatingMode.HYBRID, confirm_user=True)

    r_anth = gw.generate(ModelRequest(task_id="t1", prompt="Hi", data_class=DataClass.GENERAL, preferred_provider="anthropic"))
    r_gem = gw.generate(ModelRequest(task_id="t2", prompt="Hi", data_class=DataClass.GENERAL, preferred_provider="gemini"))
    assert r_anth.text == "Claude OK"
    assert r_gem.text == "Gemini OK"

    # Rate limit -> ProviderError(error_kind="rate_limit")
    bad_gem = GeminiAdapter(vault=vault, transport=lambda u, h, p, t: (429, {}, "rate limit"))
    with pytest.raises(ProviderError) as exc_info:
        bad_gem.invoke(ModelRequest(task_id="t3", prompt="Hi"), model="gemini-2.5-flash")
    assert exc_info.value.error_kind == "rate_limit"


def test_fallback_never_leaks_sensitive_data_and_emergency_stop_blocks(tmp_path: Path) -> None:
    gw, vault, privacy, estop = _make_gateway(tmp_path)
    vault.set_secret("openai_api_key", "sk-test-valid-1234567890")
    gw.register_provider(LMStudioAdapter(llm_client=MockLLMClient(default_response="Local OK"), available=False))
    gw.register_provider(OpenAIResponsesAdapter(vault=vault, transport=lambda u, h, p, t: (200, {}, '{"output_text":"Cloud"}')))
    privacy.set_mode(OperatingMode.HYBRID, confirm_user=True)

    # Sensitive data with no consent: local unavailable, cloud fallback MUST NOT receive data
    with pytest.raises(ProviderError):
        gw.generate(
            ModelRequest(task_id="t-sec", prompt="secret patient data", data_class=DataClass.SENSITIVE),
            fallback_providers=("openai",),
        )

    # With explicit scoped consent, cloud works
    consent = EgressConsent.issue(task_id="t-sec", provider="openai", data_class=DataClass.SENSITIVE)
    resp = gw.generate(
        ModelRequest(task_id="t-sec", prompt="secret patient data", data_class=DataClass.SENSITIVE, preferred_provider="openai"),
        consent=consent,
    )
    assert resp.text == "Cloud"

    # Emergency stop blocks generation
    estop.activate_kill_switch(reason="test halt")
    with pytest.raises(EmergencyStopError):
        gw.generate(ModelRequest(task_id="t-halt", prompt="hello", data_class=DataClass.GENERAL))


def test_subscription_token_rejected(tmp_path: Path) -> None:
    vault = SecretVault(in_memory_only=True)
    vault.set_secret("openai_api_key", "chatgpt_plus_session_cookie_fake")
    adapter = OpenAIResponsesAdapter(vault=vault, transport=lambda u, h, p, t: (200, {}, "{}"))
    with pytest.raises(ProviderError) as exc_info:
        adapter.invoke(ModelRequest(task_id="t1", prompt="hi"), model="gpt-4o-mini")
    assert exc_info.value.error_kind == "auth"

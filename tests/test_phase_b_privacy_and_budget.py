from __future__ import annotations

from pathlib import Path

import pytest

from budget_manager import BudgetExceededError, BudgetLimits, BudgetManager
from data_governance import SecretLeakError
from privacy_policy import DataClass, EgressConsent, OperatingMode, PrivacyPolicyEngine


def test_privacy_policy_modes_and_secret_blocking() -> None:
    engine = PrivacyPolicyEngine(OperatingMode.LOCAL)
    assert engine.mode == OperatingMode.LOCAL

    # Cannot switch to HYBRID without confirm_user=True
    with pytest.raises(PermissionError):
        engine.set_mode(OperatingMode.HYBRID, confirm_user=False)

    # LOCAL mode blocks cloud egress
    dec_local = engine.evaluate_egress(
        task_id="t1", provider="openai", is_cloud=True, data_class=DataClass.GENERAL
    )
    assert dec_local.allowed is False

    # Unknown data classifies fail-closed as SENSITIVE
    assert engine.classify_data("müşteri bilgisi") == DataClass.SENSITIVE
    assert engine.classify_data("api_key = sk-1234567890abcdefghijklmnop") == DataClass.CREDENTIALS_AND_SECRETS

    # CREDENTIALS_AND_SECRETS blocked everywhere
    with pytest.raises(SecretLeakError):
        engine.evaluate_egress(
            task_id="t1",
            provider="lmstudio",
            is_cloud=False,
            data_class=DataClass.CREDENTIALS_AND_SECRETS,
        )

    # HYBRID mode requires scoped consent for SENSITIVE
    engine.set_mode(OperatingMode.HYBRID, confirm_user=True)
    dec_no_consent = engine.evaluate_egress(
        task_id="t1", provider="openai", is_cloud=True, data_class=DataClass.SENSITIVE
    )
    assert dec_no_consent.allowed is False

    consent = EgressConsent.issue(task_id="t1", provider="openai", data_class=DataClass.SENSITIVE)
    dec_ok = engine.evaluate_egress(
        task_id="t1", provider="openai", is_cloud=True, data_class=DataClass.SENSITIVE, consent=consent
    )
    assert dec_ok.allowed is True

    # Consent does NOT carry over to another task or provider
    dec_wrong_provider = engine.evaluate_egress(
        task_id="t1", provider="anthropic", is_cloud=True, data_class=DataClass.SENSITIVE, consent=consent
    )
    assert dec_wrong_provider.allowed is False

    # PII redaction before cloud transfer
    sanitized, preview = engine.prepare_cloud_payload(
        "Contact user@example.com for details",
        task_id="t1",
        target_provider="openai",
        data_class=DataClass.NORMAL_PROJECT,
    )
    assert "[EMAIL_REDACTED]" in sanitized
    assert preview.pii_redacted_count == 1


def test_budget_manager_hard_limits(tmp_path: Path) -> None:
    bm = BudgetManager(
        tmp_path / "budget.sqlite",
        limits=BudgetLimits(daily_limit_usd=1.0, monthly_limit_usd=5.0, provider_limits_usd={"openai": 0.75}),
    )
    try:
        bm.check_budget(provider="openai", estimated_cost_usd=0.50)
        bm.record_spend(
            task_id="t1",
            category="model",
            provider="openai",
            model_or_resource="gpt-4o",
            estimated_cost_usd=0.50,
            actual_cost_usd=0.50,
            cost_source="actual",
            tokens_in=1000,
            tokens_out=500,
        )
        # Exceeds provider cap (0.50 + 0.30 > 0.75)
        with pytest.raises(BudgetExceededError):
            bm.check_budget(provider="openai", estimated_cost_usd=0.30)

        # Raising limits requires confirm_user=True
        with pytest.raises(PermissionError):
            bm.update_limits(daily_limit_usd=10.0, confirm_user=False)

        bm.update_limits(daily_limit_usd=10.0, confirm_user=True)
        summary = bm.get_summary()
        assert summary["daily_spend_usd"] == pytest.approx(0.5)
        assert summary["limits"]["daily_limit_usd"] == pytest.approx(10.0)
    finally:
        bm.close()

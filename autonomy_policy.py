"""Faz G (G0–G4) kısıtlı otonomi politika motoru, bütçe sınırları ve değişmez güvenlik kapıları.

Master Plan §8 sözleşmeleri:
- G0: Sohbet ve salt-okunur gözlem.
- G1: Taslak, plan, kaynaklı rapor (yan etkisiz).
- G2: Önceden tanımlı R0/R1 rutinleri, görünür audit (R2+ yasak/onaylı).
- G3: Çok adımlı görev; R2+ her adımda açık onay + R2 kod yazımında zorunlu ValidationGate.
- G4: Sürekli izleme/öneri; dış etki (R4/R5) yine ayrı açık onaylıdır.
- Bütçe (adım, süre, araç/ağ çağrısı, retry, insan müdahalesi eşiği), kill switch ve
  Production Gate durumu fail-closed zorlanır.
- ApprovalGate veya otonomi seviyesi hiçbir koşulda ValidationGate yerine geçemez.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from emergency_stop import EmergencyStopController, EmergencyStopError


class AutonomyLevel(str, Enum):
    G0 = "G0"
    G1 = "G1"
    G2 = "G2"
    G3 = "G3"
    G4 = "G4"


class RiskTier(str, Enum):
    R0 = "R0"  # Salt-okunur gözlem / sohbet
    R1 = "R1"  # Taslak / plan / öneri raporu (yan etkisiz)
    R2 = "R2"  # İzinli yerel workspace dosya değişikliği (ValidationGate + ApprovalGate zorunlu)
    R3 = "R3"  # Yüksek etkili yerel sistem / süreç işlemi
    R4 = "R4"  # Dış etki: e-posta gönderme, takvim/issue/PR oluşturma, commit/push
    R5 = "R5"  # Yıkıcı / geri dönüşü zor eylem: kalıcı silme, merge, branch silme, sistem ayarı


@dataclass(frozen=True)
class AutonomyBudget:
    """Master Plan §8 zorunlu otonomi yürütme bütçesi."""

    max_steps: int = 12
    max_duration_seconds: float = 120.0
    max_tool_calls: int = 20
    max_network_calls: int = 0  # Varsayılan ağ kapalı (fail-closed)
    max_retries: int = 2
    human_intervention_error_threshold: int = 2

    def __post_init__(self) -> None:
        if self.max_steps <= 0 or self.max_duration_seconds <= 0 or self.max_tool_calls <= 0:
            raise ValueError("AutonomyBudget pozitif adım, süre ve araç limiti gerektirir.")
        if self.max_network_calls < 0 or self.max_retries < 0 or self.human_intervention_error_threshold <= 0:
            raise ValueError("AutonomyBudget sınırları geçersiz.")


@dataclass(frozen=True)
class AutonomyUsage:
    """Mevcut görev yürütmesinin anlık bütçe tüketimi."""

    steps_used: int = 0
    elapsed_seconds: float = 0.0
    tool_calls_used: int = 0
    network_calls_used: int = 0
    retries_used: int = 0
    consecutive_errors: int = 0


@dataclass(frozen=True)
class AutonomyPolicyDecision:
    """Politika motorunun tek bir eylem isteği için verdiği deterministik karar."""

    allowed: bool
    requires_explicit_user_approval: bool
    requires_double_confirmation: bool
    requires_validation_gate: bool
    escalate_to_human: bool
    reason: str
    effective_level: AutonomyLevel
    risk_tier: RiskTier

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "requires_explicit_user_approval": self.requires_explicit_user_approval,
            "requires_double_confirmation": self.requires_double_confirmation,
            "requires_validation_gate": self.requires_validation_gate,
            "escalate_to_human": self.escalate_to_human,
            "reason": self.reason,
            "effective_level": self.effective_level.value,
            "risk_tier": self.risk_tier.value,
        }


class RestrictedAutonomyPolicyEngine:
    """Master Plan §8 G0–G4 kısıtlı otonomi değerlendiricisi (fail-closed)."""

    def __init__(
        self,
        *,
        level: AutonomyLevel = AutonomyLevel.G0,
        budget: AutonomyBudget | None = None,
        emergency_stop: EmergencyStopController | None = None,
        production_gate_ready: bool = False,
    ) -> None:
        self.level = level
        self.budget = budget or AutonomyBudget()
        self.emergency_stop = emergency_stop or EmergencyStopController()
        self.production_gate_ready = bool(production_gate_ready)

    def evaluate_action(
        self,
        *,
        action_name: str,
        risk_tier: RiskTier,
        usage: AutonomyUsage | None = None,
        is_code_or_file_write: bool = False,
        is_external_side_effect: bool = False,
        uses_network: bool = False,
        validation_gate_passed: bool = False,
        user_explicitly_approved: bool = False,
        user_double_confirmed: bool = False,
    ) -> AutonomyPolicyDecision:
        """Verilen eylemi kill-switch, bütçe, G0..G4 seviyesi, ValidationGate ve onay kurallarına göre değerlendirir."""
        cur = usage or AutonomyUsage()
        is_mutating = risk_tier not in {RiskTier.R0, RiskTier.R1} or is_code_or_file_write or is_external_side_effect

        # 1. Global kill switch ve salt-okunur mod her zaman en üst önceliktedir
        try:
            self.emergency_stop.assert_tool_allowed(action_name, is_mutating=is_mutating)
        except EmergencyStopError as exc:
            return AutonomyPolicyDecision(
                allowed=False,
                requires_explicit_user_approval=True,
                requires_double_confirmation=risk_tier == RiskTier.R5,
                requires_validation_gate=is_code_or_file_write,
                escalate_to_human=True,
                reason=str(exc),
                effective_level=self.level,
                risk_tier=risk_tier,
            )

        # 2. Bütçe ve insan müdahalesi eşiği kontrolü
        if cur.steps_used >= self.budget.max_steps:
            return self._deny(risk_tier, is_code_or_file_write, "Adım bütçesi tükendi; insan müdahalesi gerekir.", escalate=True)
        if cur.elapsed_seconds >= self.budget.max_duration_seconds:
            return self._deny(risk_tier, is_code_or_file_write, "Süre bütçesi aşıldı; insan müdahalesi gerekir.", escalate=True)
        if cur.tool_calls_used >= self.budget.max_tool_calls:
            return self._deny(risk_tier, is_code_or_file_write, "Araç çağrı bütçesi tükendi; insan müdahalesi gerekir.", escalate=True)
        if cur.retries_used > self.budget.max_retries:
            return self._deny(risk_tier, is_code_or_file_write, "Yeniden deneme (retry) limiti aşıldı.", escalate=True)
        if cur.consecutive_errors >= self.budget.human_intervention_error_threshold:
            return self._deny(risk_tier, is_code_or_file_write, "Ardışık hata eşiği aşıldı; insan müdahalesi zorunlu.", escalate=True)
        if uses_network and (cur.network_calls_used + 1 > self.budget.max_network_calls):
            return self._deny(risk_tier, is_code_or_file_write, "Ağ bütçesi kapalı veya aşıldı (fail-closed).", escalate=True)

        # 3. Dış etki / Production Gate fail-closed sınırı
        if is_external_side_effect and not self.production_gate_ready:
            return self._deny(
                risk_tier,
                is_code_or_file_write,
                "Production Gate NOT READY iken otonom/dış etki eylemleri kapalıdır.",
                escalate=True,
            )

        # 4. G0..G4 seviye izin matrisi
        if self.level == AutonomyLevel.G0 and risk_tier != RiskTier.R0:
            return self._deny(risk_tier, is_code_or_file_write, "G0 yalnızca R0 salt-okunur gözlem ve sohbete izin verir.")
        if self.level == AutonomyLevel.G1 and risk_tier not in {RiskTier.R0, RiskTier.R1}:
            return self._deny(risk_tier, is_code_or_file_write, "G1 yalnızca R0/R1 taslak ve kaynaklı rapor üretimine izin verir.")
        if self.level == AutonomyLevel.G2 and risk_tier not in {RiskTier.R0, RiskTier.R1}:
            return self._deny(risk_tier, is_code_or_file_write, "G2 yalnızca önceden tanımlı R0/R1 rutinlerine izin verir.")

        # 5. Kod/dosya yazma için ValidationGate zorunluluğu (onay asla validation yerine geçmez!)
        if is_code_or_file_write and not validation_gate_passed:
            return self._deny(
                risk_tier,
                True,
                "Güvenlik reddi: Kullanıcı onayı veya otonomi seviyesi ValidationGate yerine geçemez.",
                escalate=True,
            )

        # 6. R2+ ve her dış etki için (G4 dahil!) açık kullanıcı onayı zorunludur
        needs_approval = is_mutating or risk_tier in {RiskTier.R2, RiskTier.R3, RiskTier.R4, RiskTier.R5} or is_external_side_effect
        needs_double = risk_tier == RiskTier.R5

        if needs_approval and not user_explicitly_approved:
            return AutonomyPolicyDecision(
                allowed=False,
                requires_explicit_user_approval=True,
                requires_double_confirmation=needs_double,
                requires_validation_gate=is_code_or_file_write,
                escalate_to_human=True,
                reason=f"{risk_tier.value} eylemi ({action_name}) için açık kullanıcı onayı zorunludur.",
                effective_level=self.level,
                risk_tier=risk_tier,
            )
        if needs_double and not user_double_confirmed:
            return AutonomyPolicyDecision(
                allowed=False,
                requires_explicit_user_approval=True,
                requires_double_confirmation=True,
                requires_validation_gate=is_code_or_file_write,
                escalate_to_human=True,
                reason=f"R5 yüksek riskli eylemi ({action_name}) için çift kullanıcı onayı zorunludur.",
                effective_level=self.level,
                risk_tier=risk_tier,
            )

        return AutonomyPolicyDecision(
            allowed=True,
            requires_explicit_user_approval=needs_approval,
            requires_double_confirmation=needs_double,
            requires_validation_gate=is_code_or_file_write,
            escalate_to_human=False,
            reason="Politika, bütçe, doğrulama ve onay koşulları karşılandı.",
            effective_level=self.level,
            risk_tier=risk_tier,
        )

    def _deny(
        self,
        risk_tier: RiskTier,
        needs_val: bool,
        reason: str,
        *,
        escalate: bool = False,
    ) -> AutonomyPolicyDecision:
        return AutonomyPolicyDecision(
            allowed=False,
            requires_explicit_user_approval=risk_tier not in {RiskTier.R0, RiskTier.R1},
            requires_double_confirmation=risk_tier == RiskTier.R5,
            requires_validation_gate=needs_val,
            escalate_to_human=escalate,
            reason=reason,
            effective_level=self.level,
            risk_tier=risk_tier,
        )

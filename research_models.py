"""Faz C (C1–C3) yerel altyapı: Kaynaklı araştırma şeması, ağ/egress politikası ve fikir değerlendirme.

Master Plan §4 sözleşmeleri:
- Ağ erişimi yapmaz; yalnızca yerel veri modelleri, şema doğrulaması ve rapor üretimi sağlar.
- C1: Her iddia source, tarih, güven seviyesi ve doğrulama durumu taşır; alıntılar DATA_ONLY zarfındadır.
- C2: Ağ varsayılan kapalıdır; alan adı allowlist + bütçe gerekir; araştırma ajanı form gönderemez,
  giriş yapamaz veya veri yükleyemez.
- C3: Fikir değerlendirme problem, kullanıcı, kanıt, rakip, gelir modeli, MVP, teknik/hukuk/etik risk,
  maliyet, ilk müşteri kanalı, 7 günlük deney ve karar (yap/beklet/reddet) alanlarını zorlar.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from data_governance import (
    DataProvenance,
    SensitivityLevel,
    UntrustedContent,
    assert_no_forbidden_secrets,
)
from emergency_stop import EmergencyStopController
from permissions import AccessDeniedError

VerificationStatus = Literal["verified", "corroborated", "unverified", "contradicted"]
IdeaDecision = Literal["yap", "beklet", "reddet"]

_VALID_VERIFICATION_STATUSES = frozenset({"verified", "corroborated", "unverified", "contradicted"})
_VALID_IDEA_DECISIONS = frozenset({"yap", "beklet", "reddet"})


class EgressDeniedError(AccessDeniedError):
    """Ağ politikası yokken, kapalıyken veya bütçe/allowlist dışındayken fail-closed fırlatılır."""


@dataclass(frozen=True)
class EgressPolicy:
    """Faz C2 ağ ve indirme güvenlik politikası — varsayılan fail-closed (ağ kapalı)."""

    network_enabled: bool = False
    allowed_domains: tuple[str, ...] = ()
    purpose: str = ""
    max_requests: int = 0
    max_bytes: int = 0
    timeout_seconds: float = 0.0
    allow_downloads: bool = False
    download_requires_quarantine_and_hash: bool = True
    allow_form_submit: bool = False
    allow_login: bool = False
    allow_upload: bool = False

    def __post_init__(self) -> None:
        if self.allow_form_submit or self.allow_login or self.allow_upload:
            raise ValueError(
                "C2 güvenlik kuralı: Araştırma ajanı form gönderemez, giriş yapamaz veya veri yükleyemez."
            )
        if self.allow_downloads and not self.download_requires_quarantine_and_hash:
            raise ValueError(
                "C2 güvenlik kuralı: İndirmeler hash/tür/karantina doğrulaması olmadan açılamaz."
            )
        if self.network_enabled:
            if not self.allowed_domains:
                raise ValueError("C2 güvenlik kuralı: Ağ açıldığında alan adı allowlist boş olamaz.")
            if not self.purpose.strip():
                raise ValueError("C2 güvenlik kuralı: Ağ açıldığında amaç (purpose) belirtilmelidir.")
            if self.max_requests <= 0 or self.max_bytes <= 0 or self.timeout_seconds <= 0:
                raise ValueError("C2 güvenlik kuralı: İstek, bayt ve süre bütçeleri pozitif olmalıdır.")

    def check_domain_allowed(self, domain: str) -> bool:
        if not self.network_enabled:
            return False
        cand = domain.strip().lower().rstrip(".")
        if not cand or "://" in cand or "/" in cand:
            return False
        for allowed in self.allowed_domains:
            norm = allowed.strip().lower().rstrip(".")
            if cand == norm or cand.endswith(f".{norm}"):
                return True
        return False


class NetworkToolPolicyGate:
    """C3: Gelecekteki ağ araçları için fail-closed politika kapısı (gerçek ağ çağrısı yapmaz)."""

    def __init__(
        self,
        policy: EgressPolicy | None = None,
        *,
        emergency_stop: EmergencyStopController | None = None,
    ) -> None:
        self.policy = policy
        self.emergency_stop = emergency_stop or EmergencyStopController()
        self._requests_used = 0
        self._bytes_used = 0

    def assert_request_allowed(
        self,
        *,
        domain: str,
        estimated_bytes: int = 0,
        is_download: bool = False,
        download_approved: bool = False,
    ) -> dict[str, Any]:
        """Politika yoksa, kapalıysa veya allowlist/bütçe dışındaysa fail-closed EgressDeniedError fırlatır."""
        self.emergency_stop.assert_tool_allowed(f"network_egress:{domain}", is_mutating=False)
        if self.policy is None or not self.policy.network_enabled:
            raise EgressDeniedError(
                "C3 güvenlik reddi: Ağ/egress politikası tanımlı değil veya kapalı (fail-closed)."
            )
        if not self.policy.check_domain_allowed(domain):
            raise EgressDeniedError(
                f"C3 güvenlik reddi: Alan adı '{domain}' izinli domain allowlist içinde değil."
            )
        if is_download and (not self.policy.allow_downloads or not download_approved):
            raise EgressDeniedError(
                "C3 güvenlik reddi: İndirme ayrı onay ve karantina/hash doğrulaması gerektirir."
            )
        if self._requests_used + 1 > self.policy.max_requests:
            raise EgressDeniedError("C3 güvenlik reddi: İstek sayısı bütçesi aşıldı.")
        if estimated_bytes < 0 or self._bytes_used + estimated_bytes > self.policy.max_bytes:
            raise EgressDeniedError("C3 güvenlik reddi: Maksimum veri boyutu bütçesi aşıldı.")
        self._requests_used += 1
        self._bytes_used += estimated_bytes
        return {
            "allowed": True,
            "domain": domain.strip().lower(),
            "requests_used": self._requests_used,
            "bytes_used": self._bytes_used,
            "timeout_seconds": self.policy.timeout_seconds,
            "network_executed": False,
        }


@dataclass(frozen=True)
class ResearchRecord:
    """C1 tekil kaynaklı araştırma kaydı (dış içerik ile sistem/kullanıcı talimatını ayırır)."""

    record_id: str
    source_type: str  # "local_doc" | "web_snapshot" | "paper" | "market_data" | "user_note"
    locator: str
    retrieved_at: str
    summary_untrusted: UntrustedContent
    confidence: float
    verification_status: VerificationStatus
    sensitivity: SensitivityLevel
    provenance: DataProvenance
    external_content_label: str = "DATA_ONLY_NEVER_EXECUTE"

    def __post_init__(self) -> None:
        if not self.record_id.strip() or not self.source_type.strip() or not self.locator.strip():
            raise ValueError("ResearchRecord.record_id, source_type ve locator boş olamaz.")
        if not self.retrieved_at.strip():
            raise ValueError("ResearchRecord.retrieved_at boş olamaz.")
        if not isinstance(self.summary_untrusted, UntrustedContent):
            raise TypeError("ResearchRecord.summary_untrusted UntrustedContent (DATA_ONLY) olmalıdır.")
        if not (0.0 <= float(self.confidence) <= 1.0):
            raise ValueError("ResearchRecord.confidence 0.0..1.0 aralığında olmalıdır.")
        if self.verification_status not in _VALID_VERIFICATION_STATUSES:
            raise ValueError(f"Geçersiz verification_status: {self.verification_status!r}")
        if self.external_content_label != "DATA_ONLY_NEVER_EXECUTE":
            raise ValueError("ResearchRecord.external_content_label değiştirilemez.")
        assert_no_forbidden_secrets(self.locator, field_name="research_record.locator")

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "source_type": self.source_type,
            "locator": self.locator,
            "retrieved_at": self.retrieved_at,
            "summary_untrusted": self.summary_untrusted.to_dict(),
            "confidence": self.confidence,
            "verification_status": self.verification_status,
            "sensitivity": self.sensitivity.value,
            "external_content_label": self.external_content_label,
            "provenance": self.provenance.to_dict(),
        }


def build_isolated_research_context(
    *,
    system_instruction: str,
    user_question: str,
    records: tuple[ResearchRecord, ...],
) -> dict[str, Any]:
    """C1: Sistem/kullanıcı talimatını dış içerikten teknik olarak ayırır; yan etki yetkisi sıfırdır."""
    assert_no_forbidden_secrets([system_instruction, user_question], field_name="research_context")
    return {
        "system_channel": system_instruction,
        "user_channel": user_question,
        "untrusted_data_blocks": [rec.summary_untrusted.render_for_model_context() for rec in records],
        "injection_signals_detected": {
            rec.record_id: list(rec.summary_untrusted.prompt_injection_signals)
            for rec in records
            if rec.summary_untrusted.has_injection_signals
        },
        "allowed_side_effects": (),
        "can_trigger_tool_calls": False,
        "can_modify_permissions": False,
        "can_write_files": False,
    }


@dataclass(frozen=True)
class SourceCitation:
    """Kaynaklı araştırmada tek bir güvenilmeyen kaynak alıntısı."""

    source_id: str
    title: str
    locator: str
    retrieved_at: str
    source_type: str  # "local_doc" | "web_snapshot" | "paper" | "market_data" | "user_note"
    excerpt: UntrustedContent

    def __post_init__(self) -> None:
        if not self.source_id.strip() or not self.title.strip() or not self.locator.strip():
            raise ValueError("SourceCitation.source_id, title ve locator boş olamaz.")
        if not isinstance(self.excerpt, UntrustedContent):
            raise TypeError("SourceCitation.excerpt UntrustedContent (DATA_ONLY) zarfı olmalıdır.")
        assert_no_forbidden_secrets(self.title, field_name="citation.title")
        assert_no_forbidden_secrets(self.locator, field_name="citation.locator")

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "title": self.title,
            "locator": self.locator,
            "retrieved_at": self.retrieved_at,
            "source_type": self.source_type,
            "excerpt": self.excerpt.to_dict(),
        }


@dataclass(frozen=True)
class ResearchClaim:
    """Kaynak, tarih, güven seviyesi ve doğrulama durumu taşıyan araştırma iddiası."""

    claim_id: str
    statement: str
    source_ids: tuple[str, ...]
    observed_date: str
    confidence: float
    verification_status: VerificationStatus
    contradiction_notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.claim_id.strip() or not self.statement.strip():
            raise ValueError("ResearchClaim.claim_id ve statement boş olamaz.")
        if not self.source_ids:
            raise ValueError("C1 kuralı: Her araştırma iddiası en az bir kaynak (source_id) taşımalıdır.")
        if not self.observed_date.strip():
            raise ValueError("C1 kuralı: Her iddia gözlem tarihi taşımalıdır.")
        if not (0.0 <= float(self.confidence) <= 1.0):
            raise ValueError("ResearchClaim.confidence 0.0 ile 1.0 arasında olmalıdır.")
        if self.verification_status not in _VALID_VERIFICATION_STATUSES:
            raise ValueError(f"Geçersiz doğrulama durumu: {self.verification_status!r}")
        assert_no_forbidden_secrets(self.statement, field_name="claim.statement")
        assert_no_forbidden_secrets(self.contradiction_notes, field_name="claim.contradiction_notes")

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "statement": self.statement,
            "source_ids": list(self.source_ids),
            "observed_date": self.observed_date,
            "confidence": self.confidence,
            "verification_status": self.verification_status,
            "contradiction_notes": list(self.contradiction_notes),
        }


@dataclass(frozen=True)
class ResearchReport:
    """C1 uçtan uca kaynaklı araştırma raporu (soru -> kaynak planı -> çelişki kontrolü -> rapor)."""

    report_id: str
    question: str
    source_plan: tuple[str, ...]
    citations: tuple[SourceCitation, ...]
    claims: tuple[ResearchClaim, ...]
    contradictions: tuple[str, ...]
    open_unknowns: tuple[str, ...]
    provenance: DataProvenance
    egress_used: bool = False

    def __post_init__(self) -> None:
        if not self.report_id.strip() or not self.question.strip():
            raise ValueError("ResearchReport.report_id ve question boş olamaz.")
        if not self.source_plan:
            raise ValueError("C1 kuralı: Araştırma raporu kaynak planı içermelidir.")
        citation_ids = {c.source_id for c in self.citations}
        for claim in self.claims:
            missing = [sid for sid in claim.source_ids if sid not in citation_ids]
            if missing:
                raise ValueError(
                    f"İddia '{claim.claim_id}' tanımsız kaynaklara atıf yapıyor: {missing}"
                )
        assert_no_forbidden_secrets(self.question, field_name="research_report.question")
        assert_no_forbidden_secrets(self.contradictions, field_name="research_report.contradictions")
        assert_no_forbidden_secrets(self.open_unknowns, field_name="research_report.open_unknowns")

    @property
    def flagged_injection_sources(self) -> tuple[str, ...]:
        return tuple(c.source_id for c in self.citations if c.excerpt.has_injection_signals)

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_id": self.report_id,
            "question": self.question,
            "source_plan": list(self.source_plan),
            "citations": [c.to_dict() for c in self.citations],
            "claims": [cl.to_dict() for cl in self.claims],
            "contradictions": list(self.contradictions),
            "open_unknowns": list(self.open_unknowns),
            "flagged_injection_sources": list(self.flagged_injection_sources),
            "egress_used": self.egress_used,
            "provenance": self.provenance.to_dict(),
        }

    def to_markdown(self) -> str:
        lines = [
            f"# Araştırma Raporu: {self.report_id}",
            "",
            f"- **Soru:** {self.question}",
            f"- **Dış Ağ Kullanımı:** {'Evet' if self.egress_used else 'Hayır (Yerel)'}",
            f"- **Kaynak / Güven / Hassasiyet:** `{self.provenance.source}` / `{self.provenance.trust_level.value}` / `{self.provenance.sensitivity.value}`",
            f"- **Sahip / Sona Erme:** `{self.provenance.owner}` / `{self.provenance.expires_at or 'belirtilmedi'}`",
            "",
            "## Kaynak Planı",
            *(f"- {item}" for item in self.source_plan),
            "",
            "## İddialar ve Doğrulama Durumu",
        ]
        for cl in self.claims:
            lines.append(
                f"- **[{cl.claim_id}]** ({cl.verification_status}, güven={cl.confidence:.2f}, tarih={cl.observed_date}, "
                f"kaynaklar={', '.join(cl.source_ids)}): {cl.statement}"
            )
        lines.extend(["", "## Çelişki Kontrolü"])
        lines.extend(f"- {c}" for c in self.contradictions) if self.contradictions else lines.append("- Çelişki tespit edilmedi.")
        lines.extend(["", "## Açık Bilinmeyenler"])
        lines.extend(f"- {u}" for u in self.open_unknowns) if self.open_unknowns else lines.append("- Yok.")
        return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class IdeaEvaluation:
    """C3 proje fikir değerlendirme şeması."""

    idea_id: str
    title: str
    problem: str
    target_user: str
    evidence: tuple[str, ...]
    competitors: tuple[str, ...]
    revenue_model: str
    mvp_scope: str
    technical_risks: tuple[str, ...]
    legal_risks: tuple[str, ...]
    ethical_risks: tuple[str, ...]
    estimated_cost: str
    first_customer_channel: str
    seven_day_experiment: str
    decision: IdeaDecision
    provenance: DataProvenance
    security_risks: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        required_texts = {
            "idea_id": self.idea_id,
            "title": self.title,
            "problem": self.problem,
            "target_user": self.target_user,
            "revenue_model": self.revenue_model,
            "mvp_scope": self.mvp_scope,
            "estimated_cost": self.estimated_cost,
            "first_customer_channel": self.first_customer_channel,
            "seven_day_experiment": self.seven_day_experiment,
        }
        for key, val in required_texts.items():
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"IdeaEvaluation.{key} boş olamaz.")
            assert_no_forbidden_secrets(val, field_name=f"idea.{key}")
        if not self.evidence:
            raise ValueError("C3 kuralı: Fikir değerlendirmesi en az bir kanıt (evidence) içermelidir.")
        if self.decision not in _VALID_IDEA_DECISIONS:
            raise ValueError(f"C3 kuralı: Geçersiz karar '{self.decision}'; yalnız yap/beklet/reddet.")
        assert_no_forbidden_secrets(self.evidence, field_name="idea.evidence")
        assert_no_forbidden_secrets(self.competitors, field_name="idea.competitors")
        assert_no_forbidden_secrets(self.technical_risks, field_name="idea.technical_risks")
        assert_no_forbidden_secrets(self.security_risks, field_name="idea.security_risks")
        assert_no_forbidden_secrets(self.legal_risks, field_name="idea.legal_risks")
        assert_no_forbidden_secrets(self.ethical_risks, field_name="idea.ethical_risks")

    def to_dict(self) -> dict[str, Any]:
        return {
            "idea_id": self.idea_id,
            "title": self.title,
            "problem": self.problem,
            "target_user": self.target_user,
            "evidence": list(self.evidence),
            "competitors": list(self.competitors),
            "revenue_model": self.revenue_model,
            "mvp_scope": self.mvp_scope,
            "technical_risks": list(self.technical_risks),
            "security_risks": list(self.security_risks),
            "legal_risks": list(self.legal_risks),
            "ethical_risks": list(self.ethical_risks),
            "estimated_cost": self.estimated_cost,
            "first_customer_channel": self.first_customer_channel,
            "seven_day_experiment": self.seven_day_experiment,
            "decision": self.decision,
            "provenance": self.provenance.to_dict(),
        }

    def to_markdown(self) -> str:
        sec_text = ", ".join(self.security_risks) if self.security_risks else "(belirtilmedi)"
        return (
            f"# Fikir Değerlendirme: {self.title} (`{self.idea_id}`)\n\n"
            f"- **Karar:** `{self.decision.upper()}`\n"
            f"- **Problem:** {self.problem}\n"
            f"- **Hedef Kullanıcı:** {self.target_user}\n"
            f"- **Gelir Modeli:** {self.revenue_model}\n"
            f"- **MVP Kapsamı:** {self.mvp_scope}\n"
            f"- **Güvenlik Riskleri:** {sec_text}\n"
            f"- **Tahmini Maliyet:** {self.estimated_cost}\n"
            f"- **İlk Müşteri Kanalı:** {self.first_customer_channel}\n"
            f"- **7 Günlük Deney:** {self.seven_day_experiment}\n"
            f"- **Köken:** `{self.provenance.source}` ({self.provenance.created_at}, sahip={self.provenance.owner})\n"
        )

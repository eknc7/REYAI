"""Faz D (D1–D3) yerel proje üretim hattı şemaları: PRD, Tehdit Modeli, ADR, Görev Grafiği, Kabul Kriteri, Teslimat.

Master Plan §5 sözleşmeleri:
- D1: PRD, kullanıcı hikâyeleri, kabul kriterleri, veri sınıflandırması, tehdit modeli, ADR ve
  görev grafiği (her görev sahip ajan, yetki sınıfı, bağımlılık, bütçe, test ve geri alma kaydı taşır).
- D2: Kod/test aşamaları yalnız izole workspace ve bağımsız doğrulayıcı kurallarına tabidir.
- D3: README, kurulum, test komutları, sınırlamalar, SBOM/dependency listesi ve release checklist;
  commit, push, PR veya paket yayınlama ayrı R4/R5 onayı gerektirir (fail-closed).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any, Literal

from data_governance import DataProvenance, assert_no_forbidden_secrets

RiskClass = Literal["R0", "R1", "R2", "R3", "R4", "R5"]
ADRStatus = Literal["proposed", "accepted", "superseded", "rejected"]

_VALID_RISK_CLASSES = frozenset({"R0", "R1", "R2", "R3", "R4", "R5"})
_VALID_ADR_STATUSES = frozenset({"proposed", "accepted", "superseded", "rejected"})


@dataclass(frozen=True)
class PRDDocument:
    """D1 Ürün Gereksinim Belgesi (PRD) şeması."""

    prd_id: str
    project_name: str
    problem_statement: str
    goals: tuple[str, ...]
    non_goals: tuple[str, ...]
    user_stories: tuple[str, ...]
    acceptance_criteria: tuple[str, ...]
    data_classification: str
    provenance: DataProvenance

    def __post_init__(self) -> None:
        if not self.prd_id.strip() or not self.project_name.strip() or not self.problem_statement.strip():
            raise ValueError("PRDDocument.prd_id, project_name ve problem_statement boş olamaz.")
        if not self.user_stories or not self.acceptance_criteria:
            raise ValueError("D1 kuralı: PRD en az bir kullanıcı hikâyesi ve kabul kriteri içermelidir.")
        if not self.data_classification.strip():
            raise ValueError("D1 kuralı: Veri sınıflandırması belirtilmelidir.")
        assert_no_forbidden_secrets(
            [self.problem_statement, self.goals, self.non_goals, self.user_stories, self.acceptance_criteria],
            field_name="prd",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "prd_id": self.prd_id,
            "project_name": self.project_name,
            "problem_statement": self.problem_statement,
            "goals": list(self.goals),
            "non_goals": list(self.non_goals),
            "user_stories": list(self.user_stories),
            "acceptance_criteria": list(self.acceptance_criteria),
            "data_classification": self.data_classification,
            "provenance": self.provenance.to_dict(),
        }


@dataclass(frozen=True)
class ThreatEntry:
    """Tehdit modelindeki tek bir saldırı/risk kaydı."""

    threat_id: str
    asset: str
    actor: str
    attack_vector: str
    impact: str
    mitigation: str
    verification_test: str
    residual_risk: str

    def __post_init__(self) -> None:
        for name in ("threat_id", "asset", "actor", "attack_vector", "impact", "mitigation", "verification_test"):
            val = getattr(self, name)
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"ThreatEntry.{name} boş olamaz.")
            assert_no_forbidden_secrets(val, field_name=f"threat.{name}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "threat_id": self.threat_id,
            "asset": self.asset,
            "actor": self.actor,
            "attack_vector": self.attack_vector,
            "impact": self.impact,
            "mitigation": self.mitigation,
            "verification_test": self.verification_test,
            "residual_risk": self.residual_risk,
        }


@dataclass(frozen=True)
class ThreatModelDocument:
    """D1 proje tehdit modeli belgesi."""

    model_id: str
    project_name: str
    trust_boundaries: tuple[str, ...]
    threats: tuple[ThreatEntry, ...]
    provenance: DataProvenance

    def __post_init__(self) -> None:
        if not self.model_id.strip() or not self.project_name.strip():
            raise ValueError("ThreatModelDocument.model_id ve project_name boş olamaz.")
        if not self.trust_boundaries or not self.threats:
            raise ValueError("D1 kuralı: Tehdit modeli en az bir güven sınırı ve tehdit kaydı içermelidir.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "project_name": self.project_name,
            "trust_boundaries": list(self.trust_boundaries),
            "threats": [t.to_dict() for t in self.threats],
            "provenance": self.provenance.to_dict(),
        }


@dataclass(frozen=True)
class ArchitectureDecisionRecord:
    """D1 Mimari Karar Kaydı (ADR)."""

    adr_id: str
    title: str
    status: ADRStatus
    context: str
    decision: str
    consequences: tuple[str, ...]
    alternatives_considered: tuple[str, ...]
    provenance: DataProvenance

    def __post_init__(self) -> None:
        if not self.adr_id.strip() or not self.title.strip() or not self.context.strip() or not self.decision.strip():
            raise ValueError("ADR zorunlu metin alanları boş olamaz.")
        if self.status not in _VALID_ADR_STATUSES:
            raise ValueError(f"Geçersiz ADR durumu: {self.status!r}")
        assert_no_forbidden_secrets(
            [self.title, self.context, self.decision, self.consequences, self.alternatives_considered],
            field_name="adr",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "adr_id": self.adr_id,
            "title": self.title,
            "status": self.status,
            "context": self.context,
            "decision": self.decision,
            "consequences": list(self.consequences),
            "alternatives_considered": list(self.alternatives_considered),
            "provenance": self.provenance.to_dict(),
        }


@dataclass(frozen=True)
class TaskGraphNode:
    """D1 görev grafiği düğümü (sahip ajan, risk/yetki sınıfı, bağımlılık, kaynak, test, geri alma)."""

    task_id: str
    title: str
    owner_agent: str
    risk_class: RiskClass
    depends_on: tuple[str, ...]
    budget_limit: str
    verification_tests: tuple[str, ...]
    rollback_plan: str
    authority_class: str = ""
    estimated_resources: str = ""

    def __post_init__(self) -> None:
        if not self.task_id.strip() or not self.title.strip() or not self.owner_agent.strip():
            raise ValueError("TaskGraphNode.task_id, title ve owner_agent boş olamaz.")
        if self.risk_class not in _VALID_RISK_CLASSES:
            raise ValueError(f"Geçersiz risk sınıfı: {self.risk_class!r}")
        eff_auth = self.authority_class.strip() or self.risk_class
        if eff_auth not in _VALID_RISK_CLASSES:
            raise ValueError(f"Geçersiz yetki sınıfı: {eff_auth!r}")
        object.__setattr__(self, "authority_class", eff_auth)
        eff_res = self.estimated_resources.strip() or self.budget_limit
        object.__setattr__(self, "estimated_resources", eff_res)
        if not self.budget_limit.strip() or not self.rollback_plan.strip() or not self.verification_tests:
            raise ValueError("D1 kuralı: Her görev bütçe, doğrulama testi ve geri alma planı taşımalıdır.")
        assert_no_forbidden_secrets(
            [self.title, self.budget_limit, eff_res, self.verification_tests, self.rollback_plan],
            field_name=f"task.{self.task_id}",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "title": self.title,
            "owner_agent": self.owner_agent,
            "risk_class": self.risk_class,
            "authority_class": self.authority_class,
            "depends_on": list(self.depends_on),
            "budget_limit": self.budget_limit,
            "estimated_resources": self.estimated_resources,
            "verification_tests": list(self.verification_tests),
            "rollback_plan": self.rollback_plan,
        }


@dataclass(frozen=True)
class TaskGraph:
    """Döngüsüz (DAG) proje görev grafiği."""

    graph_id: str
    project_name: str
    nodes: tuple[TaskGraphNode, ...]
    provenance: DataProvenance

    def __post_init__(self) -> None:
        if not self.graph_id.strip() or not self.project_name.strip() or not self.nodes:
            raise ValueError("TaskGraph.graph_id, project_name ve nodes boş olamaz.")
        ids = [n.task_id for n in self.nodes]
        if len(ids) != len(set(ids)):
            raise ValueError("TaskGraph içinde yinelenen task_id bulundu.")
        id_set = set(ids)
        for node in self.nodes:
            missing = [dep for dep in node.depends_on if dep not in id_set]
            if missing:
                raise ValueError(f"Görev '{node.task_id}' tanımsız bağımlılık içeriyor: {missing}")
        # Döngü (cycle) kontrolü — geçersiz DAG fail-closed reddedilir
        _ = self.topological_order()

    def topological_order(self) -> tuple[str, ...]:
        """Görevleri bağımlılık sırasına göre dizer; döngü varsa ValueError fırlatır."""
        in_deg: dict[str, int] = {n.task_id: len(n.depends_on) for n in self.nodes}
        children: dict[str, list[str]] = {n.task_id: [] for n in self.nodes}
        for n in self.nodes:
            for dep in n.depends_on:
                children[dep].append(n.task_id)
        queue = deque(n.task_id for n in self.nodes if in_deg[n.task_id] == 0)
        order: list[str] = []
        while queue:
            cur = queue.popleft()
            order.append(cur)
            for nxt in children[cur]:
                in_deg[nxt] -= 1
                if in_deg[nxt] == 0:
                    queue.append(nxt)
        if len(order) != len(self.nodes):
            raise ValueError("TaskGraph döngüsel bağımlılık (cycle) içeriyor; DAG geçersiz.")
        return tuple(order)

    def to_dict(self) -> dict[str, Any]:
        return {
            "graph_id": self.graph_id,
            "project_name": self.project_name,
            "execution_order": list(self.topological_order()),
            "nodes": [n.to_dict() for n in self.nodes],
            "provenance": self.provenance.to_dict(),
        }


@dataclass(frozen=True)
class AcceptanceCriteriaSet:
    """D1 & §9 evrensel test ve kabul kriteri seti."""

    criteria_id: str
    project_name: str
    functional_checks: tuple[str, ...]
    negative_security_checks: tuple[str, ...]
    recovery_checks: tuple[str, ...]
    audit_redaction_checks: tuple[str, ...]
    no_approval_no_action_checks: tuple[str, ...]
    provenance: DataProvenance

    def __post_init__(self) -> None:
        if (
            not self.functional_checks
            or not self.negative_security_checks
            or not self.recovery_checks
            or not self.audit_redaction_checks
            or not self.no_approval_no_action_checks
        ):
            raise ValueError(
                "§9 kuralı: Kabul kriteri seti 5 evrensel doğrulama kategorisinin tamamını içermelidir."
            )
        assert_no_forbidden_secrets(
            [
                self.functional_checks,
                self.negative_security_checks,
                self.recovery_checks,
                self.audit_redaction_checks,
                self.no_approval_no_action_checks,
            ],
            field_name="acceptance_criteria",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "criteria_id": self.criteria_id,
            "project_name": self.project_name,
            "functional_checks": list(self.functional_checks),
            "negative_security_checks": list(self.negative_security_checks),
            "recovery_checks": list(self.recovery_checks),
            "audit_redaction_checks": list(self.audit_redaction_checks),
            "no_approval_no_action_checks": list(self.no_approval_no_action_checks),
            "provenance": self.provenance.to_dict(),
        }


@dataclass(frozen=True)
class SBOMDependency:
    """D3 SBOM / bağımlılık kaydı."""

    name: str
    version: str
    license_name: str
    sha256_or_status: str

    def __post_init__(self) -> None:
        if not self.name.strip() or not self.version.strip() or not self.license_name.strip():
            raise ValueError("SBOMDependency.name, version ve license_name boş olamaz.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "license": self.license_name,
            "sha256_or_status": self.sha256_or_status,
        }


@dataclass(frozen=True)
class ProjectDeliveryPackage:
    """D3 proje teslimat paketi (README, kurulum, testler, sınırlamalar, SBOM, release checklist)."""

    project_name: str
    version: str
    readme_summary: str
    install_steps: tuple[str, ...]
    test_commands: tuple[str, ...]
    known_limitations: tuple[str, ...]
    sbom_dependencies: tuple[SBOMDependency, ...]
    release_checklist: tuple[str, ...]
    provenance: DataProvenance
    requires_r4_r5_approval_for_publish: bool = True

    def __post_init__(self) -> None:
        if not self.requires_r4_r5_approval_for_publish:
            raise ValueError("D3 kuralı: Commit/push/PR/yayınlama R4/R5 onayı olmadan açılamaz.")
        if not self.project_name.strip() or not self.version.strip() or not self.readme_summary.strip():
            raise ValueError("ProjectDeliveryPackage zorunlu özet alanları boş olamaz.")
        if not self.install_steps or not self.test_commands or not self.release_checklist:
            raise ValueError("D3 kuralı: Kurulum, test komutları ve release checklist zorunludur.")
        assert_no_forbidden_secrets(
            [self.readme_summary, self.install_steps, self.test_commands, self.known_limitations, self.release_checklist],
            field_name="delivery_package",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_name": self.project_name,
            "version": self.version,
            "readme_summary": self.readme_summary,
            "install_steps": list(self.install_steps),
            "test_commands": list(self.test_commands),
            "known_limitations": list(self.known_limitations),
            "sbom_dependencies": [d.to_dict() for d in self.sbom_dependencies],
            "release_checklist": list(self.release_checklist),
            "requires_r4_r5_approval_for_publish": self.requires_r4_r5_approval_for_publish,
            "provenance": self.provenance.to_dict(),
        }

    def to_markdown(self) -> str:
        """D3: Yerel teslimat paketi Markdown taslağı üretir (commit/push/PR/yayınlama yapmaz)."""
        sbom_rows = [
            f"| `{d.name}` | `{d.version}` | `{d.license_name}` | `{d.sha256_or_status}` |"
            for d in self.sbom_dependencies
        ] or ["| _(bağımlılık yok)_ | - | - | - |"]
        return "\n".join(
            [
                f"# Proje Teslimat Paketi: {self.project_name} (`v{self.version}`)",
                "",
                f"- **Köken / Sahip / Hassasiyet:** `{self.provenance.source}` / `{self.provenance.owner}` / `{self.provenance.sensitivity.value}`",
                "- **Yayınlama Kuralı:** Commit, push, PR veya paket yayınlama ayrı `R4/R5` kullanıcı onayı gerektirir.",
                "",
                "## README Özeti",
                self.readme_summary,
                "",
                "## Kurulum Adımları",
                *(f"1. {step}" for step in self.install_steps),
                "",
                "## Test Komutları",
                *(f"- `{cmd}`" for cmd in self.test_commands),
                "",
                "## Bilinen Sınırlamalar",
                *(f"- {lim}" for lim in (self.known_limitations or ("Belirtilmedi.",))),
                "",
                "## SBOM / Bağımlılık Listesi",
                "| Paket | Sürüm | Lisans | SHA-256 / Durum |",
                "|---|---|---|---|",
                *sbom_rows,
                "",
                "## Release Checklist",
                *(f"- [ ] {chk}" for chk in self.release_checklist),
                "",
            ]
        )

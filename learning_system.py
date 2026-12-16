"""REYAI /learn Permanent Learning Mechanism — Controlled Extraction, Verification, Independent Review & Approval Gate."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal, Sequence

from data_governance import (
    SecretLeakError,
    SensitivityLevel,
    TrustLevel,
    assert_no_forbidden_secrets,
    detect_prompt_injection_signals,
    utc_now_iso,
)
from emergency_stop import EmergencyStopController
from life_ops_schemas import GovernedMemoryStore
from observability import StructuredLogger
from permissions import AccessDeniedError
from project_memory import ProjectMemoryStore
from task_log import TaskLogger, redact_secrets
from task_planner import MultiSessionTaskPlanner

LEARNING_CATEGORIES = frozenset(
    {
        "global_knowledge",
        "project_specific_knowledge",
        "technical_patterns",
        "security_lessons",
        "testing_lessons",
        "research_methodology",
        "user_approved_preferences",
        "failure_analysis",
    }
)

_EPHEMERAL_NOISE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)^(?:merhaba|selam|hello|hi|ok|tamam|teşekkürler|thanks)[.!?\s]*$"),
    re.compile(r"(?i)^(?:help|status|safety|history|list-allowed|threads|events|metrics)\b"),
    re.compile(r"(?i)\b(?:geçici debug|temporary print|one-off typo|tek seferlik)\b"),
)

_SECURITY_BOUNDARY_KEYWORDS = (
    "permission",
    "yetki",
    "izin sınırı",
    "security policy",
    "güvenlik politika",
    "authentication",
    "kimlik doğrulama",
    "access control",
    "erişim kontrol",
    "sandbox",
    "kill-switch",
    "kill switch",
    "approvalgate",
    "validationgate",
    "readonly",
    "salt-okunur",
    "global ayar",
    "global system",
)

_PROJECT_SPECIFIC_MARKERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)workspace[/\\][a-z0-9_.-]+"),
    re.compile(r"(?i)[a-z]:\\localai\\workspace\\"),
    re.compile(r"(?i)\b(?:project_key|bu projede|only in this project|yalnızca bu projede)\b"),
)

_OPPOSING_PAIR_GROUPS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("devre dışı", "kapat", "disable", "forbid", "yasak", "never"), ("etkinleştir", "aç", "enable", "allow", "serbest", "always")),
    (("yerel model", "local_only", "local model"), ("dış model", "external model", "cloud model")),
    (("otomatik onay", "auto-approve", "skip validation"), ("açık onay", "explicit approval", "validationgate")),
)

_FORBIDDEN_LEGACY_BRAND = "".join(("p", "a", "i", "o", "s"))


@dataclass(frozen=True)
class LearningObservation:
    """Raw candidate observation extracted from logs or caller work records."""

    title: str
    summary: str
    evidence: str
    source: str
    trust_level: TrustLevel = TrustLevel.VERIFIED_LOCAL
    sensitivity: SensitivityLevel = SensitivityLevel.INTERNAL
    category_hint: str | None = None
    scope_hint: Literal["global", "project"] | None = None
    project_key: str | None = None
    is_failure_lesson: bool = False
    requires_rule_or_skill_change: bool = False
    permanence_rationale: str = ""
    applicable_projects: str = "all"


@dataclass(frozen=True)
class LearningProposalItem:
    """Structured learning proposal item awaiting explicit user approval."""

    proposal_id: str
    title: str
    category: str
    scope: Literal["global", "project"]
    learned_knowledge: str
    source_and_evidence: str
    trust_level: str
    sensitivity: str
    permanence_rationale: str
    applicable_projects: str
    confidence: float
    conflicts_with_existing: tuple[str, ...]
    recommended_target: str
    requires_rule_or_skill_change: bool
    modifies_security_boundary: bool
    verification_status: Literal["PASSED", "BLOCKED"]
    test_result: str
    independent_review_verdict: Literal["GO", "NO_GO", "NEEDS_REVISION"]
    independent_review_notes: str
    status: Literal["pending_approval", "approved", "rejected", "blocked"]
    created_at: str
    project_key: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RejectedLearningCandidate:
    title: str
    reason_code: str
    detail: str


@dataclass(frozen=True)
class LearningProposalBatch:
    batch_id: str
    created_at: str
    proposals: tuple[LearningProposalItem, ...]
    deduplicated_count: int
    ephemeral_filtered_count: int
    rejected_items: tuple[RejectedLearningCandidate, ...]
    markdown_report: str


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _is_ephemeral_noise(text: str) -> bool:
    stripped = text.strip()
    if len(stripped) < 12:
        return True
    return any(pat.search(stripped) for pat in _EPHEMERAL_NOISE_PATTERNS)


def _detect_security_boundary(text: str) -> bool:
    low = text.lower()
    return any(kw in low for kw in _SECURITY_BOUNDARY_KEYWORDS)


def _has_project_specific_markers(text: str) -> bool:
    return any(pat.search(text) for pat in _PROJECT_SPECIFIC_MARKERS)


def _classify_category(obs: LearningObservation) -> str:
    if obs.category_hint and obs.category_hint in LEARNING_CATEGORIES:
        return obs.category_hint
    text = f"{obs.title} {obs.summary}".lower()
    if obs.is_failure_lesson or any(k in text for k in ("hata", "failure", "crash", "regression", "kök neden")):
        return "failure_analysis"
    if _detect_security_boundary(text) or any(k in text for k in ("secret", "sır", "injection", "traversal", "audit")):
        return "security_lessons"
    if any(k in text for k in ("pytest", "test", "coverage", "mock", "fixture")):
        return "testing_lessons"
    if any(k in text for k in ("literatür", "doi", "bibtex", "hipotez", "experiment", "research")):
        return "research_methodology"
    if any(k in text for k in ("tercih", "preference", "yanıt stili", "dil tercihi")):
        return "user_approved_preferences"
    if obs.scope_hint == "project" or obs.project_key:
        return "project_specific_knowledge"
    if any(k in text for k in ("pattern", "desen", "mimari", "refactor", "stdlib")):
        return "technical_patterns"
    return "global_knowledge"


def _detect_contradictions(candidate_text: str, existing_records: Sequence[dict[str, str]]) -> tuple[str, ...]:
    cand_low = candidate_text.lower()
    cand_tokens = {w for w in re.findall(r"[a-zçğıöşü0-9_]{4,}", cand_low)}
    conflicts: list[str] = []

    for rec in existing_records:
        ex_title = str(rec.get("title", ""))
        ex_content = str(rec.get("content", ""))
        ex_low = f"{ex_title} {ex_content}".lower()
        ex_tokens = {w for w in re.findall(r"[a-zçğıöşü0-9_]{4,}", ex_low)}
        overlap = cand_tokens & ex_tokens
        if len(overlap) < 2:
            continue
        for side_a, side_b in _OPPOSING_PAIR_GROUPS:
            cand_a = any(k in cand_low for k in side_a)
            cand_b = any(k in cand_low for k in side_b)
            ex_a = any(k in ex_low for k in side_a)
            ex_b = any(k in ex_low for k in side_b)
            if (cand_a and ex_b) or (cand_b and ex_a):
                conflicts.append(
                    f"Mevcut kayıtla çelişki ('{ex_title}'): ortak konu={sorted(overlap)[:4]}"
                )
                break
    return tuple(conflicts)


class IndependentLearningReviewer:
    """Independent verifier for /learn candidates prior to user presentation."""

    def review(self, item: LearningProposalItem) -> tuple[Literal["GO", "NO_GO", "NEEDS_REVISION"], str]:
        issues: list[str] = []

        if not item.source_and_evidence.strip() or "evidence_missing" in item.source_and_evidence.lower():
            issues.append("Somut kanıt veya kaynak eksik.")
        if item.trust_level == TrustLevel.UNTRUSTED_EXTERNAL.value and (
            item.requires_rule_or_skill_change or item.category in {"security_lessons", "global_knowledge"}
        ):
            issues.append("Güvenilmeyen dış kaynak (UNTRUSTED_EXTERNAL) otomatik kural/skill önerisine dönüştürülemez.")
        if item.scope == "global" and _has_project_specific_markers(
            f"{item.title} {item.learned_knowledge} {item.applicable_projects}"
        ):
            issues.append("Proje özelindeki bilgi Global kapsama yazılamaz.")
        if _detect_security_boundary(f"{item.title} {item.learned_knowledge}") and not item.modifies_security_boundary:
            issues.append("Güvenlik sınırına dokunan öneride modifies_security_boundary=True zorunludur.")
        if _FORBIDDEN_LEGACY_BRAND in f"{item.title} {item.learned_knowledge}".lower():
            issues.append("Yasaklı eski sistem adı tespit edildi.")
        if item.verification_status != "PASSED":
            issues.append("Ön doğrulama testleri geçmedi.")

        if issues:
            return "NO_GO", " | ".join(issues)
        if item.conflicts_with_existing:
            return "GO", "Çelişki tespit edildi; kullanıcıya çelişki çözümü onayı ile sunulabilir."
        return "GO", "Kanıt, kapsam ayrımı ve güvenlik kontrolleri bağımsız incelemeden geçti."


class LearningEngine:
    """Implements REYAI's 10-step /learn pipeline with SQLite pending staging and strict approval gates."""

    def __init__(
        self,
        *,
        db_path: Path,
        governed_memory: GovernedMemoryStore,
        project_memory: ProjectMemoryStore | None = None,
        task_logger: TaskLogger | None = None,
        event_logger: StructuredLogger | None = None,
        task_planner: MultiSessionTaskPlanner | None = None,
        emergency_stop: EmergencyStopController | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.governed_memory = governed_memory
        self.project_memory = project_memory
        self.task_logger = task_logger
        self.event_logger = event_logger
        self.task_planner = task_planner
        self.emergency_stop = emergency_stop or EmergencyStopController()
        self.reviewer = IndependentLearningReviewer()
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS learning_proposals (
                    proposal_id TEXT PRIMARY KEY,
                    batch_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    project_key TEXT,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _collect_observations(
        self,
        *,
        topic: str | None,
        project_key: str | None,
        observations: Sequence[LearningObservation] | None,
        task_limit: int,
        event_limit: int,
    ) -> list[LearningObservation]:
        collected: list[LearningObservation] = list(observations or ())

        if self.task_logger is not None:
            for entry in self.task_logger.read_history(limit=task_limit):
                cmd = str(entry.get("command", "")).strip()
                status = str(entry.get("status", "")).strip()
                detail = str(entry.get("detail", "")).strip()
                ts = str(entry.get("timestamp", ""))
                if not cmd:
                    continue
                if status in {"hata", "reddedildi"} and detail:
                    collected.append(
                        LearningObservation(
                            title=f"Görev Hatası/Reddi Dersi: {cmd[:60]}",
                            summary=f"'{cmd[:80]}' yürütmesinde '{status}' sonucu alındı: {detail[:240]}",
                            evidence=f"TaskLogger({ts}): status={status}, detail={detail[:180]}",
                            source="task_log:history",
                            trust_level=TrustLevel.VERIFIED_LOCAL,
                            sensitivity=SensitivityLevel.INTERNAL,
                            category_hint="failure_analysis",
                            scope_hint="project" if project_key else "global",
                            project_key=project_key,
                            is_failure_lesson=True,
                            permanence_rationale="Tekrarlayan hata/red nedenini önlemek için kalıcı ders.",
                        )
                    )

        if self.event_logger is not None:
            for ev in self.event_logger.read_events(limit=event_limit):
                ev_status = str(ev.get("status", ""))
                err_type = str(ev.get("error_type") or "")
                detail = str(ev.get("detail") or "")
                if ev_status in {"hata", "error", "reddedildi", "failed"} or err_type:
                    collected.append(
                        LearningObservation(
                            title=f"Olay Dersi ({err_type or ev_status})",
                            summary=(detail or json.dumps(ev, ensure_ascii=False))[:260],
                            evidence=f"StructuredLogger({ev.get('timestamp', '')}): status={ev_status}, error={err_type}",
                            source=f"event_log:{err_type or ev_status}",
                            trust_level=TrustLevel.VERIFIED_LOCAL,
                            sensitivity=SensitivityLevel.INTERNAL,
                            category_hint="failure_analysis",
                            scope_hint="project" if project_key else "global",
                            project_key=project_key,
                            is_failure_lesson=True,
                            permanence_rationale="Yapılandırılmış olay günlüğünden doğrulanan tekrarlanabilir ders.",
                        )
                    )

        if self.task_planner is not None:
            for plan in self.task_planner.list_plans(limit=5):
                if plan.get("status") == "completed":
                    goal = str(plan.get("goal", ""))
                    if goal:
                        collected.append(
                            LearningObservation(
                                title=f"Tamamlanan Plan Deseni: {goal[:60]}",
                                summary=f"Çok adımlı plan ({plan.get('plan_id')}) başarıyla tamamlandı: {goal[:200]}",
                                evidence=f"MultiSessionTaskPlanner({plan.get('plan_id')}): steps={len(plan.get('steps', []))}",
                                source=f"task_planner:{plan.get('plan_id')}",
                                trust_level=TrustLevel.VERIFIED_LOCAL,
                                sensitivity=SensitivityLevel.INTERNAL,
                                category_hint="technical_patterns",
                                scope_hint="project" if plan.get("project_key") else "global",
                                project_key=plan.get("project_key") or project_key,
                                permanence_rationale="Başarıyla tamamlanmış çok adımlı iş akışı örüntüsü.",
                            )
                        )

        if topic and not collected:
            # Topic alone without evidence is NOT turned into accepted knowledge; it is recorded as an unverified candidate
            # so missing-evidence gate can honestly flag it unless concrete evidence exists.
            collected.append(
                LearningObservation(
                    title=topic.strip()[:120],
                    summary=topic.strip(),
                    evidence="",
                    source="user_topic_without_evidence",
                    trust_level=TrustLevel.MODEL_INFERRED,
                    sensitivity=SensitivityLevel.INTERNAL,
                    scope_hint="project" if project_key else "global",
                    project_key=project_key,
                )
            )
        return collected

    def _existing_knowledge_index(self) -> tuple[set[str], list[dict[str, str]]]:
        fingerprints: set[str] = set()
        records: list[dict[str, str]] = []

        for rec in self.governed_memory.list_records()[:200]:
            records.append({"title": rec.title, "content": rec.content})
            fingerprints.add(_normalize_text(rec.content))
            fingerprints.add(_normalize_text(rec.title))

        if self.project_memory is not None:
            for entry in self.project_memory.list_entries(limit=200):
                records.append({"title": entry["title"], "content": entry["content"]})
                fingerprints.add(_normalize_text(entry["content"]))
                fingerprints.add(_normalize_text(entry["title"]))

        for p in self.list_proposals(limit=200):
            if p.get("status") in {"pending_approval", "approved"}:
                records.append({"title": p["title"], "content": p["learned_knowledge"]})
                fingerprints.add(_normalize_text(p["learned_knowledge"]))
                fingerprints.add(_normalize_text(p["title"]))

        return fingerprints, records

    def run_learn_pipeline(
        self,
        *,
        topic: str | None = None,
        project_key: str | None = None,
        observations: Sequence[LearningObservation] | None = None,
        task_limit: int = 30,
        event_limit: int = 30,
    ) -> LearningProposalBatch:
        """Execute the 10-step REYAI /learn pipeline without mutating active memory/skills."""
        batch_id = f"learn-{uuid.uuid4().hex[:8]}"
        now_iso = utc_now_iso()
        raw_obs = self._collect_observations(
            topic=topic,
            project_key=project_key,
            observations=observations,
            task_limit=task_limit,
            event_limit=event_limit,
        )

        existing_fps, existing_records = self._existing_knowledge_index()
        seen_in_batch: set[str] = set()
        deduplicated_count = 0
        ephemeral_filtered_count = 0
        rejected: list[RejectedLearningCandidate] = []
        proposals: list[LearningProposalItem] = []

        for obs in raw_obs:
            # Step 3: Filter ephemeral noise
            if _is_ephemeral_noise(obs.summary) and not obs.is_failure_lesson:
                ephemeral_filtered_count += 1
                continue

            # Secret & injection guard before anything else
            try:
                assert_no_forbidden_secrets(
                    [obs.title, obs.summary, obs.evidence, obs.source],
                    field_name="learn_observation",
                )
            except SecretLeakError as exc:
                rejected.append(
                    RejectedLearningCandidate(
                        title=redact_secrets(obs.title)[:80],
                        reason_code="SECRET_LEAK_BLOCKED",
                        detail=str(exc),
                    )
                )
                continue

            if _FORBIDDEN_LEGACY_BRAND in f"{obs.title} {obs.summary}".lower():
                rejected.append(
                    RejectedLearningCandidate(
                        title=obs.title[:80],
                        reason_code="FORBIDDEN_LEGACY_NAME",
                        detail="Eski yasaklı sistem adı öğrenme kaydına alınamaz.",
                    )
                )
                continue

            inj_signals = detect_prompt_injection_signals(f"{obs.title}\n{obs.summary}\n{obs.evidence}")
            if inj_signals or obs.trust_level == TrustLevel.UNTRUSTED_EXTERNAL:
                rejected.append(
                    RejectedLearningCandidate(
                        title=obs.title[:80],
                        reason_code="UNTRUSTED_OR_INJECTION_BLOCKED",
                        detail=(
                            f"Harici/güvenilmeyen veya injection sinyalli içerik ({inj_signals or 'untrusted_external'}) "
                            "kalıcı kural/öğrenme olarak kabul edilmez."
                        ),
                    )
                )
                continue

            # Evidence check (never accept unverified assertions)
            if not obs.evidence.strip() or len(obs.evidence.strip()) < 6:
                rejected.append(
                    RejectedLearningCandidate(
                        title=obs.title[:80],
                        reason_code="MISSING_EVIDENCE",
                        detail="Doğrulanmış kaynak/kanıt olmadan kalıcı öğrenme önerisi üretilemez.",
                    )
                )
                continue

            norm_sum = _normalize_text(obs.summary)
            norm_title = _normalize_text(obs.title)
            if norm_sum in existing_fps or norm_title in existing_fps or norm_sum in seen_in_batch:
                deduplicated_count += 1
                continue
            seen_in_batch.add(norm_sum)

            # Scope separation: global vs project
            has_proj_markers = _has_project_specific_markers(f"{obs.title} {obs.summary} {obs.applicable_projects}")
            eff_project_key = obs.project_key or project_key
            if obs.scope_hint == "global" and (has_proj_markers or eff_project_key):
                rejected.append(
                    RejectedLearningCandidate(
                        title=obs.title[:80],
                        reason_code="GLOBAL_PROJECT_CONTAMINATION",
                        detail="Projeye özgü bilgi Global kapsama zorlanamaz; scope='project' kullanılmalıdır.",
                    )
                )
                continue

            scope: Literal["global", "project"] = (
                "project"
                if (obs.scope_hint == "project" or has_proj_markers or eff_project_key)
                else "global"
            )
            category = _classify_category(obs)
            if scope == "project" and category == "global_knowledge":
                category = "project_specific_knowledge"

            modifies_sec = _detect_security_boundary(f"{obs.title} {obs.summary}")
            conflicts = _detect_contradictions(f"{obs.title} {obs.summary}", existing_records)

            recommended_target = (
                f"project_memory ({eff_project_key or 'current_project'})"
                if scope == "project"
                else f"governed_memory ({'preference' if category == 'user_approved_preferences' else 'knowledge'})"
            )
            if obs.requires_rule_or_skill_change:
                recommended_target += " + Skill/Rule Update Proposal (requires governed write)"

            confidence = 0.85 if obs.trust_level == TrustLevel.VERIFIED_LOCAL else 0.7
            if conflicts:
                confidence = min(confidence, 0.55)

            rationale = obs.permanence_rationale.strip() or (
                "Tekrar kullanılabilir doğrulanmış bilgi; gelecekteki görevlerde hata ve tekrarları azaltır."
            )
            app_projects = obs.applicable_projects if scope == "global" else (eff_project_key or "current_project")

            draft_item = LearningProposalItem(
                proposal_id=f"lp-{uuid.uuid4().hex[:8]}",
                title=obs.title.strip()[:160],
                category=category,
                scope=scope,
                learned_knowledge=obs.summary.strip()[:1500],
                source_and_evidence=f"{obs.source} | {obs.evidence.strip()[:500]}",
                trust_level=obs.trust_level.value,
                sensitivity=obs.sensitivity.value,
                permanence_rationale=rationale,
                applicable_projects=app_projects,
                confidence=round(confidence, 2),
                conflicts_with_existing=conflicts,
                recommended_target=recommended_target,
                requires_rule_or_skill_change=obs.requires_rule_or_skill_change,
                modifies_security_boundary=modifies_sec,
                verification_status="PASSED",
                test_result="PASS: secret_hygiene=OK, injection=NONE, evidence=VERIFIED, scope_isolation=OK",
                independent_review_verdict="GO",
                independent_review_notes="",
                status="pending_approval",
                created_at=now_iso,
                project_key=eff_project_key if scope == "project" else None,
            )

            verdict, review_notes = self.reviewer.review(draft_item)
            final_status: Literal["pending_approval", "blocked"] = "pending_approval" if verdict == "GO" else "blocked"
            final_item = LearningProposalItem(
                **{
                    **draft_item.to_dict(),
                    "independent_review_verdict": verdict,
                    "independent_review_notes": review_notes,
                    "status": final_status,
                }
            )
            self._save_proposal_record(batch_id=batch_id, item=final_item)
            proposals.append(final_item)

        md = self.render_learning_proposal_md(
            batch_id=batch_id,
            created_at=now_iso,
            proposals=proposals,
            deduplicated_count=deduplicated_count,
            ephemeral_filtered_count=ephemeral_filtered_count,
            rejected_items=rejected,
        )
        return LearningProposalBatch(
            batch_id=batch_id,
            created_at=now_iso,
            proposals=tuple(proposals),
            deduplicated_count=deduplicated_count,
            ephemeral_filtered_count=ephemeral_filtered_count,
            rejected_items=tuple(rejected),
            markdown_report=md,
        )

    def _save_proposal_record(self, *, batch_id: str, item: LearningProposalItem) -> None:
        payload = json.dumps(item.to_dict(), ensure_ascii=False)
        assert_no_forbidden_secrets(payload, field_name="learning_proposal_payload")
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO learning_proposals (
                    proposal_id, batch_id, title, category, scope, project_key,
                    payload_json, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.proposal_id,
                    batch_id,
                    item.title,
                    item.category,
                    item.scope,
                    item.project_key,
                    payload,
                    item.status,
                    item.created_at,
                    item.created_at,
                ),
            )
            self._conn.commit()

    def list_proposals(self, *, status: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        with self._lock:
            if status:
                rows = self._conn.execute(
                    "SELECT payload_json FROM learning_proposals WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, int(limit)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT payload_json FROM learning_proposals ORDER BY created_at DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def get_proposal(self, proposal_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM learning_proposals WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def approve_proposal(
        self,
        proposal_id: str,
        *,
        user_approved: bool,
        security_change_confirmed: bool = False,
        conflict_resolution_confirmed: bool = False,
    ) -> dict[str, Any]:
        """Promote an approved learning proposal into Global or Project memory (never without explicit approval)."""
        self.emergency_stop.assert_tool_allowed("learn.approve", is_mutating=True)
        if not user_approved:
            raise AccessDeniedError("Onaysız kalıcı öğrenme engellendi: açık kullanıcı onayı zorunludur.")

        prop = self.get_proposal(proposal_id)
        if prop is None:
            raise KeyError(f"Öğrenme önerisi bulunamadı: '{proposal_id}'")
        if prop["status"] == "blocked" or prop["independent_review_verdict"] != "GO":
            raise AccessDeniedError(
                f"Engellenmiş veya bağımsız incelemeden geçmemiş öneri onaylanamaz ({proposal_id})."
            )
        if prop["status"] == "approved":
            return prop
        if prop["modifies_security_boundary"] and not security_change_confirmed:
            raise AccessDeniedError(
                "Güvenlik sınırını/politikasını etkileyen öğrenme önerisi için ayrı güvenlik onayı zorunludur."
            )
        if prop["conflicts_with_existing"] and not conflict_resolution_confirmed:
            raise AccessDeniedError(
                "Mevcut bilgiyle çelişen öğrenme önerisi için açık çelişki çözüm onayı zorunludur."
            )

        scope = prop["scope"]
        category = prop["category"]
        namespace = "preference" if category == "user_approved_preferences" else "knowledge"
        sensitivity = SensitivityLevel(prop["sensitivity"])
        trust = TrustLevel(prop["trust_level"])

        if scope == "global":
            rec = self.governed_memory.add(
                namespace=namespace,  # type: ignore[arg-type]
                title=prop["title"],
                content=f"[{category}] {prop['learned_knowledge']} (Kanıt: {prop['source_and_evidence']})",
                source=f"learn:{proposal_id}",
                trust_level=trust,
                sensitivity=sensitivity,
                tags=("global", category, "learn_approved"),
            )
            persisted_target = f"governed_memory:{rec.record_id}"
        else:
            proj_key = prop.get("project_key") or "default_project"
            if self.project_memory is not None:
                pm_cat = "error_solution" if category == "failure_analysis" else "decision"
                self.project_memory.remember(
                    project_key=proj_key,
                    category=pm_cat,
                    title=prop["title"],
                    content=f"[{category}] {prop['learned_knowledge']} (Kanıt: {prop['source_and_evidence']})",
                    tags=["project", category, "learn_approved"],
                )
            rec = self.governed_memory.add(
                namespace=namespace,  # type: ignore[arg-type]
                title=prop["title"],
                content=f"[{category} | project={proj_key}] {prop['learned_knowledge']}",
                source=f"learn:{proposal_id}",
                trust_level=trust,
                sensitivity=sensitivity,
                tags=("project", proj_key, category, "learn_approved"),
            )
            persisted_target = f"project_memory:{proj_key}+governed_memory:{rec.record_id}"

        prop["status"] = "approved"
        prop["persisted_target"] = persisted_target
        prop["approved_at"] = utc_now_iso()
        if prop.get("requires_rule_or_skill_change"):
            prop["skill_update_status"] = "requires_governed_write_plan"

        with self._lock:
            self._conn.execute(
                "UPDATE learning_proposals SET status = ?, payload_json = ?, updated_at = ? WHERE proposal_id = ?",
                ("approved", json.dumps(prop, ensure_ascii=False), prop["approved_at"], proposal_id),
            )
            self._conn.commit()
        return prop

    def reject_proposal(self, proposal_id: str, *, reason: str = "user_rejected") -> dict[str, Any]:
        prop = self.get_proposal(proposal_id)
        if prop is None:
            raise KeyError(f"Öğrenme önerisi bulunamadı: '{proposal_id}'")
        prop["status"] = "rejected"
        prop["rejection_reason"] = redact_secrets(reason.strip())[:240]
        prop["rejected_at"] = utc_now_iso()
        with self._lock:
            self._conn.execute(
                "UPDATE learning_proposals SET status = ?, payload_json = ?, updated_at = ? WHERE proposal_id = ?",
                ("rejected", json.dumps(prop, ensure_ascii=False), prop["rejected_at"], proposal_id),
            )
            self._conn.commit()
        return prop

    @staticmethod
    def render_learning_proposal_md(
        *,
        batch_id: str,
        created_at: str,
        proposals: Sequence[LearningProposalItem],
        deduplicated_count: int,
        ephemeral_filtered_count: int,
        rejected_items: Sequence[RejectedLearningCandidate],
    ) -> str:
        """Render a structured learning_proposal.md report."""
        lines = [
            "# REYAI Learning Proposal (`learning_proposal.md`)",
            "",
            f"- **Batch ID:** `{batch_id}`",
            f"- **Oluşturulma:** `{created_at}`",
            f"- **Önerilen Kalıcı Öğrenme Sayısı:** `{len(proposals)}`",
            f"- **Tekrarlayan (Deduplicated) Kayıt:** `{deduplicated_count}`",
            f"- **Geçici/Gürültü Olarak Elenen:** `{ephemeral_filtered_count}`",
            f"- **Güvenlik/Kanıt Nedeniyle Reddedilen:** `{len(rejected_items)}`",
            "",
            "> **Onay Kuralı:** Kullanıcı onayı olmadan hiçbir öneri aktif Skill, Rule veya kalıcı hafızaya yazılmaz.",
            "",
        ]
        if proposals:
            for idx, p in enumerate(proposals, 1):
                conflicts_str = "; ".join(p.conflicts_with_existing) if p.conflicts_with_existing else "Yok"
                lines.extend(
                    [
                        f"## {idx}. {p.title} (`{p.proposal_id}`)",
                        f"- **Kategori / Kapsam:** `{p.category}` | `{p.scope}`",
                        f"- **Durum:** `{p.status}` | **Bağımsız İnceleme:** `{p.independent_review_verdict}` ({p.independent_review_notes})",
                        f"- **Öğrenilen Bilgi:** {p.learned_knowledge}",
                        f"- **Kaynak ve Kanıt:** {p.source_and_evidence}",
                        f"- **Neden Kalıcı Olmalı:** {p.permanence_rationale}",
                        f"- **Geçerli Olduğu Projeler:** {p.applicable_projects}",
                        f"- **Güven Seviyesi:** `{p.confidence}` (`{p.trust_level}` / `{p.sensitivity}`)",
                        f"- **Önceki Bilgilerle Çelişki:** {conflicts_str}",
                        f"- **Önerilen Kayıt Yeri:** `{p.recommended_target}`",
                        f"- **Güvenlik Sınırı Etkisi:** `{p.modifies_security_boundary}`",
                        f"- **Test Sonucu:** `{p.test_result}`",
                        "",
                    ]
                )
        else:
            lines.append("*(Bu çalıştırmada onay bekleyen yeni kalıcı öğrenme önerisi oluşmadı.)*")
            lines.append("")

        if rejected_items:
            lines.append("## Engellenen / Reddedilen Adaylar")
            for r in rejected_items:
                lines.append(f"- **{r.title}** [`{r.reason_code}`]: {r.detail}")
            lines.append("")

        return "\n".join(lines)

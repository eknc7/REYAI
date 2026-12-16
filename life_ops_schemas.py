"""Faz E1 & E2 — Kaynaklı hafıza şeması/deposu, günlük/haftalık özetler ve bildirimsel rutin tanımları.

Master Plan §6 E1–E2 sözleşmeleri:
- E1: Oturum (session), görev (task), tercih (preference) ve bilgi (knowledge) hafızası ayrıktır.
  Her kalıcı kayıtta source, created_at, trust_level, sensitivity, owner, expires_at ve
  silme alanları zorunludur. Kullanıcı listeleyebilir, düzeltebilir ve unutturabilir.
  Sırlar, token'lar, ham e-posta ve RAM validation/approval kanıtları kalıcı hafızaya yazılamaz.
  Hafıza okunduğunda model bağlamına yalnızca DATA_ONLY (UntrustedContent) olarak verilir.
- E2: Gün başlangıç/bitiş özeti, haftalık CEO raporu ve rutin tanımları yalnızca öneri/taslak
  üretir; otomatik çalıştırma, bildirim gönderme, takvim veya dosya eylemi kesinlikle yapılmaz.
"""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from data_governance import (
    DataProvenance,
    SecretLeakError,
    SensitivityLevel,
    TrustLevel,
    UntrustedContent,
    assert_no_forbidden_secrets,
    utc_now_iso,
)
from emergency_stop import EmergencyStopController

MemoryNamespace = Literal["session", "task", "preference", "knowledge"]
SummaryPeriod = Literal["day_start", "day_end", "weekly_ceo"]

_VALID_NAMESPACES = frozenset({"session", "task", "preference", "knowledge"})
_VALID_SUMMARY_PERIODS = frozenset({"day_start", "day_end", "weekly_ceo"})

# Ham e-posta (RFC 5322) başlık bloğu tespiti: E1 kuralı gereği ham e-posta hafızaya yazılamaz
_RAW_EMAIL_HEADERS = (
    re.compile(r"(?im)^from:\s+.+$"),
    re.compile(r"(?im)^to:\s+.+$"),
    re.compile(r"(?im)^subject:\s+.+$"),
    re.compile(r"(?im)^(?:dkim-signature|received|message-id|return-path):\s+.+$"),
)


def _assert_not_raw_email(text: str, *, field_name: str) -> None:
    hits = sum(1 for pat in _RAW_EMAIL_HEADERS if pat.search(text))
    if hits >= 2:
        raise SecretLeakError(
            f"E1 güvenlik reddi ({field_name}): Ham e-posta başlık/gövde içeriği kalıcı hafızaya yazılamaz."
        )


@dataclass(frozen=True)
class GovernedMemoryRecord:
    """E1 yönetişimli hafıza kaydı — her kayıt köken, hassasiyet, sahip, sona erme ve silme taşır."""

    record_id: str
    namespace: MemoryNamespace
    title: str
    content: str
    tags: tuple[str, ...]
    provenance: DataProvenance

    def __post_init__(self) -> None:
        if not self.record_id.strip() or not self.title.strip() or not self.content.strip():
            raise ValueError("GovernedMemoryRecord.record_id, title ve content boş olamaz.")
        if self.namespace not in _VALID_NAMESPACES:
            raise ValueError(f"Geçersiz hafıza alanı (namespace): {self.namespace!r}")
        assert_no_forbidden_secrets(self.title, field_name="memory.title")
        assert_no_forbidden_secrets(self.content, field_name="memory.content")
        assert_no_forbidden_secrets(self.tags, field_name="memory.tags")
        _assert_not_raw_email(self.content, field_name="memory.content")

    @property
    def is_deleted(self) -> bool:
        return self.provenance.deleted_at is not None

    def is_expired(self, *, now_iso: str | None = None) -> bool:
        if not self.provenance.expires_at:
            return False
        now_dt = datetime.fromisoformat(now_iso) if now_iso else datetime.now(timezone.utc)
        exp_dt = datetime.fromisoformat(self.provenance.expires_at)
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        return now_dt >= exp_dt

    def as_untrusted_context(self) -> UntrustedContent:
        """Hafıza içeriğini talimat yetkisi olmadan DATA_ONLY zarfına sarar."""
        return UntrustedContent(
            content_kind="memory",
            payload=f"[{self.namespace}] {self.title}: {self.content}",
            provenance=self.provenance,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "namespace": self.namespace,
            "title": self.title,
            "content": self.content,
            "tags": list(self.tags),
            "provenance": self.provenance.to_dict(),
        }


class GovernedMemoryRegistry:
    """Kullanıcının listeleyebildiği, düzeltebildiği ve unutturabildiği yerel hafıza kaydı deposu."""

    def __init__(self) -> None:
        self._records: dict[str, GovernedMemoryRecord] = {}

    def add(
        self,
        *,
        namespace: MemoryNamespace,
        title: str,
        content: str,
        source: str,
        trust_level: TrustLevel = TrustLevel.USER_STATED,
        sensitivity: SensitivityLevel = SensitivityLevel.INTERNAL,
        owner: str = "user",
        expires_at: str | None = None,
        tags: tuple[str, ...] = (),
        record_id: str | None = None,
    ) -> GovernedMemoryRecord:
        rid = record_id or f"mem-{uuid.uuid4().hex[:10]}"
        prov = DataProvenance(
            source=source,
            created_at=utc_now_iso(),
            trust_level=trust_level,
            sensitivity=sensitivity,
            owner=owner,
            expires_at=expires_at,
        )
        rec = GovernedMemoryRecord(
            record_id=rid,
            namespace=namespace,
            title=title,
            content=content,
            tags=tuple(tags),
            provenance=prov,
        )
        self._records[rid] = rec
        return rec

    def list_records(
        self,
        *,
        namespace: MemoryNamespace | None = None,
        include_deleted: bool = False,
        include_expired: bool = False,
        now_iso: str | None = None,
    ) -> list[GovernedMemoryRecord]:
        out: list[GovernedMemoryRecord] = []
        for rec in self._records.values():
            if namespace is not None and rec.namespace != namespace:
                continue
            if not include_deleted and rec.is_deleted:
                continue
            if not include_expired and rec.is_expired(now_iso=now_iso):
                continue
            out.append(rec)
        return out

    def correct_record(
        self,
        record_id: str,
        *,
        new_content: str,
        new_title: str | None = None,
        corrected_by: str = "user",
    ) -> GovernedMemoryRecord:
        existing = self._records.get(record_id)
        if existing is None or existing.is_deleted:
            raise KeyError(f"Aktif hafıza kaydı bulunamadı: {record_id}")
        updated_prov = DataProvenance(
            source=f"corrected_by:{corrected_by}|prev:{existing.provenance.source}",
            created_at=utc_now_iso(),
            trust_level=TrustLevel.USER_STATED,
            sensitivity=existing.provenance.sensitivity,
            owner=existing.provenance.owner,
            expires_at=existing.provenance.expires_at,
            deletable=existing.provenance.deletable,
        )
        updated = GovernedMemoryRecord(
            record_id=existing.record_id,
            namespace=existing.namespace,
            title=new_title if new_title is not None else existing.title,
            content=new_content,
            tags=existing.tags,
            provenance=updated_prov,
        )
        self._records[record_id] = updated
        return updated

    def forget_record(self, record_id: str, *, reason: str = "user_forgot") -> GovernedMemoryRecord:
        """Kullanıcının unutma isteğiyle kaydı mantıksal silinmiş yapar ve aktif görünümden çıkarır."""
        existing = self._records.get(record_id)
        if existing is None:
            raise KeyError(f"Hafıza kaydı bulunamadı: {record_id}")
        deleted_rec = GovernedMemoryRecord(
            record_id=existing.record_id,
            namespace=existing.namespace,
            title="[UNUTULDU]",
            content="[UNUTULDU]",
            tags=(),
            provenance=existing.provenance.mark_deleted(reason=reason),
        )
        self._records[record_id] = deleted_rec
        return deleted_rec

    def purge_expired(self, *, now_iso: str | None = None) -> int:
        """Süresi dolmuş kayıtları bellek deposundan kalıcı olarak temizler."""
        expired_ids = [rid for rid, rec in self._records.items() if rec.is_expired(now_iso=now_iso)]
        for rid in expired_ids:
            del self._records[rid]
        return len(expired_ids)


class GovernedMemoryStore:
    """E1 kalıcı SQLite destekli yönetişimli hafıza deposu (session/task/preference/knowledge).

    Sır, token, RAM validation/approval kanıtı ve ham e-posta SQLite'a asla yazılmaz.
    Kullanıcı listeleme, düzeltme, unutma ve süre dolumu temizliğini güvenle yapar.
    """

    def __init__(
        self,
        db_path: str | Path,
        *,
        emergency_stop: EmergencyStopController | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.emergency_stop = emergency_stop or EmergencyStopController()
        self._conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.execute("PRAGMA secure_delete = ON;")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS governed_memory (
                record_id TEXT PRIMARY KEY,
                namespace TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                tags_json TEXT NOT NULL,
                source TEXT NOT NULL,
                created_at TEXT NOT NULL,
                trust_level TEXT NOT NULL,
                sensitivity TEXT NOT NULL,
                owner TEXT NOT NULL,
                expires_at TEXT,
                deletable INTEGER NOT NULL DEFAULT 1,
                deleted_at TEXT,
                deletion_reason TEXT
            )
            """
        )
        self._conn.commit()

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> GovernedMemoryRecord:
        prov = DataProvenance(
            source=str(row["source"]),
            created_at=str(row["created_at"]),
            trust_level=TrustLevel(str(row["trust_level"])),
            sensitivity=SensitivityLevel(str(row["sensitivity"])),
            owner=str(row["owner"]),
            expires_at=str(row["expires_at"]) if row["expires_at"] is not None else None,
            deletable=bool(row["deletable"]),
            deleted_at=str(row["deleted_at"]) if row["deleted_at"] is not None else None,
            deletion_reason=str(row["deletion_reason"]) if row["deletion_reason"] is not None else None,
        )
        tags = tuple(json.loads(str(row["tags_json"])))
        return GovernedMemoryRecord(
            record_id=str(row["record_id"]),
            namespace=str(row["namespace"]),  # type: ignore[arg-type]
            title=str(row["title"]),
            content=str(row["content"]),
            tags=tags,
            provenance=prov,
        )

    def add(
        self,
        *,
        namespace: MemoryNamespace,
        title: str,
        content: str,
        source: str,
        trust_level: TrustLevel = TrustLevel.USER_STATED,
        sensitivity: SensitivityLevel = SensitivityLevel.INTERNAL,
        owner: str = "user",
        expires_at: str | None = None,
        tags: tuple[str, ...] = (),
        record_id: str | None = None,
    ) -> GovernedMemoryRecord:
        self.emergency_stop.assert_tool_allowed("memory.add", is_mutating=True)
        rid = record_id or f"mem-{uuid.uuid4().hex[:10]}"
        prov = DataProvenance(
            source=source,
            created_at=utc_now_iso(),
            trust_level=trust_level,
            sensitivity=sensitivity,
            owner=owner,
            expires_at=expires_at,
        )
        rec = GovernedMemoryRecord(
            record_id=rid,
            namespace=namespace,
            title=title,
            content=content,
            tags=tuple(tags),
            provenance=prov,
        )
        self._conn.execute(
            """
            INSERT OR REPLACE INTO governed_memory (
                record_id, namespace, title, content, tags_json, source, created_at,
                trust_level, sensitivity, owner, expires_at, deletable, deleted_at, deletion_reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rec.record_id,
                rec.namespace,
                rec.title,
                rec.content,
                json.dumps(list(rec.tags), ensure_ascii=False),
                prov.source,
                prov.created_at,
                prov.trust_level.value,
                prov.sensitivity.value,
                prov.owner,
                prov.expires_at,
                1 if prov.deletable else 0,
                prov.deleted_at,
                prov.deletion_reason,
            ),
        )
        self._conn.commit()
        return rec

    def list_records(
        self,
        *,
        namespace: MemoryNamespace | None = None,
        include_deleted: bool = False,
        include_expired: bool = False,
        now_iso: str | None = None,
    ) -> list[GovernedMemoryRecord]:
        self.emergency_stop.assert_tool_allowed("memory.list", is_mutating=False)
        if namespace is not None:
            rows = self._conn.execute(
                "SELECT * FROM governed_memory WHERE namespace = ? ORDER BY created_at ASC",
                (namespace,),
            ).fetchall()
        else:
            rows = self._conn.execute("SELECT * FROM governed_memory ORDER BY created_at ASC").fetchall()
        out: list[GovernedMemoryRecord] = []
        for row in rows:
            rec = self._row_to_record(row)
            if not include_deleted and rec.is_deleted:
                continue
            if not include_expired and rec.is_expired(now_iso=now_iso):
                continue
            out.append(rec)
        return out

    def correct_record(
        self,
        record_id: str,
        *,
        new_content: str,
        new_title: str | None = None,
        corrected_by: str = "user",
    ) -> GovernedMemoryRecord:
        self.emergency_stop.assert_tool_allowed("memory.correct", is_mutating=True)
        row = self._conn.execute(
            "SELECT * FROM governed_memory WHERE record_id = ?", (record_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"Hafıza kaydı bulunamadı: {record_id}")
        existing = self._row_to_record(row)
        if existing.is_deleted:
            raise KeyError(f"Silinmiş hafıza kaydı düzeltilemez: {record_id}")
        updated_prov = DataProvenance(
            source=f"corrected_by:{corrected_by}|prev:{existing.provenance.source}",
            created_at=utc_now_iso(),
            trust_level=TrustLevel.USER_STATED,
            sensitivity=existing.provenance.sensitivity,
            owner=existing.provenance.owner,
            expires_at=existing.provenance.expires_at,
            deletable=existing.provenance.deletable,
        )
        updated = GovernedMemoryRecord(
            record_id=existing.record_id,
            namespace=existing.namespace,
            title=new_title if new_title is not None else existing.title,
            content=new_content,
            tags=existing.tags,
            provenance=updated_prov,
        )
        self._conn.execute(
            """
            UPDATE governed_memory
               SET title = ?, content = ?, source = ?, created_at = ?, trust_level = ?
             WHERE record_id = ?
            """,
            (
                updated.title,
                updated.content,
                updated_prov.source,
                updated_prov.created_at,
                updated_prov.trust_level.value,
                updated.record_id,
            ),
        )
        self._conn.commit()
        return updated

    def forget_record(self, record_id: str, *, reason: str = "user_forgot") -> GovernedMemoryRecord:
        """Kullanıcının unutma isteğinde içeriği SQLite'tan siler ve mantıksal silindi işaretler."""
        self.emergency_stop.assert_tool_allowed("memory.forget", is_mutating=True)
        row = self._conn.execute(
            "SELECT * FROM governed_memory WHERE record_id = ?", (record_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"Hafıza kaydı bulunamadı: {record_id}")
        existing = self._row_to_record(row)
        deleted_prov = existing.provenance.mark_deleted(reason=reason)
        deleted_rec = GovernedMemoryRecord(
            record_id=existing.record_id,
            namespace=existing.namespace,
            title="[UNUTULDU]",
            content="[UNUTULDU]",
            tags=(),
            provenance=deleted_prov,
        )
        self._conn.execute(
            """
            UPDATE governed_memory
               SET title = ?, content = ?, tags_json = '[]', deleted_at = ?, deletion_reason = ?
             WHERE record_id = ?
            """,
            (
                deleted_rec.title,
                deleted_rec.content,
                deleted_prov.deleted_at,
                deleted_prov.deletion_reason,
                deleted_rec.record_id,
            ),
        )
        self._conn.commit()
        return deleted_rec

    def purge_expired(self, *, now_iso: str | None = None) -> int:
        """Süresi dolmuş kayıtları SQLite deposundan kalıcı temizler."""
        self.emergency_stop.assert_tool_allowed("memory.purge_expired", is_mutating=True)
        rows = self._conn.execute(
            "SELECT * FROM governed_memory WHERE expires_at IS NOT NULL"
        ).fetchall()
        expired_ids = [
            str(row["record_id"])
            for row in rows
            if self._row_to_record(row).is_expired(now_iso=now_iso)
        ]
        if expired_ids:
            self._conn.executemany(
                "DELETE FROM governed_memory WHERE record_id = ?",
                [(rid,) for rid in expired_ids],
            )
            self._conn.commit()
        return len(expired_ids)

    def as_untrusted_context_bundle(
        self,
        *,
        namespace: MemoryNamespace | None = None,
        now_iso: str | None = None,
    ) -> list[str]:
        """Aktif kayıtları yalnızca DATA_ONLY zarflı bağlam blokları olarak döndürür."""
        recs = self.list_records(namespace=namespace, now_iso=now_iso)
        return [r.as_untrusted_context().render_for_model_context() for r in recs]


@dataclass(frozen=True)
class SummaryReport:
    """E2 günlük başlangıç/bitiş veya haftalık CEO öneri özeti (bildirim/dış eylem yok)."""

    summary_id: str
    period: SummaryPeriod
    date_label: str
    highlights: tuple[str, ...]
    open_risks: tuple[str, ...]
    suggested_next_actions: tuple[str, ...]
    provenance: DataProvenance
    pending_decisions: tuple[str, ...] = ()
    project_status: tuple[str, ...] = ()
    test_health: str = "veri yok"
    resource_usage: str = "veri yok"
    advisory_only: bool = True
    notification_sent: bool = False

    def __post_init__(self) -> None:
        if self.period not in _VALID_SUMMARY_PERIODS:
            raise ValueError(f"Geçersiz özet periyodu: {self.period!r}")
        if not self.advisory_only or self.notification_sent:
            raise ValueError("E2 güvenlik kuralı: Özetler yalnız öneri üretir; bildirim/eylem gönderemez.")
        if not self.summary_id.strip() or not self.date_label.strip():
            raise ValueError("SummaryReport.summary_id ve date_label boş olamaz.")
        assert_no_forbidden_secrets(
            [
                self.highlights,
                self.open_risks,
                self.suggested_next_actions,
                self.pending_decisions,
                self.project_status,
                self.test_health,
                self.resource_usage,
            ],
            field_name="summary_report",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary_id": self.summary_id,
            "period": self.period,
            "date_label": self.date_label,
            "highlights": list(self.highlights),
            "pending_decisions": list(self.pending_decisions),
            "project_status": list(self.project_status),
            "test_health": self.test_health,
            "resource_usage": self.resource_usage,
            "open_risks": list(self.open_risks),
            "suggested_next_actions": list(self.suggested_next_actions),
            "advisory_only": self.advisory_only,
            "notification_sent": self.notification_sent,
            "provenance": self.provenance.to_dict(),
        }

    def to_markdown(self) -> str:
        titles = {
            "day_start": "Gün Başlangıç Özeti",
            "day_end": "Gün Sonu Özeti",
            "weekly_ceo": "Haftalık CEO Raporu",
        }
        return "\n".join(
            [
                f"# {titles[self.period]} — {self.date_label} (`{self.summary_id}`)",
                "",
                "- **Mod:** Yalnız öneri/rapor (`advisory_only=True`, bildirim/takvim/otomatik eylem yok)",
                f"- **Test Sağlığı:** {self.test_health}",
                f"- **Kaynak Kullanımı:** {self.resource_usage}",
                "",
                "## Öne Çıkanlar",
                *(f"- {h}" for h in (self.highlights or ("Kayıt yok.",))),
                "",
                "## Bekleyen Kararlar",
                *(f"- {d}" for d in (self.pending_decisions or ("Bekleyen karar yok.",))),
                "",
                "## Proje Durumu",
                *(f"- {p}" for p in (self.project_status or ("Kayıt yok.",))),
                "",
                "## Açık Riskler",
                *(f"- {r}" for r in (self.open_risks or ("Risk kaydedilmedi.",))),
                "",
                "## Önerilen Sonraki Adımlar",
                *(f"- {a}" for a in (self.suggested_next_actions or ("Öneri yok.",))),
                "",
            ]
        )


@dataclass(frozen=True)
class RoutineSpec:
    """E2 bildirimsel rutin tanımı — otomatik yürütme ve bildirim fail-closed kapalıdır."""

    routine_id: str
    name: str
    schedule_hint: str  # Yalnız bildirimsel açıklama (ör. "weekday 09:00"); zamanlayıcı başlatmaz
    output_kind: SummaryPeriod
    allowed_risk_class: str = "R0"
    auto_execute: bool = False
    allow_notifications: bool = False
    allow_external_actions: bool = False
    requires_user_approval_for_side_effects: bool = True
    provenance: DataProvenance | None = None

    def __post_init__(self) -> None:
        if not self.routine_id.strip() or not self.name.strip():
            raise ValueError("RoutineSpec.routine_id ve name boş olamaz.")
        if self.auto_execute:
            raise ValueError("E2 güvenlik kuralı: Bu aşamada otomatik rutin çalıştırma kapalıdır (auto_execute=False).")
        if self.allow_notifications or self.allow_external_actions:
            raise ValueError("E2 güvenlik kuralı: Rutin tanımı bildirim veya dış eylem açamaz.")
        if not self.requires_user_approval_for_side_effects:
            raise ValueError("E2 güvenlik kuralı: Yan etkiler için kullanıcı onayı zorunludur.")
        if self.allowed_risk_class not in {"R0", "R1"}:
            raise ValueError("E2 güvenlik kuralı: Rutin taslakları en fazla R0/R1 olabilir.")
        assert_no_forbidden_secrets([self.name, self.schedule_hint], field_name="routine_spec")

    def to_dict(self) -> dict[str, Any]:
        return {
            "routine_id": self.routine_id,
            "name": self.name,
            "schedule_hint": self.schedule_hint,
            "output_kind": self.output_kind,
            "allowed_risk_class": self.allowed_risk_class,
            "auto_execute": self.auto_execute,
            "allow_notifications": self.allow_notifications,
            "allow_external_actions": self.allow_external_actions,
            "requires_user_approval_for_side_effects": self.requires_user_approval_for_side_effects,
            "provenance": self.provenance.to_dict() if self.provenance else None,
        }

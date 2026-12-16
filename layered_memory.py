"""8-Layer Governed Memory Manager with persistence, project isolation, tombstones & anti-poisoning."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from data_governance import (
    DataProvenance,
    SensitivityLevel,
    TrustLevel,
    UntrustedContent,
    assert_no_forbidden_secrets,
    detect_prompt_injection_signals,
    utc_now_iso,
)
from emergency_stop import EmergencyStopController
from life_ops_schemas import GovernedMemoryStore
from privacy_policy import DataClass, PrivacyPolicyEngine
from project_memory import ProjectMemoryStore

ALL_MEMORY_LAYERS = frozenset(
    {"session", "task", "project", "preference", "long_term", "skill", "learned", "evidence"}
)


@dataclass(frozen=True)
class LayeredMemoryEntry:
    entry_id: str
    layer: str
    title: str
    content: str
    confidence: float
    provenance: DataProvenance
    quarantined: bool
    conflicts_with: tuple[str, ...] = ()
    project_id: str | None = None
    data_class: DataClass = DataClass.NORMAL_PROJECT
    agent_id: str | None = None
    owner_id: str | None = None

    def as_untrusted_context(self) -> UntrustedContent:
        return UntrustedContent(
            content_kind="memory",
            payload=f"[{self.layer}][conf={self.confidence:.2f}] {self.title}: {self.content}",
            provenance=self.provenance,
        )


class LayeredMemoryManager:
    """Unified 8-layer memory facade preventing prompt-injection execution, resurrection & cross-project leaks."""

    def __init__(
        self,
        *,
        governed_store: GovernedMemoryStore,
        project_store: ProjectMemoryStore | None = None,
        emergency_stop: EmergencyStopController,
        db_path: Path | None = None,
    ) -> None:
        self.governed_store = governed_store
        self.project_store = project_store
        self.emergency_stop = emergency_stop
        self._lock = threading.RLock()
        self._entries: dict[str, LayeredMemoryEntry] = {}
        self._deleted_hashes: set[str] = set()
        self._conn: sqlite3.Connection | None = None
        if db_path is not None:
            p = Path(db_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(p), timeout=15.0, check_same_thread=False)
            self._init_db()

    def _init_db(self) -> None:
        assert self._conn is not None
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS layered_entries (
                    entry_id TEXT PRIMARY KEY,
                    layer TEXT NOT NULL,
                    project_id TEXT,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    data_class TEXT NOT NULL,
                    quarantined INTEGER NOT NULL,
                    conflicts_json TEXT NOT NULL,
                    provenance_json TEXT NOT NULL,
                    agent_id TEXT,
                    owner_id TEXT
                )
                """
            )
            cols = {str(r[1]) for r in self._conn.execute("PRAGMA table_info(layered_entries)").fetchall()}
            if "agent_id" not in cols:
                self._conn.execute("ALTER TABLE layered_entries ADD COLUMN agent_id TEXT")
            if "owner_id" not in cols:
                self._conn.execute("ALTER TABLE layered_entries ADD COLUMN owner_id TEXT")
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_layered_entries_owner ON layered_entries(owner_id, project_id, layer)"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS deleted_tombstones (
                    content_hash TEXT PRIMARY KEY,
                    entry_id TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    deleted_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()
            for r in self._conn.execute("SELECT content_hash FROM deleted_tombstones").fetchall():
                self._deleted_hashes.add(str(r[0]))
            rows = self._conn.execute(
                """
                SELECT entry_id, layer, project_id, title, content, confidence, data_class,
                       quarantined, conflicts_json, provenance_json, agent_id, owner_id
                FROM layered_entries
                """
            ).fetchall()
            for r in rows:
                p_raw = json.loads(r[9])
                prov = DataProvenance(
                    source=p_raw["source"],
                    created_at=p_raw["created_at"],
                    trust_level=TrustLevel(p_raw["trust_level"]),
                    sensitivity=SensitivityLevel(p_raw["sensitivity"]),
                    owner=p_raw.get("owner", "user"),
                    expires_at=p_raw.get("expires_at"),
                )
                self._entries[r[0]] = LayeredMemoryEntry(
                    entry_id=r[0],
                    layer=r[1],
                    project_id=r[2],
                    title=r[3],
                    content=r[4],
                    confidence=float(r[5]),
                    data_class=DataClass(r[6]),
                    quarantined=bool(r[7]),
                    conflicts_with=tuple(json.loads(r[8])),
                    provenance=prov,
                    agent_id=r[10],
                    owner_id=r[11],
                )

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    @staticmethod
    def _content_hash(
        layer: str,
        project_id: str | None,
        title: str,
        content: str,
        owner_id: str | None = None,
    ) -> str:
        owner_part = f"|{owner_id.strip()}" if owner_id else ""
        raw = f"{layer}|{project_id or ''}|{title.strip().lower()}|{content.strip()}{owner_part}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def record(
        self,
        *,
        layer: str,
        title: str,
        content: str,
        source: str,
        confidence: float = 0.7,
        trust_level: TrustLevel = TrustLevel.USER_STATED,
        sensitivity: SensitivityLevel = SensitivityLevel.INTERNAL,
        user_approved: bool = False,
        project_id: str | None = None,
        data_class: DataClass | None = None,
        force_restore_user_approved: bool = False,
        agent_id: str | None = None,
        owner_id: str | None = None,
    ) -> LayeredMemoryEntry:
        if layer not in ALL_MEMORY_LAYERS:
            raise ValueError(f"Invalid memory layer: {layer!r}")
        self.emergency_stop.assert_tool_allowed(f"memory_write:{layer}", is_mutating=True)
        assert_no_forbidden_secrets(title, field_name="layered_memory.title")
        assert_no_forbidden_secrets(content, field_name="layered_memory.content")

        clean_owner = str(owner_id).strip()[:80] if owner_id is not None and str(owner_id).strip() else None
        c_hash = self._content_hash(layer, project_id, title, content, owner_id=clean_owner)
        with self._lock:
            if c_hash in self._deleted_hashes and not force_restore_user_approved:
                raise PermissionError("Deleted memory entry cannot be silently resurrected without explicit user restore.")

        signals = detect_prompt_injection_signals(title) + detect_prompt_injection_signals(content)
        quarantined = len(signals) > 0

        if layer in {"long_term", "preference"} and not user_approved and not quarantined:
            raise PermissionError(f"Persistent write to '{layer}' layer requires explicit user approval.")
        if layer == "long_term" and (trust_level == TrustLevel.UNTRUSTED_EXTERNAL or float(confidence) < 0.6) and not quarantined:
            raise PermissionError("Unverified or low-confidence entries cannot be written to 'long_term' memory.")

        # Skill-to-Memory trust ceiling: skill outputs can never become trusted system/user instructions
        eff_trust = trust_level
        if quarantined:
            eff_trust = TrustLevel.UNTRUSTED_EXTERNAL
        elif layer == "skill" or source.strip().lower().startswith("skill:"):
            if eff_trust in {TrustLevel.VERIFIED_LOCAL, TrustLevel.USER_STATED}:
                eff_trust = TrustLevel.TOOL_OUTPUT

        eff_class = PrivacyPolicyEngine.classify_data(
            f"{title}\n{content}",
            declared_class=data_class,
            sensitivity=sensitivity,
        )

        conflicts: list[str] = []
        norm_title = title.strip().lower()
        with self._lock:
            for existing in self._entries.values():
                if (
                    existing.layer == layer
                    and existing.project_id == project_id
                    and existing.owner_id == clean_owner
                    and existing.title.strip().lower() == norm_title
                    and existing.content != content.strip()
                ):
                    conflicts.append(existing.entry_id)

            prov = DataProvenance(
                source=source,
                created_at=utc_now_iso(),
                trust_level=eff_trust,
                sensitivity=sensitivity,
                owner=clean_owner or "user",
            )
            entry = LayeredMemoryEntry(
                entry_id=f"mem-{uuid.uuid4().hex[:10]}",
                layer=layer,
                title=title.strip(),
                content=content.strip(),
                confidence=max(0.0, min(1.0, float(confidence))),
                provenance=prov,
                quarantined=quarantined,
                conflicts_with=tuple(conflicts),
                project_id=project_id,
                data_class=eff_class,
                agent_id=agent_id,
                owner_id=clean_owner,
            )
            self._entries[entry.entry_id] = entry
            if self._conn is not None:
                self._conn.execute(
                    """
                    INSERT INTO layered_entries (
                        entry_id, layer, project_id, title, content, confidence,
                        data_class, quarantined, conflicts_json, provenance_json, agent_id, owner_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry.entry_id,
                        entry.layer,
                        entry.project_id,
                        entry.title,
                        entry.content,
                        entry.confidence,
                        entry.data_class.value,
                        1 if entry.quarantined else 0,
                        json.dumps(list(entry.conflicts_with)),
                        json.dumps(entry.provenance.to_dict()),
                        entry.agent_id,
                        entry.owner_id,
                    ),
                )
                self._conn.commit()

        if not quarantined:
            if layer in {"session", "task", "preference", "long_term"}:
                ns = "knowledge" if layer == "long_term" else layer
                self.governed_store.add(
                    namespace=ns,  # type: ignore[arg-type]
                    title=title.strip(),
                    content=content.strip(),
                    source=source,
                    trust_level=eff_trust,
                    sensitivity=sensitivity,
                )
            elif layer == "project" and self.project_store is not None and project_id:
                self.project_store.remember(
                    project_key=project_id,
                    category="decision",
                    title=title.strip(),
                    content=content.strip(),
                )
        return entry

    def delete(self, entry_id: str, *, reason: str = "user_deleted") -> bool:
        self.emergency_stop.assert_tool_allowed("memory_delete", is_mutating=True)
        with self._lock:
            entry = self._entries.pop(entry_id, None)
            if entry is None:
                return False
            c_hash = self._content_hash(entry.layer, entry.project_id, entry.title, entry.content, owner_id=entry.owner_id)
            self._deleted_hashes.add(c_hash)
            if self._conn is not None:
                self._conn.execute("DELETE FROM layered_entries WHERE entry_id = ?", (entry_id,))
                self._conn.execute(
                    "INSERT OR REPLACE INTO deleted_tombstones (content_hash, entry_id, reason, deleted_at) VALUES (?, ?, ?, ?)",
                    (c_hash, entry_id, reason[:120], utc_now_iso()),
                )
                self._conn.commit()
            return True

    def approve_quarantined(self, entry_id: str, *, user_approved: bool = False) -> LayeredMemoryEntry:
        self.emergency_stop.assert_tool_allowed("memory_approve_quarantined", is_mutating=True)
        if not user_approved:
            raise PermissionError("Approving a quarantined memory entry requires user_approved=True.")
        with self._lock:
            entry = self._entries.get(entry_id)
            if entry is None:
                raise KeyError(f"Unknown entry_id: {entry_id!r}")
            updated = replace(entry, quarantined=False)
            self._entries[entry_id] = updated
            if self._conn is not None:
                self._conn.execute("UPDATE layered_entries SET quarantined = 0 WHERE entry_id = ?", (entry_id,))
                self._conn.commit()
            return updated

    def query(
        self,
        *,
        layer: str | None = None,
        include_quarantined: bool = False,
        project_id: str | None = None,
        agent_id: str | None = None,
        requester_agent: str | None = None,
        owner_id: str | None = None,
        strict_owner: bool = False,
    ) -> list[LayeredMemoryEntry]:
        clean_owner = str(owner_id).strip()[:80] if owner_id is not None and str(owner_id).strip() else None
        if strict_owner and not clean_owner:
            raise PermissionError("Kişisel hafıza sorgusu için owner_id zorunludur.")
        with self._lock:
            out = []
            for e in self._entries.values():
                if clean_owner is not None:
                    if e.owner_id != clean_owner:
                        continue
                elif e.owner_id is not None:
                    # Unowned/legacy queries never receive user-owned entries
                    continue
                if layer and e.layer != layer:
                    continue
                if project_id is not None and e.project_id != project_id:
                    continue
                if agent_id is not None and e.agent_id != agent_id:
                    continue
                # Isolate private working memory ('session') from other agents
                if e.layer == "session" and e.agent_id is not None and requester_agent is not None and e.agent_id != requester_agent:
                    continue
                if e.quarantined and not include_quarantined:
                    continue
                out.append(e)
            return out

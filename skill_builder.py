"""REYAI Phase J (J4) — Natural-Language Skill Builder & Professional Profiles.

Layer B of REYAI Personalization (distinct from Personal Knowledge RAG and LoRA/QLoRA fine-tuning):
- Allows non-technical users to teach REYAI *how* to perform work (rules, steps, output format)
  in plain natural language.
- Generates a structured `draft` Skill with a plain-Turkish `preview_summary` and requires
  explicit user approval (`user_approved=True`, challenge-gated at HTTP layer) before activation.
- Enforces strict per-user (`owner_id`) isolation for `personal`, `professional`, and `corporate`
  skills while allowing `general` skills to be shared safely.
- Rejects secrets and prompt-injection attempts fail-closed (`SkillSecurityError`).
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any

from data_governance import assert_no_forbidden_secrets, detect_prompt_injection_signals, utc_now_iso
from emergency_stop import EmergencyStopController
from skill_manager import SkillSecurityError

VALID_SKILL_CLASSIFICATIONS = frozenset({"general", "personal", "professional", "corporate"})
VALID_USER_SKILL_STATUSES = frozenset({"draft", "pending_approval", "active", "inactive", "disabled", "archived"})
_OUTPUT_FORMAT_FORBIDDEN_RE = re.compile(
    r"(?i)(?:\b(?:system|developer|assistant)\s*:|\bignore\b|\bbypass\b|\bsudo\b|\bexec\b|\beval\b|<script|[\r\n\x00])"
)
_OUTPUT_FORMAT_ALLOWED_CHARS_RE = re.compile(
    r"^[A-Za-z0-9\u00C0-\u024F\s.,:;+\-/()\[\]>'\"%]{1,200}$"
)

_ALLOWED_READONLY_TOOLS = frozenset(
    {
        "knowledge_search",
        "inspect_project_docs",
        "workspace_list_files",
        "workspace_read_file",
        "system_health_readonly",
        "skills_list_readonly",
    }
)

_BOILERPLATE_DOC_STEP = "Kullanılan bilgi tabanı belgelerini ve kuralları kaynak göstererek doğrula."

_SKILL_DOCUMENT_CUES: tuple[str, ...] = (
    "belge",
    "dosya",
    "pdf",
    "docx",
    "xlsx",
    "sözleşme",
    "sozlesme",
    "rapor",
    "fatura",
    "doküman",
    "dokuman",
    "alıntı",
    "alinti",
    "kanıt",
    "kanit",
    "rag",
    "tablo",
    "excel",
    "csv",
)


def skill_requires_documents(skill: dict[str, Any]) -> bool:
    """Return True if a user skill explicitly references or requires uploaded documents (RAG)."""
    if not isinstance(skill, dict):
        return False
    source_docs = skill.get("source_document_ids") or []
    if isinstance(source_docs, (list, tuple)) and any(str(d).strip() for d in source_docs):
        return True
    custom_steps = [
        str(step).strip()
        for step in (skill.get("workflow_steps") or [])
        if str(step).strip() and str(step).strip() != _BOILERPLATE_DOC_STEP
    ]
    hay_parts = [
        str(skill.get("name") or ""),
        str(skill.get("purpose") or ""),
        str(skill.get("description") or ""),
        str(skill.get("output_format") or ""),
        " ".join(custom_steps),
    ]
    hay = " ".join(hay_parts).replace("İ", "i").replace("I", "ı").lower()
    return any(cue in hay for cue in _SKILL_DOCUMENT_CUES)


def _bump_patch_version(version: str) -> str:
    parts = str(version or "1.0.0").strip().split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return "1.0.1"
    return f"{parts[0]}.{parts[1]}.{int(parts[2]) + 1}"


def _slug_name(text: str) -> str:
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    ascii_txt = text.translate(tr_map).lower()
    words = re.findall(r"[a-z0-9]+", ascii_txt)[:5]
    slug = "-".join(words).strip("-")
    return slug[:60] if len(slug) >= 3 else f"beceri-{uuid.uuid4().hex[:6]}"


def _extract_triggers(instruction: str) -> list[str]:
    tr_stop = {
        "ve",
        "veya",
        "ile",
        "için",
        "olarak",
        "göre",
        "bir",
        "bu",
        "şu",
        "daha",
        "çok",
        "her",
        "olan",
        "hazırla",
        "oluştur",
        "yap",
        "kullan",
    }
    words = [w.lower() for w in re.findall(r"[A-Za-z0-9\u00C0-\u024F]{3,}", instruction.replace("İ", "i").replace("I", "ı"))]
    seen: list[str] = []
    for w in words:
        if w not in tr_stop and w not in seen:
            seen.append(w)
        if len(seen) >= 8:
            break
    return seen or ["genel", "rapor"]


def _infer_output_format(instruction: str) -> str:
    low = instruction.lower()
    if "tablo" in low or "excel" in low or "csv" in low:
        return "Başlıklı özet + yapılandırılmış tablo (Markdown/CSV uyumlu) + kaynak/kural kontrol listesi"
    if "bakım planı" in low or "vaka" in low:
        return "Tanılama Özeti -> Hedefler -> Uygulama Adımları -> Değerlendirme ve Kaynaklar"
    if "sözleşme" in low or "hukuk" in low or "madde" in low:
        return "Madde Bazlı İnceleme -> Risk/Eksik Özeti -> Önerilen Revizyonlar -> Kaynak Referansları"
    if "rapor" in low or "özet" in low:
        return "Yönetici Özeti -> Bulgular/Hesaplamalar -> Sonuç ve Öneriler -> Kaynakça"
    return "Yapılandırılmış, kaynaklı ve adım adım Türkçe yanıt"


def _extract_workflow_steps(instruction: str) -> list[str]:
    raw_clauses = [
        c.strip(" .;-")
        for c in re.split(r"[\n.;]+", instruction)
        if len(c.strip(" .;-")) >= 8
    ]
    steps = [f"Kullanıcı kuralı uygula: {c[:180]}" for c in raw_clauses[:6]]
    if not steps:
        steps = [f"Görevi şu kurala göre yürüt: {instruction.strip()[:180]}"]
    steps.append("Kullanılan bilgi tabanı belgelerini ve kuralları kaynak göstererek doğrula.")
    return steps


class SkillBuilderEngine:
    """User-friendly natural-language Skill Builder & Professional Profile store."""

    def __init__(self, db_path: Path, *, emergency_stop: EmergencyStopController) -> None:
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.emergency_stop = emergency_stop
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        self._init_db()

    def _init_db(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_skills (
                    skill_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    classification TEXT NOT NULL,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    purpose TEXT NOT NULL,
                    triggers_json TEXT NOT NULL,
                    input_expectations_json TEXT NOT NULL,
                    workflow_steps_json TEXT NOT NULL,
                    output_format TEXT NOT NULL,
                    allowed_tools_json TEXT NOT NULL,
                    permission_boundaries_json TEXT NOT NULL,
                    source_document_ids_json TEXT NOT NULL,
                    version TEXT NOT NULL,
                    version_history_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    preview_summary TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    approved_by TEXT,
                    approved_at TEXT,
                    is_system_global INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            cols = {str(r[1]) for r in self._conn.execute("PRAGMA table_info(user_skills)").fetchall()}
            if "approved_by" not in cols:
                self._conn.execute("ALTER TABLE user_skills ADD COLUMN approved_by TEXT")
            if "approved_at" not in cols:
                self._conn.execute("ALTER TABLE user_skills ADD COLUMN approved_at TEXT")
            if "is_system_global" not in cols:
                self._conn.execute("ALTER TABLE user_skills ADD COLUMN is_system_global INTEGER NOT NULL DEFAULT 0")
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_user_skills_owner ON user_skills(owner_id, classification, status)"
            )
            self._conn.execute("PRAGMA user_version = 2")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS professional_profiles (
                    profile_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL UNIQUE,
                    profession TEXT NOT NULL,
                    display_title TEXT NOT NULL,
                    working_rules_json TEXT NOT NULL,
                    output_preferences TEXT NOT NULL,
                    default_scope TEXT NOT NULL,
                    linked_skill_ids_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None  # type: ignore[assignment]

    @staticmethod
    def _clean_owner(owner_id: str) -> str:
        clean = str(owner_id or "").strip()
        if not clean:
            raise ValueError("owner_id boş olamaz.")
        return clean[:80]

    @staticmethod
    def _validate_security_text(text: str, *, field_name: str) -> None:
        assert_no_forbidden_secrets(text, field_name=field_name)
        hits = detect_prompt_injection_signals(text)
        if hits:
            raise SkillSecurityError(
                f"Güvenlik reddi ({field_name}): Zararlı talimat veya yetki atlatma kalıbı engellendi ({', '.join(hits)})."
            )

    @classmethod
    def _validate_output_format(cls, fmt: str) -> str:
        clean = str(fmt or "").strip()
        if not clean:
            raise ValueError("output_format boş olamaz.")
        cls._validate_security_text(clean, field_name="output_format")
        if _OUTPUT_FORMAT_FORBIDDEN_RE.search(clean) or not _OUTPUT_FORMAT_ALLOWED_CHARS_RE.match(clean):
            raise SkillSecurityError(
                "Güvenlik reddi (output_format): Geçersiz karakter veya sistem talimatı geçersiz kılma kalıbı engellendi."
            )
        return clean

    @staticmethod
    def _row_to_skill(r: tuple[Any, ...]) -> dict[str, Any]:
        sk = {
            "skill_id": r[0],
            "owner_id": r[1],
            "classification": r[2],
            "name": r[3],
            "description": r[4],
            "purpose": r[5],
            "triggers": json.loads(r[6]),
            "input_expectations": json.loads(r[7]),
            "workflow_steps": json.loads(r[8]),
            "output_format": r[9],
            "allowed_tools": json.loads(r[10]),
            "permission_boundaries": json.loads(r[11]),
            "source_document_ids": json.loads(r[12]),
            "version": r[13],
            "version_history": json.loads(r[14]),
            "status": r[15],
            "preview_summary": r[16],
            "created_at": r[17],
            "updated_at": r[18],
            "approved_by": r[19] if len(r) > 19 else None,
            "approved_at": r[20] if len(r) > 20 else None,
            "is_system_global": bool(r[21]) if len(r) > 21 else False,
        }
        sk["requires_documents"] = skill_requires_documents(sk)
        return sk

    def create_draft_from_natural_language(
        self,
        *,
        owner_id: str,
        instruction: str,
        classification: str = "professional",
        name_hint: str | None = None,
        source_document_ids: tuple[str, ...] | list[str] = (),
        output_format: str | None = None,
    ) -> dict[str, Any]:
        """Analyze a plain-language workflow description and build a draft Skill for user review."""
        self.emergency_stop.assert_tool_allowed("skill_builder.create_draft", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        clean_inst = str(instruction or "").strip()
        if len(clean_inst) < 10:
            raise ValueError("Beceri tanımı en az 10 karakter olmalıdır.")
        self._validate_security_text(clean_inst, field_name="skill_instruction")
        if name_hint:
            self._validate_security_text(name_hint, field_name="skill_name")

        cls = str(classification or "professional").strip().lower()
        if cls not in VALID_SKILL_CLASSIFICATIONS:
            raise ValueError(f"Geçersiz beceri sınıfı: {classification!r}")

        name = (str(name_hint).strip()[:80] if name_hint and str(name_hint).strip() else _slug_name(clean_inst))
        triggers = _extract_triggers(clean_inst)
        steps = _extract_workflow_steps(clean_inst)
        raw_fmt = str(output_format).strip() if output_format and str(output_format).strip() else _infer_output_format(clean_inst)
        fmt = self._validate_output_format(raw_fmt)
        allowed_tools = ["knowledge_search", "inspect_project_docs"]
        if any(k in clean_inst.lower() for k in ("excel", "csv", "dosya", "rapor", "tablo", "hesap")):
            allowed_tools.extend(["workspace_list_files", "workspace_read_file"])
        allowed_tools = [t for t in allowed_tools if t in _ALLOWED_READONLY_TOOLS]
        boundaries = [
            f"Yalnızca '{clean_owner}' kullanıcısının yetkili bilgi tabanına erişebilir.",
            "Onaysız dış veri aktarımı (bulut egress) yapamaz.",
            "Kill Switch veya salt-okunur modu devre dışı bırakamaz.",
        ]
        doc_ids = [str(d).strip() for d in source_document_ids if str(d).strip()]
        purpose = clean_inst[:240]
        description = f"[{cls}] {clean_inst[:200]}"
        preview = (
            f"REYAI '{name}' becerisini ({cls}) şu şekilde uygulayacak:\n"
            f"- Tetikleyiciler: {', '.join(triggers)}\n"
            f"- Adımlar: {' -> '.join(steps[:3])}\n"
            f"- Çıktı Formatı: {fmt}\n"
            f"- Yetki Sınırı: Yalnızca sahip ({clean_owner}) verileri içinde çalışır."
        )

        skill_id = f"usk-{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        history = [{"version": "1.0.0", "updated_at": now, "action": "draft_created", "actor": clean_owner, "note": "Doğal dilden taslak oluşturuldu"}]
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO user_skills (
                    skill_id, owner_id, classification, name, description, purpose,
                    triggers_json, input_expectations_json, workflow_steps_json, output_format,
                    allowed_tools_json, permission_boundaries_json, source_document_ids_json,
                    version, version_history_json, status, preview_summary, created_at, updated_at,
                    approved_by, approved_at, is_system_global
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    skill_id,
                    clean_owner,
                    cls,
                    name,
                    description,
                    purpose,
                    json.dumps(triggers, ensure_ascii=False),
                    json.dumps(["Kullanıcı görev talebi", "İlgili kişisel/kurumsal belgeler"], ensure_ascii=False),
                    json.dumps(steps, ensure_ascii=False),
                    fmt,
                    json.dumps(allowed_tools, ensure_ascii=False),
                    json.dumps(boundaries, ensure_ascii=False),
                    json.dumps(doc_ids, ensure_ascii=False),
                    "1.0.0",
                    json.dumps(history, ensure_ascii=False),
                    "draft",
                    preview,
                    now,
                    now,
                    None,
                    None,
                    0,
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM user_skills WHERE skill_id = ?", (skill_id,)).fetchone()
        assert row is not None
        return self._row_to_skill(row)

    def approve_and_activate(
        self,
        skill_id: str,
        *,
        owner_id: str,
        user_approved: bool = False,
    ) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("skill_builder.approve", is_mutating=True)
        if not user_approved:
            raise PermissionError("Beceri etkinleştirmek için açık kullanıcı onayı (user_approved=True) zorunludur.")
        clean_owner = self._clean_owner(owner_id)
        now = utc_now_iso()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM user_skills WHERE skill_id = ? AND owner_id = ?",
                (skill_id, clean_owner),
            ).fetchone()
            if row is None:
                raise KeyError(f"Beceri bulunamadı veya erişim yetkiniz yok: {skill_id}")
            sk = self._row_to_skill(row)
            hist = list(sk["version_history"])
            hist.append({
                "version": sk["version"],
                "updated_at": now,
                "action": "approved",
                "actor": clean_owner,
                "note": "Kullanıcı tarafından onaylandı ve etkinleştirildi",
            })
            self._conn.execute(
                """
                UPDATE user_skills
                SET status = 'active', approved_by = ?, approved_at = ?,
                    version_history_json = ?, updated_at = ?
                WHERE skill_id = ? AND owner_id = ?
                """,
                (clean_owner, now, json.dumps(hist, ensure_ascii=False), now, skill_id, clean_owner),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM user_skills WHERE skill_id = ?", (skill_id,)).fetchone()
        assert updated is not None
        return self._row_to_skill(updated)

    def update_skill(
        self,
        skill_id: str,
        *,
        owner_id: str,
        description: str | None = None,
        purpose: str | None = None,
        triggers: list[str] | None = None,
        workflow_steps: list[str] | None = None,
        output_format: str | None = None,
        classification: str | None = None,
    ) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("skill_builder.update", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM user_skills WHERE skill_id = ? AND owner_id = ?",
                (skill_id, clean_owner),
            ).fetchone()
            if row is None:
                raise KeyError(f"Beceri bulunamadı veya erişim yetkiniz yok: {skill_id}")
            sk = self._row_to_skill(row)

            new_desc = description if description is not None else sk["description"]
            new_purpose = purpose if purpose is not None else sk["purpose"]
            new_triggers = triggers if triggers is not None else sk["triggers"]
            new_steps = workflow_steps if workflow_steps is not None else sk["workflow_steps"]
            new_fmt = (
                self._validate_output_format(output_format)
                if output_format is not None
                else sk["output_format"]
            )
            new_cls = str(classification).strip().lower() if classification is not None else sk["classification"]
            if new_cls not in VALID_SKILL_CLASSIFICATIONS:
                raise ValueError(f"Geçersiz beceri sınıfı: {new_cls!r}")

            self._validate_security_text(
                f"{new_desc}\n{new_purpose}\n{' '.join(str(t) for t in new_triggers)}\n{' '.join(str(s) for s in new_steps)}",
                field_name="skill_update",
            )
            next_ver = _bump_patch_version(sk["version"])
            now = utc_now_iso()
            hist = list(sk["version_history"])
            hist.append({
                "version": next_ver,
                "updated_at": now,
                "action": "updated",
                "actor": clean_owner,
                "note": "Kullanıcı tarafından güncellendi",
            })

            self._conn.execute(
                """
                UPDATE user_skills
                SET classification=?, description=?, purpose=?, triggers_json=?,
                    workflow_steps_json=?, output_format=?, version=?,
                    version_history_json=?, updated_at=?
                WHERE skill_id=? AND owner_id=?
                """,
                (
                    new_cls,
                    new_desc,
                    new_purpose,
                    json.dumps(new_triggers, ensure_ascii=False),
                    json.dumps(new_steps, ensure_ascii=False),
                    new_fmt,
                    next_ver,
                    json.dumps(hist, ensure_ascii=False),
                    now,
                    skill_id,
                    clean_owner,
                ),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM user_skills WHERE skill_id = ?", (skill_id,)).fetchone()
        assert updated is not None
        return self._row_to_skill(updated)

    def set_status(self, skill_id: str, *, owner_id: str, status: str) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("skill_builder.set_status", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        clean_status = str(status or "").strip().lower()
        if clean_status not in VALID_USER_SKILL_STATUSES:
            raise ValueError(f"Geçersiz durum: {status!r}")
        now = utc_now_iso()
        with self._lock:
            existing_row = self._conn.execute(
                "SELECT * FROM user_skills WHERE skill_id = ? AND owner_id = ?",
                (skill_id, clean_owner),
            ).fetchone()
            if existing_row is None:
                raise KeyError(f"Beceri bulunamadı veya erişim yetkiniz yok: {skill_id}")
            sk = self._row_to_skill(existing_row)
            if clean_status == "active" and (
                sk["status"] in {"draft", "pending_approval", "archived"} or not sk.get("approved_by")
            ):
                raise PermissionError(
                    "Onaylanmamış veya arşivlenmiş beceri doğrudan 'active' durumuna geçirilemez; "
                    "açık kullanıcı onayı (approve_and_activate) zorunludur."
                )
            hist = list(sk["version_history"])
            hist.append({
                "version": sk["version"],
                "updated_at": now,
                "action": f"status:{clean_status}",
                "actor": clean_owner,
                "note": f"Durum '{sk['status']}' -> '{clean_status}' olarak değiştirildi",
            })
            self._conn.execute(
                "UPDATE user_skills SET status = ?, version_history_json = ?, updated_at = ? WHERE skill_id = ? AND owner_id = ?",
                (clean_status, json.dumps(hist, ensure_ascii=False), now, skill_id, clean_owner),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM user_skills WHERE skill_id = ?", (skill_id,)).fetchone()
        assert row is not None
        return self._row_to_skill(row)

    def delete_skill(self, skill_id: str, *, owner_id: str) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("skill_builder.delete", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM user_skills WHERE skill_id = ? AND owner_id = ?",
                (skill_id, clean_owner),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Beceri bulunamadı veya erişim yetkiniz yok: {skill_id}")
            self._conn.commit()
        return {"deleted": True, "skill_id": skill_id}

    def list_skills(
        self,
        *,
        owner_id: str,
        classification: str | None = None,
        include_inactive: bool = True,
    ) -> list[dict[str, Any]]:
        clean_owner = self._clean_owner(owner_id)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM user_skills
                WHERE owner_id = ? OR (is_system_global = 1 AND status = 'active')
                ORDER BY updated_at DESC
                """,
                (clean_owner,),
            ).fetchall()
        items = [self._row_to_skill(r) for r in rows]
        if classification is not None:
            cls = str(classification).strip().lower()
            items = [i for i in items if i["classification"] == cls]
        if not include_inactive:
            items = [i for i in items if i["status"] == "active"]
        return items

    def get_skill(self, skill_id: str, *, owner_id: str) -> dict[str, Any]:
        clean_owner = self._clean_owner(owner_id)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM user_skills
                WHERE skill_id = ? AND (owner_id = ? OR (is_system_global = 1 AND status = 'active'))
                """,
                (skill_id, clean_owner),
            ).fetchone()
        if row is None:
            raise KeyError(f"Beceri bulunamadı veya erişim yetkiniz yok: {skill_id}")
        return self._row_to_skill(row)

    def match_skills(
        self,
        query: str,
        *,
        owner_id: str,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """Match active skills for a user task while enforcing strict owner isolation."""
        clean_owner = self._clean_owner(owner_id)
        active = self.list_skills(owner_id=clean_owner, include_inactive=False)
        q_low = str(query or "").replace("İ", "i").replace("I", "ı").lower()
        q_tokens = set(re.findall(r"[A-Za-z0-9\u00C0-\u024F]{3,}", q_low))
        scored: list[tuple[int, dict[str, Any]]] = []
        for sk in active:
            if sk["owner_id"] != clean_owner and not sk.get("is_system_global"):
                continue
            score = 0
            for trig in sk["triggers"]:
                t_low = str(trig).lower()
                if t_low in q_low or t_low in q_tokens:
                    score += 2
            hay = f"{sk['name']} {sk['purpose']} {sk['description']}".lower()
            for tok in q_tokens:
                if tok in hay:
                    score += 1
            if score > 0:
                scored.append((score, sk))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [sk for _, sk in scored[: max(1, limit)]]

    def upsert_profile(
        self,
        *,
        owner_id: str,
        profession: str,
        display_title: str = "",
        working_rules: list[str] | tuple[str, ...] = (),
        output_preferences: str = "",
        default_scope: str = "professional",
    ) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("skill_builder.upsert_profile", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        clean_prof = str(profession or "").strip()
        if not clean_prof:
            raise ValueError("Meslek alanı boş olamaz.")
        rules_list = [str(r).strip() for r in working_rules if str(r).strip()]
        self._validate_security_text(
            f"{clean_prof}\n{display_title}\n{' '.join(rules_list)}\n{output_preferences}",
            field_name="professional_profile",
        )
        now = utc_now_iso()
        profile_id = f"prof-{clean_owner}"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO professional_profiles (
                    profile_id, owner_id, profession, display_title,
                    working_rules_json, output_preferences, default_scope,
                    linked_skill_ids_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(owner_id) DO UPDATE SET
                    profession=excluded.profession,
                    display_title=excluded.display_title,
                    working_rules_json=excluded.working_rules_json,
                    output_preferences=excluded.output_preferences,
                    default_scope=excluded.default_scope,
                    updated_at=excluded.updated_at
                """,
                (
                    profile_id,
                    clean_owner,
                    clean_prof[:80],
                    (display_title or clean_prof)[:120],
                    json.dumps(rules_list, ensure_ascii=False),
                    str(output_preferences or "")[:300],
                    str(default_scope or "professional")[:40],
                    "[]",
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM professional_profiles WHERE owner_id = ?",
                (clean_owner,),
            ).fetchone()
        assert row is not None
        return {
            "profile_id": row[0],
            "owner_id": row[1],
            "profession": row[2],
            "display_title": row[3],
            "working_rules": json.loads(row[4]),
            "output_preferences": row[5],
            "default_scope": row[6],
            "linked_skill_ids": json.loads(row[7]),
            "updated_at": row[8],
        }

    def get_profile(self, *, owner_id: str) -> dict[str, Any] | None:
        clean_owner = self._clean_owner(owner_id)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM professional_profiles WHERE owner_id = ?",
                (clean_owner,),
            ).fetchone()
        if row is None:
            return None
        return {
            "profile_id": row[0],
            "owner_id": row[1],
            "profession": row[2],
            "display_title": row[3],
            "working_rules": json.loads(row[4]),
            "output_preferences": row[5],
            "default_scope": row[6],
            "linked_skill_ids": json.loads(row[7]),
            "updated_at": row[8],
        }

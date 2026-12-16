"""REYAI Persistent Multi-Session Chat Store (SQLite WAL) & Context Compaction.

Provides:
- Strictly `owner_id`-isolated persistent chat threads and message history.
- Structured OpenAI-compatible `messages[]` construction (system / user / assistant roles).
- Automatic rolling summary compaction when conversation length approaches local context budgets.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any, Sequence

from data_governance import assert_no_forbidden_secrets, utc_now_iso
from emergency_stop import EmergencyStopController
from task_log import redact_secrets

DEFAULT_SESSION_TITLE = "Yeni Sohbet"


def _derive_session_title(first_message: str, max_len: int = 56) -> str:
    clean = " ".join(str(first_message or "").strip().split())
    if not clean:
        return DEFAULT_SESSION_TITLE
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"


def compact_turns_to_summary(
    turns: Sequence[dict[str, str]],
    *,
    prior_summary: str = "",
    max_summary_chars: int = 1200,
) -> str:
    """Deterministically compact older conversation turns into a concise Turkish rolling summary."""
    parts: list[str] = []
    if prior_summary.strip():
        parts.append(prior_summary.strip())
    for t in turns:
        role_lbl = "Kullanıcı" if t.get("role") == "user" else "Asistan"
        snippet = " ".join(str(t.get("content") or "").split())
        if not snippet:
            continue
        if len(snippet) > 160:
            snippet = snippet[:157].rstrip() + "..."
        parts.append(f"- {role_lbl}: {snippet}")
    joined = "\n".join(parts)
    if len(joined) > max_summary_chars:
        joined = joined[-max_summary_chars:]
        nl = joined.find("\n")
        if nl != -1 and nl < len(joined) - 20:
            joined = joined[nl + 1 :]
    return joined.strip()


def build_structured_messages(
    *,
    system_prompt: str,
    history: Sequence[dict[str, str]],
    current_user_content: str,
    prior_summary: str = "",
    max_context_chars: int = 10000,
    keep_recent_turns: int = 8,
) -> tuple[list[dict[str, str]], str, bool]:
    """Build structured OpenAI `messages[]` with automatic context compaction for long chats.

    Returns `(messages, updated_summary, was_compacted)`.
    """
    normalized_hist: list[dict[str, str]] = []
    for item in history:
        role = str(item.get("role") or item.get("sender") or "").strip().lower()
        if role == "ai":
            role = "assistant"
        if role not in {"user", "assistant"}:
            continue
        content = str(item.get("content") or item.get("text") or "").strip()
        if not content:
            continue
        normalized_hist.append({"role": role, "content": content})

    total_hist_chars = sum(len(m["content"]) for m in normalized_hist)
    budget_for_hist = max(1200, int(max_context_chars) - len(system_prompt) - len(current_user_content))

    summary_out = prior_summary.strip()
    compacted = False
    kept_turns = normalized_hist

    if normalized_hist and (total_hist_chars > budget_for_hist or len(normalized_hist) > keep_recent_turns * 2):
        split_idx = max(1, len(normalized_hist) - keep_recent_turns)
        older = normalized_hist[:split_idx]
        recent = normalized_hist[split_idx:]
        # Trim recent turns further if they still exceed budget
        while len(recent) > 2 and sum(len(m["content"]) for m in recent) > budget_for_hist:
            older.append(recent.pop(0))
        summary_out = compact_turns_to_summary(older, prior_summary=summary_out)
        kept_turns = recent
        compacted = True

    sys_parts: list[str] = []
    if system_prompt.strip():
        sys_parts.append(system_prompt.strip())
    if summary_out:
        sys_parts.append(f"Önceki sohbet özeti (otomatik bağlam sıkıştırması):\n{summary_out}")

    messages: list[dict[str, str]] = []
    if sys_parts:
        messages.append({"role": "system", "content": "\n\n".join(sys_parts)})
    for turn in kept_turns:
        messages.append({"role": turn["role"], "content": turn["content"]})
    messages.append({"role": "user", "content": current_user_content})
    return messages, summary_out, compacted


class ChatSessionStore:
    """Thread-safe, owner-isolated SQLite WAL store for persistent multi-session chats."""

    def __init__(
        self,
        db_path: Path,
        *,
        emergency_stop: EmergencyStopController,
    ) -> None:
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
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_sessions (
                    session_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    active_mode TEXT NOT NULL DEFAULT 'general',
                    summary TEXT NOT NULL DEFAULT '',
                    context_used_tokens INTEGER NOT NULL DEFAULT 0,
                    context_max_tokens INTEGER NOT NULL DEFAULT 8192,
                    last_ttft_ms REAL,
                    last_tokens_per_sec REAL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            sess_cols = {
                str(r[1]).lower()
                for r in self._conn.execute("PRAGMA table_info(chat_sessions)").fetchall()
            }
            if "context_used_tokens" not in sess_cols:
                self._conn.execute("ALTER TABLE chat_sessions ADD COLUMN context_used_tokens INTEGER NOT NULL DEFAULT 0")
            if "context_max_tokens" not in sess_cols:
                self._conn.execute("ALTER TABLE chat_sessions ADD COLUMN context_max_tokens INTEGER NOT NULL DEFAULT 8192")
            if "last_ttft_ms" not in sess_cols:
                self._conn.execute("ALTER TABLE chat_sessions ADD COLUMN last_ttft_ms REAL")
            if "last_tokens_per_sec" not in sess_cols:
                self._conn.execute("ALTER TABLE chat_sessions ADD COLUMN last_tokens_per_sec REAL")
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_chat_sessions_owner_updated
                ON chat_sessions(owner_id, updated_at DESC)
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_messages (
                    message_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL REFERENCES chat_sessions(session_id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    meta TEXT NOT NULL DEFAULT '',
                    citations_json TEXT NOT NULL DEFAULT '[]',
                    applied_skills_json TEXT NOT NULL DEFAULT '[]',
                    active_mode TEXT NOT NULL DEFAULT 'general',
                    active_mode_label TEXT NOT NULL DEFAULT '',
                    sufficient_evidence INTEGER NOT NULL DEFAULT 1,
                    thinking TEXT NOT NULL DEFAULT '',
                    metrics_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                )
                """
            )
            cols = {
                str(r[1]).lower()
                for r in self._conn.execute("PRAGMA table_info(chat_messages)").fetchall()
            }
            if "thinking" not in cols:
                self._conn.execute("ALTER TABLE chat_messages ADD COLUMN thinking TEXT NOT NULL DEFAULT ''")
            if "metrics_json" not in cols:
                self._conn.execute("ALTER TABLE chat_messages ADD COLUMN metrics_json TEXT NOT NULL DEFAULT '{}'")
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_chat_messages_session_created
                ON chat_messages(session_id, owner_id, created_at ASC)
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_memories (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    content TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_user_memories_owner_created
                ON user_memories(owner_id, created_at DESC)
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

    def create_session(
        self,
        *,
        owner_id: str,
        title: str | None = None,
        active_mode: str = "general",
    ) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("chat.session_create", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        clean_title = redact_secrets(str(title or DEFAULT_SESSION_TITLE).strip())[:100] or DEFAULT_SESSION_TITLE
        clean_mode = str(active_mode or "general").strip()[:100] or "general"
        sid = f"chat-{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO chat_sessions (session_id, owner_id, title, active_mode, summary, created_at, updated_at)
                VALUES (?, ?, ?, ?, '', ?, ?)
                """,
                (sid, clean_owner, clean_title, clean_mode, now, now),
            )
            self._conn.commit()
        return {
            "session_id": sid,
            "owner_id": clean_owner,
            "title": clean_title,
            "active_mode": clean_mode,
            "summary": "",
            "context_used_tokens": 0,
            "context_max_tokens": 8192,
            "last_ttft_ms": None,
            "last_tokens_per_sec": None,
            "message_count": 0,
            "preview": "",
            "created_at": now,
            "updated_at": now,
        }

    def list_sessions(
        self,
        *,
        owner_id: str,
        query: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clean_owner = self._clean_owner(owner_id)
        eff_limit = max(1, min(200, int(limit)))
        q = str(query or "").strip().lower()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT s.session_id, s.owner_id, s.title, s.active_mode, s.summary, s.created_at, s.updated_at,
                       (SELECT COUNT(*) FROM chat_messages m WHERE m.session_id = s.session_id AND m.owner_id = s.owner_id) AS msg_cnt,
                       (SELECT m.content FROM chat_messages m WHERE m.session_id = s.session_id AND m.owner_id = s.owner_id ORDER BY m.rowid DESC LIMIT 1) AS last_msg
                FROM chat_sessions s
                WHERE s.owner_id = ?
                ORDER BY s.updated_at DESC, s.rowid DESC
                LIMIT ?
                """,
                (clean_owner, eff_limit),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            title = str(r[2] or DEFAULT_SESSION_TITLE)
            preview = " ".join(str(r[8] or "").split())[:120]
            if q and q not in title.lower() and q not in preview.lower():
                continue
            out.append(
                {
                    "session_id": r[0],
                    "owner_id": r[1],
                    "title": title,
                    "active_mode": r[3],
                    "summary": r[4],
                    "created_at": r[5],
                    "updated_at": r[6],
                    "message_count": int(r[7] or 0),
                    "preview": preview,
                }
            )
        return out

    def get_session(self, session_id: str, *, owner_id: str) -> dict[str, Any]:
        clean_owner = self._clean_owner(owner_id)
        clean_sid = str(session_id or "").strip()
        with self._lock:
            row = self._conn.execute(
                """
                SELECT session_id, owner_id, title, active_mode, summary,
                       context_used_tokens, context_max_tokens, last_ttft_ms, last_tokens_per_sec,
                       created_at, updated_at
                FROM chat_sessions
                WHERE session_id = ? AND owner_id = ?
                """,
                (clean_sid, clean_owner),
            ).fetchone()
            if row is None:
                raise KeyError(f"Sohbet oturumu bulunamadı: {clean_sid}")
            m_rows = self._conn.execute(
                """
                SELECT message_id, role, content, meta, citations_json, applied_skills_json,
                       active_mode, active_mode_label, sufficient_evidence, thinking, metrics_json, created_at
                FROM chat_messages
                WHERE session_id = ? AND owner_id = ?
                ORDER BY rowid ASC
                """,
                (clean_sid, clean_owner),
            ).fetchall()
        messages = []
        for m in m_rows:
            raw_metrics: dict[str, Any] = {}
            if m[10]:
                try:
                    loaded_m = json.loads(m[10])
                    if isinstance(loaded_m, dict):
                        raw_metrics = loaded_m
                except Exception:
                    raw_metrics = {}
            messages.append(
                {
                    "message_id": m[0],
                    "role": m[1],
                    "content": m[2],
                    "text": m[2],
                    "meta": m[3],
                    "citations": json.loads(m[4]) if m[4] else [],
                    "applied_skills": json.loads(m[5]) if m[5] else [],
                    "active_mode": m[6],
                    "active_mode_label": m[7],
                    "sufficient_evidence": bool(m[8]),
                    "thinking": str(m[9] or ""),
                    "metrics": raw_metrics,
                    "ttft_ms": raw_metrics.get("ttft_ms"),
                    "tokens_per_sec": raw_metrics.get("tokens_per_sec"),
                    "context_used_tokens": raw_metrics.get("context_used_tokens"),
                    "context_max_tokens": raw_metrics.get("context_max_tokens"),
                    "created_at": m[11],
                }
            )
        return {
            "session_id": row[0],
            "owner_id": row[1],
            "title": row[2],
            "active_mode": row[3],
            "summary": row[4],
            "context_used_tokens": int(row[5] or 0),
            "context_max_tokens": int(row[6] or 8192),
            "last_ttft_ms": float(row[7]) if row[7] is not None else None,
            "last_tokens_per_sec": float(row[8]) if row[8] is not None else None,
            "created_at": row[9],
            "updated_at": row[10],
            "messages": messages,
        }

    def append_message(
        self,
        *,
        session_id: str,
        owner_id: str,
        role: str,
        content: str,
        meta: str = "",
        citations: Sequence[dict[str, Any]] = (),
        applied_skills: Sequence[dict[str, Any]] = (),
        active_mode: str = "general",
        active_mode_label: str = "",
        sufficient_evidence: bool = True,
        thinking: str = "",
        metrics: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_owner = self._clean_owner(owner_id)
        clean_sid = str(session_id or "").strip()
        clean_role = "assistant" if str(role).strip().lower() in {"assistant", "ai"} else "user"
        clean_content = redact_secrets(str(content or ""))[:24000]
        clean_thinking = redact_secrets(str(thinking or ""))[:24000]
        clean_metrics: dict[str, Any] = {}
        if isinstance(metrics, dict):
            for k in (
                "ttft_ms",
                "tokens_per_sec",
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
                "context_used_tokens",
                "context_max_tokens",
            ):
                v = metrics.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    clean_metrics[k] = v
        mid = f"msg-{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        with self._lock:
            row = self._conn.execute(
                "SELECT title, context_used_tokens, context_max_tokens, last_ttft_ms, last_tokens_per_sec FROM chat_sessions WHERE session_id = ? AND owner_id = ?",
                (clean_sid, clean_owner),
            ).fetchone()
            if row is None:
                raise KeyError(f"Sohbet oturumu bulunamadı: {clean_sid}")
            cur_title = str(row[0] or DEFAULT_SESSION_TITLE)
            next_title = cur_title
            if clean_role == "user" and cur_title == DEFAULT_SESSION_TITLE:
                next_title = _derive_session_title(clean_content)
            next_ctx_used = int(clean_metrics.get("context_used_tokens", row[1] or 0))
            next_ctx_max = int(clean_metrics.get("context_max_tokens", row[2] or 8192))
            next_ttft = (
                float(clean_metrics["ttft_ms"])
                if clean_metrics.get("ttft_ms") is not None
                else row[3]
            )
            next_tps = (
                float(clean_metrics["tokens_per_sec"])
                if clean_metrics.get("tokens_per_sec") is not None
                else row[4]
            )
            self._conn.execute(
                """
                INSERT INTO chat_messages (
                    message_id, session_id, owner_id, role, content, meta,
                    citations_json, applied_skills_json, active_mode, active_mode_label,
                    sufficient_evidence, thinking, metrics_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    clean_sid,
                    clean_owner,
                    clean_role,
                    clean_content,
                    redact_secrets(str(meta or ""))[:240],
                    json.dumps(list(citations), ensure_ascii=False),
                    json.dumps(list(applied_skills), ensure_ascii=False),
                    str(active_mode or "general")[:100],
                    str(active_mode_label or "")[:120],
                    1 if sufficient_evidence else 0,
                    clean_thinking,
                    json.dumps(clean_metrics, ensure_ascii=False),
                    now,
                ),
            )
            self._conn.execute(
                """
                UPDATE chat_sessions
                SET title = ?, active_mode = ?,
                    context_used_tokens = ?, context_max_tokens = ?,
                    last_ttft_ms = ?, last_tokens_per_sec = ?,
                    updated_at = ?
                WHERE session_id = ? AND owner_id = ?
                """,
                (
                    next_title,
                    str(active_mode or "general")[:100],
                    next_ctx_used,
                    next_ctx_max,
                    next_ttft,
                    next_tps,
                    now,
                    clean_sid,
                    clean_owner,
                ),
            )
            self._conn.commit()
        return {
            "message_id": mid,
            "session_id": clean_sid,
            "title": next_title,
            "role": clean_role,
            "metrics": clean_metrics,
            "created_at": now,
        }

    def edit_message_and_truncate(
        self,
        *,
        session_id: str,
        message_id: str,
        owner_id: str,
        new_content: str,
    ) -> dict[str, Any]:
        """Edit an existing user message (owner-isolated) and truncate all subsequent messages."""
        self.emergency_stop.assert_tool_allowed("chat.message_edit", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        clean_sid = str(session_id or "").strip()
        clean_mid = str(message_id or "").strip()
        raw_content = str(new_content or "").strip()
        if not raw_content:
            raise ValueError("Düzenlenen mesaj boş olamaz.")
        assert_no_forbidden_secrets(raw_content, field_name="chat_message")
        clean_content = redact_secrets(raw_content)[:24000]
        now = utc_now_iso()
        with self._lock:
            s_row = self._conn.execute(
                "SELECT session_id FROM chat_sessions WHERE session_id = ? AND owner_id = ?",
                (clean_sid, clean_owner),
            ).fetchone()
            if s_row is None:
                raise KeyError(f"Sohbet oturumu bulunamadı: {clean_sid}")
            m_row = self._conn.execute(
                """
                SELECT rowid, role FROM chat_messages
                WHERE message_id = ? AND session_id = ? AND owner_id = ?
                """,
                (clean_mid, clean_sid, clean_owner),
            ).fetchone()
            if m_row is None:
                raise KeyError(f"Mesaj bulunamadı: {clean_mid}")
            target_rowid = int(m_row[0])
            target_role = str(m_row[1] or "").strip().lower()
            if target_role != "user":
                raise ValueError("Yalnızca kullanıcı mesajları düzenlenebilir.")
            self._conn.execute(
                """
                UPDATE chat_messages
                SET content = ?
                WHERE message_id = ? AND session_id = ? AND owner_id = ?
                """,
                (clean_content, clean_mid, clean_sid, clean_owner),
            )
            del_cur = self._conn.execute(
                """
                DELETE FROM chat_messages
                WHERE session_id = ? AND owner_id = ? AND rowid > ?
                """,
                (clean_sid, clean_owner, target_rowid),
            )
            truncated_count = int(del_cur.rowcount or 0)
            # Re-check if there is any earlier assistant message with context stats; otherwise reset to 0
            prev_asst = self._conn.execute(
                """
                SELECT metrics_json FROM chat_messages
                WHERE session_id = ? AND owner_id = ? AND role = 'assistant'
                ORDER BY rowid DESC LIMIT 1
                """,
                (clean_sid, clean_owner),
            ).fetchone()
            next_ctx_used = 0
            if prev_asst and prev_asst[0]:
                try:
                    pm = json.loads(prev_asst[0])
                    if isinstance(pm, dict) and pm.get("context_used_tokens"):
                        next_ctx_used = int(pm["context_used_tokens"])
                except Exception:
                    next_ctx_used = 0
            self._conn.execute(
                """
                UPDATE chat_sessions
                SET summary = '', context_used_tokens = ?, updated_at = ?
                WHERE session_id = ? AND owner_id = ?
                """,
                (next_ctx_used, now, clean_sid, clean_owner),
            )
            self._conn.commit()
        updated_session = self.get_session(clean_sid, owner_id=clean_owner)
        return {
            "ok": True,
            "session_id": clean_sid,
            "edited_message_id": clean_mid,
            "truncated_count": truncated_count,
            "session": updated_session,
        }

    def update_summary(self, *, session_id: str, owner_id: str, summary: str) -> None:
        clean_owner = self._clean_owner(owner_id)
        clean_sid = str(session_id or "").strip()
        clean_sum = redact_secrets(str(summary or ""))[:2000]
        with self._lock:
            self._conn.execute(
                "UPDATE chat_sessions SET summary = ?, updated_at = ? WHERE session_id = ? AND owner_id = ?",
                (clean_sum, utc_now_iso(), clean_sid, clean_owner),
            )
            self._conn.commit()

    def rename_session(self, session_id: str, *, owner_id: str, title: str) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("chat.session_rename", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        clean_sid = str(session_id or "").strip()
        raw_title = str(title or "").strip()
        if not raw_title:
            raise ValueError("Sohbet başlığı boş olamaz.")
        assert_no_forbidden_secrets(raw_title, field_name="session_title")
        clean_title = redact_secrets(raw_title)[:100]
        now = utc_now_iso()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE chat_sessions SET title = ?, updated_at = ? WHERE session_id = ? AND owner_id = ?",
                (clean_title, now, clean_sid, clean_owner),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Sohbet oturumu bulunamadı: {clean_sid}")
            self._conn.commit()
        return {"session_id": clean_sid, "title": clean_title, "updated_at": now}

    def delete_session(self, session_id: str, *, owner_id: str) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("chat.session_delete", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        clean_sid = str(session_id or "").strip()
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM chat_sessions WHERE session_id = ? AND owner_id = ?",
                (clean_sid, clean_owner),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Sohbet oturumu bulunamadı: {clean_sid}")
            self._conn.commit()
        return {"deleted": True, "session_id": clean_sid}

    def compact_session_messages(
        self,
        *,
        session_id: str,
        owner_id: str,
        summary_text: str,
        keep_recent: int = 4,
    ) -> dict[str, Any]:
        """Keep the last `keep_recent` (2-4) messages and replace older history with a compact summary."""
        self.emergency_stop.assert_tool_allowed("chat.session_compact", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        clean_sid = str(session_id or "").strip()
        eff_keep = max(2, min(4, int(keep_recent)))
        clean_summary = redact_secrets(str(summary_text or "").strip())[:2400]
        now = utc_now_iso()
        with self._lock:
            s_row = self._conn.execute(
                "SELECT session_id, context_max_tokens FROM chat_sessions WHERE session_id = ? AND owner_id = ?",
                (clean_sid, clean_owner),
            ).fetchone()
            if s_row is None:
                raise KeyError(f"Sohbet oturumu bulunamadı: {clean_sid}")
            ctx_max = int(s_row[1] or 8192)
            rows = self._conn.execute(
                """
                SELECT rowid, message_id, role, content
                FROM chat_messages
                WHERE session_id = ? AND owner_id = ?
                ORDER BY rowid ASC
                """,
                (clean_sid, clean_owner),
            ).fetchall()
            if len(rows) <= eff_keep:
                sess_now = self.get_session(clean_sid, owner_id=clean_owner)
                return {
                    "ok": True,
                    "compacted": False,
                    "compacted_count": 0,
                    "kept_count": len(rows),
                    "summary": sess_now.get("summary", ""),
                    "session": sess_now,
                }
            older_rows = rows[:-eff_keep]
            kept_rows = rows[-eff_keep:]
            cutoff_rowid = int(older_rows[-1][0])
            del_cur = self._conn.execute(
                """
                DELETE FROM chat_messages
                WHERE session_id = ? AND owner_id = ? AND rowid <= ?
                """,
                (clean_sid, clean_owner, cutoff_rowid),
            )
            compacted_count = int(del_cur.rowcount or len(older_rows))
            # Estimate new compact context token usage
            kept_chars = len(clean_summary) + sum(len(str(r[3] or "")) for r in kept_rows)
            est_tokens = max(1, (kept_chars + 3) // 4)
            self._conn.execute(
                """
                UPDATE chat_sessions
                SET summary = ?, context_used_tokens = ?, updated_at = ?
                WHERE session_id = ? AND owner_id = ?
                """,
                (clean_summary, min(est_tokens, ctx_max), now, clean_sid, clean_owner),
            )
            self._conn.commit()
        updated = self.get_session(clean_sid, owner_id=clean_owner)
        return {
            "ok": True,
            "compacted": True,
            "compacted_count": compacted_count,
            "kept_count": len(updated.get("messages") or []),
            "summary": clean_summary,
            "session": updated,
        }

    def fork_session(
        self,
        *,
        session_id: str,
        owner_id: str,
        message_id: str,
    ) -> dict[str, Any]:
        """Fork an owner-isolated chat session up to and including `message_id` into a new session."""
        self.emergency_stop.assert_tool_allowed("chat.session_fork", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        clean_sid = str(session_id or "").strip()
        clean_mid = str(message_id or "").strip()
        if not clean_mid:
            raise ValueError("message_id zorunludur.")
        new_sid = f"chat-{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        with self._lock:
            s_row = self._conn.execute(
                """
                SELECT title, active_mode, summary, context_used_tokens, context_max_tokens
                FROM chat_sessions
                WHERE session_id = ? AND owner_id = ?
                """,
                (clean_sid, clean_owner),
            ).fetchone()
            if s_row is None:
                raise KeyError(f"Sohbet oturumu bulunamadı: {clean_sid}")
            target_row = self._conn.execute(
                """
                SELECT rowid
                FROM chat_messages
                WHERE message_id = ? AND session_id = ? AND owner_id = ?
                """,
                (clean_mid, clean_sid, clean_owner),
            ).fetchone()
            if target_row is None:
                raise KeyError(f"Mesaj bulunamadı: {clean_mid}")
            target_rowid = int(target_row[0])
            orig_title = str(s_row[0] or DEFAULT_SESSION_TITLE).strip()
            suffix = " (Dal)"
            max_base = max(1, 100 - len(suffix))
            fork_title = f"{orig_title[:max_base].rstrip()}{suffix}"
            rows_to_copy = self._conn.execute(
                """
                SELECT role, content, meta, citations_json, applied_skills_json,
                       active_mode, active_mode_label, sufficient_evidence, thinking, metrics_json, created_at
                FROM chat_messages
                WHERE session_id = ? AND owner_id = ? AND rowid <= ?
                ORDER BY rowid ASC
                """,
                (clean_sid, clean_owner, target_rowid),
            ).fetchall()
            est_chars = len(str(s_row[2] or "")) + sum(len(str(r[1] or "")) for r in rows_to_copy)
            est_ctx = max(0, (est_chars + 3) // 4) if rows_to_copy else 0
            ctx_max = int(s_row[4] or 8192)
            self._conn.execute(
                """
                INSERT INTO chat_sessions (
                    session_id, owner_id, title, active_mode, summary,
                    context_used_tokens, context_max_tokens, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_sid,
                    clean_owner,
                    fork_title,
                    str(s_row[1] or "general"),
                    str(s_row[2] or ""),
                    min(est_ctx, ctx_max),
                    ctx_max,
                    now,
                    now,
                ),
            )
            for r in rows_to_copy:
                new_mid = f"msg-{uuid.uuid4().hex[:12]}"
                self._conn.execute(
                    """
                    INSERT INTO chat_messages (
                        message_id, session_id, owner_id, role, content, meta,
                        citations_json, applied_skills_json, active_mode, active_mode_label,
                        sufficient_evidence, thinking, metrics_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_mid,
                        new_sid,
                        clean_owner,
                        r[0],
                        r[1],
                        r[2],
                        r[3],
                        r[4],
                        r[5],
                        r[6],
                        r[7],
                        r[8],
                        r[9],
                        r[10],
                    ),
                )
            self._conn.commit()
        forked = self.get_session(new_sid, owner_id=clean_owner)
        return {
            "ok": True,
            "forked_from_session_id": clean_sid,
            "forked_at_message_id": clean_mid,
            "copied_count": len(rows_to_copy),
            "session": forked,
        }

    # ------------------------------------------------------------------
    # Persistent Local User Memories (SQLite, Strictly Owner-Isolated)
    # ------------------------------------------------------------------
    def list_user_memories(
        self,
        *,
        owner_id: str,
        enabled_only: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clean_owner = self._clean_owner(owner_id)
        eff_limit = max(1, min(200, int(limit)))
        with self._lock:
            if enabled_only:
                rows = self._conn.execute(
                    """
                    SELECT id, owner_id, content, enabled, created_at, updated_at
                    FROM user_memories
                    WHERE owner_id = ? AND enabled = 1
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT ?
                    """,
                    (clean_owner, eff_limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT id, owner_id, content, enabled, created_at, updated_at
                    FROM user_memories
                    WHERE owner_id = ?
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT ?
                    """,
                    (clean_owner, eff_limit),
                ).fetchall()
        return [
            {
                "id": r[0],
                "owner_id": r[1],
                "content": r[2],
                "enabled": bool(r[3]),
                "created_at": r[4],
                "updated_at": r[5],
            }
            for r in rows
        ]

    def add_user_memory(
        self,
        *,
        owner_id: str,
        content: str,
        enabled: bool = True,
    ) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("memory.add", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        raw = " ".join(str(content or "").strip().split())
        if not raw:
            raise ValueError("Hafıza içeriği boş olamaz.")
        if len(raw) > 500:
            raise ValueError("Hafıza kaydı en fazla 500 karakter olabilir.")
        assert_no_forbidden_secrets(raw, field_name="user_memory")
        clean_content = redact_secrets(raw)
        mem_id = f"mem-{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO user_memories (id, owner_id, content, enabled, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (mem_id, clean_owner, clean_content, 1 if enabled else 0, now, now),
            )
            self._conn.commit()
        return {
            "id": mem_id,
            "owner_id": clean_owner,
            "content": clean_content,
            "enabled": bool(enabled),
            "created_at": now,
            "updated_at": now,
        }

    def update_user_memory(
        self,
        memory_id: str,
        *,
        owner_id: str,
        content: str | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("memory.update", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        clean_id = str(memory_id or "").strip()
        if not clean_id:
            raise ValueError("Hafıza kimliği (id) zorunludur.")
        now = utc_now_iso()
        with self._lock:
            row = self._conn.execute(
                "SELECT id, content, enabled, created_at FROM user_memories WHERE id = ? AND owner_id = ?",
                (clean_id, clean_owner),
            ).fetchone()
            if row is None:
                raise KeyError(f"Hafıza kaydı bulunamadı: {clean_id}")
            next_content = str(row[1])
            if content is not None:
                raw = " ".join(str(content).strip().split())
                if not raw:
                    raise ValueError("Hafıza içeriği boş olamaz.")
                if len(raw) > 500:
                    raise ValueError("Hafıza kaydı en fazla 500 karakter olabilir.")
                assert_no_forbidden_secrets(raw, field_name="user_memory")
                next_content = redact_secrets(raw)
            next_enabled = int(row[2]) if enabled is None else (1 if enabled else 0)
            self._conn.execute(
                """
                UPDATE user_memories
                SET content = ?, enabled = ?, updated_at = ?
                WHERE id = ? AND owner_id = ?
                """,
                (next_content, next_enabled, now, clean_id, clean_owner),
            )
            self._conn.commit()
        return {
            "id": clean_id,
            "owner_id": clean_owner,
            "content": next_content,
            "enabled": bool(next_enabled),
            "created_at": row[3],
            "updated_at": now,
        }

    def delete_user_memory(self, memory_id: str, *, owner_id: str) -> dict[str, Any]:
        self.emergency_stop.assert_tool_allowed("memory.delete", is_mutating=True)
        clean_owner = self._clean_owner(owner_id)
        clean_id = str(memory_id or "").strip()
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM user_memories WHERE id = ? AND owner_id = ?",
                (clean_id, clean_owner),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Hafıza kaydı bulunamadı: {clean_id}")
            self._conn.commit()
        return {"deleted": True, "id": clean_id}

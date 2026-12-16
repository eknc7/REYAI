"""SQLite tabanlı kalıcı proje hafızası (Phase 9.1)."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from task_log import redact_secrets

VALID_MEMORY_CATEGORIES = frozenset(
    {
        "task",
        "architecture",
        "technology",
        "important_file",
        "error_solution",
        "decision",
    }
)


def make_project_key(root_path: Path | str) -> str:
    """Proje kök yolundan kararlı, işletim sistemi normalize edilmiş anahtar üretir."""
    try:
        resolved = Path(root_path).resolve()
    except OSError:
        resolved = Path(root_path)
    return str(resolved).lower()


class ProjectMemoryStore:
    """Proje profili, teknik kararlar, mimari ve hata çözümlerini SQLite'ta kalıcı saklar."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS project_profiles (
                    project_key TEXT PRIMARY KEY,
                    root_path TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    technologies_json TEXT NOT NULL,
                    entry_points_json TEXT NOT NULL,
                    test_framework TEXT,
                    important_files_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_key TEXT NOT NULL,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(project_key, category, title)
                )
                """
            )
            self._conn.commit()

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

    def upsert_profile(
        self,
        *,
        project_key: str,
        root_path: str,
        summary: str,
        technologies: list[str],
        entry_points: list[str],
        test_framework: str | None,
        important_files: list[str],
    ) -> None:
        ts = self._now_iso()
        clean_summary = redact_secrets(summary.strip())[:4000]
        clean_root = redact_secrets(str(root_path))
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO project_profiles (
                    project_key, root_path, summary, technologies_json,
                    entry_points_json, test_framework, important_files_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_key) DO UPDATE SET
                    root_path=excluded.root_path,
                    summary=excluded.summary,
                    technologies_json=excluded.technologies_json,
                    entry_points_json=excluded.entry_points_json,
                    test_framework=excluded.test_framework,
                    important_files_json=excluded.important_files_json,
                    updated_at=excluded.updated_at
                """,
                (
                    project_key,
                    clean_root,
                    clean_summary,
                    json.dumps(list(technologies), ensure_ascii=False),
                    json.dumps(list(entry_points), ensure_ascii=False),
                    test_framework,
                    json.dumps(list(important_files), ensure_ascii=False),
                    ts,
                ),
            )
            self._conn.commit()

    def get_profile(self, project_key: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT project_key, root_path, summary, technologies_json,
                       entry_points_json, test_framework, important_files_json, updated_at
                FROM project_profiles
                WHERE project_key = ?
                """,
                (project_key,),
            ).fetchone()
        if not row:
            return None
        return {
            "project_key": row[0],
            "root_path": row[1],
            "summary": row[2],
            "technologies": json.loads(row[3]),
            "entry_points": json.loads(row[4]),
            "test_framework": row[5],
            "important_files": json.loads(row[6]),
            "updated_at": row[7],
        }

    def list_profiles(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT project_key, root_path, summary, technologies_json,
                       entry_points_json, test_framework, important_files_json, updated_at
                FROM project_profiles
                ORDER BY updated_at DESC
                """
            ).fetchall()
        return [
            {
                "project_key": r[0],
                "root_path": r[1],
                "summary": r[2],
                "technologies": json.loads(r[3]),
                "entry_points": json.loads(r[4]),
                "test_framework": r[5],
                "important_files": json.loads(r[6]),
                "updated_at": r[7],
            }
            for r in rows
        ]

    def remember(
        self,
        *,
        project_key: str,
        category: str,
        title: str,
        content: str,
        tags: list[str] | None = None,
    ) -> bool:
        """Gürültüsüz, gizli veri maskeli hafıza kaydı ekler veya günceller."""
        if category not in VALID_MEMORY_CATEGORIES:
            raise ValueError(
                f"Geçersiz hafıza kategorisi '{category}'. Beklenen: {sorted(VALID_MEMORY_CATEGORIES)}"
            )
        clean_title = redact_secrets(title.strip())[:180]
        clean_content = redact_secrets(content.strip())[:3000]
        if len(clean_title) < 2 or len(clean_content) < 4:
            return False

        clean_tags = ", ".join(redact_secrets(t.strip()) for t in (tags or []) if t.strip())[:240]
        ts = self._now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO memory_entries (
                    project_key, category, title, content, tags, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_key, category, title) DO UPDATE SET
                    content=excluded.content,
                    tags=excluded.tags,
                    updated_at=excluded.updated_at
                """,
                (project_key, category, clean_title, clean_content, clean_tags, ts, ts),
            )
            self._conn.commit()
        return True

    def list_entries(
        self,
        *,
        project_key: str | None = None,
        category: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        clauses: list[str] = []
        params: list[Any] = []
        if project_key:
            clauses.append("project_key = ?")
            params.append(project_key)
        if category:
            clauses.append("category = ?")
            params.append(category)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            "SELECT project_key, category, title, content, tags, created_at, updated_at "
            f"FROM memory_entries {where} ORDER BY updated_at DESC, id DESC LIMIT ?"
        )
        params.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [
            {
                "project_key": r[0],
                "category": r[1],
                "title": r[2],
                "content": r[3],
                "tags": r[4],
                "created_at": r[5],
                "updated_at": r[6],
            }
            for r in rows
        ]

    def search(
        self,
        query: str,
        *,
        project_key: str | None = None,
        limit: int = 15,
    ) -> list[dict[str, Any]]:
        terms = [t.strip().lower() for t in query.split() if len(t.strip()) >= 2]
        entries = self.list_entries(project_key=project_key, limit=200)
        if not terms:
            return entries[:limit]
        scored: list[tuple[int, dict[str, Any]]] = []
        for item in entries:
            haystack = f"{item['title']} {item['content']} {item['tags']} {item['category']}".lower()
            score = sum(1 for term in terms if term in haystack)
            if score > 0:
                scored.append((score, item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:limit]]

    def build_context_snippet(
        self,
        project_key: str,
        query: str = "",
        max_chars: int = 1500,
    ) -> str:
        """Görev bağlamına eklenmek üzere bütçe-sınırlı proje hafızası özeti üretir."""
        parts: list[str] = []
        profile = self.get_profile(project_key)
        if profile:
            techs = ", ".join(profile.get("technologies", [])) or "-"
            eps = ", ".join(profile.get("entry_points", [])) or "-"
            parts.append(
                f"Proje Profili: tech=[{techs}] | giriş=[{eps}] | test={profile.get('test_framework') or '-'}"
            )
            if profile.get("summary"):
                parts.append(profile["summary"][:450])

        relevant = (
            self.search(query, project_key=project_key, limit=6)
            if query.strip()
            else self.list_entries(project_key=project_key, limit=6)
        )
        if not relevant and query.strip():
            relevant = self.list_entries(project_key=project_key, limit=4)

        for item in relevant:
            parts.append(f"[{item['category']}] {item['title']}: {item['content'][:220]}")

        joined = "\n".join(parts).strip()
        if len(joined) > max_chars:
            return joined[: max_chars - 3] + "..."
        return joined

    def close(self) -> None:
        with self._lock:
            self._conn.close()

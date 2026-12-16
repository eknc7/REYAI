"""Yapılandırılmış ajan gözlemlenebilirliği ve SQLite performans değerlendirme deposu."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from task_log import redact_secrets


class StructuredLogger:
    """Her ajan adımı için gizli bilgi maskeli yapılandırılmış JSONL olay günlüğü."""

    def __init__(self, log_path: Path) -> None:
        self.log_path = Path(log_path)
        self._lock = threading.Lock()

    def log_event(
        self,
        *,
        task_id: str,
        agent_name: str,
        model_name: str,
        execution_time: float,
        status: str,
        retry_count: int = 0,
        error_type: str | None = None,
        tokens_used: int | None = None,
        detail: str = "",
        owner_id: str | None = None,
    ) -> dict[str, Any]:
        """Tek bir ajan çalışma olayını JSONL dosyasına yazar."""
        entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "task_id": redact_secrets(str(task_id)),
            "agent_name": str(agent_name),
            "model_name": str(model_name),
            "execution_time": round(max(0.0, float(execution_time)), 4),
            "status": str(status),
            "retry_count": int(retry_count),
            "error_type": redact_secrets(str(error_type)) if error_type else None,
        }
        if tokens_used is not None:
            entry["tokens_used"] = int(tokens_used)
        if detail:
            entry["detail"] = redact_secrets(detail[:300])
        if owner_id is not None and str(owner_id).strip():
            entry["owner_id"] = str(owner_id).strip()[:80]

        with self._lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def read_events(self, limit: int = 50) -> list[dict[str, Any]]:
        """Kayıtlı son N yapılandırılmış olayı döndürür."""
        if limit <= 0 or not self.log_path.exists():
            return []
        lines = self.log_path.read_text(encoding="utf-8").splitlines()
        out: list[dict[str, Any]] = []
        for raw in lines[-limit:]:
            stripped = raw.strip()
            if stripped:
                out.append(json.loads(stripped))
        return out


class AgentMetricsStore:
    """Ajan başarı oranı, retry, süre, hata türü ve token metriklerini SQLite'ta tutar."""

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
                CREATE TABLE IF NOT EXISTS agent_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    agent_name TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    execution_time REAL NOT NULL,
                    status TEXT NOT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    error_type TEXT,
                    prompt_tokens INTEGER,
                    completion_tokens INTEGER,
                    total_tokens INTEGER
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS task_outcomes (
                    task_id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    completed INTEGER NOT NULL,
                    write_status TEXT,
                    total_steps INTEGER NOT NULL,
                    total_time REAL NOT NULL,
                    error_type TEXT
                )
                """
            )
            self._conn.commit()

    def record_agent_run(
        self,
        *,
        task_id: str,
        agent_name: str,
        model_name: str,
        execution_time: float,
        status: str,
        retry_count: int = 0,
        error_type: str | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        total_tokens: int | None = None,
    ) -> None:
        ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        clean_err = redact_secrets(str(error_type))[:120] if error_type else None
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO agent_runs (
                    timestamp, task_id, agent_name, model_name, execution_time,
                    status, retry_count, error_type, prompt_tokens, completion_tokens, total_tokens
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    redact_secrets(str(task_id)),
                    str(agent_name),
                    str(model_name),
                    max(0.0, float(execution_time)),
                    str(status),
                    int(retry_count),
                    clean_err,
                    prompt_tokens,
                    completion_tokens,
                    total_tokens,
                ),
            )
            self._conn.commit()

    def record_task_outcome(
        self,
        *,
        task_id: str,
        completed: bool,
        write_status: str | None,
        total_steps: int,
        total_time: float,
        error_type: str | None = None,
    ) -> None:
        ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        clean_err = redact_secrets(str(error_type))[:120] if error_type else None
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO task_outcomes (
                    task_id, timestamp, completed, write_status, total_steps, total_time, error_type
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    redact_secrets(str(task_id)),
                    ts,
                    1 if completed else 0,
                    write_status,
                    int(total_steps),
                    max(0.0, float(total_time)),
                    clean_err,
                ),
            )
            self._conn.commit()

    def get_agent_summary(self, agent_name: str | None = None) -> dict[str, dict[str, Any]]:
        """Her ajan (veya seçili ajan) için özet performans metriklerini döndürür."""
        with self._lock:
            if agent_name:
                rows = self._conn.execute(
                    """
                    SELECT agent_name, status, retry_count, execution_time, error_type,
                           prompt_tokens, completion_tokens, total_tokens
                    FROM agent_runs
                    WHERE agent_name = ?
                    """,
                    (agent_name,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT agent_name, status, retry_count, execution_time, error_type,
                           prompt_tokens, completion_tokens, total_tokens
                    FROM agent_runs
                    """
                ).fetchall()

        grouped: dict[str, dict[str, Any]] = {}
        for name, status, retries, elapsed, err_type, p_tok, c_tok, t_tok in rows:
            bucket = grouped.setdefault(
                name,
                {
                    "total_runs": 0,
                    "success_count": 0,
                    "success_rate": 0.0,
                    "total_retries": 0,
                    "avg_retry_count": 0.0,
                    "total_execution_time": 0.0,
                    "avg_execution_time": 0.0,
                    "error_types": {},
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                },
            )
            bucket["total_runs"] += 1
            if status in {"done", "başarılı", "succeeded"}:
                bucket["success_count"] += 1
            bucket["total_retries"] += int(retries or 0)
            bucket["total_execution_time"] += float(elapsed or 0.0)
            if err_type:
                errs = bucket["error_types"]
                errs[err_type] = errs.get(err_type, 0) + 1
            if p_tok:
                bucket["prompt_tokens"] += int(p_tok)
            if c_tok:
                bucket["completion_tokens"] += int(c_tok)
            if t_tok:
                bucket["total_tokens"] += int(t_tok)

        for bucket in grouped.values():
            n = bucket["total_runs"]
            bucket["success_rate"] = round(bucket["success_count"] / n, 4) if n else 0.0
            bucket["avg_retry_count"] = round(bucket["total_retries"] / n, 4) if n else 0.0
            bucket["avg_execution_time"] = round(bucket["total_execution_time"] / n, 4) if n else 0.0
        return grouped

    def get_task_completion_stats(self) -> dict[str, Any]:
        """Kayıtlı görevlerin tamamlanma oranı ve ortalama süresini döndürür."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT COUNT(*), COALESCE(SUM(completed), 0), COALESCE(AVG(total_time), 0.0)
                FROM task_outcomes
                """
            ).fetchone()
        total, completed, avg_time = int(row[0]), int(row[1]), float(row[2])
        return {
            "total_tasks": total,
            "completed_tasks": completed,
            "completion_rate": round(completed / total, 4) if total else 0.0,
            "avg_total_time": round(avg_time, 4),
        }

    def get_recent_task_outcomes(self, limit: int = 10) -> list[dict[str, Any]]:
        """Son tamamlanan veya hatalı biten görev kayıtlarını döndürür."""
        if limit <= 0:
            return []
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT task_id, timestamp, completed, write_status, total_steps, total_time, error_type
                FROM task_outcomes
                ORDER BY rowid DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        return [
            {
                "task_id": r[0],
                "timestamp": r[1],
                "completed": bool(r[2]),
                "write_status": r[3],
                "total_steps": int(r[4]),
                "total_time": round(float(r[5]), 4),
                "error_type": r[6],
            }
            for r in rows
        ]

    def close(self) -> None:
        with self._lock:
            self._conn.close()

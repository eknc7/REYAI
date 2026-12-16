"""SQLite-backed Durable Task Engine with idempotency, checkpoints, recovery, and canonical file locks."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Sequence

from data_governance import utc_now_iso
from permissions import validate_safe_path_syntax
from task_log import redact_secrets


class TaskState(str, Enum):
    CREATED = "CREATED"
    PLANNED = "PLANNED"
    QUEUED = "QUEUED"
    ASSIGNED = "ASSIGNED"
    RUNNING = "RUNNING"
    WAITING = "WAITING"
    BLOCKED = "BLOCKED"
    VALIDATING = "VALIDATING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


_ALLOWED_TRANSITIONS: dict[TaskState, frozenset[TaskState]] = {
    TaskState.CREATED: frozenset({TaskState.PLANNED, TaskState.QUEUED, TaskState.ASSIGNED, TaskState.BLOCKED, TaskState.CANCELLED}),
    TaskState.PLANNED: frozenset({TaskState.QUEUED, TaskState.ASSIGNED, TaskState.BLOCKED, TaskState.CANCELLED}),
    TaskState.QUEUED: frozenset({TaskState.ASSIGNED, TaskState.RUNNING, TaskState.BLOCKED, TaskState.CANCELLED}),
    TaskState.ASSIGNED: frozenset({TaskState.RUNNING, TaskState.WAITING, TaskState.BLOCKED, TaskState.CANCELLED}),
    TaskState.RUNNING: frozenset({TaskState.WAITING, TaskState.BLOCKED, TaskState.VALIDATING, TaskState.FAILED, TaskState.CANCELLED, TaskState.SUCCEEDED}),
    TaskState.WAITING: frozenset({TaskState.RUNNING, TaskState.QUEUED, TaskState.BLOCKED, TaskState.CANCELLED}),
    TaskState.BLOCKED: frozenset({TaskState.QUEUED, TaskState.ASSIGNED, TaskState.WAITING, TaskState.CANCELLED}),
    TaskState.VALIDATING: frozenset({TaskState.SUCCEEDED, TaskState.FAILED, TaskState.RUNNING, TaskState.WAITING, TaskState.BLOCKED, TaskState.CANCELLED}),
    TaskState.FAILED: frozenset({TaskState.QUEUED, TaskState.CANCELLED}),
    TaskState.SUCCEEDED: frozenset(),
    TaskState.CANCELLED: frozenset(),
}


class InvalidTransitionError(ValueError):
    """Raised when an invalid task state transition is attempted."""


class FileConflictError(RuntimeError):
    """Raised when two agents/tasks attempt to lock the same file concurrently."""


def _redact_obj(val: Any) -> Any:
    if isinstance(val, str):
        return redact_secrets(val)
    if isinstance(val, dict):
        return {str(k): _redact_obj(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_redact_obj(item) for item in val]
    return val


def _canonical_lock_path(file_path: str | Path) -> str:
    validate_safe_path_syntax(file_path)
    return os.path.normcase(os.path.realpath(str(file_path)))


class DurableTaskEngine:
    """Persistent SQLite task state machine, checkpoint store, and multi-agent file-lock registry."""

    SCHEMA_VERSION = 3

    def __init__(self, db_path: Path, *, emergency_stop: Any | None = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._emergency_stop = emergency_stop
        self._conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        self._init_schema()
        if self._emergency_stop is not None and hasattr(self._emergency_stop, "register_revoker"):
            self._emergency_stop.register_revoker(self.halt_active_tasks)

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS durable_tasks (
                    task_id TEXT PRIMARY KEY,
                    idempotency_key TEXT UNIQUE,
                    description TEXT NOT NULL,
                    priority INTEGER NOT NULL DEFAULT 5,
                    agent_id TEXT,
                    model TEXT,
                    provider TEXT,
                    depends_on_json TEXT NOT NULL,
                    permissions_json TEXT NOT NULL,
                    state TEXT NOT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    max_retries INTEGER NOT NULL DEFAULT 2,
                    timeout_sec REAL NOT NULL DEFAULT 300.0,
                    error_text TEXT,
                    result_summary TEXT,
                    cost_usd REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS task_checkpoints (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    step_name TEXT NOT NULL,
                    checkpoint_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS file_locks (
                    file_path TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    acquired_at TEXT NOT NULL
                )
                """
            )
            # Schema migration v1 -> v2
            ver = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
            if ver < 2:
                task_cols = {r[1] for r in self._conn.execute("PRAGMA table_info(durable_tasks)").fetchall()}
                if "requires_reverification" not in task_cols:
                    self._conn.execute("ALTER TABLE durable_tasks ADD COLUMN requires_reverification INTEGER NOT NULL DEFAULT 0")
                if "delegation_chain_json" not in task_cols:
                    self._conn.execute("ALTER TABLE durable_tasks ADD COLUMN delegation_chain_json TEXT NOT NULL DEFAULT '[]'")
                lock_cols = {r[1] for r in self._conn.execute("PRAGMA table_info(file_locks)").fetchall()}
                if "lock_expires_at" not in lock_cols:
                    self._conn.execute("ALTER TABLE file_locks ADD COLUMN lock_expires_at TEXT")
            if ver < 3:
                task_cols = {r[1] for r in self._conn.execute("PRAGMA table_info(durable_tasks)").fetchall()}
                if "owner_id" not in task_cols:
                    self._conn.execute("ALTER TABLE durable_tasks ADD COLUMN owner_id TEXT")
                self._conn.execute(f"PRAGMA user_version = {self.SCHEMA_VERSION}")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _assert_allowed(self, action: str) -> None:
        if self._emergency_stop is not None:
            self._emergency_stop.assert_tool_allowed(action, is_mutating=True)

    def halt_active_tasks(self) -> int:
        """Called on EmergencyStop: move active tasks to BLOCKED and release all file locks."""
        now = utc_now_iso()
        with self._lock:
            rows = self._conn.execute(
                "SELECT task_id FROM durable_tasks WHERE state IN (?, ?, ?, ?)",
                (TaskState.RUNNING.value, TaskState.VALIDATING.value, TaskState.QUEUED.value, TaskState.ASSIGNED.value),
            ).fetchall()
            for (tid,) in rows:
                self._conn.execute(
                    "UPDATE durable_tasks SET state = ?, error_text = ?, requires_reverification = 1, updated_at = ? WHERE task_id = ?",
                    (TaskState.BLOCKED.value, "Halted by EmergencyStop", now, tid),
                )
            self._conn.execute("DELETE FROM file_locks")
            self._conn.commit()
            return len(rows)

    def create_task(
        self,
        *,
        description: str,
        priority: int = 5,
        agent_id: str | None = None,
        depends_on: Sequence[str] = (),
        permissions: Sequence[str] = (),
        idempotency_key: str | None = None,
        max_retries: int = 2,
        timeout_sec: float = 300.0,
        owner_id: str | None = None,
    ) -> dict[str, Any]:
        self._assert_allowed("durable_tasks.create_task")
        clean_desc = redact_secrets(description.strip())[:1000]
        clean_idem = idempotency_key.strip() if isinstance(idempotency_key, str) and idempotency_key.strip() else None
        clean_owner = owner_id.strip()[:80] if isinstance(owner_id, str) and owner_id.strip() else None
        now = utc_now_iso()
        with self._lock:
            if clean_idem:
                existing = self._conn.execute(
                    "SELECT task_id FROM durable_tasks WHERE idempotency_key = ?",
                    (clean_idem,),
                ).fetchone()
                if existing:
                    return self.get_task(existing[0])  # type: ignore[return-value]

            task_id = f"task-{uuid.uuid4().hex[:10]}"
            try:
                self._conn.execute(
                    """
                    INSERT INTO durable_tasks (
                        task_id, idempotency_key, description, priority, agent_id,
                        depends_on_json, permissions_json, state, max_retries, timeout_sec,
                        created_at, updated_at, owner_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task_id,
                        clean_idem,
                        clean_desc,
                        int(priority),
                        agent_id,
                        json.dumps(list(depends_on)),
                        json.dumps(list(permissions)),
                        TaskState.CREATED.value,
                        int(max_retries),
                        float(timeout_sec),
                        now,
                        now,
                        clean_owner,
                    ),
                )
                self._conn.commit()
            except sqlite3.IntegrityError:
                self._conn.rollback()
                if clean_idem:
                    existing = self._conn.execute(
                        "SELECT task_id FROM durable_tasks WHERE idempotency_key = ?",
                        (clean_idem,),
                    ).fetchone()
                    if existing:
                        return self.get_task(existing[0])  # type: ignore[return-value]
                raise
            except Exception:
                self._conn.rollback()
                raise
            return self.get_task(task_id)  # type: ignore[return-value]

    @staticmethod
    def _safe_json_loads(raw: str | None, default: Any) -> tuple[Any, bool]:
        if raw is None:
            return default, False
        try:
            return json.loads(raw), False
        except (json.JSONDecodeError, TypeError):
            return default, True

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT task_id, idempotency_key, description, priority, agent_id, model, provider,
                       depends_on_json, permissions_json, state, retry_count, max_retries,
                       timeout_sec, error_text, result_summary, cost_usd,
                       created_at, started_at, finished_at, updated_at,
                       requires_reverification, delegation_chain_json, owner_id
                FROM durable_tasks WHERE task_id = ?
                """,
                (task_id,),
            ).fetchone()
            if not row:
                return None
            cps = self._conn.execute(
                "SELECT step_name, checkpoint_json, created_at FROM task_checkpoints WHERE task_id = ? ORDER BY id DESC LIMIT 1",
                (task_id,),
            ).fetchone()
        deps, c1 = self._safe_json_loads(row[7], [])
        perms, c2 = self._safe_json_loads(row[8], [])
        chain, c3 = self._safe_json_loads(row[21], [])
        cp_data, c4 = self._safe_json_loads(cps[1], {}) if cps else (None, False)
        return {
            "task_id": row[0],
            "idempotency_key": row[1],
            "description": row[2],
            "priority": row[3],
            "agent_id": row[4],
            "model": row[5],
            "provider": row[6],
            "depends_on": deps,
            "permissions": perms,
            "state": row[9],
            "retry_count": row[10],
            "max_retries": row[11],
            "timeout_sec": row[12],
            "error_text": row[13],
            "result_summary": row[14],
            "cost_usd": row[15],
            "created_at": row[16],
            "started_at": row[17],
            "finished_at": row[18],
            "updated_at": row[19],
            "requires_reverification": bool(row[20]),
            "delegation_chain": chain,
            "owner_id": row[22],
            "corrupted": bool(c1 or c2 or c3 or c4),
            "latest_checkpoint": (
                {"step_name": cps[0], "data": cp_data, "created_at": cps[2]} if cps else None
            ),
        }

    def transition(
        self,
        task_id: str,
        new_state: TaskState,
        *,
        agent_id: str | None = None,
        model: str | None = None,
        provider: str | None = None,
        error_text: str | None = None,
        result_summary: str | None = None,
        cost_usd: float | None = None,
        delegation_chain: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        self._assert_allowed(f"durable_tasks.transition:{new_state.value}")
        now = utc_now_iso()
        with self._lock:
            cur_row = self._conn.execute(
                "SELECT state, retry_count, max_retries, depends_on_json, requires_reverification FROM durable_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if not cur_row:
                raise KeyError(f"Unknown task_id: {task_id!r}")
            try:
                cur_state = TaskState(cur_row[0])
            except ValueError as exc:
                raise InvalidTransitionError(f"Corrupted task state {cur_row[0]!r} for task {task_id!r}") from exc
            if new_state not in _ALLOWED_TRANSITIONS[cur_state]:
                raise InvalidTransitionError(f"Invalid transition {cur_state.value} -> {new_state.value}")

            retry_count = int(cur_row[1])
            max_retries = int(cur_row[2])
            if cur_state == TaskState.FAILED and new_state == TaskState.QUEUED:
                if retry_count >= max_retries:
                    raise InvalidTransitionError(f"Max retries ({max_retries}) exceeded for task {task_id!r}.")
                retry_inc = 1
            else:
                retry_inc = 0

            if new_state == TaskState.RUNNING:
                if int(cur_row[4] or 0) == 1:
                    raise PermissionError(
                        f"Task '{task_id}' requires permission/approval re-verification via resume_task() after restart."
                    )
                deps, _ = self._safe_json_loads(cur_row[3], [])
                for dep_id in deps:
                    dep_row = self._conn.execute(
                        "SELECT state FROM durable_tasks WHERE task_id = ?", (dep_id,)
                    ).fetchone()
                    if not dep_row or dep_row[0] != TaskState.SUCCEEDED.value:
                        raise InvalidTransitionError(
                            f"Task '{task_id}' cannot run until dependency '{dep_id}' is SUCCEEDED."
                        )

            started = now if (new_state == TaskState.RUNNING) else None
            finished = now if new_state in {TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED} else None
            clear_err_on_retry = (cur_state == TaskState.FAILED and new_state == TaskState.QUEUED)
            clean_err = redact_secrets(error_text)[:500] if error_text else None
            clean_res = redact_secrets(result_summary)[:1000] if result_summary else None
            chain_json = json.dumps(list(delegation_chain)) if delegation_chain is not None else None

            try:
                self._conn.execute(
                    """
                    UPDATE durable_tasks
                    SET state = ?,
                        agent_id = COALESCE(?, agent_id),
                        model = COALESCE(?, model),
                        provider = COALESCE(?, provider),
                        retry_count = retry_count + ?,
                        error_text = CASE WHEN ? THEN NULL ELSE COALESCE(?, error_text) END,
                        result_summary = COALESCE(?, result_summary),
                        cost_usd = COALESCE(?, cost_usd),
                        delegation_chain_json = COALESCE(?, delegation_chain_json),
                        started_at = COALESCE(started_at, ?),
                        finished_at = CASE WHEN ? THEN NULL ELSE COALESCE(?, finished_at) END,
                        updated_at = ?
                    WHERE task_id = ?
                    """,
                    (
                        new_state.value,
                        agent_id,
                        model,
                        provider,
                        retry_inc,
                        1 if clear_err_on_retry else 0,
                        clean_err,
                        clean_res,
                        cost_usd,
                        chain_json,
                        started,
                        1 if clear_err_on_retry else 0,
                        finished,
                        now,
                        task_id,
                    ),
                )
                if new_state in {TaskState.SUCCEEDED, TaskState.CANCELLED, TaskState.FAILED, TaskState.BLOCKED}:
                    self._conn.execute("DELETE FROM file_locks WHERE task_id = ?", (task_id,))
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            return self.get_task(task_id)  # type: ignore[return-value]

    def save_checkpoint(self, task_id: str, step_name: str, data: dict[str, Any]) -> None:
        self._assert_allowed("durable_tasks.save_checkpoint")
        now = utc_now_iso()
        clean_json = json.dumps(_redact_obj(data), ensure_ascii=False)
        with self._lock:
            exists = self._conn.execute("SELECT 1 FROM durable_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if not exists:
                raise KeyError(f"Unknown task_id: {task_id!r}")
            try:
                self._conn.execute(
                    "INSERT INTO task_checkpoints (task_id, step_name, checkpoint_json, created_at) VALUES (?, ?, ?, ?)",
                    (task_id, step_name, clean_json, now),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def recover_interrupted_tasks(self) -> list[dict[str, Any]]:
        """On restart, move RUNNING/VALIDATING tasks back to WAITING, release locks, and require re-verification."""
        now = utc_now_iso()
        with self._lock:
            rows = self._conn.execute(
                "SELECT task_id FROM durable_tasks WHERE state IN (?, ?)",
                (TaskState.RUNNING.value, TaskState.VALIDATING.value),
            ).fetchall()
            recovered: list[dict[str, Any]] = []
            for (tid,) in rows:
                try:
                    self._conn.execute(
                        "UPDATE durable_tasks SET state = ?, error_text = ?, requires_reverification = 1, updated_at = ? WHERE task_id = ?",
                        (TaskState.WAITING.value, "Recovered after restart", now, tid),
                    )
                    self._conn.execute("DELETE FROM file_locks WHERE task_id = ?", (tid,))
                    self._conn.commit()
                    t = self.get_task(tid)
                    if t is not None:
                        recovered.append(t)
                except Exception:
                    self._conn.rollback()
            return recovered

    def resume_task(
        self,
        task_id: str,
        *,
        permissions_verified: bool = False,
        approval_valid: bool = False,
    ) -> dict[str, Any]:
        """Resume a WAITING task only after re-verifying permissions & fresh (non-expired) approvals."""
        self._assert_allowed("durable_tasks.resume_task")
        if not permissions_verified or not approval_valid:
            raise PermissionError(
                "Cannot resume interrupted task without re-verifying permissions and fresh user approval."
            )
        with self._lock:
            self._conn.execute(
                "UPDATE durable_tasks SET requires_reverification = 0, updated_at = ? WHERE task_id = ?",
                (utc_now_iso(), task_id),
            )
            self._conn.commit()
        return self.transition(task_id, TaskState.RUNNING)

    def _reap_expired_locks_unlocked(self) -> int:
        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        cur = self._conn.execute(
            "DELETE FROM file_locks WHERE lock_expires_at IS NOT NULL AND lock_expires_at <= ?",
            (now_iso,),
        )
        return cur.rowcount

    def acquire_file_lock(
        self,
        *,
        file_path: str,
        task_id: str,
        agent_id: str,
        ttl_sec: float = 300.0,
    ) -> None:
        self._assert_allowed("durable_tasks.acquire_file_lock")
        norm = _canonical_lock_path(file_path)
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat(timespec="seconds")
        exp = (now_dt + timedelta(seconds=max(1.0, float(ttl_sec)))).isoformat(timespec="seconds")
        with self._lock:
            task_row = self._conn.execute("SELECT state FROM durable_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if not task_row:
                raise KeyError(f"Unknown task_id for file lock: {task_id!r}")
            if task_row[0] in {TaskState.SUCCEEDED.value, TaskState.CANCELLED.value, TaskState.FAILED.value}:
                raise InvalidTransitionError(f"Cannot lock file for terminal task '{task_id}' ({task_row[0]}).")

            self._reap_expired_locks_unlocked()
            existing = self._conn.execute(
                "SELECT task_id, agent_id FROM file_locks WHERE file_path = ?",
                (norm,),
            ).fetchone()
            if existing and (existing[0] != task_id or existing[1] != agent_id):
                raise FileConflictError(
                    f"File '{file_path}' is already locked by task={existing[0]}, agent={existing[1]}."
                )
            try:
                self._conn.execute(
                    "INSERT OR REPLACE INTO file_locks (file_path, task_id, agent_id, acquired_at, lock_expires_at) VALUES (?, ?, ?, ?, ?)",
                    (norm, task_id, agent_id, now, exp),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def release_file_lock(
        self,
        *,
        file_path: str,
        task_id: str,
        agent_id: str | None = None,
    ) -> None:
        norm = _canonical_lock_path(file_path)
        with self._lock:
            if agent_id is not None:
                self._conn.execute(
                    "DELETE FROM file_locks WHERE file_path = ? AND task_id = ? AND agent_id = ?",
                    (norm, task_id, agent_id),
                )
            else:
                self._conn.execute("DELETE FROM file_locks WHERE file_path = ? AND task_id = ?", (norm, task_id))
            self._conn.commit()

    def list_tasks(self, limit: int = 50, *, owner_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if owner_id is not None:
                rows = self._conn.execute(
                    "SELECT task_id FROM durable_tasks WHERE owner_id = ? ORDER BY rowid DESC LIMIT ?",
                    (str(owner_id), int(limit)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT task_id FROM durable_tasks ORDER BY rowid DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        return [t for (tid,) in rows if (t := self.get_task(tid)) is not None]

    def list_file_locks(self) -> list[dict[str, Any]]:
        with self._lock:
            self._reap_expired_locks_unlocked()
            self._conn.commit()
            rows = self._conn.execute(
                "SELECT file_path, task_id, agent_id, acquired_at, lock_expires_at FROM file_locks ORDER BY acquired_at DESC"
            ).fetchall()
        return [
            {"file_path": r[0], "task_id": r[1], "agent_id": r[2], "acquired_at": r[3], "lock_expires_at": r[4]}
            for r in rows
        ]

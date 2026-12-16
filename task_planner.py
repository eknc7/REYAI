"""SQLite tabanlı çok oturumlu görev planlayıcı (Phase 9.3)."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from task_log import redact_secrets


class MultiSessionTaskPlanner:
    """Birden fazla oturuma yayılan görev planlarını SQLite üzerinde saklar."""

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
                CREATE TABLE IF NOT EXISTS multi_session_plans (
                    plan_id TEXT PRIMARY KEY,
                    project_key TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    status TEXT NOT NULL,
                    context_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS plan_steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plan_id TEXT NOT NULL,
                    step_id TEXT NOT NULL,
                    agent TEXT NOT NULL,
                    instruction TEXT NOT NULL,
                    depends_on_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_summary TEXT,
                    thread_id TEXT,
                    updated_at TEXT NOT NULL,
                    UNIQUE(plan_id, step_id)
                )
                """
            )
            self._conn.commit()

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

    def create_plan(
        self,
        *,
        project_key: str,
        goal: str,
        steps: list[dict[str, Any]],
        context: dict[str, Any] | None = None,
        plan_id: str | None = None,
    ) -> dict[str, Any]:
        if not steps:
            raise ValueError("Çok oturumlu plan için en az bir adım gereklidir.")
        pid = plan_id or f"plan-{uuid.uuid4().hex[:8]}"
        ts = self._now_iso()
        clean_goal = redact_secrets(goal.strip())[:1000]
        clean_ctx = redact_secrets(json.dumps(context or {}, ensure_ascii=False))

        # Önce tüm adımları ve bağımlılıkları doğrula (yarım SQLite işlemi kalmasın)
        prepared_steps: list[tuple[str, str, str, str]] = []
        seen_ids: set[str] = set()
        for idx, st in enumerate(steps, 1):
            sid = str(st.get("step_id") or f"step_{idx}")
            if sid in seen_ids:
                raise ValueError(f"Yinelenen adım kimliği: {sid}")
            seen_ids.add(sid)
            deps = list(st.get("depends_on", []))
            if any(d not in seen_ids for d in deps):
                raise ValueError(f"Geçersiz veya ileri bağımlılık: {deps}")
            prepared_steps.append(
                (
                    sid,
                    str(st.get("agent") or "coder"),
                    redact_secrets(str(st.get("instruction") or clean_goal))[:1000],
                    json.dumps(deps, ensure_ascii=False),
                )
            )

        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO multi_session_plans (
                        plan_id, project_key, goal, status, context_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (pid, project_key, clean_goal, "pending", clean_ctx, ts, ts),
                )
                for sid, agent_name, instr, deps_json in prepared_steps:
                    self._conn.execute(
                        """
                        INSERT INTO plan_steps (
                            plan_id, step_id, agent, instruction, depends_on_json,
                            status, result_summary, thread_id, updated_at
                        ) VALUES (?, ?, ?, ?, ?, 'pending', NULL, NULL, ?)
                        """,
                        (pid, sid, agent_name, instr, deps_json, ts),
                    )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return self.get_plan(pid)  # type: ignore[return-value]

    def get_plan(self, plan_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT plan_id, project_key, goal, status, context_json, created_at, updated_at
                FROM multi_session_plans
                WHERE plan_id = ?
                """,
                (plan_id,),
            ).fetchone()
            if not row:
                return None
            step_rows = self._conn.execute(
                """
                SELECT step_id, agent, instruction, depends_on_json, status,
                       result_summary, thread_id, updated_at
                FROM plan_steps
                WHERE plan_id = ?
                ORDER BY id ASC
                """,
                (plan_id,),
            ).fetchall()

        steps = [
            {
                "step_id": s[0],
                "agent": s[1],
                "instruction": s[2],
                "depends_on": json.loads(s[3]),
                "status": s[4],
                "result_summary": s[5],
                "thread_id": s[6],
                "updated_at": s[7],
            }
            for s in step_rows
        ]
        return {
            "plan_id": row[0],
            "project_key": row[1],
            "goal": row[2],
            "status": row[3],
            "context": json.loads(row[4]),
            "created_at": row[5],
            "updated_at": row[6],
            "steps": steps,
        }

    def list_plans(self, limit: int = 20) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT plan_id, project_key, goal, status, created_at, updated_at
                FROM multi_session_plans
                ORDER BY rowid DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        plans: list[dict[str, Any]] = []
        for r in rows:
            full = self.get_plan(r[0])
            if full:
                plans.append(full)
        return plans

    def get_next_ready_step(self, plan_id: str) -> dict[str, Any] | None:
        """Tamamlanmamış ve tüm bağımlılıkları 'done' olan ilk adımı döndürür (tekrar çalıştırmaz)."""
        plan = self.get_plan(plan_id)
        if not plan:
            return None
        by_id = {st["step_id"]: st for st in plan["steps"]}
        for st in plan["steps"]:
            if st["status"] in {"done", "skipped"}:
                continue
            if st["status"] == "waiting_approval":
                return st
            deps_ok = all(by_id[dep]["status"] == "done" for dep in st["depends_on"])
            if deps_ok and st["status"] in {"pending", "in_progress", "failed"}:
                return st
        return None

    def mark_step_status(
        self,
        *,
        plan_id: str,
        step_id: str,
        status: str,
        result_summary: str | None = None,
        thread_id: str | None = None,
    ) -> None:
        ts = self._now_iso()
        clean_res = redact_secrets(result_summary)[:600] if result_summary else None
        with self._lock:
            self._conn.execute(
                """
                UPDATE plan_steps
                SET status = ?, result_summary = COALESCE(?, result_summary),
                    thread_id = COALESCE(?, thread_id), updated_at = ?
                WHERE plan_id = ? AND step_id = ?
                """,
                (status, clean_res, thread_id, ts, plan_id, step_id),
            )
            step_rows = self._conn.execute(
                "SELECT status FROM plan_steps WHERE plan_id = ?",
                (plan_id,),
            ).fetchall()
            statuses = {r[0] for r in step_rows}
            if statuses and statuses.issubset({"done", "skipped"}):
                plan_status = "done"
            elif "waiting_approval" in statuses:
                plan_status = "waiting_approval"
            elif "failed" in statuses and "pending" not in statuses and "in_progress" not in statuses:
                plan_status = "failed"
            else:
                plan_status = "in_progress"
            self._conn.execute(
                "UPDATE multi_session_plans SET status = ?, updated_at = ? WHERE plan_id = ?",
                (plan_status, ts, plan_id),
            )
            self._conn.commit()

    def update_context(self, plan_id: str, extra_context: dict[str, Any]) -> None:
        plan = self.get_plan(plan_id)
        if not plan:
            return
        merged = dict(plan.get("context", {}))
        merged.update(extra_context)
        clean_merged = redact_secrets(json.dumps(merged, ensure_ascii=False))
        ts = self._now_iso()
        with self._lock:
            self._conn.execute(
                "UPDATE multi_session_plans SET context_json = ?, updated_at = ? WHERE plan_id = ?",
                (clean_merged, ts, plan_id),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

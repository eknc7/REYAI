"""SQLite-backed BudgetManager with atomic reservations and hard daily/monthly/provider/concurrency limits."""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class BudgetExceededError(PermissionError):
    """Raised fail-closed when an operation would exceed a configured spending limit."""


def _require_finite_non_negative(value: Any, *, field_name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field_name} cannot be a boolean.")
    try:
        fval = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{field_name} must be a finite number.") from exc
    if not math.isfinite(fval) or fval < 0.0:
        raise ValueError(f"{field_name} must be finite and >= 0 (got {value!r}).")
    return fval


@dataclass(frozen=True)
class BudgetLimits:
    daily_limit_usd: float = 5.0
    monthly_limit_usd: float = 50.0
    provider_limits_usd: dict[str, float] = field(default_factory=dict)
    max_concurrent_tasks: int = 8
    max_task_cost_usd: float | None = None

    def __post_init__(self) -> None:
        d_lim = _require_finite_non_negative(self.daily_limit_usd, field_name="daily_limit_usd")
        m_lim = _require_finite_non_negative(self.monthly_limit_usd, field_name="monthly_limit_usd")
        norm_prov: dict[str, float] = {}
        for k, v in (self.provider_limits_usd or {}).items():
            clean_k = str(k).strip().lower()
            if clean_k:
                norm_prov[clean_k] = _require_finite_non_negative(v, field_name=f"provider_limits_usd[{clean_k}]")
        if isinstance(self.max_concurrent_tasks, bool) or int(self.max_concurrent_tasks) < 1:
            raise ValueError("max_concurrent_tasks must be >= 1.")
        t_cap = (
            _require_finite_non_negative(self.max_task_cost_usd, field_name="max_task_cost_usd")
            if self.max_task_cost_usd is not None
            else None
        )
        object.__setattr__(self, "daily_limit_usd", d_lim)
        object.__setattr__(self, "monthly_limit_usd", m_lim)
        object.__setattr__(self, "provider_limits_usd", norm_prov)
        object.__setattr__(self, "max_concurrent_tasks", int(self.max_concurrent_tasks))
        object.__setattr__(self, "max_task_cost_usd", t_cap)

    def to_dict(self) -> dict[str, Any]:
        return {
            "daily_limit_usd": round(self.daily_limit_usd, 4),
            "monthly_limit_usd": round(self.monthly_limit_usd, 4),
            "provider_limits_usd": {k: round(v, 4) for k, v in self.provider_limits_usd.items()},
            "max_concurrent_tasks": self.max_concurrent_tasks,
            "max_task_cost_usd": round(self.max_task_cost_usd, 4) if self.max_task_cost_usd is not None else None,
        }


class BudgetManager:
    """Tracks estimated, reserved, and actual model + cloud compute spend with atomic enforcement."""

    def __init__(
        self,
        db_path: Path,
        *,
        limits: BudgetLimits | None = None,
        emergency_stop: Any | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._limits = limits or BudgetLimits()
        self._emergency_stop = emergency_stop
        self._conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS spend_ledger (
                    entry_id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    day_key TEXT NOT NULL,
                    month_key TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model_or_resource TEXT NOT NULL,
                    estimated_cost_usd REAL NOT NULL,
                    actual_cost_usd REAL,
                    cost_source TEXT NOT NULL,
                    tokens_in INTEGER NOT NULL DEFAULT 0,
                    tokens_out INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS spend_reservations (
                    reservation_id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    day_key TEXT NOT NULL,
                    month_key TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model_or_resource TEXT NOT NULL,
                    reserved_cost_usd REAL NOT NULL,
                    status TEXT NOT NULL
                )
                """
            )
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_spend_day ON spend_ledger(day_key)")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_spend_month_prov ON spend_ledger(month_key, provider)")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_res_status_day ON spend_reservations(status, day_key)")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS budget_config (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    limits_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            row = self._conn.execute("SELECT limits_json FROM budget_config WHERE id = 1").fetchone()
            if row:
                data = json.loads(row[0])
                self._limits = BudgetLimits(
                    daily_limit_usd=float(data.get("daily_limit_usd", 5.0)),
                    monthly_limit_usd=float(data.get("monthly_limit_usd", 50.0)),
                    provider_limits_usd={
                        str(k).lower(): float(v) for k, v in (data.get("provider_limits_usd") or {}).items()
                    },
                    max_concurrent_tasks=int(data.get("max_concurrent_tasks", 8)),
                    max_task_cost_usd=(
                        float(data["max_task_cost_usd"]) if data.get("max_task_cost_usd") is not None else None
                    ),
                )
            else:
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                self._conn.execute(
                    "INSERT INTO budget_config (id, limits_json, updated_at) VALUES (1, ?, ?)",
                    (json.dumps(self._limits.to_dict()), now),
                )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @property
    def limits(self) -> BudgetLimits:
        with self._lock:
            return self._limits

    def update_limits(
        self,
        *,
        daily_limit_usd: float | None = None,
        monthly_limit_usd: float | None = None,
        provider_limits_usd: dict[str, float] | None = None,
        max_concurrent_tasks: int | None = None,
        max_task_cost_usd: float | None = None,
        confirm_user: bool = False,
    ) -> BudgetLimits:
        if self._emergency_stop is not None:
            self._emergency_stop.assert_tool_allowed("budget.update_limits", is_mutating=True)
        with self._lock:
            cur = self._limits
            new_daily = (
                _require_finite_non_negative(daily_limit_usd, field_name="daily_limit_usd")
                if daily_limit_usd is not None
                else cur.daily_limit_usd
            )
            new_monthly = (
                _require_finite_non_negative(monthly_limit_usd, field_name="monthly_limit_usd")
                if monthly_limit_usd is not None
                else cur.monthly_limit_usd
            )
            new_prov = dict(cur.provider_limits_usd)
            if provider_limits_usd is not None:
                for k, v in provider_limits_usd.items():
                    clean_k = str(k).strip().lower()
                    if clean_k:
                        new_prov[clean_k] = _require_finite_non_negative(v, field_name=f"provider_limits_usd[{clean_k}]")
            new_conc = int(max_concurrent_tasks) if max_concurrent_tasks is not None else cur.max_concurrent_tasks
            new_task_cap = (
                _require_finite_non_negative(max_task_cost_usd, field_name="max_task_cost_usd")
                if max_task_cost_usd is not None
                else cur.max_task_cost_usd
            )

            raising = (
                new_daily > cur.daily_limit_usd
                or new_monthly > cur.monthly_limit_usd
                or any(new_prov.get(k, 0.0) > cur.provider_limits_usd.get(k, float("inf")) for k in new_prov)
                or new_conc > cur.max_concurrent_tasks
                or (new_task_cap is not None and (cur.max_task_cost_usd is None or new_task_cap > cur.max_task_cost_usd))
            )
            if raising and not confirm_user:
                raise PermissionError(
                    "Raising budget hard-limits requires explicit user approval (confirm_user=True)."
                )

            self._limits = BudgetLimits(
                daily_limit_usd=new_daily,
                monthly_limit_usd=new_monthly,
                provider_limits_usd=new_prov,
                max_concurrent_tasks=new_conc,
                max_task_cost_usd=new_task_cap,
            )
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self._conn.execute(
                "UPDATE budget_config SET limits_json = ?, updated_at = ? WHERE id = 1",
                (json.dumps(self._limits.to_dict()), now),
            )
            self._conn.commit()
            return self._limits

    def _period_totals_unlocked(
        self, day_key: str, month_key: str, provider: str | None = None
    ) -> tuple[float, float, float, float, float, float, int]:
        daily_spent = float(
            self._conn.execute(
                "SELECT COALESCE(SUM(COALESCE(actual_cost_usd, estimated_cost_usd)), 0.0) FROM spend_ledger WHERE day_key = ?",
                (day_key,),
            ).fetchone()[0]
        )
        monthly_spent = float(
            self._conn.execute(
                "SELECT COALESCE(SUM(COALESCE(actual_cost_usd, estimated_cost_usd)), 0.0) FROM spend_ledger WHERE month_key = ?",
                (month_key,),
            ).fetchone()[0]
        )
        daily_res = float(
            self._conn.execute(
                "SELECT COALESCE(SUM(reserved_cost_usd), 0.0) FROM spend_reservations WHERE status = 'reserved' AND day_key = ?",
                (day_key,),
            ).fetchone()[0]
        )
        monthly_res = float(
            self._conn.execute(
                "SELECT COALESCE(SUM(reserved_cost_usd), 0.0) FROM spend_reservations WHERE status = 'reserved' AND month_key = ?",
                (month_key,),
            ).fetchone()[0]
        )
        active_cnt = int(
            self._conn.execute("SELECT COUNT(*) FROM spend_reservations WHERE status = 'reserved'").fetchone()[0]
        )
        prov_total = 0.0
        if provider:
            p_low = provider.strip().lower()
            prov_spent = float(
                self._conn.execute(
                    "SELECT COALESCE(SUM(COALESCE(actual_cost_usd, estimated_cost_usd)), 0.0) FROM spend_ledger WHERE month_key = ? AND provider = ?",
                    (month_key, p_low),
                ).fetchone()[0]
            )
            prov_res = float(
                self._conn.execute(
                    "SELECT COALESCE(SUM(reserved_cost_usd), 0.0) FROM spend_reservations WHERE status = 'reserved' AND month_key = ? AND provider = ?",
                    (month_key, p_low),
                ).fetchone()[0]
            )
            prov_total = prov_spent + prov_res
        return daily_spent + daily_res, monthly_spent + monthly_res, prov_total, daily_res, monthly_res, daily_spent, active_cnt

    def _assert_within_limits_unlocked(self, *, day_key: str, month_key: str, provider: str, est: float) -> None:
        daily, monthly, prov_total, _, _, _, active_cnt = self._period_totals_unlocked(day_key, month_key, provider)
        if self._limits.max_task_cost_usd is not None and est > self._limits.max_task_cost_usd:
            raise BudgetExceededError(
                f"Task cost (${est:.4f}) exceeds per-task cap (${self._limits.max_task_cost_usd:.4f})."
            )
        if daily + est > self._limits.daily_limit_usd:
            raise BudgetExceededError(
                f"Daily budget hard-limit exceeded (${daily + est:.4f} > ${self._limits.daily_limit_usd:.4f})."
            )
        if monthly + est > self._limits.monthly_limit_usd:
            raise BudgetExceededError(
                f"Monthly budget hard-limit exceeded (${monthly + est:.4f} > ${self._limits.monthly_limit_usd:.4f})."
            )
        prov_cap = self._limits.provider_limits_usd.get(provider)
        if prov_cap is not None and prov_total + est > prov_cap:
            raise BudgetExceededError(
                f"Provider '{provider}' budget hard-limit exceeded (${prov_total + est:.4f} > ${prov_cap:.4f})."
            )
        _ = active_cnt

    def check_budget(self, *, provider: str, estimated_cost_usd: float) -> None:
        est = _require_finite_non_negative(estimated_cost_usd, field_name="estimated_cost_usd")
        now = datetime.now(timezone.utc)
        day_key = now.strftime("%Y-%m-%d")
        month_key = now.strftime("%Y-%m")
        prov = provider.strip().lower()
        with self._lock:
            self._assert_within_limits_unlocked(day_key=day_key, month_key=month_key, provider=prov, est=est)

    def reserve_budget(
        self,
        *,
        task_id: str,
        category: str,
        provider: str,
        model_or_resource: str,
        estimated_cost_usd: float | None,
        unknown_cost_fallback_usd: float | None = None,
    ) -> str:
        """Atomically check limits + concurrency and reserve worst-case cost inside BEGIN IMMEDIATE."""
        if category not in {"model", "compute"}:
            raise ValueError(f"Invalid spend category: {category!r}")
        if estimated_cost_usd is None:
            if unknown_cost_fallback_usd is not None:
                est = _require_finite_non_negative(unknown_cost_fallback_usd, field_name="unknown_cost_fallback_usd")
                if est <= 0.0:
                    raise BudgetExceededError("Unknown cost fallback must be > 0 (fail-closed).")
            else:
                raise BudgetExceededError("Unknown cost cannot be treated as $0.00 (fail-closed).")
        else:
            est = _require_finite_non_negative(estimated_cost_usd, field_name="estimated_cost_usd")

        now = datetime.now(timezone.utc)
        day_key = now.strftime("%Y-%m-%d")
        month_key = now.strftime("%Y-%m")
        prov = provider.strip().lower()
        res_id = f"res-{uuid.uuid4().hex[:12]}"

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                active_cnt = int(
                    self._conn.execute("SELECT COUNT(*) FROM spend_reservations WHERE status = 'reserved'").fetchone()[0]
                )
                if active_cnt >= self._limits.max_concurrent_tasks:
                    raise BudgetExceededError(
                        f"Concurrent cloud task limit exceeded ({active_cnt} >= {self._limits.max_concurrent_tasks})."
                    )
                self._assert_within_limits_unlocked(day_key=day_key, month_key=month_key, provider=prov, est=est)
                self._conn.execute(
                    """
                    INSERT INTO spend_reservations (
                        reservation_id, timestamp, day_key, month_key, task_id,
                        category, provider, model_or_resource, reserved_cost_usd, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'reserved')
                    """,
                    (
                        res_id,
                        now.isoformat(timespec="seconds"),
                        day_key,
                        month_key,
                        task_id,
                        category,
                        prov,
                        model_or_resource,
                        est,
                    ),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return res_id

    def settle_reservation(
        self,
        reservation_id: str,
        *,
        actual_cost_usd: float | None,
        cost_source: str = "actual",
        tokens_in: int = 0,
        tokens_out: int = 0,
    ) -> str:
        """Settle an active reservation under its original day_key/month_key."""
        if cost_source not in {"actual", "estimated", "unavailable"}:
            raise ValueError(f"Invalid cost_source: {cost_source!r}")
        eff_actual: float | None = None
        if actual_cost_usd is not None and cost_source != "unavailable":
            eff_actual = _require_finite_non_negative(actual_cost_usd, field_name="actual_cost_usd")

        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        entry_id = f"cost-{uuid.uuid4().hex[:10]}"
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    """
                    SELECT day_key, month_key, task_id, category, provider, model_or_resource, reserved_cost_usd, status
                    FROM spend_reservations WHERE reservation_id = ?
                    """,
                    (reservation_id,),
                ).fetchone()
                if not row:
                    raise KeyError(f"Unknown reservation_id: {reservation_id!r}")
                if row[7] != "reserved":
                    raise ValueError(f"Reservation '{reservation_id}' is already '{row[7]}'.")
                self._conn.execute(
                    """
                    INSERT INTO spend_ledger (
                        entry_id, timestamp, day_key, month_key, task_id, category,
                        provider, model_or_resource, estimated_cost_usd, actual_cost_usd,
                        cost_source, tokens_in, tokens_out
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry_id,
                        now,
                        row[0],
                        row[1],
                        row[2],
                        row[3],
                        row[4],
                        row[5],
                        float(row[6]),
                        eff_actual,
                        cost_source,
                        int(tokens_in),
                        int(tokens_out),
                    ),
                )
                self._conn.execute(
                    "UPDATE spend_reservations SET status = 'settled' WHERE reservation_id = ?",
                    (reservation_id,),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return entry_id

    def release_reservation(
        self,
        reservation_id: str,
        *,
        partial_cost_usd: float = 0.0,
        reason: str = "cancelled",
    ) -> None:
        """Release a reservation on failure/cancellation, optionally recording partial spend."""
        partial = _require_finite_non_negative(partial_cost_usd, field_name="partial_cost_usd")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    """
                    SELECT day_key, month_key, task_id, category, provider, model_or_resource, reserved_cost_usd, status
                    FROM spend_reservations WHERE reservation_id = ?
                    """,
                    (reservation_id,),
                ).fetchone()
                if not row or row[7] != "reserved":
                    self._conn.rollback()
                    return
                if partial > 0.0:
                    self._conn.execute(
                        """
                        INSERT INTO spend_ledger (
                            entry_id, timestamp, day_key, month_key, task_id, category,
                            provider, model_or_resource, estimated_cost_usd, actual_cost_usd,
                            cost_source, tokens_in, tokens_out
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'estimated', 0, 0)
                        """,
                        (
                            f"cost-{uuid.uuid4().hex[:10]}",
                            now,
                            row[0],
                            row[1],
                            row[2],
                            row[3],
                            row[4],
                            f"{row[5]} ({reason})",
                            float(row[6]),
                            partial,
                        ),
                    )
                self._conn.execute(
                    "UPDATE spend_reservations SET status = 'released' WHERE reservation_id = ?",
                    (reservation_id,),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def record_spend(
        self,
        *,
        task_id: str,
        category: str,
        provider: str,
        model_or_resource: str,
        estimated_cost_usd: float,
        actual_cost_usd: float | None = None,
        cost_source: str = "estimated",
        tokens_in: int = 0,
        tokens_out: int = 0,
    ) -> str:
        if category not in {"model", "compute"}:
            raise ValueError(f"Invalid spend category: {category!r}")
        if cost_source not in {"actual", "estimated", "unavailable"}:
            raise ValueError(f"Invalid cost_source: {cost_source!r}")
        est = _require_finite_non_negative(estimated_cost_usd, field_name="estimated_cost_usd")
        eff_actual = (
            _require_finite_non_negative(actual_cost_usd, field_name="actual_cost_usd")
            if (actual_cost_usd is not None and cost_source != "unavailable")
            else None
        )
        now = datetime.now(timezone.utc)
        entry_id = f"cost-{uuid.uuid4().hex[:10]}"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO spend_ledger (
                    entry_id, timestamp, day_key, month_key, task_id, category,
                    provider, model_or_resource, estimated_cost_usd, actual_cost_usd,
                    cost_source, tokens_in, tokens_out
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry_id,
                    now.isoformat(timespec="seconds"),
                    now.strftime("%Y-%m-%d"),
                    now.strftime("%Y-%m"),
                    task_id,
                    category,
                    provider.strip().lower(),
                    model_or_resource,
                    est,
                    eff_actual,
                    cost_source,
                    int(tokens_in),
                    int(tokens_out),
                ),
            )
            self._conn.commit()
        return entry_id

    def get_summary(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        day_key = now.strftime("%Y-%m-%d")
        month_key = now.strftime("%Y-%m")
        with self._lock:
            daily, monthly, _, daily_res, _, _, active_res = self._period_totals_unlocked(day_key, month_key)
            by_provider = self._conn.execute(
                """
                SELECT provider, category,
                       COALESCE(SUM(estimated_cost_usd), 0.0),
                       COALESCE(SUM(actual_cost_usd), 0.0),
                       COUNT(*)
                FROM spend_ledger
                WHERE month_key = ?
                GROUP BY provider, category
                """,
                (month_key,),
            ).fetchall()
        return {
            "day_key": day_key,
            "month_key": month_key,
            "daily_spend_usd": round(daily, 6),
            "monthly_spend_usd": round(monthly, 6),
            "reserved_daily_usd": round(daily_res, 6),
            "active_reservations": active_res,
            "remaining_daily_usd": round(max(0.0, self._limits.daily_limit_usd - daily), 6),
            "remaining_monthly_usd": round(max(0.0, self._limits.monthly_limit_usd - monthly), 6),
            "limits": self._limits.to_dict(),
            "breakdown": [
                {
                    "provider": r[0],
                    "category": r[1],
                    "estimated_usd": round(float(r[2]), 6),
                    "actual_usd": round(float(r[3]), 6),
                    "count": int(r[4]),
                }
                for r in by_provider
            ],
        }

"""OpenTelemetry-compatible TelemetryCollector with secret redaction & cost/token tracking."""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import asdict, dataclass
from typing import Any

from observability import AgentMetricsStore, StructuredLogger
from task_log import redact_secrets


@dataclass(frozen=True)
class TelemetrySpan:
    trace_id: str
    span_id: str
    task_id: str
    agent_id: str
    model: str
    provider: str
    duration_ms: float
    tokens_total: int
    estimated_cost_usd: float
    actual_cost_usd: float | None
    status: str
    error_type: str | None = None
    parent_span_id: str | None = None
    cpu_percent: float | None = None
    ram_used_percent: float | None = None
    gpu_vram_used_mb: float | None = None


class TelemetryCollector:
    """Records OTel-style spans and bridges to StructuredLogger & AgentMetricsStore."""

    def __init__(
        self,
        *,
        event_logger: StructuredLogger | None = None,
        metrics_store: AgentMetricsStore | None = None,
    ) -> None:
        self.event_logger = event_logger
        self.metrics_store = metrics_store
        self._lock = threading.RLock()
        self._spans: list[TelemetrySpan] = []
        self._total_span_count: int = 0
        self._total_tokens_cumulative: int = 0
        self._total_cost_cumulative: float = 0.0

    def record_span(
        self,
        *,
        task_id: str,
        agent_id: str,
        model: str,
        provider: str,
        duration_ms: float,
        tokens_total: int = 0,
        estimated_cost_usd: float = 0.0,
        actual_cost_usd: float | None = None,
        status: str = "succeeded",
        error_type: str | None = None,
        trace_id: str | None = None,
        parent_span_id: str | None = None,
        cpu_percent: float | None = None,
        ram_used_percent: float | None = None,
        gpu_vram_used_mb: float | None = None,
    ) -> TelemetrySpan:
        span = TelemetrySpan(
            trace_id=trace_id or uuid.uuid4().hex,
            span_id=uuid.uuid4().hex[:16],
            task_id=redact_secrets(task_id),
            agent_id=redact_secrets(agent_id),
            model=redact_secrets(model),
            provider=redact_secrets(provider),
            duration_ms=round(max(0.0, float(duration_ms)), 2),
            tokens_total=int(tokens_total),
            estimated_cost_usd=round(max(0.0, float(estimated_cost_usd)), 6),
            actual_cost_usd=round(float(actual_cost_usd), 6) if actual_cost_usd is not None else None,
            status=status,
            error_type=redact_secrets(error_type) if error_type else None,
            parent_span_id=parent_span_id,
            cpu_percent=cpu_percent,
            ram_used_percent=ram_used_percent,
            gpu_vram_used_mb=gpu_vram_used_mb,
        )
        with self._lock:
            self._spans.append(span)
            self._total_span_count += 1
            self._total_tokens_cumulative += span.tokens_total
            self._total_cost_cumulative += span.estimated_cost_usd
            if len(self._spans) > 500:
                self._spans = self._spans[-500:]
        if self.event_logger:
            self.event_logger.log_event(
                task_id=span.task_id,
                agent_name=span.agent_id,
                model_name=span.model,
                execution_time=span.duration_ms / 1000.0,
                status=span.status,
                error_type=span.error_type,
                tokens_used=span.tokens_total,
                detail=f"provider={span.provider} cost=${span.estimated_cost_usd:.6f}",
            )
        if self.metrics_store:
            self.metrics_store.record_agent_run(
                task_id=span.task_id,
                agent_name=span.agent_id,
                model_name=span.model,
                execution_time=span.duration_ms / 1000.0,
                status=span.status,
                error_type=span.error_type,
                total_tokens=span.tokens_total,
            )
        return span

    def summary(self, limit: int = 25) -> dict[str, Any]:
        with self._lock:
            recent = self._spans[-max(1, int(limit)) :]
            return {
                "span_count": self._total_span_count,
                "buffered_spans": len(self._spans),
                "total_tokens": self._total_tokens_cumulative,
                "total_estimated_cost_usd": round(self._total_cost_cumulative, 6),
                "recent_spans": [asdict(s) for s in reversed(recent)],
            }

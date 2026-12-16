"""Hardware-aware ResourceRoutingPolicy built on ReadOnlyPCHealthMonitor."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

from pc_health_readonly import PCHealthSnapshot


@dataclass(frozen=True)
class TaskResourceRequirement:
    vram_mb: float = 0.0
    ram_mb: float = 512.0
    cpu_cores: int = 1
    estimated_duration_sec: float = 30.0
    workload_type: str = "inference"  # inference | training | batch | build

    def __post_init__(self) -> None:
        for name, val in (
            ("vram_mb", self.vram_mb),
            ("ram_mb", self.ram_mb),
            ("estimated_duration_sec", self.estimated_duration_sec),
        ):
            if isinstance(val, bool) or not math.isfinite(float(val)) or float(val) < 0.0:
                raise ValueError(f"{name} must be finite and >= 0 (got {val!r}).")
        if isinstance(self.cpu_cores, bool) or int(self.cpu_cores) < 1:
            raise ValueError("cpu_cores must be >= 1.")


@dataclass(frozen=True)
class ResourceRoutingDecision:
    target: str  # "LOCAL" | "CLOUD_RECOMMENDED" | "LOCAL_CONSTRAINED" | "METRICS_UNAVAILABLE"
    local_fit: bool
    reason: str
    missing_metrics: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ResourceRoutingPolicy:
    """Evaluates whether a task fits local hardware without fabricating missing metrics."""

    def evaluate(
        self,
        snapshot: PCHealthSnapshot,
        requirement: TaskResourceRequirement,
        *,
        allow_cloud: bool = False,
    ) -> ResourceRoutingDecision:
        missing: list[str] = []
        if snapshot.ram_available_mb is None:
            missing.append("ram_available_mb")
        if requirement.vram_mb > 0 and (snapshot.gpu_vram_total_mb is None or snapshot.gpu_vram_used_mb is None):
            missing.append("gpu_vram")

        if missing:
            return ResourceRoutingDecision(
                target="METRICS_UNAVAILABLE",
                local_fit=False,
                reason=f"Required hardware metrics unavailable ({', '.join(missing)}); refusing to fabricate.",
                missing_metrics=tuple(missing),
            )

        if snapshot.cpu_percent is not None and snapshot.cpu_percent >= 95.0:
            target = "CLOUD_RECOMMENDED" if allow_cloud else "LOCAL_CONSTRAINED"
            return ResourceRoutingDecision(
                target=target,
                local_fit=False,
                reason=f"CPU saturated ({snapshot.cpu_percent:.1f}% >= 95.0%).",
            )

        cpu_cores = getattr(snapshot, "cpu_cores", None)
        if cpu_cores is not None and int(cpu_cores) < requirement.cpu_cores:
            target = "CLOUD_RECOMMENDED" if allow_cloud else "LOCAL_CONSTRAINED"
            return ResourceRoutingDecision(
                target=target,
                local_fit=False,
                reason=f"Insufficient CPU cores ({cpu_cores} < {requirement.cpu_cores}).",
            )

        gpu_util = getattr(snapshot, "gpu_utilization_percent", None)
        if requirement.vram_mb > 0 and gpu_util is not None and float(gpu_util) >= 98.0:
            target = "CLOUD_RECOMMENDED" if allow_cloud else "LOCAL_CONSTRAINED"
            return ResourceRoutingDecision(
                target=target,
                local_fit=False,
                reason=f"GPU compute saturated ({gpu_util:.1f}% >= 98.0%).",
            )

        assert snapshot.ram_available_mb is not None
        if snapshot.ram_available_mb < requirement.ram_mb:
            target = "CLOUD_RECOMMENDED" if allow_cloud else "LOCAL_CONSTRAINED"
            return ResourceRoutingDecision(
                target=target,
                local_fit=False,
                reason=f"Insufficient free RAM ({snapshot.ram_available_mb:.0f} MiB < {requirement.ram_mb:.0f} MiB).",
            )

        if requirement.vram_mb > 0:
            assert snapshot.gpu_vram_total_mb is not None and snapshot.gpu_vram_used_mb is not None
            free_vram = max(0.0, snapshot.gpu_vram_total_mb - snapshot.gpu_vram_used_mb)
            if free_vram < requirement.vram_mb:
                target = "CLOUD_RECOMMENDED" if allow_cloud else "LOCAL_CONSTRAINED"
                return ResourceRoutingDecision(
                    target=target,
                    local_fit=False,
                    reason=f"Insufficient free VRAM ({free_vram:.0f} MiB < {requirement.vram_mb:.0f} MiB).",
                )

        return ResourceRoutingDecision(
            target="LOCAL",
            local_fit=True,
            reason="Local hardware resources satisfy task requirements.",
        )

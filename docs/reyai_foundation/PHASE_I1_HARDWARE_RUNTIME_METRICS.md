# PHASE I.1 — HARDWARE & RUNTIME METRICS REPORT

- **Date:** 2026-12-07
- **Collector:** `ReadOnlyPCHealthMonitor` (`pc_health_readonly.py`, Risk Tier `R0`)

## 1. Observed Hardware Snapshots

| Metric | Pre-Test Snapshot | Post-Security-Smoke Snapshot |
|---|---|---|
| **CPU Usage** | `%8.9` | `%25.9` |
| **System RAM Used** | `%36.7` | `%37.3` |
| **System RAM Available** | `20298.56 MiB` (`20299 MiB`) | `20099.24 MiB` (`20099 MiB`) |
| **GPU** | `NVIDIA GeForce RTX 4060 Laptop GPU` | `NVIDIA GeForce RTX 4060 Laptop GPU` |
| **GPU VRAM Used / Total** | `1666.0 / 8188.0 MiB` | `1807.0 / 8188.0 MiB` |
| **Disk Free** | `%11.7 (54.5 GB)` | `%11.7 (54.5 GB)` |
| **LM Studio Process** | `kapalı` | `kapalı` |
| **Loaded Model Status** | `veri yok` | `veri yok` |

## 2. Live Model Runtime Metrics

| Metric | Observed Value |
|---|---|
| Model Response Latency | `N/A (BLOCKED — LM Studio offline)` |
| Timeout Count | `N/A (BLOCKED — LM Studio offline)` |
| Model Errors | `URLError: timed out` on `127.0.0.1:1234` pre-flight check |
| Per-Agent Live Duration | `N/A (BLOCKED — LM Studio offline)` |
| OOM / Resource Exhaustion | None observed during non-live suite |
| Offline Queue Behavior | Verified in `test_g2_offline_three_agent_chat_and_reconnect` (4 tasks queued as `WAITING`) |

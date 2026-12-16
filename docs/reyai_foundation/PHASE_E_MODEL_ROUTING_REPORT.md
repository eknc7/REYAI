# REYAI PHASE E — MODEL ROUTING & ADAPTIVE SCHEDULER REPORT

- **Central Gateway:** All FATİH, SMYRAL, and PHALYON model calls route strictly through `ModelGateway.generate()` (`privacy_policy`, `budget_manager`, `emergency_stop`, `telemetry` enforced).
- **Model Sharing:** Agents share the resident local model (`qwen/qwen3.5-4b`) cleanly via `AdaptiveAgentScheduler` slot management when VRAM cannot hold multiple models simultaneously, while keeping system instructions, memory contexts, and permission profiles strictly separated.
- **Hardware-Aware Scaling:** `AdaptiveAgentScheduler` dynamically evaluates free RAM, GPU VRAM, CPU load, and OS safety reserves (`2048 MiB` RAM / `768 MiB` VRAM) across `AUTO`, `LOW_RESOURCE`, `BALANCED`, and `HIGH_PERFORMANCE` profiles.
- **Modes:** `LOCAL` blocks all cloud egress/fallback; `HYBRID` and `CLOUD_PRIORITY` enforce data-class, consent, and budget limits.

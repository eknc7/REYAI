# REYAI — MODEL PROVIDER MATRIX & GATEWAY

## 1. Model Gateway Architecture
`ModelGateway` sits between Agent Orchestration and all LLM providers:
1. Evaluate task type, required capabilities (tools, vision, reasoning), and `LOCAL` / `HYBRID` / `CLOUD_PRIORITY` mode.
2. Check `data_governance.py` sensitivity level (block `Sensitive`/`Secret` from cloud without explicit approval).
3. Check local hardware (`pc_health_readonly.py`) and provider budget limits.
4. Route to best adapter, normalize streaming/tool-call responses, log token/cost telemetry, and handle fallback without violating privacy boundaries.

## 2. Provider Comparison
| Provider | Protocol / SDK | Strengths | Limitations / Notes |
|---|---|---|---|
| **LM Studio / Ollama (Local)** | OpenAI-compatible `127.0.0.1:1234` | Zero cost, full privacy, offline | Limited by local VRAM/RAM |
| **OpenAI (Responses API)** | `client.responses.create` (SSE) | Unified text + tool-call lifecycle events | Requires API key & billing (not ChatGPT Plus) |
| **Anthropic Claude** | Messages API + Tool Use | Strong coding & long-context reasoning | Requires API key & billing (not Claude Pro) |
| **Google Gemini** | Gemini API (`google-genai`) | Multimodal, large context, fast tiers | Requires API key & billing |

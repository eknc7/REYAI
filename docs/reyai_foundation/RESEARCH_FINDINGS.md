# RESEARCH FINDINGS
- **OpenAI Responses API:** Event-driven SSE (`response.output_item.added`, `response.function_call_arguments.delta`, `response.completed`) replaces unstructured Chat Completions deltas.
- **OWASP LLM & Agentic AI (ASI01–ASI10):** Requires least-privilege tools, HITL for irreversible actions, untrusted memory boundaries, and authenticated inter-agent handoffs.
- **Serverless GPU:** Modal (Python-first, ~1s cold start, per-second billing) and RunPod (container-first, FlashBoot <200ms, consumer+enterprise GPUs) fit bursty workloads; Lambda Labs fits continuous dedicated clusters.
- **MCP (`mcp` Python SDK):** Standardizes Resources, Tools, and Prompts over STDIO/Streamable HTTP.

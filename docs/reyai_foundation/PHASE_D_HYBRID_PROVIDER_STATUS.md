# REYAI PHASE D — HYBRID PROVIDER & COMPUTE STATUS

**Strict Architectural Separation:** Local LLMs, Cloud LLM APIs, and Cloud GPU/CPU Compute (`CloudComputeManager`) are strictly separated in `model_gateway.py`, `cloud_compute.py`, `reyai_ui_server.py`, and `ui/app.js`.

---

## 1. Local LLM Providers

| Provider | Category | Status | Evidence |
|---|---|---|---|
| `LMStudioAdapter` (`qwen/qwen3.5-4b`, `qwen2.5-coder-7b-instruct`) | `local_llm` | **`LOCAL_INTEGRATION_VERIFIED`** (Live Host Verified during Phase D) | Real `/v1/models`, non-streaming chat (`"REYAI_LIVE_OK"`, 301 tok), SSE streaming (`409` chunks), and Neon->Hydrogen E2E task (`581` tok, `SUCCEEDED`) verified on `127.0.0.1:1234`. |

---

## 2. Cloud LLM APIs (`ModelGateway`)

| Provider | Category | Status | Evidence |
|---|---|---|---|
| `OpenAIResponsesAdapter` | `cloud_llm` | **`IMPLEMENTED` / `MOCK_VERIFIED` / `NOT_CONFIGURED`** | Responses API SSE + REST `output[].content[].text` + tool calling + budget reservation + secret/PII sanitization verified via mock transport. No live API key. |
| `AnthropicAdapter` | `cloud_llm` | **`IMPLEMENTED` / `MOCK_VERIFIED` / `NOT_CONFIGURED`** | Messages API + SSE streaming + `tool_use` verified via mock transport. No live API key. |
| `GeminiAdapter` | `cloud_llm` | **`IMPLEMENTED` / `MOCK_VERIFIED` / `NOT_CONFIGURED`** | `generateContent` / `streamGenerateContent` + `functionDeclarations` verified via mock transport. No live API key. |

---

## 3. Cloud GPU / CPU Compute (`CloudComputeManager`)

| Provider | Category | Status | Evidence |
|---|---|---|---|
| `ModalComputeAdapter` | `cloud_compute` | **`IMPLEMENTED` / `MOCK_VERIFIED` / `NOT_CONFIGURED`** | `ResourceRoutingPolicy`, command secret scan, atomic budget reservation, `finally` shutdown, orphan reconciliation verified via mock executor. |
| `RunPodComputeAdapter` | `cloud_compute` | **`IMPLEMENTED` / `MOCK_VERIFIED` / `NOT_CONFIGURED`** | Same lifecycle & budget enforcement verified via mock executor. |
| `LambdaComputeAdapter` | `cloud_compute` | **`IMPLEMENTED` / `MOCK_VERIFIED` / `NOT_CONFIGURED`** | Same lifecycle & budget enforcement verified via mock executor. |

---

## 4. Provider Controls & Privacy Guarantees
- Users can enable/disable providers, set `preferred_model`, restrict `allowed_task_types` / `allowed_data_classes` (`POST /api/v1/settings/providers/config`), and store/delete keys in Windows DPAPI `SecretVault` (`POST /api/v1/settings/providers/key`) without secrets ever touching logs or plaintext files.
- A failure in one provider NEVER triggers an unauthorized fallback that bypasses `PrivacyPolicyEngine` or `BudgetManager`.

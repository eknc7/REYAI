# PHASE I.1 — LIVE LM STUDIO VERIFICATION REPORT

- **Date:** 2026-12-07
- **Target Endpoint:** `http://127.0.0.1:1234/v1/models` & `http://127.0.0.1:1234/v1/chat/completions`
- **Target Model Checked:** `qwen/qwen3.5-4b` (and any loaded local chat model)
- **Overall Status:** **`BLOCKED`** (`LM Studio service offline on 127.0.0.1:1234`)

## 1. Pre-Flight Read-Only Checks

| Check | Command / Method | Observed Result |
|---|---|---|
| `LMStudioClient.check_health(timeout=2.0)` | `LMStudioClient.from_config('config.json').check_health(timeout=2.0)` | `False` |
| `LMStudioClient.list_models(timeout=3.0)` | Queried only when healthy | `[]` (no models available) |
| TCP `127.0.0.1:1234` probe | `socket.connect_ex(('127.0.0.1', 1234))` | `rc=10035` / timeout |
| HTTP `GET /v1/models` | `urllib.request.urlopen('http://127.0.0.1:1234/v1/models', timeout=2.0)` | `URLError: timed out` |
| Listening port & process check | `Get-NetTCPConnection -LocalPort 1234` & `Get-Process` (`lm\|studio\|llama\|lms`) | No listener on port 1234; no LM Studio process running |
| `qwen/qwen3.5-4b` availability | `/v1/models` check | Unavailable (server offline) |

## 2. Live Test 1 — `tests/test_phase_d_live_lmstudio.py`

- **Test Name:** `tests/test_phase_d_live_lmstudio.py::test_live_lmstudio_chat_streaming_and_e2e_task_execution`
- **Model Used:** None (`LM Studio offline`)
- **Live Connection Status:** `OFFLINE` (`NOT_AVAILABLE` on `127.0.0.1:1234`)
- **Command:** `..\.venv\Scripts\python.exe -m pytest -v tests/test_phase_d_live_lmstudio.py tests/test_phase_e_live_lmstudio_three_agents.py`
- **Result:** `SKIPPED` (`Skipped: LM Studio local server is NOT_AVAILABLE on 127.0.0.1:1234.`) — combined run `2 skipped in 5.48s`
- **Real Tool Calls:** `0`
- **Pass / Fail / Skip:** `0 passed, 0 failed, 1 skipped` (for Phase D live test)
- **Honest Verification Status:** **`BLOCKED`** (not counted as passed; no mock substituted)

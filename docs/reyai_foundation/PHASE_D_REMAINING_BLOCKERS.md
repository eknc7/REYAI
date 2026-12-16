# REYAI PHASE D — REMAINING BLOCKERS & USER APPROVAL BOUNDARIES

## 1. Items Blocked on Explicit User Authority (`BLOCKED_USER_APPROVAL`)
1. **Cloud LLM API Keys:** No live OpenAI, Anthropic, or Gemini API keys are configured in `SecretVault`. Live cloud verification (`LIVE_PROVIDER_VERIFIED`) requires the user to enter keys via the secure Vault settings UI (`POST /api/v1/settings/providers/key`).
2. **Paid Cloud GPU Provisioning:** Modal, RunPod, and Lambda GPU instances (`CloudComputeManager`) cannot be provisioned without user credentials and explicit paid compute approval.
3. **Budget Hard-Limit Increases:** Raising `daily_limit_usd` / `monthly_limit_usd` / `provider_limits_usd` requires explicit `confirm_user=True`.
4. **Final Brand V2 Logo Selection:** `finalist_1`, `finalist_2`, and `finalist_3` are exposed neutrally in Settings for user selection.
5. **Live Mobile Remote Control:** `POST /api/v1/mobile/bridge/command` remains fail-closed (`403 MOBILE_REMOTE_DISABLED`).
6. **Unrestricted Computer Use:** `ComputerUseController` remains `dry_run=True` by default; disabling requires `confirm_user=True` + granular app/window allowlists.

---

## 2. Environment / Hardware Limitations
1. **macOS Hardware (`NOT_TESTED_ON_MACOS`):** `MacOSPlatformAdapter` (Keychain, Apple Silicon/Metal, App Sandbox entitlements, codesign/notarization) is implemented and contract-tested on Windows with mocked runners, but requires physical macOS hardware for live verification.
2. **Legacy Phase 7–10 `@pytest.mark.live` Tests:** Four legacy live tests (`test_phase7`, `test_phase8`, `test_phase9`, `test_phase10`) expect `qwen2.5-coder-7b-instruct` with strict raw-JSON output; when only `qwen/qwen3.5-4b` is loaded, they fail on JSON formatting. Loading `qwen2.5-coder-7b-instruct` (4.68 GB) or updating those legacy prompts is a separate decision.

---

## 3. Recommended Next Phase (Phase E)
1. Configure user-approved cloud API keys in `SecretVault` to run `LIVE_PROVIDER_VERIFIED` smoke tests for OpenAI, Anthropic, and Gemini.
2. Execute the macOS pytest & `.app`/`.dmg` packaging pipeline on physical Apple Silicon hardware (`CROSS_PLATFORM_WINDOWS_MACOS.md`).
3. Optionally test `qwen2.5-coder-7b-instruct` live in LM Studio for coding-heavy workloads (`7B` fits RTX 4060 8 GB VRAM when `4B` is unloaded).

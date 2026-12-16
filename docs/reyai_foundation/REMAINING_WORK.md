# REMAINING WORK (BLOCKED / EXTERNAL / FUTURE)
1. **BLOCKED_USER_APPROVAL — API Keys & Live Cloud Verification:** User must configure real OpenAI / Anthropic / Gemini / Modal / RunPod / Lambda keys via `bulut & Maliyet` UI (DPAPI `SecretVault`) to move adapters from `NOT_CONFIGURED` to `LIVE_VERIFIED`.
2. **BLOCKED_USER_APPROVAL — Brand V2 Finalist Selection:** User must choose among `finalist_1`, `finalist_2`, `finalist_3` in `reyai_design_studio/`.
3. **BLOCKED_USER_APPROVAL — Mobile Remote Control:** Remains fail-closed (`403 MOBILE_REMOTE_DISABLED`) until user explicitly enables it.
4. **BLOCKED_USER_APPROVAL — Budget Limit Increases & Paid Compute:** Raising daily/monthly hard-limits or launching paid cloud GPU jobs requires explicit user approval.
5. **NOT_TESTED_ON_MACOS:** `MacOSPlatformAdapter` requires real macOS hardware for Keychain & `sandbox-exec` verification.
6. **NOT_AVAILABLE (Host Service Off):** Live LM Studio inference requires running `lms server start` (`127.0.0.1:1234` was `OFF` during Phase C).

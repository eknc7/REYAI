# REYAI PHASE E — REMAINING BLOCKERS

1. **Cloud LLM API Keys (`BLOCKED_USER_APPROVAL`):** OpenAI, Anthropic, and Gemini remain `MOCK_VERIFIED` / `NOT_CONFIGURED` until the user enters API keys via DPAPI/Keychain SecretVault.
2. **Cloud GPU Compute (`BLOCKED_USER_APPROVAL`):** Modal, RunPod, and Lambda remain `MOCK_VERIFIED` / `NOT_CONFIGURED` until user credentials and paid compute approval are provided.
3. **ModelFoundry Live Training & Downloads (`BLOCKED_USER_APPROVAL`):** `model_foundry.py` contracts, dataset privacy gates, hardware checks, and versioning/rollback are implemented and tested; live fine-tuning, dataset downloads, and package installs are intentionally blocked until a future dedicated phase.
4. **macOS Hardware (`NOT_TESTED_ON_MACOS`):** `MacOSPlatformAdapter` is contract-tested on Windows; live execution on Apple Silicon hardware is pending.
5. **Live Mobile Remote Control & Unrestricted Computer Use (`BLOCKED_USER_APPROVAL`):** `403 MOBILE_REMOTE_DISABLED` and `ComputerUseController(dry_run=True)` remain fail-closed.
6. **Brand V2 Final Logo (`BLOCKED_USER_APPROVAL`):** `finalist_1`/`2`/`3` remain selectable previews for user decision.

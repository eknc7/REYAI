# REYAI CROSS-PLATFORM ARCHITECTURE (WINDOWS + macOS)

**Goal:** Single REYAI codebase (`M:\LocalAI\agent_system`), two OS-specific platform adapters (`WindowsPlatformAdapter` & `MacOSPlatformAdapter`), unified UX and security boundaries.

---

## 1. Shared Core (OS-Independent)
All core orchestration, AI routing, security, memory, and UI layers remain 100% shared without platform-specific branching:
- `agent_registry.py` (Neon / Hydrogen / Reviewer orchestration, HMAC caller tokens)
- `model_gateway.py` & `model_router.py` (central routing, providers, telemetry)
- `privacy_policy.py` & `data_governance.py` (3 modes, 5 data classes, PII/secret redaction)
- `budget_manager.py` & `cloud_compute.py` (atomic reservations, Modal/RunPod/Lambda)
- `durable_task_engine.py` (SQLite state machine, checkpoints, crash recovery)
- `layered_memory.py`, `skill_manager.py`, `learning_system.py`
- `mcp_and_computer_use.py`, `mobile_control.py`
- `reyai_ui_server.py` & `ui/` (desktop & mobile web UI)

---

## 2. OS-Specific Boundary (`platform_adapter.py`)

Both `WindowsPlatformAdapter` and `MacOSPlatformAdapter` implement the exact same `PlatformAdapter` contract:
- `capabilities() -> PlatformCapabilities`
- `detect_environment() -> dict`
- `detect_hardware() -> dict`
- `check_isolation_support() -> dict`
- `validate_path_for_os(path) -> Path`
- `create_secret_vault(state_dir) -> SecretVault`
- `local_model_runtime_info() -> dict`
- `send_notification(title, message, *, dry_run=True) -> dict`
- `packaging_spec() -> dict`

| Capability | Windows (`LOCAL_VERIFIED`) | macOS (`CONTRACT_MOCK_VERIFIED` / `NOT_TESTED_ON_MACOS`) |
|---|---|---|
| **SecretVault** | Windows DPAPI (`CryptProtectData` / `CryptUnprotectData`) | macOS Keychain (`/usr/bin/security` generic password + non-secret key index) |
| **Sandboxing** | Windows AppContainer + Win32 Job Objects | macOS App Sandbox + Hardened Runtime (`packaging/macos_entitlements.plist`) + `sandbox-exec` |
| **Hardware & GPU** | `psutil` + `nvidia-smi` (RTX 4060 CUDA VRAM verified) | `sysctl` + `system_profiler SPDisplaysDataType` (Apple Silicon M1–M4 Metal / 75% unified memory) |
| **Local AI Runtime** | LM Studio (`~/.lmstudio/bin/lms.exe`, CUDA/Vulkan) | LM Studio (`/Applications/LM Studio.app`, `~/.lmstudio/bin/lms`, Metal/MLX) |
| **Notifications** | `windows_toast_contract` (`dry_run=True` default) | `osascript` / `UNUserNotificationCenter` (`dry_run=True` default) |
| **Packaging & Signing** | MSIX / PyInstaller OneDir + Authenticode SignTool | Universal2 `.app` + `.dmg`, `codesign --deep --options runtime`, `xcrun notarytool` |

---

## 3. Honest macOS Verification Status
- All macOS Keychain, Apple Silicon/Metal `sysctl` + `system_profiler`, App Sandbox entitlements (`packaging/macos_entitlements.plist`), and signing/notarization contracts were verified on Windows via injected mock command runners (`tests/test_phase_d_cross_platform_adapters.py`).
- Live execution on physical macOS / Apple Silicon hardware remains **`NOT_TESTED_ON_MACOS`** until run on a Mac host.

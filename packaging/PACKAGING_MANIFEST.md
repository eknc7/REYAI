# REYAI Cross-Platform Packaging & Test Pipelines (Windows + macOS)

## 1. Shared Core (OS-Independent)
- `agent_registry.py`, `model_gateway.py`, `model_router.py`, `privacy_policy.py`, `budget_manager.py`, `cloud_compute.py`, `durable_task_engine.py`, `layered_memory.py`, `skill_manager.py`, `learning_system.py`, `mcp_and_computer_use.py`, `reyai_ui_server.py`, `ui/`.

## 2. Windows Pipeline (LOCAL_VERIFIED on Windows 11 AMD64)
- **Adapter:** `WindowsPlatformAdapter` (`platform_adapter.py`)
- **Secret Store:** Windows DPAPI (`CryptProtectData` / `CryptUnprotectData`)
- **Sandbox:** Windows AppContainer (`windows_appcontainer.py`) + Win32 Job Objects (`windows_job.py`)
- **GPU / Local AI:** `nvidia-smi` CUDA VRAM detection + LM Studio (`~/.lmstudio/bin/lms.exe`)
- **Packaging:** MSIX / PyInstaller OneDir + Authenticode SignTool
- **Test Command:** `m:\LocalAI\.venv\Scripts\python.exe -m pytest -q`

## 3. macOS Pipeline (CONTRACT_MOCK_VERIFIED on Windows — `NOT_TESTED_ON_MACOS` live)
- **Adapter:** `MacOSPlatformAdapter` (`platform_adapter.py`)
- **Secret Store:** macOS Keychain (`/usr/bin/security` generic password + key-name index)
- **Sandbox & Entitlements:** App Sandbox + Hardened Runtime (`packaging/macos_entitlements.plist`)
- **GPU / Local AI:** Apple Silicon (`arm64`) Metal / Unified Memory (`sysctl` + `system_profiler SPDisplaysDataType`) + LM Studio / MLX
- **Packaging & Signing:** Universal2 `.app` + `.dmg`, `codesign --deep --options runtime`, `xcrun notarytool submit --wait`, `xcrun stapler staple`
- **Test Command (on Mac):** `.venv/bin/python -m pytest -q`

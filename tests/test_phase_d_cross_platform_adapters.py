from __future__ import annotations

import json
from pathlib import Path

import pytest

from platform_adapter import (
    MacOSPlatformAdapter,
    PlatformUnsupportedError,
    SecretVault,
    WindowsPlatformAdapter,
    get_platform_adapter,
)


def test_windows_and_macos_adapter_contract_parity(tmp_path: Path) -> None:
    win = get_platform_adapter("windows")
    mac = get_platform_adapter("macos")
    assert isinstance(win, WindowsPlatformAdapter)
    assert isinstance(mac, MacOSPlatformAdapter)

    # Both implement the unified PlatformAdapter contract
    for adapter in (win, mac):
        _ = adapter.platform_name
        _ = adapter.capabilities()
        _ = adapter.detect_environment()
        _ = adapter.detect_hardware()
        _ = adapter.local_model_runtime_info()
        notif = adapter.send_notification("REYAI", "Test bildirimi", dry_run=True)
        assert notif["dry_run"] is True
        assert notif["delivered"] is False
        pkg = adapter.packaging_spec()
        assert "bundle_format" in pkg and "signing" in pkg

    # Honest NOT_TESTED status for macOS on Windows host
    mac_env = mac.detect_environment()
    assert mac_env["status"] == "NOT_TESTED_ON_MACOS"
    assert mac_env["live_verified"] is False
    mac_hw = mac.detect_hardware()
    assert mac_hw["status"] == "NOT_TESTED_ON_MACOS"
    assert mac.capabilities().test_status == "NOT_TESTED"
    assert win.capabilities().test_status == "LOCAL_VERIFIED"


def test_macos_keychain_apple_silicon_metal_and_sandbox_contract(tmp_path: Path) -> None:
    keychain_store: dict[tuple[str, str], str] = {}

    def fake_mac_runner(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[0] == "/usr/bin/security":
            action = cmd[1]
            svc = cmd[cmd.index("-s") + 1]
            acct = cmd[cmd.index("-a") + 1]
            if action == "add-generic-password":
                val = cmd[cmd.index("-w") + 1]
                keychain_store[(svc, acct)] = val
                return 0, "", ""
            if action == "find-generic-password":
                if (svc, acct) not in keychain_store:
                    return 44, "", "could not be found"
                return 0, keychain_store[(svc, acct)] + "\n", ""
            if action == "delete-generic-password":
                keychain_store.pop((svc, acct), None)
                return 0, "", ""
        if cmd == ["sw_vers", "-productVersion"]:
            return 0, "15.2\n", ""
        if cmd == ["uname", "-m"]:
            return 0, "arm64\n", ""
        if cmd == ["sysctl", "-n", "machdep.cpu.brand_string"]:
            return 0, "Apple M4 Pro\n", ""
        if cmd == ["sysctl", "-n", "hw.ncpu"]:
            return 0, "14\n", ""
        if cmd == ["sysctl", "-n", "hw.memsize"]:
            return 0, str(24 * 1024 * 1024 * 1024) + "\n", ""
        if cmd == ["sysctl", "-n", "hw.optional.arm64"]:
            return 0, "1\n", ""
        if cmd == ["system_profiler", "SPDisplaysDataType", "-json"]:
            return (
                0,
                json.dumps(
                    {
                        "SPDisplaysDataType": [
                            {
                                "sppci_model": "Apple M4 Pro GPU",
                                "spdisplays_mtlgpufamilysupport": "spdisplays_metal3",
                            }
                        ]
                    }
                ),
                "",
            )
        if cmd[:1] == ["which"]:
            return 0, f"/usr/bin/{cmd[1]}\n", ""
        return 1, "", "unsupported"

    mac = MacOSPlatformAdapter(cmd_runner=fake_mac_runner)
    env = mac.detect_environment()
    assert env["system"] == "Darwin"
    assert env["machine"] == "arm64"

    hw = mac.detect_hardware()
    assert hw["apple_silicon"] is True
    assert hw["cpu_model"] == "Apple M4 Pro"
    assert hw["cpu_cores"] == 14
    assert hw["gpu_name"] == "Apple M4 Pro GPU"
    assert hw["metal_supported"] is True
    assert hw["gpu_vram_total_mb"] == pytest.approx(24 * 1024 * 0.75, rel=0.01)

    iso = mac.check_isolation_support()
    assert "com.apple.security.app-sandbox" in iso["app_sandbox_entitlements"]
    assert iso["codesign_available"] is True

    vault = mac.create_secret_vault(tmp_path)
    assert isinstance(vault, SecretVault)
    secret = "sk-ant-macos-keychain-secret-123456"
    vault.set_secret("anthropic_api_key", secret)
    assert vault.get_secret("anthropic_api_key") == secret
    assert vault.status()["backend"] == "macos_keychain"
    # Disk index must NEVER contain the plaintext secret
    disk_text = (tmp_path / "keychain_index.json").read_text(encoding="utf-8")
    assert secret not in disk_text
    assert vault.delete_secret("anthropic_api_key") is True
    assert vault.get_secret("anthropic_api_key") is None

    # Entitlements plist exists on disk
    plist_path = Path(__file__).resolve().parent.parent / "packaging" / "macos_entitlements.plist"
    assert plist_path.exists()
    assert "com.apple.security.app-sandbox" in plist_path.read_text(encoding="utf-8")

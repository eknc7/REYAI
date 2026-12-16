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


def test_windows_platform_adapter_and_capabilities(tmp_path: Path) -> None:
    adapter = get_platform_adapter("windows")
    assert isinstance(adapter, WindowsPlatformAdapter)
    caps = adapter.capabilities()
    assert caps.os_name == "windows"
    assert caps.dpapi_supported is True
    assert caps.live_verified is True
    iso = adapter.check_isolation_support()
    assert iso["platform"] == "windows"
    assert iso["live_verified"] is True
    assert adapter.validate_path_for_os(tmp_path).exists()


def test_macos_platform_adapter_is_honest_stub(tmp_path: Path) -> None:
    mac = MacOSPlatformAdapter()
    caps = mac.capabilities()
    assert caps.os_name == "macos"
    assert caps.live_verified is False
    with pytest.raises(PlatformUnsupportedError):
        mac.check_isolation_support()
    with pytest.raises(PlatformUnsupportedError):
        mac.create_secret_vault(tmp_path)


def test_dpapi_secret_vault_roundtrip_and_no_plaintext(tmp_path: Path) -> None:
    vault_file = tmp_path / "secrets.vault.json"
    vault = SecretVault(vault_file)
    secret_val = "sk-test-super-secret-value-987654321"
    vault.set_secret("openai_api_key", secret_val)

    assert vault.has_secret("openai_api_key") is True
    assert vault.list_secret_names() == ("openai_api_key",)
    assert vault.get_secret("openai_api_key") == secret_val

    raw_disk = vault_file.read_text(encoding="utf-8")
    assert secret_val not in raw_disk
    parsed = json.loads(raw_disk)
    assert "ciphertext_b64" in parsed["entries"]["openai_api_key"]

    status = vault.status()
    assert status["backend"] == "windows_dpapi"
    assert "openai_api_key" in status["configured_keys"]
    assert secret_val not in json.dumps(status)

    assert vault.delete_secret("openai_api_key") is True
    assert vault.get_secret("openai_api_key") is None

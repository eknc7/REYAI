"""Phase 0 foundation tests: canonical VERSION, app_version overview, restricted mobile_operator role, and v2 challenge actions."""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

from llm_interface import MockLLMClient
from reyai_ui_server import ReyaiUIBackend, create_reyai_ui_server
from server.constants import ROLE_SCOPES, _SUPPORTED_CHALLENGE_ACTIONS, read_app_version


def test_version_file_and_reader() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    ver_path = repo_root / "VERSION"
    assert ver_path.is_file()
    assert ver_path.read_text(encoding="utf-8").strip() == "2.0.0"
    assert read_app_version(repo_root) == "2.0.0"


def test_v2_role_scopes_and_challenge_actions() -> None:
    assert "mobile_operator" in ROLE_SCOPES
    mob = ROLE_SCOPES["mobile_operator"]
    assert {"tasks:execute", "tasks:read", "knowledge:read", "skills:read", "memory:read"}.issubset(mob)
    for forbidden in ("security:admin", "settings:secrets", "settings:write", "skills:write", "budget:write"):
        assert forbidden not in mob

    for action in (
        "local_api_toggle",
        "local_api_key_create",
        "local_api_key_revoke",
        "mcp_server_add",
        "mcp_server_update",
        "mcp_server_delete",
        "remote_access_enable",
        "remote_access_disable",
        "voice_model_download",
    ):
        assert action in _SUPPORTED_CHALLENGE_ACTIONS


def test_system_overview_exposes_app_version(tmp_path: Path) -> None:
    backend = ReyaiUIBackend(
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        llm_client=MockLLMClient(default_response="ok"),
    )
    server = create_reyai_ui_server(host="127.0.0.1", port=0, backend=backend)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/v1/system/overview", timeout=5.0) as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
        assert data["brand"] == "REYAI"
        assert data["app_version"] == "2.0.0"
    finally:
        server.shutdown()
        server.server_close()
        backend.close()

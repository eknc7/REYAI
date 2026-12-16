from __future__ import annotations

from pathlib import Path

import pytest

from agent_registry import (
    PRIMARY_AGENT_IDS,
    AgentRegistry,
    PrivilegeEscalationError,
    resolve_canonical_agent,
)
from emergency_stop import EmergencyStopController
from layered_memory import LayeredMemoryManager
from life_ops_schemas import GovernedMemoryStore
from data_governance import SensitivityLevel, TrustLevel


def test_three_agent_identities_permissions_and_model_invariance(tmp_path: Path) -> None:
    estop = EmergencyStopController()
    reg = AgentRegistry(emergency_stop=estop)

    prim = reg.list_primary_agents()
    assert [a["agent_id"] for a in prim] == ["fatih", "smyral", "phalyon"]
    assert len(PRIMARY_AGENT_IDS) == 3

    fatih = reg.get("fatih")
    smyral = reg.get("smyral")
    phalyon = reg.get("phalyon")

    assert (fatih.display_name, fatih.city) == ("FATİH", "İstanbul")
    assert (smyral.display_name, smyral.city) == ("SMYRAL", "İzmir")
    assert (phalyon.display_name, phalyon.city) == ("PHALYON", "Antalya")

    # Distinct permission separation
    assert "task:assign" in fatih.permissions
    assert "workspace:write" not in smyral.permissions
    assert "task:assign" not in phalyon.permissions
    assert "workspace:write" in phalyon.permissions

    # Legacy alias resolution preserves backward compatibility
    assert resolve_canonical_agent("neon") == "fatih"
    assert resolve_canonical_agent("hydrogen") == "phalyon"
    assert resolve_canonical_agent("reviewer") == "smyral"

    # Model reassignment preserves identity, permissions, memory_scopes, and motto
    updated = reg.reassign_model("phalyon", model="qwen/qwen3.5-4b", provider="lmstudio")
    assert updated.agent_id == "phalyon"
    assert updated.model == "qwen/qwen3.5-4b"
    assert updated.permissions == phalyon.permissions
    assert updated.memory_scopes == phalyon.memory_scopes
    assert updated.motto == phalyon.motto


def test_layered_memory_agent_working_isolation_and_long_term_trust_gate(tmp_path: Path) -> None:
    estop = EmergencyStopController()
    gm = GovernedMemoryStore(tmp_path / "gm.sqlite", emergency_stop=estop)
    lm = LayeredMemoryManager(governed_store=gm, emergency_stop=estop, db_path=tmp_path / "lm.sqlite")
    try:
        lm.record(
            layer="session",
            title="smyral_scratch",
            content="Private SMYRAL working note",
            source="agent:smyral",
            project_id="p1",
            agent_id="smyral",
        )
        lm.record(
            layer="evidence",
            title="shared_evidence",
            content="Verified public benchmark",
            source="agent:smyral",
            project_id="p1",
            agent_id="smyral",
        )

        # PHALYON cannot see SMYRAL's private 'session' working memory, but sees shared 'evidence'
        phalyon_view = lm.query(project_id="p1", requester_agent="phalyon")
        titles_p = {e.title for e in phalyon_view}
        assert "smyral_scratch" not in titles_p
        assert "shared_evidence" in titles_p

        # SMYRAL sees its own private session note
        smyral_view = lm.query(project_id="p1", requester_agent="smyral")
        assert "smyral_scratch" in {e.title for e in smyral_view}

        # Low-confidence / unverified research cannot be written to long_term
        with pytest.raises(PermissionError):
            lm.record(
                layer="long_term",
                title="unverified_claim",
                content="Unverified rumor",
                source="agent:smyral",
                confidence=0.3,
                trust_level=TrustLevel.UNTRUSTED_EXTERNAL,
                sensitivity=SensitivityLevel.INTERNAL,
                user_approved=True,
                agent_id="smyral",
            )
    finally:
        lm.close()
        gm.close()

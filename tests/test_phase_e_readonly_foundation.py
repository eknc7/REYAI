"""Faz E (E1–E3) yerel salt-okunur temel testleri: PC sağlığı, yönetişimli hafıza, özetler ve rutin şemaları."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from data_governance import (
    DataProvenance,
    SecretLeakError,
    SensitivityLevel,
    TrustLevel,
    utc_now_iso,
)
from emergency_stop import EmergencyStopController, EmergencyStopError, ReadOnlyModeError
from life_ops_schemas import GovernedMemoryRegistry, GovernedMemoryStore, RoutineSpec, SummaryReport
from pc_health_readonly import (
    NO_DATA_LABEL,
    HealthRecommendation,
    HealthThresholds,
    LocalReadOnlyPCHealthProvider,
    ReadOnlyPCHealthMonitor,
)


class _StubHealthProvider:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def collect_raw_metrics(self, *, disk_path: str | Path) -> dict[str, Any]:
        out = dict(self._payload)
        out["disk_path"] = str(disk_path)
        return out


def test_e3_readonly_pc_health_works_in_readonly_mode_blocks_on_kill_switch_and_never_executes_actions(
    tmp_path: Path,
) -> None:
    es = EmergencyStopController()
    # Salt-okunur modda R0 PC sağlığı çalışır
    es.enable_read_only_mode("Denetim")
    stub = _StubHealthProvider(
        {
            "cpu_percent": 92.5,
            "ram_used_percent": 89.0,
            "ram_available_mb": 1024.0,
            "disk_free_percent": 9.5,
            "disk_free_gb": 22.0,
            "gpu_vram_used_mb": 7600.0,
            "gpu_vram_total_mb": 8192.0,
            "lm_studio_process_detected": True,
            "loaded_models": ("qwen2.5-coder",),
        }
    )
    monitor = ReadOnlyPCHealthMonitor(provider=stub, emergency_stop=es, thresholds=HealthThresholds())
    snap = monitor.sample(disk_path=tmp_path, recent_error_count=7)

    codes = {r.code for r in snap.recommendations}
    assert codes == {"HIGH_CPU", "HIGH_RAM", "LOW_DISK", "HIGH_VRAM", "ERROR_TREND"}
    assert all(r.action_executed is False for r in snap.recommendations)
    assert snap.provenance.source == "local_pc_health_readonly"
    assert snap.provenance.owner == "user"

    untrusted = snap.as_untrusted_summary()
    assert untrusted.trust_boundary == "DATA_ONLY_NEVER_EXECUTE"
    assert "CPU=%92.5" in untrusted.payload

    # Gerçek yerel salt-okunur sağlayıcı da hatasız çalışır
    real_mon = ReadOnlyPCHealthMonitor(provider=LocalReadOnlyPCHealthProvider(), emergency_stop=es)
    real_snap = real_mon.sample(disk_path=tmp_path)
    assert real_snap.disk_free_gb is None or real_snap.disk_free_gb >= 0.0

    # Platformdan metrik alınamıyorsa tahmin üretmeden açık 'veri yok' (None) döndürülür
    empty_mon = ReadOnlyPCHealthMonitor(provider=_StubHealthProvider({}), emergency_stop=es)
    empty_snap = empty_mon.sample(disk_path=tmp_path, recent_error_count=0)
    assert empty_snap.cpu_percent is None
    assert empty_snap.ram_used_percent is None
    assert empty_snap.gpu_vram_used_mb is None
    assert empty_snap.lm_studio_process_detected is None
    assert empty_snap.recommendations == ()
    disp = empty_snap.display_metrics()
    assert disp["cpu"] == NO_DATA_LABEL
    assert disp["ram"] == NO_DATA_LABEL
    assert disp["gpu"] == NO_DATA_LABEL
    assert disp["vram"] == NO_DATA_LABEL
    assert disp["lm_studio_process"] == NO_DATA_LABEL
    assert disp["model_load_status"] == NO_DATA_LABEL

    # Kill switch açıkken R0 okuma dahi fail-closed reddedilir
    es.activate_kill_switch("Acil durdurma")
    with pytest.raises(EmergencyStopError):
        monitor.sample(disk_path=tmp_path)

    # action_executed=True kesinlikle yasak
    with pytest.raises(ValueError, match="otomatik eylem"):
        HealthRecommendation(
            code="KILL",
            severity="warning",
            message="yasak",
            required_approval_class="R5",
            action_executed=True,
        )


def test_e1_governed_memory_namespaces_list_correct_forget_and_secret_raw_email_rejection() -> None:
    reg = GovernedMemoryRegistry()
    r_pref = reg.add(
        namespace="preference",
        title="Yanıt Dili",
        content="Kısa Türkçe yanıt tercih edilir.",
        source="user_settings",
        expires_at="2099-01-01T00:00:00+00:00",
    )
    r_exp = reg.add(
        namespace="session",
        title="Geçici Bağlam",
        content="Eski oturum notu.",
        source="session_01",
        expires_at="2020-01-01T00:00:00+00:00",
    )
    assert r_exp.is_expired() is True
    assert len(reg.list_records()) == 1
    assert len(reg.list_records(namespace="preference")) == 1

    # Düzeltme ve unutma çalışır
    corrected = reg.correct_record(r_pref.record_id, new_content="Maddeli ve kısa Türkçe yanıt.")
    assert "Maddeli" in corrected.content
    untrusted_mem = corrected.as_untrusted_context()
    assert untrusted_mem.content_kind == "memory"
    assert untrusted_mem.trust_boundary == "DATA_ONLY_NEVER_EXECUTE"

    reg.forget_record(r_pref.record_id, reason="kullanıcı unutturdu")
    assert reg.list_records() == []
    deleted_all = reg.list_records(include_deleted=True, include_expired=True)
    forgotten = [r for r in deleted_all if r.record_id == r_pref.record_id][0]
    assert forgotten.is_deleted is True
    assert forgotten.content == "[UNUTULDU]"

    # Sır / token / validation proof / ham e-posta kalıcı hafızaya yazılamaz
    with pytest.raises(SecretLeakError):
        reg.add(
            namespace="knowledge",
            title="Sızıntı",
            content="proof_token=abc123",
            source="bad",
        )
    with pytest.raises(SecretLeakError):
        reg.add(
            namespace="knowledge",
            title="Ham E-posta",
            content="From: alice@example.com\nTo: bob@example.com\nSubject: Gizli\nMerhaba",
            source="mail_import",
        )


def test_e2_summaries_and_declarative_routines_stay_advisory_and_never_auto_execute() -> None:
    prov = DataProvenance(
        source="local_life_ops",
        created_at=utc_now_iso(),
        trust_level=TrustLevel.VERIFIED_LOCAL,
        sensitivity=SensitivityLevel.INTERNAL,
        owner="user",
    )
    daily = SummaryReport(
        summary_id="SUM-2026-12-02-AM",
        period="day_start",
        date_label="2026-12-02",
        highlights=("A0 re-audit tamamlandı",),
        open_risks=("Production Gate 0/15 NOT READY",),
        suggested_next_actions=("CPython 3.13.15 artifact doğrulamasını planla",),
        provenance=prov,
    )
    assert daily.advisory_only is True and daily.notification_sent is False

    routine = RoutineSpec(
        routine_id="RT-WEEKLY-CEO",
        name="Haftalık CEO Özeti Taslağı",
        schedule_hint="Pazartesi 09:00 (yalnız bildirimsel)",
        output_kind="weekly_ceo",
        provenance=prov,
    )
    assert routine.auto_execute is False
    assert routine.allow_notifications is False
    assert routine.allow_external_actions is False

    for bad_kwargs in (
        {"auto_execute": True},
        {"allow_notifications": True},
        {"allow_external_actions": True},
        {"requires_user_approval_for_side_effects": False},
        {"allowed_risk_class": "R3"},
    ):
        with pytest.raises(ValueError):
            RoutineSpec(
                routine_id="RT-BAD",
                name="Yasak Rutin",
                schedule_hint="her saat",
                output_kind="day_end",
                **bad_kwargs,
            )

    weekly = SummaryReport(
        summary_id="SUM-WEEKLY-01",
        period="weekly_ceo",
        date_label="2026-W49",
        highlights=("Faz A–F yerel temelleri tamamlandı",),
        pending_decisions=("CPython 3.13.15 artifact indirme onayı",),
        project_status=("agent_system: offline testler yeşil",),
        test_health="290+ passed, 0 failed",
        resource_usage="RAM %42, Disk serbest %68",
        open_risks=("Production Gate 0/15 NOT READY",),
        suggested_next_actions=("Kullanıcı artifact kararını al",),
        provenance=prov,
    )
    md = weekly.to_markdown()
    assert "Haftalık CEO Raporu" in md
    assert "CPython 3.13.15 artifact indirme onayı" in md
    assert "290+ passed, 0 failed" in md


def test_e1_sqlite_governed_memory_store_restart_purge_forget_secret_block_and_kill_switch(
    tmp_path: Path,
) -> None:
    db = tmp_path / "governed_memory.sqlite"
    es = EmergencyStopController()
    store = GovernedMemoryStore(db, emergency_stop=es)
    try:
        r_pref = store.add(
            namespace="preference",
            title="Stil",
            content="Kısa teknik rapor",
            source="user_cli",
            expires_at="2099-01-01T00:00:00+00:00",
        )
        store.add(
            namespace="session",
            title="Eski Oturum",
            content="Süresi dolmuş kayıt",
            source="session_01",
            expires_at="2020-01-01T00:00:00+00:00",
        )
        store.add(
            namespace="task",
            title="Görev Notu",
            content="Faz E tamamlandı",
            source="task_runner",
        )
        r_know = store.add(
            namespace="knowledge",
            title="Unutulacak",
            content="Hassas olmayan proje notu",
            source="doc",
        )

        # Sır/token/ham e-posta SQLite'a yazılamaz
        with pytest.raises(SecretLeakError):
            store.add(namespace="knowledge", title="Bad", content="ghp_1234567890abcdefghijklmnop", source="x")
        with pytest.raises(SecretLeakError):
            store.add(
                namespace="knowledge",
                title="RawMail",
                content="From: a@b.com\nTo: c@d.com\nSubject: Hi\nBody",
                source="x",
            )

        # Düzeltme, unutma ve süre dolumu silme
        store.correct_record(r_pref.record_id, new_content="Kısa maddeli teknik rapor")
        store.forget_record(r_know.record_id, reason="kullanıcı istedi")
        purged = store.purge_expired()
        assert purged == 1

        # Read-only modda listeleme çalışır, yazma/silme reddedilir
        es.enable_read_only_mode("Salt-okunur")
        assert len(store.list_records()) == 2
        with pytest.raises(ReadOnlyModeError):
            store.add(namespace="task", title="Yasak", content="x", source="x")
        es.disable_read_only_mode(confirm_user=True)
    finally:
        store.close()

    # Restart sonrası SQLite yeniden açıldığında: aktif kayıtlar kalır, unutulan içerik diskte yoktur!
    raw_db_bytes = db.read_bytes()
    assert b"Hassas olmayan proje notu" not in raw_db_bytes
    assert b"ghp_1234567890abcdefghijklmnop" not in raw_db_bytes

    store2 = GovernedMemoryStore(db, emergency_stop=es)
    try:
        active = store2.list_records()
        assert len(active) == 2
        assert any("maddeli" in r.content for r in active)
        bundle = store2.as_untrusted_context_bundle()
        assert all('"instruction_authority": "NONE"' in blk for blk in bundle)

        # Kill switch açıkken okuma da engellenir
        es.activate_kill_switch("Acil")
        with pytest.raises(EmergencyStopError):
            store2.list_records()
    finally:
        store2.close()

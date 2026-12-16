"""task_log.py için JSONL günlük yazma ve geçmiş okuma testleri."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from task_log import TaskLogger


def test_log_writes_valid_jsonl_records(tmp_path: Path) -> None:
    log_file = tmp_path / "logs" / "tasks.jsonl"
    logger = TaskLogger(log_path=log_file)

    logger.log("allow M:\\LocalAI\\workspace", "başarılı", "izin verildi")
    logger.log("read C:\\Windows\\win.ini", "reddedildi", "izinli klasör dışında")
    logger.log("read", "hata", "eksik argüman")

    assert log_file.exists()
    lines = log_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3

    parsed = [json.loads(line) for line in lines]
    assert [p["status"] for p in parsed] == ["başarılı", "reddedildi", "hata"]
    assert parsed[1]["command"] == "read C:\\Windows\\win.ini"
    # ISO-8601 zaman damgası geçerli olmalı
    datetime.fromisoformat(parsed[0]["timestamp"])


def test_read_history_respects_limit(tmp_path: Path) -> None:
    logger = TaskLogger(log_path=tmp_path / "logs" / "tasks.jsonl")
    for i in range(5):
        logger.log(f"cmd_{i}", "başarılı")

    last_two = logger.read_history(limit=2)
    assert [item["command"] for item in last_two] == ["cmd_3", "cmd_4"]


def test_invalid_status_raises(tmp_path: Path) -> None:
    logger = TaskLogger(log_path=tmp_path / "logs" / "tasks.jsonl")
    with pytest.raises(ValueError):
        logger.log("test", "bilinmeyen")  # type: ignore[arg-type]


def test_audit01_redact_secrets_masks_tokens_keys_pem_and_ram_proof_fields(tmp_path: Path) -> None:
    log_file = tmp_path / "logs" / "tasks.jsonl"
    logger = TaskLogger(log_path=log_file)

    samples = [
        ("ghp_1234567890abcdefghijklmnop", "ghp_"),
        ("github_pat_11ABCDEFG_0123456789abcdef", "github_pat_"),
        ("AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE"),
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEAsecret\n-----END RSA PRIVATE KEY-----", "MIIEowIBAAKCAQEAsecret"),
        ("proof_token=SUPERSECRETPROOF123", "SUPERSECRETPROOF123"),
        ("ticket_id=TKT_SECRET_999", "TKT_SECRET_999"),
        ("_process_secret=deadbeef01234567", "deadbeef01234567"),
        ("sk-test1234567890abcdef", "sk-test1234567890abcdef"),
        ("Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9", "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"),
    ]
    for raw_secret, leak_needle in samples:
        logger.log(f'cmd "{raw_secret}"', "reddedildi", f"detail={raw_secret}")

    raw_log_text = log_file.read_text(encoding="utf-8")
    for _, leak_needle in samples:
        assert leak_needle not in raw_log_text
    assert "proof_token" not in raw_log_text
    assert "ticket_id" not in raw_log_text
    assert "_process_secret" not in raw_log_text

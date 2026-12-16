# Phase 20 — User Decisions & Implementation Blueprint

**Tarih:** 2026-12-03  
**Amaç:** Kullanıcının açık onayı olmadan hiçbir güvenlik politikasını değiştirmeden, onay bekleyen her mimari karar için uygulanabilir teknik şartname, test isimleri, kabul kriterleri ve kilitli dosya listesini sunmak.

---

## 1. `AUDIT-04b` Karar Matrisi (Hedef Faz: **Phase 20B / Uygulama**)

| Kriter | Model 1 (Mevcut) | Model 2 (Merkezi Tam Zincir) | Sertleştirilmiş Model 3 (Önerilen Ara Model) |
|---|---|---|---|
| Güvenlik Seviyesi | Orta (`.pth`/`sitecustomize.py`/`conftest.py` doğrudan REPL'den geçer) | Çok Yüksek | Yüksek (enjeksiyon hedefleri + nihai içerik + RAM ApprovalGate) |
| Kullanıcı Deneyimi | En hızlı | Production Gate `0/15` iken doğrudan `.py` yazmayı bloke eder | Düz metin hızlı; `.py`/`.json` anlık yerel doğrulama |
| Geriye Dönük Uyumluluk | %100 | Düşük (doğrudan REPL testleri kırılır) | Yüksek (yalnız yasak enjeksiyon dosyaları reddedilir) |
| Atlatma Riski | Yüksek (workspace sandbox zehirlemesi) | En düşük | Düşük (NFKC + casefold + `plan.new_content` üzerinde doğrulama) |
| Production Gate Bağımlılığı | Yok | **Yüksek (PG kapanana dek `.py` engelli)** | Yok (PG `15/15` sonrası Model 2'ye terfi edilebilir) |

---

## 2. Sertleştirilmiş Model 3 Uygulama Planı (Kullanıcı Onayı Bekler)

- **Kapsam:** `main.py` (`_run_planned_change`), `code_validator.py` (paylaşılan enjeksiyon hedefi kara listesi), `approval_gate.py`.
- **Kurallar:**
  1. Tüm doğrudan REPL `write` ve `replace` çağrılarında `confirm_with_user` sonrası tek kullanımlık RAM `ApprovalGate` fişi (`repl_direct:<uuid>`) üretilip tüketilir; red veya Emergency Stop'ta `revoke_thread`.
  2. Hedef yol NFKC + `casefold()` normalizasyonuyla şu yasak ad/uzantılara karşı fail-closed reddedilir: `.pth`, `._pth`, `sitecustomize.py`, `usercustomize.py`, `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`, `conftest.py`, `.bat`, `.cmd`, `.ps1`, `.exe`, `.dll`.
  3. Hem `write` hem `replace` sonrası **nihai `plan.new_content`** üzerinde: `.py` dosyaları için `validate_python_static` (AST + yasak tehlikeli sözdizimi), `.json` dosyaları için `json.loads` doğrulaması, uzantısız veya `.txt` dosyalar için gizli sır/shebang kontrolü.
- **Test İsimleri & Kabul Kriterleri:**
  - `test_audit04b_m3_rejects_pth_sitecustomize_conftest_and_scripts_case_insensitive`
  - `test_audit04b_m3_validates_final_new_content_after_multi_step_replace`
  - `test_audit04b_m3_direct_write_consumes_single_use_ram_approval_ticket`
  - `test_audit04b_m3_plain_markdown_and_valid_python_succeed_with_confirm`

---

## 3. `ValidationProof` Monotonik TTL Tasarımı (Hedef Faz: **Phase 21**)

- **Seçenek D (Önerilen):** `ValidationGate.__init__(self, *, proof_ttl_seconds: float | None = 600.0, clock: Callable[[], float] = time.monotonic)`.
- `ValidationProof` yeni alan: `created_monotonic: float` (yalnız RAM'de; `pickle` hâlâ `TypeError`, `repr` ve loglarda yok).
- `has_validated_plan` ve `consume_validated_plan` `self._lock` altında `(self._clock() - proof.created_monotonic) > ttl` kontrolü yapar; süresi dolmuşsa kaydı silip `False` / `None` döner (clock rollback'e bağışık).
- Suspend/hibernation sonrası monotonik saat ilerlerse kanıt güvenli biçimde (fail-closed) geçersizleşir; kullanıcıya açık "Doğrulama süresi doldu, yeniden doğrulama gerekiyor" mesajı gösterilir.
- **Test İsimleri:** `test_validation_proof_monotonic_ttl_expires_and_evicts`, `test_validation_proof_immune_to_wall_clock_rollback`, `test_validation_proof_concurrent_consume_at_ttl_boundary_single_winner`, `test_validation_proof_ttl_never_leaks_secret_or_allows_pickle`.

---

## 4. Windows Job Object İyileştirme Planı (Hedef Faz: **Phase 21**)

1. **`_close_handle_safe` (`windows_job.py:599-604`):** `ok = api.CloseHandle(handle)` dönüşü `0` veya istisna ise ana istisnayı gizlemeden `_LOGGER.warning("CloseHandle başarısız: handle=%s winerr=%s", ...)` yazar; yeni istisna fırlatmaz.
2. **`_configure_job_object` (`windows_job.py:607-612`):** `JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400` bayrağı `LimitFlags`'e eklenir (WER diyalogunun alt süreci asılı bırakmasını önler).
- **Test İsimleri:** `test_mock_close_handle_safe_logs_warning_without_masking_primary_exception`, `test_win_real_job_object_die_on_unhandled_exception_flag_enforced`.

---

## 5. `FileOperations` Constructor Factory Tasarımı (Hedef Faz: **Phase 21**)

- **Model B (Önerilen):** `FileOperations.create_governed(permissions, *, emergency_stop: EmergencyStopController, ...)` zorunlu `emergency_stop` parametresiyle üretim fabrika metodu eklenir; `production_gate.audit_static_production_invariants` içine üretim kodunda `emergency_stop=` olmadan doğrudan `FileOperations(...)` çağrısını yasaklayan AST kuralı eklenir; mevcut testlerdeki `FileOperations(pm)` geriye dönük uyumlu kalır.
- **Test İsimleri:** `test_file_ops_create_governed_rejects_missing_or_invalid_controller`, `test_static_audit_rejects_unbound_file_ops_in_production_code`.

---

## 6. Emergency Stop Atomiklik Modelleri (Hedef Faz: **Phase 21 / Belgeli Tasarım**)

- **Model A (Mevcut ayrı kilitler):** Deadlock = 0, tek OS yazma syscall penceresi.
- **Model B (Ortak kilit):** `activate_kill_switch` uzun disk I/O bekler (yüksek gecikme / starvation riski -> **ÖNERİLMEZ**).
- **Model C (Mutation lease / generation):** Başlamış syscall'ı yine bölemez; ek karmaşıklık.
- **Model D (Önerilen):** Ayrı kilitleri + çok noktalı pre-write kontrolü koru, syscall yarış sınırını belgele, kısmi batch durumunu açık raporla (bkz. §7).

---

## 7. Batch Mutation Sonuç Modeli (`BatchMutationResult` — Hedef Faz: **Phase 25**)

- **Sorun (`file_ops.py:738`):** 1. adım uygulandıktan sonra Emergency Stop tetiklenirse `EmergencyStopError` çıplak fırlatılır ve `applied_targets` kaybolur.
- **Önerilen Tasarım (Kullanıcı Onayı Bekler):** `EmergencyStopError` fırlatılmadan önce `applied_targets` boş değilse `BatchApplyError` (veya `exc.applied_targets` + `exc.undo_ready = True` öznitelikleriyle `EmergencyStopError` alt sınıfı) döndürerek kullanıcıya hangi dosyaların uygulandığını ve reset sonrası kaç kez `undo` yapılabileceğini açıkça bildirmek.
- **Test İsimleri:** `test_batch_mid_stop_exposes_applied_targets_and_undo_recovery_metadata`.

---

## 8. Production Gate Artifact Hazırlığı (`PG-01..PG-05` — Hedef Faz: **Phase 22**)

Kullanıcı onayıyla `C:\Users\ekncj\AppData\Local\LocalAI\runtime_artifacts` (veya `AGENT_RUNTIME_ARTIFACTS_DIR`) dizinine yerleştirilecek **7 resmi dosya** + **8 gerçek SHA-256**:
1. `python-3.13.15-embed-amd64.zip` (`python.org` + GPG/Sigstore)
2. `pytest-9.2.0-py3-none-any.whl`
3. `pygments-2.21.0-py3-none-any.whl`
4. `pluggy-1.7.0-py3-none-any.whl`
5. `packaging-26.4-py3-none-any.whl`
6. `iniconfig-2.3.1-py3-none-any.whl`
7. `colorama-0.4.6-py2.py3-none-any.whl`
8. Gerçek `stage_runtime` sonrası kanonik `runtime_manifest.json` SHA-256 (`pinned_manifest_sha256`).

- **Kabul Kriteri:** `verify_offline_artifacts_and_manifest(strict_manifest_schema=True).ok == True` ve `verify_staged_executable_integrity(...).ok == True`.

---

## 9. Gerçek CPython İzolasyon Planı (`PG-06..PG-14` -> `PG-15` — Hedef Faz: **Phase 23–24**)

- Phase 22 tamamlandığında şu an `SKIPPED` olan **11 test** gerçek CPython 3.13.15 + AppContainer + Job Object üzerinde koşulur:
  - `tests/test_production_gate_real_isolation_templates.py` (5 test: `PG-06..PG-14`)
  - `tests/test_phase17_1_runtime_staging.py` (1 test), `tests/test_phase17_1_runtime_integration.py` (1 test), `tests/test_phase17_1_job_object.py` (1 test), `tests/test_phase7_live_and_validation.py` (1 test), `tests/test_phase8_platform_and_sandbox.py` (2 test).
- **Kabul Kriteri:** `0 skipped`, `0 failed`, ardından `PG-15` Bağımsız Final Production Security Audit `GO` -> `python -m production_gate` exit `0` (`15/15 PRODUCTION READY`).

---

## 10. Kullanıcıdan Beklenen Açık Kararlar ve Hedef Faz Eşlemesi

| # | Kullanıcı Kararı | Hedef Faz | Karar Verilmeden Değiştirilmeyecek Dosyalar |
|---|---|---|---|
| **D1** | Resmi 7 CPython 3.13.15 + wheel artifact yerleştirme/indirme ve GPG/Sigstore + 8 SHA-256 pinleme izni | **Phase 22 -> 23 -> 24** | `runtime_staging.py`, `PRODUCTION_GATE_CHECKLIST.md` |
| **D2** | `AUDIT-04b` için Model 1 / Model 2 / **Sertleştirilmiş Model 3** seçimi | **Phase 20B** | `main.py` (`from_router=False`), `code_validator.py` |
| **D3** | `ValidationProof` monotonik TTL (Seçenek D, 600 sn) onayı | **Phase 21** | `approval_gate.py` |
| **D4** | `windows_job.py` 2 düşük riskli iyileştirme (`_close_handle_safe` uyarı logu + `DIE_ON_UNHANDLED_EXCEPTION`) + `FileOperations.create_governed` onayı | **Phase 21** | `windows_job.py`, `file_ops.py`, `production_gate.py` |
| **D5** | `apply_plans_batch` mid-stop kısmi raporlama modeli onayı | **Phase 25** | `file_ops.py` |
| **D6** | Mevcut Git çalışma ağacının (23 modified + untracked) commit zamanlaması | **Kullanıcı Kararı** | Git indeksi / geçmişi |
| **D7** | Production Gate `15/15` sonrası canlı araştırma domain allowlist + ilk salt-okunur entegrasyon seçimi | **Phase 26 / 30** | `research_models.py`, `integration_contracts.py`, `autonomy_policy.py` |

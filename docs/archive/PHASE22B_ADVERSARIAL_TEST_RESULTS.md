# PHASE 22B — Adversarial Test Results & Acceptance Matrix (`P22B-01` .. `P22B-20`)

**Tarih (UTC):** 2026-12-03  
**Repository:** `M:\LocalAI\agent_system`  
**Test Dosyası:** `tests/test_phase22b_windows_job_hardening.py` (`20` test: `17` `[OFFLINE_MOCK_CONTRACT]` + `3` `[WIN11_REAL_OS]`)  
**Ortam:** Microsoft Windows 11 Build `26300` (x64), Python `3.13.15`, pytest `9.2.0`

---

## 1. TDD RED → GREEN Kanıt Zinciri

### 1.1 TDD RED (Kod Değişikliği Öncesi — `windows_job.py` Dokunulmadan)
- **Komut:** `M:\LocalAI\.venv\Scripts\python.exe -m pytest -p no:cacheprovider tests/test_phase22b_windows_job_hardening.py -v --tb=short`
- **Sonuç:** **`19 failed, 1 passed in 5.55s` (`TDD_RED_EXIT=1`)**
- **Kritik RED Kanıtları:**
  - `test_p22b_d4a_create_process_preserves_original_winerr_even_when_close_handle_fails_and_clobbers_last_error`:
    `AssertionError: assert 'winerr=5' in 'CreateProcessW başarısız (winerr=6).'` (D4-A `last_error` ezilmesi birebir yeniden üretildi).
  - `test_p22b_normal_run_cleanup_failure_not_silently_reported_as_success`:
    `Failed: DID NOT RAISE JobObjectError` (sessiz cleanup hatası birebir yeniden üretildi).
  - `HandleState`, `_ManagedHandle`, `_stop_and_close_reader_pipe`, `JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION`, `_query_job_extended_limits` ve `emergency_stop` parametrelerinin tamamı eksikti (`AttributeError` / `TypeError`).

### 1.2 TDD GREEN (Minimal `windows_job.py` Sertleştirmesi Sonrası)
- **Komut:** `M:\LocalAI\.venv\Scripts\python.exe -m pytest -p no:cacheprovider tests/test_phase22b_windows_job_hardening.py -rs -v`
- **Sonuç:** **`20 passed in 0.47s` (`P22B_VERIFIED_EXIT=0`, `0 failed`, `0 skipped`)**

---

## 2. Kanıt Sınıflandırması (Mock vs Gerçek Windows 11 vs Skipped CPython)

> **Kesin Ayrım:** Mock testleri, gerçek Windows 11 testleri ve pinlenmemiş CPython 3.13.15 yüzünden atlanan testler asla birbirine karıştırılmaz.

| Kanıt Sınıfı | Sayı | Kapsam |
| --- | --- | --- |
| **Phase 22B `[OFFLINE_MOCK_CONTRACT]`** | `17 passed, 0 failed` | `CreateProcessW`/`AssignProcessToJobObject` hata önceliği, `CloseHandle` hata/istisna/logger dayanıklılığı, `HandleState`/`_ManagedHandle` 8-thread double-close & `IN_USE` kapatma reddi, `CancelIoEx`/`ERROR_NOT_FOUND`/gecikmeli çıkış/hung reader `OWNERSHIP_UNCERTAIN`, `Barrier` eşzamanlı yarış, `0x00000400` ABI/bitmask, Emergency Stop pre-launch/pre-resume/mid-run/wrapper |
| **Phase 22B `[WIN11_REAL_OS]`** | `3 passed, 0 failed` | Canlı Windows 11 `SetInformationJobObject` + `QueryInformationJobObject` (`0x00002708`) + `faulthandler._read_null()` native AV (`0xC0000005`, `52.2 ms`, WER yok); canlı Windows 11 `CreatePipe` + açık write ucuna rağmen `CancelIoEx`; canlı Windows 11 çalışan alt sürecin Emergency Stop ile sonlandırılması |
| **Phase 22A Regresyon (`test_phase22a_validation_proof_security.py`)** | `28 passed, 0 failed` | `ValidationProof` sır izolasyonu + monotonik TTL (`0.21s`, dokunulmadan geçti) |
| **Phase 17.1 Hedefli Regresyon (`job_object` + `appcontainer*` + `22a`)** | `81 passed, 1 skipped, 0 failed` | Mevcut Job Object & AppContainer kontratları tamamen korundu (`10.63s`) |
| **Tam Çevrimdışı Regresyon (`pytest -p no:cacheprovider -m "not live" -rs -q`)** | **`429 passed, 11 skipped, 6 deselected, 0 failed`** | Son kod/test düzenlemesi sonrası taze tam koşu (`64.14s`, `RAW_TOKEN_IN_FINAL_PYTEST=False`) |
| **Atlanan (Skipped) Testler** | `11 skipped` | Tümü `PRODUCTION_RUNTIME_SPEC` içindeki 7 pinlenmemiş CPython 3.13.15 artifact'ına bağlı gerçek CPython AppContainer testleridir (ASLA PASS sayılmaz) |

---

## 3. Tüm 20 Phase 22B Testinin Ayrıntılı Sonuç Tablosu

| # | Test Fonksiyonu | Sınıf | Hedeflenen Senaryo | Sonuç |
| --- | --- | --- | --- | --- |
| 1 | `test_p22b_d4a_create_process_preserves_original_winerr_even_when_close_handle_fails_and_clobbers_last_error` | `[OFFLINE_MOCK_CONTRACT]` | `CreateProcessW` `winerr=5` + `CloseHandle` `winerr=6` clobber + sırsız log + `__notes__` + 0 double-close | PASS |
| 2 | `test_p22b_d4a_close_handle_safe_logs_warning_and_survives_logger_exception` | `[OFFLINE_MOCK_CONTRACT]` | `None`/`0`/`INVALID_HANDLE_VALUE` no-op, `CloseHandle==0` warning+`winerr=6`, `CloseHandle` + logger ikisi birden raise | PASS |
| 3 | `test_p22b_d4a_primary_error_preserved_when_multiple_cleanups_raise` | `[OFFLINE_MOCK_CONTRACT]` | Çoklu `CloseHandle` + logger `OSError` çöküşünde `CreateProcessW (winerr=2)` korunur | PASS |
| 4 | `test_p22b_handle_state_machine_transitions_double_close_and_in_use_guard` | `[OFFLINE_MOCK_CONTRACT]` | `HandleState` geçişleri, `IN_USE` kapatma reddi (`OWNERSHIP_UNCERTAIN`), 8-thread double-close=1, `CLOSE_FAILED` retry engeli | PASS |
| 5 | `test_p22b_reader_cancel_io_ex_wakes_blocked_reader_and_closes_handle_only_after_exit` | `[OFFLINE_MOCK_CONTRACT]` | Bloklu `ReadFile` `CancelIoEx` ile uyanır; `CloseHandle` yalnız reader çıktıktan sonra çağrılır | PASS |
| 6 | `test_p22b_reader_cancel_error_not_found_classified_cleanly` | `[OFFLINE_MOCK_CONTRACT]` | `CancelIoEx` `ERROR_NOT_FOUND (1168)` temiz sınıflandırma, `errs=[]` | PASS |
| 7 | `test_p22b_reader_timeout_still_alive_refuses_handle_close_and_reports_cleanup_failure` | `[OFFLINE_MOCK_CONTRACT]` | İptal başarısız & reader hâlâ canlı -> `CloseHandle` ÇAĞRILMAZ, `OWNERSHIP_UNCERTAIN`, `READER_CLEANUP_TIMEOUT` | PASS |
| 8 | `test_p22b_multiple_cancellations_are_idempotent_and_no_double_close` | `[OFFLINE_MOCK_CONTRACT]` | Çoklu `_stop_and_close_reader_pipe` çağrısı idempotent, `CloseHandle` tam 1 kez | PASS |
| 9 | `test_p22b_d4b_flag_constant_struct_and_mock_set_information_preserves_existing_flags` | `[OFFLINE_MOCK_CONTRACT]` | `0x00000400`, 144B struct, `0x00002708`/`0x00000708`, `SetInformationJobObject` `winerr=87` fail-closed | PASS |
| 10 | `test_p22b_emergency_stop_blocks_new_process_launch_before_create_process` | `[OFFLINE_MOCK_CONTRACT]` | Kill-switch aktifken `CreateProcessW` çağrılmaz; geçersiz controller fail-closed; kill-switch resetlenmez | PASS |
| 11 | `test_win_real_p22b_job_object_die_on_unhandled_exception_query_and_crash_behavior` | `[WIN11_REAL_OS]` | Canlı Win11 `QueryInformationJobObject` (`0x00002708`) + `faulthandler._read_null()` (`0xC0000005`, WER yok, `<4s`) | PASS |
| 12 | `test_win_real_p22b_cancel_io_ex_unblocks_anonymous_pipe_even_with_open_write_end` | `[WIN11_REAL_OS]` | Canlı Win11 `CreatePipe` üzerinde `h_write` açıkken `CancelIoEx` bloklu `ReadFile`'ı iptal eder ve `h_read` temiz kapanır | PASS |
| 13 | `test_win_real_p22b_emergency_stop_terminates_active_child_and_cleans_readers` | `[WIN11_REAL_OS]` | Canlı Win11 çalışan child süreç Emergency Stop ile anında öldürülür (`pid_exists == False`) | PASS |
| 14 | `test_p22b_assign_process_to_job_failure_preserves_primary_error_across_close_failures` | `[OFFLINE_MOCK_CONTRACT]` | `AssignProcessToJobObject (winerr=5)` hatası cleanup `CloseHandle (winerr=6)` ile ezilmez | PASS |
| 15 | `test_p22b_normal_run_cleanup_failure_not_silently_reported_as_success` | `[OFFLINE_MOCK_CONTRACT]` | Normal yürütmede `CloseHandle` hatası sessiz başarı dönmez (`JobObjectError`) | PASS |
| 16 | `test_p22b_reader_cancel_succeeds_with_delayed_thread_exit` | `[OFFLINE_MOCK_CONTRACT]` | `CancelIoEx` hemen dönse bile 80 ms gecikmeli reader çıkışı tamamlanmadan `CloseHandle` çağrılmaz | PASS |
| 17 | `test_p22b_emergency_stop_during_active_mock_run_cancels_readers_and_terminates_job` | `[OFFLINE_MOCK_CONTRACT]` | Aktif mock yürütmede 50 ms dilimde Emergency Stop `TerminateJobObject` + 2×`CancelIoEx` + reader-sonrası `CloseHandle` | PASS |
| 18 | `test_p22b_emergency_stop_before_resume_thread_aborts_suspended_process_without_resuming` | `[OFFLINE_MOCK_CONTRACT]` | `Assign` sonrası / `ResumeThread` öncesi Emergency Stop -> `ResumeThread` çağrılmaz, Job sonlandırılır | PASS |
| 19 | `test_p22b_child_exit_vs_parent_cleanup_concurrent_race_no_double_close` | `[OFFLINE_MOCK_CONTRACT]` | 3-taraflı `Barrier` çocuk EOF vs 2 parent cleanup yarışında `CloseHandle` tam 1 kez | PASS |
| 20 | `test_p22b_appcontainer_and_staged_wrappers_enforce_emergency_stop_fail_closed` | `[OFFLINE_MOCK_CONTRACT]` | `run_in_appcontainer_job` & `run_staged_python_in_appcontainer` Emergency Stop ön-kontrolü | PASS |

---

## 4. Kabul Kriterleri Doğrulama Matrisi (`P22B-01` .. `P22B-20`)

| ID | Kriter | Durum | Kanıt |
| --- | --- | --- | --- |
| `P22B-01` | `CreateProcessW` hata kodu herhangi bir cleanup Win32 çağrısından önce yakalanır | **PASS** | `windows_job.py:1338`, Test #1 |
| `P22B-02` | Birincil Win32 hatası cleanup hatalarına rağmen korunur (`add_note`) | **PASS** | `windows_job.py:1622-1630`, Test #1, #3, #14 |
| `P22B-03` | `_close_handle_safe` başarısızlık/istisnaları `winerr`/`exc_type` ile loglar | **PASS** | `windows_job.py:644-678`, Test #1, #2, #15 |
| `P22B-04` | Cleanup içi logger istisnası cleanup'ı kırmaz ve primary hatayı ezmez | **PASS** | `windows_job.py:623-628`, Test #2, #3 |
| `P22B-05` | Açık handle sahiplik durum makinesi (`HandleState`) uygulandı | **PASS** | `windows_job.py:238-249`, `681-790`, Test #4 |
| `P22B-06` | Thread-safe double-close engellemesi (`_ManagedHandle._lock`) | **PASS** | `windows_job.py:745-790`, Test #1, #4, #8, #19 |
| `P22B-07` | Reader thread timeout sonrası `is_alive()` açıkça kontrol edilir | **PASS** | `windows_job.py:1029-1046`, Test #7 |
| `P22B-08` | Pending I/O aktif handle ASLA körlemesine kapatılmaz (`OWNERSHIP_UNCERTAIN`) | **PASS** | `windows_job.py:761-775`, `1030-1045`, Test #4, #7 |
| `P22B-09` | Senkron anonim pipe modeli için `CancelIoEx(h_read, None)` + `ERROR_NOT_FOUND (1168)` | **PASS** | `windows_job.py:938-1027`, Test #5, #6, #12 |
| `P22B-10` | Okuma handle'ı yalnızca reader thread sonlandığı doğrulandıktan sonra kapatılır | **PASS** | `windows_job.py:1029-1054`, Test #5, #7, #16, #17 |
| `P22B-11` | Çocuk pipe yazma / stdin uçları `CreateProcessW` hemen sonrasında kapatılır | **PASS** | `windows_job.py:1341-1343`, Test #1, #12 |
| `P22B-12` | Minimal Emergency Stop entegrasyonu (pre-launch, pre-resume, mid-run, reset/bypass yok) | **PASS** | `windows_job.py:631-641`, `1453-1474`, Test #10, #13, #17, #18, #20 |
| `P22B-13` | `JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400` bitwise OR ile uygulanır | **PASS** | `windows_job.py:215`, `795-802`, Test #9, #11 |
| `P22B-14` | Mevcut 4 Job Object bayrağı (`ACTIVE_PROCESS`, `PROCESS_MEMORY`, `JOB_MEMORY`, `KILL_ON_JOB_CLOSE`) korunur | **PASS** | `windows_job.py:795-802`, Test #9, #11 |
| `P22B-15` | `SetInformationJobObject` dönüş değeri fail-closed kontrol edilir | **PASS** | `windows_job.py:810-820`, Test #9 |
| `P22B-16` | Gerçek Windows 11 `QueryInformationJobObject(ExtendedLimitInformation)` doğrulaması | **PASS** | `windows_job.py:839-854`, Test #11 (`0x00002708`) |
| `P22B-17` | Gerçek Windows 11 entegrasyon testleri geçiyor ve mock'lardan ayrı raporlandı | **PASS** | `3/3` `[WIN11_REAL_OS]` PASS + canlı probe (`delta=0` handle) |
| `P22B-18` | Phase 22A regresyonu dokunulmadan geçiyor | **PASS** | `28 passed in 0.21s` (`P22A_REG_EXIT=0`) |
| `P22B-19` | Tam çevrimdışı regresyon hatasız geçiyor | **PASS** | `429 passed, 11 skipped, 6 deselected, 0 failed` (`64.14s`) |
| `P22B-20` | Sırsız teşhisler (log/exception/test çıktısında ham sır veya komut argümanı yok) | **PASS** | `RAW_TOKEN_IN_FINAL_PYTEST=False`, Test #1 |

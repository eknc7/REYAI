# Phase 17.1B-3B — Bağımsız Denetim Bulguları İyileştirme Raporu

**Tarih:** 2026-12-02  
**Depo:** `M:\LocalAI\agent_system`  
**Branch:** `phase17.1-job-object`  
**HEAD:** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194` (değişmedi)  
**Referanslar:** `PHASE17_1B_3B_INDEPENDENT_SECURITY_AUDIT.md`, `PHASE17_1B_3B_RUNTIME_ACL_REPORT.md`  
**Kapsam:** Yalnızca `AUD-3B-01` .. `AUD-3B-05` bulgularının kapatılması (`3C` entegrasyonuna geçilmemiştir; artifact indirme veya üretim hash pinleme yapılmamıştır).

---

## 1. Özet Tablo

| Bulgu ID | Önem | Durum | Değiştirilen Konum (`windows_appcontainer.py`) | Doğrulayan Test(ler) |
|---|---|---|---|---|
| `AUD-3B-01` | **HIGH** | **RESOLVED** | `_resolve_managed_runtime_root` (`1178-1190`), `_execute_runtime_acl_mutation` (`1193-1226`), `grant_runtime_readonly_acl` (`1229-1254`), `revoke_runtime_readonly_acl` (`1257-1278`), `AppContainerRuntimeAclSession` (`1446-1522`) | `test_aud_3b_01_lease_enforced_concurrent_prune_race_and_rollback_order` + tüm `test_win_real_*` ACL testleri (`acquire_runtime_lease` içinde) |
| `AUD-3B-02` | **MEDIUM** | **RESOLVED** | `enumerate_active_appcontainer_sids` (`1281-1380`; özel olarak `1294-1302`) | `test_aud_3b_02_enumerate_active_appcontainer_sids_fail_closed_and_handle_cleanup` |
| `AUD-3B-03` | **MEDIUM** | **RESOLVED** | `_LOGGER` (`41`), `AppContainerRuntimeAclSession` (`1446-1522`) | `test_aud_3b_03_acl_session_exception_chaining_logging_and_workspace_conflict` |
| `AUD-3B-04` | **LOW** | **RESOLVED** | `_derive_appcontainer_sid_with_api` (`730-746`), `derive_appcontainer_sid` (`749-751`), `prune_orphaned_runtime_aces` (`1421-1424`) | `test_aud_3b_04_prune_uses_injected_api_for_profile_sid_and_handles_non_windows_unit` |
| `AUD-3B-05` | **LOW** | **RESOLVED** | `_validate_extra_path_entry` (`1710-1775`), `build_appcontainer_env` (`1778-1855`) | `test_aud_3b_05_build_appcontainer_env_blocks_unc_device_drive_relative_ads_and_preserves_local` |

---

## 2. Bulgu Bazlı Eski/Yeni Davranış ve Kod Kanıtları

### `AUD-3B-01` — Lease ve ACL Yaşam Döngüsü (`RESOLVED`)
- **Eski davranış:** `grant_runtime_readonly_acl` (`1171`) ve `revoke_runtime_readonly_acl` (`1204`) `validate_runtime_dir_path` kontrolünü `runtime_acl.lock` kilidini almadan önce çalıştırıyordu ve çağırıcının aktif runtime lease (`_ACTIVE_RUNTIME_LEASES` / `runtime.lock(SHARED)`) tutup tutmadığını kontrol etmiyordu. Bu durum `prune_*` işlemleriyle TOCTOU penceresi doğurabiliyordu.
- **Yeni davranış (`windows_appcontainer.py:1178-1278`):**
  - `_execute_runtime_acl_mutation` içinde önce yalnız kök yol çözümlenir (`_resolve_managed_runtime_root`), ardından katı kilit sırası korunarak (`runtime.lock -> runtime_acl.lock -> _RUNTIME_STATE_LOCK`) `runtime_acl.lock` + `_RUNTIME_STATE_LOCK` **içinde** `validate_runtime_dir_path(...)` yeniden çalıştırılır.
  - Varsayılan `require_active_lease=True` altında `runtime_staging._ACTIVE_RUNTIME_LEASES.get(valid_dir.name, 0) <= 0` ise `AppContainerAclError` ile fail-closed reddedilir.
  - `AppContainerRuntimeAclSession` (`1446-1522`) aynı `require_active_lease=True` zorunluluğunu korur; yalnız kendi eklediği ACE'yi (`self.acl_granted` True iken) geri alır ve mevcut diğer ACE'lere dokunmaz.
- **Test & gerçek çıktı:** `test_aud_3b_01_lease_enforced_concurrent_prune_race_and_rollback_order` (**PASSED**) — lease yokken `grant`/`revoke`/`Session` reddi, lease varken `prune_old_runtimes` / `prune_orphaned_runtime_aces` reddi ve süreç başlatma hatasında `ACL revoke -> lease release` sırası gerçek Windows ortamında doğrulandı; ayrıca `tests/test_phase17_1_runtime_acl.py` içindeki tüm gerçek Windows testleri `acquire_runtime_lease` içine alındı ve `13 passed in 4.42s` ile geçti.

### `AUD-3B-02` — `Process32FirstW` Fail-Closed ve Handle Temizliği (`RESOLVED`)
- **Eski davranış:** `enumerate_active_appcontainer_sids` (`1247-1251`), `Process32FirstW` `False` dönüp `err == 18` (`ERROR_NO_MORE_FILES`) verdiğinde `return frozenset()` dönerek bozuk/boş süreç anlık görüntüsünü sessizce geçerli sayabiliyordu.
- **Yeni davranış (`windows_appcontainer.py:1294-1302`):** `Process32FirstW == False` durumunda `err == 18` boş snapshot belirsizliğiyle `"Process32FirstW boş süreç listesi döndü (winerr=18); anlık görüntü tutarsız kabul edildi (fail-closed)."` ve diğer hata kodlarıyla `"Process32FirstW başarısız (winerr=...)"` olarak ayrıştırılıp **her ikisinde de fail-closed `AppContainerAclError`** fırlatılır. Tüm açık handle'lar (`snap`, `h_proc`, `h_tok`) `finally` bloklarında kapatılır.
- **Test & gerçek çıktı:** `test_aud_3b_02_enumerate_active_appcontainer_sids_fail_closed_and_handle_cleanup` (**PASSED**) — `CreateToolhelp32Snapshot` hatası, `Process32FirstW winerr=18`, `Process32FirstW winerr=5`, `Process32NextW winerr=87`, `OpenProcessToken winerr=1359` ve tüm `CloseHandle` çağrıları doğrulandı.

### `AUD-3B-03` — Session Cleanup Hata Raporlama ve Workspace Çakışma Doğrulaması (`RESOLVED`)
- **Eski davranış:** `AppContainerRuntimeAclSession.__exit__` gövde hatası (`exc_type is not None`) varken `revoke` başarısız olduğunda loglama/chaining notu olmadan hatayı gizliyordu; `__enter__` çakışma kontrolü ise `workspace` üzerinde raw/reparse/`.resolve()` doğrulaması uygulamıyordu.
- **Yeni davranış (`windows_appcontainer.py:41`, `1465-1522`):**
  - `_assert_workspace_runtime_separated` (`1465-1492`), `self.workspace` değerini `runtime_staging._validate_base_dir_input(..., check_ancestors=True)`, `_assert_not_reparse_node`, ve hem ham `normcase` hem `.resolve()` üzerinden `commonpath` denetimiyle kontrol eder.
  - `__exit__` (`1508-1522`) içinde `revoke` hatası oluşursa `self.cleanup_error` alanına `AppContainerAclError` kaydedilir ve `_LOGGER.error(...)` yazılır; `exc_type is None` ise doğrudan `cleanup_err from exc` fırlatılır, gövde istisnası varsa orijinal istisna korunup `exc_val.add_note(...)` eklenir.
- **Test & gerçek çıktı:** `test_aud_3b_03_acl_session_exception_chaining_logging_and_workspace_conflict` (**PASSED**) — normal cleanup, gövde hatası + başarılı/başarısız `revoke` (`__notes__` + `cleanup_error` + `caplog`), aynı dizin, case-insensitive eşdeğer (`str(rt_dir).upper()`) ve gerçek `mklink /J` junction çakışması doğrulandı.

### `AUD-3B-04` — Enjekte Edilen API Tutarlılığı (`RESOLVED`)
- **Eski davranış:** `prune_orphaned_runtime_aces(..., api=eff_api)` içinde `_ACTIVE_PROFILE_LEASES` için `derive_appcontainer_sid(prof_key)` çağrılıyor ve bu da `eff_api` yerine global `_require_windows()` çağırıyordu.
- **Yeni davranış (`windows_appcontainer.py:730-751`, `1421-1424`):** `_derive_appcontainer_sid_with_api(api, profile_name)` yardımcısı ayrıldı; `derive_appcontainer_sid` buradan `_require_windows()` ile çağırırken `prune_orphaned_runtime_aces` doğrudan `_derive_appcontainer_sid_with_api(eff_api, prof_key)` kullanır. Üretim davranışı değişmemiştir.
- **Test & gerçek çıktı:** `test_aud_3b_04_prune_uses_injected_api_for_profile_sid_and_handles_non_windows_unit` (**PASSED**) — `_is_windows() == False` altında mock `api` ile `DeriveAppContainerSidFromAppContainerName` başarısı/hatası ve `FreeSid` cleanup'ı kanıtlandı.

### `AUD-3B-05` — `extra_path_entries` UNC / Cihaz / Drive-Relative / ADS Engeli (`RESOLVED`)
- **Eski davranış:** `build_appcontainer_env` içindeki `extra_path_entries` kontrolü `Path(r"\\server\share").is_absolute() == True` nedeniyle UNC ve `\\?\` / `\\.\` cihaz yollarını reddetmiyordu.
- **Yeni davranış (`windows_appcontainer.py:1710-1855`):** `_validate_extra_path_entry`, ham girdide UNC/cihaz öneklerini (`\\...`, `//...`, `\\?\`, `\\.\`), kontrol karakterlerini, `;` ayırıcısını, sürücü-köklü olmayan/göreli/drive-relative (`C:foo`, `\foo`) yolları, ADS (`:`), `.`/`..` segmentlerini ve ham + `.resolve()` case-insensitive workspace çakışmasını reddeder; geçerli yerel mutlak yolları korur.
- **Test & gerçek çıktı:** `test_aud_3b_05_build_appcontainer_env_blocks_unc_device_drive_relative_ads_and_preserves_local` (**PASSED**).

---

## 3. Değişen Dosyalar ve Gerçek Test Sonuçları

- **Güncellenen dosyalar:**
  - `windows_appcontainer.py` (`1855` satır)
  - `tests/test_phase17_1_runtime_acl.py` (`825` satır, `13` test)
- **Yeni rapor:** `PHASE17_1B_3B_AUDIT_REMEDIATION_REPORT.md`
- **Git çalışma ağacı (`git status --short`):** `M tests/test_phase17_1_appcontainer_process.py`, `M windows_appcontainer.py`, önceki 3A/3B untracked dosyaları + bu rapor (`branch: phase17.1-job-object`, `HEAD: 7a0f10b4e09c77a277c489ec2e99f5074fcc8194`).

| Sıra | Komut | Kapsam | Gözlemlenen Gerçek Sonuç |
|---|---|---|---|
| **1** | `pytest M:\LocalAI\agent_system\tests\test_phase17_1_runtime_acl.py -p no:cacheprovider -v` | Yeni/güncel 3B ACL güvenlik testleri | **`13 passed in 4.42s`** |
| **2** | `pytest M:\LocalAI\agent_system\tests\test_phase17_1_runtime_staging.py -p no:cacheprovider -v` | 3A Runtime staging testleri | **`33 passed, 1 skipped in 2.84s`** |
| **3** | `pytest test_phase17_1_job_object.py appcontainer.py appcontainer_process.py runtime_staging.py runtime_acl.py -p no:cacheprovider -v` | Tüm Phase 17.1 paketi (`5` dosya) | **`100 passed, 1 skipped in 18.01s`** |
| **4** | `Set-Location M:\LocalAI\agent_system; pytest -p no:cacheprovider -v -m "not live"` | Tam offline regresyon | **`225 passed, 1 skipped, 6 deselected in 62.06s`** |
| **5** | `git -C M:\LocalAI\agent_system diff --check` | Boşluk / satır sonu kontrolü | **Exit code `0`** |

*(Tüm koşulardaki `1 skipped`: çevrimdışı CPython 3.13.15 + 6 wheel artifact'ları sağlanmadığı için bilinçli olarak atlanan `test_aud_3a_10_real_cpython_313_embeddable_integration_when_available` testidir.)*

---

## 4. Kalan Riskler ve 3C'ye Geçiş Önerisi

### Kalan Riskler
1. **Gerçek CPython 3.13.15 Artifact Pinleme ve Canlı Yürütme Henüz Yapılmadı:** `PRODUCTION_RUNTIME_SPEC` içindeki 7 SHA-256 alanı halen `None` olduğu için gerçek `python.exe -I -B -X utf8` + `pytest 9.2.0` AppContainer çalışması henüz fiilen kanıtlanmamıştır.
2. **Non-Admin Windows 11 Home TOCTOU / `OpenProcessToken` `ERROR_ACCESS_DENIED` Sınırı:** Standart kullanıcı oturumunda korunan 1 OS servisi `OpenProcessToken`'da `5` dönmektedir (aynı kullanıcının AppContainer çocukları sorunsuz taranır); `runtime.lock(EXCLUSIVE)` çapraz-süreç birincil kilidi olarak bu sınırı kapatır.

### 3C'ye Geçiş Önerisi: **`GO`** *(Tüm `AUD-3B-01` .. `AUD-3B-05` Bulguları `RESOLVED`)*
- Bağımsız 3B güvenlik denetimindeki **5 bulgunun tamamı (`1 HIGH`, `2 MEDIUM`, `2 LOW`)** kaynak kod ve hedefli/gerçek Windows testleriyle kanıtlı biçimde kapatılmıştır.
- **3C entegrasyon kodlamasına güvenle geçilebilir;** 3C'de `code_validator.py` / `windows_job.py` bağlanırken mutlaka `acquire_runtime_lease` (dış) → profil → `AppContainerRuntimeAclSession` → `run_in_appcontainer_job` → cleanup → lease bırakma sırası uygulanmalı ve konak `.venv` / `sys.executable` fallback'i kesinlikle olmamalıdır.

# Phase 17.1B-3B — Runtime ACL ve Ortam Sıkılaştırma Raporu

**Tarih:** 2026-12-02  
**Depo:** `M:\LocalAI\agent_system`  
**Branch:** `phase17.1-job-object`  
**Temel Commit (HEAD):** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194` (değişmedi)  
**Kapsam:** Yalnızca Phase 17.1B-3B Runtime `RX` ACL altyapısı, cross-process ACL kilitleme, `prune_orphaned_runtime_aces` (`TokenAppContainerSid`), `AppContainerRuntimeAclSession` ve `build_appcontainer_env` (`PYTHON*`/`PYTEST_*` yasağı + `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"`). *(3C uygulama entegrasyonuna geçilmemiştir; artifact indirme veya üretim hash tahmini yapılmamıştır.)*

---

## 1. Uygulanan Değişiklikler

### `windows_appcontainer.py` (`1702` satır)
1. **Dar `RX` Runtime ACL Modeli (`90`, `866-880`, `1110-1228`, `1391-1447`):**
   - `APPCONTAINER_RUNTIME_RX_MASK = 0x001200A9` (`READ_CONTROL | SYNCHRONIZE | FILE_READ_DATA | FILE_READ_EA | FILE_READ_ATTRIBUTES | FILE_EXECUTE`); yazma, silme, `WRITE_DAC` ve `WRITE_OWNER` bitleri içermez.
   - `validate_runtime_dir_path` (`1110-1139`): runtime dizininin doğrulanmış yönetilen `allowed_runtime_root` altında tek-seviye bulunduğunu ve tüm alt ağacının reparse point/NTFS junction içermediğini doğrular. Workspace (`%TEMP%`) yollarıyla tamamen ayrı kalır.
   - `grant_runtime_readonly_acl` (`1171-1201`), `revoke_runtime_readonly_acl` (`1204-1228`), `has_runtime_readonly_acl` (`1156-1168`), `snapshot_runtime_dacl_entries` (`1142-1153`):
     - `_FORBIDDEN_WELL_KNOWN_SIDS` (`S-1-15-2-1`, `S-1-15-2-2`) yasağını her çağrıda zorunlu kılar.
     - İdempotent davranır; eğer mevcut bir ACE ilgili SID'e `APPCONTAINER_RUNTIME_RX_MASK` dışında fazladan hak (ör. write biti) vermişse fail-closed `AppContainerAclError` fırlatır (`904-985`).
     - `AppContainerRuntimeAclSession` (`1391-1447`): runtime ve isteğe bağlı `workspace` yollarının `os.path.commonpath` ile çakışmadığını doğrular, girişte `RX` ACL verir, normal çıkışta veya istisna durumunda geri alır (rollback).
2. **Cross-Process Kilit ve Katı Kilit Sırası:**
   - Runtime ACL değişiklikleri (`grant_runtime_readonly_acl`, `revoke_runtime_readonly_acl`) adanmış `eff_root / runtime_acl.lock` (`LockFileEx(EXCLUSIVE, timeout=30.0s)`) ve `runtime_staging._RUNTIME_STATE_LOCK` altında serileştirilir; böylece `acquire_runtime_lease` tarafından tutulan `runtime.lock(SHARED)` ile çakışma/self-deadlock oluşmaz.
   - `prune_orphaned_runtime_aces` (`1330-1388`) kilitleri katı küresel sırada edinir:  
     **`runtime.lock (EXCLUSIVE | FAIL_IMMEDIATELY) → runtime_acl.lock (EXCLUSIVE | FAIL_IMMEDIATELY) → runtime_staging._RUNTIME_STATE_LOCK → _PROFILE_LIFECYCLE_LOCK`**.
3. **Canlı Süreç Doğrulamalı Yetim ACE Temizliği (`207-228`, `1231-1388`):**
   - `enumerate_active_appcontainer_sids` (`1231-1327`): Win32 `CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS)` + `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` + `OpenProcessToken(TOKEN_QUERY)` + `GetTokenInformation(TokenIsAppContainer=29)` + `GetTokenInformation(TokenAppContainerSid=31)` ile canlı AppContainer SID'lerini toplar. `ERROR_ACCESS_DENIED`/`ERROR_INVALID_PARAMETER` dışı süreç/tüm `GetTokenInformation` hatalarında fail-closed `AppContainerAclError` fırlatır.
   - `prune_orphaned_runtime_aces`: `_ACTIVE_RUNTIME_LEASES == 0` kontrolü yapar; `active_profile_sids`, `_ACTIVE_PROFILE_LEASES` türetilen SID'ler ve canlı süreçlerden okunan SID'leri korur; yalnızca yetim kalmış per-run `S-1-15-2-*` ACE'lerini kaldırır; kullanıcı, `SYSTEM`, `Administrators` ve sistem ACE'lerine dokunmaz.
4. **Ortam Sıkılaştırması (`107`, `1666-1699`):**
   - `build_appcontainer_env` varsayılanlarına `"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"` eklendi.
   - `_PROTECTED_APPCONTAINER_ENV_PREFIXES = ("PYTHON", "PYTEST_")` ile `extra_env` üzerinden gelen tüm `PYTHON*` ve `PYTEST_*` değişkenleri Windows case-insensitive biçimde `AppContainerAclError` ile reddedilir.
5. **Mevcut Workspace Yardımcıları ile Ortaklaşma (`813-1107`):**
   - `_snapshot_path_dacl`, `_grant_sid_access_on_path` ve `_revoke_sids_from_path` ortak iç yardımcıları çıkarılarak workspace ve runtime DACL kod tekrarı önlendi; `grant_workspace_acl` / `revoke_workspace_acl` davranışı korundu.

### Test Dosyaları
- `tests/test_phase17_1_appcontainer_process.py` (`606-649`): Tasarım `F-B3-08` / `N-B3-02` gereği `"pythonutf8": "0"` `extra_env` denemesi izinli listeden yasaklı listeye taşındı ve varsayılan `"PYTEST_DISABLE_PLUGIN_AUTOLOAD" == "1"` eklendi.
- `tests/test_phase17_1_runtime_acl.py` (`8` test — **6 gerçek Windows OS/AppContainer testi + 2 mock/unit fail-closed testi**).

---

## 2. Gerçek Test Sonuçları (Mock ve Gerçek Windows Açıkça Ayrı)

| Komut | Kapsam | Sonuç | Kanıt Niteliği |
|---|---|---|---|
| `pytest tests/test_phase17_1_runtime_acl.py -p no:cacheprovider -v` | 3B Runtime ACL paketi (`8` test) | **`8 passed in 4.67s`** | **6 `test_win_real_*`**: Gerçek Win32 AppContainer (`CapabilityCount=0`, Low IL), gerçek NTFS `RX` vs `UnauthorizedAccessException`/`Win32Exception`, çoklu OS süreci `runtime_acl.lock`, gerçek `TokenAppContainerSid` canlı süreç tespiti. **2 `test_mock_*`/`test_unit_*`**: Fail-closed hata sözleşmesi ve env reddi. |
| `pytest test_phase17_1_job_object.py appcontainer.py appcontainer_process.py runtime_staging.py runtime_acl.py -p no:cacheprovider -v` | Tüm Phase 17.1 güvenlik paketi (`5` dosya) | **`95 passed, 1 skipped in 19.52s`** | Phase 17.1 Job Object + AppContainer + 3A Staging + 3B Runtime ACL birlikte geçti (`1 skipped`: gerçek CPython 3.13.15 artifact yokluğu). |
| `pytest -p no:cacheprovider -v -m "not live"` (`M:\LocalAI\agent_system`) | Tam offline regresyon (`221` seçilen, `6` live hariç) | **`220 passed, 1 skipped, 6 deselected in 76.60s`** | Mevcut sistemde hiçbir regresyon yok (`1 skipped`: gerçek CPython 3.13.15 integration testi). |
| `git -C M:\LocalAI\agent_system diff --check` | Boşluk/satır sonu kontrolü | **Exit code `0`** | Temiz *(yalnız Git autocrlf bilgilendirme uyarısı)*. |

### `tests/test_phase17_1_runtime_acl.py` Test Dökümü
1. `test_win_real_runtime_rx_acl_read_ok_write_denied_and_workspace_write_ok` (**Gerçek Windows AppContainer**): `RX` (`0x001200A9`) izinli AppContainer süreci `rt_dir\probe.txt`'yi okudu, `rt_dir` içine yazma/değiştirme girişimlerinde `UnauthorizedAccessException` aldı, `%TEMP%` workspace'e yazabildi; `revoke_runtime_readonly_acl` sonrası başlangıç DACL'si birebir korundu.
2. `test_win_real_other_appcontainer_sid_cannot_access_runtime` (**Gerçek Windows AppContainer**): Yalnız Profil A'ya `RX` verildiğinde Profil B runtime dizinini okuyamadı (`Win32Exception` / `UnauthorizedAccessException`) ve yazamadı (`UnauthorizedAccessException`).
3. `test_win_real_runtime_acl_session_rollback_and_workspace_separation` (**Gerçek Windows NTFS**): `AppContainerRuntimeAclSession` çakışan `workspace`/`runtime_dir`'i reddetti, normal ve istisna çıkışlarında `RX` ACL'yi geri aldı.
4. `test_win_real_concurrent_multiprocess_runtime_acl_serialized` (**Gerçek Windows Çoklu OS Süreci**): 2 ayrı `subprocess.Popen` süreci `runtime_acl.lock` üzerinden aynı `runtime_dir` için eşzamanlı `grant`/`revoke` yaptı; DACL yarışı veya kayıp olmadan temiz bitti.
5. `test_win_real_prune_orphaned_runtime_aces_cleans_dead_sid_preserves_user_and_protected` (**Gerçek Windows NTFS**): Ölü SID kaldırılırken korunan SID ve kullanıcı/`SYSTEM` ACE'leri korundu.
6. `test_win_real_prune_preserves_live_appcontainer_process_sid` (**Gerçek Windows Canlı Süreç Token'ı**): Çalışan gerçek AppContainer süreci (`powershell.exe Start-Sleep`) `enumerate_active_appcontainer_sids()` (`TokenIsAppContainer` + `TokenAppContainerSid`) ile tespit edildi; `prune_orphaned_runtime_aces` yalnızca ölü SID'i temizleyip canlı sürecin SID'ini korudu.
7. `test_mock_and_unit_runtime_acl_fail_closed_boundaries` (**Mock / Unit**): `S-1-15-2-1`/`S-1-15-2-2` reddi, `runtime.lock` ve `_ACTIVE_RUNTIME_LEASES > 0` kilitleme reddi, `CreateToolhelp32Snapshot` ve `GetTokenInformation` hata yollarında fail-closed davranış ve fazla hak (`WRITE`) içeren ACE reddini doğrular *(OS garantisi yerine sözleşme testidir)*.
8. `test_unit_build_appcontainer_env_blocks_python_and_pytest_and_sets_autoload_disable` (**Unit**): `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` varsayılanını ve tüm `PYTHON*`/`PYTEST_*` `extra_env` anahtarlarının case-insensitive reddini doğrular.

---

## 3. Git Çalışma Ağacı Durumu

- **Branch:** `phase17.1-job-object` | **HEAD:** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`
- **Değiştirilen tracked dosyalar (`M`):** `windows_appcontainer.py`, `tests/test_phase17_1_appcontainer_process.py`
- **Yeni / untracked dosyalar (`??`):** `tests/test_phase17_1_runtime_acl.py`, `PHASE17_1B_3B_RUNTIME_ACL_REPORT.md` (ve önceki 3/3A belgeleri + `runtime_staging.py` + `test_phase17_1_runtime_staging.py`).
- Hiçbir Git commit/push/reset/checkout/stash işlemi yapılmamıştır.

---

## 4. Kalan Riskler

1. **Gerçek CPython 3.13.15 + 6 Pinned Wheel Henüz Sağlanmadı:** `PRODUCTION_RUNTIME_SPEC` içindeki SHA-256 alanları halen `None`; bu nedenle gerçek `python.exe -I -B -X utf8` ikilisinin AppContainer içinde `RX` ACL ile başlatılıp `pytest` çalıştırması henüz canlı doğrulanmamıştır (3A-Artifact + 3C kapsamında doğrulanacaktır).
2. **`OpenProcessToken` `ERROR_ACCESS_DENIED (5)` İstisnası:** Windows 11 Home'da standart kullanıcı altında korunan bir sistem/oturum hizmeti `OpenProcess` geçip `OpenProcessToken` çağrısında `ERROR_ACCESS_DENIED` döndüğü için (`open_ok=175, tok_denied=1` canlı gözlendi), `ERROR_ACCESS_DENIED` non-AppContainer/elevated süreç olarak atlanmaktadır; bu kullanıcının kendi başlattığı non-admin AppContainer çocuk süreçlerini etkilemez (canlı test `test_win_real_prune_preserves_live_appcontainer_process_sid` ile doğrulandı).
3. **3C Orkestrasyon Entegrasyonu Henüz Yapılmadı:** `code_validator.py` halen `[sys.executable, ...]` ve normal `run_in_job_object` yolunu kullanmaktadır; `runtime_staging` + `AppContainerRuntimeAclSession` + `run_in_appcontainer_job` birleşimi 3C aşamasında uygulanacaktır.

---

## 5. Phase 17.1B-3C'ye Geçiş Kararı

### Karar: **`GO` *(3B Tamamlandı — 3C Kodlama Entegrasyonuna Geçilebilir; Canlı Yürütme Doğrulaması 3A-Artifact Pinlemeye Tabidir)***

- **Gerekçe:** 3B kapsamında gereken tüm runtime `RX` ACL ilkeleri (`0x001200A9`), `runtime_acl.lock` cross-process serileştirmesi, katı kilit sırası, `TokenAppContainerSid` canlı süreç doğrulamalı fail-closed `prune_orphaned_runtime_aces`, `AppContainerRuntimeAclSession` rollback'i ve `build_appcontainer_env` `PYTHON*`/`PYTEST_*` sertleştirmesi uygulanmış ve hem **6 gerçek Windows AppContainer / NTFS / çoklu-süreç testi** hem **220 offline regresyon testi** ile doğrulanmıştır.
- **3C İçin Net Sınır:** 3C aşamasında `code_validator.py` / `windows_job.py` entegrasyonu yapılırken host `.venv` / `sys.executable` fallback'i kesinlikle kaldırılmalı ve `PRODUCTION_RUNTIME_SPEC` `None` iken fail-closed davranışı korunmalıdır; gerçek `python.exe -I -B -X utf8` canlı sandbox doğrulaması ise resmi CPython 3.13.15 + 6 wheel offline bundle sağlandığında çalıştırılacaktır.

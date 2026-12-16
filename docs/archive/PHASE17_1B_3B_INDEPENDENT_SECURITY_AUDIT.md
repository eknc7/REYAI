# Phase 17.1B-3B — Bağımsız Güvenlik Denetimi

**Tarih:** 2026-12-02  
**Depo:** `M:\LocalAI\agent_system`  
**Branch:** `phase17.1-job-object`  
**HEAD:** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`  
**Denetim Türü:** Salt-okunur (READ-ONLY) bağımsız güvenlik denetimi  
**Metodoloji:** Önceki uygulama raporundaki (`PHASE17_1B_3B_RUNTIME_ACL_REPORT.md`) `GO` kararı otomatik kabul edilmemiştir; tüm iddialar kaynak kod, kilit/yaşam döngüsü akışları, hata yolları ve test kanıtları üzerinden bağımsız olarak doğrulanmıştır.

---

## 1. Executive Summary

Phase 17.1B-3B kapsamında `windows_appcontainer.py` (`1702` satır) içine eklenen dar runtime `RX` ACL (`0x001200A9`), `runtime_acl.lock` serileştirmesi, `TokenIsAppContainer`/`TokenAppContainerSid` tabanlı `prune_orphaned_runtime_aces`, `AppContainerRuntimeAclSession` ve `build_appcontainer_env` (`PYTHON*`/`PYTEST_*` engeli + `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"`) uygulamaları incelenmiştir.

Temel güvenlik mimarisi sağlamdır:
- `APPCONTAINER_RUNTIME_RX_MASK = 0x001200A9` dosya ve dizinlerde yalnız okuma/listeleme/yürütme/traverse izinlerini verir; oluşturma, yazma, ekleme, silme, yeniden adlandırma ve `WRITE_DAC`/`WRITE_OWNER` bitlerinin tamamı kapalıdır.
- `_FORBIDDEN_WELL_KNOWN_SIDS` (`S-1-15-2-1`, `S-1-15-2-2`) her doğrulamada reddedilir.
- İki ayrı gerçek AppContainer profili (`Allowed` vs `Other`) ve çoklu OS süreci `runtime_acl.lock` çekişmesi canlı Windows 11 Home testleriyle doğrulanmıştır.
- Tüm modüllerde global kilit sırası (`runtime.lock` → `runtime_acl.lock` → `_RUNTIME_STATE_LOCK` → `_PROFILE_LIFECYCLE_LOCK`) tutarlıdır.

Bununla birlikte kaynak kod incelemesinde **1 HIGH (`AUD-3B-01`)**, **2 MEDIUM (`AUD-3B-02`, `AUD-3B-03`)** ve **2 LOW (`AUD-3B-04`, `AUD-3B-05`)** bulgu saptanmıştır. En kritik nokta, 3B ACL yardımcılarının henüz tek başına çağrıldığında `runtime.lock(SHARED)` lease'inin önceden alınmış olduğunu doğrulamaması ve `validate_runtime_dir_path` kontrolünü `runtime_acl.lock` dışında çalıştırmasıdır (`AUD-3B-01`).

**Nihai Denetim Kararı:** **`CONDITIONAL GO`** *(Aşağıdaki sınırlı koşullar karşılanarak Phase 17.1B-3C entegrasyonuna geçilebilir; üretim aktivasyonu ise ayrıca gerçek CPython 3.13.15 artifact doğrulamasına tabidir).*

---

## 2. İncelenen Dosyalar ve Fonksiyonlar

| Dosya | İncelenen Kapsam / Fonksiyonlar | Satır Sayısı |
|---|---|---|
| `windows_appcontainer.py` | Sabitler & yapılar (`APPCONTAINER_RUNTIME_RX_MASK`, `PROCESSENTRY32W`, `TOKEN_APPCONTAINER_INFORMATION`), `_get_win32_dlls`, `_AppContainerWin32API`, `validate_appcontainer_sid_string`, `validate_temp_workspace_path`, `_snapshot_path_dacl`, `_has_exact_readonly_ace`, `_grant_sid_access_on_path`, `_revoke_sids_from_path`, `validate_runtime_dir_path`, `snapshot_runtime_dacl_entries`, `has_runtime_readonly_acl`, `grant_runtime_readonly_acl`, `revoke_runtime_readonly_acl`, `enumerate_active_appcontainer_sids`, `prune_orphaned_runtime_aces`, `AppContainerRuntimeAclSession`, `AppContainerWorkspaceSandbox`, `build_appcontainer_env` | `1702` |
| `runtime_staging.py` | `_RuntimeFileLock`, `_validate_base_dir_input`, `_validate_managed_path`, `verify_staged_runtime`, `stage_runtime`, `acquire_runtime_lease`, `prune_old_runtimes`, `rollback_active_runtime`, `PRODUCTION_RUNTIME_SPEC` | `1509` |
| `windows_job.py` | `_validate_appcontainer_cwd`, `run_in_appcontainer_job` | `1104` |
| `tests/test_phase17_1_runtime_acl.py` | 8 test (`test_win_real_*`, `test_mock_*`, `test_unit_*`) | `536` |
| `tests/test_phase17_1_appcontainer_process.py` | `test_mock_profile_ownership_preserves_preexisting_profile`, `test_unit_build_appcontainer_env_hardening`, `test_win_real_*` | `1043` |
| `PHASE17_1B_3B_RUNTIME_ACL_REPORT.md` | 3B uygulama iddiaları ve test çıktıları | `102` |
| Tasarım & kapı dokümanları | `PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md`, `PHASE17_1B_3_FINAL_GO_GATE_REVIEW.md`, `PHASE17_1B_3A_FINAL_HARDENING_REPORT.md` | — |

---

## 3. Doğrulanan Güvenlik Kontrolleri

### Bölüm 1 — ACL Güvenlik Denetimi

1. **`APPCONTAINER_RUNTIME_RX_MASK = 0x001200A9` Bit Analizi (`windows_appcontainer.py:90`, `75-77`, `866-880`):**
   - `0x001200A9` değerinin Win32 ikili açılımı şudur:
     - `0x00100000` (`SYNCHRONIZE`)
     - `0x00020000` (`READ_CONTROL`)
     - `0x00000080` (`FILE_READ_ATTRIBUTES`)
     - `0x00000020` (**Dosyada:** `FILE_EXECUTE` | **Dizinde:** `FILE_TRAVERSE`)
     - `0x00000008` (`FILE_READ_EA`)
     - `0x00000001` (**Dosyada:** `FILE_READ_DATA` | **Dizinde:** `FILE_LIST_DIRECTORY`)
     - Toplam = `0x001200A9` (= Win32 `FILE_GENERIC_READ | FILE_GENERIC_EXECUTE` ile tam eşleşir, yazma ve silme haklarından arındırılmıştır).
   - **Kapalı olan tüm kritik bitler (`mask & ~0x001200A9 == 0`):**
     - `0x00000002` (`FILE_WRITE_DATA` / `FILE_ADD_FILE` — dosya yazma/ekleme/dizin altında yeni dosya açma YOK)
     - `0x00000004` (`FILE_APPEND_DATA` / `FILE_ADD_SUBDIRECTORY` — dosya sonuna ekleme/alt klasör açma YOK)
     - `0x00000010` (`FILE_WRITE_EA`), `0x00000100` (`FILE_WRITE_ATTRIBUTES`)
     - `0x00000040` (`FILE_DELETE_CHILD` — dizin içi silme YOK)
     - `0x00010000` (`DELETE` — silme veya taşıma/yeniden adlandırma YOK; NTFS'te rename için `DELETE` gerekir)
     - `0x00040000` (`WRITE_DAC`), `0x00080000` (`WRITE_OWNER`)
   - **Sonuç:** Runtime dosyaları okunabilir/çalıştırılabilir ve klasörler listelenebilir/traverse edilebilir; oluşturma, yazma, silme, yeniden adlandırma ve ACL/sahiplik değiştirme maske düzeyinde engellenmiştir (`_has_exact_readonly_ace` `866-880` ayrıca `mask & ~eff_mask != 0` ise reddeder).

2. **SID Hedeflemesi, Inheritance ve `_FORBIDDEN_WELL_KNOWN_SIDS` (`93-106`, `519-528`, `948-956`):**
   - `grant_runtime_readonly_acl` (`1183`), `revoke_runtime_readonly_acl` (`1216`) ve `AppContainerRuntimeAclSession` (`1404`) mutlaka `validate_appcontainer_sid_string(sid_str)` çağırır (`464-472` -> güncel satır `519-528`): yalnız `^S-1-15-2(?:-\d+){1,15}$` biçimini kabul eder ve `S-1-15-2-1` (`ALL APPLICATION PACKAGES`) ile `S-1-15-2-2` (`ALL RESTRICTED APPLICATION PACKAGES`) SID'lerini reddeder. Atlatılabilir bir alternatif giriş yolu yoktur.
   - `grfInheritance = INHERIT_FLAGS_RWX` (`OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE = 0x3`) ile ACE tüm alt klasörlere ve dosyalara kalıtılır.
   - Başka bir AppContainer SID'si `rt_dir` üzerinde ne ACE taşır ne de `S-1-15-2-1` açıktır; dolayısıyla başka AppContainer profili okuyamaz ve yazamaz (`test_win_real_other_appcontainer_sid_cannot_access_runtime` ile kanıtlanmıştır).

3. **Reparse Point ve ACL Koruma Sınırları (`1110-1139`, `904-1070`):**
   - `validate_runtime_dir_path` (`1110-1139`), `runtime_staging._validate_managed_path` + tek-seviye kontrolü (`valid_dir.parent == eff_root`) + `_assert_subtree_no_reparse_points` uygular (`AUD-3B-01`'de belirtilen kilit-dışı pencere hariç, reparse point/junction ile kapsam dışı ACL ataması engellenir).
   - `SetEntriesInAclW` mevcut DACL (`p_dacl`) üzerine yalnız ilgili SID için `GRANT_ACCESS` veya `REVOKE_ACCESS` uygular; `SYSTEM`, `Administrators` ve konak kullanıcı ACE kayıtları korunur (`test_win_real_runtime_rx_acl_...` ve `test_win_real_prune_orphaned_runtime_aces_...` `before_dacl == after_dacl` eşitliğiyle kanıtlıdır).

---

### Bölüm 2 — Kilit ve Yarış Koşulları

Kaynak koddan çıkarılan gerçek kilit edinme matrisi:

| Fonksiyon | Edindiği Kilit Sırası (Dıştan İçe) | Win32 Bayrak / Timeout |
|---|---|---|
| `runtime_staging.stage_runtime` (`1304-1305`) | `runtime.lock` (`EX`) → `_RUNTIME_STATE_LOCK` | `DEFAULT=30.0s`, `FILE_SHARE_READ\|WRITE` |
| `runtime_staging.acquire_runtime_lease` (`1388-1390`) | `runtime.lock` (`SH`) → `_RUNTIME_STATE_LOCK` | `DEFAULT=30.0s`, lease süresi boyunca açık |
| `runtime_staging.prune_old_runtimes` (`1429-1430`) | `runtime.lock` (`EX`) → `_RUNTIME_STATE_LOCK` | `LOCKFILE_FAIL_IMMEDIATELY` |
| `runtime_staging.rollback_active_runtime` (`1472-1473`) | `runtime.lock` (`EX`) → `_RUNTIME_STATE_LOCK` | `DEFAULT=30.0s` |
| `windows_appcontainer.grant_runtime_readonly_acl` (`1189-1192`) | `runtime_acl.lock` (`EX`) → `_RUNTIME_STATE_LOCK` | `30.0s`, `FILE_SHARE_READ\|WRITE` |
| `windows_appcontainer.revoke_runtime_readonly_acl` (`1222-1225`) | `runtime_acl.lock` (`EX`) → `_RUNTIME_STATE_LOCK` | `30.0s`, `FILE_SHARE_READ\|WRITE` |
| `windows_appcontainer.prune_orphaned_runtime_aces` (`1350-1357`) | `runtime.lock` (`EX`) → `runtime_acl.lock` (`EX`) → `_RUNTIME_STATE_LOCK` → `_PROFILE_LIFECYCLE_LOCK` | `LOCKFILE_FAIL_IMMEDIATELY` |
| `windows_appcontainer.create/derive/verify/delete_appcontainer_profile` | `_PROFILE_LIFECYCLE_LOCK` | In-process `RLock` |

- **Kilit Sırası & Deadlock Analizi:** Tüm yollar kesin olarak **`runtime.lock` < `runtime_acl.lock` < `_RUNTIME_STATE_LOCK` < `_PROFILE_LIFECYCLE_LOCK`** tam sırasını izler. Hiçbir fonksiyonda ters sıra yoktur; AB-BA deadlock mümkün değildir. `acquire_runtime_lease` (`runtime.lock(SH)`) tutarken `grant/revoke_runtime_readonly_acl` (`runtime_acl.lock(EX)`) çağrıldığında sıra korunur ve self-deadlock oluşmaz.
- **Starvation / Timeout:** `grant/revoke_runtime_readonly_acl` sınırlı `30.0s` polling kullanır (`runtime_staging._RuntimeFileLock:723-741`), hata ve çıkışta `_close_handle_quietly` + `UnlockFileEx` ile tutamaç kesin bırakılır (`743-763`). `prune_*` işlemleri `LOCKFILE_FAIL_IMMEDIATELY` kullandığı için çalışan süreçleri bloklamaz.
- **Çoklu Süreç ACL Eşzamanlılığı ve Snapshot/Restore Yarışı:** `grant_runtime_readonly_acl` ve `revoke_runtime_readonly_acl` içi `GetNamedSecurityInfoW` → `_read_dacl_entries` → `SetEntriesInAclW` → `SetNamedSecurityInfoW` okuma-değiştirme-yazma dizisinin tamamı `runtime_acl.lock(EXCLUSIVE)` + `_RUNTIME_STATE_LOCK` içinde çalıştığından, iki veya daha fazla Python OS sürecinin eşzamanlı ACL değişikliği yapması sırasında birbirinin ACE ekleme/silmesini ezmesi engellenir (`test_win_real_concurrent_multiprocess_runtime_acl_serialized` ile kanıtlanmıştır).

---

### Bölüm 3 — Lease ve Süreç Yaşam Döngüsü

1. **Tasarlanan 8 Adımlı Uçtan Uca Yaşam Döngüsü:**
   1. Runtime lease alınması (`acquire_runtime_lease`: `runtime.lock(SH)` + `_ACTIVE_RUNTIME_LEASES += 1` + `verify_staged_runtime`)
   2. AppContainer profil/SID oluşturulması (`_acquire_profile_lease` + `create_appcontainer_profile`)
   3. Runtime `RX` ACL verilmesi (`AppContainerRuntimeAclSession` / `grant_runtime_readonly_acl`)
   4. Sürecin `CREATE_SUSPENDED` → `AssignProcessToJobObject` → `ResumeThread` ile başlatılması (`windows_job.run_in_appcontainer_job`)
   5. Sürecin çalışması (`RX` runtime + `RWX` workspace)
   6. Sürecin sonlanması (`WaitForSingleObject` + pipe reader join + Job close)
   7. Runtime ACL kaldırılması ve profil silinmesi (`revoke_runtime_readonly_acl` → `delete_appcontainer_profile`)
   8. Runtime lease bırakılması (`_ACTIVE_RUNTIME_LEASES -= 1` + `runtime.lock(SH)` unlock)

2. **Doğrulanması Gereken Kritik Noktalar (ve Bulgu `AUD-3B-01`):**
   - **Mevcut Durum (3B Sınırı):** `windows_appcontainer.py` tek başına 3B primitiflerini sağlar; henüz 3C (`code_validator.py` / `windows_job.py`) birleştirmesi yapılmamıştır. Şu an `grant_runtime_readonly_acl` ve `AppContainerRuntimeAclSession` içinde çağırıcının `acquire_runtime_lease` tuttuğunu zorlayan teknik bir kontrol yoktur (`AUD-3B-01`).
   - **Somut Yarış Zaman Çizelgesi (Eğer `acquire_runtime_lease` olmadan `grant_runtime_readonly_acl` çağrılırsa):**
     ```text
     t0 (Süreç A): AppContainerRuntimeAclSession.__enter__() -> validate_runtime_dir_path(rt_dir) [kilit dışı!]
     t1 (Süreç B): prune_old_runtimes(rt_root) -> runtime.lock(EX) alır (lease yok!) -> rt_dir'i SİLER
     t2 (Süreç A): grant_runtime_readonly_acl -> runtime_acl.lock(EX) alır -> GetNamedSecurityInfoW(rt_dir) WinError 2 ile çöker
     -- veya --
     t0 (Süreç A): grant_runtime_readonly_acl(rt_dir, sid_A) başarır ve runtime_acl.lock'u bırakır (henüz süreç başlatılmadı!)
     t1 (Süreç B): prune_orphaned_runtime_aces(rt_dir) -> runtime.lock(EX) alır (lease yok!), enumerate_active_appcontainer_sids() sid_A'yı henüz göremez -> sid_A ACE'sini YETİM SANIP SİLER!
     t2 (Süreç A): CreateProcessW(AppContainer sid_A) python.exe'ye erişemez (0xC0000022 / Access Denied)
     ```
   - **Lease Doğru Tutulduğunda (3C Sözleşmesi):** `t0`'dan `t8`'e kadar `acquire_runtime_lease` (`runtime.lock(SHARED)` + `_ACTIVE_RUNTIME_LEASES >= 1`) açık kalır; bu yüzden `prune_old_runtimes` da `prune_orphaned_runtime_aces` da `runtime.lock(EXCLUSIVE | FAIL_IMMEDIATELY)` alamaz (`ERROR_LOCK_VIOLATION` ile hemen durur). **Dolayısıyla `prune_orphaned_runtime_aces` çalışırken aynı `runtime_root` altında lease'li yeni süreç başlatılamaz ve snapshot TOCTOU penceresi kapanır.**
   - **Çocuk Süreç veya Ebeveyn Süreç Çökmesi:**
     - *Çocuk süreç çökerse / timeout olursa:* Job Object `KILL_ON_JOB_CLOSE` tüm alt süreci öldürür; `AppContainerRuntimeAclSession.__exit__` ve `run_in_appcontainer_job finally` ACL + profil + lease temizliğini yapar.
     - *Ebeveyn Python süreci (`SIGKILL` / `TerminateProcess`) çökerse:* Windows çekirdeği ölen ebeveyne ait açık `runtime.lock(SHARED)` ve varsa `runtime_acl.lock` tutamaçlarını kapatır; Job Object (`KILL_ON_JOB_CLOSE`) açık çocuk süreci sonlandırır; geride kalabilecek yetim `S-1-15-2-*` ACE kayıtları sonraki `prune_orphaned_runtime_aces` çağrısında `TokenAppContainerSid` canlı süreç kontrolü geçtikten sonra temizlenir.

---

### Bölüm 4 — Canlı AppContainer Süreç Tespiti (`enumerate_active_appcontainer_sids`)

API bazlı inceleme (`windows_appcontainer.py:1231-1327`):

| Win32 API | Başarısızlıkta / Özel Durumda Davranışı | Değerlendirme |
|---|---|---|
| `CreateToolhelp32Snapshot(0x2, 0)` | `0` veya `INVALID_HANDLE_VALUE` → `AppContainerAclError` (`1238-1240`) | **Fail-closed**; `snap` `finally`'de kapanır (`1325`). |
| `Process32FirstW` | `False` ve `err != 18` → `AppContainerAclError`; **`err == 18` → boş `frozenset()` döner (`1246-1251`)** | **Kusurlu (`AUD-3B-02`)**: Çalışan OS'te `err==18` ile 0 süreç dönmesi belirsizliktir, fail-closed olmalı. |
| `Process32NextW` | `False` ve `err not in (0, 18)` → `AppContainerAclError` (`1319-1323`) | Doğru. |
| `OpenProcess(0x1000, False, pid)` | `ERROR_ACCESS_DENIED (5)` (SYSTEM/PPL) ve `ERROR_INVALID_PARAMETER (87)` (kapanmış PID) atlanır; diğer hatalar → `AppContainerAclError` (`1256-1262`) | Gerçek Windows 11 Home'da SYSTEM/PPL süreçleri için gerekli ve doğru; handle `finally`'de kapanır (`1317`). |
| `OpenProcessToken(h_proc, 0x0008)` | `ERROR_ACCESS_DENIED (5)` atlanır; diğer hatalar → `AppContainerAclError` (`1266-1271`) | Windows 11 Home'da 1 sistem/oturum servisi `OpenProcess` geçirip `OpenProcessToken`'da `5` dönüyor (empirik doğrulandı); aynı kullanıcının AppContainer çocukları açılabiliyor. |
| `GetTokenInformation(TokenIsAppContainer=29)` | `False` → **her hata kodunda** `AppContainerAclError` (`1276-1286`) | **Tam fail-closed**. |
| `GetTokenInformation(TokenAppContainerSid=31)` | `needed <= 0`, ikinci çağrı `False`, veya null `TokenAppContainer` → `AppContainerAclError` (`1288-1312`) | **Tam fail-closed**. |

- **32/64-bit & `PROCESSENTRY32W` Yapısı (`207-222`):** `ctypes.c_size_t` ile `th32DefaultHeapID` x64 uyumludur (`sizeof(PROCESSENTRY32W) == 568` bayt); `PROCESS_QUERY_LIMITED_INFORMATION` hem 32-bit WOW64 hem 64-bit süreçlerin token'ını sorunsuz okur.
- **PID Yeniden Kullanımı / Snapshot Tutarlılığı:** `CreateToolhelp32Snapshot` anlık snapshot alır; arada bir PID kapanıp aynı PID'e yeni AppContainer açılsaydı teorik kaçırma riski olabilirdi, **ancak** `prune_orphaned_runtime_aces` çalışırken `runtime.lock(EXCLUSIVE | FAIL_IMMEDIATELY)` ve `_ACTIVE_RUNTIME_LEASES == 0` tuttuğu için yeni bir AgentSystem sandbox AppContainer süreci zaten başlatılamaz. Mevcut tek açık nokta `AUD-3B-02`'dir.

---

### Bölüm 5 — Ortam Değişkenleri (`build_appcontainer_env`)

- **İnceleme (`windows_appcontainer.py:107-120`, `1605-1702`):**
  - `_PROTECTED_APPCONTAINER_ENV_PREFIXES = ("PYTHON", "PYTEST_")` (`107`) ve `upper_key = key.upper()` (`1689-1695`) üzerinden tüm `PYTHON*` (`PYTHONPATH`, `PYTHONHOME`, `PYTHONSTARTUP`, `PYTHONINSPECT`, `PYTHONUTF8`, `PYTHONDONTWRITEBYTECODE`) ve `PYTEST_*` (`PYTEST_PLUGINS`, `PYTEST_ADDOPTS`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD`, `PYTEST_DEBUG`) varyasyonları case-insensitive olarak `AppContainerAclError` ile reddedilir.
  - `"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"` varsayılan sözlüğe (`1679`) gömülüdür; `extra_env` üzerinden değiştirilemez (`1690-1695`).
  - `SYSTEMROOT`, `WINDIR`, `SYSTEMDRIVE`, `PATH`, `TEMP`, `TMP`, `LOCALAPPDATA`, `APPDATA`, `USERPROFILE` aynı şekilde case-insensitive kilitlidir (`canonical_by_upper` çift anahtarı önler).
  - `PATH` sırası `[%SYSTEMROOT%\System32, %SYSTEMROOT%, %SYSTEMROOT%\System32\WindowsPowerShell\v1.0]` + `extra_path_entries` biçimindedir (`1630-1664`); `workspace` ve alt klasörleri `PATH`'e giremez (`1654-1661`). Küçük sertleştirme notu `AUD-3B-05` altındadır.
  - Bu önlemler ve `python.exe -I -B -X utf8` birlikte ortam değişkeni üzerinden host Python veya workspace kod yükleme vektörünü kapatır.

---

## 4. Tespit Edilen Bulgular (`AUD-3B-01` .. `AUD-3B-05`)

### AUD-3B-01
- **Önem Derecesi:** `HIGH`
- **Dosya ve Satır Numarası:** `windows_appcontainer.py:1184-1200`, `1217-1226`, `1391-1447` (`grant_runtime_readonly_acl`, `revoke_runtime_readonly_acl`, `AppContainerRuntimeAclSession`)
- **Somut Saldırı veya Hata Senaryosu:**
  1. `grant_runtime_readonly_acl`, `validate_runtime_dir_path(runtime_dir, ...)` kontrolünü (`1184-1186`) `runtime_acl.lock` kilidini almadan **önce** çalıştırır; kilidi aldıktan sonra içeride dizinin hala reparse-free olduğunu veya var olduğunu yeniden doğrulamaz.
  2. Ne `grant_runtime_readonly_acl` ne de `AppContainerRuntimeAclSession`, çağırıcının `acquire_runtime_lease` (`runtime.lock(SHARED)` / `_ACTIVE_RUNTIME_LEASES[image_id] > 0`) edindiğini zorunlu kılar. 3C'de bir çağırıcı yanlışlıkla `grant_runtime_readonly_acl`'i lease dışında veya öncesinde çağırırsa `prune_old_runtimes` ya da `prune_orphaned_runtime_aces` araya girip imajı veya SID ACE'sini silebilir (Bölüm 3 zaman çizelgesi).
- **Etki:** Kilit dışı TOCTOU penceresi; yanlış çağrı sırasında runtime silinmesi veya ACE'nin süreç başlamadan silinmesi (`Access Denied` / kararsız sandbox davranışı).
- **Test Kanıtı:** `tests/test_phase17_1_runtime_acl.py` içinde `grant_runtime_readonly_acl` genellikle `acquire_runtime_lease` olmadan çağrılmıştır; bu yanlış kullanım sırası henüz test tarafından reddedilmemektedir.
- **Önerilen Düzeltme:** `grant_runtime_readonly_acl` ve `revoke_runtime_readonly_acl` içinde `_validate_managed_path` / reparse doğrulaması `runtime_acl.lock` **içinde** yinelenmelidir; ayrıca 3C orkestrasyonunda (ve isteğe bağlı `require_active_lease: bool = True` parametresiyle) runtime ACL işleminin mutlaka aktif `acquire_runtime_lease` içinde çalışması garanti altına alınmalıdır.

---

### AUD-3B-02
- **Önem Derecesi:** `MEDIUM`
- **Dosya ve Satır Numarası:** `windows_appcontainer.py:1246-1251` (`enumerate_active_appcontainer_sids`)
- **Somut Saldırı veya Hata Senaryosu:** `Process32FirstW` çağrısı `False` dönüp son hata `ERROR_NO_MORE_FILES (18)` verdiğinde fonksiyon `return frozenset()` dönmektedir (`1249-1251`). Gerçek bir Windows sisteminde en azından çağıran Python host süreci bulunduğu için süreç listesinin boş olması imkânsızdır; bu durum bozuk bir snapshot veya hatalı Win32 adaptörü anlamına gelir ve boş küme döndürmek tüm canlı AppContainer SID'lerinin korumasız kalıp "yetim" sayılarak silinmesine yol açabilir (gerçi `prune_orphaned_runtime_aces` üzerinde `runtime.lock(EXCLUSIVE)` birincil kilittir).
- **Etki:** Anormal/bozuk `Process32FirstW` sonucunda canlı süreç tespitinin fail-closed durmak yerine boş set dönmesi.
- **Test Kanıtı:** `test_mock_and_unit_runtime_acl_fail_closed_boundaries` yalnız `CreateToolhelp32Snapshot == INVALID_HANDLE_VALUE` ve `GetTokenInformation` hatasını test etmiş, `Process32FirstW == False` (`err=18`) durumunu test etmemiştir.
- **Önerilen Düzeltme:** `Process32FirstW` `False` döndüğünde `err` değerine bakılmaksızın her zaman fail-closed `AppContainerAclError` fırlatılmalıdır (mevcut Python süreci mutlaka listelenmelidir).

---

### AUD-3B-03
- **Önem Derecesi:** `MEDIUM`
- **Dosya ve Satır Numarası:** `windows_appcontainer.py:1414-1424`, `1433-1447` (`AppContainerRuntimeAclSession`)
- **Somut Saldırı veya Hata Senaryosu:**
  1. `__exit__` içinde (`1442-1445`), eğer `with` bloğunun gövdesinde zaten bir istisna oluşmuşsa (`exc_type is not None`) ve `revoke_runtime_readonly_acl` de başarısız olursa hata herhangi bir `logging` kaydı üretmeden sessizce bastırılır ve `self.acl_granted = False` yapılır; operatör/denetim izi runtime üzerinde artık kalmış `RX` ACE'yi göremez.
  2. `__enter__` içindeki çakışma kontrolü (`1414-1424`) `self.workspace` üzerinde `abspath` öncesi raw validation / `.resolve()` yapmaz; göreli veya junction içeren bir `workspace` argümanı `commonpath` kıyasını yanıltabilir (`windows_appcontainer.py:1416`).
- **Etki:** İstisna anında temizlenemeyen ACE'lerin loglanmadan kaybolması; `AppContainerRuntimeAclSession` çakışma kontrolünde zayıf yol karşılaştırması.
- **Test Kanıtı:** `test_win_real_runtime_acl_session_rollback_and_workspace_separation` normal/exception rollback ve `rt_dir / "sub"` çakışmasını test eder, ancak revoke başarısızlığı veya `workspace` junction çakışmasını test etmez.
- **Önerilen Düzeltme:** `__exit__` içinde `exc_type is not None` iken revoke başarısız olursa en azından `_LOGGER.warning(...)` yazılmalı; `__enter__` içinde `self.workspace` `resolve()` ve ham yol doğrulamasından geçirilmelidir.

---

### AUD-3B-04
- **Önem Derecesi:** `LOW`
- **Dosya ve Satır Numarası:** `windows_appcontainer.py:1367-1368` (`prune_orphaned_runtime_aces`)
- **Somut Saldırı veya Hata Senaryosu:** `prune_orphaned_runtime_aces(..., api=eff_api)` test veya özel adaptör üzerinden `eff_api` enjekte edilmişken `_ACTIVE_PROFILE_LEASES` için `derive_appcontainer_sid(prof_key)` çağırır; `derive_appcontainer_sid` ise `eff_api` yerine her zaman `_require_windows()` ile gerçek OS adaptörü oluşturur.
- **Etki:** Windows dışı veya enjekte edilmiş API bağlamlarında `_ACTIVE_PROFILE_LEASES` doluysa tutarsızlık/beklenmeyen `_require_windows()` çağrısı.
- **Test Kanıtı:** `test_mock_and_unit_runtime_acl_fail_closed_boundaries` çalışırken `_ACTIVE_PROFILE_LEASES` boş olduğu için bu satır hiç tetiklenmemiştir.
- **Önerilen Düzeltme:** İç `_derive_appcontainer_sid_with_api(eff_api, prof_key)` yardımcısına ayrılmalı ve enjekte edilen `eff_api` kullanılmalıdır.

---

### AUD-3B-05
- **Önem Derecesi:** `LOW`
- **Dosya ve Satır Numarası:** `windows_appcontainer.py:1636-1664` (`build_appcontainer_env`)
- **Somut Saldırı veya Hata Senaryosu:** `extra_path_entries` kontrolünde `Path(r"\\server\share\bin").is_absolute()` Windows'ta `True` döndüğü için UNC ağ yolları veya mevcut bir junction dizini `build_appcontainer_env` içinden reddedilmez. (Mevcut koruma: 3C çağırıcısı `extra_path_entries=[valid_runtime_dir]` için `validate_runtime_dir_path` çıktısını geçecektir).
- **Etki:** `build_appcontainer_env` doğrudan kontrolsüz girdilerle çağrılırsa `PATH` içine UNC/reparse yol eklenebilmesi.
- **Test Kanıtı:** `test_unit_build_appcontainer_env_hardening` göreceli yol, `..`, `;` ve workspace içini test eder, ancak UNC yolu (`\\server\share`) test etmez.
- **Önerilen Düzeltme:** `extra_path_entries` doğrulamasına `str(raw).startswith(("\\\\", "//"))` UNC reddi ve sürücü kökü (`C:\...`) zorunluluğu eklenmelidir.

---

## 5. Testlerin Kanıt Değeri ve Sınıflandırması

Mevcut testlerin (`tests/test_phase17_1_runtime_acl.py` + ilgili testler) bağımsız sınıflandırması:

| Test Adı | Sınıf | İddiayı Gerçekten Kanıtlıyor mu? |
|---|---|---|
| `test_win_real_runtime_rx_acl_read_ok_write_denied_and_workspace_write_ok` (`103-199`) | **Gerçek Windows OS + Gerçek AppContainer** | **EVET.** Sıfır-capability AppContainer içindeki gerçek PowerShell süreci `probe.txt`'yi okuyup (`ALLOW`), yeni dosya yazma ve `probe.txt` değiştirme denemelerinde NTFS `UnauthorizedAccessException` almış, `%TEMP%` workspace'e yazabilmiştir. |
| `test_win_real_other_appcontainer_sid_cannot_access_runtime` (`202-265`) | **Gerçek Windows OS + Gerçek AppContainer** | **EVET.** Yalnız Profil A'ya `RX` verilmişken Profil B içindeki AppContainer süreci okuyamamış (`Win32Exception`) ve yazamamıştır (`UnauthorizedAccessException`). |
| `test_win_real_runtime_acl_session_rollback_and_workspace_separation` (`268-294`) | **Gerçek Windows OS (NTFS ACL)** | **EVET.** Normal ve exception çıkışlarında `RX` ACL geri alımını gerçek NTFS DACL üzerinde kanıtlar (`AUD-3B-03` hariç). |
| `test_win_real_concurrent_multiprocess_runtime_acl_serialized` (`297-357`) | **Gerçek Windows OS + Çoklu OS Süreci (`subprocess.Popen`)** | **EVET.** İki ayrı Python OS süreci `runtime_acl.lock` üzerinden aynı runtime dizininde eşzamanlı `grant`/`revoke` yaparak veri kaybı olmadan tamamlanmıştır. |
| `test_win_real_prune_orphaned_runtime_aces_cleans_dead_sid_preserves_user_and_protected` (`360-384`) | **Gerçek Windows OS (NTFS ACL)** | **EVET.** Ölü AppContainer SID'ini temizleyip `active_profile_sids` ve kullanıcı/`SYSTEM` ACE'lerini koruduğunu gerçek DACL'de kanıtlar. |
| `test_win_real_prune_preserves_live_appcontainer_process_sid` (`387-446`) | **Gerçek Windows OS + Gerçek AppContainer + Canlı Süreç Token'ı** | **EVET.** Çalışan gerçek AppContainer süreci (`Start-Sleep`) varken `enumerate_active_appcontainer_sids()` canlı SID'i gerçekten bulmuş, `prune_orphaned_runtime_aces` yalnız `dead_sid`'i silip `live_sid`'i korumuştur. |
| `test_mock_and_unit_runtime_acl_fail_closed_boundaries` (`449-515`) | **Kısmen Gerçek (`S-1-15-2-1/2`, `runtime.lock`) + Mock (`MagicMock`, `_read_dacl_entries`)** | **Sözleşme Kanıtı.** `CreateToolhelp32Snapshot` ve `GetTokenInformation` hata yolları mock ile doğrulanmıştır *(OS garantisi olarak sunulmamalıdır)*. |
| `test_unit_build_appcontainer_env_blocks_python_and_pytest_and_sets_autoload_disable` (`518-536`) ve `test_unit_build_appcontainer_env_hardening` | **Unit Test** | **EVET (Kapsamında).** `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` varsayılanı ve `PYTHON*`/`PYTEST_*` case-insensitive reddini doğrular (`AUD-3B-05` UNC kenar durumu hariç). |
| `test_aud_3a_10_real_cpython_313_embeddable_integration_when_available` (`tests/test_phase17_1_runtime_staging.py:999-1019`) | **Atlanan Test (`SKIPPED`)** | **KANIT YOK.** Gerçek CPython 3.13.15 + 6 wheel henüz temin edilmediği için atlanmaktadır. |

**Özel İddia Doğrulaması:**
- *İkinci AppContainer SID'si erişemiyor:* **Kanıtlandı** (gerçek AppContainer).
- *İlk SID okuyabiliyor ama değiştiremiyor:* **Kanıtlandı** (gerçek AppContainer).
- *Çoklu OS süreci ACL kilidini doğru kullanıyor:* **Kanıtlandı** (gerçek 2 OS süreci).
- *Canlı süreç SID'si temizlenmiyor / ölü SID temizleniyor:* **Kanıtlandı** (gerçek çalışan AppContainer token taraması + gerçek NTFS DACL).
- *Hata durumlarında fail-closed:* **Sözleşme düzeyinde kanıtlandı** (`CreateToolhelp32Snapshot`, `GetTokenInformation`, `runtime.lock`, `_ACTIVE_RUNTIME_LEASES > 0`); yalnız `Process32FirstW` boş snapshot (`AUD-3B-02`) eksiktir.

---

## 6. Düzeltilmesi Gerekenler, Kalan Riskler ve 3C Geçiş Kararı

### Düzeltilmesi Gerekenler
1. **[Zorunlu — `AUD-3B-01`]:** `grant_runtime_readonly_acl` ve `revoke_runtime_readonly_acl` içinde yol + reparse doğrulaması `runtime_acl.lock` kilidi **içinde** yinelenmeli; ayrıca 3C orkestrasyonunda (ve mümkünse aktif lease zorunluluğu parametresiyle) her runtime ACL işleminin `acquire_runtime_lease` (`runtime.lock(SHARED)`) içinde yapılması güvenceye alınmalıdır.
2. **[Zorunlu — `AUD-3B-02`]:** `enumerate_active_appcontainer_sids` içinde `Process32FirstW == False` durumunda `err == 18` dahi olsa fail-closed `AppContainerAclError` fırlatılmalıdır.
3. **[Önerilen — `AUD-3B-03`, `AUD-3B-04`, `AUD-3B-05`]:** `AppContainerRuntimeAclSession.__exit__` istisna sırasında ACL geri alma hatasını loglamalı, `workspace` çakışma kontrolü ham doğrulama/`resolve()` kullanmalı, `prune_orphaned_runtime_aces` enjekte edilen `eff_api`'yi profile derivation'a taşımalı ve `build_appcontainer_env` `extra_path_entries`'de UNC yollarını reddetmelidir.

### Kalan Riskler
1. **Gerçek CPython 3.13.15 + 6 Wheel Entegrasyonu Henüz Kanıtlanmadı:** Tüm 3B gerçek AppContainer testleri `cmd.exe` ve `powershell.exe` ile yapılmıştır; gerçek CPython 3.13.15 `python.exe -I -B -X utf8` ikilisinin AppContainer `RX` ACL altında `python313.dll`, `*.pyd`, `python313.zip` ve `pytest 9.2.0` çalıştırması henüz fiilen doğrulanmamıştır.
2. **`OpenProcessToken` `ERROR_ACCESS_DENIED (5)` İstisnası:** Windows 11 Home'da 1 sistem/oturum süreci için geçerli olan bu atlama, standart kullanıcının kendi AppContainer çocuklarını etkilemese de, başka/yüksek ayrıcalıklı bir süreçte beklenmedik token okuma reddi gelirse `runtime.lock(EXCLUSIVE)` korumasına güvenmektedir.
3. **Non-Admin Windows 11 Home TOCTOU Sınırı:** Aynı standart kullanıcı oturumundaki dış bir konak sürecin dosya/manifest değiştirme olasılığı işletim sistemi sahiplik modelinin doğal sınırıdır.

### Nihai Karar: **`CONDITIONAL GO`**

**Gerekçe:** 3B Runtime `RX` ACL uygulaması mimari olarak güçlüdür; bit maskesi (`0x001200A9`), `_FORBIDDEN_WELL_KNOWN_SIDS` engeli, global kilit sırası (`runtime.lock -> runtime_acl.lock -> _RUNTIME_STATE_LOCK -> _PROFILE_LIFECYCLE_LOCK`), çoklu OS süreci ACL serileştirmesi, `TokenAppContainerSid` canlı süreç tespiti ve `build_appcontainer_env` env engelleri gerçek Windows kanıtlarıyla çalışmaktadır. Ancak aşağıdaki sınırlı koşullar karşılanarak **Phase 17.1B-3C entegrasyonuna geçilebilir**:

1. **`AUD-3B-01` Kapatılması:** 3C akışı mutlaka `acquire_runtime_lease` → `AppContainerRuntimeAclSession` → `run_in_appcontainer_job` → rollback → lease bırakma sırasını uygulamalı ve `grant/revoke_runtime_readonly_acl` kilit içi yol/reparse yeniden doğrulaması eklenmelidir.
2. **`AUD-3B-02` ve `AUD-3B-03` Kapatılması:** `Process32FirstW == False` fail-closed düzeltmesi ve `AppContainerRuntimeAclSession.__exit__` hata loglaması/workspace doğrulaması uygulanmalıdır (`AUD-3B-04`/`05` dahil).
3. **Gerçek CPython 3.13.15 Canlı Yürütme Şartı:** 3C kodlaması host `.venv` fallback'i olmadan fail-closed bağlanmalı; canlı çalışma ve üretim onayı ise resmi `python-3.13.15-embed-amd64.zip` + 6 wheel çevrimdışı temin edilip `PRODUCTION_RUNTIME_SPEC` pinlendikten sonra gerçek AppContainer Python yürütmesiyle tamamlanmalıdır.

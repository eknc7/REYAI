# Phase 17.1B-3B — Final Verification Before 3C

**Tarih:** 2026-12-02  
**Depo:** `M:\LocalAI\agent_system`  
**Branch / HEAD:** `phase17.1-job-object` / `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`  
**Kapsam:** 3C öncesi bağımsız son doğrulama (kod, test ve Git durumu değiştirilmeden hazırlanmıştır).

---

## 1. Git Tutarlılığı

### Ham Komut Çıktıları

- **`git rev-parse --show-toplevel`**
  ```text
  M:/LocalAI/agent_system
  ```
- **`git rev-parse HEAD`**
  ```text
  7a0f10b4e09c77a277c489ec2e99f5074fcc8194
  ```
- **`git branch --show-current`**
  ```text
  phase17.1-job-object
  ```
- **`git status --short`** *(bu rapor oluşturulmadan önce)*
  ```text
   M tests/test_phase17_1_appcontainer_process.py
   M windows_appcontainer.py
  ?? PHASE17_1B_3A_FINAL_HARDENING_REPORT.md
  ?? PHASE17_1B_3A_FINAL_INDEPENDENT_REVIEW.md
  ?? PHASE17_1B_3A_INDEPENDENT_CODE_AUDIT.md
  ?? PHASE17_1B_3A_REMEDIATION_REPORT.md
  ?? PHASE17_1B_3B_AUDIT_REMEDIATION_REPORT.md
  ?? PHASE17_1B_3B_INDEPENDENT_SECURITY_AUDIT.md
  ?? PHASE17_1B_3B_RUNTIME_ACL_REPORT.md
  ?? PHASE17_1B_3_FINAL_GO_GATE_REVIEW.md
  ?? PHASE17_1B_3_INDEPENDENT_SECURITY_AUDIT.md
  ?? PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md
  ?? PHASE17_1B_3_SECOND_INDEPENDENT_AUDIT.md
  ?? runtime_staging.py
  ?? tests/test_phase17_1_runtime_acl.py
  ?? tests/test_phase17_1_runtime_staging.py
  ```
- **`git diff --stat`**
  ```text
   tests/test_phase17_1_appcontainer_process.py |  15 +-
   windows_appcontainer.py                      | 820 +++++++++++++++++++++++----
   2 files changed, 730 insertions(+), 105 deletions(-)
  ```
- **`git diff -- windows_appcontainer.py`**
  ```text
  --stat:
   windows_appcontainer.py | 820 ++++++++++++++++++++++++++++++++++++++++++------
   1 file changed, 719 insertions(+), 101 deletions(-)
  Toplam hunk (@@) sayısı: 24
  Toplam diff satır sayısı: 1045
  ```
  İlk diff bloğu (özet):
  ```diff
  diff --git a/windows_appcontainer.py b/windows_appcontainer.py
  index 588be02..883dff4 100644
  --- a/windows_appcontainer.py
  +++ b/windows_appcontainer.py
  @@ -25,6 +25,7 @@ from __future__ import annotations
   
   import ctypes
   import ctypes.wintypes as wt
  +import logging
   import os
   import re
   import tempfile
  @@ -38,6 +39,8 @@ if os.name == "nt":
   else:  # pragma: no cover - Windows dışı ortamlar için
       winreg = None  # type: ignore[assignment]
   
  +_LOGGER = logging.getLogger(__name__)
  ```
- **`git diff -- tests/test_phase17_1_runtime_acl.py`**
  ```text
  (boş çıktı)
  ```
  *(Dosya `??` untracked olduğu için `HEAD` ile karşılaştırılacak takip edilen bir diff üretmez.)*
- **`git log -1 --oneline`**
  ```text
  7a0f10b feat(sandbox): complete Phase 17.1 Windows Job Object and AppContainer process isolation
  ```
- **`git worktree list`**
  ```text
  M:/LocalAI/agent_system 7a0f10b [phase17.1-job-object]
  ```

### Neden Önceki Özette "Temiz" Denildi ve Gerçek Durum Nedir?

- Önceki yanıttaki *"`git status --short` temiz"* ifadesi **yanlıştır / yanıltıcıdır**.
- `git diff --check` komutu yalnızca trailing whitespace / CRLF-conflict marker kontrolü yaptığı için `exit code 0` döndürmüştür; çalışma ağacı temiz değildir.
- Gerçek çalışma ağacı (`phase17.1-job-object`, `HEAD = 7a0f10b`):
  - **2 takip edilen dosya değiştirilmiş (`M`):** `windows_appcontainer.py` (`+719 / -101`) ve `tests/test_phase17_1_appcontainer_process.py` (`15 +-`).
  - **14 untracked (`??`) dosya:** Phase 17.1B-3A/3B tasarım, güvenlik denetim/iyileştirme raporları, `runtime_staging.py`, `tests/test_phase17_1_runtime_staging.py` ve `tests/test_phase17_1_runtime_acl.py` (bu rapor eklenince 15 untracked dosya olur).
- **Başka worktree, gizli commit veya farklı dosya yolu ihtimali:** `git worktree list` yalnızca tek worktree (`M:/LocalAI/agent_system`, `[phase17.1-job-object]`, `7a0f10b`) göstermektedir. Bütün Phase 17.1B-3A/3B değişiklikleri commit edilmeden bu tek çalışma ağacında (`working tree`) bulunmaktadır; ek commit atılmamıştır.

---

## 2. Lease Güvenliği

İncelenen fonksiyonlar ve satır aralıkları:
- `_resolve_managed_runtime_root` — `windows_appcontainer.py:1178-1190`
- `_execute_runtime_acl_mutation` — `windows_appcontainer.py:1193-1226`
- `acquire_runtime_lease` — `runtime_staging.py:1372-1405` *(Not: `release_runtime_lease` adında ayrı bir public/helper fonksiyon yoktur; lease serbest bırakma yalnızca `acquire_runtime_lease` context manager'ının `finally:` bloğunda `1400-1405` satırlarında yapılır.)*
- `AppContainerRuntimeAclSession` — `windows_appcontainer.py:1446-1553`

### 6 Soruya Kanıtlı Doğrulama

1. **Lease kontrolü process-local mı?**
   - **Kısmen evet:** `_ACTIVE_RUNTIME_LEASES: dict[str, int]` (`runtime_staging.py:186`) ve `_RUNTIME_STATE_LOCK = threading.RLock()` (`runtime_staging.py:185`) süreç-içi (process-local) refcount tutar.
   - `_execute_runtime_acl_mutation` (`windows_appcontainer.py:1218-1223`), varsayılan `require_active_lease=True` altında `runtime_staging._ACTIVE_RUNTIME_LEASES.get(valid_dir.name, 0) <= 0` ise `AppContainerAclError` fırlatır.
   - Bu kontrol sürecin *kendi içinden* lease almadan `grant_runtime_readonly_acl` / `revoke_runtime_readonly_acl` çağrılmasını önler; başka bir sürecin `_ACTIVE_RUNTIME_LEASES` sözlüğünü doğrudan görmez. Ancak process-local refcount **tek başına değil**, süreçler arası Windows dosya kilidiyle eşleştirilmiştir.

2. **Cross-process güvence hangi kilitle sağlanıyor?**
   - İki dosya kilidi (`_RuntimeFileLock`, `runtime_staging.py:680-764`, Win32 `CreateFileW` + `LockFileEx` / `UnlockFileEx`) kullanılır:
     - `runtime.lock` (`eff_root / "runtime.lock"`): `acquire_runtime_lease` bunu `exclusive=False` (**SHARED**) olarak tutar (`runtime_staging.py:1393`); `stage_runtime` (`1309`), `prune_old_runtimes` (`1434`), `rollback_active_runtime` (`1495`) ve `prune_orphaned_runtime_aces` (`windows_appcontainer.py:1403-1405`) bunu `exclusive=True` (**EXCLUSIVE**) ister.
     - `runtime_acl.lock` (`eff_root / "runtime_acl.lock"`): `_execute_runtime_acl_mutation` (`windows_appcontainer.py:1211-1213`) ve `prune_orphaned_runtime_aces` (`windows_appcontainer.py:1406-1408`) bunu `exclusive=True` olarak alır; böylece birden fazla sürecin `GetNamedSecurityInfoW -> SetEntriesInAclW -> SetNamedSecurityInfoW` RMW ACL dizisi birbirinin üzerine yazmadan serileştirilir.

3. **Bir süreç lease alırken başka süreç prune yapabilir mi?**
   - **Hayır (ikisi de fail-closed engellenir):**
     - `acquire_runtime_lease` aktifken `runtime.lock` üzerinde OS çekirdeğinde **SHARED** `LockFileEx` tutar.
     - `prune_old_runtimes` (`runtime_staging.py:1434`) ve `prune_orphaned_runtime_aces` (`windows_appcontainer.py:1403-1408`), `runtime.lock` (ve ACL prune için ayrıca `runtime_acl.lock`) üzerinde `exclusive=True, fail_immediately=True` ister.
     - Win32 çekirdeği SHARED ve EXCLUSIVE aralığın çakışmasına izin vermez; `LockFileEx` anında `ERROR_LOCK_VIOLATION` döner ve prune çağrısı hata fırlatır.

4. **Lease yanlış thread veya süreç tarafından bırakılabilir mi?**
   - **Süreçler arası hayır; süreç içi normal kullanımda hayır, ancak API gereği explicit `release_runtime_lease` bulunmamaktadır:**
     - **Süreçler arası:** Başka bir süreç, ilk sürecin elindeki kernel `runtime.lock` handle'ını açamaz/çözemez; yalnızca tutan sürecin `UnlockFileEx` + `CloseHandle` çağrısı veya o sürecin sonlanması OS tarafından kilidi bırakır.
     - **Süreç içi:** Ayrı bir `release_runtime_lease(image_id)` fonksiyonu yoktur; refcount azaltımı `acquire_runtime_lease` generator context manager'ının `finally:` bloğunda (`1400-1405`) yapılır ve `with acquire_runtime_lease(...):` çıkışına bağlıdır. *(Tek teknik dikkat noktası: `runtime_staging._ACTIVE_RUNTIME_LEASES` aynı Python süreci içindeki tüm thread'ler arasında paylaşılan bir `dict[str, int]`'tir; bir thread context manager'dan çıkmadan tutuyorsa refcount `>= 1` kalır, ama kötü niyetli/hatalı iç kod `ctx.__exit__()`'i erken çağırırsa veya `_ACTIVE_RUNTIME_LEASES` dict'ini doğrudan silerse sayaç düşebilir.)*

5. **Süreç çökerse lease ve ACL nasıl ele alınıyor?**
   - **Lease:** Host süreç `SIGKILL` / `TerminateProcess` / ani çöküşle kapanırsa bellek içi `_ACTIVE_RUNTIME_LEASES` zaten yok olur ve Windows çekirdeği süreç handle tablosunu kapatarak `runtime.lock` / `runtime_acl.lock` üzerindeki tüm `LockFileEx` kilitlerini otomatik serbest bırakır.
   - **ACL:** Çöküş `revoke_runtime_readonly_acl` çalışmadan önce olduysa hedef runtime dizininin DACL'inde o AppContainer SID'e ait `S-1-15-2-*` RX ACE'si kalır. Sonraki bakımda (veya aktif lease/canlı süreç kalmadığında) `prune_orphaned_runtime_aces(...)`:
     1. `runtime.lock` + `runtime_acl.lock` (exclusive, fail-immediately) alır,
     2. `_ACTIVE_RUNTIME_LEASES` toplamının `0` olduğunu doğrular,
     3. `enumerate_active_appcontainer_sids` (`CreateToolhelp32Snapshot` + `TokenIsAppContainer` + `TokenAppContainerSid`) ile çalışan AppContainer süreçlerini toplar,
     4. Canlı süreçlere, `_ACTIVE_PROFILE_LEASES`'e veya `active_profile_sids`'e ait olmayan yetim `S-1-15-2-*` ACE'lerini `REVOKE_ACCESS` ile temizler.

6. **Grant/revoke çağrılarında kilit sırası korunuyor mu?**
   - **Evet, strict order korunur (`runtime.lock -> runtime_acl.lock -> _RUNTIME_STATE_LOCK -> _PROFILE_LIFECYCLE_LOCK`):**
     - Tipik çağrı (`with acquire_runtime_lease(...):` içinde `with AppContainerRuntimeAclSession(...):`):
       1. `acquire_runtime_lease` -> `runtime.lock` (SHARED)
       2. `grant_runtime_readonly_acl` / `revoke_runtime_readonly_acl` -> `_execute_runtime_acl_mutation` -> `runtime_acl.lock` (EXCLUSIVE) -> `_RUNTIME_STATE_LOCK`
     - `prune_orphaned_runtime_aces`:
       1. `runtime.lock` (EXCLUSIVE) -> `runtime_acl.lock` (EXCLUSIVE) -> `_RUNTIME_STATE_LOCK` -> `_PROFILE_LIFECYCLE_LOCK`
     - `stage_runtime` / `prune_old_runtimes` / `rollback_active_runtime`:
       1. `runtime.lock` (EXCLUSIVE) -> `_RUNTIME_STATE_LOCK`
     - `AppContainerRuntimeAclSession.__enter__` / `__exit__`: Kendi `runtime_acl.lock` veya `runtime.lock` sırasını tersine çeviren hiçbir dış kilit almaz; `valid_dir` kontrolünü ön-doğrulama sonrası `_execute_runtime_acl_mutation` içinde kilitle beraber yeniden çalıştırır (`1215-1217`).
     - `_resolve_managed_runtime_root` (`1178-1190`) kilit öncesi yalnızca `allowed_runtime_root` temel kök dizinini doğrular; `valid_dir` (alt dizin varlığı + reparse kontrolü) kilit içindeyken doğrulanır.

### Somut Yarış Zaman Çizelgesi (2 Süreç: Host P1 Çalıştırıcı vs. Bakım/Prune P2)

```text
T0: P1 -> acquire_runtime_lease(rt_dir)
          └─ runtime.lock üzerinde LockFileEx(SHARED) alır, P1._ACTIVE_RUNTIME_LEASES[img]=1, verify_staged_runtime OK.
T1: P2 -> prune_old_runtimes(rt_root) veya prune_orphaned_runtime_aces(rt_dir) çağırır
          └─ runtime.lock üzerinde LockFileEx(EXCLUSIVE | FAIL_IMMEDIATELY) ister
          └─ OS çekirdeği P1'in SHARED kilidi nedeniyle ERROR_LOCK_VIOLATION döner -> P2 fail-closed reddedilir.
T2: P1 -> AppContainerRuntimeAclSession.__enter__() -> grant_runtime_readonly_acl(rt_dir, sid_1)
          └─ runtime_acl.lock(EXCLUSIVE) -> _RUNTIME_STATE_LOCK -> validate_runtime_dir_path -> lease=1 OK -> GRANT_ACCESS(0x001200A9) -> runtime_acl.lock bırakılır.
T3: P3 (başka aktif host, lease'i var) -> grant_runtime_readonly_acl(rt_dir, sid_3)
          └─ P1'in GRANT işlemiyle aynı anda gelirse runtime_acl.lock(EXCLUSIVE) ile sıraya girer; birbirinin ACE'sini ezmez.
T4: P1 (normal çıkış veya alt süreç hatası) -> AppContainerRuntimeAclSession.__exit__()
          └─ revoke_runtime_readonly_acl(rt_dir, sid_1) -> runtime_acl.lock(EXCLUSIVE) -> REVOKE_ACCESS(sid_1) -> runtime_acl.lock bırakılır.
          └─ Sonra acquire_runtime_lease __exit__() -> P1._ACTIVE_RUNTIME_LEASES[img] -> 0 -> runtime.lock(SHARED) bırakılır.
T5 (Alternatif Çöküş Senaryosu): P1 T2/T3 arasında ani sonlanırsa (TerminateProcess)
          └─ OS P1'in runtime.lock(SHARED) ve varsa runtime_acl.lock(EXCLUSIVE) handle'larını düşürür.
          └─ P2 -> prune_orphaned_runtime_aces(rt_dir) artık kilidi alabilir; canlı süreç taraması sid_1'i görmezse sid_1 ACE'sini temizler.
```

**Test kanıtları:**
- `test_aud_3a_10_real_windows_multiprocess_lockfileex_and_crash_release` (`tests/test_phase17_1_runtime_staging.py:884-940`) — Ayrı OS alt süreci `acquire_runtime_lease` tutarken `prune_old_runtimes` (`LockFileEx`), `stage_runtime` (timeout) ve `os.unlink(runtime.lock)` reddedilir; `proc.kill()` sonrası prune başarır.
- `test_win_real_concurrent_multiprocess_runtime_acl_serialized` (`tests/test_phase17_1_runtime_acl.py:309-370`) — 2 ayrı OS alt süreci barrier üzerinde eşzamanlı `acquire_runtime_lease` + `grant`/`has`/`revoke` döngüleri çalıştırıp ikisi de temiz çıkar.
- `test_aud_3b_01_lease_enforced_concurrent_prune_race_and_rollback_order` (`tests/test_phase17_1_runtime_acl.py:560-617`) — Lease yokken ret, lease varken `prune_old_runtimes` + `prune_orphaned_runtime_aces` reddi, başlatma hatasında `ACL revoke -> lease release` sırası.

---

## 3. ACL Cleanup ve Rollback

İncelenen fonksiyonlar (`windows_appcontainer.py`):
- `snapshot_runtime_dacl_entries` (`1149-1160`)
- `grant_runtime_readonly_acl` (`1229-1254`) ve `_grant_sid_access_on_path` (`911-993`)
- `revoke_runtime_readonly_acl` (`1257-1278`) ve `_revoke_sids_from_path` (`995-1078`)
- `AppContainerRuntimeAclSession.__exit__` (`1524-1552`)
- `prune_orphaned_runtime_aces` (`1383-1443`)

### Revoke Başarısız Olursa Davranış (5 Soru)

1. **ACE kalıyor mu?**
   - **Evet.** `_revoke_sids_from_path` (`1011-1069`), `SetEntriesInAclW(REVOKE_ACCESS)` veya `SetNamedSecurityInfoW` başarısız olursa mevcut DACL değiştirilmeden `AppContainerAclError` fırlatır; hedef SID'in RX (`0x001200A9`) ACE'si NTFS üzerinde kalır (`strict_readonly` gereği WRITE hakkı hiç eklenmemiş olsa da okuma/çalıştırma ACE'si dizinde kalır).

2. **Bu ACE sonraki çalıştırmada tespit edilebiliyor mu?**
   - **Evet.**
     - Doğrudan okuma/doğrulama için `snapshot_runtime_dacl_entries(rt_dir, ...)` (`1149-1160`) ve `has_runtime_readonly_acl(rt_dir, sid, ...)` (`1163-1175`) DACL'deki ACE'yi görür.
     - Temizlik için `prune_orphaned_runtime_aces(rt_dir, ...)` (`1383-1443`) `_snapshot_path_dacl` çıktısında `ACCESS_ALLOWED_ACE_TYPE` ve `_APPCONTAINER_SID_RE` (`S-1-15-2-*`) eşleşen tüm SID'leri yakalar; hiçbir aktif lease / canlı AppContainer süreci / `_ACTIVE_PROFILE_LEASES` / `active_profile_sids` kaydına bağlı değilse yetim listesine alıp `REVOKE_ACCESS` ile temizler.

3. **Yanlış SID'nin ACE'si silinebilir mi?**
   - **Hayır (hedef dışı kullanıcı/SYSTEM veya canlı AppContainer SID'leri korunur):**
     - `revoke_runtime_readonly_acl`: `_revoke_sids_from_path` yalnızca `validate_appcontainer_sid_string` doğrulamasından geçmiş `[valid_sid]` için `EXPLICIT_ACCESS_W(grfAccessMode=REVOKE_ACCESS, TRUSTEE_IS_SID)` üretir; DACL'de gerçekten varsa (`present_ci`) yalnız onu kaldırır.
     - `prune_orphaned_runtime_aces` (`1430-1441`):
       - Yalnız `ACCESS_ALLOWED_ACE_TYPE` girdilerine bakar.
       - Yalnız `_APPCONTAINER_SID_RE` (`S-1-15-2-...`) uyan SID'leri değerlendirir; normal kullanıcı, `BUILTIN\Administrators`, `NT AUTHORITY\SYSTEM`, `Users` ACE'leri asla aday olmaz.
       - `_FORBIDDEN_WELL_KNOWN_SIDS` (`S-1-15-2-1`, `S-1-15-2-2`) hariç tutulur.
       - `protected_ci` (`explicit_protected` + `_ACTIVE_PROFILE_LEASES` türetilmiş SID'leri + `enumerate_active_appcontainer_sids()` çıktısı) case-insensitive hariç tutulur.
       - `enumerate_active_appcontainer_sids` fail-closed olduğundan (`CreateToolhelp32Snapshot`, `Process32FirstW` `winerr=18` dahil, `Process32NextW`, beklenmeyen `OpenProcess`/`OpenProcessToken`/`GetTokenInformation` hatalarında exception fırlatır), belirsiz süreç anlık görüntüsünde hiçbir SID silinmez.

4. **Başka süreçlerin ACL değişiklikleri korunuyor mu?**
   - **Evet.**
     - Tüm runtime DACL ekleme/kaldırma ve prune işlemleri aynı `runtime_acl.lock` (`exclusive=True`) altında çalışır; paralel süreçlerde read-modify-write kaybı engellenir.
     - Hem `_grant_sid_access_on_path` (`922, 964`) hem `_revoke_sids_from_path` (`1014, 1048`) kilidi aldıktan sonra mevcut DACL'i `GetNamedSecurityInfoW` ile taze okuyup `SetEntriesInAclW(..., p_dacl, &p_new_dacl)` delta işlemiyle uygular. Yani başka bir sürecin eklediği diğer AppContainer SID'lerinin veya kullanıcı/sistem ACE'lerinin DACL'deki varlığı bozulmaz.

5. **Cleanup hatası güvenlik açısından görünür mü?**
   - **Evet (`AppContainerRuntimeAclSession.__exit__`, `1524-1552`):**
     - `self.cleanup_error = cleanup_err` alanına `AppContainerAclError` kaydedilir.
     - `_LOGGER.error("Runtime ACL cleanup başarısız (runtime=%s, sid=%s): %s", target_dir, self.sid_str, exc)` yazılır.
     - Gövde hatası yoksa (`exc_type is None`) doğrudan `raise cleanup_err from exc` fırlatılır (sessiz yutma yok).
     - Gövde hatası varsa (`exc_type is not None`) orijinal istisna bastırılmadan korunur ve `exc_val.add_note(f"Runtime ACL cleanup hatası: {exc}")` eklenir.
     - Ayrıca `finally` bloğunda `self.acl_granted = False` ve `self._validated_runtime_dir = None` sıfırlanır.

---

## 4. Test Doğrulaması

Bu oturumda doğrudan çalıştırılan taze doğrulama çıktıları (kod ve test dosyalarına hiçbir ek değişiklik yapılmadan):

1. `M:\LocalAI\.venv\Scripts\python.exe -m pytest M:\LocalAI\agent_system\tests\test_phase17_1_runtime_acl.py -p no:cacheprovider -v`
   - **Gözlemlenen sonuç:** **`13 passed in 5.62s`** (0 failed, 0 skipped)
2. `M:\LocalAI\.venv\Scripts\python.exe -m pytest M:\LocalAI\agent_system\tests\test_phase17_1_runtime_staging.py -p no:cacheprovider -v`
   - **Gözlemlenen sonuç:** **`33 passed, 1 skipped in 3.37s`** (`1 skipped`: çevrimdışı CPython 3.13.15 artifact'ları ortamda sağlanmadığı için atlanan `test_aud_3a_10_real_cpython_313_embeddable_integration_when_available`)

### İstenen 5 Senaryonun Kaynak Kod ve Test Eşlemesi

| Senaryo | Test Dosyası ve Fonksiyonu (Satırlar) | Ne Doğruluyor / Gözlemlenen Durum |
|---|---|---|
| **Lease olmadan grant / revoke** | `tests/test_phase17_1_runtime_acl.py` -> `test_aud_3b_01_lease_enforced_concurrent_prune_race_and_rollback_order` (`572-580`) | `grant_runtime_readonly_acl`, `revoke_runtime_readonly_acl` ve `AppContainerRuntimeAclSession` çağrılarının aktif lease yokken `AppContainerAclError("Aktif runtime lease...")` fırlattığı doğrulandı (**PASSED**). |
| **İki süreç arasında lease / prune yarışı** | 1) `tests/test_phase17_1_runtime_staging.py` -> `test_aud_3a_10_real_windows_multiprocess_lockfileex_and_crash_release` (`884-940`)<br>2) `tests/test_phase17_1_runtime_acl.py` -> `test_win_real_concurrent_multiprocess_runtime_acl_serialized` (`309-370`)<br>3) `tests/test_phase17_1_runtime_acl.py` -> `test_aud_3b_01_...` (`585-595`) | **Kanıt ve dürüst ayrım:**<br>• Gerçek 2 ayrı OS süreci arasında `acquire_runtime_lease` vs `prune_old_runtimes` + `proc.kill()` çöküş toparlaması (1)'de **PASSED**.<br>• Gerçek 2 ayrı OS süreci arasında eşzamanlı `acquire_runtime_lease` + `grant`/`revoke` serileştirmesi (2)'de **PASSED**.<br>• `acquire_runtime_lease` vs `prune_orphaned_runtime_aces` kilitleme yarışı (3)'te gerçek `LockFileEx` üzerinden doğrulanıp **PASSED**, ancak (3)'te aynı test süreci içinden iki kilit handle'ı kullanılmıştır (ayrı bir `subprocess.Popen` vs `prune_orphaned_runtime_aces` yarışı henüz test edilmemiştir; aynı `_RuntimeFileLock` mekanizmasına dayansa da 3C'de iki ayrı OS süreciyle ek test olarak doğrulanması uygundur). |
| **`Process32FirstW` hata kodu `18`** | `tests/test_phase17_1_runtime_acl.py` -> `test_aud_3b_02_enumerate_active_appcontainer_sids_fail_closed_and_handle_cleanup` (`628-635`) | `CreateToolhelp32Snapshot -> 501`, `Process32FirstW -> 0` ve `ctypes.set_last_error(18)` durumunda `AppContainerAclError("boş süreç listesi")` fırlatıldığı ve `CloseHandle(501)` çağrıldığı doğrulandı (**PASSED**). |
| **Gövde exception + revoke exception** | `tests/test_phase17_1_runtime_acl.py` -> `test_aud_3b_03_acl_session_exception_chaining_logging_and_workspace_conflict` (`702-721`) | `ValueError("body_error")` korunup yakalandı, `sess.cleanup_error` (`revoke_boom`), `exc_info.value.__notes__` (`Runtime ACL cleanup hatası: revoke_boom`) ve `caplog` `ERROR` kaydı doğrulandı (**PASSED**). |
| **UNC ve device namespace path reddi** | `tests/test_phase17_1_runtime_acl.py` -> `test_aud_3b_05_build_appcontainer_env_blocks_unc_device_drive_relative_ads_and_preserves_local` (`795-825`) | `\\server\share\evil_rt`, `//server/share/evil_rt`, `\\?\C:\extended_path`, `\\.\C:\device_path`, `\\.\pipe\evil`, `C:drive_relative\bin`, `\root_relative\bin`, ADS, `..`, newline ve case-variant workspace reddi doğrulandı (**PASSED**). |

*(Not: Önceki rapordaki `100 passed, 1 skipped` Phase 17.1 genel koşusu ve `225 passed, 1 skipped, 6 deselected` tam offline regresyon koşusu bu oturumda tekrar çalıştırılmamıştır; bu oturumda yalnızca `test_phase17_1_runtime_acl.py` ve `test_phase17_1_runtime_staging.py` yeniden çalıştırılarak yukarıdaki sonuçlar bizzat doğrulanmıştır.)*

---

## 5. Son Karar: **`CONDITIONAL GO`**

### Gerekçe
`AUD-3B-01` .. `AUD-3B-05` bulgularının kaynak kod düzeltmeleri ve çekirdek lease/ACL/rollback güvenlik mekanizmaları sağlamdır ve hem `windows_appcontainer.py` / `runtime_staging.py` kaynak kodunda hem `test_phase17_1_runtime_acl.py` (`13 passed`) ve `test_phase17_1_runtime_staging.py` (`33 passed, 1 skipped`) koşularında doğrulanmıştır. Ancak aşağıdaki **3 açık koşul** nedeniyle doğrudan `GO` yerine **`CONDITIONAL GO`** verilmiştir:

1. **Git çalışma ağacı durumu (yönetim/checkpoint koşulu):** Önceki raporda belirtilenin aksine çalışma ağacı temiz değildir (`2 M` + `14 ??`, artı bu rapor). 3C entegrasyonuna başlamadan önce 3A/3B değişikliklerinin ayrı bir gözden geçirilmiş commit/checkpoint olarak kaydedilmesi veya kapsam farkının bilinçli olarak korunması gerekir.
2. **3C entegrasyon sözleşmesi koşulu:** `code_validator.py` / `engineering_runner.py` / `windows_job.py` 3C bağlantısında mutlaka `acquire_runtime_lease(...)` -> AppContainer profil -> `AppContainerRuntimeAclSession(..., workspace=...)` -> `run_in_appcontainer_job(...)` sırası uygulanmalı, host `.venv` / `sys.executable` fallback'i bulunmamalı ve periyodik/bakım yolunda `prune_orphaned_runtime_aces` çağrısı bağlanmalıdır.
3. **3C doğrulama genişletme koşulu:** Gerçek CPython 3.13.15 çevrimdışı artifact SHA-256 değerleri pinlenip canlı uçtan uca AppContainer çalıştırması doğrulanmalı ve mümkünse `subprocess.Popen` ile **iki ayrı OS süreci arasında `acquire_runtime_lease` vs `prune_orphaned_runtime_aces` yarışı** için ek bir test eklenmelidir.

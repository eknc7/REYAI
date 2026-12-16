# Phase 17.1B-3A Son Sertleştirme ve Phase 17.1B-3B Tasarım Hazırlığı Raporu

**Tarih:** 2026-12-02  
**Depo:** `M:\LocalAI\agent_system`  
**Branch:** `phase17.1-job-object`  
**HEAD:** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194` (değişmedi)  
**Kapsam:** Phase 17.1B-3A bağımsız son doğrulama bulgularının (`VER-3A-01` .. `VER-3A-03` + eksik testler) kapatılması ve Phase 17.1B-3B öncesi tasarım tutarlılığı doğrulaması. *(3B ACL kodlamasına, 3C uygulama entegrasyonuna, artifact indirmeye veya Git mutasyonuna geçilmemiştir.)*

---

## 1. Bölüm A — 3A Son Sertleştirme Bulgularının Çözüm Durumu

| Bulgu / Kalem | Çözüm Durumu | Değiştirilen Dosya ve Satırlar | Eklenen / Doğrulayan Test |
|---|---|---|---|
| **`VER-3A-01`** *(Varsayılan `LOCALAPPDATA` / `HOME` yollarında ata reparse/junction kontrolü)* | **ÇÖZÜLDÜ** | `runtime_staging.py:408-443` (`get_default_runtime_root`, `get_default_artifacts_dir`) | `tests/test_phase17_1_runtime_staging.py:1023-1051` (`test_ver_3a_01_default_localappdata_ancestor_junction_rejected`) |
| **`VER-3A-02`** *(`_cleanup_abandoned_staging_artifacts()` silme öncesi reparse/junction koruması)* | **ÇÖZÜLDÜ** | `runtime_staging.py:1132-1149` (`_cleanup_abandoned_staging_artifacts`) | `tests/test_phase17_1_runtime_staging.py:1054-1101` (`test_ver_3a_02_cleanup_abandoned_staging_rejects_junction_without_deleting_target`) |
| **`VER-3A-03`** *(`prune_old_runtimes()` aktif runtime dizini ve manifest varlık/bütünlük doğrulaması)* | **ÇÖZÜLDÜ** | `runtime_staging.py:1436-1461` (`prune_old_runtimes`) | `tests/test_phase17_1_runtime_staging.py:1104-1159` (`test_ver_3a_03_prune_fails_closed_when_active_runtime_dir_missing_or_manipulated`) |
| **Eksik Test: Negatif Rollback Senaryoları** | **EKLENDİ & GEÇTİ** | `tests/test_phase17_1_runtime_staging.py:1162-1191` | `test_ver_3a_negative_rollback_scenarios` (`previous_image_id=None`, silinmiş imaj, 1-bayt bozuk DLL, bozuk `active_runtime.json`) |
| **Eksik Test: Çoklu OS Süreci `stage_runtime` Yarışı** | **EKLENDİ & GEÇTİ** | `tests/test_phase17_1_runtime_staging.py:1194-1256` | `test_ver_3a_multiprocess_concurrent_stage_runtime_race` (2 ayrı `subprocess.Popen` bariyerli eşzamanlı staging) |

### Uygulanan Teknik Düzeltmeler
1. **`VER-3A-01` (`runtime_staging.py:408-443`):** `get_default_runtime_root()` ve `get_default_artifacts_dir()` içindeki `LOCALAPPDATA` ve `HOME` yolları için `check_ancestors=True` etkinleştirildi. Böylece `stage_runtime` içinde `eff_root.mkdir(parents=True, exist_ok=True)` çağrılmadan önce `%LOCALAPPDATA%\LocalAI` veya ata klasörlerdeki olası NTFS junction/reparse point'ler `RuntimeIntegrityError` ile yakalanır; mevcut temiz Windows sistem yolu davranışı ise bozulmaz.
2. **`VER-3A-02` (`runtime_staging.py:1132-1149`):** `_cleanup_abandoned_staging_artifacts()` girişte `eff_root` üzerinde `_assert_not_reparse(eff_root)` çalıştırır; `.staging_*` dizin/linklerini silmeden önce `_assert_not_reparse(entry)` ve alt dizinlerde `_assert_subtree_no_reparse(entry)` uygular; `.active_runtime.*.tmp` dosyalarını silmeden önce de `_assert_not_reparse(entry)` kontrolü yapar. Böylece bir junction üzerinden kök dışındaki hedef klasörlere silme (`_rmtree_force`) veya sessiz artığın gizlenmesi fail-closed engellenir.
3. **`VER-3A-03` (`runtime_staging.py:1436-1461`):** `prune_old_runtimes()`, `active_runtime.json` doğrulamasından sonra silme döngüsüne girmeden önce `active_id` dizininin diskte gerçekten mevcut olduğunu (`_validate_managed_path(..., must_exist=True)`), kök altında tek seviye bulunduğunu, alt ağacının reparse-free olduğunu (`_assert_subtree_no_reparse`) ve `runtime_manifest.json` dosyasının reparse-free normal dosya olduğunu doğrular. Aktif imaj yoksa veya manipüle edilmişse **hiçbir** runtime silmeden `RuntimeIntegrityError` fırlatır.

---

## 2. Değişen Dosyalar

Yalnızca aşağıdaki dosyalar güncellenmiş/eklenmiştir (`git status --short` ile doğrulanmıştır; izlenen hiçbir dosya değiştirilmemiştir):
- `runtime_staging.py` (`1509` satır — yalnızca `VER-3A-01`, `VER-3A-02`, `VER-3A-03` hedefli değişiklikleri)
- `tests/test_phase17_1_runtime_staging.py` (`1256` satır — 5 yeni hedefli güvenlik & çoklu süreç testi eklendi, toplam `34` test öğesi)
- `PHASE17_1B_3A_FINAL_HARDENING_REPORT.md` (bu rapor)

---

## 3. Bölüm B — Phase 17.1B-3B Öncesi Tasarım Tutarlılığı Doğrulaması

Phase 17.1B-3B uygulamasına geçmeden önce `PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md`, `PHASE17_1B_3_FINAL_GO_GATE_REVIEW.md`, `windows_appcontainer.py`, `windows_job.py` ve `runtime_staging.py` birlikte incelenmiştir:

| 3B Güvenlik Gereksinimi | Mevcut Kod / Tasarım Durumu | 3B Uygulama Sözleşmesi ve Doğrulama Sonucu |
|---|---|---|
| **1. Runtime `RX` ACL yalnızca aktif AppContainer SID için** | `windows_appcontainer.py:93-95` (`_APPCONTAINER_SID_RE`, `_FORBIDDEN_WELL_KNOWN_SIDS` = `S-1-15-2-1`, `S-1-15-2-2`). Tasarım (`5.2.E`) `APPCONTAINER_RUNTIME_RX_MASK = 0x001200A9` tanımlar. | **TUTARLI:** Yalnız per-run AppContainer profil SID'ine `OBJECT_INHERIT_ACE \| CONTAINER_INHERIT_ACE` ile `0x001200A9` (`RX`) verilecek; `S-1-15-2-1`/`S-1-15-2-2` reddi korunacak, yazma/silme/DAC/Owner bitleri asla verilmeyecektir. |
| **2. Workspace ve runtime izinlerinin ayrılması** | `windows_appcontainer.py:88, 533-592` yalnız `%TEMP%` workspace'e `APPCONTAINER_WORKSPACE_RWX_MASK = 0x001301FF` verir. | **TUTARLI:** `grant_runtime_readonly_acl` / `revoke_runtime_readonly_acl` yalnız doğrulanmış `allowed_runtime_root` altındaki tek-seviye imaj klasöründe çalışacak; workspace ve runtime kökleri `commonpath` ile kesin ayrılacak. |
| **3. ACL ekleme/kaldırma cross-process serileştirilmesi** | `FINAL_GO_GATE_REVIEW.md` Q2: `SetNamedSecurityInfoW` read-modify-write DACL yarışı için cross-process serileştirme şartı. | **NETLEŞTİRİLDİ (Hazır):** `acquire_runtime_lease` yürütme boyunca `runtime.lock(SHARED)` tuttuğundan, `grant_runtime_readonly_acl` ve `revoke_runtime_readonly_acl` için **adanmış ayrı `runtime_acl.lock`** (`LockFileEx(EXCLUSIVE)`) kullanılacaktır; böylece `SHARED` lease tutan süreç veya başka host süreçleri kendi arasında ACL yarışına da self-deadlock'a da düşmez. |
| **4. `LockFileEx` exclusive kilit & timeout kuralları** | `runtime_staging.py:111-112, 655-763` (`DEFAULT_LOCK_TIMEOUT_SECONDS = 30.0`, `FILE_SHARE_DELETE` yok, handle kapanışı + `UnlockFileEx` uyarı denetimi). | **TUTARLI:** `runtime_acl.lock` için bounded timeout (`DEFAULT_LOCK_TIMEOUT_SECONDS`), `prune_orphaned_runtime_aces` için ise `runtime.lock` üzerinde `LOCKFILE_EXCLUSIVE_LOCK \| LOCKFILE_FAIL_IMMEDIATELY` zorunlu olacak. Global kilit sırası: **`runtime.lock` → `runtime_acl.lock` → in-process RLock** (AB-BA yok). |
| **5. `TokenAppContainerSid` ile canlı süreç doğrulaması** | `FINAL_GO_GATE_REVIEW.md` Q4–Q5: `HKCU\...\AppContainer\Mappings` çökme sonrası yetimleri sakladığı için canlılık kanıtı sayılamaz. | **NETLEŞTİRİLDİ (Hazır):** `prune_orphaned_runtime_aces`, `LockFileEx(EXCLUSIVE \| FAIL_IMMEDIATELY)` + `_ACTIVE_RUNTIME_LEASES == 0` sonrası `CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS)` → `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` → `OpenProcessToken(TOKEN_QUERY)` → `GetTokenInformation(TokenIsAppContainer=29)` + `GetTokenInformation(TokenAppContainerSid=31)` ile aktif AppContainer SID'lerini toplayacak. Sistem/PPL (`ERROR_ACCESS_DENIED` veren non-AppContainer hizmetler hariç) aynı kullanıcıya veya belirsiz duruma ait token okuma hatasında fail-closed kalacak. |
| **6. Orphan ACE temizliğinde belirsiz durumda fail-closed** | Tasarım `5.2.E` + `FINAL_GO_GATE_REVIEW.md` Q8. | **TUTARLI:** Kilit alınamazsa, lease > 0 ise, reparse tespit edilirse, DACL okuma/yazma hatası oluşursa veya aktif kullanıcı AppContainer süreç taraması belirsizse **hiçbir ACE silinmeden** `AppContainerAclError` fırlatılacak; kullanıcı/`SYSTEM`/`Administrators` ACE'leri asla değiştirilmeyecek. |
| **7. `PYTHON*` ve `PYTEST_*` env değişkenleri** | `windows_appcontainer.py:1205-1236` şu an yalnız 9 sistem anahtarını koruyor; `PYTHON*` / `PYTEST_*` henüz yasak değil (`F-B3-08`, `N-B3-02`). | **NETLEŞTİRİLDİ (3B Uygulama Kapsamı):** `build_appcontainer_env` varsayılanlarına `"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"` eklenecek ve `extra_env` içindeki tüm `PYTHON*` ve `PYTEST_*` anahtarları Windows case-insensitive biçimde `AppContainerAclError` ile reddedilecektir (çözülmemiş karar kalmamıştır; 3B implementasyonunda `windows_appcontainer.py` güncellenecektir). |
| **8. Lease yaşam döngüsü ve process crash dayanıklılığı** | `runtime_staging.py` (`test_aud_3a_10_real_windows_multiprocess_lockfileex_and_crash_release` ve `VER-3A-02` ile doğrulandı). | **TUTARLI:** Process crash anında Windows çekirdeği `LockFileEx` tutamaçlarını otomatik bırakır; sonraki `stage_runtime` / `prune_old_runtimes` reparse kontrollü temizlik yapar; 3B'deki `prune_orphaned_runtime_aces` da yetim `S-1-15-2-*` ACE birikimini temizler. |
| **9. Host runtime / `.venv` fallback olmaması** | `runtime_staging.py:9-10, 1230-1234` (`PRODUCTION_RUNTIME_SPEC` `None` fail-closed, non-Windows `RuntimeUnavailableError`). | **TUTARLI:** 3B ve devamında da staging/lease/ACL/AppContainer hatasında konak `sys.executable`, `.venv` veya normal `subprocess.run` fallback'i kesinlikle olmayacaktır. |

**Tasarım Doğrulama Sonucu:** Çözülmemiş tasarım/güvenlik kararı kalmamıştır; **3B için tasarım tamamen tutarlı ve hazırdır.**

---

## 4. Gerçek Test Sonuçları (Birebir Gözlemlenen Komut Çıktıları)

| Sıra | Çalıştırılan Komut | Kapsam | Gözlemlenen Gerçek Sonuç |
|---|---|---|---|
| **1** | `M:\LocalAI\.venv\Scripts\python.exe -m pytest M:\LocalAI\agent_system\tests\test_phase17_1_runtime_staging.py -k "ver_3a" -p no:cacheprovider -v` | Yeni `VER-3A` güvenlik & çoklu süreç testleri (5 test) | **`5 passed, 29 deselected in 1.00s`** |
| **2** | `M:\LocalAI\.venv\Scripts\python.exe -m pytest M:\LocalAI\agent_system\tests\test_phase17_1_runtime_staging.py -p no:cacheprovider -v` | Tüm runtime staging testleri (sentetik + çoklu süreç `LockFileEx` + gerçek `mklink /J`) | **`33 passed, 1 skipped in 3.08s`** |
| **3** | `M:\LocalAI\.venv\Scripts\python.exe -m pytest test_phase17_1_job_object.py test_phase17_1_appcontainer.py test_phase17_1_appcontainer_process.py test_phase17_1_runtime_staging.py -p no:cacheprovider -v` | Tüm Phase 17.1 güvenlik & izolasyon testleri | **`87 passed, 1 skipped in 16.10s`** |
| **4** | `Set-Location M:\LocalAI\agent_system; M:\LocalAI\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -v -m "not live"` | Tam offline regresyon paketi | **`212 passed, 1 skipped, 6 deselected in 71.47s`** |
| **5** | `git -C M:\LocalAI\agent_system diff --check` | Boşluk / satır sonu / patch bütünlüğü kontrolü | **Exit code `0` (temiz)** |

*Dürüstlük Notu:* Tüm koşulardaki **`1 skipped`**, yerel çevrimdışı CPython 3.13.15 artifact'ları ve üretim SHA-256 değerleri (`PRODUCTION_RUNTIME_SPEC`) henüz sağlanmadığı için bilinçli olarak atlanan `test_aud_3a_10_real_cpython_313_embeddable_integration_when_available` testidir. Gerçek CPython 3.13.15 runtime yürütme testi **yapılmamıştır**.

---

## 5. Kalan Riskler

1. **Gerçek CPython 3.13.15 + 6 Wheel Sağlanmamış Olması (`3A-Artifact` Bekliyor):** `PRODUCTION_RUNTIME_SPEC` içindeki 7 artifact SHA-256 değeri ve `pinned_manifest_sha256` halen `None` durumundadır; bu nedenle gerçek CPython 3.13.15 ikilisiyle çıkarma boyutu/dosya sayısı ve `-I -B -X utf8` + `pytest` davranışı henüz canlı doğrulanmamıştır.
2. **Non-Admin Tek-Kullanıcılı TOCTOU Sınırı:** Windows 11 Home'da aynı kullanıcı hesabının konak tarafında doğrulanmış runtime dizinine müdahale edebildiği milisaniyelik pencere işletim sistemi kullanıcı sınırının doğal parçasıdır; AppContainer içindeki süreçler ise 3B'de verilecek `RX` ACL ile yazma/değiştirme yapamaz.
3. **3B Henüz Kodlanmamış Bileşenler:** `grant_runtime_readonly_acl`, `revoke_runtime_readonly_acl`, `prune_orphaned_runtime_aces` (`TokenAppContainerSid` taraması + `runtime_acl.lock`) ve `build_appcontainer_env` `PYTHON*`/`PYTEST_*` engeli 3B aşamasında `windows_appcontainer.py` içine uygulanacaktır.

---

## 6. Nihai Karar

### Karar: **`GO`** *(Phase 17.1B-3A Son Sertleştirme Tamamlandı — Phase 17.1B-3B Uygulamasına Geçiş Onaylı)*

- `VER-3A-01`, `VER-3A-02` ve `VER-3A-03` bulguları kapatılmış, negatif rollback ve çoklu OS süreci `stage_runtime` yarışı dahil `33` runtime staging testi (`1 skipped`: gerçek CPython 3.13.15 artifact yokluğu), `87` Phase 17.1 testi ve `212` offline regresyon testi temiz geçmiştir (`git diff --check` exit code `0`).
- **3B için tüm mimari/güvenlik kararları netleşmiştir** (`runtime.lock -> runtime_acl.lock -> RLock`, dar `0x001200A9` `RX` ACL, `TokenAppContainerSid` tabanlı fail-closed yetim ACE temizliği, `build_appcontainer_env` `PYTHON*`/`PYTEST_*` yasağı ve sıfır konak fallback).
- *(Hatırlatma: 3B/3C'nin üretimde canlı CPython yürütmesi ile kapatılması, ayrıca `3A-Artifact` aşamasında gerçek offline CPython 3.13.15 embeddable ZIP + 6 wheel temin edilip `PRODUCTION_RUNTIME_SPEC` pinlendikten sonra atlanan entegrasyon testinin geçirilmesine bağlıdır.)*

# PHASE 17.1B-2A — APPCONTAINER PROFIL VE ACL UYGULAMA RAPORU

**Proje:** `M:\LocalAI\agent_system`  
**Branch / Baz Commit:** `phase17.1-job-object` (`af2572d chore(agent-system): establish phase 17.0 verified baseline`)  
**Ortam:** `Microsoft Windows 11 Home` (`win32`, x64, Python `3.13.15` — `M:\LocalAI\.venv\Scripts\python.exe`, `pytest 9.2.0`, `IsUserAnAdmin() == False`)  
**Tarih:** `2026-11-29`

---

## 1. Oluşturulan Dosyalar

Bu aşamada mevcut kod, test veya yapılandırma dosyalarından **hiçbiri değiştirilmemiştir** (`windows_job.py`, `code_validator.py`, `engineering_runner.py`, `permissions.py`, `file_ops.py` ve `tests/test_phase17_1_job_object.py` aynen korunmuştur). Yalnızca şu 3 yeni dosya oluşturulmuştur:

- [`windows_appcontainer.py`](windows_appcontainer.py) *(Yeni — AppContainer profil yaşam döngüsü, SID doğrulama ve reparse-güvenli geçici workspace ACL yöneticisi)*
- [`tests/test_phase17_1_appcontainer.py`](tests/test_phase17_1_appcontainer.py) *(Yeni — 12 mock/birim + 4 gerçek Windows 11 Home entegrasyon testi)*
- [`PHASE17_1B_2A_APPCONTAINER_PROFILE_REPORT.md`](PHASE17_1B_2A_APPCONTAINER_PROFILE_REPORT.md) *(Yeni — bu rapor)*

---

## 2. Kullanılan Win32 API'ler ve Sistem Bileşenleri

Tüm DLL bağlamaları `_DLL_LOCK` altında tek seferde thread-safe olarak yüklenir (`_get_win32_dlls()`):

| Kütüphane | Win32 API / Mekanizma | Kullanım Amacı |
|---|---|---|
| **`userenv.dll`** | `CreateAppContainerProfile`, `DeriveAppContainerSidFromAppContainerName`, `DeleteAppContainerProfile` | Sıfır-capability (`pCapabilities=None, dwCapabilityCount=0`) AppContainer profili oluşturma, SID türetme ve temiz silme. |
| **`advapi32.dll`** | `FreeSid`, `ConvertSidToStringSidW`, `ConvertStringSidToSidW`, `GetNamedSecurityInfoW`, `SetEntriesInAclW`, `SetNamedSecurityInfoW`, `GetAclInformation`, `GetAce`, `EqualSid` | SID metin dönüşümleri, mevcut DACL'ı okuma, var olan ACE kayıtlarını koruyarak yalnız profil SID'i için `GRANT_ACCESS` / `REVOKE_ACCESS` uygulama. |
| **`kernel32.dll`** | `LocalFree`, `GetFileAttributesW` | Güvenlik tanımlayıcısı/ACL/SID bellek temizliği (`LocalFree`), `FILE_ATTRIBUTE_REPARSE_POINT (0x400)` tespiti. |
| **`shell32.dll`** | `IsUserAnAdmin` | Yönetici yetkisi gerekmediğinin çalışma zamanında raporlanması ve test doğrulaması. |
| **`winreg` (HKCU)** | `Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppContainer\Mappings\<SID>` | Profilin sistem kaydında gerçekten oluşturulup silindiğini salt-okunur doğrulama (`verify_appcontainer_profile_exists`). |

---

## 3. Profil Lifecycle Mimarisi

- **Sıfır-Capability Politikası:** `create_appcontainer_profile()` daima `pCapabilities=None, dwCapabilityCount=0` geçirir; `AppContainerProfileInfo` dataclass'ı boş olmayan herhangi bir capability listesini `__post_init__` içinde reddeder (`internetClient`, `privateNetworkClientServer` veya WFP kesinlikle kullanılmaz).
- **Girdi ve SID Doğrulaması:**
  - `validate_profile_name()`: yalnızca ASCII `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`, `..` veya yol ayırıcısı yok.
  - `validate_appcontainer_sid_string()`: yalnız `^S-1-15-2(?:-\d+){1,15}$` biçimini kabul eder ve geniş kapsamlı `S-1-15-2-1` (`ALL APPLICATION PACKAGES`) ile `S-1-15-2-2` (`ALL RESTRICTED APPLICATION PACKAGES`) SID'lerini açıkça reddeder.
- **Yarış Koşulu Koruması:** Tüm `create_appcontainer_profile`, `derive_appcontainer_sid`, `verify_appcontainer_profile_exists` ve `delete_appcontainer_profile` çağrıları `_PROFILE_LIFECYCLE_LOCK = threading.RLock()` ile serileştirilmiştir.
- **Doğrulama & Temizlik:** Profil oluşturulduğunda `FreeSid` ve `LocalFree` daima `finally` bloklarında çağrılır; ardından `HKCU\...\Mappings\<SID>` varlığı doğrulanır. `delete_appcontainer_profile(missing_ok=False)` başarısız olursa `AppContainerProfileError` fırlatır; hatalar sessizce yutulmaz.
- **Platform Fail-Closed:** `os.name != "nt"` ortamında tüm genel giriş noktaları `AppContainerUnavailableError` fırlatır.

---

## 4. ACL Ekleme ve Geri Alma Yöntemi

- **Yalnız Geçici `%TEMP%` Alt Klasör Sınırı (`validate_temp_workspace_path`):** ACL işlemleri yalnızca `allowed_temp_root` (varsayılan `tempfile.gettempdir()`) *altındaki* mevcut, mutlak ve kökün kendisi olmayan alt klasörlere izin verir; kök klasörler, ADS (`:`), `..` bileşenleri ve proje/kullanıcı klasörleri reddedilir (`AppContainerAclError`).
- **En Az Yetki RWX Maskesi:** `APPCONTAINER_WORKSPACE_RWX_MASK = 0x001301FF` (`FILE_GENERIC_READ | FILE_GENERIC_WRITE | FILE_GENERIC_EXECUTE | DELETE | FILE_DELETE_CHILD`), kalıtım `OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE (0x3)`. `WRITE_DAC (0x40000)` ve `WRITE_OWNER (0x80080000 & 0x80000)` kesinlikle verilmez.
- **Idempotent Ekleme (`grant_workspace_acl`):**
  1. Önce mevcut DACL `GetNamedSecurityInfoW` + `GetAclInformation` + `GetAce` ile okunur.
  2. İlgili `sid_str` için uyumlu kalıtsal RWX `ACCESS_ALLOWED_ACE` zaten varsa `SetNamedSecurityInfoW` çağrılmadan `False` döner.
  3. Yoksa `SetEntriesInAclW(GRANT_ACCESS, old_dacl)` ile yalnız bu SID eklenir; **önceden var olan hiçbir ACE silinmez veya değiştirilmez**.
- **Idempotent ve Fail-Closed Geri Alma (`revoke_workspace_acl`):**
  1. Mevcut DACL içinde verilen `sid_str` için ACE yoksa değişiklik yapmadan `False` döner.
  2. Varsa `SetEntriesInAclW(REVOKE_ACCESS, old_dacl)` ile yalnız o SID kaldırılır; var olan tüm ACE'ler birebir korunur. Temizlik sırasında hata çıkarsa sessiz geçilmez, `AppContainerAclError` fırlatılır.

---

## 5. Reparse Point Koruması

NTFS junction / sembolik bağlantı üzerinden workspace dışındaki gerçek klasörlere ACL sızmasını engellemek için iki katmanlı fail-closed kontrol uygulanır:
1. **Üst Yol Bileşen Taraması:** `allowed_temp_root`'tan hedef `workspace` klasörüne kadar her ara klasör hem `Path.is_symlink()` hem Win32 `GetFileAttributesW & FILE_ATTRIBUTE_REPARSE_POINT (0x400)` ile denetlenir.
2. **Workspace Alt Ağaç Taraması (`_assert_subtree_no_reparse_points`):** `os.scandir` (`follow_symlinks=False`) ile hedef workspace içindeki tüm dosya ve alt dizinler `SetNamedSecurityInfoW` öncesinde taranır; herhangi bir symlink veya NTFS junction tespit edilirse `AppContainerAclError` fırlatılır ve DACL'a **hiç dokunulmaz**.
- Bu davranış `test_mock_reparse_point_detection_fails_closed` ve gerçek Windows `mklink /J` kullanan `test_win_real_ntfs_junction_in_temp_workspace_blocked_fail_closed` testleriyle doğrulandı.

---

## 6. Test Sonuçları

### 6.1 Yeni Modül Testleri (`pytest -v tests/test_phase17_1_appcontainer.py`)
Sonuç: **`16 passed in 0.40s`** (`0` hata, `0` atlanan)

- **Mock & Birim Testleri (`12/12 PASSED`):**
  - `test_mock_profile_create_success_zero_capabilities` *(CapabilityCount=0 ve NULL ptr doğrulandı)*
  - `test_mock_profile_already_exists_exist_ok_vs_false` *(`0x800700B7` `exist_ok=True/False`)*
  - `test_mock_sid_derivation_and_verification_failure`
  - `test_mock_profile_delete_failure_raises_never_swallowed`
  - `test_mock_acl_grant_failure_and_cleanup` *(`LocalFree` temizliği doğrulandı)*
  - `test_mock_acl_revoke_failure_raises_and_cleans_up`
  - `test_unit_invalid_profile_name_and_sid_rejected` *(`S-1-15-2-1` / `S-1-15-2-2` dahil)*
  - `test_unit_invalid_workspace_paths_rejected` *(temp dışı, temp kökü, göreli, ADS)*
  - `test_mock_reparse_point_detection_fails_closed` *(`SetNamedSecurityInfoW` çağrılmaz)*
  - `test_mock_concurrent_profile_lifecycle_serialized` *(4 thread x 8 çağrı serileştirmesi)*
  - `test_mock_resource_cleanup_on_convert_sid_error_and_non_windows` *(`FreeSid` + `AppContainerUnavailableError`)*
  - `test_mock_context_manager_cleanup_error_not_swallowed`
- **Gerçek Windows 11 Home Entegrasyon Testleri (`4/4 PASSED`, yalnız `%TEMP%` sentetik):**
  - `test_win_real_profile_lifecycle_non_admin_and_delete` *(`IsUserAnAdmin() == False`, profil oluşturma, SID türetme, `HKCU\...\Mappings` doğrulama ve silme)*
  - `test_win_real_temp_workspace_acl_grant_verify_preserve_and_revoke` *(idempotent grant, RWX maske ve `WRITE_DAC`/`WRITE_OWNER` yokluğu, alt klasör `sub/` kalıtımı, revoke sonrası `after_revoke_dacl == before_dacl`)*
  - `test_win_real_ntfs_junction_in_temp_workspace_blocked_fail_closed` *(gerçek `mklink /J` junction üzerinde `AppContainerAclError` ve dış klasör DACL temizliği)*
  - `test_win_real_context_manager_lifecycle_and_full_cleanup` *(context manager tam yaşam döngüsü ve profil+ACL temizliği)*

### 6.2 Tam Offline Regresyon (`pytest -v -m "not live"`)
Sonuç: **`163 passed, 6 deselected in 49.49s`** (`169` toplam testten `6` `@pytest.mark.live` LM Studio testi kapsam gereği hariç tutuldu; önceki `22` `test_phase17_1_job_object.py` testi dahil tüm `163` offline ve Windows testi geçti).

---

## 7. Yönetici Yetkisi Gereksinimi

- **Gerekmez.** Tüm canlı entegrasyon testleri `is_current_user_admin() == False` koşuluyla doğrulanmış, standart Windows 11 Home kullanıcı oturumunda UAC yükseltmesi olmadan çalışmıştır.

---

## 8. Açık Güvenlik Riskleri ve 9. Henüz Uygulanmayan Özellikler

### Henüz Uygulanmayan Özellikler (Sonraki Aşamalar)
1. **`STARTUPINFOEXW` + `SECURITY_CAPABILITIES` ile Gerçek Süreç Başlatma (`Phase 17.1B-2B`):** Bu aşamada süreç oluşturulmamaktadır; `windows_job.py` ile AppContainer token (`PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES`), `lpDesktop="Winsta0\Default"` ve `S:(ML;;NW;;;S-1-16-0)` pipe SDDL entegrasyonu sonraki aşamada yapılacaktır.
2. **İzole Python Runtime Staging (`Phase 17.1B-3`):** Python `3.13` çalışma zamanına (`RX` ACL) erişim ve `code_validator.py` entegrasyonu henüz uygulanmamıştır.
3. **AST Kara Listesi & Secret Redaction Genişletmesi:** Bu aşama kapsamında değildir.

### Açık Güvenlik Riskleri (Bu Aşama İtibarıyla Dürüst Değerlendirme)
- **Ağ ve Süreç-İçi Dosya İzolasyonu Henüz Çalışma Zamanında Etkin Değildir:** `windows_appcontainer.py` tek başına süreçleri AppContainer içinde başlatmadığından, ağ izolasyonu (`WinError 10013` / DNS engeli) ve kullanıcı profili reddi henüz `code_validator.py` alt süreçlerinde uygulanıyor **değildir**.
- **Alt Ağaçtaki Sonradan Oluşturulan Reparse Point Yarışı (TOCTOU):** `validate_temp_workspace_path()` ACL verilmeden önce alt ağacı tarar; ancak çoklu-işlemcili başka bir yetkili süreç aynı geçici klasörün içinde ACL verme anında sonradan junction oluşturursa diye `windows_appcontainer` çalışma sırasında da geçici klasöre `NtCreateFile(OBJ_DONT_REPARSE)` doğrulaması veya benzersiz tahmin edilemez `tempfile.mkdtemp` kullanımı önerilir.

---

## 10. Git Branch ve Working Tree Durumu

- **Aktif Branch:** `phase17.1-job-object`
- **Baz Commit:** `af2572d chore(agent-system): establish phase 17.0 verified baseline` *(commit veya push yapılmadı)*
- **Working Tree (`git status --short`):**
  - ` M code_validator.py` *(Phase 17.1A — değiştirilmedi)*
  - ` M engineering_runner.py` *(Phase 17.1A — değiştirilmedi)*
  - `?? PHASE17_1B_1_1_HARDENING_REPORT.md` *(Korundu)*
  - `?? PHASE17_1B_1_HANDLE_LIST_REPORT.md` *(Korundu)*
  - `?? PHASE17_1B_1_INDEPENDENT_AUDIT.md` *(Korundu)*
  - `?? PHASE17_1B_2A_APPCONTAINER_PROFILE_REPORT.md` *(Bu aşamada oluşturuldu)*
  - `?? PHASE17_1B_APPCONTAINER_DESIGN.md` *(Korundu)*
  - `?? PHASE17_OPEN_SOURCE_BENCHMARK.md` *(Korundu)*
  - `?? tests/test_phase17_1_appcontainer.py` *(Bu aşamada oluşturuldu)*
  - `?? tests/test_phase17_1_job_object.py` *(Korundu)*
  - `?? windows_appcontainer.py` *(Bu aşamada oluşturuldu)*
  - `?? windows_job.py` *(Korundu)*

---

**Durum:** Phase 17.1B-2A tamamlandı ve duruldu. Süreç başlatma, `windows_job.py` / `code_validator.py` entegrasyonu ve runtime staging sonraki aşamaya bırakılmıştır.

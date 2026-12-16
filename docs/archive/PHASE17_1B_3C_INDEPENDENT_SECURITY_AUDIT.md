# Phase 17.1B-3C — Bağımsız Entegrasyon Planı Güvenlik Denetimi

**Tarih:** 2026-12-02  
**Depo:** `M:\LocalAI\agent_system`  
**Branch / HEAD:** `phase17.1-job-object` / `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`  
**Denetim Kapsamı:** `PHASE17_1B_3C_INTEGRATION_PLAN.md` belgesinin mevcut kaynak kodla (`code_validator.py`, `windows_job.py`, `windows_appcontainer.py`, `runtime_staging.py`, `engineering_runner.py`, `model_router.py`, `PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md` ve ilgili test dosyaları) bağımsız güvenlik karşılaştırması.  
**Kısıt Uyumu:** Yalnızca inceleme yapılmıştır; hiçbir `.py` kaynak kodu, test dosyası, mevcut belge veya Git durumu değiştirilmemiştir; 3C kodlamasına başlanmamıştır.

---

## 1. Denetim Özeti ve Bulgu Tablosu

`PHASE17_1B_3C_INTEGRATION_PLAN.md`, Phase 17.1B-3A/3B altyapısını (`runtime_staging.py`, `windows_appcontainer.py`) `code_validator.py` ve `windows_job.py` akışına bağlamak için mimari olarak sağlam bir omurga sunmaktadır; ancak mevcut kaynak kodla birebir satır karşılaştırmasında **uygulama öncesinde kapatılması gereken 3 `HIGH`, 2 `MEDIUM`, 1 `LOW` ve 1 `INFO` düzeyinde güvenlik/tasarım açığı** tespit edilmiştir.

| Bulgu ID | Seviye | Kısa Başlık | İlgili Dosya / Satırlar | Durum (Öneri) |
|---|---|---|---|---|
| `AUD-3C-01` | **HIGH** | `JobLimits(kill_on_close=False)` veya `breakaway` dışı çağrıcı override'ının `KILL_ON_JOB_CLOSE` güvencesini devre dışı bırakabilmesi | `windows_job.py:49, 479-481`; `code_validator.py:237-238, 477-478` | Zorunlu düzeltme (implementasyon öncesi) |
| `AUD-3C-02` | **HIGH** | Workspace RWX ACL'inin çakışma kontrolünden önce verilmesi, `finally` içinde `main_failed=True` iken cleanup hatasının bastırılması ve ACL/altyapı hatasının Coder retry döngüsüne sokulması | `windows_job.py:1021-1033, 1061-1104`; `engineering_runner.py:546-558` | Zorunlu düzeltme (implementasyon öncesi) |
| `AUD-3C-03` | **HIGH** | `candidate_overrides` uzantı/ad filtresiz `.pth` / `sitecustomize.py` / `.dll` enjeksiyon yüzeyi ve `os.walk`/`is_symlink()` tabanlı yetersiz NTFS junction doğrulaması | `code_validator.py:217-220, 363-453`; `windows_job.py:905-957` | Zorunlu düzeltme (implementasyon öncesi) |
| `AUD-3C-04` | **MEDIUM** | Her doğrulamada `stage_runtime` çağrılmasının `runtime.lock(EXCLUSIVE)` ile paralel doğrulamaları seri hale getirip `LockFileEx` zaman aşımı DoS riski doğurması | `runtime_staging.py:1309, 1393`; Plan §2.1 & §3.2 Adım 1 | 3C ile birlikte kapatılmalı |
| `AUD-3C-05` | **MEDIUM** | `CreateProcessW(None, cmd_buf, ...)` çağrısında açık `lpApplicationName` verilmemesi ve `script_args[1:]` için workspace sınır doğrulamasının planda tanımlanmaması | `windows_job.py:728, 738-749`; Plan §2.1(2) | 3C ile birlikte kapatılmalı |
| `AUD-3C-06` | **LOW** | `engineering_runner.py` içinde `sec_checks` bayraklarının çalıştırma öncesi sabit `True` yazılması ve `appcontainer_enforced` raporunun başlangıçta yanlış pozitif riski | `engineering_runner.py:430-437, 649, 821, 916, 965`; Plan §2.3 | 3C ile birlikte kapatılmalı |
| `AUD-3C-07` | **INFO** | Public `run_in_job_object` (`windows_job.py:877`) ve `model_router.py` (`89, 112`) alt süreç yollarının 3C kapsam sınırı belgelendirmesi | `windows_job.py:877-902`; `model_router.py:88-112` | Bilgilendirme / kapsam dokümantasyonu |

---

## 2. Zorunlu 6 Güvenlik Kontrol Alanı İncelemesi (Kod Kanıtlı)

### 2.1 Process ve Job Object Güvenliği (`windows_job.py`)
- **`CREATE_SUSPENDED` ve atama sırası:** `_run_in_job_core` (`windows_job.py:731-801`) süreci `CREATE_SUSPENDED | CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT` ile oluşturur (`732-736`), `AssignProcessToJobObject(h_job, h_process)` başarılı olmadan `ResumeThread` çağırmaz (`769-801`). Atama başarısız olursa `api.TerminateProcess(h_process, 1)` çalıştırılır ve `JobObjectError` fırlatılır (`769-780`).
- **Breakaway engeli:** `JOBOBJECT_EXTENDED_LIMIT_INFORMATION.BasicLimitInformation.LimitFlags` içine `JOB_OBJECT_LIMIT_BREAKAWAY_OK` ve `JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK` eklenmez (`479-481`).
- **Handle inheritance:** `STARTF_USESTDHANDLES` altında `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` yalnızca `[h_in_read, h_out_write, h_err_write]` (AppContainer modunda, `639`) veya `[h_nul, h_out_write, h_err_write]` (`660`) handle'larına izin verir; okuma/stdin-yazma uçları `SetHandleInformation(..., HANDLE_FLAG_INHERIT, 0)` ile kalıtımdan çıkarılır (`531, 552`).
- **Timeout ve ağaç sonlandırma:** `WaitForSingleObject(h_process, timeout_ms) == WAIT_TIMEOUT` durumunda `TerminateJobObject(h_job, 1)` tüm süreç ağacını kapatır (`808-812`) ve `finally:` bloğu (`854-874`) tüm handle'ları kapatıp pipe reader thread'lerini `join(timeout=2.0)` ile toplar.
- **Açık risk:** Dışarıdan gelen `JobLimits.kill_on_close=False` geçilirse `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` eklenmez (`480-481`, bkz. **`AUD-3C-01`**).

### 2.2 Runtime Güvenliği (`runtime_staging.py`, `code_validator.py`)
- **Mevcut durum doğrulaması:** Şu anda `code_validator.py:241, 482` hâlâ `[sys.executable, ...]` ve `run_in_job_object` kullanmaktadır; `PRODUCTION_RUNTIME_SPEC` (`runtime_staging.py:249-304`) tüm 7 artifact digest ve `pinned_manifest_sha256` alanlarını `None` tutmaktadır.
- **Staging fail-closed kapısı:** `stage_runtime` (`runtime_staging.py:1241-1252`), `_validate_hex_sha256` aracılığıyla `pinned_manifest_sha256` ve artifact digest'leri `None` iken daha kilit/dizin açmadan `RuntimeIntegrityError` fırlatır.
- **`-I -B -X utf8` uyumu:** Plan §2.1(2) bu üç bayrağı zorunlu kılar ve `info.python_exe` dışı executable seçimini kapatır; ancak `CreateProcessW(None, cmd_buf, ...)` (`windows_job.py:738-740`) açık `lpApplicationName` kullanmadığı ve `script_args[1:]` sınır doğrulaması belirtilmediği için sıkılaştırılmalıdır (bkz. **`AUD-3C-05`**).

### 2.3 ACL ve AppContainer Yaşam Döngüsü (`windows_appcontainer.py`, `windows_job.py`)
- **Kilit sırası ve lease:** `acquire_runtime_lease` (`runtime_staging.py:1372-1405`) `runtime.lock(SHARED)` + `_ACTIVE_RUNTIME_LEASES` tutar; `AppContainerRuntimeAclSession` (`windows_appcontainer.py:1446-1553`) `require_active_lease=True` altında `runtime_acl.lock(EXCLUSIVE)` -> `_RUNTIME_STATE_LOCK` -> kilit içi `validate_runtime_dir_path` çalıştırır.
- **Çakışma ve hata raporlama farkı:** Plan §2.1(1), `run_in_appcontainer_job` içinde mevcut Adım 3 (`grant_workspace_acl`, `windows_job.py:1029`) **sonrasında** `AppContainerRuntimeAclSession` açmayı önermektedir. Oysa `AppContainerRuntimeAclSession.__enter__` workspace-runtime çakışma kontrolünü (`_assert_workspace_runtime_separated`, `windows_appcontainer.py:1471-1503`) `grant_workspace_acl` sonrasına bırakmak yerine **ACL yazılmadan önce** çalıştırılmalıdır (bkz. **`AUD-3C-02`**).
- **Revoke başarısızlığı:** `AppContainerRuntimeAclSession.__exit__` (`windows_appcontainer.py:1524-1552`) revoke hatasını `self.cleanup_error`, `_LOGGER.error(...)` ve gövde istisnası varsa `exc_val.add_note(...)` ile görünür kılar; ancak `run_in_appcontainer_job`'un kendi `finally:` bloğu (`windows_job.py:1061-1104`) `main_failed=True` iken kendi `cleanup_errors`'ını yutmaktadır (bkz. **`AUD-3C-02`**).

### 2.4 Ortam ve Kod Enjeksiyonu (`windows_appcontainer.py`, `code_validator.py`, `runtime_staging.py`)
- **Environment:** `build_appcontainer_env` (`windows_appcontainer.py:1778-1855`) `PYTHON*` / `PYTEST_*` enjeksiyonunu case-insensitive engeller ve `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` koyar; `_validate_extra_path_entry` (`1710-1775`) UNC/cihaz/drive-relative/ADS/workspace çakışmasını reddeder.
- **Workspace dosya & config sınırı:** Plan §2.2(4) `code_validator.py:380`'deki `pytest.ini`, `pyproject.toml`, `setup.cfg` kopyalamasını kaldırmayı doğru biçimde planlamaktadır; fakat mevcut `code_validator.py:402-453` içindeki `candidate_overrides` hâlâ `.py` / `.m` dışındaki key'lerin uzantısını veya `sitecustomize.py` / `.pth` / `.dll` gibi başlangıç dosyalarını engellememektedir (bkz. **`AUD-3C-03`**).

### 2.5 Hata Yönetimi ve Temizlik (`windows_job.py`, `engineering_runner.py`)
- Handle ve process temizliği `_run_in_job_core` (`windows_job.py:848-875`) içinde katıdır; `h_job` kapatıldığında `kill_on_close=True` çocuk süreçleri öldürür; `runtime.lock`/`runtime_acl.lock` OS çekirdeğince parent çöküşünde bırakılır ve `prune_orphaned_runtime_aces` ölü SID ACE'lerini temizler.
- Ancak `run_in_appcontainer_job` `finally:` bloğu `main_failed=True` iken `cleanup_errors` bilgisini loglamamaktadır (`windows_job.py:1103-1104`), ve `engineering_runner.py:556-558` altyapı/sandbox hatalarını test hatası gibi Coder retry döngüsüne beslemektedir (bkz. **`AUD-3C-02`**).

### 2.6 Geriye Dönük Uyumluluk
- **Tüm çağırıcılar:** Kökteki `.py` dosyaları tarandığında `code_validator` yürütme fonksiyonlarının üretim çağırıcıları yalnızca `engineering_runner.py` (`_run_tester`, `270, 278, 289`) ve `code_validator.py`'nin kendi `validate_pending_write` (`555, 562`) fonksiyonudur. `model_router.py` (`89, 112`) yalnızca lokal `lms` CLI'ını çalıştırır.
- **Test geçişi:** Phase 7/8/9/10/17.1-1 testleri için planın önerdiği ayrım (üretim varsayılanında sıfır fallback + gerçek CPython yoksa explicit `SKIPPED` + çok-ajanlı orkestratör testlerinde mock) güvenlik açısından doğru ve gerçekçidir.
- **API yönlendirme riski:** `windows_job.run_in_job_object` (`877`) public kalırsa gelecekteki yeni bir modül yanlışlıkla AppContainer'sız bu API'yi kullanabilir (bkz. **`AUD-3C-07`**).

---

## 3. Planın Doğru ve Eksiksiz Bulunan Bölümleri

1. **Zorunlu 13 adımlı yaşam döngüsü ve kilit sırası (`Plan §3.1-3.2`):** `acquire_runtime_lease` (`runtime.lock(SHARED)`) dış kabuğu altında `AppContainerRuntimeAclSession` (`runtime_acl.lock(EXCLUSIVE)`) yönetilmesi; `ACL revoke -> profil/workspace cleanup -> runtime lease bırakma` sırası 3B kapısıyla %100 tutarlıdır.
2. **Host `.venv` / `sys.executable` fallback'inin tamamen reddedilmesi (`Plan §1.2, §2.1, §2.2`):** Üretim varsayılanı olan `PRODUCTION_RUNTIME_SPEC` (`None` hash) altında koşulsuz fail-closed davranışı ve ortam değişkenli test bypass'ı eklenmemesi tam güvenlik ilkesine uygundur.
3. **Runner ve config izolasyonu (`Plan §1.2, §2.2`):** Yazılabilir workspace `_SANDBOX_RUNNER_TEMPLATE` (`code_validator.py:111-153`), `PYTHONPATH` (`471`), `-o cache_dir=` (`489`) ve config dosyası kopyalamanın (`380`) kaldırılıp immutable `<runtime_dir>\bootstrap\_sandbox_runner.py` ve `_pytest_bootstrap.py` (`PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"`, `-c sandbox_pytest.ini`, `--rootdir`, `-o addopts=`, `-p no:cacheprovider`, `--import-mode=importlib`) kullanımına geçilmesi tasarım belgesi (`F-B3-04`, `F-B3-07`, `N-B3-04`, `N-B3-05`) ile örtüşmektedir.
4. **Dürüst test ve CPython `SKIPPED` politikası (`Plan §4.2, §5`):** Gerçek CPython 3.13.15 bundle yokken canlı Python entegrasyon testinin atlandığının açıkça raporlanması ve mock/sentetik testlerin gerçek CPython kanıtı sayılmaması kuralı korunmuştur.

---

## 4. Güvenlik Bulguları

### `AUD-3C-01` — HIGH: `JobLimits.kill_on_close=False` ile `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` Korumasının Devre Dışı Kalabilmesi

1. **Sorunun açıklaması:** `JobLimits.kill_on_close` alanı `True` varsayılanına sahip olsa da (`windows_job.py:49`), `_configure_job_object` yalnızca `if limits.kill_on_close:` doğruysa `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` bayrağını set etmektedir (`480-481`). `code_validator.run_isolated_python_validation` (`238`) ve `run_workspace_pytest_sandbox` (`478`) dışarıdan gelen `job_limits` nesnesinde yalnızca `timeout_sec` değerini ezmekte, `kill_on_close`, `max_memory_mb`, `max_active_processes`, `cpu_rate_percent` ve `max_output_bytes` sınırlarının gevşetilmesine engel olmamaktadır.
2. **Etkilenen dosya ve satırlar:** `windows_job.py:49, 477-488`, `code_validator.py:210, 237-238, 349, 477-478`, `PHASE17_1B_3C_INTEGRATION_PLAN.md` (§2.1, §3.2 Adım 8 & §3.3).
3. **Gerçek saldırı veya hata senaryosu:** Üst çağırıcı veya yapılandırma yanlışlıkla `JobLimits(kill_on_close=False, timeout_sec=10.0)` geçirirse ve doğrulama sırasında parent host süreç ani sonlanırsa (`TerminateProcess`), Plan §3.3'ün varsaydığının aksine `h_job` kapandığında Windows çekirdeği AppContainer çocuk Python sürecini sonlandırmaz; yetim çocuk süreç ve buna bağlı SID yaşamaya devam eder.
4. **Olası etkisi:** Parent çöküşü sonrasında AppContainer child sürecinin arka planda asılı kalması, `prune_orphaned_runtime_aces`'in canlı SID nedeniyle ACE'yi kaldıramaması ve kaynak/işlem sızıntısı.
5. **Önerilen düzeltme:** `run_staged_python_in_appcontainer` (ve `code_validator` AppContainer yürütmeleri) içinde `eff_limits = replace(base_limits, kill_on_close=True)` zorunlu kılınmalı (veya `kill_on_close is False` ise fail-closed `JobObjectError` fırlatılmalıdır); ayrıca `ISOLATED_PYTHON_JOB_LIMITS` / `WORKSPACE_PYTEST_JOB_LIMITS` tavanlarından (`max_memory_mb`, `max_active_processes`, `max_output_bytes`, `timeout_sec`) büyük değerlerin sessizce kabul edilmemesi veya güvenli üst sınır uygulanması sağlanmalıdır.
6. **Zorunlu regresyon testi:** `JobLimits(kill_on_close=False)` verilse dahi `run_staged_python_in_appcontainer` çağrısının ya `JobObjectError` ile reddettiğini ya da `kill_on_close=True` zorlayarak parent `proc.kill()` sonrası çocuk sürecin OS tarafından öldürüldüğünü doğrulayan gerçek Windows testi.

---

### `AUD-3C-02` — HIGH: Workspace ACL Zamanlaması, `run_in_appcontainer_job` Cleanup Hata Maskelemesi ve Hatalı Altyapı Retry Döngüsü

1. **Sorunun açıklaması:** Üç bağlantılı hata/temizlik kusuru vardır:
   - (a) Plan §2.1(1)'e göre `AppContainerRuntimeAclSession` (dolayısıyla `_assert_workspace_runtime_separated`), mevcut `run_in_appcontainer_job` içindeki `grant_workspace_acl` (`windows_job.py:1029`) çağrısından **sonraya** konmaktadır.
   - (b) `windows_job.py:1103-1104` içindeki `if cleanup_errors and not main_failed: raise JobObjectError(...)` nedeniyle ana işlem başarısız olduğunda (`main_failed=True`) workspace ACL revoke, profil silme veya temp workspace silme hataları loglanmadan ve istisna notu eklenmeden tamamen gizlenmektedir.
   - (c) `engineering_runner.py:556-558` içinde `RuntimeStagingError` / `AppContainerError` / `JobObjectError` kaynaklı doğrulama reddi (`ok=False`) LLM Coder'a *"Test / Statik doğrulama başarısız"* geri bildirimiyle retry yaptırmaya devam etmektedir.
2. **Etkilenen dosya ve satırlar:** `windows_job.py:1021-1033, 1061-1104`, `engineering_runner.py:546-558`, `PHASE17_1B_3C_INTEGRATION_PLAN.md` (§2.1, §2.2, §2.3).
3. **Gerçek saldırı veya hata senaryosu:** `workspace` yanlışlıkla `runtime_dir` ile çakışan bir yol olarak verilirse mevcut akış önce `runtime_dir` üzerine kalıtsal RWX workspace ACL'i yazar (`1029`), ancak hemen ardından `AppContainerRuntimeAclSession.__enter__` çakışmayı yakalayıp hata verir; `finally:` (`1077-1085`) revoke sırasında ikinci bir hata olursa `main_failed=True` yüzünden gizlenir ve `runtime_dir` üzerinde RWX ACL artığı bırakabilir. Benzer şekilde `PRODUCTION_RUNTIME_SPEC` hash'leri `None` iken `engineering_runner` aynı talebi boşuna `max_attempts` kez LLM'e yeniden ürettirir.
4. **Olası etkisi:** Hatalı durumda temizlik arızasının fark edilememesi (stale RWX/RX ACL kalması) ve üretim altyapısı/bütünlük hatalarının kod hatası sanılıp gizlenmesi.
5. **Önerilen düzeltme:**
   - `runtime_dir` verildiğinde `validate_runtime_dir_path` ve workspace-runtime ayrım kontrolü (`_assert_workspace_runtime_separated`), `grant_workspace_acl` **öncesinde** yapılmalıdır.
   - `windows_job.py:1061-1104` içinde yakalanan aktif istisnaya `cleanup_errors` bilgisi `exc.add_note(...)` ve `_LOGGER.error(...)` ile mutlaka eklenmelidir (`main_failed=False` iken ise doğrudan `JobObjectError` yükseltilmeye devam edilir).
   - `ValidationResult` üzerine `infra_error: bool = False` (veya belirgin güvenlik/altyapı hatası bayrağı) eklenip `engineering_runner._run_tester` / döngüde fail-closed altyapı reddi durumunda boşuna Coder retry yapılmadan görevin durdurulması sağlanmalıdır.
6. **Zorunlu regresyon testi:** (a) Çakışan `workspace == runtime_dir` verildiğinde `grant_workspace_acl`'in hiç çağrılmadığını ve RWX ACL yazılmadığını kanıtlayan test; (b) `main_failed=True` + cleanup hatasında `_LOGGER.error` ve `__notes__` doğrulaması; (c) `RuntimeStagingError`/`AppContainerError` durumunda retry döngüsünün erken durduğunu kanıtlayan birim testi.

---

### `AUD-3C-03` — HIGH: `candidate_overrides` Dosya Türü/Başlangıç Dosyası Filtresizliği ve NTFS Reparse Kontrolünün Zayıf Kalması

1. **Sorunun açıklaması:** `code_validator.py:395-421, 442-453` içindeki `candidate_overrides` yalnızca `rel_cand` yolunun `ws_root` içinde olmasını kontrol eder (`relative_to`), ancak dosya uzantısı veya yasaklı başlangıç dosyası adına bakmaz. Eğer `cand_abs.suffix.lower()` `.py` veya `.m` değilse **statik kontrolü tamamen atlayıp** (`413-420`) sandbox içine keyfi dosya (ör. `sitecustomize.py`, `usercustomize.py`, `evil.pth`, `pytest.ini`, `pyproject.toml`, `vcruntime140.dll`, `evil.pyd`) yazabilir. Ayrıca `code_validator.py:369, 373` taramada yalnızca Python'ın `Path.is_symlink()` kontrolünü kullanmaktadır; Win32 NTFS reparse attribute (`0x0400`) taraması yapmaz ve `workspace_dir` altında bekleyen bir NTFS junction varsa `src_file.read_text()` üzerinden hedef dışındaki dosyaları sandbox'a kopyalayabilir.
2. **Etkilenen dosya ve satırlar:** `code_validator.py:217-220, 363-382, 395-453`, `PHASE17_1B_3C_INTEGRATION_PLAN.md` (§2.2(4)).
3. **Gerçek saldırı veya hata senaryosu:** Saldırgan veya hatalı ajan `candidate_overrides={"sitecustomize.py": "..."}`, `{"pyproject.toml": "..."}` veya `{"tests/evil.pth": "..."}` verirse `run_workspace_pytest_sandbox` bunları `sandbox_dir` içine yazar. Hatta `validate_python_static` geçse bile `sitecustomize.py` veya workspace içi `json.py` / `tests/conftest.py` ile yükleme sırası zorlanır; veya workspace'te oluşturulmuş bir NTFS junction'ı `is_symlink()` atlayarak host workspace dışındaki gizli bir `.py` dosyasını (`C:\Users\...\secret.py` -> workspace junction) sandbox içine okuyup test çıktısına sızdırabilir.
4. **Olası etkisi:** Sandbox kopyalama fazında workspace dışından host dosyası sızdırılması (junction dereferencing by host process) veya yasaklı `.pth`/config dosyalarının override kanalıyla sandbox'a sızması.
5. **Önerilen düzeltme:**
   - `run_workspace_pytest_sandbox`: `candidate_overrides` (ve `candidate_target`) için yalnızca `.py` / izinli metin dosyaları kabul edilmeli; `sitecustomize.py`, `usercustomize.py`, `*.pth`, `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`, `*.dll`, `*.exe`, `*.pyd`, ADS (`:`), Windows ayrılmış adları (`CON`, `NUL`, vb.) ve `runtime_staging._validate_windows_segment` kuralları kesinlikle reddedilmelidir.
   - Workspace taramasından önce `windows_appcontainer._assert_not_reparse_node(api, ws_root)` uygulanmalı ve her taranan alt dizin/dosya için gerçek Win32 reparse kontrolü (sadece `Path.is_symlink()` değil) yapılmalıdır; `workspace` veya alt dizinlerinde reparse point bulunursa `ValidationResult(ok=False, ...)` ile fail-closed reddedilmelidir.
   - `run_isolated_python_validation`: `filename` `.py` dışında ise sessizce `"candidate.py"`'ye düşmek yerine (`code_validator.py:218-219`) geçersiz/tehlikeli dosya adını reddetmelidir (en azından `sitecustomize.py`/`usercustomize.py` reddedilmelidir).
6. **Zorunlu regresyon testi:** (a) `candidate_overrides` üzerinden `pyproject.toml`, `evil.pth`, `sitecustomize.py`, `foo.dll` geçirildiğinde `ValidationResult(ok=False)` döndüğünü doğrulayan test; (b) Gerçek Windows `mklink /J` ile workspace içine konulan junction'ın `run_workspace_pytest_sandbox` tarafından reddedildiğini ve hedef dosyanın okunmadığını doğrulayan test.

---

### `AUD-3C-04` — MEDIUM: Her Doğrulamada `stage_runtime` Çağrılmasının Gereksiz `runtime.lock(EXCLUSIVE)` Rekabeti Oluşturması

1. **Sorunun açıklaması:** Plan §2.1(2) ve §3.2 Adım 1, `run_staged_python_in_appcontainer` içinde **her tekil doğrulama çağrısında** `stage_runtime(...)` çağrılmasını öngörmektedir. `stage_runtime` (`runtime_staging.py:1309`), runtime zaten mevcut olsa bile önce `runtime.lock` üzerinde `exclusive=True` kilit alır (`1309`) ve ardından `verify_staged_runtime` çalıştırır (`1315`). Aynı anda başka bir thread/süreç `acquire_runtime_lease` (`runtime.lock` `SHARED`, `1393`) tutarken yeni bir `run_staged_python_in_appcontainer` çağrısı gelirse `stage_runtime`'in `EXCLUSIVE` isteği çalışan AppContainer testi bitene dek bloklanır ve `lock_timeout_seconds` dolduğunda reddedilir.
2. **Etkilenen dosya ve satırlar:** `runtime_staging.py:1226-1319, 1372-1399`, `PHASE17_1B_3C_INTEGRATION_PLAN.md` (§2.1(2) & §3.2 Adım 1).
3. **Gerçek saldırı veya hata senaryosu:** İki paralel test/görev koşarken Süreç A 10 sn süren bir `acquire_runtime_lease` (`SHARED`) tutar; Süreç B doğrulama başlatırken `stage_runtime` (`EXCLUSIVE`) ister ve gereksiz yere bloklanır veya lock timeout'a düşer. Oysa runtime dizini diskte zaten mevcuttur.
4. **Olası etkisi:** Paralel `code_validator` veya çok-ajanlı çalıştırmalarda seri darboğaz ve sahte zaman aşımı hataları (DoS benzeri kilit çekişmesi).
5. **Önerilen düzeltme:** `run_staged_python_in_appcontainer` önce beklenen `expected_image_id` dizininin var olup olmadığını kontrol etmeli; mevcutsa doğrudan `acquire_runtime_lease` (`SHARED` — paralel okuyucularla tam uyumlu, ve içinde zaten `verify_staged_runtime` çalıştırıyor `1397`) almayı denemeli, **yalnızca** hedef imaj henüz diskte yoksa `stage_runtime(...)` (`EXCLUSIVE`) çağırıp ardından `acquire_runtime_lease` (`SHARED`) almalıdır. *(Not: İlk kez staging sırasında `stage_runtime` bitip exclusive kilit düştükten sonra `acquire_runtime_lease` kilidi tekrar paylaşılan biçimde alıp `verify_staged_runtime`'ı yine zorunlu koşar.)*
6. **Zorunlu regresyon testi:** İki paralel thread/sürecin önceden stage edilmiş aynı runtime üzerinde birbirini `lock_timeout_seconds` beklemeden eşzamanlı `run_staged_python_in_appcontainer` / `acquire_runtime_lease` çalıştırabildiğini kanıtlayan eşzamanlılık testi.

---

### `AUD-3C-05` — MEDIUM: `CreateProcessW` `lpApplicationName` Eksikliği ve `script_args` Yük Sınırı Doğrulaması

1. **Sorunun açıklaması:** `_run_in_job_core` (`windows_job.py:728, 738-749`), `CreateProcessW(None, cmd_buf, ...)` biçiminde `lpApplicationName=None` ile süreç başlatmaktadır. Plan §2.1(2) `args[0]` olarak `info.python_exe` kontrolü öngörse de `script_args[1:]` için path confinement kuralı belirtmemiştir ve `lpApplicationName` açıkça `str(info.python_exe)` olarak bağlanmamaktadır.
2. **Etkilenen dosya ve satırlar:** `windows_job.py:728, 738-749`, `PHASE17_1B_3C_INTEGRATION_PLAN.md` (§2.1(2)).
3. **Gerçek saldırı veya hata senaryosu:** `args[0]` içinde boşluk veya hatalı alıntılama olması durumunda `lpApplicationName=None` Win32 komut satırı ayrıştırma belirsizliğine açıktır; ayrıca `run_staged_python_in_appcontainer` genel bir public API olacaksa başka bir çağırıcının `script_args=["_sandbox_runner.py", "C:\\Windows\\...\\something.py"]` gibi workspace dışı bir hedef geçirmesi engellenmelidir.
4. **Olası etkisi:** Yanlış/beklenmeyen yol çözümleme riski veya bootstrap runner'a workspace dışı bir hedef dosya argümanı geçirilmesi.
5. **Önerilen düzeltme:**
   - `_run_in_job_core` içinde AppContainer / staged Python modunda opsiyonel `application_name: str | Path | None = None` parametresi desteklenip `run_staged_python_in_appcontainer` için `lpApplicationName = str(info.python_exe)` açıkça geçirilmelidir.
   - `run_staged_python_in_appcontainer` içinde `script_args`: `("_sandbox_runner.py", target_py)` veya `("_pytest_bootstrap.py", ws_dir[, src_dir])` şemasıyla doğrulanmalı ve verilen tüm dosya/dizin argümanlarının `eff_ws` içinde + reparse-free olduğu doğrulanmalıdır.
6. **Zorunlu regresyon testi:** `run_staged_python_in_appcontainer`'a workspace dışındaki bir `.py` argümanı veya bootstrap dışındaki bir script adı (`"-c"`, `"evil.py"`) geçirildiğinde süreç başlatılmadan reddedildiğini doğrulayan birim/Windows testi.

---

### `AUD-3C-06` — LOW: `engineering_runner.py` İçinde `sec_checks` Raporlama Alanlarının Yürütme Öncesi Sabitlenmesi

1. **Sorunun açıklaması:** `engineering_runner.py:430-437` içinde `sec_checks` sözlüğü doğrulama daha hiç koşmadan `"sandbox": True, "job_object_enforced": True` olarak sabitlenmektedir. Plan §2.3 `res.appcontainer_enforced` bilgisini rapora eklemeyi hedefler; ancak `last_test_res.ok == False` veya statik/MATLAB yoluna düşüldüğünde gerçek yürütme durumunun doğru yansıtılması gerekir.
2. **Etkilenen dosya ve satırlar:** `engineering_runner.py:260-301, 430-437, 649, 821, 916, 965`, `PHASE17_1B_3C_INTEGRATION_PLAN.md` (§2.3).
3. **Gerçek saldırı veya hata senaryosu:** Doğrulama `PRODUCTION_RUNTIME_SPEC` nedeniyle reddedildiğinde (`appcontainer_enforced=False`) rapor sözlüğünün hâlâ gerçekte sandbox çalıştırması yapılmış gibi görünmesi denetim izini yanıltır.
4. **Olası etkisi:** Yanıltıcı güvenlik telemetrisi (gerçekte AppContainer çalışmadığı halde `appcontainer_enforced` veya `job_object_enforced` bilgisinin yanlış yorumlanması).
5. **Önerilen düzeltme:** `sec_checks["appcontainer_enforced"] = False` ile başlanmalı ve yalnızca `_run_tester` gerçek sandbox Python/pytest doğrulaması yapıp `last_test_res.appcontainer_enforced is True` döndürdüğünde `True` olarak güncellenmelidir.
6. **Zorunlu regresyon testi:** `EngineeringRunner` başarısız/fail-closed `ValidationResult(appcontainer_enforced=False)` ve başarılı `ValidationResult(appcontainer_enforced=True)` durumlarında `sec_checks["appcontainer_enforced"]` değerini doğrulayan birim testi.

---

### `AUD-3C-07` — INFO: `windows_job.run_in_job_object` Public Yüzeyi ve `model_router.py` Sınır Notu

1. **Sorunun açıklaması:** Depodaki taramada `sys.executable` ve `run_in_job_object` üretim çağrılarının tamamı `code_validator.py` içinde yer almaktadır; `model_router.py:89, 112` yalnızca LLM CLI (`lms`) çağrısı yapar (untrusted kod değildir). Ancak `windows_job.run_in_job_object` (`windows_job.py:877`) public kaldığı sürece ileride başka modüller tarafından AppContainer'sız Python çalıştırmak için kullanılma ihtimali vardır.
2. **Etkilenen dosya ve satırlar:** `windows_job.py:877-902`, `model_router.py:88-112`, `PHASE17_1B_3C_INTEGRATION_PLAN.md` (§1 & §6).
3. **Gerçek saldırı veya hata senaryosu:** İleride eklenecek yeni bir yardımcı modülün `run_in_appcontainer_job` / `run_staged_python_in_appcontainer` yerine `run_in_job_object` çağırması.
4. **Olası etkisi:** AppContainer izolasyonu olmadan normal kullanıcı token'ında süreç başlatılması.
5. **Önerilen düzeltme:** `run_in_job_object` docstring'inde ve planın API sınırında *"untrusted kod/Python yürütmesi için KULLANILAMAZ; yalnız düşük seviyeli test/sistem yardımcısıdır"* uyarısı açıkça sabitlenmeli ve Phase 17.1-1 testleri (`test_phase17_1_job_object.py`) dışında üretim kodunda sıfır referans kuralı korunmalıdır.
6. **Zorunlu regresyon testi:** Statik/AST veya kod tabanı kontrolünde üretim modüllerinin (`windows_job.py` ve testler hariç) `run_in_job_object` ve `sys.executable` kullanmadığını doğrulayan kontrol testi.

---

## 5. Sonuç Kararı: **`CONDITIONAL GO`**

Mevcut [PHASE17_1B_3C_INTEGRATION_PLAN.md](file:///M:/LocalAI/agent_system/PHASE17_1B_3C_INTEGRATION_PLAN.md) tasarımının ana mimarisi (13 adımlı yaşam döngüsü, host `.venv` fallback yasağı, `PRODUCTION_RUNTIME_SPEC` fail-closed kapısı, immutable `bootstrap/` ve test geçiş politikası) **doğrudur**; ancak `AUD-3C-01`, `AUD-3C-02` ve `AUD-3C-03` **HIGH** bulguları mevcut kaynak kodda fiilen açık kaldığından doğrudan `GO` verilememektedir.

### 3C Implementasyonu İçin Zorunlu Koşullar
1. **`AUD-3C-01` (HIGH) kapatılmalı:** `run_staged_python_in_appcontainer` / `code_validator` içinde `kill_on_close=True` zorunlu kılınmalı (gevşetme reddedilmeli) ve limit tavanları korunmalıdır.
2. **`AUD-3C-02` (HIGH) kapatılmalı:** `run_in_appcontainer_job` içinde workspace-runtime ayrım doğrulaması `grant_workspace_acl` **öncesine** alınmalı; `finally:` içindeki cleanup hataları `main_failed=True` olsa dahi log + `add_note` ile görünür kılınmalı; `engineering_runner` altyapı/ACL/staging reddi üzerine Coder retry döngüsüne girmemelidir.
3. **`AUD-3C-03` (HIGH) kapatılmalı:** `candidate_overrides` uzantı/yasaklı dosya (`sitecustomize.py`, `.pth`, config, DLL/PYD) reddi eklenmeli ve workspace taramasında gerçek Win32 NTFS reparse point kontrolü zorunlu tutulmalıdır.
4. **`AUD-3C-04` (MEDIUM), `AUD-3C-05` (MEDIUM) ve `AUD-3C-06` (LOW) kapatılması önerilir:** İlk mevcut-runtime-varsa `acquire_runtime_lease` (`SHARED`) yolunu kullanarak gereksiz `EXCLUSIVE` kilit rekabetini önleme, `CreateProcessW`'de açık `lpApplicationName` + `script_args` workspace doğrulaması ve `sec_checks["appcontainer_enforced"]` dinamik güncellenmesi 3C implementasyon paketine dahil edilmelidir.

---

## 6. Git Durumu Doğrulaması

Bu denetim boyunca yalnızca `PHASE17_1B_3C_INDEPENDENT_SECURITY_AUDIT.md` oluşturulmuştur; hiçbir kaynak kod, test dosyası veya tasarım belgesi değiştirilmemiştir.

- **`HEAD`:** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`
- **`git diff --check`:** `GIT_DIFF_CHECK_EXIT=0`
- **`git status --short`:**
  ```text
   M tests/test_phase17_1_appcontainer_process.py
   M windows_appcontainer.py
  ?? PHASE17_1B_3A_FINAL_HARDENING_REPORT.md
  ?? PHASE17_1B_3A_FINAL_INDEPENDENT_REVIEW.md
  ?? PHASE17_1B_3A_INDEPENDENT_CODE_AUDIT.md
  ?? PHASE17_1B_3A_REMEDIATION_REPORT.md
  ?? PHASE17_1B_3B_AUDIT_REMEDIATION_REPORT.md
  ?? PHASE17_1B_3B_FINAL_GATE_CLOSURE.md
  ?? PHASE17_1B_3B_FINAL_VERIFICATION.md
  ?? PHASE17_1B_3B_INDEPENDENT_SECURITY_AUDIT.md
  ?? PHASE17_1B_3B_RUNTIME_ACL_REPORT.md
  ?? PHASE17_1B_3C_INDEPENDENT_SECURITY_AUDIT.md
  ?? PHASE17_1B_3C_INTEGRATION_PLAN.md
  ?? PHASE17_1B_3_FINAL_GO_GATE_REVIEW.md
  ?? PHASE17_1B_3_INDEPENDENT_SECURITY_AUDIT.md
  ?? PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md
  ?? PHASE17_1B_3_SECOND_INDEPENDENT_AUDIT.md
  ?? runtime_staging.py
  ?? tests/test_phase17_1_runtime_acl.py
  ?? tests/test_phase17_1_runtime_staging.py
  ```


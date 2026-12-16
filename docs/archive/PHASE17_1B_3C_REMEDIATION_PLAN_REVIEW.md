# Phase 17.1B-3C Security Remediation Plan — Independent Review

**Tarih:** 2026-12-02  
**Depo:** `M:\LocalAI\agent_system`  
**Branch / HEAD:** `phase17.1-job-object` / `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`  
**İncelenen Belge:** `PHASE17_1B_3C_SECURITY_REMEDIATION_PLAN.md` (`334` satır)  
**Kısıt Uyumu:** Yalnızca inceleme yapılmıştır; kaynak kod, test dosyaları ve mevcut raporlar değiştirilmemiştir; 3C kodlamasına başlanmamıştır; Git mutasyonu yapılmamıştır.

---

## 1. İnceleme Özeti ve Karar: **`GO`**

`PHASE17_1B_3C_SECURITY_REMEDIATION_PLAN.md`, önceki denetimde tespit edilen tüm `HIGH` bulguları (`AUD-3C-01`, `AUD-3C-02`, `AUD-3C-03`) ve `MEDIUM`/`LOW`/`INFO` bulgularını (`AUD-3C-04..07`) 3A/3B kilit sırasını bozmadan ve genel amaçlı `run_in_job_object` API'sini kırmadan kapatmaktadır.

- **Açık `CRITICAL` / `HIGH` bulgu sayısı:** **`0`** (`0 CRITICAL`, `0 HIGH`)
- **Uygulama netleştirme bulguları:** **`3 MEDIUM`**, **`1 LOW`** (`REV-3C-01` .. `REV-3C-04` — hiçbiri mimari engel veya açık `HIGH` güvenlik açığı değildir; 3C kodlaması sırasında doğrudan uygulanacak netleştirme maddeleridir).
- **Karar:** **`GO`** — `REV-3C-01` .. `REV-3C-04` uygulama kuralları dahil edilerek Phase 17.1B-3C implementasyonuna geçilebilir.

---

## 2. Zorunlu 12 Doğrulama Kriteri Matrisi

| # | Doğrulama Maddesi | Plan Konumu | Değerlendirme | Durum |
|---|---|---|---|---|
| **1** | `kill_on_close=True` zorunluluğunun yalnızca staged Python yürütmesine uygulanması ve genel `run_in_job_object` uyumluluğu | `§2.1` (`38-51`) | Genel `run_in_job_object` korunur; `run_staged_python_in_appcontainer` ve `code_validator` içinde `kill_on_close=False` fail-closed reddedilir. | **DOĞRULANDI** |
| **2** | Job Object limit tavanlarının mevcut güvenlik limitlerini düşürmeden korunması | `§2.1` (`42, 50`) | `ISOLATED_PYTHON_JOB_LIMITS` / `WORKSPACE_PYTEST_JOB_LIMITS` korunur, yükseltme ve `cpu_rate_percent=None` reddedilir. *Küçük ek netleştirme (`REV-3C-04`): `timeout_sec` için de açık üst tavan tanımlanmalı.* | **DOĞRULANDI** *(+ `REV-3C-04`)* |
| **3** | Workspace/runtime ayrımının bütün ACL grant işlemlerinden önce yapılması | `§1.1` (`23`), `§2.2` (`74-76`) | `grant_workspace_acl` öncesinde `validate_runtime_dir_path` + `_assert_workspace_runtime_separated` çalıştırılır; ardından kilit içinde tekrar doğrulanır. | **DOĞRULANDI** |
| **4** | Cleanup hatalarının ana istisnayı gizlememesi ve ana istisna yokken çağırana aktarılması | `§2.2` (`77-80`), `§6` (`286`) | `main_exc` tutulur; `finally:` içinde `cleanup_errors` varsa `_LOGGER.error` loglanır, `main_exc` varken `add_note(...)` eklenir, `main_exc is None` iken `raise JobObjectError(...)` yükseltilir. | **DOĞRULANDI** |
| **5** | `infrastructure_error` sınıflandırmasının açık ve eksiksiz olması (staging/manifest, lease/lock, AC/ACL, Job/process creation, timeout/termination vs. kullanıcı kodu) | `§2.2` (`81-86`), `§6` (`287`) | Staging, lease/lock, AC/ACL, Job/process creation (`RuntimeStagingError`, `AppContainerError`, `JobObjectError`) -> `infrastructure_error=True`; kullanıcı kodunun syntax/AST/import/test hatası ve normal timeout -> `False`. *Netleştirme (`REV-3C-01`): `TerminateJobObject` başarısız olursa da `JobObjectError` / `infrastructure_error=True` yapılmalı.* | **KOŞULLU UYGUN** *(+ `REV-3C-01`)* |
| **6** | Coder retry davranışının yalnızca düzeltilebilir model/çıktı hatalarında devam etmesi | `§2.2` (`85-86`) | `engineering_runner.py` içinde `infrastructure_error=True` iken `continue` kesilip `_fail_report` dönülür; test/syntax/normal timeout'ta retry sürer. | **DOĞRULANDI** |
| **7** | `candidate_overrides` allowlist'inin gerçek proje gereksinimlerini bozmayacak biçimde tasarlanması | `§2.3` (`124, 138-141`) | Çok-dosyalı planlarda (`.py` + olası `.m` planları) nasıl davranılacağı plan metninde soru işaretli bırakılmış; *netleştirme (`REV-3C-02`)* ile karar kesinleştirilmelidir. | **KOŞULLU UYGUN** *(+ `REV-3C-02`)* |
| **8** | `tests/conftest.py` ve meşru `.py` korunurken `.pth`, `sitecustomize.py`, `usercustomize.py`, DLL/PYD ve config enjeksiyonunun engellenmesi | `§2.3` (`120-126, 144, 146`) | Denylist tüm hedeflenen tehlikeli dosyaları engeller; `tests/conftest.py` ve `.py` korunur; Unicode NFC + casefold çakışmaları ve ADS reddedilir. | **DOĞRULANDI** |
| **9** | Win32 reparse point/junction denetiminin ACL verilmeden ve dosya okunmadan önce uygulanması | `§2.2` (`74-76`), `§2.3` (`127-132`) | `_assert_not_reparse_node` (`GetFileAttributesW` `0x0400`) hem `ws_root`/alt klasör okumadan önce hem de `runtime_dir` ACL öncesi uygulanır; `is_symlink()` tek başına yeterli görülmez. | **DOĞRULANDI** |
| **10** | Runtime lock sırasının 3A/3B tasarımıyla tam uyumlu olması | `§1.1` (`21-24`), `§7` (`300`) | `runtime.lock -> runtime_acl.lock -> _RUNTIME_STATE_LOCK -> _PROFILE_LIFECYCLE_LOCK` sırası korunur; kilit ters çevirme yoktur. | **DOĞRULANDI** |
| **11** | `acquire_runtime_lease` hızlı yolunun manifest/image doğrulamasını atlamaması ve stage/prune ile yarış oluşturmaması | `§1.1` (`24`), `§3.1` (`163-170`) | `acquire_runtime_lease` içindeki `verify_staged_runtime` tam doğrulama yapar; kurcalanmış imajda tekrar stage etmez. *Netleştirme (`REV-3C-03`): `candidate_dir.exists()` ile kilit arası nadir `prune` yarışında yalnızca dizin silindiyse `stage_runtime` fallback'i eklenmeli.* | **KOŞULLU UYGUN** *(+ `REV-3C-03`)* |
| **12** | `CreateProcessW` için açık `lpApplicationName`, doğru quoting ve argüman doğrulaması | `§3.2` (`195-205, 214-215`) | `_run_in_job_core(..., application_name=...)` `lpApplicationName=str(info.python_exe)` bağlar; `list2cmdline` quoting korunur; Mod A / Mod B ayrımı normal argümanları gelişigüzel path sanmaz. | **DOĞRULANDI** |

---

## 3. Test Planı Denetimi

Plan yalnız mock testlere dayanmamaktadır; gerçek Windows OS mekanizmaları için somut testler tanımlanmıştır:

| Zorunlu Test Alanı | Plan Referansı | Gerçek OS / Mock Ayrımı Değerlendirmesi |
|---|---|---|
| **Job Object `kill_on_close` gerçek Windows testi** | `§2.1` (`56`), `§6` (`283`) | Parent `subprocess.Popen` `proc.kill()` ile child AppContainer Python'ın Windows çekirdeğince sonlandırılmasını gerçek OS üzerinde doğrular. Yeterli. |
| **ACL grant öncesi workspace/runtime çakışması** | `§2.2` (`98`), `§6` (`285`) | Çakışan yol ve junction ile `grant_workspace_acl` ve `grant_runtime_readonly_acl` çağrılarının `0` kaldığını ve DACL değişmediğini gerçek Windows + mock sayacıyla doğrular. Yeterli. |
| **Reparse/junction gerçek Windows testi** | `§2.3` (`145`), `§6` (`290`) | Gerçek `mklink /J` ile workspace içine junction koyup hedef dosyanın okunmadan reddedildiğini doğrular. Yeterli. |
| **Retry döngüsünde fatal altyapı hatası testi** | `§2.2` (`100`), `§6` (`287`) | `EngineeringRunner` üstünde `infrastructure_error=True` iken LLM Coder tekrarının `0` kez (toplam `1` çağrı) olduğunu ve `False` iken retry sürdüğünü doğrular. Yeterli. |
| **Runtime lease ve stage/prune eşzamanlılık testi** | `§3.1` (`180-181`) | Eşzamanlı `SHARED` lease paylaşımı ve tamper tespitini içerir; `REV-3C-03` gereği buna **ayrı süreçte `prune_old_runtimes` / `prune_orphaned_runtime_aces` yarış doğrulaması** da açıkça bağlanmalıdır. |
| **Gerçek CPython artifact yokken canlı testin `SKIPPED` olması** | `§5` (`273-274`), `§7` (`299`) | Sentetik runtime ile çalışan testlerin gerçek CPython kanıtı sayılmaması ve canlı CPython 3.13.15 testinin `SKIPPED` raporlanması kuralı açıkça tanımlıdır. Yeterli. |

---

## 4. Tespit Edilen Bulgular (`REV-3C-01` .. `REV-3C-04`)

### `REV-3C-01` — MEDIUM: Process Termination Hatasının (`TerminateJobObject`) Normal Timeout'tan Ayrılması
- **Önem seviyesi:** **MEDIUM**
- **Etkilenen plan bölümü:** `§2.2` (satır `83, 86`)
- **Gerekçe:** Plan, normal aday kod timeout'u (`timed_out=True`) ile altyapı/sonlandırma hatalarını ayırmış; ancak mevcut `windows_job.py:811` içindeki `api.TerminateJobObject(h_job, 1)` ve `812` içindeki `WaitForSingleObject(h_process, 5000)` dönüş değerlerini incelememiştir. Eğer timeout sonrasında `TerminateJobObject` `0` dönerse veya `WaitForSingleObject(h_process, 5000)` `WAIT_TIMEOUT`/`WAIT_FAILED` verirse süreç ağacı güvenli sonlandırılmış sayılmaz — bu artık kullanıcı kodu timeout'u değil **fatal sonlandırma/Job Object arızasıdır** ve Coder retry döngüsünde yeniden denenmemelidir.
- **Gerekli düzeltme:** `windows_job.py` `_run_in_job_core` (`808-816`) içinde timeout sonrası `TerminateJobObject(h_job, 1)` başarısız olursa veya `WaitForSingleObject(h_process, 5000) != WAIT_OBJECT_0` ise `JobObjectError(...)` fırlatılmalıdır (`code_validator` bunu yakalayıp `infrastructure_error=True` yapar; normal başarılı timeout sonlandırması ise `timed_out=True, infrastructure_error=False` kalır).

### `REV-3C-02` — MEDIUM: `candidate_overrides` Allowlist / Çok-Dosyalı Plan Politikasının Kesinleştirilmesi
- **Önem seviyesi:** **MEDIUM**
- **Etkilenen plan bölümü:** `§2.3` (satır `120-124`)
- **Gerekçe:** Satır `124` tasarım kararını soru işaretli biçimde açık bırakmaktadır (`"...yerine, en dar güvenli yaklaşım olarak yalnızca .py..."`). Eğer bir mühendislik görevi aynı `plans` listesinde hem `.py` hem `.m` dosyası üretirse `engineering_runner.py:263-264` tüm `plans` girdilerini `candidate_overrides` sözlüğüne koymaktadır; `.m` dosyası `.py` kısıtı yüzünden gereksiz yere `run_workspace_pytest_sandbox`'ı düşürebilir ya da tam tersi bilinmeyen uzantılar sızabilir.
- **Gerekli düzeltme:** Kural 3C kodlaması için tek bir kesin sözleşmeye bağlanmalıdır:
  1. `candidate_overrides` / `candidate_target` içinde **denylist** (`sitecustomize.py`, `usercustomize.py`, `*.pth`, `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`, `config.json`, `*.dll`, `*.pyd`, `*.exe`, `*.so`, `*.bat`, `*.cmd`, `*.ps1`) her koşulda **fail-closed reddedilir**.
  2. **Allowlist:** Yalnızca `.py` (Python AST + pytest sandbox kopyası) ve `.m` (yalnızca `validate_matlab_static` ile doğrulanır, pytest `sandbox_dir` kopyasına **yazılmaz**) veya zararsız veri gerekiyorsa açık statik metin uzantıları kabul edilir; tüm diğer bilinmeyen uzantılar reddedilir.

### `REV-3C-03` — MEDIUM: `acquire_runtime_lease` Hızlı Yolunda Check-Then-Acquire `prune` Yarışı ve Concurrency Testi Kapsamı
- **Önem seviyesi:** **MEDIUM**
- **Etkilenen plan bölümü:** `§3.1` (satır `166-169, 180`)
- **Gerekçe:** `run_staged_python_in_appcontainer` içinde `candidate_dir.exists()` (`167`) kilit **dışında** kontrol edilip ardından `acquire_runtime_lease` (`runtime.lock(SHARED)`) çağrılmaktadır. İki satır arasında başka bir bakım süreci `prune_old_runtimes` (`runtime.lock(EXCLUSIVE)`) çalıştırıp henüz leasesiz eski `candidate_dir` klasörünü silebilir; bu durumda `acquire_runtime_lease` içindeki `must_exist=True` fail edip hata verecektir. Buna karşın `candidate_dir` **hâlâ varsa** ama tamper edildiyse kesinlikle yeniden stage edilmemelidir. Ayrıca `§3.1` test listesi (`180`) yalnızca eşzamanlı `SHARED` lease testini yazmış, `stage`/`prune` yarış doğrulamasını ayrıca belirtmemiştir.
- **Gerekli düzeltme:**
  - Hızlı yolda `candidate_dir.exists()` iken `acquire_runtime_lease` çağrılır; **yalnızca** `not candidate_dir.exists()` ise (veya kilit alındıktan sonraki `FileNotFoundError` / `must_exist` eksikliği tam bir concurrent prune nedeniyle dizinin artık olmamasından kaynaklandıysa) `stage_runtime` fallback'i yapılır; dizin varken oluşan herhangi bir hash/manifest/reparse hatası ise **asla yeniden stage edilmez, doğrudan `RuntimeIntegrityError` yükseltilir**.
  - Test planına gerçek 2 süreçli/thread'li `(stage/lease) vs prune` yarışı eklenmelidir.

### `REV-3C-04` — LOW: `JobLimits.timeout_sec` Üst Tavan Eksikliği
- **Önem seviyesi:** **LOW**
- **Etkilenen plan bölümü:** `§2.1` (satır `42`)
- **Gerekçe:** Plan `max_memory_mb`, `max_active_processes`, `max_output_bytes` ve `cpu_rate_percent` için tavan belirtmiş ancak `timeout_sec` için üst sınır yazmamıştır (`code_validator.py:238` keyfi büyük `timeout_sec=3600` değerini aynen alır). Uzun süreli bekleme `runtime.lock(SHARED)`'ı uzun süre tutarak `prune` ve bakım işlemlerini bloklayabilir.
- **Gerekli düzeltme:** `code_validator` ve `run_staged_python_in_appcontainer` içinde mantıklı bir `timeout_sec` tavanı (ör. `<= 60.0` sn veya yapılandırılmış sabit üst limit) uygulanmalı; üstü fail-closed reddedilmelidir.

---

## 5. 3C Başlangıcı İçin Nihai Karar: **`GO`**

Plan üzerindeki **tüm `HIGH` ve `CRITICAL` riskler kapatılmıştır (`0 HIGH`, `0 CRITICAL`)**. Yukarıdaki 4 iyileştirme notunun (`REV-3C-01..04`) 3C kodlamasında doğrudan uygulanması şartıyla **Phase 17.1B-3C implementasyonuna geçilmesine onay verilmiştir (`GO`)**.

---

## 6. Git Durumu Doğrulaması

Kaynak kod, test dosyaları ve önceki raporlar değiştirilmemiştir; yalnızca `PHASE17_1B_3C_REMEDIATION_PLAN_REVIEW.md` oluşturulmuştur.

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
  ?? PHASE17_1B_3C_REMEDIATION_PLAN_REVIEW.md
  ?? PHASE17_1B_3C_SECURITY_REMEDIATION_PLAN.md
  ?? PHASE17_1B_3_FINAL_GO_GATE_REVIEW.md
  ?? PHASE17_1B_3_INDEPENDENT_SECURITY_AUDIT.md
  ?? PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md
  ?? PHASE17_1B_3_SECOND_INDEPENDENT_AUDIT.md
  ?? runtime_staging.py
  ?? tests/test_phase17_1_runtime_acl.py
  ?? tests/test_phase17_1_runtime_staging.py
  ```


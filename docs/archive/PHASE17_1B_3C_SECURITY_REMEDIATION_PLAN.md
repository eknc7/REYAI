# Phase 17.1B-3C — Pre-Implementation Security Remediation Plan

**Tarih:** 2026-12-02  
**Depo:** `M:\LocalAI\agent_system`  
**Branch / HEAD:** `phase17.1-job-object` / `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`  
**Referanslar:** `PHASE17_1B_3C_INTEGRATION_PLAN.md`, `PHASE17_1B_3C_INDEPENDENT_SECURITY_AUDIT.md`, `PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md`  
**Kısıt Uyumu:** Yalnızca tasarım ve iyileştirme planıdır; **hiçbir `.py` kaynak kodu veya test dosyası değiştirilmemiştir**; Git mutasyonu yapılmamıştır.

---

## 1. Genel Çerçeve, Kilit Hiyerarşisi ve Çakışma Doğrulaması

Bu plan, `PHASE17_1B_3C_INDEPENDENT_SECURITY_AUDIT.md` içinde tespit edilen **3 `HIGH` (`AUD-3C-01..03`), 2 `MEDIUM` (`AUD-3C-04..05`), 1 `LOW` (`AUD-3C-06`) ve 1 `INFO` (`AUD-3C-07`)** bulgusunu 3C kodlamasıyla çakışmadan, tek bir tutarlı uygulama sırasıyla kapatmak için hazırlanmıştır.

### 1.1 Değişecek Modüller Arası Çakışma ve Kilit Sırası Doğrulaması
- **Paylaşılan dosya etkileşimleri:**
  - `windows_job.py`: `_run_in_job_core` (`AUD-3C-05`), `run_in_appcontainer_job` (`AUD-3C-02`), yeni `run_staged_python_in_appcontainer` (`AUD-3C-01`, `AUD-3C-04`, `AUD-3C-05`), `run_in_job_object` docstring (`AUD-3C-07`). Dört değişiklik de farklı katman/parametre sınırındadır; birbirini ezmez.
  - `code_validator.py`: `ValidationResult` + `StagedRuntimeConfig` (`AUD-3C-02`), `run_isolated_python_validation` & `run_workspace_pytest_sandbox` dosya/junction/override sertleştirmesi (`AUD-3C-03`), `JobLimits` zorunlu tavan/bayrak doğrulaması (`AUD-3C-01`).
  - `engineering_runner.py`: `sec_checks` başlangıç/güncelleme (`AUD-3C-06`) ve altyapı hatasında retry kesme (`AUD-3C-02`).
  - `windows_appcontainer.py` ve `runtime_staging.py`: Mevcut 3A/3B kilit sırası ve API'leri değiştirilmez; mevcut doğrulanmış yardımcılar (`_assert_not_reparse_node`, `_assert_workspace_runtime_separated`, `acquire_runtime_lease`, `stage_runtime`, `_validate_windows_segment`) doğrudan yeniden kullanılır.
- **Kilit sırası invariantı (değişmez):**
  `runtime.lock (SHARED/EXCLUSIVE)` $\rightarrow$ `runtime_acl.lock (EXCLUSIVE)` $\rightarrow$ `runtime_staging._RUNTIME_STATE_LOCK (RLock)` $\rightarrow$ `windows_appcontainer._PROFILE_LIFECYCLE_LOCK (Lock)`
  - `AUD-3C-02` workspace-runtime ayrımını ve profil/workspace ACL sırasını `runtime_acl.lock` dışında veya kilit sırasını bozmadan (`profile_lease` / `workspace` öncesi ayrım denetimi, ardından `AppContainerRuntimeAclSession` içinde kilitli tekrar doğrulama) uygular.
  - `AUD-3C-04` önce `runtime_dir` varlığını kontrol edip varsa doğrudan `acquire_runtime_lease` (`runtime.lock(SHARED)`) alır; yalnız imaj yoksa kilit almadan `stage_runtime(...)` (`runtime.lock(EXCLUSIVE)`) çağırır, sonrasında `acquire_runtime_lease` (`SHARED`) alır. Hiçbir zaman `SHARED` tutarken `EXCLUSIVE` istenmez (deadlock sıfır).

---

## 2. Öncelik 1 — HIGH Bulgular

### 2.1 `AUD-3C-01` — Job Object `kill_on_close=True` Zorunluluğu ve Limit Tavanı

1. **Mevcut kod davranışı:**
   - `windows_job.py:49`: `JobLimits.kill_on_close: bool = True` varsayılanı vardır ancak `JobLimits(kill_on_close=False)` oluşturulmasına engel yoktur (`52-62`).
   - `windows_job.py:480-481`: `_configure_job_object` yalnızca `if limits.kill_on_close:` doğru ise `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` bayrağını `LimitFlags`'a ekler.
   - `code_validator.py:237-238, 477-478`: `eff_limits = replace(base_limits, timeout_sec=...)` yalnızca `timeout_sec`'i günceller; çağırıcı `JobLimits(kill_on_close=False, max_memory_mb=65536, max_active_processes=1000)` verdiğinde bunu aynen kabul eder.

2. **Önerilen değişiklik:**
   - **Genel amaçlı `run_in_job_object` (`windows_job.py:877-902`) korunur:** Doğrudan `run_in_job_object` / düşük seviyeli `JobLimits` testi yapan genel amaçlı kod bozulmaz.
   - **Staged Python sınırında zorlama (`windows_job.py` -> `run_staged_python_in_appcontainer`):**
     - `enforce_kill_on_close: bool` gibi gevşetici parametre sunulmaz; `limits` `None` değilse:
       - `if not limits.kill_on_close:` durumunda **fail-closed `JobObjectError("Güvenlik politikası: AppContainer/staged Python yürütmesinde kill_on_close=False kullanılamaz.")` fırlatılır** (sessizce düzeltmek yerine politikayı ihlal eden çağrıcıyı açıkça reddetmek test/denetim açısından daha güvenlidir; varsayılan `None` geldiğinde `ISOLATED_PYTHON_JOB_LIMITS` veya `WORKSPACE_PYTEST_JOB_LIMITS` zaten `kill_on_close=True` taşır).
     - Ek olarak `code_validator.py` (`run_isolated_python_validation`, `run_workspace_pytest_sandbox`) içinde opsiyonel tavan doğrulaması uygulanır: `job_limits` geçildiyse `kill_on_close=False` reddedilir, `max_memory_mb <= cap_memory`, `max_active_processes <= cap_procs`, `max_output_bytes <= cap_out`, `cpu_rate_percent is not None` (veya `<= cap_cpu`) tavanları korunur (yalnız testlerde kontrollü düşürmeye izin verilir, yükseltme veya `kill_on_close=False` / `cpu_rate_percent=None` devre dışı bırakma reddedilir; mevcut `ISOLATED_PYTHON_JOB_LIMITS` / `WORKSPACE_PYTEST_JOB_LIMITS` varsayılanları tam geçerlidir).

3. **Etkilenen dosyalar:**
   - `windows_job.py` (`run_staged_python_in_appcontainer`)
   - `code_validator.py` (`run_isolated_python_validation`, `run_workspace_pytest_sandbox`)

4. **Geriye dönük uyumluluk etkisi:**
   - Normal `run_in_job_object` çağrıları ve `JobLimits` varsayılanları (`kill_on_close=True`) %100 uyumlu kalır.
   - `test_phase17_1_job_object.py` içindeki mevcut testler (`limits=ISOLATED_PYTHON_JOB_LIMITS` / `WORKSPACE_PYTEST_JOB_LIMITS` / varsayılan) etkilenmez.
   - Yalnızca hatalı biçimde `kill_on_close=False` veya limitsiz CPU/bellek ile staged Python çağırmaya çalışan kodlar fail-closed `JobObjectError` alır.

5. **Gerekli testler:**
   - Birim + Mock: `run_staged_python_in_appcontainer(..., limits=JobLimits(kill_on_close=False))` ve `code_validator.run_isolated_python_validation(..., job_limits=JobLimits(kill_on_close=False))` çağrılarının süreç başlatmadan `JobObjectError` / `ValidationResult(ok=False, infrastructure_error=True)` döndüğünü doğrulayan test.
   - Birim: `max_memory_mb`, `max_active_processes`, `cpu_rate_percent=None` gevşetmelerinin reddedildiğini; sınırların altında değer verilmesinin (`timeout_sec=0.5, max_memory_mb=128`) çalıştığını doğrulayan test.
   - Gerçek Windows: Parent `subprocess.Popen` `run_staged_python_in_appcontainer` içinde uyuyan AppContainer child çalıştırırken parent `proc.kill()` edildiğinde (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`) child sürecin işletim sistemi tarafından sonlandırıldığını doğrulayan test.

6. **Diğer düzeltmelere bağımlılık:** `AUD-3C-05` ile birlikte aynı yeni fonksiyon (`run_staged_python_in_appcontainer`) üzerinde uygulanır; dış bağımlılığı yoktur.

7. **Uygulama sırası:** **Aşama 1** (`windows_job.py` yeni giriş noktası ile birlikte ilk olarak konur).

---

### 2.2 `AUD-3C-02` — ACL Sırası, Cleanup Görünürlüğü ve Altyapı Hatasında Retry Kesme

1. **Mevcut kod davranışı:**
   - `windows_job.py:1001-1049`: `run_in_appcontainer_job` Adım 1'de profil (`1002`), Adım 2'de workspace doğrulama (`1017-1023`), Adım 3'te `grant_workspace_acl` (`1029`) yapar. Plan §2.1(1) `AppContainerRuntimeAclSession` girişini (`_assert_workspace_runtime_separated`) `grant_workspace_acl` **sonrasına** koyuyordu.
   - `windows_job.py:1061-1104`: `except BaseException: main_failed = True; raise` sonrası `finally:` bloğunda `cleanup_errors` listesi doldurulur ancak satır `1103` `if cleanup_errors and not main_failed: raise JobObjectError(...)` olduğu için `main_failed=True` durumunda cleanup hataları loglanmadan ve istisnaya eklenmeden kaybolur.
   - `engineering_runner.py:546-558`: `if not last_test_res.ok:` durumunda ayrım yapmadan `retry_feedback = ...; continue` çalıştırır; dolayısıyla staging/ACL/AppContainer politika reddi de LLM Coder retry döngüsünü döndürür.

2. **Önerilen değişiklik:**
   - **`windows_job.py` (`_LOGGER` ve sıra düzeltmesi):**
     - Modül üstüne `import logging` ve `_LOGGER = logging.getLogger(__name__)` eklenir.
     - `run_in_appcontainer_job` içinde `runtime_dir` verildiğinde:
       1. Profil + SID doğrulandıktan sonra (`1007`) ve workspace oluşturma/doğrulama tamamlandıktan hemen sonra (`1026`), **HENÜZ `grant_workspace_acl` (`1029`) ÇAĞRILMADAN ÖNCE**, `AppContainerRuntimeAclSession._assert_workspace_runtime_separated` (veya ortak yardımcı) ve `validate_runtime_dir_path(runtime_dir, allowed_runtime_root=allowed_runtime_root, api=ac_api)` çalıştırılarak çakışan/reparse-li `runtime_dir` / `workspace` kombinasyonları **hiç ACL yazılmadan** reddedilir.
       2. Ardından `grant_workspace_acl(...)` (`workspace` RWX) ve hemen arkasından `with windows_appcontainer.AppContainerRuntimeAclSession(...)` (`runtime_dir` RX, `require_active_lease=True`) açılır; böylece çıkışta ilk `AppContainerRuntimeAclSession.__exit__` runtime RX ACL'ini geri alır, sonra `finally:` workspace RWX ACL'ini, owned workspace'i, profili ve `_release_profile_lease`'i temizler. *(Lock sırası: `runtime.lock` dışta `acquire_runtime_lease`'ten gelir; içeride `runtime_acl.lock` -> `_RUNTIME_STATE_LOCK` ve ayrı `_PROFILE_LIFECYCLE_LOCK` sırası korunur; ikisi birbirini beklemez.)*
     - `run_in_appcontainer_job` `except BaseException as exc:` ile asıl istisna nesnesi `main_exc` tutulur. `finally:` sonunda `cleanup_errors` boş değilse:
       - Her zaman `_LOGGER.error("AppContainer job cleanup hataları: %s", "; ".join(cleanup_errors))` yazılır.
       - `main_exc is not None` ise `if hasattr(main_exc, "add_note"): main_exc.add_note(f"AppContainer cleanup hatası: {'; '.join(cleanup_errors)}")` ile ana hata korunarak cleanup arızası görünür kılınır.
       - `main_exc is None` ise mevcut gibi `raise JobObjectError("; ".join(cleanup_errors))` yükseltilir.
   - **`code_validator.py` (`ValidationResult.infrastructure_error` ayrımı):**
     - `ValidationResult` dataclass'ına `infrastructure_error: bool = False` alanı eklenir (geriye dönük varsayılan `False`).
     - `RuntimeStagingError`, `AppContainerError`, `JobObjectError` (ve `timed_out=False` iken sistem/politika/dosya-güvenliği reddi değil de staging/ACL/Job/AppContainer altyapı hatası olduğunda; ayrıca `code_validator` politika engelleri ayrı kalır) için altyapı kaynaklı retlerde `infrastructure_error=True` döndürülür. *(Not: Statik AST reddi `validate_python_static` veya aday kod kaynaklı `Sitecustomize`/`pyproject.toml` reddi veya sandbox içi test failure `infrastructure_error=False` kalır ki gerçek kod/güvenlik hatalarında ayrım net olsun — ya da ayrım şöyle netleştirilir: **yalnızca sandbox altyapısı çalışamadığında (`RuntimeStagingError`, `AppContainerError`, `JobObjectError`) `infrastructure_error=True`**, adayın ürettiği kod/override/test/timeout hatalarında `infrastructure_error=False`!)*
   - **`engineering_runner.py` (`_run_tester` tüketimi `546-558`):**
     - `if not last_test_res.ok:` altında `if getattr(last_test_res, "infrastructure_error", False):` kontrolü eklenir; `True` ise Coder retry döngüsüne `continue` edilmez, doğrudan `self._fail_report(..., err=f"Sandbox altyapı/güvenlik doğrulama hatası (retry engellendi): {'; '.join(last_test_res.errors)}", step_id="implement_and_test", ...)` ile görev fail-closed sonlandırılır.
     - Test başarısızlığı (`AssertionError`), sözdizimi/AST reddi (`validate_python_static`), veya aday kod timeout'u (`timed_out=True`) durumunda `infrastructure_error=False` kaldığı için mevcut Coder retry döngüsü aynen çalışmaya devam eder.

3. **Etkilenen dosyalar:**
   - `windows_job.py` (`run_in_appcontainer_job`)
   - `code_validator.py` (`ValidationResult`, `run_isolated_python_validation`, `run_workspace_pytest_sandbox`)
   - `engineering_runner.py` (ana döngü `556-558`)

4. **Geriye dönük uyumluluk etkisi:**
   - `ValidationResult(...)` positional/keyword eski çağrıları `infrastructure_error=False` varsayılanıyla %100 uyumludur.
   - `engineering_runner` mevcut retry testleri (`test_orchestrator_retries_coder_on_invalid_json_and_syntax_error`, `test_coder_receives_sandbox_test_failure_feedback_and_retries`, `test_coder_multifile_workspace_pytest_retry_loop`) `infrastructure_error=False` yolundan geçtiği için bozulmaz.

5. **Gerekli testler:**
   - Real Windows / Mock: `workspace == runtime_dir` veya junction çakışmasında `grant_workspace_acl` çağrılmadan `AppContainerAclError` fırlatıldığı ve ne workspace ne runtime üzerinde ACE bırakılmadığı testi.
   - Mock: `run_in_appcontainer_job` içinde ana çalıştırma hata atarken `revoke_workspace_acl` / `delete_appcontainer_profile` da hata verdiğinde asıl istisnanın tipinin korunduğu, `__notes__` içinde cleanup hatasının bulunduğu ve `_LOGGER.error` yazıldığı testi.
   - Birim (`engineering_runner`): `ValidationResult(ok=False, infrastructure_error=True, ...)` döndüğünde LLM Coder'ın `1`'den fazla çağrılmadan görevin `fail` raporlandığını doğrulayan test; karşılığında `infrastructure_error=False` (`TestFailed`) döndüğünde retry'ın sürdüğünü doğrulayan test.

6. **Diğer düzeltmelere bağımlılık:** `engineering_runner.py` değişikliği, `code_validator.ValidationResult.infrastructure_error` eklemesine bağlıdır. `windows_job.py` değişikliği `AUD-3C-01` ve `AUD-3C-05` ile uyumludur.

7. **Uygulama sırası:** **Aşama 1 (`windows_job.py`)** $\rightarrow$ **Aşama 2 (`code_validator.py`)** $\rightarrow$ **Aşama 3 (`engineering_runner.py`)**.

---

### 2.3 `AUD-3C-03` — Workspace Dosya Güvenliği (`candidate_overrides` ve Win32 Reparse/Junction Kontrolü)

1. **Mevcut kod davranışı:**
   - `code_validator.py:217-219`: `run_isolated_python_validation` içinde `filename` geçersizse veya `.py` ile bitmiyorsa sessizce `safe_name = "candidate.py"` yapar; ancak `sitecustomize.py` veya `usercustomize.py` geçilirse reddetmez.
   - `code_validator.py:363-382`: `run_workspace_pytest_sandbox` `os.walk(ws_root)` sırasında yalnızca `(cur / d).is_symlink()` ve `src_file.is_symlink()` kullanır; **Win32 NTFS reparse attribute (`FILE_ATTRIBUTE_REPARSE_POINT`) taraması yapmaz** (Windows'ta bazı Python/OS sürümlerinde veya ebeveyn dizinlerde NTFS junction tespiti yetersiz kalabilir; ayrıca `ws_root`'un kendisi veya ata dizinleri kontrol edilmez). Ayrıca satır `379-380` hâlâ `pytest.ini`, `pyproject.toml`, `setup.cfg` kopyalamaktadır.
   - `code_validator.py:395-453`: `candidate_overrides` içinde yalnızca `cand_abs.relative_to(ws_root)` denetlenir. `.py` ve `.m` dışındaki hiçbir uzantı reddedilmez (`sitecustomize.py`, `usercustomize.py`, `foo.pth`, `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`, `evil.dll`, `evil.pyd`, `evil.exe`, ADS `:`, case-insensitive/Unicode çakışmaları ve `workspace` reparse noktaları engellenmez).

2. **Önerilen değişiklik:**
   - **Sıkı Allowlist / Denylist Yardımcıları (`code_validator.py`):**
     - `run_workspace_pytest_sandbox` içinde taranan ve override edilen yollar için ortak doğrulayıcı `_validate_sandbox_rel_path(raw_rel_parts, *, is_override: bool)`:
       - **Zorunlu Windows segment ve ADS kontrolü:** Her parça için `:` (ADS/drive), kontrol karakteri (`ord < 32`), `..`/`.`, sondaki nokta/boşluk ve Windows ayrılmış cihaz adları (`CON`, `PRN`, `AUX`, `NUL`, `COM1..9`, `LPT1..9`) reddedilir (`runtime_staging._validate_windows_segment` yeniden kullanılarak mantık tekilleştirilir).
       - **Açık Dosya Allowlist / Denylist Politika Analizi:**
         - **Taramada (mevcut workspace):** Yalnızca `.py` uzantılı dosyalar kopyalanır (`.m` MATLAB sandbox testinde çalışmadığından gerekmez; `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`, `.pth`, `.dll`, `.pyd`, `.exe`, `config.json` **kesinlikle kopyalanmaz**, taramada atlanır).
         - **Ancak başlangıç hook dosyaları (`sitecustomize.py`, `usercustomize.py`, `conftest.py` hariç diğer hooklar? — DİKKAT):**
           - **`sitecustomize.py` ve `usercustomize.py`:** Hem taramada hem `candidate_overrides`'ta **kesinlikle yasaklı** (denylist) olmalı; `ValidationResult(ok=False)` ile fail-closed reddedilmelidir (`python313._pth` `#import site` kapalı olsa bile savunma-derinliği için yasaklanır).
           - **`.pth`, `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`, `*.dll`, `*.pyd`, `*.exe`, `*.so`, `*.bat`, `*.cmd`, `*.ps1`, `config.json`:** `candidate_overrides` veya `candidate_target` içinde geldiğinde sessizce yoksaymak yerine **açıkça reddedilir** (`ValidationResult(ok=False, errors=["Güvenlik politikası: Yasaklı sandbox override dosyası..."])`).
           - **`candidate_overrides` Allowlist:** Yalnızca güvenli kaynak uzantıları (`.py`; çok dosyalı `.py` + `.txt`/`.json` fixture ihtiyacı riskine karşı? Mevcut `code_validator` `378-381` yalnızca `.py` kopyalamaktadır; `validate_pending_write` `.py`/`.m`/text alır ama sandbox çalıştırması yalnızca `.py` için tetiklenir. Bu nedenle `candidate_overrides` içinde `.py` ve yalnızca zararsız test veri uzantıları yerine, **en dar güvenli yaklaşım olarak yalnızca `.py` (denylist hariç) — ya da mevcut caller'lar test datası eklemiyorsa strict `.py` allowlist** uygulanır; mevcut testler taranarak yalnızca `.py` override kullanıldığı teyit edilmelidir). *Önemli denge:* `tests/conftest.py` geçerli pytest projelerinde meşru bir test dosyasıdır; AST statik denetimi + AppContainer + `RX` runtime koruması altında izinli kalmalıdır (PHASE17_1B_3 tasarım belgesi §10 #3 ile uyumlu).
       - **Unicode NFC + Case-Insensitive Çakışma Kontrolü:**
         - `unicodedata.normalize("NFC", rel.as_posix()).casefold()` kümesi tutulur. Aynı sandbox içinde yalnızca büyük/küçük harf veya NFD/NFC farkıyla aynı hedefe düşen iki dosya/override (`foo.py` ve `FOO.py` veya `src/a.py` + `src/A.py`) tespit edilirse belirsizliği önlemek için fail-closed reddedilir.
   - **Gerçek Win32 NTFS Reparse / Junction Doğrulaması (`code_validator.py` + `windows_appcontainer.py` yardımcısı):**
     - `windows_appcontainer._assert_not_reparse_node(api, path)` (`GetFileAttributesW` ile `FILE_ATTRIBUTE_REPARSE_POINT = 0x0400`, hata durumunda fail-closed) kullanarak:
       1. `ws_root` ve atasının (`_validate_base_dir_input(..., check_ancestors=True)` veya en azından `ws_root`) reparse point olmadığı doğrulanır.
       2. `os.walk(ws_root, followlinks=False)` sırasında görülen her alt dizin ve dosya için **hem** `is_symlink()` **hem** Win32 `GetFileAttributesW` reparse kontrolü uygulanır:
          - `_IGNORED_WORKSPACE_DIRS` dışındaki bir dizin veya taranacak bir `.py` dosyası reparse point/junction ise sessizce atlamak yerine ya fail-closed `ValidationResult(ok=False, ...)` döndürülür ya da atlanır mı? **Güvenlik kuralı (`AUD-3C-03`):** Hedef `candidate_target`/`candidate_overrides` yolundaki herhangi bir ata dizin veya kaynak `.py` dosyası NTFS junction/reparse point ise **kesin fail-closed ret (`ValidationResult(ok=False)`)** verilmelidir; ayrıca `sandbox_dir`'den `src_file.read_text()` yapılırken de `src_file` üzerinde kopyalama öncesi reparse kontrolü yapılmalıdır.
     - `run_isolated_python_validation`: `filename` içinde `:` (ADS), `..`, ayrılmış Windows adı veya `sitecustomize.py`/`usercustomize.py` varsa `ValidationResult(ok=False)` döndürülür; sessizce `"candidate.py"`'ye çevrilmez.

3. **Etkilenen dosyalar:**
   - `code_validator.py` (`run_isolated_python_validation`, `run_workspace_pytest_sandbox`)
   - *(Opsiyonel yardımcı paylaşımı)* `windows_appcontainer.py` / `runtime_staging.py` mevcut doğrulayıcıları doğrudan çağrılır; düzenleme gerekmez.

4. **Geriye dönük uyumluluk etkisi:**
   - Normal `.py` dosyaları, `tests/test_*.py`, `src/*.py`, `conftest.py` (yasaklı AST çağrısı içermeyen) sorunsuz çalışmaya devam eder.
   - Workspace kökünde yanlışlıkla `.venv` veya `.git` içinde junction varsa `_IGNORED_WORKSPACE_DIRS` ilk adımda filtrelendiği için kullanıcı normal projelerinde yanlış pozitif oluşmaz; ancak `src/` veya `tests/` içinde junction varsa fail-closed engellenir.
   - `code_validator` üzerindeki mevcut testlerin (`test_phase8_platform_and_sandbox.py`, `test_phase17_1_job_object.py`) yalnızca `.py` dosyalarıyla çalıştığı göz önünde bulundurularak normal kullanıcı dosyaları engellenmez.

5. **Gerekli testler:**
   - Unit/Integration: `candidate_overrides` içine `sitecustomize.py`, `usercustomize.py`, `evil.pth`, `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`, `evil.dll`, `evil.pyd`, `foo.py:ads`, `CON.py`, veya case-collision (`pkg/mod.py` + `pkg/MOD.py`) verildiğinde `ValidationResult(ok=False)` döndüğünü kanıtlayan testler.
   - Real Windows: `mklink /J` ile workspace `src/linked` içine dış klasör bağlandığında `run_workspace_pytest_sandbox` tarafından tespit edilip reddedildiğini ve hedef dosyanın okunmadığını doğrulayan test.
   - Pozitif regresyon: Geçerli `src/calc.py` + `tests/conftest.py` + `tests/test_calc.py` projesinin sorunsuz geçtiğini doğrulayan test.

6. **Diğer düzeltmelere bağımlılık:** `AUD-3C-02` (`infrastructure_error=False` çünkü bu kontroller aday/workspace kaynaklı politika reddidir) ve `AUD-3C-05` (workspace path args doğrulaması) ile uyumludur.

7. **Uygulama sırası:** **Aşama 2** (`code_validator.py` sertleştirmesi).

---

## 3. Öncelik 2 — MEDIUM Bulgular

### 3.1 `AUD-3C-04` — Gereksiz `runtime.lock(EXCLUSIVE)` Rekabetinin Önlenmesi (`Shared Lease First`)

1. **Mevcut kod davranışı:**
   - `runtime_staging.py:1309`: `stage_runtime(...)` her çağrıda (runtime diske önceden yazılmış olsa bile `1314-1318`) önce `runtime.lock` üzerinde `exclusive=True` kilit alır (`1309`).
   - `runtime_staging.py:1393`: `acquire_runtime_lease(...)` ise `runtime.lock` üzerinde `exclusive=False` (`SHARED`) kilit alır ve içinde `verify_staged_runtime(...)` (`1397`) çalıştırır.
   - Plan §2.1(2) ve §3.2 Adım 1, her doğrulama çağrısının koşulsuz `stage_runtime` -> `acquire_runtime_lease` sırasıyla başlamasını öneriyordu.

2. **Önerilen değişiklik:**
   - `run_staged_python_in_appcontainer` içinde `_ensure_and_acquire_runtime_lease(...)` yardımcısı kullanılır:
     1. Önce `spec.pinned_manifest_sha256` ve artifact digest'leri doğrulanır (`_validate_hex_sha256`, böylece `PRODUCTION_RUNTIME_SPEC` kilit açmadan daha en başta fail-closed reddedilir!).
     2. `expected_image_id = f"py313-{spec.python_version}-{pinned_sha[:12]}"` ve `candidate_dir = eff_root / expected_image_id` hesaplanır (`_validate_managed_path(..., must_exist=False)` + root reparse kontrolü).
     3. **Hızlı yol (`candidate_dir.exists()` iken):** `stage_runtime` (`EXCLUSIVE`) çağırmadan doğrudan `acquire_runtime_lease(candidate_dir, spec=spec, runtime_root=eff_root, lock_timeout_seconds=lock_timeout_seconds)` (`SHARED` kilit) alınır! `acquire_runtime_lease` zaten kilidi aldıktan **sonra** `verify_staged_runtime(...)` (`1397`) çalıştırdığı için bütünlük doğrulaması %100 korunur.
     4. **Yavaş yol (imaj yoksa VEYA hızlı yoldaki doğrulama eksik/bozuk dosya nedeniyle fail ettiğinde mi?):**
        - *Güvenlik ayrımı (CRITICAL/IMPORTANT):* Yalnız `not candidate_dir.exists()` durumunda `stage_runtime(...)` çağrılır; ardından `acquire_runtime_lease(...)` alınır (`stage_runtime` içindeki `if final_dir.exists()` race guard'ı iki paralel ilk çağrıda bile güvenlidir). Eğer `candidate_dir` diskte *var* ama `verify_staged_runtime` tamper/uyuşmazlık yakaladıysa, kurcalanmış imajı sessizce tekrar stage ederek üstünü örtmek yerine **fail-closed `RuntimeIntegrityError` yükseltilir**! (Tamper tespiti korunur.)

3. **Etkilenen dosyalar:**
   - `windows_job.py` (`run_staged_python_in_appcontainer`)

4. **Geriye dönük uyumluluk etkisi:**
   - `runtime_staging.py` dış API'si (`stage_runtime`, `acquire_runtime_lease`) değişmez.
   - Eşzamanlı çoklu `code_validator` çağrıları birbirini `EXCLUSIVE` kilitle bloklamaz; aynı imajı paylaşan `SHARED` lease'ler paralel çalışabilir.
   - `prune_old_runtimes` / `prune_orphaned_runtime_aces` (`EXCLUSIVE | FAIL_IMMEDIATELY`) hâlâ tüm `SHARED` lease'ler bitmeden kilidi alamaz.

5. **Gerekli testler:**
   - Gerçek Windows: Bir süreç/thread `acquire_runtime_lease` (`SHARED`) tutarken başka bir thread/sürecin aynı önceden staged edilmiş runtime ile `run_staged_python_in_appcontainer` çağrısının `EXCLUSIVE` kilit beklemeden/timeout olmadan başarılı olduğunu doğrulayan eşzamanlılık testi.
   - Tamper testi: Mevcut `candidate_dir` içindeki bir dosya kurcalandığında `run_staged_python_in_appcontainer` çağrısının fail-closed `RuntimeIntegrityError` döndüğünü (yeniden stage edip gizlemediğini) kanıtlayan test.

6. **Diğer düzeltmelere bağımlılık:** `AUD-3C-01` ve `AUD-3C-05` ile aynı fonksiyonda yer alır.

7. **Uygulama sırası:** **Aşama 1** (`run_staged_python_in_appcontainer` tasarımının bir parçası olarak).

---

### 3.2 `AUD-3C-05` — `CreateProcessW` `lpApplicationName` ve `script_args` Yük Doğrulaması

1. **Mevcut kod davranışı:**
   - `windows_job.py:728, 738-749`: `_run_in_job_core` daima `api.CreateProcessW(None, cmd_buf, ...)` çağırır (`lpApplicationName=None`).
   - Plan §2.1(2): `script_args[0]`'ın `<runtime_dir>\bootstrap\_sandbox_runner.py` veya `_pytest_bootstrap.py` olmasını öngörür; ancak `script_args[1:]` içindeki dosya/dizin argümanlarının ayrımını ve `lpApplicationName` bağlamasını tanımlamamıştır.

2. **Önerilen değişiklik:**
   - **`_run_in_job_core` (`windows_job.py:591-749`):**
     - Opsiyonel `application_name: str | Path | None = None` parametresi eklenir. Verildiğinde `str(application_name)` `CreateProcessW`'nin 1. argümanı (`lpApplicationName`) olarak geçilir (böylece Windows yürütülebilir dosyayı yalnızca açık tam yoldan çözer; boşluk/quoting belirsizliği sıfırlanır). `cmd_buf` ise argümanları Windows kurallarına göre `subprocess.list2cmdline(...)` ile taşımaya devam eder (`argv[0]` yine `str(application_name)` olarak verilir).
     - `run_in_appcontainer_job`'da da opsiyonel `application_name` geçilebilir kılınır (`_run_in_job_core`'a aktarılır); eski çağırıcılar `None` ile geriye dönük uyumlu kalır.
   - **`run_staged_python_in_appcontainer` (`script_args` tip ve sınır doğrulaması):**
     - Gelişigüzel her argümanı path sanmak yerine açık **iki çalışma modu / sıkı argüman şeması** uygulanır (veya yapılandırılmış parametre alır):
       - **Mod A (`mode="isolated_runner"` veya `script_args=["_sandbox_runner.py", target_py]`):**
         - Yalnız tam `2` öğe kabul edilir: `script_name == "_sandbox_runner.py"` ve `target_py` -> `eff_ws` içinde mevcut `.py` dosya yolu (reparse-free, `relative_to(eff_ws)` + `_assert_not_reparse_node`).
       - **Mod B (`mode="pytest_bootstrap"` veya `script_args=["_pytest_bootstrap.py", ws_arg]` / `[..., ws_arg, src_arg]`):**
         - Yalnız `2` veya `3` öğe kabul edilir: `script_name == "_pytest_bootstrap.py"`; `ws_arg` mutlaka `eff_ws` (normcase eşit) olmalı; `src_arg` boş dizge değilse mutlaka `eff_ws` altındaki reparse-free mevcut dizin (`eff_ws / "src"`) olmalıdır.
       - Böylece genel bayraklar/argümanlar gelişigüzel path olarak yorumlanmazken, beklenmeyen `-c`, `-m` veya workspace dışı keyfi path enjeksiyonu da kesin engellenir!

3. **Etkilenen dosyalar:**
   - `windows_job.py` (`_run_in_job_core`, `run_in_appcontainer_job`, `run_staged_python_in_appcontainer`)

4. **Geriye dönük uyumluluk etkisi:**
   - `_run_in_job_core` ve `run_in_appcontainer_job` `application_name=None` varsayılanıyla mevcut tüm Phase 17.1-1/2B/3B testlerini aynen korur.

5. **Gerekli testler:**
   - Mock/Unit (`_run_in_job_core`): `application_name` verildiğinde `CreateProcessW` mock çağrısının ilk argümanının `None` değil tam `str(info.python_exe)` olduğunu doğrulayan test; boşluklu geçici yol (`rt dir with spaces\python.exe`) ile quoting testi.
   - Unit: `run_staged_python_in_appcontainer` içine `script_args=["-c", "print(1)"]` veya `["_sandbox_runner.py", r"C:\Windows\win.ini"]` verildiğinde süreç başlatılmadan reddedildiğini doğrulayan test.

6. **Diğer düzeltmelere bağımlılık:** `AUD-3C-01` ve `AUD-3C-04` ile birlikte `windows_job.py` içinde uygulanır.

7. **Uygulama sırası:** **Aşama 1** (`_run_in_job_core` ardından `run_staged_python_in_appcontainer`).

---

## 4. Öncelik 3 — LOW / INFO Bulgular

### 4.1 `AUD-3C-06` — `sec_checks["appcontainer_enforced"]` Doğruluğu (`engineering_runner.py`)

1. **Mevcut kod davranışı:** `engineering_runner.py:430-437` yürütme başlamadan `sec_checks = {"sandbox": True, "job_object_enforced": True, ...}` kurar ve hiç güncellemez (`649, 821, 916, 965`).
2. **Önerilen değişiklik:**
   - `sec_checks` içine `"appcontainer_enforced": False` eklenir.
   - `_run_tester` sonrasında `last_test_res.appcontainer_enforced` (`bool`) kontrol edilir:
     - Yalnızca Python sandbox/pytest doğrulaması yapılıp `last_test_res.appcontainer_enforced is True` ise `sec_checks["appcontainer_enforced"] = True` yazılır (aksi halde `False` kalır).
     - `last_test_res.infrastructure_error` (`AUD-3C-02`) ise rapor açıkça `False` taşır.
3. **Etkilenen dosyalar:** `engineering_runner.py` (`430-437`, `546-558`), `code_validator.py` (`ValidationResult.appcontainer_enforced`).
4. **Geriye dönük uyumluluk etkisi:** Mevcut anahtarlar korunur, yalnızca yeni `appcontainer_enforced` alanı eklenir ve dürüstçe güncellenir.
5. **Gerekli testler:** `EngineeringRunner` mock tester'dan `appcontainer_enforced=False` ve `appcontainer_enforced=True` döndüğünde rapordaki `security_checks["appcontainer_enforced"]` değerini doğrulayan birim testleri.
6. **Diğer düzeltmelere bağımlılık:** `AUD-3C-02` (`ValidationResult` alanları).
7. **Uygulama sırası:** **Aşama 3** (`engineering_runner.py`).

### 4.2 `AUD-3C-07` — `run_in_job_object` Sınır Dokümantasyonu ve Politika Koruması

1. **Mevcut kod davranışı:** `windows_job.py:877-902` public `run_in_job_object` yalnızca Job Object uygular; docstring (`12-13`, `884-887`) untrusted Python kodu için AppContainer yerine geçmediğini yeterince sert yasaklamaz.
2. **Önerilen değişiklik:**
   - `windows_job.run_in_job_object` docstring'ine açık uyarı eklenir (`untrusted kod/Python doğrulaması için kullanılamaz; code_validator yalnızca run_staged_python_in_appcontainer kullanır`).
   - `code_validator.py` içinden `run_in_job_object` importu ve `subprocess` importu tamamen kaldırılır (`code_validator.py:10, 22`) — böylece yanlışlıkla eski yola düşme derleme/runtime düzeyinde imkânsız hale getirilir.
3. **Etkilenen dosyalar:** `windows_job.py` (`884-887`), `code_validator.py` (`10-23`).
4. **Geriye dönük uyumluluk etkisi:** `tests/test_phase17_1_job_object.py` `run_in_job_object`'i doğrudan import etmeye devam edebilir; `code_validator` çağırıcıları artık hep staged AppContainer yolundan geçer.
5. **Gerekli testler:** Kaynak dosya import/AST regresyon testi: `code_validator.py` ve `engineering_runner.py` modüllerinde `sys.executable`, `subprocess` ve `run_in_job_object` referansının `0` olduğunu doğrulayan test.
6. **Diğer düzeltmelere bağımlılık:** `AUD-3C-01..05` tamamlandıktan sonra uygulanır (aksi halde `code_validator` eski importu kaldırmak ister).
7. **Uygulama sırası:** **Aşama 2 (`code_validator.py` import temizliği) + Aşama 1 (`windows_job.py` docstring)**.

---

## 5. Önerilen Toplam Uygulama Sırası

1. **Aşama 1 — `windows_job.py` Çekirdek & Staged Entrypoint (`AUD-3C-01`, `AUD-3C-02` alt kısım, `AUD-3C-04`, `AUD-3C-05`, `AUD-3C-07`)**
   - `_LOGGER` eklemesi; `_run_in_job_core`'a `application_name` parametresi eklenmesi (`AUD-3C-05`).
   - `run_in_appcontainer_job` içine `runtime_dir` / `allowed_runtime_root` / `runtime_acl_lock_timeout_seconds` eklenmesi, ayrım/reparse kontrolünün `grant_workspace_acl` **öncesine** alınması ve `finally:` cleanup hatalarının `main_failed=True` iken `_LOGGER.error` + `add_note` ile korunması (`AUD-3C-02`).
   - `run_staged_python_in_appcontainer` fonksiyonunun yazılması: `kill_on_close=True` + limit tavanı (`AUD-3C-01`), `expected_image_id` mevcutsa `acquire_runtime_lease` (`SHARED`) fast-path yoksa `stage_runtime` (`AUD-3C-04`), `lpApplicationName=str(info.python_exe)` + `-I -B -X utf8` + `script_args` mod şeması ve `eff_ws` sınır doğrulaması (`AUD-3C-05`).
   - `run_in_job_object` docstring güncellemesi (`AUD-3C-07`).

2. **Aşama 2 — `code_validator.py` Dönüşümü (`AUD-3C-01`, `AUD-3C-02`, `AUD-3C-03`, `AUD-3C-07`)**
   - `StagedRuntimeConfig` ve `ValidationResult(appcontainer_enforced, infrastructure_error)` tanımlanması (`AUD-3C-02`).
   - `sys.executable`, `subprocess`, `run_in_job_object`, `_SANDBOX_RUNNER_TEMPLATE` ve config kopyalamanın (`pytest.ini`, `pyproject.toml`, `setup.cfg`) kaldırılması (`AUD-3C-03`, `AUD-3C-07`).
   - `candidate_overrides` / `filename` allowlist-denylist, NFC/casefold çakışma kontrolü, `_validate_windows_segment` ve Win32 NTFS reparse/junction kontrolünün eklenmesi (`AUD-3C-03`).
   - `run_isolated_python_validation`, `run_workspace_pytest_sandbox` ve `validate_pending_write` fonksiyonlarının `run_staged_python_in_appcontainer` üzerine alınması (`AUD-3C-01`, `AUD-3C-02`).

3. **Aşama 3 — `engineering_runner.py` Bağlantısı (`AUD-3C-02`, `AUD-3C-06`)**
   - `_run_tester` için opsiyonel `runtime_config` aktarımı.
   - `infrastructure_error=True` durumunda Coder retry döngüsünün fail-closed durdurulması (`AUD-3C-02`).
   - `sec_checks["appcontainer_enforced"]` dinamik güncellenmesi (`AUD-3C-06`).

4. **Aşama 4 — Test Paketi, Mevcut Regresyon Uyumlaması ve Doğrulama**
   - `tests/test_phase17_1_runtime_integration.py` (sentetik + gerçek Windows AppContainer/Job/ACL/lease testleri + gerçek CPython 3.13.15 yoksa açık `SKIPPED` testi) yazılması.
   - `tests/test_phase7_live_and_validation.py`, `tests/test_phase8_platform_and_sandbox.py`, `tests/test_phase9_engineering_agent.py`, `tests/test_phase10_engineering.py`, `tests/test_phase17_1_job_object.py` testlerinin üretim varsayılanı gevşetilmeden yeni mimariye uyarlanması (gerçek Python çalıştırma testleri gerçek CPython yoksa `SKIPPED`; orkestratör akış testleri kontrollü mock/injection).
   - Tüm test paketlerinin çalıştırılması ve `PHASE17_1B_3C_IMPLEMENTATION_REPORT.md` hazırlanması.

---

## 6. HIGH Bulgular İçin Test Kabul Kriterleri

1. **`AUD-3C-01` Kabul Kriteri:**
   - `JobLimits(kill_on_close=False)` veya tavan üstü limit ile çağrılan `run_staged_python_in_appcontainer` / `code_validator` doğrulaması **süreç başlatmadan fail-closed reddeder**.
   - Parent `subprocess.Popen` `proc.kill()` simülasyonunda AppContainer child süreci **5 saniye içinde OS çekirdeğince sonlandırılmış** olur (gerçek Windows testi `PASSED`).
2. **`AUD-3C-02` Kabul Kriteri:**
   - Çakışan `workspace` / `runtime_dir` verildiğinde `grant_workspace_acl` ve `grant_runtime_readonly_acl` çağrı sayısı **0** olur; DACL değişmeden kalır.
   - Ana istisna + revoke hatası kombinasyonunda asıl istisna **değişmez**, `__notes__` içinde cleanup hatası yer alır ve `ERROR` log kaydı oluşur.
   - `ValidationResult(ok=False, infrastructure_error=True)` döndüğünde `EngineeringRunner` LLM Coder çağrısını **tekrarlamaz (attempt=1'de fail-closed durur)**.
3. **`AUD-3C-03` Kabul Kriteri:**
   - `candidate_overrides` içinde `.pth`, `sitecustomize.py`, `usercustomize.py`, `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`, `.dll`, `.pyd`, `.exe`, `config.json`, ADS (`:`), ayrılmış Windows adları ve case/Unicode çakışması verilen tüm vakalar `ValidationResult(ok=False)` döner.
   - Gerçek `mklink /J` ile workspace içine yerleştirilen junction hedefi okunmadan reddedilir (`PASSED`).
   - Normal `.py` + `tests/conftest.py` projeleri yanlış pozitif olmadan geçer.

---

## 7. 3C Entegrasyonunun Başlama Koşulları (Entry Gate)

Phase 17.1B-3C kodlaması ancak şu koşullar altında başlatılabilir:
1. Bu belgedeki **Aşama 1 -> Aşama 3** düzeltme sırası benimsenmeli ve **3 `HIGH` (`AUD-3C-01`, `AUD-3C-02`, `AUD-3C-03`)** kodlama sırasında istisnasız uygulanmalıdır (`MEDIUM` ve `LOW`/`INFO` maddeler aynı 3C paketinde birlikte kapatılmalıdır).
2. `PRODUCTION_RUNTIME_SPEC` hash değerleri `None` kaldığı sürece üretimde **asla** host `.venv` / `sys.executable` fallback'i eklenmeyecek, gerçek CPython 3.13.15 artifact'ları olmadan canlı Python entegrasyon testleri **açıkça `SKIPPED`** olarak raporlanacaktır.
3. Mevcut 3A/3B test ve kaynak dosyalarındaki kilit sırası (`runtime.lock -> runtime_acl.lock -> _RUNTIME_STATE_LOCK -> _PROFILE_LIFECYCLE_LOCK`) bozulmayacaktır.

---

## 8. Git Durumu Doğrulaması

Bu adımda yalnızca `PHASE17_1B_3C_SECURITY_REMEDIATION_PLAN.md` oluşturulmuştur; hiçbir kaynak kod veya test dosyası değiştirilmemiştir.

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
  ?? PHASE17_1B_3C_SECURITY_REMEDIATION_PLAN.md
  ?? PHASE17_1B_3_FINAL_GO_GATE_REVIEW.md
  ?? PHASE17_1B_3_INDEPENDENT_SECURITY_AUDIT.md
  ?? PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md
  ?? PHASE17_1B_3_SECOND_INDEPENDENT_AUDIT.md
  ?? runtime_staging.py
  ?? tests/test_phase17_1_runtime_acl.py
  ?? tests/test_phase17_1_runtime_staging.py
  ```


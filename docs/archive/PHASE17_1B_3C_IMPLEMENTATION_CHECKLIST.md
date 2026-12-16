# Phase 17.1B-3C — Implementation Checklist & Gates

**Tarih:** 2026-12-02  
**Depo:** `M:\LocalAI\agent_system`  
**Branch / Başlangıç HEAD:** `phase17.1-job-object` / `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`  
**Belge Rolü:** Sıralı, geri doğrulanabilir 3C implementasyon kontrol listesi, 5-kategorili test planı, 15-maddelik Production Gate ve bağımsız denetim kapısı (3'lü nihai mühendislik setinin 3. belgesi; `PHASE17_1B_3C_COMPREHENSIVE_SECURITY_REVIEW.md` ve `PHASE17_1B_3C_FINAL_IMPLEMENTATION_DESIGN.md` ile birebir uyumludur).

> **Durdurma Kuralı:** Bir aşama (`Stage N`) başarısız olursa, test geçmezse veya güvenlik kriteri sağlanmazsa **sonraki aşamaya kesinlikle geçilmez**.

---

## 1. Sıralı Implementasyon Aşamaları (`Stage 0` $\rightarrow$ `Stage 7`)

### Stage 0 — Pre-Implementation Baseline
- **Ön koşullar:** Kullanıcıdan 3C implementasyon onayı alınmış olmalı; `PHASE17_1B_3C_COMPREHENSIVE_SECURITY_REVIEW.md` kararı `GO` (`0 CRITICAL`, `0 HIGH` açık tasarım engeli).
- **Değiştirilecek dosyalar:** Yok (yalnız okuma & kayıt).
- **Görevler:**
  - [ ] `git branch --show-current`, `git rev-parse HEAD`, `git status --short`, `git diff --check` çıktıları kaydedilir (`phase17.1-job-object`, `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`).
  - [ ] 3A/3B kaynak envanteri (`runtime_staging.py`, `windows_appcontainer.py`, `windows_job.py`, `code_validator.py`, `engineering_runner.py`, `graph/nodes.py`, `graph/workflow.py`) ve tam public API/caller listesi teyit edilir.
  - [ ] Baseline test koşusu kaydedilir.
- **Test komutları:**
  ```powershell
  Set-Location M:\LocalAI\agent_system
  M:\LocalAI\.venv\Scripts\python.exe -m pytest tests\test_phase17_1_job_object.py tests\test_phase17_1_appcontainer.py tests\test_phase17_1_appcontainer_process.py tests\test_phase17_1_runtime_staging.py tests\test_phase17_1_runtime_acl.py -p no:cacheprovider -v
  ```
- **Beklenen sonuç:** `101 passed, 1 skipped` (`1 skipped` = çevrimdışı CPython 3.13.15 yokluğu).
- **Durdurma kriteri:** Herhangi bir mevcut Phase 17.1 testinde beklenmeyen `FAILED` veya bozuk çalışma ağacı.
- **Acceptance criteria:** Temiz baseline ve eksiksiz caller listesi kayıt altına alınmış.

---

### Stage 1 — Job Object ve Process Lifecycle Hardening (`AUD-3C-01`, `AUD-3C-05`, `REV-3C-01`, `REV-3C-04`, `BP-3C-03`, `AUD-3C-07`)
- **Ön koşullar:** Stage 0 tamamlandı.
- **Değiştirilecek dosyalar:** `windows_job.py`, `tests/test_phase17_1_runtime_integration.py` (yeni test dosyası başlangıcı).
- **Dosya görevleri (`windows_job.py`):**
  - [ ] `import logging`, `import math`, `_LOGGER = logging.getLogger(__name__)`, `STILL_ACTIVE = 259`, `MIN_STAGED_PYTHON_TIMEOUT_SEC = 0.2`, `MAX_STAGED_PYTHON_TIMEOUT_SEC = 60.0` ekle.
  - [ ] `JobLimits.__post_init__`: `bool`, `NaN`, `+inf`, `-inf`, `<= 0` reddi (`REV-3C-04`, `BP-3C-03`).
  - [ ] `class JobTerminationUncertainError(JobObjectError):` ve `_terminate_and_verify_job_exit(api, h_job, h_process, *, wait_ms=5000)` ekle (`REV-3C-01`).
  - [ ] `_run_in_job_core`: opsiyonel `application_name: str | Path | None = None` ekle ve `CreateProcessW(app_name_str, cmd_buf, ...)` olarak geçir (`AUD-3C-05`); timeout / çıkış doğrulamasında `_terminate_and_verify_job_exit` kullan (`REV-3C-01`).
  - [ ] `_validate_staged_python_limits`: `kill_on_close=True` zorunlu (False -> fail-closed `JobObjectError`), `cpu_rate_percent is not None`, bellek/process/output/timeout üst tavanları (`AUD-3C-01`, `REV-3C-04`).
  - [ ] `run_in_job_object` docstring'ine "untrusted Python için yasak" sınır uyarısı ekle; davranışını bozma (`AUD-3C-07`).
- **Test komutları:**
  ```powershell
  M:\LocalAI\.venv\Scripts\python.exe -m pytest M:\LocalAI\agent_system\tests\test_phase17_1_job_object.py M:\LocalAI\agent_system\tests\test_phase17_1_runtime_integration.py -k "stage1 or job_limits or termination or application_name" -p no:cacheprovider -v
  ```
- **Beklenen sonuç:** `test_phase17_1_job_object.py` (`22 passed`) + tüm yeni Stage 1 birim/mock/gerçek Windows testleri `PASSED`.
- **Durdurma kriteri:** `run_in_job_object` geriye dönük kırılması veya `TerminateJobObject` / `WaitForSingleObject` hatasının yutulması.
- **Acceptance criteria:** `NaN`/`inf`/`bool`/`<=0`/`>60.0s`/`kill_on_close=False` reddedilir; `lpApplicationName` açık bağlanır; termination belirsizliğinde `JobTerminationUncertainError` yükselir.

---

### Stage 2 — ACL ve Cleanup Hardening (`AUD-3C-02`, `REV-3C-01`)
- **Ön koşullar:** Stage 1 geçti.
- **Değiştirilecek dosyalar:** `windows_appcontainer.py`, `windows_job.py`, `tests/test_phase17_1_runtime_integration.py`.
- **Dosya görevleri:**
  - [ ] `windows_appcontainer.py`: `AppContainerRuntimeAclSession` içine `defer_revoke(reason: str)` desteği ekle (`__exit__` içinde ertelendiyse `revoke_runtime_readonly_acl` çağrılmaz, `_LOGGER.error` yazılır; normal ve diğer hata yollarında mevcut `require_active_lease=True` + revoke + `cleanup_error` + `add_note` davranışı %100 korunur).
  - [ ] `windows_job.py` (`run_in_appcontainer_job`):
    - `runtime_dir`, `allowed_runtime_root`, `runtime_acl_lock_timeout_seconds`, `application_name` opsiyonel parametrelerini ekle.
    - `runtime_dir is not None` iken `grant_workspace_acl` **ÖNCESİNDE** `validate_runtime_dir_path` + `_assert_workspace_runtime_separated` çalıştır.
    - `grant_workspace_acl` sonrasında `AppContainerRuntimeAclSession(..., require_active_lease=True)` aç.
    - `except BaseException as exc:` ile `main_exc` yakala; `isinstance(exc, JobTerminationUncertainError)` ise `rt_acl_session.defer_revoke(...)` yap ve `finally:` içinde workspace revoke / owned_workspace rmtree / profile delete adımlarını ertele + `add_note` + `_LOGGER.error` yaz (`REV-3C-01`).
    - Diğer tüm hatalarda normal cleanup çalıştır; `cleanup_errors` varsa `main_exc is not None` olsa dahi `_LOGGER.error` + `main_exc.add_note(...)` ekle (`main_exc is None` ise `raise JobObjectError(...)`).
- **Test komutları:**
  ```powershell
  M:\LocalAI\.venv\Scripts\python.exe -m pytest M:\LocalAI\agent_system\tests\test_phase17_1_appcontainer.py M:\LocalAI\agent_system\tests\test_phase17_1_appcontainer_process.py M:\LocalAI\agent_system\tests\test_phase17_1_runtime_acl.py M:\LocalAI\agent_system\tests\test_phase17_1_runtime_integration.py -k "stage2 or overlap or cleanup or defer_revoke" -p no:cacheprovider -v
  ```
- **Beklenen sonuç:** Mevcut tüm AppContainer/ACL testleri (`17 + 15 + 14`) + Stage 2 testleri `PASSED`.
- **Durdurma kriteri:** Çakışan yolda `grant_workspace_acl` çağrılması, cleanup hatasının gizlenmesi veya `JobTerminationUncertainError` anında erken `revoke` çalışması.
- **Acceptance criteria:** Ön-ACL ayrım, çift-hata görünürlüğü, lock sırası ve ertelemeli termination cleanup kanıtlandı.

---

### Stage 3 — Candidate Override ve Workspace Güvenliği (`AUD-3C-03`, `REV-3C-02`)
- **Ön koşullar:** Stage 2 geçti.
- **Değiştirilecek dosyalar:** `code_validator.py`, `tests/test_phase17_1_runtime_integration.py`.
- **Dosya görevleri (`code_validator.py`):**
  - [ ] `_FORBIDDEN_SANDBOX_BASENAMES`, `_FORBIDDEN_SANDBOX_SUFFIXES`, `_ALLOWED_OVERRIDE_SUFFIXES = {".py", ".m"}` sabitlerini ve `_validate_sandbox_rel_path` yardımcısını ekle (Windows segment, ADS `:`, reserved names, çoklu uzantı, Unicode NFC + casefold çakışma kontrolü).
  - [ ] `run_isolated_python_validation`: `filename` doğrulaması (yasaklı ad/ADS/reserved/non-`.py` -> sessizce `"candidate.py"` yapma, `SANDBOX_OVERRIDE_POLICY` ile reddet).
  - [ ] `run_workspace_pytest_sandbox`:
    - `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini` kopyalamasını kaldır.
    - `ws_root`, ata dizinler, tüm taranan dizin/dosyalar ve `sandbox_dir` için Win32 `windows_appcontainer._assert_not_reparse_node` uygula (`Path.is_symlink()` tek başına yeterli sayılmaz).
    - Tek-okuma TOCTOU-güvenli kopyalama + okunan gerçek bayt üzerinden `max_total_bytes` denetimi.
    - `.m` override'larını yalnız `validate_matlab_static` ile doğrula, Python `sandbox_dir` içine **kopyalama**; bilinmeyen uzantıları fail-closed reddet.
    - `tests/conftest.py` ve meşru `.py` paket / relative import yapılarının çalıştığını koru.
- **Test komutları:**
  ```powershell
  M:\LocalAI\.venv\Scripts\python.exe -m pytest M:\LocalAI\agent_system\tests\test_phase17_1_runtime_integration.py -k "stage3 or override or reparse or junction or matlab or conftest" -p no:cacheprovider -v
  ```
- **Beklenen sonuç:** Tüm negatif yasaklı-dosya / junction / TOCTOU / Unicode testleri ve pozitif `.py` / `.m` / `conftest.py` testleri `PASSED`.
- **Durdurma kriteri:** Herhangi bir yasaklı dosyanın sandbox'a yazılması veya `mklink /J` hedefinin okunması.
- **Acceptance criteria:** `REV-3C-02` tüm ret ve pozitif uyumluluk kriterleri gerçek Windows üzerinde doğrulandı.

---

### Stage 4 — Runtime Lease / Stage Entegrasyonu (`AUD-3C-04`, `AUD-3C-05`, `REV-3C-03`)
- **Ön koşullar:** Stage 1, 2, 3 geçti.
- **Değiştirilecek dosyalar:** `runtime_staging.py`, `windows_job.py`, `tests/test_phase17_1_runtime_staging.py`, `tests/test_phase17_1_runtime_integration.py`.
- **Dosya görevleri:**
  - [ ] `runtime_staging.py`: `class RuntimeNotFoundError(RuntimeIntegrityError):` ekle; `_validate_managed_path` (`630-631`) yalnızca hedef dizin gerçekten yokken (`not abs_target.exists() and not abs_target.is_symlink()`) `RuntimeNotFoundError` fırlatsın.
  - [ ] `windows_job.py`: `_ensure_and_acquire_runtime_lease` + `run_staged_python_in_appcontainer` implementasyonu:
    - `spec` hash doğrulaması kilit öncesi (fail-closed `PRODUCTION_RUNTIME_SPEC=None`).
    - Hızlı yol: `candidate_dir.exists()` -> `acquire_runtime_lease` (`SHARED` + `verify_staged_runtime`).
    - Yalnız `not candidate_dir.exists()` veya `RuntimeNotFoundError` (prune yarışı) iken en fazla 1 kez `stage_runtime` (`EXCLUSIVE`) -> `acquire_runtime_lease` (`SHARED`).
    - Mevcut dizinde herhangi bir tamper/manifest/hash/reparse hatası -> fallback YOK, doğrudan `RuntimeIntegrityError`.
    - `bootstrap_mode` (`"sandbox_runner"` / `"pytest_bootstrap"`), `workspace_path_args` (`eff_ws` içi & reparse-free), `extra_args` (ayrı yol-dışı argümanlar), `lpApplicationName=str(info.python_exe)`, `["-I", "-B", "-X", "utf8", ...]`.
- **Test komutları:**
  ```powershell
  M:\LocalAI\.venv\Scripts\python.exe -m pytest M:\LocalAI\agent_system\tests\test_phase17_1_runtime_staging.py M:\LocalAI\agent_system\tests\test_phase17_1_runtime_acl.py M:\LocalAI\agent_system\tests\test_phase17_1_runtime_integration.py -k "stage4 or lease or prune or tamper or race" -p no:cacheprovider -v
  ```
- **Beklenen sonuç:** 3A (`33 passed, 1 skipped`) + 3B (`14 passed`) + tüm 8 `REV-3C-03` yarış senaryosu testleri (gerçek 2 OS süreçli lease/prune dahil) `PASSED`.
- **Durdurma kriteri:** Tamper hatasında yeniden stage çalışması, kilit sırası ihlali veya aktif runtime'ın silinmesi.
- **Acceptance criteria:** Tüm 8 `REV-3C-03` yarış senaryosu ve paralel `SHARED` lease paylaşımı doğrulandı.

---

### Stage 5 — CodeValidator Entegrasyonu (`AUD-3C-01..07`)
- **Ön koşullar:** Stage 1–4 geçti.
- **Değiştirilecek dosyalar:** `code_validator.py`, `tests/test_phase17_1_runtime_integration.py`, `tests/test_phase17_1_job_object.py`.
- **Dosya görevleri (`code_validator.py`):**
  - [ ] `StagedRuntimeConfig`, `ValidationErrorCategory(str, Enum)`, `ValidationResult(+appcontainer_enforced, +error_category, @property is_fatal_infrastructure_error, @property is_retryable)` ekle.
  - [ ] `import subprocess`, `import sys`, `run_in_job_object` importu ve `_SANDBOX_RUNNER_TEMPLATE` sabitini kaldır (`code_validator.py` içinde sıfır `sys.executable` / `subprocess` / `run_in_job_object`).
  - [ ] `run_isolated_python_validation`, `run_workspace_pytest_sandbox` (`returncode == 5` dahil) ve `validate_pending_write` fonksiyonlarını `windows_job.run_staged_python_in_appcontainer` üzerine geçir; timeout sınırlarını (`30.0s` / `60.0s`) ve `JobLimits` tavanlarını zorla.
  - [ ] `JobTerminationUncertainError` durumunda geçici `tmp_dir` / `sandbox_dir` silinmeden bırakılsın ve `FATAL_TERMINATION_UNCERTAIN` dönsün.
  - [ ] `tests/test_phase17_1_job_object.py:387, 654-675` testlerini host `.venv` fallback açmadan yeni fail-closed / `SKIPPED` (CPython yoksa) sözleşmesine uyarla.
- **Test komutları:**
  ```powershell
  M:\LocalAI\.venv\Scripts\python.exe -m pytest M:\LocalAI\agent_system\tests\test_phase17_1_job_object.py M:\LocalAI\agent_system\tests\test_phase17_1_runtime_integration.py -p no:cacheprovider -v
  ```
- **Beklenen sonuç:** Üretim `PRODUCTION_RUNTIME_SPEC` ile fail-closed, sıfır host `.venv` fallback (AST/import kontrolü `0` referans), sentetik + gerçek Windows AppContainer testleri `PASSED`; gerçek CPython 3.13.15 canlı testi artifact yoksa açıkça `SKIPPED`.
- **Durdurma kriteri:** Herhangi bir koşulda `sys.executable` veya `run_in_job_object` çağrılması.
- **Acceptance criteria:** `code_validator.py` tamamen staged AppContainer + Job Object üzerine taşınmış.

---

### Stage 6 — EngineeringRunner ve `graph/nodes.py` + `graph/workflow.py` Entegrasyonu (`AUD-3C-02`, `AUD-3C-06`, `BP-3C-01`, `BP-3C-02`)
- **Ön koşullar:** Stage 5 geçti.
- **Değiştirilecek dosyalar:** `engineering_runner.py`, `graph/nodes.py`, `graph/workflow.py`, `tests/test_phase6_multi_agent.py`, `tests/test_phase7_live_and_validation.py`, `tests/test_phase8_platform_and_sandbox.py`, `tests/test_phase9_engineering_agent.py`, `tests/test_phase10_engineering.py`, `tests/test_phase17_1_runtime_integration.py`.
- **Dosya görevleri:**
  - [ ] `engineering_runner.py`:
    - `EngineeringTaskRunner.__init__` içine opsiyonel `runtime_config: StagedRuntimeConfig | None = None` ekle ve `_run_tester` içinde `.py`/`.m` override filtrelemesiyle aktar.
    - `sec_checks["appcontainer_enforced"] = False` ile başlat (`430-437`), `_run_tester` sonucuyla güncelle, `update_context` (`620-627`) içinde sakla ve `resume_engineering_task` (`690-697`) içinde context'ten yükle (`BP-3C-02`).
    - Ana döngü (`556-558`): `if not last_test_res.is_retryable:` -> retry yapmadan hemen `self._fail_report(...)` dön (audit kaydı `metrics_store` + `event_logger` ile birlikte).
    - `_prompt_and_apply` (`868-920`): `final_res.appcontainer_enforced` ile `sec_checks` güncelle ve `final_res.is_fatal_infrastructure_error` iken `error_type="SandboxInfraError"` kaydet (`BP-3C-02`).
  - [ ] `graph/nodes.py` & `graph/workflow.py` (`BP-3C-01`):
    - `GraphDeps` (`45-49`) ve `AgentWorkflow.__init__` (`75-113`) içine opsiyonel `runtime_config: StagedRuntimeConfig | None = None` ekle; `validate_pending_write` (`graph/nodes.py:436`) ve `_get_engineering_runner()` (`graph/workflow.py:566`) çağrılarına aktar.
    - `_evaluate_subtask` (`graph/nodes.py:442-454`): `if not val_res.is_retryable:` -> `updated["status"] = "failed"`, `retry_feedback = None` dön (fatal altyapı veya policy ihlalinde Coder retry kesin durdurulur).
  - [ ] Phase 6–10 testleri: Orkestratör akış testlerinde (LLM/retry/approval/checkpoint) `code_validator` sonucunu açık `monkeypatch` stub'ı ile ayır; gerçek Python sandbox testlerini (`test_phase7`, `test_phase8`) CPython 3.13.15 artifact yoksa açık `pytest.skip(...)` olarak raporla (üretimde sıfır fallback).
- **Test komutları:**
  ```powershell
  Set-Location M:\LocalAI\agent_system
  M:\LocalAI\.venv\Scripts\python.exe -m pytest tests\test_phase6_multi_agent.py tests\test_phase7_live_and_validation.py tests\test_phase8_platform_and_sandbox.py tests\test_phase9_engineering_agent.py tests\test_phase10_engineering.py tests\test_phase17_1_runtime_integration.py -p no:cacheprovider -v -m "not live"
  ```
- **Beklenen sonuç:** Tüm orkestratör & yeni Stage 6 testleri `PASSED`; yalnız gerçek CPython 3.13.15 gerektiren canlı testler açıkça `SKIPPED`.
- **Durdurma kriteri:** Fatal altyapı hatasında `engineering_runner` veya `graph/nodes.py`'nin 2. Coder çağrısını yapması ya da `sec_checks["appcontainer_enforced"]` yanlış `True` dönmesi.
- **Acceptance criteria:** Hem `EngineeringTaskRunner` hem `AgentWorkflow` (`graph/nodes.py`) fatal hatalarda retry kesiyor ve gerçek AppContainer durumunu raporluyor.

---

### Stage 7 — Tam Regresyon ve Bağımsız Güvenlik Doğrulaması
- **Ön koşullar:** Stage 1–6 tümü `PASSED`.
- **Komutlar:**
  ```powershell
  Set-Location M:\LocalAI\agent_system
  M:\LocalAI\.venv\Scripts\python.exe -m pytest tests\test_phase17_1_job_object.py tests\test_phase17_1_appcontainer.py tests\test_phase17_1_appcontainer_process.py tests\test_phase17_1_runtime_staging.py tests\test_phase17_1_runtime_acl.py tests\test_phase17_1_runtime_integration.py -p no:cacheprovider -v
  M:\LocalAI\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -v -m "not live"
  git diff --check
  git status --short
  ```
- **Beklenen sonuç:** Sıfır `FAILED`; tüm `SKIPPED` testlerin birebir listesi ve gerekçesi (yalnız gerçek CPython 3.13.15 artifact yokluğu) `PHASE17_1B_3C_IMPLEMENTATION_REPORT.md` içine ham çıktılarla kaydedilir; `git diff --check` exit code `0`.
- **Durdurma kriteri:** Herhangi bir test hatası, gizlenmiş `SKIPPED`, veya üretim kodunda `sys.executable`/fallback sızıntısı.

---

## 2. Beş-Kategorili Test Kontrol Listesi (`tests/test_phase17_1_runtime_integration.py`)

| Kategori | Zorunlu Test Vakaları | Not (Mock != Gerçek OS) |
|---|---|---|
| **1. Unit Tests** | `JobLimits` (`bool`/`NaN`/`inf`/`-inf`/`<=0`/`>60s`/`kill_on_close=False`); `ValidationErrorCategory` & `is_fatal_infrastructure_error`/`is_retryable`; `candidate_overrides` allowlist/denylist (`.pth`, `sitecustomize.py`, `usercustomize.py`, `.dll`/`.pyd`/`.exe`/`.com`/`.bat`/`.cmd`/`.ps1`/`.vbs`, config, bilinmeyen uzantı, çoklu uzantı, ADS, reserved names, Unicode NFC/casefold); `.m` MATLAB ayrımı; `tests/conftest.py` pozitif; `code_validator` AST'inde `0` `sys.executable`/`subprocess`/`run_in_job_object`; `PRODUCTION_RUNTIME_SPEC=None` fail-closed. | Yalnız sözleşme/girdi mantığı kanıtıdır. |
| **2. Mocked Windows API Tests** | `CreateProcessW` `lpApplicationName == str(info.python_exe)` + boşluklu yol quoting + `workspace_path_args` vs `extra_args`; `AssignProcessToJobObject`/`ResumeThread` hata rollback'i; `TerminateJobObject` == `0` ve `WaitForSingleObject` timeout/STILL_ACTIVE -> `JobTerminationUncertainError` + erken ACL/profil/workspace revoke edilmediği; `main_exc` + cleanup hatası `add_note` + `_LOGGER.error`; `EngineeringTaskRunner` ve `graph/nodes.py` fatal retry kesimi + `sec_checks["appcontainer_enforced"]`. | Hata enjeksiyonu ve sözleşme kanıtıdır; OS izolasyon kanıtı DEĞİLDİR. |
| **3. Gerçek Windows API Tests** | `CREATE_SUSPENDED` + Job Object assignment; `kill_on_close=True` parent `subprocess.Popen` `proc.kill()` ile child ölüm doğrulaması; timeout process-tree termination; `mklink /J` workspace junction'ın dosya okunmadan reddedilmesi; `LockFileEx` paralel `SHARED` lease paylaşımı; gerçek 2 OS süreçli `acquire_runtime_lease` vs `prune_old_runtimes` / `prune_orphaned_runtime_aces` yarışı; `RuntimeNotFoundError` missing-only 1-fallback vs. mevcut dizinde 1-byte tamper'da fail-closed `RuntimeIntegrityError`. | Gerçek Windows çekirdek/NTFS kanıtıdır (mock yasak). |
| **4. Gerçek AppContainer Integration Tests** | Staged runtime `RX` (`0x001200A9`) okuma OK / yazma `WinError 5`; workspace `RWX` yazma OK; `workspace == runtime_dir` ön-ACL ret (`grant_workspace_acl == 0`); workspace dışına erişim reddi; child process confinement; normal & hata yolunda tam ACL/profil/lease cleanup; parent crash sonrası `prune_orphaned_runtime_aces` yetim ACE temizliği. | Gerçek Windows AppContainer profil/SID + DACL + Job Object kanıtıdır. |
| **5. Gerçek CPython Artifact Integration Tests** | Gerçek `python-3.13.15-embed-amd64.zip` + 6 pinned wheel çıkarma; düz embeddable kök + `python313._pth`; `python.exe -I -B -X utf8` bootstrap import (`_sandbox_runner.py`, `_pytest_bootstrap.py`); çok-dosyalı `.py` + `tests/conftest.py` `pytest` koşusu; zararlı `pyproject.toml`/`pytest.ini` etkisizliği; host `.venv` (`langsmith`/`anyio`) `ModuleNotFoundError`. | **Gerçek çevrimdışı artifact yoksa açıkça `SKIPPED` kalır; asla `PASSED` sayılmaz.** |

---

## 3. Production Gate (15 Zorunlu Kalem — 3C'den Ayrı Kapı)

3C implementasyonunun bitmesi **production-ready olduğu anlamına gelmez**. Üretimde çalıştırmadan önce aşağıdaki 15 maddenin tamamı tek tek doğrulanmalıdır; hash değerleri bilinmedikçe `PRODUCTION_RUNTIME_SPEC` alanları **`None`** kalır ve fail-closed davranır:

- [ ] **PG-01:** Resmi CPython 3.13.15 Windows embeddable (amd64) artifact kaynağı doğrulandı.
- [ ] **PG-02:** Resmi kaynak imza/checksum (GPG/Sigstore/python.org SHA-256) doğrulaması tamamlandı.
- [ ] **PG-03:** `python-3.13.15-embed-amd64.zip` için gerçek SHA-256 hesaplandı ve `PRODUCTION_RUNTIME_SPEC.embeddable.sha256` içine sabitlendi.
- [ ] **PG-04:** Altı pinned wheel (`pytest==9.2.0`, `pygments==2.21.0`, `pluggy==1.7.0`, `packaging==26.4`, `iniconfig==2.3.1`, `colorama==0.4.6`) için gerçek SHA-256 değerleri doğrulandı ve sabitlendi.
- [ ] **PG-05:** Kanonik `runtime_manifest.json` SHA-256 özeti (`pinned_manifest_sha256`) güvenilen kaynak kodda sabitlendi.
- [ ] **PG-06:** Gerçek bundle üzerinde `stage_runtime(spec=PRODUCTION_RUNTIME_SPEC)` (`max_extracted_files` / `max_extracted_bytes` dahil) hatasız tamamlandı.
- [ ] **PG-07:** Gerçek `python.exe -I -B -X utf8` smoke testi (`sys.flags.utf8_mode == 1`, `sys.dont_write_bytecode is True`, `__pycache__` yok) geçti.
- [ ] **PG-08:** Gerçek AppContainer (`CapabilityCount=0`, Low IL `S-1-16-4096`) içinde staged `python.exe` yürütmesi geçti.
- [ ] **PG-09:** Gerçek çok-dosyalı `pytest` + `tests/conftest.py` + `pygments` entegrasyonu sıfır `PytestConfigWarning` ve sıfır `.venv` paket sızıntısıyla geçti.
- [ ] **PG-10:** Canlı AppContainer Python içinden `runtime_dir` ve `bootstrap\` yazma/silme girişimi `WinError 5` aldı.
- [ ] **PG-11:** Canlı AppContainer Python içinde workspace okuma/yazma çalıştı, workspace dışı kullanıcı/sistem yolları reddedildi.
- [ ] **PG-12:** Canlı AppContainer Python'da sonsuz döngü + torun süreç ağacı Job Object timeout ile sonlandırıldı.
- [ ] **PG-13:** Canlı parent host `TerminateProcess` çöküşünde `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` çocuk Python'ı kapattı ve `LockFileEx` serbest kaldı.
- [ ] **PG-14:** Çöküş/temizlik sonrası `prune_orphaned_runtime_aces` ölü SID'leri temizleyip kullanıcı/`SYSTEM`/canlı SID'leri korudu.
- [ ] **PG-15:** Bağımsız Final Production Security Audit **`GO`** verdi.

---

## 4. Bağımsız Post-3C Güvenlik Denetimi Gate'i

3C kodlaması (`Stage 0..7`) bittiğinde `PHASE17_1B_3C_IMPLEMENTATION_REPORT.md` üretilecek ve bağımsız kod denetiminden şu kriterlerle geçecektir:
- [ ] Üretim kodunda (`tests/` hariç) sıfır `sys.executable`, sıfır `run_in_job_object` kullanımı (`windows_job.py` tanımı hariç), sıfır host `.venv` fallback.
- [ ] Tüm `AUD-3C-01..07`, `REV-3C-01..04` ve `BP-3C-01..03` kaynak satırlarıyla doğrulanmış.
- [ ] 3A/3B kilit sırası (`runtime.lock -> runtime_acl.lock -> _RUNTIME_STATE_LOCK -> _PROFILE_LIFECYCLE_LOCK`) ihlal edilmemiş.
- [ ] Tüm gerçek Windows testleri `PASSED`, gerçek CPython testleri artifact yoksa açıkça `SKIPPED` raporlanmış.
- [ ] `git diff --check` exit code `0`, yetkisiz Git mutasyonu yok.

---

## 5. Başlangıç vs. Bitiş Git Doğrulaması

- **Başlangıç (Blueprint öncesi):**
  - Branch: `phase17.1-job-object`
  - `HEAD`: `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`
  - `git diff --check`: Exit code `0`
  - `git status --short`: `2 M` (`tests/test_phase17_1_appcontainer_process.py`, `windows_appcontainer.py`) + `18 ??`
- **Bitiş (Blueprint sonrası — doğrulandı):**
  - Branch: `phase17.1-job-object` (değişmedi)
  - `HEAD`: `7a0f10b4e09c77a277c489ec2e99f5074fcc8194` (değişmedi)
  - `git diff --check`: Exit code `0` (`GIT_DIFF_CHECK_EXIT=0`)
  - `git status --short`: `2 M` (değişmedi) + `21 ??` (**yalnızca bu görevde istenen 3 yeni Markdown dosyası eklendi:** `PHASE17_1B_3C_COMPREHENSIVE_SECURITY_REVIEW.md`, `PHASE17_1B_3C_FINAL_IMPLEMENTATION_DESIGN.md`, `PHASE17_1B_3C_IMPLEMENTATION_CHECKLIST.md`; kaynak kod, testler ve önceki raporlar değiştirilmedi).

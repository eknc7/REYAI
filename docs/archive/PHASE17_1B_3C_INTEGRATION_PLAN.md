# Phase 17.1B-3C — Runtime Validator & Windows Job Entegrasyon Planı

**Tarih:** 2026-12-02  
**Depo:** `M:\LocalAI\agent_system`  
**Ön Koşul Durumu:** 3A (`runtime_staging.py`), 3B (`windows_appcontainer.py` RX ACL / Lease / Prune) ve 3B Final Gate Closure (`GO`) tamamlanmıştır.  
**Bu Belgenin Kapsamı:** Yalnızca Phase 17.1B-3C tasarım ve entegrasyon planıdır. **Bağımsız güvenlik incelemesi tamamlanmadan hiçbir `.py` dosyası değiştirilmeyecek ve kodlamaya başlanmayacaktır.**

---

## 1. Mevcut Mimari ve Çağrı Zinciri Analizi

### 1.1 Mevcut Çağrı Zinciri
Şu an üretim kodunda doğrulama akışı şu sırayla çalışmaktadır:
1. **`engineering_runner.py` -> `_run_tester` (`260-301`)**:
   - Proje veya override listesinde test varsa `code_validator.run_workspace_pytest_sandbox(...)` çağırır (`270`, `278`).
   - Test yoksa `.py` dosyaları için `code_validator.run_isolated_python_validation(...)` çağırır (`289`).
2. **`code_validator.validate_pending_write` (`541-571`)**:
   - `workspace_root / "tests"` dizini varsa `run_workspace_pytest_sandbox(...)`, yoksa `run_isolated_python_validation(...)` çağırır (`555`, `562`).
3. **`code_validator.run_isolated_python_validation` (`206-281`)**:
   - `validate_python_static(code)` sonrası `tempfile.TemporaryDirectory(prefix="localai_sandbox_")` açar (`221`), yazılabilir geçici klasöre `_SANDBOX_RUNNER_TEMPLATE` yazar (`226`) ve `windows_job.run_in_job_object([sys.executable, "-I", str(runner_path), str(cand_path)], ...)` ile **host Python / `.venv` yorumlayıcısını normal kullanıcı token'ında** çalıştırır (`240-245`).
4. **`code_validator.run_workspace_pytest_sandbox` (`341-539`)**:
   - Workspace içindeki `.py` dosyalarının yanında **`pytest.ini`, `pyproject.toml`, `setup.cfg` dosyalarını da geçici klasöre kopyalar** (`378-382`).
   - `PYTHONPATH` ortam değişkeni enjekte ederek `windows_job.run_in_job_object([sys.executable, "-s", "-m", "pytest", "-q", "--tb=short", "-o", f"cache_dir={cache_dir}"], ...)` ile **host `.venv` `pytest` ve eklentilerini normal kullanıcı token'ında** çalıştırır (`466-494`).
5. **`windows_job.py` (`877-1104`)**:
   - `run_in_job_object` (`877-902`) yalnızca Job Object + `HANDLE_LIST` uygular; AppContainer kullanmaz.
   - `run_in_appcontainer_job` (`960-1104`) sıfır-capability AppContainer profili + geçici workspace RWX ACL + `build_appcontainer_env` + `CREATE_SUSPENDED` Job Object + `HANDLE_LIST` katmanlarını uygular; ancak henüz `runtime_dir` / `AppContainerRuntimeAclSession` / `acquire_runtime_lease` bağlanmamıştır.

### 1.2 3C'de Kapatılacak Kritik Güvenlik Boşlukları
- **Host `.venv` / `sys.executable` bağımlılığı ve kaçış riski:** `code_validator.py:241, 482` host Python ve host `.venv` paketlerini (`langsmith`, `anyio`, vb.) kullanmaktadır. 3C'de host fallback kesinlikle kaldırılacaktır.
- **Normal kullanıcı token'ı ile yürütme:** `run_in_job_object` dosya sistemi/ağ/kayıt defteri izolasyonu sağlamaz. 3C'de tüm untrusted Python ve pytest yürütmeleri zorunlu olarak `run_in_appcontainer_job` içine alınacaktır.
- **Yazılabilir workspace runner şablonu:** `_SANDBOX_RUNNER_TEMPLATE` (`code_validator.py:111-153`) geçici çalışma alanında oluşmaktadır; `<runtime_dir>\bootstrap\_sandbox_runner.py` (`RX`, manifest pinli) kullanılacaktır.
- **Workspace pytest config ve `PYTHONPATH` enjeksiyonu (`F-B3-04`, `N-B3-04`, `N-B3-05`):** `pytest.ini`, `pyproject.toml`, `setup.cfg` kopyalaması (`code_validator.py:380`) ve `PYTHONPATH` / `-o cache_dir=` kullanımı kaldırılacak; immutable `<runtime_dir>\bootstrap\_pytest_bootstrap.py` (`-c sandbox_pytest.ini`, `--rootdir=<ws>`, `-o addopts=`, `-p no:cacheprovider`, `--import-mode=importlib`, `str(ws)`) kullanılacaktır.
- **Pinlenmemiş üretim spesifikasyonu riski:** `runtime_staging.PRODUCTION_RUNTIME_SPEC` içindeki `sha256` ve `pinned_manifest_sha256` alanları `None` iken (`runtime_staging.py:249-304`) üretim çalıştırması **kesinlikle fail-closed reddedilmeli**, asla host fallback veya çevrimdışı indirme yapılmamalıdır.

---

## 2. Hedef 3C Mimarisi ve Dosya/Fonksiyon Bazlı Değişiklik Planı

### 2.1 `windows_job.py`

1. **`run_in_appcontainer_job` (`960-1104`) genişletmesi (geriye dönük uyumlu + fail-closed):**
   - Yeni opsiyonel parametreler:
     - `runtime_dir: str | Path | None = None`
     - `allowed_runtime_root: str | Path | None = None`
     - `runtime_acl_lock_timeout_seconds: float = 30.0`
   - `runtime_dir is not None` ise:
     - Mevcut sırayı bozmadan **Adım 4 (profil + SID) ve workspace ACL sonrasında**, `build_appcontainer_env` ve `_run_in_job_core` **öncesinde** `windows_appcontainer.AppContainerRuntimeAclSession(runtime_dir, profile.sid_str, allowed_runtime_root=allowed_runtime_root, workspace=eff_ws, lock_timeout_seconds=runtime_acl_lock_timeout_seconds, require_active_lease=True)` bağlam yöneticisine girilir.
     - `AppContainerRuntimeAclSession.__enter__()` kendi içinde `validate_runtime_dir_path`, `_assert_workspace_runtime_separated` ve `require_active_lease=True` altında `grant_runtime_readonly_acl` (`0x001200A9`) uygular.
     - Çıkışta (`exit` / hata / timeout) ilk olarak `AppContainerRuntimeAclSession.__exit__()` runtime RX ACL'ini geri alır, ardından `finally:` bloğu workspace ACL'ini, owned workspace'i, AppContainer profilini ve profil lease'ini temizler.
   - **Cleanup hata görünürlüğü sıkılaştırması (`1064-1104`):**
     - `main_failed` iken `cleanup_errors` doluysa `finally:` yalnızca hatayı bastırmak yerine `_LOGGER.error(...)` ile loglar ve mümkünse ana istisnaya `add_note(...)` ekler (`AppContainerRuntimeAclSession.__exit__` zaten `exc_val.add_note` ve `_LOGGER.error` uygulamaktadır).

2. **Yeni 3C Orkestrasyon Giriş Noktası — `run_staged_python_in_appcontainer(...)`:**
   - **Konum:** `windows_job.py`
   - **İmza (tasarım):**
     ```python
     def run_staged_python_in_appcontainer(
         script_args: Sequence[str],
         *,
         spec: runtime_staging.RuntimeSpec = runtime_staging.PRODUCTION_RUNTIME_SPEC,
         artifacts_dir: str | Path | None = None,
         runtime_root: str | Path | None = None,
         workspace: str | Path | None = None,
         allowed_temp_root: str | Path | None = None,
         cwd: str | Path | None = None,
         profile_name: str | None = None,
         limits: JobLimits | None = None,
         lock_timeout_seconds: float = runtime_staging.DEFAULT_LOCK_TIMEOUT_SECONDS,
         lp_desktop: str | None = r"Winsta0\Default",
         delete_profile_on_exit: bool = True,
     ) -> JobRunResult:
     ```
   - **Güvenlik sınırları:**
     - Hiçbir koşulda `sys.executable` veya konak `.venv` yolu almaz ve döndürmez.
     - `PRODUCTION_RUNTIME_SPEC` (`sha256=None` / `pinned_manifest_sha256=None`) doğrudan `stage_runtime(...)` içinde `RuntimeIntegrityError` fırlatarak fail-closed reddedilir.
     - `stage_runtime` -> `acquire_runtime_lease` -> `run_in_appcontainer_job(..., runtime_dir=info.runtime_dir, allowed_runtime_root=eff_runtime_root, ...)` sırasını işletir.
     - Komut satırını **`[str(info.python_exe), "-I", "-B", "-X", "utf8", *validated_script_args]`** olarak kendisi kurar:
       - `info.python_exe` doğrulanmış `<runtime_dir>\python.exe` olmak zorundadır; dışarıdan executable geçirilemez.
       - İlk script argümanı (`script_args[0]`) mutlaka `info.bootstrap_dir` (`<runtime_dir>\bootstrap`) altındaki izin verilen giriş noktalarından biri (`_sandbox_runner.py` veya `_pytest_bootstrap.py`) olarak doğrulanır; workspace içi script'lerin doğrudan `-m`/script olarak çağrılması engellenir.
     - `extra_path_entries=[info.runtime_dir]` geçirir; `env=None` tutar (kullanıcı kontrollü `PYTHONPATH`, `PYTHONHOME`, `PYTEST_*` enjeksiyon yüzeyi sıfırdır; `build_appcontainer_env` zaten `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"`, `PYTHONUTF8="1"`, `PYTHONDONTWRITEBYTECODE="1"` sabitler).

---

### 2.2 `code_validator.py`

1. **Yeni `StagedRuntimeConfig` dataclass (`frozen=True`):**
   - Varsayılanları üretim için kesin güvenli ve pinlidir:
     - `spec: RuntimeSpec = PRODUCTION_RUNTIME_SPEC`
     - `artifacts_dir: str | Path | None = None`
     - `runtime_root: str | Path | None = None`
     - `allowed_temp_root: str | Path | None = None`
     - `lock_timeout_seconds: float = 30.0`
   - Üretimde ortam değişkeniyle `PRODUCTION_RUNTIME_SPEC` pinlemesini gevşeten veya `.venv` fallback'i açan **hiçbir bayrak/mekanizma eklenmeyecektir**. Testler yalnızca kontrollü dependency injection ile kendi sentetik `StagedRuntimeConfig(spec=..., artifacts_dir=..., runtime_root=..., allowed_temp_root=...)` nesnesini geçirir.

2. **`ValidationResult` (`156-167`) alan eklemesi:**
   - `appcontainer_enforced: bool = False` (yalnızca `JobRunResult.appcontainer_enforced is True` olduğunda `True`).

3. **`run_isolated_python_validation` (`206-281`) dönüşümü:**
   - İmza: `runtime_config: StagedRuntimeConfig | None = None` opsiyonel parametresi eklenir; `None` ise `StagedRuntimeConfig()` (`PRODUCTION_RUNTIME_SPEC`) kullanılır.
   - Workspace oluşturma:
     - Geçici klasör `allowed_temp_root` içinde (`tempfile.TemporaryDirectory(prefix="localai_ac_iso_", dir=str(eff_temp_root))`) açılır; `windows_appcontainer.validate_temp_workspace_path` sınırları içinde kalır.
     - Artık `_SANDBOX_RUNNER_TEMPLATE` geçici çalışma alanına yazılmaz (`_SANDBOX_RUNNER_TEMPLATE` üretim çalıştırmasından çıkarılır); bunun yerine runtime içi `<bootstrap_dir>\_sandbox_runner.py` hedeflenir.
   - Çalıştırma:
     - `windows_job.run_staged_python_in_appcontainer(["_sandbox_runner.py", str(cand_path)], ..., workspace=tmp_path, cwd=tmp_path, limits=eff_limits)` çağrılır.
     - `RuntimeStagingError`, `AppContainerError`, `JobObjectError` yakalandığında fail-closed `ValidationResult(ok=False, ..., appcontainer_enforced=False)` dönülür; **eski `run_in_job_object` veya `subprocess` fallback'i kesinlikle yoktur**.

4. **`run_workspace_pytest_sandbox` (`341-539`) dönüşümü:**
   - İmza: `runtime_config: StagedRuntimeConfig | None = None` opsiyonel parametresi eklenir.
   - Config dosyası kopyalama kaldırması (`378-382`):
     - `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`, `.pth`, `sitecustomize.py`, `usercustomize.py` dahil hiçbir yapılandırma/hook dosyası sandbox workspace'ine kopyalanmaz ve `candidate_overrides` üzerinden de kabul edilmez (yalnızca `.py` ve izin verilen statik analiz dosyaları işlenir).
     - Sandbox workspace içi `src/` salt-okunur işaretlemesi (`455-459`) korunur; ancak `sys.executable`, `PYTHONPATH` env dict'i ve `-o cache_dir=...` tamamen kaldırılır.
   - Çalıştırma:
     - `sandbox_dir` `allowed_temp_root` altında oluşturulur (`mkdtemp(prefix="localai_ac_ws_", dir=str(eff_temp_root))`).
     - `src_dir = str(sandbox_dir / "src")` yalnızca `(sandbox_dir / "src").is_dir()` ise geçirilir.
     - `windows_job.run_staged_python_in_appcontainer(["_pytest_bootstrap.py", str(sandbox_dir), src_dir], ..., workspace=sandbox_dir, cwd=sandbox_dir, limits=eff_limits)` çağrılır.
     - `_pytest_bootstrap.py` (`runtime_staging.py:364-402`) içeride zaten:
       - `os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"`
       - güvenilen `json`, `pytest` önyüklemesi (`sys.path.append` öncesi)
       - `sandbox_dir` ve varsa `src_dir` yollarını `sys.path.append(...)` ile ekleme
       - `-c sandbox_pytest.ini`, `--rootdir={ws_dir}`, `-o addopts=`, `-p no:cacheprovider`, `--import-mode=importlib`, `-q`, `--tb=short`, `ws_dir` çalıştırma
       adımlarını gerçekleştirir.
   - `proc.returncode == 5` (test bulunamadı -> tek dosya fallback `513-519`):
     - `runtime_config=eff_config` aynı şekilde `run_isolated_python_validation(...)` içine geçirilir.

5. **`validate_pending_write` (`541-571`) güncellemesi:**
   - Opsiyonel `runtime_config: StagedRuntimeConfig | None = None` parametresini `run_workspace_pytest_sandbox` ve `run_isolated_python_validation` çağrılarına aktarır.

---

### 2.3 `engineering_runner.py`
- Yalnızca 3C ile doğrudan ilgili dar kapsamlı bağlantı yapılır:
  - `EngineeringRunner.__init__` / `_run_tester` (`260-301`) üzerinden opsiyonel `runtime_config: StagedRuntimeConfig | None = None` aktarılır (`None` iken üretim varsayılanı olan `PRODUCTION_RUNTIME_SPEC` fail-closed devrede kalır).
  - Test doğrulama sonucu raporlanırken `res.appcontainer_enforced` alanı güvenlik/doğrulama özetine yansıtılır. 3C dışındaki akışlara refactoring yapılmaz.

---

## 3. Zorunlu 13 Adımlı Yürütme Sırası, Kilit Hiyerarşisi ve Rollback Planı

### 3.1 Kilit Sırası İnvariantı (3B ile %100 Uyumlu)
Global kilit sırası **daima** korunur:
`runtime.lock (SHARED/EXCLUSIVE)` $\rightarrow$ `runtime_acl.lock (EXCLUSIVE)` $\rightarrow$ `runtime_staging._RUNTIME_STATE_LOCK (RLock)` $\rightarrow$ `windows_appcontainer._PROFILE_LIFECYCLE_LOCK (Lock)`

Hiçbir 3C fonksiyonu iç kilidi tutarken dış kilidi istemez.

### 3.2 13 Adımlı Çalıştırma Akışı

| Adım | İşlem | Çağrılan API / Konum | Tutulan Kilit / Koruma | Başarısızlıkta Rollback |
|---|---|---|---|---|
| **1** | Runtime staging doğrulaması | `runtime_staging.stage_runtime(spec=..., artifacts_dir=..., runtime_root=..., lock_timeout_seconds=...)` | Kendi içinde `runtime.lock(EX)` $\rightarrow$ `_RUNTIME_STATE_LOCK` alır, SHA-256 + `pinned_manifest_sha256` + subtree reparse doğrular, kilidi bırakır. | Hiçbir lease/profil/ACL açılmamış; `.staging_*` varsa siler ve fail-closed hata fırlatır. |
| **2** | Runtime lease alınması | `with acquire_runtime_lease(info.runtime_dir, spec=spec, runtime_root=eff_root, lock_timeout_seconds=...)` | `runtime.lock(SHARED)` + `_ACTIVE_RUNTIME_LEASES[image_id] += 1` + kilit altında `verify_staged_runtime`. | Lease alınamazsa/verify fail ederse `finally` refcount'u düşürür ve `runtime.lock` serbest bırakır. |
| **3** | Workspace & runtime path doğrulaması | `validate_temp_workspace_path`, `_validate_appcontainer_cwd`, `validate_runtime_dir_path`, `_assert_workspace_runtime_separated` | Yol/reparse/junction/çakışma kontrolü (`.resolve()` + raw normcase + Win32 attributes). | Profil/ACL açılmadan hata; Adım 2 `finally` lease'i bırakır. |
| **4** | AppContainer profili & SID oluşturma | `_acquire_profile_lease(eff_profile_name)` + `create_appcontainer_profile(eff_profile_name, exist_ok=True)` | `_PROFILE_LIFECYCLE_LOCK` altında profil lease (`_ACTIVE_PROFILE_LEASES`). | `create_appcontainer_profile` başarısızsa iç rollback; `_release_profile_lease`; Adım 2 lease bırakır. |
| **5** | Runtime RX ACL + Workspace RWX ACL | `grant_workspace_acl` + `with AppContainerRuntimeAclSession(runtime_dir, sid_str, ..., require_active_lease=True)` | `runtime_acl.lock(EX)` $\rightarrow$ `_RUNTIME_STATE_LOCK` altında aktif lease kontrolü ve yalnız per-run SID için `0x001200A9` (`RX`) ACE. | RX ACL hatasında Workspace RWX ACL revoke, owned workspace silinir, profil silinir, lease bırakılır. |
| **6** | AppContainer environment oluşturma | `build_appcontainer_env(eff_ws, extra_env=None, extra_path_entries=[info.runtime_dir])` | `PYTHON*`/`PYTEST_*` korumalı, `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"`, yalnız sistem dizinleri + `runtime_dir` (asla `.venv` / workspace). | `AppContainerRuntimeAclSession.__exit__` + Adım 11–13 tam rollback. |
| **7** | İzole Python başlatma (`-I -B -X utf8`) | `[str(info.python_exe), "-I", "-B", "-X", "utf8", str(bootstrap_script), ...]` -> `CreateProcessW(CREATE_SUSPENDED, EXTENDED_STARTUPINFO_PRESENT, APPCONTAINER_SID, HANDLE_LIST)` | `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES` (Capabilities=0), explicit `HANDLE_LIST`, `lpDesktop=Winsta0\Default`, SDDL'li pipe'lar. | `CreateProcessW` başarısızsa handle/attr cleanup + Adım 11–13 (`ACL revoke -> profil cleanup -> lease bırakma`). |
| **8** | Windows Job Object limitleri | `AssignProcessToJobObject(h_job, h_process)` -> `ResumeThread(h_thread)` (`_run_in_job_core`) | `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, `ACTIVE_PROCESS_LIMIT`, memory/CPU limitleri; askıda atanıp sonra uyandırılır. | Atama veya `ResumeThread` hatasında `TerminateProcess` + `TerminateJobObject` + Adım 11–13. |
| **9** | Süreç yaşam döngüsü koruması | `WaitForSingleObject(h_process, timeout_ms)` + çıktı drenajı (`reader threads`) | Süreç ve olası alt süreçler bitene dek Adım 2 lease'i ve Adım 5 ACL'si aktif tutulur. | Zaman aşımında süreç ve tüm süreç ağacı kesin sonlandırılır; Adım 10–13 yine çalışır. |
| **10** | Sonlandırma ve handle cleanup | Timeout veya bitişte `TerminateJobObject(h_job, 1)` + `_close_handle_safe` (`h_job`, `h_process`, `h_thread`, pipe/SD/SID handle'ları) | `reader threads` `join(timeout=2.0)` ile toplanır; tüm Win32 handle'ları serbest kalır. | Handle/cleanup hataları biriktirilir; sessiz yutulmaz. |
| **11** | Runtime ACL revoke (ve Workspace ACL revoke) | `AppContainerRuntimeAclSession.__exit__` -> `revoke_runtime_readonly_acl` (`require_active_lease=True`) + `revoke_workspace_acl` | Hâlâ aktif `runtime.lock(SHARED)` lease'i varken (`lease >= 1`) `runtime_acl.lock(EX)` altında RX ACE kaldırılır. | Revoke başarısız olursa `cleanup_error` kaydedilir, `_LOGGER.error` loglanır, hata yükseltilir veya `exc_val.add_note(...)` eklenir. |
| **12** | Profil ve temp workspace cleanup | `delete_appcontainer_profile` (owned ise) + `shutil.rmtree(owned_workspace)` + `_release_profile_lease` | Yalnız bu çalıştırmanın oluşturduğu profil silinir (`created_new=True`); profil kilidi bırakılır. | Hata `cleanup_errors` içine eklenir ve raporlanır. |
| **13** | Runtime lease bırakılması | `acquire_runtime_lease` `finally:` bloğu (`runtime_staging.py:1399-1405`) | `_RUNTIME_STATE_LOCK` altında refcount azalır, ardından `runtime.lock` OS kilidi bırakılır (`UnlockFileEx` + `CloseHandle`). | Lease her koşulda (`try/finally`) serbest kalır; `prune` artık kilidi alabilir. |

### 3.3 Parent Süreç Çökmesi (`TerminateProcess` / SIGKILL) Kurtarma Özeti
- Parent süreç Adım 9 ortasında aniden öldürülürse:
  1. Windows çekirdeği `h_job` handle'ını kapatır; `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` bayrağı sayesinde AppContainer child Python süreci ve alt süreçleri işletim sistemi tarafından anında sonlandırılır.
  2. OS çekirdeği parent sürecin tuttuğu `runtime.lock` / `runtime_acl.lock` dosya handle'larını kapatır; kilitler otomatik serbest kalır.
  3. Geride yalnızca o ölü çalıştırmanın AppContainer SID'sine ait `RX` (`0x001200A9`) ACE'si kalabilir; sonraki bakım/başlatma adımında `prune_orphaned_runtime_aces(runtime_dir, allowed_runtime_root=...)` canlı AppContainer token'larını (`TokenAppContainerSid`) tarayıp hiçbir aktif sürece/lease'e ait olmayan bu yetim ACE'yi güvenli biçimde temizler.

---

## 4. Güvenlik Kontrolleri ve Mevcut Regresyonlara Etki Analizi

### 4.1 Prompt Güvenlik Gereksinimleri Eşlemesi
- **Host Python / `.venv` yasaklı:** `code_validator.py` içinden `sys.executable` tamamen çıkarılır; yalnız `info.python_exe` (`<runtime_dir>\python.exe`) kullanılır.
- **Workspace içi exe/DLL yüklenemez:** `executable` daima `info.python_exe`; çalışma komutu daima `[python.exe, "-I", "-B", "-X", "utf8", ...]`; `build_appcontainer_env` çalışma alanını `PATH`'e eklemez (`_validate_extra_path_entry` workspace yolunu reddeder); `cwd` içerideyse bile `-I` kullanıcı/çalışma dizinini `sys.path[0]` yapmaz ve `_pytest_bootstrap.py` workspace'i sona `append` eder.
- **Runtime immutable:** `stage_runtime` dosyaları salt-okunur işaretler, AppContainer SID'sine yalnız `0x001200A9` (`RX`) verilir; yazma/silme/DAC değişikliği kapalıdır.
- **Workspace dışına traversal engeli:** `code_validator` `relative_to` + `windows_appcontainer` `validate_temp_workspace_path` + `_validate_appcontainer_cwd` + AppContainer token (`CapabilityCount=0`, dış FS kapalı) çok katmanlı koruma sağlar.
- **`PYTHON*` / `PYTEST_*` enjeksiyonu ve plugin autoload kapalı:** `run_staged_python_in_appcontainer` `env=None` geçirir, `build_appcontainer_env` sabitleri kilitler ve `_pytest_bootstrap.py` `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` + `-c sandbox_pytest.ini -p no:cacheprovider -o addopts=` uygular.
- **Job Object & Timeout & Rollback:** `ISOLATED_PYTHON_JOB_LIMITS` / `WORKSPACE_PYTEST_JOB_LIMITS` korunur; timeout sonrası `TerminateJobObject` + handle/ACL/profil/lease cleanup zinciri eksiksiz çalışır.

### 4.2 Mevcut Offline Testlere Etki ve İnceleme Karar Noktası (Kritik)
`code_validator.run_isolated_python_validation` ve `run_workspace_pytest_sandbox` varsayılan olarak `PRODUCTION_RUNTIME_SPEC` (`sha256=None`, `pinned_manifest_sha256=None`) ile **fail-closed** davranacağından ve **host `.venv` fallback'i yasak olduğundan**:
- Çevrimdışı CPython 3.13.15 artifact'ları depoda/makinede pinlenip sağlanana kadar `runtime_config=None` ile `run_isolated_python_validation` veya `run_workspace_pytest_sandbox` çağıran mevcut testler **gerçek yürütmede `RuntimeIntegrityError` nedeniyle `ok=False` (fail-closed) dönecektir**:
  - `tests/test_phase7_live_and_validation.py::test_code_validator_python_sandbox_tests_and_timeout` (`200`)
  - `tests/test_phase8_platform_and_sandbox.py::test_workspace_sandbox_*` (`73, 102, 112, 122`) ve `test_coder_multifile_workspace_pytest_retry_loop`
  - `tests/test_phase9_engineering_agent.py` (sandbox çalıştıran testler)
  - `tests/test_phase10_engineering.py` (sandbox çalıştıran testler)
  - `tests/test_phase17_1_job_object.py::test_win_real_code_validator_profiles_isolated_and_pytest` (`387`) ve `test_mock_non_windows_fail_closed_never_falls_back` (`654`)
- **Önerilen ve Katı Güvenlik İlkelerine Uygun Test Uyum Stratejisi (İnceleme Onayı İçin):**
  1. **Üretim kodunda KESİNLİKLE fallback veya test bypass flag'i konmaz.** `PRODUCTION_RUNTIME_SPEC` her zaman fail-closed kalır.
  2. **`tests/test_phase17_1_job_object.py:387` (`test_win_real_code_validator_profiles_isolated_and_pytest`) ve Phase 7/8 `code_validator` gerçek çalıştırma testleri:**
     - `runtime_config` parametresi üzerinden **yalnızca test dosyası içinde** (ya gerçek pinlenmiş CPython 3.13.15 artifact'ları varsa onları kullanarak, yoksa **explicit `pytest.skip(...)`** ile ya da 3C test mimarisine uygun olarak sözleşme/fail-closed testleriyle) güncellenir; gerçek CPython yoksa **asla PASS gibi gösterilmez, açıkça SKIPPED raporlanır**.
  3. **Phase 9 / Phase 10 çok-ajanlı orkestratör testleri (`test_coder_*`, `test_autonomous_debug_loop_*`, `test_multi_agent_*`):**
     - Bu testlerin amacı LLM/Planner/Coder/Reviewer retry döngüsüdür; `code_validator` gerçek Python alt sürecine ihtiyaç duymayan noktalarda açıkça `monkeypatch` ile `ValidationResult` simüle edilerek veya test-helper `runtime_config` ile ayrıştırılabilir (ve raporlarda neyin mock, neyin gerçek Windows testi olduğu net biçimde ayrılır).
  4. **`tests/test_phase17_1_job_object.py:654` (`monkeypatch.setattr(code_validator, "subprocess", ...)`):** Artık `code_validator` hiç `subprocess` veya `run_in_job_object` kullanmadığından `run_staged_python_in_appcontainer` non-Windows/hata fail-closed sınırını test edecek biçimde güncellenir.

---

## 5. Test Kapsamı Matrisi (`tests/test_phase17_1_runtime_integration.py`)

| # | İstenen Senaryo | Test Türü / Kapsamı | Doğrulanan Gerçek Davranış (Mock vs OS vs Real CPython) |
|---|---|---|---|
| **1** | Runtime staging başarılı / başarısız | Real Windows (Sentetik bundle) | Geçerli imaj staging'de kullanılır; bozuk/manipüle edilmiş imaj veya eksik dosya başlatma öncesi reddedilir. |
| **2** | Production hash `None` iken fail-closed | Unit / Integration (Üretim varsayılanı) | `run_isolated_python_validation`, `run_workspace_pytest_sandbox` ve `validate_pending_write` (`runtime_config=None`) altında `ValidationResult(ok=False, appcontainer_enforced=False)` ve `RuntimeIntegrityError` mesajı döner; host Python çağrılmaz. |
| **3** | Runtime lease ve ACL entegrasyonu | Real Windows (`LockFileEx` + NTFS DACL) | Çalıştırma sırasında aktif `runtime.lock(SHARED)` + per-run `S-1-15-2-*` RX ACL (`0x001200A9`) varlığı ve bitişte sırayla kalktığı doğrulanır. |
| **4** | AppContainer içinde Python başlatma | Real Windows (`test_win_real_*`, gerçek OS CPython gerektirir) | Pinli CPython 3.13.15 artifact'ları varsa gerçek `python.exe -I -B -X utf8` `S-1-16-4096` (Low IL, `CapabilityCount=0`) ile koşar; **artifact'lar yoksa bu test `SKIPPED` kalır ve raporda açıkça `SKIPPED` yazılır.** (Sentetik imajda Win32 komut/script doğrulaması ayrıca `run_in_appcontainer_job(..., runtime_dir=...)` üzerinde doğrulanabilir.) |
| **5** | Workspace dosyasını okuyabilme | Real Windows (`AppContainer` + `run_in_appcontainer_job`) | AppContainer süreci workspace'e okuma/yazma yapabilir (ve CPython mevcutsa `bootstrap` üzerinden workspace modülü/testini okur; yoksa `SKIPPED`). |
| **6** | Runtime dosyasını değiştirememe | Real Windows (`AppContainer` + NTFS `0x001200A9`) | AppContainer süreci `<runtime_dir>\python.exe`, `python313.zip` ve `<runtime_dir>\bootstrap\_sandbox_runner.py` üzerine yazmaya/silmeye çalıştığında OS `WinError 5` (`Access Denied`) verir. |
| **7** | Workspace dışına erişim reddi | Real Windows (`AppContainer`) + Unit (`..` traversal) | Workspace dışı `candidate_target` / `cwd` yolları başlangıçta reddedilir; AppContainer içinden `USERPROFILE` / sistem / konak dizinlerine erişim engellenir. |
| **8** | Job Object timeout / resource limit | Real Windows (`JobLimits`) | `timeout_sec`, `max_active_processes`, `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` sınırları aktifken aşan süreç ağaçları sonlandırılır, `timed_out=True` ve temiz çıkış sağlanır. |
| **9** | Process creation failure rollback | Real Windows + Unit/Mock hata enjeksiyonu | `CreateProcessW` / `AssignProcessToJobObject` / `ResumeThread` başarısızlığında runtime RX ACL, workspace RWX ACL, AppContainer profili ve runtime lease sızıntı olmadan tamamen geri alınır. |
| **10** | Child process ve parent process crash | Real Windows (`subprocess.Popen` + `proc.kill()`) | Child süreç `os._exit`/hata verdiğinde veya **ayrı OS parent süreç** `TerminateProcess` (`proc.kill()`) ile öldürüldüğünde Job Object child'ı kapatır, `LockFileEx` düşer, sonraki `prune_orphaned_runtime_aces` yetim SID ACE'sini temizler. |
| **11** | ACL revoke ve lease cleanup | Real Windows | Hata ve başarı yollarında `has_runtime_readonly_acl == False`, `_ACTIVE_RUNTIME_LEASES` boş, `LockFileEx` kilidi serbest ve workspace/profil temiz. |
| **12** | Host `.venv` fallback olmadığının kanıtı | Unit + Real Windows | Staging hatasında, non-Windows'ta veya bozuk `runtime_root` durumunda `run_in_job_object` / `subprocess` / `sys.executable` asla çağrılmaz; CPython mevcutsa `sys.prefix == str(runtime_dir)` ve `langsmith`/`anyio` gibi host `.venv` paketleri `ModuleNotFoundError` alır (`SKIPPED` when offline CPython absent). |

---

## 6. Bağımsız Güvenlik İncelemesi İçin Açık Karar Noktaları

1. **Test geçiş stratejisi onayı (Bölüm 4.2):** `code_validator` artık host `.venv` kullanmayacağı için mevcut Phase 7 / 8 / 9 / 10 / 17.1-1 testlerinde:
   - Offline CPython 3.13.15 artifact'ları sağlanmadığı sürece gerçek Python çalıştıran entegrasyon testlerinin **`SKIPPED`** olarak işaretlenmesi (`PRODUCTION_RUNTIME_SPEC` varsayılanında asla test-only `.venv` fallback'i açılmadan),
   - Multi-agent orkestratör testlerinin (Phase 9/10) ise `code_validator` sonuçlarını mock'layarak LLM/retry akışını doğrulamaya devam etmesi uygun mudur?
2. **`run_in_appcontainer_job` geriye dönük uyumluluk sınırı:** Mevcut `run_in_appcontainer_job(..., runtime_dir=None)` imzasının `test_phase17_1_appcontainer_process.py` ve `test_phase17_1_runtime_acl.py` testleri için korunup, tüm Python kod doğrulama çağrılarının yeni `run_staged_python_in_appcontainer` (ve zorunlu `runtime_dir`) üzerinden zorunlu kılınması mimari olarak yeterli midir?
3. **Yetim ACE proaktif temizliği (`prune_orphaned_runtime_aces`):** `StagedRuntimeConfig.prune_orphaned_aces_on_start` gibi bir bayrakla mı, yoksa her doğrulama öncesi best-effort (kilit meşgulse veya aktif lease varsa dokunmadan atlayıp yalnızca `acquire_runtime_lease` öncesi ayrı bir güvenli bakım adımında) mı çağrılmalıdır? *(Not: Kilit sırası ve eşzamanlı çalışma güvenliği açısından `prune_orphaned_runtime_aces` `LockFileEx(EXCLUSIVE | FAIL_IMMEDIATELY)` kullandığından eşzamanlı çalışan başka görevler varsa `AppContainerAclError` üretir; dolayısıyla çalışma anı `code_validator` akışını düşürmemek için ya explicit bakım API'si olarak sunulmalı ya da yalnız kilit boşken çalışan ayrı bakım adımı olarak çağrılmalıdır.)*

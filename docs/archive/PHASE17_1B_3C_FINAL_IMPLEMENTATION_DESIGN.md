# Phase 17.1B-3C — Final Implementation Design

**Tarih:** 2026-12-02  
**Depo:** `M:\LocalAI\agent_system`  
**Branch / Başlangıç HEAD:** `phase17.1-job-object` / `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`  
**Belge Rolü:** Phase 17.1B-3C için tek ve çelişkisiz teknik uygulama tasarımı (3'lü nihai mühendislik setinin 2. belgesi; `PHASE17_1B_3C_COMPREHENSIVE_SECURITY_REVIEW.md` ve `PHASE17_1B_3C_IMPLEMENTATION_CHECKLIST.md` ile birebir uyumludur).  
**Yeni Üretim Modülü Kararı:** Yeni bir `.py` modülü **oluşturulmayacaktır**. Mevcut sorumluluk sınırları (`runtime_staging.py`, `windows_appcontainer.py`, `windows_job.py`, `code_validator.py`, `engineering_runner.py`, `graph/nodes.py`, `graph/workflow.py`) net ve yeterlidir; ek soyutlama katmanı gereksiz karmaşıklık üretir.

---

## 1. Nihai 8-Aşamalı Yürütme Mimarisi

```text
[Caller: engineering_runner.py | graph/nodes.py | validate_pending_write | code_validator API]
   │
   ▼ AŞAMA 1 — Girdi ve Policy Doğrulaması (code_validator.py + windows_job.py)
   │  • Workspace/runtime/temp/script/override yolları, uzantı allowlist/denylist,
   │    _validate_windows_segment (ADS/reserved/control/..), NFC+casefold çakışma,
   │    Win32 GetFileAttributesW reparse/junction, timeout (bool/NaN/inf/min/max),
   │    JobLimits (kill_on_close=True + limit tavanları), env politikası.
   │  • Hata -> Süreç/ACL/kilit açılmadan fail-closed ret.
   │
   ▼ AŞAMA 2 — Runtime Seçimi, Bütünlük & Lease (windows_job.py -> runtime_staging.py)
   │  • PRODUCTION_RUNTIME_SPEC (veya DI spec) tüm SHA-256 + pinned_manifest_sha256
   │    kilit öncesi doğrulanır (None -> hemen fail-closed RuntimeIntegrityError).
   │  • expected_image_id -> candidate_dir:
   │    - Mevcutsa: acquire_runtime_lease (runtime.lock SHARED + verify_staged_runtime).
   │    - Yoksa veya yalnız RuntimeNotFoundError (prune yarışı) ise en fazla 1 kez
   │      stage_runtime (runtime.lock EXCLUSIVE) -> ardından acquire_runtime_lease (SHARED).
   │    - Mevcut dizinde hash/manifest/reparse hatası -> ASLA yeniden stage etme, fail-closed!
   │
   ▼ AŞAMA 3 — Workspace Hazırlığı (code_validator.py)
   │  • allowed_temp_root altında benzersiz temp sandbox_dir oluşturulur.
   │  • Onaylı .py dosyaları Win32 reparse kontrolü + tek-okuma (TOCTOU-safe) +
   │    gerçek bayt boyutu sınırı + validate_python_static ile doğrulanıp yazılır.
   │  • .m dosyaları yalnız validate_matlab_static ile doğrulanır, sandbox_dir'e YAZILMAZ.
   │  • Yasaklı config/hook/executable ve bilinmeyen uzantılar fail-closed reddedilir.
   │
   ▼ AŞAMA 4 — AppContainer Profili, Yol Ayrımı ve ACL (windows_job.py -> windows_appcontainer.py)
   │  • _acquire_profile_lease -> create_appcontainer_profile (CapabilityCount=0).
   │  • validate_temp_workspace_path + _validate_appcontainer_cwd.
   │  • HERHANGİ BİR ACL YAZILMADAN ÖNCE: validate_runtime_dir_path +
   │    _assert_workspace_runtime_separated (çakışma -> 0 ACL ile ret).
   │  • grant_workspace_acl (eff_ws RWX 0x001301FF).
   │  • AppContainerRuntimeAclSession.__enter__ (runtime_acl.lock EX -> _RUNTIME_STATE_LOCK
   │    -> kilit içi validate_runtime_dir_path -> lease>=1 -> runtime_dir RX 0x001200A9).
   │
   ▼ AŞAMA 5 — Environment (windows_appcontainer.build_appcontainer_env)
   │  • extra_env=None; extra_path_entries=[info.runtime_dir].
   │  • PYTHONPATH / PYTHONHOME / PYTHON* / PYTEST_* / PATH enjeksiyonu kapalı;
   │    PYTEST_DISABLE_PLUGIN_AUTOLOAD="1" yerleşik; bootstrap immutable RX dizinde.
   │
   ▼ AŞAMA 6 — Process Creation (windows_job._run_in_job_core)
   │  • lpApplicationName = str(info.python_exe) (AÇIK).
   │  • lpCommandLine = list2cmdline([str(info.python_exe), "-I", "-B", "-X", "utf8",
   │                                  str(bootstrap_script), *validated_args]).
   │  • CREATE_SUSPENDED | CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT |
   │    EXTENDED_STARTUPINFO_PRESENT; HANDLE_LIST=[h_in_read, h_out_write, h_err_write];
   │    SECURITY_CAPABILITIES(CapabilityCount=0); AssignProcessToJobObject -> ResumeThread.
   │
   ▼ AŞAMA 7 — Job Object & Execution (windows_job._run_in_job_core)
   │  • JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE (zorunlu) + ACTIVE_PROCESS + PROCESS/JOB MEMORY
   │    + CPU_RATE_HARD_CAP; breakaway bayrakları YOK.
   │  • WaitForSingleObject(h_process, timeout_ms) + daemon pipe drain thread'leri.
   │  • Timeout veya çıkışta _terminate_and_verify_job_exit -> exit_code & çıktı.
   │
   ▼ AŞAMA 8 — Deterministik Cleanup (Normal vs. Belirsiz Termination)
      • Normal / doğrulanmış termination:
        (1) Job tree termination -> (2) Exit doğrulaması -> (3) Handle/SD/SID kapatma ->
        (4) Runtime RX ACL revoke -> (5) Workspace RWX ACL revoke -> (6) Profile cleanup ->
        (7) Runtime lease release -> (8) Temp workspace silme -> (9) Sonuç & audit kaydı.
      • JobTerminationUncertainError (süreç ölümü doğrulanamadı):
        (3) Ebeveyn handle/SD/SID kapatılır; (4),(5),(6),(8) ERKEN SİLİNMEZ/REVOKE EDİLMEZ;
        (7) Runtime lease serbest kalır ama canlı süreç OS token'ında (TokenAppContainerSid)
        görüldüğü sürece prune_orphaned_runtime_aces SID'i korur; OS süreci kapattığında
        sonraki prune_orphaned_runtime_aces yetim RX ACE'yi temizler.
```

---

## 2. Dört `REV` Maddesinin Nihai Teknik Çözümleri

### 2.1 `REV-3C-01` — Process Termination, `WaitForSingleObject` ve Güvenli Erken Cleanup Engeli

- **Mevcut kod kusuru (`windows_job.py:808-826`):** `TerminateJobObject(h_job, 1)` (`811`) ve `WaitForSingleObject(h_process, 5000)` (`812`) dönüş değerleri denetlenmez; `GetExitCodeProcess` `STILL_ACTIVE (259)` kontrolü yoktur; hemen ardından ACL/profil temizliği başlar.
- **Nihai çözüm:**
  1. `windows_job.py` içine `STILL_ACTIVE = 259` sabiti ve `class JobTerminationUncertainError(JobObjectError):` eklenir.
  2. `_terminate_and_verify_job_exit(api, h_job, h_process, *, wait_ms: int = 5000) -> tuple[bool, int | None]` yardımcısı eklenir:
     - `ok_term = bool(api.TerminateJobObject(h_job, 1))`, hata kodu yakalanır.
     - `h_job` kapatılır (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` çekirdek sigortası tetiklenir).
     - `post_wait = int(api.WaitForSingleObject(h_process, wait_ms))`.
     - `exit_code = wt.DWORD(STILL_ACTIVE)`; `ok_exit = bool(api.GetExitCodeProcess(h_process, ctypes.byref(exit_code)))`.
     - **Süreç kesin öldü koşulu:** `ok_term is True` **VE** `post_wait == WAIT_OBJECT_0` **VE** `ok_exit is True` **VE** `int(exit_code.value) != STILL_ACTIVE`.
     - Aksi her durumda `JobTerminationUncertainError` fırlatılır (hata detayında `term_ok`, `term_err`, `post_wait`, `exit_code` bulunur).
  3. Normal çıkış yolunda (`wait_res == WAIT_OBJECT_0`, `804`): `GetExitCodeProcess` `STILL_ACTIVE (259)` dönerse veya `TerminateJobObject` / `h_job` kapanışı öncesi çocuk ağacının temiz kapanışı doğrulanamazsa aynı şekilde `JobTerminationUncertainError` üretilir.
  4. `windows_appcontainer.AppContainerRuntimeAclSession.__exit__` (`1524-1552`): Opsiyonel `defer_revoke_exceptions: tuple[type[BaseException], ...] = ()` parametresi (veya `session.defer_revoke(reason: str)` metodu) destekler. `run_in_appcontainer_job` içinde `_run_in_job_core` `JobTerminationUncertainError` fırlatırsa:
     - `rt_acl_session.defer_revoke("Process termination doğrulanamadı")` çağrılır; `revoke_runtime_readonly_acl` **çağrılmaz**.
     - `run_in_appcontainer_job` `finally:` bloğunda `termination_uncertain is True` ise `revoke_workspace_acl`, `shutil.rmtree(owned_workspace)` ve `delete_appcontainer_profile` **ertelenir**; yalnızca parent-local `LocalFree(p_pipe_sd)`, `LocalFree(p_ac_sid)` ve `_release_profile_lease` yapılır.
     - `_LOGGER.error(...)` ve `main_exc.add_note("Process termination belirsiz: runtime/workspace ACL ve profil erken temizlenmedi; süreç kapandıktan sonra prune_orphaned_runtime_aces ile kurtarılmalıdır.")` ile orijinal hata ve kurtarma notu korunur.
     - `code_validator` geçici `sandbox_dir` silmesini de `JobTerminationUncertainError` durumunda atlayıp `ValidationErrorCategory.FATAL_TERMINATION_UNCERTAIN` döndürür (`is_fatal_infrastructure_error == True`).
     - Kurtarma: Süreç yaşarken `enumerate_active_appcontainer_sids()` canlı SID'i korur; süreç OS tarafından sonlandırıldığında `prune_orphaned_runtime_aces` yetim RX ACE'yi güvenle temizler.

### 2.2 `REV-3C-02` — `candidate_overrides` ve Workspace Dosya Sözleşmesi (TOCTOU Dahil)

- **Sabitler (`code_validator.py`):**
  - `_FORBIDDEN_SANDBOX_BASENAMES = frozenset({"sitecustomize.py", "usercustomize.py", "pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini", "config.json", ".coveragerc", ".python-version"})`
  - `_FORBIDDEN_SANDBOX_SUFFIXES = frozenset({".pth", ".dll", ".pyd", ".exe", ".com", ".bat", ".cmd", ".ps1", ".vbs", ".so", ".msi", ".scr", ".pif", ".ini", ".toml", ".cfg", ".pyc", ".pyo"})`
  - `_ALLOWED_OVERRIDE_SUFFIXES = frozenset({".py", ".m"})`
  - `_ALLOWED_PYTHON_SANDBOX_SUFFIXES = frozenset({".py"})`
- **Doğrulama Akışı (`_validate_sandbox_rel_path`):**
  1. Ham yol parçalarının her biri `runtime_staging._validate_windows_segment` ile denetlenir (`..`, `.`, `:`, `<0x20`, `<>:"|?*`, sondaki boşluk/nokta, `CON`/`PRN`/`AUX`/`NUL`/`COM1-9`/`LPT1-9` ret).
  2. `norm_rel = unicodedata.normalize("NFC", rel.as_posix()).casefold()` ile hem taranan dosyalar hem override'lar arası Unicode/case çakışması tespit edilirse **fail-closed ret** (`SANDBOX_OVERRIDE_POLICY`).
  3. **Çoklu uzantı ve denylist kontrolü (case-insensitive):**
     - `low_name = unicodedata.normalize("NFC", rel.name).casefold()`
     - `if low_name in _FORBIDDEN_SANDBOX_BASENAMES:` -> **RET**.
     - `all_suffixes = [s.casefold() for s in rel.suffixes]` -> final uzantı veya herhangi bir ara uzantı `_FORBIDDEN_SANDBOX_SUFFIXES` içinde ise (ör. `evil.py.pth`, `bad.dll.py`, `hack.pyd.py`) -> **RET**.
  4. **Allowlist:**
     - **Workspace taraması:** Yalnız `.py` (denylist dışı) toplanır; `sitecustomize.py`/`usercustomize.py` diskte bulunursa fail-closed ret; `pytest.ini`/`pyproject.toml`/`setup.cfg`/`tox.ini`/`config.json` kopyalanmaz.
     - **`candidate_overrides` / `candidate_target`:** Final uzantı `.py` -> `validate_python_static` + Python sandbox'a yazılır; final uzantı `.m` -> **yalnız `validate_matlab_static` ile doğrulanır, Python `sandbox_dir` içine ASLA kopyalanmaz ve Python runtime ile çalıştırılmaz**; bunun dışındaki **tüm bilinmeyen uzantılar fail-closed reddedilir**.
     - **Pozitif uyumluluk:** `src/*.py`, `pkg/__init__.py`, relative import'lar (`from .mod import f`), `tests/test_*.py` ve meşru `tests/conftest.py` (AST temiz olduğu sürece) tam olarak kabul edilir.
  5. **Win32 Reparse/Junction & TOCTOU Kopyalama:**
     - Taramadan önce `ws_root` ve ata zincirinde `windows_appcontainer._assert_not_reparse_node` (`FILE_ATTRIBUTE_REPARSE_POINT = 0x0400`) çalıştırılır.
     - `os.walk(ws_root, followlinks=False)` içinde `_IGNORED_WORKSPACE_DIRS` dışındaki her alt dizin ve aday dosya için kopyalama/okuma **öncesinde** Win32 `_assert_not_reparse_node` çalıştırılır; junction/symlink görülürse **dosya okunmadan fail-closed ret** verilir.
     - **TOCTOU önlemi:** Dosya okuma öncesi tekrar `_assert_not_reparse_node(api, src_file)` çağrılır, ham baytlar tek seferde sınırlı okuma (`max_total_bytes - consumed + 1`) ile belleğe alınır, toplam boyut **gerçek okunan bayt üzerinden** (yalnız `stat().st_size` yerine) denetlenir, UTF-8 çözümlenip aynı bellek tamponu üzerinde `validate_python_static(data)` çalıştırılır ve aynı bellek tamponu `sandbox_dir / rel`'e yazılır.
  6. **`engineering_runner._run_tester` uyumu:** Çok-dosyalı planda `.md`/`.txt` gibi salt metin/dokümantasyon `WritePlan`'leri varsa bunlar `run_workspace_pytest_sandbox(..., candidate_overrides=...)` sözlüğüne gönderilmez (yalnız `.py` ve `.m` kod dosyaları gönderilir); böylece meşru README/doküman planları yanlışlıkla reddedilmez.

### 2.3 `REV-3C-03` — Runtime Lease, Prune Yarışı ve 8 Senaryo Analizi

- **Yeni tipli hata (`runtime_staging.py`):**
  - `class RuntimeNotFoundError(RuntimeIntegrityError):` (`runtime_staging.py:630-631`, `_validate_managed_path(..., must_exist=True)` içinde yalnızca `not abs_target.exists() and not abs_target.is_symlink()` iken fırlatılır).
- **Hızlı Yol + Güvenli Fallback (`windows_job.py` -> `_ensure_and_acquire_runtime_lease`):**
  1. `spec.pinned_manifest_sha256` ve tüm artifact `sha256` alanları kilit/disk erişimi öncesi `_validate_hex_sha256` ile doğrulanır (`PRODUCTION_RUNTIME_SPEC` `None` iken hemen `RuntimeIntegrityError` -> `FATAL_RUNTIME_INTEGRITY`).
  2. `expected_image_id = f"py313-{spec.python_version}-{pinned_sha[:12]}"`, `eff_root` ata reparse kontrolüyle çözülür, `candidate_dir = _validate_managed_path(eff_root / expected_image_id, eff_root, allow_root=False, must_exist=False)`.
  3. `candidate_dir` mevcutsa (ve symlink/reparse değilse) doğrudan `acquire_runtime_lease(candidate_dir, spec=spec, runtime_root=eff_root, lock_timeout_seconds=...)` (`runtime.lock` **SHARED** + kilit içinde `verify_staged_runtime`) denenir.
  4. Yalnız `not candidate_dir.exists()` iken VEYA Adım 3 `RuntimeNotFoundError` verdiyse (dizin kilitten milisaniyeler önce prune edilmiş), **en fazla 1 kez** `stage_runtime(spec=spec, artifacts_dir=artifacts_dir, runtime_root=eff_root, lock_timeout_seconds=...)` (`runtime.lock` **EXCLUSIVE**) çağrılır ve ardından `acquire_runtime_lease` (`SHARED`) tekrar alınır.
  5. `RuntimeNotFoundError` dışındaki her `RuntimeIntegrityError` (manifest/hash uyuşmazlığı, ekstra dosya, eksik iç dosya, reparse point) **asla fallback'e düşmez; doğrudan fail-closed yükseltilir**.

- **8 Yarış Senaryosunun Deterministik Davranışı:**

| # | Senaryo | Lock & Çalışma Davranışı | Sonuç |
|---|---|---|---|
| 1 | **Runtime yok** | `not candidate_dir.exists()` -> `stage_runtime(EX)` -> `acquire_runtime_lease(SH)` + `verify_staged_runtime`. | Güvenle stage edilip paylaşılan lease alınır. |
| 2 | **Runtime mevcut ve geçerli** | Doğrudan `acquire_runtime_lease(SH)` + `verify_staged_runtime`. `EXCLUSIVE` kilit hiç alınmaz. | Paralel host süreçler birbirini bloklamadan çalışır. |
| 3 | **Lease alınmadan hemen önce `prune_old_runtimes` siliyor** | `acquire_runtime_lease` -> `RuntimeNotFoundError` -> 1 kez `stage_runtime(EX)` -> `acquire_runtime_lease(SH)`. | Yarış güvenle toparlanır; sonsuz döngü yok. |
| 4 | **Lease alındıktan sonra `prune_old_runtimes` / `prune_orphaned_runtime_aces` deneniyor** | Prune `LockFileEx(EXCLUSIVE \| FAIL_IMMEDIATELY)` ister; aktif `SHARED` kilit nedeniyle OS `ERROR_LOCK_VIOLATION` verir. | Prune fail-closed reddedilir; aktif imaj ve ACE %100 korunur. |
| 5 | **Runtime manifest değiştirilmiş** | `verify_staged_runtime` `hmac.compare_digest` uyuşmazlığı -> `RuntimeIntegrityError` (`RuntimeNotFoundError` DEĞİL). | Fallback YAPILMAZ; fail-closed ret (`FATAL_RUNTIME_INTEGRITY`). |
| 6 | **Runtime dosyası hash uyuşmazlığı içeriyor** | `verify_staged_runtime` dosya SHA-256 uyuşmazlığı -> `RuntimeIntegrityError` (`RuntimeNotFoundError` DEĞİL). | Fallback YAPILMAZ; fail-closed ret (`FATAL_RUNTIME_INTEGRITY`). |
| 7 | **İki süreç aynı anda `stage_runtime` başlatıyor** | P1 `runtime.lock(EX)` alır, `.staging_*` -> `os.replace` yayınlar, kilidi bırakır; P2 kilidi alır, `final_dir.exists()` dalında `verify_staged_runtime` yapıp döner (`runtime_staging.py:1314-1318`). | İkisi de temiz döner; sonrasında ikisi de `SHARED` lease paylaşır. |
| 8 | **P1 `stage_runtime` yaparken P2 `prune` başlatıyor** | P1 `runtime.lock(EX)` tuttuğu için P2'nin `FAIL_IMMEDIATELY` isteği anında reddedilir (`ERROR_LOCK_VIOLATION`). | Yarış yok; aktif/yeni staged imaj korunur. |

- **Kilit Hiyerarşisi Kanıtı:** `runtime.lock` (`EX` sadece `stage_runtime`/`prune_*` içinde, serbest bırakıldıktan sonra `SH` sadece `acquire_runtime_lease` içinde) $\rightarrow$ `runtime_acl.lock` (`EX`, `_execute_runtime_acl_mutation` / `prune_orphaned_runtime_aces`) $\rightarrow$ `_RUNTIME_STATE_LOCK` (`RLock`) $\rightarrow$ `_PROFILE_LIFECYCLE_LOCK` (`Lock`). Hiçbir kilit tersine çevrilmez veya `SH -> EX` yükseltilmez.

### 2.4 `REV-3C-04` — Timeout Üst Sınırı ve Sayısal Girdi Sertleştirmesi

- **Katman Politikası ve Değer Karşılaştırması:**
  - Mevcut kodda varsayılanlar: `ISOLATED_PYTHON_JOB_LIMITS = 3.0s` (`windows_job.py:67`, `code_validator.py:209`, min `0.2s`), `WORKSPACE_PYTEST_JOB_LIMITS = 10.0s` (`windows_job.py:76`, `code_validator.py:345`, `engineering_runner.py:123`, min `0.5s`), `DEFAULT_LOCK_TIMEOUT_SECONDS = 30.0s` (`runtime_staging.py:112`).
  - **Nihai Sabitler:**
    - `MIN_STAGED_PYTHON_TIMEOUT_SEC = 0.2` (`windows_job.py`)
    - `MAX_STAGED_PYTHON_TIMEOUT_SEC = 60.0` (`windows_job.py` — tüm staged Python çağrıları için mutlak üst sınır)
    - `MAX_ISOLATED_PYTHON_TIMEOUT_SEC = 30.0` (`code_validator.py` — tek dosya izolasyonu için dar tavan, default `3.0s`, min `0.2s`)
    - `MAX_WORKSPACE_PYTEST_TIMEOUT_SEC = 60.0` (`code_validator.py` — çok dosyalı pytest için tavan, default `10.0s`, min `0.5s`)
  - **`60.0s` Gerekçesi ve Trade-off:** `10.0s` varsayılanı küçük/orta testler için yeterlidir; orta-büyük çok-dosyalı pytest takımları 15–45 sn sürebileceğinden `60.0s` üst tavanı makul çalışma payı verirken `3600s` gibi kötüye kullanım/kilit-tutma saldırılarını engeller. *Kilit etkileşimi notu:* Eşzamanlı çalışan tüm doğrulamalar `SHARED` lease paylaşır (blokaj yok); yalnızca *yeni* bir imajı `stage_runtime(EXCLUSIVE)` ile kuracak bakım çağrısı 60 sn'lik bir koşuya denk gelirse varsayılan `30s` lock timeout yerine `>= 65s` kullanmalı veya bakım penceresinde çalıştırılmalıdır.
- **Sayısal Doğrulama (`JobLimits.__post_init__`, `windows_job.py:52-62` + `code_validator.py`):**
  - `isinstance(val, bool)` -> **`ValueError`** (Python'da `bool` `int` alt sınıfı olduğundan `True`/`False` kesinlikle reddedilir).
  - `not isinstance(val, (int, float))` veya `not math.isfinite(float(val))` (`NaN`, `+inf`, `-inf`) -> **`ValueError`**.
  - `val <= 0` -> **`ValueError`**.
  - Staged Python sınırında `timeout_sec < min_val` veya `timeout_sec > max_val` -> **sessizce aşağı/yukarı kırpılmaz, fail-closed `JobObjectError` / `ValueError` ile reddedilir** (uygunsuz üst-katman değerleri gizlenmez).

---

## 3. Public / Internal API Sınırı ve Tekil Resource Ownership Matrisi

Her kaynağın **tek ve açık bir sahibi** vardır; hiçbir kaynak iki katman tarafından birden temizlenmeye çalışılmaz:

| Kaynak | Tek Sahip (Owner) | Oluşturma / Edinme | Normal Temizlik Sorumlusu | `JobTerminationUncertainError` Anında Davranış |
|---|---|---|---|---|
| **Runtime Lease (`runtime.lock SH` + `_ACTIVE_RUNTIME_LEASES`)** | `runtime_staging.acquire_runtime_lease` (`run_staged_python_in_appcontainer` dış bağlamı) | `_ensure_and_acquire_runtime_lease` | `acquire_runtime_lease.__exit__` (Adım 7) | Serbest kalır; canlı çocuk SID'ini `enumerate_active_appcontainer_sids()` korur. |
| **Runtime RX ACL (`0x001200A9`)** | `windows_appcontainer.AppContainerRuntimeAclSession` (`run_in_appcontainer_job` içi) | `AppContainerRuntimeAclSession.__enter__` (Adım 4) | `AppContainerRuntimeAclSession.__exit__` (Adım 4 cleanup) | **Ertelenir** (`defer_revoke`); çocuk kapanınca `prune_orphaned_runtime_aces` temizler. |
| **Workspace RWX ACL (`0x001301FF`)** | `windows_job.run_in_appcontainer_job` | `grant_workspace_acl` (ayrım sonrası) | `run_in_appcontainer_job` `finally:` (Adım 5 cleanup) | **Ertelenir**; not + `_LOGGER.error` yazılır. |
| **AppContainer Profile & Profile Lease** | `windows_job.run_in_appcontainer_job` | `_acquire_profile_lease` + `create_appcontainer_profile` | `run_in_appcontainer_job` `finally:` (`created_new=True` ise delete + `_release_profile_lease`, Adım 6) | Profil silme **ertelenir**; `_release_profile_lease` bırakılır, not + log yazılır. |
| **Temp Sandbox Workspace (`localai_ac_*`)** | Çağıran katman (`code_validator.py`; `workspace=None` ise `run_in_appcontainer_job`) | `mkdtemp(dir=eff_temp_root)` | `code_validator` `finally:` (Adım 8 cleanup, lease bittikten sonra) | `JobTerminationUncertainError` iken silme **ertelenir** (dosya kilidi/yarış önlenir). |
| **Job Object (`h_job`), Process (`h_process`), Thread (`h_thread`), Pipe & AttrList** | `windows_job._run_in_job_core` | `_run_in_job_core` `try:` | `_run_in_job_core` `finally:` (Adım 1–3 cleanup) | Ebeveyn handle'ları kapatılır; reader thread'ler bounded `join(timeout=2.0)` ile bırakılır. |
| **Binary SID (`p_ac_sid`) & Pipe SD (`p_pipe_sd`)** | `windows_job.run_in_appcontainer_job` | `ConvertStringSidToSidW` / `create_pipe_security_descriptor` | `run_in_appcontainer_job` `finally:` (`LocalFree`) | Güvenle `LocalFree` edilir (yalnız ebeveyn belleğidir). |

**Public vs. Internal API Ayrımı:**
- **Public Güvenli Üretim API'leri:** `windows_job.run_staged_python_in_appcontainer`, `windows_job.run_in_appcontainer_job`, `code_validator.StagedRuntimeConfig`, `code_validator.ValidationErrorCategory`, `code_validator.ValidationResult`, `code_validator.run_isolated_python_validation`, `code_validator.run_workspace_pytest_sandbox`, `code_validator.validate_pending_write`, `code_validator.validate_python_static`, `code_validator.validate_matlab_static`.
- **Public Düşük Seviye (Untrusted Python YASAK) API:** `windows_job.run_in_job_object` (yalnız Phase 17.1A altyapı testleri ve trusted komutlar için; docstring ile açıkça sınırlandırılır).
- **Internal API'ler (`_` önekli):** `_ensure_and_acquire_runtime_lease`, `_terminate_and_verify_job_exit`, `_validate_staged_python_limits`, `_validate_staged_script_invocation`, `_validate_sandbox_rel_path`, `_copy_validated_workspace_files`.

---

## 4. Environment ve Process Creation Politikası

- **Environment (`windows_appcontainer.build_appcontainer_env`, `1778-1855`):**
  - `run_staged_python_in_appcontainer` `extra_env=None` ve `extra_path_entries=[info.runtime_dir]` geçirir.
  - `SYSTEMROOT`, `WINDIR`, `SystemDrive`, `PATH` (`System32`, `Windows`, `PowerShell`, ardından `info.runtime_dir` — workspace ASLA eklenmez), `TEMP`/`TMP`/`LOCALAPPDATA`/`APPDATA`/`USERPROFILE` (`eff_ws`), `PYTHONUTF8="1"`, `PYTHONDONTWRITEBYTECODE="1"`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` yalnızca güvenilir kaynaktan kurulur.
  - Kullanıcı kontrollü `PYTHONPATH`, `PYTHONHOME`, `PYTHON*`, `PYTEST_*`, `PATH` enjeksiyonu tamamen kapalıdır.
- **Process Creation (`windows_job._run_in_job_core` + `run_staged_python_in_appcontainer`):**
  - `application_name = str(info.python_exe)` -> `api.CreateProcessW(app_name_arg, cmd_buf, ...)` (açık `lpApplicationName`, PATH araması veya boşluk bölünmesi imkânsız).
  - `cmd_buf = ctypes.create_unicode_buffer(subprocess.list2cmdline([str(info.python_exe), "-I", "-B", "-X", "utf8", str(bootstrap_path), *validated_args]))`.
  - **Argüman ayrımı (`AUD-3C-05`):** Bütün argümanlar gelişigüzel path sayılmaz; `run_staged_python_in_appcontainer` açık tipli parametre alır:
    - `bootstrap_mode: Literal["sandbox_runner", "pytest_bootstrap"]` (sabit harita: `"sandbox_runner" -> info.bootstrap_dir / "_sandbox_runner.py"`, `"pytest_bootstrap" -> info.bootstrap_dir / "_pytest_bootstrap.py"`).
    - `workspace_path_args: Sequence[str | Path]` (her öğe mutlaka `eff_ws` içinde ve reparse-free olarak doğrulanır: `sandbox_runner` için `[cand_path]`; `pytest_bootstrap` için `[eff_ws]` veya `[eff_ws, eff_ws / "src"]`).
    - `extra_args: Sequence[str] = ()` (yol olmayan normal argümanlar için ayrı kanal; NUL/kontrol karakteri reddedilir; varsayılan `()`).

---

## 5. Error Classification ve Retry Mimarisi

### 5.1 Neden Raw Boolean Yerine `ValidationErrorCategory(str, Enum)` + Tipli İstisnalar?
- **Raw `infrastructure_error: bool` dezavantajları:** Timeout, bellek/CPU/süreç limiti, `candidate_overrides` politika ihlali, kullanıcı iptali ve fatal termination belirsizliği tek bit içine sıkıştırılamaz; `observability` ve `engineering_runner` neden durduğunu veya neyi loglayacağını ayıramaz.
- **`ValidationErrorCategory(str, Enum)` + Tipli İstisna avantajları:** Exhaustive sınıflandırma, geriye dönük `is_fatal_infrastructure_error` ve `is_retryable` property'leri, JSON-serileştirilebilir (`str, Enum`), `metrics_store` / `StructuredLogger` için kesin `error_type` kaydı. *Küçük maliyet:* Yeni enum sabiti eklenmesi; ancak varsayılan `ValidationErrorCategory.NONE` ile eski `ValidationResult(...)` çağrıları %100 uyumlu kalır.

### 5.2 Tam Hata ve Retry Karar Tablosu (`engineering_runner.py` ve `graph/nodes.py`)

| Kategori (`ValidationErrorCategory`) | Kaynak / Tetikleyici | Fatal Altyapı mı? | Coder Retry? | Gerekçe |
|---|---|---|---|---|
| `NONE` | Başarılı doğrulama | Hayır | Hayır (geçti) | Normal başarı. |
| `USER_SYNTAX_ERROR` | `ast.parse` `SyntaxError` | Hayır | **Evet** (`max_attempts`) | Modelin düzeltebileceği sözdizimi hatası. |
| `USER_STATIC_POLICY` | Yasaklı AST modülü/çağrısı (`os`, `eval`, vb.) | Hayır | **Evet** (`max_attempts`) | Model yasaklı import/çağrıyı temizleyebilir. |
| `USER_IMPORT_ERROR` | Aday kodda `ModuleNotFoundError` / `ImportError` (test çıktısında) | Hayır | **Evet** (`max_attempts`) | Model eksik/yanlış import'u düzeltebilir. |
| `USER_TEST_FAILURE` | `unittest` / `pytest` başarısızlığı (`returncode != 0`) | Hayır | **Evet** (`max_attempts`) | Model mantık/test hatasını düzeltebilir. |
| `USER_TIMEOUT` | Normal timeout (`timed_out=True` VE termination **doğrulandı**) | Hayır | **Evet** (sınırlı `max_attempts`) | Sonsuz döngü/yavaş aday kodu model düzeltebilir; termination temiz olduğu için güvenli. |
| `USER_RESOURCE_LIMIT` | Bellek/CPU/süreç/çıktı limiti aşımı (termination **doğrulandı**) | Hayır | **Evet** (sınırlı `max_attempts`, açık geri bildirimle) | Aday kodun bellek patlaması/fork döngüsü modelce düzeltilebilir; Job Object sınırı sağlam çalışmıştır. |
| `USER_CANCELLED` | Kullanıcı onayı iptali / dış iptal sinyali | Hayır | **Hayır** | Kullanıcı isteğiyle durdurma; yeniden deneme yapılmaz. |
| `SANDBOX_OVERRIDE_POLICY` | `.pth`/DLL/`sitecustomize.py`/config/junction/ADS/traversal/bilinmeyen uzantı | **Güvenlik Politikası Reddi** | **Hayır** | Güvenlik sınırını zorlayan dosya/yol girişimi tekrar denenmez; fail-closed durdurulur. |
| `FATAL_RUNTIME_INTEGRITY` | `RuntimeIntegrityError` (`PRODUCTION_RUNTIME_SPEC=None`, hash/manifest/reparse) | **Evet** | **Hayır** | Host/runtime yapılandırması veya bütünlüğü bozuk; LLM bunu düzeltemez. |
| `FATAL_RUNTIME_LOCK` | `RuntimeStagingError` (lock timeout / `LockFileEx` hatası) | **Evet** | **Hayır** | Çapraz süreç kilit çekişmesi/sistemsel sorun; LLM retry durumu kötüleştirir. |
| `FATAL_APPCONTAINER_ACL` | `AppContainerError` / `AppContainerAclError` / profil/ayrım hatası | **Evet** | **Hayır** | OS izolasyon katmanı arızası; retry ACE/profil sızıntısı üretir. |
| `FATAL_JOB_PROCESS` | `JobObjectError` / `JobObjectUnavailableError` / `CreateProcessW` / assign / resume | **Evet** | **Hayır** | OS süreç/Job sınır hatası; kesin fail-closed. |
| `FATAL_TERMINATION_UNCERTAIN` | `JobTerminationUncertainError` (`REV-3C-01`) | **Evet** | **Hayır** | Süreç ölümü belirsiz; erken cleanup engellenir, retry kesin yasak. |
| `FATAL_CLEANUP_ERROR` | ACL revoke / profil cleanup başarısızlığı | **Evet** | **Hayır** | Artık ACL/profil riski; gizlenmeden üst katmana iletilir ve durdurulur. |
| `UNEXPECTED_PROCESS_EXIT` | `returncode != 0`, test/traceback çıktısı yok, OS crash kodu (`0xC0000135` DLL eksikliği vb.) | **Evet** *(0xC0000xxx NTSTATUS crash ise)* / Hayır *(normal exit)* | **NTSTATUS crash'te Hayır** | `0xC0000135` / `0xC0000005` gibi runtime/loader çökmeleri altyapı arızasıdır, retry edilmez. |

**Her İki Orkestratöre Zorunlu Bağlantı:**
1. `engineering_runner.py:556-558`: `if not last_test_res.is_retryable:` -> doğrudan `self._fail_report(...)` ile çık (`attempt=1`'de durur). Ayrıca `_prompt_and_apply:868-920` post-apply testinde `error_type = "SandboxInfraError"` ayrılır ve `sec_checks["appcontainer_enforced"]` güncellenir.
2. `graph/nodes.py:442-454`: `if not val_res.is_retryable:` -> `updated["status"] = "failed"`, `retry_feedback = None` dönerek Coder'ı yeniden çağırmaz (`BP-3C-01`).

---

## 6. Dosya Bazlı Teknik Tasarım ve Fonksiyon Spesifikasyonları

### 6.1 Dosya Değişiklik Özeti

| Dosya | Mevcut Sorumluluk | Yapılacak Değişiklik | Korunacak Davranış | Yeni Testler |
|---|---|---|---|---|
| `runtime_staging.py` | 3A staging, manifest, `LockFileEx`, lease, prune, rollback | `RuntimeNotFoundError(RuntimeIntegrityError)` eklenmesi (`630-631`) | Tüm 3A API, `PRODUCTION_RUNTIME_SPEC=None`, kilit sırası | `test_phase17_1_runtime_staging.py` + `test_phase17_1_runtime_integration.py` (`REV-3C-03`) |
| `windows_appcontainer.py` | 3B profil, workspace/runtime ACL, `prune_orphaned_runtime_aces`, env | `AppContainerRuntimeAclSession.defer_revoke(...)` eklenmesi (`1468, 1524-1552`) | Tüm 3B API, `require_active_lease=True`, `0x001200A9`, kilit sırası | `test_phase17_1_runtime_acl.py` + `test_phase17_1_runtime_integration.py` (`REV-3C-01`) |
| `windows_job.py` | Job Object, `HANDLE_LIST`, `run_in_appcontainer_job` | `_LOGGER`, `JobTerminationUncertainError`, `JobLimits` `NaN`/`inf`/`bool` reddi, `_run_in_job_core(application_name=...)`, `_terminate_and_verify_job_exit`, `run_in_appcontainer_job(runtime_dir=..., pre-ACL separation, cleanup add_note, deferred cleanup)`, yeni `run_staged_python_in_appcontainer(...)`, `run_in_job_object` sınır docstring'i | `run_in_job_object` tam uyumlu; `run_in_appcontainer_job` `runtime_dir=None` uyumlu | `test_phase17_1_runtime_integration.py` (Stage 1, 2, 4) |
| `code_validator.py` | Statik AST/MATLAB + eski host Python/pytest sandbox | `StagedRuntimeConfig`, `ValidationErrorCategory`, `ValidationResult(+appcontainer_enforced, +error_category, properties)`, `sys.executable`/`subprocess`/`run_in_job_object`/`_SANDBOX_RUNNER_TEMPLATE`/config kopyalama kaldırılması, `REV-3C-02` allowlist/denylist/reparse/TOCTOU, `run_staged_python_in_appcontainer` entegrasyonu | `validate_python_static`, `validate_matlab_static`, public imzalar (`runtime_config=None` default) | `test_phase17_1_runtime_integration.py` (Stage 3, 5) |
| `engineering_runner.py` | Phase 10 çok-dosyalı yazılım görev akışı | `runtime_config` opsiyonel DI, `sec_checks["appcontainer_enforced"]` dinamik güncelleme (`430, 620, 690, 868`), `!is_retryable` erken `_fail_report`, `.py`/`.m` override filtreleme | ApprovalGate, TOCTOU, retryable test failure döngüsü, SQLite checkpoint/resume | `test_phase17_1_runtime_integration.py` + Phase 10 uyum |
| `graph/nodes.py` & `graph/workflow.py` | LangGraph çoklu ajan akışı & `validate_pending_write` | `GraphDeps.runtime_config`, `AgentWorkflow(runtime_config=...)` aktarımı, `_evaluate_subtask:442-454` `!val_res.is_retryable` erken `failed` kesimi (`BP-3C-01`) | Research/Math/Assistant akışları, retryable Coder hataları | `test_phase17_1_runtime_integration.py` + Phase 6–9 uyum |
| `tests/test_phase17_1_runtime_integration.py` + mevcut Phase 6–10 & 17.1 testleri | Test paketi | Yeni 5-kategorili 3C güvenlik & entegrasyon paketi; mevcut Phase 6–10/17.1 testlerinin host `.venv` fallback olmadan uyarlanması | Mevcut tüm 3A (`33+1s`) ve 3B (`14`) testleri yeşil | Ayrıntılı matris: `CHECKLIST §2` |

### 6.2 Kritik Fonksiyon Spesifikasyonları

1. **`windows_job._terminate_and_verify_job_exit(api, h_job, h_process, *, wait_ms: int = 5000) -> int`** *(Internal)*
   - **Girdi:** Win32 API adaptörü, açık `h_job` ve `h_process`, bekleme süresi (`5000 ms`).
   - **Çıktı:** Doğrulanmış process exit code (`!= 259`).
   - **Hata:** `JobTerminationUncertainError` (`TerminateJobObject == 0` veya `WaitForSingleObject != WAIT_OBJECT_0` veya `GetExitCodeProcess == 0` veya `exit_code == 259`).
   - **Ownership / Cleanup:** `h_job`'ı kapatır; `h_process` kapatması çağıran `_run_in_job_core` `finally:` bloğuna aittir.

2. **`windows_job.run_in_appcontainer_job(..., runtime_dir=None, allowed_runtime_root=None, runtime_acl_lock_timeout_seconds=30.0, application_name=None) -> JobRunResult`** *(Public, geriye dönük uyumlu)*
   - **Girdi:** Mevcut parametreler + opsiyonel `runtime_dir` / `allowed_runtime_root` / `application_name`.
   - **Çıktı:** `JobRunResult(appcontainer_enforced=True, ...)`.
   - **Hata:** `JobObjectUnavailableError`, `JobTerminationUncertainError`, `JobObjectError`, `AppContainerError`.
   - **Ownership / Cleanup:** Profil, workspace RWX ACL, owned workspace, pipe SD/SID ve (verildiyse) `AppContainerRuntimeAclSession` yöneticisi; `runtime_dir` verildiğinde `grant_workspace_acl` öncesinde ayrım doğrular; `main_exc` varken `cleanup_errors` için `_LOGGER.error` + `main_exc.add_note(...)`; `JobTerminationUncertainError` durumunda erken ACL/profil/workspace temizliğini erteler.

3. **`windows_job.run_staged_python_in_appcontainer(bootstrap_mode, workspace_path_args, *, spec=PRODUCTION_RUNTIME_SPEC, artifacts_dir=None, runtime_root=None, workspace, allowed_temp_root=None, cwd=None, extra_args=(), profile_name=None, limits=None, max_timeout_sec=MAX_STAGED_PYTHON_TIMEOUT_SEC, lock_timeout_seconds=30.0, lp_desktop=r"Winsta0\Default", delete_profile_on_exit=True) -> JobRunResult`** *(Public 3C Giriş Noktası)*
   - **Girdi:** `Literal["sandbox_runner", "pytest_bootstrap"]`, doğrulanacak `workspace_path_args`, pinli `spec` (varsayılan `PRODUCTION_RUNTIME_SPEC`), `workspace`, `limits` (`kill_on_close=True` zorunlu, `timeout_sec <= max_timeout_sec`).
   - **Çıktı:** `JobRunResult`.
   - **Hata:** `RuntimeIntegrityError`, `RuntimeStagingError`, `RuntimeUnavailableError`, `AppContainerError`, `JobTerminationUncertainError`, `JobObjectError`, `ValueError`.
   - **Ownership / Cleanup:** En dışta `_ensure_and_acquire_runtime_lease` ile runtime lease sahibidir; içeride `run_in_appcontainer_job(..., runtime_dir=info.runtime_dir, application_name=info.python_exe, extra_path_entries=[info.runtime_dir], env=None)` çağırır.

4. **`code_validator.run_isolated_python_validation(code, filename="candidate.py", timeout_sec=3.0, job_limits=None, runtime_config=None) -> ValidationResult`** *(Public)*
   - **Girdi:** Python kaynak metni, doğrulanmış `.py` dosya adı (yasaklı ad/ADS/reserved reddi), `0.2 <= timeout_sec <= 30.0`, tavan-kontrollü `job_limits`, opsiyonel `StagedRuntimeConfig` (varsayılan `PRODUCTION_RUNTIME_SPEC`).
   - **Çıktı:** `ValidationResult(ok, language="python", errors, warnings, executed_tests, test_output, timed_out, appcontainer_enforced, error_category)`.
   - **Ownership / Cleanup:** `allowed_temp_root` altında oluşturduğu geçici `tmp_dir`'in sahibidir; `JobTerminationUncertainError` hariç `finally:` ile siler.

5. **`code_validator.run_workspace_pytest_sandbox(workspace_dir, candidate_target=None, candidate_content=None, timeout_sec=10.0, max_files=200, max_total_bytes=5_000_000, candidate_overrides=None, job_limits=None, runtime_config=None) -> ValidationResult`** *(Public)*
   - **Girdi:** Workspace kökü (Win32 reparse kontrollü), `REV-3C-02` allowlist/denylist/TOCTOU doğrulamalı `.py`/`.m` override'ları, `0.5 <= timeout_sec <= 60.0`, tavan-kontrollü `job_limits`, opsiyonel `StagedRuntimeConfig`.
   - **Çıktı:** `ValidationResult`. `returncode == 5` durumunda aynı `runtime_config` ile `run_isolated_python_validation` çağırır (sıfır host fallback).
   - **Ownership / Cleanup:** `allowed_temp_root` altında oluşturduğu `sandbox_dir`'in sahibidir; `JobTerminationUncertainError` hariç `finally:` ile siler.

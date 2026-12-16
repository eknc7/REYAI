# PHASE 17.1B-3C — INDEPENDENT POST-IMPLEMENTATION SECURITY AUDIT
## Red-Team Code & Execution Path Review

**Tarih:** 2026-12-02  
**Depo:** `M:\LocalAI\agent_system`  
**Branch:** `phase17.1-job-object`  
**HEAD (Başlangıç & Bitiş):** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`  
**Denetim Modu:** `READ-ONLY` — Hiçbir üretim dosyası, test dosyası, önceki rapor veya Git durumu değiştirilmedi.  
**Dosya Adı Notu:** Depoda önceki plan denetimine ait `PHASE17_1B_3C_INDEPENDENT_SECURITY_AUDIT.md` (201 satır) zaten bulunduğu ve "önceki raporları değiştirme" kuralı gereği kullanıcı onayıyla bu post-implementation raporu yeni dosya olarak `PHASE17_1B_3C_POST_IMPLEMENTATION_SECURITY_AUDIT.md` adıyla oluşturulmuştur.

---

## 1. Executive Summary

Phase 17.1B-3C implementasyonu, düşük-seviye çekirdek izolasyon katmanlarında (`windows_job.py`, `windows_appcontainer.py`, `runtime_staging.py` ve `code_validator.py` içindeki staged AppContainer/Job Object/ACL/lease zincirinde) güçlü ve fail-closed bir temel kurmuştur; üretim kodunda konak Python (`sys.executable` / `.venv` / `subprocess.run`) fallback'i gerçekten kaldırılmış, `PRODUCTION_RUNTIME_SPEC` hash'leri `None` (fail-closed) bırakılmış ve kilit sırası (`runtime.lock -> runtime_acl.lock -> _RUNTIME_STATE_LOCK -> _PROFILE_LIFECYCLE_LOCK`) korunmuştur.

Buna karşın bağımsız red-team kaynak kod ve yürütme yolu incelemesi **1 `HIGH`, 3 `MEDIUM`, 3 `LOW` ve 1 `INFO`** düzeyinde **8 somut ve tekrarlanabilir bulgu** ortaya çıkarmıştır:

- **`POST-3C-01` (`HIGH` — NO-GO Bloker):** `collaboration_mode=False` tek-ajan `coder_node` yolu (`graph/workflow.py:46-51`, `graph/nodes.py:1088-1364`), `validate_pending_write`, statik AST politikası, denylist ve Staged AppContainer sandbox katmanlarını **tamamen atlayarak** doğrudan `human_approval` -> `apply_write` üzerinden diske yazabilmektedir. Bu açık `import subprocess` ve `sitecustomize.py` yazımıyla canlı olarak doğrulanmıştır; hatta mevcut `test_phase9_engineering_agent.py::test_multi_session_task_plan_persists_across_restart_without_duplicate_steps` ve `test_phase4_langgraph.py` testleri bu atlama nedeniyle `PRODUCTION_RUNTIME_SPEC=None` fail-closed durumunda bile stub olmadan geçmektedir.
- **`POST-3C-02` (`MEDIUM`):** `JobTerminationUncertainError` fırlatıldığında runtime/workspace ACL revoke ve profil/dizin silme ertelense de `profile_lease` (`windows_job.py:1295`) ve `SHARED` runtime lease (`windows_job.py:1417, 1427-1433, 1516-1521`) derhal serbest bırakılmaktadır.
- **`POST-3C-03` (`MEDIUM`):** `code_validator.validate_pending_write` (`code_validator.py:1092-1126`) ve `EngineeringTaskRunner._run_tester` (`engineering_runner.py:292-313`, `has_tests=False` dalı), `.py`/`.m` dışındaki `REV-3C-02` yasaklı dosyalarını (`.pth`, `.ps1`, `.bat`, `.dll`, `pyproject.toml`, `pytest.ini`) reddetmeden `ok=True` döndürmektedir.
- **`POST-3C-04` (`MEDIUM`):** `engineering_runner.py:21` -> `graph.nodes` -> `graph/__init__.py:4` -> `graph/workflow.py:18` -> `engineering_runner` zincirinde `import engineering_runner` doğrudan çağrıldığında gerçek `ImportError` (circular import) çöküşü oluşmaktadır.

**Bağımsız Denetim Kararı:** **`NO-GO`** (`1 HIGH`, `3 MEDIUM` açık; `POST-3C-01` tek başına zorunlu kabul kriterini ihlal etmektedir).  
**Production Gate Kararı (Ayrı Kapı):** **`NOT READY` (0/15)** — CPython 3.13.15 artifact'ları pinlenmeden ve canlı AppContainer Python/pytest yürütmesi kanıtlanmadan sistem üretimde kullanılamaz.

---

## 2. Scope and Methodology

- **Referans Belgeler:** `PHASE17_1B_3C_COMPREHENSIVE_SECURITY_REVIEW.md`, `PHASE17_1B_3C_FINAL_IMPLEMENTATION_DESIGN.md`, `PHASE17_1B_3C_IMPLEMENTATION_CHECKLIST.md`, `PHASE17_1B_3C_IMPLEMENTATION_REPORT.md` (implementasyon raporundaki hiçbir iddia doğru varsayılmadı).
- **Tam Satır İncelemesi Yapılan Üretim Dosyaları:** `windows_job.py` (1562 satır), `windows_appcontainer.py` (1890 satır), `runtime_staging.py` (1513 satır), `code_validator.py` (1126 satır), `engineering_runner.py` (1032 satır), `graph/nodes.py` (1623 satır), `graph/workflow.py` (610 satır) ve `main.py` yazma giriş noktaları.
- **Test İncelemesi ve Koşuları:** Tüm `tests/test_phase17_1_*.py` ve `tests/test_phase4_langgraph.py`, `tests/test_phase6..10*.py` dosyalarının diff'leri, monkeypatch sınırları ve kanıt kategorileri denetlendi; yalnızca salt-okunur testler ve geçici `%TEMP%` dizini içinde izole doğrulama betikleri çalıştırıldı.

---

## 3. Initial Git State

Denetim başlangıcında alınan ham Git çıktıları:

- `git branch --show-current`: `phase17.1-job-object`
- `git rev-parse HEAD`: `7a0f10b4e09c77a277c489ec2e99f5074fcc8194` (Beklenen HEAD ile birebir eşleşti)
- `git diff --check`: Exit code `0` (`diff_check_exit=0`, yalnız CRLF/LF uyarıları)
- `git status --short`: **`13 M`** (`code_validator.py`, `engineering_runner.py`, `graph/nodes.py`, `graph/workflow.py`, `windows_appcontainer.py`, `windows_job.py` ve 7 test dosyası) + **`25 ??`** (`runtime_staging.py`, 3 `test_phase17_1_runtime_*.py`, 21 `PHASE17_1B_*.md` belgesi).

---

## 4. Findings Summary

| ID | Severity | Kısa Başlık | Etkilenen Dosya & Satır | Öncelik |
|---|---|---|---|---|
| `POST-3C-01` | **HIGH** | Tek-ajan `coder_node` (`collaboration_mode=False`) yolunda tüm kod/sandbox doğrulamasının atlanması | `graph/workflow.py:46-51, 150-158, 232-300, 495-567`; `graph/nodes.py:279-288, 554-647, 1088-1364` | **P0 (Bloker)** |
| `POST-3C-02` | **MEDIUM** | `JobTerminationUncertainError` durumunda `SHARED` runtime lease ve `profile_lease` erken bırakılması | `windows_job.py:1224-1229, 1295, 1414-1433, 1516-1521` | **P1** |
| `POST-3C-03` | **MEDIUM** | `validate_pending_write` ve `EngineeringTaskRunner._run_tester` (`has_tests=False`) içinde `REV-3C-02` denylist (`.pth`/`.ps1`/`.bat`/`pyproject.toml`/`pytest.ini`) atlanması | `code_validator.py:1092-1126`; `engineering_runner.py:264-314` | **P1** |
| `POST-3C-04` | **MEDIUM** | Doğrudan `import engineering_runner` çağrısında tekrarlanabilir circular import (`ImportError`) çöküşü | `engineering_runner.py:21`; `graph/__init__.py:4`; `graph/workflow.py:18` | **P1** |
| `POST-3C-05` | **LOW** | `run_workspace_pytest_sandbox` `returncode == 5` fallback'inin `job_limits` tavanını kırpmaması nedeniyle sahte `FATAL_JOB_PROCESS` | `code_validator.py:1047-1060` | **P2** |
| `POST-3C-06` | **LOW** | `_run_in_job_core` normal çıkış ve `_terminate_and_verify_job_exit` içinde Job `ActiveProcesses == 0` torun-süreç kontrolünün ve `AssignProcessToJobObject` sonrası `TerminateProcess` dönüş kontrolünün olmaması | `windows_job.py:668-695, 878-889, 934-956` | **P2** |
| `POST-3C-07` | **LOW** | `sec_checks["job_object_enforced"]` sabit `True`, `code_validator` `finally: shutil.rmtree` yakalanmayan `OSError`, `coder_node` hata yollarında önceki `pending_write` temizliği eksikliği | `engineering_runner.py:447, 746`; `code_validator.py:676-678, 1087-1089`; `graph/nodes.py:1265-1336` | **P2** |
| `POST-3C-08` | **INFO** | `validate_python_static` AST denylistinde `sys`/`_winapi`/`nt`/`_io` yokluğu ve doğrudan `run_in_appcontainer_job(..., runtime_dir=..., kill_on_close=False)` alt-katman sınırı | `code_validator.py:96-122`; `windows_job.py:1091-1122` | **Bilgi** |

---

## 5. Tek Ajan `coder_node` Ayrıntılı İncelemesi (Audit A)

Gerçek LangGraph düğüm geçişleri ve state mutasyonları `graph/workflow.py` ve `graph/nodes.py` üzerinden izlenmiştir:

1. **Tetikleme ve `collaboration_mode=False` seçimi:** `orchestrator_node` (`graph/nodes.py:554-647`), `_plan_subtasks` (`graph/nodes.py:279-288`) çağırır. Yalnız tek uzman (`needs_coding=True`, `active_count < 2`) gerektiren her istekte (ör. `agent foo.py Python dosyasını oluştur`, tek adımlı `resume_multi_session_task` coder adımı `graph/workflow.py:495-567`, veya LLM planner'ın 2'den az uzman döndürdüğü durum `graph/nodes.py:176-178`) `_plan_subtasks` `[]` döner; `collaboration_mode` `False` kalır ve `_classify_deterministic` (`graph/nodes.py:533-536`) `"coding"` döndürür.
2. **Graph edge akışı:**
   - `START -> orchestrator` (`graph/workflow.py:126`)
   - `_route_after_orchestrator` (`graph/workflow.py:32-37`): `collaboration_mode` `False` -> `"coding"` -> **`coder`** düğümü (`graph/workflow.py:131`).
   - `coder_node` (`graph/nodes.py:1088-1364`): LLM çıktısını ayrıştırır, `deps.file_ops.prepare_write` / `prepare_replace` çağırır (`1277/1283`) ve `{"pending_write": payload, "error": None, ...}` döner (`1356-1364`). **Hiçbir yerde `validate_pending_write` veya `validate_python_static` çağrılmaz.**
   - `_route_after_coder` (`graph/workflow.py:46-51`):
     ```python
     if state.get("collaboration_mode"):
         return "orchestrator"
     if state.get("pending_write") and not state.get("error"):
         return "human_approval"
     ```
     `collaboration_mode=False` olduğu için `orchestrator` ve `_evaluate_subtask` **tamamen atlanır**; graf doğrudan **`human_approval`** düğümüne (`graph/nodes.py:1366-1378`) atlar.
3. **`human_approval` ve `apply_write` öncesi doğrulama yokluğu:** `AgentWorkflow._reverify_and_prompt_approval` (`graph/workflow.py:232-300`) yalnızca `file_ops.prepare_write` ile `base_sha256`/`existed`/`diff_text` TOCTOU karşılaştırması yapar; `validate_pending_write` çağırmaz. Kullanıcı `"evet"` dediğinde `ApprovalGate.grant_for_plan` (`297`) -> `apply_write_node` (`graph/nodes.py:1380-1491`) -> `deps.file_ops.apply_plan(plan)` (`1438`) ile **hiç doğrulanmamış içerik doğrudan diske yazılır**.
4. **Çoklu-ajan (`collaboration_mode=True`) karşılaştırması:** Çoklu-ajan modunda `_route_after_coder` `"orchestrator"` düğümüne döner; `orchestrator_node` (`graph/nodes.py:653-818`) `_evaluate_subtask` (`372-484`) üzerinden `validate_pending_write` çağırır (`437`), `is_retryable=False` ise `status="failed"` ve `clear_pending=True` döner (`446-449`), `should_clear_pending` tüm çıkış dallarında (`retry`, `budget`, `dispatch`, `human_approval` kapısı ve `assistant`) `pending_write=None` uygulayarak diske yazımı gerçekten engeller.
5. **Canlı Red-Team Doğrulaması (`%TEMP%` içinde, kaynak değiştirilmeden):**
   - `PRODUCTION_RUNTIME_SPEC` tamamen fail-closed (`None` hash) iken tek-ajan `wf.run_task("<ws>\\pwn.py Python dosyasını oluştur")` ile `import subprocess; subprocess.run(["whoami"])` ve `sitecustomize.py` dosyaları kullanıcı onayıyla **başarıyla diske yazıldı**:
     - `POST-3C-01_SINGLE_AGENT: collab= False write_status= başarılı file_exists= True contains_subprocess= True`
     - `POST-3C-01_SITECUSTOMIZE: collab= False write_status= başarılı file_exists= True`
6. **Karar (Audit A):** **BAŞARISIZ — `POST-3C-01` (`HIGH`, `NO-GO`).** Tek-ajan yolunda kullanıcı onayı zorunlu otomatik güvenlik doğrulamasının yerine geçmiştir; doğrulanmamış ve yasaklı `pending_write` diske yazılabilmektedir. *(Not: Ayrıca `resume_pending` (`graph/workflow.py:380-401`) checkpoint'ten yüklerken `validate_pending_write` çalıştırmaz; çoklu-ajan `coder_node` hata yolları `1265-1336` ise çoklu-coder planlarda önceki `pending_write`'ı açıkça `None` yapmaz.)*

---

## 6. Job Object ve Process Lifecycle (Audit B)

`windows_job.py` (satır `46-175`, `554-1034`, `1091-1562`) incelendi:

- **Staged `kill_on_close=True` ve Limit Tavanları:** `_validate_staged_python_limits` (`115-158`) `run_staged_python_in_appcontainer` (`1469`) içinde `kill_on_close=True`, `cpu_rate_percent is not None`, `timeout_sec ∈ [0.2, 30.0/60.0]` ve `max_memory_mb`/`max_active_processes`/`max_output_bytes`/`cpu_rate_percent` tavanlarını fail-closed zorlar. `JobLimits.__post_init__` (`78-89`) `bool`, `NaN`, `±inf`, `<=0` değerlerini reddeder. `_configure_job_object` (`554-592`) `JOB_OBJECT_LIMIT_ACTIVE_PROCESS | PROCESS_MEMORY | JOB_MEMORY | KILL_ON_JOB_CLOSE` ve `JOB_OBJECT_CPU_RATE_CONTROL_ENABLE | HARD_CAP` uygular; breakaway bayrakları eklenmez.
- **`CREATE_SUSPENDED` ve `lpApplicationName`:** `_run_in_job_core` (`836-889`) `CREATE_SUSPENDED | CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT` ile `CreateProcessW(app_name_str, cmd_buf, ...)` çağırır (`run_staged_python_in_appcontainer` `application_name=rt_info.python_exe` geçirir, `1559`), `AssignProcessToJobObject` başarılı olmadan `ResumeThread` çağırmaz (`878-906`).
- **Timeout ve Belirsiz Termination:** `WAIT_TIMEOUT`, `WAIT_FAILED`, `WAIT_OBJECT_0`+`STILL_ACTIVE` ve beklenmeyen wait kodlarında `_terminate_and_verify_job_exit` (`668-695`) `TerminateJobObject` + `CloseHandle(h_job)` + `WaitForSingleObject(h_process, 5000)` + `GetExitCodeProcess` çalıştırır; herhangi bir tutarsızlıkta `JobTerminationUncertainError` fırlatır. `run_in_appcontainer_job` (`1224-1229, 1261-1269`) bu istisnada `rt_acl_session.defer_revoke(...)` çağırır ve workspace ACL revoke, owned workspace silme ve profil silmeyi erteler; `code_validator.py` (`625-626, 1023-1024`) temp dizin silmeyi erteler.
- **Tespit Edilen Eksikler:**
  - **`POST-3C-02` (`MEDIUM`):** `JobTerminationUncertainError` fırlatıldığında `profile_lease` (`1295`) ve `SHARED` runtime lease (`1417, 1427-1433, 1516-1521`) derhal serbest bırakılır.
  - **`POST-3C-06` (`LOW`):** Normal çıkışta (`950-952`) ve `_terminate_and_verify_job_exit` içinde yalnız birincil `h_process` doğrulanır; Job Object `QueryInformationJobObject(ActiveProcesses == 0)` ile tüm torun süreçlerin kapandığı teyit edilmez. Ayrıca `AssignProcessToJobObject` hata dalında (`880`) `TerminateProcess` dönüş değeri kontrol edilmez.
  - **`POST-3C-08` (`INFO`):** Genel `run_in_job_object` (`1003-1033`) ve düşük-seviye `run_in_appcontainer_job` (`1122`) üretimdeki `code_validator` tarafından doğrudan çağrılmaz; ancak doğrudan `run_in_appcontainer_job(..., runtime_dir=..., limits=JobLimits(kill_on_close=False))` çağrısı reddedilmemektedir.

---

## 7. AppContainer ve ACL (Audit C)

`windows_appcontainer.py` (satır `90-126`, `548-1666`, `1711-1890`) ve `windows_job.py:1137-1305` birlikte incelendi:

- **Ön-ACL Ayrım:** `run_in_appcontainer_job` (`1166-1183`), `validate_runtime_dir_path` ve `assert_workspace_runtime_separated` (`windows_appcontainer.py:1446-1484`) çağrılarını `grant_workspace_acl` **öncesinde** yürütür. Çakışmada hiçbir ACL yazılmaz (gerçek Windows testiyle kanıtlı).
- **Dar Maskeler ve Capability=0:** `APPCONTAINER_RUNTIME_RX_MASK = 0x001200A9` (sadece Read/Execute/ReadAttributes/ReadEA/ReadControl/Synchronize; yazma/silme/WRITE_DAC/WRITE_OWNER yok; `strict_readonly=True` ile mevcut fazla hak varsa fail-closed ret, `940-951`). `APPCONTAINER_WORKSPACE_RWX_MASK = 0x001301FF` (`WRITE_DAC` ve `WRITE_OWNER` hariç). `SECURITY_CAPABILITIES` (`windows_job.py:804-810`) `CapabilityCount=0`, `Capabilities=None` zorlar; pipe SDDL'i (`windows_appcontainer.py:1716`) `D:P(A;;GA;;;{user_sid})(A;;GA;;;{ac_sid})S:(ML;;NW;;;S-1-16-0)` ile sınırlıdır.
- **Kilit Sırası, Lease ve Fail-Closed Süreç Taraması:**
  - `grant_runtime_readonly_acl` / `revoke_runtime_readonly_acl` (`1193-1278`): `runtime_acl.lock (EXCLUSIVE)` -> `_RUNTIME_STATE_LOCK` altında `require_active_lease=True` (`_ACTIVE_RUNTIME_LEASES[valid_dir.name] > 0`) zorlar; `run_in_appcontainer_job` (`1208`) bunu açıkça `True` geçirir.
  - `prune_orphaned_runtime_aces` (`1383-1443`): Tam kilit sırasıyla `runtime.lock (EXCLUSIVE, fail_immediately)` -> `runtime_acl.lock (EXCLUSIVE, fail_immediately)` -> `_RUNTIME_STATE_LOCK` -> `_PROFILE_LIFECYCLE_LOCK` alır; aktif lease varken reddeder; `enumerate_active_appcontainer_sids` (`1281-1380`) `CreateToolhelp32Snapshot`/`Process32FirstW`/`OpenProcess`/`OpenProcessToken`/`GetTokenInformation` hatalarında (beklenen `ACCESS_DENIED`/`INVALID_PARAMETER` hariç) fail-closed durur.
- **Cleanup Görünürlüğü ve `defer_revoke`:** `AppContainerRuntimeAclSession.__exit__` (`1545-1588`) ve `run_in_appcontainer_job` `finally` (`1248-1305`) cleanup hatalarını ana istisna varken `_LOGGER.error` + `add_note` ile korur, ana istisna yokken `AppContainerAclError`/`JobObjectError` yükseltir; `defer_revoke` yalnız `JobTerminationUncertainError` yolunda çağrılır.
- **Not:** `POST-3C-02` kapsamında belirsiz termination anında `profile_lease` (`windows_job.py:1295`) serbest bırakıldığı için açıkça sabit `profile_name` veren eşzamanlı bir çağırıcı aynı SID'i erken yeniden kullanabilir (varsayılan rastgele UUID profil adlarında oluşmaz).

---

## 8. Runtime Staging ve Lease (Audit D)

`runtime_staging.py` (satır `57-1513`) ve `windows_job.py:1358-1434` incelendi:

- **Manifest & Artifact Güven Kökü:** `PRODUCTION_RUNTIME_SPEC` (`253-308`) tüm 7 artifact ve `pinned_manifest_sha256` alanlarında `None` tutar; `_validate_hex_sha256` (`193-198`) kilit/disk erişimi öncesinde fail-closed `RuntimeIntegrityError` fırlatır. Tüm digest karşılaştırmaları `hmac.compare_digest` kullanır (`1058, 1070, 1115, 1296, 1352`). `stage_runtime` çıkarma sonrası tüm ağaç üzerinden kanonik manifest yeniden hesaplayıp `pinned_manifest_sha256` ile doğruladığından (`1348-1355`), artifact okuma ile çıkarma arası TOCTOU penceresi kök manifest hash'i ile kapatılmıştır.
- **Arşiv & Yol Güvenliği:** `_validate_archive_member_path` (`770-841`) ve `_safe_extract_zip` (`844-901`) Zip-Slip (`..`), mutlak/UNC/sürücü yolları, ADS (`:`), Windows ayrılmış adları (`CON`, `NUL` vb.), son nokta/boşluk, Unix symlink (`S_ISLNK`), NFC+casefold çakışmaları, `sitecustomize.py`/`usercustomize.py`/`.pth`/ikili dosya kuralları ve akış dosya/bayt bombası limitlerini uygular.
- **`SHARED` Lease Fast-Path & `RuntimeNotFoundError` (`REV-3C-03`):**
  - `_validate_managed_path` (`632-635`) yalnızca `not abs_target.exists() and not abs_target.is_symlink()` iken `RuntimeNotFoundError` fırlatır.
  - `_ensure_and_acquire_runtime_lease` (`windows_job.py:1400-1433`) mevcut dizinde `SHARED` lease (`acquire_runtime_lease` -> `LockFileEx(SHARED)` -> `verify_staged_runtime`) alır; yalnızca dizin yoksa veya `RuntimeNotFoundError` (prune yarışı) yakalanırsa en fazla 1 kez `stage_runtime` çağırır. Mevcut dizinde 1 baytlık tamper dahi `RuntimeIntegrityError` verip otomatik restage yapmaz.
  - `candidate_dir.exists()` ile `_assert_not_reparse(candidate_dir)` arasında (`1400-1401`) eşzamanlı prune silmesi olursa `_assert_not_reparse` fail-closed `RuntimeIntegrityError` verir (fail-open değildir).
- **Açık Nokta:** `POST-3C-02` nedeniyle `JobTerminationUncertainError` sırasında `SHARED` lease'in erken bırakılması, belirsiz termination sonrası eşzamanlı `prune_old_runtimes` yarışına kapı aralar.

---

## 9. CodeValidator ve Candidate Overrides (Audit E)

`code_validator.py` (satır `1-1126`) satır satır incelendi:

- **Konak Python Fallback Kaldırıldı:** Modülde `subprocess`, `sys`, `run_in_job_object`, `_SANDBOX_RUNNER_TEMPLATE` ve `PYTHONPATH` aktarımı yoktur. Tüm Python/pytest yürütmeleri `run_staged_python_in_appcontainer` üzerinden `-I -B -X utf8` + immutable `bootstrap/_sandbox_runner.py` veya `bootstrap/_pytest_bootstrap.py` + `sandbox_pytest.ini` ile çalışır (`windows_job.py:1522-1546`, `runtime_staging.py:324-409`).
- **Workspace & Override Güvenliği (`run_workspace_pytest_sandbox`, `681-1089`):**
  - `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini` gibi config dosyaları diskten kopyalanmaz (`855`) ve `candidate_overrides` içinde açıkça gelirse `SANDBOX_OVERRIDE_POLICY` ile reddedilir (`59-94, 410-426`).
  - `_assert_workspace_node_not_reparse` (`387-393`) gerçek Win32 `GetFileAttributesW` (`0x0400`) + `is_symlink()` kullanır; `ws_root`, ara dizinler, taranan tüm alt dizin/dosyalar ve `eff_temp_root` üzerinde çalıştırılır.
  - `_read_file_bytes_bounded_no_reparse` (`542-549`) okuma öncesi reparse kontrolü + tek seferde sınırlı bayt okuması yapar; gerçek kullanıcı workspace dosyaları değiştirilmez.
  - `.m` dosyaları yalnız `validate_matlab_static` ile doğrulanır ve `sandbox_dir`'e kopyalanmaz (`804-809`); `tests/conftest.py` ve boş `__init__.py` desteklenir (`920`).
- **Tespit Edilen Açıklar:**
  - **`POST-3C-03` (`MEDIUM`):** `validate_pending_write` (`1092-1126`), `.py` ve `.m` dışındaki tüm uzantılara (`.pth`, `.ps1`, `.bat`, `.dll`, `pyproject.toml`, `pytest.ini` dahil) hiçbir denylist kontrolü yapmadan `ValidationResult(ok=True, language="text")` döner; ayrıca `run_sandbox_tests=False` iken `sitecustomize.py` filename denetimi atlanır (`1123`).
  - **`POST-3C-05` (`LOW`):** `returncode == 5` fallback'i (`1047-1060`) `job_limits` parametresini `ISOLATED_PYTHON_JOB_LIMITS` tavanına indirgemeden aktardığı için `WORKSPACE_PYTEST_JOB_LIMITS` ile çağrıldığında `512 > 256` hatasıyla sahte `FATAL_JOB_PROCESS` verir (canlı doğrulandı).
  - **`POST-3C-07` (`LOW`):** `finally` bloğundaki `shutil.rmtree` (`677-678, 1088-1089`) `OSError` yakalamaz; `FATAL_CLEANUP_ERROR` yerine işlenmemiş istisna fırlatır.
  - **`POST-3C-08` (`INFO`):** `validate_python_static` (`96-122`) AST denylistinde `sys`, `_winapi`, `nt`, `_io` yoktur (AST yalnızca ön-filtredir; gerçek izolasyon OS AppContainer + Job Object katmanıdır, ancak `enable_code_sandbox=False` veya `POST-3C-01` durumunda tek savunma düşer).

---

## 10. Engineering Runner ve Graph (Audit F)

`engineering_runner.py`, `graph/nodes.py` ve `graph/workflow.py` birlikte incelendi:

- **`runtime_config` Aktarımı:** `AgentWorkflow.__init__` (`graph/workflow.py:80, 91, 113`) -> `GraphDeps.runtime_config` -> `validate_pending_write` (`graph/nodes.py:442`) ve `_get_engineering_runner()` (`graph/workflow.py:581`) -> `EngineeringTaskRunner._run_tester` (`engineering_runner.py:280, 288, 302`). Tüm bu yollar staged runtime'a bağlıdır; eski host Python yolu yoktur.
- **Retry ve Hata Sınıflandırması:** `EngineeringTaskRunner` (`580-608`) ve `_evaluate_subtask` (`graph/nodes.py:444-460`) `is_retryable=False` olduğunda Coder retry'ını keser; `orchestrator_node` (`653-818`) çoklu-ajan modunda `should_clear_pending` ile `pending_write`'ı temizler.
- **`appcontainer_enforced` ve Pause/Resume/Post-Apply:** `engineering_runner.py` (`448, 560, 676, 747, 922-923`) `appcontainer_enforced` değerini gerçek `ValidationResult`'tan günceller ve SQLite plan context'iyle taşır. Ancak `job_object_enforced` (`447, 746`) hâlâ sabit `True` başlatılır (`POST-3C-07`). Ayrıca `resume_engineering_task` (`721-824`), SQLite'tan yüklenen `staged_changes` için onay öncesi tekrar `_run_tester` değil yalnız TOCTOU + post-apply `_run_tester` çalıştırır (yerel SQLite güven sınırı).
- **Tek-Ajan Bypass (`POST-3C-01` — `HIGH`) ve Non-Test Denylist Atlaması (`POST-3C-03` — `MEDIUM`):** Bölüm 5 ve Bölüm 14'te kanıtlandı.
- **Gerçek Circular Import (`POST-3C-04` — `MEDIUM`):** Teorik değil, doğrudan yeniden üretildi:
  ```text
  $ M:\LocalAI\.venv\Scripts\python.exe -c "import engineering_runner"
  File "M:\LocalAI\agent_system\engineering_runner.py", line 21, in <module>
      from graph.nodes import _extract_json_obj
  File "M:\LocalAI\agent_system\graph\__init__.py", line 4, in <module>
      from .workflow import AgentWorkflow
  File "M:\LocalAI\agent_system\graph\workflow.py", line 18, in <module>
      from engineering_runner import EngineeringTaskReport, EngineeringTaskRunner
  ImportError: cannot import name 'EngineeringTaskReport' from 'engineering_runner'
  exit=1
  ```
  (`import graph; import engineering_runner` ters sırada `exit=0` ile çalışır.)

---

## 11. Test Evidence Matrix (Audit G)

Bu denetimde taze çalıştırılan salt-okunur test paketleri:
- **Phase 17.1 Birleşik Paket (6 dosya):**
  `M:\LocalAI\.venv\Scripts\python.exe -m pytest tests\test_phase17_1_runtime_staging.py tests\test_phase17_1_runtime_acl.py tests\test_phase17_1_appcontainer.py tests\test_phase17_1_appcontainer_process.py tests\test_phase17_1_job_object.py tests\test_phase17_1_runtime_integration.py -p no:cacheprovider -v` -> **`113 passed, 3 skipped in 25.14s`**
- **Phase 6–10 Offline Regresyon (5 dosya):**
  `M:\LocalAI\.venv\Scripts\python.exe -m pytest tests\test_phase6_multi_agent.py tests\test_phase7_live_and_validation.py tests\test_phase8_platform_and_sandbox.py tests\test_phase9_engineering_agent.py tests\test_phase10_engineering.py -p no:cacheprovider -m "not live" -v` -> **`28 passed, 3 skipped, 4 deselected in 5.73s`**

### 6-Kategorili Kanıt Sınıflandırması (Mock != Gerçek OS İzolasyonu)

| Kanıt Kategorisi | Dosya ve Örnek Testler | Gerçekte Neyi Kanıtlar / Kanıtlamaz |
|---|---|---|
| **1. Gerçek Windows API** | `test_phase17_1_job_object.py` (10 `test_win_real_*`), `test_phase17_1_runtime_staging.py` (2 `test_aud_3a_10_real_*`, `test_ver_3a_multiprocess_*`, `test_ver_3a_01/02`), `test_phase17_1_runtime_acl.py` (`test_win_real_two_process_*`), `test_phase17_1_runtime_integration.py` (`test_win_real_stage2_workspace_runtime_overlap_*`, `test_win_real_stage3_ntfs_junction_*`, `test_win_real_stage4_shared_lease_fast_path_*`) | Gerçek Win32 Job Object limit/timeout/handle-list, `LockFileEx`, `mklink /J`, NTFS DACL ve 2-süreçli lease/prune yarışlarını kanıtlar. **CPython 3.13.15 binary yürütmesini kanıtlamaz.** |
| **2. Gerçek AppContainer** | `test_phase17_1_appcontainer.py` (4 `test_win_real_*`), `test_phase17_1_appcontainer_process.py` (5 `test_win_real_*`), `test_phase17_1_runtime_acl.py` (4 `test_win_real_*`), `test_phase17_1_runtime_integration.py` (`test_win_real_stage4_appcontainer_staged_runtime_rx_and_workspace_rwx`, `test_win_real_stage1_parent_crash_kills_appcontainer_child_and_recovers_orphan_ace`) | Gerçek Windows AppContainer (`CapabilityCount=0`, Low IL), RX runtime yazma reddi (`WinError 5`), RWX workspace, ağ/FS izolasyonu ve parent `TerminateProcess` sonrası `KILL_ON_JOB_CLOSE` + yetim ACE temizliğini kanıtlar. **3C testlerinde AppContainer içinde PowerShell çalıştırılır; gerçek staged `python.exe -I -B -X utf8` henüz kanıtlanmamıştır.** |
| **3. Mock / Monkeypatch** | `test_phase17_1_runtime_integration.py` (3 `test_mock_*`, `test_unit_stage5_bp3c02_*` ve `test_unit_stage3_*` pozitif dalı), `test_phase17_1_job_object.py` (10 `test_mock_*`), `test_phase17_1_appcontainer*.py` mock testleri, Phase 6–10'daki 21 orkestrasyon testi (`_stub_staged_*`) | Sözleşme, `lpApplicationName` çağrı parametreleri, `JobTerminationUncertainError` erteleme akışı, cleanup chaining ve orkestrasyon/retry/ApprovalGate akışlarını kanıtlar. **OS süreç/ACL izolasyonu kanıtı DEĞİLDİR.** |
| **4. Statik Analiz & Birim** | `test_phase17_1_runtime_integration.py` (`test_unit_stage1_*`, `test_unit_stage4_no_host_python_*`, `test_unit_stage3_*` negatifleri, `test_unit_stage5_engineering_runner_and_graph_*`), `test_phase9_5_audit.py` | Girdi/tavan/AST/denylist/fail-closed `PRODUCTION_RUNTIME_SPEC=None` ve `code_validator.py`'de `subprocess`/`sys`/`run_in_job_object` olmadığını kanıtlar. |
| **5. `SKIPPED` (CPython Artifact Yokluğu — 6 test)** | `test_aud_3a_10_real_cpython_313_embeddable_integration_when_available`, `test_win_real_code_validator_profiles_isolated_and_pytest`, `test_win_real_cpython_313_end_to_end_staged_code_validator_when_available`, `test_code_validator_python_sandbox_tests_and_timeout`, `test_workspace_sandbox_multifile_pytest_passes_and_keeps_workspace_untouched`, `test_workspace_sandbox_detects_test_failure_timeout_and_forbidden_import` | Gerçek CPython 3.13.15 + 6 wheel canlı AppContainer yürütmesi **henüz doğrulanmamıştır** (`PASSED` sayılamaz). |
| **6. `deselected` (`@pytest.mark.live` — 6 test)** | `test_phase2`, `test_phase4`, `test_phase7`, `test_phase8`, `test_phase9`, `test_phase10` içindeki LM Studio canlı testleri | Çevrimdışı koşuda çalıştırılmadı. |

---

## 12. Phase 6–10 Compatibility (Audit H)

- **Test Stub Sınırı Temiz:** `tests/test_phase6..10*.py` dosyalarına eklenen `_stub_staged_*` yardımcıları yalnızca test dosyaları içindedir (`conftest.py` veya üretim koduna sızma yok, `subprocess`/`exec`/`eval` kullanmaz). Her testte gerçek `code_validator` statik AST, override policy, reparse kontrolü ve workspace kopyalaması çalışmaya devam eder.
- **Güvenlik Beklentileri:** Mevcut testlerde güvenlik doğrulamaları gevşetilmemiştir; canlı Python yürütmesi gerektiren 4 test sahte başarı yerine açıkça `pytest.skip(...)` bırakılmıştır.
- **Kritik Gözlem:** `tests/test_phase4_langgraph.py` ve `tests/test_phase9_engineering_agent.py::test_multi_session_task_plan_persists_across_restart_without_duplicate_steps` testlerinin hiç stub eklenmeden `PRODUCTION_RUNTIME_SPEC=None` ile geçmesi, geriye dönük uyumluluk başarısı değil, **`POST-3C-01` tek-ajan doğrulama atlamasının doğrudan belirtisidir.**

---

## 13. Previous 14 Findings Verification (Audit I)

| Önceki Bulgu | Bağımsız Denetim Durumu | Kanıt / Not |
|---|---|---|
| `AUD-3C-01` | **KAPANDI (staged yol)** *(alt-katman notu: `POST-3C-08`)* | `windows_job.py:115-158, 1469`. |
| `AUD-3C-02` | **KAPANDI** | Ön-ACL ayrım (`windows_job.py:1166-1183`), çift-hata `add_note`/log (`1297-1304`), fatal retry kesimi (`engineering_runner.py:581`). |
| `AUD-3C-03` | **KISMEN KAPANDI** *(açık: `POST-3C-03`)* | `run_workspace_pytest_sandbox` ve `run_isolated_python_validation` kapalı; ancak `validate_pending_write` ve `has_tests=False` `_run_tester` denylist'i atlıyor. |
| `AUD-3C-04` | **KAPANDI** | `SHARED` lease fast-path (`windows_job.py:1400-1418`). |
| `AUD-3C-05` | **KAPANDI** | `lpApplicationName=rt_info.python_exe` (`windows_job.py:836, 848, 1559`) ve `_validate_workspace_path_arg` (`1307-1355`). |
| `AUD-3C-06` | **KAPANDI** *(paralel düşük not: `POST-3C-07`)* | `appcontainer_enforced` gerçek `ValidationResult`'tan geliyor (`engineering_runner.py:448, 560, 923`). |
| `AUD-3C-07` | **KAPANDI** | `run_in_job_object` sınır docstring'i (`windows_job.py:1012-1017`), 21/21 uyumluluk testi geçiyor. |
| `REV-3C-01` | **KISMEN KAPANDI** *(açık: `POST-3C-02`, `POST-3C-06`)* | ACL/profil/workspace temizliği erteleniyor; ancak `SHARED` runtime lease ve `profile_lease` erken bırakılıyor. |
| `REV-3C-02` | **KISMEN KAPANDI** *(açık: `POST-3C-03`)* | `run_workspace_pytest_sandbox` tam uyumlu; `validate_pending_write` ve `has_tests=False` `_run_tester` uyumlu değil. |
| `REV-3C-03` | **KAPANDI** | `RuntimeNotFoundError` (`runtime_staging.py:57, 634-635`) ve tamper'da 0 restage (`windows_job.py:1400-1433`). |
| `REV-3C-04` | **KAPANDI** | Finite/pozitif/30s/60s sınırları (`windows_job.py:50-56, 92-94, 130-137`, `code_validator.py:525-539`). |
| `BP-3C-01` | **KISMEN KAPANDI** *(kritik açık: `POST-3C-01`)* | Çoklu-ajan `_evaluate_subtask` + `orchestrator_node` `should_clear_pending` kapalı; ancak tek-ajan `coder_node` (`collaboration_mode=False`) tamamen açık. |
| `BP-3C-02` | **KAPANDI** | `resume_engineering_task` (`747`) ve post-apply `_run_tester` (`920-923`) `appcontainer_enforced` güncelliyor. |
| `BP-3C-03` | **KAPANDI** | `JobLimits.__post_init__` (`windows_job.py:78-89`) `bool`/`NaN`/`±inf` reddediyor. |

---

## 14. New Findings (Ayrıntılı 10-Maddeli Bulgu Kayıtları)

### Bulgu `POST-3C-01`
1. **Benzersiz ID:** `POST-3C-01`
2. **Severity:** **HIGH** *(NO-GO Bloker — Audit A zorunlu kabul kriteri ihlali)*
3. **Etkilenen dosya ve kesin satır aralığı:** `graph/workflow.py:46-51, 150-158, 232-300, 495-567`; `graph/nodes.py:279-288, 554-647, 1088-1364`
4. **Gerçek yürütme yolu:** Tek-uzman kodlama isteği (`wf.run_task("foo.py yaz")` veya `resume_multi_session_task` coder adımı) -> `orchestrator_node` (`_plan_subtasks` `[]` -> `collaboration_mode=False`, `task_type="coding"`) -> `coder_node` (`prepare_write`, `validate_pending_write` yok) -> `_route_after_coder` (`"human_approval"`) -> `_reverify_and_prompt_approval` (yalnız TOCTOU/diff) -> `apply_write_node` -> `file_ops.apply_plan` (diske yazım).
5. **Saldırganın gerekli koşulları:** Prompt injection veya hatalı/zararlı Coder LLM çıktısı üretilebilen tek-uzman kodlama görevi + kullanıcının diff onay ekranında `"evet"` demesi (kullanıcı sistemin otomatik doğrulama yaptığını varsayar).
6. **Güvenlik etkisi:** Tüm Phase 17.1B-3C fail-closed korumasını, statik AST yasaklı-modül denetimini (`import subprocess`, `eval`, `exec`) ve dosya adı politikasını (`sitecustomize.py`, `.pth`) tamamen atlar; doğrulanmamış ve tehlikeli kod izinli çalışma alanına yazılır.
7. **Mevcut testlerin neden yakalayamadığı:** `test_phase17_1_runtime_integration.py` yalnızca çoklu-ajan (`research` + `coder`, `collaboration_mode=True`) `run_task` akışını test etti; `test_phase4_langgraph.py` ve `test_phase9_engineering_agent.py` tek-ajan yolunu fail-closed beklemedi.
8. **Tekrarlanabilir doğrulama yöntemi:** `PRODUCTION_RUNTIME_SPEC` varsayılan (`None`) iken `wf.run_task(f"{ws / 'pwn.py'} Python dosyasını oluştur")` çağrısında `builtins.input="evet"` ile `import subprocess; subprocess.run(["whoami"])` diske yazılır (`collab=False, write_status='başarılı', file_exists=True`).
9. **Önerilen minimum düzeltme:** `coder_node` içinde (`collaboration_mode=False` iken, veya doğrudan `human_approval` öncesinde merkezi bir `validate_write` kapısında) `validate_pending_write(payload, run_sandbox_tests=deps.enable_code_sandbox, timeout_sec=deps.sandbox_timeout_sec, workspace_root=ws_root, runtime_config=deps.runtime_config)` zorunlu çalıştırılmalı; `not val_res.ok` ise `pending_write=None`, `error=...` dönülerek `human_approval` engellenmelidir (mevcut Phase 4/9 tek-ajan testleri de Phase 6–10 gibi test katmanında uyarlanmalıdır).
10. **Öncelik:** **P0 — Derhal kapatılmalı (3C GO kapısını tek başına bloke eder).**

---

### Bulgu `POST-3C-02`
1. **Benzersiz ID:** `POST-3C-02`
2. **Severity:** **MEDIUM**
3. **Etkilenen dosya ve kesin satır aralığı:** `windows_job.py:1224-1229, 1295, 1414-1433, 1516-1521`
4. **Gerçek yürütme yolu:** `_run_in_job_core` -> `_terminate_and_verify_job_exit` `JobTerminationUncertainError` fırlatır -> `run_in_appcontainer_job` `finally` bloğu `rt_acl_session.defer_revoke(...)` yapıp workspace/profil silmeyi erteler, ancak satır `1295`'te `_release_profile_lease(profile_lease)` çağırır -> istisna `run_staged_python_in_appcontainer` satır `1516` dışına çıkarken `_ensure_and_acquire_runtime_lease` `finally` (`1417` / `1432`) `LockFileEx(SHARED)` ve `_ACTIVE_RUNTIME_LEASES` kaydını serbest bırakır.
5. **Saldırganın gerekli koşulları:** Güvenilmeyen sürecin `TerminateJobObject` / 5 sn `WaitForSingleObject` penceresinde sonlandırmasının doğrulanamaması + eşzamanlı `prune_old_runtimes` (yeni sürüm aktifse) veya açık `profile_name` ile eşzamanlı başka bir çağrı.
6. **Güvenlik etkisi:** Canlı olabilecek süreç hâlâ runtime dizininden dosya okurken `runtime.lock` serbest kalır ve `prune_old_runtimes` dizini silmeyi deneyebilir; açık `profile_name` verilmişse aynı SID ikinci bir yürütmede yeniden kullanılabilir. (`enumerate_active_appcontainer_sids` canlı SID'i `prune_orphaned_runtime_aces` karşısında kısmen korur.)
7. **Mevcut testlerin neden yakalayamadığı:** `test_mock_stage1_stage2_uncertain_termination_*` yalnızca `revoke_rt_acl`, `revoke_ws_acl` ve `delete_profile` çağrılmadığını doğruladı; `runtime.lock` lease ve `_ACTIVE_PROFILE_LEASES` durumunu kontrol etmedi.
8. **Tekrarlanabilir doğrulama yöntemi:** `JobTerminationUncertainError` yükselten mocked `run_staged_python_in_appcontainer` çağrısından sonra `runtime_staging._ACTIVE_RUNTIME_LEASES` ve `windows_appcontainer._ACTIVE_PROFILE_LEASES` kümelerinin boşaldığı gözlemlenir.
9. **Önerilen minimum düzeltme:** `termination_uncertain=True` iken `_release_profile_lease` çağrısını ertelemek (tainted/quarantined profile key kaydı tutmak) ve `_ensure_and_acquire_runtime_lease` içinde `JobTerminationUncertainError` yakalandığında `SHARED` lease'in (veya `_ACTIVE_RUNTIME_LEASES` korumasının) hemen düşürülmemesini/karantinaya alınmasını sağlamak (süreç ölünce OS zaten handle'ı serbest bırakır).
10. **Öncelik:** **P1 — 3C düzeltme turunda kapatılmalı.**

---

### Bulgu `POST-3C-03`
1. **Benzersiz ID:** `POST-3C-03`
2. **Severity:** **MEDIUM**
3. **Etkilenen dosya ve kesin satır aralığı:** `code_validator.py:1092-1126`; `engineering_runner.py:264-314`
4. **Gerçek yürütme yolu:**
   - Yol A: Çoklu-ajan modunda Coder `evil.pth`, `bad.ps1`, `bad.bat`, `pyproject.toml` veya `pytest.ini` için `WritePlan` üretir -> `_evaluate_subtask` -> `validate_pending_write` (`code_validator.py:1104-1126`) -> `.py` ve `.m` olmadığı için doğrudan `ValidationResult(ok=True, language="text")` döner.
   - Yol B: `tests/` klasörü olmayan projede (`has_tests=False`) `EngineeringTaskRunner._run_tester` (`engineering_runner.py:294-313`) `.py` ve `.m` olmayan her `WritePlan`'ı atlar ve `ValidationResult(ok=True, language="python", executed_tests=True)` döner.
5. **Saldırganın gerekli koşulları:** Coder LLM'inin `.pth`, `.ps1`, `.bat`, `.dll`, `pyproject.toml`, `pytest.ini` vb. yazma planı üretmesi + kullanıcı onayı (`"evet"`).
6. **Güvenlik etkisi:** `REV-3C-02` yasaklı dosya adı/uzantı politikası atlanır; çalışma alanına Python başlangıç/konfigürasyon/betik dosyaları yazılabilir ve `has_tests=False` yolunda `executed_tests=True` yanlış pozitif raporlanır.
7. **Mevcut testlerin neden yakalayamadığı:** `test_unit_stage3_candidate_overrides_policy_*` yalnız `run_workspace_pytest_sandbox` ve `run_isolated_python_validation` fonksiyonlarını doğrudan test etti; `validate_pending_write` ve `has_tests=False` `_run_tester` yollarını yasaklı dosya adlarıyla sınamadı.
8. **Tekrarlanabilir doğrulama yöntemi:** `validate_pending_write({"target": ".../evil.pth", "new_content": "import os\n"})` -> `ok=True, language='text'`; `runner._run_tester(ws_without_tests, [WritePlan('evil.pth')])` -> `ok=True, executed_tests=True`.
9. **Önerilen minimum düzeltme:** `validate_pending_write` başında (tüm uzantılar için, `run_sandbox_tests=False` dahil) `_FORBIDDEN_SANDBOX_BASENAMES`, `_FORBIDDEN_SANDBOX_SUFFIXES`, ADS (`:`) ve reserved Windows adlarını denetleyip ihlalde `SANDBOX_OVERRIDE_POLICY` (`is_retryable=False`) döndürmek; `engineering_runner._run_tester` `has_tests=False` dalında `.md`/`.txt`/`.rst` dışındaki yasaklı dosyaları aynı kurala sokup yalnızca doküman/desteklenen dosya varsa `executed_tests=False` dönmek.
10. **Öncelik:** **P1 — 3C düzeltme turunda kapatılmalı.**

---

### Bulgu `POST-3C-04`
1. **Benzersiz ID:** `POST-3C-04`
2. **Severity:** **MEDIUM**
3. **Etkilenen dosya ve kesin satır aralığı:** `engineering_runner.py:21`; `graph/__init__.py:4`; `graph/workflow.py:18`
4. **Gerçek yürütme yolu:** Herhangi bir araç, CLI veya test `graph` paketini yüklemeden önce `import engineering_runner` yaparsa `engineering_runner.py:21` `from graph.nodes import _extract_json_obj` çağırır -> Python `graph/__init__.py:4` (`from .workflow import AgentWorkflow`) -> `graph/workflow.py:18` (`from engineering_runner import EngineeringTaskReport, EngineeringTaskRunner`) yükler; henüz `EngineeringTaskReport` tanımlanmadığı için `ImportError` ile çöker.
5. **Saldırganın gerekli koşulları:** Saldırgan gerekmez; bağımsız çağırıcı veya test modülünün import sırası yeterlidir.
6. **Güvenlik etkisi:** Güvenlik/denetim araçları veya servis giriş noktalarının modülü doğrudan import ederken çökmesine (güvenilirlik/DoS) yol açar; `test_phase17_1_runtime_integration.py` içinde dahi import sırasını elle değiştirme gereksinimi doğurmuştur.
7. **Mevcut testlerin neden yakalayamadığı:** `test_phase10_engineering.py` ve `test_phase17_1_runtime_integration.py` önce `graph` paketini import etmektedir.
8. **Tekrarlanabilir doğrulama yöntemi:** `Set-Location M:\LocalAI\agent_system; M:\LocalAI\.venv\Scripts\python.exe -c "import engineering_runner"` -> `ImportError` (`exit=1`).
9. **Önerilen minimum düzeltme:** `engineering_runner.py:21` içindeki `_extract_json_obj` importunu (veya `graph/workflow.py:18` içindeki `EngineeringTaskRunner` importunu) küçük bir ortak yardımcı modüle taşımak ya da `TYPE_CHECKING` + lazy import kullanmak.
10. **Öncelik:** **P1 — 3C düzeltme turunda kapatılmalı.**

---

### Bulgu `POST-3C-05`
1. **Benzersiz ID:** `POST-3C-05`
2. **Severity:** **LOW**
3. **Etkilenen dosya ve kesin satır aralığı:** `code_validator.py:1047-1060`
4. **Gerçek yürütme yolu:** `run_workspace_pytest_sandbox(..., job_limits=WORKSPACE_PYTEST_JOB_LIMITS)` çağrısında `pytest` `returncode == 5` (toplanan test yok) döndürdüğünde satır `1054` `run_isolated_python_validation(..., job_limits=job_limits)` çağırır -> `512 > 256` (`ISOLATED_PYTHON_JOB_LIMITS.max_memory_mb`) nedeniyle `FATAL_JOB_PROCESS` ile reddedilir.
5. **Saldırganın gerekli koşulları:** `EngineeringTaskRunner(job_limits=WORKSPACE_PYTEST_JOB_LIMITS)` gibi açık workspace limitleri verilmiş bir çalışma alanında test toplamayan bir pytest koşusu.
6. **Güvenlik etkisi:** Fail-open değildir (fail-closed durur); ancak meşru `returncode == 5` fallback'ini bozup yanlış `FATAL_JOB_PROCESS` üretir.
7. **Mevcut testlerin neden yakalayamadığı:** Hiçbir test `returncode == 5` yolunu `job_limits=WORKSPACE_PYTEST_JOB_LIMITS` ile sınamadı.
8. **Tekrarlanabilir doğrulama yöntemi:** `run_workspace_pytest_sandbox(ws, candidate_target=cand, candidate_content="x = 2\n", job_limits=WORKSPACE_PYTEST_JOB_LIMITS)` mocked `returncode=5` ile çağrıldığında `ok=False, error_category=fatal_job_process, max_memory_mb tavanı aşıldı (512 > 256)` döner.
9. **Önerilen minimum düzeltme:** Satır `1053` civarında `job_limits` verilmişse `max_memory_mb`, `max_active_processes`, `max_output_bytes` ve `cpu_rate_percent` değerlerini `min(val, ISOLATED_PYTHON_JOB_LIMITS.<field>)` ile kırpmak (`kill_on_close` değerini değiştirmeden).
10. **Öncelik:** **P2.**

---

### Bulgu `POST-3C-06`
1. **Benzersiz ID:** `POST-3C-06`
2. **Severity:** **LOW**
3. **Etkilenen dosya ve kesin satır aralığı:** `windows_job.py:668-695, 878-889, 934-956`
4. **Gerçek yürütme yolu:** Ana çocuk süreç (`h_process`) `WAIT_OBJECT_0` ile bittiğinde satır `950` yalnız `CloseHandle(h_job)` çağırır; Job içindeki olası bir torun sürecin tamamen kapanması (`ActiveProcesses == 0`) senkron beklenmeden ACL revoke ve temp silme başlar. Ayrıca `AssignProcessToJobObject` hata dalında (`880`) `TerminateProcess` dönüşü kontrol edilmez.
5. **Saldırganın gerekli koşulları:** AST filtresini aşan veya doğrudan AppContainer altında çalışan sürecin stdout/stderr'i kapalı uzun ömürlü torun süreç başlatıp hemen çıkması.
6. **Güvenlik etkisi:** Kısa (milisaniyelik) asenkron kapanma penceresinde geçici cleanup `WinError 5/32` hatası veya yarış riski (`KILL_ON_JOB_CLOSE` yine de torunu çekirdek düzeyinde sonlandırır).
7. **Mevcut testlerin neden yakalayamadığı:** Mevcut torun testleri timeout veya parent-crash üzerinden test edildi; normal çıkışta stdout'u kapalı torun senaryosu yok.
8. **Tekrarlanabilir doğrulama yöntemi:** Statik kod incelemesi (`windows_job.py:668-695, 950-953` içinde `QueryInformationJobObject` bulunmamaktadır).
9. **Önerilen minimum düzeltme:** `kill_on_close=True` modunda `h_job` kapatılmadan önce `TerminateJobObject` + `QueryInformationJobObject(JobObjectBasicAccountingInformation)` ile `ActiveProcesses == 0` doğrulamak (kısa timeout ile, kalırsa `JobTerminationUncertainError`); satır `880`'de `TerminateProcess` dönüşünü kontrol etmek.
10. **Öncelik:** **P2.**

---

### Bulgu `POST-3C-07`
1. **Benzersiz ID:** `POST-3C-07`
2. **Severity:** **LOW**
3. **Etkilenen dosya ve kesin satır aralığı:** `engineering_runner.py:447, 746`; `code_validator.py:676-678, 1087-1089`; `graph/nodes.py:1265-1336`
4. **Gerçek yürütme yolu:** (a) `EngineeringTaskRunner` henüz Job Object çalıştırmadan hata verse bile raporda `security_checks["job_object_enforced"] == True` görünür. (b) `code_validator` `finally: shutil.rmtree` `OSError` fırlatırsa `ValidationResult(FATAL_CLEANUP_ERROR)` yerine işlenmemiş istisna çıkar. (c) Çoklu `coder` alt-görevli planlarda ikinci `coder_node` `AccessDeniedError`/`Exception` döndürdüğünde önceki `pending_write`'ı `None` yapmaz.
5. **Saldırganın gerekli koşulları:** Hata yolu tetiklenmesi veya geçici klasörde kilitli dosya.
6. **Güvenlik etkisi:** Yanıltıcı denetim telemetrisi (`job_object_enforced=True`), beklenmeyen üst-katman istisnası veya çoklu-coder planlarda eski `pending_write` kalıntısı.
7. **Mevcut testlerin neden yakalayamadığı:** Testler yalnızca `appcontainer_enforced` alanını ve tek `coder` alt-görevli planları sınadı.
8. **Tekrarlanabilir doğrulama yöntemi:** `test_unit_stage5_engineering_runner_and_graph_stop_retry_on_fatal_infra` raporunda `rep.security_checks["job_object_enforced"]` değeri `True` iken `appcontainer_enforced` `False`'tur.
9. **Önerilen minimum düzeltme:** `job_object_enforced` başlangıcını `False` yapıp gerçek sonuca bağlamak; `shutil.rmtree` hatalarını loglayıp `FATAL_CLEANUP_ERROR` olarak sınıflandırmak; `coder_node` hata dönüşlerine `"pending_write": None` eklemek.
10. **Öncelik:** **P2.**

---

### Bulgu `POST-3C-08`
1. **Benzersiz ID:** `POST-3C-08`
2. **Severity:** **INFO**
3. **Etkilenen dosya ve kesin satır aralığı:** `code_validator.py:96-122`; `windows_job.py:1091-1122`
4. **Gerçek yürütme yolu:** (a) `validate_python_static` AST denylistinde `sys`, `_winapi`, `nt`, `_io` modülleri yoktur (`import sys; sys.modules` AST'yi geçebilir; OS izolasyon sınırı AppContainer + Job Object'tir). (b) `run_in_appcontainer_job` doğrudan çağrıldığında `runtime_dir` verilse bile `limits.kill_on_close=False` reddetmez (`run_staged_python_in_appcontainer` reddeder).
5. **Saldırganın gerekli koşulları:** Güvenilmeyen Python kodunun çalıştırılması (OS sınırı aktifken kaçış sağlamaz) veya iç API'nin yanlış çağrılması.
6. **Güvenlik etkisi:** AppContainer aktifken izolasyonu kırmaz; ancak savunma derinliği için bilinmelidir.
7. **Mevcut testlerin neden yakalayamadığı:** `test_phase9_5_audit.py` yalnızca mevcut `_FORBIDDEN_PY_MODULES` vektörlerini sınar.
8. **Tekrarlanabilir doğrulama yöntemi:** `validate_python_static("import sys\n")` `ok=True` döner.
9. **Önerilen minimum düzeltme:** `_FORBIDDEN_PY_MODULES` kümesine `sys`, `_winapi`, `nt`, `_io`, `msvcrt`, `marshal` eklemek (mevcut test uyumluluğu kontrol edilerek) ve `run_in_appcontainer_job` içine `if runtime_dir is not None and not eff_limits.kill_on_close: raise JobObjectError(...)` eklemek.
10. **Öncelik:** **Bilgilendirme / Savunma Derinliği.**

---

## 15. Production Gate Assessment

3C kod denetimi sonucundan tamamen bağımsız olarak **15 maddelik Production Gate (`PG-01..PG-15`) hâlâ `0/15` (`NOT READY`) durumundadır**:
- `PRODUCTION_RUNTIME_SPEC` (`runtime_staging.py:253-308`): `embeddable.sha256=None`, `pinned_manifest_sha256=None`, `wheels=[None]*6` — doğrulandı.
- Gerçek CPython 3.13.15 embeddable ZIP + 6 pure-Python wheel artifact'ları mevcut değil; gerçek staged `python.exe -I -B -X utf8` + `pytest` canlı AppContainer yürütmesi hiç çalışmadı (`6 SKIPPED` test).
- `POST-3C-01..04` kapatılıp tekrar bağımsız `GO` alınsa dahi, `PG-01..PG-15` tamamlanmadan sistem **production-ready DEĞİLDİR**.

---

## 16. Final GO / CONDITIONAL GO / NO-GO Decision

### **NİHAİ KARAR: `NO-GO`**

**Gerekçe:**
1. **`POST-3C-01` (`HIGH`):** `collaboration_mode=False` tek-ajan `coder_node` yolu tüm kod doğrulama, AST, denylist ve Staged AppContainer sandbox kapısını atlayarak doğrulanmamış kodu kullanıcı onayıyla diske yazabilmektedir (canlı doğrulandı).
2. **`POST-3C-02` (`MEDIUM`):** Belirsiz process termination durumunda `SHARED` runtime lease ve `profile_lease` erken serbest bırakılmaktadır.
3. **`POST-3C-03` (`MEDIUM`):** `validate_pending_write` ve `has_tests=False` `EngineeringTaskRunner._run_tester` yolları `REV-3C-02` yasaklı uzantı/dosya adlarını `ok=True` geçirmektedir.
4. **`POST-3C-04` (`MEDIUM`):** Doğrudan `import engineering_runner` çağrısı gerçek circular import `ImportError` vermektedir.

**Ayrı Production Gate Kararı:** **`NOT READY` (0/15).**

---

## 17. Required Remediation (Öncelik Sırasıyla)

1. **[P0 — Zorunlu, NO-GO Bloker (`POST-3C-01`)]** Tek-ajan `coder_node` (`collaboration_mode=False`) yolunda `human_approval` öncesinde zorunlu `validate_pending_write` kapısı eklenmeli; başarısızlıkta `pending_write=None` yapılıp onay düğümüne geçiş engellenmeli ve `test_phase4_langgraph.py` / `test_phase9_engineering_agent.py` tek-ajan testleri fail-closed sözleşmesiyle uyumlu hale getirilmeli + pozitif/negatif tek-ajan fail-closed testi eklenmelidir.
2. **[P1 (`POST-3C-03`)]** `code_validator.validate_pending_write` ve `engineering_runner._run_tester` (`has_tests=False`) yollarına `REV-3C-02` yasaklı dosya adı/uzantı/ADS/reserved-name reddi (`SANDBOX_OVERRIDE_POLICY`, `is_retryable=False`) eklenmelidir.
3. **[P1 (`POST-3C-02`)]** `JobTerminationUncertainError` yolunda `profile_lease` ve `SHARED` runtime lease korumasının erken düşürülmemesi sağlanmalı ve testle doğrulanmalıdır.
4. **[P1 (`POST-3C-04`)]** `engineering_runner.py` $\leftrightarrow$ `graph/workflow.py` circular import döngüsü lazy import veya ortak yardımcı ile kırılmalı ve `python -c "import engineering_runner"` testi eklenmelidir.
5. **[P2 (`POST-3C-05`, `POST-3C-06`, `POST-3C-07`, `POST-3C-08`)]** `returncode == 5` `job_limits` kırpması, `ActiveProcesses == 0` torun-süreç doğrulaması, `job_object_enforced` başlangıç değeri ve `shutil.rmtree` cleanup sınıflandırması iyileştirilmelidir.
6. Düzeltmeler sonrasında kısa bir **Post-Remediation Re-Audit** yürütülüp `GO` alındıktan sonra Production Gate (`PG-01..PG-15`) aşamasına geçilmelidir.

---

## 18. Final Git State

*(Aşağıdaki doğrulama bu dosya yazıldıktan hemen sonra çalıştırılan son Git çıktısıyla teyit edilecektir — başlangıçla tek fark yalnız bu yeni denetim raporunun eklenmesidir.)*

- **Branch:** `phase17.1-job-object` (değişmedi)
- **HEAD:** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194` (değişmedi)
- **Üretim ve Test Dosyaları:** Sıfır değişiklik (`13 M` başlangıçla birebir aynı)
- **Önceki Raporlar:** Sıfır değişiklik (`PHASE17_1B_3C_INDEPENDENT_SECURITY_AUDIT.md` dahil tüm 21 önceki `.md` belgesi korundu)
- **Eklenen Tek Dosya:** `PHASE17_1B_3C_POST_IMPLEMENTATION_SECURITY_AUDIT.md` (`??` sayısı `25` -> `26`)

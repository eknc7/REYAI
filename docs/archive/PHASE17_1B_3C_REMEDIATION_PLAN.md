# PHASE 17.1B-3C — SECURITY REMEDIATION PLAN
## Post-Audit Deep Technical Analysis & Minimal Safe Remediation Architecture

**Tarih:** 2026-12-02  
**Depo:** `M:\LocalAI\agent_system`  
**Branch:** `phase17.1-job-object`  
**HEAD (Başlangıç & Bitiş):** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`  
**Çalışma Modu:** `READ-ONLY ANALYSIS & PLANNING` — Hiçbir kaynak kodu, test dosyası, önceki rapor veya Git durumu değiştirilmedi; yalnızca bu plan belgesi (`PHASE17_1B_3C_REMEDIATION_PLAN.md`) oluşturuldu.

> **Eksik Referans Belgesi Bildirimi:** İstenen 5 okuma belgesinden **`Kişisel AI Ajanı.md`** ne `M:\LocalAI` kökünde ne de `M:\LocalAI\agent_system` (ve alt dizinlerinde) mevcuttur (özyinelemeli tarama ile doğrulandı). Mevcut olmayan dosya varmış gibi varsayılmamış ve içeriği uydurulmamıştır. Diğer 4 referans belge (`PHASE17_1B_3C_POST_IMPLEMENTATION_SECURITY_AUDIT.md`, `PHASE17_1B_3C_IMPLEMENTATION_REPORT.md`, `PHASE17_1B_3C_FINAL_IMPLEMENTATION_DESIGN.md`, `PHASE17_1B_3C_COMPREHENSIVE_SECURITY_REVIEW.md`) ve ek olarak Production Gate kontrolü için `PHASE17_1B_3C_IMPLEMENTATION_CHECKLIST.md` eksiksiz okunmuş; tüm teknik bulgular doğrudan kaynak koddan yeniden doğrulanmıştır.

---

## 1. Executive Summary

Bağımsız post-implementation güvenlik denetiminde (`PHASE17_1B_3C_POST_IMPLEMENTATION_SECURITY_AUDIT.md`) **1 `HIGH` (P0 bloker), 3 `MEDIUM` (P1), 3 `LOW` (P2) ve 1 `INFO`** bulgusu nedeniyle **`NO-GO`** kararı verilmiştir. Bu plan belgesi, denetim raporundaki tüm 8 bulguyu (`POST-3C-01` .. `POST-3C-08`) kaynak kod ve canlı/salt-okunur doğrulamalarla bağımsız olarak yeniden teyit eder, ek olarak kaynak kod incelemesinde tespit edilen **7 bağlantılı savunma boşluğunu** (`ADD-01` .. `ADD-07`) kapatır ve gereksiz refactor yapmadan en küçük güvenli düzeltme mimarisini tanımlar.

### Temel Mimari Düzeltme Özeti
1. **P0 (`POST-3C-01` — Tek-Ajan Validation Bypass):** `human_approval` düğümüne giden **tek yapısal yol** olarak merkezi `validate_write` düğümü + RAM-tabanlı, kriptografik parmak izi bağlı **`ValidationGate`** (`approval_gate.py`) kurulur. Böylece hem tek-ajan (`collaboration_mode=False`) hem çoklu-ajan (`collaboration_mode=True`) hem de checkpoint `resume_pending` / `resume_engineering_task` akışları **birebir aynı güvenlik sınırından** geçer; kullanıcı onayı (`ApprovalGate`) hiçbir koşulda güvenlik doğrulamasının (`ValidationGate`) yerine geçemez.
2. **P1 (`POST-3C-03` — Candidate File Validation Bypass):** `code_validator.py` içine tek merkezi `_validate_candidate_target_policy` fonksiyonu eklenir. Varsayılan-ret (allowlist-first) + kapsamlı denylist politikası ile `.py` (AST + staged AppContainer), `.m` (yalnız statik, Python sandbox'ına kopyalanmaz), dar doküman allowlist'i (`.md`, `.txt`, `.rst` — yalnız metin/yol/multi-extension/ADS kontrolü, asla sandbox'a kopyalanmaz, `executed_tests=False`) dışında **tüm uzantılar (`.pth`, `._pth`, `.ps1`, `.bat`, `.cmd`, `.toml`, `.ini`, `.cfg`, `.dll`, `.pyd`, `.exe` vb.)** tüm giriş noktalarında (`validate_pending_write`, `EngineeringTaskRunner._run_tester`, `run_workspace_pytest_sandbox`, `run_isolated_python_validation`) `SANDBOX_OVERRIDE_POLICY` (`is_retryable=False`) ile reddedilir.
3. **P1 (`POST-3C-02` — Uncertain Process Termination & Lease Lifecycle):** `JobTerminationUncertainError` oluştuğunda yalnızca ACL revoke ve profil/workspace silme değil, **`SHARED` runtime lease (`runtime.lock` + `_ACTIVE_RUNTIME_LEASES`)** ve **`profile_lease` (`_ACTIVE_PROFILE_LEASES`)** de **karantinaya alınarak (`QuarantinedLeaseRecord`)** elde tutulur. Sürecin öldüğü hem tutulan Win32 `h_process` (`WaitForSingleObject(0)` + `GetExitCodeProcess != 259`) hem de `enumerate_active_appcontainer_sids()` (torun süreç taraması) ile iki faktörlü olarak kanıtlanmadan hiçbir lease, ACL, profil veya workspace bırakılmaz; sonlanma kanıtlandığında `reconcile_quarantined_executions()` kilit sırasını bozmadan temizliği tamamlar.
4. **P1 (`POST-3C-04` — Circular Import):** `engineering_runner.py:21 -> graph.nodes -> graph/__init__.py -> graph.workflow -> engineering_runner` döngüsü lazy import ile gizlenmez; saf stdlib JSON ayrıştırıcısı `extract_json_obj` alt katman olan `llm_interface.py` içine taşınır (`graph/nodes.py` geriye dönük `_extract_json_obj` alias'ını korur), `engineering_runner.py` -> `graph` bağımlılığı tamamen kaldırılarak gerçek asiklik DAG elde edilir.
5. **P2 (`POST-3C-05..08`):** Pytest `returncode == 5` fallback limit kırpması (`min(val, ISOLATED_PYTHON_JOB_LIMITS.<field>)`), normal ve zorunlu çıkışta `QueryInformationJobObject(JobObjectBasicAccountingInformation)` ile `ActiveProcesses == 0` torun-süreç doğrulaması + `AssignProcessToJobObject` hata yolunda `TerminateProcess` doğrulaması, dinamik `job_object_enforced` telemetrisi, `code_validator` `finally: shutil.rmtree` `OSError` -> `FATAL_CLEANUP_ERROR` sınıflandırması ve savunma derinliği sertleştirmeleri (`_FORBIDDEN_PY_MODULES`, `run_in_appcontainer_job` `runtime_dir` + `kill_on_close=False` reddi) uygulanır.

### Nihai Karar Özeti
- **Remediation Plan Kararı:** **`READY FOR IMPLEMENTATION`** *(Kullanıcı planı inceleyip açıkça onaylamadan hiçbir kod değişikliğine başlanmayacaktır.)*
- **Production Gate Kararı (Bağımsız Kapı):** **`NOT READY` (0/15)** — Bu plan yalnızca 3C güvenlik düzeltme turunu (`NO-GO` -> yeniden denetim `GO`) hedefler; `PG-01..PG-15` (gerçek CPython 3.13.15 + 6 wheel SHA-256 pinleme ve canlı AppContainer yürütmesi) tamamlanmadan sistem üretimde kullanılamaz.

---

## 2. Audit Findings Revalidation

Önceki denetim raporundaki hiçbir iddia otomatik olarak doğru kabul edilmeden, tüm 8 bulgu doğrudan kaynak kod satırları ve salt-okunur doğrulama komutlarıyla yeniden test edilmiştir.

### 2.1 Referans Belgeler ve Mevcut Test Tabanı
- **Mevcut Belgeler (Doğrulandı):**
  - `PHASE17_1B_3C_POST_IMPLEMENTATION_SECURITY_AUDIT.md` (382 satır)
  - `PHASE17_1B_3C_IMPLEMENTATION_REPORT.md` (340 satır)
  - `PHASE17_1B_3C_FINAL_IMPLEMENTATION_DESIGN.md` (283 satır)
  - `PHASE17_1B_3C_COMPREHENSIVE_SECURITY_REVIEW.md` (145 satır)
  - `PHASE17_1B_3C_IMPLEMENTATION_CHECKLIST.md` (230 satır)
- **Eksik Belge:** `Kişisel AI Ajanı.md` — `M:\LocalAI` ve alt dizinlerinde bulunamadı.
- **Taze Çevrimdışı Test Tabanı (`M:\LocalAI\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -m "not live" -q`):** `235 passed, 6 skipped, 6 deselected in 60.84s` (0 `FAILED`, 0 `ERROR`).

### 2.2 8 Denetim Bulgusunun Bağımsız Kaynak Kod Doğrulaması

| Bulgu ID | Denetim Seviyesi | Yeniden Doğrulama Sonucu | Kesin Kaynak Konumu | Canlı Salt-Okunur Doğrulama Kanıtı |
|---|---|---|---|---|
| `POST-3C-01` | **HIGH (P0)** | **DOĞRULANDI (Kapsam Genişletildi)** | `graph/workflow.py:46-51, 150-158, 232-300, 380-401, 495-567`; `graph/nodes.py:279-288, 383-386, 554-647, 1105-1378, 1380-1491`; `engineering_runner.py:721-824` | `%TEMP%` üzerinde `wf.run_task(f"{pwn} Python dosyasını oluştur")` ile `import subprocess; subprocess.run(['whoami'])` çalıştırıldı -> `POST-3C-01_REPRO: collab= False write_status= başarılı exists= True` (`PRODUCTION_RUNTIME_SPEC=None` olmasına rağmen!). |
| `POST-3C-02` | **MEDIUM (P1)** | **DOĞRULANDI** | `windows_job.py:1224-1229, 1261-1296, 1400-1433, 1516-1562`; `runtime_staging.py:754-768, 1376-1410`; `windows_appcontainer.py:653-672, 1411-1427` | `windows_job.py:1295` `termination_uncertain=True` iken `_release_profile_lease(profile_lease)` çağırıyor; `windows_job.py:1417` `lease_cm.__exit__(None, None, None)` ve `1432` `with acquire_runtime_lease` çıkışı `_ACTIVE_RUNTIME_LEASES` sayacını sıfırlayıp `UnlockFileEx` + `CloseHandle` yapıyor. |
| `POST-3C-03` | **MEDIUM (P1)** | **DOĞRULANDI (Kapsam Genişletildi)** | `code_validator.py:1092-1126`; `engineering_runner.py:264-314` | Canlı çağrı: `validate_pending_write` için `evil.pth`, `bad.ps1`, `bad.bat`, `bad.cmd`, `bad.dll`, `bad.pyd`, `bad.exe`, `pyproject.toml`, `pytest.ini`, `setup.cfg` tümü `ok=True lang=text cat=none`; `sitecustomize.py` (`run_sandbox_tests=False`) `ok=True cat=none`. `engineering_runner.py:294-313` (`has_tests=False`) `.py`/`.m` dışındaki her dosyayı atlayıp `ok=True, executed_tests=True` dönüyor. |
| `POST-3C-04` | **MEDIUM (P1)** | **DOĞRULANDI** | `engineering_runner.py:21`; `graph/__init__.py:4`; `graph/workflow.py:18`; `graph/nodes.py:53-71` | `python -c "import engineering_runner"` -> `ImportError: cannot import name 'EngineeringTaskReport' from 'engineering_runner'` (`exit=1`). |
| `POST-3C-05` | **LOW (P2)** | **DOĞRULANDI** | `code_validator.py:1047-1060` | Canlı repro: `run_workspace_pytest_sandbox(..., job_limits=WORKSPACE_PYTEST_JOB_LIMITS)` mocked `returncode=5` -> `ok=False cat=fatal_job_process err=['Güvenlik politikası (Job Object): Güvenlik politikası: max_memory_mb tavanı aşıldı (512 > 256).']`. |
| `POST-3C-06` | **LOW (P2)** | **DOĞRULANDI** | `windows_job.py:304-485, 668-695, 878-889, 934-956` | `windows_job.py` içinde `QueryInformationJobObject` bağlaması yok; `950-952` normal çıkışta `ActiveProcesses == 0` doğrulamadan `CloseHandle(h_job)` yapıyor; `682` `h_job` kapatıp yalnız `h_process` bekliyor; `880` `TerminateProcess` dönüşü denetlenmiyor. |
| `POST-3C-07` | **LOW (P2)** | **DOĞRULANDI** | `engineering_runner.py:447, 746, 920-923`; `code_validator.py:240-252, 676-678, 1087-1089`; `graph/nodes.py:1139-1160, 1242-1246, 1282-1287, 1313-1336` | `sec_checks["job_object_enforced"] = True` sabit başlatılıyor; `ValidationResult` `job_object_enforced` alanı taşımıyor; `shutil.rmtree` `OSError` yakalamıyor; `coder_node` hata yolları `pending_write: None` döndürmüyor. |
| `POST-3C-08` | **INFO (P2)** | **DOĞRULANDI** | `code_validator.py:96-122`; `windows_job.py:1091-1122` | `validate_python_static("import <mod>\n")` çağrıları `sys`, `_winapi`, `nt`, `_io`, `msvcrt`, `marshal` için `ok=True`; `run_in_appcontainer_job(..., runtime_dir=..., limits=JobLimits(kill_on_close=False))` reddedilmiyor. |

### 2.3 Kaynak Kod Yeniden Doğrulamasında Ek Tespit Edilen Boşluklar (`ADD-01` .. `ADD-07`)

Önceki denetimde açıkça listelenmemiş ancak doğrudan kaynak kodda saptanan ve bu plana dahil edilen ek boşluklar:
- **`ADD-01` (`graph/nodes.py:383-386`):** `_evaluate_subtask` içinde `err` `"reddedildi"` veya `"koruma"` içerdiğinde `return updated, None, False` (`clear_pending=False`) dönmektedir; çoklu-coder planlarda önceki `pending_write` kalıntısını temizlemez (`True` olmalıdır).
- **`ADD-02` (`graph/workflow.py:232-300, 380-401` ve `engineering_runner.py:721-824`):** Restart/resume sırasında SQLite (`checkpoints.sqlite` ve `task_plans.sqlite`) üzerinden yüklenen `pending_write` / `staged_changes`, yalnızca disk TOCTOU kontrolünden geçer; RAM doğrulama kanıtı yokken güvenlik doğrulaması (`validate_pending_write` / `_run_tester`) yeniden çalıştırılmaz.
- **`ADD-03` (`windows_job.py:1417`):** `_ensure_and_acquire_runtime_lease` içindeki `finally: lease_cm.__exit__(None, None, None)` çağrısı, gövdede yükselen istisna bilgisini (`exc_type, exc_val, exc_tb`) `__exit__` metoduna aktarmamaktadır.
- **`ADD-04` (`code_validator.py:1104-1125`):** `validate_pending_write` içinde `target` yalnız `Path(target).name` ile `run_isolated_python_validation`'a verildiği için ebeveyn dizin segmentlerindeki ADS/traversal/reserved-name anomalileri ve `.m` dosyalarındaki çoklu uzantı (`evil.dll.m`, `CON.m`) denetlenmemektedir.
- **`ADD-05` (`code_validator.py:825`):** Workspace taramasındaki `if dname in _IGNORED_WORKSPACE_DIRS:` kontrolü Windows NTFS üzerinde büyük/küçük harfe duyarlıdır (`dname.casefold()` kullanılmalıdır).
- **`ADD-06` (`graph/nodes.py:432`):** `_evaluate_subtask` `Path(str(pending.get("target", ""))).resolve()` çağrısını symlink kontrolü öncesinde yapmaktadır; merkezi workspace çözümleyici symlink/izin kontrolünü fail-closed uygulamalıdır.
- **`ADD-07` (`main.py:115-160, 630-663`):** `ask` komutu (`from_router=True`) LLM çıktısını doğrudan `file_ops.prepare_write`/`prepare_replace` -> `confirm_with_user` -> `apply_plan` yoluna geçirir; LLM-kaynaklı yazma olduğu için dosya/uzantı politikası ve kod doğrulaması sınırı açısından değerlendirilmeli ve güvence altına alınmalıdır.

---

## 3. Root Cause Analysis

| Bulgu | Mimari Kök Neden | Neden Önceki Düzeltme Kaçırdı? |
|---|---|---|
| **`POST-3C-01`** | Kod güvenlik doğrulaması (`validate_pending_write`), `pending_write -> human_approval -> apply_write` sınırına değil, yalnız çoklu-ajan orkestrasyon değerlendiricisine (`_evaluate_subtask`, `graph/nodes.py:437`) bağlandı. Tek-ajan `coder_node` doğrudan `_route_after_coder` (`graph/workflow.py:49-50`) üzerinden `human_approval` düğümüne atladığı için tüm doğrulama atlandı. Ayrıca `AgentState`/`checkpoints.sqlite` ile `apply_write_node` arasında RAM-tabanlı kriptografik doğrulama kanıtı bağlanmamıştı. | Stage 5/6 entegrasyon testleri yalnızca 2+ uzman içeren çoklu-ajan (`collaboration_mode=True`) senaryolarını çalıştırdı; Phase 4/5/9 tek-ajan testleri fail-closed beklemedi. |
| **`POST-3C-02`** | `REV-3C-01` tasarımında (`FINAL_IMPLEMENTATION_DESIGN.md:74, 177, 180`), `JobTerminationUncertainError` anında runtime `SHARED` lease ve `profile_lease`'in bırakılıp yalnız OS token taramasına (`enumerate_active_appcontainer_sids`) güvenilmesi tercih edilmişti. Bu varsayım, `prune_old_runtimes`'ın yalnız `runtime.lock` + `_ACTIVE_RUNTIME_LEASES` denetlediğini (`runtime_staging.py:1438, 1472`) ve açık `profile_name` yeniden kullanımının `_ACTIVE_PROFILE_LEASES`'e dayandığını gözden kaçırdı. | `test_mock_stage1_stage2_uncertain_termination_*` yalnızca ACL revoke ve profil silmeyi doğruladı; lease tablolarının boşalmasını kontrol etmedi. |
| **`POST-3C-03`** | `REV-3C-02` allowlist/denylist politikası yalnız `run_workspace_pytest_sandbox` ve `run_isolated_python_validation` içine uygulandı; üst katman `validate_pending_write` (`1126`) eski Phase 7 varsayılanını (`ValidationResult(ok=True, language="text")`) korudu, `engineering_runner._run_tester` (`294-313`) ise `has_tests=False` yolunda bilinmeyen uzantıları atlayıp `executed_tests=True` döndü. | `test_unit_stage3_candidate_overrides_policy_*` yalnızca düşük seviye sandbox fonksiyonlarını test etti; `validate_pending_write` ve `has_tests=False` `_run_tester` yolları yasaklı dosya adlarıyla sınanmadı. |
| **`POST-3C-04`** | Saf JSON ayrıştırma yardımcısı (`_extract_json_obj`, `graph/nodes.py:53`), `graph` paketi içine yerleştirilmiş; `engineering_runner.py:21` bu yardımcıyı `graph.nodes`'tan çekerken `graph/__init__.py:4` `workflow.py`'yi ve `workflow.py:18` `engineering_runner.py`'yi döngüsel olarak ithal etmiştir. | Testler `from graph import AgentWorkflow` ifadesini `import engineering_runner`'dan önce çağırdığı için döngü gizli kaldı. |
| **`POST-3C-05`** | `run_workspace_pytest_sandbox` (`1054`) `returncode == 5` fallback'inde `timeout_sec`'i `MAX_ISOLATED_PYTHON_TIMEOUT_SEC`'e kırparken `job_limits` nesnesini olduğu gibi (512 MB / 16 process) `run_isolated_python_validation`'a (tavan 256 MB / 4 process) aktardı. | Hiçbir test `returncode == 5` yolunu açık `job_limits=WORKSPACE_PYTEST_JOB_LIMITS` ile sınamadı. |
| **`POST-3C-06`** | `_run_in_job_core` (`950`) ve `_terminate_and_verify_job_exit` (`682`), Job Object içindeki torun süreçleri sayan `QueryInformationJobObject(JobObjectBasicAccountingInformation)` sorgusunu hiç eklemeden `h_job`'ı kapatıp yalnız ana `h_process` üzerinden karar verdi. | Torun süreç testleri yalnız timeout ve parent crash ile yapıldı; ana süreç çıkıp torunun yaşadığı normal-exit senaryosu test edilmedi. |
| **`POST-3C-07`** | `ValidationResult` `job_object_enforced` alanını taşımadığı için `engineering_runner.py:447, 746` sabit `True` bıraktı; `code_validator` `finally` bloğunda `shutil.rmtree` hata koruması unutuldu; `coder_node` hata dönüşleri `pending_write: None` içermedi. | Testler yalnızca `appcontainer_enforced` alanını ve tek-coder planları kontrol etti. |
| **`POST-3C-08`** | `_FORBIDDEN_PY_MODULES` Phase 9.5 listesinden beri genişletilmedi; `kill_on_close=True` kontrolü yalnız `run_staged_python_in_appcontainer` sınırına kondu, `run_in_appcontainer_job(runtime_dir=...)` sınırına eklenmedi. | `test_phase9_5_audit.py` yalnızca eski modül listesini doğruladı. |

---

## 4. P0 Remediation Design — `POST-3C-01` (Merkezi `pending_write` Doğrulama Sınırı ve Kriptografik Bütünlük)

### Kabul Kriteri (Değişmez Güvenlik İlkesi)
> **Kullanıcı onayı hiçbir koşulda güvenlik doğrulamasının yerine geçmemelidir.** Her dosya yazma işlemi, güvenlik doğrulamasından geçmiş **birebir aynı kanonik içerik** için yapılmalıdır.

Aşağıda görevin 7 sorusunun tamamı tek bir tutarlı, minimal ve kriptografik olarak doğrulanabilir tasarımla yanıtlanmıştır.

### 4.1 Soru 1 — Bütün Graph Yollarında Validation Zorunlu Hale Nasıl Getirilir?

`graph/workflow.py:_build_graph()` (`120-178`) içindeki graf topolojisi yapısal olarak sertleştirilir:

1. **Tek Girişli Yapısal Kapı (`validate_write` düğümü):**
   - Graf içine **`validate_write`** düğümü eklenir (`make_nodes` -> `"validate_write": validate_write_node`).
   - `orchestrator` koşullu kenarlarından `"human_approval"` **KALDIRILIR** (`graph/workflow.py:136` -> `"validate_write": "validate_write"`).
   - `coder` koşullu kenarlarından `"human_approval"` **KALDIRILIR** (`graph/workflow.py:155` -> `"validate_write": "validate_write"`).
   - `_route_after_coder` (`graph/workflow.py:46-51`):
     - `collaboration_mode=True` -> `"orchestrator"`
     - `pending_write` var ve `error` yok -> **`"validate_write"`** (asla doğrudan `"human_approval"` değil!)
     - Diğer durumlar -> `"assistant"`
   - `orchestrator_node` (`graph/nodes.py:777-799`): Tüm uzmanlar bittiğinde onay için `"next_agent": "validate_write"` döner (asla doğrudan `"human_approval"` değil!).
   - **`human_approval` düğümüne grafın tamamında YALNIZCA `validate_write` düğümünden tek bir kenar bağlanır:**
     ```python
     builder.add_conditional_edges(
         "validate_write",
         _route_after_validate_write,
         {
             "human_approval": "human_approval",
             "assistant": "assistant",
         },
     )
     ```
2. **Sonuç:** Hem tek-ajan (`START -> orchestrator -> coder -> validate_write -> human_approval -> apply_write`), hem çoklu-ajan (`START -> orchestrator -> ... -> coder -> orchestrator -> validate_write -> human_approval -> apply_write`), hem `run_debug`, hem `resume_multi_session_task` (tek adımlı coder dahil), hem LLM planner (`use_llm_planner=True`) yollarında `validate_write` düğümünü atlayarak `human_approval` düğümüne ulaşan **sıfır graf yolu** kalır.

### 4.2 Soru 2 — Single-Agent ve Multi-Agent Akışları Aynı Güvenlik Sınırını Nasıl Kullanır?

Her iki akış da `graph/nodes.py` içinde tanımlanan **tek bir merkezi fonksiyona** bağlanır:
- `_resolve_validation_workspace(pending: PendingWritePayload, deps: GraphDeps) -> Path | None`:
  - `pending["target"]` için symlink/reparse kontrolü ve `deps.permissions.list_allowed()` eşleştirmesi yapar (`ADD-06` düzeltmesi).
- `_build_write_plan_from_pending(pending: Any) -> WritePlan`:
  - `pending` sözlüğünün tüm kanonik alanlarını (`operation in {"write", "replace"}`, `target: str`, `existed: bool`, `base_sha256: str | None`, `new_content: str`, `diff_text: str`) sıkı tip kontrolüyle doğrular ve `WritePlan` üretir; eksik/bozuk alanda `ValueError` fırlatır.
- `_validate_pending_write_central(thread_id: str, pending: Any, deps: GraphDeps, *, allow_cached_ram_proof: bool = False) -> tuple[ValidationResult, WritePlan | None]`:
  1. `_build_write_plan_from_pending(pending)` ile kanonik `WritePlan` kurar; başarısızsa `ValidationResult(ok=False, error_category=SANDBOX_OVERRIDE_POLICY)` döner.
  2. `allow_cached_ram_proof=True` ise ve `deps.validation_gate.has_validated_plan(thread_id, plan)` doğruysa (ör. çoklu-ajan `_evaluate_subtask` az önce aynı süreçte birebir aynı kanonik parmak izini doğruladıysa), çift sandbox çalıştırmasını önler ve doğrulanmış sonucu döner.
  3. Aksi her durumda `_resolve_validation_workspace` + `code_validator.validate_pending_write(dict(pending), run_sandbox_tests=deps.enable_code_sandbox, timeout_sec=deps.sandbox_timeout_sec, workspace_root=ws_root, runtime_config=deps.runtime_config)` çağırır.
  4. `val_res.ok` ise `deps.validation_gate.record_validated_plan(thread_id, plan, val_res)` ile RAM doğrulama kanıtını kaydeder.
  5. `not val_res.ok` ise `deps.validation_gate.revoke_thread(thread_id)` çağırır ve başarısız sonucu döner.

**Her İki Akışta Kullanım:**
- **Çoklu-ajan (`_evaluate_subtask`, `graph/nodes.py:427-465`):** `_validate_pending_write_central(..., allow_cached_ram_proof=False)` çağırır. Hata varsa retryable/non-retryable kararına göre retry veya failed verir ve merkezi temizlik (`_clear_pending_write`) uygular. Başarılıysa RAM kanıtını yazar; ardından `orchestrator -> validate_write` aşamasında `validate_write_node` `allow_cached_ram_proof=True` ile aynı parmak izini doğrular (state kurcalandıysa parmak izi tutmaz ve zorunlu yeniden doğrular!).
- **Tek-ajan (`coder -> validate_write`):** `validate_write_node` doğrudan `_validate_pending_write_central(..., allow_cached_ram_proof=False)` çağırır. Başarısızsa `_clear_pending_write` uygular, `deps.logger.log(..., "reddedildi", ...)` + `_record_telemetry` yazar, `error` ve `draft_response` set eder ve `"assistant"` düğümüne yönlendirir (`human_approval` hiç çalışmaz!).

### 4.3 Soru 3 — `human_approval` Doğrulanmamış `pending_write` Verisini Nasıl Reddeder?

İki bağımsız savunma katmanı birlikte çalışır:

1. **Düğüm İçi Kapı (`human_approval_node`, `graph/nodes.py:1366-1378`):**
   - `interrupt(...)` çağrısından **ÖNCE**:
     1. `pending = state.get("pending_write")` boşsa veya `_build_write_plan_from_pending(pending)` hata verirse reddeder.
     2. `tid = state.get("thread_id", "")` ve `plan` için **`deps.validation_gate.has_validated_plan(tid, plan)`** kontrol edilir.
     3. Doğrulanmış RAM kanıtı **YOKSA**: `interrupt(...)` **ASLA çağrılmaz**; `deps.logger.log(..., "reddedildi", ...)`, `_record_telemetry(..., status="reddedildi", error_type="ValidationProofMissing")`, `_clear_pending_write(deps, tid)` çağrılır ve:
        ```python
        return {
            **_clear_pending_write(deps, tid),
            "write_status": "reddedildi",
            "error": msg,
            "final_response": f"Reddedildi: {msg}",
        }
        ```
        dönülür.
   - `_route_after_approval` (`graph/workflow.py:54-58`) güncellenir:
     - `state.get("write_status") == "reddedildi"` ise `cancel_write` ("iptal") yerine doğrudan `"assistant"` (çoklu-ajan) veya `"end"` (tek-ajan) yönüne çıkar (böylece güvenlik reddi `"iptal"` ile ezilmez ve `test_phase4_langgraph.py:164`'teki `write_status == "reddedildi"` sözleşmesi korunur).
     - `state.get("approval_marker") == "approved"` -> `"apply_write"`.
     - Diğer durumlar (kullanıcı `"hayır"` dedi) -> `"cancel_write"`.
2. **REPL / Resume Ön-Onay Kapısı (`AgentWorkflow._reverify_and_prompt_approval`, `graph/workflow.py:232-300`):**
   - Disk TOCTOU kontrolü (`256-277`) geçtikten hemen sonra, **diff gösterilmeden ve `confirm_with_user()` çağrılmadan ÖNCE**:
     - `self.validation_gate.has_validated_plan(thread_id, verified_plan)` kontrol edilir.
     - RAM kanıtı yoksa (ör. süreç yeniden başlatıldıktan sonra `resume_pending` çağrıldı veya checkpoint değiştirildi), `_validate_pending_write_central(thread_id, pending, self.deps, allow_cached_ram_proof=False)` **zorunlu olarak çalıştırılır**.
     - Doğrulama başarısız olursa `confirm_with_user` **HİÇ ÇAĞRILMAZ**; `_clear_pending_write(self.deps, thread_id)`, log (`"reddedildi"`) ve kullanıcı çıktısı sonrası `Command(resume="rejected")` ile graf temizlenir.

### 4.4 Soru 4 — Validation Sonucu ile Onaylanan Dosya İçeriği Arasında Bütünlük Nasıl Sağlanır?

**`ValidationGate` (RAM-Only Kriptografik Doğrulama Kanıtı Defteri — `approval_gate.py`):**

`ApprovalGate` ile aynı yüksek-güvenlik tasarım desenini takip eden, ancak **kullanıcı onayından tamamen ayrık** ikinci bir süreç-içi RAM kapısı `ValidationGate` oluşturulur (`approval_gate.py` içine eklenir; yeni `.py` dosyası gerektirmez, `ApprovalGate` public API'si ve `repr(gate)` formatı %100 korunur):

- **Süreç Gizli Anahtarı:** `self._process_secret: bytes = secrets.token_bytes(32)` — asla `AgentState`, `checkpoints.sqlite`, `task_plans.sqlite`, `Command(resume=...)` veya loglara yazılmaz.
- **Kanonik Parmak İzi Bağlamı:** Mevcut `file_ops.compute_plan_fingerprint(operation, target, existed, base_sha256, new_content, diff_text)` (`file_ops.py:43-68`) her kayıt, kontrol ve tüketim anında **sıfırdan yeniden hesaplanır**. Bu parmak izi hedefin gerçek yolunu (`normcase(_resolve_real(target))`), dosya varlık bayrağını, disk taban SHA-256'sını, `new_content` SHA-256'sını ve `diff_text` SHA-256'sını kriptografik olarak kilitler.
- **Kayıt Tablosu:** `self._proofs: dict[tuple[str, str], ValidationProof]` (`threading.Lock` korumalı).
  - `ValidationProof` (frozen dataclass): `fingerprint: str`, `language: str`, `appcontainer_enforced: bool`, `job_object_enforced: bool`, `executed_tests: bool`, `proof_token: str` (`secrets.token_urlsafe(32)`).
- **Ayrık Sorumluluk Garantisi:**
  - `record_validated_plan(thread_id, plan, result)`: `if not result.ok: raise ValueError(...)` — başarısız bir `ValidationResult` için kanıt üretilmesi yapısal olarak imkânsızdır.
  - `ApprovalGate.grant_for_plan(...)` hiçbir şekilde `ValidationGate` içine yazamaz.
  - **`apply_write_node` (`graph/nodes.py:1380-1491`) son yazma kapısı:**
    1. `state.get("approval_marker") != "approved"` veya `not thread_id` -> reddet (hiçbir fişi tüketme; `test_phase5_security_audit.py:145` uyumlu).
    2. `deps.validation_gate.has_validated_plan(tid, plan)` **VE** `deps.approval_gate.has_grant(tid, plan)` -> biri bile eksikse reddet (`write_status="reddedildi"`, log `"reddedildi"`, hiçbir fişi sızdırma).
    3. Atomik tek-kullanımlık tüketim: `deps.validation_gate.consume_validated_plan(tid, plan)` **VE** `deps.approval_gate.consume_for_plan(tid, plan)` — her ikisi de aynı `plan` nesnesinin kanonik parmak iziyle eşleşmeden `deps.file_ops.apply_plan(plan)` **ASLA çağrılmaz**!
    4. `file_ops.apply_plan(plan)` (`file_ops.py:281-391`) diske yazarken mevcut `O_CREAT|O_EXCL` / `msvcrt.locking` + `base_sha256` + `diff_text` TOCTOU doğrulamasını uygular.

### 4.5 Soru 5 — Validation Sonrasında İçerik Değiştirilirse Tekrar Doğrulama Nasıl Zorunlu Kılınır?

| Mutasyon Senaryosu | Ne Olur? | Sonuç |
|---|---|---|
| State içinde `pending_write["new_content"]`, `target`, `diff_text`, `existed`, `base_sha256` veya `operation` alanlarından **herhangi biri** 1 bayt dahi değiştirilir (`graph.update_state` veya SQLite müdahalesi) | `compute_plan_fingerprint(...)` tamamen farklı bir SHA-256 üretir. `(tid, new_fp)` anahtarı `ValidationGate._proofs` içinde **bulunamaz**. | `_reverify_and_prompt_approval` yeni içerik için `validate_pending_write` **zorunlu yeniden çalıştırır** (ve diff uyuşmazlığı da TOCTOU reddi verir). Doğrudan `Command(resume="approved")` çağrılırsa `human_approval_node` ve `apply_write_node` **fail-closed `reddedildi`** döner. |
| Süreç yeniden başlatılır (`resume_pending` veya `resume_engineering_task`) | RAM'deki `ValidationGate` ve `ApprovalGate` sıfırdan boş başlar. | `_reverify_and_prompt_approval` ve `resume_engineering_task`, `has_validated_plan == False` gördüğü için onay ekranından **ÖNCE** tam güvenlik doğrulamasını (`validate_pending_write` / `_run_tester`) yeniden zorunlu çalıştırır. |
| Onay beklerken diskteki hedef dosya dışarıdan değişir | `file_ops.prepare_write` farklı `base_sha256` / `diff_text` üretir. | `_reverify_and_prompt_approval` (269-277) ve `file_ops.apply_plan` (340-351) `TOCTOU` reddi verir; kullanıcıya onay sorulmaz ve diske yazılmaz. |
| Aynı thread'de Coder retry yapıp yeni içerik üretir | Eski `(tid, old_fp)` kanıtı `_clear_pending_write(deps, tid)` -> `validation_gate.revoke_thread(tid)` ile silinir. | Yeni içerik `validate_pending_write` geçmeden yeni kanıt alamaz; eski kanıt tekrar kullanılamaz. |

### 4.6 Soru 6 — Exception, Retry, Resume, Pause ve Budget Exhaustion Yolları Nasıl Korunur?

1. **Exception Yolları (`coder_node:1128-1160, 1223-1246, 1271-1336`, `validate_write_node`, `apply_write_node:1439-1470`):**
   - Tüm `AccessDeniedError`, `TOCTOUError`, `ValueError`, LLM JSON hatası ve genel `Exception` dönüşleri `_clear_pending_write(deps, tid)` sonucunu döndürür. `validate_write_node` içinde beklenmeyen istisna olursa `pending_write=None` yapılıp fail-closed `reddedildi` / `hata` dönülür.
2. **Retry Yolları (`_evaluate_subtask:383-481`, `orchestrator_node:674-709`, `engineering_runner.py:533-608`):**
   - `ADD-01` düzeltmesi: `_evaluate_subtask:383-386` (`"reddedildi"` / `"koruma"`) artık `clear_pending=True` döner.
   - Retry'a düşen her adımda `orchestrator_node` `_clear_pending_write(deps, tid)` uygular; `is_retryable=False` (fatal altyapı veya `SANDBOX_OVERRIDE_POLICY`) durumunda retry 1. denemede kesilir ve `pending_write` temizlenir.
3. **Pause & Resume Yolları:**
   - **LangGraph `resume_pending` (`graph/workflow.py:380-401`):** `_reverify_and_prompt_approval` içinde RAM kanıtı yoksa (restart sonrası her zaman yoktur!) `confirm_with_user` öncesi tam `_validate_pending_write_central` zorunlu çalışır.
   - **Çok oturumlu `resume_multi_session_task` (`graph/workflow.py:495-567`):** Her yeni adım `self.run_task(...)` üzerinden `validate_write` düğümünden geçer; bekleyen onay adımı `self.resume_pending(...)` üzerinden yeniden doğrulanır.
   - **Phase 10 `resume_engineering_task` (`engineering_runner.py:721-824`):** SQLite `staged_changes` TOCTOU kontrolünden sonra her `WritePlan` için `self.validation_gate.has_validated_plan(plan_id, wp)` kontrol edilir. Herhangi bir plan RAM kanıtından yoksunsa (restart sonrası veya `task_plans.sqlite` kurcalanması!), `_prompt_and_apply` **ÖNCESİNDE** `self._run_tester(root, reverified_plans)` zorunlu çalıştırılır; başarısızsa `_fail_report` ile durdurulur (kullanıcıya sorulmaz!), başarılıysa `ValidationGate.record_validated_plan` kaydedilir ve `sec_checks` güncellenir. *(Not: Aynı süreç içinde pause+resume yapan `test_phase17_1_runtime_integration.py:821-915` RAM kanıtına zaten sahip olduğu için gereksiz ek sandbox çağrısı yapmaz ve `staged_calls["count"] == 2` korunur!)*
4. **Budget Exhaustion & Step Limit (`orchestrator_node:555-564, 712-737`):**
   - `step > MAX_STEPS` ve `step > budget` dallarının **her ikisinde de** koşulsuz olarak `_clear_pending_write(deps, tid)` uygulanır (`should_clear_pending` bayrağına bağlı kalmadan!). Bütçesi bitmiş görevde yarım kalmış bir `pending_write` asla onay düğümüne veya state'e taşınmaz.
5. **REPL `ask` (`from_router=True`, `main.py:115-160, 630-663`) — `ADD-07`:**
   - `from_router=True` ile gelen LLM-kaynaklı `write`/`replace` çağrılarında `_run_planned_change` içine opsiyonel `validate_llm_plan: bool = False` (`from_router` olduğunda `True`) eklenerek `validate_pending_write` kapısı çalıştırılır; böylece `ask` üzerinden prompt injection ile `.pth`, `sitecustomize.py` veya yasaklı `.py` kodu yazdırılması da kapatılır (`.txt`/`.md`/`.rst` dar doküman allowlist'i korunduğu için `test_phase3.py:108, 282` tam uyumlu kalır!).

### 4.7 Soru 7 — `pending_write` Temizliği Hangi Tek ve Merkezi Mekanizmayla Garanti Edilir?

`graph/nodes.py` içinde tek bir merkezi yardımcı fonksiyon tanımlanır:
```python
def _clear_pending_write(deps: GraphDeps, thread_id: str) -> dict[str, Any]:
    """Bekleyen yazma durumunu ve ilgili thread'in RAM doğrulama/onay kanıtlarını merkezi olarak temizler."""
    if isinstance(thread_id, str) and thread_id.strip():
        deps.validation_gate.revoke_thread(thread_id)
        deps.approval_gate.revoke_thread(thread_id)
    return {
        "pending_write": None,
        "approval_marker": None,
    }
```
Bu tek fonksiyon şu **tüm** temizlik noktalarının zorunlu çağrıcısıdır:
1. `orchestrator_node`: yeni görev başlangıcı (`607, 643`), `step > MAX_STEPS` (`564`), `retry` (`707`), `step > budget` (`735`), `should_clear_pending` (`773, 817`).
2. `coder_node`: tüm hata, `AccessDeniedError`, geçersiz JSON, eksik yol ve `action="answer"` dönüşleri (`1139, 1155, 1235, 1242, 1260, 1282, 1313, 1331`).
3. `validate_write_node`: tüm doğrulama başarısızlıkları ve istisnalar.
4. `human_approval_node`: doğrulanmamış/bozuk `pending_write` reddi.
5. `cancel_write_node`: kullanıcı iptali (`1506`).
6. `apply_write_node`: yazma tamamlandıktan, reddedildikten veya hata aldıktan sonra (`1396, 1430, 1449, 1465, 1486`).

---

## 5. P1 Remediation Design

### 5.1 P1 — `POST-3C-03`: Candidate File Validation Bypass (Allowlist-First + Denylist + Startup Immunity)

#### 5.1.1 Uzantı ve Dosya Politikası Değerlendirmesi (Allowlist vs. Denylist)
Salt denylist yaklaşımı yeni/atlanan uzantılara (ör. `.psm1`, `.hta`, `.wsf`, `.lnk`, `._pth`, uzantısız `.env`) karşı her zaman fail-open riski taşır. Bu nedenle **Allowlist-First (Varsayılan Reddet) + Explicit Denylist (Çoklu Uzantı & Başlangıç Dosyası Koruması)** hibrit modeli uygulanır:

| Dosya / Uzantı Sınıfı | İncelenen Örnekler | `run_workspace_pytest_sandbox` / `run_isolated_python_validation` | `validate_pending_write` / `EngineeringTaskRunner._run_tester` | İşlem ve Güvenlik Politikası |
|---|---|---|---|---|
| **Python Kodu (Allowlist)** | `.py` *(yasaklı ad/çoklu uzantı hariç)* | **KABUL** (AST + AppContainer sandbox'a kopyala ve çalıştır) | **KABUL** (AST + AppContainer sandbox) | `_validate_candidate_target_policy` -> `validate_python_static` -> `run_workspace_pytest_sandbox` / `run_isolated_python_validation`. |
| **MATLAB Kodu (Allowlist — Statik)** | `.m` *(çoklu yasaklı uzantı hariç)* | **KABUL** (yalnız `validate_matlab_static`; **`sandbox_dir`'e ASLA kopyalanmaz**) | **KABUL** (yalnız `validate_matlab_static`) | Python runtime/sandbox içine kesinlikle kopyalanmaz ve yürütülmez. |
| **Dar Doküman Allowlist'i** | `.md`, `.txt`, `.rst` *(yalnız tek temiz uzantı; ADS/reserved/yasaklı ara uzantı/basename yok)* | **RED** (`SANDBOX_OVERRIDE_POLICY` — Python sandbox override'ı olamaz) | **KABUL** (yalnız yol/uzantı/UTF-8/NUL doğrulaması; Python sandbox'a kopyalanmaz; **`executed_tests=False`, `appcontainer_enforced=False`**) | Meşru `README.md`, `.txt`, `.rst` güncellemeleri (`test_phase17_1_runtime_integration.py:828`, `test_phase3.py:282`) korunurken `evil.dll.txt`, `bad.pth.md`, `CON.txt`, `README.md:ads` reddedilir. |
| **Python Startup / Hook (Denylist)** | `sitecustomize.py`, `usercustomize.py`, `.pth`, `._pth`, `python313._pth` | **RED (`SANDBOX_OVERRIDE_POLICY`, `is_retryable=False`)** | **RED (`SANDBOX_OVERRIDE_POLICY`, `is_retryable=False`)** | `run_sandbox_tests=False` dahil tüm yollarda mutlak ret. |
| **Kabuk / Betik (Denylist + Varsayılan Ret)** | `.ps1`, `.psm1`, `.psd1`, `.bat`, `.cmd`, `.vbs`, `.vbe`, `.js`, `.jse`, `.wsf`, `.wsh`, `.hta` | **RED (`SANDBOX_OVERRIDE_POLICY`, `is_retryable=False`)** | **RED (`SANDBOX_OVERRIDE_POLICY`, `is_retryable=False`)** | Hem denylist hem varsayılan allowlist dışı ret. |
| **Config / Tooling (Denylist + Varsayılan Ret)** | `.toml`, `.ini`, `.cfg`, `pyproject.toml`, `pytest.ini`, `setup.cfg`, `tox.ini`, `config.json`, `.coveragerc`, `.python-version` | **RED (`SANDBOX_OVERRIDE_POLICY`, `is_retryable=False`)** | **RED (`SANDBOX_OVERRIDE_POLICY`, `is_retryable=False`)** | Hem aday yazımında ret hem workspace taramasında kopyalanmama. |
| **İkili / Yürütülebilir / Bytecode (Denylist + Varsayılan Ret)** | `.dll`, `.pyd`, `.exe`, `.com`, `.so`, `.msi`, `.scr`, `.pif`, `.pyc`, `.pyo`, `.whl`, `.lnk`, `.reg` | **RED (`SANDBOX_OVERRIDE_POLICY`, `is_retryable=False`)** | **RED (`SANDBOX_OVERRIDE_POLICY`, `is_retryable=False`)** | Çoklu uzantı dahil (`evil.dll.py`, `bad.pyd.py`, `evil.exe.txt`) ret. |
| **Diğer Tüm Uzantılar ve Uzantısız Dosyalar** | `.env`, `.sh`, `.json`, `.yaml`, `.bin`, `Makefile`, vb. | **RED (`SANDBOX_OVERRIDE_POLICY`, `is_retryable=False`)** | **RED (`SANDBOX_OVERRIDE_POLICY`, `is_retryable=False`)** | **Varsayılan-ret (fail-closed)**. Yeni bir dosya türü gerekiyorsa açık, gözden geçirilmiş dar allowlist değişikliği gerekir. |

#### 5.1.2 Merkezi Doğrulama Fonksiyonu Tasarımı (`code_validator.py`)
`code_validator.py` içine tek yetkili `_validate_candidate_target_policy(raw_target: str | Path, *, workspace_root: Path | None = None, allow_plain_docs: bool = False) -> tuple[Path, str]` fonksiyonu eklenir:
1. Boş metin, NUL veya kontrol karakteri (`ord(ch) < 32`) -> `ValueError`.
2. `".."` segmenti -> `ValueError`.
3. Sürücü öneki (`C:`) dışındaki herhangi bir `:` (NTFS ADS) -> `ValueError`.
4. `workspace_root` verilmişse: `abs_target.relative_to(ws_root)` sınırı ve mevcut ara/hedef düğümlerde Win32 `_assert_workspace_node_not_reparse` kontrolü; `workspace_root` yoksa tüm yol parçalarının (sürücü kökü hariç) `runtime_staging._validate_windows_segment` ile kontrolü (`ADD-04` düzeltmesi).
5. **Basename Denylist (NFC + casefold):** `sitecustomize.py`, `usercustomize.py`, `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`, `config.json`, `.coveragerc`, `.python-version`, `python313._pth` -> `ValueError`.
6. **Tüm Ara ve Son Uzantılar Denylist'i (`rel.suffixes`, NFC + casefold):** `.pth`, `._pth`, `.dll`, `.pyd`, `.exe`, `.com`, `.bat`, `.cmd`, `.ps1`, `.psm1`, `.psd1`, `.vbs`, `.vbe`, `.wsf`, `.hta`, `.so`, `.msi`, `.scr`, `.pif`, `.ini`, `.toml`, `.cfg`, `.pyc`, `.pyo`, `.whl`, `.lnk`, `.reg` -> `ValueError`.
7. **Allowlist:**
   - `allow_plain_docs=False`: yalnız `{".py", ".m"}` (`allow_matlab=False` ise yalnız `{".py"}`).
   - `allow_plain_docs=True`: yalnız `{".py", ".m", ".md", ".txt", ".rst"}`.
   - Diğer her şey -> `ValueError`.

**Her İki Kırık Çağırıcının Düzeltilmesi:**
- **`code_validator.validate_pending_write` (`1092-1126`):**
  1. `pending` içinde `target` ve `new_content` için sıkı `isinstance(..., str)` kontrolü yapar; geçersizse `SANDBOX_OVERRIDE_POLICY`.
  2. **EN BAŞTA** (`run_sandbox_tests=False` dahil!) `_validate_candidate_target_policy(target, workspace_root=workspace_root, allow_plain_docs=True)` çalıştırır; `ValueError` / `AppContainerAclError` -> `ValidationResult(ok=False, language="unknown", errors=[str(exc)], error_category=ValidationErrorCategory.SANDBOX_OVERRIDE_POLICY)` (`is_retryable=False`).
  3. `final_suffix == ".py"`: `run_sandbox_tests=True` ise workspace/isolated staged AppContainer sandbox; `run_sandbox_tests=False` ise `validate_python_static(content)` (artık `sitecustomize.py` ve yasaklı adlar 2. adımda çoktan reddedilmiştir!).
  4. `final_suffix == ".m"`: `validate_matlab_static(content)` (asla Python sandbox'ına kopyalanmaz).
  5. `final_suffix in {".md", ".txt", ".rst"}`: NUL bayt (`"\x00"`) kontrolü sonrası `ValidationResult(ok=True, language="text", executed_tests=False, appcontainer_enforced=False, job_object_enforced=False)`.
- **`engineering_runner.py:_run_tester` (`264-314`):**
  1. `plans` varsa **TÜM** `WritePlan`'ler (hem `has_tests=True` hem `has_tests=False` için!) önce `validate_candidate_target_policy(wp.target, workspace_root=root, allow_plain_docs=True)` ile doğrulanır. Herhangi biri ihlal ederse **derhal** `ValidationResult(ok=False, ..., error_category=ValidationErrorCategory.SANDBOX_OVERRIDE_POLICY)` dönülür (`is_retryable=False`).
  2. `final_suffix in {".py", ".m"}` olanlar `overrides` içine alınır; `.md`/`.txt`/`.rst` olanlar `overrides`'a konmaz (Python sandbox'a asla girmez).
  3. `has_tests=False` dalında (`292-313`): `.py` dosyaları `run_isolated_python_validation` ile, `.m` dosyaları `validate_matlab_static` ile doğrulanır. Eğer hiç `.py` veya `.m` yoksa (yalnızca onaylı `.md`/`.txt`/`.rst` veya `plans=None` post-apply doküman değişikliği), **`ValidationResult(ok=True, language="text", executed_tests=False, appcontainer_enforced=False, job_object_enforced=False)`** dönülür (asla sahte `executed_tests=True` dönülmez!).

#### 5.1.3 `sitecustomize.py`, `usercustomize.py`, `.pth` ve Startup/Config Dosyalarının Tüm Yürütme Yollarında Etkisiz Kaldığının 4-Katmanlı Kanıt Tasarımı

| Savunma Katmanı | Mekanizma | Dosya & Satır Kanıtı | Engellenen Saldırı Vektörü |
|---|---|---|---|
| **Katman 1: Aday Yazım & Override Politikası** | `_validate_candidate_target_policy` tüm giriş noktalarında (`validate_pending_write`, `_run_tester`, `run_workspace_pytest_sandbox`, `run_isolated_python_validation`) basename + tüm `suffixes` + allowlist uygular. | `code_validator.py:59-94, 396-440, 785-815, 1092-1126`; `engineering_runner.py:264-314` | LLM'nin `sitecustomize.py`, `usercustomize.py`, `*.pth`, `*._pth`, `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini`, `.ps1`/`.bat`/`.dll` üretip onay/sandbox'a sokması. |
| **Katman 2: Workspace Tarama & İzole Kopyalama** | `run_workspace_pytest_sandbox` mevcut diskte `sitecustomize.py`, `usercustomize.py` ve (eklenecek) `*.pth`/`*._pth` tespitinde fail-closed ret verir; `sandbox_dir`'e yalnız doğrulanmış `.py` kopyalar (`pytest.ini`/`pyproject.toml`/`setup.cfg`/`tox.ini`/`.m`/`.md` kopyalanmaz). | `code_validator.py:840-868` | Diskte önceden duran zararlı config veya startup dosyasının geçici sandbox'a sızması. |
| **Katman 3: Immutable Runtime & `-I -B -X utf8` + Sanitized Env** | `runtime_staging.py` sabit `python313._pth` yazar (`#import site` kapalı -> `site.main()` ve `.pth` işleme devre dışı!); arşiv/manifest doğrulaması wheel/embeddable içinde `sitecustomize.py`/`usercustomize.py`/ek `.pth` reddeder; runtime dizini AppContainer için yalnız `RX` (`0x001200A9`); `python.exe -I -B -X utf8` + `build_appcontainer_env` tüm `PYTHON*`/`PYTEST_*` enjeksiyonunu kapatır ve `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` zorlar. | `runtime_staging.py:79-91, 408-409, 803-829, 904-913, 985-996`; `windows_job.py:1537-1546`; `windows_appcontainer.py:93, 110, 1855-1889` | Runtime içi `.pth` / `sitecustomize.py` / `PYTHONPATH` / `PYTHONSTARTUP` / `PYTEST_ADDOPTS` / `PYTEST_PLUGINS` enjeksiyonu veya çocuk sürecin runtime'a `.pth` yazması (`WinError 5`). |
| **Katman 4: Immutable Trusted Bootstrap** | `_pytest_bootstrap.py` önce güvenilen `json` ve `pytest`'i yükler, sonra `ws_dir`/`src_dir`'i `sys.path.append` ile **sona** ekler ve `-c <runtime>/bootstrap/sandbox_pytest.ini -o addopts= -p no:cacheprovider --import-mode=importlib` geçirir. `_sandbox_runner.py` tek modülü `spec_from_file_location` ile yükler. | `runtime_staging.py:324-409` | Workspace'teki `pytest.ini`/`pyproject.toml`/`conftest`/stdlib-shadowing dosyasının pytest başlangıcını ele geçirmesi. |

---

### 5.2 P1 — `POST-3C-02`: Uncertain Process Termination ve Lease Lifecycle

#### 5.2.1 Mevcut Açığın Kesin Zinciri
`JobTerminationUncertainError` fırlatıldığında:
1. `windows_job.py:1224-1229`: `rt_acl_session.defer_revoke(...)` runtime ACL'yi korur; `1261-1269` workspace ACL/silme ve profil silmeyi erteler.
2. **İhlal 1 (`windows_job.py:1295`):** `windows_appcontainer._release_profile_lease(profile_lease)` **koşulsuz çağrılır** -> `_ACTIVE_PROFILE_LEASES` kaydı silinir (aynı `profile_name` yeniden kullanılabilir; `prune_orphaned_runtime_aces:1420` koruması zayıflar).
3. **İhlal 2 (`windows_job.py:1417, 1427-1433` ve `runtime_staging.py:1397-1410`):** `_ensure_and_acquire_runtime_lease` çıkarken `lease_cm.__exit__(None, None, None)` / `with acquire_runtime_lease` **`_ACTIVE_RUNTIME_LEASES[image_id]` sayacını 0'a düşürür ve `LockFileEx(SHARED)` kilidini bırakır** -> canlı olabilecek AppContainer süreci hâlâ runtime dosyalarını okurken eşzamanlı `prune_old_runtimes` / `prune_orphaned_runtime_aces` yarışına kapı açılır.
4. **İhlal 3 (`windows_job.py:998`):** `_run_in_job_core` `finally:` bloğunda `h_process` kapatıldığı için sonraki recovery katmanının PID yeniden kullanımı (PID reuse) riski olmadan aynı çekirdek sürecinin öldüğünü kanıtlayacak handle'ı kalmaz.

#### 5.2.2 Karantina ve Güvenli Lease Yaşam Döngüsü Tasarımı

**İlke:** Bir sürecin (ve AppContainer SID'i altındaki torunlarının) kesin öldüğü kanıtlanmadan **hiçbir** kaynak (`runtime.lock SHARED`, `_ACTIVE_RUNTIME_LEASES`, runtime RX ACL, `_ACTIVE_PROFILE_LEASES`, AppContainer profili, workspace RWX ACL, temp workspace dizini) serbest bırakılmaz veya silinmez.

1. **Zenginleştirilmiş `JobTerminationUncertainError` (`windows_job.py:46-48`):**
   - Geriye dönük uyumlu opsiyonel keyword alanları eklenir:
     `pid: int | None = None`, `retained_process_handle: int | None = None`, `appcontainer_sid: str | None = None`, `profile_name: str | None = None`, `runtime_dir: Path | None = None`, `workspace_dir: Path | None = None`, `active_processes: int | None = None`.
   - `_run_in_job_core` içinde `JobTerminationUncertainError` yükseldiğinde `h_process` handle'ı (yalnız gerçek Win32 handle ise; kapatılmadan!) `retained_process_handle` olarak istisnaya devredilir ve `_run_in_job_core` `finally:` bloğunda bu devredilen handle kapatılmaz (tekil sahiplik karantina kaydına geçer!).

2. **`runtime_staging.py` — Karantina Destekli `_RuntimeLeaseSession` (`1375-1410`):**
   - `acquire_runtime_lease(...)` imzası ve `with acquire_runtime_lease(...) as info:` dönüş tipi (`StagedRuntimeInfo`) **%100 korunur**; arka planda `_RuntimeLeaseSession` context manager sınıfı döndürür.
   - `_RuntimeLeaseSession.defer_release(*, quarantine_id: str, reason: str, pid: int | None = None, appcontainer_sid: str | None = None) -> None`:
     - `self._release_deferred = True` işaretler.
     - `__exit__` içinde `self._release_deferred is True` ise:
       - `_RuntimeFileLock.__exit__` (`UnlockFileEx` / `CloseHandle`) **ÇAĞRILMAZ** — `runtime.lock (SHARED)` OS dosya kilidi açık kalır!
       - `_ACTIVE_RUNTIME_LEASES[image_id]` **AZALTILMAZ** — in-process prune/ACL koruması aktif kalır!
       - Açık `_RuntimeFileLock`, `image_id`, `runtime_dir`, `runtime_root` bilgileri `_RUNTIME_STATE_LOCK` altında modül düzeyinde `_QUARANTINED_RUNTIME_LEASES[quarantine_id]` tablosuna taşınır.
       - `_LOGGER.error(...)` ve `exc_val.add_note(...)` kaydedilir.
   - `release_quarantined_runtime_lease(quarantine_id: str) -> bool`:
     - Yalnızca süreç ölümü doğrulandıktan sonra `reconcile_quarantined_executions()` tarafından çağrılır; `_RUNTIME_STATE_LOCK` altında kaydı çıkarır, `_ACTIVE_RUNTIME_LEASES[image_id]` sayacını azaltır ve `_RuntimeFileLock.__exit__(None, None, None)` ile `UnlockFileEx` + `CloseHandle` yapar.
   - `windows_job._ensure_and_acquire_runtime_lease` (`1400-1433`):
     - Hem fast-path (`1402`) hem stage-fallback (`1427`) yolunda `with lease_session as info:` kullanır (`ADD-03` düzeltmesi: istisna bilgisi `__exit__`'e tam aktarılır).
     - `except JobTerminationUncertainError as exc:` yakaladığında `lease_session.defer_release(quarantine_id=exc.quarantine_id, reason=str(exc), pid=exc.pid, appcontainer_sid=exc.appcontainer_sid)` çağırır ve istisnayı yeniden fırlatır!

3. **`windows_appcontainer.py` — Karantina Profil Lease Kaydı (`653-672`):**
   - Yeni `_QUARANTINED_PROFILES: dict[str, QuarantinedProfileRecord]` (`_PROFILE_LIFECYCLE_LOCK` korumalı).
   - `_quarantine_profile_lease(lease_key, *, quarantine_id, sid_str, profile_name, profile_owned, delete_profile_on_exit, runtime_dir, allowed_runtime_root, workspace_dir, owned_workspace, allowed_temp_root, pid, retained_process_handle)`:
     - **`lease_key` `_ACTIVE_PROFILE_LEASES` kümesinden ÇIKARILMAZ!** (Eşzamanlı aynı `profile_name` kullanımı reddedilir; `prune_orphaned_runtime_aces` SID'i korur.)
     - Tüm ertelenen kaynaklar (runtime ACL, workspace ACL, profil, owned/temp workspace, `retained_process_handle`) tek atomik `QuarantinedProfileRecord` altında tutulur.
   - `windows_job.py:1295`: `if termination_uncertain:` dalında `_release_profile_lease(profile_lease)` **ÇAĞRILMAZ**; bunun yerine `_quarantine_profile_lease(...)` çağrılır! `code_validator.py:625-626, 1023-1024` de ertelenen `tmp_dir` / `sandbox_dir` yolunu bu `quarantine_id`'ye (veya operatör temizlik listesine) ekler.

4. **Sonradan Sonlanma Doğrulama ve Güvenli Kurtarma (`reconcile_quarantined_executions()`):**
   - Her karantina kaydı için **iki faktörlü ölüm kanıtı** zorunludur:
     1. **Çekirdek Handle Kanıtı (PID reuse bağışık):** `retained_process_handle` mevcutsa `WaitForSingleObject(h_process, 0) == WAIT_OBJECT_0` **VE** `GetExitCodeProcess(h_process) != STILL_ACTIVE (259)`.
     2. **Torun Süreç / AppContainer SID Kanıtı:** `live_sids = windows_appcontainer.enumerate_active_appcontainer_sids()` (fail-closed!) çağrılır ve `record.sid_str.casefold() not in {s.casefold() for s in live_sids}` doğrulanır.
   - İki koşuldan herhangi biri sağlanmazsa (veya Win32 taraması hata verirse) **hiçbir kaynak serbest bırakılmaz** (kayıt karantinada kalır).
   - İki koşul da **kanıtlandığında** tam kilit sırası korunarak temizlik yürütülür:
     1. `CloseHandle(retained_process_handle)` (ebeveyn handle kapatılır).
     2. Runtime RX ACL revoke: `revoke_runtime_readonly_acl(runtime_dir, sid_str, allowed_runtime_root=..., require_active_lease=True)` *(karantinadaki `SHARED` lease hâlâ tutulduğu için `require_active_lease=True` güvenle geçer!)*.
     3. Workspace RWX ACL revoke: `revoke_workspace_acl(workspace_dir, sid_str, allowed_temp_root=...)`.
     4. Ertelenen temp workspace silme (`shutil.rmtree(..., onexc=_force_remove_readonly)`).
     5. Profil silme: `delete_appcontainer_profile(profile_name, missing_ok=True)` (yalnız `delete_profile_on_exit and profile_owned`).
     6. Profil lease serbest bırakma (`_release_profile_lease` + `_QUARANTINED_PROFILES.pop`).
     7. Son olarak runtime `SHARED` lease serbest bırakma (`release_quarantined_runtime_lease(quarantine_id)` -> `_ACTIVE_RUNTIME_LEASES` azaltma + `UnlockFileEx` + `CloseHandle`).

5. **Deadlock Analizi, Host Crash ve Operatör Müdahalesi:**
   - **Normal paralel işler bloklanmaz:** Karantinadaki `runtime.lock` **`SHARED`** moddadır; dolayısıyla aynı runtime imajını kullanan yeni sağlıklı doğrulamalar `SHARED` kilidi paylaşarak çalışmaya devam eder. Yalnızca yıkıcı `EXCLUSIVE` bakım işlemleri (`prune_old_runtimes`, `prune_orphaned_runtime_aces`, yeni sürüm `stage_runtime`) süreç ölümü kanıtlanana kadar fail-closed engellenir.
   - **Host süreç çökerse:** Windows çekirdeği tüm açık handle'ları (`h_job`, `h_process`, `runtime.lock`) otomatik kapatır; `KILL_ON_JOB_CLOSE` çocukları sonlandırır; sonraki oturumda operatör/bakım çağrısı `prune_orphaned_runtime_aces` + `prune_old_runtimes` ile yetim ACE ve dizinleri güvenle temizler.
   - **Operatör müdahalesi ne zaman gerekir?** Bir süreç çekirdek I/O kilitlenmesi/sürücü askısı nedeniyle uzun süre (ör. art arda `reconcile_quarantined_executions()` çağrıları boyunca) sonlanmazsa, `ERROR` loglarında yayınlanan `quarantine_id`, `pid`, `appcontainer_sid`, `profile_name`, `runtime_dir` ve `workspace_dir` bilgileriyle operatör süreci işletim sistemi araçlarıyla inceler, sonlandığını doğruladıktan sonra `reconcile_quarantined_executions()` veya süreç yeniden başlatımı sonrası `prune_orphaned_runtime_aces` çalıştırır.

---

### 5.3 P1 — `POST-3C-04`: Circular Import (Mimari Bağımlılık Yönü Düzeltmesi)

#### 5.3.1 Kök Neden ve Gerçek Bağımlılık Zinciri
```text
Mevcut Döngüsel Bağımlılık (HATALI):
  engineering_runner.py:21  ──► graph/nodes.py:53 (_extract_json_obj)
                                   │ (Python paket __init__ yükler)
                                   ▼
                                graph/__init__.py:4 ──► graph/workflow.py:18 ──► engineering_runner.py (ImportError!)
```

#### 5.3.2 Mimari Çözüm (Lazy Import ile Gizleme YOK — Gerçek Asiklik DAG)
`engineering_runner.py` kavramsal olarak `graph` paketine **hiç bağımlı değildir**; tek ortak nokta ham LLM çıktısından JSON nesnesi ayrıştıran 19 satırlık saf-stdlib `_extract_json_obj` (`graph/nodes.py:53-71`) yardımcısıdır.

1. **Doğru Katman Seçimi (`llm_interface.py` — Layer 0/1 Leaf Modülü):**
   - `llm_interface.py` yalnızca Python stdlib (`json`, `socket`, `urllib.*`, `abc`, `dataclasses`, `pathlib`) ithal eder; hiçbir proje içi modüle bağımlılığı yoktur ve hem `graph/nodes.py` hem `engineering_runner.py` (`model_router.py` üzerinden) zaten bu katmanın üzerindedir.
   - `extract_json_obj(raw: str) -> dict[str, Any] | None` fonksiyonu `llm_interface.py` içine taşınır (`import re` eklenir; sıfır yan etki, sıfır yeni `.py` dosyası).
2. **Bağımlılık Yönünün Düzeltilmesi:**
   - `engineering_runner.py:21`: `from graph.nodes import _extract_json_obj` **KALDIRILIR** -> yerine `from llm_interface import extract_json_obj` eklenir (`223, 358` güncellenir). `engineering_runner.py` artık `graph` paketine **sıfır bağımlılığa** sahiptir.
   - `graph/nodes.py:53-71`: `from llm_interface import extract_json_obj as _extract_json_obj` ile içe aktarılır; böylece `from graph.nodes import _extract_json_obj` kullanan tüm eski kod/testler **%100 geriye dönük uyumlu** kalır.
3. **Import Side-Effect Azaltma (`graph/__init__.py`):**
   - Döngü mimari olarak tamamen kırıldıktan sonra ek iyileştirme olarak `graph/__init__.py` içinde `AgentWorkflow` için PEP 562 `__getattr__` (ve `TYPE_CHECKING` bloğu) değerlendirilebilir; böylece `from graph.state import AgentState` veya `from graph.nodes import GraphDeps` çağrıları gereksiz yere `sqlite3`/`langgraph`/`engineering_runner` yüklemez, `from graph import AgentWorkflow` API'si ise birebir korunur.
4. **Düzeltilmiş Asiklik Bağımlılık Grafı (DAG):**
   ```text
   Layer 0/1: llm_interface.py (extract_json_obj) | file_ops.py | approval_gate.py (ApprovalGate, ValidationGate) | code_validator.py | ...
                     ▲                                                                              ▲
                     ├─────────────────────────────┐                                                │
   Layer 2:   graph/nodes.py                  engineering_runner.py ────────────────────────────────┘
                     ▲                               ▲
   Layer 3:          └────── graph/workflow.py ──────┘
                                     ▲
   Layer 4:                       main.py
   ```
   Artık `import engineering_runner`, `import graph`, `import graph.nodes`, `import graph.workflow` **herhangi bir sırada** hatasız yüklenir.

---

## 6. P2 Remediation Design

### 6.1 `POST-3C-05`: Pytest `returncode == 5` Fallback Limit Kırpması
- **Konum:** `code_validator.py:1047-1060`
- **Tasarım:**
  - `eff_limits` (satır `946`'da `WORKSPACE_PYTEST_JOB_LIMITS` tavanı ve `kill_on_close=True` + `cpu_rate_percent is not None` kurallarıyla zaten doğrulanmış!) baz alınarak izole profil için yalnız aşağı yönlü kırpılmış (`min`) `iso_limits` üretilir:
    - `timeout_sec = min(eff_limits.timeout_sec, MAX_ISOLATED_PYTHON_TIMEOUT_SEC)`
    - `max_memory_mb = min(eff_limits.max_memory_mb, ISOLATED_PYTHON_JOB_LIMITS.max_memory_mb)`
    - `max_active_processes = min(eff_limits.max_active_processes, ISOLATED_PYTHON_JOB_LIMITS.max_active_processes)`
    - `max_output_bytes = min(eff_limits.max_output_bytes, ISOLATED_PYTHON_JOB_LIMITS.max_output_bytes)`
    - `cpu_rate_percent = min(eff_limits.cpu_rate_percent, ISOLATED_PYTHON_JOB_LIMITS.cpu_rate_percent)`
    - `kill_on_close = eff_limits.kill_on_close` *(asla sessizce `False`'tan `True`'ya çevrilmez!)*
  - Ayrıca fallback çağrısı `sandbox_dir` temizlendikten sonra (veya `finally:` dışına alınan flag ile) çalıştırılarak eşzamanlı iki temp dizin tutulması önlenir.

### 6.2 `POST-3C-06`: Normal ve Zorunlu Çıkışta Torun Süreç Doğrulaması (`ActiveProcesses == 0`)
- **Konum:** `windows_job.py:191-193, 257-298, 304-485, 668-695, 878-889, 934-956`
- **Tasarım:**
  1. `JobObjectBasicAccountingInformation = 1` ve tam 48-baytlık Win32 ABI uyumlu `JOBOBJECT_BASIC_ACCOUNTING_INFORMATION` ctypes yapısı + `kernel32.QueryInformationJobObject` bağlaması (`_get_kernel32` ve `_Win32API`) eklenir.
  2. `_wait_for_job_zero_active_processes(api, h_job, *, timeout_ms: int = 5000) -> tuple[bool, int | None, int]` yardımcısı kısa uyarlanabilir aralıklarla (`10ms -> 25ms`) `ActiveProcesses == 0` olana dek sorgular.
  3. **`_terminate_and_verify_job_exit` (`668-695`):** `TerminateJobObject(h_job, 1)` sonrası **`h_job` kapatılmadan önce** hem `WaitForSingleObject(h_process, wait_ms)` + `GetExitCodeProcess != 259` hem de `_wait_for_job_zero_active_processes(api, h_job, timeout_ms=remaining_ms)` doğrulanır; sonra `CloseHandle(h_job)` yapılır. Herhangi biri başarısızsa (`active_processes != 0` dahil) `JobTerminationUncertainError` fırlatılır.
  4. **Normal Çıkış Yolu (`934-956`):** Ana `h_process` `WAIT_OBJECT_0` + `exit_code != 259` döndüğünde, `h_job` kapatılmadan önce `QueryInformationJobObject` çağrılır. `ActiveProcesses > 0` ise (veya sorgu başarısızsa) `eff_limits.kill_on_close` aktifken `TerminateJobObject` + `_wait_for_job_zero_active_processes(..., timeout_ms=5000)` ile tüm torun süreçlerin kapandığı senkron doğrulanır; hâlâ `ActiveProcesses > 0` kalırsa `JobTerminationUncertainError` fırlatılır (erken ACL/lease/workspace temizliği engellenir!).
  5. **`AssignProcessToJobObject` Hata Dalı (`878-889`):** `ok_tp = bool(api.TerminateProcess(h_process, 1))`, ardından `WaitForSingleObject(h_process, 5000)` ve `GetExitCodeProcess != STILL_ACTIVE` kontrol edilir; sonlandırma doğrulanamazsa `JobTerminationUncertainError` fırlatılır, doğrulanırsa mevcut `JobObjectError` fırlatılır.

### 6.3 `POST-3C-07`: Güvenlik Telemetrisi, Cleanup Hata Sınıflandırması ve `coder_node` Temizliği
1. **Dinamik `job_object_enforced` (`code_validator.py:240-252`, `engineering_runner.py:447, 560, 676, 746, 922-923`):**
   - `ValidationResult` içine `job_object_enforced: bool = False` eklenir ve yalnız gerçek `JobRunResult.job_enforced` üzerinden `True` yapılır.
   - `engineering_runner.py` içinde `sec_checks["job_object_enforced"]` `False` başlatılır (`447`), `_run_tester` sonucundan güncellenir (`560`), SQLite `task_planner` context'ine kaydedilir (`676`), `resume_engineering_task` içinde context'ten okunup yeniden doğrulama / post-apply sonrası güncellenir (`746, 922-923`).
2. **`code_validator.py` `finally: shutil.rmtree` `OSError` Koruması (`676-678, 1087-1089`):**
   - Modüle `logging` / `_LOGGER` eklenir; `try:` bloğu sonucu yerel `result` değişkenine atanır, `finally:` içinde `shutil.rmtree` `try/except OSError` ile sarılır.
   - Silme hatası loglanır (`_LOGGER.error(...)`); `result.ok` `True` ise fail-closed `ValidationResult(ok=False, error_category=ValidationErrorCategory.FATAL_CLEANUP_ERROR, ...)` dönülür; `result.ok` zaten `False` ise birincil hata korunur, cleanup hatası `errors` listesine eklenir ve birincil kategori retryable kullanıcı hatasıysa `FATAL_CLEANUP_ERROR`'a yükseltilerek kilitli dizin sızıntısında retry durdurulur.
3. **`coder_node` Hata Yolları (`graph/nodes.py:1139-1336`):**
   - P0'da tanımlanan tek merkezi `_clear_pending_write(deps, tid)` mekanizmasıyla tam kapatılır.

### 6.4 `POST-3C-08`: Defense-in-Depth İyileştirmeleri
1. **`_FORBIDDEN_PY_MODULES` Genişletmesi (`code_validator.py:96-122`):**
   - Eklenen düşük-seviye kaçış modülleri: **`_winapi`, `nt`, `_io`, `msvcrt`, `marshal`, `_imp`, `site`, `sysconfig`, `zipimport`, `faulthandler`, `signal`, `mmap`, `tempfile`, `sys`**.
   - Mevcut Phase 4–10 testlerinde aday kod içinde `import sys` kullanımı **0** olarak doğrulanmıştır; yine de AST'nin yalnızca ön-filtre olduğu, asıl OS izolasyon sınırının AppContainer + Job Object olduğu mimari belgede açıkça korunur.
2. **Düşük Seviye `run_in_appcontainer_job` `kill_on_close=False` Engeli (`windows_job.py:1122`):**
   - `if runtime_dir is not None and not eff_limits.kill_on_close: raise JobObjectError(...)` eklenir (tüm mevcut testlerde `kill_on_close=False` kullanımı 0'dır; kırılma riski yoktur).
3. **Ek Savunma Derinliği (`ADD-05`):**
   - `code_validator.py:825`: `if dname.casefold() in _IGNORED_WORKSPACE_DIRS:` ile Windows case-insensitive dizin dışlama tutarlılığı sağlanır.

---

## 7. Security Architecture After Remediation

İyileştirme sonrası mimari, istenen **12 mimari ve güvenlik ilkesinin tamamını** yapısal olarak korur:

```text
[Kullanıcı / REPL / CLI / Multi-Session]
   │
   ├─► AgentWorkflow (Single-Agent & Multi-Agent — AYNI GÜVENLİK SINIRI)
   │      orchestrator ──► (research / math) ──► coder (WritePlan -> pending_write)
   │                                               │
   │                    [Multi-Agent: orchestrator._evaluate_subtask -> _validate_pending_write_central]
   │                                               │ (retryable: retry + _clear_pending_write)
   │                                               │ (non-retryable / fail: _clear_pending_write -> assistant)
   │                                               ▼
   │                            ╔══════════════════════════════════════╗
   │                            ║   validate_write (TEK YAPISAL KAPI)  ║
   │                            ║  _validate_pending_write_central()   ║
   │                            ║  1. Allowlist-first + Denylist       ║
   │                            ║  2. AST / MATLAB Statik              ║
   │                            ║  3. Staged AppContainer + Job Object ║
   │                            ║  4. OK -> ValidationGate (RAM Proof) ║
   │                            ║  5. FAIL -> _clear_pending_write()   ║
   │                            ╚══════════════════╦═══════════════════╝
   │                                               │ (TEK GELEN KENAR)
   │                                               ▼
   │                            ╔══════════════════════════════════════╗
   │                            ║  human_approval + _reverify_and_...  ║
   │                            ║  1. Disk TOCTOU + Schema Check       ║
   │                            ║  2. RAM ValidationGate Proof Check   ║
   │                            ║     (Restart/Resume -> Zorunlu Reval)║
   │                            ║  3. confirm_with_user() -> "evet"    ║
   │                            ║  4. ApprovalGate (RAM User Ticket)   ║
   │                            ╚══════════════════╦═══════════════════╝
   │                                               ▼
   │                            ╔══════════════════════════════════════╗
   │                            ║       apply_write_node               ║
   │                            ║  1. approval_marker == "approved"    ║
   │                            ║  2. ValidationGate.consume (FP)      ║
   │                            ║  3. ApprovalGate.consume (AYNI FP)   ║
   │                            ║  4. file_ops.apply_plan (TOCTOU)     ║
   │                            ║  5. _clear_pending_write()           ║
   │                            ╚══════════════════════════════════════╝
   │
   └─► Staged Execution Kernel (windows_job.py + windows_appcontainer.py + runtime_staging.py)
          Lock Sırası (DEĞİŞMEZ):
            runtime.lock (SH / EX) -> runtime_acl.lock (EX) -> _RUNTIME_STATE_LOCK -> _PROFILE_LIFECYCLE_LOCK
          Execution:
            lpApplicationName=python.exe | -I -B -X utf8 | immutable bootstrap/ | CapabilityCount=0
            Runtime RX (0x001200A9) != Workspace RWX (0x001301FF) | KILL_ON_JOB_CLOSE=True
          Exit Verification:
            Normal & Timeout -> WaitForSingleObject + GetExitCodeProcess != 259 + ActiveProcesses == 0
            Belirsizse -> JobTerminationUncertainError -> QUARANTINE (runtime.lock SH + profile_lease + ACLs + workspace TUTULUR)
            Ölüm 2-Faktörlü Kanıtlanınca -> reconcile_quarantined_executions() deterministik temizler.
```

### 12 Güvenlik İlkesi Uyum Doğrulaması
1. **Fail-closed:** Tüm doğrulama, kilit, reparse, termination, cleanup ve checkpoint hataları reddeder; `PRODUCTION_RUNTIME_SPEC` `None` kalır.
2. **Least privilege:** `CapabilityCount=0`, Low IL, runtime `RX` (`0x001200A9`), workspace `RWX` (`0x001301FF`), `HANDLE_LIST` 3 stdio handle.
3. **Immutable trusted bootstrap:** `bootstrap/_sandbox_runner.py`, `_pytest_bootstrap.py`, `sandbox_pytest.ini`, `python313._pth` manifest SHA-256 ile sabit ve `RX`.
4. **Host Python fallback olmaması:** `code_validator.py` ve orkestratörlerde sıfır `sys.executable`/`.venv`/`subprocess`/`run_in_job_object`.
5. **Gerçek AppContainer ve Job Object zorunluluğu:** Tüm güvenilmeyen Python yürütmeleri `run_staged_python_in_appcontainer` + `kill_on_close=True` + `ActiveProcesses == 0` zorlar.
6. **Runtime hash doğrulaması:** Kilit öncesi artifact/manifest SHA-256 kontrolü + `hmac.compare_digest` + tamper'da sıfır otomatik restage.
7. **Güvenli runtime lease lifecycle:** `JobTerminationUncertainError` anında `SHARED` runtime lease ve `profile_lease` karantinada tutulur; iki faktörlü ölüm kanıtıyla bırakılır.
8. **Workspace/runtime ayrımı:** Her türlü ACL yazımından önce `assert_workspace_runtime_separated` + Win32 reparse kontrolü.
9. **Merkezi `pending_write` validation:** Tek `_validate_pending_write_central` + tek `validate_write` graf kapısı + tek `_clear_pending_write`.
10. **Validation ile apply arasında içerik bütünlüğü:** `compute_plan_fingerprint` üzerine bağlı RAM-only `ValidationGate` kanıtı + `apply_write_node` tüketimi.
11. **Kullanıcı onayı ve security validation ayrılığı:** `ApprovalGate` (kullanıcı iradesi) ve `ValidationGate` (otomatik güvenlik kanıtı) tamamen ayrık iki RAM kapısıdır; biri diğerini üretemez.
12. **Bütün graph yollarında aynı güvenlik sınırı:** Single-agent, multi-agent, debug, multi-session, pause/resume ve `EngineeringTaskRunner` aynı kurallara tabidir.

---

## 8. File-by-File Change Plan

> **Not:** Bu aşamada hiçbir dosya değiştirilmemiştir. Aşağıdaki tablo onay sonrası yapılacak en küçük güvenli değişiklik kapsamını tanımlar.

| Dosya | Etkilenen Fonksiyonlar / Satırlar | Minimal Değişiklik Kapsamı | İlgili Bulgu |
|---|---|---|---|
| `approval_gate.py` | `ApprovalGate` (`40-84`), yeni `ValidationProof`, yeni `ValidationGate` | `ApprovalGate.revoke_thread(thread_id)` ekle (`repr` ve mevcut API değişmez). Ayrı RAM-only `ValidationGate` (`record_validated_plan`, `has_validated_plan`, `consume_validated_plan`, `revoke_thread`) ekle; `compute_plan_fingerprint` kullan, `not result.ok` için `ValueError` fırlat. | `POST-3C-01` |
| `llm_interface.py` | Yeni `extract_json_obj` (`~60` civarı) | `import re` + `extract_json_obj(raw: str) -> dict[str, Any] | None` saf-stdlib yardımcısını ekle. | `POST-3C-04` |
| `graph/nodes.py` | Import (`16-26`), `GraphDeps` (`36-50`), `_extract_json_obj` (`53-71`), `_evaluate_subtask` (`372-484`), `orchestrator_node` (`545-819`), `coder_node` (`1105-1364`), yeni `validate_write_node`, `human_approval_node` (`1366-1378`), `apply_write_node` (`1380-1491`), `cancel_write_node` (`1493-1510`), `make_nodes` (`1614-1623`) | `GraphDeps.validation_gate: ValidationGate = field(default_factory=ValidationGate)` ekle. `_extract_json_obj` `llm_interface`'ten re-export et. Merkezi `_clear_pending_write`, `_resolve_validation_workspace`, `_build_write_plan_from_pending`, `_validate_pending_write_central` ekle. `_evaluate_subtask:386` `clear_pending=True` yap. `orchestrator_node` onay yönünü `"validate_write"` yap, `MAX_STEPS` ve `budget` dallarında `_clear_pending_write` uygula. `coder_node` tüm hata/non-write dönüşlerinde `_clear_pending_write` uygula. `validate_write_node` ekle. `human_approval_node` RAM `ValidationGate` doğrulaması yoksa `interrupt` yapmadan `write_status="reddedildi"` + log dönsün. `apply_write_node` hem `ValidationGate.consume_validated_plan` hem `ApprovalGate.consume_for_plan` zorlasın ve çıkışta `_clear_pending_write` uygulasın. | `POST-3C-01`, `POST-3C-04`, `POST-3C-07`, `ADD-01`, `ADD-06` |
| `graph/workflow.py` | Routing (`46-64`), `AgentWorkflow.__init__` (`69-118`), `_build_graph` (`120-178`), `_reverify_and_prompt_approval` (`232-300`), `_get_engineering_runner` (`569-582`) | `_route_after_coder` `"human_approval"` yerine `"validate_write"` dönsün. `_route_after_validate_write` ekle. `_route_after_approval` `write_status == "reddedildi"` ise `cancel_write` yerine `"assistant"`/`"end"` dönsün. `_build_graph` içinde `human_approval`'a yalnız `validate_write`'tan kenar bağla. `AgentWorkflow.__init__` `validation_gate: ValidationGate | None = None` ekle, `GraphDeps` ve `EngineeringTaskRunner`'a aktar. `_reverify_and_prompt_approval` içinde `confirm_with_user` ÖNCESİNDE `ValidationGate` kontrolü + (yoksa) zorunlu `_validate_pending_write_central` çalıştır; redde `confirm_with_user` çağırma. | `POST-3C-01`, `ADD-02` |
| `graph/__init__.py` | `1-6` | (İsteğe bağlı side-effect azaltma) `AgentWorkflow` için PEP 562 `__getattr__` ile gereksiz erken `workflow` yüklemesini önle (`from graph import AgentWorkflow` %100 korunur). | `POST-3C-04` |
| `code_validator.py` | Sabitler (`59-122`), `ValidationResult` (`240-264`), `_validate_sandbox_rel_path` (`396-440`), `run_isolated_python_validation` (`552-679`), `run_workspace_pytest_sandbox` (`681-1090`), `validate_pending_write` (`1092-1126`) | `logging`/`_LOGGER` ekle. `_FORBIDDEN_SANDBOX_BASENAMES`/`_FORBIDDEN_SANDBOX_SUFFIXES` genişlet (`._pth`, `.psm1`, `.psd1`, `.hta`, `.wsf`, `.whl`, `.lnk`, `.reg`, `python313._pth`), `_ALLOWED_PLAIN_DOC_SUFFIXES = frozenset({".md", ".txt", ".rst"})` tanımla. Merkezi `validate_candidate_target_policy` ekle ve `validate_pending_write` başına (her uzantı & `run_sandbox_tests=False` dahil) koy. `ValidationResult.job_object_enforced: bool = False` ekle ve `proc.job_enforced` aktar. `returncode == 5` fallback `job_limits`'ini `ISOLATED_PYTHON_JOB_LIMITS` tavanına aşağı yönlü kırp. `finally: shutil.rmtree` `OSError` yakalayıp logla ve `FATAL_CLEANUP_ERROR` döndür. `_FORBIDDEN_PY_MODULES` kümesini genişlet (`sys`, `_winapi`, `nt`, `_io`, `msvcrt`, `marshal`, `_imp`, `site`, `sysconfig`, `zipimport`, `faulthandler`, `signal`, `mmap`, `tempfile`). `825` `dname.casefold()` ve diskte `.pth`/`._pth` kontrolü ekle. | `POST-3C-03`, `POST-3C-05`, `POST-3C-07`, `POST-3C-08`, `ADD-04`, `ADD-05` |
| `engineering_runner.py` | Import (`11-29`), `__init__` (`113-140`), `_run_tester` (`264-314`), `run_engineering_task` (`442-678`), `resume_engineering_task` (`721-824`), `_prompt_and_apply` (`825-983`) | `from graph.nodes import _extract_json_obj` -> `from llm_interface import extract_json_obj`. `validation_gate: ValidationGate | None = None` ekle. `_run_tester` başında tüm `plans` için `validate_candidate_target_policy(..., allow_plain_docs=True)` zorla; `has_tests=False` yalnız doküman yolunda `executed_tests=False` dön. `sec_checks["job_object_enforced"]` `False` başlat, gerçek sonuçtan güncelle ve context'e kaydet. `run_engineering_task` başarılı `_run_tester` sonrası `ValidationGate.record_validated_plan` kaydet. `resume_engineering_task` RAM kanıtı yoksa `_prompt_and_apply` öncesi `_run_tester` zorunlu yeniden çalıştır. `_prompt_and_apply` içinde `apply_plan` öncesi `ValidationGate.consume_validated_plan` + `ApprovalGate.consume_for_plan` birlikte zorla. | `POST-3C-01`, `POST-3C-03`, `POST-3C-04`, `POST-3C-07`, `ADD-02` |
| `runtime_staging.py` | `_QUARANTINED_RUNTIME_LEASES` (`~191`), `acquire_runtime_lease` (`1375-1410`), yeni `_RuntimeLeaseSession` & `release_quarantined_runtime_lease` | `acquire_runtime_lease` `_RuntimeLeaseSession` döndürsün (geriye dönük `StagedRuntimeInfo` yield korunur). `defer_release(...)` `runtime.lock (SHARED)` ve `_ACTIVE_RUNTIME_LEASES[image_id]` korumasını bırakmadan karantinaya alsın. `release_quarantined_runtime_lease` kontrollü serbest bırakma sağlasın. | `POST-3C-02` |
| `windows_appcontainer.py` | `_QUARANTINED_PROFILES` (`~127`), `_acquire_profile_lease`/`_release_profile_lease` (`653-672`), yeni `_quarantine_profile_lease` & `QuarantinedProfileRecord`, `prune_orphaned_runtime_aces` (`1419-1427`) | Karantina profil kaydı ve `_ACTIVE_PROFILE_LEASES` tutma mekanizması ekle; `reconcile_quarantined_executions` (veya `windows_job`'da birleşik recovery fonksiyonu) için temiz veri erişimi ve salt-okunur durum sorgusu (`list_quarantined_profiles`) sağla. | `POST-3C-02` |
| `windows_job.py` | `JobTerminationUncertainError` (`46-48`), Win32 sabit/struct/API (`191-485`), `_terminate_and_verify_job_exit` (`668-695`), `_run_in_job_core` (`698-1001`), `run_in_appcontainer_job` (`1091-1305`), `_ensure_and_acquire_runtime_lease` (`1358-1434`), yeni `reconcile_quarantined_executions` | `JobTerminationUncertainError` alanlarını genişlet. `QueryInformationJobObject` + `JOBOBJECT_BASIC_ACCOUNTING_INFORMATION` + `_wait_for_job_zero_active_processes` ekle; hem normal çıkışta hem `_terminate_and_verify_job_exit`'te `ActiveProcesses == 0` doğrula; `AssignProcessToJobObject` hata dalında `TerminateProcess` + exit doğrulaması yap. `run_in_appcontainer_job`: `runtime_dir` ile `kill_on_close=False` reddet; `termination_uncertain=True` iken `_release_profile_lease` yerine `_quarantine_profile_lease` çağır ve `retained_process_handle` devret. `_ensure_and_acquire_runtime_lease`: `JobTerminationUncertainError` anında `lease_session.defer_release(...)` çağır ve `__exit__` istisna aktarımını düzelt. `reconcile_quarantined_executions()` iki faktörlü ölüm kanıtıyla tam recovery uygulasın. | `POST-3C-02`, `POST-3C-06`, `POST-3C-08`, `ADD-03` |
| `main.py` | `_run_planned_change` (`115-160`), `_execute_tokens` (`242-265`) | `from_router=True` (`ask`) ile gelen LLM `write`/`replace` planları için `confirm_with_user` öncesi `validate_pending_write` çalıştır (`.txt`/`.md`/`.rst` dar allowlist korunduğu için Phase 3 uyumu bozulmaz; `.pth`/`sitecustomize.py`/zararlı `.py` reddedilir). | `ADD-07` (`POST-3C-01`/`03` savunma derinliği) |
| Test Dosyaları | `tests/test_phase4_langgraph.py`, `tests/test_phase5_security_audit.py`, `tests/test_phase9_engineering_agent.py`, `tests/test_phase17_1_job_object.py`, `tests/test_phase17_1_appcontainer_process.py`, `tests/test_phase17_1_runtime_integration.py` | Mevcut tek-ajan Phase 4/5/9 testlerine Phase 6–10 modeli deterministik test stub'ı (sıfır üretim fallback'i) + mock Win32 fabrikalarına `QueryInformationJobObject` eklenmesi; Bölüm 9'daki tüm yeni güvenlik/entegrasyon/gerçek Windows testlerinin eklenmesi. | Tümü |

---

## 9. Test Matrix

> **Kesin Kanıt Ayrımı Kuralı:** Mock/monkeypatch testleri yalnızca sözleşme, hata enjeksiyonu ve graf akışı kanıtıdır; **asla gerçek Windows OS / AppContainer / CPython izolasyonu kanıtı olarak sınıflandırılmaz.** Gerçek CPython 3.13.15 artifact testleri çevrimdışı bundle pinlenene kadar açıkça `SKIPPED` kalır.

### 9.1 9-Kategorili Kapsamlı Test Matrisi

| # | Test Kategorisi | Hedef Dosya | Kapsanan Bulgular & Zorunlu Senaryolar | Gerçek OS İzolasyon Kanıtı mı? |
|---|---|---|---|---|
| **1** | **Unit Tests** | `tests/test_phase17_1_runtime_integration.py` | `ValidationGate` (başarısız `ValidationResult` reddi, tek-kullanımlık consume, thread izolasyonu, `repr` gizliliği, `revoke_thread`); `validate_candidate_target_policy` tüm 12+ uzantı (`.pth`, `._pth`, `.ps1`, `.bat`, `.cmd`, `.toml`, `.ini`, `.cfg`, `.dll`, `.pyd`, `.exe`, `.py`, `.m`, `.md`, `.txt`, `.rst`, bilinmeyen/uzantısız); `validate_pending_write` (`run_sandbox_tests=True/False`); `JOBOBJECT_BASIC_ACCOUNTING_INFORMATION` 48-bayt ABI doğrulaması; `POST-3C-05` `returncode==5` `job_limits` kırpma; `POST-3C-07` `shutil.rmtree` `OSError` -> `FATAL_CLEANUP_ERROR` + `job_object_enforced=False` başlangıç; `POST-3C-08` yeni `_FORBIDDEN_PY_MODULES` ve `run_in_appcontainer_job(runtime_dir=..., kill_on_close=False)` reddi; `POST-3C-04` taze alt süreçte `python -c "import engineering_runner"` ve ters sıra import testleri. | Hayır (Sözleşme & Birim) |
| **2** | **Graph Integration Tests** | `tests/test_phase17_1_runtime_integration.py`, `tests/test_phase4_langgraph.py`, `tests/test_phase9_engineering_agent.py` | Tek-ajan (`collaboration_mode=False`) `coder -> validate_write -> human_approval -> apply_write` tam akışı; çoklu-ajan (`collaboration_mode=True`) `coder -> orchestrator -> validate_write -> human_approval -> apply_write` tek güvenlik sınırı ve çift sandbox çalışmama doğrulaması; `resume_multi_session_task` tek adımlı coder doğrulaması; `resume_pending` restart sonrası zorunlu yeniden doğrulama; `resume_engineering_task` restart sonrası zorunlu `_run_tester`; `budget` aşımı, `MAX_STEPS` ve çoklu-coder hata yollarında merkezi `pending_write=None` temizliği. | Hayır (Graf & Orkestrasyon) |
| **3** | **Security Negative Tests** | `tests/test_phase17_1_runtime_integration.py`, `tests/test_phase5_security_audit.py` | **Zorunlu 14 senaryodan:** (1) Single-agent `import subprocess` + kullanıcı `"evet"` -> reddedilir, dosya oluşmaz; (2) Multi-agent `import subprocess` + kullanıcı `"evet"` -> reddedilir; (3) Malicious `.pth` (`evil.pth`, `evil.py.pth`, `evil._pth`) hem tek-ajan hem çoklu-ajan hem `EngineeringTaskRunner` (`has_tests=False/True`) -> `SANDBOX_OVERRIDE_POLICY`; (4) `sitecustomize.py` / `usercustomize.py` (`run_sandbox_tests=True` ve `False`) -> reddedilir; (5) Validation sonrası `update_state` ile `pending_write` değişikliği -> `human_approval_node` & `apply_write_node` `reddedildi`, dosya yazılmaz; (6) Resume sonrası RAM kanıt kaybı + SQLite tamper (`checkpoints.sqlite` & `task_plans.sqlite`) -> onay sorulmadan reddedilir; (7) `ApprovalGate` bileti varken `ValidationGate` kanıtı olmadan doğrudan `apply_write_node` çağrısı -> reddedilir; (8) `ask` (`from_router=True`) ile `.pth` / `sitecustomize.py` / `import subprocess` yazım girişimi -> reddedilir; (9) `checkpoints.sqlite` ham baytlarında ne `ApprovalGate._process_secret` ne `ValidationGate._process_secret` ne de proof token bulunur. | Hayır (Negatif Güvenlik Sözleşmesi) |
| **4** | **Regression Tests** | `tests/test_phase1..10*.py`, `tests/test_phase17_1_*.py` | Tüm Phase 1–10 çevrimdışı testleri (`test_phase3` `.txt` `write`/`ask`, `test_phase4` `.m` MATLAB + TOCTOU + restart, `test_phase5` `ApprovalGate` `repr` + cross-thread, `test_phase6..10` retry/review/checkpoint/CLI, `test_phase17_1_*` 113 test) sıfır `FAILED` ile geçer; `from graph.nodes import _extract_json_obj` ve `from graph import AgentWorkflow` geriye dönük uyumlu çalışır. | Karma (Mevcut Real + Unit) |
| **5** | **Concurrent Execution Tests** | `tests/test_phase17_1_runtime_integration.py`, `tests/test_phase17_1_runtime_acl.py` | Karantinadaki `SHARED` runtime lease tutulurken: (a) başka bir sağlıklı iş parçacığı/süreç aynı runtime üzerinde `SHARED` lease alarak **bloklanmadan** çalışır; (b) eşzamanlı `prune_old_runtimes` ve `prune_orphaned_runtime_aces` **fail-closed reddedilir**; (c) aynı `profile_name` isteyen eşzamanlı çağrı `_ACTIVE_PROFILE_LEASES` nedeniyle reddedilir; (d) `ValidationGate` üzerinde eşzamanlı 8-thread `consume_validated_plan` yalnız 1 kez `True` döner. | Evet (Gerçek `LockFileEx` / Multi-Process) |
| **6** | **Process Crash / Termination Tests** | `tests/test_phase17_1_runtime_integration.py`, `tests/test_phase17_1_job_object.py` | (a) Mock: `TerminateJobObject==0`, `WaitForSingleObject==WAIT_TIMEOUT`, `GetExitCodeProcess==STILL_ACTIVE`, `ActiveProcesses > 0`, `AssignProcessToJobObject` + `TerminateProcess==0` -> `JobTerminationUncertainError` + `_ACTIVE_RUNTIME_LEASES > 0` + `runtime.lock` tutuluyor + `_ACTIVE_PROFILE_LEASES` tutuluyor + ACL/profil/workspace silinmedi; ardından süreç ölümü simüle edilip `reconcile_quarantined_executions()` çağrılınca tüm kaynaklar sırayla temizleniyor. (b) Mock: ACL revoke hatası (`AppContainerAclError`) ana istisnayı gizlemiyor ve `FATAL_CLEANUP_ERROR` üretiyor. (c) Gerçek Windows: Parent `TerminateProcess` crash -> `KILL_ON_JOB_CLOSE` AppContainer çocuğunu kapatır, `LockFileEx` otomatik serbest kalır, `prune_orphaned_runtime_aces` yetim ACE'yi temizler. | Mock kısmı Hayır; Parent crash & child-alive kısmı **Evet (Gerçek Win32)** |
| **7** | **Real Windows API Tests** | `tests/test_phase17_1_job_object.py`, `tests/test_phase17_1_runtime_integration.py` | Gerçek Win32 `QueryInformationJobObject(JobObjectBasicAccountingInformation)`: ana süreç hızla çıkarken stdout/stderr'i kapatılmış uzun ömürlü torun süreç (`sleep 20`) doğuran gerçek süreç -> `kill_on_close=True` normal çıkışta torunun `TerminateJobObject` + `ActiveProcesses == 0` ile senkron öldürüldüğü `psutil.pid_exists(grandchild_pid) is False` ile kanıtlanır! Gerçek `LockFileEx` iki-süreçli `quarantine` vs `prune_old_runtimes` yarışı testi. | **Evet (Gerçek Windows Kernel / NTFS)** |
| **8** | **Real AppContainer Tests** | `tests/test_phase17_1_runtime_integration.py`, `tests/test_phase17_1_runtime_acl.py` | Gerçek AppContainer (`CapabilityCount=0`, Low IL) altında torun süreç doğurup çıkan ebeveyn süreci; karantina sonrası canlı AppContainer SID varken `reconcile_quarantined_executions()`'ın kaynak bırakmaması, AppContainer kapandıktan sonra tüm RX ACL + workspace ACL + profil + lease + temp dizinin temizlendiğinin gerçek DACL/SID sorgusuyla kanıtı. | **Evet (Gerçek Windows AppContainer)** |
| **9** | **Real CPython Runtime Tests** | `tests/test_phase17_1_runtime_integration.py` | Gerçek CPython 3.13.15 + 6 wheel ile: `-I -B -X utf8` altında zararlı `.pth`, `sitecustomize.py`, `pyproject.toml`, `pytest.ini` etkisizliği; `pytest returncode == 5` fallback'inin gerçek `WORKSPACE_PYTEST_JOB_LIMITS` ile çalışması; `tests/conftest.py` pozitif + host `.venv` izolasyonu. **(Artifact pinlenene kadar açıkça `SKIPPED` kalır — Production Gate PG-06..PG-14 kapsamı.)** | **Evet (Production Gate — Pinli CPython gerekli)** |

### 9.2 İstenen 14 Özel Senaryo Kapsam Kontrolü
1. Single-agent validation bypass -> Kategori 2, 3 (`POST-3C-01`)
2. Multi-agent validation bypass -> Kategori 2, 3 (`POST-3C-01`)
3. Malicious `.pth` dosyası -> Kategori 1, 3, 9 (`POST-3C-03`)
4. `sitecustomize.py` -> Kategori 1, 3, 9 (`POST-3C-03`)
5. Validation sonrası `pending_write` değişikliği -> Kategori 2, 3 (`POST-3C-01`)
6. Resume sonrası validation kaybı -> Kategori 2, 3 (`POST-3C-01`, `ADD-02`)
7. Process termination belirsizliği -> Kategori 6, 8 (`POST-3C-02`)
8. Runtime lease erken release -> Kategori 5, 6, 7 (`POST-3C-02`)
9. ACL revoke hatası -> Kategori 6 (`POST-3C-02`, `POST-3C-07`)
10. Parent process crash -> Kategori 6, 8 (`POST-3C-02`, `AUD-3C-01`)
11. Child process yaşamaya devam etmesi -> Kategori 6, 7, 8 (`POST-3C-06`)
12. Concurrent runtime prune -> Kategori 5, 7 (`POST-3C-02`, `REV-3C-03`)
13. Circular import -> Kategori 1, 4 (`POST-3C-04`)
14. Pytest exit code 5 -> Kategori 1, 9 (`POST-3C-05`)

---

## 10. Regression Risk Analysis

Kaynak kod ve tüm mevcut 235 çevrimdışı test incelenerek her değişiklik için gerçek regresyon riskleri ve kesin önlemleri belirlendi:

| Risk ID | Etkilenen Mevcut Kod / Testler | Risk Seviyesi | Beklenen Etki | Kesin Önlem / Uyarlama |
|---|---|---|---|---|
| **REG-01** | `tests/test_phase4_langgraph.py:68, 119, 170`, `tests/test_phase5_security_audit.py:304, 479`, `tests/test_phase9_engineering_agent.py:282` | **Yüksek (Beklenen — `POST-3C-01` belirtisi)** | Bu 6 test tek-ajan `.py` yazımı yaptığı için `PRODUCTION_RUNTIME_SPEC=None` fail-closed durumunda artık `validate_write` kapısına takılır (önceden yalnız `POST-3C-01` açığı sayesinde geçiyorlardı). Ayrıca `test_phase5_security_audit.py:483` içindeki `os.system('calc')` artık `human_approval`'dan önce AST'ye takılır. | Phase 6–10'daki gibi yalnız test dosyası içinde sıfır-fallback deterministik `_stub_staged_sandbox` eklenir. `test_phase5_security_audit.py:479` ikiye ayrılır: (a) geçerli kodla prompt injection + `"evet --force"` onayı atlayamaz, (b) `os.system('calc')` tek-ajan modda onay ekranına hiç ulaşmadan reddedilir. |
| **REG-02** | `tests/test_phase4_langgraph.py:119-167` (`test_tampered_pending_write_fields_invalidate_canonical_fingerprint`) | **Orta** | `update_state` sonrası `Command(resume="approved")` çalıştığında `human_approval_node` güvenlik reddi verirse `cancel_write` üzerinden `"iptal"` dönerse testin `assert res["write_status"] == "reddedildi"` beklentisi kırılır. | `human_approval_node` güvenlik reddi için `write_status="reddedildi"` + `deps.logger.log(..., "reddedildi", ...)` yazar ve `_route_after_approval` bu durumda `cancel_write` yerine `"end"`/`"assistant"` yoluna yönlendirir. |
| **REG-03** | `tests/test_phase5_security_audit.py:68-148` (`ApprovalGate` birim testleri) | **Orta** | `ApprovalGate.repr` (`"ApprovalGate(pending_grants=0)"`) veya `grant_for_plan` imzası değişirse kırılır; `nodes["apply_write"](fake_state)` testinde `approval_marker="rejected"` iken `gate.has_grant` `True` kalmalıdır. | `ValidationGate` ayrı sınıf yapılır (`ApprovalGate` API ve `repr` değişmez). `apply_write_node` önce `approval_marker != "approved"` kontrolü yapar (hiçbir fişi tüketmeden döner). |
| **REG-04** | `tests/test_phase17_1_runtime_integration.py:821-915` (`BP-3C-02` pause/resume testi) | **Orta** | Aynı `runner` örneğinde pause+resume sırasında `resume_engineering_task` gereksiz ekstra `_run_tester` çağırırsa `assert staged_calls["count"] == 2` (`914`) kırılır. | `resume_engineering_task` yalnız `ValidationGate` RAM kanıtı eksikse (restart / tamper) `_run_tester` yeniden çalıştırır; aynı süreçte doğrulanmış plan için 2 çağrı korunur. |
| **REG-05** | `tests/test_phase17_1_job_object.py:423-468`, `tests/test_phase17_1_appcontainer_process.py:51-135`, `tests/test_phase17_1_runtime_integration.py:170-229` | **Orta** | `POST-3C-06` ile `_run_in_job_core` ve `AssignProcessToJobObject` hata yolunda `QueryInformationJobObject`, `WaitForSingleObject` ve `GetExitCodeProcess` çağrılacağı için bu 3 mock Win32 fabrikasında ilgili metotlar yapılandırılmamışsa `MagicMock` nesnesi `int(...)` veya `ActiveProcesses` kontrolünde hata verir. | Üç test fabrikasına `QueryInformationJobObject` (`ActiveProcesses=0`, `return 1`) ve `_fake_api_factory`'ye `WaitForSingleObject=WAIT_OBJECT_0` / `GetExitCodeProcess=1 (code=1)` varsayılanı eklenir. |
| **REG-06** | `tests/test_phase3.py:108, 282` (`ask` -> `.txt`) ve `tests/test_phase17_1_runtime_integration.py:828` (`README.md`) | **Düşük** | `.txt`/`.md`/`.rst` dosyaları varsayılan-ret politikasında unutulursa meşru doküman testleri kırılır. | `_ALLOWED_PLAIN_DOC_SUFFIXES = frozenset({".md", ".txt", ".rst"})` dar allowlist'i yalnızca `validate_pending_write` ve `EngineeringTaskRunner` (Python sandbox dışı) için açıktır; çoklu yasaklı uzantılar ve ADS yine reddedilir. |
| **REG-07** | `tests/test_phase17_1_runtime_integration.py:534-617` (`test_mock_stage1_stage2_uncertain_termination_*`) | **Düşük** | `POST-3C-02` sonrası belirsiz termination testi karantinada `runtime.lock` ve `profile_lease` bırakacağı için test `finally:` bloğu açık karantinayı temizlemezse sonraki testler aynı process'teki `_ACTIVE_RUNTIME_LEASES` artığından etkilenebilir. | Test bitiminde `reconcile_quarantined_executions()` (veya karantina temizleme fixture'ı) çağrılır ve karantina yaşam döngüsünün tamamı (tutma -> ölüm doğrulama -> serbest bırakma) test edilir. |
| **REG-08** | `code_validator.py` `_FORBIDDEN_PY_MODULES` içine `sys` eklenmesi (`POST-3C-08`) | **Düşük** | Mevcut testlerde aday kodda `import sys` yoktur (0 eşleşme); ancak gelecekte meşru bir kullanıcı kodu `import sys; sys.maxsize` kullanırsa AST reddedebilir. | Gerekirse `sys` için AST reddi belgelenir; OS güvenliği her zaman AppContainer + Job Object üzerine kuruludur. |

---

## 11. Implementation Order

Bağımlılık sırasına göre **P0 -> P1 -> P2** şeklinde 6 atomik, doğrulanabilir ve geri alınabilir aşama tanımlanmıştır. **Bir aşamanın tüm kabul kriterleri ve testleri geçmeden sonraki aşamaya geçilmez.**

### Aşama 1 (P1-Önkoşul / Temiz Import) veya P0 Önceliği Notu
P0 (`POST-3C-01`) **ilk** uygulanır; `POST-3C-04` (circular import) P0 testlerinin `engineering_runner` import etmesini kolaylaştırsa da mevcut sıralı importla P0 bağımsız uygulanabilir, bu nedenle görev kuralına birebir uyarak **Önce P0, sonra P1, ardından P2** sırası izlenir:

---

### Stage R1 (P0) — `POST-3C-01`: `ValidationGate`, Merkezi `validate_write` Kapısı ve Tek `pending_write` Temizliği
- **Amaç:** Tek-ajan, çoklu-ajan, pause/resume ve `EngineeringTaskRunner` yollarında kullanıcı onayından tamamen ayrık, kriptografik parmak izine bağlı zorunlu güvenlik doğrulamasını kurmak.
- **Etkilenen Dosyalar:** `approval_gate.py`, `graph/nodes.py`, `graph/workflow.py`, `engineering_runner.py`, `main.py`, `tests/test_phase4_langgraph.py`, `tests/test_phase5_security_audit.py`, `tests/test_phase9_engineering_agent.py`, `tests/test_phase17_1_runtime_integration.py`.
- **Fonksiyonlar:** `ApprovalGate.revoke_thread`, `ValidationProof`, `ValidationGate.*`, `_clear_pending_write`, `_resolve_validation_workspace`, `_build_write_plan_from_pending`, `_validate_pending_write_central`, `_evaluate_subtask`, `orchestrator_node`, `coder_node`, `validate_write_node`, `human_approval_node`, `apply_write_node`, `cancel_write_node`, `_route_after_coder`, `_route_after_validate_write`, `_route_after_approval`, `AgentWorkflow._build_graph`, `AgentWorkflow._reverify_and_prompt_approval`, `EngineeringTaskRunner.resume_engineering_task`, `EngineeringTaskRunner._prompt_and_apply`, `AssistantREPL._run_planned_change`.
- **Değişiklik Kapsamı:** Bölüm 4 ve Bölüm 8'deki P0 değişiklikleri.
- **Güvenlik Gerekçesi:** NO-GO blokerini (`POST-3C-01`) ve `ADD-01/02/06/07` boşluklarını kapatır; kullanıcı onayının güvenlik doğrulaması yerine geçmesini imkânsız kılar.
- **Testler:** Single-agent bypass negatif testi, multi-agent bypass negatif testi, validation sonrası `update_state` tamper testi, restart/resume RAM kanıt kaybı + SQLite tamper testi, `ValidationGate` olmadan `apply_write_node` reddi, `checkpoints.sqlite` gizlilik testi, `test_phase3/4/5/6/7/8/9/10` + `test_phase17_1_runtime_integration.py`.
- **Regression Riskleri:** `REG-01`, `REG-02`, `REG-03`, `REG-04`.
- **Kabul Kriterleri:** `human_approval` düğümüne `validate_write` dışında gelen kenar = 0; tek-ajan `import subprocess` + `"evet"` dosyayı yazamaz (`exists() is False`); tüm Phase 3–10 ve 17.1 testleri `0 FAILED`.
- **Geri Dönüş Planı:** Yalnız R1 değişiklikleri 5 kaynak + 4 test dosyasıyla sınırlıdır; Stage R1 bağımsız doğrulama başarısız olursa `git checkout -- <R1 dosyaları>` (kullanıcı onayıyla) veya ters patch ile R0 durumuna dönülebilir (R2..R6 başlamadığı için yan etki yok).

---

### Stage R2 (P1) — `POST-3C-03`: Merkezi Allowlist-First / Denylist Dosya Politikası
- **Amaç:** `.py`/`.m`/dar doküman allowlist'i dışındaki tüm uzantıları (`.pth`, `._pth`, `.ps1`, `.bat`, `.cmd`, `.toml`, `.ini`, `.cfg`, `.dll`, `.pyd`, `.exe` vb.) ve `sitecustomize.py`/`usercustomize.py` başlangıç dosyalarını tüm doğrulama yollarında fail-closed reddetmek.
- **Etkilenen Dosyalar:** `code_validator.py`, `engineering_runner.py`, `tests/test_phase17_1_runtime_integration.py`.
- **Fonksiyonlar:** `validate_candidate_target_policy`, `_validate_sandbox_rel_path`, `validate_pending_write`, `run_workspace_pytest_sandbox`, `EngineeringTaskRunner._run_tester`.
- **Değişiklik Kapsamı:** Bölüm 5.1 ve `ADD-04/05`.
- **Güvenlik Gerekçesi:** `POST-3C-03` (`REV-3C-02` atlaması) ve `has_tests=False` yolundaki sahte `executed_tests=True` kapanır.
- **Testler:** Tüm 12+ uzantı için `validate_pending_write` (`run_sandbox_tests=True/False`) ve `EngineeringTaskRunner._run_tester` (`has_tests=True/False`) negatif testleri; `.m` Python sandbox'ına kopyalanmama testi; `.md`/`.txt`/`.rst` pozitif (`executed_tests=False`) ve çoklu-uzantı (`evil.dll.txt`, `bad.pth.md`) negatif testleri; diskte `.pth` reddi testi.
- **Regression Riskleri:** `REG-06`.
- **Kabul Kriterleri:** Yasaklı/bilinmeyen hiçbir uzantı `ok=True` dönemez; `.m` asla `sandbox_dir`'e kopyalanmaz; tüm testler `0 FAILED`.
- **Geri Dönüş Planı:** `code_validator.py` ve `engineering_runner.py:_run_tester` değişiklikleri kendi içinde izoledir; R1'i etkilemeden geri alınabilir.

---

### Stage R3 (P1) — `POST-3C-02`: Uncertain Process Termination Karantinası ve Lease Yaşam Döngüsü
- **Amaç:** `JobTerminationUncertainError` anında `SHARED` runtime lease, `profile_lease`, ACL'ler, profil ve temp workspace'in erken serbest bırakılmasını engellemek; iki faktörlü ölüm doğrulamalı `reconcile_quarantined_executions()` recovery akışını kurmak.
- **Etkilenen Dosyalar:** `runtime_staging.py`, `windows_appcontainer.py`, `windows_job.py`, `code_validator.py`, `tests/test_phase17_1_runtime_integration.py`, `tests/test_phase17_1_runtime_staging.py`, `tests/test_phase17_1_runtime_acl.py`.
- **Fonksiyonlar:** `_RuntimeLeaseSession`, `acquire_runtime_lease`, `release_quarantined_runtime_lease`, `_quarantine_profile_lease`, `list_quarantined_profiles`, `JobTerminationUncertainError`, `_run_in_job_core`, `run_in_appcontainer_job`, `_ensure_and_acquire_runtime_lease`, `reconcile_quarantined_executions`.
- **Değişiklik Kapsamı:** Bölüm 5.2 ve `ADD-03`.
- **Güvenlik Gerekçesi:** Canlı olabilecek AppContainer süreci varken `prune_old_runtimes` / `prune_orphaned_runtime_aces` / `profile_name` yeniden kullanım yarışlarını tamamen kapatır; lock sırasını (`runtime.lock -> runtime_acl.lock -> _RUNTIME_STATE_LOCK -> _PROFILE_LIFECYCLE_LOCK`) korur.
- **Testler:** Mock belirsiz termination sonrası `_ACTIVE_RUNTIME_LEASES > 0`, `runtime.lock` tutulu, `_ACTIVE_PROFILE_LEASES` tutulu doğrulaması; eşzamanlı `SHARED` okuyucu geçerken `prune_old_runtimes` & `prune_orphaned_runtime_aces` & aynı `profile_name` reddi; gerçek Windows AppContainer canlı süreç varken `reconcile_quarantined_executions()` bırakmaması ve süreç bitince tüm ACL/profil/workspace/lease'in temizlenmesi; parent crash kurtarma regresyonu.
- **Regression Riskleri:** `REG-07` ve 3A/3B kilit sırası regresyonu.
- **Kabul Kriterleri:** Belirsiz termination'da 0 erken lease/ACL/profil/workspace bırakma; 2-faktörlü ölüm kanıtı sonrası 0 handle/ACE/lease sızıntısı; 3A (`33+1s`) + 3B (`14`) + 3C tümü `PASSED`.
- **Geri Dönüş Planı:** Karantina kayıtları yalnızca `JobTerminationUncertainError` yolunda devreye girer; normal çalışma yolu değişmediği için izole biçimde geri alınabilir.

---

### Stage R4 (P1) — `POST-3C-04`: Circular Import Mimari Kırılımı
- **Amaç:** `engineering_runner.py` -> `graph.nodes` -> `graph.__init__` -> `graph.workflow` -> `engineering_runner` döngüsünü kökünden kırarak asiklik DAG kurmak.
- **Etkilenen Dosyalar:** `llm_interface.py`, `graph/nodes.py`, `engineering_runner.py`, `graph/__init__.py` (opsiyonel PEP 562), `tests/test_phase17_1_runtime_integration.py`.
- **Fonksiyonlar:** `llm_interface.extract_json_obj`, `graph.nodes._extract_json_obj` (alias), `engineering_runner._parse_and_prepare_plans`, `engineering_runner._run_reviewer`.
- **Değişiklik Kapsamı:** Bölüm 5.3.
- **Güvenlik Gerekçesi:** Bağımsız CLI/denetim/test araçlarının `import engineering_runner` sırasında çökmesini (güvenilirlik/DoS) ortadan kaldırır.
- **Testler:** Taze alt süreçlerde (`subprocess.run([sys.executable, "-c", ...])`) `import engineering_runner`, `import graph`, `import graph.nodes`, `import graph.workflow` ve `from graph.nodes import _extract_json_obj` tüm sıralamalarla `exit=0`.
- **Regression Riskleri:** Çok düşük (tüm eski import adları korunur).
- **Kabul Kriterleri:** Tüm import sıralamaları `exit=0`; `engineering_runner.py` AST'inde `graph` importu = 0.
- **Geri Dönüş Planı:** 3 küçük import/fonksiyon satırıdır; tek adımda geri alınabilir.

---

### Stage R5 (P2) — `POST-3C-05` & `POST-3C-06`: Pytest RC=5 Limit Kırpması ve Torun Süreç Doğrulaması
- **Amaç:** `returncode == 5` fallback'inin sahte `FATAL_JOB_PROCESS` vermesini gidermek ve normal/zorunlu çıkışta `ActiveProcesses == 0` torun-süreç kapanışını senkron doğrulamak.
- **Etkilenen Dosyalar:** `code_validator.py`, `windows_job.py`, `tests/test_phase17_1_job_object.py`, `tests/test_phase17_1_appcontainer_process.py`, `tests/test_phase17_1_runtime_integration.py`.
- **Fonksiyonlar:** `run_workspace_pytest_sandbox`, `JOBOBJECT_BASIC_ACCOUNTING_INFORMATION`, `_get_kernel32`, `_Win32API.QueryInformationJobObject`, `_wait_for_job_zero_active_processes`, `_terminate_and_verify_job_exit`, `_run_in_job_core`.
- **Değişiklik Kapsamı:** Bölüm 6.1 ve Bölüm 6.2.
- **Güvenlik Gerekçesi:** Normal çıkışta stdout'u kapalı yaşayan torun süreçlerin ACL/workspace temizliğiyle yarışmasını kapatır; `AssignProcessToJobObject` hatasında belirsiz sonlandırmayı `JobTerminationUncertainError`'a bağlar.
- **Testler:** `returncode == 5` + `WORKSPACE_PYTEST_JOB_LIMITS` birim testi (`max_memory_mb=256` kırpılmış); mock `ActiveProcesses > 0` -> `JobTerminationUncertainError`; mock `AssignProcessToJobObject` + `TerminateProcess == 0` -> `JobTerminationUncertainError`; **gerçek Windows** ana süreç çıkarken torun doğuran test (`psutil.pid_exists(child) is False`).
- **Regression Riskleri:** `REG-05`.
- **Kabul Kriterleri:** Gerçek Windows torun testi + tüm Phase 17.1A/2B/3C testleri `0 FAILED`; handle sızıntısı testi (`test_win_real_no_handle_or_resource_leaks`) `PASSED`.
- **Geri Dönüş Planı:** `QueryInformationJobObject` ve `returncode==5` kırpması izoledir; R1–R4'ü bozmadan geri alınabilir.

---

### Stage R6 (P2) — `POST-3C-07` & `POST-3C-08`: Güvenlik Telemetrisi, Cleanup Sınıflandırması, Savunma Derinliği & Final Re-Audit Hazırlığı
- **Amaç:** `job_object_enforced` telemetrisini gerçeğe bağlamak, `code_validator` `shutil.rmtree` `OSError` hatalarını `FATAL_CLEANUP_ERROR` olarak sınıflandırmak, `_FORBIDDEN_PY_MODULES` ve `run_in_appcontainer_job(runtime_dir=..., kill_on_close=False)` savunma derinliğini tamamlamak.
- **Etkilenen Dosyalar:** `code_validator.py`, `engineering_runner.py`, `windows_job.py`, `tests/test_phase17_1_runtime_integration.py`, `tests/test_phase9_5_audit.py`.
- **Fonksiyonlar:** `ValidationResult`, `run_isolated_python_validation`, `run_workspace_pytest_sandbox`, `validate_python_static`, `EngineeringTaskRunner.run_engineering_task`, `resume_engineering_task`, `_prompt_and_apply`, `run_in_appcontainer_job`.
- **Değişiklik Kapsamı:** Bölüm 6.3 ve Bölüm 6.4.
- **Güvenlik Gerekçesi:** Denetim telemetrisinin doğruluğunu garanti eder, işlenmemiş cleanup çökmelerini fail-closed kategoriye çevirir ve AST/API sınırlarında savunma derinliğini artırır.
- **Testler:** `job_object_enforced` `False -> True -> False` telemetri testi; `shutil.rmtree` `OSError` -> `FATAL_CLEANUP_ERROR` testi; `import sys`/`_winapi`/`nt`/`_io`/`msvcrt`/`marshal` AST reddi; `run_in_appcontainer_job(runtime_dir=..., kill_on_close=False)` reddi; tüm depo tam çevrimdışı regresyonu (`pytest -p no:cacheprovider -m "not live"`).
- **Regression Riskleri:** `REG-08`.
- **Kabul Kriterleri:** Tam çevrimdışı regresyon `0 FAILED`; `git diff --check` exit code `0`; sıfır host Python fallback; `PRODUCTION_RUNTIME_SPEC` tüm hash alanları `None`; post-remediation bağımsız re-audit'e hazır.
- **Geri Dönüş Planı:** R6 değişiklikleri düşük seviyeli genişletmelerdir; R1–R5'ten bağımsız geri alınabilir.

---

## 12. Acceptance Criteria

3C Remediation aşamasının **Post-Remediation Independent Re-Audit (`GO`)** kapısına sunulabilmesi için aşağıdaki tüm kriterlerin eksiksiz kanıtlanması zorunludur:

1. **AC-01 (`POST-3C-01`):** `collaboration_mode=False` tek-ajan yolunda `import subprocess`, `sitecustomize.py` ve `PRODUCTION_RUNTIME_SPEC=None` durumlarının tamamı kullanıcı `"evet"` dese dahi `validate_write` aşamasında engellenir; dosya diske yazılmaz.
2. **AC-02 (Graf Topolojisi):** `graph/workflow.py` derlenmiş grafında `human_approval` düğümüne `validate_write` dışında hiçbir düğümden kenar bulunmaz.
3. **AC-03 (Bütünlük & Ayrılık):** `ValidationGate` ve `ApprovalGate` ayrı iki RAM kapısıdır; `pending_write` alanlarından biri validation sonrası değiştirildiğinde veya `resume_pending` / `resume_engineering_task` restart sonrası çalıştığında doğrulanmamış içerik reddedilir; `checkpoints.sqlite` içinde hiçbir süreç sırrı veya fiş/token bulunmaz.
4. **AC-04 (`POST-3C-03`):** `.pth`, `._pth`, `.ps1`, `.bat`, `.cmd`, `.toml`, `.ini`, `.cfg`, `.dll`, `.pyd`, `.exe`, `sitecustomize.py`, `usercustomize.py`, `pyproject.toml`, `pytest.ini`, `setup.cfg` ve bilinmeyen uzantılar tüm giriş noktalarında (`validate_pending_write` `run_sandbox_tests=True/False`, `EngineeringTaskRunner._run_tester` `has_tests=True/False`, `run_workspace_pytest_sandbox`, `run_isolated_python_validation`) `SANDBOX_OVERRIDE_POLICY` (`is_retryable=False`) ile reddedilir.
5. **AC-05 (`POST-3C-02`):** `JobTerminationUncertainError` durumunda `runtime.lock (SHARED)`, `_ACTIVE_RUNTIME_LEASES`, `_ACTIVE_PROFILE_LEASES`, runtime RX ACL, workspace RWX ACL, AppContainer profili ve temp workspace korunur; eşzamanlı `prune_old_runtimes` / `prune_orphaned_runtime_aces` / aynı `profile_name` reddedilir; süreç ölümü 2 faktörle kanıtlandığında `reconcile_quarantined_executions()` tüm kaynakları sıfır sızıntıyla temizler.
6. **AC-06 (`POST-3C-04`):** `python -c "import engineering_runner"` ve tüm import sıralamaları `exit=0` ile çalışır; `engineering_runner.py` içinde `graph` importu = 0; `from graph.nodes import _extract_json_obj` uyumlu kalır.
7. **AC-07 (`POST-3C-05..08`):** `returncode == 5` fallback `WORKSPACE_PYTEST_JOB_LIMITS` ile çalışır; normal/zorunlu çıkışta `ActiveProcesses == 0` doğrulanır (gerçek Windows torun testi geçer); `sec_checks["job_object_enforced"]` dinamik ve dürüsttür; `shutil.rmtree` `OSError` -> `FATAL_CLEANUP_ERROR`; `_FORBIDDEN_PY_MODULES` ve `run_in_appcontainer_job(runtime_dir=..., kill_on_close=False)` reddi kanıtlanır.
8. **AC-08 (Sıfır Fallback & Kilit Sırası):** Üretim kodunda `code_validator.py`/orkestratörlerde sıfır `sys.executable`/`.venv`/`subprocess`/`run_in_job_object`; kilit sırası `runtime.lock -> runtime_acl.lock -> _RUNTIME_STATE_LOCK -> _PROFILE_LIFECYCLE_LOCK` korunur.
9. **AC-09 (Test & Git Hijyeni):** Tam çevrimdışı test paketi `0 FAILED` (gerçek CPython testleri artifact yoksa dürüstçe `SKIPPED`); `git diff --check` exit code `0`.

---

## 13. Production Gate Dependencies

Bu remediation planı tamamlanıp bağımsız post-remediation re-audit **`GO`** verse dahi, sistemin **üretimde (production) kullanılabilmesi** ayrı ve bağımsız olan **15 maddelik Production Gate (`PG-01..PG-15`, `PHASE17_1B_3C_IMPLEMENTATION_CHECKLIST.md §3`)** kapanışına bağlıdır:

| Kapı Grubu | Maddeler | Mevcut Durum | Remediation Sonrası Durum | Kapanış Koşulu |
|---|---|---|---|---|
| **Artifact Temini & Kriptografik Pinleme** | `PG-01` .. `PG-05` | `0/5` (`PRODUCTION_RUNTIME_SPEC` tüm SHA-256 alanları `None`) | **Değişmez (`0/5` — fail-closed korunur)** | Resmi CPython 3.13.15 embeddable (amd64) + 6 pure-Python wheel GPG/Sigstore/SHA-256 doğrulaması ve kanonik `pinned_manifest_sha256` sabitlenmesi. |
| **Canlı CPython Staging & Smoke** | `PG-06`, `PG-07` | `0/2` (`SKIPPED`) | `0/2` (`SKIPPED`) | Gerçek bundle ile `stage_runtime` + `python.exe -I -B -X utf8` (`utf8_mode==1`, `dont_write_bytecode is True`, `__pycache__` yok). |
| **Canlı AppContainer Python & Pytest İzolasyonu** | `PG-08` .. `PG-12` | `0/5` (`SKIPPED`) | `0/5` (`SKIPPED`) | Gerçek AppContainer (`CapabilityCount=0`, Low IL) içinde staged Python/pytest, `runtime_dir`/`bootstrap` `WinError 5`, workspace RWX, host `.venv` sızıntısızlığı, sonsuz döngü + torun süreç sonlandırma. |
| **Canlı Çöküş & Yetim ACE Kurtarma** | `PG-13`, `PG-14` | `0/2` *(PowerShell ile doğrulandı, gerçek CPython ile henüz doğrulanmadı)* | `0/2` *(Python ile PG'de doğrulanacak)* | Canlı CPython üzerinde parent `TerminateProcess` -> `KILL_ON_JOB_CLOSE` + `LockFileEx` serbest kalma + `prune_orphaned_runtime_aces`. |
| **Bağımsız Final Production Audit** | `PG-15` | `0/1` (`NOT READY`) | `0/1` (`NOT READY`) | PG-01..PG-14 sonrası bağımsız final üretim güvenlik denetimi **`GO`**. |

---

## 14. Remaining Risks

Remediation (R1–R6) tamamlandığında dahi açık kalacak ve bilinçli olarak yönetilmesi gereken artık riskler:

1. **Pinlenmemiş CPython 3.13.15 Production Artifact'ları (`PG-01..PG-15`):** Gerçek CPython 3.13.15 embeddable + 6 wheel canlı AppContainer içinde henüz çalıştırılmamıştır; üretim varsayılanı fail-closed (`FATAL_RUNTIME_INTEGRITY`) olarak kalacaktır.
2. **Non-Admin Windows 11 Home Same-User TOCTOU Sınırı:** Host kullanıcı yetkisine sahip harici bir zararlı süreç, doğrulama sonrasında `%LOCALAPPDATA%` altındaki runtime dizinine veya `checkpoints.sqlite`/`task_plans.sqlite` dosyalarına erişebilir. (AppContainer çocuk süreci NTFS `RX` ACL nedeniyle yazamaz; SQLite müdahalesi ise RAM-only `ValidationGate` + `ApprovalGate` sayesinde restart sonrası yeniden doğrulama ve disk TOCTOU ile yakalanır.)
3. **Çekirdek Modunda Askıda Kalan Süreçlerde Karantina Kalıcılığı:** `JobTerminationUncertainError` durumunda bir alt süreç sürücü/AV I/O kilidinde süresiz takılı kalırsa karantinadaki `SHARED` lease ve profil, operatör/sistem müdahalesine dek yıkıcı `prune_old_runtimes` / `prune_orphaned_runtime_aces` işlemlerini bloke eder (bilinçli fail-closed tasarım tercihi).
4. **Doğrudan Kullanıcı `write`/`replace` Komutları (`main.py`):** Kullanıcının REPL'de manuel olarak yazdığı `write <dosya> <içerik>` (LLM kaynaklı `ask` DEĞİL) kasıtlı olarak kullanıcının doğrudan dosya düzenleme aracıdır; `FileOperations` (izinli dizin, korumalı yol, 1 MB, UTF-8, TOCTOU, `"evet"` onayı) ile korunur, ancak kullanıcı bilinçli olarak `.txt`/`.ini` yazabilir. LLM kaynaklı `ask` (`from_router=True`) ise Stage R1/R2 ile `validate_pending_write` kapısına bağlanır.
5. **`enable_code_sandbox=False` Geliştirici Bayrağı (`AgentWorkflow` / `GraphDeps`):** Varsayılan `True`'dur; `False` verilse dahi artık dosya/uzantı politikası ve AST/MATLAB statik denetimi atlanamaz, ancak üretim yapılandırmasında `enable_code_sandbox=True` zorunlu tutulmalıdır.
6. **Commit'lenmemiş Büyük Çalışma Ağacı:** Branch `phase17.1-job-object` üzerinde 3A/3B/3C değişiklikleri (`13 M` + untracked) henüz commit edilmemiştir; remediation ve re-audit `GO` sonrasında kontrollü commit disiplini uygulanmalıdır.
7. **Eksik `Kişisel AI Ajanı.md` Belgesi:** Bu belge depoda bulunmadığından, içinde proje-özel ek güvenlik/otonomi gereksinimleri varsa implementasyon öncesi kullanıcı tarafından gözden geçirilmelidir.

---

## 15. Final Recommendation

### Nihai Plan Kararı: **`READY FOR IMPLEMENTATION`**

**Gerekçe:**
- Bağımsız denetimdeki tüm 8 bulgu (`POST-3C-01` .. `POST-3C-08`) ve kaynak koddan ek saptanan 7 bağlantılı boşluk (`ADD-01` .. `ADD-07`) satır düzeyinde yeniden doğrulanmıştır.
- P0 (`POST-3C-01`), P1 (`POST-3C-03`, `POST-3C-02`, `POST-3C-04`) ve P2 (`POST-3C-05` .. `POST-3C-08`) için en küçük, mimari açıdan temiz, kilit sırası uyumlu ve geriye dönük test riskleri hesaplanmış çözümler tasarlanmıştır.
- Tüm 9 test kategorisi (Mock != Gerçek Windows ayrımıyla) ve 6 sıralı uygulama aşaması (`Stage R1` .. `Stage R6`) net kabul kriterleri ve geri dönüş planlarıyla tanımlanmıştır.

> **DURDURMA KURALI:** Bu aşamada hiçbir kod veya test değişikliği yapılmamıştır. **Kullanıcı bu planı (`PHASE17_1B_3C_REMEDIATION_PLAN.md`) inceleyip açıkça onaylamadan (`Stage R1` başlatma izni vermeden) hiçbir implementasyona başlanmayacaktır.** (`Kişisel AI Ajanı.md` dosyası mevcut olmadığı için, ek proje kısıtları varsa onay öncesi paylaşılması önerilir.)

---

## 16. Git Durumu ve Doğrulama Kaydı

### Başlangıç Git Durumu
- **Branch (`git branch --show-current`):** `phase17.1-job-object`
- **HEAD (`git rev-parse HEAD`):** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194` (Beklenen HEAD ile birebir eşleşti)
- **`git diff --check`:** Exit code `0` (yalnız mevcut LF/CRLF uyarıları)
- **`git status --short`:** `13 M` (`code_validator.py`, `engineering_runner.py`, `graph/nodes.py`, `graph/workflow.py`, `windows_appcontainer.py`, `windows_job.py`, 7 test dosyası) + `26 ??` (`runtime_staging.py`, 3 `test_phase17_1_runtime_*.py`, 22 `PHASE17_1B_*.md`).

### Bitiş Git Durumu
*(Bu rapor dosyası yazıldıktan hemen sonra alınan son Git çıktılarıyla doğrulandı.)*
- **Branch:** `phase17.1-job-object` (değişmedi)
- **HEAD:** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194` (değişmedi; commit/push/reset/stash/checkout yok)
- **`git diff --check`:** Exit code `0`
- **Oluşturulan Tek Dosya:** `M:\LocalAI\agent_system\PHASE17_1B_3C_REMEDIATION_PLAN.md` (`??` sayısı `26` -> `27`)
- **Değiştirilmeyen Dosyalar:** Tüm üretim kaynak dosyaları, tüm test dosyaları ve tüm önceki 22 `PHASE17_1B_*.md` belgesi birebir korundu (`13 M` değişmedi).

### Doğrulanan Testler (Salt-Okunur)
1. **Tam Çevrimdışı Test Paketi (`M:\LocalAI\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -m "not live" -q`):** `235 passed, 6 skipped, 6 deselected in 60.84s` (`0 FAILED`).
2. **Bağımsız Salt-Okunur Bulgu Reprodüksiyonları (`%TEMP%` / bellek içi):**
   - `POST-3C-01`: `collab=False, write_status='başarılı', exists=True` (doğrulandı)
   - `POST-3C-03`: `.pth`, `.ps1`, `.bat`, `.cmd`, `.dll`, `.pyd`, `.exe`, `pyproject.toml`, `pytest.ini`, `setup.cfg` ve `sitecustomize.py` (`run_sandbox_tests=False`) -> `ok=True` (doğrulandı)
   - `POST-3C-04`: `python -c "import engineering_runner"` -> `ImportError` (`exit=1`, doğrulandı)
   - `POST-3C-05`: `returncode=5` + `WORKSPACE_PYTEST_JOB_LIMITS` -> `fatal_job_process` (`512 > 256`, doğrulandı)
   - `POST-3C-08`: `validate_python_static` `sys`, `_winapi`, `nt`, `_io`, `msvcrt`, `marshal` -> `ok=True` (doğrulandı)

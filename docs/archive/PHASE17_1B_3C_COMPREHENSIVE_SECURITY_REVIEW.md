# Phase 17.1B-3C — Comprehensive Security Review

**Tarih:** 2026-12-02  
**Depo:** `M:\LocalAI\agent_system`  
**Branch / Başlangıç HEAD:** `phase17.1-job-object` / `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`  
**Belge Rolü:** Phase 17.1B-3C uygulama öncesi kapsamlı güvenlik değerlendirmesi (`PHASE17_1B_3C_FINAL_IMPLEMENTATION_DESIGN.md` ve `PHASE17_1B_3C_IMPLEMENTATION_CHECKLIST.md` ile tam uyumlu 3'lü nihai mühendislik setinin 1. belgesi).  
**Kısıt Uyumu:** Kaynak kod, test dosyaları, mevcut raporlar ve Git durumu değiştirilmemiştir; 3C implementasyonuna başlanmamıştır; gerçek CPython hash'i tahmin edilmemiştir.

---

## 1. Önceki Denetim ve Raporların Bağımsız Değerlendirmesi

Görevin 2. bölümünde belirtilen **9 belgenin tamamı** depoda mevcuttur ve mevcut kaynak kodla doğrudan karşılaştırılarak incelenmiştir (hiçbir belge eksik değildir ve başka belgeyle ikame edilmemiştir):

| # | Belge | Satır | Önceki Karar | Bağımsız Doğrulama ve Kod Karşılaştırması |
|---|---|---|---|---|
| 1 | `PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md` | 416 | Rev 3 Tasarım | Temel tehdit modeli (13 vektör), düz embeddable kök, 6 pinned wheel, `-I -B -X utf8`, `RX 0x001200A9` ve `--import-mode=importlib` kararları kaynak kodda 3A/3B ile tutarlıdır. |
| 2 | `PHASE17_1B_3A_FINAL_INDEPENDENT_REVIEW.md` | 171 | `CONDITIONAL GO` | `VER-3A-01..03` 3A sertleştirmesinde kapatılmıştır; `VER-3A-04` (gerçek CPython 3.13.15 artifact pinleme) **hâlâ açık Production Gate kalemidir**. |
| 3 | `PHASE17_1B_3A_FINAL_HARDENING_REPORT.md` | 85 | `GO` (3B için) | `runtime_staging.py:408-443, 1132-1149, 1436-1461` doğrulandı (`check_ancestors=True`, reparse-safe `.staging_*` temizliği, aktif imaj varlık kontrolü mevcut). |
| 4 | `PHASE17_1B_3B_FINAL_VERIFICATION.md` | 256 | `CONDITIONAL GO` | Önceki hatalı *"git status temiz"* ifadesini düzeltmiştir; çalışma ağacının `2 M` + untracked 3A/3B dosyalarını taşıdığı gerçektir. |
| 5 | `PHASE17_1B_3B_FINAL_GATE_CLOSURE.md` | 165 | `GO` (3C için) | İki gerçek OS süreçli `multiprocessing.spawn` prune yarışı testi (`tests/test_phase17_1_runtime_acl.py`) eklenmiş; ancak `PRODUCTION_RUNTIME_SPEC` `None` hash ve commit'siz çalışma ağacı riski sürmektedir. |
| 6 | `PHASE17_1B_3C_INTEGRATION_PLAN.md` | 224 | İncelemeye sunuldu | **Eksik kapsam saptandı:** Yalnızca kök `*.py` tarandığı için `graph/nodes.py:17, 436-455` ve `graph/workflow.py:565-577` çağırıcıları kaçırılmış; `kill_on_close=False`, ön-ACL ayrımı, `candidate_overrides` ve `stage_runtime` kilit çekişmesi eksik kalmıştır. |
| 7 | `PHASE17_1B_3C_INDEPENDENT_SECURITY_AUDIT.md` | 201 | `CONDITIONAL GO` | `AUD-3C-01..07` (`3 HIGH, 2 MEDIUM, 1 LOW, 1 INFO`) doğru tespit edilmiştir; ancak bu denetim de kök `*.py` taraması nedeniyle `graph/nodes.py` çağırıcısını ve `engineering_runner.py:690-697, 868-920` ikinci `sec_checks` / post-apply noktalarını kaçırmıştır. |
| 8 | `PHASE17_1B_3C_SECURITY_REMEDIATION_PLAN.md` | 334 | İncelemeye sunuldu | `AUD-3C-01..07` için doğru iyileştirme çerçevesi çizmiştir; ancak `REV-3C-01..04` netleştirmeleri, `graph/nodes.py` entegrasyonu ve `ValidationErrorCategory` tip ayrımı henüz işlenmemiştir. |
| 9 | `PHASE17_1B_3C_REMEDIATION_PLAN_REVIEW.md` | 124 | `GO` (`0H, 3M, 1L`) | `REV-3C-01..04` bulgularını doğru tespit etmiştir. **Kritik uyarı:** Bu `GO` kararı yalnızca 3C tasarımını iyileştirmeye geçiş içindir; 3C kodunun bittiği veya production runtime'ın hazır olduğu anlamına **kesinlikle gelmez**. |

---

## 2. Mevcut Kaynak Kodun Gerçek Durumu (Satır Kanıtlı)

Önceki raporların iddiaları otomatik kabul edilmeden tüm hedef modüller ve depo geneli (alt dizinler dahil) kaynak koddan yeniden doğrulandı:

1. **`code_validator.py` (`571` satır):**
   - `run_isolated_python_validation` (`206-281`): Hâlâ `run_in_job_object([sys.executable, "-I", str(runner_path), str(cand_path)], ...)` kullanmaktadır (`240-245`). `_SANDBOX_RUNNER_TEMPLATE` (`111-153`) yazılabilir geçici klasöre yazılmaktadır (`224-226`). `filename` geçersizse sessizce `"candidate.py"` olur (`217-219`), `sitecustomize.py`/`usercustomize.py` reddedilmez. `job_limits` geçilirse yalnızca `timeout_sec` güncellenir (`237-238`); `kill_on_close=False` veya tavan aşımı engellenmez.
   - `run_workspace_pytest_sandbox` (`341-539`): Hâlâ `run_in_job_object([sys.executable, "-s", "-m", "pytest", ..., "-o", f"cache_dir={cache_dir}"], ...)` (`480-494`) ve `PYTHONPATH` (`471`) kullanır; `pytest.ini`, `pyproject.toml`, `setup.cfg` dosyalarını sandbox'a kopyalar (`378-382`); `os.walk` taramasında yalnız `Path.is_symlink()` kullanır (`369, 373`), Win32 NTFS reparse kontrolü yapmaz; `candidate_overrides` (`395-453`) `.py`/`.m` dışı key'lerde hiçbir uzantı/yasaklı dosya filtresi uygulamaz.
   - `validate_pending_write` (`541-571`): `.py` için `run_workspace_pytest_sandbox` (`555`) veya `run_isolated_python_validation` (`562`), `.m` için `validate_matlab_static` (`570`) çağırır.

2. **`windows_job.py` (`1104` satır):**
   - `JobLimits` (`41-63`): `kill_on_close: bool = True` (`49`), ancak `kill_on_close=False` kabul edilir ve `_configure_job_object` (`477-488`) `if limits.kill_on_close:` falsy ise `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` eklemez (`480-481`). Ayrıca `__post_init__` (`52-62`) `float(self.timeout_sec) <= 0` yazdığı için **`NaN`, `+inf`, `-inf` ve `bool` (`True`/`False`) değerlerini reddetmez** (`float("nan") <= 0` `False` döner, sonra satır `803`'te patlar).
   - `_run_in_job_core` (`591-875`): `CREATE_SUSPENDED` + `HANDLE_LIST` + `SECURITY_CAPABILITIES` (`CapabilityCount=0`) + `AssignProcessToJobObject` -> `ResumeThread` sırası sağlamdır (`635-801`). Ancak:
     - `CreateProcessW(None, cmd_buf, ...)` açık `lpApplicationName` kullanmaz (`738-740`).
     - Timeout dalında `api.TerminateJobObject(h_job, 1)` (`811`) ve `api.WaitForSingleObject(h_process, 5000)` (`812`) dönüş değerleri kontrol edilmez; termination başarısızsa bile normal `timed_out=True` dönülüp `h_job` kapatılır (`825`).
   - `run_in_appcontainer_job` (`960-1104`): Henüz `runtime_dir` / `AppContainerRuntimeAclSession` bağlanmamıştır; `grant_workspace_acl` (`1029`) olası workspace-runtime ayrım kontrolünden önce yer alır; `finally:` (`1064-1104`) `if cleanup_errors and not main_failed:` (`1103`) nedeniyle `main_failed=True` iken `cleanup_errors` bilgisini loglamadan ve not eklemeden düşürür; modülde `logging` / `_LOGGER` yoktur.
   - `run_in_job_object` (`877-902`): Public düşük seviye Job-only API'dir; untrusted Python için yasak uyarısı güçlendirilmelidir.

3. **`windows_appcontainer.py` (`1855` satır):**
   - 3B kapsamı tamamlanmış durumdadır: `APPCONTAINER_RUNTIME_RX_MASK = 0x001200A9`, `validate_temp_workspace_path` (`591-650`), `_acquire_profile_lease`/`_release_profile_lease` (`653-672`), `validate_runtime_dir_path` (`1117-1146`), `_execute_runtime_acl_mutation` (`1193-1226`, `runtime_acl.lock -> _RUNTIME_STATE_LOCK` + `require_active_lease=True`), `enumerate_active_appcontainer_sids` (`1281-1380`), `prune_orphaned_runtime_aces` (`1383-1443`), `AppContainerRuntimeAclSession` (`1446-1553`, `cleanup_error` + `_LOGGER.error` + `add_note`), `_validate_extra_path_entry` (`1710-1775`), `build_appcontainer_env` (`1778-1855`).
   - **3C için gereken tek küçük eklenti:** `AppContainerRuntimeAclSession` üzerinde `REV-3C-01` için process termination belirsiz olduğunda (`JobTerminationUncertainError`) erken `revoke_runtime_readonly_acl` çağrısını erteleyen kontrollü mekanizma (mevcut `require_active_lease=True` ve normal yollar değişmeden).

4. **`runtime_staging.py` (`1509` satır):**
   - `PRODUCTION_RUNTIME_SPEC` (`249-304`): Tüm 7 artifact `sha256` ve `pinned_manifest_sha256` alanları kasıtlı olarak `None`'dır (fail-closed).
   - `_validate_windows_segment` (`515-531`), `_validate_managed_path` (`601-652`), `_RuntimeFileLock` (`655-764`), `verify_staged_runtime` (`1020-1129`), `stage_runtime` (`1226-1369`, `runtime.lock(EXCLUSIVE)` satır `1309`), `acquire_runtime_lease` (`1372-1405`, `runtime.lock(SHARED)` satır `1393`, kilit içi `verify_staged_runtime` satır `1397`), `prune_old_runtimes` (`1408-1473`).
   - **3C için gereken tek küçük eklenti (`REV-3C-03`):** `_validate_managed_path` (`630-631`) içinde dizin gerçekten yokken (`not abs_target.exists() and not abs_target.is_symlink()`) `RuntimeIntegrityError`'ın tipli alt sınıfı olan `RuntimeNotFoundError(RuntimeIntegrityError)` fırlatılması — böylece `acquire_runtime_lease` hızlı yolunda eşzamanlı `prune_old_runtimes` yüzünden silinmiş runtime ile diskte mevcut ama tamper edilmiş runtime kesin biçimde ayırt edilebilir.

5. **`engineering_runner.py` (`969` satır):**
   - `_run_tester` (`260-301`): `run_workspace_pytest_sandbox` (`270, 278`) ve `run_isolated_python_validation` (`289`) çağırır; `candidate_overrides` içine tüm `plans` hedeflerini koyar (`263-264`).
   - Ana döngü (`430-437`, `546-558`): `sec_checks` çalışmadan önce sabit `True` değerleriyle başlar (`430-437`, `appcontainer_enforced` yok); `if not last_test_res.ok:` (`556-558`) altyapı/güvenlik hatalarında da Coder retry döngüsünü sürdürür.
   - **Yeni keşif (`BP-3C-02`):** `resume_engineering_task` içinde ikinci bir sabit `sec_checks` bloğu vardır (`690-697`) ve `_prompt_and_apply` içinde uygulama sonrası `self._run_tester(root, None)` çalışır (`868-920`) ama `sec_checks` güncellenmez ve altyapı hatası `"PostApplyTestFailed"` ile karıştırılır (`902`).

6. **`graph/nodes.py` (`1600` satır) ve `graph/workflow.py` (`605` satır) — Önceki 3C Planlarında Kaçırılan Üretim Çağırıcısı (`BP-3C-01`):**
   - `graph/nodes.py:17` `validate_pending_write` import eder; `GraphDeps` (`45-46`) `enable_code_sandbox: bool = True`, `sandbox_timeout_sec: float = 3.0` taşır.
   - `graph/nodes.py:426-459` (`_evaluate_subtask`): `validate_pending_write(...)` çağırır (`436-441`) ve `if not val_res.ok:` (`442-454`) durumunda **her türlü hata için** `updated["status"] = "retry"` dönerek Coder'ı yeniden dener (`444-451`)! Ayrıca `431`'de `Path(str(pending.get("target", ""))).resolve()` yapar.
   - `graph/workflow.py:75-113, 565-577`: `GraphDeps` ve `_get_engineering_runner()` üzerinden `sandbox_timeout_sec` aktarır (`576`).
   - Diğer alt modül taraması: Depo genelinde (`tests/` hariç) başka hiçbir `.py` dosyası `code_validator`, `windows_job`, `windows_appcontainer`, `runtime_staging` veya `sys.executable` kullanmamaktadır (`model_router.py:88-112` yalnızca güvenilen yerel `lms` CLI'ı içindir).

---

## 3. Tüm Güvenlik Bulguları Özeti (Önceki + Yeni Keşfedilenler)

Aşağıdaki tablo 3C öncesi tüm bulguları (önceki `AUD-3C-01..07`, `REV-3C-01..04` ve bu kapsamlı denetimde kaynak koddan yeni çıkarılan `BP-3C-01..03`) tek katalogda toplar. **Tamamı `PHASE17_1B_3C_FINAL_IMPLEMENTATION_DESIGN.md` içinde çelişkisiz çözüme bağlanmıştır (`0` açık CRITICAL/HIGH tasarım engeli):**

| ID | Kaynak | Seviye | Özet | Etkilenen Kaynak Satırları | Nihai Tasarım Durumu |
|---|---|---|---|---|---|
| `AUD-3C-01` | 3C Audit | **HIGH** | `kill_on_close=False` ve limit tavan aşımı bypass'ı | `windows_job.py:49, 480-481`; `code_validator.py:237-238, 477-478` | **Tasarlandı (Stage 1 & 5)** |
| `AUD-3C-02` | 3C Audit | **HIGH** | Workspace ACL'in ayrım öncesi verilmesi, `finally` cleanup maskeleme, altyapı hatasında retry | `windows_job.py:1021-1104`; `engineering_runner.py:546-558` | **Tasarlandı (Stage 2 & 6)** |
| `AUD-3C-03` | 3C Audit | **HIGH** | `candidate_overrides` uzantı/başlangıç dosyası filtresizliği & Win32 reparse eksikliği | `code_validator.py:217-220, 363-453` | **Tasarlandı (Stage 3)** |
| `BP-3C-01` | **Yeni (Bu İnceleme)** | **HIGH** | Önceki 3C planlarında kaçırılan `graph/nodes.py:436-455` `validate_pending_write` çağırıcısı ve sınırsız retry döngüsü | `graph/nodes.py:17, 45-49, 426-459`; `graph/workflow.py:75-113, 565-577` | **Tasarlandı (Stage 6)** |
| `AUD-3C-04` | 3C Audit | **MEDIUM** | Her çağrıda `stage_runtime` (`EXCLUSIVE`) alınmasının paralel okuyucuları bloklaması | `runtime_staging.py:1309, 1393` | **Tasarlandı (Stage 4)** |
| `AUD-3C-05` | 3C Audit | **MEDIUM** | `CreateProcessW` `lpApplicationName=None` ve `script_args` path/flag ayrım eksikliği | `windows_job.py:728, 738-749` | **Tasarlandı (Stage 1)** |
| `REV-3C-01` | Plan Review | **MEDIUM** | `TerminateJobObject` / post-terminate `WaitForSingleObject` başarısızlığında erken ACL temizliği ve yanlış sınıflandırma | `windows_job.py:808-826, 1061-1104`; `windows_appcontainer.py:1524-1553` | **Tasarlandı (Stage 1 & 2)** |
| `REV-3C-02` | Plan Review | **MEDIUM** | `candidate_overrides` `.py`/`.m`/denylist/unknown uzantı ve TOCTOU kesinleştirme | `code_validator.py:360-459`; `engineering_runner.py:260-268` | **Tasarlandı (Stage 3)** |
| `REV-3C-03` | Plan Review | **MEDIUM** | `candidate_dir.exists()` -> `acquire_runtime_lease` arasındaki `prune_old_runtimes` yarışı vs. tamper fail-closed ayrımı | `runtime_staging.py:630-631, 1372-1405`; `windows_job.py` | **Tasarlandı (Stage 4)** |
| `BP-3C-02` | **Yeni (Bu İnceleme)** | **MEDIUM** | `engineering_runner.py` `resume_engineering_task` (`690-697`) ve `_prompt_and_apply` (`868-920`) içindeki ikinci `sec_checks` / post-apply test kör noktası | `engineering_runner.py:690-697, 868-920` | **Tasarlandı (Stage 6)** |
| `BP-3C-03` | **Yeni (Bu İnceleme)** | **MEDIUM** | `JobLimits.__post_init__` (`52-62`) `NaN`, `inf`, `-inf`, `bool` sayısal girdilerini reddetmiyor | `windows_job.py:52-62, 803` | **Tasarlandı (Stage 1)** |
| `REV-3C-04` | Plan Review | **LOW** | Staged Python `timeout_sec` üst tavanı (`60.0s` / `30.0s`) ve `DEFAULT_LOCK_TIMEOUT_SECONDS=30.0` etkileşim analizi | `windows_job.py:45, 53`; `code_validator.py:209, 238, 345, 478`; `runtime_staging.py:112` | **Tasarlandı (Stage 1 & 5)** |
| `AUD-3C-06` | 3C Audit | **LOW** | `engineering_runner.py:430-437` sabit `sec_checks` değerleri | `engineering_runner.py:430-437` | **Tasarlandı (Stage 6)** |
| `AUD-3C-07` | 3C Audit | **INFO** | Public `run_in_job_object` (`877`) kullanım sınırı ve `model_router.py` kapsam ayrımı | `windows_job.py:877-902`; `model_router.py:88-112` | **Tasarlandı (Stage 1 & 5)** |

**Bulgu Sayısı Özeti:** Toplam **14 katalog maddesi** (`4 HIGH`, `7 MEDIUM`, `2 LOW`, `1 INFO`) analiz edilmiş; bu belgedeki yeni keşifler (`BP-3C-01..03`) dahil **tamamı nihai tasarıma işlenmiş**, implementasyona geçiş için **`0 CRITICAL`, `0 HIGH` açık tasarım belirsizliği** bırakılmıştır.

---

## 4. Önceki Raporlarla Çelişen / Güncellenen Kararlar (Delta Kaydı)

| Konu | Eski Karar (Önceki Belge) | Yeni Nihai Karar (`FINAL_IMPLEMENTATION_DESIGN`) | Değişiklik Gerekçesi | Güvenlik Etkisi |
|---|---|---|---|---|
| **Belirsiz Process Termination Anında Cleanup** | `INTEGRATION_PLAN §3.2` ve `REMEDIATION_PLAN §2.2`: `AppContainerRuntimeAclSession.__exit__` her durumda `revoke_runtime_readonly_acl` çağırır. | `JobTerminationUncertainError` durumunda erken runtime/workspace ACL revoke ve profil/temp workspace silme **ertelenir**; canlı süreç çekirdekçe kapanınca `prune_orphaned_runtime_aces` (`TokenAppContainerSid`) kurtarır. | Hâlâ çalışan veya sonlanması doğrulanmamış AppContainer süreci varken ACL/profil silmek yarış ve tutarsız durum üretir (`REV-3C-01`). | Pozitif: Erken cleanup yarışını kapatır, canlı SID'i OS token taramasıyla korur ve hatayı gizlemez. |
| **Error Classification Yapısı** | `REMEDIATION_PLAN §2.2`: `ValidationResult` üzerinde tek `infrastructure_error: bool`. | `ValidationErrorCategory(str, Enum)` + geriye dönük `is_fatal_infrastructure_error` / `is_retryable` property'leri + tipli istisnalar (`JobTerminationUncertainError`, `RuntimeNotFoundError`). | Tek boolean; normal timeout, resource limit, override policy ihlali, kullanıcı iptali ve fatal termination hatalarını ayrıştıramaz. | Pozitif: Exhaustive retry kontrolü ve doğru audit/observability telemetrisi. |
| **`code_validator` Çağırıcı Kapsamı** | `INTEGRATION_PLAN §1.1`, `AUDIT §2.6`: Yalnız `engineering_runner.py` üretim çağırıcısıdır. | `engineering_runner.py` (tüm yollar: `run_engineering_task`, `resume_engineering_task`, `_prompt_and_apply`) **VE** `graph/nodes.py:436-455` + `graph/workflow.py:75-113, 565-577`. | Alt dizin taraması `graph/nodes.py`'nin `validate_pending_write` çağırdığını ve retry döngüsüne sahip olduğunu gösterdi (`BP-3C-01`). | Pozitif: Multi-agent graph akışında da fatal altyapı hatasında retry durdurulur. |
| **`acquire_runtime_lease` Missing vs Tamper Ayrımı** | `REMEDIATION_PLAN §3.1`: Dizin yokluğu genel `RuntimeIntegrityError` altında değerlendiriliyordu. | `runtime_staging.py:630-631` özel `RuntimeNotFoundError(RuntimeIntegrityError)` üretir; yalnızca dizin bütünüyle prune edildiyse 1 kez `stage_runtime` fallback'i yapılır. | Eşzamanlı `prune_old_runtimes` yarışını güvenli çözerken diskte var olan kurcalanmış imajın gizlice yeniden stage edilmesini önler (`REV-3C-03`). | Pozitif: Tamper tespiti %100 fail-closed kalır, gereksiz false-fail kapanır. |

---

## 5. Dört `REV` Maddesinin Özet Çözüm Doğrulaması

*(Tam teknik imzalar, yarış diyagramları ve kod akışları `PHASE17_1B_3C_FINAL_IMPLEMENTATION_DESIGN.md` Bölüm 2–8'de yer alır.)*

1. **`REV-3C-01` (Termination & `WaitForSingleObject`):** `_terminate_and_verify_job_exit` `TerminateJobObject` dönüşünü, `h_job` kapanışını, `WaitForSingleObject(h_process, 5000) == WAIT_OBJECT_0` sonucunu ve `GetExitCodeProcess != 259 (STILL_ACTIVE)` koşulunu doğrular. Herhangi biri başarısızsa `JobTerminationUncertainError` fırlatılır -> erken ACL/profil/workspace silme engellenir -> `ValidationErrorCategory.FATAL_TERMINATION_UNCERTAIN` ile hem `engineering_runner.py` hem `graph/nodes.py` retry yapmaz -> süreç sonlandıktan sonra `prune_orphaned_runtime_aces` ölü SID'i temizler.
2. **`REV-3C-02` (`candidate_overrides`):** Kesin `.py` + `.m` sözleşmesi (`.py` tam AST + tek-okuma TOCTOU-güvenli kopya + Win32 reparse + `_validate_windows_segment` + NFC/casefold çakışma kontrolü; `.m` yalnızca `validate_matlab_static`, Python sandbox'ına kopyalanmaz; 16+ yasaklı uzantı/dosya adı ve tüm bilinmeyen uzantılar fail-closed reddedilir; `tests/conftest.py` ve meşru paket/relative import yapıları korunur).
3. **`REV-3C-03` (Lease & Prune Yarışı):** `spec` hash doğrulaması kilit öncesi fail-closed -> `candidate_dir` mevcutsa `acquire_runtime_lease` (`SHARED` + `verify_staged_runtime`) -> yalnızca dizin yoksa veya `RuntimeNotFoundError` alındıysa en fazla 1 kez `stage_runtime` (`EXCLUSIVE`) + tekrar `acquire_runtime_lease` (`SHARED`); tüm 8 yarış senaryosu lock sırası (`runtime.lock -> runtime_acl.lock -> _RUNTIME_STATE_LOCK -> _PROFILE_LIFECYCLE_LOCK`) bozulmadan doğrulanmıştır.
4. **`REV-3C-04` (Timeout Üst Sınırı):** `JobLimits.__post_init__` `bool`, `NaN`, `+inf`, `-inf`, `<= 0` reddeder. Üst sınırlar: `MAX_STAGED_PYTHON_TIMEOUT_SEC = 60.0` (`windows_job.py`), `MAX_ISOLATED_PYTHON_TIMEOUT_SEC = 30.0` (default `3.0`, min `0.2`), `MAX_WORKSPACE_PYTEST_TIMEOUT_SEC = 60.0` (default `10.0`, min `0.5`). `60.0s` değeri meşru çok-dosyalı pytest koşularına izin verirken `3600s` kilit blokajı riskini engeller (`DEFAULT_LOCK_TIMEOUT_SECONDS = 30.0` ile etkileşimi `FINAL_IMPLEMENTATION_DESIGN.md §2.4`'te açıkça analiz edilmiştir).

---

## 6. Geriye Dönük Uyumluluk ve Mevcut Test Etkisi

- **Üretim Public API'leri:** `run_in_job_object`, `run_in_appcontainer_job`, `ValidationResult`, `run_isolated_python_validation`, `run_workspace_pytest_sandbox`, `validate_pending_write`, `EngineeringTaskRunner` ve `AgentWorkflow` geriye dönük uyumlu imzalarla korunur; ancak tüm `code_validator` Python yürütme giriş noktaları **varsayılan olarak `PRODUCTION_RUNTIME_SPEC` ile fail-closed** çalışır ve host `.venv` fallback'ine asla düşmez.
- **Etkilenen Mevcut Test Paketleri (Tam Envanter):**
  - `tests/test_phase6_multi_agent.py` (`AgentWorkflow` -> `graph/nodes.py:436`)
  - `tests/test_phase7_live_and_validation.py` (`run_isolated_python_validation:207,217,227` ve `AgentWorkflow`)
  - `tests/test_phase8_platform_and_sandbox.py` (`run_workspace_pytest_sandbox:73,102,112,122` ve `AgentWorkflow`)
  - `tests/test_phase9_engineering_agent.py` (`AgentWorkflow.run_autonomous_debug` -> `graph/nodes.py:436`)
  - `tests/test_phase10_engineering.py` (`wf.run_engineering_task:109..464` -> `EngineeringTaskRunner`)
  - `tests/test_phase17_1_job_object.py` (`run_isolated_python_validation:388,662`, `run_workspace_pytest_sandbox:404,671`)
  - **Geçiş kuralı:** Gerçek Python çalıştırmasını test eden testler çevrimdışı CPython 3.13.15 artifact'ları yoksa **açıkça `SKIPPED`** olarak işaretlenir (asla `PASSED` gösterilmez); çok-ajanlı/orkestratör akış testleri (Phase 6/7/8/9/10 retry/approval/checkpoint testleri) yalnızca LLM/orkestrasyon akışını test ettikleri için açık `monkeypatch` / stub `ValidationResult` ile ayrıştırılır, üretim koduna asla test bypass'ı eklenmez.

---

## 7. Açık Kalan Production Riskleri ve Production Gate Ayrımı

Bu tasarım incelemesi tamamlandığında dahi aşağıdaki **Production Gate riskleri açık kalacaktır**:
1. **Gerçek CPython 3.13.15 + 6 Wheel Pinlenmemiştir:** `runtime_staging.py:249-304` içindeki `PRODUCTION_RUNTIME_SPEC` tüm digest alanları `None`'dır; gerçek CPython ikilisinin AppContainer altında `python313._pth`, `-I -B -X utf8` ve `pytest 9.2.0` ile çalıştığı henüz canlı doğrulanmamıştır.
2. **Non-Admin Windows 11 Home Same-User TOCTOU Sınırı:** Host kullanıcı yetkili bir dış sürecin doğrulama sonrası `%LOCALAPPDATA%` dizinine yazma penceresi OS sahiplik sınırıdır (AppContainer içinden yazma ise NTFS `RX` ACL ile kesin kapalıdır).
3. **Çalışma Ağacı Commit'lenmemiştir:** 3A ve 3B değişiklikleri (`2 M` + untracked) henüz `7a0f10b` üzerine commit edilmemiştir; 3C kodlaması öncesi/sonrası ayrı kontrollü commit disiplini önerilir.

---

## 8. Nihai Karar (Yalnızca 3C Implementasyonuna Başlama İzni)

### Karar: **`GO`** *(Phase 17.1B-3C Implementasyon Başlangıcı İçin — Production Runtime Hazır DEĞİLDİR)*

- Açık `CRITICAL` / `HIGH` tasarım engeli: **`0`**
- Dört `REV` maddesi (`REV-3C-01..04`) ve yeni keşfedilen `BP-3C-01..03`: **Tamamı çelişkisiz çözüldü**
- Lock sırası, tekil resource ownership, termination/cleanup tutarlılığı, fatal hata retry engeli, 5-kategorili gerçek Windows test stratejisi ve geriye dönük API uyumluluğu: **Doğrulandı**
- **Koşul:** Kullanıcı açık onay vermeden kodlamaya başlanmayacak; 3C tamamlandığında ayrıca **Production Gate (`PHASE17_1B_3C_IMPLEMENTATION_CHECKLIST.md §5`)** ve **bağımsız post-3C kod denetimi** geçilmeden production kullanıma açılmayacaktır.

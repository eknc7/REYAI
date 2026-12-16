# PHASE 17.1B-1 — `STARTUPINFOEXW` & `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` RAPORU

**Proje:** `M:\LocalAI\agent_system`  
**Branch / Baz Commit:** `phase17.1-job-object` (`af2572d chore(agent-system): establish phase 17.0 verified baseline`)  
**Ortam:** `Microsoft Windows 11 Home` (`win32`, Python `3.13.15` — `M:\LocalAI\.venv\Scripts\python.exe`, `pytest 9.2.0`)  
**Tarih:** `2026-11-29`

---

## 1. Değişen Dosyalar

Yalnızca aşağıdaki dosyalarda işlem yapılmış; `code_validator.py`, `engineering_runner.py`, AST kuralları, `task_log.py` redaction veya AppContainer (`windows_appcontainer.py`) kapsamına **kesinlikle girilmemiştir**:

- `windows_job.py` *(Güncellendi — Phase 17.1B-1 `STARTUPINFOEXW` + `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` entegrasyonu)*
- `tests/test_phase17_1_job_object.py` *(Güncellendi — 4 yeni gerçek Windows + mock fail-closed test eklendi, toplam 15 test)*
- `PHASE17_1B_1_HANDLE_LIST_REPORT.md` *(Yeni oluşturuldu — bu rapor)*

---

## 2. Mimari Değişiklikler

Mevcut Phase 17.1A akışı (`CREATE_SUSPENDED -> AssignProcessToJobObject -> ResumeThread`, bellek/CPU/`ACTIVE_PROCESS`/`KILL_ON_JOB_CLOSE` limitleri, EOF'a kadar `_drain_pipe` ve fail-closed platform politikası) korunarak `windows_job.py` içine şu Win32 genişletmeleri eklenmiştir:

1. **Yeni Sabitler ve Yapı (`STARTUPINFOEXW`):**
   - `EXTENDED_STARTUPINFO_PRESENT = 0x00080000`
   - `PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002`
   - `STARTUPINFOEXW(ctypes.Structure)` (`StartupInfo: STARTUPINFOW`, `lpAttributeList: wt.LPVOID`) tanımlandı.
   - `JobRunResult` sınıfına geriye dönük uyumlu `handle_list_enforced: bool = False` alanı eklendi; başarılı `run_in_job_object()` dönüşünde `True` olarak set edilir.
2. **`_Win32API` Genişletmesi:**
   - `CreateProcessW.argtypes` içinde 9. parametre (`lpStartupInfo`) `ctypes.POINTER(STARTUPINFOW)` yerine `wt.LPVOID` yapılarak `ctypes.byref(si_ex)` geçişi sağlandı.
   - `InitializeProcThreadAttributeList`, `UpdateProcThreadAttribute` (64-bit `c_size_t` öznitelik/boyut tipleriyle) ve `DeleteProcThreadAttributeList` Win32 bağlamaları ve mocklanabilir metotları eklendi.
3. **Süreç Oluşturma Öncesi & Sonrası Temizlik (Fail-Closed):**
   - `InitializeProcThreadAttributeList` boyut sorgusu (`attr_size.value <= 0`), buffer ilklendirme veya `UpdateProcThreadAttribute` başarısız olursa `JobObjectError` fırlatılır; süreç **hiç oluşturulmaz**, açık pipe ve Job handle'ları `finally` bloğunda kapatılır.
   - `CreateProcessW` `CREATE_SUSPENDED | CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT` bayraklarıyla çağrılır.
   - `AssignProcessToJobObject` başarısız olursa `TerminateProcess` uygulanır, `ResumeThread` **kesinlikle çağrılmaz**, öznitelik listesi `DeleteProcThreadAttributeList` ile serbest bırakılır.
   - `handle_array` ve `attr_buf` yerel değişkenleri `CreateProcessW` ve `DeleteProcThreadAttributeList` bitene kadar canlı tutulur.

---

## 3. Handle Aktarım Politikasının Ayrıntıları

Alt sürece `bInheritHandles=True` ile geçirilen handle mirası **`PROC_THREAD_ATTRIBUTE_HANDLE_LIST`** kullanılarak beyaz listeye (allowlist) bağlanmıştır:

1. **Açıkça İzin Verilen Handle'lar (Yalnız 3 Stdio Ucu):**
   - `h_nul`: `CreateFileW("NUL", GENERIC_READ, ...)` ile açılan salt-okunur `stdin` (`bInheritHandle=True`)
   - `h_out_write`: `CreatePipe` ile açılan `stdout` yazma ucu (`bInheritHandle=True`)
   - `h_err_write`: `CreatePipe` ile açılan `stderr` yazma ucu (`bInheritHandle=True`)
2. **Ebeveynde Kalıtımı Kapatılan Handle'lar (`HANDLE_FLAG_INHERIT = 0`):**
   - Pipe okuma uçları (`h_out_read`, `h_err_read`) `_create_inheritable_pipe` içinde kalıtsız yapılır; ayrıca ebeveyndeki `h_out_write`, `h_err_write` ve `h_nul` uçları `CreateProcessW` hemen sonrasında kapatılır.
3. **Geçersiz / Yinelenen Handle Koruması (`_deduplicate_valid_handles`):**
   - Handle dizisine `0` veya `INVALID_HANDLE_VALUE` girmesi veya aynı handle'ın iki kez yazılması (`ERROR_INVALID_PARAMETER = 87` riski) engellenir; listedeki sıra korunarak tekilleştirilir.
4. **İstenmeyen Handle Mirasının Önlenmesi:**
   - Üst süreçte (`agent_system`, üçüncü parti kütüphane, dosya/soket vb.) kazaen veya bilerek `bInheritHandle=True` açılmış başka herhangi bir handle bulunsa dahi `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` dışında kaldığı için Windows çekirdeği tarafından alt süreç handle tablosuna kopyalanmaz.

---

## 4. Gerçek Windows Test Sonuçları (`tests/test_phase17_1_job_object.py`)

Komut: `pytest -v tests/test_phase17_1_job_object.py`  
Sonuç: **`15 passed in 4.13s`**

| Test Adı | Tip | Doğrulanan Davranış | Sonuç |
|---|---|---|---|
| `test_win_real_nested_job_diagnostic_and_normal_execution` | Gerçek Win11 Home | Normal Python çalıştırma, `stdout`/`stderr`, `job_enforced=True`, `handle_list_enforced=True` | **PASSED** |
| `test_win_real_allowed_stdio_handles_transfer_cleanly` | Gerçek Win11 Home | İzinli `stdin` (`NUL` EOF) + `stdout` + `stderr` aktarımı | **PASSED** |
| `test_win_real_unlisted_inheritable_handle_blocked` | Gerçek Win11 Home | Ebeveynde `bInheritHandle=True` ile açılan sentetik dosya handle'ının `HANDLE_LIST` dışında tutulduğu; çocukta `ReadFile` çağrısının `WINERR=6 (ERROR_INVALID_HANDLE)` ile reddedildiği ve içeriğin okunamadığı | **PASSED** |
| `test_win_real_timeout_terminates_process` | Gerçek Win11 Home | Zaman aşımında `TerminateJobObject` ile süreç sonlandırma | **PASSED** |
| `test_win_real_process_tree_termination_parent_and_grandchild` | Gerçek Win11 Home | Ebeveyn ve torun sürecin süreç ağacı olarak sonlandırılması | **PASSED** |
| `test_win_real_pipe_drain_exceeding_max_output_bytes_no_deadlock` | Gerçek Win11 Home | `max_output_bytes` aşımında pipe tıkanmadan EOF drenajı | **PASSED** |
| `test_win_real_memory_active_process_and_cpu_limits` | Gerçek Win11 Home | 64 MB bellek limiti, `ActiveProcessLimit=1`, `%25` CPU hard cap | **PASSED** |
| `test_win_real_no_handle_or_resource_leaks` | Gerçek Win11 Home | 10 ardışık çalıştırma + timeout sonrası handle artışının `<= 4` kalması | **PASSED** |
| `test_win_real_code_validator_profiles_isolated_and_pytest` | Gerçek Win11 Home | `ISOLATED_PYTHON_JOB_LIMITS` ve `WORKSPACE_PYTEST_JOB_LIMITS` profil doğrulaması | **PASSED** |
| `test_mock_create_job_object_failure_raises_fail_closed` | Birim / Mock | `CreateJobObjectW` hatasında fail-closed (`CreateProcessW` çağrılmaz) | **PASSED** |
| `test_mock_set_information_failure_closes_job_and_raises` | Birim / Mock | `SetInformationJobObject` hatasında temiz kapanış | **PASSED** |
| `test_mock_assign_process_failure_terminates_without_resume` | Birim / Mock | `EXTENDED_STARTUPINFO_PRESENT \| CREATE_SUSPENDED` doğrulanır; `TerminateProcess` + `DeleteProcThreadAttributeList` çağrılır, `ResumeThread` **çağrılmaz** | **PASSED** |
| `test_mock_initialize_attr_list_failure_raises_fail_closed` | Birim / Mock | `InitializeProcThreadAttributeList` boyut hatasında fail-closed, `CreateProcessW` çağrılmaz | **PASSED** |
| `test_mock_update_handle_list_failure_cleans_up_and_raises` | Birim / Mock | `UpdateProcThreadAttribute(HANDLE_LIST)` hatasında `DeleteProcThreadAttributeList` temizliği ve fail-closed hata | **PASSED** |
| `test_mock_non_windows_fail_closed_never_falls_back` | Birim / Mock | `os.name != "nt"` durumunda `JobObjectUnavailableError`, `subprocess.run` fallback yok | **PASSED** |

---

## 5. Offline Regresyon Sonuçları

Komut: `pytest -v -m "not live"` (`M:\LocalAI\.venv\Scripts\python.exe`)  
Sonuç: **`140 passed, 6 deselected in 58.56s`** (`146` toplam testten `6` `@pytest.mark.live` testi kapsam kuralı gereği hariç tutuldu; kalan tüm `140` offline/Windows entegrasyon testi geçti).

---

## 6. Başarısız veya Atlanan Testler

- **Başarısız test:** `0`
- **Atlanan (`SKIPPED`) test:** `0` (bütün gerçek Windows 11 Home testleri bu konakta bizzat çalıştı ve geçti)
- **Hariç tutulan (`DESELECTED`) testler:** `6` canlı LM Studio testi (`-m "not live"` ile çalıştırılmadı)

---

## 7. Bilinen Sınırlamalar

1. **Henüz AppContainer İzolasyonu Yoktur (Phase 17.1B-2 Kapsamı):** Bu aşama yalnızca süreç yaratma sırasında istem dışı ebeveyn handle mirasını (`PROC_THREAD_ATTRIBUTE_HANDLE_LIST`) engeller. Alt sürecin kendi açacağı dosya sistemi veya ağ bağlantıları (`open()`, `socket`) üzerindeki çekirdek izolasyonu bir sonraki adım olan `windows_appcontainer.py` (Phase 17.1B-2) ile gelecektir.
2. **Windows-Only Kapsamı:** `STARTUPINFOEXW` ve `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` yalnızca Windows NT üzerinde çalışır; `os.name != "nt"` ortamında fail-closed olarak `JobObjectUnavailableError` fırlatılır.
3. **Eşzamanlı Açılan Kalıtsal Handle Yarışması Riski:** Aynı Python süreci içinde çoklu thread eşzamanlı `bInheritHandles=True` başka alt süreç oluştururken, başka bir kütüphane kalıtsal handle üretirse dahi `HANDLE_LIST` bu sürece yalnız `allowed_handles` girişini sınırlar; ancak `agent_system` içindeki diğer `CreateProcessW`/`subprocess` çağrılarının (varsa) ayrı denetimi kendi modül kapsamındadır.

---

## 8. Git Branch / Commit / Working Tree Durumu

- **Aktif Branch:** `phase17.1-job-object`
- **Baz Commit:** `af2572d chore(agent-system): establish phase 17.0 verified baseline` (yeni commit veya push **yapılmadı**)
- **Working Tree (`git status --short`):**
  - ` M code_validator.py` *(Phase 17.1A'dan kalan; bu aşamada dokunulmadı)*
  - ` M engineering_runner.py` *(Phase 17.1A'dan kalan; bu aşamada dokunulmadı)*
  - `?? PHASE17_1B_1_HANDLE_LIST_REPORT.md` *(Bu aşamada oluşturuldu)*
  - `?? PHASE17_1B_APPCONTAINER_DESIGN.md` *(Phase 17.1B tasarım belgesi)*
  - `?? PHASE17_OPEN_SOURCE_BENCHMARK.md` *(Phase 17.1 benchmark raporu)*
  - `?? tests/test_phase17_1_job_object.py` *(Phase 17.1B-1'de güncellendi)*
  - `?? windows_job.py` *(Phase 17.1B-1'de güncellendi)*

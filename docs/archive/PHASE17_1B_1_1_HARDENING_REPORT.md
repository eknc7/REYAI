# PHASE 17.1B-1.1 — HANDLE LIFECYCLE HARDENING RAPORU

**Proje:** `M:\LocalAI\agent_system`  
**Branch / Baz Commit:** `phase17.1-job-object` (`af2572d chore(agent-system): establish phase 17.0 verified baseline`)  
**Ortam:** `Microsoft Windows 11 Home` (`win32`, x64, Python `3.13.15` — `M:\LocalAI\.venv\Scripts\python.exe`, `pytest 9.2.0`)  
**Tarih:** `2026-11-29`

---

## 1. Kapsam ve Değişen Dosyalar

Bu çalışmada yalnızca Phase 17.1B-1 bağımsız denetiminde ([`PHASE17_1B_1_INDEPENDENT_AUDIT.md`](PHASE17_1B_1_INDEPENDENT_AUDIT.md)) raporlanan **`LOW`** bulgular ele alınmıştır. AppContainer (`windows_appcontainer.py`), AST kara listesi, secret redaction, `code_validator.py` ve `engineering_runner.py` kesinlikle değiştirilmemiştir; `git commit` veya `git push` yapılmamıştır.

- [`windows_job.py`](windows_job.py) *(Güncellendi — L-01 reader thread kapanış sırası + L-02 thread-safe tekil `kernel32` ilklendirmesi)*
- [`tests/test_phase17_1_job_object.py`](tests/test_phase17_1_job_object.py) *(Güncellendi — L-04 kapsamında 7 yeni test eklendi, toplam 22 test)*
- [`PHASE17_1B_1_1_HARDENING_REPORT.md`](PHASE17_1B_1_1_HARDENING_REPORT.md) *(Yeni oluşturuldu — bu rapor)*

---

## 2. LOW Bulgularının Durumu (Kapalı vs Açık)

| Bulgu ID | Başlık | Durum | Teknik Kanıt ve Açıklama |
|---|---|---|---|
| **L-01** | Pipe reader thread yaşam döngüsü (`ResumeThread` & `WAIT_FAILED` hata yolları) | **KAPANDI (CLOSED)** | `windows_job.py:591-592, 779-803`: `t_out` ve `t_err` `try` öncesi `None` başlatılır; `finally` bloğunda önce `DeleteProcThreadAttributeList`, ardından `TerminateJobObject` + `_close_handle_safe(h_job)` + yazma/NUL uçlarının kapatılması uygulanır, sonrasında `for reader_thread in (t_out, t_err): reader_thread.join(timeout=2.0)` ile reader thread'ler sınırlı sürede beklenir ve **yalnız bundan sonra** `h_out_read`/`h_err_read` kapatılır. Yeni `test_mock_resume_thread_failure_terminates_and_joins_readers` ile doğrulandı (`closed_before_reader_done == []`). |
| **L-02** | `_Win32API` içinde tekrarlanan `WinDLL("kernel32")` imza atamaları | **KAPANDI (CLOSED)** | `windows_job.py:217-340`: Modül düzeyinde `_KERNEL32_LOCK = threading.Lock()` ve `_KERNEL32_DLL: ctypes.WinDLL | None = None` ile `_get_kernel32()` double-checked locking tekil ilklendiricisi eklendi; `.argtypes`/`.restype` atamaları süreç ömrü boyunca yalnızca bir kez yapılır, `_Win32API.__init__()` bu tekil nesneyi kullanır. `test_unit_get_kernel32_thread_safe_singleton` (4 thread x 12 çağrı) ile doğrulandı. |
| **L-04** | Eksik test senaryoları | **KAPANDI (CLOSED)** | `tests/test_phase17_1_job_object.py:134-224, 526-630`: İstenen tüm senaryolar (`sys._base_executable` doğrudan dosya+soket pozitif/negatif kontrolleri, 4 thread x 8 eşzamanlı çalıştırma, `ResumeThread` hatası + reader-join sıra testi, `CreateProcessW` hatası kaynak temizliği, 2. `InitializeProcThreadAttributeList` hatasında `DeleteProcThreadAttributeList` çağrılmaması, `_deduplicate_valid_handles` sınır durumları ve `_get_kernel32` thread-safety testi) kalıcı suit içine eklendi (`22/22 passed`). |
| **L-03** | Süreç geneli (`process-wide`) handle mirası penceresi | **AÇIK / AZALTILMIŞ (OPEN / MITIGATED)** | Aşağıdaki Bölüm 3'te projenin tüm alt süreç çağrıları incelendi: mevcut üretim kodundaki `model_router.py` (`lms`, `nvidia-smi`) CPython 3.13'ün `close_fds=True` + `attribute_list["handle_list"]` koruması sayesinde `windows_job.py` pipe uçlarını devralmaz; ancak `windows_job.py:586-675` aralığında `h_out_write`/`h_err_write`/`h_nul` kısa süreli `bInheritHandle=True` taşır ve gelecekte `HANDLE_LIST` kullanmadan `CreateProcessW(..., bInheritHandles=True)` veya `Popen(close_fds=False)` çağıran bir üçüncü parti kütüphane bu handle'ları yakalayabilir. Bu mimari sınır değiştirilmeden açık ve belgelendirilmiş olarak bırakılmıştır. |

---

## 3. L-03 Süreç Geneli `subprocess` / `CreateProcessW` Envanter İncelemesi

Projedeki tüm `.py` dosyaları (`.venv` hariç) taranmış; üretim modüllerinde yalnızca iki dosyada alt süreç başlatma tespit edilmiştir (`os.system`, `os.popen`, `os.spawn*`, `multiprocessing`, `ShellExecute` veya başka `ctypes.WinDLL` üretim çağrısı **yoktur**):

| Modül & Satır | Çağrı Biçimi | Handle Kalıtım Davranışı (`Python 3.13 win32`) | `run_in_job_object()` ile Eşzamanlı Sızıntı Analizi |
|---|---|---|---|
| `windows_job.py:657-668` (`run_in_job_object`) | `CreateProcessW(..., bInheritHandles=True, EXTENDED_STARTUPINFO_PRESENT, HANDLE_LIST)` | Yalnız `[h_nul, h_out_write, h_err_write]` aktarılır; diğer tüm inheritable handle'lar reddedilir (`WINERR=6`). | `run_in_job_object()` diğer thread'lerin pipe veya soket handle'larını **kesinlikle devralmaz** (`test_win_real_concurrent_run_in_job_object_no_cross_talk` ile doğrulandı). |
| `model_router.py:88-97` (`_run_lms`) | `subprocess.run([str(self.lms_exe), *args], capture_output=True, ...)` (`close_fds` varsayılan `True`) | CPython 3.13 `subprocess.Popen._execute_child` incelendi: `use_std_handles and close_fds` durumunda kendi `[p2cread, c2pwrite, errwrite]` listesiyle `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` oluşturur. | CPython stdlib beyaz listesi sayesinde `windows_job.py` pipe uçlarını devralması engellenir *(not: çapraz `model_router`+`windows_job` canlı çoklu-thread testi bu aşamada koşturulmadığı için `model_router` tarafı kod incelemesine dayanmaktadır, körlemesine `PASS` işaretlenmemiştir)*. |
| `model_router.py:109-118` (`get_vram_used_mb`) | `subprocess.run(["nvidia-smi", ...], capture_output=True, ...)` (`close_fds=True`) | Aynı şekilde CPython 3.13 `attribute_list["handle_list"]` yolunu kullanır. | Yukarıdakiyle aynı; ayrıca `EngineeringTaskRunner` içinde `model_router` ve `code_validator` sıralı çalışır. |
| `code_validator.py:10, 31` | `import subprocess` / kara liste sabiti | Üretimde `subprocess.run` çağrısı **yoktur**; tüm çalıştırmalar `windows_job.run_in_job_object()` üzerinden gider. | Yok (`test_mock_non_windows_fail_closed_never_falls_back` ile doğrulanır). |
| `tests/*.py` (`test_permissions.py`, `test_phase3.py`, `test_phase4_langgraph.py`, `test_phase5_security_audit.py`, `test_phase17_1_job_object.py`) | Test yardımcıları (`cmd /c mklink`, `rmdir`, pozitif kontrol `close_fds=False`) | Üretim dışı test kodu; `test_win_real_direct_base_executable_file_and_socket_handle_controls` bilinçli olarak pozitif kontrol için `close_fds=False` kullanır. | Üretim akışını etkilemez. |

---

## 4. Test ve Doğrulama Sonuçları

### 4.1 Phase 17.1A + 17.1B-1 + 17.1B-1.1 Job/Handle Paketi
- **Komut:** `pytest -v tests/test_phase17_1_job_object.py`
- **Sonuç:** **`22 passed in 4.47s`** (`0` hata, `0` atlanan)
- **Eklenen 7 Yeni Test:**
  - `test_win_real_direct_base_executable_file_and_socket_handle_controls` *(gerçek Win11 Home — doğrudan `sys._base_executable` ile pozitif kontrol `WINERR=0` vs `run_in_job_object` `WINERR=6`)*
  - `test_win_real_concurrent_run_in_job_object_no_cross_talk` *(gerçek Win11 Home — 4 thread x 8 paralel çalıştırma)*
  - `test_mock_initialize_attr_list_second_call_failure_does_not_delete` *(mock)*
  - `test_mock_create_process_failure_cleans_up_all_resources` *(mock)*
  - `test_mock_resume_thread_failure_terminates_and_joins_readers` *(mock — `TerminateJobObject` + reader thread bitiş sırası kanıtlı)*
  - `test_unit_deduplicate_valid_handles_edge_cases` *(birim)*
  - `test_unit_get_kernel32_thread_safe_singleton` *(4 thread x 12 çağrı singleton doğrulaması)*

### 4.2 Tam Offline Regresyon Suiti
- **Komut:** `pytest -v -m "not live"` (`M:\LocalAI\.venv\Scripts\python.exe`)
- **Sonuç:** **`147 passed, 6 deselected in 50.05s`**
  - **Başarısız test:** `0`
  - **Atlanan (`SKIPPED`) test:** `0`
  - **Hariç tutulan (`DESELECTED`) testler:** `6` canlı LM Studio testi (kapsam kuralı gereği çalıştırılmadı)

---

## 5. Git Branch / Commit / Working Tree Durumu

- **Aktif Branch:** `phase17.1-job-object`
- **Baz Commit:** `af2572d chore(agent-system): establish phase 17.0 verified baseline` *(commit veya push yapılmadı)*
- **Working Tree (`git status --short`):**
  - ` M code_validator.py` *(Phase 17.1A'dan kalan; dokunulmadı)*
  - ` M engineering_runner.py` *(Phase 17.1A'dan kalan; dokunulmadı)*
  - `?? PHASE17_1B_1_1_HARDENING_REPORT.md` *(Bu aşamada oluşturuldu)*
  - `?? PHASE17_1B_1_HANDLE_LIST_REPORT.md` *(Korundu)*
  - `?? PHASE17_1B_1_INDEPENDENT_AUDIT.md` *(Korundu)*
  - `?? PHASE17_1B_APPCONTAINER_DESIGN.md` *(Korundu)*
  - `?? PHASE17_OPEN_SOURCE_BENCHMARK.md` *(Korundu)*
  - `?? tests/test_phase17_1_job_object.py` *(Phase 17.1B-1.1'de güncellendi)*
  - `?? windows_job.py` *(Phase 17.1B-1.1'de güncellendi)*

---

**Özet Kapanış:** **`L-01`**, **`L-02`** ve **`L-04`** tamamen kapatılıp gerçek Windows 11 Home ve mock/birim testleriyle (`22/22`, toplam offline `147/147`) doğrulandı; **`L-03`** ise süreç geneli envanteriyle incelenerek mevcut üretim modüllerinde azaltılmış ancak harici/gelecek `bInheritHandles=True` çağrılarına karşı açık bir mimari sınır olarak dürüstçe raporlandı. **Phase 17.1B-2 başlatılmamıştır.**

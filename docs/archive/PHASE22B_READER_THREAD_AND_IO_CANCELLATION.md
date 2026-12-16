# PHASE 22B — Reader Thread Lifecycle, Anonymous Pipe I/O Model & CancelIoEx Cancellation

**Tarih (UTC):** 2026-12-03  
**Repository:** `M:\LocalAI\agent_system`  
**İncelenen Kod:** `windows_job.py:_create_inheritable_pipe` (`L857-875`), `_drain_pipe` (`L899-935`), `_stop_and_close_reader_pipe` (`L938-1054`), `_run_in_job_core` (`L1163-1630`)

---

## 1. Gerçek I/O Modelinin Analizi (Section 2.3 & 5.1)

`windows_job.py` içindeki pipe ve okuma modeli kaynak kod incelemesiyle kesinleştirilmiştir:

1. **Pipe türü:** `CreatePipe(&h_read, &h_write, &sa, 0)` ile oluşturulan **senkron anonim pipe** (named pipe değil, `FILE_FLAG_OVERLAPPED` bayrağı yok).
2. **Okuma çağrısı:** `_drain_pipe` (`L899-935`) daemon thread içinde `api.ReadFile(h_read, buf, 4096, ctypes.byref(bytes_read), None)` (`lpOverlapped = None`) ile **senkron bloklayıcı okuma** yapar.
3. **Önceki kırılganlık (Phase 21 / Section 5):**
   - `t_out.join(timeout=2.0)` ve `t_err.join(timeout=2.0)` zaman aşımına uğrasa bile `t.is_alive()` kontrolü yapılmadan doğrudan `_close_handle_safe(api, h_out_read)` / `_close_handle_safe(api, h_err_read)` çağrılıyordu.
   - Bir torun süreç veya açık pipe yazma ucu nedeniyle `ReadFile` bloklu kalmışsa, `CloseHandle(h_read)` başka bir thread aktif senkron I/O yaparken çağrılmış oluyor — bu Windows üzerinde tanımsız davranışa, kilitlenmeye veya handle-recycling yarışına yol açıyordu.
4. **Seçilen Windows 11 iptal mekanizması:**
   - `kernel32.CancelIoEx(HANDLE hFile, LPOVERLAPPED lpOverlapped)` (`lpOverlapped = None`) — Windows Vista+ / Windows 11'de başka bir thread'in aynı dosya/pipe handle'ı üzerinde beklettiği **senkron** `ReadFile` çağrılarını doğrudan iptal eder ve bloklu `ReadFile`'ı `ERROR_OPERATION_ABORTED (995)` ile anında döndürür.
   - **Canlı Windows 11 (Build 26300) Doğrulaması:** Yazma ucu (`h_write`) kasıtlı olarak AÇIK tutulurken bloklu `ReadFile` üzerinde `CancelIoEx(h_read, None)` çağrısı **`0.30 ms`** içinde `ok_cancel=True`, `ReadFile -> ok=False, winerr=995 (ERROR_OPERATION_ABORTED)` ve `reader_alive=False` döndürmüştür. Bekleyen I/O yokken çağrıldığında ise `ok=False, winerr=1168 (ERROR_NOT_FOUND)` dönmüştür.

---

## 2. Sertleştirilmiş Reader Thread ve Cancellation Protokolü (Section 5.2–5.4)

### 2.1 `_drain_pipe` (`windows_job.py:899-935`)
- Opsiyonel `stop_event: threading.Event | None = None` parametresi eklendi (mevcut 4-argümanlı çağrılarla %100 geriye uyumlu).
- Her `ReadFile` öncesinde `stop_event.is_set()` kontrol edilir ve `bytes_read.value = 0` sıfırlanır (iptal/hata durumunda bayat bayt sayısı kalmaz).
- `ReadFile` `False` (ör. `ERROR_BROKEN_PIPE=109` veya `ERROR_OPERATION_ABORTED=995`) ya da `0` bayt döndürdüğünde veya `stop_event` set edildiğinde döngü derhal sonlanır.
- `try ... finally:` bloğu, iptal veya hata durumunda dahi o ana kadar toplanmış verinin `sink["bytes"]` / `sink["truncated"]` içine güvenli yazılmasını garanti eder.

### 2.2 `_stop_and_close_reader_pipe` (`windows_job.py:938-1054`)
Tam sıralı kapatma protokolü:

1. **Idempotency (Tekrarlı İptal / Kapatma):** `mh_read.state == HandleState.CLOSED` ise doğrudan `{"reader_terminated": True, "cancel_status": "already_closed", "handle_closed": True}` döner; `CancelIoEx` veya `CloseHandle` tekrar çağrılmaz (`P22B-06`).
2. **Normal EOF Beklemesi (`force_cancel=False`):** Önce `reader_thread.join(timeout=join_timeout)` ile doğal EOF çıkışı beklenir (ör. `ResumeThread` hatası veya normal süreç çıkışı sonrasında `TerminateJobObject` / çocuk çıkışı pipe yazma ucunu kapattığında reader doğal olarak çıkar).
3. **Aktif I/O İptali (`CancelIoEx`):**
   - Thread hâlâ yaşıyorsa (veya `force_cancel=True`, ör. Emergency Stop):
     - `stop_event.set()` sinyali verilir.
     - `mh_read.mark_cancelling()` (`IN_USE -> CANCELLING_IO`).
     - `api.CancelIoEx(mh_read.raw, None)` çağrılır (istisna korumalı).
     - Sonuç sınıflandırması (`P22B-09`):
       - `ok_c == True` → `cancel_status = "cancelled"`.
       - `ok_c == False` ve `winerr == ERROR_NOT_FOUND (1168)` → `cancel_status = "not_found"` (normal yarış penceresi: I/O henüz başlamamış veya az önce bitmiş; hata olarak şişirilmez).
       - `ok_c == False` ve başka `winerr` veya istisna → `cancel_status = "failed:..."`, sırsız warning loglanır ve `cleanup_errors`'a eklenir.
     - `mh_read.mark_waiting()` (`CANCELLING_IO -> WAITING_FOR_COMPLETION`) ve `reader_thread.join(timeout=cancel_join_timeout)`.
     - **Yarış Penceresi Telafisi:** İlk çağrı `ERROR_NOT_FOUND` döndü ama thread `join` sonrası hâlâ canlıysa (thread tam `CancelIoEx` sonrası `ReadFile`'a girmiş olabilir), tek bir ikincil `CancelIoEx` + kısa `join` denenir.
4. **Sıkı Handle Kapatma Kapısı (`P22B-07`, `P22B-08`, `P22B-10`):**
   - `reader_terminated = (reader_thread is None or not reader_thread.is_alive())`.
   - **`reader_terminated is False` (Reader hâlâ canlı!):**
     - **`CloseHandle` ASLA ÇAĞRILMAZ!**
     - `mh_read.mark_uncertain("READER_CLEANUP_TIMEOUT")` ile handle `OWNERSHIP_UNCERTAIN` durumuna alınır.
     - `READER_CLEANUP_TIMEOUT` uyarısı loglanır ve `cleanup_errors`'a eklenir (normal yolda `JobObjectError` yükseltir; hata yolunda birincil istisnaya `add_note` ekler — asla sessiz başarı dönülmez).
   - **`reader_terminated is True` (Reader kesinlikle öldü!):**
     - `mh_read.mark_owned()` (`IN_USE/WAITING_FOR_COMPLETION -> OWNED`).
     - `mh_read.close(api, stage=stage, cleanup_errors=cleanup_errors)` ile handle tam 1 kez kapatılır.

---

## 3. Pipe Sahipliği ve Emergency Stop Koordinasyonu (Section 5.4 & Section 8)

1. **Çocuk-Ucu Handle'larının Anında Kapatılması (`P22B-11`):**
   - `CreateProcessW` hemen sonrasında (başarılı da olsa başarısız da olsa, `create_err` yakalandıktan hemen sonra) ebeveyn kendi `mh_out_write`, `mh_err_write`, `mh_nul`, `mh_in_read`, `mh_in_write` kopyalarını `post_create_process` aşamasında kapatır. Böylece çocuk çıktığında pipe yazma ucu referans sayısı 0 olur ve EOF deterministik olarak ulaşır.
2. **Emergency Stop Entegrasyonu (`P22B-12`):**
   - `run_in_job_object`, `run_in_appcontainer_job`, `run_staged_python_in_appcontainer` ve `_run_in_job_core` opsiyonel `emergency_stop: Any | None = None` parametresi alır (`None` varsayılanı ile %100 geriye uyumlu).
   - **Pre-Launch Engeli:** Kill-switch aktifse (veya geçersiz controller verildiyse) `CreateProcessW`, AppContainer profil/ACL veya runtime lease başlatılmadan fail-closed `EmergencyStopError` fırlatılır.
   - **Pre-Resume Engeli:** `CreateProcessW` + `AssignProcessToJobObject` sonrasında ancak `ResumeThread` öncesinde kill-switch tetiklenirse süreç hiç devam ettirilmez (`ResumeThread` çağrılmaz), Job Object sonlandırılır ve `EmergencyStopError` fırlatılır.
   - **Aktif Süreç Sırasında Tetikleme:** `emergency_stop` verildiğinde `WaitForSingleObject` 50 ms dilimlerle kill-switch'i denetler. Tetiklendiğinde:
     1. `_terminate_and_verify_job_exit(api, mh_job, mh_process.raw)` ile tüm süreç ağacı öldürülür ve `ActiveProcesses == 0` doğrulanır.
     2. `force_cancel_readers = True` işaretlenir; `finally:` bloğunda her iki reader pipe `CancelIoEx` + `stop_event` ile temizce durdurulup kapatılır.
     3. `EmergencyStopError` fırlatılır; kill-switch durumu **asla** bypass edilmez veya sıfırlanmaz.

---

## 4. Doğrulama Özeti (Mock vs Gerçek Windows 11)

| Test Adı | Kanıt Sınıfı | Doğrulanan Garanti | Sonuç |
| --- | --- | --- | --- |
| `test_p22b_reader_cancel_io_ex_wakes_blocked_reader_and_closes_handle_only_after_exit` | `[OFFLINE_MOCK_CONTRACT]` | `CancelIoEx` bloklu `ReadFile`'ı uyandırır; `CloseHandle` yalnız reader çıktıktan sonra çağrılır | PASS |
| `test_p22b_reader_cancel_error_not_found_classified_cleanly` | `[OFFLINE_MOCK_CONTRACT]` | `ERROR_NOT_FOUND (1168)` temiz sınıflandırılır, `cleanup_errors=[]` | PASS |
| `test_p22b_reader_timeout_still_alive_refuses_handle_close_and_reports_cleanup_failure` | `[OFFLINE_MOCK_CONTRACT]` | Reader canlı kalırsa `CloseHandle` çağrılmaz, `OWNERSHIP_UNCERTAIN` + `READER_CLEANUP_TIMEOUT` | PASS |
| `test_p22b_reader_cancel_succeeds_with_delayed_thread_exit` | `[OFFLINE_MOCK_CONTRACT]` | `CancelIoEx` hemen dönse bile 80 ms gecikmeli thread çıkışı bitene dek handle kapatılmaz | PASS |
| `test_p22b_multiple_cancellations_are_idempotent_and_no_double_close` | `[OFFLINE_MOCK_CONTRACT]` | Tekrarlı iptal idempotenttir, `CloseHandle` tam 1 kez çağrılır | PASS |
| `test_p22b_child_exit_vs_parent_cleanup_concurrent_race_no_double_close` | `[OFFLINE_MOCK_CONTRACT]` | Barrier eşzamanlı çocuk EOF + 2 parent cleanup yarışında `CloseHandle` tam 1 kez | PASS |
| `test_p22b_emergency_stop_during_active_mock_run_cancels_readers_and_terminates_job` | `[OFFLINE_MOCK_CONTRACT]` | Aktif çalışmada Emergency Stop `TerminateJobObject` + `CancelIoEx` + temiz handle kapatma | PASS |
| `test_win_real_p22b_cancel_io_ex_unblocks_anonymous_pipe_even_with_open_write_end` | `[WIN11_REAL_OS]` | Gerçek Windows 11 `CreatePipe` üzerinde `h_write` açıkken `CancelIoEx` bloklu `ReadFile`'ı sonlandırıp `h_read`'i güvenle kapatır | PASS |
| `test_win_real_p22b_emergency_stop_terminates_active_child_and_cleans_readers` | `[WIN11_REAL_OS]` | Gerçek Windows 11 çalışan Python alt sürecini Emergency Stop anında öldürür (`psutil.pid_exists(child_pid) == False`), reader'ları kapatır | PASS |

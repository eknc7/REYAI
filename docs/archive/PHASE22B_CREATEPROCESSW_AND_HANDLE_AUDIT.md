# PHASE 22B — CreateProcessW Error Capture, CloseHandle Observability & Handle Ownership Audit

**Tarih (UTC):** 2026-12-03  
**Repository:** `M:\LocalAI\agent_system`  
**Branch:** `phase17.1-job-object`  
**HEAD:** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`  
**İncelenen Dosya:** `windows_job.py` (`1923` → `2409` satır, net `+486` satır)

---

## 1. Süreç Başlatma ve Handle Yaşam Döngüsü Akışı (Section 2.1)

```text
run_in_job_object / run_in_appcontainer_job / run_staged_python_in_appcontainer
  │
  ├─ [Gate 0] _assert_job_emergency_stop_allowed(emergency_stop, "*.launch")
  │           └─ Kill-switch aktif veya geçersiz controller -> fail-closed EmergencyStopError (0 Win32 handle açılır)
  │
  ├─ [1] CreateJobObjectW -> mh_job (CREATED -> OWNED)
  ├─ [2] _configure_job_object(api, mh_job.raw, eff_limits)
  │      ├─ LimitFlags = ACTIVE_PROCESS | PROCESS_MEMORY | JOB_MEMORY
  │      │              | DIE_ON_UNHANDLED_EXCEPTION (0x400)
  │      │              [| KILL_ON_JOB_CLOSE (0x2000)]
  │      └─ SetInformationJobObject dönüş değeri fail-closed kontrol edilir (winerr hemen yakalanır)
  ├─ [3] stdout/stderr CreatePipe + SetHandleInformation -> mh_out_read, mh_out_write, mh_err_read, mh_err_write
  ├─ [4] stdin: AppContainer -> CreatePipe (mh_in_read, mh_in_write) | Non-AC -> CreateFileW("NUL") (mh_nul)
  ├─ [5] InitializeProcThreadAttributeList + UpdateProcThreadAttribute(HANDLE_LIST [, SECURITY_CAPABILITIES])
  ├─ [Gate 1] _assert_job_emergency_stop_allowed(emergency_stop, "windows_job.create_process")
  │
  ├─ [6] CreateProcessW(..., CREATE_SUSPENDED | CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT, ...)
  │      ├─ *** D4-A KRİTİK NOKTA (P22B-01) ***
  │      │  create_err = 0 if ok_proc else ctypes.get_last_error()   <-- HERHANGİ BİR CloseHandle'DAN ÖNCE!
  │      ├─ Ebeveyn çocuk-ucu handle'ları kapatılır: mh_out_write, mh_err_write, mh_nul, mh_in_read, mh_in_write
  │      │  (CloseHandle hata verse dahi create_err BOZULMAZ; hatalar cleanup_errors'a kaydedilir)
  │      └─ if not ok_proc: raise JobObjectError(f"CreateProcessW başarısız (winerr={create_err}).")
  │
  ├─ [7] mh_process, mh_thread (CREATED -> OWNED)
  ├─ [8] AssignProcessToJobObject(mh_job.raw, mh_process.raw)
  │      └─ Hata: winerr hemen yakalanır -> TerminateProcess + Wait + GetExitCode doğrulaması -> JobObjectError / JobTerminationUncertainError
  ├─ [Gate 2] _assert_job_emergency_stop_allowed(emergency_stop, "windows_job.resume")
  ├─ [9] mh_out_read.mark_in_use(), mh_err_read.mark_in_use() -> t_out, t_err başlatılır (_drain_pipe + stop_event)
  ├─ [Gate 3] _assert_job_emergency_stop_allowed(emergency_stop, "windows_job.resume")
  ├─ [10] ResumeThread(mh_thread.raw)
  │       └─ Hata (0xFFFFFFFF): winerr hemen yakalanır -> TerminateJobObject -> JobObjectError / JobTerminationUncertainError
  ├─ [11] WaitForSingleObject (emergency_stop varsa 50 ms dilimli döngü; yoksa timeout_ms)
  │       ├─ emergency_triggered -> _terminate_and_verify_job_exit(mh_job) + force_cancel_readers=True -> EmergencyStopError
  │       ├─ WAIT_TIMEOUT / WAIT_FAILED / unexpected -> _terminate_and_verify_job_exit(mh_job)
  │       └─ WAIT_OBJECT_0 -> GetExitCodeProcess + ActiveProcesses==0 doğrulaması -> mh_job.close()
  ├─ [12] Normal çıkışta _stop_and_close_reader_pipe(mh_out_read, t_out) & _stop_and_close_reader_pipe(mh_err_read, t_err)
  └─ [13] finally:
          ├─ DeleteProcThreadAttributeList(attr_buf) (hata -> warning + cleanup_errors)
          ├─ mh_job hâlâ OWNED ise TerminateJobObject + mh_job.close()
          ├─ Kalan OWNED çocuk-ucu handle'lar kapatılır (double-close yok)
          ├─ Reader'lar henüz kapatılmadıysa _stop_and_close_reader_pipe() (YALNIZ thread öldüyse close!)
          ├─ mh_thread.close(); retain_process_handle==False ise mh_process.close()
          └─ cleanup_errors doluysa:
             ├─ main_exc varsa: main_exc.add_note(...) (birincil hata + winerr KORUNUR!)
             └─ main_exc yoksa: raise JobObjectError(...) (hatalı cleanup asla başarı diye dönülmez!)
```

---

## 2. Tam Handle Sahiplik Tablosu (Section 2.2)

| Handle | Kategori (`_ManagedHandle.category`) | Nerede Oluşturulur | Sahip (Owner) | Kim Kullanır | Normal Kapatma Yeri | Hata / İptal Kapatma Yeri | Double-Close Koruması |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `mh_job` | `job` | `CreateJobObjectW` (`L1214`) | `_run_in_job_core` | Job limit, assign, query, terminate | `_terminate_and_verify_job_exit` veya `normal_job_close` (`L1531`) | `finally` (yalnız `state == OWNED`, `L1580`) | `_ManagedHandle._lock` + `CLOSED`/`CLOSE_FAILED` |
| `mh_out_read` | `stdout_read` | `_create_inheritable_pipe` (`L1220`) | `_run_in_job_core` → `IN_USE` (`t_out`) | `t_out` (`_drain_pipe`) | `_stop_and_close_reader_pipe` (`normal_exit`, `L1534`) | `finally` → `_stop_and_close_reader_pipe` (thread ölmeden ASLA kapatılmaz) | `_ManagedHandle._lock` + `IN_USE` kapatma reddi |
| `mh_out_write` | `stdout_write` | `_create_inheritable_pipe` (`L1220`) | `_run_in_job_core` (devredilen uç) | Çocuk süreç `hStdOutput` | `post_create_process` (`L1343`) | `finally` (yalnız `CreateProcessW` öncesi hata olduysa, `L1598`) | `_ManagedHandle._lock` |
| `mh_err_read` | `stderr_read` | `_create_inheritable_pipe` (`L1226`) | `_run_in_job_core` → `IN_USE` (`t_err`) | `t_err` (`_drain_pipe`) | `_stop_and_close_reader_pipe` (`normal_exit`, `L1545`) | `finally` → `_stop_and_close_reader_pipe` (thread ölmeden ASLA kapatılmaz) | `_ManagedHandle._lock` + `IN_USE` kapatma reddi |
| `mh_err_write` | `stderr_write` | `_create_inheritable_pipe` (`L1226`) | `_run_in_job_core` (devredilen uç) | Çocuk süreç `hStdError` | `post_create_process` (`L1343`) | `finally` (yalnız `CreateProcessW` öncesi hata olduysa, `L1598`) | `_ManagedHandle._lock` |
| `mh_in_read` | `stdin_read` | `_create_inheritable_stdin_pipe` (AC, `L1233`) | `_run_in_job_core` (devredilen uç) | AppContainer çocuk `hStdInput` | `post_create_process` (`L1343`) | `finally` (yalnız `CreateProcessW` öncesi hata olduysa) | `_ManagedHandle._lock` |
| `mh_in_write` | `stdin_write` | `_create_inheritable_stdin_pipe` (AC, `L1233`) | `_run_in_job_core` | Ebeveyn (EOF için hemen kapatır) | `post_create_process` (`L1343`) | `finally` (yalnız `CreateProcessW` öncesi hata olduysa) | `_ManagedHandle._lock` |
| `mh_nul` | `stdin_nul` | `CreateFileW("NUL")` (Non-AC, `L1247`) | `_run_in_job_core` (devredilen uç) | Non-AC çocuk `hStdInput` | `post_create_process` (`L1343`) | `finally` (yalnız `CreateProcessW` öncesi hata olduysa) | `_ManagedHandle._lock` |
| `mh_process` | `process` | `CreateProcessW` (`pi.hProcess`, `L1349`) | `_run_in_job_core` (veya karantina) | Assign, Wait, ExitCode, Terminate | `finally` (`retain_process_handle=False`, `L1620`) | `finally` (`retain_process_handle=True` ise karantinada tutulur, `reconcile_quarantined_executions` kapatır) | `_ManagedHandle._lock` + `retain_process_handle` |
| `mh_thread` | `thread` | `CreateProcessW` (`pi.hThread`, `L1350`) | `_run_in_job_core` | `ResumeThread` | `finally` (`L1618`) | `finally` (`L1618`) | `_ManagedHandle._lock` |
| `attr_buf` | ProcThreadAttrList | `InitializeProcThreadAttributeList` (`L1273`) | `_run_in_job_core` | `STARTUPINFOEXW.lpAttributeList` | `finally` → `DeleteProcThreadAttributeList` (`L1570`) | `finally` (`L1570`) | `attr_list_initialized` bayrağı |

---

## 3. D4-A Bulgusu: `CreateProcessW` Error Capture Öncesi ve Sonrası (Section 3)

### Önceki Hatalı Davranış (Phase 21 / TDD RED ile Kanıtlandı)
Eski `windows_job.py:964-990` akışında `CreateProcessW` başarısız olduktan hemen sonra 5 adet `_close_handle_safe()` çağrısı yapılıyor ve **ancak bundan sonra** `ctypes.get_last_error()` okunuyordu.
- **TDD RED Kanıtı:** `test_p22b_d4a_create_process_preserves_original_winerr_even_when_close_handle_fails_and_clobbers_last_error` testinde `CreateProcessW` `winerr=5` (`ERROR_ACCESS_DENIED`) döndürdüğünde cleanup `CloseHandle` `winerr=6` (`ERROR_INVALID_HANDLE`) ile thread-local hata kodunu ezdi ve eski kod şu yanlış hatayı üretti:
  `AssertionError: assert 'winerr=5' in 'CreateProcessW başarısız (winerr=6).'`

### Yeni Sertleştirilmiş Davranış (`windows_job.py:1325-1347`)
1. `create_err = 0 if ok_proc else ctypes.get_last_error()` satırı `CreateProcessW` dönüşünden **hemen sonra**, herhangi bir cleanup Win32 API veya logging çağrısından **önce** çalışır (`P22B-01`).
2. `post_create_process` aşamasında kapatılan 5 handle (`mh_out_write`, `mh_err_write`, `mh_nul`, `mh_in_read`, `mh_in_write`) hata verse bile `create_err` etkilenmez; cleanup hataları `cleanup_errors` listesinde toplanır.
3. `JobObjectError(f"CreateProcessW başarısız (winerr={create_err}).")` birincil istisna olarak fırlatılır ve `finally:` içindeki ikincil cleanup hataları `main_exc.add_note(...)` ile zincirlenir (`P22B-02`).

---

## 4. `_close_handle_safe` Gözlemlenebilirliği ve Logger Güvenliği (Section 4)

`windows_job.py:644-678`:
- **Geçersiz/boş handle (`None`, `0`, `INVALID_HANDLE_VALUE`):** `CloseHandle` çağrılmadan `True` döner (gereksiz OS çağrısı yok).
- **`CloseHandle` `0` döndürdüğünde:** `winerr = ctypes.get_last_error()` derhal okunur; sırsız yapısal mesaj (`category`, `stage`, `winerr`, `corr`) `_log_warning_safe()` ile loglanır, `cleanup_errors` listesine eklenir ve `False` döner (`P22B-03`).
- **`CloseHandle` Python istisnası fırlattığında:** Yalnız `exc_type = type(exc).__name__` (ham mesaj/sır olmadan) `_log_warning_safe()` ile loglanır, `cleanup_errors` listesine eklenir ve `False` döner.
- **Logger istisnası dayanıklılığı (`P22B-04`):** `_log_warning_safe()` (`L623-628`) kendi `try / except Exception: pass` zırhına sahiptir; log handler/disk dolu istisnası ne cleanup döngüsünü kırar ne de birincil hatayı maskeler.
- **Sırsız teşhis (`P22B-20`):** Hiçbir uyarı mesajı veya exception note komut satırı argümanı, `vproof_*`, `atkt_*`, `ghp_*` veya `_process_secret` içermez.

---

## 5. Handle Sahiplik Durum Makinesi (`HandleState` & `_ManagedHandle`, Section 7)

`windows_job.py:238-249` ve `windows_job.py:681-790`:

```text
CREATED ──(init)──► OWNED ──(mark_in_use)──► IN_USE ──(mark_cancelling)──► CANCELLING_IO
                      │                         │                                │
                 (close)                (premature close                (mark_waiting)
                      ▼                    REFUSED!)                             ▼
                   CLOSING                      │                     WAITING_FOR_COMPLETION
                   ├──(ok)──► CLOSED            ▼                                │
                   └──(fail)─► CLOSE_FAILED  OWNERSHIP_UNCERTAIN ◄──(timeout)────┤
                                                                                 │
                                           OWNED ◄────(thread dead -> mark_owned)┘
```

### Zorlanan Değişmezler (Invariants)
1. **Thread-Safe Tek Kapatma (`P22B-06`):** `_ManagedHandle.close()` tüm durum geçişini ve `CloseHandle` çağrısını `self._lock` altında atomik yürütür. 8 eşzamanlı thread aynı handle üzerinde `close()` çağırsa bile `CloseHandle` **tam olarak 1 kez** çağrılır.
2. **Başarısız Kapatmada Yeniden Deneme Yasağı:** `CloseHandle` `0` döndürürse durum `CLOSE_FAILED` olur; sonraki `close()` çağrıları geri dönüştürülmüş (recycled) handle kapatma riskine karşı `CloseHandle` çağırmadan `False` döner.
3. **Aktif Kullanımda Kapatma Reddi (`P22B-08`):** Durum `IN_USE`, `CANCELLING_IO` veya `WAITING_FOR_COMPLETION` iken `close()` çağrılırsa `CloseHandle` **ASLA çağrılmaz**; durum `OWNERSHIP_UNCERTAIN` yapılır, uyarı loglanır ve `cleanup_errors`'a açık hata yazılır.
4. **Gerçek Windows 11 Handle Sızıntısı Ölçümü:** 10 ardışık canlı Windows 11 `run_in_job_object` yürütmesinde `GetProcessHandleCount` ölçümü: `before=123`, `after=123`, **`delta=0`**.

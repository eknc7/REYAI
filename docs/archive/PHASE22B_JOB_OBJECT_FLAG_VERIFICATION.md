# PHASE 22B — D4-B Job Object Flag Verification (`JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION`)

**Tarih (UTC):** 2026-12-03  
**Repository:** `M:\LocalAI\agent_system`  
**Host İşletim Sistemi:** Microsoft Windows 11 Home Single Language, Sürüm `10.0.26300`, Build `26300`, `64 bit` (`AMD64`)  
**Python / Pytest:** `Python 3.13.15` (`M:\LocalAI\.venv\Scripts\python.exe`), `pytest 9.2.0`

---

## 1. D4-B Teknik Kapsam ve Win32 ABI Doğrulaması (Section 6.1–6.2)

### 1.1 Sabit ve Yapı Boyutu
- **Yeni Sabit (`windows_job.py:215`):**
  ```python
  JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
  ```
- **Korunan Mevcut Sabitler (`windows_job.py:212-216`):**
  - `JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008`
  - `JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100`
  - `JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200`
  - `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000`
- **64-bit Windows ABI Doğrulaması (`ctypes`):**
  - `ctypes.sizeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION) == 144` bayt (x64 Windows SDK `winnt.h` ile birebir uyumlu).
  - `JOBOBJECT_BASIC_LIMIT_INFORMATION.LimitFlags.offset == 16` bayt.

### 1.2 Bitwise OR Bileşimi (`windows_job.py:793-818`)
```python
flags = (
    JOB_OBJECT_LIMIT_ACTIVE_PROCESS
    | JOB_OBJECT_LIMIT_PROCESS_MEMORY
    | JOB_OBJECT_LIMIT_JOB_MEMORY
    | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION
)
if limits.kill_on_close:
    flags |= JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
```
- `kill_on_close=True` iken beklenen `LimitFlags`: `0x00000008 | 0x00000100 | 0x00000200 | 0x00000400 | 0x00002000 = 0x00002708`.
- `kill_on_close=False` iken beklenen `LimitFlags`: `0x00000008 | 0x00000100 | 0x00000200 | 0x00000400 = 0x00000708`.
- `SetInformationJobObject` dönüş değeri her zaman fail-closed kontrol edilir (`P22B-15`); başarısız olursa `err = ctypes.get_last_error()` derhal yakalanır ve `JobObjectError("SetInformationJobObject(ExtendedLimit) başarısız (winerr=...).")` fırlatılır.

### 1.3 Query Doğrulama Yardımcısı (`windows_job.py:839-854`)
- `_query_job_extended_limits(api, h_job)` fonksiyonu eklendi:
  `QueryInformationJobObject(h_job, JobObjectExtendedLimitInformation, ctypes.byref(ext), ctypes.sizeof(ext), ctypes.byref(ret_len))` çağrısıyla çekirdeğin gerçekten uyguladığı `LimitFlags` bitmask'ini okur.
- Not: Mevcut Phase 17.1 mock fabrikaları (`tests/test_phase17_1_job_object.py:_fake_api_factory`) `QueryInformationJobObject` sahtesini yalnızca 48-baytlık `JobObjectBasicAccountingInformation` varsayarak cast ettiğinden `_configure_job_object` içinde ek query çağrısı yapılmamış, doğrulama ayrı `_query_job_extended_limits` yardımcısı ile gerçek Windows 11 entegrasyon testlerinde ve canlı kernel32 probe'unda doğrulanmıştır.

---

## 2. Kanıt Ayrımı: Mock Sözleşme Testi vs Gerçek Windows 11 Çekirdek Kanıtı (Section 6.3–6.5)

> **Dürüstlük İlkesi:** Mock testleri yalnızca Python yapı/bitmask sözleşmesini doğrular; gerçek OS davranış kanıtı değildir. Gerçek Windows 11 çekirdek kanıtları aşağıda ayrı tabloda ve gerçek ölçüm değerleriyle raporlanmıştır.

### 2.1 `[OFFLINE_MOCK_CONTRACT]` Sözleşme Kanıtları
- `test_p22b_d4b_flag_constant_struct_and_mock_set_information_preserves_existing_flags`:
  - `JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION == 0x00000400` doğrulandı.
  - `sizeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION) == 144` ve `LimitFlags.offset == 16` doğrulandı.
  - `kill_on_close=True` → `LimitFlags == 0x00002708` doğrulandı.
  - `kill_on_close=False` → `LimitFlags == 0x00000708` doğrulandı.
  - `SetInformationJobObject` `0` + `winerr=87` (`ERROR_INVALID_PARAMETER`) → fail-closed `JobObjectError` (`winerr=87`) doğrulandı.

### 2.2 `[WIN11_REAL_OS]` Gerçek Windows 11 Çekirdek Kanıtları
1. **Gerçek `CreateJobObjectW` + `SetInformationJobObject` + `QueryInformationJobObject` Probe (Build 26300):**
   ```text
   QUERY_EXT ok=True flags=0x00002708 die_bit=True kill_bit=True active_bit=True proc_mem_bit=True job_mem_bit=True err=0
   ```
   Windows 11 çekirdeği tüm 5 bayrağı (`0x00002708`) eksiksiz kabul etmiş ve `QueryInformationJobObject(JobObjectExtendedLimitInformation)` üzerinden birebir geri döndürmüştür.

2. **Gerçek Faulting Child (Native Unhandled Access Violation `0xC0000005`):**
   - İlk keşif notu: `ctypes.string_at(0)` CPython `_ctypes` SEH sarmalayıcısı (`__try/__except`) tarafından yakalanıp Python `OSError` (`rc=1`) ürettiği için gerçek native unhandled exception'ı test etmez.
   - Gerçek native unhandled exception için CPython'un `ctypes` SEH sarmalayıcısını aşan `faulthandler._read_null()` kullanılmıştır.
   - **Canlı Windows 11 Ölçümü (`timeout_sec=5.0`):**
     ```text
     NATIVE_AV rc=0xC0000005 timed_out=False ms=52.2 stderr=''
     ```
   - Çocuk süreç, Windows Error Reporting (WER) diyaloğu veya 5 saniyelik timeout beklemesine girmeden **`52.2 ms`** içinde doğrudan NTSTATUS `0xC0000005` (`EXCEPTION_ACCESS_VIOLATION`) ile sonlanmıştır.
   - Bu davranış `tests/test_phase22b_windows_job_hardening.py::test_win_real_p22b_job_object_die_on_unhandled_exception_query_and_crash_behavior` içinde otomatik regresyon testi olarak kalıcılaştırılmıştır.

3. **Gerçek Windows 11 Handle Sızıntısı Ölçümü:**
   ```text
   HANDLE_LEAK_10_RUNS before=123 after=123 delta=0
   ```
   10 ardışık canlı `run_in_job_object` çalışmasında sıfır handle sızıntısı doğrulanmıştır.

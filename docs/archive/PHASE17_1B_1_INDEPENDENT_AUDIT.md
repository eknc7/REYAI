# PHASE 17.1B-1 — BAĞIMSIZ GÜVENLİK VE KOD DOĞRULAMA DENETİM RAPORU

**Proje:** `M:\LocalAI\agent_system`  
**Denetlenen Kapsam:** Phase 17.1B-1 (`windows_job.py`, `tests/test_phase17_1_job_object.py`, `PHASE17_1B_1_HANDLE_LIST_REPORT.md` ve Git çalışma ağacı)  
**Denetim Türü:** Salt-okunur bağımsız kod, ABI, hata yolu, handle sızıntısı ve Git bütünlüğü denetimi *(hiçbir `.py`, test, config veya mevcut rapor dosyası değiştirilmemiştir; stage/commit/push yapılmamıştır)*  
**Konak Ortam:** `Microsoft Windows 11 Home` (`win32`, x64, Python `3.13.15` — `M:\LocalAI\.venv\Scripts\python.exe`)  
**Tarih:** `2026-11-29`

---

## Yönetici Özeti ve Nihai Karar

### Nihai Karar: **PASS**

Phase 17.1B-1 (`STARTUPINFOEXW` ve `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` entegrasyonu) mevcut Windows Job Object mimarisini (`CREATE_SUSPENDED -> AssignProcessToJobObject -> ResumeThread`, kaynak limitleri ve fail-closed davranış) bozmadan güvenli şekilde tamamlanmıştır.

Kod incelemesi ve denetim sırasında çalıştırılan bağımsız pozitif-kontrol/soket/eşzamanlılık deneyleri sonucunda **`CRITICAL` (0)**, **`HIGH` (0)** ve **`MEDIUM` (0)** seviyesinde hiçbir açık bulunmamıştır. Yalnızca **`LOW` (4)** seviyesinde savunma-derinliği iyileştirmesi ve test kapsamı güçlendirme önerisi tespit edilmiştir; bunlar Phase 17.1B-1'in temel güvenlik garantisini zedelemediğinden Phase 17.1B-2 öncesinde engelleyici değildir.

---

## 1. Kod İncelemesi (`windows_job.py` & `tests/test_phase17_1_job_object.py`)

Aşağıda denetim kapsamında incelenen tüm teknik başlıklar dosya, satır aralığı, sınıflandırma, teknik gerekçe ve kanıtıyla sunulmuştur.

### 1.1 `STARTUPINFOEXW` ctypes Yapısı ve Bellek Hizalaması — **PASS**
- **Konum:** `windows_job.py:133-163`, `windows_job.py:261-273`
- **Gerekçe:** `STARTUPINFOEXW`, ilk alan olarak eksiksiz `STARTUPINFOW` ve ikinci alan olarak `wt.LPVOID` (`lpAttributeList`) içerir. `CreateProcessW.argtypes` içinde 9. parametre `wt.LPVOID` olarak güncellenmiş, `si_ex.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)` (`639. satır`) atanmıştır.
- **Bağımsız Doğrulama Kanıtı (64-bit Python 3.13.15):**
  - `pointer_bits=64`, `sizeof(STARTUPINFOW)=104`, `sizeof(STARTUPINFOEXW)=112`, `STARTUPINFOEXW.lpAttributeList.offset=104` (Win64 ABI ile birebir hizalı).

### 1.2 `InitializeProcThreadAttributeList` Boyut Sorgusu ve Buffer Yönetimi — **PASS**
- **Konum:** `windows_job.py:275-281`, `windows_job.py:575-620`
- **Gerekçe:** İki aşamalı Win32 deseni doğru uygulanmıştır: önce `None` buffer ile boyut sorgulanır (`attr_size: c_size_t`), `attr_size.value <= 0` ise `JobObjectError` fırlatılır (`609-613`); ardından `(ctypes.c_ubyte * int(attr_size.value))()` ayrılıp ikinci kez çağrılır, başarısızlıkta `JobObjectError` fırlatılır (`615-619`). Yalnız ikinci çağrı başarılı olduktan sonra `attr_list_initialized = True` işaretlenir (`620`), böylece başlatılmamış bellek üzerinde `DeleteProcThreadAttributeList` çağrılması önlenir.
- **Bağımsız Doğrulama Kanıtı:** Canlı `InitializeProcThreadAttributeList(None, 1, ...)` çağrısı beklendiği gibi `ok=0, err=122 (ERROR_INSUFFICIENT_BUFFER), required_bytes=48` döndürdü.

### 1.3 `UpdateProcThreadAttribute` Parametreleri ve `HANDLE_LIST` Boyutu — **PASS**
- **Konum:** `windows_job.py:102`, `windows_job.py:283-292`, `windows_job.py:432-445`, `windows_job.py:606`, `windows_job.py:623-636`
- **Gerekçe:** `PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002` doğrudur. `argtypes` içinde `Attribute` ve `cbSize` 64-bit uyumlu `ctypes.c_size_t` olarak tanımlanmıştır (`286, 288`). İzin verilen handle'lar `_deduplicate_valid_handles([h_nul, h_out_write, h_err_write])` ile `0` / `INVALID_HANDLE_VALUE` (`0xffffffffffffffff`) ve yineleme hatalarına karşı doğrulandıktan sonra `(wt.HANDLE * len(allowed_handles))(*allowed_handles)` dizisine konur ve `ctypes.sizeof(handle_array)` (`3 * 8 = 24` bayt) geçirilir.

### 1.4 Handle Dizisinin Yaşam Süresi ve Pointer Güvenliği — **PASS**
- **Konum:** `windows_job.py:622-668`, `windows_job.py:762-767`
- **Gerekçe:** Windows `UpdateProcThreadAttribute`, `handle_array` içeriğini kopyalamaz, işaretçi saklar (`CreateProcessW` ve `DeleteProcThreadAttributeList` bitene dek dizinin canlı kalması zorunludur). `handle_array` ve `attr_buf`, `run_in_job_object` yığın çerçevesinde yerel değişken olduğu için hem `CreateProcessW` (`657-668`) hem de `finally` bloğundaki `DeleteProcThreadAttributeList(attr_buf)` (`763-767`) boyunca Python GC tarafından serbest bırakılmaz.

### 1.5 `bInheritHandles=True` ile `HANDLE_LIST` Kullanımı ve İzinli Handle Kalıtımı — **PASS**
- **Konum:** `windows_job.py:497-511`, `windows_job.py:586-604`, `windows_job.py:638-668`
- **Gerekçe:** `CreateProcessW` çağrısında `bInheritHandles=True` (`662. satır`) ve `EXTENDED_STARTUPINFO_PRESENT` (`0x00080000`, `654. satır`) birlikte kullanılmıştır. Listedeki her üç handle da gerçekten kalıtsal olarak açılmıştır: `h_out_write` ve `h_err_write` `_create_inheritable_pipe` içinde `SECURITY_ATTRIBUTES(bInheritHandle=True)` ile (`501`), `h_nul` ise `sa_nul.bInheritHandle = True` ile (`592`). Okuma uçları `h_out_read` ve `h_err_read` ise `SetHandleInformation(..., HANDLE_FLAG_INHERIT, 0)` ile kalıtsız yapılmıştır (`506`).
- **Test Kanıtı:** `test_win_real_allowed_stdio_handles_transfer_cleanly` (`PASSED`).

### 1.6 İzin Verilmeyen Handle'ların Çocuk Sürece Aktarılmaması — **PASS**
- **Konum:** `windows_job.py:623-668`; `tests/test_phase17_1_job_object.py:74-131`
- **Gerekçe & Bağımsız Kontrol Deneyi:** Mevcut pytest testi `sys.executable` (`.venv` launcher) ile geçtiği için denetimde ayrıca **`sys._base_executable`** (doğrudan `Python313\python.exe`) kullanılarak hem pozitif kontrol (`subprocess.run(..., close_fds=False)`) hem dosya hem de soket handle'ı canlı test edildi:
  - Pozitif kontrol (dosya, `HANDLE_LIST` yok): `FILE_OK=True WINERR=0 DATA=b'AUDIT_HANDLE_CONTROL_SECRET'` (sızıntı gerçekleşti).
  - `run_in_job_object([sys._base_executable, ...])` (dosya): `FILE_OK=False WINERR=6 (ERROR_INVALID_HANDLE) DATA=b''` (engellendi).
  - Pozitif kontrol (soket, `set_inheritable(True)`, `HANDLE_LIST` yok): `SOCK_HANDLE_OK=True WINERR=0` (sızıntı gerçekleşti).
  - `run_in_job_object([sys._base_executable, ...])` (soket): `SOCK_HANDLE_OK=False WINERR=6` (engellendi).

### 1.7 `CreateProcessW` Başarısızlığında Kaynak Temizliği — **PASS**
- **Konum:** `windows_job.py:669-679`, `windows_job.py:762-780`
- **Gerekçe:** `CreateProcessW` hemen sonrasında ebeveyn yazma uçları (`h_out_write`, `h_err_write`, `h_nul`) kapatılıp `None` atanır (`670-675`); `not ok_proc` durumunda `JobObjectError` fırlatılır (`679`) ve `finally` bloğu `DeleteProcThreadAttributeList`, `TerminateJobObject` + `_close_handle_safe(h_out_read, h_err_read, h_job)` ile tüm kaynakları kapatır (`763-780`).

### 1.8 `AssignProcessToJobObject` Başarısızlığında Askıdaki Sürecin Sonlandırılması — **PASS**
- **Konum:** `windows_job.py:650-655`, `windows_job.py:684-695`
- **Gerekçe:** Süreç `CREATE_SUSPENDED` ile başlatılır; `AssignProcessToJobObject` başarısız olursa `api.TerminateProcess(h_process, 1)` doğrudan çağrılır ve `JobObjectError` yükseltilir. `ResumeThread` çağrısına (`712`) asla ulaşılmaz. `finally` `DeleteProcThreadAttributeList` ile tüm handle'ları kapatır.
- **Test Kanıtı:** `test_mock_assign_process_failure_terminates_without_resume` (`PASSED`).

### 1.9 `ResumeThread` Hata Durumu ve Pipe Reader Thread Kapanış Sırası — **LOW**
- **Konum:** `windows_job.py:697-716`, `windows_job.py:762-780`
- **Durum:** `ResumeThread` `0xFFFFFFFF` döndürürse `api.TerminateJobObject(h_job, 1)` ile askıdaki süreç öldürülür ve `JobObjectError` fırlatılır; `finally` içinde `h_thread`, `h_process`, `h_out_read`, `h_err_read`, `h_job` kapatılır (handle veya canlı süreç kalmaz).
- **LOW Bulgu (L-01 — Hata Yolunda `t_out.join` / `t_err.join` Eksikliği):** `t_out` ve `t_err` daemon thread'leri `709-710. satırlarda`, `ResumeThread` çağrısından **önce** başlatılmaktadır. Normal dönüş yolunda (`740-744`) önce `h_job` kapatılıp ardından `t_out.join(timeout=2.0)` beklenir ve en son `finally` `h_out_read`/`h_err_read` handle'larını kapatır. Ancak `ResumeThread` (`716`) veya `WaitForSingleObject == WAIT_FAILED` (`731`) hata yollarında `finally` blokta `t_out.join()` beklemeden doğrudan `CloseHandle(h_out_read)` / `CloseHandle(h_err_read)` çağrılır; nadir bir zamanlamada reader thread'in `ReadFile` çağrısı ile `CloseHandle` yarışabilir.
- **Öneri:** `ResumeThread` veya `WAIT_FAILED` durumunda `TerminateJobObject` + `_close_handle_safe(h_job)` sonrası kısa bir `t_out.join(timeout=1.0)` / `t_err.join(timeout=1.0)` eklenmesi (veya `t_out`/`t_err`'nin `ResumeThread` sonrasında değil hata güvenli sırayla katılması).

### 1.10 Pipe Okuma/Yazma Uçlarının Kapanış Zamanlaması ve Deadlock Önlemi — **PASS**
- **Konum:** `windows_job.py:514-543`, `windows_job.py:669-675`, `windows_job.py:739-744`
- **Gerekçe:** `h_out_write`, `h_err_write` ve `h_nul` ebeveyn kopyaları `CreateProcessW` hemen ardından kapatıldığı için (`670-675`) çocuk ve Job kapandığında pipe EOF'u garantilenir. `_drain_pipe` (`514-543`) `max_bytes` sonrası veriyi atarak EOF'a kadar okumayı sürdürür.
- **Test Kanıtı:** `test_win_real_pipe_drain_exceeding_max_output_bytes_no_deadlock` (`PASSED`).

### 1.11 Çoklu Thread ve Eşzamanlı Alt Süreç Oluşturma — **PASS** *(İki Minör **LOW** Notla)*
- **Konum:** `windows_job.py:217-390`, `windows_job.py:565-675`
- **Gerekçe & Kanıt:** `run_in_job_object()` içindeki Job, pipe, `attr_buf`, `handle_array`, `si_ex` ve `out_sink`/`err_sink` nesnelerinin tamamı çağrıya özel yerel değişkenlerdir. Denetimde `ThreadPoolExecutor(max_workers=4)` ile aynı anda 8 `run_in_job_object([sys._base_executable, ...])` çağrısı eşzamanlı koşturulmuş ve **`CONCURRENT_ALL_OK=True`** (sıfır çıktı karışması, sıfır hata) doğrulanmıştır.
- **LOW Bulgu (L-02 — `_Win32API.__init__` Global `WinDLL` Mutasyonu):** `_get_win32_api()` (`389-390`) her çağrıda `ctypes.WinDLL("kernel32", use_last_error=True)` döndürür; Python bu `WinDLL` nesnesini süreç çapında önbelleklediği için farklı thread'ler aynı `k32.<Func>.argtypes`/`restype` alanlarına eşzamanlı tekrar atama yapar. Şu an atanan imzalar özdeş olduğu için pratikte zararsızdır, yine de `_Win32API` çekirdeğinin kilitli tekil (singleton) başlatılması daha temizdir.
- **LOW Bulgu (L-03 — Ebeveyn Süreçteki Harici `CreateProcess` ile Kalıtsal Pencere):** `windows_job.py` kendi çağrılarında `HANDLE_LIST` ile başka thread'lerin pipe'larını devralmaz; ancak aynı Python süreci içinde *başka* bir modül `HANDLE_LIST` kullanmaksızın `bInheritHandles=True` ile süreç doğurursa (`lines 586-675` arasındaki milisaniyelik pencerede), o harici süreç o an açık pipe yazma uçlarını miras alabilir. `agent_system` içindeki tüm sandbox çağrıları `run_in_job_object` üzerinden geçtiği için mevcut mimaride kapalıdır.

---

## 2. Kritik Güvenlik Senaryoları (7 Soruya Kod ve Test Kanıtlı Yanıt)

1. **`HANDLE_LIST` yanlışlıkla boş veya eksik hazırlanırsa süreç çalışabilir mi?**  
   **Hayır.** `_deduplicate_valid_handles` (`windows_job.py:432-445`) herhangi bir geçersiz (`0` veya `INVALID_HANDLE_VALUE`) ya da boş liste durumunda `CreateProcessW` çağrılmadan önce `JobObjectError` fırlatır. Üç stdio ucundan biri eksik açılırsa `CreatePipe`/`CreateFileW` aşamasında (`504-511`, `602-604`) fail-closed hata döner; `InitializeProcThreadAttributeList` veya `UpdateProcThreadAttribute` başarısızlığında (`609-636`) süreç hiç başlatılmaz (`test_mock_initialize_attr_list_failure_raises_fail_closed`, `test_mock_update_handle_list_failure_cleans_up_and_raises`).
2. **Attribute list oluşturulduktan sonra herhangi bir hata oluşursa bellek sızıntısı mümkün mü?**  
   **Hayır (normal ve test edilen tüm hata yollarında).** `attr_list_initialized` bayrağı `620. satırda` set edildikten sonra ister `UpdateProcThreadAttribute` ister `CreateProcessW` ister `AssignProcessToJobObject` ister `ResumeThread` başarısız olsun `finally` bloğu (`763-767`) her zaman `api.DeleteProcThreadAttributeList(attr_buf)` çağırır ve çekirdeğin öznitelik listesi için ayırdığı dahili belleği serbest bırakır.
3. **`AssignProcessToJobObject` başarısızlığında çocuk süreç çalışmaya başlayabilir mi?**  
   **Hayır.** Süreç `CREATE_SUSPENDED` (`651`) ile askıda oluşturulur; `AssignProcessToJobObject` (`684`) başarısız olursa `api.TerminateProcess(h_process, 1)` (`686`) ile öldürülür ve `JobObjectError` (`692`) yükseltilir — `ResumeThread` (`712`) asla çağrılmaz (`test_mock_assign_process_failure_terminates_without_resume`).
4. **`ResumeThread` başarısızlığında süreç ve handle'lar temizleniyor mu?**  
   **Süreç ve tüm Win32 handle'ları temizleniyor; yalnız L-01 minör thread-join notu var.** `prev_suspend == 0xFFFFFFFF` (`713`) durumunda `api.TerminateJobObject(h_job, 1)` (`715`) askıdaki süreci yok eder ve `finally` bloğu (`763-780`) `DeleteProcThreadAttributeList` + tüm process/thread/pipe/job handle'larını kapatır. *(Not: L-01 kapsamında `t_out`/`t_err` daemon thread'lerinin `CloseHandle(h_out_read)` öncesinde kısa `join` edilmesi önerilir.)*
5. **Ebeveyn süreçteki başka bir inheritable dosya veya socket handle'ı çocuk sürece sızabilir mi?**  
   **`run_in_job_object()` alt sürecine sızamaz.** Kodda `HANDLE_LIST` yalnız `[h_nul, h_out_write, h_err_write]` içerir (`606, 623-636`). Denetimde gerçek Windows 11 Home üzerinde `sys._base_executable` ile hem kalıtsal dosya handle'ı (`AUDIT_HANDLE_CONTROL_SECRET`) hem kalıtsal TCP socket handle'ı test edildi: `HANDLE_LIST` olmadan ikisi de çocuğa sızarken (`WINERR=0`), `run_in_job_object()` ikisini de **`WINERR=6 (ERROR_INVALID_HANDLE)`** ile engelledi.
6. **Aynı anda iki thread `run_in_job_object()` çağırırsa handle listeleri birbirine karışabilir mi?**  
   **Hayır.** Tüm Job, pipe, `allowed_handles`, `handle_array`, `attr_buf` ve `si_ex` nesneleri çağrıya özel yerel değişkenlerdir (`564-668`). Bağımsız denetimde 4 worker thread ile paralel çalıştırılan 8 `run_in_job_object()` çağrısının tamamı (`CONCURRENT_ALL_OK=True`) çıktıları karıştırmadan ve `handle_list_enforced=True` ile başarıyla tamamlandı.
7. **`JobRunResult.handle_list_enforced=True` yalnızca gerçekten başarılı `HANDLE_LIST` uygulamasından sonra mı döndürülüyor?**  
   **Evet.** `JobRunResult` varsayılanı `handle_list_enforced: bool = False` (`92. satır`) olarak tanımlıdır ve `True` değeri **yalnızca** `InitializeProcThreadAttributeList`, `UpdateProcThreadAttribute(PROC_THREAD_ATTRIBUTE_HANDLE_LIST)`, `CreateProcessW(EXTENDED_STARTUPINFO_PRESENT)` ve Job yürütmesinin eksiksiz tamamlandığı `760. satırda` döndürülür. Herhangi bir önceki aşama hata verirse `JobObjectError` fırlatıldığı için `handle_list_enforced=True` sahte biçimde üretilemez.

---

## 3. Testlerin Değerlendirilmesi (`tests/test_phase17_1_job_object.py`)

Mevcut 15 testin tamamı geçmektedir (`9` gerçek Windows 11 Home testi + `6` mock/fail-closed testi; tam offline regresyon `140 passed, 6 deselected`). Bununla birlikte denetim aşağıdaki **LOW** düzeyli eksik test senaryolarını belirlemiştir (**mevcut test dosyalarına dokunulmamıştır**; bunlar Phase 17.1B-2 sırasında eklenebilir):

1. **`test_win_real_unlisted_inheritable_handle_blocked` için Pozitif Kontrol & `sys._base_executable`:** Mevcut test `sys.executable` (`.venv` launcher) kullanmaktadır; doğrudan `sys._base_executable` üzerinde `HANDLE_LIST` dışı pozitif kontrol ve kalıtsal `socket` testi eklenmelidir *(denetim probuyla harici olarak doğrulandı)*.
2. **`ResumeThread` Başarısızlığı (`0xFFFFFFFF`) Mock Testi:** `TerminateJobObject` + `DeleteProcThreadAttributeList` + tüm handle kapanışını doğrulayan test henüz yok.
3. **`CreateProcessW` Başarısızlığı (`return 0`) Mock Testi:** `DeleteProcThreadAttributeList` + pipe/NUL/Job handle temizliğini doğrudan doğrulayan test eksik.
4. **`InitializeProcThreadAttributeList` İkinci Çağrı Hatası Mock Testi:** İlk çağrı boyut döndürüp (`48`), ikinci çağrı `0` döndürdüğünde `DeleteProcThreadAttributeList`'in **çağrılmadığını** (`assert_not_called()`) doğrulayan test eksik.
5. **`_deduplicate_valid_handles` Birim Testleri:** `0`, `INVALID_HANDLE_VALUE`, boş liste ve yinelenen handle durumu testleri eksik.
6. **Eşzamanlı Çoklu Thread `run_in_job_object` Regresyon Testi:** `ThreadPoolExecutor` ile eşzamanlı yürütme testi kalıcı test dosyasında henüz yok *(denetim probuyla harici olarak doğrulandı)*.

---

## 4. Git Bütünlüğü ve Çalışma Ağacı Doğrulaması

`git` salt-okunur sorgu çıktıları:
- **Aktif Branch:** `phase17.1-job-object`
- **Aktif HEAD:** `af2572df561e15b99131fc67180307521940c195` (`chore(agent-system): establish phase 17.0 verified baseline`) — *Stage, commit veya push yapılmamıştır.*
- **`windows_job.py` neden untracked (`??`)?** `git ls-files windows_job.py` boş döner; dosya Phase 17.0 baseline commit'inden (`af2572d`) sonra **Phase 17.1A** sırasında yeni oluşturulduğu ve proje kuralları gereği Phase 17.1 çalışması henüz commitlenmediği için untracked durumdadır.
- **`tests/test_phase17_1_job_object.py` neden untracked (`??`)?** Aynı şekilde **Phase 17.1A**'da yeni oluşturulduğu ve henüz commitlenmediği için untracked'dır (`git ls-files` boş).
- **Phase 17.1A Değişiklikleri Korunuyor mu?** **Evet.** `git diff --stat` yalnız `code_validator.py` (`60` satır fark) ve `engineering_runner.py` (`17` satır fark) dosyalarını gösterir; Phase 17.1B-1 bu dosyalara dokunmamıştır.
- **Önceki Raporlar ve Tasarım Belgeleri Korunuyor mu?** **Evet.** `PHASE17_0_BASELINE_REPORT.md` (committed), `PHASE17_OPEN_SOURCE_BENCHMARK.md`, `PHASE17_1B_APPCONTAINER_DESIGN.md` ve `PHASE17_1B_1_HANDLE_LIST_REPORT.md` eksiksiz mevcuttur.
- **Çalışma Ağacında Beklenmeyen Değişiklik:** Yok; yalnızca bu denetim raporu (`PHASE17_1B_1_INDEPENDENT_AUDIT.md`) eklenecektir.

---

## 5. Bulgu Özeti Tablosu

| ID | Seviye | Konum | Özet | Durum |
|---|---|---|---|---|
| **A-01** | **PASS** | `windows_job.py:133-163, 261-296, 606-668` | `STARTUPINFOEXW` x64 düzeni (`112B/offset 104`), `InitializeProcThreadAttributeList`, `UpdateProcThreadAttribute(HANDLE_LIST)`, ömür güvenliği, `DeleteProcThreadAttributeList` temizliği | Canlı ABI & Mock doğrulandı |
| **A-02** | **PASS** | `windows_job.py:432-445, 497-511, 586-675` | Yalnız 3 inheritable stdio ucunun (`h_nul`, `h_out_write`, `h_err_write`) beyaz listeye alınması; istenmeyen dosya ve soket handle'larının engellenmesi (`WINERR=6`) | Canlı pozitif kontrollü doğrulandı |
| **A-03** | **PASS** | `windows_job.py:684-695, 762-780` | `CREATE_SUSPENDED -> AssignProcessToJobObject -> ResumeThread` akışı, fail-closed sonlandırma, pipe drenajı ve sıfır handle sızıntısı | `15/15` + `140/140` offline test |
| **L-01** | **LOW** | `windows_job.py:699-716, 762-780` | `ResumeThread` veya `WAIT_FAILED` hata yollarında `t_out`/`t_err` daemon thread'leri `CloseHandle(h_out_read)` öncesinde `join` edilmiyor | Faz 17.1B-2'de iyileştirilebilir |
| **L-02** | **LOW** | `windows_job.py:220-326` | `_Win32API.__init__()` süreç önbellekli `WinDLL("kernel32")` üzerinde her çağrıda `.argtypes`/`.restype` yeniden atıyor | Faz 17.1B-2'de tekil kilitle temizlenebilir |
| **L-03** | **LOW** | `windows_job.py:586-675` | Ebeveynde farklı bir modül `HANDLE_LIST` kullanmadan `bInheritHandles=True` süreç başlatırsa o kısa pencerede açık pipe ucu devralabilir (`run_in_job_object` etkilenmez) | Mimari sınır notu |
| **L-04** | **LOW** | `tests/test_phase17_1_job_object.py:74-131, 363-417` | `sys._base_executable` pozitif kontrol/soket testi, `ResumeThread`/`CreateProcessW`/2. `InitializeProcThreadAttributeList` hata mock testleri, `_deduplicate_valid_handles` ve eşzamanlılık testi eksik | Önerilen ek testler (Section 3) |

---

## Nihai Denetim Kararı

**KARAR: `PASS`** — Phase 17.1B-1 güvenle tamamlanmıştır. Mevcut Job Object korumaları bozulmamış, `STARTUPINFOEXW` + `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` mekanizması gerçek Windows 11 Home üzerinde dosya ve soket handle sızıntısını kesmiş (`WINERR=6`), fail-closed hata yolları ve bellek/handle temizliği doğrulanmıştır. Phase 17.1B-2 (`windows_appcontainer.py`) uygulamasına geçilebilir *(uygulamaya bu denetim kapsamında başlanmamıştır)*.

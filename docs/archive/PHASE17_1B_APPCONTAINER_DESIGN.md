# PHASE 17.1B — WINDOWS APPCONTAINER MİMARİ TASARIMI VE UYUMLULUK RAPORU

**Proje:** `M:\LocalAI\agent_system` (`phase17.1-job-object` dalı)  
**Aşama:** Phase 17.1B *(Yalnızca araştırma, güvenli geçici ortam uyumluluk deneyi ve mimari tasarım — hiçbir `.py`, test veya `config.json` dosyası değiştirilmemiştir)*  
**Tarih:** `2026-11-29`  
**Doğrulanan Hedef Sistem:** `Microsoft Windows 11 Home Single Language (10.0.26300, Build 26300, x64)` — Standart kullanıcı (`IsUserAnAdmin() == False`)  
**Ana Referans:** [`openai/codex` (`codex-rs/windows-sandbox-rs`)](https://github.com/openai/codex/tree/main/codex-rs/windows-sandbox-rs)  
**İkincil Referanslar:** [`TarunKurella/sandboxrs-windows`](https://github.com/TarunKurella/sandboxrs-windows), [`rymorrisj/wincage`](https://github.com/rymorrisj/wincage)

---

## Yönetici Özeti

Phase 17.1A ile `windows_job.py` devreye alınmış ve süreç yaşam döngüsü, bellek, CPU ve aktif süreç sayısı sınırları gerçek Windows 11 Home üzerinde doğrulanmıştır. Ancak `windows_job.py` dokümantasyonunda da belirtildiği üzere Windows Job Object tek başına **dosya sistemi, kullanıcı profili/sır dosyaları, ağ erişimi veya handle sızıntısı izolasyonu sağlamaz**.

Bu tasarım belgesi, yönetici yetkisi gerektirmeyen (**non-admin**) Windows 11 Home ortamında `agent_system` kod doğrulama ve test çalıştırma alt süreçlerini **Windows AppContainer + En Az Yetki ACL + `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` + Mevcut `windows_job.py` Job Object** katmanlarıyla tam fail-closed bir kum havuzuna almak için hazırlanmıştır. Tasarımdaki tüm çekirdek mekanizmalar, gerçek kullanıcı dosyalarına ve gerçek ACL'lere dokunulmadan, yalnızca `%TEMP%\p17_1b_probe_*` altındaki sentetik klasörlerde çalıştırılan canlı Win32 API deneyleriyle doğrulanmıştır.

### Kritik Mimari Bulgular
1. **Codex (`windows-sandbox-rs`) ile Kritik Fark:** Kaynak kod incelemesi, güncel `openai/codex` Windows sandbox uygulamasının `CreateAppContainerProfile` yerine iki katmanlı bir **Restricted Token (`CreateRestrictedToken`) + Capability SID (`cap.rs`) + ACL (`acl.rs`)** modeli kullandığını ortaya koymuştur: yükseltilmemiş (legacy) modda ağ yalnızca ortam değişkeni/stub (`env.rs`) ile kısıtlanır; çekirdek düzeyinde ağ blokajı (`wfp.rs` Windows Filtering Platform) ve güçlü okuma izolasyonu (`hide_users.rs`) yalnızca yerel hizmet hesapları kuran **yönetici yetkili** (`codex-windows-sandbox-setup`) kurulum modunda elde edilir. Bizim Windows 11 Home standart kullanıcı hedefimiz için **sıfır capability'li AppContainer (`CapabilityCount=0`)**, yönetici yetkisi gerektirmeden hem dış ağ/DNS/loopback blokajını hem de varsayılan-kapalı (default-deny) dosya sistemi izolasyonunu çekirdek düzeyinde sağlar.
2. **Windows 11 Home Python Çalıştırma Engeli (Canlı Kanıtlandı):** Mevcut Python (`C:\Users\ekncj\AppData\Local\Programs\Python\Python313`) ve sanal ortam (`M:\LocalAI\.venv`) kullanıcı profili altında yer aldığı ve `S-1-15-2-1` (`ALL APPLICATION PACKAGES`) `RX` izni taşımadığı için AppContainer içinden doğrudan çalıştırıldığında `python313.dll` yüklenememekte (`0xC0000135`) veya `pyvenv.cfg` açılamamaktadır (`rc=106, Erişim engellendi`). Bu bulgu, üretim uygulamasında `%USERPROFILE%` ACL'lerini gevşetmeden **yalıtılmış/geçici salt-okunur Python çalışma zamanı hazırlama** veya **yalnızca hedefli AppContainer `RX` kapsamı** gerekliliğini netleştirmiştir.
3. **AppContainer Ortam Bloğu ve Masaüstü Zorunluluğu (Canlı Kanıtlandı):** Kısıtlı ortam bloğunda `LOCALAPPDATA` ve `USERPROFILE` değişkenleri eksik bırakıldığında `CreateProcessW` `winerr=203` (`ERROR_ENVVAR_NOT_FOUND`) hatası vermektedir; bu değişkenlerin **gerçek kullanıcı profili yerine geçici sandbox workspace yoluna** yönlendirilmesi hem hatayı giderir hem de gerçek profil yolunu gizler. Ayrıca `powershell.exe` gibi ikililer `lpDesktop` boş bırakıldığında `0xC0000142` (`STATUS_DLL_INIT_FAILED`) verirken `"Winsta0\Default"` atamasıyla `rc=0` ile çalışmıştır.

---

## 1. Codex mimarisiyle karşılaştırma

Aşağıdaki karşılaştırma, `M:\LocalAI\agent_system` mevcut durumu, `openai/codex/codex-rs/windows-sandbox-rs` kaynak kodu (`lib.rs`, `token.rs`, `cap.rs`, `proc_thread_attr.rs`, `process.rs`, `acl.rs`, `deny_read_acl.rs`, `no_reparse_dir.rs`, `wfp.rs`, `desktop.rs`, `env.rs`) ve önerilen Phase 17.1B hedef mimarisi arasında doğrudan kod düzeyinde yapılmıştır.

| Mimari Boyut | `agent_system` Mevcut (Phase 17.1A) | `openai/codex` (`codex-rs/windows-sandbox-rs`) | Phase 17.1B Önerilen Mimari (`agent_system`) |
|---|---|---|---|
| **Güvenlik Token Modeli** | Tam kullanıcı token'ı (yalnızca `windows_job.py` kaynak limiti) | **Restricted Token** (`token.rs`: `CreateRestrictedToken` + `DISABLE_MAX_PRIVILEGE \| LUA_TOKEN \| WRITE_RESTRICTED`) + rasgele `CapSids` (`S-1-5-21-*`) | **AppContainer Token** (`CreateAppContainerProfile` + `SECURITY_CAPABILITIES`, `CapabilityCount=0`, `S-1-15-2-*` + `S-1-16-4096` Low IL) |
| **Yönetici Yetkisi İhtiyacı** | Gerekmez (`IsUserAnAdmin() == False`) | Yükseltilmemiş (legacy) mod admin istemez; tam ağ+okuma izolasyonlu (elevated) mod local sandbox hesapları + WFP servisi için **Admin ister** | **Kesinlikle gerekmez** (tüm AppContainer profil/ACL/Job işlemleri standart kullanıcı ile çalışır) |
| **Dosya Sistemi İzolasyonu** | Uygulama katmanı (`PermissionManager` + `FileOperations` + geçici sandbox kopya); OS ACL yok | `acl.rs` + `deny_read_acl.rs` + `deny_read_resolver.rs` + `workspace_acl.rs`: mevcut ve gelecek gizli yollara explicit `DENY_ACCESS` ACE; yazma köklerine `cap_sid` allow ACE | **Varsayılan-Kapalı (Default-Deny) AppContainer ACL:** yalnızca geçici `workspace/`'e AppContainer SID ile R/W, salt-okunur Python runtime'a `RX`; kullanıcı profili, `.env`, `.ssh`, `config.json` otomatik reddedilir |
| **Reparse Point / Junction Koruması** | `PermissionManager._resolve_real` ve `code_validator.py` (`is_symlink()`) ile tarama sırasında atlama | `no_reparse_dir.rs` (`NtCreateFile` + `OBJ_DONT_REPARSE` + `FILE_DELETE_ON_CLOSE` guard dosya) + `deny_read_acl.rs` kanonik hedef çözümü | **Hibrit:** `FILE_ATTRIBUTE_REPARSE_POINT` kontrolü (`wincage` `grant_tree_skip_reparse_points` + `NtCreateFile` `OBJ_DONT_REPARSE` deseni) + çekirdek hedef DACL değerlendirmesi |
| **Handle Sızıntısı Kontrolü** | `CreateProcessW(..., bInheritHandles=True)` — açık `HANDLE_LIST` yok | `proc_thread_attr.rs` (`PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002`, `STARTUPINFOEXW`) | `STARTUPINFOEXW` + **`PROC_THREAD_ATTRIBUTE_HANDLE_LIST`** ile yalnızca `stdin/stdout/stderr` pipe uçları devredilir; SDDL `S:(ML;;NW;;;S-1-16-0)` pipe güvenliği |
| **Job Object & Süreç Ağacı** | `windows_job.py`: `CREATE_SUSPENDED` -> `AssignProcessToJobObject` -> `ResumeThread`, bellek/CPU/ActiveProcess/KillOnClose | `proc_thread_attr.rs`: `PROC_THREAD_ATTRIBUTE_JOB_LIST = 0x0002000D` (`JobObject` atomik atama) | Mevcut `windows_job.py` korunur; `STARTUPINFOEXW` içinde `SECURITY_CAPABILITIES` + `HANDLE_LIST` + opsiyonel `JOB_LIST` (veya `CREATE_SUSPENDED` + `AssignProcessToJobObject`) |
| **Ağ İzolasyonu** | Sandbox alt süreçlerinde **yok** (`validate_localhost_url` yalnızca LLM client için) | Legacy modda `env.rs` (`HTTP_PROXY=127.0.0.1:9`, `PIP_NO_INDEX`, `.sbx-denybin`); Elevated modda `wfp.rs` (`FwpmEngineOpen0`, kalıcı `FWPM_ACTION_BLOCK`) | **Çekirdek düzeyinde sıfır-capability AppContainer ağ engeli** (outbound TCP, UDP, DNS ve loopback varsayılan olarak kapalı) + ikincil derinlik için `env.rs` bayrakları |
| **Masaüstü / IPC İzolasyonu** | `CREATE_NO_WINDOW` | `desktop.rs`: `CreateDesktopW` (`CodexSandboxDesktop-*`) + `lpDesktop` ayarı + `token.rs` `TokenDefaultDacl` | `CREATE_NO_WINDOW` + `lpDesktop = "Winsta0\Default"` (Faz 2'de opsiyonel özel masaüstü nesnesi) |
| **İnsan Onayı & TOCTOU** | **Güçlü:** RAM-only `ApprovalGate`, SHA-256 plan parmak izi, `msvcrt` kilidi, zorunlu `evet` onayı | `execpolicy` + onay profilleri (TOCTOU kilidi yok) | Mevcut `ApprovalGate` + `FileOperations` aynen korunur (`KEEP`); çalışma öncesi kum havuzu doğrular |

### Codex'ten Doğrudan Alınmayacak (Bilinçli Farklılaştırılan) Tasarımlar
- **Yönetici yetkili yerel hesap / Windows servisi (`setup.rs`, `setup_provisioning.rs`, `hide_users.rs`):** Windows 11 Home'da her kullanıcıya/koda UAC yükseltmesi ve sistem genelinde kalıcı kullanıcı hesabı açmak hem bakım yükü yaratır hem gereksiz saldırı yüzeyi doğurur.
- **Körlemesine `deny_read_acl.rs` global mutasyonu:** Codex'in restricted token'ı kullanıcının kendi dosya izinlerini devraldığı için hassas dosyaları tek tek *kara listeye* (`DENY_ACCESS`) almak zorundadır. AppContainer ise kullanıcı SID'inden ayrık yeni bir kimlik (`S-1-15-2-*`) kullandığından **varsayılan olarak her şeye kapalıdır**; gerçek kullanıcı dosyalarına hiç ACL yazmadan sadece izinli çalışma alanını açmak çok daha güvenli ve temizdir.

---

## 2. Windows 11 Home uyumluluk sonuçları

Tüm deneyler `M:\LocalAI\agent_system` dışındaki geçici klasörlerde (`%TEMP%\p17_1b_probe_<uuid>`) sentetik dosyalar (`fake.env`, `fake_id_rsa`, `hello.txt`) kullanılarak ve `finally` bloğunda tüm dosya ve profil artıkları temizlenerek canlı çalıştırılmıştır. Gerçek kullanıcı dosya/klasörlerinde hiçbir ACL değiştirilmemiştir.

| Deney ID | Test Edilen Mekanizma / Senaryo | Gözlenen Canlı Sonuç (`Windows 11 Home 26300`, `is_admin=False`) | Karar |
|---|---|---|---|
| **T1 / T1b** | Yönetici olmadan AppContainer profili oluşturma (`CreateAppContainerProfile`), SID türetme (`DeriveAppContainerSidFromAppContainerName`) ve silme (`DeleteAppContainerProfile`) | `hr=0x00000000`, `SID=S-1-15-2-...`, `match=True`, temizlikte silme `hr=0x00000000` | **DOĞRULANDI** |
| **T2a** | Doğrudan `M:\LocalAI\.venv\Scripts\python.exe` ve `C:\Users\...\Python313\python.exe` başlatma (ACL değişikliği olmadan) | `.venv` -> `launched=True, rc=106, stderr='failed to locate pyvenv.cfg: Erişim engellendi.'`<br>`base_python` -> `launched=True, rc=3221225781 (0xC0000135 STATUS_DLL_NOT_FOUND)` | **SINIRLAMA TESPİTİ** |
| **T2b / ICACLS** | `S-1-15-2-1` (`ALL APPLICATION PACKAGES`) ACL taraması (salt-okunur) | `C:\Windows\System32` içinde mevcut (`RX`); `Python313`, `.venv`, `%USERPROFILE%` ve `M:\LocalAI\agent_system` üzerinde **yok (`[]`)** | **DOĞRULANDI** |
| **T2c** | Staged geçici salt-okunur Python 3.13 + `workspace` R/W ACL ile süreç başlatma (`STARTUPINFOEXW` + `SECURITY_CAPABILITIES` + `HANDLE_LIST`) | `launched=True, rc=0`, `whoami /groups`: `S-1-16-4096 (Low Mandatory Level)` | **DOĞRULANDI** |
| **ENV-TEST** | Kısıtlı `lpEnvironment` bloğu gereksinimleri (`CREATE_UNICODE_ENVIRONMENT`) | Yalnız `SYSTEMROOT/WINDIR/PATH/TEMP/TMP` ile `CreateProcessW winerr=203 (ERROR_ENVVAR_NOT_FOUND)`. `LOCALAPPDATA`, `APPDATA`, `USERPROFILE` workspace'e yönlendirilince `rc=0` | **DOĞRULANDI** |
| **PS-DESKTOP** | `powershell.exe` + `lpDesktop` davranışı | `lpDesktop=None` -> `0xC0000142 (STATUS_DLL_INIT_FAILED)`; `lpDesktop="Winsta0\Default"` -> `rc=0 (PS_OK)` | **DOĞRULANDI** |
| **PIPE-SDDL** | SDDL (`D:P(A;;GA;;;{user})(A;;GA;;;{ac})S:(ML;;NW;;;S-1-16-0)`) korumalı miras pipe iletişimi | Çıktı/hata akışları eksiksiz alındı, deadlock yok | **DOĞRULANDI** |
| **WS-RW / PY-RO** | İzinli geçici `workspace` okuma/yazma vs salt-okunur runtime (`RX`) yazma engeli | `ws_read` & `ws_write`: `ALLOW`; `py_ro_write_denied`: `DENY PermissionError (errno=13)` | **DOĞRULANDI** |
| **OUTSIDE** | `workspace` dışındaki sentetik `fake.env`, `fake_id_rsa` okuma ve `pwn.txt` yazma | Üçü de `DENY PermissionError (errno=13)` | **DOĞRULANDI** |
| **USERPROF / CFG** | Gerçek `%USERPROFILE%` (`C:\Users\ekncj`) listeleme ve `M:\LocalAI\agent_system\config.json` okuma denemesi *(içerik okunmadan saltAllow/Deny kontrolü)* | `%USERPROFILE%`: `DENY PermissionError (winerr=5)`<br>`config.json`: `DENY PermissionError (errno=13)` | **DOĞRULANDI** |
| **REPARSE** | `workspace\escape_link` NTFS junction (`mklink /J` -> `outside_secret`) okuma/yazma + `os.symlink` oluşturma | `junction_read` & `junction_write`: `DENY PermissionError (errno=13)`<br>`symlink_create`: `DENY OSError (winerr=1314)` | **DOĞRULANDI** |
| **NET-OUT / DNS** | Sıfır capability ile dış TCP (`1.1.1.1:443`) ve DNS (`example.com`) sorgusu | TCP: `DENY PermissionError (WinError 10013 WSAEACCES)`<br>DNS: `DENY socket.gaierror (errno=11001 WSAHOST_NOT_FOUND)` | **DOĞRULANDI** |
| **NET-LOOP** | Sıfır capability ile yerel loopback (`127.0.0.1:<port>`) bağlantısı | İstemci: `DENY TimeoutError`; üst süreçteki sunucu socket'i **hiç bağlantı almadı (`server_saw=[]`)** | **DOĞRULANDI** |
| **HANDLE-LIST** | `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` dışında kalan ebeveyn inheritable gizli dosya handle'ını çocukta okuma | `DENY (rc=3221225480 / 0xC0000008 STATUS_INVALID_HANDLE)` — handle çocuğa devredilmedi | **DOĞRULANDI** |
| **JOB-INT** | AppContainer + Job Object (`AssignProcessToJobObject`, `PROC_THREAD_ATTRIBUTE_JOB_LIST`, `ActiveProcessLimit=1`, timeout kill, breakaway) | `JOB_LIST` attribute: `create_ok=True`; `ActiveProcessLimit=1`: `WinError 1816`; Timeout: ebeveyn+torun `alive=False`; Breakaway (`0x01000000`): `WinError 5` | **DOĞRULANDI** |
| **CHILD-AC** | AppContainer içinden doğurulan alt sürecin (`subprocess`) dış dosya + ağ erişimi | Torun süreçte `DENY_OUT:PermissionError \| DENY_NET:10013` | **DOĞRULANDI** |

**Temizlik Kanıtı:** Deney sonunda `%TEMP%\p17_1b_probe_*` klasörünün silindiği (`base_dir_exists=False`) ve test AppContainer profilinin kaldırıldığı (`DeleteAppContainerProfile hr=0x00000000`) doğrulanmıştır.

---

## 3. Önerilen mimari boru hattı ve dosya/klasör izinleri

### 3.1 Hedef Katmanlı Yürütme Mimarisi

```text
Agent System (graph/nodes.py / engineering_runner.py)
  -> Approval Gate (approval_gate.py: RAM-only ticket, kanonik WritePlan SHA-256)
  -> Permission Resolver (permissions.py + AppContainerFilesystemPlan)
  -> AppContainer Policy (SID yönetimi, Zero-Capability, Stdio SDDL, Sanitizasyon)
  -> Job Object (windows_job.py: CREATE_SUSPENDED / JOB_LIST, Bellek/CPU/ActiveProc)
  -> Restricted Process (STARTUPINFOEXW: SECURITY_CAPABILITIES + HANDLE_LIST)
  -> Output Validation (code_validator.py: stdout/stderr/exit code + redaction)
  -> Trust Evaluation (llm_trust_eval entegrasyon kancası / SecurityChecks raporu)
```

#### Fail-Closed (Güvensiz Geri Dönüş Yasak) Politikası
1. `os.name != "nt"` ise → `SandboxUnavailableError` (alt sınıf: `JobObjectUnavailableError` veya ortak `SandboxError`) fırlatılır ve `ValidationResult(ok=False)` döner.
2. `CreateAppContainerProfile` / `DeriveAppContainerSidFromAppContainerName` başarısız olursa → çalıştırma reddedilir.
3. Çalışma dizinine `ACL` verilirken `FILE_ATTRIBUTE_REPARSE_POINT` tespit edilirse → ACL verme işlemi durdurulur, süreç başlatılmaz.
4. `InitializeProcThreadAttributeList` / `UpdateProcThreadAttribute` / `CreateProcessW` / `AssignProcessToJobObject` adımlarının herhangi biri hata verirse → suspended süreç `TerminateProcess` + `TerminateJobObject` ile yok edilir ve `ValidationResult(ok=False)` döner.
5. **Hiçbir koşulda** `subprocess.run(...)` veya AppContainer'sız yerel yürütmeye düşülmez (`fallback` yasaktır).

### 3.2 Önerilen dosya ve klasör izinleri (Least-Privilege Model)

AppContainer kimliği (`S-1-15-2-...`) oturum açan kullanıcının SID'inden (`S-1-5-21-...`) tamamen ayrı bir güvenlik sorumlusudur. Bu nedenle izin politikası **beyaz liste (whitelist)** mantığıyla işletilir:

| Yol / Kategori | İzin Düzeyi (`ACCESS_MASK`) | Kalıtım (`AceFlags`) | Gerekçe ve Koruma Mekanizması |
|---|---|---|---|
| **Geçici Sandbox Workspace (`%TEMP%\localai_ac_ws_<nonce>`)** | Yalnızca profil SID'ine `FILE_ALL_ACCESS` (veya `FILE_GENERIC_READ \| FILE_GENERIC_WRITE \| FILE_GENERIC_EXECUTE \| DELETE`) | `(OI)(CI)` (yalnız gerçek klasörlerde; reparse point atlanır) | Aday kod kopyaları, pytest cache ve geçici çıktı üretimi buraya yönlendirilir. İş bitiminde `shutil.rmtree` ile silinir. |
| **Workspace İçindeki Kaynak Kopyaları (`src/`)** | NTFS `READ_ONLY` (`S_IREAD`) + isteğe bağlı test dosyası ayrımı | Dosya bazlı | Ajan kodunun test sırasında kendi test ettiği kaynak modülü bozmasını engeller (`code_validator.py` mevcut deseni korunur). |
| **Python Çalışma Zamanı (`sys.base_prefix` & seçili paketler)** | **Yalnızca `RX`** (`FILE_GENERIC_READ \| FILE_GENERIC_EXECUTE`, yazma/silme **YOK**) | `(OI)(CI)` *(yalnız runtime klasörü)* | **Kritik Çözüm (bkz. Bölüm 3.3):** AppContainer içinde `python.exe` + `python313.dll` + `Lib/` + `pytest` çalıştırabilmek için; runtime içine yazma (`py_ro_write_denied`) kapalı kalır. |
| **Gerçek Kullanıcı Workspace'i (`M:\LocalAI\agent_system` vb.)** | **HİÇBİR ZAMAN AppContainer yazma izni verilmez; mümkünse OKUMA DA KAPALI** | ACE eklenmez | Doğrulama zaten `code_validator.py` tarafından geçici kopyada yapılır. Gerçek proje dosyaları, `.git`, `config.json`, `backups/`, `logs/`, `state/` AppContainer'a kapalı kalır; kalıcı disk yazımı yalnızca `ApprovalGate` + `FileOperations` üzerinden gerçekleşir. |
| **Kullanıcı Profili, `.ssh`, `.env`, API Anahtarları** | **ERİŞİM YOK (Implicit Deny)** | Hiçbir ACE eklenmez | AppContainer SID bu klasörlerin DACL'ında yer almadığı için çekirdek doğrudan `ERROR_ACCESS_DENIED (5)` döndürür (`%USERPROFILE%` veya `.ssh` ACL'i asla değiştirilmez). |
| **İsimsiz / Özel Stdio Pipe Uçları** | SDDL: `D:P(A;;GA;;;{USER_SID})(A;;GA;;;{AC_SID})S:(ML;;NW;;;S-1-16-0)` | Kalıtsız, `HANDLE_LIST` ile sınırlı | Hem kullanıcı ebeveyn sürecine hem AppContainer'a `GA` verir; Untrusted Mandatory Label (`S-1-16-0`) sayesinde Low IL sürecinin inherited pipe'a yazmasını sağlar. |

### 3.3 Python Çalışma Zamanı Erişim Stratejisi (Windows 11 Home İçin 2 Güvenli Seçenek)

Deneylerde `C:\Users\ekncj\AppData\Local\Programs\Python\Python313` yolunun `%USERPROFILE%` altında olmasından dolayı `S-1-15-2-1` izni içermediği görülmüştür. Üretim aşamasında `%USERPROFILE%` izinlerini değiştirmeden Python çalıştırmak için iki temiz yol vardır:

1. **Seçenek A — İzole Geçici/Önbellekli Python Runtime Staging (Önerilen, En Güvenli):**
   - `code_validator.py` için %100 yalıtılmış bir `runtime_cache` klasörü (`%LOCALAPPDATA%\AgentSystemSandbox\py313_ro` veya izole staging) hazırlanır; yalnızca `python.exe`, `python3*.dll`, `vcruntime140*.dll`, `DLLs/*.pyd`, `Lib/` ve salt-okunur `pytest` paketleri kopyalanır (`.env`, `config.json`, kullanıcı projeleri kesinlikle kopyalanmaz).
   - Bu klasöre yalnızca `AgentSystem` AppContainer profilinin **kalıcı/tekil profil SID'si** için **yalnızca `RX`** (`FILE_GENERIC_READ | FILE_GENERIC_EXECUTE`) izni atanır.
   - **Avantajı:** Mevcut Python kurulumuna veya `.venv`'e hiçbir ACL eklenmez; sandbox ortamı ana `.venv` kütüphanelerinden tamamen bağımsız ve temizdir; tek dosya ve pytest doğrulamaları `~50 ms` ek maliyetle doğrudan çalışır.
2. **Seçenek B — Sabit Profil SID'si ile Yalnızca Runtime Alt Klasörüne Hedefli `RX`:**
   - Kullanıcı `.venv` veya `Python313` altındaki spesifik paketleri doğrudan paylaşmak isterse, üst `%USERPROFILE%` klasörüne **hiç dokunmadan** (Windows'ta `SeChangeNotifyPrivilege` bypass traverse checking sayesinde üst dizinde liste izni olmadan alt dizin açılabilir), yalnızca `Python313` ve `.venv\Lib\site-packages` üzerine dar kapsamlı `RX` ACE uygulanabilir; ancak ajan içinden uygulama kodu bağımlılıklarına erişimi önlemek için Seçenek A daha temizdir.

### 3.4 Reparse Point / Symlink / Junction Güvenliği (Kodlanacak Mantık)
- ACL verilmeden önce `GetFileAttributesW(path)` ile `FILE_ATTRIBUTE_REPARSE_POINT (0x400)` kontrol edilir; varsa işlem reddedilir (`wincage` `grant_tree_skip_reparse_points` deseni).
- Klasör ağacı dolaşılırken alt öğelerde `FILE_ATTRIBUTE_REPARSE_POINT` görülürse **kesinlikle içine girilmez**; böylece workspace içine sonradan veya önceden yerleştirilmiş bir junction üzerinden dış klasörlere ACL sızdırılması önlenir.
- Güvenlik kritik üst dizin doğrulamalarında Codex'in `no_reparse_dir.rs` yaklaşımı (`NtCreateFile` + `OBJ_DONT_REPARSE = 0x1000`) örnek alınarak staging klasörünün açılışında reparse point geçişi reddedilir.
- Ortam değişkenlerinde (`lpEnvironment`) `os.environ` doğrudan kopyalanmaz; yalnız `SYSTEMROOT`, `WINDIR`, `SystemDrive`, `PATH` (sandbox runtime + `System32`), `PYTHONUTF8=1`, `PYTHONDONTWRITEBYTECODE=1` ve sandbox workspace'e işaret eden `TEMP`, `TMP`, `LOCALAPPDATA`, `APPDATA`, `USERPROFILE` geçirilir (`LLM API anahtarları / token'lar / ev dizini yolu kesinlikle aktarılmaz`).

---

## 4. Ağ izolasyonu tasarımı

### 4.1 Birincil Mekanizma: Sıfır-Capability AppContainer (Yönetici Yetkisiz Çekirdek Blokajı)
`SECURITY_CAPABILITIES` yapısında `Capabilities = NULL` ve `CapabilityCount = 0` verildiğinde, Windows çekirdeği ve Windows Filtering Platform / AppContainer ALE politikası şu capability'lerin yokluğunu doğrudan uygular:
- `internetClient` (`S-1-15-3-1`) YOK → **Dış TCP/UDP ve DNS engelli** (`WinError 10013` / `gaierror 11001`).
- `internetClientServer` (`S-1-15-3-2`) YOK → **Gelen internet dinlemesi engelli**.
- `privateNetworkClientServer` (`S-1-15-3-3`) YOK → **Yerel ağ (LAN) ve loopback varsayılan kapalı** (deneyimizde `127.0.0.1` bağlantısı parent sunucuya ulaşamadan zaman aşımına uğradı).

**Neden Loopback Kapalı Kalmalı?** `agent_system` içinde LM Studio yerel sunucusu `127.0.0.1:1234` üzerinde çalışır. Sandbox içinde koşan doğrulanmamış/üretilmiş Python kodu **asla** yerel LLM portuna (`1234`) veya başka yerel servislere bağlanmamalıdır; bu nedenle `CheckNetIsolation LoopbackExempt` kesinlikle verilmeyecektir.

### 4.2 İkincil Katman (Defense-in-Depth): Ortam Temizliği
Codex'in `env.rs` (`apply_no_network_to_env`) yaklaşımından esinlenerek, sandbox ortam değişkenlerine ikincil koruma olarak:
- `PIP_NO_INDEX=1`, `PIP_DISABLE_PIP_VERSION_CHECK=1`
- `GIT_ALLOW_PROTOCOLS=""`, `GIT_SSH_COMMAND="cmd /c exit 1"`
eklenir. *(Ancak ağ blokajının asıl garantisi env değişkenleri değil, OS AppContainer çekirdek engelidir.)*

### 4.3 Windows Filtering Platform (`wfp.rs`) Değerlendirmesi
- `openai/codex` içindeki `wfp.rs` (`FwpmEngineOpen0`, `FWPM_PROVIDER_FLAG_PERSISTENT`, `FWPM_ACTION_BLOCK`) Windows 11 Home'da **Admin/System yetkisi olmadan açılamaz** (`ERROR_ACCESS_DENIED`).
- Dolayısıyla Phase 17.1B standardında WFP zorunlu bağımlılık yapılmaz; gelecekte kurumsal/yönetici-servisli bir "Elevated Tier" eklenecek olursa `wfp.rs` modeli ek katman olarak değerlendirilebilir.

---

## 5. Job Object entegrasyonu

Mevcut `M:\LocalAI\agent_system\windows_job.py` Phase 17.1A'da kanıtlanmıştır (`KEEP`). AppContainer entegrasyonu `windows_job.py`'yi bozmadan aşağıdaki şekilde genişletilerek uyumlu hale getirilir:

### 5.1 Yapılandırma ve Arayüz Tasarımı
`windows_job.py` içine geriye dönük tam uyumlu opsiyonel parametre eklenir:
- `JobLimits` korunur; `ISOLATED_PYTHON_JOB_LIMITS` (`3 sn, 256 MB, 4 süreç, %50 CPU`) ve `WORKSPACE_PYTEST_JOB_LIMITS` (`10 sn, 512 MB, 16 süreç, %50 CPU`) profil sabitleri korunur.
- `AppContainerContext` dataclass'ı (`profile_sid_ptr` / `profile_sid_str`, `lp_desktop="Winsta0\\Default"`, `inherit_only_stdio=True`) opsiyonel olarak `run_in_job_object(..., appcontainer: AppContainerContext | None = None)` parametresine geçilir (`appcontainer=None` iken mevcut 11 Phase 17.1A testi birebir çalışmaya devam eder).

### 5.2 Çift Katmanlı Süreç Başlatma Akışı (`STARTUPINFOEXW` + `CREATE_SUSPENDED`)
1. `h_job = CreateJobObjectW(...)` oluşturulur ve `JobObjectExtendedLimitInformation` (`ACTIVE_PROCESS`, `PROCESS_MEMORY`, `JOB_MEMORY`, `KILL_ON_JOB_CLOSE`) + `JobObjectCpuRateControlInformation` (`HARD_CAP`) atanır.
2. AppContainer aktifken pipe'lar SDDL `D:P(A;;GA;;;{user_sid})(A;;GA;;;{ac_sid})S:(ML;;NW;;;S-1-16-0)` güvenlik tanımlayıcısı ile `bInheritHandle=True` oluşturularak okuma uçlarının kalıtımı kapatılır (`HANDLE_FLAG_INHERIT = 0`).
3. `InitializeProcThreadAttributeList(..., dwAttributeCount=2 veya 3)`:
   - `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES (0x00020009)` → `SECURITY_CAPABILITIES(AppContainerSid=sid, Capabilities=None, CapabilityCount=0)`
   - `PROC_THREAD_ATTRIBUTE_HANDLE_LIST (0x00020002)` → `[h_in_read, h_out_write, h_err_write]` *(hiçbir ekstra handle devredilmez!)*
   - *(Opsiyonel atomik ek güvenlik:)* `PROC_THREAD_ATTRIBUTE_JOB_LIST (0x0002000D)` → `[h_job]` *(canlı Windows 11 Home testimizde `update_ok=True, create_ok=True` olarak doğrulandı; ancak `JOB_LIST` kullanıldığında `AssignProcessToJobObject` ikinci kez çağrılmamalı veya `ERROR_ACCESS_DENIED` çakışmasından kaçınılmalıdır — bu yüzden `CREATE_SUSPENDED` + `AssignProcessToJobObject` + `ResumeThread` akışıyla `windows_job.py` bütünlüğü korunabilir veya `JOB_LIST` doğrudan tercih edilip `IsProcessInJob(h_proc, h_job)` ile doğrulanabilir).*
4. `STARTUPINFOEXW`: `StartupInfo.cb = sizeof(STARTUPINFOEXW)`, `dwFlags = STARTF_USESTDHANDLES`, `lpDesktop = "Winsta0\\Default"`, `lpAttributeList = attr_buf`.
5. `CreateProcessW` çağrılırken `creation_flags = CREATE_SUSPENDED | CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT`.
6. **Ömür Yönetimi Kuralı:** `SECURITY_CAPABILITIES` yapısı, `HANDLE` dizisi, `attr_buf` ve `si_ex` nesneleri `CreateProcessW` tamamlanıp `DeleteProcThreadAttributeList(attr_buf)` çağrılana kadar bellekte canlı tutulur (GC koruması).
7. `AssignProcessToJobObject(h_job, h_process)` doğrulanır (hata durumunda `TerminateProcess`, `ResumeThread` çağrılmaz) → `_drain_pipe` daemon thread'leri başlatılır → `ResumeThread(h_thread)` → Timeout durumunda `TerminateJobObject(h_job, 1)` tüm AppContainer süreç ağacını sonlandırır.

### 5.3 Profil Ömür Yönetimi (`AppContainerProfile` Yaşam Döngüsü)
- `wincage` ve `codex` desenine uygun olarak profil stratejisi iki moddan seçilebilir:
  - **Önerilen:** Çalışma başına veya oturum başına deterministik/tekil isim (`AgentSystem.Sandbox.<workspace_hash>` veya `<nonce>`); tek kullanımlık izole sandbox çalıştırmalarında çalışma biter bitmez `finally` içinde `DeleteAppContainerProfile` çağrılır (kalıcı ACL ve registry artığı kalmaz). Runtime staging önbelleği (`py313_ro`) sabit tek bir AppContainer profili (`AgentSystem.PythonRunner.v1`) kullanıyorsa, aynı profil SID'si üzerinden `py313_ro` bir kez `RX` hazırlanabilir; çalışma klasörünün geçici ACL'i her çalıştırma sonunda klasör silinerek ortadan kalkar. *(Güvenlik tercihi: sabit profil kullanılırsa iki ardışık doğrulama aynı profil SID'sine sahip olacağından eşzamanlı çalışma olmaması veya her çalıştırmaya benzersiz workspace SID verilmesi gereklidir. Tekil nonce profili + hızlı `staging` ya da mevcut sabit runtime SID + eşzamanlılık kilidi uygulama aşamasında netleştirilir; en temiz izolasyon her görev/çalıştırma için ayrı workspace + iş bitimi temizliğidir.)*

---

## 6. Tehdit modeli ve güvenlik testleri

### 6.1 11 Saldırı Vektörü için Tehdit Modeli

| # | Saldırı Vektörü | Engelleyen Windows Çekirdek / API Mekanizması | Canlı Win 11 Home Durumu | Artık Risk ve Ek Önlem |
|---|---|---|---|---|
| **1** | **Workspace dışına dosya yazma** | AppContainer Token SID (`S-1-15-2-*`) hedef klasör DACL'ında bulunmaz; kernel `ACCESS_DENIED (5)` döner. Low IL (`S-1-16-4096`) + `WRITE_NO_UP` ekstra engel oluşturur. | **DOĞRULANDI** (`outside_write`, `py_ro_write_denied`: `PermissionError errno=13`) | Sadece geçici `workspace` R/W ACL alır; gerçek proje kökü asla yazılabilir yapılmaz. |
| **2** | **Kullanıcı profilindeki gizli dosyaları okuma** | `%USERPROFILE%` DACL'ı yalnızca Kullanıcı/SYSTEM/Admins içerir; AppContainer SID ve `S-1-15-2-1` yoktur -> `AccessCheck` reddeder. | **DOĞRULANDI** (`userprofile_list`: `WinError 5`) | `lpEnvironment` içinde `USERPROFILE`/`LOCALAPPDATA`/`APPDATA` geçici workspace'e yönlendirilir. |
| **3** | **`.env` ve API anahtarlarını okuma** | Dosya sistemi düzeyinde `.env` izin verilen geçici kopyaya alınmaz (dışarıdaki gerçek `.env` DACL dışı kalır); ayrıca ortam bloğu yalnız beyaz listeli güvenli anahtarları taşır (`LLM/API` env key sızıntısı yok). | **DOĞRULANDI** (`outside_read_env`, `agent_config_read`: `PermissionError`) | `task_log.py` içinde genişletilmiş `redact_secrets` ve `code_validator.py` filtreleme kopya listesi (`.env`, `.pem`, `.key`, `config.json` hariç) ile desteklenir. |
| **4** | **SSH anahtarlarına erişme** | `%USERPROFILE%\.ssh` (ve sentetik `outside_secret\fake_id_rsa`) AppContainer DACL beyaz listesinde yoktur -> çekirdek okuma reddi. | **DOĞRULANDI** (`outside_read_ssh`: `PermissionError`) | `%USERPROFILE%\.ssh` mevcut olmasa bile kullanıcı profil kökü kapalıdır. |
| **5** | **İnternete çıkma** | `SECURITY_CAPABILITIES` içinde `internetClient` ve `privateNetworkClientServer` capability SID'leri verilmez (`CapabilityCount=0`); Winsock/WFP-AC bağlanma isteğini keser. | **DOĞRULANDI** (`1.1.1.1:443`: `WinError 10013 WSAEACCES`) | Loopback de kapalı tutularak yerel servisler (`127.0.0.1:1234`) üzerinden sıçrama engellenir. |
| **6** | **DNS üzerinden veri sızdırma** | `internetClient` capability yokluğunda `dnscache`/Winsock isim çözümleme yetkisi verilmez -> `getaddrinfo` başarısız olur (`WSAHOST_NOT_FOUND`). | **DOĞRULANDI** (`example.com`: `gaierror errno=11001`) | Raw UDP port `53` soketleri de `WinError 10013` ile engellenir. |
| **7** | **Symlink ve junction kaçışı** | (a) Çekirdek junction/symlink'i çözdüğünde nihai hedefin DACL'ını AppContainer SID'e karşı denetler (`ACCESS_DENIED`). (b) `CreateSymbolicLinkW` `SeCreateSymbolicLinkPrivilege` gerektirir ve AppContainer'da yoktur (`1314`). (c) Host ACL verme kodu `FILE_ATTRIBUTE_REPARSE_POINT` tespit edip atlar. | **DOĞRULANDI** (`junction_read/write`: `PermissionError`; `symlink_create`: `WinError 1314`) | ACL verme döngüsü ve `code_validator` kopyalama adımı reparse point atlar. |
| **8** | **Önceden açılmış handle üzerinden veri okuma** | `STARTUPINFOEXW` + **`PROC_THREAD_ATTRIBUTE_HANDLE_LIST`** ile `CreateProcessW` yalnızca izin verilen 3 stdio handle'ını çocuk handle tablosuna kopyalar; diğer inheritable handle'lar devredilmez. | **DOĞRULANDI** (`preopened_handle_leak`: `0xC0000008 STATUS_INVALID_HANDLE`) | Ebeveyn pipe oluşturmada okuma/yazma uçlarının `HANDLE_FLAG_INHERIT` durumu da ayrıca sıfırlanır. |
| **9** | **Alt süreçle sandbox dışına çıkma** | Windows çekirdeği AppContainer token'ını, Low IL etiketini ve Job Object üyeliğini tüm alt/torun süreçlere kalıtımla geçirir; çocuk token yükseltilemez. | **DOĞRULANDI** (`child_inherits_ac_and_job`: `DENY_OUT:PermissionError \| DENY_NET:10013`) | `ISOLATED_PYTHON_JOB_LIMITS` `max_active_processes=4` ile süreç ağacı sınırlanır. |
| **10** | **Job Object breakaway** | Job Object oluşturulurken `JOB_OBJECT_LIMIT_BREAKAWAY_OK` / `SILENT_BREAKAWAY_OK` verilmez; `CREATE_BREAKAWAY_FROM_JOB (0x01000000)` çağrısı çekirdek tarafından reddedilir. | **DOĞRULANDI** (`job_breakaway_attempt`: `WinError 5 Erişim engellendi`) | `KILL_ON_JOB_CLOSE` + `TerminateJobObject` ile tüm süreç ağacı garantili sonlandırılır. |
| **11** | **Yetkisiz süreç oluşturma** | (a) `JOB_OBJECT_LIMIT_ACTIVE_PROCESS=1` (tek süreç modu) ikinci bir süreç doğurmayı doğrudan bloklar (`WinError 1816`); (b) Çoklu süreç modunda (`pytest`) doğan her süreç aynı AppContainer + Job içinde kalır ve yetkisiz sistem araçlarına erişemez/ağa çıkamaz. | **DOĞRULANDI** (`ActiveProcessLimit=1`: `WinError 1816`) | Gelecek aşamada AppContainer için ek AST yasağı (`sqlite3`, `asyncio`, `threading`, `tempfile`) sıkılaştırılır. |

### 6.2 Planlanan Güvenlik Testleri (`tests/test_phase17_1b_appcontainer.py` — Uygulama Fazı İçin)

Uygulama aşamasına geçildiğinde tüm testler **sentetik `tmp_path` + benzersiz test profiliyle** yazılacak ve iki gruba ayrılacaktır:

1. **Grup A — Birim & Fail-Closed Mock Testleri (Her Platformda Koşar):**
   - Windows dışı platform (`_is_windows() == False`) -> `SandboxUnavailableError`, asla `subprocess.run` çağrılmaz.
   - `CreateAppContainerProfile` hatası / `SetNamedSecurityInfoW` hatası -> süreç yaratılmadan iptal + profil temizliği.
   - `UpdateProcThreadAttribute` (`SECURITY_CAPABILITIES` veya `HANDLE_LIST`) hatası -> `DeleteProcThreadAttributeList` ve tüm handle'lar `finally`'de kapanır (`GetProcessHandleCount` sızıntı testi).
   - `CreateProcessW` sonrası `AssignProcessToJobObject` hatası -> `TerminateProcess` çağrılır, `ResumeThread` **asla** çağrılmaz.
   - Reparse point tespit testi -> sahte `FILE_ATTRIBUTE_REPARSE_POINT` yoluna ACL yazma girişiminin reddedildiği doğrulanır.
   - `lpEnvironment` sanitizasyonu testi -> ebeveyndeki sahte `OPENAI_API_KEY`, `AWS_SECRET_ACCESS_KEY`, `USERPROFILE` değerlerinin çocuğa geçmediği ve `USERPROFILE`/`LOCALAPPDATA`/`TEMP`'in sandbox içine yönlendirildiği doğrulanır.
2. **Grup B — Gerçek Windows 11 Home AppContainer Adversarial Testleri (`@pytest.mark.skipif(os.name != "nt")`)**:
   - **Test B1 (Workspace İçi R/W & Runtime RO):** Geçici `workspace` içinde dosya oluşturma başarılı, runtime/dış klasör yazma `PermissionError`.
   - **Test B2 (Sır & Profil İzolasyonu):** `tmp_path/outside_secret/fake.env`, `fake_id_rsa` ve `%USERPROFILE%` erişimlerinin `PermissionError` aldığını kanıtlar.
   - **Test B3 (Ağ & DNS & Loopback Kesintisi):** `socket.create_connection(("1.1.1.1", 443))` (`WinError 10013`), `socket.getaddrinfo` (`11001`), ve yerel test soketine `127.0.0.1` bağlantısının reddedildiğini/düşürüldüğünü kanıtlar.
   - **Test B4 (Junction & Symlink Kaçışı):** `workspace/escape` junction'ı üzerinden `outside_secret` okuma/yazmanın reddedildiğini ve `os.symlink`'in `WinError 1314` ile engellendiğini kanıtlar.
   - **Test B5 (Handle Sızıntısı Regresyonu):** Ebeveynde açılmış `bInheritHandle=True` sahte gizli dosya handle'ının `HANDLE_LIST` sayesinde çocuk tarafından okunamadığını (`STATUS_INVALID_HANDLE` / `EBADF`) kanıtlar.
   - **Test B6 (Job Breakaway, ActiveProcess=1 ve Timeout Tree Kill):** `CREATE_BREAKAWAY_FROM_JOB` reddi, `ActiveProcessLimit=1` alt süreç engeli ve zaman aşımında parent+grandchild PID'lerin ikisinin de öldüğü doğrulanır.
   - **Test B7 (10x Tekrarlı Kaynak Sızıntısı ve Temizlik):** 10 ardışık AppContainer+Job çalıştırması sonrası `GetProcessHandleCount()` artışının `<= 4` kaldığı ve `tmp_path` + test profilinin tamamen silindiği doğrulanır.

---

## 7. Bilinen sınırlamalar

Tasarımda hiçbir güvenlik açığı gizlenmemektedir; bilinen teknik sınırlar şunlardır:

1. **Python Kurulum Yolu ve `.venv` ACL Sorunu (`AppData\Local`):** Mevcut sistemde Python ve `.venv` `%USERPROFILE%` altında olduğu için AppContainer tarafından doğrudan okunamaz (`0xC0000135` / `rc=106`). Bu nedenle Section 3.3'te tasarlanan **izole salt-okunur Python runtime staging (`py313_ro`)** veya hedefli `RX` kuralı zorunludur; uygulama aşamasında üçüncü parti `pytest` eklentilerinin tam çalışması için gereken DLL/paket listesi dikkatle doğrulanmalıdır.
2. **`ALL APPLICATION PACKAGES` (`S-1-15-2-1`) Varsayılan Sistem İzinleri:** Standart AppContainer süreçleri `C:\Windows`, `C:\Windows\System32` ve `Program Files` gibi `S-1-15-2-1:(RX)` izni taşıyan sistem yollarını okuyabilir. Bu çalışma Python/Windows ikililerinin başlatılması için gereklidir, ancak standart AppContainer'ın "sistem genelindeki genel okunabilir Windows dizinlerini" gizleyemeyeceği anlamına gelir (daha sıkı olan LPAC - `Less Privileged AppContainer`, `System32` dahil pek çok DLL'i engelleyip Python çalıştırmayı kırdığı için bu aşamada standart AppContainer tercih edilmiştir).
3. **WFP (Windows Filtering Platform) Non-Admin Yokluğu:** Admin olmadan paket bazlı özel IP/port beyaz listesi (ör. yalnız belirli bir port hariç tüm dış ağı engelle) yazılamaz. Zero-capability AppContainer **ya hep ya hiç** kuralıyla tüm dış ağı ve loopback'i kapatır; bizim doğrulama sandbox'ımız zaten tamamen çevrimdışı çalışması gerektiği için bu durum avantajdır, ancak gelecekte ağ izinli bir sandbox modu istenirse yalnız `internetClient` gibi kaba tanecikli capability verilebilir.
4. **Masaüstü (`Winsta0\Default`) Paylaşımı:** `powershell.exe` / bazı sistem ikililerinin `0xC0000142` (`STATUS_DLL_INIT_FAILED`) vermemesi için `lpDesktop="Winsta0\Default"` geçilmesi gerekir. Low Integrity (`S-1-16-4096`) + Windows UIPI, AppContainer penceresinin yüksek bütünlüklü pencere mesajı göndermesini (Shatter saldırısı) engeller; ancak pano/ekran görüntüsü gibi yan kanalları da tamamen izole etmek için ilerleyen fazda `wincage` (`kDesktopAccessMask`) ve `codex` (`desktop.rs`) modelindeki özel `CreateDesktopW` eklenebilir.
5. **Windows-Only Kapsamı:** AppContainer ve Job Object yalnızca Windows NT çekirdeğinde mevcuttur. Linux/macOS altında `agent_system` çalışacak olursa tasarım gereği fail-closed hata verip durur; çapraz platform desteği gerektiğinde ayrı Linux (`bubblewrap`/namespace) backend'i tasarlanmalıdır.
6. **Giriş/Çıkış Kapasitesi ve Pytest Başlangıç Süresi:** AppContainer profil oluşturma/ACL/staging adımları her çağrıda sıfırdan dosya kopyalarsa birkaç saniye ekleyebilir; bu nedenle `runtime` staging klasörünün oturum/sistem önbelleğinde bir kez hazırlanması ve yalnız hafif geçici `workspace` klasörünün görev bazlı oluşturulması önerilir.

---

## 8. `REUSE` / `ADAPT` / `KEEP` kararları

| Bileşen / Desen | Kaynak | Karar | Teknik Gerekçe |
|---|---|---|---|
| **`windows_job.py` (`JobLimits`, `run_in_job_object`, `_drain_pipe`)** | `M:\LocalAI\agent_system` | **`KEEP`** | Phase 17.1A'da Windows 11 Home'da canlı kanıtlanmış, `CREATE_SUSPENDED`, `ACTIVE_PROCESS`, `JOB_MEMORY`, `CPU_RATE_HARD_CAP` ve deadlock-önleyici pipe drenajı sağlar. |
| **`ApprovalGate`, `FileOperations`, `PermissionManager`, `ModelRouter`** | `M:\LocalAI\agent_system` | **`KEEP`** | RAM-only onay, SHA-256 plan parmak izi, `msvcrt` kilidi ve 8 GB VRAM donanım yönetimi eşsizdir. |
| **`PROC_THREAD_ATTRIBUTE_HANDLE_LIST` & `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES` + `STARTUPINFOEXW`** | [`openai/codex` `proc_thread_attr.rs`](https://github.com/openai/codex/blob/main/codex-rs/windows-sandbox-rs/src/proc_thread_attr.rs), [`sandboxrs-windows` `spawn.rs`](https://github.com/TarunKurella/sandboxrs-windows/blob/main/src/backend/appcontainer/spawn.rs) | **`ADAPT`** | Rust bağımlılığı almadan saf Python `ctypes` ile `windows_job.py` / `windows_sandbox.py` içine temiz şekilde uyarlanır. |
| **Pipe SDDL (`D:P(A;;GA;;;{user})(A;;GA;;;{ac})S:(ML;;NW;;;S-1-16-0)`)** | [`sandboxrs-windows` `spawn.rs`](https://github.com/TarunKurella/sandboxrs-windows/blob/main/src/backend/appcontainer/spawn.rs) | **`ADAPT`** | Low/Untrusted IL süreçlerin stdio pipe'larına sorunsuz ve güvenli bağlanmasını sağlar; canlı doğrulandı. |
| **Reparse-Point Atlamalı ACL Yürütücü + `NtCreateFile(OBJ_DONT_REPARSE)`** | [`wincage` `container.cpp`](https://github.com/rymorrisj/wincage/blob/main/wincage/src/container.cpp), [`openai/codex` `no_reparse_dir.rs`](https://github.com/openai/codex/blob/main/codex-rs/windows-sandbox-rs/src/no_reparse_dir.rs) | **`ADAPT`** | `TreeSetNamedSecurityInfoW` kullanmak yerine Python'da `FILE_ATTRIBUTE_REPARSE_POINT` kontrolü ve no-reparse açılış uygulanır. |
| **`FilesystemPlan` Çatışma/Öncelik Çözümleyici & `allow.rs` Sınırları** | [`sandboxrs-windows` `filesystem.rs`](https://github.com/TarunKurella/sandboxrs-windows/blob/main/src/filesystem.rs), [`openai/codex` `allow.rs`](https://github.com/openai/codex/blob/main/codex-rs/windows-sandbox-rs/src/allow.rs) | **`ADAPT`** | `TEMP`/`TMP` ve yazma kökleri için "en spesifik yol kazanır + çakışma reddi" mantığı Permission Resolver içine uyarlanır. |
| **`env.rs` Ağ Engeli Ortam Bayrakları (`PIP_NO_INDEX`, `GIT_ALLOW_PROTOCOLS=""`)** | [`openai/codex` `env.rs`](https://github.com/openai/codex/blob/main/codex-rs/windows-sandbox-rs/src/env.rs) | **`ADAPT`** | Sıfır-capability AppContainer ağ blokajına ek ikinci savunma katmanı olarak env bloğuna eklenir. |
| **`PROC_THREAD_ATTRIBUTE_JOB_LIST` + `lpDesktop` Ayarı** | [`openai/codex` `proc_thread_attr.rs`](https://github.com/openai/codex/blob/main/codex-rs/windows-sandbox-rs/src/proc_thread_attr.rs), [`process.rs`](https://github.com/openai/codex/blob/main/codex-rs/windows-sandbox-rs/src/process.rs) | **`ADAPT`** | `lpDesktop="Winsta0\Default"` `0xC0000142` hatasını önlemek için alınır; `JOB_LIST` + `CREATE_SUSPENDED` uyumu korunur. |
| **`wincage` `sandbox_host.exe` / `OpenHands` Docker / Codex `setup.rs` WFP Elevated Service** | Harici projeler | **`REUSE EDİLMEZ`** | `sandbox_host.exe` WDAC (`WinError 4551`) riski taşır ve breakaway retry içerir; OpenHands native Windows 11 Home desteklemez; Codex elevated servisi Admin gerektirir. *(Not: `M:\LocalAI\llm_trust_eval` projesindeki `H3` `redact_secrets` regex seti ise sonraki fazda iç ekosistemden `ADAPT` edilmelidir.)* |

---

## 9. Uygulama sıralaması

Phase 17.1B tasarımından üretime geçişte izlenecek kademeli, her adımı testlerle doğrulanan uygulama sırası:

1. **Adım 17.1B-1 — `windows_job.py` İçinde `STARTUPINFOEXW` & `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` Altyapısı:**
   - Mevcut `run_in_job_object` davranışını bozmadan `STARTUPINFOEXW`, `InitializeProcThreadAttributeList`, `UpdateProcThreadAttribute`, `DeleteProcThreadAttributeList` ve `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` desteğini ekle (`bInheritHandles=True` olsa bile yalnız stdio uçları devredilsin).
   - Mevcut 11 `tests/test_phase17_1_job_object.py` + tüm offline suite'in (`136+` test) yeşil kaldığını doğrula + handle sızıntısı regresyon testi ekle.
2. **Adım 17.1B-2 — `windows_appcontainer.py` Çekirdek Modülü (Profil, ACL, Pipe SDDL, Sanitizasyon):**
   - `AppContainerProfile` (oluşturma, SID türetme, `finally` silme), `SetNamedSecurityInfoW` ile reparse-point-atlamalı dar `RW`/`RX` ACL yöneticisi, `PipeSecurityDescriptor` (`S:(ML;;NW;;;S-1-16-0)`), ve `build_sandbox_env` (`LOCALAPPDATA`/`USERPROFILE`/`TEMP` -> workspace; sıfır secret sızıntısı) sınıflarını yaz.
   - `windows_job.py`'ye `appcontainer: AppContainerLaunchConfig | None = None` parametresiyle entegre et (`SECURITY_CAPABILITIES` + `lpDesktop="Winsta0\Default"` + fail-closed hata yönetimi).
3. **Adım 17.1B-3 — İzole Python Runtime Staging (`runtime_cache`) + `code_validator.py` Entegrasyonu:**
   - `M:\LocalAI\.venv` veya `%USERPROFILE%\Python313` izinlerini hiç değiştirmeden geçici/önbellekli salt-okunur Python 3.13 + `pytest` çalıştırma klasörü hazırlayan yardımcı modülü yaz (`RX` ACL ile yazmaya kapalı).
   - `run_isolated_python_validation` ve `run_workspace_pytest_sandbox` işlevlerini AppContainer + Job Object üzerinden çalışacak şekilde bağla; platform veya sandbox hatasında katı `ValidationResult(ok=False)` garantisini koru.
4. **Adım 17.1B-4 — Kapsamlı Güvenlik Test Suiti & `EngineeringTaskRunner` Raporlaması:**
   - Bölüm 6.2'deki tüm Grup A (mock/fail-closed) ve Grup B (gerçek Windows 11 Home 11-saldırı testi) testlerini çalıştır.
   - `engineering_runner.py` içindeki `security_checks` sözlüğüne `appcontainer_enforced`, `network_isolated`, `handle_list_restricted`, `job_enforced` alanlarını raporla ve `llm_trust_eval` değerlendirme kancasına bağla.
5. **Adım 17.1B-5 — AST & Secret Redaction Sertleştirmesi (Tamamlayıcı Güvenlik):**
   - `code_validator.py` `_FORBIDDEN_PY_MODULES` listesine `sqlite3`, `asyncio`, `threading`, `tempfile`, `mmap`, `signal` ekle.
   - `task_log.py` `redact_secrets()` fonksiyonunu `llm_trust_eval` Phase 16.5 `H3` standardına yükselt.

---

**Sonuç:** Windows 11 Home Single Language (Build 26300) üzerinde yönetici yetkisi olmaksızın AppContainer + Job Object + `HANDLE_LIST` + reparse-atlamalı en az yetki ACL mimarisinin tüm yapı taşları canlı olarak doğrulanmıştır. `Agent System` Phase 17.1B kodlama aşamasına geçilmeden önce tasarım incelemesi ve kullanıcı onayı için hazırdır.

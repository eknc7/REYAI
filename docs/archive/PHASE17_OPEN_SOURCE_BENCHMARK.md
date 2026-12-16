# PHASE 17.1 — OPEN SOURCE BENCHMARK VE MİMARİ KARŞILAŞTIRMA RAPORU

**Proje:** `M:\LocalAI\agent_system` (`phase17.1-job-object` dalı, kod/test dosyalarına dokunulmadı)  
**Tarih:** `2026-11-29`  
**Hedef Ortam:** `Microsoft Windows 11 Home Single Language (10.0.26300)` — Yerel RTX 4060 8 GB VRAM, LM Studio

---

## 1. Yönetici Özeti

Bu çalışmada `M:\LocalAI\agent_system` mimarisi (Phase 17.0 + Phase 17.1A Windows Job Object), GitHub üzerindeki 4 belirtilen depo ve tamamlayıcı 1 güçlü endüstri referansı (**`openai/codex` `windows-sandbox-rs`**) gerçek kaynak kodları, CI akışları ve lisansları incelenerek karşılaştırılmıştır.

### Temel Sonuçlar
1. **Phase 17.1A `windows_job.py` gereksiz bir yeniden geliştirme değildir:** `wincage` (C++ `sandbox_host.exe` + MSYS2 GCC), `sandboxrs-windows` (Rust) ve `openai/codex` (Rust) harici derleme zinciri veya ikili dağıtım gerektirir. Ayrıca `wincage`'in saf Python `job.py`/`process.py` yolu `ERROR_ACCESS_DENIED` durumunda `CREATE_BREAKAWAY_FROM_JOB` dener ve `ACTIVE_PROCESS` (fork-bomb) sınırı içermez; `sandboxrs-windows/src/job.rs` ise CPU rate limit uygulamaz. Bizim ~300 satırlık sıfır-bağımlılıklı saf Python `windows_job.py` (`CREATE_SUSPENDED` + `JOB_OBJECT_LIMIT_ACTIVE_PROCESS` + `JOB_MEMORY` + `CPU_RATE_HARD_CAP` + kesintisiz pipe drenajı) **KORUNMALIDIR (`KEEP`)**.
2. **`microsoft/win32-app-isolation` kullanılabilir bir kod kütüphanesi değildir:** Resmi depo yalnızca dokümantasyon, `consent.md` şartnamesi ve GitHub Issues/Discussions barındırır (13 dosya, `0` kaynak kod).
3. **`OpenHands/OpenHands` native Windows 11 Home desteklemez:** Resmi `README.windows.md` belgesinde açıkça *"The native Windows host is not supported by this runtime, which uses POSIX user/group IDs"* ifadesi yer alır; yalnızca Docker Desktop / WSL2 üzerinden çalışır (bu makinede ne Docker ne WSL kurulu değildir).
4. **Phase 17.1B (AppContainer + ACL) için en doğru strateji `ADAPT`'tır:** `TarunKurella/sandboxrs-windows` (`PipeSecurityDescriptor` Untrusted Mandatory Label `S:(ML;;NW;;;S-1-16-0)`, `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES` + `HANDLE_LIST`, `FilesystemPlan`), `rymorrisj/wincage` (`grant_tree_skip_reparse_points` junction atlamalı ACL) ve `openai/codex` (`no_reparse_dir`, `AppContainer`/ağ kısıtı) desenleri saf Python `ctypes` ile bizim `agent_system` katmanımıza uyarlanmalıdır.

---

## 2. İncelenen GitHub Projeleri

| Depo & Doğrulanmış URL | Durum & Son Commit | Dil | Lisans | Kısa Teknik Kapsam (Kod İncelemesinden) |
|---|---|---|---|---|
| [`rymorrisj/wincage`](https://github.com/rymorrisj/wincage) | Aktif (`1`★), Son commit `6f76360cab` (`2026-08-17`) | Python + C++ (`sandbox_host.exe`) | `MIT` | Sıfır Python bağımlılığı; native yolda `windows_job`-benzeri `job.py`/`process.py`, container yolda `sandbox_host.exe` (MSYS2 UCRT64 GCC) ile AppContainer + ADS `:wincage.pending` ACL geri alma. |
| [`TarunKurella/sandboxrs-windows`](https://github.com/TarunKurella/sandboxrs-windows) | Aktif (`3`★), `v0.1.1`, Son commit `81e14e5567` (`2026-08-11`) | Rust (`edition 2021`, `1.90`) | `MIT` | Admin yetkisiz Windows süreç sandbox kütüphanesi (`rappct` + `windows-sys`); Modern Sandbox API probe + AppContainer fallback (`STARTUPINFOEXW`), `Job`, `FilesystemPlan`, junction testleri. |
| [`All-Hands-AI/OpenHands`](https://github.com/All-Hands-AI/OpenHands) -> canonical [`OpenHands/OpenHands`](https://github.com/OpenHands/OpenHands) (+ [`OpenHands/software-agent-sdk`](https://github.com/OpenHands/software-agent-sdk)) | Çok aktif (`94.5k`★ / SDK `1.4k`★), Son commit `1e738f7018` (`2026-11-28`) | TypeScript + Python SDK | `MIT` | Docker/Kubernetes konteyner tabanlı ajan platformu (`agent-canvas`, `openhands-sdk`). Native Windows çalışma zamanı desteklenmez; Windows'ta Docker Desktop/WSL2 gerektirir. |
| [`microsoft/win32-app-isolation`](https://github.com/microsoft/win32-app-isolation) | Aktif dokümantasyon (`1.3k`★), Son commit `e0c9db9ed6` (`2025-04-18`) | Yok (Markdown only, 13 dosya) | `MIT` | Yalnızca Windows App Isolation belgeleri, `consent.md` kullanıcı onay akışı tasarımı ve issue/tartışma deposu. Çalıştırılabilir kod veya SDK içermez. |
| [`openai/codex`](https://github.com/openai/codex) (`codex-rs/windows-sandbox-rs`) *(Ek güçlü referans)* | Çok aktif (`136.7k`★), Son commit `8b2a4a40a9` (`2026-11-29`) | Rust (`windows` `0.58`) | `Apache-2.0` | Üretim ölçeğinde kodlama ajanı için Windows sandbox: AppContainer/restricted token, `deny_read_acl`, `no_reparse_dir`, `wfp.rs` güvenlik duvarı, `PROC_THREAD_ATTRIBUTE_HANDLE_LIST`, JobObject. |
| **`M:\LocalAI\agent_system`** *(Bizim Sistem)* | Phase 17.0 (`af2572d`) + Phase 17.1A (`phase17.1-job-object`) | Saf Python (`3.13`, `ctypes` + LangGraph) | Dahili | Çoklu ajan LangGraph + RAM-only `ApprovalGate` + `msvcrt` TOCTOU `FileOperations` + `PermissionManager` + AST & `windows_job.py` Job Object + 8 GB VRAM tek-model yönlendirici. |

---

## 3. Mimari Karşılaştırma Tablosu

| Kriter | `agent_system` (Bizim) | `rymorrisj/wincage` | `TarunKurella/sandboxrs-windows` | `OpenHands` (+ `software-agent-sdk`) | `microsoft/win32-app-isolation` | `openai/codex` (`windows-sandbox-rs`) |
|---|---|---|---|---|---|---|
| **Programlama Dili** | Python 3.13 | Python + C++ | Rust | TypeScript + Python | Yok (Docs) | Rust |
| **Mimari Rolü** | Tam AI Yazılım Ajanı + Sandbox | Süreç Sandbox + GPU Probe | Mekanizma Sandbox Kütüphanesi | Tam Ajan Platformu / SDK | Spec & Issue Deposu | Tam AI Ajan + Windows Sandbox |
| **Sandbox Yöntemi** | AST + Temp İzole Kopya + Job Object | AppContainer (C++ host) + Job Object | Modern Sandbox Probe / AppContainer + Job | Docker / K8s Konteyneri (Linux) | MSIX / Package Win32 App Isolation (Spec) | Restricted Token / AppContainer + ACL + WFP + Job |
| **AppContainer Desteği** | Yok *(Phase 17.1B hedefi)* | Var (`sandbox_host.exe`) | Var (`src/backend/appcontainer/`) | Yok (Docker kullanır) | Yalnız konsept belgesi | Var (`app_package.rs`, `cap.rs`) |
| **Job Object Desteği** | **Var (`windows_job.py`)** | Var (`job.py` / C++ `job.cpp`) | Var (`src/job.rs`) | Yok (Linux cgroup/Docker) | Yok | Var (`codex_utils_pty::JobObject`) |
| **Dosya Sistemi İzolasyonu** | Uygulama katmanı (`PermissionManager` + TOCTOU); OS ACL yok | Broker ACL + NTFS ADS geri alma + reparse skip | `FilesystemPlan` (`Hidden`/`ReadOnly`/`ReadWrite`) + ACL | Docker bind-mount | Paket sanallaştırma + kullanıcı dialog izni | `acl.rs`, `deny_read_acl.rs`, `workspace_acl.rs`, `no_reparse_dir.rs` |
| **Ağ Erişimi Kontrolü** | Uygulama (`validate_localhost_url` yalnızca LLM için; sandbox süreçleri kısıtsız) | AppContainer (varsayılan ağ kapalı, explicit capability ile) | AppContainer (varsayılan ağ kapalı) | Konteyner ağı | Capability bazlı | `wfp.rs` (Windows Filtering Platform) + AppContainer |
| **CPU / RAM Limitleri** | **Var:** Bellek (Job+Process) + CPU Hard Cap + ActiveProcess | Bellek (yalnız `ProcessMemoryLimit`) + CPU (`MIN_MAX_RATE`) | Bellek (`ProcessMemoryLimit`) + ActiveProcess; CPU yok | Docker `--memory` / `--cpus` | Yok | `JobObject` + timeout |
| **Süreç Ağacı Yönetimi** | `CREATE_SUSPENDED` + `KILL_ON_JOB_CLOSE` + `TerminateJobObject` | `CREATE_SUSPENDED` + `KILL_ON_JOB_CLOSE` (+ breakaway retry) | `CREATE_SUSPENDED` + `KILL_ON_JOB_CLOSE` | Konteyner PID 1 | Paket yaşam döngüsü | `JobObject` + `HANDLE_LIST` |
| **Win 11 Home Uyumluluğu** | **Doğrulanmış Tam Uyumlu** | Kuramsal uyumlu (MSVC/MSYS2 `.exe` ile) | Uyumlu (no-admin AppContainer) | **Native çalışmaz** (Docker+WSL2 ister) | Paket/MSIX kimliği gerektirir | Uyumlu (`codex-windows-sandbox-setup` opsiyonel elevation hariç) |

---

## 4. Güvenlik Karşılaştırması

| Güvenlik Boyutu | `agent_system` (Mevcut) | `wincage` | `sandboxrs-windows` | `OpenHands` | `openai/codex` (`windows-sandbox-rs`) |
|---|---|---|---|---|---|
| **Fail-Closed Davranışı** | Güçlü: `windows_job.py` atama hatasında süreci öldürür ve Windows dışı fallback yapmaz. | Native yolda güçlü (`kill` before `resume`); `process.py` breakaway retry kullanır. | Güçlü: politika çakışmalarını ve desteklenmeyen API'leri erken reddeder. | Agent server `/alive` kesilince çıkış 1; konteynersiz local modda yalıtım yok. | Çok güçlü: ACL/probe başarısızlığında güvenli geri düşüş veya reddetme. |
| **Reparse Point / Junction Kaçış Koruması** | Uygulama katmanında güçlü (`os.path.realpath` + NTFS junction testi var), ancak sandbox içinde OS ACL yok. | Güçlü (`container.cpp` `FILE_ATTRIBUTE_REPARSE_POINT` atlar). | Güçlü (`tests/reparse_points.rs` ile junction kaçış testi). | Docker mount sınırında. | Çok güçlü (`no_reparse_dir.rs` + testler). |
| **Pipe Deadlock & Handle Sızıntısı** | `_drain_pipe` EOF'a kadar boşaltır; `GetProcessHandleCount` testli. `HANDLE_LIST` henüz yok. | `_kill_and_drain` / `_drain_stderr`; host süreci arası handle devri. | `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` + private named pipes (`S:(ML;;NW;;;S-1-16-0)`). | Konteyner stdout/stderr akışı. | `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` (`proc_thread_attr.rs`) + `stdio_bridge.rs`. |
| **Secret Yönetimi** | `task_log.py` yalnızca 4 eski kalıp maskeler (`H3` boşlukları var); `ApprovalGate` RAM-only gizli fiş güçlü. | Kapsam dışı (süreç sarmalayıcı). | Kapsam dışı (env allowlist/temizleme odaklı). | `.env` / UI secret enjeksiyonu; session key koruması. | `dpapi.rs` + `env.rs` ortam temizliği. |
| **İnsan Onayı & TOCTOU** | **En güçlü yönümüz:** RAM-only `ApprovalGate`, kanonik SHA-256 parmak izi, `msvcrt` kilidi, zorunlu `evet` onayı. | Yok (`broker_files` yapılandırması). | Yok. | Confirmation mode / güvenlik analizörü. | `execpolicy` + onay modları. |

---

## 5. Puanlama ve Gerekçeler (100 Üzerinden — Yalnızca Kanıtlanan Özelliklere Puan)

Kriter ağırlıkları: **Sandbox & OS Güvenliği (25)** · **Agent Mimarisi (20)** · **Kod Çalıştırma Güvenliği (20)** · **Test & Doğrulama (15)** · **İnsan Onayı & İzin (10)** · **Bakım & Sürdürülebilirlik (10)**.

| Proje | Sandbox/OS (25) | Agent Mimarisi (20) | Kod Çalıştırma (20) | Test & Doğrulama (15) | Onay & İzin (10) | Bakım/Sürd. (10) | **TOPLAM (100)** |
|---|---|---|---|---|---|---|---|
| **`openai/codex` (`windows-sandbox-rs`)** | 23 | 19 | 18 | 13 | 9 | 9 | **91** |
| **`OpenHands` (+ `software-agent-sdk`)** | 16 *(Win Home native yok)* | 19 | 15 | 13 | 7 | 9 | **79** |
| **`agent_system` (Bizim Sistem — P17.1A)** | **11** | **16** | **13** | **13** | **9** | **7** | **69** |
| **`TarunKurella/sandboxrs-windows`** | 18 | 4 | 16 | 11 | 3 | 5 | **57** |
| **`rymorrisj/wincage`** | 17 | 3 | 14 | 9 | 3 | 5 | **51** |
| **`microsoft/win32-app-isolation`** | 0 *(kod yok)* | 0 | 0 | 0 | 0 | 3 | **3** |

- **Puanlama Gerekçe Özetleri:**
  - `agent_system` (69/100): İnsan onayı/TOCTOU (9/10), LangGraph/hafıza/VRAM yönlendiricisi (16/20) ve Win 11 Home'da bizzat koşan `136/136` offline test (13/15) yüksek puan getirir; **Sandbox/OS Güvenliği (11/25)** AppContainer + FS ACL + OS ağ kesintisi eksikliği nedeniyle düşük kalmıştır.
  - `openai/codex` (91/100): Gerçek Windows AI kodlama ajanında AppContainer/Restricted Token/WFP/Handle-List/Non-reparse hepsini birden üreten tek olgun açık kaynak referanstır.
  - `wincage` (51/100) & `sandboxrs-windows` (57/100): İkisi de LLM/ajan orkestrasyonu içermeyen salt süreç sandbox araçlarıdır (`Agent Mimarisi` 3–4/20); ancak OS izolasyon teknikleri açısından çok değerlidir. Ayrıca `wincage` CI'ı sadece `py_compile` koşturur (`Test: 9/15`), `sandboxrs-windows` kontrat testleri `#[ignore]` ve CI `continue-on-error: true` taşır (`Test: 11/15`).

---

## 6. Bizim Güçlü Yönlerimiz

1. **RAM-Only `ApprovalGate` & TOCTOU (`approval_gate.py`, `file_ops.py`):** OpenHands ve saf sandbox kütüphanelerinin çoğunda bulunmayan seviyede kriptografik kanonik plan parmak izi, yeniden başlatma sonrası eski onayı reddetme, `msvcrt` kilidi ve `undo_stack.json` geri alma mekanizması.
2. **RTX 4060 8 GB VRAM Donanım Bilinci (`model_router.py`):** Yerel `qwen2.5-coder-7b-instruct` ↔ `qwen/qwen3.5-4b` geçişinde `lms unload --all` + `nvidia-smi` kontrolü.
3. **Sıfır Harici Derleyicili Windows Job Object (`windows_job.py`):** `wincage` (C++ `sandbox_host.exe`) ve `sandboxrs-windows`/`codex` (Rust) aksine saf Python `ctypes` ile `CREATE_SUSPENDED`, `ACTIVE_PROCESS`, `JOB_MEMORY`, `CPU_RATE_HARD_CAP` ve sürekli pipe boşaltma sağlar; Windows 11 Home'da canlı kanıtlanmıştır.
4. **Olgun Çevrimdışı Test Disiplini:** 136/136 offline test (`tests/`), junction/symlink kaçış testleri, checkpoint bozulma testleri ve gerçek Windows Job Object testleri.

---

## 7. Bizim Eksiklerimiz

1. **OS Dosya Sistemi & Ağ İzolasyonu Eksikliği (En Kritik Eksik):** `code_validator.py` alt süreçleri hâlâ kullanıcının tam yetkili token'ı ile çalıştırır; AppContainer SID + explicit workspace ACL + `internetClient` olmadan ağ kesintisi yoktur.
2. **`PROC_THREAD_ATTRIBUTE_HANDLE_LIST` Eksikliği (`windows_job.py`):** `CreateProcessW` şu an `bInheritHandles=True` kullanır; üst süreçte kazara inheritable bırakılmış başka bir handle varsa çocuğa sızabilir (`sandboxrs-windows` ve `codex` `HANDLE_LIST` ile bunu tamamen kapatır).
3. **`code_validator.py` AST Eksikleri:** `sqlite3`, `asyncio`, `threading`, `tempfile`, `mmap`, `signal` yasaklı modül listesinde yoktur.
4. **`task_log.redact_secrets` Zayıflığı:** `llm_trust_eval` Phase 16 `H3` seviyesindeki (`ghp_`, `AKIA`, `xox*`, PEM, Basic Auth URI, `Bearer +/=`) kapsam burada henüz eksiktir.
5. **Paket/Ortam İzolasyonu:** `agent_system` içinde bağımsız `requirements.txt` ve `.venv` bulunmaz (`M:\LocalAI\.venv` paylaşılır).

---

## 8. Hangi Projelerden Hangi Bileşenler Alınabilir? (`REUSE` / `ADAPT` / `KEEP`)

| Bileşen / Yetenek | Karar | Kaynak & Teknik Gerekçe |
|---|---|---|
| **Windows Job Object (`windows_job.py`)** | **`KEEP`** | Saf Python, sıfır dış toolchain, `ACTIVE_PROCESS` + `JOB_MEMORY` + `CPU_RATE_HARD_CAP` + EOF pipe drenajı ile `wincage`/`sandboxrs-windows` Job kodlarından daha kapsamlı ve `agent_system`'a tam uyumlu. |
| **RAM-Only `ApprovalGate`, `FileOperations`, `PermissionManager`, `ModelRouter`, `AgentWorkflow`** | **`KEEP`** | İncelenen hiçbir sandbox reposunda bu bütünlükte yerel Windows onay+TOCTOU+VRAM mimarisi yok. |
| **AppContainer Pipe SDDL (`S:(ML;;NW;;;S-1-16-0)`) & `STARTUPINFOEXW` (`SECURITY_CAPABILITIES` + `HANDLE_LIST`)** | **`ADAPT`** | [`sandboxrs-windows/src/backend/appcontainer/spawn.rs`](https://github.com/TarunKurella/sandboxrs-windows/blob/main/src/backend/appcontainer/spawn.rs) ve [`openai/codex/.../proc_thread_attr.rs`](https://github.com/openai/codex/blob/main/codex-rs/windows-sandbox-rs/src/proc_thread_attr.rs) desenlerini Python `ctypes` yapıları olarak `windows_sandbox.py` içine uyarlamak (Phase 17.1B). |
| **Reparse-Point Atlamalı ACL Verme & Geri Alma** | **`ADAPT`** | [`wincage/src/container.cpp`](https://github.com/rymorrisj/wincage/blob/main/wincage/src/container.cpp) (`grant_tree_skip_reparse_points`) ve [`codex/.../no_reparse_dir.rs`](https://github.com/openai/codex/blob/main/codex-rs/windows-sandbox-rs/src/no_reparse_dir.rs) mantığını temp sandbox klasörüne dar ACL verirken uyarlamak; `tests/reparse_points.rs` test desenini kopyalamadan yeniden yazmak. |
| **`FilesystemPlan` Erişim Derleme Mantığı** | **`ADAPT`** | [`sandboxrs-windows/src/filesystem.rs`](https://github.com/TarunKurella/sandboxrs-windows/blob/main/src/filesystem.rs) çakışma reddi ve en spesifik yol önceliği modelini Phase 17.1B dosya politikasına uyarlamak. |
| **Doğrudan `wincage` / `sandboxrs-windows` / `OpenHands` / `win32-app-isolation` Paketi** | **REUSE EDİLMEZ** | `wincage` prebuilt `.exe` ve breakaway davranışı, `sandboxrs-windows` & `codex` Rust ikili derleme bağımlılığı, `OpenHands` Docker/WSL2 şartı (Win 11 Home'da kurulu değil) ve `win32-app-isolation`'ın yalnız doküman olması sebebiyle doğrudan bağımlılık eklemek sürdürülebilirliği bozar. *(Kendi `llm_trust_eval` projemizdeki `H3` `redact_secrets` regex seti ise aynı ekosistemdeki iç standart olarak `ADAPT` edilebilir.)* |

---

## 9. Lisans ve Bağımlılık Riskleri

| Risk Alanı | Bulgu | Değerlendirme |
|---|---|---|
| **Açık Kaynak Lisansları** | `wincage` (`MIT`), `sandboxrs-windows` (`MIT`), `OpenHands` (`MIT`), `win32-app-isolation` (`MIT`), `openai/codex` (`Apache-2.0`) | Tüm kaynaklar izin verici (permissive) lisanslardadır; `ADAPT` yoluyla desen/mimari esinlenmesinde GPL/copyleft bulaşma riski **yoktur** (yine de kod kopyalamak yerine kendi temiz Python uygulamamız yazılmalıdır). |
| **İkili Dağıtım & WDAC Riski (Windows 11 Home)** | Bu bilgisayarda Phase 16.5 doğrulamasında yeni üretilen imzasız `.exe` dosyalarının Windows Uygulama Denetimi (`WinError 4551`) ile engellenebildiği bizzat görülmüştür. | `wincage` (`sandbox_host.exe`) veya Rust `.exe` dağıtmak WDAC engeline takılma riski taşır; saf Python + `sys.executable` + Win32 `ctypes` API kullanmak bu riski en aza indirir. |
| **Olgunluk & Sürüm Riski** | `wincage` (`1`★, `0.1.0`), `sandboxrs-windows` (`3`★, `0.1.1`) genç/küçük projelerdir; `sandboxrs` `ProcessModel` API'si deneyseldir (`Experimental_CreateProcessInSandbox`). | Doğrudan `REUSE` bağımlılığı almak yerine, standart belgeye dayalı Win32 `userenv.CreateAppContainerProfile` + `STARTUPINFOEXW` API'lerini doğrudan Python'da kullanmak çok daha kararlıdır. |

---

## 10. Önerilen Yeni Mimari (`agent_system` Hedef Mimarisi)

```text
AssistantREPL (main.py) / EngineeringTaskRunner / LangGraph
   ├── PermissionManager (realpath + config.json)
   ├── ApprovalGate (RAM-only tek kullanımlık ticket_id + SHA-256)
   ├── FileOperations (msvcrt lock + TOCTOU SHA-256 + undo)
   ├── TaskLogger / StructuredLogger (H3 seviyesi fail-closed secret redaction)
   └── CodeValidator (AST Hardened + OS Containment Pipeline)
         ├── [Katman 1] AST Statik Doğrulama (sqlite3/asyncio/threading/mmap eklendi)
         ├── [Katman 2] Geçici Sandbox Klasörü (reparse-point engelli dar ACL)
         └── [Katman 3] windows_sandbox.py + windows_job.py (Saf Python ctypes)
               ├── AppContainer SID (internetClient YOK -> Ağ TAM KAPALI)
               ├── STARTUPINFOEXW (SECURITY_CAPABILITIES + PROC_THREAD_ATTRIBUTE_HANDLE_LIST)
               ├── CREATE_SUSPENDED -> AssignProcessToJobObject -> ResumeThread
               ├── JobLimits (CPU Hard Cap + Job/Process Memory + ActiveProcess + KILL_ON_CLOSE)
               └── Continuous Pipe Drainer (EOF'a kadar okuma + max_output_bytes sınırı)
```

---

## 11. Önceliklendirilmiş Yol Haritası

| Öncelik | Aşama | Somut İş Kalemi | Başarı Kriteri |
|---|---|---|---|
| **P0** | **Mevcut Durum** | Phase 17.1A (`windows_job.py`) | `136/136` offline test geçti (tamamlandı; commit onayı bekleniyor). |
| **P1** | **Phase 17.1B** | **Saf Python AppContainer + `HANDLE_LIST` + `ACL` (`windows_appcontainer.py` + `windows_job.py`)** | `sandboxrs-windows` ve `wincage` desenleriyle `internetClient` olmadan giden ağ engeli + dış klasöre yazma/okuma reddi + junction/reparse point testi Windows 11 Home'da canlı geçer. |
| **P2** | **Phase 17.2** | **`code_validator.py` AST Sıkılaştırması + `task_log.py` Secret Redaction (H3)** | `sqlite3`/`asyncio`/`threading`/`tempfile`/`mmap`/`signal` engellenir; `ghp_`/`AKIA`/`xox*`/PEM/`Bearer +/=`/`ticket-id` loglarda maskelenir. |
| **P3** | **Phase 17.3** | **Ortam & Gözlemlenebilirlik Güçlendirmesi** | `agent_system/requirements.txt` sabitlenir; SQLite store'lara WAL modu ve telemetri hata izleme eklenir. |

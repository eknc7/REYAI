# PHASE 17.0 — BASELINE & RECOVERY PREPARATION REPORT

**Proje Dizini:** `M:\LocalAI\agent_system`  
**Yedek Dizini:** `M:\LocalAI\agent_system_backup_phase17_0_20261129`  
**Tarih:** `2026-11-29`  
**Amaç:** Mevcut çalışan Agent System kodunu bozmadan incelemek, dış yedeğini alıp SHA-256 ile doğrulamak, Git başlangıcını hazırlamak (commit yapmadan) ve Windows 11 Home ortamındaki gerçek sandbox seçeneklerini belirlemek.

---

## 1. Mevcut Mimari (Mühendislik Özeti + Sade Türkçe Açıklama)

> **Sade Türkçeyle Sistem Nasıl Çalışır?**  
> Bu sistem yerel bilgisayarınızda çalışan bir **yapay zeka yazılım asistanıdır**. Siz bir görev verdiğinizde (`main.py`), sistem önce ne yapacağını planlar, yalnızca izin verdiğiniz klasör içindeki dosyaları okur (`permissions.py`), yeni veya değişmiş Python kodunu geçici bir deneme klasöründe statik güvenlik kontrolünden geçirip test eder (`code_validator.py`), ardından **insan onayı (`evet` yazmanız)** olmadan hiçbir gerçek dosyanızı değiştirmez (`approval_gate.py` + `file_ops.py`). Elektrik kesilse veya programı kapatsanız bile görev kaldığı yeri SQLite veritabanına kaydeder (`graph/workflow.py` + `task_planner.py`), fakat güvenlik nedeniyle **onay fişleri yalnızca RAM'de tutulur**; program yeniden açıldığında eski onayla dosya yazılmaz, sizden tekrar `evet` onayı istenir.

### Katmanlar ve Temel Bileşenler
- **Ana Giriş ve Yönlendirme (`main.py`, `router.py`, `model_router.py`, `llm_interface.py`, `config.json`):**
  - `main.py` (`AssistantREPL`): Komut satırı döngüsünü çalıştırır; `--yes`, `-y`, `--force`, `-f`, `--auto-approve` bayraklarını kesinlikle yasaklar (`FORBIDDEN_APPROVAL_FLAGS`).
  - `llm_interface.py` (`LMStudioClient`, `MockLLMClient`): Yalnızca `localhost`/`127.0.0.1`/`::1` adresine bağlanır ve `_NoRedirectHandler` ile HTTP yönlendirmesini engeller.
  - `model_router.py` (`ModelRouter`): RTX 4060 8 GB VRAM sınırı (`MAX_SAFE_VRAM_MB=7500`) için tek-aktif-model kuralı uygular (`qwen2.5-coder-7b-instruct` ve `qwen/qwen3.5-4b` arasında `lms unload --all` + `nvidia-smi` kontrolüyle geçiş).
- **Dosya Güvenliği ve İnsan Onayı (`permissions.py`, `file_ops.py`, `approval_gate.py`):**
  - `PermissionManager` (`config.json`): Şu an yalnızca `M:\LocalAI\workspace` izinli; `os.path.realpath` ile `..`, symlink ve NTFS junction kaçışlarını reddeder.
  - `FileOperations`: `config.json`, `backups/`, `logs/`, `state/` yollarını yazmaya kapatır (`_assert_not_protected`); 1 MB sınırı, unified diff önizlemesi, Windows `msvcrt` kilidi + açık dosya tanıtıcısı üzerinden SHA-256 **TOCTOU** doğrulaması ve `backups/undo_stack.json` ile geri alma (`undo`) sunar.
  - `ApprovalGate`: Ürettiği `ticket_id` ve `_process_secret` değerlerini yalnızca süreç RAM'inde tutar; `AgentState` veya SQLite'a **asla** yazmaz ve `consume_for_plan` ile tek kullanımlık tüketir.
- **Kod Doğrulama ve Mühendislik Akışı (`code_validator.py`, `engineering_runner.py`, `safe_math.py`):**
  - `code_validator.py`: Python için `validate_python_static` (AST tabanlı yasaklı modül/çağrı/dunder taraması), `run_isolated_python_validation` (geçici dizinde `python -I`), `run_workspace_pytest_sandbox` (çalışma alanını geçici klasöre salt-okunur kopyalayıp `python -s -m pytest` çalıştırma) ve MATLAB statik kontrolü yapar.
  - `EngineeringTaskRunner` (`engineering_runner.py`): Analiz -> çoklu dosya planı -> sandbox test -> kod gözden geçirme -> insan onayı -> rapor üretimi döngüsünü yönetir.
- **Orkestrasyon, Checkpoint ve Hafıza (`graph/workflow.py`, `graph/nodes.py`, `graph/state.py`, `task_planner.py`, `project_scanner.py`, `project_memory.py`, `observability.py`, `task_log.py`):**
  - `AgentWorkflow`: LangGraph `StateGraph` (`orchestrator`, `research`, `math`, `coder`, `assistant`, `human_approval`, `apply_write`, `cancel_write`) ve `SqliteSaver` (`state/checkpoints.sqlite`, 10 checkpoint / 63 writes) kullanır; `resume` sırasında diskteki dosyayı yeniden doğrulayıp taze onay ister.
  - `MultiSessionTaskPlanner`, `ProjectMemoryStore`, `AgentMetricsStore`, `StructuredLogger` ve `TaskLogger` çok oturumlu plan, proje hafızası ve olay günlüklerini yönetir.
- **Bağımlılıklar:** `agent_system` klasörü içinde ayrı `requirements.txt` veya `.venv` yoktur. Üst dizindeki [`M:\LocalAI\requirements.txt`](file:///M:/LocalAI/requirements.txt) (`openai>=1.50.0`, `requests>=2.32.0`, `psutil>=6.0.0`) ve üst `M:\LocalAI\.venv` (ek olarak `langgraph 1.2.24`, `langgraph-checkpoint-sqlite 3.1.3`, `pytest 9.2.0` vb.) kullanılmaktadır.

---

## 2. Dosya ve Klasör Envanteri

> **Dosya Sayısı Açıklaması:** Projede önbellekler (`__pycache__`, `.pytest_cache`) hariç toplam **37 adet dosya** vardır: **33 adet `.py` Python dosyası** + **4 adet yapılandırma/veri dosyası** (`config.json`, `backups\undo_stack.json`, `logs\tasks.jsonl`, `state\checkpoints.sqlite`). Önbellekler (`__pycache__/*.pyc` ve `.pytest_cache/`) dahil toplam fiziksel dosya sayısı **80**'dir.

- **Kök Python Modülleri (15 adet):** `approval_gate.py`, `code_validator.py`, `engineering_runner.py`, `file_ops.py`, `llm_interface.py`, `main.py`, `model_router.py`, `observability.py`, `permissions.py`, `project_memory.py`, `project_scanner.py`, `router.py`, `safe_math.py`, `task_log.py`, `task_planner.py`.
- **`graph\` Modülleri (4 adet):** `__init__.py`, `nodes.py`, `state.py`, `workflow.py`.
- **`tests\` Dosyaları (14 adet):** `conftest.py`, `test_llm_and_repl.py`, `test_permissions.py`, `test_task_log.py`, `test_phase2.py`, `test_phase3.py`, `test_phase4_langgraph.py`, `test_phase5_security_audit.py`, `test_phase6_multi_agent.py`, `test_phase7_live_and_validation.py`, `test_phase8_platform_and_sandbox.py`, `test_phase9_5_audit.py`, `test_phase9_engineering_agent.py`, `test_phase10_engineering.py`. *(Toplam: 15 + 4 + 14 = **33 adet `.py`**).*
- **Veri ve Çalışma Klasörleri:** `config.json` (60 bayt, `allowed_dirs=["M:\\LocalAI\\workspace"]`), `backups\undo_stack.json` (`[]`), `logs\tasks.jsonl` (29 satır), `state\checkpoints.sqlite` (73,728 bayt; `checkpoints`: 10 satır, `writes`: 63 satır).

---

## 3. Yedekleme Sonucu

- **Yedek Konumu:** `M:\LocalAI\agent_system_backup_phase17_0_20261129` (kaynak proje dışında)
- **Yöntem:** Önceden var olmadığı doğrulanarak `shutil.copytree` ile eksiksiz kopyalandı; mevcut hiçbir dosya üzerine yazılmadı.
- **Kopyalanan Dosya Sayısı:** `80 / 80` fiziksel dosya (`1,458,544` bayt).

---

## 4. SHA-256 Bütünlük Sonucu

- **Kaynak (`M:\LocalAI\agent_system`) Dosya Sayısı:** `80`
- **Yedek (`M:\LocalAI\agent_system_backup_phase17_0_20261129`) Dosya Sayısı:** `80`
- **Eşleşen SHA-256:** **`80 / 80` (`MATCH`)**
- **Eksik Dosya (`MISSING`):** `0` (`[]`)
- **Fazla Dosya (`EXTRA`):** `0` (`[]`)
- **Farklı Dosya (`MISMATCHED`):** `0` (`[]`)

*(Denetim sonunda da mevcut `.py` ve yapılandırma dosyalarının değişmediği tekrar doğrulanmıştır.)*

---

## 5. Git Durumu

- **Kurulu Git Sürümü:** `git version 2.56.1.windows.1`
- **Başlangıç Durumu:** `M:\LocalAI\agent_system\.git` yoktu.
- **Yapılan İşlemler:** Yalnızca `git init` çalıştırıldı ve hassas/çalışma zamanı dosyalarını korumak için [`.gitignore`](file:///M:/LocalAI/agent_system/.gitignore) oluşturuldu. **İlk commit ve push kesinlikle YAPILMADI** (kullanıcı onayı beklenmektedir).
- **`.gitignore` ile Hariç Tutulanlar:** `.env`, `.env.*`, `*.pem`, `*.key`, `*.pfx`, `*.p12`, `*secret*`, `*token*`, `*credentials*`, `__pycache__/`, `*.py[cod]`, `.pytest_cache/`, `.venv/`, `venv/`, `logs/`, `backups/`, `state/`, `*.sqlite*`, `*.db`, `*.jsonl`.
- **İlk Commit İçin Aday Dosyalar (35 dosya — `PHASE17_0_BASELINE_REPORT.md` hariç):** `.gitignore`, `config.json`, 15 kök `.py`, 4 `graph/*.py` ve 14 `tests/*.py` (`git status --short --untracked-files=all` ile doğrulandı).

---

## 6. Hassas Dosya Kontrolü

Tüm 80 dosya üzerinde (ham gizli değerler rapora yazılmadan) API anahtarı, token, özel anahtar, Basic Auth URI, parola ve kişisel yol taraması yapıldı:

- **`.env` / Gerçek API Anahtarı / Özel Anahtar Dosyası:** **Bulunamadı (`0` gerçek gizli anahtar).**
- **Yalnızca Test İçi Sentetik Dize Eşleşmeleri:** `tests\test_phase5_security_audit.py` (satır 502, 503, 507), `tests\test_phase7_live_and_validation.py` (satır 340, 341), `tests\test_phase9_5_audit.py` (satır 59) ve `tests\test_phase9_engineering_agent.py` (satır 56) içinde yalnızca maskeleme testleri için kullanılan sentetik test tokenları mevcuttur (gerçek anahtar değildir).
- **Çalışma Zamanı Geçmişi (`logs\tasks.jsonl`, `state\checkpoints.sqlite`, `backups\undo_stack.json`):** Yerel operasyonel geçmiş içerdiğinden `.gitignore` ile Git kapsamı dışına alındı.

---

## 7. Test Altyapısı ve Test Sonuçları

- **Sistem `python` (`Python 3.13.15`):** `pytest` **kurulu değil** (`No module named pytest`).
- **Üst Dizin `M:\LocalAI\.venv` (`Python 3.13.15`):** **`pytest 9.2.0`** ve tüm çalışma bağımlılıkları (`langgraph 1.2.24`, `langgraph-checkpoint-sqlite 3.1.3`, `psutil 7.2.2`, `openai 3.60.0`, `requests 2.34.2`) mevcut. (Kurallara uyularak hiçbir yeni paket yüklenmedi veya kaldırılmadı.)
- **Güvenli Çevrimdışı Test Çalıştırması (`M:\LocalAI\.venv\Scripts\python.exe -m pytest tests -m "not live" -v -W default` — geçici `cache_dir` ve `basetemp` ile):**
  - **Toplanan:** `131` test
  - **Geçen (`PASSED`):** **`125`**
  - **Başarısız / Atlanan:** `0 failed`, `0 skipped`
  - **Hariç Tutulan (`DESELECTED`):** **`6`** adet canlı LM Studio testi (`@pytest.mark.live`: `test_phase2.py`, `test_phase4_langgraph.py`, `test_phase7_live_and_validation.py`, `test_phase8_platform_and_sandbox.py`, `test_phase9_engineering_agent.py`, `test_phase10_engineering.py`)

---

## 8. Windows Sandbox Seçenekleri (Gerçek Sistem Tespitiyle)

**Gerçek Host Bulgusu:** Bu bilgisayar **`Microsoft Windows 11 Home Single Language (10.0.26300, Build 26300)`** sürümündedir.  
Canlı kontrollerde: `CreateJobObjectW` **çalışıyor (`True`)**, `userenv.CreateAppContainerProfile` **mevcut (`True`)**, **`WindowsSandbox.exe` YOK (`False`)**, **`docker` YOK (`None`)**, **`WSL` yüklü değil**, **`vmms` / `hns` / `com.docker.service` servisleri YOK** (yalnızca `HypervisorPresent=True`).

| Seçenek | Güvenlik Seviyesi | Kurulum Gereksinimi (Bu Makine) | Windows Uyumluluğu (Win 11 Home) | Ağ İzolasyonu | Dosya Erişim Kontrolü | CPU / RAM Sınırlandırması | `agent_system` Entegrasyon Zorluğu |
|---|---|---|---|---|---|---|---|
| **Windows Job Objects** | Orta (İşlem yaşam döngüsü + kaynak kotası; FS/ağ yalıtmaz) | Ek kurulum **yok** (`kernel32.CreateJobObjectW` yerleşik, test edildi `err=0`) | Tam uyumlu (`Win 11 Home`) | Yok (diğer katman gerekir) | Yok (Python ACL/dizin sınırı gerekir) | **Güçlü:** `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, CPU rate/zaman ve bellek limiti (`JobMemoryLimit`) | **Kolay** (`ctypes` ile `code_validator.py` alt süreçlerine sarılabilir) |
| **Windows AppContainer** | Yüksek (Kernel seviyesi Capability SID + düşük bütünlük) | Ek paket **yok** (`userenv.dll` API mevcut, doğrulanmış `True`) | Tam uyumlu (`Win 11 Home`, standart kullanıcı) | **Güçlü:** `internetClient` capability verilmezse tüm giden ağ kesilir | **Güçlü:** Yalnızca explicit ACL verilen temp sandbox klasörüne okuma/yazma | Kendi başına yok — **Job Object ile birleştirilince tam** | **Orta / Zor** (`CreateProcessW` + `STARTUPINFOEX` + `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES` + temp dizin ACL'i gerektirir) |
| **Windows Sandbox** | Çok Yüksek (Tek kullanımlık hafif VM) | Kullanılabilir **değil** (`WindowsSandbox.exe` yok) | **Uyumsuz** (Windows 11 **Pro/Enterprise** gerektirir, Home'da resmi destek yok) | Tam VM sanal anahtarı | Host-paylaşımlı salt-okunur/izole haritalama | VM konfigürasyonlu (`MemoryInMB`) | **Çok Zor** (`.wsb` başlatma süresi 10+ sn, senkron `TaskRunner` test döngüsüne yavaş) |
| **Hyper-V İzolasyonu** | Çok Yüksek (Tam donanım sanallaştırması) | `vmms` servisi **yok**; Win 11 Home desteklemiyor | **Uyumsuz** (`Home` sürümünde Hyper-V yönetim rolü yok) | Tam sanal vSwitch | VM diski / izole paylaşım | Tam sanal CPU & RAM ayarı | **Çok Zor / Uygulanamaz** (Home sürüm yükseltmesi gerekir) |
| **Docker İzolasyonu** | Yüksek (Linux konteyner + cgroup + ağ `--network=none`) | **Kurulu değil** (`docker` yok, `WSL` yüklü değil); Docker Desktop + WSL2 kurulumu gerekir | WSL2 üzerinden sonradan kurulabilir (uygun lisans/kurulum gerektirir) | **Tam (`--network=none`)** | Volume ACL (`-v dir:ro`) | **Tam (`--cpus`, `--memory`, `--pids-limit`)** | **Orta** (Kurulursa kolay, ancak makinede kurulu değil ve daemon başlatma yükü getirir) |

> **Sade Türkçe Özet:** Bilgisayarınız **Windows 11 Home** olduğu için Windows Sandbox ve Hyper-V bu sistemde yoktur, Docker/WSL de kurulu değildir. Buna karşın Windows'un kendi çekirdek özellikleri olan **Job Objects** (CPU/RAM/süreç sınırı ve torun süreçleri öldürme) ile **AppContainer** (ağ ve dosya erişimini çekirdekten kesme) hiçbir ek program kurmadan bu bilgisayarda doğrudan kullanılabilir durumdadır.

---

## 9. Mevcut Güvenlik Açıkları (Doğrudan Kod İncelemesinden)

1. **`code_validator.py` İçinde OS Çekirdek Sandbox Eksikliği (Yüksek Risk):** `run_isolated_python_validation` (satır 229) ve `run_workspace_pytest_sandbox` (satır 463) yalnızca `subprocess.run([sys.executable, "-I"/"-s", ...])` çalıştırır. CPU/RAM limiti, torun süreç ağacı temizliği (`KILL_ON_JOB_CLOSE`), ağ izolasyonu ve OS dosya sistemi kısıtlaması yoktur.
2. **`validate_python_static` AST Eksikleri ve `pytest` Workspace Riski (Orta/Yüksek Risk):** [`code_validator.py#L21-L47`](file:///M:/LocalAI/agent_system/code_validator.py#L21-L47) yasaklı modül listesinde `sqlite3`, `asyncio`, `threading`, `tempfile`, `mmap`, `signal` bulunmaz (örneğin `sqlite3` dosya açabilir; `while True: pass` timeout dolana kadar tam çekirdek tüketir ve açılan alt süreçler yetim kalabilir). Ayrıca `run_workspace_pytest_sandbox` gerçek workspace içindeki mevcut testlerin dinamik yan etkilerini yalnızca AST kara listesiyle engellemeye çalışır.
3. **`task_log.redact_secrets` Zayıf Maskeleme Kalıpları (Orta Risk):** [`task_log.py#L15-L31`](file:///M:/LocalAI/agent_system/task_log.py#L15-L31) (ve onu kullanan `observability.py`, `task_planner.py`, `project_memory.py`) yalnızca 4 temel kalıbı maskeler; `Bearer` içindeki `+/=` Base64 karakterleri kesilir ve `ghp_`, `github_pat_`, `AKIA`, `xox*`, PEM özel anahtar blokları ile Basic Auth URI (`scheme://user:pass@host`) maskelenmez.
4. **Hata Yutma ve SQLite Eşzamanlılık Sınırı (Düşük/Orta Risk):** [`graph/nodes.py#L127`](file:///M:/LocalAI/agent_system/graph/nodes.py#L127) telemetri kayıt hatalarını `except Exception: pass` ile gizler; `AgentMetricsStore`, `ProjectMemoryStore` ve `MultiSessionTaskPlanner` WAL modu kullanmaz.
5. **Ortam İzolasyonu Belirsizliği (Düşük Risk):** `agent_system` kendi içinde `requirements.txt` veya izole `.venv` barındırmaz; sistem Python'da `pytest` yoktur ve üst `M:\LocalAI\.venv` üzerine bağımlıdır.

---

## 10. Phase 17.1 İçin Önerilen Uygulama Planı (Kullanıcı Onayı Sonrası)

1. **İlk Git Commit'i (Onayınızla):** İsterseniz şimdi hazırlanan `.gitignore` ile 35 temel dosyanın (`logs/`, `state/`, `backups/` hariç) ilk temiz baseline commit'ini atın.
2. **Katman 1 — Windows Job Object Sarmalayıcısı (`code_validator.py`):** Harici kurulum gerektirmeden `CreateJobObjectW` + `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` + bellek (`JobMemoryLimit`) + aktif süreç sayısı sınırı ekleyerek torun süreç sızıntısını ve RAM/fork-bomb riskini kapatın.
3. **Katman 2 — Windows AppContainer + Minimal ACL (`Win 11 Home` Uyumlu):** `userenv.CreateAppContainerProfile` + `STARTUPINFOEX` (`PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES`) ile `python -I` aday kodunu ağ yetkisi (`internetClient`) olmadan ve yalnızca geçici sandbox klasörü ACL'i ile çalıştırın (ve `LLM`/kullanıcı ortamı ile sandbox ayrımını doğrulayın).
4. **AST & Secret Redaction Güncellemesi:** `code_validator.py` kara/izinli modül sınırını sıkılaştırın (`sqlite3`, `asyncio`, `threading`, `tempfile`, `mmap` vb. ekleyin); `task_log.redact_secrets` fonksiyonunu `llm_trust_eval` Phase 16 `H3` seviyesine (`ghp_`, `AKIA`, `xox*`, PEM, Basic Auth URI, `Bearer` `+/=`, fail-closed) yükseltin.
5. **Proje İçi İzolasyon (`agent_system/requirements.txt` + `.venv` doğrulaması):** Çalışan bağımlılıkları kilitleyin ve tüm yeni kontroller için adversarial kaçış testleri ekleyin.

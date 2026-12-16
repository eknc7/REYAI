# PHASE 17.1B-3 — Independent Security & Architecture Audit

**Proje:** `M:\LocalAI\agent_system`  
**Branch:** `phase17.1-job-object`  
**Temel Checkpoint Commit:** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194` (`7a0f10b feat(sandbox): complete Phase 17.1 Windows Job Object and AppContainer process isolation`)  
**Denetlenen Tasarım Belgesi:** `PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md`  
**Tarih:** `2026-12-01`  
**Denetim Türü:** Tamamen salt-okunur (READ-ONLY) bağımsız güvenlik ve mimari denetim *(hiçbir `.py`, test, config veya mevcut rapor dosyasına dokunulmamıştır; paket kurulmamış, runtime indirilmemiş, commit/push yapılmamıştır)*.

---

## 1. Executive Summary & Nihai Karar

### Nihai Karar: **`CONDITIONAL GO`**

Seçilen mimari — **resmî CPython 3.13 Windows Embeddable Package + sabitlenmiş çevrimdışı `pytest` wheel katmanından oluşan, SHA-256 doğrulamalı, workspace'ten ayrı konumda `RX` (`0x001200A9`) izinli değişmez runtime image** — teknik olarak doğrudur ve mevcut Windows 11 Home (yönetici olmayan kullanıcı) AppContainer + Job Object çekirdeğiyle uyumludur. Tasarımın temel güvenlik varsayımları sağlamdır ve gereksiz servis/VM karmaşasından kaçınmaktadır.

**Ancak Adım 17.1B-3A uygulamasına doğrudan geçilmeden önce denetimde saptanan teknik yanlışların ve yüksek önem dereceli güvenlik boşluklarının düzeltilmesi zorunludur (`4 High`, `3 Medium`, `2 Low` — toplam `9` bulgu):**
1. **`pytest 9.2.0` bağımlılık eksikliği (`F-B3-01` — HIGH):** Konak ortamda doğrulanmış `pytest 9.2.0` zorunlu olarak `pygments>=2.15` ister; tasarımın paket listesinde (`colorama`, `iniconfig`, `packaging`, `pluggy`) **`pygments` eksiktir**. Bu eksiklik düzeltilmezse `python -m pytest` imajı çalışma zamanında `ModuleNotFoundError: No module named 'pygments'` ile kırılır.
2. **Embeddable CPython dizin yapısı hatası (`F-B3-02` — HIGH):** Tasarım, CPython 3.13 Windows Embeddable paketinde bir `DLLs\` alt klasörü olduğunu varsaymaktadır. Gerçek CPython Windows Embeddable paketinde `.pyd` uzantıları ve bağımlı DLL'ler **kök dizinde (`.`)** yer alır (`DLLs\` alt dizini yoktur); bu varsayım manifest/._pth yollarında ve `pytest` bootstrap'ında kırılmaya yol açar.
3. **`runtime_manifest.json` güven kökü döngüselliği (`F-B3-03` — HIGH):** Ön-koşu doğrulamasında `runtime_manifest.json` içindeki hash'ler diskten okunurken, **beklenen root manifest SHA-256 özeti güvenilen kaynak kod/spec içinde sabitlenmezse** konak-tarafı saldırı veya bozuk/ikame edilmiş manifest tespit edilemez.
4. **`pyproject.toml` / `pytest.ini` / `setup.cfg` üzerinden politika atlatma (`F-B3-04` — HIGH):** Mevcut `code_validator.py:378-382` çalışma alanındaki bu üç yapılandırma dosyasını kopyalar. Güvenilmeyen çalışma alanı `addopts = -p myplugin` veya `pythonpath = ...` tanımlarsa `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` ve runner `sys.path` sırasını atlatabilir.

Bu zorunlu düzeltmeler (`Bölüm 8`'deki 6 minimum karar) netleştirildikten ve tasarım belgesi revize edildikten sonra 17.1B-3A uygulanabilir (**NO-GO gerekmez; temel mimari geçerlidir**).

---

## 2. Git Güvenlik Denetimi

### Başlangıç Durumu (Doğrulanan Gerçekler)
- **`git branch --show-current`:** `phase17.1-job-object`
- **`git rev-parse HEAD`:** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194` (`7a0f10b`)
- **`git status --short`:** `?? PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md`
- Takip edilen hiçbir dosyada (`code_validator.py`, `engineering_runner.py` vb.) değişiklik, silme, staged fark veya kapsam dışı dosya bulunmamaktadır.

### Bitiş Durumu (Doğrulanan Gerçekler)
- Denetim sonunda yalnızca yeni denetim belgesi `?? PHASE17_1B_3_INDEPENDENT_SECURITY_AUDIT.md` eklenecek; tracked dosyalar ve `HEAD` (`7a0f10b`) birebir korunacaktır.

---

## 3. Kaynak Kod Doğrulama Özeti

Tasarım belgesindeki teknik iddialar aşağıdaki dosyalarla doğrudan karşılaştırılmıştır:
- [PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md) (`1-341`)
- [windows_appcontainer.py](file:///M:/LocalAI/agent_system/windows_appcontainer.py) (`1-1237`)
- [windows_job.py](file:///M:/LocalAI/agent_system/windows_job.py) (`1-1095`)
- [code_validator.py](file:///M:/LocalAI/agent_system/code_validator.py) (`1-571`)
- [engineering_runner.py](file:///M:/LocalAI/agent_system/engineering_runner.py) (`255-320` ve Phase 17.1A farkları)
- [tests/test_phase17_1_job_object.py](file:///M:/LocalAI/agent_system/tests/test_phase17_1_job_object.py), [tests/test_phase17_1_appcontainer.py](file:///M:/LocalAI/agent_system/tests/test_phase17_1_appcontainer.py), [tests/test_phase17_1_appcontainer_process.py](file:///M:/LocalAI/agent_system/tests/test_phase17_1_appcontainer_process.py)
- [PHASE17_1B_2A_APPCONTAINER_PROFILE_REPORT.md](file:///M:/LocalAI/agent_system/PHASE17_1B_2A_APPCONTAINER_PROFILE_REPORT.md), [PHASE17_1B_2B_PROCESS_INTEGRATION_REPORT.md](file:///M:/LocalAI/agent_system/PHASE17_1B_2B_PROCESS_INTEGRATION_REPORT.md), [PHASE17_1B_APPCONTAINER_DESIGN.md](file:///M:/LocalAI/agent_system/PHASE17_1B_APPCONTAINER_DESIGN.md)
- Konak `.venv` metadata çıktısı: `pytest 9.2.0` (`colorama>=0.4; sys_platform == "win32"`, `iniconfig>=2`, `packaging>=24`, `pluggy<2,>=1.6`, **`pygments>=2.15`**).

### Tasarımdaki Doğrulanan Gerçekler vs. Hatalı Varsayımlar
- **Doğrulanan gerçekler:**
  - `code_validator.py:240,480` hâlâ `run_in_job_object` + `sys.executable` kullanıyor; konak `os.environ["PATH"]` kopyalanıyor (`233-235, 473-475`); `PYTHONPATH=sandbox_dir` konuyor (`471`).
  - `windows_appcontainer.py:1143-1237` (`build_appcontainer_env`) 9 kritik env anahtarını case-insensitive koruyor ve `extra_path_entries` için mutable workspace'i reddediyor.
  - `windows_job.py:960-1104` (`run_in_appcontainer_job`) `CREATE_SUSPENDED`, `AssignProcessToJobObject`, `HANDLE_LIST`, `SECURITY_CAPABILITIES` (`CapabilityCount=0`), `_ACTIVE_PROFILE_LEASES` ve `_validate_appcontainer_cwd` mekanizmalarını içeriyor.
  - `%USERPROFILE%` altındaki Python (`base_exe`) AppContainer içinde başlatılamıyor (`tests/test_phase17_1_appcontainer_process.py:621-629`).
- **Hatalı veya eksik teknik iddialar:**
  - Embeddable CPython 3.13'te `DLLs\` klasörü bulunduğunun varsayılması (**yanlış** — `F-B3-02`).
  - `pytest` bağımlılıklarından `pygments`'in atlanması (**eksik / çalışmayı kırar** — `F-B3-01`).
  - `AgentSystem.RuntimeReader` gibi ikinci bir sabit profil SID'inin, her koşudaki tekil `AgentSystem.AC.<id>` profili tarafından okunabileceğinin öne sürülmesi (**Windows AppContainer SID modelinde geçersiz** — `F-B3-05`).
  - `os.replace(staging_dir, final_image_dir)` işleminin Windows'ta hedef dizin varsa atomik değiştireceği veya `msvcrt.locking`'in paylaşılan okuyucu/yazıcı lease'i vereceği varsayımı (**yanlış** — `F-B3-06`).

---

## 4. Kritik Güvenlik Denetimleri

### 4.1 CPython Embeddable Package
- **Gerçek Dizin Yapısı:** Resmî CPython 3.13 Windows Embeddable Package (amd64) düz (flat) bir yapıya sahiptir: `python.exe`, `python313.dll`, `python3.dll`, `vcruntime140.dll`, `vcruntime140_1.dll`, `python313.zip` (standart kütüphane), `python313._pth` ve tüm standart `.pyd` + `libffi`/`sqlite3`/`libcrypto`/`libssl` DLL'leri doğrudan **imaj kökünde** bulunur; tam kurulumdaki gibi ayrı bir `DLLs\` alt dizini yoktur.
- **`python313._pth` ve `import site`:** İmaj kökünde `python313._pth` bulunduğunda CPython başlatıcısı (`Modules/getpath.py`) kayıt defteri, `PYTHONHOME` ve `PYTHONPATH` yollarını **yok sayar** ve `#import site` yorum satırı olarak bırakılırsa `site` modülünü hiç yüklemez. Üçüncü parti `Lib\site-packages` yolunu açmak için `python313._pth` içine açıkça `Lib\site-packages` (göreli yol) yazılır **ve `import site` kapalı tutulmaya devam edilir**. Bu sayede hem `pytest` import edilebilir hem de `.pth` dosyaları ve `sitecustomize.py`/`usercustomize.py` tamamen devre dışı kalır.
- **`-I` ve `-P` Bayrakları:** `-I` bayrağı `-E` + `-s` + `-P` bayraklarını içerir; yani `PYTHONPATH`/`PYTHONHOME`/`PYTHONSTARTUP` yok sayılır, user site-packages kapalıdır ve script/cwd `sys.path[0]` yapılmaz. Ancak çalışma zamanında `unittest` / `pytest` kullanılacaksa dikkat: `python313.zip` içinde `unittest` mevcuttur; `pytest` ise `pygments`, `pluggy`, `packaging`, `iniconfig`, `colorama` ister (`pygments` şarttır — `F-B3-01`).
- **DLL Bağımlılıkları:** Embeddable pakette `vcruntime140.dll` ve `vcruntime140_1.dll` zaten paket içinde gelir; ayrıca `System32` altındaki temel Win32 DLL'leri `ALL APPLICATION PACKAGES` (`S-1-15-2-1`) üzerinden AppContainer tarafından okunabilir.

### 4.2 Python Import Güvenliği
- **`sys.path` Sıralaması ve Shadowing:** Tek dosya modunda (`_sandbox_runner.py`), `-I` altında `importlib.util.spec_from_file_location("candidate_mod", module_path)` doğrudan yolu yükler; ancak aday dosya aynı klasördeki başka bir modülü `import foo` ile çekmek isterse `cwd` (`-P` nedeniyle) otomatik eklenmediğinden güvendedir — yalnız `pytest` modunda `sandbox_dir` (ve `sandbox_dir/src`) açıkça `sys.path` **sonuna** eklenmelidir. `code_validator.py:471` şu an `PYTHONPATH` kullandığı için `sandbox_dir`'i standart kütüphane **önüne** değil (stdlib `zipimport`/builtin sonrası ama) yine de kullanıcı site/üçüncü parti önceliğini bozabilecek konuma koyabilmektedir.
- **Bootstrap Script Konumu (`F-B3-07`):** Mevcut `code_validator.py:224-226` `_sandbox_runner.py` dosyasını yazılabilir geçici workspace'e yazar. B-3'te runner ve `pytest` bootstrap betiği mutlaka **salt-okunur (`RX`) runtime image içine** konmalı, yazılabilir workspace'e koyulmamalıdır.
- **`pytest11` Plugin ve Workspace Config (`F-B3-04`):** `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` giriş noktası eklentilerini engeller, **ancak workspace içindeki `pyproject.toml`, `pytest.ini`, `setup.cfg` veya `conftest.py` içindeki `addopts` / `pythonpath` direktiflerini veya `pytest` CLI eklentisi (`-p`) enjeksiyonlarını engellemez**. `pytest` çağrısında `-c <controlled_empty_ini>` veya config kopyalamada katı allowlist kullanılmazsa `addopts` politikayı delebilir.
- **`zipimport`:** `python313._pth` yalnızca `python313.zip`, `.` ve `Lib\site-packages` listelediğinde çalışma alanı içindeki `.zip`/`.whl` dosyaları `sys.path`'e girmez.

### 4.3 Runtime Bütünlüğü
- **Manifest Güvenilirliği (`F-B3-03`):** `runtime_manifest.json` sadece disk üzerinde tutulup aynı dosya içindeki hash'lerle kendi kendini doğruluyorsa, diske yazabilen bir aktör (veya yarım/manipüle edilmiş kurulum) manifesti de yeniden imzalayabilir/değiştirebilir. Beklenen **manifest SHA-256 özeti (veya pinned spec hash'i) mutlaka güvenilen uygulama kodu/konfigürasyonu içinde sabitlenmelidir**.
- **TOCTOU & Same-User Host Sınırı (Windows 11 Home):** Standart kullanıcı `%LOCALAPPDATA%` altındaki kendi dosyalarına yazma yetkisine sahiptir. Bu nedenle AppContainer dışındaki başka bir konak sürecin TOCTOU penceresinde değişiklik yapması OS tarafından engellenemez (yalnız Admin kurulumda `ProgramData` + `Users:RX` ile engellenebilir). Tasarım belgesinin bu sınırı açık kabul etmesi doğrudur; ancak ön-koşu manifest kontrolünün **pinned root hash** ile yapılması ve başlatma öncesi tüm dosyaları denetlemesi şarttır.
- **Üst Dizin ACL ve `RX` Yeterliliği:** Windows'ta `SeChangeNotifyPrivilege` ("Bypass traverse checking") varsayılan olarak tüm standart kullanıcı ve AppContainer token'larında etkindir. Bu sayede `%LOCALAPPDATA%\LocalAI\runtime_images\<image_id>` hedefine `RX` (`0x001200A9`: `FILE_GENERIC_READ | FILE_GENERIC_EXECUTE`) verildiğinde üst dizinlere (`Users\...\AppData\Local`) liste/okuma ACL'i vermeye **gerek yoktur** — üst klasörler AppContainer'a kapalı kalır! Ancak bu davranış yalnızca testle kanıtlanmalıdır (varsayım olarak değil, Grup C testi ile).

### 4.4 Windows Güvenliği
- **AppContainer ACL Modeli (`F-B3-05`):** Windows'ta her AppContainer profil adının SID'i tekildir (`S-1-15-2-<hash>`). `Profil-A` (örn. `AgentSystem.AC.123`) altında çalışan süreç token'ı, başka bir `Profil-B` (`AgentSystem.RuntimeReader`) SID'ine sahip değildir; dolayısıyla `Profil-B` için verilen ACL `Profil-A` sürecine erişim **sağlamaz**! Yalnızca şu iki model geçerlidir:
  1. **Model A — Per-Run Profil SID'i + `RX` (`0x001200A9`):** Her görev başında (veya mevcut runtime için) geçerli görevin profil SID'ine `RX` verilir, çıkışta geri alınır. *(Ancak her dosya için `GetNamedSecurityInfoW`/`SetNamedSecurityInfoW` yayılımı yüzlerce dosyada gecikme yaratır ve eşzamanlı çalışma halinde ACL ekle/çıkar kilidi gerektirir.)*
  2. **Model B — Salt-Okunur Runtime İmajına Adanmış `S-1-15-2-1` (`ALL APPLICATION PACKAGES`) `RX`:** Güvenlik sınırı (`_FORBIDDEN_WELL_KNOWN_SIDS`, `windows_appcontainer.py:95,468-471`) `validate_appcontainer_sid_string` ve **`grant_workspace_acl`** (`RWX`) için konmuştur ve workspace için **mutlaka korunmalıdır**. Buna karşılık, **hiçbir sır/kullanıcı verisi içermeyen tamamen değişmez salt-okunur runtime imajına** yalnız `grant_runtime_readonly_acl` üzerinden **yalnız `RX` (`0x001200A9`, sıfır yazma/silme/ekleme)** olarak `S-1-15-2-1` (veya Model A) uygulanması `System32` modeliyle tutarlıdır. *Önemli karar:* Model A mı Model B mi seçileceği 3A öncesi tek bir net karar olarak bağlanmalı ve `_FORBIDDEN_WELL_KNOWN_SIDS` korumasını **asla gevşetmeden** uygulanmalıdır.
- **`build_appcontainer_env` & Env Enjeksiyonu (`F-B3-08`):** `windows_appcontainer.py:96-106,1143-1237` halihazırda `SYSTEMROOT`, `WINDIR`, `SYSTEMDRIVE`, `PATH`, `TEMP`, `TMP`, `LOCALAPPDATA`, `APPDATA`, `USERPROFILE` için sağlam koruma sunar, ancak `PYTEST_PLUGINS`, `PYTEST_ADDOPTS` ve `PYTHON*` değişkenleri henüz yasaklı listede değildir (`-I` Python env'lerini yoksayar fakat `PYTEST_*` env'lerini yoksaymaz!).
- **Atomik Değiştirme & Kilit (`F-B3-06`):** Windows'ta `os.replace(src_dir, dst_dir)` hedef `dst_dir` **zaten mevcut ve boş değilse `PermissionError` / `OSError` fırlatır** (POSIX gibi mevcut dizini atomik ezmez). Ayrıca Python `msvcrt.locking` yalnız tam byte-range özel kilidi sunar, paylaşılan okuyucu (`LOCKFILE_SHARED`) + özel yazıcı (`LOCKFILE_EXCLUSIVE_LOCK`) semantiği sağlamaz. Lease için süreç içi sayaç (`_ACTIVE_RUNTIME_LEASES`) + Windows `LockFileEx` (veya eski imajları yalnız yeni sürüm kurulumu dışında silme) kullanılmalıdır.
- **Job Object & Handle Inheritance:** Seçenek 3, mevcut `windows_job.py` (`CREATE_SUSPENDED -> AssignProcessToJobObject -> ResumeThread`, `HANDLE_LIST`, `ISOLATED_PYTHON_JOB_LIMITS`, `WORKSPACE_PYTEST_JOB_LIMITS`, `JobRunResult`) tasarımını **hiç bozmadan** korunur.

---

## 5. Üç Mimarinin Bağımsız Karşılaştırması

| Kriter | 1. CPython Embeddable (Tek Başına) | 2. Tam CPython Kurulumu / Konak `.venv` | 3. Önceden Hazırlanmış Immutable Runtime Image |
|---|---|---|---|
| **Güvenlik** | Yüksek (`_pth` izolasyonu var), ama `pytest` yok. | Zayıf (`%USERPROFILE%` ACL sızıntı riski + tüm konak paketleri görünür). | **En yüksek** (yalnız `F-B3-01..06` düzeltildiğinde): minimal yüzey, sıfır konak `.venv` paylaşımı, hash-doğrulanmış dosyalar. |
| **AppContainer Uyumluluğu** | Çok yüksek. | Düşük (`venvlauncher` + iki dizin ACL sorunu). | **Çok yüksek** (`%LOCALAPPDATA%\LocalAI\runtime_images`, konak Python'a dokunmaz). |
| **Paket Yönetimi** | Eksik (`pytest` çalışmaz). | Kontrolsüz (konak `.venv` ile bağlı). | **Deterministik** (`pytest 9.2.0` = `pluggy`, `packaging`, `iniconfig`, `pygments`, `colorama`). |
| **Bakım & Operasyon** | Düşük ama yetersiz. | Kırılgan (`pip install` yan etkileri). | **Orta**: İlk kurulumda çevrimdışı bundle/wheel doğrulama gerektirir; çalışma zamanında az bakım ister. |

**Değerlendirme:** Seçenek 3 (`Önceden hazırlanmış immutable runtime image`) gerçek Windows 11 Home koşullarında **uygulanabilirdir**; tek şart yukarıdaki `F-B3-01..F-B3-06` düzeltmelerinin tasarıma işlenmesidir.

---

## 6. Eksik Testlerin Analizi (16 Senaryo)

> **Kesin Kural:** Mock ve unit testler yalnızca kod akışını, istisna yollarını ve manifest/zip-slip doğrulama mantığını test eder; **mock testler gerçek Windows ACL, DLL loader, Job Object veya AppContainer izolasyonunu KESİNLİKLE kanıtlamaz.** Gerçek güvenlik kanıtı yalnızca **Real Windows Security Test** kategorisindeki testlerden gelir.

| # | Test Senaryosu | Kategori | Tasarımda Durumu / Eksik Nokta |
|---|---|---|---|
| 1 | Hash mismatch (arşiv & dosya) | **Unit** | Var; root digest pinned karşılaştırması eklenmeli (`F-B3-03`). |
| 2 | **Manifest manipulation** (manifest değiştirilip iç hash'in yeniden hesaplanması) | **Unit** | **EKSİK** (`F-B3-09`) — Pinned root manifest hash'i olmadan yakalanamaz. |
| 3 | Bozuk runtime (eksik DLL, bozuk zip, ekstra dosya) | **Unit** | Var (`verify_staged_runtime`). |
| 4 | `PATH` injection | **Unit + Real Windows Security Test** | `extra_env` unit testi var; staged `PATH` sırası gerçek Windows testi eklenmeli. |
| 5 | `PYTHONPATH` / `PYTHONHOME` / `PYTEST_*` injection | **Unit + Integration** | `PYTEST_PLUGINS` / `PYTEST_ADDOPTS` reddi testi eklenmeli (`F-B3-08`). |
| 6 | `.pth` injection (imaj ve workspace) | **Unit + Real Windows Security Test** | Var (`._pth` + manifest yasağı + gerçek `python.exe -I` deneyi). |
| 7 | `sitecustomize.py` / `usercustomize.py` injection | **Unit + Real Windows Security Test** | Var (hem workspace hem imaj senaryosu). |
| 8 | **Workspace config injection** (`pyproject.toml` `addopts` / `pythonpath`, `pytest.ini`) | **Integration + Real Windows Security Test** | **EKSİK** (`F-B3-04`, `F-B3-09`). |
| 9 | DLL hijacking (`cwd`'de sahte `vcruntime140.dll` / `python313.dll` / `.pyd`) | **Real Windows Security Test** | Var; Windows DLL arama sırası gerçek `CreateProcessW` ile test edilmeli. |
| 10 | Module shadowing (`json.py`, `pytest.py` workspace'te) | **Integration + Real Windows Security Test** | Var; `sys.path` sonda ekleme gerçek `pytest` ile doğrulanmalı. |
| 11 | Reparse point (`mklink /J` runtime kökü / alt klasörü + explicit `cwd` junction) | **Unit (Mock) + Real Windows Security Test** | Tasarımda var; 17.1B-2B'deki `cwd` junction gerçek Windows testi de buraya dahil edilmeli. |
| 12 | Archive traversal (Zip-Slip `..`, drive, ADS `:`, symlink bit) | **Unit** | Var. |
| 13 | Concurrent staging (iki thread aynı imajı stage eder) | **Unit (`threading.Event`)** | Var (`_staging_lock`). |
| 14 | Runtime update sırasında aktif process (lease tutarken `prune` koruması) | **Unit + Integration** | Var; Windows'ta aynı process + kilit davranışı doğrulanmalı. |
| 15 | AppContainer **içinden** runtime yazma engeli + **dışından (konak)** değiştirme tespiti | **Real Windows Security Test** | **KISMEN EKSİK** — Tasarım başlığı "dışından değiştirme" yazsa da Test #11 içinden yazmayı ölçmüş; **konaktan (AppContainer dışından) kasıtlı dosya değiştirilince pre-launch manifest check'in çalıştırmayı durdurduğu** ayrı test olarak eklenmeli! |
| 16 | Job Object limitleri (`timeout`, RAM, `ActiveProcess=1`, breakaway) + Handle Inheritance (`run_in_appcontainer_job`) | **Real Windows Security Test** | `run_in_appcontainer_job` üzerinden unlisted file/socket handle sızmadığı gerçek Windows testiyle ayrıca kanıtlanmalı (17.1B-2B'de yalnız `run_in_job_object` üstünde test edildi). |

---

## 7. Bulgular

### `F-B3-01` — `pytest 9.2.0` Zorunlu Bağımlılığı `pygments` Eksik
- **Severity:** **HIGH**
- **Dosya ve satır:** [PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L94), [L118](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L118), [L160](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L160)
- **Mevcut davranış:** Tasarım yalnızca `pytest`, `pluggy`, `packaging`, `iniconfig` ve `colorama` tekerleklerini listeler. Konak ortamda `importlib.metadata.requires('pytest')` çıktısı `pytest 9.2.0`'ın **`pygments>=2.15`** gerektirdiğini göstermiştir.
- **Saldırı veya hata senaryosu:** Staged embeddable runtime ile `python.exe -m pytest` başlatıldığında `pygments` bulunamadığı için tüm çok-dosyalı doğrulamalar çöker.
- **Etki:** Çok-dosyalı sandbox çalışmaz (işlevsel kırılma; geliştiriciyi konak `.venv`'e geri dönmeye iter).
- **Önerilen çözüm:** Pinned wheel listesine `pygments` (resmî tam bağımlılık grafiği `pip download --only-binary=:all:` çıktısıyla doğrulanarak) eklenmelidir.
- **Gerekli test:** Real Windows Security Test — staged `python.exe -I -m pytest` ile çok-dosyalı test çalıştırma.

### `F-B3-02` — CPython 3.13 Embeddable Paket Dizin Yapısı Hatalı (`DLLs\` Varsayımı)
- **Severity:** **HIGH**
- **Dosya ve satır:** [PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L127), [L186](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L186), [L190](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L190)
- **Mevcut davranış:** Akış diyagramı ve Execution bölümü embeddable imajda ayrı bir `DLLs\` klasörü bulunduğunu varsayar.
- **Saldırı veya hata senaryosu:** Resmî CPython Windows Embeddable zip dosyasında `.pyd` uzantıları ve DLL'ler imaj kökünde (`.`) açılır; `python313._pth` içinde `DLLs` yerine `.` kullanılmazsa veya manifest `DLLs\` beklerse C uzantıları (`_ctypes`, `_ssl`, `_sqlite3` vb.) yüklenemez veya manifest kontrolü başarısız olur.
- **Etki:** İmport/DLL hataları ve yanlış manifest doğrulama kuralları.
- **Önerilen çözüm:** `python313._pth` yalnızca `python313.zip`, `.`, `Lib\site-packages` yollarını içermeli (`import site` kapalı); manifest şeması embeddable paketin gerçek düz yapısına göre tanımlanmalıdır.
- **Gerekli test:** Real Windows Security Test — staged embeddable Python'da stdlib + `_socket`/`_ctypes` yokluğu değil ama `json`, `unittest`, `math`, `pytest` sorunsuz yüklendiğinin doğrulanması.

### `F-B3-03` — `runtime_manifest.json` Güven Kökü Sabitlenmemiş (Self-Signed Circularity)
- **Severity:** **HIGH**
- **Dosya ve satır:** [PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L130), [L176](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L176), [L224](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L224), [L229](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L229)
- **Mevcut davranış:** Tasarım `runtime_manifest.json` dosyasını imaj dizinine yazmayı ve çalıştırmadan önce manifeste göre doğrulamayı önerir, ancak manifestin kendi SHA-256 özetinin nerede sabitlendiğini (pinned trusted root) bağlayıcı biçimde tanımlamaz (`"beklenen sabit root digest"` denmiş ancak `active_runtime.json`'ın `%LOCALAPPDATA%`'da tutulduğu yazılmıştır).
- **Saldırı veya hata senaryosu:** Eğer beklenen manifest digest'i `%LOCALAPPDATA%\LocalAI\runtime_images\active_runtime.json` içinden okunuyorsa, konak tarafında `active_runtime.json` + `runtime_manifest.json` + `python313.zip` birlikte değiştirilerek doğrulama sessizce atlatılır.
- **Etki:** Bütünlük doğrulama zinciri etkisiz kalır.
- **Önerilen çözüm:** Pinned CPython zip + pinned wheel'lerden türetilen beklenen `image_id` / `manifest_sha256` değeri **güvenilen kod deposu (`runtime_manifest_spec` sabitleri)** içinde pinlenmeli; `active_runtime.json` yalnız hangi **pinlenmiş** sürümün aktif olduğunu seçmeli, bilinmeyen/pinlenmemiş hiçbir manifest SHA-256'sı kabul edilmemelidir.
- **Gerekli test:** Unit + Integration Test — manifest + dosya hash'leri tutarlı olsa bile root digest pinned spec ile eşleşmiyorsa çalıştırmanın `RuntimeIntegrityError` ile reddedilmesi.

### `F-B3-04` — Workspace `pyproject.toml` / `pytest.ini` / `setup.cfg` Politikayı Atlatabilir
- **Severity:** **HIGH**
- **Dosya ve satır:** [code_validator.py](file:///M:/LocalAI/agent_system/code_validator.py#L378-L382), [PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L194)
- **Mevcut davranış:** `code_validator.py` çalışma alanındaki `pytest.ini`, `pyproject.toml` ve `setup.cfg` dosyalarını sandbox'a kopyalar. Tasarım bunu yalnız "değerlendirilir" şeklinde açık bırakmıştır.
- **Saldırı veya hata senaryosu:** Güvenilmeyen proje kökü `pyproject.toml` içinde `[tool.pytest.ini_options] addopts = "-p evil_local_plugin"` veya `pythonpath = ["."]` tanımlarsa, `pytest` açılışında `sys.path[0]` önüne workspace'i koyabilir veya plugin yükleyebilir (module shadowing / erken kod yürütme).
- **Etki:** `sys.path` son-sıra garantisi ve `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` etkisi zayıflar.
- **Önerilen çözüm:** Sandbox `pytest` çağrısında **`-c NUL`** (veya runner tarafından üretilen salt-okunur boş/kontrollü `sandbox_pytest.ini`) ve **`--rootdir=<sandbox_dir>`** kullanılmalı; workspace'teki `pytest.ini`/`pyproject.toml`/`setup.cfg` dosyalarının `pytest` seçeneklerini kontrol etmesine izin verilmemelidir.
- **Gerekli test:** Integration + Real Windows Security Test — workspace içinde zararlı `addopts`/`pythonpath` taşıyan `pyproject.toml` bulunsa bile sandbox `pytest` koşusunda yok sayıldığı doğrulanmalıdır.

### `F-B3-05` — Geçersiz Cross-Profile `AgentSystem.RuntimeReader` SID Fikri & `_FORBIDDEN_WELL_KNOWN_SIDS` Çelişkisi
- **Severity:** **MEDIUM**
- **Dosya ve satır:** [windows_appcontainer.py](file:///M:/LocalAI/agent_system/windows_appcontainer.py#L95), [L468-L471](file:///M:/LocalAI/agent_system/windows_appcontainer.py#L468-L471), [PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L202), [L306](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L306)
- **Mevcut davranış:** Tasarım Bölüm 5.2.D'de `AgentSystem.RuntimeReader` sabit profilinden söz edip Bölüm 10'da `S-1-15-2-1:(OI)(CI)(RX)` seçeneğini önermektedir. Öte yandan `windows_appcontainer.py:95,468-471` `S-1-15-2-1` SID'ini `_FORBIDDEN_WELL_KNOWN_SIDS` içinde engeller.
- **Saldırı veya hata senaryosu:** (a) Her görev ayrı `AgentSystem.AC.<id>` profili açarsa `AgentSystem.RuntimeReader` SID'i o token'da bulunmadığı için erişim reddedilir; (b) `S-1-15-2-1` doğrudan mevcut `grant_workspace_acl` yoluna açılırsa yanlışlıkla `RWX` çalışma klasörüne geniş kapsamlı grup izni verilme riski doğar.
- **Etki:** Uygulanamayan ACL tasarımı veya yanlışlıkla `S-1-15-2-1` yasağının gevşetilmesi.
- **Önerilen çözüm:** İki net ve geçerli seçenekten biri 3A öncesi seçilmelidir: **Önerilen:** Workspace ACL fonksiyonları (`grant_workspace_acl` + `validate_appcontainer_sid_string`) `S-1-15-2-1`'i yasaklamaya **devam eder**; yalnızca gizli içermeyen değişmez `runtime_dir` için ayrı bir `grant_runtime_readonly_acl` yardımcısı staging anında bir kez `S-1-15-2-1` (`RX` `0x001200A9` — kesinlikle yazma/silme/DAC/owner yok) uygular **VEYA** per-run profil SID'ine `RX` ekle-sil yapılır. (Böylece tekil profil izolasyonu workspace üzerinde %100 korunur.)
- **Gerekli test:** Real Windows Security Test — AppContainer içindeki Python'un staged runtime'ı okuyup çalıştırabildiği, ancak runtime'a yazamadığı **ve** `grant_workspace_acl`'in `S-1-15-2-1`'i hâlâ reddettiği test edilmelidir.

### `F-B3-06` — Windows `os.replace` Dizin Davranışı ve `msvcrt.locking` Lease Kısıtı
- **Severity:** **MEDIUM**
- **Dosya ve satır:** [PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L178), [L216](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L216), [L218](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L218)
- **Mevcut davranış:** Tasarım `os.replace(staging_dir, final_image_dir)` atomikliğini ve `msvcrt.locking` kilidini varsayar.
- **Saldırı veya hata senaryosu:** Windows'ta `os.replace(dirA, dirB)` yalnız `dirB` **yoksa** çalışır (`dirB` boş bile olsa mevcutsa `PermissionError` verir); `msvcrt.locking` ise paylaşılan okuyucu kilidini desteklemez — tüm paralel okuyucu doğrulamaları seri hale getirir veya hatalı deadlock riski yaratır.
- **Etki:** Eşzamanlı staging / doğrulama yarışlarında `PermissionError` veya kilit tıkanması.
- **Önerilen çözüm:** İmaj dizini adında zaten içerik hash'i (`py313-3.13.15-<digest12>`) olduğu için yeni imaj daima **henüz var olmayan** bir `final_image_dir` adına `os.rename`/`os.replace` ile taşınır (hedef zaten varsa doğrulama yapılıp `.staging_*` silinir). Süreçler arası okuyucu/yazıcı eşgüdümü için Windows `kernel32.LockFileEx` (`LOCKFILE_FAIL_IMMEDIATELY` / paylaşılan read lock) veya içerik-adresli değişmez imajlar + süreç içi `_ACTIVE_RUNTIME_LEASES` refcount + yalnız eski imajları hedefleyen zaman gecikmeli `prune` kullanılmalıdır.
- **Gerekli test:** Unit + Integration Concurrency Test — aynı imajı aynı anda stage etmeye çalışan iki çağrı ile mevcut dizin varken yapılan ikinci staging denemesinin çökmeden tek imajla sonuçlanması.

### `F-B3-07` — `_sandbox_runner.py` Değiştirilebilir Workspace İçine Yazılıyor
- **Severity:** **MEDIUM**
- **Dosya ve satır:** [code_validator.py](file:///M:/LocalAI/agent_system/code_validator.py#L224-L226)
- **Mevcut davranış:** `run_isolated_python_validation` içindeki `_sandbox_runner.py` dosyası her çağrıda geçici yazılabilir `tmp_path` içine yazılır.
- **Saldırı veya hata senaryosu:** Aday kod çalışma anında veya çoklu-süreç/dosya senaryosunda `_sandbox_runner.py` dosyasını kurcalayabilir veya aynı dizindeki adlarla çakışabilir.
- **Etki:** Doğrulama runner'ının bütünlük sınırının zayıflaması.
- **Önerilen çözüm:** Hem tek-dosya runner (`_sandbox_runner.py`) hem `pytest` güvenli bootstrap betiği **değişmez, SHA-256 manifestli salt-okunur (`RX`) runtime image içine** yerleştirilmeli ve mutlak yolla çağrılmalıdır.
- **Gerekli test:** Real Windows Security Test — aday Python kodunun `sys.argv[0]` (runner betiği) üzerine yazma girişiminin `PermissionError` (`WinError 5`) alması.

### `F-B3-08` — `build_appcontainer_env` Henüz `PYTEST_*` ve `PYTHON*` Engeli İçermiyor
- **Severity:** **LOW**
- **Dosya ve satır:** [windows_appcontainer.py](file:///M:/LocalAI/agent_system/windows_appcontainer.py#L96-L106), [L1143-L1237](file:///M:/LocalAI/agent_system/windows_appcontainer.py#L1143-L1237)
- **Mevcut davranış:** 9 temel sistem/profil değişkeni korunuyor; ancak `extra_env` üzerinden `PYTEST_PLUGINS`, `PYTEST_ADDOPTS`, `PYTHONPATH`, `PYTHONSTARTUP` vb. geçilmesi henüz `AppContainerAclError` ile engellenmiyor.
- **Saldırı veya hata senaryosu:** İç çağırıcı yanlışlıkla/hatayla `PYTEST_PLUGINS` veya `PYTEST_ADDOPTS` geçirirse `-I` bayrağı bunları yoksaymaz (çünkü `pytest` tarafından okunur).
- **Etki:** İstenmeyen `pytest` modül/seçenek yüklenmesi.
- **Önerilen çözüm:** `build_appcontainer_env` veya B-3 validator env kurucusu `PYTHON*` (allowlist yalnız `PYTHONUTF8`, `PYTHONDONTWRITEBYTECODE`) ile `PYTEST_PLUGINS` / `PYTEST_ADDOPTS` anahtarlarını `extra_env` içinde reddetmeli, `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` değerini kilitlemelidir.
- **Gerekli test:** Unit Test — `extra_env={"PYTEST_PLUGINS": "x"}` ve `extra_env={"PYTHONPATH": "..."}` çağrılarının reddedilmesi.

### `F-B3-09` — Tasarım Test Stratejisinde Manifest-Manipülasyonu & Workspace Config Testleri Eksik
- **Severity:** **LOW**
- **Dosya ve satır:** [PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L254-L279)
- **Mevcut davranış:** Bölüm 8'de 16 madde yer alsa da manifest dosyasının kendi hash'inin manipülasyonu, workspace `pyproject.toml`/`pytest.ini` enjeksiyonu, konak-tarafı değişim vs AppContainer-içi yazma ayrımı ve `run_in_appcontainer_job` altında doğrudan unlisted handle sızıntısı ayrı maddeler olarak açıkça yazılmamıştır.
- **Saldırı veya hata senaryosu:** Uygulama ekibi mock testlerle yetinip kritik gerçek Windows veya manifest kökü testlerini atlayabilir.
- **Etki:** Eksik doğrulama kapsamı.
- **Önerilen çözüm:** Bölüm 6 tablosundaki eksik testleri test planına açıkça eklemek (uygulama fazı 3A/3B/3C'de zorunlu kılmak).
- **Gerekli test:** Bölüm 6'daki #2, #8, #15 ve #16 maddeleri.

---

## 8. Nihai Karar ve 3A Öncesi Minimum Kararlar

**Karar:** **`CONDITIONAL GO`** — Mimari temel olarak sağlam ve uygulanabilirdir; ancak **3A kodlamasına başlamadan önce aşağıdaki 6 minimum karar ve tasarım revizyonu netleştirilmelidir:**

1. **Artifact Kaynağı ve Güven Zinciri (`F-B3-03`):**
   - Resmî `python-3.13.15-embed-amd64.zip` + çevrimdışı wheel paketi yerel sabit bir artifact dizininde (ör. `runtime_bundle/` veya yapılandırılmış offline cache) tutulacak mı?
   - Zip, tüm zorunlu wheel'ler ve üretilecek nihai `runtime_manifest.json` root SHA-256 özeti güvenilen kod/spec sabitleri içinde pinlenmelidir (`F-B3-03`).

2. **Runtime ACL ve Ownership Modeli (`F-B3-05`):**
   - Değişmez salt-okunur runtime imajına staging anında tek seferlik `S-1-15-2-1:(OI)(CI)(RX)` (`0x001200A9`) verilip (çalışma workspace'lerinde `_FORBIDDEN_WELL_KNOWN_SIDS` tamamen korunarak) sıfır per-run ACL maliyeti mi benimsenecek, yoksa per-run profil SID'ine `RX` ekle-sil mi yapılacak? *(Tavsiye: Workspace'te `_FORBIDDEN_WELL_KNOWN_SIDS` korunurken salt-okunur gizli-içermeyen `runtime_dir` için ayrı `grant_runtime_readonly_acl` ile staging anında tekil `RX`.)*

3. **Manifest Bütünlüğü ve TOCTOU (`F-B3-02`, `F-B3-03`, `F-B3-06`):**
   - `DLLs\` varsayımı düz embeddable dizin yapısına düzeltilmeli.
   - `verify_staged_runtime` diskteki manifesti değil, kodda pinlenmiş manifest özetini doğrulamalı; Windows `os.replace` yalnız mevcut olmayan hedef dizin adında kullanılmalı.

4. **Python Import, Runner ve DLL Güvenliği (`F-B3-02`, `F-B3-07`, `F-B3-08`):**
   - `_sandbox_runner.py` ve `pytest` bootstrap betiği yazılabilir workspace'ten çıkarılıp salt-okunur (`RX`) runtime imajı içine alınmalı.
   - `python313._pth` yalnızca `python313.zip`, `.`, `Lib\site-packages` içermeli (`#import site` kapalı); başlatmada `-I` zorunlu olmalı; `build_appcontainer_env` `PYTEST_PLUGINS`/`PYTEST_ADDOPTS`/`PYTHON*` engellemelidir.

5. **`pytest` Bağımlılıkları ve Plugin Politikası (`F-B3-01`, `F-B3-04`):**
   - Wheel listesine **`pygments>=2.15`** mutlaka dahil edilmeli.
   - `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` yanında workspace `pyproject.toml`/`pytest.ini`/`setup.cfg` enjeksiyonunu kapatmak için `-c NUL` (veya imaj içi sabit boş `pytest_empty.ini`) + `--rootdir=<sandbox_dir>` kullanılmalıdır.

6. **Runtime Lifecycle ve Lease Modeli (`F-B3-06`):**
   - Eşzamanlı staging kilitli olmalı, silme/temizleme rutini aktif `_ACTIVE_RUNTIME_LEASES` refcount'u `> 0` olan (veya yeni eklenmiş) hiçbir imajı silmemeli; `msvcrt.locking` yerine süreç içi refcount + içerik-adresli imaj + `LockFileEx` uyumlu kilit stratejisi kullanılmalıdır.

# PHASE 17.1B-3 — Python Runtime Staging: Mimari Tasarım ve Tehdit Modeli (Rev 3 — 3A Öncesi Nihai Tasarım)

**Proje:** `M:\LocalAI\agent_system`  
**Branch:** `phase17.1-job-object`  
**Temel Checkpoint Commit:** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194` (`7a0f10b feat(sandbox): complete Phase 17.1 Windows Job Object and AppContainer process isolation`)  
**Denetim Referansları:** `PHASE17_1B_3_INDEPENDENT_SECURITY_AUDIT.md` (`F-B3-01` .. `F-B3-09`) ve `PHASE17_1B_3_SECOND_INDEPENDENT_AUDIT.md` (`N-B3-01` .. `N-B3-05`)  
**Tarih:** `2026-12-01`  
**Kapsam:** Yalnızca mimari tasarım ve tehdit modeli revizyonu *(kod, test, config, bağımlılık veya sistem güvenlik ayarlarında hiçbir değişiklik yapılmamıştır)*.

> **Metodoloji Notu:** Bu belgede **Doğrulanmış Mevcut Kod/Ortam Gerçeği** (`Mevcut Durum`) ile **Yeni Tasarım Kararı** (`Hedef B-3 Tasarımı`) birbirinden açıkça ayrılmıştır. Tasarım belgesinde bir bulgunun çözümlenmiş olması, gerçek kodda güvenli biçimde uygulandığını tek başına kanıtlamaz; nihai kanıt yalnızca 3A/3B/3C gerçek Windows testleriyle üretilecektir.

---

## 1. Executive Summary

Phase 17.1 (`7a0f10b`) ile Agent System'de Windows Job Object (`CREATE_SUSPENDED -> AssignProcessToJobObject -> ResumeThread`), `STARTUPINFOEXW` + `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` ve sıfır-capability Windows AppContainer yürütme çekirdeği (`run_in_appcontainer_job`) tamamlanmış ve Windows 11 Home üzerinde standart (yönetici olmayan) kullanıcı oturumu altında canlı doğrulanmıştır.

İki aşamalı bağımsız güvenlik denetimi sonucunda tüm `F-B3-01 .. F-B3-09` ve `N-B3-01 .. N-B3-05` bulguları aşağıdaki nihai tasarım kararlarıyla kapatılmıştır (çevrimdışı yerel artifact dizini, tam sürüm ve SHA-256 pinleme ve artifact yoksa fail-closed politikası korunmuştur):
1. **`F-B3-01`:** `pytest 9.2.0` için konak ortamda doğrulanan zorunlu **`pygments==2.21.0`** (`pygments>=2.15`) ve tam 6-wheel geçişli bağımlılık zinciri (`pytest`, `colorama`, `iniconfig`, `packaging`, `pluggy`, `pygments`) imaj spesifikasyonuna sabitlenmiştir.
2. **`F-B3-02`:** CPython 3.13 Windows Embeddable paketinin gerçek **düz kök yapısı (`.`)** esas alınmış; var olmayan `DLLs\` alt dizini varsayımı kaldırılmıştır.
3. **`F-B3-03`:** `runtime_manifest.json` root SHA-256 özeti **güvenilen kaynak kod içindeki sabit spesifikasyon (`runtime_manifest_spec`) ile pinlenerek** kendi kendini imzalama (circularity) riski kapatılmıştır.
4. **`F-B3-04` / `N-B3-04` / `N-B3-05`:** Workspace `pyproject.toml`, `pytest.ini`, `setup.cfg` ve `tox.ini` dosyaları sandbox'a kopyalanmaz; `pytest` çağrısı `-c <runtime_dir>\bootstrap\sandbox_pytest.ini`, `--rootdir=<sandbox_dir>`, `-o addopts=`, `-p no:cacheprovider` (`cache_dir` verilmeden), **`--import-mode=importlib`** ve açık `<sandbox_dir>` hedefiyle kilitlenir.
5. **`F-B3-05` / `N-B3-03`:** `_FORBIDDEN_WELL_KNOWN_SIDS` (`S-1-15-2-1`, `S-1-15-2-2`) korunarak aktif per-run AppContainer profil SID'ine dar `APPCONTAINER_RUNTIME_RX_MASK` (`0x001200A9`) ACL modeli uygulanır; çökme sonrası birikebilecek yetim `S-1-15-2-*` ACE kayıtları için aktif profil ve runtime lease'lerini dikkate alan fail-closed `prune_orphaned_runtime_aces` bakım mekanizması eklenmiştir.
6. **`F-B3-06`:** Windows `os.replace` dizin kısıtı nedeniyle içerik-adresli imajlar yalnızca mevcut olmayan hedefe yayınlanır; `msvcrt.locking` yerine süreç içi `_ACTIVE_RUNTIME_LEASES` refcount + Windows `kernel32.LockFileEx` (paylaşılan okuyucu / özel yazıcı) ve crash-recovery prosedürü benimsenmiştir.
7. **`F-B3-07` / `N-B3-01`:** `_sandbox_runner.py` ve `_pytest_bootstrap.py` yazılabilir workspace'ten çıkarılıp SHA-256 doğrulamalı, salt-okunur (`RX`) `<runtime_dir>\bootstrap\` dizinine taşınmıştır; `-I` bayrağının env'yi yok sayması nedeniyle tüm Python giriş noktaları **`python.exe -I -B -X utf8`** ile başlatılır.
8. **`F-B3-08` / `N-B3-02`:** `build_appcontainer_env` / validator env sertleştirmesi `PYTHON*` ve `PYTEST_*` değişkenlerini Windows case-insensitive biçimde `extra_env` üzerinden engellerken, `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` değerini güvenilir varsayılan olarak yerleşik sabitler (akış diyagramı ile tam uyumlu).
9. **`F-B3-09`:** İkinci denetim test maddeleri dahil tüm senaryolar Unit / Integration / Real Windows Security Test kategorilerine ayrılmıştır.

---

## 2. Mevcut Mimari Analizi

Aşağıdaki bulgular doğrudan kaynak dosyaların ve konak ortamın incelenmesiyle doğrulanmıştır (`Mevcut Durum`):

### 2.1 İncelenen 8 Kritik Alan

1. **Python Executable Seçimi (`Mevcut Durum`):**
   - `code_validator.py:241` (`run_isolated_python_validation`) ve `code_validator.py:482` (`run_workspace_pytest_sandbox`) doğrudan `[sys.executable, ...]` kullanır.
   - Konak ortamda `sys.executable` = `M:\LocalAI\.venv\Scripts\python.exe`, `sys._base_executable` = `C:\Users\ekncj\AppData\Local\Programs\Python\Python313\python.exe` (`Python 3.13.15 amd64`).
   - `tests/test_phase17_1_appcontainer_process.py:621-629` (`test_win_real_appcontainer_launch_non_admin_and_python_boundary`), `%USERPROFILE%` altındaki `base_py`'nin AppContainer içinde başlatılamadığını (`0xC0000135`) fiilen kanıtlamıştır.

2. **Çalışma Dizini (`cwd`) Yönetimi (`Mevcut Durum`):**
   - `code_validator.py:221,242` `tmp_dir`, `code_validator.py:423,491` `sandbox_dir` oluşturur.
   - `windows_job.py:905-957, 1023` (`_validate_appcontainer_cwd`) açık `cwd` verildiğinde mutlak yol, ADS `:`, `..`, `eff_ws` içi sınırlama ve reparse-point kontrolü uygular (`cwd=None` -> `eff_ws`).

3. **Environment Değişkenleri (`Mevcut Durum`):**
   - `code_validator.py:228-235, 466-475` kendi `safe_env` sözlüğünü kurar ve konak `os.environ` içinden `"SYSTEMROOT"`, `"WINDIR"`, `"PATH"` değerlerini kopyalar; `run_workspace_pytest_sandbox` `"PYTHONPATH"` ekler.
   - `windows_appcontainer.py:96-106, 1143-1237` (`build_appcontainer_env`), 9 kritik anahtarı (`SYSTEMROOT`, `WINDIR`, `SYSTEMDRIVE`, `PATH`, `TEMP`, `TMP`, `LOCALAPPDATA`, `APPDATA`, `USERPROFILE`) Windows case-insensitive biçimde korur ve `extra_path_entries` sunar. Ancak henüz `PYTHON*` ve `PYTEST_PLUGINS`/`PYTEST_ADDOPTS` yasak listesinde değildir (`F-B3-08`).

4. **PATH ve DLL Arama Yolları (`Mevcut Durum`):**
   - `code_validator.py` yolunda `run_in_job_object` konak `PATH`'ini çocuğa taşır; `build_appcontainer_env` yalnız `[%SYSTEMROOT%\System32, %SYSTEMROOT%, %SYSTEMROOT%\System32\WindowsPowerShell\v1.0]` ve kontrollü `extra_path_entries` ekler (`workspace` yasaktır).

5. **AppContainer Sürecine Verilen Dosya Erişimleri (`Mevcut Durum`):**
   - `windows_appcontainer.py:85, 782-861`: Yalnız geçici `%TEMP%` alt klasörüne `APPCONTAINER_WORKSPACE_RWX_MASK` (`0x001301FF`; `WRITE_DAC` ve `WRITE_OWNER` hariç) verilir.
   - `windows_appcontainer.py:95, 468-471`: `_FORBIDDEN_WELL_KNOWN_SIDS = frozenset({"S-1-15-2-1", "S-1-15-2-2"})` tüm SID doğrulamalarında yasaklanmıştır.
   - `System32` sistem yolları Windows'un yerleşik `ALL APPLICATION PACKAGES` (`S-1-15-2-1`) `RX` izniyle okunur; AppContainer token'ı `CapabilityCount=0` ve Low IL (`S-1-16-4096`) ile çalışır.

6. **Workspace Dışındaki Runtime Dosyaları ve Runner Bootstrap (`Mevcut Durum vs Eksik Parça`):**
   - `windows_appcontainer.py` henüz salt-okunur `RX` (`0x001200A9`) runtime ACL ve bütünlük doğrulaması içermez.
   - `code_validator.py:224-226` `_sandbox_runner.py`'yi yazılabilir `tmp_path` içine yazmaktadır (`F-B3-07`).
   - `code_validator.py:378-382` çalışma alanından `pytest.ini`, `pyproject.toml`, `setup.cfg` kopyalar (`F-B3-04`).

7. **Konak `pytest` Bağımlılık Zinciri (`Mevcut Durum — Canlı Doğrulandı`):**
   - Konak `M:\LocalAI\.venv` üzerinde çalıştırılan `importlib.metadata` sorgusunun gerçek çıktısı:
     - `pytest==9.2.0` → zorunlu (`extra ==` dışı, `python_version >= 3.11`): `colorama==0.4.6`, `iniconfig==2.3.1`, `packaging==26.4`, `pluggy==1.7.0`, **`pygments==2.21.0`** (`F-B3-01`).
     - Bu 5 bağımlılığın tamamının kendi zorunlu alt bağımlılığı boştur (`[]`); yani Python 3.13.15 Windows için toplam kapalı wheel kümesi **tam 6 pakettir**.

8. **Job Object ve AppContainer Entegrasyon Noktaları (`Mevcut Durum`):**
   - `engineering_runner.py:260-302` `code_validator`'ı çağırır (`job_limits` aktarımı var); `windows_job.py:960-1104` (`run_in_appcontainer_job`) Job Object + AppContainer + `HANDLE_LIST` katmanlarını birleştirir.

---

## 3. Güvenlik Varsayımları

### Doğrulanmış Konak Ortam Gerçekleri
- Hedef platform: Windows 11 Home x64, standart kullanıcı (`IsUserAnAdmin() == False`), Python `3.13.15` (AMD64).
- Standart kullanıcı ve AppContainer token'ları Windows'ta varsayılan olarak `SeChangeNotifyPrivilege` ("Bypass traverse checking") taşır; dolayısıyla hedef alt klasöre verilen `RX` izni için üst kullanıcı dizinlerine (`%LOCALAPPDATA%` köküne) listeleme/okuma izni açılması gerekmez (yine de gerçek Windows testiyle kanıtlanacaktır).

### Tasarım Varsayımları (`Hedef B-3 Tasarımı`)
1. **Güven Sınırı:** `agent_system` orchestrator (`runtime_staging.py`, `windows_job.py`, `windows_appcontainer.py`, `code_validator.py`) güvenilen taraftır; aday kodlar, workspace `.py` dosyaları, `conftest.py` ve workspace `pyproject.toml`/`pytest.ini`/`setup.cfg`/`tox.ini` dosyaları güvenilmeyen girdi sayılır.
2. **Aynı Kullanıcı Altında Sınır:** Tek kullanıcılı non-admin Windows 11 Home'da `%LOCALAPPDATA%` dizininin sahibi konak kullanıcıdır. Bu nedenle bu mimari:
   - AppContainer içindeki güvenilmeyen kodun runtime'a yazmasını/değiştirmesini **OS NTFS `RX` ACL ile kesin engeller**,
   - Konak kullanıcı oturumu tarafındaki kazara bozulma veya ara değişimleri ise **kod içi pinlenmiş root hash doğrulamasıyla** çalıştırma öncesi tespit eder (fail-closed).
3. **Fail-Closed Kuralı:** Staging, manifest doğrulama, ACL uygulama, lease alma veya AppContainer başlatma adımlarının herhangi birinde hata oluşursa **asla** konak `.venv`'e veya `run_in_job_object` / `subprocess.run` fallback'ine düşülmez.

---

## 4. Alternatiflerin Karşılaştırması

| Kriter | Seçenek 1: CPython Embeddable Package (Tek Başına) | Seçenek 2: Tam CPython Kurulumu / Konak `.venv` | Seçenek 3: Sabitlenmiş & Hash-Doğrulanmış Immutable Runtime Image (CPython 3.13 Embeddable + Pinned 6-Wheel `pytest` Katmanı) **[SEÇİLEN]** |
|---|---|---|---|
| **Güvenlik** | Yüksek (`._pth`), ama `pytest` yok. | Düşük (`%USERPROFILE%` ACL + konak `.venv` plugin/paket sızıntısı). | **Çok Yüksek:** Minimal düz `._pth` çekirdek + 6 pinned pure-Python wheel + güvenilir `bootstrap\` + pinned manifest digest. |
| **AppContainer Uyumluluğu** | Çok Yüksek. | Düşük (`venvlauncher` + iki ayrı dizinde ACL). | **Çok Yüksek:** Tek adanmış `%LOCALAPPDATA%\LocalAI\runtime_images` dizini, konak Python/`venv`'e hiç dokunulmaz. |
| **Bağımlılık Yönetimi** | Yetersiz (`pytest` çalıştıramaz). | Kontrolsüz (`anyio`, `langsmith` vb. konak eklentileri sızar). | **Deterministik:** Sadece `pytest==9.2.0` + zorunlu 5 bağımlılığı (`colorama`, `iniconfig`, `packaging`, `pluggy`, `pygments`). |
| **DLL Davranışı** | Düz (flat) kök: tüm `.pyd` ve DLL'ler `python.exe` yanında. | Karmaşık (base Python + `.venv` yönlendirmesi). | **Tek Dizin / Öngörülebilir:** Tüm çekirdek DLL ve `.pyd` uzantıları imaj kökünde, çalışma dizini `PATH` dışında. |
| **Güncelleme Kolaylığı** | Yüksek. | Kırılgan. | **Yüksek:** İçerik-adresli yeni dizine kurulum + atomik pointer güncelleme + anında rollback. |
| **Dağıtım Boyutu** | ~12-15 MB. | ~150-500+ MB. | **~30-45 MB:** Embeddable CPython 3.13 + yalnız 6 `pytest` tekerleği. |
| **Bakım & Operasyon** | Eksik. | Yüksek bakım yükü. | **Orta (Yönetilebilir):** Tek seferlik offline bundle doğrulama + küçük `runtime_staging.py` modülü. |

**Seçim Kararı:** Seçenek 3 korunmuştur. Seçenek 1 çok-dosyalı `pytest` akışını desteklemez; Seçenek 2 ise `%USERPROFILE%` ACL ve kontrolsüz eklenti riski taşır.

---

## 5. Önerilen Mimari

### 5.1 Metin Tabanlı Akış Diyagramı

```text
[Güvenilen Host: code_validator.py -> runtime_staging.py]
   |
   | (1) Kod İçi Sabit Spec (Pinned Zip SHA-256 + 6 Wheel SHA-256 + Pinned Manifest Root SHA-256)
   v
+-----------------------------------------------------------------------+
| Çevrimdışı Edinim Paketi (Offline Bundle — Ağ Erişimi Yok)            |
|  - python-3.13.15-embed-amd64.zip   (pinned SHA-256)                  |
|  - pinned 6 wheels: pytest==9.2.0, pygments==2.21.0, pluggy==1.7.0,   |
|    packaging==26.4, iniconfig==2.3.1, colorama==0.4.6                 |
+-----------------------------------------------------------------------+
   |
   | (2) _STAGING_LOCK + LockFileEx(EX) + Zip-Slip-Free Açma + Reparse Check
   | (3) Düz Embeddable Yerleşim + bootstrap/ + python313._pth + manifest
   | (4) Mevcut Değilse Atomik Yayın: os.replace(.staging_*, final_dir)
   v
+-----------------------------------------------------------------------+
| Değişmez Runtime İmajı (%LOCALAPPDATA%\LocalAI\runtime_images\)       |
|  py313-3.13.15-<manifest_hash12>\                                     |
|   ├── python.exe, python313.dll, python3.dll, vcruntime140*.dll       |
|   ├── *.pyd, libffi-8.dll, libcrypto-3.dll, sqlite3.dll ... (Düz Kök) |
|   ├── python313.zip (stdlib)                                          |
|   ├── python313._pth ("python313.zip\n.\nLib\site-packages\n#import site")
|   ├── Lib\site-packages\ (yalnız pinned 6 wheel içeriği; .pth/custom YOK)
|   ├── bootstrap\ (_sandbox_runner.py, _pytest_bootstrap.py, sandbox_pytest.ini)
|   └── runtime_manifest.json (tüm göreli dosya yolları + boyut + SHA-256)
+-----------------------------------------------------------------------+
   |
   | (5) Ön-Koşu Bütünlük Doğrulama (Pinned Root SHA-256 == manifest SHA-256
   |     + Tüm Dosyalar/Boyutlar + Ekstra Dosya Yokluğu + Reparse Check)
   | (6) Aktif Runtime Lease (_ACTIVE_RUNTIME_LEASES + LockFileEx(SH))
   | (7) AppContainer Profil SID'ine Dar ACL:
   |     - runtime_dir -> grant_runtime_readonly_acl (RX 0x001200A9; RW yok)
   |     - workspace   -> grant_workspace_acl        (RWX 0x001301FF)
   v
+-------------------------------------------------------------------------+
| windows_job.run_in_appcontainer_job(...)                                |
|  - Env: build_appcontainer_env(ws, extra_path_entries=[runtime_dir])    |
|         (PYTEST_DISABLE_PLUGIN_AUTOLOAD="1" yerleşik; extra_env yasak)  |
|  - Tek Dosya: <runtime_dir>\python.exe -I -B -X utf8                    |
|               <runtime_dir>\bootstrap\_sandbox_runner.py <ws>\cand.py   |
|  - Pytest:    <runtime_dir>\python.exe -I -B -X utf8                    |
|               <runtime_dir>\bootstrap\_pytest_bootstrap.py <ws> <src>   |
|     └─► -c <runtime_dir>\bootstrap\sandbox_pytest.ini --rootdir=<ws>    |
|         -o addopts= -p no:cacheprovider --import-mode=importlib -q      |
|         --tb=short <ws>                                                 |
|  - CapabilityCount=0 | Low IL (S-1-16-4096) | HANDLE_LIST | Job Object  |
+-------------------------------------------------------------------------+
   |
   v (8) finally: Reader Join -> Job Close -> ACL Revoke (ws & runtime) -> Profile Delete -> Lease Release
```

---

### 5.2 Bileşen Bazlı Tasarım Kararları ve Bulgu Kapatmaları

#### A. Runtime Acquisition — `F-B3-01` (Bağımlılık Kapatma)
- **Çözüm:** `pytest==9.2.0` için konak `.venv`'de doğrulanan **tam 6-paketli zorunlu bağımlılık kapanışı (transitive dependency closure)** kod içi spesifikasyonda sabitlenir:
  1. `pytest==9.2.0`
  2. `pygments==2.21.0` *(pytest>=9 için zorunlu `pygments>=2.15`)*
  3. `pluggy==1.7.0`
  4. `packaging==26.4`
  5. `iniconfig==2.3.1`
  6. `colorama==0.4.6` *(Windows platformunda `sys_platform == "win32"` için zorunlu)*
  *(Not: `exceptiongroup` ve `tomli` yalnızca `python_version < "3.11"` koşuluna bağlıdır; Python 3.13'te yüklenmez; `extra == "dev"` paketleri kesinlikle dışarıda bırakılır.)*
- **Uygulama Kararı:** `runtime_spec.py` (veya `runtime_staging.py` sabitleri) her paketin adını, tam sürümünü, beklenen dosya adını ve SHA-256 özetini sabitler. Eksik wheel, yanlış sürüm veya SHA-256 uyumsuzluğu durumunda staging fail-closed `RuntimeIntegrityError` fırlatır; konak `.venv`'den kopyalama veya çalışma zamanında internete çıkma yasaktır.
- **Güvenlik Gerekçesi:** Tedarik zinciri sabitlemesi sağlar; gereksiz eklenti (`langsmith`, `anyio` vb.) sızıntısını önler ve eksik bağımlılık nedeniyle oluşabilecek gizli fallback baskısını ortadan kaldırır.
- **Doğrulama Testi:** Unit (6 paketten herhangi biri eksik/farklı hash ise staging fail-closed) + Real Windows (`python.exe -I -m pytest` başarılı yürütme ve `pygments`/`pytest` sürümlerinin doğrulanması).

#### B. Embeddable CPython 3.13 Gerçek Dizin Yapısı — `F-B3-02`
- **Çözüm:** CPython 3.13 Windows Embeddable (amd64) paketinde **ayrı `DLLs\` klasörü yoktur**; `.pyd` uzantı modülleri (`_ctypes.pyd`, `_sqlite3.pyd`, `select.pyd`, `unicodedata.pyd` vb.) ve eşlik eden DLL'ler (`python313.dll`, `python3.dll`, `vcruntime140.dll`, `vcruntime140_1.dll`, `libffi-8.dll`, `sqlite3.dll`, `libcrypto-3.dll`, `libssl-3.dll`) **imaj kök dizininde (`.`)** yer alır. Standart kütüphane `python313.zip` içindedir.
- **Uygulama Kararı:**
  - İmaj kökü: `<runtime_dir>\` (`python.exe`, `python313.dll`, `*.dll`, `*.pyd`, `python313.zip`, `python313._pth`)
  - Paket katmanı: `<runtime_dir>\Lib\site-packages\` (yalnız pinned 6 pure-Python wheel içeriği)
  - Güvenilir runner katmanı: `<runtime_dir>\bootstrap\` (`_sandbox_runner.py`, `_pytest_bootstrap.py`, `sandbox_pytest.ini`)
  - Manifest: `<runtime_dir>\runtime_manifest.json`
  - `python313._pth` tam içeriği:
    ```text
    python313.zip
    .
    Lib\site-packages
    #import site
    ```
- **Güvenlik Gerekçesi:** Gerçek Windows embeddable yükleyici davranışıyla tam uyumluluk sağlar; `#import site` kapalı olduğu için `.pth` ve `sitecustomize.py` mekanizmaları yorumlayıcı düzeyinde kapalı kalırken, yalnız güvenilir `Lib\site-packages` okunur.
- **Doğrulama Testi:** Real Windows Security Test — staged düz embeddable yapısında `DLLs\` klasörü olmadan `json`, `unittest`, `_ctypes` (imajdan, sandbox AST yasaklasa da bootstrap dışı testte), `pygments` ve `pytest`'in yüklendiği doğrulanır.

#### C. Manifest Güven Kökü (Trust Root) & TOCTOU — `F-B3-03`
- **Çözüm (Seçenek Karşılaştırması & Karar):**
  - *Seçenek A — İmzalı manifest (Ed25519 / Sigstore public key gömülü):* Bağımsız key yönetimi ve ek kripto bağımlılığı (`cryptography`) gerektirir; standart kütüphanede yerli asimetrik imza doğrulama yoktur.
  - *Seçenek B — Güvenilen kod içinde sabitlenmiş (pinned) kanonik `manifest_sha256` **[SEÇİLEN]**:* Runtime spesifikasyonu kodla birlikte zaten sürüm kontrolünde sabitlendiği için kanonikleştirilmiş `runtime_manifest.json` içeriğinin SHA-256 özeti (`PINNED_RUNTIME_MANIFEST_SHA256`) doğrudan Python kaynak kodunda (trusted orchestrator) sabitlenir. Sıfır ek kripto bağımlılığı ve sıfır kendi-kendini-imzalama açığı sunar.
- **Uygulama Kararı — 3 Adımlı Ön-Koşu Doğrulama (`verify_staged_runtime`):**
  1. `runtime_manifest.json` okunmadan önce dosya boyutu/varlığı kontrol edilir; ham JSON'un kanonik SHA-256'sı (veya dosyanın birebir byte SHA-256'sı) kod içindeki `PINNED_RUNTIME_MANIFEST_SHA256` ile `hmac.compare_digest` üzerinden karşılaştırılır. Uyuşmuyorsa **fail-closed `RuntimeIntegrityError`**.
  2. İmaj dizini taranarak manifestteki **her** dosyanın diskteki varlığı, boyutu ve SHA-256'sı doğrulanır; ayrıca diskte manifest dışı **tek bir fazla dosya** (`.pth`, `.dll`, `sitecustomize.py` vb.) bulunması `strict=True` kuralıyla reddedilir.
  3. Kök ve tüm alt düğümler reparse point / junction denetiminden geçirilir.
- **TOCTOU Sınırı:** Windows 11 Home'da aynı standart kullanıcı hesabı dışarıdan bir işlemle ön-koşu doğrulama ile `CreateProcessW` arasındaki milisaniyelik pencerede diske yazabilir; bu non-admin tek kullanıcılı OS sahipliğinin doğal sınırıdır ve süreç içi kilitler + kısa doğrulama-başlatma penceresiyle en aza indirilir (admin-tier'de `ProgramData` + `Users:RX` ile tamamen kapanır). AppContainer içindeki sürecin ise `RX` ACL nedeniyle runtime'ı değiştirmesi tamamen imkânsızdır.
- **Güvenlik Gerekçesi:** Saldırganın hem `python313.zip` hem `runtime_manifest.json` hem `active_runtime.json` dosyalarını birlikte değiştirdiği saldırıyı kod içi pinned `manifest_sha256` sayesinde %100 durdurur.
- **Doğrulama Testi:** Unit + Integration — manifest yeniden hesaplanıp sahte SHA-256 ile değiştirildiğinde `verify_staged_runtime` işleminin `RuntimeIntegrityError` fırlattığı ve süreci başlatmadığı test edilir.

#### D. Workspace Pytest Config Injection ve Import Modu — `F-B3-04`, `N-B3-04`, `N-B3-05`
- **Çözüm:** Güvenilmeyen proje çalışma alanındaki `pyproject.toml`, `pytest.ini`, `setup.cfg` ve `tox.ini` dosyalarının `pytest` davranışını (`addopts`, `pythonpath`, `-p plugin`, `filter`, `import-mode`) etkilemesi ve koleksiyon sırasında `sys.path[0]` gölgelemesi tamamen kapatılır.
- **Uygulama Kararı:**
  1. `code_validator.py:378-382` içindeki `.ini`/`.toml`/`.cfg` kopyalama listesi kaldırılır (`pyproject.toml`, `pytest.ini`, `setup.cfg`, `tox.ini` sandbox kopyasına **hiç alınmaz** — sandbox kopyası yalnız `.py` dosyalarını içerir).
  2. İkinci savunma hattı olarak `_pytest_bootstrap.py`, `pytest`'i mutlaka şu kilitli ve uyarı-üretmeyen argümanlarla başlatır (`N-B3-04`, `N-B3-05`):
     - `-c <runtime_dir>\bootstrap\sandbox_pytest.ini` (salt-okunur boş `[pytest]` bölümü; **otomatik config keşfini kapatır**),
     - `--rootdir=<sandbox_dir>`,
     - `-o`, `addopts=` (CLI üzerinden boşaltılmış),
     - `-p`, `no:cacheprovider` (**önemli:** `cacheprovider` devre dışı bırakıldığı için `-o cache_dir=...` seçeneği **ASLA** verilmez; aksi halde `pytest 9.2.0`'da canlı doğrulanan `PytestConfigWarning: Unknown config option: cache_dir` üretir),
     - `--import-mode=importlib` (varsayılan `--import-mode=prepend`'in test koleksiyonunda workspace'i `sys.path[0]` başına koymasını engeller; modülleri koleksiyon adına göre `importlib` ile izole yükler),
     - `-q`, `--tb=short`, `str(ws)` (**konumsal workspace hedefi açıkça verilir**),
     - Ortamda yerleşik `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"`.
  3. **`--import-mode=importlib` Sınır Notu (`N-B3-05`) ve `conftest.py`:** `--import-mode=importlib` test koleksiyonunun trusted runtime modüllerini gölgelemesini azaltmaya yardımcı olur **ancak tek başına tam bir güvenlik sınırı değildir** (ör. test kodu açıkça `sys.path` değiştirirse veya yan-etkili kod çalıştırırsa durduramaz). Asıl güvenlik sınırı `-I -B -X utf8`, `python313._pth`, runner'da güvenilen modüllerin ön-yüklenip workspace'in `sys.path` sonuna eklenmesi, AST filtresi, `RX` runtime ACL, sıfır-capability AppContainer ve Job Object katmanlarının bileşimidir. `conftest.py` de AST kontrolünden geçip bu izole sınır içinde çalışır; `addopts`/`pythonpath` veya plugin enjekte edemez.
- **Güvenlik Gerekçesi:** Aday projenin `pyproject.toml` içinde `pythonpath = ["."]` veya `addopts = "-p ..."` tanımlayarak `sys.path` sırasını bozmasını, plugin yüklemesini, `cacheprovider` uyarılarını ve `prepend` koleksiyon gölgelemesini çok katmanda engeller.
- **Doğrulama Testi:** Integration + Real Windows Security Test — workspace'e zararlı `pyproject.toml`, `pytest.ini`, `setup.cfg` ve `tox.ini` (`addopts = -p malicious`, `pythonpath = .`) konulsa bile yoksayıldığı, çıktıda `PytestConfigWarning` bulunmadığı ve `--import-mode=importlib` ile sahte `pygments.py`/`json.py` dosyasının gölgeleme yapamadığı doğrulanır.

#### E. AppContainer ACL Modeli ve Yetim ACE Temizliği — `F-B3-05`, `N-B3-03`
- **Çözüm:** `AgentSystem.RuntimeReader` gibi ayrı bir profil SID'i **kullanılmaz** ve `_FORBIDDEN_WELL_KNOWN_SIDS` (`S-1-15-2-1`, `S-1-15-2-2`) üzerindeki yasak **hiçbir şekilde esnetilmez**. Per-run profil SID'i + `RX` modeli korunur ve çökme sonrası birikebilecek yetim ACE'ler için fail-closed bakım temizliği tanımlanır.
- **Uygulama Kararı — Tek Geçerli Model (Per-Run Profil SID'i + Dar `RX` ACL) + `prune_orphaned_runtime_aces`:**
  - `windows_appcontainer.py` içinde:
    - `grant_runtime_readonly_acl(runtime_dir, profile_sid, *, allowed_runtime_root=...) -> bool`
    - `revoke_runtime_readonly_acl(runtime_dir, profile_sid, *, allowed_runtime_root=...) -> bool`
    - `prune_orphaned_runtime_aces(runtime_dir, *, allowed_runtime_root=..., active_profile_sids=...) -> int`
  - **Yetki Maskesi:** Yalnız `APPCONTAINER_RUNTIME_RX_MASK = 0x001200A9` (`READ_CONTROL | SYNCHRONIZE | FILE_READ_DATA | FILE_READ_EA | FILE_READ_ATTRIBUTES | FILE_EXECUTE`) + `OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE`. **Kesinlikle `FILE_WRITE_DATA`, `FILE_APPEND_DATA`, `DELETE`, `DELETE_CHILD`, `WRITE_DAC` ve `WRITE_OWNER` içermez.**
  - **Güvenlik Kontrolleri:** `validate_appcontainer_sid_string` (`_FORBIDDEN_WELL_KNOWN_SIDS` reddi dahil) ve `_assert_subtree_no_reparse_points` her çağrıda zorunludur.
  - **`prune_orphaned_runtime_aces` Tasarımı (`N-B3-03`):**
    - **Kapsam Sınırı:** Yalnızca doğrulanan yönetilen runtime kökünün (`allowed_runtime_root`, reparse-free, kök hariç) içindeki runtime dizinlerinde çalışır; başka sistem/kullanıcı klasörüne dokunmaz.
    - **Kilit & Aktif Lease / Çalışan Süreç Koruması:** Çağrı mutlaka `_RUNTIME_STATE_LOCK` + `LockFileEx(LOCKFILE_EXCLUSIVE_LOCK)` özel kilidi altında çalışır ve **hem** `_ACTIVE_RUNTIME_LEASES.get(image_id, 0) == 0` **hem de** `_ACTIVE_PROFILE_LEASES` ile uyuşan aktif profil SID'leri (ve mevcut HKCU AppContainer Mapping kayıtları + çalışan süreç eşleşmeleri) hariç tutulmadan hiçbir ACE'ye dokunmaz. Çalışan bir sürecin kullandığı ACE **asla** silinemez.
    - **Güvenli Sahiplik ve ACE Seçimi:** Kullanıcı, `SYSTEM`, `Administrators` ve tanımlı tüm sistem/kullanıcı ACE'leri birebir korunur; **yalnızca** `S-1-15-2-*` biçiminde olup aktif profil lease'inde ve HKCU `AppContainer\Mappings` kaydında artık bulunmayan yetim AppContainer ACE'leri `REVOKE_ACCESS` ile temizlenir.
    - **Crash Recovery & Fail-Closed:** Konak süreç ani öldürülürse kalabilen yetim `S-1-15-2-*` ACE'leri bir sonraki bakım/staging döngüsünde NTFS 64 KB DACL limitine ulaşmadan temizlenir. Temizlik sırasında DACL okuma/yazma/kilit hatası oluşursa **fail-closed `AppContainerAclError` fırlatılır**; kesinlikle ACL'yi gevşeten (`S-1-15-2-1` ekleyen veya `RX` atlayan) bir fallback uygulanmaz.
- **Güvenlik Gerekçesi:** `_FORBIDDEN_WELL_KNOWN_SIDS` politikasını %100 korur, NTFS DACL tükenmesini önler ve aktif görevlerle yarışa girmez.
- **Doğrulama Testi:** Unit (`S-1-15-2-1` reddi, `0x001200A9` maske, aktif lease varken `prune_orphaned_runtime_aces`'in ACE silmemesi, bakım hatasında fail-closed) + Real Windows Security Test (sahte yetim `S-1-15-2-*` ACE temizlenirken kullanıcı/SYSTEM ACE'lerinin korunması, runtime'a yazılamaması).

#### F. Atomik Staging, Windows `os.replace`, `LockFileEx` ve Crash Recovery — `F-B3-06`
- **Çözüm:**
  1. **Windows `os.replace` Dizin Kuralı:** Windows'ta `os.replace(src_dir, dst_dir)` hedef `dst_dir` **mevcut değilken** atomik dizin yeniden adlandırması olarak çalışır (hedef varsa `PermissionError` verir). Bu nedenle içerik-adresli her yeni imaj benzersiz ve **henüz var olmayan** `py313-<ver>-<manifest_sha256[:12]>` dizinine taşınır. Eğer taşıma sırasında `dst_dir` başka bir yarışçı tarafından zaten oluşturulmuşsa `.staging_*` silinir ve mevcut `dst_dir` `verify_staged_runtime` ile doğrulanır.
  2. **`active_runtime.json` Güncellemesi:** `active_runtime.json` bir **dosyadır**; bu nedenle önce `.active_runtime.<nonce>.tmp` olarak aynı dizine yazılıp `flush` + `os.fsync` sonrası `os.replace(tmp_file, active_file)` ile Windows'ta gerçekten atomik dosya değişimi yapılır.
  3. **Paylaşılan Okuma / Özel Yazma Kilit Modeli (`LockFileEx` + İçi Refcount):**
     - `msvcrt.locking` paylaşılan okuyucu (`SHARED`) modunu desteklemediği için kaldırılmıştır.
     - Süreç içi eşgüdüm: `_RUNTIME_STATE_LOCK` (`RLock`) + `_ACTIVE_RUNTIME_LEASES: dict[str, int]`.
     - Süreçler arası Windows eşgüdümü: `kernel32.LockFileEx` (`runtime.lock` dosyası üzerinde çalışma sırasında `flags=0` paylaşılan okuyucu kilidi; staging/prune/rollback sırasında `LOCKFILE_EXCLUSIVE_LOCK = 0x00000002`).
  4. **Crash Recovery Senaryoları:**
     - *Yarım kalan `.staging_*` klasörü (staging ortasında çökme):* `final_dir` hiç oluşmamıştır; sonraki staging özel kilit altında `.staging_*` artıklarını temizler.
     - *İmaj yayınlandıktan hemen sonra `active_runtime.json` yazılmadan çökme:* Bir sonraki doğrulama `dst_dir` mevcutsa `verify_staged_runtime` ile tamamlığını doğrular (bozuksa siler, sağlamsa kullanır).
     - *Çalışma ortasında süreç çökmesi:* OS çekirdeği süreç kapandığında tüm `LockFileEx` kilitlerini otomatik serbest bırakır; kalıcı kilit tıkanması oluşmaz.
     - *Rollback:* Önceki sağlam `image_id` `active_runtime.json` içinde `"previous_image_id"` olarak tutulur; yeni sürüm doğrulamadan geçemezse atomik `os.replace` ile önceki doğrulanmış sürüme geri dönülür (eski dizin yalnız aktif lease `== 0` iken temizlenebilir).
- **Doğrulama Testi:** Unit + Integration Concurrency Test — `LockFileEx` / `_ACTIVE_RUNTIME_LEASES` tutulurken `prune_old_runtimes`'in imajı silemediği, `.staging_*` artığının kurtarıldığı, mevcut `final_dir` varken ikinci staging'in hata vermeden doğruladığı test edilir.

#### G. Güvenilir Runner Bootstrap Ayrımı ve Python İzolasyon Bayrakları — `F-B3-07`, `N-B3-01`, `N-B3-04`, `N-B3-05`
- **Çözüm:** `_sandbox_runner.py`, `_pytest_bootstrap.py` ve `sandbox_pytest.ini` dosyaları yazılabilir geçici workspace'e (`tmp_dir`/`sandbox_dir`) **kesinlikle yazılmaz**; tüm Python giriş noktaları tutarlı biçimde **`-I -B -X utf8`** bayraklarıyla başlatılır.
- **Uygulama Kararı:**
  - Bu 3 dosya runtime staging sırasında `<runtime_dir>\bootstrap\` dizinine yazılır, `runtime_manifest.json` (ve `PINNED_RUNTIME_MANIFEST_SHA256`) kapsamına alınır ve AppContainer'a **yalnız `RX`** ACL ile sunulur.
  - **Python İzolasyon Bayrakları (`N-B3-01`):** CPython'da `-I` (Isolated Mode) otomatik olarak `-E` bayrağını içerdiği için `PYTHONUTF8=1` ve `PYTHONDONTWRITEBYTECODE=1` ortam değişkenleri yok sayılır; bu değişkenlere güvenilmez. Bu nedenle **hem** tek-dosya hem de `pytest` Python giriş noktaları mutlaka **`python.exe -I -B -X utf8`** bayraklarıyla çalıştırılır (`-B` baytkod yazımını engeller, `-X utf8` UTF-8 kipini zorlar).
  - **Bootstrap Çağrı Sözleşmesi (`N-B3-04`, `N-B3-05`):**
    - Tek dosya modu: `<runtime_dir>\python.exe -I -B -X utf8 <runtime_dir>\bootstrap\_sandbox_runner.py <ws>\candidate.py`
    - Pytest modu: `<runtime_dir>\python.exe -I -B -X utf8 <runtime_dir>\bootstrap\_pytest_bootstrap.py <ws> <src_or_none>`  
      `_pytest_bootstrap.py` önce standart kütüphane (`json`, `sys`, `os`, `importlib`) ve `pytest` modülünü güvenilen imajdan yükler; ardından yalnız doğrulanmış `<ws>` (ve varsa `<ws>\src`) yolunu **`sys.path`'in SONUNA (`append`)** ekler ve kesin şu çağrıyı yapar:
      ```python
      os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
      pytest.main([
          "-c", ini_path,
          f"--rootdir={ws}",
          "-o", "addopts=",
          "-p", "no:cacheprovider",
          "--import-mode=importlib",
          "-q",
          "--tb=short",
          str(ws),
      ])
      ```
- **Güvenlik Gerekçesi:** Aday kodun runner/bootstrap dosyasını değiştirmesi OS tarafından (`WinError 5`) engellenir; `-I -B -X utf8` Türkçe codepage/bytecode yazma sorunlarını kapatır; `--import-mode=importlib` ve ön-yükleme + `sys.path.append` modül gölgelemesini zorlaştırır (tek başına sınır değildir; `RX` runtime + AppContainer + Job Object ile birlikte çalışır).
- **Doğrulama Testi:** Real Windows Security Test — `sys.argv[0]` / bootstrap yazma girişimi `WinError 5` alır; `sys.flags.utf8_mode == 1`, `sys.dont_write_bytecode is True` ve `__pycache__` oluşmadığı doğrulanır; sahte `json.py`/`pytest.py` gölgeleme yapamaz.

#### H. Environment Hardening ve Plugin Autoload Kilidi — `F-B3-08`, `N-B3-02`
- **Çözüm:** `windows_appcontainer.py` içindeki `build_appcontainer_env` büyük/küçük harf duyarsız (case-insensitive) koruma kuralı Python ve `pytest` risk değişkenlerini kapsar; **`PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` güvenilir varsayılan olarak yerleşik sabitlenir** ve `extra_env` üzerinden verilmesi yasaklanır (`N-B3-02` çelişkisi giderildi).
- **Uygulama Kararı:**
  - **Yerleşik Sabitler (`build_appcontainer_env`):** Mevcut 11 yerleşik değişkene ek olarak `"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"` doğrudan `build_appcontainer_env` içindeki sabit `env_dict` varsayılanlarına eklenir (ve `_pytest_bootstrap.py` içinde tekrar doğrulanır). Not: `env_dict` içindeki `"PYTHONUTF8": "1"` ve `"PYTHONDONTWRITEBYTECODE": "1"` yalnız `-I` dışı alt süreçler için ikincil destektir; `-I` altındaki Python giriş noktaları UTF-8 ve no-bytecode garantisini CLI **`-B -X utf8`** üzerinden alır (`N-B3-01`).
  - **Korunan & `extra_env`'de Yasaklı Anahtarlar:** `SYSTEMROOT`, `WINDIR`, `SYSTEMDRIVE`, `PATH`, `TEMP`, `TMP`, `LOCALAPPDATA`, `APPDATA`, `USERPROFILE` ile birlikte `PYTHON*` önekiyle başlayan tüm anahtarlar (`PYTHONPATH`, `PYTHONHOME`, `PYTHONSTARTUP`, `PYTHONINSPECT`, `PYTHONUTF8`, `PYTHONDONTWRITEBYTECODE` vb.) ve `PYTEST_PLUGINS`, `PYTEST_ADDOPTS`, `PYTEST_DEBUG`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD` `extra_env` üzerinden **kesinlikle geçilemez** (`AppContainerAclError`).
  - **Windows Case-Insensitive Değerlendirme:** Tüm kontroller `upper_key = key.upper()` üzerinden yapıldığı için `pythonpath`, `PyThOnStArTuP`, `pytest_plugins`, `Pytest_Disable_Plugin_Autoload`, `Pytest_AddOpts` varyasyonları asla atlatılamaz ve `_build_env_block`'a çift anahtar olarak düşmez.
- **Doğrulama Testi:** Unit Test — `build_appcontainer_env(ws)` çıktısında `"PYTEST_DISABLE_PLUGIN_AUTOLOAD" == "1"` bulunduğu ve `extra_env` üzerinden `PYTHON*` veya `PYTEST_DISABLE_PLUGIN_AUTOLOAD` / `PYTEST_PLUGINS` / `PYTEST_ADDOPTS` (mixed-case dahil) verilmesinin `AppContainerAclError` ile reddedildiği doğrulanır.

#### I. Genişletilmiş Test Kapsamı — `F-B3-09`
Tüm testler Bölüm 8'de kesin olarak **Unit**, **Integration** ve **Real Windows Security Test** gruplarına ayrılmış; manifest manipülasyonu, 4 config dosyasıyla (`pyproject.toml`, `pytest.ini`, `setup.cfg`, `tox.ini`) pytest config enjeksiyonu, konak-tarafı değişim vs AppContainer-içi yazma reddi, bootstrap salt-okunurluğu, gerçek embeddable yapı ve `run_in_appcontainer_job` altında handle inheritance testi zorunlu hale getirilmiştir.

---

## 6. Runtime Lifecycle (Yaşam Döngüsü)

1. **İmaj Kimliği:** `py313-3.13.15-<manifest_sha256[:12]>` (içerik-adresli, immutable).
2. **Staging:** `_STAGING_LOCK` + `LockFileEx(LOCKFILE_EXCLUSIVE_LOCK)` -> `.staging_<id>_<nonce>` içinde güvenli çıkarım -> `bootstrap\` yazımı -> `runtime_manifest.json` üretimi -> pinned root hash kontrolü -> reparse kontrolü -> DOS read-only işaretleme -> `dst_dir` yoksa `os.replace(.staging, dst_dir)`.
3. **Çalıştırma Ön-Kontrolü & Lease:** `verify_staged_runtime(dst_dir)` (pinned manifest SHA-256 + tüm dosyalar + ekstra dosya yokluğu + reparse check) -> `LockFileEx(SHARED)` + `_ACTIVE_RUNTIME_LEASES[id] += 1` -> `grant_runtime_readonly_acl(dst_dir, profile_sid)` -> `run_in_appcontainer_job` -> `finally` içinde ACL revoke + lease `-1` + kilit bırakma.
4. **Güncelleme, Rollback & Temizlik (`prune_old_runtimes` / `prune_orphaned_runtime_aces`):** Yalnız `LOCKFILE_EXCLUSIVE_LOCK` altında ve `_ACTIVE_RUNTIME_LEASES.get(id, 0) == 0` olan eski sürümler silinebilir; yetim per-run `S-1-15-2-*` ACE temizliği yalnızca yönetilen `allowed_runtime_root` altında aktif profil lease'i bulunmayan ölü SID'leri fail-closed biçimde kaldırır. Rollback işlemi `active_runtime.json` üzerinden atomik dosya `os.replace` ile önceki doğrulanmış ve pinlenmiş `image_id`'ye döner.

---

## 7. Threat Model (13 Saldırı Vektörü — Rev 2)

| # | Saldırı Vektörü | Saldırı Senaryosu | Etki | Mevcut Koruma (`Mevcut Durum`) | Eksik Koruma (`Boşluk`) | Önerilen Kontrol (`Hedef B-3`) | Test Yöntemi |
|---|---|---|---|---|---|---|---|
| **1** | **PATH hijacking** | `PATH` başına zararlı dizin veya mutable `workspace` konması. | İkili taklidi / sahte `python.exe`. | `build_appcontainer_env` `PATH`'i ve mutable `ws`'yi engeller. | `code_validator.py` konak `PATH`'ini kopyalıyor. | `run_in_appcontainer_job` + mutlak `<runtime_dir>\python.exe` + `extra_path_entries=[runtime_dir]`. | Unit + Real Win: `PATH` sırası ve `ws` reddi. |
| **2** | **DLL hijacking** | `cwd` (`workspace`) içine sahte `vcruntime140.dll`, `python313.dll`, `.pyd` yazılması. | Güvenilmeyen native kod yükleme. | `code_validator.py` `.dll`/`.pyd`/`.exe` kopyalamaz. | `code_validator` AppContainer Python'a geçmedi. | Embeddable düz kökte gerçek DLL'ler + `python.exe -I` + `cwd` `PATH` dışında. | Real Win: `ws`'de sahte `vcruntime140.dll` yüklenmediğinin testi. |
| **3** | **Python module shadowing** | Workspace içinde `json.py`, `unittest.py`, `pytest.py` bulunması. | Runner / test çatısının aldatılması. | `-I` tek dosya modunda `cwd`'yi eklemez. | `code_validator:471` `PYTHONPATH` kullanıyor. | `-I` + bootstrap (`sys.path` sonuna `append`) + imaj içinden stdlib/`pytest` ön-yüklemesi. | Integration + Real Win: sahte `json.py`/`pytest.py` gölgeleyemez. |
| **4** | **Malicious `.pth` files** | `site-packages` veya workspace'e zararlı `.pth` konması. | Başlangıçta keyfi kod çalıştırma. | Yok (`.venv`'de `site.py` açık). | Embeddable dışı kurulum `.pth` yürütür. | `python313._pth` (`#import site` kapalı) + `-I` + manifest ekstra dosya yasağı. | Unit + Real Win: `.pth` yürütülmez / manifest reddeder. |
| **5** | **`sitecustomize.py` / `usercustomize.py`** | Workspace veya imaja `sitecustomize.py` eklenmesi. | AST/runner öncesi kod yürütme. | Yok. | Konak `.venv`'de `import site` aktif. | `python313._pth` `#import site` kapalı + `-I` + manifest yasağı. | Unit + Real Win: `sitecustomize.py` tetiklenmez. |
| **6** | **Runtime dosyası değiştirme (AppContainer içi / Bootstrap)** | Aday kodun `python.exe`, `python313.zip` veya `_sandbox_runner.py`'yi değiştirmeye çalışması. | Kalıcı arka kapı / runner bozma. | Workspace yalnız `%TEMP%`'tedir. | Staged runtime ve bootstrap `RX` koruması yok. | `<runtime_dir>` (ve `bootstrap\`) per-run SID için yalnız `RX` (`0x001200A9`); write/delete yok. | Real Win: runtime ve `bootstrap` içine yazma `WinError 5`. |
| **7** | **Symlink / junction / reparse point** | `runtime_dir`, alt dizin veya `cwd` içinde `mklink /J` yönlendirmesi. | Yetkisiz dizine ACL veya yürütme sızması. | `windows_appcontainer` workspace'te ve `cwd`'de engeller. | `runtime_dir` için reparse taraması yok. | Staging ve `verify_staged_runtime` sırasında tam subtree reparse taraması. | Mock + Real Win (`mklink /J`): junction fail-closed. |
| **8** | **TOCTOU & Konak Dışı Kurcalama** | Kontrol sonrası imaj dosyasının veya manifestin konakça değiştirilmesi. | Değiştirilmiş runtime çalışması. | `CREATE_SUSPENDED` süreç yarışını kapatır. | Dosya kontrolü-başlatma arası pencere. | Başlatma hemen öncesi pinned `manifest_sha256` + tam SHA-256 + `LockFileEx`; admin-tier opsiyonu. | Unit + Real Win: konak-tarafı dosya değişiminde fail-closed ret. |
| **9** | **Environment variable injection** | `extra_env` ile `PYTHON*`, `PYTEST_PLUGINS`, `PYTEST_ADDOPTS`, `PATH` geçilmesi. | Env üzerinden izinsiz eklenti/import. | 9 sistem/profil değişkeni korunuyor. | `PYTHON*` ve `PYTEST_*` henüz yasaklı değil (`F-B3-08`). | Case-insensitive `PYTHON*` (varsayılan 2 sabit hariç) ve `PYTEST_*` reddi; `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`. | Unit: mixed-case `PYTHONPATH`, `PYTEST_PLUGINS`, `PYTEST_ADDOPTS` reddi. |
| **10** | **Archive extraction traversal (Zip-Slip)** | Zip/wheel üyesinde `..`, mutlak yol, drive, `:`, symlink bulunması. | Staging dışı keyfi dosya yazma. | Yok. | Ham `extractall` tehlikeli. | Üye-bazlı sıkı çıkarıcı (`commonpath`, `..`/drive/`:`/symlink reddi). | Unit: Zip-Slip arşivleri `RuntimeIntegrityError`. |
| **11** | **Manifest manipülasyonu & ara değişim** | `runtime_manifest.json` + bir DLL'in birlikte veya ayrı değiştirilmesi. | Bütünlük denetiminin atlatılması. | Yok. | Trust anchor eksikti (`F-B3-03`). | Kodda pinlenmiş `PINNED_RUNTIME_MANIFEST_SHA256` kontrolü + `strict=True` dosya taraması. | Unit: manifest + dosya birlikte değiştirilse dahi ret. |
| **12** | **Concurrent staging, `os.replace` & cleanup race** | İki thread'in aynı anda staging açması veya aktif sürecin imajını silmesi. | `PermissionError` veya çalışan sürecin çökmesi. | Profil lease var; runtime lease yok. | `LockFileEx` ve runtime refcount yok. | `_STAGING_LOCK` + `LockFileEx(SH/EX)` + `_ACTIVE_RUNTIME_LEASES` + var olmayan hedef dizin kuralı. | Unit Concurrency: lease aktifken `prune` reddeder. |
| **13** | **Workspace pytest config & 3. parti paket riski** | `pyproject.toml`/`pytest.ini`/`setup.cfg`/`tox.ini` ile `addopts`/`pythonpath`, veya `.venv` eklentileri yükleme. | Politika baypas ve geniş yüzey. | Kısmi AST filtresi. | Config dosyaları kopyalanıyor ve `.venv` paylaşılıyor. | Config dosyalarını kopyalama + `-c sandbox_pytest.ini` + `--rootdir` + `-o addopts=` + pinned 6 wheel. | Integration + Real Win: zararlı `pyproject.toml`/`tox.ini` etkisiz; `langsmith`/`psutil` `ModuleNotFoundError`. |

---

## 8. Test Strategy

> **Önemli Güvence Kuralı:** Mock ve unit testler yalnızca hata yönetimi, sözleşme mantığı, manifest doğrulaması ve fail-closed çağrı sırasını test eder; **mock testler gerçek Windows çekirdek, NTFS ACL, DLL loader, Job Object veya AppContainer token izolasyonunu KESİNLİKLE kanıtlamaz.** Gerçek güvenlik izolasyonu yalnızca Grup C (Gerçek Windows Güvenlik Testleri) ile kanıtlanır.

### Grup A — Unit Testler (`tests/test_phase17_1_runtime_staging.py`, Mock / Her Ortamda Koşar)
1. **Hash mismatch:** Zip veya 6 pinned wheel'den birinin SHA-256 uyuşmazlığında `RuntimeIntegrityError` ve `.staging_*` temizliği.
2. **Eksik wheel bağımlılığı (`F-B3-01`):** `pygments` dahil 6 zorunlu paketten biri eksikse fail-closed hata.
3. **Manifest manipulation (`F-B3-03`, `F-B3-09`):** `runtime_manifest.json` içeriği değiştirilip iç dosya hash'leri buna göre güncellense bile kod içi `PINNED_RUNTIME_MANIFEST_SHA256` ile uyuşmadığı için `RuntimeIntegrityError`.
4. **Bozuk runtime:** Eksik dosya, 1 byte değişim veya imaj içinde ekstra `.pth`/`.dll`/`sitecustomize.py` tespitinde fail-closed ret.
5. **Runtime executable bulunamaması:** `python.exe` yoksa `subprocess.run` veya normal-token fallback'i olmadan durma.
6. **Archive traversal (Zip-Slip):** `../`, mutlak yol, drive harfi, ADS `:` ve symlink bitli zip üyesinin reddedilmesi.
7. **Environment hardening (`F-B3-08`, `N-B3-02`):** `build_appcontainer_env(ws)` varsayılanında `PYTEST_DISABLE_PLUGIN_AUTOLOAD == "1"` bulunduğu; `PATH`, `PYTHONPATH`, `PYTHONHOME`, `PYTHONSTARTUP`, `PYTEST_PLUGINS`, `PYTEST_ADDOPTS`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD` ve mixed-case varyasyonlarının `extra_env`'de reddedildiği.
8. **Concurrent staging, crash recovery & orphaned ACE cleanup (`F-B3-06`, `N-B3-03`):** `threading.Event` ile iki eşzamanlı staging'in çakışmadan tek imaj üretmesi; önceden kalmış `.staging_*` artığının temizlenmesi; aktif `_ACTIVE_RUNTIME_LEASES` tutulurken `prune_old_runtimes`'in imajı koruyup leasesiz eski imajı silmesi; `prune_orphaned_runtime_aces`'in aktif profil/runtime lease'i olan SID'i koruması, ölü `S-1-15-2-*` ACE'sini silmesi ve DACL/kilit hatasında fail-closed kalması; rollback ile `active_runtime.json`'ın atomik dönüşü.

### Grup B — Entegrasyon Testleri (`code_validator` & Staging Akışı)
9. **`code_validator` → `run_in_appcontainer_job` bağlantısı (`N-B3-01`, `N-B3-04`):** Tek dosya ve `pytest` modlarının `run_in_appcontainer_job` + staged `python.exe -I -B -X utf8` kullandığı, `JobLimits` ve `appcontainer_enforced=True` bilgisini koruduğu.
10. **Workspace config izolasyonu & temiz pytest çağrısı (`F-B3-04`, `N-B3-04`, `N-B3-05`):** Kaynak projede `pyproject.toml`, `pytest.ini`, `setup.cfg`, `tox.ini` bulunsa bile sandbox kopyasına alınmadığı; `-c sandbox_pytest.ini`, `--rootdir`, `-o addopts=`, `-p no:cacheprovider`, `--import-mode=importlib` ve açık `<ws>` hedefinin kullanıldığı (`cache_dir` verilmediği ve `PytestConfigWarning` oluşmadığı).

### Grup C — Gerçek Windows 11 Home Güvenlik Testleri (`@pytest.mark.skipif(os.name != "nt")`)
11. **Gerçek Embeddable Düz Yapı, `-I -B -X utf8` & AppContainer Başlatma (`F-B3-02`, `N-B3-01`):** `IsUserAnAdmin() == False` altında staged `python.exe -I -B -X utf8` sürecinin `S-1-16-4096` (Low IL) ile `0` döndürdüğü, `DLLs\` klasörü olmadan stdlib modüllerini yüklediği, `sys.flags.utf8_mode == 1`, `sys.dont_write_bytecode is True` olduğu ve `__pycache__` oluşmadığı.
12. **Gerçek `pytest` & `pygments` Çok-Dosyalı Koşu (`F-B3-01`, `N-B3-04`):** Sentetik `%TEMP%` workspace'te 6 wheel'li imajla `pytest` koşusunun sıfır `PytestConfigWarning` ile geçtiği; konak `.venv` paketlerinin (`psutil`, `langsmith`, `anyio`) `ModuleNotFoundError` aldığı.
13. **Workspace Config Injection & `--import-mode=importlib` (`F-B3-04`, `F-B3-09`, `N-B3-05`):** Workspace içinde zararlı `pyproject.toml`, `pytest.ini`, `setup.cfg` ve `tox.ini` (`addopts = -p fake`, `pythonpath = .`) ve geç ithal edilen sahte `pygments.py`/`json.py` bulunduğunda gerçek Windows `pytest` koşusunun bunları yoksaydığı/gölgeleyemediği.
14. **AppContainer İçinden Runtime & Bootstrap Değiştirme + Yetim ACE Temizliği (`F-B3-05`, `F-B3-07`, `N-B3-03`):** Staged Python'un `<runtime_dir>\python.exe`, `python313.zip`, `Lib\site-packages` ve `<runtime_dir>\bootstrap\_sandbox_runner.py` dosyalarına yazma/ekleme/silme girişiminin `PermissionError` (`WinError 5`) aldığı; normal çıkışta test SID'inin temizlendiği ve sentetik yetim `S-1-15-2-*` ACE'sinin `prune_orphaned_runtime_aces` ile kullanıcı/SYSTEM ACE'lerine dokunulmadan silindiği.
15. **Konak Dışı Runtime Kurcalama Tespiti (`F-B3-03`, `F-B3-09`):** AppContainer dışından (konak test süreciyle) staged imajdaki bir dosyaya müdahale edildiğinde ön-koşu `verify_staged_runtime` doğrulamasının süreci başlatmadan `RuntimeIntegrityError` fırlattığı.
16. **`.pth`, `sitecustomize.py`, `usercustomize.py` ve Module Shadowing:** Workspace içindeki sahte `json.py`, `pytest.py`, `sitecustomize.py`, `usercustomize.py` ve `.pth` dosyalarının gerçek Windows çalışmasında yürütülmediği / gölgeleme yapamadığı.
17. **DLL Hijacking Testi:** Workspace `cwd` içine koyulan sahte `vcruntime140.dll` / `cryptbase.dll` dosyasının yüklenmediği.
18. **Reparse Point / Junction Testi:** `mklink /J` ile oluşturulan junction içeren `runtime_dir` ve `cwd` yollarının gerçek Windows üzerinde fail-closed reddedildiği.
19. **Job Object Limitleri & `run_in_appcontainer_job` Handle Inheritance:** Staged Python AppContainer sürecinde `timeout` ağaç sonlandırma, `ActiveProcessLimit=1`, `CREATE_BREAKAWAY_FROM_JOB` (`WinError 5`), pipe deadlock drenajı (`> max_output_bytes`), dış FS/ağ blokajı **ve** doğrudan `run_in_appcontainer_job` üzerinde unlisted file/socket handle blokajının doğrulandığı.

---

## 9. Implementation Plan

- **Adım 17.1B-3A — `runtime_staging.py` (Edinim, Pinned Spec, Atomik Staging & Lifecycle):**
  - Pinned CPython 3.13 embeddable + 6-wheel manifest spesifikasyonu + `PINNED_RUNTIME_MANIFEST_SHA256`.
  - Zip-Slip-free çıkarıcı, düz embeddable `python313._pth`, `bootstrap/` (`_sandbox_runner.py`, `_pytest_bootstrap.py`, `sandbox_pytest.ini`), `LockFileEx` + `_ACTIVE_RUNTIME_LEASES` + crash recovery.
  - `Grup A` birim testleri.
- **Adım 17.1B-3B — `windows_appcontainer.py` & `windows_job.py` Dar `RX` ACL & Env Sertleştirmesi:**
  - `grant_runtime_readonly_acl` / `revoke_runtime_readonly_acl` (`0x001200A9`, `_FORBIDDEN_WELL_KNOWN_SIDS` korunarak per-run profil SID'i ile).
  - `build_appcontainer_env` üzerinde `PYTHON*` ve `PYTEST_*` case-insensitive koruması.
  - `run_in_appcontainer_job(..., runtime_dir=...)` entegrasyonu ve temel `Grup C` gerçek Windows Python AppContainer testleri.
- **Adım 17.1B-3C — `code_validator.py` & `engineering_runner.py` Geçişi:**
  - `code_validator.py` config kopyalama kaldırması + `run_in_appcontainer_job` bağlaması.
  - `engineering_runner.py` `security_checks` raporuna `appcontainer_enforced` alanı.
  - Tüm `Grup A/B/C` testleri + tam offline regresyon + bağımsız kod denetimi.

---

## 10. Açık Riskler ve Trade-offs

1. **Per-Run Profil SID'i `RX` Yayılım Süresi:** Her görev başında ~250-400 dosyalı imaja kalıtsal ACE eklenip çıkarılması ilk ölçümlerde ek gecikme oluşturursa (ör. >200 ms), güvenliği bozmadan kalıcı bir iyileştirme değerlendirilir; ancak `_FORBIDDEN_WELL_KNOWN_SIDS` (`S-1-15-2-1`) politikasıyla tam uyum nedeniyle ilk uygulama per-run profil SID'i + `RX` ile başlatılır.
2. **Non-Admin Windows 11 Home Same-User TOCTOU:** Standart kullanıcı oturumunda başka bir konak sürecin `%LOCALAPPDATA%` içine yazabilmesi OS kullanıcı sınırından kaynaklanır; AppContainer içinden yazma ise `RX` ACL ile kesin kapalıdır.
3. **`conftest.py` ve Test Kodu Yürütmesi:** Çok-dosyalı projelerde testlerin `conftest.py` çalıştırması doğaldır; koruma AST + AppContainer (`CapabilityCount=0`, dış FS kapalı, `RX` runtime) + Job Object ile sağlanır.
4. **Çevrimdışı Artifact Kaynağı:** 3A kodlamasından önce `python-3.13.15-embed-amd64.zip` ve 6 pinned wheel'in sağlanacağı yerel artifact klasörü / indirme betiği operasyonel olarak hazırlanmalıdır.

---

## 11. Kabul Kriterleri

- [ ] Pinned CPython 3.13 embeddable + 6-wheel (`pytest`, `pygments`, `pluggy`, `packaging`, `iniconfig`, `colorama`) runtime imajı çevrimdışı yerel artifact dizininden (SHA-256 doğrulamalı; yoksa fail-closed) düz kök yapısıyla (`DLLs\` olmadan) atomik olarak staging edilebiliyor.
- [ ] `PINNED_RUNTIME_MANIFEST_SHA256` uyumsuzluğu, eksik/fazla dosya, `.pth`/`sitecustomize.py` veya reparse point durumunda süreç başlatılmadan fail-closed hata veriliyor.
- [ ] Workspace `pyproject.toml`, `pytest.ini`, `setup.cfg`, `tox.ini` dosyaları sandbox'a kopyalanmıyor; `-c sandbox_pytest.ini`, `--rootdir=<ws>`, `-o addopts=`, `-p no:cacheprovider` (`cache_dir` olmadan), `--import-mode=importlib` ve açık `<ws>` hedefiyle otomatik keşif ve uyarı/gölgeleme engelleniyor.
- [ ] `_sandbox_runner.py` ve `_pytest_bootstrap.py` yalnız salt-okunur (`RX`) `<runtime_dir>\bootstrap\` içinden `-I -B -X utf8` bayraklarıyla çalışıyor ve `sys.path` sonuna `append` yapıyor.
- [ ] `grant_runtime_readonly_acl` yalnız `0x001200A9` (`RX`) verirken `_FORBIDDEN_WELL_KNOWN_SIDS` kuralı %100 korunuyor; `prune_orphaned_runtime_aces` yalnız aktif lease'siz ölü `S-1-15-2-*` ACE'lerini fail-closed temizliyor.
- [ ] `build_appcontainer_env` `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` varsayılanını yerleşik koyuyor ve `PYTHON*` / `PYTEST_*` değişkenlerini `extra_env`'de case-insensitive engelliyor.
- [ ] `LockFileEx` + `_ACTIVE_RUNTIME_LEASES` ile aktif süreç varken imaj silinemiyor; yarım kalmış `.staging_*` kurtarılıyor.
- [ ] `Grup A`, `Grup B`, `Grup C` testlerinin tamamı ve tam offline regresyon suite'i Windows 11 Home'da yeşil geçiyor.

---

## 12. ADR — Architecture Decision Record (`ADR-017-1B-3`)

- **Başlık:** AppContainer Kod Doğrulama İçin Pinlenmiş Manifestli, Düz-Kök Embeddable CPython 3.13 Runtime Image
- **Durum:** Revize Edildi (Birinci Denetim `F-B3-01..09` ve İkinci Denetim `N-B3-01..05` Kapatıldı — 3A Öncesi Nihai Tasarım)
- **Karar:** Çevrimdışı yerel artifact dizininden SHA-256 ile doğrulanan resmî CPython 3.13 Windows Embeddable (düz kök) + pinned 6-wheel `pytest 9.2.0` katmanı (`pygments` dahil) + `bootstrap\` + `python313._pth` (`#import site` kapalı) + **`-I -B -X utf8`** + `--import-mode=importlib` + kod içi pinlenmiş `PINNED_RUNTIME_MANIFEST_SHA256` + per-run profil SID `RX` (`0x001200A9`) ACL + `prune_orphaned_runtime_aces` + `LockFileEx` lease modeli kullanılacaktır.

---

## 13. Audit Remediation Matrisi (`F-B3-01` .. `F-B3-09` & `N-B3-01` .. `N-B3-05`)

| ID | Bulgu | Çözüm (Değişiklik) | Uygulama Kararı | Güvenlik Gerekçesi | Doğrulama Testi |
|---|---|---|---|---|---|
| **`F-B3-01`** | `pytest` bağımlılıkları (`pygments` eksikliği) | `pygments==2.21.0` dahil 6-wheel tam kapanışı (`pytest`, `pygments`, `pluggy`, `packaging`, `iniconfig`, `colorama`) sabitlendi; eksik pakette fail-closed ret tanımlandı. | Pinned `RUNTIME_WHEEL_SPECS` tablosunda tüm wheel adları, sürümleri ve SHA-256 hash'leri zorunlu tutulur. | Eksik bağımlılık kırılmasını ve konak `.venv`'e geri düşme baskısını önler; eklenti yüzeyini minimumda tutar. | Unit (eksik/değişmiş `pygments` wheel -> `RuntimeIntegrityError`) + Real Win (`python -I -B -X utf8 -m pytest` başarılı). |
| **`F-B3-02`** | Embeddable CPython dizin yapısı (`DLLs\` hatası) | Var olmayan `DLLs\` varsayımı kaldırıldı; düz kök (`.`), `python313.zip`, `Lib\site-packages` ve `bootstrap\` yapısı tanımlandı. | `python313._pth` yalnız `python313.zip`, `.`, `Lib\site-packages` ve `#import site` içerir. | Gerçek Windows embeddable yükleyicisiyle tam uyum ve `.pth`/`sitecustomize` devredışı bırakma sağlar. | Real Win: düz embeddable kökünde stdlib ve `pytest` modüllerinin yüklendiğinin doğrulanması. |
| **`F-B3-03`** | Manifest trust root & TOCTOU | Kendi-kendini-imzalayan manifest yerine kod içi `PINNED_RUNTIME_MANIFEST_SHA256` güven kökü seçildi; 3 adımlı ön-koşu kontrolü tanımlandı. | İmzalı harici PKI yerine 0-ek-bağımlılıklı kaynak kod içi pinned manifest SHA-256 + `strict=True` ekstra dosya reddi uygulanır. | Diskteki manifest + imaj dosyasının birlikte değiştirilmesini ön-koşuda yakalar (fail-closed). | Unit/Integration: uyumlu ama pinlenmemiş değiştirilmiş manifest -> `RuntimeIntegrityError` + Real Win konak müdahalesi testi. |
| **`F-B3-04`** | Workspace pytest config injection | `pyproject.toml`, `pytest.ini`, `setup.cfg`, `tox.ini` kopyalanmaz; `-c sandbox_pytest.ini`, `--rootdir`, `-o addopts=`, yerleşik `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` zorunludur. | `code_validator.py` yalnız `.py` dosyalarını kopyalar; `_pytest_bootstrap.py` config keşfini kilitler. | Güvenilmeyen projenin `addopts` / `pythonpath` ile `sys.path` ve plugin politikasını delmesini engeller. | Integration + Real Win: zararlı `pyproject.toml`/`pytest.ini`/`setup.cfg`/`tox.ini` yoksayılır. |
| **`F-B3-05`** | AppContainer ACL & `_FORBIDDEN_WELL_KNOWN_SIDS` | Geçersiz `AgentSystem.RuntimeReader` fikri ve `S-1-15-2-1` önerisi çıkarıldı; per-run profil SID'ine `APPCONTAINER_RUNTIME_RX_MASK` (`0x001200A9`) modeli seçildi. | `grant_runtime_readonly_acl` yalnız per-run profil SID'ine `RX` verir; `_FORBIDDEN_WELL_KNOWN_SIDS` tamamen korunur. | SID semantiğiyle uyumludur ve geniş kapsamlı grup izinlerini kesinlikle yasak tutar. | Unit (`S-1-15-2-1` reddi, `0x001200A9` maske) + Real Win (runtime çalıştırılabilir, yazılamaz). |
| **`F-B3-06`** | Atomik staging & locking (`os.replace` / `LockFileEx`) | Var olmayan içerik-adresli hedefe `os.replace`, `active_runtime.json` dosyası için atomik `os.replace`, `LockFileEx(SH/EX)` + `_ACTIVE_RUNTIME_LEASES` ve crash recovery tanımlandı. | `msvcrt.locking` kaldırılır; `LockFileEx` + süreç içi refcount + yarım `.staging_*` temizliği kullanılır. | Windows dizin `PermissionError` hatasını ve okuyucu/temizlik yarışını ortadan kaldırır. | Unit Concurrency: eşzamanlı staging, `.staging_*` kurtarma, aktif lease varken `prune` engeli. |
| **`F-B3-07`** | Runner bootstrap ayrımı | `_sandbox_runner.py`, `_pytest_bootstrap.py`, `sandbox_pytest.ini` yazılabilir workspace'ten `<runtime_dir>\bootstrap\` dizinine taşındı. | Tüm runner betikleri manifest kapısından geçer ve AppContainer'a yalnız `RX` ile açılır; `sys.path.append` sonda yapılır. | Güvenilmeyen kodun runner'ı değiştirmesini ve stdlib/pytest gölgelemesini engeller. | Real Win: `sys.argv[0]` / bootstrap dosyasına yazma girişimi `WinError 5` alır. |
| **`F-B3-08`** | Environment hardening | `PYTHON*` ve `PYTEST_PLUGINS`/`PYTEST_ADDOPTS`/`PYTEST_DEBUG`/`PYTEST_DISABLE_PLUGIN_AUTOLOAD` `extra_env` içinde case-insensitive yasaklandı. | `build_appcontainer_env` mixed-case `upper_key` ile `extra_env` enjeksiyonunu `AppContainerAclError` ile reddeder. | `-I` bayrağının kapsamadığı `PYTEST_*` env enjeksiyonlarını Windows case-insensitive biçimde kapatır. | Unit: mixed-case `PYTHONPATH`, `PYTEST_PLUGINS`, `PYTEST_ADDOPTS` reddi. |
| **`F-B3-09`** | Test kapsamı eksikleri | Manifest manipülasyonu, 4 config dosyası enjeksiyonu, konak-tarafı değişim, bootstrap salt-okunurluk, düz embeddable ve AppContainer handle testleri eklendi. | Bölüm 8 Test Stratejisi Unit / Integration / Real Windows Security Test olarak net ayrıldı. | Mock testlerle yetinilip gerçek OS izolasyon boşluklarının gözden kaçmasını önler. | Bölüm 8 Grup A (#1-8), Grup B (#9-10) ve Grup C (#11-14, #15-19). |
| **`N-B3-01`** | `-I` bayrağının `PYTHONUTF8` / `PYTHONDONTWRITEBYTECODE` yok sayması | Tüm Python giriş noktalarında `-I -B -X utf8` CLI bayrakları zorunlu kılındı; env değişkenlerine güvenilmemesi açıklandı. | Tek dosya ve `pytest` bootstrap çağrıları daima `[python_exe, "-I", "-B", "-X", "utf8", ...]` kullanır. | `-I` (`-E` içerir) altında codepage hatalarını ve salt-okunur/workspace dizininde `.pyc` yazma girişimlerini önler. | Real Win: `sys.flags.utf8_mode == 1`, `sys.dont_write_bytecode is True` ve `__pycache__` oluşmaması. |
| **`N-B3-02`** | `PYTEST_DISABLE_PLUGIN_AUTOLOAD` tasarım çelişkisi | `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` `build_appcontainer_env` yerleşik sabiti ve `_pytest_bootstrap.py` garantisi yapıldı; `extra_env` içinde yasak bırakıldı. | Akış diyagramı ve `5.2.H` uyumlu hale getirildi (`extra_env` üzerinden geçiş kaldırıldı). | İç çağırıcının `AppContainerAclError`'a takılmasını önlerken `extra_env` bypass'ını kapalı tutar. | Unit: `build_appcontainer_env(ws)["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"` ve `extra_env` override reddi. |
| **`N-B3-03`** | Ani çökmede `runtime_dir` yetim ACE birikimi | `prune_orphaned_runtime_aces` tasarlandı: yalnız yönetilen `allowed_runtime_root`, özel kilit + aktif profil/runtime lease kontrolü + fail-closed. | Yalnız HKCU `Mappings`'te ve aktif lease'lerde olmayan ölü `S-1-15-2-*` ACE'leri kaldırılır; kullanıcı/`SYSTEM`/aktif ACE'lere dokunulmaz. | Crash sonrası NTFS 64 KB DACL tükenmesini önler; başarısızlıkta güvensiz ACL gevşetmesine düşmez. | Unit + Real Win: aktif lease koruması, ölü `S-1-15-2-*` temizliği ve DACL hatasında fail-closed `AppContainerAclError`. |
| **`N-B3-04`** | `-p no:cacheprovider` + `-o cache_dir` uyarısı ve eksik `<ws>` | `-o cache_dir=...` kaldırıldı; `pytest.main([...])` listesine açık konumsal `str(ws)` hedefi eklendi. | Kesin `pytest.main` argüman listesi `-c`, `--rootdir`, `-o addopts=`, `-p no:cacheprovider`, `--import-mode=importlib`, `-q`, `--tb=short`, `str(ws)` olarak sabitlendi. | `PytestConfigWarning` üretmesini ve yanlış dizin hedeflenmesini önler. | Integration + Real Win: çıktıda `PytestConfigWarning` sıfır ve doğru `<ws>` testleri koşulur. |
| **`N-B3-05`** | `--import-mode=prepend` koleksiyon gölgelemesi | `--import-mode=importlib` zorunlu kılındı; tek başına tam güvenlik sınırı olmadığı açıkça belgelendi. | `pytest.main` `--import-mode=importlib` + runner ön-yüklemesi + `sys.path.append` + AST/AppContainer/Job Object birlikte uygulanır. | Koleksiyon sırasında workspace'in `sys.path[0]` başına konarak trusted modülleri gölgelemesini azaltır. | Integration + Real Win: sahte `pygments.py`/`json.py` gölgeleme yapamaz. |

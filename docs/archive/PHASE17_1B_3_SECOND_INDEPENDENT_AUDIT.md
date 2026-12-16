# PHASE 17.1B-3 — Second Independent Design Audit

**Proje:** `M:\LocalAI\agent_system`  
**Branch:** `phase17.1-job-object`  
**Temel Checkpoint Commit:** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194` (`7a0f10b feat(sandbox): complete Phase 17.1 Windows Job Object and AppContainer process isolation`)  
**Denetlenen Tasarım:** `PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md` (Rev 2)  
**Önceki Denetim Referansı:** `PHASE17_1B_3_INDEPENDENT_SECURITY_AUDIT.md`  
**Tarih:** `2026-12-01`  
**Denetim Türü:** Tamamen salt-okunur (READ-ONLY) ikinci bağımsız güvenlik ve mimari denetimi *(hiçbir Python, test, config veya mevcut rapor dosyasına dokunulmamış; paket kurulmamış, runtime indirilmemiş, stage/commit/push yapılmamıştır)*.

---

## 1. Executive Summary & Nihai Karar

### Nihai Karar: **`CONDITIONAL GO`**

Revize edilmiş tasarım (`PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md` Rev 2) önceki bağımsız denetimdeki **`F-B3-01 .. F-B3-09`** bulgularının tamamını (**`9/9`**) tasarım düzeyinde teknik olarak doğru ve Windows 11 Home'da uygulanabilir biçimde ele almıştır (`0 Critical`, `0 High` açık tasarım hatası kalmıştır).

Buna karşın bu ikinci bağımsız inceleme sırasında tasarım ve gerçek Python/pytest/Windows davranışları çapraz sorgulandığında **5 yeni uygulama-düzeyi bulgu (`3 Medium`, `2 Low`: `N-B3-01 .. N-B3-05`)** tespit edilmiştir:
1. **`N-B3-01` [MEDIUM]:** `python.exe -I` (`Isolated Mode`) otomatik olarak `-E` içerdiğinden, `build_appcontainer_env` ile verilen `PYTHONUTF8=1` ve `PYTHONDONTWRITEBYTECODE=1` ortam değişkenleri Python tarafından yok sayılır; `-I -B -X utf8` CLI bayrakları verilmezse `__pycache__` yazma girişimi veya cp1254/encoding sapması yaşanabilir.
2. **`N-B3-02` [MEDIUM]:** Rev 2 akış diyagramında (`satır 146`) `run_in_appcontainer_job(..., extra_env={"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})` geçirilirken, Bölüm `5.2.H` (`satır 257`) `PYTEST_DISABLE_PLUGIN_AUTOLOAD` anahtarının `extra_env` üzerinden verilmesini `AppContainerAclError` ile yasaklamaktadır (tasarım içi doğrudan çelişki).
3. **`N-B3-03` [MEDIUM]:** Per-run profil SID'ine `runtime_dir` üzerinde `RX` ACE eklenip `finally`'de geri alınması normal akışta temizdir; ancak konak süreç çökmesi/elektrik kesintisi/kill durumunda `runtime_dir` DACL'ında yetim `S-1-15-2-*` ACE kayıtları birikerek uzun vadede NTFS 64 KB DACL sınırına yaklaşabilir — özel kilit altında yetim ACE temizleyici (`prune_orphaned_runtime_aces`) eklenmelidir.
4. **`N-B3-04` [LOW — Canlı Doğrulandı]:** `pytest 9.2.0` üzerinde `-p no:cacheprovider` ile `-o cache_dir=...` birlikte geçildiğinde `PytestConfigWarning: Unknown config option: cache_dir` üretir; ayrıca tasarım diyagramında (`satır 250`) `pytest.main([...])` içinde hedef `<ws>` konumsal argümanı eksiktir.
5. **`N-B3-05` [LOW]:** `pytest` varsayılan `--import-mode=prepend` modunda toplama (collection) sırasında test klasörlerini **`sys.path[0]` başına** ekler! Bu durum bootstrap'ta `sys.path.append` yapılmasına rağmen workspace modül gölgeleme riskini yeniden açabilir; `--import-mode=importlib` (veya bootstrap ön-yüklemesi) değerlendirilmelidir.

Bu 5 sınırlı düzeltme (`N-B3-01 .. N-B3-05`) ve çevrimdışı artifact kaynağı netleştirilerek **3A kodlamasına geçmek için `CONDITIONAL GO`** verilir (`NO-GO` gerektirecek temel mimari kusur yoktur).

---

## 2. Git Güvenlik Kontrolü

- **Başlangıç (`git status --short`, `git branch --show-current`, `git rev-parse HEAD`):**
  - Branch: `phase17.1-job-object`
  - HEAD: `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`
  - Status: `?? PHASE17_1B_3_INDEPENDENT_SECURITY_AUDIT.md`, `?? PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md`
- **Bitiş (`git status --short`, `git branch --show-current`, `git rev-parse HEAD`):**
  - Branch: `phase17.1-job-object`
  - HEAD: `7a0f10b4e09c77a277c489ec2e99f5074fcc8194` (değişmedi)
  - Status: yalnızca `PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md`, `PHASE17_1B_3_INDEPENDENT_SECURITY_AUDIT.md` ve yeni `PHASE17_1B_3_SECOND_INDEPENDENT_AUDIT.md` untracked; sıfır takip edilen dosya değişikliği.

---

## 3. Önceki 9 Bulgunun (`F-B3-01` .. `F-B3-09`) Bağımsız Yeniden Denetimi

| ID | Önceki Sorun | Tasarımdaki Çözüm | Teknik Doğruluk | Win 11 Home Uygulanabilirlik | Yan Etki / Yeni Risk | Gerçek Kodda Doğrulama Testi |
|---|---|---|---|---|---|---|
| **`F-B3-01`** | `pytest 9.2.0` zorunlu bağımlılığı `pygments>=2.15` eksikti. | `pytest==9.2.0`, `pygments==2.21.0`, `pluggy==1.7.0`, `packaging==26.4`, `iniconfig==2.3.1`, `colorama==0.4.6` sabit 6-wheel kapanışı tanımlandı (`satır 160-171`). | **Doğru.** Konak `.venv`'de `importlib.metadata` ile doğrulanan kapanış Python 3.13 Windows'ta eksiksizdir (`exceptiongroup`/`tomli` 3.13'te gerekmez). | **Evet.** Tüm 6 paket pure-Python'dır (C derleyicisi gerektirmez). | Hayır; ancak offline wheel artifact kaynağı 3A'da sağlanmalıdır. | Unit (eksik/değişmiş `pygments` wheel -> fail-closed) + Real Win (`python.exe -I` ile `pytest` koşusu). |
| **`F-B3-02`** | Embeddable CPython 3.13'te olmayan `DLLs\` alt dizini varsayılıyordu. | `DLLs\` kaldırıldı; düz kök (`.`), `python313.zip`, `Lib\site-packages`, `bootstrap\` ve `#import site` kapalı `python313._pth` tanımlandı (`satır 173-188`). | **Doğru.** CPython Windows embeddable yapısıyla uyumludur. | **Evet.** Tek klasörde `.pyd` + DLL çözünürlüğü sağlar. | Hayır; yalnız `_sandbox_runner.py` içinde `-B -X utf8` gerekir (`N-B3-01`). | Real Win: düz embeddable yapısında `DLLs\` olmadan stdlib + `pytest` modül yükleme testi. |
| **`F-B3-03`** | `runtime_manifest.json` trust root sabitlenmemişti (self-signed döngüsü). | Kod içi sabit `PINNED_RUNTIME_MANIFEST_SHA256` (`hmac.compare_digest`), tüm dosya boyutu/SHA-256 + `strict=True` ekstra dosya reddi + reparse taraması tanımlandı (`satır 190-200`). | **Doğru.** Sıfır ek PKI bağımlılığıyla disk-manifest manipülasyonunu yakalar. | **Evet** (standart kullanıcıda konak-tarafı milisaniyelik TOCTOU sınırı açık kabul edildi). | `bootstrap\` dosyalarındaki her geliştirme değişikliğinde `PINNED_RUNTIME_MANIFEST_SHA256` güncellenmelidir. | Unit (`manifest` + dosya birlikte değiştirilse bile ret) + Real Win (konaktan müdahale -> `RuntimeIntegrityError`). |
| **`F-B3-04`** | `pyproject.toml`/`pytest.ini`/`setup.cfg`/`tox.ini` config injection riski vardı. | `.toml`/`.ini`/`.cfg` sandbox kopyasından çıkarıldı + `-c bootstrap\sandbox_pytest.ini`, `--rootdir`, `-o addopts=`, `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` kondu (`satır 202-215`). | **Büyük ölçüde doğru.** Config keşfini durdurur; ancak `cache_dir` uyarısı (`N-B3-04`) ve `--import-mode` (`N-B3-05`) düzeltilmelidir. | **Evet.** | `-p no:cacheprovider` + `-o cache_dir` uyarısı ve `--import-mode=prepend` etkisi (`N-B3-04`, `N-B3-05`). | Integration + Real Win: zararlı `pyproject.toml`/`pytest.ini`/`setup.cfg`/`tox.ini` (`addopts`, `pythonpath`) yoksayılır. |
| **`F-B3-05`** | Geçersiz cross-profile SID fikri & `_FORBIDDEN_WELL_KNOWN_SIDS` çelişkisi vardı. | İkisi de kaldırıldı; yalnız aktif per-run profil SID'ine `0x001200A9` (`RX`) veren `grant_runtime_readonly_acl` / `revoke_runtime_readonly_acl` tanımlandı (`satır 217-227`). | **Doğru.** Windows token/SID ve `_FORBIDDEN_WELL_KNOWN_SIDS` ile %100 uyumludur. | **Evet.** Ancak ACL yayılım gecikmesi ve çökme sonrası yetim ACE temizliği (`N-B3-03`) izlenmelidir. | Crash sonrası `runtime_dir` DACL'ında yetim SID birikimi (`N-B3-03`). | Unit (`S-1-15-2-1` reddi, `0x001200A9`) + Real Win (imaj çalışır, yazma `WinError 5`, normal çıkışta SID temiz). |
| **`F-B3-06`** | `os.replace` mevcut Windows dizin hatası & `msvcrt.locking` kısıtı vardı. | İçerik-adresli var olmayan hedefe `os.replace`, `active_runtime.json` dosyası için `os.replace`, `LockFileEx(SH/EX)` + `_ACTIVE_RUNTIME_LEASES` + crash recovery tanımlandı (`satır 229-242`). | **Doğru.** Windows dizin/dosya ve okuyucu-yazıcı semantiğine uygundur. | **Evet.** | `LockFileEx` ctypes bağlaması dikkatli handle temizliği ister (deadlock/leak testi gerekir). | Unit + Concurrency + Real Win (`LockFileEx`, `.staging_*` kurtarma, aktif lease varken `prune` engeli). |
| **`F-B3-07`** | `_sandbox_runner.py` yazılabilir workspace'e yazılmaktaydı. | `_sandbox_runner.py`, `_pytest_bootstrap.py` ve `sandbox_pytest.ini` `<runtime_dir>\bootstrap\` altına (`RX` + manifest kapsamına) taşındı (`satır 244-252`). | **Doğru.** Aday kodun runner dosyasını değiştirmesini engeller. | **Evet.** | Akış diyagramı ve Env bölümü arasındaki `PYTEST_DISABLE_PLUGIN_AUTOLOAD` çelişkisi (`N-B3-02`). | Real Win: aday kodun `sys.argv[0]` / bootstrap dosyasına yazma girişimi `WinError 5` alır. |
| **`F-B3-08`** | `build_appcontainer_env` `PYTHON*`/`PYTEST_*` koruması taşımıyordu. | `PYTHON*` ve `PYTEST_PLUGINS`/`PYTEST_ADDOPTS`/`PYTEST_DEBUG`/`PYTEST_DISABLE_PLUGIN_AUTOLOAD` case-insensitive yasak listesine eklendi (`satır 254-260`). | **Mantık doğru**, ancak `satır 146` ile `satır 257` çelişiyor (`N-B3-02`). | **Evet.** | İç orchestrator `extra_env={"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}` geçirirse kendi kendini bloklar (`N-B3-02`). | Unit: mixed-case `pythonpath`, `Pytest_Plugins`, `PYTEST_ADDOPTS` reddi; orchestrator default `1`. |
| **`F-B3-09`** | Test planında manifest, 4 config, konak-dışı değişim, AppContainer handle testleri eksikti. | Bölüm 8 (`satır 296-323`) 19 test senaryosuyla Unit / Integration / Real Windows olarak genişletildi. | **Doğru.** | **Evet.** | Mock != gerçek Windows izolasyonu uyarısı doğru korunmuş. | Bölüm 8 Grup A (#1–8), Grup B (#9–10), Grup C (#11–19). |

**Önceki Bulgu Kapanma Özeti:** `F-B3-01 .. F-B3-09` bulgularının **9/9'u tasarım düzeyinde kapatılmıştır** (kod düzeyinde henüz uygulanmamıştır).

---

## 4. Altı Konuda Derinlemesine Teknik İnceleme

### A. CPython 3.13.15 Embeddable (`Satır 125-134, 160-188`)
- Resmî embeddable zip yapısı (`python.exe`, `python313.dll`, `*.pyd` ve yardımcı DLL'ler kökte, `python313.zip` stdlib, `python313._pth`) tasarımda doğru modellenmiştir.
- `python313._pth` içine yalnız `python313.zip`, `.`, `Lib\site-packages` yazılıp `#import site` kapalı tutulduğunda Python `site.py`'yi çalıştırmaz ve kayıt defteri/`PYTHONPATH` okumaz; `pytest` + 5 pure-Python bağımlılığı (`pygments` dahil) bu yapıda yüklenebilir.
- **Yeni Tespit (`N-B3-01`):** Tasarım, `build_appcontainer_env` üzerinden `PYTHONUTF8=1` ve `PYTHONDONTWRITEBYTECODE=1` ayarlanmasına güvenmekte (`satır 258`), aynı anda `python.exe -I` ile başlatmaktadır (`satır 147-148`). CPython'da `-I`, `-E` bayrağını içerir; `-E` tüm `PYTHON*` ortam değişkenlerini (dahil `PYTHONUTF8` ve `PYTHONDONTWRITEBYTECODE`) yok sayar! Çözüm için CLI'da açıkça **`python.exe -I -B -X utf8`** kullanılmalıdır.

### B. Manifest Trust Root (`Satır 190-200`)
- `PINNED_RUNTIME_MANIFEST_SHA256`'nın güvenilen kod içinde sabitlenmesi self-signed döngüyü kırar; diskteki dosya hash'leriyle birlikte ekstra dosya yasağı (`strict=True`) gizli `.pth` / `sitecustomize.py` bırakılmasını da durdurur.
- Non-admin Windows 11 Home'da verify-to-execute TOCTOU penceresi işletim sistemi kullanıcı sahipliği sınırıyla dürüstçe belgelenmiştir (`satır 198, 347`); AppContainer içi süreçler `RX` ACL nedeniyle hiçbir zaman yazamaz.

### C. Pytest Config İzolasyonu (`Satır 202-215`)
- `.toml`/`.ini`/`.cfg` dosyalarının sandbox'a hiç kopyalanmaması + `-c <runtime_dir>\bootstrap\sandbox_pytest.ini` + `--rootdir=<ws>` + `-o addopts=` + `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` yaklaşımı `addopts` / `pythonpath` / plugin kaçışını önler.
- **Yeni Tespitler (`N-B3-04`, `N-B3-05`):**
  - Konak `.venv`'deki `pytest 9.2.0` üzerinde çalıştırılan canlı doğrulamada `-p no:cacheprovider` + `-o cache_dir=...` kombinasyonunun **`PytestConfigWarning: Unknown config option: cache_dir`** ürettiği görülmüştür (`PYTEST_RC= 5`); `no:cacheprovider` aktifken `cache_dir` seçeneği kayıtlı değildir (ya yalnızca `-p no:cacheprovider` kullanılmalı ya da ikisi birlikte gerekiyorsa `cache_dir` çıkarılmalıdır).
  - Ayrıca `pytest` varsayılan `--import-mode=prepend` modu toplama sırasında workspace kökünü `sys.path[0]` başına koyabilir; `--import-mode=importlib` kullanımı (ve bootstrap'ın koruma sırası) bu yüzeyi kapatır.

### D. AppContainer ACL (`Satır 217-227`)
- Per-run profil SID'ine `0x001200A9` (`RX`) verilmesi ve `_FORBIDDEN_WELL_KNOWN_SIDS` yasağının korunması Windows SID semantiğine tamamen uygundur.
- Üst dizin (`%LOCALAPPDATA%`) ACL gerektirmeden çalışma `SeChangeNotifyPrivilege` varsayımına dayanır ve Bölüm 8'de gerçek Windows testine bağlanmıştır.
- **Yeni Tespit (`N-B3-03`):** Bir doğrulama koşusu `finally` blokuna ulaşamadan (ör. konak süreç `SIGKILL`/Taskkill/ani kesinti) sonlanırsa, o koşunun tekil `S-1-15-2-*` ACE kaydı `runtime_dir` DACL'ında kalır. Yüzlerce testten sonra DACL şişmesi / NTFS 64 KB ACE sınırı oluşabilir; `grant_runtime_readonly_acl` veya staging bakım adımı aktif lease dışındaki yetim `S-1-15-2-*` ACE'lerini temizleyebilmelidir.

### E. Runtime Staging ve Lifecycle (`Satır 229-242, 267-273`)
- İçerik-adresli benzersiz hedef dizin (`py313-3.13.15-<hash12>`), Windows'ta hedef mevcut değilken güvenli `os.replace`, `active_runtime.json` için atomik dosya `os.replace`, `LockFileEx(SH/EX)` + `_ACTIVE_RUNTIME_LEASES` refcount ve 4 crash-recovery senaryosu tutarlıdır.

### F. Bootstrap Güvenliği (`Satır 244-252`)
- `_sandbox_runner.py` ve `_pytest_bootstrap.py`'nin `<runtime_dir>\bootstrap\` (`RX` + manifest) içine taşınması önemli bir güvenlik kazanımıdır.
- **Yeni Tespit (`N-B3-02`):** Tasarımın akış diyagramı (`satır 146`) `run_in_appcontainer_job(..., extra_env={"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"})` çağrısı gösterirken, Bölüm `5.2.H` (`satır 257`) `PYTEST_DISABLE_PLUGIN_AUTOLOAD`'ı `extra_env` üzerinden yasaklamaktadır! Çözüm: `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` `build_appcontainer_env` içine yerleşik sabit varsayılan (veya açık `disable_pytest_plugin_autoload: bool = True` parametresi) olarak yerleştirilmeli, key `extra_env` içinde yasak kalmalıdır.

---

## 5. Yeni Bulgular (`N-B3-01` .. `N-B3-05`)

### `N-B3-01` — `-I` Bayrağının `PYTHONUTF8=1` ve `PYTHONDONTWRITEBYTECODE=1` Değişkenlerini Etkisiz Bırakması
- **Severity:** **MEDIUM**
- **Konum:** [PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L147-L148), [L258](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L258)
- **Teknik Neden:** CPython'da `-I` otomatik `-E` içerdiği için `env` bloğundaki `PYTHONUTF8=1` ve `PYTHONDONTWRITEBYTECODE=1` yok sayılır.
- **Etki:** Windows Türkçe/lokal codepage (`cp1254`) üzerinde UTF-8 dosya okuma hataları veya salt-okunur/workspace dizinlerinde `.pyc` yazma denemeleri oluşabilir.
- **Minimal Çözüm:** Tüm sandbox Python çağrılarında `-I -B -X utf8` CLI bayraklarını zorunlu tutmak.
- **Gereken Test:** Real Windows Security Test — Türkçe Unicode karakterli test dosyası + çalışma sonrası `__pycache__` oluşmadığının ve `sys.flags.utf8_mode == 1`, `sys.dont_write_bytecode is True` olduğunun doğrulanması.

### `N-B3-02` — `PYTEST_DISABLE_PLUGIN_AUTOLOAD` Üzerinde Tasarım İçi Çelişki
- **Severity:** **MEDIUM**
- **Konum:** [PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L146), [L257-L258](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L257-L258)
- **Teknik Neden:** Akış diyagramı `extra_env={"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}` geçerken Bölüm `5.2.H` aynı anahtarın `extra_env` içinde override edilmesini `AppContainerAclError` ile yasaklar.
- **Etki:** Tasarım olduğu gibi kodlanırsa tüm `pytest` çağrıları `AppContainerAclError` fırlatır.
- **Minimal Çözüm:** `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` değerini `build_appcontainer_env` sabit varsayılanlarına koyup `extra_env` içinde bu anahtarı yasak bırakmak (veya `_pytest_bootstrap.py` içinde `pytest.main` öncesi `os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"` garantilemek).
- **Gereken Test:** Unit + Integration — `build_appcontainer_env` varsayılanının `"1"` içerdiği ve `extra_env={"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "0"}` değerini reddettiği.

### `N-B3-03` — Ani Süreç Çökmesinde `runtime_dir` Üzerinde Yetim Per-Run ACE Birikimi
- **Severity:** **MEDIUM**
- **Konum:** [PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L220-L225)
- **Teknik Neden:** Her doğrulamada tekil profil SID'ine `runtime_dir` DACL'ı eklenip `finally`'de çıkarılır; ancak konak Python süreci ani öldürülürse (`finally` çalışmazsa) `S-1-15-2-*` ACE kaydı kalıcı olur ve birikir (NTFS DACL maksimum 64 KB).
- **Etki:** Uzun süreli/çökmeli çalışmalarda `SetNamedSecurityInfoW` başarısızlığı veya tüm AppContainer doğrulamalarının kilitlenmesi.
- **Minimal Çözüm:** Özel staging/bakım kilidi (`LockFileEx(LOCKFILE_EXCLUSIVE_LOCK)`) altında, aktif profil lease'i bulunmayan kalıntı `S-1-15-2-*` ACE'lerini (yalnızca bu modülün eklediği per-run profil SID'lerini; kullanıcı/SYSTEM/Administrators hariç) temizleyen `prune_orphaned_runtime_aces` yardımcısını 3B'de eklemek.
- **Gereken Test:** Unit + Real Windows Test — manuel bırakılmış sahte `S-1-15-2-999-888-777` ACE'inin aktif işlem yokken temizlendiği ve mevcut kullanıcı/SYSTEM ACE'lerinin korunduğu.

### `N-B3-04` — `-p no:cacheprovider` + `-o cache_dir=...` Uyarısı ve Eksik Hedef Argümanı (`Canlı Doğrulandı`)
- **Severity:** **LOW**
- **Konum:** [PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L149), [L210-L211](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L210-L211), [L250](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L250)
- **Teknik Neden:** Konak `pytest 9.2.0`'da canlı çalıştırıldığında `-p no:cacheprovider` ile `-o cache_dir=...` birlikte verilirse `PytestConfigWarning: Unknown config option: cache_dir` üretir (`-W error` kullanan projelerde testi kırar). Ayrıca `satır 250`'de `pytest.main([...])` listesinde konumsal `<ws>` argümanı yazılmamıştır.
- **Etki:** Beklenmeyen config uyarısı veya yanlış dizin taraması.
- **Minimal Çözüm:** `cacheprovider` tamamen kapatılacaksa `-o cache_dir=...` kaldırılıp yalnız `-p no:cacheprovider` (veya cache isteniyorsa yalnız `-o cache_dir=<sandbox_dir>\.sandbox_pytest_cache`) geçilmeli ve `str(ws)` konumsal hedef olarak listeye eklenmelidir.
- **Gereken Test:** Integration — `pytest.main` çıktısında `PytestConfigWarning` bulunmaması.

### `N-B3-05` — Pytest `--import-mode=prepend` Koleksiyon Gölgeleme Yüzeyi
- **Severity:** **LOW**
- **Konum:** [PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md](file:///M:/LocalAI/agent_system/PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md#L250)
- **Teknik Neden:** `pytest` varsayılan olarak `--import-mode=prepend` kullanır ve test dosyalarını toplarken test klasörünün üst dizinini `sys.path[0]` başına yerleştirebilir; bu da geç ithal edilen modüllerde `sys.path.append` korumasını zayıflatır.
- **Etki:** Toplama sonrası dinamik içe aktarılan alt modüllerde potansiyel gölgeleme penceresi.
- **Minimal Çözüm:** `--import-mode=importlib` (veya bootstrap içinde kritik stdlib/`pytest` ön-yüklemesinden sonra geçici sys.path append) kullanıp proje test uyumluluğunu test etmek.
- **Gereken Test:** Integration + Real Windows — workspace içinde geç import edilen sahte `pygments.py`/`colorama.py`/`json.py` dosyasının gölgeleme yapamadığı.

---

## 6. Tasarımda Çözüldüğü Söylenen Ancak Gerçek Windows Testi Gerektiren Konular

Aşağıdaki mekanizmalar kâğıt üzerinde/tasarımda çözülmüş görünmekle birlikte **mock testlerle kanıtlanamaz** ve yalnız 3A/3B/3C gerçek Windows 11 Home testleriyle doğrulanmalıdır:

1. **Embeddable CPython 3.13.15 + 6-Wheel `pytest 9.2.0` Uyumluluğu:** Düz kökten `DLLs\` olmadan tüm stdlib, `_socket`/`_ctypes` yokluğu içinde `pytest`, `pygments`, `pluggy`, `packaging`, `iniconfig`, `colorama` yüklenmesi ve gerçek çalışma.
2. **`SeChangeNotifyPrivilege` Üzerinden Üst Dizin ACL'siz Erişim:** `%LOCALAPPDATA%` köküne hiç dokunmadan yalnız `<runtime_dir>` üzerine verilen `0x001200A9` (`RX`) ACE ile AppContainer sürecinin `python.exe`'yi başlatabildiği.
3. **Per-Run `0x001200A9` ACL Yayılım Hızı & Kesin Yazma Engeli:** ~300+ dosya üzerinde `grant_runtime_readonly_acl` / `revoke_runtime_readonly_acl` gecikmesinin kabul edilebilirliği ve AppContainer içinden `python.exe` / `bootstrap` dosyalarına yazmanın `WinError 5` alması.
4. **Windows `LockFileEx` Paylaşılan/Özel Kilit Davranışı:** Çoklu thread/süreç altında `LOCKFILE_FAIL_IMMEDIATELY` / `SHARED` / `EXCLUSIVE` davranışının sızıntısız çalışması.
5. **`-I -B -X utf8` + `python313._pth` + `--import-mode=importlib`:** Gerçek `python.exe` altında `PYTHONPATH`, `.pth`, `sitecustomize.py`, `usercustomize.py`, `vcruntime140.dll` hijacking ve module shadowing'in fiilen başarısız olması.
6. **Workspace `pyproject.toml`/`pytest.ini`/`setup.cfg`/`tox.ini` Nötralizasyonu:** Gerçek `pytest` altında zararlı `addopts`/`pythonpath` direktiflerinin tamamen yoksayılması.
7. **`mklink /J` Reparse Point & `run_in_appcontainer_job` Handle Inheritance:** Gerçek NTFS junction'ların `runtime_dir` ve `cwd`'de engellenmesi ve `run_in_appcontainer_job` altında açık dosya/socket handle sızıntısı olmaması.

---

## 7. Nihai Değerlendirme ve 3A İçin Zorunlu Koşullar

### Karar: **`CONDITIONAL GO`**

Temel mimari ve Rev 2 tasarım düzeltmeleri (`F-B3-01..F-B3-09`) sağlamdır; yeni bir yeniden tasarıma (`NO-GO`) gerek yoktur. **Adım 17.1B-3A uygulamasına aşağıdaki 5 zorunlu koşulla geçilebilir:**

1. **CLI bayrakları (`N-B3-01`):** Tüm staged `python.exe` çağrıları `-I -B -X utf8` ile yapılmalıdır (`-I` env değişkenlerini kapattığı için).
2. **`PYTEST_DISABLE_PLUGIN_AUTOLOAD` (`N-B3-02`):** `extra_env` üzerinden yasaklı bırakılıp `build_appcontainer_env` varsayılanlarına / `_pytest_bootstrap.py` içine sabitlenmelidir.
3. **Pytest argümanları (`N-B3-04`, `N-B3-05`):** `-p no:cacheprovider` ile `-o cache_dir=...` birlikte verilmemeli, hedef `<ws>` konumsal olarak eklenmeli ve `--import-mode=importlib` tercih edilmelidir.
4. **Yetim ACE temizliği (`N-B3-03`):** Çökme sonrası `runtime_dir` DACL'ında kalabilecek yetim `S-1-15-2-*` ACE kayıtları için bakım temizleyici eklenmelidir.
5. **Çevrimdışı artifact kaynağı:** Resmî `python-3.13.15-embed-amd64.zip` + 6 pinned wheel'in sağlanacağı yerel bundle/önbellek yolu `3A` başlangıcında tanımlanmalıdır.

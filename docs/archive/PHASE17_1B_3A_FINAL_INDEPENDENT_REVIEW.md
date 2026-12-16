# Phase 17.1B-3A — İyileştirme Sonrası Bağımsız Güvenlik Doğrulaması

**Tarih:** 2026-12-02  
**Depo:** `M:\LocalAI\agent_system`  
**Branch:** `phase17.1-job-object`  
**HEAD:** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`  
**Kapsam:** Salt-okunur (READ-ONLY) iyileştirme sonrası bağımsız güvenlik doğrulaması  
**İncelenen Dosyalar:**
- `runtime_staging.py` (`1486` satır)
- `tests/test_phase17_1_runtime_staging.py` (`1020` satır)
- `PHASE17_1B_3A_INDEPENDENT_CODE_AUDIT.md`
- `PHASE17_1B_3A_REMEDIATION_REPORT.md`
- `PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md`
- `PHASE17_1B_3_FINAL_GO_GATE_REVIEW.md`

---

## 1. Yönetici Özeti ve Bağımsız Değerlendirme Yaklaşımı

Bu inceleme, `PHASE17_1B_3A_REMEDIATION_REPORT.md` içindeki **`GO`** kararını otomatik olarak kabul etmeden, `runtime_staging.py` ve `tests/test_phase17_1_runtime_staging.py` kaynak kodlarını ilk denetim bulgularıyla (`AUD-3A-01` .. `AUD-3A-10`) ve tasarım belgeleriyle doğrudan karşılaştırarak yapılmıştır.

**Bağımsız Bulgularımız:**
- Önceki denetimdeki **2 HIGH (`AUD-3A-01`, `AUD-3A-02`)** ve **4 MEDIUM (`AUD-3A-03`–`AUD-3A-06`)** güvenlik açığı, kaynak kodda hedefli biçimde **kapatılmıştır**.
- **3 LOW (`AUD-3A-07`–`AUD-3A-09`)** ve **2 gerçek Windows test kapsamı (`AUD-3A-10`: çoklu OS süreci `LockFileEx` + gerçek NTFS junction `mklink /J`)** doğrulanmıştır.
- Buna karşılık bağımsız incelemede **3 düşük önemde artakalan teknik gözlem (`VER-3A-01`, `VER-3A-02`, `VER-3A-03`)** ve **1 üretim yürütme kapısı boşluğu (`VER-3A-04` — gerçek CPython 3.13.15 artifact pinleme/yürütme eksikliği)** tespit edilmiştir.

**Nihai Bağımsız Karar:** **`CONDITIONAL GO`** *(3A-Core çekirdek kodu CRITICAL/HIGH/MEDIUM açıklardan arındırılmıştır ve **3B kodlamasına** geçilebilir; ancak `VER-3A-01`–`VER-3A-03` sertleştirmeleri, 3B ACL eşzamanlılık/yetim ACE koşulları ve gerçek CPython 3.13.15 artifact doğrulaması tamamlanmadan **3B/3C üretim geçişi onaylanmamıştır**).*

---

## 2. Önceki Denetim Bulgularının Kaynak Kod Üzerinden Doğrulanması

| Önceki Bulgu | Önceki Önem | Doğrulanan Güncel Kod Konumu | İnceleme Kararı |
|---|---|---|---|
| `AUD-3A-01` | **HIGH** | `runtime_staging.py:67`, `1146-1170`, `1195-1207`, `1430-1449` | **KAPANDI** *(ek düşük not: `VER-3A-03`)* |
| `AUD-3A-02` | **HIGH** | `runtime_staging.py:515-652`, `1027-1037`, `1248-1274`, `1379-1384`, `1413-1417`, `1464-1468` | **KAPANDI** *(ek düşük not: `VER-3A-01`, `VER-3A-02`)* |
| `AUD-3A-03` | **MEDIUM** | `runtime_staging.py:89-100`, `515-531`, `766-897`, `1320-1336` | **KAPANDI** |
| `AUD-3A-04` | **MEDIUM** | `runtime_staging.py:74-88`, `790-825`, `981-992` | **KAPANDI** |
| `AUD-3A-05` | **MEDIUM** | `runtime_staging.py:1033-1046`, `1070-1073` | **KAPANDI** |
| `AUD-3A-06` | **MEDIUM** | `runtime_staging.py:107-113`, `655-763`, `1304-1305`, `1388-1390`, `1429-1430`, `1472-1473` | **KAPANDI** |
| `AUD-3A-07` | **LOW** | `runtime_staging.py:364-371` | **KAPANDI** *(gerçek pytest çalışması 3B'de doğrulanacak)* |
| `AUD-3A-08` | **LOW** | `runtime_staging.py:743-763` | **KAPANDI** *(hata enjeksiyonu testi yok; düşük gözlemlenebilirlik riski)* |
| `AUD-3A-09` | **LOW** | `runtime_staging.py:966-1017` | **KAPANDI** |
| `AUD-3A-10` | **INFO** | `tests/test_phase17_1_runtime_staging.py:884-1019` | **KISMEN KAPANDI** *(OS kilit + junction geçti; gerçek CPython 3.13.15 `SKIPPED` -> `VER-3A-04`)* |

---

## 3. Zorunlu 10 Doğrulama Başlığının Teknik İncelemesi

### 1) `AUD-3A-01` ve `AUD-3A-02` düzeltmeleri gerçekten güvenli mi?
- **`AUD-3A-01`:** `prune_old_runtimes` (`runtime_staging.py:1429-1438`) içinde `try ... except RuntimeIntegrityError` bloku kaldırılmıştır. `_read_active_runtime_state` (`1146-1169`) `active_runtime.json` yoksa `None` döner; `prune_old_runtimes` ise `cur_state is None` dahil her belirsiz durumda (`1432-1435`) temizliği durdurur ve `RuntimeIntegrityError` yükseltir. `_update_active_runtime_state` (`1195-1207`) de bozuk `active_runtime.json` durumunda `RuntimeIntegrityError` hatasını yukarı taşır ve geçmişi sessizce silmez. **Sonuç: Güvenli.**
- **`AUD-3A-02`:** `stage_runtime` içindeki `os.path.abspath` sonrası ölü `..` kontrolü kaldırılmış; bunun yerine `abspath` **öncesinde** ham string üzerinde `_validate_raw_absolute_path` (`534-578`) ve `_validate_base_dir_input` (`581-598`) çağrıları bağlanmıştır (`1248-1257`, `1027-1031`, `1379-1383`, `1413-1417`, `1464-1468`). Windows'ta `C:\...` biçimli sürücü kökü şart koşularak UNC (`\\server\share`), cihaz öneki (`\\?\`), sürücü-göreli (`C:foo`), kök-göreli (`\foo`), göreceli (`foo/bar`), `..`/`.`, ADS (`:`), ayrılmış adlar ve sondaki nokta/boşluk engellenmiştir. `stage_runtime` ayrıca `eff_artifacts_dir` ile `eff_root` çakışmasını `os.path.commonpath` ile reddeder (`1259-1268`). **Sonuç: Yüksek ve orta riskler kapalı; yalnız varsayılan `LOCALAPPDATA`/`HOME` yollarında `check_ancestors=False` kullanımı (`VER-3A-01`) alt kalem olarak not edilmiştir.**

### 2) `prune_old_runtimes` bozuk veya manipüle edilmiş `active_runtime.json` karşısında hiçbir runtime silmiyor mu?
- **Evet — kesinlikle silmiyor.**
  - `prune_old_runtimes` (`1429-1449`) önce özel `LockFileEx` + `_RUNTIME_STATE_LOCK` alır, hemen ardından `_cleanup_abandoned_staging_artifacts` çağrısından **önce** (`1431`) `_read_active_runtime_state(eff_root)` çalıştırır.
  - Dosya yoksa `None` döner ve `1432-1435` fail-closed `RuntimeIntegrityError` fırlatır.
  - Dosya symlink/junction ise `_assert_not_reparse` (`1150`) reddeder; normal dosya değilse `1151-1152` reddeder; okunamaz/UTF-8 bozuk/JSON bozuk ise `1155-1156` reddeder; anahtar kümesi, `type(schema_version) is not int or != 1`, `_IMAGE_ID_RE` dışındaki `active_image_id`/`previous_image_id` veya geçersiz `manifest_sha256` ise `1157-1168` reddeder.
  - Bu kontrollerden geçemediği sürece `1440`'taki `.staging_*` temizliği de `1442-1449`'daki `py313-*` silme döngüsü de hiç çalışmaz.
  - **Düşük artakalan gözlem (`VER-3A-03`):** `active_runtime.json` sentaks olarak geçerliyse ancak işaret ettiği `active_image_id` disktenden silinmişse (`not (eff_root / active_image_id).is_dir()`), `prune_old_runtimes` mevcut diğer `py313-*` klasörlerini silebilir. Diskteki aktif hedefin varlığını da doğrulamak daha güvenli olacaktır.

### 3) Path validation, junction/reparse point ve TOCTOU riskleri
- **Path validation & Reparse:** `_validate_base_dir_input` (`581-598`) açık verilen kökler için ata zincirindeki mevcut her düğümü (`anchor` → hedef) `_assert_not_reparse` (`481-491`) ile tarar. `_validate_managed_path` (`601-652`) her iki yolu `abspath` öncesi doğrular, `must_exist=True` iken ara bileşenleri `_assert_not_reparse` ile tarar ve ayrıca `abs_root.resolve()` ile `abs_target.resolve()` üzerinde `os.path.commonpath` uygular (`639-650`). `verify_staged_runtime` (`1046`) ve `stage_runtime` (`1349`) tüm alt ağaçta `_assert_subtree_no_reparse` çalıştırır.
- **Kalan düşük boşluklar:**
  - `VER-3A-01`: `get_default_runtime_root()` ve `get_default_artifacts_dir()` içinde `LOCALAPPDATA`/`HOME` yollarına `check_ancestors=False` verilmiştir (`418, 423, 437, 442`); `stage_runtime` `mkdir` (`1293`) öncesi varsayılan `%LOCALAPPDATA%\LocalAI` atasında reparse kontrolü yapmaz (oysa `verify_staged_runtime`/`acquire_runtime_lease` `_validate_managed_path` içinde `check_ancestors=True` çalıştırır).
  - `VER-3A-02`: `_cleanup_abandoned_staging_artifacts` (`1132-1138`) `.staging_*` girişlerini silmeden önce `_assert_not_reparse(entry)` çağırmaz.
- **TOCTOU sınırı (Tasarım sınırı):** `PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md:202` ve `FINAL_GO_GATE_REVIEW.md:131`'de açıklandığı gibi, non-admin Windows 11 Home'da `%LOCALAPPDATA%` dizininin sahibi konak kullanıcıdır. Doğrulama ile `CreateProcessW` arasında konak kullanıcı yetkili başka bir dış sürecin diske müdahale etme penceresi OS kullanıcı sahipliğinin doğal sınırıdır (`LockFileEx` iç host koordinasyonunu sağlar; AppContainer içindeki süreçler ise `RX` ACL nedeniyle yazamaz/reparse oluşturamaz).

### 4) ZIP extraction Windows path ve case-insensitive çakışmaları gerçekten engelliyor mu?
- **Evet.**
  - `_validate_archive_member_path` (`766-837`) `\0` ve tüm `< 0x20` kontrol karakterlerini (`773`), `/` veya `\` başlangıçlı mutlak yolları (`776-778`), `:` sürücü/ADS karakterini (`779-780`), ve dizin üyeleri (`normalized.endswith("/")`) dahil tüm yol parçalarını (`786-788`) `_validate_windows_segment` (`515-531`) üzerinden geçirir. Böylece `.`, `..`, boş parça (`//`), `<>:"|?*`, sondaki boşluk/nokta ve Windows ayrılmış aygıt adları (`CON`, `PRN`, `AUX`, `NUL`, `COM1-9`, `LPT1-9` — uzantılı halleri dahil `stem = seg.split(".", 1)[0].upper()`) reddedilir.
  - `_safe_extract_zip` (`840-897`) `stat.S_ISLNK` sembolik bağlantıları reddeder (`858-862`), `stage_runtime` (`1320-1336`) içinde tüm arşivler boyunca paylaşılan `seen_ci_paths` kümesi ile `unicodedata.normalize("NFC", rel_posix).casefold()` çakışmalarını hem tek arşiv içinde hem arşivler arasında yakalar (`868-874`). Akışta 64 KiB parçalarla okuyarak sıkıştırılmış ZIP bombasında `max_bytes` sınırını aşmadan keser (`884-893`) ve hata anında `staging_dir` tamamen geri alınır (`1361-1363`).

### 5) Wheel ve bootstrap dosya allowlist yaklaşımı
- **`bootstrap/` için katı allowlist (`runtime_staging.py:74-80`, `790-794`, `989-990`):**
  - Arşiv çıkarılırken `embeddable_zip` içinden `bootstrap/` köküne herhangi bir dosya veya dizin yazılması tamamen yasaklanır (`790-794`). Güvenilir bootstrap dosyaları yalnızca kod içi sabitlerden `_write_bootstrap_and_pth` (`900-908`) tarafından yazılır.
  - `_validate_manifest_schema` (`989-990`) `bootstrap/...` altında **yalnızca** `_TRUSTED_BOOTSTRAP_RELPATHS` (`_sandbox_runner.py`, `_pytest_bootstrap.py`, `sandbox_pytest.ini`) kümesine izin verir (tam allowlist).
- **Wheel dosyaları (`runtime_staging.py:83-85`, `800-825`, `983-992`):**
  - Çıkarma aşamasında uzantı/ad engelleme uygulanır: `.pth`, `.exe`, `.dll`, `.pyd`, `.com`, `.bat`, `.cmd`, `.ps1`, `.vbs`, `sitecustomize.py`, `usercustomize.py`, `runtime_manifest.json`, `active_runtime.json`, `runtime.lock` reddedilir.
  - **Kritik güven sınırı:** Tek başına uzantı listesi değil, öncelikle `stage_runtime` başında her bir wheel'in `pinned sha256` özeti (`1285-1290`) ve tüm açılmış ağaç üzerinde tek tek dosya listesi + SHA-256 içeren **`spec.pinned_manifest_sha256` kriptografik allowlist'i** (`1340-1346`, `1053-1115`) belirleyicidir. Embeddable paketin kök dışına (`len(parts) > 1`) `.pyd`/`.dll`/`.exe` yazımı da hem çıkarmada (`822-825`) hem şemada (`991-992`) kapatılmıştır, kök düzeyi `.pyd`/`.dll` ise korunmuştur.

### 6) `expected_image_id` ve runtime directory eşleşmesi
- `verify_staged_runtime` (`1033-1045`, `1070-1073`) şu zinciri uygular:
  1. `expected_image_id = f"py313-{spec.python_version}-{pinned_digest[:12]}"` üretilir (`1033`).
  2. `valid_dir.parent == eff_root` (tek seviye derinlik, `1038-1041`) ve `_IMAGE_ID_RE.match(valid_dir.name)` (`1042-1045`) kontrol edilir.
  3. Manifest ham SHA-256, şema ve kanonik SHA-256 `pinned_digest` ile `hmac.compare_digest` üzerinden doğrulandıktan sonra (`1052-1069`), **`valid_dir.name != expected_image_id`** ise `RuntimeIntegrityError` fırlatılır (`1070-1073`).
- `acquire_runtime_lease` (`1392`) ve `rollback_active_runtime` (`1479`) doğrudan `verify_staged_runtime` çağırdığı için yeniden adlandırılmış veya başka sürüme ait dosyalar içeren klasörler reddedilir.

### 7) `LockFileEx` çoklu süreç testinin gerçek kapsamı
- `test_aud_3a_10_real_windows_multiprocess_lockfileex_and_crash_release` (`tests/test_phase17_1_runtime_staging.py:884-939`) gerçekten ayrı bir `subprocess.Popen` OS süreci başlatır, `acquire_runtime_lease` (`LockFileEx(SHARED)`) edinir, ana süreçte:
  - `prune_old_runtimes` çağrısının `LOCKFILE_FAIL_IMMEDIATELY` ile engellendiğini,
  - `stage_runtime(..., lock_timeout_seconds=0.25)` çağrısının zaman aşımına uğradığını,
  - `os.unlink(rt_root / "runtime.lock")` işleminin `PermissionError` ile engellendiğini (`FILE_SHARE_DELETE` yokluğunu),
  - çocuk süreç `proc.kill()` (`TerminateProcess`) ile öldürüldüğünde Windows çekirdeğinin kilidi bıraktığını ve ardından `prune_old_runtimes`'ın başarıyla temizlik yaptığını doğrular.
- **Test edilmeyen senaryolar (kapsam sınırı):**
  - İki ayrı OS sürecinin aynı anda **`stage_runtime` (`EXCLUSIVE`)** yarışı (birinin staging tamamlayıp ikinci sürecin `final_dir.exists()` dalından doğrulanmış imajı devralması).
  - İki ayrı OS sürecinin eşzamanlı `acquire_runtime_lease` (`SHARED + SHARED`) tutarken birlikte sorunsuz çalışıp ancak ikisi de çıktığında `prune_old_runtimes`'ın açılması.

### 8) Timeout, handle kapanışı ve lock sıralaması
- **Zaman aşımı (`677-741`):** `_RuntimeFileLock.__enter__`, `fail_immediately=False` ve `timeout_seconds is not None` (`DEFAULT_LOCK_TIMEOUT_SECONDS = 30.0`) durumunda `LOCKFILE_FAIL_IMMEDIATELY` + `0.02s` bekleme döngüsüyle `deadline` kontrolü yapar. Yalnızca `ERROR_LOCK_VIOLATION (33)` ve `ERROR_IO_PENDING (997)` geçici çekişme kabul edilir; diğer Win32 hataları derhal tutamaç kapatılarak fırlatılır; süre dolunca tutamaç kapatılıp `RuntimeStagingError("... zaman aşımı ...")` yükselir.
- **Handle kapanışı (`743-763`):** `__enter__` hata yollarında ve `__exit__` içinde `_close_handle_quietly` çağrılır; hem `UnlockFileEx` hem `CloseHandle` dönüş değerleri denetlenir ve falsy dönüşte `_LOGGER.warning` yazılır, `self._handle = None` garantilenir. Not: timeout sırasında `stage_runtime` çağrısında tutulan in-process `_RUNTIME_STATE_LOCK` `with _RuntimeFileLock(...)` **içinde** olduğu için kilit beklenirken `_RUNTIME_STATE_LOCK` tutulmaz.
- **Kilit sıralaması:** Tüm kamusal fonksiyonlarda (`stage_runtime:1304-1305`, `acquire_runtime_lease:1388-1390`, `prune_old_runtimes:1429-1430`, `rollback_active_runtime:1472-1473`) sıra kesinlikle **`_RuntimeFileLock` (dış) → `_RUNTIME_STATE_LOCK` (iç)** biçimindedir; AB-BA deadlock yolu yoktur.

### 9) Testlerin güvenlik iddialarını gerçekten kanıtlayıp kanıtlamadığı
- **Güçlü kanıtlar:** 28 geçen test (sentetik manifest/hash doğrulama, Zip-Slip/ADS/ayrılmış ad/case-collision/ZIP bombası/wheel `.pyd` & `bootstrap/` reddi, `active_runtime.json` eksik/bozuk/kilitli okuma reddi, `abspath` öncesi ham yol kontrolleri, çoklu OS süreci `LockFileEx` + `TerminateProcess` ve gerçek `mklink /J` NTFS junction reddi) kendi mekanik iddialarını sahte mock'lara yaslanmadan fiilen kanıtlamaktadır.
- **Eksik kalan / kanıtlanmamış alanlar:**
  - `rollback_active_runtime` için negatif senaryolar (`previous_image_id is None`, önceki imaj klasörü silinmiş, önceki imajın bir dosyası 1 bayt bozulmuş, `active_runtime.json` bozuk) testlerde yoktur.
  - Çoklu OS sürecinin eşzamanlı `stage_runtime` veya eşzamanlı `SHARED + SHARED` lease testi yoktur.
  - `UnlockFileEx` / `CloseHandle` başarısızlık logu için mock enjeksiyon testi yoktur.
  - Gerçek Windows NTFS junction testi, dosya değil yalnız dizin junction (`mklink /J`) kapsamaktadır (`FILE_ATTRIBUTE_REPARSE_POINT` kontrolü nedeniyle symlink dosyalar da kapsansa da dosya symlink'i ayrıca test edilmemiştir).

### 10) Gerçek CPython runtime doğrulamasının eksikleri
- `PRODUCTION_RUNTIME_SPEC` (`runtime_staging.py:249-304`) içindeki tüm 7 artifact `sha256` alanı ve `pinned_manifest_sha256` halen **`None`** değerindedir.
- `test_aud_3a_10_real_cpython_313_embeddable_integration_when_available` (`tests/test_phase17_1_runtime_staging.py:999-1019`) **`SKIPPED`** durumundadır ve indirme/çalıştırma yapılmamıştır.
- Dolayısıyla aşağıdakiler henüz **fiilen kanıtlanmamıştır**:
  1. Resmî `python-3.13.15-embed-amd64.zip` + 6 pinned wheel'in gerçek SHA-256 değerleriyle staging edilmesi ve `max_extracted_files=2500` / `max_extracted_bytes=80 MiB` sınırlarının gerçek pakete tam yetmesi,
  2. Gerçek embeddable `python.exe -I -B -X utf8` ile `_sandbox_runner.py` ve `_pytest_bootstrap.py`'nin (`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, `-c sandbox_pytest.ini`, `-p no:cacheprovider`, `--import-mode=importlib`) konak `.venv` olmadan çalışıp `PytestConfigWarning` üretmemesi,
  3. `python313._pth` sertleştirmesinin (`#import site`) gerçek CPython 3.13.15 ikilisinde kullanıcı/site `.pth` ve `sitecustomize.py` sızıntısını kapattığı ve `pytest 9.2.0` + `pygments 2.21.0` + `colorama 0.4.6` zincirinin başka eksik modül olmadan çalıştığı.

---

## 4. Bağımsız İncelemede Saptanan Artakalan Bulgular (`VER-3A-01` .. `VER-3A-04`)

### VER-3A-01
- **Dosya ve satır numarası:** `runtime_staging.py:415-424`, `434-443`, `1251`, `1256`, `1293-1294`
- **Önem derecesi:** `LOW`
- **Saldırı senaryosu:** `AGENT_RUNTIME_ROOT` ayarlı değilken `get_default_runtime_root()` ve `get_default_artifacts_dir()`, `LOCALAPPDATA` / `HOME` tabanlı yolları `check_ancestors=False` ile doğrular. Eğer `%LOCALAPPDATA%\LocalAI` önceden bir NTFS junction olarak yerleştirilmişse, `stage_runtime` (`1293`) `eff_root.mkdir(parents=True, exist_ok=True)` çağrısını atasını taramadan çalıştırır; ardından yalnız `eff_root` üzerinde `_assert_not_reparse` yapar (`1294`).
- **Etki:** Varsayılan `%LOCALAPPDATA%\LocalAI` veya `%USERPROFILE%\AppData\Local\LocalAI` ata klasöründe junction varsa `stage_runtime` klasör oluşturma anında hedefi atlayabilir (`verify_staged_runtime` ise `_validate_managed_path:609` içinde `check_ancestors=True` kullandığı için sonraki doğrulamada yakalar).
- **Karar:** 3A-Core için acil engel değil, 3B öncesi `check_ancestors=True` ile kapatılması önerilir (`LOCALAPPDATA` / `HOME` çağrılarında da mevcut ata düğümler taranmalıdır).

### VER-3A-02
- **Dosya ve satır numarası:** `runtime_staging.py:1132-1138` (`_cleanup_abandoned_staging_artifacts`)
- **Önem derecesi:** `LOW`
- **Saldırı senaryosu:** Özel kilit altında `stage_runtime` (`1307`) veya `prune_old_runtimes` (`1440`) çağrıldığında, `_cleanup_abandoned_staging_artifacts` `eff_root` içindeki `.staging_*` girişlerini `_assert_not_reparse(entry)` çağrısı yapmadan doğrudan `_rmtree_force(entry)` (`shutil.rmtree`) ile siler.
- **Etki:** Python 3.13 `shutil.rmtree` reparse point'e girmeden bağlantıyı kaldırsa da, modülün "reparse point tespit edildiğinde fail-closed `RuntimeIntegrityError` ver ve müdahale et" politikasıyla tutarsızdır; `.staging_*` içinde önceden yerleştirilmiş şüpheli bir junction temizlenip gizlenmiş olur.
- **Karar:** `.staging_*` silmeden önce `_assert_not_reparse(entry)` çağrısı eklenerek fail-closed raporlanmalıdır.

### VER-3A-03
- **Dosya ve satır numarası:** `runtime_staging.py:1431-1449` (`prune_old_runtimes`)
- **Önem derecesi:** `LOW`
- **Saldırı senaryosu:** `active_runtime.json` geçerli JSON/şema/`_IMAGE_ID_RE` yapısında olsa bile işaret ettiği `active_image_id` klasörü diskte mevcut değilse (ör. harici müdahale veya tutarsız durum), `prune_old_runtimes` bunu kontrol etmeden `previous_image_id` ve `keep_image_ids` dışındaki diğer `py313-*` imajlarını temizler.
- **Etki:** Tutarsız veya yarı bozuk çalışma root'unda geri kalan yedek/untracked imajların erken temizlenmesi; aktif imajın çalıştırılamaz kalması.
- **Karar:** `prune_old_runtimes`, silme döngüsünden önce `(eff_root / cur_state["active_image_id"]).is_dir()` doğrulaması yapmalı (yoksa fail-closed `RuntimeIntegrityError`) ve bunun için test eklenmelidir.

### VER-3A-04
- **Dosya ve satır numarası:** `runtime_staging.py:249-304` (`PRODUCTION_RUNTIME_SPEC`), `tests/test_phase17_1_runtime_staging.py:999-1019`
- **Önem derecesi:** `INFO` *(Üretim yürütmesi için kapı engeli)*
- **Saldırı senaryosu:** Gerçek CPython 3.13.15 embeddable ZIP + 6 pinned wheel yerel ortamda temin edilip hash'leri pinlenmediği için gerçek Windows CPython yükleyici/stdlib/`pytest` davranışı ve `python313._pth` / `-I -B -X utf8` entegrasyonu henüz runtime'da test edilmemiştir.
- **Etki:** Sentetik testler tüm çekirdek güvenlik kontrollerini geçse de, gerçek CPython ikilisi ve 6 resmi wheel üzerinde yaşanabilecek dosya/limit/bootstrap uyumsuzlukları henüz sınanmamıştır.
- **Karar:** Üretimde kullanımdan ve 3B/3C gerçek yürütme doğrulamasından önce `3A-Artifact` adımında zorunlu olarak tamamlanmalıdır.

---

## 5. Nihai Karar ve 3B'ye Geçiş Koşulları

### Nihai Karar: **`CONDITIONAL GO`**

**Gerekçe:**
Phase 17.1B-3A çekirdek kodu (`runtime_staging.py`) üzerinde önceki denetimde saptanan **HIGH ve MEDIUM güvenlik açıklarının tamamı** gerçek kaynak kod düzeltmeleriyle kapatılmış, çoklu OS süreci `LockFileEx` + ani süreç ölümü ve gerçek `mklink /J` NTFS junction testleri dahil tüm offline ve Phase 17.1 testleri geçmiştir. Bu nedenle **Phase 17.1B-3B geliştirme çalışmasına başlanabilir**. Ancak aşağıdaki koşulların 3B kapanışı ve üretime geçiş öncesinde karşılanması zorunludur:

### 3B'ye Geçiş ve Kapanış İçin Zorunlu Koşullar
1. **3A Artakalan Düşük Sertleştirmelerin Kapatılması (`VER-3A-01`, `VER-3A-02`, `VER-3A-03`):**
   - `get_default_runtime_root()` / `get_default_artifacts_dir()` içindeki varsayılan yollar için de `check_ancestors=True` etkinleştirilmeli.
   - `_cleanup_abandoned_staging_artifacts()` içinde `.staging_*` silmeden önce `_assert_not_reparse(entry)` çağrılmalı.
   - `prune_old_runtimes()` içinde `eff_root / cur_state["active_image_id"]` dizininin diskte gerçekten mevcut olduğu doğrulanmalı; ayrıca `rollback_active_runtime` ve iki-süreçli eşzamanlı `stage_runtime` / `SHARED+SHARED` lease testleri eklenmeli.
2. **GO Gate Kararlarının 3B'ye Eksiksiz Uygulanması (`PHASE17_1B_3_FINAL_GO_GATE_REVIEW.md` Q2–Q6):**
   - `grant_runtime_readonly_acl` ve `revoke_runtime_readonly_acl` çağrıları cross-process DACL read-modify-write yarışına karşı kilit altında (`runtime.lock` veya adanmış `runtime_acl.lock`) serileştirilmeli (`_RuntimeFileLock` → `_RUNTIME_STATE_LOCK` sırası bozulmadan).
   - `prune_orphaned_runtime_aces`, `HKCU\...\AppContainer\Mappings` yerine `LockFileEx(EXCLUSIVE | FAIL_IMMEDIATELY)` + `_ACTIVE_RUNTIME_LEASES == 0` + Win32 `TokenIsAppContainer`/`TokenAppContainerSid` canlı süreç taramasına dayanmalı ve belirsizlikte fail-closed kalmalı (`_FORBIDDEN_WELL_KNOWN_SIDS` reddi korunarak yalnızca `APPCONTAINER_RUNTIME_RX_MASK = 0x001200A9` verilmeli).
   - `build_appcontainer_env` içinde `PYTHON*` ve `PYTEST_*` değişkenleri `extra_env` üzerinden case-insensitive engellenmeli ve `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` yerleşik sabitlenmeli.
3. **3A-Artifact / Gerçek CPython 3.13.15 Sağlama ve Canlı Doğrulama (`VER-3A-04`):**
   - Resmî `python-3.13.15-embed-amd64.zip` ve 6 wheel (`pytest==9.2.0`, `pygments==2.21.0`, `pluggy==1.7.0`, `packaging==26.4`, `iniconfig==2.3.1`, `colorama==0.4.6`) çevrimdışı temin edilip `PRODUCTION_RUNTIME_SPEC` içine gerçek SHA-256 ve `pinned_manifest_sha256` sabitlenmeli; `SKIPPED` durumundaki gerçek CPython entegrasyon testi geçirilmeli ve 3B AppContainer altında `python.exe -I -B -X utf8` yürütmesi doğrulanmalıdır.

# Phase 17.1B-3A — Bağımsız Runtime Staging Güvenlik ve Kod Denetimi

**Tarih:** 2026-12-01  
**Depo:** `M:\LocalAI\agent_system`  
**Branch:** `phase17.1-job-object`  
**Temel Commit (HEAD):** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`  
**Kapsam:** Salt-okunur (READ-ONLY) bağımsız güvenlik ve kod denetimi  
**İncelenen Dosyalar:**
- `runtime_staging.py` (1200 satır)
- `tests/test_phase17_1_runtime_staging.py` (480 satır, 20 pytest test durumu)
- Referans belgeler: `PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md` (Rev 3) ve `PHASE17_1B_3_FINAL_GO_GATE_REVIEW.md`

---

## 1. Yönetici Özeti

Phase 17.1B-3A çekirdek modülü (`runtime_staging.py`), Rev 3 tasarımında belirtilen pek çok temel güvenlik sınırını doğru biçimde uygulamaktadır:

- `PRODUCTION_RUNTIME_SPEC` içindeki tüm artifact SHA-256 alanları ile `pinned_manifest_sha256` bilinçli olarak `None` tutulmakta ve fail-closed `RuntimeIntegrityError` üretmektedir.
- Self-signed manifest saldırısı engellenmiştir: `verify_staged_runtime` ham `runtime_manifest.json` baytlarının SHA-256 özetini ve kanonik JSON baytlarının özetini `hmac.compare_digest` ile `spec.pinned_manifest_sha256` güven köküne karşı doğrular.
- Windows dışı platformlarda konak Python'a veya `.venv`'e sessiz fallback yapılmaz (`RuntimeUnavailableError`).
- Zip-Slip (`..`, `.`), mutlak yol, sürücü yolu, NTFS ADS (`:`), NUL baytı, ZIP symlink biti (`stat.S_IFLNK`), `sitecustomize.py`/`usercustomize.py`, akış tabanlı dosya/bayt sınırı ve kısmi `.staging_*` temizliği uygulanmıştır.
- `acquire_runtime_lease`, GO Gate Q3 kuralına uygun olarak `verify_staged_runtime` çağrısından **önce** `LockFileEx(SHARED)` ve `_ACTIVE_RUNTIME_LEASES` refcount edinir.

Bununla birlikte denetimde **2 HIGH**, **4 MEDIUM**, **3 LOW** ve **1 INFO** olmak üzere toplam **10 bulgu** tespit edilmiştir. Özellikle bozuk `active_runtime.json` durumunda `prune_old_runtimes` işlevinin aktif/önceki runtime imajlarını silebilmesi (**`AUD-3A-01`**) ve `os.path.abspath` sonrası etkisiz kalan `..` yol kontrolü (**`AUD-3A-02`**) 3B aşamasına geçilmeden önce kapatılması gereken yüksek riskli açıklar oluşturmaktadır.

**Nihai Denetim Kararı:** **`CONDITIONAL GO`** (3A-Core sıkılaştırması ve eksik testlerin eklenmesi şartıyla 3B'ye geçiş uygun).

---

## 2. Denetim Başlıklarına Göre Değerlendirme

### A. Manifest ve Güven Kökü
- **Üretim fail-closed davranışı:** `PRODUCTION_RUNTIME_SPEC` (`runtime_staging.py:220-275`) `embeddable`, 6 wheel ve `pinned_manifest_sha256` alanlarında `None` taşır. `_validate_hex_sha256` (`160-165`), `stage_runtime` (`960-966`) ve `verify_staged_runtime` (`800`) bu alanları sıkı `^[0-9a-f]{64}$` denetimiyle reddeder.
- **Self-signed manifest engeli:** `verify_staged_runtime` (`808-825`) önce `runtime_manifest.json` ham baytlarının SHA-256'sını `pinned_digest` ile `hmac.compare_digest` kullanarak karşılaştırır, ardından JSON'ı parse edip `_validate_manifest_schema` sonrası tekrar kanonik JSON digest'ini `pinned_digest` ile kıyaslar. Saldırganın dosya + manifest'i birlikte yeniden imzalaması `pinned_manifest_sha256` kod içi/spec köküyle eşleşmeyeceği için reddedilir.
- **Şema sıkılığı:** `_validate_manifest_schema` (`736-789`) anahtar kümesini tam eşitlikle (`keys != _MANIFEST_ALLOWED_KEYS`) denetler, `type(schema_ver) is not int` ve `type(size_val) is not int` ile `bool` (`True`/`False`) sızmasını engeller, `python_version` / `arch` / zorunlu bootstrap+PTH dosyalarını doğrular. Eksik kalan noktalar `AUD-3A-09` altında raporlanmıştır (büyük/küçük harf çakışması, `.` segmenti ve manifest üst sınırları).
- **Test DI güvenliği:** `ArtifactSpec` ve `RuntimeSpec` dondurulmuş (`frozen=True`) dataclass'lardır (`168-215`). Üretim spec sabiti (`PRODUCTION_RUNTIME_SPEC`) hiçbir global mutasyon olmaksızın fonksiyon parametresinin varsayılanı olarak durur; testler kendi `RuntimeSpec` örneğini enjekte ederek üretim güven kökünü zayıflatmaz.

### B. ZIP Güvenliği
- **Güçlü yönler:** `_validate_archive_member_path` (`596-645`) ve `_safe_extract_zip` (`648-693`) NUL baytını, `/` veya `\` ile başlayan mutlak yolları, `:` (sürücü ve NTFS ADS) karakterini, `.` ve `..` segmentlerini, Unix symlink (`stat.S_ISLNK`) üyelerini, `sitecustomize.py`/`usercustomize.py` dosyalarını, wheel içindeki `.pth`/`.exe`/`.dll` uzantılarını ve embeddable ZIP içindeki yetkisiz `.pth` dosyalarını reddeder. Akış halinde `_EXTRACT_CHUNK_BYTES` (64 KiB) okuma yaparak toplam dosya/bayt sınırını uygular ve `finally` bloğunda (`1093-1095`) kısmi `.staging_*` dizinini `_rmtree_force` ile geri alır.
- **Tespit edilen açıklar:** Windows NTFS büyük/küçük harf duyarsız çakışmalar, Windows ayrılmış aygıt adları (`CON`, `PRN`, `AUX`, `NUL`, `COM1-9`, `LPT1-9`), sondaki nokta/boşluk karakterleri (`AUD-3A-03`), saf Python wheel'lerde `.pyd` uzantısının engellenmemesi ve arşivlerin `runtime_manifest.json` veya `bootstrap/*` yazma girişimlerinin açıkça engellenmemesi (`AUD-3A-04`).

### C. Runtime Staging ve İzolasyon
- **Content-addressed dizin ve yeniden kullanım:** `expected_image_id = f"py313-{spec.python_version}-{pinned_manifest_sha[:12]}"` (`1000`). `final_dir` varsa doğrudan `verify_staged_runtime` ile tam bütünlük doğrulaması yapılıp yeniden kullanılır (`1014-1015`).
- **Bootstrap ve `python313._pth`:** `_write_bootstrap_and_pth` (`696-704`) güvenilir `python313._pth` (`python313.zip`, `.`, `Lib\site-packages`, `#import site` kapalı; `376`) ile `_sandbox_runner.py`, `_pytest_bootstrap.py` ve `sandbox_pytest.ini` dosyalarını yazar; imaj son adımda `_mark_tree_readonly` (`935-943`) ile salt-okunur işaretlenir.
- **Tespit edilen açıklar:** Bozuk `active_runtime.json` nedeniyle `prune_old_runtimes`'ın aktif/önceki imajı silebilmesi (`AUD-3A-01`), `os.path.abspath` sonrası ölü `..` kontrolü (`AUD-3A-02`), `verify_staged_runtime`'ın klasör adı ile beklenen `image_id` eşleşmesini denetlememesi (`AUD-3A-05`) ve `_pytest_bootstrap.py` içinde `PYTEST_DISABLE_PLUGIN_AUTOLOAD`'un `import pytest` sonrasında set edilmesi (`AUD-3A-07`).

### D. Kilitleme ve Eşzamanlılık
- **Kilit sırası ve AB-BA deadlock analizi:** Tüm kamusal giriş noktalarında (`stage_runtime:1009-1010`, `acquire_runtime_lease:1115-1116`, `prune_old_runtimes:1148-1149`, `rollback_active_runtime:1186-1187`) kilit edinme sırası istikrarlı biçimde **`_RuntimeFileLock` (dış kilit) → `_RUNTIME_STATE_LOCK` (iç RLock)** şeklindedir. Hiçbir kod yolunda ters sıra yoktur; bu nedenle AB-BA deadlock riski görülmemiştir.
- **Lease / doğrulama sıralaması ve crash recovery:** `acquire_runtime_lease` (`1115-1127`) önce `LockFileEx(SHARED)` ve `_ACTIVE_RUNTIME_LEASES` refcount alır, ardından `verify_staged_runtime` çalıştırır. `stage_runtime` ve `prune_old_runtimes` özel kilit altında `.staging_*` ve `.active_runtime.*.tmp` artıklarını temizler (`884-895`).
- **Tespit edilen açıklar:** `CreateFileW` çağrısında `FILE_SHARE_DELETE` verilmesi (`runtime.lock` silme/yeniden adlandırma yarışı), tek global `runtime.lock` nedeniyle farklı bir imajın dahi lease süresince bloklanması (`AUD-3A-06`) ve `UnlockFileEx`/`CloseHandle` dönüş değerlerinin kontrol edilmemesi (`AUD-3A-08`).

### E. Test Kalitesi
- `tests/test_phase17_1_runtime_staging.py` içindeki 20 pytest durumu sahte assertion içermeyen gerçek geçici ZIP/wheel üretimi, gerçek Win32 `LockFileEx` çağrıları ve gerçek SHA-256/dosya bozma senaryoları kullanır.
- Ancak yalnızca **sentetik** artifact'larla ve **tek süreç içi thread'lerle** koşmaktadır; çoklu OS süreci (`subprocess`), gerçek NTFS junction (`mklink /J`), yüksek sıkıştırma oranlı gerçek ZIP bombası ve bozuk `active_runtime.json` temizlik senaryosu test edilmemiştir (`AUD-3A-10`).

---

## 3. Tespit Edilen Bulgular Özeti

| ID | Severity | Kısa Başlık | İlgili Konum |
|---|---|---|---|
| `AUD-3A-01` | **HIGH** | Bozuk `active_runtime.json` durumunda `prune_old_runtimes` aktif/önceki runtime imajlarını silebiliyor | `runtime_staging.py:1151-1168` |
| `AUD-3A-02` | **HIGH** | `stage_runtime` içindeki `..` kontrolü `os.path.abspath` sonrası ölü kod; `runtime_root` tüm API'lerde normalize edilip doğrulanmıyor | `runtime_staging.py:968-973`, `799, 1110, 1140, 1182` |
| `AUD-3A-03` | **MEDIUM** | ZIP çıkarmada Windows case-insensitive çakışma, ayrılmış aygıt adları (`CON`/`NUL`...), sondaki nokta/boşluk ve kontrol karakteri denetimi eksik | `runtime_staging.py:596-694` |
| `AUD-3A-04` | **MEDIUM** | Pure-Python wheel içinde `.pyd` (ve betik çalıştırılabilirleri) ile arşivde `runtime_manifest.json`/`bootstrap/` yazımı açıkça reddedilmiyor | `runtime_staging.py:70-71, 621-634` |
| `AUD-3A-05` | **MEDIUM** | `verify_staged_runtime` hedef dizin adının `expected_image_id` ile eşleştiğini ve kökün doğrudan alt dizini olduğunu denetlemiyor | `runtime_staging.py:792-881`, `1111-1112` |
| `AUD-3A-06` | **MEDIUM** | `_RuntimeFileLock` `FILE_SHARE_DELETE` ile lock dosyası yarışına açık; global `runtime.lock` yeni imaj staging'ini lease boyunca zaman aşımı olmadan blokluyor | `runtime_staging.py:553-594`, `1009-1095` |
| `AUD-3A-07` | **LOW** | `_PYTEST_BOOTSTRAP_CODE` içinde `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` ataması `import pytest` sonrasında yapılıyor | `runtime_staging.py:341-343` |
| `AUD-3A-08` | **LOW** | `_RuntimeFileLock.__exit__` içinde `UnlockFileEx` ve `CloseHandle` dönüş değerleri kontrol edilmiyor | `runtime_staging.py:585-593` |
| `AUD-3A-09` | **LOW** | `_validate_manifest_schema` büyük/küçük harf çakışan manifest anahtarlarını, `.` segmentini ve manifest dosya/boyut üst sınırlarını denetlemiyor | `runtime_staging.py:736-789` |
| `AUD-3A-10` | **INFO** | Test paketi yalnızca sentetik fixture + tek süreçli thread kullanıyor; çoklu OS süreci `LockFileEx` ve gerçek junction testi yok | `tests/test_phase17_1_runtime_staging.py:349-480` |

---

## 4. Ayrıntılı Bulgular

### AUD-3A-01
- **ID:** `AUD-3A-01`
- **Severity:** `HIGH`
- **İlgili dosya ve satırlar:** `runtime_staging.py:1151-1168` (ayrıca benzer hata yutma: `runtime_staging.py:1018-1021`, `1077-1080`)
- **Teknik açıklama:** `prune_old_runtimes` fonksiyonu özel kilit altında `_read_active_runtime_state(eff_root)` çağrısını `try ... except RuntimeIntegrityError: cur_state = None` ile sarmalamaktadır (`1151-1154`). `active_runtime.json` dosyası disk üzerinde mevcut olmasına rağmen bozuk JSON, UTF-8 hatası veya geçersiz şema nedeniyle `RuntimeIntegrityError` fırlattığında hata bastırılır ve `cur_state = None` kabul edilir. Bunun sonucunda `protected` kümesine `active_image_id` ve `previous_image_id` eklenmez; yalnızca çağrıcının verdiği `keep_image_ids` (varsayılan boş demet) korunur. Ardından döngü (`1161-1168`), `eff_root` altındaki tüm `py313-*` imajlarını (yalnızca bu süreçteki `_ACTIVE_RUNTIME_LEASES` refcount'u 0'dan büyük değilse) `_rmtree_force` ile siler.
- **Saldırı veya hata senaryosu:** (1) Host süreç dışında `active_runtime.json` dosyasının bozulması veya kısmi yazım/şema uyumsuzluğu oluşması, (2) başka bir süreçte veya geçici olarak lease'i bitmiş ancak kullanımda olan aktif imaj varken `prune_old_runtimes()` çağrılması. `prune_old_runtimes` başarısız olmak (fail-closed) yerine çalışan aktif ve önceki rollback imajını tamamen imha eder. Benzer biçimde `stage_runtime` (`1018-1021`, `1077-1080`) `active_runtime.json` bozuksa hata vermek yerine `previous_image_id=None` yazarak rollback geçmişini sessizce sıfırlar.
- **Etkisi:** Güvenilir runtime bütünlüğü/durum ihlali, aktif çalışan imajın ve rollback hedefinin geri dönüşsüz silinmesi (fail-open yıkıcı temizlik / Denial of Service).
- **Önerilen düzeltme:** `active_runtime.json` mevcutsa ve bozuksa (`RuntimeIntegrityError`) `prune_old_runtimes` kesinlikle silme yapmamalı, fail-closed olarak hatayı yükseltmelidir. `active_runtime.json` yalnızca dosya gerçekten yoksa (`None` dönüşü) korumasız sayılmalı veya `keep_image_ids` zorunlu tutulmalıdır. `stage_runtime` içinde bozuk mevcut `active_runtime.json` durumu da sessizce ezilmemeli ya fail-closed reddedilmeli ya da yalnızca açık onarım modunda yeniden oluşturulmalıdır.
- **Test ile doğrulanma durumu:** **Doğrulanmadı.** `tests/test_phase17_1_runtime_staging.py` içinde bozuk `active_runtime.json` varken `prune_old_runtimes` çağrısını sınayan test bulunmamaktadır.

---

### AUD-3A-02
- **ID:** `AUD-3A-02`
- **Severity:** `HIGH`
- **İlgili dosya ve satırlar:** `runtime_staging.py:968-973`, `runtime_staging.py:799`, `1001-1006`, `1110-1111`, `1140`, `1182`, `379-399`, `485-496`
- **Teknik açıklama:** `stage_runtime` içinde `eff_artifacts_dir` ve `eff_root` önce `Path(os.path.abspath(str(...)))` ile çözümlenir (`968-971`), ancak `..` denetimi bundan **sonra** `if ".." in eff_artifacts_dir.parts or ".." in eff_root.parts:` satırında (`972-973`) yapılır. `os.path.abspath` bütün `..` segmentlerini çoktan daraltıp ortadan kaldırdığı için bu kontrol her zaman `False` döner (ölü kod). Benzer biçimde `verify_staged_runtime` (`799`), `acquire_runtime_lease` (`1110`), `prune_old_runtimes` (`1140`), `rollback_active_runtime` (`1182`) ve `get_default_*` (`383, 394`) fonksiyonları da verilen `runtime_root` / env yolunu daha ilk adımda `os.path.abspath` ile çözdüğü için, `_validate_managed_path` içindeki `r_path` mutlaklık ve `..` kontrolleri (`485-490`) caller'ın geçirdiği `runtime_root` üzerindeki `..` veya göreli yolları asla göremez. Ek olarak `stage_runtime`, `eff_artifacts_dir` ile `eff_root` dizinlerinin birbirinin içinde/üstünde olup olmadığını (`os.path.commonpath`) denetlememektedir.
- **Saldırı veya hata senaryosu:** Üst katmandan gelen hatalı veya manipüle edilmiş bir `runtime_root="../outside"` ya da `AGENT_RUNTIME_ROOT=relative\dir` girdisi fail-closed reddedilmek yerine sessizce `cwd` baz alınarak çalışma alanının dışına veya depo içine çözülür ve orada `runtime_root` oluşturur/kullanır. Ayrıca `artifacts_dir` yanlışlıkla `runtime_root` ile çakışır veya alt klasörü olursa `prune_old_runtimes` / `_cleanup_abandoned_staging_artifacts` beklenmeyen etkileşime girebilir.
- **Etkisi:** Güvenlik sınırı ve yol doğrulama atlatması (path containment kontrolünün ölü koda düşmesi), fail-closed beklenirken göreli/`..` içeren kök yollarının kabul edilmesi.
- **Önerilen düzeltme:** `artifacts_dir`, `runtime_root` ve `AGENT_RUNTIME_ROOT` / `AGENT_RUNTIME_ARTIFACTS_DIR` ham girdileri `os.path.abspath` çağrısından **önce** ortak bir `_validate_base_dir_input(raw_path)` yardımcısı ile kontrol edilmelidir (boş olmama, `is_absolute()`, `".." not in Path(raw).parts`, NUL/colon dışı parça kontrolü). Ayrıca `stage_runtime`, `eff_artifacts_dir` ve `eff_root` yollarının çakışmadığını (`commonpath` ile birinin diğerini kapsamadığını) doğrulamalıdır.
- **Test ile doğrulanma durumu:** **Kısmen doğrulandı / eksik.** `test_crash_recovery_and_path_outside_runtime_root_rejected` (`471-479`) `verify_staged_runtime` ve `acquire_runtime_lease` için kötü `runtime_dir` değerlerini test eder, ancak `runtime_root` veya `artifacts_dir` parametrelerine `"../escape"` / `"relative/path"` verilmesini test etmez.

---

### AUD-3A-03
- **ID:** `AUD-3A-03`
- **Severity:** `MEDIUM`
- **İlgili dosya ve satırlar:** `runtime_staging.py:596-694`
- **Teknik açıklama:** `_validate_archive_member_path` (`596-645`) ve `_safe_extract_zip` (`648-693`) Windows NTFS dosya sistemi semantiğine özgü şu riskleri kontrol etmemektedir:
  1. **Case-insensitive üye çakışması:** Aynı ZIP arşivi içinde örn. `pytest/__init__.py` ve `Pytest/__init__.py` (veya `python313._pth` ile `PYTHON313._PTH`) bulunursa ikisi de çıkarılır, ikincisi NTFS üzerinde birincinin üzerine sessizce yazar; ancak dosya/bayt sayaçları ikisini ayrı sayar.
  2. **Windows ayrılmış aygıt adları:** `CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9` (ör. `pytest/nul.py` veya `CON/foo.txt`) adları engellenmemektedir.
  3. **Sondaki nokta ve boşluklar / kontrol karakterleri:** `parts` öğelerinin `" "` veya `"."` ile bitmesi (`"foo.py "` veya `"pkg./a.py"`), Win32 API'lerinin bunları sessizce kırpması nedeniyle beklenmeyen dosya adlarına veya çakışmalara yol açar. `< 0x20` kontrol karakterleri (yalnız `\x00` kontrol ediliyor) ve Unicode NFC/NFD normalizasyonu da denetlenmemektedir.
- **Saldırı veya hata senaryosu:** Kötü niyetli veya bozuk hazırlanmış bir arşivde `Lib/foo.py` ardından `Lib/FOO.py` yerleştirilmesi ya da `nul.py` / `foo.py ` gibi bir girdi bulunması, NTFS üzerinde beklenmeyen dosya üzerine yazmaya, Win32 hata kodlarıyla deterministik olmayan `OSError` / manifest uyuşmazlığına veya ad çakışmasına neden olur.
- **Etkisi:** ZIP çıkarma belirlenimciliğinin bozulması, Windows dosya sistemi tuzaklarıyla imaj bozulması ve dosya üzerine yazma (archive entry shadowing).
- **Önerilen düzeltme:** `_safe_extract_zip` içinde çıkarılan tüm normalize edilmiş göreli hedefler için `seen_ci: set[str]` tutulmalı ve `rel.casefold()` çakışması varsa `RuntimeIntegrityError` yükseltilmelidir. `_validate_archive_member_path` içinde her `part` için: (a) `< 0x20` veya Windows yasaklı karakter (`<>:"/\|?*`) kontrolü, (b) sondaki `.` ve boşluk reddi (`part.endswith((" ", "."))`), (c) stem'in (ilk `.` öncesi büyük harf) Windows aygıt adları (`CON, PRN, AUX, NUL, COM1..9, LPT1..9`) ile eşleşmesinin reddi eklenmelidir.
- **Test ile doğrulanma durumu:** **Doğrulanmadı.** Bu dört durum için (`FOO.py`/`foo.py`, `nul.py`, `foo.py `, kontrol karakteri) test bulunmamaktadır.

---

### AUD-3A-04
- **ID:** `AUD-3A-04`
- **Severity:** `MEDIUM`
- **İlgili dosya ve satırlar:** `runtime_staging.py:70-71`, `621-634`
- **Teknik açıklama:**
  1. Pure-Python (`py3-none-any`) wheel paketleri için tanımlanan `_FORBIDDEN_WHEEL_SUFFIXES = (".pth", ".exe", ".dll")` (`71`), Windows'ta native CPython C uzantısı yükleyen **`.pyd`** uzantısını (ve çalıştırılabilir betik uzantıları `.bat`, `.cmd`, `.ps1`, `.com`) içermemektedir.
  2. `_validate_archive_member_path`, `embeddable_zip` veya `wheel` içinden `runtime_manifest.json`, `active_runtime.json`, `runtime.lock` veya `bootstrap/...` dosyalarının çıkarılmasını engellememektedir. `_write_bootstrap_and_pth` (`696-704`) yalnızca bilinen 4 dosyayı üzerine yazar (`python313._pth`, `_sandbox_runner.py`, `_pytest_bootstrap.py`, `sandbox_pytest.ini`), fakat arşivden çıkan fazladan bir `bootstrap/sitecustomize.py` veya `bootstrap/helper.py` dosyası manifest imzalanana kadar `staging_dir` içinde kalır (üretimde `pinned_manifest_sha256` bunu yakalasa da, özel/test spec veya yeni bundle oluşturulurken savunma derinliği açığı yaratır).
- **Saldırı veya hata senaryosu:** İmzalanmamış/güncellenen bir pure-Python wheel arşivine `pkg/native_payload.pyd` konulduğunda `_safe_extract_zip` bunu engellemeden `Lib/site-packages` altına çıkarır. Benzer şekilde embeddable ZIP içinde `bootstrap/extra.py` bulunması çıkarma aşamasında reddedilmez.
- **Etkisi:** Pure-Python wheel varsayımının delinmesi (yerli ikili kod `.pyd` sızması) ve güvenilir `bootstrap/` dizinine arşivden kontrolsüz dosya girebilmesi.
- **Önerilen düzeltme:** `_FORBIDDEN_WHEEL_SUFFIXES` içine `.pyd`, `.com`, `.bat`, `.cmd`, `.ps1`, `.vbs` eklenmelidir. Ayrıca arşiv çıkarılırken `embeddable_zip` için `bootstrap/` öneki ile `runtime_manifest.json`, `active_runtime.json` ve `runtime.lock` üyeleri açıkça reddedilmelidir.
- **Test ile doğrulanma durumu:** **Kısmen doğrulandı.** `test_wheel_forbidden_dll_exe_pth_and_extraction_limits_rollback` (`356-367`) yalnızca `.dll` durumunu test eder; `.exe`, `.pth`, `.pyd` ve `bootstrap/*` durumları ayrı ayrı test edilmemiştir.

---

### AUD-3A-05
- **ID:** `AUD-3A-05`
- **Severity:** `MEDIUM`
- **İlgili dosya ve satırlar:** `runtime_staging.py:792-881`, `1000-1006`, `1111-1112`
- **Teknik açıklama:** `verify_staged_runtime` (`792-881`) verilen `runtime_dir` yolunun `eff_root` içinde olmasını `_validate_managed_path(runtime_dir, eff_root, allow_root=False, must_exist=True)` ile kontrol eder; ancak `valid_dir.parent == eff_root` olduğunu ve `valid_dir.name == f"py313-{spec.python_version}-{pinned_digest[:12]}"` kimliğiyle eşleştiğini doğrulamaz. `acquire_runtime_lease` da (`1111-1112`) `image_id = valid_dir.name` değerini doğrudan parametre dizin adından alır.
- **Saldırı veya hata senaryosu:** Geçerli imaj dosyaları `eff_root\nested\wrong_name` veya `eff_root\.staging_fake` altında bulundurulup `verify_staged_runtime` / `acquire_runtime_lease` çağrıldığında her iki fonksiyon da başarı döner (`image_id = "wrong_name"`). Buna karşılık `prune_old_runtimes` (`1162`) yalnızca `eff_root` altındaki doğrudan `py313-*` adlarını tarar; `active_runtime.json` kimliği ile dizin adı tutarsızlaşır ve `_ACTIVE_RUNTIME_LEASES` anahtarı beklenenden farklılaşır.
- **Etkisi:** Content-addressed adlandırma ve derinlik garantisinin ihlali, lease kimliği ile `active_runtime.json` / `prune_old_runtimes` arasında tutarsızlık.
- **Önerilen düzeltme:** `verify_staged_runtime` içinde `expected_image_id = f"py313-{spec.python_version}-{pinned_digest[:12]}"` hesaplanmalı; `os.path.normcase(str(valid_dir.parent)) != os.path.normcase(str(eff_root))` veya `valid_dir.name != expected_image_id` ise `RuntimeIntegrityError` fırlatılmalıdır.
- **Test ile doğrulanma durumu:** **Doğrulanmadı.** Yeniden adlandırılmış veya alt klasöre taşınmış bir imaj dizinine karşı `verify_staged_runtime` reddi test edilmemiştir.

---

### AUD-3A-06
- **ID:** `AUD-3A-06`
- **Severity:** `MEDIUM`
- **İlgili dosya ve satırlar:** `runtime_staging.py:553-594`, `1009-1095`, `1115-1127`, `1148-1169`
- **Teknik açıklama:** Kilitleme tasarımında üç operasyonel/güvenlik zayıflığı vardır:
  1. `CreateFileW` çağrısı `FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE` bayraklarını kullanır (`557`). `FILE_SHARE_DELETE` açık olduğu sürece başka bir işlem/kullanıcı `runtime.lock` dosyasını silebilir veya yeniden adlandırabilir; mevcut tutamaç eski silinmiş dosya üzerinde kilitli kalırken yeni gelen süreç aynı yolda yeni bir `runtime.lock` dosyası yaratıp kendi ayrı kilidini alır ve karşılıklı dışlama bozulur.
  2. Tüm operasyonlar (tüm imaj sürümleri dahil) tek `runtime.lock` dosyası üzerinde senkronize olur ve `stage_runtime` / `acquire_runtime_lease` bloklayıcı (`LOCKFILE_FAIL_IMMEDIATELY=False`) kilit ister. Uzun süren bir sandbox testi `acquire_runtime_lease` ile `SHARED` kilit tutarken, **farklı** bir imaj (`v2`) için `stage_runtime` veya `rollback_active_runtime` çağrısı timeout olmadan süresiz bloklanır.
  3. `stage_runtime` (`1010-1095`) süreç içi `_RUNTIME_STATE_LOCK` kilidini de tüm ZIP açma ve SHA-256 disk G/Ç işlemleri boyunca tutar (şu an AB-BA deadlock üretmese de ölçeklenebilirliği düşürür).
- **Saldırı veya hata senaryosu:** Aktif kilit varken aynı makinedeki bir bakım/silme işlemi `FILE_SHARE_DELETE` nedeniyle `runtime.lock` dosyasını silerse iki farklı `stage_runtime` / `prune_old_runtimes` süreci birbirini görmeden aynı dizin üzerinde yarışa girebilir. Normal çalışmada ise uzun süren bir `acquire_runtime_lease` oturumu arka planda yeni imaj staging'ini süresiz askıda bırakır.
- **Etkisi:** Lock dosyasının silinmesi halinde süreçler arası kilit izolasyonunun kaybı; zaman aşımı olmaması nedeniyle süresiz bloklanma / thread açlığı.
- **Önerilen düzeltme:**
  - `CreateFileW` paylaşım modundan `FILE_SHARE_DELETE` kaldırılmalı, yalnızca `FILE_SHARE_READ | FILE_SHARE_WRITE` kullanılmalıdır.
  - Bloklayıcı `LockFileEx` çağrıları için sınırlı bir timeout/retry mekanizması (`LOCKFILE_FAIL_IMMEDIATELY` + üstel/sabit bekleme döngüsü ve anlamlı zaman aşımı hatası) düşünülmelidir; ayrıca gelecek aşamalarda global yayın/prune kilidi ile imaj-bazlı lease kilidinin ayrılması değerlendirilmelidir.
- **Test ile doğrulanma durumu:** **Doğrulanmadı.** `FILE_SHARE_DELETE` yarış senaryosu veya ayrı OS süreçleri arası kilit çekişmesi test edilmemiştir.

---

### AUD-3A-07
- **ID:** `AUD-3A-07`
- **Severity:** `LOW`
- **İlgili dosya ve satırlar:** `runtime_staging.py:335-344`
- **Teknik açıklama:** `_PYTEST_BOOTSTRAP_CODE` içinde `import pytest` satırı (`341`), `os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"` atamasından (`343`) **önce** yer almaktadır. Rev 3 tasarımındaki `N-B3-02` gereği bu değişken güvenilir ortam varsayılanı olarak üst başlatıcıda (3B runner ortamında) verilecek olsa da, bootstrap betiği kendi içinde de önce ortam değişkenini ayarlamalıdır.
- **Saldırı veya hata senaryosu:** 3B dışı veya ortam değişkeninin eksik geçtiği doğrudan bir çağrıda, `import pytest` sırasında ortam değişkenini okuyan herhangi bir başlatma kancası devreye girerse atama geç kalmış olur.
- **Etkisi:** Düşük (çoğunlukla `pytest.main()` sırasında okunsa da savunma derinliği sırası hatalıdır).
- **Önerilen düzeltme:** `_PYTEST_BOOTSTRAP_CODE` içinde `os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"` satırı `import pytest` öncesine taşınmalıdır (ve 3B aşamasında subprocess env'inde zorunlu verilmelidir).
- **Test ile doğrulanma durumu:** **Doğrulanmadı.** Sentetik bundle yalnızca `_pytest_bootstrap.py` metnini üretir; gerçek CPython ile `pytest.main()` çalıştırma testi henüz yoktur.

---

### AUD-3A-08
- **ID:** `AUD-3A-08`
- **Severity:** `LOW`
- **İlgili dosya ve satırlar:** `runtime_staging.py:585-593`
- **Teknik açıklama:** `_RuntimeFileLock.__exit__` metodunda `k32.UnlockFileEx(...)` ve `k32.CloseHandle(...)` çağrılarının `BOOL` dönüş değerleri denetlenmemektedir. `CloseHandle` kapanışı OS düzeyinde bekleyen kilitleri serbest bıraksa da kilit açma/kapatma hatası sessizce yutulur.
- **Saldırı veya hata senaryosu:** Handle bozulması veya beklenmeyen Win32 kilit serbest bırakma hatası durumunda teşhis izi oluşmaz.
- **Etkisi:** Hata teşhis ve denetim görünürlüğünün azalması (doğrudan güvenlik aşımı yok, ancak kilit sağlığı doğrulanamıyor).
- **Önerilen düzeltme:** `UnlockFileEx` başarısız olursa (`not ok`) `ctypes.get_last_error()` okunarak uyarı loglanmalı veya hata bağlama göre ele alınmalı, `CloseHandle` dönüşü de en azından tanılama için kontrol edilmelidir.
- **Test ile doğrulanma durumu:** **Doğrulanmadı.** Win32 `UnlockFileEx`/`CloseHandle` hata enjeksiyon testi yoktur.

---

### AUD-3A-09
- **ID:** `AUD-3A-09`
- **Severity:** `LOW`
- **İlgili dosya ve satırlar:** `runtime_staging.py:736-789`
- **Teknik açıklama:** `_validate_manifest_schema` (`736-789`) `files_obj` içindeki anahtarları doğrularken şu sınırları kontrol etmez:
  1. Büyük/küçük harf duyarsız çakışan anahtarlar (ör. `"Lib/A.py"` ve `"Lib/a.py"` aynı manifestte bulunabilir).
  2. `"."` segmenti, boş segment (`"Lib//a.py"`) veya sondaki `/` (`"Lib/"`) içeren yollar.
  3. Manifestteki toplam dosya sayısı ve toplam bayt büyüklüğünün `spec.max_extracted_files` / `spec.max_extracted_bytes` limitlerini (bootstrap+manifest payı dahil) aşmaması.
- **Saldırı veya hata senaryosu:** `spec.pinned_manifest_sha256` üretimde zaten bunu engellese de, şema doğrulayıcının kendi sınırları eksik kalır; örneğin bozulmuş veya testte üretilmiş bir manifestte `Lib//a.py` gibi anormal yol şema kontrolünden geçebilir.
- **Etkisi:** Düşük (üretimde pinned manifest SHA-256 koruması birincil kalkanı sağlar; şema doğrulama savunma derinliği eksikliği).
- **Önerilen düzeltme:** `_validate_manifest_schema` içine `rel_path.casefold()` çakışma kontrolü, `""` / `"."` / `".."` segment kontrolü ve `len(files_obj)` / toplam boyut üst sınır kontrolü eklenmelidir.
- **Test ile doğrulanma durumu:** **Doğrulanmadı.** Şema testleri ekstra alanları test etmekte ancak `Lib//a.py` veya case-colliding manifest anahtarlarını test etmemektedir.

---

### AUD-3A-10
- **ID:** `AUD-3A-10`
- **Severity:** `INFO`
- **İlgili dosya ve satırlar:** `tests/test_phase17_1_runtime_staging.py:1-480`
- **Teknik açıklama:** Mevcut 20 pytest testi Phase 3A-Core kapsamı için temiz ve gerçekçi olmakla birlikte şu doğrulama sınırlarını taşır:
  - Tüm testler sentetik mini ZIP'ler kullanır; gerçek CPython 3.13.15 embeddable ZIP + 6 pinned wheel ile uçtan uca `python.exe -I -B -X utf8` çalışması henüz test edilmemiştir (tasarıma uygun olarak 3A-Artifact / 3B kapsamındadır).
  - `test_concurrent_staging_and_active_lease_blocks_prune` (`410-450`) süreçler arası değil, **tek süreç içinde thread'ler arası** `LockFileEx` sınar. Win32 `LockFileEx` aynı süreç içindeki handle'lar arasında tutarlı olsa da farklı OS PID'leri arasındaki dosya kilidi çekişmesi ve ani süreç çöküşü sonrası OS kilit serbest bırakma davranışı test edilmemiştir.
  - Gerçek NTFS junction (`mklink /J` veya `DeviceIoControl`) üzerinden `_assert_not_reparse` / `_assert_subtree_no_reparse` tetiklenmesi test edilmemiştir.
- **Saldırı veya hata senaryosu:** Thread bazlı testin geçtiği bir senaryo, iki ayrı OS süreci (`subprocess.Popen`) arasında handle paylaşım bayrağı veya lock dosyası yaşam döngüsü hatasını gizleyebilir.
- **Etkisi:** Gerçek çoklu süreç ve gerçek NTFS reparse garantilerinin henüz deneysel olarak kanıtlanmamış olması.
- **Önerilen düzeltme:** Aşağıdaki "Eksik Testler" listesinde belirtilen sentetik sıkılaştırma testleri ile çoklu OS süreci (`subprocess.Popen`) ve gerçek NTFS junction testleri eklenmelidir.
- **Test ile doğrulanma durumu:** Bilgilendirici bulgu (test kapsamı incelemesinden doğrulandı).

---

## 5. Öncelikli Bulgular, Eksik Testler ve Gerçek Windows Doğrulama Gereksinimleri

### Öncelik Sırasına Göre Bulgular
1. **[P0 — HIGH] `AUD-3A-01`:** `prune_old_runtimes` (ve `stage_runtime` içindeki `active_runtime.json` okuma yolu) `RuntimeIntegrityError` hatasını yutmak yerine fail-closed davranmalı; bozuk `active_runtime.json` varken aktif/önceki runtime silinmemelidir.
2. **[P0 — HIGH] `AUD-3A-02`:** `runtime_root` ve `artifacts_dir` (env dahil) `os.path.abspath` öncesinde doğrulanmalı; `stage_runtime` içindeki ölü `..` kontrolü düzeltilmeli ve `artifacts_dir`/`runtime_root` çakışması engellenmelidir.
3. **[P1 — MEDIUM] `AUD-3A-03`:** ZIP çıkarmada case-insensitive üye çakışması, Windows ayrılmış adları (`CON`/`NUL`/`COM1-9`/`LPT1-9`), sondaki nokta/boşluk ve `< 0x20` kontrol karakterleri reddedilmelidir.
4. **[P1 — MEDIUM] `AUD-3A-04`:** Pure-Python wheel içinde `.pyd` (ve betik çalıştırılabilirleri) ile arşivden `runtime_manifest.json`/`active_runtime.json`/`runtime.lock`/`bootstrap/` yazımı reddedilmelidir.
5. **[P1 — MEDIUM] `AUD-3A-05`:** `verify_staged_runtime`, dizin adının `expected_image_id` ile tam eşleştiğini ve `eff_root`'un doğrudan alt dizini olduğunu doğrulamalıdır.
6. **[P1 — MEDIUM] `AUD-3A-06`:** `_RuntimeFileLock` paylaşım maskesinden `FILE_SHARE_DELETE` kaldırılmalı ve kilit çekişmesi için timeout/ayrıştırma stratejisi netleştirilmelidir.
7. **[P2 — LOW/INFO] `AUD-3A-07`, `AUD-3A-08`, `AUD-3A-09`, `AUD-3A-10`:** Bootstrap env sırası, `UnlockFileEx`/`CloseHandle` dönüş kontrolü, manifest yol segmenti sıkılığı ve çoklu süreç / reparse testleri tamamlanmalıdır.

### Eksik Testler
- **Bozuk `active_runtime.json` + `prune_old_runtimes` testi:** Bozuk veya şema dışı `active_runtime.json` varken `prune_old_runtimes`'ın aktif/önceki imajları silmediğini ve fail-closed hata verdiğini doğrulayan test.
- **Görevi dışı `runtime_root` / `artifacts_dir` testi:** `stage_runtime(..., runtime_root="../escape")`, `runtime_root="relative_rt"` ve üst üste binen `artifacts_dir`/`runtime_root` durumlarının reddedildiğini doğrulayan test.
- **ZIP Windows/NTFS kenar durumları:** Case-colliding üyeler (`pytest/__init__.py` + `PYTEST/__init__.py`), Windows ayrılmış adları (`nul.py`, `CON/a.py`), sondaki nokta/boşluk (`a.py `, `dir./a.py`), wheel içinde `.pyd` / `.exe` / `.pth`, ve arşiv içinde `bootstrap/evil.py`.
- **Gerçek sıkıştırılmış ZIP bombası testi:** Çok küçük bir `.zip` dosyasının (`zlib` ile yüksek oranla sıkıştırılmış sıfır bloğu) akış sırasında `max_extracted_bytes` sınırını aşıp erken durduğunu ve `.staging_*` klasörünü geri aldığını doğrulayan test.
- **Süreçler arası (`subprocess.Popen`) gerçek `LockFileEx` testi:** Bir alt süreç `acquire_runtime_lease` tutarken ana süreçte `prune_old_runtimes` çağrısının `LOCKFILE_FAIL_IMMEDIATELY` ile engellendiğini ve alt süreç sonlanınca (`kill`/exit) kilidin otomatik açıldığını doğrulayan test.
- **Rollback negatif testleri:** `previous_image_id` `None` iken, önceki imaj silinmiş veya bir baytı bozulmuşken `rollback_active_runtime` çağrısının fail-closed reddettiğini doğrulayan test.
- **`verify_staged_runtime` ad/konum testi:** `eff_root\nested\py313-...` veya yeniden adlandırılmış bir klasörün reddedildiğini doğrulayan test.

### Gerçek Windows Ortamında Doğrulanması Gereken Noktalar
1. **Gerçek NTFS Junction / Symlink (`mklink /J` ve `os.symlink`):** `eff_root`, `eff_artifacts_dir`, `runtime_dir` içi veya `runtime.lock` hedefi gerçek bir NTFS junction olduğunda `_assert_not_reparse` / `_assert_subtree_no_reparse` kontrollerinin Windows 11 Home üzerinde `RuntimeIntegrityError` ürettiği fiilen denenmelidir.
2. **İki ayrı OS süreci arasında `LockFileEx` ve ani süreç çöküşü (crash):** Birinci süreç öldürüldüğünde (ör. `TerminateProcess`) Windows çekirdeğinin kilit tutamacını kapatıp ikinci sürecin `stage_runtime` / `prune_old_runtimes` temizliğini güvenle tamamladığı doğrulanmalıdır.
3. **Gerçek CPython 3.13.15 Embeddable + 6 Pinned Wheel Doğrulaması (3A-Artifact / 3B):** `PRODUCTION_RUNTIME_SPEC` gerçek SHA-256 değerleriyle doldurulduktan sonra, gerçek `python.exe -I -B -X utf8` çağrısının `python313._pth` izolasyonunu bozmadan `pytest` ve `_sandbox_runner.py` çalıştırdığı, AppContainer `RX` ACL + `prune_orphaned_runtime_aces` ile birlikte doğrulanmalıdır.

### Nihai Karar: **`CONDITIONAL GO`**
- `runtime_staging.py` çekirdeğinin kriptografik güven kökü, manifest kanonik doğrulaması, fail-closed platform politikası, kilit sıralaması (AB-BA yok) ve sentetik ZIP-Slip savunmaları sağlamdır.
- **Koşul:** Phase 17.1B-3B entegrasyonuna geçmeden önce **`AUD-3A-01`** ve **`AUD-3A-02`** (HIGH) mutlaka düzeltilmeli; **`AUD-3A-03`–`AUD-3A-06`** (MEDIUM) ve bunları örten eksik testler (özellikle bozuk `active_runtime.json` + prune, çoklu OS süreci `LockFileEx`, `.pyd`/case-collision/reserved-name ve gerçek NTFS junction) 3A düzeltme turunda kapatılıp doğrulanmalıdır.

# PHASE 17.1B-3 — Final GO Gate Review

**Proje:** `M:\LocalAI\agent_system`  
**Branch:** `phase17.1-job-object`  
**Temel Checkpoint Commit:** `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`  
**İncelenen Tasarım:** `PHASE17_1B_3_PYTHON_RUNTIME_STAGING_DESIGN.md` (Rev 3, `416` satır)  
**Tarih:** `2026-12-01`  
**Kapsam:** Salt-okunur son kapı incelemesi *(tasarım belgesine, Python kodlarına, testlere, config dosyalarına veya Windows ayarlarına dokunulmamıştır; 3A'ya başlanmamıştır)*.

---

## Executive Summary & Nihai Karar

### Nihai Karar: **`CONDITIONAL GO`**

Rev 3 tasarım mimarisi (`Seçenek 3: Embeddable CPython 3.13 + Pinned 6-Wheel pytest + PINNED_RUNTIME_MANIFEST_SHA256 + AppContainer RX ACL + Job Object`) temel olarak sağlamdır ve **Adım 17.1B-3A-Çekirdek (`runtime_staging.py` çekirdeği ve sentetik arşiv testleri) hemen başlatılabilir**.  
Ancak **gerçek çoklu-süreç / crash-orphan ACE temizliği (`N-B3-03`) ve tam çevrimdışı gerçek artifact doğrulaması** başlamadan önce bu incelemede ortaya çıkarılan **4 somut tasarım/operasyonel belirsizliğin** uygulama kurallarına net biçimde bağlanması zorunludur:

1. **`N-B3-03` Kilit Sırası Açığı (`Bölüm 6`):** Tasarımda `verify_staged_runtime` adımından *sonra* `LockFileEx(SHARED)` alınmaktadır (`satır 296`); bakım/silme işleminin doğrulama ile yarışmaması için `LockFileEx(SHARED)` **önce** alınmalıdır.
2. **`N-B3-03` Yetim ACE Tespit Çelişkisi (`HKCU\AppContainer\Mappings`):** Host çökmesi sonrası `DeleteAppContainerProfile` çalışmadığı için ölü profil `HKCU\...\AppContainer\Mappings` içinde **kalmaya devam eder**; dolayısıyla `satır 234`'teki "yalnız `Mappings`'te olmayan SID'leri sil" kuralı çökme-yetimi ACE'leri temizleyemez! Üstelik canlı süreç SID eşleşmesi için Win32 API'si (`EnumProcesses`/`Toolhelp` + `OpenProcessToken` + `TokenAppContainerSid`) Rev 3'te isimlendirilmemiştir.
3. **Rev 3 Metin İçi Küçük Tutarsızlıklar:** Başlık ve `5.1/5.2.D/5.2.G/5.2.H` güncellenmiş olsa da, `satır 175`, `301`, `306–309`, `313`, `317`'de önceki sürümden kalan ifadeler bulunmaktadır.
4. **Çevrimdışı Artifact Kaynak Yolu:** Çıktı runtime dizini (`%LOCALAPPDATA%\LocalAI\runtime_images\`) tanımlı iken, girdi çevrimdışı artifact dizininin kesin yolu ve gerçek 7 SHA-256 özeti (CPython zip + 6 wheel) henüz somutlaşmamıştır (`satır 374`).

---

## Bölüm A — `N-B3-03` (`prune_orphaned_runtime_aces`) 8 Soruluk İnceleme

### 1. `_ACTIVE_RUNTIME_LEASES` süreç içi mi, süreçler arası mı?
- **Tasarım referansı:** Bölüm `5.2.F` (`satır 245`), Bölüm `6` (`satır 296–297`), Bölüm `13` (`satır 408`).
- **Gerçek durum:** `_ACTIVE_RUNTIME_LEASES: dict[str, int]` **yalnız süreç içi (in-process)** bir Python sözlüğüdür (`_RUNTIME_STATE_LOCK` `RLock` ile korunur). Süreçler arası eşgüdüm için ayrı olarak `kernel32.LockFileEx` (`satır 246`) kullanıldığı belirtilmiştir.

### 2. İki ayrı Agent System host süreci aynı runtime'ı kullanırsa lease güvenliği nasıl sağlanıyor?
- **Tasarım referansı:** Bölüm `5.2.E` (`satır 233`), Bölüm `5.2.F` (`satır 246`), Bölüm `6` (`satır 295–297`).
- **Gerçek durum:** Tasarım, tüm host süreçlerinin ortak `runtime.lock` dosyası üzerinde çalışma süresince paylaşılan kilit (`LockFileEx(flags=0)` = shared lock), staging/prune/rollback sırasında ise özel kilit (`LockFileEx(LOCKFILE_EXCLUSIVE_LOCK = 0x00000002)`) almasına dayanır (`satır 246`).
- **Tespit edilen belirsizlik:** İki host süreci aynı runtime'ı kullanırken `prune_orphaned_runtime_aces` çağrılırsa `LockFileEx(EXCLUSIVE)` almayı bekleyecek mi, yoksa `LOCKFILE_FAIL_IMMEDIATELY` (`0x1`) ile bloklamadan mı dönecek? Rev 3 (`satır 233`) bu kilit bayrağını ve zaman aşımı politikasını belirtmemiştir. İkinci bir eksiklik: iki farklı host sürecinin *aynı* `runtime_dir` üzerinde farklı per-run profil SID'lerine `grant_runtime_readonly_acl` / `revoke_runtime_readonly_acl` çağırması (`SetNamedSecurityInfoW` okuyup yazma adımları arası) kendi içinde **read-modify-write DACL yarışı** oluşturur; dolayısıyla `grant_runtime_readonly_acl` ve `revoke_runtime_readonly_acl` çağrılarının da `runtime.lock` özel/kısa ACL kilidi veya adanmış bir `runtime_acl.lock` altında serileştirilmesi gerekir (Rev 3'te yalnız in-process `_RUNTIME_ACL_LOCK` ve genel `_RUNTIME_STATE_LOCK` yazılmış, cross-process ACL kilidi eksik bırakılmıştır).

### 3. `LockFileEx` hangi işlemler boyunca tutuluyor? Tam sıralama nedir?
- **Tasarım referansı:** Bölüm `5.1` (`satır 136–157`) ve Bölüm `6` (`satır 294–297`).
- **Rev 3'teki yazılı sıralama (`satır 296`):**
  1. `verify_staged_runtime(dst_dir)` *(ÖN-KOŞUL DOĞRULAMA)*
  2. `LockFileEx(SHARED)` + `_ACTIVE_RUNTIME_LEASES[id] += 1` *(LEASE EDİNME)*
  3. `grant_runtime_readonly_acl(dst_dir, profile_sid)` *(ACE EKLEME)*
  4. `run_in_appcontainer_job(...)` -> `CreateProcessW` -> `WaitForSingleObject` *(PROCESS LAUNCH & RUN)*
  5. `finally`: Reader Join -> Job Close -> `revoke_workspace_acl` & `revoke_runtime_readonly_acl` *(ACE KALDIRMA)* -> Profile Delete -> `_ACTIVE_RUNTIME_LEASES[id] -= 1` & `UnlockFileEx` *(LEASE RELEASE)*
- **Tespit edilen kilit sırası açığı:** `satır 296`'da `verify_staged_runtime` (`adım 1`) `LockFileEx(SHARED)` alınmadan (`adım 2`) önce çalıştırılmaktadır. Eğer başka bir süreç tam o anda `prune_old_runtimes` (özel kilit ile) çalıştırırsa doğrulanmakta olan imajı silebilir! **Düzeltilmesi gereken kural:** `LockFileEx(SHARED)` + `_ACTIVE_RUNTIME_LEASES` artışı `verify_staged_runtime` **öncesinde** alınmalı ve çıkışta en son bırakılmalıdır.

### 4. `HKCU\AppContainer\Mappings` kaydı gerçek süreç canlılığını kanıtlamak için yeterli mi?
- **Tasarım referansı:** Bölüm `5.2.E` (`satır 233–234`) ve Bölüm `13` (`satır 414`).
- **Kesin Cevap:** **HAYIR — Yeterli değildir ve çökme sonrası yetim temizliğini bozar.**
  1. `HKCU\Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppContainer\Mappings\<SID>` yalnızca profilin Windows'ta *kayıtlı* olduğunu gösterir; altında canlı bir süreç çalışıp çalışmadığını kanıtlamaz.
  2. Daha kritik olarak: host süreç aniden çökerse (`SIGKILL`/Taskkill/güç kesintisi), `finally` içindeki `delete_appcontainer_profile` çalışmadığı için ölü koşunun profili `HKCU\...\AppContainer\Mappings` içinde **kalmaya devam eder**. Rev 3 `satır 234` *"yalnızca aktif profil lease'inde ve HKCU `AppContainer\Mappings` kaydında artık bulunmayan yetim ACE'ler temizlenir"* ve `satır 414` *"HKCU `Mappings`'te ve aktif lease'lerde olmayan ölü `S-1-15-2-*` ACE'leri kaldırılır"* dediğinden, **çökme-yetimi profil `Mappings`'te durduğu sürece `prune_orphaned_runtime_aces` o yetim ACE'yi hiç silemez!**
  *(Tersine, yalnız "şu an hiçbir aktif AppContainer sürecinin token'ında bulunmayan ve aktif in-process `_ACTIVE_PROFILE_LEASES` içinde olmayan `AgentSystem.AC.*` kaynaklı `S-1-15-2-*` ACE'leri + profilleri" hedeflenmelidir; oysa bunu yapmak için Soru 5'teki canlı süreç taraması gereklidir.)*

### 5. ACE silmeden önce SID ile çalışan süreçlerin ilişkisi Windows API üzerinden nasıl doğrulanıyor?
- **Tasarım referansı:** Bölüm `5.2.E` (`satır 233`: yalnızca parantez içinde `"(ve mevcut HKCU AppContainer Mapping kayıtları + çalışan süreç eşleşmeleri)"`).
- **Gerçek durum:** **Rev 3 tasarım belgesinde çalışan süreçlerin AppContainer SID'ini okumak için kullanılacak hiçbir Windows API'si tanımlanmamıştır.**
- **Gerekli teknik yöntem (uygulama öncesi netleştirilmelidir):** Güvenli temizlik için yalnız:
  - Seçenek 5a (**Tekil-Host Kilit Modeli — Basit & Güvenli**): `prune_orphaned_runtime_aces`, `runtime.lock` üzerinde `LOCKFILE_EXCLUSIVE_LOCK` (`LOCKFILE_FAIL_IMMEDIATELY`) alabildiğinde (yani **başka hiçbir host süreci aktif değilken**) ve mevcut süreçte `_ACTIVE_RUNTIME_LEASES == 0` / `_ACTIVE_PROFILE_LEASES` boşken çalışır. Bu anda **hiçbir** Agent System sandbox süreci çalışıyor olamaz (tüm Job Object'ler `KILL_ON_JOB_CLOSE` taşır). Yine de ek güvenlik olarak Win32 süreç taraması yapılırsa: `CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS)` → her PID için `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` → `OpenProcessToken(TOKEN_QUERY)` → `GetTokenInformation(TokenIsAppContainer)` (`29`) & `GetTokenInformation(TokenAppContainerSid)` (`31`). Herhangi bir AppContainer sürecinde erişim reddi (`ERROR_ACCESS_DENIED`) veya okuma hatası alınırsa belirsiz SID'e karşı **fail-closed** davranılıp ACE silinmez!

### 6. Host süreç aniden kapanırsa lease ve ACL temizliği nasıl toparlanıyor?
- **Tasarım referansı:** Bölüm `5.2.F` (`satır 250`) ve Bölüm `5.2.E` (`satır 235`).
- **Gerçek durum:**
  - `LockFileEx` dosya kilidi Windows çekirdeği tarafından süreç sonlandığında otomatik serbest bırakılır (`satır 250`), `_ACTIVE_RUNTIME_LEASES` bellek içi olduğu için sıfırlanır.
  - **Eksik nokta:** Yukarıdaki Q4 nedeniyle `HKCU\...\AppContainer\Mappings` içindeki yetim profil kaydı ve `runtime_dir` üzerindeki yetim ACE'nin temizlenmesi tasarlandığı haliyle çalışmaz; çünkü `Mappings`'ten profil hiç silinmediği için `satır 234` koşulu onu "hala kayıtlı" sayıp atlayacaktır. (Çözüm: bakım adımı `LockFileEx(EXCLUSIVE)` + canlı `TokenAppContainerSid` taraması + `AgentSystem.AC.*` ad/prefiks kapsamı veya profil takip dosyası kullanarak hem yetim profili hem yetim ACE'yi temizlemelidir.)

### 7. Temizlik sırasında yeni bir process launch veya runtime lease başlatılması mümkün mü?
- **Tasarım referansı:** Bölüm `5.2.E` (`satır 233`) ve Bölüm `6` (`satır 296–297`).
- **Gerçek durum:**
  - Aynı host sürecinde: `_RUNTIME_STATE_LOCK` (`RLock`) temizlik boyunca tutulduğu için aynı anda başka thread lease alamaz.
  - Ayrı host süreçlerinde: eğer her doğrulama `LockFileEx(SHARED)`'i **doğrulama ve `grant_runtime_readonly_acl` öncesinde** alırsa (`Q3`'teki düzeltme uygulanırsa), `prune_orphaned_runtime_aces` `LockFileEx(EXCLUSIVE)` tuttuğu süre boyunca yeni bir process launch/lease başlayamaz. Mevcut `satır 296` sırası düzeltilmezse `verify_staged_runtime` adımında yarış penceresi açıktır.

### 8. Belirsiz durumda ACE silmek yerine fail-closed davranışı garanti mi?
- **Tasarım referansı:** Bölüm `5.2.E` (`satır 235`) ve Bölüm `13` (`satır 414`).
- **Gerçek durum:** DACL okuma/yazma/kilit hatasında `AppContainerAclError` fırlatılması ve ACL gevşetmesine düşülmemesi (`satır 235`) tanımlanmıştır. **Ancak** süreç token tarama veya lock-busy (`LOCKFILE_FAIL_IMMEDIATELY`) belirsizliğinde "ACE silmeme / fail-closed" kuralı Rev 3'te açıkça kod sözleşmesine bağlanmamıştır; ayrıca yukarıdaki Q4 mantık hatası yüzünden ölü ACE'lerin birikmesi engellenemeyebilir (güvenlik açığı yaratmaz ama zamanla DACL doluluğu DoS'una yol açabilir).

---

## Bölüm B — Tutarlılık Kontrolü

### Önceki `check consistency and git state` Exit Code 1 Notu
- Önceki revizyon turunda ilk çalıştırılan PowerShell komutu, çift tırnaklı `-Pattern "cache_dir|...|extra_env=\{\"PYTEST_DISABLE"` ifadesindeki iç çift tırnak nedeniyle PowerShell sözdizimi hatasıyla (`Command exited with code 1`: `The string is missing the terminator: ".`) başarısız olmuştur.
- Hemen ardından tek tırnaklı düzeltilmiş komut (`-Pattern 'cache_dir|DLLs\\|RuntimeReader|msvcrt|extra_env=\{"PYTEST_DISABLE'`) **`Command exited with code 0`** ile koşulmuş ve çıktısı gözlemlenmiştir. Dolayısıyla ilk exit code 1 bir test/kod hatası değil kabuk tırnak hatasıdır; ayrıca **bu incelemede** Rev 3 dosyası yeniden bağımsız olarak taranıp okunmuştur (`Command exited with code 0`).

### Rev 3 İçinde Saptanan Metin / Kural Tutarsızlıkları

1. **`-I -B -X utf8` eksikleri (`N-B3-01` kısmi kalıntıları):**
   - `satır 175`: `Real Windows (python.exe -I -m pytest ...)` yazıyor (`-B -X utf8` unutulmuş; oysa `satır 403`'te eklenmiş).
   - `satır 306`, `307`, `308`, `309` (`Bölüm 7 Threat Model` #2, #3, #4, #5): hâlâ `python.exe -I` / `-I` yazıyor (`-B -X utf8` eklenmemiş).
2. **`Bölüm 7 Threat Model` (`satır 301-317`) güncellenmemiş ifadeler:**
   - `satır 301`: başlık hâlâ `(13 Saldırı Vektörü — Rev 2)` yazıyor.
   - `satır 313` (`Threat #9` — **Doğrudan Kural Çelişkisi**): `Case-insensitive PYTHON* (varsayılan 2 sabit hariç) ve PYTEST_* reddi` ifadesi yer alıyor; oysa Bölüm `5.2.H` (`satır 283`) `PYTHONUTF8`, `PYTHONDONTWRITEBYTECODE` dahil **tüm** `PYTHON*` anahtarlarının `extra_env` üzerinden verilmesini kesin yasaklar!
   - `satır 317` (`Threat #13`): önerilen kontrol sütununda `-p no:cacheprovider`, `--import-mode=importlib` ve `<ws>` belirtilmemiş.
3. **Tutarlı ve korunan alanlar:**
   - `PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` (`N-B3-02`): Bölüm `5.1` (`satır 145–146`), Bölüm `5.2.D` (`satır 217`), Bölüm `5.2.G` (`satır 264`), Bölüm `5.2.H` (`satır 280–285`), Bölüm `8` (`satır 332`) ve Bölüm `11` (`satır 385`) arasında **tamamen tutarlıdır**.
   - `cache_dir` (`N-B3-04`) yalnız "verilmemesi gerektiği" uyarısı olarak geçmektedir (`satır 22`, `214`, `337`, `382`, `415`); aktif argüman olarak kalıntısı yoktur.
   - `DLLs\` (`F-B3-02`), `RuntimeReader` (`F-B3-05`), `msvcrt` (`F-B3-06`) yalnız "kaldırıldığı/olmadığı" açıklamalarında geçmektedir.
   - `F-B3-01 .. F-B3-09` ve `N-B3-01 .. N-B3-05` temel kararlarının tamamı korunmuştur.

---

## Bölüm C — 3A Hazırlık Koşulları

1. **Yerel çevrimdışı artifact dizininin kesin yolu tanımlı mı?**
   - **HAYIR.** Çıktı (staged) runtime dizini tanımlıdır (`%LOCALAPPDATA%\LocalAI\runtime_images\` veya `AGENT_RUNTIME_ROOT` — `satır 93, 125`), ancak **girdi** çevrimdışı artifact dizininin kesin yolu (ör. `AGENT_RUNTIME_ARTIFACTS_DIR` veya repo içi/dışı sabit `runtime_artifacts\` konumu) Rev 3'te (`satır 374`) henüz kesin adlandırılmamıştır.
2. **CPython embeddable ZIP ve 6 wheel için sürüm/SHA-256 doğrulama yöntemi yeterince kesin mi?**
   - **Yöntem kesin, gerçek digest değerleri henüz eksik:** `hmac.compare_digest` ile zip + 6 wheel SHA-256 kontrolü ve `PINNED_RUNTIME_MANIFEST_SHA256` yöntemi (`satır 165–173, 193–200`) tekniken kesindir; ancak `python-3.13.15-embed-amd64.zip`, 6 wheel ve nihai `runtime_manifest.json` dosyasının gerçek hex SHA-256 değerleri ancak gerçek artifact'lar temin edildiğinde doldurulabilir.
3. **Artifact bulunamazsa fail-closed davranışı açık mı?**
   - **EVET.** `satır 84, 173, 380` eksik/hash-uyumsuz artifact durumunda konak `.venv`'e veya internete çıkmadan fail-closed `RuntimeIntegrityError` fırlatılmasını kesin olarak tanımlar.
4. **Artifact henüz mevcut değilse 3A nasıl bölünmelidir?**
   - **Hemen uygulanabilir (`3A-Çekirdek` — Sentetik Zip/Wheel Fixtures ile):**
     - `runtime_staging.py` modülü: sürüm/digest spec şeması (gerçek artifact'lar için yapılandırılabilir/doldurulabilir), girdi artifact dizini konumu (`AGENT_RUNTIME_ARTIFACTS_DIR` + varsayılan yol), güvenli Zip-Slip-free çıkarıcı, düz embeddable `python313._pth` & `bootstrap\` üreticisi, kanonik `runtime_manifest.json` + `verify_staged_runtime` (`strict=True`), Windows `LockFileEx(SHARED/EXCLUSIVE)` (verify *öncesinde* shared lock alacak şekilde), `_ACTIVE_RUNTIME_LEASES`, var olmayan hedef dizine atomik `os.replace`, `active_runtime.json` atomik güncelleme, crash recovery (`.staging_*` temizliği) ve `Grup A` birim testlerinin tamamı (sentetik test zip + wheel fixture'ları ile).
   - **Gerçek artifact sağlanmasını beklemeli (`3A-Artifact Pinning` + `3B/3C Real Windows`):**
     - Resmî `python-3.13.15-embed-amd64.zip` ve 6 pure-Python wheel dosyasının (`pytest==9.2.0`, `pygments==2.21.0`, `pluggy==1.7.0`, `packaging==26.4`, `iniconfig==2.3.1`, `colorama==0.4.6`) gerçek SHA-256 hash'lerinin koda pinlenmesi ve bunlardan üretilen `PINNED_RUNTIME_MANIFEST_SHA256` sabitinin hesaplanması.
     - Gerçek Windows 11 Home AppContainer altında `python.exe -I -B -X utf8` & `pytest` yürütme testleri (`Grup C`).

---

## Nihai Karar, Zorunlu Koşullar ve Açık Riskler

### Karar: **`CONDITIONAL GO`**

3A-Çekirdek (`runtime_staging.py` + `Grup A` birim testleri) başlatılabilir; **ancak** `3A-Tamamlama` ve `3B` (`prune_orphaned_runtime_aces`) aşamaları için şu **4 zorunlu teknik koşul** kodlama sözleşmesine alınmalıdır:

1. **Kilit Sırası (`N-B3-03` / Q3):** Doğrulama yarışını önlemek için `LockFileEx(SHARED)` + `_ACTIVE_RUNTIME_LEASES` **her zaman `verify_staged_runtime` öncesinde** alınmalı; `grant_runtime_readonly_acl` ve `revoke_runtime_readonly_acl` de cross-process kilit altında serileştirilmelidir (`Q2`).
2. **Yetim ACE & Profil Tespit Mekanizması (`N-B3-03` / Q4–Q6):** `HKCU\...\AppContainer\Mappings` çökme sonrası canlılık kanıtı olarak **kullanılmamalıdır**. `prune_orphaned_runtime_aces` yalnızca `LockFileEx(LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY)` alınabildiğinde + `_ACTIVE_RUNTIME_LEASES == 0` olduğunda + Win32 `CreateToolhelp32Snapshot` / `OpenProcessToken` / `GetTokenInformation(TokenIsAppContainer, TokenAppContainerSid)` taramasında aktif hiçbir AppContainer sürecinde görünmeyen `S-1-15-2-*` ACE'lerini kaldırmalı; herhangi bir kilit/process-token belirsizliğinde **hiçbir ACE silmeden fail-closed** kalmalıdır.
3. **Çevrimdışı Artifact Girdi Yolu ve Gerçek Digest'ler (`Bölüm C`):** `AGENT_RUNTIME_ARTIFACTS_DIR` (veya sabit varsayılan yerel `runtime_artifacts\` dizini) netleştirilmeli; gerçek CPython 3.13.15 embeddable zip + 6 wheel temin edilip gerçek SHA-256 değerleri + `PINNED_RUNTIME_MANIFEST_SHA256` pinlenmeden gerçek Windows entegrasyonu (`3B`/`3C`) geçilmiş sayılmamalıdır.
4. **Rev 3'teki Küçük Metin Tutarsızlıkları (`Bölüm B`):** Uygulama sırasında `Threat #9` (`extra_env` içinde **tüm** `PYTHON*` yasak) ve tüm giriş noktalarında `-I -B -X utf8` kuralı esas alınmalıdır.

### Açık Riskler
- Yetim ACE birikimi düzeltmesi (`Koşul 2`) doğru Win32 token taraması olmadan yazılırsa, çökme sonrası ACE'ler temizlenmeyebilir (güvenlik düşüşü yapmaz ama uzun vadede DACL sınırı doldurabilir).
- Non-admin Windows 11 Home ortamında `%LOCALAPPDATA%` dizinine dış konak süreçlerin müdahale edebildiği milisaniyelik TOCTOU riski işletim sistemi kullanıcı sınırından dolayı sıfırlanamaz; AppContainer içi süreçlere karşı ise `RX` ACL tam koruma sağlar.
- Gerçek `python-3.13.15-embed-amd64.zip` + 6 wheel henüz diskte açılıp AppContainer içinde çalıştırılmadığı için tüm çalışma zamanı uyumluluğu henüz kâğıt üzerindeki analizdir; nihai kanıt `3B/3C` gerçek Windows testleriyle alınacaktır.

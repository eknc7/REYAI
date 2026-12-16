# Phase 19 — Architecture Decisions Pending User Approval

**Tarih:** 2026-12-03  
**Repo:** `M:\LocalAI\agent_system` (`phase17.1-job-object` @ `7a0f10b4e09c77a277c489ec2e99f5074fcc8194`)  
**Kural:** Bu belgedeki hiçbir mimari karar Phase 19 içinde kullanıcı onayı olmadan uygulanmamıştır. Her karar için kanıt, risk, atlatma/kenar durumları ve önerilen karar sırası aşağıdadır.

---

## 1. `AUDIT-04b` — Doğrudan REPL `write` / `replace` (`from_router=False`) Politikası

**Kod Konumu:** `main.py:1188-1224` (`write` / `replace`) -> `main.py:990-1111` (`_run_planned_change(..., validate_llm_plan=from_router)`).

### 1.1 Mevcut Kontrol Karşılaştırması (`from_router=True` vs `from_router=False`)

| Güvenlik Kontrolü | Router Yolu (`ask`, `from_router=True`) | Doğrudan REPL (`from_router=False`) | Risk / Fark |
|---|---|---|---|
| Onay atlama bayrakları (`--yes`, `-y`, `--force`) | Engelli (`main.py:1189,1208`) | Engelli (`main.py:1189,1208`) | Eşit |
| Emergency Stop & Read-Only (4 nokta dahil `apply_plan`) | Etkin | Etkin | Eşit |
| Allowlist / `readonly_dirs` / Protected Paths / Reparse / ADS / Traversal | Etkin (`file_ops.py:223-276`) | Etkin (`file_ops.py:223-276`) | Eşit |
| Unified Diff Önizleme + `confirm_with_user("evet")` | Etkin | Etkin | Eşit |
| TOCTOU SHA-256 + `O_EXCL` + `msvcrt.locking` + Yedek/Undo | Etkin | Etkin | Eşit |
| Redacted `TaskLogger` | Etkin | Etkin | Eşit |
| `validate_pending_write` (`ValidationGate` + `.pth`/`sitecustomize.py`/`pytest.ini` reddi) | **ZORUNLU** (`main.py:1017-1054`) | **ATLANIYOR** (`validate_llm_plan=False`) | **ORTA** |
| Tek kullanımlık RAM `ApprovalGate` fiş muhasebesi | **ZORUNLU** (`main.py:1080-1091`) | **ATLANIYOR** (`router_tid is None`) | **DÜŞÜK-ORTA** |

### 1.2 Model 1 vs Model 2 vs Model 3 (Ve Model 3'e Yönelik Eleştirel Sorgulama)

- **Model 1 — Mevcut davranışı koru (`from_router=False` doğrulamasız):**
  - *Avantaj:* Düz metin/not yazımında sıfır sürtünme, mevcut tüm REPL testleri değişmez.
  - *Risk:* İnsan doğrudan `write "ws/sitecustomize.py" ...` veya `write "ws/pytest.ini" ...` yazarak sonraki `code_validator` sandbox oturumlarını bozabilecek/enjeksiyon üretebilecek dosya bırakabilir; RAM `ApprovalGate` iz kaydı oluşmaz.
- **Model 2 — Tüm doğrudan REPL yazmalarını merkezi `ValidationGate` + `ApprovalGate` zincirine al:**
  - *Avantaj:* Tüm sistemde tek tip, istisnasız güvenlik zinciri; dosya türüne dayalı sınıflandırma atlatması mümkün olmaz.
  - *Risk:* Production Gate (`0/15`) açıkken `.py` dosyalarının `validate_pending_write` yolu CPython 3.13.15 sandbox eksikliği yüzünden doğrudan kullanıcı yazmasını bloke eder; düz metin/not yazmada ek sürtünme ve mevcut `test_phase3.py` / `test_phase_b_emergency_stop.py` doğrudan REPL yazma testlerinde güncelleme gerekir.
- **Model 3 — Ayrı ve açık doğrudan-REPL politikası (dosya türü + RAM ApprovalGate):**
  - *Tasarım:* Her doğrudan yazmada RAM `ApprovalGate` fişi kullanılır; `.pth`, `sitecustomize.py`, `usercustomize.py`, `pytest.ini`, `pyproject.toml`, `setup.cfg`, `tox.ini` ve yürütülebilir betikler (`.bat`, `.cmd`, `.ps1`, `.exe`, `.dll`) engellenir; `.txt`/`.md`/`.json` hızlı geçer; `.py` dosyaları en azından statik AST/sözdizimi kontrolünden geçer.
  - **Model 3'e Yönelik Eleştirel Sorgulama ve Atlatma Kenar Durumları (Phase 19 İtirazları):**
    1. *Uzantı/İçerik Atlatması:* Uzantısız veya `.txt` uzantılı dosya yazılıp sonradan `replace`/harici araçla import edilebilir; `conftest.py` veya `__init__.py` gibi enjeksiyon-hassas Python dosyaları yalnız `.pth`/`sitecustomize.py` kara listesinde değilse kaçabilir!
    2. *Çok-parçalı `replace` Atlatması:* Bir `.py` veya `.json` dosyası ilk `write` ile geçerli yazılıp `replace` ile geçersiz/tehlikeli hâle getirilebilir — dolayısıyla politika hem `write` hem `replace` sonrası *nihai plan içeriğine* (`plan.new_content`) uygulanmalıdır.
    3. *Bakım Karmaşıklığı:* İki ayrı politika (`from_router=True` vs `from_router=False`) uzun vadede politika sapmasına (policy drift) yol açabilir.
  - **Öneri:** Kısa vadede (Production Gate kapanana dek) **Sertleştirilmiş Model 3** (kara listeye `conftest.py`, `.bat`/`.cmd`/`.ps1` eklenerek ve `plan.new_content` üzerinde AST/JSON doğrulaması + tüm doğrudan yazmalarda RAM `ApprovalGate` fişi ile); Production Gate (`15/15`) kapandığında ise **Model 2'ye geçiş** değerlendirilmelidir.

---

## 2. `ValidationProof` Yaşam Döngüsü ve TTL Seçenekleri

**Kod Konumu:** `approval_gate.py:118-237` (`ValidationProof`, `ValidationGate`).

| Seçenek | Mekanizma | Avantajlar | Riskler / Maliyet |
|---|---|---|---|
| **Seçenek A (Mevcut)** | RAM-only + tek kullanımlık `pop` + `revoke_all`/`revoke_thread` + TOCTOU hash + restart sıfırlaması | Sıfır saat bağımlılığı, 100% deterministik testler, sıfır clock-jump hatası | Onay penceresi saatlerce açık kalırsa kanıt RAM'de bekler (ancak dosya değişirse TOCTOU yakalar) |
| **Seçenek B** | Duvar saati TTL (`datetime.now(utc)` + `expires_at`) | İnsan-okunur son kullanma zamanı | **Tehlikeli:** NTP/kullanıcı saat geri alımı (clock rollback) kanıt ömrünü uzatabilir; saat ileri sıçraması geçerli onayı düşürür |
| **Seçenek C** | Monotonik saat TTL (`time.monotonic()` + ör. 300–600 sn tavan) | Clock rollback'e bağışık, sıfır NTP bağımlılığı, süreç içi tutarlı, serileştirilemez RAM-only doğasına tam uyumlu | Sistem uykusu (suspend/hibernation) sonrası monotonik davranış platforma göre değişebilir; zamanlı testler clock enjeksiyonu gerektirir |
| **Seçenek D (ÖNERİLEN)** | **Seçenek C (Monotonik TTL + enjekte edilebilir clock) + mevcut tek kullanımlık tüketim + revoke + TOCTOU** | En güçlü savunma derinliği; uzun süre bekleyen unutulmuş onay penceresi kendiliğinden geçersizleşir; clock rollback riski yok | Küçük kod eklemesi (`approval_gate.py`, ~25 satır) + 100% deterministik sahte-clock testleri |

- **Phase 19 Kararı:** Kritik/yüksek acil açık olmadığı için TTL **uygulanmadı**; Phase 21 için **Seçenek D (monotonik saat, ör. 600 sn varsayılan)** kullanıcı onayına sunulur.

---

## 3. Windows Job Object Düşük Riskli Bulgular (`windows_job.py`)

1. **`_close_handle_safe` (`windows_job.py:599-604`):**
   - *Gerçeklik:* Doğrulandı (`except Exception: pass` — ayrıca `CloseHandle` dönüş değeri `0` ise loglanmıyor).
   - *Niyet:* Ana istisnayı gizlememek için bilinçli koruyucu sarmalayıcıdır; `test_win_real_no_handle_or_resource_leaks` canlı handle sızıntısı olmadığını doğrulamaktadır.
   - *Öneri (Düşük Risk):* İstisna fırlatmadan `_LOGGER.warning(...)` ile `CloseHandle == 0` / hata durumunu sınıflandırıp kaydetmek (ana hatayı bastırmadan gözlemlenebilirlik sağlar).
2. **`JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION` (`windows_job.py:607-612`):**
   - *Gerçeklik:* Doğrulandı; şu an `ACTIVE_PROCESS | PROCESS_MEMORY | JOB_MEMORY | KILL_ON_JOB_CLOSE` set edilir.
   - *Öneri (Düşük Risk):* `JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION (0x00000400)` bayrağını eklemek, Windows Error Reporting (WER) diyalogunun alt süreci asılı bırakmasını engeller; canlı Windows Job Object testiyle doğrulanmalıdır.

---

## 4. AppContainer ve ACL Kalan Hususlar (`windows_appcontainer.py`)

- **Canlı OS Doğrulaması:** 26 gerçek Windows OS testi (`test_win_real_*`) AppContainer profili (`CapabilityCount=0`, Low IL), RX runtime ACL, RWX workspace ACL, cross-SID izolasyonu, ağ izolasyonu ve orphan ACE prune mekanizmalarını sentetik süreçlerle doğrulamıştır.
- **Kalan Gerçek Eksik:** Henüz gerçek **CPython 3.13.15 `python.exe`** + 6 pinned wheel ile canlı AppContainer altında yürütme (`PG-08..PG-14`) yapılamamıştır. Gerçek CPython ikilisinin DLL yükleme zinciri (`python313.dll`, `vcruntime140.dll`, `python313._pth`, `Lib/site-packages`) yalnız gerçek bundle ile kanıtlanabilir.
- **Düşük Riskli Operasyonel Not:** `FileOperations` ve `windows_job` arasındaki karantina kurtarma (`reconcile_quarantined_executions()`) henüz bir REPL bakım komutu olarak sunulmamıştır (`safety` komutu yalnız sayısını gösterir).

---

## 5. Production Gate (`PG-01..PG-15`) Artifact Gereksinimleri ve `0/15 -> 15/15` Bağımlılık Grafiği

`runtime_staging.py:PRODUCTION_RUNTIME_SPEC` (`python_version="3.13.15"`, `arch="amd64"`, `max_extracted_files=2500`, `max_extracted_bytes=83886080`) için gereken **7 resmi dosya** (`C:\Users\ekncj\AppData\Local\LocalAI\runtime_artifacts` veya `AGENT_RUNTIME_ARTIFACTS_DIR` — şu an dizin yok, 7/7 eksik, 8/8 hash `None`):

1. `python-3.13.15-embed-amd64.zip` (`python.org` resmi + GPG/Sigstore)
2. `pytest-9.2.0-py3-none-any.whl` (PyPI + SHA-256/attestation)
3. `pygments-2.21.0-py3-none-any.whl` (PyPI + SHA-256/attestation)
4. `pluggy-1.7.0-py3-none-any.whl` (PyPI + SHA-256/attestation)
5. `packaging-26.4-py3-none-any.whl` (PyPI + SHA-256/attestation)
6. `iniconfig-2.3.1-py3-none-any.whl` (PyPI + SHA-256/attestation)
7. `colorama-0.4.6-py2.py3-none-any.whl` (PyPI + SHA-256/attestation)

```text
[Kullanıcı İndirme / Yerleştirme Onayı]
   -> PG-01 (CPython 3.13.15 kaynağı) + PG-04 (6 resmi wheel)
      -> PG-02 (GPG/Sigstore/SHA-256 resmi imza doğrulama kaydı)
         -> PG-03 (embeddable SHA-256 pin) + PG-04 (6 wheel SHA-256 pin)
            -> PG-05 (gerçek bundle kanonik runtime_manifest.json SHA-256 pin)
               -> PG-06 (stage_runtime + PE python.exe bütünlük) + PG-07 (-I -B -X utf8 smoke)
                  -> PG-08 (AppContainer Low IL python.exe) + PG-09 (çok-dosyalı pytest, 0 .venv sızıntısı)
                     -> PG-10 (RX runtime WinError 5) + PG-11 (RW workspace / dış yol WinError 5)
                     -> PG-12 (CPython sonsuz döngü + torun süreç timeout)
                     -> PG-13 (parent TerminateProcess + LockFileEx) -> PG-14 (orphan ACE prune)
                        -> PG-15 (Bağımsız Final Production Security Audit -> GO)
```

---

## 6. Önerilen Karar Sırası (Kullanıcı İçin)

1. **Karar 1 (En Yüksek Etki — Phase 22 Blocker'ı Açar):** Resmi 7 çevrimdışı artifact'ı `AGENT_RUNTIME_ARTIFACTS_DIR` klasörüne yerleştirmek (veya ajan için tek seferlik resmi indirme/doğrulama izni vermek) + GPG/Sigstore/SHA-256 kaynak kayıtlarını onaylamak.
2. **Karar 2 (Phase 20 — Günlük Kullanım Güvenliği):** `AUDIT-04b` için Model 1 / Model 2 / **Sertleştirilmiş Model 3** seçimi.
3. **Karar 3 (Phase 21 — Savunma Derinliği):** `ValidationProof` monotonik TTL (Seçenek D, 600 sn) ve `windows_job.py` 2 düşük riskli iyileştirme (`_close_handle_safe` uyarı logu + `DIE_ON_UNHANDLED_EXCEPTION`) onayı.
4. **Karar 4 (Depo Yönetimi):** Mevcut 23 modified + untracked çalışmanın gözden geçirilip kontrollü Git commit'e alınması.
5. **Karar 5 (Gelecek Fazlar 25–32):** Production Gate `15/15` sonrası canlı araştırma domain allowlist politikası ve salt-okunur dış bağlayıcı (e-posta/takvim/GitHub) öncelik sırası.

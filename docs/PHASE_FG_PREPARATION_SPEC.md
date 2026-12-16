# Faz F & Faz G Yerel Hazırlık Spesifikasyonu (Arayüz, Politika ve Güvenlik Sınırları)

**Referans:** `PERSONAL_AI_AGENT_SYSTEM_MASTER_PLAN.md §7 (Faz F: F1–F3)` ve `§8 (Faz G: G0–G4)`  
**Durum:** Yalnızca yerel arayüz, veri şeması, politika motoru ve mock/negatif test hazırlığı tamamlandı. **Gerçek OAuth, e-posta, takvim, GitHub bağlantısı veya otonom dış eylem başlatılmamıştır.**

---

## 1. Faz F — Dış Entegrasyon Hazırlık Sınırları (`integration_contracts.py`)

### F1: Bağlantı ve Kimlik Güvenliği
- Her sağlayıcı (`email`, `calendar`, `github`) bağımsız `ScopedCredentialStatus` nesnesine sahiptir.
- Ham OAuth token / API anahtarı kesinlikle bu nesnelere veya model bağlamına verilmez; yalnızca `vault://...` opak referansı kabul edilir (`assert_no_forbidden_secrets` ile doğrulanır).
- Model yalnızca `masked_model_view()` üzerinden maskeli bağlantı durumunu görür.
- Varsayılan bağlantı kipi **`read_only_default=True`** ve varsayılan yürütücü **`DisabledExternalConnector`** (fail-closed) olarak tanımlıdır.

### F2: E-posta Politikası
1. Gelen tüm e-postalar `EmailMessageView` içinde `UntrustedContent(content_kind="email", trust_boundary="DATA_ONLY_NEVER_EXECUTE")` zarfıyla sarılır; prompt injection sinyalleri tespit edilir ancak talimat kabul edilmez.
2. Otomatik yanıt (`auto_reply_allowed=False`) kod seviyesinde engellenmiştir.
3. Gönderim (`EmailSendDraft`) **`R4`** yetki sınıfındadır; alıcı (`to`), `cc`, `bcc`, ek dosya adları/boyutları/SHA-256 özetleri, konu ve son gövde `approval_preview()` ile kullanıcıya eksiksiz sunulmadan ve onaylanan önizleme birebir eşleşmeden gönderim gerçekleşmez.

### F3: Takvim ve GitHub Politikası
- Takvim etkinliği (`CalendarEventDraft`) ile GitHub issue/PR oluşturma (`GitHubActionDraft`) **`R4`** onay gerektirir.
- GitHub `merge` ve `delete_branch` işlemleri **`R5`** sınıfındadır ve çift kullanıcı onayı (`double_confirmed_for_r5=True`) olmadan reddedilir.

---

## 2. Faz G — Kısıtlı Otonomi Politika Motoru (`autonomy_policy.py`)

| Seviye | İzin Verilen En Yüksek Risk | Zorunlu Sınırlar |
|---|---|---|
| **G0** | `R0` | Yalnız sohbet ve salt-okunur gözlem. |
| **G1** | `R1` | Taslak, plan ve kaynaklı rapor üretimi (yan etki yok). |
| **G2** | `R1` | Önceden tanımlı R0/R1 rutinleri, görünür audit; R2+ kapalı. |
| **G3** | `R2..R5` | R2+ her adımda açık kullanıcı onayı; R2 kod/dosya yazmada `ValidationGate` zorunlu. |
| **G4** | `R2..R5` | Sürekli öneri/izleme; tüm dış etkiler yine ayrı açık onaylı (`R5` çift onaylı) ve `production_gate_ready=True` şartına bağlıdır. |

**Değişmez Güvenlik Kuralı:** `EmergencyStopController` (kill switch / read-only) ve `ValidationGate`, hiçbir otonomi seviyesi (`G0..G4`) veya kullanıcı onayı ile atlanamaz.

---

## 3. Bilerek Bekletilen Kullanıcı Yetki Kapıları

Aşağıdaki işlemler kullanıcı açık onayı, hesap/OAuth kurulumu ve `PG-01..PG-15` tamamlanana kadar **devre dışıdır**:
1. Gerçek OAuth uygulama kaydı, gizli anahtar kasası (vault) kurulumu ve token yetkilendirmesi.
2. Canlı e-posta gönderimi, takvim yazımı veya GitHub API (`push`, `PR`, `merge`, `branch delete`).
3. Üretim ortamında G2–G4 otonom dış eylem yürütmesi (`production_gate_ready=False` iken fail-closed reddedilir).

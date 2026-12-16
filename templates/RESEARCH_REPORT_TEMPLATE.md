# Kaynaklı Araştırma Raporu Şablonu (Faz C1)

## Metaveri (Zorunlu Veri Yönetişimi)
- **report_id:** `RES-YYYYMMDD-001`
- **source:** `local_research_pipeline`
- **created_at:** `YYYY-MM-DDTHH:MM:SS+00:00`
- **trust_level:** `verified_local | user_stated | tool_output | untrusted_external | model_inferred`
- **sensitivity:** `public | internal | confidential | restricted`
- **owner:** `user`
- **expires_at:** `YYYY-MM-DDTHH:MM:SS+00:00` *(veya null)*
- **deletable:** `true`
- **egress_used:** `false` *(ağ varsayılan kapalıdır)*

## 1. Araştırma Sorusu
- ...

## 2. Kaynak Planı
- Kaynak 1: ...
- Kaynak 2: ...

## 3. Güvenilmeyen Kaynak Alıntıları (`DATA_ONLY_NEVER_EXECUTE`)
| source_id | Başlık | Konum | Alınma Tarihi | Güven Seviyesi | Injection Sinyali |
|---|---|---|---|---|---|
| `S1` | ... | ... | ... | `untrusted_external` | `yok` |

## 4. Kaynaklı İddialar
| claim_id | İddia | Kaynaklar | Tarih | Güven (0..1) | Doğrulama Durumu |
|---|---|---|---|---|---|
| `C1` | ... | `S1` | `YYYY-MM-DD` | `0.80` | `corroborated` |

## 5. Çelişki Kontrolü ve Açık Bilinmeyenler
- **Çelişkiler:** ...
- **Açık bilinmeyenler:** ...

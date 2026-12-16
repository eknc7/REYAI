# Proje Teslimat Paketi Şablonu (Faz D3)

## Metaveri (Zorunlu Veri Yönetişimi)
- **project_name:** `<proje_adi>`
- **version:** `0.1.0`
- **source:** `local_delivery_pipeline`
- **created_at:** `YYYY-MM-DDTHH:MM:SS+00:00`
- **trust_level:** `verified_local`
- **sensitivity:** `internal`
- **owner:** `user`
- **expires_at:** `null`
- **deletable:** `true`
- **requires_r4_r5_approval_for_publish:** `true`

## 1. README Özeti ve Kurulum
- ...

## 2. Doğrulama / Test Komutları
```powershell
pytest -p no:cacheprovider -m "not live" -q
```

## 3. Bilinen Sınırlamalar
- ...

## 4. SBOM / Bağımlılık Listesi
| Paket | Sürüm | Lisans | SHA-256 / Durum |
|---|---|---|---|
| `...` | `...` | `...` | `...` |

## 5. Release Checklist (Commit / Push / PR / Yayınlama Ayrı R4/R5 Onaylıdır)
- [ ] Tüm unit/integration/security/regression testleri `0 failed` geçti.
- [ ] `git diff --check` exit `0` ve sır/token sızıntısı yok.
- [ ] Bağımsız denetim `GO` verdi.
- [ ] Commit / push / PR için ayrı kullanıcı onayı alındı.

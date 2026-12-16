# Tehdit Modeli Şablonu (Faz D1)

## Metaveri (Zorunlu Veri Yönetişimi)
- **model_id:** `TM-001`
- **source:** `local_security_design`
- **created_at:** `YYYY-MM-DDTHH:MM:SS+00:00`
- **trust_level:** `verified_local`
- **sensitivity:** `internal`
- **owner:** `user`
- **expires_at:** `null`
- **deletable:** `true`

## 1. Güven Sınırları (Trust Boundaries)
- Güvenilmeyen veri (`DATA_ONLY`) <-> Ajan orkestrasyonu
- Kod/test yürütme (AppContainer + Job Object) <-> Konak sistem
- RAM onay/doğrulama kapıları <-> Kalıcı disk / SQLite

## 2. Tehdit Tablosu
| threat_id | Varlık (Asset) | Aktör | Saldırı Vektörü | Etki | Azaltma (Mitigation) | Doğrulama Testi | Kalan Risk |
|---|---|---|---|---|---|---|---|
| `T-01` | ... | ... | ... | ... | ... | ... | `Düşük` |

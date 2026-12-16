# Proje Görev Grafiği (DAG) Şablonu (Faz D1)

## Metaveri (Zorunlu Veri Yönetişimi)
- **graph_id:** `TG-001`
- **source:** `local_task_planner`
- **created_at:** `YYYY-MM-DDTHH:MM:SS+00:00`
- **trust_level:** `verified_local`
- **sensitivity:** `internal`
- **owner:** `user`
- **expires_at:** `null`
- **deletable:** `true`

## Görev Tablosu (Döngüsüz DAG)
| task_id | Başlık | Sahip Ajan | Risk Sınıfı | Yetki Sınıfı | Bağımlılıklar | Tahmini Kaynak | Doğrulama Testi | Geri Alma Planı |
|---|---|---|---|---|---|---|---|---|
| `T1` | PRD ve tehdit modeli | `research` | `R1` | `R1` | `-` | `10 adım` | `test_prd_schema` | Taslağı iptal et |
| `T2` | İzole kodlama | `coder` | `R2` | `R2` | `T1` | `3 deneme` | `pytest -q` | `file_ops.undo_last()` |

# REYAI PHASE F — HARDWARE & ADAPTIVE RESOURCE AUDIT

**Referans Donanım (Canlı):** Windows 11 AMD64, `NVIDIA GeForce RTX 4060 Laptop GPU` (`8188 MiB` VRAM), 32 GB RAM, 16 mantıksal CPU çekirdeği.

---

## 1. Gerçek Ölçümler vs. Simülasyon Ayrımı

| Test / Ölçüm | Tür | Gözlem |
|---|---|---|
| `nvidia-smi` + `psutil` (`qwen/qwen3.5-4b` yüklü) | **Canlı Telemetri** | `5808–5877 / 8188 MiB` VRAM (`~%71`), `15869 MiB` serbest RAM, `44°C`. |
| 1 ajan kapasitesi (`RAM=3200, VRAM_free=900`) | **Simülasyon** | `effective_parallel_capacity = 1` |
| 2 ajan kapasitesi (`RAM=5000, VRAM_free=1400`) | **Simülasyon** | `effective_parallel_capacity = 2` |
| 3 ajan kapasitesi (`RAM=18000, VRAM_free=4000`) | **Simülasyon** | `effective_parallel_capacity = 3` |
| Ani VRAM düşüşü (`VRAM_free=200, resident=False`) | **Simülasyon** | `effective_parallel_capacity = 1`, `oom_guard_active = True` |
| Kritik RAM (`RAM=1200`) | **Simülasyon** | `effective_parallel_capacity = 1`, `oom_guard_active = True` |
| Kuyruk & İptal & Kurtarma (`test_phase_e_adaptive_scheduler.py`) | **Entegrasyon Testi** | `LOW_RESOURCE` modunda 2. iş kuyruklandı (`waiting_count=1`), iptalde `RuntimeError`, kurtarmada yeniden paralel açıldı. |

---

## 2. Tespit Edilen Kaynak Yönetimi Bulguları (`F-RES-01`)
1. **Varsayılan `resident_model_loaded=True`:** `evaluate_capacity()` çağrısı varsayılan olarak modelin zaten VRAM'de olduğunu varsayar; henüz yüklenmemiş bir 7B modele geçişte gerçek boşaltma/yükleme maliyeti hesaba katılmaz.
2. **KV-Cache ve LM Studio `--parallel` Uyumsuzluğu:** `task-654` sırasında `5877/8188 MiB` VRAM kullanımda (`2311 MiB` boş) iken zamanlayıcı `sched_cap=3` hesaplamıştır. Gerçekte `ThreadPoolExecutor(max_workers=2)` en fazla 2 paralel iş açmıştır, ancak uzun bağlamlı (8192 token) eşzamanlı isteklerde gerçek KV-cache bellek artışı ölçülmemektedir.
3. **Model Swap Orkestrasyonu Eksik:** `ModelRouter` içinde `lms unload --all` mevcut olsa da `AdaptiveAgentScheduler` ve `ModelGateway` arasında otomatik model boşaltma/değiştirme köprüsü yoktur.

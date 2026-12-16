# REYAI PHASE F — RECOMMENDED ROADMAP (GELECEK GELİŞTİRME KARARLARI)

**Denetim Kararı:** **`READY WITH CONDITIONS`**

---

## §13 Üçlü Geliştirme Sınıflandırması

### Grup A — Mevcut Çekirdekle Mümkün (Yeni Mimari Gerektirmez)
- **F-UI-01:** `reyai_ui_server.py:chat()` içinde `three_agent_coordinator.execute()` çevrimdışı `ProviderError` yakalaması.
- **F-COORD-02:** `three_agent_runtime.py:_classify_intent()` Türkçe aksan normalizasyonu ve rework sonrası `execution_report` mesaj kaydı.
- **F-PERF-01:** `LMStudioAdapter.list_models()` kısa TTL önbelleklemesi (`<100 ms` UI yanıtı).
- **F-TEST-01:** Eski Phase 7–10 `@pytest.mark.live` testlerinin `qwen/qwen3.5-4b` uyumluluğu + headless Playwright UI testleri.

### Grup B — Önce Mimari Hazırlık Gerekiyor
- **F-SEC-01 (P0):** Süreç içi UI oturum belirteci (`X-REYAI-Session`) ve insan doğrulama meydan okuması olmadan `confirm_user=True` kabulünün kaldırılması.
- **F-COORD-01 (P1):** FATİH / SMYRAL / PHALYON için gerçek `ToolRegistry` / `FileOperations` / `pytest` araç yürütme döngüsü.
- **F-RES-01 (P1):** `AdaptiveAgentScheduler` <-> `ModelGateway` KV-cache & dinamik model unload/swap köprüsü.
- **F-EXT-01 (P1):** Mesleki/kişisel kullanım (Muhasebe Excel/PDF, Avukat, İşletme SOP) için Doküman Ingestion + Chunking + Yerel Embedding (`nomic-embed-text`) + Vektör RAG katmanı.
- **F-EXT-02 (P2):** `LocalModelRuntime` ABC (LM Studio, Ollama, llama.cpp, vLLM), `LinuxPlatformAdapter` ve genel GPU (CUDA/ROCm/DirectML/Metal) algılama sözleşmesi.

### Grup C — Ayrı Büyük Geliştirme Aşaması Gerekiyor (Şimdilik Durdurulmalı)
- **ModelFoundry Canlı Eğitim Altyapısı:** PyTorch / PEFT / QLoRA / GGUF quantization motoru ve ayrı güvenli eğitim ortamı.
- **Canlı Bulut Sağlayıcı & GPU Orkestrasyonu:** Kullanıcı API anahtarları ve ücretli GPU onayları sonrası canlı OpenAI/Anthropic/Gemini/Modal/RunPod/Lambda doğrulaması.
- **Proaktif Arka Plan Otomasyonu & Gerçek Computer Use:** Kalıcı zamanlayıcı daemon + gerçek OS GUI otomasyonu + macOS fiziksel cihaz imzalama/notarizasyon.

---

## Bundan Sonra Atılması Gereken En Doğru 3 Adım
1. **Güvenlik Sertleştirme (`F-SEC-01` + `F-UI-01`):** HTTP mutasyonlarına oturum/onay tokenı eklemek ve 3-ajan sohbet çevrimdışı hatasını düzeltmek.
2. **Gerçek Ajan Araçları (`F-COORD-01` + `F-COORD-02`):** SMYRAL'a okuma/analiz araçları, PHALYON'a kontrollü yazma+test yürütme ve FATİH'e gerçek doğrulama bağlamak.
3. **Altyapı Genişletme (`F-RES-01` + `F-EXT-01` + `F-EXT-02`):** KV-cache/model-swap köprüsü, yerel doküman RAG (`nomic-embed-text`) ve `LocalModelRuntime` (Ollama/llama.cpp) arayüzünü hazırlamak.

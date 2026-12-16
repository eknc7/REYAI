# REYAI PHASE F — TEST QUALITY & REGRESSION AUDIT (AUDIT G + H)

## 1. Test Envanteri & Kalite Ayrımı
- **Toplam Test Dosyası:** `61` (`tests/test_*.py`)
- **Mock / Monkeypatch Kullanan Dosyalar:** `41 / 61` (`MockLLMClient` veya `monkeypatch`)
- **Canlı `1234` Referansı İçeren Dosyalar:** `32` (çoğu mock/loopback veya `check_health()` sonrası skip)
- **Tarayıcı DOM / Playwright E2E:** **0** (yalnızca backend HTTP API testleri + statik XSS grep mevcut; gerçek tarayıcıda buton/CSS/State render testi yok).

| Test Türü | Durum | Gerçek Kullanıcı Senaryosu Karşılığı |
|---|---|---|
| Unit & Security Contracts | Güçlü | Çekirdek mantık ve saldırı vektörlerini doğrular. |
| Loopback & HTTP API Entegrasyonu | İyi | `ReyaiHTTPServer` uç noktalarını doğrular (`F-UI-01` eksik senaryo hariç). |
| Canlı LM Studio (`qwen/qwen3.5-4b`) | Doğrulandı | Phase D (`test_phase_d_live_lmstudio.py`) + Phase E (`test_phase_e_live_lmstudio_three_agents.py`) + Phase F (`task-654`). |
| Eski Phase 7–10 `@pytest.mark.live` (4 test) | **Başarısız (`4 failed` canlı 4B ile)** | `qwen2.5-coder-7b-instruct` ve katı saf-JSON bekliyor; `qwen/qwen3.5-4b` ile geçmiyor. |

---

## 2. Önceki Antigravity Raporlarının Bağımsız Doğrulaması (`CLAIM -> CODE -> TEST -> RUNTIME -> VERDICT`)

| İddia | Kod & Test Kanıtı | Canlı / Çalışma Kanıtı | Karar |
|---|---|---|---|
| Phase D `588 passed, 11 skipped, 6 deselected` | `tests/test_phase_d_*.py` (`6 passed`) | Phase E öncesi doğrulandı | **CONFIRMED (with `-m "not live"`)** |
| Phase E `9 passed` | `tests/test_phase_e_*.py` (`9 passed in 22.76s`) | `qwen/qwen3.5-4b` canlı geçti | **CONFIRMED** |
| Phase A–E regresyon `597 passed, 11 skipped, 6 deselected` | `pytest -q -m "not live"` (`147.96s`) | Canlı LM Studio açıkken geçti; `-m "not live"` olmadan 4 eski live fail | **CONFIRMED (with scope caveat)** |
| AST Production Invariants `(True, ())` | `production_gate.py` | Phase F denetiminde yeniden çalıştırıldı: **`AST: True ()`** | **CONFIRMED** |
| UI DOM XSS `0` eşleşme | `ui/*.js`, `ui/mobile/*.js` | Phase F `Select-String` tekrar: **`XSS_MATCHES: 0`** | **CONFIRMED** |
| Gerçek LM Studio & `qwen/qwen3.5-4b` | `llm_interface.py`, `model_gateway.py` | `task-654` (`1132` tok, `18.92s`, `live=True`) | **CONFIRMED** |
| `FATİH -> SMYRAL + PHALYON -> FATİH` iş akışı | `three_agent_runtime.py` | Çalışıyor, ancak araç çağrısı yok + `"arastir"` Türkçe bug (`task-654`) | **PARTIAL_CONFIRMED** |
| `ModelFoundry` gizlilik kapısı | `model_foundry.py` | Sözleşme & testler geçiyor; gerçek eğitim motoru yok | **CONFIRMED (Contract Only)** |
| Adaptif kaynak yönetimi | `three_agent_runtime.py` | Profil & OOM kuyruğu doğrulandı; KV-cache/model-swap gerçek ölçümü yok | **PARTIAL_CONFIRMED** |
| Windows/macOS platform desteği | `platform_adapter.py` | Windows `LIVE_VERIFIED`; macOS yalnızca mock runner (**`NOT_TESTED_ON_MACOS`**) | **CONFIRMED (Honest Caveat)** |

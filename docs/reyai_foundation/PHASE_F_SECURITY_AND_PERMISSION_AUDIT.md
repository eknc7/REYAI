# REYAI PHASE F — SECURITY & PERMISSION AUDIT

**Not:** Audit Only ilkesi gereği bulunan açıklar sessizce değiştirilmemiş, kanıtlarıyla raporlanmıştır.

---

## 1. Kritik Güvenlik Bulgusu (`F-SEC-01` — `CRITICAL`)
- **Sorun:** `reyai_ui_server.py` içinde `_validate_mutation_origin()` yalnızca `Origin` veya `Sec-Fetch-Site` başlığı *varsa* kontrol yapar; başlıklar yoksa (`curl`, yerel Python betiği, araç çağrısı) isteğe izin verir. Üstelik `toggle_kill_switch`, `toggle_read_only`, `set_operating_mode`, `update_cloud_budget` ve `resume_durable_task` JSON gövdesindeki `confirm_user: true` alanına körü körüne güvenir.
- **Canlı Denetim Kanıtı:** Phase F yoklamasında Kill Switch açıkken kimlik doğrulamasız `POST /api/v1/security/kill-switch` (`{"enabled": false, "confirm_user": true}`) isteği **`HTTP 200 {"status": "kill_switch_cleared"}`** döndürmüştür!
- **Etki:** Yerel makinedeki herhangi bir süreç veya kötü niyetli eklenti, gerçek insan onayı olmadan Kill Switch'i kapatabilir, `LOCAL` modunu `CLOUD_PRIORITY` yapabilir veya bütçe limitini artırabilir.
- **Önerilen Çözüm:** `ReyaiHTTPServer` açılışında üretilen süreç içi CSRF/oturum belirtecini (yalnızca UI oturumuna verilen `X-REYAI-Session` veya meydan okuma/PIN mekanizması) tüm mutasyon uç noktalarında zorunlu kılmak; `confirm_user=True` tek başına yeterli kabul edilmemelidir.

---

## 2. Doğrulanmış Güçlü Kontroller (17 Alan Özeti)
- **Emergency Stop (Python içi):** `fatih`, `smyral`, `phalyon`, `neon`, `hydrogen`, `carbon`, `reviewer` aktörleri `reset_kill_switch(confirm_user=True, actor=...)` çağrısında `EmergencyStopError` ile reddedilir; bozuk `emergency_stop.json` fail-closed `kill_switch_active=True` açılır.
- **Yetki & İmza:** HMAC `caller_token` sahte ajan mesajlarını reddeder; SMYRAL `workspace:write`, PHALYON `task:assign` alamaz.
- **Egress & Gizlilik:** `LOCAL` modunda bulut isteği ve fallback engellenir; `EgressConsent` tek kullanımlık ve süreç HMAC imzalıdır.
- **SecretVault:** Windows DPAPI (`CryptProtectData`) şifrelemesi gerçek, loglarda sır yok.
- **Hafıza İzolasyonu:** `session` çalışma belleği `agent_id` bazlı izole; `project_id` bazlı ayrım var. *(Not: Çok kullanıcılı ortak sunucu senaryosu için `user_id` bazlı ayrı SQLite/vault alanı henüz yoktur — tek yerel kullanıcı varsayımı geçerlidir.)*
- **ModelFoundry Veri Gizliliği:** Özel sohbetler, onaysız/temizlenmemiş veriler ve prompt injection örnekleri fail-closed reddedilir.
- **Mobil & Computer Use:** `403 MOBILE_REMOTE_DISABLED` fail-closed korunur; `ComputerUseController` `dry_run=True` varsayılanıdır.

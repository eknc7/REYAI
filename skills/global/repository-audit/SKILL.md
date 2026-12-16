---
name: repository-audit
description: >-
  Use this skill when REYAI needs to perform a deep, evidence-based audit of an
  existing repository or codebase, including structure, code quality,
  dependencies, configuration, documentation consistency, risks, git state, and
  file integrity. Do NOT use for writing new features from scratch or casual Q&A.
version: "1.0.0"
scope: global
status: active
category: audit
autonomy_model: B
risk_tier: R0
privacy_class: local_required_for_confidential
requires_user_approval_for:
  - destructive_file_operation
  - external_service_data_transfer
  - sensitive_data_export
dependencies: []
optional_collaborators:
  - secure-development
  - independent-review
  - test-engineering
conflicts_with: []
triggers:
  - repository audit
  - kod denetimi
  - codebase audit
  - repo inceleme
  - dosya bütünlüğü
  - konfigürasyon denetimi
  - git durumu
  - teknik denetim
  - dokümantasyon tutarlılığı
negative_triggers:
  - merhaba
  - basit matematik
  - yeni özellik yaz
  - sohbet
inputs:
  - repository_root_path
  - audit_scope_optional
outputs:
  - repository_audit_report
  - severity_ranked_findings
  - file_integrity_and_git_summary
---

# REYAI Global Skill: `repository-audit`

## Amaç ve Kapsam

`repository-audit`, REYAI'nin mevcut kod tabanlarını ve proje klasörlerini salt-okunur, kanıt temelli ve derinlemesine denetlemesini sağlar.

- **Kapsam İçi:** Repository analizi, dosya yapısı incelemesi, kod kalitesi, bağımlılık ve konfigürasyon denetimi, dokümantasyon tutarlılığı, hata/risk tespiti, git durumu, değişiklik izleme ve dosya bütünlüğü kontrolü.
- **Kapsam Dışı:** Onaysız dosya değiştirme, `git reset/checkout/clean` gibi yıkıcı git komutları çalıştırma veya kanıtsız iddia üretme.

## Yetenekler

1. Repository yapısı ve modül organizasyonu analizi.
2. Dosya ağacı, giriş noktaları ve ölü/artık dosya incelemesi.
3. Statik kod kalitesi, karmaşıklık ve hata deseni kontrolü.
4. İç ve dış bağımlılıkların sürüm/güvenlik/uyum analizi.
5. Konfigürasyon dosyalarının tutarlılık ve sır-sızıntısı denetimi.
6. Dokümantasyon ile gerçek kod arasındaki tutarsızlıkların tespiti.
7. Operasyonel hata ve güvenlik riski tespiti.
8. Salt-okunur git durumu (`status`, `log`, `diff --check`) incelemesi.
9. Değişikliklerin izlenmesi ve etki analizi.
10. Dosya bütünlüğü, hash/izin ve yetkisiz değişiklik kontrolü.

## Girdi ve Çıktı Sözleşmesi

- **Girdiler:** İncelenecek repository kök yolu ve varsa odaklanılacak alt kapsam.
- **Çıktılar:**
  - `Repository Audit Report` (yönetici özeti + kapsanan dosyalar)
  - `Severity-Ranked Findings`: Her bulgu **zorunlu olarak** `Önem Derecesi (CRITICAL/HIGH/MEDIUM/LOW/INFO)`, `Somut Kanıt` ve `Dosya:Satır Referansı` içerir.
  - `Git & File Integrity Summary`

## Çalışma Adımları

1. İzinli sınırlar içinde (`PermissionManager`) repository kökünü doğrula.
2. Salt-okunur `git status`, `git log` ve `git diff --check` durumunu kaydet; çalışma alanını değiştirme.
3. Dosya yapısını, giriş noktalarını, konfigürasyonları ve bağımlılıkları tara.
4. Kod kalitesi, hata yönetimi ve dokümantasyon-kod tutarlılığını incele.
5. Her bulguyu önem derecesi, doğrudan gözlenen kanıt ve `dosya:satır` referansıyla kaydet.
6. Raporlarda sır, token veya anahtar değerlerini maskele (`redact_secrets`).

## Diğer Skill'lerle Etkileşim

- Kod denetimi akışında bulguların doğrulanması için `independent-review` ile eşleşir.
- Güvenlik bulgularında `secure-development`, eksik testlerde `test-engineering` skill'ine devreder.

## Güvenlik ve B Otonomi Sınırları

- **Otonom İzinli (R0):** Salt-okunur dosya okuma, statik analiz, git durum kontrolü ve denetim raporu hazırlama.
- **Kullanıcı Onayı Zorunlu:** Denetim raporu diske yazılacaksa (`R2`), yıkıcı temizlik yapılacaksa (`R5`) veya dışa veri aktarılacaksa (`R4`).
- **Gizlilik / Hibrit Model:** Kaynak kod ve gizli konfigürasyonlar dış servise gönderilmez; `CONFIDENTIAL`/`RESTRICTED` içerik yerel modelde kalır.

## Hata Durumu ve Fail-Closed Kuralları

- İncelenemeyen dosya veya erişim hatası varsa "temiz" sayılmaz; `UNVERIFIED / ACCESS_ERROR` olarak raporlanır.
- Sır veya token tespit edilirse değer loglanmaz, yalnızca bulgu konumu ve maskeli uyarı yazılır.

## Doğrulama ve Kabul Kontrol Listesi

- [ ] Her bulgu önem derecesi, kanıt ve dosya referansı içeriyor.
- [ ] Çalışma alanındaki mevcut değişikliklere dokunulmadı.
- [ ] Hiçbir sır veya ham token rapora yazılmadı.
- [ ] İncelenmeyen alanlar açıkça belirtildi.

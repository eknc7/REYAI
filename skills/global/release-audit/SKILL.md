---
name: release-audit
description: >-
  Use this skill before delivering a project or marking it production-ready to
  verify the release checklist, test results, security checks, dependencies,
  configuration, documentation, build/packaging, rollback plan, and Production
  Gate status. NEVER mark ready if Production Gate fails or checks are missing.
version: "1.0.0"
scope: global
status: active
category: release
autonomy_model: B
risk_tier: R0
privacy_class: local_preferred
requires_user_approval_for:
  - external_service_data_transfer
  - destructive_file_operation
  - security_mechanism_disable
dependencies:
  - test-engineering
  - secure-development
optional_collaborators:
  - independent-review
  - repository-audit
conflicts_with: []
triggers:
  - release audit
  - teslimat
  - production gate
  - production ready
  - release checklist
  - yayın öncesi
  - paketleme doğrulaması
  - geri dönüş planı
  - son kabul raporu
negative_triggers:
  - merhaba
  - yeni fikir taslağı
  - basit hesap
inputs:
  - project_root_and_artifacts
  - test_and_security_reports
  - production_gate_output
outputs:
  - release_checklist_result
  - production_gate_verdict
  - rollback_plan_and_acceptance_report
---

# REYAI Global Skill: `release-audit`

## Amaç ve Kapsam

`release-audit`, bir projenin teslimata veya üretim ortamına gerçekten hazır olup olmadığını fail-closed kriterlerle denetler.

- **Kapsam İçi:** Release checklist, test sonuçlarının doğrulanması, güvenlik kontrolü, bağımlılık/konfigürasyon/dokümantasyon kontrolü, build ve paketleme doğrulaması, geri dönüş (rollback) planı ve son kabul raporu.
- **Kapsam Dışı:** Eksik kontrolleri geçilmiş saymak, Production Gate başarısızken sistemi hazır göstermek veya kullanıcı onayı olmadan commit/push/publish yapmak.

## Yetenekler

1. Kapsamlı release checklist değerlendirmesi.
2. Tüm test sonuçlarının (`passed`, `failed`, `skipped`, `deselected`) doğrulanması.
3. Güvenlik kapıları ve sır-sızıntısı kontrolü.
4. Bağımlılık ve pinlenmiş hash/SBOM kontrolü.
5. Konfigürasyon ve ortam değişkeni denetimi.
6. Dokümantasyon (README, kurulum, sınırlamalar, test komutları) kontrolü.
7. Build, paketleme ve izole çalıştırma doğrulaması.
8. Geri dönüş (rollback) ve acil durdurma planı doğrulaması.
9. Dürüst son kabul raporu üretimi (`READY` vs `NOT READY` / `BLOCKED`).

## Girdi ve Çıktı Sözleşmesi

- **Girdiler:** Proje kökü, test/güvenlik raporları ve `production_gate` çıktısı.
- **Çıktılar:** Release checklist durumu, Production Gate kararı, rollback planı ve son kabul raporu.

## Çalışma Adımları

1. Ön koşul olan `test-engineering` ve `secure-development` çıktılarının güncel ve son değişiklikten sonra üretilmiş olduğunu doğrula.
2. Production Gate'i (`python -m production_gate`) çalıştır ve gerçek çıkış kodunu (`PG_EXIT`) kontrol et.
3. Bağımlılık, konfigürasyon, dokümantasyon, paketleme ve rollback maddelerini tek tek kanıtla doğrula.
4. Tek bir kritik madde eksik, `BLOCKED` veya `FAILED` ise sonucu `PRODUCTION NOT READY` / `NO-GO` olarak raporla.
5. Teslimat paketini hazırla; commit, push veya yayınlama için ayrı kullanıcı onayı iste.

## Diğer Skill'lerle Etkileşim

- `test-engineering` ve `secure-development` skill'lerine bağımlıdır; son karar için `independent-review` ile çapraz kontrol yapılır.

## Güvenlik ve B Otonomi Sınırları

- **Önemli:** Production Gate başarısızsa sistemi asla hazır olarak gösterme. Eksik kontrolleri geçilmiş sayma.
- Commit, push, PR veya paket yayınlama `R4/R5` kapsamındadır; kullanıcı onayı olmadan yapılmaz.

## Hata Durumu ve Fail-Closed Kuralları

- Eksik artifact, başarısız test, statik AST ihlali veya eksik rollback planı durumunda sonuç kesinlikle `BLOCKED` / `NOT READY` döndürülür.

## Doğrulama ve Kabul Kontrol Listesi

- [ ] `test-engineering` ve `secure-development` kanıtları güncel.
- [ ] `production_gate` gerçek çıktısı rapora işlendi.
- [ ] Eksik veya atlanan kontroller geçilmiş sayılmadı.
- [ ] Rollback planı ve açık blokajlar listelendi.

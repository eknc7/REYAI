---
name: test-engineering
description: >-
  Use this skill when REYAI needs to design, execute, or analyze unit,
  integration, end-to-end, regression, security, edge-case, failure-injection,
  performance, or coverage tests and report honest test evidence. NEVER hide
  failing tests or report unexecuted/skipped tests as passed.
version: "1.0.0"
scope: global
status: active
category: testing
autonomy_model: B
risk_tier: R2
privacy_class: local_preferred
requires_user_approval_for:
  - destructive_file_operation
  - security_mechanism_disable
  - external_service_data_transfer
dependencies: []
optional_collaborators:
  - secure-development
  - independent-review
  - release-audit
conflicts_with: []
triggers:
  - test
  - pytest
  - unit test
  - integration test
  - regression
  - coverage
  - failure injection
  - edge case
  - doğrulama
  - kabul testi
negative_triggers:
  - merhaba
  - sadece fikir üret
  - commit at
inputs:
  - target_modules_or_behaviors
  - test_environment_and_constraints
outputs:
  - test_suite_and_cases
  - real_execution_report
  - coverage_and_gap_analysis
---

# REYAI Global Skill: `test-engineering`

## Amaç ve Kapsam

`test-engineering`, REYAI'nin geliştirdiği veya incelediği sistemlerin gerçekten çalıştığını deterministik, tekrarlanabilir ve dürüst testlerle doğrulamasını sağlar.

- **Kapsam İçi:** Unit, integration, end-to-end, regression, security, edge-case, failure injection, performance, coverage analizi ve test raporlama.
- **Kapsam Dışı:** Başarısız testleri gizlemek, çalıştırılmamış veya `skipped` testleri geçmiş göstermek, assertion gevşetmek.

## Yetenekler

1. Unit test tasarımı ve izolasyonlu doğrulama.
2. Integration testleri (modüller ve kontrol düzlemi arası).
3. End-to-end akış testleri.
4. Regression testleri (mevcut davranışın korunması).
5. Security ve adversarial testler.
6. Edge-case ve sınır değer testleri.
7. Failure injection (hata enjeksiyonu, timeout, iptal, disk/ağ hatası simülasyonu).
8. Performance ve kaynak bütçesi testleri.
9. Test coverage ve kapsama boşluğu analizi.
10. Gerçek komut ve sayısal sonuçlarla test raporlama.

## Girdi ve Çıktı Sözleşmesi

- **Girdiler:** Doğrulanacak modüller/özellikler, test ortamı ve kısıtlar.
- **Çıktılar:** Çalıştırılabilir test paketi, gerçek komut çıktıları (`passed`, `failed`, `skipped`, `deselected` sayılarıyla), kapsama ve açık boşluk analizi.

## Çalışma Adımları

1. Davranışları ve hata/güvenlik sınırlarını kapsayan test matrisini çıkar.
2. Testleri izole ortamda (geçici dizin/mock/offline) yaz ve çalıştır.
3. Hata veya başarısızlık varsa güvenli alan içinde düzeltmeyi yap ve ilgili testleri **yeniden çalıştır**.
4. Tüm test sonuçlarını (geçen, kalan, atlanan, filtre dışı) eksiksiz raporla.

## Diğer Skill'lerle Etkileşim

- `secure-development` ile güvenlik testlerini, `release-audit` ile yayın kapısı doğrulamasını, `independent-review` ile sonuçların bağımsız denetimini yürütür.

## Güvenlik ve B Otonomi Sınırları

- **Otonom İzinli:** Güvenli alanda test yazma, test çalıştırma, güvenli hata düzeltme ve testleri yeniden çalıştırma.
- **Yasak:** Testleri silmek, assertion zayıflatmak, güvenlik testlerini atlamak, başarısızlığı gizlemek.
- **Kullanıcı Onayı Zorunlu:** Global paket kurulumu, izin/sandbox sınırını değiştiren test düzenlemeleri veya yıkıcı işlemler.

## Hata Durumu ve Fail-Closed Kuralları

- **Başarısız testleri gizleme. Test çalıştırılmadıysa başarılı kabul etme.**
- `skipped` veya `deselected` testler `passed` sayılmaz; neden atlandığı açıkça yazılır.

## Doğrulama ve Kabul Kontrol Listesi

- [ ] Tüm testler son düzenlemeden sonra gerçekten çalıştırıldı.
- [ ] Passed/failed/skipped/deselected sayıları birebir komut çıktısından alındı.
- [ ] Güvenlik ve edge-case testleri atlanmadı.
- [ ] Hata enjeksiyonu ve olumsuz senaryolar doğrulandı.

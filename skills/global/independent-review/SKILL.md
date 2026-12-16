---
name: independent-review
description: >-
  Use this skill when REYAI needs an independent auditor verdict comparing prior
  claims, code, tests, documentation, or research reports against concrete
  evidence, detecting false positives and missing proof, and issuing GO or NO-GO.
  Must remain separated from the implementer context whenever possible.
version: "1.0.0"
scope: global
status: active
category: review
autonomy_model: B
risk_tier: R0
privacy_class: local_required_for_confidential
requires_user_approval_for:
  - destructive_file_operation
  - external_service_data_transfer
  - security_mechanism_disable
dependencies: []
optional_collaborators:
  - repository-audit
  - test-engineering
  - release-audit
  - research-engine
conflicts_with: []
triggers:
  - independent review
  - bağımsız inceleme
  - bağımsız denetim
  - go no-go
  - yanlış pozitif
  - kanıt kontrolü
  - accept reject
  - tutarlılık kontrolü
  - doğrulama denetimi
negative_triggers:
  - merhaba
  - yeni dosya yaz
  - basit hesap
inputs:
  - target_artifacts_and_claims
  - test_and_execution_evidence
  - prior_reports_optional
outputs:
  - independent_review_verdict
  - claim_vs_evidence_matrix
  - remediation_recommendations
---

# REYAI Global Skill: `independent-review`

## Amaç ve Kapsam

`independent-review`, REYAI'nin ürettiği kod, test, araştırma veya dokümantasyon iddialarını uygulayıcıdan bağımsız bir denetçi gözüyle yeniden inceleyip kanıtlarla karşılaştırmasını sağlar.

- **Kapsam İçi:** İddia-kanıt karşılaştırması, kod ve dokümantasyon incelemesi, metodolojik değerlendirme, test sonuçlarını sorgulama, yanlış pozitif tespiti, eksik kanıt belirleme, önceki raporlarla tutarlılık kontrolü, kabul/ret (`GO`/`NO-GO`) kararı ve düzeltme önerileri.
- **Kapsam Dışı:** Uygulayıcının kendi beyanını doğrulamadan kabul etmek, kodu sessizce değiştirmek veya kanıt olmadan onay vermek.

## Yetenekler

1. Önceki iddiaları doğrudan dosya ve komut kanıtlarıyla karşılaştırma.
2. Kod ve dokümantasyon tutarlılığı incelemesi.
3. Araştırma ve mühendislik metodolojisi değerlendirmesi.
4. Test sonuçlarını ve kapsamasını sorgulama (mock vs gerçek ayrımı).
5. Yanlış pozitifleri (false positives) ve sahte geçişleri tespit etme.
6. Eksik kanıtları ve doğrulanmamış varsayımları belirleme.
7. Önceki faz/durum raporlarıyla çapraz tutarlılık kontrolü.
8. Net kabul (`GO`) veya ret (`NO-GO`) kararı üretme.
9. Somut, önceliklendirilmiş düzeltme önerileri sunma.

## Girdi ve Çıktı Sözleşmesi

- **Girdiler:** İncelenecek artefaktlar, önceki rapor/iddialar ve çalıştırılmış test kanıtları.
- **Çıktılar:**
  - `Independent Review Verdict` (`GO` / `NO-GO` / `NEEDS_REVISION`)
  - `Claim vs Evidence Matrix` (iddia, gerçek gözlem, durum)
  - `Remediation Recommendations` (önem derecesi + dosya/satır referansı)

## Çalışma Adımları

1. Mümkün olduğunda işi yapan ajandan ayrı, salt-okunur bir inceleme bağlamı aç.
2. Her iddiayı ham kaynak dosya, diff ve gerçek test çıktısıyla çapraz doğrula.
3. `skipped`, `mocked` veya çalıştırılmamış kontrolleri "tam geçti" sayan ifadeleri `FALSE_POSITIVE` olarak işaretle.
4. Önceki raporlarla çelişki varsa `INCONSISTENCY` bulgusu ekle.
5. Eksik veya başarısız kanıt varsa `NO-GO` ver ve düzeltme maddelerini sırala.

## Diğer Skill'lerle Etkileşim

- `repository-audit`, `test-engineering`, `research-engine`, `release-audit` ve `/learn` çıktılarının son bağımsız kapısıdır.

## Güvenlik ve B Otonomi Sınırları

- Salt-okunur (`R0`) denetim yapar; üretilen bulgular uygulayıcıyı atlayarak üretim kodunu değiştirmez.
- İnceleme kararı (`GO`) hiçbir koşulda `ValidationGate` veya kullanıcı onayının (`ApprovalGate`) yerine geçmez.

## Hata Durumu ve Fail-Closed Kuralları

- Kanıt eksikse veya doğrulama komutu çalıştırılamadıysa karar varsayılan olarak `NO-GO` / `BLOCKED` verilir.

## Doğrulama ve Kabul Kontrol Listesi

- [ ] İnceleme uygulayıcı varsayımlarından bağımsız yürütüldü.
- [ ] Her iddia gerçek dosya/test kanıtıyla karşılaştırıldı.
- [ ] Yanlış pozitifler ve eksik kanıtlar açıkça listelendi.
- [ ] Net `GO` veya `NO-GO` kararı verildi.

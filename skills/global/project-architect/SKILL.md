---
name: project-architect
description: >-
  Use this skill when REYAI needs to analyze a new or evolving project, extract
  requirements, design modular system architecture, select technologies, map
  dependencies, evaluate scalability, author ADRs, or build an implementation
  roadmap. Do NOT use for routine arithmetic, simple file reads, or final release
  sign-off without prior testing.
version: "1.0.0"
scope: global
status: active
category: architecture
autonomy_model: B
risk_tier: R1
privacy_class: local_preferred
requires_user_approval_for:
  - permission_boundary_change
  - security_policy_change
  - critical_system_file_change
  - global_system_setting_change
dependencies: []
optional_collaborators:
  - secure-development
  - test-engineering
  - independent-review
conflicts_with: []
triggers:
  - yeni proje
  - new project
  - mimari tasarım
  - architecture
  - adr
  - component map
  - dependency map
  - roadmap
  - teknoloji seçimi
  - teknik borç
negative_triggers:
  - merhaba
  - selam
  - basit matematik
  - status
  - history
  - list-allowed
inputs:
  - project_goal_or_problem_statement
  - target_constraints_and_environment
  - existing_repository_context_optional
outputs:
  - architecture_document
  - adr_records
  - component_map
  - dependency_map
  - implementation_roadmap
---

# REYAI Global Skill: `project-architect`

## Amaç ve Kapsam

`project-architect`, REYAI'nin herhangi bir yazılım, araştırma veya mühendislik projesini sıfırdan ya da gelişim aşamasında yapılandırabilmesini sağlar. Tek bir projeye bağımlı kalmadan genel mimari analiz, modüler tasarım, teknoloji seçimi ve karar kayıtları üretir.

- **Kapsam İçi:** Yeni proje analizi, gereksinim çıkarımı, mimari tasarım, modüler yapı planlama, teknoloji seçimi, bağımlılık analizi, ölçeklenebilirlik değerlendirmesi, ADR üretimi, yol haritası ve teknik borç analizi.
- **Kapsam Dışı:** Doğrudan onay kapısız kod yazımı, güvenlik politikalarını tek taraflı değiştirme veya test çalıştırmadan üretim onayı verme.

## Yetenekler

1. Yeni proje analizi ve problem tanımı netleştirme.
2. Fonksiyonel ve fonksiyonel olmayan gereksinim çıkarımı.
3. Katmanlı/modüler mimari tasarım ve sınır belirleme.
4. Bileşen sorumlulukları (`Component Map`) oluşturma.
5. İç ve dış bağımlılık haritası (`Dependency Map`) ile risk analizi.
6. Kısıtlara göre (yerel donanım, gizlilik, maliyet, bakım) teknoloji seçimi.
7. Ölçeklenebilirlik, darboğaz ve kapasite değerlendirmesi.
8. Mimari Karar Kayıtları (`ADR`) yazımı ve alternatif karşılaştırması.
9. Aşamalı uygulama yol haritası (`Implementation Roadmap`) hazırlama.
10. Mevcut sistemlerde teknik borç tespiti ve önceliklendirme.

## Girdi ve Çıktı Sözleşmesi

- **Girdiler:** Proje hedefi veya problem tanımı, ortam/gizlilik kısıtları, varsa mevcut repository özeti.
- **Çıktılar:**
  - `Architecture Document` (sistem bağlamı, katmanlar, veri akışı, hata/güvenlik sınırları)
  - `ADR` (karar, bağlam, değerlendirilen alternatifler, sonuçlar, geri dönüş yolu)
  - `Component Map` (modüller, arayüzler, sahiplik)
  - `Dependency Map` (iç/dış paketler, versiyon/lisans/tek-nokta riskleri)
  - `Implementation Roadmap` (fazlar, kabul kriterleri, doğrulama adımları)

## Çalışma Adımları

1. Mevcut proje dosyalarını ve kısıtları salt-okunur incele; var olan bileşenleri yeniden icat etme.
2. Gereksinimleri açık, test edilebilir maddelere ayır; belirsizlikleri varsayıma dönüştürmeden listele.
3. Modüler bileşen haritasını ve veri/kontrol akışını tasarla; gizlilik ve güvenlik sınırlarını işaretle.
4. Teknoloji ve bağımlılık seçimlerini alternatifleriyle karşılaştır; `ADR` formatında kaydet.
5. Ölçeklenebilirlik ve teknik borç risklerini değerlendir.
6. Her fazı doğrulanabilir kabul kriterlerine bağlayan `Implementation Roadmap` üret.

## Diğer Skill'lerle Etkileşim

- Yeni proje akışında sırayla `secure-development` ve `test-engineering` skill'lerine devir yapar.
- Büyük kararlarda doğrulama için `independent-review` ile birlikte çalışabilir.
- Yarım kalan projelerde `project-continuation` sonrası devreye girer.

## Güvenlik ve B Otonomi Sınırları

- **Otonom İzinli (R0/R1):** Salt-okunur analiz, mimari taslak, ADR, bileşen/bağımlılık haritası ve yol haritası üretimi.
- **Kullanıcı Onayı Zorunlu:** Tasarımın diske yazılması (`R2`, `ValidationGate` + `ApprovalGate`), izin sınırları, güvenlik politikaları, kimlik doğrulama veya global sistem ayarlarını etkileyen değişiklikler.
- **Gizlilik / Hibrit Model:** `CONFIDENTIAL` veya `RESTRICTED` proje verileri yalnızca yerel `ModelRouter` üzerinden işlenir.

## Hata Durumu ve Fail-Closed Kuralları

- Gereksinimler veya hedef ortam eksikse uydurma varsayım yapılmaz; eksik bilgiler `OPEN_QUESTIONS` olarak raporlanır.
- `EmergencyStopController` etkinse veya yazma izni yoksa taslak yalnızca ekrana/rapora üretilir, diske yazılmaz.

## Doğrulama ve Kabul Kontrol Listesi

- [ ] Architecture Document, ADR, Component Map, Dependency Map ve Roadmap bölümlerinin tamamı üretildi.
- [ ] Mevcut mimari kararlar korundu ve gereksiz tekrar önlendi.
- [ ] Güvenlik ve gizlilik sınırları açıkça belgelendi.
- [ ] Tek bir projeye özgü sabit kod/yol sızıntısı yok.

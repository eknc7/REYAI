---
name: project-continuation
description: >-
  Use this skill when resuming an ongoing or interrupted multi-session project:
  inspect prior tasks, checkpoints, plans, and reports, identify completed vs
  pending work and open issues, preserve prior decisions, determine the next
  step, and hand off to the right specialist skill without redoing finished work.
version: "1.0.0"
scope: global
status: active
category: continuation
autonomy_model: B
risk_tier: R0
privacy_class: local_preferred
requires_user_approval_for:
  - destructive_file_operation
  - permission_boundary_change
  - security_policy_change
dependencies: []
optional_collaborators:
  - project-architect
  - repository-audit
  - test-engineering
  - independent-review
  - research-engine
  - release-audit
conflicts_with: []
triggers:
  - kaldığı yerden
  - devam et
  - resume
  - continuation
  - yarım kalan proje
  - önceki görev
  - faz geçişi
  - proje durumu
  - çalışma özeti
negative_triggers:
  - sıfırdan yeni fikir
  - merhaba
  - basit hesap
inputs:
  - project_root_and_state_dir
  - task_plans_logs_and_reports
outputs:
  - project_status_summary
  - completed_pending_open_lists
  - next_step_and_skill_handoff
---

# REYAI Global Skill: `project-continuation`

## Amaç ve Kapsam

`project-continuation`, REYAI'nin uzun süreli ve çok oturumlu projeleri yeni bir oturumda sıfırdan başlamadan, mevcut durum ve kanıtlara dayanarak kaldığı yerden sürdürebilmesini sağlar.

- **Kapsam İçi:** Önceki görevleri inceleme, proje durumunu çıkarma, tamamlanan/bekleyen işleri belirleme, açık sorunları listeleme, önceki kararları koruma, sonraki adımı belirleme, faz geçişlerini yönetme ve çalışma özeti oluşturma.
- **Kapsam Dışı:** Tamamlanmış ve kanıtlanmış işleri gereksiz yere baştan yapmak, önceki mimari kararları onaysız bozmak veya eski/stale RAM onaylarını geçerli saymak.

## Yetenekler

1. Önceki görev planları (`MultiSessionTaskPlanner`), loglar (`TaskLogger`) ve checkpoint'leri inceleme.
2. Mevcut dosya ve rapor kanıtlarından proje durumunu çıkarma.
3. Tamamlanan işleri ve doğrulanmış çıktıları belirleme.
4. Bekleyen ve blokajdaki işleri tespit etme.
5. Açık sorunları, riskleri ve teknik borcu listeleme.
6. Önceki mimari/güvenlik kararlarını ve kullanıcı tercihlerini koruma.
7. Doğrulanmış bir sonraki adımı ve sorumlu uzman skill'i belirleme.
8. Faz geçişlerini kontrollü biçimde yönetme.
9. Kısa ve izlenebilir çalışma özeti üretme.

## Girdi ve Çıktı Sözleşmesi

- **Girdiler:** Proje kökü, durum veritabanları (`task_plans.sqlite`, `checkpoints.sqlite`, `project_memory.sqlite`, `logs/`), raporlar.
- **Çıktılar:** Proje durum özeti, tamamlanan/bekleyen/açık sorun listeleri, korunan kararlar ve sonraki adım + uzman skill yönlendirmesi.

## Çalışma Adımları

1. Yeni oturum başladığında sıfırdan başlama; önce `task_plans`, `reports/`, `project_memory` ve `git status` kanıtlarını incele.
2. Tamamlanan işleri ve son geçerli test/denetim sonuçlarını özetle.
3. Bekleyen görevleri, açık sorunları ve onay bekleyen kararları ayır.
4. Önceki mimari kararları koruyarak sonraki adımı belirle ve uygun uzman skill'e devret.
5. Oturum yeniden başlatıldığında RAM-only `ApprovalGate`/`ValidationGate` kanıtlarının sıfırlandığını unutma; yazma öncesi yeniden doğrula ve onay al.

## Diğer Skill'lerle Etkileşim

- Durum tespiti sonrası işin niteliğine göre `project-architect`, `repository-audit`, `secure-development`, `test-engineering`, `research-engine` veya `release-audit` skill'lerinden birini devreye alır.

## Güvenlik ve B Otonomi Sınırları

- Durum çıkarma ve özetleme salt-okunurdur (`R0`).
- Yarım kalan bir yazma işlemi yeniden başlatıldığında eski onay token'ı geçersizdir; `ValidationGate` ve kullanıcı onayı (`ApprovalGate`) yeniden alınır.

## Hata Durumu ve Fail-Closed Kuralları

- Önceki raporlarda çelişki veya eksik kanıt varsa körü körüne "tamamlandı" kabul edilmez; `repository-audit` veya `independent-review` ile yeniden doğrulanır.

## Doğrulama ve Kabul Kontrol Listesi

- [ ] Mevcut durum ve önceki raporlar incelendi.
- [ ] Tamamlanan işler gereksiz yere tekrarlanmadı.
- [ ] Önceki kararlar korundu ve açık sorunlar listelendi.
- [ ] Sonraki adım ve ilgili uzman skill netleştirildi.

# REYAI Project-Specific Skills Directory

Bu dizin yalnızca **belirli bir projeye özel** skill tanımları içindir (`scope: project`).

## Kurallar

1. **Sıkı Kapsam Ayrımı:**
   - Bu dizindeki her `SKILL.md` dosyası frontmatter'da `scope: project` taşımalıdır.
   - Genel amaçlı yetenekler buraya değil, `skills/global/` dizinine yazılır.
   - Tek bir projeye özgü yol, veri seti, araç veya kısıtlamalar asla `skills/global/` içine taşınmaz.
2. **Güvenlik ve Doğrulama:**
   - Proje düzeyindeki skill'ler güvenilmeyen dış talimat, sır/token veya güvenlik kapısı atlama yönergesi içeremez.
   - `SkillManager.validate_skill(...)` tüm proje skill'lerini şema, güvenlik ve kapsam uyumluluğu açısından doğrular.
3. **Öncelik ve Çakışma:**
   - Bir proje skill'i aynı ada sahip bir Global Skill'i gölgeleyemez; gölgeleme tespit edilirse `SkillManager.detect_conflicts()` çakışma raporu üretir.

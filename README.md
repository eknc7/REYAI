# REYAI — Yerel Belge (RAG), Türkçe Kural (Beceri) ve Güvenli PC Asistanı

> **English Summary:** **REYAI** is a **100% local-first, privacy-hardened desktop AI assistant** for Windows with an embedded `llama-server` (`llama.cpp` CUDA/Vulkan/CPU) engine, automatic hybrid GPU+RAM layer offloading, citation-grounded local RAG (PDF/OCR, DOCX, XLSX, TXT/MD/CSV), plain-Turkish custom rule/skill builder, and **ApprovalGate + Windows Job Object Sandbox** controlled PC Use. Zero cloud lock-in, zero Node.js build step, and one-click Windows installation.

---

## Türkçe Özet

**REYAI**, bilgisayarınızda **%100 yerel ve gizli** olarak çalışan, harici masaüstü LLM uygulamasına bağımlı olmadan gömülü **`llama-server`** motoruyla `.gguf` modellerini doğrudan çalıştırabilen kişisel yapay zekâ masaüstü uygulamasıdır:

- **Gömülü `llama-server` ve Otomatik Hibrit GPU+RAM Dengeleme:** 8 GB VRAM'i aşan büyük `.gguf` modellerinde (ör. `gpt-oss-20b-MXFP4.gguf` — 11.28 GB) canlı boş VRAM ve RAM'i ölçer, en verimli `-ngl` katman dağılımını otomatik hesaplar, Flash Attention (`--flash-attn on`) ile hızlandırır ve bellek yetersizse başlamadan önce net Türkçe uyarı verir.
- **Tam Otomatik Motor Senkronizasyonu:** Gömülü `llama-server`, LM Studio ve Ollama arasında öncelikli geçiş yapar; yeni model yüklendiğinde tüm sohbet oturumları ve üst durum rozeti anında güncellenir.
- **Kaynaklı ve Uydurmasız Yerel Belge Analizi (RAG + Yerel OCR):** PDF (taranmış belgelerde RapidOCR), Word (`.docx`), Excel (`.xlsx`), TXT, Markdown ve CSV dosyalarını 0 MB VRAM harcayan yerel CPU/ONNX vektör + Türkçe FTS5 ile indeksler; her bilginin yanında belge/sayfa kaynağı (`[1]`) gösterir.
- **Türkçe Kural (Beceri) Motoru ve 6 Yerleşik Mod:** Kod yazmadan düz Türkçe kurallar öğretin veya hazır modlar (*Genel Sohbet, Belge Uzmanı, Özetçi, Kod Asistanı, Ders & Çalışma Koçu, Metin Düzenleyici*) arasında tek tıkla geçiş yapın.
- **Kontrollü ve Güvenli Bilgisayar Kullanımı (PC Use):**
  - **R0/R1 (Otomatik Salt-Okunur):** Masaüstü/Belgeler/proje dizininde dosya listeleme ve okuma, CPU/RAM/Disk ve çalışan işlem sorgulama, yalnızca kullanıcı açıkça istediğinde aktif pencere/ekran görüntüsü alma.
  - **R2/R3 (Kullanıcı Onay Kartı + Windows Sandbox):** Dosya yazma, beyaz listeli uygulama/klasör açma ve Windows Job Object Sandbox içinde sınırlı Python/PowerShell betiği çalıştırma. Her R2/R3 işlem sohbet akışında tek kullanımlık **"İzin Ver (Onayla)"** / **"Reddet"** kartı sunar.
  - **Fail-Closed Güvenlik:** `C:\Windows`, `Program Files`, kayıt defteri kritik anahtarları ve `.env`/kimlik dosyaları tüm kiplerde kesin olarak yasaklıdır. Ayarlar ekranından **Kapalı / Yalnızca Okuma / Onaylı Tam Kontrol** seçilebilir.
- **Sertleştirilmiş Yerel Güvenlik:** Yalnızca `127.0.0.1` loopback sunucu, `HttpOnly; SameSite=Strict` yerel oturum, dönen `X-REYAI-CSRF` koruması, `owner_id` veri izolasyonu, `<UNTRUSTED_DATA>` prompt-injection zırhı ve Windows DPAPI şifreli kasa.

---

## Ekran Görüntüleri / Screenshots

| Ana Sohbet ve Mod Seçici | Modeller / Gömülü GPU Tarama | Ayarlar & Gizlilik (PC Control) |
| :---: | :---: | :---: |
| ![REYAI Sohbet](docs/screenshots/chat_pc_approval.png) | ![REYAI Modeller](docs/screenshots/models_advisor.png) | ![REYAI Ayarlar](docs/screenshots/settings_pc_control.png) |

---

## Sistem Gereksinimleri / System Requirements

| Bileşen | Minimum | Önerilen (Recommended) |
| :--- | :--- | :--- |
| **İşletim Sistemi (OS)** | Windows 10 (64-bit) | Windows 11 (64-bit) |
| **Python** | Python 3.10+ | Python 3.11 – 3.13 |
| **RAM** | 8 GB (1.5B–3B Q4 modeller) | 16–32 GB (7B–20B hibrit GPU+RAM) |
| **GPU / VRAM** | İsteğe bağlı (CPU/Vulkan destekli) | NVIDIA RTX 6–8+ GB VRAM (CUDA 12.x) |
| **Disk Alanı** | 5 GB (uygulama + küçük model) | 20+ GB boş alan |
| **Tarayıcı (Uygulama Penceresi)** | Microsoft Edge veya Google Chrome | Microsoft Edge / Chrome (`--app=` pencere kipi) |

---

## 3 Adımda Tek Tıkla Kurulum / 3-Step One-Click Setup

### 1. Depoyu İndirin (`git clone`)
```powershell
git clone https://github.com/eknc7/REYAI.git
cd REYAI
```

### 2. Tek Tıkla Kurulum Betiğini Çalıştırın (`install.bat`)
Klasör içindeki **`install.bat`** dosyasına çift tıklayın (veya terminalden `.\install.bat` çalıştırın). Kurulum sihirbazı otomatik olarak:
1. Python 3.10+ sürümünü doğrular ve proje içinde izole `.venv` sanal ortamını oluşturur.
2. `requirements.txt` içindeki tüm Python paketlerini kurar.
3. `bin/llama-server.exe` yoksa GitHub `ggml-org/llama.cpp` üzerinden donanımınıza uygun **CUDA 12.x** (NVIDIA GPU varsa) veya **Vulkan/CPU** sürümünü indirip `bin/` klasörüne çıkarır.
4. `create_shortcut.ps1` betiğini çalıştırıp marka ikonuyla (`reyai.ico`) Masaüstü ve Başlat Menüsü **REYAI** kısayollarını oluşturur.
5. Kurulum sonunda `"REYAI şimdi başlatılsın mı? (E/H)"` diye sorar.

### 3. Masaüstü `REYAI` Kısayolundan Açın
- Masaüstünüzdeki veya Başlat Menüsündeki **REYAI** simgesine (ya da proje klasöründeki `Start_REYAI.vbs` dosyasına) çift tıklayın.
- `Start_REYAI.vbs` ve `reyai_launcher.py` siyah konsol penceresi açmadan yerel sunucuyu (`127.0.0.1:8765`) başlatır (zaten çalışıyorsa ikinci örnek açmadan doğrudan bağlanır) ve arayüzü adres çubuksuz bağımsız bir masaüstü uygulaması penceresinde (`--app=http://127.0.0.1:8765`) açar.

---

## Geliştiriciler İçin / Developer Commands

```powershell
# Kısayolları elle yeniden oluşturma (Masaüstü + Başlat Menüsü)
powershell -NoProfile -ExecutionPolicy Bypass -File .\create_shortcut.ps1
# (veya Python yardımcısı: python create_desktop_shortcut.py)

# Sunucuyu terminalden manuel başlatma
.\.venv\Scripts\python.exe reyai_ui_server.py --host 127.0.0.1 --port 8765

# Hızlı, deterministik non-live test paketi
.\.venv\Scripts\python.exe -m pytest -m "not live" -q

# Canlı model sunucusu testleri dahil tüm paket
.\.venv\Scripts\python.exe -m pytest -q
```

---

## Lisans / License

Bu proje [MIT Lisansı](LICENSE) ile lisanslanmıştır.

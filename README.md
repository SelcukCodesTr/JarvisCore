# JarvisCore — Yerel Yapay Zekâ Çalışma Ortamı (v2.3.4)

JarvisCore, yerel modelleri kullanarak yazılım projelerini sohbet üzerinden planlayan, geliştiren, test eden ve takip eden kişisel yapay zekâ çalışma ortamıdır.

## Değiştirilemez güvenlik ilkesi

**Finansal sistemlere erişim kesin olarak yasaktır.** Bu yasak banka, kredi kartı, kripto cüzdanı/borsası, ödeme sağlayıcıları, muhasebe-finans uygulamaları, fatura/ödeme başlatma ve finansal kimlik bilgilerini kapsar. Bu kural; sohbet, ajan, eklenti, komut satırı, tarayıcı otomasyonu ve gelecekteki güncellemeler dahil her bileşen için geçerlidir.

## İlk hedef

Önce güvenilir bir metin + kod ajanı yapılır. Ses, görsel ve video becerileri aynı çekirdeğe sonradan modül olarak eklenir. Böylece sistem erken kullanılabilir olur, karmaşıklık kontrollü artar.

## Çalıştırma (v2.2)

```bat
JarvisCore.bat
:: masaüstü penceresi (web arayüzü); tarayıcı için: JarvisCore.bat browser
:: alternatif: set PYTHONPATH=src && python -m uvicorn jarviscore.server.app:app --port 8765
```

Arayüz: http://127.0.0.1:8765 — Testler: `python -m pytest tests`

## Medya (ses / video)

Ağır medya bağımlılıkları izole `media-venv` ortamında çalışır
(`E:\JarvisCoreModels\runtime\media-venv`); modeller `E:\JarvisCoreModels`
altında tutulur. Tüm medya işlemleri politika motoru ve günlük kaydından
gerçekleşir.

| Uç | İşlev |
|---|---|
| `GET /api/media/status` | STT/TTS/video hazırlık durumu |
| `POST /api/media/transcribe` | `{path, language?}` → metin (faster-whisper large-v3-turbo, CUDA) |
| `POST /api/media/tts` | `{text, out_path?, voice?}` → WAV (Piper tr_TR-dfki-medium) |
| `POST /api/media/video` | `{prompt, frames?, steps?, height?, width?}` → arka plan işi (Wan2.2-TI2V-5B) |
| `GET /api/media/video/{job_id}` | Video işi durumu |
| `GET /api/media/jobs` | Tüm video işleri |
| `POST /api/media/upload_image` | Görsel yükleme → `{path}` (sonra `/api/chat` `image_path`) |

Ses/video CLI: `tools/media/media_cli.py` (media-venv python ile).

## Sohbet komutları

- `/model <ad>` `/modeller` — model listele/değiştir ("aktif modeli X olsun" da olur)
- `/konus <metin>` — Piper ile seslendir
- `/dinle <ses-dosyası>` — Whisper ile metne çevir
- `/video <prompt>` — Wan2.2 ile video üret (arka plan işi)
- `/yardim` — komut listesi
- Arayüzde 📎 ile görsel eklenebilir (Qwen3-VL / Gemma Vision ile analiz)

## Model altyapısı

Ollama bağımlılığı yoktur. Modeller GGUF dosyalarıdır; `llama-server`
(`C:\JarvisCore\runtime\llama.cpp`) ihtiyaç oldukça başlatılır, tek model
bellekte tutulur, ~10 dk boşta kalınca kendini kapatır. Büyük modeller
`C:\JarvisCore\models`, diğerleri `E:\JarvisCoreModels\gguf` altında.

## Entegrasyonlar (opsiyonel)

Dört harici paket tembel yüklenir — kurulu değilse ilgili özellikler
kapanır, ana akış etkilenmez. Durum: Ayarlar → Entegrasyonlar.

- **LiteLLM + Instructor** (`litellm`, `instructor`) — harici model
  tamamlama ve şemalı yapılandırılmış çıktı.
  `POST /api/extllm/complete`, `POST /api/extllm/structured`.
  OpenAI/Anthropic anahtarları Ayarlar → Hesap Bağlantıları'ndan
  otomatik çözülür.
- **TurkishNLP** (`turkishnlp`) — heceleme, bitişik yazı→kelime
  ayırma, Türkçe tespiti. `turkish.correct()` bitişik yazıları
  otomatik ayırır; `analyze()` `is_turkish` alanı döndürür.
- **Vektör hafıza** (`qdrant-client`, local mod) — anılar ve notlar
  bge-m3 embedding ile `data/qdrant/` altında indekslenir; sohbet
  her mesajda ilgili anıları prompt'a enjekte eder.
  `POST /api/vectormem/{index,search}`.
- **Subagent profilleri** — `/bol` swarm'ının alt görevlerine 8 rol
  (Araştırmacı, Kodcu, Testçi, İncelemeci, Güvenlik, Veri, Çevirmen,
  Planlayıcı) otomatik atanır; `swarm.forced_profile` ayarıyla
  zorlanabilir. `GET /api/subagents`.

Kalan işler için bkz. [ROADMAP.md](ROADMAP.md).

## Belgeler

- [Vizyon ve mimari](docs/01-vizyon-ve-mimari.md)
- [Güvenlik, internet ve öğrenme politikası](docs/02-guvenlik-ve-internet-politikasi.md)
- [Sürüm yol haritası](docs/03-surum-yol-haritasi.md)
- [Başlangıç takvimi](docs/04-baslangic-takvimi.md)
- [Ana ürün planı](docs/05-ana-urun-plani.md)
- [Donanım ve yerel model stratejisi](docs/06-donanim-ve-yerel-model-stratejisi.md)
- [Ajanlar ve uzmanlık paketleri](docs/07-ajanlar-ve-uzmanlik-paketleri.md)
- [Web araştırması ve kendini geliştirme](docs/08-web-arastirma-ve-kendini-gelistirme.md)
- [Güvenlik ve yetki mimarisi](docs/09-guvenlik-ve-yetki-mimarisi.md)
- [Teslim aşamaları ve kabul kriterleri](docs/10-teslim-asamalari-ve-kabul-kriterleri.md)
- [Çalışma takvimi ve karar noktaları](docs/11-calisma-takvimi-ve-karar-noktalari.md)
- [Arayüz ve deneyim vizyonu](docs/12-arayuz-ve-deneyim-vizyonu.md)
- [Ürün kimliği, ses ve logo briefi](docs/13-urun-kimligi-ses-ve-logo-briefi.md)
- [Yetki modları ve dış dünya politikası](docs/14-yetki-modlari-ve-dis-dunya-politikasi.md)
- [İlk uçtan uca SaaS kabul senaryosu](docs/15-ilk-ucdan-uca-kabul-senaryosu.md)
- [Çalışma konumları ve kritik alan koruması](docs/16-calisma-konumlari-ve-kritik-alan-koruması.md)
- [Teknoloji yığını kararı](docs/17-teknoloji-yigini-karari.md)
- [Ölçüm, test ve ilerleme takibi](tracking/01-metrikler-ve-testler.md)
- [Canlı sürüm durumu](tracking/02-surum-durumu.md)


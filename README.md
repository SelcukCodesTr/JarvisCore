# Marjio — Yerel Yapay Zekâ Çalışma Ortamı (v2.4.0)

Marjio, yerel modelleri kullanarak yazılım projelerini sohbet üzerinden planlayan, geliştiren, test eden ve takip eden kişisel yapay zekâ çalışma ortamıdır. FastAPI backend + pywebview/tek-sayfa web arayüzü; tüm etkiler politika motoru ve günlük kaydından geçer.

## Değiştirilemez güvenlik ilkesi

**Finansal sistemlere erişim kesin olarak yasaktır.** Bu yasak banka, kredi kartı, kripto cüzdanı/borsası, ödeme sağlayıcıları, muhasebe-finans uygulamaları, fatura/ödeme başlatma ve finansal kimlik bilgilerini kapsar. Bu kural; sohbet, ajan, eklenti, komut satırı, tarayıcı otomasyonu ve gelecekteki güncellemeler dahil her bileşen için geçerlidir.

## Temel prensipler

Bunlar değişmezdir; özellik eklenirken çiğnenemez.

1. **Güvenlik değiştirilemez** — finansal yasak her koşulda geçerli;
   her etki politika motoru + journal'dan geçer; onay öğrenimi
   silme/komut/sistem eylemlerini asla otomatik açamaz.
2. **Yerel öncelik** — modeller ve kullanıcı verisi yerelde yaşar;
   harici servisler opsiyonel, tembel yüklenir, ana akışı asla
   bloklamaz.
3. **Şeffaflık** — her kararın izi vardır (trace, `/neden`, journal,
   sağlık skoru); sistem "neden böyle yaptın" sorusuna deterministik
   cevap verebilmelidir.
4. **Kademeli otonomi** — güven kazanıldıkça tekrarlanan onaylar
   öğrenilir ve otomatikleşir; ama öğrenmeyle aşılamayan hard-coded
   sınırlar (finansal yasak, `_ABSOLUTE_DENY`) her zaman durur.
5. **Kullanıcı verisi dokunulmaz** — `data/` altındaki her şey
   kullanıcıya aittir; silme/değiştirme yalnızca açık onayla ve
   geri alınabilir yedekle olur.
6. **Modülerlik disiplini** — 600+ satır dosyalar modüllere ayrılır;
   ölü kod kalmaz; modüller arası bağlantılar uyumlu olur; kopya
   kod tabanı yerine tek kod + profil gating.
7. **Dayanıklılık** — atomik kayıt, kilitli store'lar, iş kayıt
   defteri, otomatik test koşusu; çökme/restart sonrası durum
   kaybolmaz, yarım işler hatırlanır.
8. **Dürüstlük** — sağlık skoru ve hata örüntüsü gerçek ölçüme
   dayanır; model bilmiyorsa "bilmiyorum" der, uydurma cevap
   üretilmez; başarısızlık journal'a düşer.
9. **Ölçülebilirlik** — telemetri, karar izi istatistikleri ve test
   coverage iddiaları destekler; "çalışıyor" demek testle kanıtlanır.

## İlk hedef

Önce güvenilir bir metin + kod ajanı yapılır. Ses, görsel ve video becerileri aynı çekirdeğe sonradan modül olarak eklenir. Böylece sistem erken kullanılabilir olur, karmaşıklık kontrollü artar.

## Çalıştırma

```bat
Marjio.bat
:: masaüstü penceresi (web arayüzü); tarayıcı için: Marjio.bat browser
:: alternatif: set PYTHONPATH=src && python -m uvicorn marjio.server.app:app --port 8765
```

Arayüz: http://127.0.0.1:8765 — Testler: `python -m pytest tests`
(~1146 test). Masaüstü kabuğu `Marjio.bat` veya `python -m marjio.desktop`
(tepsi-only için `--tray`).

Gereksinimler: Python 3.12 + `pyproject.toml` bağımlılıkları
(`pip install -e .` veya proje venv'i), `runtime/llama.cpp` altında
CUDA'lı llama.cpp build'i. Ağır medya bağımlılıkları izole
`media-venv`'de çalışır.

## Yetenekler

- **Sohbet + ajan döngüsü** — araç çağrıları (dosya, komut, web,
  medya), politika kapılı onaylar, plan yürütme, karar izi
  (`meta.trace` + `/neden`).
- **Ekip / swarm** — `/bol <görev>` planlayıcı→izole alt-ajanlar→
  sentez; `/ajan <rol> <görev>` tek profille ajan turu; `/ekip` ve
  `/tartisma` UI'dan çok-rollerli akışlar (`/api/team`, `/api/swarm`).
- **Bellek katmanları** — anılar + notlar (vektör indeksli),
  prosedürel bellek (başarılı run şablonları), niyet grafı, öğrenen
  kullanıcı profili; hepsi her turda bağlama enjekte edilir.
- **Otonomi** — onay kalıbı öğrenimi (onaylanan rutinler SERBEST'te
  otomatikleşir; silme/komut/sistem asla öğrenmeyle açılmaz), sağlık
  skoru, hata örüntüsü radarı, testwatch (kod değişince arka plan
  pytest + sonraki tur notu).
- **Otomasyon** — hatırlatıcılar (günlük/haftalık/yıllık/özel gün/
  brifing/zincir), koşul kuralları, webhook tetikleyiciler
  (`/api/hooks`), zamanlanmış işler, yedekleme + geri yükleme
  sihirbazı, haftalık rapor.
- **Model yönetimi** — GGUF envanteri, disk taraması + akıllı öneriler
  (envanter eşleşmesi, shard/fit uyarısı, görev/profil önerisi),
  VRAM/RAM yerleşim planı (tam GPU / MoE→CPU / kısmi / CPU), kıyaslama
  benchmark'ı, rol-bazlı yönlendirme.
- **Medya** — Whisper STT, Piper TTS, Wan2.2 video, Z-Image-Turbo
  görsel (ComfyUI), sesli komut.
- **WhatsApp** — Meta Cloud API (resmi) + Baileys kişisel-numara
  köprüsü (ertelendi); sohbet hattına bağlanır.
- **Ürün profilleri** — `core|business|pro` gating (route/araç/ayar
  görünürlüğü); satış demosu modu; MCP istemcisi + sunucusu.

## Sohbet komutları

- `/model <ad>` `/modeller` — model listele/değiştir ("aktif modeli X olsun" da olur)
- `/derin <mesaj>` — isteği derin profile sahip modele zorla
- `/ozet` — son 24 saatin brifingi · `/rapor [gün]` — aktivite raporu
- `/hafta` — haftalık satış özeti · `/plan <istek>` — işi alt adımlara böl
- `/bol <görev>` `/ajan <rol> <görev>` — swarm / tek-rol ajan turu
- `/hatirlat <metin> | <tip> <saat> [ek]` — hatırlatma/otomasyon kur
- `/hatirla <tercih>` — kalıcı kullanıcı tercihi kaydet
- `/konus <metin>` `/dinle <ses>` — TTS / STT
- `/video <prompt>` `/resim <prompt>` — video / görsel üretimi
- `/yazim <metin>` — Türkçe yazım denetimi · `/pano` — pano geçmişi
- `/checkpoint` — git commit · `/ruh [mod]` — kişilik modu
- `/isler` — arka plan işleri · `/mcp` — MCP sunucu durumu
- `/onay` `/onay-tum` `/reddet` — onay kuyruğu
- `/neden` (`/why`) — son turun karar izi · `/surum` — sürüm
- `/karakter` — seviye/XP/form dökümü (Toz→Çırak→Usta→Mimar→Efsane;
  statusbar'da 🎭 rozeti)
- `/yardim` — tam liste. Yetki: her komut politika motorundan geçer;
  riskli eylemler onay ister, finansal hedefler her zaman engellenir.

## Model altyapısı

Ollama bağımlılığı yoktur. Modeller GGUF dosyalarıdır; `llama-server`
(`runtime/llama.cpp`, CUDA) ihtiyaç oldukça başlatılır, tek model
bellekte tutulur, ~10 dk boşta kalınca kendini kapatır
(`idle_unload_seconds`).

Model dosyaları `E:\JarvisCoreModels\gguf` (+ `audio`, `image`,
`out`, `runtime` alt dizinleri) altında tutulur; model envanteri
`data/models.json`'da, tarama kökleri `models.model_roots`
ayarıyla genişletilebilir.

`models.allow_overcommit` ("Bellek aşımı serbest") açıkken RAM'den
büyük modeller `mmap` ile sayfalayarak yüklenebilir — yavaştır ama
çalışır; kapalıyken boyut denetimi sıkıdır. Model Yöneticisi paneli
(Ayarlar → Modeller) yerleşim planı, benchmark ve akıllı tarama
önerileri sunar. Ollama isteğe bağlı köprü olarak desteklenir
(`ollama://` backend kayıtları).

## Medya (ses / video / görsel)

Ağır medya bağımlılıkları izole `media-venv` ortamında çalışır
(`E:\JarvisCoreModels\runtime\media-venv`); modeller `E:\JarvisCoreModels`
altında tutulur. Tüm medya işlemleri politika motoru ve günlük kaydından
geçer.

| Uç | İşlev |
|---|---|
| `GET /api/media/status` | STT/TTS/video/görsel hazırlık durumu |
| `POST /api/media/transcribe` | `{path, language?}` → metin (faster-whisper large-v3-turbo, CUDA) |
| `POST /api/media/tts` | `{text, out_path?, voice?}` → WAV (Piper tr_TR-dfki-medium) |
| `POST /api/media/video` | `{prompt, frames?, steps?, height?, width?}` → arka plan işi (Wan2.2-TI2V-5B) |
| `POST /api/media/image` | `{prompt, ...}` → görsel (Z-Image-Turbo, ComfyUI :8188) |
| `GET /api/media/jobs` | Arka plan medya işleri |
| `POST /api/media/upload_image` | Görsel yükleme → `{path}` (sonra `/api/chat` `image_path`) |

Ses/video/görsel CLI: `tools/media/media_cli.py` (media-venv python ile).

## Entegrasyonlar (opsiyonel)

Dört harici paket tembel yüklenir — kurulu değilse ilgili özellikler
kapanır, ana akış etkilenmez. Durum: Ayarlar → Entegrasyonlar.

- **LiteLLM + Instructor** (`litellm`, `instructor`) — harici model
  tamamlama ve şemalı yapılandırılmış çıktı; `external_chat_model`
  doluysa ana sohbet de buradan geçer.
  `POST /api/extllm/complete`, `POST /api/extllm/structured`.
- **TurkishNLP** (`turkishnlp`) — heceleme, bitişik yazı→kelime
  ayırma, Türkçe tespiti.
- **Vektör hafıza** (`qdrant-client`, local mod) — anılar ve notlar
  bge-m3 embedding ile `data/qdrant/` altında indekslenir.
  `POST /api/vectormem/{index,search}`.
- **MCP** — `core/mcp.py` dış MCP sunucularını istemci olarak yönetir
  (araçlarını ajana açar); `mcp_server.py` ise Marjio'yu MCP sunucusu
  yapar (stdio, 9 araç).
- **Subagent profilleri** — 8 rol (Araştırmacı, Kodcu, Testçi,
  İncelemeci, Güvenlik, Veri, Çevirmen, Planlayıcı).

Geliştirme notları ve iç yol haritası ürün sahibinin yerel
belgelerindedir; bu depoda yayınlanmaz.

## Belgeler

Tasarım belgeleri, yol haritaları ve karar kayıtları bu depoda
yer almaz — ürün sahibinin yerel notlarıdır. Teknik bağlam için
kaynak kodundaki modül docstring'leri ve `tests/` süiti
başvurulabilir.

## Telif

Marjio © Kullanici — [MIT License](LICENSE). Kaynak kodu özgürce
kullanılabilir, değiştirilebilir ve dağıtılabilir.

## İletişim

- E-posta: ornek.kullanici@example.com
- Telefon: +90 546 473 86 28
- GitHub: [KullaniciCodesTr](https://github.com/KullaniciCodesTr)

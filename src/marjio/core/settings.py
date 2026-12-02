"""Kullanıcı ayarları — şema doğrulamalı kalıcı depo.

`data/settings.json` dosyasında saklanır. Her ayarın tipi, aralığı ve
varsayılanı SCHEMA içinde tanımlıdır; PUT ile gelen kısmi güncellemeler
doğrulanır, geçersizse reddedilir. Değişikliklerin canlı bileşenlere
nasıl uygulanacağı app.py'deki _apply_settings tarafından yapılır.
"""

from __future__ import annotations

import json
import time
from copy import deepcopy
from pathlib import Path
from typing import Any

from marjio.core import subagents as _subagents


class SettingSpec:
    """Tek bir ayarın tanımı."""

    def __init__(self, key: str, *, type_: str, default: Any,
                 label: str, help_text: str = "",
                 minimum: float | None = None, maximum: float | None = None,
                 options: list[str] | None = None,
                 readonly: bool = False, restart: bool = False,
                 hidden: bool = False) -> None:
        self.key = key
        self.type = type_                    # bool | int | float | str | list
        self.default = default
        self.label = label
        self.help = help_text
        self.minimum = minimum
        self.maximum = maximum
        self.options = options
        self.readonly = readonly
        self.restart = restart              # değişiklik restart ister
        self.hidden = hidden                # Ayarlar formunda gizle (özel UI'da yönetilir)


# Grup -> {anahtar: SettingSpec}. UI bu şemayı kullanarak formu çizer.
SCHEMA: dict[str, dict[str, SettingSpec]] = {
    "models": {
        "idle_unload_seconds": SettingSpec(
            "idle_unload_seconds", type_="int", default=600,
            label="Boşta kalma süresi",
            help_text="Model bu süre kullanılmayınca bellekten atılır. "
                      "0 = asla atma (model hep yüklü kalır).",
            options=[0, 300, 600, 1800, 3600], hidden=True),
        "auto_load_on_start": SettingSpec(
            "auto_load_on_start", type_="bool", default=False,
            label="Açılışta modeli yükle",
            help_text="Uygulama açıldığında seçili model belleğe alınır.",
            restart=True),
        "ctx_size": SettingSpec(
            "ctx_size", type_="int", default=8192,
            label="Bağlam boyutu (token)",
            help_text="Modelin hatırlayacağı azami konuşma uzunluğu. "
                      "Büyük değerler KV cache için çok RAM ister — "
                      "64K bu donanımda pratik değil; 32K üstünde "
                      "KV quantization önerilir.",
            options=[4096, 8192, 16384, 32768, 65536]),
        "kv_cache_quant": SettingSpec(
            "kv_cache_quant", type_="str", default="f16",
            label="KV cache quantization",
            help_text="f16 = tam hassasiyet; q8_0/q4_0 = KV cache'i "
                      "sıkıştırır, büyük bağlamda RAM tasarrufu sağlar "
                      "(hafif kalite kaybı olabilir).",
            options=["f16", "q8_0", "q4_0"], restart=True),
        "n_gpu_layers": SettingSpec(
            "n_gpu_layers", type_="int", default=-1,
            label="GPU katman sayısı",
            help_text="Otomatik = tüm katmanlar GPU'ya. Yalnızca "
                      "'Akıllı katman dağıtımı' (auto_offload) "
                      "KAPALIYKEN geçerli — açıkken plan_model "
                      "kendi hesaplar.",
            options=[-1, 0, 20, 40, 999]),
        "gpu_offload": SettingSpec(
            "gpu_offload", type_="str", default="auto",
            label="VRAM offload politikası",
            help_text="auto = model VRAM'e sığıyorsa tamamı GPU'da; "
                      "sığmıyorsa MoE modellerde uzmanlar CPU'da "
                      "tutulup VRAM rahatlatılır. all = her şeyi "
                      "zorla GPU'ya. cpu_moe = MoE uzmanlarını "
                      "her zaman CPU'da tut.",
            options=["auto", "all", "cpu_moe"], restart=True),
        "embed_model": SettingSpec(
            "embed_model", type_="str",
            default=r"E:\JarvisCoreModels\embed\bge-m3-Q4_K_M.gguf",
            label="Embedding modeli (GGUF)",
            help_text="Anlamsal bellek araması için bge-m3. Dosya "
                      "yoksa özellik devre dışı kalır; sohbet "
                      "modelini etkilemez.",
            restart=True),
        "embed_ngl": SettingSpec(
            "embed_ngl", type_="int", default=0,
            label="Embedding GPU katmanları",
            help_text="0 = tamamen CPU (varsayılan — VRAM'e dokunmaz, "
                      "ram dostu). 99 = tüm katmanlar GPU'da (daha "
                      "hızlı anlamsal arama, ~1 GB VRAM harcar). "
                      "Değişiklik bir sonraki embed çağrısında "
                      "geçerli olur; sunucu kendini yeniden başlatır.",
            options=[0, 99]),
        "auto_offload": SettingSpec(
            "auto_offload", type_="bool", default=True,
            label="Akıllı katman dağıtımı",
            help_text="Model VRAM'e sığmıyorsa katman sayısını "
                      "(n-gpu-layers) veya MoE CPU offload'u otomatik "
                      "hesaplar. Kapalıyken Ayarlar'daki sabit "
                      "n_gpu_layers değeri kullanılır.",
            restart=True),
        "allow_overcommit": SettingSpec(
            "allow_overcommit", type_="bool", default=False,
            label="Bellek aşımı serbest (mmap)",
            help_text="llama.cpp GGUF'u mmap ile yükler — dosya RAM'e "
                      "sığmasa bile sayfalayarak çalışır. Büyük MoE "
                      "modellerde (RAM'den büyük) yavaş ama çalışır; "
                      "açıkken ön denetim yalnızca KV + ~6GB çalışma "
                      "setini kontrol eder. Kapalı = dosya RAM+VRAM'e "
                      "sığmalı."),
        "auto_route": SettingSpec(
            "auto_route", type_="bool", default=False,
            label="Niyete göre model yönlendir",
            help_text="Kod sorularında coder, araştırmada derin model "
                      "otomatik seçilir. Kapalıyken seçili model kullanılır."),
        "auto_escalate": SettingSpec(
            "auto_escalate", type_="bool", default=True,
            label="Otomatik derin model eskalasyonu",
            help_text="Hızlı model tur limitini doldurur, hata verir veya "
                      "boş kalırsa derin profile bir kez düşer."),
        "native_tools": SettingSpec(
            "native_tools", type_="bool", default=True,
            label="Native araç çağrısı (function calling)",
            help_text="Ajan döngüsü llama.cpp'ye OpenAI tools şeması "
                      "gönderir — yapılandırılmış tool_calls. Sunucu "
                      "desteklemezse otomatik metin protokolüne düşer."),
        "external_chat_model": SettingSpec(
            "external_chat_model", type_="str", default="",
            label="Harici sohbet modeli (litellm)",
            help_text="Boş = yerel modeller. Doluysa litellm model "
                      "dizgisi (örn. openai/gpt-4o-mini, "
                      "openrouter/anthropic/claude-sonnet-4) tüm "
                      "sohbet çağrılarını üstlenir. API anahtarı "
                      "Hesap Bağlantıları'ndan veya *_API_KEY env "
                      "değişkeninden gelir; ücretlendirme sağlayıcıya "
                      "göre değişir."),
        "external_api_base": SettingSpec(
            "external_api_base", type_="str", default="",
            label="Harici API tabanı",
            help_text="OpenAI-uyumlu yerel sunucu için "
                      "(örn. http://localhost:8080/v1). Boş = "
                      "sağlayıcının varsayılanı."),
    },
    "media": {
        "tts_voice": SettingSpec(
            "tts_voice", type_="str", default="tr_TR-dfki-medium",
            label="TTS sesi",
            help_text="Kurulu sesler E:\\JarvisCoreModels\\audio\\piper "
                      "altındaki .onnx dosyaları — listeden seçilir; "
                      "yenisini klasöre ekleyince listede belirir."),
        "tts_persona": SettingSpec(
            "tts_persona", type_="str", default="asistan",
            label="Sesli asistan personası",
            options=["asistan", "arkadaş", "öğretmen", "oyuncu",
                     "çocuklara anlatır gibi", "resmi danışman",
                     "haber spikeri", "film anlatıcısı", "dedektif",
                     "büyükanne", "robot/android", "neşeli çocuk",
                     "kıdemli profesör", "enerjik sunucu"],
            help_text="Yanıtların karakteri ve üslubu — seslendirmede "
                      "aynı metin okunduğu için tona dolaylı yansır; "
                      "sesin kendisini değiştirmek için TTS sesi "
                      "ayarını kullan."),
        "tts_style": SettingSpec(
            "tts_style", type_="str", default="dogal ve sıcak",
            label="Yanıt tonu / tarz",
            options=["dogal ve sıcak", "resmi", "enerjik", "sakin",
                     "oyuncu", "fısıltı", "derin ve tok", "neşeli",
                     "dram", "hızlı tempo", "ağırbaşlı"],
            help_text="Yanıt metninin duygu tonu — Piper sesini "
                      "değiştirmez; yalnızca üslubu etkiler."),
        "tts_auto_speak": SettingSpec(
            "tts_auto_speak", type_="bool", default=False,
            label="Yanıtları seslendir",
            help_text="Model yanıtları otomatik olarak sesli okunur."),
        "stt_language": SettingSpec(
            "stt_language", type_="str", default="tr",
            label="STT dili", options=["tr", "en", "de", "fr", "auto"],
            help_text="auto = Whisper dili kendisi belirler. tr "
                      "sabitliyken İngilizce vb. konuşma yanlış "
                      "tanınabilir — emin değilsen auto seç."),
        "video_frames": SettingSpec(
            "video_frames", type_="int", default=49,
            label="Video kare sayısı",
            help_text="4n+1 formatı; ~2sn@24fps = 49 kare.",
            options=[25, 33, 41, 49, 57, 81, 97]),
        "video_steps": SettingSpec(
            "video_steps", type_="int", default=30,
            label="Video adım sayısı",
            help_text="Az = hızlı/düşük kalite, çok = yavaş/kaliteli.",
            options=[20, 30, 40, 50, 60]),
        "video_height": SettingSpec(
            "video_height", type_="int", default=480,
            label="Video yükseklik", options=[240, 360, 480, 540, 720]),
        "video_width": SettingSpec(
            "video_width", type_="int", default=832,
            label="Video genişlik", options=[320, 480, 640, 832, 1280]),
        "video_guidance": SettingSpec(
            "video_guidance", type_="float", default=5.0,
            label="Video guidance",
            help_text="Yüksek = prompt'a daha sadık, düşük = daha serbest.",
            options=[3.0, 5.0, 7.5, 10.0]),
        "vram_min_mb": SettingSpec(
            "vram_min_mb", type_="int", default=9216,
            label="Min. boş VRAM (video)",
            help_text="Bunun altındaysa video üretimi başlatılmaz.",
            options=[4096, 6144, 9216, 12288]),
        "image_vram_min_mb": SettingSpec(
            "image_vram_min_mb", type_="int", default=6144,
            label="Min. boş VRAM (görsel)",
            help_text="Bunun altındaysa görsel üretimi başlatılmaz.",
            options=[4096, 6144, 8192, 10240]),
        "ram_min_mb": SettingSpec(
            "ram_min_mb", type_="int", default=12288,
            label="Min. boş RAM (medya)",
            help_text="Video ve görsel üretiminde ortak RAM eşiği — "
                      "bunun altındaysa üretim başlatılmaz.",
            options=[8192, 10240, 12288, 16384]),
        "image_prompt_suffix": SettingSpec(
            "image_prompt_suffix", type_="str", default="",
            label="Görsel prompt eki",
            help_text="Her görsel üretim prompt'unun sonuna eklenir "
                      "(örn. ', highly detailed, sharp focus'). Boş = "
                      "olduğu gibi gönderilir."),
        "video_prompt_suffix": SettingSpec(
            "video_prompt_suffix", type_="str", default="",
            label="Video prompt eki",
            help_text="Her video üretim prompt'unun sonuna eklenir. "
                      "Boş = olduğu gibi gönderilir."),
        "voice_notify": SettingSpec(
            "voice_notify", type_="bool", default=False,
            label="Üretim sesli anonsu",
            help_text="Video/görsel işi bitince kısa sesli bildirim "
                      "('video hazır'). TTS çalışır durumda olmalı."),
        "voice_quiet": SettingSpec(
            "voice_quiet", type_="str", default="",
            label="Sessiz saatler (sesli anons)",
            help_text="'SS:DD-SS:DD' biçiminde, örn. 23:00-08:00 — "
                      "bu aralıkta sesli anons çalmaz. Boş = her zaman."),
        "prune_days": SettingSpec(
            "prune_days", type_="int", default=30,
            label="Medya arşiv yaşı (gün)",
            help_text="Gece bakımında bu günden eski çıktılar "
                      "<kök>/_arsiv/ altına taşınır (silinmez)."),
        "comfyui_autostart": SettingSpec(
            "comfyui_autostart", type_="bool", default=True,
            label="ComfyUI'yi otomatik başlat",
            help_text="Görsel üretiminde / uygulama açılışında ComfyUI "
                      "sunucusu erişilebilir değilse kendiliğinden "
                      "başlatılır."),
        "comfyui_url": SettingSpec(
            "comfyui_url", type_="str",
            default="http://127.0.0.1:8188",
            label="ComfyUI sunucu adresi",
            help_text="Sağlık kontrolü ve istekler için tam taban URL. "
                      "Uzak bir ComfyUI örneğine bağlanmak için "
                      "değiştirin. Elle değiştirilmediyse port "
                      "ayarına otomatik eşitlenir."),
        "comfyui_port": SettingSpec(
            "comfyui_port", type_="int", default=8188,
            label="ComfyUI portu",
            help_text="Yalnızca ComfyUI'yi biz başlatırsak kullanılır "
                      "(sunucu --port argümanı). URL'i elle "
                      "değiştirdiysen port onu ezmez — ikisini de "
                      "tutarlı tut.",
            minimum=1, maximum=65535),
        "comfyui_extra_args": SettingSpec(
            "comfyui_extra_args", type_="str", default="",
            label="ComfyUI ek argümanlar",
            help_text="Boşlukla ayrılmış ek komut satırı bayrakları "
                      "(örn. --normalvram --force-fp16)."),
    },
    "policy": {
        "mode": SettingSpec(
            "mode", type_="str", default="kisitli",
            label="Yetki modu",
            options=["yasak", "kisitli", "serbest"],
            help_text="yasak = yalnızca yerel okuma/planlama, ağ ve "
                      "yazma kapalı; kısıtlı = riskli eylemler onay "
                      "ister; serbest = kısıtlı + write_local için "
                      "öğrenen otonomi (aynı klasöre ≥5 onay/0 red "
                      "→ otomatik; /guven ve proje trust=high da "
                      "write_local'i açar). Her modda: finans engeli, "
                      "sistem konumu red-line, tehlikeli komutlar ve "
                      "EXTERNAL_SEND/ACCOUNT_ACTION/SOCIAL_POST/"
                      "SYSTEM_CHANGE/INSTALL/DOWNLOAD/DELETE_LOCAL "
                      "daima onay ister — serbest bile bunları açmaz."),
        "require_approval_run_command": SettingSpec(
            "require_approval_run_command", type_="bool", default=True,
            label="Komut çalıştırmada onay iste",
            help_text="Kapatılırsa run_command onaysız çalışır (riskli)."),
        "require_approval_write": SettingSpec(
            "require_approval_write", type_="bool", default=True,
            label="Dosya yazmada onay iste"),
        "require_approval_fetch": SettingSpec(
            "require_approval_fetch", type_="bool", default=False,
            label="URL okumada onay iste"),
        "require_approval_delete": SettingSpec(
            "require_approval_delete", type_="bool", default=True,
            label="Silme işleminde onay iste",
            help_text="Kapatılırsa delete_path onaysız çalışır "
                      "(geri alınamaz — riskli)."),
        "require_approval_social": SettingSpec(
            "require_approval_social", type_="bool", default=True,
            label="Sosyal medya postunda onay iste",
            help_text="Kapatılırsa sosyal_post onaysız paylaşır "
                      "(herkese açık, geri alınamaz — riskli)."),
        "social_autonomy": SettingSpec(
            "social_autonomy", type_="str", default="onay",
            label="Sosyal medya özerkliği",
            options=["onay", "otomatik"],
            help_text="onay = her paylaşım onay ister; otomatik = "
                      "içerik hattı ve zamanlanmış postlar onaysız "
                      "paylaşılır (riskli — herkese açık içerik "
                      "geri alınamaz). require_approval_social "
                      "açıkça ayarlandıysa o kazanır."),
        "social_max_posts_hour": SettingSpec(
            "social_max_posts_hour", type_="int", default=10,
            label="Saatlik paylaşım limiti",
            help_text="Otomatik modda bir saatte en fazla kaç post "
                      "paylaşılır (0 = sınırsız)."),
        "social_max_posts_day": SettingSpec(
            "social_max_posts_day", type_="int", default=50,
            label="Günlük paylaşım limiti",
            help_text="Otomatik modda günde en fazla kaç post "
                      "paylaşılır (0 = sınırsız)."),
        "social_daily_instagram": SettingSpec(
            "social_daily_instagram", type_="int", default=0,
            label="Instagram günlük kota",
            help_text="Günde en fazla kaç Instagram paylaşımı "
                      "(0 = varsayılan 25)."),
        "social_daily_youtube": SettingSpec(
            "social_daily_youtube", type_="int", default=0,
            label="YouTube günlük kota",
            help_text="Günde en fazla kaç YouTube paylaşımı "
                      "(0 = varsayılan 10)."),
        "social_daily_tiktok": SettingSpec(
            "social_daily_tiktok", type_="int", default=0,
            label="TikTok günlük kota",
            help_text="Günde en fazla kaç TikTok paylaşımı "
                      "(0 = varsayılan 10)."),
        "critical_dirs": SettingSpec(
            "critical_dirs", type_="list", default=[],
            label="Korumalı klasörler",
            help_text='Her satıra bir yol: ["E:\\\\Önemli", '
                      '"D:\\\\Arsiv"] — içlerinde yazma/silme/'
                      "komut onay ister."),
        "focus_hours": SettingSpec(
            "focus_hours", type_="str", default="",
            label="Odak saatleri",
            help_text="'SS:DD-SS:DD' biçiminde (örn. 09:00-12:00) — "
                      "bu aralıkta ayarlardaki onay bayraklarından "
                      "bağımsız tüm yazma/silme/komut işlemleri onay "
                      "ister. Gece yarısını aşan aralıklar desteklenir. "
                      "Boş = kapalı."),
        # Finans engeli bilinçli olarak burada YOK — değiştirilemez.
    },
    "chat": {
        "review_pass": SettingSpec(
            "review_pass", type_="bool", default=False,
            label="İkinci göz (eleştiri turu)",
            help_text="Her yanıttan sonra model aynı yanıtı bir kez "
                      "eleştirir/düzeltir — kalite artar, ~2x süre "
                      "sürer. Yalnızca model yanıtlarında çalışır."),
        "personality": SettingSpec(
            "personality", type_="str", default="kuru",
            label="Ruh modu / kişilik",
            options=["kuru", "normal", "espri", "resmi", "ruh"],
            help_text="Modelin karakteri: kuru=ince mizah, normal="
                      "dengeli, espri=enerjik mizah, resmi=mesafeli, "
                      "ruh=tam kişilik. Sana hitap/emoji/uzunluk "
                      "tercihleri için Persona grubuna bak."),
        "brief_llm": SettingSpec(
            "brief_llm", type_="bool", default=False,
            label="Brifinge model yorumu",
            help_text="/ozet çıktısına modelin 2-3 cümlelik yorumu "
                      "eklenir. Yalnızca verilen olgular yorumlanır; "
                      "model kapalıysa veya hata verirse deterministik "
                      "brifing aynen döner. Ek ~birkaç saniye sürer."),
        "plan_first": SettingSpec(
            "plan_first", type_="bool", default=True,
            label="Plan-önce ajan modu",
            help_text="Çok adımlı iş isteklerinde ajana başlamadan "
                      "önce tek bir plan turu atılır; plan bağlama "
                      "not olarak eklenir ve adım-adım + doğrulama "
                      "talimatı verilir. Basit isteklerde çalışmaz."),
        "reflection": SettingSpec(
            "reflection", type_="bool", default=False,
            label="Ajan yansıması (reflection)",
            help_text="Çok araçlı başarılı iş bitince model işe "
                      "kendi değerlendirmesini üretir — journal'a "
                      "düşer. Ek bir model çağrısı sürer. Ayar hiç "
                      "değiştirilmediyse Usta+ seviyede varsayılan "
                      "açık çalışır."),
        "autonomous_rescue": SettingSpec(
            "autonomous_rescue", type_="bool", default=True,
            label="Otonom kurtarma (smolagents)",
            help_text="Birincil ajan döngüsü eylem isteğini teslim "
                      "edemezse (sıfır araç, kanıtsız/çürütülmüş "
                      "iddia, boş final) istek ikinci motora "
                      "(smolagents ToolCallingAgent) devredilir — "
                      "'yazdığım ne ise yapılsın' garantisi. Tüm "
                      "backend yollarında geçerli. Ek model çağrıları "
                      "sürer; kapalıysa eski davranış kalır."),
        "deep_analysis": SettingSpec(
            "deep_analysis", type_="bool", default=False,
            label="Derin analiz modu",
            help_text="Sohbet/analiz cevaplarında modele adım adım "
                      "düşünme talimatı eklenir (soruyu parçala, "
                      "alternatifleri değerlendir, varsayımları yaz). "
                      "Think-destekli modellerde (Qwen3 instruct, "
                      "gpt-oss) native thinking flag'i de gönderilir "
                      "— akıl yürütme 'Düşünce' kutusunda görünür. "
                      "Eylem isteklerinde devreye girmez."),
        "thinking_effort": SettingSpec(
            "thinking_effort", type_="str", default="",
            label="Thinking eforu",
            options=["", "xhigh", "medium", "low"],
            help_text="Derin analiz modunda native thinking "
                      "destekleyen modellerde akıl yürütme eforu. "
                      "Boş = model varsayılanı (Qwen3.8'de xhigh — "
                      "çok yavaş olabilir); 'medium' dengeli, "
                      "'low' en hızlı. gpt-oss'ta high/medium/low."),
        "agent_max_calls": SettingSpec(
            "agent_max_calls", type_="int", default=100,
            label="Ajan model-çağrı bütçesi",
            help_text="Tek bir run_agent çalışmasında izin verilen "
                      "toplam model çağrısı (üretim turları + retry "
                      "+ DoD jüri; segment tavanından bağımsız sert "
                      "sınır). Bütçe dolunca run dürüst 'devam et' "
                      "notuyla durur — 6 tok/s sınıfı modellerde "
                      "100+ turluk run'ların saatlerce sürmesini "
                      "keser. 0 = sınırsız (eski davranış)."),
        "agent_max_seconds": SettingSpec(
            "agent_max_seconds", type_="int", default=1800,
            label="Ajan süre bütçesi (sn)",
            help_text="Tek run_agent çalışmasının duvar-saati üst "
                      "sınırı. Dolunca run bütçe notuyla durur; "
                      "'devam et' ile kaldığı yerden sürer. "
                      "0 = sınırsız."),
        "dod_judge": SettingSpec(
            "dod_judge", type_="bool", default=True,
            label="DoD jüri denetimi",
            help_text="Eylem isteklerinde turun final yanıtından önce "
                      "bağımsız bir jüri çağrısı çalışır; istek "
                      "karşılanmadıysa eksik açıklaması modele "
                      "geri beslenir (tur başına en fazla 3 kez, "
                      "yalnız ilerleme varken). Her ateşleme bir ek "
                      "model çağrısıdır — yavaş modellerde kapatmak "
                      "tur başına belirgin süre kazandırır."),
        "dod_judge_model": SettingSpec(
            "dod_judge_model", type_="str", default="",
            label="DoD jüri modeli (harici)",
            help_text="Boşsa jüri aynı modelle (veya işçi harici "
                      "modelse yerel modelle) denetler. LiteLLM "
                      "dizgisi yazılırsa (örn. openai/gpt-4o-mini) "
                      "jüri o modelle koşar — self-grading bias "
                      "kırılır. external_api_base ile birlikte "
                      "kullanılır."),
        "work_model": SettingSpec(
            "work_model", type_="str", default="",
            label="İş modeli (harici, yalnız eylem turları)",
            help_text="external_chat_model'den farkı: bu ayar YALNIZCA "
                      "kod/eylem isteklerini (dosya, test, düzeltme, "
                      "araştırma-uygulama) harici modele yollar; sohbet "
                      "yerel modelde kalır. LiteLLM dizgisi "
                      "(örn. openai/gpt-4o-mini); external_api_base "
                      "ile birlikte çalışır. İkisi de doluysa "
                      "external_chat_model her şeyi üstlenir."),
    },
    "swarm": {
        "forced_profile": SettingSpec(
            "forced_profile", type_="str", default="auto",
            label="Swarm rol zorlaması",
            help_text="Boş/auto = her alt göreve metnine göre otomatik "
                      "rol atanır. Bir profil seçilirse /bol ve /ekip "
                      "tüm alt görevleri o rolle çalıştırır.",
            options=["auto"] + sorted(_subagents.SUBAGENT_PROFILES)),
        "plan_approval": SettingSpec(
            "plan_approval", type_="bool", default=False,
            label="Plan onayı",
            help_text="Açıkken /bol görevini planlayıcı böldükten sonra "
                      "alt görevler çalışmadan önce planı gösterir; "
                      "/onay ile devam, /reddet ile iptal edilir. "
                      "Plan ~30 dk sonra geçersiz olur."),
    },
    "ui": {
        "theme": SettingSpec(
            "theme", type_="str", default="dark",
            label="Tema (Q3)",
            options=["dark", "light", "morlak", "okyanus", "sepya"],
            help_text="Hazır paletler: gece(koyu)/gün(light)/morlak/"
                      "okyanus/sepya. Anında uygulanır."),
        "accent_color": SettingSpec(
            "accent_color", type_="str", default="",
            label="Vurgu rengi (Q3)",
            help_text="Özel hex renk, örn. #7aa2f7. Boş bırakırsan "
                      "paletin varsayılan rengi kullanılır."),
        "density": SettingSpec(
            "density", type_="str", default="rahat",
            label="Yoğunluk (Q3)", options=["rahat", "kompakt"],
            help_text="Kompakt: daha küçük boşluklar, daha fazla içerik."),
        "font_family": SettingSpec(
            "font_family", type_="str", default="system",
            label="Yazı tipi (Q3)", options=["system", "mono"],
            help_text="system: arayüz yazı tipi, mono: kod yazı tipi."),
        "font_scale": SettingSpec(
            "font_scale", type_="float", default=1.0,
            label="Yazı boyutu",
            minimum=0.85, maximum=1.3,
            help_text="Tüm arayüzü orantılı büyütür/küçültür "
                      "(%85–%130). Ayarlar panelindeki kaydırıcıyla "
                      "anlık önizlenir."),
        "accessibility_preset": SettingSpec(
            "accessibility_preset", type_="str", default="kapalı",
            label="Erişilebilirlik ön ayarı",
            options=["kapalı", "büyük yazı", "yüksek kontrast", "sakin"],
            help_text="Tek seçimde görünüm ayarlarını paketler: "
                      "büyük_yazi=yazı %120+rahat yoğunluk, "
                      "yüksek_kontrast=açık tema+kompakt, "
                      "sakin=kompakt+küçük yazı. Sonradan elle "
                      "değiştirirsen ön ayar kapanır."),
        "auto_theme": SettingSpec(
            "auto_theme", type_="str", default="kapalı",
            label="Gece teması",
            options=["kapalı", "light", "dark"],
            help_text="20:00–07:00 arasında seçili temaya geçer; "
                      "gündüz 'Tema' ayarındaki görünüme döner. "
                      "Tema kaydırıcısı/geçişi gece de çalışır."),
        "notifications": SettingSpec(
            "notifications", type_="bool", default=True,
            label="Uygulama içi bildirimler",
            help_text="İş bitişleri ve onay istekleri için uyarı."),
        "os_notifications": SettingSpec(
            "os_notifications", type_="bool", default=False,
            label="Sistem bildirimi (Windows)",
            help_text="İş bitince Windows toast bildirimi göster."),
        "quiet_hours": SettingSpec(
            "quiet_hours", type_="str", default="",
            label="Sessiz saatler",
            help_text="Örn. 23:00-08:00 — bu aralıkta Windows toast "
                      "gösterilmez (onay bildirimleri hariç); "
                      "uygulama içi bildirim akışı normal çalışır. "
                      "Boş = kapalı."),
        "auto_read_hours": SettingSpec(
            "auto_read_hours", type_="float", default=0,
            label="Otomatik okundu (saat)",
            minimum=0, maximum=168,
            help_text="0 = kapalı. >0 ise info/sistem/test türü "
                      "bildirimler bu süreden eskiyse otomatik "
                      "okunmuş sayılır — rozet şişmez. Onay, "
                      "hatırlatma ve ajan bildirimleri asla "
                      "otomatik okunmaz."),
        "reminder_voice": SettingSpec(
            "reminder_voice", type_="bool", default=True,
            label="Sesli hatırlatıcı",
            help_text="Hatırlatma çaldığında önce bip, sonra metni "
                      "Türkçe sesle okur (Piper TTS)."),
        "show_thumbnails": SettingSpec(
            "show_thumbnails", type_="bool", default=True,
            label="Görsel önizlemeleri",
            help_text="Eklenen görsellerin küçük halini göster."),
        "show_wizard_on_start": SettingSpec(
            "show_wizard_on_start", type_="bool", default=False,
            label="Açılış sihirbazı",
            help_text="Her açılışta karşılama sihirbazını (mikrofon "
                      "izni, model önerisi, ilk görev) göster. Kapalıysa "
                      "sadece cihazın ilk çalıştırmasında sorulur."),
    },
    # Q5 — karakter tonu (system prompt'a yansır, persona.json'dan ayrı)
    "persona": {
        "hitap": SettingSpec(
            "hitap", type_="str", default="sen",
            label="Hitap şekli", options=["sen", "siz"],
            help_text="Marjio sana nasıl hitap etsin?"),
        "emoji": SettingSpec(
            "emoji", type_="str", default="orta",
            label="Emoji yoğunluğu", options=["az", "orta", "çok"],
            help_text="Yanıtlarda emoji kullanım sıklığı."),
        "uzunluk": SettingSpec(
            "uzunluk", type_="str", default="dengeli",
            label="Cevap uzunluğu",
            options=["kısa", "dengeli", "detaylı"],
            help_text="Kısa: net tek paragraf; detaylı: adım adım."),
        "ses_tonu": SettingSpec(
            "ses_tonu", type_="str", default="ciddi",
            label="Ses tonu", options=["ciddi", "neşeli", "kısa"],
            help_text="Metin üslubuna yansır (prompt'a not olarak "
                      "eklenir). Seslendirme için Medya grubundaki "
                      "TTS persona/stil ayarları kullanılır."),
    },
    "system": {
        "autostart": SettingSpec(
            "autostart", type_="bool", default=False,
            label="Windows açılışında başlat"),
        "start_minimized": SettingSpec(
            "start_minimized", type_="bool", default=False,
            label="Küçültülmüş başlat",
            help_text="Açılışta pencere tepsiye gizlenir; tepsi "
                      "simgesinden 'Göster' ile açılır. Tepsi "
                      "simgesi kurulamazsa pencere yine görünür "
                      "açılır."),
        "journal_keep_days": SettingSpec(
            "journal_keep_days", type_="int", default=30,
            label="Günlük saklama", options=[7, 30, 90, 365],
            help_text="Bundan eski günlük kayıtları gece "
                      "bakımında budanır (denetim izi için "
                      "seçenekleri geniş tut)."),
        "backup_interval_days": SettingSpec(
            "backup_interval_days", type_="int", default=0,
            label="Otomatik yedekleme (gün)",
            options=[0, 1, 7],
            help_text="0=kapalı. >0 ise data/ bu aralıkta bir "
                      "data/backups/ altına zip'lenir."),
        "backup_keep": SettingSpec(
            "backup_keep", type_="int", default=7,
            label="Yedek saklama sayısı",
            help_text="data/backups/ altında tutulan en yeni zip "
                      "sayısı; eskileri otomatik silinir."),
        "backup_max_mb": SettingSpec(
            "backup_max_mb", type_="int", default=2048,
            label="Yedek toplam sınırı (MB)",
            help_text="Yedeklerin toplam boyutu bunu aşarsa en "
                      "eskiler silinir (0=kapalı)."),
        "backup_mode": SettingSpec(
            "backup_mode", type_="str", default="tam",
            label="Yedekleme türü",
            options=["tam", "artimli"],
            help_text="tam = her seferinde tüm data/. artimli = "
                      "yalnızca son yedekten beri değişen dosyalar "
                      "(çok daha küçük/hızlı); geri yükleme mevcut "
                      "data/ üzerine uygulanmalı — sıfırdan kurulumda "
                      "tam yedek gerekir."),
        "backup_remote_dir": SettingSpec(
            "backup_remote_dir", type_="str", default="",
            label="Yedek uzak kopya klasörü",
            help_text="Doluysa her yedek bu klasöre de kopyalanır "
                      "(örn. ikinci disk D:\\MarjioYedek). Boş = "
                      "yalnızca data/backups/."),
        "lan_hosts": SettingSpec(
            "lan_hosts", type_="list", default=[],
            label="LAN'a açık hostlar",
            help_text="Her satıra bir IP/host (örn. 192.168.1.10 veya "
                      "DESKTOP-ABC). Doluysa bu adreslerden gelen "
                      "istekler de kabul edilir — eser link'lerini "
                      "aynı ağdaki cihazlarla paylaşmak için. Boş = "
                      "yalnızca localhost. DİKKAT: token yoksa API "
                      "ağdaki herkese açık olur."),
        "timed_modes": SettingSpec(
            "timed_modes", type_="list", default=[],
            label="Zamanlanmış mod",
            help_text='Her satıra bir JSON nesnesi: {"start":"09:00",'
                      '"end":"12:00","mode":"serbest"} — aralıkta mod '
                      "geçici değişir, bitince pencere öncesi moda "
                      "döner. Boş = kapalı."),
    },
    "night": {
        "bench_refresh": SettingSpec(
            "bench_refresh", type_="bool", default=True,
            label="Gece model kıyaslaması",
            help_text="02:00–05:00 arası boşta: son kıyaslama 7 "
                      "gündür eskiyse ilk 2 aktif GGUF modeli "
                      "sessizce yeniden kıyaslar."),
        "memory_consolidate": SettingSpec(
            "memory_consolidate", type_="bool", default=True,
            label="Gece bellek temizliği",
            help_text="02:00–05:00 arası bellek birleştirme ve "
                      "budama çalıştırır; sonuç sabah brifingine "
                      "düşer."),
        "repair_queue": SettingSpec(
            "repair_queue", type_="bool", default=True,
            label="Gece onarım kuyruğu",
            help_text="Öneri çipleriyle onayladığın onarım görevleri "
                      "02:00–05:00 arasında sırayla çalışır (günde "
                      "en fazla 1); sonuç sabah brifingine düşer."),
        "media_prune": SettingSpec(
            "media_prune", type_="bool", default=True,
            label="Gece medya arşivleme",
            help_text="02:00–05:00 arası 'Medya arşiv yaşı' ayarındaki "
                      "günden eski çıktılar <kök>/_arsiv/ altına taşınır "
                      "(silinmez). Sonuç sabah brifingine düşer."),
        "project_digest": SettingSpec(
            "project_digest", type_="bool", default=True,
            label="Gece proje özeti",
            help_text="02:00–05:00 arası son 24 saatin proje "
                      "aktivitesini ve projeye bağlı yarım görevleri "
                      "sabah brifingine satır olarak ekler."),
        "backup_verify": SettingSpec(
            "backup_verify", type_="bool", default=True,
            label="Gece yedek doğrulaması",
            help_text="02:00–05:00 arası en yeni yedeğin CRC "
                      "bütünlüğü kontrol edilir; bozuksa sabah "
                      "brifinginde uyarı çıkar."),
    },
    "snapshot": {
        "auto_policy": SettingSpec(
            "auto_policy", type_="bool", default=True,
            label="Politika değişiminde otomatik snapshot",
            help_text="politika.mode veya onay ayarları değişince "
                      "önce 'oto-…' adlı snapshot alınır — geri "
                      "dönüş noktası unutulmaz."),
        "auto_bulk": SettingSpec(
            "auto_bulk", type_="int", default=10, minimum=0,
            maximum=200,
            label="Toplu ayar değişiminde snapshot",
            help_text="Tek istekte bu kadar+ ayar değişirse otomatik "
                      "snapshot alınır. 0 = kapalı."),
        "daily_idle": SettingSpec(
            "daily_idle", type_="bool", default=True,
            label="Gece boşta günlük snapshot",
            help_text="02:00–05:00 arasında o gün journal aktivitesi "
                      "varsa ve günlük snapshot alınmadıysa 'gün "
                      "sonu' snapshot'ı alınır (50 kayıt sınırı "
                      "içinde en eski düşer)."),
    },
    "ekip": {
        "roles": SettingSpec(
            "roles", type_="list", default=[],
            label="Özel ekip rolleri",
            help_text='JSON liste: [{"ad":"Analist","yonerge":"..."}, ...] '
                      '— boşsa varsayılan Mimar/Uygulayıcı/Eleştirmen '
                      'kullanılır. /ekip ve /tartisma bu rolleri kullanır.'),
    },
    "takvim": {
        "custom_days": SettingSpec(
            "custom_days", type_="list", default=[],
            label="Özel günler",
            help_text='JSON liste: [{"ad":"Yıldönümü","tarih":"MM-DD"} '
                      'yıllık tekrar eder; "YYYY-MM-DD" tek seferlik. '
                      'Hatırlatmada "ozel:<ad>" olarak kullanılır.'),
        "weather_city": SettingSpec(
            "weather_city", type_="str", default="",
            label="Hava durumu şehri",
            help_text="Özel gün / hava durumu hatırlatmalarında "
                      "kullanılır (örn. Istanbul)."),
    },
    "kosullar": {
        "rules": SettingSpec(
            "rules", type_="list", default=[],
            label="Koşul kuralları",
            help_text='JSON liste: [{"metrik":"gpu_util","op":">",'
                      '"deger":90,"mesaj":"GPU aşırı yüklü",'
                      '"enabled":true}] — metrikler: gpu_util, '
                      'gpu_temp, vram_used_gb, vram_used_pct, '
                      'ram_used_pct, ram_free_gb, disk_free_gb; '
                      'op: >,>=,<,<=,==. Sağlanınca bildirim gider '
                      '(60sn kontrol); enabled:false kuralı duraklatır; '
                      'bildir:false bildirimi susturur (journal yine '
                      'yazar — gürültülü metrikler için).'),
    },
    "paths": {
        "model_roots": SettingSpec(
            "model_roots", type_="list", default=None,
            label="Model kökleri",
            help_text="GGUF taraması yapılacak klasörler (her satıra "
                      "bir yol). Boş = varsayılan C:\\JarvisCore\\models.",
            restart=True),
        "media_root": SettingSpec(
            "media_root", type_="str",
            default=r"E:\JarvisCoreModels",
            label="Medya kökü",
            help_text="Ses/video modelleri, ComfyUI ve çıktıların "
                      "kökü — media-venv de burada aranır. Yeni kökte "
                      "runtime\\media-venv ve model dosyaları hazır "
                      "olmalı.",
            restart=True),
    },
    "whatsapp": {
        "enabled": SettingSpec(
            "enabled", type_="bool", default=False,
            label="WhatsApp köprüsü",
            help_text="Açıkken gelen WhatsApp mesajları Marjio'ya "
                      "iletirilir. Gateway: cloud = resmi Meta API "
                      "(ticari numara), baileys = kişisel numara "
                      "(QR eşleştirme, ban riski var)."),
        "gateway": SettingSpec(
            "gateway", type_="str", default="cloud",
            label="WhatsApp gateway",
            help_text="cloud = Meta Cloud API; baileys = kişisel "
                      "numara (Node köprüsü, QR ile eşleştirilir).",
            options=["cloud", "baileys"]),
        "phone_number_id": SettingSpec(
            "phone_number_id", type_="str", default="",
            label="Phone Number ID",
            help_text="Meta App Dashboard → WhatsApp → API Setup."),
        "access_token": SettingSpec(
            "access_token", type_="str", default="",
            label="Erişim token'ı",
            help_text="Kalıcı (system user) token önerilir."),
        "verify_token": SettingSpec(
            "verify_token", type_="str", default="",
            label="Verify token",
            help_text="Webhook doğrulamasında Meta'ya verdiğin gizli "
                      "metin — sen uydurursun."),
        "app_secret": SettingSpec(
            "app_secret", type_="str", default="",
            label="App secret (opsiyonel)",
            help_text="Tanımlanırsa gelen isteklerin X-Hub-Signature-256 "
                      "imzası doğrulanır."),
        "api_version": SettingSpec(
            "api_version", type_="str", default="v21.0",
            label="Graph API sürümü"),
        "auto_reply": SettingSpec(
            "auto_reply", type_="bool", default=True,
            label="Otomatik cevap",
            help_text="Kapalıysa mesajlar günlüğe düşer, cevap gitmez."),
        "allowed_numbers": SettingSpec(
            "allowed_numbers", type_="list", default=[],
            label="İzinli numaralar",
            help_text="Her satıra bir numara (ülke kodu dahil, "
                      "örn. 905551112233). Boş = herkes yazabilir; "
                      "doluysa listede olmayan numaralara cevap "
                      "gitmez."),
        "rate_limit_per_hour": SettingSpec(
            "rate_limit_per_hour", type_="int", default=30,
            label="Saatlik mesaj sınırı",
            help_text="Numara başına saatte en fazla bu kadar mesaj "
                      "işlenir (flood koruması). 0 = sınırsız."),
    },
}

# paths.model_roots varsayılanı None → uygulama MODEL_ROOTS'u kullanır.


class SettingsStore:
    """settings.json'u okur/yazar; doğrulama SCHEMA'ya göre."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # S39/F10 — bozuk dosya sessizce sıfırlanmasın: karantinaya alınır
        # ve onarılana kadar yazma kapatılır (üstüne yazma veri kaybı).
        self.corrupt = False
        self._data: dict[str, dict[str, Any]] = self._load()

    def _quarantine(self) -> None:
        import shutil
        import time
        self.corrupt = True
        try:
            bdir = self.path.parent / "backups"
            bdir.mkdir(parents=True, exist_ok=True)
            dst = bdir / f"corrupt-settings-{int(time.time())}.json"
            shutil.copy2(self.path, dst)
            (self.path.parent / "settings.corrupt").write_text(
                f"{dst.name}\n", encoding="utf-8")
        except OSError:
            pass

    def _load(self) -> dict[str, dict[str, Any]]:
        data: dict[str, dict[str, Any]] = {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            for grp, vals in raw.items():
                if isinstance(vals, dict):
                    data[grp] = vals
        except json.JSONDecodeError:
            self._quarantine()
        except OSError:
            pass
        return data

    def _save(self) -> None:
        if self.corrupt:
            raise RuntimeError(
                "Ayar dosyası bozuk — karantina kopyasından onarılana kadar "
                "yazma yapılamaz")
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False,
                                  indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def get(self, group: str, key: str, default: Any = None) -> Any:
        spec = SCHEMA.get(group, {}).get(key)
        fallback = spec.default if spec else default
        # Liste/dict ayarlarının çağrı yapan tarafça değiştirilmesi
        # diske veya şemaya yansımasın — her çağrı bağımsız kopya döner.
        return deepcopy(self._data.get(group, {}).get(key, fallback))

    def stored(self, group: str) -> dict[str, Any]:
        """Yalnızca diske açıkça yazılmış değerler (varsayılanlar hariç)."""
        return deepcopy(self._data.get(group, {}))

    def all(self) -> dict[str, dict[str, Any]]:
        """Varsayılanlar + kayıtlı değerler birleşik görünüm."""
        out: dict[str, dict[str, Any]] = {}
        for grp, specs in SCHEMA.items():
            out[grp] = {}
            for key, spec in specs.items():
                val = self._data.get(grp, {}).get(key, spec.default)
                if val is None and spec.default is None:
                    val = spec.default
                out[grp][key] = deepcopy(val)
        return out

    def schema(self) -> dict[str, Any]:
        """UI'nin formu çizmesi için şema (readonly dahil)."""
        out: dict[str, Any] = {}
        for grp, specs in SCHEMA.items():
            out[grp] = [
                {"key": s.key, "type": s.type, "label": s.label,
                 "help": s.help, "default": deepcopy(s.default),
                 "min": s.minimum, "max": s.maximum,
                 "options": deepcopy(s.options), "readonly": s.readonly,
                 "restart": s.restart}
                for s in specs.values() if not s.hidden
            ]
        return out

    def update(self, group: str, values: dict[str, Any]) -> dict[str, Any]:
        """Doğrulanmış kısmi güncelleme; {uygulanan, hatalar} döner."""
        specs = SCHEMA.get(group)
        if specs is None:
            return {"ok": False, "errors": {"_": f"Bilinmeyen grup: {group}"}}
        if self.corrupt:
            return {"ok": False, "errors": {
                "_": "Ayar dosyası bozuk; karantina kopyasından onarılmalı"}}
        errors: dict[str, str] = {}
        applied: dict[str, Any] = {}
        grp_data = self._data.setdefault(group, {})
        for key, raw in values.items():
            spec = specs.get(key)
            if spec is None:
                errors[key] = "Bilinmeyen ayar"
                continue
            if spec.readonly:
                errors[key] = "Bu ayar değiştirilemez"
                continue
            # Gelen nesneleri kopyala: çağrı yapanın referansı store'a
            # sızmasın; dönen "applied" da aynı kopyadan ayrılsın.
            val, err = self._coerce(spec, deepcopy(raw))
            if err:
                errors[key] = err
                continue
            grp_data[key] = val
            applied[key] = deepcopy(val)
        if applied:
            self._save()
        return {"ok": not errors, "applied": applied, "errors": errors}

    @staticmethod
    def _coerce(spec: SettingSpec, raw: Any) -> tuple[Any, str | None]:
        t = spec.type
        try:
            if t == "bool":
                if isinstance(raw, str):
                    raw = raw.strip().lower() in ("1", "true", "evet", "on")
                val = bool(raw)
            elif t == "int":
                val = int(raw)
            elif t == "float":
                val = float(raw)
            elif t == "str":
                val = str(raw)
            elif t == "list":
                if isinstance(raw, str):
                    try:
                        raw = json.loads(raw)
                    except json.JSONDecodeError:
                        return None, "Liste JSON biçiminde olmalı"
                if not isinstance(raw, list):
                    return None, "Liste bekleniyor"
                # skalerleri string'e çevir; dict/liste öğeleri
                # (custom_days, kosullar.rules, ekip.roles) JSON
                # yapılarını korur
                val = [x if isinstance(x, (dict, list)) else str(x)
                       for x in raw]
            else:
                val = raw
        except (TypeError, ValueError):
            return None, f"Geçersiz {t} değeri"
        if spec.minimum is not None and isinstance(val, (int, float)) \
                and val < spec.minimum:
            return None, f"En az {spec.minimum} olmalı"
        if spec.maximum is not None and isinstance(val, (int, float)) \
                and val > spec.maximum:
            return None, f"En çok {spec.maximum} olmalı"
        if spec.options and val not in spec.options:
            return None, f"Seçenekler: {', '.join(str(o) for o in spec.options)}"
        return val, None


def utc_now() -> float:
    return time.time()

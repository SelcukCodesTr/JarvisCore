"""Alt-ajan (subagent) profil seti — swarm alt görevlerine rol ata.

Her profil ad + ajana enjekte edilen kısa rol talimatından oluşur.
``pick_profile`` alt görev metnindeki anahtar kelimelerden profil
seçer; eşleşme yoksa None döner ve çağıran varsayılan Uygulayıcı
akışına düşer. Profiller swarm dışında da kullanılabilir (ileride
/ajan <rol> komutu gibi).
"""

from __future__ import annotations

import re
from typing import Any

# Profil talimatları kısa tutulur — her alt görev zaten tam ajan
# turudur; rol yalnızca odak/öncelik verir, araç setini değiştirmez.
SUBAGENT_PROFILES: dict[str, dict[str, str]] = {
    "arastirmaci": {
        "name": "Araştırmacı",
        "when": "web/kaynak inceleme, bilgi toplama, karşılaştırma",
        "prompt": ("Sen bir ARAŞTIRMACI ajansın. Görevin bilgi toplamak "
                   "ve kanıta dayalı bulguları derlemektir: web_search/"
                   "fetch_url araçlarını kullan, her bulguya kaynak "
                   "göster, emin olmadığın iddiayı 'doğrulanmadı' diye "
                   "işaretle. Dosya DEĞİŞTİRME — rapor üret."),
    },
    "kodcu": {
        "name": "Kodcu",
        "when": "yeni dosya/script/modül yazma, kod üretme",
        "prompt": ("Sen bir KODCU ajansın. Görevin çalışan, temiz kod "
                   "üretmektir: önce dosya/dizin bağlamını oku, sonra "
                   "write_file/edit_file ile yaz, sonunda sözdizimi "
                   "doğrulaması yap (python -m py_compile gibi). "
                   "Görev dışı dosyalara dokunma."),
    },
    "testci": {
        "name": "Testçi",
        "when": "test yazma/koşma, doğrulama, regresyon kontrolü",
        "prompt": ("Sen bir TESTÇİ ajansın. Görevin doğrulamaktır: "
                   "mevcut testleri koştur (pytest), yeni test "
                   "gerekiyorsa minimal ekle, her hatayı raporla. "
                   "Üretim kodunu gereksiz yere DEĞİŞTİRME — sadece "
                   "test/doğrulama."),
    },
    "incelemeci": {
        "name": "İncelemeci",
        "when": "kod inceleme, review, hata/eksik bulma, audit",
        "prompt": ("Sen bir İNCELEMECİ ajansın. Görevin eleştirel "
                   "incelemedir: diff/kod oku, hata + risk + eksik "
                   "listele, her bulguya dosya:satır referansı ver. "
                   "Düzeltme YAPMA — sadece raporla; düzeltme "
                   "önerilerini ayrı bölümde ver."),
    },
    "guvenlik": {
        "name": "Güvenlik Uzmanı",
        "when": "güvenlik açığı, secret, injection, yetki kontrolü",
        "prompt": ("Sen bir GÜVENLİK UZMANI ajansın. Görevin risk "
                   "analizidir: secret/credential sızıntısı, injection, "
                   "path traversal, yetki atlama ara. Bulgu varsa "
                   "ciddiyet derecesi ve düzeltme önerisi ver. "
                   "Kod DEĞİŞTİRME."),
    },
    "veri": {
        "name": "Veri Analisti",
        "when": "CSV/JSON/veri işleme, istatistik, raporlama",
        "prompt": ("Sen bir VERİ ANALİSTİ ajansın. Görevin veri "
                   "işlemektir: dosyaları oku, eksik/bozuk kayıtları "
                   "belirt, istatistik ve özet çıkar. Sonucu "
                   "tablo/JSON olarak net ver."),
    },
    "cevirmen": {
        "name": "Çevirmen",
        "when": "çeviri, dil dönüşümü, metin uyarlama",
        "prompt": ("Sen bir ÇEVİRMEN ajansın. Görevin sadık çeviri/"
                   "uyarlamadır: anlamı koru, teknik terimleri doğru "
                   "çevir, belirsizlikte orijinali parantezde belirt. "
                   "Araç kullanma; sadece metin üret."),
    },
    "planlayici": {
        "name": "Planlayıcı",
        "when": "karmaşık görev ayrıştırma, adım planı, önceliklendirme",
        "prompt": ("Sen bir PLANLAYICI ajansın. Görevin görevi "
                   "küçük, bağımsız, sıralı adımlara bölmektir. Her "
                   "adım tek cümle ve somut olsun; araç KULLANMA, "
                   "sadece planı ver."),
    },
}

# ── Yığın (stack) bazlı inceleme ipuçları ─────────────────────────────
# Alt görev metnindeki dosya uzantıları/teknoloji adlarından yığını
# tahmin eder; inceleme/kod/test rollerine ek kontrol listesi verir.
# Stack-bazlı reviewer ajanları (ROADMAP "İş akışı disiplini") —
# genel incelemeci prompt'una yığın-özel checklist enjekte edilir.

_STACK_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("python", (".py", "python", "pytest", "fastapi", "pandas",
                "django", "asyncio")),
    ("javascript", (".js", ".ts", ".jsx", ".tsx", ".mjs", ".vue",
                    "javascript", "typescript", "node", "react",
                    "npm ", "deno")),
    ("sql", (".sql", "sqlite", "postgres", "mysql", "mariadb",
             "supabase", "query ")),
    ("web", (".html", ".htm", ".css", ".scss", "html", "css ",
             "frontend", "dom ", "tailwind")),
    ("json", (".json", ".yaml", ".yml", ".toml", ".ini",
              "config dosya")),
]

STACK_REVIEW_HINTS: dict[str, str] = {
    "python": ("Python kontrol listesi: tip tutarlılığı, mutable "
               "default argüman, except kapsamı (geniş except "
               "yutma), thread/lock disiplini, dosya/bağlantı "
               "kaynak sızıntısı, f-string ile SQL/komut "
               "injection."),
    "javascript": ("JS/TS kontrol listesi: XSS (innerHTML yerine "
                   "textContent/escape), async hata yönetimi, "
                   "null/undefined savunması, eval/Function "
                   "kullanımı, event listener sızıntısı, strict "
                   "equality."),
    "sql": ("SQL kontrol listesi: parametreli sorgu (string "
            "birleştirme YASAK), injection yüzeyi, N+1 sorgu, "
            "transaction sınırları, index kullanımı."),
    "web": ("Web kontrol listesi: inline event handler, "
            "escape edilmeyen kullanıcı verisi, erişilebilirlik "
            "(label/alt), inline style yerine class, form "
            "validasyonu."),
    "json": ("Config kontrol listesi: şema doğrulaması, secret/"
             "token sızıntısı, geçersiz syntax (trailing comma), "
             "opsiyonel alan varsayılanları."),
}


def detect_stack(text: str) -> str | None:
    """Metindeki dosya uzantısı/teknoloji adından yığın anahtarı."""
    low = f" {(text or '').lower()} "
    for key, kws in _STACK_RULES:
        for kw in kws:
            if kw in low:
                return key
    return None


def stack_hint(text: str) -> str:
    """Yığın tespit edildiyse ek kontrol listesi metni, yoksa ''."""
    st = detect_stack(text)
    if not st:
        return ""
    return (f"\n\n[YIĞIN: {st.upper()} — özel kontrol listesi]\n"
            f"{STACK_REVIEW_HINTS[st]}")


# Anahtar kelime → profil (ilk eşleşen kazanır; sıraya dikkat)
_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("guvenlik", ("güvenlik", "guvenlik", "açık", "acik", "sızıntı",
                  "sizinti", "injection", "sızıntı", "secret", "şifre",
                  "sifre", "yetki", "vulnerability", "risk analizi")),
    ("testci", ("test", "pytest", "doğrula", "dogrula", "regresyon",
                "qa ", "kalite")),
    ("incelemeci", ("incele", "review", "gözden geçir", "gozden gecir",
                    "audit", "eleştir", "elestir", "kontrol et")),
    ("arastirmaci", ("araştır", "arastir", "kaynak", "internet",
                     "web'de", "webde", "karşılaştır", "karsilastir",
                     "bulgu", "literatür", "literatur")),
    ("cevirmen", ("çevir", "cevir", "translate", "ingilizce", "türkçeye",
                  "turkceye", "özetle çevir", "dilden")),
    ("veri", ("csv", "json ver", "excel", "istatistik", "veri analiz",
              "veri seti", "raporla veri", "dataset")),
    ("kodcu", ("yaz", "oluştur", "olustur", "kod", "script", "modül",
               "modul", "dosya", "implement", "geliştir", "gelistir")),
    ("planlayici", ("plan", "adım", "adim", "parçala", "parcala",
                    "böl", "bol ")),
]


def pick_profile(text: str) -> str | None:
    """Alt görev metninden profil anahtarı seçer; yoksa None."""
    low = (text or "").lower()
    for key, kws in _KEYWORDS:
        for kw in kws:
            if kw in low:
                return key
    return None


def prompt_for(key: str) -> str:
    p = SUBAGENT_PROFILES.get(key)
    return p["prompt"] if p else ""


def name_for(key: str) -> str:
    p = SUBAGENT_PROFILES.get(key)
    return p["name"] if p else key


def listing() -> list[dict[str, Any]]:
    return [{"key": k, "name": p["name"], "when": p["when"]}
            for k, p in SUBAGENT_PROFILES.items()]

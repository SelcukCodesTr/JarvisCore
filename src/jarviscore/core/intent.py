"""Niyet algılaması: doğal dil mesajından aksiyon niyeti.

Deterministik + kurallı + kırıklıközellikli Turkish corrector ile
fuzzy matching. Context threading: son konuşma konusu bozulmuş devam
değerlerin şartlarını verir.
"""
from __future__ import annotations

import re
from typing import Any

# ---------------------------------------------------------------- constants
PLAN = "plan"           # her teknik iş -> plan/çözüm taslımı
DEBUG = "debug"         # hata izleme/analizi
FIX_TEST = "fix_test"   # test/hata düzeltme
SEARCH = "search"       # genel bilgi arama (chat üzerinden)
WEBSEARCH = "websearch" # internet araştırması
WRITE_CODE = "write_code"  # kod yazma/çevirme
SUMMARIZE = "summarize" # özetleme/kısaca özetleme
EXPLAIN = "explain"     # açıklama
CLEAR_MEMORY = "clear_memory"
SHOW_STATS = "show_stats"
SHOW_SETTINGS = "show_settings"
BACKFILL_PENDING = "backfill_pending"
APPROVAL = "approval"
MULTILINE = "multiline"
QUESTION = "question"   # soru / şikayet — eylem niyeti değil (I2)
COMPLAINT = "complaint"  # "çalışmadı / gelmedi" bildirimi (I2)
PLOTLINE = "plotline"  # grafik / ekran çizim / spesifik
CONTINUE = "continue"   # son konuşmadan devam et
FALLBACK = "fallback"

# ---------------------------------------------------------------- helpers
def _norm(s: str) -> str:
    for k, v in {
        "Ç": "c", "ç": "c", "Ğ": "g", "ğ": "g", "I": "i", "ı": "i",
        "İ": "i", "i": "i", "Ş": "s", "ş": "s", "Ü": "u", "ü": "u",
    }.items():
        s = s.replace(k, v)
    s = re.sub(r"[^a-z0-9\s]", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def _has(n: str, *ws: str) -> bool:
    n = _norm(n)
    return any(w in n for w in ws)


CONT_WORDS = ("devam", "devamina", "tamamini", "sonrası", "sonrasinin",
              "geri", "tekrar", "dakka", "dakika", "bitirelim", "unutma",
              "yapmaya devam", "baymaya devam", "yapmaya", "ilerletelim",
              "problemli", "bittikten sonra", "son konu")

CODING_WORDS = ("kod", "kodlay", "program", "yapım", "implement", "yazim",
                "duzenle", "fix", "değistir", "degistir", "düzelt",
                "merge", "deploy", "deployment", "refacto")
DEBUG_WORDS = ("hata", "bug", "çalışmıyor", "calismiyor", " 1070",
               "traceback", "error", "exception", "istisna",
               "debug", "çalıştır", "run", "pytest", "test", "çalıştır")
TEST_WORDS = ("test", "testin", "deneme", "durumu", "surekli",
              "surekilir", "fotno")
DEBUG_OR_TEST = ("hata", "bug", "test", "durumu", "çalışmıyor",
                 "calismiyor", "run", "çalıştır", "çalıştır",
                 "istisna", "exception", "traceback", "error")
WEBSEARCH_WORDS = ("arama", "arayalim", "araştır", "research",
                   "internette", "web", "google", "wikipedia",
                   "haber", "güncel", "guncel", "bilgi ver",
                   "cokelu", "cokegi", "bilgi topla", "haber al")
SUMMARIZE_WORDS = ("özet", "ozet", "özetle", "ozetle", "kısaca",
                   "kisaca", "özeti ver", "ozeti ver", "kısa ol")
EXPLAIN_WORDS = ("açıkla", "acikla", "neden", "why", "nedir", "neden")
EXPLAIN_START = ("açıkla", "acikla", "neden", "nedir", "sen nedir",
                 "sistem nedir", "nasil çalışır", "nasil calisir",
                 "açıkla", "nasıl", "nasil", "iced", "işleme", "takdir",
                 "açıklama yap", "beni bilgilendir", "oynadığımı bildir",
                 "oynadim bildir", "dogadim", "dogarim", "dogalim")
CLEAR_WORDS = ("unut", "sil", "düzelt", "degistir", "temizle",
               "sıfırla", "sifirla")
APPROVAL_WORDS = ("onay", "approved", "hayir", "hayir", "reddet",
                  "reddedil", "evvet", "olumlu", "olumsiz", "olumsuz")
PRIVACY_WORDS = ("test_space", "sandbox", "storage", "tso")


def classify(user_text: str) -> str:
    """Basil intended (kod veya konuşma). main_agent_turn, plan_mode..."""
    n = _norm(user_text)
    if not n:
        return FALLBACK

    # ---- PRODUCT COMMANDS + FEATURE HINTS ---------------------------
    if _has(n, "hata"):
        return DEBUG
    if _has(n, "unut", "sil", "temizle"):
        return CLEAR_MEMORY

    # I2 — şikayet/soru cümleleri otomasyon kurma emri DEĞİLDİR.
    # "hatırlatıcı çalışmadı", "gelmedi", "neden 1 gün sonraya yapıldı?"
    # gibi mesajlar_schedule_reminder'a dönüşmemeli; kullanıcı sorun
    # bildiriyor ya da açıklama istiyor.
    if _has(n, "hatirlat", "hatirlatici", "bildirim", "bildir",
            "otomat", "reminder", "brifing", "ozet") and _has(
            n, "calismadi", "calismiyor", "gelmedi", "olmadi",
            "yapilmadi", "gonderilmedi", "gormedim", "gecikti",
            "yanlis", "bozuk"):
        return COMPLAINT
    if _has(n, "hatirlat", "hatirlatici", "bildirim", "otomat",
            "reminder") and _has(n, "niye", "neden", "nasil", "nerede"):
        return QUESTION

    # Dormant niyetleri erişilebilir kıl (Faz I):
    if _has(n, "ayarlar", "settings", "tercihler") and _has(
            n, "goster", "gore", "gor", "nedir", "listele", "ac", "bak"):
        return SHOW_SETTINGS
    if _has(n, "cok satirli", "multiline", "her satira", "satir satir",
            "yeni satir", "satirlari"):
        return MULTILINE
    if _has(n, "onay bekleyenler", "onaykuyrug", "onay kuyrug",
            "bekleyen onay", "onaylari goster", "onay listesi",
            "onay bekliyor", "onay durum", "/onay"):
        return APPROVAL
    if _has(n, "backfill", "gecmisi doldur", "eksik gecmis", "gecmis "
            "verileri yukle", "gecmisi tamamla", "eski kayitlari getir"):
        return BACKFILL_PENDING
    if _has(n, "baslat", "istersin", "duzelt", "ayir",
             "yapmaya devam", "baslam", "baslamiyor", "baslanamadi",
             "genel durum", "durum raporu", "sistem durumu", "log",
             "monitor", "mesleki", "genel prod"):
        if any(w in n for w in ("hata", "baslanamad", "baslanamiyor")):
            return DEBUG
        return PLAN
    if _has(n, "otur", "oynat", "oyun", "video", "goster", "oyn"):
        return SEARCH

    # ---- CONTEXT ----------------------------------------------------
    if _has(n, *CONT_WORDS):
        return CONTINUE

    # ---- WRITING ----------------------------------------------------
    if _has(n, "yaz", "duzenle", "degistir", "refacto", "refactor",
             "uret", "uretken", "olustur", "oluştur", "yazilim",
             "kodlar", "yazmaya basla", "baslamis", "yapmaya basla"):
        if _has(n, "test"):
            return FIX_TEST
        if _has(n, "duzenle", "düzelt", "degistir", "refacto", "refactor"):
            return PLAN
        return WRITE_CODE

    # ---- BUG/TEST/DEBUG --------------------------------------------
    if _has(n, *DEBUG_OR_TEST):
        return DEBUG
    if _has(n, "pytest", "mocha", "jest", "npm test", "test bekliyor",
             "surekli test", "test olmus", "test yapiyor"):
        return FIX_TEST

    # ---- WEBSEARCH --------------------------------------------------
    if _has(n, "internette", "arama", "arşır", "arastir", "research",
             "google", "web search", "websearch", "aribilgi",
             "haber", "haberler", "en güncel", "en guncel", "bilgi ver",
             "topla", "konuş", "konus"):
        return WEBSEARCH

    # ---- EXPLAIN ----------------------------------------------------
    if _has(n, *EXPLAIN_START) or _has(n, "cad", "cadesinde", "poisti",
             "devtr", "devtra"):
        if _has(n, "kod") or _has(n, "mantik"):
            return EXPLAIN
    if _has(n, "duyur", "duyuru"):
        return EXPLAIN

    # ---- SUMMARY ----------------------------------------------------
    if _has(n, *SUMMARIZE_WORDS):
        return SUMMARIZE

    # ---- STATS ------------------------------------------------------
    if _has(n, "goruncem", "gongecm", " STATS", "son istatistik"):
        return SHOW_STATS

    return FALLBACK


def resolve_intent(user_text: str, last_intent: str | None = None,
                   last_topic: str | None = None) -> str:
    """Niyet hevesine kutu ve context resulution."""
    intent = classify(user_text)
    n = _norm(user_text)
    # CONTINUE hissedim: kısa mesajlar niyeti devamı cinsinden olsun
    if intent in (FALLBACK, CONTINUE):
        short = len(n) <= 3 or n in ("devam", "devamini", "tamam", "sok")
        if short and last_intent in (PLAN, WRITE_CODE, DEBUG, FIX_TEST,
                                     SEARCH, WEBSEARCH, EXPLAIN, SUMMARIZE,
                                     CONTINUE, PLOTLINE):
            return CONTINUE
    if intent == CONTINUE:
        # context yok: "devam" tek başına bir niyet değil
        if last_intent is None:
            return FALLBACK
        return CONTINUE
    # son konu bağlamı: "son konuşmadan devam" yazıp hataya dön
    if intent == FALLBACK and _has(n, "son konu"):
        return CONTINUE
    return intent


def classify_with_context(user_text: str,
                          conv_history: list[dict[str, Any]] | None = None,
                          ) -> str:
    """ConversationStore mesajlarıyla context threading."""
    n = _norm(user_text)
    base = classify(user_text)
    last_user = None
    for m in reversed(conv_history or []):
        if m.get("role") == "user":
            last_user = m.get("content", "")
            break
    last_intent = None
    for m in reversed(conv_history or []):
        if (m.get("role") == "assistant"
                and m.get("meta", {}).get("intent")):
            last_intent = m["meta"]["intent"]
            break
    return resolve_intent(user_text, last_intent, last_user)


# ---------------------------------------------------------------- summary
def intent_summary(user_text: str, intent: str) -> dict[str, Any]:
    n = _norm(user_text)
    return {
        "intent": intent,
        "text": user_text,
        "norm": n,
        "detected_at": __import__("time").time(),
    }

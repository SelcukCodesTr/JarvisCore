"""Yetenek-keşif — kullanıcı mesajı × araç envanteri eşleştirmesi.

Faz 3: model "yapamıyorum" demeden önce elimizdeki yetenekleri
mesajla eşleştirir; en yüksek skorlu araç runtime_ctx'e "aday"
olarak önerilir. Tamamen deterministik — token/anahtar-kelime
örtüşmesi, embedding maliyeti yok.

Envanter: ``toolschemas.NATIVE_TOOLS`` (ad + TR açıklama) +
SÖZLEŞME'de olup şemada olmayan pseudo-araçlar (social_post,
content_post, image, video, spellcheck) + isteğe bağlı custom
araçlar. Türkçe ekler için prefix-eşleşme ("gönder" ~ "gönderme").
"""

from __future__ import annotations

import re

from .toolschemas import NATIVE_TOOLS

_TOKEN_RE = re.compile(r"[a-zçğıöşüâîû0-9]+")
_FOLD = str.maketrans({
    "ç": "c", "ğ": "g", "ı": "i", "ö": "o", "ş": "s", "ü": "u",
    "â": "a", "î": "i", "û": "u",
})

# Sık kelimeler — skor şişirmesin
_STOP = {
    "bir", "ve", "ile", "icin", "için", "gibi", "kadar", "daha",
    "cok", "çok", "ben", "sen", "biz", "siz", "onu", "bunu", "su",
    "şu", "ama", "veya", "ya", "da", "de", "mi", "mı", "mu", "mü",
    "ne", "en", "her", "bu", "o", "şey", "sey", "var", "yok",
    "olan", "olarak", "gore", "göre", "karsi", "karşı", "uzer",
    "lütfen", "lutfen", "rica", "ederim", "simdi", "şimdi", "sonra",
    "once", "önce", "hemen", "lutfen", "tekrar", "yeniden",
    "lazim", "lazım", "istiyorum", "istiyoruz", "misin", "misiniz",
    "musun", "musunuz", "yapabilir", "olabilir", "edebilir",
    "yeter", "tamam", "oldu", "olur", "olsun", "gelsin",
}

# Türkçe niyet → araç anahtar kelimeleri. NATIVE_TOOLS açıklamalarından
# türeyenler + elle küratörlük ekler (kısa sorgularda açıklama
# token'ı yetmez — "siteye gir" fetch_url'yi yakalamalı).
_ALIASES: dict[str, list[str]] = {
    "gmail": ["mail", "eposta", "e-posta", "gmail", "inbox", "kutu",
              "okunmamis", "okunmamış", "mailler"],
    "web_search": ["ara", "arastir", "araştır", "web", "google",
                    "internette", "sonuc", "sonuç", "bul"],
    "fetch_url": ["site", "sayfa", "link", "url", "adres", "ac",
                  "aç", "gir", "oku", "icerik", "içerik", "metin"],
    "browser_observe": ["site", "sayfa", "link", "url", "render",
                        "javascript", "js", "goruntu", "görüntü",
                        "ne yaziyor", "içerik"],
    "browser_act": ["tikla", "tıkla", "tiklam", "tıklam", "buton",
                    "form", "doldur", "giris yap", "giriş yap",
                    "login", "kaydir", "kaydır", "asagi", "aşağı",
                    "yukari", "yukarı", "submit", "tikla buton"],
    "read_file": ["oku", "dosya", "icerik", "içerik", "metin", "icerigi",
                  "içeriği"],
    "write_file": ["dosya", "yaz", "olustur", "oluştur", "kaydet",
                   "icerik", "içerik", "belge", "yeni"],
    "edit_file": ["dosya", "duzelt", "düzelt", "degistir", "değiştir",
                  "guncelle", "güncelle", "duzenle", "düzenle",
                  "kodu", "hatayi", "hatayı", "bug"],
    "multi_edit": ["dosya", "duzelt", "düzelt", "coklu", "çoklu",
                   "toplu", "degisiklik", "değişiklik"],
    "apply_patch": ["patch", "diff", "yama", "coklu", "çoklu"],
    "list_dir": ["listele", "klasor", "klasör", "icerik", "içerik",
                 "dizin", "ne var"],
    "search_files": ["bul", "ara", "dosya", "isim", "ad", "pattern"],
    "grep_code": ["kod", "icerik", "içerik", "regex", "metin", "ara"],
    "run_command": ["komut", "calistir", "çalıştır", "terminal",
                    "script", "betik", "shell", "cmd", "powershell",
                    "komutlari", "komutları"],
    "python_exec": ["python", "py", "kod", "kodu", "script", "calistir",
                    "çalıştır", "hesapla", "snippet", "test", "deneme"],
    "create_dir": ["klasor", "klasör", "dizin", "olustur", "oluştur",
                   "mkdir"],
    "delete_path": ["sil", "dosya", "klasor", "klasör", "kaldir",
                    "kaldır", "delete"],
    "git": ["git", "repo", "commit", "branch", "diff", "durum",
            "versiyon"],
    "job_status": ["is", "iş", "arka plan", "job", "durum", "bitti",
                   "indirme", "kurulum"],
    "memory_search": ["hatirla", "hatırla", "daha once", "daha önce",
                      "gecen", "geçen", "hafiza", "hafıza", "anima",
                      "anıma", "sohbet", "konusma", "konuşma"],
    "forget_memory": ["unut", "unutma", "kaldir", "kaldır", "sil",
                      "hafizadan", "hafızadan", "bilgiyi"],
    "knowledge_ingest": ["kaydet", "belge", "dokuman", "doküman",
                         "pdf", "not al", "bilgi bankasi",
                         "bilgi bankası", "arsivle", "arşivle"],
    "knowledge_search": ["belge", "dokuman", "doküman", "kayitli",
                         "kayıtlı", "bilgi bankasi", "bilgi bankası",
                         "arsiv", "arşiv"],
    "quarantine_file": ["guvenli", "güvenli", "supheli", "şüpheli",
                        "virus", "zararli", "zararlı", "taram"],
    "forge_tool": ["arac yap", "araç yap", "otomatiklestir",
                   "otomatikleştir", "kalici arac", "kalıcı araç"],
    "ask_user": ["belirsiz", "emin degilim", "emin değilim",
                 "hangisi", "secenek", "seçenek"],
    "schedule_reminder": ["hatirlat", "hatırlat", "reminder",
                          "zamanla", "her gun", "her gün",
                          "her hafta", "alarm", "bildir", "otomat"],
    "datetime_info": ["saat", "tarih", "zaman", "bugun", "bugün",
                      "simdi saat", "gunun", "günün"],
    "system_status": ["sistem", "durum", "gpu", "ram", "donanim",
                      "donanım", "kaynak", "performans"],
    "jobs_status": ["isler", "işler", "arka plan", "gorevler",
                    "görevler", "kuyruk", "calisan", "çalışan"],
    "project_status": ["proje", "gorev", "görev", "durum", "ilerleme",
                       "ozet", "özet"],
    "create_project": ["proje", "olustur", "oluştur", "yeni proje",
                       "baslat", "başlat"],
    "add_task": ["gorev", "görev", "ekle", "task", "is ekle",
                 "iş ekle", "yapilacak", "yapılacak"],
    # Pseudo-araçlar (TOOL_CONTRACT'ta var, NATIVE_TOOLS'ta yok)
    "social_post": ["instagram", "insta", "tiktok", "youtube", "yt",
                    "paylas", "paylaş", "post at", "hikaye", "story",
                    "reel", "short"],
    "content_post": ["icerik", "içerik", "konu", "paylas", "paylaş",
                     "hazirla", "hazırla", "icerik uret", "içerik üret",
                     "icerik paylas", "içerik paylaş"],
    "image": ["resim", "gorsel", "görsel", "foto", "ciz", "çiz",
              "illustra", "illüstra", "uret gorsel", "görsel üret",
              "ai resim", "ai görsel"],
    "video": ["video", "klip", "film", "kisa film", "kısa film",
              "video uret", "video üret", "wan"],
    "spellcheck": ["yazim", "yazım", "imla", "spell", "denetle",
                   "duzelt yazim", "düzelt yazım"],
}

# Pseudo-araçlar için kısa kullanım ipucu (runtime_ctx'e basılır)
_HINTS: dict[str, str] = {
    "social_post": '{"tool":"social_post","platform":"instagram|'
                   'tiktok|youtube","text":"...","media_paths":[...]}',
    "content_post": '{"tool":"content_post","topic":"...",'
                    '"platforms":[...]}',
    "image": '{"tool":"image","prompt":"..."}',
    "video": '{"tool":"video","prompt":"..."}',
    "spellcheck": '{"tool":"spellcheck","text":"..."}',
}


def _fold(s: str) -> str:
    return s.lower().translate(_FOLD)


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(_fold(text or ""))
            if len(t) >= 3 and t not in _STOP]


def _tool_keywords(name: str, desc: str) -> set[str]:
    """Araç için anahtar-kelime kümesi: ad parçaları + açıklama
    token'ları + elle alias'lar."""
    kws: set[str] = set()
    # MCP adları "mcp:sunucu:araç" biçiminde — : de ayraç sayılır
    for part in re.split(r"[_\s:.\-]+", name.lower()):
        if len(part) >= 3:
            kws.add(part)
    kws.update(_tokens(desc or ""))
    # alias'lar fold'lu token'larla karşılaşır — ham Türkçe
    # karakterleri de normalize et ("düzelt"→"duzelt")
    kws.update(_fold(a) for a in _ALIASES.get(name, []))
    return {k for k in kws if len(k) >= 3}


def _kw_match(qtok: str, kw: str) -> bool:
    """Token eşleşmesi: birebir veya ≥4 karakterde önek
    ('gönder'~'gönderme', 'siteye'~'site', 'dosya'~'dosyadaki').
    3 karakter ve altı önekler ('ara'~'aralık') yanlış pozitif
    üretir — kapalı."""
    if qtok == kw:
        return True
    if min(len(qtok), len(kw)) >= 4:
        return qtok.startswith(kw) or kw.startswith(qtok)
    return False


_INDEX: list[dict] | None = None


def _index() -> list[dict]:
    """(name, keywords, desc) listesi — süreç boyu cache."""
    global _INDEX
    if _INDEX is not None:
        return _INDEX
    out = []
    seen = set()
    for t in NATIVE_TOOLS:
        fn = t.get("function") or {}
        name = str(fn.get("name") or "")
        if not name or name in seen:
            continue
        seen.add(name)
        out.append({
            "name": name,
            "desc": str(fn.get("description") or "")[:120],
            "kw": _tool_keywords(name, str(fn.get("description") or "")),
        })
    # Pseudo-araçlar — NATIVE_TOOLS'ta yok
    for name in ("social_post", "content_post", "image", "video",
                 "spellcheck"):
        if name in seen:
            continue
        seen.add(name)
        kws = {part for part in re.split(r"[_\s]+", name)
               if len(part) >= 3}
        kws.update(_fold(a) for a in _ALIASES.get(name, ()))
        out.append({"name": name, "desc": _HINTS.get(name, name),
                    "kw": kws})
    _INDEX = out
    return out


def suggest(message: str, *, extra_tools: list[dict] | None = None,
            limit: int = 2, min_score: float = 2.0
            ) -> list[dict]:
    """Mesaj → [(name, score, desc/hint)], skor DESC.

    Skor: ad-parçası eşleşmesi ×3, açıklama/alias ×1; normalize
    edilmez — eşik mutlak. ``min_score`` altı elenir.
    """
    qtoks = _tokens(message or "")
    if not qtoks:
        return []
    cands = list(_index())
    for et in extra_tools or []:
        nm = str(et.get("name") or "")
        if nm:
            cands.append({
                "name": nm,
                "desc": str(et.get("description") or "")[:120],
                "kw": _tool_keywords(
                    nm, str(et.get("description") or "")),
                "custom": True})
    qset = set(qtoks)
    scored = []
    for c in cands:
        if not c["kw"]:
            continue
        s = 0.0
        matched_qtoks = 0
        name_parts = set(
            re.split(r"[_\s:.\-]+", c["name"].lower()))
        cname = c["name"].lower()
        for qt in qset:
            # token araç adına gömülüyse güçlü sinyal ("mail"⊂"gmail")
            if len(qt) >= 4 and qt in cname:
                s += 2.0
                matched_qtoks += 1
                continue
            # ad parçası eşleşmesi (+3) diğer kw'lerden önce kontrol
            # edilir — set iterasyonu sırasız, "listele" hem "list"
            # hem "listele" ile eşleşebilir; en değerli kazanmalı.
            hit = 0.0
            for kw in c["kw"]:
                if _kw_match(qt, kw):
                    hit = max(hit, 3.0 if kw in name_parts else 1.0)
            if hit:
                matched_qtoks += 1
            s += hit
        # Kapsam bonusu — birden çok sorgu terimini karşılayan araç
        # daha alakalıdır ("okunmamış maillerimi listele" → gmail
        # 2 terim, list_dir yalnız "listele"yi kaplar).
        if matched_qtoks >= 2:
            s += 2.0 * (matched_qtoks - 1)
        if s >= min_score:
            scored.append({"name": c["name"], "score": round(s, 1),
                           "hint": c["desc"]})
    scored.sort(key=lambda x: -x["score"])
    return scored[:limit]

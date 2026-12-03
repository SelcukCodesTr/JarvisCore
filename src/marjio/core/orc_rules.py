"""Kural niyet eşleştirici — orchestrator.py'den ayrıldı (Faz C4).

`rule_intent` doğal dil mesajını deterministik araç çağrısına çevirir;
model çağrısı gerekmez. ~40 sıralı regex kuralı vardır — ÖNCELİK
SIRASI ANLAMLIDIR: bir kuralın erken/sonra gelmesi başka niyetleri
gasp edebilir; yeni kural eklerken mevcut yorumları oku.

orchestrator.py bu modülü facade olarak yeniden dışa aktarır.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import intentmatch as _im
from .orc_claims import _fold

from .orc_rules_path import (  # noqa: F401
    _DIR_STOP, _FILE_EXT_RE, _PATH_RE, _dir_chain, _dir_names,
    _dir_targets, _find_path, normalize_path)
from .orc_rules_reminder import (  # noqa: F401
    _AGENT_MARK_RE, _REM_WEEKDAYS, _SCHED_TIME_RE, _TASK_VERB_RE,
    _reminder_rule, _reminder_text)
from .orc_rules_install import (  # noqa: F401
    _MODELISH_TOKENS, _SYS_INSTALL_ALIASES, _SYS_INSTALL_ALIAS_RE,
    _model_name_ok, _switch_cand_ok, _system_install_rule)


def _verb_hit(low: str, verb: str, lemmas: set | None = None,
              ctx_re: str | None = None) -> bool:
    """Fiil eşleşmesi — önce morfolojik (zeyrek lemma + bağlam
    regex'i), yoksa sol-sınır korumalı regex. Düz ``in`` kontrolü
    "köKÜNde"/"dokun" içindeki "oku" gibi kelime-içi substring'leri
    de yakalıyordu (saha: 'proje kökünde X.txt oluştur' → read_file
    niyeti → 'Dosya değil veya yok'). Lemmatizer "okuyorum/okur"
    çekimlerini köke indirir, "okul" isim-fiil çakışmasını yapısal
    olarak eler; ``ctx_re`` çok-kelimeli fiillerde bağlamı korur
    ("klasoru goster" yalnız klasör bağlamında)."""
    if lemmas:
        hit = _im.verb_in(low, lemmas)
        if hit is not None:
            if hit and ctx_re and not re.search(ctx_re, low):
                return False
            return hit
    # fallback — lemmatizer yoksa eski regex davranışı
    if verb.endswith(" "):
        return re.search(r"(?<!\w)" + re.escape(verb), low) is not None
    if verb == "oku":
        return re.search(r"(?<!\w)oku(?!l)", low) is not None
    return re.search(r"(?<!\w)" + re.escape(verb) + r"\w*",
                     low) is not None


# (fiil metni, lemma kümesi, bağlam regex'i) — listeleme fiilleri
_KLASOR_CTX = (r"(?<!\w)(?:klasor|klasör|klasorun|klasörün|dizin|"
               r"folder|dir)\w*")
_DOSYA_CTX = (r"(?<!\w)(?:dosya|file|not|icerik|içerik|sayfa)\w*")
_ICERIK_CTX = r"(?<!\w)icerik\w*"

# "listele" nesnesi dosya olmayan veri varlıkları — CWD listeleme
# varsayılanını engeller (eval'de "PostgreSQL vs SQLite karşılaştır"
# / "müşterileri listele" vakaları C:\JarvisCore döküyordu).
# Dosya-sözcüğü (dosya/klasör/içerik) taşıyan istekler etkilenmez.
_LIST_OBJ_STOP_RE = re.compile(
    r"(?<!\w)(?:tablo\w*|table\w*|isim\w*|musteri\w*|siparis\w*|urun\w*|"
    r"yazi\w*|fiyat\w*|stok\w*|kayit\w*|kisi\w*|secenek\w*|madde\w*|"
    r"sonuc\w*|"
    r"ozellik\w*|marka\w*|model\w*|site\w*|uygulama\w*)(?!\w)",
    re.IGNORECASE)

_LIST_VERB_RULES = [
    ("listele", {"listele"}, None),
    ("icerigini listele", {"listele"}, _ICERIK_CTX),
    ("klasoru goster", {"goster"}, _KLASOR_CTX),
    ("dizini goster", {"goster"}, _KLASOR_CTX),
    ("klasorun icerigini", {"goster", "listele"}, _KLASOR_CTX),
]
_READ_VERB_RULES = [
    ("oku", {"oku"}, None),
    ("ac ", {"ac"}, None),
    ("goster", {"goster"}, _DOSYA_CTX),
    ("icerigini goster", {"goster"}, _ICERIK_CTX),
    ("icerigini getir", {"getir"}, _ICERIK_CTX),
    ("dosyasini ac", {"ac"}, r"(?<!\w)dosya\w*"),
]

_BARE_TARGET_RE = re.compile(
    r"([\wçğıöşüÇĞİÖŞÜ]{2,})\s+"
    r"(?:klas[öo]r\w*|dizin\w*|dosya\w*|folder\w*)")
_BARE_TARGET_STOP = {
    "proje", "uygulama", "oyun", "site", "bot", "program", "script",
    "yeni", "bir", "bu", "su", "o", "benim", "senin", "bizim",
    "klasor", "dizin", "dosya", "icerik", "icindekiler", "hepsi",
    "tum", "butun", "eski", "son", "ilk", "secili", "aktif",
}

# Yalnız selam + opsiyonel asistan hitabı — "merhaba, dosyayı sil"
# gibi ek içerikli mesajlar eşleşmez, modele kalır. Journal'da
# "merhaba" tek başına en sık ikinci istekti (64+ kayıt); her biri
# tam model turu yakıyordu.
_GREET_RE = re.compile(
    r"^(?:merhaba\w*|selam\w*|selamun\w*|slm+|mrb+|mrhb+|hey+|"
    r"gunaydin|i\u0307?yi\s+(?:gunler|aksam|geceler|hafta)|"
    r"hos\w*\s*geldin\w*|hosgeldin\w*|welcome|hi+|hello|hey\s+there)"
    r"(?:[\s,]+(?:marjio\w*|qwen\w*|jarvis\w*|bot|asistan|"
    r"modele?|yapay\s+zek\w*|marjo|mario|efendim|abi|abla|kanka|"
    r"kardes\w*|muhabbet\w*|arkadas\w*))*"
    r"[\s!.,?…]*(?:lutfen)?[\s!.,?]*$")


def rule_intent(message: str) -> dict[str, Any] | None:
    """Belirgin komut kalıplarını araç çağrısına çevirir.

    Dönen dict ToolCallIn alanlarıyla uyumludur; None → model'e bırak.
    """
    msg = message.strip()
    low = _fold(msg)   # Türkçe-duyarsız eşleşme için normalize

    # Soru ekleri — "siler misin", "yapabilir misin", "miyim" gibi
    # kullanici sorguluyor demektir; mutating kural niyetleri (dosya
    # yaz/sil/klasör aç/proje kur/hatırlatma kur) ÜRETME, modele bırak.
    # Model zaten aynı araçları gerektiğinde kullanır — fark, soruda
    # doğrudan deterministik yan etki olmaması.
    is_q = bool(re.search(r"\b(misiniz|misin|musun|musunuz|miyim|miyiz)\b",
                          low))

    # Çok adımlı numaralı istek ("1) oku 2) ekle 3) doğrula") — tek
    # niyetli kural eşleştirici ilk eşleşen fiili ("listele"→list_dir
    # gibi) tüm mesajı gaspeder; bunlar model ajanına bırakılır.
    if len(re.findall(r"\d+[.)]", msg)) >= 2:
        return None

    # sistem aracı kurulumu — "node.js kur", "ffmpeg yükle" → winget
    # hattı. Model turuna bırakılırsa sorma/teşhis döngüsüne girer.
    if not is_q:
        si = _system_install_rule(low)
        if si:
            return si

    # çıplak URL → web okuma (araştırma). Yanında özetleme/analiz gibi
    # ek talimat varsa modele bırak (ajan döngüsü fetch_url aracıyla
    # çekip yorumlar); yalın okuma isteklerinde doğrudan araç çalışır.
    url_m = re.search(r"https?://[^\s\"'<>]+", msg)
    if url_m:
        rest = (msg[:url_m.start()] + " " + msg[url_m.end():]).strip(" \t:：,.;")
        rest_low = _fold(rest)
        read_only = (not rest) or all(
            w in ("oku", "ac", "goster", "ice bak", "siteye bak", "link",
                  "sayfa", "web", "site", "ve", "bir", "lutfen", "bana")
            for w in rest_low.split())
        extra_instructions = re.search(
            r"(ozetle|incele|analiz|karsilastir|nedir|ne\s+hakkinda|acikla|"
            r"ara[sş]t[ıi]r\w*|derin|kaynak|detayl[ıi]|bul|ara|kopyala|indir|"
            r"yazdir|cevir|kaydet|degistir|duzenle|yaz\b|sil|guncelle|ekle|cikar)",
            rest_low)
        if read_only or not extra_instructions:
            return {"tool": "fetch_url",
                    "url": url_m.group(0).rstrip(".,;!?")}

    # web araştırma — "internette/ internetteki X'i araştır", "X hakkında
    # bilgi ver", "X nedir", "X'i incele" → deterministik web_search
    # (modele kalmadan; model tool-call üretmek zorunda kalmaz)
    if re.search(r"(internette|internetten|webde|google'?da|duckduckgo)"
                 r"[^?]*\b(ara|araştır|arastir|bul|incele|öğren|ogren)\b"
                 r"|\b(araştır|arastir|incele|öğren|ogren)\b[^?]*"
                 r"(internette|internetten|webde)", low):
        q = re.sub(r"(?i)\b(internette|internetten|webde|google'?da|"
                   r"duckduckgo|ara|araştır|arastir|bul|incele|öğren|ogren|"
                   r"bana|bir|ve|ile|için|icin|lutfen|lütfen|hakkında|"
                   r"hakkinda|nedir|ne\s)\b", " ", msg)
        q = re.sub(r"\s+", " ", q).strip(" ?!.,;:")
        if q:
            return {"tool": "web_search", "query": q}

    # otonomi/otomasyon istekleri — "otonom kur", "otonom modu aç",
    # "kendini yönet" → modele bırakma; deterministik durum+kurulum raporu
    if re.search(r"\botonom\w*\b|\botomasyon\w*\b", low) and re.search(
            r"\b(kur\w*|ac\w*|baslat\w*|etkin|mod\w*|ayar\w*|durum\w*|"
            r"yap\w*|olustur\w*|kurulumu|anlat|goster|soyle)\b", low) \
            and not _SCHED_TIME_RE.search(low) \
            and not _AGENT_MARK_RE.search(low):
        return {"tool": "autonomy_status"}

    # ayar/bilgi soruları — "context limit nerede", "bağlam kaç",
    # "ayarlar ne", "süreyi nereden görürüm" → modele sormadan cevapla
    if re.search(r"\b(context|baglam|token|sinir|limit|ayar\w*|ozet)\b", low) \
            and re.search(r"\b(nerede|kac|nedir|ne\b|goster|soyle|ayar)\b", low):
        return {"tool": "settings_info"}

    # model önerisi — "hangi model", "bana hangi modeli önerirsin"
    if re.search(r"\bhangi\s+model\w*\b", low) and re.search(
            r"\b(öner|oner|seç|sec|kullanmal|uygun|gerekli|laz[ıi]m)\b", low):
        return {"tool": "model_suggest"}

    # model durumu soruları — "yükleniyor mu", "hazır mı", "ne yüklü"
    # (model yönetimi kalıplarından ÖNCE: "yukle" emir kipi status'e düşmez)
    if re.search(r"\b(yuklen\w*|yuklendi|hazir\w*|calisiyor|durum\w*)\b"
                 r"[^?]*\b(mi|mı|mu|mü)\b"
                 r"|\bne\s+yuklu\b|\bhangi\s+model\s+(yuklu|aktif|calisiyor)\b",
                 low):
        return {"tool": "model_status"}

    # model yönetimi — diğer kalıplardan ÖNCE ("modelleri listele" list_dir
    # niyetine, "modeli kullan" write niyetine düşmesin)
    if "model" in low:
        if any(v in low for v in ("listele", "neler", "hangileri", "hangi",
                                  "hangisi var")):
            return {"tool": "list_models"}
        # "X modeliyle / başka model ile ..." — model adını "model"
        # kelimesinin önünden al. "başka/farklı" → __next__ sentinel'ı
        # (modelops aktif olmayan en hafif modeli seçer). Bu kalıp
        # genel switch regex'inden ÖNCE çalışmalı — yoksa sondaki
        # serbest kelime yanlış aday olur ("cevap ver" vakası).
        m_mw = re.search(
            r"([a-z0-9.\- ]{2,40}?)\s+(?:modeli\w*|"
            r"model\w*\s+(?:ile|olarak|kullanarak|gec\w*|sec\w*|"
            r"yap\w*|icin|istiyorum|secil|devam)\b)", low)
        if m_mw:
            cand = m_mw.group(1)
            cand = re.sub(
                r"(?i)\b(lutfen|bana|simdi|bir|ve|ile|icin|sonra|"
                r"cevap|yanit|soyle|ver|istiyorum|peki|benim|senin|"
                r"hangi|mi|mı|ne|nasil|aktif|etkin|lütfen)\b", " ", cand)
            cand = re.sub(r"[^\w.\- ]", "", cand).strip()[:60]
            if re.search(r"\b(baska|farkli|obur|diger|another|other)\b",
                         cand):
                return {"tool": "switch_model", "model": "__next__"}
            if _switch_cand_ok(cand):
                return {"tool": "switch_model", "model": cand}
        if re.search(r"aktif|degistir|sec\b|kullan|yukle|olsun|gec\b|switch|etkin|yap\b", low):
            # Kısa dolgu kelimeleri ("ve", "et", "mi") kelime sınırı
            # olmadan split edilince "veri"→"ri", "paket"→"pak" gibi
            # sahte model adları üretiyordu — hepsi \b ile sarılı.
            seps = (r"\bmodel\w*|\bolarak\b|\byap\w*|\bsecenek\w*|"
                    r"\bsec\w*|\bdegistir\w*|\bkullan\w*|\byukle\w*|"
                    r"\baktif\w*|\betkin\w*|\bgec\w*|\bswitch\w*|"
                    r"\benable\w*|\bbir\b|\bsimdi\b|\blutfen\b|\bbana\b|"
                    r"\bicin\b|\bile\b|\bve\b|\bmi\b|\bmı\b|\bolsun\b|"
                    r"\bet\b")
            parts = [p.strip() for p in re.split(seps, low) if p.strip()]
            name = parts[-1] if parts else ""
            name = re.sub(r"[^\w.\- ]", "", name).strip()[:60]
            # "model değiştir ve tekrar dene" vakası: kalan token'lar
            # hep fiil/dolguysa model adı yok demektir → __next__
            # (aktif olmayan en hafif model) seçilir, hata verilmez.
            _SW_STOP = {"tekrar", "dene", "yeniden", "guncelle", "simdi",
                        "lutfen", "bana", "icin", "sonra", "peki", "tamam",
                        "degistir", "sec", "yukle", "kullan", "gec", "et",
                        "yap", "model", "bir", "ve", "ile", "olsun"}
            toks = {t for t in name.split() if t}
            if not toks or toks <= _SW_STOP:
                return {"tool": "switch_model", "model": "__next__"}
            if _switch_cand_ok(name):
                return {"tool": "switch_model", "model": name}

    # "model" kelimesi geçmeden: "qwen 3 14b yi aktif et" kalıbı
    if "aktif" in low and re.search(r"\b(yi|i|u|ü|si|ı)\s+aktif|aktif\s+(et|yap|ol)\b", low):
        cand = re.split(r"\baktif\b", low)[0]
        cand = re.sub(r"\b(yi|i|u|ü|si|ı)\s*$", "", cand).strip()
        cand = re.sub(r"[^\w.\- ]", "", cand).strip()[:60]
        if _switch_cand_ok(cand):
            return {"tool": "switch_model", "model": cand}

    # "<model> bağla/seç/yükle" — "model" kelimesi olmadan da yakala
    # ("qwen3 30b bağla", "glm yi sec")
    # Dikkat: fiiller YALNIZCA emir kipinde — "seçili" (sec+ili),
    # "bağlantı" (bagla+nti), "yükledi" (yukle+di) gibi çekimler
    # tüm cümleyi model-aramaya saptırıyordu ("seçili canvas ile
    # projeyi geliştir" vakası).
    m_sw = re.search(r"\b(bagla(yin|yin|mak)?|sec(in|iniz|mek)?|"
                     r"yukle(yin|yin|mek)?|gec(is)?\b|"
                     r"etkinlestir\w*)\b", low)
    if m_sw and not re.search(r"(dosya|klasor|sayfa|site|video|ses)\w*",
                              low):
        cand = (msg[:m_sw.start()] + " " + msg[m_sw.end():])
        cand = re.sub(r"(?i)\b(lutfen|bana|simdi|bir|ve|ile|icin)\b", " ", cand)
        cand = re.sub(r"(?i)\s+(yi|i|u|ü|si|ı)\s*$", "", cand)
        cand = re.sub(r"[^\w.\- ]", "", cand).strip()[:60]
        # Model-imzalı token şart — "canvas projeyi geliştir" gibi
        # sıradan cümleler switch_model'e düşmesin. Tek kelimelik
        # adaylar (kullanıcı alias'ı olabilir) _find_model'e bırakılır.
        if _switch_cand_ok(cand):
            return {"tool": "switch_model", "model": cand}

    # çıplak model adı — "qwen coder 30b", "glm 4.6" gibi kısa ve
    # sorgusuz mesajlar doğrudan model seçimine bağlanır. Soru
    # işareti/soru ekleri ve "model" kelimesi olmayan uzun cümleler
    # elenir ("qwen orada mısın?" vakası).
    if not is_q and "?" not in msg and len(msg.split()) <= 6 \
            and "model" not in low:
        if re.search(r"\b(qwen|llama|gemma|glm|deepseek|mistral|phi|"
                     r"coder|vl|ornith|gpt|claude|falcon|yi)\b|"
                     r"\d+\s*b\b", low):
            cand = re.sub(
                r"(?i)\b(lutfen|bana|simdi|bir|ve|ile|icin|sonra|"
                r"lütfen|bi|da|de|ki)\b", " ", msg)
            cand = re.sub(r"[^\w.\- ]", "", cand).strip()[:60]
            # Tüm kalan token'lar model-benzeri olmalı — "gpt ile
            # konuşalım" gibi sohbet cümleleri elenir.
            toks = [t for t in cand.split() if t]
            if toks and all(
                    any(ch.isdigit() for ch in t)
                    or t in _MODELISH_TOKENS for t in toks) \
                    and _model_name_ok(cand):
                return {"tool": "switch_model", "model": cand}

    # --- medya niyetleri ---------------------------------------------------
    # "seslendir/söyle/konuş <metin>" → TTS; "dinle <yol>" → STT;
    # "video oluştur/üret <prompt>" → video işi; "yazım denetle <metin>"
    # → spellcheck. _fold uzunluğu korur: low üzerinde bulunan konum
    # msg'de de geçerlidir
    m_sc = re.search(
        r"\b(yaz[iı]m\s+(?:denetle|denetimi|kontrol|hatasi|hatası)|"
        r"imla\s+denetle|spell\s*check|yazimi\s+duzelt)\b", low)
    if m_sc:
        txt = msg[m_sc.end():].lstrip(":： \t\"'").strip()[:1000]
        if txt:
            return {"tool": "spellcheck", "text": txt}

    tts_triggers = (r"\bseslendir\w*", r"\bsoyle\w*", r"\bsesli\b",
                    r"\b(?:bunu|sunu|su)\s+konus\w*", r"\bkonusur\s+musun\b",
                    r"\bseslendirir\s+misin\b")
    for t in tts_triggers:
        m = re.search(t, low)
        if m:
            # tetikleyiciyi at, kalan özgün metni al
            text = msg[m.end():].lstrip(":： \t\"'").strip()[:2000]
            if text and not re.search(r"(istiyorum|istiyoruz|miyim|miyiz)\s*$",
                                      low):
                return {"tool": "tts", "text": text}
            break
    m = re.search(r"\b(dinle|dinler\s+misin|transkribe\w*|metne\s+cevir\w*)\b",
                  low)
    if m:
        path = _find_path(msg)
        if path:
            return {"tool": "stt", "path": path}
    # Zamanlanmış/otonom istekler medya kuralını tetiklemez —
    # "bugün 00:30'da otonom video oluştur" şimdi değil, schedule
    # reminder (agent) niyetine düşmeli.
    if not is_q and not _SCHED_TIME_RE.search(low) \
            and not _AGENT_MARK_RE.search(low) \
            and "video" in low \
            and re.search(r"olustur|uret|yap\b|hazirla", low):
        mv = re.search(r"\bvideo\w*", low)
        mo = re.search(r"\b(olustur\w*|uret\w*|yap\w*|hazirla\w*)\b", low)
        start = (mo.end() if mo and mv and mo.start() > mv.start()
                 else (mv.end() if mv else 0))
        prompt = msg[start:].lstrip(":： \t\"'").strip()[:500]
        if prompt:
            return {"tool": "video", "prompt": prompt}

    # --- yol odaklı eylemler ----------------------------------------------
    # Fiil kuralları _LIST/_READ_VERB_RULES'te (lemma + bağlam)

    # "buraya/buna/bu klasöre" → yol yok; proje kökü chat tarafında çözülür
    _HERE_RE = re.compile(r"\b(buraya|buna|burada\w*|bu\s+klasor\w*|"
                          r"bu\s+dizin\w*|proje\s+klasor\w*|"
                          r"secili\s+proje)\b")

    # Semantik katmanın yalın-ad yedeği: "data klasörünü sil" gibi
    # _find_path'in göremediği (ayraç/uzantısız) hedefler. Yalnız
    # semantik eşleşme varken çağrılır — regex kuralları etkilenmez.
    _bare_m = _BARE_TARGET_RE.search(msg)
    if _bare_m:
        _bare_w = _fold(_bare_m.group(1))
        if _bare_w not in _BARE_TARGET_STOP:
            _bare_target_name = _bare_m.group(1)
        else:
            _bare_target_name = None
    else:
        _bare_target_name = None

    for v, lem, ctx in _LIST_VERB_RULES:
        if _verb_hit(low, v, lem, ctx):
            _lp = _find_path(msg)
            # "süreçleri/process'leri listele" dosya listeleme değil —
            # açık yol yoksa modele bırak (sistem sorgusu).
            if not _lp and re.search(r"\b(surec\w*|process\w*)\b", low):
                break
            # Bağlamsız "listele"'nin nesnesi dosya olmayabilir —
            # "5 müşteriyi bul ve isimlerini listele" CWD dökmesin.
            # Dosya-sözcüğü varsa "." varsayılanı her zaman kalır.
            if not _lp and not ctx and _LIST_OBJ_STOP_RE.search(low) \
                    and not (re.search(_KLASOR_CTX, low)
                             or re.search(_DOSYA_CTX, low)
                             or re.search(_ICERIK_CTX, low)):
                continue
            path = _lp or ("." if not _HERE_RE.search(low) else "")
            return {"tool": "list_dir", "path": path}
    for v, lem, ctx in _READ_VERB_RULES:
        if _verb_hit(low, v, lem, ctx):
            path = _find_path(msg) or ("" if _HERE_RE.search(low) else None)
            if path is not None:
                # Açık yol bir dizinse read_file yerine list_dir —
                # "src dosyalarını göster" dizin içeriği ister.
                try:
                    if path and Path(path).expanduser().is_dir():
                        return {"tool": "list_dir", "path": path}
                except OSError:
                    pass
                return {"tool": "read_file", "path": path}

    # klasör/dizin oluştur — "X klasörü oluştur", "2 klasör: proje ve Game".
    # "proje oluştur"dan ÖNCE: "proje klasörü" create_project'e düşmesin.
    # "X klasöründe/klasöründen" bulunma/ayrılma durumu — oluşturma
    # hedefi değil ("Qwen klasöründe plan yap" → qwen klasörü açılmaz).
    _fmks = re.findall(r"(klasor\w*|klasör\w*|dizin\w*|folder\w*|mkdir)", low)
    _locative = bool(_fmks) and all(
        re.search(r"(?:nde|nda|nden|ndan)$", t) for t in _fmks)
    if (not is_q and not _locative
            and re.search(r"(olustur\w*|yarat\w*|ekle\w*|mkdir|yap\b|hazirla\w*)", low)
            and re.search(r"(klasor\w*|klasör\w*|dizin\w*|folder|mkdir)", low)):
        targets = _dir_targets(msg, low)
        if targets:
            # "X klasörüne oyun hazırla" → klasör değil proje işi;
            # "proje ve Game klasörleri oluştur" → saf mkdir kalır
            prep_like = _find_path(msg) and re.search(
                r"\b(proje|oyun|uygulama|site|bot|script|program)\b", low)
            if prep_like:
                return {"tool": "prepare_project",
                        "path": _find_path(msg), "brief": msg[:500]}
            return {"tool": "create_dir", "paths": targets}

    # Belge/plan üretimi proje iskeleti DEĞİL — "X projesi için plan
    # yap, .md'ye yaz" gibi isteklerde prepare_project/demo iskeleti
    # açmak yanlış iştir; modele bırak (write_file ile halleder).
    if re.search(r"\b(plan|yol\s*haritasi|taslak|belge|dokuman|makale|"
                 r"sunum|özet|ozet|rapor|spesifikasyon)\b", low) \
            and re.search(r"\b(yaz|yazdir|kaydet|olustur|hazirla|cikar|"
                          r"ver|yap)\b", low):
        return None

    # proje oluştur / görev ekle — yazma kalıplarından ÖNCE kontrol et
    # ("proje oluştur" içindeki "oluştur" write intent'ini tetiklemesin)
    # "X projesi oluştur" — isim ile fiil yakın olmalı; "projede görev
    # ... başlatmanın" gibi metin-içi eşleşmeler proje açmasın.
    if not is_q and re.search(
            r"(?:^|\s)(?:proje|uygulama|projesi|uygulamasi|project|app)"
            r"\w*\s+(?:olustur\w*|yarat\w*|baslat\w*|ac\w*|kur\w*)",
            low):
        name_m = re.search(r"([\w\- ]+?)\s*(?:projesi|uygulamasi|proje|uygulama)\s*(?:olustur|yarat|baslat|ac)?", low)
        path = _find_path(msg)
        if name_m or path:
            # Ad önceliği: yol varsa klasör adından türet (daha temiz);
            # yoksa "adında X" gibi belirltenleri yakala, o da yoksa jenerik.
            name = ""
            ad_m = re.search(r"(?:adinda|adli|ismi|isimli|named)\s+[\"']?([\wçğıöşüÇĞİÖŞÜ\- ]+?)[\"']?(?:\s|$|proje|uygulama|olustur|yarat|baslat)", low)
            if ad_m:
                cand = ad_m.group(1).strip()
                if cand.lower() not in {"bir", "yeni", "proje", "uygulama", "ve"}:
                    name = cand
            if not name and path:
                name = path.replace("/", "\\").rstrip("\\").split("\\")[-1]
            if not name and name_m:
                name = name_m.group(1).strip()
            return {"tool": "create_project",
                    "name": name.title() if name else "Yeni Proje",
                    "root_path": path or "",
                    "description": msg[:300]}

    if not is_q and "gorev" in low and any(v in low for v in ("ekle", "olustur", "yeni")):
        title = re.sub(r"^.*?gorev[^:：]*[:：]?\s*", "", msg, flags=re.I).strip()
        if title:
            return {"tool": "add_task", "title": title[:200]}

    # "hazırla/oluştur" + proje/klasör/oyun → ajan döngüsüne bırak ama
    # niyet olarak işaretle (modelin araç kullanma olasılığını artırır)
    if not is_q and re.search(r"\b(hazirla\w*|olustur\w*|yap\b|gelistir\w*|kodla\w*)\b", low) \
            and re.search(r"\b(proje|oyun|uygulama|site|bot|script|program)\b", low):
        path = _find_path(msg)
        # "proje kökünde/içinde/altına X oluştur" — proje locative
        # tamamlayıcı, hedef değil; dosya isteklerini iskelete
        # kaptırma. Ayrıca uzantılı yol (x.txt) proje kökü olamaz.
        _loc = re.search(
            r"\b(proje|oyun|uygulama|site|bot|script|program)\s+"
            r"\w*(?:nde|nda|nden|ndan|te|ta|den|dan|na|ne)\b", low)
        if (path and not _loc
                and not re.search(r"\.[a-z0-9]{1,6}$", path, re.I)):
            return {"tool": "prepare_project", "path": path,
                    "brief": msg[:500]}

    # silme — "X klasörünü/dosyasını sil" → delete_path (yüksek risk,
    # onay politikadan gelir). Yalnız açık yol varken kural niyeti;
    # "bunları sil" gibi bağlamsal istekler ajana kalır.
    if not is_q and re.search(r"\b(sil\w*|kaldir\w*|yok\s*et\w*)\b", low) \
            and re.search(r"(klasor\w*|dizin\w*|folder|dosya\w*)", low):
        path = _find_path(msg)
        if path:
            return {"tool": "delete_path", "path": path}

    # I2 — şikayet/soru cümleleri hatırlatma KURMA niyeti değildir.
    # "hatırlatıcı çalışmadı", "niye gelmedi", "neden 1 gün sonraya
    # yapıldı?" gibi mesajlarda kullanıcı yeni bir otomasyon istemiyor;
    # schedule_reminder tetiklenirse yinelenen sahte kayıtlar oluşur.
    # Bu kontrol reminder tetikleyicisinden ÖNCE çalışmalı.
    if re.search(r"(hatirlat\w*|bildir\w*|otomat\w*|brifing|ozet\w*|"
                 r"reminder)", low) \
            and re.search(r"(calismadi|calismiyor|gelmedi|olmadi|"
                          r"yapilmadi|gonderilmedi|gormedim|niye|neden|"
                          r"nasil|nerede|gecikti|yanlis|bozuk|fazla|"
                          r"eksin|aksam\s+olmadi)", low):
        # Açık bir kurulum/güncelleme emri yoksa model'e de bırakma:
        # soru/shikayet olarak yanıtlanmalı, araç üretilmemeli.
        if not re.search(r"\b(kur\w*|olustur\w*|ekle\w*|ayarla\w*)\b",
                         low):
            return None

    # hatırlatma / zamanlanmış otomasyon — "her sabah 8'de özet gönder",
    # "bana Cuma 18:00'de hatırlat", "ramazan bayramında bildir"
    # I3: "akşam/sabah/öğle 20:00", "5 dakika sonra" kalıpları da tetikler.
    # "mısın/misin" nezaket kalıbı istek de olabilir — "?" yoksa soru
    # sayma ("başlatabilir misin" → görev isteği).
    # İkinci regex'teki (?<![a-z]) öneki: "gun/ay/yil" yalnız kelime
    # BAŞINDA — "uygun", "dosyayı", "sayısı", "yapay" gibi kelime-içi
    # eşleşmeler sahte hatırlatma üretmesin.
    if (not is_q or "?" not in msg) \
            and (re.search(r"(hatirlat\w*|bildir\w*|otomat\w*|brifing|"
                 r"ozet\w*\s+(gonder\w*|ver\w*|at\w*)|otonom|ajan\b|"
                 r"agent|gorev\w*|görev\w*|baslat\w*|başlat\w*|"
                 r"calistir\w*|çalıştır\w*|video\w*|gorsel\w*|görsel\w*|"
                 r"resim\w*|foto\w*|image|medya\w*|"
                 r"\d+\s*(dakika|saat)\s+sonra)", low)
                 # zamanlı eylem fiili de zamanlama isteğidir —
                 # "her sabah haberleri özetle" gibi rutinler buradan
                 # _reminder_rule → type=agent yoluna girer.
                 or _TASK_VERB_RE.search(low)) \
            and re.search(r"(her\s+(?:gun|sabah|aksam|hafta|ay|saat|"
                          r"dakika|oglen|pazartesi|sali|carsamba|"
                          r"persembe|cuma|cumartesi|pazar)\b|"
                          # çıplak saat/gün adları da zaman-işareti —
                          # "cuma 18:00'de", "9'da" kalıpları gate'i
                          # geçemiyordu
                          r"\d{1,2}[:：]\d{2}|"
                          r"\b\d{1,2}\s*['’]?(?:da|de|ta|te)\b|"
                          r"\b(?:pazartesi|sali|carsamba|persembe|cuma|"
                          r"cumartesi|pazar)\b|"
                          r"saat|zaman|hafta|bayram|kandil|arefe|özel|"
                          r"ozel|bir\s*kez|\bgün\s|\bgun\s|bugun|bugün|"
                          r"yarin|yarın|aksam|akşam|sabah|ogle|öğle|"
                          r"dakika|"
                          # "sonra" tek başına zaman-işareti değil —
                          # "her değişiklikten sonra", "proje sonra"
                          # gibi düz cümleler sahte hatırlatma üretirdi;
                          # yalnızca yakınında zaman ifadesi varsa say.
                          r"(?:\d|biraz|az|kisa|kısa|hemen|gun|gün|"
                          r"hafta|ay|saat|dakika|yarin|yarın|bugun|"
                          r"bugün|sabah|aksam|akşam|ogle|öğle)"
                          r"\s*[^.\n]{0,20}\bsonra\b|"
                          # ay/gün/yıl kelime sınırı + izinli ekle
                          # sınırlı (metin _fold'lu — 'günleri'→'gunleri'):
                          # 'ayarla', 'gunluk', 'gunaydin', 'guncelle',
                          # 'yildiz', 'yillik' ön-ek eşleşmeleri sahte
                          # hatırlatma üretmesin (saha: 'profil olarak
                          # ayarlayabilirsin... yaz' → schedule_reminder)
                          r"\bay(?:in)?\b|\byil(?:basi|inda|sonu)?\b|"
                          r"\bgun(?:leri|lerde|lerinde|ler|lar|unde|"
                          r"de|da|u|i)?\b)", low):
        intent = _reminder_rule(msg, low)
        if intent:
            return intent

    # yaz/düzenle: "<yol> dosyasına <içerik> yaz" veya "yaz <yol> <içerik>"
    # "yaz" substring'i "yazı/yazılım/yazıcı"ya da yakalanıyordu —
    # blog projesinde "yazıları listele" write_file'a dönüşüp
    # tırnak içi metni içerik sanıyordu (archive.html'i silen bug).
    # (?!i): fold sonrası "yazi*" bloklanır; "yazdi/yazdir" geçer.
    write_markers = ("olustur", "kaydet", "duzenle", "degistir")
    if not is_q and (re.search(r"(?<!\w)yaz(?!i)", low)
                     or any(m in low for m in write_markers)):
        path = _find_path(msg)
        if path:
            # içerik: tırnak içi veya yol'dan sonraki metin
            content = ""
            qm = re.search(r'"([^"]+)"|\'([^\']+)\'', msg)
            if qm:
                content = (qm.group(1) or qm.group(2) or "")
            else:
                idx = msg.find(path)
                tail = msg[idx + len(path):].strip(" \t\"'")
                # fiil kelimesini at
                tail = re.sub(r"^(?:dosyasina|dosyaya|dosyasina|icine|icerik|bir|sunu|su|olarak)\s*", "", tail, flags=re.I)
                # sondaki emir cümlesini kes: "X yaz", "X yaz ve doğrula",
                # "X olarak kaydet" → içerik X kalır; "... dosyasına yaz" → boş
                vm = re.search(
                    r"\b(?:yaz|yazdir|yazdır|kaydet|olustur|oluştur|ekle|"
                    r"guncelle|güncelle|duzenle|düzenle)\b", tail, flags=re.I)
                if vm:
                    tail = tail[:vm.start()]
                tail = re.sub(
                    r"(?:[\s,;.!]+(?:ve|ve de|sonra|ayrica|ayrıca|bana|lutfen|"
                    r"lütfen|tamam|olsun|diye|de|da|mi|mı|onu|bunu|simdi|şimdi|"
                    r"yazdığını|yazdigini|dogrula|doğrula|kontrol|et|soyle|söyle|"
                    r"anlat|goster|göster|icin|için|olarak|bir|su|şu))*[\s,;.!]*$",
                    "", tail, flags=re.I)
                content = tail[:4000]
            # "içine/icerine <içerik> yaz" kalıbı — içerik nesne
            # konumunda durur, tail-kesme ilk fiilde durduğu için
            # "test123"ü kaçırıp "dosyası" gibi dolgu bırakıyordu.
            _ic = re.search(
                r"(?:icine|içine|icindekini|içindekini|dosyasina|"
                r"dosyaya|dosyasinin)\s+(.+?)\s*"
                r"(?:yaz|yazdir|yazdır|kaydet|ekle|olustur|oluştur|"
                r"guncelle|güncelle|duzenle|düzenle)\b", msg, re.I)
            # içerik boşsa veya sadece emir/dosya dolgusuysa kural-niyet
            # ÜRETME — model halletsin ("sonucu X'e yaz" → sayıyı model bilir)
            if content and re.fullmatch(
                    r"(?:ve|olarak|icin|için|bir|su|şu|onu|bunu|yaz|"
                    r"kaydet|olustur|oluştur|ekle|guncelle|güncelle|"
                    r"duzenle|düzenle|yazdir|yazdır|diye|de|da|mi|mı|"
                    r"lütfen|lutfen|bana|şimdi|simdi|tamam|olsun|"
                    r"dosya\w*|klasor\w*|klasör\w*|icerik\w*|içerik\w*|"
                    r"\s)+", content, flags=re.I):
                content = ""
            if _ic and (not content
                        or len(content.strip()) < 3):
                content = _ic.group(1).strip()[:4000]
            if content and not re.fullmatch(
                    r"(?:ve|olarak|icin|için|bir|su|şu|onu|bunu|yaz|"
                    r"kaydet|olustur|oluştur|ekle|guncelle|güncelle|"
                    r"duzenle|düzenle|yazdir|yazdır|diye|de|da|mi|mı|"
                    r"lütfen|lutfen|bana|şimdi|simdi|tamam|olsun|"
                    r"\s)+", content, flags=re.I):
                return {"tool": "write_file", "path": path, "content": content}

    # çalıştır
    run_markers = ("calistir", "komut", "terminal", "komut satiri")
    if not is_q and any(m in low for m in run_markers):
        # "X komutunu çalıştır" → komut metnini çıkar
        cmd = None
        m = re.search(r"`([^`]+)`", msg)
        if m:
            cmd = m.group(1)
        else:
            # tırnak içi veya sondaki metin
            qm = re.search(r'"([^"]+)"', msg) or re.search(r"'([^']+)'", msg)
            if qm:
                cmd = qm.group(1)
        if cmd:
            return {"tool": "run_command", "command": cmd}
        # Komut çıkarılamadıysa "dir <path>" tahminine düşme — alakasız
        # mesajlar ("X dosyasını çalıştır" gibi) modele/ajana kalsın.}

    # ara — "ara"/"bul" substring'i "karar/yarar/kabul" gibi kelimelere
    # de yakalanıyordu; blog görev prompt'u "sen karar ver" yüzünden
    # search_files'a düşüyordu. Fiil yalnız kelime başında + kısa
    # çekimle kabul edilir ("araba"/"karar" elenir).
    if re.search(r"(?<!\w)(?:ara|bul)(?:r|ir|ur|un|in)?"
                 r"(?=\s|$|[,.!;])", low):
        # pattern önceliği: "içinde X ara" yapısı > tırnak > dosya adı.
        # Eskiden ilk dosya-adı token'ı pattern oluyordu — "script.js
        # içinde header ara" → pattern=script.js, path=script.js
        # (dosyanın içinde dosya adı araması → 0 eşleşme çöp sonucu).
        pat = None
        _ic = re.search(
            r"(?:icinde|içinde|dosyasinda|dosyada|dosyasında|"
            r"klasorunde|klasöründe)\s+(.+?)\s*"
            r"(?<!\w)(?:ara|bul)(?:r|ir|ur|un|in)?(?=\s|$|[,.!;])",
            low)
        if _ic:
            pat = _ic.group(1).strip() or None
            # "*.py dosyalarını ara" → yakalanan "*.py dosyalarını";
            # sondaki dosya-nesnesi ekleri atılır.
            if pat:
                pat = re.sub(
                    r"(?:\s+(?:dosya\w*|icerik\w*|not\w*|sayfa\w*|"
                    r"icerisinde\w*|içerisinde\w*))+\s*$", "",
                    pat, flags=re.I).strip() or None
        if not pat:
            qm = re.search(r'"([^"]+)"|\'([^\']+)\'', msg)
            if qm:
                pat = qm.group(1) or qm.group(2)
        if not pat:
            m = re.search(r"([\w.*\-]+\.[a-z]{1,5})\b", low)
            if m:
                pat = m.group(1)
        if pat:
            pat = pat.strip().strip('"\'“”‘’').strip() or None
        if pat:
            path = _find_path(msg) or "."
            return {"tool": "search_files", "pattern": pat, "path": path}

    # --- deterministik durum/soru niyetleri ------------------------------
    # Hepsi model'siz, gerçek veriden cevap üretir; kalıplar dar
    # tutuldu — yanlış pozitif riski en aza indirildi. Not: `low`
    # _fold'dan geçer (Türkçe→ASCII, ekler korunur) — kelime kökleri
    # bu yüzden \w* ile yazılır ("durumu", "kalmistik" de yakalanır).

    # selamlaşma — yalnızca selam (+opsiyonel asistan adı); ek
    # içerik varsa eşleşmez. Tam model turu yerine anlık karşılama.
    if _GREET_RE.match(low):
        return {"tool": "greeting_info"}

    # saat / tarih / gün
    if re.search(r"\b(saat\s+kac|tarih\s+ne|ayin\s+kac|hangi\s+gun|"
                 r"gunlerden\s+ne|bugun\s+gunlerden|bugun\s+ne\s+gun|"
                 r"yarin\s+ne\s+zaman)",
                 low):
        return {"tool": "datetime_info"}

    # sürüm sorusu
    if re.search(r"\b(surum\w*|versiyon\w*|version\w*)\b", low) \
            and re.search(r"\b(ne|kac|hangi|goster|soyle|mi|mı|durum|"
                          r"guncel|yeni)\b", low):
        return {"tool": "version_info"}

    # sistem/makine durumu + selamlaşma ("naber" → canlı durum)
    if re.search(r"\b(sistem\s+durum\w*|genel\s+durum\w*|"
                 r"her\s+sey\s+yolunda|naber|nasilsin|nasil\s+gidiyor|"
                 r"sistem\s+nasil|makine\s+durum\w*|pc\s+durum\w*|"
                 r"bilgisayar\s+durum\w*|sistemler\s+ne\s+durumda)\b",
                 low):
        return {"tool": "system_status"}

    # "nerede kalmıştık / proje durumu" — aktif proje + son ajan işi
    if re.search(r"\b(nerede\s+kalmis\w*|nerde\s+kalmis\w*|kalmisiz|"
                 r"kaldigimiz|kaldığımız\s+yer|proje\s+durum\w*|"
                 r"ne\s+uzerinde|nerede\s+kaldi|kaldigi\s+yer|"
                 r"en\s+son\s+ne\s+yapiyorduk|"
                 r"en\s+son\s+neyde\s+kalmis\w*)", low):
        return {"tool": "project_status"}

    # arka plan işleri — "işler", "job durumu", "indirme durumu"
    if re.search(r"\b(isler|is\s+durum\w*|job\s+durum\w*|"
                 r"arka\s+plan\s+is\w*|indirme\s+durum\w*|"
                 r"kurulum\s+durum\w*|jobs?|gorevler\s+calisiyor)\b",
                 low) and re.search(
            r"\b(durum\w*|liste\w*|goster\w*|neler|hangi|var\s+mi|"
            r"calisiyor|bitti\w*|bekliyor)\b", low):
        return {"tool": "jobs_status"}

    # MCP durumu — "mcp durumu", "hangi mcp'ler bağlı"
    if re.search(r"\bmcp\b", low) and re.search(
            r"\b(durum\w*|liste\w*|goster\w*|neler|hangi|bagli|"
            r"calisiyor|kurulu|sunucu\w*)\b", low):
        return {"tool": "mcp_status"}

    # --- semantik son çare -------------------------------------------
    # Tüm regex/lemma kuralları tutmadıysa bge-m3 embedding benzerliği
    # ile araç sınıflandırması (intentmatch.semantic_tool). Yalnız
    # argümanı güvenle çıkarılabilen yol-araçlarına eşler: içerik/
    # komut/sorgu çıkarımı gerektirenler (write_file, run_command,
    # search_files, web_search) modele bırakılır — yanlış argümanlı
    # deterministik çağrı, hiç çağrıdan kötüdür. Soru ekleri de
    # mutating niyet üretmez (is_q kapısı yukarıda).
    if not is_q and not _SCHED_TIME_RE.search(low) \
            and not _AGENT_MARK_RE.search(low):
        sem = _im.semantic_tool(msg)
        # "süreçleri listele" sistem sorgusudur, dosya listeleme değil —
        # regex katmanındaki korumanın aynısı (açık yol yoksa modele bırak).
        if sem == "list_dir" and not _find_path(msg) and re.search(
                r"\b(surec\w*|process\w*)\b", low):
            sem = None
        if sem in ("list_dir", "read_file", "create_dir",
                   "delete_path"):
            path = _find_path(msg) or _bare_target_name
            here = bool(_HERE_RE.search(low))
            if sem == "list_dir":
                # Yolu kanıtsız semantik eşleşme CWD'yi dökmesin —
                # dosya-sözcüğü/bağlam yoksa modele bırak.
                if not path and not here \
                        and not (re.search(_KLASOR_CTX, low)
                                 or re.search(_DOSYA_CTX, low)
                                 or re.search(_ICERIK_CTX, low)):
                    sem = None
                else:
                    p = path or ("" if here else ".")
                    return {"tool": "list_dir", "path": p,
                            "_via": "semantic"}
            if sem == "read_file":
                p = path or ("" if here else None)
                if p is not None:
                    try:
                        if p and Path(p).expanduser().is_dir():
                            return {"tool": "list_dir", "path": p,
                                    "_via": "semantic"}
                    except OSError:
                        pass
                    return {"tool": "read_file", "path": p,
                            "_via": "semantic"}
            if sem == "create_dir":
                targets = _dir_targets(msg, low) if path is None else [path]
                if targets:
                    return {"tool": "create_dir", "paths": targets,
                            "_via": "semantic"}
            if sem == "delete_path" and path:
                return {"tool": "delete_path", "path": path,
                        "_via": "semantic"}

    return None

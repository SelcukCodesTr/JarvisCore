"""Hatirlatici kurallari — orc_rules.py'den ayrildi (Faz C17).

`_reminder_rule`/`_reminder_text` dogal dil hatirlatici niyetlerini
arac cagrisina cevirir. Saf fonksiyonlar; oncelik zinciri orc_rules'ta.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

_REM_WEEKDAYS = {"pazartesi": 0, "sali": 1, "salı": 1, "carsamba": 2,
                 "çarşamba": 2, "persembe": 3, "perşembe": 3,
                 "cuma": 4, "cumartesi": 5, "pazar": 6}

# Zamanlama işaretleri — "saat 3'te", "00:30", "bugün/yarın",
# "5 dk sonra", "her sabah". Medya/otonomi kurallarını gözetir.
_SCHED_TIME_RE = re.compile(
    r"(saat\s+\d|\d{1,2}[:：]\d{2}|bugun|bugün|yarin|yarın|"
    r"\d+\s*(dakika|saat)\s+sonra|her\s+(gun|gün|sabah|aksam|"
    r"akşam|hafta))")
# Görev/ajan işaretleri — bunlar da anlık medya/otonomi niyetini
# baskılar (zamanlı istekte schedule_reminder→agent'e düşer).
_AGENT_MARK_RE = re.compile(
    r"(ajan\b|agent|gorev|görev|hatirlat|bildir|baslat|başlat|"
    r"calistir|çalıştır|otonom\s+olarak)")

# Rutin görev fiilleri — zamanlı + eylem fiili içeren istekler bildirim
# değil ajan işi olur ("her sabah haberleri özetle" → type=agent).
# Emir kipi kökleri; isim-fiil karışıklığı "yaz kampı" gibi durumlar
# _EXPLICIT_REMIND_RE korumasıyla elenir.
_TASK_VERB_RE = re.compile(
    r"\b(?:arastir\w*|ozetle\w*|incele\w*|raporla\w*|derle\w*|"
    r"kontrol\w*|takip\w*|guncelle\w*|hesapla\w*|cevir\w*|listele\w*|"
    r"yazdir\w*|tara\b|yaz\b|bul\b)\b")
_EXPLICIT_REMIND_RE = re.compile(r"\b(?:hatirlat\w*|bildir\w*)\b")
# Yinelenme işareti — yoksa saatli istek bir sonraki oluşumda TEK SEFERLIK
# olur ("saat 15:00'te X yap" → bugün/yarın 15:00, her gün değil).
# Çıplak "her" sayılmaz — "her madde", "her dosya" gibi yineleme
# olmayan kullanımlar sahte recurring görev üretirdi.
_RECURRENT_RE = re.compile(
    r"\b(?:her\s+(?:gun|sabah|aksam|hafta|ay|oglen|pazartesi|sali|"
    r"carsamba|persembe|cuma|cumartesi|pazar)\b|"
    r"gunluk|hafta\w*|sabah|aksam|ogle)\b")


def _reminder_rule(msg: str, low: str) -> dict | None:
    """Doğal dil hatırlatma kalıplarını schedule_reminder niyetine çevirir.

    Tamamen deterministik — model çağrılmaz. Çözülemezse None döner,
    istek ajana/model'e kalır.
    """
    # saat: "08:00", "saat 8", "sabah", "akşam", "öğle"
    hm = None
    m = re.search(r"(\d{1,2})[:：](\d{2})", msg)
    if m:
        hm = f"{int(m.group(1)):02d}:{m.group(2)}"
    else:
        m = re.search(r"saat\s+(\d{1,2})\b", low)
        if m:
            hm = f"{int(m.group(1)):02d}:00"
        else:
            # "9'da", "20'de" gibi saat eki — "saat" kelimesiz kullanım
            m = re.search(r"\b(\d{1,2})\s*['’]?(?:da|de|ta|te)\b", low)
            if m:
                hm = f"{int(m.group(1)):02d}:00"
        if hm is None:
            if "sabah" in low:
                hm = "08:00"
            elif "öğle" in low or "ogle" in low:
                hm = "12:00"
            elif "akşam" in low or "aksam" in low:
                hm = "20:00"
    if hm is None:
        hm = "09:00"

    intent: dict = {"tool": "schedule_reminder", "time": hm}

    # Ajan görevi mi bildirim mi — "hatırla/bildir" açıkça isteniyorsa
    # fiil içerse bile bildirimdir ("her gün 'yaz kampı' hatırlat" →
    # yaz≠fiil). Aksi halde zamanlı eylem fiili rutin ajan görevidir.
    explicit_remind = bool(_EXPLICIT_REMIND_RE.search(low))
    task_verb = bool(_TASK_VERB_RE.search(low)) and not explicit_remind
    agent_task = bool(re.search(
        r"(otonom|ajan\b|agent|gorev|görev|kendi\s*bas\w*|"
        r"kendin|calistir|çalıştır|baslat|başlat|"
        r"otomatik\s+(?:olarak|gorev|görev|ajan))", low)) \
        or task_verb \
        or bool(re.search(r"\b(video|gorsel|görsel|resim|foto|image)"
                          r"\w*", low)
                and re.search(r"olustur|uret|yap\b|hazirla", low))

    # I3 — göreli zaman: "5 dakika sonra", "2 saat sonra" → now + delta,
    # tek seferlik (once) hatırlatma. Tarih/saat buradan türetilir; model
    # veya chat handler'ı "date eksik" diye reddetmesin.
    rel = re.search(r"(\d+)\s*(dakika|saat)\s+sonra", low)
    if rel:
        amount = int(rel.group(1))
        delta = (timedelta(minutes=amount) if rel.group(2) == "dakika"
                 else timedelta(hours=amount))
        when = datetime.now() + delta
        # görev fiili varsa bildirim değil tek seferlik ajan işi
        rtype = "agent" if agent_task else "once"
        intent.update(type=rtype,
                      text=_reminder_text(msg, low),
                      date=when.strftime("%Y-%m-%d"),
                      time=when.strftime("%H:%M"))
        return intent

    # "bugün/yarın" → tek seferlik için tarih (yoksa 'daily'ye düşerdi)
    day_m = re.search(r"\b(bugun|bugün|yarin|yarın)\b", low)
    day_date = None
    if day_m:
        delta = 1 if day_m.group(1).startswith("yar") else 0
        day_date = (datetime.now() + timedelta(days=delta)
                    ).strftime("%Y-%m-%d")

    # Otonom görev: "otonom/ajan/agent/görev/başlat/çalıştır" içeren
    # zamanlı istekler bildirim değil, chat pipeline'ından geçen ajan
    # görevidir (sched.action="agent" → _fire_agent_action).
    if agent_task:
        intent.update(type="agent", text=_reminder_text(msg, low))
        if day_date:
            intent["date"] = day_date
        else:
            days = sorted({i for name, i in _REM_WEEKDAYS.items()
                           if re.search(rf"\b{name}\b", low)})
            if days:
                intent["days"] = days
            elif not _RECURRENT_RE.search(low):
                # yinelenme yok — saatin bir sonraki oluşumu, tek seferlik
                try:
                    hh, mm = (int(x) for x in
                              str(intent.get("time", "09:00"))
                              .split(":")[:2])
                    cand = datetime.now().replace(
                        hour=hh, minute=mm, second=0, microsecond=0)
                    if cand <= datetime.now():
                        cand += timedelta(days=1)
                    intent["date"] = cand.strftime("%Y-%m-%d")
                except (ValueError, TypeError):
                    pass
        if not intent.get("text"):
            intent["text"] = "Otonom görev"
        return intent

    # tür
    if "brifing" in low or re.search(r"(gunun|günün)\s+ozeti", low) \
            or ("özet" in low and "gönder" in low) \
            or ("ozet" in low and "gonder" in low):
        intent.update(type="briefing",
                      text=re.sub(r"(?i).*(?:gönder|gonder|ver|at|yap).*",
                                  "Günlük brifing", msg).strip() or
                      "Günlük brifing")
    elif "her gün" in low or "her gun" in low or "günlük" in low \
            or "gunluk" in low or "her sabah" in low or "her aksam" in low \
            or "her akşam" in low:
        intent["type"] = "daily"
        intent["text"] = _reminder_text(msg, low)
    else:
        # hafta günü
        days = [i for name, i in _REM_WEEKDAYS.items()
                if re.search(rf"\b{name}\b", low)]
        if "hafta içi" in low or "hafta ici" in low:
            days = list(range(5))
        if "hafta sonu" in low:
            days = [5, 6]
        if days:
            intent.update(type="weekly", days=sorted(set(days)),
                          text=_reminder_text(msg, low))
        elif "bir kez" in low or "birkez" in low:
            intent.update(type="once", text=_reminder_text(msg, low))
            dm = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", msg)
            if dm:
                intent["date"] = (f"{dm.group(1)}-{int(dm.group(2)):02d}-"
                                  f"{int(dm.group(3)):02d}")
        else:
            # özel gün adı
            special_words = ("bayram", "kandil", "arefe", "mevlid",
                             "berat", "kadir", "yılbaşı", "yilbasi",
                             "cumhuriyet", "anneler günü", "babalar günü",
                             "öğretmenler günü", "ogretmenler gunu")
            hit = next((w for w in special_words if w in low), None)
            if hit:
                intent.update(type="special", special=hit,
                              text=_reminder_text(msg, low))
            elif "ayın" in low or "ayin" in low or "her ay" in low:
                # "ayın 15'inde" → yearly month-day değil; yaklaşık weekly
                # yerine kullanıcıya bırak: model halleder
                return None
            elif day_date:
                # "yarın/bugün ... hatırlat" → tek seferlik
                intent.update(type="once", text=_reminder_text(msg, low))
                intent["date"] = day_date
            elif re.search(r"(her\s+(?:gun|sabah|aksam|hafta|ay|"
                           r"oglen|pazartesi|sali|carsamba|persembe|"
                           r"cuma|cumartesi|pazar)\b|sabah|aksam|akşam|"
                           r"ogle|öğle|oglen|öğlen|gunluk|günlük)", low):
                # Yinelenen rutine işaret yoksa ("günün şarkısı",
                # "resim çiz") sahte günlük hatırlatma üretme —
                # istek modele kalsın.
                intent.update(type="daily", text=_reminder_text(msg, low))
            else:
                return None

    # "bugün/yarın" tarihli istekler tek seferliğe çevrilir — aksi halde
    # 'daily' kalıp her gün tekrar ateşlenirdi.
    if day_date and intent.get("type") == "daily":
        intent["type"] = "once"
        intent["date"] = day_date
    elif day_date and intent.get("type") == "once" \
            and not intent.get("date"):
        intent["date"] = day_date

    if not intent.get("text"):
        intent["text"] = "Hatırlatma"
    return intent
def _reminder_text(msg: str, low: str) -> str:
    """Zaman ifadelerini atıp hatırlatma metnini çıkarır."""
    t = msg
    t = re.sub(r"(?i)\b(hatirlat\w*|bildir\w*|bana|her\s+\w+|saat\s+\d+\s*['’]?(?:da|de|ta|te)?|"
               r"|\d{1,2}[:：]\d{2}\s*['’]?\s*(?:de|da|te|ta)?|pazartesi|salı|sali|"
               r"çarşamba|carsamba|perşembe|persembe|cuma|cumartesi|"
               r"pazar|sabah|aksam|akşam|öğle|ogle|öğlen|oglen|"
               r"hafta\s+içi|hafta\s+ici|hafta\s+sonu|bir\s+kez|"
               r"birkez|ayın|ayin|gününde|gununde|günlük|gunluk|"
                r"\d+\s*(dakika|saat)\s+sonra|dakika|sonra|"
               r"özet|ozet|gönder|gonder|ver|at|yap|lütfen|lutfen|"
               r"bugun|bugün|yarin|yarın|otonom|ajan|agent|gorev|görev|"
               r"baslat|başlat|calistir|çalıştır|olarak|kendi|"
               r"basina|başına|ile|için|için|bunu|buna|şunu|sunu|"
               r"baslatabilir|başlatabilir|yapabilir|olusturabilir|"
               r"oluşturabilir|uretebilir|üretebilir|"
               r"abilir\s*misin|abilir\s*mısın|misin|mısın|musun|"
               r"misiniz|mısınız|musunuz|"
               r"\d{1,2}\s*['’]?(?:da|de|ta|te))\b",
               " ", t)
    t = re.sub(r"\s+", " ", t).strip(" .,-:;'")
    # çok uzunsa başı kes
    if len(t) > 140:
        t = t[:140].rsplit(" ", 1)[0]
    return t or "Hatırlatma"

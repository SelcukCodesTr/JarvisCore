"""Komut/niyet üreticileri — _impl_intents.py'den ayrıldı (C11).

_ruh_command/_karakter_command/_hatirlat_command gibi slash-komut
yanıtları ve schedule_reminder/social_post/content_post/
system_install niyet üreticileri. `_impl_intents._dispatch_intent`
bunları çağırır; isimler oradan yeniden dışa aktarılır —
`srv.*`/`_impl.*` patch yüzeyi korunur.
"""
from __future__ import annotations

import ast
import json
import queue
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel

from marjio.server import app as _srv

for _n in ('Action', 'ActionType', 'ChatIn', 'MAX_TOOL_ROUNDS', 'ToolCallIn', '_PENDING_LOCK', '_TOOL_MAP', '_active_model', '_activity', '_activity_done', '_approve_pending', '_brief_reply', '_checkpoint_reply', '_clipboard', '_create_project', '_extract_video_frames', '_get_active_id', '_gpu_busy_reply', '_list_models_reply', '_load_args', '_load_session_history', '_mcp', '_mode_enum', '_model_fit_warning', '_model_status_reply', '_ollama_model_name', '_pending_save', '_pending_tools', '_proactive_context', '_reject_pending', '_report_reply', '_research_query', '_weekly_report', '_stt_lang', '_switch_model', '_temporal_recall', '_tools_mod', '_tts_voice', '_video_intent_path', '_vision_args', '_watchfolders', 'agentruns', 'app', 'compress_agent_messages', 'conversations', 'customtools', 'devam_note', 'engine', 'journal', 'llm', 'media', 'memory', 'model_messages', 'models', 'norm_special', 'normalize_path', 'ollama', 'persona', 'planner', 'reminders', 'rule_intent', 'run_agent', 'settings', 'skillpacks', 'special_label', 'special_names', 'tools', 'verify_claims', 'workspaces'):
    try:
        globals()[_n] = getattr(_srv, _n)
    except AttributeError:
        pass


from ._impl_helpers import (
    _norm_special, _reminder_mutation, _reminder_when,
    _sources_from_result, _verify_python,
)


_WEEKDAY_TR = {"pazartesi": 0, "salı": 1, "sali": 1, "çarşamba": 2,
               "carsamba": 2, "perşembe": 3, "persembe": 3,
               "cuma": 4, "cumartesi": 5, "pazar": 6}

_WEEKDAY_ABBR = {"pzt": 0, "sal": 1, "çar": 2, "car": 2, "per": 3,
                 "cum": 4, "cmt": 5, "paz": 6}


def _ruh_command(arg: str):
    """`/ruh [mod]` — kişilik/mizah modunu göster veya değiştir.

    Modlar: kuru (varsayılan, ince mizah), normal, espri (enerjik),
    resmi (mesafeli), ruh (tam kişilik).
    """
    mods = ["kuru", "normal", "espri", "resmi", "ruh"]
    cur = settings.get("chat", "personality", "kuru")
    arg = arg.strip().lower()
    if not arg:
        return {"reply": (f"🎭 Ruh modu: **{cur}**\n"
                          f"Seçenekler: {', '.join(f'`{m}`' for m in mods)}\n"
                          f"Değiştir: `/ruh <mod>` — örn: `/ruh espri`"),
                "backend": "arac"}
    if arg not in mods:
        return {"reply": (f"Bilinmeyen ruh modu: {arg}\n"
                          f"Geçerli: {', '.join(mods)}"),
                "backend": "arac"}
    settings.update("chat", {"personality": arg})
    journal.append("system", f"Ruh modu değiştirildi: {cur} → {arg}")
    return {"reply": f"🎭 Ruh modu **{arg}** olarak ayarlandı — "
                     f"bundan sonraki yanıtlar bu kişilikte.",
            "backend": "arac"}


def _karakter_history(st: dict):
    """`/karakter gecmis` — seviye atlamaları + açılan rozetlerin
    birleşik zaman çizelgesi (yeniden eskiye)."""
    items: list[tuple[float, str]] = []
    for h in st.get("level_history") or []:
        when = time.strftime("%d.%m %H:%M",
                             time.localtime(h.get("ts") or 0))
        items.append((float(h.get("ts") or 0),
                      f"⬆️ {when} **{h.get('from')} → {h.get('to')}** "
                      f"({h.get('xp')} XP)"))
    for a in st.get("achievements") or []:
        if a.get("unlocked") and a.get("ts"):
            when = time.strftime("%d.%m %H:%M",
                                 time.localtime(a["ts"]))
            items.append((float(a["ts"]),
                          f"🏅 {when} **{a.get('name')}** — "
                          f"{a.get('desc') or ''}"))
    items.sort(key=lambda kv: -kv[0])
    lines = [f"📜 **Karakter geçmişi — {st.get('level')}**",
             f"Toplam {st.get('xp')} XP · form %{st.get('form')}", ""]
    if items:
        lines += [t for _, t in items[:15]]
    else:
        lines.append("_Henüz kayıtlı dönüm noktası yok — "
                     "ilk seviye atlaması burada görünecek._")
    lines.append("\n_Tam liste: `/karakter` · "
                 "geri dönmek için komutu argümansız yaz._")
    return {"reply": "\n".join(lines), "backend": "arac"}


def _karakter_command(arg: str):
    """`/karakter` — seviye, XP, form ve 'neden bu seviyedesin' dökümü.
    `/karakter gecmis` — dönüm noktaları zaman çizelgesi."""
    from marjio.core import character as _ch  # noqa: PLC0415
    st = _ch.status()
    if (arg or "").strip().lower() in ("gecmis", "history", "geçmiş"):
        return _karakter_history(st)
    nxt = (f" → sonraki: **{st['next_level']}** "
           f"({st['xp']}/{st['next_xp']} XP, %{int((st['progress'] or 0) * 100)})"
           if st.get("next_level") else " — **en üst basamak**")
    form_icon = ("🟢" if st["form"] >= 70 else
                 "🟡" if st["form"] >= 40 else "🔴")
    lines = [
        f"🎭 **Karakter: {st['level']}**{nxt}",
        f"XP: **{st['xp']}** (bugün {st['day_xp']}/{st['day_cap']}) · "
        f"form {form_icon} %{st['form']}",
        f"_Ton: {st['tone']}_",
        "",
        "**Açılan yetenekler:** " + ", ".join(st["unlocks"]),
    ]
    ev = st.get("events") or {}
    if ev:
        top = sorted(ev.items(), key=lambda kv: -kv[1])[:6]
        lines.append("**XP kaynakları:** " + " · ".join(
            f"{_ch.kind_label(k)} ×{v}" for k, v in top))
    rec = st.get("recent") or []
    if rec:
        lines.append("**Son olaylar:**")
        for e in rec[-5:][::-1]:
            when = time.strftime("%d.%m %H:%M",
                                 time.localtime(e.get("ts") or 0))
            what = e.get("label") or _ch.kind_label(e.get("kind"))
            deltas = []
            if e.get("xp"):
                deltas.append(f"+{e['xp']} XP")
            if e.get("form"):
                deltas.append(f"form {e['form']:+d}")
            lines.append(f"- {when} {what}"
                         + (f" ({', '.join(deltas)})" if deltas else ""))
    pens = st.get("form_penalties") or []
    if pens:
        lines.append("⚠️ **Form bedeli:** " + "; ".join(pens))
    lines.append("\n_Seviye ölçülebilir işlerden gelir: tur sağlığı, "
                 "yeşil testler, onaylar, prosedürler. `/ruh` tonu "
                 "ayrı seçer; bu rütbe kazançla büyür. "
                 "Geçmiş için `/karakter gecmis`._")
    return {"reply": "\n".join(lines), "backend": "arac"}


def _hatirlat_command(arg: str):
    """`/hatirlat metin | tip saat [ek]` — doğrudan hatırlatma kurar
    (onay gerekmez; kullanıcı zaten açıkça komut verdi)."""
    # I4 — güncelle/değiştir/iptal/sil: metinle hedef çözümle
    mut = _reminder_mutation(arg)
    if mut is not None:
        return mut
    if "|" not in arg:
        return {"reply": "Kullanım: `/hatirlat <metin> | <tip> <saat> [ek]`\n"
                "Tipler: gunluk, haftalik, yillik, birkez, ozel:<ad>, "
                "brifing, hava, video, zincir",
                "backend": "arac"}
    text, spec_str = arg.split("|", 1)
    text = text.strip()
    parts = spec_str.strip().split()
    if len(parts) < 2:
        return {"reply": "Zamanlama eksik: `<tip> <saat>` gerekli.",
                "backend": "arac"}
    typ, hm = parts[0].lower(), parts[1]
    ek = " ".join(parts[2:]) if len(parts) > 2 else ""
    if not re.match(r"^\d{1,2}:\d{2}$", hm):
        return {"reply": f"Geçersiz saat: {hm} (HH:MM bekleniyor).",
                "backend": "arac"}

    intent = {"text": text, "type": typ, "time": hm}
    if typ == "haftalik":
        days = []
        for tok in re.split(r"[,\s]+", ek):
            tok = tok.strip().lower()
            if not tok:
                continue
            if tok in _WEEKDAY_TR:
                days.append(_WEEKDAY_TR[tok])
            elif tok in _WEEKDAY_ABBR:
                days.append(_WEEKDAY_ABBR[tok])
            elif tok == "ici":
                days = list(range(5))
            elif tok == "sonu":
                days = [5, 6]
            elif tok.isdigit() and 0 <= int(tok) <= 6:
                days.append(int(tok))
            elif "-" in tok:
                try:
                    a, b = tok.split("-")
                    days.extend(range(int(a), int(b) + 1))
                except ValueError:
                    pass
        if days:
            intent["days"] = sorted(set(days))
    elif typ == "yillik" and re.match(r"^\d{1,2}-\d{1,2}$", ek):
        m_, d_ = ek.split("-")
        intent.update(month=int(m_), day=int(d_))
    elif typ == "birkez":
        intent.update(type="once", date=ek or
                      time.strftime("%Y-%m-%d"))
    elif typ.startswith("ozel:"):
        intent.update(type="special",
                      special=typ[5:].replace("_", " "))
    elif typ in ("brifing", "ozet", "briefing"):
        intent.update(type="briefing")
    elif typ in ("hava", "weather"):
        intent.update(type="weather")
    elif typ == "video":
        # zamanlanmış medya üretimi: ek = prompt (yoksa metin)
        intent.update(type="video", prompt=ek or text)
    elif typ in ("zincir", "chain", "haftalik-ozet"):
        # çok adımlı haftalık brifing — ek isteğe bağlı gün listesi
        days = []
        for tok in re.split(r"[,\s]+", ek):
            tok = tok.strip().lower()
            if tok in _WEEKDAY_TR:
                days.append(_WEEKDAY_TR[tok])
            elif tok in _WEEKDAY_ABBR:
                days.append(_WEEKDAY_ABBR[tok])
            elif tok.isdigit() and 0 <= int(tok) <= 6:
                days.append(int(tok))
        intent.update(type="chain", days=sorted(set(days)) or [0])
    elif typ in ("gunluk", "daily"):
        intent["type"] = "daily"

    # Onay kuyruğuna değil doğrudan ekle — kullanıcı komutu zaten onay.
    try:
        sched_type = intent.get("type", "daily")
        if sched_type == "briefing":
            sched = {"type": "daily", "time": hm, "briefing": True}
        elif sched_type == "weather":
            sched = {"type": "daily", "time": hm, "weather": True}
        elif sched_type == "once":
            sched = {"type": "once", "time": hm,
                     "date": intent.get("date", "")}
        elif sched_type == "weekly":
            sched = {"type": "weekly", "time": hm,
                     "days": intent.get("days") or []}
            if not sched["days"]:
                return {"reply": "Haftalık için gün gerekli: "
                        "`/hatirlat metin | haftalik 09:00 pzt,car`",
                        "backend": "arac"}
        elif sched_type == "yearly":
            sched = {"type": "yearly", "time": hm,
                     "month": intent.get("month"), "day": intent.get("day")}
        elif sched_type == "video":
            sched = {"type": "daily", "time": hm, "action": "video",
                     "prompt": intent.get("prompt") or text}
        elif sched_type == "chain":
            sched = {"type": "weekly", "time": hm,
                     "days": intent.get("days") or [0],
                     "action": "chain"}
        elif sched_type == "special":
            key = _norm_special(intent.get("special", ""))
            if not key:
                return {"reply": f"Bilinmeyen özel gün: "
                        f"{intent.get('special')}", "backend": "arac"}
            sched = {"type": "special", "time": hm, "special": key,
                     "label": special_label(key)}
        else:
            sched = {"type": "daily", "time": hm}
        r = reminders.add(text, sched)
    except Exception as e:
        return {"reply": f"Hatırlatma kurulamadı: {e}", "backend": "arac"}
    nf = reminders.next_fire(r)
    when = _reminder_when(sched, nf)
    if r.get("deduped"):
        # I4 — aynı metin+zamanlama zaten var; ikinci kopya eklenmedi.
        return {"reply": f"⏰ Bu hatırlatma zaten kurulu: **{text[:100]}**\n"
                f"Sonraki tetikleme: {when}\n(Yinelenen kayıt eklenmedi.)",
                "backend": "arac", "deduped": True}
    journal.append("system", f"Hatırlatma kuruldu: {text[:80]}",
                   data={"reminder_id": r["id"]})
    return {"reply": f"⏰ Hatırlatma kuruldu: **{text[:100]}**\n"
            f"Sonraki tetikleme: {when}\n"
            f"(Panel: 🔔 Bildirimler · Bildirim gelince Windows toast + "
            f"uygulama içi bildirim)", "backend": "arac"}


def _schedule_reminder_intent(intent: dict):
    """schedule_reminder araç niyetini doğrular ve onay kuyruğuna koyar.

    Otomasyon kullanıcı onayı ister — onaylanınca _approve_pending
    ReminderStore'a yazar.
    """
    global _pending_tools
    text = str(intent.get("text") or intent.get("content") or "").strip()
    if not text:
        return {"reply": "Hatırlatma metni eksik. Örnek: "
                "\"her sabah 08:00 günün özetini gönder\"",
                "backend": "orchestrator"}
    # I4 — kullanıcı güncelleme/iptal istiyorsa yeni onay kuyruğu açma
    mut = _reminder_mutation(text)
    if mut is not None:
        return mut
    typ = str(intent.get("type") or intent.get("kind") or "daily").lower()
    hm = str(intent.get("time") or intent.get("at") or "09:00")
    if not re.match(r"^\d{1,2}:\d{2}$", hm):
        hm = "09:00"
    sched: dict = {"type": typ, "time": hm}

    if typ in ("briefing", "ozet"):
        sched = {"type": "daily", "time": hm, "briefing": True}
    elif typ in ("hava", "weather"):
        sched = {"type": "daily", "time": hm, "weather": True}
    elif typ == "once":
        raw_date = str(intent.get("date") or "")
        if not re.match(r"^\d{4}-\d{2}-\d{2}", raw_date):
            # I3 — göreli zaman: model 'date' alanını doldurmadıysa
            # "N dakika/saat sonra" ifadesinden tarih+saati hesapla.
            hay = f"{text} {intent.get('message') or ''}".lower()
            rel = re.search(r"(\d+)\s*(dakika|saat)\s+sonra", hay)
            if rel:
                amount = int(rel.group(1))
                delta = (timedelta(minutes=amount)
                         if rel.group(2) == "dakika"
                         else timedelta(hours=amount))
                when = datetime.now() + delta
                raw_date = when.strftime("%Y-%m-%d")
                hm = when.strftime("%H:%M")
                sched["time"] = hm
            else:
                return {"reply": "Tek seferlik hatırlatma için YYYY-MM-DD "
                        "tarih gerekli (date alanı).",
                        "backend": "orchestrator"}
        sched["date"] = raw_date
    elif typ == "weekly":
        raw = intent.get("days") or intent.get("weekday") or ""
        days = []
        if isinstance(raw, list):
            for d in raw:
                try:
                    days.append(int(d))
                except (TypeError, ValueError):
                    pass
        elif isinstance(raw, str):
            low = raw.lower()
            for name, idx in _WEEKDAY_TR.items():
                if name in low:
                    days.append(idx)
            if "hafta içi" in low or "hafta ici" in low:
                days = list(range(5))
            if "hafta sonu" in low:
                days = [5, 6]
            if "her gün" in low:
                days = list(range(7))
        if not days:
            return {"reply": "Haftalık hatırlatma için gün gerekli "
                    "(days: [0-6] veya 'pazartesi' gibi).",
                    "backend": "orchestrator"}
        sched["days"] = sorted(set(days))
    elif typ == "yearly":
        try:
            sched["month"] = int(intent.get("month"))
            sched["day"] = int(intent.get("day"))
        except (TypeError, ValueError):
            return {"reply": "Yıllık hatırlatma için month ve day "
                    "sayıları gerekli.", "backend": "orchestrator"}
    elif typ == "special":
        key = _norm_special(str(intent.get("special") or ""))
        if not key:
            avail = ", ".join(sorted(special_names())[:8])
            return {"reply": f"Bilinmeyen özel gün. Örnekler: {avail} …",
                    "backend": "orchestrator"}
        sched["special"] = key
        sched["label"] = special_label(key)
    elif typ == "daily":
        pass
    elif typ == "video":
        sched["type"] = "daily"
        sched["action"] = "video"
        sched["prompt"] = str(intent.get("prompt") or text)[:400]
    elif typ in ("agent", "gorev", "task"):
        # Zamanlanmış ajan görevi — vadesinde metin chat pipeline'ından
        # geçer, sonuç bildirim olarak düşer.
        sched["action"] = "agent"
        sched["prompt"] = text[:400]
        if intent.get("date"):
            sched["type"] = "once"
            sched["date"] = str(intent["date"])
        elif intent.get("days"):
            sched["type"] = "weekly"
            raw = intent["days"]
            if isinstance(raw, str):
                raw = [d.strip() for d in raw.split(",") if d.strip()]
            try:
                sched["days"] = sorted({int(d) for d in raw})
            except (TypeError, ValueError):
                sched["days"] = [0]
        else:
            sched["type"] = "daily"
    elif typ in ("chain", "zincir", "haftalik-ozet"):
        # çok adımlı haftalık brifing; days verilmediyse Pazartesi
        sched["type"] = "weekly"
        sched["action"] = "chain"
        days = intent.get("days") or []
        if isinstance(days, str):
            days = [d.strip() for d in days.split(",") if d.strip()]
        try:
            sched["days"] = sorted({int(d) for d in days}) or [0]
        except (TypeError, ValueError):
            sched["days"] = [0]
    else:
        return {"reply": f"Bilinmeyen zamanlama türü: {typ}. "
                "Geçerli: once, daily, weekly, yearly, special, briefing, "
                "video, chain, agent.",
                "backend": "orchestrator"}

    spec = {"text": text[:300], "schedule": sched}
    # Doğrulama: next_fire hesaplanabiliyor mu? (I4) Gerçek kayıt ekleyip
    # silme YAPMA — dedup etkinken add() mevcut kaydı döndürür ve remove()
    # kullanıcının asıl hatırlatmasını silebilir. next_fire yalnızca
    # schedule alanını okur; sentetik sözlük yeterli.
    nf = reminders.next_fire({"schedule": sched, "text": text})
    when = _reminder_when(sched, nf)

    with _PENDING_LOCK:
        _pending_tools.append({"kind": "reminder", "spec": spec,
                               "_ts": time.time(),
                               "reason": "Zamanlayıcı oluşturulacak; "
                                         "kullanıcı onayı gerekiyor.",
                               "risk": "düşük", "rule": "reminder-approval"})
        _pending_save()
    return {"reply": (f"⏰ Otomasyon önerisi — onayınızı bekliyor:\n"
                      f"• Metin: {text[:120]}\n"
                      f"• Tür: {typ} · Saat: {hm}\n"
                      f"• Sonraki tetikleme: {when}\n\n"
                      f"Onaylamak için **Onayla** butonuna basın veya "
                      f"`/onay` yazın; vazgeçmek için **Vazgeç** / "
                      f"`/reddet`."),
            "backend": "orchestrator",
            "pending_count": len(_pending_tools)}


_SOCIAL_ALIASES = {
    "instagram": "instagram", "insta": "instagram", "ig": "instagram",
    "instagr.am": "instagram",
    "tiktok": "tiktok", "tik tok": "tiktok", "tik-tok": "tiktok",
    "youtube": "youtube", "yt": "youtube", "you tube": "youtube",
    "youtu.be": "youtube",
}
_SOCIAL_PLATFORMS = ("instagram", "tiktok", "youtube")


def _social_post_intent(intent: dict):
    """social_post araç niyetini doğrular; SOCIAL_POST politikası
    gereği onay gerekiyorsa pending kuyruğuna düşürür, serbestse
    doğrudan paylaşır."""
    global _pending_tools
    platform = str(intent.get("platform") or intent.get("site")
                   or intent.get("network") or "").strip().lower()
    platform = _SOCIAL_ALIASES.get(platform, platform)
    if platform not in _SOCIAL_PLATFORMS:
        return {"reply": "Hangi platforma paylaşayım? Geçerli: "
                "instagram, tiktok, youtube.", "backend": "orchestrator"}

    text = str(intent.get("text") or intent.get("content")
               or intent.get("caption") or "").strip()
    title = str(intent.get("title") or "").strip()
    media = intent.get("media_paths") or intent.get("media") or []
    if isinstance(media, str):
        media = [media]
    media_urls = intent.get("media_urls") or []
    if isinstance(media_urls, str):
        media_urls = [media_urls]
    tags = intent.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.replace(",", " ").split()
                if t.strip()]
    kind = str(intent.get("kind") or "").strip().lower()
    if not kind:
        joined = " ".join(str(m) for m in media).lower()
        kind = ("video" if any(e in joined for e in
                               (".mp4", ".mov", ".webm", ".mkv"))
                else "post")
    if kind not in ("post", "reel", "story", "short", "video", "image"):
        kind = "post"

    if not text and not title and not media and not media_urls:
        return {"reply": "Ne paylaşayım? Metin (caption) veya medya "
                "dosyası belirt — örn. 'şu görseli Instagram'a at'.",
                "backend": "orchestrator"}

    content = {"platform": platform, "text": text, "title": title,
               "media_paths": [str(m) for m in media],
               "media_urls": [str(u) for u in media_urls],
               "kind": kind, "tags": [str(t) for t in tags]}

    action = Action(type=ActionType.SOCIAL_POST,
                    detail=f"{platform}: {(title or text)[:120]}")
    decision = engine.evaluate(action)
    _srv._journal_decision(action, decision)
    if not decision.allowed:
        if decision.requires_approval:
            with _PENDING_LOCK:
                _pending_tools.append({
                    "kind": "social_post", "platform": platform,
                    "content": content,
                    "_ts": time.time(),
                    "reason": str(decision.reason or
                                  "Sosyal paylaşım açık onay gerektirir.")[:300],
                    "risk": str(getattr(decision.risk, "value",
                                        decision.risk) or "yüksek")[:60],
                    "rule": str(decision.matched_rule or "")[:120]})
                _pending_save()
            return {"reply": (f"📣 **{platform}** paylaşım önerisi — "
                              f"onayınızı bekliyor:\n"
                              f"• {(title or text)[:140] or 'medya'}\n\n"
                              f"Onaylamak için **Onayla** butonuna basın "
                              f"veya `/onay` yazın; vazgeçmek için "
                              f"**Vazgeç** / `/reddet`."),
                    "backend": "orchestrator",
                    "pending_count": len(_pending_tools)}
        return {"reply": f"Paylaşım engellendi: {decision.reason}",
                "backend": "orchestrator"}

    from marjio.core.social.base import PostContent
    res = _srv.social.post(platform, PostContent(
        text=text, title=title,
        media_paths=content["media_paths"],
        media_urls=content["media_urls"],
        kind=kind, tags=content["tags"]), approved=True)
    if res.ok:
        return {"reply": (f"📣 Paylaşıldı: **{platform}** → "
                          f"{res.url or res.post_id or 'tamam'}"),
                "backend": "social"}
    return {"reply": (f"⚠ {platform} paylaşımı başarısız: "
                      f"{res.error}\n"
                      f"(Hesap bağlı değilse Ayarlar → Sosyal Medya "
                      f"panelinden bağlayın.)"),
            "backend": "social"}


def _content_post_intent(intent: dict):
    """content_post — İçerik Hattı: konu → araştırma → platform
    başına taslak → onaylı paylaşım. `schedule` verilirse üretim
    zamanlanır (reminder action:"content")."""
    global _pending_tools
    topic = str(intent.get("topic") or intent.get("subject")
                or intent.get("query") or intent.get("text")
                or "").strip()
    if not topic:
        return {"reply": "Ne hakkında içerik üreteyim? Örnek: "
                "'yapay zekâ haberleri hakkında Instagram'a post at'.",
                "backend": "orchestrator"}

    raw_plats = intent.get("platforms") or intent.get("platform") or []
    if isinstance(raw_plats, str):
        raw_plats = [p.strip() for p in
                     re.split(r"[,;+]|\bve\b", raw_plats) if p.strip()]
    plats = []
    for p in raw_plats:
        p = _SOCIAL_ALIASES.get(str(p).strip().lower(),
                                str(p).strip().lower())
        if p in _SOCIAL_PLATFORMS and p not in plats:
            plats.append(p)
    if not plats:
        plats = list(_SOCIAL_PLATFORMS)

    with_image = bool(intent.get("with_image")
                      or intent.get("image")
                      or intent.get("gorsel"))

    # Zamanlanmış varyant — schedule_reminder ile aynı onay kalıbı;
    # schedule action:"content" olarak saklanır, _fire_reminder
    # _fire_content_action'a düşer.
    sched_in = intent.get("schedule")
    if isinstance(sched_in, dict) and sched_in:
        typ = str(sched_in.get("type") or "daily").lower()
        hm = str(sched_in.get("time") or "18:00")
        if not re.match(r"^\d{1,2}:\d{2}$", hm):
            hm = "18:00"
        sched: dict = {"action": "content", "type": typ, "time": hm,
                       "topic": topic[:300], "platforms": plats,
                       "with_image": with_image}
        if typ == "once":
            sched["date"] = str(sched_in.get("date") or "")
        elif typ == "weekly":
            days = sched_in.get("days") or []
            if isinstance(days, str):
                days = [d.strip() for d in days.split(",") if d.strip()]
            try:
                sched["days"] = sorted({int(d) for d in days}) or [0]
            except (TypeError, ValueError):
                sched["days"] = [0]
        spec = {"text": f"İçerik: {topic[:200]}", "schedule": sched}
        nf = reminders.next_fire({"schedule": sched, "text": topic})
        when = nf.strftime("%d.%m %H:%M") if nf else "?"
        with _PENDING_LOCK:
            _pending_tools.append({
                "kind": "reminder", "spec": spec, "_ts": time.time(),
                "reason": "Zamanlanmış içerik üretimi onay gerektirir.",
                "risk": "düşük", "rule": "content-schedule-approval"})
            _pending_save()
        return {"reply": (f"🗓 **Zamanlanmış içerik** — onayınızı "
                          f"bekliyor:\n"
                          f"• Konu: {topic[:120]}\n"
                          f"• Platformlar: {', '.join(plats)}\n"
                          f"• Görsel: {'evet' if with_image else 'hayır'}\n"
                          f"• Sonraki tetikleme: {when}\n\n"
                          f"Onaylamak için **Onayla** veya `/onay`."),
                "backend": "orchestrator",
                "pending_count": len(_pending_tools)}

    pipe = getattr(_srv, "content_pipeline", None)
    if pipe is None:
        return {"reply": "İçerik hattı henüz hazır değil "
                "(servis başlatılmadı).", "backend": "orchestrator"}

    try:
        pack = pipe.produce(topic, plats, with_image=with_image)
    except Exception as e:  # noqa: BLE001
        return {"reply": f"İçerik üretilemedi: {e}",
                "backend": "orchestrator"}

    drafts = pack.get("drafts") or {}
    if not drafts:
        return {"reply": "Taslak üretilemedi — model yanıt vermedi. "
                "Tekrar dene veya konuyu daralt.",
                "backend": "orchestrator"}

    # Taslak önizlemesi — kullanıcı ne paylaşılacağını görsün
    lines = [f"📰 **İçerik taslakları hazır** — '{topic[:80]}'",
             ""]
    if pack.get("research"):
        lines.append(f"_Araştırma: {len(pack['research'])} kaynak_")
    if pack.get("image"):
        lines.append("_🖼 Görsel üretimi arka planda sürüyor "
                     "(onay anında eklenir)_")
    for p, d in drafts.items():
        prev = (d.get("title") or d.get("text") or "")[:160]
        note = f"  _{d['note']}_" if d.get("note") else ""
        lines.append(f"• **{p}**: {prev}{note}")

    action = Action(type=ActionType.SOCIAL_POST,
                    detail=f"içerik hattı: {topic[:100]}")
    decision = engine.evaluate(action)
    _srv._journal_decision(action, decision)
    if not decision.allowed:
        if decision.requires_approval:
            with _PENDING_LOCK:
                _pending_tools.append({
                    "kind": "content_post", "topic": topic,
                    "drafts": drafts,
                    "draft_id": pack.get("draft_id"),
                    "image": pack.get("image"),
                    "_ts": time.time(),
                    "reason": str(decision.reason or
                                  "Sosyal paylaşım onay gerektirir.")[:300],
                    "risk": str(getattr(decision.risk, "value",
                                        decision.risk) or "yüksek")[:60],
                    "rule": str(decision.matched_rule or "")[:120]})
                _pending_save()
            lines += ["", "⏳ **Onayınızı bekliyor** — Onayla veya "
                      "`/onay`."]
            return {"reply": "\n".join(lines), "backend": "orchestrator",
                    "pending_count": len(_pending_tools)}
        return {"reply": "\n".join(lines) +
                f"\n\n⚠ Paylaşım engellendi: {decision.reason}",
                "backend": "orchestrator"}

    # Onay gerekmiyorsa (require_approval_social kapalı) doğrudan paylaş
    res = pipe.publish(drafts, approved=True,
                       draft_id=pack.get("draft_id"))
    outs = []
    for p, r in res.items():
        outs.append(f"• {p}: {'✅ ' + (r.url or r.post_id or 'ok') if r.ok else '⚠ ' + r.error}")
    return {"reply": "\n".join(lines + ["", "📣 **Paylaşıldı:**"] + outs),
            "backend": "social"}


def _system_install_intent(intent: dict):
    """system_install — 'node.js kur' gibi istekler → winget hattı.

    capability_install'in system kolu arka planda thread başlatıp hemen
    döner; burada sadece niyeti doğru pakete eşleyip sonucu raporluyoruz.
    """
    from marjio.core import capabilitysearch
    from marjio.server.routes import discovery
    name = (intent.get("name") or "").strip().lower()
    spec = capabilitysearch.SYSTEM_TOOLS.get(name)
    if not spec:
        return {"reply": f"'{name}' sistem aracı kataloğunda yok — "
                "Yetenekler sayfasındaki Sistem grubundan aratabilirsiniz.",
                "backend": "orchestrator"}
    try:
        res = discovery.capability_install(
            {"type": "system",
             "item": {"winget_id": spec["winget"], "name": name}})
    except Exception as e:
        return {"reply": f"Kurulum başlatılamadı: {e}",
                "backend": "orchestrator"}
    return {"reply": res.get("message") or
            f"{name} kuruluyor — bitince bildirim gelir.",
            "backend": "orchestrator"}




# Late-binding: testler bu app store'larını yeniden bağlayabilir.
# Üstteki import-anı kopyası anlık görüntü olmasın.
from marjio.server._app_proxy import (  # noqa: E402
    AppObjectProxy as _AppObjectProxy,
    PendingToolsProxy as _PendingToolsProxy,
)
for _store_name in ("journal", "memory", "workspaces", "models",
                    "reminders", "settings", "tools", "conversations",
                    "persona", "agentruns", "customtools", "skillpacks",
                    "planner", "llm", "ollama", "media",
                    "_mcp", "_clipboard", "_watchfolders", "_tools_mod"):
    globals()[_store_name] = _AppObjectProxy(_store_name)
_pending_tools = _PendingToolsProxy()

# Testler bu isimleri _impl modülü üzerinden patch'ler — oraya delege et.
from marjio.server._app_proxy import (  # noqa: E402
    ImplObjectProxy as _ImplObjectProxy,
    ImplPendingToolsProxy as _ImplPendingToolsProxy,
)
engine = _ImplObjectProxy("engine")
_pending_save = _ImplObjectProxy("_pending_save")
_pending_tools = _ImplPendingToolsProxy()

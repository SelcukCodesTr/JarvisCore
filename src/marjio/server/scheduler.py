"""Arka plan scheduler'ı — app.py'den çıkarıldı (v2.1.10 bölünmesi).

Hatırlatıcı eylem handlers (_fire_*), hava/araştırma yardımcıları,
watch-folder kod taraması, koşul kuralları, otomatik yedek,
günlük-bildirim hakları, checkpoint ve self-improve taraması,
_reminder_loop ve _video_done_hook burada yaşar. app deyimlerine
AppObjectProxy ile geç bağlanılır — import döngüsü yok.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any

from marjio.core import jobs
from marjio.policy.model import Action, ActionType
from marjio.server._app_proxy import bind
from marjio.server.voice import reminder_sound as _reminder_sound,     voice_brief as _voice_brief

bind([
    "reminders", "journal", "settings", "engine", "media", "llm",
    "workspaces", "conversations", "planner", "skillpacks",
    "tools", "persona", "social", "memory", "models", "ollama",
    "_mcp", "_clipboard", "_notify", "_loadwatch", "_watchfolders",
    "_pending_tools", "_PENDING_LOCK", "task_queue", "connections",
    "archive", "customtools", "quarantine", "DATA", "APP_VERSION",
    "_TOOL_MAP", "_unfinished_checkpoints", "_proactive_context",
    "_brief_reply", "_journal_decision", "_gpu_busy_reply",
    "_persist_chat", "_chat_impl", "ChatIn", "_projects_health", "_go",
    "_scan", "_snap", "content_pipeline", "_mode_enum",
    "_temporal_recall", "_voice_say", "agentruns", "events",
    "_DAILY_NOTIFY_FILE", "_DAILY_NOTIFY_MEM", "routines",
], globals())


def _fire_video_action(rem: dict, sched: dict) -> None:
    """Zamanlanmış video üretimi — arka planda başlatır."""
    prompt = sched.get("prompt") or rem["text"]
    gate = _gpu_busy_reply()
    if gate:
        reminders.notify("🎬 Zamanlanmış video",
                         gate["reply"], kind="media")
        return
    def _go():
        try:
            res = media.generate_video(prompt)
            jid = res.get("job_id", "?")
            ok = res.get("ok", False)
            reminders.notify(
                "🎬 Zamanlanmış video",
                (f"Video işi başlatıldı: {jid}" if ok
                 else f"Video başlatılamadı: {res.get('error', '?')}"),
                kind="media")
            _notify.toast("Marjio",
                          f"Zamanlanmış video: {jid}" if ok
                          else f"Video hatası: {res.get('error','?')}")
            journal.append("media",
                           f"Zamanlanmış video: {prompt[:80]}",
                           data={"job_id": jid, "ok": ok})
        except Exception as e:
            reminders.notify("🎬 Zamanlanmış video",
                             f"Hata: {e}", kind="media")
    jobs.start("reminder-video", f"Zamanlanmış video: {prompt[:60]}", _go)


def _chain_body() -> str:
    """Zincir brifingi gövdesi — 7 günlük aktivite + proje sağlığı +
    bekleyen hatırlatmalar + bugün özel gün mü."""
    week_ago = time.time() - 7 * 86400
    entries = [e for e in journal.tail(30000) if e.get("ts", 0) > week_ago]
    kinds: dict[str, int] = {}
    for e in entries:
        k = e.get("kind", "?")
        kinds[k] = kinds.get(k, 0) + 1

    lines = ["## 📊 Haftalık zincir brifingi", ""]
    lines.append("**Aktivite (7 gün):** " +
                 " · ".join(f"{k}: {v}" for k, v in
                           sorted(kinds.items(), key=lambda x: -x[1])[:8]))

    # Proje sağlığı
    try:
        health = _projects_health()
        names = {p["id"]: p["name"] for p in workspaces.list_projects()}
        scored = sorted(health.items(),
                        key=lambda kv: kv[1]["score"])
        if scored:
            lines += ["", "**Proje sağlığı:**"]
            for pid, h in scored[:3]:   # en düşük 3
                lines.append(f"- ⚠ {names.get(pid, pid)}: "
                             f"{h['score']}/100 ({h['level']})")
            best = scored[-1]
            lines.append(f"- 🏆 En iyi: {names.get(best[0], best[0])} "
                         f"{best[1]['score']}/100")
    except Exception:
        pass

    # Bekleyen hatırlatmalar
    try:
        pending = [r for r in reminders.list()
                   if r.get("enabled", True)]
        if pending:
            lines += ["", f"**Hatırlatmalar:** {len(pending)} aktif"]
            for r in pending[:5]:
                nf = reminders.next_fire(r)
                when = (nf.strftime("%d.%m %H:%M") if nf else "—")
                lines.append(f"- {r.get('text','')[:60]} → {when}")
    except Exception:
        pass

    # Bugün özel gün mü
    try:
        today = date.today()
        for d in special_days(today.year):
            if d["date"] == today:
                lines += ["", f"🌙 **{d['name']}** — hayırlı olsunlar."]
                break
    except Exception:
        pass

    journal.append("system", "Zincir brifingi ateşlendi")
    return "\n".join(lines)


def _fire_chain_action(rem: dict, sched: dict) -> None:
    """Çok adımlı brifing — tek bildirimde birleşik rapor."""
    try:
        body = _chain_body()
    except Exception:
        body = rem["text"]
    reminders.notify("📊 Haftalık zincir brifingi", body[:1500],
                     kind="reminder")
    _notify.toast("Marjio", "Haftalık brifing hazır")
    journal.append("reminder",
                   f"Zincir brifingi ateşlendi: {rem['text'][:80]}",
                   data={"reminder_id": rem["id"]})


def _fire_agent_action(rem: dict, sched: dict) -> None:
    """Zamanlanmış ajan görevi — metin chat akışından geçirilir,
    sonuç bildirim + toast olarak düşer. Model yüklü değilse kural
    tabanlı yanıt gelir; hata yutulmaz, bildirime yazılır."""
    prompt = sched.get("prompt") or rem["text"]

    def _go():
        try:
            _body = ChatIn(message=f"[Zamanlanmış görev] {prompt}",
                           run_kind="routine")
            res = _persist_chat(_body, _chat_impl(_body))
            reply = (res.get("reply") or "(boş yanıt)")[:800]
            reminders.notify("🤖 Zamanlanmış ajan", reply, kind="agent")
            _notify.toast("Marjio", "Zamanlanmış görev tamamlandı")
            routines.record(rem["id"], True, reply)
            try:
                from marjio.core import character as _ch  # noqa: PLC0415
                _r = _ch.award("routine_ok", 8,
                               label=f"rutin: {prompt[:60]}")
                _ch.achieve("first_routine",
                            label=rem.get("text", "")[:80])
                if _r.get("leveled"):
                    journal.append("system",
                                   f"Karakter seviye attı: {_r['leveled']}",
                                   data={"xp": _r["xp"], "via": "routine"})
            except Exception:  # noqa: BLE001 — XP hatası görevi bozmasın
                pass
            journal.append("reminder",
                           f"Ajan görevi ateşlendi: {prompt[:80]}",
                           data={"reminder_id": rem["id"], "ok": True})
        except Exception as e:
            reminders.notify("🤖 Zamanlanmış ajan", f"Hata: {e}",
                             kind="agent")
            routines.record(rem["id"], False, str(e))
            try:
                from marjio.core import character as _ch  # noqa: PLC0415
                _ch.award("routine_fail", 0, form_delta=-3,
                          label=f"rutin hata: {prompt[:60]}")
            except Exception:  # noqa: BLE001
                pass
            journal.append("reminder",
                           f"Ajan görevi hatası: {prompt[:80]} — {e}",
                           data={"reminder_id": rem["id"], "ok": False})
    jobs.start("agent-task", f"Zamanlanmış ajan: {prompt[:60]}", _go)


def _fire_content_action(rem: dict, sched: dict) -> None:
    """Zamanlanmış içerik üretimi — İçerik Hattı çalışır; politika
    onay gerektiriyorsa taslaklar onay kuyruğuna düşer, gerektirmiyorsa
    doğrudan paylaşılır."""
    topic = str(sched.get("topic") or rem.get("text") or "")
    plats = sched.get("platforms") or ["instagram"]
    with_image = bool(sched.get("with_image"))
    pipe = content_pipeline
    if pipe is None:
        reminders.notify("📰 Zamanlanmış içerik",
                         "İçerik hattı kullanılamıyor.", kind="social")
        return

    def _go():
        try:
            pack = pipe.produce(topic, plats, with_image=with_image)
            drafts = pack.get("drafts") or {}
            if not drafts:
                reminders.notify("📰 Zamanlanmış içerik",
                                 f"Taslak üretilemedi: {topic[:80]}",
                                 kind="social")
                return
            action = Action(type=ActionType.SOCIAL_POST,
                            detail=f"zamanlanmış içerik: {topic[:100]}")
            decision = engine.evaluate(action)
            _journal_decision(action, decision)
            if decision.allowed:
                results = pipe.publish(drafts, approved=True,
                                       draft_id=pack.get("draft_id"))
                ok = sum(1 for r in results.values() if r.ok)
                reminders.notify(
                    "📰 Zamanlanmış içerik",
                    f"{topic[:80]} — {ok}/{len(results)} platforma "
                    "paylaşıldı.", kind="social")
            elif decision.requires_approval:
                with _PENDING_LOCK:
                    _pending_tools.append({
                        "kind": "content_post", "topic": topic,
                        "drafts": drafts,
                        "draft_id": pack.get("draft_id"),
                        "image": pack.get("image"),
                        "_ts": time.time(),
                        "reason": "Zamanlanmış içerik paylaşımı "
                                  "onay gerektirir.",
                        "risk": "yüksek",
                        "rule": str(decision.matched_rule or "")[:120]})
                    _pending_save()
                reminders.notify(
                    "📰 Zamanlanmış içerik",
                    f"Taslaklar hazır: {topic[:80]} — onay bekliyor.",
                    kind="social")
            else:
                reminders.notify(
                    "📰 Zamanlanmış içerik",
                    f"Paylaşım engellendi: {decision.reason}",
                    kind="social")
            journal.append("social",
                           f"Zamanlanmış içerik işlendi: {topic[:80]}",
                           data={"topic": topic, "platforms": plats,
                                 "reminder_id": rem.get("id")})
        except Exception as e:  # noqa: BLE001
            reminders.notify("📰 Zamanlanmış içerik",
                             f"Hata: {e}", kind="social")
            journal.append("social",
                           f"Zamanlanmış içerik hatası: {e}",
                           data={"reminder_id": rem.get("id")})
    jobs.start("content-task",
               f"Zamanlanmış içerik: {topic[:60]}", _go)


_WMO_TR = {0: "açık", 1: "çoğunlukla açık", 2: "parçalı bulutlu",
           3: "kapalı", 45: "sisli", 48: "kırağılı sis",
           51: "hafif çisenti", 53: "çisenti", 55: "yoğun çisenti",
           61: "hafif yağmurlu", 63: "yağmurlu", 65: "şiddetli yağmur",
           71: "hafif karlı", 73: "karlı", 75: "yoğun karlı",
           80: "hafif sağanak", 81: "sağanak", 82: "şiddetli sağanak",
           95: "gök gürültülü", 96: "dolu sağanaklı",
           99: "şiddetli dolu sağanaklı"}


def _research_query(message: str) -> str | None:
    """Faz 18 — 'araştır X' tarzı istekleri yakalar.

    Dönen değer konu metni (rapor/etiket için); None → normal sohbet.
    'incele' dosya bağlamında rule_intent tarafından zaten yakalanır,
    buraya ancak niyet belirsizse düşer.
    """
    import unicodedata
    low = "".join(c for c in unicodedata.normalize("NFKD", message.lower())
                  if not unicodedata.combining(c)).strip()
    low = low.replace("ı", "i")
    if low.startswith(("/arastir ", "/arastirma ", "/research ",
                       "/araştır ", "/araştırma ")):
        return low.split(None, 1)[-1][:120]
    # 'araştır' komut biçimi: "X'i araştır", "X hakkında araştır"
    if re.search(r"(arastir\w*|arastirma|literatur|kaynak ara|"
                 r"karsilastir|incele\b|hakkinda)", low):
        # soru/olgu kısaltmaları hariç — 'incele' tek başına dosya
        # niyeti olabilir ama o yol zaten rule_intent'te kesilir
        return message.strip()[:120]
    return None


_WEATHER_CACHE: dict = {"ts": 0.0, "text": ""}
_WEATHER_TTL = 1800  # 30 dk


def _weather_now() -> str:
    """Open-Meteo (anahtarsız) ile takvim.weather_city şehrinin
    güncel havasını Türkçe özetler. Sonuç 30 dk önbelleklenir —
    proaktif bağlam her sohbet turunda çağrılabilir."""
    import urllib.parse
    import urllib.request
    city = str(settings.get("takvim", "weather_city", "") or "").strip()
    if not city:
        return "(hava durumu için Ayarlar → Takvim → Şehir girin)"
    if time.time() - _WEATHER_CACHE["ts"] < _WEATHER_TTL \
            and _WEATHER_CACHE.get("city") == city:
        return _WEATHER_CACHE["text"]
    geo = "https://geocoding-api.open-meteo.com/v1/search?" + \
        urllib.parse.urlencode({"name": city, "count": 1,
                                "language": "tr", "format": "json"})
    with urllib.request.urlopen(geo, timeout=10) as r:
        g = json.loads(r.read())
    res = (g.get("results") or [])
    if not res:
        out = f"(şehir bulunamadı: {city})"
        _WEATHER_CACHE.update(ts=time.time(), text=out, city=city)
        return out
    lat, lon = res[0]["latitude"], res[0]["longitude"]
    fc = "https://api.open-meteo.com/v1/forecast?" + \
        urllib.parse.urlencode({"latitude": lat, "longitude": lon,
                                "current": "temperature_2m,"
                                "apparent_temperature,weather_code,"
                                "wind_speed_10m",
                                "timezone": "auto"})
    with urllib.request.urlopen(fc, timeout=10) as r:
        cur = json.loads(r.read()).get("current", {})
    desc = _WMO_TR.get(int(cur.get("weather_code", -1)), "bilinmiyor")
    out = (f"🌡 {cur.get('temperature_2m')}°C (hissedilen "
           f"{cur.get('apparent_temperature')}°C), {desc}, "
           f"rüzgar {cur.get('wind_speed_10m')} km/sa — {city}")
    _WEATHER_CACHE.update(ts=time.time(), text=out, city=city)
    return out


def _scan_watch_code_files(ev: dict) -> None:
    """Watchfolder'da yeni görülen kod dosyalarını karantina taramasından
    geçirir — bulgu varsa bildirim + journal (dosya OTOMATİK karantinaya
    ALINMAZ, sadece uyarılır; sessizce dosya taşımak veri kaybı riski)."""
    from marjio.core import quarantine as _quar_mod
    flagged = []
    for f in (ev.get("files") or [])[:10]:
        p = Path(f.get("path", ""))
        try:
            findings = _quar_mod._scan(p)
        except Exception:
            continue
        if findings:
            flagged.append((p.name, len(findings)))
    if not flagged:
        return
    names = ", ".join(f"{n} ({c} bulgu)" for n, c in flagged[:5])
    reminders.notify(
        "🛡 Watch: şüpheli kod deseni",
        f"{ev.get('path')}: {names} — karantinayı gözden geçirin.",
        kind="security")
    journal.append("security",
                   f"Watch taraması bulgu: {names} @ {ev.get('path')}",
                   data={"watch_id": ev.get("watch_id"),
                         "flagged": flagged})


def _fire_reminder(rem: dict) -> None:
    """Vadesi gelen hatırlatıcıyı ateşler: bildirim + toast + journal."""
    sched = rem.get("schedule") or {}
    if sched.get("action") == "agent":
        _fire_agent_action(rem, sched)
        reminders.mark_fired(rem["id"])
        return
    if sched.get("action") == "video":
        _fire_video_action(rem, sched)
        reminders.mark_fired(rem["id"])
        return
    if sched.get("action") == "chain":
        _fire_chain_action(rem, sched)
        reminders.mark_fired(rem["id"])
        return
    if sched.get("action") == "content":
        _fire_content_action(rem, sched)
        reminders.mark_fired(rem["id"])
        return
    if sched.get("weather"):
        try:
            w = _weather_now()
            body = (rem["text"] + "\n\n" + w) if w else rem["text"]
        except Exception:
            body = rem["text"]
        title = "🌦 " + (sched.get("label") or rem["text"][:60])
    elif sched.get("briefing") or sched.get("type") == "briefing":
        try:
            body = _brief_reply().get("reply", rem["text"])[:800]
            title = "☀️ Günlük Brifing"
        except Exception:
            body, title = rem["text"], "⏰ Hatırlatma"
        # sesli brifing — arka planda TTS + oynatma
        threading.Thread(target=_voice_brief, args=(body,),
                         daemon=True).start()
    else:
        label = sched.get("label") or rem["text"][:60]
        title = f"⏰ {label}"
        body = rem["text"]
    reminders.notify(title, body, kind="reminder")
    journal.append("reminder", f"Hatırlatma ateşlendi: {rem['text'][:100]}",
                   data={"reminder_id": rem["id"]})
    reminders.mark_fired(rem["id"])
    _reminder_sound(rem)


def _voice_quiet_now(lt: time.struct_time | None = None) -> bool:
    """`media.voice_quiet` 'SS:DD-SS:DD' aralığına göre sessiz mi?"""
    spec = str(settings.get("media", "voice_quiet", "") or "").strip()
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$", spec)
    if not m:
        return False
    h1, m1, h2, m2 = (int(g) for g in m.groups())
    now = lt or time.localtime()
    cur, a, b = now.tm_hour * 60 + now.tm_min, h1 * 60 + m1, h2 * 60 + m2
    return a <= cur <= b if a <= b else (cur >= a or cur <= b)


def _video_done_hook(job: dict) -> None:
    """Medya işi bitince: hafıza kaydı + bildirim + toast
    (media.on_job_done). Türüne göre ikon/etiket değişir."""
    jid = job.get("id", "?")
    ok = job.get("status") == "done"
    out = job.get("out") or (job.get("result") or {}).get("out", "")
    kind = job.get("kind") or "video"
    label = "🎬 Video" if kind == "video" else "🖼 Görsel"
    # üretim hafızası — parametreler + süre (öneri motoru okur)
    try:
        from marjio.core import media_janitor as _mj  # noqa: PLC0415
        _mj.record(job)
    except Exception:  # noqa: BLE001
        pass
    if ok:
        reminders.notify(f"{label} hazır",
                         f"İş {jid} tamamlandı. Çıktı: {out}",
                         kind="media")
        # sesli anons — TTS çalışıyorsa, sessiz saatlerde değilse
        try:
            if settings.get("media", "voice_notify", False) \
                    and not _voice_quiet_now():
                threading.Thread(
                    target=_voice_brief,
                    args=(f"{label.lower()} hazır",),
                    daemon=True, name="media-voice").start()
        except Exception:  # noqa: BLE001
            pass
    else:
        err = (job.get("result") or {}).get("error", "bilinmeyen")
        reminders.notify(f"{label} başarısız",
                         f"İş {jid}: {err}", kind="media")
    journal.append("media",
                   f"{label} işi bitti ({job.get('status')}): {jid}",
                   data={"job_id": jid, "ok": ok, "kind": kind})


media.on_job_done = _video_done_hook


def _reminder_loop() -> None:
    """30 sn'de bir vadesi gelen hatırlatıcıları + sıcak klasörleri tarar."""
    while True:
        try:
            for rem in reminders.due():
                _fire_reminder(rem)
        except Exception:
            pass
        try:
            for ev in _watchfolders.scan():
                names = ", ".join(Path(f["path"]).name
                                  for f in ev["files"][:5])
                more = f" +{ev['count'] - 5} daha" \
                    if ev["count"] > 5 else ""
                reminders.notify(
                    "📁 Sıcak klasör",
                    f"{ev['path']} içinde {ev['count']} değişiklik: "
                    f"{names}{more}", kind="watch")
                journal.append("system",
                               f"Watch folder: {ev['count']} dosya — "
                               f"{ev['path']}",
                               data={"watch_id": ev["watch_id"],
                                     "count": ev["count"]})
                _scan_watch_code_files(ev)
        except Exception:
            pass
        try:
            _loadwatch.update()
        except Exception:
            pass
        try:
            _eval_condition_rules()
        except Exception:
            pass
        try:
            _apply_timed_modes()
        except Exception:
            pass
        try:
            _apply_focus_hours()
        except Exception:
            pass
        try:
            _maybe_auto_backup()
        except Exception:
            pass
        try:
            _maybe_checkpoint_reminder()
        except Exception:
            pass
        try:
            _maybe_self_improve()
        except Exception:
            pass
        try:
            _maybe_morning_brief()
        except Exception:
            pass
        try:
            _maybe_nightly_routine()
        except Exception:
            pass
        try:
            _night_shift()
        except Exception:
            pass
        try:
            from marjio.core import dod as _dod  # noqa: PLC0415
            _dod.tick()
        except Exception:
            pass
        time.sleep(30)


_CONDITION_STATE: dict[str, bool] = {}
_CONDITION_LAST: dict[str, float] = {}   # key → son tetiklenme ts


def _condition_key(i: int, rule: dict) -> str:
    try:
        target = float(rule.get("deger"))
    except (TypeError, ValueError):
        target = rule.get("deger")
    return (f"{i}:{rule.get('metrik')}:{str(rule.get('op') or '>')}:{target}")


def _rule_metric_value(metric: str, snap: dict) -> float | None:
    """telemetry snapshot'tan kural metriğini çıkarır."""
    g = snap.get("gpu") or {}
    r = snap.get("ram") or {}
    m = {
        "gpu_util": g.get("gpu_util_pct"),
        "gpu_temp": g.get("gpu_temp_c"),
        "vram_used_gb": (g.get("vram_used_mb") or 0) / 1024
                        if g.get("vram_used_mb") is not None else None,
        "vram_used_pct": g.get("vram_used_pct"),
        "ram_used_pct": r.get("used_pct"),
        "ram_free_gb": r.get("free_gb"),
    }
    if metric == "disk_free_gb":
        try:
            import shutil as _sh
            # DATA AppObjectProxy — str() repr verir; "/" gerçek
            # Path üretir, .parent ile DATA'nın kendisine dönülür
            return _sh.disk_usage(str((DATA / "_").parent)).free \
                / 1024**3
        except Exception:  # noqa: BLE001
            return None
    try:
        return float(m.get(metric)) if m.get(metric) is not None else None
    except (TypeError, ValueError):
        return None


def _eval_condition_rules() -> None:
    """Ayarlardaki koşul kurallarını telemetriye karşı değerlendirir.

    Her kural {metrik, op, deger, mesaj}; sadece false→true geçişinde
    bildirim gönderir (spam önleme).
    """
    rules = settings.get("kosullar", "rules", []) or []
    if not rules:
        _CONDITION_STATE.clear()
        _CONDITION_LAST.clear()
        return
    from marjio.core.telemetry import snapshot as _snap
    st = llm.status()
    snap = _snap(llm.base_url if st.get("reachable") else None, st)
    seen: set[str] = set()
    for i, rule in enumerate(rules):
        if not isinstance(rule, dict):
            continue
        key = _condition_key(i, rule)
        seen.add(key)
        if rule.get("enabled") is False:
            # Duraklatılan kural: durum sıfırlanır ki yeniden
            # etkinleşince eşik hâlâ aşılıyorsa tekrar bildirsin.
            _CONDITION_STATE[key] = False
            continue
        val = _rule_metric_value(str(rule.get("metrik") or ""), snap)
        if val is None:
            continue
        try:
            target = float(rule.get("deger"))
        except (TypeError, ValueError):
            continue
        op = str(rule.get("op") or ">")
        hit = {">": val > target, ">=": val >= target,
               "<": val < target, "<=": val <= target,
               "==": val == target}.get(op, val > target)
        was = _CONDITION_STATE.get(key, False)
        if hit and not was:
            msg = str(rule.get("mesaj") or
                      f"{rule.get('metrik')} {op} {target} (şu an {val:g})")
            # bildir:false — kural tetiklenir/journal'a düşer ama
            # bildirim akışını şişirmez (gürültülü metrikler için)
            if rule.get("bildir", True):
                reminders.notify("⚙️ Koşul", msg, kind="condition")
            journal.append("system", f"Condition: {msg}",
                           data={"rule": rule})
            _CONDITION_LAST[key] = time.time()
        _CONDITION_STATE[key] = hit
    # Kural listesi değiştiyse (silme/sıra) bayat anahtarları temizle
    for k in [k for k in _CONDITION_STATE if k not in seen]:
        _CONDITION_STATE.pop(k, None)
        _CONDITION_LAST.pop(k, None)


def conditions_status() -> dict:
    """Koşul kuralları + güncel metrik değeri + tetik durumu —
    Canlı Durum panelindeki kontrol merkezi beslemesi."""
    rules = settings.get("kosullar", "rules", []) or []
    snap: dict = {}
    if rules:
        try:
            from marjio.core.telemetry import snapshot as _snap
            st = llm.status()
            snap = _snap(llm.base_url if st.get("reachable") else None, st)
        except Exception:
            snap = {}
    items = []
    for i, rule in enumerate(rules):
        if not isinstance(rule, dict):
            continue
        metric = str(rule.get("metrik") or "")
        op = str(rule.get("op") or ">")
        try:
            target = float(rule.get("deger"))
        except (TypeError, ValueError):
            target = None
        val = _rule_metric_value(metric, snap) if snap else None
        hit = False
        if val is not None and target is not None:
            hit = {">": val > target, ">=": val >= target,
                   "<": val < target, "<=": val <= target,
                   "==": val == target}.get(op, val > target)
        items.append({
            "i": i, "metrik": metric, "op": op,
            "deger": rule.get("deger"),
            "mesaj": rule.get("mesaj") or "",
            "enabled": rule.get("enabled") is not False,
            "value": val, "hit": hit,
            "last_fire": _CONDITION_LAST.get(_condition_key(i, rule))})
    return {"rules": rules, "items": items}


def _hm_window(spec: str, lt=None) -> bool:
    """'SS:DD-SS:DD' aralığında mıyız — gece yarısı geçişi dahil
    (media.voice_quiet ile aynı biçim)."""
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$",
                 spec or "")
    if not m:
        return False
    h1, m1, h2, m2 = (int(g) for g in m.groups())
    now = lt or time.localtime()
    cur, a, b = now.tm_hour * 60 + now.tm_min, h1 * 60 + m1, h2 * 60 + m2
    return a <= cur <= b if a <= b else (cur >= a or cur <= b)


_TIMED_STATE: dict[str, Any] = {"active": None, "prev": None}
_TIMED_MODES = ("yasak", "kisitli", "serbest")


def _apply_timed_modes() -> None:
    """system.timed_modes — zamanlanmış mod pencereleri.

    Her kural {"start":"HH:MM","end":"HH:MM","mode":"serbest"}.
    Pencere içinde mod geçici değişir; tüm pencereler kapandığında
    pencere öncesi moda dönülür. Kullanıcı pencere içinde modu
    elle değiştirirse sonraki tik mevcut pencere modunu tekrar
    dayatmaz (active işareti aynı kalır).
    """
    rules = settings.get("system", "timed_modes", []) or []
    want = None
    for r in rules:
        if not isinstance(r, dict):
            continue
        mode = str(r.get("mode") or "")
        if mode not in _TIMED_MODES:
            continue
        spec = f"{r.get('start') or ''}-{r.get('end') or ''}"
        if _hm_window(spec):
            want = mode
            break
    if want and _TIMED_STATE["active"] != want:
        if _TIMED_STATE["active"] is None:
            cur = engine.mode
            _TIMED_STATE["prev"] = (cur.value if hasattr(cur, "value")
                                    else str(cur))
        try:
            engine.set_mode(_mode_enum(want))
            _TIMED_STATE["active"] = want
            journal.append("system",
                           f"Zamanlanmış mod: {want} "
                           f"({want} penceresi aktif)")
            reminders.notify("⏰ Zamanlanmış mod",
                             f"Mod '{want}' olarak değiştirildi — "
                             "pencere bitince geri döner.",
                             kind="system")
        except Exception:  # noqa: BLE001
            pass
    elif not want and _TIMED_STATE["active"]:
        prev = _TIMED_STATE.get("prev") or "kisitli"
        try:
            engine.set_mode(_mode_enum(prev))
        except Exception:  # noqa: BLE001
            pass
        journal.append("system",
                       f"Zamanlanmış mod penceresi kapandı — "
                       f"'{prev}' moduna dönüldü")
        _TIMED_STATE["active"] = None
        _TIMED_STATE["prev"] = None


_FOCUS_STATE = {"on": False}


def _apply_focus_hours() -> None:
    """policy.focus_hours — odak saati katmanı.

    Aralıkta ayar bayraklarından bağımsız tüm onay-kapılı işlem
    türleri onay ister; bitince policy ayarları yeniden uygulanır.
    """
    spec = str(settings.get("policy", "focus_hours", "") or "").strip()
    on = _hm_window(spec) if spec else False
    if on == _FOCUS_STATE["on"]:
        return
    _FOCUS_STATE["on"] = on
    try:
        from marjio.server import modelops as _mo  # noqa: PLC0415
        if on:
            engine.set_approval_overrides(
                {t: True for t in _mo._APPROVAL_KEYS.values()})
            journal.append("system",
                           "Odak modu başladı — tüm yazma/silme/"
                           "komut işlemleri onay ister")
            reminders.notify(
                "🎯 Odak modu",
                "Çalışma saatleri: onay gerektiren işlemler "
                "geçici olarak sıkılaştırıldı.", kind="system")
        else:
            _mo._apply_settings("policy", settings.stored("policy"))
            journal.append("system",
                           "Odak modu bitti — onay ayarları "
                           "normale döndü")
    except Exception:  # noqa: BLE001
        pass


def _maybe_auto_backup() -> None:
    """system.backup_interval_days > 0 ise periyodik data/ yedeği."""
    days = int(settings.get("system", "backup_interval_days", 0) or 0)
    if days <= 0:
        return
    from marjio.server.routes import admin as _adm  # noqa: PLC0415
    _adm._backup_dir().mkdir(parents=True, exist_ok=True)
    zips = list(_adm._backup_dir().glob("*.zip"))
    newest = max((f.stat().st_mtime for f in zips), default=0)
    if time.time() - newest < days * 86400:
        return
    res = _adm._backup_zip(_adm._backup_dir() /
                           f"auto-{time.strftime('%Y%m%d-%H%M%S')}.zip")
    journal.append("system", f"Otomatik yedek: {res['file']}",
                   data={"files": res["files"]})
    reminders.notify("💾 Yedek", f"Otomatik yedek alındı: "
                     f"{res['file']} ({res['files']} dosya)",
                     kind="backup")


def _daily_claim(key: str) -> bool:
    """Kalıcı 'günde bir kez' hakkı — app.py'deki proaktif bildirimler
    için. Eskiden bellek içi tarih karşılaştırması kullanılıyordu:
    her restart'ta sıfırlanıyor ve checkpoint bildiriminde görev
    listesi geçici boşalınca tekrar tetikleniyordu (10-20 dk'da bir
    toast spam'i). Bayrak artık data/daily_notify.json'da saklanır;
    dosya yazılamazsa süreç içi önbellek yine de tekrarları önler."""
    today = date.today().isoformat()
    if _DAILY_NOTIFY_MEM.get(key) == today:
        return False
    try:
        state = json.loads(_DAILY_NOTIFY_FILE.read_text(
            encoding="utf-8"))
        if not isinstance(state, dict):
            state = {}
    except Exception:
        state = {}
    if state.get(key) == today:
        _DAILY_NOTIFY_MEM[key] = today
        return False
    state[key] = today
    _DAILY_NOTIFY_MEM[key] = today
    try:
        _DAILY_NOTIFY_FILE.write_text(json.dumps(state),
                                      encoding="utf-8")
    except OSError:
        pass
    return True


def _maybe_checkpoint_reminder() -> None:
    """Günde bir kez yarım kalan checkpoint görevlerini hatırlatır."""
    tasks = _unfinished_checkpoints(3)
    if not tasks:
        return
    if not _daily_claim("checkpoint"):
        return
    body = ("Şu görevler yarım kalmış: " + " · ".join(tasks)
            + " — sohbette 'devam et' yazınca sürdürülebilir.")
    reminders.notify("⏸ Yarım kalan görev", body, kind="checkpoint")
    _notify.toast("Marjio", body[:140])
    journal.append("system", "Checkpoint hatırlatması gönderildi",
                   data={"tasks": tasks})

# Hata imzası → somut öneri eşlemesi (deterministik, model çağrısız)
_SELFIMPROVE_HINTS = (
    (("zaman aşımı", "timeout", "timed out"),
     "uzun süren işlemler timeout'a takılıyor — komutu parçala veya "
     "timeout ayarını gözden geçir"),
    (("reddedildi", "politika", "onay gerekli"),
     "sık politika reddi — mod/izin ayarlarını veya onay kurallarını "
     "gözden geçir"),
    (("bulunamadı", "not found", "no such file"),
     "sık dosya-bulunamama — önce search_files/list_dir ile doğrula"),
    (("bağlantı", "ulaşılamıyor", "connection"),
     "ağ/servis erişim sorunları — ilgili servisin çalıştığını kontrol "
     "et"),
)


def _self_improve_scan() -> list[str]:
    """Son 24 saatin journal'ından tekrarlayan hata kalıplarını bulur
    ve eşleşen somut önerileri döndürür."""
    day_ago = time.time() - 86400
    counts: dict[str, int] = {}
    try:
        for e in journal.tail(4000):
            if e.get("ts", 0) < day_ago:
                continue
            if e.get("kind") not in ("tool", "approval", "system"):
                continue
            s = str(e.get("summary", "")).lower()
            # genel hata imzası yoksa da hint kalıpları yakalar
            if not any(k in s for k in
                       ("hata", "başarısız", "error", "failed",
                        "timeout", "aşım", "reddedil", "bulunamadı",
                        "yok", "fail", "cannot", "can't")):
                continue
            for keys, hint in _SELFIMPROVE_HINTS:
                if any(k in s for k in keys):
                    counts[hint] = counts.get(hint, 0) + 1
                    break
    except Exception:
        return []
    return [f"• {hint} ({c}×)" for hint, c in
            sorted(counts.items(), key=lambda x: -x[1]) if c >= 2][:3]


def _maybe_self_improve() -> None:
    """Günde bir kez tekrarlayan hataları analiz edip ÖNERİ bildirimi
    gönderir. Kural: asla otomatik uygulama — sadece öneri.
    Hak günde bir kez claim edilir: öneri bulunamasa bile journal
    taraması günde bir kezle sınırlıdır (eskiden 30 sn'de bir
    taranıyordu)."""
    if not _daily_claim("self_improve"):
        return
    suggestions = _self_improve_scan()
    if not suggestions:
        return
    body = ("Son 24 saatte tekrarlayan sorunlar tespit edildi:\n"
            + "\n".join(suggestions)
            + "\n\nBunlar öneridir — uygulanması için onayınız gerekir.")
    try:
        from marjio.core import character as _ch  # noqa: PLC0415
        if int(_ch.level_info().get("level_idx") or 0) >= 4:
            body += ("\n\n💡 Efsane yeteneği: `/iyilestir` yazarsanız "
                     "bu kalıpları izole worktree'de ajan görevine "
                     "dönüştürüp düzeltmeyi denerim.")
    except Exception:  # noqa: BLE001
        pass
    reminders.notify("🔧 Self-improve önerisi", body, kind="system")
    _notify.toast("Marjio", body[:140])
    journal.append("system", "Self-improve önerisi üretildi",
                   data={"suggestions": suggestions})


def _maybe_morning_brief(hour: int | None = None) -> None:
    """Günde bir kez sabah brifingi — proaktif bağlam + yarım kalan
    işler tek bildirimde. 07:00–12:00 penceresinde ilk tick'te ateşler;
    pencere kaçarsa o gün brifing yok (gece yarısı 'günaydın' demez)."""
    if hour is None:
        hour = time.localtime().tm_hour
    if not (7 <= hour < 12):
        return
    if not _daily_claim("morning_brief"):
        return
    lines: list[str] = []
    try:
        if callable(_proactive_context):
            lines = [str(i.get("text") if isinstance(i, dict) else i)
                     for i in (_proactive_context() or [])][:6]
    except Exception:  # noqa: BLE001
        lines = []
    # Gece bakımı özeti — aynı gün 02-05 arası yazıldıysa öne al
    try:
        dg = json.loads((DATA / "nightly_digest.json").read_text(
            encoding="utf-8"))
        if dg.get("date") == date.today().isoformat():
            lines = [str(l) for l in (dg.get("lines") or [])][:4] + lines
    except Exception:  # noqa: BLE001
        pass
    # Son kıyaslama özeti — gece/az önce koşulduysa en hızlısı
    try:
        lb = json.loads((DATA / "last_bench.json")
                        .read_text(encoding="utf-8"))
        if time.time() - float(lb.get("ts") or 0) < 20 * 3600:
            res = [r for r in (lb.get("results") or [])
                   if r.get("ok") and r.get("tok_s")]
            if res:
                best = max(res, key=lambda r: r["tok_s"])
                lines.append(
                    f"⚖ Son kıyaslama: en hızlı "
                    f"{best.get('name') or best.get('id')} — "
                    f"{best['tok_s']} tok/s")
    except Exception:  # noqa: BLE001
        pass
    # Gece vardiyası sonuçları — son ~20 saatin satırları
    try:
        npath = DATA / "night_shift.jsonl"
        if npath.exists():
            cutoff = time.time() - 20 * 3600
            rows = []
            for ln in npath.read_text(encoding="utf-8").splitlines()[-50:]:
                try:
                    r = json.loads(ln)
                except Exception:  # noqa: BLE001
                    continue
                if float(r.get("ts") or 0) >= cutoff:
                    rows.append(str(r.get("line") or ""))
            lines = rows[:3] + lines
    except Exception:  # noqa: BLE001
        pass
    try:
        n_int = sum(1 for j in jobs.list_jobs(limit=50)
                    if j.get("status") == "interrupted")
        if n_int:
            lines.append(f"⏸ {n_int} arka plan işi yarıda kaldı")
    except Exception:  # noqa: BLE001
        pass
    # Son 24s bildirim özeti — "dün gece ne oldu" tek satırda
    try:
        day_ago = time.time() - 86400
        kinds: dict[str, int] = {}
        n_all = 0
        for n in reminders.notifications(limit=300):
            if float(n.get("ts") or 0) < day_ago:
                break
            k = str(n.get("kind") or "info")
            kinds[k] = kinds.get(k, 0) + 1
            n_all += 1
        if n_all:
            top = " ".join(f"{k}×{c}" for k, c in
                           sorted(kinds.items(),
                                  key=lambda x: -x[1])[:4])
            lines.append(f"📬 Son 24s: {n_all} bildirim ({top})")
    except Exception:  # noqa: BLE001
        pass
    if not lines:
        return
    body = "Günaydın — bugünün özeti:\n" + \
        "\n".join(f"• {l}" for l in lines)
    reminders.notify("☀️ Günaydın", body, kind="briefing")
    _brief_card(lines)
    journal.append("system", "Sabah brifingi gönderildi",
                   data={"lines": lines})


def _brief_card(lines: list[str]) -> None:
    """Sabah brifingini 'Günaydın brifingleri' konuşmasında kalıcı
    karta çevirir — bildirim geçse bile Sohbetler'de durur."""
    try:
        title = "☀️ Günaydın brifingleri"
        cid = next((c.get("id") for c in conversations.list()
                    if c.get("title") == title), None)
        if not cid:
            cid = (conversations.create(title) or {}).get("id")
        if cid:
            conversations.append(
                cid, "assistant",
                time.strftime("%d %b %Y") + "\n" + "\n".join(
                    f"• {l}" for l in lines),
                meta={"briefing": True})
    except Exception:  # noqa: BLE001 — kart opsiyonel
        pass


def _maybe_nightly_routine(hour: int | None = None) -> None:
    """Gece bakımı — 02:00–05:00 ilk tick'te günde bir kez:

    GPU örnek geçmişini budar, 7 günlük doygunluk + sık tetiklenen
    koşullar + yarım işleri `data/nightly_digest.json`'a yazar;
    sabah brifingi bu dosyayı okur. Öneri üretir, uygulamaz."""
    if hour is None:
        hour = time.localtime().tm_hour
    if not (2 <= hour < 5):
        return
    if not _daily_claim("nightly"):
        return
    lines: list[str] = []
    # GPU doygunluğu — kalıcı 7 günlük örnekler (loadwatch yazar)
    try:
        from marjio.core import loadwatch as _lw  # noqa: PLC0415
        _lw.prune_history(7)
        st = _lw.hot_stats(7)
        if st["samples"] >= 100 and st["hot_days"] >= 2 and \
                st["hot"] / st["samples"] >= 0.15:
            pct = round(100 * st["hot"] / st["samples"])
            lines.append(
                f"GPU son 7 günde sık doygundu ({st['hot_days']} gün, "
                f"örneklerin %{pct}'i ≥%85) — `gpu_util > 85` koşul "
                "kuralı ekleyeyim mi?")
    except Exception:  # noqa: BLE001
        pass
    # Sık tetiklenen koşullar — journal'daki Condition: kayıtları
    try:
        week_ago = time.time() - 7 * 86400
        fires: dict[str, int] = {}
        for e in journal.tail(8000):
            if float(e.get("ts") or 0) < week_ago:
                continue
            if e.get("kind") != "system":
                continue
            s = str(e.get("summary") or "")
            if s.startswith("Condition:"):
                key = s[10:70]
                fires[key] = fires.get(key, 0) + 1
        for msg, n in sorted(fires.items(), key=lambda x: -x[1]):
            if n >= 3:
                lines.append(
                    f"Koşul '{msg[:60]}' son 7 günde {n} kez "
                    "tetiklendi — eşiği gevşetmek ister misin?")
                break
    except Exception:  # noqa: BLE001
        pass
    # Yarım kalan arka plan işleri
    try:
        n_int = sum(1 for j in jobs.list_jobs(limit=50)
                    if j.get("status") == "interrupted")
        if n_int:
            lines.append(f"{n_int} arka plan işi yarıda kaldı")
    except Exception:  # noqa: BLE001
        pass
    # Haftalık özet — Pazar gecesi digest'e son 7 günün bilançosu
    try:
        if date.today().weekday() == 6:
            wk = _weekly_rollup()
            if wk:
                lines.append("Geçen hafta: " + wk)
    except Exception:  # noqa: BLE001
        pass
    # Bekleyen onaylar + yarım görevler — brifingin haber vereceği yük
    try:
        n_appr = len(_pending_tools)
        if n_appr:
            lines.append(f"{n_appr} onay bekliyor")
    except Exception:  # noqa: BLE001
        pass
    try:
        tasks = _unfinished_checkpoints(3)
        if tasks:
            lines.append("Yarım görevler: " + "; ".join(
                str(t)[:40] for t in tasks[:2]))
    except Exception:  # noqa: BLE001
        pass
    if not lines:
        return
    try:
        (DATA / "nightly_digest.json").write_text(json.dumps(
            {"date": date.today().isoformat(), "lines": lines},
            ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    journal.append("system", "Gece bakımı tamamlandı",
                   data={"lines": lines})


def _weekly_rollup() -> str:
    """Son 7 günün journal bilançosu — Pazar gece digest satırı."""
    week_ago = time.time() - 7 * 86400
    total = errs = unhealthy = 0
    for e in journal.tail(8000):
        if float(e.get("ts") or 0) < week_ago:
            continue
        total += 1
        if e.get("kind") == "health":
            unhealthy += 1
            continue
        s = str(e.get("summary") or "").lower()
        if any(k in s for k in ("hata", "error", "failed",
                                "başarısız", "exception")):
            errs += 1
    if not total:
        return ""
    return (f"{total} kayıt · ~{errs} hata sinyali · "
            f"{unhealthy} sağlıksız tur")


def _night_log(line: str) -> None:
    """Gece vardiyası sonuç satırını sabah brifingi için jsonl'e ekler."""
    try:
        with (DATA / "night_shift.jsonl").open("a",
                                               encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "line": line},
                               ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass


def _night_shift(hour: int | None = None) -> None:
    """Gece vardiyası — 02:00–05:00 ilk tick'te günde bir kez:

    Ayar-kapılı ağır işler (bench tazeleme + bellek konsolidasyonu)
    daemon thread'lerde çalışır; scheduler tick'i bloklamaz.
    Sonuçlar journal'a düşer, sabah brifinginden görünür."""
    if hour is None:
        hour = time.localtime().tm_hour
    if not (2 <= hour < 5):
        return
    if not _daily_claim("night_shift"):
        return
    # 1) Bench tazeleme — aralık GPU sakinliğine uyarlanır
    #    (sakinse 2 gün, doygunsa 14 gün); Pazar tüm aktif
    #    modellere genişler (haftalık tam tarama)
    try:
        if settings.get("night", "bench_refresh", True):
            lb_ts = 0.0
            try:
                lb = json.loads((DATA / "last_bench.json")
                                .read_text(encoding="utf-8"))
                lb_ts = float(lb.get("ts") or 0)
            except Exception:  # noqa: BLE001
                pass
            try:
                from marjio.core import loadwatch as _lw  # noqa: PLC0415
                _hs = _lw.hot_stats(7)
                _ratio = (_hs["hot"] / _hs["samples"]
                          if _hs["samples"] else 0.0)
                interval = (2 if _hs["samples"] >= 100
                            and _ratio < 0.05
                            else 14 if _ratio > 0.20 else 7)
            except Exception:  # noqa: BLE001
                interval = 7
            busy = any(j.get("status") == "running"
                       for j in jobs.list_jobs(limit=50))
            if not busy and time.time() - lb_ts > interval * 86400:
                recs = [m for m in models.all(enabled_only=True)
                        if getattr(m, "backend", "gguf") == "gguf"]
                cap = 4 if date.today().weekday() == 6 else 2
                ids = [str(m.id) for m in recs[:cap]]
                if len(ids) >= 2:
                    def _bench_bg() -> None:
                        try:
                            from marjio.server.routes.models import (
                                _bench_run)  # noqa: PLC0415
                            res = _bench_run(ids, 64)
                            ok = sum(1 for r in res if r.get("ok"))
                            journal.append(
                                "model",
                                f"Gece kıyaslaması: {ok}/{len(res)} "
                                "model başarılı", data={"ids": ids})
                        except Exception as e:  # noqa: BLE001
                            journal.append(
                                "system",
                                f"Gece kıyaslaması hata: {e}")
                    threading.Thread(target=_bench_bg, daemon=True,
                                     name="night-bench").start()
                    journal.append("model",
                                   "Gece kıyaslaması kuyruğa alındı",
                                   data={"models": ids})
    except Exception:  # noqa: BLE001
        pass
    # 2) Bellek konsolidasyonu — budama + birleştirme
    try:
        if settings.get("night", "memory_consolidate", True):
            def _cons_bg() -> None:
                try:
                    from marjio.core.memory_consolidation import (
                        MemoryConsolidator,  # noqa: PLC0415
                        default_embed_fn)
                    st = MemoryConsolidator(memory).consolidate(
                        embed_fn=default_embed_fn(), journal=True)
                    journal.append("system",
                                   "Gece bellek konsolidasyonu",
                                   data={"stats": st})
                except Exception as e:  # noqa: BLE001
                    journal.append("system",
                                   f"Gece konsolidasyon hata: {e}")
            threading.Thread(target=_cons_bg, daemon=True,
                             name="night-cons").start()
    except Exception:  # noqa: BLE001
        pass
    # 3) Onarım kuyruğu — kullanıcı onaylı bekleyen görevlerden
    #    günde en fazla 1 tanesi ajan turuna döner
    try:
        if settings.get("night", "repair_queue", True):
            from marjio.core.repair_queue import (  # noqa: PLC0415
                repair_queue as _rq)
            item = _rq.next_pending()
            if item:
                def _repair_bg(it: dict = item) -> None:
                    try:
                        body = ChatIn(message=it["prompt"],
                                      run_kind="routine")
                        out = _chat_impl(body)
                        ok = True
                        note = str(out.get("reply") or "")[:200]
                    except Exception as e:  # noqa: BLE001
                        ok, note = False, str(e)[:200]
                    _rq.finish(it["id"], ok, note)
                    _night_log(
                        "Gece onarımı "
                        + ("tamamlandı" if ok else "başarısız")
                        + f": {it['prompt'][:60]}")
                    reminders.notify(
                        "🌙 Gece onarımı",
                        f"{'✓' if ok else '✗'} "
                        f"{it['prompt'][:80]}\n{note[:300]}",
                        kind="agent")
                    journal.append(
                        "system",
                        "Gece onarımı "
                        + ("tamamlandı" if ok else "başarısız"),
                        data={"queue_id": it["id"], "ok": ok})
                threading.Thread(target=_repair_bg, daemon=True,
                                 name="night-repair").start()
                _night_log("Onarım kuyruğundan görev alındı: "
                           + item["prompt"][:60])
    except Exception:  # noqa: BLE001
        pass
    # 4) Medya arşivleme — eski çıktılar _arsiv/ altına taşınır
    #    (silme yok); ComfyUI cache'i boşaltılır
    try:
        if settings.get("night", "media_prune", True):
            from marjio.core import media_janitor as _mj  # noqa: PLC0415
            days = int(settings.get("media", "prune_days", 30))
            res = _mj.prune(days)
            if res.get("moved"):
                _night_log(
                    f"Medya arşivi: {res['moved']} dosya "
                    f"({res['bytes'] / 1e9:.1f} GB) taşındı")
                journal.append(
                    "media", "Gece medya arşivleme",
                    data={"moved": res["moved"],
                          "bytes": res["bytes"], "days": days})
            media.comfyui_free()   # /free — kapalıysa sessizce hata döner
    except Exception:  # noqa: BLE001
        pass
    # 5) Proje özeti — son 24s proje kapsamlı journal olayları +
    #    projeye bağlı yarım checkpoint görevleri sabah brifingine
    try:
        if settings.get("night", "project_digest", True):
            day_ago = time.time() - 86400
            counts: dict[str, int] = {}
            errs: dict[str, int] = {}
            for e in journal.tail(8000):
                pid = (e.get("data") or {}).get("project_id")
                if not pid or float(e.get("ts") or 0) < day_ago:
                    continue
                counts[pid] = counts.get(pid, 0) + 1
                ssum = str(e.get("summary") or "").lower()
                if "hata" in ssum or "başarısız" in ssum \
                        or "reddedildi" in ssum:
                    errs[pid] = errs.get(pid, 0) + 1
            names = {p["id"]: p.get("name") or p["id"]
                     for p in workspaces.list_projects()}
            if counts:
                top = sorted(counts.items(), key=lambda x: -x[1])[:3]
                parts = [
                    f"{names.get(pid, pid)}: {n} olay"
                    + (f" ({errs[pid]} hata)" if errs.get(pid) else "")
                    for pid, n in top]
                _night_log("Projeler — dün: " + " · ".join(parts))
                journal.append("system", "Gece proje özeti",
                               data={"projects": dict(top)})
            # Yarım görev avcısı — checkpoint meta'sındaki [Proje]
            # etiketiyle gruplanır (proje adına göre, id değil).
            per: dict[str, list[str]] = {}
            for t in _unfinished_checkpoints(6):
                m = re.search(r"\[([^\]]+)\]\s*$", t)
                if m:
                    per.setdefault(m.group(1), []).append(t)
            for pj, ts_ in list(per.items())[:3]:
                _night_log(f"{pj}: yarım görev — {ts_[0][:60]}")
    except Exception:  # noqa: BLE001
        pass
    # 6) Günlük saklama — system.journal_keep_days'den eski kayıtları
    #    aktif dosya + rotasyonlardan budar (byte rotasyonu boyutu,
    #    bu adım zamanı sınırlar)
    try:
        keep_days = int(settings.get("system", "journal_keep_days", 30)
                        or 0)
        if keep_days > 0:
            removed = journal.prune_older_than(keep_days)
            if removed:
                _night_log(f"Günlük: {removed} eski kayıt budandı "
                           f"({keep_days} gün)")
    except Exception:  # noqa: BLE001
        pass
    # 7) Disk hijyeni — __pycache__ ve .tmp artıklarını temizler
    #    (yeniden üretilir, güvenli); _restore_* dizinleri kullanıcı
    #    verisi olduğu için yalnızca raporlanır, silinmez.
    try:
        import shutil as _sh
        root = DATA.parent
        pycache_n = 0
        for cache in list(root.glob("src/**/__pycache__")) + \
                list(root.glob("tools/**/__pycache__")):
            try:
                _sh.rmtree(cache, ignore_errors=True)
                pycache_n += 1
            except Exception:  # noqa: BLE001
                pass
        tmp_n = 0
        for tmp in list(DATA.glob("*.tmp")) + \
                list((DATA / "backups").glob("*.tmp")):
            try:
                tmp.unlink()
                tmp_n += 1
            except OSError:
                pass
        restores = [d for d in DATA.glob("_restore_*") if d.is_dir()]
        parts = []
        if pycache_n:
            parts.append(f"{pycache_n} __pycache__")
        if tmp_n:
            parts.append(f"{tmp_n} tmp dosyası")
        if restores:
            parts.append(f"{len(restores)} _restore_* dizini "
                         "(dokunulmadı)")
        if parts:
            _night_log("Disk hijyeni — " + ", ".join(parts))
            journal.append("system", "Gece disk hijyeni",
                           data={"pycache": pycache_n, "tmp": tmp_n,
                                 "restores": len(restores)})
    except Exception:  # noqa: BLE001
        pass
    # 8) MCP duman testi — enabled sunuculara hafif probe; 24s içinde
    #    başarılı taranmış ve hatasız olanlar atlanır. Sessiz çürüme
    #    sabah brifinginde görünür.
    try:
        if settings.get("night", "mcp_smoke", True):
            from marjio.core.mcp import mcp as _m  # noqa: PLC0415
            day_ago = time.time() - 86400
            probed = failed = 0
            for s in _m.list_servers():
                if not s.get("enabled", True):
                    continue
                if float(s.get("tools_ts") or 0) > day_ago \
                        and not int(s.get("fail_count") or 0):
                    continue
                r = _m.probe(s["id"], timeout=10.0)
                probed += 1
                if r.get("ok"):
                    continue
                failed += 1
                _night_log(
                    f"MCP duman testi ✗ {s.get('name') or s['id']}: "
                    f"{str(r.get('error') or '')[:80]}")
            if probed:
                _night_log(f"MCP duman testi: {probed} sunucu, "
                           f"{failed} başarısız")
                journal.append("mcp", "Gece MCP duman testi",
                               data={"probed": probed, "failed": failed})
    except Exception:  # noqa: BLE001
        pass
    # 9) Yedek doğrulaması — en yeni zip'in CRC'si kontrol edilir;
    #    "yedek aldım" sanıp bozuk arşivde oturmak en kötü senaryo.
    try:
        if settings.get("night", "backup_verify", True):
            import zipfile as _zf
            bdir = DATA / "backups"
            zips = sorted(bdir.glob("*.zip"),
                          key=lambda f: f.stat().st_mtime,
                          reverse=True) if bdir.is_dir() else []
            if zips:
                z = zips[0]
                try:
                    with _zf.ZipFile(z) as zz:
                        bad = zz.testzip()
                    if bad:
                        _night_log(f"Yedek DOĞRULAMA HATASI: {z.name} "
                                   f"— bozuk üye: {bad}")
                        journal.append(
                            "system", "Gece yedek doğrulaması: BOZUK",
                            data={"zip": z.name, "bad": bad,
                                  "domain": "botlar"})
                    else:
                        _night_log(f"Yedek doğrulandı: {z.name}")
                except Exception as e:  # noqa: BLE001
                    _night_log(f"Yedek doğrulanamadı: {z.name} — {e}")
                    journal.append(
                        "system", "Gece yedek doğrulaması: okunamadı",
                        data={"zip": z.name, "error": str(e)[:200],
                              "domain": "botlar"})
    except Exception:  # noqa: BLE001
        pass
    # 10) Gün sonu snapshot — snapshot.daily_idle açıksa ve bugün
    #     journal aktivitesi varsa, günlük snapshot alınmadıysa
    #     "gün sonu" kurtarma noktası düşer.
    try:
        if settings.get("snapshot", "daily_idle", True):
            from marjio.core import snapshots as _snaps  # noqa: PLC0415
            today = time.strftime("%Y-%m-%d")
            day_start = time.mktime(
                time.strptime(today, "%Y-%m-%d"))
            has_today = any(
                time.strftime("%Y-%m-%d",
                              time.localtime(float(s.get("ts") or 0)))
                == today for s in _snaps._load())
            active = any(float(e.get("ts") or 0) >= day_start
                         for e in journal.tail(400))
            if active and not has_today:
                from marjio.server.routes import admin as _adm  # noqa: PLC0415
                _snaps.create(f"gün sonu {today}", _adm._capture_state())
                _night_log(f"Gün sonu snapshot alındı ({today})")
                journal.append("system", "Gece gün sonu snapshot",
                               data={"domain": "botlar"})
    except Exception:  # noqa: BLE001
        pass
    # 11) Ajan çalışması özeti — dünkü run'ların durum/süre/araç
    #     dağılımı sabah brifingine "🧭" satırı olarak düşer.
    try:
        from marjio.core import agentruns as _ar  # noqa: PLC0415
        day_start = time.mktime(time.strptime(
            time.strftime("%Y-%m-%d", time.localtime(time.time()
                                                   - 86400)),
            "%Y-%m-%d"))
        day_end = day_start + 86400
        runs = [r for r in _ar.runs.list(limit=500)
                if day_start <= float(r.get("created_at") or 0)
                < day_end]
        if runs:
            from collections import Counter as _C
            st = _C(str(r.get("status") or "?") for r in runs)
            durs = [float(r["ended_at"]) - float(r["created_at"])
                    for r in runs
                    if r.get("ended_at") and r.get("created_at")
                    and float(r["ended_at"]) > float(r["created_at"])]
            tools = _C(str(s.get("tool") or "")
                       for r in runs
                       for s in (r.get("progress") or [])
                       if isinstance(s, dict) and s.get("tool"))
            parts = [f"{n} {k}" for k, n in st.most_common()]
            line = (f"Dün {len(runs)} ajan çalışması: "
                    + " · ".join(parts))
            if durs:
                line += f" · ort. {sum(durs)/len(durs):.0f}sn"
            if tools:
                line += (" · araçlar: " + ", ".join(
                    f"{t}×{n}" for t, n in tools.most_common(3)))
            _night_log("🧭 " + line)
    except Exception:  # noqa: BLE001
        pass


def _iyilestir_command(arg: str, project_id: str | None = None) -> dict:
    """`/iyilestir` — Efsane+ self-improve: tekrarlayan hata kalıplarını
    izole worktree'de ajan görevine dönüştürür.

    Akış: `_self_improve_scan` (son 24s) → worktree.begin → arka plan
    ajan turu (dosya araçları worktree'ye yönlenir) → bildirim.
    Worktree açık kalır: `/wt bitir <ad>` merge eder, `/wt kapat`
    yönlendirmeyi durdurur. Onay bekleyen işlem varsa worktree
    bilerek açık bırakılır (onaylar worktree'ye yazsın diye).
    """
    from marjio.core import character as _ch  # noqa: PLC0415
    from marjio.core import worktree as _wt  # noqa: PLC0415
    _info = _ch.level_info()
    if int(_info.get("level_idx") or 0) < 4:
        return {"reply": "🔒 Self-improve uygulaması **Efsane** "
                "seviyesinde açılır — `/karakter` ile ilerlemeyi gör.",
                "backend": "arac"}
    if int(_info.get("form") or 100) < _ch.FORM_SOFT_LIMIT:
        return {"reply": "🟡 Formun düşük — self-improve turu şimdilik "
                "kapalı (paralel/ağır işler düşük formda durur). "
                "Birkaç sağlıklı tur formu toparlar; `/karakter`.",
                "backend": "arac"}
    suggestions = _self_improve_scan()
    if not suggestions:
        return {"reply": "✅ Son 24 saatte tekrarlayan hata kalıbı "
                "yok — sistem temiz.", "backend": "arac"}
    repo = "."
    if project_id:
        p = workspaces.get(project_id)
        if p:
            repo = p["root_path"]
    slug = f"self-improve-{time.strftime('%m%d-%H%M')}"
    res = _wt.begin(tools, repo, slug,
                    task="self-improve: tekrarlayan hata kalıplarını "
                         "düzelt")
    if not res.get("ok"):
        return {"reply": f"⚠️ Worktree açılamadı: "
                f"{res.get('error') or 'bilinmeyen hata'}",
                "backend": "arac"}
    wt_path = res.get("wt_path")
    prompt = ("[SELF-IMPROVE GÖREVİ — EFSANE YETENEĞİ]\n"
              "Aşağıdaki tekrarlayan sorun kalıpları için kök neden "
              "analizi yap ve minimal, güvenli düzeltmeyi uygula; "
              "test varsa çalıştır. Değişikliklerin bu worktree "
              f"içinde olmalı: {wt_path}\n\n"
              + "\n".join(suggestions))

    def _go():
        try:
            body = ChatIn(message=prompt, project_id=project_id)
            out = _chat_impl(body)
            reminders.notify(
                "🔧 Self-improve",
                (out.get("reply") or "(boş yanıt)")[:600],
                kind="agent")
        except Exception as e:  # noqa: BLE001
            reminders.notify("🔧 Self-improve", f"Hata: {e}",
                             kind="agent")
        finally:
            try:
                if not _pending_tools:
                    _wt.deactivate()
            except Exception:  # noqa: BLE001
                pass
    jobs.start("self-improve", "Self-improve worktree görevi", _go)
    journal.append("system",
                   "Self-improve worktree görevi başlatıldı",
                   data={"slug": slug, "suggestions": len(suggestions)})
    return {"reply": "🔧 Self-improve başlatıldı — worktree "
            f"`{slug}` açıldı; ajan tekrarlayan kalıpları analiz "
            "edip düzeltmeye çalışıyor. Bitince bildirim gelir.\n"
            f"- Gözden geçir: `/wt bitir {slug}` (merge)\n"
            f"- Vazgeç: `/wt iptal {slug}`\n"
            "- Onay bekleyen işlem varsa worktree açık kalır; "
            "yoksa `/wt kapat` ile normale döner.",
            "backend": "arac"}

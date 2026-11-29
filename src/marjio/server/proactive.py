"""Proaktif bağlam + zamansal hatırlama — modelops.py'den ayrıldı (C14).

_temporal_recall ("dün ne yaptın" journal cevabı), _proactive_items/
_today_routine/_tool_health/_suggestions (sıradaki-iş önerileri),
_proactive_context (her tur bağlama not) ve _unfinished_checkpoints
(yarım görevler). Model yaşam döngüsü modelops.py'de kalır.

app store'larına AppObjectProxy ile geç bağlanılır — import döngüsü
yok, test monkeypatch'leri `srv.*` üzerinden çalışmaya devam eder.
"""
from __future__ import annotations

import json
import re
import time
from datetime import date, timedelta
from typing import Any

from marjio.server._app_proxy import bind

bind([
    "agentruns", "conversations", "journal", "media", "reminders",
    "_pending_tools", "_weather_now", "settings", "DATA", "llm",
    "models", "workspaces",
], globals())


_RECALL_TRIGGERS = re.compile(
    r"(?i)(ne\s+yapt|neler\s+oldu|ne\s+oldu|yap[ıi]ld[ıi]|"
    r"değiştir|degistir|"
    r"olanlar|özet|ozet|aktivite|"
    r"durum|gelişme|gelisme|haber|neler\s+yapt|kayıt|kayit)")

def _temporal_recall(message: str) -> dict | None:
    """'dün ne yaptın?', 'bu hafta neler oldu?' gibi zamansal
    soruları journal'dan model çağırmadan cevaplar."""
    low = message.lower()
    if not _RECALL_TRIGGERS.search(low):
        return None
    now = time.time()
    day_start = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
    # windows: (start_ts, end_ts, label)
    windows = [
        (day_start, now, "bugün"),
        (day_start - 86400, day_start, "dün"),
        (now - 7 * 86400, now, "son 7 gün"),
        (now - 14 * 86400, now - 7 * 86400, "geçen hafta"),
        (now - 30 * 86400, now, "son 30 gün"),
        (now - 60 * 86400, now - 30 * 86400, "geçen ay"),
    ]
    # hangi pencere(ler)?
    picked = []
    if re.search(r"(?i)\bbug[uü]n\b|\bbu\s+gun\b", low):
        picked.append(windows[0])
    if re.search(r"(?i)\bd[uü]n\b", low):
        picked.append(windows[1])
    if re.search(r"(?i)ge[cç]en\s+hafta", low):
        picked.append(windows[3])
    if re.search(r"(?i)bu\s+hafta", low):
        picked.append(windows[2])
    if re.search(r"(?i)ge[cç]en\s+ay", low):
        picked.append(windows[5])
    if re.search(r"(?i)bu\s+ay", low):
        picked.append(windows[4])
    if not picked:
        return None

    entries = journal.tail(50000)
    lines = []
    for start, end, label in picked:
        ev = [e for e in entries
              if start <= e.get("ts", 0) <= end]
        chats = sum(1 for e in ev if e.get("kind") == "chat")
        changes = sum(1 for e in ev if e.get("kind") == "file_change")
        decisions = sum(1 for e in ev if e.get("kind") == "policy_decision")
        media = sum(1 for e in ev if e.get("kind") == "media")
        models_ev = sum(1 for e in ev if e.get("kind") == "model")
        reminders = sum(1 for e in ev if e.get("kind") == "reminder")
        lines.append(f"## {label.capitalize()} — kayıtlar")
        lines.append("")
        lines.append(f"- 💬 Sohbet: **{chats}** · 📝 Dosya: **{changes}**"
                     f" · 🛡 Karar: **{decisions}** · 🎬 Medya: **{media}**"
                     + (f" · 🤖 Model: {models_ev}" if models_ev else "")
                     + (f" · ⏰ Hatırlatma: {reminders}"
                        if reminders else ""))
        recent = [e for e in ev if e.get("summary")][-10:]
        if recent:
            lines.append("")
            lines.append("**Son işlemler:**")
            for e in recent:
                when = time.strftime("%H:%M" if label in ("bugün", "dün")
                                     else "%d.%m %H:%M",
                                     time.localtime(e["ts"]))
                lines.append(f"- `{when}` {e['summary'][:110]}")
        lines.append("")
    journal.append("system", f"Zamansal hatırlama: {message[:80]}")
    return {"reply": "\n".join(lines).strip(),
            "backend": "orchestrator"}

def _proactive_items() -> list[dict]:
    """Yapılandırılmış proaktif satırlar — UI aksiyonları için
    'action' alanı taşır (brief/pending/resume)."""
    items: list[dict] = []
    today = date.today()
    # 1) Takvim: bugünkü program
    try:
        prog = []
        for r in reminders.list(enabled_only=True):
            try:
                nf = reminders.next_fire(r)
            except Exception:
                nf = None
            if nf and nf.date() == today:
                label = ((r.get("schedule") or {}).get("label")
                         or r.get("text", ""))[:60]
                prog.append(f"{nf.strftime('%H:%M')} {label}")
        if prog:
            items.append({"text": "📅 Bugünkü program: "
                                   + "; ".join(prog[:8]),
                          "action": "brief"})
    except Exception:
        pass
    # 2) Özel gün
    try:
        sp = [e["name"] for e in reminders.special_days(today.year)
              if e.get("date") == today]
        if sp:
            items.append({"text": "🎌 Bugün özel gün: "
                                   + ", ".join(sp),
                          "action": "brief"})
    except Exception:
        pass
    # 3) Hava (şehir ayarlıysa)
    try:
        w = _weather_now()
        if w and not w.startswith("("):
            # "Hava:" öneki şart — brifing kartı /hava/i ile eşliyor,
            # çıplak "🌦 🌡15°C" metni hücreyi boş bırakıyordu.
            items.append({"text": "🌦 Hava: " + w[:120],
                          "action": "brief"})
    except Exception:
        pass
    # 4) Bekleyen onaylar
    try:
        n = len(_pending_tools)
        if n:
            items.append({"text": f"🛡 {n} işlem onayınızı bekliyor "
                                  "— `/onay` veya `/reddet`",
                          "action": "pending"})
    except Exception:
        pass
    # 5) Yarım kalan checkpoint görevleri
    tasks = _unfinished_checkpoints(4)
    if tasks:
        items.append({"text": "⏸ Yarım kalan görevler: "
                              + " · ".join(tasks)
                              + " — 'devam et' ile sürdürülebilir",
                      "action": "resume"})
    return items

# ---------- Öneri Motoru (v1) -----------------------------------------------
# Durum sinyallerinden tıklanabilir öneriler üretir — "seni önceleyen
# asistan" vizyonunun ilk katmanı. Öğeler:
#   {icon, text, prompt}  → prompt sohbete mesaj olarak gider
#   {icon, text, action}  → action UI'da panel/aksiyon çalıştırır
# Saf tahmin değil, hatırlatma+öneri: sadece elimizdeki gerçek
# sinyaller (onay, yarım iş, rutin, gün/saat) kullanılır.

_SUGGEST_TTL = 60.0
_suggest_cache: dict[str, Any] = {"t": 0.0, "items": []}

_DAYS_TR = ["Pazartesi", "Salı", "Çarşamba", "Perşembe",
            "Cuma", "Cumartesi", "Pazar"]


def _today_routine(top: int = 2, min_count: int = 3) -> list[str]:
    """Bugünün hafta-günü rutin anahtar kelimeleri (varsa)."""
    try:
        from marjio.core import userprofile
        slot = (userprofile._load().get("dow_kw") or {}).get(
            str(date.today().weekday())) or {}
        return [w for w, c in sorted(slot.items(),
                                     key=lambda kv: -kv[1])
                if int(c or 0) >= min_count][:top]
    except Exception:
        return []


def _tool_health(top: int = 1) -> list[tuple[str, int, int]]:
    """Ajan Meta-Öğrenme v1 — son agent run'larındaki araç çıktılarında
    hata-örüntüsü taraması. Döner: [(araç, hata_sayısı, toplam), ...]
    Yalnızca hata oranı >=%50 ve >=3 hata olan araçlar."""
    try:
        runs = agentruns.runs.list(limit=30)
    except Exception:
        return []
    stats: dict[str, list[int]] = {}
    for r in runs:
        for s in (r.get("progress") or []):
            tool = str(s.get("tool") or "")
            if not tool:
                continue
            out = str(s.get("out") or "").lower()
            bad = any(k in out for k in (
                "hata", "error", "başarısız", "failed", "exception",
                "traceback", "reddedildi", "izin yok"))
            st = stats.setdefault(tool, [0, 0])
            st[1] += 1
            if bad:
                st[0] += 1
    out = [(t, e, n) for t, (e, n) in stats.items()
           if e >= 3 and n >= 4 and e / n >= 0.5]
    return sorted(out, key=lambda x: -x[1])[:top]


_tool_health_cache: dict[str, Any] = {"t": 0.0, "note": ""}


def _tool_health_note() -> str:
    """runtime_ctx'e eklenen tek satırlık araç-sağlığı uyarısı.

    _tool_health agentruns ilerleme kayıtlarını tarar — her turda
    çağrılacağı için 5 dk önbellekli."""
    now = time.time()
    if now - float(_tool_health_cache.get("t") or 0) < 300:
        return str(_tool_health_cache.get("note") or "")
    note = ""
    try:
        bad = _tool_health(3)
        if bad:
            parts = ", ".join(f"{t} {e}/{n} hata" for t, e, n in bad)
            note = ("⚠ Son ajan turlarında sık hata veren araçlar: "
                    + parts + " — kullanmadan önce hata çıktısını oku, "
                    "gerekirse alternatif yol dene.")
    except Exception:
        note = ""
    _tool_health_cache["t"] = now
    _tool_health_cache["note"] = note
    return note


def _suggestions() -> list[dict]:
    """Öneri listesi — en fazla 5 öğe, öncelik sırasıyla."""
    now = time.time()
    if now - _suggest_cache["t"] < _SUGGEST_TTL:
        return _suggest_cache["items"]
    items: list[dict] = []
    today = date.today()

    # 1) Bekleyen onaylar — tıklama onaylamaz, bildirimlere götürür
    try:
        n = len(_pending_tools)
        if n:
            items.append({"icon": "🛡",
                          "text": f"{n} onay bekliyor",
                          "action": "pending"})
    except Exception:
        pass

    # 1b2) Test kırmızısı + şüpheli dosyalar — proaktif onarım ipucu
    try:
        from marjio.core import testwatch as _tw
        bad = next((e for e in _tw.last_all(10)
                    if e.get("ok") is False and e.get("ts")
                    and time.time() - float(e["ts"]) < 86400), None)
        if bad:
            susp = [str(s) for s in (bad.get("suspects") or [])[:3]]
            txt = "🧪 Son testler kırmızı"
            if susp:
                txt += " — şüpheli: " + ", ".join(susp)
            items.append({"icon": "🧪", "text": txt,
                          "prompt": "son test hatalarını incele ve düzelt"})
    except Exception:
        pass

    # 1c) Model sunucusu kapalı — sohbet çalışmaz
    try:
        if not (llm.status() or {}).get("reachable"):
            items.append({"icon": "🧠",
                          "text": "Model sunucusu kapalı — sohbet çalışmaz",
                          "action": "modeller"})
    except Exception:
        pass

    # 1c2) Kıyaslama tazeliği — hiç yoksa veya 7 günden eskiyse
    try:
        recs = [m for m in models.all(enabled_only=True)
                if getattr(m, "backend", "gguf") == "gguf"]
        if len(recs) >= 2:
            ts = 0.0
            try:
                lb = json.loads((DATA / "last_bench.json")
                                .read_text(encoding="utf-8"))
                ts = float(lb.get("ts") or 0)
            except Exception:
                pass
            age_d = (time.time() - ts) / 86400 if ts else None
            if not ts or age_d >= 7:
                txt = ("🧮 Modeller hiç kıyaslanmadı" if not ts
                       else f"🧮 Son kıyaslama {int(age_d)} gün önce")
                items.append({"icon": "🧮", "text": txt,
                              "action": "modeller"})
    except Exception:
        pass

    # 1c3) Sağlık trendi + hata örüntüsü — tek journal taraması
    # (60sn öneri önbelleği içinde; ek maliyet sınırlı)
    try:
        day_ago = time.time() - 86400
        week_ago = time.time() - 7 * 86400
        n_health = n_bad = n_errpat = 0
        for e in journal.tail(8000):
            ts = float(e.get("ts") or 0)
            k = e.get("kind")
            if k == "health" and ts >= day_ago:
                n_health += 1
                if (e.get("data") or {}).get("level") == "bad":
                    n_bad += 1
            elif k == "error_pattern" and ts >= week_ago:
                n_errpat += 1
        if n_bad >= 3 or (n_health >= 5 and n_bad):
            items.append({"icon": "🩺",
                          "text": f"Son 24s'de {n_health} sağlıksız "
                                  f"tur ({n_bad} kötü) — nedenini "
                                  "inceleyelim mi?",
                          "prompt": "son sağlıksız turların nedenini "
                                    "incele"})
        if n_errpat >= 2:
            items.append({
                "icon": "🛠",
                "text": f"Son 7 günde {n_errpat} hata örüntüsü — "
                        "gece onarımına kuyruğa alalım mı?",
                "action": "onarim_kuyrugu",
                "repair_prompt":
                    "Son hata örüntülerini incele (tekrarlayan "
                    "sağlıksız turlar ve test-watch şüpheli "
                    "dosyaları). Kök nedeni bul, minimal güvenli "
                    "düzeltmeyi uygula; test varsa çalıştırıp "
                    "doğrula. Değişiklikleri açıkla."})
    except Exception:
        pass

    # 1c4) GPU doygunluğu → tek tıkla koşul kuralı önerisi
    try:
        from marjio.core import loadwatch as _lw
        st = _lw.hot_stats(7)
        if st["samples"] >= 100 and st["hot_days"] >= 2 and \
                st["hot"] / st["samples"] >= 0.15:
            rules = settings.get("kosullar", "rules", []) or []
            dup = any(isinstance(r, dict)
                      and r.get("metrik") == "gpu_util"
                      and str(r.get("op")) == ">"
                      and float(r.get("deger") or 0) >= 80
                      for r in rules)
            if not dup:
                items.append({
                    "icon": "⚙️",
                    "text": "GPU son 7 günde sık doygun — "
                            "'gpu_util > 85' kuralı ekleyeyim mi?",
                    "action": "kosul_ekle",
                    "kural": {"metrik": "gpu_util", "op": ">",
                              "deger": 85,
                              "mesaj": "GPU %85 üstü — ağır işleri "
                                       "düşün",
                              "enabled": True}})
    except Exception:
        pass

    # 1c5) Riskli proje — sağlık skoru düşük + son 7 günde aktivitesi
    # olan proje için tek çip (en kötüsü). _projects_health journal'ı
    # zaten tek taramada okur; 60sn öneri önbelleği maliyeti sınırlar.
    try:
        from marjio.server.routes.projects import _projects_health
        projs = {p["id"]: p for p in workspaces.list_projects()
                 if not p.get("archived")}
        worst = None
        for pid, h in _projects_health().items():
            if pid not in projs:
                continue
            if (h.get("score") or 100) < 40 and \
                    (h.get("activity_7d") or 0) > 0 and \
                    (worst is None or h["score"] < worst[1]["score"]):
                worst = (pid, h)
        if worst:
            pid, h = worst
            items.append({
                "icon": "📁",
                "text": f"'{projs[pid].get('name') or pid}' projesi "
                        f"riskli (skor {h['score']}) — bakalım mı?",
                "action": "projeler", "project_id": pid})
    except Exception:
        pass

    # 1c6) Yetenek içgörüleri — özel araç politika-ret deseni (B11)
    # ve kullanılamayan-yetenek sinyali; capabilityinsights 60sn
    # önbellekli olduğundan maliyet sınırlı.
    try:
        from marjio.core import capabilityinsights as _ci  # noqa: PLC0415
        from marjio.core import customtools as _ct  # noqa: PLC0415
        from marjio.core import skills as _csk  # noqa: PLC0415
        from marjio.core.mcp import mcp as _cm  # noqa: PLC0415
        ins = _ci.compute(journal, _ct.list_tools(),
                          _csk.list_skills(), _cm.list_servers())
        tools = _ct.list_tools()
        hot = [(tgt, n) for tgt, n in (ins.get("denials") or {}).items()
               if n >= 3]
        if hot:
            tgt, n = max(hot, key=lambda x: x[1])
            first = tgt.split()[0].lower() if tgt.split() else ""
            tname = next(
                (t.get("name") for t in tools
                 if first and (t.get("command") or "")
                 .split("{")[0].strip().split()
                 and (t.get("command") or "").split("{")[0]
                 .strip().split()[0].lower() == first), "?")
            items.append({
                "icon": "🚫",
                "text": f"Özel araç '{tname}' son 30 günde {n} kez "
                        "politikada engellendi — argüman şablonunu "
                        "gözden geçirelim mi?",
                "action": "yetenekler"})
        unused_n = sum(len(v) for v in
                       (ins.get("unused_90d") or {}).values())
        if unused_n >= 3:
            items.append({
                "icon": "🧹",
                "text": f"{unused_n} yetenek 90 günde hiç "
                        "kullanılmadı — envanteri gözden geçirelim mi?",
                "action": "yetenekler"})
    except Exception:
        pass

    # 1c7) Yapamama kalıbı — kullanıcı son günlerde aynı "bunu
    # yapamıyorum" tarzını 3+ kez yazdıysa yetenek aramasına köprü.
    try:
        _INCAPABLE = re.compile(
            r"(?i)(yapam[ıi]yorum|edemiyorum|bilmiyorum|"
            r"nas[ıi]l\s+(yap[ıi]l[ıi]r|edilir|kurdurulur|"
            r"çalıştırılır)|çözemiyorum|yardım\s+eder\s+misin)")
        hits: list[str] = []
        for e in journal.tail(8000):
            if e.get("kind") != "chat":
                continue
            s = str(e.get("summary") or "")
            if _INCAPABLE.search(s):
                hits.append(s[:120])
                if len(hits) >= 200:
                    break
        # tail eskiden yeniye — hits[-1] en güncel eşleşme.
        if len(hits) >= 3:
            items.append({
                "icon": "🔍",
                "text": "Sık sık 'bunu yapamıyorum' diyorsun — "
                        "eksik yeteneği arayayım mı?",
                "action": "yetenek_ara",
                "q": hits[-1]})
    except Exception:
        pass

    # 1d) Meta-öğrenme — sık hata veren araç varsa görünür uyarı
    try:
        bad = _tool_health(1)
        if bad:
            t, errs, total = bad[0]
            items.append({"icon": "🩺",
                          "text": f"{t} son {total} çağrıda {errs} hata",
                          "prompt": f"{t} aracı neden sık hata veriyor? "
                                    "son hataları incele"})
    except Exception:
        pass

    # 2) Yarım kalan iş — "devam edelim" doğal mesajı yeterli
    try:
        tasks = _unfinished_checkpoints(1)
        if tasks:
            items.append({"icon": "⏸",
                          "text": f"Yarım: {tasks[0][:46]}",
                          "prompt": "yarım kalan işe devam edelim"})
    except Exception:
        pass

    # 3) Bugünün rutini — profil öğrenmişse
    rpts = _today_routine()
    if rpts:
        items.append({"icon": "🔁",
                      "text": f"{_DAYS_TR[today.weekday()]} rutinin: "
                              + ", ".join(rpts),
                      "prompt": f"{rpts[0]} ile ilgili bugün "
                                "nerede kaldık?"})

    # 3b) Boş VRAM fırsatı — ağır model/deneme önerisi
    try:
        from marjio.core.llama_server import LlamaCppServer as _LCS
        vf = _LCS._free_vram_mb()
        if vf and vf >= 11264:   # ~11 GB boş — büyük model rahat
            items.append({"icon": "🧠",
                          "text": f"Boş VRAM {vf / 1024:.0f} GB — "
                                  "büyük model deneyebilirsin",
                          "action": "modeller"})
    except Exception:
        pass

    # 3c) Yedek eskidi — system.backup_interval_days açıksa
    try:
        days = int(settings.get("system", "backup_interval_days", 0)
                   or 0)
        if days > 0:
            bdir = DATA / "backups"
            zips = list(bdir.glob("*.zip")) if bdir.is_dir() else []
            newest = max((p.stat().st_mtime for p in zips), default=0)
            if newest:
                age_d = int((time.time() - newest) / 86400)
                if age_d >= days:
                    items.append({"icon": "💾",
                                  "text": f"Yedek {age_d} gün önce — "
                                          "yeni yedek alalım mı?",
                                  "action": "backup"})
            else:
                items.append({"icon": "💾",
                              "text": "Hiç yedek yok — ilk yedeği "
                                      "alalım mı?",
                              "action": "backup"})
    except Exception:
        pass

    # 3d) ComfyUI kapalı — görsel üretimi için tek tıkla başlat
    try:
        st = media.status()
        img = st.get("image") or {}
        if img.get("ready") and img.get("engine") == "comfyui" \
                and not img.get("reachable") \
                and img.get("autostart"):
            items.append({"icon": "🎨",
                          "text": "ComfyUI kapalı — görsel üretimi için "
                                  "başlatayım mı?",
                          "action": "comfy_start"})
    except Exception:
        pass

    # 3e) Disk doluluğu — medya kökleri + E: boş alanı
    try:
        import shutil as _sh
        from marjio.core import media_janitor as _mj
        free = _sh.disk_usage(_mj.MEDIA_ROOT).free
        if free < 80 * 1024**3:
            stats = _mj.disk_stats()
            gb = stats["bytes"] / 1024**3
            items.append({"icon": "💽",
                          "text": f"Disk dolmak üzere "
                                  f"({free / 1024**3:.0f} GB boş) — "
                                  f"medya çıktıları {gb:.0f} GB; "
                                  "eski olanları arşivleyelim mi?",
                          "action": "medya_prune"})
    except Exception:
        pass

    # 3f) Ayar dalgalanması — aynı ayar 30 günde ≥3 kez değiştiyse
    # kullanıcıya gözden geçirme önerisi. Journal 'settings'
    # kayıtlarındaki applied anahtarları sayar (grup, data.group
    # veya summary'den çözülür).
    try:
        cutoff = time.time() - 30 * 86400
        counts: dict[str, int] = {}
        for e in journal.tail(8000):
            if e.get("kind") != "settings":
                continue
            if float(e.get("ts") or 0) < cutoff:
                continue
            data = e.get("data") or {}
            grp = str(data.get("group") or "")
            if not grp:
                summ = str(e.get("summary") or "")
                grp = summ.rsplit(":", 1)[-1].strip() \
                    if ":" in summ else ""
            for k in (data.get("applied") or {}):
                key = f"{grp}.{k}" if grp else str(k)
                counts[key] = counts.get(key, 0) + 1
        hot = sorted(((k, c) for k, c in counts.items() if c >= 3),
                     key=lambda x: -x[1])
        if hot:
            k, c = hot[0]
            items.append({"icon": "⚙️",
                          "text": f"'{k}' ayarı son 30 günde {c} kez "
                                  "değişti — tercihini gözden "
                                  "geçirelim mi?",
                          "action": "ayarlar"})
    except Exception:
        pass

    # 3g) Sık değişen korumasız dizin — critical_dirs önerisi.
    # Son 30 günde ≥8 file_change alan ve critical_dirs kapsamında
    # olmayan en sıcak dizin için tek çip.
    try:
        cutoff = time.time() - 30 * 86400
        counts: dict[str, int] = {}
        for e in journal.tail(8000):
            if e.get("kind") != "file_change":
                continue
            if float(e.get("ts") or 0) < cutoff:
                continue
            p = str((e.get("data") or {}).get("path") or "")
            if not p:
                continue
            parent = p.replace("/", "\\").rsplit("\\", 1)[0]
            if parent and len(parent) > 3:
                counts[parent] = counts.get(parent, 0) + 1
        crit = [str(x).rstrip("\\/").lower()
                for x in (settings.get("policy", "critical_dirs", [])
                          or [])]
        best = max(counts.items(), key=lambda x: x[1],
                   default=(None, 0))
        if best[0] and best[1] >= 8:
            dl = best[0].lower()
            covered = any(dl == c or dl.startswith(c + "\\")
                          or c.startswith(dl + "\\") for c in crit)
            if not covered:
                items.append({"icon": "🛡",
                              "text": f"'{best[0]}' son 30 günde "
                                      f"{best[1]} kez değişti — "
                                      "korumalı klasörlere ekleyelim mi?",
                              "action": "kritik_ekle",
                              "dir": best[0]})
    except Exception:
        pass

    # 3h) Onay birikimi — aynı anda ≥5 bekleyen onay varsa toplu
    # gözden geçirme önerisi (tek tek onay yorgunluğu).
    try:
        n = len(_pending_tools)
        if n >= 5:
            items.append({"icon": "🛡",
                          "text": f"{n} onay birikti — toplu "
                                  "gözden geçirelim mi?",
                          "action": "pending"})
    except Exception:
        pass

    # 3i) Günlük anomali — son 1 saatte olağandışı kind yoğunluğu.
    # Eşikler cömert: normal kullanımda tetiklenmemeli.
    try:
        hour_ago = time.time() - 3600
        counts: dict[str, int] = {}
        for e in journal.tail(4000):
            if float(e.get("ts") or 0) < hour_ago:
                continue
            k = str(e.get("kind") or "?")
            counts[k] = counts.get(k, 0) + 1
        bad = None
        for k, lim in (("policy_decision", 40),
                       ("error_pattern", 15),
                       ("file_change", 150)):
            if counts.get(k, 0) >= lim:
                bad = (k, counts[k])
                break
        if bad:
            items.append({"icon": "⚠️",
                          "text": f"Son 1 saatte {bad[0]} ×{bad[1]} "
                                  "— olağandışı aktivite, günlükte "
                                  "inceleyelim mi?",
                          "action": "ayarlar"})
    except Exception:
        pass

    # 3j) Disk eşiği — boş alan <50 GB ise koşul kuralı önerisi
    # (3e'deki <80GB medya temizliği önerisinden bağımsız: bu kalıcı
    # erken uyarı kuralı kurar).
    try:
        import shutil as _sh
        free_gb = _sh.disk_usage(
            str((DATA / "_").parent)).free / 1024**3
        if free_gb < 50:
            rules = settings.get("kosullar", "rules", []) or []
            dup = any(isinstance(r, dict)
                      and r.get("metrik") == "disk_free_gb"
                      for r in rules)
            if not dup:
                items.append({
                    "icon": "💽",
                    "text": f"Disk boş alanı {free_gb:.0f} GB — "
                            "'disk_free_gb < 50' uyarı kuralı "
                            "ekleyeyim mi?",
                    "action": "kosul_ekle",
                    "kural": {"metrik": "disk_free_gb", "op": "<",
                              "deger": 50,
                              "mesaj": "Disk boş alanı kritik "
                                       "seviyede",
                              "enabled": True}})
    except Exception:
        pass

    # 3b) Özel gün geri-sayımı — önümüzdeki 7 günde özel gün varsa
    # "hatırlatıcı kur" çipi. Bugün zaten brifing satırında; var olan
    # special hatırlatıcıyla çakışan günler atlanır.
    try:
        from marjio.core import reminders as _rem
        have = set()
        for r in _rem.list(enabled_only=True):
            sk = ((r.get("schedule") or {}).get("special"))
            if sk:
                have.add(_rem._day_slug(str(sk)))
        for i in range(1, 8):
            d = today + timedelta(days=i)
            ev = next((e for e in _rem.special_days(d.year)
                       if e.get("date") == d), None)
            if not ev:
                continue
            slug = _rem._day_slug(ev["name"].split(" (")[0])
            key = f"{ev['kind']}:{slug}"
            if (_rem._day_slug(key) in have
                    or slug in have
                    or _rem._day_slug(ev["name"]) in have):
                break
            gun = {1: "yarın", 2: "2 gün sonra"}.get(
                i, f"{i} gün sonra")
            items.append({
                "icon": "🎌",
                "text": f"{gun.capitalize()} {ev['name']} — "
                        "hatırlatıcı kurayım mı?",
                "action": "ozel_hatirlat", "special": key,
                "ad": ev["name"]})
            break
    except Exception:
        pass

    # 3k) Akıllı sessiz saatler — son 14 günün sohbet aktivite
    # histogramından en uzun sessiz pencere ≥4 saatteyse öner.
    # quiet_hours boşsa tek seferlik önerir; kullanıcı ayarladıysa
    # karışmaz.
    try:
        if not str(settings.get("ui", "quiet_hours", "")
                   or "").strip():
            cutoff = time.time() - 14 * 86400
            hist = [0] * 24
            for e in journal.tail(8000):
                if e.get("kind") != "chat":
                    continue
                ts = float(e.get("ts") or 0)
                if ts < cutoff:
                    continue
                hist[time.localtime(ts).tm_hour] += 1
            if sum(hist) >= 10:   # yeterli veri yoksa önerme
                # dairesel en uzun sıfır dilimi
                dbl = hist + hist
                best_s = best_l = cur_s = 0
                cur_l = 0
                for i in range(48):
                    if dbl[i] == 0:
                        if cur_l == 0:
                            cur_s = i
                        cur_l += 1
                        if cur_l > best_l and cur_l < 24:
                            best_l, best_s = cur_l, cur_s
                    else:
                        cur_l = 0
                if best_l >= 4:
                    frm = best_s % 24
                    to = (best_s + best_l) % 24
                    quiet = f"{frm:02d}:00-{to:02d}:00"
                    items.append({
                        "icon": "🌙",
                        "text": f"Genelde {quiet} arası aktif "
                                "değilsin — sessiz saat olarak "
                                "ayarlayayım mı?",
                        "action": "sessiz_saat", "quiet": quiet})
    except Exception:
        pass

    # 3l) Hatırlatma sağlığı — vakti 30dk'dan fazla geçip hiç
    # ateşlenmemiş 'once' kayıtları + 7+ gündür sıfır ateşleme.
    try:
        missed = reminders.missed()
        never = [r for r in reminders.list(enabled_only=True)
                 if not r.get("last_fired")
                 and time.time() - float(r.get("created") or 0)
                 > 7 * 86400]
        if missed:
            items.append({
                "icon": "⏰",
                "text": f"{len(missed)} hatırlatmanın vakti geçti "
                        "— elle çalıştırabilir veya düzenleyebilirsin",
                "action": "bildirimler"})
        elif never:
            items.append({
                "icon": "⏰",
                "text": f"{len(never)} hatırlatma 7+ gündür hiç "
                        "ateşlenmedi — hâlâ gerekli mi?",
                "action": "bildirimler"})
    except Exception:
        pass

    # 3m) Bot sessizlik bekçisi — enabled bot ya hiç güncelleme
    # almadı ya da poller hata veriyor (409 webhook çakışması dahil).
    try:
        from marjio.core import botbridge as _bb  # noqa: PLC0415
        from marjio.server.routes import bots as _br  # noqa: PLC0415
        stats = _br._BOT_STATS
        for b in _bb.list_bots():
            if b.get("enabled") is False:
                continue
            st = stats.get(b["id"]) or {}
            err = str(st.get("last_error") or "")
            if err and ("409" in err or "webhook" in err.lower()):
                items.append({
                    "icon": "🤖",
                    "text": f"{b.get('name')}: Telegram'da webhook "
                            "tanımlı görünüyor — bot mesaj "
                            "almıyor olabilir",
                    "action": "botlar"})
                break
            if not st.get("last_update") and st.get("updates", 0) == 0:
                # hiç aktivite yok — bot ya yeni ya da ölü
                if time.time() - float(b.get("created") or 0) > 86400:
                    items.append({
                        "icon": "🤖",
                        "text": f"{b.get('name')} 24s+ sessiz — "
                                "poller çalışıyor mu kontrol "
                                "edeyim mi?",
                        "action": "botlar"})
                    break
    except Exception:
        pass

    # 3n) Yedekleme sağlığı — ardışık başarısızlık veya 14g+ eski
    # yedek → botlar paneline yönlendir.
    try:
        from marjio.server.routes import admin as _adm  # noqa: PLC0415
        h = _adm.backup_health()
        if h["consecutive_fails"] >= 2:
            items.append({
                "icon": "💾",
                "text": f"Son {h['consecutive_fails']} yedekleme "
                        "başarısız — disk/izin sorunu olabilir",
                "action": "botlar"})
        elif h["last_backup_ts"] and \
                time.time() - h["last_backup_ts"] > 14 * 86400:
            items.append({
                "icon": "💾",
                "text": "Son yedek 14+ gündür alınmadı — "
                        "kurtarma noktası öneririm",
                "action": "botlar"})
    except Exception:
        pass

    # 3o) Akıllı kurtarma noktası — son snapshot 7g+ eskiyse ve
    # bugün aktivite varsa, değişikliklerden önce geri dönüş
    # noktası alınmasını öner.
    try:
        from marjio.core import snapshots as _snaps  # noqa: PLC0415
        snaps = _snaps._load()
        if snaps:
            newest = max(float(s.get("ts") or 0) for s in snaps)
        else:
            newest = 0.0
        if time.time() - newest > 7 * 86400:
            day_ago = time.time() - 86400
            active_today = any(
                float(e.get("ts") or 0) >= day_ago
                for e in journal.tail(300))
            if active_today:
                items.append({
                    "icon": "🛡",
                    "text": "Son snapshot 7+ gündür alınmadı — "
                            "kurtarma noktası alayım mı?",
                    "action": "snapshot_kurtar"})
    except Exception:
        pass

    # 3p) Ajan çalışması sağlığı — takılan run, devam hakkı olan
    # kesilmiş run ve tekrarlayan hata deseni. runs deposu bellekte
    # ucuz; liste çağrısı tek sefer yapılır.
    try:
        from marjio.core import agentruns as _ar  # noqa: PLC0415
        _now = time.time()
        _runs = _ar.runs.list(limit=100) or []
        # Takılan run — 'running' ama son adım/başlangıç 15 dk+
        # sessiz (meşru uzun işler nadiren bu kadar sessiz kalır).
        _stuck = None
        for _r in _runs:
            if _r.get("status") != "running":
                continue
            _steps = [s for s in (_r.get("progress") or [])
                      if isinstance(s, dict)]
            _last = max(
                [float(s.get("ts") or 0) for s in _steps]
                + [float(_r.get("created_at") or 0)])
            if _now - _last > 900:
                _stuck = (_r, int((_now - _last) / 60))
                break
        if _stuck:
            _r, _mins = _stuck
            items.append({
                "icon": "🧭",
                "text": f"Çalışma {_mins} dk'dır sessiz — "
                        f"'{str(_r.get('message') or '')[:40]}' "
                        "kontrol edeyim mi?",
                "action": "isler", "run_id": _r.get("id")})
        # Kesilmiş + devam hakkı kalan run — tek tıkla resume.
        _intr = next((r for r in _runs
                      if r.get("status") == "interrupted"
                      and int(r.get("resume_count") or 0) < 2), None)
        if _intr:
            items.append({
                "icon": "▶️",
                "text": "Kesilen çalışma devam ettirilebilir: "
                        f"'{str(_intr.get('message') or '')[:40]}'",
                "action": "run_resume",
                "run_id": _intr.get("id"),
                "prompt": str(_intr.get("message") or "")[:300]})
        # Desen bazlı hata — son 7 günde aynı hata metni 3+ failed
        # run'da tekrar ettiyse onarım kuyruğuna öner.
        _errs: dict[str, int] = {}
        _week = _now - 7 * 86400
        for _r in _runs:
            if _r.get("status") != "failed":
                continue
            if float(_r.get("created_at") or 0) < _week:
                continue
            _e = str(_r.get("error") or "").strip()[:80]
            if len(_e) >= 8:
                _errs[_e] = _errs.get(_e, 0) + 1
        _top = max(_errs.items(), key=lambda kv: kv[1],
                   default=(None, 0))
        if _top[1] >= 3:
            items.append({
                "icon": "🛠",
                "text": f"Aynı hata {_top[1]} çalışmada tekrar etti "
                        f"({_top[0][:50]}) — onarım kuyruğuna "
                        "alalım mı?",
                "action": "onarim_kuyrugu",
                "repair_prompt":
                    "Tekrarlayan ajan hatasını incele: "
                    f"'{_top[0]}' — kök nedeni bul, minimal güvenli "
                    "düzeltmeyi uygula; test varsa çalıştırıp "
                    "doğrula. Değişiklikleri açıkla."})
    except Exception:
        pass

    # 4) Gün/saat bazlı
    if today.weekday() == 0:
        items.append({"icon": "📊", "text": "Haftalık rapor",
                      "prompt": "/ozet"})
    elif today.weekday() >= 5:
        items.append({"icon": "🎉", "text": "Hafta sonu — "
                                  "proje dışı bir şey yapalım mı?",
                      "prompt": "bugün için eğlenceli bir önerin var mı?"})
    if time.localtime().tm_hour >= 21:
        items.append({"icon": "🌙", "text": "Gün kapanışı",
                      "prompt": "bugün yarım kalan iş var mı?"})

    items = items[:5]
    _suggest_cache["t"], _suggest_cache["items"] = now, items
    return items


def _proactive_context() -> list[str]:
    """Faz 17 — tek taramada toplanan proaktif bağlam satırları.

    Takvim (bugünkü program + özel gün) + hava + bekleyen onaylar +
    yarım kalan checkpoint görevleri. Brifing ve /api/proactive
    tarafından kullanılır; tüm kaynaklar bağımsız try/except'te.
    """
    return [i["text"] for i in _proactive_items()]

def _unfinished_checkpoints(limit: int = 4) -> list[str]:
    """Konuşma arşivindeki checkpoint meta'larından yarım görevleri
    toplar (yeniden eskiye, tekil)."""
    tasks: list[str] = []
    seen: set[str] = set()
    try:
        for c in reversed(conversations.all_raw()):
            for m in reversed((c.get("messages") or [])[-30:]):
                ck = (m.get("meta") or {}).get("checkpoint")
                if ck:
                    if isinstance(ck, dict):
                        t = str(ck.get("task") or "")[:80]
                        pj = ck.get("project")
                        if pj:
                            t = f"{t} [{pj}]"
                    else:
                        t = str(ck)[:80]
                    if t and t not in seen:
                        seen.add(t)
                        tasks.append(t)
                    break
            if len(tasks) >= limit:
                break
    except Exception:
        pass
    return tasks

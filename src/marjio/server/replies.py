"""Yanıt üreticileri — app.py'den çıkarıldı (v2.1.10 bölünmesi).

_checkpoint_reply / _brief_reply / _report_reply / _model_status_reply
burada yaşar; app deyimlerine AppObjectProxy ile geç bağlanılır.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from marjio.server._app_proxy import bind

bind([
    "journal", "workspaces", "tools", "ToolCallIn", "_TOOL_MAP",
    "_format_tool_result", "_PENDING_LOCK", "_pending_tools",
    "_pending_save", "_test_stats", "persona", "DATA",
    "settings", "llm", "_active_model", "_proactive_context",
    "_unfinished_checkpoints",
], globals())


def _checkpoint_reply(arg: str, project_id: str | None = None):
    """`/checkpoint [repo]` — git reposunda otomatik commit noktası.

    Önce salt-okunur git status ile değişiklik var mı bakar; temizse
    komut çalıştırmaz. Değişiklik varsa `git add -A && git commit`
    run_command üzerinden → RUN_COMMAND politika kapısından geçer,
    kısıtlı modda onay ister.
    """
    repo = (arg or "").strip() or "."
    if project_id:
        p = workspaces.get(project_id)
        if p and not re.match(r"^([A-Za-z]:[\\/]|\\\\)", repo):
            repo = str(Path(p["root_path"]) / repo)
    st = tools.git(repo, "status", extra="--porcelain")
    if not st.ok:
        return {"reply": f"Git deposu değil veya erişilemedi: {repo}\n"
                         f"{(st.data.get('output') or st.data.get('error') or '')[:300]}",
                "backend": "arac"}
    if not (st.data.get("output") or "").strip():
        return {"reply": f"✅ `{repo}` temiz — commit'lenecek değişiklik yok.",
                "backend": "arac"}
    ts = time.strftime("%Y-%m-%d %H:%M")
    from marjio.core.tools import _git_exe
    git = _git_exe() or "git"
    g = f'"{git}"' if " " in git else git
    cmd = (f'{g} -C "{repo}" add -A && '
           f'{g} -C "{repo}" commit -m "Marjio checkpoint {ts}"')
    body = ToolCallIn(tool="run_command", command=cmd)
    result = _TOOL_MAP["run_command"](tools, body)
    out = _format_tool_result(result)
    if result.data.get("pending_approval"):
        with _PENDING_LOCK:
            _pending_tools.append({
                "tool": "run_command", "command": cmd, "_ts": time.time(),
                "reason": str(result.data.get("reason") or "")[:300],
                "risk": str(result.data.get("risk")
                            or result.data.get("location_class") or "")[:60],
                "rule": str(result.data.get("policy_rule") or "")[:120]})
            _pending_save()
        out += (f"\n_(bekleyen onay: {len(_pending_tools)} — "
                "`/onay` onaylar)_")
    journal.append("system", f"Git checkpoint: {repo}",
                   data={"repo": repo, "ok": result.ok})
    return {"reply": f"💾 Checkpoint → `{repo}`\n{out}",
            "backend": "arac", "tool": result.to_dict()}


def _weekly_digest() -> list[str]:
    """Pazartesi brifingine eklenen kompakt haftalık özet —
    profil (konular + rutinler + tercihler), 7 günlük aktivite
    ve yarım kalan işler. Tüm kaynaklar bağımsız try/except."""
    lines: list[str] = ["", "### 🗓 Haftalık özet", ""]
    try:
        from marjio.core import userprofile  # noqa: PLC0415
        kw = userprofile.top_keywords(6)
        if kw:
            lines.append("- **Yoğun konular:** " + ", ".join(
                f"{w}({c})" for w, c in kw))
        ruts = userprofile.routines()
        if ruts:
            lines.append("- **Rutinler:** " + " · ".join(ruts[:3]))
        st = userprofile.status()
        if st.get("facts"):
            lines.append(f"- **Kayıtlı tercihler:** {st['facts']} adet")
        # Zaman serisi trendi — bu hafta geçen haftaya göre artan
        # konular (haftalık kw kovalarından)
        trend = userprofile.weekly_trend(3)
        if trend:
            lines.append("- **📈 Trend:** bu hafta " + ", ".join(
                f"**{w}**({c}×)" for w, c, _pc in trend)
                + " konuşuldu")
    except Exception:  # noqa: BLE001
        pass
    try:
        week_ago = time.time() - 7 * 86400
        entries = [e for e in journal.tail(8000)
                   if e.get("ts", 0) > week_ago]
        chats = sum(1 for e in entries if e.get("kind") == "chat")
        files = sum(1 for e in entries
                    if e.get("kind") == "file_change")
        appr = sum(1 for e in entries if e.get("kind") == "approval")
        errs = sum(1 for e in entries
                   if "hata" in str(e.get("summary", "")).lower()
                   or "başarısız" in str(e.get("summary", "")).lower())
        lines.append(f"- **Bu hafta:** {chats} sohbet · "
                     f"{files} dosya değişikliği · {appr} onay · "
                     f"{errs} hata kaydı")
    except Exception:  # noqa: BLE001
        pass
    try:
        tasks = _unfinished_checkpoints(3)
        if tasks:
            lines.append("- **⏸ Yarım işler:** "
                         + " · ".join(t[:60] for t in tasks))
    except Exception:  # noqa: BLE001
        pass
    return lines


def _brief_reply() -> dict:
    """Son 24 saatin özeti — günlük brifing (proaktif bağlam +
    sohbet sayısı, dosya değişiklikleri, politika kararları,
    medya işleri, hatalar)."""
    day_ago = time.time() - 86400
    entries = [e for e in journal.tail(3000) if e.get("ts", 0) > day_ago]
    chats = [e for e in entries if e.get("kind") == "chat"]
    changes = [e for e in entries if e.get("kind") == "file_change"]
    decisions = [e for e in entries if e.get("kind") == "policy_decision"]
    approvals = [e for e in entries if e.get("kind") == "approval"]
    models_ev = [e for e in entries if e.get("kind") == "model"]
    errors = [e for e in entries
              if "hata" in str(e.get("summary", "")).lower()
              or "başarısız" in str(e.get("summary", "")).lower()
              or "reddedildi" in str(e.get("summary", "")).lower()]

    lines = ["## 📋 Brifing", ""]
    pro = _proactive_context()
    if pro:
        lines += pro + [""]
    lines += ["### Son 24 saat", ""]
    lines.append(f"- 💬 Sohbet: **{len(chats)}** mesaj")
    lines.append(f"- 📝 Dosya değişikliği: **{len(changes)}**")
    lines.append(f"- 🛡 Politika kararı: **{len(decisions)}**"
                 + (f" · onay: {len(approvals)}" if approvals else ""))
    if models_ev:
        lines.append(f"- 🤖 Model olayları: {len(models_ev)}")
    if errors:
        lines.append(f"- ⚠ Dikkat çeken: {len(errors)}")

    if changes:
        lines += ["", "**Son dosya işlemleri:**"]
        for e in changes[-8:]:
            when = time.strftime("%H:%M", time.localtime(e["ts"]))
            lines.append(f"- `{when}` {e.get('summary', '')[:100]}")
    if errors:
        lines += ["", "**Dikkat gerektirenler:**"]
        for e in errors[-5:]:
            when = time.strftime("%H:%M", time.localtime(e["ts"]))
            lines.append(f"- `{when}` {e.get('summary', '')[:100]}")
    # Pazartesi → haftalık kişisel rapor bölümü
    if time.localtime().tm_wday == 0:
        try:
            lines += _weekly_digest()
        except Exception:  # noqa: BLE001
            pass
    # Opt-in model yorumu: deterministik olguları modele yorumlatır.
    # Model yeni bilgi ÜRETEMEZ — sadece verilen metni 2-3 cümleyle
    # özetler; her türlü hatada sessizce deterministik brifing döner.
    if settings.get("chat", "brief_llm", False):
        try:
            st = llm.status()
            if st.get("reachable"):
                facts = "\n".join(lines)
                r = llm.chat([
                    {"role": "system", "content":
                     "Sen bir brifing yorumcususun. Sana verilen "
                     "gerçekleri 2-3 kısa Türkçe cümleyle yorumla. "
                     "Yeni bilgi, sayı veya iddia EKLEME; sadece "
                     "verilenleri yorumla. Liste/kod kullanma."},
                    {"role": "user", "content": facts}])
                note = str(r.get("reply", "")).strip() \
                    if r.get("ok") else ""
                if note and len(note) < 800 \
                        and not note.startswith("Model hatası"):
                    lines += ["", "💬 **Model yorumu:**", "",
                              note]
        except Exception:
            pass

    journal.append("system", "Günlük brifing istendi (/ozet)")
    return {"reply": "\n".join(lines), "backend": "orchestrator"}


def _report_reply(days: int = 7) -> dict:
    """`/rapor [gün]` — son N günün markdown aktivite raporu.

    data/reports/ altına dosya olarak da yazılır.
    """
    days = max(1, min(days, 90))
    since = time.time() - days * 86400
    entries = [e for e in journal.tail(60000) if e.get("ts", 0) > since]
    kinds: dict[str, int] = {}
    for e in entries:
        k = e.get("kind", "?")
        kinds[k] = kinds.get(k, 0) + 1

    # proje bazlı aktivite (journal data.project_id varsa)
    per_project: dict[str, int] = {}
    for e in entries:
        pid = (e.get("data") or {}).get("project_id")
        if pid:
            per_project[pid] = per_project.get(pid, 0) + 1
    proj_names = {p["id"]: p["name"] for p in workspaces.list_projects()}

    # aktif günler (en az 1 kayıt olan günler)
    day_counts: dict[str, int] = {}
    for e in entries:
        d = time.strftime("%Y-%m-%d", time.localtime(e["ts"]))
        day_counts[d] = day_counts.get(d, 0) + 1

    # test istatistikleri
    ts = _test_stats()
    # persona öğrenmeleri
    p_counts = {"marjio": len(persona.entries("marjio")),
                "user": len(persona.entries("user")),
                "world": len(persona.entries("world"))}

    since_lbl = time.strftime("%d.%m.%Y",
                              time.localtime(since))
    lines = [f"# 📊 Marjio Aktivite Raporu — son {days} gün",
             f"_({since_lbl} → {time.strftime('%d.%m.%Y')})_", ""]
    lines.append("## Özet")
    lines.append("")
    for k in ("chat", "file_change", "policy_decision", "approval",
              "tool", "media", "model", "reminder", "system"):
        if kinds.get(k):
            lines.append(f"- **{k}**: {kinds[k]}")
    lines.append(f"- **Toplam kayıt**: {len(entries)}")
    if day_counts:
        busiest = max(day_counts.items(), key=lambda x: x[1])
        lines.append(f"- **En yoğun gün**: {busiest[0]} ({busiest[1]} kayıt)")
        lines.append(f"- **Aktif gün sayısı**: {len(day_counts)}")
    if ts.get("runs"):
        lines.append(f"- **Testler**: {ts['passed']}/{ts['total']} geçti "
                     f"({ts['failed']} hata, {ts['runs']} koşu)")
    lines.append(f"- **Öğrenilenler**: {sum(p_counts.values())} "
                 f"(marjio {p_counts['marjio']} · sen {p_counts['user']} "
                 f"· dünya {p_counts['world']})")

    if per_project:
        lines += ["", "## Proje bazlı aktivite"]
        for pid, n in sorted(per_project.items(),
                             key=lambda x: -x[1])[:10]:
            lines.append(f"- **{proj_names.get(pid, pid[:8])}**: {n} kayıt")

    # günlük dağılım (son 14 gün)
    lines += ["", "## Günlük aktivite"]
    for d in sorted(day_counts)[-14:]:
        bar = "█" * min(20, day_counts[d] // 5)
        lines.append(f"- `{d}` {day_counts[d]:4d} {bar}")

    # hatalar
    errors = [e for e in entries
              if "hata" in str(e.get("summary", "")).lower()
              or "başarısız" in str(e.get("summary", "")).lower()
              or "reddedildi" in str(e.get("summary", "")).lower()]
    if errors:
        lines += ["", "## ⚠ Dikkat çeken olaylar"]
        for e in errors[-10:]:
            when = time.strftime("%d.%m %H:%M",
                                 time.localtime(e["ts"]))
            lines.append(f"- `{when}` {e.get('summary', '')[:100]}")

    report = "\n".join(lines)
    out_dir = DATA / "reports"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / f"rapor-{time.strftime('%Y-%m-%d')}.md"
    out_path.write_text(report, encoding="utf-8")
    journal.append("system", f"Rapor üretildi: {out_path.name}",
                   data={"days": days, "entries": len(entries)})
    return {"reply": report + f"\n\n📄 Kaydedildi: `{out_path}`",
            "backend": "orchestrator"}


def _weekly_report() -> dict:
    """`/hafta` — satışa dönük tek sayfalık haftalık özet.

    Patrona/müşteriye gösterilebilir "bu hafta ne yaptım" çıktısı:
    aktivite sayıları, öne çıkan dosya işleri, konular/trend, yarım
    işler ve gelecek hafta önerileri. Her kaynak bağımsız
    try/except — biri patlarsa rapor yine üretilir.
    """
    since = time.time() - 7 * 86400
    entries = [e for e in journal.tail(60000)
               if e.get("ts", 0) > since]
    kinds: dict[str, int] = {}
    for e in entries:
        k = e.get("kind", "?")
        kinds[k] = kinds.get(k, 0) + 1

    lines = ["# 📋 Haftalık Özet — Marjio",
             f"_({time.strftime('%d.%m.%Y', time.localtime(since))} → "
             f"{time.strftime('%d.%m.%Y')})_", ""]

    # Aktivite sayıları
    lines.append("## Aktivite")
    lines.append("")
    label = {"chat": "Sohbet turu", "file_change": "Dosya değişikliği",
             "tool": "Araç çağrısı", "approval": "Onay",
             "policy_decision": "Politika kararı",
             "media": "Medya işi", "reminder": "Hatırlatma",
             "model": "Model olayı"}
    for k, n in sorted(kinds.items(), key=lambda x: -x[1]):
        if n and k in label:
            lines.append(f"- **{label[k]}**: {n}")
    lines.append(f"- **Toplam kayıt**: {len(entries)}")
    lines.append("")

    # Öne çıkan dosya işleri
    changes = [e for e in entries if e.get("kind") == "file_change"]
    if changes:
        lines.append("## Öne çıkan işler")
        lines.append("")
        seen: set[str] = set()
        for e in reversed(changes):
            s = str(e.get("summary", ""))[:90]
            key = s[:40]
            if key in seen:
                continue
            seen.add(key)
            when = time.strftime("%d.%m %H:%M",
                                 time.localtime(e["ts"]))
            lines.append(f"- `{when}` {s}")
            if len(seen) >= 8:
                break
        lines.append("")

    # Konular + trend (kullanıcı profili)
    try:
        from marjio.core import userprofile  # noqa: PLC0415
        kw = userprofile.top_keywords(6)
        trend = userprofile.weekly_trend(3)
        if kw or trend:
            lines.append("## Konular")
            lines.append("")
            if kw:
                lines.append("- **Yoğun konular:** " + ", ".join(
                    f"{w}({c})" for w, c in kw))
            if trend:
                lines.append("- **Trend:** bu hafta " + ", ".join(
                    f"**{w}**({c}×)" for w, c, _pc in trend)
                    + " konuşuldu")
            lines.append("")
    except Exception:  # noqa: BLE001
        pass

    # Test sağlığı
    try:
        ts = _test_stats()
        if ts.get("runs"):
            lines.append("## Kalite")
            lines.append("")
            lines.append(f"- **Testler**: {ts['passed']}/"
                         f"{ts['total']} geçti "
                         f"({ts['failed']} hata, {ts['runs']} koşu)")
            lines.append("")
    except Exception:  # noqa: BLE001
        pass

    # Yarım kalan işler
    try:
        tasks = _unfinished_checkpoints(5)
        if tasks:
            lines.append("## ⏸ Yarım kalan işler")
            lines.append("")
            for t in tasks:
                lines.append(f"- {t[:80]}")
            lines.append("")
    except Exception:  # noqa: BLE001
        pass

    # Öneriler — gelecek hafta için aksiyon başlıkları
    try:
        errs = [e for e in entries
                if "hata" in str(e.get("summary", "")).lower()
                or "başarısız" in str(e.get("summary", "")).lower()]
        suggestions: list[str] = []
        if errs:
            suggestions.append(
                f"{len(errs)} hata kaydı var — tekrar edenleri "
                "önceliklendir")
        pending = len(_pending_tools or [])
        if pending:
            suggestions.append(
                f"{pending} onay bekliyor — `/onay` ile temizle")
        if not kinds.get("file_change"):
            suggestions.append(
                "Bu hafta dosya değişikliği yok — somut bir hedef "
                "seç (örn. bir rapor/özellik)")
        if suggestions:
            lines.append("## 💡 Gelecek hafta")
            lines.append("")
            for s in suggestions[:5]:
                lines.append(f"- {s}")
            lines.append("")
    except Exception:  # noqa: BLE001
        pass

    report = "\n".join(lines).rstrip() + "\n"
    out_dir = DATA / "reports"
    out_dir.mkdir(exist_ok=True)
    out_path = out_dir / f"haftalik-{time.strftime('%Y-%m-%d')}.md"
    out_path.write_text(report, encoding="utf-8")
    journal.append("system", "Haftalık özet üretildi (/hafta)",
                   data={"entries": len(entries)})
    return {"reply": report + f"\n📄 Kaydedildi: `{out_path}`",
            "backend": "orchestrator"}


def _model_status_reply() -> dict:
    """llama-server + aktif model durumunu özetler."""
    st = llm.status()
    active = _active_model(prefer_chat=True)
    loaded = st.get("loaded_model")
    active_txt = active.name if active else "(seçilmedi)"
    if st.get("reachable") or st.get("running"):
        name = Path(loaded).name if loaded else "bilinmiyor"
        reply = (f"llama-server çalışıyor; bellekteki model: `{name}`\n"
                 f"Seçili aktif model: **{active_txt}**")
        if loaded and active and Path(loaded).name.lower() \
                != Path(active.path).name.lower():
            reply += ("\n_Not: bellektekiler farklı — ilk mesajda "
                      "seçili model yüklenir._")
    else:
        reply = ("llama-server şu an kapalı — model bellekte yüklü değil. "
                 f"Seçili aktif model: **{active_txt}**; ilk mesajınızda "
                 "otomatik yüklenir (~birkaç dakika sürebilir).")
    return {"reply": reply, "backend": "llama.cpp"}



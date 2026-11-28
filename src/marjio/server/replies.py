"""Yanıt üreticileri — app.py'den çıkarıldı (v2.1.10 bölünmesi).

_checkpoint_reply / _brief_reply / _report_reply / _model_status_reply
burada yaşar; app deyimlerine AppObjectProxy ile geç bağlanılır.
"""

from __future__ import annotations

import json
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


def _wt_gate() -> str | None:
    """Worktree özelliği Mimar+ seviyesinde açılır; altındaysa
    seviye + gerekli XP'yi söyleyen mesaj döner."""
    try:
        from marjio.core import character  # noqa: PLC0415
        info = character.level_info()
    except Exception:  # noqa: BLE001 — seviye okunamazsa izin ver
        return None
    if int(info.get("level_idx") or 0) >= 3:
        return None
    nxt = info.get("next_xp")
    return ("🔒 Worktree izolasyonu **Mimar** seviyesinde açılır "
            f"(şu an: {info.get('level')}, {info.get('xp')} XP). "
            + (f"Sonraki basamak: {info.get('next_level')} — "
               f"{nxt} XP." if nxt else ""))


def _wt_reply(arg: str, project_id: str | None = None):
    """`/wt` — git worktree izolasyonu (Mimar+).

    `/wt` liste · `/wt baslat <ad> [görev] [repo]` · `/wt bitir <ad>`
    (merge) · `/wt iptal <ad>` (sil) · `/wt kapat` (yönlendirmeyi durdur).
    """
    from marjio.core import worktree as _wt  # noqa: PLC0415
    gate = _wt_gate()
    if gate:
        return {"reply": gate, "backend": "arac"}
    parts = (arg or "").strip().split(None, 2)
    sub = (parts[0] if parts else "").lower()
    rest = parts[1] if len(parts) > 1 else ""
    task = parts[2] if len(parts) > 2 else ""

    def _fmt(res: dict) -> dict:
        if res.get("pending_approval"):
            with _PENDING_LOCK:
                _pending_tools.append({
                    "tool": "run_command",
                    "command": res.get("command") or "",
                    "_ts": time.time(),
                    "reason": str(res.get("reason") or "")[:300]})
                _pending_save()
            return {"reply": f"⏳ {res.get('hint') or 'Onay bekliyor'}\n"
                             "_(bekleyen onay — `/onay` onaylar)_",
                    "backend": "arac"}
        if not res.get("ok"):
            return {"reply": f"⚠️ {res.get('error') or 'İşlem başarısız'}",
                    "backend": "arac"}
        journal.append("system", f"Worktree: {sub} {rest}"[:120],
                       data={"sub": sub, "name": rest[:40]})
        return {"reply": _wt_fmt_result(sub, res), "backend": "arac"}

    if sub in ("", "liste", "list", "durum"):
        items = _wt.list_all()
        act = _wt.active()
        if not items:
            return {"reply": "Aktif worktree yok. Başlatmak için "
                             "`/wt baslat <ad> [görev]` yaz.",
                    "backend": "arac"}
        lines = ["🌿 Worktree'ler:"]
        for it in items:
            mark = "🟢 aktif" if it.get("active") and not it.get("merged") \
                else ("✅ merge" if it.get("merged") else "⚪")
            lines.append(f"- `{it['name']}` {mark} — {it.get('branch','?')}"
                         + (f" · {it.get('task','')[:60]}"
                            if it.get("task") else ""))
        return {"reply": "\n".join(lines), "backend": "arac"}

    if sub in ("kapat", "kapa", "deactivate"):
        return _fmt(_wt.deactivate())

    if sub in ("baslat", "start", "yeni", "new"):
        name = rest.split(None, 1)[0] if rest else ""
        task_txt = rest.split(None, 1)[1] if rest and " " in rest else ""
        repo = "."
        if project_id:
            p = workspaces.get(project_id)
            if p:
                repo = p["root_path"]
        if task:
            task_txt = (task_txt + " " + task).strip()
        if not name:
            return {"reply": "Kullanım: `/wt baslat <ad> [görev]`\n"
                             "Ör: `/wt baslat odeme-api ödeme endpoint'i "
                             "ve testlerini yaz`", "backend": "arac"}
        return _fmt(_wt.begin(tools, repo, name, task_txt))

    if sub in ("bitir", "merge", "uygula"):
        if not rest:
            return {"reply": "Kullanım: `/wt bitir <ad>` — worktree'deki "
                             "işi ana dala merge eder.", "backend": "arac"}
        return _fmt(_wt.merge(tools, rest.split()[0]))

    if sub in ("iptal", "sil", "discard", "abort"):
        if not rest:
            return {"reply": "Kullanım: `/wt iptal <ad>` — worktree'yi ve "
                             "branch'i siler (değişiklikler gider).",
                    "backend": "arac"}
        return _fmt(_wt.discard(tools, rest.split()[0]))

    return {"reply": "Kullanım: `/wt` liste · `/wt baslat <ad> [görev]`"
                     " · `/wt bitir <ad>` · `/wt iptal <ad>`"
                     " · `/wt kapat`", "backend": "arac"}


def _wt_fmt_result(sub: str, res: dict) -> str:
    name = res.get("name", "?")
    if sub in ("baslat", "start", "yeni", "new"):
        return (f"🌿 Worktree açıldı: `{name}`\n"
                f"- Repo: `{res.get('repo')}`\n"
                f"- Worktree: `{res.get('wt_path')}`\n"
                f"- Branch: `{res.get('branch')}`\n"
                "Artık bu repo'daki dosya yazma/düzenleme/okuma "
                "işlemleri worktree kopyasında yapılır — ana ağaç "
                "temiz kalır. Bitirmek için `/wt bitir "
                f"{name}`, vazgeçmek için `/wt iptal {name}`.")
    if sub in ("bitir", "merge", "uygula"):
        return (f"✅ `{name}` merge edildi → `{res.get('repo')}`\n"
                "Worktree ve branch temizlendi; aktif yönlendirme "
                "kapatıldı.")
    if sub in ("iptal", "sil", "discard", "abort"):
        return f"🗑 `{name}` worktree'si ve branch'i silindi."
    if sub in ("kapat", "kapa", "deactivate"):
        return (f"🔌 `{name}` için worktree yönlendirmesi kapatıldı — "
                "dosyalar worktree dizininde duruyor "
                "(`/wt bitir` ile merge edebilirsin).")
    return f"✅ {name}"


def _dod_reply(arg: str, project_id: str | None = None):
    """`/dod` — DoD hedefleri (Efsane+ genel koşul döngüsü).

    `/dod` liste · `/dod <ad> | <koşul> | <hedef>` yeni hedef ·
    `/dod dur <ad>` durdur · `/dod sil <ad>` sil.
    Koşul DSL: `pytest` | `dosya <yol>` | `icerik <yol> <metin>` |
    `komut <cmd>`.
    """
    from marjio.core import dod as _dod  # noqa: PLC0415
    a = (arg or "").strip()
    low = a.lower()
    if low in ("", "liste", "list", "durum"):
        goals = _dod.list_goals()
        lines = ["🎯 DoD hedefleri:"]
        if not goals:
            lines.append("- (yok) — `/dod <ad> | <koşul> | <hedef>`")
        for g in goals:
            mark = {"active": "🟢", "done": "✅", "failed": "❌",
                    "stopped": "⏹"}.get(g.get("status"), "?")
            lines.append(
                f"- `{g['id']}` {mark} {g.get('status')} — "
                f"{g.get('goal','')[:70]}\n"
                f"  koşul: `{g.get('cond_text','')}` · "
                f"tur: {g.get('iters',0)}/{_dod.MAX_GOAL_ITERS}")
        return {"reply": "\n".join(lines), "backend": "arac"}
    first = low.split(None, 1)[0]
    if first in ("dur", "durdur", "stop") and len(a.split()) > 1:
        gid = a.split(None, 1)[1].split()[0].strip()
        r = _dod.stop_goal(gid)
        return {"reply": (f"⏹ `{gid}` durduruldu." if r.get("ok")
                          else f"⚠️ {r.get('error')}"),
                "backend": "arac"}
    if first in ("sil", "delete", "kaldir") and len(a.split()) > 1:
        gid = a.split(None, 1)[1].split()[0].strip()
        r = _dod.stop_goal(gid, remove=True)
        return {"reply": (f"🗑 `{gid}` silindi." if r.get("ok")
                          else f"⚠️ {r.get('error')}"),
                "backend": "arac"}
    if "|" not in a:
        return {"reply": "Kullanım: `/dod <ad> | <koşul> | <hedef>`\n"
                         "Koşul DSL: `pytest` · `dosya <yol>` · "
                         "`icerik <yol> <metin>` · `komut <cmd>`\n"
                         "Ör: `/dod testler | pytest | tüm testler "
                         "yeşil olsun`", "backend": "arac"}
    parts = [p.strip() for p in a.split("|")]
    if len(parts) < 2:
        return {"reply": "En az ad + koşul gerekli: "
                         "`/dod <ad> | <koşul> [| <hedef>]`",
                "backend": "arac"}
    name = parts[0]
    cond = parts[1]
    goal = parts[2] if len(parts) > 2 else name
    root = "."
    if project_id:
        p = workspaces.get(project_id)
        if p:
            root = p["root_path"]
    res = _dod.add_goal(name, cond, goal,
                        project_id=project_id, root=root)
    if res.get("locked"):
        return {"reply": f"🔒 {res['error']}", "backend": "arac"}
    if not res.get("ok"):
        return {"reply": f"⚠️ {res['error']}", "backend": "arac"}
    return {"reply": (f"🎯 DoD hedefi kuruldu: `{res['id']}`\n"
                      f"- Koşul: `{cond}`\n"
                      f"- Hedef: {goal[:120]}\n"
                      f"- Kök: `{root}`\n"
                      f"- Sınırlar: { _dod.MAX_GOAL_ITERS} tur / "
                      f"{_dod.GOAL_TTL // 60} dk / "
                      f"{_dod.PROGRESS_WINS} ilerlemesiz turda durur.\n"
                      "Scheduler her 30 sn'de kontrol eder; koşul "
                      "sağlanınca ✅ done olur."),
            "backend": "arac"}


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

    # Karakter ilerlemesi + rutin çalışmaları
    try:
        from marjio.core import character as _ch  # noqa: PLC0415
        ci = _ch.level_info()
        week_xp = sum(int(e.get("xp") or 0)
                      for e in ci.get("recent", [])
                      if float(e.get("ts") or 0) > since)
        lines.append("## Karakter")
        lines.append("")
        lines.append(f"- **Seviye**: {ci.get('level')} "
                     f"({ci.get('xp')} XP toplam, bu hafta +{week_xp})")
        lines.append(f"- **Form**: %{ci.get('form')}")
        try:
            rh = json.loads((DATA / "routine_history.json")
                            .read_text(encoding="utf-8"))
            runs = ok_runs = 0
            for h in (rh or {}).values():
                for it in (h.get("history") or []):
                    if float(it.get("ts") or 0) > since:
                        runs += 1
                        ok_runs += 1 if it.get("ok") else 0
            if runs:
                lines.append(f"- **Rutinler**: {runs} çalışma "
                             f"({ok_runs} başarılı)")
        except Exception:  # noqa: BLE001
            pass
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



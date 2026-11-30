"""Onay bekleyen araç çağrıları kuyruğu — app.py'den çıkarıldı (v2.2.5).

app.py'de kalanlar: `_pending_tools` (liste), `_PENDING_LOCK`,
`_PENDING_FILE` — testler ve conftest bunları `srv.*` üzerinden
yamalar; buradaki fonksiyonlar AppObjectProxy ile çağrı anında
app'e bağlanır. Liste asla yeniden bağlanmaz: tüm mutasyonlar
yerinde yapılır (clear/extend/pop) ki app'teki referans geçerli
kalsın.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from marjio.server._app_proxy import bind

bind([
    "_PENDING_FILE", "_pending_tools", "_PENDING_LOCK",
    "reminders", "_notify", "social", "content_pipeline",
    "ToolCallIn", "_TOOL_MAP", "tools", "_format_tool_result",
], globals())

_PENDING_TTL_S = 30 * 60          # 30 dk sonra bekleyen onaylar düşer
_PENDING_LAST_COUNT = 0


def _pending_load() -> None:
    """Restart'ta kaybolmasın diye bekleyen onayları diskten yükle."""
    try:
        raw = json.loads(_PENDING_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            with _PENDING_LOCK:
                keep = [p for p in raw
                        if isinstance(p, dict)
                        and time.time() - float(
                            p.get("_ts", 0)) < _PENDING_TTL_S]
                _pending_tools.clear()
                _pending_tools.extend(keep)
    except (OSError, ValueError):
        pass


def _pending_save() -> None:
    global _PENDING_LAST_COUNT
    with _PENDING_LOCK:
        # Aynı çağrının tekrar enqueue'u tek karta indirgenir —
        # saha vakası: kullanıcı 'onayla' yazınca model aracı
        # tekrar çağırdı ve aynı delete_path için İKİ pending
        # oluştu ('2 onaylı işlem' aynı hatayı iki kez denedi).
        try:
            seen: set[str] = set()
            keep_idx = []
            for i, p in enumerate(_pending_tools):
                if not isinstance(p, dict):
                    keep_idx.append(i)
                    continue
                key_src = {k: v for k, v in p.items()
                           if k != "_ts"}
                key = json.dumps(key_src, ensure_ascii=False,
                                 sort_keys=True, default=str)
                if key in seen:
                    continue
                seen.add(key)
                keep_idx.append(i)
            if len(keep_idx) != len(_pending_tools):
                _pending_tools[:] = [_pending_tools[i]
                                     for i in keep_idx]
        except Exception:  # noqa: BLE001 — dedupe asla kaybı engellemez
            pass
        try:
            # _PENDING_FILE AppObjectProxy olabilir — replace gerçek
            # Path ister; proxy'de parent/name üzerinden çöz.
            dst = _PENDING_FILE
            if not isinstance(dst, Path):
                dst = dst.parent / dst.name
            tmp = dst.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(list(_pending_tools), ensure_ascii=False,
                           indent=1),
                encoding="utf-8")
            tmp.replace(dst)
        except OSError:
            pass
        # Yeni onay kuyruğa girdiğinde kullanıcıyı haberdar et —
        # uygulama kapalı/odakta değilken bile Windows toast +
        # uygulama bildirimi.
        n = len(_pending_tools)
        if n > _PENDING_LAST_COUNT and n > 0:
            try:
                reminders.notify(
                    "🔐 Onay bekliyor",
                    f"{n} işlem onayınızı bekliyor — sohbette `/onay` "
                    "onaylar, `/reddet` reddeder.", kind="approval")
                _notify.toast("Marjio",
                              f"{n} onay bekliyor — /onay veya /reddet")
            except Exception:
                pass
        _PENDING_LAST_COUNT = n


def _pending_prune() -> int:
    """Süresi dolmuş onayları düşür; düşen sayısını döndür."""
    with _PENDING_LOCK:
        now = time.time()
        keep = [p for p in _pending_tools
                if now - float(p.get("_ts", now)) < _PENDING_TTL_S]
        n = len(_pending_tools) - len(keep)
        if n:
            _pending_tools.clear()
            _pending_tools.extend(keep)
            _pending_save()
        return n


def _exec_pending_kw(kw: dict) -> str:
    """Tek bir bekleyen işlemi onaylayıp çalıştırır; özet satırı döner."""
    if kw.get("kind") == "reminder":
        try:
            r = reminders.add(kw["spec"]["text"], kw["spec"]["schedule"])
            nf = reminders.next_fire(r)
            when = nf.strftime("%d.%m %H:%M") if nf else "?"
            return (f"⏰ Hatırlatma kuruldu: \"{r['text'][:80]}\" "
                    f"— sonraki: {when}")
        except Exception as e:
            return f"⚠ Hatırlatma kurulamadı: {e}"
    if kw.get("kind") == "social_post":
        try:
            from marjio.core.social.base import PostContent
            c = kw.get("content") or {}
            res = social.post(kw.get("platform") or "",
                              PostContent(
                                  text=c.get("text") or "",
                                  title=c.get("title") or "",
                                  media_paths=c.get("media_paths") or [],
                                  media_urls=c.get("media_urls") or [],
                                  kind=c.get("kind") or "post",
                                  tags=c.get("tags") or []),
                              approved=True)
            if res.ok:
                return (f"📣 Paylaşıldı: {kw.get('platform')} → "
                        f"{res.url or res.post_id}")
            return f"⚠ Paylaşım başarısız: {res.error}"
        except Exception as e:  # noqa: BLE001
            return f"⚠ Sosyal post başarısız: {e}"
    if kw.get("kind") == "content_post":
        try:
            pipe = content_pipeline
            if pipe is None:
                return "⚠ İçerik hattı kullanılamıyor."
            drafts = kw.get("drafts") or {}
            results = pipe.publish(drafts, approved=True,
                                   draft_id=kw.get("draft_id"))
            lines = []
            for p, r in results.items():
                if r.ok:
                    lines.append(f"📣 {p}: {r.url or r.post_id or 'ok'}")
                else:
                    lines.append(f"⚠ {p}: {r.error}")
            return "\n".join(lines) if lines else "⚠ Taslak yok."
        except Exception as e:  # noqa: BLE001
            return f"⚠ İçerik paylaşımı başarısız: {e}"
    body = ToolCallIn(**{**{k: v for k, v in kw.items()
                            if k not in ("kind", "spec")},
                         "approved": True})
    # S41/F13 — bozuk/eski kayıt tüm toplu onay işlemini düşürmesin.
    if body.tool not in _TOOL_MAP:
        return f"⚠ Bilinmeyen araç ({body.tool}) — kayıt atlandı"
    result = _TOOL_MAP[body.tool](tools, body)
    # PLAN-3.0 Faz 3.1 — onay örüntüsü öğrenimi: onaylanan kalıp
    # sayılır; yeterince tekrarlanırsa SERBEST modda otomatik geçer.
    try:
        from marjio.core import approval_patterns as _ap  # noqa: PLC0415
        _ap.record_tool(body.tool,
                        getattr(body, "path", None)
                        or getattr(body, "command", None) or "",
                        approved=True)
    except Exception:
        pass
    return _format_tool_result(result)


def _approve_pending() -> str:
    """Kuyruktaki tüm bekleyen işlemleri onaylar; özet metin döner."""
    with _PENDING_LOCK:
        _pending_prune()
        if not _pending_tools:
            return ("Onay bekleyen bir işlem yok. `/yardim` ile "
                    "komutlara bakabilirsiniz.")
        pending = list(_pending_tools)
        _pending_tools.clear()
        _pending_save()
    lines = []
    for kw in pending:
        try:
            lines.append(_exec_pending_kw(kw))
        except Exception as exc:  # noqa: BLE001 — tek kayır toplu onayı öldürmesin
            lines.append(f"⚠ İşlem hatası: {exc}")
    head = (f"✅ {len(pending)} onaylı işlem:" if len(pending) > 1 else "")
    return head + "\n".join(lines)


def _reject_pending() -> str:
    with _PENDING_LOCK:
        _pending_prune()
        if not _pending_tools:
            return "Reddedilecek bekleyen işlem yok."
        n = len(_pending_tools)
        rejected = list(_pending_tools)
        _pending_tools.clear()
        _pending_save()
    # PLAN-3.0 Faz 3.1 — red de örüntüye işlenir (güveni sıfırlar)
    try:
        from marjio.core import approval_patterns as _ap  # noqa: PLC0415
        for kw in rejected:
            if not kw.get("kind"):
                _ap.record_tool(kw.get("tool") or "",
                                kw.get("path") or kw.get("command") or "",
                                approved=False)
    except Exception:
        pass
    return (f"{n} bekleyen işlem reddedildi." if n > 1
            else "İşlem reddedildi.")


def _pending_pop(idx: int) -> dict | None:
    """idx. bekleyen işlemi kuyruktan çıkarır (onay/red için)."""
    with _PENDING_LOCK:
        _pending_prune()
        if not (0 <= idx < len(_pending_tools)):
            return None
        kw = _pending_tools.pop(idx)
        _pending_save()
        return kw


def _pending_summary() -> list[dict]:
    """UI onay butonları için bekleyen işlemlerin özeti."""
    _pending_prune()
    out = []
    with _PENDING_LOCK:
        items = list(_pending_tools)
    for i, kw in enumerate(items):
        # O3 — neden + risk sınıfı + politika kuralı (varsa)
        why = {"reason": str(kw.get("reason") or "")[:300],
               "risk": str(kw.get("risk") or kw.get("risk_class") or "")[:60],
               "rule": str(kw.get("rule") or kw.get("policy_rule") or "")[:120],
               "diff": str(kw.get("diff") or "")[:600]}
        if kw.get("kind") == "reminder":
            spec = kw.get("spec") or {}
            out.append({"kind": "reminder", "idx": i,
                        "desc": f"⏰ {spec.get('text', '')[:100]}", **why})
        elif kw.get("kind") == "social_post":
            c = kw.get("content") or {}
            out.append({"kind": "social_post", "idx": i,
                        "platform": kw.get("platform"),
                        "desc": f"📣 {kw.get('platform')}: "
                                f"{(c.get('title') or c.get('text') or '')[:100]}",
                        **why})
        elif kw.get("kind") == "content_post":
            plats = ", ".join((kw.get("drafts") or {}).keys())
            out.append({"kind": "content_post", "idx": i,
                        "desc": f"📰 İçerik hattı: "
                                f"{str(kw.get('topic') or '')[:80]}"
                                f" → {plats}",
                        **why})
        else:
            tool_name = kw.get("tool")
            if tool_name == "browser_act":
                # Faz 5 — onay kartında neyin tıklanacağı/yazılacağı
                args = kw.get("arguments") or {}
                sel = args.get("selector") or args.get("text") or "?"
                val = (f" ← {str(args.get('value'))[:30]!r}"
                       if args.get("action") == "type" else "")
                desc = (f"🖱 {args.get('action','?')} {sel}{val} "
                        f"@ {str(kw.get('url') or '')[:80]}")[:120]
            else:
                desc = (kw.get("path") or kw.get("command")
                        or kw.get("url") or "")[:120]
            out.append({"kind": "tool", "idx": i,
                        "tool": tool_name,
                        "desc": desc, **why})
    return out

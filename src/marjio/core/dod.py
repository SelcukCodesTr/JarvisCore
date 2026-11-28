"""DoD (Definition of Done) onarım döngüsü — karakter seviyesi kapılı.

`testwatch` arka plan koşusu KIRMIZI döndüğünde ve o koşu bir kod
düzenlemesinden tetiklendiyse, Marjio'ya tek seferlik otomatik onarım
turu ateşlenir: "son test kırmızı, hatayı bul ve düzelt".

Devre kesiciler (sonsuz döngü + token yakma koruması):
- Seviye kapısı: karakter **Çırak+** olmalı (Toz'da kapalı —
  ilerleme sisteminin ilk gerçek gated özelliği).
- Proje başına günde en fazla 2 onarım turu.
- Art arda 2 onarım da kırmızı çıkarsa o gün durur (yeşil koşu
  sayacı sıfırlar).
- Aynı kök için eşzamanlı tek onarım (bellek içi kilit).

Durum: `data/dod_state.json`
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
STORE = DATA / "dod_state.json"

_lock = threading.RLock()
_running: set[str] = set()

MAX_PER_DAY = 2          # proje başına günlük onarım tavanı
MAX_FAILS = 2            # art arda başarısız onarım → gün boyu dur
MIN_LEVEL_IDX = 1        # Çırak (LEVELS[1]) ve üzeri


def _key(root: str | Path) -> str:
    return str(Path(root).resolve()) if root else ""


def _load() -> dict[str, Any]:
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _save(d: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(STORE)


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _entry(d: dict, k: str) -> dict:
    e = d.setdefault(k, {"day": "", "count": 0, "fails": 0,
                         "last_ts": 0})
    if e.get("day") != _today():
        e.update(day=_today(), count=0, fails=0)
    return e


def _level_ok() -> bool:
    try:
        from marjio.core import character as _ch  # noqa: PLC0415
        return int(_ch.level_info().get("level_idx") or 0) >= MIN_LEVEL_IDX
    except Exception:  # noqa: BLE001 — seviye okunamazsa kapalı
        return False


def note_green(root: str | Path) -> None:
    """Yeşil test koşusu — başarısızlık serisini sıfırlar."""
    k = _key(root)
    if not k:
        return
    with _lock:
        d = _load()
        e = _entry(d, k)
        e["fails"] = 0
        _save(d)


def maybe_repair(root: str | Path, *, project_id: str | None,
                 summary: str) -> str | None:
    """Kırmızı test sonrası onarım turu planlar; iş adı veya None.

    Tüm kapılar geçerse `jobs.start` ile arka plan sohbet turu
    ateşler ve journal'a not düşer."""
    if not _level_ok():
        return None
    k = _key(root)
    if not k or k in _running:
        return None
    with _lock:
        d = _load()
        e = _entry(d, k)
        if int(e["count"]) >= MAX_PER_DAY or int(e["fails"]) >= MAX_FAILS:
            return None
        e["count"] = int(e["count"]) + 1
        e["last_ts"] = time.time()
        _save(d)
        _running.add(k)

    # Test-kırma korelasyonu — son yeşilden beri değişen dosyalar
    # onarım prompt'una şüpheli listesi olarak girer.
    _susp: list = []
    try:
        from marjio.core import testwatch as _tw  # noqa: PLC0415
        _susp = ((_tw.latest(root) or {}).get("suspects") or [])[:6]
    except Exception:  # noqa: BLE001
        pass
    prompt = (
        "[Otomatik onarım — DoD] Bu projenin son test koşusu KIRMIZI: "
        f"{summary}. Önce hatayı oku (pytest çıktısındaki FAILED satırı "
        "bağlamda), sonra kodu düzelt ve `python -m pytest -q` ile "
        "doğrula. Testi geçmek için testi zayıflatma; gerçek düzeltme "
        "yap. Bitince tek cümleyle neyi düzelttiğini söyle."
        + (f" Şüpheli dosyalar (son yeşil koşudan beri değişen): "
           f"{', '.join(str(s) for s in _susp)}." if _susp else ""))

    def _go() -> None:
        try:
            from marjio.server import app as _app  # noqa: PLC0415
            body = _app.ChatIn(message=prompt, project_id=project_id)
            res = _app._persist_chat(body, _app._chat_impl(body))
            ok = not (res.get("error") or "")
            with _lock:
                d = _load()
                e = _entry(d, k)
                if ok:
                    e["fails"] = 0
                else:
                    e["fails"] = int(e["fails"]) + 1
                _save(d)
            _app.journal.append(
                "system",
                f"DoD onarım turu bitti ({'ok' if ok else 'hata'}): "
                f"{Path(k).name}",
                data={"dod": True, "ok": ok,
                      "reply": (res.get("reply") or "")[:200]})
        except Exception as ex:  # noqa: BLE001 — işçi sınırı
            with _lock:
                d = _load()
                e = _entry(d, k)
                e["fails"] = int(e["fails"]) + 1
                _save(d)
            try:
                from marjio.server import app as _app  # noqa: PLC0415
                _app.journal.append("system",
                                    f"DoD onarım hatası: {ex}",
                                    data={"dod": True, "ok": False})
            except Exception:  # noqa: BLE001
                pass
        finally:
            with _lock:
                _running.discard(k)

    from marjio.core import jobs  # noqa: PLC0415
    jid = jobs.start("dod-repair",
                     f"DoD onarım: {Path(k).name}", _go)
    try:
        from marjio.server import app as _app  # noqa: PLC0415
        _app.journal.append(
            "system",
            f"DoD onarım turu planlandı: {Path(k).name} "
            f"(test: {summary[:80]})",
            data={"dod": True, "job": jid})
    except Exception:  # noqa: BLE001
        pass
    return jid


# ── DoD v2: genel koşul döngüsü (Efsane seviyesi) ────────────────────
#
# `/dod <ad> | <koşul> | <hedef>` — koşul sağlanana kadar arka planda
# ajan turları çalışır. Koşul DSL'i (basit, deterministik):
#   pytest                      → `python -m pytest -q` rc==0 (root'ta)
#   dosya <yol>                 → dosya/klasör var
#   icerik <yol> <metin>        → dosya metni içeriyor
#   komut <cmd>                 → komut çıkış kodu 0 (politika kapılı)
#
# Devre kesiciler: MAX_GOAL_ITERS tur, GOAL_TTL saniye süre, ve
# PROGRESS_WINS kadar üst üste "ilerleme yok" (proje parmak izi
# değişmedi) → durur. Durum data/dod_goals.json.

GOALS_STORE = DATA / "dod_goals.json"
MAX_GOAL_ITERS = 8
GOAL_TTL = 45 * 60          # 45 dk üst sınır
PROGRESS_WINS = 2           # üst üste ilerlemesiz tur → dur
GOAL_LEVEL_IDX = 4          # Efsane
TURN_COOLDOWN = 120         # turlar arası en az bekleme (sn)

_goal_running: set[str] = set()


def _goals_load() -> dict[str, Any]:
    try:
        return json.loads(GOALS_STORE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _goals_save(d: dict) -> None:
    GOALS_STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = GOALS_STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(GOALS_STORE)


def parse_condition(text: str) -> dict[str, Any] | None:
    """Koşul metnini DSL'e çevirir; tanınmazsa None."""
    t = (text or "").strip()
    low = t.lower()
    if low == "pytest" or low.startswith("pytest "):
        return {"type": "pytest"}
    m = re.match(r"^dosya\s+(.+)$", low)
    if m:
        return {"type": "file", "arg": t.split(None, 1)[1].strip()}
    m = re.match(r"^icerik\s+(\S+)\s+(.+)$", low, re.S)
    if m:
        return {"type": "contains", "path": m.group(1).strip(),
                "text": m.group(2).strip()}
    m = re.match(r"^komut\s+(.+)$", low)
    if m:
        return {"type": "command", "cmd": t.split(None, 1)[1].strip()}
    return None


def _check(cond: dict[str, Any], root: Path) -> tuple[bool, str]:
    """Koşulu değerlendirir → (sağlandı mı, detay)."""
    t = cond.get("type")
    try:
        if t == "pytest":
            import subprocess  # noqa: PLC0415
            import sys as _sys  # noqa: PLC0415
            proc = subprocess.run(
                [_sys.executable, "-m", "pytest", "-q"],
                cwd=str(root), capture_output=True, text=True,
                timeout=600, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess,
                                       "CREATE_NO_WINDOW", 0))
            tail = "\n".join((proc.stdout or "").splitlines()[-3:])
            return proc.returncode == 0, tail[:300]
        if t == "file":
            p = (root / cond["arg"]).resolve()
            try:
                p.relative_to(root.resolve())
            except ValueError:
                return False, "yol root dışında"
            return p.exists(), str(p)
        if t == "contains":
            p = (root / cond["path"]).resolve()
            try:
                p.relative_to(root.resolve())
            except ValueError:
                return False, "yol root dışında"
            if not p.is_file():
                return False, f"dosya yok: {p.name}"
            ok = cond["text"] in p.read_text(
                encoding="utf-8", errors="replace")
            return ok, p.name
        if t == "command":
            from marjio.server import app as _app  # noqa: PLC0415
            r = _app.tools.run_command(cond["cmd"], cwd=str(root),
                                       timeout=120)
            if (r.data or {}).get("pending_approval"):
                return False, "komut onay bekliyor"
            return bool(r.ok), str((r.data or {}).get(
                "output") or "")[:200]
    except Exception as ex:  # noqa: BLE001 — kontrol hatası ≠ sağlandı
        return False, f"kontrol hatası: {ex}"
    return False, "bilinmeyen koşul"


def _fingerprint(root: Path) -> str:
    """İlerleme ölçüsü — git deposuysa status çıktısı, değilse
    dosya sayısı+toplam boyut (data/worktrees hariç)."""
    try:
        import subprocess  # noqa: PLC0415
        git = shutil_which_git()
        if git:
            proc = subprocess.run(
                [git, "-C", str(root), "status", "--porcelain"],
                capture_output=True, text=True, timeout=15,
                creationflags=getattr(subprocess,
                                       "CREATE_NO_WINDOW", 0))
            if proc.returncode == 0:
                return "git:" + proc.stdout
    except Exception:  # noqa: BLE001
        pass
    try:
        n, sz = 0, 0
        for f in root.rglob("*"):
            if f.is_file() and "worktrees" not in f.parts \
                    and "__pycache__" not in f.parts \
                    and ".git" not in f.parts:
                n += 1
                sz += f.stat().st_size
                if n > 5000:
                    break
        return f"fs:{n}:{sz}"
    except Exception:  # noqa: BLE001
        return ""


def shutil_which_git() -> str | None:
    import shutil  # noqa: PLC0415
    return shutil.which("git")


def goal_level_ok() -> bool:
    try:
        from marjio.core import character as _ch  # noqa: PLC0415
        return int(_ch.level_info().get("level_idx") or 0) \
            >= GOAL_LEVEL_IDX
    except Exception:  # noqa: BLE001
        return False


def add_goal(name: str, cond_text: str, goal: str, *,
             project_id: str | None, root: str | Path) -> dict[str, Any]:
    """Yeni DoD hedefi kaydeder; koşul tanınmazsa hata döner."""
    cond = parse_condition(cond_text)
    if not cond:
        return {"ok": False,
                "error": "Koşul tanınmadı. DSL: `pytest` | "
                         "`dosya <yol>` | `icerik <yol> <metin>` | "
                         "`komut <cmd>`"}
    if not goal_level_ok():
        return {"ok": False, "locked": True,
                "error": "Genel DoD döngüsü Efsane seviyesinde açılır."}
    gid = re.sub(r"[^a-z0-9_-]+", "-", (name or "").lower()
                 ).strip("-")[:30] or f"g-{int(time.time())}"
    r = Path(root).resolve()
    with _lock:
        d = _goals_load()
        d[gid] = {"goal": (goal or name or "")[:300], "cond": cond,
                  "cond_text": cond_text[:200], "project_id": project_id,
                  "root": str(r), "status": "active",
                  "iters": 0, "no_progress": 0,
                  "fp": _fingerprint(r),
                  "created": time.time(), "last_run": 0,
                  "next_run": 0, "result": ""}
        _goals_save(d)
    return {"ok": True, "id": gid, "cond": cond}


def list_goals() -> list[dict[str, Any]]:
    return [{"id": k, **v} for k, v in _goals_load().items()]


def stop_goal(gid: str, *, remove: bool = False) -> dict[str, Any]:
    with _lock:
        d = _goals_load()
        if gid not in d:
            return {"ok": False, "error": f"Hedef yok: {gid}"}
        if remove:
            d.pop(gid)
        else:
            d[gid]["status"] = "stopped"
        _goals_save(d)
    return {"ok": True, "id": gid}


def _set_status(gid: str, status: str, result: str = "") -> None:
    with _lock:
        d = _goals_load()
        if gid in d:
            d[gid]["status"] = status
            if result:
                d[gid]["result"] = result[:300]
            _goals_save(d)


def _goal_cycle(g: dict) -> None:
    """Tek hedef döngüsü (job işçisi içinde): koşul kontrolü →
    gerekirse ajan turu → ilerleme ölçümü. Scheduler'ı bloklamaz."""
    gid = g["id"]
    root = Path(g["root"])
    try:
        ok, detail = _check(g["cond"], root)
        if ok:
            _set_status(gid, "done", detail)
            _journal_goal(g, "done", detail[:120])
            return
        # TTL + iter tavanı
        now = time.time()
        if now - float(g.get("created") or now) > GOAL_TTL \
                or int(g.get("iters") or 0) >= MAX_GOAL_ITERS \
                or int(g.get("no_progress") or 0) >= PROGRESS_WINS:
            why = ("süre aşımı" if now - float(g.get("created") or now)
                   > GOAL_TTL else
                   "tur tavanı" if int(g.get("iters") or 0)
                   >= MAX_GOAL_ITERS else "ilerleme yok")
            _set_status(gid, "failed", why)
            _journal_goal(g, "failed", why)
            return
        # Ajan turu
        prompt = (
            f"[DoD hedefi — {g['goal']}] Koşul: `{g['cond_text']}` "
            f"(proje kökü: {g['root']}). Bu koşul sağlanana kadar "
            "çalış; her turda ölçülebilir ilerleme kaydet (dosya "
            "değişikliği, test sayısı, oluşturulan çıktı). Kör "
            "deneme yapma; önce durumu oku, sonra en küçük adımı "
            "uygula. Koşul sağlandığında kısa net özet ver.")
        try:
            from marjio.server import app as _app  # noqa: PLC0415
            body = _app.ChatIn(message=prompt,
                               project_id=g.get("project_id"))
            res = _app._persist_chat(body, _app._chat_impl(body))
            last_ok = not (res.get("error") or "")
            last_res = (res.get("reply") or "")[:300]
        except Exception as ex:  # noqa: BLE001
            last_ok, last_res = False, f"hata: {ex}"[:300]
        # İlerleme ölçümü — turun değiştirdiği parmak izi
        fp = _fingerprint(root)
        with _lock:
            d = _goals_load()
            if gid in d:
                gg = d[gid]
                gg["last_ok"] = last_ok
                gg["last_result"] = last_res
                if fp:
                    if fp == gg.get("fp"):
                        gg["no_progress"] = int(
                            gg.get("no_progress") or 0) + 1
                    else:
                        gg["no_progress"] = 0
                        gg["fp"] = fp
                gg["iters"] = int(gg.get("iters") or 0) + 1
                gg["last_run"] = time.time()
                gg["next_run"] = time.time() + TURN_COOLDOWN
                if int(gg.get("no_progress") or 0) >= PROGRESS_WINS:
                    gg["status"] = "stopped"
                    gg["result"] = "ilerleme yok"
                _goals_save(d)
        if _goals_load().get(gid, {}).get("status") == "stopped":
            _journal_goal(g, "stopped", "ilerleme yok")
    finally:
        _goal_running.discard(gid)


def tick() -> None:
    """Scheduler'dan çağrılır — vakti gelen aktif hedeflere job
    ateşler (kontrol+tur job içinde, scheduler bloklanmaz)."""
    now = time.time()
    for g in list_goals():
        if g.get("status") != "active" or g["id"] in _goal_running:
            continue
        if now < float(g.get("next_run") or 0):
            continue
        with _lock:
            d = _goals_load()
            if g["id"] not in d or d[g["id"]].get("status") != "active":
                continue
            d[g["id"]]["next_run"] = now + TURN_COOLDOWN
            _goals_save(d)
        _goal_running.add(g["id"])
        from marjio.core import jobs  # noqa: PLC0415
        jobs.start("dod-goal", f"DoD hedef: {g['goal'][:60]}",
                   lambda g=g: _goal_cycle(g))


def _journal_goal(g: dict, status: str, detail: str) -> None:
    try:
        from marjio.server import app as _app  # noqa: PLC0415
        _app.journal.append(
            "system", f"DoD hedef {status}: {g['goal'][:80]}",
            data={"dod_goal": g["id"], "status": status,
                  "detail": detail[:200], "iters": g.get("iters")})
    except Exception:  # noqa: BLE001
        pass


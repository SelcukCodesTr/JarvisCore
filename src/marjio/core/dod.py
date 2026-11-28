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

    prompt = (
        "[Otomatik onarım — DoD] Bu projenin son test koşusu KIRMIZI: "
        f"{summary}. Önce hatayı oku (pytest çıktısındaki FAILED satırı "
        "bağlamda), sonra kodu düzelt ve `python -m pytest -q` ile "
        "doğrula. Testi geçmek için testi zayıflatma; gerçek düzeltme "
        "yap. Bitince tek cümleyle neyi düzelttiğini söyle.")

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

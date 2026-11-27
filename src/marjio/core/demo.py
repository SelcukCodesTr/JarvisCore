"""Satış demosu — tek komutla örnek görev akışı (ürünleşme backlog'u).

`/api/demo/run` bir "🎬 Demo" konuşması açar ve DEMO_STEPS'teki
promptları gerçek sohbet hattından (_chat_impl → _persist_chat)
sırayla geçirir; müşteri akışı canlı izler. Adımlar bilinçli
olarak güvenli/read-mostok seçildi — satışta riskli araç yok.

Durum data/demo_state.json'da tutulur (çalışıyor mu, hangi adım).
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
STATE_FILE = DATA / "demo_state.json"
_lock = threading.Lock()

DEMO_TITLE = "🎬 Satış demosu"

# Sıra önemli: selamlama → deterministik raporlar → serbest model
# cevabı → durum komutu. Her adımın "ne gösterdiği" UI'da ipucu olur.
DEMO_STEPS: list[dict[str, str]] = [
    {"title": "Karşılama",
     "prompt": "Merhaba Marjio! Kısaca kendini tanıt ve bugün "
               "neler yapabileceğini üç maddeyle anlat.",
     "shows": "Serbest sohbet + yetenek tanıtımı"},
    {"title": "Günlük brifing",
     "prompt": "/ozet",
     "shows": "Deterministik brifing — sohbet/dosya/karar özeti"},
    {"title": "Haftalık özet",
     "prompt": "/hafta",
     "shows": "Satışa dönük haftalık rapor"},
    {"title": "Serbest soru",
     "prompt": "Bugünün tarihini ve gününü tek cümlede söyle.",
     "shows": "Modelin serbest cevabı"},
    {"title": "Sistem durumu",
     "prompt": "/isler",
     "shows": "Arka plan işleri + otonomi paneli"},
]


def _read_state() -> dict[str, Any]:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_state(d: dict[str, Any]) -> None:
    DATA.mkdir(exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(STATE_FILE)


def status() -> dict[str, Any]:
    st = _read_state()
    return {"running": bool(st.get("running")),
            "step": st.get("step", 0),
            "total": len(DEMO_STEPS),
            "conversation_id": st.get("conversation_id"),
            "steps": [{"title": s["title"], "shows": s["shows"]}
                      for s in DEMO_STEPS]}


def _run_steps(conv_id: str) -> None:
    """Adımları tek tek gerçek sohbet hattından geçirir."""
    from marjio.server import app as _app  # noqa: PLC0415
    for i, step in enumerate(DEMO_STEPS):
        try:
            with _lock:
                _write_state({"running": True, "step": i,
                              "conversation_id": conv_id})
            body = _app.ChatIn(message=step["prompt"],
                               conversation_id=conv_id)
            res = _app._persist_chat(body, _app._chat_impl(body))
            _app.journal.append(
                "system", f"Demo adımı {i + 1}/{len(DEMO_STEPS)}: "
                          f"{step['title']}",
                data={"demo": True, "step": i})
            time.sleep(0.5)  # UI'ın mesajları sırayla çizmesi için
        except Exception as e:  # noqa: BLE001
            try:
                _app.journal.append(
                    "system", f"Demo adımı hatası ({step['title']}): {e}",
                    data={"demo": True, "step": i})
            except Exception:  # noqa: BLE001
                pass
    with _lock:
        _write_state({"running": False, "step": len(DEMO_STEPS),
                      "conversation_id": conv_id,
                      "finished_at": time.time()})


def start() -> dict[str, Any]:
    """Demo konuşması açar + adım işini arka plana atar."""
    st = status()
    if st["running"]:
        return {"ok": True, "already": True,
                "conversation_id": st.get("conversation_id")}
    from marjio.core import jobs  # noqa: PLC0415
    from marjio.server import app as _app  # noqa: PLC0415
    c = _app.conversations.create(title=DEMO_TITLE)
    cid = c["id"]
    jobs.start("demo", "Satış demosu", _run_steps, cid)
    return {"ok": True, "conversation_id": cid,
            "steps": len(DEMO_STEPS)}

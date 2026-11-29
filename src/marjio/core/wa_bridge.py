"""Baileys WhatsApp köprüsü — Node subprocess yaşam döngüsü.

Resmi Cloud API yerine kişisel WhatsApp numarasıyla çalışır:
QR kodu telefondan okutulur, sonra Marjio normal köprü gibi
mesaj alır/gönderir. Risk: Meta ToS — numara banlanabilir.

Protokol (tools/whatsapp-baileys/bridge.js):
  stdout → JSON-lines: qr / qr_stale / ready / disconnected /
          message / message_nontext / sent / logout / error
  stdin  → JSON-lines: {"cmd":"send","to","text"} /
          {"cmd":"logout"} / {"cmd":"status"}

Durum data/wa_bridge_state.json'da; QR data/wa_bridge_qr.txt'de.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
BRIDGE_DIR = (Path(__file__).resolve().parents[3]
              / "tools" / "whatsapp-baileys")
STATE_FILE = DATA / "wa_bridge_state.json"
QR_FILE = DATA / "wa_bridge_qr.txt"
_seen_bridge_ids: set[str] = set()
_seen_lock = threading.Lock()
_MAX_SEEN = 2000

_proc: subprocess.Popen | None = None
_state: dict[str, Any] = {"running": False, "connected": False,
                          "phone": "", "qr": "", "qr_ts": 0.0,
                          "last_error": "", "started_at": 0.0}
_lock = threading.Lock()


def _read_state() -> dict[str, Any]:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_state() -> None:
    DATA.mkdir(exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(_state, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(STATE_FILE)


def status() -> dict[str, Any]:
    with _lock:
        st = dict(_state)
    st["node_ok"] = bool(shutil.which("node") or
                         shutil.which("node.exe"))
    st["bridge_installed"] = (BRIDGE_DIR / "node_modules").exists()
    # QR 30sn'den eskiyse stale say
    if st.get("qr") and time.time() - float(st.get("qr_ts") or 0) > 30:
        st["qr"] = ""
        st["qr_stale"] = True
    return st


def _emit_state(**kw: Any) -> None:
    with _lock:
        _state.update(kw)
    _write_state()


def _handle_event(ev: dict[str, Any]) -> None:
    t = ev.get("type")
    if t == "qr":
        _emit_state(qr=str(ev.get("data") or ""),
                    qr_ts=time.time(), connected=False)
    elif t == "qr_stale":
        pass
    elif t == "ready":
        _emit_state(connected=True, phone=str(ev.get("phone") or ""),
                    qr="", last_error="")
    elif t == "disconnected":
        _emit_state(connected=False)
    elif t == "message":
        _on_message(str(ev.get("from") or ""),
                    str(ev.get("text") or ""),
                    str(ev.get("id") or ""))
    elif t == "message_nontext":
        _on_nontext(str(ev.get("from") or ""))
    elif t == "error":
        _emit_state(last_error=str(ev.get("error") or "")[:300])
    elif t == "logout":
        _emit_state(connected=False, phone="")


def _reader(proc: subprocess.Popen) -> None:
    """stdout JSON-lines okuyucu — olayları _handle_event'e taşır."""
    try:
        for raw in iter(proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                _handle_event(json.loads(line))
            except Exception:
                continue
    except Exception:
        pass
    _emit_state(running=False, connected=False)


def _seen_add(mid: str) -> bool:
    """Baileys mesaj id dedupe — köprü tarafında da koruma."""
    if not mid:
        return True
    with _seen_lock:
        if mid in _seen_bridge_ids:
            return False
        _seen_bridge_ids.add(mid)
        if len(_seen_bridge_ids) > _MAX_SEEN:
            _seen_bridge_ids.pop()
        # set.pop() rastgele siler — FIFO için deque daha iyi ama
        # 2000'lik pencerede yeterli
        return True


def _on_message(sender: str, text: str, mid: str) -> None:
    if not sender or not _seen_add(mid or f"{sender}:{time.time()}"):
        return
    try:
        from marjio.core import whatsapp as _wa  # noqa: PLC0415
        _wa.handle_text_message(sender, text, source="baileys")
    except Exception as e:  # noqa: BLE001
        try:
            from marjio.server import app as _app  # noqa: PLC0415
            _app.journal.append("system",
                                f"WhatsApp köprü mesaj hatası: {e}",
                                data={"from": sender})
        except Exception:  # noqa: BLE001
            pass


def _on_nontext(sender: str) -> None:
    try:
        from marjio.core import whatsapp as _wa  # noqa: PLC0415
        _wa.send_text(sender,
                      "Şu an yalnızca metin mesajları işleyebiliyorum.")
    except Exception:  # noqa: BLE001
        pass


def start() -> dict[str, Any]:
    """Baileys köprüsünü başlatır (zaten çalışıyorsa durum döner)."""
    global _proc
    with _lock:
        if _proc is not None and _proc.poll() is None:
            return {"ok": True, "already": True, **status()}
        if not (BRIDGE_DIR / "node_modules").exists():
            return {"ok": False,
                    "error": "Bağımlılıklar yok — "
                             "tools/whatsapp-baileys içinde `npm install` "
                             "çalıştır"}
        if not (shutil.which("node") or shutil.which("node.exe")):
            return {"ok": False, "error": "Node.js bulunamadı"}
        _emit_state(running=True, connected=False, qr="", phone="",
                    last_error="", started_at=time.time())
        try:
            _proc = subprocess.Popen(
                ["node", "bridge.js"], cwd=str(BRIDGE_DIR),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception as e:  # noqa: BLE001
            _emit_state(running=False, last_error=str(e)[:200])
            return {"ok": False, "error": str(e)[:200]}
        threading.Thread(target=_reader, args=(_proc,),
                         daemon=True).start()
        return {"ok": True, **status()}


def stop() -> dict[str, Any]:
    """Köprüyü nazikçe kapatır (oturum dosyaları kalır — yeniden
    başlatınca QR istemeden bağlanır)."""
    global _proc
    with _lock:
        p = _proc
        _proc = None
    if p and p.poll() is None:
        try:
            p.stdin.write(b'{"cmd":"logout"}\n')
            p.stdin.flush()
        except Exception:  # noqa: BLE001
            pass
        try:
            p.wait(timeout=5)
        except Exception:  # noqa: BLE001
            p.kill()
    _emit_state(running=False, connected=False)
    return {"ok": True, **status()}


def logout() -> dict[str, Any]:
    """Oturumu sıfırlar — auth/ silinir, yeniden QR gerekir."""
    stop()
    import shutil as _sh  # noqa: PLC0415
    auth = BRIDGE_DIR / "auth"
    if auth.exists():
        _sh.rmtree(auth, ignore_errors=True)
    _emit_state(phone="", qr="")
    return {"ok": True}


def send(to: str, text: str) -> dict[str, Any]:
    """Baileys üzerinden mesaj gönderir."""
    with _lock:
        p = _proc
    if p is None or p.poll() is not None:
        return {"ok": False, "error": "köprü çalışmıyor"}
    try:
        p.stdin.write(json.dumps(
            {"cmd": "send", "to": "".join(
                ch for ch in to if ch.isdigit()),
             "text": text[:4000]}).encode("utf-8") + b"\n")
        p.stdin.flush()
        return {"ok": True}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:200]}


def presence(to: str) -> dict[str, Any]:
    """"Yazıyor…" varlığı gönderir (composing) — cevap öncesi."""
    with _lock:
        p = _proc
    if p is None or p.poll() is not None:
        return {"ok": False, "error": "köprü çalışmıyor"}
    try:
        p.stdin.write(json.dumps(
            {"cmd": "presence", "to": "".join(
                ch for ch in to if ch.isdigit())}).encode("utf-8")
            + b"\n")
        p.stdin.flush()
        return {"ok": True}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:200]}


def request_status() -> None:
    with _lock:
        p = _proc
    if p and p.poll() is None:
        try:
            p.stdin.write(b'{"cmd":"status"}\n')
            p.stdin.flush()
        except Exception:  # noqa: BLE001
            pass

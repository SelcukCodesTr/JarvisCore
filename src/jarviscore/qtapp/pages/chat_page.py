"""Sohbet sayfası — native Qt.

Sol: konuşma listesi. Sağ: mesaj akışı + giriş. İstekler worker
thread'de; model yanıtı /api/chat üzerinden (stream sonraki faz).
"""

from __future__ import annotations

import html
import json
import re
import threading

from PySide6.QtCore import QObject, Qt, QUrl, Signal as QSignal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QSplitter,
                               QTextBrowser, QTextEdit, QVBoxLayout,
                               QWidget)

from jarviscore.qtapp import api

CHAT_CSS = """
body { background: #0f1117; color: #e6e8f0; font-family: 'Segoe UI';
       font-size: 13px; }
.msg { margin: 6px 10px; padding: 9px 13px; border-radius: 12px;
       max-width: 78%; }
.user { background: #2b2f45; margin-left: auto; }
.assistant { background: #1d2130; border: 1px solid #2a2f3f; }
.meta { color: #8b91a7; font-size: 11px; margin-top: 5px; }
.sys { color: #8b91a7; font-size: 12px; text-align: center;
       margin: 8px 0; }
code { background: #12141d; padding: 1px 5px; border-radius: 4px;
       font-family: Consolas, monospace; }
pre { background: #12141d; padding: 10px; border-radius: 8px;
      overflow-x: auto; }
"""


def _mdLite(text: str) -> str:
    """Minimal markdown: `kod`, **kalın**, satır sonu <br>."""
    t = html.escape(text)
    # önce kod blokları, sonra kalın — iç içe geçmesin
    t = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", t)
    t = t.replace("\n", "<br>")
    return t


def _render_msg(role: str, content: str, meta: str = "") -> str:
    cls = "user" if role == "user" else "assistant"
    m = html.escape(meta)
    return (f'<div class="msg {cls}">{_mdLite(content)}'
            + (f'<div class="meta">{m}</div>' if meta else "")
            + "</div>")


class _Bus(QObject):
    """Worker thread → GUI thread köprüsü (queued connection)."""
    done = QSignal(int, object)      # (call_id, result)
    failed = QSignal(int, str)       # (call_id, hata)
    delta = QSignal(int, str)        # (call_id, streaming parça)


_BUS = _Bus()
_next_id = [0]


def _new_id() -> int:
    _next_id[0] += 1
    return _next_id[0]


class ChatWorker(threading.Thread):
    """Tek seferlik istek — sonucu _BUS üzerinden GUI thread'e düşürür."""

    def __init__(self, fn, *a, cid=None, **kw):
        super().__init__(daemon=True)
        self._fn, self._a, self._kw = fn, a, kw
        self.cid = cid if cid is not None else _new_id()
        self._kw.pop("cid", None)

    def run(self):
        try:
            _BUS.done.emit(self.cid, self._fn(*self._a, **self._kw))
        except Exception as e:  # noqa: BLE001
            _BUS.failed.emit(self.cid, str(e))


class StreamWorker(threading.Thread):
    """POST /api/chat/stream — SSE `data:` satırlarını okur.

    Her {"delta": "..."} → _BUS.delta; {"done":..., "payload":{...}}
    → _BUS.done. Bağlantı koparsa failed."""

    def __init__(self, path: str, payload: dict, cid: int):
        super().__init__(daemon=True)
        self._path, self._payload, self.cid = path, payload, cid

    def run(self):
        import http.client
        try:
            body = json.dumps(self._payload).encode("utf-8")
            conn = http.client.HTTPConnection("127.0.0.1", 8765,
                                              timeout=600)
            conn.request("POST", self._path, body=body,
                         headers={"Content-Type": "application/json"})
            r = conn.getresponse()
            buf = b""
            while True:
                chunk = r.read1(4096) if hasattr(r, "read1") else r.read(4096)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    line = line.strip()
                    if not line.startswith(b"data:"):
                        continue
                    try:
                        obj = json.loads(line[5:].strip())
                    except Exception:
                        continue
                    if "delta" in obj:
                        _BUS.delta.emit(self.cid, obj["delta"])
                    elif obj.get("done"):
                        _BUS.done.emit(self.cid, obj.get("payload") or {})
                        return
            _BUS.failed.emit(self.cid, "akış beklenmedik şekilde bitti")
        except Exception as e:  # noqa: BLE001
            _BUS.failed.emit(self.cid, str(e))


class ChatPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.conv_id = None
        self._busy = False
        self._handlers = {}   # call_id -> (on_done, on_fail)
        _BUS.done.connect(self._dispatch_done)
        _BUS.failed.connect(self._dispatch_fail)
        _BUS.delta.connect(self._dispatch_delta)
        self._build()
        self.refresh_convs()

    def _dispatch_delta(self, cid: int, text: str):
        h = self._handlers.get(cid)
        if h and h[2]:
            h[2](text)

    def _dispatch_done(self, cid: int, result):
        h = self._handlers.pop(cid, None)
        if h and h[0]:
            h[0](result)

    def _dispatch_fail(self, cid: int, err: str):
        h = self._handlers.pop(cid, None)
        if h and h[1]:
            h[1](err)

    def _spawn(self, fn, on_done=None, on_fail=None, on_delta=None,
               *a, **kw):
        cid = _new_id()
        self._handlers[cid] = (on_done, on_fail, on_delta)
        ChatWorker(fn, *a, cid=cid, **kw).start()

    def _stream(self, payload: dict, on_done, on_fail, on_delta):
        cid = _new_id()
        self._handlers[cid] = (on_done, on_fail, on_delta)
        StreamWorker("/api/chat/stream", payload, cid).start()

    # -- kurulum ---------------------------------------------------------
    def _build(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(10)

        split = QSplitter(Qt.Horizontal)
        root.addWidget(split)

        # sol: konuşmalar
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        self.conv_list = QListWidget()
        self.conv_list.setObjectName("convs")
        self.conv_list.currentItemChanged.connect(self._conv_changed)
        lv.addWidget(QLabel("Sohbetler"))
        lv.addWidget(self.conv_list, 1)
        row = QHBoxLayout()
        b_new = QPushButton("＋ Yeni")
        b_new.setObjectName("primary")
        b_new.clicked.connect(self.new_conv)
        b_del = QPushButton("Sil")
        b_del.setObjectName("danger")
        b_del.clicked.connect(self.delete_conv)
        row.addWidget(b_new)
        row.addWidget(b_del)
        lv.addLayout(row)
        split.addWidget(left)

        # sağ: mesajlar + giriş
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        self.view.setHtml(f"<style>{CHAT_CSS}</style>"
                          '<div class="sys">Bir konuşma seçin veya '
                          'yeni sohbet başlatın.</div>')
        rv.addWidget(self.view, 1)

        self.status_lbl = QLabel("hazır")
        self.status_lbl.setObjectName("dim")
        rv.addWidget(self.status_lbl)

        self.input = QTextEdit()
        self.input.setPlaceholderText("Jarvis'e yaz… (Enter: gönder, "
                                      "Shift+Enter: satır)")
        self.input.setFixedHeight(64)
        self.input.installEventFilter(self)
        rv.addWidget(self.input)
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.send_btn = QPushButton("Gönder ➤")
        self.send_btn.setObjectName("primary")
        self.send_btn.clicked.connect(self.send)
        btns.addWidget(self.send_btn)
        rv.addLayout(btns)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([220, 900])
        self._split = split

    # -- olaylar ---------------------------------------------------------
    def eventFilter(self, obj, ev):
        from PySide6.QtCore import QEvent
        if obj is self.input and ev.type() == QEvent.KeyPress:
            if ev.key() in (Qt.Key_Return, Qt.Key_Enter) \
                    and not ev.modifiers().testFlag(Qt.ShiftModifier):
                self.send()
                return True
        return super().eventFilter(obj, ev)

    def refresh_convs(self):
        self._spawn(lambda: api.get("/api/conversations"),
                    on_done=self._fill_convs,
                    on_fail=lambda e: self._set_status(f"liste hatası: {e}"))

    def _fill_convs(self, data):
        items = data if isinstance(data, list) else data.get(
            "conversations", data.get("items", []))
        cur = self.conv_list.currentItem()
        cur_id = cur.data(Qt.UserRole) if cur else None
        self.conv_list.clear()
        for c in items:
            title = c.get("title") or c.get("id", "?")[:8]
            badge = " ⏸" if c.get("has_checkpoint") else ""
            it = QListWidgetItem(f"{title[:38]}{badge}")
            it.setData(Qt.UserRole, c.get("id"))
            self.conv_list.addItem(it)
            if c.get("id") == cur_id:
                self.conv_list.setCurrentItem(it)
        if self.conv_list.count() == 0 and cur_id is None:
            self.new_conv()

    def _conv_changed(self, cur, _prev):
        if cur is None:
            return
        cid = cur.data(Qt.UserRole)
        if cid == self.conv_id:
            return
        self.conv_id = cid
        self._load_messages(cid)

    def _load_messages(self, cid):
        self._spawn(lambda: api.get(
            f"/api/conversations/{cid}/messages?limit=200"),
            on_done=self._render_history,
            on_fail=lambda e: self._append_sys(f"mesajlar: {e}"))

    def _render_history(self, data):
        msgs = data if isinstance(data, list) else data.get(
            "messages", data.get("items", []))
        parts = [f"<style>{CHAT_CSS}</style>"]
        for m in msgs:
            role = m.get("role", "assistant")
            content = m.get("content", "")
            meta = ""
            if role == "assistant":
                bits = []
                if m.get("backend"):
                    bits.append(str(m["backend"]))
                if m.get("meta", {}).get("repeated"):
                    bits.append("⚠ tekrar")
                meta = " · ".join(bits)
            parts.append(_render_msg(role, content, meta))
        self.view.setHtml("".join(parts))
        self._scroll_bottom()

    # -- eylemler --------------------------------------------------------
    def new_conv(self):
        self.conv_id = None
        self.conv_list.clearSelection()
        self.view.setHtml(f"<style>{CHAT_CSS}</style>"
                          '<div class="sys">Yeni sohbet — ilk mesajınız'
                          ' konuşmayı başlatır.</div>')
        self.input.setFocus()

    def delete_conv(self):
        cur = self.conv_list.currentItem()
        if not cur:
            return
        cid = cur.data(Qt.UserRole)
        if QMessageBox.question(
                self, "Sil", "Bu sohbet silinsin mi?") \
                != QMessageBox.Yes:
            return
        self._spawn(lambda: api.delete(f"/api/conversations/{cid}"),
                    on_done=lambda _d: self.refresh_convs(),
                    on_fail=lambda e: self._set_status(f"silme: {e}"))

    def send(self):
        text = self.input.toPlainText().strip()
        if not text or self._busy:
            return
        self.input.clear()
        self._busy = True
        self.send_btn.setEnabled(False)
        self._set_status("düşünüyor…")
        # kullanıcı mesajını anında göster
        cur = self.view.textCursor()
        cur.movePosition(QTextCursor.End)
        placeholder = self.view.toPlainText().startswith(
            "Bir konuşma seçin") or self.view.toPlainText().startswith(
            "Yeni sohbet")
        if placeholder:
            self.view.setHtml(f"<style>{CHAT_CSS}</style>")
        self._append_html(_render_msg("user", text))
        # asistan baloncuğunu aç — deltalar içine akar, done'da
        # tüm geçmiş temiz render ile yenilenir
        self._append_html('<div class="msg assistant">')
        payload = {"message": text}
        if self.conv_id:
            payload["conversation_id"] = self.conv_id
        self._stream_open = True
        self._stream(payload, on_done=self._on_reply,
                     on_fail=self._on_fail, on_delta=self._on_delta)

    def _on_delta(self, text: str):
        """SSE parçası —Escape + <br>; final render done'da yapılır."""
        frag = html.escape(text).replace("\n", "<br>")
        self._append_html(frag)
        self._scroll_bottom()

    def _on_reply(self, data):
        self._busy = False
        self._stream_open = False
        self.send_btn.setEnabled(True)
        reply = data.get("reply", "(boş yanıt)")
        backend = data.get("backend", "model")
        ems = data.get("elapsed_ms")
        elapsed = (data.get("elapsed_s") or data.get("elapsed")
                   or (f"{ems / 1000:.0f}" if ems else ""))
        meta = f"{backend}" + (f" · {elapsed}s" if elapsed else "")
        # streaming metni yerine temiz render — geçmişi sunucudan tazele
        cid = data.get("conversation_id")
        if cid:
            self.conv_id = cid
            self._load_messages(cid)
        else:
            self._append_html(_render_msg("assistant", reply, meta))
        if cid and cid != getattr(self, "_last_conv", None):
            self._last_conv = cid
            self.refresh_convs()
        self._set_status("hazır")

    def _on_fail(self, err):
        self._busy = False
        self._stream_open = False
        self.send_btn.setEnabled(True)
        self._append_html("</div>")  # açık baloncuğu kapat
        self._append_html(_render_msg(
            "assistant", f"⚠ İstek başarısız: {err}"))
        self._set_status("hata")

    # -- yardımcılar -----------------------------------------------------
    def _append_html(self, frag: str):
        cur = self.view.textCursor()
        cur.movePosition(QTextCursor.End)
        cur.insertHtml(frag)
        self._scroll_bottom()

    def _append_sys(self, text: str):
        self._append_html(f'<div class="sys">{html.escape(text)}</div>')

    def _scroll_bottom(self):
        sb = self.view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _set_status(self, text: str):
        self.status_lbl.setText(text)

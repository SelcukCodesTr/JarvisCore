"""İşlem günlüğü sayfası — /api/journal listesi + filtre."""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QVBoxLayout,
                               QWidget)

from jarviscore.qtapp import api

_KIND_COLOR = {
    "security": "#e06c75", "policy": "#e6b450", "model": "#7c6cff",
    "system": "#8b91a7", "chat": "#4ec9a0", "tool": "#56b6c2",
}


class JournalPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = []
        self._build()
        self.refresh()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(8)

        top = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filtrele (metin)…")
        self.filter.textChanged.connect(self._apply_filter)
        top.addWidget(self.filter, 1)
        lbl = QLabel("son 500 kayıt")
        lbl.setObjectName("dim")
        top.addWidget(lbl)
        root.addLayout(top)

        self.listw = QListWidget()
        root.addWidget(self.listw, 1)

    def refresh(self):
        def w():
            return api.get("/api/journal?limit=500")
        t = threading.Thread(target=self._fetch, args=(w,), daemon=True)
        t.start()

    def _fetch(self, fn):
        try:
            data = fn()
        except Exception:
            return
        items = data if isinstance(data, list) else data.get(
            "entries", data.get("items", []))
        # worker thread'den GUI'ye: basit invokeMethod yerine doğrudan
        # (Python thread → Qt thread güvenli değil; queued signal kullan)
        from PySide6.QtCore import QMetaObject, Qt as _Qt, Q_ARG
        self._rows = items
        # filtre uygula (GUI thread'de)
        QMetaObject.invokeMethod(self, "_render_rows",
                                 _Qt.QueuedConnection)

    @Slot()
    def _render_rows(self):
        import datetime
        self.listw.clear()
        for e in reversed(self._rows[-500:]):
            ts = e.get("ts") or e.get("time") or ""
            if isinstance(ts, (int, float)):
                ts = datetime.datetime.fromtimestamp(
                    ts).strftime("%H:%M:%S")
            else:
                ts = str(ts)[11:19]
            kind = e.get("kind") or e.get("type") or "system"
            msg = (e.get("summary") or e.get("message")
                   or e.get("text") or "")[:160]
            color = _KIND_COLOR.get(kind, "#8b91a7")
            text = f"[{ts}] {kind}: {msg}"
            li = QListWidgetItem(text)
            li.setForeground(__import__("PySide6.QtGui", fromlist=["QColor"])
                             .QColor(color))
            self.listw.addItem(li)
        self._apply_filter()

    def _apply_filter(self):
        q = self.filter.text().strip().lower()
        for i in range(self.listw.count()):
            it = self.listw.item(i)
            it.setHidden(bool(q) and q not in it.text().lower())

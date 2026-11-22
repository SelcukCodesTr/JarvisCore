"""Modeller sayfası — envanter + aktif model + yükleme kontrolleri."""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QPushButton,
                               QVBoxLayout, QWidget)

from jarviscore.qtapp import api


class ModelsPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._build()
        self.refresh()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(8)
        top = QHBoxLayout()
        top.addWidget(QLabel("Model Envanteri"))
        top.addStretch(1)
        b = QPushButton("Yenile")
        b.clicked.connect(self.refresh)
        top.addWidget(b)
        root.addLayout(top)

        self.listw = QListWidget()
        root.addWidget(self.listw, 1)

        self.detail = QLabel("Bir model seçin.")
        self.detail.setObjectName("dim")
        self.detail.setWordWrap(True)
        root.addWidget(self.detail)

        btns = QHBoxLayout()
        self.b_use = QPushButton("Aktif Et")
        self.b_use.setObjectName("primary")
        self.b_use.clicked.connect(self._activate)
        self.b_unload = QPushButton("Kaldır")
        self.b_unload.setObjectName("danger")
        self.b_unload.clicked.connect(self._unload)
        btns.addWidget(self.b_use)
        btns.addWidget(self.b_unload)
        btns.addStretch(1)
        root.addLayout(btns)
        self.listw.currentItemChanged.connect(self._sel)
        self._models = []

    def refresh(self):
        def w():
            try:
                return api.get("/api/models")
            except Exception:
                return api.get("/api/models/manager")
        t = threading.Thread(target=lambda: self._fetch(w()), daemon=True)
        t.start()

    def _fetch(self, data):
        from PySide6.QtCore import QMetaObject, Qt as _Qt
        QMetaObject.invokeMethod(self, "_render",
                                 _Qt.QueuedConnection,
                                 )
        # veri thread'de kalmasın diye attribute'a ata
        self._pending = data

    @Slot()
    def _render(self):
        data = getattr(self, "_pending", None)
        if data is None:
            return
        self._pending = None
        # /api/models → {"inventory": [...], "active_model", ...}
        if isinstance(data, dict):
            self._models = (data.get("inventory")
                            or data.get("models")
                            or data.get("items") or [])
            self._active_id = data.get("active_model")
        else:
            self._models = data or []
            self._active_id = None
        self.listw.clear()
        act_id = getattr(self, "_active_id", None)
        for m in self._models:
            name = m.get("name") or m.get("id", "?")
            en = "" if m.get("enabled", True) else " (kapalı)"
            act = (" ●" if act_id and act_id in (m.get("id"), name)
                   else "")
            size = m.get("size_bytes")
            sz = (f" · {size / 1e9:.1f}GB"
                  if isinstance(size, (int, float)) else "")
            li = QListWidgetItem(f"{name}{act}{en}{sz}")
            li.setData(Qt.UserRole, m.get("id"))
            self.listw.addItem(li)
        if self.listw.count():
            self.listw.setCurrentRow(0)

    def _sel(self, cur, _p):
        if not cur:
            return
        m = next((x for x in self._models
                  if x.get("id") == cur.data(Qt.UserRole)), {})
        bits = [f"<b>{m.get('name') or m.get('id')}</b>"]
        for k in ("id", "backend", "profile", "size_gb", "ctx_size",
                  "description"):
            v = m.get(k)
            if v:
                bits.append(f"{k}: {v}")
        self.detail.setText(" · ".join(str(b) for b in bits))

    def _activate(self):
        cur = self.listw.currentItem()
        if not cur:
            return
        mid = cur.data(Qt.UserRole)
        def w():
            return api.post("/api/models/active", {"model_id": mid})
        threading.Thread(target=lambda: w(), daemon=True).start()

    def _unload(self):
        cur = self.listw.currentItem()
        if not cur:
            return
        mid = cur.data(Qt.UserRole)
        def w():
            return api.post(f"/api/models/{mid}/unload", {})
        threading.Thread(target=lambda: w(), daemon=True).start()

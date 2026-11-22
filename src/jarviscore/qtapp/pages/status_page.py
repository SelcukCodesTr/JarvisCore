"""Durum sayfası — sistem sağlığı + onaylar + proaktif kartlar."""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QVBoxLayout, QWidget)

from jarviscore.qtapp import api


def _card(title: str) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("card")
    v = QVBoxLayout(f)
    v.setContentsMargins(14, 12, 14, 12)
    v.setSpacing(6)
    v.addWidget(QLabel(title))
    return f, v


class StatusPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._build()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(10000)
        self.refresh()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(12)

        # üst: sistem kartları
        top = QHBoxLayout()
        top.setSpacing(12)
        self.cards = {}
        for key, title in (("model", "Model"), ("backend", "Backend"),
                           ("mode", "Mod"), ("ram", "RAM boş"),
                           ("vram", "VRAM boş"), ("tps", "Token/s"),
                           ("gpu", "GPU")):
            f, v = _card(title)
            lbl = QLabel("—")
            lbl.setObjectName("dim")
            lbl.setWordWrap(True)
            v.addWidget(lbl)
            self.cards[key] = lbl
            top.addWidget(f)
        root.addLayout(top)

        # orta: onaylar + proaktif
        mid = QHBoxLayout()
        mid.setSpacing(12)
        self.pending_box, pv = _card("🛡 Onay Bekleyenler")
        self.pending_list = QListWidget()
        pv.addWidget(self.pending_list, 1)
        btns = QHBoxLayout()
        b_all = QPushButton("Tümünü Onayla")
        b_all.setObjectName("primary")
        b_all.clicked.connect(lambda: self._approve_all())
        b_rej = QPushButton("Tümünü Reddet")
        b_rej.setObjectName("danger")
        b_rej.clicked.connect(self._reject_all)
        btns.addWidget(b_all)
        btns.addWidget(b_rej)
        pv.addLayout(btns)
        mid.addWidget(self.pending_box, 1)

        self.pro_box, prov = _card("🎯 Bugün / Proaktif")
        self.pro_list = QListWidget()
        prov.addWidget(self.pro_list, 1)
        mid.addWidget(self.pro_box, 1)
        root.addLayout(mid, 1)

    # -- veri ------------------------------------------------------------
    def refresh(self):
        for fn in (self._load_status, self._load_pending,
                   self._load_proactive):
            threading.Thread(target=fn, daemon=True).start()

    def _load_status(self):
        try:
            st = api.get("/api/status")
            tel = api.get("/api/telemetry")
        except Exception:
            return
        def fmt_mb(mb):
            try:
                return f"{int(mb):,} MB".replace(",", ".")
            except (TypeError, ValueError):
                return "—"
        llm = st.get("llm") or {}
        state = ("çalışıyor" if llm.get("running")
                 else "ulaşılabilir" if llm.get("reachable") else "kapalı")
        loaded = llm.get("loaded_model")
        vals = {
            "model": st.get("active_model") or "—",
            "backend": (f"llama.cpp · {state}"
                        + (f" · {loaded}" if loaded else "")),
            "mode": st.get("mode", "—"),
            "ram": fmt_mb((st.get("resources") or {}).get("ram_free_mb")),
            "vram": fmt_mb((st.get("resources") or {}).get("vram_free_mb")),
            "tps": (f"{(tel.get('tokens') or {}).get('gen_tps')} t/s"
                    if (tel.get("tokens") or {}).get("gen_tps")
                    is not None else "—"),
        }
        g = tel.get("gpu") or {}
        vals["gpu"] = (f"{g.get('gpu_util_pct')}% · {g.get('gpu_temp_c')}°C"
                       if g.get("gpu_temp_c") is not None else "—")
        for k, v in vals.items():
            lbl = self.cards[k]
            # GUI thread'e güvenli geçiş
            from PySide6.QtCore import QMetaObject, Qt as _Qt, Q_ARG, Q_RETURN_ARG
            QMetaObject.invokeMethod(
                lbl, "setText", _Qt.QueuedConnection,
                Q_ARG("QString", str(v)))

    def _load_pending(self):
        try:
            data = api.get("/api/pending")
        except Exception:
            return
        self._pending_data = data.get("pending") or []
        from PySide6.QtCore import QMetaObject, Qt as _Qt
        QMetaObject.invokeMethod(self, "_render_pending",
                                 _Qt.QueuedConnection)

    @Slot()
    def _render_pending(self):
        items = getattr(self, "_pending_data", [])
        self.pending_list.clear()
        for i, p in enumerate(items[:50]):
            desc = (p.get("desc") or p.get("tool") or p.get("kind")
                    or "?")
            it = QListWidgetItem(f"{i + 1}. {desc[:110]}")
            it.setData(Qt.UserRole, i)
            self.pending_list.addItem(it)
        if not items:
            it = QListWidgetItem("Onay bekleyen işlem yok")
            it.setFlags(Qt.NoItemFlags)
            self.pending_list.addItem(it)

    def _load_proactive(self):
        try:
            data = api.get("/api/proactive")
        except Exception:
            return
        items = data.get("items") or data.get("cards") or []
        self._pro_data = items
        from PySide6.QtCore import QMetaObject, Qt as _Qt
        QMetaObject.invokeMethod(self, "_render_proactive",
                                 _Qt.QueuedConnection)

    @Slot()
    def _render_proactive(self):
        items = getattr(self, "_pro_data", [])
        self.pro_list.clear()
        for it in items[:30]:
            text = it.get("text") or it.get("title") or str(it)
            li = QListWidgetItem(f"• {text[:140]}")
            self.pro_list.addItem(li)
        if self.pro_list.count() == 0:
            li = QListWidgetItem("Şu an proaktif öğe yok")
            li.setFlags(Qt.NoItemFlags)
            self.pro_list.addItem(li)

    # -- onay aksiyonları --------------------------------------------------
    def _approve_all(self):
        def w():
            return api.post("/api/approve", {})
        threading.Thread(target=w, daemon=True).start()
        self.refresh()

    def _reject_all(self):
        if QMessageBox.question(self, "Reddet", "Tümü reddedilsin mi?") \
                != QMessageBox.Yes:
            return
        def w():
            return api.post("/api/reject", {})
        threading.Thread(target=w, daemon=True).start()
        self.refresh()

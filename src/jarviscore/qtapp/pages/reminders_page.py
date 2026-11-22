"""Hatırlatmalar sayfası — liste + oluştur + toggle + sil."""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QTime, Slot
from PySide6.QtWidgets import (QComboBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton,
                               QTimeEdit, QVBoxLayout, QWidget)

from jarviscore.qtapp import api


class RemindersPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._items = []
        self._build()
        self.refresh()

    def _build(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(12)

        left = QVBoxLayout()
        top = QHBoxLayout()
        top.addWidget(QLabel("Hatırlatmalar"))
        top.addStretch(1)
        b = QPushButton("Yenile")
        b.clicked.connect(self.refresh)
        top.addWidget(b)
        left.addLayout(top)
        self.listw = QListWidget()
        self.listw.itemDoubleClicked.connect(self._toggle)
        left.addWidget(self.listw, 1)
        btns = QHBoxLayout()
        bt = QPushButton("Aç/Kapat")
        bt.clicked.connect(lambda: self._toggle(self.listw.currentItem()))
        be = QPushButton("Düzenle")
        be.clicked.connect(self._edit)
        bd = QPushButton("Sil")
        bd.setObjectName("danger")
        bd.clicked.connect(self._delete)
        btns.addWidget(bt)
        btns.addWidget(be)
        btns.addWidget(bd)
        left.addLayout(btns)
        root.addLayout(left, 2)

        # sağ: yeni hatırlatma formu
        form_w = QWidget()
        form = QFormLayout(form_w)
        self.f_text = QLineEdit()
        self.f_text.setPlaceholderText("Hatırlatma metni")
        self.f_time = QTimeEdit(QTime(8, 0))
        self.f_time.setDisplayFormat("HH:mm")
        self.f_kind = QComboBox()
        self.f_kind.addItems(["daily", "weekly", "once"])
        self.f_action = QComboBox()
        self.f_action.addItems(["notify", "agent"])
        form.addRow("Metin", self.f_text)
        form.addRow("Saat", self.f_time)
        form.addRow("Tür", self.f_kind)
        form.addRow("Aksiyon", self.f_action)
        bs = QPushButton("Oluştur")
        bs.setObjectName("primary")
        bs.clicked.connect(self._create)
        form.addRow(bs)
        hint = QLabel("Çift tık: aç/kapat · 'agent' = model görev üretir")
        hint.setObjectName("dim")
        hint.setWordWrap(True)
        form.addRow(hint)
        root.addWidget(form_w, 1)

    def refresh(self):
        def w():
            return api.get("/api/reminders")
        t = threading.Thread(target=self._fetch, args=(w,), daemon=True)
        t.start()

    def _fetch(self, fn):
        try:
            data = fn()
        except Exception:
            return
        self._pending = data
        from PySide6.QtCore import QMetaObject, Qt as _Qt
        QMetaObject.invokeMethod(self, "_render",
                                 _Qt.QueuedConnection)

    @Slot()
    def _render(self):
        data = getattr(self, "_pending", None)
        if data is None:
            return
        self._pending = None
        self._items = data if isinstance(data, list) else data.get(
            "reminders", [])
        cur = self.listw.currentItem()
        cur_id = cur.data(Qt.UserRole) if cur else None
        self.listw.clear()
        for r in self._items:
            en = r.get("enabled", True)
            mark = "🟢" if en else "⚪"
            sch = r.get("schedule") or {}
            when = sch.get("time") or sch.get("at") or ""
            typ = sch.get("type") or ""
            act = "🤖" if sch.get("action") == "agent" else "🔔"
            text = (r.get("text") or r.get("message") or "?")[:60]
            li = QListWidgetItem(f"{mark} {act} {text}  [{typ} {when}]")
            li.setData(Qt.UserRole, r.get("id"))
            self.listw.addItem(li)
            if r.get("id") == cur_id:
                self.listw.setCurrentItem(li)
        if self.listw.count() == 0:
            li = QListWidgetItem("Hatırlatma yok")
            li.setFlags(Qt.NoItemFlags)
            self.listw.addItem(li)

    def _create(self):
        text = self.f_text.text().strip()
        if not text:
            return
        t = self.f_time.time()
        payload = {
            "text": text,
            "schedule": {
                "type": self.f_kind.currentText(),
                "time": f"{t.hour():02d}:{t.minute():02d}",
                "action": self.f_action.currentText(),
            },
        }
        def w():
            return api.post("/api/reminders", payload)
        threading.Thread(target=lambda: w(), daemon=True).start()
        self.f_text.clear()
        self.refresh()

    def _toggle(self, item):
        if not item:
            return
        rid = item.data(Qt.UserRole)
        if not rid:
            return
        def w():
            return api.post(f"/api/reminders/{rid}/toggle", {})
        threading.Thread(target=lambda: w(), daemon=True).start()
        self.refresh()

    def _edit(self):
        item = self.listw.currentItem()
        if not item:
            return
        rid = item.data(Qt.UserRole)
        if not rid:
            return
        r = next((x for x in self._items if x.get("id") == rid), None)
        if not r:
            return
        from PySide6.QtWidgets import QDialog, QDialogButtonBox
        dlg = QDialog(self)
        dlg.setWindowTitle("Hatırlatmayı Düzenle")
        f = QFormLayout(dlg)
        txt = QLineEdit(r.get("text", ""))
        sch = r.get("schedule") or {}
        t = QTimeEdit()
        t.setDisplayFormat("HH:mm")
        parts = str(sch.get("time") or "08:00").split(":")
        try:
            t.setTime(QTime(int(parts[0]), int(parts[1])))
        except (ValueError, IndexError):
            pass
        kind = QComboBox()
        kind.addItems(["daily", "weekly", "once"])
        kind.setCurrentText(sch.get("type") or "daily")
        act = QComboBox()
        act.addItems(["notify", "agent"])
        act.setCurrentText(sch.get("action") or "notify")
        f.addRow("Metin", txt)
        f.addRow("Saat", t)
        f.addRow("Tür", kind)
        f.addRow("Aksiyon", act)
        btns = QDialogButtonBox(QDialogButtonBox.Save
                                | QDialogButtonBox.Cancel)
        f.addRow(btns)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        if dlg.exec() != QDialog.Accepted:
            return
        tm = t.time()
        payload = {
            "text": txt.text().strip(),
            "type": kind.currentText(),
            "time": f"{tm.hour():02d}:{tm.minute():02d}",
            "action": act.currentText(),
            "enabled": r.get("enabled", True),
        }
        def w():
            return api.put(f"/api/reminders/{rid}", payload)
        threading.Thread(target=lambda: w(), daemon=True).start()
        self.refresh()

    def _delete(self):
        item = self.listw.currentItem()
        if not item:
            return
        rid = item.data(Qt.UserRole)
        if not rid:
            return
        if QMessageBox.question(self, "Sil", "Silinsin mi?") \
                != QMessageBox.Yes:
            return
        def w():
            return api.delete(f"/api/reminders/{rid}")
        threading.Thread(target=lambda: w(), daemon=True).start()
        self.refresh()

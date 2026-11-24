"""Yetenekler sayfası — skill paketleri + skill'ler + özel araçlar.

Her liste sağ tık menüsü sunar: Detaylar / Kur / Onayla-Reddet /
Çalıştır / Aç-Kapat / Sil — mevcut REST endpoint'lerine bağlanır.
"""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (QDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox,
                               QPushButton, QTabWidget, QVBoxLayout,
                               QWidget, QInputDialog)

from jarviscore.qtapp import api


def _detail(title: str, obj) -> None:
    dlg = QDialog()
    dlg.setWindowTitle(title)
    dlg.resize(480, 360)
    v = QVBoxLayout(dlg)
    body = QLabel()
    body.setTextInteractionFlags(Qt.TextSelectableByMouse)
    body.setWordWrap(True)
    if isinstance(obj, dict):
        lines = [f"<b>{k}</b>: {val}" for k, val in obj.items()
                 if not isinstance(val, (dict, list))]
        for k, val in obj.items():
            if isinstance(val, (dict, list)):
                import json
                lines.append(f"<b>{k}</b>: "
                             f"{json.dumps(val, ensure_ascii=False)[:300]}")
        body.setText("<br>".join(lines) or "(boş)")
    else:
        body.setText(str(obj))
    v.addWidget(body)
    dlg.exec()


def _bg(fn, *a, **kw):
    threading.Thread(target=lambda: fn(*a, **kw), daemon=True).start()


class _SimpleList(QWidget):
    """Tek endpoint'li liste + opsiyonel sağ-tık menü sağlayıcısı.

    menu_fn(index) -> [(etiket, callable|None), ...] döner; callable
    (self, obj) imzalıdır — None ise pasif başlık."""

    def __init__(self, path: str, fmt, parent=None):
        super().__init__(parent)
        self._path = path
        self._fmt = fmt
        self.menu_fn = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filtrele…")
        self.filter.textChanged.connect(self._apply)
        top.addWidget(self.filter, 1)
        b = QPushButton("Yenile")
        b.clicked.connect(self.refresh)
        top.addWidget(b)
        lay.addLayout(top)
        self.listw = QListWidget()
        lay.addWidget(self.listw, 1)
        self._rows = []
        self._objs = []
        self.refresh()

    def refresh(self):
        def w():
            return api.get(self._path)
        t = threading.Thread(target=self._fetch, args=(w,), daemon=True)
        t.start()

    def _fetch(self, fn):
        try:
            data = fn()
        except Exception:
            return
        items = data if isinstance(data, list) else data.get(
            "items", data.get("packs", data.get("skills",
             data.get("capabilities", data.get("reminders", [])))))
        # kategori dict'i ise (örn. /api/capabilities) düzleştir
        if not items and isinstance(data, dict):
            for cat, val in data.items():
                if isinstance(val, list):
                    for x in val:
                        if isinstance(x, dict):
                            items.append({"_cat": cat, **x})
                        else:
                            items.append({"_cat": cat, "name": str(x)})
        items = [x if isinstance(x, dict) else {"name": str(x)}
                 for x in items]
        self._rows = [self._fmt(x) for x in items]
        self._objs = items
        from PySide6.QtCore import QMetaObject, Qt as _Qt
        QMetaObject.invokeMethod(self, "_render",
                                 _Qt.QueuedConnection)

    @Slot()
    def _render(self):
        self.listw.clear()
        for text, tip in self._rows:
            li = QListWidgetItem(text[:160])
            li.setToolTip(tip or text)
            self.listw.addItem(li)
        self._apply()

    def _apply(self):
        q = self.filter.text().strip().lower()
        for i in range(self.listw.count()):
            it = self.listw.item(i)
            it.setHidden(bool(q) and q not in it.text().lower())

    # -- sağ tık menüsü ----------------------------------------------------
    def contextMenuEvent(self, ev):
        if not self.menu_fn:
            return
        item = self.listw.itemAt(ev.pos())
        if item is None:
            return
        row = self.listw.row(item)
        if row < 0 or row >= len(self._objs):
            return
        obj = self._objs[row]
        actions = self.menu_fn(row, obj) or []
        if not actions:
            return
        menu = QMenu(self)
        for label, fn in actions:
            if fn is None:
                menu.addSeparator()
            else:
                act = menu.addAction(label)
                act.triggered.connect(lambda _c=False, f=fn: f(obj))
        menu.exec(ev.globalPos())


def _pack_fmt(p):
    trig = ", ".join((p.get("triggers") or [])[:4])
    return (f"📦 {p.get('name', '?')} — {p.get('description', '')[:80]}"
            + (f"  [tetik: {trig}]" if trig else ""),
            p.get("name", ""))


def _skill_fmt(s):
    name = s.get("name") or s.get("key") or s.get("id", "?")
    hits = s.get("hits")
    return (f"🧠 {name} [{s.get('status', '?')}]"
            + (f" · {hits} isabet" if hits else "")
            + f" — {(s.get('example_message') or s.get('description') or '')[:70]}",
            str(name))


def _tool_fmt(t):
    return (f"🔧 {t.get('name', t.get('id', '?'))} — "
            f"{(t.get('description') or '')[:80]}",
            t.get("name") or t.get("id") or "")


def _cap_fmt(c):
    kind = c.get("kind") or c.get("type") or c.get("_cat") or "?"
    name = c.get("id") or c.get("name") or c.get("command") or "?"
    desc = c.get("desc") or c.get("description") or ""
    if not desc and isinstance(c.get("triggers"), list):
        desc = "tetik: " + ", ".join(c["triggers"][:3])
    return (f"[{kind}] {name} — {str(desc)[:80]}", str(name))


class CapabilitiesPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.addWidget(QLabel("Yetenekler — sağ tık ile yönet"))
        tabs = QTabWidget()
        self._packs = _SimpleList("/api/skillpacks", _pack_fmt)
        self._skills = _SimpleList("/api/skills", _skill_fmt)
        self._tools = _SimpleList("/api/custom-tools", _tool_fmt)
        self._caps = _SimpleList("/api/capabilities", _cap_fmt)
        tabs.addTab(self._packs, "Skill Paketleri")
        tabs.addTab(self._skills, "Skill'ler")
        tabs.addTab(self._tools, "Özel Araçlar")
        tabs.addTab(self._caps, "Yetenek Haritası")
        lay.addWidget(tabs, 1)
        self._wire_menus()

    # -- menü sağlayıcıları -------------------------------------------------
    def _wire_menus(self):
        p, s, t, c = self._packs, self._skills, self._tools, self._caps
        p.menu_fn = lambda i, o: [
            ("Detaylar", lambda x: _detail("Paket", x)),
            ("SKILL.md kur…", self._pack_install),
            ("Sil", self._pack_delete),
        ]
        s.menu_fn = lambda i, o: [
            ("Detaylar", lambda x: _detail("Skill", x)),
            ("Onayla", lambda x: self._skill_status(x, "approved")),
            ("Reddet", lambda x: self._skill_status(x, "rejected")),
            ("İzle", lambda x: self._skill_status(x, "watching")),
            (None, None),
            ("Pakete dönüştür", self._skill_export),
        ]
        t.menu_fn = lambda i, o: [
            ("Detaylar", lambda x: _detail("Araç", x)),
            ("Çalıştır…", self._tool_run),
            ("Aç/Kapat", self._tool_toggle),
            (None, None),
            ("Sil", self._tool_delete),
        ]
        c.menu_fn = lambda i, o: [
            ("Detaylar", lambda x: _detail("Yetenek", x)),
        ]

    # -- aksiyonlar ---------------------------------------------------------
    def _pack_install(self, obj):
        path, ok = QInputDialog.getText(
            self, "Paket Kur", "SKILL.md veya klasör yolu:")
        if not ok or not path.strip():
            return
        name = obj.get("name") if isinstance(obj, dict) else None
        _bg(lambda: api.post("/api/skillpacks/install",
                             {"path": path.strip(), "name": name}))
        self._packs.refresh()

    def _pack_delete(self, obj):
        name = obj.get("name") if isinstance(obj, dict) else None
        if not name:
            return
        if QMessageBox.question(self, "Sil", f"'{name}' silinsin mi?") \
                != QMessageBox.Yes:
            return
        _bg(lambda: api.delete(f"/api/skillpacks/{name}"))
        self._packs.refresh()

    def _skill_status(self, obj, status):
        sid = obj.get("id") if isinstance(obj, dict) else None
        if not sid:
            return
        _bg(lambda: api.post(f"/api/skills/{sid}/status",
                             {"status": status}))
        self._skills.refresh()

    def _skill_export(self, obj):
        sid = obj.get("id") if isinstance(obj, dict) else None
        if not sid:
            return
        if (obj.get("status") or "") != "approved":
            QMessageBox.information(
                self, "Paketle", "Yalnızca onaylı skill'ler paketlenir.")
            return
        _bg(lambda: api.post(f"/api/skills/{sid}/export", {}))
        self._packs.refresh()

    def _tool_run(self, obj):
        tid = obj.get("id") if isinstance(obj, dict) else None
        if not tid:
            return
        args, ok = QInputDialog.getText(
            self, "Çalıştır", "Argümanlar (opsiyonel):")
        if not ok:
            return
        _bg(lambda: api.post(f"/api/custom-tools/{tid}/run",
                             {"args": args}))

    def _tool_toggle(self, obj):
        tid = obj.get("id") if isinstance(obj, dict) else None
        if not tid:
            return
        _bg(lambda: api.post(f"/api/custom-tools/{tid}/toggle", {}))
        self._tools.refresh()

    def _tool_delete(self, obj):
        tid = obj.get("id") if isinstance(obj, dict) else None
        name = obj.get("name") or tid
        if not tid:
            return
        if QMessageBox.question(self, "Sil",
                                f"'{name}' silinsin mi?") \
                != QMessageBox.Yes:
            return
        _bg(lambda: api.delete(f"/api/custom-tools/{tid}"))
        self._tools.refresh()

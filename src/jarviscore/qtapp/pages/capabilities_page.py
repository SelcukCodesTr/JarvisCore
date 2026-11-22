"""Yetenekler sayfası — skill paketleri + skill'ler + özel araçlar."""

from __future__ import annotations

import threading

from PySide6.QtCore import Slot
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton,
                               QTabWidget, QVBoxLayout, QWidget)

from jarviscore.qtapp import api


class _SimpleList(QWidget):
    """Tek endpoint'li salt-okunur liste."""

    def __init__(self, path: str, fmt, parent=None):
        super().__init__(parent)
        self._path = path
        self._fmt = fmt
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
        self._rows = [self._fmt(x) for x in items]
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
        lay.addWidget(QLabel("Yetenekler"))
        tabs = QTabWidget()
        tabs.addTab(_SimpleList("/api/skillpacks", _pack_fmt),
                    "Skill Paketleri")
        tabs.addTab(_SimpleList("/api/skills", _skill_fmt), "Skill'ler")
        tabs.addTab(_SimpleList("/api/custom-tools", _tool_fmt),
                    "Özel Araçlar")
        tabs.addTab(_SimpleList("/api/capabilities", _cap_fmt),
                    "Yetenek Haritası")
        lay.addWidget(tabs, 1)

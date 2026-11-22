"""Projeler sayfası — proje listesi + görevler + cockpit özeti."""

from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QPushButton,
                               QVBoxLayout, QWidget)

from jarviscore.qtapp import api


class ProjectsPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._projects = []
        self._build()
        self.refresh()

    def _build(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(12)

        # sol: proje listesi
        left = QVBoxLayout()
        top = QHBoxLayout()
        top.addWidget(QLabel("Projeler"))
        top.addStretch(1)
        b = QPushButton("Yenile")
        b.clicked.connect(self.refresh)
        top.addWidget(b)
        left.addLayout(top)
        self.plist = QListWidget()
        self.plist.currentItemChanged.connect(self._sel)
        left.addWidget(self.plist, 1)
        root.addLayout(left, 1)

        # sağ: detay + görevler
        right = QVBoxLayout()
        self.detail = QLabel("Proje seçin.")
        self.detail.setObjectName("dim")
        self.detail.setWordWrap(True)
        right.addWidget(self.detail)

        self.tasks = QListWidget()
        right.addWidget(QLabel("Görevler"))
        right.addWidget(self.tasks, 1)

        self.cockpit = QLabel("")
        self.cockpit.setObjectName("dim")
        self.cockpit.setWordWrap(True)
        right.addWidget(self.cockpit)
        root.addLayout(right, 2)

    def refresh(self):
        def w():
            return api.get("/api/projects")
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
        self._projects = data if isinstance(data, list) else data.get(
            "projects", data.get("items", []))
        cur = self.plist.currentItem()
        cur_id = cur.data(Qt.UserRole) if cur else None
        self.plist.clear()
        for p in self._projects:
            name = p.get("name") or p.get("id", "?")
            tk = p.get("tasks")
            tasks = len(tk) if isinstance(tk, list) else (
                tk if isinstance(tk, int) else "")
            health = p.get("health") or {}
            score = health.get("score")
            suffix = f"  ({tasks})" if tasks != "" else ""
            if score is not None:
                suffix += f"  sağlık {score}"
            li = QListWidgetItem(f"{name}{suffix}")
            li.setData(Qt.UserRole, p.get("id"))
            self.plist.addItem(li)
            if p.get("id") == cur_id:
                self.plist.setCurrentItem(li)
        if self.plist.count() and cur_id is None:
            self.plist.setCurrentRow(0)

    def _sel(self, cur, _p):
        if not cur:
            return
        pid = cur.data(Qt.UserRole)
        p = next((x for x in self._projects if x.get("id") == pid), {})
        bits = [f"<b>{p.get('name')}</b>"]
        for k in ("root_path", "description", "created"):
            v = p.get(k)
            if v:
                bits.append(f"{k}: {v}")
        self.detail.setText("<br>".join(str(b) for b in bits))
        self._load_tasks(pid)
        self._load_cockpit(pid)

    def _load_tasks(self, pid):
        def w():
            return api.get(f"/api/projects/{pid}/tasks")
        t = threading.Thread(target=lambda: self._fetch_tasks(w()),
                             daemon=True)
        t.start()

    def _fetch_tasks(self, data):
        self._pending_tasks = data
        from PySide6.QtCore import QMetaObject, Qt as _Qt
        QMetaObject.invokeMethod(self, "_render_tasks",
                                 _Qt.QueuedConnection)

    @Slot()
    def _render_tasks(self):
        data = getattr(self, "_pending_tasks", None)
        self.tasks.clear()
        items = []
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            items = data.get("tasks", data.get("items", []))
        for tk in items[:100]:
            title = tk.get("title") or tk.get("name") or "?"
            st = tk.get("status") or ""
            pri = tk.get("priority") or ""
            mark = {"done": "✅", "doing": "🔄", "todo": "⬜"}.get(
                st, "•")
            self.tasks.addItem(
                QListWidgetItem(f"{mark} {title}  {st} {pri}"))

    def _load_cockpit(self, pid):
        def w():
            return api.get(f"/api/projects/{pid}/cockpit")
        t = threading.Thread(target=lambda: self._fetch_cockpit(w()),
                             daemon=True)
        t.start()

    def _fetch_cockpit(self, data):
        self._pending_cockpit = data
        from PySide6.QtCore import QMetaObject, Qt as _Qt
        QMetaObject.invokeMethod(self, "_render_cockpit",
                                 _Qt.QueuedConnection)

    @Slot()
    def _render_cockpit(self):
        data = getattr(self, "_pending_cockpit", None)
        if not data:
            self.cockpit.setText("")
            return
        lines = []
        for k, v in (data.items() if isinstance(data, dict) else []):
            if isinstance(v, (str, int, float)):
                lines.append(f"{k}: {v}")
        self.cockpit.setText(" · ".join(lines[:12]))

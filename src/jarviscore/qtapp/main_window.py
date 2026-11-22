"""JarvisCore PySide6 ana penceresi.

Sol navigasyon rayı + QStackedWidget ile native sayfalar; tam web
arayüzü "Web" sayfasında QWebEngineView olarak gömülü kalır (henüz
native'e taşınmayan özellikler için). Üstte araç çubuğu, altta durum
çubuğu + sistem dock'u, tepside hızlı sor/onaylar.
"""

from __future__ import annotations

import sys
from pathlib import Path

import json
import urllib.request

from PySide6.QtCore import (QObject, QSettings, QTimer, Qt,
                            Signal)
from PySide6.QtGui import (QAction, QIcon, QKeySequence, QPainter,
                           QColor, QPen, QPixmap)
from PySide6.QtWidgets import (QApplication, QDockWidget, QFormLayout,
                               QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu,
                               QStackedWidget, QStatusBar,
                               QSystemTrayIcon, QToolBar, QVBoxLayout,
                               QWidget)

from jarviscore.qtapp import theme
from jarviscore.qtapp.pages.capabilities_page import CapabilitiesPage
from jarviscore.qtapp.pages.chat_page import ChatPage
from jarviscore.qtapp.pages.journal_page import JournalPage
from jarviscore.qtapp.pages.models_page import ModelsPage
from jarviscore.qtapp.pages.projects_page import ProjectsPage
from jarviscore.qtapp.pages.reminders_page import RemindersPage
from jarviscore.qtapp.pages.status_page import StatusPage

URL = "http://127.0.0.1:8765"

STATUS_URL = f"{URL}/api/status"
TELEMETRY_URL = f"{URL}/api/telemetry"
PENDING_URL = f"{URL}/api/pending"
ROOT = Path(__file__).resolve().parents[3]


class _NetBus(QObject):
    """Worker thread → GUI thread köprüsü (durum yoklaması)."""
    ready = Signal(dict)


_NET = _NetBus()


def _letter_icon(sym: str, color: str) -> QIcon:
    """Nav için küçük renkli simge — emoji glyph'i QIcon'a çevrilemez,
    onun yerine renkli kare + sembol metni çizilir."""
    pm = QPixmap(22, 22)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(1, 1, 20, 20, 6, 6)
    p.setPen(QColor("white"))
    f = p.font()
    f.setPixelSize(12)
    f.setBold(True)
    p.setFont(f)
    p.drawText(pm.rect(), Qt.AlignCenter, sym)
    p.end()
    return QIcon(pm)


class MainWindow(QMainWindow):
    _quick_reply = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("JarvisCore")
        self.resize(1360, 860)
        self.setMinimumSize(960, 640)

        # --- merkezi: nav rayı + sayfa yığını --------------------------
        central = QWidget()
        central.setObjectName("central")
        lay = QHBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # sol kolon: başlık + nav rayı (tek QStackedWidget yüzeyi —
        # webview artık nav'da yok; tam arayüz gerektiğinde menüden)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)
        hdr = QLabel("  ◈ JARVIS")
        hdr.setStyleSheet(
            f"font-size: 17px; font-weight: 800; color: #7c6cff;"
            f" padding: 14px 10px 10px;")
        ll.addWidget(hdr)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFrameShape(QListWidget.NoFrame)
        ll.addWidget(self.nav, 1)
        ver = QLabel("  core 0.1 · local")
        ver.setObjectName("dim")
        ver.setStyleSheet("padding: 8px 10px; font-size: 10px;")
        ll.addWidget(ver)
        lay.addWidget(left)

        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        # sayfalar — tamamı native; ağır webview nav'dan kaldırıldı
        # (modül duruyor, menu→"Tam arayüz" ile açılabilir)
        self.pages = {
            "Sohbet": ChatPage(),
            "Durum": StatusPage(),
            "Projeler": ProjectsPage(),
            "Hatırlatmalar": RemindersPage(),
            "Yetenekler": CapabilitiesPage(),
            "Günlük": JournalPage(),
            "Modeller": ModelsPage(),
        }
        icons = {"Sohbet": ("S", "#7c6cff"), "Durum": ("D", "#4ec9a0"),
                 "Projeler": ("P", "#56b6c2"), "Hatırlatmalar": ("H", "#e6b450"),
                 "Yetenekler": ("Y", "#c678dd"), "Günlük": ("G", "#8b91a7"),
                 "Modeller": ("M", "#e06c75")}
        self._nav_index = {}
        for i, (name, page) in enumerate(self.pages.items()):
            self.stack.addWidget(page)
            sym, color = icons.get(name, ("•", "#8b91a7"))
            it = QListWidgetItem(name)
            it.setIcon(_letter_icon(sym, color))
            self.nav.addItem(it)
            self._nav_index[name] = i
        self.nav.setCurrentRow(0)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self._web_page = None
        self._web_view_ref = None

        # Araç çubuğu — sık kullanılan eylemler
        tb = QToolBar("Gezinme")
        tb.setMovable(False)
        self.addToolBar(tb)
        act_reload = QAction("Yenile", self)
        act_reload.setShortcut(QKeySequence("Ctrl+R"))
        act_reload.triggered.connect(self._refresh_current)
        tb.addAction(act_reload)
        act_home = QAction("Sohbete dön", self)
        act_home.triggered.connect(
            lambda: self.nav.setCurrentRow(self._nav_index["Sohbet"]))
        tb.addAction(act_home)

        # Menü — Dosya / Görünüm / Yardım
        mb = self.menuBar()
        m_file = mb.addMenu("&Dosya")
        a_quit = QAction("Çı&kış", self)
        a_quit.setShortcut(QKeySequence("Ctrl+Q"))
        a_quit.triggered.connect(self._real_quit)
        m_file.addAction(a_quit)

        m_view = mb.addMenu("&Görünüm")
        a_web = QAction("Tam web arayüzü (eski)", self)
        a_web.triggered.connect(self._open_legacy_web)
        m_view.addAction(a_web)

        m_help = mb.addMenu("&Yardım")
        a_help = QAction("JarvisCore hakkında", self)
        a_help.triggered.connect(self._about)
        m_help.addAction(a_help)

        # Durum çubuğu — sayfa yükleme durumu (web lazy; bağlantılar
        # _ensure_web içinde kurulur)

        # Native sistem paneli — /api istekleri worker thread'de
        _NET.ready.connect(self._on_net)
        self._build_status_dock()
        m_view.addAction(self._status_dock.toggleViewAction())
        # dock başlangıç genişliği — daraltılabilir, çok geniş olmasın
        self.resizeDocks([self._status_dock], [220],
                         Qt.Horizontal)
        self._status_timer = QTimer(self)
        self._status_timer.timeout.connect(self._refresh_status)
        self._status_timer.start(5000)
        self._refresh_status()

        # Sistem tepsisi + pencere durum kalıcılığı
        self._build_tray()
        self._restore_geometry()

    # -- sayfa yenileme / eski web arayüzü ---------------------------------

    def _refresh_current(self) -> None:
        """Ctrl+R — aktif native sayfayı tazeler."""
        w = self.stack.currentWidget()
        fn = getattr(w, "refresh", None)
        if callable(fn):
            fn()
            self.statusBar().showMessage("Yenilendi")
        else:
            self.statusBar().showMessage("Bu sayfa yenilenemez")

    def _open_legacy_web(self) -> None:
        """Eski tam web arayüzünü ayrı pencerede açar (geçiş dönemi)."""
        from PySide6.QtWidgets import QDialog
        from jarviscore.qtapp.pages.web_page import WebPage
        dlg = QDialog(self)
        dlg.setWindowTitle("JarvisCore — Web arayüzü")
        dlg.resize(1200, 800)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(WebPage(dlg))
        dlg.exec()

    # -- tepsi / pencere durumu -------------------------------------------

    def _build_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self._tray = QSystemTrayIcon(self)
        self._tray.setToolTip("JarvisCore")
        icon = self.windowIcon()
        if icon.isNull():
            from PySide6.QtWidgets import QStyle
            try:
                icon = QApplication.style().standardIcon(
                    QStyle.StandardPixmap.SP_ComputerIcon)
            except Exception:
                icon = QIcon()
        self._base_icon = icon
        self._tray.setIcon(icon)
        menu = QMenu()
        a_ask = menu.addAction("Hızlı Sor…")
        a_ask.triggered.connect(self._tray_quick_ask)
        self._a_pending = menu.addAction("Onay Bekleyenler")
        self._a_pending.triggered.connect(self._tray_pending)
        a_show = menu.addAction("Göster")
        a_show.triggered.connect(self._tray_show)
        a_quit = menu.addAction("Çıkış")
        a_quit.triggered.connect(self._real_quit)
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(
            lambda r: self._tray_show()
            if r == QSystemTrayIcon.Trigger
            else None)
        self._tray.show()

    def _tray_show(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _tray_quick_ask(self) -> None:
        """Tepsiden tek satır soru → /api/chat → yanıtı göster.

        Pencere açmadan çalışır; model meşgulse kısa timeout ile
        nazikçe vazgeçer."""
        from PySide6.QtWidgets import QInputDialog, QMessageBox
        text, ok = QInputDialog.getText(
            self, "JarvisCore", "Jarvis'e sor:")
        if not ok or not text.strip():
            return
        self._tray.showMessage("JarvisCore", "Düşünüyor…",
                               QSystemTrayIcon.Information, 3000)
        import json as _json
        import urllib.request

        def _worker():
            try:
                req = urllib.request.Request(
                    "http://127.0.0.1:8765/api/chat",
                    data=_json.dumps({"message": text.strip()}).encode(),
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=180) as r:
                    reply = _json.loads(r.read()).get("reply", "")
                self._quick_reply.emit(reply[:4000] or "(boş yanıt)")
            except Exception as e:  # noqa: BLE001
                self._quick_reply.emit(f"Hata: {e}")

        import threading
        self._quick_reply.connect(
            lambda t: QMessageBox.information(self, "Jarvis", t))
        threading.Thread(target=_worker, daemon=True).start()

    def _tray_pending(self) -> None:
        """Tepsiden bekleyen onayları gör/onayla/reddet — native."""
        from PySide6.QtWidgets import QMessageBox
        try:
            with urllib.request.urlopen(
                    f"{URL}/api/pending", timeout=10) as r:
                data = json.loads(r.read())
        except Exception as e:
            QMessageBox.warning(self, "JarvisCore",
                                f"Sunucuya ulaşılamadı: {e}")
            return
        n = data.get("count", 0)
        if not n:
            QMessageBox.information(self, "JarvisCore",
                                    "Onay bekleyen işlem yok.")
            return
        items = data.get("pending") or []
        desc = "\n".join(
            f"• {p.get('desc') or p.get('tool') or p.get('kind') or '?'}"
            for p in items[:8])
        box = QMessageBox(self)
        box.setWindowTitle("JarvisCore — Onaylar")
        box.setText(f"{n} işlem onayınızı bekliyor:")
        box.setDetailedText(desc + (f"\n… +{n - 8} daha" if n > 8 else ""))
        b_yes = box.addButton("Tümünü Onayla", QMessageBox.AcceptRole)
        b_no = box.addButton("Tümünü Reddet", QMessageBox.DestructiveRole)
        box.addButton("Vazgeç", QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is b_yes:
            self._pending_call("/api/approve")
        elif clicked is b_no:
            self._pending_call("/api/reject")

    def _pending_call(self, path: str) -> None:
        def _w():
            try:
                req = urllib.request.Request(
                    f"{URL}{path}", data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST")
                with urllib.request.urlopen(req, timeout=30) as r:
                    res = json.loads(r.read())
                self._quick_reply.emit(
                    "✅ " + str(res.get("reply", "Tamam"))[:1500])
            except Exception as e:
                self._quick_reply.emit(f"Hata: {e}")
        threading.Thread(target=_w, daemon=True).start()

    def _real_quit(self) -> None:
        self._quitting = True
        QApplication.quit()

    def _settings(self) -> QSettings:
        return QSettings("JarvisCore", "JarvisCore")

    def _restore_geometry(self) -> None:
        s = self._settings()
        geo = s.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            self.resize(1360, 860)

    def closeEvent(self, ev) -> None:
        # X butonu = tepsiye küçült — arka plan işleri (hatırlatmalar,
        # görev kuyruğu, medya) çalışmaya devam eder. Gerçek çıkış
        # yalnızca tepsi menüsündeki "Çıkış" / Ctrl+Q / Dosya>Çıkış.
        self._settings().setValue("geometry", self.saveGeometry())
        if (getattr(self, "_tray", None) is not None
                and not getattr(self, "_quitting", False)):
            self.hide()
            ev.ignore()
            return
        super().closeEvent(ev)

    def _build_status_dock(self) -> None:
        dock = QDockWidget("Sistem", self)
        dock.setObjectName("statusDock")
        self._status_dock = dock
        page = QWidget()
        form = QFormLayout(page)
        self._st_model = QLabel("—")
        self._st_backend = QLabel("—")
        self._st_mode = QLabel("—")
        self._st_ram = QLabel("—")
        self._st_vram = QLabel("—")
        self._st_foreign = QLabel("—")
        form.addRow("Model", self._st_model)
        form.addRow("Backend", self._st_backend)
        form.addRow("Mod", self._st_mode)
        form.addRow("RAM boş", self._st_ram)
        form.addRow("VRAM boş", self._st_vram)
        self._st_tps = QLabel("—")
        self._st_gpu = QLabel("—")
        form.addRow("Token/s", self._st_tps)
        form.addRow("GPU", self._st_gpu)
        form.addRow("Yabancı llama", self._st_foreign)
        dock.setWidget(page)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)

    @staticmethod
    def _fmt_mb(mb) -> str:
        try:
            return f"{int(mb):,} MB".replace(",", ".")
        except (TypeError, ValueError):
            return "—"

    def _refresh_status(self) -> None:
        """Tüm yoklamayı tek worker thread'de yapar — GUI asla bloklanmaz."""
        if getattr(self, "_net_busy", False):
            return
        self._net_busy = True

        def work():
            out = {}
            try:
                with urllib.request.urlopen(STATUS_URL, timeout=3) as r:
                    out["status"] = json.loads(r.read().decode("utf-8"))
            except Exception:
                out["status"] = None
            try:
                with urllib.request.urlopen(PENDING_URL, timeout=2) as r:
                    out["pending"] = int(
                        json.loads(r.read()).get("count", 0))
            except Exception:
                out["pending"] = None
            try:
                with urllib.request.urlopen(TELEMETRY_URL, timeout=3) as r:
                    out["telemetry"] = json.loads(r.read().decode("utf-8"))
            except Exception:
                out["telemetry"] = None
            _NET.ready.emit(out)

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _on_net(self, data: dict) -> None:
        self._net_busy = False
        st = data.get("status")
        if st is None:
            self._st_backend.setText("sunucuya ulaşılamıyor")
        else:
            self._st_model.setText(st.get("active_model") or "—")
            llm = st.get("llm") or {}
            # /api/status şeması: running/reachable/loaded_model
            if llm.get("running"):
                state = "çalışıyor"
            elif llm.get("reachable"):
                state = "ulaşılabilir"
            else:
                state = "kapalı"
            loaded = llm.get("loaded_model")
            self._st_backend.setText(
                f"llama.cpp · {state}"
                + (f" · {loaded}" if loaded else ""))
            self._st_mode.setText(st.get("mode", "—"))
            res = st.get("resources") or {}
            self._st_ram.setText(self._fmt_mb(res.get("ram_free_mb")))
            self._st_vram.setText(self._fmt_mb(res.get("vram_free_mb")))
            foreign = res.get("foreign_llama") or []
            self._st_foreign.setText(
                "yok" if not foreign else f"{len(foreign)} süreç ⚠")
        n = data.get("pending")
        if n is not None:
            self._apply_pending(n)
        tel = data.get("telemetry")
        if tel is not None:
            self._apply_telemetry(tel)

    def _apply_pending(self, n: int) -> None:
        """Tepsi + nav 'Durum' satırına onay sayacını yansıtır."""
        idx = self._nav_index.get("Durum")
        if idx is not None:
            it = self.nav.item(idx)
            it.setText(f"Durum  ({n})" if n else "Durum")
        if getattr(self, "_a_pending", None) is not None:
            self._a_pending.setText(
                f"Onay Bekleyenler ({n})" if n else "Onay Bekleyenler")
        if getattr(self, "_tray", None) is not None:
            self._tray.setToolTip(
                f"JarvisCore — {n} onay bekliyor" if n else "JarvisCore")
            # Rozet: onay varken tepsi ikonunda kırmızı sayaç
            self._tray.setIcon(
                self._badge_icon(n) if n else self._base_icon)

    def _badge_icon(self, n: int) -> QIcon:
        """Ana ikonun sağı üstünde kırmızı onay sayacı."""
        from PySide6.QtCore import QRect
        base = getattr(self, "_base_icon", None) or self.windowIcon()
        pm = base.pixmap(64, 64)
        if pm.isNull():
            pm = QPixmap(64, 64)
            pm.fill(Qt.transparent)
        pm = pm.scaled(64, 64, Qt.KeepAspectRatio,
                       Qt.SmoothTransformation)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor("#e06c75"))
        p.setPen(QPen(Qt.NoPen))
        p.drawEllipse(38, 0, 24, 24)
        p.setPen(QColor("white"))
        f = p.font()
        f.setBold(True)
        f.setPixelSize(13)
        p.setFont(f)
        p.drawText(QRect(38, 0, 24, 24), Qt.AlignCenter,
                   str(min(n, 99)))
        p.end()
        return QIcon(pm)

    def _apply_telemetry(self, t: dict) -> None:
        tk = t.get("tokens") or {}
        tps = tk.get("gen_tps")
        self._st_tps.setText(f"{tps} t/s" if tps is not None else "—")
        g = t.get("gpu") or {}
        if g.get("gpu_temp_c") is not None:
            self._st_gpu.setText(
                f"{g.get('gpu_util_pct')}% · {g.get('gpu_temp_c')}°C · "
                f"VRAM {self._fmt_mb(g.get('vram_used_mb'))}")

    def _refresh_pending_badge(self) -> None:
        """Geriye dönük uyumluluk — artık _refresh_status üzerinden."""
        self._refresh_status()

    def _refresh_telemetry(self) -> None:
        """Geriye dönük uyumluluk — artık _refresh_status üzerinden."""
        self._refresh_status()

    def _about(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.about(
            self, "JarvisCore",
            "Yerel yapay zekâ kişisel üretim ortamı\n\n"
            "Backend: FastAPI + llama.cpp\nArayüz: PySide6 (Qt WebEngine)\n"
            f"Kaynak: {ROOT}")

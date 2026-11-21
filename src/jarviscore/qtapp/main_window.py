"""JarvisCore PySide6 ana penceresi.

Web arayüzünü QWebEngineView'de barındırır; üstte native araç çubuğu,
altta durum çubuğu. Port doluysa mevcut sunucuya bağlanır.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QMainWindow, QStatusBar, QToolBar,
                               QWidget)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEngineSettings

URL = "http://127.0.0.1:8765"
ROOT = Path(__file__).resolve().parents[3]


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("JarvisCore")
        self.resize(1360, 860)
        self.setMinimumSize(960, 640)

        # Web arayüzü
        self.view = QWebEngineView()
        s = self.view.settings()
        s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        self.view.load(QUrl(URL))
        self.setCentralWidget(self.view)

        # Araç çubuğu — sık kullanılan eylemler
        tb = QToolBar("Gezinme")
        tb.setMovable(False)
        self.addToolBar(tb)
        act_reload = QAction("Yenile", self)
        act_reload.setShortcut(QKeySequence("Ctrl+R"))
        act_reload.triggered.connect(self.view.reload)
        tb.addAction(act_reload)
        act_home = QAction("Ana sayfa", self)
        act_home.triggered.connect(lambda: self.view.load(QUrl(URL)))
        tb.addAction(act_home)

        # Menü — Dosya / Görünüm / Yardım
        mb = self.menuBar()
        m_file = mb.addMenu("&Dosya")
        a_quit = QAction("Çı&kış", self)
        a_quit.setShortcut(QKeySequence("Ctrl+Q"))
        a_quit.triggered.connect(self.close)
        m_file.addAction(a_quit)

        m_view = mb.addMenu("&Görünüm")
        a_dev = QAction("Geliştirici araçları", self)
        a_dev.setShortcut(QKeySequence("F12"))
        a_dev.triggered.connect(self._toggle_devtools)
        m_view.addAction(a_dev)

        m_help = mb.addMenu("&Yardım")
        a_help = QAction("JarvisCore hakkında", self)
        a_help.triggered.connect(self._about)
        m_help.addAction(a_help)

        # Durum çubuğu — sayfa yükleme durumu
        self.statusBar().showMessage("JarvisCore başlatılıyor…")
        self.view.loadStarted.connect(
            lambda: self.statusBar().showMessage("Yükleniyor…"))
        self.view.loadFinished.connect(self._on_loaded)

    def _toggle_devtools(self) -> None:
        from PySide6.QtWebEngineCore import QWebEnginePage
        try:
            self.view.page().triggerAction(
                QWebEnginePage.WebAction.OpenDevTools)
        except Exception:
            self.statusBar().showMessage(
                "Geliştirici araçları kullanılamıyor")

    def _on_loaded(self, ok: bool) -> None:
        self.statusBar().showMessage(
            "Hazır — " + ("bağlantı OK" if ok else "bağlantı hatası"))

    def _about(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.about(
            self, "JarvisCore",
            "Yerel yapay zekâ kişisel üretim ortamı\n\n"
            "Backend: FastAPI + llama.cpp\nArayüz: PySide6 (Qt WebEngine)\n"
            f"Kaynak: {ROOT}")

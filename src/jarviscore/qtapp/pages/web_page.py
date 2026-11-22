"""Web sayfası — QWebEngineView ile tam web arayüzü (geçiş dönemi).

Native sayfalar henüz kapsamadığı özellikler (medya, yetenekler,
ayarlar, dosyalar vb.) için tam arayüzü gömer.
"""

from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QVBoxLayout, QWidget

URL = "http://127.0.0.1:8765"


class WebPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.view = QWebEngineView(self)
        s = self.view.settings()
        s.setAttribute(
            QWebEngineSettings.WebAttribute
            .LocalContentCanAccessRemoteUrls, True)
        s.setAttribute(
            QWebEngineSettings.WebAttribute
            .LocalContentCanAccessFileUrls, True)
        lay.addWidget(self.view)
        self.view.load(QUrl(URL))

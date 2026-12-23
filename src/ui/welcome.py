"""
ui/welcome.py
=============
Hiç belge açık değilken gösterilen açılış ekranı: sürükle-bırak alanı,
"Dosya aç" düğmesi ve son açılan dosyalar.
"""

from __future__ import annotations

import os
from typing import Callable, List

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget

import appinfo
from ui import theme
from ui.icons import icon, logo_pixmap, pixmap as icon_pixmap


# karşılamadaki kısa yollar: (anahtar, simge, ad)
QUICK = [("scan", "scan", "Tara"), ("phone", "phone", "Telefondan al"), ("merge", "merge", "Birleştir"),
         ("split", "split", "Böl")]
if appinfo.KURUMSAL:
    QUICK.pop(1)


def _hide_button(tip: str = "Listeden gizle (dosya silinmez)") -> QToolButton:
    b = QToolButton()
    b.setObjectName("recentHide")
    b.setText("×")
    b.setToolTip(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setFixedSize(24, 24)
    return b


class RecentMenuRow(QWidget):
    """Dosya → Son açılanlar menüsündeki satır: ad + × (yalnız görünümden gizler)."""

    def __init__(self, path: str, on_open: Callable[[], None], on_hide: Callable[[], None]):
        super().__init__()
        self.path = path
        h = QHBoxLayout(self)
        h.setContentsMargins(6, 1, 6, 1)
        h.setSpacing(4)
        self.btn = QPushButton(icon("file" if path.lower().endswith(".pdf") else "image"), os.path.basename(path))
        self.btn.setObjectName("recentMenuItem")
        self.btn.setFlat(True)
        self.btn.setToolTip(path)
        self.btn.setStyleSheet("text-align:left; padding:4px 8px; border:none;")
        self.btn.clicked.connect(on_open)
        self.hide_btn = _hide_button()
        self.hide_btn.clicked.connect(on_hide)
        h.addWidget(self.btn, 1)
        h.addWidget(self.hide_btn)
        self.setMinimumWidth(280)


class _RecentRow(QPushButton):
    hideRequested = Signal(str)

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.setObjectName("recentItem")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(path)
        h = QHBoxLayout(self)
        h.setContentsMargins(12, 8, 12, 8)
        h.setSpacing(12)
        ext = os.path.splitext(path)[1].lower()
        ico = QLabel()
        ico.setPixmap(icon_pixmap("file" if ext == ".pdf" else "image", 20,
                                  theme.current()["accent_text"], self.devicePixelRatioF()))
        ico.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        h.addWidget(ico)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        name = QLabel(os.path.basename(path))
        name.setObjectName("recentName")
        folder = QLabel()
        folder.setObjectName("recentFolder")
        folder.setText(folder.fontMetrics().elidedText(os.path.dirname(path),
                                                       Qt.TextElideMode.ElideMiddle, 440))
        for lbl in (name, folder):
            lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            texts.addWidget(lbl)
        h.addLayout(texts, 1)
        self.hide_btn = _hide_button()
        self.hide_btn.clicked.connect(lambda: self.hideRequested.emit(path))
        h.addWidget(self.hide_btn)
        self.setMinimumHeight(52)


class WelcomeScreen(QWidget):
    openRequested = Signal()
    recentRequested = Signal(str)
    recentHidden = Signal(str)
    galleryRequested = Signal()
    folderRequested = Signal()
    cardRequested = Signal(str)          # QUICK anahtarı

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("welcome")
        # kısa ekranda (1366×768) içerik ezilmesin, kaysın
        body = QWidget()
        body.setObjectName("welcomeBody")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(body)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)      # tekerlekle kayar; tuvalin ortasında çizgi durmasın
        scroll.viewport().setAutoFillBackground(False)
        body.setAutoFillBackground(False)
        full = QVBoxLayout(self)
        full.setContentsMargins(0, 0, 0, 0)
        full.addWidget(scroll)
        outer = QVBoxLayout(body)
        outer.setContentsMargins(20, 20, 20, 10)
        outer.addStretch(2)

        card = QWidget()
        card.setObjectName("welcomeCard")          # tuvalin noktaları yazıların arasından geçmesin
        card.setMaximumWidth(560)
        v = QVBoxLayout(card)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(18)

        self._logo = QLabel()
        self._logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self._logo)
        title = QLabel("Dosyalarınızı tuvale bırakın")
        title.setObjectName("welcomeTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub = QLabel("Belge ve resimleri okuyun, işaretleyin, düzenleyin, birleştirin.")
        sub.setObjectName("welcomeSub")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(title)
        v.addWidget(sub)

        self.drop = QFrame()
        self.drop.setObjectName("dropZone")
        dv = QVBoxLayout(self.drop)
        dv.setContentsMargins(24, 30, 24, 30)
        dv.setSpacing(12)
        self._drop_icon = QLabel()
        self._drop_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dv.addWidget(self._drop_icon)
        hint = QLabel("Sürükleyip bırakın ya da seçin")
        hint.setObjectName("dropHint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dv.addWidget(hint)
        fmt = QLabel("PDF · JPG, PNG, HEIC, TIFF · DOCX, XLSX, PPTX · UDF, EML, MSG · EPUB, TXT")
        fmt.setObjectName("dropFormats")
        fmt.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dv.addWidget(fmt)
        self.btn_open = QPushButton(icon("open", "on_accent"), "Dosya aç")
        self.btn_open.setObjectName("primary")
        self.btn_open.setIconSize(QSize(18, 18))
        self.btn_open.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open.setMinimumHeight(38)
        self.btn_open.clicked.connect(self.openRequested.emit)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.btn_open)
        self.btn_folder = QPushButton(icon("folder"), "Klasör aç")
        self.btn_folder.setObjectName("secondary")
        self.btn_folder.setIconSize(QSize(18, 18))
        self.btn_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_folder.setMinimumHeight(38)
        self.btn_folder.setToolTip("Bir klasördeki PDF'leri (alt klasörler dahil) tuvale açar")
        self.btn_folder.clicked.connect(self.folderRequested.emit)
        row.addWidget(self.btn_folder)
        self.btn_gallery = QPushButton(icon("images"), "Çok sayıda fotoğraf")
        self.btn_gallery.setObjectName("secondary")
        self.btn_gallery.setIconSize(QSize(18, 18))
        self.btn_gallery.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_gallery.setMinimumHeight(38)
        self.btn_gallery.setToolTip("Görsel masası: fotoğrafları önizlemeyle ayıklayın, döndürün, PDF'e birleştirin (Ctrl+Shift+G)")
        self.btn_gallery.clicked.connect(self.galleryRequested.emit)
        row.addWidget(self.btn_gallery)
        row.addStretch(1)
        dv.addSpacing(4)
        dv.addLayout(row)
        shortcut = QLabel("ya da Ctrl+O")
        shortcut.setObjectName("dropFormats")
        shortcut.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dv.addWidget(shortcut)
        v.addWidget(self.drop)

        quick = QHBoxLayout()
        quick.setSpacing(4)
        quick.addStretch(1)
        self.cards = {}
        for key, ico, text in QUICK:
            b = QPushButton(icon(ico), text)
            b.setObjectName("quickLink")
            b.setIconSize(QSize(18, 18))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.cardRequested.emit(k))
            quick.addWidget(b)
            self.cards[key] = b
        quick.addStretch(1)
        v.addLayout(quick)

        self.recent_title = QLabel("Son açılanlar")
        self.recent_title.setObjectName("sectionTitle")
        v.addWidget(self.recent_title)
        self.recent_box = QVBoxLayout()
        self.recent_box.setSpacing(4)
        v.addLayout(self.recent_box)

        h = QHBoxLayout()
        h.addStretch(1)
        h.addWidget(card, 4)
        h.addStretch(1)
        outer.addLayout(h)
        outer.addStretch(3)
        self._recent: List[str] = []
        self.refresh_theme()

    def refresh_theme(self) -> None:
        self._logo.setPixmap(logo_pixmap(64, self.devicePixelRatioF()))
        self._drop_icon.setPixmap(icon_pixmap("download", 40, theme.current()["accent_text"],
                                              self.devicePixelRatioF()))
        self.set_recent(self._recent)

    def set_recent(self, paths: List[str]) -> None:
        self._recent = [p for p in paths if os.path.exists(p)][:6]
        while self.recent_box.count():
            item = self.recent_box.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for p in self._recent:
            row = _RecentRow(p)
            row.clicked.connect(lambda _=False, path=p: self.recentRequested.emit(path))
            row.hideRequested.connect(self.recentHidden.emit)
            self.recent_box.addWidget(row)
        self.recent_title.setVisible(bool(self._recent))

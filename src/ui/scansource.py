"""
ui/scansource.py
================
"Tara" komutunun kaynak seçici penceresi: Dosyalar · Telefondan · Açık belge. Açık belgede kapsam
(bu sayfa / sayfa aralığı / tüm belge) ve sonucun yeri (aynı PDF'te yerine / yeni PDF) seçilir.
"""

from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QRadioButton, QVBoxLayout, QWidget,
)

import appinfo
import pdfops
from ui.icons import icon

SOURCES = ("files", "phone", "doc")


class _SourceCard(QFrame):
    """Büyük, tıklanabilir seçim kartı: simge + başlık + açıklama; içindeki radyo düğmesini yönetir."""

    def __init__(self, radio: QRadioButton, icon_name: str, title: str, desc: str):
        super().__init__()
        self.radio = radio
        self.setObjectName("sourceCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        h = QHBoxLayout(self)
        h.setContentsMargins(14, 12, 14, 12)
        h.setSpacing(12)
        ic = QLabel()
        ic.setPixmap(icon(icon_name).pixmap(QSize(30, 30)))
        ic.setFixedSize(34, 34)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h.addWidget(ic)
        col = QVBoxLayout()
        col.setSpacing(1)
        t = QLabel(title)
        t.setObjectName("cardTitle")
        d = QLabel(desc)
        d.setObjectName("hint")
        d.setWordWrap(True)
        col.addWidget(t)
        col.addWidget(d)
        h.addLayout(col, 1)
        radio.setText("")
        radio.setFixedWidth(22)
        h.addWidget(radio)
        radio.toggled.connect(self._sync)
        self._sync()

    def _sync(self, *_):
        self.setProperty("selected", self.radio.isChecked())
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, e):
        if self.radio.isEnabled():
            self.radio.setChecked(True)
        super().mousePressEvent(e)


class ScanSourceDialog(QDialog):
    def __init__(self, main, page_count: int = 0, current_page: int = 0):
        super().__init__(main)
        self.setWindowTitle("Tara")
        self.setMinimumWidth(480)
        self._n = page_count
        self._cur = current_page
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(8)
        t = QLabel("Neyi taramak istiyorsunuz?")
        t.setObjectName("propTitle")
        v.addWidget(t)
        self.r_files = QRadioButton("Dosyalar — fotoğraf ya da PDF seç")
        self.r_phone = QRadioButton("Telefondan — QR ile fotoğraf çek / gönder")
        self.r_doc = QRadioButton("Açık belge — sayfalarını temizle ve düzelt")
        self.r_files.setChecked(True)
        cards = (
            _SourceCard(self.r_files, "folder_open", "Dosyalar", "Bilgisayardan fotoğraf ya da PDF seçin"),
            _SourceCard(self.r_phone, "phone", "Telefondan", "QR okutun, telefonla çekin ya da gönderin"),
            _SourceCard(self.r_doc, "scan", "Açık belge", "Açık belgenin sayfalarını temizleyip düzeltin"),
        )
        for c in cards:
            v.addWidget(c)
        cards[1].setVisible(not appinfo.KURUMSAL)
        self.r_doc.setEnabled(page_count > 0)
        if page_count <= 0:
            cards[2].setEnabled(False)
            cards[2].setToolTip("Önce bir belge açın.")

        self.doc_box = QWidget()
        d = QVBoxLayout(self.doc_box)
        d.setContentsMargins(24, 0, 0, 0)
        self.r_page = QRadioButton(f"Yalnız bu sayfa ({current_page + 1})")
        self.r_range = QRadioButton("Sayfa aralığı")
        self.r_all = QRadioButton(f"Tüm belge ({page_count} sayfa)")
        self.r_all.setChecked(True)
        self.ed_range = QLineEdit()
        self.ed_range.setPlaceholderText("örn. 1-3, 5")
        self.ed_range.textChanged.connect(self._check)
        d.addWidget(self.r_page)
        rr = QHBoxLayout()
        rr.addWidget(self.r_range)
        rr.addWidget(self.ed_range, 1)
        d.addLayout(rr)
        d.addWidget(self.r_all)
        d.addWidget(QLabel("Sonuç:"))
        self.r_replace = QRadioButton("Aynı PDF'te sayfaların yerine koy (geri alınabilir)")
        self.r_new = QRadioButton("Yeni PDF olarak kaydet")
        self.r_replace.setChecked(True)
        d.addWidget(self.r_replace)
        d.addWidget(self.r_new)
        v.addWidget(self.doc_box)
        self._g_src, self._g_scope, self._g_out = QButtonGroup(self), QButtonGroup(self), QButtonGroup(self)
        for g, rs in ((self._g_src, (self.r_files, self.r_phone, self.r_doc)), (self._g_scope, (self.r_page, self.r_range, self.r_all)),
                      (self._g_out, (self.r_replace, self.r_new))):
            for r in rs:
                g.addButton(r)
        self.lbl_err = QLabel("")
        self.lbl_err.setStyleSheet("color:#d14")
        v.addWidget(self.lbl_err)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_cancel = QPushButton("Vazgeç")
        self.btn_ok = QPushButton("Devam")
        self.btn_ok.setObjectName("primary")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok.clicked.connect(self.accept)
        row.addWidget(self.btn_cancel)
        row.addWidget(self.btn_ok)
        v.addLayout(row)
        for r in (self.r_files, self.r_phone, self.r_doc, self.r_page, self.r_range, self.r_all):
            r.toggled.connect(self._check)
        self._check()

    def source(self) -> str:
        return "doc" if self.r_doc.isChecked() else "phone" if self.r_phone.isChecked() else "files"

    def pages(self) -> Optional[List[int]]:
        """Seçilen 0 tabanlı sayfa dizinleri; geçersiz aralıkta None."""
        if self.r_page.isChecked():
            return [self._cur]
        if self.r_range.isChecked():
            try:
                return sorted(set(pdfops.parse_ranges(self.ed_range.text(), self._n)))
            except ValueError:
                return None
        return list(range(self._n))

    def replace(self) -> bool:
        return self.r_replace.isChecked()

    def _check(self, *_):
        doc = self.r_doc.isChecked()
        self.doc_box.setVisible(doc)
        self.ed_range.setEnabled(self.r_range.isChecked())
        msg = ""
        if doc and self.r_range.isChecked():
            try:
                pdfops.parse_ranges(self.ed_range.text(), self._n)
                if not self.ed_range.text().strip():
                    msg = "Bir sayfa aralığı yazın."
            except ValueError as ex:
                msg = str(ex)
        self.lbl_err.setText(msg)
        self.btn_ok.setEnabled(not msg)

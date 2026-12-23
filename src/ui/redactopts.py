"""
ui/redactopts.py
================
Sansür seçenekleri (dolgu rengi hazırları + etiket metni): özellik çubuğundaki Sansür sayfası ve KVKK penceresi
aynı bileşeni kullanır; değerler `main.state.redact_color` / `main.state.redact_label` içinde tutulur.
"""

from __future__ import annotations

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QBoxLayout, QComboBox, QHBoxLayout, QLabel, QPushButton, QWidget

FILL_PRESETS = (("Siyah", "#000000"), ("Koyu gri", "#404040"), ("Beyaz", "#ffffff"))
LABEL_PRESETS = ("", "GİZLİ", "[KARARTILDI]", "KVKK")


class RedactOptions(QWidget):
    def __init__(self, main, parent=None, inline: bool = False):
        """`inline`: özellik çubuğu için tek satır; pencerelerde iki satır."""
        super().__init__(parent)
        self._main = main
        self.captions = []                   # dar çubukta gizlenenler
        v = QBoxLayout(QBoxLayout.Direction.LeftToRight if inline else QBoxLayout.Direction.TopToBottom, self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12 if inline else 6)

        row = QHBoxLayout()
        row.setSpacing(6)
        self._caption(row, "Dolgu")
        self.preset_btns = []
        for name, hexcol in FILL_PRESETS:
            b = QPushButton(name)
            b.setObjectName("segBtn")
            b.setCheckable(True)
            b.clicked.connect(lambda _c=False, h=hexcol: self.set_fill(QColor(h)))
            row.addWidget(b)
            self.preset_btns.append((hexcol, b))
            self.captions.append(b)          # dar çubukta renk düğmesi yeter
        if not inline:
            row.addStretch(1)
        v.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(6)
        self._caption(row, "Etiket")
        self.label_combo = QComboBox()
        self.label_combo.setEditable(True)
        for t in LABEL_PRESETS:
            self.label_combo.addItem(t)
        self.label_combo.lineEdit().setPlaceholderText("Kutunun üstüne yazılacak metin (isteğe bağlı)")
        self.label_combo.setCurrentText(main.state.redact_label)
        self.label_combo.currentTextChanged.connect(self._label_changed)
        self.label_combo.setToolTip("Kutunun üstüne yazılacak metin (isteğe bağlı)")
        if inline:
            self.label_combo.lineEdit().setPlaceholderText("Yok")
            self.label_combo.setFixedWidth(108)
        row.addWidget(self.label_combo, 1)
        v.addLayout(row)
        self.refresh()

    def _caption(self, row, text: str):
        lbl = QLabel(text)
        self.captions.append(lbl)
        row.addWidget(lbl)

    # -- durum ----------------------------------------------------------------
    def set_fill(self, color: QColor):
        """Hazır dolgu seçilince ana pencere durumunu ve renk düğmelerini günceller."""
        setter = getattr(self._main, "_set_redact_color", None)
        if setter:
            setter(color)
        else:
            self._main.state.redact_color = QColor(color)
        self.refresh()

    def _label_changed(self, text: str):
        self._main.state.redact_label = text.strip()

    def refresh(self):
        cur = QColor(self._main.state.redact_color).name().lower()
        for hexcol, b in self.preset_btns:
            b.setChecked(hexcol == cur)
        if self.label_combo.currentText().strip() != self._main.state.redact_label:
            self.label_combo.setCurrentText(self._main.state.redact_label)

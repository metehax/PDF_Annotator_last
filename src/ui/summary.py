"""ui/summary.py: belgedeki vurgu ve notların süzülebilir özeti; Word, PDF, Markdown, HTML ya da metin olarak kaydetme."""

from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QTextBrowser, QVBoxLayout,
)

import notesummary
import workspace
from ui import theme
from ui.icons import icon

FILTERS = "Word (*.docx);;PDF (*.pdf);;Markdown (*.md);;Web sayfası (*.html);;Metin (*.txt)"


class SummaryDialog(QDialog):
    def __init__(self, main, session):
        super().__init__(main)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Not ve vurgu özeti")
        self.resize(720, 640)
        self._main, self._s = main, session
        self.items: list = []
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(10)
        self.head = QLabel()
        self.head.setObjectName("propTitle")
        v.addWidget(self.head)
        row = QHBoxLayout()
        row.setSpacing(14)
        self.checks = {}
        for key, text in (("highlight", "Vurgular"), ("lines", "Altı / üstü çizililer"), ("note", "Notlar"), ("mark", "Çizim açıklamaları")):
            c = QCheckBox(text)
            c.setChecked(True)
            c.toggled.connect(lambda _on: self.render())
            row.addWidget(c)
            self.checks[key] = c
        row.addStretch(1)
        row.addWidget(QLabel("Renk"))
        self.cb_color = QComboBox()
        self.cb_color.currentIndexChanged.connect(lambda _i: self.render())
        row.addWidget(self.cb_color)
        v.addLayout(row)
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(self._go)
        v.addWidget(self.view, 1)
        foot = QHBoxLayout()
        self.info = QLabel()
        self.info.setObjectName("hint")
        foot.addWidget(self.info, 1)
        self.btn_copy = QPushButton(icon("copy"), "Kopyala")
        self.btn_copy.setObjectName("secondary")
        self.btn_copy.clicked.connect(self.copy)
        self.btn_save = QPushButton(icon("save", "on_accent"), "Kaydet…")
        self.btn_save.setObjectName("primary")
        self.btn_save.clicked.connect(lambda: self.save())
        for b in (self.btn_copy, self.btn_save):
            foot.addWidget(b)
        v.addLayout(foot)
        self.reload()
        self._read_scanned()

    def _read_scanned(self) -> None:
        """Taranmış sayfadaki vurguların altındaki yazı arka planda okunur, hazır olunca liste yenilenir."""
        from models import HighlightAnnotation
        for p, lst in self._s.annotations.items():
            if any(isinstance(a, HighlightAnnotation) for a in lst) and not self._s.pdf.words(p):
                self._main.ensure_words(self._s, p, then=lambda _e: self._late())

    def _late(self) -> None:
        try:
            self.reload()
        except RuntimeError:                    # pencere bu arada kapandı
            pass

    def reload(self) -> None:
        self.items = notesummary.collect(self._s.annotations, self._s.pdf.words)
        now = self.cb_color.currentText()
        self.cb_color.blockSignals(True)
        self.cb_color.clear()
        self.cb_color.addItem("Tümü")
        self.cb_color.addItems(sorted({i.color_name for i in self.items}))
        self.cb_color.setCurrentText(now if self.cb_color.findText(now) >= 0 else "Tümü")
        self.cb_color.blockSignals(False)
        self.render()

    def chosen(self) -> list:
        kinds = {k for k, c in self.checks.items() if c.isChecked()}
        color = self.cb_color.currentText()
        return [i for i in self.items if ("lines" if i.kind in ("underline", "strike") else i.kind) in kinds
                and (color == "Tümü" or i.color_name == color)]

    def title(self) -> str:
        return os.path.splitext(self._s.title)[0]

    def render(self, *a, **k):                   # QWidget.render ile aynı ad: parametreli çağrı ona gider
        if a or k:
            return super().render(*a, **k)
        got = self.chosen()
        self.head.setText(f"{self._s.title}: {len(got)} kayıt" if self.items else self._s.title)
        t = theme.current()
        self.view.setHtml(notesummary.to_html(got, self.title(), True, t["text_muted"], t["accent_text"]) if got else
                          "<p>Belgede vurgu ya da not yok.</p>" if not self.items else "<p>Bu süzgece uyan kayıt yok.</p>")
        blind = sum(1 for i in got if i.kind in notesummary.MARK_STYLES and not i.text)
        self.info.setText(f"{blind} işaretin altında okunabilir yazı bulunamadı." if blind else "")
        self.btn_copy.setEnabled(bool(got))
        self.btn_save.setEnabled(bool(got))

    def _go(self, url) -> None:
        page = url.toString().partition(":")[2]
        if page.isdigit() and self._s in self._main.sessions:
            self._main._go_doc(self._s)
            self._main.goto_page(int(page))

    def copy(self) -> None:
        QApplication.clipboard().setText(notesummary.to_text(self.chosen(), self.title()))
        self._main.toasts.show("Özet kopyalandı.", "success")

    def save(self, path: str = "") -> None:
        if not path:
            default = workspace.join_out("converted", self.title() + "_ozet.docx", os.path.dirname(self._s.path))
            path, chosen = QFileDialog.getSaveFileName(self, "Özeti kaydet", default, FILTERS)
            if not path:
                return
            if not os.path.splitext(path)[1]:
                path += chosen.partition("*")[2].rstrip(")")
        try:
            notesummary.export(self.chosen(), self.title(), path)
        except Exception as ex:
            QMessageBox.critical(self, "Hata", f"Özet kaydedilemedi:\n{ex}")
            return
        self._main._toast_saved("Özet kaydedildi", path)

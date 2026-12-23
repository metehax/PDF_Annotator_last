"""ui/linkdlg.py: bağlantının hedefini soran küçük pencere (sayfa ya da web / e-posta adresi)."""

from __future__ import annotations

import re
from typing import Optional

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QGridLayout, QLabel, QLineEdit, QRadioButton, QSpinBox, QVBoxLayout,
)


def normalize_uri(text: str) -> str:
    """Elle yazılan adresi tamamlar: a@b.c → mailto:, www.x → https://. Tanınmayan / tehlikeli şemada boş döner."""
    t = text.strip()
    if not t or re.search(r"\s", t):
        return ""
    if re.fullmatch(r"[^@/:]+@[^@/:]+\.[^@/:]+", t):
        return "mailto:" + t
    m = re.match(r"([a-z][a-z0-9+.-]*):", t, re.I)
    if m and not re.match(r"[^/]+:\d+(/|$)", t):
        return t if m.group(1).lower() in ("http", "https", "mailto", "tel") else ""
    return "https://" + t if "." in t else ""


class LinkDialog(QDialog):
    def __init__(self, parent, page_count: int, page: int = 0, uri: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Bağlantı")
        self.setMinimumWidth(420)
        v = QVBoxLayout(self)
        v.setSpacing(12)
        v.addWidget(QLabel("Bu alana tıklanınca nereye gidilsin?"))
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(10)
        self.rb_page = QRadioButton("Bu belgede sayfa")
        self.spin = QSpinBox()
        self.spin.setRange(1, max(1, page_count))
        self.spin.setValue(max(0, page) + 1)
        self.rb_uri = QRadioButton("Web ya da e-posta")
        self.edit = QLineEdit(uri)
        self.edit.setPlaceholderText("ornek.com.tr ya da ad@ornek.com.tr")
        g.addWidget(self.rb_page, 0, 0)
        g.addWidget(self.spin, 0, 1)
        g.addWidget(self.rb_uri, 1, 0)
        g.addWidget(self.edit, 1, 1)
        g.setColumnStretch(1, 1)
        v.addLayout(g)
        self.bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.bb.button(QDialogButtonBox.StandardButton.Ok).setText("Tamam")
        self.bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Vazgeç")
        self.bb.accepted.connect(self.accept)
        self.bb.rejected.connect(self.reject)
        v.addWidget(self.bb)
        self.spin.valueChanged.connect(lambda _v: self.rb_page.setChecked(True))
        self.edit.textEdited.connect(lambda _t: self.rb_uri.setChecked(True))
        for s in (self.rb_page.toggled, self.edit.textChanged):
            s.connect(lambda *_a: self._sync())
        (self.rb_uri if uri else self.rb_page).setChecked(True)
        self._sync()

    def _sync(self) -> None:
        ok = self.rb_page.isChecked() or bool(normalize_uri(self.edit.text()))
        self.bb.button(QDialogButtonBox.StandardButton.Ok).setEnabled(ok)

    def target(self) -> dict:
        return dict(page=self.spin.value() - 1, uri="") if self.rb_page.isChecked() \
            else dict(page=-1, uri=normalize_uri(self.edit.text()))


def ask_link(parent, page_count: int, page: int = 0, uri: str = "") -> Optional[dict]:
    dlg = LinkDialog(parent, page_count, page, uri)
    return dlg.target() if dlg.exec() == QDialog.DialogCode.Accepted else None

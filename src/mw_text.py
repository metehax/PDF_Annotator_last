"""
mw_text.py
==========
Sayfada yazma: metin kutusunun biçim denetimleri ve satır içi düzenleme.

MainWindow bu mixin'i miras alır; yöntemler `self` üzerinden ana pencerenin durumuna erişir.
"""

from __future__ import annotations

from typing import List

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QToolButton, QWidget

from fonts import FONT_FAMILIES, resolve_variant
from models import AddAnnotationCommand, RemoveAnnotationCommand, TextAnnotation, TextStateCommand
from mw_common import TEXT_BACKGROUNDS, TEXT_COLORS
from ui.widgets import SwatchButton


class TextMixin:
    # özellik adı (TextAnnotation) -> araç durumu alanı (ToolState)
    _TEXT_PROPS = {"font_family": "font_family", "size": "font_size", "color": "text_color", "bg": "text_bg",
                   "border": "text_border", "bold": "text_bold", "italic": "text_italic", "align": "text_align"}

    def _build_text_page_rows(self):
        """Metin aracı / seçili metin kutusu için biçim denetimleri."""
        def group(*widgets, label=""):
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(4)
            if label:
                lbl = QLabel(label)
                self._text_labels.append(lbl)
                h.addWidget(lbl)
            for w in widgets:
                h.addWidget(w)
            return row

        self._long_buttons: list = []                   # (düğme, yazısı): dar pencerede yalnız simge
        self._text_labels: List[QLabel] = []            # dar pencerede gizlenir (renk düğmelerinin ipucu var)
        self.txt_font = QComboBox()
        for i, fam in enumerate(FONT_FAMILIES):
            self.txt_font.addItem(fam)
            self.txt_font.setItemData(i, QFont(fam, 10), Qt.ItemDataRole.FontRole)
        self.txt_font.setMinimumWidth(132)
        self.txt_font.setToolTip("Yazı tipi")
        self.txt_font.currentTextChanged.connect(lambda t: self._set_text_prop("font_family", t))
        self.txt_size = QDoubleSpinBox()
        self.txt_size.setRange(3, 300)
        self.txt_size.setDecimals(1)
        self.txt_size.setSingleStep(0.5)
        self.txt_size.setFixedWidth(76)
        self.txt_size.setToolTip("Punto")
        self.txt_size.valueChanged.connect(lambda v: self._set_text_prop("size", float(v)))

        def toggle(text, tip, key):
            b = QToolButton()
            b.setObjectName("fmtBtn")
            b.setText(text)
            b.setCheckable(True)
            b.setFixedSize(28, 28)
            b.setToolTip(tip)
            f = b.font()
            f.setBold(key == "bold")
            f.setItalic(key == "italic")
            b.setFont(f)
            b.toggled.connect(lambda v: self._set_text_prop(key, bool(v)))
            return b

        self.txt_bold = toggle("K", "Kalın", "bold")
        self.txt_italic = toggle("T", "Eğik (italik)", "italic")
        self.txt_align = QComboBox()
        for label, key in (("Sola", "left"), ("Ortala", "center"), ("Sağa", "right")):
            self.txt_align.addItem(label, key)
        self.txt_align.setToolTip("Satır hizalama")
        self.txt_align.currentIndexChanged.connect(
            lambda _i: self._set_text_prop("align", self.txt_align.currentData()))
        self.txt_color = SwatchButton(TEXT_COLORS, self.state.text_color, tooltip="Yazı rengi")
        self.txt_color.picked.connect(lambda c: self._set_text_prop("color", c))
        self.txt_bg = SwatchButton(TEXT_BACKGROUNDS, None, True, "Arka plan rengi")
        self.txt_bg.picked.connect(lambda c: self._set_text_prop("bg", c))
        self.txt_border = SwatchButton(TEXT_COLORS, None, True, "Çerçeve rengi")
        self.txt_border.picked.connect(lambda c: self._set_text_prop("border", c))
        self._sync_text_controls()
        return (group(self.txt_font, self.txt_size), group(self.txt_bold, self.txt_italic, self.txt_align),
                group(self.txt_color, label="Yazı"), group(self.txt_bg, label="Arka plan"),
                group(self.txt_border, label="Çerçeve"))

    def _text_target(self):
        """Biçim çubuğunun etkilediği metin: yazılmakta olan taslak ya da seçili kutu."""
        draft = self.view.text_draft()
        if draft is not None:
            return draft
        return self._sel_ann if isinstance(getattr(self, "_sel_ann", None), TextAnnotation) else None

    def _sync_text_controls(self):
        t = self._text_target()
        val = {k: getattr(t, k) if t is not None else getattr(self.state, a) for k, a in self._TEXT_PROPS.items()}
        widgets = (self.txt_font, self.txt_size, self.txt_bold, self.txt_italic, self.txt_align)
        for w in widgets:
            w.blockSignals(True)
        self.txt_font.setCurrentText(val["font_family"])
        self.txt_size.setValue(val["size"])
        self.txt_bold.setChecked(val["bold"])
        self.txt_italic.setChecked(val["italic"])
        self.txt_italic.setEnabled(resolve_variant(val["font_family"], False, True)[2])
        self.txt_align.setCurrentIndex(max(0, self.txt_align.findData(val["align"])))
        for w in widgets:
            w.blockSignals(False)
        for w, k in ((self.txt_color, "color"), (self.txt_bg, "bg"), (self.txt_border, "border")):
            w.set_color(val[k])

    def _set_text_prop(self, key, value):
        """Biçim değişikliği: sonraki metinler için hatırlanır, varsa hedef metne hemen uygulanır."""
        setattr(self.state, self._TEXT_PROPS[key], value)
        t, s = self._text_target(), self.active_session
        if t is not None and s is not None:
            if t is self.view.text_draft():
                setattr(t, key, value)
                self.view.restyle_text_edit()
                if key != "size":                       # punto kutusuna yazarken odak orada kalsın
                    self.view.setFocus()
            else:
                self._change_text(t, lambda c: setattr(c, key, value), "Metin Biçimi", key)
        self._sync_text_controls()

    def _change_text(self, ann, change, label, merge_key=""):
        """change(kopya) uygulanmış yeni durumu geri alınabilir komutla ann'a yazar."""
        s = self.active_session
        page = self.view.page_of_annotation(ann)
        page = s.current_page if page is None else page
        c = TextAnnotation.from_dict(ann.to_dict())
        change(c)
        c.fit(s.pdf.page_size(page)[0] - 4)
        new = c.snapshot()
        if new != ann.snapshot():
            s.undo_stack.push(TextStateCommand(s, page, ann, new, on_change=self._on_session_change,
                                               label=label, merge_key=merge_key))

    def edit_text_annotation(self, ann):
        """Mevcut metin kutusunu sayfa üzerinde düzenler."""
        if not isinstance(ann, TextAnnotation) or not self.active_session:
            return
        page = self.view.page_of_annotation(ann)
        if page is not None:
            self._begin_text_edit(page, TextAnnotation.from_dict(ann.to_dict()), ann)

    def _begin_text_edit(self, page, draft, original=None):
        QApplication.instance().installEventFilter(self._text_guard)
        self.view.begin_text_edit(page, draft, original)
        self._sync_text_controls()
        self._update_prop_bar()

    def _finish_text_edit(self):
        self.view.finish_text_edit()

    def _on_text_edit_finished(self, s, page, draft, original):
        QApplication.instance().removeEventFilter(self._text_guard)
        empty = not draft.text.strip()
        if not empty:
            draft.fit(s.pdf.page_size(page)[0] - 4)
        if original is None:
            if not empty:
                s.undo_stack.push(AddAnnotationCommand(s, page, draft, on_change=self._on_session_change,
                                                       label="Metin Ekle"))
        elif empty:
            s.undo_stack.push(RemoveAnnotationCommand(s, page, original, on_change=self._on_session_change))
        elif draft.snapshot() != original.snapshot() and (
                draft.text != original.text or self._text_style(draft) != self._text_style(original)):
            s.undo_stack.push(TextStateCommand(s, page, original, draft.snapshot(),
                                               on_change=self._on_session_change))
        self._sync_text_controls()
        self._update_prop_bar()

    @classmethod
    def _text_style(cls, ann):
        return [getattr(ann, k) for k in cls._TEXT_PROPS]

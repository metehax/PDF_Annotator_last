"""
mw_marks.py
===========
İşaretlerin görünüşü ve bağlantılar: renk paletleri, seçili işaretin özelliklerini çubuktan değiştirme, araç
ayarlarını hatırlama, seçilen metin için hızlı işlemler, bağlantı ekleme / izleme / kaldırma.

MainWindow bu mixin'i miras alır.
"""

from __future__ import annotations

from typing import List, Optional

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QHBoxLayout, QInputDialog, QLabel, QMenu,
    QMessageBox, QPushButton, QSlider, QToolButton, QVBoxLayout, QWidget,
)

import textsel
from models import (
    AddAnnotationCommand, Annotation, AnnotationStateCommand, DocContentCommand, HighlightAnnotation, InkAnnotation,
    LineAnnotation, LinkAnnotation, MeasureAnnotation, NoteAnnotation, PT_MM, ShapeAnnotation, tr_number, UNITS,
)
from ui import theme
from ui.comments import ask_note_text
from ui.icons import icon
from ui.linkdlg import ask_link
from ui.overlays import FloatingBar
from ui.widgets import SwatchButton

INKS = [("Kırmızı", "#e63946"), ("Turuncu", "#f3722c"), ("Yeşil", "#2a9d5c"), ("Mavi", "#1d72c2"), ("Mor", "#7b2cbf"),
        ("Siyah", "#1b1b1b")]
FLUO = [("Sarı", "#ffe94d"), ("Yeşil", "#a8f08c"), ("Mavi", "#9fdcff"), ("Pembe", "#ffb0d6"), ("Turuncu", "#ffc46b"),
        ("Mor", "#d3bfff")]
MORE = [("Bordo", "#8d0801"), ("Kahverengi", "#7f5539"), ("Koyu yeşil", "#1b4332"), ("Lacivert", "#1d3557"),
        ("Gri", "#6c757d"), ("Beyaz", "#ffffff")]
PALETTES = {"hl_color": FLUO, "fill_color": FLUO}

# araç durumu alanı → işaretteki karşılığı (tür başına)
_PROPS = {
    InkAnnotation: {"stroke_color": "color", "pen_width": "width", "pen_opacity": "opacity"},
    LineAnnotation: {"stroke_color": "color", "pen_width": "width", "pen_opacity": "opacity", "line_arrow": "arrow",
                     "line_both": "both", "line_dash": "dash"},
    ShapeAnnotation: {"stroke_color": "outline", "fill_color": "fill", "pen_width": "width",
                      "fill_opacity": "fill_opacity", "shape_dash": "dash"},
    MeasureAnnotation: {"measure_color": "color", "measure_ratio": "ratio", "measure_unit": "unit"},
}
_HL = {"hl_color": "color", "hl_opacity": "opacity"}
_UNDER = {"mark_color": "color"}
SAVED = ("stroke_color", "fill_color", "hl_color", "mark_color", "note_color", "pen_width", "pen_opacity", "fill_opacity",
         "hl_opacity", "line_arrow", "line_both", "line_dash", "shape_dash", "snap", "measure_color")


def props_of(ann) -> dict:
    if isinstance(ann, HighlightAnnotation):
        return _HL if ann.style == "highlight" else _UNDER
    return _PROPS.get(type(ann), {})


def dot_icon(color, on: bool, size: int = 18) -> QIcon:
    """Yuvarlak renk düğmesi; seçiliyse çevresinde halka."""
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r = QRectF(1, 1, size - 2, size - 2)
    if on:
        p.setPen(QPen(theme.qcolor("accent"), 1.8))
        p.drawEllipse(r)
        r = r.adjusted(3.2, 3.2, -3.2, -3.2)
    else:
        r = r.adjusted(1.4, 1.4, -1.4, -1.4)
    c = QColor(color)
    p.setPen(QPen(c.darker(125), 0.8))
    p.setBrush(c)
    p.drawEllipse(r)
    p.end()
    return QIcon(pm)


class ColorDots(QWidget):
    """Tek tıkla seçilen hazır renkler."""

    def __init__(self, palette, picked):
        super().__init__()
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(1)
        self.buttons: List[tuple] = []
        for name, c in palette:
            b = QToolButton()
            b.setObjectName("dotBtn")
            b.setIconSize(QSize(18, 18))
            b.setFixedSize(22, 24)
            b.setToolTip(name)
            b.setAccessibleName(name)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, c=c: picked(QColor(c)))
            h.addWidget(b)
            self.buttons.append((c, b))
        self.set_color(None)

    def set_color(self, color: Optional[QColor]) -> None:
        name = color.name() if color is not None else ""
        for c, b in self.buttons:
            b.setIcon(dot_icon(c, c == name))


class MarksMixin:
    # =====================================================================
    # Özellik çubuğu: renk, kalınlık, desen
    # =====================================================================
    def _mark_target(self) -> Optional[Annotation]:
        """Çubuğun düzenlediği seçili işaret (metin kutusunun kendi çubuğu var)."""
        a = getattr(self, "_sel_ann", None)
        return a if a is not None and self.state.tool == "select" and props_of(a) else None

    def _mark_page_key(self) -> Optional[str]:
        """Seçili işaretin özellik sayfası (araç anahtarı)."""
        a = self._mark_target()
        if a is None:
            return None
        if isinstance(a, HighlightAnnotation):
            return a.style
        return {InkAnnotation: "ink", LineAnnotation: "line", MeasureAnnotation: "measure"}.get(type(a)) or getattr(a, "kind", "rect")

    def _bind(self, attr: str, show) -> None:
        """show(değer): denetimi sessizce günceller (seçim değişince)."""
        self._mark_controls.setdefault(attr, []).append(show)

    def _set_mark(self, attr: str, value) -> None:
        """Çubuktan gelen değişiklik: seçili işaret varsa ona, yoksa aracın sonraki işaretlerine uygulanır."""
        a, s = self._mark_target(), self.active_session
        name = props_of(a).get(attr) if a is not None else None
        if name is not None and s is not None:
            if getattr(a, name) == value:
                return
            page = self.view.page_of_annotation(a)
            s.undo_stack.push(AnnotationStateCommand(
                s, s.current_page if page is None else page, a, {name: value}, on_change=self._on_session_change,
                label="Görünümü değiştir", merge_key=f"{a.uid}:{name}"))
            self._show_value(attr, value)
            return
        setattr(self.state, attr, value)
        self._show_value(attr, value)
        if attr in SAVED:
            v = "" if value is None else value.name() if isinstance(value, QColor) else value
            self.settings.setValue("tools/" + attr, v)

    def _show_value(self, attr: str, value) -> None:
        for show in self._mark_controls.get(attr, []):
            show(value)

    def _sync_mark_controls(self) -> None:
        """Denetimler seçili işaretin değerlerini, seçim yoksa aracın ayarlarını gösterir."""
        if not hasattr(self, "_mark_controls"):
            return
        a = self._mark_target()
        props = props_of(a) if a is not None else {}
        for attr in self._mark_controls:
            self._show_value(attr, getattr(a, props[attr]) if attr in props else getattr(self.state, attr))

    def _load_tool_settings(self) -> None:
        """Son kullanılan renk, kalınlık ve desenler (uygulama kapansa da hatırlanır)."""
        for attr in SAVED:
            v = self.settings.value("tools/" + attr)
            if v is None:
                continue
            old = getattr(self.state, attr)
            try:
                if attr.endswith("_color"):
                    v = QColor(str(v)) if str(v) else None
                    if v is None and attr != "fill_color" or v is not None and not v.isValid():
                        continue
                elif isinstance(old, bool):
                    v = str(v).lower() == "true"
                elif isinstance(old, float):
                    v = max(0.0, min(60.0, float(v)))
                elif attr.endswith("_dash"):
                    v = str(v) if str(v) in ("dash", "dot") else ""
            except (TypeError, ValueError):
                continue
            setattr(self.state, attr, v)

    # -- çubuk denetimleri: hepsi `_set_mark` ile yazar, `_bind` ile güncellenir ------------------
    def _mark_colors(self, label: str, attr: str, dots: bool = True, allow_none: bool = False) -> QWidget:
        """Renk satırı: tek tıkla seçilen noktalar (dar pencerede gizlenir) + geçerli rengi gösteren düğme."""
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        lbl = QLabel(label)
        self._text_labels.append(lbl)
        h.addWidget(lbl)
        palette = PALETTES.get(attr, INKS)
        if dots:
            d = ColorDots(palette, lambda c: self._set_mark(attr, c))
            self._text_labels.append(d)
            h.addWidget(d)
            self._bind(attr, d.set_color)
        btn = SwatchButton([*palette, *MORE], getattr(self.state, attr), allow_none,
                           label if "renk" in label.lower() else f"{label} rengi")
        btn.picked.connect(lambda c: self._set_mark(attr, c))
        h.addWidget(btn)
        self._bind(attr, btn.set_color)
        self._show_value(attr, getattr(self.state, attr))
        return row

    def _mark_slider(self, label: str, lo: int, hi: int, attr: str, percent: bool = False) -> QWidget:
        k = 100.0 if percent else 1.0
        row = self._slider_row(label, lo, hi, int(round(getattr(self.state, attr) * k)),
                               lambda v: self._set_mark(attr, v / k), "%" if percent else "")
        slider, value = row.findChild(QSlider), row.findChild(QLabel, "valueLbl")

        def show(v):
            slider.blockSignals(True)
            slider.setValue(int(round(v * k)))
            slider.blockSignals(False)
            value.setText(f"{int(round(v * k))}{'%' if percent else ''}")
        self._bind(attr, show)
        return row

    def _mark_combo(self, label: str, attr: str, items) -> QWidget:
        row = self._combo_row(label, items, lambda v: self._set_mark(attr, v))
        combo = row.findChild(QComboBox)
        self._text_labels.append(row.findChild(QLabel))

        def show(v):
            combo.blockSignals(True)
            combo.setCurrentIndex(max(0, combo.findData(v)))
            combo.blockSignals(False)
        self._bind(attr, show)
        show(getattr(self.state, attr))
        return row

    def _tool_only(self, *widgets):
        """Yalnız araç seçiliyken anlamlı denetimler: seçili işareti düzenlerken gizlenir."""
        self._tool_only_widgets += widgets
        return widgets

    def _line_ends_row(self) -> QWidget:
        """Ok uçları: iki ayrı alanı (arrow, both) tek listede toplar."""
        row = self._combo_row("Uç", [("Ok", (True, False)), ("Çift ok", (True, True)), ("Uçsuz", (False, False))],
                              lambda v: (self._set_mark("line_arrow", v[0]), self._set_mark("line_both", v[1])))
        combo = row.findChild(QComboBox)
        self._text_labels.append(row.findChild(QLabel))

        def show(_v):
            a = self._mark_target()
            src = (a.arrow, a.both) if isinstance(a, LineAnnotation) else (self.state.line_arrow, self.state.line_both)
            combo.blockSignals(True)
            combo.setCurrentIndex(0 if src == (True, False) else 1 if src[0] else 2)
            combo.blockSignals(False)
        self._bind("line_arrow", show)
        self._bind("line_both", show)
        show(None)
        return row

    def edit_mark_comment(self, ann, page=None) -> None:
        """İşarete açıklama ekler ya da değiştirir (Acrobat'ta yorum olarak görünür)."""
        s = self.active_session
        text = ask_note_text(self, "İşaretin açıklaması", ann.comment, "Açıklama")
        if s is None or text is None or text.strip() == ann.comment:
            return
        page = self.view.page_of_annotation(ann) if page is None else page
        s.undo_stack.push(AnnotationStateCommand(
            s, s.current_page if page is None else page, ann, {"comment": text.strip()},
            on_change=self._on_session_change, label="Açıklama"))

    # =====================================================================
    # Seçilen metin: kopyala, vurgula, altını çiz…
    # =====================================================================
    def _build_text_bar(self) -> None:
        bar = self.text_bar = FloatingBar(self.workspace, "miniBar", margins=(4, 4, 4, 4))
        bar.add_button("highlight", "Vurgula", lambda: self._mark_selection("highlight"))
        bar.add_button("underline", "Altını çiz", lambda: self._mark_selection("underline"))
        bar.add_button("strike", "Üstünü çiz", lambda: self._mark_selection("strike"))
        bar.add_button("note", "Not ekle", lambda: self._mark_selection("note"))
        bar.add_separator()
        bar.add_button("search", "Belgede ara", self._search_selection)
        bar.add_button("close", "Kapat", self._hide_text_bar)
        bar.hide()
        self._text_sel = None                         # (oturum, sayfa, kelimeler)

    def _show_text_bar(self, s, page: int, words) -> None:
        """Kopyalanan metnin yanında hızlı işlemler."""
        self._text_sel = (s, page, words)
        rects = textsel.line_rects(words)
        self.view.set_marks(page, rects)
        box = QRectF(rects[0])
        for r in rects[1:]:
            box = box.united(r)
        origin = self.view.page_rect_in_scene(page).topLeft()
        top = self._to_workspace(origin + box.topLeft())
        bottom = self._to_workspace(origin + box.bottomLeft())
        self.text_bar.fit()
        y = top.y() - self.text_bar.height() - 8
        y = bottom.y() + 8 if y < 8 else y
        x = max(8, min(top.x(), self.workspace.width() - self.text_bar.width() - 8))
        self.text_bar.move(int(x), int(min(y, self.workspace.height() - self.text_bar.height() - 8)))
        self.text_bar.show()
        self.text_bar.raise_()

    def _hide_text_bar(self) -> None:
        if self._text_sel is not None:
            self._text_sel = None
            self.text_bar.hide()
            for v in self._views():
                v.set_marks(-1, [])

    def _mark_selection(self, style: str) -> None:
        if self._text_sel is None:
            return
        s, page, words = self._text_sel
        self._hide_text_bar()
        rects = textsel.line_rects(words)
        if s is not self.active_session or not rects:
            return
        if style == "note":
            text = ask_note_text(self, "Yeni not", "")
            if text is None or not text.strip():
                return
            r = rects[0]
            ann = NoteAnnotation(max(2.0, r.left() - NoteAnnotation.SIZE - 4), r.top(), text.strip(), self.state.note_color)
        else:
            hl = style == "highlight"
            ann = HighlightAnnotation(rects[0], self.state.hl_color if hl else self.state.mark_color,
                                      self.state.hl_opacity if hl else 1.0, rects, style)
        s.undo_stack.push(AddAnnotationCommand(s, page, ann, on_change=self._on_session_change, label="İşaret Ekle"))

    def _search_selection(self) -> None:
        if self._text_sel is None:
            return
        text = textsel.joined(self._text_sel[2])[:80]
        self._hide_text_bar()
        self.open_search_with(text)

    # =====================================================================
    # Ölçüm: ölçek ve kalibrasyon
    # =====================================================================
    SCALES = (1, 10, 20, 25, 50, 75, 100, 200, 500, 1000)

    def _measure_rows(self) -> list:
        kind = self._combo_row("Ölç", [("Uzunluk", "length"), ("Alan", "area")], self._set_measure_kind)
        self._text_labels.append(kind.findChild(QLabel))
        kind.findChild(QComboBox).setMinimumWidth(96)
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        lbl = QLabel("Ölçek")
        self._text_labels.append(lbl)
        h.addWidget(lbl)
        combo = self.cb_scale = QComboBox()
        combo.setMinimumWidth(92)
        combo.setToolTip("Planın ölçeği. 1:1 kâğıttaki gerçek boyuttur; 1:100'de kâğıttaki 1 cm gerçekte 1 m'dir.")
        h.addWidget(combo)
        btn = QPushButton(icon("ruler"), "Bilinen uzunluktan ayarla")
        btn.setObjectName("secondary")
        btn.setCheckable(True)
        btn.setToolTip("Uzunluğunu bildiğiniz bir yeri çizin, gerçek değerini yazın; ölçek kendiliğinden bulunur")
        btn.toggled.connect(self._set_calibrating)
        self._long_buttons.append((btn, btn.text()))
        self.btn_calibrate = btn

        def show(ratio):
            n = ratio / PT_MM
            combo.blockSignals(True)
            combo.clear()
            for k in self.SCALES:
                combo.addItem(f"1:{k}", k * PT_MM)
            i = next((i for i, k in enumerate(self.SCALES) if abs(k - n) < k * 1e-4), -1)
            if i < 0:
                combo.addItem(f"1:{tr_number(n, 1)}", ratio)
                i = combo.count() - 1
            combo.addItem("Özel…", None)
            combo.setCurrentIndex(i)
            combo.blockSignals(False)

        def picked(_i):
            r = combo.currentData()
            if r is None:
                n = self.ask_scale(self.state.measure_ratio / PT_MM)
                r = n * PT_MM if n else None
            if r is None:
                self._sync_mark_controls()
            else:
                self.set_measure_scale(r)
        combo.currentIndexChanged.connect(picked)
        self._bind("measure_ratio", show)
        show(self.state.measure_ratio)
        return [*self._tool_only(kind), row, *self._tool_only(btn),
                self._mark_combo("Birim", "measure_unit", [(u, u) for u in UNITS]),
                self._mark_colors("Renk", "measure_color", dots=False)]

    def _set_measure_kind(self, kind: str) -> None:
        self.state.measure_kind = kind
        if kind == "area":
            self.btn_calibrate.setChecked(False)
            self.status.setText("Köşelere tıklayın; bitirmek için çift tıklayın ya da ilk köşeye tıklayın.")
        for v in self._views():
            v.cancel_polygon()

    def _set_calibrating(self, on: bool) -> None:
        self.state.calibrating = bool(on)
        if on:
            self.prop_stack.currentWidget().findChild(QComboBox).setCurrentIndex(0)      # uzunluk
            self.state.measure_kind = "length"
            self.status.setText("Gerçek uzunluğunu bildiğiniz bir yeri çizin.")

    def ask_scale(self, now: float) -> Optional[float]:
        n, ok = QInputDialog.getDouble(self, "Ölçek", "Ölçek 1 :", max(0.01, now), 0.01, 1_000_000, 2)
        return n if ok else None

    def ask_real_length(self) -> Optional[tuple]:
        """(değer, birim) ya da None. Testte sahtelenir."""
        dlg = QDialog(self)
        dlg.setWindowTitle("Gerçek uzunluk")
        v = QVBoxLayout(dlg)
        v.addWidget(QLabel("Çizdiğiniz yer gerçekte ne kadar?"))
        row = QHBoxLayout()
        spin = QDoubleSpinBox()
        spin.setRange(0.001, 10_000_000)
        spin.setDecimals(3)
        spin.setValue(1.0)
        unit = QComboBox()
        unit.addItems(list(UNITS))
        unit.setCurrentText("m")
        row.addWidget(spin, 1)
        row.addWidget(unit)
        v.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Tamam")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Vazgeç")
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        spin.selectAll()
        return (spin.value(), unit.currentText()) if dlg.exec() == QDialog.DialogCode.Accepted else None

    def on_calibrate(self, length_pt: float) -> None:
        got = self.ask_real_length()
        self.btn_calibrate.setChecked(False)
        if got and length_pt > 0:
            value, unit = got
            self.state.measure_unit = unit
            self._show_value("measure_unit", unit)
            self.set_measure_scale(value * UNITS[unit] / length_pt, unit)
            self.toasts.show(f"Ölçek ayarlandı: 1:{tr_number(self.state.measure_ratio / PT_MM, 1)}", "success")

    def set_measure_scale(self, ratio: float, unit: str = "") -> None:
        """Belgenin ölçeği: seçili ölçüm varsa yalnız ona, yoksa belgedeki bütün ölçümlere uygulanır."""
        s = self.active_session
        if self._mark_target() is not None:
            self._set_mark("measure_ratio", ratio)
            return
        self.state.measure_ratio = ratio
        self._show_value("measure_ratio", ratio)
        if s is None:
            return
        s.measure = (ratio, unit or self.state.measure_unit)
        todo = [(p, a) for p, lst in s.annotations.items() for a in lst
                if isinstance(a, MeasureAnnotation) and abs(a.ratio - ratio) > 1e-9]
        if todo:
            s.undo_stack.beginMacro("Ölçeği değiştir")
            for p, a in todo:
                s.undo_stack.push(AnnotationStateCommand(s, p, a, {"ratio": ratio, **({"unit": unit} if unit else {})},
                                                         on_change=self._on_session_change))
            s.undo_stack.endMacro()

    def _load_measure(self, s) -> None:
        """Belge değişince onun ölçeği geçerli olur."""
        self.state.measure_ratio, self.state.measure_unit = s.measure or (PT_MM, "cm")
        self._sync_mark_controls()

    # =====================================================================
    # Bağlantılar
    # =====================================================================
    def ask_link(self, page: int = 0, uri: str = "") -> Optional[dict]:
        """Testte sahtelenir."""
        return ask_link(self, self.active_session.pdf.page_count, page, uri)

    def ask_open_uri(self, uri: str) -> bool:
        return QMessageBox.question(self, "Bağlantıyı aç", f"Bu adres varsayılan programda açılsın mı?\n\n{uri}",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def on_link_requested(self, rect: QRectF) -> None:
        s = self.active_session
        t = self.ask_link(s.current_page) if s else None
        if t:
            self.add_annotation(LinkAnnotation(rect, t["uri"], t["page"]))
            self.status.setText("Bağlantı eklendi. Denemek için Ctrl basılıyken tıklayın.")

    def edit_link(self, ann: LinkAnnotation, page: int) -> None:
        s = self.active_session
        t = self.ask_link(max(0, ann.page), ann.uri)
        if t and s:
            s.undo_stack.push(AnnotationStateCommand(s, page, ann, t, on_change=self._on_session_change,
                                                     label="Bağlantıyı değiştir"))

    def follow_link(self, _page: int, link) -> None:
        """Belgede başka sayfaya hemen gider; dış adresi sormadan açmaz."""
        s = self.active_session
        if s is None:
            return
        d = dict(uri=link.uri, page=link.page) if isinstance(link, LinkAnnotation) else link
        uri = str(d.get("uri") or "")
        if uri:
            if QUrl(uri).scheme().lower() not in ("http", "https", "mailto", "tel"):
                self.toasts.show(f"Bu tür bağlantı güvenlik için açılmıyor:<br>{uri[:90]}", "info")
            elif self.ask_open_uri(uri):
                QDesktopServices.openUrl(QUrl(uri))
            return
        page = d.get("page", -1)
        if isinstance(page, int) and 0 <= page < s.pdf.page_count and not d.get("file"):
            self.goto_page(page)
        else:
            self.toasts.show(f"Bağlantının hedefi bu belgede değil: {textsel.link_text(d)}", "info")

    def show_link_menu(self, page: int, link: dict, pos: QPoint) -> None:
        menu = QMenu(self)
        menu.addAction(icon("link"), "Bağlantıya git", lambda: self.follow_link(page, link))
        if link.get("uri"):
            menu.addAction(icon("copy"), "Adresi kopyala", lambda: QApplication.clipboard().setText(str(link["uri"])))
        menu.addSeparator()
        menu.addAction(icon("edit_text"), "Bağlantıyı düzenle…", lambda: self.convert_link(page, link))
        menu.addAction(icon("trash", "danger"), "Bağlantıyı kaldır", lambda: self.remove_link(page, link))
        menu.exec(pos)

    def _drop_link(self, page: int, link: dict, label: str) -> None:
        """Belgedeki bağlantıyı siler (geri alınabilir)."""
        s = self.active_session
        before = s.pdf.snapshot_bytes()
        with s.pdf.lock:
            s.pdf.doc[page].delete_link(link)

        def changed(w=self, s=s):
            m = w._win(s)
            s.pdf._invalidate()
            m._mark_dirty(s)
            for v in m._views():
                if v._session is s:
                    v.show_page(s, s.current_page, m.night_mode)
        s.undo_stack.push(DocContentCommand(s, label, before, s.pdf.snapshot_bytes(), changed))
        changed()

    def remove_link(self, page: int, link: dict) -> None:
        self._drop_link(page, link, "Bağlantıyı kaldır")
        self.status.setText("Bağlantı kaldırıldı.")

    def convert_link(self, page: int, link: dict) -> None:
        """Belgedeki bağlantıyı düzenlenebilir işarete çevirip hedefini sorar."""
        s = self.active_session
        p = link.get("page", -1)
        t = self.ask_link(p if isinstance(p, int) and p >= 0 else s.current_page, str(link.get("uri") or ""))
        if not t:
            return
        r = link["from"]
        s.undo_stack.beginMacro("Bağlantıyı değiştir")
        self._drop_link(page, link, "Bağlantıyı değiştir")
        s.undo_stack.push(AddAnnotationCommand(s, page, LinkAnnotation(QRectF(r.x0, r.y0, r.width, r.height), t["uri"], t["page"]),
                                               on_change=self._on_session_change, label="Bağlantı"))
        s.undo_stack.endMacro()

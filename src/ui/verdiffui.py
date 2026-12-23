"""Sürüm karşılaştırma penceresi: solda fark listesi, sağda eski ve yeni sürüm yan yana (motor: verdiff.py)."""
from __future__ import annotations

import html
import os
import re
from collections import Counter, OrderedDict
from typing import List, Optional

import pymupdf as fitz
from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QImage, QKeySequence, QPageLayout, QPageSize, QPainter, QPdfWriter, QPen,
    QPixmap, QShortcut, QTextDocument, QTransform,
)
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QGraphicsScene, QGraphicsView,
    QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSplitter, QStyle,
    QStyledItemDelegate, QVBoxLayout, QWidget,
)

import verdiff as vd
from ui import theme
from ui.gallery import natural_key
from ui.icons import icon

ROW_H = 64
GROUP_ROLE = Qt.ItemDataRole.UserRole
MAX_PX = 3600                                      # sayfa görüntüsünün en uzun kenarı


def older_first(a, b):
    """(eski, yeni) tahmini: adları yalnız numarayla ayrılıyorsa numaraya, değilse dosya tarihine göre.
    a, b: (başlık, yol)."""
    ta, tb = os.path.splitext(a[0])[0], os.path.splitext(b[0])[0]
    if ta != tb and re.sub(r"\d+", "#", ta.lower()) == re.sub(r"\d+", "#", tb.lower()):
        return (a, b) if natural_key(ta) <= natural_key(tb) else (b, a)
    try:
        return (a, b) if os.path.getmtime(a[1]) <= os.path.getmtime(b[1]) else (b, a)
    except OSError:
        return a, b


# ---------------------------------------------------------------------------
class PickDialog(QDialog):
    """Karşılaştırılacak iki sürüm: açık belgelerden ya da diskten."""

    def __init__(self, docs, old=None, new=None, parent=None):
        """docs: [(başlık, yol)] açık belgeler; old/new: yol."""
        super().__init__(parent)
        self.setWindowTitle("Sürümleri karşılaştır")
        self.setMinimumWidth(560)
        v = QVBoxLayout(self)
        v.setSpacing(12)
        hint = QLabel("Bir belgenin eski ve yeni sürümünü seçin; değişen yazı, ölçü, çizim ve sayfalar işaretlenir.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        g = QGridLayout()
        g.setColumnStretch(1, 1)
        self.boxes = []
        for row, (text, want) in enumerate((("Eski sürüm", old), ("Yeni sürüm", new))):
            c = QComboBox()
            for title, path in docs:
                c.addItem(title, path)
            c.setCurrentIndex(c.findData(want) if want else -1)
            c.setPlaceholderText("Belge seçin")
            c.currentIndexChanged.connect(self._sync)
            b = QPushButton("Dosya…")
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, c=c: self._browse(c))
            g.addWidget(QLabel(text), row, 0)
            g.addWidget(c, row, 1)
            g.addWidget(b, row, 2)
            self.boxes.append(c)
        v.addLayout(g)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.btn_ok = bb.button(QDialogButtonBox.StandardButton.Ok)
        self.btn_ok.setText("Karşılaştır")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Vazgeç")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self._sync()

    def _browse(self, c):
        p, _ = QFileDialog.getOpenFileName(self, "Belge seç", "", "PDF ve resimler (*.pdf *.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp)")
        if p:
            self.add_file(c, p)

    def add_file(self, c, path):
        path = os.path.normpath(path)
        for box in self.boxes:
            if box.findData(path) < 0:
                box.blockSignals(True)
                i = box.currentIndex()
                box.addItem(os.path.basename(path), path)
                box.setCurrentIndex(i)
                box.blockSignals(False)
        c.setCurrentIndex(c.findData(path))
        self._sync()

    def paths(self):
        return tuple(c.currentData() for c in self.boxes)

    def _sync(self, *_):
        a, b = self.paths()
        self.btn_ok.setEnabled(bool(a and b and a != b))


# ---------------------------------------------------------------------------
class _PageView(QGraphicsView):
    moved = Signal(object)                         # kaydırıldı / yakınlaştırıldı (kendisi)

    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.doc, self.page = doc, -2
        self._cache: "OrderedDict[tuple, QPixmap]" = OrderedDict()       # (sayfa, çizim ölçeği)
        self._item = None
        self.boxes: list = []                      # [(kutu, renk, seçili mi)]
        self.setScene(QGraphicsScene(self))
        self.setObjectName("diffView")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.quiet = False
        for sb in (self.horizontalScrollBar(), self.verticalScrollBar()):
            sb.valueChanged.connect(lambda _v: None if self.quiet else self.moved.emit(self))

    def pixmap(self, i) -> QPixmap:
        """Sayfa, ekrandaki boyuna yakın çizilir: çok küçültülen görüntüde ince çizgiler kaybolur."""
        r = self.doc[i].rect
        z = 0.25
        while z < self.zoom() * self.devicePixelRatioF():
            z *= 1.2
        z = min(z, MAX_PX / max(r.width, r.height))
        pm = self._cache.get((i, z))
        if pm is None:
            px = self.doc[i].get_pixmap(matrix=fitz.Matrix(z, z), alpha=False)
            pm = QPixmap.fromImage(QImage(px.samples, px.width, px.height, px.stride, QImage.Format.Format_RGB888))
            self._cache[i, z] = pm
            while len(self._cache) > 6:
                self._cache.popitem(last=False)
        self._cache.move_to_end((i, z))
        return pm

    def _draw(self):
        """Sayfa görüntüsünü şimdiki yakınlığa göre yeniler."""
        if self._item is not None:
            r, pm = self.doc[self.page].rect, self.pixmap(self.page)
            self._item.setPixmap(pm)
            self._item.setTransform(QTransform.fromScale(r.width / pm.width(), r.height / pm.height()))

    def show_page(self, i: Optional[int], boxes):
        self.boxes = boxes
        if i != self.page:
            self.page = i
            sc = self.scene()
            self._item = None
            sc.clear()
            if i is None:
                sc.setSceneRect(0, 0, 1, 1)
            else:
                r = self.doc[i].rect
                self._item = sc.addPixmap(QPixmap())
                self._item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
                self._draw()
                sc.setSceneRect(-20, -20, r.width + 40, r.height + 40)
        self.viewport().update()

    def zoom(self) -> float:
        return self.transform().m11()

    def set_zoom(self, z: float):
        self.setTransform(QTransform.fromScale(z, z))
        self._draw()

    def fit_width(self) -> float:
        w = self.doc[self.page].rect.width if self.page is not None and self.page >= 0 else 595
        return max(0.1, (self.viewport().width() - 24) / w)

    def look_at(self, rect):
        """Kutuyu ortaya getirir; sığmayan kutunun başını gösterir."""
        c = rect.x0 + min(rect.width, self.viewport().width() / self.zoom() * 0.8) / 2, \
            rect.y0 + min(rect.height, self.viewport().height() / self.zoom() * 0.8) / 2
        self.centerOn(*c)

    def wheelEvent(self, e):
        if not e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            super().wheelEvent(e)
            return
        z = max(0.2, min(8.0, self.zoom() * 1.0015 ** e.angleDelta().y()))
        old = self.mapToScene(e.position().toPoint())
        self.quiet = True
        self.set_zoom(z)
        d = self.mapToScene(e.position().toPoint()) - old
        self.translate(d.x(), d.y())
        self.quiet = False
        self.moved.emit(self)
        e.accept()

    def drawForeground(self, p: QPainter, _rect):
        if self.page is None:
            p.resetTransform()
            f = QFont(self.font())
            f.setPixelSize(14)
            p.setFont(f)
            p.setPen(theme.qcolor("text_muted"))
            p.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter, "Bu sürümde karşılığı yok")
            return
        for r, color, on in self.boxes:
            q = QRectF(r.x0, r.y0, r.width, r.height).adjusted(-2, -1.5, 2, 1.5)
            c = QColor(color)
            c.setAlphaF(0.34 if on else 0.20)
            pen = QPen(QColor(color), 2.4 if on else 1.2)
            pen.setCosmetic(True)
            p.setPen(pen)
            whole = r.width > 0.9 * self.sceneRect().width() - 40 and r.height > 0.9 * self.sceneRect().height() - 40
            p.setBrush(Qt.BrushStyle.NoBrush if whole else QBrush(c))       # bütün sayfa kutusu yazıyı boyamasın
            p.drawRoundedRect(q, 2.5, 2.5)


class _RowDelegate(QStyledItemDelegate):
    def sizeHint(self, _opt, _idx):
        return QSize(120, ROW_H)

    def paint(self, p: QPainter, opt, idx):
        g: List[vd.Change] = idx.data(GROUP_ROLE)
        c = g[0]
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(opt.rect).adjusted(4, 3, -4, -3)
        on = bool(opt.state & QStyle.StateFlag.State_Selected)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.qcolor("accent_soft" if on else "hover" if opt.state & QStyle.StateFlag.State_MouseOver else "surface"))
        p.drawRoundedRect(r, 10, 10)
        color = QColor(vd.COLORS[c.kind])
        p.setBrush(color)
        p.drawRoundedRect(QRectF(r.x() + 6, r.y() + 10, 4, r.height() - 20), 2, 2)
        x, w = r.x() + 20, r.width() - 32
        f = QFont(opt.font)
        f.setPixelSize(12)
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(color.lighter(125) if theme.name() == "dark" else color.darker(125))
        p.drawText(QRectF(x, r.y() + 8, w, 18), Qt.AlignmentFlag.AlignVCenter, vd.KINDS[c.kind])
        f.setWeight(QFont.Weight.Medium)
        p.setFont(f)
        p.setPen(theme.qcolor("text_faint"))
        p.drawText(QRectF(x, r.y() + 8, w, 18), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, places(g))
        f.setPixelSize(13)
        p.setFont(f)
        fm = QFontMetricsF(f)
        line = QRectF(x, r.y() + 29, w, 20)
        if c.kind == "change":
            d = vd.delta(c.old, c.new)
            tail = f"   ({d})" if d else ""
            room = w - fm.horizontalAdvance("  →  " + tail)
            a = fm.elidedText(c.old, Qt.TextElideMode.ElideRight, max(room / 2, room - fm.horizontalAdvance(c.new)))
            b = fm.elidedText(c.new, Qt.TextElideMode.ElideRight, room - fm.horizontalAdvance(a))
            for text, role in ((a, "text_muted"), ("  →  ", "text_faint"), (b, "text"), (tail, "accent_text")):
                p.setPen(theme.qcolor(role))
                p.drawText(line, Qt.AlignmentFlag.AlignVCenter, text)
                line.setLeft(line.left() + fm.horizontalAdvance(text))
        else:
            p.setPen(theme.qcolor("text"))
            p.drawText(line, Qt.AlignmentFlag.AlignVCenter, fm.elidedText(describe(c), Qt.TextElideMode.ElideRight, w))
        p.restore()


def describe(c: vd.Change) -> str:
    if c.kind == "visual":
        return "Çizgi, çizim, damga ya da resim"
    return c.new or c.old or "Yazısız sayfa"


def places(g: List[vd.Change]) -> str:
    c = g[0]
    side = "b" if c.b else "a"
    n = c.where(side)[0] + 1
    return f"{n}. sayfa" + (" (eski)" if side == "a" else "") + (f" · {len(g)} yerde" if len(g) > 1 else "")


# ---------------------------------------------------------------------------
class DiffWindow(QDialog):
    ocrRequested = Signal()
    caseRequested = Signal(bool)                   # büyük/küçük harf yok sayılsın mı: yeniden karşılaştır
    saved = Signal(str)                            # yazılan raporun yolu

    def __init__(self, da, db, name_a: str, name_b: str, res: vd.Result, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(1320, 820)
        self.docs, self.names = [da, db], [name_a, name_b]
        self.group: Optional[list] = None
        self.at = 0
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)
        top = QHBoxLayout()
        self.lbl_sum = QLabel("")
        self.lbl_sum.setObjectName("diffSummary")
        top.addWidget(self.lbl_sum, 1)
        self.btn_ocr = self._btn("ocr", "Taranmış sayfaları oku", "Yazısı seçilemeyen sayfaları OCR ile okuyup yeniden karşılaştırır")
        self.btn_ocr.clicked.connect(self.ocrRequested)
        self.btn_swap = self._btn("flip_h", "Yer değiştir", "Eski ile yeniyi değiştirir")
        self.btn_swap.clicked.connect(self.swap)
        self.btn_save = self._btn("download", "Raporu kaydet…", "Fark listesini ve işaretli sayfaları PDF, yalnız listeyi HTML olarak kaydeder", "primary")
        self.btn_save.clicked.connect(self.save_report)
        for b in (self.btn_ocr, self.btn_swap, self.btn_save):
            top.addWidget(b)
        root.addLayout(top)
        self.lbl_notes = QLabel("")
        self.lbl_notes.setObjectName("hintWarn")
        self.lbl_notes.setWordWrap(True)
        root.addWidget(self.lbl_notes)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 6, 0)
        self.cmb = QComboBox()
        self.cmb.setToolTip("Gösterilecek farklar")
        self.chk_case = QCheckBox("Büyük/küçük harfi yok say")
        self.chk_case.toggled.connect(self.caseRequested)
        self.list = QListWidget()
        self.list.setObjectName("diffList")
        self.list.setItemDelegate(_RowDelegate(self.list))
        self.list.setUniformItemSizes(True)
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lbl_none = QLabel("")
        self.lbl_none.setObjectName("hint")
        self.lbl_none.setWordWrap(True)
        self.lbl_none.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nav = QHBoxLayout()
        self.btn_prev = self._btn("chevron_up", "", "Önceki fark (Shift+F3)")
        self.btn_next = self._btn("chevron_down", "Sonraki", "Sonraki fark (F3)")
        self.lbl_at = QLabel("")
        self.lbl_at.setObjectName("galleryCount")
        nav.addWidget(self.lbl_at, 1)
        nav.addWidget(self.btn_prev)
        nav.addWidget(self.btn_next)
        lv.addWidget(self.cmb)
        lv.addWidget(self.chk_case)
        lv.addWidget(self.list, 1)
        lv.addWidget(self.lbl_none, 1)
        lv.addLayout(nav)
        left.setMinimumWidth(250)
        split.addWidget(left)
        panes = QWidget()
        h = QHBoxLayout(panes)
        h.setContentsMargins(6, 0, 0, 0)
        h.setSpacing(10)
        self.views, self.heads = [], []
        for doc in self.docs:
            box = QFrame()
            box.setObjectName("diffPane")
            v = QVBoxLayout(box)
            v.setContentsMargins(2, 8, 2, 2)
            head = QLabel("")
            head.setObjectName("diffHead")
            head.setMinimumWidth(60)
            view = _PageView(doc)
            view.moved.connect(self._follow)
            v.addWidget(head)
            v.addWidget(view, 1)
            h.addWidget(box, 1)
            self.views.append(view)
            self.heads.append(head)
        split.addWidget(panes)
        split.setStretchFactor(1, 1)
        split.setSizes([330, 960])
        root.addWidget(split, 1)
        foot = QHBoxLayout()
        self.btn_pp = self._btn("chevron_left", "", "Önceki sayfa (PgUp)")
        self.btn_np = self._btn("chevron_right", "", "Sonraki sayfa (PgDn)")
        self.lbl_page = QLabel("")
        self.lbl_page.setObjectName("galleryCount")
        tip = QLabel("Ctrl + tekerlek: yakınlaştır  ·  Sürükle: kaydır  ·  F3: sonraki fark")
        tip.setObjectName("hint")
        foot.addWidget(tip, 1)
        for w in (self.btn_pp, self.lbl_page, self.btn_np):
            foot.addWidget(w)
        root.addLayout(foot)

        self.cmb.currentIndexChanged.connect(lambda _i: self._fill())
        self.list.currentItemChanged.connect(lambda it, _p: it and self._select(it.data(GROUP_ROLE), 0))
        self.btn_next.clicked.connect(lambda: self.step(1))
        self.btn_prev.clicked.connect(lambda: self.step(-1))
        self.btn_pp.clicked.connect(lambda: self.turn(-1))
        self.btn_np.clicked.connect(lambda: self.turn(1))
        for key, fn in (("F3", lambda: self.step(1)), ("Shift+F3", lambda: self.step(-1)),
                        ("PgDown", lambda: self.turn(1)), ("PgUp", lambda: self.turn(-1))):
            QShortcut(QKeySequence(key), self, fn)
        self._fitted = self._zoomed = False            # _zoomed: yakınlaştırmayı kullanıcı seçti
        self._was = {v: (0, 0) for v in self.views}
        self.set_result(res)

    def _btn(self, ico, text, tip, name="secondary"):
        b = QPushButton(icon(ico, "on_accent" if name == "primary" else "default"), text)
        b.setObjectName(name)
        b.setToolTip(tip)
        b.setAutoDefault(False)
        return b

    # -- sonuç ------------------------------------------------------------------------
    def sync_case(self):
        """Kutu, gösterilen sonucu anlatsın (yeniden karşılaştırma durdurulmuş olabilir)."""
        self.chk_case.blockSignals(True)
        self.chk_case.setChecked(self.res.folded)
        self.chk_case.blockSignals(False)

    def set_result(self, res: vd.Result):
        self.res = res
        self.sync_case()
        self.groups = vd.grouped(res.changes)
        self.setWindowTitle(f"Sürüm karşılaştırma: {self.names[0]} → {self.names[1]}")
        self.lbl_sum.setText(vd.summary(res))
        self.lbl_notes.setText("\n".join("• " + n for n in res.notes[:6])
                               + (f"\n• … ve {len(res.notes) - 6} not daha (raporda)" if len(res.notes) > 6 else ""))
        self.lbl_notes.setVisible(bool(res.notes))
        self.btn_ocr.setVisible(res.scanned > 0)
        n = Counter(g[0].kind for g in self.groups)
        self.cmb.blockSignals(True)
        self.cmb.clear()
        self.cmb.addItem(f"Bütün farklar ({len(self.groups)})", "")
        for k, name in vd.KINDS.items():
            if n[k]:
                self.cmb.addItem(f"{name} ({n[k]})", k)
        self.cmb.blockSignals(False)
        self.cmb.setVisible(len(n) > 1)
        for d, v in zip(self.docs, self.views):
            v.doc, v.page = d, -2
            v._cache.clear()
        self.row = 0
        self._fill()
        if not self.groups:
            self.show_row(0)

    def _fill(self):
        kind = self.cmb.currentData()
        self.list.blockSignals(True)
        self.list.clear()
        for g in self.groups:
            if not kind or g[0].kind == kind:
                it = QListWidgetItem()
                it.setData(GROUP_ROLE, g)
                c = g[0]
                it.setToolTip("\n→ ".join(t[:600] for t in (c.old, c.new) if t))
                self.list.addItem(it)
        self.list.blockSignals(False)
        some = self.list.count() > 0
        self.list.setVisible(some)
        self.lbl_none.setVisible(not some)
        self.lbl_none.setText("Yazıda ve görüntüde fark bulunamadı." if not self.res.notes else
                              "Karşılaştırılabilen yerlerde fark bulunamadı. Üstteki uyarılara bakın.")
        for b in (self.btn_next, self.btn_prev):
            b.setEnabled(some)
        self.group = None
        self.lbl_at.setText("")
        if some:
            self.list.setCurrentRow(0)

    def swap(self):
        self.docs.reverse()
        self.names.reverse()
        self.set_result(self.res.swapped())

    # -- gezinme ------------------------------------------------------------------------
    def _select(self, group, at):
        self.group, self.at = group, at
        c = group[at]
        a, b = c.where("a"), c.where("b")
        rows = [i for i, (x, y) in enumerate(self.res.pairs) if (c.b and y == b[0]) or (not c.b and c.a and x == a[0])]
        self.show_row(rows[0] if rows else 0)
        for v, w in zip(self.views, (a, b)):
            if w is not None and v.page == w[0]:
                v.quiet = True
                v.look_at(w[1])
                v.quiet = False
        self._mark()
        i = sum(len(self.list.item(k).data(GROUP_ROLE)) for k in range(self.list.currentRow())) + at + 1
        n = sum(len(self.list.item(k).data(GROUP_ROLE)) for k in range(self.list.count()))
        self.lbl_at.setText(f"{i} / {n}")

    def step(self, d: int):
        """Sonraki/önceki fark; aynı satırda toplanmış yerlerin hepsinden geçer."""
        if self.group is None or not self.list.count():
            return
        if 0 <= self.at + d < len(self.group):
            self._select(self.group, self.at + d)
            return
        row = self.list.currentRow() + d
        if 0 <= row < self.list.count():
            self.list.setCurrentRow(row)
            if d < 0:
                self._select(self.group, len(self.group) - 1)

    def turn(self, d: int):
        if 0 <= self.row + d < len(self.res.pairs):
            self.show_row(self.row + d)
            for v in self.views:
                v.quiet = True
                v.verticalScrollBar().setValue(v.verticalScrollBar().minimum())
                v.quiet = False
            self._mark()

    def show_row(self, row: int):
        """Sayfa çiftini ve üstündeki farkları gösterir."""
        self.row = row
        cur = self.group[self.at] if self.group else None
        for k, (v, p) in enumerate(zip(self.views, self.res.pairs[row])):
            side = "ab"[k]
            boxes = [(r, "#d05454" if side == "a" and c.kind == "change" else
                      "#2fa866" if c.kind == "change" else vd.COLORS[c.kind], c is cur)
                     for c in self.res.changes for q, r in getattr(c, side) if q == p]
            v.quiet = True
            v.show_page(p, sorted(boxes, key=lambda b: b[2]))
            v.quiet = False
            text = f"{'Eski' if side == 'a' else 'Yeni'}: {self.names[k]}" + ("" if p is None else f"  ·  {p + 1}. sayfa")
            self.heads[k].setText(self.heads[k].fontMetrics().elidedText(
                text, Qt.TextElideMode.ElideMiddle, max(120, self.heads[k].width() - 16)))
            self.heads[k].setToolTip(text)
        self.lbl_page.setText(f"{row + 1} / {len(self.res.pairs)}")
        self.btn_pp.setEnabled(row > 0)
        self.btn_np.setEnabled(row < len(self.res.pairs) - 1)
        self._mark()

    def _follow(self, src):
        """Bir taraf kayınca öteki de aynı kadar kayar (aralarındaki kayma korunur)."""
        dst = self.views[1 - self.views.index(src)]
        now = (src.zoom(), src.horizontalScrollBar().value(), src.verticalScrollBar().value())
        dst.quiet = True
        if abs(dst.zoom() - now[0]) > 1e-6:
            self._zoomed = True
            c = src.mapToScene(src.viewport().rect().center())
            dst.set_zoom(now[0])
            dst.centerOn(c)
        else:
            for f, t, was in ((src.horizontalScrollBar(), dst.horizontalScrollBar(), self._was[src][0]),
                              (src.verticalScrollBar(), dst.verticalScrollBar(), self._was[src][1])):
                t.setValue(t.value() + f.value() - was)
        dst.quiet = False
        self._mark()

    def _mark(self):
        self._was = {v: (v.horizontalScrollBar().value(), v.verticalScrollBar().value()) for v in self.views}

    def showEvent(self, e):
        super().showEvent(e)
        if not self._fitted:
            self._fitted = True
            QTimer.singleShot(0, self._first)

    def _first(self):
        z = min(v.fit_width() for v in self.views)
        for v in self.views:
            v.quiet = True
            v.set_zoom(z)
            v.quiet = False
        if self.group:
            self._select(self.group, self.at)
        else:
            self.show_row(self.row)
        self._mark()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._fitted:
            QTimer.singleShot(0, (lambda: self.show_row(self.row)) if self._zoomed else self._first)

    # -- rapor --------------------------------------------------------------------------
    def ask_path(self, default):
        """Testte sahtelenir."""
        return QFileDialog.getSaveFileName(self, "Fark raporunu kaydet", default, "PDF (*.pdf);;HTML, yalnız liste (*.html)")[0]

    def save_report(self):
        stem = os.path.splitext(self.names[1])[0]
        out = self.ask_path(f"{stem} fark raporu.pdf")
        if not out:
            return
        out = out if out.lower().endswith((".pdf", ".html", ".htm")) else out + ".pdf"
        self.setCursor(Qt.CursorShape.WaitCursor)
        try:
            write_report(out, *self.docs, *self.names, self.res)
            self.saved.emit(out)
        except Exception as ex:
            QMessageBox.critical(self, "Rapor kaydedilemedi", str(ex))
        finally:
            self.unsetCursor()


# ---------------------------------------------------------------------------
def report_html(name_a, name_b, res: vd.Result) -> str:
    esc = html.escape
    rows = []
    for i, g in enumerate(vd.grouped(res.changes), 1):
        c = g[0]
        pages = sorted({(x.where("b") if x.b else x.where("a"))[0] + 1 for x in g})
        old, new = c.old, c.new
        if c.kind == "visual":
            new = describe(c)
        d = vd.delta(old, new)
        where = ", ".join(map(str, pages)) + ("" if c.b else " (eski)")
        rows.append(f"<tr><td>{i}</td><td>{where}</td><td><font color='{vd.COLORS[c.kind]}'><b>{vd.KINDS[c.kind]}</b></font></td>"
                    f"<td>{esc(old)}</td><td>{esc(new)}{f' <b>({d})</b>' if d else ''}</td></tr>")
    notes = "".join(f"<li>{esc(n)}</li>" for n in res.notes)
    return (
        "<!doctype html><html lang='tr'><head><meta charset='utf-8'><title>Sürüm karşılaştırma raporu</title></head><body>"
        f"<h2>Sürüm karşılaştırma raporu</h2><p><b>Eski:</b> {esc(name_a)}<br><b>Yeni:</b> {esc(name_b)}</p>"
        f"<p><b>Sonuç:</b> {esc(vd.summary(res))}</p>" + (f"<p><b>Uyarılar</b></p><ul>{notes}</ul>" if notes else "")
        + ("<table width='100%' border='1' cellspacing='0' cellpadding='5' style='border-color:#c9d3d1'>"
           "<thead><tr bgcolor='#e4eeec'><th>#</th><th>Sayfa</th><th>Tür</th><th width='36%'>Eski</th><th width='36%'>Yeni</th></tr></thead>"
           + "".join(rows) + "</table>" if rows else "") + "</body></html>")


def _table_pdf(name_a, name_b, res: vd.Result) -> bytes:
    doc = QTextDocument()
    doc.setDefaultFont(QFont(theme.UI_FONT, 9))
    doc.setHtml(report_html(name_a, name_b, res))
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pdf = QPdfWriter(buf)
    pdf.setResolution(96)
    pdf.setPageLayout(QPageLayout(QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Portrait, QMarginsF(14, 14, 14, 14),
                                  QPageLayout.Unit.Millimeter))
    doc.documentLayout().setPaintDevice(pdf)
    doc.setPageSize(pdf.pageLayout().paintRectPixels(96).size())
    doc.print_(pdf)
    return bytes(buf.data())


def write_report(out, da, db, name_a, name_b, res: vd.Result):
    """Fark listesi + farkı olan sayfalar (solda eski, sağda yeni; renkli kutularla). `.html`: yalnız liste."""
    if out.lower().endswith((".html", ".htm")):
        with open(out, "w", encoding="utf-8") as f:
            f.write(report_html(name_a, name_b, res))
        return
    rep = fitz.open("pdf", _table_pdf(name_a, name_b, res))
    W, H, M, TOP = 842, 595, 18, 34
    half = (W - 3 * M) / 2
    for pair in res.pairs:
        marks = [[(r, c) for c in res.changes for q, r in (c.a if k == 0 else c.b) if q == p]
                 for k, p in enumerate(pair)]
        if not any(marks):
            continue
        page = rep.new_page(width=W, height=H)
        for k, (src, p) in enumerate(zip((da, db), pair)):
            x = M + k * (half + M)
            head = ("Eski" if k == 0 else "Yeni") + (f" - {p + 1}. sayfa" if p is not None else " - yok")
            page.insert_text((x, 24), head, fontsize=11, fontname="helv", encoding=fitz.TEXT_ENCODING_LATIN)
            if p is None:
                continue
            r = src[p].rect
            z = min(half / r.width, (H - TOP - M) / r.height)
            box = fitz.Rect(x, TOP, x + r.width * z, TOP + r.height * z)
            page.show_pdf_page(box, src, p)
            page.draw_rect(box, color=(0.75, 0.8, 0.79), width=0.6)
            for q, c in marks[k]:
                color = "#d05454" if k == 0 and c.kind == "change" else "#2fa866" if c.kind == "change" else vd.COLORS[c.kind]
                rgb = tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))
                t = fitz.Rect(q.x0 * z + x, q.y0 * z + TOP, q.x1 * z + x, q.y1 * z + TOP) + (-1, -1, 1, 1)
                whole = c.kind in ("page_add", "page_del")
                page.draw_rect(t, color=rgb, fill=None if whole else rgb, width=1.0, fill_opacity=0.22)
    rep.set_metadata({"title": f"Fark raporu: {name_a} → {name_b}", "producer": "Tuval"})
    rep.save(out, garbage=3, deflate=True)
    rep.close()

"""
ui/pagegrid.py
==============
Sayfa Masası: açık PDF'in TÜM sayfalarını büyük küçük resimlerle ızgarada gösterir.

* Seçip toplu döndür / sil / çoğalt / boş sayfa ekle / yeni PDF olarak çıkar.
* Sürükle-bırak ile sıralama (sürüklerken ekleneceği yer çizgiyle gösterilir).
* Görünüm yalnızca GÖSTERİR: değişiklikleri sinyallerle ister, ana pencere geri alınabilir
  komutlarla (models.Pages*Command) uygular ve `refresh(eşleme)` ile görünümü tazeler.
* Küçük resimler yalnızca görünürken, arka planda üretilir; sayfa taşınınca/silinince
  küçük resimler eşlemeyle yeniden kullanılır (yeniden çizim titremesi olmaz).
* Fare tekerleği yumuşak kayar, Ctrl+tekerlek boyutu değiştirir (ui.gallery._GridList).
"""

from __future__ import annotations

from collections import OrderedDict
from typing import List, Optional

from PySide6.QtCore import (QEvent, QItemSelectionModel, QObject, QPoint, QRectF, QRunnable, QSize, Qt, QThreadPool,
                            QTimer, Signal)
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QLabel, QListView, QListWidgetItem,
                               QMenu, QPushButton, QSlider, QStyle, QStyledItemDelegate, QToolButton,
                               QVBoxLayout, QWidget)

from ui import theme
from ui.gallery import ZOOM_STEP, _GridList
from ui.icons import icon

PAGE_ROLE = Qt.ItemDataRole.UserRole
MARKS_ROLE = Qt.ItemDataRole.UserRole + 1          # sayfadaki işaret sayısı
THUMB_PX = 340                                     # küçük resmin en uzun kenarı (piksel)
THUMB_CACHE = 300


def compute_move_order(n: int, moving: List[int], target: int) -> List[int]:
    """`moving` sayfalarını, `target` (0..n) konumundan ÖNCE birleşik bir blok olarak yerleştirir.
    Dönen liste: order[i] = yeni i. konuma gelen eski sayfa."""
    mv = sorted({m for m in moving if 0 <= m < n})
    mset = set(mv)
    rest = [i for i in range(n) if i not in mset]
    pos = max(0, min(len(rest), target - sum(1 for m in mv if m < target)))
    return rest[:pos] + mv + rest[pos:]


# ---------------------------------------------------------------------------
# Arka plan: küçük resim üretimi
# ---------------------------------------------------------------------------
class _Signals(QObject):
    loaded = Signal(int, int, QImage, bool)           # nesil, sayfa, görüntü, atlandı mı


class _PageTask(QRunnable):
    def __init__(self, sig: _Signals, pdf, index: int, gen: int, ctl: dict):
        super().__init__()
        self.sig, self.pdf, self.index, self.gen, self.ctl = sig, pdf, index, gen, ctl
        self.setAutoDelete(True)

    def run(self):
        skipped, img = False, QImage()
        if self.ctl["gen"] != self.gen or self.index not in self.ctl["want"]:
            skipped = True                                  # artık görünmüyor: çizme
        else:
            try:
                w, h = self.pdf.page_size(self.index)
                img = self.pdf.render_qimage_sync(self.index, scale=THUMB_PX / max(w, h, 1.0))
            except Exception:
                img = QImage()
        try:
            self.sig.loaded.emit(self.gen, self.index, img, skipped)
        except RuntimeError:
            pass


# ---------------------------------------------------------------------------
# Liste (sürükle-bırak sıralama) ve çizim
# ---------------------------------------------------------------------------
class _PageList(_GridList):
    pagesDropped = Signal(int)                         # eklenecek konum (0..n), seçili sayfalar taşınır

    _MIME = "application/x-qabstractitemmodeldatalist"      # QListWidget'in kendi sürükleme biçimi
    EDGE = 48                                                # kenara bu kadar yaklaşınca otomatik kaydır

    def __init__(self, parent=None):
        super().__init__(parent)
        self._drop_target: Optional[int] = None
        self._auto = 0                                       # sürüklerken kaydırma yönü (-1 / 0 / +1)
        self._auto_timer = QTimer(self)
        self._auto_timer.setInterval(25)
        self._auto_timer.timeout.connect(self._auto_scroll)

    def _auto_scroll(self):
        if self._auto:
            sb = self.verticalScrollBar()
            sb.setValue(sb.value() + self._auto * 22)

    def _set_auto(self, y: int):
        h = self.viewport().height()
        d = -1 if y < self.EDGE else (1 if y > h - self.EDGE else 0)
        self._auto = d
        if d and not self._auto_timer.isActive():
            self._auto_timer.start()
        elif not d:
            self._auto_timer.stop()

    def target_at(self, pos: QPoint) -> int:
        n = self.count()
        if not n:
            return 0
        it = self.itemAt(pos)
        if it is not None:
            r = self.visualItemRect(it)
            return self.row(it) + (1 if pos.x() > r.center().x() else 0)
        last = self.visualItemRect(self.item(n - 1))
        if pos.y() > last.bottom():
            return n
        step = max(8, self.gridSize().width() // 4)
        x = pos.x()
        while x > 0:                                   # aynı satırda solda bir sayfa var mı
            x -= step
            it = self.itemAt(QPoint(x, pos.y()))
            if it is not None:
                return self.row(it) + 1
        x = pos.x()
        while x < self.viewport().width():
            x += step
            it = self.itemAt(QPoint(x, pos.y()))
            if it is not None:
                return self.row(it)
        return n

    def _own(self, e) -> bool:
        md = e.mimeData()
        return e.source() is self or (md.hasFormat(self._MIME) and not md.hasUrls())

    def dragEnterEvent(self, e):
        if self._own(e):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if not self._own(e):
            e.ignore()
            return
        e.acceptProposedAction()
        self._set_auto(e.position().toPoint().y())
        t = self.target_at(e.position().toPoint())
        if t != self._drop_target:
            self._drop_target = t
            self.viewport().update()

    def dragLeaveEvent(self, e):
        self._drop_target = None
        self._set_auto(self.viewport().height() // 2)
        self.viewport().update()
        super().dragLeaveEvent(e)

    def dropEvent(self, e):
        if not self._own(e):
            e.ignore()
            return
        t = self.target_at(e.position().toPoint())
        self._drop_target = None
        self._set_auto(self.viewport().height() // 2)
        self.viewport().update()
        e.setDropAction(Qt.DropAction.IgnoreAction)    # öğeleri Qt taşımasın: komut taşır
        e.accept()
        self.pagesDropped.emit(t)

    def paintEvent(self, e):
        super().paintEvent(e)
        t = self._drop_target
        if t is None or not self.count():
            return
        n = self.count()
        if t >= n:
            r = self.visualItemRect(self.item(n - 1))
            x = r.right()
        else:
            r = self.visualItemRect(self.item(t))
            x = r.left()
        p = QPainter(self.viewport())
        p.setPen(QPen(QColor(theme.current()["accent"]), 3))
        p.drawLine(x, r.top() + 8, x, r.bottom() - 8)
        p.end()


class _PageDelegate(QStyledItemDelegate):
    def __init__(self, view: "PageGridView"):
        super().__init__(view)
        self.v = view

    def sizeHint(self, option, index):
        return self.v.cell_size()

    def paint(self, painter: QPainter, option, index):
        t = theme.current()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(option.rect).adjusted(4, 4, -4, -4)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if selected or hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.qcolor("accent_soft") if selected else theme.qcolor("hover"))
            painter.drawRoundedRect(r, 10, 10)
        side = r.width() - 12
        box = QRectF(r.left() + 6, r.top() + 6, side, side)
        page = int(index.data(PAGE_ROLE))
        pm = self.v.thumb(page)
        shown = box
        if pm is not None and not pm.isNull():
            dpr = pm.devicePixelRatio() or 1.0
            pw, ph = pm.width() / dpr, pm.height() / dpr
            f = min(side / pw, side / ph, 1.6)
            dw, dh = pw * f, ph * f
            shown = QRectF(box.center().x() - dw / 2, box.bottom() - dh, dw, dh)       # sayfalar alta hizalı
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 28))
            painter.drawRect(shown.translated(1.5, 2.5))
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(shown, pm, QRectF(pm.rect()))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(0, 0, 0, 55), 1))
            painter.drawRect(shown)
        else:
            ph_rect = QRectF(box.center().x() - side * 0.33, box.bottom() - side * 0.9, side * 0.66, side * 0.9)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.qcolor("surface2"))
            painter.drawRoundedRect(ph_rect, 4, 4)
        if selected:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(t["accent"]), 2))
            painter.drawRect(shown.adjusted(-1, -1, 1, 1))
            c = QRectF(shown.left() + 5, shown.top() + 5, 18, 18)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(t["accent"]))
            painter.drawEllipse(c)
            painter.setPen(QPen(QColor(t["on_accent"]), 2))
            painter.drawPolyline([QPoint(int(c.left() + 4.5), int(c.top() + 9.5)),
                                  QPoint(int(c.left() + 7.5), int(c.top() + 12.5)),
                                  QPoint(int(c.left() + 13.5), int(c.top() + 5.5))])
        marks = int(index.data(MARKS_ROLE) or 0)
        if marks:
            badge = QRectF(shown.right() - 30, shown.top() + 4, 26, 16)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 150))
            painter.drawRoundedRect(badge, 8, 8)
            f = painter.font()
            f.setPixelSize(10)
            painter.setFont(f)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, f"✎{marks}")
        f = painter.font()
        f.setPixelSize(12)
        f.setBold(selected)
        painter.setFont(f)
        painter.setPen(QColor(t["accent_text"] if selected else t["text"]))
        painter.drawText(QRectF(r.left(), box.bottom() + 4, r.width(), 18),
                         Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, str(page + 1))
        painter.restore()


# ---------------------------------------------------------------------------
# Görünüm
# ---------------------------------------------------------------------------
class PageGridView(QWidget):
    backRequested = Signal()
    openPage = Signal(int)
    rotateRequested = Signal(list, int)
    deleteRequested = Signal(list)
    duplicateRequested = Signal(list)
    blankRequested = Signal(list)
    extractRequested = Signal(list)
    reorderRequested = Signal(list, list)               # sıra (order), taşınan eski sayfalar

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("gallery")                   # Görsel Masası ile aynı yüzey stilleri
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._session = None
        self._thumbs: "OrderedDict[int, QPixmap]" = OrderedDict()
        self._pending: set = set()
        self._ctl = {"gen": 0, "want": set()}
        self._gen = 0
        self._side = 150
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)                 # PDF kilidi zaten tek tek çalıştırır
        self._sig = _Signals(self)
        self._sig.loaded.connect(self._on_loaded)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("galleryBar")
        bv = QHBoxLayout(bar)
        bv.setContentsMargins(14, 10, 14, 10)
        bv.setSpacing(8)
        self.btn_back = QPushButton(icon("chevron_left"), "Düzenleyiciye dön")
        self.btn_back.setObjectName("secondary")
        self.btn_back.clicked.connect(self.backRequested.emit)
        self.lbl_count = QLabel("")
        self.lbl_count.setObjectName("galleryCount")
        self.btn_all = self._tool("check", "Tümünü seç (Ctrl+A)", self.select_all)
        self.btn_ccw = self._tool("rotate_ccw", "Seçili sayfaları sola döndür (90°)", lambda: self._rotate(-90))
        self.btn_cw = self._tool("rotate_cw", "Seçili sayfaları sağa döndür (90°)", lambda: self._rotate(90))
        self.btn_dup = self._tool("file_copy", "Seçili sayfaları çoğalt (her birinin ardına kopya)",
                                  lambda: self._emit_sel(self.duplicateRequested))
        self.btn_blank = self._tool("file_plus", "Seçili sayfaların ardına boş sayfa ekle",
                                    lambda: self._emit_sel(self.blankRequested))
        self.btn_del = self._tool("trash", "Seçili sayfaları sil (Del) — Ctrl+Z geri alır",
                                  lambda: self._emit_sel(self.deleteRequested))
        self.btn_extract = QPushButton(icon("scissors"), "Yeni PDF olarak çıkar…")
        self.btn_extract.setObjectName("secondary")
        self.btn_extract.setToolTip("Seçili sayfaları ayrı bir PDF dosyasına kaydeder")
        self.btn_extract.clicked.connect(lambda: self._emit_sel(self.extractRequested))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(90, 300)
        self.slider.setValue(self._side)
        self.slider.setFixedWidth(150)
        self.slider.setToolTip("Küçük resim boyutu (Ctrl + fare tekerleği ile de ayarlanır)")
        self.slider.valueChanged.connect(self._on_zoom)
        bv.addWidget(self.btn_back)
        bv.addSpacing(8)
        bv.addWidget(self.btn_all)
        bv.addWidget(self.lbl_count)
        bv.addSpacing(6)
        for w in (self.btn_ccw, self.btn_cw, self.btn_dup, self.btn_blank, self.btn_del):
            bv.addWidget(w)
        bv.addSpacing(6)
        bv.addWidget(self.btn_extract)
        bv.addStretch(1)
        bv.addWidget(QLabel("Boyut"))
        bv.addWidget(self.slider)
        root.addWidget(bar)

        self.list = _PageList()
        self.list.setObjectName("galleryList")
        self.list.setViewMode(QListView.ViewMode.ListMode)
        self.list.setFlow(QListView.Flow.LeftToRight)
        self.list.setWrapping(True)
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setUniformItemSizes(True)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setDragEnabled(True)
        self.list.setAcceptDrops(True)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.verticalScrollBar().setSingleStep(40)
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.list.setMouseTracking(True)
        self.list.setSpacing(0)
        self.list.setItemDelegate(_PageDelegate(self))
        self.list.itemSelectionChanged.connect(self._sel_changed)
        self.list.itemDoubleClicked.connect(lambda it: self.openPage.emit(int(it.data(PAGE_ROLE))))
        self.list.zoomRequested.connect(self.zoom_steps)
        self.list.pagesDropped.connect(self._on_dropped)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.installEventFilter(self)
        self.list.verticalScrollBar().valueChanged.connect(lambda _v: self._load_timer.start(40))
        root.addWidget(self.list, 1)

        self._load_timer = QTimer(self)
        self._load_timer.setSingleShot(True)
        self._load_timer.timeout.connect(self._load_visible)
        self._apply_zoom()
        self._sel_changed()

    # -- yardımcılar -----------------------------------------------------------
    @staticmethod
    def _tool(icon_name, tip, slot):
        b = QToolButton()
        b.setObjectName("iconbtn")
        b.setIcon(icon(icon_name))
        b.setIconSize(QSize(18, 18))
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(lambda _=False: slot())
        return b

    def cell_size(self) -> QSize:
        return QSize(self._side + 20, int(self._side * 1.25) + 20 + 22)

    def thumb(self, page: int) -> Optional[QPixmap]:
        pm = self._thumbs.get(page)
        if pm is not None:
            self._thumbs.move_to_end(page)
        return pm

    def count(self) -> int:
        return self.list.count()

    def selected_pages(self) -> List[int]:
        return sorted(int(i.data(PAGE_ROLE)) for i in self.list.selectedItems())

    def _emit_sel(self, sig):
        pages = self.selected_pages()
        if pages:
            sig.emit(pages)

    def _rotate(self, delta: int):
        pages = self.selected_pages()
        if pages:
            self.rotateRequested.emit(pages, delta)

    def select_all(self):
        self.list.selectAll()

    def select_pages(self, pages, scroll: bool = True):
        lv = self.list
        lv.blockSignals(True)
        lv.clearSelection()
        first = None
        for p in pages:
            if 0 <= p < lv.count():
                it = lv.item(p)
                it.setSelected(True)
                first = it if first is None else first
        if first is not None:
            lv.setCurrentItem(first, QItemSelectionModel.SelectionFlag.NoUpdate)       # seçimi bozmadan odak
            if scroll:
                lv.scrollToItem(first, QAbstractItemView.ScrollHint.EnsureVisible)
        lv.blockSignals(False)
        self._sel_changed()
        lv.viewport().update()

    def _sel_changed(self):
        n = len(self.list.selectedItems())
        total = self.list.count()
        self.lbl_count.setText(f"{n} seçili · {total} sayfa" if total else "")
        for w in (self.btn_ccw, self.btn_cw, self.btn_dup, self.btn_blank, self.btn_del, self.btn_extract):
            w.setEnabled(n > 0)
        self.btn_all.setEnabled(total > 0)

    # -- oturum / yenileme -------------------------------------------------------
    def set_session(self, session):
        self._session = session
        self._thumbs.clear()
        self.refresh(None)

    def refresh(self, mapping: Optional[List[Optional[int]]] = None, select=None, dirty=()):
        """Sayfa listesini oturumdan yeniden kurar. `mapping[yeni] = eski` verilirse küçük resimler
        (ve seçim) yeni konumlara taşınır; `dirty` sayfaların küçük resmi yeniden üretilir."""
        s = self._session
        lv = self.list
        old_sel = set(self.selected_pages())
        sb = lv.verticalScrollBar()
        scroll = sb.value()
        self._gen += 1
        self._ctl["gen"] = self._gen
        self._pending.clear()
        if mapping is None:
            self._thumbs = OrderedDict()
        else:
            gone = set(dirty)
            nt = OrderedDict()
            for i, src in enumerate(mapping):
                if src is not None and i not in gone and src in self._thumbs:
                    nt[i] = self._thumbs[src]
            self._thumbs = nt
            if select is None:
                select = [i for i, src in enumerate(mapping) if src is not None and src in old_sel]
        lv.blockSignals(True)
        lv.clear()
        n = s.pdf.page_count if s is not None else 0
        for i in range(n):
            it = QListWidgetItem()
            it.setData(PAGE_ROLE, i)
            it.setData(MARKS_ROLE, len(s.annotations.get(i, [])))
            lv.addItem(it)
        lv.blockSignals(False)
        sb.setValue(min(scroll, sb.maximum()))
        self.select_pages(select or [], scroll=False)
        lv.viewport().update()
        self._load_timer.start(0)

    # -- yakınlaştırma ---------------------------------------------------------------
    def zoom_steps(self, n: int):
        self.slider.setValue(self.slider.value() + n * ZOOM_STEP)

    def _on_zoom(self, v):
        self._side = int(v)
        self._apply_zoom()

    def _apply_zoom(self):
        lv = self.list
        anchor = lv.itemAt(lv.viewport().rect().center()) if lv.count() else None
        y0 = lv.visualItemRect(anchor).top() if anchor is not None else 0
        lv.setGridSize(self.cell_size())
        lv.doItemsLayout()
        if anchor is not None:
            sb = lv.verticalScrollBar()
            sb.setValue(sb.value() + lv.visualItemRect(anchor).top() - y0)
        lv.viewport().update()
        self._load_timer.start(60)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._load_timer.start(60)

    # -- küçük resimleri tembel yükle -------------------------------------------------
    def _load_visible(self):
        s = self._session
        lv = self.list
        n = lv.count()
        if s is None or not n:
            return
        vp = lv.viewport().rect()
        top, bot = vp.top() - vp.height(), vp.bottom() + vp.height()
        lo, hi = 0, n
        while lo < hi:
            mid = (lo + hi) // 2
            if lv.visualItemRect(lv.item(mid)).bottom() < top:
                lo = mid + 1
            else:
                hi = mid
        pages, shown = [], []
        for i in range(lo, n):
            r = lv.visualItemRect(lv.item(i))
            if r.top() > bot:
                break
            pages.append(i)
            if r.bottom() >= vp.top() and r.top() <= vp.bottom():
                shown.append(i)
        self._ctl["want"] = set(pages)
        sset = set(shown)
        todo = [p for p in shown if p not in self._thumbs and p not in self._pending]
        todo += [p for p in pages if p not in sset and p not in self._thumbs and p not in self._pending]
        for k, p in enumerate(reversed(todo)):
            self._pending.add(p)
            self._pool.start(_PageTask(self._sig, s.pdf, p, self._gen, self._ctl), k)

    def _on_loaded(self, gen: int, page: int, img: QImage, skipped: bool):
        if gen != self._gen:
            return
        self._pending.discard(page)
        if skipped:
            self._load_timer.start(0)
            return
        if not (0 <= page < self.list.count()):
            return
        self._thumbs[page] = QPixmap.fromImage(img) if not img.isNull() else QPixmap()
        while len(self._thumbs) > THUMB_CACHE:
            self._thumbs.popitem(last=False)
        self.list.viewport().update(self.list.visualItemRect(self.list.item(page)))

    # -- klavye / sürükle-bırak / bağlam menüsü --------------------------------------------
    def eventFilter(self, obj, ev):
        if obj is self.list and ev.type() == QEvent.Type.KeyPress:
            k = ev.key()
            if k == Qt.Key.Key_Delete:
                self._emit_sel(self.deleteRequested)
                return True
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                it = self.list.currentItem()
                if it is not None:
                    self.openPage.emit(int(it.data(PAGE_ROLE)))
                return True
            if k == Qt.Key.Key_Escape:
                self.backRequested.emit()
                return True
            if ev.modifiers() & Qt.KeyboardModifier.ControlModifier and k in (
                    Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus, Qt.Key.Key_0):
                if k == Qt.Key.Key_0:
                    self.slider.setValue(150)
                else:
                    self.zoom_steps(-1 if k == Qt.Key.Key_Minus else 1)
                return True
        return super().eventFilter(obj, ev)

    def _on_dropped(self, target: int):
        moving = self.selected_pages()
        if not moving:
            return
        order = compute_move_order(self.list.count(), moving, target)
        if order != list(range(self.list.count())):
            self.reorderRequested.emit(order, moving)

    def move_selected_to(self, target: int):
        self._on_dropped(target)

    def build_context_menu(self, item) -> QMenu:
        m = QMenu(self)
        if item is None:
            m.addAction(icon("check"), "Tümünü seç\tCtrl+A", self.select_all).setEnabled(self.count() > 0)
            return m
        sel = self.selected_pages()
        n = len(sel)
        head = m.addAction(f"{sel[0] + 1}. sayfa" if n == 1 else f"{n} sayfa seçili")
        head.setEnabled(False)
        m.addSeparator()
        m.addAction(icon("edit_text"), "Düzenleyicide aç\tEnter", lambda: self.openPage.emit(sel[0])).setEnabled(n == 1)
        m.addSeparator()
        m.addAction(icon("rotate_cw"), "Sağa döndür (90°)", lambda: self.rotateRequested.emit(sel, 90))
        m.addAction(icon("rotate_ccw"), "Sola döndür (90°)", lambda: self.rotateRequested.emit(sel, -90))
        m.addAction(icon("reset"), "180° döndür", lambda: self.rotateRequested.emit(sel, 180))
        m.addSeparator()
        m.addAction(icon("arrow_up"), "Başa taşı", lambda: self.move_selected_to(0))
        m.addAction(icon("arrow_down"), "Sona taşı", lambda: self.move_selected_to(self.count()))
        m.addSeparator()
        m.addAction(icon("file_copy"), "Çoğalt (ardına kopya)", lambda: self.duplicateRequested.emit(sel))
        m.addAction(icon("file_plus"), "Ardına boş sayfa ekle", lambda: self.blankRequested.emit(sel))
        m.addAction(icon("scissors"), "Yeni PDF olarak çıkar…", lambda: self.extractRequested.emit(sel))
        m.addSeparator()
        m.addAction(icon("trash", "danger"), "Sil\tDel", lambda: self.deleteRequested.emit(sel))
        return m

    def _context_menu(self, pos):
        it = self.list.itemAt(pos)
        if it is not None and not it.isSelected():
            self.list.clearSelection()
            it.setSelected(True)
            self.list.setCurrentItem(it)
        self._exec_menu(self.build_context_menu(it), self.list.viewport().mapToGlobal(pos))

    def _exec_menu(self, menu: QMenu, global_pos: QPoint):
        menu.exec(global_pos)                              # testte sahtelenir

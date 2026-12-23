"""Fotoğraf ve belgeleri küçük resimlerinden seçip tek tek döndürme ızgarası (klasör kartı + "Döndür" adımı)."""
from __future__ import annotations

import os
from collections import OrderedDict
from dataclasses import dataclass
from typing import Dict, List, Optional

import pymupdf as fitz
from PySide6.QtCore import QObject, QRectF, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QImage, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel, QListView, QListWidgetItem, QPushButton,
                               QToolButton, QVBoxLayout, QWidget)

from ui import theme
from ui.gallery import PATH_ROLE, ROT_ROLE, SIZE_ROLE, THUMB_PX, _GridDelegate, _GridList, read_scaled
from ui.icons import icon

KEY_ROLE = Qt.ItemDataRole.UserRole + 20            # dosya anahtarı (PATH_ROLE yalnız görünen addır)
CACHE = 500                                        # bellekte tutulan en çok küçük resim


@dataclass
class Entry:
    path: str                                      # dosya anahtarı (küçük harfli tam yol); diske yazarken kullanma
    title: str                                     # görünen ad
    pdf: object = None                             # belge açıksa ekrandaki hâli gösterilir
    base: int = 0                                  # bu ızgaraya gelene kadar verilmiş döndürme


def file_thumb(path: str, pdf=None, side: int = THUMB_PX) -> QImage:
    """Dosyanın (açıksa ekrandaki hâlinin) ilk sayfası; okunamıyorsa boş görüntü."""
    try:
        if pdf is not None:
            return pdf.render_qimage_sync(0, scale=side / max(*pdf.page_size(0), 1.0))
        if not path.lower().endswith(".pdf"):
            return read_scaled(path, side)[0]
        with fitz.open(path) as doc:
            if doc.needs_pass:
                return QImage()
            z = side / max(doc[0].rect.width, doc[0].rect.height)
            px = doc[0].get_pixmap(matrix=fitz.Matrix(z, z), alpha=False)
            return QImage(px.samples, px.width, px.height, px.stride, QImage.Format.Format_RGB888).copy()
    except Exception:                              # bozuk dosya ya da bu arada kapatılmış belge
        return QImage()


class _Signals(QObject):
    loaded = Signal(str, QImage)


class _Task(QRunnable):
    def __init__(self, sig, entry: Entry, want: set):
        super().__init__()
        self.sig, self.entry, self.want = sig, entry, want

    def run(self):
        e = self.entry
        seen = e.path in self.want                 # hızlı kaydırmada artık görünmüyorsa çözme
        img = file_thumb(e.path, e.pdf) if seen else QImage()
        if e.base % 360 and not img.isNull():
            img = img.transformed(QTransform().rotate(e.base))
        try:
            self.sig.loaded.emit(e.path if seen else "", img)
        except RuntimeError:                       # pencere kapanmış
            pass


class _Delegate(_GridDelegate):
    def paint(self, p: QPainter, option, index):
        self.g.painting = index.data(KEY_ROLE)
        super().paint(p, option, index)
        if not index.data(KEY_ROLE).lower().endswith(".pdf"):
            return
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(option.rect.right() - 46, option.rect.top() + 12, 34, 17)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.qcolor("accent"))
        p.drawRoundedRect(r, 8, 8)
        f = p.font()
        f.setPixelSize(10)
        f.setBold(True)
        p.setFont(f)
        p.setPen(theme.qcolor("on_accent"))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, "PDF")
        p.restore()


class PickGrid(QWidget):
    changed = Signal()                             # döndürme ya da seçim değişti
    opened = Signal(str)                           # çift tık / Enter

    def __init__(self, entries: List[Entry], rots: Optional[Dict[str, int]] = None, parent=None):
        super().__init__(parent)
        self._entries = {e.path: e for e in entries}
        self._items: Dict[str, QListWidgetItem] = {}
        self._thumbs: "OrderedDict[str, QPixmap]" = OrderedDict()
        self._pending: Dict[str, bool] = {}
        self._want: set = set()
        self._side = 150
        self.painting = ""                         # o an çizilen öğenin anahtarı
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(3)
        self._sig = _Signals(self)
        self._sig.loaded.connect(self._on_loaded)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._load_visible)

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.btn_all = QPushButton("Tümünü seç")
        self.btn_all.setObjectName("secondary")
        self.btn_all.setAutoDefault(False)
        self.lbl = QLabel("")
        self.lbl.setObjectName("galleryCount")
        bar.addWidget(self.btn_all)
        bar.addWidget(self.lbl)
        bar.addStretch(1)
        self.btn_ccw = self._button("rotate_ccw", "Sola", "Seçilenleri sola çevirir", lambda: self.rotate(270))
        self.btn_cw = self._button("rotate_cw", "Sağa", "Seçilenleri sağa çevirir (Ctrl+R)", lambda: self.rotate(90))
        self.btn_cw.setShortcut("Ctrl+R")
        self.btn_half = self._button("reset", "Ters çevir", "Seçilenleri 180° döndürür", lambda: self.rotate(180))
        self.btn_zero = self._button("undo", "Sıfırla", "Seçilenlerin döndürmesini kaldırır", lambda: self.rotate(None))
        for b in (self.btn_ccw, self.btn_cw, self.btn_half, self.btn_zero):
            bar.addWidget(b)
        v.addLayout(bar)

        self.list = lv = _GridList()
        lv.setObjectName("galleryList")
        lv.setViewMode(QListView.ViewMode.IconMode)
        lv.setResizeMode(QListView.ResizeMode.Adjust)
        lv.setMovement(QListView.Movement.Static)
        lv.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        lv.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        lv.setUniformItemSizes(True)
        lv.setMouseTracking(True)
        lv.setAcceptDrops(False)
        lv.setItemDelegate(_Delegate(self))
        v.addWidget(lv, 1)
        rots = rots or {}
        for e in entries:
            it = QListWidgetItem()
            it.setData(KEY_ROLE, e.path)
            it.setData(PATH_ROLE, e.title)
            it.setData(ROT_ROLE, rots.get(e.path, 0))
            try:
                it.setData(SIZE_ROLE, os.stat(e.path).st_size)
            except OSError:
                it.setData(SIZE_ROLE, 0)
            it.setSizeHint(self.cell_size())
            it.setToolTip(e.path)
            lv.addItem(it)
            self._items[e.path] = it
        self.btn_all.clicked.connect(lambda: lv.clearSelection() if self._all_on() else lv.selectAll())
        lv.itemSelectionChanged.connect(self._sync)
        lv.itemActivated.connect(lambda it: self.opened.emit(it.data(KEY_ROLE)))
        lv.verticalScrollBar().valueChanged.connect(lambda _v: self._timer.start(30))
        lv.zoomRequested.connect(self._zoom)
        self._sync()

    def _button(self, ico, text, tip, slot):
        b = QToolButton()
        b.setObjectName("selBtn")
        b.setIcon(icon(ico))
        b.setIconSize(QSize(18, 18))
        b.setText(text)
        b.setToolTip(tip)
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(lambda _=False: slot())
        return b

    # _GridDelegate'in beklediği iki yöntem
    def cell_size(self) -> QSize:
        return QSize(self._side + 20, self._side + 54)

    def thumb(self, _title) -> Optional[QPixmap]:
        return self._thumbs.get(self.painting)

    # -- seçim ve döndürme ------------------------------------------------------------
    def _all_on(self) -> bool:
        return bool(self._items) and len(self.list.selectedItems()) == len(self._items)

    def selected(self) -> List[str]:
        return [p for p, it in self._items.items() if it.isSelected()]

    def rots(self) -> Dict[str, int]:
        """Döndürülmüş dosyalar: yol -> açı (0 olanlar yok)."""
        return {p: it.data(ROT_ROLE) for p, it in self._items.items() if it.data(ROT_ROLE)}

    def rotate(self, angle: Optional[int]):
        """Seçilenleri döndürür; None: döndürmeyi kaldırır."""
        for it in self.list.selectedItems():
            it.setData(ROT_ROLE, 0 if angle is None else (it.data(ROT_ROLE) + angle) % 360)
        self._sync()

    def _sync(self):
        n, k = len(self.list.selectedItems()), len(self.rots())
        self.lbl.setText((f"{n} / {len(self._items)} seçili" if n else f"{len(self._items)} dosya · döndürmek için seçin")
                         + (f" · {k} döndürüldü" if k else ""))
        self.btn_all.setText("Seçimi kaldır" if self._all_on() else "Tümünü seç")
        for b in (self.btn_ccw, self.btn_cw, self.btn_half):
            b.setEnabled(n > 0)
        self.btn_zero.setEnabled(any(it.data(ROT_ROLE) for it in self.list.selectedItems()))
        self.changed.emit()

    # -- görünüm -----------------------------------------------------------------------
    def _zoom(self, step: int):
        self._side = max(90, min(280, self._side + step * 20))
        for it in self._items.values():
            it.setSizeHint(self.cell_size())
        self._timer.start(30)

    def showEvent(self, e):
        super().showEvent(e)
        self._timer.start(0)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._timer.start(30)

    def _load_visible(self):
        lv, vp = self.list, self.list.viewport().rect()
        top, bot = vp.top() - vp.height(), vp.bottom() + vp.height()      # bir ekran pay
        items = list(self._items.items())
        lo, hi = 0, len(items)                                # satırlar yukarıdan aşağıya sıralı: ikili arama
        while lo < hi:
            mid = (lo + hi) // 2
            if lv.visualItemRect(items[mid][1]).bottom() < top:
                lo = mid + 1
            else:
                hi = mid
        self._want = set()
        paths = []
        for path, it in items[lo:]:
            if lv.visualItemRect(it).top() > bot:
                break
            paths.append(path)
        self._want = set(paths)
        for path in paths:
            if path not in self._thumbs and path not in self._pending:
                self._pending[path] = True
                self._pool.start(_Task(self._sig, self._entries[path], self._want))

    def _on_loaded(self, path, img):
        if not path:                                          # atlanan istekler: hâlâ gerekiyorsa yeniden istenir
            self._pending.clear()
            self._timer.start(0)
            return
        self._pending.pop(path, None)
        self._thumbs[path] = QPixmap.fromImage(img) if not img.isNull() else QPixmap()
        while len(self._thumbs) > CACHE:
            self._thumbs.popitem(last=False)
        self.list.viewport().update(self.list.visualItemRect(self._items[path]))

    def stop(self):
        """Pencere kapanırken: sıradaki işler atılır, süren okuma beklenir."""
        self._want = set()
        self._pool.clear()
        self._pool.waitForDone(3000)

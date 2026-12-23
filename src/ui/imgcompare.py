"""
ui/imgcompare.py
================
Yan yana resim karşılaştırma (2–4 resim): eşzamanlı yakınlaştırma / kaydırma, %100 netlik
kontrolü ve "bunu tut, diğerlerini ele" ile hızlı eleme.

Kısayollar: Sol/Sağ = etkin resim, P/X/U = tut/ele/bayrağı kaldır, 0–5 = puan,
Z = sığdır ↔ %100, Enter = bunu tut + diğerlerini ele, Esc = kapat.
"""

from __future__ import annotations

import os
from typing import List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import (QCheckBox, QDialog, QFrame, QGraphicsPixmapItem, QGraphicsScene, QGraphicsView,
                               QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout)

from ui.gallery import FLAG_ROLE, PATH_ROLE, ROT_ROLE, SIZE_ROLE, STAR_ROLE, human_size, read_scaled
from ui.icons import icon

MAX_SIDE = 6000                  # bu kenarı aşan resimler küçültülerek yüklenir (bellek)
MAX_ZOOM = 12.0


def stars_text(n: int) -> str:
    return "★" * n + "☆" * (5 - n) if n else "☆☆☆☆☆"


class _Pane(QGraphicsView):
    viewChanged = Signal(float, float, float)         # yakınlaştırma (px/px), merkez x, y (0..1)
    activated = Signal()

    def __init__(self, pm: QPixmap, scale_to_orig: float, parent=None):
        super().__init__(parent)
        self._sc = QGraphicsScene(self)
        self._item = QGraphicsPixmapItem(pm)
        self._item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self._item.setScale(scale_to_orig)             # 1.0 yakınlaştırma = özgün piksel
        self._sc.addItem(self._item)
        self.setScene(self._sc)
        self._w = pm.width() * scale_to_orig
        self._h = pm.height() * scale_to_orig
        self._sc.setSceneRect(0, 0, self._w, self._h)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setBackgroundBrush(QColor(24, 24, 27))
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self._fit = True
        self._applying = False
        self.horizontalScrollBar().valueChanged.connect(self._emit_view)
        self.verticalScrollBar().valueChanged.connect(self._emit_view)

    # -- durum -------------------------------------------------------------------
    def zoom(self) -> float:
        return self.transform().m11()

    def fit_zoom(self) -> float:
        vw, vh = max(1, self.viewport().width() - 16), max(1, self.viewport().height() - 16)
        return min(vw / self._w, vh / self._h)

    def center_norm(self):
        c = self.mapToScene(self.viewport().rect().center())
        return c.x() / self._w, c.y() / self._h

    def is_fit(self) -> bool:
        return self._fit

    def _set_zoom(self, z: float):
        z = max(0.02, min(MAX_ZOOM, z))
        self.setTransform(QTransform.fromScale(z, z))
        self._item.setTransformationMode(Qt.TransformationMode.FastTransformation if z >= 2.0
                                         else Qt.TransformationMode.SmoothTransformation)

    def fit(self):
        self._applying = True
        try:
            self._fit = True
            self._set_zoom(self.fit_zoom())
            self.centerOn(self._w / 2, self._h / 2)
        finally:
            self._applying = False
        self._emit_view()

    def apply_view(self, zoom: float, nx: float, ny: float, fit: bool = False):
        """Başka bir bölmeden gelen görünümü uygular (geri yayın yapmaz)."""
        self._applying = True
        try:
            self._fit = fit
            if fit:
                self._set_zoom(self.fit_zoom())
                self.centerOn(self._w / 2, self._h / 2)
            else:
                self._set_zoom(zoom)
                self.centerOn(nx * self._w, ny * self._h)
        finally:
            self._applying = False

    def set_actual(self):
        """%100 (özgün piksel), mevcut merkezi korur."""
        nx, ny = self.center_norm()
        self._fit = False
        self._set_zoom(1.0)
        self.centerOn(nx * self._w, ny * self._h)
        self._emit_view()

    def _emit_view(self, *_):
        if self._applying:
            return
        nx, ny = self.center_norm()
        self.viewChanged.emit(self.zoom(), nx, ny)

    # -- olaylar -------------------------------------------------------------------
    def wheelEvent(self, e):
        steps = e.angleDelta().y() / 120.0
        if not steps:
            return
        old = self.mapToScene(e.position().toPoint())
        self._fit = False
        self._set_zoom(self.zoom() * (1.2 ** steps))
        new = self.mapToScene(e.position().toPoint())
        d = new - old                                   # imlecin altındaki nokta yerinde kalsın
        self.translate(d.x(), d.y())
        self._emit_view()
        e.accept()

    def mouseDoubleClickEvent(self, e):
        if self._fit:
            self.set_actual()
        else:
            self.fit()
        super().mouseDoubleClickEvent(e)

    def mousePressEvent(self, e):
        self.activated.emit()
        super().mousePressEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._fit:
            self.fit()


class _Cell(QFrame):
    """Bir resim: üstte ad, ortada görünüm, altta bayrak/puan/boyut."""

    def __init__(self, item, pane: _Pane, parent=None):
        super().__init__(parent)
        self.item = item
        self.pane = pane
        self.setObjectName("cmpCell")
        v = QVBoxLayout(self)
        v.setContentsMargins(3, 3, 3, 3)
        v.setSpacing(4)
        self.lbl_head = QLabel(os.path.basename(item.data(PATH_ROLE)))
        self.lbl_head.setStyleSheet("color:#e5e5ea; font-weight:600;")
        self.lbl_foot = QLabel("")
        self.lbl_foot.setStyleSheet("color:#b4b4bc;")
        v.addWidget(self.lbl_head)
        v.addWidget(pane, 1)
        v.addWidget(self.lbl_foot)
        self.set_active(False)
        self.refresh()

    def set_active(self, on: bool):
        c = "#4fc7b8" if on else "#3a3a40"
        self.setStyleSheet(f"#cmpCell {{ border:2px solid {c}; border-radius:8px; background:#18181b; }}")

    def refresh(self):
        flag = int(self.item.data(FLAG_ROLE) or 0)
        star = int(self.item.data(STAR_ROLE) or 0)
        ftxt = {1: "✓ Tutuldu", -1: "✕ Elendi", 0: "—"}[flag]
        w, h = round(self.pane._w), round(self.pane._h)
        self.lbl_foot.setText(f"{ftxt}   {stars_text(star)}   ·   {w} × {h}   ·   "
                              f"{human_size(int(self.item.data(SIZE_ROLE) or 0))}")


class CompareDialog(QDialog):
    def __init__(self, gallery, items: list, parent=None):
        super().__init__(parent or gallery)
        self.g = gallery
        self.setWindowTitle("Resimleri karşılaştır")
        self.setModal(True)
        self.resize(1400, 860)
        self.setStyleSheet("QDialog { background:#101012; }")
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)
        bar = QHBoxLayout()
        self.btn_fit = QPushButton(icon("fit_page"), "Sığdır")
        self.btn_100 = QPushButton(icon("zoom_in"), "%100 (Z)")
        self.chk_sync = QCheckBox("Yakınlaştırmayı eşle")
        self.chk_sync.setChecked(True)
        self.chk_sync.setStyleSheet("color:#e5e5ea;")
        self.btn_win = QPushButton(icon("flag"), "Bunu tut, diğerlerini ele (Enter)")
        self.btn_win.setObjectName("primary")
        self.btn_close = QPushButton("Kapat (Esc)")
        for b in (self.btn_fit, self.btn_100, self.btn_close):
            b.setObjectName("secondary")
        hint = QLabel("P tut · X ele · U kaldır · 0–5 puan · ←/→ etkin resim · çift tık: sığdır/%100")
        hint.setStyleSheet("color:#8d8d96;")
        bar.addWidget(self.btn_fit)
        bar.addWidget(self.btn_100)
        bar.addWidget(self.chk_sync)
        bar.addSpacing(12)
        bar.addWidget(hint)
        bar.addStretch(1)
        bar.addWidget(self.btn_win)
        bar.addWidget(self.btn_close)
        root.addLayout(bar)

        self.cells: List[_Cell] = []
        grid = QGridLayout()
        grid.setSpacing(8)
        n = len(items)
        for k, it in enumerate(items):
            pm, orig_scale = self._load(it)
            pane = _Pane(pm, orig_scale)
            cell = _Cell(it, pane)
            pane.viewChanged.connect(lambda z, x, y, _p=pane: self._sync(_p, z, x, y))
            pane.activated.connect(lambda _c=cell: self.set_active(_c))
            r, c = (0, k) if n <= 3 else divmod(k, 2)
            grid.addWidget(cell, r, c)
            self.cells.append(cell)
        root.addLayout(grid, 1)
        self.active: Optional[_Cell] = None
        if self.cells:
            self.set_active(self.cells[0])

        self.btn_fit.clicked.connect(self.fit_all)
        self.btn_100.clicked.connect(self.toggle_actual)
        self.btn_win.clicked.connect(self.keep_active_reject_others)
        self.btn_close.clicked.connect(self.accept)
        self.chk_sync.toggled.connect(lambda on: on and self.active and self._sync(
            self.active.pane, self.active.pane.zoom(), *self.active.pane.center_norm()))

    # -- yükleme ---------------------------------------------------------------------
    @staticmethod
    def _load(it):
        path = it.data(PATH_ROLE)
        img, dims = read_scaled(path, MAX_SIDE)
        pm = QPixmap.fromImage(img) if not img.isNull() else QPixmap(8, 8)
        rot = int(it.data(ROT_ROLE) or 0) % 360
        scale = 1.0
        if not img.isNull() and dims.isValid() and img.width():
            scale = (max(dims.width(), dims.height()) / max(img.width(), img.height()))
        if rot:
            pm = pm.transformed(QTransform().rotate(rot), Qt.TransformationMode.SmoothTransformation)
        return pm, scale

    # -- etkin resim / eşleme -----------------------------------------------------------
    def set_active(self, cell: _Cell):
        self.active = cell
        for c in self.cells:
            c.set_active(c is cell)

    def _sync(self, src: _Pane, z: float, nx: float, ny: float):
        if not self.chk_sync.isChecked():
            return
        fit = src.is_fit()
        for c in self.cells:
            if c.pane is not src:
                c.pane.apply_view(z, nx, ny, fit=fit)

    def fit_all(self):
        for c in self.cells:
            c.pane.fit()

    def toggle_actual(self):
        if not self.active:
            return
        if not self.active.pane.is_fit():
            self.fit_all()
            return
        for c in self.cells:
            if self.chk_sync.isChecked() or c is self.active:
                c.pane.set_actual()

    # -- eleme ------------------------------------------------------------------------------
    def _mark(self, cell: _Cell, flag=None, stars=None, toggle=False):
        self.g.mark_items([cell.item], flag=flag, stars=stars, toggle_star=toggle, advance=False)
        for c in self.cells:
            c.refresh()

    def keep_active_reject_others(self):
        if not self.active:
            return
        for c in self.cells:
            self.g.mark_items([c.item], flag=1 if c is self.active else -1, advance=False)
        for c in self.cells:
            c.refresh()

    def _step(self, d: int):
        if self.active in self.cells:
            i = (self.cells.index(self.active) + d) % len(self.cells)
            self.set_active(self.cells[i])

    def keyPressEvent(self, e):
        k = e.key()
        if self.active is not None and not e.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier):
            if k == Qt.Key.Key_P:
                return self._mark(self.active, flag=1)
            if k == Qt.Key.Key_X:
                return self._mark(self.active, flag=-1)
            if k == Qt.Key.Key_U:
                return self._mark(self.active, flag=0)
            if Qt.Key.Key_0 <= k <= Qt.Key.Key_5:
                return self._mark(self.active, stars=int(k) - int(Qt.Key.Key_0), toggle=k != Qt.Key.Key_0)
            if k == Qt.Key.Key_Z:
                return self.toggle_actual()
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                return self.keep_active_reject_others()
            if k == Qt.Key.Key_Left:
                return self._step(-1)
            if k == Qt.Key.Key_Right:
                return self._step(1)
        super().keyPressEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        self.fit_all()

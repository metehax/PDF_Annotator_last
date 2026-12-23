"""
ui/doctabs.py
=============
Belge sekme çubuğu (QTabBar): orta tuşla kapatma ve sürükleme bitince sinyal.
Sabitlenmiş sekmelerin solda kalması, sürükleme bittikten SONRA ana pencerece
düzenlenir (sürükleme sırasında sekmeler yeniden kurulamaz).
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QTabBar

from ui import theme


class TabCloseButton(QAbstractButton):
    """Sekme kapatma düğmesi: sabit boyut, dikey ortalı, üzerine gelince yuvarlak zemin.
    (QSS ::close-button sekme kenarına yapışıyor ve konumu tutarsız olduğundan kendimiz çiziyoruz.)"""

    SIZE = 18

    def __init__(self, tabbar: QTabBar):
        super().__init__(tabbar)
        self._bar = tabbar
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Sekmeyi kapat")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clicked.connect(self._request_close)

    def _tab_index(self) -> int:
        return self._bar.tabAt(self.geometry().center())

    def _request_close(self):
        i = self._tab_index()
        if i >= 0:
            self._bar.tabCloseRequested.emit(i)

    def sizeHint(self):
        return QSize(self.SIZE, self.SIZE)

    def paintEvent(self, _e):
        hot = self.underMouse()
        selected = self._tab_index() == self._bar.currentIndex()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if hot:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor("pressed" if self.isDown() else "hover"))
            p.drawRoundedRect(QRectF(self.rect()), 5, 5)
        key = "text" if (hot or selected) else "text_faint"
        p.setPen(QPen(theme.qcolor(key), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        c = QPointF(self.width() / 2, self.height() / 2)
        d = 3.6
        p.drawLine(QPointF(c.x() - d, c.y() - d), QPointF(c.x() + d, c.y() + d))
        p.drawLine(QPointF(c.x() - d, c.y() + d), QPointF(c.x() + d, c.y() - d))

    def enterEvent(self, e):
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.update()
        super().leaveEvent(e)


class DocTabBar(QTabBar):
    dropped = Signal()          # fare bırakıldı (sürükleme olduysa sıra değişmiş olabilir)
    grabbed = Signal()          # sol tuşla basıldı; sekme DEĞİŞMEDEN önce yayılır
    draggedOut = Signal(object)         # sekme şeridin dışında sürükleniyor: QPoint (ekran) | None
    droppedOut = Signal(int, QPoint)    # şeridin dışına bırakıldı: sekme sırası, ekran konumu
    OUT_MARGIN = 28             # şeritten bu kadar (px) uzaklaşınca "dışarı çekildi" sayılır
    PINNED_WIDTH = 46           # sabitlenmiş sekme: yalnız iğne simgesi (QSS min-width'i aşmak için)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._grab = False      # sol tuşla bir sekme tutuluyor
        self._out = False

    def _is_out(self, pos) -> bool:
        m = self.OUT_MARGIN
        return pos.y() < -m or pos.y() > self.height() + m

    def _end_drag(self):
        if self._out:
            self.draggedOut.emit(None)
        self._grab = self._out = False

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.grabbed.emit()
            self._grab = self.tabAt(e.position().toPoint()) >= 0
            self._out = False
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        super().mouseMoveEvent(e)
        if self._grab and e.buttons() & Qt.MouseButton.LeftButton:
            out = self._is_out(e.position().toPoint())
            if out:
                self.draggedOut.emit(e.globalPosition().toPoint())
            elif self._out:
                self.draggedOut.emit(None)
            self._out = out

    def attach_close_button(self, index: int) -> TabCloseButton:
        b = TabCloseButton(self)
        self.setTabButton(index, QTabBar.ButtonPosition.RightSide, b)
        return b

    def tabSizeHint(self, index):
        hint = super().tabSizeHint(index)
        if self.tabData(index) == "pinned":
            return QSize(self.PINNED_WIDTH, hint.height())
        return hint

    def minimumTabSizeHint(self, index):
        hint = super().minimumTabSizeHint(index)
        if self.tabData(index) == "pinned":
            return QSize(self.PINNED_WIDTH, hint.height())
        return hint

    def mouseReleaseEvent(self, e):
        idx = self.tabAt(e.position().toPoint())
        if e.button() == Qt.MouseButton.MiddleButton and idx >= 0:
            self.tabCloseRequested.emit(idx)
            e.accept()
            return
        out = self._grab and self._is_out(e.position().toPoint())
        super().mouseReleaseEvent(e)
        if e.button() == Qt.MouseButton.LeftButton:
            self._end_drag()
            self.dropped.emit()
            if out and self.currentIndex() >= 0:
                self.droppedOut.emit(self.currentIndex(), e.globalPosition().toPoint())

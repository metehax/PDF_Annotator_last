"""
ui/widgets.py
=============
Tema ile uyumlu küçük, yeniden kullanılabilir arayüz parçaları.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QColorDialog, QGridLayout, QMenu, QStyle, QStyledItemDelegate, QToolButton, QWidget, QWidgetAction,
)

from ui import theme

THUMB_ROLE = Qt.ItemDataRole.UserRole + 2     # QPixmap (yoksa boş kâğıt çizilir)
THUMB_ASPECT_ROLE = Qt.ItemDataRole.UserRole + 3  # yükseklik / genişlik


def swatch_icon(color, size: int = 20) -> QIcon:
    """Renk karesi; color None ise 'yok' (çapraz çizgili boş kare)."""
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r = QRectF(1, 1, size - 2, size - 2)
    p.setPen(QPen(theme.qcolor("border_strong"), 1))
    p.setBrush(QColor("#ffffff") if color is None else QColor(color))
    p.drawRoundedRect(r, 4, 4)
    if color is None:
        p.setPen(QPen(QColor("#e63946"), 1.6))
        p.drawLine(r.bottomLeft(), r.topRight())
    p.end()
    return QIcon(pm)


class SwatchButton(QToolButton):
    """Hazır renkler + 'Özel…' menüsü açan renk düğmesi. allow_none: 'Yok' seçeneği de sunar."""

    picked = Signal(object)        # QColor | None

    def __init__(self, presets, color=None, allow_none: bool = False, tooltip: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("swatchBtn")
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(20, 20))
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self)
        body = QWidget()
        grid = QGridLayout(body)
        grid.setContentsMargins(4, 4, 4, 4)
        grid.setSpacing(3)
        for i, (name, c) in enumerate(([("Yok", None)] if allow_none else []) + list(presets)):
            b = QToolButton()
            b.setObjectName("swatchBtn")
            b.setIcon(swatch_icon(c))
            b.setIconSize(QSize(20, 20))
            b.setToolTip(name)
            b.clicked.connect(lambda _=False, c=c: (menu.close(), self._pick(QColor(c) if c else None)))
            grid.addWidget(b, i // 5, i % 5)
        act = QWidgetAction(menu)
        act.setDefaultWidget(body)
        menu.addAction(act)
        menu.addAction("Özel renk…", self._custom)
        self.setMenu(menu)
        self.set_color(color)

    def set_color(self, color) -> None:
        self._color = QColor(color) if color is not None else None
        self.setIcon(swatch_icon(self._color))

    def _pick(self, color) -> None:
        self.set_color(color)
        self.picked.emit(color)

    def _custom(self) -> None:
        c = QColorDialog.getColor(self._color or QColor("#ffffff"), self.window(), "Renk seç")
        if c.isValid():
            self._pick(c)


class ThumbnailDelegate(QStyledItemDelegate):
    """Sayfa küçük resmini ortalanmış, gölgeli bir "kâğıt" olarak ve altında
    sayfa numarasıyla çizer. Seçili/üzerinde durumları vurgu rengiyle
    gösterilir; görüntünün kendisi asla boyanmaz."""

    PAD = 10
    LABEL_H = 22
    MAX_W = 150

    def _thumb_width(self, option) -> int:
        return max(60, min(self.MAX_W, option.rect.width() - 2 * self.PAD - 24))

    def sizeHint(self, option, index):
        view_w = option.widget.viewport().width() if option.widget else 200
        w = max(60, min(self.MAX_W, view_w - 2 * self.PAD - 24))
        aspect = index.data(THUMB_ASPECT_ROLE) or 1.414
        return QSize(view_w - 4, int(w * aspect) + self.LABEL_H + 2 * self.PAD)

    def paint(self, painter: QPainter, option, index):
        t = theme.current()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(option.rect).adjusted(4, 2, -4, -2)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        if selected or hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.qcolor("accent_soft") if selected else theme.qcolor("hover"))
            painter.drawRoundedRect(r, 10, 10)

        aspect = index.data(THUMB_ASPECT_ROLE) or 1.414
        tw = self._thumb_width(option)
        # satır yüksekliği eski bir genişliğe göre hesaplanmış olabilir: taşmasın
        avail_h = r.height() - self.LABEL_H - 2 * self.PAD
        if avail_h > 0:
            tw = min(tw, avail_h / aspect)
        th = tw * aspect
        page = QRectF(r.center().x() - tw / 2, r.top() + self.PAD, tw, th)

        # gölge + kâğıt
        painter.setPen(Qt.PenStyle.NoPen)
        for i, a in ((3, 14), (2, 22), (1, 34)):
            painter.setBrush(QColor(0, 0, 0, a))
            painter.drawRoundedRect(page.adjusted(-i, -i + 1, i, i + 1), 2 + i, 2 + i)
        painter.setBrush(QColor("#ffffff"))
        painter.drawRect(page)
        pm = index.data(THUMB_ROLE)
        if isinstance(pm, QPixmap) and not pm.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(page, pm, QRectF(pm.rect()))
        if selected:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(t["accent"]), 2))
            painter.drawRect(page.adjusted(-2, -2, 2, 2))

        # sayfa numarası
        label = QRectF(r.left(), page.bottom() + 4, r.width(), self.LABEL_H)
        f = painter.font()
        f.setPixelSize(12)
        f.setBold(selected)
        painter.setFont(f)
        painter.setPen(QColor(t["accent_text"] if selected else t["text_muted"]))
        painter.drawText(label, Qt.AlignmentFlag.AlignCenter, str(index.data(Qt.ItemDataRole.DisplayRole)))
        painter.restore()

"""
ui/desk.py
==========
Çalışma Alanı: açık belgelerin kart olarak durduğu sonsuz tuval (sekmelerin yerine geçen ana yüzey).

* Boş yerde sol tuşla sürükle: seçim çerçevesi · karta sürükle: taşı (seçililer birlikte) ·
  tekerlek: yakınlaştır · orta tuş ya da Boşluk+sürükle: kaydır · çift tık / Enter: belgeyi aç ·
  sağ tık: karta ya da boş alana özel menü.
* Grup: başlıklı renkli çerçeve; başlığından taşınınca içindeki kartlar da taşınır.
* Görünüm yalnızca GÖSTERİR: işlemleri sinyalle ister, menüleri ve eylemleri ana pencere kurar.
* Otomasyon: adım kutuları (`ui.flow.StepNode`) ve kablolar. Sağ kenardaki noktadan sürükleyip bir adımın üstüne
  bırakınca bağlanır, boşluğa bırakınca adım menüsü açılır. Kablolar öğe değildir: `_Canvas` arka planda çizer.
* Yüzen çubuklar tuvalin üstündedir (`_relayout`): alt çubuk, seçimin üstündeki çubuk, yakınlaştırma, mini harita.
  Tuval boşken karşılama (`set_start`) görünür.
* Yerleşim dosya yoluna göre saklanır (`to_state` / `load_state`), belge yeniden açılınca aynı yere gelir.
"""

from __future__ import annotations

import copy
import os
import uuid
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import (QEasingCurve, QEvent, QObject, QParallelAnimationGroup, QPointF, QPropertyAnimation, QRectF,
                            QRunnable, QSize, Qt, QThreadPool, QTimer, Signal)
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPainterPathStroker, QPen, QPixmap
from PySide6.QtWidgets import (QFrame, QGraphicsItem, QGraphicsObject, QGraphicsScene, QGraphicsView,
                               QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget)

from models import BlurAnnotation, RedactionAnnotation
import deskflow as wf
from ui import theme
from ui.flow import StepNode, soft_shadow
from ui.folder import FolderCard, make_node, norm as path_key
from ui.icons import icon, pixmap as icon_pixmap
from ui.overlays import FloatingBar

CARD_W, CARD_H, THUMB_H = 188, 278, 230
GAP = 28
THUMB_PX = 460                       # küçük resmin uzun kenarı (yakınlaşınca da net kalsın)
ZOOM_MIN, ZOOM_MAX = 0.15, 3.0
HEAD_H = 40                          # grup başlığı
GROUP_COLORS = ["#12877c", "#2fa866", "#d98a1f", "#d05454", "#8f63d8", "#6e737c", "#5b7cfa"]
STATE_MAX = 500                      # hatırlanan dosya konumu sayısı


# ---------------------------------------------------------------------------
# Arka plan: ilk sayfanın küçük resmi
# ---------------------------------------------------------------------------
class _Signals(QObject):
    loaded = Signal(object, object, QImage)           # oturum, anahtar, görüntü


class _ThumbTask(QRunnable):
    def __init__(self, sig, session, key):
        super().__init__()
        self.sig, self.session, self.key = sig, session, key

    def run(self):
        img = QImage()
        try:
            pdf = self.session.pdf
            w, h = pdf.page_size(0)
            img = pdf.thumb_image(0, THUMB_PX / max(w, h, 1.0), (RedactionAnnotation, BlurAnnotation))
        except Exception:                              # belge bu arada kapatılmış olabilir
            pass
        try:
            self.sig.loaded.emit(self.session, self.key, img)
        except RuntimeError:
            pass


# ---------------------------------------------------------------------------
# Tuval öğeleri
# ---------------------------------------------------------------------------
class DocCard(QGraphicsObject):
    def __init__(self, session):
        super().__init__()
        self.session = session
        self.pm: Optional[QPixmap] = None
        self.key = None
        self.active = False
        self._hover = False
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setZValue(1)

    def boundingRect(self):
        return QRectF(-10, -10, CARD_W + 20, CARD_H + 20)

    def shape(self):
        p = QPainterPath()
        p.addRect(QRectF(0, 0, CARD_W, CARD_H))
        return p

    def scene_rect(self) -> QRectF:
        return QRectF(self.pos().x(), self.pos().y(), CARD_W, CARD_H)

    def hoverEnterEvent(self, _e):
        self._hover = True
        self.update()

    def hoverLeaveEvent(self, _e):
        self._hover = False
        self.update()

    def marks(self) -> int:
        return sum(len(v) for v in self.session.annotations.values())

    def page_rect(self) -> QRectF:
        """Sayfa görüntüsünün kart içindeki yeri; yazıya yakın dursun diye alta dayalıdır."""
        w, h = (self.pm.width(), self.pm.height()) if self.pm is not None and not self.pm.isNull() else (210, 297)
        k = min(CARD_W / w, THUMB_H / h)
        return QRectF((CARD_W - w * k) / 2, THUMB_H - h * k, w * k, h * k)

    def paint(self, p: QPainter, opt, _w=None):
        """Kart yok, sayfanın kendisi var: gölgeli sayfa ve altında adı."""
        s = self.session
        lod = opt.levelOfDetailFromTransform(p.worldTransform())
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        r = self.page_rect()
        soft_shadow(p, r, 4, self._hover)
        if self.pm is not None and not self.pm.isNull():
            p.drawPixmap(r, self.pm, QRectF(self.pm.rect()))
            self._paint_marks(p, r)
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor("surface2"))
            p.drawRect(r)
        if self.isSelected():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(theme.qcolor("accent"), 3))
            p.drawRoundedRect(r.adjusted(-5, -5, 5, 5), 8, 8)
        if lod < 0.3:                                   # çok uzakta yazı okunmaz
            return

        n = self.marks()
        f = QFont(p.font())
        if n:
            f.setPixelSize(11)
            f.setWeight(QFont.Weight.DemiBold)
            p.setFont(f)
            text = f"{n} işaret"
            w = QFontMetricsF(f).horizontalAdvance(text) + 14
            b = QRectF(r.right() - w - 7, r.bottom() - 27, w, 20)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor("danger"))
            p.drawRoundedRect(b, 7, 7)
            p.setPen(theme.qcolor("on_accent"))
            p.drawText(b, Qt.AlignmentFlag.AlignCenter, text)
        dirty = bool(s.dirty) or not s.undo_stack.isClean()
        left = r.x() if r.width() > CARD_W * 0.8 else 0.0
        x = left
        if dirty:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor("warning"))
            p.drawEllipse(QPointF(x + 4, THUMB_H + 20), 4, 4)
            x += 14
        f.setPixelSize(14)
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(theme.qcolor("accent_text" if self.active else "text"))
        right = CARD_W - (20 if s.pinned else 0)
        text = QFontMetricsF(f).elidedText(s.title, Qt.TextElideMode.ElideMiddle, right - x)
        p.drawText(QRectF(x, THUMB_H + 10, right - x, 20), Qt.AlignmentFlag.AlignVCenter, text)
        if s.pinned:
            p.drawPixmap(QRectF(CARD_W - 16, THUMB_H + 12, 15, 15), icon_pixmap("pin", 30, theme.current()["text_muted"], 1.0),
                         QRectF(0, 0, 30, 30))
        f.setPixelSize(12)
        f.setWeight(QFont.Weight.Medium)
        p.setFont(f)
        p.setPen(theme.qcolor("text_muted"))
        info = "Resim" if s.pdf.is_image else f"{s.pdf.page_count} sayfa"
        p.drawText(QRectF(left, THUMB_H + 30, CARD_W - left, 18), Qt.AlignmentFlag.AlignVCenter,
                   info + ("  ·  kaydedilmedi" if dirty else ""))

    def _paint_marks(self, p: QPainter, r: QRectF):
        """İlk sayfadaki sansürler kartta da görünsün."""
        anns = [a for a in self.session.annotations.get(0, []) if isinstance(a, (RedactionAnnotation, BlurAnnotation))]
        if not anns or not self.pm.width():
            return
        # küçük resim ölçeği bilinir: uzun kenar THUMB_PX
        k = r.width() / self.pm.width() * THUMB_PX / max(self.page, default=1.0)
        p.setPen(Qt.PenStyle.NoPen)
        for a in anns:
            b = a.get_rect()
            p.setBrush(QColor(a.fill_color) if isinstance(a, RedactionAnnotation) else QColor(130, 138, 150, 210))
            p.drawRect(QRectF(r.x() + b.x() * k, r.y() + b.y() * k, b.width() * k, b.height() * k) & r)

    page = (0.0, 0.0)                                   # ilk sayfanın boyutu (pt)


class GroupFrame(QGraphicsObject):
    """Başlıklı çerçeve. Yalnız başlığı ve sağ alt kulpu tıklanır; gövdesinde seçim çerçevesi çizilebilir."""
    changed = Signal()

    GRIP = 26
    target = False                                      # üstüne kart sürükleniyor: vurgulanır

    def __init__(self, rect: QRectF, title: str, color: str, gid: str = ""):
        super().__init__()
        self.gid = gid or uuid.uuid4().hex[:10]
        self.setPos(rect.topLeft())
        self.size = [max(CARD_W + 20.0, rect.width()), max(HEAD_H + 60.0, rect.height())]
        self.title, self.color = title, color
        self._mode, self._start, self._items = "", QPointF(), []
        self.setZValue(-1)
        self.setAcceptHoverEvents(True)

    def scene_rect(self) -> QRectF:
        return QRectF(self.pos().x(), self.pos().y(), *self.size)

    def set_scene_rect(self, r: QRectF):
        self.prepareGeometryChange()
        self.setPos(r.topLeft())
        self.size = [r.width(), r.height()]
        self.update()

    def boundingRect(self):
        return QRectF(-2, -2, self.size[0] + 4, self.size[1] + 4)

    def _grip(self) -> QRectF:
        return QRectF(self.size[0] - self.GRIP, self.size[1] - self.GRIP, self.GRIP, self.GRIP)

    def shape(self):
        p = QPainterPath()
        p.addRect(QRectF(0, 0, self.size[0], HEAD_H))
        p.addRect(self._grip())
        return p

    def paint(self, p: QPainter, _opt, _w=None):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0, 0, *self.size)
        c = QColor(self.color)
        dark = theme.name() == "dark"
        fill = QColor(c)
        fill.setAlphaF(0.17 if dark else 0.10)
        p.setPen(QPen(theme.qcolor("accent"), 2.4, Qt.PenStyle.DashLine) if self.target else Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(r, 22, 22)
        ink = c.lighter(150) if dark else c.darker(150)
        f = QFont(p.font())
        f.setPixelSize(16)
        f.setWeight(QFont.Weight.Bold)
        p.setFont(f)
        p.setPen(ink)
        n = len(self.cards())
        fm = QFontMetricsF(f)
        t = fm.elidedText(self.title, Qt.TextElideMode.ElideRight, self.size[0] - 120)
        p.drawText(QRectF(20, 8, self.size[0] - 40, HEAD_H - 8), Qt.AlignmentFlag.AlignVCenter, t)
        x = 20 + fm.horizontalAdvance(t) + 10
        f.setPixelSize(13)
        f.setWeight(QFont.Weight.Medium)
        p.setFont(f)
        p.setPen(theme.qcolor("text_muted"))
        p.drawText(QRectF(x, 9, 90, HEAD_H - 8), Qt.AlignmentFlag.AlignVCenter, f"{n} belge" if n else "boş")
        g = self._grip()
        ink.setAlphaF(0.55)
        p.setPen(QPen(ink, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for d in (5, 10):
            p.drawLine(QPointF(g.right() - 9, g.bottom() - 9 - d), QPointF(g.right() - 9 - d, g.bottom() - 9))

    def cards(self) -> List[DocCard]:
        r = self.scene_rect()
        return [i for i in self.scene().items() if isinstance(i, DocCard) and r.contains(i.scene_rect().center())]

    def nodes(self) -> list:
        r = self.scene_rect()
        return [i for i in self.scene().items() if isinstance(i, StepNode) and r.contains(i.scene_rect().center())]

    def hoverMoveEvent(self, e):
        self.setCursor(Qt.CursorShape.SizeFDiagCursor if self._grip().contains(e.pos())
                       else Qt.CursorShape.SizeAllCursor)

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            e.ignore()
            return
        self._mode = "size" if self._grip().contains(e.pos()) else "move"
        self._start = e.scenePos()
        self._size0 = list(self.size)
        self._items = [(self, self.pos())] + [(c, c.pos()) for c in self.cards() + self.nodes()]
        e.accept()

    def mouseMoveEvent(self, e):
        d = e.scenePos() - self._start
        if self._mode == "move":
            for it, p0 in self._items:
                it.setPos(p0 + d)
        elif self._mode == "size":
            self.prepareGeometryChange()
            self.size = [max(CARD_W + 20.0, self._size0[0] + d.x()), max(HEAD_H + 60.0, self._size0[1] + d.y())]
            self.update()

    def mouseReleaseEvent(self, e):
        moved = (e.scenePos() - self._start).manhattanLength() > 2
        if self._mode == "move" and not moved:          # başlığa tık: içindekileri seç
            self.scene().clearSelection()
            for c in self.cards():
                c.setSelected(True)
        self._mode = ""
        if moved:
            self.changed.emit()


# ---------------------------------------------------------------------------
# Tuval
# ---------------------------------------------------------------------------
def _curve(a: QPointF, b: QPointF) -> QPainterPath:
    d = max(40.0, abs(b.x() - a.x()) / 2)
    p = QPainterPath(a)
    p.cubicTo(a + QPointF(d, 0), b - QPointF(d, 0), b)
    return p


class _Canvas(QGraphicsView):
    opened = Signal(object)
    menuRequested = Signal(object, QPointF, object)    # öğe | None, sahne noktası, ekran noktası
    zoomed = Signal()
    settled = Signal()                                  # sürükleme bitti
    nodeOpened = Signal(object)
    wireDropped = Signal(str, QPointF, object)         # kaynak anahtarı, sahne, ekran: boşluğa bırakıldı
    refused = Signal(str)                               # kurulamayan bağlantının nedeni

    def __init__(self, scene, desk):
        super().__init__(scene)
        self.desk = desk
        self._wire = ""                                 # sürüklenen kablonun kaynağı
        self._tip = QPointF()
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setRubberBandSelectionMode(Qt.ItemSelectionMode.IntersectsItemShape)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setAcceptDrops(False)                      # bırakılan dosyaları ana pencere karşılar
        self.viewport().setAcceptDrops(False)
        self._pan = None
        self._space = False
        self.busy = False                               # sol tuş basılı: seçim çubuğu ortada dolaşmasın

    def zoom(self) -> float:
        return self.transform().m11()

    def zoom_by(self, f: float, at=None):
        """`at` (görünüm noktası) altındaki yer sabit kalarak yakınlaştırır."""
        z = max(ZOOM_MIN, min(ZOOM_MAX, self.zoom() * f))
        f = z / self.zoom()
        at = at if at is not None else self.viewport().rect().center()
        before = self.mapToScene(at)
        self.scale(f, f)
        d = self.mapToScene(at) - before
        self.translate(d.x(), d.y())
        self.zoomed.emit()

    def drawBackground(self, p: QPainter, rect: QRectF):
        p.fillRect(rect, theme.qcolor("bg"))
        step = 24.0
        while step * self.zoom() < 16:
            step *= 2
        pen = QPen(theme.qcolor("border_strong"), 2.0)
        pen.setCosmetic(True)
        p.setPen(pen)
        x0, y0 = int(rect.left() // step) * step, int(rect.top() // step) * step
        pts = []
        y = y0
        while y < rect.bottom() + step:
            x = x0
            while x < rect.right() + step:
                pts.append(QPointF(x, y))
                x += step
            y += step
        p.drawPoints(pts)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for w in self.desk.wires:
            path = self.desk.wire_path(w)
            if path is not None:
                on = w == self.desk.sel_wire
                c = theme.qcolor("accent")
                c.setAlphaF(1.0 if on else 0.7)
                p.setPen(QPen(c, 4.4 if on else 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawPath(path)

    def drawForeground(self, p: QPainter, _rect):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._wire:
            a = self.desk.out_point(self.desk.item_of(self._wire))
            p.setPen(QPen(theme.qcolor("accent"), 2.4, Qt.PenStyle.DashLine))
            p.drawPath(_curve(a, self._tip))
        r = 7.0
        wired = {w[0] for w in self.desk.wires}
        for it in self.desk.port_items():               # karttaki nokta yalnız gerektiğinde görünür, ekran sade kalır
            show = not isinstance(it, DocCard) or it._hover or it.isSelected() or self.desk.key_of(it) in wired
            pts = [self.desk.out_point(it)] if show and self.desk.has_out(it) else []
            if isinstance(it, StepNode) and it.spec.has_in:
                pts.append(it.in_point())
            p.setPen(QPen(theme.qcolor("bg"), 3))
            p.setBrush(theme.qcolor("accent"))
            for q in pts:
                p.drawEllipse(q, r, r)

    def port_at(self, pos) -> Tuple[object, str]:
        """(öğe, "out" | "in") ya da (None, "")."""
        for it in self.desk.port_items():
            for kind, on, q in (("out", self.desk.has_out(it), self.desk.out_point(it)),
                                ("in", isinstance(it, StepNode) and it.spec.has_in, getattr(it, "in_point", QPointF)())):
                if on and (self.mapFromScene(q) - pos).manhattanLength() <= 14:
                    return it, kind
        return None, ""

    def wheelEvent(self, e):
        px = e.pixelDelta()
        if not px.isNull() and not e.modifiers() & Qt.KeyboardModifier.ControlModifier \
                and e.phase() != Qt.ScrollPhase.NoScrollPhase:        # dokunmatik yüzey: iki parmak kaydırır
            self.translate(px.x() / self.zoom(), px.y() / self.zoom())
            self.zoomed.emit()
        elif e.angleDelta().y():
            self.zoom_by(1.0015 ** e.angleDelta().y(), e.position().toPoint())
        e.accept()

    def mousePressEvent(self, e):
        self.busy = e.button() == Qt.MouseButton.LeftButton
        self.zoomed.emit()
        if e.button() == Qt.MouseButton.MiddleButton or (self._space and e.button() == Qt.MouseButton.LeftButton):
            self._pan = e.position()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            e.accept()
            return
        if e.button() == Qt.MouseButton.RightButton:     # menü contextMenuEvent'te; seçim bozulmasın
            e.accept()
            return
        if e.button() == Qt.MouseButton.LeftButton and self._press_flow(e.position().toPoint()):
            e.accept()
            return
        super().mousePressEvent(e)

    def _press_flow(self, pos) -> bool:
        """Bağlantı noktasından kablo çeker ya da kabloyu seçer."""
        self.desk.sel_wire = None
        it, kind = self.port_at(pos)
        if kind == "in":                                 # girişten tutulan son kablo sökülüp yeniden bağlanabilir
            mine = [w for w in self.desk.wires if w[1] == it.nid and self.desk.item_of(w[0]) is not None]
            if mine:
                self.desk.remove_wire(mine[-1])
                self._wire = mine[-1][0]
        elif kind == "out":
            self._wire = self.desk.key_of(it)
        if self._wire:
            self._tip = self.mapToScene(pos)
            self.viewport().update()
            return True
        if kind == "" and self.itemAt(pos) is None:
            w = self.desk.wire_at(self.mapToScene(pos), 7 / self.zoom())
            if w is not None:
                self.scene().clearSelection()
                self.desk.sel_wire = w
                self.viewport().update()
                return True
        return False

    def mouseMoveEvent(self, e):
        if self._wire:
            self._tip = self.mapToScene(e.position().toPoint())
            self.viewport().update()
            return
        if self._pan is not None:
            d = e.position() - self._pan
            self._pan = e.position()
            self.translate(d.x() / self.zoom(), d.y() / self.zoom())
            self.zoomed.emit()
            return
        super().mouseMoveEvent(e)
        if self.busy:
            self.desk.mark_target()

    def mouseReleaseEvent(self, e):
        self.busy = False
        self.desk.mark_target()
        self.zoomed.emit()
        if self._pan is not None:
            self._pan = None
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if self._space else Qt.CursorShape.ArrowCursor)
            return
        if self._wire and e.button() == Qt.MouseButton.LeftButton:
            src, self._wire = self._wire, ""
            pos = e.position().toPoint()
            it = self.port_at(pos)[0] or self.itemAt(pos)
            self.viewport().update()
            if isinstance(it, StepNode):
                err = self.desk.connect_wire(src, it.nid)
                if err:
                    self.refused.emit(err)
            elif it is None or isinstance(it, GroupFrame):
                if self.desk.item_of(src) is not None and \
                        (self.mapFromScene(self.desk.out_point(self.desk.item_of(src))) - pos).manhattanLength() > 30:
                    self.wireDropped.emit(src, self.mapToScene(pos), e.globalPosition().toPoint())
            return
        super().mouseReleaseEvent(e)
        self.settled.emit()

    def mouseDoubleClickEvent(self, e):
        it = self.itemAt(e.position().toPoint())
        if e.button() == Qt.MouseButton.LeftButton and isinstance(it, DocCard):
            self.opened.emit(it.session)
            return
        if e.button() == Qt.MouseButton.LeftButton and isinstance(it, StepNode):
            self.nodeOpened.emit(it)
            return
        super().mouseDoubleClickEvent(e)

    def contextMenuEvent(self, e):
        it = self.itemAt(e.pos()) if e.reason() == e.Reason.Mouse else None
        if isinstance(it, (DocCard, StepNode)) and not it.isSelected():
            self.scene().clearSelection()
            it.setSelected(True)
        if it is None and e.reason() == e.Reason.Mouse:
            self.desk.sel_wire = self.desk.wire_at(self.mapToScene(e.pos()), 7 / self.zoom())
            self.viewport().update()
        self.menuRequested.emit(it, self.mapToScene(e.pos()), e.globalPos())

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Space and not e.isAutoRepeat():
            self._space = True
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        elif e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            sel = [i for i in self.scene().selectedItems() if isinstance(i, DocCard)]
            nodes = [i for i in self.scene().selectedItems() if isinstance(i, StepNode)]
            if len(sel) == 1 and not nodes:
                self.opened.emit(sel[0].session)
            elif len(nodes) == 1 and not sel:
                self.nodeOpened.emit(nodes[0])
        else:
            e.ignore()

    def _end_space(self):
        self._space = False
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor)

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key.Key_Space and not e.isAutoRepeat():
            self._end_space()

    def focusOutEvent(self, e):
        self._end_space()
        super().focusOutEvent(e)


class _MiniMap(QWidget):
    """Tuvalin küçük haritası: yalnız içerik ekrana sığmadığında görünür; tıklanan yere gidilir."""

    def __init__(self, desk):
        super().__init__(desk)
        self.desk = desk
        self.setFixedSize(176, 112)
        self.setToolTip("Tuvalin haritası: tıklayarak gezinin")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _map(self):
        """(sahne kutusu, ölçek, kayma): sahne noktası -> harita noktası."""
        d = self.desk
        r = d.content_rect().united(d.view_rect()).adjusted(-60, -60, 60, 60)
        k = min((self.width() - 12) / r.width(), (self.height() - 12) / r.height())
        return r, k, QPointF((self.width() - r.width() * k) / 2, (self.height() - r.height() * k) / 2)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(theme.qcolor("border"), 1))
        p.setBrush(theme.qcolor("surface"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)
        r, k, o = self._map()

        def box(s):
            return QRectF(o.x() + (s.x() - r.x()) * k, o.y() + (s.y() - r.y()) * k, s.width() * k, s.height() * k)
        p.setPen(Qt.PenStyle.NoPen)
        for g in self.desk.groups():
            c = QColor(g.color)
            c.setAlphaF(0.25)
            p.setBrush(c)
            p.drawRoundedRect(box(g.scene_rect()), 3, 3)
        p.setBrush(theme.qcolor("text_faint"))
        for c in self.desk.cards.values():
            p.drawRect(box(c.page_rect().translated(c.pos())))
        p.setBrush(theme.qcolor("accent"))
        for n in self.desk.nodes.values():
            p.drawRoundedRect(box(n.scene_rect()), 2, 2)
        p.setBrush(theme.qcolor("accent_soft"))
        p.setPen(QPen(theme.qcolor("accent"), 1.5))
        p.drawRoundedRect(box(self.desk.view_rect()), 3, 3)

    def _go(self, e):
        r, k, o = self._map()
        q = QPointF((e.position().x() - o.x()) / k + r.x(), (e.position().y() - o.y()) / k + r.y())
        d = self.desk.view_rect().center() - q
        self.desk.canvas.translate(d.x(), d.y())
        self.desk.canvas.zoomed.emit()

    def mousePressEvent(self, e):
        self._go(e)

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.MouseButton.LeftButton:
            self._go(e)


class DeskView(QWidget):
    openRequested = Signal(object)                      # oturum
    menuRequested = Signal(object, QPointF, object)
    action = Signal(str)                                # çubuk düğmeleri: files, folder, group, run, edit, merge…
    layoutChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("gallery")                   # masalar ortak yüzey stilini kullanır
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.cards: Dict[int, DocCard] = {}
        self._saved: Dict[str, list] = {}               # yol -> [x, y]
        self._undo_layout = None
        self.nodes: Dict[str, StepNode] = {}
        self.wires: List[Tuple[str, str]] = []          # (kaynak anahtarı, adım kimliği)
        self.sel_wire: Optional[Tuple[str, str]] = None
        self.next_pos: Optional[QPointF] = None         # bırakılan / açılan dosyaların konacağı yer
        self._anim: Optional[QParallelAnimationGroup] = None
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._sig = _Signals(self)
        self._sig.loaded.connect(self._on_thumb)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(self.layoutChanged.emit)

        self.scene = QGraphicsScene(self)
        self.scene.setSceneRect(-60000, -60000, 120000, 120000)
        self.scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
        self.scene.selectionChanged.connect(self._sel_changed)
        self.canvas = _Canvas(self.scene, self)
        self.canvas.opened.connect(self.openRequested)
        self.canvas.menuRequested.connect(self.menuRequested)
        self.canvas.zoomed.connect(self._zoom_label)
        self.canvas.settled.connect(self.touch)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.canvas, 1)
        self._lay_timer = QTimer(self)                  # kaydırma boyunca yerleşim en çok bir kez hesaplanır
        self._lay_timer.setSingleShot(True)
        self._lay_timer.setInterval(0)
        self._lay_timer.timeout.connect(self._relayout)
        self.start: Optional[QWidget] = None            # tuval boşken görünen karşılama (ana pencere verir)
        self._build_bars()
        self.scene.changed.connect(lambda _r: self._lay_timer.start())
        self._reset_view()
        self._sel_changed()
        self._flow_changed()

    # -- yüzen çubuklar ------------------------------------------------------------
    def _build_bars(self):
        """Alt çubuk (ekle/çalıştır), seçim çubuğu, yakınlaştırma çubuğu ve mini harita."""
        self.dock = FloatingBar(self, "capsule", margins=(7, 7, 7, 7), spacing=2)
        self.dock_buttons = {}
        for key, ico, text, tip in (
                ("files", "file_plus", "Dosya ekle", "PDF, resim, Word, UDF, e-posta… ekler (Ctrl+O)"),
                ("folder", "folder", "Klasör ekle", "Bir klasörü içindeki PDF ve fotoğraflarla tuvale koyar"),
                ("group", "group", "Grupla", "Seçili belgeleri bir çerçevede toplar (Ctrl+G)"),
                ("step", "step", "Adım ekle", "Otomasyon adımı ekler; adımları kablolarla bağlayın"),
                ("flows", "list", "Hazır akış", "Örnek ve kayıtlı akışlar; kendi akışınızı oluşturun")):
            b = QToolButton()
            b.setObjectName("dockBtn")
            b.setIcon(icon(ico))
            b.setIconSize(QSize(26, 26))
            b.setText(text)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setMinimumWidth(86)
            if key != "step":
                b.clicked.connect(lambda _=False, k=key: self.action.emit(k))
            self.dock_buttons[key] = self.dock.add(b)
        self.btn_step = self.dock_buttons["step"]
        self.run_sep = self.dock.add_separator()
        self.btn_run = QPushButton(icon("play", "on_accent"), "Akışı çalıştır")
        self.btn_run.setObjectName("runBtn")
        self.btn_run.setIconSize(QSize(20, 20))
        self.btn_run.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_run.setToolTip("Bağlı belgeleri adımlardan geçirir (F5). Özgün dosyalar değişmez.")
        self.btn_run.clicked.connect(lambda: self.action.emit("run"))
        self.dock.add(self.btn_run)

        self.sel_bar = FloatingBar(self, "propBar", margins=(6, 5, 6, 5), spacing=2)
        self.lbl_count = QLabel("")
        self.lbl_count.setObjectName("selCount")
        self.sel_bar.add(self.lbl_count)
        self.buttons = {}
        for key, ico, text, tip in (
                ("edit", "edit_text", "Düzenle", "Düzenleyicide aç (çift tık ya da Enter)"),
                ("compare", "compare", "Yan yana", "İki belgeyi yan yana aç"),
                ("diff", "search", "Farkları bul", "İki sürüm arasında değişen yazı, ölçü ve çizimleri işaretler"),
                ("merge", "merge", "Birleştir", "Tuvaldeki sırayla tek PDF'te birleştir…"),
                ("redact", "redact", "Toplu gizle", "Bir belgede gizlediğiniz yeri diğerlerinde de gizler (Ctrl+Shift+X)"),
                ("rotate", "rotate_cw", "Döndür", "Bütün sayfaları sağa döndürür"),
                ("save", "save", "Kaydet", "Değişen belgeleri kaydeder (Ctrl+S)"),
                ("inside", "images", "İçini aç", "Klasördekileri gösterir; seçip döndürebilirsiniz (çift tık)"),
                ("cards", "desk", "Kartlara aç", "Klasördeki dosyaları tuvalde tek tek kart olarak açar"),
                ("setup", "sliders", "Ayarla", "Adımın ayarları (çift tık)"),
                ("close", "close", "Kapat", "Tuvalden kaldırır; dosya silinmez (Del)"),
                ("remove", "trash", "Adımı sil", "Seçili adımları siler (Del)")):
            b = QToolButton()
            b.setObjectName("selBtn")
            b.setIcon(icon(ico))
            b.setIconSize(QSize(19, 19))
            b.setText(text)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.action.emit(k))
            self.buttons[key] = self.sel_bar.add(b)

        self.zoom_bar = FloatingBar(self, "propBar", margins=(5, 5, 5, 5), spacing=0)
        self.zoom_bar.add_button("minus", "Uzaklaştır", lambda _=False: self.canvas.zoom_by(1 / 1.25))
        self.btn_zoom = QToolButton()
        self.btn_zoom.setObjectName("zoomBtn")
        self.btn_zoom.setToolTip("Gerçek boyuta dön (Ctrl+1)")
        self.btn_zoom.clicked.connect(lambda _=False: self.set_zoom(1.0))
        self.zoom_bar.add(self.btn_zoom)
        self.zoom_bar.add_button("plus", "Yakınlaştır", lambda _=False: self.canvas.zoom_by(1.25))
        self.zoom_bar.add_button("fit_page", "Tümünü sığdır (Ctrl+0)", lambda _=False: self.fit())
        self.zoom_bar.add_button("grid", "Kartları ızgaraya diz", lambda _=False: self.arrange())
        self.minimap = _MiniMap(self)
        self.lbl_hint = QLabel("Boş yerde sürükle: seç  ·  Tekerlek: yakınlaştır\nBoşluk + sürükle: kaydır  ·  Çift tık: aç", self)
        self.lbl_hint.setObjectName("deskHint")
        self.lbl_hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_start(self, w: QWidget):
        """Boş tuvalde gösterilecek karşılama bileşeni."""
        self.start = w
        w.setParent(self)
        self._lay_timer.start()

    def is_empty(self) -> bool:
        return not self.cards and not self.nodes

    def view_rect(self) -> QRectF:
        """Ekranda görünen sahne alanı."""
        return self.canvas.mapToScene(self.canvas.viewport().rect()).boundingRect()

    def _clear_area(self) -> QRectF:
        """Çubukların örtmediği görünüm alanı (görünüm noktası)."""
        vp = self.canvas.viewport()
        return QRectF(28, 62, max(80, vp.width() - 56), max(80, vp.height() - 62 - self.dock.sizeHint().height() - 30))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._relayout()

    def _relayout(self):
        """Yüzen parçaları yerleştirir. Seçim çubuğu seçili kartların hemen üstünde durur."""
        if not hasattr(self, "lbl_hint"):
            return
        W, H = self.width(), self.height()
        self.dock.fit()
        self.dock.move((W - self.dock.width()) // 2, H - self.dock.height() - 18)
        self.zoom_bar.fit()
        side = (W - self.dock.width()) // 2             # alt çubuğun yanında kalan yer
        up = 0 if side > self.zoom_bar.width() + 28 else self.dock.height() + 10
        self.zoom_bar.move(W - self.zoom_bar.width() - 16, H - self.zoom_bar.height() - 18 - up)
        self.lbl_hint.adjustSize()
        self.lbl_hint.setVisible(side > self.lbl_hint.width() + 30 and not self.is_empty())
        self.lbl_hint.move(18, H - self.lbl_hint.height() - 20)
        c = self.content_rect()
        shown = not c.isNull() and not self.view_rect().contains(c.adjusted(8, 8, -8, -8)) and H > 420
        self.minimap.setVisible(shown)
        if shown:
            self.minimap.move(W - self.minimap.width() - 16, self.zoom_bar.y() - self.minimap.height() - 10)
            self.minimap.update()
        if self.start is not None:
            self.start.setVisible(self.is_empty())
            w = min(W, 620)
            self.start.setGeometry((W - w) // 2, 0, w, max(0, H - self.dock.height() - 26))
        self._place_sel_bar()
        for b in (self.dock, self.zoom_bar, self.minimap, self.sel_bar):
            b.raise_()

    def _place_sel_bar(self):
        items = [c for c in self.cards.values() if c.isSelected()] + self.selected_nodes()
        if not items or self.canvas.busy or self.canvas._wire:
            self.sel_bar.hide()
            return
        r = self.content_rect(items)
        r.setTop(min(it.scene_rect().top() + (it.page_rect().top() if isinstance(it, DocCard) else
                                                    -12 if isinstance(it, FolderCard) else 0) for it in items))
        for g in self.groups():                         # grubun ilk sırası seçiliyse çubuk grup adını örtmesin
            gr = g.scene_rect()
            if gr.contains(r) and r.top() - gr.top() < HEAD_H + 30:
                r.setTop(gr.top())
        v = self.canvas.mapFromScene(r).boundingRect()
        if not self.canvas.viewport().rect().intersects(v):
            self.sel_bar.hide()
            return
        style = Qt.ToolButtonStyle.ToolButtonTextBesideIcon if self.width() > 820 else Qt.ToolButtonStyle.ToolButtonIconOnly
        for b in self.buttons.values():
            b.setToolButtonStyle(style)
        self.sel_bar.fit(self.width() - 16)
        w, h = self.sel_bar.width(), self.sel_bar.height()
        x = min(max(8, v.center().x() - w // 2), self.width() - w - 8)
        y = v.top() - h - 14
        if y < 8:                                       # üstte yer yok: seçimin altına, o da yoksa en üste
            y = v.bottom() + 12 if v.bottom() + 12 + h < self.dock.y() - 6 else 8
        self.sel_bar.move(x, min(y, self.dock.y() - h - 8))
        self.sel_bar.show()

    def mark_target(self):
        """Sürüklenen kartların gireceği grubu vurgular (bırakınca söner)."""
        moving = [c.scene_rect().center() for c in self.cards.values() if c.isSelected()] \
            if self.canvas.busy and isinstance(self.scene.mouseGrabberItem(), DocCard) else []
        for g in self.groups():
            on = any(g.scene_rect().contains(q) for q in moving)
            if on != g.target:
                g.target = on
                g.update()

    # -- görünüm -----------------------------------------------------------------
    def _reset_view(self):
        c = self.canvas
        c.resetTransform()
        c.centerOn(0, 0)                                 # kaydırma çubukları sabit; konum dönüşümle taşınır
        self._show_point(QPointF(-40, -76))

    def _show_point(self, p: QPointF):
        """Sahne noktasını sol üst köşeye getirir."""
        d = self.canvas.mapToScene(0, 0) - p
        self.canvas.translate(d.x(), d.y())
        self._zoom_label()

    def _zoom_label(self):
        self.btn_zoom.setText(f"%{round(self.canvas.zoom() * 100)}")
        self._lay_timer.start()

    def set_zoom(self, z: float):
        self.canvas.zoom_by(z / self.canvas.zoom())

    def content_rect(self, items=None) -> QRectF:
        r = QRectF()
        for it in (items if items is not None else list(self.cards.values()) + list(self.nodes.values()) + self.groups()):
            r = it.scene_rect() if r.isNull() else r.united(it.scene_rect())
        return r

    def fit(self):
        r = self.content_rect()
        if r.isNull():
            self._reset_view()
            return
        area = self._clear_area()
        r.adjust(-8, -8, 8, 8)
        z = min(1.0, max(ZOOM_MIN, min(area.width() / r.width(), area.height() / r.height())))
        self.canvas.scale(z / self.canvas.zoom(), z / self.canvas.zoom())
        c = self.canvas.mapToScene(area.center().toPoint()) - r.center()
        self.canvas.translate(c.x(), c.y())
        self._zoom_label()

    def ensure_items_visible(self, items):
        r = self.content_rect(items)
        vis = self.canvas.mapToScene(self._clear_area().toRect()).boundingRect()
        if not vis.contains(r):
            self.fit()

    def ensure_visible(self, sessions, whole: bool = True):
        """Bu belgelerin kartları görünmüyorsa tümünü sığdırır. whole=False: birinin ucu görünse yeter,
        böylece düzenleyiciden dönünce kullanıcının yakınlaştırması bozulmaz."""
        vis = self.canvas.mapToScene(self._clear_area().toRect()).boundingRect()
        cards = [self.cards[id(s)] for s in sessions if id(s) in self.cards]
        if cards and not (all(vis.contains(c.scene_rect()) for c in cards) if whole else
                          any(vis.intersects(c.scene_rect()) for c in cards)):
            self.fit()

    # -- belgeler -------------------------------------------------------------------
    def sync(self, sessions, active):
        """Kartları oturum listesiyle eşler (ana pencere her değişiklikte çağırır)."""
        live = {id(s) for s in sessions}
        for k in [k for k in self.cards if k not in live]:
            c = self.cards.pop(k)
            self._saved[path_key(c.session.path)] = [c.pos().x(), c.pos().y()]
            key = self.key_of(c)
            if not any(path_key(o.session.path) == key[4:] for o in self.cards.values()):
                self.wires = [w for w in self.wires if w[0] != key]      # belge kapatıldı
            self.scene.removeItem(c)
            c.deleteLater()
            self.touch()
        for s in sessions:
            c = self.cards.get(id(s))
            if c is None:
                c = DocCard(s)
                saved = self._saved.get(path_key(s.path))
                if self.next_pos is not None:
                    c.setPos(self._free_spot(self.next_pos))
                elif saved is not None and not self._busy(QRectF(saved[0], saved[1], CARD_W, CARD_H)):
                    c.setPos(QPointF(*saved))
                else:
                    c.setPos(self._free_spot(QPointF(0, 0)))
                self.scene.addItem(c)
                self.cards[id(s)] = c
                self.touch()
            c.active = s is active
            c.setToolTip(s.path)
            c.update()
        if self.isVisible():
            self.load_thumbs()
        self._sel_changed()

    def load_thumbs(self):
        for c in self.cards.values():
            pdf = c.session.pdf
            key = (pdf.layout_rev, pdf.page_rev(0), c.session.mark_rev)
            if c.key != key and pdf.page_count:
                c.key = key
                self._pool.start(_ThumbTask(self._sig, c.session, key))

    def _on_thumb(self, session, key, img):
        c = self.cards.get(id(session))
        if c is None or c.key != key or img.isNull():
            return
        c.pm = QPixmap.fromImage(img)
        try:
            c.page = session.pdf.page_size(0)
        except Exception:
            return
        c.update()

    def showEvent(self, e):
        super().showEvent(e)
        self.load_thumbs()
        for f in self.folder_cards():                      # klasör bu arada değişmiş olabilir
            f.rescan()

    def _busy(self, r: QRectF) -> bool:
        return any(c.scene_rect().adjusted(-6, -6, 6, 6).intersects(r)
                   for c in list(self.cards.values()) + list(self.nodes.values()))

    def _free_spot(self, origin: QPointF) -> QPointF:
        cols = 6
        for i in range(5000):
            p = origin + QPointF((i % cols) * (CARD_W + GAP), (i // cols) * (CARD_H + GAP))
            if not self._busy(QRectF(p.x(), p.y(), CARD_W, CARD_H)):
                return p
        return origin

    # -- seçim --------------------------------------------------------------------------
    @staticmethod
    def _reading_order(cards):
        """Soldan sağa, yukarıdan aşağıya (yarım kart boyu aynı satır sayılır)."""
        rows: List[list] = []
        for c in sorted(cards, key=lambda c: c.pos().y()):
            if rows and c.pos().y() - rows[-1][0].pos().y() < CARD_H / 2:
                rows[-1].append(c)
            else:
                rows.append([c])
        return [c for r in rows for c in sorted(r, key=lambda c: c.pos().x())]

    def selected(self) -> list:
        return [c.session for c in self._reading_order([c for c in self.cards.values() if c.isSelected()])]

    def select(self, sessions):
        self.scene.blockSignals(True)
        for c in self.cards.values():
            c.setSelected(c.session in sessions)
        for n in self.nodes.values():
            n.setSelected(False)
        self.sel_wire = None
        self.scene.blockSignals(False)
        self._sel_changed()
        self.canvas.viewport().update()

    def select_all(self):
        self.select([c.session for c in self.cards.values()])

    def _sel_changed(self):
        """Seçim çubuğunda yalnız o an işe yarayan düğmeler durur."""
        n = sum(c.isSelected() for c in self.cards.values())
        nodes = self.selected_nodes()
        k, folders = len(nodes), [x for x in nodes if isinstance(x, FolderCard)]
        one = len(folders) == 1 and k == 1 and not n and bool(folders[0].params.get("folder"))
        same = k > 0 and len(folders) == k                 # yalnız klasör kartları seçili
        self.buttons["remove"].setText("Kaldır" if same else "Adımı sil")
        self.buttons["remove"].setToolTip("Tuvalden kaldırır; klasör ve dosyalar silinmez (Del)" if same
                                          else "Seçili adımları siler (Del)")
        self.lbl_count.setText(f"{n + k} seçili")
        for key, on in dict(edit=n == 1 and not k, compare=n == 2 and not k, diff=n == 2 and not k, merge=n >= 2 and not k, redact=n > 0 and not k,
                            rotate=n > 0 and not k, save=n > 0 and not k, close=n > 0 and not k,
                            inside=one, cards=one, setup=k == 1 and not n and not one, remove=k > 0 and not n).items():
            self.buttons[key].setVisible(on)
        self._lay_timer.start()

    # -- düzen ------------------------------------------------------------------------------
    def touch(self):
        self._save_timer.start()

    def groups(self) -> List[GroupFrame]:
        return [i for i in self.scene.items() if isinstance(i, GroupFrame)]

    def _remember(self):
        self._undo_layout = self.to_state()

    def can_undo_layout(self) -> bool:
        return self._undo_layout is not None

    def undo_layout(self):
        if self._undo_layout is not None:
            st, self._undo_layout = self._undo_layout, None
            self.load_state(st)
            self.touch()

    def _move_cards(self, targets):
        """targets: (kart, yeni konum). Kısa bir animasyonla taşır."""
        if self._anim is not None:
            self._anim.stop()
        g = QParallelAnimationGroup(self)
        for c, p in targets:
            a = QPropertyAnimation(c, b"pos", g)
            a.setDuration(200)
            a.setEndValue(p)
            a.setEasingCurve(QEasingCurve.Type.OutCubic)
            g.addAnimation(a)
        g.finished.connect(self.touch)
        self._anim = g
        g.start()

    @staticmethod
    def _grid(cards, origin: QPointF, cols: int):
        return [(c, origin + QPointF((i % cols) * (CARD_W + GAP), (i // cols) * (CARD_H + GAP)))
                for i, c in enumerate(cards)]

    def _columns(self, n: int) -> int:
        return max(1, min(n, round((n * 1.9) ** 0.5)))    # geniş ekrana yakın oran

    def arrange(self, by_name: bool = False):
        """Gruplanmamış kartları ızgaraya dizer; grupların içi kendi içinde dizilir."""
        self._remember()
        todo, moves = set(self.cards.values()), []
        right = self.content_rect(list(self.nodes.values()))      # kartlar adımların üstüne gelmesin
        for g in self.groups():
            inside = [c for c in g.cards() if c in todo]
            todo.difference_update(inside)
            inside = sorted(inside, key=lambda c: c.session.title.lower()) if by_name else self._reading_order(inside)
            r = g.scene_rect()
            cols = max(1, int((r.width() - 20 + GAP) // (CARD_W + GAP)))
            moves += self._grid(inside, r.topLeft() + QPointF(20, HEAD_H + 16), cols)
            if inside:                                      # kartlar sığmıyorsa çerçeve uzar
                need = HEAD_H + 32 + -(-len(inside) // cols) * (CARD_H + GAP) - GAP
                g.set_scene_rect(QRectF(r.x(), r.y(), r.width(), max(r.height(), need)))
            right = g.scene_rect() if right.isNull() else right.united(g.scene_rect())
        rest = sorted(todo, key=lambda c: c.session.title.lower()) if by_name else self._reading_order(todo)
        if rest:
            origin = QPointF(0, 0) if right.isNull() else QPointF(right.left(), right.bottom() + GAP * 2)
            moves += self._grid(rest, origin, self._columns(len(rest)))
        self._finish_arrange(moves)

    def arrange_by_folder(self):
        """Her klasör için bir grup çerçevesi; boşta kalan eski gruplar kaldırılır."""
        self._remember()
        folders: Dict[str, list] = {}
        for c in sorted(self.cards.values(), key=lambda c: c.session.title.lower()):
            folders.setdefault(os.path.dirname(path_key(c.session.path)), []).append(c)
        for g in self.groups():
            self._drop_group(g)
        flow = self.content_rect(list(self.nodes.values()))
        moves, x, y, row_h = [], 0.0, 0.0 if flow.isNull() else flow.bottom() + GAP * 2, 0.0
        for i, (_k, cards) in enumerate(sorted(folders.items())):
            cols = self._columns(len(cards))
            rows = -(-len(cards) // cols)
            w = cols * (CARD_W + GAP) - GAP + 40
            h = HEAD_H + 32 + rows * (CARD_H + GAP) - GAP
            if x and x + w > 2200:
                x, y, row_h = 0.0, y + row_h + GAP * 2, 0.0
            name = os.path.basename(os.path.dirname(os.path.abspath(cards[0].session.path))) or "Klasör"
            self._add_group(QRectF(x, y, w, h), name, GROUP_COLORS[i % len(GROUP_COLORS)])
            moves += self._grid(cards, QPointF(x + 20, y + HEAD_H + 16), cols)
            x, row_h = x + w + GAP * 2, max(row_h, h)
        self._finish_arrange(moves)

    def _finish_arrange(self, moves):
        self._move_cards(moves)
        QTimer.singleShot(230, self.fit)

    # -- gruplar --------------------------------------------------------------------------------
    def _add_group(self, rect, title, color, gid="") -> GroupFrame:
        g = GroupFrame(rect, title, color, gid)
        g.changed.connect(self.touch)
        self.scene.addItem(g)
        self.touch()
        return g

    def group_selected(self, title: str = "Yeni grup") -> Optional[GroupFrame]:
        cards = [c for c in self.cards.values() if c.isSelected()]
        if not cards:
            return None
        self._remember()
        r = self.content_rect(cards).adjusted(-20, -HEAD_H - 16, 20, 20)
        return self._add_group(r, title, GROUP_COLORS[len(self.groups()) % len(GROUP_COLORS)])

    def add_group_at(self, p: QPointF, title: str = "Yeni grup") -> GroupFrame:
        self._remember()
        return self._add_group(QRectF(p.x(), p.y(), 2 * (CARD_W + GAP) + 12, CARD_H + HEAD_H + 36), title,
                               GROUP_COLORS[len(self.groups()) % len(GROUP_COLORS)])

    def remove_group(self, g: GroupFrame):
        """Yalnız çerçeve kalkar; belgeler yerinde ve açık kalır."""
        self._remember()
        self._drop_group(g)
        self.touch()

    def _drop_group(self, g: GroupFrame):
        self.wires = [w for w in self.wires if w[0] != f"grp:{g.gid}"]
        self.scene.removeItem(g)

    # -- otomasyon akışı -------------------------------------------------------------------------
    @staticmethod
    def key_of(it) -> str:
        if isinstance(it, DocCard):
            return "doc:" + path_key(it.session.path)
        return f"grp:{it.gid}" if isinstance(it, GroupFrame) else f"node:{it.nid}"

    def item_of(self, key: str):
        kind, _, k = key.partition(":")
        if kind == "node":
            return self.nodes.get(k)
        if kind == "grp":
            return next((g for g in self.groups() if g.gid == k), None)
        return next((c for c in self.cards.values() if path_key(c.session.path) == k), None)

    @staticmethod
    def has_out(it) -> bool:
        return not isinstance(it, StepNode) or it.spec.has_out

    @staticmethod
    def out_point(it) -> QPointF:
        r = it.page_rect().translated(it.pos()) if isinstance(it, DocCard) else it.scene_rect()
        return QPointF(r.right() + (5 if isinstance(it, DocCard) else 0), r.center().y())

    def port_items(self) -> list:
        """Bağlantı noktası görünen öğeler: adım yokken kart ve gruplar sade kalır."""
        if not self.has_steps():
            return []
        return list(self.nodes.values()) + list(self.cards.values()) + self.groups()

    def wire_path(self, w) -> Optional[QPainterPath]:
        a, b = self.item_of(w[0]), self.nodes.get(w[1])
        return _curve(self.out_point(a), b.in_point()) if a is not None and b is not None else None

    def wire_at(self, p: QPointF, tol: float):
        s = QPainterPathStroker()
        s.setWidth(tol * 2)
        for w in reversed(self.wires):
            path = self.wire_path(w)
            if path is not None and s.createStroke(path).contains(p):
                return w
        return None

    def has_steps(self) -> bool:
        """Klasör kartı tek başına akış sayılmaz."""
        return any(not isinstance(n, FolderCard) for n in self.nodes.values())

    def folder_cards(self) -> List[FolderCard]:
        return [n for n in self.nodes.values() if isinstance(n, FolderCard)]

    def add_folder_card(self, folder: str, pos: Optional[QPointF] = None) -> FolderCard:
        """Klasörü tuvale koyar (pos yoksa var olanların sağına)."""
        self._remember()
        if pos is None:
            r = self.content_rect()
            pos = QPointF(0, 12) if r.isNull() else QPointF(r.right() + GAP * 2, r.top() + 12)
        return self.add_node("folder", pos, dict(folder=folder, what="all"))

    def add_flow(self, flow: dict, pos: QPointF, sources=()) -> List[StepNode]:
        """Hazır akışı bağlı ekler; girişi boş kalan ilk adımlara `sources` bağlanır."""
        self._remember()
        new = [make_node(n["kind"], n["params"]) for n in flow["nodes"]]
        x0, y0 = min(n["pos"][0] for n in flow["nodes"]), min(n["pos"][1] for n in flow["nodes"])
        spots = [QPointF(n["pos"][0] - x0, n["pos"][1] - y0) for n in flow["nodes"]]
        while any(self._busy(QRectF(pos + s, x.scene_rect().size())) for s, x in zip(spots, new)):
            pos = pos + QPointF(0, 40)
        for s, x in zip(spots, new):
            x.setPos(pos + s)
            self.scene.addItem(x)
            self.nodes[x.nid] = x
        for a, b in flow["wires"]:
            self.connect_wire(self.key_of(new[a]), new[b].nid)
        fed = {b for _a, b in flow["wires"]}
        for i, x in enumerate(new):
            if i not in fed and x.spec.has_in:
                for key in sources:
                    self.connect_wire(key, x.nid)
        self._flow_changed()
        return new

    def flow_of(self, nodes) -> dict:
        """Bu adımların (ve onlara kabloyla bağlı adımların) saklanabilir kopyası; belge ve grup bağlantıları girmez."""
        links = [(a[5:], b) for a, b in self.wires if a.startswith("node:")]
        ids, todo = set(), [n.nid for n in nodes]
        while todo:
            n = todo.pop()
            if n not in ids:
                ids.add(n)
                todo += [b for a, b in links if a == n] + [a for a, b in links if b == n]
        seq = [n for n in self.nodes.values() if n.nid in ids]
        at = {n.nid: i for i, n in enumerate(seq)}
        return dict(nodes=[dict(kind=n.kind, params=copy.deepcopy(n.params), pos=[n.pos().x(), n.pos().y()]) for n in seq],
                    wires=[[at[a], at[b]] for a, b in links if a in at])

    def _flow_changed(self):
        self.btn_run.setVisible(self.has_steps())
        self.run_sep.setVisible(self.has_steps())
        self._lay_timer.start()
        for n in self.nodes.values():
            n.status, n.bad = "", False
            n.refresh()
        self.canvas.viewport().update()
        self.touch()

    def add_node(self, kind: str, pos: QPointF, params=None, source: str = "") -> StepNode:
        n = make_node(kind, params)
        while self._busy(QRectF(pos.x(), pos.y(), *n.scene_rect().size().toTuple())):
            pos = pos + QPointF(0, 40)
        n.setPos(pos)
        self.scene.addItem(n)
        self.nodes[n.nid] = n
        if source:
            self.connect_wire(source, n.nid)
        self._flow_changed()
        return n

    def connect_wire(self, src: str, nid: str) -> str:
        """Bağlar; kurulamıyorsa nedenini döner."""
        a, b = self.item_of(src), self.nodes.get(nid)
        if a is None or b is None or a is b:
            return ""
        if not b.spec.has_in:
            return f"'{b.spec.title}' adımının girişi yok, akışın başında durur."
        if not self.has_out(a):
            return f"'{a.spec.title}' akışın sonudur."
        if (src, nid) in self.wires:
            return ""
        todo, seen = [nid], set()                          # b'den a'ya yol varsa döngü olur
        while todo:
            n = todo.pop()
            if f"node:{n}" == src:
                return "Bu bağlantı akışı döngüye sokar."
            if n not in seen:
                seen.add(n)
                todo += [d for s, d in self.wires if s == f"node:{n}"]
        self.wires.append((src, nid))
        self._flow_changed()
        return ""

    def remove_wire(self, w):
        self._remember()
        self.wires = [x for x in self.wires if x != w]
        self.sel_wire = None
        self._flow_changed()

    def remove_nodes(self, nodes):
        self._remember()
        for n in nodes:
            self.nodes.pop(n.nid, None)
            self.wires = [w for w in self.wires if w[1] != n.nid and w[0] != f"node:{n.nid}"]
            self.scene.removeItem(n)
        self._flow_changed()

    def selected_nodes(self) -> List[StepNode]:
        return [n for n in self.nodes.values() if n.isSelected()]

    def delete_flow_selection(self) -> bool:
        """Seçili kablo ya da adımları siler; sildiyse True (belgelere dokunulmaz)."""
        if self.sel_wire is not None:
            self.remove_wire(self.sel_wire)
            return True
        nodes = self.selected_nodes()
        if nodes:
            self.remove_nodes(nodes)
        return bool(nodes)

    def flow_inputs(self, nid: str) -> List[str]:
        """Adıma bağlı kaynaklar, tuvaldeki yerlerine göre yukarıdan aşağıya."""
        keys = [s for s, d in self.wires if d == nid and self.item_of(s) is not None]
        return sorted(keys, key=lambda k: (self.item_of(k).pos().y(), self.item_of(k).pos().x()))

    def reading_order(self, cards):
        return self._reading_order(cards)

    # -- saklama -----------------------------------------------------------------------------------
    def to_state(self) -> dict:
        pos = dict(self._saved)
        for c in self.cards.values():
            k = path_key(c.session.path)
            pos.pop(k, None)                               # en son kullanılan sona
            pos[k] = [round(c.pos().x(), 1), round(c.pos().y(), 1)]
        return dict(v=2, pos=dict(list(pos.items())[-STATE_MAX:]),
                    groups=[dict(id=g.gid, rect=[round(v, 1) for v in g.scene_rect().getRect()], title=g.title, color=g.color)
                            for g in reversed(self.groups())],
                    flow=dict(nodes=[n.to_dict() for n in self.nodes.values()], wires=[list(w) for w in self.wires]))

    def load_state(self, d: dict):
        try:
            pos = {str(k): [float(v[0]), float(v[1])] for k, v in d.get("pos", {}).items()}
            groups = [(QRectF(*[float(v) for v in g["rect"]]), str(g["title"]), str(g["color"]), str(g.get("id", "")))
                      for g in d.get("groups", [])]
            if d.get("v") != 2:                              # eski kayıt: kartlar biraz uzadı, çerçeve de uzasın
                for g in groups:
                    g[0].adjust(0, 0, 0, 26)
            flow = d.get("flow") or {}
            nodes = []
            for n in flow.get("nodes", []):
                if n["kind"] in wf.KINDS:
                    it = make_node(n["kind"], n["params"], str(n["id"]))     # özet üretimi bozuk ayarı yakalar
                    it.setPos(QPointF(float(n["pos"][0]), float(n["pos"][1])))
                    nodes.append(it)
            wires = [(str(a), str(b)) for a, b in flow.get("wires", [])]
        except (TypeError, ValueError, KeyError, IndexError, AttributeError):
            return                                          # bozuk kayıt: varsayılan yerleşim
        self._saved = pos
        for g in self.groups():
            self.scene.removeItem(g)
        for g in groups:
            self._add_group(*g)
        for n in list(self.nodes.values()):
            self.scene.removeItem(n)
        self.nodes = {n.nid: n for n in nodes}
        for n in nodes:
            self.scene.addItem(n)
        self.wires = [w for w in wires if w[1] in self.nodes]
        self.sel_wire = None
        self._flow_changed()
        for c in self.cards.values():
            p = pos.get(path_key(c.session.path))
            if p is not None:
                c.setPos(QPointF(*p))

    def event(self, e):
        if e.type() == QEvent.Type.PaletteChange and hasattr(self, "canvas"):
            self.canvas.viewport().update()
        return super().event(e)

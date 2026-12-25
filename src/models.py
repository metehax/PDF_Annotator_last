"""
models.py
=========
PDF İşaretleme Aracı — veri modeli katmanı.

Bu modül; PDF üzerine konan işaretlerin (annotation) nesne modelini, resim
yerleştirme ve filigran yapılandırmasını, araç durumunu (ToolState), aktif
bir PDF oturumunun tüm durumunu (DocumentSession) ve Qt'nin yerleşik
QUndoStack mimarisine bağlı komut (QUndoCommand) sınıflarını içerir.

Tasarım ilkeleri:
    * Koordinatlar HER ZAMAN PDF puntosu (72 dpi) cinsindendir; ekran/ölçek
      dönüşümü görünüm (views.py) katmanında yapılır.
    * Her Annotation dört şeyi bilir: create_item() (Qt sahne nesnesi),
      apply_to_page() (PyMuPDF'e kalıcı yazma), translate() (taşıma) ve
      to_dict()/from_dict() (JSON proje serileştirme).
    * Yeniden boyutlandırılabilen türler (Şekil, Vurgu, Sansür, Metin,
      Resim, Numara) ayrıca get_rect()/set_rect() sağlar; gizmo.py bu arayüz
      üzerinden 8 noktalı kulpları çizer.
    * Geçmiş (undo/redo) işlemleri, DocumentSession.undo_stack (QUndoStack)
      üzerinden QUndoCommand alt sınıflarıyla yürütülür.
"""

from __future__ import annotations

import copy
import math
import re
import os
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

import pymupdf as fitz

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush, QColor, QFont, QImage, QPainter, QPainterPath, QPainterPathStroker, QPen, QPixmap, QTransform,
    QUndoCommand, QUndoStack,
)
from PySide6.QtWidgets import (
    QGraphicsEllipseItem, QGraphicsItem, QGraphicsItemGroup, QGraphicsPathItem,
    QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsSimpleTextItem,
)

RENDER_SCALE = 2.0          # Sayfa render çözünürlük çarpanı (ekran önizleme)
LRU_CACHE_SIZE = 10          # PDFDocument render önbelleğinin tutacağı sayfa sayısı


# ---------------------------------------------------------------------------
# Küçük yardımcılar
# ---------------------------------------------------------------------------
def qcolor_to_fitz(color: Optional[QColor]) -> Optional[Tuple[float, float, float]]:
    if color is None:
        return None
    return (color.redF(), color.greenF(), color.blueF())


def color_to_hex_alpha(color: QColor) -> str:
    """#RRGGBBAA biçiminde, alfa dahil geri döndürülebilir string."""
    return color.name(QColor.NameFormat.HexArgb)


def color_from_hex_alpha(s: str) -> QColor:
    return QColor(s)


def number_to_color(n: int, saturation: int = 200, value: int = 225) -> QColor:
    """Her numaraya HER ZAMAN aynı, birbirinden ayırt edilebilir bir renk
    üretir (altın açı / golden-angle hue dağılımı). Saf bir n->renk
    fonksiyonu olduğundan iki farklı PDF'te bile aynı numara her zaman aynı
    rengi alır; karşılaştırma modunda ekstra bir eşleme mekanizması gerekmez.
    """
    hue = int((n * 137.508) % 360)
    c = QColor()
    c.setHsv(hue, saturation, value)
    return c


DASHES = {"dash": (3.5, 2.6), "dot": (0.05, 2.1)}      # çizgi kalınlığının katı (Qt'nin beklediği birim)


def dash_pdf(dash: str, width: float) -> Optional[str]:
    """PDF kesik çizgi deseni; düz çizgide None."""
    return "[" + " ".join(f"{k * max(0.3, width):.2f}" for k in DASHES[dash]) + "] 0" if dash in DASHES else None


def arrow_wing_points(p1, p2, size: float = 12.0, angle_deg: float = 28.0):
    x1, y1 = p1
    x2, y2 = p2
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy) or 1e-6
    back = (-dx / length, -dy / length)
    ang = math.radians(angle_deg)

    def rot(vx, vy, theta):
        return (vx * math.cos(theta) - vy * math.sin(theta),
                vx * math.sin(theta) + vy * math.cos(theta))

    w1 = rot(*back, ang)
    w2 = rot(*back, -ang)
    return ((x2 + w1[0] * size, y2 + w1[1] * size),
            (x2 + w2[0] * size, y2 + w2[1] * size))


def catmull_rom_to_beziers(points: List[Tuple[float, float]]
                            ) -> List[Tuple[Tuple[float, float], Tuple[float, float],
                                             Tuple[float, float], Tuple[float, float]]]:
    """Bir nokta dizisini (serbest çizim) düzgün bir eğriye dönüştürür.

    Uniform Catmull-Rom eğrisini, her ardışık nokta çifti için bir kübik
    Bézier segmentine çevirir (klasik 1/6 teğet formülü). Sonuç, hem Qt
    sahnesinde (QPainterPath.cubicTo) hem de PyMuPDF'e yazarken
    (page.draw_bezier) doğrudan kullanılabilir — böylece ekranda görünen
    çizgi ile PDF'e gömülen çizgi birebir aynı şekli alır.

    En az 3 nokta gerektirir; daha azı için None döner (çağıran taraf düz
    çizgiye / tek noktaya düşer).
    """
    n = len(points)
    if n < 3:
        return []
    pts = [points[0]] + list(points) + [points[-1]]
    segments = []
    for i in range(1, len(pts) - 2):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]
        c1 = (p1[0] + (p2[0] - p0[0]) / 6.0, p1[1] + (p2[1] - p0[1]) / 6.0)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6.0, p2[1] - (p3[1] - p1[1]) / 6.0)
        segments.append((p1, c1, c2, p2))
    return segments


# ---------------------------------------------------------------------------
# Sayfaya yazma yerleşimi (döndürülmüş / kırpılmış sayfalar)
# ---------------------------------------------------------------------------
class PagePlacement:
    """İşaretlerin GÖRÜNEN sayfa koordinatlarını, döndürmesi geçici olarak kaldırılmış
    sayfanın koordinatlarına çevirir. `rot`: metin/resmin sayfada dik görünmesi için gereken açı."""

    def __init__(self, matrix=None, rot: int = 0, visible: Optional["fitz.Rect"] = None):
        self.matrix = matrix
        self.rot = rot
        self.visible = visible                  # görünen sayfa alanı

    def pt(self, x: float, y: float) -> "fitz.Point":
        p = fitz.Point(x, y)
        return p * self.matrix if self.rot else p

    def rect(self, r) -> "fitz.Rect":
        if isinstance(r, QRectF):
            r = (r.left(), r.top(), r.right(), r.bottom())
        r = fitz.Rect(r)
        return (r * self.matrix).normalize() if self.rot else r


UPRIGHT = PagePlacement()


@contextmanager
def upright_page(page: "fitz.Page"):
    """Sayfaya yazmanın TEK doğru yolu: `with upright_page(page) as pl:`. PyMuPDF'in yazma
    işlevleri döndürülmüş (özellikle kırpılmış) sayfada yanlış yere yazar; blok boyunca
    döndürme kaldırılır, çıkışta geri konur."""
    rot = int(page.rotation) % 360
    pl = PagePlacement(fitz.Matrix(page.derotation_matrix), rot, fitz.Rect(page.rect))
    if rot:
        page.set_rotation(0)
    try:
        yield pl
    finally:
        if rot:
            page.set_rotation(rot)


# ---------------------------------------------------------------------------
# Annotation model ailesi
# ---------------------------------------------------------------------------
_ANNOTATION_REGISTRY: Dict[str, type] = {}


def _register(type_name: str):
    def deco(cls):
        cls.TYPE = type_name
        _ANNOTATION_REGISTRY[type_name] = cls
        return cls
    return deco


class Annotation:
    """Tüm işaret türlerinin ortak arayüzü."""

    TYPE: str = "base"
    comment: str = ""                  # işarete eklenen açıklama (Acrobat'ta "yorum")
    author: str = ""

    def __init__(self) -> None:
        self.uid: str = uuid.uuid4().hex

    def _meta(self) -> dict:
        """to_dict'e yalnız dolu olan ortak alanlar girer."""
        return {k: v for k, v in (("comment", self.comment), ("author", self.author)) if v}

    def _tip(self, item: QGraphicsItem) -> QGraphicsItem:
        if self.comment:
            item.setToolTip(f"{self.author}\n{self.comment}".strip())
        return item

    # -- Qt sahnesi -----------------------------------------------------
    def create_item(self) -> QGraphicsItem:
        raise NotImplementedError

    # -- PyMuPDF'e kalıcı yazma ------------------------------------------
    def apply_to_page(self, page: "fitz.Page", font_ctx, pl: "PagePlacement" = UPRIGHT) -> None:
        raise NotImplementedError

    # -- taşıma -----------------------------------------------------------
    def translate(self, dx: float, dy: float) -> None:
        raise NotImplementedError

    # -- yeniden boyutlandırma (gizmo.py bu arayüzü kullanır) --------------
    def get_rect(self) -> Optional[QRectF]:
        return None

    def set_rect(self, rect: QRectF) -> None:
        pass

    def is_resizable(self) -> bool:
        return self.get_rect() is not None

    # -- JSON proje serileştirme -------------------------------------------
    def to_dict(self) -> dict:
        raise NotImplementedError

    @staticmethod
    def from_dict(d: dict) -> "Annotation":
        cls = _ANNOTATION_REGISTRY[d["type"]]
        obj = cls._from_dict(d)
        if d["type"] != "note":            # not kendi yazarını tutar
            obj.comment, obj.author = d.get("comment", ""), d.get("author", "")
        return obj

    @classmethod
    def _from_dict(cls, d: dict) -> "Annotation":
        raise NotImplementedError


class _TextItem(QGraphicsItem):
    """Metin kutusunun ekrandaki hâli. Satırlar TextAnnotation.layout() ile yerleştirilir;
    PDF çıktısı da aynı yerleşimi kullandığından ikisi birebir örtüşür."""

    def __init__(self, ann: "TextAnnotation"):
        super().__init__()
        self._rect = QRectF(ann.rect)
        self._ann = ann
        self._lines = ann.layout()
        self._font = ann.qfont()

    def boundingRect(self) -> QRectF:
        return self._rect.adjusted(-1, -1, 1, 1)

    def shape(self) -> QPainterPath:
        p = QPainterPath()
        p.addRect(self._rect)              # yalnız harflere değil kutunun her yerine tıklanabilsin
        return p

    def paint(self, painter, option, widget=None):
        a = self._ann
        a.paint_box(painter, self._rect)
        painter.setPen(a.color)
        painter.setFont(self._font)
        k = a.size / a.FONT_PX
        for text, x, y in self._lines:
            painter.save()
            painter.translate(x, y)
            painter.scale(k, k)
            painter.drawText(QPointF(0, 0), text)
            painter.restore()


@_register("text")
class TextAnnotation(Annotation):
    """Çok satırlı metin notu: yazı tipi, punto, kalın/italik, hizalama, zemin ve çerçeve.
    auto_width: kutu en uzun satıra göre genişler (elle daraltılınca kapanır, satır kaydırılır)."""

    FONT_PX = 100                          # ekranda bu boyda çizilip ölçeklenir (kesirli punto için)

    def __init__(self, rect: QRectF, text: str, color: QColor, size: float,
                 font_family: str = "Arial", bg: Optional[QColor] = None,
                 border: Optional[QColor] = None, bold: bool = False, italic: bool = False,
                 align: str = "left", pad: float = 0.0, auto_width: bool = False):
        super().__init__()
        self.rect = QRectF(rect)
        self.text = text
        self.color = QColor(color)
        self.size = float(size)
        self.font_family = font_family
        self.bg = QColor(bg) if bg is not None else None
        self.border = QColor(border) if border is not None else None
        self.bold = bool(bold)
        self.italic = bool(italic)
        self.align = align
        self.pad = float(pad)
        self.auto_width = bool(auto_width)

    # -- yerleşim (ekran + PDF ortak) ---------------------------------------
    def _font(self):
        from fonts import font_metrics, resolve_variant
        return font_metrics(resolve_variant(self.font_family, self.bold, self.italic)[0])

    def qfont(self) -> QFont:
        from fonts import resolve_variant
        _path, bold, italic = resolve_variant(self.font_family, self.bold, self.italic)
        f = QFont(self.font_family)
        f.setPixelSize(self.FONT_PX)
        f.setBold(bold)
        f.setItalic(italic)
        f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        return f

    def _line_height(self, font) -> float:
        return self.size * max(1.15, font.ascender - font.descender)

    def _wrap(self, font) -> List[str]:
        paras = self.text.replace("\t", "    ").split("\n")
        if self.auto_width:
            return paras
        avail = max(self.size, self.rect.width() - 2 * self.pad) + 0.5
        out: List[str] = []
        for para in paras:
            line = ""
            for word in re.findall(r"\s+|\S+", para):
                if font.text_length((line + word).rstrip(), fontsize=self.size) <= avail:
                    line += word
                    continue
                if line.strip():
                    out.append(line.rstrip())
                    line = ""
                word = word.lstrip()
                while word and font.text_length(word, fontsize=self.size) > avail:
                    n = 1                    # satıra sığmayan tek sözcük harften bölünür
                    while n < len(word) and font.text_length(word[:n + 1], fontsize=self.size) <= avail:
                        n += 1
                    out.append(word[:n])
                    word = word[n:]
                line = word
            out.append(line.rstrip())
        return out

    def layout(self) -> List[Tuple[str, float, float]]:
        """[(satır, x, taban çizgisi y)] — sayfa koordinatında."""
        font = self._font()
        step = self._line_height(font)
        y = self.rect.top() + self.pad + self.size * font.ascender
        out = []
        for line in self._wrap(font):
            x = self.rect.left() + self.pad
            if self.align != "left":
                free = self.rect.width() - 2 * self.pad - font.text_length(line, fontsize=self.size)
                x += free / 2 if self.align == "center" else free
            if line:
                out.append((line, x, y))
            y += step
        return out

    def fit(self, max_right: Optional[float] = None) -> None:
        """Kutuyu içeriğe oturtur. max_right verilirse kutu sayfanın sağından taşmaz."""
        font = self._font()
        if self.auto_width:
            w = max((font.text_length(t, fontsize=self.size) for t in self._wrap(font)), default=0.0)
            w = max(self.size, w) + 2 * self.pad
            if max_right is not None and self.rect.left() + w > max_right:
                self.auto_width = False
                w = max(40.0, max_right - self.rect.left())
            self.rect.setWidth(w)
        self.rect.setHeight(len(self._wrap(font)) * self._line_height(font) + 2 * self.pad)

    def paint_box(self, painter, rect: QRectF) -> None:
        if self.bg is None and self.border is None:
            return
        painter.setBrush(QBrush(self.bg) if self.bg is not None else QBrush(Qt.BrushStyle.NoBrush))
        painter.setPen(QPen(self.border, 0.8) if self.border is not None else QPen(Qt.PenStyle.NoPen))
        painter.drawRect(rect)

    def create_item(self) -> QGraphicsItem:
        return _TextItem(self)

    def apply_to_page(self, page, font_ctx, pl=UPRIGHT) -> None:
        from fonts import resolve_variant
        path, bold, italic = resolve_variant(self.font_family, self.bold, self.italic)
        if self.bg is not None or self.border is not None:
            page.draw_rect(pl.rect(self.rect),
                           color=qcolor_to_fitz(self.border) if self.border is not None else None,
                           fill=qcolor_to_fitz(self.bg) if self.bg is not None else None,
                           width=0.8 if self.border is not None else 0,
                           fill_opacity=self.bg.alphaF() if self.bg is not None else 1)
        if path:
            safe = "".join(ch for ch in self.font_family.lower() if ch.isalnum())
            kw = dict(fontname=f"pa_{safe}{'b' if bold else ''}{'i' if italic else ''}", fontfile=path)
        elif font_ctx is not None:
            kw = dict(fontname=font_ctx[0], fontfile=font_ctx[1])
        else:
            kw = dict(fontname="helv")
        for line, x, y in self.layout():
            page.insert_text(pl.pt(x, y), line, fontsize=self.size, rotate=pl.rot,
                             color=qcolor_to_fitz(self.color), **kw)

    def translate(self, dx, dy) -> None:
        self.rect.translate(dx, dy)

    def get_rect(self) -> Optional[QRectF]:
        return QRectF(self.rect)

    def set_rect(self, rect: QRectF) -> None:
        old_h = max(1.0, self.rect.height())
        self.rect = QRectF(rect)
        # Kutunun yüksekliği oranında punto boyutunu da ölçekle ki metin
        # kutuya görsel olarak orantılı kalsın.
        scale = max(0.1, self.rect.height() / old_h)
        self.size = max(4.0, self.size * scale) if abs(scale - 1.0) > 1e-6 else self.size

    def resize_to(self, rect: QRectF) -> None:
        """Kulpla boyutlandırma: yan kulplar satır genişliğini, diğerleri puntoyu değiştirir."""
        old = QRectF(self.rect)
        self.set_rect(rect)
        if abs(rect.width() - old.width()) > 0.5 and abs(rect.height() - old.height()) <= 0.5:
            self.auto_width = False
        bottom = self.rect.bottom()
        self.fit()
        if abs(rect.top() - old.top()) > 0.5:       # üst kulptan çekildi: alt kenar sabit kalsın
            self.rect.moveBottom(bottom)

    # -- durum (geri al / serileştirme) ---------------------------------------
    def snapshot(self) -> dict:
        d = self.to_dict()
        d.pop("uid")
        return d

    def restore(self, st: dict) -> None:
        uid = self.uid
        self.__dict__.update(self._from_dict(st).__dict__)
        self.uid = uid

    def to_dict(self) -> dict:
        hexa = lambda c: color_to_hex_alpha(c) if c is not None else None  # noqa: E731
        return dict(type=self.TYPE, uid=self.uid,
                    rect=[self.rect.x(), self.rect.y(), self.rect.width(), self.rect.height()],
                    text=self.text, color=color_to_hex_alpha(self.color), size=self.size,
                    font_family=self.font_family, bg=hexa(self.bg), border=hexa(self.border),
                    bold=self.bold, italic=self.italic, align=self.align, pad=self.pad,
                    auto_width=self.auto_width)

    @classmethod
    def _from_dict(cls, d):
        x, y, w, h = d["rect"]
        col = lambda k: color_from_hex_alpha(d[k]) if d.get(k) else None  # noqa: E731
        obj = cls(QRectF(x, y, w, h), d["text"], color_from_hex_alpha(d["color"]), d["size"],
                  d.get("font_family", "Arial"), col("bg"), col("border"), d.get("bold", False),
                  d.get("italic", False), d.get("align", "left"), d.get("pad", 0.0),
                  d.get("auto_width", False))
        obj.uid = d.get("uid", obj.uid)
        return obj


@_register("ink")
class InkAnnotation(Annotation):
    """Serbest çizim. Catmull-Rom -> kübik Bézier dönüşümüyle yumuşatılır;
    hem ekran çizimi hem PDF çıktısı aynı eğri segmentlerini kullanır."""

    def __init__(self, points, color: QColor, width: float, opacity: float = 1.0):
        super().__init__()
        self.points: List[Tuple[float, float]] = [tuple(p) for p in points]
        self.color = QColor(color)
        self.width = float(width)
        self.opacity = float(opacity)

    def _segments(self):
        return catmull_rom_to_beziers(self.points)

    def create_item(self) -> QGraphicsItem:
        path = QPainterPath()
        segs = self._segments()
        if segs:
            path.moveTo(*self.points[0])
            for _p0, c1, c2, p3 in segs:
                path.cubicTo(QPointF(*c1), QPointF(*c2), QPointF(*p3))
        elif self.points:
            path.moveTo(*self.points[0])
            for p in self.points[1:]:
                path.lineTo(*p)
            if len(self.points) == 1:
                path.lineTo(self.points[0][0] + 0.1, self.points[0][1])
        item = QGraphicsPathItem(path)
        pen = QPen(self.color, self.width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        c = QColor(self.color)
        c.setAlphaF(self.opacity)
        pen.setColor(c)
        item.setPen(pen)
        return self._tip(item)

    def apply_to_page(self, page, font_ctx, pl=UPRIGHT) -> None:
        color = qcolor_to_fitz(self.color)
        segs = self._segments()
        if segs:
            for p0, c1, c2, p3 in segs:
                page.draw_bezier(pl.pt(*p0), pl.pt(*c1), pl.pt(*c2), pl.pt(*p3),
                                  color=color, width=self.width, stroke_opacity=self.opacity,
                                  lineCap=1, lineJoin=1)
        elif len(self.points) == 1:
            page.draw_circle(pl.pt(*self.points[0]), self.width / 2, color=color, fill=color,
                              stroke_opacity=self.opacity, fill_opacity=self.opacity)
        elif len(self.points) == 2:
            page.draw_line(pl.pt(*self.points[0]), pl.pt(*self.points[1]),
                            color=color, width=self.width, stroke_opacity=self.opacity, lineCap=1)

    def translate(self, dx, dy) -> None:
        self.points = [(x + dx, y + dy) for x, y in self.points]

    def to_dict(self) -> dict:
        return dict(type=self.TYPE, uid=self.uid, points=[list(p) for p in self.points],
                    color=color_to_hex_alpha(self.color), width=self.width, opacity=self.opacity, **self._meta())

    @classmethod
    def _from_dict(cls, d):
        obj = cls([tuple(p) for p in d["points"]], color_from_hex_alpha(d["color"]),
                  d["width"], d.get("opacity", 1.0))
        obj.uid = d.get("uid", obj.uid)
        return obj


@_register("line")
class LineAnnotation(Annotation):
    def __init__(self, p1, p2, color: QColor, width: float,
                 opacity: float = 1.0, arrow: bool = True, both: bool = False, dash: str = ""):
        super().__init__()
        self.p1, self.p2 = tuple(p1), tuple(p2)
        self.color = QColor(color)
        self.width = float(width)
        self.opacity = float(opacity)
        self.arrow = arrow
        self.both = bool(both)             # ok iki uçta da
        self.dash = dash if dash in DASHES else ""

    def _segments(self):
        segs = [(self.p1, self.p2)]
        if self.arrow:
            w1, w2 = arrow_wing_points(self.p1, self.p2, size=max(10.0, self.width * 3.5))
            segs.append((self.p2, w1))
            segs.append((self.p2, w2))
            if self.both:
                for w in arrow_wing_points(self.p2, self.p1, size=max(10.0, self.width * 3.5)):
                    segs.append((self.p1, w))
        return segs

    def create_item(self) -> QGraphicsItem:
        c = QColor(self.color)
        c.setAlphaF(self.opacity)
        pen = QPen(c, self.width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        segs = self._segments()
        path = QPainterPath()
        for a, b in segs[0 if not self.dash else 1:]:
            path.moveTo(*a)
            path.lineTo(*b)
        if self.dash:                              # gövde kesik, ok uçları düz çizilir
            stroke = QPainterPathStroker(pen)
            stroke.setDashPattern(list(DASHES[self.dash]))
            body = QPainterPath(QPointF(*self.p1))
            body.lineTo(*self.p2)
            solid = QPainterPathStroker(pen)
            path = stroke.createStroke(body).united(solid.createStroke(path) if len(segs) > 1 else QPainterPath())
            item = QGraphicsPathItem(path)
            item.setBrush(QBrush(c))
            item.setPen(QPen(Qt.PenStyle.NoPen))
            return self._tip(item)
        item = QGraphicsPathItem(path)
        item.setPen(pen)
        return self._tip(item)

    def apply_to_page(self, page, font_ctx, pl=UPRIGHT) -> None:
        color = qcolor_to_fitz(self.color)
        for i, (a, b) in enumerate(self._segments()):
            page.draw_line(pl.pt(*a), pl.pt(*b), color=color, dashes=dash_pdf(self.dash, self.width) if i == 0 else None,
                            width=self.width, stroke_opacity=self.opacity, lineCap=1)

    def translate(self, dx, dy) -> None:
        self.p1 = (self.p1[0] + dx, self.p1[1] + dy)
        self.p2 = (self.p2[0] + dx, self.p2[1] + dy)

    def to_dict(self) -> dict:
        return dict(type=self.TYPE, uid=self.uid, p1=list(self.p1), p2=list(self.p2),
                    color=color_to_hex_alpha(self.color), width=self.width,
                    opacity=self.opacity, arrow=self.arrow, both=self.both, dash=self.dash, **self._meta())

    @classmethod
    def _from_dict(cls, d):
        obj = cls(tuple(d["p1"]), tuple(d["p2"]), color_from_hex_alpha(d["color"]),
                  d["width"], d.get("opacity", 1.0), d.get("arrow", True), d.get("both", False), d.get("dash", ""))
        obj.uid = d.get("uid", obj.uid)
        return obj


@_register("shape")
class ShapeAnnotation(Annotation):
    def __init__(self, rect: QRectF, kind: str, fill: Optional[QColor], outline: Optional[QColor],
                 width: float, fill_opacity: float, dash: str = ""):
        super().__init__()
        self.dash = dash if dash in DASHES else ""
        self.rect = QRectF(rect).normalized()
        self.kind = kind  # "rect" | "oval"
        self.fill = QColor(fill) if fill else None
        self.outline = QColor(outline) if outline else None
        self.width = float(width)
        self.fill_opacity = float(fill_opacity)

    def create_item(self) -> QGraphicsItem:
        item = (QGraphicsEllipseItem(self.rect) if self.kind == "oval"
                else QGraphicsRectItem(self.rect))
        if self.fill is not None:
            fc = QColor(self.fill)
            fc.setAlphaF(self.fill_opacity)
            item.setBrush(QBrush(fc))
        else:
            item.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        if self.outline is not None and self.width > 0:
            pen = QPen(self.outline, self.width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)           # köşe/uçlar yuvarlak: çıktıdaki lineCap/lineJoin=1 ile aynı
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            if self.dash:
                pen.setDashPattern(list(DASHES[self.dash]))
            item.setPen(pen)
        else:
            item.setPen(QPen(Qt.PenStyle.NoPen))
        return self._tip(item)

    def apply_to_page(self, page, font_ctx, pl=UPRIGHT) -> None:
        r = pl.rect(self.rect)
        fill = qcolor_to_fitz(self.fill)
        outline = qcolor_to_fitz(self.outline)
        common = dict(color=outline, fill=fill, width=self.width if outline else 0,
                      fill_opacity=self.fill_opacity, stroke_opacity=1, lineCap=1, lineJoin=1,
                      dashes=dash_pdf(self.dash, self.width))
        (page.draw_oval if self.kind == "oval" else page.draw_rect)(r, **common)

    def translate(self, dx, dy) -> None:
        self.rect.translate(dx, dy)

    def get_rect(self) -> Optional[QRectF]:
        return QRectF(self.rect)

    def set_rect(self, rect: QRectF) -> None:
        self.rect = QRectF(rect).normalized()

    def to_dict(self) -> dict:
        return dict(type=self.TYPE, uid=self.uid,
                    rect=[self.rect.x(), self.rect.y(), self.rect.width(), self.rect.height()],
                    kind=self.kind,
                    fill=color_to_hex_alpha(self.fill) if self.fill else None,
                    outline=color_to_hex_alpha(self.outline) if self.outline else None,
                    width=self.width, fill_opacity=self.fill_opacity, dash=self.dash, **self._meta())

    @classmethod
    def _from_dict(cls, d):
        x, y, w, h = d["rect"]
        fill = color_from_hex_alpha(d["fill"]) if d.get("fill") else None
        outline = color_from_hex_alpha(d["outline"]) if d.get("outline") else None
        obj = cls(QRectF(x, y, w, h), d["kind"], fill, outline, d["width"], d["fill_opacity"], d.get("dash", ""))
        obj.uid = d.get("uid", obj.uid)
        return obj


class _MarkItem(QGraphicsRectItem):
    """Vurgu / altı çizili / üstü çizili. Fosforlu kalem gerçek kalem gibi boyar (çarpma): alttaki yazı soluklaşmaz."""
    multiply = True                    # koyu sayfa ışığında çarpma görünmez; görünüm bunu kapatır

    def __init__(self, ann: "HighlightAnnotation"):
        super().__init__(ann.rect)
        self.ann = ann

    def paint(self, painter, option, widget=None):
        a = self.ann
        c = QColor(a.color)
        c.setAlphaF(a.opacity)
        painter.save()
        if a.style == "highlight" and _MarkItem.multiply:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        for r in a.shapes():
            painter.fillRect(r, c)
        painter.restore()


MARK_STYLES = {"highlight": "Vurgu", "underline": "Altı çizili", "strike": "Üstü çizili"}


@_register("highlight")
class HighlightAnnotation(Annotation):
    """Metin işareti: fosforlu vurgu, altını ya da üstünü çizme. Seçilen her satır için bir kutu (`rects`)."""

    def __init__(self, rect: QRectF, color: QColor, opacity: float, rects: Optional[List[QRectF]] = None,
                 style: str = "highlight"):
        super().__init__()
        self.rects = [QRectF(r).normalized() for r in (rects or [rect])]
        self.color = QColor(color)
        self.opacity = float(opacity)
        self.style = style if style in MARK_STYLES else "highlight"

    @property
    def rect(self) -> QRectF:
        out = QRectF(self.rects[0])
        for r in self.rects[1:]:
            out = out.united(r)
        return out

    def shapes(self) -> List[QRectF]:
        """Boyanacak kutular: vurguda satırın kendisi, çizgilerde ince şerit."""
        if self.style == "highlight":
            return self.rects
        out = []
        for r in self.rects:
            t = max(0.8, min(2.4, r.height() * 0.075))
            y = r.bottom() - t * 1.2 if self.style == "underline" else r.top() + r.height() * 0.54 - t / 2
            out.append(QRectF(r.left(), y, r.width(), t))
        return out

    def create_item(self) -> QGraphicsItem:
        item = _MarkItem(self)
        item.setPen(QPen(Qt.PenStyle.NoPen))
        return self._tip(item)

    def apply_to_page(self, page, font_ctx, pl=UPRIGHT) -> None:
        for r in self.shapes():
            page.draw_rect(pl.rect(r), color=None, fill=qcolor_to_fitz(self.color), fill_opacity=self.opacity)

    def translate(self, dx, dy) -> None:
        self.rects = [r.translated(dx, dy) for r in self.rects]

    def get_rect(self) -> Optional[QRectF]:
        return QRectF(self.rect)

    def set_rect(self, rect: QRectF) -> None:
        old, new = self.rect, QRectF(rect).normalized()
        kx, ky = new.width() / max(0.01, old.width()), new.height() / max(0.01, old.height())
        self.rects = [QRectF(new.left() + (r.left() - old.left()) * kx, new.top() + (r.top() - old.top()) * ky,
                             r.width() * kx, r.height() * ky) for r in self.rects]

    def to_dict(self) -> dict:
        return dict(type=self.TYPE, uid=self.uid,
                    rect=[self.rect.x(), self.rect.y(), self.rect.width(), self.rect.height()],
                    color=color_to_hex_alpha(self.color), opacity=self.opacity, style=self.style,
                    rects=[[r.x(), r.y(), r.width(), r.height()] for r in self.rects], **self._meta())

    @classmethod
    def _from_dict(cls, d):
        obj = cls(QRectF(*d["rect"]), color_from_hex_alpha(d["color"]), d["opacity"],
                  [QRectF(*r) for r in d.get("rects") or []], d.get("style", "highlight"))
        obj.uid = d.get("uid", obj.uid)
        return obj


class RedactItem(QGraphicsRectItem):
    """Sansür kutusunun sahne öğesi. Düzenlerken "yumuşak": hafif saydam dolgu, ince açık kenar, yuvarlatılmış köşe
    (yalnız ekranda). `RedactionAnnotation.final_view` açıksa çıktıdaki gibi: tam dolgu, kenarsız, dik köşe.
    Görünüm her çizimde bayraktan okunur (anahtar çevrilince yeniden oluşturmak gerekmez). Çıktı etkilenmez."""
    SOFT_ALPHA = 140            # ~%55
    RADIUS = 3.0

    def __init__(self, rect: QRectF, fill_color: QColor, quiet: bool = False, label: str = ""):
        super().__init__(rect)
        self.fill_color = QColor(fill_color)
        self.quiet = bool(quiet)
        self.label = str(label or "").strip()

    def label_color(self, alpha: int = 255) -> QColor:
        """Etiket rengi: koyu dolguda beyaz, açık dolguda siyah (çıktıdaki `draw_label` ile aynı kural)."""
        c = self.fill_color
        lum = (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) / 255.0
        out = QColor(255, 255, 255) if lum < 0.5 else QColor(0, 0, 0)
        out.setAlpha(alpha)
        return out

    def appearance(self) -> tuple:
        """(dolgu alfa 0-255, kenar var mı, köşe yarıçapı) — geçerli bayrağa göre."""
        if self.quiet or RedactionAnnotation.final_view:       # metin düzenleme silmesi her zaman düz/tam dolgu
            return 255, False, 0.0
        return self.SOFT_ALPHA, True, self.RADIUS

    def paint(self, painter, option, widget=None):
        alpha, border, radius = self.appearance()
        fill = QColor(self.fill_color)
        fill.setAlpha(min(alpha, fill.alpha()))
        painter.setBrush(QBrush(fill))
        if border:
            try:
                from ui import theme
                edge = theme.qcolor("accent")
            except Exception:
                edge = QColor("#7aa2ff")
            edge.setAlpha(200)
            pen = QPen(edge, 1.0)
            pen.setCosmetic(True)
            painter.setPen(pen)
        else:
            painter.setPen(QPen(Qt.PenStyle.NoPen))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, radius > 0)
        r = self.rect()
        if radius > 0:
            painter.drawRoundedRect(r, radius, radius)
        else:
            painter.drawRect(r)
        if self.label and not self.quiet and r.width() > 12 and r.height() > 6:
            # etiket ekranda da görünsün (düzenlerken soluk, nihai görünümde tam); sığmazsa çıktıda da yazılmaz
            f = QFont(painter.font())
            size = min(14.0, r.height() * 0.6)
            f.setPixelSize(max(4, int(size)))
            painter.setFont(f)
            if painter.fontMetrics().horizontalAdvance(self.label) <= r.width() - 4:
                painter.setPen(QPen(self.label_color(255 if alpha >= 255 else 190)))
                painter.drawText(r, Qt.AlignmentFlag.AlignCenter, self.label)


@_register("redaction")
class RedactionAnnotation(Annotation):
    """Gerçek sansürleme: dışa aktarırken altındaki içeriği kalıcı siler. Çıktıda dikdörtgen + tam dolgu
    (isteğe bağlı ortalanmış etiket metni); ekrandaki yumuşak görünüm (`RedactItem`) yalnız düzenleme içindir."""

    final_view = False          # True: ekranda da çıktıdaki gibi (tam dolgu, kenarsız). Tüm sansürleri etkiler.

    def __init__(self, rect: QRectF, fill_color: QColor, quiet: bool = False, label: str = ""):
        super().__init__()
        self.rect = QRectF(rect).normalized()
        self.fill_color = QColor(fill_color)
        # quiet=True: metin düzenleme aracının "orijinali sil" adımı (kenarlık gösterilmez, katman adı farklıdır).
        self.quiet = bool(quiet)
        self.label = str(label or "")           # kutunun üstüne yazılan metin ("GİZLİ", "[KARARTILDI]"…)

    def create_item(self) -> QGraphicsItem:
        return RedactItem(self.rect, self.fill_color, self.quiet, self.label)

    def apply_to_page(self, page, font_ctx, pl=UPRIGHT) -> None:
        r = pl.rect(self.rect)
        page.add_redact_annot(r, fill=qcolor_to_fitz(self.fill_color) or (0, 0, 0))

    def draw_label(self, page, font_ctx, pl=UPRIGHT) -> None:
        """Etiket metnini kutunun ortasına yazar. `apply_redactions()`'tan SONRA çağrılır (altındaki içerik silindikten
        sonra); renk dolguya göre otomatik (koyu zemin → beyaz, açık zemin → siyah); kutuya sığacak punto seçilir."""
        text = self.label.strip()
        if not text or self.quiet:
            return
        r = fitz.Rect(self.rect.left(), self.rect.top(), self.rect.right(), self.rect.bottom())
        if r.width < 8 or r.height < 6:
            return
        c = self.fill_color
        lum = (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) / 255.0
        color = (1, 1, 1) if lum < 0.5 else (0, 0, 0)
        fname, ffile = (font_ctx[0], font_ctx[1]) if font_ctx else ("helv", None)
        try:
            font = fitz.Font(fontfile=ffile) if ffile else fitz.Font("helv")
        except Exception:
            font, fname, ffile = fitz.Font("helv"), "helv", None
        size = min(14.0, r.height * 0.6)
        while size > 4.0 and font.text_length(text, fontsize=size) > r.width - 4:
            size -= 0.5
        if font.text_length(text, fontsize=size) > r.width - 2:
            return                                  # sığmıyor: okunaksız etiket yazma
        box = pl.rect(QRectF(r.x0, r.y0 + max(0.0, (r.height - size * 1.25) / 2), r.width,
                             r.height - max(0.0, (r.height - size * 1.25) / 2)))
        kw = dict(fontsize=size, color=color, align=1, rotate=pl.rot)
        page.insert_textbox(box, text, fontname=fname, **({"fontfile": ffile} if ffile else {}), **kw)

    def translate(self, dx, dy) -> None:
        self.rect.translate(dx, dy)

    def get_rect(self) -> Optional[QRectF]:
        return QRectF(self.rect)

    def set_rect(self, rect: QRectF) -> None:
        self.rect = QRectF(rect).normalized()

    def to_dict(self) -> dict:
        return dict(type=self.TYPE, uid=self.uid,
                    rect=[self.rect.x(), self.rect.y(), self.rect.width(), self.rect.height()],
                    fill_color=color_to_hex_alpha(self.fill_color), quiet=self.quiet, label=self.label)

    @classmethod
    def _from_dict(cls, d):
        x, y, w, h = d["rect"]
        obj = cls(QRectF(x, y, w, h), color_from_hex_alpha(d["fill_color"]), d.get("quiet", False),
                  d.get("label", ""))             # "label" eski projelerde yok: geriye uyumlu
        obj.uid = d.get("uid", obj.uid)
        return obj


@_register("number")
class NumberAnnotation(Annotation):
    """Otomatik numaralandırma: renkli daire + içinde beyaz sayı."""

    def __init__(self, x, y, number: int, color: QColor, size: float):
        super().__init__()
        self.x, self.y = float(x), float(y)
        self.number = int(number)
        self.color = QColor(color)
        self.size = float(size)

    def create_item(self) -> QGraphicsItem:
        r = self.size * 0.9
        group = QGraphicsItemGroup()
        ellipse = QGraphicsEllipseItem(-r, -r, 2 * r, 2 * r)
        ellipse.setBrush(QBrush(QColor(self.color)))
        ellipse.setPen(QPen(Qt.PenStyle.NoPen))
        group.addToGroup(ellipse)

        text = QGraphicsSimpleTextItem(str(self.number))
        font = QFont()
        font.setPixelSize(max(1, int(round(self.size))))
        font.setBold(True)
        text.setFont(font)
        text.setBrush(QBrush(QColor("#ffffff")))
        tb = text.boundingRect()
        text.setPos(-tb.width() / 2, -tb.height() / 2)
        group.addToGroup(text)

        group.setPos(self.x, self.y)
        return group

    def apply_to_page(self, page, font_ctx, pl=UPRIGHT) -> None:
        color = qcolor_to_fitz(self.color)
        r = self.size * 0.9
        page.draw_circle(pl.pt(self.x, self.y), r, color=color, fill=color)
        text = str(self.number)
        tw = fitz.get_text_length(text, fontname="hebo", fontsize=self.size)
        baseline = pl.pt(self.x - tw / 2, self.y + self.size * 0.35)
        page.insert_text(baseline, text, fontsize=self.size, color=(1, 1, 1), fontname="hebo",
                         rotate=pl.rot)

    def translate(self, dx, dy) -> None:
        self.x += dx
        self.y += dy

    def get_rect(self) -> Optional[QRectF]:
        r = self.size * 0.9
        return QRectF(self.x - r, self.y - r, 2 * r, 2 * r)

    def set_rect(self, rect: QRectF) -> None:
        r = max(4.0, (rect.width() + rect.height()) / 4.0)
        self.size = r / 0.9
        self.x = rect.center().x()
        self.y = rect.center().y()

    def to_dict(self) -> dict:
        return dict(type=self.TYPE, uid=self.uid, x=self.x, y=self.y, number=self.number,
                    color=color_to_hex_alpha(self.color), size=self.size)

    @classmethod
    def _from_dict(cls, d):
        obj = cls(d["x"], d["y"], d["number"], color_from_hex_alpha(d["color"]), d["size"])
        obj.uid = d.get("uid", obj.uid)
        return obj


@_register("image")
class ImageAnnotation(Annotation):
    """Sayfa üzerine yerleştirilen resim (PNG/JPEG/SVG rasterize edilmiş/
    pano). Saydamlık, dışa aktarırken Pillow ile alfa kanalına gömülür ki
    PDF görüntüleyicisi ne olursa olsun aynı görünsün."""

    def __init__(self, rect: QRectF, image_bytes: bytes, opacity: float = 1.0,
                 keep_aspect: bool = True, source_path: Optional[str] = None):
        super().__init__()
        self.rect = QRectF(rect)
        self.image_bytes = image_bytes    # her zaman PNG/JPEG ham verisi
        self.opacity = float(opacity)
        self.keep_aspect = keep_aspect
        self.source_path = source_path
        self._qimage_cache: Optional[QImage] = None

    def _qimage(self) -> QImage:
        if self._qimage_cache is None:
            img = QImage()
            img.loadFromData(self.image_bytes)
            self._qimage_cache = img
        return self._qimage_cache

    def native_size(self) -> Tuple[int, int]:
        img = self._qimage()
        return (img.width() or 1, img.height() or 1)

    def create_item(self) -> QGraphicsItem:
        pm = QPixmap.fromImage(self._qimage())
        item = QGraphicsPixmapItem(pm)
        item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        if pm.width() and pm.height():
            sx = self.rect.width() / pm.width()
            sy = self.rect.height() / pm.height()
            t = QTransform()
            t.scale(sx if sx else 1.0, sy if sy else 1.0)
            item.setTransform(t)
        item.setPos(self.rect.topLeft())
        item.setOpacity(max(0.0, min(1.0, self.opacity)))
        return item

    def apply_to_page(self, page, font_ctx, pl=UPRIGHT) -> None:
        from pdf_engine import bake_opacity_into_image  # local import: döngüsel bağımlılığı önler
        r = pl.rect(self.rect)
        stream = bake_opacity_into_image(self.image_bytes, self.opacity)
        page.insert_image(r, stream=stream, keep_proportion=False, overlay=True, rotate=pl.rot)

    def translate(self, dx, dy) -> None:
        self.rect.translate(dx, dy)

    def get_rect(self) -> Optional[QRectF]:
        return QRectF(self.rect)

    def set_rect(self, rect: QRectF) -> None:
        self.rect = QRectF(rect)
        self._qimage_cache = self._qimage_cache  # pixmap yeniden ölçeklenir, veri sabit kalır

    # -- döndürme / çevirme ---------------------------------------------------
    IMAGE_OPS = ("cw", "ccw", "180", "flip_h", "flip_v")

    def transformed(self, op: str) -> Tuple[bytes, QRectF]:
        """`op` uygulanmış (PNG verisi, yeni alan). Alanın merkezi sabit kalır;
        90° döndürmede genişlik ile yükseklik yer değiştirir. Nesneyi değiştirmez."""
        from PySide6.QtCore import QBuffer, QIODevice
        t = QTransform()
        if op == "cw":
            t.rotate(90)
        elif op == "ccw":
            t.rotate(-90)
        elif op == "180":
            t.rotate(180)
        elif op == "flip_h":
            t.scale(-1, 1)
        elif op == "flip_v":
            t.scale(1, -1)
        else:
            raise ValueError(op)
        img = self._qimage().transformed(t, Qt.TransformationMode.SmoothTransformation)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        r = QRectF(self.rect)
        if op in ("cw", "ccw"):
            c = r.center()
            r = QRectF(c.x() - r.height() / 2, c.y() - r.width() / 2, r.height(), r.width())
        return bytes(buf.data()), r

    def restore_image(self, data: bytes, rect: QRectF) -> None:
        self.image_bytes = data
        self.rect = QRectF(rect)
        self._qimage_cache = None

    def to_dict(self) -> dict:
        import base64
        return dict(type=self.TYPE, uid=self.uid,
                    rect=[self.rect.x(), self.rect.y(), self.rect.width(), self.rect.height()],
                    image_b64=base64.b64encode(self.image_bytes).decode("ascii"),
                    opacity=self.opacity, keep_aspect=self.keep_aspect,
                    source_path=self.source_path)

    @classmethod
    def _from_dict(cls, d):
        import base64
        x, y, w, h = d["rect"]
        data = base64.b64decode(d["image_b64"])
        obj = cls(QRectF(x, y, w, h), data, d.get("opacity", 1.0),
                  d.get("keep_aspect", True), d.get("source_path"))
        obj.uid = d.get("uid", obj.uid)
        return obj


@_register("blur")
class BlurAnnotation(Annotation):
    """Bulanıklaştırma / mozaik: dışa aktarırken alan görüntü olarak işlenir,
    altındaki metin ve görseller PDF'ten KALICI silinir (okunamaz hâle gelir)."""

    ZOOM = 3.0

    def __init__(self, rect: QRectF, strength: float = 10.0, mode: str = "blur"):
        super().__init__()
        self.rect = QRectF(rect).normalized()
        self.strength = float(strength)          # pt cinsinden bulanıklık gücü
        self.mode = mode if mode in ("blur", "pixel") else "blur"
        self._png: Optional[bytes] = None        # dışa aktarım sırasında hazırlanır
        self._clip = None

    def create_item(self) -> QGraphicsItem:
        item = QGraphicsRectItem(self.rect)
        c = QColor("#3a86ff")
        fill = QColor(c)
        fill.setAlphaF(0.22)
        item.setBrush(QBrush(fill, Qt.BrushStyle.BDiagPattern if self.mode == "blur"
                             else Qt.BrushStyle.Dense4Pattern))
        item.setPen(QPen(c, 1.5, Qt.PenStyle.DashLine))
        item.setToolTip("Bulanıklaştırma" if self.mode == "blur" else "Mozaik")
        return item

    def prepare(self, page: "fitz.Page", pl: "PagePlacement" = UPRIGHT) -> None:
        """Alanı sayfadan çizip bulanıklaştırır (alan silinmeden ÖNCE çağrılır)."""
        import io
        from PIL import Image, ImageFilter
        clip = pl.rect(self.rect)
        clip &= page.rect
        if clip.is_empty:
            self._png = None
            return
        pix = page.get_pixmap(matrix=fitz.Matrix(self.ZOOM, self.ZOOM), clip=clip, alpha=False)
        im = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        if self.mode == "pixel":
            block = max(2, int(self.strength * self.ZOOM * 0.6))
            small = im.resize((max(1, im.width // block), max(1, im.height // block)),
                              Image.Resampling.BILINEAR)
            im = small.resize(im.size, Image.Resampling.NEAREST)
        else:
            im = im.filter(ImageFilter.GaussianBlur(max(1.0, self.strength * self.ZOOM * 0.5)))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        self._png = buf.getvalue()
        self._clip = clip            # sayfa düzken (upright_page) her iki API de aynı koordinatı kullanır

    def erase_rect(self) -> "fitz.Rect":
        return self._clip

    def apply_to_page(self, page, font_ctx, pl=UPRIGHT) -> None:
        if not self._png:
            return
        page.insert_image(self._clip, stream=self._png, keep_proportion=False, overlay=True)

    def translate(self, dx, dy) -> None:
        self.rect.translate(dx, dy)

    def get_rect(self) -> Optional[QRectF]:
        return QRectF(self.rect)

    def set_rect(self, rect: QRectF) -> None:
        self.rect = QRectF(rect).normalized()

    def to_dict(self) -> dict:
        return dict(type=self.TYPE, uid=self.uid, strength=self.strength, mode=self.mode,
                    rect=[self.rect.x(), self.rect.y(), self.rect.width(), self.rect.height()])

    @classmethod
    def _from_dict(cls, d):
        x, y, w, h = d["rect"]
        obj = cls(QRectF(x, y, w, h), d.get("strength", 10.0), d.get("mode", "blur"))
        obj.uid = d.get("uid", obj.uid)
        return obj


def _now_iso() -> str:
    import datetime
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def default_author() -> str:
    import getpass
    try:
        return getpass.getuser() or "Kullanıcı"
    except Exception:
        return "Kullanıcı"


@_register("note")
class NoteAnnotation(Annotation):
    """Yapışkan not: sayfada küçük bir not simgesi; metni, yazarı, yanıtları ve
    'çözüldü' durumu vardır. PDF'e gerçek bir 'Not' (Text) açıklaması olarak yazılır."""

    SIZE = 20.0

    def __init__(self, x: float, y: float, text: str, color: QColor,
                 author: str = "", created: str = "", done: bool = False,
                 replies: Optional[List[dict]] = None):
        super().__init__()
        self.x, self.y = float(x), float(y)
        self.text = text
        self.color = QColor(color)
        self.author = author or default_author()
        self.created = created or _now_iso()
        self.done = bool(done)
        self.replies: List[dict] = list(replies or [])    # {author, created, text}

    # tam metin: not + yanıtlar (PDF içeriği ve ipucu için)
    def full_text(self) -> str:
        parts = [self.text]
        for r in self.replies:
            parts.append(f"\n> {r.get('author', '')}: {r.get('text', '')}")
        return "".join(parts)

    def create_item(self) -> QGraphicsItem:
        s = self.SIZE
        group = QGraphicsItemGroup()
        body = QGraphicsRectItem(self.x, self.y, s, s)
        base = QColor("#9aa0a6") if self.done else QColor(self.color)
        body.setBrush(QBrush(base))
        body.setPen(QPen(base.darker(150), 1.2))
        group.addToGroup(body)
        pen = QPen(QColor(0, 0, 0, 150), 1.4)
        for i in range(3):
            ln = QGraphicsPathItem()
            path = QPainterPath()
            yy = self.y + 5.5 + i * 4.2
            path.moveTo(self.x + 4, yy)
            path.lineTo(self.x + s - 4 - (5 if i == 2 else 0), yy)
            ln.setPath(path)
            ln.setPen(pen)
            group.addToGroup(ln)
        group.setToolTip(f"{self.author} · {self.created}\n{self.full_text()}")
        return group

    def apply_to_page(self, page, font_ctx, pl=UPRIGHT):
        annot = page.add_text_annot(pl.rect((self.x, self.y, self.x + self.SIZE, self.y + self.SIZE)).tl, self.full_text(), icon="Note")
        try:
            annot.set_colors(stroke=qcolor_to_fitz(self.color))
            annot.set_info(title=self.author)
            annot.update()
        except Exception:
            pass
        return annot

    def translate(self, dx, dy) -> None:
        self.x += dx
        self.y += dy

    def snapshot(self) -> dict:
        return dict(text=self.text, done=self.done, replies=[dict(r) for r in self.replies])

    def restore(self, st: dict) -> None:
        self.text = st["text"]
        self.done = st["done"]
        self.replies = [dict(r) for r in st["replies"]]

    def to_dict(self) -> dict:
        return dict(type=self.TYPE, uid=self.uid, x=self.x, y=self.y, text=self.text,
                    color=color_to_hex_alpha(self.color), author=self.author,
                    created=self.created, done=self.done, replies=self.replies)

    @classmethod
    def _from_dict(cls, d):
        obj = cls(d["x"], d["y"], d.get("text", ""), color_from_hex_alpha(d["color"]),
                  d.get("author", ""), d.get("created", ""), d.get("done", False),
                  d.get("replies", []))
        obj.uid = d.get("uid", obj.uid)
        return obj


@_register("link")
class LinkAnnotation(Annotation):
    """Tıklanabilir alan: aynı belgede bir sayfaya ya da bir web / e-posta adresine götürür. Çıktıda yalnız
    bağlantı yazılır; mavi çerçeve ekranda nerede olduğunu gösterir."""

    def __init__(self, rect: QRectF, uri: str = "", page: int = -1):
        super().__init__()
        self.rect = QRectF(rect).normalized()
        self.uri = uri
        self.page = int(page)
        self.target_list: Optional[list] = None      # hedef sayfanın işaret listesi: sayfa taşınınca hedef de taşınır

    def describe(self) -> str:
        return self.uri or (f"Sayfa {self.page + 1}" if self.page >= 0 else "Hedef sayfa silinmiş")

    def create_item(self) -> QGraphicsItem:
        item = QGraphicsRectItem(self.rect)
        item.setBrush(QBrush(QColor(29, 114, 194, 26)))
        pen = QPen(QColor(29, 114, 194, 170), 1.0, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        item.setPen(pen)
        item.setToolTip(f"{self.describe()}\nGitmek için Ctrl+tık")
        return item

    def apply_to_page(self, page, font_ctx, pl=UPRIGHT) -> None:
        d = {"from": pl.rect(self.rect)}
        if self.uri:
            d.update(kind=fitz.LINK_URI, uri=self.uri)
        elif 0 <= self.page < page.parent.page_count:
            d.update(kind=fitz.LINK_GOTO, page=self.page, to=fitz.Point(0, 0), zoom=0)
        else:
            return
        page.insert_link(d)

    def translate(self, dx, dy) -> None:
        self.rect.translate(dx, dy)

    def get_rect(self) -> Optional[QRectF]:
        return QRectF(self.rect)

    def set_rect(self, rect: QRectF) -> None:
        self.rect = QRectF(rect).normalized()

    def to_dict(self) -> dict:
        r = self.rect
        return dict(type=self.TYPE, uid=self.uid, rect=[r.x(), r.y(), r.width(), r.height()], uri=self.uri, page=self.page)

    @classmethod
    def _from_dict(cls, d):
        obj = cls(QRectF(*d["rect"]), d.get("uri", ""), d.get("page", -1))
        obj.uid = d.get("uid", obj.uid)
        return obj


PT_MM = 25.4 / 72.0                    # bir puntonun gerçek uzunluğu (mm)
UNITS = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "km": 1_000_000.0, "inç": 25.4}


def tr_number(v: float, decimals: int = 2) -> str:
    """1234.5 → 1.234,5 (sondaki sıfırlar atılır)."""
    s = f"{v:,.{decimals}f}".replace(",", "\0").replace(".", ",").replace("\0", ".")
    return s.rstrip("0").rstrip(",") if "," in s else s


@_register("measure")
class MeasureAnnotation(Annotation):
    """Ölçülü çizgi (iki nokta) ya da alan (çokgen). `ratio`: sayfadaki 1 pt'nin gerçekte kaç mm olduğu."""
    FONT = 9.0

    def __init__(self, points, color: QColor, ratio: float = PT_MM, unit: str = "cm", closed: bool = False,
                 width: float = 1.4):
        super().__init__()
        self.points = [(float(x), float(y)) for x, y in points]
        self.color = QColor(color)
        self.ratio = float(ratio)
        self.unit = unit if unit in UNITS else "cm"
        self.closed = bool(closed) and len(self.points) > 2
        self.width = float(width)

    # -- değerler -------------------------------------------------------
    def length_pt(self) -> float:
        pts = self.points + self.points[:1] if self.closed else self.points
        return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))

    def area_pt(self) -> float:
        pts = self.points + self.points[:1]
        return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:]))) / 2 if self.closed else 0.0

    def label(self) -> str:
        k = self.ratio / UNITS[self.unit]
        dec = 1 if self.unit == "mm" else 2
        length = f"{tr_number(self.length_pt() * k, dec)} {self.unit}"
        return f"{tr_number(self.area_pt() * k * k, 2)} {self.unit}²  (çevre {length})" if self.closed else length

    def _anchor(self) -> Tuple[float, float]:
        n = len(self.points)
        return sum(p[0] for p in self.points) / n, sum(p[1] for p in self.points) / n

    def _ticks(self) -> list:
        """Uzunluk çizgisinin iki ucundaki dik çentikler."""
        if self.closed or len(self.points) < 2:
            return []
        out = []
        for (x, y), (ox, oy) in ((self.points[0], self.points[1]), (self.points[-1], self.points[-2])):
            d = math.hypot(ox - x, oy - y) or 1.0
            nx, ny = -(oy - y) / d * 4.5, (ox - x) / d * 4.5
            out.append(((x - nx, y - ny), (x + nx, y + ny)))
        return out

    # -- çizim -----------------------------------------------------------
    def create_item(self) -> QGraphicsItem:
        group = QGraphicsItemGroup()
        path = QPainterPath(QPointF(*self.points[0]))
        for p in self.points[1:]:
            path.lineTo(*p)
        if self.closed:
            path.closeSubpath()
        for a, b in self._ticks():
            path.moveTo(*a)
            path.lineTo(*b)
        line = QGraphicsPathItem(path)
        line.setPen(QPen(self.color, self.width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        if self.closed:
            fill = QColor(self.color)
            fill.setAlphaF(0.12)
            line.setBrush(QBrush(fill))
        group.addToGroup(line)
        text = QGraphicsSimpleTextItem(self.label())
        f = QFont("Arial")
        f.setPixelSize(int(self.FONT * 4))                 # büyük çizilip küçültülür: yakınlaştırınca da düzgün
        f.setBold(True)
        text.setFont(f)
        text.setBrush(QBrush(self.color.darker(115)))
        text.setScale(0.25)
        r = text.boundingRect()
        w, h = r.width() / 4, r.height() / 4
        x, y = self._anchor()
        back = QGraphicsRectItem(x - w / 2 - 3, y - h / 2 - 1.5, w + 6, h + 3)
        back.setBrush(QBrush(QColor(255, 255, 255, 235)))
        back.setPen(QPen(self.color, 0.6))
        text.setPos(x - w / 2, y - h / 2)
        group.addToGroup(back)
        group.addToGroup(text)
        return self._tip(group)

    def apply_to_page(self, page, font_ctx, pl=UPRIGHT) -> None:
        color = qcolor_to_fitz(self.color)
        pts = [pl.pt(*p) for p in self.points]
        if self.closed:
            page.draw_polyline(pts, color=color, fill=color, fill_opacity=0.12, width=self.width, closePath=True, lineJoin=1)
        else:
            page.draw_polyline(pts, color=color, width=self.width, lineCap=1, lineJoin=1)
        for a, b in self._ticks():
            page.draw_line(pl.pt(*a), pl.pt(*b), color=color, width=self.width, lineCap=1)
        fname, ffile = (font_ctx[0], font_ctx[1]) if font_ctx else ("helv", None)
        font = fitz.Font(fontfile=ffile) if ffile else fitz.Font("helv")
        text = self.label()
        w, h = font.text_length(text, fontsize=self.FONT), self.FONT * 1.2
        x, y = self._anchor()
        page.draw_rect(pl.rect(QRectF(x - w / 2 - 3, y - h / 2 - 1.5, w + 6, h + 3)), color=color, fill=(1, 1, 1), width=0.6)
        page.insert_text(pl.pt(x - w / 2, y + self.FONT * 0.35), text, fontname=fname, fontsize=self.FONT,
                         color=qcolor_to_fitz(self.color.darker(115)), rotate=pl.rot, **({"fontfile": ffile} if ffile else {}))

    def translate(self, dx, dy) -> None:
        self.points = [(x + dx, y + dy) for x, y in self.points]

    def to_dict(self) -> dict:
        return dict(type=self.TYPE, uid=self.uid, points=[list(p) for p in self.points], color=color_to_hex_alpha(self.color),
                    ratio=self.ratio, unit=self.unit, closed=self.closed, width=self.width, **self._meta())

    @classmethod
    def _from_dict(cls, d):
        obj = cls(d["points"], color_from_hex_alpha(d["color"]), d.get("ratio", PT_MM), d.get("unit", "cm"),
                  d.get("closed", False), d.get("width", 1.4))
        obj.uid = d.get("uid", obj.uid)
        return obj


# ---------------------------------------------------------------------------
# Filigran (Watermark) yapılandırması
# ---------------------------------------------------------------------------
@dataclass
class WatermarkConfig:
    mode: str = "text"                       # "text" | "image"
    text: str = "TASLAK"
    font_size: float = 48.0
    color: QColor = field(default_factory=lambda: QColor("#c0392b"))
    opacity: float = 0.30
    rotation: float = 45.0                   # -90..+90, varsayılan 45°
    image_bytes: Optional[bytes] = None
    image_scale: float = 1.0                 # 0..1 arası; sayfa genişliğine oran
    layout: str = "single"                   # "single" | "tiled"
    tile_spacing: float = 1.6                 # döşemede öge başına boşluk çarpanı
    scope: str = "all"                       # "current" | "range" | "all"
    page_start: int = 1
    page_end: int = 1

    def pages_for(self, page_count: int, current_index: int) -> List[int]:
        if self.scope == "current":
            return [current_index]
        if self.scope == "range":
            lo = max(1, min(self.page_start, page_count))
            hi = max(1, min(self.page_end, page_count))
            if lo > hi:
                lo, hi = hi, lo
            return list(range(lo - 1, hi))
        return list(range(page_count))


# ---------------------------------------------------------------------------
# Araç durumu
# ---------------------------------------------------------------------------
class ToolState:
    def __init__(self) -> None:
        self.tool = "select"
        self.stroke_color = QColor("#e63946")
        self.fill_color = QColor("#ffd166")
        self.text_color = QColor("#1d3557")
        self.hl_color = QColor("#ffe94d")
        self.hl_opacity = 0.55
        self.mark_color = QColor("#e63946")   # altı / üstü çizili
        self.line_both = False           # ok iki uçta
        self.line_dash = ""              # "" | "dash" | "dot"
        self.shape_dash = ""
        self.measure_kind = "length"     # "length" | "area"
        self.measure_ratio = PT_MM       # 1 pt = kaç mm (gerçek)
        self.measure_unit = "cm"
        self.measure_color = QColor("#1d72c2")
        self.calibrating = False         # sonraki uzunluk çizimi ölçeği belirler
        self.redact_color = QColor("#000000")
        self.redact_label = ""            # sansür kutusuna yazılacak etiket (boş = yok)
        self.number_color = QColor("#e63946")
        self.blur_strength = 10.0
        self.blur_mode = "blur"          # "blur" | "pixel"
        self.note_color = QColor("#ffd23f")
        self.pen_width = 3.0
        self.pen_opacity = 1.0
        self.font_size = 12.0
        self.font_family = "Arial"
        self.text_bg = None              # QColor | None — metin kutusunun zemini
        self.text_border = None          # QColor | None
        self.text_bold = False
        self.text_italic = False
        self.text_align = "left"         # "left" | "center" | "right"
        self.edit_force_ocr = False      # Metin Düzenle: gerçek metin olsa da OCR kullan
        self.edit_mode = "line"          # "line" | "block"
        self.hl_thickness = 14.0
        self.fill_opacity = 0.40
        self.snap = True
        self.line_arrow = True
        self.number_start = 1
        self.number_size = 18.0
        self.number_multicolor = False
        self.number_pair_mode = False
        self.image_opacity = 1.0
        self.image_keep_aspect = True
        self.watermark = WatermarkConfig()
        self.form_kind = "text"          # Form Alanı aracı: forms.FIELD_KINDS anahtarı
        self.form_ask = True             # oluştururken özellik penceresini aç
        self.repeat_pages = False        # Gizle/Bulanıklaştır: aynı konumu tüm sayfalara uygula


# ---------------------------------------------------------------------------
# Geri Al / Yinele — QUndoCommand alt sınıfları
# ---------------------------------------------------------------------------
class _AnnotationCommandBase(QUndoCommand):
    """Ortak alan: hangi sayfaya dokunulduğunu bilir ve her redo/undo
    sonrası ui callback'ini tetikler (görünüm tazeleme)."""

    def __init__(self, session: "DocumentSession", page: int,
                 on_change: Optional[Callable[["DocumentSession", int], None]], text: str):
        super().__init__(text)
        self.session = session
        self.page = page
        self.on_change = on_change

    def _notify(self):
        if self.on_change is not None:
            self.on_change(self.session, self.page)


class AddAnnotationCommand(_AnnotationCommandBase):
    """Sayfaya bir işaret ekler. Numara sayacını da yönetir (verilirse)."""

    def __init__(self, session, page, ann: Annotation, on_change=None,
                 counter_before: Optional[int] = None, counter_after: Optional[int] = None,
                 counter_setter: Optional[Callable[[int], None]] = None,
                 label: str = "İşaret Ekle"):
        super().__init__(session, page, on_change, label)
        self.ann = ann
        self.counter_before = counter_before
        self.counter_after = counter_after
        self.counter_setter = counter_setter

    def redo(self):
        self.session.annotations.setdefault(self.page, [])
        if self.ann not in self.session.annotations[self.page]:
            self.session.annotations[self.page].append(self.ann)
        # NOT: varlık kontrolü counter_setter'ın KENDİSİ üzerinden yapılır —
        # counter_before/after'ın kendisi meşru biçimde None olabilir
        # (ör. "henüz sayaç yoktu"), bu yüzden "is not None" ile atlanamaz.
        if self.counter_setter is not None:
            self.counter_setter(self.counter_after)
        self._notify()

    def undo(self):
        lst = self.session.annotations.get(self.page, [])
        if self.ann in lst:
            lst.remove(self.ann)
        if self.counter_setter is not None:
            self.counter_setter(self.counter_before)
        self._notify()


class RemoveAnnotationCommand(_AnnotationCommandBase):
    def __init__(self, session, page, ann: Annotation, on_change=None, label="İşaret Sil"):
        super().__init__(session, page, on_change, label)
        self.ann = ann

    def redo(self):
        lst = self.session.annotations.get(self.page, [])
        if self.ann in lst:
            lst.remove(self.ann)
        self._notify()

    def undo(self):
        self.session.annotations.setdefault(self.page, [])
        if self.ann not in self.session.annotations[self.page]:
            self.session.annotations[self.page].append(self.ann)
        self._notify()


class MoveAnnotationCommand(_AnnotationCommandBase):
    def __init__(self, session, page, ann: Annotation, dx: float, dy: float,
                 on_change=None, label="Taşı"):
        super().__init__(session, page, on_change, label)
        self.ann = ann
        self.dx, self.dy = dx, dy

    def redo(self):
        self.ann.translate(self.dx, self.dy)
        self._notify()

    def undo(self):
        self.ann.translate(-self.dx, -self.dy)
        self._notify()


class TextStateCommand(_AnnotationCommandBase):
    """Metin kutusunun yazısını / biçimini / boyutunu değiştirir. Aynı özelliğin art arda
    değişimi (ör. punto okuna basılı tutmak) tek geri alma adımında birleşir."""

    def __init__(self, session, page, ann: "TextAnnotation", new_state: dict, on_change=None,
                 label="Metni Düzenle", merge_key: str = ""):
        super().__init__(session, page, on_change, label)
        self.ann = ann
        self.old = ann.snapshot()
        self.new = new_state
        self.merge_key = merge_key

    def id(self):
        return 7301 if self.merge_key else -1

    def mergeWith(self, other):
        if not isinstance(other, TextStateCommand) or other.ann is not self.ann \
                or other.merge_key != self.merge_key:
            return False
        self.new = other.new
        return True

    def redo(self):
        self.ann.restore(self.new)
        self._notify()

    def undo(self):
        self.ann.restore(self.old)
        self._notify()


class AnnotationStateCommand(_AnnotationCommandBase):
    """Seçili işaretin özelliklerini (renk, kalınlık, desen, açıklama…) değiştirir: {alan: yeni değer}.
    Sürgüyü sürüklerken oluşan ardışık değişimler tek geri alma adımında birleşir."""

    def __init__(self, session, page, ann: Annotation, changes: dict, on_change=None, label="İşareti değiştir",
                 merge_key: str = ""):
        super().__init__(session, page, on_change, label)
        self.ann, self.new, self.merge_key = ann, dict(changes), merge_key
        self.old = {k: getattr(ann, k) for k in changes}

    def id(self):
        return 7302 if self.merge_key else -1

    def mergeWith(self, other):
        if not isinstance(other, AnnotationStateCommand) or other.ann is not self.ann or other.merge_key != self.merge_key:
            return False
        self.new = other.new
        return True

    def _put(self, vals):
        for k, v in vals.items():
            setattr(self.ann, k, v)
        self._notify()

    def redo(self):
        self._put(self.new)

    def undo(self):
        self._put(self.old)


class TocCommand(QUndoCommand):
    """İçindekiler listesini değiştirir (`outline` biçiminde önce / sonra)."""

    def __init__(self, session, old: list, new: list, on_change=None, label="İçindekileri düzenle"):
        super().__init__(label)
        self.session, self.old, self.new, self.on_change = session, old, new, on_change

    def _put(self, toc):
        import outline
        with self.session.pdf.lock:
            outline.write(self.session.pdf.doc, toc)
        if self.on_change:
            self.on_change(self.session)

    def redo(self):
        self._put(self.new)

    def undo(self):
        self._put(self.old)


class ResizeAnnotationCommand(_AnnotationCommandBase):
    def __init__(self, session, page, ann: Annotation, old_rect: QRectF, new_rect: QRectF,
                 on_change=None, label="Yeniden Boyutlandır"):
        super().__init__(session, page, on_change, label)
        self.ann = ann
        self.old_rect = QRectF(old_rect)
        self.new_rect = QRectF(new_rect)

    def redo(self):
        self.ann.set_rect(self.new_rect)
        self._notify()

    def undo(self):
        self.ann.set_rect(self.old_rect)
        self._notify()


class ImageTransformCommand(_AnnotationCommandBase):
    """Resim işaretini 90° döndürür / ters çevirir (geri alınabilir)."""

    LABELS = {"cw": "Resmi Döndür", "ccw": "Resmi Döndür", "180": "Resmi Döndür",
              "flip_h": "Resmi Yatay Çevir", "flip_v": "Resmi Dikey Çevir"}

    def __init__(self, session, page, ann: "ImageAnnotation", op: str, on_change=None):
        super().__init__(session, page, on_change, self.LABELS.get(op, "Resmi Döndür"))
        self.ann = ann
        self._old = (ann.image_bytes, QRectF(ann.rect))
        self._new = ann.transformed(op)

    def redo(self):
        self.ann.restore_image(*self._new)
        self._notify()

    def undo(self):
        self.ann.restore_image(*self._old)
        self._notify()


class RotatePagesCommand(QUndoCommand):
    """Bir ya da çok sayfayı 90°'nin katları kadar döndürür (toplu işlem tek adımda geri alınır)."""

    def __init__(self, session: "DocumentSession", pages: List[int], delta: int,
                 on_done: Optional[Callable[[], None]] = None):
        n = len(pages)
        super().__init__("Sayfayı Döndür" if n == 1 else f"{n} Sayfayı Döndür")
        self.session = session
        self.pages = list(pages)
        self.delta = int(delta)
        self.on_done = on_done

    def _apply(self, delta: int):
        pdf = self.session.pdf
        for idx in self.pages:
            pdf.rotate_page(idx, delta)
            self.session.rotations[idx] = pdf.page_rotation(idx)
        if self.on_done:
            self.on_done()

    def redo(self):
        self._apply(self.delta)

    def undo(self):
        self._apply(-self.delta)


class _PageStructureCommand(QUndoCommand):
    """Sayfa yapısını değiştiren komutların ortak tabanı. `on_done(eşleme)` her redo/undo sonrası
    çağrılır; eşleme[yeni_sayfa] = eski sayfa (ya da yeni eklenmişse None)."""

    def __init__(self, session: "DocumentSession", label: str, on_done=None):
        super().__init__(label)
        self.session = session
        self.on_done = on_done

    def _finish(self, mapping: List[Optional[int]]):
        if self.on_done:
            self.on_done(mapping)


class PagesReorderCommand(_PageStructureCommand):
    """Sayfaları yeniden sıralar. `order[i]` = yeni i. konuma gelen eski sayfa."""

    def __init__(self, session, order: List[int], on_done=None, label="Sayfaları Taşı"):
        super().__init__(session, label, on_done)
        self.order = list(order)

    def _apply(self, order: List[int]):
        s = self.session
        anns, rots = s.page_state()
        s.pdf.reorder_pages(order)
        s.set_page_state([anns[o] for o in order], [rots[o] for o in order])
        self._finish(list(order))

    def redo(self):
        self._apply(self.order)

    def undo(self):
        inv = [0] * len(self.order)
        for new, old in enumerate(self.order):
            inv[old] = new
        self._apply(inv)


class PagesDeleteCommand(_PageStructureCommand):
    """Sayfaları siler; geri alınınca sayfalar (içerik + işaretler + döndürme) yerine konur."""

    def __init__(self, session, pages: List[int], on_done=None):
        self.pages = sorted(set(pages))
        super().__init__(session, "Sayfayı Sil" if len(self.pages) == 1 else f"{len(self.pages)} Sayfayı Sil",
                         on_done)
        self._saved = None
        self._saved_anns: List[list] = []
        self._saved_rots: List[int] = []

    def _close_saved(self):
        if self._saved is not None:
            try:
                self._saved.close()
            except Exception:
                pass
            self._saved = None

    def redo(self):
        s = self.session
        pdf = s.pdf
        n = pdf.page_count
        gone = set(self.pages)
        anns, rots = s.page_state()
        self._close_saved()
        self._saved = pdf.snapshot_pages(self.pages)
        self._saved_anns = [anns[p] for p in self.pages]
        self._saved_rots = [rots[p] for p in self.pages]
        pdf.delete_pages(self.pages)
        kept = [i for i in range(n) if i not in gone]
        s.set_page_state([anns[i] for i in kept], [rots[i] for i in kept])
        self._finish(kept)

    def undo(self):
        s = self.session
        pdf = s.pdf
        anns, rots = s.page_state()
        slot = {p: k for k, p in enumerate(self.pages)}
        for k, p in enumerate(self.pages):                 # artan sırayla: konumlar doğru oturur
            pdf.insert_snapshot(self._saved, k, p)
        total = len(anns) + len(self.pages)
        new_anns, new_rots, mapping, cur = [], [], [], 0
        for i in range(total):
            if i in slot:
                new_anns.append(self._saved_anns[slot[i]])
                new_rots.append(self._saved_rots[slot[i]])
                mapping.append(None)
            else:
                new_anns.append(anns[cur])
                new_rots.append(rots[cur])
                mapping.append(cur)
                cur += 1
        s.set_page_state(new_anns, new_rots)
        self._finish(mapping)

    def __del__(self):
        self._close_saved()


class PagesAddCommand(_PageStructureCommand):
    """Her seçili sayfanın ardına bir kopya ("dup") ya da boş sayfa ("blank") ekler."""

    def __init__(self, session, pages: List[int], kind: str, on_done=None):
        self.pages = sorted(set(pages))
        self.kind = kind
        n = len(self.pages)
        what = "Sayfayı Kopyala" if kind == "dup" else "Boş Sayfa Ekle"
        super().__init__(session, what if n == 1 else f"{n} Sayfa: {what}", on_done)
        self.new_positions = [p + k + 1 for k, p in enumerate(self.pages)]
        self._before: Optional[Tuple[list, list]] = None

    def redo(self):
        s = self.session
        pdf = s.pdf
        n = pdf.page_count
        anns, rots = s.page_state()
        self._before = (anns, rots)
        for k, p in enumerate(self.pages):
            at = p + k
            if self.kind == "dup":
                pdf.copy_page_after(at)
            else:
                w, h = pdf.page_size(at)
                pdf.insert_blank_page(at + 1, w, h)
        src = set(self.pages)
        new_anns, new_rots, mapping = [], [], []
        for i in range(n):
            new_anns.append(anns[i])
            new_rots.append(rots[i])
            mapping.append(i)
            if i in src:
                new_anns.append(copy.deepcopy(anns[i]) if self.kind == "dup" else [])
                new_rots.append(rots[i] if self.kind == "dup" else 0)
                mapping.append(None)
        s.set_page_state(new_anns, new_rots)
        self._finish(mapping)

    def undo(self):
        s = self.session
        pdf = s.pdf
        total = pdf.page_count
        pdf.delete_pages(self.new_positions)
        if self._before is not None:
            s.set_page_state(*self._before)
        added = set(self.new_positions)
        self._finish([i for i in range(total) if i not in added])


class ZOrderCommand(_AnnotationCommandBase):
    """Bir işareti katman sırasında en öne/en arkaya taşır."""

    def __init__(self, session, page, ann: Annotation, to_front: bool, on_change=None,
                 label="Katman Sırası"):
        super().__init__(session, page, on_change, label)
        self.ann = ann
        self.to_front = to_front
        self.old_index: Optional[int] = None

    def redo(self):
        lst = self.session.annotations.get(self.page, [])
        if self.ann in lst:
            self.old_index = lst.index(self.ann)
            lst.remove(self.ann)
            lst.append(self.ann) if self.to_front else lst.insert(0, self.ann)
        self._notify()

    def undo(self):
        lst = self.session.annotations.get(self.page, [])
        if self.ann in lst and self.old_index is not None:
            lst.remove(self.ann)
            idx = min(self.old_index, len(lst))
            lst.insert(idx, self.ann)
        self._notify()



class NoteStateCommand(_AnnotationCommandBase):
    """Notun metnini / yanıtlarını / çözüldü durumunu değiştirir (geri alınabilir)."""

    def __init__(self, session, page, ann: "NoteAnnotation", new_state: dict, on_change=None,
                 label="Not Değişikliği"):
        super().__init__(session, page, on_change, label)
        self.ann = ann
        self.old = ann.snapshot()
        self.new = new_state

    def redo(self):
        self.ann.restore(self.new)
        self._notify()

    def undo(self):
        self.ann.restore(self.old)
        self._notify()


class CropPagesCommand(QUndoCommand):
    """Sayfaları kırpar: görünür alan küçülür, mevcut işaretler yeni orijine göre kaydırılır."""

    def __init__(self, session: "DocumentSession", crops: Dict[int, "fitz.Rect"],
                 on_done: Optional[Callable[[], None]] = None, label="Sayfaları Kırp"):
        super().__init__(label)
        self.session = session
        self.crops = dict(crops)               # sayfa -> görünür (döndürülmüş) koordinatta yeni alan
        self.on_done = on_done
        self._old: Dict[int, "fitz.Rect"] = {}

    def redo(self):
        pdf = self.session.pdf
        for idx, vis in self.crops.items():
            self._old[idx] = pdf.crop_page(idx, vis)
            for ann in self.session.annotations.get(idx, []):
                ann.translate(-vis.x0, -vis.y0)
        if self.on_done:
            self.on_done()

    def undo(self):
        pdf = self.session.pdf
        for idx, vis in self.crops.items():
            if idx in self._old:
                pdf.restore_cropbox(idx, self._old[idx])
            for ann in self.session.annotations.get(idx, []):
                ann.translate(vis.x0, vis.y0)
        if self.on_done:
            self.on_done()



class DocContentCommand(QUndoCommand):
    """Belge içeriğini bütünüyle değiştiren (zaten uygulanmış) toplu düzeltmeyi geri alınabilir yapar:
    önce/sonra belge baytları saklanır. İlk `redo()` (yığına itme anı) bir şey yapmaz; değişiklik o sırada uygulanmıştır."""

    def __init__(self, session: "DocumentSession", label: str, before: bytes, after: bytes,
                 on_change: Optional[Callable[[], None]] = None):
        super().__init__(label)
        self.session = session
        self.before, self.after = before, after
        self.on_change = on_change
        self._first = True

    def redo(self):
        if self._first:
            self._first = False
            return
        self.session.pdf.replace_content(self.after)
        if self.on_change:
            self.on_change()

    def undo(self):
        self.session.pdf.replace_content(self.before)
        if self.on_change:
            self.on_change()


class PagesReplaceCommand(DocContentCommand):
    """Seçili sayfaların (taranıp) yerine konması: belge baytlarıyla birlikte o sayfalardaki işaretler de geri alınabilir.
    İşaretler tarama görüntüsüne pişmiş olduğundan değişiklik anında silinir (`session.annotations`)."""

    def __init__(self, session, label, before, after, pages, on_change=None):
        super().__init__(session, label, before, after, on_change)
        self.pages = list(pages)
        self._removed = {p: list(session.annotations.get(p, [])) for p in self.pages}
        for p in self.pages:
            session.annotations.pop(p, None)

    def redo(self):
        if not self._first:
            for p in self.pages:
                self.session.annotations.pop(p, None)
        super().redo()

    def undo(self):
        for p, lst in self._removed.items():
            if lst:
                self.session.annotations[p] = list(lst)
        super().undo()


class FormValuesCommand(QUndoCommand):
    """Form alanlarının değerlerini yazar (ad -> değer; reset=True: tümünü boşalt).
    Hesaplanan alanlar her seferinde yeniden hesaplanır."""

    def __init__(self, session: "DocumentSession", values: Optional[Dict[str, str]] = None,
                 reset: bool = False, on_done: Optional[Callable[[List[int]], None]] = None,
                 label="Form Doldur"):
        super().__init__(label)
        self.session = session
        self.values = dict(values or {})
        self.reset = reset
        self.on_done = on_done
        self._before: Optional[Dict[str, str]] = None
        self._after: Optional[Dict[str, str]] = None

    def _apply(self, values: Dict[str, str]) -> List[int]:
        import forms
        pdf = self.session.pdf
        with pdf.lock:
            pages = set(forms.apply_values(pdf.doc, values))
            pages.update(forms.recalculate(pdf.doc))
        return sorted(pages)

    def redo(self):
        import forms
        pdf = self.session.pdf
        if self._after is None:
            with pdf.lock:
                self._before = forms.snapshot_values(pdf.doc)
                if self.reset:
                    pages = forms.reset_values(pdf.doc)
                else:
                    pages = forms.apply_values(pdf.doc, self.values)
                    pages = sorted(set(pages) | set(forms.recalculate(pdf.doc)))
                after = forms.snapshot_values(pdf.doc)
            self._after = {k: v for k, v in after.items() if self._before.get(k) != v}
            self._before = {k: self._before.get(k, "") for k in self._after}
        else:
            pages = self._apply(self._after)
        if self.on_done:
            self.on_done(pages)

    def undo(self):
        pages = self._apply(self._before or {})
        if self.on_done:
            self.on_done(pages)


class FormFieldCommand(QUndoCommand):
    """Form alanı ekler (old=None), siler (new=None) ya da özelliklerini değiştirir.
    Tanımlar forms.field_spec biçimindedir; alan /NM kimliğini korur."""

    def __init__(self, session: "DocumentSession", page: int, old_spec: Optional[dict],
                 new_spec: Optional[dict], on_done: Optional[Callable[[List[int]], None]] = None,
                 label="Form Alanı"):
        super().__init__(label)
        self.session = session
        self.page = page
        self.old_spec = dict(old_spec) if old_spec else None
        self.new_spec = dict(new_spec) if new_spec else None
        self.on_done = on_done

    def _swap(self, remove: Optional[dict], add: Optional[dict]) -> None:
        import forms
        pdf = self.session.pdf
        with pdf.lock:
            if remove:
                forms.delete_field(pdf.doc, self.page, remove["nm"])
            if add:
                add["nm"] = forms.add_field(pdf.doc, self.page, add)
            forms.recalculate(pdf.doc)
        if self.on_done:
            self.on_done(list(range(pdf.page_count)))

    def redo(self):
        self._swap(self.old_spec, self.new_spec)

    def undo(self):
        self._swap(self.new_spec, self.old_spec)


# ---------------------------------------------------------------------------
# Belge oturumu — açık bir PDF'in tüm durumu
# ---------------------------------------------------------------------------
class DocumentSession:
    """Açık bir PDF'in TÜM durumu: belge + işaretler + kendi QUndoStack'i +
    aktif sayfa. MainWindow, sekmeli çoklu belge yönetimi için bir
    DocumentSession listesi tutar."""

    def __init__(self, pdf, path: str):
        self.pdf = pdf                       # pdf_engine.PDFDocument
        self.path = path
        self.title = os.path.basename(path)
        self.annotations: Dict[int, List[Annotation]] = {i: [] for i in range(pdf.page_count)}
        self.current_page = 0
        self.undo_stack = QUndoStack()
        self.undo_stack.setUndoLimit(500)
        self.edit_rev = 0                              # her değişiklikte artar (kurtarma yedeği güncel mi)
        self.undo_stack.indexChanged.connect(self.touch)
        self.number_counter: Optional[int] = None     # None = henüz başlamadı
        self.dirty = False
        self.rotations: Dict[int, int] = {}            # sayfa -> ek döndürme (derece, 90'ın katı)
        pdf.marks_of = lambda i: self.annotations.get(i) or ()      # küçük resimler işaretleri de göstersin
        self.measure: Optional[tuple] = None           # belgenin ölçeği: (oran, birim)
        self.mark_rev = 0                              # ilk sayfanın işaretleri değiştikçe artar (tuval kartı)
        self.disk_current = not getattr(pdf, "converted", False)     # diskteki dosya, son kaydedilen durumla aynı mı
        self.pinned = False                            # sabitlenmiş sekme (solda, dar, kapatma düğmesiz)

    def touch(self, *_):
        self.edit_rev += 1

    def page_state(self) -> Tuple[List[list], List[int]]:
        """Sayfa sırasıyla işaret listeleri ve döndürmeler (sayfa yapısı komutları için)."""
        n = self.pdf.page_count
        return ([self.annotations.get(i, []) for i in range(n)], [self.rotations.get(i, 0) for i in range(n)])

    def set_page_state(self, anns: List[list], rots: List[int]) -> None:
        links = [a for lst in {id(x): x for x in [*self.annotations.values(), *anns]}.values() for a in lst
                 if isinstance(a, LinkAnnotation) and not a.uri]
        for a in links:
            a.target_list = self.annotations.get(a.page, a.target_list)
        self.annotations = {i: lst for i, lst in enumerate(anns)}
        where = {id(lst): i for i, lst in self.annotations.items()}
        for a in links:
            a.page = where.get(id(a.target_list), -1)
        self.rotations = {i: r for i, r in enumerate(rots) if r}
        self.current_page = max(0, min(self.current_page, len(anns) - 1))

    def close(self):
        """Dosya kilitlenmelerini önlemek için PyMuPDF belgesini açıkça
        kapatır (C seviyesinde bellek sızıntısını da engeller)."""
        try:
            self.pdf.close()
        except Exception:
            pass

    # -- proje (JSON) serileştirme -----------------------------------------
    def to_project_dict(self) -> dict:
        return dict(
            version=1,
            measure=list(self.measure) if self.measure else None,
            annots_taken=True,            # belgedeki PDF işaretleri de bu listenin içinde
            source_pdf=os.path.abspath(self.path),
            title=self.title,
            rotations={str(k): v for k, v in self.rotations.items()},
            annotations={str(page): [a.to_dict() for a in anns]
                         for page, anns in self.annotations.items()},
        )

    def load_project_dict(self, d: dict) -> None:
        # eski projede belgenin kendi işaretleri listede yoktur: açılışta okunanlar korunur
        own = {} if d.get("annots_taken") else self.annotations
        self.annotations = {i: list(own.get(i, [])) for i in range(self.pdf.page_count)}
        for page_str, anns in d.get("annotations", {}).items():
            page = int(page_str)
            if page not in self.annotations:
                continue
            self.annotations[page] += [Annotation.from_dict(a) for a in anns]
        self.rotations = {int(k): v for k, v in d.get("rotations", {}).items()}
        self.measure = tuple(d["measure"]) if d.get("measure") else None
        self.undo_stack.clear()
        self.dirty = False

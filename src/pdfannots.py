"""
pdfannots.py
============
İşaretleri gerçek PDF açıklaması olarak yazma ve okuma (arayüzsüz).

    write(page, pl, ann)  : vurgu, çizgi, şekil, kalem ve not → Acrobat'ta da seçilip düzenlenebilen açıklama
    take(doc)             : belgedeki açıklamaları uygulamanın işaretlerine çevirir ve belgeden ayırır

Görünüm akışını (AP) kendimiz yazarız: başka programlarda da ekrandakiyle aynı çizilir. Kendi yazdığımız her açıklama
özgün verisini `/TuvalData` anahtarında taşır; başka bir program açıklamayı değiştirdiyse bu veri yok sayılır.
Kayıpsız çevrilemeyen açıklamalar (damga, serbest metin, yanıtlı vurgular, kilitliler…) belgede olduğu gibi bırakılır.
"""

from __future__ import annotations

import base64
import json
import math
from typing import Dict, List, Optional, Tuple

import pymupdf as fitz
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor

from models import (
    Annotation, DASHES, HighlightAnnotation, InkAnnotation, LineAnnotation, NoteAnnotation, PagePlacement,
    ShapeAnnotation, qcolor_to_fitz, upright_page,
)

KEY = "TuvalData"
REAL = (HighlightAnnotation, InkAnnotation, LineAnnotation, ShapeAnnotation)
_STYLES = {"highlight": "add_highlight_annot", "underline": "add_underline_annot", "strike": "add_strikeout_annot"}
_TYPES = {fitz.PDF_ANNOT_HIGHLIGHT: "highlight", fitz.PDF_ANNOT_UNDERLINE: "underline", fitz.PDF_ANNOT_STRIKE_OUT: "strike"}
_ARROWS = (fitz.PDF_ANNOT_LE_OPEN_ARROW, fitz.PDF_ANNOT_LE_CLOSED_ARROW)
_KEEP_FLAGS = 1 | 2 | 32 | 64 | 128 | 512        # gizli, salt okunur, kilitli… olanlara dokunulmaz


# ---------------------------------------------------------------------------
# Yazma
# ---------------------------------------------------------------------------
def _bounds(a: Annotation) -> Optional[QRectF]:
    """İşaretin kapladığı alan; bilinmiyorsa None (her şeyle çakışır sayılır)."""
    if isinstance(a, InkAnnotation):
        xs, ys = [p[0] for p in a.points], [p[1] for p in a.points]
        return QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)).adjusted(-a.width, -a.width, a.width, a.width)
    if isinstance(a, LineAnnotation):
        k = max(10.0, a.width * 3.5) + a.width
        return QRectF(min(a.p1[0], a.p2[0]), min(a.p1[1], a.p2[1]), abs(a.p1[0] - a.p2[0]),
                      abs(a.p1[1] - a.p2[1])).adjusted(-k, -k, k, k)
    r = a.get_rect()
    return None if r is None else r.adjusted(-2, -2, 2, 2)


def real_ones(anns: List[Annotation]) -> List[bool]:
    """Hangileri açıklama olarak yazılabilir? Açıklamalar her zaman sayfa içeriğinin ÜSTÜNDE çizilir: üstüne metin,
    resim gibi içeriğe işlenen bir şey konmuş işaret içeriğe işlenir ki sıralama bozulmasın."""
    out, burned = [False] * len(anns), []
    for i in range(len(anns) - 1, -1, -1):
        a = anns[i]
        if isinstance(a, NoteAnnotation):
            out[i] = True
            continue
        b = _bounds(a)
        if isinstance(a, REAL) and all(b is not None and x is not None and not b.intersects(x) for x in burned):
            out[i] = True
        else:
            burned.append(b)
    return out


def _n(v: float) -> str:
    return f"{v:.3f}".rstrip("0").rstrip(".") or "0"


class _Pen:
    """PDF çizim komutları; noktalar sayfa koordinatından PDF uzayına çevrilir."""

    def __init__(self, page, pl):
        self.inv = ~page.transformation_matrix
        self.pl = pl
        self.ops: List[str] = []
        self.xs: List[float] = []
        self.ys: List[float] = []

    def p(self, x, y) -> str:
        q = self.pl.pt(x, y) * self.inv
        self.xs.append(q.x)
        self.ys.append(q.y)
        return f"{_n(q.x)} {_n(q.y)}"

    def color(self, c: Optional[QColor], op: str) -> None:
        if c is not None:
            self.ops.append(" ".join(_n(v) for v in qcolor_to_fitz(c)) + " " + op)

    def line(self, a, b) -> None:
        self.ops.append(f"{self.p(*a)} m {self.p(*b)} l S")

    def box(self, r: QRectF) -> None:
        pts = [(r.left(), r.top()), (r.right(), r.top()), (r.right(), r.bottom()), (r.left(), r.bottom())]
        self.ops.append(f"{self.p(*pts[0])} m " + " ".join(f"{self.p(*q)} l" for q in pts[1:]) + " h")

    def oval(self, r: QRectF) -> None:
        k, cx, cy = 0.5522847498, r.center().x(), r.center().y()
        w, h = r.width() / 2, r.height() / 2
        self.ops.append(f"{self.p(cx + w, cy)} m")
        for a, b, c in (((cx + w, cy + h * k), (cx + w * k, cy + h), (cx, cy + h)),
                        ((cx - w * k, cy + h), (cx - w, cy + h * k), (cx - w, cy)),
                        ((cx - w, cy - h * k), (cx - w * k, cy - h), (cx, cy - h)),
                        ((cx + w * k, cy - h), (cx + w, cy - h * k), (cx + w, cy))):
            self.ops.append(f"{self.p(*a)} {self.p(*b)} {self.p(*c)} c")
        self.ops.append("h")

    def rect(self, pad: float) -> str:
        return " ".join(_n(v) for v in (min(self.xs) - pad, min(self.ys) - pad, max(self.xs) + pad, max(self.ys) + pad))


def _dash_ops(dash: str, width: float) -> str:
    return "[" + " ".join(_n(k * max(0.3, width)) for k in DASHES[dash]) + "] 0 d" if dash in DASHES else "[] 0 d"


def _draw(pen: _Pen, a: Annotation) -> Tuple[float, float, float, bool]:
    """İşareti çizer; (kenar payı, dolgu opaklığı, çizgi opaklığı, çarpma) döndürür."""
    if isinstance(a, HighlightAnnotation):
        pen.color(a.color, "rg")
        for r in a.shapes():
            pen.box(r)
            pen.ops.append("f")
        for r in a.rects:                                 # kutu, satırın tamamını kapsasın (seçmesi kolay olsun)
            pen.p(r.left(), r.top())
            pen.p(r.right(), r.bottom())
        return 0.5, a.opacity, a.opacity, a.style == "highlight"
    if isinstance(a, ShapeAnnotation):
        stroke = a.outline is not None and a.width > 0
        pen.color(a.fill, "rg")
        if stroke:
            pen.color(a.outline, "RG")
            pen.ops.append(f"{_n(a.width)} w 1 J 1 j {_dash_ops(a.dash, a.width)}")
        (pen.oval if a.kind == "oval" else pen.box)(a.rect)
        pen.ops.append("B" if stroke and a.fill is not None else "S" if stroke else "f" if a.fill is not None else "n")
        return a.width / 2 + 0.5, a.fill_opacity, 1.0, False
    pen.color(a.color, "RG")
    pen.ops.append(f"{_n(a.width)} w 1 J 1 j")
    if isinstance(a, LineAnnotation):
        segs = a._segments()
        pen.ops.append(_dash_ops(a.dash, a.width))
        pen.line(*segs[0])
        pen.ops.append("[] 0 d")
        for s in segs[1:]:
            pen.line(*s)
    else:
        segs = a._segments()
        if segs:
            pen.ops.append(f"{pen.p(*segs[0][0])} m")
            pen.ops += [f"{pen.p(*c1)} {pen.p(*c2)} {pen.p(*p3)} c" for _p0, c1, c2, p3 in segs]
            pen.ops.append("S")
        else:
            q = a.points[-1] if len(a.points) > 1 else (a.points[0][0] + 0.1, a.points[0][1])
            pen.line(a.points[0], q)
    return a.width / 2 + 0.5, a.opacity, a.opacity, False


def _create(page, pl, a: Annotation):
    """Açıklama sözlüğünü PyMuPDF ile kurar (tür, noktalar, renk, kalınlık)."""
    if isinstance(a, HighlightAnnotation):
        quads = [fitz.Quad(pl.pt(r.left(), r.top()), pl.pt(r.right(), r.top()), pl.pt(r.left(), r.bottom()),
                           pl.pt(r.right(), r.bottom())) for r in a.rects]
        an = getattr(page, _STYLES[a.style])(quads=quads)
        an.set_colors(stroke=qcolor_to_fitz(a.color))
    elif isinstance(a, InkAnnotation):
        pts = a.points if len(a.points) > 1 else [a.points[0], (a.points[0][0] + 0.1, a.points[0][1])]
        an = page.add_ink_annot([[tuple(pl.pt(*p)) for p in pts]])
        an.set_border(width=a.width)
        an.set_colors(stroke=qcolor_to_fitz(a.color))
    elif isinstance(a, LineAnnotation):
        an = page.add_line_annot(pl.pt(*a.p1), pl.pt(*a.p2))
        an.set_border(width=a.width, dashes=[round(k * a.width) or 1 for k in DASHES[a.dash]] if a.dash else None)
        an.set_colors(stroke=qcolor_to_fitz(a.color))
        arrow, none = fitz.PDF_ANNOT_LE_OPEN_ARROW, fitz.PDF_ANNOT_LE_NONE
        an.set_line_ends(arrow if a.arrow and a.both else none, arrow if a.arrow else none)
    else:
        an = (page.add_circle_annot if a.kind == "oval" else page.add_rect_annot)(pl.rect(a.rect))
        an.set_border(width=a.width if a.outline is not None else 0,
                      dashes=[round(k * a.width) or 1 for k in DASHES[a.dash]] if a.dash else None)
        an.set_colors(stroke=qcolor_to_fitz(a.outline) if a.outline is not None else [],
                      fill=qcolor_to_fitz(a.fill) if a.fill is not None else [])
    op = a.fill_opacity if isinstance(a, ShapeAnnotation) and a.fill is not None else getattr(a, "opacity", 1.0)
    an.set_opacity(op)
    an.set_info(title=a.author or "", content=a.comment or "")
    an.update()
    return an


def write(page: "fitz.Page", pl: PagePlacement, a: Annotation) -> None:
    """İşareti sayfaya gerçek açıklama olarak ekler. `page` dik olmalı (`upright_page`)."""
    doc = page.parent
    if isinstance(a, NoteAnnotation):
        an = a.apply_to_page(page, None, pl)
        if an is not None:
            _remember(doc, page, pl, an.xref, a)
        return
    an = _create(page, pl, a)
    pen = _Pen(page, pl)
    pad, ca, CA, multiply = _draw(pen, a)
    box = pen.rect(pad)
    ap = doc.get_new_xref()
    doc.update_object(ap, f"<</Type/XObject/Subtype/Form/BBox[{box}]/Resources<</ExtGState<</G<</Type/ExtGState/ca {_n(ca)}"
                          f"/CA {_n(CA)}{'/BM/Multiply' if multiply else ''}>>>>>>>>")
    doc.update_stream(ap, ("q /G gs\n" + "\n".join(pen.ops) + "\nQ").encode(), new=True)
    doc.xref_set_key(an.xref, "AP", f"<</N {ap} 0 R>>")
    doc.xref_set_key(an.xref, "Rect", f"[{box}]")
    _remember(doc, page, pl, an.xref, a)


def _mark(doc, page_xref: int, rot: int, xref: int) -> list:
    """Açıklamanın başka bir programda değişip değişmediğini anlamaya yarayan iz."""
    out = [rot]
    for x, key in ((xref, "Rect"), (page_xref, "CropBox"), (xref, "C"), (xref, "IC"), (xref, "CA")):
        kind, val = doc.xref_get_key(x, key)
        try:
            out.append([round(float(v), 1) for v in val.strip("[]").split()] if kind != "null" else None)
        except ValueError:
            out.append(val)
    kind, val = doc.xref_get_key(xref, "Contents")
    out.append(val if kind != "null" else "")
    return out


def _remember(doc, page, pl, xref: int, a: Annotation) -> None:
    doc.xref_set_key(xref, "NM", fitz.get_pdf_str(a.uid))
    data = json.dumps(dict(a=a.to_dict(), m=_mark(doc, page.xref, pl.rot, xref)))
    doc.xref_set_key(xref, KEY, fitz.get_pdf_str(base64.b64encode(data.encode()).decode()))


# ---------------------------------------------------------------------------
# Okuma
# ---------------------------------------------------------------------------
def _own(doc, page_xref: int, rot: int, xref: int) -> Optional[Annotation]:
    kind, val = doc.xref_get_key(xref, KEY)
    if kind != "string":
        return None
    try:
        d = json.loads(base64.b64decode(val))
        if d["m"] != json.loads(json.dumps(_mark(doc, page_xref, rot, xref))):
            return None                                    # başka program taşımış / boyamış
        return Annotation.from_dict(d["a"])
    except (ValueError, KeyError, TypeError):
        return None


def _qcolor(c) -> Optional[QColor]:
    if not c:
        return None
    c = [max(0.0, min(1.0, float(v))) for v in c]
    if len(c) == 1:
        return QColor.fromRgbF(c[0], c[0], c[0])
    if len(c) == 3:
        return QColor.fromRgbF(*c)
    return QColor.fromCmykF(*c).toRgb() if len(c) == 4 else None


def _dash_of(b: dict) -> Optional[str]:
    """Kenarlık deseni: "" düz, "dash"/"dot"; tanınmayan biçimde None."""
    if (b.get("clouds") or 0) > 0 or (b.get("style") or "S") not in ("S", "D"):
        return None
    d = [float(v) for v in b.get("dashes") or () if v is not None]
    if not d or not any(d):
        return ""
    return "dot" if d[0] <= max(1.0, float(b.get("width") or 1)) else "dash"


def _foreign(an, pl: PagePlacement) -> Optional[Annotation]:
    """Başka programın açıklamasını işarete çevirir; kayıpsız çevrilemiyorsa None."""
    kind, info = an.type[0], an.info
    back = ~pl.matrix if pl.rot else fitz.Identity

    def pts(seq):
        return [fitz.Point(p) * back for p in seq]
    op = an.opacity if 0 <= an.opacity <= 1 else 1.0
    stroke = _qcolor(an.colors.get("stroke"))
    b = an.border or {}
    width = float(b.get("width") if (b.get("width") or -1) >= 0 else 1.0)
    out: Optional[Annotation] = None
    if kind in _TYPES:
        v = pts(an.vertices or [])
        rects = []
        for i in range(0, len(v) - 3, 4):
            q = v[i:i + 4]
            ul, ur, ll, lr = q
            flat = abs(ul.x - ll.x) <= 1 and abs(ur.x - lr.x) <= 1 and abs(ul.y - ur.y) <= 1 and abs(ll.y - lr.y) <= 1
            side = abs(ul.y - ll.y) <= 1 and abs(ur.y - lr.y) <= 1 and abs(ul.x - ur.x) <= 1 and abs(ll.x - lr.x) <= 1
            if not (flat and ll.y > ul.y) and not (kind == fitz.PDF_ANNOT_HIGHLIGHT and (flat or side)):
                return None                               # eğik metin; yan yatmış metnin altı / üstü çizilisi
            x0, y0 = min(p.x for p in q), min(p.y for p in q)
            rects.append(QRectF(x0, y0, max(p.x for p in q) - x0, max(p.y for p in q) - y0))
        if rects and stroke is not None:
            out = HighlightAnnotation(rects[0], stroke, op, rects, _TYPES[kind])
    elif kind == fitz.PDF_ANNOT_INK:
        strokes = an.vertices or []
        if len(strokes) == 1 and strokes[0] and stroke is not None and _dash_of(b) == "":
            out = InkAnnotation([tuple(p) for p in pts(strokes[0])], stroke, width, op)
    elif kind == fitz.PDF_ANNOT_LINE:
        v, ends = pts(an.vertices or []), an.line_ends or (0, 0)
        dash = _dash_of(b)
        first, last = ends[0] in _ARROWS, ends[1] in _ARROWS
        plain = all(e in _ARROWS or e == fitz.PDF_ANNOT_LE_NONE for e in ends)
        if len(v) == 2 and plain and stroke is not None and dash is not None:
            p1, p2 = tuple(v[0]), tuple(v[1])
            if first and not last:
                p1, p2, last = p2, p1, True
            out = LineAnnotation(p1, p2, stroke, width, op, last, first and last, dash)
    elif kind in (fitz.PDF_ANNOT_SQUARE, fitz.PDF_ANNOT_CIRCLE):
        fill, dash = _qcolor(an.colors.get("fill")), _dash_of(b)
        solid = op >= 0.999 or stroke is None or width <= 0      # bizde çizgi her zaman tam opak
        if dash is not None and solid and (fill is not None or stroke is not None):
            r = fitz.Rect(an.rect)
            k = width / 2 if stroke is not None else 0
            r = (fitz.Rect(r.x0 + k, r.y0 + k, r.x1 - k, r.y1 - k) * back).normalize()
            out = ShapeAnnotation(QRectF(r.x0, r.y0, r.width, r.height), "oval" if kind == fitz.PDF_ANNOT_CIRCLE else "rect",
                                  fill, stroke if width > 0 else None, width, op if fill is not None else 1.0, dash)
    elif kind == fitz.PDF_ANNOT_TEXT:
        tl = fitz.Rect(an.rect).tl * back if not pl.rot else (fitz.Rect(an.rect) * back).normalize().tl
        note = NoteAnnotation(tl.x, tl.y, info.get("content", "") or "", stroke or QColor("#ffd23f"),
                              info.get("title", ""), _date(info.get("creationDate") or info.get("modDate") or ""))
        note.author = info.get("title", "")
        return note
    if out is not None:
        out.comment, out.author = info.get("content", "") or "", info.get("title", "") or ""
    return out


def _date(s: str) -> str:
    """D:20260105103000+03'00' → 2026-01-05T10:30:00"""
    d = s[2:] if s.startswith("D:") else s
    return (f"{d[:4]}-{d[4:6]}-{d[6:8]}T{d[8:10] or '00'}:{d[10:12] or '00'}:{d[12:14] or '00'}"
            if len(d) >= 8 and d[:8].isdigit() else "")


def take(doc: "fitz.Document") -> Dict[int, List[Annotation]]:
    """Çevrilebilen açıklamaları belgeden çıkarıp işaret listesi olarak döndürür (sıra korunur)."""
    out: Dict[int, List[Annotation]] = {}
    if not doc.is_pdf:
        return out
    for pno in range(doc.page_count):
        if doc.xref_get_key(doc.page_xref(pno), "Annots")[0] == "null":     # sayfayı yüklemeden: çoğu sayfada açıklama yok
            continue
        page = doc[pno]
        xrefs = [x for x, t, _id in page.annot_xrefs() if t not in (fitz.PDF_ANNOT_LINK, fitz.PDF_ANNOT_WIDGET, fitz.PDF_ANNOT_POPUP)]
        if not xrefs:
            continue
        replied = {}                                       # başka bir açıklamaya bağlı olanlar: {hedef: [bağlananlar]}
        for x in xrefs:
            kind, val = doc.xref_get_key(x, "IRT")
            if kind == "xref":
                replied.setdefault(int(val.split()[0]), []).append(x)
        children = {c for lst in replied.values() for c in lst}
        got: List[Tuple[int, Annotation]] = []
        with upright_page(page) as pl:
            anns = {an.xref: an for an in page.annots()}
            for x in xrefs:
                an = anns.get(x)
                if an is None or x in children or an.flags & _KEEP_FLAGS or doc.xref_get_key(x, "OC")[0] != "null":
                    continue
                try:
                    own = _own(doc, page.xref, pl.rot, x)
                    a = own or _foreign(an, pl)
                    if a is not None and replied.get(x) and not (isinstance(a, NoteAnnotation) and _join(a, replied, x, anns, doc)):
                        a = None                           # yanıtları taşıyamayacağımız açıklama yerinde kalır
                except Exception:
                    a = None                               # bozuk açıklama belgeyi açmayı engellemesin
                if a is not None and _finite(a):
                    got.append((x, a))
            for x, _a in got:
                page.delete_annot(page.load_annot(x))      # bağlı yanıt ve açılır pencereleri de siler
        if got:
            out[pno] = [a for _x, a in got]
    return out


def _join(note: NoteAnnotation, replied, x: int, anns, doc) -> bool:
    """Notun yanıtlarını (yanıta yanıt dahil) ekler; durum bilgisi gibi taşınamayan bir şey varsa False."""
    todo = list(replied.get(x, []))
    while todo:
        c = todo.pop(0)
        an = anns.get(c)
        if an is None or an.type[0] != fitz.PDF_ANNOT_TEXT or doc.xref_get_key(c, "StateModel")[0] != "null":
            return False
        note.replies.append(dict(author=an.info.get("title", ""), created=_date(an.info.get("creationDate") or ""),
                                 text=an.info.get("content", "")))
        todo += replied.get(c, [])
    return True


def _finite(a: Annotation) -> bool:
    r = QRectF(a.x, a.y, 1, 1) if isinstance(a, NoteAnnotation) else _bounds(a)
    return r is not None and all(math.isfinite(v) and abs(v) < 1e5 for v in (r.x(), r.y(), r.width(), r.height()))

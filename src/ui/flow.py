"""Çalışma Alanı'ndaki otomasyon adımı kutusu ve adımların ayar pencereleri (motor: deskflow.py)."""
from __future__ import annotations

import os
import uuid
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGraphicsItem,
                               QGraphicsObject, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget)

import docsec
import pii
import deskflow as wf
from ui import theme
from ui.icons import pixmap as icon_pixmap
from ui.pickgrid import PickGrid

NODE_W, NODE_H = 240, 80


def soft_shadow(p: QPainter, r: QRectF, radius: float, lifted: bool = False):
    """Birkaç saydam katmanla yumuşak gölge (efekt nesnesi kaydırmayı yavaşlatırdı)."""
    p.setPen(Qt.PenStyle.NoPen)
    dark = theme.name() == "dark"
    c = QColor(0, 0, 0, 26) if dark else QColor(11, 43, 39, 11)
    p.setBrush(c)
    for i in range(1, 7 if lifted else 5):
        p.drawRoundedRect(r.adjusted(-i, 2 - i * 0.3, i, 2 + i * 1.7), radius + i, radius + i)


class StepNode(QGraphicsObject):
    W, H = NODE_W, NODE_H

    def __init__(self, kind: str, params: Optional[dict] = None, nid: str = ""):
        super().__init__()
        self.kind, self.params = kind, dict(params or {})
        self.nid = nid or uuid.uuid4().hex[:10]
        self.status = ""                     # son çalıştırmanın sonucu
        self.bad = False                     # sorunlu adım kırmızı çerçeveyle gösterilir
        self._hover = False
        self.setAcceptHoverEvents(True)
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setZValue(1)
        self.refresh()

    @property
    def spec(self) -> wf.Kind:
        return wf.KINDS[self.kind]

    def refresh(self):
        self.setToolTip(f"{self.spec.title}\n{wf.summary(self.kind, self.params)}")
        self.update()

    def set_params(self, params: dict):
        self.params, self.status, self.bad = dict(params), "", False
        self.refresh()

    def boundingRect(self):
        return QRectF(-10, -10, self.W + 20, self.H + 26)

    def shape(self):
        p = QPainterPath()
        p.addRect(QRectF(0, 0, self.W, self.H))
        return p

    def scene_rect(self) -> QRectF:
        return QRectF(self.pos().x(), self.pos().y(), self.W, self.H)

    def hoverEnterEvent(self, _e):
        self._hover = True
        self.update()

    def hoverLeaveEvent(self, _e):
        self._hover = False
        self.update()

    def paint(self, p: QPainter, _opt, _w=None):
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        body = QRectF(0, 0, self.W, self.H)
        color = QColor(self.spec.color)
        if theme.name() == "dark":
            color = color.lighter(135)
        soft_shadow(p, body, 18, self._hover)
        sel = self.isSelected()
        if sel or self.bad:
            p.setPen(QPen(theme.qcolor("danger" if self.bad else "accent"), 3))
        p.setBrush(theme.qcolor("surface"))
        p.drawRoundedRect(body, 18, 18)
        soft = QColor(color)
        soft.setAlphaF(0.17)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(soft)
        p.drawRoundedRect(QRectF(16, 17, 46, 46), 13, 13)
        p.drawPixmap(QRectF(27, 28, 24, 24), icon_pixmap(self.spec.icon, 72, color.name(), 1.0), QRectF(0, 0, 72, 72))

        ready = wf.is_ready(self.kind, self.params)
        f = QFont(p.font())
        f.setPixelSize(15)
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(theme.qcolor("text"))
        x, w = 76, self.W - 76 - 16
        p.drawText(QRectF(x, 18, w, 22), Qt.AlignmentFlag.AlignVCenter,
                   QFontMetricsF(f).elidedText(self.spec.title, Qt.TextElideMode.ElideRight, w))
        f.setPixelSize(12)
        f.setWeight(QFont.Weight.Medium)
        p.setFont(f)
        p.setPen(theme.qcolor("danger" if self.bad else "accent_text" if self.status else
                              "text_muted" if ready else "warning"))
        text = self.status or wf.summary(self.kind, self.params)
        mode = Qt.TextElideMode.ElideMiddle if self.kind in ("folder", "save") else Qt.TextElideMode.ElideRight
        p.drawText(QRectF(x, 41, w, 18), Qt.AlignmentFlag.AlignVCenter, QFontMetricsF(f).elidedText(text, mode, w))

    def in_point(self) -> QPointF:
        return self.pos() + QPointF(0, self.H / 2)

    def to_dict(self) -> dict:
        return dict(id=self.nid, kind=self.kind, params=self.params, pos=[round(self.pos().x(), 1), round(self.pos().y(), 1)])


# ---------------------------------------------------------------------------
# Ayar pencereleri
# ---------------------------------------------------------------------------
class _StepDialog(QDialog):
    """Başlık + form + Tamam/Vazgeç; `valid()` boşken Tamam kapalıdır."""

    def __init__(self, title: str, hint: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(440)
        v = QVBoxLayout(self)
        v.setSpacing(12)
        lbl = QLabel(hint)
        lbl.setObjectName("hint")
        lbl.setWordWrap(True)
        v.addWidget(lbl)
        self.form = QFormLayout()
        v.addLayout(self.form)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.btn_ok = bb.button(QDialogButtonBox.StandardButton.Ok)
        self.btn_ok.setText("Tamam")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Vazgeç")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)
        self.valid = lambda: True

    def sync(self, *_):
        self.btn_ok.setEnabled(bool(self.valid()))

    def combo(self, label, entries, current):
        c = QComboBox()
        for key, text in entries:
            c.addItem(text, key)
        c.setCurrentIndex(max(0, c.findData(current)))
        self.form.addRow(label, c)
        return c

    def folder(self, label, value):
        e = QLineEdit(value)
        e.textChanged.connect(self.sync)
        b = QPushButton("Gözat…")
        b.setAutoDefault(False)

        def browse():
            d = QFileDialog.getExistingDirectory(self, label, e.text())
            if d:
                e.setText(os.path.normpath(d))
        b.clicked.connect(browse)
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(e, 1)
        h.addWidget(b)
        self.form.addRow(label, box)
        return e


def step_dialog(parent, kind: str, p: dict, stamps=(), docs=()):
    """(pencere, değerleri veren işlev). docs: "redact" için sansürü olan açık belgeler
    [(başlık, marks_listesi)], "rotate" için adıma gelen dosyalar [pickgrid.Entry]."""
    title = wf.KINDS[kind].title
    if kind == "folder":
        d = _StepDialog(title, "Klasör (alt klasörler dahil) akış her çalıştığında yeniden okunur.", parent)
        e = d.folder("Klasör", p.get("folder", ""))
        d.valid = lambda: os.path.isdir(e.text().strip())
        w = d.combo("Alınacaklar", wf.FOLDER_WHAT.items(), p.get("what", "pdf" if p.get("folder") else "all"))

        def get():
            f = e.text().strip()
            rot = p.get("rot") if f == p.get("folder") else None      # başka klasörün döndürmeleri taşınmaz
            return dict(folder=f, what=w.currentData(), **({"rot": rot} if rot else {}))
    elif kind == "save":
        d = _StepDialog(title, "Sonuçlar buraya yeni dosya olarak yazılır. Var olan dosyaların üzerine yazılmaz.", parent)
        e = d.folder("Klasör", p.get("folder", ""))
        s = QLineEdit(p.get("suffix", "_islenmis"))
        s.setPlaceholderText("boş bırakılabilir")
        d.form.addRow("Ad eki", s)
        ph = d.combo("Fotoğraflar", [("same", "Fotoğraf olarak kalsın"), ("pdf", "PDF'e çevrilsin")],
                     p.get("images", "pdf" if p.get("folder") else "same"))
        d.valid = lambda: os.path.isdir(e.text().strip())
        get = lambda: dict(folder=e.text().strip(), images=ph.currentData(), suffix="".join(  # noqa: E731
            c for c in s.text().strip() if c not in '<>:"/\\|?*'))
    elif kind == "redact":
        d = _StepDialog(title, "Kutular seçtiğiniz belgeden bu adıma kopyalanır. Belgede sonradan değişiklik yaparsanız "
                        "bu pencereyi açıp yeniden seçin.", parent)
        if not docs and not p.get("marks"):
            d.form.addRow(QLabel("Önce açık bir belgede Gizle ya da Bulanıklaştır aracıyla alanı işaretleyin."))
        entries = [(i, f"{t}  ({len(m)} kutu)") for i, (t, m) in enumerate(docs)]
        if p.get("marks"):
            entries.insert(0, (-1, f"Kayıtlı: {p.get('source', '')}  ({len(p['marks'])} kutu)"))
        c = d.combo("Sansür kaynağı", entries, entries[0][0] if entries else None)
        sc = d.combo("Nereye", [("same", "Aynı sayfa numaralarına"), ("all", "Tüm sayfalara")], p.get("scope", "same"))

        def get():
            i = c.currentData()
            src, marks = (p.get("source", ""), p["marks"]) if i == -1 else docs[i]
            return dict(source=src, marks=marks, scope=sc.currentData())
        d.valid = lambda: c.count() > 0
    elif kind == "kvkk":
        d = _StepDialog(title, "Bulunan veriler kalıcı olarak silinir. Otomatik arama her şeyi yakalayamayabilir, "
                        "çıktıları gözden geçirin.", parent)
        old = p.get("kinds", list(pii.CATEGORIES))
        boxes = {}
        for k, name in pii.CATEGORIES.items():
            boxes[k] = QCheckBox(name)
            boxes[k].setChecked(k in old)
            boxes[k].toggled.connect(d.sync)
            d.form.addRow("", boxes[k])
        o = QCheckBox("Taranmış sayfaları OCR ile oku (yavaş)")
        o.setChecked(bool(p.get("ocr")))
        d.form.addRow("", o)
        d.valid = lambda: any(b.isChecked() for b in boxes.values())
        get = lambda: dict(kinds=[k for k, b in boxes.items() if b.isChecked()], ocr=o.isChecked())  # noqa: E731
    elif kind == "stamp":
        d = _StepDialog(title, "Damgalar, damga kütüphanenizden gelir (Belge → Damga kütüphanesi).", parent)
        c = d.combo("Damga", [(s.key(), s.text) for s in stamps], p.get("key"))
        pos = d.combo("Yer", wf.POSITIONS.items(), p.get("pos", "tr"))
        pg = d.combo("Sayfalar", wf.PAGES.items(), p.get("pages", "first"))
        dt = QCheckBox("Altına çalıştırma tarihini yaz")
        dt.setChecked(p.get("date", True))
        d.form.addRow("", dt)
        d.valid = lambda: c.count() > 0
        get = lambda: dict(key=c.currentData(), text=c.currentText(), pos=pos.currentData(),  # noqa: E731
                           pages=pg.currentData(), date=dt.isChecked())
    elif kind == "rotate":
        d = _StepDialog(title, "Hepsini aynı yöne çevirin ya da yalnız istediğiniz fotoğraf ve belgeleri seçip döndürün.", parent)
        which = d.combo("Döndürülecekler", [("all", "Gelen her dosya"), ("pick", "Yalnız seçtiklerim")],
                        "pick" if "only" in p else "all")
        c = d.combo("Yön", [(90, "Sağa 90°"), (270, "Sola 90°"), (180, "180°")], p.get("angle", 90))
        d.grid = grid = PickGrid(list(docs), p.get("only"))
        none = QLabel("Seçim yapabilmek için önce bu adıma bir klasör, belge ya da grup bağlayın.")
        none.setObjectName("hintWarn")
        none.setWordWrap(True)
        d.layout().insertWidget(2, none)
        d.layout().insertWidget(3, grid, 1)
        d.finished.connect(lambda _r: grid.stop())

        def mode(*_):
            pick = which.currentData() == "pick"
            d.form.setRowVisible(c, not pick)
            none.setVisible(pick and not docs)
            grid.setVisible(pick and bool(docs))
            if pick and docs:
                d.resize(max(d.width(), 900), max(d.height(), 640))
            d.sync()
        d.valid = lambda: which.currentData() == "all" or grid.rots()
        which.currentIndexChanged.connect(mode)
        grid.changed.connect(d.sync)
        mode()
        get = lambda: dict(only=grid.rots()) if which.currentData() == "pick" else dict(angle=c.currentData())  # noqa: E731
    elif kind == "compress":
        d = _StepDialog(title, "Dosyalar kaydedilirken küçültülür.", parent)
        c = d.combo("Düzey", [(k, v["title"]) for k, v in docsec.COMPRESS_LEVELS.items()], p.get("level", "balanced"))
        get = lambda: dict(level=c.currentData())  # noqa: E731
    elif kind == "merge":
        d = _StepDialog(title, "Gelen belgeler tek PDF olur. Sıra: bağlı kutuların tuvaldeki yeri, yukarıdan aşağıya.", parent)
        e = QLineEdit(p.get("name", "birlesik"))
        e.textChanged.connect(d.sync)
        d.form.addRow("Dosya adı", e)
        d.valid = lambda: bool(e.text().strip())
        get = lambda: dict(name=e.text().strip())  # noqa: E731
    else:
        raise ValueError(kind)
    d.sync()
    return d, get

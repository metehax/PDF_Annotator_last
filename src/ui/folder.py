"""Tuvaldeki klasör kartı (içindekiler küçük resimle görünür) ve klasörün içi penceresi.

Kart, otomasyonun "Klasörden al" adımının ta kendisidir (`StepNode`, kind="folder"): tek başına da durur, kabloyla
bir adıma da bağlanır. Ayarları: folder, what ("all" | "pdf" | "img"), rot {dosya anahtarı: açı}. Döndürmeler kartta
durur; dosyalar ancak kullanıcı "dosyalara yaz" derse değişir.
"""
from __future__ import annotations

import os
import shutil

import pymupdf as fitz
from PySide6.QtCore import QObject, QRectF, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

import deskflow as wf
from ui import theme
from ui.flow import StepNode, soft_shadow
from ui.gallery import BACKUP_DIR, apply_rotation_in_place
from ui.icons import icon, pixmap as icon_pixmap
from ui.pickgrid import PickGrid, file_thumb

FOLDER_W, FOLDER_H = 252, 226


def norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def counts_text(files) -> str:
    pdf = sum(f.lower().endswith(".pdf") for f in files)
    img = len(files) - pdf
    more = "+" if len(files) >= wf.FOLDER_MAX else ""
    return " · ".join([f"{pdf}{more} PDF"] * bool(pdf) + [f"{img}{more} fotoğraf"] * bool(img)) or "İçinde PDF ya da fotoğraf yok"


class _Signals(QObject):
    done = Signal(int, object, object)             # istek no, dosyalar | None, küçük resimler


class _ScanTask(QRunnable):
    """Klasörü arka planda okur: ağ ve OneDrive klasörleri arayüzü bekletmesin."""

    def __init__(self, sig, no, folder, what):
        super().__init__()
        self.sig, self.no, self.folder, self.what = sig, no, folder, what

    def run(self):
        files, thumbs = None, []
        try:
            if os.path.isdir(self.folder):
                files = wf.folder_files(self.folder, self.what)
                thumbs = [(norm(f), file_thumb(f, side=260)) for f in files[:4]]
        except Exception:
            pass
        try:
            self.sig.done.emit(self.no, files, thumbs)
        except RuntimeError:                       # kart bu arada silinmiş
            pass


class FolderCard(StepNode):
    W, H = FOLDER_W, FOLDER_H

    def __init__(self, params=None, nid: str = ""):
        super().__init__("folder", params, nid)
        self.files = None                          # None: daha okunmadı ya da klasör yok
        self.missing = False
        self.pms = []
        self._no = 0
        self._sig = _Signals(self)
        self._sig.done.connect(self._scanned)
        self.rescan()

    @property
    def rots(self) -> dict:
        return self.params.get("rot") or {}

    def set_params(self, params: dict):
        super().set_params(params)
        self.rescan()

    def rescan(self):
        self._no += 1
        if self.params.get("folder"):
            QThreadPool.globalInstance().start(
                _ScanTask(self._sig, self._no, self.params["folder"], self.params.get("what", "pdf")))

    def _scanned(self, no, files, thumbs):
        if no != self._no:
            return
        self.files, self.missing = files, files is None
        self.pms = [(k, QPixmap.fromImage(i)) for k, i in thumbs]
        self.update()

    def boundingRect(self):
        return QRectF(-10, -20, self.W + 20, self.H + 36)

    def paint(self, p: QPainter, _opt, _w=None):
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        body = QRectF(0, 0, self.W, self.H)
        soft_shadow(p, body, 18, self._hover)
        bad = self.bad or self.missing
        color = theme.qcolor("danger" if bad else "accent")
        shape = QPainterPath()                     # dosya klasörü biçimi: gövde + sol üstte kulak
        shape.addRoundedRect(body, 18, 18)
        ear = QPainterPath()
        ear.addRoundedRect(QRectF(0, -12, 96, 50), 14, 14)
        shape = shape.united(ear)
        p.setPen(QPen(color, 3) if self.isSelected() or bad else Qt.PenStyle.NoPen)
        p.setBrush(theme.qcolor("surface"))
        p.drawPath(shape)

        area = QRectF(12, 14, self.W - 24, 138)
        n = max(1, len(self.pms))
        cols, rows = (n, 1) if n < 4 else (2, 2)
        cw, ch = (area.width() - 6 * (cols - 1)) / cols, (area.height() - 6 * (rows - 1)) / rows
        for i in range(n):
            cell = QRectF(area.x() + (i % cols) * (cw + 6), area.y() + (i // cols) * (ch + 6), cw, ch)
            clip = QPainterPath()
            clip.addRoundedRect(cell, 9, 9)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor("surface2"))
            p.drawPath(clip)
            key, pm = self.pms[i] if self.pms else ("", QPixmap())
            if pm.isNull():
                p.drawPixmap(QRectF(cell.center().x() - 16, cell.center().y() - 16, 32, 32),
                             icon_pixmap("file" if self.pms else "folder", 96, theme.current()["text_faint"], 1.0),
                             QRectF(0, 0, 96, 96))
                continue
            if self.rots.get(key):
                pm = pm.transformed(QTransform().rotate(self.rots[key]))
            k = max(cw / pm.width(), ch / pm.height())        # hücreyi doldur; sayfanın üstü görünsün
            sw, sh = cw / k, ch / k
            y = 0 if pm.height() > pm.width() else (pm.height() - sh) / 2
            p.save()
            p.setClipPath(clip)
            p.drawPixmap(cell, pm, QRectF((pm.width() - sw) / 2, y, sw, sh))
            p.restore()
        x, w = 16, self.W - 32
        p.drawPixmap(QRectF(x, 163, 20, 20), icon_pixmap("folder", 60, color.name(), 1.0), QRectF(0, 0, 60, 60))
        f = QFont(p.font())
        f.setPixelSize(15)
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(theme.qcolor("text"))
        folder = self.params.get("folder", "")
        name = os.path.basename(folder.rstrip("\\/")) or folder or self.spec.title
        p.drawText(QRectF(x + 27, 162, w - 27, 22), Qt.AlignmentFlag.AlignVCenter,
                   QFontMetricsF(f).elidedText(name, Qt.TextElideMode.ElideMiddle, w - 27))
        f.setPixelSize(12)
        f.setWeight(QFont.Weight.Medium)
        p.setFont(f)
        if not folder:
            text, role = "Çift tıklayıp klasör seçin", "warning"
        elif self.missing:
            text, role = "Klasör bulunamadı", "danger"
        elif self.files is None:
            text, role = "Okunuyor…", "text_muted"
        else:
            turned = sum(norm(q) in self.rots for q in self.files) if self.rots else 0
            text = counts_text(self.files) + (f" · {turned} döndürüldü" if turned else "")
            role = "danger" if self.bad else "text_muted"
        p.setPen(theme.qcolor(role))
        p.drawText(QRectF(x, 190, w, 18), Qt.AlignmentFlag.AlignVCenter,
                   QFontMetricsF(f).elidedText(text, Qt.TextElideMode.ElideRight, w))


def make_node(kind: str, params=None, nid: str = "") -> StepNode:
    return FolderCard(params, nid) if kind == "folder" else StepNode(kind, params, nid)


class FolderDialog(QDialog):
    """Klasörün içi. `action`: None | ("open", [yollar]) | ("write", [(yol, açı)]) — işi ana pencere yapar."""

    def __init__(self, folder: str, entries, rots, parent=None):
        super().__init__(parent)
        self.setWindowTitle(os.path.basename(folder.rstrip("\\/")) or folder)
        self.resize(980, 700)
        self.action = None
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(10)
        self.grid = PickGrid(entries, rots)
        v.addWidget(self.grid, 1)
        hint = QLabel("Ctrl ya da sürükleyerek birden çok dosya seçin; çift tıklayınca dosya açılır. Döndürmeler bu kartta "
                      "saklanır ve akışta uygulanır; dosyaların kendisi siz “Dosyalara yaz” diyene kadar değişmez.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        h = QHBoxLayout()
        self.btn_write = QPushButton(icon("save"), "")
        self.btn_write.setObjectName("secondary")
        self.btn_write.setToolTip("Döndürdüğünüz dosyaların kendisini değiştirir (isteğe bağlı yedekle)")
        self.btn_open = QPushButton(icon("desk"), "")
        self.btn_open.setObjectName("secondary")
        self.btn_open.setToolTip("Dosyaları tuvalde kart olarak açar; düzenlemek için")
        self.btn_close = QPushButton("Tamam")
        self.btn_close.setObjectName("primary")
        for b in (self.btn_write, self.btn_open, self.btn_close):
            b.setAutoDefault(False)
        h.addWidget(self.btn_write)
        h.addStretch(1)
        h.addWidget(self.btn_open)
        h.addWidget(self.btn_close)
        v.addLayout(h)
        self.btn_write.clicked.connect(lambda: self._finish(("write", list(self.grid.rots().items()))))
        self.btn_open.clicked.connect(lambda: self._finish(("open", self.grid.selected() or [e.path for e in entries])))
        self.btn_close.clicked.connect(self.accept)
        self.grid.opened.connect(lambda p: self._finish(("open", [p])))
        self.grid.changed.connect(self._sync)
        self._sync()

    def _finish(self, action):
        self.action = action
        self.accept()

    def _sync(self):
        k, n = len(self.grid.rots()), len(self.grid.selected())
        self.btn_write.setText(f"Dosyalara yaz ({k})…" if k else "Dosyalara yaz…")
        self.btn_write.setEnabled(k > 0)
        self.btn_open.setText(f"Tuvalde aç ({n})" if n else "Tümünü tuvalde aç")

    def done(self, r):
        self.grid.stop()
        super().done(r)


def write_rotation(path: str, rot: int, backup: bool):
    """Dosyanın kendisini döndürür (geçici dosya + tek hamlede yerine koyma)."""
    if not path.lower().endswith(".pdf"):
        apply_rotation_in_place(path, rot, backup)
        return
    tmp = path + ".donduruluyor"
    try:
        shutil.copy2(path, tmp)
        with fitz.open(tmp, filetype="pdf") as doc:
            if doc.needs_pass or doc.is_encrypted or doc.metadata.get("encryption"):
                raise ValueError("parola korumalı")
            if doc.get_sigflags() > 0:
                raise ValueError("dijital imzalı, döndürmek imzayı bozar")
            for page in doc:
                page.set_rotation((page.rotation + rot) % 360)
            if doc.can_save_incrementally():
                doc.saveIncr()
            else:
                raise ValueError("dosya hasarlı, önce açıp yeniden kaydedin")
        if backup:
            bdir = os.path.join(os.path.dirname(path), BACKUP_DIR)
            os.makedirs(bdir, exist_ok=True)
            dst = os.path.join(bdir, os.path.basename(path))
            if not os.path.exists(dst):
                shutil.copy2(path, dst)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)

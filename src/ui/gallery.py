"""
ui/gallery.py
=============
Görsel Masası: çok sayıda fotoğrafı büyük önizlemelerle ızgarada gösterir, toplu
seçip işler.

* Üzerine gelince büyük önizleme (gecikmeli, arka planda yüklenir, önbellekli);
  Boşluk tuşu = hızlı bakış.
* Küçük resimler yalnızca görünürken, arka plan iş parçacıklarında üretilir
  (QImageReader ölçekli çözme: JPEG'ler çok hızlı), EXIF yönü otomatik uygulanır.
* Döndürme dosyayı DEĞİŞTİRMEZ: öğe başına bir açı tutulur; birleştirme / dışa aktarma /
  düzenleyicide açma sırasında uygulanır.
* Sıralama: ada / tarihe göre ya da elle (sürükle-bırak).
* İşlemler: PDF'e birleştir (A4'e sığdır / resim boyutu, kalite seçenekli),
  döndürülmüş / küçültülmüş JPEG kopyaları, döndürmeleri özgün dosyalara uygula, düzenleyicide aç.
"""

from __future__ import annotations

import io
import os
import time
import re
import subprocess
from collections import OrderedDict
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import (QAbstractAnimation, QEasingCurve, QEvent, QObject, QPoint, QPropertyAnimation, QRectF,
                            QRunnable, QSize, Qt, QThreadPool, QTimer, Signal)
from PySide6.QtGui import (QColor, QGuiApplication, QImage, QImageReader, QPainter, QPen,
                           QPixmap, QTransform)
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QListView,
                               QListWidget, QListWidgetItem, QMenu, QMessageBox, QProgressBar, QPushButton, QSlider,
                               QStyle, QStyledItemDelegate, QToolButton, QVBoxLayout, QWidget)

from ui import theme
from ui.icons import icon

IMG_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp")
PATH_ROLE = Qt.ItemDataRole.UserRole
ROT_ROLE = Qt.ItemDataRole.UserRole + 1          # saat yönünde derece (0/90/180/270)
SIZE_ROLE = Qt.ItemDataRole.UserRole + 2         # bayt
MTIME_ROLE = Qt.ItemDataRole.UserRole + 3
FLAG_ROLE = Qt.ItemDataRole.UserRole + 4          # 1 tut, -1 ele, 0 bayraksız
STAR_ROLE = Qt.ItemDataRole.UserRole + 5          # 0..5 yıldız

THUMB_PX = 288            # küçük resmin en uzun kenarı (piksel)
PREVIEW_PX = 760          # hover önizlemesinin en uzun kenarı
HOVER_DELAY_MS = 350
THUMB_CACHE = 700         # bellekte tutulan en çok küçük resim (en az kullanılan atılır)
ZOOM_STEP = 14            # Ctrl+tekerlek / Ctrl+ +/- adımı (kaydırıcı birimi)
A4 = (595.0, 842.0)       # pt

QUALITY_PRESETS = (       # (ad, en uzun kenar px (0: küçültme yok), JPEG kalitesi)
    ("Orijinal çözünürlük (büyük dosya)", 0, 95),
    ("Yüksek — en uzun kenar 2400 px", 2400, 90),
    ("Orta — 1600 px (e-posta için iyi)", 1600, 80),
    ("Küçük — 1200 px", 1200, 70),
)

SORTS = ("Ada göre (A→Z)", "Tarihe göre (eski → yeni)", "Tarihe göre (yeni → eski)", "Elle (sürükleyerek)")
SORT_MANUAL = 3
FILTERS = ("Tümü", "Tutulanlar", "Elenenler", "Bayraksız", "Puanlı (★1 ve üstü)", "★3 ve üstü", "★5")
EMPTY_TEXT = "Bir klasör açın, resimleri buraya sürükleyin\nya da “Resim ekle” ile seçin.\n\nPDF bırakırsanız tuvalde açılır."
STATE_VERSION = 1
MAX_LOST = 5000                                   # bulunamayan dosyaların hatırlanacak en çok sayısı


def is_image(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in IMG_EXTS


def natural_key(name: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def human_size(n: int) -> str:
    return f"{n / 1048576:.2f} MB" if n >= 1048576 else f"{max(1, n // 1024)} KB"


def collect_images(paths, recursive: bool = False) -> List[str]:
    """Dosya ve klasör karışımından resim yollarını (doğal ada göre sıralı) toplar."""
    out: List[str] = []
    for p in paths:
        if os.path.isdir(p):
            found: List[str] = []
            if recursive:
                for root, _dirs, files in os.walk(p):
                    found += [os.path.join(root, f) for f in files if is_image(f)]
            else:
                found = [e.path for e in os.scandir(p) if e.is_file() and is_image(e.name)]
            out += sorted(found, key=lambda x: natural_key(os.path.relpath(x, p)))
        elif os.path.isfile(p) and is_image(p):
            out.append(p)
    return out


# ---------------------------------------------------------------------------
# Arka plan: ölçekli çözme
# ---------------------------------------------------------------------------
def read_scaled(path: str, long_side: int) -> Tuple[QImage, QSize]:
    """(EXIF yönü uygulanmış, en uzun kenarı long_side'ı aşmayan görüntü, özgün piksel boyutu)."""
    r = QImageReader(path)
    r.setAutoTransform(True)
    raw = r.size()
    if raw.isValid() and max(raw.width(), raw.height()) > long_side:
        f = long_side / max(raw.width(), raw.height())
        r.setScaledSize(QSize(max(1, round(raw.width() * f)), max(1, round(raw.height() * f))))
    img = r.read()
    if img.isNull():
        return QImage(), QSize()
    if max(img.width(), img.height()) > long_side:
        img = img.scaled(long_side, long_side, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    dims = raw if raw.isValid() else img.size()
    if raw.isValid() and raw.width() != raw.height() and (raw.width() > raw.height()) != (img.width() > img.height()):
        dims = QSize(raw.height(), raw.width())            # EXIF ile dik çevrilmiş
    return img, dims


def read_exif_date(path: str) -> str:
    try:
        from PIL import Image
        with Image.open(path) as im:
            ex = im.getexif()
            val = ex.get_ifd(0x8769).get(36867) or ex.get(306)
        if val:
            return datetime.strptime(str(val), "%Y:%m:%d %H:%M:%S").strftime("%d.%m.%Y %H:%M")
    except Exception:
        pass
    return ""


class _LoadSignals(QObject):
    loaded = Signal(str, str, QImage, QSize, str)       # yol, tür(thumb/preview), görüntü, özgün boyut, tarih


class _LoadTask(QRunnable):
    def __init__(self, sig: _LoadSignals, path: str, kind: str, want: Optional[set] = None):
        super().__init__()
        self.sig, self.path, self.kind, self.want = sig, path, kind, want
        self.setAutoDelete(True)

    def run(self):
        if self.want is not None and self.path not in self.want:        # hızlı kaydırmada artık görünmüyor
            try:
                self.sig.loaded.emit(self.path, "skip", QImage(), QSize(), "")
            except RuntimeError:
                pass
            return
        try:
            img, dims = read_scaled(self.path, THUMB_PX if self.kind == "thumb" else PREVIEW_PX)
            date = read_exif_date(self.path) if self.kind == "preview" else ""
        except Exception:
            img, dims, date = QImage(), QSize(), ""
        try:
            self.sig.loaded.emit(self.path, self.kind, img, dims, date)
        except RuntimeError:        # pencere kapanmış
            pass


# ---------------------------------------------------------------------------
# Dışa aktarma (arka plan)
# ---------------------------------------------------------------------------
def process_image(path: str, rot: int, max_side: int, quality: int) -> Tuple[bytes, int, int]:
    """EXIF yönü + verilen döndürme uygulanmış, istenirse küçültülmüş JPEG baytları ve boyutu."""
    from PIL import Image, ImageOps
    with Image.open(path) as im0:
        im = ImageOps.exif_transpose(im0)
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, "white")
            bg.paste(rgba, mask=rgba.split()[3])
            im = bg
        else:
            im = im.convert("RGB")
        if rot % 360:
            im = im.rotate(-rot, expand=True)
        if max_side and max(im.size) > max_side:
            im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=quality, optimize=True)
        return buf.getvalue(), im.width, im.height


BACKUP_DIR = "Yedek_Orijinaller"


def apply_rotation_in_place(path: str, rot: int, backup: bool) -> None:
    """Resmi `rot` derece (saat yönü) döndürüp AYNI dosyanın üzerine yazar.

    * EXIF yönü piksellere işlenir ve etiket kaldırılır → bir daha döndürülmez / ters görünmez.
    * Diğer EXIF bilgileri (çekim tarihi, konum…) ve renk profili korunur.
    * Önce geçici dosyaya yazılır, sonra tek hamlede yerine konur (yarım dosya kalmaz).
    * Değiştirilme tarihi korunur. İstenirse özgün dosya `Yedek_Orijinaller` klasörüne kopyalanır
      (aynı adlı yedek varsa ilk özgün olan KORUNUR, üzerine yazılmaz).
    """
    import shutil
    from PIL import Image, ImageOps, JpegImagePlugin
    st = os.stat(path)
    with Image.open(path) as im0:
        fmt = im0.format
        if getattr(im0, "n_frames", 1) > 1:
            raise ValueError("çok kareli dosya (animasyon / çok sayfalı TIFF) desteklenmiyor")
        icc = im0.info.get("icc_profile")
        sampling = JpegImagePlugin.get_sampling(im0) if fmt == "JPEG" else -1
        im = ImageOps.exif_transpose(im0)
        ex = im.getexif()
        ex.pop(274, None)
        im = im.rotate(-rot, expand=True) if rot % 360 else im.copy()
    if backup:
        bdir = os.path.join(os.path.dirname(path), BACKUP_DIR)
        os.makedirs(bdir, exist_ok=True)
        dst = os.path.join(bdir, os.path.basename(path))
        if not os.path.exists(dst):
            shutil.copy2(path, dst)
    kw: dict = {}
    if fmt == "JPEG":
        kw = dict(quality=95, subsampling=sampling if sampling >= 0 else 0, optimize=True, exif=ex.tobytes())
    elif fmt == "PNG":
        kw = dict(optimize=True)
    if icc:
        kw["icc_profile"] = icc
    tmp = path + ".donduruluyor"
    try:
        im.save(tmp, format=fmt, **kw)
        for kalan in range(9, -1, -1):          # OneDrive, virüs tarayıcı ya da küçük resim okuması dosyayı kısa süre tutabilir
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if not kalan:
                    raise
                time.sleep(0.1)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))


class _ApplySignals(QObject):
    progress = Signal(int, int)
    done = Signal(list, list)          # başarılı yollar, [(yol, hata)]


class _ApplyTask(QRunnable):
    def __init__(self, sig, entries, backup):
        super().__init__()
        self.sig, self.entries, self.backup = sig, entries, backup
        self.setAutoDelete(True)

    def run(self):
        ok, bad = [], []
        n = len(self.entries)
        for i, (path, rot) in enumerate(self.entries):
            try:
                apply_rotation_in_place(path, rot, self.backup)
                ok.append(path)
            except Exception as ex:
                bad.append((path, str(ex) or ex.__class__.__name__))
            try:
                self.sig.progress.emit(i + 1, n)
            except RuntimeError:
                return
        try:
            self.sig.done.emit(ok, bad)
        except RuntimeError:
            pass


class _ExportSignals(QObject):
    progress = Signal(int, int)
    done = Signal(str, str)            # çıktı yolu (PDF ya da klasör), hata


class _ExportTask(QRunnable):
    def __init__(self, sig, entries, target, mode, opts):
        super().__init__()
        self.sig, self.entries, self.target, self.mode, self.opts = sig, entries, target, mode, opts
        self.setAutoDelete(True)

    def run(self):
        err = ""
        try:
            if self.mode == "pdf":
                self._pdf()
            else:
                self._jpegs()
        except Exception as ex:
            err = str(ex) or ex.__class__.__name__
        try:
            self.sig.done.emit(self.target, err)
        except RuntimeError:
            pass

    def _pdf(self):
        import pymupdf as fitz
        o = self.opts
        doc = fitz.open()
        n = len(self.entries)
        try:
            for i, (path, rot) in enumerate(self.entries):
                data, w, h = process_image(path, rot, o["max_side"], o["quality"])
                if o["page"] == "a4":
                    pw, ph = (A4[1], A4[0]) if w > h else A4
                    k = min(pw / w, ph / h)
                    iw, ih = w * k, h * k
                    page = doc.new_page(width=pw, height=ph)
                    rect = fitz.Rect((pw - iw) / 2, (ph - ih) / 2, (pw + iw) / 2, (ph + ih) / 2)
                else:
                    k = min(72.0 / 150.0, 1600.0 / max(w, h))
                    page = doc.new_page(width=w * k, height=h * k)
                    rect = page.rect
                page.insert_image(rect, stream=data)
                self.sig.progress.emit(i + 1, n)
            doc.save(self.target, garbage=3, deflate=True)
        finally:
            doc.close()

    def _jpegs(self):
        o = self.opts
        n = len(self.entries)
        os.makedirs(self.target, exist_ok=True)
        for i, (path, rot) in enumerate(self.entries):
            data, _w, _h = process_image(path, rot, o["max_side"], o["quality"])
            # ek işe göre: küçültme yoksa yalnızca döndürme/EXIF düzeltmesi yapılmıştır
            suffix = "_kucuk" if o["max_side"] else "_dondurulmus"
            base = os.path.splitext(os.path.basename(path))[0] + suffix
            out, k = os.path.join(self.target, base + ".jpg"), 1
            while os.path.exists(out):
                k += 1
                out = os.path.join(self.target, f"{base}({k}).jpg")
            with open(out, "wb") as f:
                f.write(data)
            self.sig.progress.emit(i + 1, n)


class GalleryExportDialog(QDialog):
    def __init__(self, count: int, mode: str, parent=None):
        super().__init__(parent)
        self.mode = mode
        self.setWindowTitle("PDF'e birleştir" if mode == "pdf" else "Kopyaları kaydet")
        self.setMinimumWidth(420)
        v = QVBoxLayout(self)
        info = QLabel(f"<b>{count}</b> resim, ekrandaki sırayla " +
                      ("tek bir PDF'e eklenecek." if mode == "pdf" else "döndürmeleri uygulanmış JPEG kopyaları olarak "
                       "kaydedilecek (istenirse küçültülür). Özgün dosyalara dokunulmaz. "
                       "Küçültürseniz dosya adına <i>_kucuk</i>, küçültmezseniz <i>_dondurulmus</i> eklenir."))
        info.setWordWrap(True)
        v.addWidget(info)
        form = QFormLayout()
        self.cmb_q = QComboBox()
        for name, _m, _q in QUALITY_PRESETS:
            self.cmb_q.addItem(name)
        self.cmb_q.setCurrentIndex(1 if mode == "pdf" else 0)      # kopyalarda varsayılan: küçültme yok
        form.addRow("Kalite / boyut:", self.cmb_q)
        self.cmb_page = QComboBox()
        self.cmb_page.addItem("A4'e sığdır (yatay/dikey otomatik)", "a4")
        self.cmb_page.addItem("Resim boyutunda sayfa", "image")
        self.chk_open = QCheckBox("Kaydettikten sonra düzenleyicide aç")
        self.chk_open.setChecked(True)
        if mode == "pdf":
            form.addRow("Sayfa:", self.cmb_page)
        v.addLayout(form)
        if mode == "pdf":
            v.addWidget(self.chk_open)
        bb = QDialogButtonBox()
        ok = bb.addButton("Oluştur" if mode == "pdf" else "Kaydet", QDialogButtonBox.ButtonRole.AcceptRole)
        ok.setObjectName("primary")
        bb.addButton("Vazgeç", QDialogButtonBox.ButtonRole.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def options(self) -> dict:
        _n, max_side, q = QUALITY_PRESETS[self.cmb_q.currentIndex()]
        return dict(max_side=max_side, quality=q, page=self.cmb_page.currentData(),
                    open_after=self.chk_open.isChecked())


# ---------------------------------------------------------------------------
# Hover önizleme penceresi
# ---------------------------------------------------------------------------
class HoverPreview(QFrame):
    def __init__(self):
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowTransparentForInput)   # fare olayları altındaki pencereye geçer
        self.setObjectName("hoverPreview")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 8, 8, 8)
        v.setSpacing(6)
        self.img = QLabel()
        self.img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cap = QLabel()
        self.cap.setObjectName("hoverCap")
        self.cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(self.img)
        v.addWidget(self.cap)

    def present(self, pm: QPixmap, caption: str, anchor: QPoint):
        screen = QGuiApplication.screenAt(anchor) or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry()
        box = QSize(int(avail.width() * 0.5), int(avail.height() * 0.72))
        if pm.width() > box.width() or pm.height() > box.height():
            pm = pm.scaled(box, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self.img.setPixmap(pm)
        self.cap.setText(caption)
        self.adjustSize()
        w, h = self.width(), self.height()
        x, y = anchor.x() + 24, anchor.y() + 24
        if x + w > avail.right():
            x = anchor.x() - 24 - w
        if y + h > avail.bottom():
            y = avail.bottom() - h
        self.move(max(avail.left(), x), max(avail.top(), y))
        self.show()
        self.raise_()


# ---------------------------------------------------------------------------
# Izgara
# ---------------------------------------------------------------------------
class _GridDelegate(QStyledItemDelegate):
    def __init__(self, gallery: "GalleryView"):
        super().__init__(gallery)
        self.g = gallery

    def sizeHint(self, option, index):
        return self.g.cell_size()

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
        path = index.data(PATH_ROLE)
        rot = int(index.data(ROT_ROLE) or 0) % 360
        pm = self.g.thumb(path)
        flag = int(index.data(FLAG_ROLE) or 0)
        stars = int(index.data(STAR_ROLE) or 0)
        shown = box
        if pm is not None and not pm.isNull():
            dpr = pm.devicePixelRatio() or 1.0
            pw, ph = pm.width() / dpr, pm.height() / dpr
            bw, bh = (ph, pw) if rot % 180 else (pw, ph)
            f = min(side / bw, side / bh, 1.6)
            dw, dh = pw * f, ph * f
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            if flag < 0:
                painter.setOpacity(0.35)                       # elenenler soluk görünür
            painter.translate(box.center())
            painter.rotate(rot)
            painter.drawPixmap(QRectF(-dw / 2, -dh / 2, dw, dh), pm, QRectF(pm.rect()))
            painter.resetTransform()
            painter.setOpacity(1.0)
            rw, rh = (dh, dw) if rot % 180 else (dw, dh)
            shown = QRectF(box.center().x() - rw / 2, box.center().y() - rh / 2, rw, rh)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(0, 0, 0, 40), 1))
            painter.drawRect(shown)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.qcolor("surface2"))
            painter.drawRoundedRect(box.adjusted(side * 0.1, side * 0.1, -side * 0.1, -side * 0.1), 6, 6)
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
        if flag:
            fb = QRectF(shown.right() - 25, shown.top() + 5, 20, 20)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#2f9e5b" if flag > 0 else "#d64545"))
            painter.drawEllipse(fb)
            painter.setPen(QPen(QColor("#ffffff"), 2))
            if flag > 0:
                painter.drawPolyline([QPoint(int(fb.left() + 5), int(fb.top() + 10)),
                                      QPoint(int(fb.left() + 9), int(fb.top() + 14)),
                                      QPoint(int(fb.left() + 15), int(fb.top() + 6))])
            else:
                painter.drawLine(QPoint(int(fb.left() + 6), int(fb.top() + 6)), QPoint(int(fb.left() + 14), int(fb.top() + 14)))
                painter.drawLine(QPoint(int(fb.left() + 14), int(fb.top() + 6)), QPoint(int(fb.left() + 6), int(fb.top() + 14)))
        if stars:
            f = painter.font()
            f.setPixelSize(11)
            painter.setFont(f)
            txt = "★" * stars
            tw = painter.fontMetrics().horizontalAdvance(txt)
            sb = QRectF(shown.left() + 4, shown.bottom() - 20, tw + 10, 16)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 160))
            painter.drawRoundedRect(sb, 8, 8)
            painter.setPen(QColor("#f6c445"))
            painter.drawText(sb, Qt.AlignmentFlag.AlignCenter, txt)
        if rot:
            badge = QRectF(shown.right() - 38, shown.bottom() - 20, 34, 16)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 150))
            painter.drawRoundedRect(badge, 8, 8)
            f = painter.font()
            f.setPixelSize(10)
            painter.setFont(f)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, f"{rot}°")
        # ad + boyut
        name = os.path.splitext(os.path.basename(path))[0]
        f = painter.font()
        f.setPixelSize(12)
        f.setBold(selected)
        painter.setFont(f)
        fm = painter.fontMetrics()
        lab = QRectF(r.left() + 4, box.bottom() + 4, r.width() - 8, 16)
        painter.setPen(QColor(t["accent_text"] if selected else t["text"]))
        painter.drawText(lab, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                         fm.elidedText(name, Qt.TextElideMode.ElideMiddle, int(lab.width())))
        f.setBold(False)
        f.setPixelSize(11)
        painter.setFont(f)
        painter.setPen(QColor(t["text_faint"]))
        painter.drawText(QRectF(lab.left(), lab.bottom(), lab.width(), 15),
                         Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                         human_size(int(index.data(SIZE_ROLE) or 0)))
        painter.restore()


class _GridList(QListWidget):
    filesDropped = Signal(list)
    reordered = Signal()
    zoomRequested = Signal(int)               # +1 / -1 (Ctrl + tekerlek)
    WHEEL_STEP = 130                          # fare tekerliğinin bir çentiği (piksel)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._anim = QPropertyAnimation(self.verticalScrollBar(), b"value", self)
        self._anim.setDuration(170)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._zoom_acc = 0

    def wheelEvent(self, e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._zoom_acc += e.angleDelta().y()
            while abs(self._zoom_acc) >= 120:
                self.zoomRequested.emit(1 if self._zoom_acc > 0 else -1)
                self._zoom_acc -= 120 if self._zoom_acc > 0 else -120
            e.accept()
            return
        if not e.pixelDelta().isNull():                                  # hassas dokunmatik yüzey: piksel kadar, animasyonsuz
            self._anim.stop()
            sb = self.verticalScrollBar()
            sb.setValue(sb.value() - e.pixelDelta().y())
            e.accept()
            return
        if e.angleDelta().y() == 0:
            super().wheelEvent(e)
            return
        sb = self.verticalScrollBar()
        running = self._anim.state() == QAbstractAnimation.State.Running
        base = int(self._anim.endValue()) if running else sb.value()
        target = max(sb.minimum(), min(sb.maximum(), round(base - e.angleDelta().y() / 120.0 * self.WHEEL_STEP)))
        self._anim.stop()
        if target != sb.value():
            self._anim.setStartValue(sb.value())
            self._anim.setEndValue(target)
            self._anim.start()
        e.accept()

    @staticmethod
    def _urls(e):
        return [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()] if e.mimeData().hasUrls() else []

    def dragEnterEvent(self, e):
        if self._urls(e):
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if self._urls(e):
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e):
        urls = self._urls(e)
        if urls:
            e.acceptProposedAction()
            self.filesDropped.emit(urls)
        else:
            super().dropEvent(e)
            self.reordered.emit()


def ask_apply_rotations(parent, n: int, what: str, where: str):
    """True: yedekle, False: yedeksiz, None: vazgeç."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle("Döndürmeleri dosyalara uygula")
    box.setText(f"<b>{n} {what}</b> özgün dosyası, döndürülmüş hâliyle DEĞİŞTİRİLECEK.")
    box.setInformativeText(
        "Bu işlem dosyaların üzerine yazar. Önerilen: özgünleri her klasörün içindeki "
        f"“{BACKUP_DIR}” klasörüne yedekle.\n\nİşlem tekrarlanırsa dosyalar bir daha döndürülmez "
        "(uygulanan döndürmeler {where} sıfırlanır). JPEG'ler kalite 95 ile yeniden yazılır; "
        "çekim tarihi ve diğer bilgiler korunur.")
    b_bak = box.addButton("Yedekle ve uygula", QMessageBox.ButtonRole.AcceptRole)
    b_no = box.addButton("Yedeksiz uygula", QMessageBox.ButtonRole.DestructiveRole)
    box.addButton("Vazgeç", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(b_bak)
    box.exec()
    c = box.clickedButton()
    return True if c is b_bak else (False if c is b_no else None)


class GalleryView(QWidget):
    openRequested = Signal(list)              # [(yol, döndürme), …]
    backRequested = Signal()
    pdfCreated = Signal(str, bool)            # yol, düzenleyicide aç
    message = Signal(str, str)                # metin, tür (success/info/warning)
    stateChanged = Signal()                   # kalıcı durum değişti (gecikmeli, birleştirilmiş)
    pathsReceived = Signal(list)                        # bırakılan / seçilen dosya ve klasörler

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("gallery")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._keys: set = set()
        self._thumbs: "OrderedDict[str, QPixmap]" = OrderedDict()
        self._items: Dict[str, QListWidgetItem] = {}
        self._want: set = set()
        self._seq = 0
        self._pending: set = set()
        self._previews: "OrderedDict[str, Tuple[QPixmap, QSize, str]]" = OrderedDict()
        self._prev_pending: set = set()
        self._hover_path: Optional[str] = None
        self._tip_due = False
        self._anchor = QPoint()
        self._busy = False
        self._filter_active = False
        self._stat = (0, 0, 0)                    # tutulan, elenen, filtreyi geçen
        self._lost: List[dict] = []               # bulunamayan (ör. çevrimdışı sürücü) kayıtlar: durumda korunur
        self._hiding = False
        self._in_filter = False
        self._side = 160
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(2, min(4, os.cpu_count() or 2)))
        self._sig = _LoadSignals(self)
        self._sig.loaded.connect(self._on_loaded)
        self._exp_sig = _ExportSignals(self)
        self._exp_sig.progress.connect(self._on_export_progress)
        self._exp_sig.done.connect(self._on_export_done)
        self._apply_sig = _ApplySignals(self)
        self._apply_sig.progress.connect(self._on_export_progress)
        self._apply_sig.done.connect(self._on_apply_done)
        self.preview = HoverPreview()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        bar = QFrame()
        bar.setObjectName("galleryBar")
        bv = QVBoxLayout(bar)
        bv.setContentsMargins(14, 10, 14, 10)
        bv.setSpacing(8)
        r1 = QHBoxLayout()
        r1.setSpacing(8)
        self.btn_back = QPushButton(icon("chevron_left"), "Geri")
        self.btn_back.setToolTip("Tuvale ya da düzenleyiciye dön")
        self.btn_back.setObjectName("secondary")
        self.btn_back.clicked.connect(self.backRequested.emit)
        self.btn_back.hide()
        self.btn_folder = QPushButton(icon("folder"), "Klasör aç…")
        self.btn_folder.setObjectName("secondary")
        self.btn_folder.clicked.connect(self.choose_folder)
        self.btn_files = QPushButton(icon("image"), "Resim ekle…")
        self.btn_files.setObjectName("secondary")
        self.btn_files.clicked.connect(self.choose_files)
        self.chk_recursive = QCheckBox("Alt klasörler")
        self.cmb_sort = QComboBox()
        self.cmb_sort.addItems(SORTS)
        self.cmb_sort.currentIndexChanged.connect(self._resort)
        self.cmb_filter = QComboBox()
        self.cmb_filter.addItems(FILTERS)
        self.cmb_filter.setToolTip("Bayrak / puana göre göster")
        self.cmb_filter.currentIndexChanged.connect(lambda _i: (self.apply_filter(), self._touch()))
        self.chk_adv = QCheckBox("Otomatik ilerle")
        self.chk_adv.setChecked(True)
        self.chk_adv.setToolTip("Tek resim seçiliyken tut/ele/puan verince sıradaki resme geç")
        self.chk_adv.toggled.connect(lambda _on: self._touch())
        self.btn_clear = QPushButton("Listeyi temizle")
        self.btn_clear.setObjectName("secondary")
        self.btn_clear.setToolTip("Tüm resimleri (bayrak, puan, döndürmeleriyle) listeden kaldırır; dosyalara dokunulmaz")
        self.btn_clear.clicked.connect(self.clear_all)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(90, 280)
        self.slider.setValue(self._side)
        self.slider.setFixedWidth(110)
        self.slider.setToolTip("Küçük resim boyutu (Ctrl + fare tekerleği ile de ayarlanır)")
        self.slider.valueChanged.connect(self._on_zoom)
        for w in (self.btn_back, self.btn_folder, self.btn_files, self.chk_recursive):
            r1.addWidget(w)
        r1.addSpacing(10)
        r1.addWidget(QLabel("Sırala:"))
        r1.addWidget(self.cmb_sort)
        r1.addSpacing(6)
        r1.addWidget(QLabel("Göster:"))
        r1.addWidget(self.cmb_filter)
        r1.addWidget(self.chk_adv)
        r1.addStretch(1)
        r1.addWidget(self.btn_clear)
        r1.addSpacing(10)
        r1.addWidget(QLabel("Boyut"))
        r1.addWidget(self.slider)
        bv.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(8)
        self.lbl_count = QLabel("")
        self.lbl_count.setObjectName("galleryCount")
        self.btn_all = self._tool("check", "Tümünü seç (Ctrl+A)", self.select_all)
        self.btn_ccw = self._tool("rotate_ccw", "Seçilenleri tersine döndür (90°)", lambda: self.rotate_selected(-90))
        self.btn_cw = self._tool("rotate_cw", "Seçilenleri saat yönünde döndür (90°)", lambda: self.rotate_selected(90))
        self.btn_remove = self._tool("trash", "Seçilenleri listeden kaldır (dosyalar silinmez)", self.remove_selected)
        self.btn_keep = self._tool("flag", "Tut (P)", lambda: self.mark_selected(flag=1))
        self.btn_keep.setIcon(icon("flag", "accent"))
        self.btn_rej = self._tool("close", "Ele (X)", lambda: self.mark_selected(flag=-1))
        self.btn_rej.setIcon(icon("close", "danger"))
        self.btn_unflag = self._tool("reset", "Bayrağı kaldır (U)", lambda: self.mark_selected(flag=0))
        self.btn_star = QToolButton()
        self.btn_star.setObjectName("iconbtn")
        self.btn_star.setIcon(icon("star"))
        self.btn_star.setIconSize(QSize(18, 18))
        self.btn_star.setToolTip("Puan ver (1–5 tuşları; aynı puana tekrar basarsan kalkar, 0 temizler)")
        self.btn_star.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        sm = QMenu(self.btn_star)
        for n in range(1, 6):
            sm.addAction("★" * n, lambda n=n: self.mark_selected(stars=n))
        sm.addAction("Puanı kaldır", lambda: self.mark_selected(stars=0))
        self.btn_star.setMenu(sm)
        self.btn_compare = QPushButton(icon("compare"), "Karşılaştır")
        self.btn_compare.setObjectName("secondary")
        self.btn_compare.setToolTip("2–4 seçili resmi yan yana, eşzamanlı yakınlaştırmayla karşılaştırır (C)")
        self.btn_compare.clicked.connect(self.compare_selected)
        self.btn_apply = QPushButton(icon("save"), "Döndürmeleri uygula…")
        self.btn_apply.setObjectName("secondary")
        self.btn_apply.setToolTip("Döndürdüğünüz TÜM resimlerin özgün dosyalarını döndürülmüş hâliyle değiştirir "
                                  "(isteğe bağlı yedekle)")
        self.btn_apply.clicked.connect(lambda: self.apply_rotations())
        self.btn_edit = QPushButton(icon("edit_text"), "Düzenleyicide aç")
        self.btn_edit.setObjectName("secondary")
        self.btn_edit.clicked.connect(self.open_selected)
        self.btn_jpg = QPushButton(icon("download"), "Kopyaları kaydet…")
        self.btn_jpg.setObjectName("secondary")
        self.btn_jpg.setToolTip("Seçilenlerin döndürmeleri uygulanmış kopyalarını (isteğe bağlı küçülterek) "
                                "başka bir klasöre kaydeder; özgün dosyalara dokunulmaz")
        self.btn_jpg.clicked.connect(lambda: self.export_selected("jpg"))
        self.btn_pdf = QPushButton(icon("merge", "on_accent"), "PDF'e birleştir…")
        self.btn_pdf.setObjectName("primary")
        self.btn_pdf.clicked.connect(lambda: self.export_selected("pdf"))
        self.progress = QProgressBar()
        self.progress.setFixedWidth(140)
        self.progress.setTextVisible(False)
        self.progress.hide()
        r2.addWidget(self.btn_all)
        r2.addWidget(self.lbl_count)
        r2.addSpacing(6)
        for w in (self.btn_ccw, self.btn_cw, self.btn_remove):
            r2.addWidget(w)
        r2.addSpacing(10)
        for w in (self.btn_keep, self.btn_rej, self.btn_unflag, self.btn_star, self.btn_compare):
            r2.addWidget(w)
        r2.addStretch(1)
        r2.addWidget(self.progress)
        for w in (self.btn_apply, self.btn_edit, self.btn_jpg, self.btn_pdf):
            r2.addWidget(w)
        bv.addLayout(r2)
        root.addWidget(bar)

        self.list = _GridList()
        self.list.setObjectName("galleryList")
        self.list.setViewMode(QListView.ViewMode.ListMode)
        self.list.setFlow(QListView.Flow.LeftToRight)
        self.list.setWrapping(True)
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setUniformItemSizes(True)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.verticalScrollBar().setSingleStep(40)
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.list.setMouseTracking(True)
        self.list.setSpacing(0)
        self.list.setItemDelegate(_GridDelegate(self))
        self.list.itemSelectionChanged.connect(self._sel_changed)
        self.list.zoomRequested.connect(self.zoom_steps)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.itemDoubleClicked.connect(lambda it: self._open_entries([self._entry(it)]))
        self.list.filesDropped.connect(self.pathsReceived)      # PDF'ler de gelebilir: ana pencere ayırır
        self.list.model().rowsMoved.connect(self._on_rows_moved)
        self.list.reordered.connect(self._on_rows_moved)
        self.list.viewport().installEventFilter(self)
        self.list.installEventFilter(self)
        self.list.verticalScrollBar().valueChanged.connect(lambda _v: self._load_timer.start(40))
        root.addWidget(self.list, 1)

        self.empty = QLabel(EMPTY_TEXT, self.list)
        self.empty.setObjectName("galleryEmpty")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        self._load_timer = QTimer(self)
        self._load_timer.setSingleShot(True)
        self._load_timer.timeout.connect(self._load_visible)
        self._state_timer = QTimer(self)
        self._state_timer.setSingleShot(True)
        self._state_timer.timeout.connect(self.stateChanged.emit)
        self._tip_timer = QTimer(self)
        self._tip_timer.setSingleShot(True)
        self._tip_timer.setInterval(HOVER_DELAY_MS)
        self._tip_timer.timeout.connect(self._tip_elapsed)
        self._apply_zoom()
        self._sel_changed()

    # -- küçük yardımcılar ---------------------------------------------------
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

    def set_has_editor(self, on: bool):
        self.btn_back.setVisible(bool(on))

    def cell_size(self) -> QSize:
        return QSize(self._side + 20, self._side + 20 + 34)

    def thumb(self, path) -> Optional[QPixmap]:
        pm = self._thumbs.get(path)
        if pm is not None:
            self._thumbs.move_to_end(path)            # en son kullanılan: atılmaz
        return pm

    def count(self) -> int:
        return self.list.count()

    def entries(self, only_selected: bool = True) -> List[Tuple[str, int]]:
        out = []
        for i in range(self.list.count()):
            it = self.list.item(i)
            if not only_selected or it.isSelected():
                out.append(self._entry(it))
        return out

    @staticmethod
    def _entry(it) -> Tuple[str, int]:
        return it.data(PATH_ROLE), int(it.data(ROT_ROLE) or 0)

    # -- ekleme / sıralama ----------------------------------------------------
    def choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Klasör seç")
        if d:
            self.pathsReceived.emit([d])

    def choose_files(self):
        pat = " ".join("*" + e for e in IMG_EXTS)
        files, _ = QFileDialog.getOpenFileNames(self, "Resim ekle", "", f"Resimler ({pat})")
        if files:
            self.add_paths(files)

    def _new_item(self, p: str, st, rot=0, flag=0, stars=0) -> QListWidgetItem:
        it = QListWidgetItem()
        it.setData(PATH_ROLE, p)
        it.setData(ROT_ROLE, int(rot) % 360)
        it.setData(SIZE_ROLE, st.st_size)
        it.setData(MTIME_ROLE, st.st_mtime)
        it.setData(FLAG_ROLE, flag if flag in (-1, 0, 1) else 0)
        it.setData(STAR_ROLE, max(0, min(5, int(stars))))
        self.list.addItem(it)
        self._keys.add(os.path.normcase(os.path.abspath(p)))
        self._items[p] = it
        return it

    def add_paths(self, paths) -> int:
        added = 0
        for p in collect_images(paths, self.chk_recursive.isChecked()):
            key = os.path.normcase(os.path.abspath(p))
            if key in self._keys:
                continue
            try:
                st = os.stat(p)
            except OSError:
                continue
            self._new_item(p, st)
            added += 1
        if added:
            if self.cmb_sort.currentIndex() != SORT_MANUAL:
                self._resort()
            self.apply_filter()
            self._load_timer.start(0)
            self._touch()
        return added

    def _resort(self, *_):
        self._touch()
        mode = self.cmb_sort.currentIndex()
        if mode == SORT_MANUAL:
            return
        sel = {i.data(PATH_ROLE) for i in self.list.selectedItems()}
        items = [self.list.takeItem(0) for _ in range(self.list.count())]
        if mode == 0:
            items.sort(key=lambda i: natural_key(os.path.basename(i.data(PATH_ROLE))))
        else:
            items.sort(key=lambda i: i.data(MTIME_ROLE), reverse=(mode == 2))
        for it in items:
            self.list.addItem(it)
        for it in items:
            if it.data(PATH_ROLE) in sel:
                it.setSelected(True)
        self._load_timer.start(0)

    def _on_rows_moved(self, *_):
        self._touch()
        if self.cmb_sort.currentIndex() != SORT_MANUAL:
            self.cmb_sort.blockSignals(True)
            self.cmb_sort.setCurrentIndex(SORT_MANUAL)
            self.cmb_sort.blockSignals(False)

    # -- seçim / döndürme / kaldırma ---------------------------------------------
    def _sel_changed(self):
        n = len(self.list.selectedItems())
        total = self.list.count()
        keep, rej, shown = self._stat
        txt = f"{n} seçili · {shown} resim" if total else ""
        if total and shown != total:
            txt += f" (toplam {total})"
        if keep or rej:
            txt += f" · ✓ {keep}  ✕ {rej}"
        self.lbl_count.setText(txt)
        for w in (self.btn_ccw, self.btn_cw, self.btn_remove, self.btn_edit, self.btn_jpg, self.btn_pdf,
                  self.btn_keep, self.btn_rej, self.btn_unflag, self.btn_star):
            w.setEnabled(n > 0 and not self._busy)
        self.btn_compare.setEnabled(2 <= n <= 4 and not self._busy)
        self.btn_all.setEnabled(total > 0)
        self.btn_clear.setEnabled(total > 0 and not self._busy)
        self._refresh_apply_button()

    # -- filtre / bayrak / puan ----------------------------------------------------
    @staticmethod
    def _passes(it, mode: int) -> bool:
        f = int(it.data(FLAG_ROLE) or 0)
        st = int(it.data(STAR_ROLE) or 0)
        return (True, f == 1, f == -1, f == 0, st >= 1, st >= 3, st >= 5)[mode]

    def apply_filter(self):
        """Filtreyi (gizle/göster) uygular, sayaçları yeniler; gizlenen öğelerin seçimini kaldırır."""
        mode = max(0, self.cmb_filter.currentIndex())
        lv = self.list
        keep = rej = shown = 0
        for i in range(lv.count()):
            it = lv.item(i)
            f = int(it.data(FLAG_ROLE) or 0)
            keep += f == 1
            rej += f == -1
            ok = self._passes(it, mode)
            if it.isHidden() == ok:
                it.setHidden(not ok)
            if not ok and it.isSelected():
                it.setSelected(False)
            shown += ok
        self._filter_active = mode != 0
        self._stat = (keep, rej, shown)
        self._update_empty()
        self._sel_changed()
        lv.viewport().update()
        self._load_timer.start(0)

    def _next_visible(self, it) -> Optional[QListWidgetItem]:
        for k in range(self.list.row(it) + 1, self.list.count()):
            c = self.list.item(k)
            if not c.isHidden():
                return c
        return None

    def mark_items(self, items, flag=None, stars=None, toggle_star=False, advance=True):
        items = [it for it in items if it is not None]
        if not items:
            return
        nxt = self._next_visible(items[0]) if (advance and len(items) == 1 and self.chk_adv.isChecked()) else None
        for it in items:
            if flag is not None:
                it.setData(FLAG_ROLE, int(flag))
            if stars is not None:
                cur = int(it.data(STAR_ROLE) or 0)
                it.setData(STAR_ROLE, 0 if (toggle_star and cur == int(stars)) else int(stars))
        self.apply_filter()
        self._touch()
        if nxt is not None:
            self.list.clearSelection()
            nxt.setSelected(True)
            self.list.setCurrentItem(nxt)
            self.list.scrollToItem(nxt)

    def mark_selected(self, flag=None, stars=None, toggle_star=False):
        self.mark_items(self.list.selectedItems(), flag=flag, stars=stars, toggle_star=toggle_star)

    def compare_selected(self):
        items = sorted(self.list.selectedItems(), key=self.list.row)
        if not 2 <= len(items) <= 4:
            self.message.emit("Karşılaştırmak için 2–4 resim seçin.", "info")
            return
        from ui.imgcompare import CompareDialog
        dlg = CompareDialog(self, items)
        self._run_dialog(dlg)
        self.list.viewport().update()

    def _run_dialog(self, dlg):
        dlg.showMaximized()
        dlg.exec()                                        # testte sahtelenir

    # -- kalıcı durum -------------------------------------------------------------------
    def _touch(self):
        self._state_timer.start(900)

    def flush_state(self):
        self._state_timer.stop()
        self.stateChanged.emit()

    def to_state(self) -> dict:
        items = []
        for i in range(self.list.count()):
            it = self.list.item(i)
            e = {"p": it.data(PATH_ROLE)}
            r, f, st = int(it.data(ROT_ROLE) or 0), int(it.data(FLAG_ROLE) or 0), int(it.data(STAR_ROLE) or 0)
            if r:
                e["r"] = r
            if f:
                e["f"] = f
            if st:
                e["s"] = st
            items.append(e)
        have = set(self._keys)
        lost = [e for e in self._lost if os.path.normcase(os.path.abspath(e["p"])) not in have]
        return {"v": STATE_VERSION, "items": items + lost, "sort": self.cmb_sort.currentIndex(),
                "side": self._side, "filter": self.cmb_filter.currentIndex(), "adv": self.chk_adv.isChecked()}

    def load_state(self, d) -> Tuple[int, int]:
        """Kaydedilmiş durumu ekler (listede zaten olanlara dokunmaz). (yüklenen, bulunamayan) döndürür."""
        if not isinstance(d, dict) or d.get("v") != STATE_VERSION:
            return 0, 0
        loaded = missing = 0
        for e in d.get("items", []):
            if not isinstance(e, dict) or not isinstance(e.get("p"), str):
                continue
            p = e["p"]
            if os.path.normcase(os.path.abspath(p)) in self._keys:
                continue
            try:
                st = os.stat(p)
            except OSError:
                if len(self._lost) < MAX_LOST:
                    self._lost.append({k: e[k] for k in ("p", "r", "f", "s") if k in e})
                missing += 1
                continue
            self._new_item(p, st, rot=e.get("r", 0), flag=e.get("f", 0), stars=e.get("s", 0))
            loaded += 1
        for combo, key in ((self.cmb_sort, "sort"), (self.cmb_filter, "filter")):
            v = d.get(key)
            if isinstance(v, int) and 0 <= v < combo.count():
                combo.blockSignals(True)
                combo.setCurrentIndex(v)
                combo.blockSignals(False)
        if isinstance(d.get("side"), int):
            self.slider.setValue(max(self.slider.minimum(), min(self.slider.maximum(), d["side"])))
        self.chk_adv.blockSignals(True)
        self.chk_adv.setChecked(bool(d.get("adv", True)))
        self.chk_adv.blockSignals(False)
        if self.cmb_sort.currentIndex() != SORT_MANUAL:
            self._resort()
        self.apply_filter()
        self._load_timer.start(0)
        return loaded, missing

    def ask_clear(self, n: int) -> bool:
        r = QMessageBox.question(self, "Listeyi temizle",
                                 f"{n} resim listeden kaldırılacak; bayrak, puan ve döndürmeler de silinir.\n"
                                 "Dosyalara dokunulmaz. Devam edilsin mi?")
        return r == QMessageBox.StandardButton.Yes

    def clear_all(self):
        if (self.count() or self._lost) and self.ask_clear(self.count()):
            self.clear()

    def rotated_entries(self) -> List[Tuple[str, int]]:
        """Seçimden bağımsız: döndürülmüş (açısı 0 olmayan) tüm resimler."""
        return [e for e in self.entries(False) if e[1] % 360]

    def _refresh_apply_button(self):
        n = len(self.rotated_entries())
        self.btn_apply.setEnabled(n > 0 and not self._busy)
        self.btn_apply.setText(f"Döndürmeleri uygula ({n})…" if n else "Döndürmeleri uygula…")

    def select_all(self):
        lv = self.list
        if not self._filter_active:
            lv.selectAll()
            return
        lv.blockSignals(True)                              # tek tek seçerken her adımda sinyal yayma
        for i in range(lv.count()):
            it = lv.item(i)
            it.setSelected(not it.isHidden())
        lv.blockSignals(False)
        self._sel_changed()
        lv.viewport().update()

    def rotate_selected(self, delta: int):
        for it in self.list.selectedItems():
            it.setData(ROT_ROLE, (int(it.data(ROT_ROLE) or 0) + delta) % 360)
        self.list.viewport().update()
        self._refresh_apply_button()
        self._touch()

    def remove_selected(self):
        rows = sorted((self.list.row(i) for i in self.list.selectedItems()), reverse=True)
        for r in rows:
            it = self.list.takeItem(r)
            p = it.data(PATH_ROLE)
            self._keys.discard(os.path.normcase(os.path.abspath(p)))
            self._thumbs.pop(p, None)
            self._items.pop(p, None)
            self._previews.pop(p, None)
        self.apply_filter()
        self._touch()

    def clear(self):
        self.list.clear()
        self._keys.clear()
        self._thumbs.clear()
        self._items.clear()
        self._previews.clear()
        self._lost.clear()
        self.apply_filter()
        self._touch()

    def open_selected(self):
        self._open_entries(self.entries())

    def _open_entries(self, entries):
        if entries:
            self.openRequested.emit(list(entries))

    def _update_empty(self):
        n = self.list.count()
        if n and self._stat[2] == 0:
            self.empty.setText("Bu filtreye uyan resim yok.")
        else:
            self.empty.setText(EMPTY_TEXT)
        self.empty.setVisible(n == 0 or self._stat[2] == 0)
        self._place_empty()

    def _place_empty(self):
        self.empty.setGeometry(self.list.viewport().rect())

    def _place_empty_later(self):
        QTimer.singleShot(0, self._place_empty)              # liste, yerleşimden sonra son boyutunu alır

    # -- yakınlaştırma ---------------------------------------------------------
    def _on_zoom(self, v):
        self._side = int(v)
        self._apply_zoom()
        self._touch()

    def zoom_steps(self, n: int):
        self.slider.setValue(self.slider.value() + n * ZOOM_STEP)

    def _apply_zoom(self):
        lv = self.list
        anchor = lv.itemAt(lv.viewport().rect().center()) if lv.count() else None
        y0 = lv.visualItemRect(anchor).top() if anchor is not None else 0
        lv.setGridSize(self.cell_size())
        lv.doItemsLayout()
        if anchor is not None:                       # bakılan resim ekranda aynı yerde kalsın
            sb = lv.verticalScrollBar()
            sb.setValue(sb.value() + lv.visualItemRect(anchor).top() - y0)
        lv.viewport().update()
        self._load_timer.start(60)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_empty_later()
        self._load_timer.start(60)

    # -- küçük resimleri tembel yükle ----------------------------------------------
    def _load_visible(self):
        n = self.list.count()
        if not n:
            return
        lv = self.list
        rows = [i for i in range(n) if not lv.item(i).isHidden()] if self._filter_active else range(n)
        m = len(rows)
        if not m:
            return
        vp = lv.viewport().rect()
        top, bot = vp.top() - vp.height(), vp.bottom() + vp.height()      # bir ekran pay
        lo, hi = 0, m                                     # görünen satırlar yukarıdan aşağıya sıralı: ikili arama
        while lo < hi:
            mid = (lo + hi) // 2
            if lv.visualItemRect(lv.item(rows[mid])).bottom() < top:
                lo = mid + 1
            else:
                hi = mid
        paths, shown = [], []
        for k in range(lo, m):
            it = lv.item(rows[k])
            r = lv.visualItemRect(it)
            if r.top() > bot:
                break
            paths.append(it.data(PATH_ROLE))
            if r.bottom() >= vp.top() and r.top() <= vp.bottom():
                shown.append(it.data(PATH_ROLE))
        self._want = set(paths)
        shown_set = set(shown)
        todo = [p for p in shown if p not in self._thumbs and p not in self._pending]            # önce görünenler
        todo += [p for p in paths if p not in shown_set and p not in self._thumbs and p not in self._pending]
        for p in reversed(todo):                          # ilk görünen en yüksek öncelik; en yeni istek önce
            self._seq += 1
            self._pending.add(p)
            self._pool.start(_LoadTask(self._sig, p, "thumb", self._want), self._seq)

    def _on_loaded(self, path, kind, img: QImage, dims: QSize, date: str):
        if kind == "skip":
            self._pending.discard(path)
            self._load_timer.start(0)                     # arada yeniden görünür olduysa tekrar iste
            return
        if kind == "thumb":
            self._pending.discard(path)
            it = self._items.get(path)
            if it is not None:
                self._thumbs[path] = QPixmap.fromImage(img) if not img.isNull() else QPixmap()
                while len(self._thumbs) > THUMB_CACHE:
                    self._thumbs.popitem(last=False)
                self.list.viewport().update(self.list.visualItemRect(it))
            return
        self._prev_pending.discard(path)
        if not img.isNull():
            self._previews[path] = (QPixmap.fromImage(img), dims, date)
            while len(self._previews) > 24:
                self._previews.popitem(last=False)
        self._try_show_preview()

    def _keys_paths(self):
        return set(self._items)

    # -- hover önizleme --------------------------------------------------------------
    def eventFilter(self, obj, ev):
        if self._in_filter:                 # önizleme penceresi göster/gizle olay üretir: iç içe girme
            return False
        self._in_filter = True
        try:
            return self._filter(obj, ev)
        finally:
            self._in_filter = False

    def _filter(self, obj, ev):
        t = ev.type()
        if obj is self.list.viewport():
            if t == QEvent.Type.MouseMove:
                if ev.buttons() != Qt.MouseButton.NoButton:
                    self._hide_preview()
                else:
                    it = self.list.itemAt(ev.position().toPoint())
                    p = it.data(PATH_ROLE) if it is not None else None
                    self._anchor = ev.globalPosition().toPoint()
                    if p != self._hover_path:
                        self._hide_preview()
                        self._hover_path = p
                        if p:
                            self._request_preview(p)
                            self._tip_timer.start()
            elif t in (QEvent.Type.Leave, QEvent.Type.MouseButtonPress, QEvent.Type.Wheel):
                self._hide_preview()
                self._hover_path = None if t == QEvent.Type.Leave else self._hover_path
        elif obj is self.list and t == QEvent.Type.KeyPress:
            k = ev.key()
            if k == Qt.Key.Key_Space and not ev.isAutoRepeat():
                self._quick_look()
                return True
            if k == Qt.Key.Key_Escape and self.preview.isVisible():
                self._hide_preview()
                return True
            if ev.modifiers() & Qt.KeyboardModifier.ControlModifier and k in (
                    Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus, Qt.Key.Key_0):
                if k == Qt.Key.Key_0:
                    self.slider.setValue(160)
                else:
                    self.zoom_steps(-1 if k == Qt.Key.Key_Minus else 1)
                return True
            mods = ev.modifiers()
            if mods & Qt.KeyboardModifier.ControlModifier and k == Qt.Key.Key_A:
                self.select_all()
                return True
            if not mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
                           | Qt.KeyboardModifier.MetaModifier):
                if k == Qt.Key.Key_P:
                    self.mark_selected(flag=1)
                    return True
                if k == Qt.Key.Key_X:
                    self.mark_selected(flag=-1)
                    return True
                if k == Qt.Key.Key_U:
                    self.mark_selected(flag=0)
                    return True
                if Qt.Key.Key_0 <= k <= Qt.Key.Key_5:
                    self.mark_selected(stars=int(k) - int(Qt.Key.Key_0), toggle_star=k != Qt.Key.Key_0)
                    return True
                if k == Qt.Key.Key_C:
                    self.compare_selected()
                    return True
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.open_selected()
                return True
            if k == Qt.Key.Key_Delete:
                self.remove_selected()
                return True
            self._hide_preview()
        elif obj is self.list and t in (QEvent.Type.FocusOut, QEvent.Type.Hide):
            self._hide_preview()
        return super().eventFilter(obj, ev)

    def _request_preview(self, path):
        if path in self._previews or path in self._prev_pending:
            return
        self._prev_pending.add(path)
        self._pool.start(_LoadTask(self._sig, path, "preview"))

    def _tip_elapsed(self):
        self._tip_due = True
        self._try_show_preview()

    def _quick_look(self):
        it = self.list.currentItem()
        if it is None:
            return
        if self.preview.isVisible():
            self._hide_preview()
            return
        self._hover_path = it.data(PATH_ROLE)
        r = self.list.visualItemRect(it)
        self._anchor = self.list.viewport().mapToGlobal(r.center())
        self._request_preview(self._hover_path)
        self._tip_due = True
        self._try_show_preview()

    def _try_show_preview(self):
        p = self._hover_path
        if not (self._tip_due and p and p in self._previews):
            return
        it = self._items.get(p)
        if it is None:
            return
        pm, dims, date = self._previews[p]
        rot = int(it.data(ROT_ROLE) or 0) % 360
        if rot:
            pm = pm.transformed(QTransform().rotate(rot), Qt.TransformationMode.SmoothTransformation)
            if rot % 180:
                dims = QSize(dims.height(), dims.width())
        if not date:
            date = datetime.fromtimestamp(it.data(MTIME_ROLE)).strftime("%d.%m.%Y %H:%M")
        cap = f"{os.path.basename(p)}\n{dims.width()} × {dims.height()} · {human_size(int(it.data(SIZE_ROLE)))} · {date}"
        tags = []
        fl, stn = int(it.data(FLAG_ROLE) or 0), int(it.data(STAR_ROLE) or 0)
        if fl:
            tags.append("✓ Tutuldu" if fl > 0 else "✕ Elendi")
        if stn:
            tags.append("★" * stn)
        if tags:
            cap += "\n" + " · ".join(tags)
        self.preview.present(pm, cap, self._anchor)

    def _hide_preview(self):
        self._tip_timer.stop()
        self._tip_due = False
        if self._hiding or not self.preview.isVisible():
            return
        self._hiding = True                # hide() odak olayı üretir: yeniden girişi engelle
        try:
            self.preview.hide()
        finally:
            self._hiding = False

    def hideEvent(self, e):
        self._hide_preview()
        super().hideEvent(e)

    # -- sağ tık menüsü ---------------------------------------------------------
    def reset_rotation_selected(self):
        for it in self.list.selectedItems():
            it.setData(ROT_ROLE, 0)
        self.list.viewport().update()
        self._refresh_apply_button()
        self._touch()

    def reveal_in_folder(self, path: str):
        p = os.path.normpath(path)
        try:
            subprocess.Popen(f'explorer /select,"{p}"')
        except OSError:
            self.message.emit("Klasör açılamadı.", "warning")

    def build_context_menu(self, item) -> QMenu:
        """Öğe üzerinde: seçime göre işlemler; boşlukta: ekleme / tümünü seç."""
        m = QMenu(self)
        if item is None:
            m.addAction(icon("check"), "Tümünü seç\tCtrl+A", self.select_all).setEnabled(self.count() > 0)
            m.addSeparator()
            m.addAction(icon("folder"), "Klasör aç…", self.choose_folder)
            m.addAction(icon("image"), "Resim ekle…", self.choose_files)
            return m
        sel = self.entries(True)
        n = len(sel)
        head = m.addAction(os.path.basename(sel[0][0]) if n == 1 else f"{n} resim seçili")
        head.setEnabled(False)
        m.addSeparator()
        m.addAction(icon("edit_text"), "Düzenleyicide aç\tEnter", self.open_selected).setEnabled(not self._busy)
        m.addAction(icon("eye"), "Hızlı bak\tBoşluk", self._quick_look)
        m.addSeparator()
        m.addAction(icon("flag", "accent"), "Tut\tP", lambda: self.mark_selected(flag=1))
        m.addAction(icon("close", "danger"), "Ele\tX", lambda: self.mark_selected(flag=-1))
        m.addAction("Bayrağı kaldır\tU", lambda: self.mark_selected(flag=0))
        sub = m.addMenu(icon("star"), "Puan ver")
        for k in range(1, 6):
            sub.addAction("★" * k + f"\t{k}", lambda k=k: self.mark_selected(stars=k))
        sub.addAction("Puanı kaldır\t0", lambda: self.mark_selected(stars=0))
        m.addAction(icon("compare"), "Karşılaştır\tC", self.compare_selected).setEnabled(2 <= n <= 4)
        m.addSeparator()
        m.addAction(icon("rotate_cw"), "Sağa döndür (90°)", lambda: self.rotate_selected(90))
        m.addAction(icon("rotate_ccw"), "Sola döndür (90°)", lambda: self.rotate_selected(-90))
        m.addAction(icon("reset"), "180° döndür", lambda: self.rotate_selected(180))
        any_rot = any(r % 360 for _p, r in sel)
        m.addAction("Döndürmeyi sıfırla", self.reset_rotation_selected).setEnabled(any_rot)
        m.addSeparator()
        m.addAction(icon("save"), "Döndürmeyi dosyaya uygula…", lambda: self.apply_rotations(True)).setEnabled(
            any_rot and not self._busy)
        m.addAction(icon("download"), "Kopyaları kaydet…", lambda: self.export_selected("jpg")).setEnabled(not self._busy)
        m.addAction(icon("merge"), "PDF'e birleştir…", lambda: self.export_selected("pdf")).setEnabled(not self._busy)
        m.addSeparator()
        a = m.addAction(icon("folder"), "Klasörde göster", lambda: self.reveal_in_folder(sel[0][0]))
        a.setEnabled(n == 1)
        m.addAction(icon("copy"), "Dosya yolunu kopyala" if n == 1 else "Dosya yollarını kopyala",
                    lambda: QGuiApplication.clipboard().setText("\n".join(os.path.normpath(p) for p, _r in sel)))
        m.addSeparator()
        m.addAction(icon("trash"), "Listeden kaldır\tDel", self.remove_selected)
        return m

    def _context_menu(self, pos):
        self._hide_preview()
        it = self.list.itemAt(pos)
        if it is not None and not it.isSelected():          # sağ tıklanan seçili değilse yalnız o seçilir
            self.list.clearSelection()
            it.setSelected(True)
            self.list.setCurrentItem(it)
        self._exec_menu(self.build_context_menu(it), self.list.viewport().mapToGlobal(pos))

    def _exec_menu(self, menu: QMenu, global_pos: QPoint):
        menu.exec(global_pos)                              # testte sahtelenir

    # -- döndürmeleri özgün dosyalara yaz -----------------------------------------
    def ask_apply(self, n: int):
        """Testte sahtelenir."""
        return ask_apply_rotations(self, n, "resmin", "galeride")

    def apply_rotations(self, selected_only: bool = False):
        entries = [e for e in self.entries(True) if e[1] % 360] if selected_only else self.rotated_entries()
        if not entries or self._busy:
            return
        backup = self.ask_apply(len(entries))
        if backup is None:
            return
        self._busy = True
        self.progress.setRange(0, len(entries))
        self.progress.setValue(0)
        self.progress.show()
        self._sel_changed()
        self._pool.start(_ApplyTask(self._apply_sig, entries, bool(backup)))

    def _on_apply_done(self, ok: list, bad: list):
        self._busy = False
        self.progress.hide()
        done = set(ok)
        for i in range(self.list.count()):
            it = self.list.item(i)
            p = it.data(PATH_ROLE)
            if p in done:
                it.setData(ROT_ROLE, 0)                      # artık dosyanın kendisi döndü
                self._touch()
                self._thumbs.pop(p, None)
                self._previews.pop(p, None)
                try:
                    it.setData(SIZE_ROLE, os.stat(p).st_size)
                except OSError:
                    pass
        self.list.viewport().update()
        self._sel_changed()
        self._load_timer.start(0)
        if bad:
            names = ", ".join(f"{os.path.basename(p)} ({e})" for p, e in bad[:3])
            more = f" … +{len(bad) - 3}" if len(bad) > 3 else ""
            self.message.emit(f"{len(ok)} resim güncellendi, {len(bad)} dosya yazılamadı: {names}{more}", "warning")
        else:
            self.message.emit(f"{len(ok)} resim döndürülmüş hâliyle kaydedildi.", "success")

    # -- dışa aktarma -----------------------------------------------------------
    def export_selected(self, mode: str):
        entries = self.entries()
        if not entries or self._busy:
            return
        dlg = GalleryExportDialog(len(entries), mode, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        opts = dlg.options()
        first = entries[0][0]
        if mode == "pdf":
            target, _ = QFileDialog.getSaveFileName(
                self, "Birleşik PDF'i kaydet", os.path.join(os.path.dirname(first), "Fotograflar.pdf"),
                "PDF (*.pdf)")
            if not target:
                return
            if not target.lower().endswith(".pdf"):
                target += ".pdf"
        else:
            target = QFileDialog.getExistingDirectory(self, "Kopyaların kaydedileceği klasör",
                                                      os.path.dirname(first))
            if not target:
                return
        self.start_export(entries, target, mode, opts)

    def start_export(self, entries, target, mode, opts):
        self._busy = True
        self._export_mode, self._export_open = mode, bool(opts.get("open_after"))
        self.progress.setRange(0, len(entries))
        self.progress.setValue(0)
        self.progress.show()
        self._sel_changed()
        self._pool.start(_ExportTask(self._exp_sig, list(entries), target, mode, opts))

    def _on_export_progress(self, i, n):
        self.progress.setRange(0, n)
        self.progress.setValue(i)

    def _on_export_done(self, target, err):
        self._busy = False
        self.progress.hide()
        self._sel_changed()
        if err:
            self.message.emit(f"Kaydedilemedi: {err}", "warning")
        elif self._export_mode == "pdf":
            self.pdfCreated.emit(target, self._export_open)
        else:
            self.message.emit(f"Kopyalar kaydedildi: {target}", "success")

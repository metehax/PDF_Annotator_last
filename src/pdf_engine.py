"""
pdf_engine.py
=============
PyMuPDF (fitz) sarmalayıcısı: sayfa render (LRU önbellekli + asenkron),
metin satırı / arama / içindekiler çıkarımı, sayfa yönetimi (ekle / sil /
kopyala / taşı / döndür), PDF & görsel dışa aktarım, filigran motoru ve
JSON proje kaydı.

Performans ve kaynak yönetimi ilkeleri:
    * `PDFDocument._pix_cache`, en fazla `LRU_CACHE_SIZE` sayfayı tutan bir
      `collections.OrderedDict` tabanlı LRU önbellektir; sınırsız büyümez.
    * Render işlemi `PageRenderTask` (QRunnable) ile arka plan iş
      parçacığında (QThreadPool) yapılır; sonuç bir QImage olarak Qt
      sinyaliyle ana iş parçacığına taşınır (QPixmap yalnızca ana iş
      parçacığında oluşturulur — Qt bunu şart koşar).
    * `fitz.Document` nesnesi tek seferde tek iş parçacığından erişilecek
      şekilde bir `threading.RLock` ile korunur (MuPDF thread-safe değildir).
    * `PDFDocument.close()` dosyayı açıkça kapatır; oturum kapatıldığında
      MainWindow bunu çağırarak dosya kilitlenmelerini ve C seviyesi bellek
      sızıntılarını önler.
"""

from __future__ import annotations

import io
import json
import os
import threading
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pymupdf as fitz

from PySide6.QtCore import QBuffer, QIODevice, QObject, QRunnable, QSize, Qt, Signal
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

import importers
import lightmodes
import pdfannots
from models import (
    Annotation, BlurAnnotation, RedactionAnnotation, UPRIGHT, WatermarkConfig, qcolor_to_fitz,
    upright_page,
)

LRU_CACHE_SIZE = 10          # Render önbelleğinde tutulacak azami sayfa sayısı
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp")
IMAGE_PAGE_MAX_PT = 1600.0    # Resimden üretilen sayfanın en uzun kenarı (pt)
MAX_PIXELS = 60_000_000      # tek render için piksel üst sınırı (MuPDF 'Overly large image' hatası)
RENDER_SCALE = 2.0            # Ekran önizleme render çarpanı


# ---------------------------------------------------------------------------
# LRU önbellek
# ---------------------------------------------------------------------------
class LRUCache:
    """Basit, genel amaçlı LRU önbellek (collections.OrderedDict tabanlı).

    Sınırsız büyüyen sözlüklerin aksine, en fazla `maxsize` girdi tutar;
    kapasite aşıldığında en uzun süredir kullanılmayan girdi atılır.
    """

    def __init__(self, maxsize: int = LRU_CACHE_SIZE):
        self.maxsize = maxsize
        self._data: "OrderedDict[Any, Any]" = OrderedDict()

    def get(self, key):
        if key in self._data:
            self._data.move_to_end(key)
            return self._data[key]
        return None

    def put(self, key, value):
        self._data[key] = value
        self._data.move_to_end(key)
        while len(self._data) > self.maxsize:
            self._data.popitem(last=False)

    def pop(self, key, default=None):
        return self._data.pop(key, default)

    def clear(self):
        self._data.clear()

    def __contains__(self, key):
        return key in self._data

    def __len__(self):
        return len(self._data)


# ---------------------------------------------------------------------------
# Font çözümleme (Türkçe karakter güvenli fallback)
# ---------------------------------------------------------------------------
def find_unicode_font() -> Optional[str]:
    candidates = [
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\tahoma.ttf",
        r"C:\Windows\Fonts\calibri.ttf",
        r"C:\Windows\Fonts\verdana.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/Library/Fonts/Arial.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def resolve_font_ctx() -> Optional[Tuple[str, str]]:
    """('trfont', font_dosya_yolu) ya da bulunamazsa None döner."""
    path = find_unicode_font()
    return ("trfont", path) if path else None


def text_width(text: str, font_ctx: Optional[Tuple[str, str]], fontsize: float) -> float:
    """Metin genişliğini hesaplar. Özel bir gömülü font (font_ctx) varsa
    fitz.get_text_length onun adını tanımaz — bu yüzden fitz.Font(fontfile=…)
    üzerinden ölçülür; yoksa yerleşik 'helv' kullanılır."""
    if font_ctx is not None:
        try:
            return fitz.Font(fontfile=font_ctx[1]).text_length(text, fontsize=fontsize)
        except Exception:
            pass
    return fitz.get_text_length(text, fontname="helv", fontsize=fontsize)


# ---------------------------------------------------------------------------
# Görsel yardımcıları (resim ekleme + filigran motoru ortak kullanır)
# ---------------------------------------------------------------------------
def qimage_to_png_bytes(img: QImage) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def load_image_bytes_from_path(path: str, target_width: int = 1024) -> bytes:
    """PNG/JPEG/BMP/GIF dosyalarını olduğu gibi okur; SVG'yi Qt'nin kendi
    SVG render motoruyla (QSvgRenderer) yüksek çözünürlükte PNG'ye
    rasterize eder (saydamlık korunur)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".svg":
        renderer = QSvgRenderer(path)
        size = renderer.defaultSize()
        if size.width() <= 0 or size.height() <= 0:
            size = QSize(target_width, target_width)
        aspect = size.height() / size.width() if size.width() else 1.0
        w = target_width
        h = max(1, int(round(w * aspect)))
        img = QImage(w, h, QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.transparent)
        painter = QPainter(img)
        renderer.render(painter)
        painter.end()
        return qimage_to_png_bytes(img)
    with open(path, "rb") as f:
        return f.read()


def bake_opacity_into_image(data: bytes, opacity: float) -> bytes:
    """PyMuPDF'in insert_image'i doğrudan bir saydamlık parametresi kabul
    etmediğinden, istenen opaklığı Pillow ile alfa kanalına gömerek PNG
    olarak yeniden üretir. opacity>=~1 ise veri değiştirilmeden döner."""
    opacity = max(0.0, min(1.0, opacity))
    if opacity >= 0.999:
        return data
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("RGBA")
    r, g, b, a = im.split()
    a = a.point(lambda v: int(v * opacity))
    im.putalpha(a)
    out = io.BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()


def rotate_image_bytes(data: bytes, angle_deg: float) -> bytes:
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("RGBA")
    rotated = im.rotate(-angle_deg, expand=True, resample=Image.BICUBIC)
    out = io.BytesIO()
    rotated.save(out, format="PNG")
    return out.getvalue()


# ---------------------------------------------------------------------------
# Asenkron sayfa render (QThreadPool / QRunnable)
# ---------------------------------------------------------------------------
class RenderSignals(QObject):
    finished = Signal(int, QImage)
    failed = Signal(int, str)


def _log_skip(what: str, ex: Exception) -> None:
    """Sessizce atlanan (ama yutulmaması gereken) hatayı günlüğe yazar."""
    try:
        import crashguard
        crashguard.get_logger().warning("%s yazılamadı, atlandı: %s", what, ex)
    except Exception:
        pass


def clamp_scale(rect, scale: float) -> float:
    """Sayfa `rect` (pt) `scale` ile `MAX_PIXELS`'i aşacaksa ölçeği küçültür."""
    area = max(1.0, rect.width * rect.height) * scale * scale
    return scale if area <= MAX_PIXELS else (MAX_PIXELS / max(1.0, rect.width * rect.height)) ** 0.5


class PageRenderTask(QRunnable):
    """Bir sayfayı arka plan iş parçacığında piksellere dönüştürür.

    UI donmasını önlemek için ana iş parçacığında ASLA çağrılmamalıdır;
    QThreadPool.start(task) ile zamanlanır. Sonuç QImage olarak sinyalle
    taşınır — QPixmap yalnızca ana iş parçacığında (slot içinde)
    oluşturulmalıdır, aksi halde Qt platformuna göre kararsız davranabilir.
    """

    def __init__(self, pdf: "PDFDocument", index: int, invert: bool = False,
                 scale: float = RENDER_SCALE, marks: bool = False):
        super().__init__()
        self.marks = marks                       # küçük resim: işaretler de çizilsin
        self.pdf = pdf
        self.index = index
        self.invert = invert
        self.scale = scale
        self.signals = RenderSignals()
        self.setAutoDelete(True)

    def run(self):
        try:
            img = (self.pdf.thumb_image(self.index, self.scale) if self.marks
                   else self.pdf.render_qimage_sync(self.index, self.invert, self.scale))
            self.signals.finished.emit(self.index, img)
        except Exception as ex:  # pragma: no cover - savunmacı
            self.signals.failed.emit(self.index, str(ex))


class SearchSignals(QObject):
    # NOT: Signal(dict) yerine Signal(object) kullanılıyor — PySide6, int
    # anahtarlı / fitz.Rect değerli sözlükleri QVariantMap'e dönüştürmeye
    # çalışıp veri kaybediyor. object ile Python nesnesi olduğu gibi taşınır.
    finished = Signal(object)
    failed = Signal(str)


class SearchTask(QRunnable):
    """Tüm belgede metin arar (page.search_for); büyük belgelerde UI'yi
    kilitlemesin diye arka planda çalışır."""

    def __init__(self, pdf: "PDFDocument", query: str):
        super().__init__()
        self.pdf = pdf
        self.query = query
        self.signals = SearchSignals()
        self.setAutoDelete(True)

    def run(self):
        try:
            result = self.pdf.search_document(self.query)
            self.signals.finished.emit(result)
        except Exception as ex:  # pragma: no cover
            self.signals.failed.emit(str(ex))


def is_image_path(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in IMAGE_EXTS


def is_openable(path: str) -> bool:
    """PDF, resim ya da PDF'e çevrilerek açılan bir belge mi (Word, UDF, e-posta, e-kitap…)?"""
    return path.lower().endswith(".pdf") or is_image_path(path) or importers.is_import_path(path)


def image_to_pdf_document(path: str) -> Tuple["fitz.Document", float]:
    """Resim dosyasını (çok sayfalı TIFF dahil) tek sayfa/kare başına bir PDF
    sayfasına dönüştürür. EXIF yönü uygulanır. Döndürülen ikinci değer,
    sayfayı orijinal piksel çözünürlüğüne geri render etmek için gereken
    zoom çarpanıdır."""
    from PIL import Image, ImageOps, ImageSequence

    doc = fitz.open()
    native_zoom = 1.0
    with Image.open(path) as im:
        is_jpeg = (im.format or "").upper() == "JPEG"
        frames = ImageSequence.Iterator(im) if (im.format or "").upper() == "TIFF" else [im]
        for frame in frames:
            fr = ImageOps.exif_transpose(frame.copy())
            has_alpha = fr.mode in ("RGBA", "LA") or (fr.mode == "P" and "transparency" in fr.info)
            fr = fr.convert("RGBA" if has_alpha else "RGB")
            buf = io.BytesIO()
            if is_jpeg and not has_alpha:
                fr.save(buf, format="JPEG", quality=95)
            else:
                fr.save(buf, format="PNG")
            w, h = fr.size
            scale = min(1.0, IMAGE_PAGE_MAX_PT / max(w, h))
            native_zoom = max(native_zoom, 1.0 / scale)
            page = doc.new_page(width=w * scale, height=h * scale)
            page.insert_image(page.rect, stream=buf.getvalue())
    if doc.page_count == 0:
        raise ValueError("Resimde sayfa bulunamadı")
    return doc, native_zoom


class PasswordRequired(Exception):
    """Belge parolalı ve parola verilmedi / yanlış."""

    def __init__(self, wrong: bool = False):
        super().__init__("Parola gerekli" if not wrong else "Parola yanlış")
        self.wrong = wrong


# ---------------------------------------------------------------------------
# PDF belgesi sarmalayıcı
# ---------------------------------------------------------------------------
def burn_annotations(tmp: "fitz.Document", annotations_by_page: Dict[int, List[Annotation]], font_ctx,
                     real: bool = False) -> None:
    """İşaretleri verilen belgeye (çalışma kopyası) kalıcı olarak işler. `real`: vurgu, çizgi, şekil, kalem ve notlar
    içeriğe gömülmez, başka programlarda da düzenlenebilen PDF açıklaması olarak yazılır (`pdfannots`)."""
    for pidx, anns in annotations_by_page.items():
        if not anns:
            continue
        page = tmp[pidx]
        redactions = [a for a in anns if isinstance(a, RedactionAnnotation)]
        blurs = [a for a in anns if isinstance(a, BlurAnnotation)]
        others = [a for a in anns if not isinstance(a, (RedactionAnnotation, BlurAnnotation))]
        with upright_page(page) as pl:
            for r in redactions:
                r.apply_to_page(page, font_ctx, pl)
            if redactions:
                page.apply_redactions()
                for r in redactions:                 # etiket: altındaki içerik silindikten sonra yazılır
                    r.draw_label(page, font_ctx, pl)
            if blurs:
                # önce hepsinin bulanık görüntüsü hazırlanır, sonra alttaki içerik silinir
                for b in blurs:
                    b.prepare(page, pl)
                for b in blurs:
                    if b.erase_rect() is not None:
                        page.add_redact_annot(b.erase_rect(), fill=False)
                page.apply_redactions()
                for b in blurs:
                    b.apply_to_page(page, font_ctx, pl)
            keep = pdfannots.real_ones(others) if real else [False] * len(others)
            for a, k in zip(others, keep):
                if not k:
                    a.apply_to_page(page, font_ctx, pl)
            for a, k in zip(others, keep):               # açıklamalar içeriğin üstünde çizilir: en son
                if k:
                    pdfannots.write(page, pl, a)


class PDFDocument:
    """PyMuPDF belgesini sarar: render (LRU önbellekli + asenkron), metin
    çıkarımı / arama / içindekiler, dışa aktarım ve sayfa yönetimi."""
    real_annots = True             # dışa aktarımda işaretler gerçek PDF açıklaması olsun (Tercihler)
    font_ctx = None                # küçük resimlerdeki yazı işaretleri için (ana pencere verir)
    marks_of = None                # sayfa -> işaret listesi (oturum verir)
    converted = False              # diskteki dosya PDF değildi, açarken çevrildi
    keep_photos = True             # koyu okuma kiplerinde fotoğraflar ters çevrilmesin (tüm belgeler için ortak)

    def __init__(self, path: str, password: Optional[str] = None):
        self.path = path
        self.is_image = is_image_path(path)
        # Resim kaynaklı belgelerde orijinal piksel boyutuna dönüş çarpanı
        self.native_zoom = 1.0
        self.imported: Optional[importers.Imported] = None      # başka biçimden çevrildiyse notları ve ekleri
        if self.is_image:
            self.doc, self.native_zoom = image_to_pdf_document(path)
        elif importers.is_import_path(path):
            self.imported = importers.convert(path)
            self.doc = fitz.open(stream=self.imported.data, filetype="pdf")
            self.imported.data = b""
        else:
            # Bellekten aç: dosya kilitlenmez, böylece "Kaydet" özgün dosyanın üzerine yazabilir
            data = None
            try:
                with open(path, "rb") as f:
                    data = f.read()
            except OSError:
                pass
            if data is not None and b"%PDF-" in data[:1024]:
                self.doc = fitz.open(stream=data, filetype="pdf")
            else:
                self.doc = fitz.open(path)         # uzantısı yanıltıcı / bozuk dosya: biçimi MuPDF belirlesin
                if not self.doc.is_pdf and not self.doc.needs_pass and self.doc.page_count:
                    # .pdf adlı resim vb.: gerçek PDF'e çevrilir; yoksa PDF'e özgü çağrılar programı çökertir
                    raw, self.doc = self.doc, fitz.open("pdf", self.doc.convert_to_pdf())
                    raw.close()
                    self.converted = True
        # Parolalı belge: doğru parolayla açılır; bellekteki kopya şifresiz yazılır
        self.was_encrypted = bool(getattr(self.doc, "is_encrypted", False) or self.doc.needs_pass)
        if self.doc.needs_pass:
            if not password or not self.doc.authenticate(password):
                self.doc.close()
                raise PasswordRequired(wrong=bool(password))
        if self.doc.page_count == 0:                 # sayfasız belge görünümü/işlemleri bozar
            self.doc.close()
            raise ValueError("Belgede hiç sayfa yok.")
        self.lock = threading.RLock()          # MuPDF thread-safety koruması
        self._pix_cache = LRUCache(LRU_CACHE_SIZE)
        self._thumb_cache = LRUCache(64)
        self._lines_cache: Dict[int, list] = {}
        self._photo_cache: Dict[Tuple[int, int], list] = {}
        # Metin düzenleme aracı: (sayfa, force_ocr) -> ocr.extract_items sonucu
        self.edit_cache: Dict[Tuple[int, bool], Dict] = {}
        # Görünümün neyi yeniden çizmesi gerektiğini anlaması için sayaçlar:
        # layout_rev -> sayfa sayısı/boyutu değişti, _page_rev -> sayfa içeriği
        self.layout_rev = 0
        self._page_rev: Dict[int, int] = {}
        self._closed = False

    @property
    def page_count(self) -> int:
        return self.doc.page_count

    def page_size(self, index: int) -> Tuple[float, float]:
        with self.lock:
            r = self.doc[index].rect
            return r.width, r.height

    def page_rev(self, index: int) -> int:
        return self._page_rev.get(index, 0)

    def page_rotation(self, index: int) -> int:
        with self.lock:
            return int(self.doc[index].rotation)

    # -- önbellek yönetimi --------------------------------------------------
    def _invalidate(self):
        """Sayfa yapısı değiştiğinde (ekle/sil/taşı) TÜM önbellekleri
        temizler; sayfa indeksleri kaymış olabileceğinden kısmi güncelleme
        risklidir."""
        self._pix_cache.clear()
        self._thumb_cache.clear()
        self._lines_cache.clear()
        self._photo_cache.clear()
        self.edit_cache.clear()
        self.__dict__.setdefault("words_cache", {}).clear()
        self.layout_rev += 1
        self._page_rev.clear()

    def _invalidate_page(self, index: int):
        """Yalnızca tek bir sayfayı geçersiz kılar (ör. döndürme)."""
        self._pix_cache.pop(index)
        self._thumb_cache.pop(index)
        self._lines_cache.pop(index, None)
        for k in [k for k in self.edit_cache if k[0] == index]:
            self.edit_cache.pop(k, None)
        self.__dict__.setdefault("words_cache", {}).pop(index, None)
        self._page_rev[index] = self._page_rev.get(index, 0) + 1

    # -- render ---------------------------------------------------------
    def render_qimage_sync(self, index: int, invert=False,
                           scale: float = RENDER_SCALE) -> QImage:
        """Senkron, saf render — herhangi bir iş parçacığından çağrılabilir
        (kilit ile korunur). `invert`: okuma ışığı anahtarı (`lightmodes`; True = gece). UI'de doğrudan kullanmak yerine PageRenderTask
        üzerinden arka planda çağırın."""
        with self.lock:
            page = self.doc[index]
            scale = clamp_scale(page.rect, scale)
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            light = lightmodes.normalize(invert)
            keep = self._photo_boxes(index, page) if light and lightmodes.is_dark(light) and self.keep_photos else ()
        if not light:
            return QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
        # boyama kilidin dışında: büyük sayfada öbür render'ları bekletmesin
        rgb = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width * 3]
        out = lightmodes.recolor(rgb.reshape(pix.height, pix.width, 3), light,
                                 [tuple(int(round(v * scale)) for v in b) for b in keep])
        return QImage(out.tobytes(), pix.width, pix.height, pix.width * 3, QImage.Format.Format_RGB888).copy()

    def _photo_boxes(self, index: int, page) -> list:
        """Koyu okuma kiplerinde korunacak fotoğraflar (sayfa değişince yenilenir). Kilit altında çağrılır."""
        key = (index, self.page_rev(index))
        if key not in self._photo_cache:
            try:
                self._photo_cache[key] = lightmodes.photo_boxes(page)
            except Exception:                    # okunamayan resim bilgisi sayfanın çizilmesini engellemesin
                self._photo_cache[key] = []
        return self._photo_cache[key]

    def get_cached_pixmap(self, index: int) -> Optional[QPixmap]:
        return self._pix_cache.get(index)

    def cache_pixmap(self, index: int, pixmap: QPixmap) -> None:
        self._pix_cache.put(index, pixmap)

    def render_pixmap(self, index: int, invert: bool = False) -> QPixmap:
        """Senkron yol: önbellekte varsa direkt döner, yoksa hesaplayıp
        önbelleğe alır. Ana iş parçacığından çağrılmalıdır (QPixmap
        oluşturur). Asenkron akış için make_render_task() kullanın."""
        cached = self.get_cached_pixmap(index)
        if cached is not None:
            return cached
        img = self.render_qimage_sync(index, invert)
        pm = QPixmap.fromImage(img)
        self.cache_pixmap(index, pm)
        return pm

    def make_render_task(self, index: int, invert: bool = False,
                         scale: float = RENDER_SCALE, marks: bool = False) -> PageRenderTask:
        """Bir arka plan render görevi oluşturur (henüz başlatılmaz).
        Çağıran taraf, race durumunu önlemek için sinyalleri bağladıktan
        SONRA `QThreadPool.globalInstance().start(task)` ile başlatmalıdır.
        """
        return PageRenderTask(self, index, invert, scale, marks)

    def thumbnail(self, index: int, scale: float = 0.2) -> QPixmap:
        cached = self._thumb_cache.get(index)
        if cached is not None:
            return cached
        with self.lock:
            page = self.doc[index]
            scale = clamp_scale(page.rect, scale)
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            img = QImage(pix.samples, pix.width, pix.height, pix.stride,
                         QImage.Format.Format_RGB888).copy()
        pm = QPixmap.fromImage(img)
        self._thumb_cache.put(index, pm)
        return pm

    # -- metin / arama / içindekiler -----------------------------------------
    def text_lines(self, index: int):
        if index not in self._lines_cache:
            with self.lock:
                page = self.doc[index]
                rects = []
                data = page.get_text("dict")
                for block in data.get("blocks", []):
                    if block.get("type", 0) != 0:
                        continue
                    for line in block.get("lines", []):
                        rects.append(fitz.Rect(line["bbox"]) * page.rotation_matrix)     # görünen koordinat
            self._lines_cache[index] = rects
        return self._lines_cache[index]

    def words(self, index: int) -> list:
        """Sayfanın kelimeleri, görünen koordinatta: (x0, y0, x1, y1, metin, blok, satır, sıra). Taranmış sayfada
        arka planda OCR yapıldıysa onun kelimeleri; yapılmadıysa boş."""
        entry = self.__dict__.setdefault("words_cache", {}).get(index)
        if entry:
            return entry["words"]
        cache = self.__dict__.setdefault("_native_words", {})
        key = (index, self.page_rev(index), self.layout_rev)
        if key not in cache:
            with self.lock:
                page = self.doc[index]
                m = page.rotation_matrix
                out = []
                for w in page.get_text("words"):
                    r = fitz.Rect(w[:4]) * m
                    out.append((r.x0, r.y0, r.x1, r.y1, *w[4:]))
            if len(cache) > 60:
                cache.clear()
            cache[key] = out
        return cache[key]

    @staticmethod
    def _search(page, query: str) -> List["fitz.Rect"]:
        """Eşleşmeler GÖRÜNEN (döndürülmüş) sayfa koordinatında."""
        return [fitz.Rect(r) * page.rotation_matrix for r in page.search_for(query)]

    def search_page(self, index: int, query: str) -> List["fitz.Rect"]:
        if not query:
            return []
        with self.lock:
            return self._search(self.doc[index], query)

    def search_document(self, query: str) -> Dict[int, List["fitz.Rect"]]:
        results: Dict[int, List["fitz.Rect"]] = {}
        if not query:
            return results
        with self.lock:
            for i in range(self.doc.page_count):
                hits = self._search(self.doc[i], query)
                if hits:
                    results[i] = list(hits)
        return results

    def make_search_task(self, query: str) -> SearchTask:
        return SearchTask(self, query)

    def toc(self) -> List[Tuple[int, str, int]]:
        with self.lock:
            try:
                return self.doc.get_toc(simple=True)
            except Exception:
                return []

    # -- sayfa yönetimi ---------------------------------------------------
    def delete_page(self, index: int):
        with self.lock:
            self.doc.delete_page(index)
        self._invalidate()

    def insert_blank_page(self, index: int, width: float, height: float):
        with self.lock:
            self.doc.new_page(pno=index, width=width, height=height)
        self._invalidate()

    def duplicate_page(self, index: int):
        with self.lock:
            self.doc.copy_page(index, to=index)
        self._invalidate()

    def snapshot_bytes(self) -> bytes:
        """Belgenin tamamının bellekteki hâli (düzeltmeler geri alınabilsin diye)."""
        with self.lock:
            return self.doc.write()

    def replace_content(self, data: bytes):
        """Belgenin içeriğini `data` (PDF baytları) ile değiştirir (sayfa sayısı değişmeyen toplu düzeltmelerin geri alınması)."""
        with self.lock:
            new, old = fitz.open("pdf", data), self.doc
            self.doc = new
            try:
                old.close()
            except Exception:
                pass
        self._invalidate()

    def page_bytes(self, index: int) -> bytes:
        """Tek sayfalık PDF baytları (sayfa silme geri alınabilsin diye)."""
        with self.lock:
            tmp = fitz.open()
            try:
                tmp.insert_pdf(self.doc, from_page=index, to_page=index)
                return tmp.tobytes()
            finally:
                tmp.close()

    def insert_page_bytes(self, index: int, data: bytes):
        """`page_bytes` ile alınmış sayfayı `index` konumuna geri koyar."""
        with self.lock:
            src = fitz.open("pdf", data)
            try:
                self.doc.insert_pdf(src, from_page=0, to_page=0, start_at=index)
            finally:
                src.close()
        self._invalidate()

    def move_page(self, frm: int, to: int):
        with self.lock:
            self.doc.move_page(frm, to)
        self._invalidate()

    # -- toplu sayfa yapısı (geri alınabilir komutlar için) ----------------------------
    def reorder_pages(self, order: List[int]):
        """`order[i]` = yeni i. konuma gelecek ESKİ sayfa numarası (bir permütasyon)."""
        with self.lock:
            self.doc.select(list(order))
        self._invalidate()

    def delete_pages(self, pages: List[int]):
        with self.lock:
            for p in sorted(set(pages), reverse=True):
                self.doc.delete_page(p)
        self._invalidate()

    def snapshot_pages(self, pages: List[int]) -> "fitz.Document":
        """Verilen sayfaların (silinip geri getirilebilmesi için) bağımsız bir kopyasını döndürür."""
        tmp = fitz.open()
        with self.lock:
            for p in pages:
                tmp.insert_pdf(self.doc, from_page=p, to_page=p)
        return tmp

    def insert_snapshot(self, snap: "fitz.Document", k: int, at: int):
        """`snap`ın k. sayfasını belgenin `at` konumuna geri koyar."""
        with self.lock:
            self.doc.insert_pdf(snap, from_page=k, to_page=k, start_at=at)
        self._invalidate()

    def copy_page_after(self, index: int):
        """Sayfanın bağımsız (tam) kopyasını hemen ardına ekler."""
        with self.lock:
            n = self.doc.page_count
            self.doc.fullcopy_page(index, to=index + 1 if index + 1 < n else -1)
        self._invalidate()

    def rotate_page(self, index: int, delta_degrees: int):
        """Sayfayı 90°'nin katları kadar döndürür (fitz sayfasının kendi
        /Rotate özelliğine yazılır). PyMuPDF, page.rect ve get_pixmap()
        çıktısını otomatik olarak döndürülmüş boyuta göre üretir; bu sayede
        önizleme ve dışa aktarım EK bir koordinat dönüşümüne gerek kalmadan
        doğru hizalanır. NOT: döndürmeden ÖNCE eklenmiş işaretlerin (x,y)
        koordinatları eski eksen takımına göredir — döndürme sonrası
        kayabilirler (çağıran taraf kullanıcıyı uyarmalıdır)."""
        with self.lock:
            page = self.doc[index]
            page.set_rotation((page.rotation + delta_degrees) % 360)
        self._invalidate_page(index)
        self.layout_rev += 1

    def set_absolute_rotation(self, index: int, degrees: int):
        """JSON proje dosyasından döndürme durumunu geri yüklerken kullanılır."""
        with self.lock:
            self.doc[index].set_rotation(int(degrees) % 360)
        self._invalidate_page(index)
        self.layout_rev += 1

    # -- sayfa kırpma ----------------------------------------------------------
    def crop_page(self, index: int, vis: "fitz.Rect") -> "fitz.Rect":
        """Sayfayı GÖRÜNEN (döndürülmüş, şu anki kırpma kutusuna göre) koordinattaki
        `vis` alanına kırpar. Eski kırpma kutusunu döndürür (geri almak için)."""
        with self.lock:
            page = self.doc[index]
            old = fitz.Rect(page.cropbox)
            un = fitz.Rect(vis) * page.derotation_matrix
            un.normalize()
            pos = page.cropbox_position
            un = fitz.Rect(un.x0 + pos.x, un.y0 + pos.y, un.x1 + pos.x, un.y1 + pos.y)
            un &= page.mediabox
            if un.is_empty or un.width < 4 or un.height < 4:
                raise ValueError("Kırpma alanı çok küçük.")
            page.set_cropbox(un)
        self._invalidate_page(index)
        self.layout_rev += 1
        return old

    def restore_cropbox(self, index: int, old: "fitz.Rect") -> None:
        with self.lock:
            self.doc[index].set_cropbox(old)
        self._invalidate_page(index)
        self.layout_rev += 1

    def content_bbox(self, index: int, margin: float = 6.0) -> Optional["fitz.Rect"]:
        """Sayfadaki beyaz olmayan içeriğin sınırı (görünen koordinat); boşsa None."""
        from PIL import Image, ImageChops
        with self.lock:
            z = clamp_scale(self.doc[index].rect, 0.5)
            pix = self.doc[index].get_pixmap(matrix=fitz.Matrix(z, z), alpha=False)
            page_rect = self.doc[index].rect
        im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        bg = Image.new("RGB", im.size, (255, 255, 255))
        box = ImageChops.difference(im, bg).convert("L").point(lambda v: 255 if v > 12 else 0).getbbox()
        if not box:
            return None
        r = fitz.Rect(box[0] / z - margin, box[1] / z - margin, box[2] / z + margin, box[3] / z + margin)
        return r & page_rect

    # -- kaynak temizliği ----------------------------------------------------
    def close(self):
        """Dosya kilitlenmelerini önlemek için PyMuPDF belgesini açıkça
        kapatır; tekrar çağrılması güvenlidir (idempotent)."""
        if self._closed:
            return
        with self.lock:
            try:
                self.doc.close()
            finally:
                self._closed = True
        self._invalidate()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    # -- dışa aktarım -------------------------------------------------------
    def _annotated_copy(self, annotations_by_page: Dict[int, List[Annotation]], font_ctx,
                        real: bool = False) -> "fitz.Document":
        with self.lock:
            tmp = fitz.open("pdf", self.doc.write())
        burn_annotations(tmp, annotations_by_page, font_ctx, real and self.real_annots)
        return tmp

    def links(self, index: int) -> list:
        """Sayfadaki tıklanabilir bağlantılar: PyMuPDF sözlükleri, kutular ("from") görünen sayfa koordinatında."""
        key = (index, self.page_rev(index), self.layout_rev)
        cache = self.__dict__.setdefault("_links_cache", {})
        if key not in cache:
            with self.lock:
                try:
                    found = self.doc[index].get_links()
                except Exception:                # bozuk bağlantı sayfayı kullanılmaz yapmasın
                    found = []
            if len(cache) > 200:
                cache.clear()
            cache[key] = found
        return cache[key]

    def thumb_image(self, index: int, scale: float, skip: tuple = ()) -> QImage:
        """Küçük resim: sayfa + üzerindeki işaretler (`skip` türleri çizilmez). Her iş parçacığından çağrılabilir."""
        anns = [a for a in list(self.marks_of(index)) if not isinstance(a, skip)] if self.marks_of else []
        if anns:
            try:
                with self.lock:
                    one = fitz.open()
                    one.insert_pdf(self.doc, from_page=index, to_page=index)
                    burn_annotations(one, {0: anns}, self.font_ctx)
                    pix = one[0].get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                    one.close()
                return QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888).copy()
            except Exception:                    # işaretler çizilemezse sayfanın kendisi gösterilsin
                pass
        return self.render_qimage_sync(index, scale=scale)

    def export_pdf(self, out_path: str, annotations_by_page, font_ctx,
                    watermark: Optional[WatermarkConfig] = None, security=None,
                    compress: Optional[str] = None, headfoot=None, source_name: str = "") -> None:
        """security: docsec.SecurityOptions (parola/izinler), compress: docsec seviye anahtarı,
        headfoot: headfoot.HeadFootConfig (sayfa numarası / üstbilgi / altbilgi / Bates)."""
        tmp = self._annotated_copy(annotations_by_page, font_ctx, real=True)
        if headfoot is not None:
            from headfoot import apply_header_footer
            apply_header_footer(tmp, headfoot, font_ctx, source_name)
        if watermark is not None:
            current_index = 0
            pages = (list(range(tmp.page_count)) if watermark.scope != "current"
                     else [current_index])
            apply_watermark_to_pages(tmp, watermark, font_ctx, pages)
        from docsec import apply_compression, save_kwargs
        kwargs = apply_compression(tmp, compress)
        kwargs.update(save_kwargs(security))
        part = out_path + ".part"             # önce geçici dosya: disk dolu/hata olursa özgün hedef bozulmaz
        try:
            tmp.save(part, **kwargs)
            tmp.close()
            os.replace(part, out_path)
        except BaseException:
            try:
                tmp.close()
            except Exception:
                pass
            try:
                os.remove(part)
            except OSError:
                pass
            raise

    def export_image(self, index: int, page_annotations, font_ctx, out_path: str,
                      zoom: Optional[float] = None) -> None:
        if zoom is None:
            # Resim kaynaklıysa orijinal çözünürlükte, PDF ise 3x
            zoom = self.native_zoom if self.is_image else 3.0
        tmp = self._annotated_copy({index: page_annotations}, font_ctx)
        zoom = clamp_scale(tmp[index].rect, zoom)
        pix = tmp[index].get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        tmp.close()
        ext = os.path.splitext(out_path)[1].lower()
        if ext in (".png", ".jpg", ".jpeg"):
            pix.save(out_path, jpg_quality=95)
            return
        from PIL import Image
        im = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        im.save(out_path)


# ---------------------------------------------------------------------------
# Filigran (Watermark) motoru
# ---------------------------------------------------------------------------
def _item_base_size(config: WatermarkConfig, page_rect: "fitz.Rect",
                     font_ctx=None) -> Tuple[float, float]:
    if config.mode == "text":
        w = text_width(config.text or " ", font_ctx, config.font_size) or config.font_size
        h = config.font_size * 1.3
        return w, h
    scale = max(0.02, min(1.0, config.image_scale))
    w = page_rect.width * scale
    ar = 1.0
    if config.image_bytes:
        img = QImage()
        img.loadFromData(config.image_bytes)
        if img.width():
            ar = img.height() / img.width()
    return w, w * ar


def _draw_watermark_item(page: "fitz.Page", config: WatermarkConfig, font_ctx, cx: float, cy: float,
                         pl=UPRIGHT) -> None:
    if config.mode == "text":
        if not config.text:
            return
        color = qcolor_to_fitz(config.color)
        tw = text_width(config.text, font_ctx, config.font_size)
        c = pl.pt(cx, cy)
        baseline = fitz.Point(c.x - tw / 2, c.y + config.font_size * 0.35)
        morph = (c, fitz.Matrix(config.rotation + pl.rot))
        kwargs = dict(fontsize=config.font_size, color=color,
                      fill_opacity=config.opacity, morph=morph)
        try:
            if font_ctx is not None:
                page.insert_text(baseline, config.text, fontname=font_ctx[0],
                                  fontfile=font_ctx[1], **kwargs)
            else:
                page.insert_text(baseline, config.text, fontname="helv", **kwargs)
        except Exception as ex:
            _log_skip("filigran metni", ex)
    else:
        if not config.image_bytes:
            return
        rotated = rotate_image_bytes(config.image_bytes, config.rotation) if config.rotation else config.image_bytes
        stream = bake_opacity_into_image(rotated, config.opacity)
        img = QImage()
        img.loadFromData(stream)
        base_w, _base_h = _item_base_size(config, pl.visible or page.rect, font_ctx)
        ar = (img.height() / img.width()) if img.width() else 1.0
        rw, rh = base_w, base_w * ar
        rect = pl.rect((cx - rw / 2, cy - rh / 2, cx + rw / 2, cy + rh / 2))
        try:
            page.insert_image(rect, stream=stream, keep_proportion=False, overlay=True, rotate=pl.rot)
        except Exception as ex:
            _log_skip("filigran resmi", ex)


def _draw_tiled_watermark(page: "fitz.Page", config: WatermarkConfig, font_ctx, pl=UPRIGHT) -> None:
    rect = pl.visible or page.rect
    bw, bh = _item_base_size(config, rect, font_ctx)
    step_x = max(bw * config.tile_spacing, 20.0)
    step_y = max(bh * config.tile_spacing, 20.0)
    y = step_y / 2
    row = 0
    while y < rect.height + step_y:
        offset = (step_x / 2) if (row % 2) else 0.0
        x = offset
        while x < rect.width + step_x:
            _draw_watermark_item(page, config, font_ctx, x, y, pl)
            x += step_x
        y += step_y
        row += 1


def apply_watermark_to_pages(doc: "fitz.Document", config: WatermarkConfig, font_ctx,
                              page_indices: List[int]) -> None:
    for idx in page_indices:
        if 0 <= idx < doc.page_count:
            page = doc[idx]
            with upright_page(page) as pl:
                if config.layout == "tiled":
                    _draw_tiled_watermark(page, config, font_ctx, pl)
                else:
                    rect = pl.visible
                    _draw_watermark_item(page, config, font_ctx, rect.width / 2, rect.height / 2, pl)


def apply_watermark_to_document(doc: "fitz.Document", config: WatermarkConfig, font_ctx,
                                 current_index: int = 0) -> None:
    """Kapsam seçimine göre (aktif sayfa / aralık / tüm belge) filigranı
    uygular. `doc` zaten bir çalışma kopyası olmalıdır (kalıcı belge
    üzerinde doğrudan çağrılmaz)."""
    pages = config.pages_for(doc.page_count, current_index)
    apply_watermark_to_pages(doc, config, font_ctx, pages)


# ---------------------------------------------------------------------------
# Düzleştirme (işaret / yorum / form alanlarını sayfa içeriğine gömme)
# ---------------------------------------------------------------------------
def _bake_fallback(doc: "fitz.Document", dpi: int = 200) -> int:
    """`Document.bake` yoksa: açıklama/alan içeren sayfaları görüntüsüyle (görünüm korunur) değiştirir. Sayı döner."""
    n = 0
    for i in range(doc.page_count):
        page = doc[i]
        if not (list(page.annots() or []) or list(page.widgets() or [])):
            continue
        r = page.rect
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        doc.insert_page(i, width=r.width, height=r.height)
        doc[i].insert_image(doc[i].rect, pixmap=pix)
        doc.delete_page(i + 1)
        n += 1
    return n


def flatten_pdf(data: bytes, out_path: str, as_images: bool = False, dpi: int = 200, jpeg_quality: int = 85,
                security=None, compress: Optional[str] = None, progress=None, cancelled=None) -> dict:
    """PDF baytlarındaki açıklamaları (yorum, vurgu, not…) ve form alanlarını sayfa içeriğine gömer (artık nesne değil,
    yalnız görünüm kalır); `as_images=True` ise her sayfayı `dpi`'de resme çevirir (metin kopyalanamaz/aranamaz).
    Uygulamanın kendi işaretleri `_annotated_copy` ile zaten içeriğe işlenmiş olarak gelir. Çıktı geçici dosya +
    `os.replace` ile yazılır; iptalde `convert.Cancelled` fırlar ve dosya kalmaz. Özet sözlüğü döner."""
    from convert import Cancelled
    import docsec

    def check():
        if cancelled is not None and cancelled():
            raise Cancelled()

    info = {"pages": 0, "annots": 0, "widgets": 0, "images": bool(as_images)}
    doc = fitz.open("pdf", data)
    out = None
    tmp = out_path + ".part"
    try:
        info["pages"] = doc.page_count
        for page in doc:
            info["annots"] += len(list(page.annots() or []))
            info["widgets"] += len(list(page.widgets() or []))
        check()
        if hasattr(doc, "bake"):
            doc.bake(annots=True, widgets=True)
        else:
            _bake_fallback(doc)
        if progress:
            progress(1, doc.page_count + 1)
        result = doc
        if as_images:
            out = fitz.open()
            n = doc.page_count
            for i in range(n):
                check()
                page = doc[i]
                pix = page.get_pixmap(dpi=int(dpi), alpha=False)
                np_ = out.new_page(width=page.rect.width, height=page.rect.height)
                np_.insert_image(np_.rect, stream=pix.tobytes("jpeg", jpg_quality=int(jpeg_quality)))
                if progress:
                    progress(i + 2, n + 1)
            out.set_metadata(doc.metadata or {})
            try:
                out.set_toc(doc.get_toc())
            except Exception:
                pass
            result = out
        kwargs = docsec.apply_compression(result, compress)
        kwargs.update(docsec.save_kwargs(security))
        check()
        result.save(tmp, **kwargs)
        check()
        os.replace(tmp, out_path)
        if progress:
            progress(info["pages"] + 1, info["pages"] + 1)
    except BaseException:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise
    finally:
        if out is not None:
            out.close()
        doc.close()
    return info


# ---------------------------------------------------------------------------
# JSON proje kaydı
# ---------------------------------------------------------------------------
def save_project_json(path: str, session) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(session.to_project_dict(), f, ensure_ascii=False, indent=2)


def load_project_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

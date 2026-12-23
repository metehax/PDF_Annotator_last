"""
views.py
========
Çizim yüzeyleri: ana PDF görünümü (PDFView) ve karşılaştırma modu
panelleri (ComparePane).

Sorumluluklar:
    * Fare olaylarını aktif araca (ToolState.tool) göre yönetmek: çizim,
      seçim/taşıma, sağ-tık menüsü.
    * Serbest çizimde (ink) Catmull-Rom -> kübik Bézier yumuşatmasını HEM
      canlı önizlemede HEM son nesnede uygulamak (models.py'deki aynı
      fonksiyonu kullanarak ekran ve PDF çıktısı birebir örtüşsün).
    * Seçili, yeniden boyutlandırılabilir bir işaret (şekil/metin/resim)
      için gizmo.SelectionGizmo'yu konumlandırmak ve resizeRequested
      sinyalini yaymak.
    * Sayfa render'ını PDFDocument'in LRU önbelleği + asenkron render
      görevi (QThreadPool) üzerinden, önbellekte hazır bir pixmap yoksa
      geçici bir yer tutucuyla göstermek — sonuç geldiğinde sinyalle
      ana iş parçacığında güncellemek.
    * Karşılaştırma modunda her biri tam işlevli bir PDFView olan iki panel.
"""

from __future__ import annotations

import bisect
import math
import time
from typing import Callable, Dict, List, Optional

import pymupdf as fitz
from PySide6.QtCore import (
    QAbstractAnimation, QEasingCurve, QEvent, QPoint, QPointF, QRectF, QSizeF, Qt, QThreadPool, QTimer,
    QVariantAnimation, Signal,
)
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGraphicsEllipseItem, QGraphicsItem, QGraphicsPathItem, QGraphicsPixmapItem,
    QGraphicsRectItem, QGraphicsScene, QGraphicsTextItem, QGraphicsView, QHBoxLayout, QLabel, QPushButton,
    QSizePolicy, QStyle, QVBoxLayout,
)

import lightmodes
from gizmo import SelectionGizmo
from models import (
    Annotation, arrow_wing_points, BlurAnnotation, catmull_rom_to_beziers, HighlightAnnotation, ImageAnnotation,
    DASHES, InkAnnotation, LineAnnotation, LinkAnnotation, MeasureAnnotation, NoteAnnotation, RedactionAnnotation, RedactItem,
    ShapeAnnotation,
    TextAnnotation, ToolState, _MarkItem,
)
from textsel import flow_rects, link_text, nearest_word
from ui.icons import icon


# ---------------------------------------------------------------------------
# Ana çizim yüzeyi — sürekli kaydırmalı çok sayfalı görünüm
# ---------------------------------------------------------------------------
PAGE_GAP = 16.0                # sayfalar arası boşluk (pt)
SPREAD_GAP = 3.0               # iki sayfalı görünümde yan yana sayfaların arası (pt)
DOC_MARGIN = 24.0              # belge çevresindeki boşluk (pt)
DOC_TAIL = 56.0                # son sayfanın altındaki ek pay: özellik çubuğu sayfanın sonunu örtmesin (pt)
ZOOM_MIN, ZOOM_MAX = 0.1, 8.0
MAX_RENDER_PIXELS = 40_000_000  # tek sayfa render'ı için piksel üst sınırı
KEEP_NEIGHBOURS = 2            # görünür alanın dışında render'ı tutulan sayfa


class PageItem(QGraphicsItem):
    """Tek bir sayfanın "kâğıdı": gölge + zemin rengi + render edilmiş
    görüntü. İşaretler, arama vurguları ve düzenleme kutuları bu öğenin
    çocuklarıdır; böylece koordinatları doğrudan sayfa (PDF pt) birimidir."""

    SHADOW = 5.0

    def __init__(self, index: int, w: float, h: float):
        super().__init__()
        self.index = index
        self.w, self.h = w, h
        self.paper = QColor("#ffffff")
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.bg = QGraphicsPixmapItem(self)
        self.bg.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.bg.setShapeMode(QGraphicsPixmapItem.ShapeMode.BoundingRectShape)
        self.bg.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.bg.setZValue(-1000)
        self.render_key = None        # (sayfa_rev, invert, ölçek) — ekrandaki
        self.pending_key = None       # yolda olan render isteği
        self.ann_items: List[QGraphicsItem] = []
        self.search_items: List[QGraphicsItem] = []
        self.edit_items: List[QGraphicsItem] = []
        self.form_items: List[QGraphicsItem] = []
        self.mark_items: List[QGraphicsItem] = []       # sesli okumada okunan cümle

    def page_rect(self) -> QRectF:
        return QRectF(0, 0, self.w, self.h)

    def boundingRect(self) -> QRectF:
        s = self.SHADOW
        return QRectF(-s, -s, self.w + 2 * s, self.h + 2 * s)

    def paint(self, painter, option, widget=None):
        r = self.page_rect()
        painter.setPen(Qt.PenStyle.NoPen)
        # yumuşak gölge: birkaç saydam katman
        for i, alpha in ((3.0, 10), (2.0, 16), (1.0, 26)):
            painter.setBrush(QColor(0, 0, 0, alpha))
            painter.drawRoundedRect(r.adjusted(-i, -i + 1.2, i, i + 1.2), 2 + i, 2 + i)
        painter.setBrush(self.paper)
        painter.drawRect(r)

    def set_pixmap(self, pm: QPixmap, key) -> None:
        self.bg.setPixmap(pm)
        if pm.width():
            self.bg.setScale(self.w / pm.width())
        self.render_key = key

    def drop_pixmap(self) -> None:
        if self.render_key is not None:
            self.bg.setPixmap(QPixmap())
        self.render_key = None
        self.pending_key = None


class _InlineTextEditor(QGraphicsTextItem):
    """Sayfa üzerinde doğrudan yazma kutusu. `ann` düzenlenen TASLAKTIR; belgedeki işaret,
    düzenleme bitince MainWindow tarafından (geri alınabilir komutla) değiştirilir."""

    def __init__(self, ann: TextAnnotation, page: "PageItem"):
        super().__init__(page)
        self.ann = ann
        self.setZValue(950)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
        self.setPlainText(ann.text)
        self.restyle()

    def restyle(self) -> None:
        a = self.ann
        k = a.size / a.FONT_PX
        self.setScale(k)
        self.setPos(a.rect.topLeft())
        self.setFont(a.qfont())
        self.setDefaultTextColor(a.color)
        doc = self.document()
        doc.setDocumentMargin(a.pad / k)
        opt = doc.defaultTextOption()
        opt.setAlignment({"center": Qt.AlignmentFlag.AlignHCenter,
                          "right": Qt.AlignmentFlag.AlignRight}.get(a.align, Qt.AlignmentFlag.AlignLeft))
        doc.setDefaultTextOption(opt)
        doc.documentLayout().setProperty("cursorWidth", max(1, int(round(1.0 / k))))
        self.setTextWidth(-1 if a.auto_width else a.rect.width() / k)
        if a.auto_width and a.align != "left":
            self.setTextWidth(max(1.0, doc.idealWidth()))     # hizalama için genişlik gerekir
        self.update()

    def paint(self, painter, option, widget=None):
        painter.save()
        k = self.scale() or 1.0
        r = self.boundingRect()
        painter.setPen(Qt.PenStyle.NoPen)
        if self.ann.bg is not None:
            painter.setBrush(self.ann.bg)
            painter.drawRect(r)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#0e8a7e"), 0.8 / k))
        painter.drawRect(r)
        painter.restore()
        option.state &= ~(QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_HasFocus)
        super().paint(painter, option, widget)


class PDFView(QGraphicsView):
    annotationCreated = Signal(object)             # Annotation
    textRequested = Signal(QPointF)                 # metin kutusu istendi
    numberRequested = Signal(QPointF)
    editTextRequested = Signal(QPointF)             # 'Metin Düzenle' aracıyla tıklandı
    cropRequested = Signal(QRectF)
    textRectRequested = Signal(QRectF)               # Metin Seç aracı: sürüklenen alan
    imagePlaceRequested = Signal(QRectF)            # resim aracıyla çizilen kutu
    itemsMoved = Signal()
    resizeRequested = Signal(object, QRectF, QRectF)  # ann, eski_rect, yeni_rect
    contextMenuRequested = Signal(object, object)
    selectionAnnotationChanged = Signal(object)      # seçili Annotation | None
    currentPageChanged = Signal(int)                 # kaydırma / tıklama ile
    hoveredPageChanged = Signal(int)                 # imlecin üstünde olduğu sayfa (-1: yok)
    stampRequested = Signal(QPointF)                 # damga aracıyla tıklandı
    signRequested = Signal(QPointF)                  # imza aracıyla tıklandı
    noteRequested = Signal(QPointF)                  # not aracıyla tıklandı
    noteEditRequested = Signal(object)               # bir nota çift tıklandı (NoteAnnotation)
    zoomChanged = Signal(float)
    pressed = Signal()                               # fareye basıldı (araç çalışmadan ÖNCE)
    textEditRequested = Signal(object)               # mevcut metin kutusu düzenlenmek istendi
    textEditFinished = Signal(object, int, object, object)  # oturum, sayfa, taslak, özgün | None
    formFieldClicked = Signal(int, QPointF)          # Seç aracıyla bir form alanına tıklandı
    formFieldRequested = Signal(int, QRectF)         # Form Alanı aracıyla kutu çizildi
    formFieldEditRequested = Signal(int, QPointF)    # Form Alanı aracıyla mevcut alana tıklandı
    linkClicked = Signal(int, object)                # sayfa, bağlantı (PyMuPDF sözlüğü ya da LinkAnnotation)
    linkMenuRequested = Signal(int, object, object)  # sayfa, bağlantı, ekran konumu
    calibrateRequested = Signal(float)               # ölçek ayarı için çizilen uzunluk (pt)
    linkRequested = Signal(QRectF)                   # bağlantı aracıyla kutu çizildi
    readKey = Signal(str)                            # okuma modunda: "next" | "prev" (Boşluk / Shift+Boşluk)

    # Tüm konum sinyalleri (textRequested, numberRequested, …) SAYFA
    # koordinatlarıyla yayılır; hangi sayfa olduğu `current_page`'dir ve
    # sinyalden hemen önce currentPageChanged ile bildirilir.

    def __init__(self, state: ToolState, threadpool: Optional[QThreadPool] = None):
        super().__init__()
        self.state = state
        self.threadpool = threadpool or QThreadPool.globalInstance()
        self.scene_obj = QGraphicsScene(self)
        self.scene_obj.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
        self.setScene(self.scene_obj)
        self.setRenderHints(QPainter.RenderHint.Antialiasing |
                            QPainter.RenderHint.SmoothPixmapTransform)
        self.setOptimizationFlag(QGraphicsView.OptimizationFlag.DontAdjustForAntialiasing, True)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.SmartViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setBackgroundBrush(QColor("#2b2d31"))
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu)

        self.item_ann_map: Dict[QGraphicsItem, Annotation] = {}
        self.ann_item_map: Dict[int, QGraphicsItem] = {}
        self.item_page_map: Dict[QGraphicsItem, int] = {}
        self._text_edit = None            # (düzenleyici, oturum, sayfa, özgün işaret | None)
        self._sel_guard = False

        self._session = None
        self._invert = ""                 # okuma ışığı (lightmodes anahtarı; "" = beyaz kâğıt)
        self._pages: List[PageItem] = []
        self._tops: List[float] = []      # satırların üst kenarı (tek sütunda satır = sayfa)
        self._rows: List[List[int]] = []  # her satırdaki sayfalar (iki sayfalı görünümde 1–2 sayfa)
        self._row_of: List[int] = []
        self._columns, self._cover, self._paged = 1, False, False
        self._turned_at = 0.0
        self.reading = False              # okuma modu: Boşluk sayfayı ilerletir, düzenleme ipuçları gizli
        self._layout_sig = None
        self._current = 0
        self._hover_idx = -1
        # (sayfa, x, y) -> bu noktada form alanı var mı; MainWindow atar
        self.form_hit: Optional[Callable[[int, float, float], bool]] = None
        self._form_rects: Dict[int, list] = {}
        self._form_cursor = False
        self._poly: list = []                    # alan ölçümü: tıklanan köşeler
        self._link_press = None                  # basılan bağlantı: (sayfa, bağlantı, konum)
        self._hl_words = None                    # sürüklemede izlenen kelimeler (None: henüz bakılmadı)
        self._hl_free = False
        self.text_drag = None                    # Metin seç: yazının üzerinden sürükleme (başlangıç, bitiş)
        self.setMouseTracking(True)
        self._programmatic_scroll = False
        self._zoom = 1.0
        self._gizmo_target: Optional[Annotation] = None
        self._search_state = ({}, None)

        self.gizmo = SelectionGizmo()
        self.scene_obj.addItem(self.gizmo)
        self.gizmo.hide()
        self.gizmo.resizeFinished.connect(self._on_gizmo_resize)
        self.scene_obj.selectionChanged.connect(self._on_selection_changed)

        self._panning = False
        self._space_down = False
        self._pan_last = QPointF()
        self._drawing = False
        self._active_page: Optional[PageItem] = None
        self._start = QPointF()
        self._temp_item = None
        self._ink_points: list = []
        self._hl_fixed_y = None
        self._line_end = QPointF()

        # Render'lar kaydırma/zoom durulunca istenir (her pikselde değil)
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.timeout.connect(self._update_visible_renders)
        self.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        self.horizontalScrollBar().valueChanged.connect(lambda _v: self._schedule_render())

        # Yumuşak kaydırma ve zoom animasyonları
        self._scroll_anim = QVariantAnimation(self)
        self._scroll_anim.setDuration(170)
        self._scroll_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._scroll_anim.valueChanged.connect(
            lambda v: self.verticalScrollBar().setValue(int(round(v))))
        self._zoom_anim = QVariantAnimation(self)
        self._zoom_anim.setDuration(150)
        self._zoom_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._zoom_anim.valueChanged.connect(self._on_zoom_anim)
        self._zoom_anchor = QPointF()
        self._zoom_target = 1.0

        # PySide6, QThreadPool'a verilen bir QRunnable'ın Python nesnesini
        # canlı tutmayı garanti etmez; bitene kadar burada referans tutuyoruz.
        self._pending_render_tasks: list = []

    # =====================================================================
    # Belge / sayfa yerleşimi
    # =====================================================================
    @property
    def current_page(self) -> int:
        return self._current

    @property
    def _page_index(self) -> Optional[int]:      # eski API uyumluluğu
        return self._current if self._session is not None else None

    def _ensure_document(self, session, invert) -> bool:
        """Belge veya sayfa yerleşimi değiştiyse sahneyi yeniden kurar.
        Yeniden kurulduysa True döner."""
        invert = lightmodes.normalize(invert)
        if invert != self._invert:
            self._invert = invert
            _MarkItem.multiply = not (invert and lightmodes.is_dark(invert))
            for p in self._pages:
                p.paper = QColor(lightmodes.mode(invert).paper)
                p.update()
            self.drop_renders()
        sig = None if session is None else (id(session), session.pdf.layout_rev,
                                             session.pdf.page_count)
        if session is self._session and sig == self._layout_sig:
            return False
        self._rebuild(session)
        self._layout_sig = sig
        return True

    def _rebuild(self, session) -> None:
        self.cancel_polygon()
        self.finish_text_edit()
        scene = self.scene_obj
        # scene.clear() seçili öğeleri silerken selectionChanged tetikler;
        # henüz değiştirilmemiş (C++ tarafında silinmiş) gizmo'ya erişilmesin.
        scene.blockSignals(True)
        scene.clear()
        scene.blockSignals(False)
        self.item_ann_map.clear()
        self.ann_item_map.clear()
        self.item_page_map.clear()
        self._pages = []
        self._tops, self._rows, self._row_of = [], [], []
        self._temp_item = None
        self._drawing = False

        self.gizmo = SelectionGizmo()
        scene.addItem(self.gizmo)
        self.gizmo.hide()
        self.gizmo.resizeFinished.connect(self._on_gizmo_resize)
        self._gizmo_target = None

        self._session = session
        if session is None:
            self._current = 0
            scene.setSceneRect(QRectF(0, 0, 1, 1))
            return

        n = session.pdf.page_count
        sizes = [session.pdf.page_size(i) for i in range(n)]
        for i, (w, h) in enumerate(sizes):
            p = PageItem(i, w, h)
            p.paper = QColor(lightmodes.mode(self._invert).paper)
            scene.addItem(p)
            self._pages.append(p)
        self._current = max(0, min(self._current, n - 1))
        self._place_pages()
        for i in range(n):
            self._populate_annotations(i)
        self._apply_search_state(center=False)
        self._draw_edit_boxes()
        self._apply_form_overlay()
        self._schedule_render(0)

    # -- sayfa düzeni: tek sütun / iki sayfa (kitap) / sayfa sayfa -----------------
    def page_layout(self):
        return self._columns, self._cover, self._paged

    def set_page_layout(self, columns: int = 1, cover: bool = False, paged: bool = False) -> None:
        """columns: yan yana sayfa sayısı (1–2); cover: ilk sayfa kapak (tek başına, sağda);
        paged: sürekli kaydırma yerine her seferinde yalnız geçerli sayfa/çift görünür."""
        new = (2 if columns == 2 else 1, bool(cover), bool(paged))
        if new == self.page_layout():
            return
        self._columns, self._cover, self._paged = new
        if self._pages:
            self.scene_obj.clearSelection()
            self._place_pages()
            self.scroll_to_page(self._current)

    def _place_pages(self) -> None:
        n = len(self._pages)
        if self._columns == 1:
            rows = [[i] for i in range(n)]
        else:
            start = 1 if self._cover and n > 1 else 0
            rows = ([[0]] if start else []) + [list(range(i, min(i + 2, n))) for i in range(start, n, 2)]
        self._rows, self._tops = rows, []
        self._row_of = [r for r, row in enumerate(rows) for _ in row]
        y, left, right = DOC_MARGIN, 0.0, 0.0
        for r, row in enumerate(rows):
            pages = [self._pages[i] for i in row]
            if self._columns == 1:
                pages[0].setPos(-pages[0].w / 2, y)
            else:
                alone_right = len(row) == 1 and self._cover and r == 0       # kapak sağ sayfadadır
                first = pages[0]
                first.setPos(SPREAD_GAP / 2 if alone_right else -first.w - SPREAD_GAP / 2, y)
                if len(pages) > 1:
                    pages[1].setPos(SPREAD_GAP / 2, y)
            self._tops.append(y)
            left = min(left, *(p.x() for p in pages))
            right = max(right, *(p.x() + p.w for p in pages))
            y += max(p.h for p in pages) + PAGE_GAP
        bottom = y - PAGE_GAP + DOC_MARGIN + DOC_TAIL
        self._doc_rect = QRectF(left - DOC_MARGIN, 0, right - left + 2 * DOC_MARGIN, bottom)
        self._show_row(self._row_of[self._current] if self._row_of else 0)

    def _row_rect(self, row: int) -> QRectF:
        """Satırın kapladığı alan; iki sayfalı düzende yalnız kalan sayfa da çift genişliğinde sayılır."""
        r = QRectF()
        for i in self._rows[row]:
            r = r.united(self.page_rect_in_scene(i))
        if self._columns == 2:
            half = max(abs(r.left()), abs(r.right()))
            r.setLeft(-half)
            r.setRight(half)
        return r

    def _show_row(self, row: int) -> None:
        """Sayfa sayfa görünümde yalnız bir satırı gösterir; sürekli görünümde hepsini."""
        for p in self._pages:
            on = not self._paged or self._row_of[p.index] == row
            if p.isVisible() != on:
                p.setVisible(on)
        rect = self._doc_rect
        if self._paged and self._rows:
            m = DOC_MARGIN / 2
            rect = self._row_rect(row).adjusted(-m, -m, m, m)
        if self.scene_obj.sceneRect() != rect:
            self.scene_obj.setSceneRect(rect)

    def step_target(self, step: int) -> int:
        """Bir ileri/geri gidince gösterilecek sayfa (iki sayfalı düzende çift çift)."""
        if not self._rows:
            return 0
        row = max(0, min(self._row_of[self._current] + step, len(self._rows) - 1))
        return self._rows[row][0]

    def turn(self, step: int) -> bool:
        """Sayfa sayfa görünümde sayfayı çevirir; uçtaysa False."""
        target = self.step_target(step)
        if not self._pages or self._row_of[target] == self._row_of[self._current]:
            return False
        self.scroll_to_page(target, emit=True)
        if step < 0:                                  # geri dönünce önceki sayfanın sonu görünsün
            self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
        return True

    def position_frac(self) -> float:
        """Geçerli sayfanın ne kadarının görünümün üstünde kaldığı (0–1): "kaldığı yer" için."""
        if not self._pages:
            return 0.0
        r = self.page_rect_in_scene(self._current)
        top = self.mapToScene(QPoint(0, 0)).y()
        return max(0.0, min(1.0, (top - r.top()) / max(1.0, r.height())))

    def scroll_to_frac(self, index: int, frac: float) -> None:
        self.scroll_to_page(index)
        if frac > 0.01 and 0 <= index < len(self._pages):
            r = self.page_rect_in_scene(index)
            y = self.mapFromScene(QPointF(0, r.top() + frac * r.height())).y()
            self._programmatic_scroll = True
            try:
                self.verticalScrollBar().setValue(self.verticalScrollBar().value() + y)
            finally:
                self._programmatic_scroll = False

    def drop_renders(self) -> None:
        """Sayfa görüntülerini atar (renk kipi değişti); yenileri hemen istenir."""
        for p in self._pages:
            p.drop_pixmap()
        self._schedule_render(0)

    def set_marks(self, page: int, rects) -> None:
        """Sesli okunan cümlenin arkasını boyar; `rects` boşsa temizler."""
        for p in self._pages:
            for it in p.mark_items:
                if it.scene() is not None:
                    self.scene_obj.removeItem(it)
            p.mark_items = []
        if not (0 <= page < len(self._pages)):
            return
        c = QColor("#4fc7b8")
        c.setAlphaF(0.32)
        path = QPainterPath()
        for r in rects:
            path.addRoundedRect(QRectF(r).adjusted(-1.5, -1, 1.5, 1), 2.5, 2.5)
        item = QGraphicsPathItem(path.simplified(), self._pages[page])
        item.setPen(QPen(Qt.PenStyle.NoPen))
        item.setBrush(QBrush(c))
        item.setZValue(20)
        item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self._pages[page].mark_items.append(item)

    def show_page(self, session, index: Optional[int], invert=False,
                  scroll: bool = True) -> None:
        """Belgeyi (gerekirse) kurar ve `index` sayfasına gider."""
        if session is not self._session:
            self._current = index or 0
        self._ensure_document(session, invert)
        if session is None or not self._pages:
            return
        index = max(0, min(index or 0, len(self._pages) - 1))
        changed = index != self._current
        self._current = index
        if scroll:
            self.scroll_to_page(index)
        if changed:
            self._draw_edit_boxes()

    # eski API: goto_page / sekme değişimi vb.
    def render_page(self, session, page_index: Optional[int], invert: bool = False) -> None:
        self.show_page(session, page_index, invert)

    def refresh_page(self, index: int) -> None:
        """Bir sayfanın işaretlerini (ve gerekirse görüntüsünü) tazeler;
        kaydırma konumuna dokunmaz."""
        if self._session is None:
            return
        if self._ensure_document(self._session, self._invert):
            return
        if not (0 <= index < len(self._pages)):
            return
        self._populate_annotations(index)
        self._draw_edit_boxes()
        self._schedule_render(0)

    def refresh_current_page(self) -> None:
        self.refresh_page(self._current)

    def set_invert(self, invert) -> None:
        self._ensure_document(self._session, invert)

    def set_canvas_color(self, color: QColor) -> None:
        self.setBackgroundBrush(color)
        # viewport kenar boşlukları (üstteki araç kapsülü alanı) da aynı renkte olsun
        pal = self.palette()
        pal.setColor(self.backgroundRole(), color)
        self.setPalette(pal)
        self.setAutoFillBackground(True)

    def page_rect_in_scene(self, index: int) -> QRectF:
        p = self._pages[index]
        return QRectF(p.pos(), QSizeF(p.w, p.h))

    def _row_at_y(self, y: float) -> int:
        if self._paged and self._row_of:
            return self._row_of[self._current]
        i = bisect.bisect_right(self._tops, y) - 1
        return max(0, min(i, len(self._tops) - 1))

    def _page_index_at_y(self, y: float) -> int:
        """Bu yükseklikteki satırın sayfası; satırda iki sayfa varsa geçerli olan, değilse soldaki."""
        if not self._rows:
            return 0
        row = self._rows[self._row_at_y(y)]
        return self._current if self._current in row else row[0]

    def _page_at(self, scene_pt: QPointF) -> Optional[PageItem]:
        if not self._pages:
            return None
        for i in self._rows[self._row_at_y(scene_pt.y())]:
            if self.page_rect_in_scene(i).contains(scene_pt):
                return self._pages[i]
        return None

    def _set_current(self, index: int, emit: bool = True) -> None:
        if index == self._current:
            return
        self._current = index
        self._draw_edit_boxes()
        if emit:
            self.currentPageChanged.emit(index)

    def _on_scrolled(self, _v=None) -> None:
        self._schedule_render()
        if not self._pages or self._drawing or self._programmatic_scroll or self._paged:
            return
        vr = self.viewport().rect()
        probe = self.mapToScene(QPoint(vr.center().x(), int(vr.height() * 0.4)))
        idx = self._page_index_at_y(probe.y())
        vbar = self.verticalScrollBar()
        if vbar.value() >= vbar.maximum() and vbar.maximum() > 0:
            # en altta: görünür alana tepesi girmiş son sayfa
            bottom = self.mapToScene(vr.bottomLeft()).y()
            idx = self._page_index_at_y(bottom)
        self._set_current(idx)

    def scroll_to_page(self, index: int, emit: bool = False) -> None:
        if not (0 <= index < len(self._pages)):
            return
        self._scroll_anim.stop()
        if self._paged:
            if self._row_of[index] != self._row_of[self._current]:
                self.scene_obj.clearSelection()
            self._show_row(self._row_of[index])
        r = self.page_rect_in_scene(index)
        row = self._row_rect(self._row_of[index])
        vr = self.viewport().rect()
        vbar, hbar = self.verticalScrollBar(), self.horizontalScrollBar()
        top_in_view = self.mapFromScene(r.topLeft()).y()
        # Sinyaller susturulmaz (QGraphicsView kaymayı bu sinyalle uygular);
        # bunun yerine sayfa algılaması geçici olarak kapatılır.
        self._programmatic_scroll = True
        try:
            vbar.setValue(vbar.value() + top_in_view - 12)
        finally:
            self._programmatic_scroll = False
        if row.width() * self._zoom <= vr.width():
            centre_x = self.mapFromScene(QPointF(0, r.top())).x()
            hbar.setValue(hbar.value() + centre_x - vr.width() // 2)
        if emit:
            self._set_current(index)
        else:
            self._current = index
        self._schedule_render(0)

    # =====================================================================
    # Render (görünür sayfalar, zoom'a göre çözünürlük, asenkron)
    # =====================================================================
    def _schedule_render(self, delay: int = 70) -> None:
        if self._session is None:
            return
        self._render_timer.start(delay)

    def _target_scale(self) -> float:
        s = self._zoom * self.devicePixelRatioF()
        # 2^(k/4) adımlarına yuvarla: küçük zoom değişimlerinde yeniden render yok
        q = 2 ** (math.ceil(math.log2(max(s, 0.25)) * 4) / 4)
        return min(q, 10.0)

    def _visible_range(self):
        vis = self.mapToScene(self.viewport().rect()).boundingRect()
        return self._rows[self._row_at_y(vis.top())][0], self._rows[self._row_at_y(vis.bottom())][-1]

    def _update_visible_renders(self) -> None:
        if self._session is None or not self._pages:
            return
        first, last = self._visible_range()
        n = len(self._pages)
        target = self._target_scale()
        order = [self._current] + [i for i in range(first, last + 1) if i != self._current]
        order += [i for i in (last + 1, last + 2, first - 1, *((first - 2,) if self._columns == 2 else ()))
                  if 0 <= i < n]
        for i in order:
            if 0 <= i < n:
                self._ensure_rendered(self._pages[i], target)
        lo, hi = first - KEEP_NEIGHBOURS, last + KEEP_NEIGHBOURS
        for p in self._pages:
            if (p.index < lo or p.index > hi) and p.render_key is not None:
                p.drop_pixmap()

    def _ensure_rendered(self, p: PageItem, target: float) -> None:
        pdf = self._session.pdf
        cap = math.sqrt(MAX_RENDER_PIXELS / max(1.0, p.w * p.h))
        scale = min(target, cap)
        key = (pdf.page_rev(p.index), self._invert, round(scale, 4))
        if p.render_key == key or p.pending_key == key:
            return
        p.pending_key = key
        session = self._session
        task = pdf.make_render_task(p.index, self._invert, scale)
        self._pending_render_tasks.append(task)

        def _cleanup():
            if task in self._pending_render_tasks:
                self._pending_render_tasks.remove(task)

        def on_finished(idx, qimg, _p=p, _key=key, _session=session):
            _cleanup()
            if (self._session is _session and idx < len(self._pages)
                    and self._pages[idx] is _p and _p.pending_key == _key):
                _p.pending_key = None
                _p.set_pixmap(QPixmap.fromImage(qimg), _key)

        def on_failed(_idx, _msg, _p=p, _key=key):
            _cleanup()
            if _p.pending_key == _key:
                _p.pending_key = None

        task.signals.finished.connect(on_finished)
        task.signals.failed.connect(on_failed)
        self.threadpool.start(task)

    # =====================================================================
    # Yakınlaştırma
    # =====================================================================
    def zoom(self) -> float:
        return self._zoom

    def set_zoom(self, z: float, anchor: Optional[QPointF] = None) -> None:
        """Zoom'u değiştirir; `anchor` (viewport koordinatı) altındaki nokta
        yerinde kalır. Verilmezse görünümün ortası sabit tutulur."""
        z = max(ZOOM_MIN, min(ZOOM_MAX, z))
        if anchor is None:
            anchor = QPointF(self.viewport().rect().center())
        a = anchor.toPoint()
        scene_anchor = self.mapToScene(a)
        self._zoom = z
        self.setTransform(QTransform.fromScale(z, z))
        d = self.mapFromScene(scene_anchor) - a
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + d.x())
        self.verticalScrollBar().setValue(self.verticalScrollBar().value() + d.y())
        self.zoomChanged.emit(z)
        self._schedule_render(120)

    def animate_zoom(self, z: float, anchor: Optional[QPointF] = None) -> None:
        z = max(ZOOM_MIN, min(ZOOM_MAX, z))
        self._zoom_anchor = anchor if anchor is not None else QPointF(self.viewport().rect().center())
        self._zoom_target = z
        self._zoom_anim.stop()
        self._zoom_anim.setStartValue(float(self._zoom))
        self._zoom_anim.setEndValue(float(z))
        self._zoom_anim.start()

    def _on_zoom_anim(self, v) -> None:
        self.set_zoom(float(v), self._zoom_anchor)

    def fit_width(self, index: Optional[int] = None) -> None:
        if not self._pages:
            return
        p = self._pages[self._current if index is None else index]
        if self._paged or self._columns == 2:
            widest = self._row_rect(self._row_of[p.index]).width()
        else:
            widest = max(pg.w for pg in self._pages)
        if p.w > 0:
            # kenar boşlukları dahil sahne genişliği görünüme sığsın (yatay çubuk çıkmasın)
            z = (self.viewport().width() - 24) / (max(p.w, widest) + 2 * DOC_MARGIN)
            self.set_zoom(z)
            self.scroll_to_page(p.index)

    def fit_page(self, index: Optional[int] = None) -> None:
        if not self._pages:
            return
        p = self._pages[self._current if index is None else index]
        vr = self.viewport().rect()
        r = self._row_rect(self._row_of[p.index])
        if p.w > 0 and p.h > 0:
            self.set_zoom(min((vr.width() - 32) / r.width(), (vr.height() - 32) / r.height()))
            self.scroll_to_page(p.index)

    # =====================================================================
    # İşaret <-> Qt öğesi eşlemesi
    # =====================================================================
    def _populate_annotations(self, index: int) -> None:
        p = self._pages[index]
        # Öğeler yeniden kurulurken seçim korunur (yoksa biçim çubuğu her değişiklikte kapanırdı)
        selected = {id(self.item_ann_map[g]) for g in p.ann_items
                    if g in self.item_ann_map and g.isSelected()}
        self._sel_guard = True
        try:
            self._rebuild_ann_items(p)
            for gitem in p.ann_items:
                if id(self.item_ann_map[gitem]) in selected:
                    gitem.setSelected(True)
        finally:
            self._sel_guard = False
        if selected:
            self._on_selection_changed()

    def _rebuild_ann_items(self, p: PageItem) -> None:
        for gitem in p.ann_items:
            ann = self.item_ann_map.pop(gitem, None)
            if ann is not None and self.ann_item_map.get(id(ann)) is gitem:
                self.ann_item_map.pop(id(ann), None)
            self.item_page_map.pop(gitem, None)
            if gitem.scene() is not None:
                self.scene_obj.removeItem(gitem)
        p.ann_items = []
        for ann in self._session.annotations.get(p.index, []):
            self._add_annotation_item(ann, p)

    def _add_annotation_item(self, ann: Annotation, page: Optional[PageItem] = None) -> QGraphicsItem:
        page = page or self._pages[self._current]
        gitem = ann.create_item()
        gitem.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable |
                       QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        gitem.setParentItem(page)
        gitem.setData(0, gitem.pos())      # taşıma, bu başlangıç konumuna göre ölçülür
        if self._text_edit is not None and self._text_edit[3] is ann:
            gitem.hide()                   # şu an yerinde düzenleniyor
        page.ann_items.append(gitem)
        self.item_ann_map[gitem] = ann
        self.ann_item_map[id(ann)] = gitem
        self.item_page_map[gitem] = page.index
        return gitem

    def page_of_item(self, gitem) -> Optional[int]:
        return self.item_page_map.get(gitem)

    def page_of_annotation(self, ann) -> Optional[int]:
        gitem = self.ann_item_map.get(id(ann))
        return self.item_page_map.get(gitem) if gitem is not None else None

    def ann_at(self, view_pos) -> Optional[Annotation]:
        return self.item_ann_map.get(self._ann_item_under(view_pos))

    def _ann_item_under(self, view_pos) -> Optional[QGraphicsItem]:
        """Noktadaki en üstteki işaretin öğesi (seçim çerçevesi üstte olsa bile altındakini bulur)."""
        for gi in self.items(view_pos):
            while gi is not None and gi not in self.item_ann_map:
                gi = gi.parentItem()
            if gi is not None:
                return gi
        return None

    # =====================================================================
    # Sayfa üzerinde metin düzenleme
    # =====================================================================
    def text_draft(self) -> Optional[TextAnnotation]:
        return self._text_edit[0].ann if self._text_edit is not None else None

    def begin_text_edit(self, page_index: int, draft: TextAnnotation, original=None) -> None:
        self.finish_text_edit()
        self.scene_obj.clearSelection()
        ed = _InlineTextEditor(draft, self._pages[page_index])
        self._text_edit = (ed, self._session, page_index, original)
        gitem = self.ann_item_map.get(id(original)) if original is not None else None
        if gitem is not None:
            gitem.hide()
        self.setFocus()
        ed.setFocus()
        cur = ed.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        ed.setTextCursor(cur)

    def restyle_text_edit(self) -> None:
        if self._text_edit is not None:
            self._text_edit[0].restyle()

    def finish_text_edit(self) -> None:
        """Düzenlemeyi bitirir; yazılan metin korunur."""
        if self._text_edit is None:
            return
        ed, session, page, original = self._text_edit
        self._text_edit = None
        ed.ann.text = ed.toPlainText()
        gitem = self.ann_item_map.get(id(original)) if original is not None else None
        if gitem is not None:
            gitem.show()
        if ed.scene() is not None:
            self.scene_obj.removeItem(ed)
        self.textEditFinished.emit(session, page, ed.ann, original)

    def _on_editor(self, view_pos) -> bool:
        return self._text_edit is not None and self.itemAt(view_pos) is self._text_edit[0]

    def event(self, e):
        # Yazarken tek harfli araç kısayolları, Del, oklar vb. metne gitsin. Diğer Ctrl
        # kısayolları (Kaydet, Yazdır, sekme değiştir…) önce metni belgeye işler.
        if e.type() == QEvent.Type.ShortcutOverride and self._text_edit is not None:
            mods = e.modifiers()
            has_ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
            has_alt = bool(mods & Qt.KeyboardModifier.AltModifier)
            ctrl = has_ctrl or has_alt
            altgr = has_ctrl and has_alt and bool(e.text()) and e.text().isprintable()   # @ € # …
            text_keys = (Qt.Key.Key_A, Qt.Key.Key_C, Qt.Key.Key_V, Qt.Key.Key_X, Qt.Key.Key_Z, Qt.Key.Key_Y,
                         Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down,
                         Qt.Key.Key_Home, Qt.Key.Key_End, Qt.Key.Key_Backspace, Qt.Key.Key_Delete)
            if e.key() in (Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Shift, Qt.Key.Key_AltGr):
                return super().event(e)
            if e.key() != Qt.Key.Key_Escape and (not ctrl or altgr or e.key() in text_keys):
                e.accept()
                return True
            if ctrl:
                self.finish_text_edit()
        return super().event(e)

    def _on_selection_changed(self) -> None:
        if self._sel_guard:
            return
        items = [it for it in self.scene_obj.selectedItems() if it is not self.gizmo]
        sel_ann = self.item_ann_map.get(items[0]) if len(items) == 1 else None
        if sel_ann is not None and sel_ann.is_resizable():
            self.gizmo.setParentItem(items[0].parentItem())
            self.gizmo.set_aspect_lock_default(isinstance(sel_ann, ImageAnnotation))
            self.gizmo.set_rect(sel_ann.get_rect())
            self.gizmo.show()
            self._gizmo_target = sel_ann
        else:
            self.gizmo.hide()
            self._gizmo_target = None
        self.selectionAnnotationChanged.emit(sel_ann)

    def _on_gizmo_resize(self, old_rect: QRectF, new_rect: QRectF) -> None:
        if self._gizmo_target is not None:
            self.resizeRequested.emit(self._gizmo_target, old_rect, new_rect)

    # =====================================================================
    # 'Metin Düzenle' kutuları ve arama vurguları
    # =====================================================================
    def _draw_edit_boxes(self) -> None:
        """'Metin Düzenle' aracı açıkken GEÇERLİ sayfadaki taranmış
        satır/paragraf kutularını çizer (diğer sayfalardakileri siler)."""
        for p in self._pages:
            for it in p.edit_items:
                if it.scene() is not None:
                    self.scene_obj.removeItem(it)
            p.edit_items = []
        if self.state.tool != "edit" or self._session is None or not self._pages:
            return
        p = self._pages[self._current]
        entry = self._session.pdf.edit_cache.get((p.index, bool(self.state.edit_force_ocr)))
        if not entry:
            return
        key = "blocks" if self.state.edit_mode == "block" else "lines"
        pen = QPen(QColor("#0e8a7e"), 0.8, Qt.PenStyle.DashLine)
        for it in entry[key]:
            x0, y0, x1, y1 = it.rect
            box = QGraphicsRectItem(QRectF(x0, y0, x1 - x0, y1 - y0), p)
            box.setPen(pen)
            box.setBrush(QBrush(QColor(58, 160, 255, 28)))
            box.setZValue(40)
            box.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            p.edit_items.append(box)

    def set_form_overlay(self, rects_by_page: Dict[int, list]) -> None:
        """Form alanlarını açık mavi kutuyla vurgular (yalnızca ekranda)."""
        self._form_rects = rects_by_page or {}
        self._apply_form_overlay()

    def _apply_form_overlay(self) -> None:
        pen = QPen(QColor(58, 134, 255, 150), 0.8)
        brush = QBrush(QColor(58, 134, 255, 34))
        for p in self._pages:
            for it in p.form_items:
                if it.scene() is not None:
                    self.scene_obj.removeItem(it)
            p.form_items = []
            for r in self._form_rects.get(p.index, []):
                box = QGraphicsRectItem(QRectF(r), p)
                box.setPen(pen)
                box.setBrush(brush)
                box.setZValue(30)
                box.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                p.form_items.append(box)

    def _ann_item_at(self, view_pos) -> bool:
        return self._ann_item_under(view_pos) is not None

    def _form_at(self, page, pt) -> bool:
        return bool(self.form_hit and page is not None and self.form_hit(page.index, pt.x(), pt.y()))

    def set_all_search_highlights(self, results: Dict[int, list], active=None,
                                  center: bool = False) -> None:
        """results: sayfa -> [fitz.Rect]; active: (sayfa, sıra) ya da None."""
        self._search_state = (results or {}, active)
        self._apply_search_state(center)

    def set_search_highlights(self, rects: list, active_index: Optional[int] = None) -> None:
        """Eski API: yalnızca geçerli sayfanın vurguları."""
        active = (self._current, active_index) if active_index is not None else None
        self.set_all_search_highlights({self._current: rects} if rects else {}, active,
                                       center=active is not None)

    def _apply_search_state(self, center: bool) -> None:
        for p in self._pages:
            for it in p.search_items:
                if it.scene() is not None:
                    self.scene_obj.removeItem(it)
            p.search_items = []
        results, active = self._search_state
        active_item = None
        for page, rects in results.items():
            if not (0 <= page < len(self._pages)):
                continue
            p = self._pages[page]
            for i, r in enumerate(rects):
                is_active = active == (page, i)
                item = QGraphicsRectItem(QRectF(r.x0, r.y0, r.x1 - r.x0, r.y1 - r.y0), p)
                base = QColor("#ff9800") if is_active else QColor("#ffeb3b")
                fill = QColor(base)
                fill.setAlphaF(0.45)
                item.setBrush(QBrush(fill))
                item.setPen(QPen(base.darker(130), 1.5))
                item.setZValue(500)
                item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                p.search_items.append(item)
                if is_active:
                    active_item = item
        if center and active_item is not None:
            self.centerOn(active_item)
            self._on_scrolled()

    # =====================================================================
    # Fare / klavye etkileşimi
    # =====================================================================
    def _snap_band(self, page: PageItem, pt: QPointF, force_free: bool):
        y = pt.y()
        lines = self._session.pdf.text_lines(page.index) if self.state.snap and not force_free else []
        if lines:
            best, best_d = None, 6.0
            for r in lines:
                if r.y0 - best_d <= y <= r.y1 + best_d:
                    d = abs((r.y0 + r.y1) / 2 - y)
                    if d < best_d or best is None:
                        best, best_d = r, d
            if best is not None:
                return best.y0, best.y1
        half = self.state.hl_thickness / 2
        return y - half, y + half

    @property
    def page_lines(self) -> list:                   # eski API uyumluluğu
        if self._session is None or not self._pages:
            return []
        return self._session.pdf.text_lines(self._current)

    def _on_context_menu(self, pos):
        pt = self.mapToScene(pos)
        page = self._page_at(pt)
        if page is not None:
            self._set_current(page.index)
        item = self._ann_item_under(pos)
        link = self._link_at(page, self._local(page, pt)) if page is not None and item is None else None
        if link is not None:
            self.linkMenuRequested.emit(page.index, link, self.mapToGlobal(pos))
            return
        self.contextMenuRequested.emit(item, self.mapToGlobal(pos))

    # -- alan ölçümü (köşe köşe) ------------------------------------------------
    def _measure(self, pts, closed=False) -> MeasureAnnotation:
        st = self.state
        return MeasureAnnotation(pts, st.measure_color, st.measure_ratio, st.measure_unit, closed)

    def _poly_click(self, page, pt: QPointF) -> None:
        if self._poly and page.index != self._poly_page:
            self.cancel_polygon()
        near = 9 / max(0.05, self._zoom)
        if len(self._poly) > 2 and math.hypot(pt.x() - self._poly[0][0], pt.y() - self._poly[0][1]) < near:
            self.finish_polygon()
            return
        self._poly_page = page.index
        self._poly.append((pt.x(), pt.y()))
        self._poly_preview(pt)

    def _poly_preview(self, pt: QPointF) -> None:
        self._clear_temp()
        pts = self._poly + [(pt.x(), pt.y())]
        self._active_page = self._pages[self._poly_page]
        self._add_temp(self._measure(pts, len(pts) > 2).create_item())

    def finish_polygon(self) -> None:
        pts = [p for i, p in enumerate(self._poly) if i == 0 or math.dist(p, self._poly[i - 1]) > 0.5]
        page = self._poly_page if self._poly else -1
        self.cancel_polygon()
        if len(pts) > 2:
            self._set_current(page)
            self.annotationCreated.emit(self._measure(pts, True))

    def cancel_polygon(self) -> bool:
        """Yarım kalan alan çizimini bırakır; bir şey bırakıldıysa True."""
        had, self._poly = bool(self._poly), []
        if had:
            self._clear_temp()
        return had

    # -- bağlantılar ve metin işaretleri --------------------------------------
    def _link_at(self, page, pt: QPointF):
        if page is None or self._session is None:
            return None
        for d in self._session.pdf.links(page.index):
            if fitz.Rect(d["from"]).contains(fitz.Point(pt.x(), pt.y())):
                return d
        return None

    def _mark_rects(self, page: PageItem, a: QPointF, b: QPointF, free: bool) -> List[QRectF]:
        """Fosforlu kalemin izleyeceği kutular: yazının üzerinden geçiliyorsa a ile b arasındaki kelimeler
        (satır başına bir kutu), değilse sabit kalınlıkta yatay bant."""
        if self._hl_words is None:
            self._hl_words = [] if free or not self.state.snap else self._session.pdf.words(page.index)
            i = nearest_word(self._hl_words, a.x(), a.y(), 7.0)
            if i is None:                                  # yazıdan uzakta başlandı
                self._hl_words = []
        if self._hl_words:
            return flow_rects(self._hl_words, (a.x(), a.y()), (b.x(), b.y()))
        y0, y1 = self._hl_fixed_y
        x0, x1 = sorted((a.x(), b.x()))
        return [QRectF(x0, y0, x1 - x0, y1 - y0)] if x1 - x0 > 2 else []

    def _mark_from(self, rects: List[QRectF]) -> Optional[HighlightAnnotation]:
        tool = self.state.tool
        if not rects:
            return None
        hl = tool == "highlight"
        return HighlightAnnotation(rects[0], self.state.hl_color if hl else self.state.mark_color,
                                   self.state.hl_opacity if hl else 1.0, rects, tool)

    def _local(self, page: PageItem, scene_pt: QPointF) -> QPointF:
        lp = page.mapFromScene(scene_pt)
        return QPointF(min(max(lp.x(), 0.0), page.w), min(max(lp.y(), 0.0), page.h))

    def _add_temp(self, item) -> None:
        item.setParentItem(self._active_page)
        item.setZValue(900)
        self._temp_item = item

    def _start_pan(self, e) -> None:
        self._panning = True
        self._pan_last = e.position()
        self._scroll_anim.stop()
        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.MiddleButton or \
                (e.button() == Qt.MouseButton.LeftButton and self._space_down):
            self._start_pan(e)
            return
        self.pressed.emit()
        if self._text_edit is not None:
            if self._on_editor(e.position().toPoint()):
                super().mousePressEvent(e)
                return
            self.finish_text_edit()              # kutunun dışına tıklandı: yazılanı işle
            if self.state.tool != "select":
                return

        scene_pt = self.mapToScene(e.position().toPoint())
        page = self._page_at(scene_pt)
        if page is not None:
            self._set_current(page.index)
        tool = self.state.tool

        if tool == "select":
            if e.button() == Qt.MouseButton.LeftButton and page is not None                     and not self._ann_item_at(e.position().toPoint()):
                lpt = self._local(page, scene_pt)
                if self._form_at(page, lpt):
                    self.formFieldClicked.emit(page.index, lpt)
                    return
                link = self._link_at(page, lpt)
                self._link_press = (page.index, link, e.position()) if link is not None else None
            elif e.button() == Qt.MouseButton.LeftButton and e.modifiers() & Qt.KeyboardModifier.ControlModifier:
                ann = self.ann_at(e.position().toPoint())
                if isinstance(ann, LinkAnnotation) and page is not None:
                    self.linkClicked.emit(page.index, ann)
                    return
            super().mousePressEvent(e)
            return
        if page is None:
            return
        pt = self._local(page, scene_pt)
        self._active_page = page

        if tool == "form" and e.button() == Qt.MouseButton.LeftButton and self._form_at(page, pt):
            self.formFieldEditRequested.emit(page.index, pt)
            return

        if tool == "text":
            if e.button() == Qt.MouseButton.LeftButton:
                ann = self.ann_at(e.position().toPoint())
                if isinstance(ann, TextAnnotation):
                    self.textEditRequested.emit(ann)
                else:
                    self.textRequested.emit(pt)
            return

        if tool == "measure" and self.state.measure_kind == "area":
            if e.button() == Qt.MouseButton.LeftButton:
                self._poly_click(page, pt)
            return

        if tool == "number":
            if e.button() == Qt.MouseButton.LeftButton:
                self.numberRequested.emit(pt)
            return

        if tool == "stamp":
            if e.button() == Qt.MouseButton.LeftButton:
                self.stampRequested.emit(pt)
            return

        if tool == "sign":
            if e.button() == Qt.MouseButton.LeftButton:
                self.signRequested.emit(pt)
            return

        if tool == "note":
            if e.button() == Qt.MouseButton.LeftButton:
                self.noteRequested.emit(pt)
            return

        if tool == "edit":
            if e.button() == Qt.MouseButton.LeftButton:
                self.editTextRequested.emit(pt)
            return

        if e.button() != Qt.MouseButton.LeftButton:
            return

        self._drawing = True
        self._start = pt

        if tool == "ink":
            self._ink_points = [(pt.x(), pt.y())]
            path = QPainterPath()
            path.moveTo(pt)
            item = QGraphicsPathItem(path)
            item.setPen(self._make_pen(self.state.stroke_color, self.state.pen_width,
                                       self.state.pen_opacity))
            self._add_temp(item)

        elif tool == "measure":
            self._line_end = pt
            self._add_temp(self._measure([(pt.x(), pt.y()), (pt.x(), pt.y())]).create_item())

        elif tool == "line":
            self._line_end = pt
            item = QGraphicsPathItem(QPainterPath())
            item.setPen(self._make_pen(self.state.stroke_color, self.state.pen_width,
                                       self.state.pen_opacity))
            self._add_temp(item)

        elif tool in ("rect", "oval"):
            item = QGraphicsEllipseItem() if tool == "oval" else QGraphicsRectItem()
            if self.state.fill_color is not None:
                fc = QColor(self.state.fill_color)
                fc.setAlphaF(self.state.fill_opacity)
                item.setBrush(QBrush(fc))
            pen = self._make_pen(self.state.stroke_color, self.state.pen_width, 1.0)
            if self.state.shape_dash:
                pen.setDashPattern(list(DASHES[self.state.shape_dash]))
            item.setPen(pen if self.state.pen_width > 0 else QPen(Qt.PenStyle.NoPen))
            self._add_temp(item)

        elif tool == "redact":
            item = RedactItem(QRectF(), self.state.redact_color)      # çizerken de yumuşak görünüm
            self._add_temp(item)

        elif tool == "blur":
            item = QGraphicsRectItem()
            fc = QColor("#0e8a7e"); fc.setAlphaF(0.22)
            item.setBrush(QBrush(fc, Qt.BrushStyle.BDiagPattern))
            item.setPen(QPen(QColor("#0e8a7e"), 1.5, Qt.PenStyle.DashLine))
            self._add_temp(item)

        elif tool in ("crop", "copytext", "link"):
            self._hl_words = None
            self._hl_free = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self._hl_fixed_y = (pt.y(), pt.y())
            if tool == "copytext":
                self._mark_rects(page, pt, pt, self._hl_free)
                if self._hl_words:
                    return                       # yazının üzerinde başlandı: metin akışı seçilir
            item = QGraphicsRectItem()
            fc = QColor("#0e8a7e"); fc.setAlphaF(0.12)
            item.setBrush(QBrush(fc))
            item.setPen(QPen(QColor("#0e8a7e"), 1.5, Qt.PenStyle.DashLine))
            self._add_temp(item)

        elif tool == "form":
            item = QGraphicsRectItem()
            fc = QColor("#0e8a7e"); fc.setAlphaF(0.15)
            item.setBrush(QBrush(fc))
            item.setPen(QPen(QColor("#0e8a7e"), 1.2))
            self._add_temp(item)

        elif tool == "image":
            item = QGraphicsRectItem()
            fc = QColor("#2ec4b6"); fc.setAlphaF(0.12)
            item.setBrush(QBrush(fc))
            item.setPen(QPen(QColor("#2ec4b6"), 1.5, Qt.PenStyle.DashLine))
            self._add_temp(item)

        elif tool in ("highlight", "underline", "strike"):
            self._hl_free = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self._hl_fixed_y = self._snap_band(page, pt, self._hl_free)
            self._hl_words = None
            self._mark_rects(page, pt, pt, self._hl_free)
        else:
            self._drawing = False

    @staticmethod
    def _make_pen(color, width, opacity):
        pen = QPen(color, width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        c = QColor(color)
        c.setAlphaF(opacity)
        pen.setColor(c)
        return pen

    def _ink_preview_path(self) -> QPainterPath:
        """Sürükleme sırasında da NİHAİ eğriyle birebir aynı Catmull-Rom ->
        Bézier yumuşatmasını kullanır, ki kullanıcı çizerken ile bıraktığında
        gördüğü şekil arasında fark olmasın."""
        path = QPainterPath()
        pts = self._ink_points
        if not pts:
            return path
        segs = catmull_rom_to_beziers(pts) if len(pts) >= 3 else []
        path.moveTo(*pts[0])
        if segs:
            for _p0, c1, c2, p3 in segs:
                path.cubicTo(QPointF(*c1), QPointF(*c2), QPointF(*p3))
        else:
            for p in pts[1:]:
                path.lineTo(*p)
        return path

    def mouseMoveEvent(self, e):
        if self._panning:
            delta = e.position() - self._pan_last
            self._pan_last = e.position()
            self.horizontalScrollBar().setValue(int(self.horizontalScrollBar().value() - delta.x()))
            self.verticalScrollBar().setValue(int(self.verticalScrollBar().value() - delta.y()))
            return

        if self._poly:
            p = self._pages[self._poly_page]
            self._poly_preview(self._local(p, self.mapToScene(e.position().toPoint())))
            return
        if not self._drawing or self._active_page is None:
            page = self._page_at(self.mapToScene(e.position().toPoint()))
            idx = page.index if page is not None else -1
            if idx != self._hover_idx:
                self._hover_idx = idx
                self.hoveredPageChanged.emit(idx)
            if self.state.tool in ("select", "form") and not self._space_down:
                lpt = self._local(page, self.mapToScene(e.position().toPoint())) if page is not None else None
                over = page is not None and self._form_at(page, lpt)
                if not over and page is not None and self.state.tool == "select" \
                        and not self._ann_item_at(e.position().toPoint()):
                    over = self._link_at(page, lpt) or False
                if (over is not self._form_cursor) if isinstance(over, dict) else (over != self._form_cursor):
                    self._form_cursor = over
                    self.viewport().setToolTip(link_text(over) if isinstance(over, dict) else "")
                    if over:
                        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
                    else:
                        self._restore_tool_cursor()
            super().mouseMoveEvent(e)
            return

        pt = self._local(self._active_page, self.mapToScene(e.position().toPoint()))
        tool = self.state.tool

        if tool == "ink":
            self._ink_points.append((pt.x(), pt.y()))
            self._temp_item.setPath(self._ink_preview_path())

        elif tool in ("line", "measure"):
            end = pt
            if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                dx, dy = pt.x() - self._start.x(), pt.y() - self._start.y()
                dist = math.hypot(dx, dy) or 1.0
                angle = math.atan2(dy, dx)
                step = math.radians(45)
                snapped = round(angle / step) * step
                end = QPointF(self._start.x() + dist * math.cos(snapped),
                              self._start.y() + dist * math.sin(snapped))
            self._line_end = end
            if tool == "measure":
                self._clear_temp()
                self._add_temp(self._measure([(self._start.x(), self._start.y()), (end.x(), end.y())]).create_item())
                return
            path = QPainterPath()
            path.moveTo(self._start)
            path.lineTo(end)
            if self.state.line_arrow:
                w1, w2 = arrow_wing_points((self._start.x(), self._start.y()), (end.x(), end.y()),
                                           size=max(10.0, self.state.pen_width * 3.5))
                path.moveTo(end); path.lineTo(*w1)
                path.moveTo(end); path.lineTo(*w2)
            self._temp_item.setPath(path)

        elif tool == "copytext" and self._hl_words:
            self._clear_temp()
            path = QPainterPath()
            for r in self._mark_rects(self._active_page, self._start, pt, False):
                path.addRect(r)
            item = QGraphicsPathItem(path)
            item.setBrush(QBrush(QColor(14, 138, 126, 70)))
            item.setPen(QPen(Qt.PenStyle.NoPen))
            self._add_temp(item)

        elif tool in ("rect", "oval", "redact", "blur", "crop", "copytext", "image", "form", "link"):
            self._temp_item.setRect(QRectF(self._start, pt).normalized())

        elif tool in ("highlight", "underline", "strike"):
            self._clear_temp()
            mark = self._mark_from(self._mark_rects(self._active_page, self._start, pt, self._hl_free))
            if mark is not None:
                self._add_temp(mark.create_item())

    def mouseReleaseEvent(self, e):
        if self._panning and e.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.LeftButton):
            self._panning = False
            if self._space_down:
                self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.viewport().unsetCursor()
                self._restore_tool_cursor()
            return

        if not self._drawing or self._active_page is None:
            super().mouseReleaseEvent(e)
            if self.state.tool == "select":
                self.itemsMoved.emit()
                press, self._link_press = self._link_press, None
                if press is not None and (e.position() - press[2]).manhattanLength() < 5:
                    self.linkClicked.emit(press[0], press[1])
            return

        self._drawing = False
        pt = self._local(self._active_page, self.mapToScene(e.position().toPoint()))
        tool = self.state.tool
        ann = None

        if tool == "ink":
            if len(self._ink_points) >= 1:
                ann = InkAnnotation(self._ink_points, self.state.stroke_color,
                                    self.state.pen_width, self.state.pen_opacity)
        elif tool == "measure":
            pts = [(self._start.x(), self._start.y()), (self._line_end.x(), self._line_end.y())]
            if math.dist(*pts) > 2:
                if self.state.calibrating:
                    self._clear_temp()
                    self.calibrateRequested.emit(math.dist(*pts))
                    return
                ann = self._measure(pts)
        elif tool == "line":
            end = self._line_end
            if math.hypot(end.x() - self._start.x(), end.y() - self._start.y()) > 2:
                ann = LineAnnotation((self._start.x(), self._start.y()), (end.x(), end.y()),
                                     self.state.stroke_color, self.state.pen_width,
                                     self.state.pen_opacity, self.state.line_arrow, self.state.line_both,
                                     self.state.line_dash)
        elif tool in ("rect", "oval"):
            rect = QRectF(self._start, pt).normalized()
            if rect.width() > 2 and rect.height() > 2:
                ann = ShapeAnnotation(rect, tool, self.state.fill_color, self.state.stroke_color,
                                      self.state.pen_width, self.state.fill_opacity, self.state.shape_dash)
        elif tool == "redact":
            rect = QRectF(self._start, pt).normalized()
            if rect.width() > 2 and rect.height() > 2:
                ann = RedactionAnnotation(rect, self.state.redact_color, label=self.state.redact_label)
        elif tool == "blur":
            rect = QRectF(self._start, pt).normalized()
            if rect.width() > 4 and rect.height() > 4:
                ann = BlurAnnotation(rect, self.state.blur_strength, self.state.blur_mode)
        elif tool == "copytext":
            rect = QRectF(self._start, pt).normalized()
            self._clear_temp()
            flow = bool(self._hl_words) and max(rect.width(), rect.height()) > 2
            self.text_drag = ((self._start.x(), self._start.y()), (pt.x(), pt.y())) if flow else None
            self._hl_words = None
            if flow or (rect.width() > 2 and rect.height() > 2):
                self.textRectRequested.emit(rect)
            self._ink_points = []
            self._hl_fixed_y = None
            return
        elif tool == "crop":
            rect = QRectF(self._start, pt).normalized()
            self._clear_temp()
            if rect.width() > 2 and rect.height() > 2:
                self.cropRequested.emit(rect)
            self._ink_points = []
            self._hl_fixed_y = None
            return
        elif tool == "form":
            rect = QRectF(self._start, pt).normalized()
            self._clear_temp()
            self.formFieldRequested.emit(self._active_page.index, rect)
            self._ink_points = []
            self._hl_fixed_y = None
            return
        elif tool == "image":
            rect = QRectF(self._start, pt).normalized()
            self._clear_temp()
            if rect.width() > 4 and rect.height() > 4:
                self.imagePlaceRequested.emit(rect)
            self._ink_points = []
            self._hl_fixed_y = None
            return
        elif tool == "link":
            rect = QRectF(self._start, pt).normalized()
            self._clear_temp()
            if rect.width() > 4 and rect.height() > 4:
                self.linkRequested.emit(rect)
            return
        elif tool in ("highlight", "underline", "strike"):
            if (pt - self._start).manhattanLength() > 2:       # yalnız tıklama işaret koymaz
                ann = self._mark_from(self._mark_rects(self._active_page, self._start, pt, self._hl_free))
            self._hl_words = None

        self._clear_temp()
        self._ink_points = []
        self._hl_fixed_y = None

        if ann is not None:
            self.annotationCreated.emit(ann)

    def mouseDoubleClickEvent(self, e):
        if self._on_editor(e.position().toPoint()):
            super().mouseDoubleClickEvent(e)
            return
        if self._poly:
            self.finish_polygon()
            return
        if self.state.tool == "select" and e.button() == Qt.MouseButton.LeftButton:
            ann = self.ann_at(e.position().toPoint())
            if isinstance(ann, TextAnnotation):
                self.textEditRequested.emit(ann)
                return
            if isinstance(ann, NoteAnnotation):
                self.noteEditRequested.emit(ann)
                return
        super().mouseDoubleClickEvent(e)

    def _clear_temp(self):
        if self._temp_item is not None:
            if self._temp_item.scene() is not None:
                self.scene_obj.removeItem(self._temp_item)
            self._temp_item = None

    def _restore_tool_cursor(self):
        tool = self.state.tool
        cursor = (Qt.CursorShape.IBeamCursor if tool in ("text", "edit", "number", "note", "highlight", "underline",
                                                         "strike")
                  else Qt.CursorShape.CrossCursor if tool != "select"
                  else Qt.CursorShape.ArrowCursor)
        self.viewport().setCursor(cursor)

    def keyPressEvent(self, e):
        if self.scene_obj.focusItem() is None:
            key = e.key()
            if self.reading and key == Qt.Key.Key_Space:
                self.readKey.emit("prev" if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else "next")
                return
            if key == Qt.Key.Key_Space and not e.isAutoRepeat() and not self._drawing:
                self._space_down = True
                self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
                return
            if key == Qt.Key.Key_Space:
                return
            if key == Qt.Key.Key_Home and self._pages:
                self.scroll_to_page(0, emit=True)
                return
            if key == Qt.Key.Key_End and self._pages:
                self.scroll_to_page(len(self._pages) - 1, emit=True)
                return
            if key in (Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
                self.page_scroll(1 if key == Qt.Key.Key_PageDown else -1)
                return
        super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key.Key_Space and not e.isAutoRepeat() and self._space_down:
            self._space_down = False
            if not self._panning:
                self._restore_tool_cursor()
            return
        super().keyReleaseEvent(e)

    def leaveEvent(self, e):
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.hoveredPageChanged.emit(-1)
        super().leaveEvent(e)

    def focusOutEvent(self, e):
        if self._space_down:
            self._space_down = False
            self._restore_tool_cursor()
        super().focusOutEvent(e)

    def page_scroll(self, step: int) -> None:
        """Bir ekran ilerler; sayfa sayfa görünümde sayfanın ucundaysa sayfayı çevirir."""
        vbar = self.verticalScrollBar()
        at_end = vbar.value() >= vbar.maximum() if step > 0 else vbar.value() <= vbar.minimum()
        if self._paged and at_end:
            self.turn(step)
            return
        self._smooth_scroll_by(int(self.viewport().height() * 0.9) * step)

    def _smooth_scroll_by(self, dy: int) -> None:
        vbar = self.verticalScrollBar()
        start = vbar.value()
        if self._scroll_anim.state() == QAbstractAnimation.State.Running:
            target = int(self._scroll_anim.endValue()) + dy
        else:
            target = start + dy
        target = max(vbar.minimum(), min(vbar.maximum(), target))
        self._scroll_anim.stop()
        self._scroll_anim.setStartValue(float(start))
        self._scroll_anim.setEndValue(float(target))
        self._scroll_anim.start()

    def wheelEvent(self, e):
        mods = e.modifiers()
        if mods & Qt.KeyboardModifier.ControlModifier:
            dy = e.angleDelta().y()
            if dy == 0:
                return
            base = self._zoom_target if self._zoom_anim.state() == QAbstractAnimation.State.Running \
                else self._zoom
            target = base * (1.0015 ** dy)
            if e.pixelDelta().isNull():
                self.animate_zoom(target, e.position())
            else:                                   # dokunmatik yüzey: doğrudan
                self.set_zoom(target, e.position())
            e.accept()
            return
        if not e.pixelDelta().isNull() or mods & Qt.KeyboardModifier.ShiftModifier:
            super().wheelEvent(e)                   # trackpad / yatay kaydırma
            return
        if self._paged:
            vbar, dy = self.verticalScrollBar(), e.angleDelta().y()
            if dy and (vbar.value() >= vbar.maximum() if dy < 0 else vbar.value() <= vbar.minimum()):
                now = time.monotonic()
                if now - self._turned_at > 0.22:            # hızlı tekerlek onlarca sayfa atlamasın
                    self._turned_at = now
                    self.turn(1 if dy < 0 else -1)
                e.accept()
                return
        self._smooth_scroll_by(int(-e.angleDelta().y() / 120 * 110))
        e.accept()

    def viewportEvent(self, e):
        if e.type() == QEvent.Type.NativeGesture and \
                e.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
            self.set_zoom(self._zoom * (1.0 + e.value()), e.position())
            return True
        return super().viewportEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._schedule_render()


# ---------------------------------------------------------------------------
# Karşılaştırma modu — yan yana iki tam işlevli görünüm. Tıklanan panel
# "etkin" olur; MainWindow.view o panelin görünümünü gösterir, böylece bütün
# araçlar, kısayollar ve yakınlaştırma etkin panelde çalışır.
# ---------------------------------------------------------------------------
class ComparePane(QFrame):
    sessionChosen = Signal(object, object)      # panel, DocumentSession
    pageStep = Signal(object, int)              # panel, -1 | +1
    fitRequested = Signal(object)               # panel

    def __init__(self, sessions_provider: Callable[[], list], state: ToolState,
                 threadpool: Optional[QThreadPool] = None):
        super().__init__()
        self.setObjectName("comparePane")
        self.sessions_provider = sessions_provider
        self._listed: list = []

        v = QVBoxLayout(self)
        v.setContentsMargins(3, 3, 3, 3)
        v.setSpacing(4)
        self.view = PDFView(state, threadpool)
        v.addWidget(self.view, 1)

        h = QHBoxLayout()
        h.setContentsMargins(4, 0, 4, 2)
        self.combo = QComboBox()
        self.combo.setToolTip("Bu panelde gösterilecek belge")
        self.combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.combo.activated.connect(self._on_combo)
        h.addWidget(self.combo, 1)

        def button(icon_name, tip, slot):
            b = QPushButton(icon(icon_name), "")
            b.setObjectName("iconbtn")
            b.setToolTip(tip)
            b.clicked.connect(slot)
            return b

        self.btn_prev = button("chevron_left", "Önceki sayfa", lambda: self.pageStep.emit(self, -1))
        self.lbl = QLabel("0 / 0")
        self.lbl.setObjectName("pagelbl")
        self.lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_next = button("chevron_right", "Sonraki sayfa", lambda: self.pageStep.emit(self, 1))
        self.btn_fit = button("fit_page", "Sayfaya sığdır", lambda: self.fitRequested.emit(self))
        for w in (self.btn_prev, self.lbl, self.btn_next, self.btn_fit):
            h.addWidget(w)
        v.addLayout(h)
        self.view.currentPageChanged.connect(lambda _i: self.refresh_label())

    @property
    def session(self):
        return self.view._session

    @property
    def page(self) -> int:
        return self.view.current_page

    def set_active(self, on: bool) -> None:
        self.setProperty("active", bool(on))
        self.style().unpolish(self)
        self.style().polish(self)

    def refresh_label(self) -> None:
        s = self.session
        self.lbl.setText(f"{self.page + 1} / {s.pdf.page_count}" if s is not None else "0 / 0")

    def refresh_sessions(self) -> None:
        """Belge listesini tazeler (aynı adlı belgeler karışmasın diye nesneyle eşlenir)."""
        self._listed = list(self.sessions_provider())
        self.combo.blockSignals(True)
        self.combo.clear()
        for s in self._listed:
            self.combo.addItem(s.title)
        self.combo.setCurrentIndex(self._listed.index(self.session) if self.session in self._listed else -1)
        self.combo.blockSignals(False)
        self.refresh_label()

    def _on_combo(self, idx: int) -> None:
        if 0 <= idx < len(self._listed):
            self.sessionChosen.emit(self, self._listed[idx])

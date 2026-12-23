"""
main_window.py
===============
Ana pencere: üst araç çubuğu, sekmeli çoklu belge yönetimi (QTabBar),
kenetlenebilir paneller (QDockWidget — sol: Küçük Resimler/İçindekiler/Ara,
sağ: Özellikler/Katmanlar), alt yakınlaştırma/durum çubuğu, QUndoStack /
QUndoGroup entegrasyonu. Yöntem grupları mw_*.py mixin dosyalarındadır.

Bu dosya tüm parçaları birbirine bağlar; iş mantığının çoğu models.py ve
pdf_engine.py'de yaşar, views.py ise canvas etkileşimlerini yönetir.
"""

from __future__ import annotations

import os
import sys
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QUndoGroup
from PySide6.QtWidgets import (
    QApplication, QColorDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu,
    QMessageBox, QSizePolicy, QSlider, QStackedWidget, QTabBar, QVBoxLayout, QWidget, QWidgetAction,
)

import crashguard
import docsec
import workspace
from appinfo import app_settings, APP_TITLE, DESCRIPTION, PUBLISHER, SOURCE_URL, VERSION
from fonts import register_app_fonts
from models import (
    DocumentSession, ImageAnnotation, ImageTransformCommand, LinkAnnotation, RedactionAnnotation, TextAnnotation, ToolState,
    ZOrderCommand,
)
import importers
import pdfannots
from mw_annot import AnnotMixin
from mw_build import BuildMixin
from mw_common import (
    _OpenCancelled, APP_ID, FREQUENT, OPEN_FILTER, PALETTE_KEYWORDS, PALETTE_RECENT_MAX, RECENT_MAX, short_tab_name,
    TOOL_GROUP_OF, TOOL_KEYS, TOOL_NAMES, TOOLS,
)
from mw_compare import CompareMixin
from mw_desk import DeskMixin
from mw_doctools import DocToolsMixin
from mw_export import ExportMixin
from mw_flow import FlowMixin
from mw_forms import FormsMixin
from mw_gallery import GalleryMixin
from mw_marks import MarksMixin
from mw_nav import NavMixin
from mw_notes import NotesMixin
from mw_ocr import OcrMixin
from mw_outline import OutlineMixin
from mw_pages import PagesMixin
from mw_reader import ReaderMixin
from mw_share import ShareMixin
from mw_sign import SignMixin
from mw_tabs import TabsMixin
from mw_text import TextMixin
from mw_textcopy import TextCopyMixin
from mw_update import UpdateMixin
from mw_versions import VersionsMixin
from mw_workspace import WorkspaceMixin
from pdf_engine import IMAGE_EXTS, is_image_path, is_openable, PasswordRequired, PDFDocument, resolve_font_ctx
from ui import theme as ui_theme
from ui.desk import DeskView
from ui.gallery import GalleryView
from ui.icons import icon, logo_icon
from ui.ocrdialog import _OcrTask
from ui.pagegrid import PageGridView
from ui.palette import Command, CommandPalette
from ui.preferences import SEARCH_ENTRIES, TAB_CHARS
from ui.signatures import SignatureLibrary
from ui.stamps import StampLibrary
from ui.toast import ToastManager
from ui.welcome import RecentMenuRow, WelcomeScreen


class _TextEditGuard(QObject):
    """Sayfada yazı yazılırken pencerenin başka bir yerine (menü, panel, sekme…) basılınca
    yazılanı önce belgeye işler. Biçim çubuğu hariç: yazarken punto/renk değiştirilebilsin."""

    def __init__(self, main: "MainWindow"):
        super().__init__(main)
        self._main = main

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.MouseButtonPress and isinstance(obj, QWidget):
            m = self._main
            if obj.window() is m and not any(w is obj or w.isAncestorOf(obj) for w in (m.view, m.prop_bar)):
                m._finish_text_edit()
        return False


# ---------------------------------------------------------------------------
# Ana pencere
# ---------------------------------------------------------------------------
class MainWindow(
    BuildMixin, ExportMixin, NotesMixin, AnnotMixin, NavMixin, PagesMixin, DocToolsMixin, SignMixin, FormsMixin,
    OcrMixin, TextCopyMixin, CompareMixin, WorkspaceMixin, TextMixin, GalleryMixin, DeskMixin, FlowMixin, VersionsMixin,
    TabsMixin, ShareMixin, UpdateMixin, ReaderMixin, MarksMixin, OutlineMixin,
    QMainWindow,
):
    windows: List["MainWindow"] = []      # açık pencereler (sekme ayrı pencereye çıkarılabilir)
    _closed_windows: list = []            # geri alma geri çağrıları eski pencereye bağlı kalabilir

    def __init__(self):
        super().__init__()
        MainWindow.windows.append(self)
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(logo_icon())
        self.resize(1560, 940)
        self.setMinimumSize(680, 520)

        self.state = ToolState()
        self.threadpool = QThreadPool.globalInstance()
        self.sessions: List[DocumentSession] = []
        self._mru: List[DocumentSession] = []      # son kullanılandan eskiye
        self._gallery_on = False                   # Görsel Masası görünümü açık mı
        self._pagegrid_on = False                  # Sayfa Masası (PDF sayfa ızgarası) açık mı
        self._desk_on = False                      # tuval (belge kartları) açık mı
        self._back_to_desk = False                 # masalar tuvalden açıldıysa oraya dönülür
        self.active_session: Optional[DocumentSession] = None
        self.font_ctx = PDFDocument.font_ctx = resolve_font_ctx()
        self._edit_task: Optional[_OcrTask] = None
        self._lang_warned = False
        self.undo_group = QUndoGroup(self)
        self.night_mode = ""                       # sayfa ışığı (lightmodes anahtarı; "" = beyaz kâğıt)
        self._reader_on = False                    # okuma modu açık mı
        self.settings = app_settings()
        workspace.configure(self.settings)
        self.settings.setValue("recent_hidden", [])           # × ile gizlenenler yeniden açılışta tekrar görünür
        RedactionAnnotation.final_view = str(self.settings.value("redactFinal", "false")).lower() == "true"
        # Yeni tasarım açık temayla başlar; eski "theme" ayarı bilerek okunmaz
        self.dark_mode = ui_theme.wants_dark(self.settings.value("uiTheme", "light"))

        self._color_buttons_by_attr: Dict[str, list] = {}
        self._mark_controls: Dict[str, list] = {}       # araç alanı -> çubuktaki denetimleri güncelleyen işlevler
        self._tool_only_widgets: list = []              # seçili işareti düzenlerken gizlenen denetimler
        self._text_sel = None                           # Metin seç: hızlı işlem çubuğunun kelimeleri
        self._load_tool_settings()
        PDFDocument.real_annots = str(self.settings.value("export/real_annots", "true")).lower() != "false"
        self._tool_buttons = []
        self._prop_sliders: List[QSlider] = []
        self._tool_pages: Dict[str, int] = {}
        self._last_variant: Dict[str, str] = {}         # araç düğmesi -> son kullanılan çeşidi
        self._last_side_page = "pages"
        self._side_was_open = True
        self._side_auto = False                         # pencere daraldığı için kapandı
        self._kvkk_dialog = None
        self._zoom = 1.0

        # Karşılaştırma "Eşleştir modu" durumu
        self._pair_counter = 1
        self._pair_pending = None   # None ya da (pane, numara, renk)

        # Arama durumu
        self._search_results: Dict[int, list] = {}
        self._search_flat: List[Tuple[int, int]] = []   # (sayfa, o sayfadaki-indeks)
        self._search_pos = -1
        self._pending_search_tasks = []

        self.stamp_lib = StampLibrary(self.settings)
        self.sig_lib = SignatureLibrary(self.settings)
        self._build_ui()
        self._apply_style()
        geo = self.settings.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        if str(self.settings.value("sidePanelOpen", "true")).lower() == "false":
            self._side_was_open = False
        self._set_ui_enabled(False)
        self._select_tool("select", self.btn_select)

    # =====================================================================
    # UI kurulumu
    # =====================================================================
    def _build_ui(self):
        central = QWidget()
        central.setObjectName("central")
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._doc_controls = []          # yalnızca belge açıkken etkin olanlar

        self.topbar = self._build_top_bar()
        root.addWidget(self.topbar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.side = self._build_side_panel()
        body.addWidget(self.side)

        self.workspace = QWidget()
        self.workspace.setObjectName("workspace")
        ws = QVBoxLayout(self.workspace)
        ws.setContentsMargins(0, 0, 0, 0)
        self.center_stack = QStackedWidget()
        self.welcome = WelcomeScreen()
        self.welcome.openRequested.connect(self.open_pdf)
        self.welcome.galleryRequested.connect(lambda: self.open_gallery())
        self.welcome.folderRequested.connect(lambda: self.add_folder())
        self.welcome.recentRequested.connect(lambda p: self.open_paths([p]))
        self.welcome.recentHidden.connect(self.hide_recent)
        self.welcome.cardRequested.connect(lambda k: {"scan": self.scan_command, "phone": self.open_share,
                                                      "merge": self.merge_pdfs, "split": self.split_pdfs}[k]())
        self.center_stack.addWidget(QWidget())          # index 0 kullanılmaz: belge yokken tuval (4) görünür
        self.center_stack.addWidget(self._build_canvas_stack())
        self.gallery = GalleryView()                    # index 2: Görsel Masası (belge gerektirmez)
        self.gallery.openRequested.connect(self._gallery_open)
        self.gallery.backRequested.connect(self.close_gallery)
        self.gallery.pathsReceived.connect(self.receive_paths)
        self.gallery.pdfCreated.connect(self._gallery_pdf_created)
        self.gallery.message.connect(lambda t, k: self.toasts.show(t, k))
        self.gallery.stateChanged.connect(self._save_gallery_state)
        self._gallery_state_loaded = False              # kayıt, ilk açılışta yüklenir (önce yüklenmeden yazılmaz)
        self.gallery_state_path = ""                    # boşsa _gallery_state_file() belirler (testte atanır)
        self.center_stack.addWidget(self.gallery)
        self.pagegrid = PageGridView()                  # index 3: Sayfa Masası (açık belgenin sayfaları)
        self.pagegrid.backRequested.connect(lambda: self.close_pagegrid())
        self.pagegrid.openPage.connect(lambda p: self.close_pagegrid(p))
        self.pagegrid.rotateRequested.connect(self._rotate_pages)
        self.pagegrid.deleteRequested.connect(self._delete_pages)
        self.pagegrid.duplicateRequested.connect(self._duplicate_pages)
        self.pagegrid.blankRequested.connect(self._blank_after_pages)
        self.pagegrid.extractRequested.connect(self.extract_pages)
        self.pagegrid.reorderRequested.connect(self._reorder_pages)
        self.center_stack.addWidget(self.pagegrid)
        self.desk = DeskView()                          # index 4: Tuval (belge kartları)
        self.desk.openRequested.connect(self._go_doc)
        self.desk.set_start(self.welcome)               # boş tuvalde karşılama
        self.desk.menuRequested.connect(self._desk_menu)
        self.desk.action.connect(self._desk_action)
        self.desk.layoutChanged.connect(self._save_desk_layout)
        self.desk.btn_step.clicked.connect(lambda _=False: self._add_step_from_bar())
        self.desk.canvas.nodeOpened.connect(self._open_node)
        self.desk.canvas.wireDropped.connect(lambda key, pos, gpos: self._step_menu(pos, gpos, [key]))
        self.desk.canvas.refused.connect(lambda t: self.toasts.show(t, "warning"))
        self._desk_loaded = False
        self._diff_windows = []                         # açık sürüm karşılaştırma pencereleri
        self.center_stack.addWidget(self.desk)
        ws.addWidget(self.center_stack)
        body.addWidget(self.workspace, 1)
        body_wrap = QWidget()
        body_wrap.setLayout(body)
        root.addWidget(body_wrap, 1)

        self.setCentralWidget(central)

        self._build_overlays()
        self._build_reader()
        self.workspace.installEventFilter(self)

        self._drop_overlay = QLabel("Açmak için bırakın", central)
        self._drop_overlay.setObjectName("dropOverlay")
        self._drop_overlay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._drop_overlay.hide()
        self.setAcceptDrops(True)

        self._split_hint = QLabel(self.workspace)      # sekme sürüklenirken bırakma alanı
        self._split_hint.setObjectName("splitHint")
        self._split_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._split_hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._split_hint.hide()
        self._text_guard = _TextEditGuard(self)

        self.toasts = ToastManager(self.workspace)
        self.toasts.lift = self._toast_lift            # alt çubukları örtmesin
        self.status.toasts = self.toasts
        self.palette = CommandPalette(central, self._palette_commands)
        self.palette.commandRun.connect(self._palette_ran)
        self.doc_palette = CommandPalette(central, self._doc_commands,
                                          placeholder="Açık belgelerde ara… (ad ya da klasör)",
                                          empty_text="Eşleşen belge yok")

        self._build_shortcuts()
        self._refresh_recent()
        self.act_tabs.setChecked(str(self.settings.value("showTabs", "false")).lower() == "true")


    def _set_edit_mode(self, mode):
        self.state.edit_mode = mode
        self._refresh_current_page()

    def _refresh_current_page(self):
        if self.active_session:
            for v in self._views():
                v.refresh_current_page()


    def toggle_theme(self):
        self.dark_mode = not self.dark_mode
        self.settings.setValue("uiTheme", "dark" if self.dark_mode else "light")
        for w in MainWindow.windows:
            w.dark_mode = self.dark_mode
            w._apply_style()

    def _set_ui_enabled(self, on):
        for w in self._doc_controls:
            w.setEnabled(on)
        for _, b in self._tool_buttons:
            b.setEnabled(on)
        if not on:
            self._pagegrid_on = False                  # Tuval belgesiz de açık kalabilir
        self._show_center()
        for b in self.side.page_buttons():
            b.setEnabled(on)
        if on and not self.side.is_open() and self._side_was_open:
            self.side.show_page(self._last_side_page or "pages")
        elif not on:
            self._side_was_open = self.side.is_open() or getattr(self, "_side_was_open", True)
            self.side.collapse(animate=False)
        if not on:
            self.sel_bar.hide()
            self.page_bar.hide()
            self._update_page_label(-1, 0)
        self._layout_overlays()

    # =====================================================================
    # Yüzen çubuklar: araç kapsülü, özellik çubuğu, seçim ve sayfa çubukları
    # =====================================================================
    def eventFilter(self, obj, ev):
        et = ev.type()
        if self._reader_on and self._reader_event(obj, ev):
            return True
        if obj is getattr(self, "workspace", None) and et == QEvent.Type.Resize:
            self._layout_overlays()
            if self._reader_on:
                self._close_popover()
                QTimer.singleShot(0, self._reader_refit)
            if hasattr(self, "toasts"):
                self.toasts.relayout()
        elif obj is getattr(self, "page_bar", None) and et == QEvent.Type.Leave:
            self._page_bar_timer.start()
        elif et == QEvent.Type.Resize and hasattr(self, "thumb_list") and obj is self.thumb_list.viewport():
            if ev.oldSize().width() != ev.size().width():
                QTimer.singleShot(0, self.thumb_list.doItemsLayout)
                self._thumb_timer.start(80)
        return super().eventFilter(obj, ev)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        w, old = e.size().width(), e.oldSize().width()
        if w < 940 and self.side.is_open() and (old < 0 or old >= 940):       # dar pencerede yer sayfaya kalsın
            self._side_auto = True
            self.side.collapse(animate=False)
        elif w >= 940 and self._side_auto:
            self._side_auto = False
            if self.sessions and not self.side.is_open():
                self.side.show_page(self._last_side_page or "pages", animate=False)
        QTimer.singleShot(0, self._fit_find)
        if self._drop_overlay.isVisible():
            self._drop_overlay.setGeometry(self.centralWidget().rect())
        if self.palette.isVisible():
            self.palette.reposition()
        if self.doc_palette.isVisible():
            self.doc_palette.reposition()

    def _layout_overlays(self):
        if not hasattr(self, "capsule"):
            return
        on = bool(self.sessions) and not self._overview() and not self._reader_on
        if self._reader_on:
            self._layout_reader()
        self.capsule.setVisible(on)
        self.view_bar.setVisible(on)
        if on:
            W, H = self.workspace.width(), self.workspace.height()
            for style in (Qt.ToolButtonStyle.ToolButtonTextUnderIcon, Qt.ToolButtonStyle.ToolButtonIconOnly):
                for b in (*self.group_buttons.values(), self.btn_undo, self.btn_redo):
                    b.setToolButtonStyle(style)
                    b.setFixedSize(*((68, 58) if style == Qt.ToolButtonStyle.ToolButtonTextUnderIcon else (42, 42)))
                self.capsule.fit()
                if self.capsule.width() <= W - 16:      # sığmıyorsa yalnız simgeler
                    break
            self.btn_compare.setVisible(self._comparing())
            self.view_bar.fit()
            cw, vw = self.capsule.width(), self.view_bar.width()
            # sağdaki çubukla yan yana sığıyorsa ikisi aynı hizada, sığmıyorsa sağdaki bir üst sırada
            self._bars_inline = cw + vw + 36 <= W
            x = (W - cw) // 2
            if self._bars_inline:
                x = min(x, W - vw - 24 - cw)
            self.capsule.move(max(8, x), H - self.capsule.height() - 10)
            self.capsule.raise_()
        self._update_prop_bar()
        self._place_floating()

    def _update_prop_bar(self):
        if not hasattr(self, "prop_bar"):
            return
        tool = self.state.tool
        if tool == "select" and self._text_target() is not None:
            tool = "text"                      # seçili / yazılmakta olan metnin biçimi
        elif self._mark_page_key():
            tool = self._mark_page_key()       # seçili vurgu, çizgi, şekil: rengi, kalınlığı buradan değişir
        show = (self.active_session is not None and not self._overview() and not self._reader_on and tool != "select"
                and tool in self._tool_pages)
        if not show:
            self.prop_bar.hide()
            if self.view_bar.isVisible():
                self._place_view_bar()
            return
        cur = self._tool_pages[tool]
        group = TOOL_GROUP_OF[self.state.tool]
        for g, seg in self.variant_bars.items():
            seg.setVisible(g == group)
        pg = self.prop_stack.widget(cur)
        for w in (pg.title_label, pg.title_sep):
            w.setVisible(group not in self.variant_bars)     # çeşit düğmesi zaten aracın adını söylüyor
        for w in self._pair_widgets:
            w.setVisible(self._comparing())
        for w in self._tool_only_widgets:
            w.setVisible(self._mark_target() is None)
        # QStackedWidget en geniş sayfaya göre boyutlanır; yalnızca aktif sayfa sayılsın
        for i in range(self.prop_stack.count()):
            pol = QSizePolicy.Policy.Preferred if i == cur else QSizePolicy.Policy.Ignored
            self.prop_stack.widget(i).setSizePolicy(pol, pol)
        self.prop_stack.setCurrentIndex(cur)
        W = self.workspace.width()
        for level in range(4):                          # 0: tam, 1: çeşitler yalnız simge, 2: kısa sürgüler, 3: dar düğmeler
            for k, b in self._variant_buttons.items():
                b.setText("" if level else TOOL_NAMES[k])
                b.setMaximumWidth(32 if level == 3 else 16777215)
            for w in self._text_labels:
                w.setVisible(level < 2)
            for b, text in self._long_buttons:
                b.setText(text if level < 2 else "")
            self.txt_font.setMinimumWidth(132 if level < 2 else 104)
            self.txt_font.setMaximumWidth(16777215 if level < 2 else 120)
            for w in self._prop_sliders:
                w.setFixedWidth((96, 96, 52, 38)[level])
            pg.layout().setSpacing((14, 14, 8, 3)[level])
            for box in (pg, *self.variant_bars.values()):    # içten dışa: ölçüler hemen güncellensin
                for w in (*reversed(box.findChildren(QWidget)), box):
                    if w.layout() is not None:
                        w.layout().invalidate()
                        w.layout().activate()
            self.prop_stack.layout().invalidate()
            self.prop_stack.adjustSize()
            self.prop_bar.layout().invalidate()
            self.prop_bar.fit(max_width=W - 24)
            if self.prop_bar.sizeHint().width() <= W - 24:
                break
        cx = self.capsule.x() + self.capsule.width() // 2
        x = min(max(12, cx - self.prop_bar.width() // 2), W - self.prop_bar.width() - 12)
        self.prop_bar.move(x, self.capsule.y() - self.prop_bar.height() - 8)
        self.prop_bar.show()
        self.prop_bar.raise_()
        self._place_view_bar()

    def _to_workspace(self, scene_pt):
        vp = self.view.mapFromScene(scene_pt)
        return self.view.viewport().mapTo(self.workspace, vp)

    def _place_floating(self):
        if not hasattr(self, "sel_bar"):
            return
        if self._overview():
            self.sel_bar.hide()
            self.page_bar.hide()
            return
        if self._sel_ann is None and self._hover_page < 0:
            # kaydırma sırasında sık çağrılır: gösterilecek bir şey yoksa hemen çık
            if self.sel_bar.isVisible():
                self.sel_bar.hide()
            if self.page_bar.isVisible():
                self.page_bar.hide()
            return
        top_limit = 8
        low_limit = (self.prop_bar if self.prop_bar.isVisible() else self.capsule).y() - 8
        if self._reader_on:
            low_limit = self.workspace.height() - 40
        W = self.workspace.width()
        # seçim çubuğu: seçili işaretin üstünde (yer yoksa altında)
        gitem = self.view.ann_item_map.get(id(self._sel_ann)) if self._sel_ann is not None else None
        if gitem is not None and gitem.scene() is not None:
            r = gitem.sceneBoundingRect()
            self.sel_bar.fit()
            top = self._to_workspace(QPointF(r.center().x(), r.top()))
            bottom = self._to_workspace(QPointF(r.center().x(), r.bottom()))
            y = top.y() - self.sel_bar.height() - 10
            if y < top_limit:
                y = bottom.y() + 10
            x = min(max(8, top.x() - self.sel_bar.width() // 2), W - self.sel_bar.width() - 8)
            self.sel_bar.move(x, y)
            self.sel_bar.setVisible(top_limit <= y <= low_limit - self.sel_bar.height())
            self.sel_bar.raise_()
        else:
            self.sel_bar.hide()
        # sayfa çubuğu: üzerinde durulan sayfanın sağ üst köşesi
        s = self.active_session
        if self._hover_page >= 0 and s and not self._reader_on and self._hover_page < len(self.view._pages) \
                and self.state.tool == "select" and self.canvas_stack.currentIndex() == 0:
            r = self.view.page_rect_in_scene(self._hover_page)
            self.page_bar.fit()
            tr = self._to_workspace(r.topRight())
            br = self._to_workspace(r.bottomRight())
            x = min(tr.x() - self.page_bar.width() - 10, W - self.page_bar.width() - 8)
            y = max(tr.y() + 10, top_limit)
            visible = y + self.page_bar.height() < min(br.y() - 10, low_limit)
            self.page_bar.move(max(8, x), y)
            self.page_bar.setVisible(visible)
            self.page_bar.raise_()
        else:
            self.page_bar.hide()

    def _on_selection_ann(self, ann):
        self._sel_ann = ann if self.state.tool == "select" else None
        is_img = isinstance(self._sel_ann, ImageAnnotation)
        for w in getattr(self, "_img_bar_widgets", []):
            w.setVisible(is_img)
        is_text = isinstance(self._sel_ann, TextAnnotation)
        for w in getattr(self, "_text_bar_widgets", []):
            w.setVisible(is_text)
        for w in getattr(self, "_mark_bar_widgets", []):
            w.setVisible(self._mark_target() is not None)
        for w in getattr(self, "_link_bar_widgets", []):
            w.setVisible(isinstance(self._sel_ann, LinkAnnotation))
        self._sync_text_controls()
        self._sync_mark_controls()
        self._update_prop_bar()
        self._place_floating()

    def _sel_zorder(self, to_front):
        s = self.active_session
        ann = self._sel_ann
        if not s or ann is None:
            return
        page = self.view.page_of_annotation(ann)
        s.undo_stack.push(ZOrderCommand(s, s.current_page if page is None else page, ann, to_front,
                                        on_change=self._on_session_change))

    def _on_hover_page(self, idx):
        if idx >= 0:
            self._page_bar_timer.stop()
            if idx != self._hover_page:
                self._hover_page = idx
                self._place_floating()
            elif not self.page_bar.isVisible():
                self._place_floating()
        else:
            self._page_bar_timer.start()

    def _maybe_hide_page_bar(self):
        if self.page_bar.underMouse():
            return
        self._hover_page = -1
        self.page_bar.hide()

    def toggle_fullscreen(self):
        """F11: tam ekran aç/kapat."""
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def _toast_saved(self, text, path, folder=False, note=""):
        target = path if folder else os.path.dirname(os.path.abspath(path))

        def reveal():
            if not folder and sys.platform == "win32":
                import subprocess
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(target))

        extra = f"<br><span style='color:gray'>{note}</span>" if note else ""
        self.toasts.show(f"{text}<br><span style='color:gray'>{os.path.basename(path) or path}</span>{extra}",
                         "success", action=("Klasörde göster", reveal), timeout_ms=6000 if note else 3200)

    # -- araç kısayolları / komut paleti ----------------------------------------
    def _tool_shortcut(self, key):
        if not self.active_session or self._overview() or self.palette.isVisible() or self.doc_palette.isVisible():
            return
        if self._reader_on:
            self._reader_key(key)
            return
        self._select_tool(key, dict(self._tool_buttons)[key])

    def _on_escape(self):
        if self._text_sel is not None:
            self._hide_text_bar()
            return
        if self.view.cancel_polygon():
            return
        if self.palette.isVisible():
            self.palette.close_palette()
            return
        if self.doc_palette.isVisible():
            self.doc_palette.close_palette()
            return
        if getattr(self, "_form_editor", None) is not None:
            self._form_editor.cancel()
            return
        if self._desk_on:
            self.desk.select([])
            return
        if not self.active_session:
            return
        if self._reader_on and self.view.text_draft() is None:
            self._reader_escape()
            return
        if self.view.text_draft() is not None:
            self._finish_text_edit()
            return
        self.view.scene_obj.clearSelection()
        if self.state.tool != "select":
            self._select_tool("select", self.btn_select)

    def open_palette(self):
        self.palette.open()

    def _palette_commands(self, query):
        cmds = []
        s = self.active_session
        q = query.strip().lower()
        digits = "".join(ch for ch in q if ch.isdigit())
        if s and digits and (q.isdigit() or q.startswith(("sayfa", "s ", "p "))):
            n = int(digits)
            if 1 <= n <= s.pdf.page_count:
                cmds.append(Command(f"Sayfaya git: {n}", lambda n=n: self.goto_page(n - 1),
                                    "Gezinme", "chevron_right"))
        if s:
            for key, label, icon_name, _desc, also in TOOLS if not self._overview() else ():
                cmds.append(Command(label, lambda k=key: self._tool_shortcut(k), "Araç", icon_name, TOOL_KEYS[key],
                                    keywords=f"{also} aracı"))
            for key, title, icon_name in (("pages", "Sayfalar", "grid"), ("toc", "İçindekiler", "list"),
                                          ("search", "Ara", "search"), ("layers", "İşaretler", "layers"),
                                          ("forms", "Formlar", "form")):
                cmds.append(Command(f"{title} panelini göster", lambda k=key: self.side.show_page(k),
                                    "Panel", icon_name))

        def walk(menu, prefix):
            for a in menu.actions():
                if a.isSeparator():
                    continue
                sub = a.menu()
                if sub is not None:
                    if sub is self.recent_menu:
                        continue
                    walk(sub, f"{prefix} › {a.text()}")
                    continue
                if not a.isEnabled() or not a.text():
                    continue
                text = a.text().replace("&", "").rstrip("…").strip()
                if a.isCheckable():
                    text += " (açık)" if a.isChecked() else ""
                cmds.append(Command(text, a.trigger, prefix, None,
                                    a.shortcut().toString(QKeySequence.SequenceFormat.NativeText),
                                    qicon=a.icon()))

        for title, menu in self._menus:
            walk(menu, title)
        for p in self._recent_paths(visible=True)[:RECENT_MAX]:
            if os.path.exists(p):
                cmds.append(Command(f"Aç: {os.path.basename(p)}", lambda p=p: self.open_paths([p]),
                                    "Son açılanlar", "image" if is_image_path(p) else "file"))
        cmds.extend(self._palette_option_commands(s))
        for c in cmds:
            if not c.keywords:
                low = c.title.lower()
                c.keywords = " ".join(kw for key, kw in PALETTE_KEYWORDS if key in low)
        for title, cat in SEARCH_ENTRIES:
            cmds.append(Command(f"Ayar: {title}", lambda c=cat: self.open_preferences(c), f"Ayarlar › {cat}", "settings"))
        if not q:                                       # boş aramada son kullanılanlar, sonra en çok aranan işler
            by_title = {c.title: c for c in cmds}
            top = [by_title[t] for t in self._palette_recent() if t in by_title]
            first = [by_title[t] for t in FREQUENT if t in by_title and by_title[t] not in top]
            for c in first:
                c.category = "Sık kullanılan"
            top += first
            cmds = top + [c for c in cmds if c not in top]
        return cmds

    def _palette_option_commands(self, s):
        """Araç çubuğundaki ayar kutuları: palette de açılıp kapatılabilsin."""
        cmds = []

        def onoff(title, getter, setter, cat, icon_name, kw=""):
            cmds.append(Command(f"{title} ({'açık' if getter() else 'kapalı'})",
                                lambda: setter(not getter()), cat, icon_name, keywords=kw))

        onoff("Otomatik OCR", workspace.auto_ocr_enabled,
              lambda v: (workspace.set_auto_ocr_enabled(v), self.chk_auto_ocr.setChecked(v)),
              "Ayarlar", "settings", "ocr taranmış metin tanıma otomatik")
        onoff("Animasyonları azalt", workspace.reduce_motion,
              lambda v: (workspace.set_reduce_motion(v), self.chk_motion_sync(v)),
              "Ayarlar", "settings", "hareket yardım önizleme animasyon")
        if s:
            onoff("Sansür/bulanıklaştırmayı tüm sayfalarda aynı yere uygula", lambda: self.state.repeat_pages,
                  lambda v: setattr(self.state, "repeat_pages", v), "İşaretleme", "redact",
                  "şablon aynı konum tüm sayfalar sansür gizle bulanık")
        return cmds

    def chk_motion_sync(self, v):
        box = getattr(getattr(self, "_prefs", None), "chk_motion", None)
        if box is not None:
            box.setChecked(v)

    def _palette_recent(self):
        v = self.settings.value("palette/recent", [])
        if isinstance(v, str):
            v = [v]
        return [t for t in (v or []) if isinstance(t, str)][:PALETTE_RECENT_MAX]

    def _palette_ran(self, title):
        items = [t for t in self._palette_recent() if t != title]
        self.settings.setValue("palette/recent", [title] + items[:PALETTE_RECENT_MAX - 1])

    # -- Windows "Birlikte aç" kaydı ---------------------------------------------
    @staticmethod
    def _launcher():
        if getattr(sys, "frozen", False):                # PyInstaller: exe kendisi başlatıcıdır
            return sys.executable, None
        exe = sys.executable
        if os.path.basename(exe).lower() == "python.exe":
            cand = os.path.join(os.path.dirname(exe), "pythonw.exe")
            if os.path.exists(cand):
                exe = cand
        return exe, os.path.abspath(__file__)

    def _register_open_with(self):
        if sys.platform != "win32":
            self.toasts.show("Bu özellik yalnızca Windows'ta kullanılabilir.", "info")
            return
        exts = [".pdf", *IMAGE_EXTS, *importers.IMPORT_EXTS]
        ret = QMessageBox.question(
            self, "'Birlikte aç' listesine ekle",
            "PDF, resim ve açılabilen öteki dosyalara sağ tıklayıp <b>Birlikte aç</b> dediğinizde bu uygulama "
            "da listede görünsün mü?<br><br>Yalnızca sizin kullanıcı hesabınız için kayıt yapılır "
            "(yönetici izni gerekmez); varsayılan uygulamanız değişmez.<br>"
            f"<span style='color:gray'>Dosya türleri: {', '.join(exts)}</span>")
        if ret != QMessageBox.StandardButton.Yes:
            return
        import winreg
        exe, script = self._launcher()
        base = r"Software\Classes"
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{base}\{APP_ID}") as k:
                winreg.SetValueEx(k, None, 0, winreg.REG_SZ, f"{APP_TITLE} belgesi")
                winreg.SetValueEx(k, "FriendlyTypeName", 0, winreg.REG_SZ, f"{APP_TITLE} belgesi")
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{base}\{APP_ID}\DefaultIcon") as k:
                winreg.SetValueEx(k, None, 0, winreg.REG_SZ, f"{exe},0")
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{base}\{APP_ID}\shell\open") as k:
                winreg.SetValueEx(k, "FriendlyAppName", 0, winreg.REG_SZ, APP_TITLE)
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{base}\{APP_ID}\shell\open\command") as k:
                winreg.SetValueEx(k, None, 0, winreg.REG_SZ, f'"{exe}" "{script}" "%1"' if script else f'"{exe}" "%1"')
            for ext in exts:
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{base}\{ext}\OpenWithProgids") as k:
                    winreg.SetValueEx(k, APP_ID, 0, winreg.REG_NONE, b"")
            import ctypes
            ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
            self.toasts.show("'Birlikte aç' listesine eklendi. Bir dosyaya sağ tıklayıp deneyebilirsiniz.",
                             "success", timeout_ms=5000)
        except OSError as ex:
            QMessageBox.critical(self, "Hata", f"Kayıt yapılamadı:\n{ex}")

    def _unregister_open_with(self):
        if sys.platform != "win32":
            return
        import winreg
        base = r"Software\Classes"

        def delete_tree(root, path):
            try:
                with winreg.OpenKey(root, path, 0, winreg.KEY_ALL_ACCESS) as k:
                    while True:
                        try:
                            sub = winreg.EnumKey(k, 0)
                        except OSError:
                            break
                        delete_tree(root, path + "\\" + sub)
                winreg.DeleteKey(root, path)
            except FileNotFoundError:
                pass

        delete_tree(winreg.HKEY_CURRENT_USER, rf"{base}\{APP_ID}")
        for ext in [".pdf", *IMAGE_EXTS, *importers.IMPORT_EXTS]:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{base}\{ext}\OpenWithProgids", 0,
                                    winreg.KEY_SET_VALUE) as k:
                    winreg.DeleteValue(k, APP_ID)
            except FileNotFoundError:
                pass
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
        self.toasts.show("'Birlikte aç' listesinden kaldırıldı.", "info")

    def _update_page_label(self, index, count):
        self.page_edit.setText(str(index + 1) if count else "")
        self.lbl_page_total.setText(f"/ {count}")

    # =====================================================================
    # Dosya açma: iletişim kutusu, son açılanlar, sürükle-bırak
    # =====================================================================
    def open_paths(self, paths, _prompt=True, to_editor=False, then=None):
        """Tek belge düzenleyicide, birden çoğu tuvalde açılır. Tuvalde belge varken yenileri de orada kalır
        (to_editor: her durumda düzenleyicide aç). Word, e-kitap gibi çevrilmesi süren dosyalar önce arka planda
        PDF'e çevrilir; `then` hepsi açılınca çağrılır."""
        slow = [p for p in paths if importers.is_import_path(p) and not importers.is_ready(p) and not importers.is_quick(p)]
        if slow:
            self._convert_first(paths, slow, lambda rest: self.open_paths(rest, _prompt, to_editor, then))
            return
        self._open_ready(paths, _prompt, to_editor)
        if then is not None:
            then()

    def _convert_first(self, paths, slow, then):
        """`slow` dosyaları ilerleme penceresiyle çevirir; çevrilemeyenler nedeniyle bildirilir, öbürleri açılır."""
        errors = {}

        def job(progress, cancelled):
            for i, p in enumerate(slow):
                if cancelled():
                    break
                try:
                    importers.convert(p, cancelled, keep=True)
                except importers.Cancelled:
                    break
                except importers.ImportFailed as ex:
                    errors[p] = str(ex)
                progress(i + 1, len(slow))

        def done(_r):
            rest = [p for p in paths if p not in slow or importers.is_ready(p)]
            if errors:
                QMessageBox.warning(self, "Açılamadı", "\n\n".join(
                    f"{os.path.basename(p)}: {msg}" for p, msg in list(errors.items())[:8]))
            if rest:
                then(rest)
        name = f"“{os.path.basename(slow[0])}”" if len(slow) == 1 else f"{len(slow)} dosya"
        self._run_with_progress("_import_task", "Açılıyor", f"{name} PDF'e çevriliyor…", len(slow), job, done)

    def _import_notes(self, opened):
        """Çevrilerek açılan belgelerde kullanıcının bilmesi gerekenler (eksik resim, e-imza, ekler)."""
        got = [s for s in opened if s.pdf.imported is not None]
        if not got:
            return
        if len(got) == 1:
            s, imp = got[0], got[0].pdf.imported
            text = " ".join(imp.notes) or "PDF'e çevrilerek açıldı; özgün dosya değişmez."
            action = ("Ekleri kaydet…", lambda: self.save_attachments(s)) if imp.attachments else None
            self.toasts.show(text, "warning" if imp.notes and not imp.attachments else "info", action=action,
                             timeout_ms=12000 if imp.notes else 4000)
            return
        noted = [f"<b>{s.title}</b>: {' '.join(s.pdf.imported.notes)}" for s in got if s.pdf.imported.notes]
        if noted:
            self.show_report("Çevrilen belgeler", "<p>" + "</p><p>".join(noted) + "</p>")

    def _open_ready(self, paths, _prompt, to_editor):
        if _prompt and len(paths) >= 6 and all(is_image_path(p) for p in paths):
            choice = self.ask_open_in_gallery(len(paths))
            if choice is None:
                return
            if choice:
                self.open_gallery(paths)
                return
        last_idx, before = None, len(self.sessions)
        self._load_desk_layout()
        # boş tuvalden seçilen tek belge doğrudan düzenlemeye açılır; bırakılan (next_pos) kart olur
        stay = self._desk_on and (not self.desk.is_empty() or self.desk.next_pos is not None)
        for p in paths:
            try:
                self._open_path_as_session(p)
                last_idx = len(self.sessions) - 1
            except _OpenCancelled:
                continue
            except Exception as ex:
                QMessageBox.critical(self, "Hata", f"'{p}' açılamadı:\n{ex}")
        if last_idx is None:
            return
        opened = self.sessions[before:]
        self._gallery_on = False                      # belge açıldı: Görsel Masası'ndan çık
        self._pagegrid_on = False
        self._desk_on = not to_editor and (stay or len(opened) > 1)
        self._set_ui_enabled(True)
        self.refresh_doc_tabs()
        self.desk.next_pos = None
        self.switch_session(last_idx)
        if self._desk_on:
            self._after_desk_open(opened)
        self._import_notes(opened)

    def _recent_paths(self, visible=False):
        """Son açılanlar (en yeni önce). `visible=True`: × ile gizlenenler çıkarılır (dosya `recent` listesinde kalır)."""
        v = self.settings.value("recent", [])
        if isinstance(v, str):
            v = [v]
        paths = [p for p in (v or []) if isinstance(p, str)]
        if visible:
            hidden = {os.path.normcase(p) for p in self._hidden_recent()}
            paths = [p for p in paths if os.path.normcase(p) not in hidden]
        return paths

    def _hidden_recent(self):
        v = self.settings.value("recent_hidden", [])
        if isinstance(v, str):
            v = [v]
        return [p for p in (v or []) if isinstance(p, str)]

    def _add_recent(self, path):
        path = os.path.abspath(path)
        items = [p for p in self._recent_paths() if os.path.normcase(p) != os.path.normcase(path)]
        self.settings.setValue("recent", [path] + items[:RECENT_MAX - 1])
        self.settings.setValue("recent_hidden", [p for p in self._hidden_recent()
                                                 if os.path.normcase(p) != os.path.normcase(path)])
        self._refresh_recent()

    def hide_recent(self, path):
        """Girdiyi yalnız görünümden gizler (dosya silinmez, `recent` listesinde kalır); uygulama yeniden açılınca geri gelir."""
        if os.path.normcase(path) not in {os.path.normcase(p) for p in self._hidden_recent()}:
            self.settings.setValue("recent_hidden", self._hidden_recent() + [path])
        self._refresh_recent()

    def clear_recent(self):
        self.settings.setValue("recent", [])
        self.settings.setValue("recent_hidden", [])
        self._refresh_recent()

    def _refresh_recent(self):
        paths = [p for p in self._recent_paths(visible=True) if os.path.exists(p)]
        self.welcome.set_recent(paths)
        self.recent_menu.clear()
        for p in paths:
            wa = QWidgetAction(self.recent_menu)
            wa.setDefaultWidget(RecentMenuRow(p, lambda _=False, path=p: (self.recent_menu.close(), self.open_paths([path])),
                                              lambda _=False, path=p: self.hide_recent(path)))
            self.recent_menu.addAction(wa)
        if not paths:
            a = self.recent_menu.addAction("(henüz yok)")
            a.setEnabled(False)
        else:
            self.recent_menu.addSeparator()
            self.recent_menu.addAction("Listeyi temizle", self.clear_recent)

    @staticmethod
    def _dropped_paths(mime):
        if not mime.hasUrls():
            return []
        out = []
        for url in mime.urls():
            path = url.toLocalFile()
            if path and (is_openable(path) and os.path.isfile(path) or os.path.isdir(path)):
                out.append(path)
        return out

    def dragEnterEvent(self, e):
        if self._dropped_paths(e.mimeData()):
            e.acceptProposedAction()
            self._drop_overlay.setGeometry(self.centralWidget().rect())
            self._drop_overlay.show()
            self._drop_overlay.raise_()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if self._dropped_paths(e.mimeData()):
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._drop_overlay.hide()

    def dropEvent(self, e):
        self._drop_overlay.hide()
        paths = self._dropped_paths(e.mimeData())
        if paths:
            if self._desk_on:                         # kart, bırakılan yere konur
                c = self.desk.canvas
                self.desk.next_pos = c.mapToScene(c.mapFrom(self, e.position().toPoint()))
            e.acceptProposedAction()
            self.receive_paths(paths)
            self.desk.next_pos = None

    # =====================================================================
    # Yardım
    # =====================================================================
    def _show_shortcuts(self):
        rows = [
            ("Ctrl+O", "Dosya aç"), ("Ctrl+S", "Kaydet"), ("Ctrl+Shift+S", "PDF olarak kaydet"),
            ("Ctrl+W", "Belgeyi kapat"), ("Ctrl+Shift+D", "Tuval (belge kartları)"),
            ("Ctrl+Shift+X", "Sansürü diğer PDF'lere uygula"), ("Ctrl+A / Ctrl+G", "Tuvalde: tümünü seç / grupla"), ("Ctrl+Tab", "Son kullanılan belgeye geç"),
            ("Ctrl+PgDn / Ctrl+PgUp", "Sonraki / önceki sekme"), ("Ctrl+Shift+A", "Açık belgeler listesi"), ("Ctrl+Shift+G", "Görsel masası"), ("Ctrl+Shift+P", "Sayfa masası (PDF sayfalarını ızgarada düzenle)"), ("Ctrl+Z / Ctrl+Y", "Geri al / Yinele"),
            ("Del", "Seçileni sil"), ("Ctrl+F", "Bul"), ("Ctrl+B", "Kenar paneli"),
            ("Ctrl + tekerlek", "Yakınlaştır / uzaklaştır"), ("Ctrl+= / Ctrl+-", "Yakınlaştır / uzaklaştır"),
            ("Ctrl+0 / Ctrl+1 / Ctrl+2", "Tam sayfa / %100 / Genişliğe sığdır"),
            ("Ctrl+Shift+N", "Belgeyi yeni pencereye taşı"),
            ("Sekmeyi sürükle", "Sırala; sayfaya bırak: yan yana; pencere dışına bırak: yeni pencere"),
            ("Metne çift tık", "Yazıyı sayfada düzenle"),
            ("F9", "Okuma modu (içinde: L ışık, F satır odağı, O kaydırma, S dinle, T süre)"), ("Shift+F5", "Sunum modu"),
            ("Boşluk + sürükle", "Sayfayı kaydır"), ("Orta tuş + sürükle", "Sayfayı kaydır"),
            ("Ctrl+K", "Komut paleti"), ("Esc", "Seç aracına dön / seçimi kaldır"),
            ("Ctrl+Shift+K", "Kişisel verileri bul ve karart"), ("S", "Damga aracı"),
            ("V T E P H L R O X B I N S M C", "Araçlar: Seç, Yazı, Yazıyı düzenle, Kalem, Vurgula, Çizgi, "
                                          "Dörtgen, Oval, Gizle, Bulanıklaştır, Resim, Numarala, Damga, "
                                          "Not, Kırp/Yakala"),
            ("Ctrl+Shift+M", "Yorumlar paneli"),
            ("F8 / Shift+F8", "Sonraki / önceki metin değişikliği (karşılaştırmada)"),
            ("Home / End", "İlk / son sayfa"), ("PgUp / PgDn", "Ekran ekran kaydır"),
            ("← / →", "Önceki / sonraki sayfa"), ("Ctrl+R / Ctrl+Shift+R", "Sayfayı döndür"),
        ]
        html = "<table cellspacing='0' cellpadding='5'>" + "".join(
            f"<tr><td><b>{k}</b></td><td>{v}</td></tr>" for k, v in rows) + "</table>"
        QMessageBox.information(self, "Klavye kısayolları", html)

    def _show_about(self):
        QMessageBox.about(self, "Hakkında",
                          f"<b>{APP_TITLE}</b> &nbsp; sürüm {VERSION}<br><br>{DESCRIPTION}.<br>"
                          f"© 2026 {PUBLISHER}<br><br>"
                          "Ücretsiz ve açık kaynaktır. Bu paket GNU AGPL-3.0 koşullarıyla, hiçbir garanti verilmeden dağıtılır; "
                          "aynı koşullarla paylaşabilir ve değiştirebilirsiniz.<br>"
                          f"Kaynak kodu: <a href='{SOURCE_URL}/tree/v{VERSION}'>{SOURCE_URL.split('//')[1]}</a><br><br>"
                          "PyMuPDF, Qt (PySide6) ve başka açık kaynak bileşenler kullanır. Hepsinin lisans metni "
                          "kurulum klasöründe: _internal\\lisanslar")

    # =====================================================================
    # Araç / renk seçimi
    # =====================================================================
    def _select_tool(self, tool, _btn=None):
        self._finish_text_edit()
        was_edit = self.state.tool == "edit"
        self.state.tool = tool
        if (tool == "edit" or was_edit) and self.active_session:
            self._refresh_current_page()
            if tool == "edit":
                self._scan_current_page_for_edit()
        if TOOL_GROUP_OF[tool] != "add":
            self._last_variant[TOOL_GROUP_OF[tool]] = tool
        self._sync_tool_buttons()
        if tool in self._tool_pages:
            self.prop_stack.setCurrentIndex(self._tool_pages[tool])
        for v in self._views():
            v.cancel_polygon()
        self.btn_calibrate.setChecked(False)
        if tool != "select":
            for v in self._views():
                v.scene_obj.clearSelection()
            self._sel_ann = None
            self._hover_page = -1
        self.status.reset()
        self._hide_text_bar()
        self._sync_text_controls()
        self._sync_mark_controls()
        self._update_prop_bar()
        self._place_floating()
        if tool == "number":
            self._refresh_number_label()
        if tool == "redact":
            self._redact_first_use_hint()
        cursor = (Qt.CursorShape.IBeamCursor if tool in ("text", "edit", "number", "note", "highlight", "underline",
                                                         "strike")
                  else Qt.CursorShape.CrossCursor if tool != "select"
                  else Qt.CursorShape.ArrowCursor)
        for v in self._views():
            v.viewport().setCursor(cursor)

    def _set_redact_color(self, color):
        """Sansür dolgu rengini ayarlar (hazır düğmeler / KVKK penceresi) ve renk düğmelerini günceller."""
        self.state.redact_color = QColor(color)
        for btn in self._color_buttons_by_attr.get("redact_color", []):
            btn.setStyleSheet(f"background:{self.state.redact_color.name()};")

    def set_redact_final_view(self, on: bool):
        """Sansürün ekrandaki "nihai görünümü" (tam dolgu, kenarsız). Yalnız görünümdür; çıktı her zaman tam dolgu."""
        on = bool(on)
        RedactionAnnotation.final_view = on
        self.settings.setValue("redactFinal", on)
        for w in (getattr(self, "act_redact_final", None), getattr(self, "chk_redact_final", None)):
            if w is not None and w.isChecked() != on:
                w.blockSignals(True)
                w.setChecked(on)
                w.blockSignals(False)
        self.view.scene().update()
        for v in (self.view, self.pane_left, self.pane_right):
            vp = getattr(v, "viewport", None)
            if vp:
                vp().update()

    def _redact_first_use_hint(self):
        """Sansür aracı ilk seçildiğinde bir kez uyarır."""
        if str(self.settings.value("redactHintShown", "false")).lower() == "true":
            return
        self.settings.setValue("redactHintShown", True)
        self.toasts.show("Kaydedince altındaki metin ve resim PDF'ten KALICI silinir.", "warning", timeout_ms=6000)

    def _pick_color(self, attr):
        current = getattr(self.state, attr)
        color = QColorDialog.getColor(current, self, "Renk seç")
        if color.isValid():
            setattr(self.state, attr, color)
            for btn in self._color_buttons_by_attr.get(attr, []):
                btn.setStyleSheet(f"background:{color.name()};")

    # =====================================================================
    # Belge oturumları (QTabBar tabanlı çoklu PDF)
    # =====================================================================
    def _open_path_as_session(self, path):
        password = None
        while True:
            try:
                pdf = PDFDocument(path, password)
                break
            except PasswordRequired as ex:
                msg = ("Parola yanlış, tekrar deneyin.\n\n" if ex.wrong else "") + \
                    f"'{os.path.basename(path)}' parolayla korunuyor. Parolayı girin:"
                pw, ok = QInputDialog.getText(self, "Parolalı belge", msg, QLineEdit.EchoMode.Password)
                if not ok:
                    raise _OpenCancelled()
                password = pw
        session = DocumentSession(pdf, path)
        if not pdf.is_image and pdf.imported is None:
            session.annotations.update(pdfannots.take(pdf.doc))     # belgedeki vurgu, çizgi, not… düzenlenebilir olsun
        session.security = None
        if password:
            # koruma kaydederken kendiliğinden kalkmasın: aynı açma parolası varsayılan
            session.security = docsec.SecurityOptions(user_password=password)
            QTimer.singleShot(300, lambda: self.toasts.show(
                "Belge parolalı. Kaydederken aynı parola korunur; değiştirmek için "
                "Belge → Parola koruması.", "info", timeout_ms=6000))
        self._load_position(session)          # kaldığı sayfadan devam
        session.window = self                 # sekme başka pencereye taşınınca değişir
        session.undo_stack.cleanChanged.connect(lambda _c: self._win(session).refresh_doc_tabs())
        self._add_recent(path)
        self.undo_group.addStack(session.undo_stack)
        self.sessions.append(session)
        return session

    def open_pdf(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Dosya aç (birden fazla seçilebilir)",
                                                 workspace.last_dir(), OPEN_FILTER)
        if paths:
            workspace.remember(paths[0])
            self.open_paths(paths)

    def refresh_doc_tabs(self):
        tb = self.doc_tabbar
        tb.blockSignals(True)
        # Sekme düzeni aynıysa yerinde güncellenir: sürükleme sırasında sekmeler yeniden kurulmasın
        if [tb.tabData(i) == "pinned" for i in range(tb.count())] != [bool(s.pinned) for s in self.sessions]:
            while tb.count():
                tb.removeTab(0)
            for s in self.sessions:
                if s.pinned:
                    i = tb.addTab(icon("pin"), "")
                    tb.setTabButton(i, QTabBar.ButtonPosition.RightSide, None)     # kapatma düğmesi yok
                    tb.setTabData(i, "pinned")
                else:
                    tb.attach_close_button(tb.addTab(s.title))
        chars = TAB_CHARS.get(str(self.settings.value("ui/tab_width", "normal") or "normal"), TAB_CHARS["normal"])
        for i, s in enumerate(self.sessions):
            dirty = self._is_dirty(s)
            text = ("●" if dirty else "") if s.pinned else ("● " if dirty else "") + short_tab_name(s.title, chars)
            if tb.tabText(i) != text:
                tb.setTabText(i, text)
            tip = f"{s.title} (sabitlenmiş)\n{s.path}" if s.pinned else s.path
            sec = getattr(s, "security", None)
            tb.setTabToolTip(
                i, tip + ("\nKaydedilmemiş değişiklikler var" if dirty else "")
                + (f"\nParola koruması: {sec.describe()}" if sec is not None and sec.active else ""))
        self.btn_doclist.setVisible(len(self.sessions) > 1 and self.act_tabs.isChecked())
        self._sync_desk()
        if self.active_session is not None:
            mark = "● " if self._is_dirty(self.active_session) else ""
            self.setWindowTitle(f"{mark}{self.active_session.title} — {APP_TITLE}")
        else:
            self.setWindowTitle(APP_TITLE)
        if self.active_session in self.sessions:
            tb.setCurrentIndex(self.sessions.index(self.active_session))
        tb.blockSignals(False)

    def _on_doctab_context_menu(self, pos):
        idx = self.doc_tabbar.tabAt(pos)
        if not (0 <= idx < len(self.sessions)):
            return
        session = self.sessions[idx]
        menu = QMenu(self)
        act_pin = menu.addAction(icon("pin"), "Sabitlemeyi Kaldır" if session.pinned else "Sekmeyi Sabitle")
        menu.addSeparator()
        act_left = menu.addAction(icon("compare"), "Solda Aç (yan yana)")
        act_rightside = menu.addAction(icon("compare"), "Sağda Aç (yan yana)")
        act_newwin = menu.addAction(icon("file_copy"), "Yeni Pencereye Taşı")
        act_newwin.setEnabled(len(self.sessions) > 1)
        menu.addSeparator()
        act_folder = menu.addAction(icon("folder"), "Klasörde Göster")
        act_rename = menu.addAction(icon("rename"), "Sekme Adını Değiştir")
        act_copy = menu.addAction(icon("copy"), "Dosya Yolunu Kopyala")
        menu.addSeparator()
        dirty = [t for t in self.sessions if self._is_dirty(t)]
        act_saveall = menu.addAction(icon("save"), f"Kaydedilmemişleri Kaydet ({len(dirty)})…")
        act_saveall.setEnabled(bool(dirty))
        menu.addSeparator()
        act_close = menu.addAction(icon("close"), "Kapat")
        others = [t for t in self.sessions if t is not session and not t.pinned]
        right = [t for t in self.sessions[idx + 1:] if not t.pinned]
        act_others = menu.addAction("Diğerlerini Kapat")
        act_others.setEnabled(bool(others))
        act_right = menu.addAction("Sağdakileri Kapat")
        act_right.setEnabled(bool(right))
        chosen = menu.exec(self.doc_tabbar.mapToGlobal(pos))
        if chosen is None:
            return
        if chosen == act_pin:
            self.toggle_pin(session)
        elif chosen in (act_left, act_rightside):
            now = [p.session for p in self._panes()] if self._comparing() else self.active_session
            self.open_beside(session, "left" if chosen == act_left else "right", now)
        elif chosen == act_newwin:
            self.move_session_to_window(session)
        elif chosen == act_folder:
            self._show_in_folder(session)
        elif chosen == act_rename:
            self._rename_doc(session)
        elif chosen == act_copy:
            QApplication.clipboard().setText(session.path)
            self.status.setText("Dosya yolu panoya kopyalandı.")
        elif chosen == act_saveall:
            self.save_all()
        elif chosen == act_close:
            self.close_session(self.sessions.index(session))
        elif chosen == act_others:
            self._close_sessions(others)
        elif chosen == act_right:
            self._close_sessions(right)

    def _on_tab_changed(self, index):
        if 0 <= index < len(self.sessions) and self.sessions[index] is not self.active_session:
            self.switch_session(index)

    def switch_session(self, idx, scroll=True):
        self._finish_text_edit()
        target = self.sessions[idx]
        if self._comparing() and scroll and self.view._session is not target:
            for pane in self._panes():               # öbür panelde zaten açık: o paneli etkinleştir
                if pane.session is target:
                    self._activate_pane(pane)
                    return
        self.active_session = target
        self._mru = [self.active_session] + [t for t in self._mru if t is not self.active_session]
        self.undo_group.setActiveStack(self.active_session.undo_stack)
        self._build_thumbnails()
        self._build_toc()
        self._load_measure(self.active_session)
        self.goto_page(self.active_session.current_page, scroll=scroll)
        self._apply_resume(self.active_session)
        self.refresh_doc_tabs()
        self._refresh_number_label()
        self.refresh_doc_tabs()
        self.auto_ocr_kick()
        if hasattr(self, "pane_left"):
            self.pane_left.refresh_sessions()
            self.pane_right.refresh_sessions()
        if self._pagegrid_on:
            self.pagegrid.set_session(self.active_session)
            self.pagegrid.select_pages([self.active_session.current_page])
        if self._comparing():
            for pane in self._panes():
                pane.refresh_sessions()

    @staticmethod
    def _is_dirty(s):
        return bool(s.dirty) or not s.undo_stack.isClean()

    def _mark_dirty(self, s=None):
        s = s or self.active_session
        if s is not None:
            s.dirty = True
            self.refresh_doc_tabs()

    def _mark_saved(self, s=None, own_file=False):
        """own_file: belgenin kendi dosyasına yazıldı (kopya ya da projeye değil)."""
        s = s or self.active_session
        if s is not None:
            s.disk_current = own_file or (s.disk_current and not s.dirty and s.undo_stack.isClean())
            s.dirty = False
            s.undo_stack.setClean()
            self._drop_draft(s)
            self.refresh_doc_tabs()

    def _confirm_discard(self, s) -> bool:
        """Kaydedilmemiş değişiklik varsa sorar. Devam edilebilirse True."""
        if not self._is_dirty(s):
            return True
        if s is not self.active_session and s in self.sessions:
            self.switch_session(self.sessions.index(s))
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Kaydedilmemiş değişiklikler")
        box.setText(f"<b>{s.title}</b> belgesindeki değişiklikler kaydedilsin mi?")
        box.setInformativeText("Kaydetmezseniz işaretler ve sayfa değişiklikleri kaybolur.")
        btn_save = box.addButton("Kaydet", QMessageBox.ButtonRole.AcceptRole)
        btn_discard = box.addButton("Kaydetme", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("İptal", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(btn_save)
        box.exec()
        clicked = box.clickedButton()
        if clicked is btn_discard:
            return True
        if clicked is btn_save:
            self.save_document()
            return not self._is_dirty(s)
        return False

    def close_session(self, idx, confirm=True):
        if not (0 <= idx < len(self.sessions)):
            return
        if confirm and self.sessions[idx].pinned:
            r = QMessageBox.question(self, "Sabitlenmiş sekme",
                                     f"'{self.sessions[idx].title}' sabitlenmiş. Yine de kapatılsın mı?")
            if r != QMessageBox.StandardButton.Yes:
                return
        if confirm and not self._confirm_discard(self.sessions[idx]):
            return
        closing = self.sessions[idx]
        self._drop_draft(closing)
        self._detach_session(closing)
        closing.close()


    def _overview(self) -> bool:
        """Düzenleyici yerine masalardan biri (Görsel / Sayfa Masası, Tuval) mı görünüyor?"""
        return self._gallery_on or self._pagegrid_on or self._desk_on

    def _show_center(self):
        """Bayraklara göre orta alanı ve ona bağlı çubukları gösterir."""
        has = bool(self.sessions)
        if self._reader_on and (not has or self._overview()):
            self.exit_reader()                          # başka bir masaya geçildi
            return
        if not has and not self._gallery_on:            # belge yokken yer hep tuvaldir
            self._desk_on, self._pagegrid_on = True, False
        self.center_stack.setCurrentIndex(2 if self._gallery_on else 3 if self._pagegrid_on
                                          else 4 if self._desk_on else 1 if has else 0)
        if not self._reader_on:
            self.side.setVisible(not (self._desk_on or self._gallery_on))
        self.btn_desk.setChecked(self._desk_on)
        desk = self._desk_on
        tabs = self.act_tabs.isChecked()
        self._brand.setVisible(desk)
        self.btn_desk.setVisible(not desk)
        for w in (self.btn_export, self.btn_save, self.btn_drag, self.btn_read):
            w.setVisible(not desk and not self._gallery_on)
        self.crumb.setVisible(not desk and not tabs)
        self._find_gap.setVisible(desk)                 # düzenleyicide soldaki payı belge adı doldurur
        self._find_gap2.setVisible(not tabs)
        self.btn_find.setMaximumWidth(220 if tabs else 430)
        QTimer.singleShot(0, self._fit_find)
        self._layout_overlays()

    def _fit_find(self):
        """Arama kutusu daralınca yazısı kısalır, kısayol etiketi gizlenir."""
        wide = self.btn_find.width() >= 290
        self.btn_find.setText("  Ne yapmak istiyorsunuz?" if wide else "  Ara")
        self._find_key.setVisible(wide)

    def _place_view_bar(self):
        """Sağ alttaki çubuk; yer darsa araç çubuğunun, gerekirse özellik çubuğunun üstüne çıkar."""
        W, H = self.workspace.width(), self.workspace.height()
        x, y = W - self.view_bar.width() - 12, H - self.view_bar.height() - 10
        if not self._bars_inline:
            y = self.capsule.y() - self.view_bar.height() - 8
        if self.prop_bar.isVisible() and QRect(QPoint(x, y), self.view_bar.size()).intersects(self.prop_bar.geometry()):
            y = self.prop_bar.y() - self.view_bar.height() - 8
        self.view_bar.move(x, y)
        self.view_bar.raise_()

    def _toast_lift(self) -> int:
        if self._desk_on:
            return self.desk.height() - self.desk.zoom_bar.y()
        if self._reader_on:
            return 78
        return self.workspace.height() - self.view_bar.y() if self.view_bar.isVisible() else 0

    def _sync_tool_buttons(self):
        """Araç düğmesini, çeşidini ve başlığı etkin araca göre işaretler."""
        g = TOOL_GROUP_OF[self.state.tool]
        for k, b in self.group_buttons.items():
            b.setChecked(k == g)
        for k, b in self._variant_buttons.items():
            b.setChecked(k == self.state.tool)

    def _sel_image_op(self, op, ann=None):
        """Seçili resmi döndürür / çevirir (geri alınabilir)."""
        s = self.active_session
        ann = ann or self._sel_ann
        if not s or not isinstance(ann, ImageAnnotation):
            return
        page = self.view.page_of_annotation(ann)
        s.undo_stack.push(ImageTransformCommand(s, s.current_page if page is None else page, ann, op,
                                                on_change=self._on_session_change))

    def _color_group(self, g, color):
        g.color = color
        g.update()
        self.desk.touch()

    # =====================================================================
    # Küçük resimler / İçindekiler / sayfa gösterimi / yakınlaştırma
    # =====================================================================
    _THUMB_LOADED = Qt.ItemDataRole.UserRole + 1


    # =====================================================================
    # Kapatma
    # =====================================================================
    def closeEvent(self, event):
        self._finish_text_edit()
        dirty = [s for s in self.sessions if self._is_dirty(s)]
        if len(dirty) > 1:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("Kaydedilmemiş değişiklikler")
            box.setText(f"<b>{len(dirty)} belgede</b> kaydedilmemiş değişiklik var.")
            b_all = box.addButton("Tümünü kaydet…", QMessageBox.ButtonRole.AcceptRole)
            b_no = box.addButton("Kaydetmeden kapat", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton("İptal", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(b_all)
            box.exec()
            c = box.clickedButton()
            if c is b_all:
                if not self.save_all():
                    event.ignore()
                    return
            elif c is b_no:
                for s in dirty:
                    s.dirty = False
                    s.undo_stack.setClean()
            else:
                event.ignore()
                return
        for s in list(self.sessions):
            if not self._confirm_discard(s):
                event.ignore()
                return
        if self._present is not None:
            self._present.close()
        for s in self.sessions:
            self._remember_position(s)
        self.exit_reader()
        if self.speaker is not None:
            self.speaker.close()
        self.reading_store.save()
        for s in self.sessions:
            self._drop_draft(s)                  # normal kapanış: kurtarma taslağı gerekmez
        share = getattr(self, "_share_dialog", None)
        if share is not None:
            share.stop()                         # sunucu kapalı/gizli pencerede de durur (closeEvent gelmeyebilir)
            share.close()
        self.shutdown_background()              # zamanlayıcılar durur, arka plan işleri beklenir
        others = [w for w in MainWindow.windows if w is not self]
        if not others:                          # son pencere: açık sekmeler hatırlanır
            self._save_session_state()
        if self._gallery_state_loaded:
            self.gallery.flush_state()
        self._save_desk_layout()
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("sidePanelOpen", self.side.is_open() or not self.sessions and self._side_was_open)
        for v in self._views():
            v.render_page(None, None)
        for s in self.sessions:
            s.close()
        self.sessions, self.active_session = [], None
        if self in MainWindow.windows:
            MainWindow.windows.remove(self)
            MainWindow._closed_windows.append(self)
        super().closeEvent(event)


def _send_to_running_instance(paths) -> bool:
    """Uygulama zaten açıksa dosyaları ona gönderir ("Birlikte aç" ile ikinci
    pencere açılmasın). Gönderildiyse True."""
    from PySide6.QtNetwork import QLocalSocket
    sock = QLocalSocket()
    sock.connectToServer(_instance_key())
    if not sock.waitForConnected(300):
        return False
    sock.write(("\n".join(paths) + "\n").encode("utf-8"))
    sock.flush()
    sock.waitForBytesWritten(1000)
    sock.disconnectFromServer()
    return True


def _instance_key() -> str:
    import getpass
    return f"PDFAnnotator-{getpass.getuser()}"


def _listen_for_instances(win):
    from PySide6.QtNetwork import QLocalServer
    server = QLocalServer(win)
    QLocalServer.removeServer(_instance_key())
    if not server.listen(_instance_key()):
        return None

    def on_conn():
        sock = server.nextPendingConnection()
        if sock is None:
            return
        buf = bytearray()
        done = [False]

        def read():
            buf.extend(bytes(sock.readAll()))

        def finish():
            read()
            if done[0]:
                return
            done[0] = True
            paths = [p for p in buf.decode("utf-8", "replace").splitlines()
                     if p.strip() and os.path.isfile(p)]
            target = next((w for w in MainWindow.windows if w.isActiveWindow()),
                          MainWindow.windows[0] if MainWindow.windows else win)
            if paths:
                target.open_paths(paths, to_editor=len(paths) == 1)
            if target.isMinimized():
                target.showNormal()
            target.raise_()
            target.activateWindow()
            sock.deleteLater()

        sock.readyRead.connect(read)
        sock.disconnected.connect(finish)
        read()                               # bağlanmadan önce gelmiş veri
        if sock.state() != sock.LocalSocketState.ConnectedState:
            finish()

    server.newConnection.connect(on_conn)
    return server


class _ErrorBridge(QObject):
    """Başka iş parçacığındaki hata bildirimini ana iş parçacığına taşır (kuyruklu sinyal)."""
    raised = Signal(str, str)


def main():
    if "--selftest" in sys.argv:
        import selftest
        sys.exit(selftest.run(sys.argv))
    if sys.platform == "win32":           # görev çubuğunda Python'un değil Tuval'in simgesi görünsün
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Tuval.Masaustu")
    app = QApplication(sys.argv)
    files = [os.path.abspath(a) for a in sys.argv[1:] if os.path.isfile(a)]
    if _send_to_running_instance(files):
        return
    # Qt'nin kendi metinleri (Tamam/İptal, dosya penceresi vb.) Türkçe olsun
    from PySide6.QtCore import QLibraryInfo, QTranslator
    translator = QTranslator(app)
    if translator.load("qtbase_tr", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator)
    register_app_fonts()
    win = MainWindow()
    bridge = win._error_bridge = _ErrorBridge(win)
    bridge.raised.connect(win.on_unexpected_error)
    crashguard.install(lambda ozet, yol: bridge.raised.emit(ozet, yol))
    win._instance_server = _listen_for_instances(win)
    win.show()
    if files:
        QTimer.singleShot(0, lambda: win.open_paths(files))
    else:
        win.open_desk()

    def after_show():
        win.startup_checks()                          # taşıma önerisi, kapanmayan belgeler, otomatik kurtarma
        if not files:
            win.offer_restore_session()               # sıra önemli: iki soru üst üste açılmasın
    QTimer.singleShot(400, after_show)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

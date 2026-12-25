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

from PySide6.QtCore import QEvent, QObject, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QUndoGroup
from PySide6.QtWidgets import (
    QApplication, QColorDialog, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox, QSlider, QStackedWidget,
    QTabBar, QVBoxLayout, QWidget,
)

import crashguard
import workspace
from appinfo import app_settings, APP_TITLE, DESCRIPTION, PUBLISHER, SOURCE_URL, VERSION
from fonts import register_app_fonts
from models import DocumentSession, ImageAnnotation, ImageTransformCommand, RedactionAnnotation, ToolState
from mw_annot import AnnotMixin
from mw_build import BuildMixin
from mw_common import short_tab_name, TOOL_GROUP_OF
from mw_compare import CompareMixin
from mw_desk import DeskMixin
from mw_doctools import DocToolsMixin
from mw_export import ExportMixin
from mw_features import FeaturesMixin
from mw_flow import FlowMixin
from mw_forms import FormsMixin
from mw_gallery import GalleryMixin
from mw_marks import MarksMixin
from mw_layout import LayoutMixin
from mw_nav import NavMixin
from mw_notes import NotesMixin
from mw_ocr import OcrMixin
from mw_open import OpenMixin
from mw_outline import OutlineMixin
from mw_pages import PagesMixin
from mw_palette import PaletteMixin
from mw_reader import ReaderMixin
from mw_share import ShareMixin
from mw_sign import SignMixin
from mw_tabs import TabsMixin
from mw_text import TextMixin
from mw_textcopy import TextCopyMixin
from mw_update import UpdateMixin
from mw_versions import VersionsMixin
from mw_workspace import WorkspaceMixin
from pdf_engine import PDFDocument, resolve_font_ctx
from ui import theme as ui_theme
from ui.desk import DeskView
from ui.gallery import GalleryView
from ui.icons import icon, logo_icon
from ui.ocrdialog import _OcrTask
from ui.pagegrid import PageGridView
from ui.palette import CommandPalette
from ui.preferences import TAB_CHARS
from ui.signatures import SignatureLibrary
from ui.stamps import StampLibrary
from ui.toast import ToastManager
from ui.welcome import WelcomeScreen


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
    PaletteMixin, OpenMixin, LayoutMixin, FeaturesMixin,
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
        self.apply_features()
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

    def _update_page_label(self, index, count):
        self.page_edit.setText(str(index + 1) if count else "")
        self.lbl_page_total.setText(f"/ {count}")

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
            s.touch()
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
        if not self.feature("reader"):
            self.btn_read.hide()
        self._find_gap.setVisible(desk)                 # düzenleyicide soldaki payı belge adı doldurur
        self._find_gap2.setVisible(not tabs)
        self.btn_find.setMaximumWidth(220 if tabs else 430)
        QTimer.singleShot(0, self._fit_find)
        self._layout_overlays()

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

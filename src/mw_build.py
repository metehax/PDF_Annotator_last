"""
mw_build.py
===========
Arayüz kurulumu: menüler, üst çubuk, yan panel, çizim alanı, durum çubuğu, özellik sayfaları, kısayollar ve ortak satır yardımcıları.

MainWindow bu mixin'i miras alır; yöntemler `self` üzerinden ana pencerenin durumuna erişir.
"""

from __future__ import annotations

from typing import Dict

from PySide6.QtCore import QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QIntValidator, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMenu, QPushButton,
    QSizePolicy, QSlider, QSpinBox, QSplitter, QStackedWidget, QToolButton, QTreeWidget, QVBoxLayout, QWidget,
)

import appinfo
import forms
import lightmodes
import workspace
from models import RedactionAnnotation
from mw_common import CANVAS_BOTTOM_INSET, SIMPLE_MENU, TOOL_GROUPS, TOOL_KEYS, TOOL_NAMES, TOOLS
from ui import theme as ui_theme
from ui.comments import CommentsPanel
from ui.doctabs import DocTabBar
from ui.dragout import DragOutButton
from ui.formui import FormsPanel
from ui.icons import icon, logo_pixmap
from ui.overlays import FloatingBar
from ui.reader import mode_icon
from ui.redactopts import RedactOptions
from ui.sidepanel import SidePanel
from ui.toast import StatusPill
from ui.toolhelp import InfoButton
from ui.widgets import ThumbnailDelegate
from views import ComparePane, PDFView


class BuildMixin:
    # -- ortak küçük yapı taşları ------------------------------------------
    def _slider_row(self, label, lo, hi, val, setter, suffix=""):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        lbl = QLabel(label)
        self._text_labels.append(lbl)
        h.addWidget(lbl)
        s = QSlider(Qt.Orientation.Horizontal)
        s.setToolTip(label)
        s.setAccessibleName(label)
        s.setMinimum(lo); s.setMaximum(hi); s.setValue(val)
        s.setFixedWidth(96)
        self._prop_sliders.append(s)
        h.addWidget(s)
        val_lbl = QLabel(f"{val}{suffix}")
        val_lbl.setObjectName("valueLbl")
        val_lbl.setMinimumWidth(30)
        h.addWidget(val_lbl)

        def on_change(v):
            setter(v)
            val_lbl.setText(f"{v}{suffix}")

        s.valueChanged.connect(on_change)
        return row

    def _spin_row(self, label, spin):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        h.addWidget(QLabel(label))
        spin.setFixedWidth(72)
        h.addWidget(spin)
        return row

    def _combo_row(self, label, items, on_change):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        h.addWidget(QLabel(label))
        combo = QComboBox()
        for text, data in items:
            combo.addItem(text, data)
        combo.currentIndexChanged.connect(lambda _i: on_change(combo.currentData()))
        h.addWidget(combo)
        return row

    def _color_row(self, label, attr):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        lbl = QLabel(label)
        self._text_labels.append(lbl)
        h.addWidget(lbl)
        btn = QPushButton()
        btn.setObjectName("colorbtn")
        btn.setFixedSize(28, 22)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(label if "renk" in label.lower() else f"{label} rengi")
        color = getattr(self.state, attr)
        btn.setStyleSheet(f"background:{color.name()};")
        btn.clicked.connect(lambda: self._pick_color(attr))
        h.addWidget(btn)
        self._color_buttons_by_attr.setdefault(attr, []).append(btn)
        return row

    def _checkbox_row(self, label, attr, tooltip=""):
        chk = QCheckBox(label)
        chk.setChecked(bool(getattr(self.state, attr)))
        if tooltip:
            chk.setToolTip(tooltip)
        chk.toggled.connect(lambda v: setattr(self.state, attr, v))
        return chk

    def _hint(self, text, warn=False):
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        lbl.setObjectName("hintWarn" if warn else "hint")
        return lbl

    @staticmethod
    def _icon_button(name, tooltip, slot=None, checkable=False, text=""):
        btn = QPushButton(icon(name, "toggle" if checkable else "default"), text)
        btn.setObjectName("iconbtn" if not text else "")
        btn.setToolTip(tooltip)
        btn.setIconSize(QSize(18, 18))
        btn.setCheckable(checkable)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if slot is not None:
            (btn.toggled if checkable else btn.clicked).connect(slot)
        return btn

    # -- menüler ------------------------------------------------------------
    def _action(self, menu, icon_name, text, slot, shortcut=None, needs_doc=True,
                checkable=False):
        a = QAction(text, self)
        if icon_name:
            a.setIcon(icon(icon_name, "toggle" if checkable else "default"))
        a.setCheckable(checkable)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
            a.setShortcutVisibleInContextMenu(True)
            self.addAction(a)            # kısayol menü kapalıyken de çalışsın
        (a.toggled if checkable else a.triggered).connect(slot)
        if menu is not None:
            menu.addAction(a)
        if needs_doc:
            self._doc_controls.append(a)
        return a

    def _build_menus(self):
        A = self._action
        page = lambda: self.active_session.current_page if self.active_session else 0  # noqa: E731

        m_file = QMenu("Dosya", self)
        A(m_file, "open", "Aç…", self.open_pdf, "Ctrl+O", needs_doc=False)
        self.recent_menu = m_file.addMenu(icon("reset"), "Son açılanlar")
        m_file.addSeparator()
        A(m_file, "save", "Kaydet", self.save_document, "Ctrl+S")
        A(m_file, "file", "Farklı kaydet…", self.save_pdf_as, "Ctrl+Shift+S")
        A(m_file, "save", "Tümünü kaydet…", self.save_all, "Ctrl+Alt+S", needs_doc=False)
        self.act_autosave = A(m_file, "reset", "Otomatik kaydet",
                              self.set_autosave, checkable=True, needs_doc=False)
        self.act_autosave.setToolTip("Değişen PDF'leri 30 sn'de bir özgün dosyanın üzerine yazar")
        self._autosave_timer = QTimer(self)
        self._autosave_timer.setInterval(30000)
        self._autosave_timer.timeout.connect(self._autosave_tick)
        self.act_autosave.blockSignals(True)            # kayıtlı ayar yansıtılıyor; bildirim çıkmasın
        self.act_autosave.setChecked(workspace.autosave_overwrite())
        self.act_autosave.blockSignals(False)
        if self.act_autosave.isChecked():
            self._autosave_timer.start()
        m_exp = m_file.addMenu(icon("download"), "Dışa aktar")
        self._doc_controls.append(m_exp.menuAction())
        A(m_exp, "copy", "Dosyayı kopyala (yapıştırılabilir)", self.copy_file_to_clipboard)
        A(m_exp, "file_copy", "Kopya olarak kaydet…", self.save_pdf, "Ctrl+Alt+C")
        A(m_exp, "compress", "Sıkıştırarak kaydet…", self.save_compressed)
        A(m_exp, "image", "Resim olarak kaydet…", self.save_as_image)
        A(m_exp, "watermark", "Filigranlı PDF olarak kaydet…", self.save_pdf_with_watermark)
        m_exp.addSeparator()
        A(m_exp, "clip", "E-posta eklerini kaydet…", self.save_attachments)
        m_exp.addSeparator()
        A(m_exp, "image", "Bu sayfayı PNG", lambda: self.export_image_current("png"))
        A(m_exp, "image", "Bu sayfayı JPEG", lambda: self.export_image_current("jpg"))
        A(m_exp, "images", "Tüm sayfaları PNG (klasöre)", lambda: self.export_all_pages_images("png"))
        m_share = m_file.addMenu(icon("share"), "Paylaş")
        self._doc_controls.append(m_share.menuAction())
        if not appinfo.KURUMSAL:
            A(m_share, "phone", "Telefona gönder (QR)…", self.open_share_send)
        A(m_share, "cloud", "Bulut klasörüne kaydet…", self.share_cloud)
        A(m_share, "folder_open", "Dosya konumunu aç", self.share_reveal)
        m_file.addSeparator()
        m_in = m_file.addMenu(icon("scan"), "Tara ve içe aktar")
        A(m_in, "scan", "Tara…", self.scan_command, needs_doc=False)
        A(m_in, "image_pdf", "Görselleri PDF'e çevir…", self.images_to_pdf, needs_doc=False)
        if not appinfo.KURUMSAL:
            A(m_in, "phone", "Telefonla aktar (QR)…", self.open_share, needs_doc=False)
        m_split = m_file.addMenu(icon("merge"), "Birleştir ve böl")
        A(m_split, "merge", "Birleştir…", self.merge_pdfs, needs_doc=False)
        A(m_split, "pages", "Böl…", self.split_pdfs, needs_doc=False)
        A(m_split, "split", "Her sayfayı ayrı PDF yap…", self.split_all_pages)
        A(m_split, "scissors", "Sayfa aralığını çıkar…", self.extract_page_range)
        m_file.addSeparator()
        A(m_file, "printer", "Yazdır…", self.print_document, "Ctrl+P")
        m_file.addSeparator()
        m_proj = m_file.addMenu(icon("project"), "Proje")
        A(m_proj, "project", "Projeyi kaydet (JSON)…", self.save_project)
        A(m_proj, "folder", "Proje aç (JSON)…", self.open_project, needs_doc=False)
        m_file.addSeparator()
        A(m_file, "close", "Belgeyi kapat", self.close_current,
          "Ctrl+W")
        A(m_file, "exit", "Çıkış", self.close, "Ctrl+Q", needs_doc=False)

        m_edit = QMenu("Düzenle", self)
        self.act_undo = self.undo_group.createUndoAction(self, "Geri al")
        self.act_undo.setShortcut(QKeySequence.StandardKey.Undo)
        self.act_undo.setIcon(icon("undo"))
        self.act_redo = self.undo_group.createRedoAction(self, "Yinele")
        self.act_redo.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        self.act_redo.setIcon(icon("redo"))
        self.addAction(self.act_undo)
        self.addAction(self.act_redo)
        m_edit.addAction(self.act_undo)
        m_edit.addAction(self.act_redo)
        m_edit.addSeparator()
        A(m_edit, "copy", "Kopyala", self.copy_selected, QKeySequence.StandardKey.Copy)
        A(m_edit, "scissors", "Kes", self.cut_selected, QKeySequence.StandardKey.Cut)
        A(m_edit, "clipboard", "Yapıştır", self.paste_annotations, QKeySequence.StandardKey.Paste)
        A(m_edit, "select", "Sayfadaki tüm işaretleri seç", self.select_all_annotations, QKeySequence.StandardKey.SelectAll, needs_doc=False)
        m_edit.addSeparator()
        A(m_edit, "trash", "Seçileni sil", self.delete_selected, QKeySequence.StandardKey.Delete)
        A(m_edit, "file_copy", "Seçili işareti diğer sayfalara uygula…", self.apply_selected_to_pages)
        A(m_edit, "text_select", "Sayfadaki tüm metni kopyala", self.copy_page_text, "Ctrl+Shift+C")
        A(m_edit, "redact", "Sansürü diğer PDF'lere uygula…", lambda: self.batch_redact(), "Ctrl+Shift+X")
        A(m_edit, "play", "Otomasyon akışını çalıştır", self.run_flow, "F5", needs_doc=False)
        A(m_edit, "list", "Hazır akışlar…", self.open_flows, needs_doc=False)
        m_edit.addSeparator()
        A(m_edit, "search", "Bul…", self._focus_search, "Ctrl+F")
        A(m_edit, "folder_search", "Klasörde ara…", self.open_folder_search, "Ctrl+Shift+F", needs_doc=False)
        A(m_edit, "sliders", "Komut paleti…", self.open_palette, "Ctrl+K", needs_doc=False)
        A(m_edit, "settings", "Ayarlar…", self.open_preferences, "Ctrl+,", needs_doc=False)

        m_view = QMenu("Görünüm", self)
        A(m_view, "desk", "Tuval (açık belgeler)", self.toggle_desk, "Ctrl+Shift+D", needs_doc=False)
        A(m_view, "images", "Görsel masası (çok fotoğraf)…", lambda: self.open_gallery(), "Ctrl+Shift+G",
          needs_doc=False)
        A(m_view, "layers", "Sayfa masası (tüm sayfalar)", self.toggle_pagegrid, "Ctrl+Shift+P")
        m_view.addSeparator()
        A(m_view, "book", "Okuma modu", self.toggle_reader, "F9")
        A(m_view, "present", "Sunum modu", self.open_presentation, "Shift+F5")
        m_light = m_view.addMenu(icon("sun"), "Sayfa ışığı")
        self._doc_controls.append(m_light.menuAction())
        self._light_actions = {}
        for m in lightmodes.MODES:
            a = m_light.addAction(mode_icon(m.key), m.name, lambda k=m.key: self.set_light(k))
            a.setCheckable(True)
            a.setChecked(m.key == lightmodes.DEFAULT)
            self._doc_controls.append(a)
            self._light_actions[m.key] = a
        m_light.addSeparator()
        self.act_night = A(m_light, "contrast", "Gece modu", self.toggle_night_mode, checkable=True)
        m_view.addSeparator()
        m_tabs = m_view.addMenu(icon("list"), "Açık belgeler")
        A(m_tabs, "list", "Açık belgeler…", self.open_doc_list, "Ctrl+Shift+A", needs_doc=False)
        A(m_tabs, "reset", "Son kullanılan belgeye geç", self.switch_to_previous_doc, "Ctrl+Tab",
          needs_doc=False)
        A(m_tabs, "chevron_right", "Sonraki sekme", lambda: self._step_tab(1), "Ctrl+PgDown", needs_doc=False)
        A(m_tabs, "chevron_left", "Önceki sekme", lambda: self._step_tab(-1), "Ctrl+PgUp", needs_doc=False)
        A(m_tabs, "pin", "Sekmeyi sabitle / sabitlemeyi kaldır", self.toggle_pin_current, needs_doc=False)
        A(m_tabs, "desk", "Belgeyi yeni pencereye taşı", self._tear_off_current, "Ctrl+Shift+N")
        self.act_tabs = A(m_tabs, "list", "Sekme şeridini göster", self.set_tabs_visible, checkable=True,
                          needs_doc=False)
        m_view.addSeparator()
        A(m_view, "zoom_in", "Yakınlaştır", lambda: self._zoom_step(1.25), "Ctrl+=")
        A(m_view, "zoom_out", "Uzaklaştır", lambda: self._zoom_step(1 / 1.25), "Ctrl+-")
        A(m_view, "one_to_one", "Gerçek boyut (%100)", lambda: self._zoom_step(0), "Ctrl+1")
        A(m_view, "fit_width", "Genişliğe sığdır", self.fit_width, "Ctrl+2")
        A(m_view, "fit_page", "Tam sayfa", self.fit_page, "Ctrl+0")
        m_view.addSeparator()
        A(m_view, "fit_page", "Tam ekran", self.toggle_fullscreen, "F11", needs_doc=False)
        A(m_view, "grid", "Kenar paneli", self._toggle_side_panel, "Ctrl+B", needs_doc=False)
        A(m_view, "comment", "Yorumlar paneli", self._show_comments_panel, "Ctrl+Shift+M")
        self.act_redact_final = A(m_view, "redact", "Sansürün nihai görünümü", self.set_redact_final_view, checkable=True,
                                  needs_doc=False)
        self.act_redact_final.blockSignals(True)
        self.act_redact_final.setChecked(RedactionAnnotation.final_view)
        self.act_redact_final.blockSignals(False)
        self.act_compare = A(m_view, "compare", "Karşılaştırma modu (yan yana)", self.toggle_compare_mode,
                             checkable=True)
        A(m_view, "search", "Sürümleri karşılaştır (farkları bul)…", self.compare_versions, "Ctrl+Alt+D", needs_doc=False)
        m_view.addSeparator()
        A(m_view, "moon", "Açık / koyu tema", self.toggle_theme, "Ctrl+Shift+L", needs_doc=False)

        m_doc = QMenu("Belge", self)
        m_pg = m_doc.addMenu(icon("pages"), "Sayfa")
        self._doc_controls.append(m_pg.menuAction())
        A(m_pg, "file_plus", "Sonrasına boş sayfa ekle", lambda: self._insert_blank_page(page() + 1))
        A(m_pg, "file_copy", "Sayfayı kopyala", lambda: self._duplicate_page(page()))
        A(m_pg, "trash", "Sayfayı sil", lambda: self._delete_page(page()))
        m_pg.addSeparator()
        A(m_pg, "rotate_cw", "Saat yönünde döndür", lambda: self._rotate_current_page(90), "Ctrl+R")
        A(m_pg, "rotate_ccw", "Saatin tersine döndür", lambda: self._rotate_current_page(-90),
          "Ctrl+Shift+R")
        A(m_pg, "rotate_cw", "Sayfaları toplu döndür…", self.open_rotate_pages)
        m_pg.addSeparator()
        A(m_pg, "crop", "Sayfa kenarlarını kırp…", self.open_crop_pages)
        m_hf = m_doc.addMenu(icon("headfoot"), "Numara, üstbilgi ve filigran")
        self._doc_controls.append(m_hf.menuAction())
        A(m_hf, "headfoot", "Sayfa numarası, üstbilgi ve altbilgi…",
          lambda: self.save_pdf_with_headfoot(False))
        A(m_hf, "number", "Bates numaralandır…", lambda: self.save_pdf_with_headfoot(True))
        A(m_hf, "watermark", "Filigran ekle…", self.save_pdf_with_watermark)
        A(m_doc, "ocr", "OCR (metin tanıma)…", self.open_ocr_dialog)
        m_cv = m_doc.addMenu(icon("convert"), "Dönüştür ve düzleştir")
        self._doc_controls.append(m_cv.menuAction())
        A(m_cv, "convert", "Word'e dönüştür (.docx)…", lambda: self.open_convert("docx"))
        A(m_cv, "calc", "Excel'e dönüştür (tablolar, .xlsx)…", lambda: self.open_convert("xlsx"))
        A(m_cv, "flatten", "Düzleştir ve kaydet…", self.open_flatten)
        A(m_cv, "scan", "Sayfaları tarayıcıda düzelt…", self.scan_document)
        m_sec = m_doc.addMenu(icon("lock"), "Güvenlik ve gizlilik")
        self._doc_controls.append(m_sec.menuAction())
        A(m_sec, "lock", "Parola koruması…", self.open_password)
        A(m_sec, "unlock", "Korumayı kaldır (parolasız kopya)…", self.remove_protection)
        A(m_sec, "shield", "Güvenlik denetimi…", self.open_security_check)
        A(m_sec, "privacy", "Kişisel verileri bul ve karart (KVKK)…", self.open_kvkk, "Ctrl+Shift+K")
        m_doc.addSeparator()
        m_toc = m_doc.addMenu(icon("bookmark"), "İçindekiler")
        self._doc_controls.append(m_toc.menuAction())
        A(m_toc, "bookmark", "Bu sayfaya yer imi ekle…", self.toc_add, "Ctrl+Shift+B")
        A(m_toc, "indent", "İçindekileri düzenle", lambda: self.show_toc_panel())
        A(m_toc, "text", "Başlıklardan içindekiler oluştur", self.toc_from_headings)
        A(m_doc, "summary", "Not ve vurgu özeti…", self.open_summary, "Ctrl+Shift+E")
        A(m_doc, "info", "Belge bilgileri…", self.open_doc_info, "Ctrl+D")
        A(m_doc, "eye", "Erişilebilirlik denetimi…", self.open_a11y)
        A(m_doc, "workflow", "İş akışı şablonları…", self.open_workflow, "Ctrl+Shift+W", needs_doc=False)

        m_form = QMenu("Form", self)
        A(m_form, "form", "Formlar paneli", lambda: self.side.show_page("forms"))
        A(m_form, "plus", "Yeni form alanı (araç)", lambda: self._tool_shortcut("form"))
        A(m_form, "edit_text", "Seçili alanın özellikleri…",
          lambda: self.edit_form_field(self.forms_panel.current_field()))
        A(m_form, "trash", "Seçili alanı sil",
          lambda: self.delete_form_field(self.forms_panel.current_field()))
        m_form.addSeparator()
        A(m_form, "reset", "Formu sıfırla", self.reset_form)
        A(m_form, "calc", "Alanları yeniden hesapla", self.recalculate_form)

        m_sign = QMenu("İmza", self)
        A(m_sign, "sign", "İmza bas (araç)", lambda: self._tool_shortcut("sign"))
        A(m_sign, "plus", "Yeni elektronik imza…", self.new_signature, needs_doc=False)
        A(m_sign, "stamp", "Damga kütüphanesi…", self.open_stamp_library, needs_doc=False)
        A(m_sign, "form", "İmza alanı oluştur", self.start_signature_field)
        m_sign.addSeparator()
        A(m_sign, "lock", "Dijital olarak imzala (.pfx)…", self.sign_digitally)
        A(m_sign, "shield", "İmzaları doğrula…", self.verify_signatures)

        m_help = QMenu("Yardım", self)
        A(m_help, "info", "Klavye kısayolları", self._show_shortcuts, "F1", needs_doc=False)
        m_help.addSeparator()
        if not appinfo.KURUMSAL:
            A(m_help, "update", "Güncellemeleri denetle…", lambda: self.check_updates(manual=True), needs_doc=False)
        A(m_help, "app", "Hakkında", self._show_about, needs_doc=False)

        # sağ üstteki "Dışa Aktar" düğmesinin menüsü
        self.export_menu = QMenu(self)
        for entry in (
            ("file", "PDF olarak kaydet…", self.save_pdf),
            ("compress", "Sıkıştırarak kaydet…", self.save_compressed),
            ("image", "Resim olarak kaydet (orijinal boyut)", self.save_as_image),
            ("watermark", "Filigranlı PDF olarak kaydet…", self.save_pdf_with_watermark),
            ("headfoot", "Numaralı / üstbilgili PDF kaydet…",
             lambda: self.save_pdf_with_headfoot(False)),
            ("headfoot", "Bates numaralı PDF olarak kaydet…", lambda: self.save_pdf_with_headfoot(True)),
            None,
            ("image", "Bu sayfayı PNG", lambda: self.export_image_current("png")),
            ("image", "Bu sayfayı JPEG", lambda: self.export_image_current("jpg")),
            ("images", "Tüm sayfaları PNG (klasöre)", lambda: self.export_all_pages_images("png")),
            None,
            ("phone", "Telefona gönder (QR)…", self.open_share_send),
            ("cloud", "Bulut klasörüne kaydet…", self.share_cloud),
            ("folder_open", "Dosya konumunu aç", self.share_reveal),
            None,
            ("project", "Projeyi kaydet (JSON)", self.save_project),
        ):
            if entry is None:
                self.export_menu.addSeparator()
                continue
            icon_name, text, slot = entry
            if icon_name == "phone" and appinfo.KURUMSAL:
                continue
            self._doc_controls.append(self.export_menu.addAction(icon(icon_name), text, slot))
        self._menus = [("Dosya", m_file), ("Düzenle", m_edit), ("Görünüm", m_view),
                       ("Belge", m_doc), ("Form", m_form), ("İmza", m_sign), ("Yardım", m_help)]
        return self._menus

    def full_menu(self) -> bool:
        return str(self.settings.value("ui/full_menu", "false")).lower() == "true"

    def fill_main_menu(self):
        """☰ menüsü: sade (günlük işler + "Tüm komutlar") ya da yedi menünün hepsi. Eylemler ortaktır, komut kaybolmaz."""
        for m in (self.main_menu, self.all_menu):         # clear() alt menüleri de siler
            for a in m.actions():
                m.removeAction(a)
        full = self.full_menu()
        for _title, menu in self._menus:
            (self.main_menu if full else self.all_menu).addMenu(menu)
        if full:
            return
        found = {}

        def walk(menu):
            for a in menu.actions():
                found.setdefault(a.text(), a)
                if a.menu() is not None:
                    walk(a.menu())

        for _title, menu in self._menus:
            walk(menu)
        for text in SIMPLE_MENU:
            if text is None:
                self.main_menu.addSeparator()
            else:
                self.main_menu.addAction(found[text])
        self.main_menu.addSeparator()
        self.main_menu.addMenu(self.all_menu)
        self.main_menu.addAction(found["Ayarlar…"])

    # -- üst çubuk ----------------------------------------------------------
    def _build_top_bar(self):
        bar = QFrame()
        bar.setObjectName("topbar")
        bar.setFixedHeight(50)
        h = QHBoxLayout(bar)
        h.setContentsMargins(12, 0, 10, 0)
        h.setSpacing(2)

        self._logo = QLabel()
        h.addWidget(self._logo)
        h.addSpacing(6)
        self._brand = QLabel("Tuval")
        self._brand.setObjectName("brand")
        h.addWidget(self._brand)
        # yedi menü tek düğmede; her komut arama kutusundan da bulunur
        self.btn_menu = QToolButton()
        self.btn_menu.setObjectName("menuBtn")
        self.btn_menu.setIcon(icon("menu"))
        self.btn_menu.setIconSize(QSize(20, 20))
        self.btn_menu.setToolTip("Menü")
        self.btn_menu.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_menu.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.main_menu = QMenu(self)
        self.all_menu = QMenu("Tüm komutlar", self)
        self.all_menu.setIcon(icon("list"))
        self.btn_menu.setMenu(self.main_menu)
        h.addWidget(self.btn_menu)
        self._build_menus()
        self.fill_main_menu()
        h.addSpacing(4)

        self.btn_desk = QToolButton()
        self.btn_desk.setObjectName("deskBtn")
        self.btn_desk.setIcon(icon("chevron_left", "toggle"))
        self.btn_desk.setIconSize(QSize(18, 18))
        self.btn_desk.setText("Tuval")
        self.btn_desk.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_desk.setToolTip("Tuvale dön (Ctrl+Shift+D)")
        self.btn_desk.setCheckable(True)
        self.btn_desk.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_desk.clicked.connect(lambda _=False: self.toggle_desk())
        h.addWidget(self.btn_desk)
        self.crumb = QWidget()                      # sekme şeridi kapalıyken: açık belgenin adı
        ch = QHBoxLayout(self.crumb)
        ch.setContentsMargins(0, 0, 0, 0)
        ch.setSpacing(0)
        self.lbl_crumb = QLabel("|")
        self.lbl_crumb.setObjectName("pageTotal")
        self.btn_crumb = QToolButton()
        self.btn_crumb.setObjectName("crumbBtn")
        self.btn_crumb.setToolTip("Açık belgeler arasında geçiş (Ctrl+Shift+A)")
        self.btn_crumb.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_crumb.clicked.connect(lambda _=False: self.open_doc_list())
        ch.addWidget(self.lbl_crumb)
        ch.addWidget(self.btn_crumb)
        ch.addStretch(1)
        h.addWidget(self.crumb, 1)

        self.doc_tabbar = DocTabBar()
        self.doc_tabbar.setObjectName("doctabs")
        self.doc_tabbar.setTabsClosable(False)      # kapatma düğmesini DocTabBar çizer (tutarlı yer/boyut)
        self.doc_tabbar.setExpanding(False)
        self.doc_tabbar.setMovable(True)
        self.doc_tabbar.setDrawBase(False)
        self.doc_tabbar.setDocumentMode(True)
        self.doc_tabbar.setElideMode(Qt.TextElideMode.ElideMiddle)
        self.doc_tabbar.setUsesScrollButtons(True)
        self.doc_tabbar.currentChanged.connect(self._on_tab_changed)
        self.doc_tabbar.tabCloseRequested.connect(self.close_session)
        self.doc_tabbar.tabBarClicked.connect(self._on_tab_clicked)
        self.doc_tabbar.tabMoved.connect(self._on_tab_moved)
        self.doc_tabbar.dropped.connect(self._on_tab_dropped)
        self._grab_state = None
        self.doc_tabbar.grabbed.connect(self._on_tab_grabbed)
        self.doc_tabbar.draggedOut.connect(self._on_tab_dragged_out)
        self.doc_tabbar.droppedOut.connect(self._on_tab_dropped_out)
        self.doc_tabbar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.doc_tabbar.customContextMenuRequested.connect(self._on_doctab_context_menu)
        h.addWidget(self.doc_tabbar, 4)
        self._find_gap = QWidget()
        h.addWidget(self._find_gap, 1)
        self.btn_find = QPushButton(icon("search"), "  Ne yapmak istiyorsunuz?")
        self.btn_find.setObjectName("findBox")
        self.btn_find.setIconSize(QSize(18, 18))
        self.btn_find.setMinimumWidth(180)
        self.btn_find.setMaximumWidth(430)
        self.btn_find.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.btn_find.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_find.setToolTip("Bütün komutlarda ara: filigran, parola, birleştir… (Ctrl+K)")
        self.btn_find.clicked.connect(lambda _=False: self.open_palette())
        fh = QHBoxLayout(self.btn_find)
        fh.setContentsMargins(0, 0, 14, 0)
        fh.addStretch(1)
        key = QLabel("Ctrl K")
        key.setObjectName("findKey")
        key.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        fh.addWidget(key)
        self._find_key = key
        h.addWidget(self.btn_find, 4)
        self._find_gap2 = QWidget()
        h.addWidget(self._find_gap2, 1)
        self.btn_doclist = self._icon_button("list", "Açık belgeler (Ctrl+Shift+A)", self.open_doc_list)
        self.btn_doclist.setVisible(False)
        h.addWidget(self.btn_doclist)
        self.doc_tabbar.setVisible(False)
        h.addSpacing(8)

        self.btn_read = self.make_read_button()
        h.addWidget(self.btn_read)
        h.addSpacing(4)
        self.btn_export = QToolButton()
        self.btn_export.setObjectName("secondaryTb")
        self.btn_export.setToolTip("Sıkıştırarak, resim olarak ya da filigranlı kaydet")
        self.btn_export.setIcon(icon("download"))
        self.btn_export.setIconSize(QSize(18, 18))
        self.btn_export.setText("Dışa aktar")
        self.btn_export.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.btn_export.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_export.setMenu(self.export_menu)
        self.btn_export.setCursor(Qt.CursorShape.PointingHandCursor)
        h.addWidget(self.btn_export)
        h.addSpacing(4)

        self.btn_drag = DragOutButton(self.export_for_drag)
        self.btn_drag.setObjectName("barBtn")
        self.btn_drag.setIcon(icon("file"))
        self.btn_drag.setIconSize(QSize(20, 20))
        self.btn_drag.setFixedSize(34, 34)
        self.btn_drag.setToolTip("Belgeyi tutup sürükleyin: e-posta penceresine (ek), klasöre ya da masaüstüne bırakın. "
                                 "İşaretler dahil bir kopya verilir; özgün dosya değişmez.")
        h.addWidget(self.btn_drag)
        h.addSpacing(4)
        self.btn_save = QPushButton(icon("save", "on_accent"), "Kaydet")
        self.btn_save.setObjectName("primary")
        self.btn_save.setIconSize(QSize(18, 18))
        self.btn_save.setToolTip("Belgeyi bulunduğu dosyanın üzerine kaydeder (Ctrl+S). Özgün dosyayı korumak için Dosya › Dışa aktar › Kopya olarak kaydet")
        self.btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save.clicked.connect(self.save_document)
        h.addWidget(self.btn_save)
        self._doc_controls += [self.btn_export, self.btn_save, self.btn_drag, self.btn_read]
        self.btn_theme_top = self._icon_button("moon", "Koyu temaya geç", self.toggle_theme)
        h.addWidget(self.btn_theme_top)
        return bar

    # -- sol: ikon şeridi + kayan panel ------------------------------------------
    def _build_side_panel(self):
        side = SidePanel()

        self.thumb_list = QListWidget()
        self.thumb_list.setObjectName("thumbs")
        self.thumb_list.setItemDelegate(ThumbnailDelegate(self.thumb_list))
        self.thumb_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.thumb_list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.thumb_list.verticalScrollBar().setSingleStep(24)
        self.thumb_list.setMouseTracking(True)
        self.thumb_list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.thumb_list.currentRowChanged.connect(self._on_thumb_selected)
        self._thumb_gen = 0
        self._thumb_tasks: list = []
        self._thumb_timer = QTimer(self)
        self._thumb_timer.setSingleShot(True)
        self._thumb_timer.timeout.connect(self._load_visible_thumbs)
        self.thumb_list.verticalScrollBar().valueChanged.connect(lambda _v: self._thumb_timer.start(60))
        self.thumb_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.thumb_list.customContextMenuRequested.connect(self._on_thumb_context_menu)
        # genişlik değişince (panel açılıp kapanınca) satır yükseklikleri yeniden hesaplansın
        self.thumb_list.viewport().installEventFilter(self)
        side.add_page("pages", "grid", "Sayfalar", self.thumb_list)

        self.toc_tree = QTreeWidget()
        self.toc_tree.setHeaderHidden(True)
        self.toc_tree.itemClicked.connect(self._on_toc_item_clicked)
        side.add_page("toc", "list", "İçindekiler", self._build_toc_page())

        search_widget = QWidget()
        search_widget.setObjectName("panelBody")
        sv = QVBoxLayout(search_widget)
        sv.setContentsMargins(10, 4, 10, 10)
        sv.setSpacing(8)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Belgede ara… (Enter)")
        self.search_edit.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.returnPressed.connect(self.run_search)
        sv.addWidget(self.search_edit)
        srow = QHBoxLayout()
        self.btn_search = QPushButton(icon("search"), "Bul")
        self.btn_search.setObjectName("secondary")
        self.btn_search.clicked.connect(self.run_search)
        self.btn_search_prev = self._icon_button("chevron_up", "Önceki eşleşme", self.goto_prev_search_hit)
        self.btn_search_next = self._icon_button("chevron_down", "Sonraki eşleşme", self.goto_next_search_hit)
        srow.addWidget(self.btn_search, 1)
        srow.addWidget(self.btn_search_prev)
        srow.addWidget(self.btn_search_next)
        sv.addLayout(srow)
        self.lbl_search_status = QLabel("")
        self.lbl_search_status.setObjectName("hint")
        sv.addWidget(self.lbl_search_status)
        self.search_results_list = QListWidget()
        self.search_results_list.itemClicked.connect(self._on_search_result_clicked)
        sv.addWidget(self.search_results_list, 1)
        side.add_page("search", "search", "Ara", search_widget)
        self._doc_controls += [self.btn_search, self.btn_search_prev, self.btn_search_next,
                               self.search_edit]

        side.add_page("layers", "layers", "Bu sayfadaki işaretler", self._build_layers_tab(), "İşaretler")

        self.comments = CommentsPanel()
        self.comments.gotoRequested.connect(self._on_comment_goto)
        self.comments.editRequested.connect(lambda _p, ann: self.edit_note(ann))
        self.comments.replyRequested.connect(lambda _p, ann: self.reply_note(ann))
        self.comments.toggleRequested.connect(lambda _p, ann: self.toggle_note_done(ann))
        self.comments.deleteRequested.connect(lambda p, ann: self._delete_annotation_by_ref(ann, p))
        self.comments.exportRequested.connect(self.export_comments)
        side.add_page("comments", "comment", "Yorumlar", self.comments)

        self.forms_panel = FormsPanel()
        self.forms_panel.gotoRequested.connect(self._on_form_goto)
        self.forms_panel.propsRequested.connect(self.edit_form_field)
        self.forms_panel.deleteRequested.connect(self.delete_form_field)
        self.forms_panel.resetRequested.connect(self.reset_form)
        self.forms_panel.recalcRequested.connect(self.recalculate_form)
        self.forms_panel.newRequested.connect(lambda: self._tool_shortcut("form"))
        self.forms_panel.highlightToggled.connect(lambda _v: self._refresh_form_overlay())
        side.add_page("forms", "form", "Formlar", self.forms_panel)

        side.set_width("pages", 184)
        side.pageChanged.connect(lambda k: setattr(self, "_last_side_page", k) if k else None)
        side.show_page("pages", animate=False)
        return side

    def _toggle_side_panel(self):
        if self.side.is_open():
            self.side.collapse()
        else:
            self.side.show_page(self._last_side_page or "pages")

    # -- orta: normal görünüm / karşılaştırma ---------------------------------
    def _build_canvas_stack(self):
        self.main_view = self.view = PDFView(self.state, self.threadpool)
        self.view.setViewportMargins(0, 0, 0, CANVAS_BOTTOM_INSET)

        self.pane_left = ComparePane(lambda: self.sessions, self.state, self.threadpool)
        self.pane_right = ComparePane(lambda: self.sessions, self.state, self.threadpool)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        for pane in self._panes():
            splitter.addWidget(pane)
            pane.view.pressed.connect(lambda p=pane: self._activate_pane(p))
            pane.sessionChosen.connect(self._on_pane_session)
            pane.pageStep.connect(self._on_pane_step)
            pane.fitRequested.connect(lambda p: (self._activate_pane(p), self.fit_page()))
        splitter.setChildrenCollapsible(False)
        for v in self._views():
            self._wire_view(v)
        compare_wrap = QWidget()
        compare_wrap.setObjectName("compareWrap")
        cw = QVBoxLayout(compare_wrap)
        cw.setContentsMargins(8, 8, 8, CANVAS_BOTTOM_INSET)
        cw.addWidget(splitter)

        self.canvas_stack = QStackedWidget()
        self.canvas_stack.addWidget(self.main_view)    # index 0
        self.canvas_stack.addWidget(compare_wrap)      # index 1
        return self.canvas_stack

    # -- yüzen çubuklar ------------------------------------------------------------
    def _build_overlays(self):
        ws = self.workspace
        self.capsule = FloatingBar(ws, "capsule", margins=(6, 6, 6, 6), spacing=2)
        self.group_buttons: Dict[str, QToolButton] = {}

        def dock_button(ico, text, tip):
            b = QToolButton()
            b.setObjectName("toolbtn")
            b.setIcon(icon(ico))
            b.setIconSize(QSize(22, 22))
            b.setText(text)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            return self.capsule.add(b)

        info = {t[0]: t for t in TOOLS}
        for gkey, label, ico, keys in TOOL_GROUPS:
            tip = f"<b>{label}</b><br>" + "<br>".join(
                f"{info[k][1] + ': ' if len(keys) > 1 else ''}{info[k][3]} &nbsp;<b>{TOOL_KEYS[k]}</b>" for k in keys)
            b = dock_button(ico, label, tip)
            b.setCheckable(True)
            if gkey == "add":
                self.add_menu = QMenu(b)
                for k in keys:
                    if k == "crop":
                        self.add_menu.addSeparator()
                    a = self.add_menu.addAction(icon(info[k][2]), f"{info[k][1]}\t{TOOL_KEYS[k]}",
                                                lambda k=k: self._tool_shortcut(k))
                    if k == "form":
                        self.act_form_tool = a
                self.add_menu.aboutToHide.connect(self._sync_tool_buttons)
                b.clicked.connect(lambda _=False: self._open_add_menu())
            else:
                b.clicked.connect(lambda _=False, g=gkey, ks=keys: self._tool_shortcut(self._last_variant.get(g, ks[0])))
            self.group_buttons[gkey] = b
            self._tool_buttons += [(k, b) for k in keys]
        self.btn_select = self.group_buttons["select"]
        self.capsule.add_separator()
        self.btn_undo = dock_button("undo", "Geri al", "Geri al (Ctrl+Z)")
        self.btn_undo.clicked.connect(lambda _=False: self.act_undo.trigger())
        self.btn_redo = dock_button("redo", "Yinele", "Yinele (Ctrl+Y)")
        self.btn_redo.clicked.connect(lambda _=False: self.act_redo.trigger())
        for b, sig in ((self.btn_undo, self.undo_group.canUndoChanged), (self.btn_redo, self.undo_group.canRedoChanged)):
            b.setEnabled(False)
            sig.connect(b.setEnabled)

        self.prop_bar = FloatingBar(ws, "propBar", margins=(10, 6, 10, 6), spacing=12)
        self.variant_bars: Dict[str, QWidget] = {}      # aracın çeşitleri: Kalem | Çizgi | Dörtgen | Oval gibi
        self._variant_buttons: Dict[str, QPushButton] = {}
        for gkey, _label, _ico, keys in TOOL_GROUPS:
            if len(keys) < 2 or gkey == "add":
                continue
            seg = QWidget()
            sh = QHBoxLayout(seg)
            sh.setContentsMargins(0, 0, 0, 0)
            sh.setSpacing(3)
            for k in keys:
                b = QPushButton(icon(info[k][2], "toggle"), info[k][1])
                b.setCheckable(True)
                b.setObjectName("segBtn")
                b.setIconSize(QSize(18, 18))
                b.setToolTip(f"{info[k][3]} ({TOOL_KEYS[k]})")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _=False, k=k: self._tool_shortcut(k))
                sh.addWidget(b)
                self._variant_buttons[k] = b
            self.variant_bars[gkey] = self.prop_bar.add(seg)
        self.prop_bar.add(self._build_properties_stack())

        self._build_view_bar()
        self.status = StatusPill(ws)

        self.sel_bar = FloatingBar(ws, "miniBar", margins=(4, 4, 4, 4))
        # yalnızca resim / damga / imza seçiliyken görünen düğmeler
        self._img_bar_widgets = [
            self.sel_bar.add_button("rotate_ccw", "Resmi tersine döndür (90°)",
                                    lambda: self._sel_image_op("ccw")),
            self.sel_bar.add_button("rotate_cw", "Resmi saat yönünde döndür (90°)",
                                    lambda: self._sel_image_op("cw")),
            self.sel_bar.add_button("flip_h", "Yatay çevir", lambda: self._sel_image_op("flip_h")),
            self.sel_bar.add_button("flip_v", "Dikey çevir", lambda: self._sel_image_op("flip_v")),
            self.sel_bar.add_separator(),
        ]
        self._text_bar_widgets = [
            self.sel_bar.add_button("edit_text", "Yazıyı düzenle (çift tık)",
                                    lambda: self.edit_text_annotation(self._sel_ann)),
            self.sel_bar.add_separator(),
        ]
        self._mark_bar_widgets = [
            self.sel_bar.add_button("comment", "Açıklama yaz", lambda: self.edit_mark_comment(self._sel_ann)),
            self.sel_bar.add_separator(),
        ]
        self._link_bar_widgets = [
            self.sel_bar.add_button("link", "Bağlantıya git (Ctrl+tık)", lambda: self.follow_link(0, self._sel_ann)),
            self.sel_bar.add_button("edit_text", "Hedefi değiştir", lambda: self.edit_link(
                self._sel_ann, self.view.page_of_annotation(self._sel_ann))),
            self.sel_bar.add_separator(),
        ]
        self.sel_bar.add_button("bring_front", "En öne getir", lambda: self._sel_zorder(True))
        self.sel_bar.add_button("send_back", "En arkaya gönder", lambda: self._sel_zorder(False))
        self.sel_bar.add_separator()
        self.sel_bar.add_button("trash", "Sil (Del)", self.delete_selected, role="danger")
        self.sel_bar.hide()
        self._sel_ann = None
        self._build_text_bar()

        self.page_bar = FloatingBar(ws, "miniBar", margins=(4, 4, 4, 4))
        hp = lambda: self._hover_page  # noqa: E731
        self.page_bar.add_button("rotate_ccw", "Saatin tersine döndür", lambda: self._rotate_page(hp(), -90))
        self.page_bar.add_button("rotate_cw", "Saat yönünde döndür", lambda: self._rotate_page(hp(), 90))
        self.page_bar.add_separator()
        self.page_bar.add_button("file_plus", "Sonrasına boş sayfa ekle", lambda: self._insert_blank_page(hp() + 1))
        self.page_bar.add_button("file_copy", "Sayfayı kopyala", lambda: self._duplicate_page(hp()))
        self.page_bar.add_separator()
        self.page_bar.add_button("trash", "Sayfayı sil", lambda: self._delete_page(hp()), role="danger")
        self.page_bar.hide()
        self.page_bar.installEventFilter(self)
        self._hover_page = -1
        self._page_bar_timer = QTimer(self)
        self._page_bar_timer.setSingleShot(True)
        self._page_bar_timer.setInterval(300)
        self._page_bar_timer.timeout.connect(self._maybe_hide_page_bar)

    # -- alt durum çubuğu -------------------------------------------------------
    def _build_properties_stack(self):
        self.prop_stack = QStackedWidget()

        def page(*rows):
            """Yatay özellik çubuğu sayfası. İpucu etiketleri çubuğa eklenmez;
            sondaki (i) düğmesinin ipucunda gösterilir (kontrol yoksa satır içi)."""
            w = QWidget()
            w.setObjectName("propPage")
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(14)
            title = QLabel()
            title.setObjectName("propTitle")
            h.addWidget(title)
            sep = QFrame()
            sep.setObjectName("barSep")
            sep.setFixedSize(1, 22)
            h.addWidget(sep)
            hints, warn, controls = [], False, 0
            for r in rows:
                if isinstance(r, QLabel) and r.objectName() in ("hint", "hintWarn"):
                    hints.append(r.text())
                    warn = warn or r.objectName() == "hintWarn"
                    continue
                h.addWidget(r)
                controls += 1
            if hints and controls == 0:
                inline = QLabel(hints[0].replace("\n", " "))
                inline.setObjectName("hint")
                inline.setWordWrap(True)
                inline.setMaximumWidth(520)
                h.addWidget(inline)
                hints = hints[1:]
            if hints:
                info = InfoButton("<br><br>".join(t.replace("\n", "<br>") for t in hints))
                info.setObjectName("barBtn")
                info.setIcon(icon("warning" if warn else "info", "accent" if not warn else "default"))
                info.setIconSize(QSize(18, 18))
                info.setFixedSize(30, 30)
                info.setToolTip("<br><br>".join(t.replace("\n", "<br>") for t in hints))
                h.addWidget(info)
            w.title_label, w.title_sep = title, sep
            return w

        idx = 0
        self.prop_stack.addWidget(page(
            self._hint("Ögeyi sürükleyerek taşıyabilirsiniz. Seçince "
                      "çıkan 8 kulptan yeniden boyutlandırabilirsiniz.\n"
                      "Silmek için Del tuşuna basın ya da üzerinde sağ tıklayın."),
        ))
        self._tool_pages["select"] = idx; idx += 1

        self.prop_stack.addWidget(page(
            *self._build_text_page_rows(),
            self._hint("Sayfada bir noktaya tıklayıp doğrudan yazın; bitirmek için dışarı tıklayın ya da "
                       "Esc'ye basın. Mevcut bir yazıyı düzenlemek için Yazı aracıyla tıklayın ya da Seç "
                       "aracıyla çift tıklayın.\nSeçili metnin biçimi bu çubuktan değişir. Kutuyu içinden "
                       "tutup taşıyın; yan kulplar satır genişliğini, köşeler puntoyu değiştirir."),
        ))
        self._tool_pages["text"] = idx; idx += 1

        self.prop_stack.addWidget(page(
            self._combo_row("Seçim", [("Satır", "line"), ("Paragraf", "block")],
                            lambda v: self._set_edit_mode(v)),
            self._checkbox_row("Taranmış sayfa (OCR kullan)", "edit_force_ocr",
                               "Sayfada gerçek metin olsa bile OCR ile okur"),
            self._hint("Sayfadaki mavi kutulardan birine tıklayın: metin açılan pencerede "
                      "düzenlenir. Eski metin silinir, yerine yenisi yazılır. Sayfada gerçek "
                      "metin varsa doğrudan o okunur (font, punto ve renk dahil); taranmış "
                      "(resim) sayfalarda OCR otomatik devreye girer (Türkçe + İngilizce)."),
        ))
        self._tool_pages["edit"] = idx; idx += 1

        self.prop_stack.addWidget(page(
            self._mark_colors("Renk", "stroke_color"),
            self._mark_slider("Kalınlık", 1, 30, "pen_width"),
            self._mark_slider("Opaklık", 10, 100, "pen_opacity", True),
            self._hint("Çizgi otomatik olarak yumuşatılır. Çizdikten sonra Seç aracıyla tıklarsanız rengini ve "
                       "kalınlığını yine bu çubuktan değiştirebilirsiniz."),
        ))
        self._tool_pages["ink"] = idx; idx += 1

        self.prop_stack.addWidget(page(
            self._mark_colors("Renk", "stroke_color"),
            self._mark_slider("Kalınlık", 1, 20, "pen_width"),
            self._line_ends_row(),
            self._mark_combo("Desen", "line_dash", [("Düz", ""), ("Kesik", "dash"), ("Noktalı", "dot")]),
            self._mark_slider("Opaklık", 10, 100, "pen_opacity", True),
            self._hint("Shift: 45° açı kilidi."),
        ))
        self._tool_pages["line"] = idx; idx += 1

        self.prop_stack.addWidget(page(
            *self._measure_rows(),
            self._hint("Uzunluk: iki nokta arasında sürükleyin (Shift: 45° kilidi).\nAlan: köşelere tıklayın, çift tıklayarak "
                       "ya da ilk köşeye tıklayarak bitirin; Esc vazgeçer.\nSonuç yalnız planın ölçeği doğru ayarlanmışsa "
                       "gerçek değeri verir. Ölçek değişince belgedeki bütün ölçümler yenilenir."),
        ))
        self._tool_pages["measure"] = idx; idx += 1

        shape_page = page(
            self._mark_colors("Dolgu", "fill_color", dots=False, allow_none=True),
            self._mark_slider("Dolgu opaklığı", 5, 100, "fill_opacity", True),
            self._mark_colors("Kenar", "stroke_color"),
            self._mark_slider("Kalınlık", 0, 15, "pen_width"),
            self._mark_combo("Desen", "shape_dash", [("Düz", ""), ("Kesik", "dash"), ("Noktalı", "dot")]),
            self._hint("Sadece görsel bir katmandır; altındaki metin "
                      "silinmez. Kalıcı gizleme için 'Gizle' aracını kullanın.", warn=True),
        )
        self.prop_stack.addWidget(shape_page)
        self._tool_pages["rect"] = idx
        self._tool_pages["oval"] = idx
        idx += 1

        self.prop_stack.addWidget(page(
            self._mark_colors("Renk", "hl_color"),
            self._mark_slider("Opaklık", 10, 100, "hl_opacity", True),
            *self._tool_only(
                self._slider_row("Bant", 4, 40, int(self.state.hl_thickness),
                                 lambda v: setattr(self.state, "hl_thickness", float(v))),
                self._checkbox_row("Yazıyı izle", "snap", "Kapalıyken yazıya bakmadan düz bir bant çizer")),
            self._hint("Yazının üzerinden sürükleyin: seçim kelime kelime ilerler, birden çok satıra yayılabilir.\n"
                       "Yazı olmayan yerde Bant kalınlığında düz bir şerit çizilir. Shift: yazıyı izlemeyi geçici kapatır."),
            self._hint("Bu yalnız bir işarettir; altındaki metin silinmez.", warn=True),
        ))
        self._tool_pages["highlight"] = idx; idx += 1

        self.prop_stack.addWidget(page(
            self._mark_colors("Renk", "mark_color"),
            self._hint("Yazının üzerinden sürükleyin: seçtiğiniz kelimelerin altı ya da üstü çizilir. "
                       "Seçim birden çok satıra yayılabilir."),
        ))
        self._tool_pages["underline"] = self._tool_pages["strike"] = idx; idx += 1

        self.prop_stack.addWidget(page(
            self._hint("Tıklanabilir olacak alanı çizin; sonra gidilecek sayfayı ya da adresi yazın."),
        ))
        self._tool_pages["link"] = idx; idx += 1

        self.redact_opts = RedactOptions(self, inline=True)
        self._text_labels += self.redact_opts.captions
        self.chk_redact_final = QCheckBox("Nihai görünüm")
        self.chk_redact_final.setToolTip("Tam dolgu, kenarsız. Yalnız ekrandaki görünümü değiştirir; dışa aktarılan PDF her zaman tam dolgudur.")
        self.chk_redact_final.setChecked(RedactionAnnotation.final_view)
        self.chk_redact_final.toggled.connect(self.set_redact_final_view)
        self._text_labels.append(self.chk_redact_final)        # dar çubukta gizli; Görünüm menüsünde de var
        redact_warn = QLabel("Kaydedince altındaki metin silinir")
        redact_warn.setObjectName("redactWarn")
        self.prop_stack.addWidget(page(
            self.redact_opts,
            self._color_row("Özel renk", "redact_color"),
            self.chk_redact_final,
            self._batch_button(),
            self._checkbox_row("Tüm sayfalarda", "repeat_pages",
                               "Aynı şablonlu belgelerde: çizdiğiniz kutu diğer sayfalarda aynı konuma da konur"),
            redact_warn,
            self._hint("Kaydedince altındaki metin ve resim PDF'ten KALICI silinir. Düzenlerken kutu "
                       "yumuşak (yarı saydam) görünür; çıktıda tam dolgudur. Dikkatli çizin.", warn=True),
        ))
        self._tool_pages["redact"] = idx; idx += 1

        self.prop_stack.addWidget(page(
            self._combo_row("Biçim", [("Bulanık", "blur"), ("Mozaik", "pixel")],
                            lambda v: setattr(self.state, "blur_mode", v)),
            self._batch_button(),
            self._checkbox_row("Tüm sayfalarda", "repeat_pages",
                               "Aynı şablonlu belgelerde: çizdiğiniz alan diğer sayfalarda aynı konuma da konur"),
            self._slider_row("Güç", 2, 40, int(self.state.blur_strength),
                             lambda v: setattr(self.state, "blur_strength", float(v))),
            self._hint("Bir alanı sürükleyip bırakın. Dışa aktarırken alan görüntü olarak "
                      "bulanıklaştırılır ve altındaki metin PDF'ten KALICI silinir; mavi "
                      "taralı kutu yalnızca düzenleme sırasında görünür. Okunmaması şart olan "
                      "veriler için yine de 'Karart' aracı daha güvenlidir.", warn=True),
        ))
        self._tool_pages["blur"] = idx; idx += 1

        self.prop_stack.addWidget(page(
            self._slider_row("Opaklık", 5, 100, int(self.state.image_opacity * 100),
                             lambda v: setattr(self.state, "image_opacity", v / 100.0), "%"),
            self._checkbox_row("En-boy oranını koru", "image_keep_aspect"),
            self._hint("Sayfada bir dikdörtgen çizerek resmin yerleştirileceği "
                      "alanı belirleyin; ardından dosya/pano seçim penceresi açılır.\n\n"
                      "Yeniden boyutlandırırken: varsayılan oran KORUNUR, "
                      "Shift basılıyken SERBEST olur.\n\n"
                      "Yerleştirdikten sonra Seç aracıyla tıklayın: çıkan çubuktan "
                      "resmi döndürebilir ya da çevirebilirsiniz."),
        ))
        self._tool_pages["image"] = idx; idx += 1

        start_spin = QSpinBox()
        start_spin.setRange(1, 9999)
        start_spin.setToolTip("Numaralandırmanın başlayacağı sayı")
        start_spin.setValue(int(self.state.number_start))
        start_spin.valueChanged.connect(self._on_number_start_changed)
        self.lbl_next_number = QLabel("Sıradaki: 1")
        self.lbl_next_number.setObjectName("nextNumber")
        reset_btn = QPushButton(icon("reset"), "Sayacı Sıfırla")
        reset_btn.setObjectName("secondary")
        reset_btn.setToolTip("Sayacı sıfırla")
        reset_btn.clicked.connect(self.reset_number_counter)
        self._long_buttons.append((reset_btn, reset_btn.text()))

        self.chk_pair = QCheckBox("Eşleştir modu (karşılaştırmada)")
        self.chk_pair.setToolTip("Açıkken: bir panele koyduğun numarayı diğer "
                                 "panele de aynı numara/renkle koyabilirsin.")
        self.chk_pair.toggled.connect(self._on_pair_toggled)
        reset_pair_btn = QPushButton(icon("reset"), "Eşleştirme Sayacını Sıfırla")
        reset_pair_btn.setObjectName("secondary")
        reset_pair_btn.clicked.connect(self.reset_pair_counter)
        self._pair_widgets = (self.chk_pair, reset_pair_btn)     # yalnız yan yana görünümde

        self.prop_stack.addWidget(page(
            self._spin_row("İlk", start_spin),
            self._slider_row("Punto", 8, 60, int(self.state.number_size),
                             lambda v: setattr(self.state, "number_size", float(v))),
            self._mark_colors("Renk", "number_color", dots=False),
            self._checkbox_row("Farklı renkler", "number_multicolor", "Her numara kendi rengini alır"),
            self.lbl_next_number,
            reset_btn,
            self._hint("Sayfaya tıkladıkça sıradaki numara yerleştirilir ve "
                      "sayaç otomatik artar. 'Farklı renkler' açıkken "
                      "her sayı HER ZAMAN aynı rengi alır (altın açı)."),
            self.chk_pair,
            reset_pair_btn,
            self._hint("Eşleştir modu — İKİ PDF karşılaştırırken:\n"
                      "1) Bir panele numara koy.\n2) Diğer panele koy: aynı numara/renk.\n"
                      "3) Sayaç kendiliğinden artar."),
        ))
        self._tool_pages["number"] = idx; idx += 1

        self.stamp_combo = QComboBox()
        self.stamp_combo.setIconSize(QSize(104, 26))
        self.stamp_combo.setMinimumWidth(150)
        self.stamp_combo.setToolTip("Basılacak damga")
        self._fill_stamp_combo()
        self.chk_stamp_sub = QCheckBox("Ad ve tarih")
        self.chk_stamp_sub.setChecked(str(self.settings.value("stampSub", "true")).lower() != "false")
        self.chk_stamp_sub.toggled.connect(lambda v: (self.settings.setValue("stampSub", bool(v)),
                                                      self.stamp_name.setEnabled(v)))
        import getpass
        self.stamp_name = QLineEdit(str(self.settings.value("author", "") or getpass.getuser()))
        self.stamp_name.setPlaceholderText("Ad Soyad")
        self.stamp_name.setFixedWidth(130)
        self.stamp_name.setEnabled(self.chk_stamp_sub.isChecked())
        self.stamp_name.editingFinished.connect(
            lambda: self.settings.setValue("author", self.stamp_name.text().strip()))
        self.chk_stamp_slant = QCheckBox("Eğik")
        self.chk_stamp_slant.setChecked(str(self.settings.value("stampSlant", "false")).lower() == "true")
        self.chk_stamp_slant.toggled.connect(lambda v: self.settings.setValue("stampSlant", bool(v)))
        btn_lib = QPushButton(icon("stamp"), "Kütüphane…")
        btn_lib.setObjectName("secondary")
        btn_lib.setToolTip("Damga kütüphanesi")
        btn_lib.clicked.connect(self.open_stamp_library)
        self._long_buttons.append((btn_lib, btn_lib.text()))
        self.prop_stack.addWidget(page(
            self.stamp_combo, self.chk_stamp_sub, self.stamp_name, self.chk_stamp_slant, btn_lib,
            self._hint("Sayfada damganın ortalanacağı yere tıklayın. Bastıktan sonra Seç aracıyla "
                      "taşıyıp köşelerinden boyutlandırabilirsiniz. 'Kütüphane…' ile logolu "
                      "kendi damgalarınızı oluşturabilirsiniz."),
        ))
        self._tool_pages["stamp"] = idx; idx += 1

        self.sig_combo = QComboBox()
        self.sig_combo.setIconSize(QSize(110, 32))
        self.sig_combo.setMinimumWidth(150)
        self.sig_combo.setToolTip("Basılacak imza")
        btn_sig_new = QPushButton(icon("plus"), "Yeni imza…")
        btn_sig_new.clicked.connect(self.new_signature)
        btn_sig_del = QPushButton(icon("trash"), "")
        btn_sig_del.setToolTip("Seçili imzayı kütüphaneden sil")
        btn_sig_del.clicked.connect(self.delete_signature)
        self.chk_sig_date = QCheckBox("Tarih ekle")
        self.chk_sig_date.setChecked(str(self.settings.value("signDate", "false")).lower() == "true")
        self.chk_sig_date.toggled.connect(lambda v: self.settings.setValue("signDate", bool(v)))
        self._fill_sig_combo()
        self.sig_combo.currentIndexChanged.connect(
            lambda _i: self.settings.setValue("signId", self.sig_combo.currentData() or ""))
        self.prop_stack.addWidget(page(
            self.sig_combo, btn_sig_new, btn_sig_del, self.chk_sig_date,
            self._hint("İmzanızı bir kez çizin, yazın ya da görselden alın; sonra sayfada imzanın "
                      "ortalanacağı yere tıklayın. Bu görsel (elektronik) imzadır; hukuki geçerli "
                      "dijital imza için İmza › Dijital olarak imzala."),
        ))
        self._tool_pages["sign"] = idx; idx += 1

        self.chk_auto_ocr = QCheckBox("Otomatik OCR (taranmış sayfalar)")
        self.chk_auto_ocr.setChecked(workspace.auto_ocr_enabled())
        self.chk_auto_ocr.toggled.connect(lambda v: (workspace.set_auto_ocr_enabled(v), self.auto_ocr_kick()))
        self.prop_stack.addWidget(page(
            self.chk_auto_ocr,
            self._hint("Metnin üzerinde bir alan sürükleyin; alandaki metin panoya kopyalanır. Taranmış "
                       "PDF ve resimlerde metin otomatik OCR ile okunur (ilk okuma birkaç saniye sürebilir). "
                       "Tüm sayfa: Düzenle › Sayfadaki tüm metni kopyala."),
        ))
        self._tool_pages["copytext"] = idx; idx += 1

        self.prop_stack.addWidget(page(
            self._hint("Bir alan sürükleyip bırakın; açılan pencereden PNG "
                      "olarak kaydedebilir ya da panoya kopyalayabilirsiniz.\n\n"
                      "Bu araç PDF'i DEĞİŞTİRMEZ — yalnızca seçilen bölgeyi "
                      "yüksek çözünürlükte görsel olarak çıkarır."),
        ))
        self._tool_pages["crop"] = idx; idx += 1

        self.prop_stack.addWidget(page(
            self._mark_colors("Not rengi", "note_color", dots=False),
            self._hint("Sayfada notun yerini tıklayın, metni yazın. Notu çift tıklayarak "
                      "düzenleyebilirsiniz. Tüm notlar sol şeritteki 'Yorumlar' panelinde "
                      "listelenir; yanıtlanır ve 'çözüldü' işaretlenir. PDF'e gerçek bir "
                      "not açıklaması olarak yazılır, başka okuyucularda da görünür."),
        ))
        self._tool_pages["note"] = idx; idx += 1

        self._form_kind_row = self._combo_row("Alan türü", [(t, k) for k, t in forms.FIELD_KINDS],
                                              lambda v: setattr(self.state, "form_kind", v))
        self.prop_stack.addWidget(page(
            self._form_kind_row,
            self._checkbox_row("Özellikleri sor", "form_ask",
                               "Kapalıysa alan varsayılan adla hemen oluşturulur"),
            self._hint("Sayfada bir kutu çizin (onay/radyo için tıklamak yeter). Mevcut bir alana "
                      "tıklarsanız özellikleri açılır. Doldurmak için Seç aracıyla alana tıklayın; "
                      "tüm alanlar sol şeritteki 'Formlar' panelinde listelenir."),
        ))
        self._tool_pages["form"] = idx; idx += 1

        for key, idx in self._tool_pages.items():
            pg = self.prop_stack.widget(idx)
            if not pg.title_label.text():
                pg.title_label.setText(TOOL_NAMES[key])
            for ib in pg.findChildren(InfoButton):
                ib.tool = key
                ib.title = f"{TOOL_NAMES[key]} — nasıl kullanılır?"
        return self.prop_stack

    def _build_layers_tab(self):
        self.layers_list = QListWidget()
        self.layers_list.setObjectName("layers")
        self.layers_list.itemClicked.connect(self._on_layer_clicked)
        return self.layers_list

    def _build_shortcuts(self):
        def act(seq, fn):
            a = QAction(self)
            a.setShortcut(QKeySequence(seq))
            a.triggered.connect(fn)
            self.addAction(a)

        for key, letter in TOOL_KEYS.items():
            sc = QShortcut(QKeySequence(letter), self)
            sc.activated.connect(lambda k=key: self._tool_shortcut_key(k))
        esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        esc.activated.connect(self._on_escape)
        def step(d):
            if self._reader_on:
                self.reader_step(d)
            elif self.active_session and not self._desk_on:
                self.goto_page(self.active_session.current_page + d)
        act("Right", lambda: step(1))
        act("Left", lambda: step(-1))
        QShortcut(QKeySequence("Ctrl+G"), self.desk, self._desk_group, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)

    # =====================================================================
    # Tema (renk şeması) + Gece Modu (PDF piksel ters çevirme)
    # =====================================================================
    def _apply_style(self):
        self.setStyleSheet(ui_theme.apply(QApplication.instance(), "dark" if self.dark_mode else "light"))
        t = ui_theme.current()
        for v in self._views():
            v.set_canvas_color(QColor(lightmodes.mode(self.night_mode).canvas if self._reader_on and v is self.view
                                      else t["canvas"]))
        self._logo.setPixmap(logo_pixmap(28, self.devicePixelRatioF()))
        self.btn_theme_top.setIcon(icon("sun" if self.dark_mode else "moon"))
        self.btn_theme_top.setToolTip("Açık temaya geç" if self.dark_mode else "Koyu temaya geç")
        for bar in self.findChildren(FloatingBar):
            bar.refresh_theme()
        self.welcome.refresh_theme()
        for w in self.findChildren(QWidget):
            w.update()

    def _batch_button(self):
        b = QPushButton(icon("file_copy"), "Diğer PDF'lere…")
        b.setObjectName("secondary")
        b.setToolTip("Bu belgedeki sansürü başka PDF'lerde aynı yere uygular (Ctrl+Shift+X)")
        b.clicked.connect(lambda _=False: self.batch_redact())
        self._long_buttons.append((b, b.text()))
        return b

    def _wire_view(self, v):
        """Görünümün sinyallerini bağlar; yalnızca etkin görünümden gelenler işlenir."""
        v.setAcceptDrops(False)
        v.viewport().setAcceptDrops(False)

        def on(signal, slot):
            signal.connect(lambda *a: slot(*a) if v is self.view else None)

        on(v.annotationCreated, self.add_annotation)
        on(v.textRequested, self.on_text_requested)
        on(v.textEditRequested, self.edit_text_annotation)
        v.textEditFinished.connect(self._on_text_edit_finished)
        on(v.numberRequested, self.on_number_requested)
        on(v.stampRequested, self.on_stamp_requested)
        on(v.signRequested, self.on_sign_requested)
        on(v.noteRequested, self.on_note_requested)
        on(v.noteEditRequested, self.edit_note)
        on(v.editTextRequested, self.on_edit_text_requested)
        on(v.cropRequested, self.on_crop_requested)
        on(v.linkRequested, self.on_link_requested)
        on(v.calibrateRequested, self.on_calibrate)
        on(v.linkClicked, self.follow_link)
        on(v.linkMenuRequested, self.show_link_menu)
        v.pressed.connect(self._hide_text_bar)
        v.zoomChanged.connect(lambda _z: self._hide_text_bar())
        v.verticalScrollBar().valueChanged.connect(lambda _v: self._hide_text_bar())
        on(v.textRectRequested, self.on_text_rect_requested)
        on(v.imagePlaceRequested, self.on_image_place_requested)
        v.form_hit = lambda *a: v is self.view and self._form_hit(*a)
        on(v.formFieldClicked, self.on_form_field_clicked)
        on(v.formFieldRequested, self.on_form_field_requested)
        on(v.formFieldEditRequested,
           lambda p, pt: self.edit_form_field(forms.field_at(self._form_fields, p, pt.x(), pt.y())))
        on(v.verticalScrollBar().valueChanged, lambda _v: self._finish_form_editor())
        on(v.zoomChanged, lambda _z: self._finish_form_editor())
        on(v.itemsMoved, self.sync_moved_items)
        on(v.resizeRequested, self.on_resize_requested)
        on(v.contextMenuRequested, self.show_item_context_menu)
        on(v.currentPageChanged, self._on_view_page_changed)
        on(v.zoomChanged, self._sync_zoom_slider)
        on(v.selectionAnnotationChanged, self._on_selection_ann)
        on(v.hoveredPageChanged, self._on_hover_page)
        on(v.zoomChanged, lambda _z: self._place_floating())
        on(v.verticalScrollBar().valueChanged, lambda _v: self._place_floating())
        on(v.horizontalScrollBar().valueChanged, lambda _v: self._place_floating())

    # -- sağ alt: sayfa ve yakınlaştırma ----------------------------------------
    def _build_view_bar(self):
        bar = self.view_bar = FloatingBar(self.workspace, "propBar", margins=(5, 5, 5, 5), spacing=0)
        self.btn_compare = QPushButton(icon("close"), "Yan yanayı kapat")
        self.btn_compare.setToolTip("Tek belgeye dön")
        self.btn_compare.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_compare.clicked.connect(lambda _=False: self.act_compare.setChecked(False))
        bar.add(self.btn_compare)
        self.act_compare.toggled.connect(lambda _on: QTimer.singleShot(0, self._layout_overlays))

        def step(d):
            return lambda _=False: self.goto_page(self.active_session.current_page + d) if self.active_session else None
        self.btn_prev = bar.add_button("chevron_left", "Önceki sayfa (←)", step(-1))
        self.page_edit = QLineEdit("0")
        self.page_edit.setObjectName("pageEdit")
        self.page_edit.setFixedWidth(40)
        self.page_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_edit.setValidator(QIntValidator(1, 99999, self))
        self.page_edit.setToolTip("Sayfa numarasını yazıp Enter'a basın")
        self.page_edit.returnPressed.connect(
            lambda: self.goto_page(int(self.page_edit.text() or 1) - 1) if self.active_session else None)
        bar.add(self.page_edit)
        self.lbl_page_total = QLabel("/ 0")
        self.lbl_page_total.setObjectName("pageTotal")
        bar.add(self.lbl_page_total)
        self.btn_next = bar.add_button("chevron_right", "Sonraki sayfa (→)", step(1))
        bar.add_separator()
        self.btn_zoom_out = bar.add_button("minus", "Uzaklaştır (Ctrl -)",
                                           lambda _=False: self.view.animate_zoom(self.view.zoom() / 1.25))
        self.lbl_zoom = QToolButton()
        self.lbl_zoom.setObjectName("zoomBtn")
        self.lbl_zoom.setText("%100")
        self.lbl_zoom.setToolTip("Yakınlaştırma oranı")
        self.lbl_zoom.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.lbl_zoom.setCursor(Qt.CursorShape.PointingHandCursor)
        zmenu = QMenu(self.lbl_zoom)
        zmenu.addAction(icon("fit_width"), "Genişliğe sığdır\tCtrl+2", self.fit_width)
        zmenu.addAction(icon("fit_page"), "Tam sayfa\tCtrl+0", self.fit_page)
        zmenu.addSeparator()
        for pct in (50, 75, 100, 125, 150, 200, 300, 400):
            zmenu.addAction(f"%{pct}", lambda p=pct: self.view.animate_zoom(p / 100.0))
        self.lbl_zoom.setMenu(zmenu)
        bar.add(self.lbl_zoom)
        self.btn_zoom_in = bar.add_button("plus", "Yakınlaştır (Ctrl +)",
                                          lambda _=False: self.view.animate_zoom(self.view.zoom() * 1.25))
        self.btn_fit_page = bar.add_button("fit_page", "Tam sayfa (Ctrl+0)", lambda _=False: self.fit_page())

    def _open_add_menu(self):
        self._sync_tool_buttons()                       # menüden vazgeçilirse önceki araç işaretli kalsın
        b = self.group_buttons["add"]
        self.add_menu.popup(b.mapToGlobal(QPoint(0, -self.add_menu.sizeHint().height() - 8)))

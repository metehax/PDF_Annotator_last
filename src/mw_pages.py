"""
mw_pages.py
===========
Sayfa işlemleri: ekle/sil/çoğalt/taşı/döndür, küçük resim bağlam menüleri.

MainWindow bu mixin'i miras alır; yöntemler `self` üzerinden ana pencerenin durumuna erişir.
"""

from __future__ import annotations

import os

import pymupdf as fitz
from PySide6.QtWidgets import QDialog, QFileDialog, QMenu, QMessageBox

from models import PagesAddCommand, PagesDeleteCommand, PagesReorderCommand, RotatePagesCommand
from ui.icons import icon
from ui.pagetools import RotatePagesDialog


class PagesMixin:
    # =====================================================================
    # Sayfa yönetimi (ekle / sil / kopyala / taşı / döndür)
    # =====================================================================
    def _delete_page(self, idx):
        self._delete_pages([idx])

    def _insert_blank_page(self, idx):
        """`idx` konumuna (o sayfanın ÖNÜNE) boş sayfa ekler; idx = sayfa sayısı ise sona."""
        s = self.active_session
        if not s:
            return
        n = s.pdf.page_count
        idx = max(0, min(idx, n))
        if idx > 0:
            self._blank_after_pages([idx - 1])
            return
        s.undo_stack.beginMacro("Boş Sayfa Ekle")                 # en başa: 1. sayfanın ardına ekleyip öne al
        s.undo_stack.push(PagesAddCommand(s, [0], "blank", on_done=self._structure_cb(s)))
        s.undo_stack.push(PagesReorderCommand(s, [1, 0] + list(range(2, n + 1)), on_done=self._structure_cb(s)))
        s.undo_stack.endMacro()
        self.goto_page(0)
        self.toasts.show("Boş sayfa eklendi.")

    def _duplicate_page(self, idx):
        self._duplicate_pages([idx])

    def _move_page(self, frm, to):
        """`frm` sayfasını, sonuçta `to` konumunda olacak şekilde taşır."""
        s = self.active_session
        if not s:
            return
        n = s.pdf.page_count
        order = [i for i in range(n) if i != frm]
        order.insert(max(0, min(to, n - 1)), frm)
        s.undo_stack.push(PagesReorderCommand(s, order, on_done=self._structure_cb(s)))
        self.goto_page(to)

    def _rotate_current_page(self, delta):
        if self._gallery_on:                       # Görsel Masası açıkken Ctrl+R seçili resimleri döndürür
            self.gallery.rotate_selected(delta)
            return
        if self._pagegrid_on and self.pagegrid.selected_pages():
            self._rotate_pages(self.pagegrid.selected_pages(), delta)
            return
        s = self.active_session
        if not s:
            return
        if self._desk_on:                          # hangi sayfanın döneceği görünmüyor
            self.toasts.show("Sayfa döndürmek için belgeyi açın.")
            return
        self._rotate_page(s.current_page, delta)

    def _rotate_page(self, idx, delta):
        self._rotate_pages([idx], delta)

    def _on_thumb_context_menu(self, pos):
        s = self.active_session
        if not s:
            return
        row = self.thumb_list.indexAt(pos).row()
        if row < 0:
            return
        self._page_menu(row, self.thumb_list.viewport().mapToGlobal(pos))

    def _page_menu(self, row, global_pos):
        s = self.active_session
        if not s:
            return
        sel = self._selected_thumb_pages()
        multi = row in sel and len(sel) > 1          # seçili sayfalardan birine sağ tıklandı
        menu = QMenu(self)
        act_grid = menu.addAction(icon("layers"), "Sayfa Masasında Göster")
        menu.addSeparator()
        act_before = menu.addAction(icon("file_plus"), "Öncesine Boş Sayfa Ekle")
        act_after = menu.addAction(icon("file_plus"), "Sonrasına Boş Sayfa Ekle")
        act_dup = menu.addAction(icon("file_copy"), "Sayfayı Kopyala")
        menu.addSeparator()
        act_up = menu.addAction(icon("arrow_up"), "Yukarı Taşı")
        act_down = menu.addAction(icon("arrow_down"), "Aşağı Taşı")
        menu.addSeparator()
        sfx = f" ({len(sel)} sayfa)" if multi else ""
        act_rot_cw = menu.addAction(icon("rotate_cw"), "Saat Yönünde Döndür" + sfx)
        act_rot_ccw = menu.addAction(icon("rotate_ccw"), "Tersine Döndür" + sfx)
        act_rot_many = menu.addAction(icon("rotate_cw"), "Toplu Döndür…")
        menu.addSeparator()
        act_del = menu.addAction(icon("trash", "danger"), "Sayfayı Sil")
        chosen = menu.exec(global_pos)
        if chosen == act_grid:
            self.open_pagegrid()
            self.pagegrid.select_pages(sel if multi else [row])
        elif chosen == act_before:
            self._insert_blank_page(row)
        elif chosen == act_after:
            self._insert_blank_page(row + 1)
        elif chosen == act_dup:
            self._duplicate_page(row)
        elif chosen == act_up and row > 0:
            self._move_page(row, row - 1)
        elif chosen == act_down and row < s.pdf.page_count - 1:
            self._move_page(row, row + 1)
        elif chosen == act_rot_cw:
            self._rotate_pages(sel if multi else [row], 90)
        elif chosen == act_rot_ccw:
            self._rotate_pages(sel if multi else [row], -90)
        elif chosen == act_rot_many:
            self.open_rotate_pages()
        elif chosen == act_del:
            self._delete_page(row)

    # =====================================================================
    # Sayfa yönetimi (ekle / sil / kopyala / taşı / döndür)
    # =====================================================================
    def _structure_cb(self, s):
        """Sayfa yapısı komutlarının her redo/undo sonrası çağırdığı geri çağrı."""
        def cb(mapping):
            if self._win(s) is not self:
                self._win(s)._structure_cb(s)(mapping)
                return
            self.refresh_doc_tabs()              # değişti mi: geri alma yığını bilir (hepsi geri alınınca temiz)
            if s is not self.active_session:
                return
            self._build_thumbnails()
            self.goto_page(s.current_page)
            if self._pagegrid_on:
                self.pagegrid.refresh(mapping)
        return cb

    def _delete_pages(self, pages):
        s = self.active_session
        if not s:
            return
        n = s.pdf.page_count
        pages = sorted({p for p in pages if 0 <= p < n})
        if not pages:
            return
        if len(pages) >= n:
            QMessageBox.warning(self, "Uyarı", "Tüm sayfalar silinemez; belgede en az bir sayfa kalmalı.")
            return
        s.undo_stack.push(PagesDeleteCommand(s, pages, on_done=self._structure_cb(s)))
        self.goto_page(min(pages[0], s.pdf.page_count - 1))
        self.toasts.show("Sayfa silindi (Ctrl+Z geri alır)." if len(pages) == 1 else
                         f"{len(pages)} sayfa silindi (Ctrl+Z geri alır).")

    def _blank_after_pages(self, pages):
        s = self.active_session
        pages = sorted({p for p in pages if s and 0 <= p < s.pdf.page_count})
        if not pages:
            return
        cmd = PagesAddCommand(s, pages, "blank", on_done=self._structure_cb(s))
        s.undo_stack.push(cmd)
        if self._pagegrid_on:
            self.pagegrid.select_pages(cmd.new_positions)
        else:
            self.goto_page(cmd.new_positions[0])
        self.toasts.show("Boş sayfa eklendi." if len(pages) == 1 else f"{len(pages)} boş sayfa eklendi.")

    def _duplicate_pages(self, pages):
        s = self.active_session
        pages = sorted({p for p in pages if s and 0 <= p < s.pdf.page_count})
        if not pages:
            return
        cmd = PagesAddCommand(s, pages, "dup", on_done=self._structure_cb(s))
        s.undo_stack.push(cmd)
        if self._pagegrid_on:
            self.pagegrid.select_pages(cmd.new_positions)
        else:
            self.goto_page(cmd.new_positions[0])
        self.toasts.show("Sayfa kopyalandı." if len(pages) == 1 else f"{len(pages)} sayfa kopyalandı.")

    def _reorder_pages(self, order, moving):
        s = self.active_session
        if not s or sorted(order) != list(range(s.pdf.page_count)):
            return
        s.undo_stack.push(PagesReorderCommand(s, order, on_done=self._structure_cb(s)))
        if self._pagegrid_on:
            self.pagegrid.select_pages([order.index(m) for m in moving])
        self.toasts.show("Sayfalar taşındı (Ctrl+Z geri alır).")

    # -- Sayfa Masası ---------------------------------------------------------------
    def toggle_pagegrid(self):
        if self._pagegrid_on:
            self.close_pagegrid()
        else:
            self.open_pagegrid()

    def open_pagegrid(self):
        s = self.active_session
        if not s:
            return
        self._back_to_desk = self._desk_on
        self._gallery_on = self._desk_on = False
        self._pagegrid_on = True
        self.pagegrid.set_session(s)
        self.pagegrid.select_pages([s.current_page])
        self._show_center()
        self.pagegrid.list.setFocus()

    def close_pagegrid(self, page=None):
        if not self._pagegrid_on:
            return
        self._pagegrid_on = False
        if self._back_to_desk and page is None:
            self.open_desk()
            return
        self._show_center()
        if page is not None:
            self.goto_page(page)

    def ask_extract_path(self, default: str) -> str:
        path, _ = QFileDialog.getSaveFileName(self, "Seçili Sayfaları Yeni PDF Olarak Kaydet", default, "PDF (*.pdf)")
        return path

    def extract_pages(self, pages):
        s = self.active_session
        pages = sorted({p for p in pages if s and 0 <= p < s.pdf.page_count})
        if not pages:
            return
        label = f"s{pages[0] + 1}" if len(pages) == 1 else f"{len(pages)}_sayfa"
        out_path = self.ask_extract_path(os.path.splitext(s.path)[0] + f"_{label}.pdf")
        if not out_path:
            return
        try:
            annotated = s.pdf._annotated_copy(s.annotations, self.font_ctx, real=True)
            part = fitz.open()
            for p in pages:
                part.insert_pdf(annotated, from_page=p, to_page=p)
            part.save(out_path)
            part.close()
            annotated.close()
            self._toast_saved(f"{len(pages)} sayfa yeni PDF olarak kaydedildi", out_path)
        except Exception as ex:
            QMessageBox.critical(self, "Hata", f"Çıkarılamadı:\n{ex}")

    def _after_layout_change(self, s, rotated=None):
        """Döndürme / kırpma sonrası (yap, geri al, yinele) görünümleri tazeler."""
        self.refresh_doc_tabs()
        if s is not self.active_session:
            self._sync_other_views(s)
            return
        self._build_thumbnails()
        self.view.show_page(s, s.current_page, invert=self.night_mode)
        self._sync_other_views(s)
        self.refresh_layers_panel()
        if rotated is not None and self._pagegrid_on:
            self.pagegrid.refresh(list(range(s.pdf.page_count)), dirty=rotated)

    def _rotate_pages(self, pages, delta):
        """Bir ya da çok sayfayı döndürür; tek adımda geri alınır."""
        s = self.active_session
        pages = sorted({p for p in pages if 0 <= p < (s.pdf.page_count if s else 0)})
        if not s or not pages:
            return
        with_marks = [p for p in pages if s.annotations.get(p)]
        if with_marks:
            txt = ("Bu sayfada işaretler var." if len(pages) == 1 else
                   f"{len(with_marks)} sayfada işaretler var.")
            reply = QMessageBox.question(
                self, "Sayfa Döndür",
                f"{txt} Döndürme sonrası konumları kayabilir.\nDevam edilsin mi?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if reply != QMessageBox.StandardButton.Yes:
                return

        def done():
            self._win(s)._after_layout_change(s, pages)

        s.undo_stack.push(RotatePagesCommand(s, pages, delta, on_done=done))
        if not self._pagegrid_on:
            self.goto_page(pages[0])
        self.toasts.show("Sayfa döndürüldü." if len(pages) == 1 else
                         f"{len(pages)} sayfa döndürüldü (Ctrl+Z geri alır).")

    def _selected_thumb_pages(self):
        return sorted(self.thumb_list.row(i) for i in self.thumb_list.selectedItems())

    def open_rotate_pages(self):
        s = self.active_session
        if not s:
            return
        dlg = RotatePagesDialog(s.pdf.page_count, s.current_page, self._selected_thumb_pages(), self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self._rotate_pages(dlg.pages(), dlg.angle())

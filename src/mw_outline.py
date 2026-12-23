"""
mw_outline.py
=============
İçindekiler paneli (yer imi ekleme, adlandırma, taşıma, silme), not ve vurgu özeti, klasörde arama.

MainWindow bu mixin'i miras alır.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QInputDialog, QMenu, QTreeWidget, QTreeWidgetItemIterator, QVBoxLayout, QWidget

import a11y
import ocr
import outline
from models import TocCommand
from ui.icons import icon

ROW = Qt.ItemDataRole.UserRole + 1


class OutlineMixin:
    # =====================================================================
    # İçindekiler
    # =====================================================================
    def _build_toc_page(self) -> QWidget:
        self._toc_editing = False                      # liste kurulurken / güncellenirken adlandırma sinyali yok sayılır
        self.toc_tree.setEditTriggers(QTreeWidget.EditTrigger.EditKeyPressed)
        self.toc_tree.itemChanged.connect(self._toc_renamed)
        self.toc_tree.currentItemChanged.connect(lambda *_a: self._sync_toc_buttons())
        self.toc_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.toc_tree.customContextMenuRequested.connect(self._toc_menu)
        box = QWidget()
        box.setObjectName("panelBody")
        v = QVBoxLayout(box)
        v.setContentsMargins(8, 2, 8, 8)
        v.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(2)
        self._toc_buttons = {}
        for key, ico, tip, slot in (
                ("add", "bookmark", "Bu sayfaya yer imi ekle", self.toc_add),
                ("up", "arrow_up", "Yukarı taşı", lambda: self._toc_edit(outline.move, -1)),
                ("down", "arrow_down", "Aşağı taşı", lambda: self._toc_edit(outline.move, 1)),
                ("out", "outdent", "Üst düzeye al", lambda: self._toc_edit(outline.indent, -1)),
                ("in", "indent", "Alt başlık yap", lambda: self._toc_edit(outline.indent, 1)),
                ("del", "trash", "Sil", lambda: self._toc_edit(outline.remove))):
            b = self._icon_button(ico, tip, lambda _=False, f=slot: f())
            b.setIconSize(QSize(16, 16))
            row.addWidget(b)
            self._toc_buttons[key] = b
        row.addStretch(1)
        v.addLayout(row)
        v.addWidget(self.toc_tree, 1)
        self._doc_controls.append(self._toc_buttons["add"])
        self._sync_toc_buttons()
        return box

    def _toc_row(self) -> Optional[int]:
        it = self.toc_tree.currentItem()
        return it.data(0, ROW) if it is not None else None

    def _sync_toc_buttons(self) -> None:
        if hasattr(self, "_toc_buttons"):
            on = self._toc_row() is not None
            for k, b in self._toc_buttons.items():
                if k != "add":
                    b.setEnabled(on)

    def _toc(self) -> list:
        s = self.active_session
        with s.pdf.lock:
            return outline.read(s.pdf.doc)

    def _push_toc(self, new: list, select: int, label: str) -> None:
        s = self.active_session
        old = self._toc()
        if new == old:
            return
        s.undo_stack.push(TocCommand(s, old, new, self._on_toc_changed, label))
        self._select_toc(select)

    def _on_toc_changed(self, s) -> None:
        w = self._win(s)
        w._mark_dirty(s)
        if w.active_session is s:
            w._build_toc()

    def _select_toc(self, row: int) -> None:
        it = QTreeWidgetItemIterator(self.toc_tree)
        while it.value() is not None:
            if it.value().data(0, ROW) == row:
                self.toc_tree.setCurrentItem(it.value())
                self.toc_tree.scrollToItem(it.value())
                return
            it += 1

    def _toc_edit(self, op, *args) -> None:
        """Seçili başlığa `outline` işlemini uygular."""
        i = self._toc_row()
        if i is None or self.active_session is None:
            return
        new, at = op(self._toc(), i, *args)
        label = {outline.move: "Yer imini taşı", outline.indent: "Yer imi düzeyi", outline.remove: "Yer imini sil"}.get(op, "İçindekiler")
        self._push_toc(new, at, label)

    def _toc_renamed(self, item, _col) -> None:
        if self._toc_editing or self.active_session is None:
            return
        i, title = item.data(0, ROW), " ".join(item.text(0).split())
        toc = self._toc()
        if i is None or i >= len(toc) or title == toc[i][1]:
            return
        if not title:
            self._build_toc()
            return
        new, at = outline.rename(toc, i, title)
        # düzenleyici kapanmadan liste yeniden kurulmasın
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, lambda: self._push_toc(new, at, "Yer imini adlandır"))

    def ask_toc_title(self, suggestion: str) -> Optional[str]:
        """Testte sahtelenir."""
        text, ok = QInputDialog.getText(self, "Yer imi ekle", f"Sayfa {self.active_session.current_page + 1} için ad:", text=suggestion)
        return text.strip() if ok and text.strip() else None

    def toc_add(self) -> None:
        s = self.active_session
        if s is None:
            return
        with s.pdf.lock:
            try:
                name = outline.suggest_title(s.pdf.doc[s.current_page])
            except Exception:
                name = ""
        title = self.ask_toc_title(name or f"Sayfa {s.current_page + 1}")
        if title:
            new, at = outline.add(self._toc(), title, s.current_page + 1)
            self._push_toc(new, at, "Yer imi ekle")
            self.show_toc_panel()
            self._select_toc(at)

    def show_toc_panel(self) -> None:
        self.side.set_available("toc", True)
        self.side.show_page("toc")

    def toc_from_headings(self) -> None:
        """Büyük yazılı satırlardan içindekiler önerir; var olan liste varsa önce sorar."""
        s = self.active_session
        if s is None:
            return
        with s.pdf.lock:
            toc = a11y._toc_from_headings(a11y.detect_headings(s.pdf.doc))
        if not toc:
            self.toasts.show("Belgede başlık gibi görünen satır bulunamadı.", "info")
            return
        if self._toc() and not self.ask_replace_toc(len(toc)):
            return
        self._push_toc([[*e, None] for e in toc], 0, "İçindekiler oluştur")
        self.show_toc_panel()
        self.toasts.show(f"{len(toc)} başlık bulundu. Adları F2 ile, sırayı üstteki düğmelerle değiştirebilirsiniz.", "success")

    def ask_replace_toc(self, n: int) -> bool:
        from PySide6.QtWidgets import QMessageBox
        return QMessageBox.question(self, "İçindekiler", f"Belgenin içindekiler listesi, bulunan {n} başlıkla değiştirilsin mi?\n"
                                    "Bu işlem geri alınabilir.") == QMessageBox.StandardButton.Yes

    def _toc_menu(self, pos) -> None:
        it = self.toc_tree.itemAt(pos)
        menu = QMenu(self)
        if it is not None and it.data(0, ROW) is not None:
            self.toc_tree.setCurrentItem(it)
            menu.addAction(icon("rename"), "Yeniden adlandır (F2)", lambda: self.toc_tree.editItem(it, 0))
            menu.addAction(icon("bookmark"), "Hedefini bu sayfa yap",
                           lambda: self._toc_edit(outline.retarget, self.active_session.current_page + 1))
            menu.addSeparator()
            menu.addAction(icon("trash", "danger"), "Sil", lambda: self._toc_edit(outline.remove))
            menu.addAction(icon("trash", "danger"), "Alt başlıklarıyla sil", lambda: self._toc_edit(outline.remove, True))
            menu.addSeparator()
        menu.addAction(icon("bookmark"), "Bu sayfaya yer imi ekle…", self.toc_add)
        menu.exec(self.toc_tree.viewport().mapToGlobal(pos))

    # =====================================================================
    # Not ve vurgu özeti, klasörde arama
    # =====================================================================
    def open_summary(self) -> None:
        s = self.active_session
        if s is None:
            return
        from ui.summary import SummaryDialog
        dlg = SummaryDialog(self, s)
        self._summary_dialog = dlg
        dlg.show()

    def open_folder_search(self) -> None:
        from ui.foldersearch import FolderSearchDialog
        dlg = getattr(self, "_folder_search", None)
        if dlg is None:
            dlg = self._folder_search = FolderSearchDialog(self)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        dlg.query.setFocus()

    def open_search_result(self, path: str, page: int, query: str) -> None:
        """Klasörde aramanın bulduğu belgeyi ilgili sayfada açar ve aranan sözü işaretler."""
        import os

        def show():
            want = os.path.normcase(os.path.abspath(path))
            s = next((x for x in self.sessions if os.path.normcase(os.path.abspath(x.path)) == want), None)
            if s is None:
                return
            s.resume_frac = None                       # kaldığı yere değil, bulunan sayfaya
            self._go_doc(s)
            self.goto_page(page)
            self.open_search_with(query, page)
        already = next((x for x in self.sessions if os.path.normcase(os.path.abspath(x.path))
                        == os.path.normcase(os.path.abspath(path))), None)
        show() if already is not None else self.open_paths([path], to_editor=True, then=show)

    def _ocr_setup(self):
        """(tessdata, dil) ya da OCR kurulu değilse None."""
        tess = ocr.find_tessdata()
        return (tess, ocr.pick_language(tess)) if tess else None

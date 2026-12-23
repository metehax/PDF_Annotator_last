"""
mw_gallery.py
=============
Görsel Masası (ui/gallery.py) ile ana pencerenin bağlantısı.

MainWindow bu mixin'i miras alır; yöntemler `self` üzerinden ana pencerenin durumuna erişir.
"""

from __future__ import annotations

import json
import os

from PySide6.QtCore import QSettings, QStandardPaths
from PySide6.QtWidgets import QMessageBox

from ui.desk import path_key


class GalleryMixin:
    # =====================================================================
    # Dosya açma: iletişim kutusu, son açılanlar, sürükle-bırak
    # =====================================================================
    def ask_open_in_gallery(self, n):
        """True: Görsel Masası, False: ayrı sekmeler, None: vazgeç. Testte sahtelenir."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Çok sayıda resim")
        box.setText(f"<b>{n} resim</b> seçtiniz. Görsel masasında mı açılsın?")
        box.setInformativeText("Görsel masası: hepsini önizlemeyle görür, toplu döndürür, PDF'e birleştirirsiniz. "
                               f"Ayrı sekmeler: {n} sekme açılır.")
        b_gal = box.addButton("Görsel masasında aç", QMessageBox.ButtonRole.AcceptRole)
        b_tabs = box.addButton("Ayrı sekmeler", QMessageBox.ButtonRole.ActionRole)
        box.addButton("İptal", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(b_gal)
        box.exec()
        c = box.clickedButton()
        return True if c is b_gal else (False if c is b_tabs else None)

    # -- Görsel Masası ---------------------------------------------------------
    def _gallery_state_file(self) -> str:
        """Ayar dosyası .ini ise (testler) yanına, değilse %LOCALAPPDATA%\\PDFAnnotator altına."""
        if self.gallery_state_path:
            return self.gallery_state_path
        fn = self.settings.fileName() if self.settings.format() == QSettings.Format.IniFormat else ""
        if fn:
            return os.path.join(os.path.dirname(os.path.abspath(fn)), "gallery_state.json")
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
        return os.path.join(base, "PDFAnnotator", "gallery_state.json")

    def _save_gallery_state(self):
        """Galerinin listesi, bayrak/puan/döndürmeleri ve ayarları; yazılırken bozulmaması için tmp + replace."""
        if not self._gallery_state_loaded:
            return
        path = self._gallery_state_file()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.gallery.to_state(), f, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError:
            pass

    def _restore_gallery_state(self):
        if self._gallery_state_loaded:
            return
        self._gallery_state_loaded = True
        try:
            with open(self._gallery_state_file(), encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            return
        loaded, missing = self.gallery.load_state(d)
        if loaded or missing:
            msg = f"Önceki galeri geri yüklendi: {loaded} resim"
            if missing:
                msg += f" · {missing} dosya bulunamadı (sürücü bağlanınca yeniden gelir)"
            self.toasts.show(msg, "info" if not missing else "warning")

    def open_gallery(self, paths=None):
        self._back_to_desk = self._desk_on
        self._gallery_on = True
        self._pagegrid_on = self._desk_on = False
        self._restore_gallery_state()
        self.gallery.set_has_editor(True)               # belge yoksa tuvale dönülür
        self._show_center()
        if paths:
            n = self.gallery.add_paths(paths)
            if not n:
                self.toasts.show("Eklenecek yeni resim bulunamadı.", "warning")
        self.gallery.list.setFocus()

    def close_gallery(self):
        if not self._gallery_on:
            return
        self._gallery_on = False
        if self._back_to_desk:
            self.open_desk()
        else:
            self._show_center()

    def _gallery_open(self, entries):
        """Galeride seçilen resimleri düzenleyicide (her biri bir sekme) açar; döndürmeler uygulanır."""
        if len(entries) > 8:
            r = QMessageBox.question(self, "Düzenleyicide aç",
                                     f"{len(entries)} resim ayrı sekmelerde açılacak. Devam edilsin mi?\n"
                                     "(Hepsini tek belge yapmak için 'PDF'e birleştir' daha pratiktir.)")
            if r != QMessageBox.StandardButton.Yes:
                return
        before = len(self.sessions)
        self.open_paths([p for p, _ in entries], _prompt=False)
        self._turn_opened(self.sessions[before:], {path_key(p): r for p, r in entries})

    def _gallery_pdf_created(self, path, open_after):
        if open_after:
            self.open_paths([path], _prompt=False)
        else:
            self._toast_saved("PDF oluşturuldu", path)

"""
mw_versions.py
==============
Sürüm karşılaştırma: iki belgenin farkları (motor: verdiff.py, pencere: ui/verdiffui.py).

MainWindow bu mixin'i miras alır; yöntemler `self` üzerinden ana pencerenin durumuna erişir.
"""

from __future__ import annotations

import difflib
import os

import pymupdf as fitz
from PySide6.QtWidgets import QDialog

import verdiff
import importers
from pdf_engine import image_to_pdf_document, is_image_path
from ui.desk import path_key
from ui.verdiffui import DiffWindow, older_first, PickDialog


class VersionsMixin:
    # -- sürüm karşılaştırma ---------------------------------------------------------
    def ask_versions(self, old, new):
        """(eski yol, yeni yol) ya da None. Testte sahtelenir."""
        dlg = PickDialog([(s.title, s.path) for s in self.sessions], old, new, self)
        return dlg.paths() if dlg.exec() == QDialog.DialogCode.Accepted else None

    def compare_versions(self):
        """Menüden: açık belge "yeni", ona adı en çok benzeyen açık belge "eski" önerilir."""
        cur = self.active_session if not self._desk_on or not self.desk.selected() else self.desk.selected()[0]
        old = new = None
        if cur is not None:
            new = cur.path
            near = max((s for s in self.sessions if s is not cur), default=None,
                       key=lambda s: difflib.SequenceMatcher(None, s.title.lower(), cur.title.lower()).ratio())
            if near is not None:
                old, new = (x[1] for x in older_first((near.title, near.path), (cur.title, cur.path)))
        pair = self.ask_versions(old, new)
        if pair:
            self._compare_files(*pair)

    def _diff_sessions(self, two):
        a, b = older_first(*((s.title, s.path) for s in two))
        self._compare_files(a[1], b[1])

    def _diff_loader(self, path):
        """(ad, belgeyi üreten işlev): açıksa ekrandaki hâli (işaretler işlenmiş), değilse dosya."""
        s = next((t for t in self.sessions if path_key(t.path) == path_key(path)), None)
        if s is not None:
            marks = {p: list(a) for p, a in s.annotations.items()}
            return s.title, lambda: s.pdf._annotated_copy(marks, self.font_ctx)

        def read():
            if is_image_path(path):
                return image_to_pdf_document(path)[0]
            if importers.is_import_path(path):
                return fitz.open(stream=importers.convert(path).data, filetype="pdf")
            doc = fitz.open(path)
            if doc.needs_pass:
                raise ValueError(f"“{os.path.basename(path)}” parola korumalı. Önce açıp parolasını girin.")
            return doc
        return os.path.basename(path), read

    def _show_diff(self, out, names):
        win = DiffWindow(*out[0], *names, out[1], self)
        self._diff_windows.append(win)
        win.finished.connect(lambda _r: win in self._diff_windows and self._diff_windows.remove(win))
        win.saved.connect(lambda p: self._toast_saved("Fark raporu kaydedildi", p))

        def read_scans():
            env = self._ocr_env(True)
            if env is not None:
                win.ocr_env = env
                self._compare_files("", "", env, (win, tuple(win.docs)), win.res.folded)
        win.ocr_env = None
        win.ocrRequested.connect(read_scans)
        win.caseRequested.connect(lambda on: self._compare_files("", "", win.ocr_env, (win, tuple(win.docs)), on))
        win.show()

    def _compare_files(self, old, new, ocr_env=None, window=None, ignore_case=False):
        if getattr(self, "_versions_task", None) is not None:
            if window is not None:
                window[0].sync_case()
            return
        self._finish_text_edit()
        loads = [self._diff_loader(p) for p in (old, new)] if window is None else []
        # açık pencere kendi belgelerini çizerken arka plan aynı nesnelere dokunmasın: kopyayla çalışılır
        copies = [d.tobytes() for d in window[1]] if window is not None else []

        def job(progress, cancelled):
            docs = []
            for _name, read in loads:
                src = read()
                docs.append(verdiff.load(src))
                src.close()
            docs = docs or [fitz.open("pdf", b) for b in copies]
            try:
                return docs, verdiff.compare(*docs, ocr=ocr_env, progress=progress, cancelled=cancelled,
                                             ignore_case=ignore_case)
            except verdiff.Stopped:
                return None

        def done(out):
            if out is None:
                if window is not None and window[0] in self._diff_windows:
                    window[0].sync_case()
                self.toasts.show("Karşılaştırma durduruldu.")
            elif window is not None:
                if window[0] in self._diff_windows:
                    window[0].docs = list(out[0])
                    window[0].set_result(out[1])
            else:
                self._show_diff(out, [n for n, _r in loads])
        self._run_with_progress("_versions_task", "Sürüm karşılaştırma", "Farklar aranıyor…", 1000,
                                lambda pr, ca: job(lambda i, n: pr(round(1000 * i / max(1, n)), 1000), ca), done)

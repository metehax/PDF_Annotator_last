"""
mw_open.py
==========
Belge açma: dosya yolları, dönüştürme, son açılanlar, sürükle-bırak, Windows "Birlikte aç" kaydı.

MainWindow bu mixin'i miras alır; yöntemler `self` üzerinden ana pencerenin durumuna erişir.
"""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFileDialog, QInputDialog, QLineEdit, QMessageBox, QWidgetAction

import docsec
import workspace
from appinfo import APP_TITLE
from models import DocumentSession
import importers
import pdfannots
from mw_common import _OpenCancelled, APP_ID, OPEN_FILTER, RECENT_MAX
from pdf_engine import IMAGE_EXTS, is_image_path, is_openable, PasswordRequired, PDFDocument
from ui.welcome import RecentMenuRow


class OpenMixin:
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
        return exe, os.path.join(os.path.dirname(os.path.abspath(__file__)), "main_window.py")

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
        self._add_recent(path)
        self._adopt_session(session)
        return session

    def _adopt_session(self, session):
        """Oturumu bu pencereye bağlar; belge açan HER yol (kurtarma dâhil) buradan geçer."""
        session.window = self                 # sekme başka pencereye taşınınca değişir
        session.undo_stack.cleanChanged.connect(lambda _c: self._win(session).refresh_doc_tabs())
        self.undo_group.addStack(session.undo_stack)
        self.sessions.append(session)

    def open_pdf(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Dosya aç (birden fazla seçilebilir)",
                                                 workspace.last_dir(), OPEN_FILTER)
        if paths:
            workspace.remember(paths[0])
            self.open_paths(paths)

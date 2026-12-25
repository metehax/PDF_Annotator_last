"""
mw_desk.py
==========
Tuval (ui/desk.py): kart eylemleri, gruplar, klasör kartları, menüler ve toplu işler.

MainWindow bu mixin'i miras alır; yöntemler `self` üzerinden ana pencerenin durumuna erişir.
"""

from __future__ import annotations

import json
import os

import pymupdf as fitz
from PySide6.QtCore import QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMenu, QMessageBox

import batchredact
import deskflow as wf
from models import AddAnnotationCommand, RotatePagesCommand
from mw_common import _OpenCancelled
from pdf_engine import is_image_path, is_openable
from ui.batchdlg import ask_batch_redact
from ui.desk import DocCard, GROUP_COLORS, GroupFrame, path_key
from ui.flow import StepNode
from ui.folder import counts_text, FolderCard, FolderDialog, write_rotation
from ui.gallery import ask_apply_rotations, collect_images
from ui.icons import icon
from ui.pickgrid import Entry


class DeskMixin:
    # -- Tuval ------------------------------------------------------------
    def toggle_desk(self):
        if self._desk_on:
            self.close_desk()
        else:
            self.open_desk()

    def open_desk(self, select=None):
        self._finish_text_edit()
        self._close_form_editor()
        self._load_desk_layout()
        self._gallery_on = self._pagegrid_on = False
        self._desk_on = True
        self._show_center()
        self.desk.sync(self.sessions, self.active_session)
        self._after_desk_open(select if select is not None else [self.active_session], whole=select is not None)

    def _after_desk_open(self, select, whole=True):
        self.desk.select(select)
        self.desk.canvas.setFocus()
        QTimer.singleShot(0, lambda: self._desk_on and self.desk.ensure_visible(select, whole))

    def close_desk(self):
        if not self._desk_on or not self.sessions:
            return
        self._desk_on = False
        self.status.setText("")
        self._show_center()

    def _go_doc(self, s):
        """Belgeyi düzenleyicide açar (açık masalardan çıkar)."""
        if s not in self.sessions:
            return
        self._gallery_on = self._pagegrid_on = False
        self.close_desk()
        self._show_center()
        self.switch_session(self.sessions.index(s))

    def _on_tab_clicked(self, i):
        self.close_gallery()
        self.close_desk()

    def set_tabs_visible(self, on: bool):
        self.settings.setValue("showTabs", bool(on))
        self.doc_tabbar.setVisible(on)
        self._show_center()
        self.btn_doclist.setVisible(on and len(self.sessions) > 1)

    def _load_desk_layout(self):
        if self._desk_loaded:
            return
        self._desk_loaded = True
        try:
            d = json.loads(str(self.settings.value("deskLayout", "") or "{}"))
        except ValueError:
            return
        if isinstance(d, dict):
            self.desk.load_state(d)

    def _save_desk_layout(self):
        """Gruplar ilk pencereninkidir; diğer pencereler yalnızca kart konumlarını ekler."""
        if not self._desk_loaded:
            return
        d = self.desk.to_state()
        if type(self).windows and type(self).windows[0] is not self:
            try:
                old = json.loads(str(self.settings.value("deskLayout", "") or "{}"))
                d = dict(pos={**old.get("pos", {}), **d["pos"]}, groups=old.get("groups", []), flow=old.get("flow", {}))
            except (ValueError, AttributeError, TypeError):
                pass
        self.settings.setValue("deskLayout", json.dumps(d, ensure_ascii=False))

    def _zoom_step(self, f):
        """f: çarpan; 0 = %100. Tuval açıkken tuvale uygulanır."""
        if self._desk_on:
            self.desk.canvas.zoom_by(f) if f else self.desk.set_zoom(1.0)
        else:
            self.view.animate_zoom(self.view.zoom() * f if f else 1.0)

    def close_current(self):
        if self._desk_on:
            self._close_sessions(self.desk.selected())
        elif self.active_session in self.sessions:
            self.close_session(self.sessions.index(self.active_session))

    def _desk_action(self, key):
        sel = self.desk.selected()
        if key == "redact":
            self.batch_redact()
        elif key == "run":
            self.run_flow()
        elif key == "files":
            self.open_pdf()
        elif key == "folder":
            self.add_folder()
        elif key == "group":
            self._desk_group()
        elif key == "flows":
            self.open_flows()
        elif key in ("inside", "cards"):
            for n in self.desk.selected_nodes()[:1]:
                self._open_folder_card(n) if key == "inside" else self._folder_to_cards(n)
        elif key == "setup":
            for n in self.desk.selected_nodes()[:1]:
                self._configure_step(n)
        elif key == "remove":
            self.desk.delete_flow_selection()
        elif not sel:
            return
        elif key == "edit":
            self._go_doc(sel[0])
        elif key == "compare" and len(sel) == 2:
            self._open_compare(*sel)
        elif key == "diff" and len(sel) == 2:
            self._diff_sessions(sel)
        elif key == "merge":
            self.merge_sessions(sel)
        elif key == "save":
            self._save_sessions(sel)
        elif key == "close":
            self._close_sessions(sel)
        elif key == "rotate":
            self._rotate_docs(sel)

    def _rotate_docs(self, targets, delta=90):
        """Tuvalde seçili belgelerin bütün sayfalarını döndürür (her belgede tek adımda geri alınır)."""
        marked = sum(any(s.annotations.values()) for s in targets)
        if marked and QMessageBox.question(
                self, "Döndür", f"{marked} belgede işaretler var. Döndürme sonrası konumları kayabilir.\n"
                "Devam edilsin mi?") != QMessageBox.StandardButton.Yes:
            return
        done_cmds = []
        for s in targets:
            pages, was = list(range(s.pdf.page_count)), self._is_dirty(s)

            def done(s=s, pages=pages):
                w = self._win(s)
                w._after_layout_change(s, pages)
                w.desk.load_thumbs()
            s.undo_stack.push(RotatePagesCommand(s, pages, delta, on_done=done))
            done_cmds.append((s, s.undo_stack.index(), was))

        def undo():
            for s, i, was in done_cmds:                      # arada başka iş yapılmışsa ona dokunma
                if s in self._win(s).sessions and s.undo_stack.index() == i:
                    s.undo_stack.undo()
                    s.dirty = was
                    self._win(s).refresh_doc_tabs()
        self.toasts.show(f"{len(targets)} belge döndürüldü.", action=("Geri al", undo))

    def add_folder(self):
        """Klasörü tuvale kart olarak koyar."""
        d = QFileDialog.getExistingDirectory(self, "Klasör seçin (alt klasörler dahil)")
        if d:
            self._add_folder_cards([os.path.normpath(d)])

    # -- klasör kartları -----------------------------------------------------------------
    def _add_folder_cards(self, dirs):
        desk, added = self.desk, []
        pos = desk.next_pos
        if not self._desk_on:
            self.open_desk([])
        have = {path_key(n.params["folder"]): n for n in desk.folder_cards() if n.params.get("folder")}
        for d in dirs:
            n = have.get(path_key(d))
            if n is None:
                files = wf.folder_files(d, "all")
                if not files:
                    self.toasts.show(f"“{os.path.basename(d)}” klasöründe PDF ya da resim bulunamadı.", "warning")
                    continue
                n = desk.add_folder_card(d, pos)
                pos = pos + QPointF(n.W + 28, 0) if pos is not None else None
                self.toasts.show(f"“{os.path.basename(d) or d}” tuvale eklendi: {counts_text(files)}.")
            else:
                n.rescan()
                self.toasts.show("Bu klasör zaten tuvalde.")
            added.append(n)
        if added:
            desk.select([])
            for n in added:
                n.setSelected(True)
            QTimer.singleShot(0, lambda: self._desk_on and desk.ensure_items_visible(added))

    def ask_folder(self, node, entries):
        """Klasörün içi penceresi: (eylem, {dosya: açı}). Testte sahtelenir."""
        dlg = FolderDialog(node.params["folder"], entries, node.rots, self)
        dlg.exec()
        return dlg.action, dlg.grid.rots()

    def _open_node(self, node):
        if isinstance(node, FolderCard) and node.params.get("folder"):
            self._open_folder_card(node)
        else:
            self._configure_step(node)

    def _folder_entries(self, node):
        by = {path_key(s.path): s for s in self.sessions}
        out = []
        for p in wf.folder_files(node.params["folder"], node.params.get("what", "pdf")):
            s = by.get(path_key(p))
            out.append(Entry(path_key(p), os.path.basename(p), s.pdf if s else None))
        return out

    def _open_folder_card(self, node):
        entries = self._folder_entries(node)
        node.rescan()
        if not entries:
            self.toasts.show("Klasör bulunamadı ya da içinde uygun dosya yok. Sağ tıklayıp “Ayarla” ile değiştirin.", "warning")
            return
        action, rots = self.ask_folder(node, entries)
        self._set_folder_rots(node, rots)
        if action and action[0] == "open":
            self._folder_to_cards(node, action[1])
        elif action and action[0] == "write":
            self._write_rotations(node, action[1])

    def _set_folder_rots(self, node, rots):
        if rots != node.rots:
            p = {k: v for k, v in node.params.items() if k != "rot"}
            node.set_params({**p, "rot": rots} if rots else p)
            self.desk.touch()

    def _folder_to_cards(self, node, paths=None):
        """Klasördeki dosyaları (paths: yalnız bunları) döndürülmüş hâlleriyle tuvalde kart olarak açar."""
        real = {path_key(p): p for p in wf.folder_files(node.params["folder"], node.params.get("what", "pdf"))}
        have = {path_key(s.path): s for s in self.sessions}
        keys = [k for k in (paths or real) if k in real]
        new = [k for k in keys if k not in have]
        if len(new) > 40 and QMessageBox.question(
                self, "Kartlara aç", f"{len(new)} dosya tek tek açılacak. Devam edilsin mi?\n(Yalnız döndürmek ya da akıştan "
                "geçirmek için açmanız gerekmez.)") != QMessageBox.StandardButton.Yes:
            return
        if not new:
            self.toasts.show("Bu dosyalar zaten açık." if keys else "Klasörde açılacak dosya yok.")
            self.open_desk([have[k] for k in keys if k in have])
            return
        r, before = node.scene_rect(), len(self.sessions)
        self.desk.next_pos = QPointF(r.right() + 70, r.top() + 46)
        self.open_paths([real[k] for k in new], _prompt=False)
        self.desk.next_pos = None
        opened = self.sessions[before:]
        self._turn_opened(opened, node.rots)
        if len(opened) > 1:
            self.desk.select(opened)
            self.desk.group_selected(os.path.basename(node.params["folder"].rstrip("\\/")) or "Klasör")

    def _turn_opened(self, opened, rots):
        """Yeni açılan belgelere dışarıda verilmiş döndürmeyi uygular (rots: dosya anahtarı -> açı)."""
        turned = [s for s in opened if rots.get(path_key(s.path), 0) % 360]
        for s in turned:
            for i in range(s.pdf.page_count):
                s.pdf.rotate_page(i, rots[path_key(s.path)])
                s.rotations[i] = s.pdf.page_rotation(i)
            self._mark_dirty(s)
        if turned:
            self._build_thumbnails()
            self.desk.load_thumbs()
            self.view.show_page(self.active_session, self.active_session.current_page, invert=self.night_mode)

    def ask_write_rotations(self, n):
        """Testte sahtelenir."""
        return ask_apply_rotations(self, n, "dosyanın", "kartta")

    def _write_rotations(self, node, entries):
        """Klasör kartındaki döndürmeleri dosyaların kendisine yazar; açık belgeye dokunmaz."""
        live = {path_key(s.path) for w in type(self).windows for s in w.sessions}
        real = {path_key(p): p for p in wf.folder_files(node.params["folder"], "all")}      # adların harfleri korunsun
        backup = self.ask_write_rotations(len(entries))
        if backup is None or getattr(self, "_write_task", None) is not None:
            return

        def job(progress, cancelled):
            res = []
            for i, (p, rot) in enumerate(entries):
                if cancelled():
                    break
                progress(i, len(entries))
                try:
                    if p in live:
                        raise ValueError("açık duruyor, önce belgeyi kapatın")
                    write_rotation(real.get(p, p), rot, backup)
                    res.append((p, ""))
                except Exception as ex:
                    res.append((p, str(ex) or "yazılamadı"))
            return res

        def done(res):
            good, bad = {p for p, e in res if not e}, [(p, e) for p, e in res if e]
            self._set_folder_rots(node, {p: a for p, a in node.rots.items() if p not in good})
            node.rescan()
            if len(res) < len(entries) or bad:
                rest = f" {len(entries) - len(res)} dosya siz durdurunca işlenmedi." if len(res) < len(entries) else ""
                names = "; ".join(f"{os.path.basename(real.get(p, p))} ({e})" for p, e in bad[:3]) + (f" … +{len(bad) - 3}" if len(bad) > 3 else "")
                self.toasts.show(f"{len(good)} dosya döndürüldü.{rest}" + (f" Yazılamayan {len(bad)}: {names}" if bad else ""),
                                 "warning", timeout_ms=9000)
            else:
                self.toasts.show(f"{len(good)} dosya döndürülmüş hâliyle kaydedildi.", "success")
        self._run_with_progress("_write_task", "Döndürmeler", "Dosyalara yazılıyor…", len(entries), job, done)

    def _save_sessions(self, targets):
        dirty = [t for t in targets if self._is_dirty(t)]
        if not dirty:
            self.toasts.show("Kaydedilecek değişiklik yok.", "info")
        for s in dirty:
            if s.pdf.is_image and s is not self.active_session:
                self.switch_session(self.sessions.index(s))       # resim kaydetme penceresi etkin belgeyi yazar
            self.save_in_place(s)

    def _desk_group(self):
        g = self.desk.group_selected()
        if g is None:
            self.toasts.show("Gruplamak için önce kart seçin.")
        else:
            self._rename_group(g)

    def ask_name(self, title, text):
        """Yeni ad ya da None. Testte sahtelenir."""
        name, ok = QInputDialog.getText(self, title, "Ad:", text=text)
        return name.strip() if ok and name.strip() else None

    def _rename_group(self, g):
        name = self.ask_name("Grup adı", g.title)
        if name:
            g.title = name
            g.update()
            self.desk.touch()

    def _rename_doc(self, s):
        name = self.ask_name("Görünen adı değiştir", s.title)
        if name:
            s.title = name
            self.refresh_doc_tabs()

    def _show_in_folder(self, s):
        folder = os.path.dirname(os.path.abspath(s.path))
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(folder)):
            QMessageBox.warning(self, "Uyarı", f"Klasör açılamadı:\n{folder}")

    def _open_folder_here(self, pos=None):
        self.desk.next_pos = pos
        self.add_folder()
        self.desk.next_pos = None

    def _desk_menu(self, item, scene_pos, gpos):
        """Tuval sağ tık menüsü: kart, grup başlığı ya da boş alan."""
        desk, menu = self.desk, QMenu(self)
        A = lambda ico, text, fn, on=True: (  # noqa: E731
            menu.addAction(icon(ico, "danger" if ico == "trash" else "default"), text, fn).setEnabled(on))
        if isinstance(item, DocCard):
            s, sel = item.session, desk.selected()
            n = len(sel)
            if n == 1:
                A("edit_text", "Düzenleyicide aç", lambda: self._go_doc(s))
                A("file_copy", "Yeni pencereye taşı", lambda: self.move_session_to_window(s), len(self.sessions) > 1)
            else:
                A("compare", "Yan yana aç", lambda: self._open_compare(*sel), n == 2)
                A("search", "Aralarındaki farkları bul", lambda: self._diff_sessions(sel), n == 2)
                A("merge", f"{n} belgeyi birleştir…", lambda: self.merge_sessions(sel))
            menu.addSeparator()
            marked = bool(batchredact.redactions_of(s))
            A("redact", "Bu sansürü seçili belgelere uygula…" if n > 1 else "Bu sansürü diğer PDF'lere uygula…",
              lambda: self.batch_redact(s, [t for t in sel if t is not s]), marked)
            A("layers", "Grupla…", self._desk_group)
            menu.addSeparator()
            A("save", "Kaydet" if n == 1 else f"{n} belgeyi kaydet", lambda: self._save_sessions(sel),
              any(self._is_dirty(t) for t in sel))
            if n == 1:
                A("pin", "Sabitlemeyi kaldır" if s.pinned else "Sabitle", lambda: self.toggle_pin(s))
                A("rename", "Görünen adı değiştir…", lambda: self._rename_doc(s))
                A("folder", "Klasörde göster", lambda: self._show_in_folder(s))
                A("copy", "Dosya yolunu kopyala", lambda: QApplication.clipboard().setText(s.path))
            menu.addSeparator()
            A("close", "Kapat" if n == 1 else f"{n} belgeyi kapat", lambda: self._close_sessions(sel))
        elif isinstance(item, GroupFrame):
            inside = [c.session for c in item.cards()]
            A("check", f"İçindekileri seç ({len(inside)})", lambda: desk.select(inside), bool(inside))
            A("rename", "Grubu adlandır…", lambda: self._rename_group(item))
            colors = menu.addMenu("Renk")
            for c, name in zip(GROUP_COLORS, ("Petrol", "Yeşil", "Turuncu", "Kırmızı", "Mor", "Gri", "Mavi")):
                pm = QPixmap(14, 14)
                pm.fill(QColor(c))
                colors.addAction(QIcon(pm), name, lambda c=c: self._color_group(item, c))
            menu.addSeparator()
            A("close", "Grubu çöz (belgeler açık kalır)", lambda: desk.remove_group(item))
        elif isinstance(item, StepNode):
            nodes = desk.selected_nodes()
            folder = item.params.get("folder") if isinstance(item, FolderCard) and len(nodes) < 2 else ""
            if folder:
                A("images", "İçini aç", lambda: self._open_folder_card(item))
                A("desk", "Kartlara aç", lambda: self._folder_to_cards(item))
                A("image", "Fotoğrafları Görsel Masası'nda aç", lambda: self.open_gallery(
                    [p for p in wf.folder_files(folder, "img")]))
                A("folder", "Klasörü göster", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(folder)))
                menu.addSeparator()
            A("sliders", "Ayarla…", lambda: self._configure_step(item))
            if desk.has_steps():
                A("play", "Akışı çalıştır", self.run_flow)
                A("star", "Bu akışı hazır akış olarak kaydet…", lambda: self.save_flow(item))
            menu.addSeparator()
            A("trash", "Tuvalden kaldır" if folder else "Adımı sil" if len(nodes) < 2 else f"{len(nodes)} adımı sil", lambda: desk.remove_nodes(nodes or [item]))
        elif desk.sel_wire is not None:
            A("trash", "Bağlantıyı sil", lambda: desk.remove_wire(desk.sel_wire))
        else:
            def open_here():
                desk.next_pos = scene_pos
                self.open_pdf()
                desk.next_pos = None
            A("open", "Dosya aç…", open_here)
            A("folder", "Klasör ekle…", lambda: self._open_folder_here(scene_pos))
            menu.addSeparator()
            if self.feature("flow"):
                self._fill_step_menu(menu.addMenu(icon("plus"), "Otomasyon adımı ekle"), scene_pos, [])
            menu.addSeparator()
            A("check", "Tümünü seç", desk.select_all)
            A("layers", "Boş grup ekle…", lambda: self._rename_group(desk.add_group_at(scene_pos)))
            menu.addSeparator()
            A("grid", "Izgaraya diz", desk.arrange)
            A("list", "Ada göre diz", lambda: desk.arrange(by_name=True))
            A("folder", "Klasöre göre grupla", desk.arrange_by_folder)
            A("undo", "Önceki düzene dön", desk.undo_layout, desk.can_undo_layout())
            A("fit_page", "Tümünü sığdır", desk.fit)
        menu.exec(gpos)

    def ask_merge_path(self, default):
        path, _ = QFileDialog.getSaveFileName(self, "Birleşik PDF'i Kaydet", default, "PDF (*.pdf)")
        return path

    def merge_sessions(self, targets):
        """Açık belgeleri (işaretleri işlenmiş olarak) verilen sırayla tek PDF yapar."""
        first = os.path.dirname(os.path.abspath(targets[0].path))
        out = self.ask_merge_path(os.path.join(first, "birlesik.pdf"))
        if not out:
            return
        out = out if out.lower().endswith(".pdf") else out + ".pdf"
        if os.path.normcase(os.path.abspath(out)) in {os.path.normcase(os.path.abspath(t.path)) for t in self.sessions}:
            QMessageBox.warning(self, "Birleştir", "Açık bir belgenin üzerine yazılamaz. Başka bir ad seçin.")
            return
        try:
            merged = fitz.open()
            for t in targets:
                src = t.pdf._annotated_copy(t.annotations, self.font_ctx, real=True)
                merged.insert_pdf(src)
                src.close()
            merged.save(out, garbage=3, deflate=True)
            merged.close()
        except Exception as ex:
            QMessageBox.critical(self, "Hata", f"Birleştirilemedi:\n{ex}")
            return
        self.open_paths([out], _prompt=False)
        self._toast_saved(f"{len(targets)} belge birleştirildi", out)

    # -- sansürü başka PDF'lere uygulama ----------------------------------------------
    def ask_batch_redact(self, source, all_marks, selected, others, checked):
        """Testte sahtelenir."""
        return ask_batch_redact(self, source, all_marks, selected, others, checked,
                                str(self.settings.value("batchRedactDir", "") or ""))

    def batch_redact(self, source=None, checked=None):
        """Bir belgedeki sansürü (ya da seçili işaretleri) başka PDF'lerde aynı yere uygular."""
        self._finish_text_edit()
        sel = self.desk.selected() if self._desk_on else []
        if source is None and self._desk_on:     # seçilenlerin tek sansürlüsü, yoksa son kullanılan sansürlü belge
            marked = [s for s in sel if batchredact.redactions_of(s)]
            source = marked[0] if len(marked) == 1 else next(
                (s for s in self._mru if s in self.sessions and batchredact.redactions_of(s)), None)
        elif source is None:
            source = self.active_session
        pairs = []
        if source is not None and not self._desk_on and source is self.active_session:
            for g in self.view.scene_obj.selectedItems():
                ann = self.view.item_ann_map.get(g)
                if ann is not None and g is not self.view.gizmo and ann.get_rect() is not None:
                    pairs.append((self.view.page_of_item(g), ann))
        found = batchredact.redactions_of(source) if source is not None else []
        if not found and not pairs:
            self.toasts.show("Önce bir belgede Gizle ya da Bulanıklaştır aracıyla alanı işaretleyin.", "warning")
            return
        others = [t for t in self.sessions if t is not source]
        if checked is None:
            checked = [t for t in sel if t is not source]
        v = self.ask_batch_redact(source, batchredact.make_marks(source, found),
                                  batchredact.make_marks(source, pairs), others, checked or others)
        if not v or not v["targets"]:
            return
        if v["mode"] == "copy":
            self.settings.setValue("batchRedactDir", v["folder"])
            self._batch_copies(v)
        else:
            self._batch_mark(source, v)

    def _batch_mark(self, source, v):
        """Hedeflere geri alınabilir işaret olarak ekler; açık olmayan dosyalar açılır."""
        label = "Sansürü Uygula (başka belgeden)"
        results, touched, opened = [], [], False
        self._load_desk_layout()
        for t in v["targets"]:
            res = batchredact.Result(t.title)
            results.append(res)
            s = t.session or next((x for x in self.sessions if os.path.normcase(os.path.abspath(x.path))
                                   == os.path.normcase(os.path.abspath(t.path))), None)
            try:
                if s is None:
                    s = self._open_path_as_session(t.path)
                    opened = True
                placed, res.issues = batchredact.plan(v["marks"], s.pdf, s.annotations, v["scope"])
            except _OpenCancelled:
                res.error = "parola girilmedi"
                continue
            except Exception as ex:
                res.error = f"açılamadı: {ex}"
                continue
            res.count = len(batchredact.target_pages(v["marks"], s.pdf.page_count, v["scope"]))
            if not res.count:
                res.error = "uygulanacak sayfa yok"
            if not placed:
                continue
            s.undo_stack.beginMacro(label)
            for page, ann in placed:
                s.undo_stack.push(AddAnnotationCommand(s, page, ann, on_change=self._on_session_change, label=label))
            s.undo_stack.endMacro()
            touched.append(s)
        if opened:
            self._set_ui_enabled(True)
        self.refresh_doc_tabs()

        def undo_all():
            for s in touched:
                if s.undo_stack.canUndo() and s.undo_stack.undoText() == label:
                    s.undo_stack.undo()
        if touched:
            self.open_desk(touched)
            self.toasts.show(f"Sansür {len(touched)} belgeye eklendi. Yazının dosyadan silinmesi için kaydedin.",
                             action=("Geri al", undo_all), timeout_ms=9000)
        if any(r.issues or r.error for r in results):
            self.show_report("Toplu sansür: kontrol edilecekler", batchredact.report_html(
                results, "Sansür eklendi. Aşağıda işaretli belgeleri kaydetmeden önce gözden geçirin."))
        elif not touched:
            self.toasts.show("Seçilen belgelerde bu sansür zaten var.")

    def _batch_copies(self, v):
        n = len(v["targets"])

        def done(results):
            good = sum(bool(r.out) for r in results)
            stopped = f" Durduruldu: {n - len(results)} dosya işlenmedi." if len(results) < n else ""
            if good:
                self._toast_saved(f"{good} sansürlü kopya kaydedildi", v["folder"], folder=True)
            if stopped or any(r.issues or r.error for r in results):
                self.show_report("Toplu sansür: sonuç", batchredact.report_html(
                    results, f"{good} / {n} dosyanın sansürlü kopyası yazıldı.{stopped} "
                             "Özgün dosyalar değişmedi."))
        self._run_with_progress("_batch_task", "Toplu sansür", "Sansürlü kopyalar yazılıyor…", n,
                                lambda progress, cancelled: batchredact.export_copies(
                                    v["targets"], v["marks"], v["scope"], v["folder"], self.font_ctx, progress, cancelled),
                                done)

    def receive_paths(self, paths):
        """Herhangi bir ekrana bırakılan dosya/klasörler: klasör tuvale kart olur (Görsel Masası açıkken resimleri
        masaya eklenir), PDF'ler belge olarak açılır. Hiçbir dosya sessizce yok sayılmaz."""
        dirs = [p for p in paths if os.path.isdir(p)]
        files = [p for p in paths if not os.path.isdir(p)]
        pdfs = [p for p in files if is_openable(p) and not is_image_path(p)]       # PDF'e çevrilenler dahil
        images = [p for p in files if is_image_path(p)]
        pics = collect_images(dirs, self.gallery.chk_recursive.isChecked()) if self._gallery_on else []
        later = None
        if dirs and not pics:
            self._add_folder_cards(dirs)
            if not files:
                return
        elif pics:
            found = [d for d in dirs if wf.folder_files(d, "pdf")]
            if found:                                 # masaya giremeyen PDF'ler düğmeyle sunulur
                later = ("Klasörde PDF de var.", "Klasörü tuvalde aç", lambda: self._add_folder_cards(found))
        if pics or (images and self._gallery_on):
            self.open_gallery((dirs if pics else []) + images)
            images = []
        if pdfs:
            self._open_pdf_files(pdfs + images)
        elif images:
            self.open_paths(images)
        elif files and not self._dropped_known(files):
            self.toasts.show("Bu dosya türü açılamaz. PDF, resim, Word, Excel, UDF, e-posta ya da e-kitap ekleyin.", "warning")
        if later:
            self.toasts.show(later[0], "info", action=(later[1], later[2]), timeout_ms=9000)

    @staticmethod
    def _dropped_known(files):
        return any(is_openable(p) for p in files)

    def _open_pdf_files(self, paths):
        """Zaten açık olanları yeniden açmaz; çok sayıda dosyada önce sorar."""
        have = {path_key(t.path): t for t in self.sessions}
        new = list(dict.fromkeys(p for p in paths if path_key(p) not in have))
        if not new:
            self.toasts.show("Bu belgeler zaten açık.")
            self.open_desk([have[path_key(p)] for p in paths])
            return
        if len(new) > 40 and QMessageBox.question(
                self, "PDF'leri aç", f"{len(new)} PDF açılacak. Devam edilsin mi?\n(Yalnızca sansürlemek için "
                "'Toplu sansürle' penceresinden klasör eklemek daha hızlıdır.)") != QMessageBox.StandardButton.Yes:
            return
        self.open_paths(new, _prompt=False)

    def _sync_desk(self):
        self.desk.sync(self.sessions, self.active_session)
        s = self.active_session
        self.lbl_crumb.setVisible(s is not None)
        self.btn_crumb.setVisible(s is not None)
        if s is not None:
            title = ("● " if self._is_dirty(s) else "") + s.title
            self.btn_crumb.setText(self.btn_crumb.fontMetrics().elidedText(title, Qt.TextElideMode.ElideMiddle, 260)
                                   + "  ▾")
            self.btn_crumb.setToolTip(f"{s.path}\nAçık belgeler arasında geçiş (Ctrl+Shift+A)")

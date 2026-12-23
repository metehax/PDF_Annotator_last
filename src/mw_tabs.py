"""
mw_tabs.py
==========
Sekmeler, pencereler arası taşıma ve son oturumu geri açma.

MainWindow bu mixin'i miras alır; yöntemler `self` üzerinden ana pencerenin durumuna erişir.
"""

from __future__ import annotations

import json
import os

from PySide6.QtCore import QPoint, QRect, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QToolTip

from mw_common import CANVAS_BOTTOM_INSET
from ui.palette import Command


class TabsMixin:
    # -- sekme sırası / sabitleme --------------------------------------------
    def _on_tab_moved(self, frm, to):
        """Sürüklenen sekmenin sırasını oturum listesine yansıtır (aksi hâlde indeksler kayar)."""
        if 0 <= frm < len(self.sessions) and 0 <= to < len(self.sessions):
            self.sessions.insert(to, self.sessions.pop(frm))

    def _normalize_pin_order(self) -> bool:
        """Sabitlenmiş oturumları (göreli sıra korunarak) başa alır; sıra değiştiyse True."""
        order = sorted(self.sessions, key=lambda x: not x.pinned)
        if order == self.sessions:
            return False
        self.sessions[:] = order
        return True

    # -- sekmeyi şeridin dışına sürükleme (yan yana / yeni pencere / başka pencere) ------
    def _on_tab_grabbed(self):
        """Basılan sekme etkinleşmeden önceki görünüm: yan yana açarken diğer tarafta bu kalır."""
        self._grab_state = [p.session for p in self._panes()] if self._comparing() else self.active_session

    def _tab_drop_zone(self, gpos):
        """("left"|"right", self) · ("window", hedef pencere) · ("new", None) · (None, None)"""
        under = QApplication.widgetAt(gpos)
        win = under.window() if under is not None else None
        if win is self:
            r = QRect(self.canvas_stack.mapToGlobal(QPoint(0, 0)), self.canvas_stack.size())
            if r.contains(gpos) and self.center_stack.currentIndex() == 1:
                return ("left" if gpos.x() < r.center().x() else "right"), self
            return None, None
        if isinstance(win, type(self)):
            return "window", win
        return ("new", None) if len(self.sessions) > 1 else (None, None)

    def _on_tab_dragged_out(self, gpos):
        hint = self._split_hint
        zone = self._tab_drop_zone(gpos)[0] if gpos is not None else None
        if zone in ("left", "right"):
            W, H = self.workspace.width(), self.workspace.height() - CANVAS_BOTTOM_INSET
            hint.setText("Solda aç (yan yana)" if zone == "left" else "Sağda aç (yan yana)")
            hint.setGeometry(8 if zone == "left" else W // 2 + 4, 8, W // 2 - 12, H - 8)
            hint.show()
            hint.raise_()
        else:
            hint.hide()
        if zone in ("new", "window"):
            QToolTip.showText(gpos + QPoint(12, 12),
                              "Yeni pencerede aç" if zone == "new" else "Bu pencereye taşı")
        else:
            QToolTip.hideText()

    def _on_tab_dropped_out(self, idx, gpos):
        if not (0 <= idx < len(self.sessions)):
            return
        s = self.sessions[idx]
        zone, win = self._tab_drop_zone(gpos)
        if zone in ("left", "right"):
            QTimer.singleShot(0, lambda: self.open_beside(s, zone, self._grab_state))
        elif zone == "window":
            QTimer.singleShot(0, lambda: self.move_session_to_window(s, win))
        elif zone == "new":
            QTimer.singleShot(0, lambda: self.move_session_to_window(s, None, gpos))

    def open_beside(self, s, side, before=None):
        """s belgesini karşılaştırmanın verilen tarafında açar; diğer tarafta önceki belge kalır."""
        if s not in self.sessions:
            return
        i = 0 if side == "left" else 1
        other = before[1 - i] if isinstance(before, list) else before
        if not isinstance(before, list) and (other is s or other not in self.sessions):
            other = next((t for t in self._mru if t is not s and t in self.sessions), s)
        if other not in self.sessions:
            other = s
        pair = [s, other] if i == 0 else [other, s]
        self._open_compare(*pair, focus=i)

    def move_session_to_window(self, s, win=None, gpos=None):
        """Sekmeyi (geri alma geçmişiyle birlikte) başka bir pencereye taşır; win None ise yeni pencere."""
        if s not in self.sessions or win is self or (win is None and len(self.sessions) < 2):
            return None
        self._finish_text_edit()
        if self._kvkk_dialog is not None and self._kvkk_dialog.isVisible() and self._kvkk_dialog._session is s:
            self._kvkk_dialog.close()
        self._detach_session(s)
        if win is None:
            win = type(self)()
            win.settings = self.settings
            win.stamp_lib, win.sig_lib = self.stamp_lib, self.sig_lib
            win.showNormal()
            win.resize(self.normalGeometry().size())
            win.move((gpos - QPoint(160, 20)) if gpos is not None else self.pos() + QPoint(48, 48))
        s.window = win
        win.undo_group.addStack(s.undo_stack)
        win.sessions.append(s)
        win._gallery_on = win._pagegrid_on = win._desk_on = False
        win._load_desk_layout()
        win._normalize_pin_order()
        win._set_ui_enabled(True)
        win.refresh_doc_tabs()
        win.switch_session(win.sessions.index(s))
        win.raise_()
        win.activateWindow()
        if not self.sessions:
            self.close()                                # son sekme de taşındı: boş pencere kalmasın
        return win

    def _tear_off_current(self):
        if len(self.sessions) < 2:
            self.toasts.show("Bu pencerede tek belge var.")
        elif self.active_session is not None:
            self.move_session_to_window(self.active_session)

    @staticmethod
    def _win(s):
        """Oturumun şu an bulunduğu pencere (geri alma komutları eski pencereye bağlı kalabilir)."""
        return s.window

    def _on_tab_dropped(self):
        if self._normalize_pin_order() or self.doc_tabbar.count() != len(self.sessions):
            self.refresh_doc_tabs()

    def toggle_pin(self, session):
        if session not in self.sessions:
            return
        session.pinned = not session.pinned
        self._normalize_pin_order()
        self.refresh_doc_tabs()
        self.toasts.show("Sekme sabitlendi." if session.pinned else "Sekme sabitlemesi kaldırıldı.")

    def toggle_pin_current(self):
        if self.active_session:
            self.toggle_pin(self.active_session)

    def _close_sessions(self, targets):
        """Verilen oturumları sırayla kapatır (kaydedilmemişse sorar); İptal edilirse durur."""
        for t in list(targets):
            if t not in self.sessions:
                continue
            if not self._confirm_discard(t):
                return False
            self.close_session(self.sessions.index(t), confirm=False)
        return True

    # -- son kullanılan / sıralı geçiş / açık belgeler listesi --------------------
    def switch_to_previous_doc(self):
        for t in self._mru[1:]:
            if t in self.sessions:
                self._go_doc(t)
                return

    def _step_tab(self, step):
        n = len(self.sessions)
        if n > 1 and self.active_session in self.sessions:
            self._go_doc(self.sessions[(self.sessions.index(self.active_session) + step) % n])

    def _doc_commands(self, query):
        cmds = []
        order = [t for t in self._mru if t in self.sessions] + \
                [t for t in self.sessions if t not in self._mru]       # en son kullanılan üstte
        for t in order:
            folder = os.path.dirname(os.path.abspath(t.path))
            mark = "● " if self._is_dirty(t) else ""
            cmds.append(Command(f"{mark}{t.title}",
                                lambda t=t: self._go_doc(t),
                                folder if len(folder) < 48 else "…" + folder[-47:],
                                "pin" if t.pinned else ("image" if t.pdf.is_image else "file")))
        return cmds

    def open_doc_list(self):
        if not self.sessions:
            self.toasts.show("Açık belge yok.")
            return
        if self.palette.isVisible():
            self.palette.close_palette()
        self.doc_palette.open()

    def _detach_session(self, s):
        """Oturumu bu pencereden çıkarır (kapatma ya da başka pencereye taşıma)."""
        self._finish_text_edit()
        if self._present is not None and self._present.session is s:
            self._present.close()
        self._remember_position(s, save=True)
        idx = self.sessions.index(s)
        self._mru = [t for t in self._mru if t is not s]
        was_active = s is self.active_session
        if self._pair_pending and self._pair_pending[0].session is s:
            self._pair_pending = None
            self._refresh_number_label()
        self.sessions.pop(idx)
        self.undo_group.removeStack(s.undo_stack)
        for v in self._views():
            if v._session is s:
                v.render_page(None, None)
        if not self.sessions:
            self.active_session = None
            if self._comparing():
                self._close_compare()
            self._refresh_forms()
            self._set_ui_enabled(False)
            self.thumb_list.clear()
            self.toc_tree.clear()
            self._update_page_label(-1, 0)
            self.refresh_doc_tabs()
            return
        self.refresh_doc_tabs()
        if was_active:
            self.active_session = None
            self.switch_session(min(idx, len(self.sessions) - 1))
        if self._comparing():
            for pane in self._panes():               # boşalan panel boş kalmasın
                if pane.session is None:
                    pane.view.show_page(self.active_session, self.active_session.current_page,
                                        invert=self.night_mode)
                pane.refresh_sessions()

    # =====================================================================
    # Kapatma
    # =====================================================================
    # -- oturumu hatırla (açık sekmeler, sabitlemeler, sayfa konumları) -------------
    def _save_session_state(self):
        items = [dict(path=os.path.abspath(t.path), pinned=bool(t.pinned), page=int(t.current_page))
                 for t in self.sessions if os.path.isfile(t.path)]
        active = ""
        if self.active_session is not None and os.path.isfile(self.active_session.path):
            active = os.path.abspath(self.active_session.path)
        if items:
            self.settings.setValue("lastSession", json.dumps(dict(items=items, active=active)))
        else:
            self.settings.remove("lastSession")

    def _load_session_state(self):
        try:
            d = json.loads(str(self.settings.value("lastSession", "") or ""))
            items = [i for i in d.get("items", []) if isinstance(i.get("path"), str) and os.path.isfile(i["path"])]
            return items, d.get("active", "")
        except (ValueError, AttributeError, TypeError):
            return [], ""

    def ask_restore_session(self, names):
        """Testte sahtelenir."""
        shown = "\n".join("• " + n for n in names[:8])
        if len(names) > 8:
            shown += f"\n… ve {len(names) - 8} belge daha"
        r = QMessageBox.question(self, "Önceki oturum",
                                 f"Kapatırken {len(names)} belge açıktı. Geri yüklensin mi?\n\n{shown}")
        return r == QMessageBox.StandardButton.Yes

    def offer_restore_session(self):
        """Açılışta (dosya verilmediyse): önceki oturumun sekmelerini, sabitlemelerini ve sayfa konumlarını geri getirir."""
        if self.sessions:
            return
        items, active = self._load_session_state()
        if not items:
            return
        if not self.ask_restore_session([os.path.basename(i["path"]) for i in items]):
            return
        self.open_paths([i["path"] for i in items], then=lambda: self._finish_restore(items, active))

    def _finish_restore(self, items, active):
        by_path = {os.path.normcase(os.path.abspath(t.path)): t for t in self.sessions}
        for i in items:
            t = by_path.get(os.path.normcase(os.path.abspath(i["path"])))
            if t is None:
                continue
            t.pinned = bool(i.get("pinned"))
            t.current_page = max(0, min(int(i.get("page", 0)), t.pdf.page_count - 1))
        self._normalize_pin_order()
        target = by_path.get(os.path.normcase(active)) or (self.sessions[-1] if self.sessions else None)
        if target is not None:
            self.switch_session(self.sessions.index(target))
        else:
            self.refresh_doc_tabs()

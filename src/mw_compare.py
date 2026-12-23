"""
mw_compare.py
=============
Metin farkı / karşılaştırma modu yöntemleri.

MainWindow bu mixin'i miras alır; yöntemler `self` üzerinden ana pencerenin durumuna erişir.
"""

from __future__ import annotations

from PySide6.QtCore import QTimer


class CompareMixin:
    # =====================================================================
    # Karşılaştırma modu
    # =====================================================================
    def toggle_compare_mode(self, checked):
        if getattr(self, "_compare_sync", False):
            return
        s = self.active_session
        if checked:
            self.exit_reader()
        if checked and s is not None:
            other = next((t for t in self._mru + self.sessions if t is not s and t in self.sessions), s)
            self._open_compare(s, other)
        else:
            self._close_compare()


    # -- orta: normal görünüm / karşılaştırma ---------------------------------
    def _views(self):
        """Tüm belge görünümleri; self.view bunlardan etkin olanıdır."""
        return [self.main_view, self.pane_left.view, self.pane_right.view]

    def _panes(self):
        return [self.pane_left, self.pane_right]

    def _comparing(self) -> bool:
        return self.act_compare.isChecked()

    def _sync_other_views(self, s):
        """Aynı belgeyi gösteren etkin olmayan görünümleri sayfa yapısı değişince günceller."""
        for v in self._views():
            if v is not self.view and v._session is s:
                v._ensure_document(s, self.night_mode)
                v._schedule_render(0)
        for pane in self._panes():
            pane.refresh_label()

    # =====================================================================
    # Karşılaştırma modu
    # =====================================================================
    def _set_compare_checked(self, on):
        self._compare_sync = True                # toggled sinyali bizi yeniden çağırmasın
        self.act_compare.setChecked(on)
        self._compare_sync = False

    def _open_compare(self, left, right, focus=0):
        """İki belgeyi yan yana açar (ya da açık panellerdeki belgeleri değiştirir)."""
        if self._overview():
            self._gallery_on = self._pagegrid_on = self._desk_on = False
            self._show_center()
        self._finish_text_edit()
        self.view.scene_obj.clearSelection()
        fresh = self.canvas_stack.currentIndex() != 1
        self._set_compare_checked(True)
        self.canvas_stack.setCurrentIndex(1)
        self._layout_overlays()
        self._hover_page = -1
        for pane, s in zip(self._panes(), (left, right)):
            if pane.session is not s:
                pane.view.show_page(s, s.current_page, invert=self.night_mode)
        self.view = self.main_view                       # etkinleştirme her durumda çalışsın
        self._activate_pane(self._panes()[focus])
        for pane in self._panes():
            pane.refresh_sessions()
        if fresh:
            def fit():                                   # genişlik, yerleşim oturunca bellidir
                if self._comparing():
                    for pane in self._panes():
                        pane.view.fit_width()
            QTimer.singleShot(0, fit)
        self._layout_overlays()

    def _close_compare(self):
        self._finish_text_edit()
        self.view.scene_obj.clearSelection()
        self._set_compare_checked(False)
        self.view = self.main_view
        self._pair_pending = None
        for pane in self._panes():
            pane.view.render_page(None, None)
        self.canvas_stack.setCurrentIndex(0)
        s = self.active_session
        if s is not None:
            self.goto_page(s.current_page)
            self._refresh_form_overlay()
        self._sync_zoom_slider()
        self._refresh_number_label()
        self._layout_overlays()

    def _activate_pane(self, pane):
        """Araçların, kısayolların ve panellerin çalışacağı paneli seçer (kaydırma yerinde kalır)."""
        if pane.view is self.view:
            return
        self._finish_text_edit()
        self._close_form_editor()
        self.view.scene_obj.clearSelection()
        self.view = pane.view
        for p in self._panes():
            p.set_active(p is pane)
        s = pane.session
        if s is None:
            return
        s.current_page = pane.page
        if s is not self.active_session:
            self.switch_session(self.sessions.index(s), scroll=False)
        else:
            self._after_page_change(pane.page)
            self._refresh_form_overlay()
        self._sync_zoom_slider()

    def _on_pane_session(self, pane, s):
        if s not in self.sessions:
            return
        self._activate_pane(pane)
        self._finish_text_edit()
        self.view.show_page(s, s.current_page, invert=self.night_mode)
        self.switch_session(self.sessions.index(s))
        self.view.fit_width()

    def _on_pane_step(self, pane, step):
        self._activate_pane(pane)
        self.goto_page(pane.page + step)

"""
mw_layout.py
============
Yüzen çubukların yeri ve görünürlüğü: araç/özellik/seçim/sayfa/görünüm çubukları.

MainWindow bu mixin'i miras alır; yöntemler `self` üzerinden ana pencerenin durumuna erişir.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRect, Qt
from PySide6.QtWidgets import QSizePolicy, QWidget

from models import ImageAnnotation, LinkAnnotation, TextAnnotation, ZOrderCommand
from mw_common import TOOL_GROUP_OF, TOOL_NAMES


class LayoutMixin:
    def _layout_overlays(self):
        if not hasattr(self, "capsule"):
            return
        on = bool(self.sessions) and not self._overview() and not self._reader_on
        if self._reader_on:
            self._layout_reader()
        self.capsule.setVisible(on)
        self.view_bar.setVisible(on)
        if on:
            W, H = self.workspace.width(), self.workspace.height()
            for style in (Qt.ToolButtonStyle.ToolButtonTextUnderIcon, Qt.ToolButtonStyle.ToolButtonIconOnly):
                for b in (*self.group_buttons.values(), self.btn_undo, self.btn_redo):
                    b.setToolButtonStyle(style)
                    b.setFixedSize(*((68, 58) if style == Qt.ToolButtonStyle.ToolButtonTextUnderIcon else (42, 42)))
                self.capsule.fit()
                if self.capsule.width() <= W - 16:      # sığmıyorsa yalnız simgeler
                    break
            self.btn_compare.setVisible(self._comparing())
            self.view_bar.fit()
            cw, vw = self.capsule.width(), self.view_bar.width()
            # sağdaki çubukla yan yana sığıyorsa ikisi aynı hizada, sığmıyorsa sağdaki bir üst sırada
            self._bars_inline = cw + vw + 36 <= W
            x = (W - cw) // 2
            if self._bars_inline:
                x = min(x, W - vw - 24 - cw)
            self.capsule.move(max(8, x), H - self.capsule.height() - 10)
            self.capsule.raise_()
        self._update_prop_bar()
        self._place_floating()

    def _update_prop_bar(self):
        if not hasattr(self, "prop_bar"):
            return
        tool = self.state.tool
        if tool == "select" and self._text_target() is not None:
            tool = "text"                      # seçili / yazılmakta olan metnin biçimi
        elif self._mark_page_key():
            tool = self._mark_page_key()       # seçili vurgu, çizgi, şekil: rengi, kalınlığı buradan değişir
        show = (self.active_session is not None and not self._overview() and not self._reader_on and tool != "select"
                and tool in self._tool_pages)
        if not show:
            self.prop_bar.hide()
            if self.view_bar.isVisible():
                self._place_view_bar()
            return
        cur = self._tool_pages[tool]
        group = TOOL_GROUP_OF[self.state.tool]
        for g, seg in self.variant_bars.items():
            seg.setVisible(g == group)
        pg = self.prop_stack.widget(cur)
        for w in (pg.title_label, pg.title_sep):
            w.setVisible(group not in self.variant_bars)     # çeşit düğmesi zaten aracın adını söylüyor
        for w in self._pair_widgets:
            w.setVisible(self._comparing())
        for w in self._tool_only_widgets:
            w.setVisible(self._mark_target() is None)
        # QStackedWidget en geniş sayfaya göre boyutlanır; yalnızca aktif sayfa sayılsın
        for i in range(self.prop_stack.count()):
            pol = QSizePolicy.Policy.Preferred if i == cur else QSizePolicy.Policy.Ignored
            self.prop_stack.widget(i).setSizePolicy(pol, pol)
        self.prop_stack.setCurrentIndex(cur)
        W = self.workspace.width()
        for level in range(4):                          # 0: tam, 1: çeşitler yalnız simge, 2: kısa sürgüler, 3: dar düğmeler
            for k, b in self._variant_buttons.items():
                b.setText("" if level else TOOL_NAMES[k])
                b.setMaximumWidth(32 if level == 3 else 16777215)
            for w in self._text_labels:
                w.setVisible(level < 2)
            for b, text in self._long_buttons:
                b.setText(text if level < 2 else "")
            self.txt_font.setMinimumWidth(132 if level < 2 else 104)
            self.txt_font.setMaximumWidth(16777215 if level < 2 else 120)
            for w in self._prop_sliders:
                w.setFixedWidth((96, 96, 52, 38)[level])
            pg.layout().setSpacing((14, 14, 8, 3)[level])
            for box in (pg, *self.variant_bars.values()):    # içten dışa: ölçüler hemen güncellensin
                for w in (*reversed(box.findChildren(QWidget)), box):
                    if w.layout() is not None:
                        w.layout().invalidate()
                        w.layout().activate()
            self.prop_stack.layout().invalidate()
            self.prop_stack.adjustSize()
            self.prop_bar.layout().invalidate()
            self.prop_bar.fit(max_width=W - 24)
            if self.prop_bar.sizeHint().width() <= W - 24:
                break
        cx = self.capsule.x() + self.capsule.width() // 2
        x = min(max(12, cx - self.prop_bar.width() // 2), W - self.prop_bar.width() - 12)
        self.prop_bar.move(x, self.capsule.y() - self.prop_bar.height() - 8)
        self.prop_bar.show()
        self.prop_bar.raise_()
        self._place_view_bar()

    def _to_workspace(self, scene_pt):
        vp = self.view.mapFromScene(scene_pt)
        return self.view.viewport().mapTo(self.workspace, vp)

    def _place_floating(self):
        if not hasattr(self, "sel_bar"):
            return
        if self._overview():
            self.sel_bar.hide()
            self.page_bar.hide()
            return
        if self._sel_ann is None and self._hover_page < 0:
            # kaydırma sırasında sık çağrılır: gösterilecek bir şey yoksa hemen çık
            if self.sel_bar.isVisible():
                self.sel_bar.hide()
            if self.page_bar.isVisible():
                self.page_bar.hide()
            return
        top_limit = 8
        low_limit = (self.prop_bar if self.prop_bar.isVisible() else self.capsule).y() - 8
        if self._reader_on:
            low_limit = self.workspace.height() - 40
        W = self.workspace.width()
        # seçim çubuğu: seçili işaretin üstünde (yer yoksa altında)
        gitem = self.view.ann_item_map.get(id(self._sel_ann)) if self._sel_ann is not None else None
        if gitem is not None and gitem.scene() is not None:
            r = gitem.sceneBoundingRect()
            self.sel_bar.fit()
            top = self._to_workspace(QPointF(r.center().x(), r.top()))
            bottom = self._to_workspace(QPointF(r.center().x(), r.bottom()))
            y = top.y() - self.sel_bar.height() - 10
            if y < top_limit:
                y = bottom.y() + 10
            x = min(max(8, top.x() - self.sel_bar.width() // 2), W - self.sel_bar.width() - 8)
            self.sel_bar.move(x, y)
            self.sel_bar.setVisible(top_limit <= y <= low_limit - self.sel_bar.height())
            self.sel_bar.raise_()
        else:
            self.sel_bar.hide()
        # sayfa çubuğu: üzerinde durulan sayfanın sağ üst köşesi
        s = self.active_session
        if self._hover_page >= 0 and s and not self._reader_on and self._hover_page < len(self.view._pages) \
                and self.state.tool == "select" and self.canvas_stack.currentIndex() == 0:
            r = self.view.page_rect_in_scene(self._hover_page)
            self.page_bar.fit()
            tr = self._to_workspace(r.topRight())
            br = self._to_workspace(r.bottomRight())
            x = min(tr.x() - self.page_bar.width() - 10, W - self.page_bar.width() - 8)
            y = max(tr.y() + 10, top_limit)
            visible = y + self.page_bar.height() < min(br.y() - 10, low_limit)
            self.page_bar.move(max(8, x), y)
            self.page_bar.setVisible(visible)
            self.page_bar.raise_()
        else:
            self.page_bar.hide()

    def _on_selection_ann(self, ann):
        self._sel_ann = ann if self.state.tool == "select" else None
        is_img = isinstance(self._sel_ann, ImageAnnotation)
        for w in getattr(self, "_img_bar_widgets", []):
            w.setVisible(is_img)
        is_text = isinstance(self._sel_ann, TextAnnotation)
        for w in getattr(self, "_text_bar_widgets", []):
            w.setVisible(is_text)
        for w in getattr(self, "_mark_bar_widgets", []):
            w.setVisible(self._mark_target() is not None)
        for w in getattr(self, "_link_bar_widgets", []):
            w.setVisible(isinstance(self._sel_ann, LinkAnnotation))
        self._sync_text_controls()
        self._sync_mark_controls()
        self._update_prop_bar()
        self._place_floating()

    def _sel_zorder(self, to_front):
        s = self.active_session
        ann = self._sel_ann
        if not s or ann is None:
            return
        page = self.view.page_of_annotation(ann)
        s.undo_stack.push(ZOrderCommand(s, s.current_page if page is None else page, ann, to_front,
                                        on_change=self._on_session_change))

    def _on_hover_page(self, idx):
        if idx >= 0:
            self._page_bar_timer.stop()
            if idx != self._hover_page:
                self._hover_page = idx
                self._place_floating()
            elif not self.page_bar.isVisible():
                self._place_floating()
        else:
            self._page_bar_timer.start()

    def _maybe_hide_page_bar(self):
        if self.page_bar.underMouse():
            return
        self._hover_page = -1
        self.page_bar.hide()

    def toggle_fullscreen(self):
        """F11: tam ekran aç/kapat."""
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def _fit_find(self):
        """Arama kutusu daralınca yazısı kısalır, kısayol etiketi gizlenir."""
        wide = self.btn_find.width() >= 290
        self.btn_find.setText("  Ne yapmak istiyorsunuz?" if wide else "  Ara")
        self._find_key.setVisible(wide)

    def _place_view_bar(self):
        """Sağ alttaki çubuk; yer darsa araç çubuğunun, gerekirse özellik çubuğunun üstüne çıkar."""
        W, H = self.workspace.width(), self.workspace.height()
        x, y = W - self.view_bar.width() - 12, H - self.view_bar.height() - 10
        if not self._bars_inline:
            y = self.capsule.y() - self.view_bar.height() - 8
        if self.prop_bar.isVisible() and QRect(QPoint(x, y), self.view_bar.size()).intersects(self.prop_bar.geometry()):
            y = self.prop_bar.y() - self.view_bar.height() - 8
        self.view_bar.move(x, y)
        self.view_bar.raise_()

    def _toast_lift(self) -> int:
        if self._desk_on:
            return self.desk.height() - self.desk.zoom_bar.y()
        if self._reader_on:
            return 78
        return self.workspace.height() - self.view_bar.y() if self.view_bar.isVisible() else 0

    def _sync_tool_buttons(self):
        """Araç düğmesini, çeşidini ve başlığı etkin araca göre işaretler."""
        g = TOOL_GROUP_OF[self.state.tool]
        for k, b in self.group_buttons.items():
            b.setChecked(k == g)
        for k, b in self._variant_buttons.items():
            b.setChecked(k == self.state.tool)

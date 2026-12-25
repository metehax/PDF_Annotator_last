"""
mw_palette.py
=============
Komut paleti (Ctrl+K): komut listesi, ayar anahtarları, son kullanılanlar.

MainWindow bu mixin'i miras alır; yöntemler `self` üzerinden ana pencerenin durumuna erişir.
"""

from __future__ import annotations

import os

from PySide6.QtGui import QKeySequence

import workspace
from mw_common import FREQUENT, PALETTE_KEYWORDS, PALETTE_RECENT_MAX, RECENT_MAX, TOOL_KEYS, TOOLS
from pdf_engine import is_image_path
from ui.palette import Command
from ui.preferences import SEARCH_ENTRIES


class PaletteMixin:
    def open_palette(self):
        self.palette.open()

    def _palette_commands(self, query):
        cmds = []
        s = self.active_session
        q = query.strip().lower()
        digits = "".join(ch for ch in q if ch.isdigit())
        if s and digits and (q.isdigit() or q.startswith(("sayfa", "s ", "p "))):
            n = int(digits)
            if 1 <= n <= s.pdf.page_count:
                cmds.append(Command(f"Sayfaya git: {n}", lambda n=n: self.goto_page(n - 1),
                                    "Gezinme", "chevron_right"))
        if s:
            for key, label, icon_name, _desc, also in TOOLS if not self._overview() else ():
                if key == "form" and not self.feature("forms"):
                    continue
                cmds.append(Command(label, lambda k=key: self._tool_shortcut(k), "Araç", icon_name, TOOL_KEYS[key],
                                    keywords=f"{also} aracı"))
            for key, title, icon_name in (("pages", "Sayfalar", "grid"), ("toc", "İçindekiler", "list"),
                                          ("search", "Ara", "search"), ("layers", "İşaretler", "layers"),
                                          ("forms", "Formlar", "form")):
                cmds.append(Command(f"{title} panelini göster", lambda k=key: self.side.show_page(k),
                                    "Panel", icon_name))

        def walk(menu, prefix):
            for a in menu.actions():
                if a.isSeparator():
                    continue
                sub = a.menu()
                if sub is not None:
                    if sub is self.recent_menu:
                        continue
                    walk(sub, f"{prefix} › {a.text()}")
                    continue
                if not a.isEnabled() or not a.text():
                    continue
                text = a.text().replace("&", "").rstrip("…").strip()
                if a.isCheckable():
                    text += " (açık)" if a.isChecked() else ""
                cmds.append(Command(text, a.trigger, prefix, None,
                                    a.shortcut().toString(QKeySequence.SequenceFormat.NativeText),
                                    qicon=a.icon()))

        for title, menu in self._menus:
            walk(menu, title)
        for p in self._recent_paths(visible=True)[:RECENT_MAX]:
            if os.path.exists(p):
                cmds.append(Command(f"Aç: {os.path.basename(p)}", lambda p=p: self.open_paths([p]),
                                    "Son açılanlar", "image" if is_image_path(p) else "file"))
        cmds.extend(self._palette_option_commands(s))
        for c in cmds:
            if not c.keywords:
                low = c.title.lower()
                c.keywords = " ".join(kw for key, kw in PALETTE_KEYWORDS if key in low)
        for title, cat in SEARCH_ENTRIES:
            cmds.append(Command(f"Ayar: {title}", lambda c=cat: self.open_preferences(c), f"Ayarlar › {cat}", "settings"))
        if q:
            cmds.extend(self.feature_commands())
        if not q:                                       # boş aramada son kullanılanlar, sonra en çok aranan işler
            by_title = {c.title: c for c in cmds}
            top = [by_title[t] for t in self._palette_recent() if t in by_title]
            first = [by_title[t] for t in FREQUENT if t in by_title and by_title[t] not in top]
            for c in first:
                c.category = "Sık kullanılan"
            top += first
            cmds = top + [c for c in cmds if c not in top]
        return cmds

    def _palette_option_commands(self, s):
        """Araç çubuğundaki ayar kutuları: palette de açılıp kapatılabilsin."""
        cmds = []

        def onoff(title, getter, setter, cat, icon_name, kw=""):
            cmds.append(Command(f"{title} ({'açık' if getter() else 'kapalı'})",
                                lambda: setter(not getter()), cat, icon_name, keywords=kw))

        onoff("Otomatik OCR", workspace.auto_ocr_enabled,
              lambda v: (workspace.set_auto_ocr_enabled(v), self.chk_auto_ocr.setChecked(v)),
              "Ayarlar", "settings", "ocr taranmış metin tanıma otomatik")
        onoff("Animasyonları azalt", workspace.reduce_motion,
              lambda v: (workspace.set_reduce_motion(v), self.chk_motion_sync(v)),
              "Ayarlar", "settings", "hareket yardım önizleme animasyon")
        if s:
            onoff("Sansür/bulanıklaştırmayı tüm sayfalarda aynı yere uygula", lambda: self.state.repeat_pages,
                  lambda v: setattr(self.state, "repeat_pages", v), "İşaretleme", "redact",
                  "şablon aynı konum tüm sayfalar sansür gizle bulanık")
        return cmds

    def chk_motion_sync(self, v):
        box = getattr(getattr(self, "_prefs", None), "chk_motion", None)
        if box is not None:
            box.setChecked(v)

    def _palette_recent(self):
        v = self.settings.value("palette/recent", [])
        if isinstance(v, str):
            v = [v]
        return [t for t in (v or []) if isinstance(t, str)][:PALETTE_RECENT_MAX]

    def _palette_ran(self, title):
        items = [t for t in self._palette_recent() if t != title]
        self.settings.setValue("palette/recent", [title] + items[:PALETTE_RECENT_MAX - 1])

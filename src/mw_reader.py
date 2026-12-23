"""
mw_reader.py
============
Okuma modu: araçsız sade ekran, ışık kipleri, satır odağı, otomatik kaydırma, sesli okuma, süre/hedef/sayaç;
ayrıca belgeyi kaldığı yerden açma ve sunum modu.

MainWindow bu mixin'i miras alır; yöntemler `self` üzerinden ana pencerenin durumuna erişir. Sayfa görünümü
düzenleyicidekiyle aynıdır (`self.view`), bu yüzden okurken vurgu ve not da çalışır.
"""

from __future__ import annotations

import datetime
import os
import time

from PySide6.QtCore import (
    QEasingCurve, QEvent, QPoint, QPropertyAnimation, QSettings, QStandardPaths, Qt, QTimer,
)
from PySide6.QtGui import QColor, QGuiApplication, QIntValidator
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMessageBox, QToolButton, QWidget

import lightmodes
import reading
import speech
import workspace
from mw_common import CANVAS_BOTTOM_INSET
from pdf_engine import PDFDocument
from ui.icons import icon
from ui.overlays import FloatingBar
from ui.reader import LightPanel, LightVeil, ReaderFoot, ScrollPanel, SpeechPanel, TimerPanel

LAYOUTS = (("scroll", "scroll_page", "Sürekli kaydır"), ("page", "page_one", "Sayfa sayfa"),
           ("double", "book", "İki sayfa (kitap gibi)"))
READ_TOOLS = ("select", "highlight", "note", "copytext")      # okurken kullanılabilen araçlar
COMFORT_WIDTH = 940                                          # px; sürekli düzende sayfanın rahat okunan genişliği
SCROLL_PX = 7.0                                              # otomatik kaydırma: hız 1 = saniyede 7 px


class ReaderMixin:
    # =====================================================================
    # Ayarlar ve okuma kaydı
    # =====================================================================
    def _rs(self, key, default):
        """"reader/…" ayarını varsayılanın türünde okur (ini dosyası her şeyi metin döndürür)."""
        v = self.settings.value("reader/" + key, default)
        if isinstance(default, bool):
            return str(v).lower() == "true"
        if isinstance(default, int):
            try:
                return int(float(v))
            except (TypeError, ValueError):
                return default
        return str(v)

    def _reading_file(self) -> str:
        """Ayar dosyası .ini ise (testler) yanına, değilse %LOCALAPPDATA%\\PDFAnnotator altına."""
        fn = self.settings.fileName() if self.settings.format() == QSettings.Format.IniFormat else ""
        if fn:
            return os.path.join(os.path.dirname(os.path.abspath(fn)), "okuma.json")
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
        return os.path.join(base, "PDFAnnotator", "okuma.json")

    @property
    def reading_store(self) -> reading.ReadingStore:
        path = self._reading_file()
        cache = type(self).__dict__.get("_reading_stores")
        if cache is None:
            cache = {}
            type(self)._reading_stores = cache           # pencereler aynı kaydı paylaşır
        if path not in cache:
            cache[path] = reading.ReadingStore(path)
        return cache[path]

    def resume_enabled(self) -> bool:
        return self._rs("resume", True)

    def _remember_position(self, s, save=False) -> None:
        """Belgenin kaldığı yeri belleğe (ve istenirse diske) yazar."""
        if s is None or not s.path or not os.path.isfile(s.path) or s.pdf._closed:
            return
        shown = self.view._session is s and not self._overview()
        frac = self.view.position_frac() if shown else getattr(s, "resume_frac", 0.0) or 0.0
        if getattr(s, "forgot_at", None) == (s.current_page, round(frac, 3)):
            return                                       # veriler silindi, o günden beri yerinden oynamadı
        s.forgot_at = None
        self.reading_store.set_position(s.path, s.current_page, frac, s.pdf.page_count)
        if save:
            self.reading_store.save()

    def ask_delete_reading(self, title: str) -> str:
        """"doc" | "all" | "" (vazgeçildi). `title`: açık belge (yoksa boş). Testte sahtelenir."""
        box = QMessageBox(QMessageBox.Icon.Warning, "Okuma verilerini sil",
                          "Silinenler: okuma süresi, okunan sayfalar, hız ve kaldığınız yer.", parent=self)
        box.setInformativeText("Bu işlem geri alınamaz. Belgelerinize, notlarınıza ve işaretlerinize dokunulmaz; "
                               "günlük hedef gibi ayarlar kalır.")
        one = box.addButton("Yalnız bu belge", QMessageBox.ButtonRole.DestructiveRole) if title else None
        if one is not None:
            one.setToolTip(title)
        everything = box.addButton("Tümünü sil", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("Vazgeç", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        got = box.clickedButton()
        return "all" if got is everything else "doc" if one is not None and got is one else ""

    def delete_reading_data(self) -> bool:
        """Okuma kaydını (bu belge ya da tümü) kalıcı olarak siler; açık pencerelerdeki sayımlar da sıfırlanır."""
        s = self.active_session
        what = self.ask_delete_reading(s.title if s is not None else "")
        if not what:
            return False
        done = self.reading_store.clear() if what == "all" else self.reading_store.forget_doc(s.path)
        for w in type(self).windows or [self]:
            for x in w.sessions:
                if what == "all" or reading.ReadingStore.key(x.path) == reading.ReadingStore.key(s.path):
                    if getattr(x, "resume_frac", None) is not None:      # kayıttan gelen yer henüz gösterilmedi
                        x.resume_frac, x.current_page = None, 0
                    shown = w.view._session is x and not w._overview()
                    x.forgot_at = (x.current_page, round(w.view.position_frac() if shown else 0.0, 3))
            if what == "all":
                w.clock.elapsed = 0.0
            if w._reader_page is not None:               # şu anki sayfanın süresi baştan sayılır
                w._reader_page = (*w._reader_page[:2], w.clock.elapsed)
            w._reader_info()
            if w._popover == "timer":
                w._refresh_timer_panel()
        if done:
            self.toasts.show("Okuma verileri silindi." if what == "all" else "Bu belgenin okuma verileri silindi.", "success")
        else:
            QMessageBox.warning(self, "Silinemedi", "Okuma kaydı diskten silinemedi. Dosya başka bir programda açık olabilir:\n"
                                + self.reading_store.path)
        return done

    def _load_position(self, s) -> None:
        """Yeni açılan belgeyi kaldığı sayfaya ayarlar (gösterilince `_apply_resume` kaydırır)."""
        s.resume_frac = None
        if not self.resume_enabled():
            return
        pos = self.reading_store.position(s.path, s.pdf.page_count)
        if pos:
            s.current_page, s.resume_frac = pos

    def _apply_resume(self, s) -> None:
        frac, s.resume_frac = getattr(s, "resume_frac", None), None
        if frac is None or self._overview():
            if frac is not None:
                s.resume_frac = frac                     # tuvalde açıldı: düzenleyicide gösterilince uygulanır
            return
        self.view.scroll_to_frac(s.current_page, frac)
        self.toasts.show(f"Kaldığınız yerden açıldı: sayfa {s.current_page + 1}", "info",
                         action=("Başa dön", lambda: s in self.sessions and s is self.active_session and self.goto_page(0)))

    # =====================================================================
    # Işık (sayfa rengi) — düzenleyicide de okuma modunda da
    # =====================================================================
    def set_light(self, key, remember=True) -> None:
        """Sayfanın kâğıt/mürekkep rengini değiştirir. Yalnız ekrandaki görünümdür; dosyaya yazılmaz."""
        key = lightmodes.normalize(key)
        self.night_mode = key
        for v in self._views():
            v.set_invert(key)
        self.act_night.blockSignals(True)
        self.act_night.setChecked(lightmodes.is_dark(key))
        self.act_night.blockSignals(False)
        for k, a in self._light_actions.items():
            a.setChecked(k == (key or lightmodes.DEFAULT))
        if self._reader_on:
            if remember:
                self.settings.setValue("reader/light", key or lightmodes.DEFAULT)
            self._reader_style()

    def toggle_night_mode(self, checked: bool):
        self.set_light(self._rs("night", lightmodes.NIGHT) if checked else "")

    # =====================================================================
    # Okuma modu: kurulum
    # =====================================================================
    def _build_reader(self):
        ws = self.workspace
        self._reader_on = False
        self._reader_saved = {}
        self._reader_fit = True                          # kullanıcı elle yakınlaştırmadıkça pencereye uyar
        self._reader_page = None                         # (oturum, sayfa, süreölçerin o andaki değeri)
        self._reader_ticks = 0
        self.clock = reading.ReadingClock()
        self.focus_timer = reading.FocusTimer()
        self.speaker = None
        self._speech = None                              # (oturum, sayfa, cümleler, sıra)
        self._scroll_rest = 0.0
        self._present = None

        self.veil = LightVeil(ws)
        self.reader_foot = ReaderFoot(ws)
        self.reader_top = FloatingBar(ws, "readerBar", margins=(6, 5, 6, 5), spacing=4)
        b = self.reader_top.add_button("chevron_left", "Düzenlemeye dön (Esc)", lambda _=False: self.exit_reader(), size=36)
        b.setText("Okumayı bitir")
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setFixedSize(132, 34)
        self.reader_title = QLabel()
        self.reader_title.setObjectName("readerTitle")
        self.reader_top.add(self.reader_title)
        self.reader_top.add_separator()
        self.btn_reader_toc = self.reader_top.add_button("list", "İçindekiler", self._reader_toc, checkable=True, role="toggle", size=36)
        self.reader_top.add_button("present", "Sunum modu (Shift+F5)", lambda _=False: self.open_presentation(), size=36)
        self.reader_top.add_button("fit_page", "Tam ekran (F11)", lambda _=False: self.toggle_fullscreen(), size=36)

        bar = self.reader_bar = FloatingBar(ws, "readerBar", margins=(8, 6, 8, 6), spacing=2)
        bar.add_button("chevron_left", "Önceki sayfa (←)", lambda _=False: self.reader_step(-1), size=38)
        self.reader_page_edit = QLineEdit("1")
        self.reader_page_edit.setObjectName("pageEdit")
        self.reader_page_edit.setFixedWidth(46)
        self.reader_page_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.reader_page_edit.setValidator(QIntValidator(1, 99999, self))
        self.reader_page_edit.setToolTip("Sayfa numarasını yazıp Enter'a basın")
        self.reader_page_edit.returnPressed.connect(self._reader_goto_typed)
        bar.add(self.reader_page_edit)
        self.reader_total = QLabel("/ 1")
        self.reader_total.setObjectName("pageTotal")
        bar.add(self.reader_total)
        bar.add_button("chevron_right", "Sonraki sayfa (→)", lambda _=False: self.reader_step(1), size=38)
        bar.add_separator()
        self._layout_buttons = {}
        for key, ico, tip in LAYOUTS:
            self._layout_buttons[key] = bar.add_button(ico, tip, lambda _=False, k=key: self.set_reader_layout(k),
                                                       checkable=True, role="toggle", size=38)
        bar.add_separator()
        bar.add_button("minus", "Uzaklaştır (Ctrl -)", lambda _=False: self._reader_zoom(1 / 1.15), size=38)
        bar.add_button("fit_width", "Pencereye sığdır", lambda _=False: self._reader_refit(force=True), size=38)
        bar.add_button("plus", "Yakınlaştır (Ctrl +)", lambda _=False: self._reader_zoom(1.15), size=38)
        bar.add_separator()

        def labelled(ico, text, tip, slot):
            btn = bar.add_button(ico, tip, slot, checkable=True, role="toggle", size=38)
            btn.setText(text)
            btn.setObjectName("readBtn")
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            btn.setMinimumSize(38, 38)
            btn.setMaximumSize(16777215, 38)
            return btn

        self.btn_light = labelled("sun", "Işık", "Kâğıt rengi, ışık düzeyi, sıcaklık (L)", lambda _=False: self._reader_popover("light"))
        self.btn_focusline = labelled("focus_line", "Odak", "Satır odağı: yalnız okunan satırlar parlak kalır (F)",
                                      lambda on=False: self.set_line_focus(on))
        self.btn_autoscroll = labelled("auto_scroll", "Kaydır", "Otomatik kaydırma (O)", lambda _=False: self._reader_popover("scroll"))
        self.btn_speech = labelled("speaker", "Dinle", "Sesli okuma (S)", lambda _=False: self._reader_popover("speech"))
        bar.add_separator()
        self.btn_read_mark = bar.add_button("highlight", "Vurgula (H)", lambda on=False: self._reader_tool("highlight"),
                                            checkable=True, role="toggle", size=38)
        self.btn_read_note = bar.add_button("note", "Not ekle (N)", lambda on=False: self._reader_tool("note"),
                                            checkable=True, role="toggle", size=38)
        bar.add_separator()
        self.btn_clock = labelled("timer", "00:00", "Süre, günlük hedef ve sayaç (T)", lambda _=False: self._reader_popover("timer"))
        self.btn_clock.setObjectName("clockBtn")
        self._read_labels = [(b, b.text()) for b in (self.btn_light, self.btn_focusline, self.btn_autoscroll, self.btn_speech)]

        for w in (self.reader_top, self.reader_bar):
            w.hide()
        self._bar_anims = {}
        for w in (self.reader_top, self.reader_bar):
            a = QPropertyAnimation(w, b"pos", self)
            a.setDuration(170)
            a.setEasingCurve(QEasingCurve.Type.OutCubic)
            a.finished.connect(lambda w=w: w.setVisible(self._reader_on and self._bars_shown))
            self._bar_anims[w] = a
        self._bars_shown = True
        self._bars_timer = QTimer(self)
        self._bars_timer.setSingleShot(True)
        self._bars_timer.setInterval(2600)
        self._bars_timer.timeout.connect(lambda: self._show_reader_bars(False))
        self._reader_timer = QTimer(self)
        self._reader_timer.setInterval(1000)
        self._reader_timer.timeout.connect(self._reader_tick)
        self._auto_timer = QTimer(self)
        self._auto_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._auto_timer.setInterval(16)
        self._auto_timer.timeout.connect(self._auto_step)
        self._reader_panels = {}
        self._popover = ""
        for v in self._views():
            v.readKey.connect(lambda k: self._reader_space(1 if k == "next" else -1))
            v.viewport().installEventFilter(self)
        ws.setMouseTracking(True)

    def _panel(self, key):
        """Küçük pencereler ilk açılışta kurulur."""
        if key in self._reader_panels:
            return self._reader_panels[key]
        ws = self.workspace
        if key == "light":
            p = LightPanel(ws, self._light_cfg())
            p.modeChosen.connect(self.set_light)
            p.changed.connect(self._light_changed)
            p.select(self.night_mode)
        elif key == "timer":
            p = TimerPanel(ws, dict(goal=self._rs("goal", 0), idle=self._rs("idle", 4), work=self._rs("work", 25),
                                    rest=self._rs("rest", 5), count=self._rs("count", 30)))
            p.toggled.connect(self._toggle_clock)
            p.changed.connect(self._timer_changed)
            p.focusStart.connect(lambda: self._start_timer("focus"))
            p.countdownStart.connect(lambda: self._start_timer("countdown"))
            p.timerStop.connect(lambda: self._start_timer(""))
            p.deleteRequested.connect(self.delete_reading_data)
        elif key == "scroll":
            p = ScrollPanel(ws, self._rs("speed", 5))
            p.speedChanged.connect(lambda v: self.settings.setValue("reader/speed", v))
            p.toggled.connect(lambda: self.set_autoscroll(not self._auto_timer.isActive()))
        else:
            p = SpeechPanel(ws, self._rs("rate", 0))
            p.toggled.connect(self.toggle_speech)
            p.stepRequested.connect(self._speech_step)
            p.rateChanged.connect(self._speech_rate)
            p.voiceChosen.connect(self._speech_voice)
        self._reader_panels[key] = p
        return p

    def _light_cfg(self) -> dict:
        return dict(brightness=self._rs("brightness", 100), warmth=self._rs("warmth", 0), focus=self._rs("focus", False),
                    focus_h=self._rs("focus_h", 96), keep_photos=self._rs("keep_photos", True), auto=self._rs("auto", False),
                    night=self._rs("night", lightmodes.NIGHT), night_from=self._rs("night_from", 20),
                    night_to=self._rs("night_to", 7))

    # =====================================================================
    # Giriş / çıkış
    # =====================================================================
    def toggle_reader(self):
        if self._reader_on:
            self.exit_reader()
        else:
            self.enter_reader()

    def enter_reader(self):
        """F9: araçlar gizlenir, sayfa ortada kalır."""
        s = self.active_session
        if s is None:
            self.toasts.show("Okumak için önce bir belge açın.", "info")
            return
        if self._reader_on:
            return
        if self._comparing():
            self.act_compare.setChecked(False)
        if self._overview():
            self._go_doc(s)
        self._finish_text_edit()
        v = self.view
        self._reader_saved = dict(tool=self.state.tool, side=self.side.is_open(), zoom=v.zoom(), dark=self.dark_mode,
                                  light=self.night_mode, frac=v.position_frac())
        self._select_tool("select")
        v.scene_obj.clearSelection()
        self._reader_on = True
        self.topbar.hide()
        self.side.hide()
        self.btn_reader_toc.setChecked(False)
        v.reading = True
        v.setViewportMargins(0, 0, 0, ReaderFoot.HEIGHT)
        v.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        v.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._light_changed(save=False)
        self.set_light(self._auto_light(self._rs("light", "krem")), remember=False)
        self.clock = reading.ReadingClock(self._rs("idle", 4) * 60)
        now = time.monotonic()
        self.clock.start(now)
        self._reader_page = (s, s.current_page, 0.0)
        self._reader_timer.start()
        self._layout_overlays()
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)      # yeni ölçüler hemen geçerli olsun
        self.set_reader_layout(self._rs("layout", "scroll"), save=False, frac=self._reader_saved["frac"])
        self._reader_info()
        self._layout_reader()
        self._show_reader_bars(True)
        v.setFocus()

    def exit_reader(self):
        if not self._reader_on:
            return
        self.set_autoscroll(False)
        self.stop_speech()
        self._leave_page()
        s, v, saved = self.active_session, self.main_view, self._reader_saved
        self._remember_position(s, save=True)
        page, frac = v.current_page, v.position_frac()
        self._reader_timer.stop()
        self.clock.pause()
        self.focus_timer.stop()
        self._reader_on = False
        self._close_popover()
        for w in (self.reader_top, self.reader_bar, self.reader_foot, self.veil):
            w.hide()
        v.reading = False
        v.setViewportMargins(0, 0, 0, CANVAS_BOTTOM_INSET)
        v.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        v.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.topbar.show()
        if self.dark_mode != saved["dark"]:
            self.dark_mode = saved["dark"]
        self._apply_style()
        self.set_light(saved["light"])
        self._show_center()
        if saved["side"] and s is not None and not self.side.is_open():
            self.side.show_page(self._last_side_page or "pages", animate=False)
        elif not saved["side"]:
            self.side.collapse(animate=False)
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        v.set_page_layout(1, False, False)
        v.set_zoom(saved["zoom"])
        if s is not None and v._session is s:
            v.scroll_to_frac(page, frac)
        self._select_tool(saved["tool"])
        self._layout_overlays()

    # =====================================================================
    # Görünüm
    # =====================================================================
    def _reader_style(self):
        """Çubukların ve boşluğun rengi ışıkla uyumlu olur: gece parlak beyaz çubuk göz almasın."""
        m = lightmodes.mode(self.night_mode)
        if self.dark_mode != m.dark:
            self.dark_mode = m.dark
            self._apply_style()
            self._layout_reader()                         # yazı ölçüleri değişmiş olabilir
        self.view.set_canvas_color(QColor(m.canvas))
        self.veil.canvas = QColor(m.canvas)
        self.veil.refresh()
        self.reader_foot.ink = QColor(m.ink)
        self.reader_foot.update()
        for bar in (self.reader_top, self.reader_bar):
            bar.refresh_theme()
        if "light" in self._reader_panels:
            self._reader_panels["light"].select(self.night_mode)

    def _auto_light(self, chosen: str) -> str:
        """"Akşam kendiliğinden" açıksa saate göre koyu ışık; değilse seçilen."""
        cfg = self._light_cfg()
        if not cfg["auto"]:
            return chosen
        hour = datetime.datetime.now().hour
        return lightmodes.scheduled(hour, chosen if not lightmodes.is_dark(chosen) else "krem", cfg["night"],
                                    cfg["night_from"], cfg["night_to"])

    def _light_changed(self, save=True):
        if save and "light" in self._reader_panels:
            before = self._light_cfg()
            vals = self._reader_panels["light"].values()
            for k, val in vals.items():
                self.settings.setValue("reader/" + k, val)
            if any(before[k] != vals[k] for k in ("auto", "night", "night_from", "night_to")):
                self.set_light(self._auto_light(self._rs("light", "krem")), remember=False)
        cfg = self._light_cfg()
        v = self.veil
        v.brightness, v.warmth, v.focus, v.focus_h = cfg["brightness"], cfg["warmth"], cfg["focus"], cfg["focus_h"]
        v.refresh()
        self.btn_focusline.setChecked(cfg["focus"])
        if PDFDocument.keep_photos != cfg["keep_photos"]:
            PDFDocument.keep_photos = cfg["keep_photos"]
            for view in self._views():
                view.drop_renders()

    def set_line_focus(self, on: bool):
        self.settings.setValue("reader/focus", bool(on))
        self.veil.focus = bool(on)
        self.veil.refresh()
        self.btn_focusline.setChecked(bool(on))
        if "light" in self._reader_panels:
            self._reader_panels["light"].chk_focus.setChecked(bool(on))

    def set_reader_layout(self, key: str, save=True, frac=None):
        if key not in self._layout_buttons:
            key = "scroll"
        v = self.view
        if frac is None:
            frac = v.position_frac()
        page = v.current_page
        v.set_page_layout(2 if key == "double" else 1, key == "double" and self._has_cover(), key != "scroll")
        for k, b in self._layout_buttons.items():
            b.setChecked(k == key)
        self._reader_layout = key
        if save:
            self.settings.setValue("reader/layout", key)
        self._reader_refit(force=True)
        v.scroll_to_frac(page, frac if key == "scroll" else 0.0)
        self._reader_info()

    def _has_cover(self) -> bool:
        """İki sayfalı düzende ilk sayfa kapak sayılır (kitapta olduğu gibi 2–3, 4–5 karşılıklı gelir)."""
        return self.active_session is not None and self.active_session.pdf.page_count > 2

    def _reader_zoom(self, factor: float):
        self._reader_fit = False
        self.view.animate_zoom(self.view.zoom() * factor)

    def _reader_refit(self, force=False):
        """Sayfayı pencereye uydurur; kullanıcı elle yakınlaştırdıysa pencere değişince dokunmaz."""
        if not self._reader_on or not self.view._pages or not (force or self._reader_fit):
            return
        self._reader_fit = True
        v = self.view
        page, frac = v.current_page, v.position_frac()
        if self._reader_layout == "scroll":
            w = v._pages[page].w
            room = v.viewport().width() - 48
            v.set_zoom(min(room, COMFORT_WIDTH) / max(1.0, w))
            v.scroll_to_frac(page, frac)
        else:
            v.fit_page()

    def _layout_reader(self):
        """Çubukları, örtüyü ve alt satırı pencereye yerleştirir."""
        if not self._reader_on:
            return
        W, H = self.workspace.width(), self.workspace.height()
        self.veil.setGeometry(0, 0, W, H)
        self.reader_foot.setGeometry(0, H - ReaderFoot.HEIGHT, W, ReaderFoot.HEIGHT)
        self.reader_foot.show()
        for bar in (self.reader_bar, self.reader_top):    # gizliyken stil uygulanmaz, ölçü yanlış çıkar
            for w in (bar, *bar.findChildren(QWidget)):
                w.ensurePolished()
        for on in (True, False):                          # dar pencerede düğme yazıları gizlenir
            for b, text in self._read_labels:
                b.setText(text if on else "")
                b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if on
                                     else Qt.ToolButtonStyle.ToolButtonIconOnly)
            self.reader_bar.fit()
            if self.reader_bar.width() <= W - 24:
                break
        t = self.active_session.title if self.active_session else ""
        room = max(120, min(420, W - 420))
        self.reader_title.setText(self.reader_title.fontMetrics().elidedText(t, Qt.TextElideMode.ElideMiddle, room))
        self.reader_top.fit()
        self.veil.refresh()
        self.reader_foot.raise_()
        self._place_reader_bars(animate=False)

    def _bar_spots(self, shown: bool):
        W, H = self.workspace.width(), self.workspace.height()
        top, bar = self.reader_top, self.reader_bar
        return {top: QPoint((W - top.width()) // 2, 12 if shown else -top.height() - 24),
                bar: QPoint((W - bar.width()) // 2, H - bar.height() - 14 if shown else H + 24)}

    def _place_reader_bars(self, animate=True):
        motion = animate and not workspace.reduce_motion()
        for w, p in self._bar_spots(self._bars_shown).items():
            a = self._bar_anims[w]
            a.stop()
            if self._bars_shown:
                w.show()
                w.raise_()
            if motion:
                a.setStartValue(w.pos())
                a.setEndValue(p)
                a.start()
            else:
                w.move(p)
                w.setVisible(self._reader_on and self._bars_shown)

    def _show_reader_bars(self, on: bool):
        if not self._reader_on:
            return
        if not on and (self._popover or self.reader_page_edit.hasFocus()
                       or self.reader_bar.underMouse() or self.reader_top.underMouse()):
            self._bars_timer.start()
            return
        if on:
            self._bars_timer.start()
        if on != self._bars_shown or on and not self.reader_bar.isVisible():
            self._bars_shown = on
            self._place_reader_bars()

    def _reader_mouse(self, pos: QPoint):
        """Fare kıpırdadı: satır odağı izler; alt/üst kenara yaklaşınca çubuklar belirir."""
        self.clock.touch(time.monotonic())
        self.veil.set_focus_y(pos.y())
        H = self.workspace.height()
        if pos.y() > H - 110 or pos.y() < 80:
            self._show_reader_bars(True)

    def _reader_popover(self, key: str):
        anchors = {"light": self.btn_light, "scroll": self.btn_autoscroll, "speech": self.btn_speech, "timer": self.btn_clock}
        was = self._popover
        self._close_popover()
        if was == key:
            return
        p = self._panel(key)
        if key == "speech":
            self._fill_voices()
        elif key == "timer":
            self._refresh_timer_panel()
        self._popover = key
        anchors[key].setChecked(True)
        self._show_reader_bars(True)
        p.open_above(anchors[key])

    def _close_popover(self):
        if self._popover:
            self._reader_panels[self._popover].hide()
        self._popover = ""
        self.btn_light.setChecked(False)
        self.btn_clock.setChecked(False)
        self.btn_autoscroll.setChecked(self._auto_timer.isActive())
        self.btn_speech.setChecked(self._speech is not None)

    def _reader_toc(self, *_a):
        on = not self.side.isVisible()
        if on:
            self.side.show()
            self.side.show_page("toc" if self.active_session.pdf.toc() else "pages", animate=False)
        else:
            self.side.hide()
        self.btn_reader_toc.setChecked(on)

    def _reader_tool(self, tool: str):
        """Okurken vurgu/not: düğme basılı kaldıkça araç seçili kalır."""
        self._select_tool("select" if self.state.tool == tool else tool)
        self.btn_read_mark.setChecked(self.state.tool == "highlight")
        self.btn_read_note.setChecked(self.state.tool == "note")

    def _reader_key(self, tool: str) -> bool:
        """Okuma modunda tek harfli tuşlar: okuma araçları olduğu gibi, öbürleri okuma işlevlerine gider."""
        if tool in ("highlight", "note"):
            self._reader_tool(tool)
        elif tool in READ_TOOLS:
            self._select_tool(tool)
        elif tool == "line":
            self._reader_popover("light")
        elif tool == "form":
            self.set_line_focus(not self.veil.focus)
        elif tool == "oval":
            self.set_autoscroll(not self._auto_timer.isActive())
        elif tool == "stamp":
            self.toggle_speech()
        elif tool == "text":
            self._reader_popover("timer")
        else:
            return False
        return True

    def _reader_escape(self):
        if self._popover:
            self._close_popover()
        elif self.state.tool != "select":
            self._reader_tool(self.state.tool)
        elif self._auto_timer.isActive():
            self.set_autoscroll(False)
        elif self._speech is not None:
            self.stop_speech()
        else:
            self.exit_reader()

    # =====================================================================
    # Gezinme
    # =====================================================================
    def reader_step(self, step: int):
        s = self.active_session
        if s is None:
            return
        target = self.view.step_target(step)
        if target != s.current_page or self.view.page_layout()[2]:
            self.goto_page(target)

    def _reader_goto_typed(self):
        if self.active_session:
            self.goto_page(int(self.reader_page_edit.text() or 1) - 1)
            self.view.setFocus()

    def _reader_space(self, step: int):
        if not self._reader_on:
            return
        if self._auto_timer.isActive() or getattr(self, "_auto_paused", False):
            self._auto_paused = self._auto_timer.isActive()
            (self._auto_timer.stop if self._auto_paused else self._auto_timer.start)()
            self.status.setText("Kaydırma duraklatıldı (Boşluk sürdürür)" if self._auto_paused else "Kaydırma sürüyor")
            return
        self.view.page_scroll(step)

    def _reader_page_changed(self, index: int):
        """Sayfa değişti: önceki sayfada geçen süre işlenir."""
        if not self._reader_on:
            return
        cur = self._reader_page
        if cur is None or cur[0] is not self.active_session or cur[1] != index:
            self._leave_page()
            self._reader_page = (self.active_session, index, self.clock.elapsed)
        self.clock.touch(time.monotonic())
        self._reader_info()

    def _leave_page(self):
        cur, self._reader_page = self._reader_page, None
        if cur is None:
            return
        s, page, t0 = cur
        spent = self.clock.elapsed - t0
        pages = [page]
        v = self.view
        if v._session is s and v.page_layout()[0] == 2 and page < len(v._row_of):
            pages = v._rows[v._row_of[page]]              # iki sayfa birlikte okundu: süre bölüşülür
        fresh = [self.reading_store.page_done(s.path, p, spent / len(pages)) for p in pages]
        goal = self._rs("goal", 0)
        if goal and any(fresh):
            done = self.reading_store.today()[1]
            if done >= goal > done - sum(fresh):
                self.toasts.show(f"Günlük hedef tamam: {done} sayfa.", "success")

    def _chapter(self, s, page: int) -> str:
        toc = getattr(s, "_toc_cache", None)
        if toc is None or toc[0] != s.pdf.layout_rev:
            toc = s._toc_cache = (s.pdf.layout_rev, [(p, t) for _l, t, p in s.pdf.toc()])
        name = ""
        for p, title in toc[1]:
            if p <= page + 1:
                name = title
        return name

    def _reader_info(self):
        s = self.active_session
        if not self._reader_on or s is None:
            return
        n, page = s.pdf.page_count, min(s.current_page, s.pdf.page_count - 1)
        row = self.view._rows[self.view._row_of[page]] if page < len(self.view._row_of) else [page]
        frac = min(1.0, (row[-1] + (self.view.position_frac() if len(row) == 1 and not self.view.page_layout()[2] else 1)) / n)
        left = self.reading_store.remaining(s.path, page, n)
        label = f"{row[0] + 1}–{row[-1] + 1} / {n}" if len(row) > 1 else f"{page + 1} / {n}"
        self.reader_foot.set_info(self._chapter(s, page), label,
                                  f"%{round(frac * 100)}" + (f"  ·  kalan yaklaşık {reading.fmt_duration(left)}" if left else ""), frac)
        if not self.reader_page_edit.hasFocus():
            self.reader_page_edit.setText(str(page + 1))
        self.reader_total.setText(f"/ {n}")

    # =====================================================================
    # Süre, hedef, sayaç
    # =====================================================================
    def _reader_tick(self):
        """Saniyede bir: okunan süre, sayaç ve alt satır."""
        now = time.monotonic()
        if self._auto_timer.isActive() or self._speech is not None:
            self.clock.touch(now)                         # eller serbest okuma da okumadır
        active = self.isActiveWindow() or QGuiApplication.platformName() == "offscreen"
        if not active and self.clock.running:
            self.clock._last = None                       # başka pencerede geçen süre sayılmaz
            dt = 0.0
        else:
            dt = self.clock.tick(now)
        s = self.active_session
        if s is not None:
            self.reading_store.add_time(s.path, dt)
        event = self.focus_timer.tick(dt if self.focus_timer.phase == "work" else 1.0)
        if event:
            self._timer_event(event)
        self._reader_ticks += 1
        if self._reader_ticks % 30 == 0:
            self._remember_position(s, save=True)
            if self._rs("auto", False):
                want = self._auto_light(self._rs("light", "krem"))
                if want != (self.night_mode or lightmodes.DEFAULT):
                    self.set_light(want, remember=False)
        t = self.focus_timer
        shown = t.left if t.active else self.clock.elapsed
        self.btn_clock.setText(("Mola " if t.phase == "rest" and t.active else "") + reading.fmt_clock(shown))
        self.btn_clock.setIcon(icon("timer" if self.clock.running else "pause", "toggle"))
        self._reader_info()
        if self._popover == "timer":
            self._refresh_timer_panel()

    def _timer_event(self, event: str):
        QApplication.beep()
        text = {"rest": f"{self._rs('work', 25)} dakika doldu. {self._rs('rest', 5)} dakika mola: gözlerinizi uzağa dinlendirin.",
                "work": "Mola bitti, okumaya devam.", "done": "Süre doldu."}[event]
        if event != "work":
            self.set_autoscroll(False)
        self.toasts.show(text, "info", timeout_ms=9000)

    def _refresh_timer_panel(self):
        s, p = self.active_session, self._panel("timer")
        p.show_state(self.clock.elapsed, self.clock.running, self.clock.is_idle(time.monotonic()), self.focus_timer)
        if s is not None:
            p.show_stats(self.reading_store, s.path, s.current_page, s.pdf.page_count)

    def _toggle_clock(self):
        if self.clock.running:
            self.clock.pause()
        else:
            self.clock.start(time.monotonic())
        self.focus_timer.paused = not self.clock.running
        self._refresh_timer_panel()

    def _timer_changed(self):
        vals = self._panel("timer").values()
        for k, val in vals.items():
            self.settings.setValue("reader/" + k, val)
        self.clock.idle_sec = vals["idle"] * 60
        self._refresh_timer_panel()

    def _start_timer(self, kind: str):
        t = self.focus_timer
        if kind == "focus":
            t.start_focus(self._rs("work", 25), self._rs("rest", 5))
        elif kind == "countdown":
            t.start_countdown(self._rs("count", 30))
        else:
            t.stop()
        if kind and not self.clock.running:
            self.clock.start(time.monotonic())
        self._refresh_timer_panel()

    # =====================================================================
    # Otomatik kaydırma
    # =====================================================================
    def set_autoscroll(self, on: bool):
        self._auto_paused = False
        self._scroll_rest = 0.0
        self._auto_page_t = time.monotonic()
        self._auto_last = time.monotonic()
        if on and self._reader_on:
            self._auto_timer.start()
            if self._popover == "scroll":
                self._close_popover()
        else:
            self._auto_timer.stop()
        self.btn_autoscroll.setChecked(self._auto_timer.isActive())
        if "scroll" in self._reader_panels:
            self._reader_panels["scroll"].show_running(self._auto_timer.isActive())

    def _auto_step(self):
        now = time.monotonic()
        dt, self._auto_last = min(0.1, now - self._auto_last), now
        v = self.view
        vbar = v.verticalScrollBar()
        px = self._rs("speed", 5) * SCROLL_PX
        paged = v.page_layout()[2]
        if vbar.value() >= vbar.maximum():
            if not paged:
                self.set_autoscroll(False)
                self.toasts.show("Belgenin sonuna gelindi.", "info")
                return
            # sayfa sayfa düzende bekleme süresi, sayfa boyunun kaydırılması kadar sürer
            if now - self._auto_page_t >= v.viewport().height() / px:
                self._auto_page_t = now
                if not v.turn(1):
                    self.set_autoscroll(False)
            return
        self._auto_page_t = now
        self._scroll_rest += px * dt
        whole = int(self._scroll_rest)
        if whole:
            self._scroll_rest -= whole
            vbar.setValue(vbar.value() + whole)

    # =====================================================================
    # Sesli okuma
    # =====================================================================
    def make_speaker(self):
        """Testte sahtelenir."""
        return speech.Speaker(self)

    def _get_speaker(self):
        if self.speaker is None:
            self.speaker = self.make_speaker()
            self.speaker.finished.connect(lambda: self._speech_step(1, auto=True))
            self.speaker.failed.connect(self._speech_failed)
            self.speaker.set_rate(self._rs("rate", 0))
            self.speaker.set_voice(self._voice_key())
            self._rate_timer = QTimer(self)                  # hız değişince cümle yeni hızla baştan okunur
            self._rate_timer.setSingleShot(True)
            self._rate_timer.setInterval(300)
            self._rate_timer.timeout.connect(lambda: self._speech_step(0))
        return self.speaker

    def _voice_key(self, text: str = "") -> str:
        """Kullanıcının seçtiği ses; seçmediyse (ya da o ses artık yoksa) metnin diline uygun olan."""
        want = self._rs("voice", "")
        return want if want in [k for k, _l in self.speaker.voices()] else self.speaker.voice_for(text)

    def _fill_voices(self):
        sp, p = self._get_speaker(), self._panel("speech")
        voices = sp.voices()
        auto = [("", "Metnin diline göre")] if len(voices) > 1 else []
        p.set_voices(auto + voices, self._rs("voice", ""))
        p.note.setText(speech.NO_TURKISH if not sp.turkish_available() else
                       "Yerleşik ses Türkçe metinler içindir. Ses bu bilgisayarda üretilir, internet gerekmez.")
        p.note.setVisible(not sp.turkish_available() or voices[0][0] == sp.BUILTIN)
        p.btn.setEnabled(bool(voices))

    def _speech_rate(self, v: int):
        self.settings.setValue("reader/rate", v)
        self._get_speaker().set_rate(v)
        if self._speech is not None:
            self._rate_timer.start()

    def _speech_voice(self, key: str):
        self.settings.setValue("reader/voice", key)
        self._get_speaker()
        s = self._speech
        self.speaker.set_voice(self._voice_key(" ".join(x.text for x in s[2]) if s is not None and s[2] else ""))
        self._speech_step(0)                                 # okunuyorsa cümle yeni sesle baştan

    def toggle_speech(self):
        if self._speech is not None:
            self.stop_speech()
            return
        sp = self._get_speaker()
        if not sp.available:
            self.toasts.show("Bu bilgisayarda metin okuma sesi yok. " + speech.NO_TURKISH, "warning", timeout_ms=9000)
            return
        self._speech_load(self.active_session, self.active_session.current_page, 0)

    def _speech_load(self, s, page: int, at: int):
        """Sayfanın cümlelerini hazırlar ve `at` sıradakinden okumaya başlar (-1: sonuncu)."""
        self._speech = (s, page, None, at)
        self._speech_ui()

        def ready(entry):
            cur = self._speech
            if cur is None or cur[0] is not s or cur[1] != page or cur[2] is not None:
                return                                    # bu arada durduruldu ya da başka sayfaya geçildi
            items = speech.sentences(entry["words"]) if entry else []
            if not items:
                if page + 1 < s.pdf.page_count and entry is not None:
                    self._speech_load(s, page + 1, 0)     # boş/resimli sayfa atlanır
                else:
                    self.stop_speech()
                    self.toasts.show("Bu sayfada okunacak metin bulunamadı.", "info")
                return
            if at == 0 and not self._get_speaker().turkish_available() \
                    and speech.looks_turkish(" ".join(i.text for i in items)) and not getattr(self, "_voice_warned", False):
                self._voice_warned = True
                self.stop_speech()
                self.toasts.show(speech.NO_TURKISH, "warning", timeout_ms=12000,
                                 action=("Yine de oku", lambda: self._speech_load(s, page, 0)))
                return
            self.speaker.set_voice(self._voice_key(" ".join(x.text for x in items)))
            self._speech = (s, page, items, len(items) - 1 if at < 0 else min(at, len(items) - 1))
            self._speech_say()
        self.ensure_words(s, page, then=ready, user=True)

    def _speech_say(self):
        s, page, items, i = self._speech
        if s is not self.active_session or s not in self.sessions:
            self.stop_speech()
            return
        if s.current_page != page:
            self.goto_page(page)
        self.view.set_marks(page, items[i].rects)
        r = items[i].rects[0]
        y = self.view.mapFromScene(self.view._pages[page].mapToScene(r.topLeft())).y()
        H = self.view.viewport().height()
        if not 0.08 * H < y < 0.72 * H:                   # okunan satır görünür alanda kalsın
            self.view._smooth_scroll_by(int(y - 0.28 * H))
        self._get_speaker().say(items[i].text)
        if i + 1 < len(items):
            self.speaker.prepare(items[i + 1].text)

    def _speech_step(self, d: int, auto=False):
        if self._speech is None or self._speech[2] is None:
            return
        if not auto:
            self._get_speaker().stop()
        s, page, items, i = self._speech
        i += d
        if 0 <= i < len(items):
            self._speech = (s, page, items, i)
            self._speech_say()
        elif i < 0 and page > 0:
            self._speech_load(s, page - 1, -1)
        elif i >= len(items) and page + 1 < s.pdf.page_count:
            self._speech_load(s, page + 1, 0)
        elif i >= len(items):
            self.stop_speech()
            self.toasts.show("Belgenin sonuna gelindi.", "info")

    def stop_speech(self):
        if self.speaker is not None:
            self.speaker.stop()
        if self._speech is not None:
            self._speech = None
            for v in self._views():
                v.set_marks(-1, [])
        self._speech_ui()

    def _speech_failed(self, msg: str):
        self.stop_speech()
        self.toasts.show(f"Sesli okuma durdu: {msg}", "warning")

    def _speech_ui(self):
        self.btn_speech.setChecked(self._speech is not None or self._popover == "speech")
        if "speech" in self._reader_panels:
            self._reader_panels["speech"].show_running(self._speech is not None)

    # =====================================================================
    # Sunum modu
    # =====================================================================
    def open_presentation(self):
        """Shift+F5: belgeyi tam ekranda sayfa sayfa gösterir (lazer işaretçi, geri sayım, siyah ekran)."""
        s = self.active_session
        if s is None:
            self.toasts.show("Sunum için önce bir belge açın.", "info")
            return
        self._finish_text_edit()
        self.set_autoscroll(False)
        self.stop_speech()
        from ui.present import PresentWindow
        if self._present is not None:
            self._present.close()
        self._present = PresentWindow(self, s, s.current_page, self._rs("present_min", 0), self.pick_present_screen())
        self._present.closed.connect(self._presentation_closed)
        self._present.start()

    def pick_present_screen(self):
        """İkinci ekran varsa sunum orada açılır, bu ekranda konuşmacı penceresi kalır. Testte sahtelenir."""
        here = self.screen()
        return next((sc for sc in QGuiApplication.screens() if sc is not here), here)

    def _presentation_closed(self, page: int, minutes: int):
        self.settings.setValue("reader/present_min", minutes)
        self._present = None
        if self.active_session is not None:
            self.goto_page(page)
        self.activateWindow()

    # =====================================================================
    # Olaylar
    # =====================================================================
    def _reader_event(self, obj, ev) -> bool:
        """Sayfa görünümünün fare olayları (MainWindow.eventFilter çağırır)."""
        if obj is not self.view.viewport():
            return False
        et = ev.type()
        if et == QEvent.Type.MouseMove:
            self._reader_mouse(self.view.viewport().mapTo(self.workspace, ev.position().toPoint()))
        elif et in (QEvent.Type.MouseButtonPress, QEvent.Type.Wheel, QEvent.Type.KeyPress):
            self.clock.touch(time.monotonic())
            if et == QEvent.Type.MouseButtonPress and self._popover:
                self._close_popover()
                return True                               # ilk tıklama yalnız pencereciği kapatır
        return False

    def make_read_button(self) -> QToolButton:
        b = QToolButton()
        b.setObjectName("secondaryTb")
        b.setIcon(icon("book"))
        b.setText("Oku")
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setToolTip("Okuma modu: sade ekran, göz yormayan ışık, süre ve hedef (F9)")
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(lambda _=False: self.enter_reader())
        return b

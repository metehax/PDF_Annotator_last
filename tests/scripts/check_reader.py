"""Okuma modu: ışık kipleri, sayfa düzenleri, kaldığı yer, süre/hedef/sayaç, otomatik kaydırma, sesli okuma, sunum."""
import os, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))
os.chdir(ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "windows")
import numpy as np
import pymupdf as fitz
from PySide6.QtCore import QObject, QPoint, QSettings, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

tmp = tempfile.mkdtemp(prefix="rd_")
ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""), flush=True)


app = QApplication.instance() or QApplication(sys.argv)
import main_window as mw
import lightmodes, reading, speech, workspace

workspace.reduce_motion = lambda: True


def pump(cond=lambda: False, secs=0.3):
    t = time.time()
    while not cond() and time.time() - t < secs:
        app.processEvents(); time.sleep(0.005)
    return cond()


# ====================== ışık kipleri (çekirdek) ======================
px = np.array([[[255, 255, 255], [0, 0, 0], [200, 30, 30]]], np.uint8)
sep = lightmodes.recolor(px, "sepya")
check("sepya: beyaz kâğıt, siyah mürekkep rengine döner",
      tuple(sep[0, 0]) == (0xf1, 0xe2, 0xc4) and tuple(sep[0, 1]) == (0x46, 0x34, 0x1f), sep.tolist())
gece = lightmodes.recolor(px, "gece")
check("gece: zemin koyu, yazı açık", gece[0, 0].max() < 40 and gece[0, 1].min() > 180, gece.tolist())
check("gece: kırmızı yazı kırmızı kalır", gece[0, 2][0] > gece[0, 2][1] + 60 and gece[0, 2][0] > gece[0, 2][2] + 60, gece.tolist())
check("bütün ışıklarda yazı rahat okunur (karşıtlık ≥ 6)", all(lightmodes.contrast(m.paper, m.ink) >= 6 for m in lightmodes.MODES))
check("eski gece modu değeri tanınır", lightmodes.normalize(True) == "gece" and lightmodes.normalize(False) == ""
      and lightmodes.normalize("beyaz") == "" and lightmodes.normalize("yok") == "")
check("saate göre ışık gece yarısını aşar", [lightmodes.scheduled(h, "krem", "gece", 20, 7) for h in (19, 20, 2, 7)]
      == ["krem", "gece", "gece", "krem"])
keep = lightmodes.recolor(np.full((10, 10, 3), 200, np.uint8), "gece", [(0, 0, 5, 5)])
check("koyu ışıkta fotoğraf ters çevrilmez", keep[2, 2, 0] == 176 and keep[8, 8, 0] < 90, keep[:, :, 0].tolist())


def img_doc(rot):
    d = fitz.open(); p = d.new_page(width=400, height=600)
    pm = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 100, 60)); pm.clear_with(180)
    p.insert_image(fitz.Rect(40, 60, 240, 180), pixmap=pm)
    p.set_rotation(rot)
    return d[0], d


for rot in (0, 90):
    pg, d = img_doc(rot)
    b = lightmodes.photo_boxes(pg)
    pm = pg.get_pixmap(alpha=False)
    a = np.frombuffer(pm.samples, np.uint8).reshape(pm.height, pm.width, 3)
    ys, xs = np.where(a[:, :, 0] < 250)
    real = (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1)
    check(f"fotoğraf kutusu doğru yerde ({rot}°)", len(b) == 1 and all(abs(x - y) <= 2 for x, y in zip(b[0], real)), f"{b} {real}")

# ====================== okuma çekirdeği ======================
check("sayfa listesi sıkışır ve geri açılır", reading.pack_pages({0, 1, 2, 5}) == "0-2,5" and reading.unpack_pages("0-2,5") == {0, 1, 2, 5})
st = reading.ReadingStore(os.path.join(tmp, "o.json"))
check("baştaki sayfa hatırlanmaz", (st.set_position("a.pdf", 0, 0.0, 9), st.position("a.pdf", 9))[1] is None)
st.set_position("a.pdf", 4, 0.5, 9)
check("kaldığı yer; sayfa sayısı değişirse kullanılmaz", st.position("a.pdf", 9) == (4, 0.5) and st.position("a.pdf", 8) is None)
check("çevrilip geçilen sayfa okunmuş sayılmaz", not st.page_done("a.pdf", 0, 1.0, "2026-01-05") and st.pages_read("a.pdf") == 0)
for i in range(4):
    st.page_done("a.pdf", i, 60, "2026-01-05")
check("hız ve kalan süre", st.pace("a.pdf") == 60 and st.remaining("a.pdf", 4, 9) == 300)
check("aynı sayfa ikinci kez sayılmaz", not st.page_done("a.pdf", 0, 60, "2026-01-05") and st.today("2026-01-05")[1] == 4)
st.add_time("a.pdf", 600, "2026-01-05"); st.add_time("a.pdf", 600, "2026-01-04")
check("aralıksız gün ve hafta", st.streak(0, "2026-01-05") == 2 and st.streak(4, "2026-01-05") == 1
      and st.streak(0, "2026-01-06") == 2 and len(st.week("2026-01-05")) == 7 and st.week("2026-01-05")[-1][1] == 600)
st.save()
check("kayıt dosyadan geri gelir", reading.ReadingStore(st.path).position("a.pdf", 9) == (4, 0.5))
st.set_position("b.pdf", 2, 0.5, 9); st.add_time("b.pdf", 60, "2026-01-05")
check("bir belgenin kaydı silinir, öbürü ve günler kalır", st.forget_doc("a.pdf") and reading.ReadingStore(st.path).position("a.pdf", 9) is None
      and st.position("b.pdf", 9) == (2, 0.5) and st.today("2026-01-05")[0] == 660)
check("istatistik okumak kayıt açmaz", (st.pages_read("yok.pdf"), st.pace("yok.pdf"), st.seconds("yok.pdf")) == (0, None, 0.0)
      and st.key("yok.pdf") not in st.docs)
open(st.path + ".part", "w").write("yarim")
check("hepsi silinince diskte de iz kalmaz", st.clear() and not os.path.exists(st.path) and not os.path.exists(st.path + ".part")
      and not st.docs and not st.days and st.save() and not os.path.exists(st.path))
real_rm, os.remove = os.remove, lambda p: (_ for _ in ()).throw(PermissionError(p)) if p == st.path else real_rm(p)
open(st.path, "w", encoding="utf-8").write('{"docs": {"x": {"page": 3}}, "days": {}}')
check("dosya silinemezse içi boşaltılır", st.clear() and "\"x\"" not in open(st.path, encoding="utf-8").read())
os.remove = real_rm
open(st.path, "w").write("{bozuk")
check("bozuk kayıt okumayı engellemez", reading.ReadingStore(st.path).docs == {})
c = reading.ReadingClock(idle_sec=10)
c.start(0); c.tick(1); c.tick(2)
check("süre işler", c.elapsed == 2)
c.tick(20)
check("uyku / donma sayılmaz", c.elapsed == 2)
c.touch(20); c.tick(21); c.pause(); c.tick(25)
check("duraklatınca durur", c.elapsed == 3)
c.start(30); c.tick(39); c.tick(41)
check("hareket kesilince durur", c.elapsed == 12, c.elapsed)
t = reading.FocusTimer(); t.start_focus(1, 0.5)
check("odak → mola → odak", [t.tick(59), t.tick(1), t.tick(30)] == ["", "rest", "work"] and t.rounds == 1)
t.start_countdown(1)
check("geri sayım biter", t.tick(61) == "done" and not t.active)
check("süre yazımı", reading.fmt_duration(3900) == "1 sa 05 dk" and reading.fmt_clock(3725) == "1:02:05")

# ====================== cümleler ======================
W = [(10, 10, 20, 20, "Dr.", 0, 0, 0), (22, 10, 40, 20, "Ayşe", 0, 0, 1), (42, 10, 60, 20, "kita-", 0, 0, 2),
     (10, 22, 30, 32, "bı", 0, 1, 0), (32, 22, 50, 32, "okudu.", 0, 1, 1), (52, 22, 70, 32, "Sonra", 0, 1, 2), (72, 22, 80, 32, "uyudu.", 0, 1, 3)]
ss = speech.sentences(W)
check("cümleler ayrılır, tire birleşir, 'Dr.' bölmez", [s.text for s in ss] == ["Dr. Ayşe kitabı okudu.", "Sonra uyudu."], [s.text for s in ss])
check("vurgu satır satır", len(ss[0].rects) == 2 and len(ss[1].rects) == 1)
check("Türkçe metin tanınır", speech.looks_turkish("Bu çalışma için bir öneri ve ölçüm") and not speech.looks_turkish("The quick brown fox jumps over the lazy dog"))


# ====================== pencere ======================
def make(name, pages=9):
    p = os.path.join(tmp, name)
    d = fitz.open()
    for i in range(pages):
        pg = d.new_page()
        for k in range(30):
            pg.insert_text((60, 80 + k * 22), f"Sayfa {i + 1} satir {k + 1} burada. Bu bir deneme cumlesidir.", fontsize=12)
    d.set_toc([[1, "Birinci bolum", 1], [1, "Ikinci bolum", 5]])
    d.save(p); d.close()
    return p


a_pdf, b_pdf = make("a.pdf"), make("b.pdf", 2)
w = mw.MainWindow()
w.settings = QSettings(os.path.join(tmp, "t.ini"), QSettings.Format.IniFormat)
w.stamp_lib.settings = w.sig_lib.settings = w.settings
workspace.configure(w.settings)
w.resize(1280, 780); w.show(); pump()
w.open_paths([a_pdf], to_editor=True); pump()
s, v = w.active_session, w.main_view
z0 = v.zoom()
w._select_tool("ink"); w.goto_page(3); pump()
w.toggle_reader(); pump(secs=0.4)
check("okuma modu: araçlar, üst çubuk ve yan panel gizli", w._reader_on and not w.topbar.isVisible() and not w.capsule.isVisible()
      and not w.side.isVisible() and not w.prop_bar.isVisible() and not w.view_bar.isVisible())
check("okuma çubukları ve alt satır görünür", w.reader_bar.isVisible() and w.reader_top.isVisible() and w.reader_foot.isVisible())
check("aynı sayfada başlar, araç Seç olur", s.current_page == 3 and w.state.tool == "select")
check("alt satır: bölüm ve sayfa", w.reader_foot.left == "Birinci bolum" and w.reader_foot.center == "4 / 9", w.reader_foot.left + w.reader_foot.center)
check("okuma çubuğu pencereye sığar", w.reader_bar.width() <= w.workspace.width() - 20, w.reader_bar.width())


def page_color():
    v._update_visible_renders()
    pump(lambda: v._pages[v.current_page].render_key is not None and v._pages[v.current_page].render_key[1] == w.night_mode, 6)
    return v._pages[v.current_page].bg.pixmap().toImage().pixelColor(5, 5).name()


for m in lightmodes.MODES:
    w.set_light(m.key); pump(secs=0.05)
    got = page_color()
    check(f"ışık '{m.name}' sayfayı boyar", got == m.paper, got)
check("koyu ışıkta çubuklar da koyu", w.dark_mode)
w.set_light("sepya"); pump(secs=0.05)
check("açık ışıkta çubuklar açık, tema ayarına yazılmaz", not w.dark_mode and w.settings.value("uiTheme") is None)
check("ışık seçimi hatırlanır", w.settings.value("reader/light") == "sepya")

for key in ("light", "timer", "scroll", "speech"):
    w.make_speaker = lambda: Fake()
    if key == "speech":
        continue
    w._reader_popover(key); pump(secs=0.05)
    p = w._reader_panels[key]
    check(f"'{key}' penceresi açılır ve ekranda kalır", p.isVisible() and w.workspace.rect().contains(p.geometry()), str(p.geometry()))
    w._reader_popover(key)
    check(f"'{key}' penceresi aynı düğmeyle kapanır", not p.isVisible())
w._reader_popover("light")
p = w._reader_panels["light"]
p.sl_bright.setValue(60); p.sl_warm.setValue(50); p.chk_focus.setChecked(True)
check("ışık düzeyi, sıcaklık, satır odağı örtüye geçer", (w.veil.brightness, w.veil.warmth, w.veil.focus) == (60, 50, True) and w.veil.isVisible())
w._on_escape()
check("Esc önce pencereciği kapatır", not p.isVisible() and w._reader_on)
QTest.mouseMove(v.viewport(), QPoint(300, 200)); pump(secs=0.05)
w._reader_mouse(QPoint(300, 240))
check("satır odağı fareyi izler", w.veil.focus_y == 240)
p.sl_bright.setValue(100); p.sl_warm.setValue(0); w.set_line_focus(False)
check("görevi kalmayan örtü gizlenir", not w.veil.isVisible())

# -- düzenler
w.set_reader_layout("page"); pump(secs=0.1)
vis = [q.index for q in v._pages if q.isVisible()]
check("sayfa sayfa: yalnız geçerli sayfa görünür", vis == [s.current_page], vis)
w.reader_step(1)
check("ok tuşu sayfayı çevirir", s.current_page == 4 and [q.index for q in v._pages if q.isVisible()] == [4])
check("bölüm adı değişir", w.reader_foot.left == "Ikinci bolum", w.reader_foot.left)
w.set_reader_layout("double"); pump(secs=0.1)
vis = [q.index for q in v._pages if q.isVisible()]
check("iki sayfa: kapaktan sonra karşılıklı sayfalar", vis == [3, 4], vis)
l, r = v.page_rect_in_scene(3), v.page_rect_in_scene(4)
check("karşılıklı sayfalar yan yana ve aynı hizada", abs(l.top() - r.top()) < 0.1 and 0 < r.left() - l.right() < 6)
w.reader_step(1)
check("iki sayfada çift çift ilerler", s.current_page == 5 and w.reader_foot.center == "6–7 / 9", w.reader_foot.center)
w.goto_page(0)
check("kapak tek başına", [q.index for q in v._pages if q.isVisible()] == [0])
w.goto_page(8)
check("son sayfada durur", not v.turn(1) and s.current_page == 8)
hit = v._page_at(v.page_rect_in_scene(8).center())
check("iki sayfalı düzende tıklanan sayfa bulunur", hit is not None and hit.index == 8)
w.set_reader_layout("scroll"); w.goto_page(2); pump(secs=0.1)
y0 = v.verticalScrollBar().value()
w._reader_space(1); pump(secs=0.35)
check("Boşluk bir ekran ilerler", v.verticalScrollBar().value() > y0 + 200, v.verticalScrollBar().value() - y0)

# -- otomatik kaydırma
w.settings.setValue("reader/speed", 20)
y0 = v.verticalScrollBar().value()
w.set_autoscroll(True); pump(secs=0.6)
check("otomatik kayar", v.verticalScrollBar().value() > y0 + 30, v.verticalScrollBar().value() - y0)
w._reader_space(1); y1 = v.verticalScrollBar().value(); pump(secs=0.2)
check("Boşluk duraklatır", abs(v.verticalScrollBar().value() - y1) <= 1)
w._reader_space(1); pump(secs=0.3)
check("Boşluk sürdürür", v.verticalScrollBar().value() > y1 + 10)
w._on_escape()
check("Esc kaydırmayı durdurur, okuma sürer", not w._auto_timer.isActive() and w._reader_on)

# -- okurken işaret
w._reader_key("highlight")
check("okurken vurgu aracı açılır", w.state.tool == "highlight" and w.btn_read_mark.isChecked())
w._reader_key("ink")
check("çizim araçları okurken kapalı", w.state.tool == "highlight")
w._on_escape()
check("Esc vurguyu bırakır", w.state.tool == "select" and w._reader_on)

# -- süre
w.reading_store.docs.clear(); w.reading_store.days.clear()
w._reader_page = (s, s.current_page, w.clock.elapsed)
w.clock.elapsed += 30
cur = s.current_page
w.goto_page(cur + 1)
check("okunan sayfa sayılır", w.reading_store.pages_read(s.path) == 1 and w.reading_store.today()[1] == 1)
w.settings.setValue("reader/goal", 2)
said = []
show, w.toasts.show = w.toasts.show, lambda text, *a, **k: said.append(text)
w.clock.elapsed += 30; w.goto_page(cur + 2)
check("günlük hedef dolunca haber verir", any("hedef tamam" in x for x in said), said)
w._start_timer("focus"); w.focus_timer.left = 0.5
w.isActiveWindow = lambda: True         # paralel koşuda pencere önde olmayabilir; sayaç yalnız öndeyken işler
w.clock.start(time.monotonic() - 1); w._reader_tick()
del w.isActiveWindow
check("odak bitince mola", w.focus_timer.phase == "rest" and any("mola" in x for x in said), said)
w._start_timer("")

# -- okuma verilerini silme
w.settings.setValue("reader/goal", 2)
store = w.reading_store
w._remember_position(s, save=True)
other = os.path.join(tmp, "baska.pdf"); store.set_position(other, 3, 0.5, 9); store.add_time(other, 50); store.save()
asked = []
w.ask_delete_reading = lambda title: asked.append(title) or ""
w._reader_popover("timer"); w._reader_panels["timer"].btn_delete.click()
check("vazgeçince silinmez", asked == [s.title] and store.key(s.path) in store.docs and store.key(other) in store.docs, asked)
w.ask_delete_reading = lambda title: "doc"
check("yalnız bu belge silinir", w.delete_reading_data() and store.key(s.path) not in store.docs and store.key(other) in store.docs)
w._remember_position(s, save=True)
check("yerinden oynamadıkça yeniden kaydedilmez", store.key(s.path) not in store.docs)
w.ask_delete_reading = lambda title: "all"
check("tümü silinir", w.delete_reading_data() and not store.docs and not store.days and not os.path.exists(store.path)
      and w.clock.elapsed == 0 and any("silindi" in x for x in said), said[-2:])
check("süre penceresi sıfırları gösterir", "<b>0 / " in w._reader_panels["timer"].lbl_doc.text() and not store.docs, w._reader_panels["timer"].lbl_doc.text())
check("hedef ayarı kalır", w._rs("goal", 0) == 2)
w._close_popover()
w.goto_page(s.current_page + 1); w._remember_position(s, save=True)
check("okumaya devam edince yeniden kaydeder", store.docs[store.key(s.path)]["page"] == s.current_page and os.path.exists(store.path))
from ui.preferences import PreferencesDialog
pd = PreferencesDialog(w); hits = []
w.delete_reading_data = lambda: hits.append(1); pd.btn_reading.click(); del w.delete_reading_data
check("Ayarlar'da da var", hits == [1]); pd.deleteLater()


# -- sesli okuma (sahte motor)
class _V:
    def __init__(s, n): s.n = n
    def name(s): return s.n


class _L:
    def __init__(s, n): s.n = n
    def name(s): return s.n
    def nativeLanguageName(s): return s.n


class _St:
    def __init__(s, n): s.name = n


class FakeTts(QObject):
    stateChanged = Signal(object)

    def __init__(self, langs):
        super().__init__(); self.langs, self.said, self.cur = [_L(x) for x in langs], [], None
    def availableLocales(self): return self.langs
    def availableVoices(self): return [_V("Ses1")]
    def locale(self): return self.langs[0]
    def setLocale(self, x): self.cur = x.name()
    def setVoice(self, x): pass
    def setRate(self, x): self.rate = x
    def say(self, x): self.said.append(x)
    def stop(self): pass
    def errorString(self): return "hata"


class Fake(speech.Speaker):
    langs = ["en_US", "tr_TR"]
    def __init__(self): super().__init__(None, engine=FakeTts(self.langs))


w.goto_page(1)
w.toggle_speech(); pump(lambda: bool(w.speaker._tts.said), 6)
tts = w.speaker._tts
check("Türkçe ses kendiliğinden seçilir", tts.cur == "tr_TR", tts.cur)
check("ilk cümle okunur ve boyanır", tts.said == ["Sayfa 2 satir 1 burada."] and len(v._pages[1].mark_items) == 1, tts.said)
tts.stateChanged.emit(_St("Ready"))
check("bitince sonraki cümle", len(tts.said) == 2 and tts.said[1].startswith("Bu bir"), tts.said)
w._speech = (*w._speech[:3], len(w._speech[2]) - 1); w._speech_say(); tts.stateChanged.emit(_St("Ready"))
pump(lambda: tts.said[-1].startswith("Sayfa 3"), 6)
check("sayfa bitince sonraki sayfaya geçer", tts.said[-1] == "Sayfa 3 satir 1 burada." and s.current_page == 2, tts.said[-1])
w._reader_popover("speech"); check("ses listesi: Türkçe başta", w._reader_panels["speech"].cb.itemData(1).startswith("tr")); w._close_popover()
w._on_escape()
check("Esc sesi durdurur ve boyayı siler", w._speech is None and not any(q.mark_items for q in v._pages) and w._reader_on)
Fake.langs = ["en_US"]; w.speaker = None; said.clear(); w._voice_warned = False
w.ensure_words(s, 2, then=lambda e: e["words"].append((0, 0, 5, 5, "çğışöü bir ve için", 99, 0, 0)))
w.toggle_speech(); pump(lambda: bool(said), 6)
check("Türkçe ses yoksa nasıl ekleneceği söylenir", any("Türkçe ses kurulu değil" in x for x in said) and w._speech is None, said)
w.toasts.show = show

# -- çıkış
w.goto_page(5); pump(secs=0.05)
w._on_escape(); pump(secs=0.3)
check("çıkınca düzenleyici olduğu gibi geri gelir", not w._reader_on and w.topbar.isVisible() and w.capsule.isVisible()
      and w.side.isVisible() and w.state.tool == "ink" and abs(v.zoom() - z0) < 0.01 and v.page_layout() == (1, False, False)
      and w.night_mode == "" and not w.dark_mode, f"{w.state.tool} {v.zoom()} {z0} {w.night_mode}")
check("okunan sayfada kalır", s.current_page == 5, s.current_page)
w.enter_reader(); w.open_desk(); pump(secs=0.1)
check("tuvale geçince okuma modu kapanır", not w._reader_on and w._desk_on and w.topbar.isVisible())
w._go_doc(s); pump(secs=0.1)

# -- gece modu düzenleyicide
w.act_night.setChecked(True); pump(secs=0.05)
check("düzenleyicide gece modu çalışır", w.night_mode == "gece" and page_color() == "#171b1a")
w.act_night.setChecked(False)
check("gece modu kapanır", w.night_mode == "")

# -- kaldığı yer
w.goto_page(6); v.scroll_to_frac(6, 0.4); w._on_view_page_changed(v.current_page)
s.undo_stack.setClean(); w.close_session(0, confirm=False)
said.clear(); w.toasts.show = lambda text, *a, **k: said.append(text)
w.open_paths([a_pdf], to_editor=True); pump(secs=0.2)
s = w.active_session
check("kaldığı sayfadan açılır", s.current_page == 6 and abs(v.position_frac() - 0.4) < 0.08 and any("sayfa 7" in x for x in said),
      f"{s.current_page} {v.position_frac():.2f} {said}")
w.goto_page(4); w.close_session(0, confirm=False)
w.settings.setValue("reader/resume", False)
w.open_paths([a_pdf], to_editor=True); pump(secs=0.1)
check("ayar kapalıysa baştan açılır", w.active_session.current_page == 0)
w.settings.setValue("reader/resume", True)

# -- sunum
s = w.active_session
w.pick_present_screen = lambda: w.screen()
w.open_presentation(); pump(secs=0.3)
pw = w._present
check("sunum ilk sayfayla açılır", pw is not None and pw.page == 0 and pw.isVisible())
QTest.keyClick(pw, Qt.Key.Key_Right); QTest.keyClick(pw, Qt.Key.Key_Space)
check("sunumda tuşla ilerler", pw.page == 2, pw.page)
QTest.keyClicks(pw, "8"); QTest.keyClick(pw, Qt.Key.Key_Return)
check("numara + Enter sayfaya gider", pw.page == 7, pw.page)
QTest.keyClick(pw, Qt.Key.Key_B); check("B siyah ekran", pw.over.blank == "black")
QTest.keyClick(pw, Qt.Key.Key_B); QTest.keyClick(pw, Qt.Key.Key_L); check("L lazer", pw.over.laser and pw.over.blank == "")
QTest.keyClick(pw, Qt.Key.Key_T); check("T sayaç", pw.minutes == 5 and "/ 9" in pw.over.info and ":" in pw.over.info, pw.over.info)
pw._t0 -= 400; pw._tick(); check("süre aşılınca uyarır", pw.over.late and "+" in pw.over.info, pw.over.info)
from ui.present import SpeakerPanel
pw.speaker_panel = SpeakerPanel(pw); pw.speaker_panel.refresh(3); pw.speaker_panel.show(); pump(secs=0.05)
check("konuşmacı penceresi sonraki sayfayı gösterir", not pw.speaker_panel.next.pixmap().isNull())
QTest.keyClick(pw, Qt.Key.Key_Escape); pump(secs=0.2)
check("Esc sunumu bitirir, belge son sayfada kalır", w._present is None and w.active_session.current_page == 7)
w.enter_reader(); pump(secs=0.1)
w.close(); pump(secs=0.1)
check("okuma modunda kapatmak sorunsuz", not w.isVisible() and os.path.isfile(os.path.join(tmp, "okuma.json")))

print(f"OZET: {sum(ok)}/{len(ok)} gecti", flush=True)
os._exit(0 if all(ok) else 1)

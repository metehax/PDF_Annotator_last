"""Yerleşik Türkçe ses: okunuş, parçalama, ses üretimi, çalma sırası, dile göre ses seçimi (hoparlörden ses çıkmaz)."""
import os, sys, tempfile, threading, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))
os.chdir(ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "windows")
import numpy as np
import pymupdf as fitz
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

tmp = tempfile.mkdtemp(prefix="trses_")
os.environ.setdefault("PDF_ANNOTATOR_WORKSPACE", os.path.join(tmp, "ws"))
ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""), flush=True)


app = QApplication.instance() or QApplication(sys.argv)
import main_window as mw
import speech, trvoice, workspace

workspace.reduce_motion = lambda: True


def pump(cond=lambda: False, secs=0.3):
    t = time.time()
    while not cond() and time.time() - t < secs:
        app.processEvents(); time.sleep(0.005)
    return cond()


# ====================== metin (modelsiz) ======================
check("sıra sayıları", [trvoice.ordinal(n) for n in (1, 10, 23, 100, 140, 999)] ==
      ["birinci", "onuncu", "yirmi üçüncü", "yüzüncü", "yüz kırkıncı", "dokuz yüz doksan dokuzuncu"])
check("Türkçe küçük harf", trvoice.tr_lower("IĞDIR İLİ") == "ığdır ili")
long = "Birinci cümle burada biter. " * 12 + "Virgülle bölünen, uzun mu uzun bir parça, " * 8
parts = trvoice.chunk(long.strip())
check("uzun metin ≤180 harflik parçalara bölünür, harf kaybolmaz", all(len(p) <= 181 for p, _ in parts) and parts[-1][1] == 0
      and "".join(c for p, _ in parts for c in p if c.isalpha()) == "".join(c for c in long if c.isalpha()), [len(p) for p, _ in parts])
check("boşluksuz uzun dizi de bölünür", len(trvoice.chunk("a" * 500)) == 3)
check("yalnız işaret: parça yok", trvoice.chunk("... - 12") == [])
check("dil ayırt edilir", [speech.language_of(t) for t in ("Bu belge kişisel veriler için hazırlandı.", "This is the end of the report.", "12 / 34")]
      == ["tr", "en", ""])
a = np.linspace(-1.5, 1.5, 48000, dtype=np.float32)
b = speech.fit_audio(a, 44100, 2, True)
check("ses kartının biçimine çevrilir", len(b) == 44100 * 2 * 4 and np.frombuffer(b, "<f4").max() == 1.0
      and len(speech.fit_audio(a, 48000, 1, False)) == 96000)

# ====================== model ======================
check("ses dosyaları yerinde (tools/ses_indir.py)", trvoice.available(), trvoice.voice_dir())
if trvoice.available():
    tv = trvoice.TurkishVoice()
    for text, said in {
        "Saat 14:30'da 1.250.000 TL (%12,5).": "saat on dört otuzda bir milyon iki yüz elli bin türk lirası, yüzde on iki virgül beş.",
        "MADDE 5 – (1) Bu Yönetmelik": "madde beş, bir, bu yönetmelik",
        "5271 sayılı CMK m. 100/2-a": "beş bin iki yüz yetmiş bir sayılı cmk madde yüz bölü iki a",
        "T.C. ANKARA 3. ASLİYE HUKUK MAHKEMESİ": "te ce ankara üçüncü asliye hukuk mahkemesi",
        "Bkz. s. 45": "bakınız sayfa kırk beş", "• Birinci madde ✓": "birinci madde", "Giriş ............ 12": "giriş on iki",
        "x² ≥ 3": "x kare büyük eşittir üç", "日本": "", "": "",
    }.items():
        got = tv.speakable(text)
        check(f"okunuş: {text[:34]!r}", got == said, got)
    real, tv._norm = tv._norm, type("N", (), {"normalize": lambda *a, **k: (_ for _ in ()).throw(tv._norm_error("x", "y"))})()
    check("çevrilemezse sayı yutulmaz, rakam rakam okunur", tv.speakable("Oda 42") == "oda dört iki", tv.speakable("Oda 42"))
    tv._norm = real
    s1 = list(tv.stream("Sabahın erken saatlerinde liman henüz uyanmamıştı."))
    wav = np.concatenate(s1); secs = len(wav) / trvoice.RATE
    check("ses üretilir, taşmaz", 2 < secs < 6 and 0.02 < np.sqrt((wav ** 2).mean()) < 0.3 and np.abs(wav).max() <= 1, f"{secs:.1f}")
    check("ilk parça 1 sn: beklemeden başlar", len(s1) >= 2 and len(s1[0]) == trvoice.RATE, [len(x) for x in s1])
    check("aynı metin aynı ses", np.array_equal(wav, np.concatenate(list(tv.stream("Sabahın erken saatlerinde liman henüz uyanmamıştı.")))))
    joins = np.cumsum([len(x) for x in s1])[:-1]
    check("parça birleşimlerinde sıçrama yok", all(abs(wav[j] - wav[j - 1]) < 0.08 for j in joins), [abs(wav[j] - wav[j - 1]) for j in joins])
    fast = sum(map(len, tv.stream("Sabahın erken saatlerinde liman henüz uyanmamıştı.", 1.6))) / trvoice.RATE
    check("hız işler", 0.5 < fast / secs < 0.75, f"{fast / secs:.2f}")
    n = []
    list(tv.stream(long, 1.0, lambda: n.append(1) or len(n) > 4))
    check("vazgeçilince durur", len(n) == 5, len(n))

# ====================== çalma sırası (sahte üretici ve ses kartı) ======================
threads = set()


class FakeVoice:
    made = []
    def stream(self, text, speed, cancelled):
        threads.add(threading.current_thread().name)
        if text == "bozuk":
            raise trvoice.VoiceError("dosya bozuk")
        FakeVoice.made.append((text, speed))
        for _ in range(0 if text == "boş" else 3):
            if cancelled():
                return
            yield np.full(4800, 0.5, np.float32)


class Err:
    name = "NoError"


class FakeSink:
    def __init__(self): self.got, self.dropped = b"", False
    def bytesFree(self): return 20000
    def bufferSize(self): return 20000
    def write(self, d): self.got += d; return len(d)
    def error(self): return Err
    def reset(self): self.dropped = True
    def deleteLater(self): pass


def quiet(player):
    sinks = []
    def opened():
        player._sink = player._io = FakeSink(); sinks.append(player._sink); return True
    player._open = opened
    return sinks


pl = speech._Builtin(make_voice=FakeVoice); sinks = quiet(pl); ev = []
pl.finished.connect(lambda: ev.append("bitti")); pl.failed.connect(ev.append)
pl.say("bir"); pl.prepare("iki")
pump(lambda: len(ev) == 1, 4)
size = (3 * 4800 + int(pl.GAP * 48000)) * 2
check("cümlenin tamamı + arası çalınır", ev == ["bitti"] and len(sinks[0].got) == size, f"{ev} {len(sinks[0].got)} {size}")
check("arka planda üretilir, sıradaki önden hazır", threads == {"turkce-ses"} and FakeVoice.made == [("bir", 1.0), ("iki", 1.0)], FakeVoice.made)
pl.say("iki"); pump(lambda: len(ev) == 2, 4)
check("hazır cümle yeniden üretilmez", ev == ["bitti"] * 2 and len(FakeVoice.made) == 2 and len(sinks) == 1)
pl.say("boş"); pump(lambda: len(ev) == 3, 4)
check("okunacak harf yoksa sıradakine geçilir", ev == ["bitti"] * 3)
pl.say("uzun"); pl.stop(); pump(secs=0.2)
check("durdurunca susar, 'bitti' demez", len(ev) == 3 and sinks[0].dropped and not pl._parts and pl._sink is None)
pl.prepare("bozuk"); pump(secs=0.1)
check("önden hazırlıktaki hata okumayı kesmez", len(ev) == 3)
pl.say("bozuk"); pump(lambda: len(ev) == 4, 4)
check("hata söylenir", ev[-1] == "dosya bozuk", ev)
pl._open = lambda: False; pl.say("bir"); pump(lambda: len(ev) == 5, 4)
check("ses çıkışı yoksa söylenir", "Ses çıkışı bulunamadı" in ev[-1], ev[-1])
pl.close()
check("kapanınca iş parçacığı biter", pl._thread is None and "turkce-ses" not in [t.name for t in threading.enumerate()])

# ====================== pencerede ======================
d = fitz.open()
font = os.path.join(ROOT, "resources", "fonts", next(f for f in os.listdir(os.path.join(ROOT, "resources", "fonts")) if f.endswith(".ttf")))
for lines in (["Bu belge için bir deneme yazısıdır.", "İkinci cümle de burada."], ["This is the second page of the file.", "It is written in English."]):
    pg = d.new_page(); pg.insert_font(fontname="F", fontfile=font)
    for i, line in enumerate(lines):
        pg.insert_text((72, 100 + 30 * i), line, fontname="F", fontsize=14)
pdf = os.path.join(tmp, "iki.pdf"); d.save(pdf); d.close()


class WinTts(__import__("PySide6.QtCore", fromlist=["QObject"]).QObject):
    from PySide6.QtCore import Signal
    stateChanged = Signal(object)

    class V:
        def __init__(s, n): s.name = lambda: n
        def nativeLanguageName(s): return s.name()
    said, langs = [], [V("en_US")]
    def availableLocales(self): return self.langs
    def availableVoices(self): return [self.V("David")]
    def locale(self): return self.langs[0]
    def setLocale(self, x): pass
    def setVoice(self, x): pass
    def setRate(self, x): pass
    def say(self, x): self.said.append(x)
    def stop(self): pass


FakeVoice.made.clear()
own = speech._Builtin(make_voice=FakeVoice); quiet(own)
w = mw.MainWindow()
w.settings = QSettings(os.path.join(tmp, "t.ini"), QSettings.Format.IniFormat)
w.stamp_lib.settings = w.sig_lib.settings = w.settings
workspace.configure(w.settings)
w.make_speaker = lambda: speech.Speaker(w, engine=WinTts(), builtin=own)
w.resize(1100, 760); w.show(); w.open_paths([pdf], to_editor=True); pump(secs=0.2)
s = w.active_session
w.enter_reader(); pump(secs=0.1)
w._reader_popover("speech"); cb = w._reader_panels["speech"].cb
check("listede: kendiliğinden, yerleşik Türkçe, Windows sesi", [cb.itemData(i) for i in range(cb.count())] == ["", speech.Speaker.BUILTIN, "en_US|David"]
      and cb.currentIndex() == 0 and "internet gerekmez" in w._reader_panels["speech"].note.text())
w.toggle_speech(); pump(lambda: bool(WinTts.said), 8)
check("Türkçe sayfa yerleşik sesle okunur", [t for t, _ in FakeVoice.made] == ["Bu belge için bir deneme yazısıdır.", "İkinci cümle de burada."], FakeVoice.made)
check("İngilizce sayfada İngilizce sese geçer", s.current_page == 1 and WinTts.said == ["This is the second page of the file."], WinTts.said)
FakeVoice.made.clear(); w._speech_voice(speech.Speaker.BUILTIN); pump(lambda: bool(FakeVoice.made), 4)
check("ses seçilince cümle o sesle baştan okunur", FakeVoice.made[0][0] == "This is the second page of the file." and w._rs("voice", "") == speech.Speaker.BUILTIN,
      FakeVoice.made)
w.stop_speech(); w.goto_page(0); FakeVoice.made.clear()
w.toggle_speech(); pump(lambda: bool(FakeVoice.made), 4)
w._speech_rate(5); pump(lambda: FakeVoice.made[-1][1] > 1.5, 4)
check("hız değişince yeni hızla okunur", abs(FakeVoice.made[-1][1] - 1.1 ** 5) < 0.01, FakeVoice.made)
w.close(); pump(secs=0.1)
check("okurken kapatmak sorunsuz", not w.isVisible() and own._thread is None)

print(f"OZET: {sum(ok)}/{len(ok)} gecti", flush=True)
os._exit(0 if all(ok) else 1)

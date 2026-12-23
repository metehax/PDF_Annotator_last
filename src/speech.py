"""
speech.py
=========
Sesli okuma çekirdeği: sayfa kelimelerinden cümle çıkarma (arayüzsüz) + `Speaker`.

İnternet gerekmez. `Speaker` iki tür sesi tek arayüzde sunar: programla gelen Türkçe ses (`trvoice`, çalan `_Builtin`)
ve bilgisayarda kurulu Windows sesleri. Ses dosyaları eksikse ve Windows'ta da Türkçe yoksa `turkish_available()`
False döner; kullanıcıya nasıl ekleneceği `NO_TURKISH` ile söylenir.
"""

from __future__ import annotations

import queue
import re
import threading
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np
from PySide6.QtCore import QObject, QRectF, QTimer, Signal

import trvoice

MAX_CHARS = 320                    # bundan uzun cümle virgülden bölünür (vurgu okunan yeri göstersin)
NO_TURKISH = ("Bu bilgisayarda Türkçe ses kurulu değil. Eklemek için: Windows Ayarlar › Zaman ve dil › Dil › "
              "Türkçe › Dil seçenekleri › Metin okuma. Paket bir kez indirilir, sonra internet gerekmez.")
_ABBR = {"dr", "prof", "doç", "av", "sn", "bkz", "vb", "vs", "vd", "no", "s", "ss", "m", "md", "mah", "cad", "sok",
         "tel", "t.c", "tc", "a.ş", "ltd", "şti", "yy", "çev", "ör", "örn", "alb", "mr", "mrs", "st", "e.g", "i.e"}
_END = re.compile(r"[.!?…]+[\"”’')\]]*$")


class Sentence(NamedTuple):
    text: str
    rects: List[QRectF]


def _ends(word: str, nxt: Optional[str]) -> bool:
    if not _END.search(word):
        return False
    bare = word.rstrip("\"”’')]").rstrip(".").lower()
    if word.rstrip("\"”’')]").endswith(".") and (bare in _ABBR or bare.isdigit() or len(bare) == 1):
        return False                       # "Dr.", "3.", "A." cümle bitirmez
    return nxt is None or not nxt[:1].islower()


def sentences(words: Sequence[tuple]) -> List[Sentence]:
    """`words`: (x0, y0, x1, y1, kelime, blok, satır, sıra). Satır sonu tirelemesi birleştirilir."""
    ws = sorted((w for w in words if str(w[4]).strip()), key=lambda w: (w[5], w[6], w[7]))
    out: List[Sentence] = []
    text, rects, line, block = "", [], None, None

    def flush():
        nonlocal text, rects, line
        if text.strip():
            out.append(Sentence(text.strip(), rects))
        text, rects, line = "", [], None

    for i, w in enumerate(ws):
        x0, y0, x1, y1, word, b, ln = w[:7]
        if block is not None and b != block and not (text.rstrip().endswith(("-", ",")) or word[:1].islower()):
            flush()                        # yeni paragraf/başlık; yarım kalan cümle sonraki bloğa taşabilir
        block = b
        if text.endswith("-") and line is not None and (b, ln) != line and word[:1].islower():
            text = text[:-1] + word        # "kita-" + "bı" → "kitabı"
        else:
            text += (" " if text else "") + word
        r = QRectF(x0, y0, x1 - x0, y1 - y0)
        if line == (b, ln):
            rects[-1] = rects[-1].united(r)
        else:
            rects.append(r)
        line = (b, ln)
        nxt = ws[i + 1][4] if i + 1 < len(ws) else None
        if _ends(word, nxt) or (len(text) > MAX_CHARS and word.endswith((",", ";", ":"))) or len(text) > 2 * MAX_CHARS:
            flush()
    flush()
    return [s for s in out if any(ch.isalnum() for ch in s.text)]


def looks_turkish(text: str) -> bool:
    """Türkçeye özgü harf ya da çok geçen sözcük var mı (ses uyarısı için kaba ölçüt)."""
    t = text.lower()
    return sum(t.count(c) for c in "ğışöüç") >= max(2, len(t) // 120) or len(re.findall(r"\b(ve|bir|bu|ile|için)\b", t)) >= 3


def language_of(text: str) -> str:
    """"tr" | "en" | "" (belirsiz). Kendiliğinden ses seçimi için: Türkçe ses İngilizceyi Türkçe kurallarla okur."""
    t = text.lower()
    en = len(re.findall(r"\b(the|of|and|to|in|is|that|for|with|this|are|was)\b", t))
    tr = len(re.findall(r"\b(ve|bir|bu|ile|için|olarak|olan|da|de|göre)\b", t)) + sum(t.count(c) for c in "ğışçöü") // 2
    return "" if en == tr else "en" if en > tr else "tr"


def fit_audio(audio: np.ndarray, rate: int, channels: int, as_float: bool) -> bytes:
    """48 kHz tek kanal float → ses kartının istediği hız, kanal ve örnek türü."""
    if rate != trvoice.RATE and len(audio):
        n = max(1, round(len(audio) * rate / trvoice.RATE))
        audio = np.interp(np.arange(n) * trvoice.RATE / rate, np.arange(len(audio)), audio)
    audio = np.repeat(np.clip(audio, -1, 1), channels)
    return (audio.astype("<f4") if as_float else (audio * 32767).astype("<i2")).tobytes()


class _Builtin(QObject):
    """Yerleşik Türkçe sesi arka planda üretir, üretildikçe çalar. Sıradaki cümle `prepare` ile önden hazırlanır."""
    finished = Signal()
    failed = Signal(str)
    _made = Signal(object, object)         # (anahtar, ses parçası | None: bitti | str: hata) — iş parçacığından gelir
    GAP = 0.22                             # cümleler arası sessizlik (sn)

    def __init__(self, parent=None, make_voice=None):
        super().__init__(parent)
        self._make_voice = make_voice or trvoice.TurkishVoice
        self._jobs: "queue.Queue" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._wanted: set = set()          # vazgeçilen işler buradan çıkar; üretici her adımda bakar
        self._parts: Dict[tuple, list] = {}            # anahtar → [parçalar, bitti mi]
        self._now: Optional[tuple] = None
        self._sent = 0                     # çalınan cümlenin kaçıncı parçasına gelindi
        self._buf = b""
        self._ended = False
        self.speed = 1.0
        self._sink = self._io = None
        self._fmt = (trvoice.RATE, 1, False)           # ses kartının (hız, kanal, ondalıklı mı) biçimi
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._feed)
        self._made.connect(self._on_made)

    # -- üretici iş parçacığı
    def _run(self):
        voice = None
        while True:
            key = self._jobs.get()
            if key is None:
                return
            if key not in self._wanted:
                continue
            try:
                voice = voice or self._make_voice()
                for part in voice.stream(key[0], key[1], lambda: key not in self._wanted):
                    self._made.emit(key, part)
                self._made.emit(key, None)
            except Exception as ex:
                self._made.emit(key, str(ex) or type(ex).__name__)

    def _order(self, text: str) -> tuple:
        key = (text, self.speed)
        if key not in self._parts:
            self._parts[key] = [[], False]
            self._wanted.add(key)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="turkce-ses", daemon=True)
                self._thread.start()
            self._jobs.put(key)
        return key

    def _keep_only(self, *keys):
        for k in [k for k in self._parts if k not in keys]:
            del self._parts[k]
            self._wanted.discard(k)

    def _on_made(self, key, part):
        entry = self._parts.get(key)
        if entry is None:
            return                         # bu arada vazgeçildi
        if isinstance(part, str):
            del self._parts[key]
            self._wanted.discard(key)
            if key == self._now:           # önden hazırlanan cümlenin hatası, sırası gelince yeniden denenip söylenir
                self.stop()
                self.failed.emit(part)
            return
        if part is None:
            entry[1] = True
        else:
            entry[0].append(part)
        if key == self._now:
            self._feed()

    # -- çalma
    def _open(self) -> bool:
        from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
        dev = QMediaDevices.defaultAudioOutput()
        if dev.isNull():
            return False
        fmt = QAudioFormat()
        fmt.setSampleRate(trvoice.RATE)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not dev.isFormatSupported(fmt):
            fmt = dev.preferredFormat()
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Float)
        self._fmt = (fmt.sampleRate(), fmt.channelCount(), fmt.sampleFormat() == QAudioFormat.SampleFormat.Float)
        self._sink = QAudioSink(dev, fmt, self)
        self._sink.setBufferSize(fmt.bytesForDuration(400_000))
        self._io = self._sink.start()
        return self._io is not None

    def _close_sink(self):
        if self._sink is not None:
            self._sink.reset()                 # kalan sesi çalmadan sus
            self._sink.deleteLater()
        self._sink = self._io = None

    def _feed(self):
        """Üretilen sesi ses kartının boş yeri kadar iter; hepsi çalınınca `finished`."""
        if self._now is None:
            return
        parts, done = self._parts[self._now]
        if done and not parts:                                   # okunacak harf yoktu (yalnız işaret, başka alfabe)
            self._done()
            return
        if not parts:
            return
        if self._sink is None and not self._open():
            self.stop()
            self.failed.emit("Ses çıkışı bulunamadı. Hoparlör ya da kulaklık bağlı mı?")
            return
        while self._sent < len(parts):
            self._buf += self._fit(parts[self._sent])
            self._sent += 1
        if done and not self._ended:
            self._ended = True
            self._buf += self._fit(np.zeros(int(self.GAP * trvoice.RATE), np.float32))
        if self._sink.error().name not in ("NoError", "UnderrunError"):
            self.stop()
            self.failed.emit("Ses çıkışı kesildi.")
            return
        n = min(self._sink.bytesFree(), len(self._buf))
        if n > 0:
            n = self._io.write(self._buf[:n])
            self._buf = self._buf[max(0, n):]
        if self._ended and not self._buf and self._sink.bytesFree() >= self._sink.bufferSize() // 2:
            self._done()                                         # kalan yalnız sondaki sessizlik: sıradaki yetişsin

    def _done(self):
        self._now = None
        self._timer.stop()
        self.finished.emit()

    def _fit(self, audio) -> bytes:
        return fit_audio(audio, *self._fmt)

    # -- dışarıya
    def say(self, text: str) -> None:
        key = self._order(text)
        self._keep_only(key)
        self._now, self._sent, self._buf, self._ended = key, 0, b"", False
        self._timer.start()                    # ilk itiş zamanlayıcıdan: ardışık boş cümleler iç içe çağrılmasın

    def prepare(self, text: str) -> None:
        self._order(text)

    def stop(self) -> None:
        self._timer.stop()
        self._now, self._buf = None, b""
        self._keep_only()
        self._close_sink()

    def close(self) -> None:
        self.stop()
        if self._thread is not None:
            self._jobs.put(None)
            self._thread.join(3)
            self._thread = None


class Speaker(QObject):
    """Yerleşik Türkçe ses + Windows'un metin okuma motoru; testte `engine` ve `builtin` sahtelenir."""
    finished = Signal()                    # verilen cümle bitti
    failed = Signal(str)
    BUILTIN = "tr_TR|@tuval"

    def __init__(self, parent=None, engine=None, builtin=None):
        super().__init__(parent)
        self._own = builtin
        if builtin is None and engine is None and trvoice.available():
            self._own = _Builtin(self)
        self._use_own = False
        if self._own is not None:
            self._own.finished.connect(self._own_done)
            self._own.failed.connect(self._own_failed)
        self._tts = engine
        self._busy = False
        self._error = ""
        self._voices: Optional[List[Tuple[str, str]]] = None
        if engine is None:
            try:
                from PySide6.QtTextToSpeech import QTextToSpeech
                self._tts = QTextToSpeech(self)
            except Exception as ex:
                self._error = str(ex)
        if self._tts is not None:
            self._tts.stateChanged.connect(self._on_state)

    @property
    def available(self) -> bool:
        return bool(self.voices())

    def voices(self) -> List[Tuple[str, str]]:
        """[(anahtar, görünen ad)]: yerleşik Türkçe ses, Windows'un Türkçe sesleri, sonra öbür diller."""
        own = [(self.BUILTIN, "Türkçe · yerleşik (yapay ses)")] if self._own is not None else []
        if self._tts is None:
            return own
        if self._voices is not None:               # bir kez: dili gezmek motorda seçili sesi değiştirir
            return self._voices
        out = []
        cur = self._tts.locale()
        for loc in self._tts.availableLocales():
            self._tts.setLocale(loc)
            for v in self._tts.availableVoices():
                key = f"{loc.name()}|{v.name()}"
                out.append((loc.name().startswith("tr"), key, f"{v.name()} · {loc.nativeLanguageName() or loc.name()}"))
        self._tts.setLocale(cur)
        out.sort(key=lambda t: (not t[0], t[2]))
        self._voices = own + [(k, label) for _tr, k, label in out]
        return self._voices

    def turkish_available(self) -> bool:
        return any(k.startswith("tr") for k, _l in self.voices())

    def voice_for(self, text: str) -> str:
        """Metnin diline uygun ilk ses; o dilde ses yoksa ya da dil belirsizse listenin ilki (Türkçe)."""
        keys = [k for k, _l in self.voices()]
        lang = language_of(text)
        return next((k for k in keys if lang and k.startswith(lang)), keys[0] if keys else "")

    def set_voice(self, key: str) -> bool:
        own = self._own is not None and key == self.BUILTIN
        if own != self._use_own:
            self.stop()
            self._use_own = own
        if own:
            return True
        if self._tts is None or "|" not in key:
            return False
        name, voice = key.split("|", 1)
        for loc in self._tts.availableLocales():
            if loc.name() == name:
                self._tts.setLocale(loc)
                for v in self._tts.availableVoices():
                    if v.name() == voice:
                        self._tts.setVoice(v)
                        return True
        return False

    def set_rate(self, step: int) -> None:
        """-5 … 8 → Windows sesinde -0,5 … 0,8; yerleşik seste 0,6 … 2,1 kat (0: olağan hız)."""
        if self._own is not None:
            self._own.speed = round(1.1 ** step, 3)
        if self._tts is not None:
            self._tts.setRate(max(-1.0, min(1.0, step / 10)))

    def prepare(self, text: str) -> None:
        """Sıradaki cümle: yerleşik ses onu önden üretir, arada bekleme olmaz."""
        if self._use_own:
            self._own.prepare(text)

    def say(self, text: str) -> None:
        if self._use_own:
            self._busy = True
            self._own.say(text)
            return
        if self._tts is None:
            self.failed.emit(self._error or "Bu bilgisayarda metin okuma motoru bulunamadı.")
            return
        self._busy = True
        self._tts.say(text)

    def stop(self) -> None:
        self._busy = False
        if self._own is not None:
            self._own.stop()
        if self._tts is not None:
            self._tts.stop()

    def close(self) -> None:
        """Pencere kapanırken: çalmayı keser, üretici iş parçacığını bitirir."""
        self.stop()
        if self._own is not None:
            self._own.close()

    def _own_done(self) -> None:
        if self._busy and self._use_own:
            self._busy = False
            self.finished.emit()

    def _own_failed(self, msg: str) -> None:
        if self._busy and self._use_own:
            self._busy = False
            self.failed.emit(msg)

    def _on_state(self, state) -> None:
        name = getattr(state, "name", str(state))
        if name == "Ready" and self._busy:
            self._busy = False
            self.finished.emit()
        elif name == "Error" and self._busy:
            self._busy = False
            self.failed.emit(self._tts.errorString() or "Ses motoru hata verdi.")

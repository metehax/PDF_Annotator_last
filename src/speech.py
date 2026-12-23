"""
speech.py
=========
Sesli okuma çekirdeği: sayfa kelimelerinden cümle çıkarma (arayüzsüz) + Windows'un kendi seslerini kullanan `Speaker`.

İnternet gerekmez: sesler bilgisayarda kuruludur. Türkçe ses yoksa `Speaker.turkish_available()` False döner;
kullanıcıya nasıl ekleneceği `NO_TURKISH` ile söylenir (ses paketini Windows bir kez indirir).
"""

from __future__ import annotations

import re
from typing import List, NamedTuple, Optional, Sequence, Tuple

from PySide6.QtCore import QObject, QRectF, Signal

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


class Speaker(QObject):
    """Metin okuma motorunun ince sarmalayıcısı; testte `engine` sahtelenir."""
    finished = Signal()                    # verilen cümle bitti
    failed = Signal(str)

    def __init__(self, parent=None, engine=None):
        super().__init__(parent)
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
        return self._tts is not None and bool(self.voices())

    def voices(self) -> List[Tuple[str, str]]:
        """[(anahtar, görünen ad)]: Türkçe sesler başta, sonra öbür diller."""
        if self._tts is None:
            return []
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
        self._voices = [(k, label) for _tr, k, label in out]
        return self._voices

    def turkish_available(self) -> bool:
        return any(k.startswith("tr") for k, _l in self.voices())

    def set_voice(self, key: str) -> bool:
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
        """-5 … 8 → -0,5 … 0,8 (0: olağan hız)."""
        if self._tts is not None:
            self._tts.setRate(max(-1.0, min(1.0, step / 10)))

    def say(self, text: str) -> None:
        if self._tts is None:
            self.failed.emit(self._error or "Bu bilgisayarda metin okuma motoru bulunamadı.")
            return
        self._busy = True
        self._tts.say(text)

    def stop(self) -> None:
        self._busy = False
        if self._tts is not None:
            self._tts.stop()

    def _on_state(self, state) -> None:
        name = getattr(state, "name", str(state))
        if name == "Ready" and self._busy:
            self._busy = False
            self.finished.emit()
        elif name == "Error" and self._busy:
            self._busy = False
            self.failed.emit(self._tts.errorString() or "Ses motoru hata verdi.")

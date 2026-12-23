"""
trvoice.py
==========
Yerleşik Türkçe ses (arayüzsüz): metin → 48 kHz ses. İnternet ve ekran kartı gerekmez, Windows'a ses kurulmaz.

Model: EMA Lightning (Canberk Aslan, Apache-2.0), ONNX çevirisi `resources/ses/` altında (`tools/ses_indir.py` indirir).
Ses yapaydır; gerçek bir kişiye ait değildir. Sayı, tarih ve kısaltmaları `normalizer_tr` okunuşuna çevirir.
Parçalama, kare çizelgesi ve pencereleme, bu çevirinin örnek kodundan (`web/tts.js`, `export/verify.py`; Apache-2.0,
https://huggingface.co/ozcancelik/ema-lightning-onnx) Python'a uyarlanıp değiştirildi: bu dosya Apache-2.0 lisanslıdır
(docs/lisanslar/Apache-2.0.txt), deponun geri kalanı gibi MIT değil.
Zincir: `speakable` (okunuş + modelin harfleri) → `chunk` (≤10 sn parça) → `TurkishVoice.stream` (parça parça ses).
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import unicodedata
from typing import Callable, Iterator, List, Optional, Tuple

import numpy as np

import appinfo

FILES = ("text.onnx", "sound.onnx", "decoder.onnx", "meta.json")
RATE = 48000
FIRST_WINDOW, WINDOW, CONTEXT = 25, 100, 8       # kare (25/sn): ilk pencere 1 sn, sonrakiler 4 sn, iki yanda bağlam
MAX_WORD_FRAMES, MAX_FRAMES = 250, 3000
LETTERS_PER_SECOND, MAX_SECONDS, MAX_LETTERS = 18, 10, 250
SENTENCE_PAUSE, CLAUSE_PAUSE = 0.25, 0.12
_TURKISH = set("çğıöşüÇĞİÖŞÜ")
_TYPO = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "´": "'", "`": "'", "“": '"', "”": '"', "„": '"', "«": '"',
                       "»": '"', "–": "-", "—": "-", "−": "-", "…": "..."})
_UNSAFE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u00ad\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
_CUTS = ((re.compile(r"[.!?]+[\"')]*(?= )"), SENTENCE_PAUSE), (re.compile(r"[,;:](?= )"), CLAUSE_PAUSE),
         (re.compile(r"\S(?= )"), CLAUSE_PAUSE))

_ONES = "sıfır bir iki üç dört beş altı yedi sekiz dokuz".split()
_TENS = "- on yirmi otuz kırk elli altmış yetmiş seksen doksan".split()
_NTH = dict(zip(_ONES[1:] + _TENS[1:] + ["yüz"], (
    "birinci ikinci üçüncü dördüncü beşinci altıncı yedinci sekizinci dokuzuncu onuncu yirminci otuzuncu kırkıncı ellinci "
    "altmışıncı yetmişinci sekseninci doksanıncı yüzüncü").split()))
_COUNTED = ("asliye|ağır|sulh|hukuk|ceza|aile|idare|vergi|icra|tüketici|iş mahkemesi|hd|cd|daire|noter|bölge|bölüm|kısım|"
            "cilt|baskı|sınıf|yüzyıl|dönem|hafta|madde|fıkra")         # re.I: i, ı, I ve İ birbirine eş sayılır


def ordinal(n: int) -> str:
    """1–999 → "yirmi üçüncü"."""
    w = ([_ONES[n // 100]] if n >= 200 else []) + (["yüz"] if n >= 100 else [])
    w += ([_TENS[n // 10 % 10]] if n // 10 % 10 else []) + ([_ONES[n % 10]] if n % 10 else [])
    return " ".join(w[:-1] + [_NTH[w[-1]]]) if w else "sıfırıncı"


# Belgelerde sık geçen, çeviricinin harf harf okuduğu yazımlar (sıra önemli)
_READ = tuple((re.compile(p, f), r) for p, r, f in (
    (r"[•▪●◦○■□◆◇►▶➤➢✓✔✗✘★☆§¶*_|~^\ue000-\uf8ff]+", " ", 0),       # madde imleri ve süsler okunmaz
    (r"(?<=[\w)])²", " kare", 0), (r"(?<=[\w)])³", " küp", 0), (r"[⁰¹²³⁴-⁹₀-₉]+", " ", 0),
    (r"\s*≥\s*", " büyük eşittir ", 0), (r"\s*≤\s*", " küçük eşittir ", 0), (r"\s*≠\s*", " eşit değildir ", 0),
    (r"\bT\.\s?C\.", "te ce", 0), (r"\bav\.\s*(?=[A-ZÇĞİÖŞÜ])", "avukat ", re.I), (r"\bek\s*-\s*(?=\d)", "ek ", re.I),
    (r"(?<![\d.,/])(\d{1,3})\.\s*(?=(?:" + _COUNTED + r")\b)", lambda m: ordinal(int(m[1])) + " ", re.I),   # 3. Asliye
    (r"\bbkz\.\s*", "bakınız ", re.I), (r"\bss?\.\s*(?=\d)", "sayfa ", re.I), (r"\bmd?\.\s*(?=\d)", "madde ", re.I),
    (r"\bf\.\s*(?=\d)", "fıkra ", re.I), (r"\bvb\.", "ve benzeri", re.I), (r"\bvs\.", "vesaire", re.I), (r"\bvd\.", "ve diğerleri", re.I),
    (r"\b(\d{1,4})/(\d{1,3})\s*-\s*([a-zçğıöşü])\b", r"\1 bölü \2 \3", re.I),           # madde 100/2-a
    (r"\b((?:19|20)\d\d)/(\d{1,6})\b", r"\1 bölü \2", 0),                              # esas no 2023/1234
    (r"\s*[(\[{]\s*", ", ", 0), (r"\s*[)\]}]\s*(?=[.,;:!?])", "", 0), (r"\s*[)\]}]\s*", ", ", 0),
    (r"(?:\.\s*){4,}", " ", 0),                                                       # içindekiler noktaları
    (r"\s+[-–—]\s*,", ",", 0), (r"^[\s,;:.\-–—]+", "", 0), (r",(?:\s*,)+", ",", 0)))


class VoiceError(Exception):
    pass


def voice_dir() -> str:
    return os.path.join(appinfo.resource_dir(), "ses")


def available() -> bool:
    """Ses dosyaları ve çalıştırıcısı yerinde mi (hiçbir şey yüklemeden bakar)."""
    d = voice_dir()
    return all(os.path.isfile(os.path.join(d, f)) for f in FILES) and \
        all(importlib.util.find_spec(m) is not None for m in ("onnxruntime", "normalizer_tr"))


def tr_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


def to_alphabet(text: str, vocab) -> str:
    """Modelin tanıdığı harflere indirger: küçük harf, düz tırnak; tanınmayan işaret boşluk olur."""
    out = []
    for ch in tr_lower(_UNSAFE.sub(" ", text).translate(_TYPO)):
        if ch not in _TURKISH:
            ch = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
        out.append(ch if ch and all(c in vocab for c in ch) else " ")
    return " ".join("".join(out).split())


def chunk(text: str, speed: float = 1.0) -> List[Tuple[str, float]]:
    """≤10 sn'lik parçalar ve ardındaki duraklar; önce cümle, sonra virgül, en son sözcük arasından böler."""
    limit = int(min(MAX_LETTERS, LETTERS_PER_SECOND * MAX_SECONDS * speed))
    out, rest = [], text.strip()
    while rest:
        cut, pause = len(rest), 0.0
        if len(rest) > limit:
            cut = limit
            for pattern, gap in _CUTS:
                ends = [m.end() for m in pattern.finditer(rest[:limit + 1])]
                if ends:
                    cut, pause = ends[-1], gap
                    break
        piece, rest = rest[:cut].strip(), rest[cut:].strip()
        if any(c.isalpha() for c in piece):
            if not re.search(r"[.!?]$", piece.rstrip("\"')")):
                piece = piece.rstrip(",;:- ") + "."
            out.append((piece, pause))
    if out:
        out[-1] = (out[-1][0], 0.0)
    return out


def _words(text: str):
    """Her harfin sözcük sırası ve o sözcüğün ilk harfi (boşluk sonraki sözcüğe aittir)."""
    starts = [i for i, c in enumerate(text) if c != " " and (i == 0 or text[i - 1] == " ")] or [0]
    bounds = np.array([0, *starts[1:], len(text)])
    n = np.diff(bounds)
    return np.repeat(np.arange(len(n)), n), np.repeat(bounds[:-1], n)


def _plan(cw, wstart, dur):
    """Harf sürelerinden kare çizelgesi: karenin sözcüğü ve harf/kare konumları (harf birimiyle)."""
    n = int(cw[-1]) + 1
    counts = np.clip(np.round(np.bincount(cw, dur, n)), 1, MAX_WORD_FRAMES).astype(np.int64)
    fw = np.repeat(np.arange(n), counts)[:MAX_FRAMES]
    fp = (np.arange(len(fw)) - (np.cumsum(counts) - counts)[fw]) / counts[fw]
    c = np.maximum(dur, 1e-4)
    done = np.cumsum(c)
    cp = np.clip((done - (done - c)[wstart] - 0.5 * c) / np.maximum(np.bincount(cw, c, n)[cw], 1e-8), 0, 1)
    wlen = np.maximum(np.bincount(cw, minlength=n), 1).astype(np.float64)
    woff = np.cumsum(wlen) - wlen
    return fw, (woff[cw] + cp * wlen[cw]).astype(np.float32), (woff[fw] + fp * wlen[fw]).astype(np.float32)


class TurkishVoice:
    """Model bir kez yüklenir; `stream` arka planda çağrılır (aynı anda tek iş parçacığından)."""

    def __init__(self, folder: Optional[str] = None):
        folder = folder or voice_dir()
        try:
            import normalizer_tr
            import onnxruntime as ort
            ort.disable_telemetry_events()
            opt = ort.SessionOptions()
            opt.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 2) // 2))     # arayüze pay kalsın
            opt.log_severity_level = 3
            with open(os.path.join(folder, "meta.json"), encoding="utf-8") as f:
                self.meta = json.load(f)
            self._norm, self._norm_error = normalizer_tr.Normalizer(), normalizer_tr.NormalizationError
            self._text, self._sound, self._decoder = (
                ort.InferenceSession(os.path.join(folder, n), opt, providers=["CPUExecutionProvider"]) for n in FILES[:3])
        except Exception as ex:
            raise VoiceError(f"Yerleşik Türkçe ses açılamadı: {ex}") from ex
        self._ids = {ch: i for i, ch in enumerate(self.meta["vocab"])}
        self._vocab = {v for v in self.meta["vocab"] if len(v) == 1}

    def speakable(self, text: str) -> str:
        text = " ".join(_UNSAFE.sub(" ", text).split())
        for pattern, said in _READ:
            text = pattern.sub(said, text)
        text = " ".join(text.split())
        if not text:
            return ""
        try:
            text = self._norm.normalize(text, ambiguity_policy="fallback").normalized_text
        except self._norm_error:                 # çevrilemedi: sayılar yutulmasın, rakam rakam okunsun
            text = re.sub(r"[0-9]", lambda m: f" {_ONES[int(m[0])]} ", text)
        return to_alphabet(text, self._vocab)

    def stream(self, text: str, speed: float = 1.0, cancelled: Callable[[], bool] = lambda: False) -> Iterator[np.ndarray]:
        """float32 (−1…1), tek kanal, 48 kHz parçalar. Aynı metin hep aynı sesi verir."""
        steps, dim, hop = len(self.meta["times"]), self.meta["latent_dim"], self.meta["hop"]
        for k, (piece, pause) in enumerate(chunk(self.speakable(text), speed)):
            if cancelled():
                return
            ids = np.array([[self._ids.get(c, 1) for c in piece]], np.int64)
            cw, wstart = _words(piece)
            h, dur = self._text.run(None, {"ids": ids})
            fw, cg, fg = _plan(cw, wstart, dur[0].astype(np.float64) / speed)
            if cancelled():
                return
            noise = np.random.default_rng(k).standard_normal((1, steps, len(fw), dim), np.float32)
            (lat,) = self._sound.run(None, {"h": h, "cg": cg[None], "fg": fg[None], "cw": cw[None].astype(np.int64),
                                            "fw": fw[None].astype(np.int64), "noise": noise})
            z, s = lat.transpose(0, 2, 1), 0
            while s < len(fw):
                if cancelled():
                    return
                e = min(len(fw), s + (FIRST_WINDOW if s == 0 and k == 0 else WINDOW))
                a, b = max(0, s - CONTEXT), min(len(fw), e + CONTEXT)
                (audio,) = self._decoder.run(None, {"z": np.ascontiguousarray(z[:, :, a:b])})
                yield audio[0, (s - a) * hop:(e - a) * hop]
                s = e
            if pause:
                yield np.zeros(int(pause * RATE), np.float32)

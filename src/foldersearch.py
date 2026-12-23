"""
foldersearch.py
===============
Bir klasördeki belgelerin içinde arama (arayüzsüz). PDF'lerin yanında UDF, e-posta, e-kitap ve metin dosyalarına, istenirse
Word / Excel / PowerPoint'e de bakar; taranmış sayfalar istenirse OCR ile okunur. Hiçbir dosyaya yazılmaz; okunan metin
yalnız uygulama açıkken bellekte tutulur. Okunamayan her dosya ve sayfa sonuçta bildirilir.
"""

from __future__ import annotations

import os
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

import pymupdf as fitz

import importers

PLAIN = tuple(e for e in importers.IMPORT_EXTS if e not in importers.OFFICE_EXTS + importers.PHOTO_EXTS)
CACHE_CHARS = 40_000_000
BEFORE, AFTER = 40, 80               # eşleşmenin iki yanında gösterilen harf sayısı
_cache: "OrderedDict[tuple, tuple]" = OrderedDict()
_ACCENT = str.maketrans("şğüöçâîûêéèáàñäß", "sguocaiueeeaanas")


@dataclass
class Options:
    subfolders: bool = True
    whole_word: bool = False
    all_words: bool = False           # sözcükler ayrı ayrı aranır: hepsi aynı sayfada geçmeli
    plain_letters: bool = False       # ş = s, ğ = g, ü = u…
    ocr: bool = False
    office: bool = False


@dataclass
class Hit:
    page: int
    snippet: str
    start: int                        # eşleşmenin snippet içindeki yeri
    length: int


@dataclass
class FileResult:
    path: str
    hits: List[Hit] = field(default_factory=list)
    count: int = 0                    # toplam eşleşme (sayfa başına bir satır gösterilir)
    unread_pages: int = 0             # taranmış, metni okunmamış sayfalar
    error: str = ""


def fold(text: str, plain: bool = False) -> str:
    """Büyük/küçük harf ayrımını Türkçeye uygun kaldırır (İ, I, ı, i aynı sayılır). Uzunluk değişmez."""
    out = "".join("i" if c in "İIı" else (c.lower() if len(c.lower()) == 1 else c) for c in text)
    return out.translate(_ACCENT) if plain else out


def squeeze(text: str) -> str:
    """Satır sonu ve art arda boşlukları teke indirir; satır sonunda tireyle bölünen kelimeyi birleştirir."""
    text = text.replace("\u00ad", "").replace("-\n", "\uffff")
    out = []
    for i, c in enumerate(text):
        if c == "\uffff":
            joins = i and text[i - 1].isalpha() and text[i + 1:i + 2].islower()
            out.append("" if joins else "- ")
        else:
            out.append(c)
    return " ".join("".join(out).split())


def find_all(text: str, needle: str, whole: bool) -> List[int]:
    out, i = [], text.find(needle)
    while i >= 0:
        j = i + len(needle)
        if not whole or not ((i and text[i - 1].isalnum()) or (j < len(text) and text[j].isalnum())):
            out.append(i)
        i = text.find(needle, i + 1 if whole else j)
    return out


def match(text: str, query: str, opt: Options) -> Tuple[int, Optional[Hit]]:
    """Sayfa metninde (toplam eşleşme, ilk eşleşmenin parçası). Sayfa numarası çağırana aittir."""
    hay = fold(text, opt.plain_letters)
    terms = [fold(t, opt.plain_letters) for t in (query.split() if opt.all_words else [" ".join(query.split())]) if t]
    total, first = 0, None
    for t in terms:
        found = find_all(hay, t, opt.whole_word)
        if not found:
            return 0, None
        total += len(found)
        if first is None:
            first = (found[0], len(t))
    if first is None:
        return 0, None
    at, n = first
    a, b = max(0, at - BEFORE), min(len(text), at + n + AFTER)
    while a > 0 and not text[a - 1].isspace() and at - a < BEFORE + 15:
        a -= 1
    while b < len(text) and not text[b].isspace() and b - at - n < AFTER + 15:
        b += 1
    pre, post = "… " if a else "", " …" if b < len(text) else ""
    return total, Hit(0, pre + text[a:b] + post, len(pre) + at - a, n)


def files(root: str, opt: Options) -> List[str]:
    exts = (".pdf",) + PLAIN + (importers.OFFICE_EXTS if opt.office else ())
    out = []
    for base, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith((".", "$"))) if opt.subfolders else []
        out += [os.path.join(base, n) for n in sorted(names, key=fold)
                if n.lower().endswith(exts) and not n.startswith(("~$", "."))]
    return out


def _pages(path: str, opt: Options, cancelled: Callable[[], bool], tess) -> Tuple[List[str], int]:
    """(sayfa metinleri, metni okunamayan sayfa sayısı); değişmemiş dosya ikinci aramada yeniden okunmaz."""
    st = os.stat(path)
    key = (os.path.normcase(os.path.abspath(path)), st.st_mtime_ns, st.st_size, bool(opt.ocr and tess))
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    if path.lower().endswith(".pdf"):
        doc = fitz.open(path)
    else:
        doc = fitz.open("pdf", importers.convert(path, cancelled).data)
    texts, unread = [], 0
    try:
        if doc.needs_pass:
            raise ValueError("Parolalı, okunamadı")
        for page in doc:
            if cancelled():
                raise importers.Cancelled()
            t = page.get_text("text")
            if not t.strip() and (page.get_images() or page.get_drawings()):
                if opt.ocr and tess:
                    try:
                        t = page.get_text("text", textpage=page.get_textpage_ocr(language=tess[1], dpi=200, full=True, tessdata=tess[0]))
                    except Exception:
                        unread += 1
                else:
                    unread += 1
            texts.append(squeeze(t))
    finally:
        doc.close()
    _cache[key] = (texts, unread)
    while len(_cache) > 1 and sum(len(t) for v in _cache.values() for t in v[0]) > CACHE_CHARS:
        _cache.popitem(last=False)
    return texts, unread


def search_file(path: str, query: str, opt: Options, cancelled: Callable[[], bool] = lambda: False, tess=None) -> FileResult:
    res = FileResult(path)
    try:
        texts, res.unread_pages = _pages(path, opt, cancelled, tess)
    except importers.Cancelled:
        raise
    except Exception as ex:
        res.error = str(ex).splitlines()[0][:160] if str(ex) else type(ex).__name__
        return res
    for i, t in enumerate(texts):
        n, hit = match(t, query, opt)
        if hit is not None:
            hit.page = i
            res.count += n
            res.hits.append(hit)
    return res


def search(root: str, query: str, opt: Options, on_file: Callable[[int, int, FileResult], None],
           cancelled: Callable[[], bool] = lambda: False, tess=None) -> int:
    """Dosyaları sırayla arar; her dosyada `on_file(sıra, toplam, sonuç)`. Bakılan dosya sayısını döndürür."""
    todo = files(root, opt)
    for i, p in enumerate(todo):
        if cancelled():
            return i
        try:
            r = search_file(p, query, opt, cancelled, tess)
        except importers.Cancelled:
            return i
        on_file(i + 1, len(todo), r)
    return len(todo)

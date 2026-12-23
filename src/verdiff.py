"""
verdiff.py
==========
İki belge sürümü arasındaki farkları bulan motor (arayüz: ui/verdiffui.py).

* Yazı: kelimeler GÖRÜNEN satırlara dizilir, önce satırlar bütün belge boyunca, sonra değişen satırların kelimeleri
  eşlenir. Böylece araya sayfa ya da satır girince sonrası "değişmiş" sayılmaz.
* Yazı dışı (çizgi, çizim, damga, resim): eşleşen sayfaların görüntüsü, yazı alanları örtülerek karşılaştırılır.
* Karşılaştırılamayan her şey `notes` ile bildirilir: "fark yok" sözü, bakılmamış bir sayfayı gizlemesin.
* Belgeler `load()` ile kopyalanır ve sayfa döndürmeleri içeriğe işlenir; kutular görünen sayfa pt'sidir.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter, OrderedDict
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from typing import Callable, Dict, List, Optional, Tuple

import pymupdf as fitz
from PIL import Image, ImageChops, ImageDraw, ImageFilter

import pii

Box = Tuple[int, "fitz.Rect"]                     # (sayfa, kutu)
KINDS = OrderedDict([("change", "Değişti"), ("add", "Eklendi"), ("del", "Silindi"), ("visual", "Görsel fark"),
                     ("page_add", "Yeni sayfa"), ("page_del", "Çıkarılan sayfa")])
COLORS = dict(change="#d98a1f", add="#2fa866", visual="#8f63d8", page_add="#2fa866", page_del="#d05454")
COLORS["del"] = "#d05454"
DPI, CELL, INK = 100, 8, 24                       # görsel karşılaştırma: çözünürlük, hücre px, en az koyuluk farkı
MAX_BOXES = 20                                    # sayfada bundan çok görsel fark tek kutuda toplanır


class Stopped(Exception):
    pass


@dataclass
class Word:
    text: str
    page: int
    rect: "fitz.Rect"

    @property
    def key(self) -> str:                         # aynı görünen yazılar eşit sayılır (yumuşak tire, bitişik harf)
        return unicodedata.normalize("NFKC", self.text.replace("\xad", "-").replace("\u2010", "-").replace("\u2011", "-"))


@dataclass
class Change:
    kind: str
    old: str = ""
    new: str = ""
    a: List[Box] = field(default_factory=list)    # eski sürümdeki kutular
    b: List[Box] = field(default_factory=list)    # yeni sürümdeki kutular
    at_a: Optional[Box] = None                    # karşı tarafta bakılacak yer (eklenen/silinen için komşu kelime)
    at_b: Optional[Box] = None

    def where(self, side: str) -> Optional[Box]:
        boxes = self.a if side == "a" else self.b
        return boxes[0] if boxes else (self.at_a if side == "a" else self.at_b)

    def swapped(self) -> "Change":
        kind = {"add": "del", "del": "add", "page_add": "page_del", "page_del": "page_add"}.get(self.kind, self.kind)
        return Change(kind, self.new, self.old, self.b, self.a, self.at_b, self.at_a)


@dataclass
class Result:
    changes: List[Change]
    pairs: List[Tuple[Optional[int], Optional[int]]]          # (eski sayfa, yeni sayfa)
    notes: List[str] = field(default_factory=list)
    scanned: int = 0                              # yazısı okunamayan (OCR isteyen) sayfa sayısı
    folded: bool = False                          # büyük/küçük harf yok sayıldı

    def swapped(self) -> "Result":
        # sıra yeni sürüme göredir: yalnız eskide olan sayfalar da yerinde kalsın diye çiftler olduğu gibi döner
        return replace(self, changes=[c.swapped() for c in self.changes], pairs=[(b, a) for a, b in self.pairs])


# ---------------------------------------------------------------------------
def load(doc: "fitz.Document") -> "fitz.Document":
    """Karşılaştırmaya hazır bağımsız kopya (döndürmeler içeriğe işlenmiş)."""
    out = fitz.open("pdf", doc.write())
    for page in out:
        if page.rotation:
            page.remove_rotation()
    return out


def is_scan(page) -> bool:
    area = abs(page.rect)
    return any(abs(fitz.Rect(i["bbox"]) & page.rect) > 0.75 * area for i in page.get_image_info())


def lines_of(words: List[Word]) -> List[List[Word]]:
    """Kelimeleri gözün gördüğü satırlara dizer (PDF içindeki yazılma sırası sürümden sürüme değişebilir)."""
    rows: List[list] = []                         # [üst, alt, kelimeler]
    for w in sorted(words, key=lambda w: (w.rect.y0 + w.rect.y1) / 2):
        mid = (w.rect.y0 + w.rect.y1) / 2
        if rows and mid < rows[-1][1] - 0.25 * (rows[-1][1] - rows[-1][0]) and w.rect.y0 < rows[-1][1]:
            rows[-1][2].append(w)
        else:
            rows.append([w.rect.y0, w.rect.y1, [w]])
    return [sorted(r[2], key=lambda w: w.rect.x0) for r in rows]


def _turned(raw) -> int:
    """Yan yatmış yazının yönü: 90 (yukarıdan aşağı okunur), 270 180 ya da 0. raw: get_text("words") satırları."""
    tall = sum(1 if w[3] - w[1] > w[2] - w[0] else -1 for w in raw if len(w[4]) > 2)
    if tall <= 0:
        left = sum(1 if b[0] < a[0] else -1 for a, b in zip(raw, raw[1:]) if a[5:7] == b[5:7] and abs(a[1] - b[1]) < 2)
        return 180 if left > 0 else 0
    down = sum(1 if b[1] > a[1] else -1 for a, b in zip(raw, raw[1:]) if a[5:7] == b[5:7])
    return 90 if down >= 0 else 270


def _reading(raw, page: int) -> List[List[Word]]:
    """Sayfanın satırları; yan yatmış yazı, dik duruyormuş gibi sıralanır."""
    words = [Word(w[4], page, fitz.Rect(w[:4])) for w in raw if w[4].strip()]
    t = _turned(raw)
    if not t:
        return lines_of(words)
    up = {id(w): w for w in words}
    flat = []
    for w in words:
        r = w.rect
        v = Word(w.text, page, {90: fitz.Rect(r.y0, -r.x1, r.y1, -r.x0), 270: fitz.Rect(-r.y1, r.x0, -r.y0, r.x1),
                                180: fitz.Rect(-r.x1, -r.y1, -r.x0, -r.y0)}[t])
        flat.append((v, w))
    back = {id(v): up[id(w)] for v, w in flat}
    return [[back[id(v)] for v in ln] for ln in lines_of([v for v, _w in flat])]


def _align(ops, a: Dict[str, list], starts: Dict[str, set]):
    """Yinelenen satırlar (her sayfadaki başlık) yüzünden kayan silme/ekleme aralığını sayfa başına oturtur:
    çıkarılan sayfa, komşu sayfanın başlığını da silinmiş göstermesin. a: aralığın ait olduğu satırlar."""
    ops = [list(o) for o in ops]
    for k in range(1, len(ops) - 1):
        tag, l0, l1, m0, m1 = ops[k]
        if tag not in ("delete", "insert") or ops[k - 1][0] != "equal" or ops[k + 1][0] != "equal":
            continue
        x, y = (1, 2) if tag == "delete" else (3, 4)
        s0, s1 = ops[k][x], ops[k][y]
        n, best = 0, 0
        while n < ops[k - 1][2] - ops[k - 1][1] and s0 - n > 0 and a[tag][s0 - n - 1] == a[tag][s1 - n - 1]:
            n += 1
            if s0 - n in starts[tag]:
                best = n
                break
        if s0 in starts[tag] or not best:
            continue
        for i in (1, 2, 3, 4):
            ops[k][i] -= best
        for i in (2, 4):
            ops[k - 1][i] -= best
        for i in (1, 3):
            ops[k + 1][i] -= best
    return ops


def _opcodes(a: list, b: list):
    # çok uzun ve tümüyle değişmiş parçalarda sık geçen kelimeler çapa olmaz: süre patlamasın
    return SequenceMatcher(None, a, b, autojunk=max(len(a), len(b)) > 4000).get_opcodes()


def _word_ops(a: List[List[str]], b: List[List[str]]):
    """Değişen satır öbeğinin kelime farkları. Satırlar önce benzerliğine göre eşlenir (değişen satırın altına eklenen
    satır ona karışmasın); yazı satırlara yeniden dağıldıysa öbek tek parça olarak karşılaştırılır."""
    fa, fb = [w for ln in a for w in ln], [w for ln in b for w in ln]
    flat = _opcodes(fa, fb)
    if len(a) + len(b) < 3 or not a or not b or len(a) * len(b) > 4000:
        return flat

    def alike(x, y):
        s = 2 * sum((Counter(x) & Counter(y)).values()) / max(1, len(x) + len(y))
        return s if s >= 0.4 else 0.0
    n, m = len(a), len(b)
    sim = [[alike(x, y) for y in b] for x in a]
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            best[i][j] = max(best[i + 1][j], best[i][j + 1], best[i + 1][j + 1] + sim[i][j] if sim[i][j] else 0)
    ops, i, j, x, y = [], 0, 0, 0, 0
    gone, came = set(), set()                      # satır sonundan çıkan / satır sonuna gelen kelimeler
    while i < n or j < m:
        if i < n and j < m and sim[i][j] and best[i][j] == best[i + 1][j + 1] + sim[i][j]:
            if (gone and b[j][0] in gone) or (came and a[i][0] in came):
                return flat                        # kelime alt/üst satıra kaymış: paragraf yeniden dizilmiş
            part = _opcodes(a[i], b[j])
            t, p, q, r, s = part[-1]
            gone, came = (set(a[i][p:q]), set(b[j][r:s])) if t != "equal" else (set(), set())
            ops += [(t, x + p, x + q, y + r, y + s) for t, p, q, r, s in part]
            x, y, i, j = x + len(a[i]), y + len(b[j]), i + 1, j + 1
        elif j >= m or (i < n and best[i][j] == best[i + 1][j]):
            if a[i][0] in came:
                return flat
            ops.append(("delete", x, x + len(a[i]), y, y))
            x, i = x + len(a[i]), i + 1
        else:
            if b[j][0] in gone:
                return flat
            ops.append(("insert", x, x, y, y + len(b[j])))
            y, j = y + len(b[j]), j + 1

    def cost(o):
        return sum(q - p + s - r for t, p, q, r, s in o if t != "equal")
    return ops if cost(ops) <= 1.6 * cost(flat) + 2 else flat


def _split_pages(words: List[Word]) -> List[List[Word]]:
    out: List[List[Word]] = []
    for w in words:
        if out and out[-1][-1].page == w.page:
            out[-1].append(w)
        else:
            out.append([w])
    return out


def _boxes(words: List[Word]) -> List[Box]:
    """Art arda kelimeler satır satır tek kutuda birleşir."""
    out: List[Box] = []
    for w in words:
        if out and out[-1][0] == w.page and abs(out[-1][1].y0 - w.rect.y0) < 0.6 * w.rect.height \
                and -2 < w.rect.x0 - out[-1][1].x1 < 3 * w.rect.height:
            out[-1] = (w.page, out[-1][1] | w.rect)
        else:
            out.append((w.page, fitz.Rect(w.rect)))
    return out


def _text(words: List[Word]) -> str:
    return " ".join(w.text for w in words)


def number(s: str) -> Optional[float]:
    """Ölçü değeri; binlik mi ondalık mı belli olmayan (1.250) sayı ve
    revizyon numarası (03) için None."""
    s = s.strip().replace("\u2212", "-").replace("\xad", "-")
    if not re.fullmatch(r"[+\-±]?\d+([.,]\d+)?", s) or re.fullmatch(r"[+\-±]?[1-9]\d{0,2}[.,]\d{3}|0\d+", s):
        return None
    return float(s.lstrip("±").replace(",", "."))


def delta(old: str, new: str) -> str:
    """İki ölçü arasındaki fark: "+0,13"; sayı değillerse boş."""
    a, b = number(old), number(new)
    if a is None or b is None or a == b:
        return ""
    places = max(len(re.split("[.,]", s)[1]) if re.search("[.,]", s) else 0 for s in (old, new))
    out = f"{b - a:+.{places}f}"
    return out.replace(".", ",") if "," in old + new else out


# ---------------------------------------------------------------------------
class _Side:
    def __init__(self, doc, ocr, check, notes, name):
        self.doc, self.words, self.lines, self.blind, self.read = doc, [], [], [], []
        self.scan, self.starts = [], set()              # starts: sayfaların ilk satır numaraları
        for i, page in enumerate(doc):
            check()
            self.scan.append(is_scan(page))
            ws = pii.page_words(page)
            if not ws and ocr and page.get_images():
                ws = pii.page_words(page, ocr)
                if ws:
                    self.read.append(i)
            if not ws and (page.get_images() or page.get_drawings()):
                self.blind.append(i)
            self.starts.add(len(self.lines))
            for ln in _reading(ws, i):
                self.lines.append((len(self.words), len(self.words) + len(ln)))
                self.words += ln
        self.keys = [w.key for w in self.words]
        self.by_page: Dict[int, List[Word]] = {}
        for w in self.words:
            self.by_page.setdefault(w.page, []).append(w)
        for pages, text in ((self.blind, "yazı bulunamadı; içindeki yazı karşılaştırılamadı"),
                            (self.read, "OCR ile okundu; okuma hataları fark gibi görünebilir, gerçek fark kaçabilir")):
            if pages:
                notes.append(f"{name}, {_pages(pages)}: {text}.")

    def near(self, i) -> Optional[Box]:
        """i. kelimenin yeri; sondaysa bir önceki."""
        if not self.words:
            return (0, fitz.Rect(0, 0, 10, 10)) if self.doc.page_count else None
        w = self.words[max(0, min(i, len(self.words) - 1))]
        return w.page, w.rect


def fold(s: str) -> str:
    """Büyük/küçük harfi yok say; i, ı, İ, I bir sayılır ("ISO" = "iso", "İMZA" = "imza")."""
    return s.replace("İ", "i").replace("I", "i").replace("ı", "i").casefold()


def _pages(p: List[int]) -> str:
    p = sorted(p)
    return ", ".join(str(x + 1) for x in p[:10]) + ("…" if len(p) > 10 else "") + ". sayfa"


def compare(da: "fitz.Document", db: "fitz.Document", ocr=None, progress: Callable[[int, int], None] = lambda i, n: None,
            cancelled: Callable[[], bool] = lambda: False, ignore_case: bool = False) -> Result:
    """da: eski, db: yeni sürüm (`load()` çıktıları). ocr: (tessdata, dil) | None."""
    def check():
        if cancelled():
            raise Stopped()
    notes: List[str] = []
    total = da.page_count + db.page_count + max(da.page_count, db.page_count)
    A, B = _Side(da, ocr, check, notes, "Eski sürüm"), _Side(db, ocr, check, notes, "Yeni sürüm")
    if ignore_case:
        A.keys, B.keys = [fold(k) for k in A.keys], [fold(k) for k in B.keys]
        notes.append("Büyük/küçük harf farkları yok sayıldı.")
    progress(da.page_count + db.page_count, total)

    votes: Counter = Counter()                     # (eski sayfa, yeni sayfa) -> ortak kelime
    raw = []                                       # (eski kelime aralığı, yeni kelime aralığı)

    def same(i, j, n):
        for k in range(n):
            votes[A.words[i + k].page, B.words[j + k].page] += 1

    def span(side, l0, l1):
        if l0 < l1:
            return side.lines[l0][0], side.lines[l1 - 1][1]
        at = side.lines[l0][0] if l0 < len(side.lines) else len(side.words)
        return at, at
    ka = ["\x1f".join(A.keys[s:e]) for s, e in A.lines]
    kb = ["\x1f".join(B.keys[s:e]) for s, e in B.lines]
    for tag, l0, l1, m0, m1 in _align(_opcodes(ka, kb), dict(delete=ka, insert=kb), dict(delete=A.starts, insert=B.starts)):
        check()
        (i0, i1), (j0, j1) = span(A, l0, l1), span(B, m0, m1)
        if tag == "equal":
            same(i0, j0, i1 - i0)
            continue
        for t, x0, x1, y0, y1 in _word_ops([A.keys[s:e] for s, e in A.lines[l0:l1]],
                                           [B.keys[s:e] for s, e in B.lines[m0:m1]]):
            if t == "equal":
                same(i0 + x0, j0 + y0, x1 - x0)
            else:
                raw.append((i0 + x0, i0 + x1, j0 + y0, j0 + y1))

    pairs = _pair_pages(votes, da.page_count, db.page_count)
    to_b = {a: b for a, b in pairs if a is not None and b is not None}
    alone_a = {a for a, b in pairs if b is None}
    alone_b = {b for a, b in pairs if a is None}
    changes: List[Change] = []
    for i0, i1, j0, j1 in raw:
        wa = [w for w in A.words[i0:i1] if w.page not in alone_a]        # tek başına kalan sayfa ayrıca yazılır
        wb = [w for w in B.words[j0:j1] if w.page not in alone_b]
        pa, pb = _split_pages(wa), _split_pages(wb)
        if len(pa) == 1 and len(pb) == 1:
            changes.append(Change("change", _text(wa), _text(wb), _boxes(wa), _boxes(wb)))
            continue
        while pa and pb and to_b.get(pa[0][0].page) == pb[0][0].page:    # sayfa sınırını aşan değişiklik
            x, y = pa.pop(0), pb.pop(0)
            changes.append(Change("change", _text(x), _text(y), _boxes(x), _boxes(y)))
        for x in pa:
            changes.append(Change("del", _text(x), "", _boxes(x), at_b=_same_page(B, j0, to_b.get(x[0].page))))
        back = {b: a for a, b in to_b.items()}
        for y in pb:
            changes.append(Change("add", "", _text(y), b=_boxes(y), at_a=_same_page(A, i0, back.get(y[0].page))))

    unseen = []
    for k, (a, b) in enumerate(pairs):
        check()
        progress(da.page_count + db.page_count + min(k, max(da.page_count, db.page_count)), total)
        if a is None or b is None:
            side, p = (A, a) if b is None else (B, b)
            box = [(p, fitz.Rect(side.doc[p].rect))]
            text = _text(side.by_page.get(p, []))
            changes.append(Change("page_del", text, "", a=box) if b is None else Change("page_add", "", text, b=box))
            continue
        ra, rb = da[a].rect, db[b].rect
        if abs(ra.width - rb.width) > 2 or abs(ra.height - rb.height) > 2:
            notes.append(f"{b + 1}. sayfanın boyutu değişmiş ({_mm(ra)} → {_mm(rb)}).")
        scan = A.scan[a] or B.scan[b]
        found = visual(da[a], db[b], [] if scan else A.by_page.get(a, []), [] if scan else B.by_page.get(b, []), scan)
        if found is None:
            unseen.append(b)
            continue
        text_a = [r for c in changes for p, r in c.a if p == a]
        text_b = [r for c in changes for p, r in c.b if p == b]
        for box_a, box_b in found:                 # yazı farkı olarak zaten bildirilen yer yinelenmez
            if not any(abs(box_a & r) > 0.3 * abs(box_a) for r in text_a) and \
                    not any(abs(box_b & r) > 0.3 * abs(box_b) for r in text_b):
                changes.append(Change("visual", a=[(a, box_a)], b=[(b, box_b)]))
    if unseen:
        notes.append(f"Yeni sürüm, {_pages(unseen)}: taranmış görüntüler baştan sona farklı; imza, damga ve çizim "
                     "farkları ayırt edilemedi, gözle bakın.")
    rank = {p: i for i, p in enumerate(pairs)}
    row_a = {a: i for (a, _b), i in rank.items() if a is not None}
    row_b = {b: i for (_a, b), i in rank.items() if b is not None}

    def order(c: Change):
        w = c.where("b") if c.b or not c.a else None
        if w is not None:
            return row_b[w[0]], w[1].y0, w[1].x0
        w = c.a[0]
        return row_a[w[0]], w[1].y0, w[1].x0
    changes.sort(key=order)
    progress(total, total)
    return Result(changes, pairs, notes, 0 if ocr else len(A.blind) + len(B.blind), ignore_case)


def _same_page(side: _Side, i: int, page: Optional[int]) -> Optional[Box]:
    """i. kelimenin yakınındaki yer; ama eşleşen sayfanın içinde kalır."""
    box = side.near(i)
    if page is None or box is None or box[0] == page:
        return box
    ws = side.by_page.get(page)
    if not ws:
        return page, fitz.Rect(0, 0, 10, 10)
    w = ws[-1] if box[0] > page else ws[0]
    return page, w.rect


def _mm(r) -> str:
    return f"{r.width / 72 * 25.4:.0f}×{r.height / 72 * 25.4:.0f} mm"


def _pair_pages(votes: Counter, na: int, nb: int):
    """Sayfaları ortak kelimelerine göre eşler; kalanları iki eşleşmenin arasında sırayla."""
    a_of: Dict[int, int] = {}
    used = set()
    for (a, b), _n in sorted(votes.items(), key=lambda kv: (-kv[1], abs(kv[0][0] - kv[0][1]))):
        if b not in a_of and a not in used and all((a < x) == (b < y) for y, x in a_of.items()):      # sıra bozulmasın
            a_of[b] = a
            used.add(a)
    out: List[Tuple[Optional[int], Optional[int]]] = []
    pa = pb = 0
    for b in sorted(a_of) + [nb]:
        a = a_of.get(b, na)
        ga, gb = list(range(pa, a)), list(range(pb, b))
        n = min(len(ga), len(gb))
        out += list(zip(ga[:n], gb[:n])) + [(x, None) for x in ga[n:]] + [(None, y) for y in gb[n:]]
        if b < nb:
            out.append((a, b))
        pa, pb = a + 1, b + 1
    return out


# ---------------------------------------------------------------------------
def _image(page, size=None) -> Image.Image:
    px = page.get_pixmap(dpi=DPI, alpha=False)
    im = Image.frombytes("RGB", (px.width, px.height), px.samples)
    return im if size is None or im.size == size else im.resize(size, Image.Resampling.BILINEAR)


def visual(pa, pb, words_a, words_b, scan: bool) -> Optional[list]:
    """Yazı dışındaki farkların [(eski kutu, yeni kutu)] listesi. None: görüntüler baştan sona farklı (tarama)."""
    ia = _image(pa)
    ib = _image(pb, ia.size)
    if ia.tobytes() == ib.tobytes():
        return []
    sx, sy = pa.rect.width / ia.width, pa.rect.height / ia.height
    kx, ky = pb.rect.width / ia.width, pb.rect.height / ia.height
    for words, (ux, uy) in ((words_a, (sx, sy)), (words_b, (kx, ky))):      # yazılar iki görüntüde de örtülür
        for im in (ia, ib):
            d = ImageDraw.Draw(im)
            for w in words:
                r = w.rect
                d.rectangle((r.x0 / ux - 2, r.y0 / uy - 1, r.x1 / ux + 2, r.y1 / uy + 1), fill="white")
    raw = ImageChops.difference(ia, ib).getbbox()
    if raw is None:
        return []
    ox, oy = max(0, raw[0] // CELL * CELL - CELL), max(0, raw[1] // CELL * CELL - CELL)      # yalnız farklı bölge incelenir
    ia, ib = (im.crop((ox, oy, min(im.width, raw[2] + CELL), min(im.height, raw[3] + CELL))) for im in (ia, ib))
    whole = pa.rect.width / sx * pa.rect.height / sy / CELL / CELL
    # 1 px kayma ve kenar yumuşatma fark sayılmaz: bir taraftaki mürekkep, ötekinin çevresinde de yoksa farktır
    low = ImageFilter.MinFilter(3)
    d = ImageChops.lighter(ImageChops.subtract(ib.filter(low), ia), ImageChops.subtract(ia.filter(low), ib))
    r, g, b = d.split()
    ink = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 if v > INK else 0)
    if ink.getbbox() is None:
        return []
    W, H = -(-ink.width // CELL), -(-ink.height // CELL)
    full = Image.new("L", (W * CELL, H * CELL))
    full.paste(ink)
    small = full.reduce(CELL)                      # hücredeki farklı piksel oranı (0–255)
    get = small.tobytes()
    on = {i for i, v in enumerate(get) if v}
    if scan and len(on) > 0.15 * whole:
        return None
    found = []
    while on:                                      # komşu hücreler (bir hücre boşlukla) tek kutu olur
        todo, comp = [on.pop()], []
        while todo:
            c = todo.pop()
            comp.append(c)
            x, y = c % W, c // W
            for yy in range(max(0, y - 2), min(H, y + 3)):
                for xx in range(max(0, x - 2), min(W, x + 3)):
                    q = yy * W + xx
                    if q in on:
                        on.remove(q)
                        todo.append(q)
        if sum(get[c] for c in comp) * CELL * CELL / 255 < 12:               # toz: 12 pikselden az
            continue
        xs, ys = [c % W for c in comp], [c // W for c in comp]
        found.append((ox + min(xs) * CELL, oy + min(ys) * CELL, ox + (max(xs) + 1) * CELL, oy + (max(ys) + 1) * CELL))
    if len(found) > MAX_BOXES:
        found = [(min(f[0] for f in found), min(f[1] for f in found), max(f[2] for f in found), max(f[3] for f in found))]
    return [(fitz.Rect(x0 * sx, y0 * sy, x1 * sx, y1 * sy) & pa.rect, fitz.Rect(x0 * kx, y0 * ky, x1 * kx, y1 * ky) & pb.rect)
            for x0, y0, x1, y1 in found]


def grouped(changes: List[Change]) -> List[List[Change]]:
    """Aynı değişikliğin tekrarları (her sayfadaki "Rev 02 → Rev 03") tek satırda toplanır."""
    out: "OrderedDict[object, List[Change]]" = OrderedDict()
    for i, c in enumerate(changes):
        text = c.kind in ("change", "add", "del") and len(c.old) + len(c.new) < 120
        out.setdefault((c.kind, c.old, c.new) if text else i, []).append(c)
    return list(out.values())


def summary(res: Result) -> str:
    n = Counter(c.kind for c in res.changes)
    names = dict(change="değişiklik", add="ekleme", visual="görsel fark", page_add="yeni sayfa", page_del="çıkarılan sayfa")
    names["del"] = "silme"
    return " · ".join(f"{n[k]} {names[k]}" for k in KINDS if n[k]) or "Fark bulunamadı"

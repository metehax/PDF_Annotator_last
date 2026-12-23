"""
deskflow.py
===========
Çalışma Alanı'ndaki kablolu otomasyonun motoru (arayüz: ui/flow.py + ui/desk.py).

Akış, adım kutuları (`StepSpec`) ve kablolardan (kaynak anahtarı → adım kimliği) oluşur. Çalıştırma her
"Klasöre kaydet" adımından GERİYE doğru yürür; belgeler tek tek açılıp zincirden geçer (bellek şişmez).

* Özgün dosyaya asla yazılmaz; çıktı her zaman yeni bir dosyadır.
* Bir adımı uygulanamayan belge (`DropItem`) çıktıya YAZILMAZ ve raporda görünür: sansürsüz bir dosyanın
  "işlenmiş" sanılması, hiç üretilmemesinden kötüdür.
* Kaynak anahtarı: "doc:<yol>", "grp:<kimlik>" ya da "node:<kimlik>".
* Klasördeki fotoğraflar da akışa girer: sayfası gerekene kadar PDF'e çevrilmez, "fotoğraf olarak kalsın" denirse
  dokunulmamış fotoğraf kopyalanır, yalnız döndürülen fotoğraf çekim bilgileri korunarak döndürülür.
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import threading
from collections import OrderedDict
from dataclasses import asdict, dataclass, field, fields
from typing import Callable, Dict, Iterator, List, Optional, Tuple

import pymupdf as fitz
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor

import batchredact as br
import docsec
import pii
from headfoot import HeadFootConfig, apply_header_footer
from models import Annotation, ImageAnnotation, RedactionAnnotation, WatermarkConfig


@dataclass(frozen=True)
class Kind:
    title: str
    icon: str
    color: str
    has_in: bool = True
    has_out: bool = True


KINDS: "OrderedDict[str, Kind]" = OrderedDict([
    ("folder", Kind("Klasörden al", "folder", "#6e737c", has_in=False)),
    ("redact", Kind("Aynı yeri sansürle", "redact", "#d05454")),
    ("kvkk", Kind("Kişisel verileri gizle", "privacy", "#d05454")),
    ("stamp", Kind("Damga bas", "stamp", "#d98a1f")),
    ("watermark", Kind("Filigran", "watermark", "#d98a1f")),
    ("headfoot", Kind("Sayfa no / üstbilgi", "headfoot", "#d98a1f")),
    ("rotate", Kind("Döndür", "rotate_cw", "#12877c")),
    ("compress", Kind("Sıkıştır", "compress", "#12877c")),
    ("merge", Kind("Birleştir", "merge", "#8f63d8")),
    ("save", Kind("Klasöre kaydet", "save", "#2fa866", has_out=False)),
])

POSITIONS = OrderedDict([("tr", "Sağ üst"), ("tl", "Sol üst"), ("c", "Orta"), ("br", "Sağ alt"), ("bl", "Sol alt")])
PHOTO_LEVELS = {"balanced": (2400, 85), "strong": (1600, 70)}      # fotoğraf sıkıştırma: uzun kenar px, JPEG kalitesi
FOLDER_WHAT = OrderedDict([("all", "PDF ve fotoğraflar"), ("pdf", "Yalnız PDF'ler"), ("img", "Yalnız fotoğraflar")])
FOLDER_MAX = 5000                          # tek klasörden alınacak en çok dosya; aşılırsa akış çalışmaz (sessizce kesilmez)

PAGES = OrderedDict([("first", "İlk sayfa"), ("last", "Son sayfa"), ("all", "Tüm sayfalar")])


# ---------------------------------------------------------------------------
# Ayarların saklanabilir (JSON) biçimi
# ---------------------------------------------------------------------------
def watermark_to_dict(cfg: WatermarkConfig) -> dict:
    d = {f.name: getattr(cfg, f.name) for f in fields(cfg)}
    d["color"] = cfg.color.name(QColor.NameFormat.HexArgb)
    d["image_bytes"] = base64.b64encode(cfg.image_bytes).decode() if cfg.image_bytes else None
    return d


def watermark_from_dict(d: dict) -> WatermarkConfig:
    d = dict(d)
    d["color"] = QColor(d["color"])
    d["image_bytes"] = base64.b64decode(d["image_bytes"]) if d.get("image_bytes") else None
    return WatermarkConfig(**d)


def headfoot_to_dict(cfg: HeadFootConfig) -> dict:
    return asdict(cfg)


def headfoot_from_dict(d: dict) -> HeadFootConfig:
    return HeadFootConfig(**{**d, "color": tuple(d["color"])})


def marks_to_list(marks: List[br.Mark]) -> list:
    return [dict(page=m.page, ann=m.ann.to_dict(), size=list(m.size), had_text=m.had_text, cut=m.cut) for m in marks]


def marks_from_list(lst: list) -> List[br.Mark]:
    return [br.Mark(m["page"], Annotation.from_dict(m["ann"]), tuple(m["size"]), m["had_text"], m["cut"]) for m in lst]


def _natural(name: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def folder_files(folder: str, what: str = "pdf", skip=()) -> List[str]:
    """Klasördeki (alt klasörler dahil) PDF/fotoğraf yolları. Yedekler ve `skip` klasörleri (akışın çıktısı) atlanır."""
    from pdf_engine import is_image_path
    from ui.gallery import BACKUP_DIR
    skip = {os.path.normcase(os.path.abspath(s)) for s in skip if s}
    out: List[str] = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted((d for d in dirs if d != BACKUP_DIR
                          and os.path.normcase(os.path.abspath(os.path.join(root, d))) not in skip), key=_natural)
        for f in sorted(files, key=_natural):
            if (what != "img" and f.lower().endswith(".pdf")) or (what != "pdf" and is_image_path(f)):
                out.append(os.path.join(root, f))
                if len(out) >= FOLDER_MAX:
                    return out
    return out


def turn_of(p: dict, path: str) -> int:
    """Döndürme adımının bu dosyaya uygulayacağı açı ("only": yalnız seçilen dosyalar)."""
    return p["only"].get(path, 0) if "only" in p else p.get("angle", 0)


def is_ready(kind: str, p: dict) -> bool:
    """Adım çalıştırılabilecek kadar ayarlı mı?"""
    return bool({"folder": p.get("folder"), "redact": p.get("marks"), "kvkk": p.get("kinds"), "stamp": p.get("key"),
                 "watermark": p.get("cfg"), "headfoot": p.get("cfg"), "rotate": p["only"] if "only" in p else p.get("angle"),
                 "compress": p.get("level"), "merge": p.get("name"), "save": p.get("folder")}.get(kind))


def summary(kind: str, p: dict) -> str:
    """Kutunun altında görünen tek satırlık özet."""
    if not is_ready(kind, p):
        return "Çift tıklayıp ayarlayın"
    if kind == "folder":
        return p["folder"]
    if kind == "redact":
        return f"{p.get('source', '')} · {len(p['marks'])} kutu" + (" · tüm sayfalar" if p.get("scope") == "all" else "")
    if kind == "kvkk":
        return ", ".join(pii.CATEGORIES[k] for k in p["kinds"] if k in pii.CATEGORIES)
    if kind == "stamp":
        return f"{p.get('text', '')} · {POSITIONS.get(p.get('pos'), '')} · {PAGES.get(p.get('pages'), '')}"
    if kind == "watermark":
        return p["cfg"]["text"] if p["cfg"].get("mode") == "text" else "Resim"
    if kind == "headfoot":
        return "  ".join(t for t in p["cfg"]["header"] + p["cfg"]["footer"] if t)
    if kind == "rotate" and "only" in p:
        return f"Seçilen {len(p['only'])} dosya"
    if kind == "rotate":
        return {90: "Sağa 90°", 180: "180°", 270: "Sola 90°"}[p["angle"]]
    if kind == "compress":
        return docsec.COMPRESS_LEVELS[p["level"]]["title"]
    if kind == "merge":
        return p["name"]
    return p["folder"] + (f"  (ad{p['suffix']})" if p.get("suffix") else "")


# ---------------------------------------------------------------------------
# Çalıştırma
# ---------------------------------------------------------------------------
class DropItem(Exception):
    """Belge bu adımdan geçemedi; çıktıya yazılmaz."""


class _Stopped(Exception):
    pass


@dataclass
class Source:
    """Akışa giren belge: açık oturumun anlık durumu ya da diskteki dosya."""
    title: str
    path: str
    pdf: object = None                     # açık belge: PDFDocument
    annotations: dict = field(default_factory=dict)
    security: object = None
    rot: int = 0                           # klasör kartında verilen döndürme

    @property
    def photo(self) -> bool:
        from pdf_engine import is_image_path
        return self.pdf.is_image if self.pdf is not None else is_image_path(self.path)


@dataclass
class StepSpec:
    kind: str
    params: dict
    inputs: List[str] = field(default_factory=list)          # kaynak anahtarları, tuvaldeki sırayla


class Item:
    """Zincirden geçen belge. Diskteki fotoğrafın sayfası ancak bir adım isteyince üretilir (`doc`)."""

    def __init__(self, title, doc=None, security=None, level=None, issues=None, burned=None, path="", photo=""):
        self.title, self._doc, self.security = title, doc, security
        self.level: Optional[str] = level                  # sıkıştırma, yazarken uygulanır
        self.issues: List[str] = issues if issues is not None else []
        self.burned: dict = burned or {}                   # belgeye işlenmiş kendi işaretleri
        self.photo = photo                                 # fotoğraf dosyası ("" ise PDF)
        self.zoom = 1.0                                    # sayfa pt -> fotoğrafın özgün pikseli
        self.turn = 0                                      # fotoğrafa verilen toplam döndürme
        self.touched = doc is not None                     # döndürme dışında değişti: sayfadan yeniden üretilir
        self.parts = [(path, 0, None)]                     # (dosya, ilk sayfa, sayfa sayısı): birleşince izlenir

    @property
    def doc(self) -> "fitz.Document":
        if self._doc is None:
            from pdf_engine import image_to_pdf_document
            self._doc, self.zoom = image_to_pdf_document(self.photo)
            self._turn_pages(self.turn, 0, None)
        return self._doc

    def _turn_pages(self, angle, first, count):
        if angle % 360:
            for i in range(first, self._doc.page_count if count is None else first + count):
                self._doc[i].set_rotation((self._doc[i].rotation + angle) % 360)

    def rotate(self, angle_of: Callable[[str], int]):
        for path, first, count in self.parts:
            a = angle_of(path)
            self.turn = (self.turn + a) % 360
            if self._doc is not None:
                self._turn_pages(a, first, count)

    def close(self):
        if self._doc is not None:
            self._doc.close()


class _View:
    """batchredact.plan'ın beklediği PDFDocument arayüzünün küçük bir bölümü."""

    def __init__(self, doc):
        self.doc = doc
        self.lock = threading.RLock()

    @property
    def page_count(self):
        return self.doc.page_count

    def page_size(self, i):
        r = self.doc[i].rect
        return r.width, r.height


def _page_list(s) -> str:
    s = sorted(s)
    return ", ".join(str(x + 1) for x in s[:8]) + ("…" if len(s) > 8 else "") + ". sayfa"


class Runner:
    """env: font_ctx, ocr (tessdata, dil) | None. Arka plan iş parçacığında çalışır."""

    def __init__(self, steps: Dict[str, StepSpec], sources: Dict[str, List[Source]], font_ctx=None, ocr=None):
        self.steps, self.sources = steps, sources
        self.font_ctx, self.ocr = font_ctx, ocr
        self.results: List[Tuple[str, br.Result]] = []       # (kaydet adımının kimliği, sonuç)
        self._dropped: List[br.Result] = []
        self._bates: Dict[str, int] = {}
        self._done = 0

    # -- plan bilgisi ----------------------------------------------------------
    def upstream(self, nid: str) -> List[str]:
        """Adımın kendisi ve ondan önceki tüm adımların kimlikleri."""
        seen, todo = [], [nid]
        while todo:
            n = todo.pop()
            if n in seen or n not in self.steps:
                continue
            seen.append(n)
            todo += [k[5:] for k in self.steps[n].inputs if k.startswith("node:")]
        return seen

    def count(self, nid: str) -> int:
        """Bu adıma ulaşan yol sayısınca kaynak belge (ilerleme çubuğu için)."""
        n = len(self._direct(self.steps[nid]))
        if f"node:{nid}" in self.sources:
            n += len(self.sources[f"node:{nid}"])
        return n + sum(self.count(k[5:]) for k in self.steps[nid].inputs if k.startswith("node:") and k[5:] in self.steps)

    def _direct(self, step: StepSpec) -> List[Source]:
        """Adıma doğrudan bağlı belgeler; hem kendisi hem grubu bağlıysa bir kez sayılır."""
        out, seen = [], set()
        for k in step.inputs:
            for s in ([] if k.startswith("node:") else self.sources.get(k, [])):
                if s.path not in seen:
                    seen.add(s.path)
                    out.append(s)
        return out

    # -- yürütme ------------------------------------------------------------------
    def run(self, progress: Callable[[int, int], None], cancelled: Callable[[], bool]):
        self._progress, self._cancelled = progress, cancelled
        saves = [n for n, s in self.steps.items() if s.kind == "save"]
        self.total = sum(self.count(n) for n in saves)
        self.stopped = False
        for nid in saves:
            self._dropped = []
            self._bates = {}
            p = self.steps[nid].params
            try:
                for it in self._inputs(nid):
                    self.results.append((nid, self._write(it, p["folder"], p.get("suffix", ""), p.get("images") == "same")))
            except _Stopped:
                self.stopped = True
            self.results += [(nid, r) for r in self._dropped]
            if self.stopped:
                break
        progress(self.total, self.total)
        return self

    def _open(self, s: Source) -> Optional[Item]:
        if self._cancelled():
            raise _Stopped()
        self._progress(self._done, self.total)
        self._done += 1
        try:
            if s.pdf is not None:
                it = Item(s.title, s.pdf._annotated_copy(s.annotations, self.font_ctx, real=True), s.security, path=s.path,
                          burned={} if s.rot else s.annotations, photo=s.path if s.pdf.is_image else "")
                it.zoom = s.pdf.native_zoom
            elif s.photo:
                it = Item(s.title, path=s.path, photo=s.path)
            else:
                doc = fitz.open(s.path)
                if doc.needs_pass:
                    doc.close()
                    raise DropItem("parola korumalı, önce açıp parolasını girin")
                if not doc.is_pdf or not doc.page_count:
                    doc.close()
                    raise DropItem("geçerli bir PDF değil")
                it = Item(s.title, doc, s.security, path=s.path)
            it.rotate(lambda _p: s.rot)
            return it
        except Exception as ex:
            self._dropped.append(br.Result(s.title, error=str(ex) or "açılamadı"))
            return None

    def _inputs(self, nid: str) -> Iterator[Item]:
        step, seen = self.steps[nid], set()
        for k in step.inputs:
            if k.startswith("node:"):
                if k[5:] in self.steps:
                    yield from self._outputs(k[5:])
                continue
            for s in self.sources.get(k, []):
                if s.path in seen:
                    continue
                seen.add(s.path)
                it = self._open(s)
                if it is not None:
                    yield it

    def _outputs(self, nid: str) -> Iterator[Item]:
        step = self.steps[nid]
        if step.kind == "folder":
            for s in self.sources.get(f"node:{nid}", []):
                it = self._open(s)
                if it is not None:
                    yield it
            return
        if step.kind == "merge":
            yield from self._merge(nid)
            return
        fn = getattr(self, "_do_" + step.kind)
        for it in self._inputs(nid):
            try:
                fn(it, step.params, nid)
            except _Stopped:
                it.close()
                raise
            except Exception as ex:
                it.close()
                self._dropped.append(br.Result(it.title, error=f"{KINDS[step.kind].title}: {ex}"))
                continue
            it.touched |= step.kind not in ("rotate", "compress")
            yield it

    def _merge(self, nid: str) -> Iterator[Item]:
        before = len(self._dropped)
        out, issues, level, locked, n, parts = fitz.open(), [], None, 0, 0, []
        try:
            for it in self._inputs(nid):
                try:
                    at = out.page_count
                    out.insert_pdf(it.doc)
                    parts += [(p, at + a, it.doc.page_count if c is None else c) for p, a, c in it.parts]
                    n += 1
                    level = level or it.level
                    locked += bool(it.security is not None and it.security.active)
                    issues += [f"{it.title}: {i}" for i in it.issues]
                except Exception as ex:
                    self._dropped.append(br.Result(it.title, error=f"Birleştir: {ex}"))
                finally:
                    it.close()
        except _Stopped:                                       # yarım birleştirme yazılmaz
            out.close()
            raise
        missing = len(self._dropped) - before
        if missing:
            issues.insert(0, f"{missing} belge eklenemedi, birleşik dosyada YOK")
        if locked:
            issues.append(f"{locked} belge parolalıydı, birleşik dosyada parola yok")
        if n:
            it = Item(self.steps[nid].params["name"], out, None, level, issues)
            it.parts = parts
            yield it
        else:
            out.close()

    def _write(self, it: Item, folder: str, suffix: str, keep_photo: bool = False) -> br.Result:
        res = br.Result(it.title, 1, it.issues)
        out = ""
        try:
            plain = it.photo and not it.touched and not PHOTO_LEVELS.get(it.level)
            if keep_photo and it.photo and (plain or it.doc.page_count == 1):
                ext = os.path.splitext(it.photo)[1].lower()
                out = _free_name(folder, it.title, suffix, ext if plain or ext == ".png" else ".jpg")
                (self._copy_photo if plain else self._draw_photo)(it, out)
                res.out = out
                return res
            out = _free_name(folder, it.title, suffix)
            kw = docsec.apply_compression(it.doc, it.level)
            kw.update(docsec.save_kwargs(it.security))
            it.doc.save(out, **kw)
            res.out = out
        except Exception as ex:
            res.error, res.count = str(ex) or "yazılamadı", 0
            if out and os.path.exists(out):                    # yarım çıktı kalmasın
                try:
                    os.remove(out)
                except OSError:
                    res.error += f" (yarım dosya silinemedi: {out})"
        finally:
            it.close()
        return res

    @staticmethod
    def _copy_photo(it: Item, out: str):
        from ui.gallery import apply_rotation_in_place
        shutil.copy2(it.photo, out)
        if it.turn:
            apply_rotation_in_place(out, it.turn, False)       # çekim tarihi, renk profili ve biçim korunur

    @staticmethod
    def _draw_photo(it: Item, out: str):
        side, quality = PHOTO_LEVELS.get(it.level, (0, 95))
        page = it.doc[0]
        z = it.zoom
        if side:
            z = min(z, side / max(page.rect.width, page.rect.height))
        page.get_pixmap(matrix=fitz.Matrix(z, z), alpha=False).pil_save(
            out, **({} if out.lower().endswith(".png") else dict(quality=quality)))

    # -- adımlar --------------------------------------------------------------------
    def _burn(self, it: Item, placed):
        from pdf_engine import burn_annotations
        pages: Dict[int, list] = {}
        for p, a in placed:
            pages.setdefault(p, []).append(a)
        burn_annotations(it.doc, pages, self.font_ctx)

    def _do_redact(self, it: Item, p: dict, _nid):
        marks = marks_from_list(p["marks"])
        scope = p.get("scope", "same")
        if not br.target_pages(marks, it.doc.page_count, scope):
            raise DropItem("sansürün uygulanacağı sayfa yok")
        placed, issues = br.plan(marks, _View(it.doc), None, scope, it.burned)
        self._burn(it, placed)
        it.issues += issues

    def _do_kvkk(self, it: Item, p: dict, _nid):
        env = self.ocr if p.get("ocr") else None
        placed, blind, read = [], set(), set()
        for i, page in enumerate(it.doc):
            if self._cancelled():
                raise _Stopped()
            words = pii.page_words(page)
            if not words and env:
                words = pii.page_words(page, env)
                if words:
                    read.add(i)
            if not words and (page.get_images() or page.get_drawings()):
                blind.add(i)
            for h in pii.find_in_words(words, p["kinds"]):
                x0, y0, x1, y1 = h.rect
                placed.append((i, RedactionAnnotation(QRectF(x0 - 1.5, y0 - 1, x1 - x0 + 3, y1 - y0 + 2), QColor("black"))))
        if len(blind) == it.doc.page_count:
            raise DropItem("taranmış belge, yazısı okunamadı"
                           + ("" if env else " (adımın ayarından OCR'ı açın)"))
        self._burn(it, placed)
        if blind:
            it.issues.append(f"{_page_list(blind)}: yazısı okunamadı, kişisel veri aranamadı")
        if read:                                               # OCR rakam düşürebilir: numara sessizce kaçar
            it.issues.append(f"{_page_list(read)}: OCR ile okundu, gözden kaçan veri olabilir, gözle kontrol edin")
        if not placed:
            it.issues.append("kişisel veri bulunamadı")

    def _do_stamp(self, it: Item, p: dict, _nid):
        n = it.doc.page_count
        pages = {"first": [0], "last": [n - 1]}.get(p.get("pages"), range(n))
        placed = []
        for i in pages:
            r = it.doc[i].rect
            w, h = p["_size"]
            k = min(1.0, r.width * 0.9 / w, r.height * 0.9 / h)
            w, h, m = w * k, h * k, min(24.0, r.width * 0.04)
            pos = p.get("pos", "tr")
            x = (r.width - w) / 2 if pos == "c" else (m if pos.endswith("l") else r.width - w - m)
            y = (r.height - h) / 2 if pos == "c" else (m if pos.startswith("t") else r.height - h - m)
            placed.append((i, ImageAnnotation(QRectF(x, y, w, h), p["_png"], 1.0, True, source_path="stamp:")))
        self._burn(it, placed)

    def _do_watermark(self, it: Item, p: dict, _nid):
        from pdf_engine import apply_watermark_to_pages
        cfg = watermark_from_dict(p["cfg"])
        apply_watermark_to_pages(it.doc, cfg, self.font_ctx, cfg.pages_for(it.doc.page_count, 0))

    def _do_headfoot(self, it: Item, p: dict, nid):
        cfg = headfoot_from_dict(p["cfg"])
        cfg.bates_start += self._bates.get(nid, 0)             # Bates dosyadan dosyaya sürer
        self._bates[nid] = self._bates.get(nid, 0) + len(cfg.pages(it.doc.page_count))
        apply_header_footer(it.doc, cfg, self.font_ctx, it.title)

    def _do_rotate(self, it: Item, p: dict, _nid):
        it.rotate(lambda path: turn_of(p, path))

    def _do_compress(self, it: Item, p: dict, _nid):
        it.level = p["level"]


def _free_name(folder: str, title: str, suffix: str, ext: str = ".pdf") -> str:
    base = title[:-4] if title.lower().endswith(".pdf") else os.path.splitext(title)[0]
    base = "".join("_" if c in '<>:"/\\|?*' else c for c in base).strip() or "belge"
    out, k = os.path.join(folder, f"{base}{suffix}{ext}"), 2
    while os.path.exists(out):
        out = os.path.join(folder, f"{base}{suffix}_{k}{ext}")
        k += 1
    return out


def within(path: str, folder: str) -> bool:
    a, b = (os.path.normcase(os.path.abspath(x)) for x in (path, folder))
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def check(steps: Dict[str, StepSpec], sources: Dict[str, List[Source]]) -> Optional[Tuple[str, str]]:
    """Çalıştırmaya engel ilk sorun: (adım kimliği, açıklama)."""
    run = Runner(steps, sources)
    saves = [n for n, s in steps.items() if s.kind == "save"]
    if not saves:
        return "", "Akışın sonuna bir 'Klasöre kaydet' adımı ekleyin."
    for sid in saves:
        for nid in run.upstream(sid):
            st = steps[nid]
            title = KINDS[st.kind].title
            if not is_ready(st.kind, st.params):
                return nid, f"'{title}' adımı ayarlanmamış. Çift tıklayıp ayarlayın."
            if KINDS[st.kind].has_in and not st.inputs:
                return nid, f"'{title}' adımının girişine bir belge, grup ya da adım bağlayın."
            if st.kind == "rotate" and "only" in st.params:
                here = {s.path for n in run.upstream(nid) for k in steps[n].inputs + [f"node:{n}"] for s in sources.get(k, [])}
                if not here & set(st.params["only"]):
                    return nid, "Döndürmek için seçtiğiniz dosyalar bu adıma ulaşmıyor. Adımı açıp yeniden seçin."
            if st.kind == "folder":
                if len(sources.get(f"node:{nid}", [])) >= FOLDER_MAX:
                    return nid, f"Klasörde {FOLDER_MAX}'den fazla dosya var. Daha küçük bir klasör seçin."
                if not os.path.isdir(st.params["folder"]):
                    return nid, f"Klasör bulunamadı: {st.params['folder']}"
                if within(st.params["folder"], steps[sid].params.get("folder") or "?"):
                    return sid, "Çıktı klasörü, kaynak klasörün kendisi ya da üst klasörü olamaz. Başka bir klasör seçin."
        if not os.path.isdir(steps[sid].params["folder"]):
            return sid, f"Kayıt klasörü bulunamadı: {steps[sid].params['folder']}"
        if not run.count(sid):
            return sid, "Bu adıma ulaşan belge yok (klasör ya da grup boş olabilir)."
    return None

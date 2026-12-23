"""
batchredact.py
==============
Bir belgedeki sansürü (ya da seçili işaretleri) BAŞKA PDF'lerde aynı yere uygulama motoru.

* Konum, sayfa boyutuna oranlanır (`placed_copy`); aynı yerde aynı işaret varsa yeniden eklenmez.
* `plan` her hedef için yerleşimleri ve elle bakılması gereken yerleri (eksik sayfa, farklı boyut,
  kutunun altında yazı yok, kutu bir kelimeyi kesiyor) çıkarır; hiçbir şeyi değiştirmez.
* `export_copies` hedefleri açmadan, sansürlü KOPYALARINI klasöre yazar (özgün dosyaya dokunmaz).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

import pymupdf as fitz
from PySide6.QtCore import QRectF

from models import Annotation, BlurAnnotation, RedactionAnnotation

Size = Tuple[float, float]
EDGE = 1.5                 # kelime kutudan bu kadar (pt) taşarsa "kesiliyor" sayılır


@dataclass
class Mark:
    page: int
    ann: Annotation
    size: Size             # kaynak sayfanın görünen boyutu
    had_text: bool         # kaynakta kutunun altında yazı var mıydı
    cut: bool              # kaynakta da kutu bir kelimeyi kesiyor muydu


@dataclass
class Target:
    """Hedef: açık belge (`session`) ya da henüz açılmamış dosya (`path`)."""
    path: str
    title: str
    session: object = None


@dataclass
class Result:
    title: str
    count: int = 0
    issues: List[str] = field(default_factory=list)
    error: str = ""
    out: str = ""


def is_redaction(ann) -> bool:
    return isinstance(ann, BlurAnnotation) or (isinstance(ann, RedactionAnnotation) and not ann.quiet)


def _text_under(page, rect: QRectF) -> Tuple[bool, bool]:
    """(kutunun altında yazı var mı, kutu bir kelimeyi kesiyor mu) — görünen koordinatlarla."""
    from pii import page_words
    box = fitz.Rect(rect.left(), rect.top(), rect.right(), rect.bottom())
    has = cut = False
    for w in page_words(page):
        r = fitz.Rect(w[:4])
        common = r & box
        # satır aralığı kutuları birbirine değebilir: yükseklikçe en az üçte biri içeride olmalı
        if common.is_empty or common.width < 1 or common.height < r.height * 0.33:
            continue
        has = True
        if r.x0 < box.x0 - EDGE or r.x1 > box.x1 + EDGE:
            cut = True
    return has, cut


def make_marks(session, pairs) -> List[Mark]:
    """pairs: (sayfa, işaret) çiftleri."""
    out = []
    for page, ann in pairs:
        has = cut = False
        if is_redaction(ann):
            with session.pdf.lock:
                has, cut = _text_under(session.pdf.doc[page], ann.get_rect())
        out.append(Mark(page, ann, session.pdf.page_size(page), has, cut))
    return out


def redactions_of(session) -> List[Tuple[int, Annotation]]:
    return [(p, a) for p in sorted(session.annotations) for a in session.annotations[p] if is_redaction(a)]


def placed_copy(ann: Annotation, src: Size, dst: Size) -> Annotation:
    """İşaretin, hedef sayfa boyutuna oranlanmış kopyası."""
    c = Annotation.from_dict(ann.to_dict())
    r = c.get_rect()
    if r is not None and (abs(dst[0] - src[0]) > 1 or abs(dst[1] - src[1]) > 1):
        kx, ky = dst[0] / src[0], dst[1] / src[1]
        c.set_rect(QRectF(r.x() * kx, r.y() * ky, r.width() * kx, r.height() * ky))
    return c


def _same(a: Annotation, b: Annotation) -> bool:
    if type(a) is not type(b):
        return False
    x, y = a.get_rect(), b.get_rect()
    if x is None or y is None:
        return False
    if not is_redaction(a):
        return a.to_dict() == b.to_dict()
    return all(abs(p - q) < 0.75 for p, q in zip(x.getRect(), y.getRect()))


def target_pages(marks: List[Mark], page_count: int, scope: str) -> List[Tuple[int, Mark]]:
    """scope: "same" (aynı sayfa numarası) | "all" (hedefin her sayfası)."""
    if scope == "all":
        return [(p, m) for p in range(page_count) for m in marks]
    return [(m.page, m) for m in marks if m.page < page_count]


def plan(marks: List[Mark], pdf, existing: Optional[Dict[int, list]] = None, scope: str = "same",
         burned: Optional[Dict[int, list]] = None) -> Tuple[List[Tuple[int, Annotation]], List[str]]:
    """Hedefe eklenecek (sayfa, işaret) listesi ve elle bakılması gereken yerler."""
    existing, burned = existing or {}, burned or {}      # burned: belgeye çoktan işlenmiş olanlar (denetlenmez)
    n = pdf.page_count
    placed: List[Tuple[int, Annotation]] = []
    issues: List[str] = []
    if scope != "all":
        for p in sorted({m.page for m in marks if m.page >= n}):
            issues.append(f"{p + 1}. sayfa yok, atlandı")
    resized, turned, no_text, cut = set(), set(), set(), set()
    for p, m in target_pages(marks, n, scope):
        size = pdf.page_size(p)
        c = placed_copy(m.ann, m.size, size)
        if any(_same(c, a) for a in burned.get(p, [])):
            continue
        if (size[0] > size[1]) != (m.size[0] > m.size[1]):
            turned.add(p)
        elif abs(size[0] - m.size[0]) > 1 or abs(size[1] - m.size[1]) > 1:
            resized.add(p)
        if is_redaction(c):
            with pdf.lock:
                has, is_cut = _text_under(pdf.doc[p], c.get_rect())
            if m.had_text and not has:
                no_text.add(p)
            if is_cut and not m.cut:
                cut.add(p)
        if any(_same(c, a) for a in existing.get(p, [])) or any(q == p and _same(c, a) for q, a in placed):
            continue
        placed.append((p, c))

    def pages(s):
        s = sorted(s)
        return ", ".join(str(x + 1) for x in s[:8]) + ("…" if len(s) > 8 else "") + ". sayfa"
    if cut:
        issues.append(f"{pages(cut)}: kutu bir kelimeyi kesiyor, dışında yazı kalabilir")
    if no_text:
        issues.append(f"{pages(no_text)}: kutunun altında yazı yok, bilgi başka yerde olabilir")
    if turned:
        issues.append(f"{pages(turned)}: sayfa yönü farklı")
    if resized:
        issues.append(f"{pages(resized)}: sayfa boyutu farklı, konum oranlandı")
    return placed, issues


def _free_name(folder: str, title: str) -> str:
    base = os.path.splitext(title)[0]
    out = os.path.join(folder, f"{base}_sansurlu.pdf")
    k = 2
    while os.path.exists(out):
        out = os.path.join(folder, f"{base}_sansurlu{k}.pdf")
        k += 1
    return out


def export_copies(targets: List[Target], marks: List[Mark], scope: str, folder: str, font_ctx,
                  progress: Callable[[int, int], None], cancelled: Callable[[], bool]) -> List[Result]:
    """Arka planda çalışır. Uygulanacak yeri olmayan dosya için kopya YAZILMAZ (sansürsüz kopya yanıltır)."""
    from pdf_engine import PasswordRequired, PDFDocument
    results = []
    for i, t in enumerate(targets):
        if cancelled():
            break
        progress(i, len(targets))
        res = Result(t.title)
        results.append(res)
        pdf, out = None, ""
        try:
            s = t.session
            pdf = s.pdf if s is not None else PDFDocument(t.path, None)
            before = {p: list(a) for p, a in s.annotations.items()} if s is not None else {}
            placed, res.issues = plan(marks, pdf, before, scope)
            covered = len(target_pages(marks, pdf.page_count, scope))
            if not covered:
                res.error = "uygulanacak sayfa yok, kopya yazılmadı"
                continue
            for p, a in placed:
                before.setdefault(p, []).append(a)
            out = _free_name(folder, t.title)
            pdf.export_pdf(out, before, font_ctx, security=getattr(s, "security", None))
            res.count, res.out = covered, out
        except PasswordRequired:
            res.error = "parola korumalı, önce açıp parolasını girin"
        except Exception as ex:
            res.error = str(ex)
            if out and os.path.exists(out):              # yarım kalan çıktı "sansürlü" sanılmasın
                try:
                    os.remove(out)
                except OSError:
                    res.error += f" (yarım dosya silinemedi: {out})"
        finally:
            if pdf is not None and t.session is None:
                pdf.close()
    progress(len(targets), len(targets))
    return results


def report_html(results: List[Result], intro: str, count_title: str = "Sansür") -> str:
    from html import escape
    rows = []
    # önce sorunlular
    for r in sorted(results, key=lambda r: (not r.error, not r.issues)):
        note = escape(r.error) if r.error else "<br>".join(escape(i) for i in r.issues) or "sorun yok"
        state = "YAZILMADI" if r.error else ("Kontrol edin" if r.issues else "Tamam")
        rows.append(f"<tr><td><b>{escape(r.title)}</b></td><td>{state}</td><td>{r.count}</td><td>{note}</td></tr>")
    return (f"<p>{escape(intro)}</p><table cellspacing='0' cellpadding='6'>"
            f"<tr><td><b>Dosya</b></td><td><b>Durum</b></td><td><b>{count_title}</b></td><td><b>Açıklama</b></td></tr>"
            + "".join(rows) + "</table>")

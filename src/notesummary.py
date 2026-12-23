"""
notesummary.py
==============
Belgedeki vurgu, altı/üstü çizili, not ve açıklamaları sayfa sırasıyla toplar; Word, Markdown, HTML, PDF ya da düz metin
olarak yazar (arayüzsüz).
"""

from __future__ import annotations

import html
import os
from dataclasses import dataclass, field
from typing import Callable, Dict, List

import textsel
from models import HighlightAnnotation, InkAnnotation, LineAnnotation, MARK_STYLES, NoteAnnotation, ShapeAnnotation

COLOR_NAMES = [("Sarı", "#ffe94d"), ("Yeşil", "#7fdc6a"), ("Mavi", "#6db8f2"), ("Pembe", "#ff9ccb"), ("Turuncu", "#ffb255"),
               ("Mor", "#a985e8"), ("Kırmızı", "#e63946"), ("Siyah", "#1b1b1b"), ("Gri", "#8a9099"), ("Beyaz", "#ffffff")]
KINDS = {**MARK_STYLES, "note": "Not", "mark": "Açıklamalı çizim"}


@dataclass
class Item:
    page: int
    kind: str                     # KINDS anahtarı
    y: float
    color: str = "#ffe94d"
    text: str = ""                # işaretin altındaki yazı
    comment: str = ""
    author: str = ""
    created: str = ""
    done: bool = False
    replies: List[dict] = field(default_factory=list)

    @property
    def color_name(self) -> str:
        return color_name(self.color)


def color_name(hex_color: str) -> str:
    """En yakın renk adı (renk çemberindeki yere, griler parlaklığa göre)."""
    from PySide6.QtGui import QColor
    c = QColor(hex_color)
    if c.hsvSaturation() < 28:
        v = c.value()
        return "Beyaz" if v > 235 else "Gri" if v > 70 else "Siyah"
    if c.value() < 45:
        return "Siyah"

    def gap(other):
        d = abs(c.hsvHue() - QColor(other).hsvHue())
        return min(d, 360 - d)
    return min((x for x in COLOR_NAMES if QColor(x[1]).hsvSaturation() >= 28), key=lambda x: (gap(x[1]), x[0] != "Pembe"))[0]


def collect(annotations: Dict[int, list], words: Callable[[int], list]) -> List[Item]:
    """`words(sayfa)`: görünen koordinatta kelimeler (`PDFDocument.words`)."""
    out: List[Item] = []
    for page in sorted(annotations):
        here = []
        for a in annotations[page]:
            if isinstance(a, NoteAnnotation):
                here.append(Item(page, "note", a.y, a.color.name(), "", a.text, a.author, a.created, a.done, list(a.replies)))
            elif isinstance(a, HighlightAnnotation):
                text = textsel.joined(textsel.words_under(words(page), a.rects))
                here.append(Item(page, a.style, a.rect.top(), a.color.name(), text, a.comment, a.author))
            elif a.comment and isinstance(a, (InkAnnotation, LineAnnotation, ShapeAnnotation)):
                r = a.get_rect()
                y = r.top() if r is not None else min((p[1] for p in getattr(a, "points", [])), default=getattr(a, "p1", (0, 0))[1])
                c = getattr(a, "color", None) or getattr(a, "outline", None) or getattr(a, "fill", None)
                here.append(Item(page, "mark", y, c.name() if c is not None else "#1b1b1b", "", a.comment, a.author))
        out += sorted(here, key=lambda i: i.y)
    return out


def _date(s: str) -> str:
    return f"{s[8:10]}.{s[5:7]}.{s[:4]}" if len(s) >= 10 and s[4] == "-" else s


def _who(it: Item) -> str:
    return " · ".join(x for x in (it.author, _date(it.created), "çözüldü" if it.done else "") if x)


def _md(s: str) -> str:
    return "".join("\\" + c if c in "\\`*_[]<>#|" else c for c in s)


def to_markdown(items: List[Item], title: str) -> str:
    out, page = [f"# {_md(title)}", ""], None
    for it in items:
        if it.page != page:
            page = it.page
            out += [f"## Sayfa {page + 1}", ""]
        if it.text:
            body = _md(it.text)
            out += [f"> {'~~' + body + '~~' if it.kind == 'strike' else body}", ""]
        elif it.kind in MARK_STYLES:
            out += [f"> _({KINDS[it.kind].lower()}: altında okunabilir yazı yok)_", ""]
        if it.comment:
            who = _who(it)
            out += [f"**{KINDS[it.kind]}{' (' + _md(who) + ')' if who else ''}:** " + _md(it.comment).replace("\n", "  \n"), ""]
        for r in it.replies:
            out += [f"- {_md(r.get('author', ''))}: {_md(r.get('text', ''))}"]
        if it.replies:
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def to_text(items: List[Item], title: str) -> str:
    out, page = [title, ""], None
    for it in items:
        if it.page != page:
            page = it.page
            out += [f"Sayfa {page + 1}", "-" * 20]
        out.append(f"[{KINDS[it.kind]}] " + (it.text or ("(altında okunabilir yazı yok)" if it.kind in MARK_STYLES else "")))
        if it.comment:
            who = _who(it)
            out.append(f"    {who + ': ' if who else ''}{it.comment}")
        out += [f"    > {r.get('author', '')}: {r.get('text', '')}" for r in it.replies]
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def to_html(items: List[Item], title: str, links: bool = False, muted: str = "#666666",
            link: str = "#0b5d57") -> str:
    """links: sayfa başlıkları `sayfa:<n>` bağlantısı olur (pencerede tıklanınca gidilir)."""
    e = lambda s: html.escape(s).replace("\n", "<br>")  # noqa: E731
    out, page = [f"<h2>{e(title)}</h2>"], None
    for it in items:
        if it.page != page:
            page = it.page
            head = f"Sayfa {page + 1}"
            out.append(f"<h3><a href='sayfa:{page}' style='color:{link};text-decoration:none'>{head}</a></h3>" if links else f"<h3>{head}</h3>")
        parts = []
        if it.text or it.kind in MARK_STYLES:
            body = e(it.text) if it.text else f"<i>({KINDS[it.kind].lower()}: altında okunabilir yazı yok)</i>"
            style = {"highlight": f"background-color:{it.color};color:#1b1b1b", "underline": "text-decoration:underline",
                     "strike": "text-decoration:line-through"}[it.kind]
            parts.append(f"<span style='{style}'>{body}</span>")
        if it.comment:
            who = _who(it)
            parts.append((f"<span style='color:{muted}'>{e(who)}:</span> " if who else "") + e(it.comment))
        parts += [f"&nbsp;&nbsp;↳ <span style='color:{muted}'>{e(r.get('author', ''))}:</span> {e(r.get('text', ''))}" for r in it.replies]
        out.append("<p>" + "<br>".join(parts) + "</p>")
    return "\n".join(out)


def to_docx(items: List[Item], title: str, path: str) -> None:
    import docx
    from docx.enum.text import WD_COLOR_INDEX as W
    near = {"Sarı": W.YELLOW, "Yeşil": W.BRIGHT_GREEN, "Mavi": W.TURQUOISE, "Pembe": W.PINK, "Turuncu": W.YELLOW, "Mor": W.PINK,
            "Kırmızı": W.RED, "Gri": W.GRAY_25}
    d = docx.Document()
    d.core_properties.title, d.core_properties.author = title, ""
    d.add_heading(title, 1)
    page = None
    for it in items:
        if it.page != page:
            page = it.page
            d.add_heading(f"Sayfa {page + 1}", 2)
        if it.text or it.kind in MARK_STYLES:
            run = d.add_paragraph().add_run(it.text or f"({KINDS[it.kind].lower()}: altında okunabilir yazı yok)")
            if not it.text:
                run.italic = True
            elif it.kind == "highlight":
                run.font.highlight_color = near.get(it.color_name, W.YELLOW)
            elif it.kind == "underline":
                run.underline = True
            else:
                run.font.strike = True
        if it.comment:
            p = d.add_paragraph()
            who = _who(it)
            if who:
                p.add_run(who + ": ").bold = True
            p.add_run(it.comment)
        for r in it.replies:
            d.add_paragraph(f"{r.get('author', '')}: {r.get('text', '')}", style="List Bullet")
    d.save(path)


def export(items: List[Item], title: str, path: str) -> None:
    """Uzantıya göre yazar (.docx / .md / .html / .pdf / .txt); önce geçici dosya, sonra yerine taşıma."""
    ext = os.path.splitext(path)[1].lower()
    part = path + ".part"
    try:
        if ext == ".docx":
            to_docx(items, title, part)
        else:
            if ext == ".pdf":
                from importers import story_pdf
                data = story_pdf(to_html(items, title))
            elif ext in (".html", ".htm"):
                data = ("<!doctype html><html lang='tr'><meta charset='utf-8'><title>" + html.escape(title)
                        + "</title><body style='font-family:sans-serif;max-width:760px;margin:40px auto;line-height:1.5'>"
                        + to_html(items, title) + "</body></html>").encode("utf-8")
            else:
                data = (to_markdown if ext == ".md" else to_text)(items, title).encode("utf-8")
            with open(part, "wb") as f:
                f.write(data)
        os.replace(part, path)
    finally:
        if os.path.exists(part):
            os.remove(part)

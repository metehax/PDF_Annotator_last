"""
importers.py
============
PDF dışındaki belgeleri açma çekirdeği (arayüzsüz): dosya PDF'e çevrilir, böylece bütün araçlar üzerinde çalışır.
Özgün dosyaya hiçbir zaman yazılmaz. Hiçbir adım internete çıkmaz: e-posta ve web sayfalarındaki uzak
resimler yüklenmez.

    convert(yol) → Imported(data, notes, attachments)      hata: ImportFailed (Türkçe ileti)

Office dosyaları bilgisayardaki Microsoft Office ile çevrilir (makrolar kapalı, salt okunur); Office yoksa ya da
engellenmişse Word/Excel/PowerPoint'in yeni biçimleri yerleşik çeviriciyle yaklaşık olarak açılır ve bu söylenir.
"""

from __future__ import annotations

import base64
import csv
import html
import io
import os
import re
import subprocess
import sys
import tempfile
import threading
import zipfile
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET

import pymupdf as fitz

BOOK_EXTS = (".epub", ".fb2", ".mobi", ".cbz")
TEXT_EXTS = (".txt", ".log", ".md", ".html", ".htm", ".mht", ".mhtml", ".svg", ".xps", ".oxps")
OFFICE_EXTS = (".docx", ".doc", ".docm", ".rtf", ".odt", ".xlsx", ".xls", ".xlsm", ".ods", ".csv", ".pptx", ".ppt", ".odp")
MAIL_EXTS = (".eml", ".msg")
PHOTO_EXTS = (".heic", ".heif", ".avif")
IMPORT_EXTS = (".udf",) + OFFICE_EXTS + MAIL_EXTS + BOOK_EXTS + TEXT_EXTS + PHOTO_EXTS

WORD = (".docx", ".doc", ".docm", ".rtf", ".odt")
EXCEL = (".xlsx", ".xls", ".xlsm", ".ods", ".csv")
POWERPOINT = (".pptx", ".ppt", ".odp")

MAX_BYTES = 400 * 1024 * 1024
MAX_UNZIPPED = 1024 * 1024 * 1024      # sıkıştırma bombasına karşı
OFFICE_TIMEOUT = 150                   # sn
BOOK_PAGE = (420, 595)                 # A5: ekranda rahat okunur
A4 = (595, 842)

APPROX = "Microsoft Office kullanılamadı; belge yaklaşık olarak çevrildi. Yazı tipi, sayfa düzeni ve tablolar farklı olabilir."


NO_PRINTER = "Bilgisayarda yüklü yazıcı olmadığı için Excel sayfa düzeni kullanılamadı; tablolar sade biçimde aktarıldı."


class ImportFailed(Exception):
    """Dosya açılamadı; ileti kullanıcıya gösterilir."""


class Cancelled(Exception):
    pass


@dataclass
class Imported:
    data: bytes
    notes: List[str] = field(default_factory=list)                    # kullanıcının bilmesi gerekenler
    attachments: List[Tuple[str, bytes]] = field(default_factory=list)  # e-posta ekleri


def is_import_path(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in IMPORT_EXTS


# ---------------------------------------------------------------------------
# HTML → PDF
# ---------------------------------------------------------------------------
CSS = """
body { font-family: sans-serif; font-size: 10.5pt; line-height: 1.4; }
h1 { font-size: 17pt; } h2 { font-size: 14pt; } h3 { font-size: 12pt; }
table { border-collapse: collapse; }
td, th { border: 0.6pt solid #9aa3a0; padding: 3pt 5pt; vertical-align: top; }
th { background-color: #eef2f1; }
.plain, .plain td { border: none; }
.muted { color: #5b6663; }
"""


def story_pdf(body: str, page=A4, margin=(56, 50, 56, 50), css: str = "", images: Optional[Dict[str, bytes]] = None) -> bytes:
    """HTML gövdesini sayfalara dizer. `images`: gövdede adıyla geçen resimler. Dosya sistemi ve ağ okunmaz."""
    arch = fitz.Archive()
    for name, data in (images or {}).items():
        arch.add(data, name)
    try:
        story = fitz.Story(html=f"<body>{body}</body>", user_css=CSS + css, archive=arch)
        out = io.BytesIO()
        writer = fitz.DocumentWriter(out)
        box = fitz.Rect(0, 0, *page)
        where = box + (margin[0], margin[1], -margin[2], -margin[3])
        more, n = 1, 0
        while more:
            dev = writer.begin_page(box)
            more, filled = story.place(where)
            story.draw(dev)
            writer.end_page()
            n += 1
            if n > 5000 or (more and fitz.Rect(filled).is_empty and n > 1):
                raise ImportFailed("Belge sayfalara dizilemedi.")
        writer.close()
    except ImportFailed:
        raise
    except Exception as ex:
        raise ImportFailed(f"Belge sayfaya dizilemedi: {ex}")
    return out.getvalue()


_DROP = re.compile(r"<(script|style|head|title|iframe|object|embed|form|noscript)\b.*?</\1\s*>", re.I | re.S)
_IMG = re.compile(r"<img\b[^>]*>", re.I)
_SRC = re.compile(r"""\bsrc\s*=\s*("([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)


def clean_html(text: str, images: Dict[str, bytes]) -> Tuple[str, int]:
    """Betik/stil ayıklar, yalnız belgenin kendi resimlerini bırakır. (gövde, yüklenmeyen resim sayısı) döndürür."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = _DROP.sub("", text)
    text = re.sub(r"<(meta|link|base|!doctype|\?xml|/?html|/?body|input|button)\b[^>]*>", "", text, flags=re.I)
    missing = 0

    def img(m):
        nonlocal missing
        s = _SRC.search(m.group(0))
        src = html.unescape(next((g for g in s.groups()[1:] if g), "")) if s else ""
        if src.lower().startswith("data:image") and ";base64," in src:
            try:
                name = f"data{len(images)}"
                images[name] = base64.b64decode(src.split(",", 1)[1])
                return f'<img src="{name}">'
            except ValueError:
                return ""
        key = src[4:] if src.lower().startswith("cid:") else src
        if key in images:
            return f'<img src="{html.escape(key)}">'
        missing += 1
        return ""
    return _IMG.sub(img, text), missing


def decode_text(data: bytes) -> str:
    """Türkçe metin dosyaları çoğunlukla UTF-8 ya da eski Windows (1254) kodlamasındadır."""
    for bom, enc in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(bom):
            return data.decode(enc, "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1254", "replace")


# ---------------------------------------------------------------------------
# MuPDF'in tanıdığı biçimler (e-kitap, metin, web, çizim)
# ---------------------------------------------------------------------------
def _reflow(doc: "fitz.Document", page, size: float) -> bytes:
    if doc.needs_pass:
        raise ImportFailed("Belge parolalı; parolasız kopyasını açın.")
    if doc.is_reflowable:
        doc.layout(width=page[0], height=page[1], fontsize=size)
    if doc.page_count == 0:
        raise ImportFailed("Belgede hiç sayfa yok.")
    toc = doc.get_toc()
    pdf = fitz.open("pdf", doc.convert_to_pdf())
    if toc:                                        # çeviride kaybolan içindekiler geri konur
        good, last = [], 0
        for lvl, title, pno, *_ in toc:
            lvl = max(1, min(lvl, last + 1))
            if 1 <= pno <= pdf.page_count and title.strip():
                good.append([lvl, title.strip(), pno])
                last = lvl
        if good:
            pdf.set_toc(good)
    meta = doc.metadata or {}
    pdf.set_metadata({k: meta.get(k) or "" for k in ("title", "author", "subject", "keywords")})
    return pdf.tobytes(garbage=3, deflate=True)


def _mupdf(path: str, ext: str, _c) -> Imported:
    with open(path, "rb") as f:
        data = f.read()
    if ext in (".txt", ".log", ".md"):
        data = decode_text(data).replace("\t", "    ").encode("utf-8")
        if not data.strip():
            raise ImportFailed("Dosya boş.")
        if ext == ".md":                           # belgenin içinde gömülü olmayan resimler zaten yüklenmez
            return Imported(_reflow(fitz.open(stream=data, filetype="md"), A4, 11))
        return Imported(_reflow(fitz.open(stream=data, filetype="txt"), A4, 10))
    if ext in (".html", ".htm"):
        text = _html_text(data)
        images: Dict[str, bytes] = {}
        folder = os.path.dirname(os.path.abspath(path))
        for m in _IMG.finditer(text):              # sayfanın yanındaki resimler (yalnız kendi klasörü altından)
            s = _SRC.search(m.group(0))
            src = html.unescape(next((g for g in s.groups()[1:] if g), "")) if s else ""
            if not src or ":" in src or src.startswith(("/", "\\")):
                continue
            p = os.path.abspath(os.path.join(folder, src))
            if p.startswith(folder + os.sep) and os.path.isfile(p) and os.path.getsize(p) < 30_000_000:
                with open(p, "rb") as f:
                    images[src] = f.read()
        body, missing = clean_html(text, images)
        return Imported(story_pdf(body, images=images), _missing_note(missing))
    types = {".fb2": "fb2", ".mobi": "mobi", ".cbz": "cbz", ".svg": "svg", ".xps": "xps", ".oxps": "xps", ".epub": "epub"}
    doc = fitz.open(stream=data, filetype=types.get(ext, ext[1:]))
    return Imported(_reflow(doc, BOOK_PAGE, 11))


def _missing_note(n: int) -> List[str]:
    return [f"{n} resim internetten ya da başka bir yerden geldiği için yüklenmedi."] if n else []


def _html_text(data: bytes) -> str:
    m = re.search(rb"charset\s*=\s*[\"']?([\w-]+)", data[:4096], re.I)
    if m and not data.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode({"iso-8859-9": "cp1254"}.get(m.group(1).decode().lower(), m.group(1).decode()), "replace")
        except LookupError:
            pass
    return decode_text(data)


def _photo(path: str, _ext, _c) -> Imported:
    from PIL import Image, ImageOps
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    try:
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=94)
            w, h = im.size
    except Exception as ex:
        raise ImportFailed(f"Fotoğraf okunamadı: {ex}")
    k = min(1.0, 1600 / max(w, h))
    doc = fitz.open()
    doc.new_page(width=w * k, height=h * k).insert_image(fitz.Rect(0, 0, w * k, h * k), stream=buf.getvalue())
    return Imported(doc.tobytes())


# ---------------------------------------------------------------------------
# UDF (UYAP Doküman Editörü)
# ---------------------------------------------------------------------------
ALIGN = {"0": "left", "1": "center", "2": "right", "3": "justify"}


def _num(v, default=0.0) -> float:
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return default


def _color(v) -> str:
    """Java renk sayısı (imzalı ARGB) → #rrggbb; siyah ve okunamayan boş döner."""
    try:
        rgb = int(v) & 0xFFFFFF
    except (TypeError, ValueError):
        return ""
    return f"#{rgb:06x}" if rgb else ""


class _Udf:
    """content.xml'i HTML'e çevirir. Metin tek parça halinde durur; parçalar ona konum ve uzunlukla bağlanır."""

    def __init__(self, root: ET.Element):
        self.images: Dict[str, bytes] = {}
        # konumlar Java'nın saydığı UTF-16 birimleridir
        self.text = (root.findtext("content") or "").encode("utf-16-le")
        self.styles = {s.get("name", ""): s.attrib for s in root.iter("style")}
        elements = root.find("elements")
        self.default = self.styles.get(elements.get("resolver", "") if elements is not None else "", {})
        self.counters: Dict[str, int] = {}
        self.header = self.footer = ""
        parts = []
        for el in elements if elements is not None else ():
            if el.tag == "header":
                self.header = "".join(self.block(c) for c in el)
            elif el.tag == "footer":
                self.footer = "".join(self.block(c) for c in el)
            else:
                parts.append(self.block(el))
        self.body = "".join(parts)

    def piece(self, el) -> str:
        a = int(_num(el.get("startOffset"))) * 2
        b = a + int(_num(el.get("length"))) * 2
        return self.text[a:b].decode("utf-16-le", "replace")

    def run(self, el) -> str:
        if el.tag == "image":
            return self.image(el)
        t = html.escape(self.piece(el).replace("\u200b", "").rstrip("\n\r")).replace("\n", "<br/>")
        if el.tag == "tab":
            t = "\u2003"
        t = t.replace("\t", "\u2003").replace("  ", "\u00a0 ")
        if not t:
            return ""
        css = [f"font-size:{_num(el.get('size', self.default.get('size')), 12):g}pt"]
        family = (el.get("family") or self.default.get("family") or "Times New Roman").lower()
        css.append("font-family:" + ("monospace" if "courier" in family or "mono" in family else
                                     "serif" if any(k in family for k in ("times", "serif", "georgia", "garamond", "cambria"))
                                     and "sans" not in family else "sans-serif"))
        for key, prop in (("foreground", "color"), ("background", "background-color")):
            c = _color(el.get(key))
            if c and not (key == "background" and c == "#ffffff"):
                css.append(f"{prop}:{c}")
        for key, tag in (("bold", "b"), ("italic", "i"), ("underline", "u"), ("strikethrough", "s"),
                         ("subscript", "sub"), ("superscript", "sup")):
            if (el.get(key) or "").lower() == "true":
                t = f"<{tag}>{t}</{tag}>"
        return f'<span style="{";".join(css)}">{t}</span>'

    def image(self, el) -> str:
        raw = el.get("imageData") or ""
        try:
            data = base64.b64decode(raw)
            pm = fitz.Pixmap(data)
        except Exception:
            return ""
        name = f"img{len(self.images)}"
        self.images[name] = data
        w = _num(el.get("width")) or pm.width * 0.75
        h = _num(el.get("height")) or pm.height * 0.75
        k = min(1.0, 480 / max(1, w), 680 / max(1, h))
        return f'<img src="{name}" width="{w * k:.0f}" height="{h * k:.0f}"/>'

    def block(self, el) -> str:
        if el.tag == "table":
            return self.table(el)
        if el.tag == "page-break":
            return '<div style="page-break-before:always"></div>'
        if el.tag in ("content", "field", "image", "tab", "space"):
            return f"<p>{self.run(el)}</p>"
        if el.tag != "paragraph":
            return "".join(self.block(c) for c in el)
        inner = "".join(self.run(c) for c in el)
        g = el.get
        css = [f"text-align:{ALIGN.get(g('Alignment', '0'), 'left')}",
               f"margin:{_num(g('SpaceAbove')):g}pt {_num(g('RightIndent')):g}pt {_num(g('SpaceBelow')):g}pt {_num(g('LeftIndent')):g}pt",
               f"line-height:{1.25 * (1 + min(3.0, max(0.0, _num(g('LineSpacing'))))):.2f}"]
        first = _num(g("FirstLineIndent"))
        if first:
            css.append(f"text-indent:{first:g}pt")
        lead = ""
        if (g("Bulleted") or "").lower() == "true":
            lead = "•\u2002"
        elif (g("Numbered") or "").lower() == "true":
            key = g("ListId", "") + "/" + g("ListLevel", "1")
            self.counters[key] = self.counters.get(key, 0) + 1
            lead = self.number(self.counters[key], g("NumberType", "")) + "\u2002"
        return f'<p style="{";".join(css)}">{lead}{inner or chr(160)}</p>'

    @staticmethod
    def number(n: int, kind: str) -> str:
        k = kind.upper()
        if "CHAR" in k or "LETTER" in k:
            s = "abcdefghijklmnopqrstuvwxyz"[(n - 1) % 26]
            s = s.upper() if "BIG" in k or "UPPER" in k else s
        elif "ROMAN" in k:
            s, r = "", n
            for v, c in ((10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
                while r >= v:
                    s, r = s + c, r - v
            s = s if "BIG" in k or "UPPER" in k else s.lower()
        else:
            s = str(n)
        return s + (")" if "PARANTHESE" in k or "PARENTHES" in k else ".")

    def table(self, el) -> str:
        spans = [_num(x) for x in (el.get("columnSpans") or "").split(",") if x.strip()]
        total = sum(spans)
        plain = (el.get("border") or "").lower() in ("bordernone", "none")
        rows = []
        for row in el.iter("row"):
            cells = []
            for i, cell in enumerate(row.findall("cell")):
                w = f"width:{100 * spans[i] / total:.0f}%" if total and i < len(spans) else ""
                merge = "".join(f' {k.lower()}="{int(_num(cell.get(k)))}"' for k in ("colspan", "rowspan")
                                if _num(cell.get(k)) > 1)
                cells.append(f'<td{merge} style="{w}">{"".join(self.block(c) for c in cell)}</td>')
            rows.append(f"<tr>{''.join(cells)}</tr>")
        return f'<table class="{"plain" if plain else ""}" style="width:100%">{"".join(rows)}</table>'


def _parse_xml(data: bytes) -> ET.Element:
    if re.search(rb"<!(DOCTYPE|ENTITY)", data[:65536], re.I):      # dış/iç varlık genişletme saldırılarına kapalı
        raise ImportFailed("Dosya beklenmeyen bir XML yapısı içeriyor; güvenlik için açılmadı.")
    try:
        return ET.fromstring(data)
    except ET.ParseError as ex:
        raise ImportFailed(f"Dosyanın içeriği okunamadı: {ex}")


def _udf(path: str, _ext, _c) -> Imported:
    with open(path, "rb") as f:
        data = f.read()
    signed = False
    if data[:2] == b"PK":
        with _zip(path) as z:
            names = {n.lower(): n for n in z.namelist()}
            if "content.xml" not in names:
                raise ImportFailed("Bu bir UYAP belgesi (UDF) değil: içinde content.xml yok.")
            signed = any(n.endswith(".sgn") for n in names)
            data = z.read(names["content.xml"])
    u = _Udf(_parse_xml(data.lstrip(b"\xef\xbb\xbf \r\n\t")))
    notes = []
    if signed:
        notes.append("Belge e-imzalı. Bu bir görüntüleme kopyasıdır: imza burada doğrulanmaz ve kaydedilen PDF'e geçmez.")
    root = _parse_xml(data.lstrip(b"\xef\xbb\xbf \r\n\t"))
    pf = root.find(".//pageFormat")
    g = pf.get if pf is not None else (lambda k, d=None: d)
    page = A4 if str(g("paperOrientation", "1")) != "2" else (A4[1], A4[0])
    m = [max(20.0, min(200.0, _num(g(k), 42.5))) for k in ("leftMargin", "topMargin", "rightMargin", "bottomMargin")]
    out = story_pdf(u.body or "<p>&#160;</p>", page, tuple(m), "p { margin: 0; } td { padding: 2pt 4pt; }", u.images)
    if u.header or u.footer:
        out = _stamp_edges(out, u, m)
    return Imported(out, notes)


def _stamp_edges(data: bytes, u: _Udf, m) -> bytes:
    """Üst/alt bilgiyi her sayfanın kenar boşluğuna sığdırır."""
    doc = fitz.open("pdf", data)
    arch = fitz.Archive()
    for name, raw in u.images.items():
        arch.add(raw, name)
    for page in doc:
        r = page.rect
        for text, box in ((u.header, fitz.Rect(m[0], 12, r.width - m[2], m[1] - 2)),
                          (u.footer, fitz.Rect(m[0], r.height - m[3] + 2, r.width - m[2], r.height - 12))):
            if text and box.height > 8:
                page.insert_htmlbox(box, text, css="p { margin: 0; }", archive=arch, scale_low=0)
    return doc.tobytes(garbage=3, deflate=True)


def _zip(path: str) -> zipfile.ZipFile:
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise ImportFailed("Dosya bozuk ya da eksik indirilmiş.")
    if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
        z.close()
        raise ImportFailed("Dosya açıldığında çok büyük; güvenlik için açılmadı.")
    return z


# ---------------------------------------------------------------------------
# E-posta (.eml, .msg) ve tek dosyalık web sayfası (.mht)
# ---------------------------------------------------------------------------
def _mail_pdf(fields: List[Tuple[str, str]], body_html: str, body_text: str, images: Dict[str, bytes],
              attachments: List[Tuple[str, bytes]]) -> Imported:
    head = ""
    if fields:
        subject = next((v for k, v in fields if k == "Konu"), "") or "(konu yok)"
        rows = "".join(f'<tr><td style="width:14%"><span class="muted">{k}</span></td><td>{html.escape(v)}</td></tr>'
                       for k, v in fields if v and k != "Konu")
        head = f'<h2>{html.escape(subject)}</h2><table class="plain" style="width:100%">{rows}</table><hr/>'
    missing = 0
    if body_html.strip():
        body, missing = clean_html(body_html, images)
    else:
        body = "".join(f"<p>{html.escape(line).replace('  ', chr(160) + ' ') or chr(160)}</p>" for line in body_text.splitlines())
    tail = ""
    if attachments:
        tail = "<hr/><p><b>Ekler</b></p>" + "".join(
            f"<p>{html.escape(n)} <span class='muted'>({_size(len(d))})</span></p>" for n, d in attachments)
    css = "p { margin: 0 0 4pt 0; }"
    try:
        data = story_pdf(head + body + tail, css=css, images=images)
    except ImportFailed:                          # karmaşık e-posta tasarımı: düz metniyle açılır
        plain = body_text or html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<(br|/p|/tr|/div)[^>]*>", "\n", body, flags=re.I)))
        lines = "".join(f"<p>{html.escape(x.strip())}</p>" for x in plain.splitlines() if x.strip())
        data = story_pdf(head + lines + tail, css=css)
    notes = _missing_note(missing)
    if attachments:
        notes.append(f"{len(attachments)} ek var.")
    return Imported(data, notes, attachments)


def _size(n: int) -> str:
    return f"{n / 1048576:.1f} MB".replace(".", ",") if n >= 1048576 else f"{max(1, round(n / 1024))} KB"


def safe_name(name: str) -> str:
    """Ek adını klasör dışına çıkamayan, Windows'ta geçerli bir ada indirger."""
    name = re.sub(r'[\x00-\x1f<>:"|?*]', "_", os.path.basename((name or "").replace("\\", "/"))).strip(" .")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name):
        name = "_" + name
    return name[:150] or "ek"


def _eml(path: str, ext: str, _c) -> Imported:
    import email
    import email.policy
    import email.utils
    with open(path, "rb") as f:
        msg = email.message_from_binary_file(f, policy=email.policy.default)

    def head(k):
        try:
            return str(msg.get(k) or "").strip()
        except Exception:
            return ""

    def content(part) -> str:
        raw = part.get_payload(decode=True) or b""
        cs = (part.get_content_charset() or "").lower()
        if cs in ("", "us-ascii", "ascii", "iso-8859-9"):
            return decode_text(raw)
        try:
            return raw.decode(cs, "replace")
        except LookupError:
            return decode_text(raw)
    html_body = text_body = ""
    images: Dict[str, bytes] = {}
    files: List[Tuple[str, bytes]] = []
    for part in msg.walk():
        if part.is_multipart():
            if part.get_content_type() == "message/rfc822" and part is not msg:
                files.append((safe_name(part.get_filename() or "iletilen.eml"), part.get_payload(0).as_bytes()))
            continue
        kind, name = part.get_content_type(), part.get_filename()
        attached = part.get_content_disposition() == "attachment"
        if kind == "text/html" and not attached and not name:
            html_body = html_body or content(part)
        elif kind == "text/plain" and not attached and not name:
            text_body += ("\n" if text_body else "") + content(part)
        else:
            data = part.get_payload(decode=True) or b""
            cid, loc = str(part.get("Content-ID") or "").strip(" <>"), str(part.get("Content-Location") or "").strip()
            if kind.startswith("image/") and (cid or loc) and not attached:
                for k in (cid, loc):
                    if k:
                        images[k] = data
            elif data and ext not in (".mht", ".mhtml"):
                files.append((safe_name(name or "ek"), data))
    if not (html_body or text_body or files or head("Subject")):
        raise ImportFailed("Dosyada okunacak bir ileti bulunamadı.")
    fields = []
    if ext == ".eml":
        date = head("Date")
        try:
            date = email.utils.parsedate_to_datetime(date).strftime("%d.%m.%Y %H:%M")
        except (TypeError, ValueError):
            pass
        fields = [("Konu", head("Subject")), ("Kimden", head("From")), ("Kime", head("To")), ("Bilgi", head("Cc")), ("Tarih", date)]
    return _mail_pdf(fields, html_body, text_body, images, files)


def _msg(path: str, _ext, _c) -> Imported:
    try:
        import olefile
    except ImportError:
        raise ImportFailed("Outlook iletisi (.msg) için gereken bileşen kurulu değil.")
    if not olefile.isOleFile(path):
        raise ImportFailed("Bu bir Outlook iletisi (.msg) değil.")
    with olefile.OleFileIO(path) as ole:
        def raw(base, tag):
            for t in ("001F", "001E", "0102"):
                p = base + [f"__substg1.0_{tag}{t}"]
                if ole.exists(p):
                    return ole.openstream(p).read(), t
            return b"", ""

        def text(base, tag):
            d, t = raw(base, tag)
            return (d.decode("utf-16-le", "replace") if t == "001F" else decode_text(d)).strip("\x00")
        fields = [("Konu", text([], "0037")), ("Kimden", " ".join(x for x in (text([], "0C1A"), text([], "5D01")) if x)),
                  ("Kime", text([], "0E04")), ("Bilgi", text([], "0E03")), ("Tarih", _msg_date(ole))]
        h, t = raw([], "1013")
        body_html = h.decode("utf-16-le", "replace") if t == "001F" else _html_text(h)
        body = text([], "1000")
        images: Dict[str, bytes] = {}
        files: List[Tuple[str, bytes]] = []
        for d in sorted({e[0] for e in ole.listdir() if e[0].lower().startswith("__attach")}):
            data, _t = raw([d], "3701")
            cid = text([d], "3712")
            if not data:
                continue
            if cid and f"cid:{cid}" in body_html:
                images[cid] = data
            else:
                files.append((safe_name(text([d], "3707") or text([d], "3704") or "ek"), data))
    if not (body_html.strip() or body.strip() or fields[0][1]):
        raise ImportFailed("İletinin metni okunamadı (yalnız zengin metin içeriyor olabilir).")
    return _mail_pdf(fields, body_html, body, images, files)


def _msg_date(ole) -> str:
    """Özellik tablosundan gönderim zamanı (0x0039) ya da teslim zamanı (0x0E06)."""
    import datetime
    import struct
    try:
        d = ole.openstream("__properties_version1.0").read()[32:]
    except OSError:
        return ""
    found = {}
    for i in range(0, len(d) - 15, 16):
        kind, tag, _flags, val = struct.unpack("<HHIQ", d[i:i + 16])
        if kind == 0x40 and tag in (0x0039, 0x0E06) and val:
            found[tag] = val
    val = found.get(0x0039) or found.get(0x0E06)
    if not val:
        return ""
    try:
        t = datetime.datetime(1601, 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(microseconds=val // 10)
        return t.astimezone().strftime("%d.%m.%Y %H:%M")
    except (OverflowError, OSError, ValueError):
        return ""


# ---------------------------------------------------------------------------
# Office
# ---------------------------------------------------------------------------
# Makrolar zorla kapalı (AutomationSecurity=3), salt okunur, bağlantılar güncellenmez. Sahte parola: parolalı
# dosyada görünmeyen bir parola penceresi beklemek yerine hata alınır. Açılan Office sürecinin kimliği dosyaya
# yazılır ki süre aşılırsa yalnız o kapatılsın. Bu sırada kullanıcı aynı süreçte belge açtıysa süreç ona bırakılır.
_PS_HEAD = r"""
$ErrorActionPreference='Stop'
$in=$env:TUVAL_IN; $out=$env:TUVAL_OUT
function Track($name,$before){ $new=@(Get-Process $name -ErrorAction SilentlyContinue | Where-Object { $before -notcontains $_.Id })
  if($new.Count -eq 1){ Set-Content -LiteralPath $env:TUVAL_PID -Value $new[0].Id } }
"""
_PS = {
    "word": _PS_HEAD + r"""
$b=@(Get-Process WINWORD -ErrorAction SilentlyContinue | ForEach-Object Id)
$a=New-Object -ComObject Word.Application
Track 'WINWORD' $b
try { $a.Visible=$false; $a.DisplayAlerts=0; $a.AutomationSecurity=3
  $d=$a.Documents.Open($in,$false,$true,$false,'tuval')
  try { $d.ExportAsFixedFormat($out,17,$false,0,0,1,1,0,$true,$true,1) } finally { $d.Close([ref]0) }
} finally { if($a.Documents.Count -eq 0){ $a.Quit([ref]0) } else { $a.Visible=$true } }
""",
    "excel": _PS_HEAD + r"""
$b=@(Get-Process EXCEL -ErrorAction SilentlyContinue | ForEach-Object Id)
$a=New-Object -ComObject Excel.Application
Track 'EXCEL' $b
try { $a.Visible=$false; $a.DisplayAlerts=$false; $a.AutomationSecurity=3; $a.AskToUpdateLinks=$false
  $d=$a.Workbooks.Open($in,0,$true,5,'tuval')
  try { foreach($s in $d.Worksheets){ try { if(-not $s.PageSetup.PrintArea){ $s.PageSetup.Zoom=$false; $s.PageSetup.FitToPagesWide=1; $s.PageSetup.FitToPagesTall=$false } } catch {} }
    try { $d.ExportAsFixedFormat(0,$out) } catch { $d.SaveAs($out+'.xlsx',51) } } finally { $d.Close($false) }
} finally { if($a.Workbooks.Count -eq 0){ $a.Quit() } else { $a.Visible=$true } }
""",
    "powerpoint": _PS_HEAD + r"""
$b=@(Get-Process POWERPNT -ErrorAction SilentlyContinue | ForEach-Object Id)
$a=New-Object -ComObject PowerPoint.Application
Track 'POWERPNT' $b
try { $a.AutomationSecurity=3
  $d=$a.Presentations.Open($in,-1,0,0)
  try { $d.SaveAs($out,32) } finally { $d.Close() }
} finally { if($b.Count -eq 0 -and $a.Presentations.Count -eq 0){ $a.Quit() } }
""",
}
_office_lock = threading.Lock()


def _registered(app: str) -> bool:
    """Office uygulaması kurulu mu? (Hızlı bakış: PowerShell boşuna çalıştırılmasın.)"""
    if sys.platform != "win32":
        return False
    import winreg
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, {
            "word": "Word.Application", "excel": "Excel.Application", "powerpoint": "PowerPoint.Application"}[app] + r"\CLSID"))
        return True
    except OSError:
        return False


def office_pdf(app: str, path: str, cancelled: Optional[Callable[[], bool]] = None) -> Optional[Imported]:
    """Belgeyi kurulu Office ile PDF'e çevirir; Office yoksa, engelliyse ya da belge açılamadıysa None. Testte sahtelenir.
    Excel, bilgisayarda hiç yazıcı yoksa PDF üretemez: o zaman .xlsx kopyası alınıp yerleşik çevirici kullanılır."""
    if not _registered(app):
        return None
    with _office_lock, tempfile.TemporaryDirectory(prefix="tuval_office_", ignore_cleanup_errors=True) as tmp:
        out, pid_file = os.path.join(tmp, "cikti.pdf"), os.path.join(tmp, "pid.txt")
        env = dict(os.environ, TUVAL_IN=os.path.abspath(path), TUVAL_OUT=out, TUVAL_PID=pid_file)
        try:
            p = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _PS[app]], env=env,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            return None
        stopped, waited = False, 0.0
        while True:
            try:
                p.wait(0.25)
                break
            except subprocess.TimeoutExpired:
                waited += 0.25
                stopped = bool(cancelled and cancelled())
                if stopped or waited > OFFICE_TIMEOUT:
                    p.kill()
                    p.wait()
                    _stop_office(pid_file)
                    break
        if stopped:
            raise Cancelled()
        if p.returncode != 0:                      # hata sonrası arkada görünmeyen Office kalmasın
            _stop_office(pid_file)
        if p.returncode != 0:
            return None
        if not os.path.exists(out) and os.path.exists(out + ".xlsx"):
            return Imported(_xlsx_pdf(out + ".xlsx"), [NO_PRINTER])
        try:
            data = open_bytes(out)
        except OSError:
            return None
        return Imported(data) if data.startswith(b"%PDF-") else None


def _stop_office(pid_file: str) -> None:
    """Yalnız bizim başlattığımız Office süreci kapatılır."""
    try:
        with open(pid_file, encoding="utf-8-sig") as f:
            pid = int(f.read().strip())
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                        f"Get-Process -Id {pid} | Where-Object {{ -not $_.MainWindowTitle }} | Stop-Process -Force"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass


def _office(path: str, ext: str, cancelled) -> Imported:
    app = "word" if ext in WORD else "excel" if ext in EXCEL else "powerpoint"
    if ext == ".csv":
        return Imported(_csv_pdf(path))
    done = office_pdf(app, path, cancelled)
    if done is not None:
        return done
    if ext in (".docx", ".docm", ".pptx"):
        with _zip(path):
            pass
        doc = fitz.open(stream=open_bytes(path), filetype="docx" if app == "word" else "pptx")
        return Imported(_reflow(doc, A4, 11), [APPROX])
    if ext in (".xlsx", ".xlsm"):
        return Imported(_xlsx_pdf(path), [APPROX])
    name = {"word": "Microsoft Word", "excel": "Microsoft Excel", "powerpoint": "Microsoft PowerPoint"}[app]
    if not _registered(app):
        raise ImportFailed(f"{ext} dosyasını açmak için bu bilgisayarda {name} kurulu olmalı. Dosyayı başka bir "
                           "bilgisayarda PDF olarak kaydedip açabilirsiniz.")
    raise ImportFailed(f"{name} bu dosyayı çeviremedi. Dosya parolalı ya da bozuk olabilir.")


def open_bytes(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _cell(v) -> str:
    import datetime
    if v is None:
        return ""
    if isinstance(v, bool):
        return "DOĞRU" if v else "YANLIŞ"
    if isinstance(v, datetime.datetime):
        return v.strftime("%d.%m.%Y" if not (v.hour or v.minute) else "%d.%m.%Y %H:%M")
    if isinstance(v, datetime.date):
        return v.strftime("%d.%m.%Y")
    if isinstance(v, float):
        return f"{v:.10g}".replace(".", ",")
    return str(v)


def _table_html(rows: List[List[str]], head=False) -> str:
    while rows and not any(rows[-1]):
        rows.pop()
    width = max((max((i + 1 for i, c in enumerate(r) if c), default=0) for r in rows), default=0)
    if not width:
        return "<p class='muted'>(boş)</p>"
    size = 9 if width <= 6 else 7.5 if width <= 10 else 6 if width <= 16 else 4.5
    out = []
    for n, r in enumerate(rows):
        tag = "th" if head and n == 0 else "td"
        cells = "".join(f"<{tag}>{html.escape(c) or chr(160)}</{tag}>" for c in (r + [""] * width)[:width])
        out.append(f"<tr>{cells}</tr>")
    return f'<table style="width:100%;font-size:{size}pt">{"".join(out)}</table>'


def _xlsx_pdf(path: str) -> bytes:
    import openpyxl
    with _zip(path):
        pass
    try:
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    except Exception as ex:
        raise ImportFailed(f"Excel dosyası okunamadı: {ex}")
    parts = []
    for i, ws in enumerate(wb.worksheets):
        if ws.sheet_state != "visible":
            continue
        rows = [[_cell(c) for c in r] for r in ws.iter_rows(max_row=20000, max_col=60, values_only=True)]
        brk = ' style="page-break-before:always"' if parts else ""
        parts.append(f"<h2{brk}>{html.escape(ws.title)}</h2>" + _table_html(rows))
    wb.close()
    return story_pdf("".join(parts) or "<p>(boş)</p>", (A4[1], A4[0]), (36, 36, 36, 36), "p { margin: 0; }")


def _csv_pdf(path: str) -> bytes:
    text = decode_text(open_bytes(path))
    if not text.strip():
        raise ImportFailed("Dosya boş.")
    try:
        delim = csv.Sniffer().sniff(text[:8192], ";,\t|").delimiter
    except csv.Error:
        delim = ";" if text[:4096].count(";") >= text[:4096].count(",") else ","
    rows = [list(r) for r in csv.reader(io.StringIO(text), delimiter=delim)][:50000]
    return story_pdf(_table_html(rows, head=True), (A4[1], A4[0]), (36, 36, 36, 36), "p { margin: 0; }")


# ---------------------------------------------------------------------------
# Giriş noktası (küçük bellekle: arka planda çevrilen dosya açılırken yeniden çevrilmez)
# ---------------------------------------------------------------------------
_READERS = {".udf": _udf, ".eml": _eml, ".mht": _eml, ".mhtml": _eml, ".msg": _msg}
_READERS.update({e: _office for e in OFFICE_EXTS})
_READERS.update({e: _photo for e in PHOTO_EXTS})
_ready: "OrderedDict[tuple, Imported]" = OrderedDict()
_ready_lock = threading.Lock()


def is_quick(path: str) -> bool:
    """Bekletmeden çevrilecek kadar küçük mü? (Office ve e-kitaplar her zaman arka planda çevrilir.)"""
    ext = os.path.splitext(path)[1].lower()
    try:
        return ext not in OFFICE_EXTS + BOOK_EXTS and os.path.getsize(path) < 1_500_000
    except OSError:
        return True


def _key(path: str) -> tuple:
    st = os.stat(path)
    return os.path.normcase(os.path.abspath(path)), st.st_mtime_ns, st.st_size


def is_ready(path: str) -> bool:
    try:
        return _key(path) in _ready
    except OSError:
        return True                                # dosya yok: hata açılışta söylensin


def convert(path: str, cancelled: Optional[Callable[[], bool]] = None, keep: bool = False) -> Imported:
    """Dosyayı PDF'e çevirir. `keep`: sonuç bir sonraki çağrıya saklanır (o çağrı alınca bırakılır)."""
    ext = os.path.splitext(path)[1].lower()
    try:
        key = _key(path)
    except OSError:
        raise ImportFailed("Dosya bulunamadı ya da okunamıyor.")
    with _ready_lock:
        hit = _ready.get(key) if keep else _ready.pop(key, None)
    if hit is not None:
        return hit
    if key[2] > MAX_BYTES:
        raise ImportFailed("Dosya çok büyük (400 MB üstü).")
    if key[2] == 0:
        raise ImportFailed("Dosya boş.")
    try:
        res = _READERS.get(ext, _mupdf)(path, ext, cancelled)
    except (ImportFailed, Cancelled):
        raise
    except Exception as ex:
        raise ImportFailed(f"Dosya okunamadı (bozuk ya da desteklenmeyen bir yapıda olabilir): {ex}")
    if keep:
        with _ready_lock:
            _ready[key] = res
            while len(_ready) > 60:
                _ready.popitem(last=False)
    return res

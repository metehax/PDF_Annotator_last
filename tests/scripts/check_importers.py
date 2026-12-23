"""PDF dışındaki biçimler: UDF, e-posta, Office (yedek çevirici), CSV, metin, e-kitap, HEIC; açma ve kaydetme akışı."""
import base64, io, os, sys, tempfile, time, types, zipfile
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))
os.chdir(ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "windows")
import pymupdf as fitz
from PySide6.QtCore import QMimeData, QRectF, QSettings, QUrl
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

tmp = tempfile.mkdtemp(prefix="im_")
ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""), flush=True)


import importers as im


def put(name, data):
    p = os.path.join(tmp, name)
    with open(p, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    return p


def text_of(res):
    d = fitz.open("pdf", res.data)
    return "\n".join(p.get_text() for p in d), d


def fails(path):
    try:
        im.convert(path)
        return ""
    except im.ImportFailed as ex:
        return str(ex)


pm = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 40)); pm.clear_with(90)
PNG = pm.tobytes("png")

# ====================== UDF ======================
parts, els = [], []


def add(text, **a):
    start = len("".join(parts).encode("utf-16-le")) // 2
    parts.append(text)
    attr = " ".join(f'{k}="{v}"' for k, v in a.items())
    return f'<content startOffset="{start}" length="{len(text.encode("utf-16-le")) // 2}" {attr}/>'


els.append(f'<paragraph Alignment="1">{add("T.C. 😀 ANKARA", bold="true", size="14")}{add(chr(10))}</paragraph>')
els.append(f'<paragraph Alignment="3" FirstLineIndent="35">{add("Davacı vekili ")}{add("İĞÜŞÖÇ ığüşöç", italic="true", foreground="-65536")}</paragraph>')
els.append(f'<paragraph Numbered="true" ListId="1" NumberType="NUMBER_TYPE_NUMBER_TRE">{add("Birinci talep")}</paragraph>')
els.append(f'<paragraph Numbered="true" ListId="1" NumberType="NUMBER_TYPE_NUMBER_TRE">{add("İkinci talep")}</paragraph>')
els.append('<table columnCount="2" columnSpans="100,300" border="borderCell"><row>'
           f'<cell><paragraph>{add("Esas No")}</paragraph></cell><cell><paragraph>{add("2026/15 ve ek")}</paragraph></cell></row></table>')
els.append(f'<paragraph><image imageData="{base64.b64encode(PNG).decode()}" width="60" height="40"/></paragraph>')
els.append(f'<page-break/><paragraph>{add("İkinci sayfa <b> & son")}</paragraph>')
foot = f'<footer><paragraph>{add("Alt bilgi")}</paragraph></footer>'
xml = ('<?xml version="1.0" encoding="UTF-8" ?><template format_id="1.8"><content><![CDATA[' + "".join(parts) + ']]></content>'
       '<properties><pageFormat leftMargin="60" rightMargin="60" topMargin="50" bottomMargin="50" paperOrientation="1"/></properties>'
       '<elements resolver="hvl-default">' + "".join(els) + foot + '</elements>'
       '<styles><style name="hvl-default" family="Times New Roman" size="12"/></styles></template>')


def udf(name, body, sign=False):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("content.xml", body)
        if sign:
            z.writestr("sign.sgn", b"x")
    return put(name, b.getvalue())


p_udf = udf("dilekçe.udf", xml)
r = im.convert(p_udf)
t, d = text_of(r)
flat = " ".join(t.split())
check("UDF: Türkçe harfler ve metin", "Davacı vekili İĞÜŞÖÇ ığüşöç" in flat, flat)
check("UDF: emoji sonrası konumlar kaymaz (UTF-16)", "ANKARA Davacı" in flat, flat)
check("UDF: numaralı liste ve tablo", "1. Birinci talep" in flat.replace("\u2002", " ") and "2. İkinci talep" in flat.replace("\u2002", " ") and "2026/15 ve ek" in flat, flat)
check("UDF: sayfa sonu, özel karakterler, alt bilgi her sayfada", d.page_count == 2 and "İkinci sayfa <b> & son" in " ".join(d[1].get_text().split())
      and all("Alt bilgi" in p.get_text() for p in d), f"{d.page_count} {flat}")
spans = [s for b in d[0].get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"]]
check("UDF: kalın, renk ve boyut korunur", any("ANKARA" in s["text"] and s["size"] > 13 and s["flags"] & 16 for s in spans)
      and any(s["color"] == 0xFF0000 for s in spans), [(s["text"], s["size"], s["flags"], s["color"]) for s in spans][:4])
check("UDF: resim gelir, imzasızda uyarı yok", len(d[0].get_images()) == 1 and r.notes == [])
c = next(s for s in spans if "ANKARA" in s["text"])
check("UDF: ortalı satır ortada", abs((c["bbox"][0] + c["bbox"][2]) / 2 - 297) < 60, c["bbox"])
check("UDF: e-imza geçmez, söylenir", "e-imzalı" in " ".join(im.convert(udf("i.udf", xml, True)).notes))
check("UDF: XML varlık saldırısı reddedilir", "güvenlik" in fails(udf("x.udf", '<!DOCTYPE a [<!ENTITY b "c">]><template/>')))
check("UDF: bozuk ve yanlış dosya", "bozuk" in fails(put("b.udf", b"PK\x03\x04bozuk")) and "okunamadı" in fails(put("c.udf", "<a>")))

# ====================== e-posta ======================
from email.message import EmailMessage
m = EmailMessage()
m["Subject"], m["From"], m["To"], m["Date"] = "Şözleşme ığ", "Ayşe Yılmaz <a@ornek.com>", "b@ornek.com", "Mon, 05 Jan 2026 10:30:00 +0300"
m.set_content("düz metin")
m.add_alternative('<html><head><style>x{}</style></head><body><p>Merhaba <b>ğüş</b></p><img src="cid:logo"><img src="https://izle.example/p.gif">'
                  '<script>alert(1)</script></body></html>', subtype="html")
m.get_payload()[1].add_related(PNG, "image", "png", cid="<logo>")
m.add_attachment(b"%PDF-1.4 ek", maintype="application", subtype="pdf", filename="..\\..\\söz:leşme.pdf")
p_eml = put("ileti.eml", m.as_bytes())
r = im.convert(p_eml)
t, d = text_of(r)
check("EML: konu, gönderen, tarih, gövde", all(x in t for x in ("Şözleşme ığ", "Ayşe Yılmaz", "05.01.2026 10:30", "Merhaba")), t)
check("EML: uzak resim yüklenmez ve söylenir, içteki gelir", any("1 resim" in n for n in r.notes) and len(d[0].get_images()) == 1, r.notes)
check("EML: betik ve stil metne karışmaz", "alert" not in t and "x{}" not in t)
check("EML: ek listelenir, adı klasör dışına çıkamaz", r.attachments == [("söz_leşme.pdf", b"%PDF-1.4 ek")] and "söz_leşme.pdf" in t, r.attachments)
r = im.convert(put("eski.eml", b"Subject: Eski\r\nContent-Type: text/plain; charset=iso-8859-9\r\nContent-Transfer-Encoding: 8bit\r\n\r\n" + "ğüşıöç İ".encode("cp1254")))
check("EML: eski Türkçe kodlama", "ğüşıöç İ" in text_of(r)[0])
check("güvenli ek adı", [im.safe_name(x) for x in ("../a.txt", "CON.txt", "", "a?b.pdf ")] == ["a.txt", "_CON.txt", "ek", "a_b.pdf"])


class FakeOle:
    S = {"__substg1.0_0037001F": "Konu ğ".encode("utf-16-le"), "__substg1.0_0C1A001F": "Ali".encode("utf-16-le"),
         "__substg1.0_1000001F": "Gövde metni şö\r\nikinci".encode("utf-16-le"),
         "__attach_version1.0_#00000000/__substg1.0_37010102": b"veri", "__attach_version1.0_#00000000/__substg1.0_3707001F": "ek ğ.txt".encode("utf-16-le")}
    def __init__(s, p): pass
    def __enter__(s): return s
    def __exit__(s, *a): return False
    def exists(s, p): return "/".join(p) in s.S
    def openstream(s, p):
        k = p if isinstance(p, str) else "/".join(p)
        if k not in s.S: raise OSError(k)
        return io.BytesIO(s.S[k])
    def listdir(s): return [k.split("/") for k in s.S]


real_ole = sys.modules.get("olefile")
sys.modules["olefile"] = types.SimpleNamespace(OleFileIO=FakeOle, isOleFile=lambda p: True)
r = im.convert(put("o.msg", b"x"))
t, _ = text_of(r)
check("MSG: konu, gönderen, gövde, ek", all(x in t for x in ("Konu ğ", "Ali", "Gövde metni şö")) and r.attachments == [("ek ğ.txt", b"veri")], t)
sys.modules.pop("olefile")
check("MSG olmayan dosya reddedilir", "Outlook" in fails(put("o2.msg", b"degil")))

# ====================== Office: yedek çevirici ======================
im.office_pdf = lambda app, path, cancelled=None: None
import docx, openpyxl
dd = docx.Document(); dd.add_heading("Başlık ğ", 1); dd.add_paragraph("Paragraf İşöü"); p_docx = os.path.join(tmp, "belge.docx"); dd.save(p_docx)
r = im.convert(p_docx)
check("Word (Office yokken) yaklaşık açılır ve söylenir", "Paragraf İşöü" in text_of(r)[0] and r.notes == [im.APPROX])
wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Şubat"; ws.append(["Ad", "Tutar", "Tarih"])
import datetime
ws.append(["Çiğdem", 1234.5, datetime.date(2026, 1, 5)]); g = wb.create_sheet("Gizli"); g["A1"] = "sır"; g.sheet_state = "hidden"
p_x = os.path.join(tmp, "t.xlsx"); wb.save(p_x)
t, _ = text_of(im.convert(p_x))
check("Excel (Office yokken): hücreler, tarih, ondalık; gizli sayfa çıkmaz", all(x in t for x in ("Şubat", "Çiğdem", "1234,5", "05.01.2026")) and "sır" not in t, t)
im._registered = lambda app: False
check(".doc Office'siz açılamaz, nedeni söylenir", "Microsoft Word kurulu olmalı" in fails(put("e.doc", b"\xd0\xcf\x11\xe0")))
t, _ = text_of(im.convert(put("l.csv", "Ad;Şehir\nAli;Muğla\n".encode("cp1254"))))
check("CSV: ayraç ve eski kodlama", "Muğla" in t and ";" not in t, t)

# ====================== metin, web, e-kitap, foto ======================
check("TXT: UTF-8, 1254, UTF-16", all("ğüşİ" in text_of(im.convert(put(f"n{i}.txt", "ğüşİ satır".encode(e))))[0]
                                      for i, e in enumerate(("utf-8", "cp1254", "utf-16"))))
t, d = text_of(im.convert(put("u.txt", "\n".join(f"satır {i} " + "uzun " * 40 for i in range(200)))))
check("TXT: uzun satır taşmaz", d.page_count > 3 and max(w[2] for p in d for w in p.get_text("words")) < 595, d.page_count)
check("Markdown biçimlenir", "#" not in text_of(im.convert(put("m.md", "# Başlık\n\n**kalın** ş")))[0])
put("yan.png", PNG)
r = im.convert(put("s.html", '<html><head><title>T</title></head><body><h1>Şu</h1><img src="yan.png"><img src="../../gizli.png"><img src="http://a.b/c.png"></body></html>'))
check("HTML: yanındaki resim gelir, uzak ve dış klasör gelmez", len(text_of(r)[1][0].get_images()) == 1 and "2 resim" in r.notes[0], r.notes)
b = io.BytesIO()
with zipfile.ZipFile(b, "w") as z:
    z.writestr("mimetype", "application/epub+zip")
    z.writestr("META-INF/container.xml", '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="c.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
    z.writestr("c.opf", '<package xmlns="http://www.idpf.org/2007/opf" version="2.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Kitap</dc:title></metadata><manifest><item id="a" href="a.xhtml" media-type="application/xhtml+xml"/><item id="b" href="b.xhtml" media-type="application/xhtml+xml"/><item id="n" href="t.ncx" media-type="application/x-dtbncx+xml"/></manifest><spine toc="n"><itemref idref="a"/><itemref idref="b"/></spine></package>')
    for k, n in (("a", "Birinci bölüm"), ("b", "İkinci bölüm")):
        z.writestr(f"{k}.xhtml", f'<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>{n}</h1>' + "<p>Şöyle uzunca bir cümle.</p>" * 60 + "</body></html>")
    z.writestr("t.ncx", '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><navMap><navPoint id="1" playOrder="1"><navLabel><text>Birinci</text></navLabel><content src="a.xhtml"/></navPoint><navPoint id="2" playOrder="2"><navLabel><text>İkinci</text></navLabel><content src="b.xhtml"/></navPoint></navMap></ncx>')
p_epub = put("kitap.epub", b.getvalue())
t, d = text_of(im.convert(p_epub))
toc = d.get_toc()
check("EPUB: içindekiler doğru sayfaya gider", [x[1] for x in toc] == ["Birinci", "İkinci"] and "İkinci bölüm" in d[toc[1][2] - 1].get_text(), toc)
b = io.BytesIO()
with zipfile.ZipFile(b, "w") as z:
    z.writestr("1.png", PNG); z.writestr("2.png", PNG)
check("CBZ: her resim bir sayfa", text_of(im.convert(put("c.cbz", b.getvalue())))[1].page_count == 2)
check("SVG", text_of(im.convert(put("a.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="80" height="50"><rect width="40" height="20"/></svg>')))[1].page_count == 1)
try:
    import pillow_heif
    from PIL import Image
    pillow_heif.register_heif_opener()
    Image.new("RGB", (400, 300), (200, 40, 40)).save(os.path.join(tmp, "f.heic"))
    d = text_of(im.convert(os.path.join(tmp, "f.heic")))[1]
    check("HEIC fotoğraf açılır", (d[0].rect.width, d[0].rect.height) == (400, 300) and len(d[0].get_images()) == 1)
except ImportError:
    check("pillow-heif kurulu", False)
check("boş dosya ve bozuk e-kitap anlaşılır hata verir", "boş" in fails(put("z.txt", b"")) and fails(put("z.epub", b"degil")))
a = im.convert(p_epub, keep=True)
check("arka planda çevrilen sonuç açarken yeniden çevrilmez", im.is_ready(p_epub) and im.convert(p_epub) is a and not im.is_ready(p_epub))

# ====================== pencere ======================
app = QApplication.instance() or QApplication(sys.argv)
import main_window as mw
import workspace


def pump(cond=lambda: False, secs=0.25):
    t0 = time.time()
    while not cond() and time.time() - t0 < secs:
        app.processEvents(); time.sleep(0.005)
    return cond()


from models import RedactionAnnotation
w = mw.MainWindow()
w.settings = QSettings(os.path.join(tmp, "t.ini"), QSettings.Format.IniFormat)
w.stamp_lib.settings = w.sig_lib.settings = w.settings
workspace.configure(w.settings)
w.show(); pump()
said, errs = [], []
reports = []
w.show_report = lambda title, body: reports.append(body)
w.toasts.show = lambda text, *a, **k: said.append((text, k.get("action")))
QMessageBox.warning = staticmethod(lambda *a, **k: errs.append(a[2]))
QMessageBox.critical = staticmethod(lambda *a, **k: errs.append(a[2]))
mime = QMimeData(); mime.setUrls([QUrl.fromLocalFile(p) for p in (p_udf, p_eml, put("yok.xyz", b"1"))])
check("sürükleyince yeni biçimler kabul edilir", [os.path.basename(p) for p in w._dropped_paths(mime)] == ["dilekçe.udf", "ileti.eml"])
w.open_paths([p_udf], to_editor=True); pump()
s = w.active_session
check("UDF düzenleyicide açılır", s is not None and s.title == "dilekçe.udf" and s.pdf.page_count == 2 and not w._is_dirty(s))
before = open(p_udf, "rb").read()
w.add_annotation(RedactionAnnotation(QRectF(300, 700, 50, 20), QColor("#000000"), quiet=True))
check("işaret eklenir", w._is_dirty(s))
check("otomatik kayıt özgün UDF'ye dokunmaz", w.save_in_place(s, auto=True) is False and open(p_udf, "rb").read() == before)
asked = []
out = os.path.join(tmp, "dilekçe.pdf")
QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (asked.append(a[2]), (out, ""))[1])
w.save_in_place(s); pump()
check("Ctrl+S yeni PDF önerir; özgün UDF değişmez", asked == [out.replace("/", os.sep)] or os.path.normpath(asked[0]) == os.path.normpath(out), asked)
check("belge artık PDF dosyasıdır", s.path == out and open(out, "rb").read(4) == b"%PDF" and open(p_udf, "rb").read() == before and not w._is_dirty(s))
said.clear()
w.open_paths([p_eml], to_editor=True); pump()
act = next((a for _t, a in said if a), None)
check("e-postada ekler sunulur", act is not None and "Ekleri kaydet" in act[0], said)
ek = os.path.join(tmp, "ekler"); os.makedirs(ek)
QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: ek)
act[1](); act[1]()
check("ekler klasöre yazılır, var olanın üzerine yazmaz", len(os.listdir(ek)) == 2 and "söz_leşme.pdf" in os.listdir(ek), os.listdir(ek))
n0 = len(w.sessions)
done = []
w.open_paths([p_docx, p_epub, os.path.join(tmp, "z.epub")], then=lambda: done.append(1))
check("e-kitap ve Word arka planda çevrilir (pencere beklemez)", len(w.sessions) == n0)
pump(lambda: bool(done), 15); pump()
check("çevrilenler açılır, açılamayan nedeniyle bildirilir", len(w.sessions) == n0 + 2 and len(errs) == 1 and "z.epub" in errs[0], f"{len(w.sessions)} {errs}")
check("birden çok belgede notlar tek raporda", len(reports) == 1 and "belge.docx" in reports[0] and "kitap.epub" not in reports[0], reports)
check("son açılanlarda görünür", p_epub in w._recent_paths())
name, read = w._diff_loader(p_docx) if not any(t.path == p_docx for t in w.sessions) else ("", lambda: im and fitz.open("pdf", im.convert(p_docx).data))
check("sürüm karşılaştırma Word dosyasını okur", "Paragraf" in read()[0].get_text())
for t in w.sessions:
    t.undo_stack.setClean(); t.dirty = False
w.close()
print(f"OZET: {sum(ok)}/{len(ok)} gecti", flush=True)
os._exit(0 if all(ok) else 1)

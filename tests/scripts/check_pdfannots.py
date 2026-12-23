"""Gerçek PDF açıklamaları: yazma/okuma gidiş dönüşü, başka programların açıklamaları, sıra kuralı, bağlantılar, metin işaretleri."""
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import pymupdf as fitz
from PySide6.QtCore import QBuffer, QEvent, QIODevice, QPointF, QRectF, QSettings, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent
from PySide6.QtWidgets import QApplication

import main_window as mw
import mw_marks
import pdfannots
import textsel
import workspace
from fonts import register_app_fonts
from models import (Annotation, HighlightAnnotation, ImageAnnotation, InkAnnotation, LineAnnotation, LinkAnnotation,
                    NoteAnnotation, ShapeAnnotation)
from pdf_engine import PDFDocument, resolve_font_ctx
from ui.linkdlg import normalize_uri

app = QApplication(sys.argv)
register_app_fonts()
tmp = tempfile.mkdtemp()
ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))


def pump(cond=lambda: False, ms=4000):
    import time
    end = time.time() + ms / 1000
    while time.time() < end and not cond():
        app.processEvents()
        time.sleep(0.01)
    return cond()


def make(name, rot=0, crop=False, pages=2):
    doc = fitz.open()
    for i in range(pages):
        p = doc.new_page(width=420, height=600)
        for k in range(8):
            p.insert_text((60, 100 + k * 18), f"Satir {k} birinci ikinci ucuncu kelime", fontsize=12)
        if crop:
            p.set_cropbox(fitz.Rect(30, 40, 400, 580))
        if rot:
            p.set_rotation(rot)
    path = os.path.join(tmp, name)
    doc.save(path)
    doc.close()
    return path


def sample():
    a = HighlightAnnotation(QRectF(60, 90, 100, 14), QColor("#ffe94d"), 0.55,
                            [QRectF(60, 90, 100, 14), QRectF(60, 108, 60, 14)])
    a.comment, a.author = "Önemli: şu çğı kısım", "Ayşe"
    return [a,
            HighlightAnnotation(QRectF(60, 130, 90, 14), QColor("#e63946"), 1.0, style="underline"),
            HighlightAnnotation(QRectF(60, 150, 90, 14), QColor("#e63946"), 1.0, style="strike"),
            InkAnnotation([(200, 200), (220, 230), (250, 210), (280, 240)], QColor("#1d72c2"), 3, 0.8),
            LineAnnotation((60, 300), (200, 340), QColor("#2a9d5c"), 2, 1.0, True, True, "dash"),
            ShapeAnnotation(QRectF(60, 360, 80, 40), "rect", QColor("#ffc46b"), QColor("#1b1b1b"), 2, 0.4, "dot"),
            ShapeAnnotation(QRectF(200, 360, 80, 40), "oval", None, QColor("#7b2cbf"), 3, 1.0),
            NoteAnnotation(300, 100, "Not metni", QColor("#ffd23f"), "Ayşe")]


ctx = resolve_font_ctx()


def image(doc, pno=0):
    return doc[pno].get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)


def diff(a, b):
    """Belirgin farklı piksellerin oranı (binde)."""
    import numpy as np
    x, y = (np.frombuffer(p.samples, np.uint8).reshape(p.height, p.stride)[:, :p.width * 3].reshape(p.height, p.width, 3).astype(int) for p in (a, b))
    return float((abs(x - y).max(axis=2) > 60).mean() * 1000) if x.shape == y.shape else 999.0


# --- çekirdek: gidiş dönüş ---------------------------------------------------------------------------
for rot, crop in ((0, False), (90, False), (180, True), (270, True)):
    tag = f"{rot}° {'kırpılmış' if crop else ''}".strip()
    path = make(f"g{rot}{crop}.pdf", rot, crop)
    pdf = PDFDocument(path)
    anns = sample()
    real = pdf._annotated_copy({0: anns}, ctx, real=True)
    burnt = pdf._annotated_copy({0: anns[:-1]}, ctx)
    kinds = [a.type[1] for a in real[0].annots()]
    check(f"{tag}: açıklama türleri", kinds == ["Highlight", "Underline", "StrikeOut", "Ink", "Line", "Square", "Circle", "Text"], kinds)
    shown = pdf._annotated_copy({0: anns[:-1]}, ctx, real=True)
    # vurgu çarpma ile boyanır, gömülüde değil: yazı pikselleri dışında aynı görünmeli
    d = diff(image(shown), image(burnt))
    check(f"{tag}: görünüş gömülü çizimle aynı", d < 6, d)
    out = os.path.join(tmp, f"r{rot}.pdf")
    real.save(out)
    doc = fitz.open(out)
    back = pdfannots.take(doc)
    check(f"{tag}: hepsi geri okundu", [a.to_dict() for a in back.get(0, [])] == [a.to_dict() for a in anns])
    check(f"{tag}: belgede açıklama kalmadı", not list(doc[0].annots()))

a0 = sample()[0]
pdf = PDFDocument(make("c.pdf"))
d0 = pdf._annotated_copy({0: [a0]}, ctx, real=True)
an = d0[0].first_annot
check("açıklama metni ve yazar yazıldı", an.info["content"] == a0.comment and an.info["title"] == "Ayşe", an.info)

# başka program taşırsa kendi verimiz yok sayılır
d0 = fitz.open("pdf", d0.tobytes())
pg = d0[0]
an = pg.first_annot
d0.xref_set_key(an.xref, "C", "[0 0 1]")
got = pdfannots.take(d0)[0]
check("başka programda değişen renk okunur", got[0].color.name() == "#0000ff" and len(got[0].rects) == 2, got[0].color.name())

# --- başka programların açıklamaları -------------------------------------------------------------------
for rot in (0, 90):
    d = fitz.open(make(f"f{rot}.pdf", rot))
    p = d[0]
    m = p.derotation_matrix
    q = p.search_for("birinci")[:2]
    h = p.add_highlight_annot(q)
    h.set_info(content="yorum", title="Ali")
    h.update()
    p.add_rect_annot(fitz.Rect(50, 300, 120, 340))
    c = p.add_circle_annot(fitz.Rect(150, 300, 220, 340))
    c.set_border(clouds=2)
    c.update()
    ln = p.add_line_annot(fitz.Point(50, 400), fitz.Point(150, 420))
    ln.set_line_ends(fitz.PDF_ANNOT_LE_NONE, fitz.PDF_ANNOT_LE_CLOSED_ARROW)
    ln.update()
    p.add_ink_annot([[(200, 200), (210, 220), (230, 210)]])
    p.add_freetext_annot(fitz.Rect(50, 450, 200, 480), "serbest metin")
    t = p.add_text_annot((300, 200), "üst not")
    t.set_info(title="Veli")
    t.update()
    lock = p.add_rect_annot(fitz.Rect(250, 450, 300, 480))
    lock.set_flags(lock.flags | fitz.PDF_ANNOT_IS_LOCKED)
    got = pdfannots.take(d)[0]
    kinds = [type(a).__name__ for a in got]
    check(f"{rot}°: yabancı açıklamalar çevrildi", kinds == ["HighlightAnnotation", "ShapeAnnotation", "LineAnnotation",
                                                             "InkAnnotation", "NoteAnnotation"], kinds)
    left = [a.type[1] for a in d[0].annots()]
    check(f"{rot}°: bulutlu, serbest metin ve kilitli yerinde kaldı", sorted(left) == ["Circle", "FreeText", "Square"], left)
    hl = got[0]
    want = [w for w in PDFDocument(make(f"w{rot}.pdf", rot)).words(0) if w[4] == "birinci"][:2]
    near = all(abs(r.center().x() - (w[0] + w[2]) / 2) < 3 and abs(r.center().y() - (w[1] + w[3]) / 2) < 5
               for r, w in zip(sorted(hl.rects, key=lambda r: (r.y(), r.x())), sorted(want, key=lambda w: (w[1], w[0]))))
    check(f"{rot}°: vurgu doğru yerde", near, (hl.rects, want))
    check(f"{rot}°: yorum ve yazar geldi", hl.comment == "yorum" and hl.author == "Ali")
    check(f"{rot}°: ok ucu geldi", got[2].arrow and not got[2].both)
d.close()

# yanıtlı not / yanıtlı vurgu
d = fitz.open(make("irt.pdf"))
p = d[0]
n1 = p.add_text_annot((100, 100), "soru")
n2 = p.add_text_annot((100, 100), "cevap")
n2.set_irt_xref(n1.xref)
h = p.add_highlight_annot(p.search_for("ikinci")[0])
h2 = p.add_text_annot((200, 200), "vurguya yanıt")
h2.set_irt_xref(h.xref)
got = pdfannots.take(d)[0]
check("yanıtlı not tek not oldu", len(got) == 1 and [r["text"] for r in got[0].replies] == ["cevap"], got)
check("yanıtlı vurgu yanıtıyla belgede kaldı", len(list(d[0].annots())) == 2)

# --- sıra kuralı -------------------------------------------------------------------------------------------
hl = HighlightAnnotation(QRectF(60, 90, 100, 14), QColor("#ffe94d"), 0.5)
far = HighlightAnnotation(QRectF(60, 300, 100, 14), QColor("#ffe94d"), 0.5)
line = LineAnnotation((60, 97), (160, 97), QColor("#ff0000"), 2)
check("üstüne içerik konmayan işaret açıklama olur", pdfannots.real_ones([hl, line, far]) == [True] * 3)
im = QImage(20, 20, QImage.Format.Format_RGB32)
im.fill(QColor("#00ff00"))
buf = QBuffer()
buf.open(QIODevice.OpenModeFlag.WriteOnly)
im.save(buf, "PNG")
pic = ImageAnnotation.from_dict(dict(ImageAnnotation(QRectF(90, 85, 30, 30), bytes(buf.data()), 1.0).to_dict()))
check("üstüne resim konan işaret içeriğe işlenir", pdfannots.real_ones([hl, pic, far]) == [False, False, True])
pix = PDFDocument(make("z.pdf"))._annotated_copy({0: [hl, pic]}, ctx, real=True)[0].get_pixmap()
check("resim vurgunun üstünde kalır", pix.pixel(105, 95) == (0, 255, 0), pix.pixel(105, 95))

# --- metin akışı ------------------------------------------------------------------------------------------------
W = PDFDocument(make("w.pdf")).words(0)
first = W[2]
rects = textsel.flow_rects(W, ((first[0] + first[2]) / 2, first[1] + 4), (W[8][2] - 2, W[8][1] + 4))
check("çok satırlı seçim: satır başına kutu", len(rects) == 2, rects)
check("kutular çakışmaz", rects[0].bottom() <= rects[1].top() + 0.01)
check("ters yönde sürükleme aynı seçim", textsel.flow_rects(W, (W[8][2] - 2, W[8][1] + 4), (first[0] + 2, first[1] + 4)) == rects)
check("yazıdan uzak nokta kelime bulmaz", textsel.nearest_word(W, 200, 500, 7) is None)
check("bölünen kelime birleşir", textsel.joined([(0, 0, 1, 1, "önem-", 0, 0, 0), (0, 2, 1, 3, "lidir", 0, 1, 0), (2, 2, 3, 3, "bu", 0, 1, 1)]) == "önemlidir bu")

# --- adres denetimi -----------------------------------------------------------------------------------------------
check("adres tamamlanır", normalize_uri("ornek.com.tr") == "https://ornek.com.tr" and normalize_uri("a@b.com") == "mailto:a@b.com"
      and normalize_uri("http://x.y/z") == "http://x.y/z")
check("tehlikeli adres reddedilir", normalize_uri("javascript:alert(1)") == "" and normalize_uri("file:///c:/x.exe") == ""
      and normalize_uri("iki kelime") == "")

# --- pencere --------------------------------------------------------------------------------------------------------
w = mw.MainWindow()
ini = QSettings(os.path.join(tmp, "a.ini"), QSettings.Format.IniFormat)
w.settings = ini
w.stamp_lib.settings = ini
w.sig_lib.settings = ini
workspace.configure(ini)
w.resize(1400, 900)
w.show()

src = make("belge.pdf", pages=3)
d = fitz.open(src)
p = d[0]
h = p.add_highlight_annot(p.search_for("birinci")[0])
h.update()
p.insert_link({"kind": fitz.LINK_GOTO, "page": 2, "from": fitz.Rect(60, 300, 160, 320), "to": fitz.Point(0, 0)})
p.insert_link({"kind": fitz.LINK_URI, "uri": "https://ornek.com.tr/a", "from": fitz.Rect(60, 340, 160, 360)})
src = os.path.join(tmp, "belge2.pdf")
d.save(src)
d.close()
w.open_paths([src])
pump(lambda: w.active_session is not None and w.view._pages)
s = w.active_session
check("açılışta vurgu işarete döndü", [type(a).__name__ for a in s.annotations[0]] == ["HighlightAnnotation"])
check("belge değişmiş sayılmaz", not w._is_dirty(s) and s.disk_current)
pump(ms=300)


def ev(kind, pt, btn=Qt.MouseButton.LeftButton, mods=Qt.KeyboardModifier.NoModifier):
    v = w.view
    pos = QPointF(v.mapFromScene(v.page_rect_in_scene(v.current_page()).topLeft() + pt)
                  if callable(getattr(v, "current_page", None)) else v.mapFromScene(v.page_rect_in_scene(0).topLeft() + pt))
    held = btn if kind != QEvent.Type.MouseButtonRelease else Qt.MouseButton.NoButton
    e = QMouseEvent(kind, pos, QPointF(v.viewport().mapToGlobal(pos.toPoint())), btn if kind != QEvent.Type.MouseMove
                    else Qt.MouseButton.NoButton, held, mods)
    {QEvent.Type.MouseButtonPress: v.mousePressEvent, QEvent.Type.MouseMove: v.mouseMoveEvent,
     QEvent.Type.MouseButtonRelease: v.mouseReleaseEvent}[kind](e)


def drag(a, b, mods=Qt.KeyboardModifier.NoModifier):
    ev(QEvent.Type.MouseButtonPress, a, mods=mods)
    ev(QEvent.Type.MouseMove, (a + b) / 2, mods=mods)
    ev(QEvent.Type.MouseMove, b, mods=mods)
    ev(QEvent.Type.MouseButtonRelease, b, mods=mods)
    app.processEvents()


WW = s.pdf.words(0)
mid = lambda k: QPointF((WW[k][0] + WW[k][2]) / 2, (WW[k][1] + WW[k][3]) / 2)  # noqa: E731
w._select_tool("highlight")
drag(mid(7), mid(15))
a = s.annotations[0][-1]
check("fareyle çok satırlı vurgu", isinstance(a, HighlightAnnotation) and len(a.rects) == 2 and a.style == "highlight",
      getattr(a, "rects", None))
w._select_tool("underline")
drag(mid(20), mid(22))
a = s.annotations[0][-1]
check("altını çiz aracı", a.style == "underline" and len(a.rects) == 1 and a.color == w.state.mark_color)
n = len(s.annotations[0])
drag(mid(20), mid(20))
check("tek tıklama işaret koymaz", len(s.annotations[0]) == n)
w._select_tool("highlight")
drag(mid(24), mid(26), Qt.KeyboardModifier.ShiftModifier)
a = s.annotations[0][-1]
check("Shift: düz bant", len(a.rects) == 1 and abs(a.rects[0].left() - mid(24).x()) < 1.5, a.rects)

# seçili işareti çubuktan düzenleme
w._select_tool("select")
gi = w.view.ann_item_map[id(a)]
gi.setSelected(True)
app.processEvents()
check("seçili vurgunun çubuğu açılır", w.prop_bar.isVisible() and w.prop_stack.currentIndex() == w._tool_pages["highlight"])
old_state = QColor(w.state.hl_color)
w._set_mark("hl_color", QColor("#9fdcff"))
check("renk işarete uygulandı, araç ayarı değişmedi", a.color.name() == "#9fdcff" and w.state.hl_color == old_state)
for v in (0.6, 0.7, 0.8):
    w._set_mark("hl_opacity", v)
check("sürgü tek geri alma adımı", a.opacity == 0.8)
s.undo_stack.undo()
check("geri al: opaklık", abs(a.opacity - 0.55) < 1e-6 and a.color.name() == "#9fdcff", a.opacity)
s.undo_stack.undo()
check("geri al: renk", a.color == old_state)
check("seçim korunur", w._sel_ann is a)
mw_marks.ask_note_text = lambda *_a, **_k: "Açıklama metni"
w.edit_mark_comment(a)
check("açıklama eklendi", a.comment == "Açıklama metni" and "Açıklama metni" in w.view.ann_item_map[id(a)].toolTip())
w.view.scene_obj.clearSelection()
app.processEvents()
w._set_mark("stroke_color", QColor("#2a9d5c"))
w._set_mark("line_dash", "dash")
w._set_mark("fill_color", None)
check("araç ayarı hatırlanır", ini.value("tools/stroke_color") == "#2a9d5c" and ini.value("tools/line_dash") == "dash")
w.state.stroke_color, w.state.line_dash = QColor("#000000"), ""
w._load_tool_settings()
check("araç ayarı geri yüklenir", w.state.stroke_color.name() == "#2a9d5c" and w.state.line_dash == "dash" and w.state.fill_color is None)
w._select_tool("rect")
drag(QPointF(200, 400), QPointF(280, 440))
check("dolgusuz dörtgen", s.annotations[0][-1].fill is None)
w._select_tool("line")
drag(QPointF(200, 460), QPointF(320, 500))
check("kesik çizgili ok", s.annotations[0][-1].dash == "dash" and s.annotations[0][-1].arrow)

# metin seç: hızlı işlemler
w._select_tool("copytext")
drag(mid(1), mid(9))
pump(lambda: w.text_bar.isVisible())
check("metin seç: akışla kopyalar", QApplication.clipboard().text().split() == [x[4] for x in WW[1:10]], QApplication.clipboard().text())
check("hızlı işlem çubuğu", w.text_bar.isVisible())
n = len(s.annotations[0])
w._mark_selection("strike")
check("seçimin üstü çizildi", len(s.annotations[0]) == n + 1 and s.annotations[0][-1].style == "strike" and not w.text_bar.isVisible())

# bağlantılar
w._select_tool("select")
opened = []
mw_marks.QDesktopServices.openUrl = staticmethod(lambda u: opened.append(u.toString()) or True)
w.ask_open_uri = lambda uri: True
w.goto_page(0)
pump(ms=300)
s.annotations[0] = s.annotations[0][:1]
w.view.refresh_page(0)
ev(QEvent.Type.MouseButtonPress, QPointF(100, 350))
ev(QEvent.Type.MouseButtonRelease, QPointF(100, 350))
check("web bağlantısı sorup açar", opened == ["https://ornek.com.tr/a"], opened)
w.follow_link(0, {"uri": "file:///c:/windows/x.exe"})
check("dosya bağlantısı açılmaz", len(opened) == 1)
ev(QEvent.Type.MouseButtonPress, QPointF(100, 310))
ev(QEvent.Type.MouseButtonRelease, QPointF(100, 310))
pump(lambda: s.current_page == 2, 2000)
check("sayfa bağlantısı gider", s.current_page == 2, s.current_page)
w.goto_page(0)
pump(ms=400)
w.ask_link = lambda *_a, **_k: dict(page=2, uri="")
w._select_tool("link")
drag(QPointF(200, 300), QPointF(300, 330))
ln = s.annotations[0][-1]
check("bağlantı aracı", isinstance(ln, LinkAnnotation) and ln.page == 2)
w._move_page(2, 0)
check("hedef sayfa taşınınca bağlantı izler", ln.page == 0, ln.page)
s.undo_stack.undo()
check("geri alınca hedef geri gelir", ln.page == 2, ln.page)
k = len(s.pdf.links(0))
w.remove_link(0, s.pdf.links(0)[0])
check("belgedeki bağlantı kaldırılır", len(s.pdf.links(0)) == k - 1)
s.undo_stack.undo()
check("kaldırma geri alınır", len(s.pdf.links(0)) == k)

# kaydet, yeniden aç
w._confirm_redactions = lambda *_a, **_k: True
marks = [a.to_dict() for a in s.annotations[0] if not isinstance(a, LinkAnnotation)]
check("yerinde kaydet", w.save_in_place(s) and s.disk_current)
d = fitz.open(src)
check("dosyada gerçek açıklama var", [a.type[1] for a in d[0].annots()] == ["Highlight"])
check("yeni bağlantı dosyada", len(d[0].get_links()) == k + 1)
back = pdfannots.take(d)
check("yeniden açınca işaret aynı", [a.to_dict() for a in back[0]] == marks)
d.close()
check("ikinci kayıt çoğaltmaz", w.save_in_place(s) and len(list(fitz.open(src)[0].annots())) == 1)
PDFDocument.real_annots = False
out = os.path.join(tmp, "gomulu.pdf")
s.pdf.export_pdf(out, s.annotations, w.font_ctx)
check("ayar kapalı: gömülü", not list(fitz.open(out)[0].annots()))
PDFDocument.real_annots = True

# küçük resimde işaret görünür
s.annotations[1] = [ShapeAnnotation(QRectF(50, 400, 300, 150), "rect", QColor("#ff0000"), None, 0, 1.0)]
th = s.pdf.thumb_image(1, 0.3)
check("küçük resim işareti gösterir", th.pixelColor(int(200 * 0.3), int(470 * 0.3)).name() == "#ff0000", th.pixelColor(60, 141).name())

# eski proje (bayraksız): belgenin kendi işaretleri kaybolmaz
s2 = w._open_path_as_session(src)
n0 = len(s2.annotations[0])
s2.load_project_dict(dict(annotations={"0": [sample()[1].to_dict()]}, rotations={}))
check("eski proje: belge işaretleri korunur", n0 == 1 and len(s2.annotations[0]) == 2)
s2.load_project_dict(dict(annots_taken=True, annotations={"0": [sample()[1].to_dict()]}, rotations={}))
check("yeni proje: listedeki işaretler geçerli", len(s2.annotations[0]) == 1)
old = Annotation.from_dict(dict(type="highlight", uid="x", rect=[1, 2, 30, 10], color="#ffffff00", opacity=0.4))
check("eski vurgu kaydı açılır", old.rects == [QRectF(1, 2, 30, 10)] and old.style == "highlight")

for x in w.sessions:
    x.dirty = False
    x.undo_stack.setClean()
print(f"\nOZET: {sum(ok)}/{len(ok)} gecti")
sys.stdout.flush()
os._exit(0 if all(ok) else 1)

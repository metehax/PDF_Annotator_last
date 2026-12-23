"""Ek araçlar: ölçüm, içindekiler düzenleme, not ve vurgu özeti, klasörde arama; işaretli dosyada artımlı dijital imza."""
import os
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

import pymupdf as fitz
from PySide6.QtCore import QEvent, QPointF, QRectF, QSettings, Qt
from PySide6.QtGui import QColor, QMouseEvent
from PySide6.QtWidgets import QApplication

import digisign
import foldersearch
import main_window as mw
import notesummary
import outline
import workspace
from fonts import register_app_fonts
from models import (Annotation, HighlightAnnotation, MeasureAnnotation, NoteAnnotation, PT_MM, tr_number)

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


def make(name, lines, pages=3, folder=tmp):
    doc = fitz.open()
    for i in range(pages):
        p = doc.new_page(width=420, height=600)
        p.insert_text((60, 60), f"Bolum {i + 1}", fontsize=22)
        for k, t in enumerate(lines):
            p.insert_text((60, 100 + k * 18), t, fontsize=12)
    path = os.path.join(folder, name)
    doc.save(path)
    doc.close()
    return path


# -- ölçüm: hesap -----------------------------------------------------------
check("sayı biçimi", [tr_number(x) for x in (1234.5, 2, 0.126, 1000000)] == ["1.234,5", "2", "0,13", "1.000.000"],
      [tr_number(x) for x in (1234.5, 2, 0.126, 1000000)])
line = MeasureAnnotation([(0, 0), (72, 0)], QColor("#1d72c2"), PT_MM, "cm")
check("1 inç = 2,54 cm", line.label() == "2,54 cm", line.label())
line.ratio, line.unit = PT_MM * 100, "m"
check("1:100 ölçekte 2,54 m", line.label() == "2,54 m", line.label())
sq = MeasureAnnotation([(0, 0), (72, 0), (72, 72), (0, 72)], QColor("#1d72c2"), PT_MM * 100, "m", True)
check("kare alanı", sq.label().startswith("6,45 m²") and "10,16 m" in sq.label(), sq.label())
back = Annotation.from_dict(sq.to_dict())
check("ölçüm projeye yazılıp okunur", back.to_dict() == sq.to_dict())

# -- içindekiler: işlemler --------------------------------------------------
T = [[1, "A", 1, None], [2, "A1", 1, None], [2, "A2", 2, None], [1, "B", 3, None]]
names = lambda t: [(e[0], e[1]) for e in t]  # noqa: E731
check("ekleme sayfa sırasına girer", names(outline.add(T, "X", 2)[0])[3] == (2, "X"))
check("silinen başlığın altındakiler yükselir", names(outline.remove(T, 0)[0]) == [(1, "A1"), (1, "A2"), (1, "B")])
check("dalıyla silme", names(outline.remove(T, 0, True)[0]) == [(1, "B")])
check("dal aşağı taşınır", names(outline.move(T, 0, 1)[0]) == [(1, "B"), (1, "A"), (2, "A1"), (2, "A2")] and outline.move(T, 0, 1)[1] == 1)
check("dal yukarı taşınır", names(outline.move(T, 3, -1)[0])[0] == (1, "B"))
check("uçta taşıma bir şey yapmaz", outline.move(T, 0, -1)[0] is T and outline.move(T, 2, 1)[0] is T)
check("alt başlık yapılır", names(outline.indent(T, 3, 1)[0])[3] == (2, "B"))
check("ilk başlık içeri alınamaz", outline.indent(T, 0, 1)[0] is T)
check("düzey atlaması düzeltilir", names(outline.fix_levels([[3, "a", 1], [4, "b", 1], [9, "c", 1]])) == [(1, "a"), (2, "b"), (3, "c")])
check("işlemler özgün listeyi bozmaz", names(T) == [(1, "A"), (2, "A1"), (2, "A2"), (1, "B")])

# -- klasörde arama: çekirdek ------------------------------------------------
root = os.path.join(tmp, "klasor")
os.makedirs(os.path.join(root, "alt"))
make("sozlesme.pdf", ["Kira sozlesmesi 2024", "ev evrak evrak", "Depozito iki kira bedelidir"], 2, root)
make("baska.pdf", ["Ilgisiz metin"], 1, root)
make("alttaki.pdf", ["KIRA bedeli artti"], 1, os.path.join(root, "alt"))
with open(os.path.join(root, "not.txt"), "w", encoding="utf-8") as f:
    f.write("Işık ılık İSTANBUL şehri kira")
with open(os.path.join(root, "bozuk.pdf"), "wb") as f:
    f.write(b"pdf degil")
sc = fitz.open()
pg = sc.new_page()
pg.draw_rect(fitz.Rect(50, 50, 200, 200), fill=(0, 0, 0))
sc.save(os.path.join(root, "taranmis.pdf"))
sc.close()
O = foldersearch.Options


def run(q, **kw):
    out = {}
    foldersearch.search(root, q, O(**kw), lambda i, n, r: out.__setitem__(os.path.basename(r.path), r))
    return out


r = run("kira")
check("büyük küçük harf ayrılmaz, alt klasöre bakılır", {k for k, v in r.items() if v.hits} == {"sozlesme.pdf", "alttaki.pdf", "not.txt"},
      {k: v.count for k, v in r.items()})
check("eşleşme sayısı sayfalar toplamı", r["sozlesme.pdf"].count == 4 and [h.page for h in r["sozlesme.pdf"].hits] == [0, 1], r["sozlesme.pdf"].count)
h = r["sozlesme.pdf"].hits[0]
check("parçadaki yer doğru", h.snippet[h.start:h.start + h.length].lower() == "kira", h)
check("bozuk dosya bildirilir", bool(r["bozuk.pdf"].error))
check("taranmış sayfa bildirilir", r["taranmis.pdf"].unread_pages == 1)
check("alt klasör kapatılır", "alttaki.pdf" not in run("kira", subfolders=False))
check("tam kelime", run("ev", whole_word=True)["sozlesme.pdf"].count == 2 and run("ev")["sozlesme.pdf"].count == 6)
check("ayrı sözcükler aynı sayfada", run("depozito 2024", all_words=True)["sozlesme.pdf"].hits and not run("depozito 2024")["sozlesme.pdf"].hits)
check("Türkçe İ ve I", run("istanbul")["not.txt"].hits and run("IŞIK")["not.txt"].hits)
check("Türkçe harf ayırmadan", run("isik sehri", plain_letters=True, all_words=True)["not.txt"].hits and not run("sehri")["not.txt"].hits)
check("satır sonunda bölünen kelime birleşir", foldersearch.squeeze("söz-\nleşme  ve\nek") == "sözleşme ve ek", foldersearch.squeeze("söz-\nleşme  ve\nek"))

# -- pencere -----------------------------------------------------------------
ini = os.path.join(tmp, "ayar.ini")
w = mw.MainWindow()
w.settings = QSettings(ini, QSettings.Format.IniFormat)
w.stamp_lib.settings = w.sig_lib.settings = w.settings
workspace.configure(w.settings)
w.auto_ocr_kick = lambda *a, **k: None
w.show_report = lambda *a, **k: None
w.resize(1100, 760)
w.show()
path = make("belge.pdf", ["Birinci satir onemli kelime", "Ikinci satir burada", "Ucuncu satir"])
w.open_paths([path], to_editor=True)
pump(lambda: w.active_session is not None)
s = w.active_session
w.goto_page(0)
pump(ms=300)


def mouse(kind, x, y, buttons=Qt.MouseButton.LeftButton, mods=Qt.KeyboardModifier.NoModifier):
    v = w.view
    page = v._pages[s.current_page]
    pos = QPointF(v.mapFromScene(page.mapToScene(QPointF(x, y))))
    glob = QPointF(v.viewport().mapToGlobal(pos.toPoint()))
    btn = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
    e = QMouseEvent(kind, pos, glob, btn, buttons, mods)
    {QEvent.Type.MouseButtonPress: v.mousePressEvent, QEvent.Type.MouseMove: v.mouseMoveEvent,
     QEvent.Type.MouseButtonRelease: v.mouseReleaseEvent, QEvent.Type.MouseButtonDblClick: v.mouseDoubleClickEvent}[kind](e)
    app.processEvents()


def drag(x0, y0, x1, y1):
    mouse(QEvent.Type.MouseButtonPress, x0, y0)
    mouse(QEvent.Type.MouseMove, (x0 + x1) / 2, (y0 + y1) / 2)
    mouse(QEvent.Type.MouseMove, x1, y1)
    mouse(QEvent.Type.MouseButtonRelease, x1, y1, Qt.MouseButton.NoButton)


def click(x, y):
    mouse(QEvent.Type.MouseButtonPress, x, y)
    mouse(QEvent.Type.MouseButtonRelease, x, y, Qt.MouseButton.NoButton)


def measures():
    return [a for a in s.annotations.get(0, []) if isinstance(a, MeasureAnnotation)]


w._tool_shortcut("measure")
check("Ölç aracı seçilir", w.state.tool == "measure")
drag(60, 250, 204, 250)
check("sürükleyince uzunluk ölçülür", len(measures()) == 1 and abs(measures()[0].length_pt() - 144) < 2, [m.label() for m in measures()])
w.ask_real_length = lambda: (10.0, "m")
w.btn_calibrate.setChecked(True)
drag(60, 300, 260, 300)
check("kalibrasyon işaret bırakmaz", len(measures()) == 1)
check("ölçek bulundu", abs(w.state.measure_ratio - 10000 / 200) < 1 and w.state.measure_unit == "m", w.state.measure_ratio)
check("var olan ölçüm yeni ölçeğe geçti", measures()[0].unit == "m" and abs(measures()[0].length_pt() * measures()[0].ratio / 1000 - 7.2) < 0.15,
      measures()[0].label())
s.undo_stack.undo()
check("ölçek değişikliği geri alınır", measures()[0].unit == "cm", measures()[0].label())
s.undo_stack.redo()
w._set_measure_kind("area")
for p in ((60, 350), (160, 350), (160, 450)):
    click(*p)
check("köşeler birikir", len(w.view._poly) == 3)
mouse(QEvent.Type.MouseButtonDblClick, 60, 450)
click_area = [m for m in measures() if m.closed]
check("çift tıkla alan biter", len(click_area) == 1 and not w.view._poly, [m.points for m in click_area])
click(200, 350); click(300, 350); click(300, 400); click(200, 351)
check("ilk köşeye tıklayınca biter", len([m for m in measures() if m.closed]) == 2)
click(200, 450)
check("yarım çizim bırakılır", w.view.cancel_polygon() and not w.view._poly)
check("araç değişince yarım çizim silinir", (click(200, 450), w._tool_shortcut("select"), not w.view._poly)[-1])
out = os.path.join(tmp, "olcum.pdf")
s.pdf.export_pdf(out, s.annotations, w.font_ctx)
with fitz.open(out) as d:
    check("ölçüm çıktıda görünür", "m²" in d[0].get_text(), d[0].get_text()[-120:])
rot = MeasureAnnotation([(60, 60), (200, 60)], QColor("#1d72c2"))
for angle in (90, 180, 270):
    d = fitz.open()
    p = d.new_page(width=420, height=600)
    p.set_rotation(angle)
    from models import upright_page
    with upright_page(p) as pl:
        rot.apply_to_page(p, w.font_ctx, pl)
    b = [fitz.Rect(x[:4]) * p.rotation_matrix for x in p.get_text("words")]
    r0 = fitz.Rect(b[0]) | b[-1] if b else fitz.Rect()
    check(f"dönük sayfada etiket yerinde ({angle})", b and abs((r0.x0 + r0.x1) / 2 - 130) < 4 and abs((r0.y0 + r0.y1) / 2 - 60) < 5, r0)
    d.close()

# -- içindekiler: pencere -----------------------------------------------------
toc = lambda: [(e[0], e[1], e[2]) for e in w._toc()]  # noqa: E731
asked = []
w.ask_toc_title = lambda sug: asked.append(sug) or sug
w.goto_page(1)
w.toc_add()
check("öneri sayfanın başlığı", asked == ["Bolum 2"], asked)
check("yer imi eklendi", toc() == [(1, "Bolum 2", 2)], toc())
check("belge kaydedilmemiş sayılır", w._is_dirty(s))
w.goto_page(0)
w.toc_add()
w.goto_page(2)
w.toc_add()
check("sayfa sırasına girdi", [t[1] for t in toc()] == ["Bolum 1", "Bolum 2", "Bolum 3"], toc())
w._select_toc(1)
w._toc_buttons["in"].click()
check("alt başlık yapıldı", toc()[1] == (2, "Bolum 2", 2), toc())
item = w.toc_tree.currentItem()
check("seçim korunur", item is not None and item.text(0) == "Bolum 2")
item.setText(0, "  Yeni   ad ")
pump(lambda: toc()[1][1] == "Yeni ad", 1500)
check("yeniden adlandırıldı", toc()[1][1] == "Yeni ad", toc())
s.undo_stack.undo()
check("adlandırma geri alındı", toc()[1][1] == "Bolum 2" and w.toc_tree.topLevelItem(0).child(0).text(0) == "Bolum 2", toc())
s.undo_stack.redo()
w._select_toc(2)
w._toc_buttons["del"].click()
check("yer imi silindi", len(toc()) == 2, toc())
w.save_in_place(s)
with fitz.open(path) as d:
    check("içindekiler dosyaya yazıldı", [e[:3] for e in d.get_toc()] == [[1, "Bolum 1", 1], [2, "Yeni ad", 2]], d.get_toc())
w.ask_replace_toc = lambda n: True
w.toc_from_headings()
check("başlıklardan içindekiler", [t[1] for t in toc()] == ["Bolum 1", "Bolum 2", "Bolum 3"], toc())
s.undo_stack.undo()
check("tek adımda geri alınır", len(toc()) == 2)

# -- özet ---------------------------------------------------------------------
hl = HighlightAnnotation(QRectF(60, 90, 160, 14), QColor("#ffe94d"), 0.55)
hl.comment, hl.author = "Buna bakılacak <b>", "Ayşe"
s.annotations[0] = [NoteAnnotation(300, 200, "Sayfa notu", QColor("#ffd23f"), "Ali"), hl]
s.annotations[1] = [HighlightAnnotation(QRectF(60, 108, 120, 14), QColor("#7fdc6a"), 1.0, style="strike"),
                    HighlightAnnotation(QRectF(60, 400, 90, 14), QColor("#ff9ccb"), 1.0)]
items = notesummary.collect(s.annotations, s.pdf.words)
check("özet sayfa ve yükseklik sırasında", [(i.page, i.kind) for i in items] == [(0, "highlight"), (0, "note"), (1, "strike"), (1, "highlight")],
      [(i.page, i.kind) for i in items])
check("vurgulanan yazı alındı", "Birinci satir" in items[0].text and "Ikinci" in items[2].text, [i.text for i in items])
check("renk adları", [i.color_name for i in items] == ["Sarı", "Sarı", "Yeşil", "Pembe"], [i.color_name for i in items])
md, tx, ht = notesummary.to_markdown(items, "Belge"), notesummary.to_text(items, "Belge"), notesummary.to_html(items, "Belge")
check("markdown", "## Sayfa 1" in md and "~~Ikinci" in md and "\\<b\\>" in md, md)
check("altı boş işaret söylenir", all("okunabilir yazı yok" in x for x in (md, tx, ht)))
check("html kaçışları", "&lt;b&gt;" in ht and "<b>" not in ht)
for ext in ("docx", "pdf", "md", "html", "txt"):
    p = os.path.join(tmp, "ozet." + ext)
    notesummary.export(items, "Belge özeti", p)
    text = ""
    if ext == "docx":
        import docx
        dd = docx.Document(p)
        text = "\n".join(x.text for x in dd.paragraphs)
        check("word'de vurgu rengi", any(r.font.highlight_color is not None for x in dd.paragraphs for r in x.runs))
    elif ext == "pdf":
        with fitz.open(p) as d:
            text = "".join(x.get_text() for x in d)
    else:
        text = open(p, encoding="utf-8").read()
    check(f"{ext} çıktısı", "Birinci" in text and "Ayşe" in text and "Sayfa notu" in text, text[:200])
check("yarım dosya kalmaz", not [f for f in os.listdir(tmp) if f.endswith(".part")])
w.open_summary()
dlg = w._summary_dialog
check("pencere hepsini gösterir", len(dlg.chosen()) == 4)
dlg.checks["note"].setChecked(False)
dlg.cb_color.setCurrentText("Sarı")
check("süzgeç", [i.kind for i in dlg.chosen()] == ["highlight"])
dlg._go(type("U", (), {"toString": lambda self: "sayfa:1"})())
check("sayfa başlığı belgeye götürür", s.current_page == 1, s.current_page)
w._toast_saved = lambda *a, **k: None
dlg.save(os.path.join(tmp, "pencere.md"))
check("pencereden kaydedilir", "Birinci" in open(os.path.join(tmp, "pencere.md"), encoding="utf-8").read())
dlg.close()

# -- klasörde arama: pencere -----------------------------------------------------
w.open_folder_search()
fd = w._folder_search
fd.root.setText(root)
fd.query.setText("kira")
fd.start()
pump(lambda: fd._task is None, 8000)
check("arama biter", fd._task is None and fd.tree.topLevelItemCount() == 3, fd.info.text())
check("okunamayanlar söylenir", "taranmış" in fd.info.text() and "okunamadı" in fd.info.text(), fd.info.text())
row = next(fd.tree.topLevelItem(i) for i in range(3) if "sozlesme" in fd.tree.topLevelItem(i).text(0))
fd._open(row.child(1))
pump(lambda: w.active_session.title.startswith("sozlesme") and len(w._search_flat) == 4, 6000)
check("sonuç ilgili sayfada açılır", w.active_session.title.startswith("sozlesme") and w.active_session.current_page == 1,
      (w.active_session.title, w.active_session.current_page))
check("aranan söz işaretlenir", len(w._search_flat) == 4 and w._search_flat[w._search_pos][0] == 1, (w._search_flat, w._search_pos))
fd.query.setText("a")
fd.start()
check("tek harf aranmaz", fd._task is None)
fd.close()

# -- işaretli dosyada dijital imza ---------------------------------------------------
pfx = os.path.join(tmp, "deneme.pfx")
digisign.create_self_signed(pfx, "Deneme Kisi", "1234")
sp = make("imza.pdf", ["Imzalanacak metin"], 1)
w.open_paths([sp], to_editor=True)
pump(lambda: w.active_session.title.startswith("imza"))
s2 = w.active_session
from models import AddAnnotationCommand
s2.undo_stack.push(AddAnnotationCommand(s2, 0, HighlightAnnotation(QRectF(60, 90, 100, 14), QColor("#ffe94d"), 0.5),
                                        on_change=w._on_session_change))
w.save_in_place(s2)
signed = os.path.join(tmp, "imzali.pdf")
w.ask_digital_sign = lambda fields: dict(out=signed, pfx=pfx, password="1234", mode="hidden", field=None, reason="", location="")
w.sign_digitally()
check("imzalandı", os.path.exists(signed))
raw, sig = open(sp, "rb").read(), open(signed, "rb").read()
check("kaydedilmiş dosya artımlı imzalandı", sig.startswith(raw), (len(raw), len(sig)))
rep = digisign.verify_pdf(signed)
check("imza geçerli", len(rep) == 1 and rep[0].intact and rep[0].valid, rep)
with fitz.open(signed) as d:
    n_marks = sum(1 for a in d[0].annots() if a.type[1] == "Highlight")
check("işaret imzalı dosyada bir kez var", n_marks == 1, n_marks)
w.open_paths([signed], to_editor=True)
pump(lambda: w.active_session.title.startswith("imzali"))
s3 = w.active_session
check("imzalı dosyada işaret okunur", sum(len(v) for v in s3.annotations.values()) == 1, s3.annotations)
again = os.path.join(tmp, "imzali2.pdf")
w.ask_digital_sign = lambda fields: dict(out=again, pfx=pfx, password="1234", mode="hidden", field=None, reason="", location="")
w.sign_digitally()
check("ikinci imza öncekini bozmaz", open(again, "rb").read().startswith(sig) and len(digisign.verify_pdf(again)) == 2)

for x in list(w.sessions):
    x.undo_stack.setClean()
    x.dirty = False
w.close()
print(f"OZET: {sum(ok)}/{len(ok)} gecti")
sys.stdout.flush()
sys.exit(0 if all(ok) else 1)

import os, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))
os.chdir(ROOT)
import fitz

tmp = tempfile.mkdtemp(prefix="d1_")
ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))


def make(path, pages, rotate=0):
    d = fitz.open()
    for lines in pages:
        p = d.new_page()
        y = 80
        for ln in lines:
            p.insert_text((72, y), ln, fontsize=12)
            y += 20
        if rotate:
            p.set_rotation(rotate)
    d.save(path)
    d.close()


A = os.path.join(tmp, "eski.pdf")
B = os.path.join(tmp, "yeni.pdf")
make(A, [["Sozlesme Metni", "Taraflar su sekilde anlasti.", "Bedel 1000 TL olarak belirlendi.", "Bu satir silinecek."],
         ["Ikinci sayfa baslik", "Teslim suresi 30 gun.", "Son satir ayni."]])
make(B, [["Sozlesme Metni", "Taraflar su sekilde anlasti.", "Yeni eklenen madde burada.", "Bedel 2500 TL olarak belirlendi."],
         ["Ikinci sayfa baslik", "Teslim suresi 30 gun.", "Son satir ayni.", "Ek not: gizlilik gecerlidir."]])

import verdiff

# ---- çekirdek
def cmp(p, q, **kw):
    return verdiff.compare(verdiff.load(fitz.open(p)), verdiff.load(fitz.open(q)), **kw)


def page(c, side):
    return c.where(side)[0]


res = cmp(A, B)
info = [(c.kind, c.old, c.new) for c in res.changes]
check("1000->2500 yalnız o kelime", ("change", "1000", "2500") in info, info)
check("silinen satır", any(c.kind == "del" and "silinecek" in c.old for c in res.changes), info)
check("eklenen satır (s1)", any(c.kind == "add" and c.new == "Yeni eklenen madde burada." and page(c, "b") == 0 for c in res.changes), info)
check("eklenen satır (s2)", any(c.kind == "add" and "gizlilik" in c.new and page(c, "b") == 1 for c in res.changes), info)
check("silmede ve eklemede karşı tarafta bakılacak yer", all(c.where("a") and c.where("b") for c in res.changes))
check("aynı belge -> fark yok, uyarı yok", not cmp(A, A).changes and not cmp(A, A).notes)
# büyük/küçük harf
C = os.path.join(tmp, "buyuk.pdf")
make(C, [["SOZLESME METNI", "Taraflar su sekilde anlasti.", "Bedel 1000 TL olarak belirlendi.", "Bu satir silinecek."],
         ["Ikinci sayfa baslik", "Teslim suresi 30 gun.", "Son satir ayni."]])
check("harf duyarlı: fark var", len(cmp(A, C).changes) >= 1)
rc = cmp(A, C, ignore_case=True)
check("harf yok say: yazı farkı yok, durum uyarıda yazıyor", not [c for c in rc.changes if c.kind != "visual"]
      and rc.folded and any("yok sayıldı" in n for n in rc.notes), [(c.kind, c.old, c.new) for c in rc.changes])
check("fold: Türkçe i/I ve İ/ı", verdiff.fold("İMZA ISO Işık") == verdiff.fold("imza iso ışık"))
# metinsiz belge: sessizce "fark yok" denmez
E = os.path.join(tmp, "resim.pdf")
pm = fitz.open(A)[0].get_pixmap(dpi=60)
d = fitz.open(); d.new_page().insert_image(fitz.Rect(0, 0, 595, 842), pixmap=pm); d.save(E); d.close()
re_ = cmp(E, B)
check("yazısı seçilemeyen sayfa bildirilir", re_.scanned == 1 and any("yazı bulunamadı" in n for n in re_.notes), re_.notes)
try:
    cmp(A, B, cancelled=lambda: True)
    check("iptal", False)
except verdiff.Stopped:
    check("iptal", True)
# döndürülmüş sayfa: kutular görünen sayfada, yazının üstünde
R, R2 = os.path.join(tmp, "don.pdf"), os.path.join(tmp, "don2.pdf")
make(R, [["Dondurulmus sayfa metni burada", "ikinci satir"]], rotate=90)
make(R2, [["Dondurulmus sayfa yazisi burada", "ikinci satir"]], rotate=90)
rr = cmp(R, R2)
c0 = next(c for c in rr.changes if c.kind == "change")
box = c0.b[0][1]
pg = verdiff.load(fitz.open(R2))[0]
pm = pg.get_pixmap(clip=box, alpha=False)
dark = sum(1 for i in range(0, len(pm.samples), pm.n) if pm.samples[i] < 100)
check("döndürülmüş sayfada kutu yazının üstünde", (c0.old, c0.new) == ("metni", "yazisi") and box in pg.rect and dark > 5, (box, dark))

# ---- arayüz + rapor
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
import main_window as mw
import workspace
from ui import verdiffui

app = QApplication.instance() or QApplication(sys.argv)
w = mw.MainWindow()
w.settings = QSettings(os.path.join(tmp, "t.ini"), QSettings.Format.IniFormat)
workspace.configure(w.settings)
w.show()


def pump(until, limit=20):
    t0 = time.time()
    while time.time() - t0 < limit:
        app.processEvents()
        if until():
            return True
        time.sleep(0.01)
    return False


w.open_paths([A, C])
w.ask_versions = lambda old, new: (A, C)
w.compare_versions()
check("pencere açıldı", pump(lambda: w._diff_windows))
win = w._diff_windows[0]
n = len(win.res.changes)
win.chk_case.setChecked(True)
check("kutu: büyük/küçük harf yok sayılarak yeniden karşılaştırılır", n >= 1 and pump(lambda: win.res.folded) and win.chk_case.isChecked()
      and not [c for c in win.res.changes if c.kind != "visual"])
win.chk_case.setChecked(False)
check("kutu geri açılınca farklar döner", pump(lambda: not win.res.folded) and len(win.res.changes) == n)
out_html, out_pdf = os.path.join(tmp, "rapor.html"), os.path.join(tmp, "rapor.pdf")
win.ask_path = lambda default: out_html
win.save_report()
win.ask_path = lambda default: out_pdf
win.save_report()
check("rapor: HTML ve PDF yazılır", os.path.getsize(out_html) > 500 and fitz.open(out_pdf).page_count >= 2)
X1, X2 = os.path.join(tmp, "x1.pdf"), os.path.join(tmp, "x2.pdf")
make(X1, [["Merhaba dunya.", "Sabit satir."]])
make(X2, [["Merhaba <script>alert(1)</script> & dunya.", "Sabit satir."]])
rep = verdiffui.report_html("eski <v1>.pdf", "yeni & v2.pdf", cmp(X1, X2))
check("rapor: belge metni ve adları kaçışlı", "<script>" not in rep and "&lt;script&gt;" in rep and "eski &lt;v1&gt;.pdf" in rep and "yeni &amp; v2.pdf" in rep)
rep = verdiffui.report_html("a", "b", res)
check("rapor: eski | yeni sütunları ve tür adları", ">Eski<" in rep and ">Yeni<" in rep and all(t in rep for t in ("Eklendi", "Silindi", "Değişti")))
check("rapor: fark yoksa tablo yok", "<table" not in verdiffui.report_html("a", "b", cmp(A, A)))

print(f"\nOZET: {sum(ok)}/{len(ok)} gecti")
sys.stdout.flush()
for x in w.sessions:
    x.dirty = False
    x.undo_stack.setClean()
win.close()
w.close()
os._exit(0 if all(ok) else 1)

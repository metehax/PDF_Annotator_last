"""Güven denetimi: çökme kurtarması (gerçekten öldürülen süreç), kaydetme bozulmazlığı ve imza kurcalama."""
import os, sys, subprocess, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))
os.chdir(ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "windows")
CHILD = len(sys.argv) > 2 and sys.argv[1] == "--cocuk"
tmp = sys.argv[2] if CHILD else tempfile.mkdtemp(prefix="guven_")
os.environ["PDF_ANNOTATOR_WORKSPACE"] = os.path.join(tmp, "calisma")
os.environ["PDF_ANNOTATOR_SETTINGS"] = os.path.join(tmp, "cocuk.ini" if CHILD else "ayar.ini")
import pymupdf as fitz
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QUndoCommand
from PySide6.QtWidgets import QApplication, QMessageBox

import digisign
import main_window as mw
import workspace as ws
from models import AddAnnotationCommand, HighlightAnnotation, RedactionAnnotation

ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))


app = QApplication.instance() or QApplication(sys.argv)


def pump(ms=100):
    t = time.time()
    while time.time() - t < ms / 1000:
        app.processEvents(); time.sleep(0.005)


def make(name, pages=2, text="GIZLI 12345"):
    p = os.path.join(tmp, name)
    with fitz.open() as d:
        for i in range(pages):
            d.new_page(width=400, height=500).insert_text((60, 100), f"{text} s{i + 1}")
        d.save(p)
    return p


def mark(w, s, x):
    s.undo_stack.push(AddAnnotationCommand(s, 0, HighlightAnnotation(QRectF(x, 90, 50, 14), QColor("#ffe94d"), 0.5),
                                           on_change=w._on_session_change))


def window():
    w = mw.MainWindow()
    w.resize(1000, 700); w.show(); pump()
    return w


def xs(proj):
    return [round(a["rect"][0]) if isinstance(a.get("rect"), (list, tuple)) else a for a in proj["annotations"]["0"]]


if CHILD:                                   # belgeyi aç, işaretle, yedek al, sonra kapanmadan öldürülmeyi bekle
    w = window()
    w.open_paths([sys.argv[3]], to_editor=True); pump()
    mark(w, w.active_session, 60)
    w._autosave_drafts()
    print("HAZIR", flush=True)
    time.sleep(60)
    os._exit(0)

# ====================== çökme kurtarması ======================
SRC = make("belge.pdf")
raw = open(SRC, "rb").read()
p = subprocess.Popen([sys.executable, "-u", os.path.abspath(__file__), "--cocuk", tmp, SRC], stdout=subprocess.PIPE)
line = p.stdout.readline().decode("utf-8", "replace")
while line and "HAZIR" not in line:
    line = p.stdout.readline().decode("utf-8", "replace")
p.kill(); p.wait()
check("çöken süreçten taslak kaldı", len(ws.list_drafts()) == 1)
check("çökme özgün dosyaya dokunmadı", open(SRC, "rb").read() == raw)

w = window()
w.check_recovery(decide=lambda ds: "restore"); pump()
s = w.active_session
check("yeni açılışta işaret geri geldi", s is not None and len(s.annotations[0]) == 1 and w._is_dirty(s))
check("kurtarılan belge pencereye bağlı", getattr(s, "window", None) is w)
errors = []
hook, sys.excepthook = sys.excepthook, lambda *a: errors.append(a[1])
try:
    w._delete_page(1); pump(200)
    n_del = s.pdf.page_count
    s.undo_stack.undo(); pump(200)
except Exception as ex:
    errors.append(ex); n_del = -1
sys.excepthook = hook
check("kurtarılan belgede sayfa silme ve geri alma çalışır", not errors and n_del == 1 and s.pdf.page_count == 2, errors or n_del)
check("kurtarılan belge kaydedilir, taslak silinir", w.save_in_place(s) and ws.list_drafts() == [])


def draft():
    w._autosave_drafts()
    return ws.read_draft(s.draft_id)[1]


mark(w, s, 100); mark(w, s, 160)
first = draft()
s.undo_stack.undo(); mark(w, s, 260)        # yığın sırası aynı, içerik farklı
check("geri al + yeni işaret: yedek güncellenir", str(xs(draft())) != str(xs(first)))
before = os.path.getmtime(os.path.join(ws.recovery_dir(), s.draft_id + ".json"))
pump(50); w._autosave_drafts()
check("değişiklik yoksa yedek yeniden yazılmaz",
      os.path.getmtime(os.path.join(ws.recovery_dir(), s.draft_id + ".json")) == before)
with s.pdf.lock:
    s.pdf.doc[1].insert_text((60, 200), "YIGINSIZ")
w._mark_dirty(s); w._autosave_drafts()
with fitz.open("pdf", ws.read_draft(s.draft_id)[0]) as d:
    check("geri alma yığınına girmeyen değişiklik de yedeklenir", "YIGINSIZ" in d[1].get_text())


class Merge(QUndoCommand):
    def id(self): return 77
    def mergeWith(self, _o): return True


s.undo_stack.push(Merge()); r0 = getattr(s, "edit_rev", 0); s.undo_stack.push(Merge())
check("birleşen komut da değişiklik sayılır", getattr(s, "edit_rev", 0) > r0)

# ====================== kaydetme bozulmazlığı ======================
boxes = []
crit, QMessageBox.critical = QMessageBox.critical, staticmethod(lambda *a, **k: boxes.append(a[2]))
raw = open(SRC, "rb").read()
real_replace = os.replace


def broken(a, b):
    if str(b) == s.path:
        raise PermissionError("dosya kullanımda")
    return real_replace(a, b)


os.replace = broken
res = w.save_in_place(s)
os.replace = real_replace
check("kaydedilemeyince: söylenir, belge değişmiş kalır", res is False and len(boxes) == 1 and w._is_dirty(s), boxes)
check("kaydedilemeyince: özgün dosya aynı, geçici dosya yok",
      open(SRC, "rb").read() == raw and not [f for f in os.listdir(tmp) if "kaydediliyor" in f or f.endswith(".part")])
check("kaydedilemeyince: kurtarma yedeği durur", len(ws.list_drafts()) == 1)
export = s.pdf.export_pdf


def half(out, *a, **k):
    open(out, "wb").write(b"%PDF-yarim")
    raise OSError("disk dolu")


s.pdf.export_pdf = half
w.save_in_place(s)
s.pdf.export_pdf = export
check("disk dolunca: özgün dosya aynı, yarım dosya kalmaz",
      open(SRC, "rb").read() == raw and not [f for f in os.listdir(tmp) if "kaydediliyor" in f])
QMessageBox.critical = crit
n = len(s.annotations[0])
check("sonra kaydedilir", w.save_in_place(s) and not w._is_dirty(s))
with fitz.open(SRC) as d:
    check("dosyadaki işaret sayısı doğru", sum(1 for _ in d[0].annots()) == n)

# ====================== sansür: kaydet yolu ======================
RED = make("sansur.pdf", 1)
w.open_paths([RED], to_editor=True); pump()
r = w.active_session
w._confirm_redactions = lambda *a, **k: True
r.undo_stack.push(AddAnnotationCommand(r, 0, RedactionAnnotation(QRectF(50, 85, 200, 22), QColor("#000000")), on_change=w._on_session_change))
check("sansürlü belge kaydedildi", w.save_in_place(r))
data = open(RED, "rb").read()
with fitz.open(RED) as d:
    streams = b"".join(d.xref_stream(x) or b"" for x in range(1, d.xref_length()) if d.xref_is_stream(x))
    left = d[0].get_text()
check("sansürlenen yazı dosyanın hiçbir yerinde yok",
      "12345" not in left and b"12345" not in data and b"12345" not in streams and b"12345".hex().encode() not in streams)

# ====================== dijital imza ======================
pfx = os.path.join(tmp, "k.pfx")
digisign.create_self_signed(pfx, "Deneme", "1234")
plain, signed = make("imza.pdf"), os.path.join(tmp, "imzali.pdf")
digisign.sign_pdf(plain, signed, pfx, "1234", new_box=(0, (50, 300, 200, 360)))
rep = digisign.verify_pdf(signed)
check("imza geçerli ve dosyanın tamamını kapsar", len(rep) == 1 and rep[0].ok and rep[0].covers_all, rep)
check("kendinden imzalı sertifika 'güvenilir' görünmez", not rep[0].trusted)
b = bytearray(open(signed, "rb").read())
i = b.index(b"/MediaBox"); b[i + 11] = ord("9") if b[i + 11] != ord("9") else ord("8")
bad = os.path.join(tmp, "kurcalanmis.pdf"); open(bad, "wb").write(b)
rep = digisign.verify_pdf(bad)
check("bir bayt değişince imza geçersiz", len(rep) == 1 and not rep[0].ok, rep)
late = os.path.join(tmp, "sonradan.pdf")
with open(signed, "rb") as f:
    open(late, "wb").write(f.read())
with fitz.open(late) as d:
    d[0].insert_text((60, 200), "SONRADAN"); d.saveIncr()
rep = digisign.verify_pdf(late)
check("imzadan sonra eklenen içerik fark edilir", len(rep) == 1 and not rep[0].ok and not rep[0].covers_all, rep)
try:
    digisign.sign_pdf(plain, os.path.join(tmp, "x.pdf"), pfx, "yanlis"); wrong = False
except Exception:
    wrong = True
check("yanlış sertifika parolası: hata, çıktı yok", wrong and not os.path.exists(os.path.join(tmp, "x.pdf")))
check("imzasız dosyada imza raporu boş", digisign.verify_pdf(plain) == [])

print(f"\nOZET: {sum(ok)}/{len(ok)} gecti")
sys.stdout.flush()
os._exit(0 if all(ok) else 1)

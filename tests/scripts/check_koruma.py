"""Korumayı kaldırma: açma parolasını (bilinen) ve izin kısıtlamalarını kaldırıp parolasız kopya yazma.
Parola KIRMA yok: açılamayan belge açılmaz; yalnız açabildiğiniz belgelerin kilidi kaldırılır."""
import os, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))
os.chdir(ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "windows")
import pymupdf as fitz
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog

import docsec
import main_window as mw

tmp = tempfile.mkdtemp(prefix="koruma_")
os.environ["PDF_ANNOTATOR_WORKSPACE"] = os.path.join(tmp, "calisma")
os.environ.setdefault("PDF_ANNOTATOR_SETTINGS", os.path.join(tmp, "ayar.ini"))      # tek başına koşulunca da gerçek ayarlara dokunmasın
ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("OK   " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))


app = QApplication.instance() or QApplication(sys.argv)


def pump(ms=120):
    t = time.time()
    while time.time() - t < ms / 1000:
        app.processEvents(); time.sleep(0.005)


SECRET = "GIZLI RAPOR 42"
RESTRICT = fitz.PDF_PERM_ACCESSIBILITY | fitz.PDF_PERM_PRINT      # kopyalama/düzenleme/yorum kapalı


def make(name, user_pw=""):
    d = fitz.open(); d.new_page(width=400, height=500).insert_text((60, 90), SECRET)
    p = os.path.join(tmp, name)
    kw = dict(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="sahip", permissions=RESTRICT)
    if user_pw:
        kw["user_pw"] = user_pw
    open(p, "wb").write(d.tobytes(**kw)); d.close()
    return p


def out_for(path):
    return os.path.splitext(path)[0] + "_cikti.pdf"


SAVE = {}
QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (SAVE.get("path", ""), ""))

w = mw.MainWindow()
w.resize(900, 650); w.show(); pump()
w.ask_remove_protection = lambda summary: (SAVE.setdefault("summary", summary), True)[1]

# ---------- 1) yalnız izin kısıtlamalı (açma parolası yok) ----------
po = make("izin.pdf")
raw = open(po, "rb").read()
w.open_paths([po], to_editor=True); pump(250)
s = w.active_session
check("izin kısıtlamalı belge parolasız açıldı", s is not None and s.title.startswith("izin") and getattr(s, "security", None) is None)
check("kısıtlamalar okunur (kopyalama/düzenleme kapalı)", "Metin ve görsel kopyalama" in docsec.denied_permissions(s.pdf.doc))
SAVE.clear(); SAVE["path"] = out_for(po)
w.remove_protection(); pump(200)
check("özet yalnız kısıtlamadan söz eder (parola yok)", "açma parolası" not in SAVE.get("summary", "") and "kısıtlı izinler" in SAVE.get("summary", ""), SAVE.get("summary"))
r = fitz.open(SAVE["path"])
check("kopya parolasız ve kısıtlamasız", not r.needs_pass and docsec.denied_permissions(r) == [], str(docsec.denied_permissions(r)))
check("kopyada içerik yerinde", SECRET in r[0].get_text())
r.close()
check("özgün dosya değişmedi", open(po, "rb").read() == raw)

# ---------- 2) açma parolalı: yanlış/iptal açmaz, doğru açar ----------
pa = make("acma.pdf", user_pw="ac123")
tries = []
QInputDialog.getText = staticmethod(lambda *a, **k: (tries.append(1), ("yanlis", True) if len(tries) == 1 else ("", False))[1])
n0 = len(w.sessions)
w.open_paths([pa], to_editor=True); pump(250)
check("yanlış parola sonra iptal: belge açılmaz (kırma yok)", len(w.sessions) == n0 and len(tries) == 2, (len(w.sessions) - n0, tries))
QInputDialog.getText = staticmethod(lambda *a, **k: ("ac123", True))
w.open_paths([pa], to_editor=True); pump(250)
sa = w.active_session
check("doğru parolayla açıldı, oturum parolayı tutar", sa.title.startswith("acma") and sa.security and sa.security.user_password == "ac123")
SAVE.clear(); SAVE["path"] = out_for(pa)
w.remove_protection(); pump(200)
check("özet açma parolasını da söyler", "açma parolası" in SAVE.get("summary", ""), SAVE.get("summary"))
r = fitz.open(SAVE["path"])
check("kopya parolasız açılır", not r.needs_pass and docsec.denied_permissions(r) == [] and SECRET in r[0].get_text())
r.close()
check("açık belge korumalı kalır, değişmiş sayılmaz",
      sa.security is not None and sa.security.user_password == "ac123" and not w._is_dirty(sa))
w._autosave_tick(); pump(100)
r = fitz.open(pa)
check("otomatik kaydet özgün dosyanın parolasını silmez", bool(r.needs_pass))
r.close()

# ---------- 3) korumasız belgede: iş yok ----------
pn = os.path.join(tmp, "duz.pdf"); d = fitz.open(); d.new_page().insert_text((60, 90), SECRET); d.save(pn); d.close()
w.open_paths([pn], to_editor=True); pump(200)
SAVE.clear(); SAVE["path"] = out_for(pn)
msgs = []
show, w.toasts.show = w.toasts.show, lambda text, *a, **k: msgs.append(text)
w.remove_protection(); pump(100)
w.toasts.show = show
check("korumasız belge: kopya yazılmaz, bilgi verilir", not os.path.exists(out_for(pn)) and any("koruma yok" in m for m in msgs), msgs)

# ---------- 4) onay reddedilirse kopya yok ----------
w.switch_session(0); pump()                       # izin kısıtlamalı belge
w.ask_remove_protection = lambda summary: False
red = os.path.join(tmp, "reddedilen.pdf"); SAVE.clear(); SAVE["path"] = red
w.remove_protection(); pump(100)
check("onay reddedilince kopya yazılmaz", not os.path.exists(red))

# ---------- 5) resim oturumunda hata yok ----------
img = os.path.join(tmp, "resim.png"); fitz.open().new_page(width=80, height=80).get_pixmap().save(img)
w.open_paths([img], to_editor=True); pump(200)
w.ask_remove_protection = lambda summary: True
w.remove_protection(); pump(50)
check("resimde korumayı kaldır sessizce geçer", True)

print(f"\nOZET: {sum(ok)}/{len(ok)} gecti")
sys.stdout.flush()
os._exit(0 if all(ok) else 1)

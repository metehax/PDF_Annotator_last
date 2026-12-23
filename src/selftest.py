"""`--selftest`: pencere açmadan modülleri, kaynak dosyaları ve çekirdekleri sınar (derleme denetimi).

Sonuç `selftest.txt`a yazılır (pencereli exe'de konsol yoktur); hata varsa çıkış kodu 1."""
import importlib
import os
import sys
import tempfile
import time

import appinfo

MODULES = [
    "a11y", "appinfo", "updater", "mw_update", "convert", "crashguard", "digisign", "docsec", "fonts", "forms", "gizmo", "headfoot", "main_window",
    "models", "mw_annot", "mw_build", "mw_common", "mw_compare", "mw_doctools", "mw_export", "mw_forms",
    "mw_nav", "mw_notes", "mw_ocr", "mw_pages", "mw_share", "mw_sign", "mw_workspace", "ocr", "pdf_engine",
    "pii", "qrshare", "scan", "sharing", "verdiff", "deskflow", "batchredact", "views", "workflow", "workspace",
    "ui.a11y", "ui.comments", "ui.convert", "ui.docdialogs", "ui.flatten", "ui.formui",
    "ui.icons", "ui.imgpdf", "ui.kvkk", "ui.ocrdialog", "ui.overlays", "ui.pagetools", "ui.palette",
    "ui.preferences", "ui.redactopts", "ui.scanner", "ui.share", "ui.sidepanel", "ui.signatures",
    "ui.stamps", "ui.textdialog", "ui.theme", "ui.toast", "ui.watermark", "ui.welcome", "ui.widgets",
    "ui.workflow", "mw_text", "mw_gallery", "mw_desk", "mw_flow", "mw_versions", "mw_tabs",
    "ui.batchdlg", "ui.desk", "ui.doctabs", "ui.flow", "ui.flowlib", "ui.folder", "ui.gallery", "ui.imgcompare",
    "ui.pagegrid", "ui.pickgrid", "ui.verdiffui",
    "importers", "lightmodes", "reading", "speech", "pdfannots", "textsel", "outline", "notesummary", "foldersearch",
    "mw_reader", "mw_marks", "mw_outline", "ui.reader", "ui.present", "ui.linkdlg", "ui.summary", "ui.foldersearch",
    # üçüncü taraf: dinamik içe aktarılanlar PyInstaller'da kolay eksik kalır
    "pymupdf", "pdf2docx", "pyhanko.sign", "pyhanko.pdf_utils.reader", "segno", "openpyxl", "cv2", "numpy", "PIL",
    "PySide6.QtSvg", "PySide6.QtPrintSupport", "PySide6.QtNetwork", "PySide6.QtTextToSpeech", "PySide6.QtMultimedia",
    "trvoice", "onnxruntime", "normalizer_tr", "olefile", "pillow_heif", "docx",
]
KURUMSAL_YOK = ("qrshare", "ui.share", "segno")          # kurumsal pakette BULUNMAMASI gerekenler
if appinfo.KURUMSAL:
    MODULES = [m for m in MODULES if m not in KURUMSAL_YOK]


def _make_pdf(text="Merhaba dunya. Bu bir deneme belgesidir."):
    import pymupdf as fitz
    d = fitz.open()
    pg = d.new_page()
    pg.insert_text((72, 100), text, fontsize=18)
    pg.insert_text((72, 140), "Ad    Tutar", fontsize=12)
    out = d.tobytes()
    d.close()
    return out


def run(argv):
    args = [a for a in argv[1:] if a != "--selftest"]
    if args:
        out_file = args[0]
    else:
        base = os.path.dirname(sys.executable) if appinfo.frozen() else os.path.dirname(os.path.abspath(__file__))
        out_file = os.path.join(base, "selftest.txt")
    lines, bad = [], []
    t0 = time.time()

    def step(name, fn):
        try:
            extra = fn()
            lines.append(f"OK    {name}" + (f"  [{extra}]" if extra else ""))
        except BaseException as ex:                       # noqa: BLE001 — her hata rapora girer
            bad.append(name)
            lines.append(f"FAIL  {name}: {type(ex).__name__}: {ex}")

    lines.append(f"{appinfo.APP_NAME} {appinfo.VERSION}  frozen={appinfo.frozen()}  python={sys.version.split()[0]}")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    tmp = tempfile.mkdtemp(prefix="pdfa_selftest_")
    os.environ["PDF_ANNOTATOR_WORKSPACE"] = os.path.join(tmp, "ws")
    os.environ["PDF_ANNOTATOR_SETTINGS"] = os.path.join(tmp, "ayar.ini")        # kullanıcının ayarlarına dokunma

    def imports():
        for m in MODULES:
            try:
                importlib.import_module(m)
            except BaseException as ex:                   # noqa: BLE001
                bad.append("içe aktarma " + m)
                lines.append(f"FAIL  import {m}: {type(ex).__name__}: {ex}")
        return f"{len(MODULES)} modül"
    step("modüller", imports)

    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])

    def resources():
        import ocr
        import fonts
        td = ocr.find_tessdata()
        if not td:
            raise RuntimeError("tessdata bulunamadı")
        have = ocr.installed_languages(td)
        for need in ("tur", "eng"):
            if need not in have:
                raise RuntimeError(f"{need}.traineddata yok ({td})")
        if not any(n.lower().endswith(".ttf") for n in os.listdir(fonts._BUNDLED_DIR)):
            raise RuntimeError("fonts/ boş")
        return "tessdata=" + ",".join(have)
    step("tessdata + fontlar", resources)

    def licences():
        if not appinfo.frozen():
            return "yalnız pakette denetlenir"
        d = os.path.join(appinfo.app_dir(), "lisanslar")
        need = ["AGPL-3.0.txt", "GPL-3.0.txt", "LGPL-3.0.txt", "Apache-2.0.txt", "Lucide-ISC.txt", "UCUNCU_TARAF.md", "GOMULU_BILESENLER.txt",
                *(os.path.join("bilesenler", f) for f in ("SURUMLER.txt", "Python.txt", "pymupdf.txt", "PySide6.txt", "numpy.txt"))]
        gone = [n for n in need if not os.path.isfile(os.path.join(d, n))]
        if gone:
            raise RuntimeError("lisans metni eksik: " + ", ".join(gone))
        return f"{len(os.listdir(os.path.join(d, 'bilesenler'))) - 1} bileşen"
    step("lisans metinleri", licences)

    def icons():
        from ui import icons as ic
        from PySide6.QtCore import QSize
        n = 0
        for name in ic.names():
            if ic.icon(name).pixmap(QSize(24, 24)).isNull():
                raise RuntimeError("ikon boş: " + name)
            n += 1
        return f"{n} ikon"
    step("ikonlar (SVG)", icons)

    def render():
        import pymupdf as fitz
        d = fitz.open("pdf", _make_pdf())
        pix = d[0].get_pixmap(dpi=72)
        if pix.width < 100:
            raise RuntimeError("render boş")
        return f"{pix.width}x{pix.height}"
    step("PDF render", render)

    def ocr_run():
        import pymupdf as fitz
        import ocr
        d = fitz.open("pdf", _make_pdf("Merhaba dunya deneme"))
        pix = d[0].get_pixmap(dpi=200)
        data = pix.pdfocr_tobytes(language="eng", tessdata=ocr.find_tessdata())
        txt = fitz.open("pdf", data)[0].get_text().lower()
        if "merhaba" not in txt and "deneme" not in txt:
            raise RuntimeError("OCR metni bulunamadı: " + txt[:40])
        return txt.strip()[:30]
    step("OCR", ocr_run)

    def word():
        import convert
        out = os.path.join(tmp, "a.docx")
        convert.to_docx(_make_pdf(), out)
        if not os.path.getsize(out):
            raise RuntimeError("docx boş")
    step("Word (pdf2docx)", word)

    def excel():
        import convert
        out = os.path.join(tmp, "a.xlsx")
        try:
            convert.to_xlsx(_make_pdf(), out)
        except convert.ConvertError:                      # örnekte tablo yok: motor çalıştı, yeter
            pass
    step("Excel (openpyxl)", excel)

    def qr():
        import qrshare
        if qrshare.qr_png("http://127.0.0.1:1/x/")[:4] != b"\x89PNG":
            raise RuntimeError("QR PNG değil")
    def no_qr():
        for m in KURUMSAL_YOK:
            try:
                importlib.import_module(m)
            except ImportError:
                continue
            raise RuntimeError(f"kurumsal pakette {m} bulundu")
        if appinfo.UPDATE_URL:
            raise RuntimeError("kurumsal pakette güncelleme adresi dolu")
        return "QR, tünel ve güncelleme yok"
    step(*(("kurumsal kurallar", no_qr) if appinfo.KURUMSAL else ("QR (segno)", qr)))

    def scan():
        import numpy as np
        import scan as sc
        img = np.full((300, 400, 3), 255, np.uint8)
        img[60:240, 80:320] = 30
        c = sc.detect_corners(img, fallback=True)
        out = sc.apply_filter(sc.warp(img, c), "belge", 0, 0)
        p = os.path.join(tmp, "s.pdf")
        sc.to_pdf([out], p)
        if not os.path.getsize(p):
            raise RuntimeError("tarama PDF boş")
    step("Tarama (OpenCV)", scan)

    def formats():
        import importers
        import pymupdf as fitz
        import zipfile
        from PIL import Image
        import pillow_heif
        udf = os.path.join(tmp, "a.udf")
        with zipfile.ZipFile(udf, "w") as z:
            z.writestr("content.xml", '<?xml version="1.0" encoding="UTF-8"?><template format_id="1.8"><content><![CDATA[Deneme]]>'
                       '</content><elements><paragraph><content startOffset="0" length="6"/></paragraph></elements></template>')
        heic = os.path.join(tmp, "a.heic")
        pillow_heif.register_heif_opener()
        Image.new("RGB", (64, 48), "red").save(heic)
        for p, word in ((udf, "Deneme"), (heic, "")):
            with fitz.open("pdf", importers.convert(p).data) as d:
                if d.page_count != 1 or word not in d[0].get_text():
                    raise RuntimeError("çevrilemedi: " + os.path.basename(p))
        return "UDF, HEIC"
    step("dosya biçimleri", formats)

    def voices():
        from PySide6.QtTextToSpeech import QTextToSpeech
        got = [e for e in QTextToSpeech.availableEngines() if e != "mock"]
        if not got:
            raise RuntimeError("sesli okuma eklentisi yok")
        return ", ".join(got)
    step("sesli okuma", voices)

    def turkish_voice():
        import numpy as np
        import trvoice
        from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
        voice = trvoice.TurkishVoice()
        if voice.speakable("Saat 14:30") != "saat on dört otuz":
            raise RuntimeError("sayı okunuşu yanlış")
        a = np.concatenate(list(voice.stream("Merhaba, bu bir deneme cümlesidir.")))
        if not 1.0 < len(a) / trvoice.RATE < 6.0 or float(np.sqrt((a ** 2).mean())) < 0.01:
            raise RuntimeError(f"ses üretilemedi ({len(a) / trvoice.RATE:.1f} sn)")
        dev = QMediaDevices.defaultAudioOutput()
        if dev.isNull():
            return f"{len(a) / trvoice.RATE:.1f} sn ses; bu bilgisayarda ses çıkışı yok"
        sink = QAudioSink(dev, dev.preferredFormat() or QAudioFormat())
        sink.setVolume(0.0)
        if sink.start() is None:
            raise RuntimeError("ses çıkışı açılamadı: " + sink.error().name)
        sink.reset()
        return f"{len(a) / trvoice.RATE:.1f} sn ses, çıkış açılıyor"
    step("yerleşik Türkçe ses", turkish_voice)

    def window():
        import main_window
        import workspace
        from PySide6.QtCore import QSettings
        w = main_window.MainWindow()
        w.settings = QSettings(os.path.join(tmp, "t.ini"), QSettings.Format.IniFormat)
        workspace.configure(w.settings)
        w.close()
    step("ana pencere kurulumu", window)

    lines.append(("HATA: " + ", ".join(bad)) if bad else "TAMAM")
    lines[-1] += f"  ({time.time() - t0:.1f} sn)"
    text = "\n".join(lines) + "\n"
    for target in (out_file, os.path.join(tempfile.gettempdir(), "pdfannotator_selftest.txt")):
        try:
            with open(target, "w", encoding="utf-8") as f:
                f.write(text)
            break
        except OSError:
            continue
    try:
        sys.stdout.write(text)
    except Exception:                                      # noqa: BLE001 — pencereli exe'de stdout yok
        pass
    del app
    return 1 if bad else 0

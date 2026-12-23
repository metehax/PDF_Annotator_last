# -*- mode: python ; coding: utf-8 -*-
# PyInstaller (onedir): pyinstaller --noconfirm pdfannotator.spec  →  dist\PDF Annotator\
import importlib.util
import os
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules, copy_metadata
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo)

HERE = os.path.abspath(SPECPATH)            # packaging/
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)
import appinfo

v = appinfo.version_tuple()
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=v, prodvers=v, mask=0x3F, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0),
    kids=[
        StringFileInfo([StringTable("041f04b0", [
            StringStruct("CompanyName", appinfo.PUBLISHER),
            StringStruct("FileDescription", appinfo.APP_TITLE),
            StringStruct("FileVersion", appinfo.VERSION),
            StringStruct("InternalName", appinfo.APP_NAME),
            StringStruct("OriginalFilename", appinfo.APP_NAME + ".exe"),
            StringStruct("ProductName", appinfo.APP_TITLE),
            StringStruct("ProductVersion", appinfo.VERSION),
        ])]),
        VarFileInfo([VarStruct("Translation", [0x041F, 1200])]),
    ])

datas = [
    (os.path.join(ROOT, "resources", "tessdata"), "tessdata"),
    (os.path.join(ROOT, "resources", "ses"), "ses"),        # yerleşik Türkçe ses
    (os.path.join(ROOT, "resources", "fonts"), "fonts"),
    (os.path.join(SRC, "ui", "tuval.ico"), "ui"),
    (os.path.join(ROOT, "LICENSE"), "lisanslar"),
    (os.path.join(ROOT, "docs", "lisanslar"), "lisanslar"),
]
KURUMSAL = appinfo.KURUMSAL                 # build.bat kurumsal: QR aktarımı ve internet tüneli pakete girmez
YASAK = ["qrshare", "ui.share", "segno"]
datas += collect_data_files("pdf2docx")
datas += collect_data_files("pyhanko")
datas += collect_data_files("pyhanko_certvalidator")
if not KURUMSAL:
    datas += collect_data_files("segno")
datas += collect_data_files("openpyxl")
datas += copy_metadata("normalizer_tr")                     # lisans metinleri dist-info içinde
datas += [(os.path.join(os.path.dirname(importlib.util.find_spec("onnxruntime").origin), n), "onnxruntime")
          for n in ("LICENSE", "ThirdPartyNotices.txt")]

# serbest iş parçacıklı/abi3t Python'da eklentiler (cryptography _rust vb.) python3t.dll ister; PyInstaller bulmaz
binaries = []
for _n in ("python3t.dll",):
    _p = os.path.join(sys.base_prefix, _n)
    if os.path.exists(_p):
        binaries.append((_p, "."))

binaries += collect_dynamic_libs("pillow_heif")          # HEIC: libheif ve bağlı DLL'ler

hiddenimports = ["pdf2docx", "pyhanko", "openpyxl", "cv2", "pymupdf", "fitz", "numpy", "PIL",
                 "PySide6.QtSvg", "PySide6.QtPrintSupport", "PySide6.QtNetwork", "PySide6.QtTextToSpeech",
                 "PySide6.QtMultimedia", "olefile", "pillow_heif", "docx", "onnxruntime", "normalizer_tr"]
for pkg in ("pyhanko", "pyhanko_certvalidator", "pdf2docx", "openpyxl", *(() if KURUMSAL else ("segno",))):
    hiddenimports += collect_submodules(pkg)
# uygulama modülleri açıkça içe aktarılmayanlar (ör. selftest) de gelsin
hiddenimports += ["selftest", "appinfo"] + collect_submodules("ui")

# onnxruntime yalnız trvoice'un içinde, ses ilk kez istenince yüklenir; pymupdf.layout dışarıda kaldıkça açılışa karışmaz
excludes = ["pymupdf.layout", "pymupdf4llm", "onnxruntime.quantization", "onnxruntime.transformers", "onnxruntime.tools", "tkinter", "matplotlib", "pytest", "_pytest", "pyflakes", "IPython", "notebook", "unittest",
            "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore", "PySide6.QtQuick",
            "PySide6.QtQml", "PySide6.QtCharts", "PySide6.QtDataVisualization"]

if KURUMSAL:
    excludes += YASAK
    hiddenimports = [m for m in hiddenimports if m not in YASAK]

a = Analysis([os.path.join(SRC, "main_window.py")], pathex=[SRC], binaries=binaries, hookspath=[os.path.join(HERE, "pyi_hooks")], datas=datas, hiddenimports=hiddenimports,
             excludes=excludes, noarchive=False)
# Kullanılmayan büyük DLL'ler: ses yalnız QAudioSink ile çalınır (ffmpeg gerekmez); onnxruntime.dll C arayüzü içindir,
# Python eklentisi (.pyd) onu kullanmaz. OpenCV'nin video DLL'i, Qt sanal klavyesi (ve yalnız onun çektiği QML/Quick) ile
# Qt'nin PDF resim eklentisi ve OpenGL kitaplıkları hiç kullanılmaz; girmezlerse paket küçülür, FFmpeg/QtVirtualKeyboard/
# PDFium/Mesa lisansı da gerekmez
GEREKSIZ = ("avcodec-", "avformat-", "avutil-", "swresample-", "swscale-", "ffmpegmediaplugin", "windowsmediaplugin",
            "onnxruntime.dll", "onnxruntime_providers_shared.dll", "opencv_videoio_ffmpeg", "qtvirtualkeyboardplugin",
            "qt6virtualkeyboard", "qt6qml", "qt6quick", "qpdf.dll", "qt6pdf.dll", "opengl32sw.dll", "qt6opengl.dll",
            "qtmultimediawidgets.pyd", "qt6multimediawidgets.dll")
a.binaries = [b for b in a.binaries if not os.path.basename(b[0]).lower().startswith(GEREKSIZ)]
# Pakete gerçekten giren her bileşenin lisans metni ve tam sürümü: lisanslar\\bilesenler
sys.path.insert(0, os.path.join(ROOT, "tools"))
import lisans_topla
_lis = os.path.join(workpath, "bilesenler")
_ust = [n for n, *_ in a.pure] + [n.replace("\\", "/").split("/")[0].split(".")[0] for n, *_ in a.binaries]
lisans_topla.collect(_ust, _lis)
a.datas += [(os.path.join("lisanslar", "bilesenler", f), os.path.join(_lis, f), "DATA") for f in sorted(os.listdir(_lis))]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=appinfo.APP_NAME, console=False,
          icon=os.path.join(HERE, "app.ico"), version=version_info, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=appinfo.APP_NAME)

"""Uygulama kimliği — sürüm, ad, yayıncı için TEK kaynak (arayüz, spec, kurucu buradan okur)."""
import os
import sys

APP_NAME = "PDF Annotator"
APP_TITLE = "Tuval"          # görünen ad. APP_NAME (exe, kurulum ve ayar klasörü) eski kurulumlar güncellenebilsin diye değişmez
VERSION = "2.1.0"
PUBLISHER = "metehax"
SOURCE_URL = "https://github.com/metehax/PDF_Annotator_last"      # AGPL: kaynak kodun adresi (Hakkında, telefon sayfası)
APP_ID = "{8E5C7A41-3B9D-4F26-A1C0-6D2B94E7F315}"   # sabit GUID: kurucu ve güncelleme aynısını kullanır
try:                                        # kurumsal derleme bu dosyayı üretir (build.bat kurumsal); depoda yoktur
    from _kurumsal import KURUMSAL
except ImportError:
    KURUMSAL = False
# Kurumsal sürümde otomatik güncelleme, QR aktarımı ve internet tüneli yoktur (modülleri pakete de girmez)
UPDATE_URL = "" if KURUMSAL else "https://api.github.com/repos/metehax/PDF_Annotator_last/releases/latest"
DESCRIPTION = "PDF ve resimleri tek tuvalde düzenleme, gizleme, karşılaştırma ve toplu işleme aracı"


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_dir() -> str:
    """Kaynak klasörü (`src/`); PyInstaller'da paket içi `_internal`."""
    if frozen():
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def resource_dir() -> str:
    """`tessdata/` ve `fonts/` klasörlerinin üst klasörü: kaynakta `<depo>/resources`, PyInstaller'da `_internal`."""
    if frozen():
        return app_dir()
    return os.path.join(os.path.dirname(app_dir()), "resources")


def app_settings():
    """Kullanıcının ayar deposu. `PDF_ANNOTATOR_SETTINGS` (.ini yolu) verilirse o kullanılır: testler gerçek ayarlara dokunmaz."""
    from PySide6.QtCore import QSettings
    ini = os.environ.get("PDF_ANNOTATOR_SETTINGS")
    return QSettings(ini, QSettings.Format.IniFormat) if ini else QSettings("PDFAnnotator", "PDFAnnotator")


def version_tuple():
    p = [int(x) for x in VERSION.split(".")[:4]]
    return tuple(p + [0] * (4 - len(p)))

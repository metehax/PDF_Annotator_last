"""Metin işaretleri için yazı tipi çözümleme.

Desteklenen aileler: Arial, Calibri, Times New Roman, Roboto.
Windows'ta ilk üçü C:\\Windows\\Fonts içinden bulunur; Roboto uygulamayla
birlikte gelen ``fonts/`` klasöründen yüklenir. Ekranda (Qt) ve PDF çıktısında
(PyMuPDF) aynı font dosyası kullanılır, böylece görüntü ile çıktı eşleşir.
"""
from __future__ import annotations

import os
from typing import Dict, List, Optional, Tuple

_ALL_FAMILIES: List[str] = ["Arial", "Arial Narrow", "Calibri", "Segoe UI", "Tahoma", "Verdana",
                            "Times New Roman", "Georgia", "Courier New", "Consolas", "Roboto"]
DEFAULT_FAMILY = "Arial"

from appinfo import resource_dir

_APP_DIR = resource_dir()
_BUNDLED_DIR = os.path.join(_APP_DIR, "fonts")
_WIN_DIRS = [
    r"C:\Windows\Fonts",
    os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Microsoft\Windows\Fonts"),
]

# Aile -> (Windows dosya adları, diğer sistemlerdeki yedek yollar)
_CANDIDATES: Dict[str, List[str]] = {
    "Arial": [
        "arial.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/Library/Fonts/Arial.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ],
    "Calibri": [
        "calibri.ttf",
        "/usr/share/fonts/truetype/crosextra/Carlito-Regular.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ],
    "Times New Roman": [
        "times.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
        "/Library/Fonts/Times New Roman.ttf",
        "/System/Library/Fonts/Supplemental/Times New Roman.ttf",
    ],
    "Roboto": [
        os.path.join(_BUNDLED_DIR, "Roboto-Regular.ttf"),
        "Roboto-Regular.ttf",
        "/usr/share/fonts/truetype/roboto/Roboto-Regular.ttf",
    ],
}

for _fam, _file in (("Arial Narrow", "ARIALN.TTF"), ("Segoe UI", "segoeui.ttf"), ("Tahoma", "tahoma.ttf"),
                    ("Verdana", "verdana.ttf"), ("Georgia", "georgia.ttf"), ("Courier New", "cour.ttf"),
                    ("Consolas", "consola.ttf")):
    _CANDIDATES[_fam] = [_file]

# Aile -> (kalın, italik, kalın italik) dosya adları
_VARIANTS: Dict[str, Tuple[str, str, str]] = {
    "Arial": ("arialbd.ttf", "ariali.ttf", "arialbi.ttf"),
    "Arial Narrow": ("ARIALNB.TTF", "ARIALNI.TTF", "ARIALNBI.TTF"),
    "Calibri": ("calibrib.ttf", "calibrii.ttf", "calibriz.ttf"),
    "Segoe UI": ("segoeuib.ttf", "segoeuii.ttf", "segoeuiz.ttf"),
    "Tahoma": ("tahomabd.ttf", "", ""),
    "Verdana": ("verdanab.ttf", "verdanai.ttf", "verdanaz.ttf"),
    "Times New Roman": ("timesbd.ttf", "timesi.ttf", "timesbi.ttf"),
    "Georgia": ("georgiab.ttf", "georgiai.ttf", "georgiaz.ttf"),
    "Courier New": ("courbd.ttf", "couri.ttf", "courbi.ttf"),
    "Consolas": ("consolab.ttf", "consolai.ttf", "consolaz.ttf"),
    "Roboto": (os.path.join(_BUNDLED_DIR, "Roboto-Bold.ttf"), "", ""),
}

_cache: Dict[str, Optional[str]] = {}
_variant_cache: Dict[tuple, Tuple[Optional[str], bool, bool]] = {}
_metrics: Dict[Optional[str], object] = {}


def resolve_font_file(family: str) -> Optional[str]:
    """Verilen ailenin normal (regular) TTF dosya yolunu döner; yoksa None."""
    if family in _cache:
        return _cache[family]
    found: Optional[str] = None
    for cand in _CANDIDATES.get(family, []):
        paths = [cand] if os.path.isabs(cand) else [os.path.join(d, cand) for d in _WIN_DIRS if d]
        for p in paths:
            if os.path.isfile(p):
                found = p
                break
        if found:
            break
    _cache[family] = found
    return found


def resolve_variant(family: str, bold: bool = False, italic: bool = False
                    ) -> Tuple[Optional[str], bool, bool]:
    """(dosya, kalın_mı, italik_mi). İstenen kesim yoksa en yakın var olan kesime düşer;
    dönen bayraklar GERÇEKTE kullanılan kesimdir (ekran ile PDF aynı kalsın)."""
    key = (family, bool(bold), bool(italic))
    if key in _variant_cache:
        return _variant_cache[key]
    names = _VARIANTS.get(family, ("", "", ""))
    order = {(True, True): [(2, True, True), (0, True, False), (1, False, True)],
             (True, False): [(0, True, False)], (False, True): [(1, False, True)]}.get(key[1:], [])
    result = None
    for i, b, it in order:
        n = names[i]
        for p in ([n] if os.path.isabs(n) else [os.path.join(d, n) for d in _WIN_DIRS if d and n]):
            if os.path.isfile(p):
                result = (p, b, it)
                break
        if result:
            break
    result = result or (resolve_font_file(family), False, False)
    _variant_cache[key] = result
    return result


def font_metrics(path: Optional[str]):
    """Genişlik ölçümü için önbellekli fitz.Font (path None ise Helvetica)."""
    if path not in _metrics:
        import pymupdf
        _metrics[path] = pymupdf.Font(fontfile=path) if path else pymupdf.Font("helv")
    return _metrics[path]


FONT_FAMILIES: List[str] = [f for f in _ALL_FAMILIES if resolve_font_file(f)] or ["Arial"]


def pdf_font_ctx(family: str) -> Optional[Tuple[str, str]]:
    """PyMuPDF için ('benzersiz_ad', dosya_yolu) çifti; bulunamazsa None."""
    path = resolve_font_file(family)
    if not path:
        return None
    safe = "".join(ch for ch in family.lower() if ch.isalnum())
    return (f"pa_{safe}", path)


_registered = False


def register_app_fonts() -> None:
    """Uygulamayla gelen fontları Qt'ye tanıtır (QApplication oluştuktan sonra
    çağrılmalı). Roboto sistemde kurulu olmasa da ekranda doğru görünür."""
    global _registered
    if _registered:
        return
    try:
        from PySide6.QtGui import QFontDatabase
    except Exception:
        return
    if not os.path.isdir(_BUNDLED_DIR):
        return
    for name in sorted(os.listdir(_BUNDLED_DIR)):
        if name.lower().endswith((".ttf", ".otf")):
            QFontDatabase.addApplicationFont(os.path.join(_BUNDLED_DIR, name))
    _registered = True

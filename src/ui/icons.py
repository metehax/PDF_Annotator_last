"""
ui/icons.py
===========
Uygulamanın ikon seti (bir bölümü Lucide'dan alındı ya da uyarlandı: ISC ve MIT,
docs/lisanslar/Lucide-ISC.txt): 24x24 görünüm kutusunda, ince çizgili (stroke), gövdesi açık tonla dolu (`_DUO`) SVG'ler. Renk SVG'ye gömülmez; çizim anında aktif temadan
(ui.theme) ve düğmenin durumundan (normal / üzerinde / devre dışı /
seçili) seçilir. Böylece tema değişince ikonlar da kendiliğinden uyar.

Kullanım:
    from ui.icons import icon
    btn.setIcon(icon("open"))
    btn.setIcon(icon("trash", role="danger"))
"""

from __future__ import annotations

import re
from typing import Dict, Optional

from PySide6.QtCore import QByteArray, QPoint, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QIconEngine, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from ui import theme

# Her değer, <svg> içine konacak öğelerdir. "currentColor" çizim anında
# gerçek renkle değiştirilir (dolgu gereken yerlerde fill="currentColor").
_PATHS: Dict[str, str] = {
    # -- dosya -------------------------------------------------------------
    "open": '<path d="M3 6.5A1.5 1.5 0 0 1 4.5 5h4.3l2 2.5h8.7A1.5 1.5 0 0 1 21 9v9.5a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18.5z"/>',
    "file": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
    "file_plus": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/><path d="M12 11.5v6M9 14.5h6"/>',
    "file_copy": '<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h2"/>',
    "merge": '<rect x="3" y="3" width="8" height="8" rx="1.5"/><rect x="13" y="13" width="8" height="8" rx="1.5"/><path d="M15 3h4a2 2 0 0 1 2 2v4"/><path d="M9 21H5a2 2 0 0 1-2-2v-4"/>',
    "scissors": '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M20 4 8.1 15.9"/><path d="M14.5 14.5 20 20"/><path d="M8.1 8.1 12 12"/>',
    "download": '<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M5 21h14"/>',
    "save": '<path d="M5 3h11l5 5v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/><path d="M7 3v5h8V3"/><rect x="7" y="13" width="10" height="8" rx="1"/>',
    "image": '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-5-5L5 21"/>',
    "images": '<rect x="7" y="7" width="14" height="14" rx="2"/><circle cx="12" cy="12" r="1.5"/><path d="m21 17-3.5-3.5L11 20"/><path d="M17 3H5a2 2 0 0 0-2 2v12"/>',
    "folder": '<path d="M3 6.5A1.5 1.5 0 0 1 4.5 5h4.3l2 2.5h8.7A1.5 1.5 0 0 1 21 9v9.5a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18.5z"/>',
    "project": '<path d="M8 3H7a2 2 0 0 0-2 2v5a2 2 0 0 1-2 2 2 2 0 0 1 2 2v5a2 2 0 0 0 2 2h1"/><path d="M16 21h1a2 2 0 0 0 2-2v-5a2 2 0 0 1 2-2 2 2 0 0 1-2-2V5a2 2 0 0 0-2-2h-1"/>',
    "watermark": '<path d="M12 3s-6 6.6-6 11a6 6 0 0 0 12 0c0-4.4-6-11-6-11z"/><path d="M9.5 14.5a2.5 2.5 0 0 0 2.5 2.5"/>',
    "ocr": '<path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/><path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/><path d="M7.5 8h9M7.5 12h9M7.5 16h5.5"/>',
    # -- okuma ---------------------------------------------------------------
    "book": '<path d="M12 6.5C10.4 5 8 4.4 4.5 4.5A1.5 1.5 0 0 0 3 6v11.5A1.5 1.5 0 0 0 4.5 19c3.3-.1 5.8.5 7.5 2 1.7-1.5 4.2-2.1 7.5-2a1.5 1.5 0 0 0 1.5-1.5V6a1.5 1.5 0 0 0-1.5-1.5C16 4.4 13.6 5 12 6.5z"/><path d="M12 6.5V21"/>',
    "page_one": '<rect x="6" y="3" width="12" height="18" rx="2"/><path d="M9.5 8h5M9.5 12h5M9.5 16h3"/>',
    "scroll_page": '<rect x="6" y="6.5" width="12" height="11" rx="2"/><path d="M6 2.5v.5a1.5 1.5 0 0 0 1.5 1.5h9A1.5 1.5 0 0 0 18 3v-.5"/><path d="M6 21.5V21a1.5 1.5 0 0 1 1.5-1.5h9A1.5 1.5 0 0 1 18 21v.5"/>',
    "present": '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M12 16v3M8 21l4-2 4 2"/><path d="m10.5 7.5 4 2.5-4 2.5z"/>',
    "focus_line": '<rect x="3" y="9" width="18" height="6" rx="1.5"/><path d="M6 5h12M6 19h12"/>',
    "auto_scroll": '<rect x="7" y="2.5" width="10" height="15" rx="5"/><path d="M12 6.5v4"/><path d="m9 19.5 3 2.5 3-2.5"/>',
    "speaker": '<path d="M11 5 6.5 9H4a1 1 0 0 0-1 1v4a1 1 0 0 0 1 1h2.5L11 19z"/><path d="M15 9.2a4 4 0 0 1 0 5.6"/><path d="M17.8 6.5a8 8 0 0 1 0 11"/>',
    "timer": '<circle cx="12" cy="13.5" r="7.5"/><path d="M12 9.5v4l2.5 1.8"/><path d="M9.5 2.5h5"/>',
    "clip": '<path d="m20 11.5-8.2 8.2a5 5 0 0 1-7-7l8.5-8.5a3.3 3.3 0 0 1 4.7 4.7l-8.5 8.4a1.7 1.7 0 0 1-2.4-2.4l7.7-7.6"/>',
    "pause": '<rect x="6" y="5" width="4" height="14" rx="1.2"/><rect x="14" y="5" width="4" height="14" rx="1.2"/>',
    # -- düzen ---------------------------------------------------------------
    "undo": '<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/>',
    "redo": '<path d="m15 14 5-5-5-5"/><path d="M20 9H9.5a5.5 5.5 0 0 0 0 11H13"/>',
    "trash": '<path d="M4 7h16"/><path d="M10 11v6M14 11v6"/><path d="M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12"/><path d="M9 7V4h6v3"/>',
    "copy": '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"/>',
    "clipboard": '<rect x="8" y="2.5" width="8" height="4" rx="1"/><path d="M16 4.5h2a2 2 0 0 1 2 2V20a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6.5a2 2 0 0 1 2-2h2"/>',
    "rename": '<path d="M4 20h4L19 9a2.1 2.1 0 0 0-3-3L5 17z"/><path d="M13.5 6.5l3 3"/>',
    "close": '<path d="M18 6 6 18M6 6l12 12"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "minus": '<path d="M5 12h14"/>',
    "check": '<path d="M20 6 9 17l-5-5"/>',
    "flag": '<path d="M4 22V4"/><path d="M4 4h13l-2.5 4.5L17 13H4"/>',
    "star": '<path d="m12 2.5 3.1 6.3 6.9 1-5 4.9 1.2 6.9-6.2-3.3-6.2 3.3 1.2-6.9-5-4.9 6.9-1z"/>',
    "reset": '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
    "bring_front": '<path d="M5 3h14"/><path d="m18 13-6-6-6 6"/><path d="M12 7v14"/>',
    "send_back": '<path d="M5 21h14"/><path d="m6 11 6 6 6-6"/><path d="M12 17V3"/>',
    "arrow_up": '<path d="M12 19V5"/><path d="m5 12 7-7 7 7"/>',
    "arrow_down": '<path d="M12 5v14"/><path d="m19 12-7 7-7-7"/>',
    # -- görünüm --------------------------------------------------------------
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M6.3 17.7l-1.4 1.4M19.1 4.9l-1.4 1.4"/>',
    "moon": '<path d="M20.5 14.5A8.5 8.5 0 1 1 9.5 3.5a7 7 0 0 0 11 11z"/>',
    "contrast": '<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 1 0 18z" fill="currentColor"/>',
    "compare": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M12 4v16"/>',
    "chevron_left": '<path d="m15 18-6-6 6-6"/>',
    "chevron_right": '<path d="m9 18 6-6-6-6"/>',
    "chevron_up": '<path d="m18 15-6-6-6 6"/>',
    "chevron_down": '<path d="m6 9 6 6 6-6"/>',
    "rotate_ccw": '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
    "rotate_cw": '<path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
    "pin": '<path d="M12 17v5"/><path d="M9 3h6l-1 6 4 4H6l4-4z"/>',
    "flip_h": '<path d="M12 3v18"/><path d="M8 7 3 17h5z"/><path d="M16 7l5 10h-5z"/>',
    "flip_v": '<path d="M3 12h18"/><path d="M7 8 17 3v5z"/><path d="M7 16l10 5v-5z"/>',
    "fit_width": '<path d="M3 5v14M21 5v14"/><path d="M7 12h10"/><path d="m10 9-3 3 3 3M14 9l3 3-3 3"/>',
    "fit_page": '<path d="M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3"/>',
    "zoom_in": '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/><path d="M11 8v6M8 11h6"/>',
    "zoom_out": '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/><path d="M8 11h6"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>',
    "menu": '<path d="M4 7h16M4 12h16M4 17h16"/>',
    "group": '<rect x="3" y="4" width="18" height="16" rx="3" stroke-dasharray="3 2.6"/><rect x="7" y="8.5" width="4" height="7" rx="1"/><rect x="13" y="8.5" width="4" height="7" rx="1"/>',
    "step": '<rect x="7.5" y="7.5" width="9" height="9" rx="2.5"/><path d="M2.5 12h5M16.5 12h5"/>',
    "play": '<path d="M7 4.5v15l12-7.5z"/>',
    "desk": '<rect x="3" y="4" width="7" height="9" rx="1.5"/><rect x="14" y="4" width="7" height="6" rx="1.5"/><rect x="14" y="14" width="7" height="6" rx="1.5"/><path d="M3 17h7M3 20h4"/>',
    "grid": '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
    "list": '<path d="M8 6h13M8 12h13M8 18h13"/><path d="M3.5 6h.01M3.5 12h.01M3.5 18h.01"/>',
    "layers": '<path d="m12 3 9 5-9 5-9-5z"/><path d="m3 13 9 5 9-5"/>',
    "sliders": '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
    # -- araçlar ---------------------------------------------------------------
    "select": '<path d="M5 3.5 11 20l2.3-6.7L20 11z"/><path d="m13.5 13.5 5 5"/>',
    "text": '<path d="M5 7V4.5h14V7"/><path d="M12 4.5v15"/><path d="M9 19.5h6"/>',
    "edit_text": '<path d="M4 7V5h11v2"/><path d="M9.5 5v12"/><path d="M7.5 17h4"/><path d="M14 21l.6-3L19.4 13.2a1.6 1.6 0 0 1 2.3 2.3L17 20.4z"/>',
    "ink": '<path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4z"/><path d="M14.5 5.5l3 3"/>',
    "line": '<path d="M5 19 19 5"/><path d="M10 5h9v9"/>',
    "rect": '<rect x="4" y="5" width="16" height="14" rx="2"/>',
    "oval": '<ellipse cx="12" cy="12" rx="9" ry="7"/>',
    "ruler": '<path d="M3 16.5 16.5 3 21 7.5 7.5 21z"/><path d="m7 12.5 2 2M10 9.5l3 3M13 6.5l2 2"/>',
    "bookmark": '<path d="M6.5 3.5h11v17L12 16.5l-5.5 4z"/>',
    "summary": '<path d="M5 3.5h10l4 4v13H5z"/><path d="M8 9h4M8 12.5h8M8 16h8"/>',
    "folder_search": '<path d="M3 18V5.5A1.5 1.5 0 0 1 4.5 4H9l2 2.5h7.5A1.5 1.5 0 0 1 20 8v2"/><path d="M3 18a1.5 1.5 0 0 0 1.5 1.5H10"/><circle cx="15.5" cy="15.5" r="3.5"/><path d="m18.2 18.2 2.8 2.8"/>',
    "indent": '<path d="M4 5h16M11 10h9M11 14h9M4 19h16"/><path d="m4 9.5 3 2.5-3 2.5"/>',
    "outdent": '<path d="M4 5h16M11 10h9M11 14h9M4 19h16"/><path d="m7 9.5-3 2.5 3 2.5"/>',
    "underline": '<path d="M7 4v7a5 5 0 0 0 10 0V4"/><path d="M5 20.5h14"/>',
    "strike": '<path d="M16.5 7.5C16 5.6 14.3 4.5 12 4.5c-2.6 0-4.4 1.3-4.4 3.3 0 1.3.8 2.3 2.4 3"/><path d="M4 12.5h16"/><path d="M14.8 14.5c1 .6 1.6 1.4 1.6 2.5 0 1.9-1.9 3-4.4 3s-4.3-1.2-4.7-3.2"/>',
    "link": '<path d="M10 14a4 4 0 0 0 5.7 0l3.1-3.1a4 4 0 0 0-5.7-5.7L11.8 6.5"/><path d="M14 10a4 4 0 0 0-5.7 0l-3.1 3.1a4 4 0 0 0 5.7 5.7l1.3-1.3"/>',
    "highlight": '<path d="m14 4 6 6-8.5 8.5H8.5v-3z"/><path d="M8.5 18.5 6 21H3"/><path d="m11 7 6 6"/>',
    "redact": '<rect x="3" y="5" width="18" height="14" rx="2"/><rect x="6.5" y="9.5" width="11" height="5" rx="1" fill="currentColor"/>',
    "number": '<circle cx="12" cy="12" r="9"/><path d="M10.5 9 12.5 7.5v9"/>',
    "sign": '<path d="M3 17c3-1 4-9 6-9s-1 9 1 9 3-5 5-5 1 4 3 4 2-1 3-2"/><path d="M3 21h18"/>',
    "stamp": '<path d="M5 21h14"/><path d="M4 17.5v-2A2.5 2.5 0 0 1 6.5 13h11a2.5 2.5 0 0 1 2.5 2.5v2a.5.5 0 0 1-.5.5h-15a.5.5 0 0 1-.5-.5z"/><path d="M14 13V9.5c0-1.5 1.5-2 1.5-4a3.5 3.5 0 0 0-7 0c0 2 1.5 2.5 1.5 4V13"/>',
    "privacy": '<path d="M12 3 4.5 6v5.5c0 4.6 3.2 8.4 7.5 9.5 4.3-1.1 7.5-4.9 7.5-9.5V6z"/><path d="M9.5 11.5h5v4h-5z"/><path d="M10.5 11.5V10a1.5 1.5 0 0 1 3 0v1.5"/>',
    "workflow": '<rect x="3" y="4" width="6" height="6" rx="1.5"/><rect x="15" y="14" width="6" height="6" rx="1.5"/><path d="M9 7h3a3 3 0 0 1 3 3v4"/><path d="m13 12 2 2 2-2"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="1.5"/>',
    "grip": '<path d="M9 6h.01M9 12h.01M9 18h.01M15 6h.01M15 12h.01M15 18h.01"/>',
    "eye": '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    "shield": '<path d="M12 3 4.5 6v5.5c0 4.6 3.2 8.4 7.5 9.5 4.3-1.1 7.5-4.9 7.5-9.5V6z"/><path d="m9 12 2 2 4-4"/>',
    "compress": '<path d="M4 14h6v6"/><path d="M20 10h-6V4"/><path d="m14 10 7-7"/><path d="m3 21 7-7"/>',
    "blur": '<circle cx="12" cy="12" r="2.5"/><circle cx="12" cy="12" r="6.5" stroke-dasharray="2.2 2.6"/><circle cx="12" cy="12" r="10" stroke-dasharray="1.2 3.4"/>',
    "note": '<path d="M5 4h14v11l-5 5H5z"/><path d="M14 20v-5h5"/><path d="M8 9h8M8 12.5h5"/>',
    "comment": '<path d="M4 5h16v11H9l-5 4z"/><path d="M8 9h8M8 12h5"/>',
    "form": '<rect x="3" y="4" width="18" height="16" rx="2"/><rect x="6" y="8" width="12" height="3" rx="0.5"/><rect x="6" y="14" width="3" height="3" rx="0.5"/><path d="M12 15.5h6"/>',
    "printer": '<path d="M7 9V4h10v5"/><rect x="3" y="9" width="18" height="8" rx="2"/><rect x="7" y="14" width="10" height="6"/><path d="M17.5 12h.01"/>',
    "calc": '<rect x="5" y="3" width="14" height="18" rx="2"/><rect x="8" y="6" width="8" height="3"/><path d="M8.5 13h.01M12 13h.01M15.5 13h.01M8.5 17h.01M12 17h.01M15.5 17h.01"/>',
    "headfoot": '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M5 7.5h14M5 16.5h14"/><path d="M9 19h6"/>',
    "text_select": '<path d="M4 6h16"/><path d="M4 12h10"/><path d="M4 18h16"/><path d="M17 10v6"/><path d="M15 16h4"/>',
    "crop": '<path d="M6 2v14a2 2 0 0 0 2 2h14"/><path d="M18 22V8a2 2 0 0 0-2-2H2"/>',
    # -- bilgi ---------------------------------------------------------------
    "warning": '<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/>',
    "lock": '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    "unlock": '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 7.5-2"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 16v-5M12 8h.01"/>',
    "phone": '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>',
    "scan": '<path d="M4 8V5a1 1 0 0 1 1-1h3M16 4h3a1 1 0 0 1 1 1v3M20 16v3a1 1 0 0 1-1 1h-3M8 20H5a1 1 0 0 1-1-1v-3M4 12h16"/>',
    "cloud": '<path d="M7 18a4 4 0 0 1-.5-7.97A6 6 0 0 1 18 9.5 4.5 4.5 0 0 1 17.5 18z"/>',
    "folder_open": '<path d="M3 8V6a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v1"/><path d="M3 10h18l-2 8H5z"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1"/>',
    "convert": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/><path d="M9 14h6M13 12l2 2-2 2"/>',
    "split": '<rect x="4" y="3" width="7" height="18" rx="1.5"/><rect x="13" y="3" width="7" height="18" rx="1.5"/>',
    "image_pdf": '<rect x="3" y="5" width="13" height="13" rx="2"/><circle cx="8" cy="10" r="1.5"/><path d="M3 15l4-3 4 3 5-4"/><path d="M19 8v11H9"/>',
    "pages": '<rect x="7" y="3" width="12" height="16" rx="2"/><path d="M5 7v12a2 2 0 0 0 2 2h9"/>',
    "exit": '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="M16 17l5-5-5-5M21 12H9"/>',
    "one_to_one": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M8 10l2-1.5V15M14 9v6M17 9v6"/>',
    "flatten": '<path d="M3 8l9-4 9 4-9 4z"/><path d="M3 15l9 4 9-4"/>',
    "share": '<circle cx="6" cy="12" r="2.5"/><circle cx="18" cy="6" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M8.2 10.8l7.6-3.6M8.2 13.2l7.6 3.6"/>',
    "update": '<path d="M12 4v10"/><path d="M8 10l4 4 4-4"/><path d="M5 19h14"/>',
    "app": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/><rect x="8.5" y="13" width="7" height="3.5" rx="0.8" fill="currentColor"/>',
}

# İki tonlu görünüm: bu simgelerin yazılı sıradaki (0'dan) öğeleri aynı rengin
# açık tonuyla doldurulur. Kapalı bir gövdesi olmayan simgeler çizgi kalır.
_DUO: Dict[str, tuple] = {
    **dict.fromkeys((
        "open", "file", "file_plus", "save", "image", "images", "folder", "watermark", "clipboard", "rename",
        "star", "moon", "sun", "pin", "zoom_in", "zoom_out", "search", "play", "layers", "select", "ink", "rect",
        "oval", "highlight", "redact", "number", "privacy", "eye", "shield", "blur", "note", "comment", "form",
        "calc", "headfoot", "warning", "lock", "unlock", "info", "app", "book", "page_one", "scroll_page", "present",
        "ruler", "bookmark", "summary", "focus_line", "auto_scroll", "speaker", "timer"), (0,)),
    "file_copy": (0,), "copy": (0,), "merge": (0, 1), "pause": (0, 1), "flag": (1,), "trash": (2,), "stamp": (1,), "printer": (1,),
    "group": (1, 2), "step": (0,), "desk": (0, 1, 2), "grid": (0, 3), "flip_h": (1,), "flip_v": (1,), "scissors": (0, 1), "compare": (0,),
}
_ELEM = re.compile(r"<[^>]+?/>")
_logo_renderer = None
_LOGO = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 34 34"><rect width="34" height="34" rx="10" fill="#0b5d57"/>'
    '<path d="M10.5 7.5H19l6 6V26a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 9 26V9a1.5 1.5 0 0 1 1.5-1.5z" fill="#fff"/>'
    '<path d="M19 7.5l6 6h-4.5A1.5 1.5 0 0 1 19 12z" fill="#8fd0c6"/>'
    '<rect x="12" y="17" width="10" height="4.5" rx="1" fill="#0b5d57"/>'
    '<circle cx="25" cy="24.5" r="3.5" fill="#ff7a5c" stroke="#0b5d57" stroke-width="1.5"/></svg>')


def names():
    return sorted(_PATHS)


def svg_bytes(name: str, color: str, stroke: float = 1.75) -> bytes:
    n = -1

    def tint(m):
        nonlocal n
        n += 1
        el = m.group(0)
        return el if n not in _DUO.get(name, ()) or "fill=" in el \
            else el[:-2] + ' fill="currentColor" fill-opacity="0.2"/>'
    body = _ELEM.sub(tint, _PATHS[name]).replace("currentColor", color)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="{stroke}" stroke-linecap="round" '
        f'stroke-linejoin="round">{body}</svg>'
    ).encode("utf-8")


# Aynı (ad, renk) için QSvgRenderer'ı tekrar kurmamak adına küçük önbellek
_renderers: Dict[tuple, QSvgRenderer] = {}


def _renderer(name: str, color: str) -> QSvgRenderer:
    key = (name, color)
    r = _renderers.get(key)
    if r is None:
        r = QSvgRenderer(QByteArray(svg_bytes(name, color)))
        _renderers[key] = r
    return r


class _SvgIconEngine(QIconEngine):
    """Rengini çizim anında temadan ve duruma göre seçen ikon motoru."""

    def __init__(self, name: str, role: str = "default"):
        super().__init__()
        self._name = name
        self._role = role

    def _color(self, mode: QIcon.Mode, state: QIcon.State) -> str:
        t = theme.current()
        if mode == QIcon.Mode.Disabled:
            return t["icon_disabled"]
        if self._role == "accent":
            return t["accent"]
        if self._role == "danger":
            return t["danger"]
        if self._role == "on_accent":
            return t["on_accent"]
        if self._role == "toggle" and state == QIcon.State.On:
            return t["accent_text"]
        if state == QIcon.State.On:
            return t["icon_on"]
        if mode in (QIcon.Mode.Active, QIcon.Mode.Selected):
            return t["icon_hover"]
        return t["icon"]

    def paint(self, painter: QPainter, rect: QRect, mode: QIcon.Mode, state: QIcon.State):
        _renderer(self._name, self._color(mode, state)).render(painter, QRectF(rect))

    def _render(self, size: QSize, mode, state, scale: float) -> QPixmap:
        w = max(1, int(round(size.width() * scale)))
        h = max(1, int(round(size.height() * scale)))
        pm = QPixmap(w, h)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.paint(p, QRect(QPoint(0, 0), QSize(w, h)), mode, state)
        p.end()
        pm.setDevicePixelRatio(scale)
        return pm

    def pixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State) -> QPixmap:
        return self._render(size, mode, state, 1.0)

    def scaledPixmap(self, size: QSize, mode: QIcon.Mode, state: QIcon.State, scale: float) -> QPixmap:
        return self._render(size, mode, state, max(1.0, scale))

    def clone(self) -> QIconEngine:
        return _SvgIconEngine(self._name, self._role)

    def key(self) -> str:
        return "pdfannotator-svg"


def icon(name: str, role: str = "default") -> QIcon:
    """role: default | accent | danger | on_accent | toggle (seçiliyken vurgu rengi)"""
    if name not in _PATHS:
        raise KeyError(f"Bilinmeyen ikon: {name}")
    return QIcon(_SvgIconEngine(name, role))


def logo_pixmap(size: int, scale: float = 1.0) -> QPixmap:
    """Tuval logosu (kendi renkleriyle; temadan bağımsız)."""
    global _logo_renderer
    if _logo_renderer is None:
        _logo_renderer = QSvgRenderer(QByteArray(_LOGO.encode("utf-8")))
    w = max(1, int(round(size * scale)))
    pm = QPixmap(w, w)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    _logo_renderer.render(p, QRectF(0, 0, w, w))
    p.end()
    pm.setDevicePixelRatio(scale)
    return pm


def logo_icon() -> QIcon:
    ic = QIcon()
    for s in (16, 20, 24, 32, 48, 64, 128, 256):
        ic.addPixmap(logo_pixmap(s))
    return ic


def pixmap(name: str, size: int, color: Optional[str] = None, scale: float = 1.0) -> QPixmap:
    """Etiket vb. için düz renkli ikon görüntüsü."""
    color = color or theme.current()["icon"]
    w = max(1, int(round(size * scale)))
    pm = QPixmap(w, w)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    _renderer(name, color).render(p, QRectF(0, 0, w, w))
    p.end()
    pm.setDevicePixelRatio(scale)
    return pm

"""
lightmodes.py
=============
Okuma ışığı: sayfanın kâğıt/mürekkep renkleri (arayüzsüz çekirdek).

Açık kipler kâğıdı boyar (beyaz → kâğıt, siyah → mürekkep). Koyu kipler önce açıklığı ters çevirir ama
RENK TONUNU korur (kırmızı yazı kırmızı kalır), sonra aynı biçimde boyar. Koyu kiplerde fotoğraflar isteğe bağlı
olarak ters çevrilmez, yalnızca hafifçe kısılır; sayfanın tamamını kaplayan resim (taranmış sayfa) metin sayılır.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Tuple

import numpy as np

PHOTO_MAX_COVER = 0.55       # sayfanın bundan fazlasını kaplayan resim taranmış sayfadır, korunmaz
PHOTO_MIN_SIDE = 24.0        # pt; daha küçükler (simge, çizgi) korunmaz
PHOTO_DIM = 0.88             # koyu kipte korunan fotoğrafın parlaklığı


@dataclass(frozen=True)
class LightMode:
    key: str
    name: str
    paper: str
    ink: str
    canvas: str              # sayfanın çevresi
    dark: bool = False


MODES: Tuple[LightMode, ...] = (
    LightMode("beyaz", "Gündüz", "#ffffff", "#000000", "#e4ebe9"),
    LightMode("krem", "Krem", "#fbf5e6", "#2b251c", "#e9e1cd"),
    LightMode("sepya", "Sepya", "#f1e2c4", "#46341f", "#dccaa6"),
    LightMode("gri", "Gri", "#d8dbd9", "#1e2322", "#c2c7c4"),
    LightMode("yesil", "Adaçayı", "#dbe8d6", "#1d2a1e", "#c3d4bd"),
    LightMode("gunbatimi", "Gün batımı", "#f7d6b2", "#3a2212", "#e2b98d"),
    LightMode("alaca", "Alacakaranlık", "#2c3639", "#d2dad8", "#20282b", True),
    LightMode("gece", "Gece", "#171b1a", "#c2cac7", "#0e1110", True),
    LightMode("siyah", "Siyah", "#000000", "#a9b0ae", "#000000", True),
    LightMode("kizil", "Kızıl gece", "#150504", "#d8806c", "#0b0202", True),
)
BY_KEY: Dict[str, LightMode] = {m.key: m for m in MODES}
DEFAULT = "beyaz"
NIGHT = "gece"


def normalize(value) -> str:
    """Eski `bool` (gece modu) ve ayardan gelen değerleri kip anahtarına çevirir; "beyaz" = ""."""
    if value is True:
        return NIGHT
    key = str(value or "")
    return key if key in BY_KEY and key != DEFAULT else ""


def mode(value) -> LightMode:
    return BY_KEY[normalize(value) or DEFAULT]


def is_dark(value) -> bool:
    return mode(value).dark


def _rgb(hexa: str) -> Tuple[int, int, int]:
    return tuple(int(hexa[i:i + 2], 16) for i in (1, 3, 5))


def contrast(a: str, b: str) -> float:
    """WCAG karşıtlık oranı (1–21)."""
    def lum(h):
        c = [x / 255 for x in _rgb(h)]
        c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def recolor(rgb: np.ndarray, value, keep: Iterable[Tuple[int, int, int, int]] = ()) -> np.ndarray:
    """(h, w, 3) uint8 görüntüyü kipe göre boyar. `keep`: korunacak fotoğraf kutuları (x0, y0, x1, y1 piksel)."""
    key = normalize(value)
    if not key:
        return rgb
    m = BY_KEY[key]
    paper, ink = _rgb(m.paper), _rgb(m.ink)
    out = np.empty_like(rgb)
    if m.dark:
        # HSL açıklığını ters çevir: c' = c + (255 - enbüyük - enküçük); ton ve doygunluk değişmez
        hi, lo = rgb.max(axis=2).astype(np.int16), rgb.min(axis=2).astype(np.int16)
        shift = 255 - hi - lo
    for c in range(3):
        lut = np.array([round(ink[c] + (paper[c] - ink[c]) * v / 255) for v in range(256)], np.uint8)
        if m.dark:
            lut = lut[::-1]                     # ters çevrilmiş 255 = mürekkep, 0 = kâğıt
            out[..., c] = lut[(rgb[..., c].astype(np.int16) + shift).clip(0, 255)]
        else:
            out[..., c] = lut[rgb[..., c]]
    if m.dark:
        h, w = rgb.shape[:2]
        for x0, y0, x1, y1 in keep:
            x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
            if x1 > x0 and y1 > y0:
                out[y0:y1, x0:x1] = (rgb[y0:y1, x0:x1] * PHOTO_DIM).astype(np.uint8)
    return out


def photo_boxes(page) -> List[Tuple[float, float, float, float]]:
    """Sayfadaki korunacak fotoğraflar (görünen sayfa koordinatında, pt). `page`: pymupdf sayfası."""
    import pymupdf
    pr = page.rect
    area = max(1.0, pr.width * pr.height)
    out = []
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) * page.rotation_matrix & pr
        if r.is_empty or r.width < PHOTO_MIN_SIDE or r.height < PHOTO_MIN_SIDE:
            continue
        if r.width * r.height <= PHOTO_MAX_COVER * area:
            out.append((r.x0 - pr.x0, r.y0 - pr.y0, r.x1 - pr.x0, r.y1 - pr.y0))
    return out


def scheduled(hour: int, day: str, night: str, start: int, end: int) -> str:
    """Saate göre kip: `start` ≤ saat < `end` (gece yarısını aşabilir) ise gece kipi."""
    at_night = start <= hour < end if start < end else hour >= start or hour < end
    return night if at_night else day

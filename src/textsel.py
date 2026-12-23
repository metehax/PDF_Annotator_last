"""
textsel.py
==========
Sayfadaki kelimeler üzerinde seçim (arayüzsüz). Kelime = (x0, y0, x1, y1, metin, blok, satır, sıra), görünen sayfa
koordinatında ve okuma sırasında (`PDFDocument.words`).
"""

from __future__ import annotations

from typing import List, Optional, Tuple

from PySide6.QtCore import QRectF

Word = tuple


def nearest_word(words: List[Word], x: float, y: float, limit: float = 1e9) -> Optional[int]:
    """Noktaya en yakın kelime. Aynı satırdakiler öne geçer; `limit` pt'den uzaksa None."""
    best, best_d = None, None
    for i, w in enumerate(words):
        dx = max(w[0] - x, 0.0, x - w[2])
        dy = max(w[1] - y, 0.0, y - w[3])
        if dy == 0 and dx == 0:
            # satır kutuları çakışabilir: ortası noktaya en yakın satır seçilsin
            d = abs((w[1] + w[3]) / 2 - y) * 0.01
        else:
            d = dx + dy * 4
        if best_d is None or d < best_d:
            best, best_d = i, d
    if best is None:
        return None
    w = words[best]
    far = max(w[1] - y, 0.0, y - w[3])
    side = max(w[0] - x, 0.0, x - w[2])
    return best if far <= limit and side <= max(limit, (w[3] - w[1]) * 3) else None


def flow_range(words: List[Word], a: Tuple[float, float], b: Tuple[float, float]) -> List[Word]:
    """a'dan b'ye metin akışında kalan kelimeler (uçlar dahil)."""
    i, j = nearest_word(words, *a), nearest_word(words, *b)
    if i is None or j is None:
        return []
    if i > j:
        i, j = j, i
    return words[i:j + 1]


def line_rects(words: List[Word]) -> List[QRectF]:
    """Kelimeleri satır satır tek kutuda toplar; üst üste binen satır kutuları ortadan ayrılır (çift boyanmasın)."""
    out: List[QRectF] = []
    last = None
    for x0, y0, x1, y1, _t, b, ln, _n in words:
        r = QRectF(x0, y0, x1 - x0, y1 - y0)
        if last == (b, ln) and out:
            out[-1] = out[-1].united(r)
        else:
            out.append(r)
        last = (b, ln)
    for p, q in zip(out, out[1:]):
        if p.top() < q.top() < p.bottom() and p.left() < q.right() and q.left() < p.right() \
                and p.bottom() - q.top() < 0.6 * min(p.height(), q.height()):
            mid = (p.bottom() + q.top()) / 2
            p.setBottom(mid)
            q.setTop(mid)
    return out


def flow_rects(words: List[Word], a: Tuple[float, float], b: Tuple[float, float]) -> List[QRectF]:
    return line_rects(flow_range(words, a, b))


def words_in(words: List[Word], rect: QRectF) -> List[Word]:
    """Merkezi kutunun içinde kalan kelimeler."""
    return [w for w in words if rect.contains((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)]


def words_under(words: List[Word], rects: List[QRectF]) -> List[Word]:
    """İşaret kutularının altındaki kelimeler (vurgulanan metni okumak için)."""
    return [w for w in words if any(r.contains((w[0] + w[2]) / 2, (w[1] + w[3]) / 2) for r in rects)]


def joined(words: List[Word]) -> str:
    """Satır sonları boşluk olur; satır sonunda tireyle bölünmüş kelime birleştirilir."""
    out, last = "", None
    for w in words:
        key = (w[5], w[6])
        if last is None:
            out = w[4]
        elif key != last and out.endswith("-") and len(out) > 1 and out[-2].isalpha() and w[4][:1].islower():
            out = out[:-1] + w[4]
        else:
            out += " " + w[4]
        last = key
    return out.strip()


def link_text(d: dict) -> str:
    """Bağlantının nereye gittiği (ipucu metni)."""
    if d.get("uri"):
        return str(d["uri"])
    if d.get("page", -1) is not None and isinstance(d.get("page"), int) and d["page"] >= 0 and not d.get("file"):
        return f"Sayfa {d['page'] + 1}"
    return str(d.get("file") or d.get("nameddest") or d.get("name") or "Bağlantı")

"""
outline.py
==========
İçindekiler (PDF yer imleri) üzerinde düzenleme işlemleri (arayüzsüz).

Liste, PyMuPDF'in `get_toc(False)` biçimindedir: [düzey, başlık, sayfa(1 tabanlı), hedef]. Bir başlığın dalı, kendisi ve
ardından gelen daha derin düzeydekilerdir. Her işlev yeni liste ve düzenlenen satırın yeni yerini döndürür.
"""

from __future__ import annotations

import copy
from typing import List, Optional, Tuple

import pymupdf as fitz

Toc = List[list]


def read(doc) -> Toc:
    return [list(e) for e in doc.get_toc(False)]


def write(doc, toc: Toc) -> None:
    """Listeyi belgeye yazar; düzeyler geçerli hâle getirilir."""
    out = []
    for lv, title, page, dest in fix_levels(toc):
        d = {k: v for k, v in dest.items() if k != "xref"} if isinstance(dest, dict) else {}
        if isinstance(page, int) and 1 <= page <= doc.page_count:
            to = d.get("to")
            d.update(kind=fitz.LINK_GOTO, page=page - 1, to=to if isinstance(to, fitz.Point) else fitz.Point(0, 0), zoom=d.get("zoom") or 0)
            out.append([lv, title, page, d])
        else:
            out.append([lv, title, -1, d or {"kind": fitz.LINK_NONE}])
    doc.set_toc(out, collapse=0)


def fix_levels(toc: Toc) -> Toc:
    """İlk başlık 1. düzeydir; bir başlık öncekinden en çok bir düzey derin olabilir."""
    out, prev = [], 0
    for e in toc:
        e = list(e) + [None] * (4 - len(e))
        e[0] = max(1, min(int(e[0]), prev + 1))
        prev = e[0]
        out.append(e)
    return out


def branch(toc: Toc, i: int) -> int:
    """i'deki başlığın dalının bittiği yer (dahil değil)."""
    j = i + 1
    while j < len(toc) and toc[j][0] > toc[i][0]:
        j += 1
    return j


def add(toc: Toc, title: str, page: int, level: Optional[int] = None) -> Tuple[Toc, int]:
    """Yeni başlığı sayfa sırasına göre yerleştirir; düzey verilmezse önceki başlığınki."""
    toc = copy.deepcopy(toc)
    i = 0
    for k, e in enumerate(toc):
        if isinstance(e[2], int) and e[2] <= page:
            i = k + 1
    lv = level or (toc[i - 1][0] if i else 1)
    toc.insert(i, [lv, title, page, None])
    return fix_levels(toc), i


def rename(toc: Toc, i: int, title: str) -> Tuple[Toc, int]:
    toc = copy.deepcopy(toc)
    toc[i][1] = title
    return toc, i


def retarget(toc: Toc, i: int, page: int) -> Tuple[Toc, int]:
    toc = copy.deepcopy(toc)
    toc[i][2], toc[i][3] = page, None
    return toc, i


def remove(toc: Toc, i: int, with_children: bool = False) -> Tuple[Toc, int]:
    """Başlığı siler; alt başlıklar kalacaksa bir düzey yükselir."""
    toc = copy.deepcopy(toc)
    j = branch(toc, i)
    if with_children:
        del toc[i:j]
    else:
        for e in toc[i + 1:j]:
            e[0] -= 1
        del toc[i]
    return fix_levels(toc), min(i, len(toc) - 1)


def indent(toc: Toc, i: int, step: int) -> Tuple[Toc, int]:
    """Dalı bir düzey içeri (+1) ya da dışarı (-1) alır; olamıyorsa liste değişmez."""
    new = toc[i][0] + step
    if new < 1 or i == 0 or new > toc[i - 1][0] + 1:
        return toc, i
    toc = copy.deepcopy(toc)
    for e in toc[i:branch(toc, i)]:
        e[0] += step
    return fix_levels(toc), i


def move(toc: Toc, i: int, step: int) -> Tuple[Toc, int]:
    """Dalı aynı düzeydeki komşusunun önüne / arkasına taşır; komşu yoksa liste değişmez."""
    j, lv = branch(toc, i), toc[i][0]
    if step < 0:
        k = i - 1
        while k >= 0 and toc[k][0] > lv:
            k -= 1
        if k < 0 or toc[k][0] != lv:
            return toc, i
        out = toc[:k] + toc[i:j] + toc[k:i] + toc[j:]
        return copy.deepcopy(out), k
    if j >= len(toc) or toc[j][0] != lv:
        return toc, i
    e = branch(toc, j)
    out = toc[:i] + toc[j:e] + toc[i:j] + toc[e:]
    return copy.deepcopy(out), i + (e - j)


def suggest_title(page) -> str:
    """Sayfadaki en büyük yazılı satır (yer imi adı önerisi)."""
    best, size = "", 0.0
    for b in page.get_text("dict").get("blocks", []):
        for ln in b.get("lines", []) if b.get("type", 0) == 0 else []:
            text = " ".join("".join(s["text"] for s in ln["spans"]).split())
            big = max((s["size"] for s in ln["spans"]), default=0)
            if len(text) > 1 and big > size + 0.5:
                best, size = text, big
    return best[:80]

"""
mw_common.py
============
MainWindow ve mixin'lerin ortak sabitleri (araç listesi, kısayollar, dosya süzgeçleri) ve küçük istisna sınıfı.
"""

from __future__ import annotations

import os

import importers
from pdf_engine import IMAGE_EXTS


RECENT_MAX = 8
PALETTE_RECENT_MAX = 5

# Komut paleti eş anlamlıları: (başlıkta geçen küçük harfli parça, aranabilecek kelimeler)
PALETTE_KEYWORDS = (
    ("metin seç", "kopyala metin panoya yazı al seçme copy ocr"),
    ("tüm metni", "kopyala metin ocr yazı çıkar panoya"),
    ("gizle", "sansür karart sakla sil kvkk redact"),
    ("sansür", "gizle karart sakla kvkk redact"),
    ("bulanık", "blur mozaik gizle sansür"),
    ("farklı kaydet", "yeni dosya save as isim"),
    ("kopya olarak", "özgün korunur yedek kopya"),
    ("tümünü kaydet", "hepsi hepsini tüm sekmeler toplu"),
    ("otomatik kaydet", "autosave kendiliğinden üzerine yaz"),
    ("kaydet", "kayıt save yaz"),
    ("imza", "imzala signature el yazısı elektronik"),
    ("dijital", "pfx sertifika imzala doğrula"),
    ("damga", "kaşe mühür stamp"),
    ("tara", "tarayıcı scan telefon kamera fotoğraf"),
    ("ocr", "metin tanıma taranmış okuma"),
    ("filigran", "watermark damga yazı arka plan"),
    ("parola", "şifre kilit güvenlik koruma"),
    ("sıkıştır", "küçült boyut dosya"),
    ("birleştir", "merge ekle pdf"),
    ("böl", "ayır split sayfa parça"),
    ("kırp", "crop kes yakala ekran görüntüsü"),
    ("yazdır", "print yazıcı"),
    ("form", "doldur alan"),
    ("yorum", "not açıklama"),
    ("numara", "sayfa numarası bates"),
    ("döndür", "çevir rotate"),
    ("paylaş", "telefon qr gönder"),
    ("kvkk", "kişisel veri tc gizle karart"),
    ("karşılaştır", "fark compare"),
    ("word", "docx dönüştür"),
    ("excel", "xlsx tablo dönüştür"),
    ("tema", "karanlık gece koyu açık renk"),
    ("kalem", "çiz serbest ink"),
    ("fosforlu", "vurgula işaretle highlight"),
    ("resim", "görsel foto ekle image"),
)
_IMG_PATTERNS = " ".join("*" + e for e in IMAGE_EXTS)


def _patterns(exts) -> str:
    return " ".join("*" + e for e in exts)


OPEN_FILTER = (f"Açılabilen tüm dosyalar (*.pdf {_IMG_PATTERNS} {_patterns(importers.IMPORT_EXTS)});;PDF (*.pdf);;"
               f"Resimler ({_IMG_PATTERNS} {_patterns(importers.PHOTO_EXTS)});;"
               f"UYAP, Word, Excel, PowerPoint ({_patterns(('.udf',) + importers.OFFICE_EXTS)});;"
               f"E-posta ({_patterns(importers.MAIL_EXTS)});;"
               f"E-kitap ve metin ({_patterns(importers.BOOK_EXTS + importers.TEXT_EXTS)})")

# (anahtar, ad, ikon, açıklama, arama kutusunda bulunması için eş anlamlılar)
TOOLS = [
    ("select", "Seç", "select", "İşaretleri seç, taşı ve boyutlandır", ""),
    ("copytext", "Metin seç", "text_select", "Alan sürükleyip metni kopyala (taranmışsa OCR otomatik)", "kopyala panoya ocr"),
    ("text", "Yeni yazı", "text", "Sayfaya yazı ekle", "metin ekle yaz"),
    ("edit", "Var olanı düzenle", "edit_text", "Sayfadaki mevcut yazıyı değiştir", "metin düzenle yazıyı değiştir"),
    ("ink", "Kalem", "ink", "Serbest çizim", "çiz karala"),
    ("line", "Çizgi / ok", "line", "Çizgi ya da ok çiz", "çiz"),
    ("rect", "Dörtgen", "rect", "Dörtgen çiz", "çiz şekil kutu kare"),
    ("oval", "Oval", "oval", "Oval çiz", "çiz şekil daire"),
    ("measure", "Ölç", "ruler", "Uzunluk ya da alan ölç; plan ölçeği ayarlanabilir", "ölçüm mesafe alan metrekare cetvel plan"),
    ("highlight", "Vurgula", "highlight", "Yazının üzerinden geçerek fosforlu kalemle vurgula", "fosforlu"),
    ("underline", "Altını çiz", "underline", "Seçtiğiniz yazının altını çiz", "alt çizgi"),
    ("strike", "Üstünü çiz", "strike", "Seçtiğiniz yazının üstünü çiz", "üstü çizili iptal"),
    ("redact", "Karart", "redact", "Kaydedince altındaki metin ve resim KALICI silinir", "gizle sansürle"),
    ("blur", "Bulanıklaştır", "blur", "Bir alanı bulanıklaştır ya da mozaikle (kalıcı)", "gizle mozaik buzla"),
    ("image", "Resim", "image", "Sayfaya resim yerleştir", "ekle fotoğraf logo"),
    ("stamp", "Damga", "stamp", "Hazır ya da kendi damganızı basın", "ekle kaşe"),
    ("sign", "İmza", "sign", "Kayıtlı elektronik imzanızı tek tıkla basın", "ekle"),
    ("note", "Yapışkan not", "note", "Sayfaya not ekle; Yorumlar panelinde görünür", "ekle yorum"),
    ("link", "Bağlantı", "link", "Bir alanı sayfaya, web ya da e-posta adresine bağla", "ekle köprü url adres"),
    ("number", "Numara", "number", "Sıra numarası koy", "ekle numarala balon"),
    ("form", "Form alanı", "form", "Doldurulabilir form alanı oluştur (metin, onay, liste, tarih…)", "ekle"),
    ("crop", "Alanı resim olarak al", "crop", "Bir alanı görsel olarak yakala; sayfa değişmez", "kırp yakala ekran görüntüsü"),
]

TOOL_NAMES = {t[0]: t[1] for t in TOOLS}

# Tek harfli araç kısayolları (yazı yazılan alanlarda devreye girmez)
TOOL_KEYS = {"select": "V", "text": "T", "edit": "E", "ink": "P", "highlight": "H", "line": "L",
             "rect": "R", "oval": "O", "redact": "X", "image": "I", "number": "N", "stamp": "S", "crop": "C",
             "blur": "B", "note": "M", "form": "F", "sign": "G", "copytext": "K",
             "underline": "U", "strike": "J", "link": "W", "measure": "D"}

APP_ID = "PDFAnnotator.Belge"

CANVAS_BOTTOM_INSET = 88   # araç çubuğu için çizim alanının altında bırakılan boşluk (px)
# Alt çubuktaki düğmeler: (anahtar, ad, simge, araçlar). Birden çok aracı olan düğmenin çeşitleri özellik
# çubuğunun başında, "add" grubununkiler açılan menüde görünür.
TOOL_GROUPS = [
    ("select", "Seç", "select", ("select", "copytext")),
    ("text", "Yazı", "text", ("text", "edit")),
    ("draw", "Çiz", "ink", ("ink", "line", "rect", "oval", "measure")),
    ("mark", "Vurgula", "highlight", ("highlight", "underline", "strike")),
    ("hide", "Gizle", "redact", ("redact", "blur")),
    ("add", "Ekle", "plus", ("image", "stamp", "sign", "note", "link", "number", "form", "crop")),
]
TOOL_GROUP_OF = {k: g[0] for g in TOOL_GROUPS for k in g[3]}
# Arama kutusu boşken en üstte görünen komutlar
# ☰ menüsünde doğrudan görünen günlük işler (None = ayraç); kalan her şey "Tüm komutlar" altında ve aramada
SIMPLE_MENU = ["Aç…", "Son açılanlar", "Kaydet", "Farklı kaydet…", "Yazdır…", None,
               "Birleştir…", "Böl…", "Tara…", "Görselleri PDF'e çevir…", None,
               "Kişisel verileri bul ve karart (KVKK)…", "OCR (metin tanıma)…", "Parola koruması…",
               "Sıkıştırarak kaydet…"]
FREQUENT = ["Kaydet", "Aç", "Birleştir", "Sayfaları toplu döndür", "Kişisel verileri bul ve karart (KVKK)",
            "Sayfa numarası, üstbilgi ve altbilgi", "OCR (metin tanıma)", "Parola koruması", "Yazdır"]
TEXT_COLORS = [("Siyah", "#000000"), ("Lacivert", "#1d3557"), ("Kırmızı", "#d62828"), ("Mavi", "#1565c0"),
               ("Yeşil", "#2e7d32"), ("Turuncu", "#e65100"), ("Mor", "#6a1b9a"), ("Gri", "#616161"),
               ("Beyaz", "#ffffff")]
TEXT_BACKGROUNDS = [("Beyaz", "#ffffff"), ("Sarı", "#ffee66"), ("Pembe", "#f799d1"), ("Yeşil", "#7bed66"),
                    ("Mavi", "#a8d8ff"), ("Turuncu", "#ffc48a"), ("Mor", "#d9c2ff"), ("Kırmızı", "#ff9b9b"),
                    ("Gri", "#e0e0e0")]


class _OpenCancelled(Exception):
    """Kullanıcı parola sorusunu iptal etti."""


def short_tab_name(name: str, max_chars: int = 30) -> str:
    """Uzun dosya adını ortadan değil, başı + sonu (uzantı dahil) görünecek biçimde kısaltır: 'uzun_belge…son.pdf'."""
    if len(name) <= max_chars:
        return name
    stem, ext = os.path.splitext(name)
    tail = stem[-4:] if len(stem) > 8 else ""
    keep = max(4, max_chars - len(ext) - len(tail) - 1)
    return stem[:keep].rstrip() + "…" + tail + ext

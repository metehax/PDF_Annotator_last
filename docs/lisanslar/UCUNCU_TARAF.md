# Lisanslar

- **Tuval'in kendi kaynak kodu:** MIT ([LICENSE](../../LICENSE)). Ayrıcalıklar: `src/trvoice.py` Apache-2.0'dır (aşağıdaki
  ONNX çevirisinin örnek kodundan uyarlandı); `src/ui/icons.py` içindeki bazı ikonlar Lucide'dan alındı ya da uyarlandı.
- **Derlenmiş paketler (kurucu ve ZIP):** AGPL-3.0 lisanslı PyMuPDF'i içerir; bu yüzden paket bütün olarak
  [GNU AGPL-3.0](AGPL-3.0.txt) koşullarıyla, garanti verilmeden dağıtılır. Her sürümün tam kaynak kodu ve derleme betikleri
  bu depoda aynı adlı etikettedir: <https://github.com/metehax/PDF_Annotator_last/tags> (ör. `v2.1.0`).
- **Pakette:** her bileşenin kendi lisans metni `_internal\lisanslar\bilesenler\` klasöründedir; tam sürümler ve kaynak kodu
  adresleri oradaki `SURUMLER.txt` dosyasındadır. Bu klasörü derleme sırasında `tools/lisans_topla.py` üretir.
- **Bileşenlerin içine derlenmiş kitaplıklar** (MuPDF, Qt ve lxml içindekiler: FreeType, HarfBuzz, libjpeg, OpenJPEG,
  Tesseract, Leptonica, libpng, libtiff, libwebp, libxml2…): bildirimleri [GOMULU_BILESENLER.txt](GOMULU_BILESENLER.txt)
  dosyasındadır (`tools/gomulu_lisanslar.py` üretir).

Kodu PyMuPDF ile birlikte kaynağı kapalı bir üründe dağıtmak isteyen, PyMuPDF için Artifex'ten ticari lisans almalıdır.

## Kullanılan başlıca bileşenler

| Bileşen | Lisans |
|---|---|
| [PyMuPDF / MuPDF](https://github.com/pymupdf/PyMuPDF) | AGPL-3.0 ya da Artifex ticari |
| [PySide6 / Qt](https://doc.qt.io/qtforpython-6/) | [LGPL-3.0](LGPL-3.0.txt), GPL-2.0 ya da [GPL-3.0](GPL-3.0.txt). Kitaplıklar ayrı DLL'lerdir, değiştirilebilir. [Kaynak](https://download.qt.io/official_releases/qt/), [Qt'nin kullandığı üçüncü taraf kod](https://doc.qt.io/qt-6/licenses-used-in-qt.html) |
| pyHanko, pyhanko-certvalidator | MIT |
| pdf2docx, python-docx, openpyxl, fontTools, truststore | MIT |
| Pillow | MIT-CMU |
| segno, lxml, olefile | BSD |
| pillow-heif (HEIC fotoğraf okuma) | BSD-3-Clause; hazır paketi şunları içerir: [libheif](https://github.com/strukturag/libheif) ve [libde265](https://github.com/strukturag/libde265) LGPL-3.0 ya da sonrası, [x265](https://github.com/Multicorewareinc/x265) [GPL-2.0](GPL-2.0.txt) ya da sonrası (burada GPL-3.0 olarak kullanılır) |
| NumPy | BSD-3-Clause ve uyumlu izinli lisanslar |
| OpenCV (opencv-python-headless), fire | Apache-2.0. FFmpeg eklentisi pakete konmaz |
| cryptography (OpenSSL içerir) | Apache-2.0 ya da BSD-3-Clause; OpenSSL Apache-2.0 |
| certifi | MPL-2.0 |
| Tesseract dil verileri (`tur`, `eng`) | [Apache-2.0](Apache-2.0.txt) |
| Türkçe okuma sesi: [EMA Lightning](https://huggingface.co/canberkkkkkk/ema-lightning) (Canberk Aslan), [ONNX çevirisi](https://huggingface.co/ozcancelik/ema-lightning-onnx) | Apache-2.0; ses yapaydır, gerçek bir kişiye ait değildir |
| [normalizer-tr](https://github.com/erdemtuna/normalizer-tr) (sayı ve tarihlerin okunuşu) | Apache-2.0 |
| ONNX Runtime | MIT (bildirimler pakette `onnxruntime/ThirdPartyNotices.txt`) |
| [Lucide](https://lucide.dev) ikonları (bir bölümü) | [ISC ve MIT](Lucide-ISC.txt) |
| Plus Jakarta Sans | SIL OFL 1.1 (`resources/fonts/PlusJakartaSans-OFL.txt`) |
| Roboto | Apache-2.0 |
| Python | PSF-2.0 |

Bileşenlerin hakları kendi sahiplerine aittir.
Portions of this software are copyright © The FreeType Project (<https://www.freetype.org>). All rights reserved.
This software is based in part on the work of the Independent JPEG Group.

## Adlar ve markalar

Programın adı Tuval'dir. "PDF Annotator", GRAHL software design firmasının ürün adıdır ve firma bunu tescilli marka olarak
belirtir; Tuval'in o ürünle ve firmayla hiçbir bağı yoktur. Eski sürümlerden kalan `PDF Annotator.exe`, klasör ve depo adları
yalnız kurulu sürümler güncellenebilsin diye durur.
Adobe, Acrobat, Microsoft, Windows, Word, Excel, PowerPoint ve öteki adlar sahiplerinin markalarıdır; yalnız uyumluluğu
anlatmak için geçer.

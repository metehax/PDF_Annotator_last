# Lisanslar

- **Tuval'in kendi kaynak kodu:** MIT ([LICENSE](../../LICENSE)).
- **Derlenmiş paketler (kurucu ve ZIP):** AGPL-3.0 lisanslı PyMuPDF'i içerir; bu yüzden paket bütün olarak
  [GNU AGPL-3.0](AGPL-3.0.txt) koşullarıyla dağıtılır. Her sürümün kaynak kodu bu depoda aynı adlı etikettedir
  (ör. `v2.0.0`).

Kodu PyMuPDF ile birlikte kaynağı kapalı bir üründe dağıtmak isteyen, PyMuPDF için Artifex'ten ticari lisans almalıdır.

## Kullanılan başlıca bileşenler

| Bileşen | Lisans |
|---|---|
| [PyMuPDF / MuPDF](https://github.com/pymupdf/PyMuPDF) | AGPL-3.0 ya da Artifex ticari |
| [PySide6 / Qt](https://doc.qt.io/qtforpython-6/) | LGPL-3.0, GPL-2.0 ya da GPL-3.0 |
| pyHanko, pyhanko-certvalidator | MIT |
| pdf2docx, python-docx, openpyxl, fontTools, truststore | MIT |
| Pillow | MIT-CMU |
| segno, lxml, olefile | BSD |
| pillow-heif (HEIC/AVIF fotoğraflar) | Kaynağı BSD-3-Clause; hazır paketi GPL-2.0 (içinde libheif ve libde265 LGPL-3.0, x265 GPL-2.0) |
| NumPy | BSD-3-Clause ve uyumlu izinli lisanslar |
| OpenCV (opencv-python-headless), fire | Apache-2.0 |
| cryptography | Apache-2.0 ya da BSD-3-Clause |
| Tesseract dil verileri (`tur`, `eng`) | Apache-2.0 |
| Plus Jakarta Sans | SIL OFL 1.1 (`resources/fonts/PlusJakartaSans-OFL.txt`) |
| Roboto | Apache-2.0 |

Bileşenlerin hakları kendi sahiplerine aittir.

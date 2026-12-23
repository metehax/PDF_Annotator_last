"""Pakete giren her üçüncü taraf bileşenin lisans metnini toplar (packaging/pdfannotator.spec çağırır).

MIT, BSD ve Apache lisansları, ikili dağıtımda telif notunun ve lisans metninin de verilmesini ister. Liste elle
tutulmaz: PyInstaller'ın pakete koyduğu modüllerden çıkarılır. Lisans metni bulunamayan bileşen derlemeyi durdurur.
"""
import importlib.metadata as md
import os
import re
import sys

# Metni kendi paketinde olmayanlar: docs/lisanslar içindeki ortak metinler geçerlidir
ORTAK = {"PySide6": "LGPL-3.0.txt, GPL-3.0.txt", "shiboken6": "LGPL-3.0.txt, GPL-3.0.txt"}
_AD = re.compile(r"(licen[sc]e|copying|notice|copyright)", re.I)
# Lisansı kaynak kodu da vermeyi ya da göstermeyi isteyenler: tam sürümün kaynak adresi SURUMLER.txt'ye yazılır
KAYNAK = {
    "pymupdf": "https://github.com/pymupdf/PyMuPDF/tree/{v} (MuPDF: https://github.com/ArtifexSoftware/mupdf)",
    "pyside6": "https://code.qt.io/cgit/pyside/pyside-setup.git/tag/?h=v{v} (Qt: https://download.qt.io/official_releases/qt/)",
    "pillow_heif": "https://github.com/bigcat88/pillow_heif/tree/v{v} (libheif, libde265, x265 adresleri lisans metninde)",
    "certifi": "https://github.com/certifi/python-certifi",
}


def bundled(modules):
    """Paketteki üst düzey modül adları → dağıtımlar (PySide6'nın parçaları tek sayılır)."""
    owners, out = md.packages_distributions(), {}
    for top in {m.split(".")[0] for m in modules}:
        for name in owners.get(top, []):
            name = "PySide6" if name.lower().startswith("pyside6") else name
            out[name.lower()] = name
    return [md.distribution(n) for _k, n in sorted(out.items())]


def texts(dist):
    out = []
    for f in dist.files or []:
        p = str(f).replace("\\", "/")
        if _AD.search(p.rsplit("/", 1)[-1]) and not p.endswith((".py", ".pyc", ".pyi")) and "Qt-Commercial" not in p:
            path = str(dist.locate_file(f))
            if os.path.isfile(path):
                with open(path, encoding="utf-8", errors="replace") as fh:
                    out.append((p, fh.read().strip()))
    return out


def collect(modules, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    rows, missing = [f"Python {sys.version.split()[0]}  PSF-2.0"], []
    with open(os.path.join(sys.base_prefix, "LICENSE.txt"), encoding="utf-8", errors="replace") as fh:
        python = fh.read()
    with open(os.path.join(out_dir, "Python.txt"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(python)
    for d in bundled(modules):
        name, meta = d.metadata["Name"], d.metadata
        lic = meta.get("License-Expression") or (meta.get("License") or "").split("\n")[0][:80] or ", ".join(
            c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License"))
        found, common = texts(d), ORTAK.get(name)
        if not found and not common:
            missing.append(name)
        src = KAYNAK.get(name.lower().replace("-", "_"), "").format(v=d.version)
        rows.append(f"{name} {d.version}  {lic}" + (f"\n    Kaynak kodu: {src}" if src else ""))
        with open(os.path.join(out_dir, f"{name}.txt"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(f"{name} {d.version}\nLisans: {lic}\n")
            if common:
                fh.write(f"Metin: üst klasördeki {common}\n")
            for p, text in found:
                fh.write(f"\n{'=' * 78}\n{p}\n{'=' * 78}\n{text}\n")
    if missing:
        raise SystemExit("Lisans metni bulunamadı: " + ", ".join(missing))
    with open(os.path.join(out_dir, "SURUMLER.txt"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write("Bu pakete giren bileşenler ve tam sürümleri\n\n" + "\n".join(rows) + "\n")
    return rows

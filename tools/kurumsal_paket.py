"""Kurumsal paketi denetler ve ZIP'ler (build.bat kurumsal çağırır).

Kullanım: python tools\\kurumsal_paket.py dist_kurumsal
Kurallar: KURUMSAL.txt var; QR aktarımı / tünel modülleri pakette yok. Biri tutmazsa ZIP üretilmez."""
import hashlib
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
import appinfo

YASAK = ("qrshare", "ui.share", "segno")


def modules(exe):
    """Exe içindeki Python modüllerinin adları."""
    from PyInstaller.archive.readers import CArchiveReader
    arc = CArchiveReader(exe)
    pyz = next(n for n in arc.toc if n.lower().startswith("pyz"))
    return set(arc.open_embedded_archive(pyz).toc)


def main():
    dist = os.path.abspath(sys.argv[1])
    app = os.path.join(dist, appinfo.APP_NAME)
    if not appinfo.KURUMSAL or appinfo.UPDATE_URL:
        sys.exit("Bu bir kurumsal derleme değil.")
    if not os.path.isfile(os.path.join(app, "KURUMSAL.txt")):
        sys.exit("KURUMSAL.txt yok.")
    names = modules(os.path.join(app, appinfo.APP_NAME + ".exe"))
    if "main_window" not in names and "views" not in names:
        sys.exit("Modül listesi okunamadı.")
    bad = sorted(n for n in names if any(n == y or n.startswith(y + ".") for y in YASAK))
    bad += [d for d in os.listdir(os.path.join(app, "_internal")) if d.split("-")[0].lower() in YASAK]
    if bad:
        sys.exit("Kurumsal pakette olmaması gereken modüller: " + ", ".join(bad))
    out = os.path.join(dist, f"PDF-Annotator-Kurumsal-{appinfo.VERSION}.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for base, _dirs, files in os.walk(app):
            for f in files:
                p = os.path.join(base, f)
                z.write(p, os.path.relpath(p, dist))
    sha = hashlib.sha256(open(out, "rb").read()).hexdigest()
    with open(out + ".sha256", "w", encoding="utf-8", newline="\n") as f:
        f.write(f"{sha}  {os.path.basename(out)}\n")
    print(f"{len(names)} modül denetlendi, yasak modül yok.\nZIP: {out}\nSHA-256: {sha}")


if __name__ == "__main__":
    main()

"""docs/lisanslar/GOMULU_BILESENLER.txt dosyasını üretir: PyMuPDF, Qt ve lxml'in İÇİNE derlenmiş kitaplıkların
telif ve lisans bildirimleri. Bu paketler bildirimleri kendileri vermez; metinler kurulu sürümlerin kaynak depolarından alınır.

PyMuPDF, PySide6 ya da lxml sürümü değişince yeniden çalıştırın (internet ve GitHub CLI gerekir):
    python tools\\gomulu_lisanslar.py
"""
import importlib.metadata as md
import json
import os
import posixpath
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "docs", "lisanslar", "GOMULU_BILESENLER.txt")
_AD = re.compile(r"(licen[sc]e|copying|copyright|^ofl)[^/]*$", re.I)
# MuPDF deposunda duran ama PyMuPDF'e derlenmeyenler
MUPDF_DISI = {"curl", "freeglut"}
MUPDF_EK = {"freetype": ["docs/FTL.TXT"], "libjpeg": ["README"], "zlib": ["README"]}
# Qt'nin Windows paketinde yeri olmayan ya da pakete konmayan parçaları
QT_DISI = re.compile(r"wayland|xcb|android|gradle|cocoa|wasm|cmake|kwin|testlib|testinternal|examples|ffmpeg|/tests?/")


def gh(path, raw=False):
    cmd = ["gh", "api", path] + (["-H", "Accept: application/vnd.github.raw"] if raw else [])
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode:
        raise SystemExit(f"Alınamadı: {path}\n{r.stderr.decode('utf-8', 'replace')}")
    return r.stdout.decode("utf-8", "replace") if raw else json.loads(r.stdout)


def raw(repo, path, ref):
    return gh(f"repos/{repo}/contents/{path}?ref={ref}", raw=True).replace("\r\n", "\n").strip()


def tree(repo, ref):
    t = gh(f"repos/{repo}/git/trees/{ref}?recursive=1")
    if t["truncated"]:
        raise SystemExit(f"{repo}: dosya listesi eksik geldi")
    return t["tree"]


def mupdf(version):
    repo, files = "ArtifexSoftware/mupdf", tree("ArtifexSoftware/mupdf", version)
    urls = dict(re.findall(r"path = (\S+)\s+url = (\S+)", raw(repo, ".gitmodules", version)))
    jobs = [("MuPDF kaynakları (yazı tipleri, heceleme)", repo, f["path"], version) for f in files
            if f["type"] == "blob" and f["path"].startswith("resources/") and _AD.search(posixpath.basename(f["path"]))]
    for f in files:
        name = f["path"].rsplit("/", 1)[-1]
        if f["type"] != "commit" or name in MUPDF_DISI:
            continue
        sub = "ArtifexSoftware/" + re.sub(r"\.git$", "", urls[f["path"]].rstrip("/").rsplit("/", 1)[-1])
        found = [x["name"] for x in gh(f"repos/{sub}/contents?ref={f['sha']}") if x["type"] == "file" and _AD.search(x["name"])]
        found += MUPDF_EK.get(name, [])
        if not found:
            raise SystemExit(f"{name}: lisans dosyası bulunamadı")
        jobs += [(name, sub, p, f["sha"]) for p in found]
    return jobs


def qt(version):
    jobs = []
    for r in ("qtbase", "qtmultimedia", "qtimageformats", "qtsvg", "qtspeech"):
        repo, ref = f"qt/{r}", f"v{version}"
        for f in tree(repo, ref):
            if not f["path"].endswith("qt_attribution.json") or QT_DISI.search(f["path"]):
                continue
            here = posixpath.dirname(f["path"])
            data = json.loads(raw(repo, f["path"], ref), strict=False)
            for a in data if isinstance(data, list) else [data]:
                names = a.get("LicenseFiles") or [a.get("LicenseFile")]
                copy = a.get("Copyright", "")
                head = f"{a['Name']} {a.get('Version', '')} ({r}) | {a.get('License', '')}"
                head += "\n" + ("\n".join(copy) if isinstance(copy, list) else copy)
                jobs += [(head, repo, posixpath.normpath(posixpath.join(here, n)) if n else "", ref) for n in names]
    return jobs


def lxml_libs():
    from lxml import etree
    v = lambda t: ".".join(map(str, t))
    x, s = v(etree.LIBXML_COMPILED_VERSION), v(etree.LIBXSLT_COMPILED_VERSION)
    return [(f"libxml2 {x}", "GNOME/libxml2", "Copyright", f"v{x}"), (f"libxslt {s}", "GNOME/libxslt", "Copyright", f"v{s}"),
            ("GNU libiconv, LGPL-2.1 ya da sonrası (kaynak: https://ftp.gnu.org/gnu/libiconv/)", "spdx/license-list-data",
             "text/LGPL-2.1-or-later.txt", "main")]


def main():
    import pymupdf
    pyside = md.version("PySide6")
    parts = [(f"PyMuPDF {pymupdf.VersionBind} / MuPDF {pymupdf.mupdf_version}", mupdf(pymupdf.mupdf_version)),
             (f"Qt {pyside}", qt(pyside)), (f"lxml {md.version('lxml')}", lxml_libs())]
    out, seen = ["Hazır bileşenlerin içine derlenmiş kitaplıkların bildirimleri (tools/gomulu_lisanslar.py üretir)"], {}
    with ThreadPoolExecutor(8) as pool:
        for title, jobs in parts:
            texts = list(pool.map(lambda j: raw(*j[1:]) if j[2] else "", jobs))
            out.append(f"\n\n{'#' * 78}\n# {title} içinde\n{'#' * 78}")
            for (name, repo, path, _ref), text in zip(jobs, texts):
                same = seen.setdefault(text, name.split("\n")[0]) if text else name.split("\n")[0]
                body = text if same == name.split("\n")[0] else f"(Metin yukarıdakiyle aynı: {same})"
                out.append(f"\n{'=' * 78}\n{name}\n{repo}: {path}\n{'=' * 78}\n{body}")
            print(title, len(jobs))
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(line.rstrip() for line in "\n".join(out).split("\n")) + "\n")
    print(OUT, os.path.getsize(OUT))


if __name__ == "__main__":
    main()

"""Yerleşik Türkçe sesin dosyalarını `resources/ses/` klasörüne indirir (yaklaşık 35 MB, bir kez).

    python tools/ses_indir.py            eksik ya da bozuk olanları indirir
    python tools/ses_indir.py --denetle  indirmeden yalnız denetler (build.bat kullanır)

Sürüm ve SHA-256 değerleri sabittir: her derlemeye aynı ses girer, değişmiş dosya kabul edilmez.
"""
import hashlib
import os
import sys
import urllib.request

REPO = "https://huggingface.co/ozcancelik/ema-lightning-onnx/resolve/13c431db0356b2f7fafb1247cd823ec0d777c820/"
FILES = {
    "text.onnx": "ad5d4885b5d218f63d976a6e562334ea0194aec54847a6c6482d328e784089f0",
    "sound.onnx": "958364217360cecaa92dc5ff2170d19f3c9f6995fd5e61241ea4068971a46a59",
    "decoder.onnx": "396c06a8e5711fd40bfd2c3f4f33851feb2ad07a86485833844e0ae8ff637b17",
}
DEST = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources", "ses")


def good(path, digest):
    if not os.path.isfile(path):
        return False
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == digest if hasattr(hashlib, "file_digest") \
            else hashlib.sha256(f.read()).hexdigest() == digest


def main(argv):
    missing = [n for n, d in FILES.items() if not good(os.path.join(DEST, n), d)]
    if "--denetle" in argv:
        if missing:
            print("Eksik ya da bozuk ses dosyasi: " + ", ".join(missing))
        return 1 if missing else 0
    os.makedirs(DEST, exist_ok=True)
    for name in missing:
        path, part = os.path.join(DEST, name), os.path.join(DEST, name + ".part")
        print(f"   {name} indiriliyor...", flush=True)
        try:
            with urllib.request.urlopen(REPO + name, timeout=60) as r, open(part, "wb") as f:
                while block := r.read(1 << 20):
                    f.write(block)
            if not good(part, FILES[name]):
                raise OSError("dosya beklenenden farkli (SHA-256 tutmadi)")
            os.replace(part, path)
        except OSError as ex:
            if os.path.exists(part):
                os.remove(part)
            print(f"   UYARI: {name} indirilemedi: {ex}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

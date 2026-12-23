"""app.ico üretir: ui/icons.py içindeki Tuval logosunu standart boyutlarda çizer."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QGuiApplication

from ui import icons


def render(size):
    return icons.logo_pixmap(size)


def main():
    QGuiApplication.instance() or QGuiApplication(sys.argv)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    from PIL import Image
    import io
    ims = []
    for s in sizes:
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        render(s).save(buf, "PNG")
        ims.append(Image.open(io.BytesIO(bytes(ba))).convert("RGBA"))
    ims[-1].save(os.path.join(HERE, "app.ico"), format="ICO", sizes=[(s, s) for s in sizes], append_images=ims[:-1])
    print("app.ico yazildi")


if __name__ == "__main__":
    main()

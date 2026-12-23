"""ui/foldersearch.py: klasörde arama penceresi. Arama arka planda sürer, sonuçlar geldikçe listelenir."""

from __future__ import annotations

import html
import os
from typing import Optional

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QGridLayout, QLabel, QLineEdit, QProgressBar, QPushButton, QStyle,
    QStyledItemDelegate, QStyleOptionViewItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)
from PySide6.QtGui import QTextDocument

import foldersearch
import workspace
from ui import theme
from ui.icons import icon

HTML = Qt.ItemDataRole.UserRole + 3
MAX_ROWS = 40                     # dosya başına gösterilen sayfa satırı


class _Signals(QObject):
    file = Signal(int, int, int, object)          # nesil, sıra, toplam, FileResult
    done = Signal(int, int)                       # nesil, bakılan dosya


class _Task(QRunnable):
    def __init__(self, sig, gen, root, query, opt, tess):
        super().__init__()
        self.sig, self.gen, self.args, self.stop = sig, gen, (root, query, opt), False
        self.tess = tess
        self.setAutoDelete(False)

    def run(self):
        n = 0
        try:
            n = foldersearch.search(*self.args, lambda i, t, r: self.sig.file.emit(self.gen, i, t, r), lambda: self.stop, self.tess)
        finally:
            try:
                self.sig.done.emit(self.gen, n)
            except RuntimeError:
                pass


class _Rich(QStyledItemDelegate):
    """Satırdaki eşleşmeyi kalın ve renkli gösterir."""

    def _doc(self, index, opt):
        d = QTextDocument()
        d.setDefaultFont(opt.font)
        d.setDocumentMargin(3)
        d.setHtml(index.data(HTML))
        return d

    def paint(self, painter, option, index):
        if not index.data(HTML):
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        opt.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        painter.save()
        painter.setClipRect(option.rect)
        painter.translate(option.rect.topLeft())
        self._doc(index, option).drawContents(painter)
        painter.restore()

    def sizeHint(self, option, index):
        s = super().sizeHint(option, index)
        s.setHeight(max(26, s.height()))
        return s


class FolderSearchDialog(QDialog):
    def __init__(self, main):
        super().__init__(main)
        self.setWindowTitle("Klasörde ara")
        self.resize(860, 640)
        self._main = main
        self._task: Optional[_Task] = None
        self._gen = 0
        self._sig = _Signals()
        self._sig.file.connect(self._on_file)
        self._sig.done.connect(self._on_done)
        st = main.settings
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(10)
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(8)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Aranacak söz")
        self.query.setClearButtonEnabled(True)
        self.query.returnPressed.connect(self.start)
        self.btn = QPushButton(icon("search", "on_accent"), "Ara")
        self.btn.setObjectName("primary")
        self.btn.setAutoDefault(False)
        self.btn.clicked.connect(lambda: self.stop() if self._task else self.start())
        self.root = QLineEdit(str(st.value("foldersearch/root", "") or workspace.last_dir()))
        b = QPushButton("Gözat…")
        b.setObjectName("secondary")
        b.setAutoDefault(False)
        b.clicked.connect(self._browse)
        for r, (label, w, x) in enumerate((("Söz", self.query, self.btn), ("Klasör", self.root, b))):
            g.addWidget(QLabel(label), r, 0)
            g.addWidget(w, r, 1)
            g.addWidget(x, r, 2)
        v.addLayout(g)
        row = QGridLayout()
        self.opts = {}
        for i, (key, text, tip, default) in enumerate((
                ("subfolders", "Alt klasörler", "", True),
                ("whole_word", "Yalnız tam kelime", "“ev” ararken “evrak” bulunmasın", False),
                ("all_words", "Sözcükler ayrı ayrı", "Hepsi aynı sayfada geçiyorsa bulur; yan yana olmaları gerekmez", False),
                ("plain_letters", "Türkçe harfleri ayırma", "ş = s, ğ = g, ı = i, ö = o…", False),
                ("ocr", "Taranmış sayfaları da oku (yavaş)", "Yazısı olmayan sayfaları OCR ile okur", False),
                ("office", "Word, Excel, PowerPoint (yavaş)", "Bu dosyalar aranmadan önce çevrilir", False))):
            c = QCheckBox(text)
            c.setToolTip(tip)
            c.setChecked(str(st.value("foldersearch/" + key, default)).lower() == "true")
            row.addWidget(c, i // 3, i % 3)
            self.opts[key] = c
        self._tess = main._ocr_setup()
        if self._tess is None:
            self.opts["ocr"].setChecked(False)
            self.opts["ocr"].setEnabled(False)
            self.opts["ocr"].setToolTip("OCR verisi bulunamadı")
        v.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.hide()
        v.addWidget(self.bar)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setItemDelegate(_Rich(self.tree))
        self.tree.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.tree.setUniformRowHeights(True)
        self.tree.itemActivated.connect(self._open)
        v.addWidget(self.tree, 1)
        self.info = QLabel("PDF, UDF, e-posta, e-kitap ve metin dosyalarında arar. Dosyalara dokunulmaz.")
        self.info.setObjectName("hint")
        self.info.setWordWrap(True)
        v.addWidget(self.info)

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Aranacak klasör", self.root.text())
        if d:
            self.root.setText(os.path.normpath(d))

    # -- arama -------------------------------------------------------------------
    def start(self) -> None:
        q, root = self.query.text().strip(), self.root.text().strip()
        if len(q) < 2:
            self.info.setText("En az iki harf yazın.")
            return
        if not os.path.isdir(root):
            self.info.setText("Klasör bulunamadı.")
            return
        self.stop()
        st = self._main.settings
        st.setValue("foldersearch/root", root)
        for k, c in self.opts.items():
            if c.isEnabled():
                st.setValue("foldersearch/" + k, c.isChecked())
        self._gen += 1
        self._query = q
        self._stats = dict(files=0, count=0, unread=0, errors=[])
        self.tree.clear()
        self.bar.setRange(0, 0)
        self.bar.show()
        self.btn.setText("Durdur")
        self.info.setText("Aranıyor…")
        opt = foldersearch.Options(**{k: c.isChecked() for k, c in self.opts.items()})
        self._task = _Task(self._sig, self._gen, root, q, opt, self._tess)
        QThreadPool.globalInstance().start(self._task)

    def stop(self) -> None:
        if self._task is not None:
            self._task.stop = True

    def _on_file(self, gen: int, i: int, total: int, r) -> None:
        if gen != self._gen:
            return
        self.bar.setRange(0, total)
        self.bar.setValue(i)
        s = self._stats
        if r.error:
            s["errors"].append(f"{os.path.basename(r.path)}: {r.error}")
        s["unread"] += r.unread_pages
        if not r.hits:
            return
        s["files"] += 1
        s["count"] += r.count
        rel = os.path.relpath(r.path, self.root.text())
        t = theme.current()
        top = QTreeWidgetItem([rel])
        top.setIcon(0, icon("file"))
        top.setData(0, HTML, f"<b>{html.escape(os.path.basename(r.path))}</b> <span style='color:{t['text_muted']}'>"
                             f"{r.count} eşleşme{' · ' + html.escape(os.path.dirname(rel)) if os.path.dirname(rel) else ''}</span>")
        top.setData(0, Qt.ItemDataRole.UserRole, (r.path, r.hits[0].page))
        top.setToolTip(0, r.path)
        for h in r.hits[:MAX_ROWS]:
            e = html.escape
            a, b = h.start, h.start + h.length
            row = QTreeWidgetItem([f"Sayfa {h.page + 1}: {h.snippet}"])
            row.setData(0, HTML, f"<span style='color:{t['text_muted']}'>Sayfa {h.page + 1}</span>&nbsp;&nbsp;{e(h.snippet[:a])}"
                                 f"<b style='color:{t['accent_text']}'>{e(h.snippet[a:b])}</b>{e(h.snippet[b:])}")
            row.setData(0, Qt.ItemDataRole.UserRole, (r.path, h.page))
            row.setToolTip(0, h.snippet)
            top.addChild(row)
        if len(r.hits) > MAX_ROWS:
            top.addChild(QTreeWidgetItem([f"… ve {len(r.hits) - MAX_ROWS} sayfa daha"]))
        self.tree.addTopLevelItem(top)
        top.setExpanded(self.tree.topLevelItemCount() <= 12)

    def _on_done(self, gen: int, n: int) -> None:
        if gen != self._gen:
            return
        stopped = self._task is not None and self._task.stop
        self._task = None
        self.bar.hide()
        self.btn.setText("Ara")
        s = self._stats
        text = [f"{n} dosyaya bakıldı{', arama durduruldu' if stopped else ''}. "
                + (f"{s['files']} dosyada {s['count']} eşleşme. Açmak için çift tıklayın." if s["files"] else "Eşleşme yok.")]
        if s["unread"]:
            text.append(f"{s['unread']} taranmış sayfa okunmadı; sonuçlar eksik olabilir.")
        if s["errors"]:
            text.append(f"{len(s['errors'])} dosya okunamadı (adları için üzerine gelin).")
        self.info.setText(" ".join(text))
        self.info.setToolTip("\n".join(s["errors"][:30]))

    def _open(self, item, _col=0) -> None:
        d = item.data(0, Qt.ItemDataRole.UserRole)
        if d:
            q = self._query.split()[0] if self.opts["all_words"].isChecked() else self._query
            self._main.open_search_result(d[0], d[1], q)

    def done(self, r) -> None:
        self.stop()
        super().done(r)

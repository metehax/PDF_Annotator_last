"""Sansürü başka PDF'lere uygulama penceresi: hedef listesi, sayfa kapsamı, canlı önizleme, çıktı biçimi."""
from __future__ import annotations

import os
from typing import List, Optional

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QRadioButton, QToolButton, QVBoxLayout)

import batchredact as br
from pdf_engine import PasswordRequired, PDFDocument
from ui import theme
from ui.icons import icon

MANY = 30                    # açılmamış dosya bu sayıyı aşınca klasöre kaydetme önerilir
PREVIEW_W, PREVIEW_H = 380, 440


def _norm(p: str) -> str:
    return os.path.normcase(os.path.abspath(p))


def pdfs_in_folder(folder: str, limit: int = 2000) -> List[str]:
    out = []
    for root, dirs, files in os.walk(folder):
        dirs.sort()
        for f in sorted(files):
            if f.lower().endswith(".pdf"):
                out.append(os.path.join(root, f))
                if len(out) >= limit:
                    return out
    return out


class BatchRedactDialog(QDialog):
    def __init__(self, source, all_marks, selected_marks, others, checked, parent=None, last_dir: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Sansürü diğer PDF'lere uygula")
        self.resize(900, 640)
        self.source, self.all_marks, self.selected_marks = source, all_marks, selected_marks
        self._pdf_path, self._pdf = "", None            # önizleme için açılan (oturumsuz) belge
        self._pages: List[int] = []
        self._pos = 0

        root = QVBoxLayout(self)
        head = QLabel(f"Kaynak: <b>{source.title.replace('<', '&lt;')}</b>. Sansür, seçtiğiniz dosyalarda aynı yere konur.")
        head.setWordWrap(True)
        root.addWidget(head)
        self.chk_sel = QCheckBox(f"Yalnızca seçili işaretler ({len(selected_marks)})")
        self.chk_sel.setChecked(bool(selected_marks))
        self.chk_sel.setVisible(bool(selected_marks))
        self.chk_sel.setEnabled(bool(all_marks))         # sansür yoksa tek seçenek seçili işaretler
        self.chk_sel.toggled.connect(self._refresh)
        root.addWidget(self.chk_sel)

        mid = QHBoxLayout()
        left = QVBoxLayout()
        row = QHBoxLayout()
        self.lbl_targets = QLabel("")
        row.addWidget(self.lbl_targets, 1)
        for text, ico, slot in (("Dosya ekle…", "file_plus", self._add_files), ("Klasör ekle…", "folder", self._add_folder)):
            b = QPushButton(icon(ico), text)
            b.setObjectName("secondary")
            b.setAutoDefault(False)
            b.clicked.connect(slot)
            row.addWidget(b)
        left.addLayout(row)
        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._refresh)
        self.list.itemChanged.connect(self._sync)
        left.addWidget(self.list, 1)
        self.rb_same = QRadioButton("Aynı sayfa numaralarına")
        self.rb_all = QRadioButton("Her dosyanın tüm sayfalarına")
        self.rb_same.setChecked(True)
        self.rb_same.toggled.connect(self._refresh)
        scope_box, out_box = QVBoxLayout(), QVBoxLayout()
        scope_box.addWidget(QLabel("Nereye"))
        scope_box.addWidget(self.rb_same)
        scope_box.addWidget(self.rb_all)
        left.addLayout(scope_box)
        mid.addLayout(left, 1)

        right = QVBoxLayout()
        nav = QHBoxLayout()
        self.btn_prev, self.btn_next = QToolButton(), QToolButton()
        for b, ico, d, tip in ((self.btn_prev, "chevron_left", -1, "Önceki sansürlü sayfa"),
                               (self.btn_next, "chevron_right", 1, "Sonraki sansürlü sayfa")):
            b.setObjectName("iconbtn")
            b.setIcon(icon(ico))
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, d=d: self._step(d))
        self.lbl_page = QLabel("")
        self.lbl_page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nav.addWidget(self.btn_prev)
        nav.addWidget(self.lbl_page, 1)
        nav.addWidget(self.btn_next)
        right.addLayout(nav)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedSize(PREVIEW_W, PREVIEW_H)
        self.preview.setWordWrap(True)
        right.addWidget(self.preview)
        self.lbl_issue = QLabel("")
        self.lbl_issue.setWordWrap(True)
        self.lbl_issue.setFixedWidth(PREVIEW_W)
        self.lbl_issue.setMinimumHeight(48)
        self.lbl_issue.setAlignment(Qt.AlignmentFlag.AlignTop)
        right.addWidget(self.lbl_issue)
        mid.addLayout(right)
        root.addLayout(mid, 1)

        self.rb_mark = QRadioButton("Belgelere işaret olarak ekle: önce kontrol ederim, sonra kaydederim")
        self.rb_copy = QRadioButton("Sansürlü kopyalarını klasöre kaydet (özgün dosyalar değişmez)")
        self.rb_mark.setChecked(True)
        self.rb_copy.toggled.connect(self._sync)
        out_box.addWidget(QLabel("Sonuç"))
        out_box.addWidget(self.rb_mark)
        out_box.addWidget(self.rb_copy)
        drow = QHBoxLayout()
        self.dir_edit = QLineEdit(last_dir)
        self.dir_edit.setPlaceholderText("Kopyaların kaydedileceği klasör…")
        self.dir_edit.textChanged.connect(self._sync)
        self.btn_dir = QPushButton("Gözat…")
        self.btn_dir.setAutoDefault(False)
        self.btn_dir.clicked.connect(self._browse)
        drow.addWidget(self.dir_edit, 1)
        drow.addWidget(self.btn_dir)
        out_box.addLayout(drow)
        root.addLayout(out_box)
        self.lbl_hint = QLabel("")
        self.lbl_hint.setObjectName("hint")
        self.lbl_hint.setWordWrap(True)
        root.addWidget(self.lbl_hint)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.btn_ok = bb.button(QDialogButtonBox.StandardButton.Ok)
        self.btn_ok.setText("Uygula")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Vazgeç")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        root.addWidget(bb)

        for s in others:
            self._add(br.Target(s.path, s.title, s), checked=s in checked)
        if self.list.count():
            first = next((i for i in range(self.list.count())
                          if self.list.item(i).checkState() == Qt.CheckState.Checked), 0)
            self.list.setCurrentRow(first)
        self._refresh()

    # -- hedefler -------------------------------------------------------------
    def _targets_all(self) -> List[br.Target]:
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]

    def _add(self, t: br.Target, checked: bool = True):
        it = QListWidgetItem(icon("file"), t.title + ("" if t.session is not None else "   (açık değil)"))
        it.setToolTip(t.path)
        it.setData(Qt.ItemDataRole.UserRole, t)
        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        it.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self.list.addItem(it)

    def add_paths(self, paths) -> int:
        """Dosyaları hedeflere ekler; zaten listedekiler yalnızca işaretlenir, kaynak dosya atlanır."""
        rows = {_norm(t.path): i for i, t in enumerate(self._targets_all())}
        n = 0
        for p in paths:
            k = _norm(p)
            if k == _norm(self.source.path):
                continue
            if k in rows:
                self.list.item(rows[k]).setCheckState(Qt.CheckState.Checked)
                continue
            self._add(br.Target(os.path.abspath(p), os.path.basename(p)))
            rows[k] = self.list.count() - 1
            n += 1
        if self.list.currentRow() < 0 and self.list.count():
            self.list.setCurrentRow(0)
        self._sync()
        return n

    def _add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Sansürlenecek PDF'leri seçin", "", "PDF (*.pdf)")
        self.add_paths(paths)

    def _add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "PDF klasörünü seçin (alt klasörler dahil)")
        if d:
            self.add_paths(pdfs_in_folder(d))

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Kopyaların kaydedileceği klasör", self.dir_edit.text())
        if d:
            self.dir_edit.setText(d)

    # -- seçimler ---------------------------------------------------------------
    def marks(self) -> List[br.Mark]:
        return self.selected_marks if self.chk_sel.isChecked() or not self.all_marks else self.all_marks

    def scope(self) -> str:
        return "same" if self.rb_same.isChecked() else "all"

    def targets(self) -> List[br.Target]:
        return [t for i, t in enumerate(self._targets_all())
                if self.list.item(i).checkState() == Qt.CheckState.Checked]

    def values(self) -> dict:
        return dict(marks=self.marks(), scope=self.scope(), targets=self.targets(),
                    mode="copy" if self.rb_copy.isChecked() else "mark", folder=self.dir_edit.text().strip())

    def _sync(self, *_):
        ts = self.targets()
        copy = self.rb_copy.isChecked()
        self.lbl_targets.setText(f"Hedef dosyalar: <b>{len(ts)}</b> / {self.list.count()}")
        self.dir_edit.setEnabled(copy)
        self.btn_dir.setEnabled(copy)
        self.btn_ok.setEnabled(bool(ts) and (not copy or os.path.isdir(self.dir_edit.text().strip())))
        closed = sum(t.session is None for t in ts)
        hint = ""
        if not self.list.count():
            hint = "Başka açık belge yok. Dosya ya da klasör ekleyin."
        elif copy and ts and not os.path.isdir(self.dir_edit.text().strip()):
            hint = "Kopyalar için var olan bir klasör seçin."
        elif not copy and closed > MANY:
            hint = f"{closed} dosya açılacak. Bu kadar çok dosyada kopyaları klasöre kaydetmek daha hızlıdır."
        elif not copy:
            hint = "Yazı, siz belgeleri kaydedince dosyadan kalıcı olarak silinir."
        self.lbl_hint.setText(hint)

    # -- önizleme -------------------------------------------------------------------
    def _current_pdf(self, t: br.Target):
        if t.session is not None:
            return t.session.pdf
        if self._pdf is None or self._pdf_path != t.path:
            self._close_pdf()
            self._pdf, self._pdf_path = PDFDocument(t.path, None), t.path
        return self._pdf

    def _close_pdf(self):
        if self._pdf is not None:
            self._pdf.close()
        self._pdf, self._pdf_path = None, ""

    def _step(self, d: int):
        self._pos += d
        self._refresh(keep=True)

    def _refresh(self, *_, keep: bool = False):
        self._sync()
        it = self.list.currentItem()
        self.preview.setPixmap(QPixmap())
        self.lbl_issue.setText("")
        self._pages = []
        if it is None:
            self.preview.setText("Önizleme için soldan bir dosya seçin.")
        else:
            t: br.Target = it.data(Qt.ItemDataRole.UserRole)
            try:
                pdf = self._current_pdf(t)
                pairs = br.target_pages(self.marks(), pdf.page_count, self.scope())
                self._pages = sorted({p for p, _ in pairs})
                self._pos = max(0, min(self._pos if keep else 0, len(self._pages) - 1))
                if self._pages:
                    p = self._pages[self._pos]
                    self._draw(pdf, p, [m for q, m in pairs if q == p], t)
                else:
                    self.preview.setText("Bu dosyada sansürün uygulanacağı sayfa yok.")
                _, issues = br.plan(self.marks(), pdf, None, self.scope())
                self.lbl_issue.setText("\n".join("• " + i for i in issues) if issues else "Sorun görünmüyor.")
                self.lbl_issue.setStyleSheet(f"color:{theme.current()['warning' if issues else 'text_muted']};")
            except PasswordRequired:
                self.preview.setText("Dosya parola korumalı. Uygulamak için önce açıp parolasını girin.")
            except Exception as ex:
                self.preview.setText(f"Dosya okunamadı:\n{ex}")
        n = len(self._pages)
        self.lbl_page.setText(f"Sayfa {self._pages[self._pos] + 1}  ({self._pos + 1} / {n})" if n else "Önizleme")
        self.btn_prev.setEnabled(n > 0 and self._pos > 0)
        self.btn_next.setEnabled(n > 0 and self._pos < n - 1)

    def _draw(self, pdf, page: int, marks, t: br.Target):
        w, h = pdf.page_size(page)
        dpr = self.devicePixelRatioF()
        k = min((PREVIEW_W - 4) / w, (PREVIEW_H - 4) / h)
        pm = QPixmap.fromImage(pdf.render_qimage_sync(page, scale=k * dpr))
        p = QPainter(pm)
        p.scale(k * dpr, k * dpr)
        own = t.session.annotations.get(page, []) if t.session is not None else []
        for a in own:                                         # hedefte zaten olanlar soluk
            r = a.get_rect()
            if r is not None and br.is_redaction(a):
                p.fillRect(r, QColor(0, 0, 0, 90))
        for m in marks:
            r = br.placed_copy(m.ann, m.size, (w, h)).get_rect()
            if r is None:
                continue
            p.fillRect(r, QColor(0, 0, 0, 120))                # yarı saydam: altında ne kaldığı görülsün
            pen = QPen(QColor("#ff4d4d"), 1.6)
            pen.setCosmetic(False)
            p.setPen(pen)
            p.drawRect(QRectF(r))
        p.end()
        pm.setDevicePixelRatio(dpr)
        self.preview.setPixmap(pm)

    def done(self, r: int):
        self._close_pdf()
        super().done(r)


def ask_batch_redact(parent, source, all_marks, selected_marks, others, checked, last_dir="") -> Optional[dict]:
    dlg = BatchRedactDialog(source, all_marks, selected_marks, others, checked, parent, last_dir)
    return dlg.values() if dlg.exec() == QDialog.DialogCode.Accepted else None

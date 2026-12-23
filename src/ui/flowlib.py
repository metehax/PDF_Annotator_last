"""Hazır akışlar: yerleşik örnekler, kullanıcının kaydettikleri ve akış oluşturma penceresi.

Bir akış = dict(name, nodes=[dict(kind, params, pos)], wires=[[i, j]]). Kullanıcınınkiler `flowTemplates` ayarında JSON.
Pencerede yalnız düz (dalsız) akışlar düzenlenir; dallı akış tuvalde düzenlenip yeniden kaydedilir.
"""
from __future__ import annotations

import copy
import json
from typing import List, Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget)

import pii
import deskflow as wf
from headfoot import HeadFootConfig
from ui.flow import NODE_W
from ui.icons import icon

STEP_GAP = 70


def linear(name: str, steps) -> dict:
    """[(tür, ayarlar)] -> soldan sağa bağlı akış."""
    return dict(name=name, nodes=[dict(kind=k, params=copy.deepcopy(p), pos=[i * (NODE_W + STEP_GAP), 0])
                                  for i, (k, p) in enumerate(steps)],
                wires=[[i, i + 1] for i in range(len(steps) - 1)])


def order(flow: dict) -> Optional[List[int]]:
    """Düz akışta adımların sırası; dallı ya da kopuksa None."""
    n = len(flow["nodes"])
    nxt = dict(map(tuple, flow["wires"]))
    if len(nxt) != len(flow["wires"]) or len(set(nxt.values())) != len(nxt) or len(nxt) != max(0, n - 1):
        return None
    out = [i for i in range(n) if i not in nxt.values()][:1]
    while out and out[-1] in nxt:
        out.append(nxt[out[-1]])
    return out if len(out) == n else None


def builtin() -> List[dict]:
    kvkk = dict(kinds=list(pii.CATEGORIES), ocr=False)
    return [
        linear("Seçilen fotoğrafları döndür", [("rotate", {}), ("save", {})]),
        linear("Fotoğrafları tek PDF yap", [("merge", dict(name="fotograflar")), ("compress", dict(level="balanced")),
                                            ("save", {})]),
        linear("Aynı yeri gizle", [("redact", {}), ("save", {})]),
        linear("Kişisel verileri gizle ve damgala", [("kvkk", kvkk), ("stamp", {}), ("save", {})]),
        linear("Birleştir ve sayfa numarası ver", [
            ("merge", dict(name="birlesik")), ("headfoot", dict(cfg=wf.headfoot_to_dict(HeadFootConfig()))), ("save", {})]),
    ]


def _valid(f) -> bool:
    try:
        n = len(f["nodes"])
        for x in f["nodes"]:
            if x["kind"] not in wf.KINDS:
                return False
            wf.summary(x["kind"], x["params"])                 # bozuk ayar burada yakalanır
            float(x["pos"][0]) + float(x["pos"][1])
        return bool(n and str(f["name"])) and all(0 <= int(a) < n and 0 <= int(b) < n for a, b in f["wires"])
    except (TypeError, ValueError, KeyError, IndexError, AttributeError):
        return False


def load(settings) -> List[dict]:
    try:
        lst = json.loads(str(settings.value("flowTemplates", "") or "[]"))
    except ValueError:
        return []
    return [f for f in lst if _valid(f)] if isinstance(lst, list) else []


def store(settings, flows: List[dict]):
    settings.setValue("flowTemplates", json.dumps(flows, ensure_ascii=False))


def free_name(name: str, flows: List[dict]) -> str:
    have, out, k = {f["name"] for f in flows}, name, 2
    while out in have:
        out, k = f"{name} ({k})", k + 1
    return out


class FlowDialog(QDialog):
    """Solda akışlar, sağda seçilenin adımları. `chosen`: tuvale eklenecek akış ya da None."""

    def __init__(self, settings, ask_step, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Hazır akışlar")
        self.resize(880, 580)
        self.settings, self.ask_step = settings, ask_step
        self.mine, self.builtin = load(settings), builtin()
        self.chosen = None
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)
        hint = QLabel("Akış, belgelerin sırayla geçtiği adımlardır. Birini seçip tuvale ekleyin ya da kendi akışınızı "
                      "oluşturun; bir kez ayarlarsınız, sonra hep hazır durur.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        root.addWidget(hint)
        body = QHBoxLayout()
        body.setSpacing(16)
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.setFixedWidth(290)
        self.list.setIconSize(QSize(18, 18))
        self.btn_new = QPushButton(icon("plus"), "Yeni akış oluştur")
        self.btn_new.setObjectName("secondary")
        left.addWidget(self.list, 1)
        left.addWidget(self.btn_new)
        body.addLayout(left)
        right = QVBoxLayout()
        right.setSpacing(10)
        head = QHBoxLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("Akışın adı")
        self.btn_copy = QPushButton(icon("copy"), "Kopyasını düzenle")
        self.btn_copy.setObjectName("secondary")
        self.btn_del = QPushButton(icon("trash", "danger"), "Sil")
        self.btn_del.setObjectName("secondary")
        head.addWidget(self.name, 1)
        head.addWidget(self.btn_copy)
        head.addWidget(self.btn_del)
        right.addLayout(head)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        right.addWidget(self.scroll, 1)
        self.btn_step = QPushButton(icon("plus"), "Adım ekle")
        self.btn_step.setObjectName("secondary")
        self.note = QLabel("")
        self.note.setObjectName("hint")
        self.note.setWordWrap(True)
        right.addWidget(self.note)
        foot = QHBoxLayout()
        foot.addWidget(self.btn_step)
        foot.addStretch(1)
        self.btn_close = QPushButton("Kapat")
        self.btn_close.setObjectName("secondary")
        self.btn_use = QPushButton(icon("desk", "on_accent"), "Tuvale ekle")
        self.btn_use.setObjectName("primary")
        foot.addWidget(self.btn_close)
        foot.addWidget(self.btn_use)
        right.addLayout(foot)
        body.addLayout(right, 1)
        root.addLayout(body, 1)
        for b in (self.btn_new, self.btn_copy, self.btn_del, self.btn_step, self.btn_close, self.btn_use):
            b.setAutoDefault(False)
        self.list.currentRowChanged.connect(lambda _i: self._show())
        self.list.itemDoubleClicked.connect(lambda _it: self._use())
        self.btn_new.clicked.connect(lambda: self._add(linear("Yeni akış", [("save", {})])))
        self.btn_copy.clicked.connect(lambda: self._add(copy.deepcopy(self.flow())))
        self.btn_del.clicked.connect(self._delete)
        self.btn_step.clicked.connect(self._step_menu)
        self.btn_use.clicked.connect(self._use)
        self.btn_close.clicked.connect(self.reject)
        self.name.textEdited.connect(self._rename)
        self._fill(0)

    # -- liste ---------------------------------------------------------------------
    def _fill(self, row: int):
        self.list.blockSignals(True)
        self.list.clear()
        for f, own in [(f, True) for f in self.mine] + [(f, False) for f in self.builtin]:
            it = QListWidgetItem(icon("star" if own else "step", "accent" if own else "default"), f["name"])
            it.setToolTip("Sizin akışınız" if own else "Örnek akış")
            self.list.addItem(it)
        self.list.setCurrentRow(row)
        self.list.blockSignals(False)
        self._show()

    def flow(self) -> dict:
        return (self.mine + self.builtin)[self.list.currentRow()]

    def own(self) -> bool:
        return self.list.currentRow() < len(self.mine)

    def _save(self):
        store(self.settings, self.mine)

    def _add(self, f):
        f["name"] = free_name(f["name"], self.mine + self.builtin)
        self.mine.insert(0, f)
        self._save()
        self._fill(0)
        self.name.setFocus()
        self.name.selectAll()

    def _rename(self, text):
        if self.own() and text.strip():
            self.flow()["name"] = text.strip()
            self.list.currentItem().setText(text.strip())
            self._save()

    def ask_delete(self, name) -> bool:
        """Testte sahtelenir."""
        return QMessageBox.question(self, "Akışı sil", f"“{name}” hazır akışlardan silinsin mi?\n"
                                    "Tuvale eklediğiniz adımlar yerinde kalır.") == QMessageBox.StandardButton.Yes

    def _delete(self):
        i = self.list.currentRow()
        if self.own() and self.ask_delete(self.flow()["name"]):
            del self.mine[i]
            self._save()
            self._fill(max(0, i - 1))

    def _use(self):
        self.chosen = copy.deepcopy(self.flow())
        self.accept()

    # -- adımlar -------------------------------------------------------------------
    def _show(self):
        f, own, seq = self.flow(), self.own(), order(self.flow())
        self.name.setText(f["name"])
        self.name.setReadOnly(not own)
        self.btn_copy.setVisible(not own)
        self.btn_del.setVisible(own)
        self.btn_step.setVisible(own and seq is not None)
        self.note.setText("Bu bir örnek; değiştirmek için kopyasını düzenleyin. Eksik ayarlar tuvalde de yapılabilir." if not own else
                          "Bu akış dallanıyor. Değiştirmek için tuvale ekleyip düzenleyin, sonra yeniden kaydedin."
                          if seq is None else "Değişiklikler kendiliğinden kaydedilir.")
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 8, 0)
        v.setSpacing(6)
        self.rows = []
        show = seq if seq is not None else list(range(len(f["nodes"])))
        for at, i in enumerate(show):
            v.addWidget(self._row(f["nodes"][i], at, len(show), own and seq is not None))
        v.addStretch(1)
        self.scroll.setWidget(box)

    def _row(self, node, at, n, edit):
        k, ready = wf.KINDS[node["kind"]], wf.is_ready(node["kind"], node["params"])
        w = QFrame()
        w.setObjectName("flowRow")
        h = QHBoxLayout(w)
        h.setContentsMargins(12, 9, 8, 9)
        h.setSpacing(10)
        ic = QLabel()
        ic.setPixmap(icon(k.icon, "accent").pixmap(22, 22))
        h.addWidget(ic)
        t = QVBoxLayout()
        t.setSpacing(1)
        t.addWidget(QLabel(f"<b>{at + 1}. {k.title}</b>"))
        text = wf.summary(node["kind"], node["params"]) if ready else "Ayarlanmadı"
        s = QLabel(self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, 280))
        s.setToolTip(text)
        s.setObjectName("hint")
        s.setTextFormat(Qt.TextFormat.PlainText)
        s.setMinimumWidth(40)
        t.addWidget(s)
        h.addLayout(t, 1)
        btns = {}
        if edit:
            seq = order(self.flow())
            kinds = [self.flow()["nodes"][i]["kind"] for i in seq]
            free = k.has_in and k.has_out                       # ilk ve son durak yer değiştirmez
            for key, ico, tip, fn, on in (
                    ("set", "sliders", "Ayarla", lambda: self._setup(node), True),
                    ("up", "arrow_up", "Yukarı", lambda: self._move(at, -1), free and at > 0 and wf.KINDS[kinds[at - 1]].has_in),
                    ("down", "arrow_down", "Aşağı", lambda: self._move(at, 1),
                     free and at < n - 1 and wf.KINDS[kinds[at + 1]].has_out),
                    ("del", "trash", "Adımı çıkar", lambda: self._remove(at), n > 1)):
                b = QToolButton()
                b.setObjectName("iconbtn")
                b.setIcon(icon(ico))
                b.setToolTip(tip)
                b.setEnabled(on)
                b.clicked.connect(lambda _=False, fn=fn: fn())
                h.addWidget(b)
                btns[key] = b
        self.rows.append(btns)
        return w

    def _steps(self):
        f = self.flow()
        return [(f["nodes"][i]["kind"], f["nodes"][i]["params"]) for i in order(f)]

    def _set_steps(self, steps):
        f = self.flow()
        f.update(linear(f["name"], steps))
        self._save()
        self._show()

    def _setup(self, node):
        p = self.ask_step(node["kind"], node["params"])
        if p is not None:
            node["params"] = p
            self._save()
            self._show()

    def _move(self, at, d):
        s = self._steps()
        s[at], s[at + d] = s[at + d], s[at]
        self._set_steps(s)

    def _remove(self, at):
        s = self._steps()
        del s[at]
        self._set_steps(s)

    def step_kinds(self) -> List[str]:
        """Eklenebilecek türler: başta tek klasör, sonda tek kaydetme olur."""
        have = {k for k, _p in self._steps()}
        return [k for k, v in wf.KINDS.items() if (v.has_in and v.has_out) or k not in have]

    def add_step(self, kind):
        s, k = self._steps(), wf.KINDS[kind]
        at = 0 if not k.has_in else len(s) if not k.has_out or not s or wf.KINDS[s[-1][0]].has_out else len(s) - 1
        p = self.ask_step(kind, {})
        s.insert(at, (kind, p or {}))
        self._set_steps(s)

    def _step_menu(self):
        m = QMenu(self)
        for k in self.step_kinds():
            m.addAction(icon(wf.KINDS[k].icon), wf.KINDS[k].title, lambda k=k: self.add_step(k))
        m.exec(self.btn_step.mapToGlobal(self.btn_step.rect().topLeft()))

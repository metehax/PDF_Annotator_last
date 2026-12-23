"""
ui/present.py
=============
Sunum modu: `PresentWindow` belgeyi tam ekranda sayfa sayfa gösterir (lazer işaretçi, geri sayım, siyah ekran);
iki ekran varsa bu ekranda `SpeakerPanel` açılır: sıradaki sayfa, kalan süre ve sayfadaki notlar.

Sayfa kendi `PDFView`'ünde çizilir: belgedeki işaretler sunumda da görünür, ama hiçbir şey düzenlenemez.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeyEvent, QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget

from models import NoteAnnotation, ToolState
from reading import fmt_clock
from ui.icons import icon
from views import PDFView


class _Overlay(QWidget):
    """Sayfanın üstü: lazer noktası, siyah/beyaz ekran, köşede sayaç ve sayfa numarası."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.pos_ = QPointF(-100, -100)
        self.laser = False
        self.blank = ""                    # "" | "black" | "white"
        self.info = ""
        self.late = False

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.blank:
            p.fillRect(self.rect(), QColor(self.blank))
            return
        if self.info:
            f = QFont(self.font())
            f.setPixelSize(15)
            f.setWeight(QFont.Weight.DemiBold)
            p.setFont(f)
            w = p.fontMetrics().horizontalAdvance(self.info) + 28
            r = QRectF(self.width() - w - 18, self.height() - 48, w, 32)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(176, 42, 32, 225) if self.late else QColor(0, 0, 0, 150))
            p.drawRoundedRect(r, 16, 16)
            p.setPen(QColor("#ffffff"))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.info)
        if self.laser:
            g = QRadialGradient(self.pos_, 20)
            g.setColorAt(0.0, QColor(255, 255, 255, 255))
            g.setColorAt(0.22, QColor(255, 70, 60, 250))
            g.setColorAt(0.45, QColor(255, 30, 20, 130))
            g.setColorAt(1.0, QColor(255, 0, 0, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawEllipse(self.pos_, 20, 20)
        p.end()

    def move_to(self, pt: QPointF) -> None:
        old, self.pos_ = self.pos_, pt
        if self.laser:
            for c in (old, pt):
                self.update(QRectF(c.x() - 22, c.y() - 22, 44, 44).toAlignedRect())


class PresentWindow(QWidget):
    closed = Signal(int, int)              # son sayfa, sayaç dakikası
    pageChanged = Signal(int)

    HELP = "→ / Boşluk: sonraki   ←: önceki   L: lazer   B: siyah ekran   T: sayaç   Esc: bitir"

    def __init__(self, main, session, page: int, minutes: int = 0, screen=None):
        super().__init__(None, Qt.WindowType.Window)
        self.setWindowTitle(f"Sunum — {session.title}")
        self.setStyleSheet("background:#000000;")
        self.session = session
        self.minutes = minutes
        self._main = main
        self._screen = screen or main.screen()
        self._t0 = time.monotonic()
        self._typed = ""
        self.speaker_panel = None
        self.view = PDFView(ToolState(), main.threadpool)
        self.view.setParent(self)
        self.view.setInteractive(False)
        self.view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.view.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.set_canvas_color(QColor("#000000"))
        self.view._columns, self.view._paged = 1, True
        self.over = _Overlay(self)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._tick)
        self._cursor_timer = QTimer(self)
        self._cursor_timer.setSingleShot(True)
        self._cursor_timer.setInterval(1800)
        self._cursor_timer.timeout.connect(lambda: self.setCursor(Qt.CursorShape.BlankCursor))
        self._first = page
        self.view.show_page(session, page)
        self.hint = QLabel(self.HELP, self)
        self.hint.setStyleSheet("background:rgba(0,0,0,170); color:#ffffff; border-radius:14px; padding:8px 16px; font-size:14px;")
        QTimer.singleShot(4500, self.hint.hide)

    @property
    def page(self) -> int:
        return self.view.current_page

    def start(self) -> None:
        self.setGeometry(self._screen.geometry())
        self.showFullScreen()
        self.activateWindow()
        self.setFocus()
        self._timer.start()
        self._cursor_timer.start()
        if self._screen is not self._main.screen():
            self.speaker_panel = SpeakerPanel(self)
            self.speaker_panel.show()
        self._tick()

    def resizeEvent(self, _e):
        self.view.setGeometry(self.rect())
        self.over.setGeometry(self.rect())
        self.over.raise_()
        page = self.view.current_page
        z = min((self.width() - 4) / max(1, self.view._pages[page].w), (self.height() - 4) / max(1, self.view._pages[page].h))
        self.view.set_zoom(z)
        self.view.scroll_to_page(page)
        self.hint.adjustSize()
        self.hint.move((self.width() - self.hint.width()) // 2, self.height() - self.hint.height() - 28)
        self.hint.raise_()

    def goto(self, page: int) -> None:
        n = len(self.view._pages)
        page = max(0, min(page, n - 1))
        if page != self.view.current_page:
            p = self.view._pages[page]
            self.view.scroll_to_page(page)
            self.view.set_zoom(min((self.width() - 4) / p.w, (self.height() - 4) / p.h))
            self.view.scroll_to_page(page)
        self.over.blank = ""
        self._tick()
        self.pageChanged.emit(page)

    def _tick(self) -> None:
        spent = time.monotonic() - self._t0
        info = f"{self.page + 1} / {len(self.view._pages)}"
        self.over.late = False
        if self.minutes > 0:
            left = self.minutes * 60 - spent
            self.over.late = left < 0
            info += f"   ·   {'+' if left < 0 else ''}{fmt_clock(abs(left))}"
        self.over.info = info
        self.over.update()
        if self.speaker_panel is not None:
            self.speaker_panel.refresh(spent)

    def set_minutes(self, m: int) -> None:
        self.minutes, self._t0 = m, time.monotonic()
        self._tick()

    def toggle_blank(self, color: str) -> None:
        self.over.blank = "" if self.over.blank == color else color
        self.over.update()

    def toggle_laser(self) -> None:
        self.over.laser = not self.over.laser
        self.setCursor(Qt.CursorShape.BlankCursor if self.over.laser else Qt.CursorShape.ArrowCursor)
        self.over.update()

    def keyPressEvent(self, e: QKeyEvent):
        k = e.key()
        K = Qt.Key
        if k in (K.Key_Right, K.Key_Down, K.Key_Space, K.Key_PageDown, K.Key_N):
            self.goto(self.page + 1)
        elif k in (K.Key_Left, K.Key_Up, K.Key_Backspace, K.Key_PageUp, K.Key_P):
            self.goto(self.page - 1)
        elif k == K.Key_Home:
            self.goto(0)
        elif k == K.Key_End:
            self.goto(len(self.view._pages) - 1)
        elif k == K.Key_L:
            self.toggle_laser()
        elif k in (K.Key_B, K.Key_Period):
            self.toggle_blank("black")
        elif k in (K.Key_W, K.Key_Comma):
            self.toggle_blank("white")
        elif k == K.Key_T:
            steps = [0, 5, 10, 15, 20, 30, 45, 60, 90]
            self.set_minutes(next((s for s in steps if s > self.minutes), 0))
        elif K.Key_0 <= k <= K.Key_9:
            self._typed = (self._typed + e.text())[-5:]
            return
        elif k in (K.Key_Return, K.Key_Enter):
            if self._typed:
                self.goto(int(self._typed) - 1)
            else:
                self.goto(self.page + 1)
        elif k == K.Key_Escape:
            self.close()
        self._typed = ""

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.goto(self.page + 1)
        elif e.button() == Qt.MouseButton.RightButton:
            self.goto(self.page - 1)

    def wheelEvent(self, e):
        if e.angleDelta().y():
            self.goto(self.page + (1 if e.angleDelta().y() < 0 else -1))

    def mouseMoveEvent(self, e):
        self.over.move_to(e.position())
        if not self.over.laser:
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self._cursor_timer.start()

    def closeEvent(self, e):
        self._timer.stop()
        page = self.page
        panel, self.speaker_panel = self.speaker_panel, None
        if panel is not None:
            panel.close()
        self.view.render_page(None, None)
        self.closed.emit(page, self.minutes)
        super().closeEvent(e)
        self.deleteLater()


class SpeakerPanel(QWidget):
    """Konuşmacının ekranı: sıradaki sayfa, geçen/kalan süre, sayfadaki notlar."""

    def __init__(self, win: PresentWindow):
        super().__init__(None, Qt.WindowType.Window)
        self.win = win
        self.setObjectName("speakerPanel")
        self.setWindowTitle("Konuşmacı")
        self.resize(560, 620)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 18)
        v.setSpacing(10)
        self.lbl_time = QLabel()
        self.lbl_time.setObjectName("bigClock")
        v.addWidget(self.lbl_time)
        self.lbl_page = QLabel()
        v.addWidget(self.lbl_page)
        self.next = QLabel()
        self.next.setObjectName("scanCanvas")
        self.next.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.next.setMinimumHeight(260)
        v.addWidget(self.next, 1)
        self.notes = QLabel()
        self.notes.setWordWrap(True)
        self.notes.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        v.addWidget(self.notes)
        row = QHBoxLayout()
        self.sp = QSpinBox()
        self.sp.setRange(0, 600)
        self.sp.setSuffix(" dk")
        self.sp.setSpecialValueText("Sayaç yok")
        self.sp.setValue(win.minutes)
        self.sp.editingFinished.connect(lambda: self.sp.value() != win.minutes and win.set_minutes(self.sp.value()))
        row.addWidget(self.sp)
        row.addStretch(1)
        for ico, text, slot in (("chevron_left", "Önceki", lambda: win.goto(win.page - 1)),
                                ("chevron_right", "Sonraki", lambda: win.goto(win.page + 1)),
                                ("close", "Bitir", win.close)):
            b = QPushButton(icon(ico), text)
            b.setObjectName("secondary")
            b.clicked.connect(lambda _=False, f=slot: f())
            row.addWidget(b)
        v.addLayout(row)
        self._shown = None

    def refresh(self, spent: float) -> None:
        w = self.win
        left = w.minutes * 60 - spent
        self.lbl_time.setText(fmt_clock(spent) if not w.minutes else ("+" if left < 0 else "") + fmt_clock(abs(left)))
        n = len(w.view._pages)
        if self._shown == w.page:
            return
        self._shown = w.page
        self.lbl_page.setText(f"Sayfa {w.page + 1} / {n}" + ("  ·  sıradaki:" if w.page + 1 < n else "  ·  son sayfa"))
        if w.page + 1 < n:
            pw, ph = w.session.pdf.page_size(w.page + 1)
            img = w.session.pdf.render_qimage_sync(w.page + 1, "", min(500 / pw, 360 / ph))
            self.next.setPixmap(QPixmap.fromImage(img))
        else:
            self.next.clear()
        notes = [a.text for a in w.session.annotations.get(w.page, []) if isinstance(a, NoteAnnotation) and a.text]
        self.notes.setText("\n\n".join(notes) if notes else "Bu sayfada not yok.")

"""
ui/reader.py
============
Okuma modunun görünen parçaları (davranış `mw_reader.ReaderMixin`'de):

* `LightVeil`   sayfanın üstündeki saydam örtü: ışık düzeyi, sıcaklık ve satır odağı (fareyi geçirir)
* `Popover`     düğmenin üstünde açılan küçük pencere; `LightPanel`, `TimerPanel`, `ScrollPanel`, `SpeechPanel` türer
* `ReaderFoot`  en altta: ince ilerleme çizgisi + bölüm · sayfa · kalan süre
"""

from __future__ import annotations

import datetime
from typing import List, Tuple

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFrame, QGraphicsDropShadowEffect, QGridLayout, QHBoxLayout, QLabel,
    QProgressBar, QPushButton, QSlider, QSpinBox, QToolButton, QVBoxLayout, QWidget,
)

import lightmodes
import reading
from ui import theme
from ui.icons import icon

WARM = (255, 190, 118)             # sıcaklık %100 iken beyazın dönüştüğü ton


def mode_icon(key: str, size: int = 18) -> QIcon:
    """Menüde ışık kipi: kâğıt renginde daire + mürekkep renginde çizgiler."""
    m = lightmodes.mode(key)
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(theme.qcolor("border_strong"), 1))
    p.setBrush(QColor(m.paper))
    p.drawRoundedRect(QRectF(1, 1, size - 2, size - 2), 5, 5)
    p.setPen(QPen(QColor(m.ink), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for i, w in enumerate((8, 8, 5)):
        y = 5.6 + i * 3.4
        p.drawLine(QPointF(5, y), QPointF(5 + w, y))
    p.end()
    return QIcon(pm)


class LightVeil(QWidget):
    """Sayfanın üstünü boyayan örtü. Görevi yoksa gizlenir (kaydırma hızlı kalsın)."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.brightness = 100              # %
        self.warmth = 0                    # %
        self.focus = False
        self.focus_h = 96                  # px
        self.focus_y = -1.0
        self.canvas = QColor("#e4ebe9")
        self.hide()

    def refresh(self) -> None:
        self.setVisible(self.brightness < 100 or self.warmth > 0 or self.focus)
        self.update()

    def set_focus_y(self, y: float) -> None:
        y = max(0.0, min(float(self.height()), y))
        if y != self.focus_y:
            old, self.focus_y = self.focus_y, y
            if self.focus:
                pad = self.focus_h / 2 + 60
                self.update(QRect(0, int(min(old, y) - pad), self.width(), int(abs(y - old) + 2 * pad)))

    def paintEvent(self, _e):
        p = QPainter(self)
        r = self.rect()
        if self.warmth > 0:
            k = self.warmth / 100
            c = QColor(*(round(255 + (w - 255) * k) for w in WARM))
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
            p.fillRect(r, c)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        if self.focus:
            y = self.focus_y if self.focus_y >= 0 else r.height() * 0.4
            top, bottom = y - self.focus_h / 2, y + self.focus_h / 2
            veil = QColor(self.canvas)
            veil.setAlpha(205)
            clear = QColor(self.canvas)
            clear.setAlpha(0)
            soft = 26.0
            p.fillRect(QRectF(0, 0, r.width(), max(0.0, top - soft)), veil)
            p.fillRect(QRectF(0, bottom + soft, r.width(), max(0.0, r.height() - bottom - soft)), veil)
            for y0, y1, a, b in ((top - soft, top, veil, clear), (bottom, bottom + soft, clear, veil)):
                g = QLinearGradient(0, y0, 0, y1)
                g.setColorAt(0, a)
                g.setColorAt(1, b)
                p.fillRect(QRectF(0, y0, r.width(), soft), g)
        if self.brightness < 100:
            p.fillRect(r, QColor(0, 0, 0, round(255 * (1 - self.brightness / 100) * 0.92)))
        p.end()


class Popover(QFrame):
    """Bağlı olduğu düğmenin üstünde açılan, gölgeli küçük pencere (aynı pencerenin içinde yüzer)."""

    def __init__(self, parent: QWidget, title: str, width: int = 300):
        super().__init__(parent)
        self.setObjectName("popover")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(width)
        self._shadow = QGraphicsDropShadowEffect(self)
        self._shadow.setBlurRadius(32)
        self._shadow.setOffset(0, 8)
        self.setGraphicsEffect(self._shadow)
        self.v = QVBoxLayout(self)
        self.v.setContentsMargins(16, 14, 16, 16)
        self.v.setSpacing(10)
        head = QLabel(title)
        head.setObjectName("popTitle")
        self.v.addWidget(head)
        self.hide()

    def open_above(self, anchor: QWidget, gap: int = 12) -> None:
        self._shadow.setColor(theme.qcolor("shadow"))
        self.layout().activate()
        self.adjustSize()
        host = self.parentWidget()
        top = anchor.mapTo(host, QPoint(anchor.width() // 2, 0))
        x = max(10, min(top.x() - self.width() // 2, host.width() - self.width() - 10))
        self.move(x, max(10, top.y() - self.height() - gap))
        self.show()
        self.raise_()

    def section(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("popSection")
        lbl.setIndent(0)
        self.v.addWidget(lbl)
        return lbl

    def slider(self, label: str, lo: int, hi: int, value: int, suffix: str, slot) -> QSlider:
        row = QHBoxLayout()
        row.setSpacing(8)
        name = QLabel(label)
        name.setMinimumWidth(72)
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(lo, hi)
        s.setValue(value)
        def text(v):
            return f"%{v}" if suffix == "%" else f"{v}{suffix}"
        val = QLabel(text(value))
        val.setObjectName("valueLbl")
        val.setMinimumWidth(44)
        val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        s.valueChanged.connect(lambda v: val.setText(text(v)))
        s.valueChanged.connect(slot)
        row.addWidget(name)
        row.addWidget(s, 1)
        row.addWidget(val)
        self.v.addLayout(row)
        s.setAccessibleName(label)
        return s

    def mousePressEvent(self, e):
        e.accept()                         # boş yerine tıklamak alttaki sayfaya geçmesin


class _ModeButton(QToolButton):
    """Işık kipi örneği: kâğıt renginde kart, içinde "Aa", altında adı."""

    def __init__(self, m: lightmodes.LightMode):
        super().__init__()
        self.m = m
        self.setCheckable(True)
        self.setFixedSize(66, 64)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(m.name)
        self.setAccessibleName(f"{m.name} ışığı")

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(5, 3, self.width() - 10, 40)
        on = self.isChecked()
        pen = QPen(theme.qcolor("accent" if on or self.hasFocus() else "border_strong"), 2.2 if on else 1)
        p.setPen(pen)
        p.setBrush(QColor(self.m.paper))
        p.drawRoundedRect(card, 10, 10)
        f = QFont(self.font())
        f.setPixelSize(17)
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(QColor(self.m.ink))
        p.drawText(card, Qt.AlignmentFlag.AlignCenter, "Aa")
        f.setPixelSize(10)
        f.setWeight(QFont.Weight.DemiBold if on else QFont.Weight.Normal)
        p.setFont(f)
        p.setPen(theme.qcolor("accent_text" if on else "text_muted"))
        p.drawText(QRectF(0, 45, self.width(), 17), Qt.AlignmentFlag.AlignCenter, self.m.name)
        p.end()


class LightPanel(Popover):
    modeChosen = Signal(str)
    changed = Signal()                     # sürgüler / anahtarlar değişti

    def __init__(self, parent, cfg: dict):
        super().__init__(parent, "Işık", 390)
        self._loading = True
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for i, m in enumerate(lightmodes.MODES):
            b = _ModeButton(m)
            b.clicked.connect(lambda _=False, k=m.key: self.modeChosen.emit(k))
            self.group.addButton(b)
            self.buttons[m.key] = b
            grid.addWidget(b, i // 5, i % 5)
        self.v.addLayout(grid)
        self.sl_bright = self.slider("Işık düzeyi", 30, 100, cfg["brightness"], "%", self._emit)
        self.sl_warm = self.slider("Sıcaklık", 0, 100, cfg["warmth"], "%", self._emit)
        self.chk_focus = QCheckBox("Satır odağı: yalnız okunan satırlar parlak")
        self.chk_focus.setChecked(cfg["focus"])
        self.chk_focus.toggled.connect(self._emit)
        self.v.addWidget(self.chk_focus)
        self.sl_focus = self.slider("Odak boyu", 40, 320, cfg["focus_h"], " px", self._emit)
        self.chk_photos = QCheckBox("Koyu ışıkta fotoğrafların rengini koru")
        self.chk_photos.setChecked(cfg["keep_photos"])
        self.chk_photos.toggled.connect(self._emit)
        self.v.addWidget(self.chk_photos)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.chk_auto = QCheckBox("Akşam kendiliğinden koyu ışığa geç")
        self.chk_auto.setToolTip("Seçtiğiniz saatler arasında koyu ışık, öbür saatlerde açık ışık kullanılır")
        self.v.addWidget(self.chk_auto)
        self.chk_auto.setChecked(cfg["auto"])
        self.cb_night = QComboBox()
        for m in lightmodes.MODES:
            if m.dark:
                self.cb_night.addItem(mode_icon(m.key), m.name, m.key)
        self.cb_night.setCurrentIndex(max(0, self.cb_night.findData(cfg["night"])))
        self.sp_from, self.sp_to = QSpinBox(), QSpinBox()
        for sp, val, tip in ((self.sp_from, cfg["night_from"], "Başlangıç saati"), (self.sp_to, cfg["night_to"], "Bitiş saati")):
            sp.setRange(0, 23)
            sp.setValue(val)
            sp.setToolTip(tip)
            sp.setFixedWidth(64)
            sp.valueChanged.connect(self._emit)
        self.chk_auto.toggled.connect(self._emit)
        self.cb_night.currentIndexChanged.connect(self._emit)
        row.addSpacing(24)
        row.addWidget(self.cb_night, 1)
        row.addWidget(QLabel("Saat"))
        row.addWidget(self.sp_from)
        row.addWidget(QLabel("–"))
        row.addWidget(self.sp_to)
        self.v.addLayout(row)
        self._loading = False
        self._sync()

    def _sync(self) -> None:
        self.sl_focus.setEnabled(self.chk_focus.isChecked())
        for w in (self.cb_night, self.sp_from, self.sp_to):
            w.setEnabled(self.chk_auto.isChecked())

    def _emit(self, *_a) -> None:
        if not self._loading:
            self._sync()
            self.changed.emit()

    def select(self, key: str) -> None:
        self.buttons[lightmodes.mode(key).key].setChecked(True)

    def values(self) -> dict:
        return dict(brightness=self.sl_bright.value(), warmth=self.sl_warm.value(), focus=self.chk_focus.isChecked(),
                    focus_h=self.sl_focus.value(), keep_photos=self.chk_photos.isChecked(), auto=self.chk_auto.isChecked(),
                    night=self.cb_night.currentData(), night_from=self.sp_from.value(), night_to=self.sp_to.value())


class WeekBars(QWidget):
    """Son 7 günün okuma süresi: ince sütunlar, bugün vurgulu; üstüne gelince değer."""
    DAYS = ("Pt", "Sa", "Ça", "Pe", "Cu", "Ct", "Pz")

    def __init__(self):
        super().__init__()
        self.data: List[Tuple[str, float, int]] = []
        self.setFixedHeight(74)
        self.setMouseTracking(True)

    def set_data(self, data) -> None:
        self.data = list(data)
        self.setAccessibleDescription("; ".join(f"{d}: {reading.fmt_duration(s)}" for d, s, _p in self.data))
        self.update()

    def _slot(self, i: int) -> QRectF:
        w = self.width() / max(1, len(self.data))
        return QRectF(i * w, 0, w, self.height())

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        top = max([s for _d, s, _p in self.data] + [600.0])          # en az 10 dakikalık ölçek
        f = QFont(self.font())
        f.setPixelSize(10)
        p.setFont(f)
        base = self.height() - 17
        for i, (day, sec, _pages) in enumerate(self.data):
            r = self._slot(i)
            last = i == len(self.data) - 1
            bw = min(18.0, r.width() - 10)
            x = r.center().x() - bw / 2
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor("surface2"))
            p.drawRoundedRect(QRectF(x, 2, bw, base - 2), 4, 4)
            if sec > 0:
                h = max(4.0, (base - 2) * sec / top)
                c = theme.qcolor("accent")
                c.setAlphaF(1.0 if last else 0.55)
                p.setBrush(c)
                p.drawRoundedRect(QRectF(x, base - h, bw, h), 4, 4)
            p.setPen(theme.qcolor("accent_text" if last else "text_faint"))
            p.drawText(QRectF(r.x(), base + 2, r.width(), 14), Qt.AlignmentFlag.AlignCenter,
                       self.DAYS[datetime.date.fromisoformat(day).weekday()])
        p.end()

    def mouseMoveEvent(self, e):
        for i, (day, sec, pages) in enumerate(self.data):
            if self._slot(i).contains(e.position()):
                d = datetime.date.fromisoformat(day)
                self.setToolTip(f"{d.day:02d}.{d.month:02d}: {reading.fmt_duration(sec)}, {pages} sayfa")


class TimerPanel(Popover):
    toggled = Signal()                     # duraklat / sürdür
    changed = Signal()                     # hedef, boşta süresi, sayaç süreleri
    focusStart = Signal()
    countdownStart = Signal()
    timerStop = Signal()
    deleteRequested = Signal()             # okuma verilerini sil

    IDLE = ((2, "2 dk"), (4, "4 dk"), (8, "8 dk"), (15, "15 dk"), (0, "Hiç"))

    def __init__(self, parent, cfg: dict):
        super().__init__(parent, "Süre ve hedef", 368)
        self._loading = True
        row = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(0)
        self.lbl_clock = QLabel("00:00")
        self.lbl_clock.setObjectName("bigClock")
        self.lbl_state = QLabel("bu oturum")
        self.lbl_state.setObjectName("hint")
        col.addWidget(self.lbl_clock)
        col.addWidget(self.lbl_state)
        row.addLayout(col, 1)
        self.btn_toggle = QPushButton(icon("pause"), "Duraklat")
        self.btn_toggle.setObjectName("secondary")
        self.btn_toggle.clicked.connect(lambda _=False: self.toggled.emit())
        row.addWidget(self.btn_toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        self.v.addLayout(row)

        self.lbl_doc = QLabel()
        self.lbl_doc.setWordWrap(True)
        self.v.addWidget(self.lbl_doc)

        self.section("Günlük hedef")
        g = QHBoxLayout()
        g.setSpacing(8)
        self.bar_goal = QProgressBar()
        self.bar_goal.setTextVisible(False)
        self.bar_goal.setFixedHeight(8)
        self.lbl_goal = QLabel()
        self.sp_goal = QSpinBox()
        self.sp_goal.setRange(0, 500)
        self.sp_goal.setSpecialValueText("Yok")
        self.sp_goal.setSuffix(" sayfa")
        self.sp_goal.setValue(cfg["goal"])
        self.sp_goal.setToolTip("Günde okumak istediğiniz sayfa (0: hedef yok)")
        self.sp_goal.valueChanged.connect(self._emit)
        g.addWidget(self.lbl_goal, 1)
        g.addWidget(self.sp_goal)
        self.v.addLayout(g)
        self.v.addWidget(self.bar_goal)
        self.week = WeekBars()
        self.v.addWidget(self.week)

        self.section("Sayaç")
        self.lbl_timer = QLabel()
        self.v.addWidget(self.lbl_timer)
        f = QHBoxLayout()
        f.setSpacing(6)
        self.sp_work, self.sp_rest = QSpinBox(), QSpinBox()
        for sp, val, hi, tip in ((self.sp_work, cfg["work"], 180, "Okuma süresi"), (self.sp_rest, cfg["rest"], 60, "Mola süresi")):
            sp.setRange(1, hi)
            sp.setValue(val)
            sp.setSuffix(" dk")
            sp.setToolTip(tip)
            sp.valueChanged.connect(self._emit)
        self.btn_focus = QPushButton("Odak + mola")
        self.btn_focus.setObjectName("secondary")
        self.btn_focus.clicked.connect(lambda _=False: self.focusStart.emit())
        f.addWidget(self.sp_work)
        f.addWidget(self.sp_rest)
        f.addWidget(self.btn_focus, 1)
        self.v.addLayout(f)
        c = QHBoxLayout()
        c.setSpacing(6)
        self.sp_count = QSpinBox()
        self.sp_count.setRange(1, 600)
        self.sp_count.setValue(cfg["count"])
        self.sp_count.setSuffix(" dk")
        self.sp_count.setToolTip("Geri sayım süresi")
        self.sp_count.valueChanged.connect(self._emit)
        self.btn_count = QPushButton("Geri say")
        self.btn_count.setObjectName("secondary")
        self.btn_count.clicked.connect(lambda _=False: self.countdownStart.emit())
        self.btn_stop = QPushButton("Durdur")
        self.btn_stop.setObjectName("secondary")
        self.btn_stop.clicked.connect(lambda _=False: self.timerStop.emit())
        c.addWidget(self.sp_count)
        c.addWidget(self.btn_count, 1)
        c.addWidget(self.btn_stop)
        self.v.addLayout(c)
        i = QHBoxLayout()
        i.addWidget(QLabel("Hareket yoksa süreyi durdur"), 1)
        self.cb_idle = QComboBox()
        for m, label in self.IDLE:
            self.cb_idle.addItem(label, m)
        self.cb_idle.setCurrentIndex(max(0, self.cb_idle.findData(cfg["idle"])))
        self.cb_idle.currentIndexChanged.connect(self._emit)
        i.addWidget(self.cb_idle)
        self.v.addLayout(i)
        self.btn_delete = QPushButton(icon("trash", "danger"), "Okuma verilerini sil…")
        self.btn_delete.setObjectName("danger")
        self.btn_delete.setToolTip("Okuma süresi, okunan sayfalar ve kaldığınız yer kaydı")
        self.btn_delete.clicked.connect(lambda _=False: self.deleteRequested.emit())
        self.v.addWidget(self.btn_delete, 0, Qt.AlignmentFlag.AlignLeft)
        self._loading = False

    def _emit(self, *_a) -> None:
        if not self._loading:
            self.changed.emit()

    def values(self) -> dict:
        return dict(goal=self.sp_goal.value(), work=self.sp_work.value(), rest=self.sp_rest.value(),
                    count=self.sp_count.value(), idle=self.cb_idle.currentData())

    def show_state(self, elapsed: float, running: bool, idle: bool, timer: reading.FocusTimer) -> None:
        self.lbl_clock.setText(reading.fmt_clock(elapsed))
        self.lbl_state.setText("duraklatıldı" if not running else "hareket bekleniyor" if idle else "bu oturum")
        self.btn_toggle.setText("Duraklat" if running else "Sürdür")
        self.btn_toggle.setIcon(icon("pause" if running else "play"))
        self.btn_stop.setEnabled(timer.active)
        if not timer.active:
            text = "Süre doldu." if timer.kind and timer.phase == "done" else "Kapalı"
        else:
            name = "Geri sayım" if timer.kind == "countdown" else "Mola" if timer.phase == "rest" else "Odak"
            text = f"{name}: <b>{reading.fmt_clock(timer.left)}</b>" + (f"  ·  {timer.rounds} tur tamam" if timer.rounds else "")
        self.lbl_timer.setText(text)

    def show_stats(self, store: reading.ReadingStore, path: str, page: int, pages: int) -> None:
        sec, today_pages = store.today()
        pace, left = store.pace(path), store.remaining(path, page, pages)
        lines = [f"Bu belge: <b>{store.pages_read(path)} / {pages}</b> sayfa, {reading.fmt_duration(store.seconds(path))}"]
        if pace is not None:
            lines.append(f"Hızınız: sayfa başına {reading.fmt_duration(pace)}  ·  kalan yaklaşık <b>{reading.fmt_duration(left)}</b>")
        else:
            lines.append("Kalan süre, birkaç sayfa okuyunca hesaplanır.")
        self.lbl_doc.setText("<br>".join(lines))
        goal = self.sp_goal.value()
        streak = store.streak(goal)
        text = f"Bugün {reading.fmt_duration(sec)}, {today_pages}" + (f" / {goal}" if goal else "") + " sayfa"
        self.lbl_goal.setText(text + (f"<br>{streak} gündür aralıksız" if streak > 1 else ""))
        self.bar_goal.setVisible(goal > 0)
        self.bar_goal.setRange(0, max(1, goal))
        self.bar_goal.setValue(min(today_pages, max(1, goal)))
        self.week.set_data(store.week())


class ScrollPanel(Popover):
    toggled = Signal()
    speedChanged = Signal(int)

    def __init__(self, parent, speed: int):
        super().__init__(parent, "Otomatik kaydırma", 300)
        self.sl = self.slider("Hız", 1, 20, speed, "", self.speedChanged.emit)
        self.btn = QPushButton(icon("play", "on_accent"), "Başlat")
        self.btn.setObjectName("primary")
        self.btn.clicked.connect(lambda _=False: self.toggled.emit())
        self.v.addWidget(self.btn)
        n = QLabel("Boşluk duraklatır ve sürdürür; tekerlek kaydırmayı bozmaz.")
        n.setObjectName("hint")
        n.setWordWrap(True)
        self.v.addWidget(n)

    def show_running(self, on: bool) -> None:
        self.btn.setText("Durdur" if on else "Başlat")
        self.btn.setIcon(icon("pause" if on else "play", "on_accent"))


class SpeechPanel(Popover):
    toggled = Signal()
    stepRequested = Signal(int)
    rateChanged = Signal(int)
    voiceChosen = Signal(str)

    def __init__(self, parent, rate: int):
        super().__init__(parent, "Sesli okuma", 320)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_prev = QToolButton()
        self.btn_next = QToolButton()
        for b, ico, tip, d in ((self.btn_prev, "chevron_left", "Önceki cümle", -1),
                               (self.btn_next, "chevron_right", "Sonraki cümle", 1)):
            b.setIcon(icon(ico))
            b.setIconSize(QSize(18, 18))
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, d=d: self.stepRequested.emit(d))
        self.btn = QPushButton(icon("play", "on_accent"), "Oku")
        self.btn.setObjectName("primary")
        self.btn.clicked.connect(lambda _=False: self.toggled.emit())
        row.addWidget(self.btn_prev)
        row.addWidget(self.btn, 1)
        row.addWidget(self.btn_next)
        self.v.addLayout(row)
        self.sl = self.slider("Hız", -5, 8, rate, "", self.rateChanged.emit)
        v = QHBoxLayout()
        v.addWidget(QLabel("Ses"))
        self.cb = QComboBox()
        self.cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cb.setMinimumContentsLength(20)
        self.cb.activated.connect(lambda _i: self.voiceChosen.emit(self.cb.currentData() or ""))
        v.addWidget(self.cb, 1)
        self.v.addLayout(v)
        self.note = QLabel()
        self.note.setObjectName("hint")
        self.note.setWordWrap(True)
        self.v.addWidget(self.note)

    def set_voices(self, voices: List[Tuple[str, str]], current: str) -> None:
        self.cb.clear()
        for key, label in voices:
            self.cb.addItem(label, key)
        self.cb.setCurrentIndex(max(0, self.cb.findData(current)))

    def show_running(self, on: bool) -> None:
        self.btn.setText("Duraklat" if on else "Oku")
        self.btn.setIcon(icon("pause" if on else "play", "on_accent"))


class ReaderFoot(QWidget):
    """Sayfanın altındaki sessiz bilgi satırı; renkleri ışık kipinden gelir."""
    HEIGHT = 30

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.left = self.center = self.right = ""
        self.frac = 0.0
        self.ink = QColor("#000000")
        self.hide()

    def set_info(self, left: str, center: str, right: str, frac: float) -> None:
        new = (left, center, right, round(frac, 4))
        if new != (self.left, self.center, self.right, round(self.frac, 4)):
            self.left, self.center, self.right, self.frac = left, center, right, frac
            self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QColor(self.ink)
        c.setAlphaF(0.62)
        f = QFont(self.font())
        f.setPixelSize(12)
        p.setFont(f)
        p.setPen(c)
        w = self.width()
        text_r = QRectF(18, 0, w - 36, self.height() - 5)
        third = text_r.width() * 0.38
        fm = p.fontMetrics()
        flags = Qt.AlignmentFlag.AlignVCenter
        p.drawText(QRectF(text_r.x(), 0, third, text_r.height()), flags | Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(self.left, Qt.TextElideMode.ElideRight, int(third)))
        p.drawText(text_r, flags | Qt.AlignmentFlag.AlignHCenter, self.center)
        p.drawText(QRectF(text_r.right() - third, 0, third, text_r.height()), flags | Qt.AlignmentFlag.AlignRight,
                   fm.elidedText(self.right, Qt.TextElideMode.ElideLeft, int(third)))
        c.setAlphaF(0.12)
        p.fillRect(QRectF(0, self.height() - 3, w, 3), c)
        path = QPainterPath()
        path.addRoundedRect(QRectF(-3, self.height() - 3, w * self.frac + 3, 3), 1.5, 1.5)
        a = theme.qcolor("accent")
        p.fillPath(path, a)
        p.end()

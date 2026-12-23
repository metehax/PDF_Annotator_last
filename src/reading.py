"""
reading.py
==========
Okuma çekirdeği (arayüzsüz): kaldığı yer, okuma süresi, hız ve kalan süre tahmini, günlük hedef, odak döngüsü.

Veriler yalnızca bu bilgisayarda, tek bir JSON dosyasında durur (`ReadingStore`). Zaman ölçümü dışarıdan verilen
saniyeyle çalışır (`tick(now)`), bu yüzden gerçek saat beklemeden sınanabilir.
"""

from __future__ import annotations

import datetime
import json
import os
import statistics
from typing import Dict, List, Optional, Tuple

DOCS_MAX = 400                     # en son okunan bu kadar belge hatırlanır
DAYS_MAX = 400
READ_MIN = 4.0                     # sn; bundan kısa görünen sayfa "okundu" sayılmaz (sayfa çevirme)
READ_MAX = 900.0                   # sn; bundan uzunu hız hesabına girmez (masadan kalkılmış)
PACE_KEEP = 40                     # hız, son bu kadar sayfanın ortancasından
PACE_MIN_PAGES = 3                 # tahmin göstermek için gereken okunmuş sayfa
REMEMBER_MIN_PAGES = 3             # daha kısa belgede kaldığı yer hatırlanmaz


def fmt_duration(seconds: float) -> str:
    """"45 sn", "12 dk", "1 sa 05 dk" """
    s = int(max(0, seconds))
    if s < 60:
        return f"{s} sn"
    m = s // 60
    return f"{m} dk" if m < 60 else f"{m // 60} sa {m % 60:02d} dk"


def fmt_clock(seconds: float) -> str:
    """"12:05" ya da "1:02:05" """
    s = int(max(0, seconds))
    h, m, s = s // 3600, s // 60 % 60, s % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def pack_pages(pages) -> str:
    """{0,1,2,5} → "0-2,5" (dosyada kısa dursun)."""
    out, run = [], []
    for p in sorted(pages):
        if run and p == run[-1] + 1:
            run.append(p)
        else:
            if run:
                out.append(run)
            run = [p]
    if run:
        out.append(run)
    return ",".join(str(r[0]) if len(r) == 1 else f"{r[0]}-{r[-1]}" for r in out)


def unpack_pages(text) -> set:
    out = set()
    for part in str(text or "").split(","):
        a, _, b = part.partition("-")
        if a.isdigit():
            out.update(range(int(a), (int(b) if b.isdigit() else int(a)) + 1))
    return out


class ReadingStore:
    """Belge başına konum/süre ve gün gün okuma özeti. Dosya bozuksa boş başlar, okuma asla engellenmez."""

    def __init__(self, path: str):
        self.path = path
        self.docs: Dict[str, dict] = {}
        self.days: Dict[str, dict] = {}
        self._dirty = False
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            self.docs = {k: v for k, v in d.get("docs", {}).items() if isinstance(v, dict)}
            self.days = {k: v for k, v in d.get("days", {}).items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            pass

    @staticmethod
    def key(path: str) -> str:
        return os.path.normcase(os.path.abspath(path))

    def doc(self, path: str) -> dict:
        d = self.docs.setdefault(self.key(path), {})
        d.setdefault("page", 0)
        d.setdefault("frac", 0.0)
        d.setdefault("pages", 0)
        d.setdefault("sec", 0.0)
        d.setdefault("read", "")
        d.setdefault("pace", [])
        return d

    def _peek(self, path: str) -> dict:
        """Kaydı okur; yoksa oluşturmaz (istatistik göstermek iz bırakmasın)."""
        return self.docs.get(self.key(path), {})

    def seconds(self, path: str) -> float:
        return float(self._peek(path).get("sec", 0.0))

    def set_position(self, path: str, page: int, frac: float, pages: int, today: Optional[str] = None) -> None:
        d = self.doc(path)
        new = (int(page), round(min(max(float(frac), 0.0), 1.0), 4), int(pages))
        if (d["page"], d["frac"], d["pages"]) != new:
            d["page"], d["frac"], d["pages"] = new
            self._dirty = True
        d["last"] = today or _today()

    def position(self, path: str, pages: int) -> Optional[Tuple[int, float]]:
        """Kaldığı yer; belge kısaysa, baştaysa ya da sayfa sayısı değişmişse None."""
        d = self.docs.get(self.key(path))
        if not d or pages < REMEMBER_MIN_PAGES or d.get("pages") != pages:
            return None
        page, frac = int(d.get("page", 0)), float(d.get("frac", 0.0))
        if not (0 <= page < pages) or (page == 0 and frac < 0.15):
            return None
        return page, frac

    def add_time(self, path: str, seconds: float, today: Optional[str] = None) -> None:
        if seconds <= 0:
            return
        self.doc(path)["sec"] += seconds
        day = self.days.setdefault(today or _today(), {"sec": 0.0, "pages": 0})
        day["sec"] += seconds
        self._dirty = True

    def page_done(self, path: str, page: int, seconds: float, today: Optional[str] = None) -> bool:
        """Sayfadan ayrılınca: yeterince kaldıysa okunmuş sayılır. İlk kez okunduysa True."""
        if seconds < READ_MIN:
            return False
        d = self.doc(path)
        if seconds <= READ_MAX:
            d["pace"] = (d["pace"] + [round(seconds, 1)])[-PACE_KEEP:]
        read = unpack_pages(d["read"])
        fresh = page not in read
        if fresh:
            d["read"] = pack_pages(read | {page})
            day = self.days.setdefault(today or _today(), {"sec": 0.0, "pages": 0})
            day["pages"] += 1
        self._dirty = True
        return fresh

    def pages_read(self, path: str) -> int:
        return len(unpack_pages(self._peek(path).get("read", "")))

    def pace(self, path: str) -> Optional[float]:
        """Sayfa başına saniye (ortanca) ya da henüz bilinmiyorsa None."""
        p = self._peek(path).get("pace", [])
        return statistics.median(p) if len(p) >= PACE_MIN_PAGES else None

    def remaining(self, path: str, page: int, pages: int) -> Optional[float]:
        """Bulunduğu sayfa dahil belge sonuna kalan yaklaşık saniye."""
        p = self.pace(path)
        return None if p is None else p * max(0, pages - page)

    def forget_doc(self, path: str) -> bool:
        """Bir belgenin yerini, süresini ve hızını siler (günlük toplamlar kalır). Diske yazılamazsa False."""
        self.docs.pop(self.key(path), None)
        self._dirty = True
        return self.save()

    def clear(self) -> bool:
        """Bütün okuma kaydını bellekten ve diskten siler. Dosya silinemezse False."""
        self.docs, self.days, self._dirty = {}, {}, False
        done = True
        for p in (self.path, self.path + ".part"):
            try:
                os.remove(p)
            except FileNotFoundError:
                pass
            except OSError:
                done = False
        if not done:
            self._dirty = True                 # silinemedi: boş kayıt üzerine yazılsın
            done = self.save()
        return done

    def today(self, today: Optional[str] = None) -> Tuple[float, int]:
        d = self.days.get(today or _today(), {})
        return float(d.get("sec", 0.0)), int(d.get("pages", 0))

    def week(self, today: Optional[str] = None) -> List[Tuple[str, float, int]]:
        """Son 7 gün (eskiden yeniye): (tarih, saniye, sayfa)."""
        end = datetime.date.fromisoformat(today or _today())
        out = []
        for back in range(6, -1, -1):
            k = (end - datetime.timedelta(days=back)).isoformat()
            out.append((k, *self.today(k)))
        return out

    def streak(self, goal_pages: int = 0, today: Optional[str] = None) -> int:
        """Aralıksız okunan gün sayısı (hedef verilirse hedefin tuttuğu günler). Bugün henüz okunmadıysa dünden sayılır."""
        def ok(k):
            sec, pages = self.today(k)
            return pages >= goal_pages if goal_pages > 0 else sec >= 60 or pages > 0
        day = datetime.date.fromisoformat(today or _today())
        if not ok(day.isoformat()):
            day -= datetime.timedelta(days=1)
        n = 0
        while ok(day.isoformat()):
            n += 1
            day -= datetime.timedelta(days=1)
        return n

    def save(self) -> bool:
        if not self._dirty:
            return True
        if len(self.docs) > DOCS_MAX:
            keep = sorted(self.docs.items(), key=lambda kv: kv[1].get("last", ""))[-DOCS_MAX:]
            self.docs = dict(keep)
        if len(self.days) > DAYS_MAX:
            self.days = dict(sorted(self.days.items())[-DAYS_MAX:])
        tmp = self.path + ".part"
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"docs": self.docs, "days": self.days}, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError:
            return False
        self._dirty = False
        return True


class ReadingClock:
    """Yalnız gerçekten okunurken işleyen süreölçer: elle duraklatılabilir, hareket kesilince kendiliğinden durur."""

    def __init__(self, idle_sec: float = 240.0):
        self.idle_sec = idle_sec               # 0: hareketsizlikte durma
        self.elapsed = 0.0                     # bu oturumda sayılan saniye
        self.running = False
        self._last: Optional[float] = None
        self._touch = 0.0

    def start(self, now: float) -> None:
        self.running, self._last, self._touch = True, now, now

    def pause(self) -> None:
        self.running, self._last = False, None

    def touch(self, now: float) -> None:
        self._touch = now

    def is_idle(self, now: float) -> bool:
        return self.idle_sec > 0 and now - self._touch > self.idle_sec

    def tick(self, now: float) -> float:
        """Son çağrıdan bu yana sayılacak saniye (duraklatılmış, boşta ya da bilgisayar uyumuşsa 0)."""
        if not self.running:
            return 0.0
        last, self._last = self._last, now
        if last is None or self.is_idle(now):
            return 0.0
        dt = now - last
        if dt <= 0 or dt > 30:                 # uyku/donma: geçen zaman okuma sayılmaz
            return 0.0
        self.elapsed += dt
        return dt


class FocusTimer:
    """Sayaç: "focus" (çalışma/mola döngüsü) ya da "countdown" (geri sayım)."""

    def __init__(self):
        self.kind = ""                         # "" kapalı | focus | countdown
        self.work = 25 * 60
        self.rest = 5 * 60
        self.phase = "work"                    # work | rest | done
        self.left = 0.0
        self.rounds = 0
        self.paused = False

    def start_focus(self, work_min: float, rest_min: float) -> None:
        self.kind, self.phase, self.paused, self.rounds = "focus", "work", False, 0
        self.work, self.rest = work_min * 60, rest_min * 60
        self.left = self.work

    def start_countdown(self, minutes: float) -> None:
        self.kind, self.phase, self.paused = "countdown", "work", False
        self.work = self.left = minutes * 60

    def stop(self) -> None:
        self.kind, self.left = "", 0.0

    @property
    def active(self) -> bool:
        return bool(self.kind) and self.phase != "done"

    @property
    def total(self) -> float:
        return self.rest if self.phase == "rest" else self.work

    def tick(self, seconds: float) -> str:
        """Geçen süreyi düşer. Evre değişirse yenisini döndürür: "rest", "work", "done"; değişmezse ""."""
        if not self.active or self.paused or seconds <= 0:
            return ""
        self.left -= seconds
        if self.left > 0:
            return ""
        if self.kind == "countdown":
            self.phase, self.left = "done", 0.0
        elif self.phase == "work":
            self.rounds += 1
            self.phase, self.left = "rest", self.rest
        else:
            self.phase, self.left = "work", self.work
        return self.phase


def _today() -> str:
    return datetime.date.today().isoformat()

# -*- coding: utf-8 -*-
"""Stickboard - a daily / weekly / monthly sticky note board that lives on your desktop.

All notes are kept in a single list; the Day, Week, Month and Done views draw that
same list differently, so they are always consistent with each other.

Important days (holidays, birthdays, ...) are a second list with colour categories.
They are not tasks: they show as banners on their dates and in the Dates view.

Power use: no animation. The screen is repainted only when something changes,
and once a minute it checks whether the date has changed.
"""
import json
import os
import random
import shutil
import sys
import uuid
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import date, datetime, timedelta
from pathlib import Path

from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtCore import (QDate, QEvent, QLocale, QLockFile, QPoint, QPointF, QProcess, QRect,
                            QRectF, QSettings, Qt, QTimer)
from PySide6.QtGui import (QAction, QActionGroup, QColor, QFont, QFontMetricsF,
                           QIcon, QKeySequence, QLinearGradient, QPainter,
                           QPainterPath, QPen,
                           QPixmap,
                           QShortcut, QSyntaxHighlighter, QTextCharFormat,
                           QTextLayout, QTextOption)
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox,
                               QDateEdit, QDialog, QDialogButtonBox, QFormLayout,
                               QFrame, QHBoxLayout, QInputDialog, QLineEdit, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QSpinBox, QSystemTrayIcon, QToolButton,
                               QVBoxLayout, QWidget)

APP = "Stickboard"
OLD_APP = "MasaPanosu"        # former name; its notes are carried over
OLD_VIEWS = {"gun": "day", "hafta": "week", "ay": "month", "biten": "done"}
WINDOWS = sys.platform == "win32"

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
         "August", "September", "October", "November", "December"]
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DAYS_SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# sticky note colors: (name, color)
COLORS = [("Yellow", "#FFE066"), ("Pink", "#FFA8B8"), ("Blue", "#9AD4F5"),
           ("Green", "#B9E58A"), ("Orange", "#FFC078"), ("Purple", "#D0BCF7")]
BOARD_BG = "#2C3B29"
CHALK = "#F3F5EA"
INK = "#26291F"
PAPER = "#F7F4E8"          # paper of the day page
PEN = "#1D3A8F"          # ballpoint pen that scribbles out finished work

HEADER, SHELF, PAD, EDGE = 50, 84, 12, 7
POOL = 196                # width of the "to-do" corner in month view
STRIP, STRIP_GAP = 17, 2
VIEWS = ("day", "week", "month", "done", "dates")
MIN_W, MIN_H = 600, 400
TEXT_SIZES = (("Small", .88), ("Normal", 1.0), ("Large", 1.18), ("Extra large", 1.4))
BOARD_SIZES = (("Compact", 700, 450), ("Standard", 900, 600), ("Large", 1280, 800),
               ("Half screen", .5, 1.0), ("Full screen", 1.0, 1.0))

# (id, name, colour) of the categories a new board starts with
CATEGORIES = [("holiday", "Holiday", "#D9443A"), ("birthday", "Birthday", "#D4568C"),
              ("anniversary", "Anniversary", "#8463C9"), ("special", "Special day", "#2F86C5"),
              ("important", "Important", "#D9861C")]

# Turkish public holidays: (month, day, name) repeat every year ...
TR_FIXED = [(1, 1, "Yılbaşı"), (4, 23, "Ulusal Egemenlik ve Çocuk Bayramı"),
            (5, 1, "Emek ve Dayanışma Günü"), (5, 19, "Gençlik ve Spor Bayramı"),
            (7, 15, "Demokrasi ve Millî Birlik Günü"), (8, 30, "Zafer Bayramı"),
            (10, 29, "Cumhuriyet Bayramı")]
# ... religious ones move: (first day, number of days, name)
TR_MOVING = [("2027-03-09", 3, "Ramazan Bayramı"), ("2027-05-16", 4, "Kurban Bayramı")]


def monday(d):
    return d - timedelta(days=d.weekday())


def month_key(d):
    return d.isoformat()[:7]


# ---------------------------------------------------------------- data
@dataclass(eq=False)
class Note:
    id: str
    text: str
    day: str              # "2026-12-24" = that day, "2026-12" = that month's to-do corner
    color: int = 0
    done: bool = False
    torn: bool = False    # a piece torn off another note
    done_at: str = ""     # completion time, "2026-12-24T14:05:00"
    comments: list = field(default_factory=list)   # comment lines on the day page
    origin: str = ""      # id of the note a ticked row was torn from
    origin_line: int = 0  # and its row number there
    topic: str = ""       # title of the note a torn piece came from

    @property
    def done_date(self):
        """Day it was finished; older notes without it use their day / the 1st of the month."""
        if self.done_at:
            return date.fromisoformat(self.done_at[:10])
        return date.fromisoformat(self.day if len(self.day) > 7 else self.day + "-01")

    @property
    def title(self):
        return self.text.strip().split("\n", 1)[0].strip()

    @property
    def body(self):
        parts = self.text.strip().split("\n", 1)
        return parts[1].strip() if len(parts) > 1 else ""


@dataclass(eq=False)
class Category:
    id: str
    name: str
    color: str
    hidden: bool = False


@dataclass(eq=False)
class Event:
    """An important day. Not a task: it can't be ticked off."""
    id: str
    title: str
    start: str            # "2027-03-09"
    category: str
    days: int = 1
    yearly: bool = False

    def start_in(self, year):
        first = date.fromisoformat(self.start)
        if not self.yearly:
            return first
        try:
            return first.replace(year=year)
        except ValueError:                  # 29 February in an ordinary year
            return date(year, 2, 28)

    def covers(self, d):
        years = (d.year - 1, d.year) if self.yearly else (d.year,)
        return any(0 <= (d - self.start_in(max(y, 1))).days < self.days for y in years)

    def next_start(self, today):
        """First day of the current or next occurrence; None if it is all in the past."""
        for y in ((today.year - 1, today.year, today.year + 1) if self.yearly else (today.year,)):
            first = self.start_in(y)
            if (today - first).days < self.days:
                return first
        return None


class Store:
    """Keeps notes, important days and settings in a single JSON file."""

    def __init__(self, folder):
        self.path = Path(folder) / "notes.json"
        self.backup = Path(folder) / "notes.backup.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.notes, self.settings, self.events = [], {}, []
        self.categories = [Category(*c) for c in CATEGORIES]
        for p in (self.path, self.backup):
            if not p.exists():
                continue
            try:
                raw = json.loads(p.read_text("utf-8"))
                known = {f.name for f in fields(Note)}    # ignore unknown fields
                notes = [Note(**{k: v for k, v in n.items() if k in known})
                         for n in raw["notes"]]
                for n in notes:
                    date.fromisoformat(n.day if len(n.day) > 7 else n.day + "-01")
                    n.color = int(n.color) % len(COLORS)
                    n.comments = ([str(c) for c in n.comments]
                                  if isinstance(n.comments, list) else [])
                    try:
                        datetime.fromisoformat(n.done_at)
                    except (ValueError, TypeError):
                        n.done_at = ""
                    n.origin_line = int(n.origin_line)
                    n.topic = str(n.topic or "")
                self.notes, self.settings = notes, dict(raw.get("settings", {}))
                self.load_events(raw)
                break
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                # Don't delete a broken file, set it aside; then try the backup.
                try:
                    os.replace(p, p.with_suffix(".broken"))
                except OSError:
                    pass

    def load_events(self, raw):
        """A bad entry is skipped; it must never cost the user their notes."""
        cats, events = [], []
        for c in raw.get("categories", []):
            try:
                if QColor(c["color"]).isValid():
                    cats.append(Category(str(c["id"]), str(c["name"]), c["color"],
                                         bool(c.get("hidden"))))
            except (KeyError, TypeError, AttributeError):
                pass
        self.categories = cats or self.categories
        for e in raw.get("events", []):
            try:
                date.fromisoformat(e["start"])
                events.append(Event(str(e["id"]), str(e["title"]), e["start"],
                                    str(e.get("category", "")),
                                    max(1, min(60, int(e.get("days", 1)))),
                                    bool(e.get("yearly"))))
            except (KeyError, TypeError, ValueError, AttributeError):
                pass
        self.events = events

    def category(self, event):
        return next((c for c in self.categories if c.id == event.category),
                    self.categories[0])

    def events_on(self, d):
        return sorted((e for e in self.events
                       if not self.category(e).hidden and e.covers(d)),
                      key=lambda e: (self.categories.index(self.category(e)), e.title))

    def upcoming(self, today):
        """[(first day, event)] of everything still ahead, nearest first."""
        found = [(e.next_start(today), e) for e in self.events
                 if not self.category(e).hidden]
        return sorted((f for f in found if f[0]), key=lambda f: (f[0], f[1].title))

    def add_turkish_holidays(self, year):
        """Adds the ones that are missing; returns how many."""
        cat = next((c for c in self.categories if c.id == "holiday"), self.categories[0])
        cat.hidden = False
        wanted = [(f"{year}-{m:02d}-{d:02d}", 1, name, True) for m, d, name in TR_FIXED]
        wanted += [(start, days, name, False) for start, days, name in TR_MOVING]
        have = {(e.title, e.start if not e.yearly else e.start[5:]) for e in self.events}
        added = 0
        for start, days, name, yearly in wanted:
            if (name, start[5:] if yearly else start) not in have:
                self.events.append(Event(uuid.uuid4().hex[:12], name, start, cat.id,
                                         days, yearly))
                added += 1
        return added

    def save(self):
        data = {"notes": [asdict(n) for n in self.notes], "settings": self.settings,
                "events": [asdict(e) for e in self.events],
                "categories": [asdict(c) for c in self.categories]}
        tmp = self.path.with_suffix(".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            if self.path.exists():
                os.replace(self.path, self.backup)
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False

    def on(self, key):
        """Unfinished notes of a day / month."""
        return [n for n in self.notes if n.day == key and not n.done]

    def shown(self, key):
        """What is on screen: open notes first, then finished (crumpled) ones."""
        return sorted((n for n in self.notes if n.day == key), key=lambda n: n.done)

    def finished(self, key):
        """Notes finished in month "2026-12"."""
        return [n for n in self.notes if n.done and month_key(n.done_date) == key]

    def put(self, note, key, before=None):
        """Put a note on a day or in the month corner; before `before` if given."""
        if before is note:
            return
        if note in self.notes:
            self.notes.remove(note)
        note.day = key
        self.notes.insert(self.notes.index(before) if before else len(self.notes), note)


# ---------------------------------------------------------------- text helpers
def font(px, bold=False, strike=False):
    f = QFont()
    f.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Noto Sans", "DejaVu Sans"])
    f.setPixelSize(px)
    f.setWeight(QFont.DemiBold if bold else QFont.Normal)
    f.setStrikeOut(strike)
    f.setHintingPreference(QFont.PreferNoHinting)   # so scaled text doesn't overflow
    return f


def draw_box(p, r, checked=False, preview=False):
    """Tick box."""
    p.save()
    p.setPen(QPen(QColor(INK), max(1.4, r.width() / 11)))
    p.setBrush(QColor(INK) if checked else QColor(255, 255, 255, 225))
    p.drawRoundedRect(r, 3, 3)
    if checked or preview:
        ink = QColor("#FFFFFF" if checked else INK)
        ink.setAlphaF(1.0 if checked else .55)
        p.setPen(QPen(ink, max(1.8, r.width() / 8), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        path = QPainterPath(QPointF(r.x() + r.width() * .22, r.y() + r.height() * .52))
        path.lineTo(r.x() + r.width() * .42, r.y() + r.height() * .72)
        path.lineTo(r.x() + r.width() * .78, r.y() + r.height() * .30)
        p.drawPath(path)
    p.restore()


def wrap(text, f, width, max_lines):
    """Split text into lines, ending the last one with ... if it doesn't fit."""
    out, fm = [], QFontMetricsF(f)
    if max_lines <= 0:
        return out
    paras = text.split("\n")
    for i, para in enumerate(paras):
        if not para:
            out.append("")
        lay = QTextLayout(para, f)
        opt = QTextOption()
        opt.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        lay.setTextOption(opt)
        lay.beginLayout()
        # QTextLayout positions are UTF-16; cut in the same unit for emoji.
        u16 = para.encode("utf-16-le", "surrogatepass")
        while para:
            line = lay.createLine()
            if not line.isValid():
                break
            line.setLineWidth(max(width, 10))
            a, n = line.textStart(), line.textLength()
            rest = u16[a * 2:].decode("utf-16-le", "ignore")
            piece = u16[a * 2:(a + n) * 2].decode("utf-16-le", "ignore").rstrip()
            if len(out) == max_lines - 1:
                more = a + n < len(u16) // 2
                if more:
                    piece = fm.elidedText(rest, Qt.ElideRight, width)
                elif i < len(paras) - 1:
                    piece = fm.elidedText(piece + " …", Qt.ElideRight, width)
                lay.endLayout()
                return out + [piece]
            out.append(piece)
        lay.endLayout()
        if len(out) >= max_lines:
            return out[:max_lines]
    return out


# ---------------------------------------------------------------- note editor
class TitleBold(QSyntaxHighlighter):
    def highlightBlock(self, text):
        if self.currentBlock().blockNumber() == 0:
            fmt = QTextCharFormat()
            fmt.setFontWeight(QFont.Bold)
            self.setFormat(0, len(text), fmt)


class Editor(QFrame):
    """Large note that opens over the board. The first line is the title."""

    def __init__(self, board):
        super().__init__(board)
        self.board, self.note, self.is_new = board, None, False
        self.color = 0
        self.setObjectName("editor")
        self.text = QPlainTextEdit(self)
        self.text.setFont(font(15))
        self.text.setPlaceholderText("Title\nDetails on the lines below.\nIn the month corner each line\nbecomes a tear-off row.")
        self.text.setTabChangesFocus(True)
        self.text.setFrameShape(QFrame.NoFrame)
        self.bold = TitleBold(self.text.document())
        box = QVBoxLayout(self)
        box.setContentsMargins(10, 12, 10, 8)
        box.setSpacing(6)
        box.addWidget(self.text)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.dots = []
        for i, (name, col) in enumerate(COLORS):
            b = self._button("", name)
            b.setFixedSize(20, 20)
            b.clicked.connect(lambda _=False, i=i: self.set_color(i))
            self.dots.append((b, col))
            row.addWidget(b)
        row.addStretch()
        self.delete = self._button("Delete", "Delete note")
        self.delete.clicked.connect(self.remove)
        row.addWidget(self.delete)
        box.addLayout(row)
        self.tick = TickButton(board)          # the large box next to the editor
        self.tick.clicked = self.toggle_done
        self.text.installEventFilter(self)
        self.tick.hide()
        self.hide()

    def _button(self, label, tip):
        b = QToolButton(self)
        b.setText(label)
        b.setToolTip(tip)
        b.setAccessibleName(tip)
        b.setFocusPolicy(Qt.NoFocus)
        b.setCursor(Qt.PointingHandCursor)
        return b

    def set_color(self, i):
        self.color = i
        col = QColor(COLORS[i][1])
        self.setStyleSheet(
            f"#editor{{background:{col.name()};border:1px solid {col.darker(135).name()};}}"
            f"QPlainTextEdit{{background:transparent;color:{INK};"
            "selection-background-color:#2C3B29;selection-color:white;}"
            f"QToolButton{{color:{INK};background:transparent;border:none;"
            f"border-radius:4px;padding:3px 7px;font-size:{round(13 * self.board.z)}px;}}"
            "QToolButton:hover{background:rgba(0,0,0,28);}")
        for j, (b, c) in enumerate(self.dots):
            edge = f"2px solid {INK}" if j == i else "1px solid rgba(0,0,0,90)"
            d = round(20 * self.board.z)
            b.setFixedSize(d, d)
            b.setStyleSheet(f"QToolButton{{background:{c};border:{edge};border-radius:{d // 2}px;padding:0}}")

    def open(self, note, anchor, is_new=False):
        self.note, self.is_new = note, is_new
        self.set_color(note.color)
        z = self.board.z
        self.text.setFont(font(round(15 * z)))
        self.text.setPlainText(note.text)
        area = QRect(8, 8, int(self.board.width() / z) - 16, int(self.board.height() / z) - 16)
        side = self.board.fs(40)               # large tick box
        w = min(max(int(anchor.width()), self.board.fs(262)), area.width() - side - 6)
        h = min(max(int(anchor.height()), self.board.fs(220)), area.height())
        r = QRect(int(anchor.x()), int(anchor.y()), w, h)
        r.moveLeft(max(area.left(), min(r.left(), area.right() - w)))
        r.moveTop(max(area.top(), min(r.top(), area.bottom() - h)))
        if r.right() + side + 6 > area.right() and r.left() - side - 6 < area.left():
            r.moveRight(area.right() - side - 6)
        def scaled(q):
            return QRect(round(q.x() * z), round(q.y() * z),
                         round(q.width() * z), round(q.height() * z))
        self.setGeometry(scaled(r))
        tx = r.right() + 7
        if tx + side > area.right() + 1:
            tx = r.left() - side - 6
        self.tick.setGeometry(scaled(QRect(tx, r.top(), side, side)))
        self.tick.checked = note.done
        self.tick.setToolTip("Untick" if note.done else "Done")
        self.show()
        self.raise_()
        self.tick.show()
        self.tick.raise_()
        self.board.activateWindow()
        self.text.setFocus()
        self.text.moveCursor(self.text.textCursor().MoveOperation.End)

    def sync(self):
        """Copy the text into the note and save, without closing."""
        if not self.note:
            return
        n, store = self.note, self.board.store
        text = self.text.toPlainText().strip()
        if not text:
            return
        changed = (n.text, n.color) != (text, self.color)
        n.text, n.color = text, self.color
        if self.is_new:
            store.notes.append(n)
            self.is_new, changed = False, True
        if changed:
            store.settings["color"] = n.color
            self.board.forget()
            self.board.save()

    def commit(self):
        if not self.note:
            return
        self.sync()
        note, empty = self.note, not self.text.toPlainText().strip()
        was_new, self.note = self.is_new, None
        self.hide()
        self.tick.hide()
        if empty and not was_new:
            self.board.delete_note(note)
        self.board.refresh()

    def remove(self):
        note, was_new, self.note = self.note, self.is_new, None
        self.hide()
        self.tick.hide()
        if not was_new:
            self.board.delete_note(note)
        self.board.refresh()

    def toggle_done(self):
        note = self.note
        if not note or not self.text.toPlainText().strip():
            return
        self.commit()
        self.board.toggle(note)

    def eventFilter(self, obj, e):
        if e.type() == QEvent.KeyPress:
            ctrl_enter = (e.key() in (Qt.Key_Return, Qt.Key_Enter)
                          and e.modifiers() & Qt.ControlModifier)
            if e.key() == Qt.Key_Escape or ctrl_enter:
                self.commit()
                return True
        return super().eventFilter(obj, e)


class TickButton(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.checked, self.over, self.clicked = False, False, None
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName("Done")

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        draw_box(p, QRectF(self.rect()).adjusted(2, 2, -2, -2), self.checked, self.over)

    def enterEvent(self, e):
        self.over = True
        self.update()

    def leaveEvent(self, e):
        self.over = False
        self.update()

    def mousePressEvent(self, e):
        e.accept()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked()


class CommentLine(QLineEdit):
    """In-place input on top of a line of the day page."""

    def __init__(self, board):
        super().__init__(board)
        self.board = board
        self.setFrame(False)
        self.setStyleSheet(f"QLineEdit{{background:#FFF3B0;color:{INK};padding:0 2px;"
                           "selection-background-color:#2C3B29;selection-color:white;}")
        self.returnPressed.connect(board.next_line)
        self.hide()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.board.commit_line()
            self.board.setFocus()
            return
        super().keyPressEvent(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        # mousePressEvent handles clicks on the board.
        if e.reason() not in (Qt.PopupFocusReason, Qt.MouseFocusReason):
            self.board.sync_line()


# ---------------------------------------------------------------- important days
def swatch(color):
    pm = QPixmap(14, 14)
    pm.fill(QColor(color))
    return QIcon(pm)


def on_color(color):
    """Text colour that stays readable on a category colour."""
    c = QColor(color)
    light = .299 * c.red() + .587 * c.green() + .114 * c.blue()
    return INK if light > 160 else "#FFFFFF"


class EventDialog(QDialog):
    def __init__(self, store, day, event=None):
        super().__init__(None, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.store, self.entry, self.deleted = store, event, False
        self.setWindowTitle("Edit important day" if event else "New important day")
        self.setMinimumWidth(360)
        form = QFormLayout(self)
        self.title = QLineEdit(event.title if event else "")
        self.title.setPlaceholderText("Mum's birthday")
        form.addRow("Title", self.title)
        first = date.fromisoformat(event.start) if event else day
        self.date = QDateEdit(QDate(first.year, first.month, first.day))
        self.date.setLocale(QLocale(QLocale.English))
        self.date.setCalendarPopup(True)
        self.date.setDisplayFormat("d MMMM yyyy")
        form.addRow("Date", self.date)
        self.days = QSpinBox()
        self.days.setRange(1, 60)
        self.days.setValue(event.days if event else 1)
        form.addRow("Number of days", self.days)
        self.category = QComboBox()
        for c in store.categories:
            self.category.addItem(swatch(c.color), c.name, c.id)
        current = store.category(event).id if event else store.settings.get("category", "special")
        self.category.setCurrentIndex(max(0, self.category.findData(current)))
        form.addRow("Category", self.category)
        self.yearly = QCheckBox("Repeats every year")
        self.yearly.setChecked(event.yearly if event else current in ("birthday", "anniversary"))
        form.addRow("", self.yearly)
        if not event:
            self.category.currentIndexChanged.connect(lambda _: self.yearly.setChecked(
                self.category.currentData() in ("birthday", "anniversary")))
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        if event:
            delete = buttons.addButton("Delete", QDialogButtonBox.DestructiveRole)
            delete.clicked.connect(self.remove)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.title.setFocus()

    def remove(self):
        if QMessageBox.question(self, APP, f"Delete “{self.entry.title}”?") == QMessageBox.Yes:
            self.deleted = True
            super().accept()

    def accept(self):
        if self.title.text().strip():
            super().accept()
        else:
            self.title.setFocus()

    def apply(self):
        """Write the dialog back into the store."""
        store = self.store
        if self.deleted:
            store.events.remove(self.entry)
            return
        e = self.entry or Event(uuid.uuid4().hex[:12], "", "", "")
        d = self.date.date()
        e.title = self.title.text().strip()
        e.start = date(d.year(), d.month(), d.day()).isoformat()
        e.days, e.yearly = self.days.value(), self.yearly.isChecked()
        e.category = store.settings["category"] = self.category.currentData()
        if not self.entry:
            store.events.append(e)


class CategoryDialog(QDialog):
    """Name, colour and visibility of the categories. Changes apply at once."""

    def __init__(self, store):
        super().__init__(None, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.store = store
        self.setWindowTitle("Categories")
        self.setMinimumWidth(320)
        box = QVBoxLayout(self)
        self.list = QListWidget()
        self.list.itemChanged.connect(self.ticked)
        self.list.itemDoubleClicked.connect(lambda _: self.rename())
        box.addWidget(self.list)
        row = QHBoxLayout()
        for label, fn in (("New…", self.add), ("Rename…", self.rename),
                          ("Colour…", self.recolor), ("Delete", self.remove)):
            b = QPushButton(label)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, fn=fn: fn())
            row.addWidget(b)
        box.addLayout(row)
        self.fill()

    def fill(self, row=0):
        self.list.blockSignals(True)
        self.list.clear()
        for c in self.store.categories:
            item = QListWidgetItem(swatch(c.color), c.name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked if c.hidden else Qt.Checked)
            self.list.addItem(item)
        self.list.blockSignals(False)
        self.list.setCurrentRow(max(0, min(row, self.list.count() - 1)))

    def current(self):
        return self.store.categories[self.list.currentRow()]

    def ticked(self, item):
        self.store.categories[self.list.row(item)].hidden = item.checkState() != Qt.Checked

    def add(self):
        name, ok = QInputDialog.getText(self, APP, "Name of the new category:")
        if ok and name.strip():
            self.store.categories.append(Category(uuid.uuid4().hex[:8], name.strip(), "#2E9E8F"))
            self.fill(len(self.store.categories) - 1)
            self.recolor()

    def rename(self):
        c = self.current()
        name, ok = QInputDialog.getText(self, APP, "Name:", text=c.name)
        if ok and name.strip():
            c.name = name.strip()
            self.fill(self.list.currentRow())

    def recolor(self):
        c = self.current()
        color = QColorDialog.getColor(QColor(c.color), self, "Category colour")
        if color.isValid():
            c.color = color.name()
            self.fill(self.list.currentRow())

    def remove(self):
        cats, c = self.store.categories, self.current()
        if len(cats) == 1:
            return
        rest = next(x for x in cats if x is not c)
        if QMessageBox.question(self, APP, f"Delete “{c.name}”? Its days move to "
                                f"“{rest.name}”.") != QMessageBox.Yes:
            return
        for e in self.store.events:
            if e.category == c.id:
                e.category = rest.id
        cats.remove(c)
        self.fill()


# ---------------------------------------------------------------- board
class Board(QWidget):
    def __init__(self, store):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnBottomHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setWindowTitle("Stickboard")
        self.setMinimumSize(MIN_W, MIN_H)
        self.store = store
        s = store.settings
        view = OLD_VIEWS.get(s.get("view"), s.get("view"))
        self.view = view if view in VIEWS else "week"
        self.today = date.today()
        self.anchor = self.today
        self.scroll = {}          # day or month -> scroll offset
        self.hits, self.cells, self.placed, self.pieces = [], {}, [], []
        self.rows, self.groups = [], []
        self.hover = self.hover_note = None
        self.line = None          # comment being typed: [note, index, is new]
        self.k = 1.0              # layout unit (z does the zooming)
        self.z = 1.0              # zoom factor of the whole board
        self.press = self.drag = None
        self.drag_pos = QPointF()
        self.source = None        # while tearing: (source note, row number)
        self.before = None        # for undo: (message, previous notes)
        self.save_failed = False
        self.hwnd = 0
        self.editor = Editor(self)
        self.comment = CommentLine(self)

        self.geo_timer = QTimer(self, singleShot=True, interval=600)
        self.geo_timer.timeout.connect(self.save_geometry)
        self.toast_timer = QTimer(self, singleShot=True, interval=8000)
        self.toast_timer.timeout.connect(self.clear_toast)
        self.flip_timer = QTimer(self, interval=700)   # runs only while dragging
        self.flip_timer.timeout.connect(self.flip_page)
        self.tick = QTimer(self, interval=60_000)
        self.tick.setTimerType(Qt.VeryCoarseTimer)
        self.tick.timeout.connect(self.every_minute)
        self.tick.start()

        for keys, fn in (("Ctrl+Z", self.undo), ("Left", lambda: self.go(-1)),
                         ("Right", lambda: self.go(1))):
            QShortcut(QKeySequence(keys), self, fn)
        self.restore_geometry()
        self.relayout()

    # ---- window
    def restore_geometry(self):
        area = QApplication.primaryScreen().availableGeometry()
        g = self.store.settings.get("geometry")
        if isinstance(g, list) and len(g) == 4:
            r = QRect(*[int(v) for v in g])
            screen = next((s for s in QApplication.screens()
                           if s.availableGeometry().intersects(r.adjusted(60, 10, -60, -60))), None)
            if screen:                  # never larger than the screen it is on
                self.setGeometry(self.fitted(r, screen.availableGeometry()))
                return
        w, h = min(820, area.width() - 40), min(610, area.height() - 60)
        self.setGeometry(area.x() + (area.width() - w) // 2, area.y() + 30, w, h)

    def fitted(self, r, area):
        """The rectangle shrunk and moved so that all of it is on screen."""
        w, h = min(r.width(), area.width()), min(r.height(), area.height())
        return QRect(max(area.left(), min(r.x(), area.right() - w + 1)),
                     max(area.top(), min(r.y(), area.bottom() - h + 1)), w, h)

    def set_size(self, w, h):
        """A ready-made size; fractions are parts of the screen."""
        area = self.screen().availableGeometry()
        w = int(area.width() * w) if w <= 1 else w
        h = int(area.height() * h) if h <= 1 else h
        # keep the edge nearest to the screen border where it is
        x = (self.x() + self.width() - w
             if self.geometry().center().x() > area.center().x() else self.x())
        self.setGeometry(self.fitted(QRect(x, self.y(), w, h), area))

    def set_text_size(self, value):
        self.commit_all()
        self.store.settings["scale"] = value
        self.save()
        self.refresh()

    def zoom_for(self, width, height):
        """A larger board shows more, and its text grows only a little."""
        fit = min(width / 780, height / 480)
        auto = min(1.3, 1 + .3 * (fit - 1)) if fit >= 1 else fit
        chosen = auto * self.store.settings.get("scale", 1.0)
        limit = min(width / 700, height / 420)     # the header must still fit
        return max(.8, min(chosen, limit))

    def save_geometry(self):
        g = self.geometry()
        self.store.settings["geometry"] = [g.x(), g.y(), g.width(), g.height()]
        self.save()

    def save(self):
        self.save_failed = not self.store.save()
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.pin_to_desktop)

    def pin_to_desktop(self):
        """Attach the window to the desktop so Win+D doesn't hide it."""
        if not WINDOWS or self.hwnd:
            return
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        u.FindWindowW.restype = wintypes.HWND
        u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.IsWindow.argtypes = [wintypes.HWND]
        setter = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
        setter.restype = ctypes.c_ssize_t
        setter.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        progman = u.FindWindowW("Progman", None)
        if progman:
            self.hwnd = int(self.winId())
            setter(self.hwnd, -8, progman)      # GWLP_HWNDPARENT

    def every_minute(self):
        if WINDOWS and self.hwnd:
            import ctypes
            if not ctypes.windll.user32.IsWindow(self.hwnd):
                # Explorer restarted and closed the window with it.
                restart()
                return
        now = date.today()
        if now != self.today:
            if self.anchor == self.today:
                self.anchor = now
            self.today = now
            self.refresh()

    def resizeEvent(self, e):
        self.commit_all()
        self.relayout()
        self.geo_timer.start()

    def moveEvent(self, e):
        self.geo_timer.start()

    def changeEvent(self, e):
        if e.type() == QEvent.ActivationChange and not self.isActiveWindow():
            self.editor.sync()
            self.sync_line()
        super().changeEvent(e)

    def closeEvent(self, e):
        e.accept()
        QApplication.quit()

    def shutdown(self):
        self.editor.sync()
        self.sync_line()
        self.save_geometry()

    # ---- navigation
    def fs(self, px):
        """A size that grows with the board."""
        return int(round(px * self.k))

    def commit_all(self):
        self.editor.commit()
        self.commit_line()

    def refresh(self):
        self.relayout()
        self.update()

    def set_view(self, view, anchor=None):
        self.commit_all()
        self.view, self.anchor = view, anchor or self.anchor
        self.scroll.clear()
        self.hover = self.hover_note = None
        self.store.settings["view"] = view
        self.save()
        self.refresh()

    def go(self, step):
        self.commit_all()
        try:
            if self.view == "dates":
                return
            if step == 0:
                self.anchor = self.today
            elif self.view == "day":
                self.anchor += timedelta(days=step)
            elif self.view == "week":
                self.anchor += timedelta(days=7 * step)
            else:
                m = self.anchor.year * 12 + self.anchor.month - 1 + step
                first = date(m // 12, m % 12 + 1, 1)
                same = (first.year, first.month) == (self.today.year, self.today.month)
                self.anchor = self.today if same else first
        except (ValueError, OverflowError):
            return
        self.scroll.clear()
        self.refresh()

    def heading(self):
        a = self.anchor
        if self.view == "dates":
            return "Important days"
        if self.view == "day":
            return f"{DAYS[a.weekday()]}, {a.day} {MONTHS[a.month - 1]} {a.year}"
        if self.view == "month":
            return f"{MONTHS[a.month - 1]} {a.year}"
        if self.view == "done":
            count = len(self.store.finished(month_key(a)))
            return f"{MONTHS[a.month - 1]} {a.year}  ·  {count} done"
        a = monday(a)
        b = a + timedelta(days=6)
        left = str(a.day)
        if a.month != b.month:
            left += " " + MONTHS[a.month - 1]
        if a.year != b.year:
            left += f" {a.year}"
        return f"{left} – {b.day} {MONTHS[b.month - 1]} {b.year}"

    # ---- layout
    def relayout(self):
        self.hits, self.cells, self.placed, self.pieces = [], {}, [], []
        self.rows, self.groups = [], []
        self.pool_key = month_key(self.anchor)
        self.pool = QRectF()
        # Layout is done in unscaled units.
        self.z = self.zoom_for(self.width(), self.height())
        self.banners, self.banner_room, self.agenda = [], {}, []
        W, H = self.width() / self.z, self.height() / self.z
        y, h = 11, 30
        x = W - PAD
        for w, kind, arg in ((38, "menu", None), (6, None, None),
                             (52, "view", "dates"), (56, "view", "done"), (48, "view", "month"),
                             (52, "view", "week"), (42, "view", "day"), (10, None, None),
                             (28, "go", 1), (58, "go", 0), (28, "go", -1)):
            w = w if kind == "menu" else self.fs(w)
            x -= w
            if kind and not (kind == "go" and self.view == "dates"):
                self.hits.append((QRectF(x, y, w, h), kind, arg))
        self.header_right = x
        body = QRectF(PAD, HEADER, W - 2 * PAD, H - HEADER - PAD)
        if self.view == "day":
            self.layout_day(body)
        elif self.view == "done":
            self.layout_done(body)
        elif self.view == "dates":
            self.layout_dates(body)
        elif self.view == "week":
            shelf = self.fs(SHELF)
            self.pool = QRectF(PAD, H - shelf, W - 2 * PAD, shelf - PAD)
            self.layout_week(QRectF(PAD, HEADER, W - 2 * PAD, H - HEADER - shelf - 6))
            self.layout_shelf()
        else:
            side = self.fs(POOL)
            self.pool = QRectF(W - PAD - side, HEADER, side, H - HEADER - PAD)
            self.layout_month(QRectF(PAD, HEADER, W - 2 * PAD - side - 8, H - HEADER - PAD))
            self.layout_corner()
        self.place_comment()

    def title_width(self, inner):
        """Wide notes reserve room for the tick box; narrow ones leave it to the title."""
        return inner - self.fs(14) if inner >= 90 else inner

    def topic_height(self, n):
        return self.fs(15) if n.topic else 0

    def paint_topic(self, p, n, x, y, width):
        """Small topic title on top of a torn piece."""
        f = font(self.fs(11), True)
        s = QFontMetricsF(f).elidedText(n.topic, Qt.ElideRight, width)
        self.text(p, QRectF(x, y, width + 2, self.fs(14)), s, f, INK, alpha=.6)

    def note_height(self, n, width, badge=False):
        inner = width - 18
        extra = self.fs(16) if badge and n.comments else 0
        if n.done and self.view != "done":      # crumpling shrinks it: title only
            count = len(wrap(n.title, font(self.fs(14), True), self.title_width(inner - 6), 2))
            return max(28 + count * self.fs(18), self.fs(52)) + extra
        t = len(wrap(n.title, font(self.fs(14), True), self.title_width(inner), 4)) * self.fs(18)
        b = len(wrap(n.body, font(self.fs(13)), inner, 9)) * self.fs(17) if n.body else 0
        t += self.topic_height(n)
        h = min(max(18 + t + (4 + b if b else 0), min(width * .82, 104 * self.k)), 236 * self.k)
        return h + extra

    def banner(self, event, rect, clip, label=None):
        self.banners.append((event, rect, clip, label or event.title))
        vis = rect.intersected(clip)
        if not vis.isEmpty():
            self.hits.append((vis, "event", event))

    def layout_week(self, grid):
        gap, first = 5, monday(self.anchor)
        cw = (grid.width() - 6 * gap) / 7
        head = self.fs(46)
        for i in range(7):
            d = first + timedelta(days=i)
            cell = QRectF(grid.x() + i * (cw + gap), grid.y(), cw, grid.height())
            self.cells[d] = cell
            self.hits.append((cell, "day", d))
            self.hits.append((QRectF(cell.x(), cell.y(), cw, head - 3), "open", d))
            y, events, f = cell.y() + head, self.store.events_on(d), font(self.fs(12), True)
            for e in events:
                bh = self.fs(22) + self.fs(16) * (len(wrap(e.title, f, cw - 20, 2)) - 1)
                self.banner(e, QRectF(cell.x() + 4, y, cw - 8, bh), cell)
                y += bh + 3
            room = self.banner_room[d] = y - cell.y() - head + (3 if events else 0)
            clip = cell.adjusted(0, head + room, 0, -4)
            notes = self.store.shown(d.isoformat())
            hs = [self.note_height(n, cw - 10, True) for n in notes]
            limit = max(0, sum(hs) + 7 * len(hs) - clip.height())
            off = self.scroll[d] = min(self.scroll.get(d, 0), limit)
            y = clip.y() - off
            for n, nh in zip(notes, hs):
                self.place(n, QRectF(cell.x() + 5, y, cw - 10, nh), clip, "big")
                y += nh + 7

    def strip_heights(self, notes, width, room):
        """Month strips: (number of notes shown, height of each)."""
        one, line = self.fs(STRIP), self.fs(14)
        fit = max(1, int((room + STRIP_GAP) // (one + STRIP_GAP)))
        count = len(notes) if len(notes) <= fit else fit - 1
        heights = [one] * count
        if width >= 84:                       # stay slim on a narrow board
            spare = room - count * (one + STRIP_GAP)
            if count < len(notes):
                spare -= one                  # the "+N more" row
            f = font(self.fs(11), True)
            for i, n in enumerate(notes[:count]):
                if spare >= line and len(wrap(n.title, f, width - 9, 2)) > 1:
                    heights[i] += line
                    spare -= line
        return count, heights

    def layout_month(self, grid):
        first = monday(self.anchor.replace(day=1))
        nxt = (self.anchor.replace(day=28) + timedelta(days=4)).replace(day=1)
        rows = ((nxt - timedelta(days=1)) - first).days // 7 + 1
        gap, top = 4, self.fs(20)
        cw = (grid.width() - 6 * gap) / 7
        head = self.fs(17) + 5
        heights_by_row = self.week_heights(first, rows, cw - 6, head,
                                           grid.height() - top - (rows - 1) * gap)
        for i in range(rows * 7):
            d = first + timedelta(days=i)
            ch = heights_by_row[i // 7]
            cell = QRectF(grid.x() + (i % 7) * (cw + gap),
                          grid.y() + top + sum(heights_by_row[:i // 7]) + (i // 7) * gap, cw, ch)
            self.cells[d] = cell
            self.hits.append((cell, "day", d))
            self.hits.append((QRectF(cell.x(), cell.y(), self.fs(32), head), "open", d))
            notes = self.store.shown(d.isoformat())
            events, y = self.store.events_on(d), cell.y() + head
            for e in events[:2 if len(events) <= 2 else 1]:
                self.banner(e, QRectF(cell.x() + 3, y, cw - 6, self.fs(15)), cell)
                y += self.fs(15) + STRIP_GAP
            if len(events) > 2:
                self.hits.append((QRectF(cell.x() + 3, y, cw - 6, self.fs(15)), "moredays",
                                  (d, len(events) - 1)))
                y += self.fs(15) + STRIP_GAP
            count, heights = self.strip_heights(notes, cw - 6, cell.bottom() - y - 2)
            for n, nh in zip(notes[:count], heights):
                self.place(n, QRectF(cell.x() + 3, y, cw - 6, nh), cell, "strip")
                y += nh + STRIP_GAP
            if count < len(notes):
                self.hits.append((QRectF(cell.x() + 3, y, cw - 6, self.fs(STRIP)), "more",
                                  (d, len(notes) - count)))

    def week_heights(self, first, rows, width, head, total):
        """Heights of the month rows. A busy week grows so titles fit."""
        even = [total / rows] * rows
        if width < 84 and not self.store.events:
            return even
        one, line, f = self.fs(STRIP), self.fs(14), font(self.fs(11), True)
        need = []
        for r in range(rows):
            tallest = 0
            for i in range(7):
                d = first + timedelta(days=r * 7 + i)
                notes = self.store.shown(d.isoformat())
                banners = min(2, len(self.store.events_on(d))) * (self.fs(15) + STRIP_GAP)
                tallest = max(tallest, banners + sum(
                    one + STRIP_GAP + (line if width >= 84 and
                                       len(wrap(n.title, f, width - 9, 2)) > 1 else 0)
                    for n in notes))
            need.append(head + 2 + tallest)
        floor = total / rows * .75                # an empty week shrinks at most this far
        want = [max(0, n - total / rows) for n in need]
        spare = [max(0, total / rows - max(n, floor)) for n in need]
        if not sum(want):
            return even
        share = min(1.0, sum(spare) / sum(want))
        taken = sum(want) * share / (sum(spare) or 1)
        return [total / rows + w * share - s * taken for w, s in zip(want, spare)]

    def layout_shelf(self):
        """Week view: this month's to-dos in a row at the bottom."""
        r = self.pool
        self.hits.append((r, "pool", None))
        clip = r.adjusted(self.fs(136), 6, -6, -6)
        notes = self.store.shown(self.pool_key)
        w = max(self.fs(136), min(self.fs(210), clip.width() / max(1, len(notes)) - 6))
        limit = max(0, len(notes) * (w + 6) - clip.width())
        off = self.scroll[None] = min(self.scroll.get(None, 0), limit)
        for i, n in enumerate(notes):
            self.place(n, QRectF(clip.x() + i * (w + 6) - off, clip.y(), w, clip.height()),
                       clip, "card")

    def layout_corner(self):
        """Month view: large notes at the side whose rows can be torn off."""
        r = self.pool
        self.hits.append((r, "pool", None))
        clip = r.adjusted(7, self.fs(54), -7, -6)
        sheets, w = [], clip.width()
        box = self.fs(14)
        for n in self.store.shown(self.pool_key):
            if n.done:                      # rows can't be torn from crumpled paper
                sheets.append((n, self.note_height(n, w), []))
                continue
            h = 20 + self.topic_height(n) + self.fs(18) * len(wrap(n.title, font(self.fs(14), True), w - 18 - box, 3))
            rows = []
            for i, line in enumerate(n.text.split("\n")):
                if i and line.strip():
                    rh = 10 + self.fs(17) * len(
                        wrap(line.strip(), font(self.fs(13)), w - 24 - box, 3))
                    rows.append((i, h, rh))
                    h += rh
            sheets.append((n, max(h, self.fs(62)), rows))
        limit = max(0, sum(h + 9 for _, h, _ in sheets) - clip.height())
        off = self.scroll[None] = min(self.scroll.get(None, 0), limit)
        y = clip.y() - off
        for n, h, rows in sheets:
            self.place(n, QRectF(clip.x(), y, w, h), clip, "big" if n.done else "sheet")
            for i, dy, rh in rows:
                rect = QRectF(clip.x(), y + dy, w, rh)
                self.pieces.append((n, i, rect))
                vis = rect.intersected(clip)
                if not vis.isEmpty():
                    self.hits.append((vis, "piece", (n, i)))
                    hot = self.row_box(rect).adjusted(-4, -4, 4, 4).intersected(clip)
                    if not hot.isEmpty():
                        self.hits.append((hot, "rowtick", (n, i)))
            y += h + 9

    def row_box(self, rect):
        s = self.fs(14)
        return QRectF(rect.x() + 7, rect.y() + 5 + (self.fs(17) - s) / 2, s, s)

    def layout_day(self, paper):
        """Day page: notes on the left, ruled comment lines beside them."""
        self.paper = paper
        self.hits.append((paper, "paper", self.anchor))
        x, y, bh, f = paper.x() + 18, paper.y() + 10, self.fs(26), font(self.fs(12), True)
        events = self.store.events_on(self.anchor)
        for e in events:                          # important days on top of the page
            label = f"{self.store.category(e).name}  ·  {e.title}"
            w = min(QFontMetricsF(f).horizontalAdvance(label) + 26, paper.width() - 36)
            if x + w > paper.right() - 18 and x > paper.x() + 18:
                x, y = paper.x() + 18, y + bh + 6
            self.banner(e, QRectF(x, y, w, bh), paper, label)
            x += w + 8
        top = y + bh + 4 - paper.y() if events else 6
        clip = self.body_clip = paper.adjusted(2, top, -2, -6)
        nw = max(170 * self.k, min(paper.width() * .27, 270 * self.k))
        lx = paper.x() + 18 + nw + 22
        lw = paper.right() - 18 - lx
        lh, f = self.fs(26), font(self.fs(14))
        blocks = []
        for n in self.store.shown(self.anchor.isoformat()):
            items = [(i, c, False) for i, c in enumerate(n.comments)]
            if self.line and self.line[0] is n and self.line[2]:
                items.insert(self.line[1], (self.line[1], "", True))
            rows = [(i, new, wrap(c, f, lw - 12, 30) or [""]) for i, c, new in items]
            nh = self.note_height(n, nw)
            used = sum(len(t) for _, _, t in rows) * lh
            blank = True
            while blank or used + lh <= nh:
                rows.append((None, True, [""]))
                used += lh
                blank = False
            blocks.append((n, nh, rows, max(nh, used)))
        total = sum(b[3] + 20 for b in blocks) + 60
        limit = max(0, total - clip.height())
        off = self.scroll["day"] = min(self.scroll.get("day", 0), limit)
        y = clip.y() + 12 - off
        for n, nh, rows, height in blocks:
            self.place(n, QRectF(paper.x() + 18, y, nw, nh), clip, "big")
            ly = y
            for i, new, lines in rows:
                rect = QRectF(lx, ly, lw, lh * len(lines))
                blank = i is None
                index = len(n.comments) if blank else i
                self.rows.append((n, index, new, blank, rect, lines))
                vis = rect.intersected(clip)
                if not vis.isEmpty():
                    self.hits.append((vis, "line", (n, index, new)))
                ly += rect.height()
            y += height + 20

    def layout_done(self, body):
        """Done: grouped by day, newest first."""
        clip = self.body_clip = body
        days = {}
        for n in self.store.finished(month_key(self.anchor)):
            days.setdefault(n.done_date, []).append(n)
        left, gap = self.fs(158), 10
        avail = body.width() - left - 8
        cols = max(1, int((avail + gap) // (self.fs(178) + gap)))
        cw = min((avail - (cols - 1) * gap) / cols, self.fs(240))
        f = font(self.fs(12))
        groups = []
        for d in sorted(days, reverse=True):
            notes = sorted(days[d], key=lambda n: n.done_at)
            cards = []
            for n in notes:
                lines = [wrap(c, f, cw - 16, 4) for c in n.comments]
                extra = (sum(len(t) for t in lines) * self.fs(17) + 8) if lines else 0
                cards.append((n, self.note_height(n, cw), lines, extra))
            rows = [cards[i:i + cols] for i in range(0, len(cards), cols)]
            hs = [max(c[1] + c[3] for c in row) for row in rows]
            groups.append((d, rows, hs, max(sum(hs) + gap * (len(hs) - 1), self.fs(48))))
        total = sum(g[3] + 24 for g in groups)
        limit = max(0, total - clip.height())
        off = self.scroll["done"] = min(self.scroll.get("done", 0), limit)
        y = clip.y() + 8 - off
        for d, rows, hs, height in groups:
            self.groups.append((d, QRectF(body.x(), y, body.width(), height),
                                sum(len(r) for r in rows)))
            ry = y
            for row, rh in zip(rows, hs):
                for c, (n, nh, lines, extra) in enumerate(row):
                    r = QRectF(body.x() + left + c * (cw + gap), ry, cw, nh)
                    self.place(n, r, clip, "big")
                    if lines:
                        self.rows.append((n, None, False, False,
                                          QRectF(r.x(), r.bottom() + 6, cw, extra - 8), lines))
                ry += rh + gap
            y += height + 24

    def layout_dates(self, body):
        """Category filters on top, then everything ahead in date order."""
        f, h = font(self.fs(12), True), self.fs(28)
        x, y = body.x(), body.y()
        chips = [("filter", c, c.name) for c in self.store.categories]
        chips += [("newdate", None, "+ Add date"), ("cats", None, "Edit categories")]
        self.chips = []
        for kind, arg, label in chips:
            w = QFontMetricsF(f).horizontalAdvance(label) + (36 if kind == "filter" else 24)
            if x + w > body.right() and x > body.x():
                x, y = body.x(), y + h + 6
            rect = QRectF(x, y, w, h)
            self.chips.append((kind, arg, label, rect))
            self.hits.append((rect, kind, arg))
            x += w + 6
        clip = self.body_clip = body.adjusted(0, y + h + 10 - body.y(), 0, 0)
        rows, total, month = [], 0, None
        for first, e in self.store.upcoming(self.today):
            key = (first.year, first.month)
            if key != month:
                month = key
                rows.append((total, self.fs(30), first, None))
                total += self.fs(30)
            rows.append((total, self.fs(44), first, e))
            total += self.fs(44) + 5
        limit = max(0, total - clip.height())
        off = self.scroll["dates"] = min(self.scroll.get("dates", 0), limit)
        for dy, rh, first, e in rows:
            rect = QRectF(body.x(), clip.y() + dy - off, min(body.width(), self.fs(860)), rh)
            self.agenda.append((rect, first, e))
            vis = rect.intersected(clip)
            if e and not vis.isEmpty():
                self.hits.append((vis, "event", e))

    def paint_dates(self, p):
        for kind, arg, label, r in self.chips:
            over = self.hover == (kind, arg)
            p.setPen(Qt.NoPen)
            if kind == "filter":
                p.setBrush(QColor(255, 255, 255, 60 if over else 16 if arg.hidden else 34))
                p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
                dot = QRectF(r.x() + 10, r.center().y() - 5, 10, 10)
                p.setPen(QPen(QColor(arg.color), 2))
                p.setBrush(Qt.NoBrush if arg.hidden else QColor(arg.color))
                p.drawEllipse(dot)
                self.text(p, r.adjusted(26, 0, -6, 0), label, font(self.fs(12), True), CHALK,
                          alpha=.45 if arg.hidden else 1.0)
            else:
                p.setBrush(QColor(CHALK) if kind == "newdate" else QColor(255, 255, 255, 60 if over else 30))
                p.drawRoundedRect(r, 6, 6)
                self.text(p, r, label, font(self.fs(12), True),
                          BOARD_BG if kind == "newdate" else CHALK, Qt.AlignCenter)
        if not self.agenda:
            self.text(p, self.body_clip,
                      "Nothing ahead. Add a birthday, a holiday or any day that matters.",
                      font(self.fs(14)), CHALK, Qt.AlignCenter, .8)
            return
        p.save()
        p.setClipRect(self.body_clip)
        for r, first, e in self.agenda:
            if not e:
                self.text(p, r.adjusted(4, 6, 0, 0), f"{MONTHS[first.month - 1]} {first.year}",
                          font(self.fs(13), True), "#FFE066")
                continue
            c, left = self.store.category(e), (first - self.today).days
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 58 if self.hover == ("event", e) else
                              40 if left <= 0 else 22))
            p.drawRoundedRect(r, 7, 7)
            p.setBrush(QColor(c.color))
            p.drawRoundedRect(QRectF(r.x() + 6, r.y() + 6, 5, r.height() - 12), 2.5, 2.5)
            self.text(p, QRectF(r.x() + 20, r.y(), self.fs(36), r.height()), str(first.day),
                      font(self.fs(20), True), CHALK, Qt.AlignCenter)
            self.text(p, QRectF(r.x() + 24 + self.fs(36), r.y(), self.fs(40), r.height()),
                      DAYS_SHORT[first.weekday()], font(self.fs(12)), CHALK, alpha=.8)
            tx = r.x() + 30 + self.fs(76)
            tw = r.right() - tx - self.fs(110)
            tf = font(self.fs(14), True)
            self.text(p, QRectF(tx, r.y() + 4, tw, self.fs(20)),
                      QFontMetricsF(tf).elidedText(e.title, Qt.ElideRight, tw), tf, CHALK)
            extra = f"  ·  {e.days} days" if e.days > 1 else ""
            self.text(p, QRectF(tx, r.y() + self.fs(23), tw, self.fs(17)),
                      c.name + extra + ("  ·  every year" if e.yearly else ""),
                      font(self.fs(12)), CHALK, alpha=.75)
            when = ("Today" if left <= 0 else "Tomorrow" if left == 1 else f"in {left} days")
            self.text(p, QRectF(r.right() - self.fs(104), r.y(), self.fs(92), r.height()), when,
                      font(self.fs(13), left <= 7), "#FFE066" if left <= 7 else CHALK,
                      Qt.AlignVCenter | Qt.AlignRight)
        p.restore()

    def paint_banners(self, p):
        for e, rect, clip, label in self.banners:
            c = self.store.category(e)
            p.save()
            p.setClipRect(clip)
            over = self.hover == ("event", e)
            p.setPen(QPen(QColor("#FFFFFF"), 1.2) if over else Qt.NoPen)
            p.setBrush(QColor(c.color))
            p.drawRoundedRect(rect, 4, 4)
            small = rect.height() < self.fs(18)
            f = font(self.fs(10.5 if small else 12), True)
            lines = wrap(label, f, rect.width() - 12, 1 if small or self.view == "day" else 2)
            lh = rect.height() if len(lines) == 1 else self.fs(16)
            top = rect.y() + (rect.height() - lh * len(lines)) / 2
            for i, line in enumerate(lines):
                self.text(p, QRectF(rect.x() + 6, top + i * lh, rect.width() - 8, lh), line,
                          f, on_color(c.color))
            p.restore()

    def tick_box(self, r, style):
        if style == "strip":
            s = min(self.fs(STRIP) - 3, r.height() - 3)
            return QRectF(r.right() - s - 2, r.y() + (self.fs(STRIP) - s) / 2, s, s)
        s = self.fs(16)
        return QRectF(r.right() - s - 4, r.y() + 9, s, s)

    def place(self, note, rect, clip, style):
        vis = rect.intersected(clip)
        self.placed.append((note, rect, clip, style))
        if not vis.isEmpty():
            self.hits.append((vis, "note", note))
            hot = self.tick_box(rect, style).adjusted(-3, -3, 3, 3).intersected(vis)
            if not hot.isEmpty():
                self.hits.append((hot, "tick", note))

    def hit(self, pos):
        for rect, kind, arg in reversed(self.hits):
            if rect.contains(pos):
                return rect, kind, arg
        return None, None, None

    # ---- painting
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bg = QColor(BOARD_BG)
        bg.setAlphaF(self.store.settings.get("opacity", 92) / 100)
        p.setPen(QPen(QColor(255, 255, 255, 38), 1))
        p.setBrush(bg)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 10, 10)
        p.scale(self.z, self.z)
        self.paint_header(p)
        target = self.drop_target()[0] if self.drag else ()
        if self.view == "day":
            self.paint_page(p)
        elif self.view == "done":
            self.paint_done(p)
        elif self.view == "dates":
            self.paint_dates(p)
        else:
            for d, cell in self.cells.items():
                self.paint_day(p, d, cell, bool(target) and target[0] == d.isoformat())
            self.paint_pool(p, bool(target) and target[0] == self.pool_key)
        self.paint_banners(p)
        for note, rect, clip, style in self.placed:
            if note is not self.drag:
                p.save()
                p.setClipRect(clip)
                past = (self.view != "done" and len(note.day) > 7
                        and note.day < self.today.isoformat())
                if past and note is not self.hover_note:
                    p.setOpacity(.62)
                self.paint_note(p, note, rect, style)
                p.setOpacity(1)
                if not self.drag and (note is self.hover_note or self.view == "done"):
                    box = self.tick_box(rect, style)
                    over = self.hover == ("tick", note)
                    draw_box(p, box, note.done, over)
                p.restore()
        if self.view in ("week", "month") and not any(
                len(n.day) > 7
                and date.fromisoformat(n.day) in self.cells for n in self.store.notes):
            self.paint_hint(p, "Click a day to add a note.")
        for rect, kind, arg in self.hits:
            if kind == "moredays":
                self.text(p, rect.adjusted(4, 0, 0, 0), f"+{arg[1]} days",
                          font(self.fs(11), True), "#FFE066")
            if kind == "more":
                self.text(p, rect.adjusted(4, 0, 0, 0), f"+{arg[1]} more",
                          font(self.fs(11), True), CHALK)
        if self.drag:
            line = self.drop_target()[1]
            if line:
                p.setPen(QPen(QColor(CHALK), 2))
                p.drawLine(*line)
            size = QRectF(0, 0, 150, 40) if self.source else QRectF(0, 0, 136, 60)
            size.moveTopLeft(self.drag_pos - QPointF(20, 12))
            p.setOpacity(.93)
            self.paint_note(p, self.drag, size, "card")

    def text(self, p, rect, s, f, color, align=Qt.AlignVCenter | Qt.AlignLeft, alpha=1.0):
        c = QColor(color)
        c.setAlphaF(alpha)
        p.setPen(c)
        p.setFont(f)
        p.drawText(rect, align | Qt.TextSingleLine, s)

    def paint_header(self, p):
        r = QRectF(PAD + 4, 12, self.header_right - PAD - 12, 28)
        if self.before or self.save_failed:
            f = font(self.fs(14), True)
            s = ("Could not save! The disk may be full." if self.save_failed
                 else self.before[0] + "  Undo")
            self.text(p, r, s, f, "#FFE066")
        else:
            size = self.fs(20)
            while size > 14 and QFontMetricsF(font(size, True)).horizontalAdvance(
                    self.heading()) > r.width():
                size -= 1
            f = font(size, True)
            self.text(p, r, QFontMetricsF(f).elidedText(self.heading(), Qt.ElideRight, r.width()),
                      f, CHALK)
        labels = {("go", -1): "‹", ("go", 1): "›", ("go", 0): "Today",
                  ("view", "day"): "Day", ("view", "week"): "Week", ("view", "month"): "Month",
                  ("view", "done"): "Done", ("view", "dates"): "Dates"}
        for rect, kind, arg in self.hits:
            if kind not in ("go", "view", "menu"):
                continue
            box = rect.adjusted(1, 0, -1, 0)
            if kind == "menu":
                p.setPen(QPen(QColor(255, 255, 255, 120), 1))
                p.setBrush(QColor(255, 255, 255, 80 if self.hover == (kind, arg) else 42))
                p.drawRoundedRect(box, 6, 6)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#FFFFFF"))
                for dx in (-8, 0, 8):
                    p.drawEllipse(box.center() + QPointF(dx, 0), 2.6, 2.6)
                continue
            on = kind == "view" and arg == self.view
            if on or self.hover == (kind, arg):
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(CHALK) if on else QColor(255, 255, 255, 34))
                p.drawRoundedRect(box, 5, 5)
            big = labels[kind, arg] in "‹›"
            self.text(p, box, labels[kind, arg], font(self.fs(19 if big else 13), on),
                      BOARD_BG if on else CHALK, Qt.AlignCenter)

    def paint_hint(self, p, sentence):
        """A single sentence in the middle of an empty page."""
        f = font(self.fs(14))
        fm = QFontMetricsF(f)
        grid = QRectF(PAD, HEADER, self.width() / self.z - 2 * PAD,
                      self.height() / self.z - HEADER - PAD)
        if self.view == "week":
            grid.setBottom(self.pool.top())
        elif self.view == "month":
            grid.setRight(self.pool.left())
        box = QRectF(0, 0, min(fm.horizontalAdvance(sentence) + 28, grid.width()), self.fs(34))
        box.moveCenter(grid.center())
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(BOARD_BG).darker(130))
        p.drawRoundedRect(box, 8, 8)
        self.text(p, box, sentence, f, CHALK, Qt.AlignCenter)

    def paint_page(self, p):
        """Paper and comment lines of the day page."""
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(PAPER))
        p.drawRoundedRect(self.paper, 6, 6)
        p.save()
        p.setClipRect(self.body_clip)
        lh, f = self.fs(26), font(self.fs(14))
        for n, index, new, blank, rect, lines in self.rows:
            editing = (self.line and self.line[0] is n and self.line[1] == index
                       and self.line[2] == new and not blank)
            if self.hover == ("line", (n, index, new)) and blank and not self.drag:
                p.fillRect(rect, QColor("#FFF3B0"))
                if not n.comments:
                    self.text(p, rect.adjusted(4, 0, 0, 0), "Write a comment…", f, INK, alpha=.55)
            for k, line in enumerate(lines):
                y = rect.y() + k * lh
                p.setPen(QPen(QColor("#A9C4D6"), 1))
                p.drawLine(QPointF(rect.x(), y + lh - 1), QPointF(rect.right(), y + lh - 1))
                if not editing and line:
                    self.text(p, QRectF(rect.x() + 4, y, rect.width() - 6, lh), line, f, INK)
        p.restore()
        if not self.placed:
            f = font(self.fs(15))
            self.text(p, self.paper,
                      "A blank page: click the paper to add a sticky note.",
                      f, INK, Qt.AlignCenter, .7)

    def paint_done(self, p):
        if not self.groups:
            self.paint_hint(p, "Tick a note's box and finished work shows up here.")
            return
        p.save()
        p.setClipRect(self.body_clip)
        for d, r, count in self.groups:
            self.text(p, QRectF(r.x() + 4, r.y(), self.fs(152), self.fs(20)),
                      f"{DAYS_SHORT[d.weekday()]}, {d.day} {MONTHS[d.month - 1]}",
                      font(self.fs(13), True), CHALK)
            self.text(p, QRectF(r.x() + 4, r.y() + self.fs(22), self.fs(152), self.fs(18)),
                      f"{count} done", font(self.fs(12)), CHALK, alpha=.8)
            p.setPen(QPen(QColor(255, 255, 255, 45), 1))
            p.drawLine(QPointF(r.x(), r.bottom() + 12), QPointF(r.right(), r.bottom() + 12))
        lh, f = self.fs(17), font(self.fs(12))
        for _, _, _, _, rect, comments in self.rows:
            y = rect.y()
            for comment in comments:
                for k, line in enumerate(comment):
                    mark = "• " if k == 0 else "   "
                    self.text(p, QRectF(rect.x() + 2, y, rect.width(), lh), mark + line,
                              f, CHALK, alpha=.92)
                    y += lh
        p.restore()

    def paint_day(self, p, d, cell, target):
        month = self.view == "month"
        other = month and d.month != self.anchor.month
        today, weekend = d == self.today, d.weekday() > 4
        past = d < self.today
        a = 9 if other else 15 if weekend else 25
        if past:
            a = min(a, 12)
        if today:
            a = 55
        if self.hover in (("day", d), ("open", d)):
            a += 12
        if target:
            a = 85
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, a))
        p.drawRoundedRect(cell, 5, 5)
        events = self.store.events_on(d)
        if events:                       # the whole day takes a hint of the colour
            tint = QColor(self.store.category(events[0]).color)
            tint.setAlpha(40 if other or past else 80)
            p.setBrush(tint)
            p.drawRoundedRect(cell, 5, 5)
        ink = .45 if other else .6 if past else 1.0
        if month:
            if cell.y() < HEADER + self.fs(20) + 1:
                self.text(p, QRectF(cell.x(), HEADER - 2, cell.width(), self.fs(20)),
                          DAYS_SHORT[d.weekday()], font(self.fs(12)), CHALK,
                          Qt.AlignCenter, .8)
            num = QRectF(cell.x() + 4, cell.y() + 3, self.fs(24), self.fs(17))
            nf = font(self.fs(12), True)
        else:
            f = font(self.fs(13), today)
            left = self.fs(40)
            fm = QFontMetricsF(font(self.fs(13), True))
            wide = max(fm.horizontalAdvance(g) for g in DAYS) <= cell.width() - left - 3
            name = (DAYS if wide else DAYS_SHORT)[d.weekday()]
            self.text(p, QRectF(cell.x() + left, cell.y() + 8, cell.width() - left - 2,
                                self.fs(28)), name, f, CHALK, alpha=min(ink, .95))
            num = QRectF(cell.x() + 6, cell.y() + 9, self.fs(30), self.fs(26))
            nf = font(self.fs(19), True)
        if today or self.hover == ("open", d):
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#FFE066") if today else QColor(255, 255, 255, 60))
            p.drawRoundedRect(num, 4, 4)
        self.text(p, num, str(d.day), nf, INK if today else CHALK, Qt.AlignCenter, ink)
        if self.hover == ("day", d) and not self.drag:
            plus = (QRectF(cell.right() - 20, cell.y() + 2, 17, self.fs(18)) if month else
                    QRectF(cell.x(), cell.bottom() - 28, cell.width(), 24))
            if month or not (self.store.shown(d.isoformat()) or events):
                self.text(p, plus, "+" if month else "+ Add note",
                          font(self.fs(16 if month else 13)), CHALK, Qt.AlignCenter, .9)

    def paint_pool(self, p, target):
        a = 85 if target else 34 if self.hover == ("pool", None) else 18
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, a))
        p.drawRoundedRect(self.pool, 5, 5)
        r, empty = self.pool, not self.store.shown(self.pool_key)
        now = self.pool_key == month_key(self.today)
        month = "This month" if now else MONTHS[self.anchor.month - 1]
        if self.view == "week":
            w = self.fs(124)
            bold = font(self.fs(13), True)
            for i, s in enumerate((month, "to-do")):
                self.text(p, QRectF(r.x() + 10, r.y() + 9 + i * self.fs(17), w, self.fs(18)),
                          s, bold, CHALK)
            self.text(p, QRectF(r.x() + 10, r.y() + 11 + self.fs(34), w, self.fs(18)),
                      "+ Add note", font(self.fs(12)), CHALK, alpha=.8)
            if empty:
                self.text(p, r.adjusted(self.fs(140), 0, -8, 0),
                          "Write here, then drag it to any day.", font(self.fs(13)),
                          CHALK, alpha=.8)
            return
        title = month + " to-do"
        size = self.fs(14)
        while size > 11 and QFontMetricsF(font(size, True)).horizontalAdvance(title) > r.width() - 16:
            size -= 1
        self.text(p, QRectF(r.x() + 9, r.y() + 8, r.width() - 12, self.fs(20)), title,
                  font(size, True), CHALK)
        self.text(p, QRectF(r.x() + 9, r.y() + 8 + self.fs(20), r.width() - 14, self.fs(18)),
                  "+ Add note", font(self.fs(12)), CHALK, alpha=.8)
        if empty:
            p.setFont(font(self.fs(13)))
            p.setPen(QColor(CHALK))
            p.drawText(r.adjusted(9, self.fs(60), -9, -8), Qt.TextWordWrap | Qt.AlignTop,
                       "Add a note, one task per line; then drag a line "
                       "to any day.")

    @staticmethod
    def torn_path(r, bottom=True):
        """Paper shape torn at the top (and optionally the bottom)."""
        path, step, k = QPainterPath(QPointF(r.x(), r.y() + 2)), 6, 0
        x = r.x()
        while x < r.right():
            x = min(x + step, r.right())
            k += 1
            path.lineTo(x, r.y() + (-2, 2, 0, 3)[k % 4])
        if bottom:
            while x > r.x():
                path.lineTo(x, r.bottom() + (0, -3, 1, -2)[k % 4])
                x -= step
                k += 1
        else:
            path.lineTo(r.right(), r.bottom())
        path.lineTo(r.x(), r.bottom())
        path.closeSubpath()
        return path

    def paint_sheet(self, p, n, r, col):
        box, th, rh = self.fs(14), self.fs(18), self.fs(17)
        tf = font(self.fs(14), True)
        p.setPen(QColor(INK))
        p.setFont(tf)
        y = r.y() + 11
        if n.topic:
            self.paint_topic(p, n, r.x() + 9, y - 2, r.width() - 18 - box)
            y += self.topic_height(n)
            p.setPen(QColor(INK))
            p.setFont(tf)
        for line in wrap(n.title, tf, r.width() - 18 - box, 3):
            p.drawText(QRectF(r.x() + 9, y, r.width() - 16, th),
                       Qt.AlignVCenter | Qt.TextSingleLine, line)
            y += th
        rows = n.text.split("\n")
        for m, i, rect in self.pieces:
            if m is not n:
                continue
            if self.source == (n, i):            # leave the torn spot empty
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(BOARD_BG))
                p.drawPath(self.torn_path(rect))
                continue
            if self.hover in (("piece", (n, i)), ("rowtick", (n, i))):
                p.fillRect(rect, QColor(255, 255, 255, 95))
            p.setPen(QPen(QColor(0, 0, 0, 105), 1, Qt.DashLine))
            p.drawLine(rect.topLeft(), rect.topRight())
            draw_box(p, self.row_box(rect), False, self.hover == ("rowtick", (n, i)))
            p.setPen(QColor(INK))
            f = font(self.fs(13))
            p.setFont(f)
            x = r.x() + 13 + box
            for k, line in enumerate(wrap(rows[i].strip(), f, r.width() - 24 - box, 3)):
                p.drawText(QRectF(x, rect.y() + 5 + rh * k, r.right() - x - 3, rh),
                           Qt.AlignVCenter | Qt.TextSingleLine, line)

    def paint_note(self, p, n, r, style):
        col = QColor(COLORS[n.color][1])
        if n.done and self.view != "done":
            self.paint_crumpled(p, n, r, style)
            return
        p.setPen(Qt.NoPen)
        if style == "strip":
            p.setBrush(col)
            p.drawRect(r)
            f = font(self.fs(11), True)
            one = self.fs(STRIP)
            width = r.width() - 9
            if n is self.hover_note and not self.drag:      # make room for the tick box
                width -= self.fs(13)
            if r.height() > one:
                line = self.fs(14)
                for k, s in enumerate(wrap(n.title, f, width, 2)):
                    self.text(p, QRectF(r.x() + 5, r.y() + (one - line) / 2 + k * line,
                                        r.width() - 8, line), s, f, INK)
            else:
                s = QFontMetricsF(f).elidedText(n.title, Qt.ElideRight, width)
                self.text(p, r.adjusted(5, 0, -4, 0), s, f, INK)
            return
        paper = QLinearGradient(r.topLeft(), r.bottomRight())   # light from the top left
        paper.setColorAt(0, col.lighter(108))
        paper.setColorAt(1, col.darker(105))
        if n.torn:
            shape = self.torn_path(r, bottom=n is self.drag)
            p.setBrush(QColor(0, 0, 0, 55))
            p.drawPath(shape.translated(1.5, 2.5))
            p.setBrush(paper)
            p.drawPath(shape)
        else:
            for d, a in ((5, 14), (3.5, 22), (2, 34)):       # soft shadow
                p.setBrush(QColor(0, 0, 0, a))
                p.drawRoundedRect(r.adjusted(d * .4, d * .8, d * .4, d), 2, 2)
            p.setBrush(paper)
            p.drawRect(r)
            p.setBrush(QColor(0, 0, 0, 16))      # sticky strip
            p.drawRect(QRectF(r.x(), r.y(), r.width(), 6))
        if style == "sheet":
            self.paint_sheet(p, n, r, col)
            return
        p.setPen(QColor(INK))
        x, y, w = r.x() + 9, r.y() + 11, r.width() - 18
        room = r.bottom() - 4
        big = style == "big"
        badge = big and self.view == "week" and n.comments and n is not self.drag
        if badge:
            room -= self.fs(16)
        if n.topic:
            self.paint_topic(p, n, x, y - 2, self.title_width(w))
            y += self.topic_height(n)
        tf, th = font(self.fs(14 if big else 13), True), self.fs(18 if big else 17)
        bf, bh = font(self.fs(13 if big else 12)), self.fs(17 if big else 15)
        most = 4 if big else 1 if n.body else 2
        lines = [(s, tf, th) for s in wrap(n.title, tf, self.title_width(w), most)]
        used = len(lines) * th
        if n.body:
            fit = int((room - y - used - (4 if big else 1)) // bh)
            lines += [(s, bf, bh) for s in wrap(n.body, bf, w, fit)]
        first_body = True
        for s, f, lh in lines:
            if f is bf and first_body:
                y += 4 if big else 1
                first_body = False
            p.setFont(f)
            p.drawText(QRectF(x, y, w + 2, lh), Qt.AlignVCenter | Qt.TextSingleLine, s)
            y += lh
        if badge:
            self.paint_badge(p, r, len(n.comments))

    def paint_crumpled(self, p, n, r, style):
        """Finished work: crumpled and flattened paper, title scribbled out."""
        rnd = random.Random(n.id)      # same creases on every repaint
        strip = style == "strip"
        col = QColor(COLORS[n.color][1]).darker(108)
        p.save()
        if not strip:                  # sit slightly askew
            c = r.center()
            p.translate(c)
            p.rotate(rnd.choice((-1, 1)) * rnd.uniform(.8, 1.8))
            p.translate(-c)
            r = r.adjusted(2, 2, -2, -3)

        jitter, step = (1.6, 10) if strip else (4.5, 15)
        corners = (r.topLeft(), r.topRight(), r.bottomRight(), r.bottomLeft())
        inward = (QPointF(0, 1), QPointF(-1, 0), QPointF(0, -1), QPointF(1, 0))
        edge = []
        for side in range(4):
            a, b = corners[side], corners[(side + 1) % 4]
            count = max(2, int((abs(b.x() - a.x()) + abs(b.y() - a.y())) // step))
            for i in range(count):
                d = rnd.uniform(0, jitter) if i else rnd.uniform(jitter * .6, jitter * 1.6)
                edge.append(a + (b - a) * (i / count) + inward[side] * d)

        def polygon(points):
            path = QPainterPath(points[0])
            for q in points[1:]:
                path.lineTo(q)
            path.closeSubpath()
            return path

        shape = polygon(edge)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 60))
        p.drawPath(shape.translated(1, 2) if strip else shape.translated(2, 3.5))
        p.setBrush(col)
        p.drawPath(shape)

        # creases: each face of an irregular mesh catches the light differently
        p.save()
        p.setClipPath(shape, Qt.IntersectClip)
        cols = max(2, int(r.width() // (22 if strip else 34)))
        rows = 1 if strip else max(2, int(r.height() // 26))
        cw, ch = r.width() / cols, r.height() / rows

        def node(i, j):
            dx = rnd.uniform(-.38, .38) * cw if 0 < i < cols else (i and 1 or -1) * 6
            dy = rnd.uniform(-.38, .38) * ch if 0 < j < rows else (j and 1 or -1) * 6
            return QPointF(r.x() + i * cw + dx, r.y() + j * ch + dy)

        nodes = [[node(i, j) for i in range(cols + 1)] for j in range(rows + 1)]
        for j in range(rows):
            for i in range(cols):
                a, b = nodes[j][i], nodes[j][i + 1]
                c, d = nodes[j + 1][i + 1], nodes[j + 1][i]
                for tri in (((a, b, c), (a, c, d)) if rnd.random() < .5
                            else ((a, b, d), (b, c, d))):
                    tone = (QColor(255, 255, 255, rnd.randint(25, 85)) if rnd.random() < .5
                            else QColor(80, 55, 10, rnd.randint(12, 38)))
                    fade = QColor(tone)
                    fade.setAlpha(0)
                    shade = QLinearGradient(tri[0], (tri[1] + tri[2]) / 2)
                    shade.setColorAt(0, tone)
                    shade.setColorAt(1, fade)
                    p.setPen(Qt.NoPen)
                    p.setBrush(shade)
                    p.drawPath(polygon(list(tri)))
                    if rnd.random() < .4:                # sharp fold line
                        p.setPen(QPen(QColor(0, 0, 0, 30), .8))
                        p.drawLine(tri[0], tri[1])
                        p.setPen(QPen(QColor(255, 255, 255, 120), .8))
                        p.drawLine(tri[0] + QPointF(1, 1), tri[1] + QPointF(1, 1))
        p.restore()

        # title
        one, lh = self.fs(STRIP), self.fs(14 if strip else 18)
        f = font(self.fs(11 if strip else 14 if style == "big" else 13), True)
        badge = style == "big" and self.view == "week" and n.comments and n is not self.drag
        if strip:
            width = r.width() - 9
            if n is self.hover_note and not self.drag:
                width -= self.fs(13)
            if r.height() > one:
                lines = wrap(n.title, f, width, 2)
            else:
                lines = [QFontMetricsF(f).elidedText(n.title, Qt.ElideRight, width)]
            x, y = r.x() + 5, r.y() + (one - lh) / 2
        else:
            width = self.title_width(r.width() - 20)
            lines = wrap(n.title, f, width, 2)
            room = r.height() - (self.fs(16) if badge else 0)
            x, y = r.x() + 10, r.y() + max(3, (room - len(lines) * lh) / 2)
        fm = QFontMetricsF(f)
        for k, s in enumerate(lines):
            self.text(p, QRectF(x, y + k * lh, width + 3, lh), s, f, INK, alpha=.68)

        # pen strokes: two passes over each line, as if by hand
        ink = QColor(PEN)
        p.setBrush(Qt.NoBrush)
        for k, s in enumerate(lines):
            end = min(fm.horizontalAdvance(s), width)
            if not end:
                continue
            mid = y + k * lh + lh * .56
            wobble = 1.0 if strip else 2.2
            for alpha, thick in ((.92, 1.3 if strip else 1.9), (.6, 1.0 if strip else 1.3)):
                ink.setAlphaF(alpha)
                p.setPen(QPen(ink, thick, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                left, right = x - rnd.uniform(1, 4), x + end + rnd.uniform(1, 5)
                stroke = QPainterPath(QPointF(left, mid + rnd.uniform(-wobble, wobble)))
                for part in (1, 2):
                    a = left + (right - left) * (part - 1) / 2
                    b = left + (right - left) * part / 2
                    stroke.quadTo(QPointF((a + b) / 2, mid + rnd.uniform(-wobble, wobble) * 1.6),
                                  QPointF(b, mid + rnd.uniform(-wobble, wobble)))
                p.drawPath(stroke)
        if badge:
            self.paint_badge(p, r, len(n.comments))
        p.restore()

    def paint_badge(self, p, r, count):
        """Comment count: a small speech bubble."""
        f = font(self.fs(11), True)
        tw = QFontMetricsF(f).horizontalAdvance(str(count))
        bw, bh = self.fs(12), self.fs(9)
        x, y = r.right() - tw - bw - 12, r.bottom() - self.fs(16)
        path = QPainterPath()
        path.addRoundedRect(QRectF(x, y + 2, bw, bh), 3, 3)
        tail = QPainterPath(QPointF(x + 3, y + 2 + bh))
        tail.lineTo(x + 3, y + 5 + bh)
        tail.lineTo(x + 7, y + 2 + bh)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 120))
        p.drawPath(path.united(tail))
        self.text(p, QRectF(x + bw + 3, y - 1, tw + 4, self.fs(15)), str(count), f, INK)

    # ---- note actions
    def new_note(self, day=None):
        """day=None: add to the month's to-do corner."""
        self.commit_all()
        week = self.view == "week"
        key = day.isoformat() if day else self.pool_key
        n = Note(uuid.uuid4().hex[:12], "", key,
                 self.store.settings.get("color", 0) % len(COLORS))
        if self.view == "day":
            bottom = [r.bottom() + 16 for _, _, _, _, r, _ in self.rows]
            self.editor.open(n, QRectF(self.paper.x() + 18,
                                       max(bottom, default=self.paper.y() + 18), 10, 10), True)
            return
        cell = self.cells[day] if day else self.pool
        x, y = cell.x() + (self.fs(136) if week and not day else 0), cell.y()
        if bool(day) == week:       # stacked areas: open below the last note
            y = max([r.bottom() + 7 for m, r, _, _ in self.placed if m.day == key]
                    + [y + self.fs(46 if day else 54) + self.banner_room.get(day, 0)])
        self.editor.open(n, QRectF(x, y, 10, 10), True)

    def edit_note(self, note):
        self.commit_all()
        rect = next((r for m, r, _, _ in self.placed if m is note), None)
        if rect:
            self.editor.open(note, rect)

    def remember(self, message):
        """Keep the current notes so the change can be undone."""
        self.before = (message, [replace(n, comments=list(n.comments))
                                 for n in self.store.notes])
        self.toast_timer.start()

    def delete_note(self, note):
        self.remember("Note deleted.")
        self.store.notes.remove(note)
        self.save()
        self.refresh()

    def forget(self):
        """Something else changed since; restoring the old state would lose it."""
        if self.before:
            self.toast_timer.stop()
            self.before = None
            self.update()

    def undo(self):
        self.commit_all()
        if self.before:
            self.hover = self.hover_note = None
            self.store.notes = self.before[1]
            self.save()
            self.clear_toast()

    def clear_toast(self):
        self.toast_timer.stop()
        self.before = None
        self.refresh()

    def tear(self, piece, key, before):
        """Tear the dragged row off its note and make it a note of its own."""
        parent, i = self.source
        self.remember("Row torn off.")
        piece.topic = parent.topic or parent.title
        rows = parent.text.split("\n")
        del rows[i]
        parent.text = "\n".join(rows).strip()
        self.store.put(piece, key, before)

    # ---- important days
    def edit_event(self, event=None, day=None):
        self.commit_all()
        if day is None:
            day = self.anchor if self.view != "dates" else self.today
        dialog = EventDialog(self.store, day, event)
        if dialog.exec() == QDialog.Accepted:
            self.forget()
            dialog.apply()
            self.save()
            self.refresh()

    def delete_event(self, event):
        if QMessageBox.question(None, APP, f"Delete “{event.title}”?") == QMessageBox.Yes:
            self.store.events.remove(event)
            self.save()
            self.refresh()

    def edit_categories(self):
        self.commit_all()
        CategoryDialog(self.store).exec()
        self.save()
        self.refresh()

    def add_holidays(self):
        added = self.store.add_turkish_holidays(self.today.year)
        self.save()
        self.refresh()
        QMessageBox.information(
            None, APP, f"{added} holidays added.\nRamazan and Kurban Bayramı are included "
            "for 2027; add later years by hand." if added else "They are already on your board.")

    # ---- tick
    def toggle(self, note):
        if note.done:
            self.uncomplete(note)
        else:
            self.complete(note)
        self.setFocus()

    def complete(self, note):
        self.remember("Completed.")
        note.done, note.done_at = True, datetime.now().isoformat(timespec="seconds")
        self.hover = self.hover_note = None
        self.save()
        self.refresh()

    def complete_row(self, parent, i):
        """Tear one row off the corner note as a finished note."""
        self.remember("Completed.")
        rows = parent.text.split("\n")
        piece = Note(uuid.uuid4().hex[:12], rows.pop(i).strip(), parent.day, parent.color,
                     True, True, datetime.now().isoformat(timespec="seconds"),
                     origin=parent.id, origin_line=i,
                     topic=parent.topic or parent.title)
        parent.text = "\n".join(rows).strip()
        self.store.notes.insert(self.store.notes.index(parent) + 1, piece)
        self.hover = self.hover_note = None
        self.save()
        self.refresh()

    def uncomplete(self, note):
        self.remember("Unticked.")
        note.done, note.done_at = False, ""
        parent = next((n for n in self.store.notes if note.origin and n.id == note.origin
                       and n.day == note.day and not n.done), None)
        if parent and not note.comments and "\n" not in note.text:
            rows = parent.text.split("\n")             # the row returns to its old place
            rows.insert(max(1, min(note.origin_line, len(rows))), note.text)
            parent.text = "\n".join(rows)
            self.store.notes.remove(note)
        self.hover = self.hover_note = None
        self.save()
        self.refresh()

    # ---- comment lines
    def open_line(self, note, index, new):
        self.commit_line()
        index = min(index, len(note.comments))
        new = new or index >= len(note.comments)
        self.line = [note, index, new]
        self.comment.setText("" if new else note.comments[index])
        self.relayout()
        rect = self.line_rect()
        if rect is None:
            self.line = None
            return
        below = rect.top() + self.fs(26) - self.body_clip.bottom()
        above = self.body_clip.top() - rect.top()
        if below > 0 or above > 0:
            self.scroll["day"] = max(0, self.scroll.get("day", 0)
                                     + (below + self.fs(26) if below > 0 else -above))
            self.relayout()
        self.activateWindow()
        self.comment.setFocus()
        self.update()

    def line_rect(self):
        if not self.line or self.view != "day":
            return None
        note, index, new = self.line
        return next((r for n, i, is_new, blank, r, _ in self.rows
                     if n is note and i == index and is_new == new and not blank), None)

    def place_comment(self):
        rect = self.line_rect()
        lh = self.fs(26)
        if rect is None or rect.top() < self.body_clip.top() - 2 \
                or rect.top() + lh > self.body_clip.bottom() + 2:
            self.comment.hide()
            return
        z = self.z
        self.comment.setFont(font(round(14 * z)))
        self.comment.setGeometry(round(rect.x() * z), round(rect.y() * z),
                                 round(rect.width() * z), round((lh - 1) * z))
        self.comment.show()
        self.comment.raise_()

    def sync_line(self):
        """Copy the typed comment into the note and save, keeping the box open."""
        if not self.line:
            return
        note, index, new = self.line
        text = self.comment.text().strip()
        if not text or (not new and note.comments[index] == text):
            return
        if new:
            note.comments.insert(index, text)
            self.line[2] = False
        else:
            note.comments[index] = text
        self.forget()
        self.save()

    def commit_line(self):
        if not self.line:
            return
        self.sync_line()
        note, index, new = self.line
        if not new and not self.comment.text().strip():     # emptied line
            self.remember("Comment deleted.")
            del note.comments[index]
            self.save()
        self.line = None
        self.comment.hide()
        self.refresh()

    def next_line(self):
        """Enter: save and open a new line below."""
        if not self.line:
            return
        note, index, _ = self.line
        written = bool(self.comment.text().strip())
        self.commit_line()
        if written:
            self.open_line(note, index + 1, True)
        else:
            self.setFocus()

    def set_note(self, note, **kw):
        self.forget()
        for k, v in kw.items():
            setattr(note, k, v)
        self.save()
        self.refresh()

    # ---- mouse
    def edges(self, pos):
        e = Qt.Edges()
        if self.store.settings.get("locked"):
            return e
        if pos.x() < EDGE: e |= Qt.LeftEdge
        if pos.x() > self.width() - EDGE: e |= Qt.RightEdge
        if pos.y() < EDGE: e |= Qt.TopEdge
        if pos.y() > self.height() - EDGE: e |= Qt.BottomEdge
        return e

    def drop_target(self):
        """((place,), line, note_to_insert_before) - empty if it can't be dropped."""
        pos = self.drag_pos
        if self.source and any(m is self.source[0] and r.contains(pos)
                               for m, r, _, _ in self.placed):
            return (), None, None          # dropped back onto its own paper
        if self.view in ("done", "dates"):
            return (), None, None
        areas = [(d.isoformat(), c) for d, c in self.cells.items()]
        if self.view == "day":
            areas = [(self.anchor.isoformat(), self.paper)]
        areas.append((self.pool_key, self.pool))
        for d, cell in areas:
            if not cell.contains(pos):
                continue
            inside = [(n, r) for n, r, _, _ in self.placed
                      if n is not self.drag and n.day == d]
            sideways = self.view == "week" and d == self.pool_key
            for n, r in inside:
                if sideways and pos.x() < r.center().x():
                    return (d,), (QPointF(r.x() - 3, r.y()), QPointF(r.x() - 3, r.bottom())), n
                if not sideways and pos.y() < r.center().y():
                    y = r.y() - (1 if self.view == "month" and len(d) > 7 else 4)
                    return (d,), (QPointF(r.x(), y), QPointF(r.right(), y)), n
            return (d,), None, None
        return (), None, None

    def mousePressEvent(self, e):
        pos = e.position() / self.z
        editing = self.editor.note is not None or self.line is not None
        self.commit_all()
        self.setFocus()
        if e.button() != Qt.LeftButton:
            return
        edges = self.edges(e.position())
        if edges:
            self.windowHandle().startSystemResize(edges)
            return
        _, kind, arg = self.hit(pos)
        if kind is None:
            if pos.y() < HEADER:
                if self.before and pos.x() < self.header_right:
                    self.undo()
                elif not self.store.settings.get("locked"):
                    self.windowHandle().startSystemMove()
            return
        # A click on empty space while typing only closes; it opens no new note.
        if editing and kind in ("day", "pool", "paper"):
            return
        self.press = (pos, kind, arg)

    def mouseMoveEvent(self, e):
        pos = e.position() / self.z
        if self.drag:
            self.drag_pos = pos
            _, kind, arg = self.hit(pos)
            flip = kind == "go" and arg != 0
            if flip and not self.flip_timer.isActive():
                self.flip_timer.start()
            elif not flip:
                self.flip_timer.stop()
            self.update()
            return
        if self.press:
            start, kind, arg = self.press
            if (kind in ("note", "piece") and self.view != "done" and
                    (pos - start).manhattanLength() > QApplication.startDragDistance()):
                self.drag_pos = pos
                if kind == "piece":
                    note, i = arg
                    self.source = arg
                    self.drag = Note(uuid.uuid4().hex[:12], note.text.split("\n")[i].strip(),
                                     note.day, note.color, False, True,
                                     topic=note.topic or note.title)
                else:
                    self.drag = arg
                self.setCursor(Qt.ClosedHandCursor)
                self.update()
            return
        edges = self.edges(e.position())
        _, kind, arg = self.hit(pos)
        if edges in (Qt.LeftEdge | Qt.TopEdge, Qt.RightEdge | Qt.BottomEdge):
            shape = Qt.SizeFDiagCursor
        elif edges in (Qt.RightEdge | Qt.TopEdge, Qt.LeftEdge | Qt.BottomEdge):
            shape = Qt.SizeBDiagCursor
        elif edges:
            shape = (Qt.SizeHorCursor if edges in (Qt.Edges(Qt.LeftEdge), Qt.Edges(Qt.RightEdge))
                     else Qt.SizeVerCursor)
        elif kind:
            shape = Qt.PointingHandCursor
        else:
            shape = Qt.ArrowCursor
        self.setCursor(shape)
        tip = ""
        if kind == "note" and self.view == "month" and len(arg.day) > 7:
            tip = f"{arg.topic}\n{arg.text}" if arg.topic else arg.text
        elif kind == "open":
            tip = "Open this day's page"
        elif kind == "tick":
            tip = "Untick" if arg.done else "Done"
        elif kind == "rowtick":
            tip = "Done"
        elif kind == "menu":
            tip = "Menu"
        elif kind == "event":
            tip = f"{arg.title}\n{self.store.category(arg).name}"
        self.setToolTip(tip)
        hover = ((kind, arg) if kind in ("day", "pool", "piece", "go", "view", "menu",
                                         "open", "line", "tick", "rowtick", "event",
                                         "filter", "newdate", "cats") else None)
        note = arg if kind in ("note", "tick") else arg[0] if kind in ("piece", "rowtick") else None
        if hover != self.hover or note is not self.hover_note:
            self.hover, self.hover_note = hover, note
            self.update()

    def flip_page(self):
        _, kind, arg = self.hit(self.drag_pos)
        if self.drag and kind == "go" and arg:
            self.go(arg)
        else:
            self.flip_timer.stop()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        press, self.press = self.press, None
        if self.drag:
            self.drag_pos = e.position() / self.z
            where, _, before = self.drop_target()
            note, self.drag = self.drag, None
            self.flip_timer.stop()
            self.unsetCursor()
            if where:
                if self.source:
                    self.tear(note, where[0], before)
                else:
                    self.forget()
                    self.store.put(note, where[0], before)
                self.save()
            self.source = None
            self.refresh()
            return
        if not press:
            return
        rect, kind, arg = self.hit(e.position() / self.z)
        if (kind, arg) != press[1:]:
            return
        if kind == "note":
            self.edit_note(arg)
        elif kind in ("day", "paper"):
            self.new_note(arg)
        elif kind == "open":
            self.set_view("day", arg)
        elif kind == "tick":
            self.toggle(arg)
        elif kind == "rowtick":
            self.complete_row(*arg)
        elif kind == "line":
            self.open_line(*arg)
        elif kind == "piece":
            self.edit_note(arg[0])
        elif kind == "pool":
            self.new_note()
        elif kind == "go":
            self.go(arg)
        elif kind == "view":
            self.set_view(arg)
        elif kind == "more":
            self.set_view("week", arg[0])
        elif kind == "moredays":
            self.set_view("day", arg[0])
        elif kind == "event":
            self.edit_event(arg)
        elif kind == "newdate":
            self.edit_event()
        elif kind == "cats":
            self.edit_categories()
        elif kind == "filter":
            arg.hidden = not arg.hidden
            self.save()
            self.refresh()
        elif kind == "menu":
            self.main_menu().exec(self.mapToGlobal((rect.bottomLeft() * self.z).toPoint()))

    def leaveEvent(self, e):
        self.hover = self.hover_note = None
        self.update()

    def wheelEvent(self, e):
        self.commit_all()
        dy = e.angleDelta().y() or e.angleDelta().x()
        pos = e.position() / self.z
        if self.view in ("day", "done", "dates"):
            key = self.view
        elif self.pool.contains(pos):
            key = None
        elif self.view == "month":
            if abs(dy) >= 120:
                self.go(-1 if dy > 0 else 1)
            return
        else:
            key = next((d for d, c in self.cells.items() if c.contains(pos)), 0)
            if key == 0:
                return
        self.scroll[key] = max(0, self.scroll.get(key, 0) - dy / 2)
        self.refresh()

    def contextMenuEvent(self, e):
        self.commit_all()
        _, kind, note = self.hit(QPointF(e.pos()) / self.z)
        if kind in ("piece", "rowtick"):
            kind, note = "note", note[0]
        if kind == "tick":
            kind = "note"
        if kind == "event":
            m = QMenu(self)
            m.addAction("Edit important day…", lambda: self.edit_event(note))
            m.addAction("Delete", lambda: self.delete_event(note))
            m.exec(e.globalPos())
            return
        if kind != "note":
            menu = self.main_menu()
            day = (note if kind in ("day", "paper", "open") else None)
            if day:
                add = QAction(f"Add important day on {day.day} {MONTHS[day.month - 1]}…", menu)
                add.triggered.connect(lambda: self.edit_event(day=day))
                menu.insertAction(menu.actions()[0], add)
            menu.exec(e.globalPos())
            return
        m = QMenu(self)
        m.addAction("Edit", lambda: self.edit_note(note))
        colors = m.addMenu("Color")
        for i, (name, col) in enumerate(COLORS):
            pm = QPixmap(14, 14)
            pm.fill(QColor(col))
            colors.addAction(QIcon(pm), name, lambda i=i: self.set_note(note, color=i))
        if len(note.day) > 7:
            m.addAction("Move to month to-do",
                        lambda: self.set_note(note, day=note.day[:7]))
        else:
            later = date.fromisoformat(note.day + "-28") + timedelta(days=4)
            m.addAction(f"Move to next month ({MONTHS[later.month - 1]})",
                        lambda: self.set_note(note, day=month_key(later)))
        m.addSeparator()
        m.addAction("Delete", lambda: self.delete_note(note))
        m.exec(e.globalPos())

    # ---- menu
    def main_menu(self):
        m = QMenu(self)
        self.fill_menu(m)
        return m

    def fill_menu(self, m):
        m.clear()
        if not self.isVisible():
            m.addAction("Show board", self.show)
        else:
            m.addAction("Hide board", self.hide)
        m.addSeparator()
        m.addAction("Add important day…", lambda: self.edit_event())
        m.addAction("Categories…", self.edit_categories)
        m.addAction("Add Turkish holidays", self.add_holidays)
        m.addSeparator()
        sizes = m.addMenu("Board size")
        for name, w, h in BOARD_SIZES:
            sizes.addAction(name, lambda w=w, h=h: self.set_size(w, h))
        text = m.addMenu("Text size")
        chosen = QActionGroup(text)
        for name, v in TEXT_SIZES:
            a = QAction(name, text, checkable=True)
            a.setChecked(self.store.settings.get("scale", 1.0) == v)
            a.triggered.connect(lambda _=False, v=v: self.set_text_size(v))
            chosen.addAction(a)
            text.addAction(a)
        lock = m.addAction("Lock position and size")
        lock.setCheckable(True)
        lock.setChecked(bool(self.store.settings.get("locked")))
        lock.toggled.connect(self.set_locked)
        op = m.addMenu("Board opacity")
        group = QActionGroup(op)
        for name, v in (("Solid", 100), ("Slightly clear", 92), ("Half clear", 75), ("Very clear", 55)):
            a = QAction(name, op, checkable=True)
            a.setChecked(self.store.settings.get("opacity", 92) == v)
            a.triggered.connect(lambda _=False, v=v: self.set_opacity(v))
            group.addAction(a)
            op.addAction(a)
        if WINDOWS:
            auto = m.addAction("Start with Windows")
            auto.setCheckable(True)
            auto.setChecked(autostart())
            auto.toggled.connect(autostart)
        m.addSeparator()
        m.addAction("Exit", QApplication.quit)

    def set_locked(self, on):
        self.store.settings["locked"] = on
        self.save()

    def set_opacity(self, v):
        self.store.settings["opacity"] = v
        self.save()


# ---------------------------------------------------------------- application
def launch_command():
    """(program, arguments) - also works when packaged as an .exe."""
    if getattr(sys, "frozen", False):
        return sys.executable, []
    exe = Path(sys.executable)
    quiet = exe.with_name("pythonw.exe")
    return str(quiet if quiet.exists() else exe), [str(Path(__file__).resolve())]


def autostart(on=None):
    """Read (on=None) or change the start-with-Windows setting."""
    reg = QSettings(r"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run",
                    QSettings.NativeFormat)
    if on is None:
        return reg.contains(APP)
    if on:
        exe, args = launch_command()
        reg.setValue(APP, " ".join(f'"{a}"' for a in [exe, *args]))
    else:
        reg.remove(APP)
    reg.sync()
    return on


def restart():
    app = QApplication.instance()
    app.lock.unlock()
    exe, args = launch_command()
    QProcess.startDetached(exe, args)
    app.quit()


def migrate(base):
    """Carry notes and autostart over from the former name. False = don't start yet."""
    old = base.parent / OLD_APP
    if not (old / "notlar.json").exists() or (base / "notes.json").exists():
        return True
    lock = QLockFile(str(old / "calisiyor.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(None, APP, f"Please exit {OLD_APP} first (tray icon), "
                                           f"then start {APP} again.")
        return False
    shutil.copy2(old / "notlar.json", base / "notes.json")
    lock.unlock()
    if WINDOWS:
        reg = QSettings(r"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run",
                        QSettings.NativeFormat)
        if reg.contains(OLD_APP):
            reg.remove(OLD_APP)
            autostart(True)
        (Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"
         / "Masa Panosu.lnk").unlink(missing_ok=True)
    return True


def app_icon():
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(BOARD_BG))
    p.drawRoundedRect(2, 2, 60, 60, 10, 10)
    for x, y, c in ((10, 11, 0), (35, 11, 2), (10, 35, 1)):
        p.setBrush(QColor(COLORS[c][1]))
        p.drawRect(x, y, 19, 19)
    p.end()
    return QIcon(pm)


def main():
    if "--autostart" in sys.argv:       # the installer calls this once
        autostart(True)
        return 0
    app = QApplication(sys.argv)
    app.setApplicationName(APP)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())
    app.setFont(font(13))
    base = Path(os.environ.get("APPDATA") or Path.home() / ".local/share") / APP
    base.mkdir(parents=True, exist_ok=True)
    app.lock = QLockFile(str(base / "running.lock"))
    app.lock.setStaleLockTime(0)
    if not app.lock.tryLock(1500):     # already running: ask it to show itself if hidden
        call = QLocalSocket()
        call.connectToServer(APP)
        call.waitForConnected(1000)
        return 0
    if not migrate(base):
        return 0
    board = Board(Store(base))
    app.aboutToQuit.connect(board.shutdown)
    tray = QSystemTrayIcon(app.windowIcon(), app)
    tray.setToolTip("Stickboard")
    menu = QMenu()
    menu.aboutToShow.connect(lambda: board.fill_menu(menu))
    board.fill_menu(menu)
    tray.setContextMenu(menu)
    tray.activated.connect(lambda why: board.setVisible(not board.isVisible())
                           if why == QSystemTrayIcon.Trigger else None)
    tray.show()
    QLocalServer.removeServer(APP)
    server = QLocalServer(app)
    server.newConnection.connect(
        lambda: (server.nextPendingConnection().deleteLater(), board.show()))
    server.listen(APP)
    board.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

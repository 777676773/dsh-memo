#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""速记备忘录 · 桌面小窗口备忘录（银河麒麟 / UKUI Wayland 兼容）

- 顶部输入框：回车快速添加，可连续添加多条
- 每条备忘录都有独立的「到期时间」和「提醒时间」，支持置顶、完成划线
- 关闭/最小化后常驻系统托盘；托盘右键菜单可显示/隐藏、快速添加、窗口置顶、开机自启、退出
- 全局快捷键 Win(Super/Meta)+M 呼出/隐藏（由 UKUI KWin 脚本调用 D-Bus Toggle）
- 到点提醒：桌面弹窗 + 提示音；可「稍后提醒」「完成」
- 数据保存在 ~/.local/share/dsh-memo/memos.json（0600）
"""

import argparse
import calendar
import ctypes
import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "xcb")

from PyQt5.QtCore import (QDate, QDateTime, QObject, QPoint, QPointF, QRect, QRectF, QSize,
                          QTime, Qt, QTimer, pyqtSignal, pyqtSlot)
from PyQt5.QtGui import (QColor, QFont, QFontDatabase, QGuiApplication, QIcon,
                         QLinearGradient, QPainter, QPainterPath, QPalette, QPen,
                         QPixmap)
from PyQt5.QtWidgets import (QAbstractButton, QAbstractSpinBox, QAction, QApplication, QCheckBox,
                             QComboBox, QDateTimeEdit, QDialog, QFrame, QGraphicsDropShadowEffect,
                             QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox,
                             QLayout, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QStackedWidget,
                             QSystemTrayIcon, QTimeEdit, QToolButton, QVBoxLayout, QWidget)
from PyQt5.QtDBus import QDBusConnection, QDBusInterface, QDBusMessage

# --------------------------------------------------------------------------- 常量
APP_NAME = "速记备忘录"
HOTKEY_LABEL = "Win+M"
HOME = os.path.expanduser("~")
BASE_DIR = os.environ.get("MEMO_DATA_DIR", os.path.join(HOME, ".local", "share", "dsh-memo"))
DATA_FILE = os.path.join(BASE_DIR, "memos.json")
LOCK_FILE = os.path.join(BASE_DIR, "lock")
AUTOSTART_FILE = os.path.join(HOME, ".config", "autostart", "dsh-memo.desktop")
SERVICE_NAME = os.environ.get("MEMO_SERVICE_NAME", "org.dsh.Memo")
OBJECT_PATH = "/Memo"
OBJECT_INTERFACE = "local.Memo.MemoService"

ACCENT = "#4c6ef5"
ACCENT_DARK = "#3b5bdb"
TEXT = "#1f2329"
TEXT2 = "#6b7280"
TEXT3 = "#9aa1ab"
SOFT = "#f4f5f7"
DANGER = "#d93025"
FONT_FAMILY = "Noto Sans CJK SC"
WIN_W, WIN_H = 388, 572


# --------------------------------------------------------------------------- 工具
def log(msg):
    try:
        os.makedirs(BASE_DIR, exist_ok=True)
        with open(os.path.join(BASE_DIR, "daemon.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass


def iso(dt):
    if dt is None:
        return None
    return dt.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%S")


def parse_iso(s):
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S")
    except Exception:
        try:
            return datetime.fromisoformat(s).replace(tzinfo=None)
        except Exception:
            return None


def to_qdt(dt):
    return QDateTime(QDate(dt.year, dt.month, dt.day), QTime(dt.hour, dt.minute, dt.second))


def round_seconds(dt):
    return None if dt is None else dt.replace(microsecond=0)


def fmt_when(dt, now_dt=None):
    if dt is None:
        return ""
    now_dt = now_dt or datetime.now()
    d0 = now_dt.date()
    d = dt.date()
    delta = (d - d0).days
    if delta == 0:
        day = "今天"
    elif delta == 1:
        day = "明天"
    elif delta == 2:
        day = "后天"
    elif delta == -1:
        day = "昨天"
    elif d.year == d0.year:
        day = "%d月%d日" % (d.month, d.day)
    else:
        day = "%d年%d月%d日" % (d.year, d.month, d.day)
    return "%s %02d:%02d" % (day, dt.hour, dt.minute)


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def skip_taskbar(widget):
    """给窗口设置 _NET_WM_STATE_SKIP_TASKBAR / _SKIP_PAGER，避免出现在任务栏。"""
    try:
        win_id = int(widget.winId())
    except Exception:
        return
    if not win_id:
        return
    try:
        xlib = ctypes.CDLL("libX11.so.6")
        xlib.XOpenDisplay.restype = ctypes.c_void_p
        xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        dpy = xlib.XOpenDisplay(None)
        if not dpy:
            return
        try:
            xlib.XInternAtom.restype = ctypes.c_ulong
            xlib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
            wm_state = xlib.XInternAtom(dpy, b"_NET_WM_STATE", 0)
            skip_taskbar = xlib.XInternAtom(dpy, b"_NET_WM_STATE_SKIP_TASKBAR", 0)
            skip_pager = xlib.XInternAtom(dpy, b"_NET_WM_STATE_SKIP_PAGER", 0)
            atoms = (ctypes.c_ulong * 2)(skip_taskbar, skip_pager)
            xlib.XChangeProperty.restype = ctypes.c_int
            xlib.XChangeProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
                                             ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                                             ctypes.c_void_p, ctypes.c_int]
            # XA_ATOM = 4, PropModeReplace = 0, format 32
            xlib.XChangeProperty(dpy, ctypes.c_ulong(win_id), wm_state, 4, 32, 0, atoms, 2)
            xlib.XFlush(dpy)
        finally:
            xlib.XCloseDisplay(dpy)
    except Exception:
        pass


def resolve_font():
    global FONT_FAMILY
    try:
        fams = set(QFontDatabase().families())
    except Exception:
        return
    for name in ("Noto Sans CJK SC", "Noto Sans CJK CN", "Droid Sans Fallback",
                 "WenQuanYi Micro Hei", "Noto Sans SC", "Source Han Sans SC"):
        if name in fams:
            FONT_FAMILY = name
            return


def make_font(px, weight=QFont.Normal, strike=False):
    f = QFont(FONT_FAMILY)
    f.setPixelSize(px)
    f.setWeight(weight)
    if strike:
        f.setStrikeOut(True)
    return f


def app_qss():
    return """
* { outline: none; }
QWidget { font-family: "%(font)s"; color: %(text)s; }
QToolTip { background-color: #2b2f36; color: #ffffff; border: none; padding: 4px 8px; border-radius: 4px; font-size: 12px; }
QFrame#card { background: #ffffff; border-radius: 16px; border: 1px solid #eef0f3; }
QFrame#toastCard { background: #ffffff; border-radius: 12px; border: 1px solid #eef0f3; }
QFrame#dialogCard { background: #ffffff; border-radius: 14px; border: 1px solid #eef0f3; }
QLabel#appTitle { font-size: 15px; font-weight: 600; color: #1f2329; }
QFrame#quickBar { background: %(soft)s; border-radius: 10px; border: 1px solid #eef0f3; }
QLineEdit#quickInput { background: transparent; border: none; font-size: 14px; color: %(text)s; selection-background-color: #c9d6ff; selection-color: %(text)s; }
QPushButton#addBtn { background: %(accent)s; color: #ffffff; border: none; border-radius: 7px; padding: 0 11px; font-size: 13px; font-weight: 600; min-height: 28px; max-height: 28px; }
QPushButton#addBtn:hover { background: %(accent_dark)s; }
QPushButton#addBtn:pressed { background: #3352c7; }
QPushButton#addBtn:disabled { background: #ccd5fb; color: #f2f5ff; }
QToolButton#iconBtn { background: transparent; border: none; border-radius: 6px; }
QToolButton#iconBtn:hover { background: #eef1f5; }
QToolButton#closeBtn { background: transparent; border: none; border-radius: 6px; }
QToolButton#closeBtn:hover { background: #fde8e8; }
QToolButton#toastBtn { background: transparent; border: none; border-radius: 6px; }
QToolButton#toastBtn:hover { background: #eef1f5; }
QScrollArea#memoScroll { background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 8px; margin: 2px 0; }
QScrollBar::handle:vertical { background: #d6dae1; min-height: 28px; border-radius: 4px; margin: 0 1px; }
QScrollBar::handle:vertical:hover { background: #bcc3cd; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QLabel#footerLabel { font-size: 12px; color: #9097a1; }
QLabel#emptyTitle { font-size: 14px; color: #6b7280; font-weight: 600; }
QLabel#emptyHint { font-size: 12px; color: #9aa1ab; }
QLabel#sectionLabel { font-size: 12px; color: #9097a1; font-weight: 600; }
QPushButton#linkBtn { background: transparent; border: none; color: #6f86f0; font-size: 12px; padding: 0 2px; }
QPushButton#linkBtn:hover { color: #3b5bdb; }
QMenu { background: #ffffff; border: 1px solid #e6e9ee; border-radius: 8px; padding: 6px; }
QMenu::item { padding: 6px 22px 6px 12px; border-radius: 5px; font-size: 13px; color: #2b3038; }
QMenu::item:selected { background: #f2f4f8; }
QMenu::item:disabled { color: #b5bbc4; }
QMenu::separator { height: 1px; background: #eef0f3; margin: 5px 6px; }
QDialog#memoDialog { background: transparent; }
QLineEdit#dialogText { background: #f7f8fa; border: 1px solid #e6e9ee; border-radius: 9px; padding: 0 10px; min-height: 38px; max-height: 38px; font-size: 14px; color: #1f2329; selection-background-color: #c9d6ff; }
QLineEdit#dialogText:focus { border: 1px solid #9db1f8; background: #ffffff; }
QDateTimeEdit#timeEdit { background: #ffffff; border: 1px solid #e3e7ed; border-radius: 8px; padding: 0 8px; min-height: 30px; max-height: 30px; font-size: 12px; color: #2b3038; }
QDateTimeEdit#timeEdit:focus { border: 1px solid #9db1f8; }
QDateTimeEdit#timeEdit::drop-down { border: none; width: 22px; }
QDateTimeEdit#timeEdit:disabled { background: #f7f8fa; border-color: #eef0f3; color: #b3b9c2; }
QTimeEdit#timeEdit, QSpinBox#timeEdit, QComboBox#timeEdit { background: #ffffff; border: 1px solid #e3e7ed; border-radius: 8px; padding: 0 8px; min-height: 30px; max-height: 30px; font-size: 12px; color: #2b3038; }
QTimeEdit#timeEdit:focus, QSpinBox#timeEdit:focus, QComboBox#timeEdit:focus { border: 1px solid #9db1f8; }
QTimeEdit#timeEdit:disabled, QSpinBox#timeEdit:disabled, QComboBox#timeEdit:disabled { background: #f7f8fa; border-color: #eef0f3; color: #b3b9c2; }
QComboBox#timeEdit::drop-down { border: none; width: 20px; }
QComboBox#timeEdit QAbstractItemView { background: #ffffff; border: 1px solid #e6e9ee; padding: 4px; selection-background-color: #eef1ff; selection-color: #1f2329; outline: none; }
QCheckBox { font-size: 13px; color: #333a44; spacing: 6px; }
QPushButton#dayBtn { border: 1px solid #e3e6eb; border-radius: 12px; padding: 3px 6px;
    font-size: 12px; color: #5c6572; background: #f7f8fa; min-width: 34px; }
QPushButton#dayBtn:checked { background: #eaf0ff; border-color: #b9cbff; color: #3f5fe0;
    font-weight: 600; }
QLabel#dialogTitle { font-size: 15px; font-weight: 600; color: #1f2329; }
QLabel#dialogHint { font-size: 11px; color: #9aa1ab; }
QPushButton#primaryBtn { background: %(accent)s; color: #ffffff; border: none; border-radius: 8px; padding: 0 16px; font-size: 13px; font-weight: 600; min-height: 34px; max-height: 34px; }
QPushButton#primaryBtn:hover { background: %(accent_dark)s; }
QPushButton#primaryBtn:disabled { background: #ccd5fb; color: #f2f5ff; }
QPushButton#ghostBtn { background: #f2f4f7; color: #3c434d; border: none; border-radius: 8px; padding: 0 14px; font-size: 13px; min-height: 34px; max-height: 34px; }
QPushButton#ghostBtn:hover { background: #e7ebf0; }
QPushButton#chipBtn { background: #f2f4f7; color: #4b5563; border: none; border-radius: 6px; padding: 2px 7px; font-size: 12px; }
QPushButton#chipBtn:hover { background: #e7ebf0; }
QPushButton#chipBtn:disabled { color: #c3c8cf; background: #f6f7f9; }
QPushButton#toastSnooze { background: #f2f4f7; color: #3c434d; border: none; border-radius: 8px; padding: 0 12px; font-size: 12px; min-height: 30px; max-height: 30px; }
QPushButton#toastSnooze:hover { background: #e7ebf0; }
QPushButton#toastDone { background: %(accent)s; color: #ffffff; border: none; border-radius: 8px; padding: 0 14px; font-size: 12px; font-weight: 600; min-height: 30px; max-height: 30px; }
QPushButton#toastDone:hover { background: %(accent_dark)s; }
""" % {"font": FONT_FAMILY, "text": TEXT, "soft": SOFT, "accent": ACCENT, "accent_dark": ACCENT_DARK}


# --------------------------------------------------------------------------- 图标
class Icons:
    _cache = {}

    @classmethod
    def pixmap(cls, kind, color="#5b6470", size=18, filled=False):
        key = (kind, color, size, filled)
        if key in cls._cache:
            return cls._cache[key]
        scale = 2
        pm = QPixmap(size * scale, size * scale)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.scale(scale * size / 18.0, scale * size / 18.0)
        pen = QPen(QColor(color))
        pen.setWidthF(1.55)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        if kind == "plus":
            p.drawLine(QPointF(9, 3.6), QPointF(9, 14.4))
            p.drawLine(QPointF(3.6, 9), QPointF(14.4, 9))
        elif kind == "minus":
            p.drawLine(QPointF(3.8, 9), QPointF(14.2, 9))
        elif kind == "close":
            p.drawLine(QPointF(4.6, 4.6), QPointF(13.4, 13.4))
            p.drawLine(QPointF(13.4, 4.6), QPointF(4.6, 13.4))
        elif kind == "check":
            path = QPainterPath()
            path.moveTo(3.6, 9.4)
            path.lineTo(7.4, 13.1)
            path.lineTo(14.4, 5.2)
            p.drawPath(path)
        elif kind == "clock":
            p.drawEllipse(QRectF(2.5, 2.5, 13, 13))
            p.drawLine(QPointF(9, 9), QPointF(9, 5.3))
            p.drawLine(QPointF(9, 9), QPointF(12, 10.5))
        elif kind == "repeat":
            path = QPainterPath()
            path.arcMoveTo(QRectF(3.2, 3.2, 11.6, 11.6), 40)
            path.arcTo(QRectF(3.2, 3.2, 11.6, 11.6), 40, 280)
            p.drawPath(path)
            p.drawLine(QPointF(12.4, 2.8), QPointF(14.9, 5.9))
            p.drawLine(QPointF(14.9, 5.9), QPointF(11.1, 6.4))
        elif kind == "pin":
            p.drawLine(QPointF(4.2, 3.2), QPointF(13.8, 3.2))
            path = QPainterPath()
            path.moveTo(6.1, 4.6)
            path.lineTo(11.9, 4.6)
            path.lineTo(10.6, 9.4)
            path.lineTo(7.4, 9.4)
            path.closeSubpath()
            if filled:
                p.setBrush(QColor(color))
            p.drawPath(path)
            p.setBrush(Qt.NoBrush)
            p.drawLine(QPointF(9, 9.4), QPointF(9, 14.8))
        elif kind == "trash":
            p.drawLine(QPointF(3.6, 5.2), QPointF(14.4, 5.2))
            path = QPainterPath()
            path.moveTo(6.8, 5.2)
            path.lineTo(6.8, 3.6)
            path.lineTo(11.2, 3.6)
            path.lineTo(11.2, 5.2)
            p.drawPath(path)
            path = QPainterPath()
            path.moveTo(5.0, 5.2)
            path.lineTo(5.9, 15.0)
            path.lineTo(12.1, 15.0)
            path.lineTo(13.0, 5.2)
            p.drawPath(path)
            p.drawLine(QPointF(7.6, 7.6), QPointF(7.9, 12.7))
            p.drawLine(QPointF(10.4, 7.6), QPointF(10.1, 12.7))
        elif kind == "edit":
            path = QPainterPath()
            path.moveTo(3.6, 14.4)
            path.lineTo(4.5, 10.7)
            path.lineTo(12.2, 3.0)
            path.lineTo(15.0, 5.8)
            path.lineTo(7.3, 13.5)
            path.closeSubpath()
            p.drawPath(path)
            p.drawLine(QPointF(11.0, 4.2), QPointF(13.8, 7.0))
        p.end()
        pm.setDevicePixelRatio(scale)
        cls._cache[key] = pm
        return pm

    @classmethod
    def get(cls, kind, color="#5b6470", size=18, filled=False):
        return QIcon(cls.pixmap(kind, color, size, filled))


def app_icon_pixmap(size):
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    r = QRectF(size * 0.06, size * 0.06, size * 0.88, size * 0.88)
    rad = size * 0.22
    grad = QLinearGradient(0, 0, 0, size)
    grad.setColorAt(0.0, QColor("#FFD866"))
    grad.setColorAt(1.0, QColor("#F5B324"))
    p.setPen(Qt.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(r, rad, rad)
    pen = QPen(QColor(255, 255, 255, 235))
    pen.setWidthF(max(1.2, size * 0.075))
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.drawLine(QPointF(size * 0.28, size * 0.35), QPointF(size * 0.72, size * 0.35))
    p.drawLine(QPointF(size * 0.28, size * 0.51), QPointF(size * 0.72, size * 0.51))
    p.drawLine(QPointF(size * 0.28, size * 0.67), QPointF(size * 0.52, size * 0.67))
    p.end()
    return pm


def app_icon():
    icon = QIcon()
    for s in (16, 22, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(app_icon_pixmap(s))
    return icon


def make_icon_button(kind, tooltip, color="#8b929c", size=16, btn_size=28, object_name="iconBtn", parent=None):
    b = QToolButton(parent)
    b.setIcon(Icons.get(kind, color, size))
    b.setIconSize(QSize(size, size))
    b.setFixedSize(btn_size, btn_size)
    b.setToolTip(tooltip)
    b.setObjectName(object_name)
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.NoFocus)
    b.setAutoRaise(True)
    return b


def make_chip(text, kind):
    lbl = QLabel(text)
    lbl.setObjectName("chip")
    lbl.setTextFormat(Qt.PlainText)
    f = QFont(FONT_FAMILY)
    f.setPixelSize(12)
    lbl.setFont(f)
    colors = {
        "neutral": ("#eef1f5", "#5c6572"),
        "amber": ("#fff3df", "#a8650a"),
        "red": ("#fdeceb", "#d93025"),
        "muted": ("#f1f3f5", "#9aa1ab"),
        "blue": ("#eaf0ff", "#3f5fe0"),
    }
    bg, fg = colors.get(kind, colors["neutral"])
    lbl.setStyleSheet("background: %s; color: %s; border-radius: 5px; padding: 2px 6px;" % (bg, fg))
    lbl.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
    return lbl


class FlowLayout(QLayout):
    """自动换行的流式布局，用于列表行里的标签 chips。"""

    def __init__(self, parent=None, h_spacing=6, v_spacing=4):
        super().__init__(parent)
        self._items = []
        self._h = h_spacing
        self._v = v_spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientations(Qt.Orientation(0))

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for item in self._items:
            s = s.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return s + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect, test_only):
        m = self.contentsMargins()
        x = rect.x() + m.left()
        y = rect.y() + m.top()
        right = rect.right() - m.right()
        line_h = 0
        for item in self._items:
            w = item.widget()
            if w is not None and w.isHidden():
                continue
            hint = item.sizeHint()
            if x + hint.width() > right and line_h > 0:
                x = rect.x() + m.left()
                y += line_h + self._v
                line_h = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._h
            line_h = max(line_h, hint.height())
        return y + line_h + m.bottom() - rect.y()


def build_chips(memo, now_dt):
    chips = []
    label = memo.get("recurrence_label")
    if label:
        chips.append(make_chip("周期 · " + label, "blue"))
    if memo.get("done"):
        done_at = parse_iso(memo.get("done_at"))
        text = "已完成" + (" · " + fmt_when(done_at, now_dt) if done_at else "")
        chips.append(make_chip(text, "muted"))
        return chips
    due = parse_iso(memo.get("due_at"))
    rem = parse_iso(memo.get("remind_at"))
    if due is not None:
        if due <= now_dt:
            chips.append(make_chip("已逾期 · " + fmt_when(due, now_dt), "red"))
        else:
            chips.append(make_chip("到期 " + fmt_when(due, now_dt), "neutral"))
    if rem is not None:
        alerted = memo.get("alerted_for") == ("remind:" + iso(rem))
        if alerted:
            chips.append(make_chip("已提醒 " + fmt_when(rem, now_dt), "muted"))
        elif due is not None and rem == due:
            chips.append(make_chip("准时提醒", "amber"))
        else:
            chips.append(make_chip("提醒 " + fmt_when(rem, now_dt), "amber"))
    return chips


# --------------------------------------------------------------------------- 周期规则
WEEKDAY_LABELS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def rule_from_dict(d):
    """规范化重复规则；无效返回 None。"""
    if not isinstance(d, dict):
        return None
    rtype = d.get("type")
    if rtype not in ("daily", "weekly", "monthly"):
        return None
    t = d.get("time") or "09:00"
    try:
        hh, mm = [int(x) for x in str(t).split(":")[:2]]
    except Exception:
        hh, mm = 9, 0
    rule = {"type": rtype, "time": "%02d:%02d" % (clamp(hh, 0, 23), clamp(mm, 0, 59))}
    if rtype == "weekly":
        wds = []
        for x in (d.get("weekdays") or []):
            try:
                v = int(x)
            except Exception:
                continue
            if 0 <= v <= 6 and v not in wds:
                wds.append(v)
        if not wds:
            wds = [datetime.now().weekday()]
        rule["weekdays"] = sorted(wds)
    elif rtype == "monthly":
        try:
            day = int(d.get("monthday") or 1)
        except Exception:
            day = 1
        rule["monthday"] = clamp(day, 1, 31)
    return rule


def next_occurrence(rule, after_dt, inclusive=False):
    """返回 after_dt 之后（inclusive 时为 >=）的下一次触发时间。"""
    rule = rule_from_dict(rule)
    if rule is None:
        return None
    after_dt = (after_dt or datetime.now()).replace(microsecond=0)
    hh, mm = [int(x) for x in rule["time"].split(":")]
    rtype = rule["type"]
    if rtype == "daily":
        cand = after_dt.replace(hour=hh, minute=mm, second=0)
        if cand < after_dt or (cand == after_dt and not inclusive):
            cand += timedelta(days=1)
        return cand
    if rtype == "weekly":
        wds = rule.get("weekdays") or [after_dt.weekday()]
        for off in range(0, 15):
            d = after_dt.date() + timedelta(days=off)
            if d.weekday() not in wds:
                continue
            cand = datetime(d.year, d.month, d.day, hh, mm)
            if cand > after_dt or (inclusive and cand == after_dt):
                return cand
        return None
    if rtype == "monthly":
        day = rule.get("monthday", 1)
        y, mo = after_dt.year, after_dt.month
        for _ in range(0, 60):
            last = calendar.monthrange(y, mo)[1]
            dd = min(day, last)
            cand = datetime(y, mo, dd, hh, mm)
            if cand > after_dt or (inclusive and cand == after_dt):
                return cand
            mo += 1
            if mo > 12:
                mo = 1
                y += 1
        return None
    return None


def describe_rule(rule):
    rule = rule_from_dict(rule)
    if rule is None:
        return ""
    suffix = " " + rule["time"]
    if rule["type"] == "daily":
        return "每天" + suffix
    if rule["type"] == "weekly":
        days = "、".join(WEEKDAY_LABELS[d] for d in rule.get("weekdays", []))
        return "每" + days + suffix
    return "每月%d号%s" % (rule.get("monthday", 1), suffix)


# --------------------------------------------------------------------------- 数据
class MemoStore(QObject):
    changed = pyqtSignal()

    def __init__(self, path=None):
        super().__init__()
        self.path = path or DATA_FILE
        self.data = {"version": 1, "settings": {}, "memos": [], "recurring": []}
        self.load()

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("memos"), list):
                self.data = data
                self.data.setdefault("settings", {})
                self.data.setdefault("recurring", [])
        except FileNotFoundError:
            pass
        except Exception as e:
            log("load failed: %s" % e)

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)
        try:
            os.chmod(tmp, 0o600)
        except Exception:
            pass
        os.replace(tmp, self.path)

    @property
    def memos(self):
        return self.data["memos"]

    @property
    def settings(self):
        return self.data["settings"]

    def get(self, memo_id):
        for m in self.memos:
            if m.get("id") == memo_id:
                return m
        return None

    def add(self, text, due_at=None, remind_at=None, pinned=False):
        text = (text or "").strip()
        if not text:
            return None
        m = self._new_memo(text, due_at, remind_at, pinned)
        self.memos.append(m)
        self.save()
        self.changed.emit()
        return m

    def _new_memo(self, text, due_at=None, remind_at=None, pinned=False):
        return {
            "id": uuid.uuid4().hex[:12],
            "text": text,
            "created_at": iso(datetime.now()),
            "due_at": iso(due_at) if due_at else None,
            "remind_at": iso(remind_at) if remind_at else None,
            "pinned": bool(pinned),
            "done": False,
            "done_at": None,
            "alerted_for": None,
        }

    def update(self, memo_id, **fields):
        m = self.get(memo_id)
        if m is None:
            return False
        for k in ("text", "due_at", "remind_at", "pinned"):
            if k in fields:
                m[k] = fields[k]
        self.save()
        self.changed.emit()
        return True

    def set_done(self, memo_id, done):
        m = self.get(memo_id)
        if m is None:
            return False
        m["done"] = bool(done)
        m["done_at"] = iso(datetime.now()) if done else None
        self.save()
        self.changed.emit()
        return True

    def toggle_pin(self, memo_id):
        m = self.get(memo_id)
        if m is None:
            return False
        m["pinned"] = not bool(m.get("pinned"))
        self.save()
        self.changed.emit()
        return True

    def delete(self, memo_id):
        before = len(self.memos)
        self.data["memos"] = [m for m in self.memos if m.get("id") != memo_id]
        if len(self.memos) != before:
            self.save()
            self.changed.emit()
            return True
        return False

    def clear_done(self):
        done = [m for m in self.memos if m.get("done")]
        if not done:
            return 0
        self.data["memos"] = [m for m in self.memos if not m.get("done")]
        self.save()
        self.changed.emit()
        return len(done)

    def snooze(self, memo_id, minutes):
        m = self.get(memo_id)
        if m is None or m.get("done"):
            return False
        m["remind_at"] = iso(datetime.now() + timedelta(minutes=int(minutes)))
        m["alerted_for"] = None
        self.save()
        self.changed.emit()
        return True

    # ---- 周期任务（规则模板：到点生成一条待办）
    @property
    def recurring(self):
        return self.data.setdefault("recurring", [])

    def get_rule(self, rule_id):
        for r in self.recurring:
            if r.get("id") == rule_id:
                return r
        return None

    def add_recurring(self, text, rule, pinned=False, now=None):
        text = (text or "").strip()
        rule = rule_from_dict(rule)
        if not text or rule is None:
            return None
        now_dt = now or datetime.now()
        nxt = next_occurrence(rule, now_dt, inclusive=True)
        if nxt is None:
            return None
        r = {
            "id": uuid.uuid4().hex[:12],
            "text": text,
            "rule": rule,
            "pinned": bool(pinned),
            "enabled": True,
            "created_at": iso(now_dt),
            "last_run_at": None,
            "next_run_at": iso(nxt),
        }
        self.recurring.append(r)
        self.save()
        self.changed.emit()
        return r

    def update_recurring(self, rule_id, text=None, rule=None, pinned=None, enabled=None, now=None):
        r = self.get_rule(rule_id)
        if r is None:
            return False
        now_dt = now or datetime.now()
        if text is not None:
            text = text.strip()
            if not text:
                return False
            r["text"] = text
        if pinned is not None:
            r["pinned"] = bool(pinned)
        if rule is not None:
            nr = rule_from_dict(rule)
            if nr is None:
                return False
            if nr != r.get("rule"):
                r["rule"] = nr
                r["next_run_at"] = iso(next_occurrence(nr, now_dt, inclusive=True))
        if enabled is not None:
            en = bool(enabled)
            if en and not r.get("enabled"):
                r["next_run_at"] = iso(next_occurrence(r.get("rule"), now_dt, inclusive=True))
            r["enabled"] = en
        self.save()
        self.changed.emit()
        return True

    def toggle_recurring(self, rule_id):
        r = self.get_rule(rule_id)
        if r is None:
            return False
        return self.update_recurring(rule_id, enabled=not bool(r.get("enabled")))

    def delete_recurring(self, rule_id):
        before = len(self.recurring)
        self.data["recurring"] = [r for r in self.recurring if r.get("id") != rule_id]
        if len(self.recurring) != before:
            self.save()
            self.changed.emit()
            return True
        return False

    def run_recurring_due(self, now_dt=None):
        """把所有到点的周期规则各生成一条待办，并把规则推进到下一次。"""
        now_dt = now_dt or datetime.now()
        fired = []
        for r in self.recurring:
            if not r.get("enabled"):
                continue
            nxt = parse_iso(r.get("next_run_at"))
            if nxt is None or nxt > now_dt:
                continue
            m = self._new_memo(r.get("text", ""), due_at=nxt, remind_at=None,
                               pinned=bool(r.get("pinned")))
            m["recurrence_id"] = r.get("id")
            m["recurrence_label"] = describe_rule(r.get("rule"))
            self.memos.append(m)
            r["last_run_at"] = iso(now_dt)
            nxt2 = next_occurrence(r.get("rule"), now_dt, inclusive=False)
            if nxt2 is None:
                r["enabled"] = False
            else:
                r["next_run_at"] = iso(nxt2)
            fired.append((r, m))
        if fired:
            self.save()
            self.changed.emit()
        return fired


def nearest_ts(m):
    vals = []
    for k in ("due_at", "remind_at"):
        dt = parse_iso(m.get(k))
        if dt is not None:
            vals.append(dt.timestamp())
    return min(vals) if vals else None


def sort_pending_key(m):
    nt = nearest_ts(m)
    created = parse_iso(m.get("created_at"))
    return (0 if m.get("pinned") else 1,
            0 if nt is not None else 1,
            nt or 0.0,
            -(created.timestamp() if created else 0.0))


def sort_done_key(m):
    done_at = parse_iso(m.get("done_at"))
    created = parse_iso(m.get("created_at"))
    return (-(done_at.timestamp() if done_at else 0.0),
            -(created.timestamp() if created else 0.0))


# --------------------------------------------------------------------------- 提醒引擎
class ReminderEngine(QObject):
    alerts = pyqtSignal(list)

    def __init__(self, store):
        super().__init__()
        self.store = store

    def check(self):
        now_dt = datetime.now()
        hits = []
        changed = False
        for m in self.store.memos:
            if m.get("done"):
                continue
            rem = parse_iso(m.get("remind_at"))
            due = parse_iso(m.get("due_at"))
            if rem is not None:
                kind, trigger = "remind", rem
            elif due is not None:
                kind, trigger = "due", due
            else:
                continue
            key = "%s:%s" % (kind, iso(trigger))
            if m.get("alerted_for") == key:
                continue
            if trigger <= now_dt:
                m["alerted_for"] = key
                changed = True
                hits.append((m["id"], kind))
        if changed:
            self.store.save()
        if hits:
            self.alerts.emit(hits)


def play_alert_sound():
    snd = "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"
    candidates = [
        ["paplay", snd],
        ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", snd],
        ["aplay", "-q", snd],
    ]
    for cmd in candidates:
        exe = cmd[0]
        if shutil.which(exe) and os.path.exists(cmd[-1]):
            try:
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
                return True
            except Exception:
                continue
    try:
        QApplication.beep()
    except Exception:
        pass
    return False


# --------------------------------------------------------------------------- 控件
class CircleCheck(QAbstractButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(24, 24)
        self._hover = False
        self.setFocusPolicy(Qt.NoFocus)

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(3.5, 3.5, 17, 17)
        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(ACCENT))
            p.drawEllipse(rect)
            pen = QPen(QColor("#ffffff"))
            pen.setWidthF(1.9)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            path = QPainterPath()
            path.moveTo(7.6, 12.2)
            path.lineTo(10.6, 15.1)
            path.lineTo(16.3, 8.8)
            p.drawPath(path)
        else:
            pen = QPen(QColor(ACCENT if self._hover else "#c4c9d1"))
            pen.setWidthF(1.5)
            p.setPen(pen)
            if self._hover:
                p.setBrush(QColor("#ffffff"))
            else:
                p.setBrush(Qt.NoBrush)
            p.drawEllipse(rect)
        p.end()


class MemoRow(QWidget):
    toggled = pyqtSignal(str, bool)
    pin_clicked = pyqtSignal(str)
    edit_requested = pyqtSignal(str)
    delete_requested = pyqtSignal(str)

    def __init__(self, memo, now_dt, parent=None):
        super().__init__(parent)
        self.memo = memo
        self.memo_id = memo["id"]
        self._hover = False
        self.setObjectName("memoRow")
        self.setAttribute(Qt.WA_Hover, True)
        self.setMouseTracking(True)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 9, 4, 9)
        lay.setSpacing(8)

        self.check = CircleCheck(self)
        self.check.setChecked(bool(memo.get("done")))
        self.check.clicked.connect(self._on_check)
        lay.addWidget(self.check, 0, Qt.AlignTop)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 1, 0, 0)
        text_col.setSpacing(5)

        done = bool(memo.get("done"))
        self.text_label = QLabel(memo.get("text", ""), self)
        self.text_label.setTextFormat(Qt.PlainText)
        self.text_label.setWordWrap(True)
        self.text_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.text_label.setFont(make_font(14, QFont.Normal, strike=done))
        self.text_label.setStyleSheet("color: %s;" % ("#a3a9b2" if done else TEXT))
        text_col.addWidget(self.text_label)

        chips = build_chips(memo, now_dt)
        if chips:
            meta = FlowLayout(h_spacing=6, v_spacing=4)
            for c in chips:
                meta.addWidget(c)
            text_col.addLayout(meta)

        lay.addLayout(text_col, 1)

        self.actions = QWidget(self)
        self.actions.setFixedWidth(82)
        self.actions.setStyleSheet("background: transparent;")
        al = QHBoxLayout(self.actions)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(2)
        al.setAlignment(Qt.AlignTop)
        self.btn_pin = make_icon_button("pin", "置顶此条", "#c1c7cf", 15, 26, parent=self.actions)
        self.btn_pin.clicked.connect(lambda: self.pin_clicked.emit(self.memo_id))
        self.btn_edit = make_icon_button("edit", "编辑", "#8b929c", 15, 26, parent=self.actions)
        self.btn_edit.clicked.connect(lambda: self.edit_requested.emit(self.memo_id))
        self.btn_del = make_icon_button("trash", "删除", "#8b929c", 15, 26, parent=self.actions)
        self.btn_del.clicked.connect(lambda: self.delete_requested.emit(self.memo_id))
        for b in (self.btn_pin, self.btn_edit, self.btn_del):
            al.addWidget(b)
        lay.addWidget(self.actions, 0, Qt.AlignTop)
        self._apply_state()

    def _apply_state(self):
        pinned = bool(self.memo.get("pinned"))
        self.btn_pin.setIcon(Icons.get("pin", ACCENT if pinned else "#c1c7cf", 15, filled=pinned))
        self.btn_pin.setToolTip("取消置顶" if pinned else "置顶此条")
        self.btn_pin.setVisible(pinned or self._hover)
        self.btn_edit.setVisible(self._hover)
        self.btn_del.setVisible(self._hover)

    def _on_check(self, checked):
        self.toggled.emit(self.memo_id, bool(checked))

    def enterEvent(self, e):
        self._hover = True
        self._apply_state()
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self._apply_state()
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, e):
        if self._hover:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#f4f6f9"))
            p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 10, 10)
            p.end()

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.edit_requested.emit(self.memo_id)
            e.accept()

    def contextMenuEvent(self, e):
        done = bool(self.memo.get("done"))
        pinned = bool(self.memo.get("pinned"))
        menu = QMenu(self)
        a = menu.addAction("编辑")
        a.triggered.connect(lambda: self.edit_requested.emit(self.memo_id))
        a = menu.addAction("取消置顶" if pinned else "置顶")
        a.triggered.connect(lambda: self.pin_clicked.emit(self.memo_id))
        a = menu.addAction("标记为未完成" if done else "标记为已完成")
        a.triggered.connect(lambda: self.toggled.emit(self.memo_id, not done))
        menu.addSeparator()
        a = menu.addAction("删除")
        a.triggered.connect(lambda: self.delete_requested.emit(self.memo_id))
        menu.exec_(e.globalPos())
        e.accept()


# --------------------------------------------------------------------------- 提醒弹窗
class RecurringRow(QWidget):
    edit_requested = pyqtSignal(str)
    delete_requested = pyqtSignal(str)
    toggle_requested = pyqtSignal(str)

    def __init__(self, rule, now_dt, parent=None):
        super().__init__(parent)
        self.rule = rule
        self.rule_id = rule["id"]
        self._hover = False
        self.setObjectName("memoRow")
        self.setAttribute(Qt.WA_Hover, True)
        self.setMouseTracking(True)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 9, 4, 9)
        lay.setSpacing(8)

        enabled = bool(rule.get("enabled"))
        ic = QLabel(self)
        ic.setPixmap(Icons.pixmap("repeat", ACCENT if enabled else "#c4c9d1", 16))
        ic.setFixedSize(24, 24)
        ic.setAlignment(Qt.AlignCenter)
        lay.addWidget(ic, 0, Qt.AlignTop)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 1, 0, 0)
        text_col.setSpacing(5)
        self.text_label = QLabel(rule.get("text", ""), self)
        self.text_label.setTextFormat(Qt.PlainText)
        self.text_label.setWordWrap(True)
        self.text_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.text_label.setFont(make_font(14, QFont.Normal))
        self.text_label.setStyleSheet("color: %s;" % (TEXT if enabled else "#a3a9b2"))
        text_col.addWidget(self.text_label)

        chips = []
        if not enabled:
            chips.append(make_chip("已暂停", "muted"))
        chips.append(make_chip(describe_rule(rule.get("rule")), "blue"))
        nxt = parse_iso(rule.get("next_run_at"))
        if enabled and nxt is not None:
            chips.append(make_chip("下次 " + fmt_when(nxt, now_dt), "neutral"))
        if chips:
            meta = FlowLayout(h_spacing=6, v_spacing=4)
            for c in chips:
                meta.addWidget(c)
            text_col.addLayout(meta)
        lay.addLayout(text_col, 1)

        self.actions = QWidget(self)
        self.actions.setFixedWidth(82)
        self.actions.setStyleSheet("background: transparent;")
        al = QHBoxLayout(self.actions)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(2)
        al.setAlignment(Qt.AlignTop)
        al.addStretch(1)
        self.btn_edit = make_icon_button("edit", "编辑周期任务", "#8b929c", 15, 26, parent=self.actions)
        self.btn_edit.clicked.connect(lambda: self.edit_requested.emit(self.rule_id))
        self.btn_del = make_icon_button("trash", "删除周期任务", "#8b929c", 15, 26, parent=self.actions)
        self.btn_del.clicked.connect(lambda: self.delete_requested.emit(self.rule_id))
        al.addWidget(self.btn_edit)
        al.addWidget(self.btn_del)
        lay.addWidget(self.actions, 0, Qt.AlignTop)
        self._apply_state()

    def _apply_state(self):
        self.btn_edit.setVisible(self._hover)
        self.btn_del.setVisible(self._hover)

    def enterEvent(self, e):
        self._hover = True
        self._apply_state()
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self._apply_state()
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, e):
        if self._hover:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#f4f6f9"))
            p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 10, 10)
            p.end()

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.edit_requested.emit(self.rule_id)
            e.accept()

    def contextMenuEvent(self, e):
        enabled = bool(self.rule.get("enabled"))
        menu = QMenu(self)
        a = menu.addAction("编辑")
        a.triggered.connect(lambda: self.edit_requested.emit(self.rule_id))
        a = menu.addAction("暂停" if enabled else "启用")
        a.triggered.connect(lambda: self.toggle_requested.emit(self.rule_id))
        menu.addSeparator()
        a = menu.addAction("删除")
        a.triggered.connect(lambda: self.delete_requested.emit(self.rule_id))
        menu.exec_(e.globalPos())
        e.accept()


# --------------------------------------------------------------------------- 提醒弹窗
class Toast(QWidget):
    closed = pyqtSignal(object)

    def __init__(self, memo, kind, ctrl):
        super().__init__(None)
        self.ctrl = ctrl
        self.memo_id = memo["id"]
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setWindowTitle("备忘录提醒")
        self.setFixedWidth(364)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        card = QFrame(self)
        card.setObjectName("toastCard")
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(0, 0, 0, 55))
        card.setGraphicsEffect(shadow)
        outer.addWidget(card)

        v = QVBoxLayout(card)
        v.setContentsMargins(14, 12, 12, 12)
        v.setSpacing(8)

        now_dt = datetime.now()
        due = parse_iso(memo.get("due_at"))
        rem = parse_iso(memo.get("remind_at"))
        if kind == "remind":
            head = "备忘录提醒 · " + fmt_when(rem, now_dt)
        else:
            head = "备忘录到期 · " + fmt_when(due, now_dt)

        top = QHBoxLayout()
        top.setSpacing(7)
        ic = QLabel(self)
        ic.setPixmap(app_icon_pixmap(18))
        ic.setFixedSize(18, 18)
        head_lbl = QLabel(head, self)
        head_lbl.setStyleSheet("font-size: 12px; color: #8a9099; font-weight: 600;")
        close = make_icon_button("close", "关闭", "#9aa1ab", 13, 24, "toastBtn", self)
        close.clicked.connect(self.close)
        top.addWidget(ic)
        top.addWidget(head_lbl)
        top.addStretch(1)
        top.addWidget(close)
        v.addLayout(top)

        text = (memo.get("text") or "").strip()
        if len(text) > 240:
            text = text[:240] + "…"
        tl = QLabel(text, self)
        tl.setTextFormat(Qt.PlainText)
        tl.setWordWrap(True)
        tl.setFont(make_font(14, QFont.DemiBold))
        tl.setStyleSheet("color: %s;" % TEXT)
        tl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(tl)

        info = []
        if due is not None:
            info.append(("已逾期 " if due <= now_dt else "到期 ") + fmt_when(due, now_dt))
        if rem is not None and rem != due:
            info.append("提醒 " + fmt_when(rem, now_dt))
        if info:
            il = QLabel("  ·  ".join(info), self)
            il.setStyleSheet("font-size: 12px; color: #8a9099;")
            v.addWidget(il)

        brow = QHBoxLayout()
        brow.setSpacing(8)
        brow.addStretch(1)
        self.snooze_btn = QPushButton("稍后提醒", self)
        self.snooze_btn.setObjectName("toastSnooze")
        self.snooze_btn.setCursor(Qt.PointingHandCursor)
        self.snooze_btn.setFocusPolicy(Qt.NoFocus)
        self.snooze_btn.clicked.connect(self._show_snooze_menu)
        done = QPushButton("完成", self)
        done.setObjectName("toastDone")
        done.setCursor(Qt.PointingHandCursor)
        done.setFocusPolicy(Qt.NoFocus)
        done.clicked.connect(self._on_done)
        brow.addWidget(self.snooze_btn)
        brow.addWidget(done)
        v.addLayout(brow)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(30000)
        self._timer.timeout.connect(self.close)
        self._timer.start()
        self.adjustSize()

    def showEvent(self, e):
        super().showEvent(e)
        skip_taskbar(self)
        # Qt 在映射窗口时会重写 _NET_WM_STATE，映射后再补几次
        for ms in (0, 60, 250):
            QTimer.singleShot(ms, lambda: skip_taskbar(self))

    def _show_snooze_menu(self):
        menu = QMenu(self)
        for mins, label in ((5, "5 分钟后提醒"), (15, "15 分钟后提醒"), (60, "1 小时后提醒")):
            a = menu.addAction(label)
            a.triggered.connect(lambda checked=False, m=mins: self._on_snooze(m))
        menu.exec_(self.snooze_btn.mapToGlobal(QPoint(0, self.snooze_btn.height() + 4)))

    def _on_snooze(self, minutes):
        self.ctrl.snooze_memo(self.memo_id, minutes)
        self.close()

    def _on_done(self):
        self.ctrl.complete_memo(self.memo_id)
        self.close()

    def closeEvent(self, e):
        self._timer.stop()
        self.closed.emit(self)
        super().closeEvent(e)


class ToastManager(QObject):
    def __init__(self, ctrl):
        super().__init__()
        self.ctrl = ctrl
        self.toasts = {}

    def show(self, memo_id, kind):
        memo = self.ctrl.store.get(memo_id)
        if memo is None or memo.get("done"):
            return
        old = self.toasts.pop(memo_id, None)
        if old is not None:
            old.blockSignals(True)
            old.close()
            old.deleteLater()
        t = Toast(memo, kind, self.ctrl)
        t.closed.connect(self._on_closed)
        self.toasts[memo_id] = t
        t.show()
        t.raise_()
        self.reflow()

    def _on_closed(self, toast):
        for k, v in list(self.toasts.items()):
            if v is toast:
                del self.toasts[k]
        toast.deleteLater()
        self.reflow()

    def close_done(self):
        for toast in list(self.toasts.values()):
            m = self.ctrl.store.get(toast.memo_id)
            if m is None or m.get("done"):
                toast.close()

    def reflow(self):
        if not self.toasts:
            return
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        y = geo.bottom() - 16
        for toast in self.toasts.values():
            h = toast.height()
            x = geo.right() - toast.width() - 16
            y -= h
            toast.move(x, y)
            y -= 10


# --------------------------------------------------------------------------- 编辑对话框
class ClickableDateTimeEdit(QDateTimeEdit):
    """点击任意位置都能弹出日历，而不是只能点右侧小箭头。"""

    def mousePressEvent(self, e):
        super().mousePressEvent(e)
        if e.button() == Qt.LeftButton:
            self.setFocus(Qt.MouseFocusReason)
            self.calendarWidget().show()
            self.calendarWidget().raise_()


class MemoDialog(QDialog):
    def __init__(self, parent=None, memo=None, prefill_text="", rule=None):
        super().__init__(parent)
        self.setObjectName("memoDialog")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self.memo = memo
        self.rule = rule
        self._editing = memo is not None or rule is not None
        self._syncing = False
        self._remind_follow = True
        self._drag_offset = None
        self._dragging = False
        self._result = {"text": "", "due_at": None, "remind_at": None, "recurrence": None}
        self._build()
        self._load(memo, prefill_text)
        self.setFixedWidth(396)
        self.adjustSize()

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        card = QFrame(self)
        card.setObjectName("dialogCard")
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 6)
        shadow.setColor(QColor(0, 0, 0, 55))
        card.setGraphicsEffect(shadow)
        outer.addWidget(card)
        v = QVBoxLayout(card)
        v.setContentsMargins(18, 14, 18, 16)
        v.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(6)
        if self.rule is not None:
            title_text = "编辑周期任务"
        elif self._editing:
            title_text = "编辑备忘录"
        else:
            title_text = "添加备忘录"
        title = QLabel(title_text, self)
        self.title_label = title
        title.setObjectName("dialogTitle")
        close = make_icon_button("close", "关闭", "#8b929c", 14, 26, "iconBtn", self)
        close.clicked.connect(self.reject)
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(close)
        v.addLayout(head)

        self.text_edit = QLineEdit(self)
        self.text_edit.setObjectName("dialogText")
        self.text_edit.setPlaceholderText("写点什么…")
        self.text_edit.setMaxLength(500)
        self.text_edit.textChanged.connect(self._on_text_changed)
        v.addWidget(self.text_edit)

        self.single_box = QWidget(self)
        self.single_box.setObjectName("plainBox")
        self.single_box.setStyleSheet("QWidget#plainBox { background: transparent; }")
        sv = QVBoxLayout(self.single_box)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(12)

        due_row = QHBoxLayout()
        due_row.setSpacing(8)
        self.due_cb = QCheckBox("到期时间", self)
        self.due_cb.setFixedWidth(104)
        self.due_edit = ClickableDateTimeEdit(self)
        self.due_edit.setObjectName("timeEdit")
        self.due_edit.setCalendarPopup(True)
        self.due_edit.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.due_edit.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.due_edit.setMinimumWidth(150)
        due_row.addWidget(self.due_cb)
        due_row.addWidget(self.due_edit, 1)
        sv.addLayout(due_row)

        rem_row = QHBoxLayout()
        rem_row.setSpacing(8)
        self.remind_cb = QCheckBox("提醒时间", self)
        self.remind_cb.setFixedWidth(104)
        self.remind_edit = ClickableDateTimeEdit(self)
        self.remind_edit.setObjectName("timeEdit")
        self.remind_edit.setCalendarPopup(True)
        self.remind_edit.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.remind_edit.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.remind_edit.setMinimumWidth(150)
        rem_row.addWidget(self.remind_cb)
        rem_row.addWidget(self.remind_edit, 1)
        sv.addLayout(rem_row)

        pre = QHBoxLayout()
        pre.setSpacing(6)
        self.preset_btns = []
        for label, delta in (("到期时", 0), ("提前5分钟", 5), ("提前15分钟", 15), ("提前1小时", 60)):
            b = QPushButton(label, self)
            b.setObjectName("chipBtn")
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(lambda checked=False, d=delta: self._apply_preset(d))
            pre.addWidget(b)
            self.preset_btns.append(b)
        pre.addStretch(1)
        sv.addLayout(pre)

        hint = QLabel("不单独设置提醒时间时，到期时会自动提醒。到期前/后状态会在列表里高亮显示。", self)
        hint.setObjectName("dialogHint")
        hint.setWordWrap(True)
        sv.addWidget(hint)
        v.addWidget(self.single_box)

        recur_row = QHBoxLayout()
        recur_row.setSpacing(8)
        self.recur_cb = QCheckBox("重复", self)
        self.recur_cb.setFixedWidth(104)
        self.recur_combo = QComboBox(self)
        self.recur_combo.setObjectName("timeEdit")
        self.recur_combo.addItem("每天", "daily")
        self.recur_combo.addItem("每周", "weekly")
        self.recur_combo.addItem("每月", "monthly")
        self.recur_combo.setFocusPolicy(Qt.NoFocus)
        self.recur_time = QTimeEdit(self)
        self.recur_time.setObjectName("timeEdit")
        self.recur_time.setDisplayFormat("HH:mm")
        self.recur_time.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.recur_time.setFixedWidth(72)
        self.recur_time.setFocusPolicy(Qt.NoFocus)
        recur_row.addWidget(self.recur_cb)
        recur_row.addWidget(self.recur_combo, 1)
        recur_row.addWidget(self.recur_time)
        v.addLayout(recur_row)

        self.week_box = QWidget(self)
        self.week_box.setObjectName("plainBox")
        self.week_box.setStyleSheet("QWidget#plainBox { background: transparent; }")
        wl = QHBoxLayout(self.week_box)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(4)
        self.week_cbs = []
        for i, label in enumerate(WEEKDAY_LABELS):
            cb = QPushButton(label, self.week_box)
            cb.setObjectName("dayBtn")
            cb.setCheckable(True)
            cb.setCursor(Qt.PointingHandCursor)
            cb.setFocusPolicy(Qt.NoFocus)
            wl.addWidget(cb)
            self.week_cbs.append(cb)
        wl.addStretch(1)
        v.addWidget(self.week_box)

        self.month_box = QWidget(self)
        self.month_box.setObjectName("plainBox")
        self.month_box.setStyleSheet("QWidget#plainBox { background: transparent; }")
        ml = QHBoxLayout(self.month_box)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(6)
        ml.addWidget(QLabel("每月", self.month_box))
        self.monthday = QSpinBox(self.month_box)
        self.monthday.setObjectName("timeEdit")
        self.monthday.setRange(1, 31)
        self.monthday.setValue(datetime.now().day)
        self.monthday.setFixedWidth(66)
        self.monthday.setFocusPolicy(Qt.NoFocus)
        ml.addWidget(self.monthday)
        ml.addWidget(QLabel("号", self.month_box))
        ml.addStretch(1)
        v.addWidget(self.month_box)

        self.recur_hint = QLabel("到点会自动生成一条待办；完成后下个周期仍会按点继续生成。", self)
        self.recur_hint.setObjectName("dialogHint")
        self.recur_hint.setWordWrap(True)
        v.addWidget(self.recur_hint)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addStretch(1)
        cancel = QPushButton("取消", self)
        cancel.setObjectName("ghostBtn")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        self.save_btn = QPushButton("保存" if self._editing else "添加", self)
        self.save_btn.setObjectName("primaryBtn")
        self.save_btn.setCursor(Qt.PointingHandCursor)
        self.save_btn.setDefault(True)
        self.save_btn.setAutoDefault(True)
        self.save_btn.clicked.connect(self._accept)
        btns.addWidget(cancel)
        btns.addWidget(self.save_btn)
        v.addLayout(btns)

        self.due_cb.toggled.connect(self._on_due_toggled)
        self.due_edit.dateTimeChanged.connect(self._on_due_changed)
        self.remind_cb.toggled.connect(self._on_remind_toggled)
        self.remind_edit.dateTimeChanged.connect(self._on_remind_changed)
        self.recur_cb.toggled.connect(self._on_recur_toggled)
        self.recur_combo.currentIndexChanged.connect(self._on_recur_type_changed)

    def _load(self, memo, prefill_text):
        now_dt = datetime.now()
        nxt = (now_dt + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        due_dt = parse_iso(memo.get("due_at")) if memo else None
        rem_dt = parse_iso(memo.get("remind_at")) if memo else None
        text = (self.rule.get("text") if self.rule else (memo.get("text") if memo else prefill_text)) or ""
        self._syncing = True
        self.text_edit.setText(text)
        self.text_edit.setCursorPosition(len(text))
        self.due_cb.setChecked(due_dt is not None)
        self.remind_cb.setChecked(rem_dt is not None)
        self.due_edit.setDateTime(to_qdt(due_dt or nxt))
        self.remind_edit.setDateTime(to_qdt(rem_dt or due_dt or nxt))
        self._remind_follow = (rem_dt is None) or (due_dt is not None and rem_dt == due_dt)
        if self.rule is not None:
            rr = rule_from_dict(self.rule.get("rule")) or {"type": "daily", "time": "09:00"}
            self.recur_cb.setChecked(True)
            idx = self.recur_combo.findData(rr.get("type"))
            self.recur_combo.setCurrentIndex(max(0, idx))
            try:
                hh, mm = [int(x) for x in rr.get("time", "09:00").split(":")[:2]]
            except Exception:
                hh, mm = 9, 0
            self.recur_time.setTime(QTime(hh, mm))
            wds = rr.get("weekdays") or [now_dt.weekday()]
            for i, cb in enumerate(self.week_cbs):
                cb.setChecked(i in wds)
            self.monthday.setValue(int(rr.get("monthday", now_dt.day)))
        else:
            self.recur_cb.setChecked(False)
            self.recur_combo.setCurrentIndex(0)
            self.recur_time.setTime(QTime(9, 0))
            for i, cb in enumerate(self.week_cbs):
                cb.setChecked(i == now_dt.weekday())
            self.monthday.setValue(now_dt.day)
        self._syncing = False
        self._sync_enabled()

    def _sync_enabled(self):
        recur_on = self.recur_cb.isChecked()
        if self.rule is not None:
            self.title_label.setText("编辑周期任务")
        elif recur_on:
            self.title_label.setText("添加周期任务")
        else:
            self.title_label.setText("编辑备忘录" if self._editing else "添加备忘录")
        self.recur_combo.setEnabled(recur_on)
        self.recur_time.setEnabled(recur_on)
        self.single_box.setVisible(not recur_on)
        self.recur_hint.setVisible(recur_on)
        rtype = self.recur_combo.currentData() if recur_on else None
        self.week_box.setVisible(rtype == "weekly")
        self.month_box.setVisible(rtype == "monthly")
        due_on = (not recur_on) and self.due_cb.isChecked()
        self.due_edit.setEnabled(due_on)
        self.remind_edit.setEnabled((not recur_on) and self.remind_cb.isChecked())
        for b in self.preset_btns:
            b.setEnabled(due_on)
        self.save_btn.setEnabled(bool(self.text_edit.text().strip()))

    def _on_text_changed(self, text):
        self.save_btn.setEnabled(bool(text.strip()))

    def _on_due_toggled(self, checked):
        self._sync_enabled()
        if checked and self._remind_follow and not self._syncing:
            self._set_remind_value(self.due_edit.dateTime().toPyDateTime())

    def _on_due_changed(self, qdt):
        self._sync_enabled()
        if self._syncing:
            return
        if self._remind_follow:
            self._set_remind_value(qdt.toPyDateTime())

    def _set_remind_value(self, dt):
        self._syncing = True
        self.remind_edit.setDateTime(to_qdt(dt))
        self._syncing = False

    def _on_remind_toggled(self, checked):
        self._sync_enabled()
        if checked and not self._syncing and self._remind_follow:
            self._set_remind_value(self.due_edit.dateTime().toPyDateTime())

    def _on_remind_changed(self, qdt):
        if self._syncing:
            return
        self._remind_follow = False

    def _apply_preset(self, delta):
        if not self.due_cb.isChecked():
            return
        due_dt = self.due_edit.dateTime().toPyDateTime()
        self._syncing = True
        self.remind_cb.setChecked(True)
        self.remind_edit.setDateTime(to_qdt(due_dt - timedelta(minutes=delta)))
        self._syncing = False
        self._remind_follow = (delta == 0)
        self._sync_enabled()

    def _on_recur_toggled(self, checked):
        if self._syncing:
            return
        self._sync_enabled()
        self.adjustSize()

    def _on_recur_type_changed(self, idx):
        if self._syncing:
            return
        self._sync_enabled()
        self.adjustSize()

    def _collect_rule(self):
        rtype = self.recur_combo.currentData() or "daily"
        t = self.recur_time.time()
        rule = {"type": rtype, "time": "%02d:%02d" % (t.hour(), t.minute())}
        if rtype == "weekly":
            wds = [i for i, cb in enumerate(self.week_cbs) if cb.isChecked()]
            if not wds:
                wds = [datetime.now().weekday()]
            rule["weekdays"] = wds
        elif rtype == "monthly":
            rule["monthday"] = int(self.monthday.value())
        return rule

    def _accept(self):
        text = self.text_edit.text().strip()
        if not text:
            return
        if self.recur_cb.isChecked():
            self._result = {"text": text, "due_at": None, "remind_at": None,
                            "recurrence": self._collect_rule()}
        else:
            due = self.due_edit.dateTime().toPyDateTime() if self.due_cb.isChecked() else None
            rem = self.remind_edit.dateTime().toPyDateTime() if self.remind_cb.isChecked() else None
            self._result = {"text": text, "due_at": round_seconds(due),
                            "remind_at": round_seconds(rem), "recurrence": None}
        self.accept()

    def values(self):
        return self._result

    def exec_(self):
        parent = self.parentWidget()
        self.adjustSize()
        screen = QGuiApplication.primaryScreen()
        if parent is not None and screen is not None:
            geo = parent.frameGeometry()
            avail = screen.availableGeometry()
            x = geo.center().x() - self.width() // 2
            y = geo.top() + max(30, (geo.height() - self.height()) // 2)
            self.move(clamp(x, avail.left() + 8, avail.right() - self.width() - 8),
                      clamp(y, avail.top() + 8, avail.bottom() - self.height() - 8))
        self.text_edit.setFocus()
        self.text_edit.setCursorPosition(len(self.text_edit.text()))
        return super().exec_()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.pos().y() <= 60:
            self._drag_offset = e.globalPos() - self.frameGeometry().topLeft()
            self._dragging = True
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._dragging and (e.buttons() & Qt.LeftButton) and self._drag_offset is not None:
            self.move(e.globalPos() - self._drag_offset)
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._dragging and e.button() == Qt.LeftButton:
            self._dragging = False
            self._drag_offset = None
        super().mouseReleaseEvent(e)


# --------------------------------------------------------------------------- 主窗口
class MemoWindow(QWidget):
    def __init__(self, controller):
        super().__init__(None)
        self.ctrl = controller
        self.store = controller.store
        self._drag_offset = None
        self._dragging = False
        self.setWindowTitle(APP_NAME)
        flags = Qt.FramelessWindowHint | Qt.Tool
        if self.store.settings.get("always_on_top"):
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(WIN_W, WIN_H)
        self._build_ui()
        self._place_initial()
        self._update_top_btn()
        self.refresh()

    def showEvent(self, e):
        super().showEvent(e)
        skip_taskbar(self)
        # Qt 在映射窗口时会重写 _NET_WM_STATE，映射后再补几次
        for ms in (0, 60, 250):
            QTimer.singleShot(ms, lambda: skip_taskbar(self))

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        self.card = QFrame(self)
        self.card.setObjectName("card")
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(30)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 55))
        self.card.setGraphicsEffect(shadow)
        outer.addWidget(self.card)

        root = QVBoxLayout(self.card)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        header = QHBoxLayout()
        header.setContentsMargins(2, 0, 0, 0)
        header.setSpacing(8)
        logo = QLabel(self.card)
        logo.setPixmap(app_icon_pixmap(22))
        logo.setFixedSize(22, 22)
        title = QLabel(APP_NAME, self.card)
        title.setObjectName("appTitle")
        header.addWidget(logo)
        header.addWidget(title)
        header.addStretch(1)
        self.btn_top = make_icon_button("pin", "窗口置顶", "#8b929c", 15, 28, "iconBtn", self.card)
        self.btn_top.clicked.connect(self._toggle_on_top)
        self.btn_min = make_icon_button("minus", "隐藏到托盘", "#8b929c", 15, 28, "iconBtn", self.card)
        self.btn_min.clicked.connect(self.hide_to_tray)
        self.btn_close = make_icon_button("close", "关闭到托盘（常驻后台）", "#8b929c", 15, 28, "closeBtn", self.card)
        self.btn_close.clicked.connect(self.hide_to_tray)
        header.addWidget(self.btn_top)
        header.addWidget(self.btn_min)
        header.addWidget(self.btn_close)
        root.addLayout(header)

        self.quick_bar = QFrame(self.card)
        self.quick_bar.setObjectName("quickBar")
        self.quick_bar.setFixedHeight(42)
        qb = QHBoxLayout(self.quick_bar)
        qb.setContentsMargins(10, 0, 5, 0)
        qb.setSpacing(4)
        plus = QLabel(self.quick_bar)
        plus.setPixmap(Icons.pixmap("plus", "#a0a7b1", 15))
        plus.setFixedSize(15, 15)
        qb.addWidget(plus)
        self.input = QLineEdit(self.quick_bar)
        self.input.setObjectName("quickInput")
        self.input.setPlaceholderText("快速添加备忘录，按回车保存…")
        self.input.setMaxLength(500)
        self.input.returnPressed.connect(self.quick_add)
        self.input.textChanged.connect(self._on_input_changed)
        qb.addWidget(self.input, 1)
        self.btn_schedule = make_icon_button("clock", "设置到期/提醒时间后添加", "#8b929c", 16, 28, "iconBtn", self.quick_bar)
        self.btn_schedule.clicked.connect(self.open_new_dialog)
        qb.addWidget(self.btn_schedule)
        self.btn_add = QPushButton("添加", self.quick_bar)
        self.btn_add.setObjectName("addBtn")
        self.btn_add.setCursor(Qt.PointingHandCursor)
        self.btn_add.setFocusPolicy(Qt.NoFocus)
        self.btn_add.clicked.connect(self.quick_add)
        qb.addWidget(self.btn_add)
        root.addWidget(self.quick_bar)

        self.stack = QStackedWidget(self.card)
        self.stack.setStyleSheet("background: transparent;")
        self.scroll = QScrollArea(self.stack)
        self.scroll.setObjectName("memoScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.viewport().setStyleSheet("background: transparent;")
        self.list_container = QWidget(self.scroll)
        self.list_container.setStyleSheet("background: transparent;")
        self.rows_layout = QVBoxLayout(self.list_container)
        self.rows_layout.setContentsMargins(0, 2, 0, 2)
        self.rows_layout.setSpacing(0)
        self.scroll.setWidget(self.list_container)
        self.stack.addWidget(self.scroll)
        self.empty = self._build_empty()
        self.stack.addWidget(self.empty)
        root.addWidget(self.stack, 1)

        foot = QHBoxLayout()
        foot.setContentsMargins(2, 0, 2, 0)
        foot.setSpacing(4)
        self.footer_left = QLabel("", self.card)
        self.footer_left.setObjectName("footerLabel")
        self.footer_right = QLabel(HOTKEY_LABEL + " 呼出/隐藏", self.card)
        self.footer_right.setObjectName("footerLabel")
        foot.addWidget(self.footer_left)
        foot.addStretch(1)
        foot.addWidget(self.footer_right)
        root.addLayout(foot)

        self._on_input_changed("")

    def _build_empty(self):
        w = QWidget(self.stack)
        w.setStyleSheet("background: transparent;")
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        v.setAlignment(Qt.AlignCenter)
        ic = QLabel(w)
        ic.setPixmap(app_icon_pixmap(56))
        ic.setAlignment(Qt.AlignCenter)
        t = QLabel("还没有备忘录", w)
        t.setObjectName("emptyTitle")
        t.setAlignment(Qt.AlignCenter)
        h = QLabel("在上方输入内容，按回车即可快速添加", w)
        h.setObjectName("emptyHint")
        h.setAlignment(Qt.AlignCenter)
        h2 = QLabel("点输入框右侧的时钟，可设置到期和提醒时间", w)
        h2.setObjectName("emptyHint")
        h2.setAlignment(Qt.AlignCenter)
        for x in (ic, t, h, h2):
            v.addWidget(x)
        v.addSpacing(6)
        return w

    # ---- 列表刷新
    def refresh(self):
        while self.rows_layout.count():
            item = self.rows_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        memos = self.store.memos
        now_dt = datetime.now()
        pending = [m for m in memos if not m.get("done")]
        done = [m for m in memos if m.get("done")]
        rules = sorted(self.store.recurring,
                       key=lambda r: (0 if r.get("enabled") else 1,
                                      r.get("next_run_at") or "~"))
        pending.sort(key=sort_pending_key)
        done.sort(key=sort_done_key)
        for m in pending:
            self._add_row(MemoRow(m, now_dt, self.list_container))
        if rules:
            self._add_row(self._make_section_header("周期任务 · %d" % len(rules)))
            for r in rules:
                self._add_row(RecurringRow(r, now_dt, self.list_container))
        if done:
            self._add_row(self._make_section_header("已完成 · %d" % len(done),
                                                    "清除已完成", self._clear_done))
            for m in done:
                self._add_row(MemoRow(m, now_dt, self.list_container))
        self.rows_layout.addStretch(1)
        has_content = bool(memos or rules)
        self.stack.setCurrentWidget(self.scroll if has_content else self.empty)
        if has_content:
            self.footer_left.setText("未完成 %d 条 · 已完成 %d 条" % (len(pending), len(done)))
        else:
            self.footer_left.setText("")

    def _add_row(self, w):
        if isinstance(w, MemoRow):
            w.toggled.connect(self._on_toggle)
            w.pin_clicked.connect(self._on_pin)
            w.edit_requested.connect(self._on_edit)
            w.delete_requested.connect(self._on_delete)
        elif isinstance(w, RecurringRow):
            w.edit_requested.connect(self._on_rule_edit)
            w.delete_requested.connect(self._on_rule_delete)
            w.toggle_requested.connect(self._on_rule_toggle)
        self.rows_layout.addWidget(w)

    def _make_section_header(self, title, link_text=None, link_cb=None):
        w = QWidget(self.list_container)
        w.setStyleSheet("background: transparent;")
        h = QHBoxLayout(w)
        h.setContentsMargins(8, 14, 6, 4)
        h.setSpacing(4)
        lbl = QLabel(title, w)
        lbl.setObjectName("sectionLabel")
        h.addWidget(lbl)
        h.addStretch(1)
        if link_text:
            btn = QPushButton(link_text, w)
            btn.setObjectName("linkBtn")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFocusPolicy(Qt.NoFocus)
            if link_cb is not None:
                btn.clicked.connect(link_cb)
            h.addWidget(btn)
        return w

    # ---- 行为
    def _on_toggle(self, memo_id, checked):
        self.store.set_done(memo_id, checked)

    def _on_pin(self, memo_id):
        self.store.toggle_pin(memo_id)

    def _on_edit(self, memo_id):
        self.edit_memo(memo_id)

    def _on_delete(self, memo_id):
        self.store.delete(memo_id)

    def _on_rule_edit(self, rule_id):
        self.edit_rule(rule_id)

    def _on_rule_delete(self, rule_id):
        self.store.delete_recurring(rule_id)

    def _on_rule_toggle(self, rule_id):
        self.store.toggle_recurring(rule_id)

    def _clear_done(self):
        n = sum(1 for m in self.store.memos if m.get("done"))
        if n == 0:
            return
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.NoIcon)
        box.setText("清除 %d 条已完成的备忘录？" % n)
        b_yes = box.addButton("清除", QMessageBox.AcceptRole)
        b_no = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(b_no)
        box.exec_()
        if box.clickedButton() is b_yes:
            self.store.clear_done()

    def _on_input_changed(self, text):
        self.btn_add.setEnabled(bool(text.strip()))

    def quick_add(self):
        text = self.input.text().strip()
        if not text:
            return
        self.store.add(text)
        self.input.clear()
        self.input.setFocus()

    def open_new_dialog(self):
        text = self.input.text().strip()
        dlg = MemoDialog(self, None, text)
        if dlg.exec_() == QDialog.Accepted:
            vals = dlg.values()
            if vals.get("recurrence"):
                self.store.add_recurring(vals["text"], vals["recurrence"])
            else:
                self.store.add(vals["text"], vals["due_at"], vals["remind_at"])
            self.input.clear()
            self.input.setFocus()

    def edit_memo(self, memo_id):
        m = self.store.get(memo_id)
        if m is None:
            return
        dlg = MemoDialog(self, m)
        if dlg.exec_() == QDialog.Accepted:
            vals = dlg.values()
            if vals.get("recurrence"):
                pinned = bool(m.get("pinned"))
                self.store.delete(memo_id)
                self.store.add_recurring(vals["text"], vals["recurrence"], pinned=pinned)
            else:
                self.store.update(memo_id, text=vals["text"],
                                  due_at=iso(vals["due_at"]), remind_at=iso(vals["remind_at"]))

    def edit_rule(self, rule_id):
        r = self.store.get_rule(rule_id)
        if r is None:
            return
        dlg = MemoDialog(self, rule=r)
        if dlg.exec_() == QDialog.Accepted:
            vals = dlg.values()
            if vals.get("recurrence"):
                self.store.update_recurring(rule_id, text=vals["text"], rule=vals["recurrence"])
            else:
                nxt = parse_iso(r.get("next_run_at"))
                pinned = bool(r.get("pinned"))
                self.store.delete_recurring(rule_id)
                self.store.add(vals["text"], due_at=nxt, pinned=pinned)

    # ---- 窗口置顶
    def _toggle_on_top(self):
        self.set_always_on_top(not bool(self.store.settings.get("always_on_top")))

    def set_always_on_top(self, on):
        self.store.settings["always_on_top"] = bool(on)
        self.store.save()
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, bool(on))
        if was_visible:
            self.show()
            self.raise_()
            self.activateWindow()
            for ms in (0, 60, 250):
                QTimer.singleShot(ms, lambda: skip_taskbar(self))
        self._update_top_btn()

    def _update_top_btn(self):
        on = bool(self.store.settings.get("always_on_top"))
        self.btn_top.setIcon(Icons.get("pin", ACCENT if on else "#8b929c", 15, filled=on))
        self.btn_top.setToolTip("取消窗口置顶" if on else "窗口置顶：保持在其他窗口之上")

    # ---- 位置 / 显示 / 隐藏
    def _place_initial(self):
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        w = self.store.settings.get("window") or {}
        x = int(w.get("x", geo.right() - self.width() - 20))
        y = int(w.get("y", geo.top() + 56))
        x = clamp(x, geo.left(), max(geo.left(), geo.right() - self.width() + 1))
        y = clamp(y, geo.top(), max(geo.top(), geo.bottom() - self.height() + 1))
        self.move(x, y)

    def show_window(self):
        self._place_initial()
        self.show()
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(20, self._focus_input)
        QTimer.singleShot(90, self._focus_input)

    def _focus_input(self):
        if self.isVisible():
            self.activateWindow()
            self.input.setFocus()

    def _save_geometry(self):
        p = self.pos()
        self.store.settings["window"] = {"x": p.x(), "y": p.y()}
        self.store.save()

    def hide_window(self):
        if not self.isVisible():
            return
        self._save_geometry()
        self.hide()

    def hide_to_tray(self):
        self.hide_window()
        if self.ctrl.tray_available and not self.store.settings.get("close_hint_shown"):
            self.store.settings["close_hint_shown"] = True
            self.store.save()
            self.ctrl.notify(APP_NAME, "已最小化到托盘，按 %s 可随时呼出" % HOTKEY_LABEL, 5000)

    def closeEvent(self, e):
        if self.ctrl.tray_available:
            e.ignore()
            self.hide_to_tray()
            return
        e.accept()
        self.ctrl.quit()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.hide_window()
            e.accept()
            return
        super().keyPressEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.pos().y() <= 64:
            self._drag_offset = e.globalPos() - self.frameGeometry().topLeft()
            self._dragging = True
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._dragging and (e.buttons() & Qt.LeftButton) and self._drag_offset is not None:
            self.move(e.globalPos() - self._drag_offset)
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._dragging and e.button() == Qt.LeftButton:
            self._dragging = False
            self._drag_offset = None
            self._save_geometry()
        super().mouseReleaseEvent(e)


# --------------------------------------------------------------------------- 控制器
def autostart_desktop_entry():
    start = os.path.join(BASE_DIR, "start.sh")
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        "Name=" + APP_NAME,
        "Comment=由 dsh-memo 提供的桌面小窗口备忘录（速记、提醒、托盘常驻）",
        "Exec=/bin/bash " + start,
        "Icon=" + os.path.join(BASE_DIR, "icon.png"),
        "Terminal=false",
        "NoDisplay=true",
        "X-GNOME-Autostart-enabled=true",
        "X-UKUI-Autostart-enabled=true",
        "",
    ])


class MemoController(QObject):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.store = MemoStore()
        self.window = MemoWindow(self)
        self.tray_available = QSystemTrayIcon.isSystemTrayAvailable()
        self.tray = None
        self._menu = None
        self.toasts = ToastManager(self)
        self.engine = ReminderEngine(self.store)
        self.engine.alerts.connect(self.on_alerts)
        self.store.changed.connect(self._after_change)
        self._last_sig = None
        self._setup_tray()
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self._update_tray()
        self._last_sig = self._display_signature()

    # ---- 托盘
    def _setup_tray(self):
        if not self.tray_available:
            return
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(APP_NAME)
        menu = QMenu()
        self.act_toggle = QAction("显示主窗口", menu)
        self.act_toggle.triggered.connect(self.toggle_window)
        menu.addAction(self.act_toggle)
        self.act_add = QAction("快速添加…", menu)
        self.act_add.triggered.connect(self.focus_quick_add)
        menu.addAction(self.act_add)
        menu.addSeparator()
        self.act_top = QAction("窗口置顶", menu)
        self.act_top.setCheckable(True)
        self.act_top.triggered.connect(self._on_tray_top)
        menu.addAction(self.act_top)
        self.act_auto = QAction("开机自动启动", menu)
        self.act_auto.setCheckable(True)
        self.act_auto.triggered.connect(self._on_tray_autostart)
        menu.addAction(self.act_auto)
        menu.addSeparator()
        self.act_quit = QAction("退出" + APP_NAME, menu)
        self.act_quit.triggered.connect(self.quit)
        menu.addAction(self.act_quit)
        menu.aboutToShow.connect(self._update_tray_menu)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self._menu = menu
        self.tray.show()

    def _update_tray_menu(self):
        vis = self.window.isVisible()
        self.act_toggle.setText("隐藏主窗口" if vis else "显示主窗口")
        self.act_top.setChecked(bool(self.store.settings.get("always_on_top")))
        self.act_auto.setChecked(os.path.exists(AUTOSTART_FILE))

    def _on_tray_top(self, checked):
        self.window.set_always_on_top(bool(checked))

    def _on_tray_autostart(self, checked):
        self.set_autostart(bool(checked))

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.MiddleClick):
            self.toggle_window()
        elif reason == QSystemTrayIcon.DoubleClick:
            self.show_window()

    def set_autostart(self, enabled):
        if enabled:
            try:
                os.makedirs(os.path.dirname(AUTOSTART_FILE), exist_ok=True)
                with open(AUTOSTART_FILE, "w", encoding="utf-8") as f:
                    f.write(autostart_desktop_entry())
                os.chmod(AUTOSTART_FILE, 0o644)
            except Exception as e:
                log("set autostart failed: %s" % e)
        else:
            try:
                os.unlink(AUTOSTART_FILE)
            except FileNotFoundError:
                pass
            except Exception as e:
                log("unset autostart failed: %s" % e)

    def notify(self, title, body, msecs=5000):
        if not self.tray:
            return
        try:
            self.tray.showMessage(title, body, app_icon(), msecs)
        except Exception:
            pass

    def _update_tray(self):
        if not self.tray:
            return
        pending = sum(1 for m in self.store.memos if not m.get("done"))
        self.tray.setToolTip("%s · %d 条未完成\n%s 呼出/隐藏" % (APP_NAME, pending, HOTKEY_LABEL))

    # ---- 窗口控制
    def show_window(self):
        self.window.show_window()

    def hide_window(self):
        self.window.hide_window()

    def toggle_window(self):
        if self.window.isVisible() and QApplication.activeWindow() is self.window:
            self.window.hide_window()
        else:
            self.window.show_window()

    def focus_quick_add(self):
        self.window.show_window()

    # ---- 提醒
    def on_alerts(self, alerts):
        if not alerts:
            return
        log("alerts: %s" % (alerts,))
        play_alert_sound()
        for memo_id, kind in alerts:
            self.toasts.show(memo_id, kind)

    def complete_memo(self, memo_id):
        self.store.set_done(memo_id, True)

    def snooze_memo(self, memo_id, minutes):
        self.store.snooze(memo_id, minutes)

    # ---- 定时器
    def _display_signature(self):
        now_dt = datetime.now()
        today = now_dt.date().isoformat()
        parts = []
        for m in self.store.memos:
            due = parse_iso(m.get("due_at"))
            rem = parse_iso(m.get("remind_at"))
            parts.append((m.get("id"), bool(m.get("done")), bool(m.get("pinned")),
                          m.get("alerted_for"), m.get("recurrence_label"),
                          bool(due is not None and not m.get("done") and due <= now_dt),
                          bool(rem is not None and rem <= now_dt)))
        rules = tuple((r.get("id"), bool(r.get("enabled")), r.get("next_run_at"),
                       r.get("text"), json.dumps(r.get("rule"), sort_keys=True))
                      for r in self.store.recurring)
        return (today, tuple(parts), rules)

    def tick(self):
        try:
            self.store.run_recurring_due(datetime.now())
        except Exception as e:
            log("recurring tick failed: %s" % e)
        self.engine.check()
        sig = self._display_signature()
        if sig != self._last_sig:
            self._last_sig = sig
            self.window.refresh()
            self._update_tray()

    def _after_change(self):
        self.window.refresh()
        self._update_tray()
        self.toasts.close_done()
        self._last_sig = self._display_signature()

    # ---- 状态 / 退出
    def status_dict(self):
        pending = sum(1 for m in self.store.memos if not m.get("done"))
        done = sum(1 for m in self.store.memos if m.get("done"))
        return {
            "running": True,
            "visible": self.window.isVisible(),
            "tray": self.tray_available,
            "always_on_top": bool(self.store.settings.get("always_on_top")),
            "pending": pending,
            "done": done,
            "recurring": [
                {"id": r.get("id"), "text": r.get("text"), "rule": r.get("rule"),
                 "enabled": bool(r.get("enabled")), "pinned": bool(r.get("pinned")),
                 "next_run_at": r.get("next_run_at"), "last_run_at": r.get("last_run_at")}
                for r in self.store.recurring
            ],
            "memos": [
                {k: m.get(k) for k in ("id", "text", "done", "pinned", "due_at", "remind_at",
                                       "alerted_for", "recurrence_id", "recurrence_label")}
                for m in self.store.memos
            ],
        }

    def status_json(self):
        return json.dumps(self.status_dict(), ensure_ascii=False)

    def quit(self):
        try:
            self.window._save_geometry()
        except Exception:
            pass
        try:
            self.store.save()
        except Exception:
            pass
        if self.tray:
            self.tray.hide()
        self.app.quit()


class MemoService(QObject):
    def __init__(self, ctrl):
        super().__init__()
        self.ctrl = ctrl

    @pyqtSlot()
    def Toggle(self):
        self.ctrl.toggle_window()

    @pyqtSlot()
    def Show(self):
        self.ctrl.show_window()

    @pyqtSlot()
    def Hide(self):
        self.ctrl.hide_window()

    @pyqtSlot(str)
    def QuickAdd(self, text):
        t = (text or "").strip()
        if t:
            self.ctrl.store.add(t)

    @pyqtSlot(result=str)
    def Status(self):
        return self.ctrl.status_json()

    @pyqtSlot()
    def Quit(self):
        self.ctrl.quit()


# --------------------------------------------------------------------------- 入口
def acquire_lock():
    os.makedirs(BASE_DIR, exist_ok=True)
    f = open(LOCK_FILE, "w")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    f.write(str(os.getpid()))
    f.flush()
    return f


def forward_command(args):
    iface = QDBusInterface(SERVICE_NAME, OBJECT_PATH, OBJECT_INTERFACE, QDBusConnection.sessionBus())
    if not iface.isValid():
        return False
    try:
        if args.status:
            reply = iface.call("Status")
        elif args.quick_add is not None:
            reply = iface.call("QuickAdd", args.quick_add)
        elif args.hide:
            reply = iface.call("Hide")
        elif args.toggle:
            reply = iface.call("Toggle")
        else:
            reply = iface.call("Show")
    except Exception as e:
        log("forward error: %s" % e)
        return False
    if reply.type() == QDBusMessage.ErrorMessage:
        log("forward dbus error: %s" % reply.errorMessage())
        return False
    if args.status:
        args_list = reply.arguments()
        if args_list:
            print(args_list[0])
    return True


def parse_args(argv):
    ap = argparse.ArgumentParser(prog="memod", description=APP_NAME + " · 桌面小窗口备忘录")
    ap.add_argument("--autostart", action="store_true", help="启动后只驻留托盘，不显示窗口")
    ap.add_argument("--toggle", action="store_true", help="呼出/隐藏窗口")
    ap.add_argument("--show", action="store_true", help="显示窗口")
    ap.add_argument("--hide", action="store_true", help="隐藏窗口")
    ap.add_argument("--quick-add", metavar="TEXT", default=None, help="快速添加一条备忘录")
    ap.add_argument("--status", action="store_true", help="输出 JSON 状态")
    ap.add_argument("--write-icon", metavar="PATH", default=None, help="生成应用图标 PNG")
    ap.add_argument("--version", action="store_true")
    return ap.parse_args(argv)


def build_app():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    QApplication.setApplicationName("Memo")
    QApplication.setApplicationDisplayName(APP_NAME)
    QApplication.setOrganizationName("dsh-memo")
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    pal = app.palette()
    pal.setColor(QPalette.Highlight, QColor(ACCENT))
    pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.Window, QColor("#ffffff"))
    pal.setColor(QPalette.Base, QColor("#ffffff"))
    pal.setColor(QPalette.Text, QColor(TEXT))
    pal.setColor(QPalette.WindowText, QColor(TEXT))
    pal.setColor(QPalette.ButtonText, QColor(TEXT))
    app.setPalette(pal)
    resolve_font()
    app.setFont(QFont(FONT_FAMILY, 10))
    app.setStyleSheet(app_qss())
    return app


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if args.version:
        print(APP_NAME)
        return 0

    app = build_app()

    if args.write_icon:
        path = os.path.abspath(args.write_icon)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not app_icon_pixmap(128).save(path, "PNG"):
            print("failed to write icon", file=sys.stderr)
            return 1
        print("wrote " + path)
        return 0

    lock = acquire_lock()
    if lock is None:
        ok = forward_command(args)
        if args.status and not ok:
            print(json.dumps({"running": False}, ensure_ascii=False))
        return 0 if ok else 1

    if args.status or args.hide:
        if args.status:
            print(json.dumps({"running": False}, ensure_ascii=False))
        return 0

    controller = MemoController(app)
    service = MemoService(controller)
    bus = QDBusConnection.sessionBus()
    if bus.isConnected():
        bus.registerObject(OBJECT_PATH, service, QDBusConnection.ExportAllSlots)
        if not bus.registerService(SERVICE_NAME):
            log("registerService(%s) failed" % SERVICE_NAME)
    else:
        log("session bus not connected; global shortcut D-Bus will not work")

    log("started pid=%d autostart=%s" % (os.getpid(), args.autostart))

    if args.quick_add:
        controller.store.add(args.quick_add)
    if not args.autostart and not args.hide:
        controller.show_window()

    rc = app.exec_()
    log("exited rc=%d" % rc)
    return rc


if __name__ == "__main__":
    sys.exit(main())

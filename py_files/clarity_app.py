"""
Clarity Friction Analyzer - desktop app (tkinter)

A dark, palette-driven front end for the Clarity analytics pipeline.

The pipeline itself lives in ``clarity_pipeline.py`` (keep both files in the
same folder). This file only adds the user interface: it calls the
pipeline's own functions (load_clarity_token, fetch_clarity_data,
parse_clarity_payload, append_to_csv, process_and_generate_heatmap) exactly as
its main() does, and draws extra in-app charts from the CSV files it produces.

Run with:  python clarity_app.py
Daily:     python clarity_app.py --daily   (no window; for Task Scheduler)
Needs:     pandas, numpy, matplotlib, seaborn, requests (same as the pipeline)
"""

import contextlib
import json
import math
import os
import queue
import subprocess
import sys
import threading
from datetime import date, datetime, timedelta
from xml.sax.saxutils import escape as xml_escape
from unittest import mock
import tkinter as tk
from tkinter import filedialog, font as tkfont, ttk

import matplotlib

matplotlib.use("Agg")  # pipeline charts render off-screen; the app embeds its own
from matplotlib import font_manager
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MaxNLocator
import numpy as np
import pandas as pd

if getattr(sys, "frozen", False):          # running as a built .exe
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(APP_DIR)  # the pipeline uses relative paths (token.txt, data_raw.csv ...)
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import py_files.clarity_pipeline as backend  # noqa: E402

SETTINGS_FILE = os.path.join(APP_DIR, "clarity_app_settings.json")

# --------------------------------------------------------------------------- #
# Theme: the supplied palette on a dark base derived from Adaptor Blue
# --------------------------------------------------------------------------- #
C = {
    "bg": "#0D161D",        # app background (Adaptor Blue, taken very dark)
    "side": "#0A1118",      # sidebar
    "surface": "#13212B",   # cards
    "raised": "#1A2D3A",    # inputs, hovers
    "line": "#264152",      # borders
    "blue": "#405F73",      # Adaptor Blue
    "orange": "#F18A2F",    # Lab Orange
    "white": "#F7F5E1",     # Helix White (text on dark)
    "grey": "#A9A9A9",      # Electron Grey (secondary text)
    "atom": "#595959",      # Atom Grey (grid, disabled)
    "primer": "#1A60FF",    # Primer Blue
    "muted": "#7F909B",     # tertiary text
    "ink": "#0D161D",       # text on orange
}

# Chart marks: palette hues stepped into the band that reads well on a dark surface
CHART = {
    "rage": "#DB7620",      # Lab Orange, deepened
    "dead": "#4A7DF0",      # Primer Blue, lightened
    "excess": "#9C8F3A",    # Helix White's hue, deepened
    "scroll_ok": "#4A7DF0",
    "scroll_low": "#DB7620",
}
KEY_OF = {
    "rageclickcount": "rage",
    "deadclickcount": "dead",
    "excessivescroll": "excess",
    "scrolldepth": "scroll",
}
LABEL = {
    "rage": "Rage clicks",
    "dead": "Dead clicks",
    "excess": "Excessive scroll",
    "scroll": "Scroll depth",
}
FRICTION = ["rage", "dead", "excess"]


def wavg(df, by=None):
    """Session-weighted average of 'value' (as Clarity averages scroll depth)."""
    w = df["w"] if "w" in df.columns else 1.0
    tmp = df.assign(_vw=df["value"] * w, _w=w)
    if by is None:
        return tmp["_vw"].sum() / tmp["_w"].sum()
    g = tmp.groupby(by)
    return g["_vw"].sum() / g["_w"].sum()
# --------------------------------------------------------------------------- #
# Daily schedule (Windows Task Scheduler, registered by the app itself)
# --------------------------------------------------------------------------- #
TASK_NAME = backend.__name__.replace("_pipeline", "").capitalize() + " Friction Analyzer Daily Fetch"
SCHED_OK = os.name == "nt"


def _schtasks(*args, **kw):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # no console flash
    return subprocess.run(["schtasks", *args], capture_output=True, text=True, timeout=30,
                          creationflags=flags, **kw)


def _launch_command():
    """(program, arguments, working folder) that runs the headless daily fetch."""
    if getattr(sys, "frozen", False):
        return sys.executable, "--daily", APP_DIR
    exe = sys.executable
    quiet = os.path.join(os.path.dirname(exe), "pythonw.exe")   # no console window
    if os.path.exists(quiet):
        exe = quiet
    return exe, f'"{os.path.abspath(__file__)}" --daily', APP_DIR


def schedule_exists():
    if not SCHED_OK:
        return False
    try:
        return _schtasks("/Query", "/TN", TASK_NAME).returncode == 0
    except Exception:
        return False


def schedule_create(hhmm):
    """Register (or replace) the daily task for the current user. Returns (ok, message)."""
    if not SCHED_OK:
        return False, "Scheduling is only available on Windows"
    try:
        hh, mm = (int(x) for x in hhmm.split(":"))
        assert 0 <= hh < 24 and 0 <= mm < 60
    except Exception:
        return False, "Time must look like 09:00"
    program, arguments, workdir = _launch_command()
    xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Fetches the day's Clarity data without opening the app.</Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>{date.today().isoformat()}T{hh:02d}:{mm:02d}:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{xml_escape(program)}</Command>
      <Arguments>{xml_escape(arguments)}</Arguments>
      <WorkingDirectory>{xml_escape(workdir)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""
    import tempfile
    path = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-16") as fh:
            fh.write(xml)
            path = fh.name
        res = _schtasks("/Create", "/TN", TASK_NAME, "/XML", path, "/F")
        if res.returncode != 0:
            return False, (res.stderr or res.stdout or "schtasks failed").strip().splitlines()[0]
        return True, f"Scheduled daily at {hh:02d}:{mm:02d}"
    except Exception as exc:
        return False, str(exc)
    finally:
        if path and os.path.exists(path):
            os.remove(path)


def schedule_delete():
    if not SCHED_OK or not schedule_exists():
        return True, "Not scheduled"
    try:
        res = _schtasks("/Delete", "/TN", TASK_NAME, "/F")
        return res.returncode == 0, "Schedule removed" if res.returncode == 0 else (res.stderr or "failed").strip()
    except Exception as exc:
        return False, str(exc)


THRESHOLD_NAMES = {
    "deadclick": "Dead clicks",
    "rageclick": "Rage clicks",
    "excessivescroll": "Excessive scroll",
}

F = {}          # fonts, filled once the Tk root exists
MPL_FONT = "DejaVu Sans"


def pick_family(root, candidates, default):
    available = {f.lower(): f for f in tkfont.families(root)}
    for name in candidates:
        if name.lower() in available:
            return available[name.lower()]
    return default


def short_url(url, limit=40):
    s = str(url)
    for prefix in ("https://", "http://", "www."):
        if s.startswith(prefix):
            s = s[len(prefix):]
    s = s.rstrip("/") or s
    return s if len(s) <= limit else "…" + s[-(limit - 1):]


def fmt_int(value):
    try:
        return f"{float(value):,.0f}"
    except (TypeError, ValueError):
        return "-"


# --------------------------------------------------------------------------- #
# Small custom widgets
# --------------------------------------------------------------------------- #
class FlatButton(tk.Label):
    KINDS = {
        "primary": dict(bg=C["orange"], fg=C["ink"], hover="#F59F52", press="#D9741F"),
        "secondary": dict(bg=C["raised"], fg=C["white"], hover=C["line"], press=C["blue"]),
        "ghost": dict(bg=C["surface"], fg=C["grey"], hover=C["raised"], press=C["line"]),
    }

    def __init__(self, parent, text, command=None, kind="secondary", padx=16, pady=8, font=None):
        k = self.KINDS[kind]
        super().__init__(parent, text=text, bg=k["bg"], fg=k["fg"], font=font or F["bold"],
                         padx=padx, pady=pady, cursor="hand2")
        self.kind, self.command, self.disabled = kind, command, False
        self.bind("<Enter>", lambda e: self._paint("hover"))
        self.bind("<Leave>", lambda e: self._paint("bg"))
        self.bind("<ButtonPress-1>", lambda e: self._paint("press"))
        self.bind("<ButtonRelease-1>", self._release)

    def _paint(self, state):
        if self.disabled:
            return
        self.configure(bg=self.KINDS[self.kind][state])

    def _release(self, event):
        if self.disabled:
            return
        inside = 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()
        self._paint("hover" if inside else "bg")
        if inside and self.command:
            self.command()

    def set_disabled(self, disabled):
        self.disabled = disabled
        if disabled:
            self.configure(bg=C["raised"], fg=C["atom"], cursor="arrow")
        else:
            k = self.KINDS[self.kind]
            self.configure(bg=k["bg"], fg=k["fg"], cursor="hand2")

    def set_text(self, text):
        self.configure(text=text)


class Segmented(tk.Frame):
    """A row of mutually exclusive options."""

    def __init__(self, parent, options, command=None, initial=0):
        super().__init__(parent, bg=C["line"], padx=1, pady=1)
        self.command, self.index, self.labels = command, initial, []
        for i, text in enumerate(options):
            lbl = tk.Label(self, text=text, font=F["base"], padx=16, pady=7, cursor="hand2")
            lbl.grid(row=0, column=i, padx=(0, 1) if i < len(options) - 1 else 0)
            lbl.bind("<Button-1>", lambda e, i=i: self.select(i))
            self.labels.append(lbl)
        self._paint()

    def _paint(self):
        for i, lbl in enumerate(self.labels):
            on = i == self.index
            lbl.configure(bg=C["blue"] if on else C["surface"],
                          fg=C["white"] if on else C["grey"],
                          font=F["bold"] if on else F["base"])

    def select(self, i, fire=True):
        self.index = i
        self._paint()
        if fire and self.command:
            self.command(i)


class LegendChips(tk.Frame):
    """Legend that doubles as a metric filter: click a chip to hide or show it."""

    def __init__(self, parent, entries, command=None, bg=None):
        super().__init__(parent, bg=bg or C["bg"])
        self.bg, self.command, self.state, self.parts = bg or C["bg"], command, {}, {}
        for entry in entries:
            key, label, color, toggle = entry[:4]
            shape = entry[4] if len(entry) > 4 else "square"
            box = tk.Frame(self, bg=self.bg, cursor="hand2" if toggle else "")
            box.pack(side="left", padx=(0, 16))
            dot = tk.Canvas(box, width=12, height=12, bg=self.bg, highlightthickness=0)
            dot.pack(side="left", padx=(0, 6))
            text = tk.Label(box, text=label, bg=self.bg, fg=C["white"], font=F["base"])
            text.pack(side="left")
            self.state[key] = True
            self.parts[key] = (dot, text, color, shape)
            self._paint(key)
            if toggle:
                for w in (box, dot, text):
                    w.bind("<Button-1>", lambda e, k=key: self.toggle(k))

    def _paint(self, key):
        dot, text, color, shape = self.parts[key]
        on = self.state[key]
        dot.delete("all")
        draw = dot.create_oval if shape == "circle" else dot.create_rectangle
        draw(1, 1, 11, 11, fill=color if on else C["atom"], outline="")
        text.configure(fg=C["white"] if on else C["muted"])

    def toggle(self, key):
        self.state[key] = not self.state[key]
        self._paint(key)
        if self.command:
            self.command()

    def active(self):
        return [k for k, v in self.state.items() if v]


class Card(tk.Frame):
    def __init__(self, parent, title=None, subtitle=None, accent=None):
        super().__init__(parent, bg=C["surface"], highlightbackground=C["line"], highlightthickness=1)
        if accent:
            tk.Frame(self, bg=accent, height=3).pack(fill="x")
        self.head = None
        if title:
            self.head = tk.Frame(self, bg=C["surface"])
            self.head.pack(fill="x", padx=18, pady=(14, 0))
            tk.Label(self.head, text=title, font=F["h2"], bg=C["surface"], fg=C["white"]).pack(side="left")
            if subtitle:
                tk.Label(self.head, text=subtitle, font=F["small"], bg=C["surface"],
                         fg=C["muted"]).pack(side="left", padx=(10, 0), pady=(2, 0))
        self.body = tk.Frame(self, bg=C["surface"])
        self.body.pack(fill="both", expand=True, padx=18, pady=14)


def draw_icon(cv, name, color):
    cv.delete("all")
    if name == "overview":
        for x, y in ((2, 2), (10, 2), (2, 10), (10, 10)):
            cv.create_rectangle(x, y, x + 6, y + 6, fill=color, outline="")
    elif name == "friction":
        for x, top in ((2, 9), (8, 3), (14, 12)):
            cv.create_rectangle(x, top, x + 4, 16, fill=color, outline="")
    elif name == "scroll":
        cv.create_line(9, 2, 9, 15, fill=color, width=2)
        cv.create_line(4, 10, 9, 15, 14, 10, fill=color, width=2)
        cv.create_line(5, 2, 13, 2, fill=color, width=2)
    elif name == "data":
        for y in (3, 8, 13):
            cv.create_rectangle(2, y, 16, y + 3, fill=color, outline="")
    elif name == "settings":
        for y, kx in ((4, 6), (9, 12), (14, 4)):
            cv.create_line(2, y, 16, y, fill=color, width=2)
            cv.create_oval(kx - 2, y - 3, kx + 3, y + 3, fill=color, outline=C["side"], width=2)


class NavItem(tk.Frame):
    def __init__(self, parent, icon, text, command):
        super().__init__(parent, bg=C["side"], cursor="hand2")
        self.icon, self.active, self.command = icon, False, command
        self.bar = tk.Frame(self, bg=C["side"], width=3)
        self.bar.pack(side="left", fill="y")
        self.cv = tk.Canvas(self, width=18, height=18, bg=C["side"], highlightthickness=0)
        self.cv.pack(side="left", padx=(16, 12), pady=11)
        self.lbl = tk.Label(self, text=text, font=F["base"], bg=C["side"], fg=C["grey"], anchor="w")
        self.lbl.pack(side="left", fill="x", expand=True)
        for w in (self, self.cv, self.lbl, self.bar):
            w.bind("<Button-1>", lambda e: self.command())
            w.bind("<Enter>", lambda e: self._paint(hover=True))
            w.bind("<Leave>", lambda e: self._paint(hover=False))
        self._paint()

    def _paint(self, hover=False):
        bg = C["surface"] if self.active else (C["raised"] if hover else C["side"])
        fg = C["white"] if self.active else (C["white"] if hover else C["grey"])
        for w in (self, self.cv, self.lbl):
            w.configure(bg=bg)
        self.bar.configure(bg=C["orange"] if self.active else bg)
        self.lbl.configure(fg=fg, font=F["bold"] if self.active else F["base"])
        draw_icon(self.cv, self.icon, C["orange"] if self.active else fg)

    def set_active(self, active):
        self.active = active
        self._paint()


def draw_spark(cv):
    """Tiny 14-day trend line under each KPI."""
    cv.delete("all")
    w, h = cv.winfo_width(), int(cv.cget("height"))
    if w < 20:
        return
    cv.create_line(0, h - 1, w, h - 1, fill=C["line"])
    vals = getattr(cv, "series", [])
    if len(vals) < 2:
        return
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1.0
    pts = []
    for i, v in enumerate(vals):
        pts += [6 + i * (w - 12) / (len(vals) - 1), (h - 8) - (v - lo) / span * (h - 18)]
    cv.create_line(*pts, fill=cv.color, width=2, capstyle="round", joinstyle="round")
    x, y = pts[-2], pts[-1]
    cv.create_oval(x - 4, y - 4, x + 4, y + 4, fill=cv.color, outline=C["surface"], width=2)


def make_entry(parent, var, width=28, show=None):
    return tk.Entry(parent, textvariable=var, width=width, show=show or "", font=F["base"],
                    bg=C["raised"], fg=C["white"], insertbackground=C["orange"], relief="flat",
                    highlightthickness=1, highlightbackground=C["line"], highlightcolor=C["orange"])


def make_combo(parent, values, width, command=None, value=None):
    box = ttk.Combobox(parent, values=values, state="readonly", width=width, font=F["base"])
    if value is not None:
        box.set(value)
    if command:
        box.bind("<<ComboboxSelected>>", lambda e: command())
    return box


def make_spin(parent, var, lo, hi, width=5, command=None):
    sp = ttk.Spinbox(parent, from_=lo, to=hi, textvariable=var, width=width, font=F["base"],
                     command=command)
    if command:
        sp.bind("<Return>", lambda e: command())
        sp.bind("<FocusOut>", lambda e: command())
    return sp


def small_label(parent, text, bg=None, fg=None):
    return tk.Label(parent, text=text, font=F["small"], bg=bg or C["bg"], fg=fg or C["grey"])


# --------------------------------------------------------------------------- #
# Data layer (reads the CSV files the pipeline writes; never writes to them)
# --------------------------------------------------------------------------- #
class DataStore:
    def __init__(self):
        self._cache = {}

    def _cached(self, path, loader):
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return None
        hit = self._cache.get(path)
        if hit and hit[0] == mtime:
            return hit[1]
        try:
            value = loader(path)
        except Exception:
            value = None
        self._cache[path] = (mtime, value)
        return value

    @staticmethod
    def _load_raw(path):
        df = pd.read_csv(path)
        df.columns = [c.lower() for c in df.columns]
        need = {"date", "metric", "url", "device", "value"}
        if not need.issubset(df.columns):
            return pd.DataFrame()
        df["value"] = pd.to_numeric(df["value"], errors="coerce").fillna(0)
        # sessions behind each value; used to weight scroll depth (1 when unknown, like the pipeline)
        sess = pd.to_numeric(df["sessions"], errors="coerce") if "sessions" in df.columns \
            else pd.Series(0, index=df.index)
        df["w"] = sess.where(sess > 0, 1).fillna(1)
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        df = df.dropna(subset=["date"]).copy()
        df["url"] = df["url"].astype(str)
        df["device"] = df["device"].astype(str)
        norm = df["metric"].map(backend._normalize)
        df["key"] = [KEY_OF.get(n, n) for n in norm]
        return df

    def raw(self, path):
        df = self._cached(path, self._load_raw)
        return df if df is not None else pd.DataFrame()

    def processed(self, path):
        df = self._cached(path, pd.read_csv)
        return df if df is not None else pd.DataFrame()

    @staticmethod
    def window(df, days):
        if df.empty:
            return df
        start = pd.Timestamp.now().normalize() - pd.Timedelta(days=int(days))
        return df[df["date"] >= start]


# --------------------------------------------------------------------------- #
# Charts
# --------------------------------------------------------------------------- #
class Hover:
    """Tooltips for bars and a crosshair for line charts."""

    def __init__(self, panel):
        self.panel = panel
        self.reset()
        panel.canvas.mpl_connect("motion_notify_event", self._move)
        panel.canvas.mpl_connect("figure_leave_event", lambda e: self._hide())

    def reset(self):
        self.items, self.series = [], None
        self.ann = self.vline = self.dots = None

    def add_patch(self, ax, patch, text):
        self.items.append((ax, patch, text))

    def set_series(self, ax, labels, series):
        self.series = (ax, labels, series)
        self.vline = ax.axvline(0, color=C["grey"], lw=1, alpha=0.5, visible=False, zorder=1)
        self.dots = ax.scatter([], [], s=64, zorder=6, edgecolor=C["surface"], linewidth=2)

    def _hide(self):
        changed = False
        for art in (self.ann, self.vline, self.dots):
            if art is not None and art.get_visible():
                art.set_visible(False)
                changed = True
        if changed:
            self.panel.canvas.draw_idle()

    def _tip(self, ax, ev, text):
        width = self.panel.widget.winfo_width() or 1
        height = self.panel.widget.winfo_height() or 1
        right = ev.x > width * 0.6
        top = ev.y > height * 0.78
        offset = (-14 if right else 14, -14 if top else 14)
        if self.ann is None or self.ann.axes is not ax:
            self.ann = ax.annotate(
                text, xy=(ev.xdata, ev.ydata), xytext=offset, textcoords="offset points",
                color=C["white"], fontsize=9, fontfamily=MPL_FONT, zorder=50, annotation_clip=False,
                bbox=dict(boxstyle="round,pad=0.55", fc=C["raised"], ec=C["blue"], lw=1))
            self.ann.set_in_layout(False)
        self.ann.set_text(text)
        self.ann.xy = (ev.xdata, ev.ydata)
        self.ann.xyann = offset
        self.ann.set_ha("right" if right else "left")
        self.ann.set_va("top" if top else "bottom")
        self.ann.set_visible(True)

    def _move(self, ev):
        if ev.inaxes is None or ev.xdata is None:
            return self._hide()
        if self.series:
            ax, labels, series = self.series
            if ev.inaxes is not ax:
                return self._hide()
            i = int(round(ev.xdata))
            if i < 0 or i >= len(labels):
                return self._hide()
            lines = [labels[i]] + [f"{name}   {vals[i]:,.1f}".rstrip("0").rstrip(".")
                                   for name, _, vals in series]
            self.vline.set_xdata([i, i])
            self.vline.set_visible(True)
            self.dots.set_offsets(np.column_stack([[i] * len(series), [s[2][i] for s in series]]))
            self.dots.set_facecolor([s[1] for s in series])
            self.dots.set_visible(True)
            self._tip(ax, ev, "\n".join(lines))
            return self.panel.canvas.draw_idle()
        for ax, patch, text in self.items:
            if ax is ev.inaxes and patch.contains(ev)[0]:
                self._tip(ax, ev, text)
                return self.panel.canvas.draw_idle()
        self._hide()


class ChartPanel(tk.Frame):
    def __init__(self, parent):
        super().__init__(parent, bg=C["surface"], highlightbackground=C["line"], highlightthickness=1)
        self.fig = Figure(figsize=(8, 5), dpi=100, facecolor=C["surface"], layout="constrained")
        self.canvas = FigureCanvasTkAgg(self.fig, master=self)
        self.widget = self.canvas.get_tk_widget()
        self.widget.configure(bg=C["surface"], highlightthickness=0)
        self.widget.pack(fill="both", expand=True, padx=6, pady=6)
        self.hover = Hover(self)

    def axes(self, title=None):
        self.fig.clear()
        self.hover.reset()
        ax = self.fig.add_subplot(111)
        ax.set_facecolor(C["surface"])
        for spine in ax.spines.values():
            spine.set_visible(False)
        ax.tick_params(colors=C["grey"], labelsize=9, length=0, pad=6)
        try:
            ax.tick_params(axis="both", labelfontfamily=MPL_FONT)
        except Exception:
            pass
        ax.set_axisbelow(True)
        if title:
            ax.set_title(title, loc="left", color=C["white"], fontsize=12, fontweight="bold",
                         fontfamily=MPL_FONT, pad=14)
        return ax

    def grid(self, ax, axis):
        ax.grid(True, axis=axis, color=C["atom"], alpha=0.35, linewidth=0.8)

    def message(self, title, sub=""):
        self.fig.clear()
        self.hover.reset()
        self.fig.text(0.5, 0.56, title, ha="center", va="center", color=C["white"], fontsize=15,
                      fontweight="bold", fontfamily=MPL_FONT)
        self.fig.text(0.5, 0.47, sub, ha="center", va="center", color=C["grey"], fontsize=10,
                      fontfamily=MPL_FONT)
        self.canvas.draw_idle()

    def save(self, path):
        self.fig.savefig(path, dpi=160, facecolor=C["surface"])


def style_labels(labels, color=None):
    for lbl in labels:
        lbl.set_fontfamily(MPL_FONT)
        if color:
            lbl.set_color(color)


# --------------------------------------------------------------------------- #
# Pages
# --------------------------------------------------------------------------- #
class GraphPage(tk.Frame):
    """Shared layout for the two chart tabs."""

    WINDOWS = ["Last 7 days", "Last 14 days", "Last 30 days", "Last 90 days"]

    def __init__(self, app, parent, views, save_name):
        super().__init__(parent, bg=C["bg"])
        self.app, self.save_name = app, save_name
        top = tk.Frame(self, bg=C["bg"])
        top.pack(fill="x")
        self.view = Segmented(top, views, command=lambda i: self.refresh())
        self.view.pack(side="left")
        FlatButton(top, "Save image", self.save_image, kind="secondary", padx=14, pady=6,
                   font=F["base"]).pack(side="right")
        self.filters = tk.Frame(self, bg=C["bg"])
        self.filters.pack(fill="x", pady=(12, 8))
        self.legend_row = tk.Frame(self, bg=C["bg"])
        self.legend_row.pack(fill="x", pady=(0, 10))
        self.window_box = make_combo(self.filters, self.WINDOWS, 12, self.refresh, "Last 30 days")
        self.device_box = make_combo(self.filters, ["All devices"], 12, self.refresh, "All devices")
        self.top_var = tk.StringVar(value="12")
        self.build_filters()
        self.panel = ChartPanel(self)
        self.panel.pack(fill="both", expand=True)

    # -- filter helpers -------------------------------------------------------
    def add_filter(self, label, widget):
        small_label(self.filters, label).pack(side="left", padx=(0, 6))
        widget.pack(side="left", padx=(0, 18))

    def build_filters(self):
        self.add_filter("Window", self.window_box)
        self.add_filter("Device", self.device_box)

    def days(self):
        digits = "".join(ch for ch in self.window_box.get() if ch.isdigit())
        return int(digits) if digits else 30

    def top_n(self):
        try:
            return max(3, min(30, int(self.top_var.get())))
        except ValueError:
            return 12

    def device(self):
        value = self.device_box.get()
        return None if value == "All devices" else value

    def sync_devices(self, df):
        names = sorted(df["device"].unique()) if not df.empty else []
        values = ["All devices"] + names
        if list(self.device_box["values"]) != values:
            self.device_box["values"] = values
            if self.device_box.get() not in values:
                self.device_box.set("All devices")

    # -- shared flow ----------------------------------------------------------
    def on_show(self):
        self.refresh()

    def refresh(self):
        cfg = self.app.get_cfg()
        df = self.app.store.raw(cfg["raw_csv"])
        self.sync_devices(df)
        if self.wants_data() and df.empty:
            return self.panel.message(
                "No data yet",
                "Run the pipeline (top right) to pull Clarity data, or point Settings at an existing CSV.")
        if not df.empty:
            df = self.app.store.window(df, self.days())
            if self.device():
                df = df[df["device"] == self.device()]
        self.render(df, cfg)
        self.panel.canvas.draw_idle()

    def wants_data(self):
        return True

    def render(self, df, cfg):
        raise NotImplementedError

    def save_image(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".png", initialfile=self.save_name,
            filetypes=[("PNG image", "*.png")])
        if path:
            self.panel.save(path)
            self.app.toast("Chart saved")


class FrictionPage(GraphPage):
    def __init__(self, app, parent):
        super().__init__(app, parent, ["Top pages", "Trend", "Devices", "Pipeline report"],
                         "friction_metrics.png")

    def build_filters(self):
        super().build_filters()
        self.add_filter("Pages", make_spin(self.filters, self.top_var, 3, 30, 4, self.refresh))
        entries = [(k, LABEL[k], CHART[k], True) for k in FRICTION]
        entries.append(("flag", "Page over threshold", C["orange"], False, "circle"))
        self.chips = LegendChips(self.legend_row, entries, self.refresh)
        self.chips.pack(side="left")
        small_label(self.legend_row, "Click a metric to hide or show it").pack(side="left", padx=(8, 0))

    def wants_data(self):
        return self.view.index != 3

    def render(self, df, cfg):
        if self.view.index == 3:
            return self.draw_report(cfg)
        keys = [k for k in self.chips.active() if k in FRICTION]
        if not keys:
            return self.panel.message("Pick at least one metric", "Click a metric in the legend to show it again.")
        d = df[df["key"].isin(keys)]
        if d.empty:
            return self.panel.message("Nothing in this window",
                                      "No rage clicks, dead clicks or excessive scroll for these filters.")
        (self.draw_pages, self.draw_trend, self.draw_devices)[self.view.index](d, keys)

    # -- views ----------------------------------------------------------------
    def draw_pages(self, d, keys):
        pv = d.pivot_table(index="url", columns="key", values="value", aggfunc="sum").fillna(0)
        keys = [k for k in keys if k in pv.columns]
        pv["_total"] = pv[keys].sum(axis=1)
        top = pv.sort_values("_total", ascending=False).head(self.top_n()).iloc[::-1]
        flagged = self.app.flagged_urls()
        ax = self.panel.axes("Top pages by sessions with friction")
        n = len(keys)
        h = 0.84 / n
        for i, k in enumerate(keys):
            ys = np.arange(len(top)) + ((n - 1) / 2 - i) * h
            bars = ax.barh(ys, top[k].values, height=h * 0.88, color=CHART[k],
                           edgecolor=C["surface"], linewidth=1.2)
            for url, val, bar in zip(top.index, top[k].values, bars):
                self.panel.hover.add_patch(ax, bar, f"{LABEL[k]}: {val:,.0f} session{'s' if val != 1 else ''}\n{url}")
        ax.set_yticks(range(len(top)))
        ax.set_yticklabels([("● " if u in flagged else "") + short_url(u) for u in top.index])
        for lbl, u in zip(ax.get_yticklabels(), top.index):
            style_labels([lbl], C["orange"] if u in flagged else C["white"])
        ax.set_ylim(-0.6, len(top) - 0.4)
        ax.xaxis.set_major_locator(MaxNLocator(integer=True))
        style_labels(ax.get_xticklabels())
        self.panel.grid(ax, "x")

    def draw_trend(self, d, keys):
        g = (d.groupby([d["date"].dt.normalize(), "key"])["value"].sum()
             .unstack("key").fillna(0).sort_index())
        keys = [k for k in keys if k in g.columns]
        xs = np.arange(len(g))
        labels = [x.strftime("%d %b %Y") for x in g.index]
        ax = self.panel.axes("Sessions with friction per day")
        series = []
        for k in keys:
            ax.plot(xs, g[k].values, color=CHART[k], lw=2, marker="o", ms=7, mec=C["surface"],
                    mew=1.5, solid_capstyle="round", zorder=3)
            series.append((LABEL[k], CHART[k], g[k].values))
        step = max(1, math.ceil(len(xs) / 8))
        ax.set_xticks(xs[::step])
        ax.set_xticklabels([x.strftime("%d %b") for x in g.index][::step])
        ax.set_xlim(-0.5, max(len(xs) - 0.5, 0.5))
        ax.set_ylim(bottom=0)
        ax.yaxis.set_major_locator(MaxNLocator(integer=True))
        style_labels(ax.get_xticklabels())
        style_labels(ax.get_yticklabels())
        self.panel.grid(ax, "y")
        self.panel.hover.set_series(ax, labels, series)
        if len(xs) == 1:
            ax.text(0.5, 0.92, "Only one day stored so far. The trend fills in as you run the pipeline each day.",
                    transform=ax.transAxes, ha="center", color=C["grey"], fontsize=9.5, fontfamily=MPL_FONT)

    def draw_devices(self, d, keys):
        pv = d.pivot_table(index="device", columns="key", values="value", aggfunc="sum").fillna(0)
        keys = [k for k in keys if k in pv.columns]
        pv = pv.loc[pv[keys].sum(axis=1).sort_values(ascending=False).index]
        ax = self.panel.axes("Sessions with friction by device")
        n = len(keys)
        w = 0.8 / n
        for i, k in enumerate(keys):
            xs = np.arange(len(pv)) + (i - (n - 1) / 2) * w
            bars = ax.bar(xs, pv[k].values, width=w * 0.88, color=CHART[k],
                          edgecolor=C["surface"], linewidth=1.2)
            for dev, val, bar in zip(pv.index, pv[k].values, bars):
                self.panel.hover.add_patch(ax, bar, f"{LABEL[k]}: {val:,.0f} session{'s' if val != 1 else ''}\n{dev}")
        ax.set_xticks(range(len(pv)))
        ax.set_xticklabels(list(pv.index))
        ax.yaxis.set_major_locator(MaxNLocator(integer=True))
        style_labels(ax.get_xticklabels(), C["white"])
        style_labels(ax.get_yticklabels())
        self.panel.grid(ax, "y")

    def draw_report(self, cfg):
        path = cfg["heatmap_png"]
        if not os.path.exists(path):
            return self.panel.message("No exported chart yet",
                                      "The pipeline saves its own chart here after each analysis run.")
        ax = self.panel.axes("Chart exported by the pipeline")
        ax.imshow(matplotlib.image.imread(path))
        ax.axis("off")


class ScrollPage(GraphPage):
    def __init__(self, app, parent):
        super().__init__(app, parent, ["By page", "By device", "Trend"], "scroll_depth.png")

    def build_filters(self):
        super().build_filters()
        self.add_filter("Pages", make_spin(self.filters, self.top_var, 3, 30, 4, self.refresh))
        self.sort_box = make_combo(self.filters, ["Deepest first", "Shallowest first"], 13,
                                   self.refresh, "Deepest first")
        self.add_filter("Sort", self.sort_box)
        self.thr_var = tk.StringVar(value="50")
        self.add_filter("Shallow below %", make_spin(self.filters, self.thr_var, 5, 95, 4, self.refresh))
        entries = [("ok", "At or past the line", CHART["scroll_ok"], False),
                   ("low", "Short of the line", CHART["scroll_low"], False)]
        LegendChips(self.legend_row, entries, None).pack(side="left")
        small_label(self.legend_row, "Dashed line is the shallow limit; the solid line is the overall average").pack(
            side="left", padx=(8, 0))

    def threshold(self):
        try:
            return max(5, min(95, int(self.thr_var.get())))
        except ValueError:
            return 50

    def render(self, df, cfg):
        s = df[df["key"] == "scroll"]
        if s.empty:
            return self.panel.message(
                "No scroll depth data in this window",
                "Scroll depth rows appear after a run that returns the ScrollDepth metric.")
        (self.draw_pages, self.draw_devices, self.draw_trend)[self.view.index](s)

    @staticmethod
    def pct(ax, axis="x"):
        fmt = FuncFormatter(lambda v, _: f"{v:g}%")
        (ax.xaxis if axis == "x" else ax.yaxis).set_major_formatter(fmt)

    def bars(self, s, group, title, tip_name, label_fn):
        thr = self.threshold()
        g = pd.DataFrame({"mean": wavg(s, group), "count": s.groupby(group)["value"].count()})
        g = g.sort_values("mean", ascending=self.sort_box.get() == "Shallowest first")
        if group == "url":
            g = g.head(self.top_n())
        g = g.iloc[::-1]
        ax = self.panel.axes(title)
        vals = g["mean"].values
        colors = [CHART["scroll_ok"] if v >= thr else CHART["scroll_low"] for v in vals]
        ys = np.arange(len(g))
        bars = ax.barh(ys, vals, height=0.62, color=colors, edgecolor=C["surface"], linewidth=1.2, zorder=3)
        top = max(100.0, float(vals.max()) * 1.08)
        for y, v, cnt, name, bar in zip(ys, vals, g["count"].values, g.index, bars):
            # value sits inside the bar end so it never collides with the reference lines
            ax.text(v - top * 0.012, y, f"{v:.0f}%", ha="right", va="center", fontsize=9.5,
                    fontweight="bold", fontfamily=MPL_FONT, zorder=4,
                    color=C["white"] if v >= thr else C["ink"])
            self.panel.hover.add_patch(ax, bar, f"{name}\nAverage depth {v:.1f}%\n{cnt:,} records")
        mean = wavg(s)
        ax.axvline(thr, color=C["grey"], lw=1.2, ls=(0, (4, 3)), zorder=2)
        ax.axvline(mean, color=C["white"], lw=1.2, alpha=0.7, zorder=2)
        ax.text(1.0, 1.035, f"dashed: {thr}% limit    solid: average {mean:.0f}%", transform=ax.transAxes,
                ha="right", color=C["grey"], fontsize=9, fontfamily=MPL_FONT)
        ax.set_yticks(ys)
        ax.set_yticklabels([label_fn(n) for n in g.index])
        ax.set_ylim(-0.6, len(g) - 0.4)
        ax.set_xlim(0, top)
        self.pct(ax)
        style_labels(ax.get_yticklabels(), C["white"])
        style_labels(ax.get_xticklabels())
        self.panel.grid(ax, "x")

    def draw_pages(self, s):
        self.bars(s, "url", "Average scroll depth by page", "page", short_url)

    def draw_devices(self, s):
        self.bars(s, "device", "Average scroll depth by device", "device", str)

    def draw_trend(self, s):
        thr = self.threshold()
        g = wavg(s, s["date"].dt.normalize()).sort_index()
        xs = np.arange(len(g))
        labels = [x.strftime("%d %b %Y") for x in g.index]
        ax = self.panel.axes("Average scroll depth per day")
        ax.axhline(thr, color=C["grey"], lw=1.2, ls=(0, (4, 3)), zorder=1)
        ax.plot(xs, g.values, color=CHART["scroll_ok"], lw=2, marker="o", ms=7, mec=C["surface"],
                mew=1.5, zorder=3)
        step = max(1, math.ceil(len(xs) / 8))
        ax.set_xticks(xs[::step])
        ax.set_xticklabels([x.strftime("%d %b") for x in g.index][::step])
        ax.set_xlim(-0.5, max(len(xs) - 0.5, 0.5))
        ax.set_ylim(0, 100)
        self.pct(ax, "y")
        style_labels(ax.get_xticklabels())
        style_labels(ax.get_yticklabels())
        self.panel.grid(ax, "y")
        self.panel.hover.set_series(ax, labels, [("Average depth", CHART["scroll_ok"], g.values)])
        ax.text(1.0, 1.035, f"dashed: {thr}% limit", transform=ax.transAxes, ha="right",
                color=C["grey"], fontsize=9, fontfamily=MPL_FONT)
        if len(xs) == 1:
            ax.text(0.5, 0.92, "Only one day stored so far. The trend fills in as you run the pipeline each day.",
                    transform=ax.transAxes, ha="center", color=C["grey"], fontsize=9.5, fontfamily=MPL_FONT)


class OverviewPage(tk.Frame):
    def __init__(self, app, parent):
        super().__init__(parent, bg=C["bg"])
        self.app = app
        self.shown, self.anim = 0.0, None
        for col in (1, 2, 3, 4):
            self.grid_columnconfigure(col, weight=1, uniform="kpi")
        self.grid_columnconfigure(0, minsize=270)
        self.grid_rowconfigure(1, weight=1)

        # hero: share of pages over threshold
        self.hero = Card(self, "Pages flagged", "last 30 days")
        self.hero.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        self.donut = tk.Canvas(self.hero.body, width=190, height=176, bg=C["surface"], highlightthickness=0)
        self.donut.pack()

        self.kpis = {}
        for col, key in enumerate(["rage", "dead", "excess", "scroll"], start=1):
            card = Card(self, accent=CHART[key] if key != "scroll" else CHART["scroll_ok"])
            card.grid(row=0, column=col, sticky="nsew", padx=(0, 14 if col < 4 else 0))
            tk.Label(card.body, text=LABEL[key], font=F["base"], bg=C["surface"], fg=C["grey"]).pack(anchor="w")
            value = tk.Label(card.body, text="-", font=F["kpi"], bg=C["surface"], fg=C["white"])
            value.pack(anchor="w", pady=(10, 2))
            sub = tk.Label(card.body, text="", font=F["small"], bg=C["surface"], fg=C["muted"])
            sub.pack(anchor="w")
            spark = tk.Canvas(card.body, height=44, bg=C["surface"], highlightthickness=0)
            spark.pack(fill="x", pady=(12, 0))
            spark.series = []
            spark.color = CHART.get(key, CHART["scroll_ok"])
            spark.bind("<Configure>", lambda e, cv=spark: draw_spark(cv))
            self.kpis[key] = (value, sub, spark)

        # pages to look at first
        self.list_card = Card(self, "Pages to look at first", "sessions with rage clicks, dead clicks or excessive scroll")
        self.list_card.grid(row=1, column=0, columnspan=3, sticky="nsew", padx=(0, 14), pady=(14, 0))
        self.list_body = self.list_card.body

        # activity log
        self.log_card = Card(self, "Activity")
        self.log_card.grid(row=1, column=3, columnspan=2, sticky="nsew", pady=(14, 0))
        bar = tk.Frame(self.log_card.head, bg=C["surface"])
        bar.pack(side="right")
        FlatButton(bar, "Fetch only", lambda: app.run("fetch"), "ghost", 10, 3, F["small"]).pack(side="left", padx=(0, 4))
        FlatButton(bar, "Re-analyse", lambda: app.run("analyse"), "ghost", 10, 3, F["small"]).pack(side="left", padx=(0, 4))
        FlatButton(bar, "Clear", self.clear_log, "ghost", 10, 3, F["small"]).pack(side="left")
        wrap = tk.Frame(self.log_card.body, bg=C["bg"])
        wrap.pack(fill="both", expand=True)
        self.log = tk.Text(wrap, bg=C["bg"], fg=C["grey"], font=F["mono"], relief="flat", wrap="word",
                           highlightthickness=0, padx=12, pady=10, state="disabled", height=10, width=40,
                           insertbackground=C["orange"], selectbackground=C["blue"])
        sb = ttk.Scrollbar(wrap, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)
        for tag, color in (("ts", C["muted"]), ("ok", "#8FB0FF"), ("warn", C["orange"]),
                           ("info", C["grey"]), ("head", C["white"])):
            self.log.tag_configure(tag, foreground=color)
        self.log.tag_configure("head", font=F["mono_b"])

    # -- activity log -----------------------------------------------------------
    def add_log(self, line):
        tag = "info"
        if line.startswith("[SUCCESS]"):
            tag = "ok"
        elif line.startswith(("[ERROR]", "[WARNING]")):
            tag = "warn"
        elif line.startswith("["):
            tag = "head" if line[1:2].isdigit() else "info"
        self.log.configure(state="normal")
        self.log.insert("end", datetime.now().strftime("%H:%M:%S  "), "ts")
        self.log.insert("end", line + "\n", tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    def clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    # -- data ---------------------------------------------------------------------
    def on_show(self):
        self.refresh()

    def refresh(self):
        cfg = self.app.get_cfg()
        df = self.app.store.window(self.app.store.raw(cfg["raw_csv"]), 30)
        flagged = self.app.flagged_urls()
        for key in ("rage", "dead", "excess", "scroll"):
            value, sub, spark = self.kpis[key]
            part = df[df["key"] == key] if not df.empty else df
            if part.empty:
                value.configure(text="-")
                sub.configure(text="no records yet")
                spark.series = []
            else:
                daily = part.groupby(part["date"].dt.normalize())["value"]
                if key == "scroll":
                    value.configure(text=f"{wavg(part):.0f}%")
                    sub.configure(text="average, weighted by sessions")
                    spark.series = list(wavg(part, part["date"].dt.normalize()).sort_index().tail(14))
                else:
                    value.configure(text=fmt_int(part["value"].sum()))
                    n_pages = part["url"].nunique()
                    sub.configure(text=f"sessions, across {n_pages:,} page{'s' if n_pages != 1 else ''}")
                    spark.series = list(daily.sum().sort_index().tail(14))
            draw_spark(spark)
        urls = set(df["url"]) if not df.empty else set()
        total = len(urls)
        in_window = len(flagged & urls)
        self.animate(in_window, total)
        self.fill_list(df, flagged)

    def animate(self, flagged, total):
        target = flagged / total if total else 0.0
        start = self.shown
        if self.anim:
            self.after_cancel(self.anim)

        def step(i):
            t = 1 - (1 - i / 16) ** 3
            self.shown = start + (target - start) * t
            self.draw_donut(flagged, total)
            self.anim = self.after(16, lambda: step(i + 1)) if i < 16 else None
        step(0)

    def draw_donut(self, flagged, total):
        cv = self.donut
        cv.delete("all")
        cx, cy, r = 95, 88, 70
        box = (cx - r, cy - r, cx + r, cy + r)
        cv.create_oval(*box, outline=C["line"], width=14)       # full ring (an almost-360 degree arc vanishes on Windows)
        if self.shown >= 0.999:
            cv.create_oval(*box, outline=C["orange"], width=14)
        elif self.shown > 0.002:
            cv.create_arc(*box, start=90, extent=-360 * self.shown, style="arc",
                          outline=C["orange"], width=14)
        cv.create_text(cx, cy - 8, text=str(flagged) if total else "-", fill=C["white"], font=F["kpi"])
        cv.create_text(cx, cy + 22, text=(f"of {total:,} page{'s' if total != 1 else ''}") if total else "no data yet",
                       fill=C["grey"], font=F["small"])

    def fill_list(self, df, flagged):
        for child in self.list_body.winfo_children():
            child.destroy()
        d = df[df["key"].isin(FRICTION)] if not df.empty else df
        if d.empty:
            tk.Label(self.list_body, text="Nothing to rank yet.\nRun the pipeline to pull today's Clarity data.",
                     font=F["base"], bg=C["surface"], fg=C["grey"], justify="left").pack(anchor="w", pady=6)
            FlatButton(self.list_body, "Run pipeline", self.app.run, "primary").pack(anchor="w", pady=8)
            return
        pv = d.pivot_table(index="url", columns="key", values="value", aggfunc="sum").fillna(0)
        for k in FRICTION:
            if k not in pv.columns:
                pv[k] = 0.0
        pv["_t"] = pv[FRICTION].sum(axis=1)
        if float(pv["_t"].max()) == 0:
            n = len(pv)
            tk.Label(self.list_body,
                     text=f"No friction recorded.\nNone of the {n} page{'s' if n != 1 else ''} had a rage click, "
                          "dead click or excessive scroll in the last 30 days.",
                     font=F["base"], bg=C["surface"], fg=C["grey"], justify="left").pack(anchor="w", pady=6)
            return
        top = pv.sort_values("_t", ascending=False).head(10)
        biggest = max(float(top["_t"].max()), 1.0)
        for url, row in top.iterrows():
            line = tk.Frame(self.list_body, bg=C["surface"])
            line.pack(fill="x", pady=4)
            is_flag = url in flagged
            dot = tk.Canvas(line, width=10, height=10, bg=C["surface"], highlightthickness=0)
            dot.create_oval(1, 1, 9, 9, fill=C["orange"] if is_flag else C["atom"], outline="")
            dot.pack(side="left", padx=(0, 10))
            tk.Label(line, text=short_url(url, 46), font=F["base"], bg=C["surface"],
                     fg=C["white"] if is_flag else C["grey"], anchor="w").pack(side="left")
            tk.Label(line, text=fmt_int(row["_t"]), font=F["bold"], bg=C["surface"], fg=C["white"],
                     width=7, anchor="e").pack(side="right")
            bar = tk.Canvas(line, width=170, height=8, bg=C["surface"], highlightthickness=0)
            bar.pack(side="right", padx=(0, 10))
            x = 0.0
            for k in FRICTION:
                w = row[k] / biggest * 170
                if w > 0:
                    bar.create_rectangle(x, 0, x + w, 8, fill=CHART[k], width=0)
                    x += w + 1
        legend = tk.Frame(self.list_body, bg=C["surface"])
        legend.pack(fill="x", pady=(12, 0))
        LegendChips(legend, [(k, LABEL[k], CHART[k], False) for k in FRICTION]
                    + [("f", "Page over threshold", C["orange"], False, "circle")], None,
                    C["surface"]).pack(side="left")


class DataPage(tk.Frame):
    LIMIT = 4000

    def __init__(self, app, parent):
        super().__init__(parent, bg=C["bg"])
        self.app, self.sort_col, self.sort_desc = app, None, False
        top = tk.Frame(self, bg=C["bg"])
        top.pack(fill="x", pady=(0, 12))
        self.which = Segmented(top, ["Processed matrix", "Raw records"], lambda i: self.refresh())
        self.which.pack(side="left")
        self.search = tk.StringVar()
        entry = make_entry(top, self.search, 30)
        entry.pack(side="left", padx=(16, 0), ipady=5)
        self.search.trace_add("write", lambda *a: self.refresh())
        small_label(top, "Type to filter rows").pack(side="left", padx=10)
        self.count = small_label(top, "")
        self.count.pack(side="right")
        holder = tk.Frame(self, bg=C["surface"], highlightbackground=C["line"], highlightthickness=1)
        holder.pack(fill="both", expand=True)
        holder.grid_rowconfigure(0, weight=1)
        holder.grid_columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(holder, show="headings", selectmode="browse")
        vsb = ttk.Scrollbar(holder, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(holder, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        self.tree.tag_configure("odd", background=C["surface"])
        self.tree.tag_configure("even", background="#162833")
        self.tree.tag_configure("flag", foreground=C["orange"])

    def on_show(self):
        self.refresh()

    def frame(self):
        cfg = self.app.get_cfg()
        if self.which.index == 0:
            df = self.app.store.processed(cfg["processed_csv"])
            return df.copy()
        df = self.app.store.raw(cfg["raw_csv"])
        if df.empty:
            return df
        out = df[["date", "metric", "url", "device", "value"]].copy()
        out["date"] = out["date"].dt.strftime("%Y-%m-%d")
        return out.sort_values("date", ascending=False)

    def refresh(self):
        df = self.frame()
        self.tree.delete(*self.tree.get_children())
        if df.empty:
            self.tree.configure(columns=("note",))
            self.tree.heading("note", text="Nothing here yet - run the pipeline from the top right")
            self.tree.column("note", width=520, anchor="w")
            self.count.configure(text="0 rows")
            return
        q = self.search.get().strip().lower()
        if q:
            hay = df.astype(str).agg(" ".join, axis=1).str.lower()
            df = df[hay.str.contains(q, regex=False)]
        if self.sort_col in df.columns:
            df = df.sort_values(self.sort_col, ascending=not self.sort_desc, kind="stable")
        cols = [str(c) for c in df.columns]
        self.tree.configure(columns=cols)
        for c in cols:
            numeric = pd.api.types.is_numeric_dtype(df[c])
            self.tree.heading(c, text=c, command=lambda c=c: self.sort_by(c), anchor="w")
            width = 360 if c == "url" else (190 if c == "metric" else 140)
            self.tree.column(c, width=width, minwidth=80, anchor="e" if numeric else "w", stretch=False)
        flag_idx = cols.index("is_high_friction") if "is_high_friction" in cols else None
        shown = 0
        for i, row in enumerate(df.itertuples(index=False)):
            if i >= self.LIMIT:
                break
            vals = [(f"{v:,.0f}" if float(v).is_integer() else f"{v:,.1f}") if isinstance(v, float) else v
                    for v in row]
            tags = ["even" if i % 2 else "odd"]
            if flag_idx is not None and str(row[flag_idx]).lower() == "true":
                tags.append("flag")
            self.tree.insert("", "end", values=vals, tags=tags)
            shown += 1
        extra = f" (showing first {self.LIMIT:,})" if len(df) > self.LIMIT else ""
        self.count.configure(text=f"{len(df):,} rows{extra}")

    def sort_by(self, col):
        self.sort_desc = (not self.sort_desc) if self.sort_col == col else False
        self.sort_col = col
        self.refresh()


class SettingsPage(tk.Frame):
    def __init__(self, app, parent, saved):
        super().__init__(parent, bg=C["bg"])
        self.app = app
        saved = saved or {}
        self.raw = tk.StringVar(value=saved.get("raw_csv", "data_raw.csv"))
        self.processed = tk.StringVar(value=saved.get("processed_csv", "data_processed.csv"))
        self.png = tk.StringVar(value=saved.get("heatmap_png", "url_heatmap.png"))
        self.dims = tk.StringVar(value=saved.get("dimensions", "Url, Device"))
        self.auto = tk.BooleanVar(value=bool(saved.get("auto_fetch", True)))
        self.sched = tk.BooleanVar(value=bool(saved.get("sched", False)) and SCHED_OK)
        self.sched_time = tk.StringVar(value=saved.get("sched_time", "09:00"))
        self.sched_msg = tk.StringVar(value="")
        thresholds = dict(backend.DEFAULT_THRESHOLDS)
        thresholds.update({k: v for k, v in saved.get("thresholds", {}).items() if k in thresholds})
        self.thr = {k: tk.StringVar(value=str(v)) for k, v in thresholds.items()}
        self.token = tk.StringVar()
        self.grid_columnconfigure(0, weight=3, uniform="s")
        self.grid_columnconfigure(1, weight=2, uniform="s")

        files = Card(self, "Files", "where the pipeline reads and writes")
        files.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        for label, var, kind in (("Raw records (CSV)", self.raw, "csv"),
                                 ("Processed matrix (CSV)", self.processed, "csv"),
                                 ("Exported chart (PNG)", self.png, "png")):
            row = tk.Frame(files.body, bg=C["surface"])
            row.pack(fill="x", pady=5)
            tk.Label(row, text=label, width=22, anchor="w", font=F["base"], bg=C["surface"], fg=C["grey"]).pack(side="left")
            make_entry(row, var, 34).pack(side="left", fill="x", expand=True, ipady=5)
            FlatButton(row, "Browse", lambda v=var, k=kind: self.browse(v, k), "secondary", 12, 5,
                       F["small"]).pack(side="left", padx=(8, 0))

        limits = Card(self, "Friction thresholds", "a page is flagged at or above these totals")
        limits.grid(row=0, column=1, sticky="nsew")
        for key, var in self.thr.items():
            row = tk.Frame(limits.body, bg=C["surface"])
            row.pack(fill="x", pady=5)
            tk.Label(row, text=THRESHOLD_NAMES.get(key, key), width=18, anchor="w", font=F["base"],
                     bg=C["surface"], fg=C["grey"]).pack(side="left")
            make_spin(row, var, 0, 100000, 7).pack(side="left")
        tk.Label(limits.body, text="Totals are summed over the last 30 days of stored data.", font=F["small"],
                 bg=C["surface"], fg=C["muted"]).pack(anchor="w", pady=(8, 0))

        data = Card(self, "Clarity request", "dimensions to break the data down by")
        data.grid(row=1, column=0, sticky="nsew", padx=(0, 14), pady=(14, 0))
        row = tk.Frame(data.body, bg=C["surface"])
        row.pack(fill="x", pady=5)
        tk.Label(row, text="Dimensions", width=22, anchor="w", font=F["base"], bg=C["surface"], fg=C["grey"]).pack(side="left")
        make_entry(row, self.dims, 34).pack(side="left", fill="x", expand=True, ipady=5)
        tk.Label(data.body, text="Comma separated. Keep Url and Device so the charts can split by page and device.\n"
                                 "Clarity accepts up to three; only the first three are sent.",
                 font=F["small"], bg=C["surface"], fg=C["muted"], justify="left").pack(anchor="w", pady=(6, 0))
        tk.Checkbutton(data.body, text="Fetch new data when the app opens (once a day)", variable=self.auto,
                       font=F["base"], bg=C["surface"], fg=C["white"], activebackground=C["surface"],
                       activeforeground=C["white"], selectcolor=C["raised"], highlightthickness=0, bd=0,
                       cursor="hand2", anchor="w").pack(anchor="w", pady=(16, 0))
        tk.Label(data.body, text="Skipped when today's data is already stored or no API token is set.\n"
                                 "Each fetch uses one of Clarity's 10 daily requests.",
                 font=F["small"], bg=C["surface"], fg=C["muted"], justify="left").pack(anchor="w", pady=(4, 0))

        sched_row = tk.Frame(data.body, bg=C["surface"])
        sched_row.pack(fill="x", pady=(14, 0))
        self.sched_chk = tk.Checkbutton(
            sched_row, text="Also fetch every day at", variable=self.sched, font=F["base"], bg=C["surface"],
            fg=C["white"], activebackground=C["surface"], activeforeground=C["white"], selectcolor=C["raised"],
            highlightthickness=0, bd=0, cursor="hand2", anchor="w",
            state="normal" if SCHED_OK else "disabled")
        self.sched_chk.pack(side="left")
        make_entry(sched_row, self.sched_time, 6).pack(side="left", padx=(8, 0), ipady=3)
        tk.Label(data.body, textvariable=self.sched_msg, font=F["small"], bg=C["surface"], fg=C["orange"],
                 justify="left", wraplength=520).pack(anchor="w", pady=(4, 0))
        tk.Label(data.body, text=("Works even when the app is closed (the computer must be on; a missed run "
                                  "happens when it next wakes). Applied when you press Save settings."
                                  if SCHED_OK else "Daily scheduling is only available on Windows."),
                 font=F["small"], bg=C["surface"], fg=C["muted"], justify="left", wraplength=520).pack(anchor="w", pady=(2, 0))

        auth = Card(self, "API token", "never saved in the settings file")
        auth.grid(row=1, column=1, sticky="nsew", pady=(14, 0))
        row = tk.Frame(auth.body, bg=C["surface"])
        row.pack(fill="x", pady=5)
        self.token_entry = make_entry(row, self.token, 24, show="•")
        self.token_entry.pack(side="left", fill="x", expand=True, ipady=5)
        self.token.trace_add("write", lambda *a: app.update_token_status())
        self.show_btn = FlatButton(row, "Show", self.toggle_token, "secondary", 12, 5, F["small"])
        self.show_btn.pack(side="left", padx=(8, 0))
        tk.Label(auth.body, text="Leave blank to use the CLARITY_API_TOKEN environment variable or token.txt.",
                 font=F["small"], bg=C["surface"], fg=C["muted"], justify="left", wraplength=330).pack(anchor="w", pady=(6, 8))
        FlatButton(auth.body, "Save to token.txt", self.save_token, "secondary", 12, 5, F["small"]).pack(anchor="w")

        actions = tk.Frame(self, bg=C["bg"])
        actions.grid(row=2, column=0, columnspan=2, sticky="w", pady=(18, 0))
        FlatButton(actions, "Save settings", self.save, "primary").pack(side="left")
        FlatButton(actions, "Reset to defaults", self.reset, "secondary").pack(side="left", padx=10)

    def browse(self, var, kind):
        types = [("CSV file", "*.csv")] if kind == "csv" else [("PNG image", "*.png")]
        path = filedialog.asksaveasfilename(initialfile=var.get(), filetypes=types, confirmoverwrite=False)
        if path:
            var.set(os.path.relpath(path, APP_DIR) if path.startswith(APP_DIR) else path)

    def toggle_token(self):
        hidden = self.token_entry.cget("show") != ""
        self.token_entry.configure(show="" if hidden else "•")
        self.show_btn.set_text("Hide" if hidden else "Show")

    def save_token(self):
        value = self.token.get().strip()
        if not value:
            return self.app.toast("Type a token first")
        with open("token.txt", "w", encoding="utf-8") as fh:
            fh.write(value)
        self.app.toast("Saved to token.txt - keep it out of version control")
        self.app.update_token_status()

    def read(self):
        thresholds = {}
        for key, var in self.thr.items():
            try:
                thresholds[key] = int(var.get())
            except ValueError:
                thresholds[key] = backend.DEFAULT_THRESHOLDS[key]
        dims = [d.strip() for d in self.dims.get().split(",") if d.strip()] or ["Url", "Device"]
        return {
            "raw_csv": self.raw.get().strip() or "data_raw.csv",
            "processed_csv": self.processed.get().strip() or "data_processed.csv",
            "heatmap_png": self.png.get().strip() or "url_heatmap.png",
            "dimensions": ", ".join(dims),
            "dim_list": dims,
            "thresholds": thresholds,
            "auto_fetch": bool(self.auto.get()),
            "sched": bool(self.sched.get()) and SCHED_OK,
            "sched_time": self.sched_time.get().strip() or "09:00",
        }

    def save(self):
        cfg = self.read()
        cfg.pop("dim_list")
        note = ""
        if SCHED_OK:
            if cfg["sched"]:
                ok, msg = schedule_create(cfg["sched_time"])
                if ok:
                    cfg["sched_path"] = _launch_command()[0]
                else:
                    cfg["sched"] = False
                    self.sched.set(False)
                note = f" - {msg}" if not ok else ""
                self.sched_msg.set(msg if ok else f"Could not schedule: {msg}")
            else:
                ok, msg = schedule_delete()
                cfg.pop("sched_path", None)
                self.sched_msg.set("" if ok else f"Could not remove schedule: {msg}")
        with open(SETTINGS_FILE, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2)
        self.app.saved = cfg
        self.app.toast("Settings saved" + note)

    def reset(self):
        self.raw.set("data_raw.csv")
        self.processed.set("data_processed.csv")
        self.png.set("url_heatmap.png")
        self.dims.set("Url, Device")
        self.auto.set(True)
        self.sched.set(False)
        self.sched_time.set("09:00")
        for key, var in self.thr.items():
            var.set(str(backend.DEFAULT_THRESHOLDS[key]))
        self.app.toast("Defaults restored - save to keep them")

    def on_show(self):
        if SCHED_OK and self.sched.get():
            self.sched_msg.set(f"Scheduled daily at {self.sched_time.get()}" if schedule_exists()
                               else "Not registered with Windows yet - press Save settings")

    def refresh_schedule(self):
        """Quietly re-register the task if the program moved since it was created."""
        saved = self.app.saved
        if SCHED_OK and saved.get("sched") and saved.get("sched_path") != _launch_command()[0]:
            ok, _ = schedule_create(saved.get("sched_time", "09:00"))
            if ok:
                saved["sched_path"] = _launch_command()[0]
                try:
                    with open(SETTINGS_FILE, "w", encoding="utf-8") as fh:
                        json.dump(saved, fh, indent=2)
                except OSError:
                    pass


# --------------------------------------------------------------------------- #
# Pipeline runner (calls the unmodified backend on a worker thread)
# --------------------------------------------------------------------------- #
class QueueWriter:
    def __init__(self, q):
        self.q, self.buf = q, ""

    def write(self, text):
        self.buf += text
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self.q.put(("log", line))
        return len(text)

    def flush(self):
        if self.buf:
            self.q.put(("log", self.buf))
            self.buf = ""


def run_pipeline(mode, cfg, typed_token, q):
    """Mirrors backend.main(), using the backend's own functions."""
    writer = QueueWriter(q)
    dims = cfg["dim_list"]
    try:
        with contextlib.redirect_stdout(writer), \
                mock.patch.object(backend.plt, "show", lambda *a, **k: None):
            if mode in ("full", "fetch"):
                print("[1/2] Starting API Data Extraction...")
                try:
                    token = typed_token or backend.load_clarity_token()
                except ValueError as exc:
                    print(f"[ERROR] {exc}")
                    token = None
                if token:
                    raw_json = backend.fetch_clarity_data(api_token=token, dimensions=dims)
                    if raw_json:
                        parsed_rows = backend.parse_clarity_payload(raw_json, dims)
                        if parsed_rows:
                            backend.append_to_csv(cfg["raw_csv"], parsed_rows)
                            print(f"[SUCCESS] Ingested {len(parsed_rows)} rows into {cfg['raw_csv']}")
                        else:
                            print("[INFO] Request succeeded, but no target metrics were found in payload.")
                elif mode == "full":
                    print("[INFO] Continuing with the data already on disk.")
            if mode in ("full", "analyse"):
                print("[2/2] Starting Data Analysis & Visualization...")
                backend.process_and_generate_heatmap(
                    raw_store_path=cfg["raw_csv"],
                    processed_store_path=cfg["processed_csv"],
                    output_image=cfg["heatmap_png"],
                    thresholds=cfg["thresholds"],
                )
    except Exception as exc:  # keep the UI alive whatever the backend raises
        print(f"[ERROR] {type(exc).__name__}: {exc}")
    finally:
        writer.flush()
        q.put(("done", mode))


# --------------------------------------------------------------------------- #
# Application window
# --------------------------------------------------------------------------- #
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        global MPL_FONT
        self.title("Clarity Friction Analyzer")
        self.configure(bg=C["bg"])
        self.geometry("1320x860")
        self.minsize(1240, 740)
        self.q = queue.Queue()
        self.store = DataStore()
        self.running = False
        self.had_error = False
        self.toast_id = 0
        self.saved = self._load_saved()
        self._fonts()
        names = {f.name for f in font_manager.fontManager.ttflist}
        MPL_FONT = next((n for n in (F["family"], "Segoe UI", "Inter", "DejaVu Sans") if n in names), "DejaVu Sans")
        self._styles()
        self._layout()
        self.bind_all("<Control-r>", lambda e: self.run())
        for i, name in enumerate(["overview", "friction", "scroll", "data", "settings"], start=1):
            self.bind_all(f"<Control-Key-{i}>", lambda e, n=name: self.show(n))
        self.show("overview")
        self.update_token_status()
        self._tick_fresh()
        self.after(100, self._poll)
        self.after(900, self._maybe_auto_fetch)   # once-a-day fetch when the app opens
        self.after(1500, self.pages["settings"].refresh_schedule)   # keep the daily task pointing at this program

    # -- setup -------------------------------------------------------------------
    @staticmethod
    def _load_saved():
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}

    def _fonts(self):
        fam = pick_family(self, ["Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Inter",
                                 "Helvetica Neue", "Ubuntu", "DejaVu Sans"], "TkDefaultFont")
        mono = pick_family(self, ["Cascadia Mono", "Consolas", "SF Mono", "Menlo", "DejaVu Sans Mono"],
                           "TkFixedFont")
        F.update(
            family=fam,
            base=tkfont.Font(family=fam, size=10),
            small=tkfont.Font(family=fam, size=9),
            bold=tkfont.Font(family=fam, size=10, weight="bold"),
            h1=tkfont.Font(family=fam, size=22, weight="bold"),
            h2=tkfont.Font(family=fam, size=12, weight="bold"),
            kpi=tkfont.Font(family=fam, size=28, weight="bold"),
            mono=tkfont.Font(family=mono, size=9),
            mono_b=tkfont.Font(family=mono, size=9, weight="bold"),
        )

    def _styles(self):
        st = ttk.Style(self)
        st.theme_use("clam")
        box = dict(fieldbackground=C["raised"], background=C["raised"], foreground=C["white"],
                   arrowcolor=C["orange"], bordercolor=C["line"], lightcolor=C["raised"],
                   darkcolor=C["raised"], insertcolor=C["orange"], padding=5)
        st.configure("TCombobox", selectbackground=C["raised"], selectforeground=C["white"], **box)
        st.configure("TSpinbox", **box)
        st.map("TCombobox", fieldbackground=[("readonly", C["raised"])],
               foreground=[("readonly", C["white"])], bordercolor=[("focus", C["orange"])],
               selectbackground=[("readonly", C["raised"])], selectforeground=[("readonly", C["white"])])
        st.map("TSpinbox", bordercolor=[("focus", C["orange"])])
        self.option_add("*TCombobox*Listbox.background", C["raised"])
        self.option_add("*TCombobox*Listbox.foreground", C["white"])
        self.option_add("*TCombobox*Listbox.selectBackground", C["blue"])
        self.option_add("*TCombobox*Listbox.selectForeground", C["white"])
        self.option_add("*TCombobox*Listbox.font", F["base"])
        for orient in ("Vertical", "Horizontal"):
            st.configure(f"{orient}.TScrollbar", troughcolor=C["surface"], background=C["line"],
                         bordercolor=C["surface"], arrowcolor=C["grey"], lightcolor=C["line"],
                         darkcolor=C["line"], gripcount=0)
            st.map(f"{orient}.TScrollbar", background=[("active", C["blue"])])
        st.configure("Treeview", background=C["surface"], fieldbackground=C["surface"],
                     foreground=C["white"], rowheight=30, borderwidth=0, font=F["base"])
        st.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        st.configure("Treeview.Heading", background=C["raised"], foreground=C["white"], relief="flat",
                     font=F["bold"], padding=(10, 8), borderwidth=0)
        st.map("Treeview", background=[("selected", C["blue"])], foreground=[("selected", C["white"])])
        st.map("Treeview.Heading", background=[("active", C["line"])])
        st.configure("Fire.Horizontal.TProgressbar", troughcolor=C["bg"], background=C["orange"],
                     bordercolor=C["bg"], lightcolor=C["orange"], darkcolor=C["orange"], thickness=3)

    def _layout(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # sidebar
        side = tk.Frame(self, bg=C["side"], width=236)
        side.grid(row=0, column=0, sticky="nsw")
        side.grid_propagate(False)
        brand = tk.Frame(side, bg=C["side"])
        brand.pack(fill="x", padx=18, pady=(24, 26))
        mark = tk.Canvas(brand, width=38, height=38, bg=C["side"], highlightthickness=0)
        mark.create_rectangle(0, 0, 38, 38, fill=C["blue"], outline="")
        for x, top in ((8, 20), (17, 11), (26, 15)):
            mark.create_rectangle(x, top, x + 5, 31, fill=C["white"], outline="")
        mark.create_rectangle(0, 35, 38, 38, fill=C["orange"], outline="")
        mark.pack(side="left")
        words = tk.Frame(brand, bg=C["side"])
        words.pack(side="left", padx=12)
        tk.Label(words, text="Clarity", font=F["h2"], bg=C["side"], fg=C["white"]).pack(anchor="w")
        tk.Label(words, text="Friction analyzer", font=F["small"], bg=C["side"], fg=C["muted"]).pack(anchor="w")

        self.nav = {}
        for name, icon, text in (("overview", "overview", "Overview"), ("friction", "friction", "Friction metrics"),
                                 ("scroll", "scroll", "Scroll depth"), ("data", "data", "Data"),
                                 ("settings", "settings", "Settings")):
            item = NavItem(side, icon, text, lambda n=name: self.show(n))
            item.pack(fill="x")
            self.nav[name] = item

        foot = tk.Frame(side, bg=C["side"])
        foot.pack(side="bottom", fill="x", padx=18, pady=18)
        self.token_dot = tk.Canvas(foot, width=10, height=10, bg=C["side"], highlightthickness=0)
        self.token_dot.pack(side="left", padx=(0, 8))
        self.token_lbl = tk.Label(foot, text="", font=F["small"], bg=C["side"], fg=C["grey"])
        self.token_lbl.pack(side="left")

        # main column
        main = tk.Frame(self, bg=C["bg"])
        main.grid(row=0, column=1, sticky="nsew", padx=(30, 30), pady=(26, 22))
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(2, weight=1)
        head = tk.Frame(main, bg=C["bg"])
        head.grid(row=0, column=0, sticky="ew")
        titles = tk.Frame(head, bg=C["bg"])
        titles.pack(side="left")
        self.title_lbl = tk.Label(titles, font=F["h1"], bg=C["bg"], fg=C["white"])
        self.title_lbl.pack(anchor="w")
        sig = tk.Canvas(titles, width=84, height=3, bg=C["bg"], highlightthickness=0)
        sig.create_rectangle(0, 0, 42, 3, fill=C["blue"], width=0)
        sig.create_rectangle(42, 0, 84, 3, fill=C["orange"], width=0)
        sig.pack(anchor="w", pady=(7, 7))
        self.sub_lbl = tk.Label(titles, font=F["base"], bg=C["bg"], fg=C["grey"])
        self.sub_lbl.pack(anchor="w")
        actions = tk.Frame(head, bg=C["bg"])
        actions.pack(side="right", anchor="n")
        self.run_btn = FlatButton(actions, "Run pipeline", self.run, "primary", 22, 10)
        self.run_btn.pack(side="right")
        self.status = tk.Label(actions, text="Ready", font=F["small"], bg=C["raised"], fg=C["grey"],
                               padx=14, pady=10)
        self.status.pack(side="right", padx=(0, 12))
        self.fresh_box = tk.Frame(actions, bg=C["raised"])
        self.fresh_box.pack(side="right", padx=(0, 12))
        self.fresh_dot = tk.Canvas(self.fresh_box, width=10, height=10, bg=C["raised"], highlightthickness=0)
        self.fresh_dot.pack(side="left", padx=(14, 8), pady=10)
        self.fresh_lbl = tk.Label(self.fresh_box, font=F["small"], bg=C["raised"], fg=C["grey"], pady=10)
        self.fresh_lbl.pack(side="left", padx=(0, 14))

        self.progress = ttk.Progressbar(main, mode="indeterminate", style="Fire.Horizontal.TProgressbar")
        self.progress.grid(row=1, column=0, sticky="ew", pady=(14, 14))
        self.progress.grid_remove()
        self.spacer = tk.Frame(main, bg=C["bg"], height=17)
        self.spacer.grid(row=1, column=0)

        stack = tk.Frame(main, bg=C["bg"])
        stack.grid(row=2, column=0, sticky="nsew")
        stack.grid_columnconfigure(0, weight=1)
        stack.grid_rowconfigure(0, weight=1)
        self.pages = {
            "overview": OverviewPage(self, stack),
            "friction": FrictionPage(self, stack),
            "scroll": ScrollPage(self, stack),
            "data": DataPage(self, stack),
            "settings": SettingsPage(self, stack, self.saved),
        }
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")
        self.heads = {
            "overview": ("Overview", "Where visitors are struggling, from the last 30 days of stored data."),
            "friction": ("Friction metrics", "Rage clicks, dead clicks and excessive scroll by page, day or device."),
            "scroll": ("Scroll depth", "How far visitors get down each page, shown as an average."),
            "data": ("Data", "The processed matrix and the raw records behind every chart."),
            "settings": ("Settings", "File locations, thresholds, dimensions and your Clarity API token."),
        }
        self.toast_lbl = tk.Label(self, font=F["base"], bg=C["raised"], fg=C["white"], padx=18, pady=10,
                                  highlightbackground=C["blue"], highlightthickness=1)

    # -- navigation ----------------------------------------------------------------
    def show(self, name):
        self.current = name
        for key, item in self.nav.items():
            item.set_active(key == name)
        self.title_lbl.configure(text=self.heads[name][0])
        self.sub_lbl.configure(text=self.heads[name][1])
        self.pages[name].tkraise()
        self.pages[name].on_show()
        self.update_freshness()

    def get_cfg(self):
        return self.pages["settings"].read()

    def flagged_urls(self):
        df = self.store.processed(self.get_cfg()["processed_csv"])
        if df.empty or "is_high_friction" not in df.columns or "url" not in df.columns:
            return set()
        mask = df["is_high_friction"].astype(str).str.lower() == "true"
        return set(df.loc[mask, "url"].astype(str))

    # -- feedback --------------------------------------------------------------------
    def toast(self, text):
        self.toast_id += 1
        mine = self.toast_id
        self.toast_lbl.configure(text=text)
        self.toast_lbl.place(relx=1.0, rely=1.0, x=-28, y=-26, anchor="se")
        self.toast_lbl.lift()
        self.after(2800, lambda: self.toast_lbl.place_forget() if mine == self.toast_id else None)

    def update_token_status(self):
        typed = self.pages["settings"].token.get().strip() if "settings" in self.pages else ""
        if typed:
            text, ok = "Token entered", True
        elif os.getenv("CLARITY_API_TOKEN"):
            text, ok = "Token from environment", True
        elif os.path.exists("token.txt"):
            text, ok = "Token from token.txt", True
        else:
            text, ok = "No API token yet", False
        self.token_dot.delete("all")
        self.token_dot.create_oval(1, 1, 9, 9, fill=C["primer"] if ok else C["orange"], outline="")
        self.token_lbl.configure(text=text)

    # -- data freshness and the once-a-day fetch ------------------------------------------
    def data_freshness(self):
        """(date of the newest stored data or None, number of days missing in the last 30,
        not counting today)."""
        df = self.store.raw(self.get_cfg()["raw_csv"])
        if df.empty:
            return None, 0
        days = set(df["date"].dt.date)
        today = date.today()
        first = max(min(days), today - timedelta(days=29))
        gaps = sum(1 for i in range((today - first).days)          # first .. yesterday
                   if (first + timedelta(days=i)) not in days)
        return max(days), gaps

    def update_freshness(self):
        last, gaps = self.data_freshness()
        today = date.today()
        if last is None:
            text, ok = "No data stored yet", False
        elif last >= today:
            text, ok = "Up to date", gaps == 0
            if gaps:
                text += f" · {gaps} earlier day{'s' if gaps != 1 else ''} missing"
        else:
            age = (today - last).days
            text, ok = "Last data " + ("yesterday" if age == 1 else f"{age} days ago"), False
            if gaps:
                text += f" · {gaps} day{'s' if gaps != 1 else ''} missing"
        self.fresh_dot.delete("all")
        self.fresh_dot.create_oval(1, 1, 9, 9, fill=C["primer"] if ok else C["orange"], outline="")
        self.fresh_lbl.configure(text=text, fg=C["grey"] if ok else C["white"])

    def _tick_fresh(self):
        self.update_freshness()
        self.after(60000, self._tick_fresh)       # also catches the date rolling over at midnight

    def has_token(self):
        typed = self.pages["settings"].token.get().strip()
        return bool(typed or os.getenv("CLARITY_API_TOKEN") or os.path.exists("token.txt"))

    def _maybe_auto_fetch(self):
        if self.running or not self.get_cfg().get("auto_fetch", True):
            return
        last, _ = self.data_freshness()
        if last == date.today() or not self.has_token():
            return
        self.pages["overview"].add_log("[INFO] Auto-fetch: no data stored for today yet")
        self.run("full")

    # -- running the pipeline ----------------------------------------------------------
    def run(self, mode="full"):
        if self.running:
            return self.toast("A run is already in progress")
        cfg = self.get_cfg()
        self.running, self.had_error = True, False
        self.run_btn.set_disabled(True)
        self.set_status("Running...", C["white"])
        self.spacer.grid_remove()
        self.progress.grid()
        self.progress.start(14)
        overview = self.pages["overview"]
        overview.add_log(f"[RUN] {dict(full='Full pipeline', fetch='Fetch only', analyse='Re-analyse')[mode]}")
        typed = self.pages["settings"].token.get().strip()
        threading.Thread(target=run_pipeline, args=(mode, cfg, typed, self.q), daemon=True).start()

    def set_status(self, text, color):
        self.status.configure(text=text, fg=color)

    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    if payload.startswith("[ERROR]"):
                        self.had_error = True
                    if payload.startswith("[1/2]"):
                        self.set_status("Fetching from Clarity...", C["white"])
                    elif payload.startswith("[2/2]"):
                        self.set_status("Analysing...", C["white"])
                    self.pages["overview"].add_log(payload)
                elif kind == "done":
                    self._finish()
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _finish(self):
        self.running = False
        self.progress.stop()
        self.progress.grid_remove()
        self.spacer.grid()
        self.run_btn.set_disabled(False)
        when = datetime.now().strftime("%H:%M")
        if self.had_error:
            self.set_status(f"Finished with errors at {when}", C["orange"])
            self.toast("Run finished with errors. See Activity on Overview.")
        else:
            self.set_status(f"Last run {when}", C["grey"])
            self.toast("Pipeline finished")
        self.update_token_status()
        self.update_freshness()
        self.pages[self.current].on_show()
        if self.current != "overview":
            self.pages["overview"].refresh()


def run_daily():
    """
    Headless run for Task Scheduler:  <app> --daily
    Fetches today's data, stores it and analyses it with no window, using the
    same pipeline functions and saved settings as the app. Everything printed is
    also written to daily_run.log. Exit codes: 0 finished, 1 nothing fetched,
    2 no API token, 3 unexpected error.
    """
    import traceback

    log_path = os.path.join(APP_DIR, "daily_run.log")
    log = open(log_path, "a", encoding="utf-8")
    console = sys.__stdout__                # the real console (None in a windowed .exe)

    def say(text):
        log.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {text}\n")
        log.flush()
        if console:                         # a windowed .exe has no console
            console.write(text + "\n")
            console.flush()

    class _Tee:
        def __init__(self):
            self.buf = ""

        def write(self, text):
            self.buf += text
            while "\n" in self.buf:
                line, self.buf = self.buf.split("\n", 1)
                say(line)
            return len(text)

        def flush(self):
            pass

    try:
        saved = {}
        if os.path.exists(SETTINGS_FILE):
            with open(SETTINGS_FILE, encoding="utf-8") as fh:
                saved = json.load(fh)
        raw_csv = saved.get("raw_csv", "data_raw.csv")
        processed_csv = saved.get("processed_csv", "data_processed.csv")
        heatmap_png = saved.get("heatmap_png", "url_heatmap.png")
        dims = [d.strip() for d in saved.get("dimensions", "Url, Device").split(",") if d.strip()] or ["Url", "Device"]
        thresholds = dict(backend.DEFAULT_THRESHOLDS)
        thresholds.update({k: v for k, v in saved.get("thresholds", {}).items() if k in thresholds})

        with contextlib.redirect_stdout(_Tee()), contextlib.redirect_stderr(_Tee()):
            print("[RUN] Daily run started")
            print("[1/2] Starting API Data Extraction...")
            try:
                token = backend.load_clarity_token()
            except ValueError as exc:
                print(f"[ERROR] {exc}")
                return 2

            fetched = False
            raw_json = backend.fetch_clarity_data(api_token=token, dimensions=dims)
            if raw_json:
                rows = backend.parse_clarity_payload(raw_json, dims)
                if rows:
                    backend.append_to_csv(raw_csv, rows)
                    fetched = True
                    print(f"[SUCCESS] Ingested {len(rows)} rows into {raw_csv}")
                else:
                    print("[INFO] Request succeeded, but no target metrics were found in payload.")

            print("[2/2] Starting Data Analysis & Visualization...")
            backend.process_and_generate_heatmap(
                raw_store_path=raw_csv,
                processed_store_path=processed_csv,
                output_image=heatmap_png,
                thresholds=thresholds,
            )
            print("[RUN] Daily run finished" + ("" if fetched else " (no new data fetched)"))
            return 0 if fetched else 1
    except Exception:
        say(traceback.format_exc())
        return 3
    finally:
        log.close()


def main():
    if "--daily" in sys.argv[1:]:      # no window: used by Task Scheduler
        sys.exit(run_daily())
    try:  # crisp text on high-DPI Windows displays
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    App().mainloop()


if __name__ == "__main__":
    main()

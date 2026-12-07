"""ASM230 Skener - simple desktop program: one window, a "Skeniraj" button, scans saved to a chosen folder.

The scanner stays open for the whole time the program runs. A background thread watches the paper
sensor and does the scans; the window only shows the state and the last page.
"""
import datetime
import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font as tkfont

from PIL import Image, ImageTk

from . import __version__
from .api import PaperState, Scanner, ScannerError, ScannerNotFound

# Colours taken from the scanner itself: slate body, ivory housing.
SLATE = "#2E3A44"
IVORY = "#E6E1D3"
FIELD = "#F2F3F1"
INK = "#1C252C"
MUTED = "#5B6770"
LINE = "#CDD2CF"
GO = "#2F8F5B"
WAIT = "#B7791F"
STOP = "#B23A3A"
BLUE = "#1E66D0"

APP_NAME = "ASM230 Skener"

# What the user sees for each state: (sentence, dot colour)
STATES = {
    "starting": ("Tražim skener…", MUTED),
    "missing": ("Skener nije spojen. Provjeri USB kabl i napajanje.", STOP),
    "none": ("Gurni list u skener.", MUTED),
    "entry": ("Gurni list još malo, dok skener ne trzne.", WAIT),
    "ready": ("List je spreman. Klikni Skeniraj.", GO),
    "ready_auto": ("Skeniranje nije uspjelo. Izvadi list i gurni ga ponovo.", WAIT),
    "waiting": ("Gurni list u skener. Skenira se čim ga uhvati.", WAIT),
    "scanning": ("Skeniram…", BLUE),
}


def config_path():
    base = os.environ.get("APPDATA") if sys.platform == "win32" else os.environ.get(
        "XDG_CONFIG_HOME", str(Path.home() / ".config"))
    return Path(base or Path.home()) / "asm230" / "settings.json"


def default_folder():
    for name in ("Documents", "Dokumenti"):
        p = Path.home() / name
        if p.is_dir():
            return str(p / "Skenovi")
    return str(Path.home() / "Skenovi")


def load_settings():
    s = {"folder": default_folder(), "format": "jpg", "auto": False}
    try:
        s.update(json.loads(config_path().read_text(encoding="utf-8")))
    except Exception:
        pass
    return s


def save_settings(s):
    try:
        p = config_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(s, indent=2), encoding="utf-8")
    except Exception:
        pass


def open_path(path):
    try:
        if sys.platform == "win32":
            os.startfile(path)  # noqa: S606 - opens a file or folder the user chose
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass


def unique_name(folder, ext):
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    p = Path(folder) / f"sken-{stamp}.{ext}"
    n = 2
    while p.exists():
        p = Path(folder) / f"sken-{stamp}-{n}.{ext}"
        n += 1
    return p


class Worker(threading.Thread):
    """Owns the scanner. Polls the paper sensor and scans when asked; reports to the window via a queue."""

    def __init__(self, events):
        super().__init__(daemon=True)
        self.events = events
        self.scanner = Scanner()
        self.want_scan = threading.Event()   # user pressed Skeniraj, waiting for paper
        self.auto = False
        self.stop = threading.Event()
        self.target = None                   # (folder, format) for the next scan
        self._auto_blocked = False           # after a failed auto scan, wait until the slot is empty

    def run(self):
        last = None
        while not self.stop.is_set():
            try:
                paper = self.scanner.paper_state()
            except ScannerNotFound:
                paper = None
            except ScannerError:
                paper = None
            if paper is None:
                state = "missing"
            elif paper is PaperState.NONE:
                self._auto_blocked = False
                state = "waiting" if self.want_scan.is_set() else "none"
            elif paper is PaperState.ENTRY:
                state = "waiting" if self.want_scan.is_set() else "entry"
            else:
                go = self.want_scan.is_set() or (self.auto and not self._auto_blocked)
                if go:
                    self._scan()
                    last = None
                    continue
                state = "ready"
            if state != last:
                self.events.put(("state", state))
                last = state
            self.stop.wait(1.0 if state == "missing" else 0.3)
        self.scanner.close()

    def _scan(self):
        self.events.put(("state", "scanning"))
        folder, fmt = self.target
        try:
            page = self.scanner.scan(wait=0)
            Path(folder).mkdir(parents=True, exist_ok=True)
            path = unique_name(folder, fmt)
            img = page.image()
            if fmt == "pdf":
                img.convert("RGB").save(path, "PDF", resolution=float(page.dpi))
            else:
                page.save(path)
            self.events.put(("saved", (str(path), img)))
        except ScannerError as e:
            self._auto_blocked = True
            self.events.put(("error", "Skeniranje nije uspjelo. Izvadi list i probaj ponovo. "
                                      "Ako se ponavlja, isključi skener iz struje na 10 sekundi."
                             + f"\n({e})"))
        except OSError as e:
            self.events.put(("error", f"Ne mogu sačuvati sliku u {folder}: {e.strerror or e}"))
        finally:
            self.want_scan.clear()


class App:
    def __init__(self, root):
        self.root = root
        self.settings = load_settings()
        self.events = queue.Queue()
        self.worker = Worker(self.events)
        self.worker.auto = bool(self.settings.get("auto"))
        self.state = "starting"
        self.last_path = None
        self.preview_src = None
        self.count = 0

        root.title(APP_NAME)
        root.configure(bg=FIELD)
        root.minsize(760, 520)
        root.geometry("980x640")

        base = tkfont.nametofont("TkDefaultFont").actual("family")
        fam = "Segoe UI" if sys.platform == "win32" else base
        self.f_title = tkfont.Font(family=fam, size=15, weight="bold")
        self.f_state = tkfont.Font(family=fam, size=15)
        self.f_body = tkfont.Font(family=fam, size=11)
        self.f_small = tkfont.Font(family=fam, size=10)
        self.f_button = tkfont.Font(family=fam, size=20, weight="bold")
        self.f_label = tkfont.Font(family=fam, size=11, weight="bold")

        self._build()
        self._update_target()
        self._show_state("starting")
        self.worker.start()
        root.after(100, self._poll)
        root.protocol("WM_DELETE_WINDOW", self._quit)
        root.bind("<Return>", lambda e: self._on_scan())
        root.bind("<space>", lambda e: self._on_scan())

    # ---------- layout ----------
    def _build(self):
        r = self.root
        # Top band: the scanner's own colour, with the paper state as a plain sentence.
        top = tk.Frame(r, bg=SLATE, padx=24, pady=16)
        top.pack(fill="x")
        tk.Label(top, text=APP_NAME, font=self.f_title, bg=SLATE, fg=IVORY).pack(side="left")
        self.dot = tk.Canvas(top, width=16, height=16, bg=SLATE, highlightthickness=0)
        self.dot_id = self.dot.create_oval(2, 2, 14, 14, fill=MUTED, outline="")
        self.state_lbl = tk.Label(top, text="", font=self.f_state, bg=SLATE, fg="#FFFFFF", anchor="w")
        self.dot.pack(side="left", padx=(36, 10))
        self.state_lbl.pack(side="left", fill="x", expand=True)

        body = tk.Frame(r, bg=FIELD, padx=24, pady=20)
        body.pack(fill="both", expand=True)

        # Right column: where scans go, options, the big button.
        side = tk.Frame(body, bg=FIELD, width=300)
        side.pack(side="right", fill="y", padx=(24, 0))
        side.pack_propagate(False)

        tk.Label(side, text="Skenovi se čuvaju u", font=self.f_label, bg=FIELD, fg=INK,
                 anchor="w").pack(fill="x")
        self.folder_lbl = tk.Label(side, text="", font=self.f_body, bg=FIELD, fg=INK, anchor="w",
                                   justify="left", wraplength=290)
        self.folder_lbl.pack(fill="x", pady=(4, 8))
        row = tk.Frame(side, bg=FIELD)
        row.pack(fill="x")
        self._link(row, "Promijeni folder", self._choose_folder).pack(side="left")
        self._link(row, "Otvori folder", self._open_folder).pack(side="left", padx=(18, 0))

        tk.Label(side, text="Format", font=self.f_label, bg=FIELD, fg=INK, anchor="w").pack(
            fill="x", pady=(24, 4))
        self.fmt = tk.StringVar(value=self.settings.get("format", "jpg"))
        frow = tk.Frame(side, bg=FIELD)
        frow.pack(fill="x")
        for val, txt in (("jpg", "JPG slika"), ("pdf", "PDF dokument")):
            tk.Radiobutton(frow, text=txt, value=val, variable=self.fmt, command=self._update_target,
                           font=self.f_body, bg=FIELD, fg=INK, activebackground=FIELD,
                           selectcolor="#FFFFFF", highlightthickness=0, bd=0).pack(side="left", padx=(0, 16))

        self.auto = tk.BooleanVar(value=bool(self.settings.get("auto")))
        tk.Checkbutton(side, text="Skeniraj sam čim gurnem list", variable=self.auto,
                       command=self._toggle_auto, font=self.f_body, bg=FIELD, fg=INK,
                       activebackground=FIELD, selectcolor="#FFFFFF", highlightthickness=0, bd=0,
                       anchor="w").pack(fill="x", pady=(20, 0))

        # The one bold element: a big slate button.
        self.btn = tk.Button(side, text="Skeniraj", font=self.f_button, bg=SLATE, fg="#FFFFFF",
                             activebackground="#3B4A56", activeforeground="#FFFFFF", relief="flat",
                             bd=0, cursor="hand2", command=self._on_scan, highlightthickness=3,
                             highlightcolor=BLUE, highlightbackground=FIELD)
        self.btn.pack(side="bottom", fill="x", ipady=18)
        self.count_lbl = tk.Label(side, text="", font=self.f_small, bg=FIELD, fg=MUTED, anchor="w",
                                  justify="left", wraplength=290)
        self.count_lbl.pack(side="bottom", fill="x", pady=(0, 10))

        # Left: the last page, on the ivory of the scanner housing.
        self.preview = tk.Canvas(body, bg=IVORY, highlightthickness=0, cursor="arrow")
        self.preview.pack(side="left", fill="both", expand=True)
        self.preview.bind("<Configure>", lambda e: self._draw_preview())
        self.preview.bind("<Button-1>", lambda e: self.last_path and open_path(self.last_path))

        self.msg = tk.Label(r, text="", font=self.f_body, bg=FIELD, fg=STOP, anchor="w", justify="left",
                            padx=24, pady=0, wraplength=900)
        self.msg.pack(fill="x", side="bottom", pady=(0, 14))

    def _link(self, parent, text, cmd):
        l = tk.Label(parent, text=text, font=self.f_body, bg=FIELD, fg=BLUE, cursor="hand2")
        l.bind("<Button-1>", lambda e: cmd())
        f = tkfont.Font(font=self.f_body)
        f.configure(underline=True)
        l.configure(font=f)
        return l

    # ---------- actions ----------
    def _update_target(self):
        self.settings["format"] = self.fmt.get()
        self.worker.target = (self.settings["folder"], self.settings["format"])
        self.folder_lbl.configure(text=self.settings["folder"])
        save_settings(self.settings)

    def _choose_folder(self):
        d = filedialog.askdirectory(initialdir=self.settings["folder"] if Path(
            self.settings["folder"]).is_dir() else str(Path.home()), title="Gdje da čuvam skenove?")
        if d:
            self.settings["folder"] = os.path.normpath(d)
            self._update_target()

    def _open_folder(self):
        Path(self.settings["folder"]).mkdir(parents=True, exist_ok=True)
        open_path(self.settings["folder"])

    def _toggle_auto(self):
        self.settings["auto"] = self.worker.auto = self.auto.get()
        save_settings(self.settings)
        self._show_state(self.state)

    def _on_scan(self):
        if self.state in ("scanning", "missing"):
            return
        if self.worker.want_scan.is_set():          # second click while waiting = cancel
            self.worker.want_scan.clear()
            self._show_state("none")
            return
        self.msg.configure(text="")
        self.worker.want_scan.set()
        if self.state != "ready":
            self._show_state("waiting")

    def _quit(self):
        self.worker.stop.set()
        self.worker.join(timeout=3)
        self.root.destroy()

    # ---------- updates from the worker ----------
    def _poll(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "state":
                    self._show_state(data)
                elif kind == "saved":
                    path, img = data
                    self.last_path = path
                    self.preview_src = img
                    self.count += 1
                    self.count_lbl.configure(
                        text=f"Sačuvano: {Path(path).name}\nUkupno danas u ovom prozoru: {self.count}")
                    self.msg.configure(text="")
                    self._draw_preview()
                elif kind == "error":
                    self.msg.configure(text=data)
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _show_state(self, state):
        self.state = state
        key = "ready_auto" if state == "ready" and self.worker.auto else state
        text, colour = STATES[key]
        self.state_lbl.configure(text=text)
        self.dot.itemconfigure(self.dot_id, fill=colour)
        if state == "scanning":
            self.btn.configure(text="Skeniram…", state="disabled", disabledforeground=IVORY, bg="#56636D")
        elif state == "missing":
            self.btn.configure(text="Skeniraj", state="disabled", disabledforeground="#9AA3A8", bg="#C3C8C5")
        elif state == "waiting":
            self.btn.configure(text="Otkaži", state="normal", bg=WAIT, activebackground="#C98A2A")
        else:
            self.btn.configure(text="Skeniraj", state="normal", bg=SLATE, activebackground="#3B4A56")
        if not self.preview_src:
            self._draw_preview()

    def _draw_preview(self):
        c = self.preview
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if w < 20 or h < 20:
            return
        if self.preview_src is None:
            c.configure(cursor="arrow")
            c.create_text(w // 2, h // 2 - 12, text="Ovdje će se pojaviti skenirani list.",
                          font=self.f_state, fill=MUTED)
            c.create_text(w // 2, h // 2 + 18, text="Dokument stavi licem nadolje, na sredinu ulaza.",
                          font=self.f_body, fill=MUTED)
            return
        img = self.preview_src.copy()
        img.thumbnail((w - 40, h - 40))
        self._tk_img = ImageTk.PhotoImage(img)
        c.create_image(w // 2, h // 2, image=self._tk_img)
        c.configure(cursor="hand2")


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()

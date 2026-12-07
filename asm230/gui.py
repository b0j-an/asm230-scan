"""ASM230 Skener - simple desktop program: one window, a "Skeniraj" button, scans saved to a chosen folder.

The scanner stays open for the whole time the program runs. A background thread watches the paper
sensor and does the scans; the window only shows the state and the last sheet.
"""
import datetime
import io
import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font as tkfont

from PIL import Image, ImageTk

from .api import PaperState, Scanner, ScannerError, ScannerNotFound

# Colours taken from the scanner itself: slate body, ivory housing.
SLATE = "#2E3A44"
IVORY = "#E6E1D3"
FIELD = "#F2F3F1"
INK = "#1C252C"
MUTED = "#5B6770"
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


# ---------------- settings and files ----------------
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
    s = {"folder": default_folder(), "format": "pdf", "auto": False, "both": False, "multi": False}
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


def clean_name(name):
    """User-typed file name -> safe file name without extension ('' if nothing usable)."""
    name = re.sub(r'[<>:"/\\|?*]', "-", re.sub(r"[\x00-\x1f]", "", name or "")).strip().rstrip(".")
    return re.sub(r"\.(pdf|jpe?g)$", "", name, flags=re.I)[:120]


def pages_word(n):
    """Serbian plural: 1 strana, 2 strane, 5 strana, 21 strana, 22 strane."""
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} strane"
    return f"{n} strana"


def free_path(folder, base, ext):
    p = Path(folder) / f"{base}.{ext}"
    n = 2
    while p.exists():
        p = Path(folder) / f"{base}-{n}.{ext}"
        n += 1
    return p


def write_pdf(path, jpegs, dpi=200):
    """Write a PDF with one JPEG per page, embedded as-is (no quality loss, small file)."""
    objs = []                                   # object bodies, numbered from 1
    kids = []

    def add(body):
        objs.append(body)
        return len(objs)

    add(b"")                                    # 1: catalog (filled later)
    add(b"")                                    # 2: pages (filled later)
    for jpg in jpegs:
        w, h = Image.open(io.BytesIO(jpg)).size
        pw, ph = w * 72.0 / dpi, h * 72.0 / dpi
        img = add(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB "
                  b"/BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n" % (w, h, len(jpg))
                  + jpg + b"\nendstream")
        content = b"q %.2f 0 0 %.2f 0 0 cm /Im0 Do Q" % (pw, ph)
        cnt = add(b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
        kids.append(add(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.2f %.2f] "
                        b"/Resources << /XObject << /Im0 %d 0 R >> >> /Contents %d 0 R >>" % (pw, ph, img, cnt)))
    objs[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % k for k in kids), len(kids))
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    tmp = Path(str(path) + ".tmp")
    tmp.write_bytes(out)
    os.replace(tmp, path)                       # never leave a half-written PDF


# ---------------- scanner thread ----------------
class Worker(threading.Thread):
    """Owns the scanner. Polls the paper sensor and scans when asked; reports to the window via a queue."""

    def __init__(self, events):
        super().__init__(daemon=True)
        self.events = events
        self.scanner = Scanner()
        self.want_scan = threading.Event()   # user pressed Skeniraj, waiting for paper
        self.auto = False
        self.stop = threading.Event()
        self.job = {}                        # folder, format, name, both, multi (set by the window)
        self.lock = threading.Lock()
        self.doc = None                      # open multi-sheet PDF: {"path", "pages": [jpeg, ...]}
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
                if self.want_scan.is_set() or (self.auto and not self._auto_blocked):
                    self._scan()
                    last = None
                    continue
                state = "ready"
            if state != last:
                self.events.put(("state", state))
                last = state
            self.stop.wait(1.0 if state == "missing" else 0.3)
        self.scanner.close()

    def end_document(self):
        with self.lock:
            self.doc = None

    def _scan(self):
        self.events.put(("state", "scanning"))
        job = dict(self.job)
        folder = job["folder"]
        try:
            pages = self.scanner.scan_sides(wait=0, both_sides=job["both"])
            Path(folder).mkdir(parents=True, exist_ok=True)
            base = clean_name(job["name"]) or "sken-" + datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            jpegs = [p.jpeg for p in pages]
            with self.lock:
                if job["format"] == "pdf" and job["multi"]:
                    if self.doc is None or not Path(self.doc["path"]).parent.samefile(folder):
                        self.doc = {"path": free_path(folder, base, "pdf"), "pages": []}
                    self.doc["pages"] += jpegs
                    write_pdf(self.doc["path"], self.doc["pages"])
                    saved = [self.doc["path"]]
                    doc_pages = len(self.doc["pages"])
                elif job["format"] == "pdf":
                    saved = [free_path(folder, base, "pdf")]
                    write_pdf(saved[0], jpegs)
                    doc_pages = 0
                else:
                    if len(jpegs) == 1:
                        saved = [free_path(folder, base, "jpg")]
                    else:                       # both sides keep the same name: X-prednja.jpg, X-zadnja.jpg
                        stem, n = base, 2
                        while any((Path(folder) / f"{stem}-{s}.jpg").exists() for s in ("prednja", "zadnja")):
                            stem, n = f"{base}-{n}", n + 1
                        saved = [Path(folder) / f"{stem}-prednja.jpg", Path(folder) / f"{stem}-zadnja.jpg"]
                    for path, jpg in zip(saved, jpegs):
                        path.write_bytes(jpg)
                    doc_pages = 0
            preview = [p.image() for p in pages]
            self.events.put(("saved", ([str(p) for p in saved], preview, doc_pages)))
        except ScannerError as e:
            self._auto_blocked = True
            self.events.put(("error", "Skeniranje nije uspjelo. Izvadi list i probaj ponovo. "
                                      "Ako se ponavlja, isključi skener iz struje na 10 sekundi."
                             + f"\n({e})"))
        except OSError as e:
            self.events.put(("error", f"Ne mogu sačuvati sken u {folder}: {e.strerror or e}"))
        finally:
            self.want_scan.clear()


# ---------------- window ----------------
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
        root.minsize(820, 600)
        root.geometry("1000x680")

        base = tkfont.nametofont("TkDefaultFont").actual("family")
        fam = "Segoe UI" if sys.platform == "win32" else base
        self.f_title = tkfont.Font(family=fam, size=15, weight="bold")
        self.f_state = tkfont.Font(family=fam, size=15)
        self.f_body = tkfont.Font(family=fam, size=11)
        self.f_small = tkfont.Font(family=fam, size=10)
        self.f_button = tkfont.Font(family=fam, size=20, weight="bold")
        self.f_label = tkfont.Font(family=fam, size=11, weight="bold")
        self.f_link = tkfont.Font(family=fam, size=11, underline=True)

        self._build()
        self._sync_job()
        self._show_state("starting")
        self.worker.start()
        root.after(100, self._poll)
        root.protocol("WM_DELETE_WINDOW", self._quit)

    # ---------- layout ----------
    def _check(self, parent, text, var, cmd):
        return tk.Checkbutton(parent, text=text, variable=var, command=cmd, font=self.f_body, bg=FIELD,
                              fg=INK, activebackground=FIELD, selectcolor="#FFFFFF", highlightthickness=0,
                              bd=0, anchor="w", disabledforeground="#A3ABB0")

    def _link(self, parent, text, cmd):
        lbl = tk.Label(parent, text=text, font=self.f_link, bg=FIELD, fg=BLUE, cursor="hand2")
        lbl.bind("<Button-1>", lambda e: cmd())
        return lbl

    def _heading(self, parent, text, top=22):
        tk.Label(parent, text=text, font=self.f_label, bg=FIELD, fg=INK, anchor="w").pack(fill="x", pady=(top, 4))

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

        self.msg = tk.Label(r, text="", font=self.f_body, bg=FIELD, fg=STOP, anchor="w", justify="left",
                            padx=24, wraplength=940)
        self.msg.pack(fill="x", side="bottom", pady=(0, 12))

        body = tk.Frame(r, bg=FIELD, padx=24, pady=20)
        body.pack(fill="both", expand=True)

        # Right column: where and how scans are saved, then the big button.
        side = tk.Frame(body, bg=FIELD, width=310)
        side.pack(side="right", fill="y", padx=(24, 0))
        side.pack_propagate(False)

        self._heading(side, "Skenovi se čuvaju u", top=0)
        self.folder_lbl = tk.Label(side, text="", font=self.f_body, bg=FIELD, fg=INK, anchor="w",
                                   justify="left", wraplength=300)
        self.folder_lbl.pack(fill="x", pady=(0, 6))
        row = tk.Frame(side, bg=FIELD)
        row.pack(fill="x")
        self._link(row, "Promijeni folder", self._choose_folder).pack(side="left")
        self._link(row, "Otvori folder", self._open_folder).pack(side="left", padx=(18, 0))

        self._heading(side, "Naziv fajla")
        self.name = tk.StringVar(value="")
        self.name_entry = tk.Entry(side, textvariable=self.name, font=self.f_body, relief="solid", bd=1,
                                   highlightthickness=2, highlightcolor=BLUE, highlightbackground=FIELD)
        self.name_entry.pack(fill="x", ipady=4)
        self.name.trace_add("write", lambda *a: self._sync_job())
        tk.Label(side, text="Prazno: ime po datumu i vremenu.", font=self.f_small, bg=FIELD, fg=MUTED,
                 anchor="w").pack(fill="x", pady=(3, 0))

        self._heading(side, "Format")
        self.fmt = tk.StringVar(value=self.settings.get("format", "pdf"))
        frow = tk.Frame(side, bg=FIELD)
        frow.pack(fill="x")
        for val, txt in (("pdf", "PDF dokument"), ("jpg", "JPG slika")):
            tk.Radiobutton(frow, text=txt, value=val, variable=self.fmt, command=self._sync_job,
                           font=self.f_body, bg=FIELD, fg=INK, activebackground=FIELD,
                           selectcolor="#FFFFFF", highlightthickness=0, bd=0).pack(side="left", padx=(0, 16))

        self.both = tk.BooleanVar(value=bool(self.settings.get("both")))
        self.multi = tk.BooleanVar(value=bool(self.settings.get("multi")))
        self.auto = tk.BooleanVar(value=bool(self.settings.get("auto")))
        opts = tk.Frame(side, bg=FIELD)
        opts.pack(fill="x", pady=(18, 0))
        self._check(opts, "Skeniraj obje strane lista", self.both, self._sync_job).pack(fill="x", pady=2)
        self.multi_cb = self._check(opts, "Više listova u jedan PDF", self.multi, self._sync_job)
        self.multi_cb.pack(fill="x", pady=2)
        self._check(opts, "Skeniraj sam čim gurnem list", self.auto, self._sync_job).pack(fill="x", pady=2)

        # The one bold element: a big slate button.
        self.btn = tk.Button(side, text="Skeniraj", font=self.f_button, bg=SLATE, fg="#FFFFFF",
                             activebackground="#3B4A56", activeforeground="#FFFFFF", relief="flat",
                             bd=0, cursor="hand2", command=self._on_scan, highlightthickness=3,
                             highlightcolor=BLUE, highlightbackground=FIELD)
        self.btn.pack(side="bottom", fill="x", ipady=18)
        self.count_lbl = tk.Label(side, text="", font=self.f_small, bg=FIELD, fg=MUTED, anchor="w",
                                  justify="left", wraplength=300)
        self.count_lbl.pack(side="bottom", fill="x", pady=(0, 10))
        self.doc_row = tk.Frame(side, bg=FIELD)
        self.doc_lbl = tk.Label(self.doc_row, text="", font=self.f_body, bg=FIELD, fg=INK, anchor="w",
                                justify="left", wraplength=300)
        self.doc_lbl.pack(fill="x")
        self._link(self.doc_row, "Završi dokument", self._end_document).pack(anchor="w", pady=(2, 0))

        # Left: the last sheet, on the ivory of the scanner housing.
        self.preview = tk.Canvas(body, bg=IVORY, highlightthickness=0)
        self.preview.pack(side="left", fill="both", expand=True)
        self.preview.bind("<Configure>", lambda e: self._draw_preview())
        self.preview.bind("<Button-1>", lambda e: self.last_path and open_path(self.last_path))

        # Keyboard: Enter scans, except while typing the file name.
        self.root.bind("<Return>", lambda e: self._on_scan() if e.widget is not self.name_entry else self.root.focus())

    # ---------- actions ----------
    def _sync_job(self):
        pdf = self.fmt.get() == "pdf"
        self.multi_cb.configure(state="normal" if pdf else "disabled")
        multi = pdf and self.multi.get()
        if not multi and self.worker.doc is not None:
            self._end_document()
        self.settings.update(format=self.fmt.get(), both=self.both.get(), multi=self.multi.get(),
                             auto=self.auto.get())
        self.worker.auto = self.auto.get()
        self.worker.job = {"folder": self.settings["folder"], "format": self.fmt.get(), "name": self.name.get(),
                           "both": self.both.get(), "multi": multi}
        self.folder_lbl.configure(text=self.settings["folder"])
        save_settings(self.settings)
        if self.state == "ready":
            self._show_state(self.state)

    def _choose_folder(self):
        cur = self.settings["folder"]
        d = filedialog.askdirectory(initialdir=cur if Path(cur).is_dir() else str(Path.home()),
                                    title="Gdje da čuvam skenove?")
        if d:
            self.settings["folder"] = os.path.normpath(d)
            self._end_document()
            self._sync_job()

    def _open_folder(self):
        Path(self.settings["folder"]).mkdir(parents=True, exist_ok=True)
        open_path(self.settings["folder"])

    def _end_document(self):
        self.worker.end_document()
        self.doc_row.pack_forget()
        if self.name.get():
            self.name.set("")                   # next document gets a new name

    def _on_scan(self):
        if self.state in ("scanning", "missing"):
            return
        if self.worker.want_scan.is_set():      # second click while waiting = cancel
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
                    paths, images, doc_pages = data
                    self.last_path = paths[0]
                    self.preview_src = images
                    self.count += 1
                    names = ", ".join(Path(p).name for p in paths)
                    self.count_lbl.configure(text=f"Sačuvano: {names}\nListova u ovom prozoru: {self.count}")
                    if doc_pages:
                        self.doc_lbl.configure(text=f"Dokument {Path(paths[0]).name}: {pages_word(doc_pages)}."
                                                    " Gurni sljedeći list ili")
                        self.doc_row.pack(side="bottom", fill="x", pady=(0, 14), before=self.count_lbl)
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
        if not self.preview_src:
            c.configure(cursor="arrow")
            c.create_text(w // 2, h // 2 - 12, text="Ovdje će se pojaviti skenirani list.",
                          font=self.f_state, fill=MUTED)
            c.create_text(w // 2, h // 2 + 18, text="Dokument stavi licem nadolje, na sredinu ulaza.",
                          font=self.f_body, fill=MUTED)
            return
        imgs = self.preview_src
        gap = 20
        slot_w = (w - 40 - gap * (len(imgs) - 1)) // len(imgs)
        self._tk_imgs = []
        x = 20
        for i, src in enumerate(imgs):
            im = src.copy()
            im.thumbnail((slot_w, h - 70 if len(imgs) > 1 else h - 40))
            tki = ImageTk.PhotoImage(im)
            self._tk_imgs.append(tki)
            cx = x + slot_w // 2
            cy = h // 2 - (12 if len(imgs) > 1 else 0)
            c.create_image(cx, cy, image=tki)
            if len(imgs) > 1:
                c.create_text(cx, cy + im.height // 2 + 16, text=("Prednja strana" if i == 0 else "Zadnja strana"),
                              font=self.f_small, fill=MUTED)
            x += slot_w + gap
        c.configure(cursor="hand2")


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()

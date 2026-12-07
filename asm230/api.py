"""High-level, thread-safe API for kiosk integration."""
import enum
import io
import threading
import time
from dataclasses import dataclass, field

import usb.core

from . import core


class ScannerError(Exception):
    """Base class for all scanner errors."""
    code = "error"


class ScannerNotFound(ScannerError):
    code = "not_found"


class NoPaper(ScannerError):
    code = "no_paper"


class ScanFailed(ScannerError):
    code = "scan_failed"


class Busy(ScannerError):
    code = "busy"


class PaperState(str, enum.Enum):
    NONE = "none"          # slot empty
    ENTRY = "entry"        # sheet touches the entry sensor, not yet gripped
    READY = "ready"        # sheet gripped, scan can start

    @classmethod
    def from_sensor(cls, value):
        if value & 0x01:
            return cls.READY
        return cls.ENTRY if value else cls.NONE


@dataclass
class Page:
    """One scanned side. `jpeg` holds the final image (200 x 200 dpi, colour)."""
    jpeg: bytes
    width: int
    height: int
    dpi: int = 200
    scanned_at: float = field(default_factory=time.time)

    def save(self, path):
        with open(path, "wb") as f:
            f.write(self.jpeg)
        return path

    def image(self):
        """Return a Pillow Image."""
        from PIL import Image
        return Image.open(io.BytesIO(self.jpeg))


class Scanner:
    """Connection to one ASM230. Safe to share between threads (one operation at a time).

    The USB device is opened lazily and re-opened automatically after the scanner is
    unplugged or power-cycled, so a kiosk app can keep one Scanner object for its lifetime.
    """

    def __init__(self, jpeg_quality=92):
        self._dev = None
        self._lock = threading.Lock()
        self.jpeg_quality = jpeg_quality

    # --- connection handling ---
    def _open(self):
        if self._dev is None:
            try:
                self._dev = core.ASM230()
            except core.ScannerError as e:
                raise ScannerNotFound(str(e)) from None
            except usb.core.NoBackendError:
                raise ScannerNotFound("libusb not found (Linux: install libusb; Windows: pip install libusb-package)") from None
            except usb.core.USBError as e:
                raise ScannerNotFound(f"Cannot open scanner: {e}. Linux: install the udev rule; "
                                      "Windows: install WinUSB with Zadig.") from None
        return self._dev

    def _drop(self):
        if self._dev is not None:
            try:
                self._dev.close()
            except Exception:
                pass
            self._dev = None

    def _run(self, fn, blocking=True):
        if not self._lock.acquire(blocking=blocking):
            raise Busy("Scanner is busy with another operation")
        try:
            try:
                return fn(self._open())
            except usb.core.USBError:
                self._drop()            # unplugged / power-cycled: reconnect once
                return fn(self._open())
        except usb.core.USBError as e:
            self._drop()
            raise ScanFailed(f"USB error: {e}") from None
        finally:
            self._lock.release()

    def close(self):
        with self._lock:
            self._drop()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # --- public API ---
    def is_connected(self):
        """True if the scanner is plugged in and answers."""
        try:
            self.paper_state()
            return True
        except ScannerError:
            return False

    def info(self):
        """Model, firmware and serial number."""
        def f(d):
            v = d.inquiry() + ["?"] * 4
            return {"vendor": v[0], "model": v[1], "firmware": v[2], "serial": v[3]}
        return self._run(f)

    def paper_state(self):
        """Current paper sensor state: PaperState.NONE / ENTRY / READY."""
        return self._run(lambda d: PaperState.from_sensor(d.paper()))

    def wait_for_paper(self, timeout=60, poll=0.3):
        """Block until a sheet is gripped (READY). Raises NoPaper on timeout."""
        end = time.time() + timeout
        while True:
            if self.paper_state() is PaperState.READY:
                return
            if time.time() >= end:
                raise NoPaper("No paper inserted")
            time.sleep(poll)

    def scan(self, wait=60):
        """Wait for paper (up to `wait` seconds, 0 = must already be inserted), scan one side, return a Page."""
        return self.scan_sides(wait=wait, both_sides=False)[0]

    def scan_sides(self, wait=60, both_sides=True):
        """Like scan(), but returns a list of Pages: [front, back] when both_sides, else [front].
        "Front" is the side facing down in the tray."""
        self.wait_for_paper(timeout=wait)

        def f(d):
            try:
                res = d.scan(both_sides=both_sides, wait=1, log=lambda *_: None)
            except core.ScannerError as e:
                msg = str(e)
                raise (NoPaper if "No paper" in msg else ScanFailed)(msg) from None
            return res if both_sides else [res]
        sides = self._run(f)
        from PIL import Image
        pages = []
        for entropy, meta in sides:
            im = Image.open(io.BytesIO(core.build_jpeg(entropy, meta["width"], meta["lines"])))
            im.load()
            w, h = im.size                     # native 300 dpi across x 200 dpi along the paper
            im = im.resize((w * 2 // 3, h))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=self.jpeg_quality, dpi=(200, 200))
            pages.append(Page(jpeg=buf.getvalue(), width=im.size[0], height=im.size[1]))
        return pages

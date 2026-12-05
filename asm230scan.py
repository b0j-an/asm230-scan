#!/usr/bin/env python3
"""asm230scan - small test scanner tool for the Avision ASM230 kiosk scan module (USB 0638:2d50).

Talks to the scanner directly over USB (libusb), no Avision driver needed.
Works on Linux and Windows (Windows: bind the device to WinUSB once with Zadig, see README).

The protocol was captured from Avision's own Linux driver (AD230-family module) and replayed here.
"""
import argparse
import io
import struct
import sys
import time

import usb.core
import usb.util

VID, PID = 0x0638, 0x2D50
EP_OUT, EP_IN = 0x02, 0x81
CHUNK = 0x40000  # image read size used by the vendor driver

# ---- fixed blocks captured from the vendor driver (200 dpi colour, A4, JPEG) ----
# Scan parameter block (cmd 0xE4). Byte 44: 0x01 = one side ("front"), 0x04 = both sides.
PARAMS = bytes.fromhex(
    "eaa902006001 2c00000000000000000000 0a20 0000 1158 012c 00c8 0000 0a20 0000 0b90 0000 1e60"
    "000000800001 03028400008080 00ff00008000 000100000005".replace(" ", "")
).ljust(96, b"\x00")
PARAM_SIDE_OFFSET = 44
WRITE_95 = bytes.fromhex("0000010a00020000002a")
WRITE_96 = bytes.fromhex("0000010a000101e0002a")
# JPEG quantisation tables (luma, chroma), natural order, sent with cmd 0xAA/0x8B
QTABLES = bytes.fromhex(
    "04040404040507080404040404080807040404040507090704040404070b0a08"
    "040405070 90e0d0a04050708 0a0d0e0c06080a0b0d0f0f0d090c0c0c0e0d0d0d".replace(" ", "")
    + "0404040 60d0d0d0d0404040 90d0d0d0d0404070d0d0d0d0d06090d0d0d0d0d0d".replace(" ", "")
    + "0d" * 32
)
assert len(PARAMS) == 96 and len(QTABLES) == 128, (len(PARAMS), len(QTABLES))


class ScannerError(Exception):
    pass


class ASM230:
    def __init__(self):
        self.dev = usb.core.find(idVendor=VID, idProduct=PID, backend=_backend())
        if self.dev is None:
            raise ScannerError("Scanner ASM230 (USB 0638:2d50) not found. Is it plugged in and powered?")
        try:
            if sys.platform.startswith("linux") and self.dev.is_kernel_driver_active(0):
                self.dev.detach_kernel_driver(0)
        except (NotImplementedError, usb.core.USBError):
            pass
        try:
            self.dev.set_configuration()
        except usb.core.USBError:
            pass
        usb.util.claim_interface(self.dev, 0)

    def close(self):
        usb.util.release_interface(self.dev, 0)
        usb.util.dispose_resources(self.dev)

    # --- transport: 12-byte command block via control transfer, data on bulk endpoints ---
    def _cmd(self, op, dtc=0, length=0, b3=0, b11=0):
        cdb = bytes([op, 0xEA, 0xA9, b3, dtc, 0, 0, 0]) + length.to_bytes(3, "big") + bytes([b11])
        self.dev.ctrl_transfer(0x40, 0x04, 0, 0, cdb, timeout=5000)

    def _status(self, timeout=5000):
        st = bytes(self.dev.read(EP_IN, 64, timeout=timeout))
        return st[2] if len(st) >= 3 else 0xFF  # 0 = good, 2 = check condition

    def read(self, op, dtc, length, timeout=5000):
        self._cmd(op, dtc, length)
        data = bytes(self.dev.read(EP_IN, max(length, 64), timeout=timeout))
        return data, self._status()

    def write(self, dtc, payload, b3=0):
        self._cmd(0xAA, dtc, len(payload), b3=b3)
        self.dev.write(EP_OUT, payload, timeout=5000)
        return self._status()

    def simple(self, op, b11=0):
        self._cmd(op, 0, 0, b11=b11)
        return self._status()

    # --- high level ---
    def inquiry(self):
        data, _ = self.read(0xE2, 0, 0xBD)
        i = data.find(b"AVISION")
        parts = [p.decode(errors="replace") for p in data[max(i, 0):].split(b"\x00")[:4] if p]
        return parts  # vendor, model, firmware, serial

    def paper(self):
        data, _ = self.read(0xE8, 0, 5)
        return data[4] if len(data) >= 5 else 0

    def sense(self):
        data, _ = self.read(0xE3, 0, 0x2C)
        s = data[4:]
        return {
            "raw": s,
            "width": int.from_bytes(s[17:19], "big"),
            "lines": int.from_bytes(s[19:23], "big"),
        }

    def scan(self, both_sides=False, wait=60, log=print):
        t0 = time.time()
        while not self.paper() & 0x01:
            if time.time() - t0 > wait:
                raise ScannerError("No paper. Push the sheet into the slot until the scanner twitches.")
            time.sleep(0.3)
        self.simple(0xE6, b11=2)                 # start job
        self.read(0xA8, 0xA0, 5)
        params = bytearray(PARAMS)
        params[PARAM_SIDE_OFFSET] = 0x04 if both_sides else 0x01
        self._cmd(0xE4, 0, len(params))          # set window / scan parameters
        self.dev.write(EP_OUT, bytes(params), timeout=5000)
        if self._status():
            raise ScannerError("Scanner rejected the scan parameters: %s" % self.sense()["raw"].hex(" "))
        self.read(0xA8, 0xB2, 7)
        self.write(0x95, WRITE_95)
        self.write(0x96, WRITE_96)
        self.write(0x8B, b"\x00\x00\x01\x84" + QTABLES)
        self.read(0xA8, 0x60, 0x24)
        for ch in range(3):                      # linear gamma, 16-bit, 256 entries
            self.write(0x81, bytes([0, 0, 1, 2, 8, 0, ch, 8]) + b"".join(struct.pack(">H", i) for i in range(256)))
        self.simple(0xE6, b11=0)                 # start scan (paper moves)

        stream = bytearray()
        while True:
            self._cmd(0xA8, 0, CHUNK)
            try:
                chunk = bytes(self.dev.read(EP_IN, CHUNK, timeout=30000))
            except usb.core.USBTimeoutError:
                chunk = b""
            stream += chunk
            st = self._status(timeout=30000)
            log(f"  received {len(stream)//1024} KB")
            if st != 0:
                break
        info = self.sense()
        self.simple(0xE7, b11=0)
        self.paper()
        self.simple(0xE7, b11=2)                 # end job, eject
        if (info["raw"][2] & 0x0F) not in (0, 3) and b"\xff\xd9" not in stream:
            raise ScannerError("Scan failed (paper jam?). Unplug power 10 s and retry. Sense: " + info["raw"][:16].hex(" "))
        end = stream.find(b"\xff\xd9")
        if end < 0:
            raise ScannerError("No image data received. Sense: " + info["raw"][:16].hex(" "))
        return bytes(stream[: end + 2]), info


# ---------------- JPEG header (device sends only entropy-coded data) ----------------
_ZZ = [0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
       35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51, 58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63]
_DC_L = (bytes([0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0]), bytes(range(12)))
_DC_C = (bytes([0, 3, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0]), bytes(range(12)))
_AC_L = (bytes([0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7D]), bytes.fromhex(
    "01020300041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a25262728292a3435363738393a"
    "434445464748494a535455565758595a636465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9"
    "aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9fa"))
_AC_C = (bytes([0, 2, 1, 2, 4, 4, 3, 4, 7, 5, 4, 4, 0, 1, 2, 0x77]), bytes.fromhex(
    "00010203110405213106124151076171132232810814429 1a1b1c109233352f0156272d10a162434e125f11718191a262728292a35363738".replace(" ", "")
    + "393a434445464748494a535455565758595a636465666768696a737475767778797a82838485868788898a92939495969798999aa2a3a4a5"
    "a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae2e3e4e5e6e7e8e9eaf2f3f4f5f6f7f8f9fa"))


def _seg(marker, payload):
    return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload


def build_jpeg(entropy, width, lines):
    q0, q1 = QTABLES[:64], QTABLES[64:]
    out = b"\xff\xd8" + _seg(0xDB, b"\x00" + q0 + b"\x01" + q1)
    out += _seg(0xC0, b"\x08" + struct.pack(">HH", lines, width) + b"\x03" + bytes([1, 0x21, 0, 2, 0x11, 1, 3, 0x11, 1]))
    dht = b""
    for cls_id, (bits, vals) in ((0x00, _DC_L), (0x10, _AC_L), (0x01, _DC_C), (0x11, _AC_C)):
        dht += bytes([cls_id]) + bits + vals
    out += _seg(0xC4, dht)
    out += _seg(0xDA, bytes([3, 1, 0x00, 2, 0x11, 3, 0x11, 0, 0x3F, 0]))
    return out + entropy


def _backend():
    if sys.platform == "win32":
        try:
            import libusb_package  # bundles libusb-1.0.dll
            return libusb_package.get_libusb1_backend()
        except ImportError:
            return None
    return None


def main():
    ap = argparse.ArgumentParser(description="Test tool for the Avision ASM230 scan module (USB 0638:2d50)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info", help="show scanner model, firmware, serial and paper sensor")
    sp = sub.add_parser("scan", help="scan one sheet to a JPEG file")
    sp.add_argument("-o", "--output", default="scan.jpg")
    sp.add_argument("--wait", type=int, default=60, help="seconds to wait for paper (default 60)")
    sp.add_argument("--raw", action="store_true", help="keep native 300x200 dpi image, no aspect correction")
    a = ap.parse_args()

    try:
        s = ASM230()
    except usb.core.NoBackendError:
        sys.exit("libusb not found. Linux: install libusb. Windows: pip install libusb-package")
    except ScannerError as e:
        sys.exit(str(e))
    try:
        if a.cmd == "info":
            v = s.inquiry()
            p = s.paper()
            print("Scanner:  ", " ".join(v[:2]))
            print("Firmware: ", v[2] if len(v) > 2 else "?")
            print("Serial:   ", v[3] if len(v) > 3 else "?")
            print("Paper:    ", "ready" if p & 1 else ("at entry" if p else "none"), f"(sensor 0x{p:02x})")
        else:
            print("Waiting for paper..." if not s.paper() & 1 else "Paper detected, scanning...")
            jpeg_data, info = s.scan(wait=a.wait)
            jpg = build_jpeg(jpeg_data, info["width"], info["lines"])
            if a.raw:
                open(a.output, "wb").write(jpg)
            else:
                from PIL import Image
                im = Image.open(io.BytesIO(jpg))
                im.load()
                w, h = im.size  # 300 dpi across, 200 dpi along the paper
                im = im.resize((w * 2 // 3, h))
                im.save(a.output, quality=92, dpi=(200, 200))
            print(f"Saved {a.output}")
    except ScannerError as e:
        sys.exit("ERROR: " + str(e))
    finally:
        s.close()


if __name__ == "__main__":
    main()

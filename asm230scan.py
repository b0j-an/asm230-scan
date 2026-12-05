#!/usr/bin/env python3
"""asm230scan - command-line tool and HTTP service for the Avision ASM230 scan module (USB 0638:2d50)."""
import argparse
import sys

from asm230 import Scanner, ScannerError, __version__


def main():
    ap = argparse.ArgumentParser(description=f"Avision ASM230 scanner tool {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info", help="show scanner model, firmware, serial and paper sensor")
    sp = sub.add_parser("scan", help="scan one sheet (one side) to a JPEG file")
    sp.add_argument("-o", "--output", default="scan.jpg")
    sp.add_argument("--wait", type=int, default=60, help="seconds to wait for paper (default 60)")
    sv = sub.add_parser("serve", help="run the local HTTP service for kiosk integration")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8230)
    a = ap.parse_args()

    if a.cmd == "serve":
        from asm230.server import serve
        return serve(a.host, a.port)

    try:
        with Scanner() as sc:
            if a.cmd == "info":
                i = sc.info()
                print("Scanner:  ", i["vendor"], i["model"])
                print("Firmware: ", i["firmware"])
                print("Serial:   ", i["serial"])
                print("Paper:    ", sc.paper_state().value)
            else:
                print("Waiting for paper... push the sheet in until the scanner twitches.", flush=True)
                page = sc.scan(wait=a.wait)
                page.save(a.output)
                print(f"Saved {a.output} ({page.width}x{page.height}, {page.dpi} dpi)")
    except ScannerError as e:
        sys.exit(f"ERROR [{e.code}]: {e}")


if __name__ == "__main__":
    main()

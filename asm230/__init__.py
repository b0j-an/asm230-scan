"""asm230 - integration SDK for the Avision ASM230 kiosk scan module (USB 0638:2d50).

Quick start:

    from asm230 import Scanner

    with Scanner() as sc:
        print(sc.info())
        page = sc.scan(wait=30)          # waits for paper, returns a Page
        page.save("page.jpg")

See docs/INTEGRATION.md for the full guide, the HTTP service and examples for other languages.
"""
from .api import Scanner, Page, PaperState, ScannerError, ScannerNotFound, NoPaper, ScanFailed, Busy

__version__ = "0.2.0"
__all__ = ["Scanner", "Page", "PaperState", "ScannerError", "ScannerNotFound", "NoPaper", "ScanFailed", "Busy",
           "__version__"]

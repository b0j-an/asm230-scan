"""Kiosk flow with the Python SDK: wait for a sheet, scan it, hand the image to your app."""
from asm230 import Scanner, NoPaper, ScanFailed, ScannerNotFound

with Scanner() as sc:
    print("Connected:", sc.info())
    while True:
        try:
            print("Insert a document...")
            page = sc.scan(wait=60)                 # blocks until the sheet is gripped, then scans
        except NoPaper:
            continue                                # nobody inserted anything, keep waiting
        except ScanFailed as e:
            print("Scan failed, ask the customer to retry:", e)
            continue
        except ScannerNotFound as e:
            print("Scanner offline:", e)
            break
        path = page.save(f"document_{int(page.scanned_at)}.jpg")
        print(f"Saved {path} ({page.width}x{page.height})")
        # img = page.image()   # Pillow image, e.g. for OCR or upload

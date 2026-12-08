# asm230scan

![How the ASM230 works in a kiosk](docs/how-it-works.png)

Small test tool for the **Avision ASM230** kiosk scan module (USB ID `0638:2d50`, board MB810).
It talks to the scanner directly over USB, so no Avision driver is needed. It runs on Linux and Windows.

Status: version 0.4. It scans one or both sides of a sheet at 200 dpi colour (A4 and smaller).

## Download

All files are on the [Releases page](https://github.com/b0j-an/asm230-scan/releases/latest):

| File | What it is |
|---|---|
| `ASM230-Skener-Setup.exe` | Windows installer: office program + scanner USB driver |
| `ASM230-Skener.exe` / `ASM230-Skener` | Office program without installing (Windows / Linux) |
| `asm230scan.exe` / `asm230scan` | Command line tool and local HTTP service for kiosks |
| `asm230-sdk-<version>.zip` | SDK for kiosk integration: Python package, HTTP service, docs, examples (Python, C#, JavaScript, curl) |

Windows builds are not yet tested on real Windows hardware. Reports are welcome in Issues.

**Integrating into a kiosk?** Read [docs/INTEGRATION.md](docs/INTEGRATION.md): Python SDK, a local HTTP
service for any language (C#, Java, Node, web UI) and examples in [examples/](examples/).

## Office program: ASM230 Skener

`ASM230-Skener.exe` (Windows) or `ASM230-Skener` (Linux): double-click it and a window opens with a big
**Skeniraj** button. The program keeps the scanner open while it runs and shows its state at the top
(not connected / push the sheet / ready / scanning).

- Choose the folder for scans with *Promijeni folder*; the program remembers it.
- Type a file name before scanning, or leave it empty for `sken-2026-12-07_14-30-05`.
- Save as PDF document or JPG picture.
- *Skeniraj obje strane lista*: front and back in one pass (PDF: two pages; JPG: `name-prednja.jpg`, `name-zadnja.jpg`).
- *Više listova u jedan PDF*: every sheet is added to the same PDF until you click *Završi dokument*.
- Tick *Skeniraj sam čim gurnem list* to scan every sheet as soon as the scanner grips it, without clicking.
- Click the page preview to open the last scan.

Windows needs the WinUSB driver once (see Windows below).

## Command line

```
asm230scan info                 # model, firmware, serial, paper sensor
asm230scan scan -o page.jpg     # waits up to 60 s for paper, then scans
asm230scan serve                # HTTP service on 127.0.0.1:8230 for other programs
```

Push the sheet into the slot until the scanner twitches, then the scan starts.
If the scanner reports a jam, unplug its power for 10 seconds.

## Linux

```
sudo cp linux/99-asm230.rules /etc/udev/rules.d/ && sudo udevadm control --reload && sudo udevadm trigger
pip install -r requirements.txt
python3 asm230scan.py info
```

Or download the ready `asm230scan` binary from the [Releases page](https://github.com/b0j-an/asm230-scan/releases/latest) (needs `libusb-1.0` installed).

## Windows

### Windows installer

Easiest way: download `ASM230-Skener-Setup.exe` from the [Releases page](https://github.com/b0j-an/asm230-scan/releases/latest) and run it once as
administrator. It installs the program to `Program Files\ASM230 Skener`, adds the **ASM230 Skener** icon to the
desktop and the Start menu, and installs the WinUSB driver for the scanner itself (libwdi, the library behind
Zadig; no Zadig needed). The scanner may be plugged in or not. If the driver step fails, the setup shows the
error and keeps a log in `Program Files\ASM230 Skener\driver\driver-install.log`.

### Manual setup

1. One time only: install the WinUSB driver for the scanner with [Zadig](https://zadig.akeo.ie/):
   Options -> List All Devices -> pick **ASM230** (USB ID 0638 2D50) -> driver **WinUSB** -> Install Driver.
2. Download `asm230scan.exe` from the [Releases page](https://github.com/b0j-an/asm230-scan/releases/latest).
3. In a command window: `asm230scan.exe info`, then `asm230scan.exe scan -o page.jpg`.

From source instead: `pip install -r requirements.txt` and `python asm230scan.py info`.

## How it works

The command sequence was captured from Avision's Linux driver for the AD230 family, which drives this module
correctly. Commands are 12-byte blocks sent as USB control transfers (request 0x04) with the signature `ea a9`.
Data moves on bulk endpoints 0x02/0x81. The scanner sends JPEG data without headers; the tool adds standard
JPEG headers (the quantisation tables it uploads itself, standard Huffman tables, 2x1 colour sampling).
The image comes at 300 dpi across and 200 dpi along the paper; the tool rescales it to 200 x 200 dpi.

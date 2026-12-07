# asm230scan

![How the ASM230 works in a kiosk](docs/how-it-works.png)

Small test tool for the **Avision ASM230** kiosk scan module (USB ID `0638:2d50`, board MB810).
It talks to the scanner directly over USB, so no Avision driver is needed. It runs on Linux and Windows.

Status: version 0.2. It scans one side of a sheet at 200 dpi colour (A4 and smaller).
Both-sides scanning is not in this version yet.

**Integrating into a kiosk?** Read [docs/INTEGRATION.md](docs/INTEGRATION.md): Python SDK, a local HTTP
service for any language (C#, Java, Node, web UI) and examples in [examples/](examples/).

## Use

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

Or download the ready `asm230scan` binary from the Actions/Releases page (needs `libusb-1.0` installed).

## Windows

1. One time only: install the WinUSB driver for the scanner with [Zadig](https://zadig.akeo.ie/):
   Options -> List All Devices -> pick **ASM230** (USB ID 0638 2D50) -> driver **WinUSB** -> Install Driver.
2. Download `asm230scan.exe` from the Actions/Releases page.
3. In a command window: `asm230scan.exe info`, then `asm230scan.exe scan -o page.jpg`.

From source instead: `pip install -r requirements.txt` and `python asm230scan.py info`.

## How it works

The command sequence was captured from Avision's Linux driver for the AD230 family, which drives this module
correctly. Commands are 12-byte blocks sent as USB control transfers (request 0x04) with the signature `ea a9`.
Data moves on bulk endpoints 0x02/0x81. The scanner sends JPEG data without headers; the tool adds standard
JPEG headers (the quantisation tables it uploads itself, standard Huffman tables, 2x1 colour sampling).
The image comes at 300 dpi across and 200 dpi along the paper; the tool rescales it to 200 x 200 dpi.

# ASM230 integration guide

How to build the Avision ASM230 scan module into a kiosk and use it from your own software.

![How it works](how-it-works.png)

## 1. What the module is

| Item | Value |
|---|---|
| Device | Avision ASM230, OEM sheet-through scan module (board MB810) |
| USB ID | `0638:2d50`, USB 2.0 high speed, vendor-specific interface |
| Media | A4, A5, A6, ID card; insert centred, guides on the tray |
| Output | Colour JPEG, 200 x 200 dpi, one or both sides per pass |
| Power | External supply for the motor (USB alone is not enough) |
| Paper sensor | `none` → `entry` (sheet touches the sensor) → `ready` (sheet gripped) |

**Not available yet in this version:** other resolutions, greyscale or black-and-white output.
Those modes work in the hardware; the SDK does not support them yet.

## 2. Pick an integration method

| Your kiosk software | Use |
|---|---|
| Python | The `asm230` package directly (section 4) |
| C#, Java, Node, Delphi, web/Electron UI, anything else | The local HTTP service (section 5) |
| Batch scripts, quick tests | The `asm230scan` command line (section 6) |

All three use the same driver code; pick one per kiosk. Only one program can use the scanner at a time.

## 3. Install on the kiosk PC

### Windows 10/11
1. Connect the scanner and its power supply.
2. One time, install the USB driver with [Zadig](https://zadig.akeo.ie/):
   *Options → List All Devices* → choose **ASM230** (USB ID `0638 2D50`) → driver **WinUSB** → *Install Driver*.
   For many machines, the same can be done unattended with `libwdi`/`wdi-simple` or a signed INF; ask us for the package.
3. Copy `asm230scan.exe` (from Releases) to the kiosk, e.g. `C:\Kiosk\asm230\`.
4. Test: `asm230scan.exe info`.
5. For the HTTP service, start `asm230scan.exe serve` at login (Task Scheduler, *At log on*, or a service wrapper such as NSSM).

### Linux (x86-64)
1. `sudo cp linux/99-asm230.rules /etc/udev/rules.d/ && sudo udevadm control --reload && sudo udevadm trigger`
2. Install `libusb-1.0` (`apt install libusb-1.0-0`, `pacman -S libusb`).
3. Copy the `asm230scan` binary, test with `./asm230scan info`.
4. For the HTTP service, use the systemd unit in `linux/asm230.service`.

## 4. Python SDK

```python
from asm230 import Scanner, NoPaper, ScanFailed, ScannerNotFound

scanner = Scanner()                    # keep one object for the life of your app
scanner.info()                         # {'vendor': 'AVISION', 'model': 'ASM230', 'firmware': '0.12', 'serial': '...'}
scanner.paper_state()                  # PaperState.NONE / ENTRY / READY
page = scanner.scan(wait=60)           # waits for paper, scans one side
page.save("doc.jpg")                   # or page.jpeg (bytes), page.image() (Pillow)
front, back = scanner.scan_sides(wait=60)   # both sides in one pass
```

| Exception | Meaning | What the kiosk should do |
|---|---|---|
| `NoPaper` | No sheet inserted within `wait` seconds | Keep showing "Insert document" |
| `ScanFailed` | Jam or the sheet was pulled out | Ask the customer to take the sheet and retry; if it repeats, power-cycle the scanner |
| `ScannerNotFound` | Unplugged, no power, no driver/permission | Show "out of order", alert service |
| `Busy` | Another scan is running | Wait and retry |

The `Scanner` object is thread-safe and reconnects by itself after the scanner is unplugged or power-cycled.
Full example: `examples/python_example.py`.

## 5. HTTP service (any language)

Start: `asm230scan serve` (default `http://127.0.0.1:8230`, reachable only from the same PC).

| Request | Response |
|---|---|
| `GET /status` | `{"connected": true, "paper": "none"\|"entry"\|"ready", "busy": false}` |
| `GET /info` | `{"vendor","model","firmware","serial"}` |
| `POST /scan?wait=60` | `200` with `image/jpeg` body and headers `X-Width`, `X-Height`, `X-Dpi` |

Errors come back as JSON `{"error": code, "message": text}`:

| HTTP | `error` | Meaning |
|---|---|---|
| 404 | `not_found` | Scanner not connected or no driver |
| 408 | `no_paper` | No sheet within `wait` seconds |
| 409 | `busy` | Another scan is running |
| 500 | `scan_failed` | Jam / sheet pulled out |

`POST /scan` blocks until the scan is done, so set the client timeout to `wait` + 30 seconds.
Examples: `examples/curl.sh`, `examples/csharp/` (.NET 8), `examples/javascript_example.html` (kiosk web UI).

### Recommended kiosk flow
1. Poll `GET /status` once a second; show "Insert document" while `paper` is `none`.
2. When the customer starts the step, call `POST /scan?wait=60`.
3. On `200`, use the JPEG. On `408`, go back to step 1. On `500`, show "Please remove the document and try again".
4. If `connected` is `false`, show "out of order".

## 6. Command line

```
asm230scan info
asm230scan scan -o page.jpg --wait 60
asm230scan serve --port 8230
```
Exit code 0 = success, 1 = error (message on stderr starting with `ERROR [code]`).

## 7. Mechanical and operational notes
- Insert the sheet centred until the scanner twitches: the twitch is the rollers gripping it (`ready`).
- After a failed feed the module stays in a "jam" state until its power is cut for about 10 seconds.
  Plan a relay or an accessible power switch in the kiosk if it is unattended.
- The scanner outputs the side that faces **down** in the tray.
- Keep the USB cable under 3 m; use a powered hub only if it is USB 2.0 compliant.

## 8. Protocol notes (for porting to other languages)
Commands are 12-byte blocks sent as USB control transfers (`bmRequestType 0x40`, `bRequest 0x04`), with
bytes 1-2 = `ea a9`, byte 0 = opcode (`e2` inquiry, `e8` paper sensor, `e4` scan parameters, `e6` start,
`a8` read, `aa` write, `e3` sense, `e7` end), byte 4 = data type, bytes 8-10 = length (big-endian).
Data moves on bulk endpoint `0x02` (out) and `0x81` (in); every command ends with a 3-byte status
`ea a9 00` (OK) or `ea a9 02` (check condition → read sense with `e3`). The image arrives as JPEG
entropy-coded data without headers. See `asm230/core.py` for the exact sequence.

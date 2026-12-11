"""USB bridge: receives fridge photos from the ESP32 over the USB cable and uploads
them to Supabase Storage (same bucket and file names as the ESP32's Wi-Fi upload),
so the AI worker and the app work unchanged.

Run:  python3 esp_code/usb_bridge.py          (close the Arduino Serial Monitor first)
Stop: Ctrl+C   -> the ESP32 falls back to Wi-Fi upload automatically.
"""
import glob
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

import serial  # pip install pyserial

HERE = os.path.dirname(os.path.abspath(__file__))
SECRETS = os.path.join(HERE, "smart_fridge_esp32", "secrets.h")
BUCKET = "Photos"
SAVE_DIR = os.path.join(HERE, "usb_captures")


def read_secret(name):
    with open(SECRETS, encoding="utf-8") as f:
        m = re.search(r'#define\s+%s\s+"([^"]*)"' % name, f.read())
    if not m:
        sys.exit(f"{name} not found in secrets.h")
    return m.group(1)


SUPABASE_URL = read_secret("SECRET_SUPABASE_URL").rstrip("/")
SUPABASE_KEY = read_secret("SECRET_SUPABASE_KEY")


def upload(data, action, name=None):
    # The ESP32 sends the file name it wants (so it can find the AI result later); otherwise make one.
    if not name or not re.fullmatch(r"(input|output)_[0-9A-Za-z_]{1,40}\.jpg", name):
        name = "%s_%s_%04x.jpg" % (action, datetime.now().strftime("%Y%m%d_%H%M%S"), random.getrandbits(16))
    os.makedirs(SAVE_DIR, exist_ok=True)
    with open(os.path.join(SAVE_DIR, name), "wb") as f:
        f.write(data)  # local copy as a backup
    req = urllib.request.Request(
        f"{SUPABASE_URL}/storage/v1/object/{BUCKET}/{name}", data=data, method="POST",
        headers={"apikey": SUPABASE_KEY, "Authorization": "Bearer " + SUPABASE_KEY,
                 "Content-Type": "image/jpeg", "x-upsert": "true"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return name, r.status
    except urllib.error.HTTPError as e:
        return name, e.code
    except Exception as e:  # no internet, timeout, ...
        print("   upload error:", e)
        return name, -1


def read_exact(port, n):
    buf = b""
    deadline = time.time() + 15
    while len(buf) < n and time.time() < deadline:
        buf += port.read(n - len(buf))
    return buf


def find_port():
    ports = sorted(glob.glob("/dev/cu.usbmodem*") + glob.glob("/dev/cu.usbserial*") + glob.glob("/dev/cu.wchusbserial*"))
    return ports[0] if ports else None


def main():
    """Keeps running: if the USB cable is unplugged, waits and reconnects automatically."""
    waiting = False
    while True:
        dev = find_port()
        if not dev:
            if not waiting:
                print("[BRIDGE] ESP32 not connected - waiting for the USB cable...", flush=True)
                waiting = True
            time.sleep(1)
            continue
        waiting = False
        try:
            time.sleep(0.5)  # let macOS finish setting up the port
            port = serial.Serial(dev, 115200, timeout=0.5)
            print(f"USB bridge running on {dev} (the board restarts once now). Press INPUT/OUTPUT on the fridge. Ctrl+C to stop.", flush=True)
            serve(port)
        except (serial.SerialException, OSError) as e:
            print(f"[BRIDGE] USB connection lost ({e.__class__.__name__}) - reconnecting...", flush=True)
            time.sleep(1)


def serve(port):
    while True:
        raw = port.readline()
        if not raw:
            continue
        line = raw.decode(errors="replace").strip()
        if line == "@@HELLO":
            port.write(b"@@READY\n")
        elif line.startswith("@@IMG "):
            parts = line.split()
            action, size = parts[1], int(parts[2])
            wanted = parts[3] if len(parts) > 3 else None
            data = read_exact(port, size)
            port.readline(); port.readline()  # trailing "\n@@END\n"
            if len(data) != size or not data.startswith(b"\xff\xd8"):
                print(f"[BRIDGE] Bad transfer ({len(data)}/{size} bytes)")
                port.write(b"@@ERR 0\n")
                continue
            name, code = upload(data, action, wanted)
            ok = code in (200, 201)
            print(f"[BRIDGE] {name} ({size} bytes) -> Supabase HTTP {code} {'OK' if ok else 'FAILED'}")
            port.write(b"@@OK\n" if ok else b"@@ERR %d\n" % code)
        elif line:
            print(line, flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nBridge stopped.")

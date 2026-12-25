#!/usr/bin/env python3
"""Configure opt-in mapping. Never restarts a service."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import tempfile

import namespace_helpers as ns
from production_wrapper import firmware_fingerprint

CONF = Path("/data/conf/StableDeviceMapping")
CONFIG = CONF / "config.json"
ENABLE = CONF / "enable-experimental"
STATUS = Path("/run/StableDeviceMapping/status.json")
HOOK = Path("/opt/victronenergy/mk2-dbus/start-mk2-dbus.sh")
ns.CONFIG = CONFIG

def atomic(path, content):
    fd, tmp = tempfile.mkstemp(prefix=".sdm-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def init():
    if CONFIG.exists():
        return ns.config()
    links = sorted(Path("/dev/serial/by-id").glob("usb-VictronEnergy_MK3-USB_Interface_*-if00-port0"))
    if len(links) != 1:
        raise RuntimeError("Genau ein MK3 muss fuer Erstkonfiguration erkennbar sein")
    m = re.fullmatch(r"usb-VictronEnergy_MK3-USB_Interface_([A-Za-z0-9_-]+)-if00-port0", links[0].name)
    if not m:
        raise RuntimeError("MK3-Seriennummer nicht erkennbar")
    ns.identify(m.group(1))
    value = {"mk3_serial": m.group(1), "target_instance": 288}
    CONF.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic(CONFIG, (json.dumps(value, indent=2) + "\n").encode())
    return value

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "status", "enable-experimental", "disable"])
    opts = parser.parse_args()
    if opts.action == "init":
        print(json.dumps(init(), indent=2))
    elif opts.action == "enable-experimental":
        cfg = init()
        ns.identify(cfg["mk3_serial"])
        if "/data/StableDeviceMapping/production_wrapper.py" not in HOOK.read_text():
            raise RuntimeError("PackageManager-Hook fehlt")
        if not Path(ns.SETTINGS).is_file():
            raise RuntimeError("Original-Einstellungsdatei Instanz 288 fehlt")
        atomic(ENABLE, (firmware_fingerprint() + "\n").encode())
        print("Experimentelles Mapping fuer naechsten nativen Dienststart freigegeben. Kein Neustart.")
    elif opts.action == "disable":
        ENABLE.unlink(missing_ok=True)
        print("Kuenftige Mapping-Starts deaktiviert. Laufender Treiber unveraendert.")
    else:
        cfg = ns.config()
        result = {"enabled": ENABLE.exists(), "target_instance": 288,
                  "mk3_serial": cfg["mk3_serial"]}
        try:
            result["physical_port"] = str(ns.identify(cfg["mk3_serial"]))
        except Exception as exc:
            result["identity_error"] = str(exc)
        result["firmware_matches_enable"] = ENABLE.exists() and ENABLE.read_text().strip() == firmware_fingerprint()
        result["hook_present"] = HOOK.exists() and "/data/StableDeviceMapping/production_wrapper.py" in HOOK.read_text()
        result["native_this_boot"] = Path("/run/StableDeviceMapping/native-this-boot").exists()
        result["last_attempt"] = json.loads(STATUS.read_text()) if STATUS.is_file() else None
        print(json.dumps(result, indent=2))

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"FEHLER: {exc}", file=sys.stderr)
        sys.exit(1)

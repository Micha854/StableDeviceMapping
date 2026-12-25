#!/usr/bin/env python3
"""MK3 identity, argument and private mount namespace helpers."""
import ctypes
import json
import os
from pathlib import Path
import re
import stat
import sys

ROOT = Path(__file__).resolve().parent
CONFIG = Path("/data/conf/StableDeviceMapping/config.json")
NATIVE = {
    "/opt/victronenergy/mk2-dbus/mk2-dbus",
    "/opt/victronenergy/mk2-dbus/mk2-dbus-fw212",
}
ALIAS = Path("/dev/ttyUSB0")
SETTINGS = "/data/var/lib/mk2-dbus/mkxport-ttyUSB0.settings"
CLONE_NEWNS, MS_BIND, MS_REC, MS_PRIVATE, MNT_DETACH = (
    0x00020000, 4096, 16384, 1 << 18, 2
)


def log(message):
    print("StableDeviceMapping: " + message, file=sys.stderr, flush=True)


def config():
    cfg = json.loads(CONFIG.read_text())
    serial = cfg["mk3_serial"]
    if not isinstance(serial, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", serial):
        raise ValueError("Ungültige MK3-Seriennummer")
    if type(cfg["target_instance"]) is not int or cfg["target_instance"] != 288:
        raise ValueError("Prototyp unterstützt ausschließlich Zielinstanz 288")
    return cfg


def option_index(args, names):
    indices = [i for i, a in enumerate(args) if a in names]
    if len(indices) != 1 or indices[0] + 1 >= len(args):
        raise ValueError(f"Erwartet genau eine Option {names}")
    return indices[0] + 1


def identify(serial, directory=Path("/dev/serial/by-id"), device_dir=Path("/dev")):
    links = sorted(directory.glob("usb-VictronEnergy_MK3-USB_Interface_*-if00-port0"))
    if len(links) != 1:
        raise RuntimeError(f"Erwartet genau einen MK3-Adapter, gefunden: {len(links)}")
    expected = directory / f"usb-VictronEnergy_MK3-USB_Interface_{serial}-if00-port0"
    if links[0] != expected:
        raise RuntimeError("MK3-Seriennummer stimmt nicht überein")
    target = expected.resolve(strict=True)
    if target.parent != device_dir or not re.fullmatch(r"ttyUSB[0-9]+", target.name):
        raise RuntimeError("MK3 verweist nicht auf einen regulären ttyUSB-Port")
    if not stat.S_ISCHR(target.stat().st_mode):
        raise RuntimeError("MK3-Ziel ist kein Zeichengerät")
    return target


def plan(args, source):
    result = list(args)
    si = option_index(args, ("-s", "--serial"))
    ti = option_index(args, ("-t", "--type"))
    fi = option_index(args, ("-S", "--settings"))
    if args[ti] != "mk3":
        raise RuntimeError("Nur MK3-Verbindungen werden unterstützt")
    if Path(args[si]) != source:
        raise RuntimeError("Serial-Starter-Port passt nicht zum identifizierten MK3")
    result[si] = str(ALIAS)
    result[fi] = SETTINGS
    return result


def same_device(a, b):
    a, b = Path(a).stat(), Path(b).stat()
    return stat.S_ISCHR(a.st_mode) and stat.S_ISCHR(b.st_mode) and a.st_rdev == b.st_rdev


def check_conflict():
    import dbus
    bus = dbus.SystemBus()
    for service in bus.list_names():
        if not service.startswith("com.victronenergy.vebus."):
            continue
        if service == "com.victronenergy.vebus.ttyUSB0":
            raise RuntimeError("VE.Bus-Dienst ttyUSB0 bereits belegt")
        obj = bus.get_object(service, "/DeviceInstance", introspect=False)
        value = obj.GetValue(dbus_interface="com.victronenergy.BusItem", timeout=2)
        if int(value) == 288:
            raise RuntimeError("VE.Bus-Instanz 288 bereits belegt")


class Namespace:
    def __init__(self):
        self.libc = ctypes.CDLL(None, use_errno=True)
        self.libc.unshare.argtypes = [ctypes.c_int]
        self.libc.mount.argtypes = [ctypes.c_char_p, ctypes.c_char_p,
                                    ctypes.c_char_p, ctypes.c_ulong,
                                    ctypes.c_void_p]
        self.libc.umount2.argtypes = [ctypes.c_char_p, ctypes.c_int]
        self.bound = False

    @staticmethod
    def check(rc):
        if rc != 0:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err))

    def bind(self, source, target):
        self.check(self.libc.unshare(CLONE_NEWNS))
        # Never bind before propagation is recursively private.
        self.check(self.libc.mount(None, b"/", None, MS_REC | MS_PRIVATE, None))
        self.check(self.libc.mount(os.fsencode(source), os.fsencode(target),
                                   None, MS_BIND, None))
        self.bound = True

    def undo(self, target):
        if self.bound:
            self.check(self.libc.umount2(os.fsencode(target), MNT_DETACH))
            self.bound = False

#!/usr/bin/env python3
"""Experimental, opt-in MK3 mapping. Native fallback on failed startup."""
import json
import hashlib
import math
import os
from pathlib import Path
import signal
import sys
import time
import ctypes
import fcntl

import namespace_helpers as ns

CONF = Path("/data/conf/StableDeviceMapping")
RUN = Path("/run/StableDeviceMapping")
ENABLE = CONF / "enable-experimental"
ns.CONFIG = CONF / "config.json"
STARTUP_LIMIT = 40
FIRMWARE = Path("/opt/victronenergy/version")
CHILD = None
STOPPING = False


def log(msg):
    ns.log(msg)


def report(status, **extra):
    try:
        RUN.mkdir(mode=0o700, exist_ok=True)
        p = RUN / "status.json"
        tmp = RUN / f".status-{os.getpid()}"
        tmp.write_text(json.dumps({"status": status, **extra}, indent=2) + "\n")
        os.replace(tmp, p)
    except OSError as exc:
        log(f"Statusdatei nicht schreibbar: {exc}")
    log(f"{status}: {extra}")


def val(bus, service, path):
    return bus.get_object(service, path, introspect=False).GetValue(
        dbus_interface="com.victronenergy.BusItem", timeout=2
    )


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


class Unsafe(RuntimeError):
    """Confirmed bad state; abandon experiment immediately."""


def grid_meter(bus):
    services = [s for s in bus.list_names() if s.startswith("com.victronenergy.grid.")]
    require(len(services) == 1, "Netzzaehler nicht eindeutig verfuegbar")
    voltage = float(val(bus, services[0], "/Ac/L1/Voltage"))
    require(math.isfinite(voltage) and 200 <= voltage <= 253,
            "Netzspannung fuer experimentellen Start nicht bestaetigt")
    return str(services[0])


def ready(bus, grid, pid, port, source_rdev, alias_rdev):
    """Readiness check; it does not prove complete ESS/DVCC operation."""
    name = "com.victronenergy.vebus.ttyUSB0"
    if grid_meter(bus) != grid:
        raise Unsafe("Netzzaehler gewechselt")
    if val(bus, name, "/DeviceInstance") != 288:
        raise Unsafe("VE.Bus-Instanz ist nicht 288")
    require(val(bus, name, "/Connected") == 1, "VE.Bus noch nicht verbunden")
    require(val(bus, "com.victronenergy.system", "/VebusService") == name,
            "Systemcalc nutzt Mapping noch nicht")
    source = val(bus, "com.victronenergy.system", "/Ac/ActiveIn/Source")
    if isinstance(source, (int, float)) and source != 1:
        raise Unsafe("Netz nicht aktive Quelle")
    require(source == 1, "Aktive Netzquelle noch nicht bekannt")
    connected = val(bus, name, "/Ac/ActiveIn/Connected")
    if isinstance(connected, (int, float)) and connected != 1:
        raise Unsafe("AC-Eingang getrennt")
    require(connected == 1, "AC-Eingang noch unbekannt")
    error = val(bus, name, "/VebusError")
    if isinstance(error, (int, float)) and error != 0:
        raise Unsafe(f"VE.Bus-Fehler {error}")
    require(error == 0, "VE.Bus-Fehlerstatus noch unbekannt")
    alarm = val(bus, name, "/Alarms/GridLost")
    if isinstance(alarm, (int, float)):
        if alarm != 0:
            raise Unsafe(f"GridLost {alarm}")
    elif not (isinstance(alarm, (list, tuple)) and len(alarm) == 0):
        raise RuntimeError("GridLost ungueltig")
    battery = val(bus, "com.victronenergy.system", "/ActiveBatteryService")
    require(isinstance(battery, str) and battery.startswith("com.victronenergy.battery/"),
            "Batterie-Monitor noch nicht verfuegbar")
    prefix, _, instance = battery.partition("/")
    matched = []
    for service in bus.list_names():
        if service.startswith(prefix + "."):
            try:
                if str(val(bus, service, "/DeviceInstance")) == instance:
                    matched.append(service)
            except Exception:
                pass
    require(len(matched) == 1 and val(bus, matched[0], "/Connected") == 1,
            "Aktiver Batterie-Dienst nicht verbunden")
    # Do not continue mapping during a confirmed BatteryGuard protection
    # condition. An unknown startup status is not a successful check.
    bg = Path("/run/BatteryGuard/status.json")
    if bg.exists() or Path("/service/BatteryGuard").exists():
        data = json.loads(bg.read_text())
        if data.get("guard_active") is True:
            raise Unsafe("BatteryGuard-Schutz aktiv")
        require(data.get("guard_active") is False and data.get("grid") == "grid",
                "BatteryGuard noch nicht bereit")
        require(0 <= time.monotonic() - data["monotonic"] < max(20, 3 * data.get("interval", 5)),
                "BatteryGuard-Status veraltet")
    if Path("/service/SolarWatchdog").exists():
        require(val(bus, "com.victronenergy.solarwatchdog", "/Status") == "OK",
                "SolarWatchdog nicht OK")
    proc = Path("/proc") / str(pid)
    require(os.readlink(proc / "ns/mnt") != os.readlink("/proc/self/ns/mnt"),
            "Treiber nicht im privaten Namespace")
    require((proc / "root/dev/ttyUSB0").stat().st_rdev == source_rdev,
            "Treiber sieht nicht den MK3")
    require(ns.ALIAS.stat().st_rdev == alias_rdev and port.stat().st_rdev == source_rdev,
            "Globale USB-Zuordnung geaendert")


def on_signal(sig, _frame):
    global STOPPING
    STOPPING = True
    if CHILD:
        try:
            os.kill(CHILD, signal.SIGTERM)
        except ProcessLookupError:
            pass


def wait_child(pid, timeout):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            return status
        time.sleep(0.2)
    return None


def terminate_child(pid):
    global CHILD
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    status = wait_child(pid, 6)
    if status is None:
        # Never launch a second driver on the MK3 while the first is alive.
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        _, status = os.waitpid(pid, 0)
    CHILD = None
    return status


def native_exec(exe, args):
    os.execv(exe, [exe, *args])


def mark_failed(reason, port):
    # A failure is sticky within this boot only. No recurring remap attempts.
    try:
        RUN.mkdir(mode=0o700, exist_ok=True)
        (RUN / "native-this-boot").write_text(reason + "\n")
    except OSError:
        pass
    report("NATIVE_FALLBACK", physical_port=str(port), reason=reason)


def mapped_child(exe, args, source, source_rdev, alias_rdev, serial, parent):
    try:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        libc = ctypes.CDLL(None, use_errno=True)
        # PR_SET_PDEATHSIG: a killed supervisor cannot leave a normal orphan
        # driver continuing to access the same physical port.
        if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0 or os.getppid() != parent:
            raise RuntimeError("Supervisor nicht mehr vorhanden")
        mount = ns.Namespace()
        mount.bind(source, ns.ALIAS)
        require(ns.same_device(source, ns.ALIAS), "Bind-Mount nicht korrekt")
        require(source.stat().st_rdev == source_rdev and ns.identify(serial) == source,
                "MK3 waehrend Start gewechselt")
        native_exec(exe, args)
    except Exception as exc:
        log(f"Mapping-Kind fehlgeschlagen: {exc}")
    os._exit(1)


def firmware_fingerprint():
    return hashlib.sha256(FIRMWARE.read_bytes()).hexdigest()


def launch(exe, args):
    global CHILD
    require(exe in ns.NATIVE, "Nicht zugelassener Originaltreiber")
    if not ENABLE.is_file() or (RUN / "native-this-boot").exists():
        native_exec(exe, args)
    try:
        require(ENABLE.read_text().strip() == firmware_fingerprint(),
                "OS-Version seit experimenteller Freigabe geaendert")
    except Exception as exc:
        mark_failed(str(exc), None)
        native_exec(exe, args)
    source = None
    lock = None
    try:
        import dbus
        cfg = ns.config()
        serial = cfg["mk3_serial"]
        source = ns.identify(serial)
        mapped = ns.plan(args, source)
        if source == ns.ALIAS:
            native_exec(exe, args)
        require(ns.ALIAS.exists(), "ttyUSB0 fehlt")
        require(Path(ns.SETTINGS).is_file() and not Path(ns.SETTINGS).is_symlink(),
                "Einstellungsdatei Instanz 288 fehlt")
        ns.check_conflict()
        bus = dbus.SystemBus()
        # If grid status is not already available before remapping, choose
        # native immediately rather than delaying essential boot/off-grid use.
        grid = grid_meter(bus)
        RUN.mkdir(mode=0o700, exist_ok=True)
        lock = (RUN / "driver.lock").open("a")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.close()
            log("Anderer MK3-Mapping-Prozess haelt Lock; kein zweiter Treiberstart")
            return 1
        source_rdev = source.stat().st_rdev
        alias_rdev = ns.ALIAS.stat().st_rdev
    except Exception as exc:
        if lock:
            lock.close()
        mark_failed(str(exc), source)
        native_exec(exe, args)
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    report("MAPPING_START", physical_port=str(source), target_instance=288)
    parent = os.getpid()
    try:
        pid = os.fork()
    except OSError as exc:
        lock.close()
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        mark_failed(f"Treiberprozess nicht erzeugt: {exc}", source)
        native_exec(exe, args)
    if pid == 0:
        mapped_child(exe, mapped, source, source_rdev, alias_rdev, serial, parent)
    CHILD = pid
    end = time.monotonic() + STARTUP_LIMIT
    consecutive = 0
    reason = "Startup-Zeitlimit"
    try:
        while not STOPPING and time.monotonic() < end:
            done, status = os.waitpid(pid, os.WNOHANG)
            if done:
                CHILD = None
                raise RuntimeError(f"Originaltreiber beendet: {status}")
            try:
                ready(bus, grid, pid, source, source_rdev, alias_rdev)
                consecutive += 1
                if consecutive >= 3:
                    report("MAPPED", physical_port=str(source), instance=288,
                           driver_pid=pid, experimental=True)
                    break
            except Unsafe:
                raise
            except Exception as exc:
                consecutive = 0
                reason = str(exc)
            time.sleep(1)
        if not STOPPING and consecutive < 3:
            raise RuntimeError(reason)
        while CHILD and not STOPPING:
            done, status = os.waitpid(pid, os.WNOHANG)
            if done:
                CHILD = None
                raise RuntimeError(f"Isolierter Treiber unerwartet beendet: {status}")
            time.sleep(0.5)
    except Exception as exc:
        reason = str(exc)
    finally:
        if CHILD:
            terminate_child(pid)
        lock.close()
    if STOPPING:
        return 0
    mark_failed(reason, source)
    # Check that native serial-starter arguments still target this exact MK3.
    if ns.identify(serial) != source:
        log("MK3 entfernt/neu zugeordnet; Serial-Starter uebernimmt")
        return 1
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    native_exec(exe, args)


if __name__ == "__main__":
    try:
        sys.exit(launch(sys.argv[1], sys.argv[2:]))
    except Exception as exc:
        log(f"Abbruch: {exc}")
        sys.exit(1)

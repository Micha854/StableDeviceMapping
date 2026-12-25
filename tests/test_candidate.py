from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import namespace_helpers as ns
import production_wrapper as prod

EXE = "/opt/victronenergy/mk2-dbus/mk2-dbus"
ARGS = ["-s", "/dev/ttyUSB4", "-t", "mk3", "--settings",
        "/data/var/lib/mk2-dbus/mkxport-ttyUSB4.settings"]

class ExecCalled(BaseException):
    pass

class CandidateTests(unittest.TestCase):
    def test_map_only_correct_mk3_and_settings(self):
        changed = ns.plan(ARGS, Path("/dev/ttyUSB4"))
        self.assertEqual(changed, ["-s", "/dev/ttyUSB0", "-t", "mk3", "--settings", ns.SETTINGS])
        self.assertEqual(ARGS[1], "/dev/ttyUSB4")

    def test_other_serial_port_rejected(self):
        with self.assertRaises(RuntimeError):
            ns.plan(ARGS, Path("/dev/ttyUSB3"))

    def test_no_enable_uses_native_with_no_fork(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            with patch.object(prod, "ENABLE", base / "absent"), \
                 patch.object(prod, "RUN", base), \
                 patch.object(prod, "native_exec", side_effect=ExecCalled) as execute, \
                 patch.object(prod.os, "fork", side_effect=AssertionError("must not fork")):
                with self.assertRaises(ExecCalled):
                    prod.launch(EXE, ARGS)
                execute.assert_called_once_with(EXE, ARGS)

    def test_fallback_latch_uses_native(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            enabled = base / "enabled"
            enabled.touch()
            (base / "native-this-boot").touch()
            with patch.object(prod, "ENABLE", enabled), patch.object(prod, "RUN", base), \
                 patch.object(prod, "native_exec", side_effect=ExecCalled) as execute:
                with self.assertRaises(ExecCalled):
                    prod.launch(EXE, ARGS)
                execute.assert_called_once_with(EXE, ARGS)

    def test_true_grid_alarm_rejected(self):
        values = {"/DeviceInstance": 288, "/Connected": 1,
                  "/VebusService": "com.victronenergy.vebus.ttyUSB0",
                  "/Ac/ActiveIn/Source": 1, "/Ac/ActiveIn/Connected": 1,
                  "/VebusError": 0, "/Alarms/GridLost": 1}
        with patch.object(prod, "grid_meter", return_value="grid"), \
             patch.object(prod, "val", side_effect=lambda bus, service, path: values[path]):
            with self.assertRaises(prod.Unsafe):
                prod.ready(Mock(), "grid", 100, Path("/dev/ttyUSB4"), 1, 2)

    def test_wrong_instance_rejected(self):
        with patch.object(prod, "grid_meter", return_value="grid"), \
             patch.object(prod, "val", return_value=289):
            with self.assertRaises(prod.Unsafe):
                prod.ready(Mock(), "grid", 100, Path("/dev/ttyUSB4"), 1, 2)

if __name__ == "__main__":
    unittest.main()

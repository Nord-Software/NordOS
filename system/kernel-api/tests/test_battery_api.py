import tempfile
import unittest
from pathlib import Path

from nord_kernel_api.adapters.linux_battery import battery_state
from nord_kernel_api.api import KernelAPIError


class BatteryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def device(self, name, **attributes):
        path = self.root / name
        path.mkdir()
        for key, value in attributes.items():
            (path / key).write_text(str(value))

    def test_no_battery(self):
        self.assertEqual(battery_state(self.root), {
            "external_power": None,
            "batteries": [],
        })

    def test_charging(self):
        self.device("AC", type="Mains", online=1)
        self.device(
            "BAT0", type="Battery", present=1,
            status="Charging", capacity=75,
            energy_now=30000, energy_full=40000,
            power_now=10000,
        )
        self.assertEqual(battery_state(self.root), {
            "external_power": True,
            "batteries": [{
                "id": "BAT0",
                "percentage": 75,
                "status": "charging",
                "remaining_seconds": 3600,
            }],
        })

    def test_discharging(self):
        self.device("AC", type="Mains", online=0)
        self.device(
            "BAT0", type="Battery",
            status="Discharging", capacity=50,
            energy_now=20000, power_now=10000,
        )
        state = battery_state(self.root)
        self.assertFalse(state["external_power"])
        self.assertEqual(state["batteries"][0], {
            "id": "BAT0",
            "percentage": 50,
            "status": "discharging",
            "remaining_seconds": 7200,
        })

    def test_reported_remaining_time(self):
        self.device(
            "BAT0", type="Battery",
            status="Discharging", capacity=50,
            time_to_empty_now=1800,
        )
        self.assertEqual(
            battery_state(self.root)["batteries"][0]
            ["remaining_seconds"], 1800,
        )

    def test_full_battery(self):
        self.device(
            "BAT0", type="Battery",
            status="Full", capacity=100,
        )
        battery = battery_state(self.root)["batteries"][0]
        self.assertEqual(battery["percentage"], 100)
        self.assertEqual(battery["status"], "full")
        self.assertIsNone(battery["remaining_seconds"])

    def test_invalid_readings(self):
        self.device(
            "BAT0", type="Battery",
            status="Invalid", capacity=150,
        )
        battery = battery_state(self.root)["batteries"][0]
        self.assertIsNone(battery["percentage"])
        self.assertEqual(battery["status"], "unknown")
        self.assertIsNone(battery["remaining_seconds"])

    def test_peripheral_battery_excluded(self):
        self.device(
            "mouse", type="Battery",
            scope="Device", capacity=90,
        )
        self.assertEqual(battery_state(self.root)["batteries"], [])

    def test_absent_battery_excluded(self):
        self.device("BAT0", type="Battery", present=0)
        self.assertEqual(battery_state(self.root)["batteries"], [])

    def test_unavailable_subsystem(self):
        with self.assertRaises(KernelAPIError):
            battery_state(self.root / "missing")


if __name__ == "__main__":
    unittest.main()

"""LINKY-01 sans Home Assistant : continuité des entités de HA-01 et lecture de /proc."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "config/linky-01"

STAT = "cpu  {user} 0 0 {idle} 0 0 0 0 0 0\nbtime 1798045200\n"
MEMINFO = "MemTotal: 1000 kB\nMemAvailable: 750 kB\nSwapTotal: 200 kB\nSwapFree: 150 kB\n"
ROUTE = "Iface Destination Gateway\neth0 00000000 0101A8C0\neth0 0001A8C0 00000000\n"
DEVICES = "a\nb\n    lo: 9 0 0 0 0 0 0 0 9 0\n  eth0: {rx} 0 0 0 0 0 0 0 {tx} 0\n"


def load():
    spec = importlib.util.spec_from_file_location("rpi_linky_systeme", ROOT / "rpi_linky_systeme.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DiscoveryTests(unittest.TestCase):
    def test_keeps_the_identity_of_the_former_automation(self):
        """Un identifiant changé créerait une nouvelle entité et couperait l'historique."""
        former = {
            "cpu": ("rpi_linky_cpu", "sensor.rpi_linky_cpu", "cpu", "%"),
            "memory": ("rpi_linky_memory", "sensor.rpi_linky_memoire", "memory", "%"),
            "disk": ("rpi_linky_disk", "sensor.rpi_linky_disque", "disk", "%"),
            "temperature": (
                "rpi_linky_cpu_temperature",
                "sensor.rpi_linky_temperature_cpu",
                "temperature",
                "°C",
            ),
            "swap": ("rpi_linky_swap", "sensor.rpi_linky_swap", "swap", "%"),
            "load": ("rpi_linky_load_1m", "sensor.rpi_linky_charge_1_min", "load_1m", None),
            "network_in": (
                "rpi_linky_network_in",
                "sensor.rpi_linky_debit_reseau_entrant",
                "network_in",
                "kB/s",
            ),
            "network_out": (
                "rpi_linky_network_out",
                "sensor.rpi_linky_debit_reseau_sortant",
                "network_out",
                "kB/s",
            ),
            "boot": ("rpi_linky_last_boot", "sensor.rpi_linky_dernier_demarrage", "last_boot", None),
        }
        payload = load().discovery()
        self.assertEqual(payload["device"], {"identifiers": ["rpi_linky"], "name": "RPI-Linky"})
        self.assertEqual(
            {
                key: (
                    item["unique_id"],
                    item["default_entity_id"],
                    item["state_topic"].removeprefix("ohana/rpi-linky/system/"),
                    item.get("unit_of_measurement"),
                )
                for key, item in payload["components"].items()
            },
            former,
        )
        self.assertNotIn("state_class", payload["components"]["boot"])


class SystemTests(unittest.TestCase):
    def test_measures_between_two_reads(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "net").mkdir()
            zone = root / "class/thermal/thermal_zone0"
            zone.mkdir(parents=True)
            (zone / "temp").write_text("48312\n")
            (root / "meminfo").write_text(MEMINFO)
            (root / "loadavg").write_text("0.42 0.1 0.1 1/99 1\n")
            (root / "net/route").write_text(ROUTE)

            def state(user, idle, rx, tx):
                (root / "stat").write_text(STAT.format(user=user, idle=idle))
                (root / "net/dev").write_text(DEVICES.format(rx=rx, tx=tx))

            system = load().System(proc=root, sys=root)
            state(100, 900, 0, 0)
            first = system.read(0.0)
            self.assertNotIn("cpu", first)
            self.assertNotIn("network_in", first)
            state(125, 975, 5_000_000, 1_000_000)
            second = system.read(10.0)
            self.assertEqual(second["cpu"], "25.0")
            self.assertEqual((second["network_in"], second["network_out"]), ("500.00", "100.00"))
            self.assertEqual((second["memory"], second["swap"]), ("25.0", "25.0"))
            self.assertEqual((second["temperature"], second["load_1m"]), ("48.3", "0.42"))
            self.assertRegex(second["last_boot"], r"\+0[12]:00$")

            # Réseau coupé : les autres mesures continuent.
            (root / "net/route").write_text("Iface Destination Gateway\n")
            self.assertNotIn("network_in", system.read(20.0))


class PackageTests(unittest.TestCase):
    def test_every_installed_file_is_in_the_archive(self):
        archive = (ROOT / "preparer.py").read_text(encoding="utf-8")
        for path in ROOT.iterdir():
            if path.is_file() and path.name != "preparer.py":
                self.assertIn(f'"{path.name}"', archive)


if __name__ == "__main__":
    unittest.main()

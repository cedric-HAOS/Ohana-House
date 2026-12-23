"""Publie l'état de LINKY-01 vers HA-01 par MQTT, avec découverte automatique.

Remplace l'automatisation « Ohana - Publication système RPI-Linky » de l'ancien Home Assistant de
LINKY-01 : mêmes sujets et mêmes identifiants, donc HA-01 garde ses entités et leur historique.
Broker et identifiants : ceux de la téléinformation (/etc/teleinfo2mqtt.env).
"""

from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

INTERVAL_SECONDS = 30
STATE_TOPIC = "ohana/rpi-linky/system/"
CONFIG_TOPIC = "homeassistant/device/rpi_linky/config"

PERCENT = {"unit_of_measurement": "%", "suggested_display_precision": 1}
# Unité des mesures déjà enregistrées par HA-01 : la changer couperait leurs statistiques.
RATE = {"unit_of_measurement": "kB/s", "suggested_display_precision": 2}
# clé : (sujet, nom, unique_id, default_entity_id, particularités)
SENSORS = {
    "cpu": ("cpu", "CPU", "cpu", "cpu", {**PERCENT, "icon": "mdi:cpu-64-bit"}),
    "memory": ("memory", "Mémoire", "memory", "memoire", {**PERCENT, "icon": "mdi:memory"}),
    "disk": ("disk", "Disque", "disk", "disque", {**PERCENT, "icon": "mdi:harddisk"}),
    "temperature": (
        "temperature",
        "Température CPU",
        "cpu_temperature",
        "temperature_cpu",
        {"device_class": "temperature", "unit_of_measurement": "°C", "suggested_display_precision": 1},
    ),
    "swap": ("swap", "Swap", "swap", "swap", {**PERCENT, "icon": "mdi:swap-horizontal"}),
    "load": (
        "load_1m",
        "Charge 1 min",
        "load_1m",
        "charge_1_min",
        {"suggested_display_precision": 2, "icon": "mdi:gauge"},
    ),
    "network_in": (
        "network_in",
        "Débit réseau entrant",
        "network_in",
        "debit_reseau_entrant",
        {**RATE, "icon": "mdi:download-network-outline"},
    ),
    "network_out": (
        "network_out",
        "Débit réseau sortant",
        "network_out",
        "debit_reseau_sortant",
        {**RATE, "icon": "mdi:upload-network-outline"},
    ),
    "boot": (
        "last_boot",
        "Dernier démarrage",
        "last_boot",
        "dernier_demarrage",
        {"device_class": "timestamp", "icon": "mdi:restart"},
    ),
}


def discovery() -> dict[str, object]:
    components = {}
    for key, (topic, name, unique_id, entity_id, extra) in SENSORS.items():
        components[key] = {
            "platform": "sensor",
            "name": name,
            "unique_id": f"rpi_linky_{unique_id}",
            "default_entity_id": f"sensor.rpi_linky_{entity_id}",
            "state_topic": STATE_TOPIC + topic,
            "entity_category": "diagnostic",
            "expire_after": 180,
            **({} if key == "boot" else {"state_class": "measurement"}),
            **extra,
        }
    return {
        "device": {"identifiers": ["rpi_linky"], "name": "RPI-Linky"},
        "origin": {"name": "LINKY-01"},
        "components": components,
    }


def cpu_times(stat: str) -> tuple[int, int]:
    """Temps processeur total et inactif, d'après /proc/stat."""
    values = [int(value) for value in stat.splitlines()[0].split()[1:9]]
    return sum(values), values[3] + values[4]


def memory(meminfo: str) -> tuple[float, float]:
    """Mémoire et swap utilisés, en pourcentage."""
    values = {line.split(":")[0]: int(line.split()[1]) for line in meminfo.splitlines() if ":" in line}
    ram = 100 * (1 - values["MemAvailable"] / values["MemTotal"])
    swap = 100 * (1 - values["SwapFree"] / values["SwapTotal"]) if values["SwapTotal"] else 0.0
    return ram, swap


def network_bytes(devices: str, route: str) -> tuple[int, int]:
    """Octets reçus et envoyés par l'interface de la route par défaut."""
    default = [line.split()[0] for line in route.splitlines()[1:] if line.split()[1] == "00000000"]
    for line in devices.splitlines()[2:]:
        name, _, counters = line.partition(":")
        if default and name.strip() == default[0]:
            fields = counters.split()
            return int(fields[0]), int(fields[8])
    raise OSError("aucune route par défaut")


class System:
    """Lit /proc et /sys ; les débits et le processeur se mesurent entre deux lectures."""

    def __init__(self, proc: Path = Path("/proc"), sys: Path = Path("/sys")) -> None:
        self.proc = proc
        self.thermal = sys / "class/thermal/thermal_zone0/temp"
        self.previous: tuple[float, tuple[int, int], tuple[int, int] | None] | None = None

    def read(self, now: float) -> dict[str, str]:
        stat = (self.proc / "stat").read_text()
        ram, swap = memory((self.proc / "meminfo").read_text())
        disk = shutil.disk_usage("/")
        boot = next(int(line.split()[1]) for line in stat.splitlines() if line.startswith("btime"))
        values = {
            "memory": f"{ram:.1f}",
            "swap": f"{swap:.1f}",
            "disk": f"{100 * disk.used / (disk.used + disk.free):.1f}",
            "load_1m": (self.proc / "loadavg").read_text().split()[0],
            "last_boot": datetime.fromtimestamp(boot, ZoneInfo("Europe/Paris")).isoformat(),
        }
        try:
            values["temperature"] = f"{int(self.thermal.read_text()) / 1000:.1f}"
        except OSError:
            pass
        try:
            network = network_bytes(
                (self.proc / "net/dev").read_text(), (self.proc / "net/route").read_text()
            )
        except OSError:
            network = None
        cpu = cpu_times(stat)
        if self.previous is not None:
            before, old_cpu, old_network = self.previous
            total, idle = cpu[0] - old_cpu[0], cpu[1] - old_cpu[1]
            if total > 0:
                values["cpu"] = f"{100 * (1 - idle / total):.1f}"
            if network and old_network and now > before:
                for topic, new, old in zip(("network_in", "network_out"), network, old_network):
                    values[topic] = f"{max(0, new - old) / (now - before) / 1000:.2f}"
        self.previous = (now, cpu, network)
        return values


def main() -> None:
    import paho.mqtt.client as mqtt

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    if os.environ.get("MQTT_USER"):
        client.username_pw_set(os.environ["MQTT_USER"], os.environ.get("MQTT_PASSWORD"))

    def connected(client, userdata, flags, reason, properties) -> None:
        print(f"MQTT : {reason}", flush=True)
        if not reason.is_failure:
            client.publish(CONFIG_TOPIC, json.dumps(discovery(), ensure_ascii=False), retain=True)

    client.on_connect = connected
    url = urlsplit(os.environ["MQTT_URL"])
    client.connect_async(url.hostname, url.port or 1883)
    client.loop_start()

    system = System()
    system.read(time.monotonic())
    time.sleep(5)
    while True:
        values = system.read(time.monotonic())
        # Hors connexion, ne rien empiler : des mesures périmées n'intéressent pas HA-01.
        if client.is_connected():
            for topic, value in values.items():
                client.publish(STATE_TOPIC + topic, value)
        time.sleep(INTERVAL_SECONDS)


if __name__ == "__main__":
    main()

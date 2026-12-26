#!/usr/bin/python3 -I
"""Seules actions permises à l'Agent d'INFRA-01 sur LINKY-01, par SSH et en lecture seule.

    journal DEBUT FIN    lignes utiles du journal entre deux instants (secondes Unix)
    sauvegarde           archive tar des réglages, vers la sortie standard

Appelé avec les droits root par la commande imposée dans authorized_keys (voir install.sh) : la
demande reçue n'est jamais exécutée, seulement comparée à ces deux formes.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tarfile
from datetime import datetime
from pathlib import Path

UNITS = ("teleinfo2mqtt.service", "adguardhome.service", "rpi-linky-systeme.service")
MAX_ENTRIES = "20000"
# Restaurer : extraire l'archive à la racine d'une carte neuve, puis lancer install.sh.
REQUIRED_FILES = ("/etc/teleinfo2mqtt.env", "/var/lib/adguardhome/AdGuardHome.yaml")
OPTIONAL_FILES = ("/var/lib/ohana-acces/.ssh/authorized_keys",)
# Messages sans gravité, notés comme erreurs ou sans niveau : son absent, journal DNS vide, connexion.
HARMLESS = re.compile(
    r"alsa_restore_std|closing query log: flushing log buffer: nothing to write|^MQTT : Success$"
)
BUNYAN_LEVELS = {40: "WARNING", 50: "ERROR", 60: "FATAL"}


def readable(entry: dict[str, object]) -> str | None:
    """Texte utile d'une entrée du journal, ou None pour l'activité normale."""
    message = entry.get("MESSAGE")
    if isinstance(message, list):
        message = bytes(message).decode("utf-8", errors="replace")
    if not isinstance(message, str) or not message.strip() or HARMLESS.search(message):
        return None
    priority = int(str(entry.get("PRIORITY", "6")))
    if entry.get("SYSLOG_IDENTIFIER") == "systemd":
        # Les démarrages et arrêts demandés ne sont pas des anomalies ; les relances, si.
        unusual = "Scheduled restart job" in message or "Main process exited" in message
        return message if priority <= 4 or unusual else None
    if entry.get("_SYSTEMD_UNIT") == "teleinfo2mqtt.service" and message.startswith("{"):
        try:
            record = json.loads(message)
        except ValueError:
            return message
        level = BUNYAN_LEVELS.get(record.get("level"))
        if level is None:
            return None
        error = record.get("err")
        parts = [record.get("msg"), error.get("message") if isinstance(error, dict) else None]
        unique = dict.fromkeys(str(part) for part in parts if part)
        return " ".join([level, " : ".join(unique)])
    if re.search(r"\[(?:info|debug)\]|\b(?:INFO|DEBUG)\b", message) and priority > 4:
        return None
    # « Killed process » du noyau ne dit pas que c'est une erreur : sa priorité, si.
    return f"ERROR {message}" if priority <= 3 else message


def line(entry: dict[str, object]) -> str | None:
    text = readable(entry)
    if text is None:
        return None
    moment = datetime.fromtimestamp(int(str(entry["__REALTIME_TIMESTAMP"])) / 1_000_000).astimezone()
    unit = str(entry.get("_SYSTEMD_UNIT", ""))
    name = unit.removesuffix(".service") if unit in UNITS else entry.get("SYSLOG_IDENTIFIER", "?")
    pid = entry.get("_PID")
    source = f"{name}[{pid}]" if pid else name
    return f"{moment.isoformat(timespec='milliseconds')} linky-01 {source}: " + " ".join(text.split())


def journal(start: str, end: str) -> None:
    entries: dict[str, dict[str, object]] = {}
    units = [f"--unit={unit}" for unit in UNITS]
    # Les services d'Ohana, et toute erreur du reste de la machine : mémoire, carte SD, alimentation.
    for selection in (units, ["--priority=err"]):
        command = ["journalctl", f"--since=@{start}", f"--until=@{end}", f"--lines={MAX_ENTRIES}"]
        output = subprocess.run(
            [*command, "--output=json", "--quiet", "--no-pager", *selection],
            check=True,
            stdout=subprocess.PIPE,
        ).stdout
        for raw in output.splitlines():
            entry = json.loads(raw)
            entries[str(entry["__CURSOR"])] = entry
    for entry in sorted(entries.values(), key=lambda item: int(str(item["__REALTIME_TIMESTAMP"]))):
        text = line(entry)
        if text is not None:
            print(text)


def sauvegarde() -> None:
    missing = [name for name in REQUIRED_FILES if not Path(name).is_file()]
    if missing:
        sys.exit("fichiers absents : " + ", ".join(missing))
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as archive:
        for name in (*REQUIRED_FILES, *OPTIONAL_FILES):
            if Path(name).is_file():
                archive.add(name, arcname=name.lstrip("/"), recursive=False)


def main(request: str) -> None:
    window = re.fullmatch(r"journal ([0-9]{1,12}) ([0-9]{1,12})", request)
    if window:
        journal(*window.groups())
    elif request == "sauvegarde":
        sauvegarde()
    else:
        sys.exit("demande refusée : seuls « journal » et « sauvegarde » sont permis")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")

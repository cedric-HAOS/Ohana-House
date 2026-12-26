"""Accès de l'Agent à LINKY-01 : deux demandes seulement, et un journal sans bruit."""

import importlib.util
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[2] / "config/linky-01/ohana_acces.py"


def load():
    spec = importlib.util.spec_from_file_location("ohana_acces", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def entry(message, *, unit="teleinfo2mqtt.service", ident="node", priority="6"):
    return {
        "MESSAGE": message,
        "PRIORITY": priority,
        "SYSLOG_IDENTIFIER": ident,
        "_SYSTEMD_UNIT": unit,
        "_PID": "42",
        "__REALTIME_TIMESTAMP": "1798316178000000",
        "__CURSOR": str(id(message)),
    }


def bunyan(level, msg, **extra):
    return json.dumps({"name": "teleinfo2mqtt", "level": level, "msg": msg, **extra})


class RequestTests(unittest.TestCase):
    def test_anything_else_is_refused_and_never_executed(self):
        module = load()
        with mock.patch.object(subprocess, "run") as run:
            for request in (
                "", "bash", "journal", "journal 1", "journal 1 2; id", "journal 1 2\n",
                "journal -1 2", "sauvegarde /etc/shadow", "journal 1 $(id)",
            ):
                with self.subTest(request=request), self.assertRaises(SystemExit):
                    module.main(request)
            run.assert_not_called()


class JournalTests(unittest.TestCase):
    def test_keeps_faults_and_drops_normal_activity(self):
        module = load()
        denied = "Error: Permission denied, cannot open /dev/serial0"
        cases = (
            (entry(bunyan(30, "Starting teleinfo2mqtt with configuration")), None),
            (entry(bunyan(50, "Unable to open", err={"message": denied})), f"ERROR Unable to open : {denied}"),
            (entry(bunyan(40, "Corrupted line received")), "WARNING Corrupted line received"),
            (entry("Started teleinfo2mqtt.service", ident="systemd"), None),
            (
                entry("teleinfo2mqtt.service: Scheduled restart job, restart counter is at 8.", ident="systemd"),
                "teleinfo2mqtt.service: Scheduled restart job, restart counter is at 8.",
            ),
            (entry("2026/12/26 21:16:18 [info] dns ready", unit="adguardhome.service"), None),
            (
                entry("2026/12/26 21:16:18 [error] upstream timeout", unit="adguardhome.service"),
                "2026/12/26 21:16:18 [error] upstream timeout",
            ),
            (
                entry("Out of memory: Killed process 7", unit="", ident="kernel", priority="3"),
                "ERROR Out of memory: Killed process 7",
            ),
            (entry("MQTT : Success", unit="rpi-linky-systeme.service"), None),
            (entry("MQTT : Not authorized", unit="rpi-linky-systeme.service"), "MQTT : Not authorized"),
            (
                entry(
                    '90-alsa-restore.rules:18 GOTO="alsa_restore_std" has no matching label, ignoring.',
                    unit="systemd-udevd.service",
                    ident="systemd-udevd",
                    priority="3",
                ),
                None,
            ),
            (
                entry(
                    "2026/12/26 21:41:00.1 [error] closing query log: flushing log buffer: "
                    "nothing to write to a file",
                    unit="adguardhome.service",
                ),
                None,
            ),
            (entry(list("mémoire".encode()), unit="", priority="3"), "ERROR mémoire"),
        )
        for item, expected in cases:
            with self.subTest(item=item["MESSAGE"]):
                self.assertEqual(module.readable(item), expected)

    def test_names_the_service_and_merges_both_selections_in_order(self):
        module = load()
        late = {**entry("b"), "__REALTIME_TIMESTAMP": "1798316179000000", "__CURSOR": "b"}
        early = {**entry("a", unit="", ident="kernel", priority="3"), "__CURSOR": "a"}
        early.pop("_PID")
        outputs = [json.dumps(late), f"{json.dumps(early)}\n{json.dumps(late)}"]
        results = [mock.Mock(stdout=text.encode()) for text in outputs]
        shown = io.StringIO()
        with mock.patch.object(subprocess, "run", side_effect=results), redirect_stdout(shown):
            module.main("journal 1798316000 1798317000")
        lines = shown.getvalue().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertRegex(lines[0], r"^2026-12-26T\d\d:\d\d:18\.000[+-]\d\d:\d\d linky-01 kernel: ERROR a$")
        self.assertTrue(lines[1].endswith("linky-01 teleinfo2mqtt[42]: b"))


class BackupTests(unittest.TestCase):
    def test_archive_holds_the_settings_or_nothing(self):
        module = load()
        with tempfile.TemporaryDirectory() as folder:
            present = Path(folder) / "teleinfo2mqtt.env"
            present.write_text("A=1\n")
            output = mock.Mock(buffer=io.BytesIO())
            module.OPTIONAL_FILES = (f"{folder}/absent",)
            module.REQUIRED_FILES = (present.as_posix(),)
            with mock.patch.object(sys, "stdout", output):
                module.main("sauvegarde")
            with tarfile.open(fileobj=io.BytesIO(output.buffer.getvalue())) as archive:
                self.assertEqual([Path(name).name for name in archive.getnames()], ["teleinfo2mqtt.env"])
            module.REQUIRED_FILES = (f"{folder}/absent",)
            with self.assertRaisesRegex(SystemExit, "absents"):
                module.main("sauvegarde")


if __name__ == "__main__":
    unittest.main()

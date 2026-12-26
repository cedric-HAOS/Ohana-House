"""Prépare sur le PC l'archive d'installation de LINKY-01 (sans Home Assistant).

    python config/linky-01/preparer.py

Réunit teleinfo2mqtt (version étiquetée d'Ohana-hassio-addons, avec ses dépendances) et AdGuard Home
(somme SHA-256 vérifiée) dans ``linky-01.tar.gz``. Le Raspberry Pi n'a alors rien à compiler ni à
télécharger, hormis les paquets Debian. L'archive ne contient aucun secret.
Prérequis : git et Node.js (npm).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
GITHUB = HERE.parents[2]
TELEINFO_TAG = "teleinfo2mqtt-9.0.6-ohana.4"
# Même version que ZWAVE-01, d'où adguardhome-sync recopie la configuration.
ADGUARD_VERSION = "v0.107.80"
ADGUARD_SHA256 = {
    "arm64": "d5e17d0d724418ddef8b7723ed8ade7eef4e621ec5b0e43a341859cca71a3d8f",
    "amd64": "28593bc761d71469abdbc6f39ca42cbed763ec92b63082c729177b037ed51d18",
}
SERIAL_PREBUILD = {"arm64": "linux-arm64", "amd64": "linux-x64"}
OWN_FILES = (
    "install.sh",
    "adguardhome.service",
    "teleinfo2mqtt.service",
    "rpi-linky-systeme.service",
    "rpi_linky_systeme.py",
    "ohana_acces.py",
)
EXECUTABLES = {"linky-01/install.sh", "linky-01/AdGuardHome"}


def teleinfo(addons: Path, arch: str, work: Path) -> Path:
    """Extrait l'application étiquetée et installe ses dépendances, sans les outils de test."""
    prefix = "teleinfo2mqtt/app"
    archive = subprocess.run(
        ["git", "-C", str(addons), "archive", TELEINFO_TAG, prefix], check=True, capture_output=True
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(work, filter="data")
    app = work / prefix
    npm = shutil.which("npm")
    if npm is None:
        raise SystemExit("npm introuvable : installez Node.js")
    subprocess.run(
        [npm, "ci", "--omit=dev", "--omit=optional", "--ignore-scripts", "--no-audit", "--no-fund"],
        cwd=app,
        check=True,
    )
    # Le port série est livré précompilé pour chaque système : ne garder que celui de la cible.
    prebuilds = app / "node_modules/@serialport/bindings-cpp/prebuilds"
    for folder in prebuilds.iterdir():
        if folder.name != SERIAL_PREBUILD[arch]:
            shutil.rmtree(folder)
    if not list(prebuilds.glob("*/*glibc.node")):
        raise SystemExit("port série précompilé introuvable")
    for test in app.glob("**/*.test.js"):
        if "node_modules" not in test.relative_to(app).parts:
            test.unlink()
    return app


def adguard(arch: str) -> bytes:
    url = (
        "https://github.com/AdguardTeam/AdGuardHome/releases/download/"
        f"{ADGUARD_VERSION}/AdGuardHome_linux_{arch}.tar.gz"
    )
    with urllib.request.urlopen(url, timeout=120) as response:
        content = response.read()
    if hashlib.sha256(content).hexdigest() != ADGUARD_SHA256[arch]:
        raise SystemExit("AdGuard Home : somme SHA-256 inattendue, archive refusée")
    with tarfile.open(fileobj=io.BytesIO(content)) as tar:
        return tar.extractfile("./AdGuardHome/AdGuardHome").read()


def normalize(info: tarfile.TarInfo) -> tarfile.TarInfo:
    """Windows ne connaît pas les droits Unix : les fixer ici."""
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    info.mode = 0o755 if info.isdir() or info.name in EXECUTABLES else 0o644
    return info


def add_bytes(tar: tarfile.TarFile, name: str, content: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(content)
    tar.addfile(normalize(info), io.BytesIO(content))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--arch", choices=sorted(ADGUARD_SHA256), default="arm64")
    parser.add_argument("--addons", type=Path, default=GITHUB / "Ohana-hassio-addons")
    parser.add_argument("--sortie", type=Path, default=GITHUB / "linky-01-installation")
    args = parser.parse_args()

    args.sortie.mkdir(parents=True, exist_ok=True)
    target = args.sortie / "linky-01.tar.gz"
    with tempfile.TemporaryDirectory() as folder:
        app = teleinfo(args.addons, args.arch, Path(folder))
        with tarfile.open(target, "w:gz") as tar:
            for name in OWN_FILES:
                content = (HERE / name).read_bytes().replace(b"\r\n", b"\n")
                add_bytes(tar, f"linky-01/{name}", content)
            add_bytes(tar, "linky-01/AdGuardHome", adguard(args.arch))
            tar.add(app, "linky-01/teleinfo2mqtt", filter=normalize)
    print(f"{target} ({target.stat().st_size // 1_000_000} Mo)")


if __name__ == "__main__":
    main()

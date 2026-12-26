#!/bin/bash
# Installe LINKY-01 sur Raspberry Pi OS Lite 64 bits (Debian 13), sans Home Assistant.
#
#     sudo bash install.sh reglages.yaml    # première installation
#     sudo bash install.sh                  # mise à jour : garde les réglages en place
#     sudo bash install.sh --cle 'ssh-ed25519 …'   # idem, et autorise l'Agent d'INFRA-01
#
# reglages.yaml : configuration de l'add-on teleinfo2mqtt, copiée depuis Home Assistant.
# Voir docs/LINKY-01/Installer-sans-Home-Assistant.md dans Ohana-House.

set -euo pipefail

SETTINGS="${1:-}"
AGENT_KEY=""
if [ "$SETTINGS" = --cle ]; then
    SETTINGS=""
    AGENT_KEY="${2:-}"
fi
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE=/etc/teleinfo2mqtt.env

die() { echo "ERREUR : $*" >&2; exit 1; }
step() { echo "== $*"; }
adguard_status() { curl -s -o /dev/null -m 5 -w '%{http_code}' http://127.0.0.1/control/status || true; }

[ "$(id -u)" -eq 0 ] || die "à lancer avec sudo"
[ -n "$SETTINGS" ] || [ -f "$ENV_FILE" ] || die "indiquez les réglages : sudo bash install.sh reglages.yaml"
if [ "${1:-}" = --cle ]; then
    [[ "$AGENT_KEY" =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+(\ [A-Za-z0-9@._-]+)?$ ]] \
        || die "clé publique attendue entre apostrophes : --cle 'ssh-ed25519 AAAA… ohana-agent'"
fi
[ -z "$SETTINGS" ] || [ -f "$SETTINGS" ] || die "$SETTINGS introuvable"
[ -f "$HERE/AdGuardHome" ] || die "à lancer depuis l'archive linky-01.tar.gz décompressée"
. /etc/os-release
[ "${VERSION_ID:-}" = 13 ] || die "Raspberry Pi OS basé sur Debian 13 attendu"
"$HERE/AdGuardHome" --version >/dev/null 2>&1 || die "archive prévue pour un système 64 bits (arm64)"

step "Paquets Debian"
export DEBIAN_FRONTEND=noninteractive
apt-get -qq update
# Sans les paquets recommandés : npm et ses centaines de dépendances sont inutiles ici.
apt-get -qq install -y --no-install-recommends nodejs python3-yaml python3-paho-mqtt curl ca-certificates >/dev/null

if [ -n "$SETTINGS" ]; then
    step "Réglages de la téléinformation"
    umask 077
    python3 - "$SETTINGS" > "$ENV_FILE.tmp" <<'PY' || { rm -f "$ENV_FILE.tmp"; exit 1; }
import re
import sys
from urllib.parse import urlsplit

import yaml

try:
    settings = yaml.safe_load(open(sys.argv[1], encoding="utf-8-sig"))
except yaml.YAMLError as error:
    sys.exit(f"ERREUR : réglages illisibles ({getattr(error, 'problem_mark', '')})")
if not isinstance(settings, dict):
    sys.exit("ERREUR : réglages vides ou mal copiés")
for key in ("SERIAL", "MQTT_URL"):
    if not settings.get(key):
        sys.exit(f"ERREUR : {key} manque dans les réglages")
if urlsplit(str(settings["MQTT_URL"])).hostname in ("core-mosquitto", "localhost", "127.0.0.1"):
    sys.exit("ERREUR : MQTT_URL doit désigner HA-01, par exemple mqtt://ha-01.ohana.lan:1883")
if settings.get("OHANA_ENABLED") and not settings.get("OHANA_TOKEN"):
    sys.exit("ERREUR : OHANA_TOKEN manque dans les réglages")
for key, value in settings.items():
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", str(key)):
        sys.exit(f"ERREUR : réglage inattendu : {key}")
    if value is None:
        continue
    text = str(value).lower() if isinstance(value, bool) else str(value)
    if "\n" in text:
        sys.exit(f"ERREUR : {key} tient sur plusieurs lignes")
    print(f'{key}="' + re.sub(r'([\\"`$])', r"\\\1", text) + '"')
PY
    mv "$ENV_FILE.tmp" "$ENV_FILE"
    umask 022
fi

# Module Linky sur les broches : le port doit être libre, et gérer la parité (ttyAMA0, pas ttyS0).
serial="$(sed -n 's/^SERIAL="\(.*\)"$/\1/p' "$ENV_FILE")"
case "$serial" in /dev/serial0 | /dev/ttyAMA* | /dev/ttyS*)
    port="$(basename "$(readlink -f "$serial")")"
    if [ ! -e "$serial" ] || [ "$port" = ttyS0 ] || systemctl -q is-active "serial-getty@$port"; then
        cat >&2 <<EOF
ERREUR : le port série des broches n'est pas prêt pour le module Linky. Lancer :
    sudo raspi-config nonint do_serial_cons 1
    sudo raspi-config nonint do_serial_hw 0
    printf '\\n[all]\\ndtoverlay=disable-bt\\n' | sudo tee -a /boot/firmware/config.txt
    sudo reboot
puis relancer sans réglages, ils sont enregistrés : sudo bash install.sh
EOF
        exit 1
    fi ;;
esac

step "Heure : INFRA-01 et Europe/Paris"
timedatectl set-timezone Europe/Paris
install -d /etc/systemd/timesyncd.conf.d
printf '[Time]\nNTP=192.168.1.10\n' > /etc/systemd/timesyncd.conf.d/ohana.conf
systemctl restart systemd-timesyncd

step "AdGuard Home"
systemctl stop adguardhome 2>/dev/null || true
for port in 53 80; do
    busy="$(ss -Hlntup "sport = :$port")"
    [ -z "$busy" ] || die "le port $port est déjà utilisé : $busy"
done
install -D -m 0755 "$HERE/AdGuardHome" /opt/adguardhome/AdGuardHome
install -m 0644 "$HERE/adguardhome.service" /etc/systemd/system/adguardhome.service
systemctl daemon-reload
systemctl enable --quiet adguardhome
systemctl start adguardhome
if [ ! -f /var/lib/adguardhome/AdGuardHome.yaml ]; then
    echo "   Reprendre l'identifiant et le mot de passe Home Assistant de LINKY-01 utilisés par INFRA-01"
    echo "   (replica dans /etc/ohana-agent/adguardhome-sync.yaml) : la synchronisation reste inchangée."
    while :; do
        read -rp "   Identifiant : " user || die "saisie interrompue"
        read -rsp "   Mot de passe (8 caractères au moins) : " password || die "saisie interrompue"; echo
        [ -n "$user" ] && [ "${#password}" -ge 8 ] && break
        echo "   Identifiant vide ou mot de passe trop court."
    done
    # Le mot de passe passe par l'entrée standard, jamais par la ligne de commande.
    printf '%s\n%s\n' "$user" "$password" | python3 -c '
import json, sys, time, urllib.request
user, password = sys.stdin.read().split("\n")[:2]
body = {"username": user, "password": password,
        "web": {"ip": "0.0.0.0", "port": 80}, "dns": {"ip": "0.0.0.0", "port": 53}}
request = urllib.request.Request("http://127.0.0.1:3000/control/install/configure",
                                 json.dumps(body).encode(), {"Content-Type": "application/json"})
for attempt in range(30):
    try:
        urllib.request.urlopen(request, timeout=30)
        break
    except urllib.error.HTTPError as error:
        sys.exit("ERREUR : AdGuard Home refuse la configuration : " + error.read().decode()[:300])
    except OSError:
        time.sleep(1)
else:
    sys.exit("ERREUR : AdGuard Home ne répond pas : journalctl -u adguardhome -n 30")
'
    unset password
fi
code=""
for _ in $(seq 60); do code="$(adguard_status)"; [ "$code" != 401 ] || break; sleep 1; done
[ "$code" = 401 ] || die "AdGuard Home ne répond pas comme prévu : journalctl -u adguardhome -n 30"

step "Téléinformation"
rm -rf /opt/teleinfo2mqtt.new
cp -r "$HERE/teleinfo2mqtt" /opt/teleinfo2mqtt.new
systemctl stop teleinfo2mqtt 2>/dev/null || true
rm -rf /opt/teleinfo2mqtt
mv /opt/teleinfo2mqtt.new /opt/teleinfo2mqtt
install -m 0644 "$HERE/teleinfo2mqtt.service" /etc/systemd/system/teleinfo2mqtt.service
systemctl daemon-reload
systemctl enable --quiet teleinfo2mqtt
systemctl start teleinfo2mqtt

step "État de la machine vers HA-01"
install -D -m 0644 "$HERE/rpi_linky_systeme.py" /opt/rpi-linky-systeme/rpi_linky_systeme.py
install -m 0644 "$HERE/rpi-linky-systeme.service" /etc/systemd/system/rpi-linky-systeme.service
systemctl daemon-reload
systemctl enable --quiet rpi-linky-systeme
systemctl restart rpi-linky-systeme

# L'Agent lit le journal et copie les réglages, rien d'autre : la commande est imposée par sshd.
access=/var/lib/ohana-acces
if [ -n "$AGENT_KEY" ] || [ -f "$access/.ssh/authorized_keys" ]; then
    step "Accès de l'Agent d'INFRA-01"
    apt-get -qq install -y --no-install-recommends sudo openssh-server >/dev/null
    id ohana >/dev/null 2>&1 || useradd --system --home-dir "$access" --shell /bin/sh --password '*' ohana
    install -d -m 0755 "$access" "$access/.ssh"
    install -D -m 0755 "$HERE/ohana_acces.py" /opt/ohana-acces/ohana_acces.py
    echo 'ohana ALL=(root) NOPASSWD: /opt/ohana-acces/ohana_acces.py' > /etc/sudoers.d/ohana-acces.tmp
    visudo -cqf /etc/sudoers.d/ohana-acces.tmp || die "règle sudo refusée"
    chmod 0440 /etc/sudoers.d/ohana-acces.tmp
    mv /etc/sudoers.d/ohana-acces.tmp /etc/sudoers.d/ohana-acces
    if [ -n "$AGENT_KEY" ]; then
        printf 'restrict,from="192.168.1.10",command="sudo -n /opt/ohana-acces/ohana_acces.py \\"$SSH_ORIGINAL_COMMAND\\"" %s\n' \
            "$AGENT_KEY" > "$access/.ssh/authorized_keys"
    fi
    chown -R root:root "$access"
    chmod 0644 "$access/.ssh/authorized_keys"
fi

if [ ! -e "$serial" ]; then
    echo "ATTENTION : $serial n'existe pas. Vérifiez la prise du module Linky." >&2
    echo "   Ports présents : $(ls /dev/serial/by-id/* /dev/ttyUSB* /dev/ttyACM* /dev/ttyAMA* /dev/ttyS0 2>/dev/null | tr '\n' ' ')" >&2
fi

step "Contrôle : attente d'une première trame (90 s au plus)"
python3 - <<'PY'
import json
import sys
import time
import urllib.request

NAMES = {"ohana": "INFRA-01", "mqtt": "HA-01"}
state = None
for attempt in range(45):
    try:
        state = json.load(urllib.request.urlopen("http://127.0.0.1:8099/api/status", timeout=5))
        outputs = {k: v for k, v in state["outputs"].items() if v["enabled"]}
        if outputs and all(v["state"] == "ok" for v in outputs.values()):
            break
    except OSError:
        pass
    time.sleep(2)
if state is None:
    sys.exit("ERREUR : la téléinformation ne démarre pas : journalctl -u teleinfo2mqtt -n 30")
print(f"   trames lues : {state['serial']['framesRead']}")
good = state["serial"]["framesRead"] > 0
for name, output in state["outputs"].items():
    print(f"   {NAMES[name]} : {output['state']}" + (f" ({output['lastError']})" if output["lastError"] else ""))
    good = good and output["state"] in ("ok", "disabled")
if not good:
    sys.exit("ERREUR : les mesures n'arrivent pas partout : journalctl -u teleinfo2mqtt -n 30")
PY

echo
echo "Installation terminée : DNS et téléinformation en marche."
[ -z "$SETTINGS" ] || echo "Supprimez maintenant le fichier de réglages, il contient des mots de passe : rm $SETTINGS"

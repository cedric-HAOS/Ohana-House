# Installer LINKY-01 sans Home Assistant

LINKY-01 est un Raspberry Pi 3 (1 Go). Home Assistant y occupait l'essentiel de la mémoire, au point
de faire tuer AdGuard Home et de figer la machine. Cette procédure le remplace par
Raspberry Pi OS Lite et trois services :

| Service systemd | Rôle |
| --- | --- |
| `teleinfo2mqtt` | trames Linky vers INFRA-01 (HTTP) et HA-01 (MQTT) |
| `adguardhome` | DNS secondaire, recopié depuis ZWAVE-01 par INFRA-01 |
| `rpi-linky-systeme` | processeur, mémoire, disque, température… vers HA-01 ; remplace l'automatisation « Ohana - Publication système RPI-Linky » |

Les sujets MQTT et les identifiants ne changent pas : HA-01 garde ses entités et leur historique.

**Retour arrière :** l'ancienne carte SD n'est jamais modifiée. Pour revenir en arrière, éteindre,
la remettre et rallumer.

## 1. Relever les réglages, sur l'ancien LINKY-01

1. Créer une sauvegarde complète dans Home Assistant et la télécharger sur le PC.
2. Ouvrir **teleinfo2mqtt Ohana → Configuration → ⋮ → Modifier en YAML** et copier tout le contenu
   dans un fichier `reglages.yaml` sur le PC. Il contient des mots de passe : ne pas le mettre dans Git.
3. Vérifier que `MQTT_URL` désigne HA-01 et noter la valeur de `SERIAL`. Un port `/dev/ttyUSB…` ou
   `/dev/serial/by-id/…` convient tel quel. `/dev/serial0`, `/dev/ttyAMA0` ou `/dev/ttyS0` désigne un
   module sur les broches : préparer le port à l'étape 5.
4. Retrouver l'identifiant et le mot de passe Home Assistant de LINKY-01 utilisés par la
   synchronisation (`replica` dans `/etc/ohana-agent/adguardhome-sync.yaml`, sur INFRA-01).

## 2. Préparer l'archive, sur le PC

```powershell
python C:\Users\cedri\Documents\GitHub\Ohana-House\config\linky-01\preparer.py
```

Elle est créée dans `GitHub\linky-01-installation\linky-01.tar.gz` et ne contient aucun secret.

## 3. Préparer la carte neuve

Dans Raspberry Pi Imager : **Raspberry Pi 3**, puis **Raspberry Pi OS Lite (64-bit)**, basé sur
Debian 13. Dans les réglages : nom `linky-01`, un utilisateur et son mot de passe, fuseau
`Europe/Paris`, SSH activé, **pas de Wi-Fi** (la machine est câblée sur SW-03).

## 4. Échanger les cartes

1. Éteindre l'ancien système : **Paramètres → Système → ⋮ → Éteindre**. Attendre une minute, puis
   débrancher.
2. Mettre la carte neuve et rebrancher. Garder l'ancienne carte.
3. Vérifier que la machine a repris son adresse : `ping 192.168.1.12`.

ZWAVE-01, le DNS principal, continue de répondre pendant ce temps. Des alertes sur LINKY-01, le DNS
secondaire et la téléinformation sont attendues.

## 5. Installer

Depuis le PC, en remplaçant `UTILISATEUR`. L'ancienne empreinte SSH de cette adresse, s'il y en a une,
est à retirer d'abord avec `ssh-keygen -R 192.168.1.12`.

```powershell
scp C:\Users\cedri\Documents\GitHub\linky-01-installation\linky-01.tar.gz reglages.yaml UTILISATEUR@192.168.1.12:
```

**Module sur les broches** (c'est le cas de LINKY-01, `/dev/serial0`) : libérer d'abord le port série,
que Raspberry Pi OS réserve à une console, et lui donner le port matériel du Bluetooth. L'autre port
du Pi 3 ne gère pas la parité du Linky. Le Bluetooth est alors désactivé.

```bash
sudo raspi-config nonint do_serial_cons 1
sudo raspi-config nonint do_serial_hw 0
printf '\n[all]\ndtoverlay=disable-bt\n' | sudo tee -a /boot/firmware/config.txt
sudo reboot
```

Après le redémarrage, `readlink /dev/serial0` doit afficher `ttyAMA0`.

Puis sur LINKY-01 :

```bash
tar -xzf linky-01.tar.gz && cd linky-01 && sudo bash install.sh ../reglages.yaml
```

Le script demande l'identifiant et le mot de passe d'AdGuard Home : saisir ceux de l'étape 1.4, ainsi
rien ne change sur INFRA-01. Il se termine par « Installation terminée » seulement si les trames sont
lues et acceptées par INFRA-01 et HA-01. Supprimer ensuite `reglages.yaml` de LINKY-01 et le ranger
sur le PC dans un gestionnaire de mots de passe.

« Réglages illisibles (… line N, column M) » : la ligne N est mal copiée. Chaque réglage commence au
bord gauche ; une valeur qui débute par un caractère spécial se met entre apostrophes.

## 6. Vérifier

- Sur INFRA-01, après un cycle de synchronisation (5 minutes) :
  `systemctl status adguardhome-sync` et `nslookup ha-01.ohana.lan 192.168.1.12`.
- Dans HA-01 : les entités Linky et « RPI-Linky » se mettent à jour. Les débits réseau sont publiés en
  kB/s, l'unité que HA-01 utilise déjà.
- Sur LINKY-01 : `sudo reboot`, puis `systemctl status teleinfo2mqtt adguardhome rpi-linky-systeme`.

## 7. Rendre à Ohana le journal et la sauvegarde

Il faut un Agent qui accepte les adresses `ssh://` (version après 1.64.1). À faire avant la prochaine
sauvegarde programmée de LINKY-01 (le 1er du mois à 2:15).

1. **Sur INFRA-01**, créer la clé de l'Agent, une seule fois, puis afficher sa partie publique :

   ```bash
   sudo ssh-keygen -q -t ed25519 -N '' -C ohana-agent -f /etc/ohana-agent/keys/ohana-ssh
   sudo chown root:ohana-agent /etc/ohana-agent/keys/ohana-ssh
   sudo chmod 640 /etc/ohana-agent/keys/ohana-ssh
   sudo cat /etc/ohana-agent/keys/ohana-ssh.pub
   ```

2. **Sur LINKY-01**, avec l'archive à jour, coller cette ligne entre les apostrophes :

   ```bash
   tar -xzf linky-01.tar.gz && cd linky-01 && sudo bash install.sh --cle 'ssh-ed25519 …'
   ```

   Cette clé ne marche que depuis INFRA-01 et n'ouvre pas de terminal : elle permet seulement de lire
   le journal et les réglages.

3. **Dans Vision, Configuration → Plugins → Sauvegardes :** adresse de LINKY-01
   `ssh://ohana@linky-01.ohana.lan`, cible activée, puis bouton de test. Le jeton et le mot de passe
   Home Assistant ne servent plus.
4. **Dans Vision, équipement LINKY-01 :** type « Raspberry Pi » au lieu de « Home Assistant ». Laisser
   `linky-01` coché dans les journaux analysés par Tsunade.

Tsunade lit les erreurs du système et des trois services, sans leur activité normale. Ohana ne peut plus
proposer le redémarrage de `teleinfo2mqtt` : systemd le relance seul s'il s'arrête.

## Entretien

- **Panneau Linky :** il n'est accessible que depuis la machine. Depuis le PC :
  `ssh -L 8099:127.0.0.1:8099 UTILISATEUR@192.168.1.12`, puis `http://127.0.0.1:8099`. Son bouton de
  redémarrage ne fonctionne plus : utiliser `sudo systemctl restart teleinfo2mqtt`.
- **AdGuard Home :** `http://192.168.1.12`. Garder la même version que ZWAVE-01 ; elle est figée dans
  `preparer.py`.
- **Mises à jour du système :** `sudo apt update && sudo apt full-upgrade`.
- **Mises à jour des services :** refaire l'archive, la copier, puis `sudo bash install.sh` sans
  réglages. Ceux en place sont gardés.
- **Coupure de courant :** la machine redémarre seule au retour du courant, puis systemd relance les
  trois services.
- **Panne de la carte :** refaire les étapes 3 à 5 sur une carte neuve, mais remettre les réglages
  sauvegardés au lieu d'utiliser `reglages.yaml` :

  1. Télécharger depuis iCloud la dernière `Ohana/Backups/linky-01/…_reglages.tar.age` et la copier sur
     INFRA-01, où se trouve la clé de déchiffrement.
  2. Sur INFRA-01, l'envoyer déchiffrée à LINKY-01 :
     `sudo age -d -i /etc/ohana-agent/keys/infra-01.agekey FICHIER | ssh UTILISATEUR@192.168.1.12 'umask 077; cat > reglages.tar'`
  3. Sur LINKY-01, dans `linky-01` : `sudo tar -xf ../reglages.tar -C /`, puis `sudo bash install.sh` et
     `rm ../reglages.tar`. L'accès de l'Agent revient avec les réglages.
  4. Sur INFRA-01, oublier l'ancienne identité de la machine :
     `sudo -u ohana-agent ssh-keygen -R linky-01.ohana.lan -f /var/lib/ohana-agent/ssh_known_hosts`.

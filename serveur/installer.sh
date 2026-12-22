#!/usr/bin/env bash
# Installe la surveillance des prix sur une machine Linux allumée 24 h/24 (petit serveur loué ou mini PC), à la place de
# GitHub Actions. Une seule fois, sur une Debian ou une Ubuntu récente :
#
#     curl -fsSLO https://raw.githubusercontent.com/Shydro67/surveillance-prix-crypto/main/serveur/installer.sh
#     sudo bash installer.sh
#
# Trois valeurs sont demandées au clavier : canal ntfy, jeton ntfy, jeton GitHub (droits « Contents » et « Pull requests »
# en écriture sur ce seul dépôt). Elles restent sur la machine, dans un fichier que seul le service peut lire.
# Relancer le script remet l'installation d'aplomb sans redemander ces valeurs ni perdre de données.
set -euo pipefail

DEPOT=https://github.com/Shydro67/surveillance-prix-crypto.git
COMPTE=surveillance
DOSSIER=/opt/surveillance-prix
SECRETS=/etc/surveillance-prix

[ "$(id -u)" = 0 ] || { echo "À lancer avec sudo : sudo bash installer.sh"; exit 1; }

echo "1/4 Programmes nécessaires"
apt-get update -qq
apt-get install -y -qq git python3 ca-certificates unattended-upgrades > /dev/null
printf 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n' > /etc/apt/apt.conf.d/20auto-upgrades  # mises à jour de sécurité automatiques

echo "2/4 Compte et réglages"
id "$COMPTE" > /dev/null 2>&1 || useradd --system --home-dir "$DOSSIER" --shell /usr/sbin/nologin "$COMPTE"
install -d -o "$COMPTE" -g "$COMPTE" "$DOSSIER"
install -d -m 750 -g "$COMPTE" "$SECRETS"
if [ ! -s "$SECRETS/secrets.env" ]; then
    read -rp "Canal ntfy : " canal < /dev/tty
    read -rsp "Jeton ntfy (rien ne s'affiche pendant la saisie) : " jeton_ntfy < /dev/tty; echo
    read -rsp "Jeton GitHub (rien ne s'affiche pendant la saisie) : " jeton_github < /dev/tty; echo
    [ -n "$canal" ] && [ -n "$jeton_ntfy" ] && [ -n "$jeton_github" ] || { echo "Une valeur est vide : rien n'est installé."; exit 1; }
    (umask 027; printf 'NTFY_TOPIC=%s\nNTFY_TOKEN=%s\nGITHUB_TOKEN=%s\n' "$canal" "$jeton_ntfy" "$jeton_github" > "$SECRETS/secrets.env")
    chgrp "$COMPTE" "$SECRETS/secrets.env"
fi

echo "3/4 Script et données"
comme() { (cd "$DOSSIER" && runuser -u "$COMPTE" -- "$@"); }
[ -d "$DOSSIER/depot/.git" ] || comme git clone -q "$DEPOT" "$DOSSIER/depot"
comme git -C "$DOSSIER/depot" config user.name "surveillance-prix"
comme git -C "$DOSSIER/depot" config user.email "41898282+github-actions[bot]@users.noreply.github.com"
# le jeton GitHub est lu dans l'environnement du service, il n'est jamais écrit dans le dépôt
# shellcheck disable=SC2016
comme git -C "$DOSSIER/depot" config credential.helper '!f() { echo username=x-access-token; echo "password=$GITHUB_TOKEN"; }; f'

echo "4/4 Démarrage"
install -m 644 "$DOSSIER/depot/serveur/surveillance-prix.service" /etc/systemd/system/surveillance-prix.service
systemctl daemon-reload
systemctl enable -q surveillance-prix
systemctl restart surveillance-prix
sleep 90
journalctl -u surveillance-prix -n 8 --no-pager -o cat
echo "Si une ligne de prix s'affiche ci-dessus, la surveillance tourne. Suivre en direct : journalctl -fu surveillance-prix"

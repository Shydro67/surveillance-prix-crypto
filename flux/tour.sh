#!/usr/bin/env bash
# Un tour de relevé : collecte en continu, enregistrement toutes les 30 minutes dans la branche « donnees-flux ».
# La branche est séparée de main pour ne jamais gêner le relevé des prix.
#   flux/tour.sh DUREE_SECONDES
set -uo pipefail
duree=${1:?durée en secondes}
code=$(cd "$(dirname "$0")" && pwd)
branche=donnees-flux
dossier=$(mktemp -d)/flux

if git fetch -q --depth 1 origin "$branche"; then
  git worktree add -q -B "$branche" "$dossier" FETCH_HEAD || exit 1
elif [ -z "$(git ls-remote --heads origin "$branche")" ] && [ "${CREER:-}" = "1" ]; then
  git worktree add -q --detach "$dossier" && git -C "$dossier" checkout -q --orphan "$branche" && git -C "$dossier" rm -rfq . || exit 1
else
  echo "Branche $branche illisible : arrêt, pour ne rien écraser."; exit 1
fi

enregistrer() {
  git -C "$dossier" add -A
  git -C "$dossier" diff --cached --quiet && return 0
  git -C "$dossier" commit -q -m "Flux $(date -u '+%Y-%m-%d %H:%M')"
  for essai in 1 2 3; do
    git -C "$dossier" push -q origin "$branche" && return 0
    sleep $((essai * 10))
  done
  echo "Envoi raté : nouvel essai au prochain enregistrement."; return 1
}

# Seconde source des ordres étalés, à part : si elle tombe ou ne s'installe pas, le relevé principal n'en sait rien.
(python3 -m pip install --quiet --disable-pip-version-check websockets==17.4 && exec python3 "$code/officiel.py" $((duree - 20)) "$dossier") &
second=$!
# Carnets des tours « hausse ou baisse » de Lighter, à part aussi ; il attend que la ligne du dessus ait installé websockets.
(until python3 -c "import websockets" 2>/dev/null; do sleep 2; done; exec python3 "$code/tours.py" $((duree - 30)) "$dossier") &
troisieme=$!
# Carnets des options de Deribit dans leur dernière demi-heure (7 h 29 à 8 h 00 UTC), à part lui aussi ; il dort le reste du temps.
(until python3 -c "import websockets" 2>/dev/null; do sleep 2; done; exec python3 "$code/fin_options.py" $((duree - 30)) "$dossier") &
quatrieme=$!
python3 "$code/collecter.py" "$duree" "$dossier" &
pid=$!
trap 'kill -TERM $pid $second $troisieme $quatrieme 2>/dev/null' TERM INT
n=0
while kill -0 $pid 2>/dev/null; do
  sleep 10; n=$((n + 1))
  if [ $((n % 180)) -eq 0 ]; then enregistrer || true; fi
done
wait $pid; statut=$?
kill -TERM $second $troisieme $quatrieme 2>/dev/null; wait $second $troisieme $quatrieme
enregistrer && exit $statut

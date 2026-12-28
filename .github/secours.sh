#!/usr/bin/env bash
# Met en file le tour suivant de ce passage, s'il n'y en a pas déjà un : secours.sh surveiller.yml [secondes d'attente]
# GitHub le garde derrière le tour en marche et le démarre dès que celui-ci finit ou meurt, même si la machine disparaît.
# Un seul attend à la fois : un deuxième ferait annuler le premier.
principal() {
  local passage="repos/$GITHUB_REPOSITORY/actions/workflows/$1" autres
  sleep "${2:-0}"
  for essai in 1 2 3; do
    autres=$(gh api "$passage/runs?per_page=20" --jq "[.workflow_runs[] | select(.status != \"completed\" and .id != $GITHUB_RUN_ID)] | length") || autres=0
    if [ "$autres" -gt 0 ]; then echo "$1 : un tour attend déjà."; return 0; fi
    if gh api -X POST "$passage/dispatches" -f ref=main; then echo "$1 : tour suivant mis en file."; return 0; fi
    sleep "${PAUSE:-10}"
  done
  echo "::warning::$1 : tour suivant impossible à mettre en file."
  return 1
}
principal "$@"

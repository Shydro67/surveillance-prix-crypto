# Surveillance des prix crypto

Script sans IA qui tourne sur GitHub Actions, même ordinateur éteint. Données publiques de marché uniquement.

## Ce qu'il fait chaque minute

1. Relève BTC, ETH, SOL, BNB, XRP, HYPE, JUP, JLP, USDC, USDT (Kraken et Jupiter ; OKX en deuxième source et en secours,
   CoinGecko en dernier recours). Le relevé part 3 secondes après la minute pleine et porte l'heure de cette minute.
2. Cherche les mouvements anormaux (`alertes.py`) et prévient par une notification, au plus une par minute.
3. Note les carnets d'ordres de 24 marchés Hyperliquid et les très fortes baisses sur Kraken (`collectes.py`).

Chaque heure : comble les trous (`rattrapage.py`), note le prix de l'heure et enregistre tout dans le dépôt.

## Alertes

| Cas | Notification |
| --- | --- |
| Mouvement rapide (15 min ou 1 h, seuils propres à chaque actif) | oui |
| Chute lente : trois niveaux sous le plus haut des 48 dernières heures | oui |
| USDC ou USDT à plus de 0,5 % du dollar | oui |
| Hausse lente, désaccord entre Kraken et OKX | non, seulement noté |

Une notification sonne pour une baisse de BTC ou BNB en journée, pour un niveau grave de chute à toute heure ou pour un
décrochage de l'USDC ou de l'USDT, au plus une fois par vague de 2 heures. Les autres arrivent sans son. Les seuils viennent
d'un rejeu minute par minute de 2022 à 2026 : 2 sonneries un mois ordinaire. `contexte_alertes.json` contient ce qui a suivi les
cas semblables depuis 2022.

## Fichiers de `donnees/`

| Fichier | Contenu |
| --- | --- |
| `prix_horaires.csv`, `alertes.csv` | Prix de chaque heure, alertes |
| `minutes/AAAA-MM-JJ.csv` | Prix à la minute (depuis le 14/12/2026), un fichier par jour UTC |
| `okx/AAAA-MM-JJ.csv` | Prix OKX à la minute, deuxième source (depuis le 20/12/2026) |
| `hip3/AAAA-MM-JJ.csv` | Meilleur achat et vente de 24 marchés Hyperliquid ; `.csv.gz` après 30 jours |
| `chutes/`, `carnets/` | Paires Kraken en forte baisse : écart, volume, profondeur du carnet |
| `rattrapages.csv` | Journal des minutes et heures comblées |
| `etat_relais.json`, `etat_collectes.json` | Mémoire passée au tour suivant |

Essais sans Internet : `python3 -m unittest discover tests`.

## Ailleurs que sur GitHub Actions

`serveur/installer.sh` installe le même script sur une machine Linux allumée 24 h/24 (petit serveur ou mini PC) : il tourne
en service, repart seul après une panne ou un redémarrage, et enregistre au même endroit. Ne pas laisser tourner les deux à
la fois : désactiver d'abord le workflow « Surveillance des prix » (onglet Actions).

Une nouvelle version poussée dans le dépôt est prise en compte à l'enregistrement de l'heure suivante, sans intervention.

Les réglages sensibles (jeton ntfy, canal, paliers) sont dans les Secrets du dépôt, jamais dans le code.

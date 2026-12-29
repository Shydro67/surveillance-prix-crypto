# Surveillance des prix crypto

Script sans IA qui tourne sur GitHub Actions, même ordinateur éteint. Données publiques de marché uniquement.

## Ce qu'il fait chaque minute

1. Relève BTC, ETH, SOL, BNB, XRP, HYPE, JUP, JLP, USDC, USDT (Kraken et Jupiter ; OKX en deuxième source et en secours,
   CoinGecko en dernier recours). Le relevé part 3 secondes après la minute pleine et porte l'heure de cette minute.
2. Cherche les mouvements anormaux (`alertes.py`) et l'effondrement de tout le marché d'un coup (`krach.py`), et prévient par une notification, au plus une par minute.
3. Note les carnets d'ordres de 24 marchés Hyperliquid et les très fortes baisses sur Kraken (`collectes.py`).

À côté, toutes les 5 secondes, `boite_noire.py` lit le prix de toutes les cryptos de Hyperliquid. Quand tout le marché s'effondre, elle enregistre pendant dix minutes
ce qu'on pouvait vraiment acheter, là, chez Kraken (`kraken.py`) et chez Coinbase (`coinbase.py`) : ce que la bourse accepte, ses carnets, son temps de réponse,
ses erreurs. Elle note aussi le prix des mêmes cryptos sur huit autres bourses (`autres.py`), et de nouveau 48 heures après ; une répétition d'une minute chaque semaine vérifie que tout s'écrit.

Quand Kraken et OKX se contredisent de plus de 1 %, Binance départage : une plateforme figée en plein krach ne bloque pas l'alerte.
Une notification que ntfy refuse est retentée à chaque minute, puis au tour suivant. Une source muette depuis une heure, ou une
erreur qui se répète, réveille le fil qui surveille ce dépôt (`tests/test_pannes.py` : vingt pannes provoquées, depuis le 26/12/2026).

Chaque heure : comble les trous (`rattrapage.py`), note le prix de l'heure et enregistre tout dans le dépôt. Au démarrage
d'un tour, les trous des 29 derniers jours sont comblés aussi : une panne de plusieurs jours ne laisse pas de minute vide.

## Alertes

| Cas | Notification |
| --- | --- |
| Mouvement rapide (15 min ou 1 h, seuils propres à chaque actif) | oui |
| Chute lente : trois niveaux sous le plus haut des 48 dernières heures | oui |
| Tout le marché d'un coup : la moitié des cryptos de Hyperliquid perd 8 % en 15 minutes (`krach.py`) | oui, sans son à 6 % |
| Chute brusque : les mêmes cryptos perdent 2 % en une seule minute (`krach.py`) | non, seulement noté, pour une règle suivie sans argent |
| USDC ou USDT à plus de 0,5 % du dollar | oui |
| Hausse lente, désaccord entre Kraken et OKX | non, seulement noté |

Une notification sonne pour une baisse de BTC ou BNB en journée, pour un niveau grave de chute ou un effondrement général à toute heure, ou pour un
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
| `cotations_kraken.csv` | Chaque crypto ou paire qui apparaît chez Kraken, disparaît ou change d'état, à la minute (depuis le 26/12/2026) |
| `krach/` | Boîte noire de chaque effondrement : carnets de Hyperliquid et de Kraken toutes les 5 secondes, devis de Jupiter toutes les 10, prix de huit autres bourses toutes les 15 (depuis le 26/12/2026) ; format en tête de `boite_noire.py`. `*_brusque` : chute brusque, une lecture par minute pendant 70 minutes. `essai*` : répétition de la semaine |
| `rattrapages.csv` | Journal des minutes et heures comblées |
| `etat_relais.json`, `etat_collectes.json` | Mémoire passée au tour suivant |

## Flux continu (`flux/`, depuis le 23/12/2026)

`flux/collecter.py` relève sans arrêt ce qu'on ne peut pas retrouver après coup : carnets d'ordres de huit places chaque minute, et de treize
places plus en profondeur (jusqu'à 5 % du prix) toutes les 5 minutes pour BTC et ETH, options,
positions liquidées, ordres étalés annoncés (Hyperliquid et CoW Swap), prix obtenu pour 500 $ sur Hyperliquid et sur Lighter,
positions additionnées des gros comptes Hyperliquid, avis de StockTwits. Il tourne par `flux.yml` et enregistre
toutes les 30 minutes dans la branche `donnees-flux` (un fichier `.jsonl.gz` par heure UTC), jamais dans `main`. Format en tête du script.

`flux/officiel.py` tourne à côté, à part : il relève les mêmes ordres étalés chez Hyperliquid même, sans passer par Hypurrscan, le site privé
dont `collecter.py` dépend. Il écrit dans `HH.officiel.jsonl.gz`. S'il tombe, le relevé principal n'en sait rien ; si Hypurrscan ferme, il le remplace.

`flux/tours.py` tourne à part aussi (depuis le 26/12/2026) : toutes les 5 secondes, les trois meilleures offres d'achat et de vente des tours « hausse ou
baisse » de Lighter sur BTC et ETH (5 minutes, 15 minutes, 1 heure). Il écrit dans `HH.tours.jsonl.gz`. Lighter ne publie pas ses carnets passés.

`flux/fin_options.py`, à part lui aussi (depuis le 26/12/2026) : chaque matin de 7 h 29 à 8 h 00 UTC, toutes les 5 secondes, les trois meilleures offres
d'achat et de vente des options de Deribit qui expirent ce jour-là, et l'indice qui décide de leur valeur. Il écrit dans `07.fin_options.jsonl.gz` et dort
le reste du temps.

## Achats annoncés (`achats/`, depuis le 23/12/2026)

`achats/suivre.py` suit, sans argent, les gros achats de petits jetons annoncés d'avance sur Ethereum, Base, Arbitrum, Gnosis et
BNB Chain : ce qu'on en sait cinq minutes après l'annonce, puis ce qu'un achat simulé de 1 000 $ a rapporté à la fin prévue. Tout
se lit sur les chaînes, sans compte. Il tourne par `achats.yml` toutes les deux heures et écrit dans la branche `donnees-achats`.
Depuis le 26/12/2026, les achats de 2 000 à 20 000 $ sur Ethereum sont suivis à part, dans le dossier `petits/` de la même branche : la règle des
gros achats, scellée, ne change pas.

Essais sans Internet : `python3 -m unittest discover tests` et `node --test "cloudflare/tests/*.test.mjs"` (Node 22 ou plus).

## Ailleurs que sur GitHub Actions

Une nouvelle version poussée dans le dépôt est prise en compte à l'enregistrement de l'heure suivante, sans intervention.
Deux installations sont prêtes ; dans les deux cas, désactiver d'abord le workflow « Surveillance des prix » (onglet Actions).

**Une machine Linux allumée 24 h/24** (petit serveur ou mini PC) : `serveur/installer.sh` y installe le même script en
service. Il repart seul après une panne ou un redémarrage et enregistre au même endroit.

**Cloudflare, offre gratuite** : `cloudflare/` contient le relevé et les alertes écrits en JavaScript, réveillé chaque minute, sans
machine à entretenir.

- `src/alertes.js` est la copie de `alertes.py` : `tests/test_parite.py` joue les mêmes prix dans les deux et compare chaque
  alerte. Une règle changée d'un côté doit l'être de l'autre.
- Prix de Bitstamp (et non de Kraken, qui ne répond pas en direct à Cloudflare), JUP et JLP de Jupiter ; OKX puis Hyperliquid pour comparer. Le
  suivi des fortes baisses sur Kraken (`chutes/`, `carnets/`) n'y est pas.
- En plus : une alerte non partie est renvoyée dès que ntfy répond de nouveau, et une alerte
  enregistrée survit à un arrêt.
- Mise en ligne par `.github/workflows/deployer.yml`, avec deux Secrets de plus : `CLOUDFLARE_API_TOKEN` (modèle « Edit
  Cloudflare Workers »), `JETON_GITHUB` (droits Contents et Pull requests en écriture sur ce seul dépôt).
- `EN_SERVICE` vaut « non » dans `wrangler.jsonc` : essai à côté du relevé GitHub, sans alerte, fichiers dans `essai/`. Passage
  tenté le 23/12/2026 de 7 h 30 à 7 h 53, annulé : ntfy refusait les notifications venues de Cloudflare (429).
- Depuis, une notification refusée passe par GitHub : fichier chiffré, puis `.github/workflows/relais.yml` l'envoie.
- `.github/workflows/sonde.yml` (à la main) vérifie que les sites de prix répondent au réseau de Cloudflare.

**Relevé de marché** (carnets, options, gros comptes) : `flux/` tourne sur GitHub ; `cloudflare_flux/` est sa version Cloudflare (sans les options),
à l'essai depuis le 23/12/2026, enregistrée dans la branche `donnees-flux-essai`. Mise en ligne et liste quotidienne des comptes
suivis : `.github/workflows/deployer_flux.yml`.

Les réglages sensibles (jetons, canal, paliers) sont dans les Secrets du dépôt, jamais dans le code.

## Carnets des tours 5 et 15 minutes (relevé temporaire, décembre 2026)

`carnets_5_15/enregistrer.py`, lancé à la main par `.github/workflows/carnets_5_15.yml`, note chaque seconde les carnets
publics des tours « up or down » de sept cryptos. Lecture seule, sans clé. Les fichiers sont joints aux passages, 30 jours.

## Carnets des actions en jetons (relevé temporaire, 28 au 31/12/2026)

`carnets_jetons/enregistrer.py`, lancé par `.github/workflows/carnets_jetons.yml`, note en direct les trois premiers prix de chaque côté et
chaque échange de 56 actions et fonds en jetons chez Kraken. Lecture seule, sans clé. Fichiers joints aux passages, 60 jours.

## Carnets de XO Market (relevé temporaire, 29/12/2026 au 11/01/2027 au plus tard)

`carnets_xo/enregistrer.py`, lancé à la main par `.github/workflows/carnets_xo.yml`, note en direct le carnet d'ordres public et les échanges
du jeu « BTC 5min Pulse » de XO Market, avec le prix public du bitcoin. Lecture seule, sans clé ni ordre. Fichiers joints aux passages, 60 jours.

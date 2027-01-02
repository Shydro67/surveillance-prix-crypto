"""Relevé continu des données de marché qu'on ne peut pas retrouver après coup (sans clé, sans ordre, sans IA).

    python flux/collecter.py DUREE_SECONDES DOSSIER

Une ligne JSON par relevé, dans DOSSIER/AAAA-MM-JJ/HH.jsonl.gz (heure UTC). `t` : heure du relevé en secondes, `g` : genre.

| g | Rythme | Contenu |
| --- | --- | --- |
| carnet | 1 min | BTC, ETH, SOL sur 8 places : meilleurs prix, dollars à l'achat et à la vente à 0,1 / 0,5 / 1 / 2 % du milieu |
| carnet_large | 5 min | BTC et ETH sur 13 places : meilleurs prix, dollars à l'achat et à la vente à 1 / 2 / 3 / 5 % du milieu, une minute avant chaque multiple de 5 |
| carnet_pile | 1 h | BTC sur 3 places (Gate : deux carnets, voir plus bas) dans les secondes qui suivent l'heure pile : meilleurs prix, dollars à l'achat et à la vente à 1 / 2 / 3 / 5 % du milieu (contrat et comptant de Gate) ou 0,75 / 1 / 1,25 / 1,5 % (contrat d'OKX, qui ne montre pas plus loin). Depuis le 26/12/2026 |
| contrats | 5 min | Hyperliquid : prix, financement, encours, prime des 40 contrats les plus échangés |
| liquidations | 1 min | OKX : positions forcées de BTC, ETH, SOL, chacune une seule fois |
| options | 15 min | Deribit : volatilité attendue selon le prix d'exercice et l'échéance, encours et volumes vente / achat |
| dvol | 1 h | Deribit : indice de volatilité attendue de BTC et ETH, moyennes des trois dernières heures finies, [fin de l'heure en secondes, moyenne] |
| portefeuilles | 15 min | Hyperliquid : positions additionnées des 100 comptes les plus gagnants et des 100 plus perdants du mois |
| avis | 5 min | StockTwits : messages récents classés haussiers ou baissiers par leurs auteurs (heure et avis seulement) |
| etales | 1 min | Hyperliquid : ordres étalés (TWAP) qui viennent d'être lancés (`x`) et ceux vus arrêtés (`fin`) ; `su` (depuis le 26/12/2026 au soir) : numéro -> heure, en ms, où ce programme a vu l'ordre pour la première fois |
| parole | 1 min | Hyperliquid : pour chaque ordre étalé neuf, part de ses anciennes annonces que le même compte a vraiment exécutée |
| cow | 1 min | CoW Swap (Ethereum) : ordres étalés d'un seul jeton contre dollars, ETH ou BTC, qui viennent d'être annoncés (`x`) ou annulés (`fin`) |
| petit | à chaque gros achat | CoW Swap : ce que rendrait un achat de 1 000 $ fait 5 minutes après l'annonce d'un achat étalé d'au moins 20 000 $, puis revendu à la fin prévue |
| prix1m | 1 min | Hyperliquid : par contrat, milieu du carnet et prix obtenu pour environ 6 000 $ à la vente et à l'achat ; `v`, volume en $ sur 24 h, deux fois par heure. Contrats à plus de 1 000 000 $ par jour |
| prix1m_petits | 1 min | Même relevé, contrats de 200 000 à 1 000 000 $ par jour (depuis le 26/12/2026) ; leur volume est dans le `v` de prix1m |
| prix1m_xyz | 1 min | Même chose pour les contrats d'actions, d'indices et de matières premières de la place « xyz » de Hyperliquid, à plus de 10 000 $ par jour (1 000 000 $ avant le 26/12/2026) |
| prix500 | 1 min | Hyperliquid : contrats qui ont un ordre étalé en cours, ou fini ou arrêté depuis moins d'une heure (jusqu'au 26/12/2026 au soir : en cours seulement) ; milieu du carnet et prix obtenu pour 500 $ à la vente et à l'achat |
| prix500_lighter | 1 min | Les mêmes contrats et les mêmes 500 $ chez Lighter, qui ne prend aucuns frais ; même unité que chez Hyperliquid (kPEPE : mille jetons) |
| cout_lighter | 1 h | Lighter, à minute fixe : milieu du carnet, puis prix obtenu en vendant et en achetant 1 000 $, puis 10 000 $ (null si le carnet est trop court). BTC, ETH, SOL à la minute 1 ; BTC et 19 actions de la minute 15 à la minute 19. Depuis le 26/12/2026 |
| updown | 2 par min | Polymarket : ce que coûte la hausse ou la baisse de 7 cryptos sur les marchés de 5 et 15 minutes en cours, à la seconde 10 et à la seconde 20 |
| pots | 1 min | Solana : comptes bruts des paris sportifs partagés, quand ils ont changé (`n` : comptes lus, `x` : adresse, contenu) ; rien avant l'ouverture. Voir pots.py |
| cotes_foot | 5 min, puis 1 | Polymarket : prix d'achat et de vente des matchs dont un pot va fermer (`x` : match, début, [issue, achat, vente], championnat) |
| prix_kraken | 30 min | Kraken Futures : par contrat, milieu du carnet et prix obtenu pour 5 000 $ à la vente et à l'achat (null si le carnet est trop court) |

etales : une ligne de `x` = [heure de l'annonce en ms, contrat, sens (1 achat, -1 vente), taille en jetons, durée prévue en minutes,
1 si l'ordre ne peut que fermer une position, numéro]. Un ordre qui attend un prix pour partir a un huitième élément : [ce prix, 1 s'il
part au-dessus, -1 au-dessous] ; il ne partira peut-être jamais. `t` dit quand la ligne a été écrite, et `su`, plus tôt, quand chaque ordre a été
connu : la liste est relue toutes les 10 secondes. Jeton au comptant : « @107 » (son numéro) ; contrat d'une place tierce : « #110003 » (son numéro
officiel).

parole : une ligne de `x` = [numéro de l'ordre (celui de `etales`), part, nombre]. `part` = dollars exécutés / dollars annoncés par les ordres
étalés que ce compte a déjà terminés, `nombre` = combien il y en a. null : pas de passé connu. Le compte lui-même n'est pas noté.

carnet_pile, `p` finissant par « _entier » (depuis le 02/01/2027) : le carnet de Gate avec les ordres réservés aux particuliers (RPI). Le carnet
ordinaire, celui que lisent les programmes, ne les montre pas ; les archives publiques de Gate au comptant les contiennent.

cow : une ligne de `x` = [heure du bloc de l'annonce en ms, sigle du jeton, sens (1 achat, -1 vente), taille en dollars, durée prévue en
minutes, numéro, rapport]. `rapport` compare le prix limite de l'ordre au prix du même sigle chez Binance, sinon Hyperliquid, sinon Gate
(1 : prix du marché, 0,01 : aucune protection) ; loin de 1, c'est souvent un autre jeton du même nom. null : sigle introuvable partout.

petit : montants demandés à CoW Swap, frais de réseau déduits ; aucun ordre n'est envoyé. `quoi` = achat : `n` numéro (celui de `cow`), `jeton`
adresse du jeton, `sigle` avec ses minuscules (TSLAon est une action), `usd` taille de l'ordre annoncé, `annonce` et `fin` en secondes (revente
à la fin prévue, au moins 65 minutes et au plus 72 heures après l'annonce), `recu` quantité brute de jetons pour 1 000 $, `prix` payé par jeton
en dollars, `retour` dollars rendus par une revente immédiate, `eth` prix de l'ETH. vente : `rend` dollars rendus à la fin, `eth`. rate :
`etape` (achat ou vente) jamais obtenue, et la dernière erreur. Tous ces achats, ouverts (`suivis`) et finis (`finis`), sont aussi réunis dans
un seul petit fichier : DOSSIER/petits.json.

Hyperliquid : prix arrondis à 4 chiffres dans `carnet`, prix exact dans `contrats`. Upbit : montants en wons.
Une profondeur vaut null quand le carnet reçu ne va pas assez loin : jamais un total partiel. Une source en panne est
notée (`g` = panne) et n'arrête pas les autres. Aucune adresse ni aucun nom de personne n'est enregistré.
"""
import calendar
import gzip
import json
import math
import os
import signal
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pots

ACTIFS = ("BTC", "ETH", "SOL")
SEUILS = (0.001, 0.005, 0.01, 0.02)
HL = "https://api.hyperliquid.xyz/info"
CLASSEMENT = "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"


def lire(url, corps=None, delai=12):
    req = urllib.request.Request(url, data=json.dumps(corps).encode() if corps is not None else None,
                                 headers={"User-Agent": "lecteur/1.0", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=delai) as r:
        return json.load(r)


# --- carnets -------------------------------------------------------------------------------------------------------

def profondeur(achats, ventes, seuils=SEUILS):
    """Résumé d'un carnet. achats, ventes : [(prix, quantité), ...] dans n'importe quel ordre."""
    achats = sorted(((float(p), float(q)) for p, q in achats), reverse=True)
    ventes = sorted((float(p), float(q)) for p, q in ventes)
    b, a = achats[0][0], ventes[0][0]
    m = (a + b) / 2
    da, dv = [], []
    for s in seuils:
        da.append(round(sum(p * q for p, q in achats if p >= m * (1 - s))) if achats[-1][0] <= m * (1 - s) else None)
        dv.append(round(sum(p * q for p, q in ventes if p <= m * (1 + s))) if ventes[-1][0] >= m * (1 + s) else None)
    return {"achat": b, "vente": a, "d_achat": da, "d_vente": dv}


def _paires(liste):
    return [(x[0], x[1]) for x in liste]


def _binance(a):
    d = lire(f"https://data-api.binance.vision/api/v3/depth?symbol={a}USDT&limit=5000")
    return d["bids"], d["asks"]


def _coinbase(a):
    d = lire(f"https://api.exchange.coinbase.com/products/{a}-USD/book?level=2")
    return _paires(d["bids"]), _paires(d["asks"])


def _kraken(a):
    d = lire(f"https://api.kraken.com/0/public/Depth?pair={'XBT' if a == 'BTC' else a}USD&count=500")
    if d.get("error"):
        raise ValueError(d["error"][0])
    d = next(iter(d["result"].values()))
    return _paires(d["bids"]), _paires(d["asks"])


def _bitstamp(a):
    d = lire(f"https://www.bitstamp.net/api/v2/order_book/{a.lower()}usd/")
    return d["bids"], d["asks"]


def _okx(a, suffixe="", valeur=1.0):
    d = lire(f"https://www.okx.com/api/v5/market/books?instId={a}-USDT{suffixe}&sz=400")["data"][0]
    return tuple([(x[0], float(x[1]) * valeur) for x in d[c]] for c in ("bids", "asks"))


def _okx_contrat(a):
    return _okx(a, "-SWAP", {"BTC": 0.01, "ETH": 0.1, "SOL": 1.0}[a])   # taille d'un contrat OKX, en jetons


def _hyperliquid(a):
    # carnet arrondi à 4 chiffres : 20 niveaux couvrent environ 0,4 % ou plus
    d = lire(HL, {"type": "l2Book", "coin": a, "nSigFigs": 4})["levels"]
    return tuple([(x["px"], x["sz"]) for x in c] for c in d)


def _upbit(a):
    d = lire(f"https://api.upbit.com/v1/orderbook?markets=KRW-{a}")[0]["orderbook_units"]
    return [(x["bid_price"], x["bid_size"]) for x in d], [(x["ask_price"], x["ask_size"]) for x in d]


PLACES = {"binance": _binance, "coinbase": _coinbase, "kraken": _kraken, "bitstamp": _bitstamp, "okx": _okx,
          "okx_contrat": _okx_contrat, "hyperliquid": _hyperliquid, "upbit_krw": _upbit}


def carnet(place, actif):
    achats, ventes = PLACES[place](actif)
    return [dict(g="carnet", p=place, a=actif, **profondeur(achats, ventes))]


# --- carnets larges ------------------------------------------------------------------------------------------------
# Le déséquilibre du carnet de Binance à 2 et 5 % du prix annonce un peu l'heure suivante du bitcoin, mais Binance ne le publie que le
# lendemain. Ces 13 carnets, lisibles tout de suite et sans clé, diront lesquels peuvent le remplacer.

LARGES = (0.01, 0.02, 0.03, 0.05)


def _jetons_par_contrat(cotes, valeur):
    return tuple([(x[0], float(x[1]) * valeur) for x in c] for c in cotes)


def _gate_contrat(a, carnet="order_book"):
    # 300 niveaux de 10 dollars (1 pour l'ETH) : au moins 6 % de chaque côté
    d = lire(f"https://api.gateio.ws/api/v4/futures/usdt/{carnet}?contract={a}_USDT&interval={10 if a == 'BTC' else 1}&limit=300")
    return _jetons_par_contrat([[(x["p"], x["s"]) for x in d[c]] for c in ("bids", "asks")], {"BTC": 0.0001, "ETH": 0.01}[a])


def _kraken_contrat(a):
    d = lire(f"{KRAKEN}orderbook?symbol=PF_{'XBT' if a == 'BTC' else a}USD")["orderBook"]
    return d["bids"], d["asks"]


def _hyperliquid_large(a):
    # prix arrondis à 3 chiffres : 20 niveaux couvrent environ 4 %
    return tuple([(x["px"], x["sz"]) for x in c] for c in lire(HL, {"type": "l2Book", "coin": a, "nSigFigs": 3})["levels"])


def _deribit_contrat(a):
    d = lire(f"https://www.deribit.com/api/v2/public/get_order_book?instrument_name={a}-PERPETUAL&depth=10000")["result"]
    return tuple([(p, dollars / p) for p, dollars in d[c]] for c in ("bids", "asks"))


def _kucoin_contrat(a):
    d = lire(f"https://api-futures.kucoin.com/api/v1/level2/snapshot?symbol={'XBT' if a == 'BTC' else a}USDTM")["data"]
    return _jetons_par_contrat([d["bids"], d["asks"]], {"BTC": 0.001, "ETH": 0.01}[a])


def _dydx(a):
    d = lire(f"https://indexer.dydx.trade/v4/orderbooks/perpetualMarket/{a}-USD")
    return tuple([(x["price"], x["size"]) for x in d[c]] for c in ("bids", "asks"))


def _bitfinex(a):
    d = lire(f"https://api-pub.bitfinex.com/v2/book/t{a}USD/P2?len=250")     # [prix, nombre d'ordres, quantité], négative à la vente
    return [(p, q) for p, _, q in d if q > 0], [(p, -q) for p, _, q in d if q < 0]


def _bitget_contrat(a):
    d = lire(f"https://api.bitget.com/api/v2/mix/market/merge-depth?productType=usdt-futures&symbol={a}USDT&precision=scale3&limit=max")["data"]
    return d["bids"], d["asks"]


def _mexc_contrat(a):
    d = lire(f"https://contract.mexc.com/api/v1/contract/depth/{a}_USDT?limit=2000")["data"]
    return _jetons_par_contrat([d["bids"], d["asks"]], {"BTC": 0.0001, "ETH": 0.01}[a])


def _okx_contrat_large(a):
    d = lire(f"https://www.okx.com/api/v5/market/books-full?instId={a}-USDT-SWAP&sz=5000")["data"][0]
    return _jetons_par_contrat([d["bids"], d["asks"]], {"BTC": 0.01, "ETH": 0.1}[a])


PLACES_LARGES = {"gate_contrat": _gate_contrat, "kraken_contrat": _kraken_contrat, "hyperliquid": _hyperliquid_large, "deribit": _deribit_contrat,
                 "kucoin_contrat": _kucoin_contrat, "dydx": _dydx, "bitfinex": _bitfinex, "bitget_contrat": _bitget_contrat, "mexc_contrat": _mexc_contrat,
                 "okx_contrat": _okx_contrat_large, "coinbase": _coinbase, "bitstamp": _bitstamp, "binance": _binance}


def carnet_large(place, actif):
    achats, ventes = PLACES_LARGES[place](actif)
    return [dict(g="carnet_large", p=place, a=actif, **profondeur(achats, ventes, LARGES))]


# « _entier » : le même carnet avec les ordres que Gate réserve aux particuliers (RPI), absents du carnet ordinaire lu par les programmes : environ 3 millions
# de dollars de chaque côté à moins de 1 % du prix au comptant, 25 au contrat (02/01/2027). Les archives de Gate, elles, les contiennent au comptant.
PILES = {"gate_contrat": LARGES, "gate_comptant": LARGES, "okx_contrat": (0.0075, 0.01, 0.0125, 0.015),
         "gate_contrat_entier": LARGES, "gate_comptant_entier": LARGES}


def carnet_pile(place):
    """Le carnet du BTC juste après l'heure pile : ce qu'un ordre passé à la minute suivante aurait vraiment su."""
    carnet = "rpi_order_book" if place.endswith("_entier") else "order_book"
    if place.startswith("gate_contrat"):
        x = profondeur(*_gate_contrat("BTC", carnet), PILES[place])
    elif place.startswith("gate_comptant"):    # 1 000 prix un par un (environ 2 %), puis des tranches de 100 dollars pour voir plus loin
        x, loin = (profondeur(_paires(d["bids"]), _paires(d["asks"]), LARGES) for d in (
            lire(f"https://api.gateio.ws/api/v4/spot/{carnet}?currency_pair=BTC_USDT&limit={n}&interval={pas}") for n, pas in ((1000, 0), (100, 100))))
        for c in ("d_achat", "d_vente"):
            x[c] = [b if a is None else a for a, b in zip(x[c], loin[c])]
    else:
        x = profondeur(*PLACES_LARGES[place]("BTC"), PILES[place])
    return [dict(g="carnet_pile", p=place, a="BTC", **x)]


# --- contrats, liquidations, options -------------------------------------------------------------------------------

def contrats():
    meta, ctx = lire(HL, {"type": "metaAndAssetCtxs"})
    lignes = sorted(zip(meta["universe"], ctx), key=lambda x: -float(x[1]["dayNtlVlm"]))[:40]
    return [{"g": "contrats", "x": {u["name"]: [float(c["markPx"]), float(c["funding"]), float(c["openInterest"]),
                                                float(c["premium"] or 0), round(float(c["dayNtlVlm"]))] for u, c in lignes}}]


_vues = {}


def liquidations(actif):
    d = lire(f"https://www.okx.com/api/v5/public/liquidation-orders?instType=SWAP&uly={actif}-USDT&state=filled&limit=100")
    neuves, dernier = [], _vues.get(actif, 0)
    for bloc in d["data"]:
        for x in bloc["details"]:
            if int(x["ts"]) > dernier:
                neuves.append([int(x["ts"]), x["posSide"], float(x["bkPx"]), float(x["sz"])])
    if neuves:
        _vues[actif] = max(n[0] for n in neuves)
    return [{"g": "liquidations", "a": actif, "x": sorted(neuves)}] if neuves else []


MOIS = {m: i + 1 for i, m in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}


def jours_restants(echeance, maintenant):
    """'26MAR27' -> jours jusqu'à 8 h UTC ce jour-là."""
    j, m, a = int(echeance[:-5]), MOIS[echeance[-5:-2]], 2000 + int(echeance[-2:])
    return (calendar.timegm((a, m, j, 8, 0, 0, 0, 0, 0)) - maintenant) / 86400


def resume_options(liste, maintenant):
    """Par échéance : volatilité des options hors de la monnaie la plus proche de chaque prix relatif, encours, volumes."""
    ech = {}
    for o in liste:
        _, e, k, sens = o["instrument_name"].split("-")
        s = o.get("underlying_price")
        if not s or not o.get("mark_iv"):
            continue
        r = ech.setdefault(e, {"iv": {}, "oi": {"C": 0.0, "P": 0.0}, "vol": {"C": 0.0, "P": 0.0}})
        r["oi"][sens] += o.get("open_interest") or 0
        r["vol"][sens] += o.get("volume") or 0
        m = float(k) / s
        if (sens == "C") == (m >= 1):
            for cible in (0.8, 0.9, 0.95, 1.0, 1.05, 1.1, 1.2):
                ecart = abs(math.log(m / cible))
                if ecart < 0.03 and ecart < r["iv"].get(cible, (1, 0))[0]:
                    r["iv"][cible] = (ecart, o["mark_iv"])
    sortie = []
    for e, r in ech.items():
        j = jours_restants(e, maintenant)
        if 0 < j <= 200:
            sortie.append({"j": round(j, 2), "iv": {str(c): v for c, (_, v) in sorted(r["iv"].items())},
                           "oi": [round(r["oi"][s], 1) for s in "CP"], "vol": [round(r["vol"][s], 1) for s in "CP"]})
    return sorted(sortie, key=lambda x: x["j"])


def options(actif):
    d = lire(f"https://www.deribit.com/api/v2/public/get_book_summary_by_currency?currency={actif}&kind=option", delai=25)
    return [{"g": "options", "a": actif, "x": resume_options(d["result"], time.time())}]


def dvol(actif):
    """Deribit ne montre que 31 jours de moyennes horaires et a coupé l'historique complet le 24/12/2026. L'heure en cours, incomplète, est laissée."""
    d = lire(f"https://www.deribit.com/api/v2/public/get_index_chart_data?index_name={actif.lower()}dvol_usdc&range=1m", delai=25)
    return [{"g": "dvol", "a": actif, "x": [[t // 1000, round(v, 4)] for t, v in sorted(d["result"]) if t / 1000 <= time.time()][-3:]}]


# --- ordres étalés et prix obtenus ---------------------------------------------------------------------------------

ETALES = "https://api.hypurrscan.io/twap/*"   # tous les ordres étalés lancés depuis 24 heures ; 1 000 lectures permises par minute
KRAKEN = "https://futures.kraken.com/derivatives/api/v3/"
# vus : numéro -> l'ordre était-il déjà arrêté ? su : numéro -> heure, en ms, où il a été vu d'abord ; vifs : contrat -> dernière heure où un ordre y
# tournait ; suivis : contrats dont `prix500` lit le carnet
_etales = {"noms": [], "vus": {}, "su": {}, "vifs": {}, "suivis": []}
APRES = 3900                                  # secondes où un contrat est encore suivi après son dernier ordre : des essais y vendent une heure après
_parole = {"attente": [], "lus": {}}          # ordres dont il reste à lire le passé du compte ; compte -> (heure de lecture, résultat)


def nom_contrat(a, noms):
    """Nom, dans les relevés, du contrat numéro `a` : jeton au comptant « @107 », place tierce « #110003 »."""
    return noms[a] if a < len(noms) else f"@{a - 10000}" if 10000 <= a < 100000 else f"#{a}"


def tri_etales(ordres, noms, vus, maintenant):
    """Ordres neufs et ordres arrêtés depuis le dernier passage. Au premier passage, les ordres de plus de 15 minutes ne sont pas des nouveautés."""
    premier, neufs, finis = not vus, [], []
    for o in ordres:
        w, numero = o["action"]["twap"], o["hash"][2:14]
        if numero not in vus and (not premier or maintenant - o["time"] / 1000 < 900):
            depart = (o["action"].get("details") or {}).get("t")
            neufs.append([o["time"], nom_contrat(w["a"], noms), 1 if w["b"] else -1, float(w["s"]), w["m"], int(w["r"]), numero]
                         + ([[float(depart["p"]), 1 if depart["a"] else -1]] if depart else []))
        if o.get("ended") and not vus.get(numero):
            finis.append(numero)
        vus[numero] = bool(o.get("ended"))
    presents = {o["hash"][2:14] for o in ordres}
    for numero in [k for k in vus if k not in presents]:
        del vus[numero]
    return neufs, finis


def contrats_vifs(ordres, noms, maintenant):
    """Contrats qui ont un ordre étalé d'au moins 5 minutes en cours."""
    return {noms[w["a"]] for o in ordres for w in [o["action"]["twap"]]
            if w["a"] < len(noms) and w["m"] >= 5 and not o.get("ended") and maintenant < o["time"] / 1000 + 60 * w["m"]}


def contrats_suivis(vifs, maintenant):
    """Ceux qui ont un ordre en cours, puis ceux dont le dernier ordre a fini ou s'est arrêté depuis moins d'une heure, le plus récent d'abord. Hypurrscan
    retire un ordre de sa liste dès sa fin prévue : c'est à ce programme de s'en souvenir (jusqu'au 26/12/2026, il perdait ces contrats à la minute de la
    vente)."""
    return sorted((c for c, t in vifs.items() if maintenant - t < APRES), key=lambda c: (-vifs[c], c))


def dater(ordres, garde=3_600_000):
    """Retient quand chaque ordre a été vu pour la première fois, tant qu'il est dans la liste et une heure au moins. Deux fils appellent cette fonction,
    d'où `pop`, qui ne se plaint pas si l'autre est passé avant."""
    su, ms = _etales["su"], round(time.time() * 1000)
    presents = {o["hash"][2:14] for o in ordres}
    for n in presents:
        su.setdefault(n, ms)
    for n in [n for n, vu in list(su.items()) if ms - vu > garde and n not in presents]:
        su.pop(n, None)


def guetter(pause=10):
    """Relit la liste sans attendre la minute : un essai entre dès que l'ordre est connu. Une panne ne se note pas ici, `etales` la dira."""
    while True:
        time.sleep(pause)
        try:
            dater(lire(ETALES, delai=25))
        except Exception:
            pass


def etales():
    ordres = lire(ETALES, delai=25)
    dater(ordres)
    if not _etales["noms"] or any(len(_etales["noms"]) <= o["action"]["twap"]["a"] < 10000 for o in ordres):
        _etales["noms"] = [u["name"] for u in lire(HL, {"type": "meta"})["universe"]]
    maintenant, vifs = time.time(), _etales["vifs"]
    neufs, finis = tri_etales(ordres, _etales["noms"], _etales["vus"], maintenant)
    vifs.update(dict.fromkeys(contrats_vifs(ordres, _etales["noms"], maintenant), maintenant))
    _etales["suivis"] = contrats_suivis(vifs, maintenant)
    comptes = {o["hash"][2:14]: o["user"] for o in ordres}
    _parole["attente"] += [(n[6], comptes[n[6]]) for n in neufs if n[4] >= 5 and len(n) == 7]
    return [{"g": "etales", "x": sorted(neufs), "fin": finis, "su": {n[6]: _etales["su"].get(n[6], round(maintenant * 1000)) for n in neufs}}] if neufs or finis else []


def part_tenue(historique, prix):
    """[part, nombre] : dollars exécutés / dollars annoncés par les ordres étalés terminés d'un compte. Un ordre dont rien n'a été exécuté
    est compté au prix du moment ; s'il est inconnu, l'ordre est ignoré, comme un ordre retiré avant d'être parti. part None sans passé."""
    finis, jamais_partis = {}, set()
    for l in historique:
        cle, statut = (l.get("twapId"), l["state"]["timestamp"]), l["status"]["status"]
        if statut == "waitingForTrigger":     # attendait un prix ; s'il part, son départ a une autre heure
            jamais_partis.add(cle)
        elif statut != "activated":
            finis[cle] = l["state"]
    fait = annonce = 0.0
    for s in [s for cle, s in finis.items() if cle not in jamais_partis]:
        jetons, dollars = float(s["executedSz"]), float(s["executedNtl"])
        p = dollars / jetons if jetons else float(prix.get(s["coin"]) or 0)
        if p:
            fait, annonce = fait + dollars, annonce + float(s["sz"]) * p
    return [round(fait / annonce, 3) if annonce else None, len(set(finis) - jamais_partis)]


def parole(attendre=12, au_plus=20):
    """Le passé des comptes qui viennent d'annoncer un ordre de 5 minutes et plus. Un compte est relu toutes les 20 minutes au plus."""
    time.sleep(attendre)                      # laisse à `etales` le temps de lire les annonces de cette minute
    maintenant, x, reste, lectures = time.time(), [], [], 0
    for compte in [c for c, (t, _) in _parole["lus"].items() if maintenant - t > 1200]:
        del _parole["lus"][compte]
    if not _parole["attente"]:
        return []
    prix = lire(HL, {"type": "allMids"})      # en panne : la file reste entière pour la minute suivante
    file, _parole["attente"] = _parole["attente"], []
    for numero, compte in file:
        if compte not in _parole["lus"]:
            if lectures >= au_plus:
                reste.append((numero, compte))
                continue
            lectures += 1
            try:
                _parole["lus"][compte] = (maintenant, part_tenue(lire(HL, {"type": "twapHistory", "user": compte}, delai=25), prix))
            except Exception:
                reste.append((numero, compte))
                continue
        x.append([numero, *_parole["lus"][compte][1]])
    _parole["attente"] = (reste + _parole["attente"])[-500:]
    return [{"g": "parole", "x": x}] if x else []


# Volume sur 24 h, en dollars, à partir duquel un contrat est relevé. Celui de « prix1m » ne doit pas bouger : des essais scellés lisent
# cette ligne, et d'autres contrats changeraient leurs paris. Sur « xyz », le volume s'effondre le week-end, quand ces prix servent le plus
# (78 contrats à plus d'un million le mercredi 23/12/2026, 33 le samedi) : seuil bas, pour qu'aucun ne disparaisse du samedi au lundi.
VOLUME, VOLUME_PETITS, VOLUME_XYZ = 1e6, 2e5, 1e4


def prix1m(avec_volume=False, place=""):
    meta, ctx = lire(HL, {"type": "metaAndAssetCtxs", "dex": place})
    bons = [(u["name"], c, float(c["dayNtlVlm"])) for u, c in zip(meta["universe"], ctx) if c.get("midPx") and c.get("impactPxs")]
    genres = [("prix1m_" + place, VOLUME_XYZ, math.inf)] if place else [("prix1m", VOLUME, math.inf), ("prix1m_petits", VOLUME_PETITS, VOLUME)]
    r = [{"g": g, "x": {n: [float(c["midPx"]), *map(float, c["impactPxs"])] for n, c, v in bons if bas <= v < haut}} for g, bas, haut in genres]
    if avec_volume:
        r[0]["v"] = {n: round(v) for n, _, v in bons}
    return r


def prix_obtenu(cote, dollars):
    """Prix moyen d'un ordre au marché de `dollars` contre ce côté du carnet, meilleurs prix d'abord ; None si le carnet est trop court."""
    reste, jetons = dollars, 0.0
    for p, q in cote:
        pris = min(reste, p * q)
        jetons += pris / p
        reste -= pris
        if reste <= 0:
            return float(f"{dollars / jetons:.6g}")
    return None


def carnet500_hl(coin):
    """[milieu, prix obtenu en vendant 500 $, prix payé en achetant 500 $] chez Hyperliquid ; None si un côté est vide ou illisible."""
    try:
        achats, ventes = ([(float(n["px"]), float(n["sz"])) for n in cote] for cote in lire(HL, {"type": "l2Book", "coin": coin}, delai=5)["levels"])
    except Exception:
        return None
    return [float(f"{(achats[0][0] + ventes[0][0]) / 2:.6g}"), prix_obtenu(achats, 500), prix_obtenu(ventes, 500)] if achats and ventes else None


def prix500():
    """Les archives publiques de carnets ne paraissent qu'à dates irrégulières : ces prix ne se retrouvent pas après coup."""
    suivis = _etales["suivis"]
    with ThreadPoolExecutor(4) as quatre:
        x = {c: p for c, p in zip(suivis, quatre.map(carnet500_hl, suivis)) if p}       # un carnet manqué ne fait pas perdre les autres
    if suivis and not x:
        raise ValueError("aucun carnet lu")
    return [{"g": "prix500", "x": x}] if x else []


LIGHTER = "https://mainnet.zklighter.elliot.ai/api/v1/"
CARNETS_LIGHTER = 45                          # par minute, au plus : Lighter accorde 60 lectures par minute à une adresse, et officiel.py en prend dix
_lighter = {"heure": 0, "marches": {}}        # sigle -> numéro du marché, relu toutes les heures


def carnet500(numero, montants=(500,)):
    """[milieu, prix obtenu en vendant 500 $, prix payé en achetant 500 $] chez Lighter, et de même pour chaque montant ; None si un côté est vide ou illisible."""
    try:
        d = lire(f"{LIGHTER}orderBookOrders?market_id={numero}&limit=100", delai=5)
        achats, ventes = ([(float(o["price"]), float(o["remaining_base_amount"])) for o in d[cote]] for cote in ("bids", "asks"))
    except Exception:
        return None
    if not achats or not ventes:
        return None
    return [float(f"{(achats[0][0] + ventes[0][0]) / 2:.6g}"), *(prix_obtenu(cote, d) for d in montants for cote in (achats, ventes))]


def marche_lighter(coin):
    """Numéro du marché de Lighter qui porte la même crypto que ce contrat d'Hyperliquid, ou None."""
    if time.time() - _lighter["heure"] > 3600:
        _lighter["marches"] = {m["symbol"]: m["market_id"] for m in lire(LIGHTER + "orderBookDetails")["order_book_details"]
                               if m["market_type"] == "perp" and m["status"] == "active"}
        _lighter["heure"] = time.time()
    return _lighter["marches"].get("1000" + coin[1:] if coin[0] == "k" and coin[1:].isupper() else coin)


def prix500_lighter():
    """Pour vérifier l'essai à blanc joué chez Lighter : ses échanges sont publics le lendemain, pas ses carnets."""
    if not _etales["suivis"]:
        return []
    numeros = {c: marche_lighter(c) for c in _etales["suivis"]}
    communs = [c for c, n in numeros.items() if n is not None][:CARNETS_LIGHTER]
    with ThreadPoolExecutor(4) as quatre:
        x = {c: p for c, p in zip(communs, quatre.map(lambda c: carnet500(numeros[c]), communs)) if p}
    if communs and not x:
        raise ValueError("aucun carnet lu")
    return [{"g": "prix500_lighter", "x": x}] if x else []


COUT_LIGHTER = {1: ("BTC", "ETH", "SOL"), 15: ("BTC", "AAPL", "AMD", "AMZN"), 16: ("COIN", "CRCL", "DRAM", "GOOGL"), 17: ("HOOD", "INTC", "META", "MSFT"),
                18: ("MU", "NBIS", "NVDA", "QQQ"), 19: ("SKHY", "SPCX", "SPY", "TSLA")}      # quatre par minute : avec CARNETS_LIGHTER et officiel.py, moins de 60


def cout_lighter(coins):
    """Ce que coûterait un ordre à heure fixe. Les échanges publics de Lighter ne le disent pas : on n'y voit que les prix qui ont plu à quelqu'un."""
    x = {c: p for c in coins if (n := marche_lighter(c)) is not None and (p := carnet500(n, (1000, 10000)))}
    if not x:
        raise ValueError("aucun carnet lu")
    return [{"g": "cout_lighter", "x": x}]


UPDOWN = ("BTC", "ETH", "SOL", "XRP", "BNB", "DOGE", "HYPE")
_jetons = {}        # marché -> numéros officiels de ses deux côtés, hausse puis baisse


def marches_updown(t):
    """{« BTC5 » : nom officiel du marché en cours à l'heure t}."""
    return {f"{a}{h}": f"{a.lower()}-updown-{h}m-{int(t // (60 * h) * 60 * h)}" for a in UPDOWN for h in (5, 15)}


def chercher_jetons(noms):
    manquent = [n for n in noms if n not in _jetons]
    if manquent:
        for e in lire("https://gamma-api.polymarket.com/events?limit=50&" + "&".join("slug=" + n for n in manquent)):
            m = e["markets"][0]
            cotes = dict(zip(map(str.lower, json.loads(m["outcomes"])), json.loads(m["clobTokenIds"])))
            _jetons[e["slug"]] = (cotes["up"], cotes["down"])


def prix_updown(marches):
    """Prix des deux côtés de chaque marché, tous les carnets lus en une seule demande."""
    connus = {nom: _jetons[m] for nom, m in marches.items() if m in _jetons}
    carnets = {c["asset_id"]: sorted((float(o["price"]), float(o["size"])) for o in c["asks"])
               for c in lire("https://clob.polymarket.com/books", [{"token_id": j} for cotes in connus.values() for j in cotes])}
    prix = {nom: [prix_obtenu(carnets.get(j, []), d) for j in cotes for d in (5, 25, 100)] for nom, cotes in connus.items()}
    return {nom: [p and round(p, 4) for p in ps] for nom, ps in prix.items()}


def updown(secondes=(10, 20)):
    debut, lignes = time.time() // 60 * 60, []
    marches = marches_updown(debut)
    chercher_jetons(marches.values())
    for s in secondes:
        time.sleep(max(0, debut + s - time.time()))
        lignes.append({"g": "updown", "lu": round(time.time(), 1), "x": prix_updown(marches)})
    suivants = marches_updown(debut + 300).values()          # connus d'avance : rien à chercher au départ du marché
    for m in [m for m in _jetons if m not in suivants and m not in marches.values()]:
        del _jetons[m]
    chercher_jetons(suivants)
    return lignes


def prix_kraken():
    x = {}
    for t in lire(KRAKEN + "tickers")["tickers"]:
        if not t["symbol"].startswith("PF_") or t.get("suspended") or float(t.get("volumeQuote") or 0) < 1e5:
            continue
        o = lire(KRAKEN + "orderbook?symbol=" + t["symbol"])["orderBook"]
        achats, ventes = sorted(o["bids"], reverse=True), sorted(o["asks"])
        if achats and ventes:
            milieu = float(f"{(achats[0][0] + ventes[0][0]) / 2:.6g}")
            x[t["symbol"][3:-3].replace("XBT", "BTC")] = [milieu, prix_obtenu(achats, 5000), prix_obtenu(ventes, 5000)]
        time.sleep(0.15)
    return [{"g": "prix_kraken", "x": x}]


# --- ordres étalés annoncés sur CoW Swap (Ethereum) ----------------------------------------------------------------

ETHEREUM = ("https://ethereum-rpc.publicnode.com", "https://public-eth.nownodes.io", "https://rpc.mevblocker.io")   # nœuds publics, sans clé
PLANS = "0xfdaFc9d1902f4e0b84f65F49f244b32b31013b74"                                           # contrat ComposableCoW
ANNONCE = "0x2cceac5555b0ca45a3744ced542f54b56ad2eb45e521962372eef212a2cbf361"                  # ConditionalOrderCreated
ETALE = "6cf1e9ca41f7611def408122793c358a3d11e5a5"                                             # type « ordre étalé » (TWAP)
BASES = {"dac17f958d2ee523a2206206994597c13d831ec7": "USD", "a0b86991c6218b36c1d19d4a2e9eb0ce3606eb48": "USD",   # USDT, USDC
         "6b175474e89094c44da98b954eedeac495271d0f": "USD", "dc035d45d973e3ec169d2276ddab16f1e407384f": "USD",   # DAI, USDS
         "f939e0a03fb07f59a73314e73794be0e57ac1b4e": "USD", "40d16fc0246ad3160ccc09b8d0d3a2cd28ae6c2f": "USD",   # crvUSD, GHO
         "4c9edd5852cd905f086c759e8383e09bff1e68b3": "USD", "6c3ea9036406852006290770bedfcaba0e23a0e8": "USD",   # USDe, PYUSD
         "c02aaa39b223fe8d0a0e5c4f27ead9083c756cc2": "ETH", "e" * 40: "ETH",                                     # WETH, ETH
         "2260fac5e5542a773aa44fbcfedf7c193bc2c599": "BTC", "cbb7c0000ab88b473b1f5afd9ef808440eed33bf": "BTC"}   # WBTC, cbBTC
_cow = {"bloc": 0, "jetons": {"e" * 40: ("ETH", 18)}, "noms": {}, "ouverts": {}}     # ouverts : numéro -> (fin prévue en s, compte, empreinte du plan)


def ethereum(*appels):
    """Résultats de plusieurs appels JSON-RPC (méthode, paramètre, ...) envoyés ensemble ; les nœuds suivants servent de secours."""
    corps = [{"jsonrpc": "2.0", "id": i, "method": m, "params": list(p)} for i, (m, *p) in enumerate(appels)]
    for i, noeud in enumerate(ETHEREUM):
        try:
            return [r["result"] for r in sorted(lire(noeud, corps), key=lambda r: r["id"])]
        except Exception:
            if i == len(ETHEREUM) - 1:
                raise


def lecture(contrat, donnees):
    return ("eth_call", {"to": "0x" + contrat[-40:], "data": donnees}, "latest")


def plan_cow(journal):
    """Décode une annonce ; None si ce n'est pas un ordre étalé."""
    d = journal["data"][2:]
    m = [d[i:i + 64] for i in range(0, len(d), 64)]
    if len(m) < 15 or m[1][-40:] != ETALE:
        return None
    part, mini, depart, n, pas = (int(x, 16) for x in m[8:13])
    ts = int(journal["blockTimestamp"], 16)
    return {"vend": m[5][-40:], "achete": m[6][-40:], "quantite": part * n, "minimum": mini * n, "ts": ts,
            "fin": max(ts, depart) + n * pas, "duree": n * pas, "numero": journal["transactionHash"][2:12] + journal["logIndex"][2:]}


def jetons_cow(adresses):
    """Sigle et nombre de décimales des jetons, lus une seule fois."""
    neufs = [a for a in dict.fromkeys(adresses) if a not in _cow["jetons"]]
    if neufs:
        r = ethereum(*[lecture(a, x) for a in neufs for x in ("0x95d89b41", "0x313ce567")])
        for i, a in enumerate(neufs):
            b = bytes.fromhex(r[2 * i][2:])
            sigle = b[64:64 + int.from_bytes(b[32:64], "big")] if len(b) >= 96 else b.rstrip(b"\0")
            _cow["noms"][a] = sigle.decode(errors="ignore")
            _cow["jetons"][a] = (_cow["noms"][a].upper(), int(r[2 * i + 1], 16))
    return _cow["jetons"]


def prix_sigles(sigles):
    """Prix en dollars des sigles connus de Binance (comptant), sinon de Hyperliquid, sinon de Gate."""
    p = {x["symbol"][:-4]: float(x["price"]) for x in lire("https://data-api.binance.vision/api/v3/ticker/price") if x["symbol"].endswith("USDT")}
    if any(s not in p for s in sigles):
        for nom, v in lire(HL, {"type": "allMids"}).items():
            p.setdefault(nom[1:] if nom[0] == "k" else nom, float(v) / (1000 if nom[0] == "k" else 1))
    if any(s not in p for s in sigles):
        for x in lire("https://api.gateio.ws/api/v4/spot/tickers"):
            if x["currency_pair"].endswith("_USDT") and float(x["last"] or 0):
                p.setdefault(x["currency_pair"][:-5], float(x["last"]))
    return p


def ligne_cow(plan, jetons, prix):
    """[ms, sigle, sens, dollars, minutes, numéro, rapport] ; None si l'ordre n'oppose pas un jeton à des dollars, de l'ETH ou du BTC."""
    bv, ba = BASES.get(plan["vend"]), BASES.get(plan["achete"])
    if bool(bv) == bool(ba):
        return None
    base = bv or ba
    base = 1.0 if base == "USD" else prix[base]
    (sv, dv), (sa, da) = jetons[plan["vend"]], jetons[plan["achete"]]
    vendu, mini = plan["quantite"] / 10 ** dv, plan["minimum"] / 10 ** da
    if ba:      # vente du jeton
        p, limite = prix.get(sv), mini * base / vendu
        taille, sigle, sens, rapport = vendu * (p or limite), sv, -1, p and limite / p
    else:       # achat du jeton
        p, taille = prix.get(sa), vendu * base
        sigle, sens, rapport = sa, 1, p and p * mini / taille
    return [plan["ts"] * 1000, sigle, sens, round(taille), round(plan["duree"] / 60), plan["numero"], p and float(f"{rapport:.3g}")]


COURS_COW = "https://api.cow.fi/mainnet/api/v1/quote"
USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
MISE = 1000
_petits = {"suivis": {}, "finis": [], "vus": []}   # suivis : numéro -> achat simulé à faire, puis à revendre ; vus : derniers numéros déjà pris en compte


def echange(vend, achete, quantite):
    """Quantité reçue pour cet échange d'après CoW Swap, frais de réseau déduits. C'est une demande de prix : aucun ordre n'est envoyé."""
    return int(lire(COURS_COW, {"sellToken": vend, "buyToken": achete, "from": "0x" + "1".rjust(40, "0"), "kind": "sell",
                                "sellAmountBeforeFee": str(quantite), "priceQuality": "optimal", "validFor": 1800,
                                "signingScheme": "eip712", "onchainOrder": False}, delai=25)["quote"]["buyAmount"])


def suivre(plan, ligne):
    """Retient un achat annoncé d'au moins 20 000 $ sur au moins 30 minutes, vu moins d'une heure après son annonce."""
    _, _, sens, taille, minutes, n, _ = ligne
    if sens == 1 and taille >= 20000 and minutes >= 30 and time.time() - plan["ts"] < 3600 and n not in _petits["vus"]:
        _petits["vus"] = _petits["vus"][-199:] + [n]
        _petits["suivis"][n] = {"jeton": "0x" + plan["achete"], "sigle": _cow["noms"][plan["achete"]], "decimales": _cow["jetons"][plan["achete"]][1],
                                "usd": taille, "annonce": plan["ts"],
                                "fin": plan["ts"] + min(max(plan["fin"] - plan["ts"], 3900), 72 * 3600)}


def petits():
    suivis, r = _petits["suivis"], []
    for n, s in list(suivis.items()):
        maintenant, etape = time.time(), "vente" if "recu" in s else "achat"
        if n not in suivis or maintenant < (s["annonce"] + 300 if etape == "achat" else s["fin"]) or maintenant < s.get("pause", 0):
            continue
        s["pause"] = maintenant + 240            # nouvel essai quatre minutes après une panne, et jamais deux tours sur le même achat
        try:
            if etape == "achat":
                recu = echange(USDC, s["jeton"], MISE * 10 ** 6)
                fait = {"recu": str(recu), "prix": float(f"{MISE / recu * 10 ** s['decimales']:.6g}"), "retour": round(echange(s["jeton"], USDC, recu) / 1e6, 2)}
            else:
                fait = {"rend": round(echange(s["jeton"], USDC, int(s["recu"])) / 1e6, 2)}
            eth = float(lire("https://data-api.binance.vision/api/v3/ticker/price?symbol=ETHUSDT")["price"])
        except Exception as e:
            if maintenant < (s["annonce"] + 3600 if etape == "achat" else s["fin"] + 86400):
                continue
            etape, fait, eth = "rate", {"etape": etape, "erreur": f"{type(e).__name__} {e}"[:120]}, None
        r.append({"g": "petit", "quoi": etape, "n": n, **({k: s[k] for k in ("jeton", "sigle", "usd", "annonce", "fin")} if etape == "achat" else {}),
                  **fait, **({"eth": eth} if eth else {})})
        s.update(fait, pause=0, **({"fait_" + etape: round(maintenant), "eth_" + etape: eth}))
        if etape != "achat":
            _petits["finis"].append({"n": n, **suivis.pop(n)})
    return r


def a_garder():
    """Ce que le tour suivant reprendra : achats simulés, ouverts et finis ; contrats dont le dernier ordre étalé vient de finir ; heures où les derniers
    ordres étalés ont été vus."""
    return ("petits.json", _petits), ("vifs.json", _etales["vifs"]), ("su.json", _etales["su"])


def garder(dossier):
    for nom, contenu in a_garder():
        chemin = os.path.join(dossier, nom)
        with open(chemin + ".tmp", "w") as f:
            f.write(json.dumps(contenu, separators=(",", ":")))
        os.replace(chemin + ".tmp", chemin)


def reprendre(dossier):
    for nom, contenu in a_garder():
        try:
            with open(os.path.join(dossier, nom)) as f:
                contenu.update(json.load(f))
        except (FileNotFoundError, ValueError):  # premier tour, ou fichier illisible : on repart de rien
            pass


def cow():
    maintenant = time.time()
    dernier = int(ethereum(("eth_blockNumber",))[0], 16)
    premier = not _cow["bloc"]                    # au démarrage : 24 heures relues pour connaître les ordres ouverts, sans les redonner
    journaux = ethereum(("eth_getLogs", {"address": PLANS, "topics": [ANNONCE], "toBlock": hex(dernier),
                                         "fromBlock": hex(dernier - 7200 if premier else _cow["bloc"] + 1)}))[0] if dernier > _cow["bloc"] else []
    lus = [(j, p) for j in journaux for p in [plan_cow(j)] if p and p["fin"] > maintenant]
    jetons = jetons_cow([a for _, p in lus for a in (p["vend"], p["achete"])])
    seuls = [(j, p) for j, p in lus if bool(BASES.get(p["vend"])) != bool(BASES.get(p["achete"]))]
    x = []
    if seuls:
        prix = prix_sigles({jetons[a][0] for _, p in seuls for a in (p["vend"], p["achete"]) if a not in BASES})
        for _, p in seuls:
            ligne = ligne_cow(p, jetons, prix)
            suivre(p, ligne)
            if not premier or maintenant - p["ts"] < 900:
                x.append(ligne)
        for (j, p), empreinte in zip(seuls, ethereum(*[lecture(PLANS, "0x5500079d" + j["data"][2:]) for j, _ in seuls])):
            _cow["ouverts"][p["numero"]] = (p["fin"], j["topics"][1][2:], empreinte[2:])
    _cow["bloc"] = max(dernier, _cow["bloc"])
    ouverts = _cow["ouverts"] = {k: v for k, v in _cow["ouverts"].items() if v[0] > maintenant}
    etats = ethereum(*[lecture(PLANS, "0x6108c532" + v[1] + v[2]) for v in ouverts.values()]) if ouverts else []
    fin = [k for k, e in zip(list(ouverts), etats) if int(e, 16) == 0]   # plan retiré par son auteur avant la fin prévue
    for k in fin:
        del ouverts[k]
    return [{"g": "cow", "x": sorted(x), "fin": fin}] if x or fin else []


# --- portefeuilles et avis -----------------------------------------------------------------------------------------

_groupes = {"jour": None}


def choisir(lignes, n=100):
    """Comptes de plus de 200 000 $ : les n plus gagnants et les n plus perdants sur un mois."""
    v = [(float(dict(l["windowPerformances"])["month"]["pnl"]), l["ethAddress"]) for l in lignes if float(l["accountValue"]) > 2e5]
    v.sort()
    return {"perdants": [a for p, a in v[:n] if p < 0], "gagnants": [a for p, a in v[-n:] if p > 0]}


def portefeuilles():
    jour = time.strftime("%Y-%m-%d", time.gmtime())
    if _groupes["jour"] != jour:   # liste fixée une fois par jour, avec le classement du moment
        _groupes.update(choisir(lire(CLASSEMENT, delai=60)["leaderboardRows"]), jour=jour)
    sortie = []
    for groupe in ("gagnants", "perdants"):
        x, lus = {}, 0
        for adresse in _groupes[groupe]:
            try:
                etat = lire(HL, {"type": "clearinghouseState", "user": adresse})
            except Exception:
                continue
            lus += 1
            for p in etat["assetPositions"]:
                p = p["position"]
                v, r = float(p["positionValue"]), x.setdefault(p["coin"], [0, 0, 0, 0])
                i = 0 if float(p["szi"]) > 0 else 1
                r[i] += round(v)
                r[i + 2] += 1
            time.sleep(0.12)
        gros = dict(sorted(x.items(), key=lambda c: -(c[1][0] + c[1][1]))[:40])
        sortie.append({"g": "portefeuilles", "groupe": groupe, "lus": lus, "x": gros})   # achat $, vente $, nb, nb
    return sortie


_avis = {}


def avis(actif):
    d = lire(f"https://api.stocktwits.com/api/2/streams/symbol/{actif}.X.json")["messages"]
    neufs = [[m["created_at"], ((m.get("entities") or {}).get("sentiment") or {}).get("basic")]
             for m in d if m["id"] > _avis.get(actif, 0)]
    if d:
        _avis[actif] = max(m["id"] for m in d)
    return [{"g": "avis", "a": actif, "x": neufs}] if neufs else []


# --- boucle --------------------------------------------------------------------------------------------------------

def taches(minute):
    """(nom, fonction, arguments) à faire à cette minute."""
    l = [("prix500", prix500, ()), ("prix500 lighter", prix500_lighter, ())]             # en premier : le prix du début de la minute
    if minute == 0:
        l += [(f"carnet_pile {p}", carnet_pile, (p,)) for p in PILES]
    l += [(f"carnet {p} {a}", carnet, (p, a)) for p in PLACES for a in ACTIFS]
    l += [(f"liquidations {a}", liquidations, (a,)) for a in ACTIFS]
    l += [("etales", etales, ()), ("parole", parole, ()), ("cow", cow, ()), ("petits", petits, ()), ("prix1m", prix1m, (minute % 30 == 0,)), ("prix1m xyz", prix1m, (minute % 30 == 0, "xyz")),
          ("updown", updown, ()), ("pots", pots.pots_et_cotes, (minute,))]
    if minute in COUT_LIGHTER:
        l += [("prix cout_lighter", cout_lighter, (COUT_LIGHTER[minute],))]
    if minute % 5 == 4:                        # juste avant l'heure pile
        l += [(f"carnet_large {p} {a}", carnet_large, (p, a)) for p in PLACES_LARGES for a in ("BTC", "ETH")]
    if minute % 5 == 0:
        l += [("contrats", contrats, ())]
        l += [(f"avis {a}", avis, (a,)) for a in ACTIFS]
    if minute % 30 == 8:
        l += [("prix kraken", prix_kraken, ())]
    if minute % 60 == 6:
        l += [(f"dvol {a}", dvol, (a,)) for a in ("BTC", "ETH")]
    if minute % 15 == 2:
        l += [(f"options {a}", options, (a,)) for a in ("BTC", "ETH")] + [("portefeuilles", portefeuilles, ())]
    return l


def ecrire(dossier, lignes, suffixe=".jsonl.gz"):
    """Ajoute les lignes à la fin du fichier de leur heure (un bloc gzip complet à chaque fois, lisible même après une coupure)."""
    par_heure = {}
    for l in lignes:
        par_heure.setdefault(time.strftime("%Y-%m-%d/%H", time.gmtime(l["t"])), []).append(l)
    for h, ls in par_heure.items():
        chemin = os.path.join(dossier, h + suffixe)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with gzip.open(chemin, "at") as f:
            f.writelines(json.dumps(x, separators=(",", ":")) + "\n" for x in ls)


def executer(tache):
    nom, f, args = tache
    try:
        r = f(*args)
        t = round(time.time(), 1)
        return [dict(t=t, **x) for x in r]
    except Exception as e:
        return [{"t": round(time.time(), 1), "g": "panne", "quoi": nom, "erreur": f"{type(e).__name__} {e}"[:120]}]


def main(duree, dossier):
    fin, tampon = time.time() + duree, []
    arret = {"demande": False}
    signal.signal(signal.SIGTERM, lambda *_: arret.update(demande=True))
    lents, rapides = ThreadPoolExecutor(3), ThreadPoolExecutor(13)
    en_cours, ecrit = [], time.time()
    reprendre(dossier)
    threading.Thread(target=guetter, daemon=True).start()
    while time.time() < fin and not arret["demande"]:
        minute = int(time.time() // 60)
        for t in taches(minute % 60):
            en_cours.append((rapides if t[0].startswith(("carnet", "contrats", "liquid", "avis", "etales", "parole", "cow", "petits", "prix1m", "prix500", "updown", "pots")) else lents).submit(executer, t))
        while int(time.time() // 60) == minute and time.time() < fin and not arret["demande"]:
            time.sleep(0.5)
        finis = [f for f in en_cours if f.done()]
        en_cours = [f for f in en_cours if not f.done()]
        tampon += [l for f in finis for l in f.result()]
        if tampon and time.time() - ecrit > 290:
            ecrire(dossier, tampon)
            garder(dossier)
            tampon, ecrit = [], time.time()
    tampon += [l for f in en_cours for l in f.result()]
    ecrire(dossier, tampon)
    garder(dossier)


if __name__ == "__main__":
    main(float(sys.argv[1]), sys.argv[2])

"""Le prix des mêmes cryptos sur huit autres bourses (26/12/2026) : quand tout tombe, sont-elles encore d'accord entre elles ?

Avant d'acheter, un programme doit vérifier que le prix de sa plateforme n'est pas faux, en le comparant à celui des autres. En pleine panique, les bourses ont jusqu'à 15 % d'écart, d'après
les bougies d'une minute de douze paniques : `boite_noire.py` se sert d'ici pour enregistrer ce qu'elles montrent vraiment au même instant.

Une seule question par bourse, toutes en même temps, réponse attendue 4 secondes au plus. Prix du milieu entre achat et vente, pour une unité de la crypto (kPEPE, 1000PEPE et PEPE sont la même),
en dollars : les prix en USDT sont divisés par celui de l'USDC. Un carnet qui a plus de 3 % entre achat et vente ne donne pas de prix. Données publiques, sans compte ni clé.
"""
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait

import collectes

DELAI, ECART_MAX = 4, 0.03
NOMS = {"XBT": "BTC", "XDG": "DOGE"}
EQUIPE = ThreadPoolExecutor(16)


def unite(nom):
    """(crypto, nombre d'unités dans un contrat) : 1000PEPE et kPEPE -> ("PEPE", 1000)."""
    m = re.fullmatch(r"(k(?=[A-Z])|1M(?=[A-Z]{3})|1000000|100000|10000|1000)?(.+)", nom)
    n = {None: 1, "k": 1000, "1M": 10 ** 6}.get(m[1]) or int(m[1])
    return NOMS.get(m[2], m[2]), n


def _milieu(achat, vente):
    a, v = float(achat or 0), float(vente or 0)
    return (a + v) / 2 if 0 < a <= v <= a * (1 + ECART_MAX) else None


def _json(url):
    return collectes._json(url, timeout=DELAI)


def _lighter():
    return {x["symbol"]: float(x["mark_price"]) for x in _json("https://mainnet.zklighter.elliot.ai/api/v1/orderBookDetails")["order_book_details"] if x["status"] == "active"}, 1


def _binance():
    d = {x["symbol"]: _milieu(x["bidPrice"], x["askPrice"]) for x in _json("https://data-api.binance.vision/api/v3/ticker/bookTicker")}
    return {s[:-4]: p for s, p in d.items() if s.endswith("USDT")}, d.get("USDCUSDT") or 1


def _okx():
    return {x["instId"][:-10]: _milieu(x["bidPx"], x["askPx"]) for x in _json("https://www.okx.com/api/v5/market/tickers?instType=SWAP")["data"] if x["instId"].endswith("-USDT-SWAP")}, None


def _kraken():
    return {x["symbol"][3:-3]: _milieu(x.get("bid"), x.get("ask")) for x in _json("https://futures.kraken.com/derivatives/api/v3/tickers")["tickers"]
            if x["symbol"].startswith("PF_") and x["symbol"].endswith("USD") and not x.get("suspended")}, 1


def _gate():
    return {x["contract"][:-5]: _milieu(x.get("highest_bid"), x.get("lowest_ask")) for x in _json("https://api.gateio.ws/api/v4/futures/usdt/tickers") if x["contract"].endswith("_USDT")}, None


def _bitget():
    return {x["symbol"][:-4]: _milieu(x["bidPr"], x["askPr"]) for x in _json("https://api.bitget.com/api/v2/mix/market/tickers?productType=USDT-FUTURES")["data"] if x["symbol"].endswith("USDT")}, None


def _kucoin():
    return {x["symbol"][:-5]: _milieu(x["bestBidPrice"], x["bestAskPrice"]) for x in _json("https://api-futures.kucoin.com/api/v1/allTickers")["data"] if x["symbol"].endswith("USDTM")}, None


def _mexc():
    return {x["symbol"][:-5]: _milieu(x.get("bid1"), x.get("ask1")) for x in _json("https://contract.mexc.com/api/v1/contract/ticker")["data"] if x["symbol"].endswith("_USDT")}, None


# Chaque lecteur rend ({nom chez cette bourse: prix du milieu}, prix de l'USDC dans sa monnaie : 1 pour des dollars, None pour de l'USDT à ramener en dollars).
LECTEURS = {"lighter": _lighter, "binance": _binance, "okx": _okx, "kraken": _kraken, "gate": _gate, "bitget": _bitget, "kucoin": _kucoin, "mexc": _mexc}


def lire(cryptos):
    """{"t": instant de la demande, "s": secondes, "muettes": [bourse], "prix": {crypto: {bourse: prix d'une unité}}} pour ces cryptos, écrites comme une bourse les écrit."""
    t, voulues = time.time(), {unite(c)[0] for c in cryptos}
    travaux = {b: EQUIPE.submit(f) for b, f in LECTEURS.items()}
    wait(travaux.values(), timeout=DELAI + 1)
    lus = {b: q.result() for b, q in travaux.items() if q.done() and not q.exception()}
    usdc = lus["binance"][1] if "binance" in lus else 1
    prix = {c: {} for c in sorted(voulues)}
    for b, (noms, monnaie) in lus.items():
        for nom, p in noms.items():
            crypto, n = unite(nom)
            if p and crypto in prix:
                prix[crypto][b] = float(f"{p / n / (monnaie or usdc):.6g}")
    return {"t": round(t, 1), "s": round(time.time() - t, 1), "muettes": sorted(set(LECTEURS) - set(lus)), "prix": prix}


if __name__ == "__main__":                                 # python3 autres.py SOL kPEPE XDG
    import sys
    r = lire(sys.argv[1:] or ["BTC", "SOL", "kPEPE"])
    print(r["s"], "s, muettes :", ", ".join(r["muettes"]) or "aucune")
    for c, p in r["prix"].items():
        print(c, p)

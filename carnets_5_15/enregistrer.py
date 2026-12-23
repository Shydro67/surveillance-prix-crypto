"""Enregistre chaque seconde les carnets d'ordres publics des tours « up or down » de 5 et 15 minutes, et les prix OKX.

Sept cryptos, deux durées. Lecture seule : aucun ordre, aucun compte, aucune clé. Usage : python enregistrer.py SECONDES SORTIE.jsonl.gz
Une ligne = [heure avant la lecture, heure après, [[crypto, durée, début, 3 offres d'achat, 3 offres de vente] du côté Up], {crypto: prix}].
Les échecs sont écrits aussi ([heure, "erreur", texte]) : un trou dans les données se voit.
"""
import gzip
import json
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

CRYPTOS = ["btc", "eth", "sol", "xrp", "bnb", "doge", "hype"]
DUREES = {300: "5m", 900: "15m"}
GAMMA = "https://gamma-api.polymarket.com/events?slug="
CARNETS = "https://clob.polymarket.com/books"
PRIX = "https://www.okx.com/api/v5/market/tickers?instType=SPOT"


def lire(url, corps=None):
    r = urllib.request.Request(url, data=json.dumps(corps).encode() if corps is not None else None,
                               headers={"User-Agent": "lecteur/1.0", "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=8) as f:
        return json.loads(f.read())


def tours(t):
    """Tours en cours à l'instant t : (crypto, durée en secondes, début)."""
    return [(c, d, int(t) // d * d) for c in CRYPTOS for d in DUREES]


def niveaux(liste, achat):
    """Les trois meilleurs prix d'un côté du carnet, le meilleur en premier."""
    return sorted(((float(x["price"]), float(x["size"])) for x in liste), reverse=achat)[:3]


def prix():
    d = {x["instId"]: float(x["last"]) for x in lire(PRIX)["data"] if x["last"]}
    return {c: d.get(c.upper() + "-USDT") for c in CRYPTOS}


def jeton(tour):
    c, d, debut = tour
    e = lire(f"{GAMMA}{c}-updown-{DUREES[d]}-{debut}")
    return json.loads(e[0]["markets"][0]["clobTokenIds"])[0] if e else None


def main(duree, sortie):
    fin, jetons, n = time.time() + duree, {}, 0
    with gzip.open(sortie, "at") as f, ThreadPoolExecutor(8) as ex:
        while time.time() < fin:
            t = time.time()
            try:
                en_cours = tours(t)
                manquants = [k for k in en_cours if k not in jetons]
                for k, v in zip(manquants, ex.map(jeton, manquants)):
                    if v:
                        jetons[k] = v
                inverse = {jetons[k]: k for k in en_cours if k in jetons}
                p = ex.submit(prix)
                carnets = lire(CARNETS, [{"token_id": j} for j in inverse])
                lignes = [[*inverse[b["asset_id"]], niveaux(b["bids"], True), niveaux(b["asks"], False)] for b in carnets]
                f.write(json.dumps([round(t, 2), round(time.time(), 2), lignes, p.result()]) + "\n")
                n += 1
                jetons = {k: v for k, v in jetons.items() if k[2] + k[1] > t}
            except Exception as err:
                f.write(json.dumps([round(t, 2), "erreur", repr(err)[:200]]) + "\n")
                time.sleep(1)
            if n % 300 == 0:
                f.flush()
            time.sleep(max(0, 1 - (time.time() - t)))
    print(n, "relevés")


if __name__ == "__main__":
    main(float(sys.argv[1]), sys.argv[2])

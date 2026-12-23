"""Relevé continu des données de marché qu'on ne peut pas retrouver après coup (sans clé, sans ordre, sans IA).

    python flux/collecter.py DUREE_SECONDES DOSSIER

Une ligne JSON par relevé, dans DOSSIER/AAAA-MM-JJ/HH.jsonl.gz (heure UTC). `t` : heure du relevé en secondes, `g` : genre.

| g | Rythme | Contenu |
| --- | --- | --- |
| carnet | 1 min | BTC, ETH, SOL sur 8 places : meilleurs prix, dollars à l'achat et à la vente à 0,1 / 0,5 / 1 / 2 % du milieu |
| contrats | 5 min | Hyperliquid : prix, financement, encours, prime des 40 contrats les plus échangés |
| liquidations | 1 min | OKX : positions forcées de BTC, ETH, SOL, chacune une seule fois |
| options | 15 min | Deribit : volatilité attendue selon le prix d'exercice et l'échéance, encours et volumes vente / achat |
| portefeuilles | 15 min | Hyperliquid : positions additionnées des 100 comptes les plus gagnants et des 100 plus perdants du mois |
| avis | 5 min | StockTwits : messages récents classés haussiers ou baissiers par leurs auteurs (heure et avis seulement) |
| etales | 1 min | Hyperliquid : ordres étalés (TWAP) qui viennent d'être lancés (`x`) et ceux vus arrêtés (`fin`) |
| prix1m | 1 min | Hyperliquid : par contrat, milieu du carnet et prix obtenu pour environ 6 000 $ à la vente et à l'achat ; `v`, volume en $ sur 24 h, deux fois par heure |
| prix1m_xyz | 1 min | Même chose pour les contrats d'actions, d'indices et de matières premières de la place « xyz » de Hyperliquid |
| prix_kraken | 30 min | Kraken Futures : par contrat, milieu du carnet et prix obtenu pour 5 000 $ à la vente et à l'achat (null si le carnet est trop court) |

etales : une ligne de `x` = [heure de l'annonce en ms, contrat, sens (1 achat, -1 vente), taille en jetons, durée prévue en minutes,
1 si l'ordre ne peut que fermer une position, numéro]. `t` dit quand le relevé l'a su. Jeton au comptant : « @107 » (son numéro) ;
contrat d'une place tierce : « #110003 » (son numéro officiel).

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
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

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

def profondeur(achats, ventes):
    """Résumé d'un carnet. achats, ventes : [(prix, quantité), ...] dans n'importe quel ordre."""
    achats = sorted(((float(p), float(q)) for p, q in achats), reverse=True)
    ventes = sorted((float(p), float(q)) for p, q in ventes)
    b, a = achats[0][0], ventes[0][0]
    m = (a + b) / 2
    da, dv = [], []
    for s in SEUILS:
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


# --- ordres étalés et prix obtenus ---------------------------------------------------------------------------------

ETALES = "https://api.hypurrscan.io/twap/*"   # tous les ordres étalés lancés depuis 24 heures
KRAKEN = "https://futures.kraken.com/derivatives/api/v3/"
_etales = {"noms": [], "vus": {}}             # vus : numéro -> l'ordre était-il déjà arrêté ?


def tri_etales(ordres, noms, vus, maintenant):
    """Ordres neufs et ordres arrêtés depuis le dernier passage. Au premier passage, les ordres de plus de 15 minutes ne sont pas des nouveautés."""
    premier, neufs, finis = not vus, [], []
    for o in ordres:
        w, numero = o["action"]["twap"], o["hash"][2:14]
        if numero not in vus and (not premier or maintenant - o["time"] / 1000 < 900):
            a = w["a"]
            nom = noms[a] if a < len(noms) else f"@{a - 10000}" if 10000 <= a < 100000 else f"#{a}"
            neufs.append([o["time"], nom, 1 if w["b"] else -1, float(w["s"]), w["m"], int(w["r"]), numero])
        if o.get("ended") and not vus.get(numero):
            finis.append(numero)
        vus[numero] = bool(o.get("ended"))
    presents = {o["hash"][2:14] for o in ordres}
    for numero in [k for k in vus if k not in presents]:
        del vus[numero]
    return neufs, finis


def etales():
    ordres = lire(ETALES, delai=25)
    if not _etales["noms"] or any(len(_etales["noms"]) <= o["action"]["twap"]["a"] < 10000 for o in ordres):
        _etales["noms"] = [u["name"] for u in lire(HL, {"type": "meta"})["universe"]]
    neufs, finis = tri_etales(ordres, _etales["noms"], _etales["vus"], time.time())
    return [{"g": "etales", "x": sorted(neufs), "fin": finis}] if neufs or finis else []


def prix1m(avec_volume=False, place=""):
    meta, ctx = lire(HL, {"type": "metaAndAssetCtxs", "dex": place})
    bons = [(u["name"], c) for u, c in zip(meta["universe"], ctx) if c.get("midPx") and c.get("impactPxs")]
    r = {"g": "prix1m" + ("_" + place if place else ""), "x": {n: [float(c["midPx"]), *map(float, c["impactPxs"])] for n, c in bons if float(c["dayNtlVlm"]) >= 1e6}}
    if avec_volume:
        r["v"] = {n: round(float(c["dayNtlVlm"])) for n, c in bons}
    return [r]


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
    l = [(f"carnet {p} {a}", carnet, (p, a)) for p in PLACES for a in ACTIFS]
    l += [(f"liquidations {a}", liquidations, (a,)) for a in ACTIFS]
    l += [("etales", etales, ()), ("prix1m", prix1m, (minute % 30 == 0,)), ("prix1m xyz", prix1m, (minute % 30 == 0, "xyz"))]
    if minute % 5 == 0:
        l += [("contrats", contrats, ())]
        l += [(f"avis {a}", avis, (a,)) for a in ACTIFS]
    if minute % 30 == 8:
        l += [("prix kraken", prix_kraken, ())]
    if minute % 15 == 2:
        l += [(f"options {a}", options, (a,)) for a in ("BTC", "ETH")] + [("portefeuilles", portefeuilles, ())]
    return l


def ecrire(dossier, lignes):
    """Ajoute les lignes à la fin du fichier de leur heure (un bloc gzip complet à chaque fois, lisible même après une coupure)."""
    par_heure = {}
    for l in lignes:
        par_heure.setdefault(time.strftime("%Y-%m-%d/%H", time.gmtime(l["t"])), []).append(l)
    for h, ls in par_heure.items():
        chemin = os.path.join(dossier, h + ".jsonl.gz")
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
    lents, rapides = ThreadPoolExecutor(3), ThreadPoolExecutor(12)
    en_cours, ecrit = [], time.time()
    while time.time() < fin and not arret["demande"]:
        minute = int(time.time() // 60)
        for t in taches(minute % 60):
            en_cours.append((rapides if t[0].startswith(("carnet", "contrats", "liquid", "avis", "etales", "prix1m")) else lents).submit(executer, t))
        while int(time.time() // 60) == minute and time.time() < fin and not arret["demande"]:
            time.sleep(0.5)
        finis = [f for f in en_cours if f.done()]
        en_cours = [f for f in en_cours if not f.done()]
        tampon += [l for f in finis for l in f.result()]
        if tampon and time.time() - ecrit > 290:
            ecrire(dossier, tampon)
            tampon, ecrit = [], time.time()
    tampon += [l for f in en_cours for l in f.result()]
    ecrire(dossier, tampon)


if __name__ == "__main__":
    main(float(sys.argv[1]), sys.argv[2])

"""Kraken pendant une chute de tout le marché (26/12/2026) : répond-il, en combien de temps, et à quels prix ?

Une règle suivie sans argent (R19) achète au comptant chez Kraken les dix cryptos les plus tombées parmi ses trente paires en dollars les plus échangées. Huit
des 87 chutes depuis 2020 sont tombées pendant une panne déclarée par Kraken : `boite_noire.py` se sert d'ici pour enregistrer, aux mêmes instants que le reste,
l'état déclaré de la bourse et le carnet de ces dix cryptos. Une lecture est gardée ainsi, l'erreur telle quelle :
  [instant de la demande, millisecondes de la réponse, état]                 pour "etat" : online, post_only, cancel_only ou maintenance
  [instant de la demande, millisecondes de la réponse, acheteurs, vendeurs]  pour une crypto : 25 rangs [prix, taille] de chaque côté
  [instant de la demande, millisecondes, erreur]                             refus, panne ou réponse trop lente
Hors d'une chute, une seule question par minute : le prix de toutes les paires, pour savoir d'où chacune tombe. Données publiques, sans compte ni clé.
"""
import time
from collections import deque
from statistics import median

import collectes
import krach

API = "https://api.kraken.com/0/public/"
DELAI = 10                              # secondes : une réponse lente est une réponse qui compte ici
PARMI, ACHETEES, VOLUME = 30, 10, 500_000
ETATS = ("online", "post_only", "cancel_only", "maintenance")
SANS = frozenset(                       # comme la règle : ni BTC ni ETH ni leurs doubles, ni monnaies, ni or
    "XBT BTC ETH ETH2 USDT USDC DAI PYUSD USDG USDS TUSD USDD USDE EURT EURC EURQ EURR USDQ USDR EUROP EUR USD GBP AUD CAD CHF JPY PAXG XAUT USTC UST RLUSD "
    "FDUSD USD1 GUSD FIDD USDUC AUSD USDH TBTC WBTC MSOL JITOSOL BMSOL CBETH LSETH STETH WETH WAXL KUSD".split())
CHEZ_HYPERLIQUID = {"XDG": "DOGE"}      # nom de Kraken -> nom de Hyperliquid, quand il change
AILLEURS = {"LUNA": "LUNC", "LUNA2": "LUNA", "LIGHTER": "LIT"}      # … et sur les bourses de autres.py


def chronometrer(url, garder):
    """[instant de la demande, millisecondes, *ce que `garder` rend de la réponse], ou l'erreur à la place."""
    t = time.time()
    try:
        d = collectes._json(url, timeout=DELAI)
        lu = [" ".join(d["error"])] if d.get("error") else garder(d)
    except Exception as e:
        lu = [str(e) or type(e).__name__]
    return [round(t, 2), round(1000 * (time.time() - t)), *lu]


def etat(paires=()):
    return chronometrer(API + "SystemStatus", lambda d: [d["result"]["status"]])


def carnet(paire):
    return chronometrer(f"{API}Depth?pair={paire}&count=25", lambda d: [[x[:2] for x in next(iter(d["result"].values()))[cote]] for cote in ("bids", "asks")])


def bonne(lecture):
    """Kraken a répondu ce qu'on lui demandait."""
    return bool(lecture) and (len(lecture) == 4 or lecture[2] in ETATS)


class Paires:
    """Les paires en dollars de la bourse et leurs prix des quinze dernières minutes."""
    chez_hyperliquid = CHEZ_HYPERLIQUID

    def __init__(self):
        self.noms, self.nommees, self.releves = {}, 0, deque(maxlen=krach.MEDIANE_MIN)

    def nommer(self):
        """{crypto: paire} : ce que la règle a le droit d'acheter."""
        return {b: k for k, v in collectes._json(API + "AssetPairs", timeout=DELAI)["result"].items() for b, _, monnaie in [v.get("wsname", "").partition("/")]
                if monnaie == "USD" and v["aclass_base"] == "currency" and v["status"] == "online" and b not in SANS}

    def cotes(self):
        """{crypto: (dernier prix, dollars échangés en 24 heures)}"""
        r = collectes._json(API + "Ticker", timeout=DELAI)["result"]
        return {c: (float(r[k]["c"][0]), float(r[k]["v"][1]) * float(r[k]["p"][1])) for c, k in self.noms.items() if k in r}

    def relever(self):
        if not self.noms or time.time() - self.nommees > 6 * 3600:      # vide : la bourse avait tout fermé, on redemande
            self.noms, self.nommees = self.nommer(), time.time()
        return self.cotes()

    def suivre(self):
        """Chaque minute."""
        self.releves.append(self.relever())

    def plus_tombees(self, ailleurs):
        """{crypto: paire} : ce que la règle achèterait. Bourse muette, ou suivie depuis trop peu de temps : d'après la baisse chez Hyperliquid (`ailleurs`)."""
        avant = list(self.releves)
        try:
            prix = self.relever()
        except Exception:
            prix = {}
        ancien = next((r for r in avant if r), prix)                            # les volumes d'avant la chute, qui les fait baisser
        volumes = {c: v for c, (_, v) in ancien.items() if v >= VOLUME and c in self.noms}

        def baisse(c):
            p = [x[c][0] for x in avant if c in x]
            if c in prix and len(p) >= krach.PRESENTS_MIN:
                return prix[c][0] / median(p) - 1
            return ailleurs.get(self.chez_hyperliquid.get(c, c), ailleurs.get("k" + c, 0))
        return {c: self.noms[c] for c in sorted(sorted(volumes, key=volumes.get, reverse=True)[:PARMI], key=baisse)[:ACHETEES]}

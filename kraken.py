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


def _chronometrer(question, garder):
    t = time.time()
    try:
        d = collectes._json(API + question, timeout=DELAI)
        lu = [" ".join(d["error"])] if d["error"] else garder(d["result"])
    except Exception as e:
        lu = [str(e) or type(e).__name__]
    return [round(t, 2), round(1000 * (time.time() - t)), *lu]


def etat():
    return _chronometrer("SystemStatus", lambda r: [r["status"]])


def carnet(paire):
    return _chronometrer(f"Depth?pair={paire}&count=25", lambda r: [[x[:2] for x in next(iter(r.values()))[cote]] for cote in ("bids", "asks")])


def bonne(lecture):
    """Kraken a répondu ce qu'on lui demandait."""
    return bool(lecture) and (len(lecture) == 4 or lecture[2] in ETATS)


class Paires:
    """Les paires en dollars de Kraken et leurs prix des quinze dernières minutes."""

    def __init__(self):
        self.noms, self.nommees, self.releves, self.volumes = {}, 0, deque(maxlen=krach.MEDIANE_MIN), {}

    def relever(self):
        """{crypto: dernier prix}, et les dollars échangés en 24 heures."""
        if time.time() - self.nommees > 6 * 3600:
            paires = collectes._json(API + "AssetPairs", timeout=DELAI)["result"]
            self.noms = {b: k for k, v in paires.items() for b, _, monnaie in [v.get("wsname", "").partition("/")]
                         if monnaie == "USD" and v["aclass_base"] == "currency" and v["status"] == "online" and b not in SANS}
            self.nommees = time.time()
        lus = {c: r[k] for r in [collectes._json(API + "Ticker", timeout=DELAI)["result"]] for c, k in self.noms.items() if k in r}
        self.volumes = {c: float(x["v"][1]) * float(x["p"][1]) for c, x in lus.items()}
        return {c: float(x["c"][0]) for c, x in lus.items()}

    def suivre(self):
        """Chaque minute."""
        self.releves.append(self.relever())

    def plus_tombees(self, ailleurs):
        """{crypto: paire} : ce que la règle achèterait. Kraken muet, ou suivi depuis trop peu de temps : d'après la baisse chez Hyperliquid (`ailleurs`)."""
        avant = list(self.releves)
        try:
            prix = self.relever()
        except Exception:
            prix = {}

        def baisse(c):
            p = [x[c] for x in avant if c in x]
            if c in prix and len(p) >= krach.PRESENTS_MIN:
                return prix[c] / median(p) - 1
            return ailleurs.get(CHEZ_HYPERLIQUID.get(c, c), ailleurs.get("k" + c, 0))
        grosses = sorted((c for c, v in self.volumes.items() if v >= VOLUME), key=self.volumes.get, reverse=True)[:PARMI]
        return {c: self.noms[c] for c in sorted(grosses, key=baisse)[:ACHETEES]}

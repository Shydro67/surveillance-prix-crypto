"""Effondrement de tout le marché d'un coup (26/12/2026) : la moitié des cryptos perd 8 % en un quart d'heure, trois à cinq fois par an.

Les alertes de `alertes.py` regardent sept cryptos une par une, et surtout BTC et BNB. Un effondrement des autres cryptos peut leur échapper : le 09/12/2024
la moitié du marché a perdu 10 % en quelques minutes quand le BTC n'en perdait que 1.

Chaque minute, pour chaque crypto de Hyperliquid échangée pour plus de 300 000 $ en 24 heures : écart entre son prix et la médiane de ses prix des
15 minutes d'avant (8 au moins). La médiane de ces écarts, avec 20 cryptos au moins, est la baisse commune.

| baisse commune | téléphone |
| --- | --- |
| 8 % | sonne, même la nuit, une fois par 48 heures, avec les dix cryptos les plus tombées parmi celles échangées pour plus de 2 millions |
| 6 % | message sans son, une fois par 48 heures |

Garde-fou : une des cryptos lues ailleurs (Kraken, OKX) doit avoir perdu 2 % de la même façon, sinon c'est Hyperliquid qui se trompe et seul le fil est
prévenu. Dans les 36 effondrements de 2020 à 2026, la plus tombée de BTC, ETH, SOL, XRP et BNB perdait au moins 3,6 %. Personne ne répond ailleurs : l'alerte
part quand même.

Chute brusque : les mêmes cryptos perdent 2 % en UNE minute (médiane de leurs mouvements depuis le relevé de la minute d'avant), sept à dix-huit fois par an.
Le téléphone ne sonne pas : le signal est noté pour une règle suivie sans argent (R18), une fois par 48 heures.
Dans les mêmes secondes, `boite_noire.py` enregistre les carnets et les devis.
Une panne d'ici n'arrête ni le relevé ni les autres alertes. Données publiques de marché uniquement.
"""
from concurrent.futures import ThreadPoolExecutor
from statistics import median

import alertes
import collectes

NIVEAUX = ((8, True), (6, False))      # % de baisse commune, et si le téléphone sonne
BRUSQUES = (2, 1.5)                    # % perdus en une minute : signal noté ; à partir de 1,5, boite_noire.py enregistre déjà
MEDIANE_MIN, PRESENTS_MIN = 15, 8      # minutes de la médiane, et nombre de relevés qu'il faut au moins
VOLUME_COMMUN, VOLUME_LISTE = 300_000, 2_000_000        # dollars échangés en 24 heures
CRYPTOS_MIN = 20
AILLEURS = 2                           # % perdus par une des cryptos lues sur les autres places
PAUSE_S = 48 * 3600
SEUL = 0                               # à la place d'un niveau : baisse que les autres places ne montrent pas
JAMAIS, PARMI, ACHETEES = frozenset("BTC ETH PAXG XAUT USDC USDT USDE".split()), 30, 10        # panier de R18 : dix des trente plus échangées, sans celles-ci
FIL = ThreadPoolExecutor(1)


def relever():
    """{crypto: (prix du milieu, dollars échangés en 24 heures)} : tous les contrats de Hyperliquid en une question."""
    contrats, etats = collectes._json("https://api.hyperliquid.xyz/info", {"type": "metaAndAssetCtxs"}, timeout=8)
    return {u["name"]: (float(e.get("midPx") or e["markPx"]), float(e["dayNtlVlm"]))
            for u, e in zip(contrats["universe"], etats) if (e.get("midPx") or e.get("markPx")) and not u.get("isDelisted")}


def demander():
    """Lance la lecture sans l'attendre : elle se fait pendant celle des autres prix, et ne retarde donc aucune alerte."""
    return FIL.submit(relever)


class Marche:
    """Les prix des 15 dernières minutes et la baisse commune. `releves` : [(instant, {crypto: prix}, {crypto lue ailleurs: prix})]."""

    def __init__(self, etat=None):
        e = etat or {}
        self.releves = [tuple(r) for r in e.get("releves", [])]
        self.sonne = {int(n): t for n, t in e.get("sonne", {}).items()}       # niveau -> instant du dernier message
        self.commun = self.minute = None            # baisse commune en 15 minutes, et en une minute, en %
        self.brusque = None             # dernière chute brusque : (instant, baisse en %, cryptos que R18 achèterait), pour boite_noire.py
        self.reference = {}             # {crypto: (médiane des 15 derniers relevés, dollars échangés en 24 heures)}, pour boite_noire.py

    def etat(self, avec_prix=False):
        """Pour le tour suivant. Les prix (une trentaine de kilo-octets) ne sont écrits qu'à la fin d'un tour, pour que le suivant ne soit pas aveugle huit
        minutes."""
        return {"sonne": self.sonne, "releves": self.releves if avec_prix else []}

    def _ecarts(self, prix, rang):
        """{crypto: écart entre son prix et la médiane de ses prix d'avant}. `rang` : 1 chez Hyperliquid, 2 ailleurs."""
        r = {}
        for c, p in prix.items():
            avant = [x[rang][c] for x in self.releves if c in x[rang]]
            if p and len(avant) >= PRESENTS_MIN:
                r[c] = p / median(avant) - 1
        return r

    def baisse(self, prix):
        """(baisse commune en %, {crypto: écart}) des `prix` du moment sous la médiane des 15 derniers relevés."""
        ecarts = {c: float(prix[c]) / m - 1 for c, (m, _) in self.reference.items() if c in prix}
        return (100 * median(ecarts.values()) if len(ecarts) >= CRYPTOS_MIN else None), ecarts

    def examiner(self, t, lus, ailleurs):
        """`lus` : ce que rend `relever` ; `ailleurs` : {actif: prix} de Kraken ou OKX. Rend les alertes de alertes.py : aucune, une ou deux."""
        self.releves = [x for x in self.releves if t - 60 * MEDIANE_MIN <= x[0] < t]
        precedent = next((x for x in self.releves if t - x[0] < 61), (t, {}, {}))       # minute d'avant pas relevée : une chute a pu en prendre plusieurs
        prix = {c: p for c, (p, v) in lus.items() if v > VOLUME_COMMUN}
        autres = {a: p for a, p in ailleurs.items() if a in alertes.SEUIL_1H}
        ecarts, chutes = self._ecarts(prix, 1), self._ecarts(autres, 2)
        self.releves.append((t, prix, autres))
        recents = {c: [x[1][c] for x in self.releves[-MEDIANE_MIN:] if c in x[1]] for c in prix}
        self.reference = {c: (median(p), lus[c][1]) for c, p in recents.items() if len(p) >= PRESENTS_MIN}
        self.commun = 100 * median(ecarts.values()) if len(ecarts) >= CRYPTOS_MIN else None
        mouvements = [prix[c] / precedent[1][c] - 1 for c in ecarts if precedent[1].get(c)]
        self.minute = 100 * median(mouvements) if len(mouvements) >= CRYPTOS_MIN else None
        la_bas = [100 * (p / precedent[2][a] - 1) for a, p in autres.items() if precedent[2].get(a)]
        return self._effondrement(t, lus, ailleurs, ecarts, chutes) + self._chute_brusque(t, lus, ailleurs, ecarts, la_bas)

    def _effondrement(self, t, lus, ailleurs, ecarts, chutes):
        niveau, sonore = next(((n, s) for n, s in NIVEAUX if self.commun is not None and self.commun <= -n), (0, False))
        confirme = not chutes or 100 * min(chutes.values()) <= -AILLEURS
        cle = niveau if confirme else SEUL                 # une erreur de Hyperliquid ne doit pas faire taire, plus tard, un vrai effondrement
        if not niveau or any(t - quand < PAUSE_S for n, quand in self.sonne.items() if (n >= niveau if confirme else n == SEUL)):
            return []
        self.sonne[cle] = t
        pires = sorted((c for c in ecarts if lus[c][1] > VOLUME_LISTE), key=ecarts.get)[:10]
        a = alertes.Alerte(
            "krach" if confirme else "ecart_sources", "marché", ailleurs.get("BTC") or 0,
            f"Tout le marché tombe : {alertes.fr(self.commun, signe=True)} % en 15 minutes (la moitié des {len(ecarts)} cryptos suivies a perdu au moins cela). "
            f"Les plus tombées : {', '.join(f'{c} {alertes.fr(100 * ecarts[c], 0, True)} %' for c in pires)}. Rien à faire : ce signal sert à une règle suivie "
            "sans argent." if confirme else
            f"Hyperliquid montre une baisse de tout le marché de {alertes.fr(-self.commun)} % en 15 minutes, que Kraken et OKX ne montrent pas.",
            "baisse", telephone=confirme, urgence=confirme and sonore, niveau=niveau)
        a.sonore = a.urgence
        return [a]

    def _chute_brusque(self, t, lus, ailleurs, ecarts, la_bas):
        """`la_bas` : mouvements de la dernière minute sur les autres places, en %."""
        if self.minute is None or self.minute > -min(BRUSQUES):
            return []
        grosses = sorted((c for c in ecarts if lus[c][1] > VOLUME_LISTE and c not in JAMAIS), key=lambda c: (-lus[c][1], c))[:PARMI]
        panier = sorted(grosses, key=lambda c: (ecarts[c], c))[:ACHETEES]
        self.brusque = (t, self.minute, panier)
        if self.minute > -BRUSQUES[0] or t - self.sonne.get(BRUSQUES[0], 0) < PAUSE_S:
            return []
        self.sonne[BRUSQUES[0]] = t
        return [alertes.Alerte(
            "brusque", "marché", ailleurs.get("BTC") or 0,
            f"Tout le marché a perdu {alertes.fr(-self.minute)} % en une minute (la moitié des {len(ecarts)} cryptos suivies a perdu au moins cela"
            + (f" ; la plus tombée sur Kraken et OKX : {alertes.fr(min(la_bas), signe=True)} %" if la_bas else "")
            + "). Signal de la règle R18, suivie sans argent. Son panier, avec la baisse en 15 minutes : "
            + ", ".join(f"{c} {alertes.fr(100 * ecarts[c], signe=True)} %" for c in panier) + ".",
            "baisse", telephone=False, niveau=BRUSQUES[0])]

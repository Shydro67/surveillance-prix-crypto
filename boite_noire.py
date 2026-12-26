"""Boîte noire des effondrements (26/12/2026) : ce qu'on pouvait vraiment acheter pendant les dix minutes où tout le marché tombe.

Un essai sans argent achète les cryptos les plus tombées juste après un effondrement (`krach.py`) : d'après les chutes passées, tout se joue dans la première
minute, et le relevé continu ne garde qu'un prix par minute. Ici, le prix de toutes les cryptos de Hyperliquid est lu toutes les 5 secondes, en permanence, et
seules les cinq dernières minutes sont gardées en mémoire. Dès que la baisse commune atteint 6 %, puis de nouveau à 8 %, dix minutes sont enregistrées :

  - toutes les 5 secondes, le carnet (20 rangs de chaque côté) des dix cryptos les plus tombées parmi celles échangées pour plus de 2 millions de dollars, puis
    des plus tombées parmi celles échangées pour plus de 300 000, vingt en tout ;
  - toutes les 10 secondes, les devis publics de Jupiter, sans portefeuille ni clé : 1 000 $ de JLP contre chacun des cinq jetons Solana les plus tombés, contre
    des SOL et contre des dollars.

Aux mêmes instants, les deux places où une règle suivie sans argent achèterait au comptant, Kraken (`kraken.py`) et Coinbase (`coinbase.py`) : ce que la bourse
déclare accepter et le carnet des dix cryptos les plus tombées là-bas, avec le temps de réponse et les erreurs. Toutes les 15 secondes, le prix de toutes ces
cryptos sur huit autres bourses (`autres.py`) : sont-elles encore d'accord ? Personne ne les attend : lentes ou en panne, elles ne retardent pas les autres lectures.

Quarante-huit heures après, une fois par minute pendant dix minutes : les mêmes carnets, et les devis dans l'autre sens pour les quantités reçues une minute après
le signal. Chaque semaine, et à chaque nouvelle version d'ici (`VERSION`), une répétition d'une minute en marché calme (`essai.jsonl.gz`) vérifie que tout
s'écrit ; le fil est prévenu sinon.

Une chute brusque (1,5 % en une minute, puis de nouveau à 2 %) est enregistrée plus lentement, pour une règle qui achète dix minutes après : une lecture par
minute pendant 70 minutes, le carnet des dix cryptos que cette règle achèterait et des dix plus échangées, les mêmes devis. Revente 48 heures après, pour les
quantités reçues dix minutes après le signal. Si le script passe la main au milieu, le tour suivant continue dans un fichier `…_suite`.

donnees/krach/<date>_<heure UTC>.jsonl.gz (`…_brusque` pour une chute brusque), puis <même nom>_48h.jsonl.gz. Une ligne JSON par lecture :
  {"signal": 6, "t": …, "reference": {crypto: médiane des 15 minutes d'avant}, "volumes": {crypto: dollars en 24 h}}      à chaque seuil franchi
  {"t": instant, "commun": baisse commune en %, "prix": {crypto: milieu},
   "carnets": {crypto: [heure de la bourse en ms, [[prix, taille], …] des acheteurs, [[prix, taille], …] des vendeurs]},
   "devis": {jeton: {"donne": quantité vendue, "recu": quantité achetée, "impact": …, "bloc": …}},                       quantités dans la plus petite unité
   "kraken": {"etat": […], crypto: […]},                                                    voir kraken.py ; null : pas encore de réponse à la fin de la prise
   "coinbase": {"etat": […], crypto: […]},                                                  voir coinbase.py
   "autres": [{"t": …, "s": …, "muettes": […], "prix": {crypto: {bourse: prix}}}]}                                       voir autres.py ; [null] de même
Données publiques de marché uniquement. Une panne d'ici n'arrête ni le relevé ni les alertes.
"""
import gzip
import json
import os
import threading
import time
import urllib.parse
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait

import autres
import coinbase
import collectes
import krach
import kraken

VERSION = 4                             # à augmenter quand l'enregistrement change : il est alors répété tout de suite
DOSSIER = os.path.join(collectes.ICI, "donnees", "krach")
HL = "https://api.hyperliquid.xyz/info"
PAS_S, DEVIS_S, AUTRES_S, DUREE_S, ACHAT_S = 5, 10, 15, 600, 60           # effondrement ; dernière valeur : secondes entre le signal et l'achat
LENT_S, DUREE_LENTE_S, ACHAT_LENT_S = 60, 70 * 60, 600                    # chute brusque, et revente
RETOUR_APRES_S = 48 * 3600
AVANT = 60                              # lectures gardées d'avance : cinq minutes
CRYPTOS, CRYPTOS_MAX, JETONS_LUS = 20, 24, 5
COMPTANT = {"kraken": kraken, "coinbase": coinbase}
ESSAI_TOUS_LES_S = 7 * 86400
DELAI = 4                               # secondes : une réponse plus lente ne sert plus à rien
MISE = 1000                             # dollars
JLP, JLP_UNITE = "27G8MtK7VtTcCHkpASjSDdkWWYfoqT6ggEuKidVJidD4", 10 ** 6
TOUJOURS = {"SOL": "So11111111111111111111111111111111111111112", "USDC": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"}
JETONS = {                              # contrat de Hyperliquid -> jeton de Solana ; prix comparés le 26/12/2026 : moins de 1 % d'écart (TNSR, presque pas échangé : 7 %)
    "JUP": "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN", "WIF": "EKpQGSJtjMFqKZ9KQanSqYXRcF8fBopzLHYxdM65zcjm",
    "kBONK": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", "FARTCOIN": "9BB6NFEcjBCtnNLFko2FqVQBq8HHM13kCyYcdQbgpump",
    "PENGU": "2zMMhcVQEXDtdE6vsFS7S7D5oUodfJHE8vd1gnBouauv", "TRUMP": "6p6xgHyF7AeE6TZkSmFsko444wqoP15icUSqi2jfGiPN",
    "PUMP": "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn", "JTO": "jtojtomepa8beP8AuQc6eXt5FriJwfFMwQx2v2f9mCL",
    "PYTH": "HZ1JovNiVvGrGNiiYvEozEVgZ58xaU3RKwX8eACQBCt3", "RENDER": "rndrizKT3MK1iimdxRdWabcF7Zg7AR5T4nud4EkHBof",
    "W": "85VBFQZC9TZkfaptBWjvUw7YbZjy52A6mjtPGjstQAmQ", "ME": "MEFNBXixkEbait3xn9bkm8WsJzXtVsaJEn4c8Sam21u",
    "GRASS": "Grass7B4RdKfBCjTKgSqnXkqjwiGvQyFbuSCUJr3XXjs", "IO": "BZLbGTNCSFfoth2GYDtwr7e4imWzpR5jqcUuGEwr646K",
    "MET": "METvsvVRapdj9cFLzq4Tr43xK4tAjQfwX76z3n6mWQL", "MELANIA": "FUAfBo2jgks6gB4Z4LfZkqSZgzNucisEHqnNebaRxM1P",
    "POPCAT": "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr", "MOODENG": "ED5nyyWEzpPPiWimP8vYm7sD7TD3LAt3Q3gRTWHzPJBY",
    "GOAT": "CzLSujWBLFsSjncfkh59rUFqvafWcY5tzedWJSuypump", "BOME": "ukHH6c7mMyiWCf1b9pnWe25TSpkDDt3H5pQZgZ74J82",
    "TNSR": "TNSRxcUxoT9xBG3de7PiJyTDYu7kskLqcpddxnEJAS6", "GRIFFAIN": "KENJSUYLASHUMfHyy5o4Hp2FdNqZg1AsUPhfH2kYvEP"}


def _carnet(crypto):
    d = collectes._json(HL, {"type": "l2Book", "coin": crypto}, DELAI)
    return [d["time"]] + [[[x["px"], x["sz"]] for x in cote] for cote in d["levels"]]


def _devis(entree, sortie, montant):
    d = collectes._json("https://lite-api.jup.ag/swap/v1/quote?" + urllib.parse.urlencode(
        {"inputMint": entree, "outputMint": sortie, "amount": montant, "slippageBps": 100}), timeout=DELAI)
    return {"donne": montant, "recu": int(d["outAmount"]), "impact": d.get("priceImpactPct"), "bloc": d.get("contextSlot")}


def _jlp_pour(dollars):
    """Quantité de JLP qui vaut `dollars`."""
    try:
        prix = float(collectes._json(f"https://lite-api.jup.ag/price/v3?ids={JLP}", timeout=DELAI)[JLP]["usdPrice"])
    except Exception:
        prix = 3.3
    return int(dollars / prix * JLP_UNITE)


class Prise:
    """Un enregistrement : quelles cryptos, quels échanges, à quelle cadence, dans quel fichier."""

    def __init__(self, nom, pas, fin, cryptos=(), echanges=None, signal=None, achat=ACHAT_S, comptant=None):
        self.nom, self.pas, self.fin, self.cryptos, self.echanges = nom, pas, fin, list(cryptos), echanges or {}
        self.comptant, self.en_vol = {b: dict((comptant or {}).get(b) or {}) for b in COMPTANT}, []       # {bourse: {crypto: paire}}, et lectures lancées
        self.signal, self.achat = signal, achat                    # instant du signal, si une revente est à prévoir ; secondes entre lui et l'achat
        self.lignes, self.prochaine, self.prochain_devis, self.prochaines_autres = [], 0, 0, 0
        self.attendus = self.obtenus = 0

    def lire(self, t, ligne, equipe, equipe_comptant):
        self.prochaine = t + self.pas - .5
        travaux = {("carnets", c): equipe.submit(_carnet, c) for c in self.cryptos}
        if t >= self.prochain_devis:
            self.prochain_devis = t + max(self.pas, DEVIS_S) - .5
            travaux.update({("devis", j): equipe.submit(_devis, *e) for j, e in self.echanges.items()})
        lu = {"carnets": {}, "devis": {}, **{b: dict.fromkeys(["etat", *paires]) for b, paires in self.comptant.items()}}
        self.en_vol = [x for x in self.en_vol if not x.done()] + [equipe_comptant.submit(self._lire_comptant, b, lu[b], c) for b in COMPTANT for c in lu[b]]
        if t >= self.prochaines_autres:
            self.prochaines_autres, lu["autres"] = t + max(self.pas, AUTRES_S) - .5, [None]
            self.en_vol.append(equipe_comptant.submit(self._lire_autres, lu["autres"]))
        for (quoi, nom), travail in travaux.items():
            self.attendus += 1
            try:
                lu[quoi][nom] = travail.result()
                self.obtenus += 1
            except Exception as e:
                lu[quoi][nom] = f"{type(e).__name__} {getattr(e, 'code', '')}".strip()
        self.lignes.append({**ligne, **lu})

    def _lire_comptant(self, bourse, ou, crypto):
        paires = self.comptant[bourse]
        ou[crypto] = COMPTANT[bourse].etat(list(paires.values()) or ["SOL-USD"]) if crypto == "etat" else COMPTANT[bourse].carnet(paires[crypto])

    def _lire_autres(self, ou):
        ou[0] = autres.lire([*self.cryptos, *(COMPTANT[b].AILLEURS.get(c, c) for b, paires in self.comptant.items() for c in list(paires))])

    def ecrire(self):
        wait(self.en_vol, timeout=DELAI)
        os.makedirs(DOSSIER, exist_ok=True)
        chemin = os.path.join(DOSSIER, self.nom + ".jsonl.gz")
        with gzip.open(chemin + ".tmp", "wt", encoding="utf-8") as f:
            f.writelines(json.dumps(x, separators=(",", ":")) + "\n" for x in self.lignes)
        os.replace(chemin + ".tmp", chemin)

    def recus(self):
        """{jeton: quantité reçue par le devis le plus proche de l'achat}"""
        r = {}
        for j in self.echanges:
            d = [(abs(x["t"] - self.signal - self.achat), x["devis"][j]["recu"]) for x in self.lignes if isinstance(x.get("devis", {}).get(j), dict)]
            if d:
                r[j] = min(d)[1]
        return r

    def suite(self, t):
        """Ce qu'il reste à enregistrer, pour le tour suivant. La revente est prévue par la partie qui contient l'achat."""
        return {"nom": self.nom + "_suite", "quand": 0, "fin": self.fin, "cryptos": self.cryptos, "echanges": self.echanges,
                "signal": self.signal if self.signal and t < self.signal + self.achat else None, "achat": self.achat, "comptant": self.comptant}


class Boite(threading.Thread):
    """`marche` : krach.Marche, tenu à jour chaque minute par le script. `prevenir` : réveille le fil."""

    def __init__(self, marche, etat=None, prevenir=print):
        super().__init__(daemon=True)
        e = etat or {}
        self.marche, self.prevenir = marche, prevenir
        self.sonne = {float(n): t for n, t in e.get("sonne", {}).items()}       # seuil -> instant du dernier enregistrement
        self.retours = e.get("retours", [])                                     # prises à faire 48 heures après
        self.essai = e.get("essai", 0) if e.get("version") == VERSION else 0    # dernière répétition
        self.comptant, self.comptant_lu = {b: m.Paires() for b, m in COMPTANT.items()}, 0
        self.equipe_comptant = ThreadPoolExecutor(72)                           # à part : lentes, ces lectures occuperaient toute l'équipe
        self.avant, self.prises, self.equipe = deque(maxlen=AVANT), [], ThreadPoolExecutor(12)
        self.a_publier, self.fini, self.panne, self.verrou = False, False, None, threading.Lock()

    def etat(self):
        return {"sonne": self.sonne, "retours": self.retours + [p.suite(time.time()) for p in list(self.prises) if p.pas == LENT_S], "essai": self.essai,
                "version": VERSION}

    def occupee(self):
        """Une prise rapide est en cours : le script attend sa fin avant de laisser la place au tour suivant. Une prise lente, elle, sera continuée."""
        return any(p.pas < LENT_S for p in list(self.prises))

    def run(self):
        while not self.fini:
            debut = time.time()
            try:
                with self.verrou:
                    if not self.fini:
                        self.passage(debut)
                self.panne = None
            except Exception as e:
                if type(e) is not self.panne:
                    print("Boîte noire en échec :", type(e).__name__, e, flush=True)
                self.panne = type(e)
            time.sleep(max(.5, PAS_S - (time.time() - debut)))

    def passage(self, t):
        if t - self.comptant_lu > 59:
            self.comptant_lu = t
            for paires in self.comptant.values():
                self.equipe_comptant.submit(paires.suivre)
        for r in [r for r in self.retours if r["quand"] <= t]:
            self.retours.remove(r)
            if "fin" not in r:
                self.prises.append(Prise(r["nom"], LENT_S if r["nom"] != "essai_48h" else PAS_S, t + r["duree"], r["cryptos"],
                                         {j: ({**JETONS, **TOUJOURS}[j], JLP, n) for j, n in r["recus"].items()}, comptant=r.get("comptant")))
            elif r["fin"] > t:
                self.prises.append(Prise(r["nom"], LENT_S, r["fin"], r["cryptos"], r["echanges"], r["signal"], r["achat"], r.get("comptant")))
        try:
            prix = collectes._json(HL, {"type": "allMids"}, DELAI)
            commun, ecarts = self.marche.baisse(prix)
            nom, brusque = time.strftime("%Y-%m-%d_%H%M", time.gmtime(t)), self.marche.brusque
            niveau = next((n for n, _ in krach.NIVEAUX if commun is not None and commun <= -n), 0)
            chute = next((n for n in krach.BRUSQUES if brusque and t - brusque[0] < 120 and brusque[1] <= -n), 0)
            if niveau and not any(t - quand < krach.PAUSE_S for n, quand in self.sonne.items() if n >= niveau):
                self.sonne[niveau] = t
                self._ouvrir(t, niveau, ecarts, Prise(nom, PAS_S, t + DUREE_S))
            if chute and not any(t - quand < krach.PAUSE_S for n, quand in self.sonne.items() if n in krach.BRUSQUES and n >= chute):
                self.sonne[chute] = t
                self._ouvrir(t, chute, ecarts, Prise(nom + "_brusque", LENT_S, t + DUREE_LENTE_S, brusque[2], achat=ACHAT_LENT_S))
            if t - self.essai > ESSAI_TOUS_LES_S and not self.prises and commun is not None:
                self.essai = t
                self._ouvrir(t, 0, ecarts, Prise("essai", PAS_S, t + 60))
            ligne = {"t": round(t, 1), "commun": commun and round(commun, 3), "prix": {c: prix[c] for c in ecarts}}
            self.avant.append(ligne)
        except Exception:
            if not self.prises:
                raise
            ligne = {"t": round(t, 1), "commun": None, "prix": {}}              # les carnets et les devis répondent peut-être encore
        for p in list(self.prises):
            if t >= p.prochaine:
                p.lire(t, ligne, self.equipe, self.equipe_comptant)
                if p.pas == LENT_S and p.attendus and len(p.lignes) % 10 == 0:      # si la machine est perdue, ce qui est écrit ne l'est pas
                    p.ecrire()
            if t >= p.fin:
                self._finir(p)

    def _ouvrir(self, t, niveau, ecarts, p):
        """Commence la prise `p`, ou prolonge celle du même genre déjà en cours quand la chute s'aggrave."""
        volume = {c: v for c, (_, v) in self.marche.reference.items()}
        pires, grosses = sorted(ecarts, key=ecarts.get), [c for c in sorted(volume, key=volume.get, reverse=True) if c not in krach.JAMAIS]
        choix = p.cryptos or [c for c in pires if volume.get(c, 0) > krach.VOLUME_LISTE][:krach.ACHETEES]        # ce que l'essai achèterait
        autres = [c for c in (grosses if p.cryptos else pires) if c not in choix][:CRYPTOS - len(choix)]
        en_cours = next((q for q in self.prises if q.signal and q.pas == p.pas and not q.nom.startswith("essai")), None)
        if en_cours and niveau:
            en_cours.fin, autres, p = p.fin, en_cours.cryptos, en_cours
        else:
            p.lignes = list(self.avant)
            self.prises.append(p)
        p.signal, p.cryptos = t, list(dict.fromkeys(choix + autres))[:CRYPTOS_MAX]
        p.lignes.append({"signal": niveau, "t": round(t, 1), "reference": {c: m for c, (m, _) in self.marche.reference.items()}, "volumes": volume})
        for b, paires in self.comptant.items():                                 # connues à la lecture suivante
            self.equipe_comptant.submit(lambda b=b, paires=paires: p.comptant[b].update(paires.plus_tombees(ecarts)))
        combien = _jlp_pour(MISE)
        p.echanges.update({j: (JLP, a, combien) for j, a in {**{c: JETONS[c] for c in [c for c in pires if c in JETONS][:JETONS_LUS]}, **TOUJOURS}.items()
                           if j not in p.echanges})
        print(f"Boîte noire : {f'signal à {niveau} %' if niveau else 'répétition'}, {len(p.cryptos)} carnets et {len(p.echanges)} devis suivis ({p.nom}).", flush=True)

    def _finir(self, p, t=None):
        """`t` : instant où le tour s'arrête et passe la main. Une prise lente est alors continuée par le tour suivant."""
        self.prises.remove(p)
        essai, coupee = p.nom.startswith("essai"), t is not None and p.pas == LENT_S and p.fin - t > LENT_S
        revente = p.signal and not (coupee and t < p.signal + p.achat)
        if coupee:
            self.retours.append(p.suite(t))
        if revente:
            self.retours.append({"nom": p.nom + "_48h", "quand": p.signal + (120 if essai else RETOUR_APRES_S), "duree": 15 if essai else DUREE_S,
                                 "cryptos": p.cryptos, "recus": p.recus(), "comptant": p.comptant})
        p.ecrire()
        self.a_publier = True
        print(f"Boîte noire : {p.nom} écrit, {p.obtenus} réponses sur {p.attendus}.", flush=True)
        if p.obtenus < .8 * p.attendus or not p.attendus and not coupee or revente and not self.retours[-1]["recus"]:
            self.prevenir(f"Boîte noire des effondrements (boite_noire.py) : {p.obtenus} réponses seulement sur {p.attendus} pour {p.nom}.")
        if essai:                                                               # en pleine chute, ces pannes sont ce qu'on veut savoir
            for b, m in COMPTANT.items():
                la_bas = [m.bonne(v) for x in p.lignes for v in x.get(b, {}).values()]
                if sum(la_bas) < .8 * len(la_bas) or len(p.comptant[b]) < kraken.ACHETEES:
                    self.prevenir(f"Boîte noire des effondrements ({b}.py) : {sum(la_bas)} réponses sur {len(la_bas)}, {len(p.comptant[b])} cryptos pour {p.nom}.")
            ailleurs = [x["autres"][0] for x in p.lignes if "autres" in x]
            if any(a is None or len(a["muettes"]) > 2 for a in ailleurs):
                self.prevenir(f"Boîte noire des effondrements (autres.py) : bourses muettes pour {p.nom} : {[a and a['muettes'] for a in ailleurs]}.")

    def fermer(self, t=None):
        """Fin du tour : écrit ce qui est déjà enregistré."""
        with self.verrou:
            self.fini = True
            for p in list(self.prises):
                self._finir(p, t or time.time())


if __name__ == "__main__":                                 # répétition d'une minute ici même, puis son retour : python3 boite_noire.py
    DOSSIER = "/tmp/krach_essai"
    m, lus = krach.Marche(), krach.relever()
    for i in range(krach.PRESENTS_MIN):                    # sans attendre huit minutes : les prix du moment servent de médiane
        m.examiner(time.time() - 60 * (krach.PRESENTS_MIN - i), lus, {})
    b = Boite(m)
    b.start()
    while b.essai == 0 or b.prises or b.retours:
        time.sleep(1)
    b.fermer()
    for nom in sorted(os.listdir(DOSSIER)):
        with gzip.open(os.path.join(DOSSIER, nom), "rt") as f:
            lignes = [json.loads(x) for x in f]
        print(nom, os.path.getsize(os.path.join(DOSSIER, nom)), "octets,", len(lignes), "lignes")

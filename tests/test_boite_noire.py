"""Boîte noire des effondrements, sans Internet : un marché inventé tombe.   python3 tests/test_boite_noire.py"""
import contextlib
import gzip
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.error
from concurrent.futures import Future

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import boite_noire as B  # noqa: E402
import coinbase  # noqa: E402
import krach  # noqa: E402
import kraken  # noqa: E402

DEBUT = 1_797_861_600
SOLANA = list(B.JETONS)[:8]
CRYPTOS = SOLANA + [f"C{i}" for i in range(30)]
CHEZ_KRAKEN = ["SEULE", "XDG"] + CRYPTOS[:6] + CRYPTOS[8:]            # de la plus échangée à la moins ; SEULE n'existe pas chez Hyperliquid
CHEZ_COINBASE = ["SEULE"] + CRYPTOS[5:] + CRYPTOS[:5]


class Marche:
    """Hyperliquid et Jupiter inventés. `prix` : ce que montre la bourse ; `muets` : ce qui ne répond plus."""

    def __init__(self):
        self.prix, self.muets, self.demandes = dict.fromkeys(CRYPTOS, 100.), set(), 0
        self.la_bas, self.etat, self.erreurs = {}, "online", {}       # Kraken et Coinbase : prix qui s'écartent, état déclaré, {question: erreur}
        self.refus = {}                                               # Coinbase : {crypto: ce qui est refusé}

    def ailleurs(self, bourse):
        if bourse in self.muets:
            raise TimeoutError
        noms = {"kraken": lambda c: {"XDG": "DOGE"}.get(c, c), "okx": lambda c: "1000" + c if c == "C3" else c}.get(bourse, lambda c: c)
        return {noms(c): p * (1000 if noms(c).startswith("1000") else 1) for c, p in self.prix.items()}, 1

    def kraken(self, question):
        nom, _, reste = question.partition("?")
        if nom in self.erreurs:
            if isinstance(self.erreurs[nom], str):
                return {"error": [self.erreurs[nom]]}
            self.erreurs[nom]()
        paire = {"wsname": "", "aclass_base": "currency", "status": "online"}
        r = {"SystemStatus": lambda: {"status": self.etat, "timestamp": "…"},
             "AssetPairs": lambda: {**{c + "ZUSD": {**paire, "wsname": c + "/USD"} for c in CHEZ_KRAKEN + ["XBT", "USDC"]},
                                    "FERMEEZUSD": {**paire, "wsname": "FERMEE/USD", "status": "cancel_only"}, "JUPEUR": {**paire, "wsname": "JUP/EUR"}},
             "Ticker": lambda: {c + "ZUSD": {"c": [str(self.la_bas.get(c, self.prix.get(c, 100.))), "1"], "p": ["1", "1"], "v": ["1", str(9e6 - i * 1e5)]}
                                for i, c in enumerate(["FERMEE", "XBT", "USDC"] + CHEZ_KRAKEN)},
             "Depth": lambda: {reste.split("&")[0][5:]: {"asks": [["101", "2", 5]] * 25, "bids": [["99", "1", 5]] * 25}}}[nom]()
        return {"error": [], "result": r}

    def coinbase(self, question):
        nom, _, reste = question.partition("?")
        if nom in self.erreurs:
            self.erreurs[nom]()
        q = [x.split("=") for x in reste.split("&") if x]
        if nom == "stats":
            return {c + "-USD": {"stats_24hour": {"last": str(self.la_bas.get(c, self.prix.get(c, 100.))), "volume": str(9e4 - i * 1e3)}}
                    for i, c in enumerate(["EURC", "SANSUSDC"] + CHEZ_COINBASE)}
        if nom == "product_book":
            return {"pricebook": {"bids": [{"price": "99", "size": "1"}] * 25, "asks": [{"price": "101", "size": "2"}] * 25, "time": "2026-12-26T18:00:00.1Z"}}
        drapeaux = dict.fromkeys([*coinbase.INTERDITS, "post_only", "limit_only"], False)
        demandees = [v for n, v in q if n == "product_ids"]
        return {"products": [{"base_currency_id": c, "quote_currency_id": m, "product_id": f"{c}-{m}", "status": "online", "alias_to": [c + "-USDC"] * (c != "SANSUSDC"),
                              **drapeaux, **dict.fromkeys(self.refus.get(c, []), True)}
                             for c in ["EURC", "SANSUSDC"] + CHEZ_COINBASE for m in ("USD", "EUR") if not demandees or f"{c}-{m}" in demandees]}

    def lire(self, url, corps=None, timeout=10):
        if "api.kraken.com" in url:
            return self.kraken(url.rsplit("/", 1)[1])
        if "coinbase.com" in url:
            return self.coinbase(url.rsplit("/", 1)[1])
        self.demandes += 1
        quoi = corps["type"] if corps else "jupiter"
        if quoi in self.muets:
            raise urllib.error.HTTPError(url, 429, "trop", {}, None)
        if quoi == "allMids":
            return {**{c: str(p) for c, p in self.prix.items()}, "@1": "5"}
        if quoi == "l2Book":
            p = self.prix[corps["coin"]]
            return {"time": 1, "levels": [[{"px": str(p - i), "sz": "1", "n": 1} for i in range(1, 21)], [{"px": str(p + i), "sz": "1", "n": 1} for i in range(1, 21)]]}
        if "price/v3" in url:
            return {B.JLP: {"usdPrice": 4.}}
        q = dict(x.split("=") for x in url.split("?")[1].split("&"))
        return {"outAmount": str(int(q["amount"]) * 2 if q["inputMint"] == B.JLP else int(q["amount"]) // 2), "priceImpactPct": "0", "contextSlot": 7}


class Aussitot:
    """Une équipe qui répond avant de rendre la main : les essais ne dépendent pas de l'ordre des fils."""

    def submit(self, f, *a):
        r = Future()
        try:
            r.set_result(f(*a))
        except Exception as e:
            r.set_exception(e)
        return r


class Invente(unittest.TestCase):
    BRUSQUES = krach.BRUSQUES

    def setUp(self):
        self.m, self.d, self.t, self.reveils = Marche(), tempfile.TemporaryDirectory(), DEBUT, []
        self.avant = B.collectes._json, B.DOSSIER
        B.collectes._json, B.DOSSIER, self.brusques, krach.BRUSQUES = self.m.lire, self.d.name, krach.BRUSQUES, self.BRUSQUES
        lecteurs = {b: lambda b=b: self.m.ailleurs(b) for b in B.autres.LECTEURS}
        remplace = unittest.mock.patch.dict(B.autres.LECTEURS, lecteurs)
        remplace.start()
        self.addCleanup(remplace.stop)
        self.marche = krach.Marche()
        self.alertes = []
        self.boite({"essai": DEBUT, "version": B.VERSION})

    def boite(self, etat):
        self.b = B.Boite(self.marche, json.loads(json.dumps(etat)), self.reveils.append)
        self.b.equipe_comptant = Aussitot()

    def tearDown(self):
        (B.collectes._json, B.DOSSIER), krach.BRUSQUES = self.avant, self.brusques
        self.b.equipe.shutdown()
        self.d.cleanup()

    def avancer(self, secondes, chaque=lambda t: None):
        """Toutes les 5 secondes la boîte, toutes les minutes le script (sauf si Hyperliquid se tait)."""
        with contextlib.redirect_stdout(io.StringIO()):
            for _ in range(0, secondes, 5):
                chaque(self.t)
                if self.t % 60 == 0:
                    self.alertes += self.marche.examiner(self.t, {c: (p, 5e6 if i % 3 == 0 else 5e5) for i, (c, p) in enumerate(self.m.prix.items())}, {})
                try:
                    self.b.passage(self.t)
                except urllib.error.HTTPError:
                    pass
                self.t += 5

    def tomber(self, part):
        """Les premières cryptos de la liste tombent un peu plus que les autres."""
        for i, c in enumerate(CRYPTOS):
            self.m.prix[c] = 100 * (1 - part - .001 * (len(CRYPTOS) - i))

    def lire(self, nom):
        with gzip.open(os.path.join(self.d.name, nom), "rt") as f:
            return [json.loads(x) for x in f]

    def relais(self):
        """Le script passe la main : le tour suivant repart de la mémoire écrite."""
        with contextlib.redirect_stdout(io.StringIO()):
            self.b.fermer(self.t)
        self.boite(self.b.etat())


class Effondrement(Invente):
    BRUSQUES = (99, 99)                 # les chutes inventées ici prennent moins d'une minute : le second signal a ses propres essais, plus bas

    def test_effondrement_en_deux_temps_et_retour(self):
        self.avancer(1200)
        self.assertEqual((os.listdir(self.d.name), self.b.occupee(), len(self.b.avant)), ([], False, 60))
        calme = self.m.demandes
        self.assertEqual(calme, 240)                                         # un seul appel par lecture quand tout va bien
        self.tomber(.05)
        self.avancer(25)
        self.assertTrue(self.b.occupee())
        premier = self.t - 25
        self.avancer(155)
        self.tomber(.10)
        second = self.t
        self.avancer(605)
        self.assertFalse(self.b.occupee())
        self.assertTrue(self.b.a_publier)
        nom, = os.listdir(self.d.name)
        lignes = self.lire(nom)
        signaux = [x for x in lignes if "signal" in x]
        self.assertEqual([(x["signal"], x["t"]) for x in signaux], [(6, premier), (8, second)])
        self.assertEqual(set(signaux[0]["reference"].values()), {100})
        prises = [x for x in lignes if "carnets" in x]
        self.assertEqual([x["t"] for x in prises], list(range(premier, second + 605, 5)))
        self.assertEqual(len([x for x in lignes if "prix" in x and "carnets" not in x]), 60)                          # les cinq minutes d'avant
        self.assertEqual(len(prises[0]["prix"]), len(CRYPTOS))
        self.assertTrue(-7 < prises[0]["commun"] < -6 and -12 < prises[36]["commun"] < -11)
        carnets = prises[0]["carnets"]
        self.assertEqual(len(carnets), 20)
        self.assertTrue({c for i, c in enumerate(CRYPTOS) if i % 3 == 0 and i < 28} <= set(carnets))                   # les dix que l'essai achèterait
        self.assertEqual([len(x) for x in carnets["JUP"][1:]], [20, 20])
        self.assertEqual(carnets["JUP"][2][0], [str(self.m.prix["JUP"] * 0 + 100 * (1 - .05 - .038) + 1), "1"])
        devis = [x for x in prises if x["devis"]]
        self.assertEqual([x["t"] for x in devis[:3]], [premier, premier + 10, premier + 20])
        self.assertEqual(set(devis[0]["devis"]), set(SOLANA[:5]) | {"SOL", "USDC"})
        self.assertEqual(devis[0]["devis"]["JUP"], {"donne": 250 * 10 ** 6, "recu": 500 * 10 ** 6, "impact": "0", "bloc": 7})   # 1 000 $ de JLP à 4 $
        memoire = self.b.etat()                                              # deux jours après, sur une autre machine
        self.boite(memoire)
        self.assertEqual(memoire["retours"][0]["quand"], second + 48 * 3600)
        self.t = second + 48 * 3600 - 10
        self.t -= self.t % 60
        self.avancer(900)
        retour = self.lire(nom.replace(".jsonl", "_48h.jsonl"))
        self.assertEqual(len(retour), 11)
        self.assertEqual({round(b["t"] - a["t"]) for a, b in zip(retour, retour[1:])}, {60})
        self.assertEqual(set(retour[0]["carnets"]), set(prises[-1]["carnets"]))
        self.assertEqual(retour[0]["devis"]["JUP"]["donne"], 500 * 10 ** 6)
        self.assertEqual((self.b.retours, self.b.prises, self.reveils), ([], [], []))

    def test_une_fois_par_48_heures(self):
        self.avancer(900)
        self.tomber(.10)
        self.avancer(700)
        self.m.prix = dict.fromkeys(CRYPTOS, 100.)
        self.avancer(1200)
        self.tomber(.10)
        self.avancer(700)
        self.assertEqual(len(os.listdir(self.d.name)), 1)

    def test_repetition_chaque_semaine(self):
        self.b.essai = 0
        self.avancer(7 * 60)
        self.assertEqual(self.b.essai, 0)                                    # pas encore de médiane
        self.avancer(6 * 60)
        self.assertEqual(sorted(os.listdir(self.d.name)), ["essai.jsonl.gz", "essai_48h.jsonl.gz"])
        self.assertEqual(self.reveils, [])
        self.avancer(3600)
        self.assertEqual(self.b.essai // 60, (DEBUT + 7 * 60) // 60)
        for muet in ("jupiter", "l2Book"):                                   # la semaine suivante, une source ne répond plus : le fil est prévenu
            self.b.essai, self.b.avant, self.m.muets = 0, B.deque(maxlen=60), {muet}
            self.avancer(6 * 60)
            self.assertTrue(self.reveils and "réponses seulement" in self.reveils[0], muet)
            self.reveils.clear()

    def test_un_effondrement_pendant_la_repetition(self):
        self.avancer(900)
        self.b.essai = 0
        self.avancer(20)
        self.assertEqual([p.nom for p in self.b.prises], ["essai"])
        self.tomber(.10)
        self.avancer(900)
        noms = os.listdir(self.d.name)
        self.assertEqual(len(noms), 3)
        lignes = self.lire(min(noms))
        self.assertEqual([x["signal"] for x in lignes if "signal" in x], [8])

    def test_pannes_pendant_l_effondrement(self):
        self.avancer(900)
        self.tomber(.10)

        def panne(t):
            self.m.muets = {"allMids"} if (t - debut) % 60 < 20 else {"l2Book"} if (t - debut) % 60 < 25 else set()
            if t == debut:
                self.m.muets = set()
        debut = self.t
        self.avancer(605, panne)
        nom, = os.listdir(self.d.name)
        prises = [x for x in self.lire(nom) if "carnets" in x]
        self.assertEqual(len(prises), 121)                                   # sans les prix, les carnets et les devis sont lus quand même
        muettes = [x for x in prises if "HTTPError 429" in x["carnets"].values()]
        self.assertTrue(muettes and all(isinstance(x["devis"].get("SOL", {}), dict) for x in prises))

    def test_fin_du_tour_au_milieu(self):
        self.avancer(900)
        self.tomber(.10)
        self.avancer(120)
        with contextlib.redirect_stdout(io.StringIO()):
            self.b.fermer()
        nom, = os.listdir(self.d.name)
        self.assertEqual(len([x for x in self.lire(nom) if "carnets" in x]), 24)
        self.assertEqual(self.b.etat()["retours"][0]["recus"]["SOL"], 500 * 10 ** 6)


class ChuteBrusque(Invente):
    def baisser(self, part):
        for c in CRYPTOS:
            self.m.prix[c] *= 1 - part

    def genres(self):
        return [a.genre for a in self.alertes]

    def test_signal_enregistrement_et_revente(self):
        self.avancer(900)
        self.m.prix["C4"] = 90                                               # déjà tombée depuis quelques minutes : la première du panier
        self.avancer(120)
        self.baisser(.03)
        signal = self.t
        self.avancer(4500)
        a, = self.alertes
        self.assertEqual((a.genre, a.telephone, a.urgence), ("brusque", False, False))
        self.assertIn("Tout le marché a perdu 3,0 % en une minute (la moitié des 38 cryptos suivies", a.texte)
        self.assertIn("en 15 minutes : C4 −12,7 %, C1 −3,0 %, ", a.texte)
        self.assertEqual(a.texte.count("%, ") + 1, 10)
        nom, = os.listdir(self.d.name)
        self.assertTrue(nom.endswith("_brusque.jsonl.gz"))
        lues = [x for x in self.lire(nom) if "carnets" in x]
        self.assertEqual((lues[0]["t"], len(lues)), (signal, 71))            # une par minute pendant 70 minutes
        self.assertEqual({y["t"] - x["t"] for x, y in zip(lues, lues[1:])}, {60})
        self.assertEqual(len(lues[0]["carnets"]), 20)
        self.assertTrue({c for i, c in enumerate(CRYPTOS) if i % 3 == 0} <= set(lues[0]["carnets"]))                   # le panier et les plus échangées
        self.assertEqual(set(lues[0]["devis"]), set(SOLANA[:5]) | {"SOL", "USDC"})
        retour, = self.b.retours
        self.assertEqual((retour["quand"], retour["recus"]["SOL"]), (signal + 48 * 3600, 500 * 10 ** 6))
        self.assertEqual(self.reveils, [])

    def test_une_fois_par_48_heures_et_jamais_sans_la_minute_d_avant(self):
        self.avancer(900)
        self.baisser(.03)
        self.avancer(4500)
        self.baisser(.03)
        self.avancer(900)
        self.assertEqual((self.genres(), len(os.listdir(self.d.name))), (["brusque"], 1))
        self.marche.sonne, self.b.sonne = {}, {}
        self.t += 120                                                        # deux minutes pas relevées : la chute a pu être lente
        self.baisser(.03)
        self.avancer(300)
        self.assertEqual((self.genres(), self.b.prises), (["brusque"], []))

    def test_petite_chute_enregistree_sans_alerte_puis_plus_forte(self):
        self.avancer(900)
        self.baisser(.016)
        self.avancer(600)
        self.assertEqual((self.alertes, len(self.b.prises)), ([], 1))
        self.baisser(.025)
        signal = self.t
        self.avancer(4300)
        self.assertEqual(self.genres(), ["brusque"])
        lignes = self.lire(*os.listdir(self.d.name))
        self.assertEqual([x["signal"] for x in lignes if "signal" in x], [1.5, 2])
        self.assertEqual(lignes[-1]["t"], signal + 70 * 60)

    def test_le_tour_suivant_continue(self):
        for coupures, reventes in (((300, 1800), 1), ((1500,), 1)):          # avant l'achat, puis après
            self.avancer(900)
            self.marche.sonne, self.b.sonne = {}, {}
            self.baisser(.03)
            signal, faites = self.t, 0
            for s in coupures:
                self.avancer(s - faites)
                faites = s
                self.assertFalse(self.b.occupee())
                self.relais()
            self.avancer(4500 - faites)
            noms = sorted(os.listdir(self.d.name), key=len)
            self.assertEqual([n.count("_suite") for n in noms], list(range(len(coupures) + 1)))
            lues = [x["t"] for n in noms for x in self.lire(n) if "carnets" in x]
            self.assertEqual((lues[0], lues[-1]), (signal, signal + 4200))
            self.assertEqual(len(set(t // 60 for t in lues)), 71)
            self.assertEqual([(r["quand"], r["recus"]["SOL"]) for r in self.b.retours], [(signal + 48 * 3600, 500 * 10 ** 6)] * reventes)
            for n in noms:
                os.remove(os.path.join(self.d.name, n))
            self.b.retours = []

    def test_machine_perdue_au_milieu(self):
        self.avancer(900)
        self.baisser(.03)
        signal = self.t
        self.avancer(700)
        horloge, B.time.time = B.time.time, lambda: self.t
        try:
            memoire = json.loads(json.dumps(self.b.etat()))                  # enregistrée à l'heure pile, avant la perte
        finally:
            B.time.time = horloge
        self.assertEqual(len([x for n in os.listdir(self.d.name) for x in self.lire(n) if "carnets" in x]), 9)
        self.boite(memoire)
        self.avancer(4000)
        lignes = self.lire(max(os.listdir(self.d.name), key=len))
        self.assertEqual((lignes[0]["t"], lignes[-1]["t"]), (signal + 700, signal + 4180))

    def test_effondrement_et_chute_brusque_ensemble(self):
        self.avancer(900)
        self.baisser(.10)
        self.avancer(4500)
        self.assertEqual(self.genres(), ["krach", "brusque"])
        noms = sorted(os.listdir(self.d.name), key=len)
        self.assertEqual([n[15:] for n in noms], [".jsonl.gz", "_brusque.jsonl.gz"])
        self.assertEqual([len([x for x in self.lire(n) if "carnets" in x]) for n in noms], [121, 71])
        self.assertEqual(sorted(r["nom"][15:] for r in self.b.retours), ["_48h", "_brusque_48h"])


class AuComptant(Invente):
    BRUSQUES = (99, 99)

    def prises(self, nom=None):
        return [x for x in self.lire(nom or min(os.listdir(self.d.name), key=len)) if "carnets" in x]

    def test_les_dix_plus_tombees_puis_la_revente(self):
        self.avancer(1200)
        self.m.la_bas = {"SEULE": 50., "C29": 60., "FERMEE": 9., "XBT": 9.}                           # C29 n'est pas parmi les trente plus échangées
        self.tomber(.10)
        signal = self.t
        self.avancer(605)
        lues = self.prises()
        self.assertEqual({len(x["kraken"]) for x in lues}, {11})
        self.assertEqual(set(lues[0]["kraken"]), {"etat", "SEULE", *CHEZ_KRAKEN[2:11]})
        self.assertEqual(lues[0]["kraken"]["etat"][2], "online")
        self.assertEqual({len(x["coinbase"]) for x in lues}, {11})
        self.assertEqual((set(lues[0]["coinbase"]), lues[0]["coinbase"]["etat"][2]), ({"etat", "SEULE", *CRYPTOS[5:14]}, {}))
        for demande, ms, acheteurs, vendeurs, *heure in (lues[-1]["kraken"]["JUP"], lues[-1]["coinbase"]["C0"]):
            self.assertEqual((len(acheteurs), acheteurs[0], vendeurs[0]), (25, ["99", "1"], ["101", "2"]))
            self.assertTrue(abs(demande - time.time()) < 60 and 0 <= ms < 1000)
        self.assertEqual(heure, ["2026-12-26T18:00:00.1Z"])
        bourses = [x for x in lues if "autres" in x]
        self.assertEqual([x["t"] - signal for x in bourses], list(range(0, 605, 15)))
        a, = bourses[-1]["autres"]
        self.assertEqual((a["muettes"], set(a["prix"])), ([], {B.autres.unite(c)[0] for c in {*lues[0]["carnets"], *lues[0]["kraken"], *lues[0]["coinbase"]} - {"etat"}}))
        self.assertEqual((len(set(a["prix"]["C3"].values())), len(a["prix"]["C3"]), a["prix"]["SEULE"]), (1, 8, {}))
        self.boite(self.b.etat())
        self.t = signal + 48 * 3600
        self.avancer(900)
        retour = self.prises(max(os.listdir(self.d.name), key=len))
        self.assertEqual((len(retour), *(set(retour[0][b]) for b in B.COMPTANT)), (11, *(set(lues[0][b]) for b in B.COMPTANT)))

    def test_chute_brusque_et_relais(self):
        krach.BRUSQUES = self.brusques
        self.avancer(900)
        for c in CRYPTOS:
            self.m.prix[c] *= .97
        self.avancer(1200)
        self.relais()
        self.avancer(3300)
        premier, suite = sorted(os.listdir(self.d.name), key=len)
        a, b = self.prises(premier), self.prises(suite)
        self.assertEqual(len({x["t"] // 60 for x in a + b}), 71)
        for bourse in B.COMPTANT:
            self.assertEqual({tuple(x[bourse]) for x in a}, {tuple(x[bourse]) for x in b})
            self.assertEqual(len(b[0][bourse]), 11)

    def test_panne_de_kraken_pendant_la_chute(self):
        self.avancer(900)
        self.m.erreurs = dict.fromkeys(["Ticker", "Depth"], "EService:Unavailable")
        self.m.etat = "maintenance"
        self.tomber(.10)
        self.avancer(605)
        lues = self.prises()
        self.assertEqual(len(lues), 121)
        self.assertEqual({len(x["kraken"]) for x in lues}, {11})             # choisies d'après Hyperliquid
        self.assertEqual(set(lues[0]["kraken"]) - {"etat"}, set(CHEZ_KRAKEN[2:12]))
        k = self.b.comptant["kraken"]
        k.noms = dict.fromkeys(k.noms, "") | {"PEPE": ""}
        k.releves[0]["PEPE"] = 1, 9e9
        self.assertEqual(list(k.plus_tombees({"DOGE": -.5, "kPEPE": -.4, "C3": -.3}))[:3], ["XDG", "PEPE", "C3"])      # d'autres noms chez Hyperliquid
        self.assertEqual((lues[5]["kraken"]["etat"][2:], lues[5]["kraken"]["JUP"][2:]), (["maintenance"], ["EService:Unavailable"]))
        self.assertTrue(all(isinstance(c, list) for x in lues for c in x["carnets"].values()))
        self.assertEqual(self.reveils, [])                                   # en pleine chute, c'est ce qu'on veut savoir : personne n'est réveillé

        def coupe():
            raise urllib.error.HTTPError("", 520, "Web server is returning an unknown error", {}, None)
        self.m.erreurs = {"SystemStatus": coupe}
        self.assertEqual(kraken.etat()[2:], ["HTTP Error 520: Web server is returning an unknown error"])

    def test_coinbase_ferme_puis_bride_ses_paires(self):
        self.m.refus = dict.fromkeys(CHEZ_COINBASE, ["cancel_only"])
        self.avancer(900)
        paires = self.b.comptant["coinbase"]
        self.assertEqual(paires.noms, {})                                    # rien à acheter : la liste est redemandée chaque minute
        self.m.refus = {"C0": ["limit_only"], "C2": ["trading_disabled"]}
        self.avancer(300)
        self.assertEqual(set(paires.noms), set(CHEZ_COINBASE) - {"C2"})      # ni la monnaie, ni la paire sans USDC, ni celle qui est fermée
        self.tomber(.10)
        self.avancer(30)
        self.m.refus["C1"] = ["cancel_only", "limit_only"]
        self.m.erreurs = {"product_book": lambda: self.fail("trop lent")}
        self.avancer(575)
        lues = self.prises()
        self.assertEqual([x["coinbase"]["etat"][2] for x in (lues[0], lues[-1])],
                         [{"C0-USD": ["limit_only"]}, {"C0-USD": ["limit_only"], "C1-USD": ["cancel_only", "limit_only"]}])
        self.assertEqual([coinbase.bonne(x["coinbase"][c]) for x in (lues[0], lues[-1]) for c in ("etat", "C0")], [True, True, True, False])
        self.assertEqual(lues[-1]["coinbase"]["C0"][2:], ["trop lent"])
        self.assertEqual(coinbase.etat(["C0-USD", "PARTIE-USD"])[2], {"C0-USD": ["limit_only"], "PARTIE-USD": ["absente"]})
        self.assertEqual(paires.chez_hyperliquid["TON"], "GRAM")

    def test_kraken_trop_lent_ne_retarde_personne(self):
        self.avancer(900)
        libre = threading.Event()
        self.m.erreurs = {"Depth": lambda: libre.wait(20) and {}["fin"]}
        self.b.equipe_comptant = B.ThreadPoolExecutor(36)
        self.tomber(.10)
        debut = time.time()
        self.avancer(40)
        p, = self.b.prises
        self.assertTrue(time.time() - debut < 2 and len([x for x in p.lignes if "carnets" in x]) == 8)
        self.assertIsNone(p.lignes[-1]["kraken"].get("JUP"))
        libre.set()
        B.wait(p.en_vol, timeout=5)
        self.assertTrue(p.lignes[-1]["kraken"]["JUP"][2])                    # arrivée plus tard, la réponse est rangée à sa place

    def test_repetition_a_chaque_version_et_kraken_muet(self):
        self.boite({"essai": DEBUT, "version": B.VERSION - 1})
        self.avancer(13 * 60)
        self.assertEqual(sorted(os.listdir(self.d.name)), ["essai.jsonl.gz", "essai_48h.jsonl.gz"])
        self.assertEqual((self.reveils, self.b.etat()["version"]), ([], B.VERSION))
        self.b.essai, self.m.erreurs = 0, {"Depth": "EGeneral:Too many requests"}
        self.avancer(6 * 60)
        self.assertTrue(self.reveils and all("kraken.py" in r for r in self.reveils))
        self.b.essai, self.m.erreurs = 0, {"product_book": lambda: {}["pricebook"]}
        self.reveils.clear()
        self.avancer(6 * 60)
        self.assertTrue(self.reveils and all("coinbase.py" in r for r in self.reveils))
        self.b.essai, self.m.erreurs, self.m.muets = 0, {}, {"gate", "mexc", "okx"}
        self.reveils.clear()
        self.avancer(6 * 60)
        self.assertTrue(self.reveils and all("autres.py" in r and "gate" in r for r in self.reveils))


if __name__ == "__main__":
    unittest.main()

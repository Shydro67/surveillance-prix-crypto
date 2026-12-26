"""Pannes provoquées, sans Internet : aucune ne doit faire perdre une alerte.   python3 tests/test_pannes.py"""
import contextlib
import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import alertes  # noqa: E402
import surveiller as S  # noqa: E402

DEBUT = 1_797_861_600                                   # 21/12/2026 14 h UTC : en journée à Paris
BASE = {"BTC": 50000., "ETH": 1500., "SOL": 60., "BNB": 450., "XRP": .8, "HYPE": 60., "JUP": .2, "USDC": 1., "USDT": 1.}
LONGS = {"BTC": "XXBTZUSD", "ETH": "XETHZUSD", "XRP": "XXRPZUSD", "USDT": "USDTZUSD"}
CG = {v: k for k, v in S.COINGECKO.items()}


class Monde:
    """Internet inventé : chaque source a ses prix, ou se tait. `t` avance d'une minute à chaque tour."""

    def __init__(self):
        self.t, self.k, self.o, self.b = DEBUT, dict(BASE), dict(BASE), dict(BASE)
        self.jlp, self.cg, self.muets, self.recus, self.reveils = 3.3, {"JLP": 3.3}, set(), [], []
        self.h = {f"C{i}": 1. for i in range(30)}                      # contrats de Hyperliquid (krach.py)

    def bouger(self, facteur, *places):
        for p in places:
            d = getattr(self, p)
            for a in d:
                if a not in alertes.STABLES:
                    d[a] = BASE[a] * facteur

    def lire(self, url, timeout=15):
        source = next(n for n, m in (("kraken", "kraken.com"), ("okx", "okx.com"), ("binance", "binance.vision"),
                                     ("jupiter", "jup.ag"), ("coingecko", "coingecko")) if m in url)
        if source in self.muets:
            raise urllib.error.URLError("muet")
        if "OHLC" in url:
            return {"result": {}}
        if source == "kraken":
            return {"result": {LONGS.get(a, a + "USD"): {"c": [str(p)], "b": [str(p * .9999)], "a": [str(p * 1.0001)]}
                               for a, p in self.k.items()}}
        if source == "okx":
            return {"data": [{"instId": S.OKX[a], "last": str(p)} for a, p in self.o.items()]}
        if source == "binance":
            return [{"symbol": a + "USDT", "price": str(p)} for a, p in self.b.items() if f"%22{a}USDT%22" in url]
        if source == "jupiter":
            return {S.JLP_MINT: {"usdPrice": self.jlp}}
        return {i: {"usd": self.cg.get(CG[i], BASE.get(CG[i], 1))} for i in url.split("ids=")[1].split("&")[0].split(",")}

    def result(self, timeout=None):
        """La lecture de Hyperliquid demandée au début du tour."""
        if "hyperliquid" in self.muets:
            raise TimeoutError
        return {c: (p, 5e6 if i < 20 else 5e5) for i, (c, p) in enumerate(self.h.items())}

    def telephone(self, message, priorite, titre=""):
        if "ntfy" in self.muets:
            raise urllib.error.HTTPError("https://ntfy.sh", 503, "en panne", {}, None)
        self.recus.append((priorite, message))


class Pannes(unittest.TestCase):
    def setUp(self):
        self.m, self.d = Monde(), tempfile.TemporaryDirectory()
        r = self.d.name
        self.avant = {n: getattr(S, n) for n in ("get_json", "poster", "reveiller", "F_PRIX", "F_ALERTES", "D_MINUTES", "D_OKX",
                                                 "F_RELAIS", "clotures_veille", "A_RENVOYER", "pousser")}
        S.get_json, S.poster, S.reveiller = self.m.lire, self.m.telephone, self.m.reveils.append
        S.F_PRIX, S.F_ALERTES, S.F_RELAIS = (os.path.join(r, n) for n in ("prix.csv", "alertes.csv", "relais.json"))
        S.D_MINUTES, S.D_OKX = os.path.join(r, "minutes"), os.path.join(r, "okx")
        S.clotures_veille, S.pousser = lambda: {}, lambda m: None
        S.A_RENVOYER, S.DERNIER_JLP, S.JLP_SANS_AVIS, S.DERNIER_SIGNAL_NTFY = [], None, 0, 0
        self.horloge, self.dormir = S.time.time, S.time.sleep
        S.time.time, S.time.sleep = lambda: self.m.t + 4, lambda s: None
        self.collectes, S.collectes.tout = S.collectes.tout, lambda h: ""
        self.demander, S.krach.demander = S.krach.demander, lambda: self.m
        self.rattraper, S.rattrapage.tout = S.rattrapage.tout, lambda *a, **k: None
        os.environ.update(NTFY_TOKEN="x", NTFY_TOPIC="y")
        self.vigie, self.arme = alertes.Vigie(), {}
        self.etat = {"echecs": 0, "aveugle": False, "heure": None, "jour": None, "clotures": {}, "signale_b": set()}

    def tearDown(self):
        S.time.time, S.time.sleep = self.horloge, self.dormir
        S.collectes.tout, S.rattrapage.tout, S.krach.demander = self.collectes, self.rattraper, self.demander
        for n, v in self.avant.items():
            setattr(S, n, v)
        os.environ.pop("NTFY_TOKEN"), os.environ.pop("NTFY_TOPIC")
        self.d.cleanup()

    def minutes(self, n, avant=None, paliers=()):
        for i in range(n):
            if avant:
                avant(i)
            with contextlib.redirect_stdout(io.StringIO()):
                S.tour(self.m.t, list(paliers), self.arme, self.vigie, self.etat)
            self.m.t += 60

    def sonneries(self):
        return [t for p, t in self.m.recus if p == "high"]

    # --- tout le marché tombe d'un coup (krach.py) ---------------------------------------------------------------------

    def effondrer(self, part, ailleurs=.03):
        """En une minute : chaque contrat de Hyperliquid perd `part`, un peu plus pour les premiers ; SOL perd `ailleurs` chez Kraken et OKX, le BTC rien."""
        self.m.h = {c: 1 - part - max(0, 5 - i) / 100 for i, c in enumerate(self.m.h)}
        self.m.k["SOL"] = self.m.o["SOL"] = self.m.b["SOL"] = BASE["SOL"] * (1 - ailleurs)

    def test_effondrement(self):
        """Le téléphone sonne dans la minute, même la nuit, une seule fois ; le BTC n'a pas bougé et les autres alertes se taisent."""
        for depart in (DEBUT, DEBUT + 12 * 3600):
            with self.subTest(depart):
                self.m.t, self.m.recus, self.m.h = depart, [], dict.fromkeys(self.m.h, 1.)
                self.vigie, self.etat["krach"] = alertes.Vigie(), S.krach.Marche()
                self.m.k["SOL"] = self.m.o["SOL"] = self.m.b["SOL"] = BASE["SOL"]
                self.minutes(20)
                self.assertEqual(self.m.recus, [])
                self.effondrer(.09)
                self.minutes(1)
                self.assertEqual(len(self.sonneries()), 1)
                texte = self.sonneries()[0]
                self.assertIn("Tout le marché tombe : −9,0 % en 15 minutes (la moitié des 30 cryptos", texte)
                self.assertIn("C0 −14 %, C1 −13 %, C2 −12 %, C3 −11 %, C4 −10 %, C5 −9 %", texte)
                self.assertNotIn("C20 ", texte)                          # trop peu échangé pour la liste
                self.minutes(120, lambda i: self.effondrer(.09 + .005 * i, .03) if i < 30 else None)
                self.assertEqual(sum("Tout le marché" in t for _, t in self.m.recus), 1)

    def test_effondrement_en_deux_temps(self):
        self.minutes(20)
        self.effondrer(.065)
        self.minutes(1)
        self.assertEqual([p for p, _ in self.m.recus], ["low"])
        self.effondrer(.085)
        self.minutes(3)
        self.assertEqual([p for p, _ in self.m.recus], ["low", "high"])

    def test_effondrement_que_les_autres_places_ne_voient_pas(self):
        self.minutes(20)
        self.effondrer(.3, ailleurs=.01)
        self.minutes(2)
        self.assertEqual(self.m.recus, [])
        self.assertEqual(self.m.reveils, ["Nouvelle alerte : ecart_sources marché, brusque marché (voir donnees/alertes.csv)"])
        self.effondrer(.3, ailleurs=.05)                                 # les autres places suivent : ce n'était pas une erreur
        self.minutes(1)
        self.assertEqual(len(self.sonneries()), 1)

    def test_effondrement_juste_apres_un_changement_de_tour(self):
        self.minutes(20)
        S.sauver_relais(self.etat, {}, self.vigie, fin=True)
        self.etat = {"echecs": 0, "aveugle": False, "heure": None, "jour": None, "clotures": {}, "signale_b": set()}
        with contextlib.redirect_stdout(io.StringIO()):
            self.vigie = S.reprendre_relais(self.etat, {})
        self.effondrer(.09)
        self.minutes(1)
        self.assertEqual(len(self.sonneries()), 1)
        S.sauver_relais(self.etat, {}, self.vigie)                      # chaque heure : sans les prix, mais l'alerte ne resonnera pas
        self.assertEqual(S.lire_json(S.F_RELAIS)["krach"], {"sonne": {"8": self.m.t - 60, "2": self.m.t - 60}, "releves": []})

    def test_hyperliquid_muet(self):
        self.m.muets.add("hyperliquid")
        self.chute("k", "o", "b")
        self.assertEqual(len(self.sonneries()), 1)

    def test_effondrement_apres_une_panne_d_hyperliquid(self):
        """Muet cinq minutes : les dix minutes qui restent suffisent."""
        self.minutes(20)
        self.m.muets.add("hyperliquid")
        self.minutes(5)
        self.m.muets.clear()
        self.effondrer(.09)
        self.minutes(1)
        self.assertEqual(len(self.sonneries()), 1)

    # --- la chute ordinaire, puis chaque panne pendant la même chute -------------------------------------------------

    def chute(self, *places):
        """65 minutes calmes, puis -7 % en dix minutes sur les places données."""
        self.minutes(65)
        self.minutes(20, lambda i: self.m.bouger(1 - .007 * min(i + 1, 10), *places))

    def test_sans_panne(self):
        self.chute("k", "o", "b")
        self.assertEqual(len(self.sonneries()), 1)
        self.assertIn("BTC −", self.sonneries()[0])

    def test_kraken_fige_pendant_la_chute(self):
        self.chute("o", "b")
        self.assertEqual(len(self.sonneries()), 1)
        with open(S.F_ALERTES) as f:
            genres = {l["genre"] for l in csv.DictReader(f)}
        self.assertEqual(genres, {"volatilite", "ecart_sources"})        # et le désaccord est noté
        with open(os.path.join(S.D_MINUTES, "2026-12-21.csv")) as f:     # l'archive garde ce que Kraken a dit
            self.assertEqual(float(list(csv.DictReader(f))[-1]["BTC"]), 50000)

    def test_okx_fige_pendant_la_chute(self):
        self.chute("k", "b")
        self.assertEqual(len(self.sonneries()), 1)

    def test_kraken_seul_se_trompe(self):
        self.chute("k")
        self.assertEqual(self.sonneries(), [])

    def test_okx_seul_se_trompe(self):
        self.chute("o")
        self.assertEqual(self.sonneries(), [])

    def test_desaccord_et_binance_muet(self):
        self.m.muets.add("binance")
        self.chute("k")
        self.assertEqual(self.sonneries(), [])

    def test_kraken_muet_pendant_la_chute(self):
        self.m.muets.add("kraken")
        self.chute("o", "b")
        self.assertEqual(len(self.sonneries()), 1)

    def test_ecriture_impossible(self):
        S.D_MINUTES = S.F_PRIX                       # un fichier à la place du dossier : chaque écriture échoue
        open(S.F_PRIX, "w").close()
        self.etat["heure"] = "2026-12-21 14:00"
        self.chute("k", "o", "b")
        self.assertEqual(len(self.sonneries()), 1)

    # --- téléphone ---------------------------------------------------------------------------------------------------

    def test_ntfy_en_panne_pendant_la_chute(self):
        self.minutes(65)
        self.m.muets.add("ntfy")
        self.minutes(20, lambda i: self.m.bouger(1 - .007 * min(i + 1, 10), "k", "o", "b"))
        self.assertEqual(self.m.recus, [])
        self.assertEqual(sum("ntfy" in r for r in self.m.reveils), 1)
        self.m.muets.clear()
        self.minutes(5)
        self.assertEqual(len(self.m.recus), 1)                          # une fois, avec son, et l'heure prévue
        self.assertEqual(self.m.recus[0][0], "high")
        self.assertRegex(self.m.recus[0][1], r"En retard, ntfy était en panne\. Prévu à 16 h \d\d")
        self.assertIn("BTC −", self.m.recus[0][1])

    def test_message_en_attente_transmis_au_tour_suivant(self):
        self.m.muets.add("ntfy")
        palier = {"id": "P9", "actif": "XRP", "sens": "<=", "prix": .78, "texte": "texte privé"}
        self.arme["P9"] = True
        self.minutes(3)
        self.m.bouger(.97, "k", "o", "b")
        self.minutes(3, paliers=[palier])
        with contextlib.redirect_stdout(io.StringIO()):
            S.ntfy("message public", "default")
            S.sauver_relais(self.etat, self.arme, self.vigie)
        with open(S.F_RELAIS) as f:
            garde = f.read()
        self.assertNotIn("privé", garde)
        self.assertFalse(self.arme["P9"])
        S.A_RENVOYER, arme, etat = [], {"P9": True}, dict(self.etat)
        with contextlib.redirect_stdout(io.StringIO()):
            S.reprendre_relais(etat, arme)
        self.assertEqual([m["texte"] for m in S.A_RENVOYER], ["message public"])
        self.assertTrue(arme["P9"])                                     # le palier repartira au tour suivant

    def test_message_trop_vieux_abandonne(self):
        self.m.muets.add("ntfy")
        with contextlib.redirect_stdout(io.StringIO()):
            S.ntfy("vieux")
        self.m.t += S.RENVOI_MAX_S + 60
        self.m.muets.clear()
        self.minutes(1)
        self.assertEqual((self.m.recus, S.A_RENVOYER), ([], []))

    # --- sources ----------------------------------------------------------------------------------------------------

    def test_source_muette_une_heure(self):
        self.m.muets.add("okx")
        self.minutes(200)
        self.assertEqual(sum("OKX" in r for r in self.m.reveils), 1)
        self.m.muets.clear()
        self.minutes(2)
        self.m.muets.add("okx")
        self.minutes(61)
        self.assertEqual(sum("OKX" in r for r in self.m.reveils), 2)

    def test_une_paire_disparait_chez_kraken(self):
        del self.m.k["JUP"]
        self.minutes(61)
        self.assertEqual(sum("Kraken" in r for r in self.m.reveils), 1)

    def test_toutes_les_sources_muettes(self):
        self.minutes(3)
        self.m.muets.update(("kraken", "okx", "jupiter", "coingecko", "binance"))
        self.minutes(15)
        self.assertEqual(sum("aveugle" in t for _, t in self.m.recus), 1)
        self.m.muets.clear()
        self.minutes(2)
        self.assertIn("répondent de nouveau", self.m.recus[-1][1])

    def dernier_jlp(self):
        with open(os.path.join(S.D_MINUTES, "2026-12-21.csv")) as f:
            return [l["JLP"] for l in csv.DictReader(f)]

    def test_jlp_krach_et_coingecko_muet(self):
        self.minutes(3)
        self.m.jlp = 2.5
        self.m.muets.add("coingecko")
        self.minutes(6)
        self.assertEqual(self.dernier_jlp()[3:], ["", "", "", "", "2.5", "2.5"])

    def test_jlp_faux_prix_contredit(self):
        self.minutes(3)
        self.m.jlp = 2.5
        self.minutes(12)
        self.assertEqual(set(self.dernier_jlp()[3:]), {"3.3"})          # le prix de CoinGecko prend la place

    # --- boucle et enregistrement -----------------------------------------------------------------------------------

    def test_erreur_a_chaque_minute(self):
        S.relever, garde = lambda: 1 / 0, S.relever
        os.environ["DUREE_MAX_MIN"], S.DUREE_MAX_MIN, duree = "9", 9, S.DUREE_MAX_MIN

        class Arret:
            arret = False

            def is_set(self):
                return self.arret

            def set(self):
                self.arret = True

            def wait(_, s):
                self.m.t += 60
                return False
        S.ARRET, evenement = Arret(), S.ARRET
        compresser, S.collectes.compresser = S.collectes.compresser, lambda: None
        verifier, S.verifier_jeton_ntfy = S.verifier_jeton_ntfy, lambda: None
        signaux, S.signal.signal = S.signal.signal, lambda *a: None
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(S.main(), 0)
        finally:
            S.relever, S.ARRET, S.collectes.compresser, S.verifier_jeton_ntfy = garde, evenement, compresser, verifier
            S.signal.signal, S.DUREE_MAX_MIN = signaux, duree
        self.assertEqual(sum("échoue depuis 5 minutes" in t for _, t in self.m.recus), 1)
        self.assertEqual(sum("ZeroDivisionError" in r for r in self.m.reveils), 1)

    def test_git_bloque(self):
        """Une commande qui ne finit pas est coupée, et le verrou qu'elle laisse est retiré."""
        ici, lancer, duree = S.ICI, subprocess.run, S.GIT_MAX_S
        os.makedirs(os.path.join(self.d.name, ".git"))
        verrou = os.path.join(self.d.name, ".git", "index.lock")
        open(verrou, "w").close()
        S.ICI, S.GIT_MAX_S, S.EN_SERVICE, service = self.d.name, .2, True, S.EN_SERVICE
        S.subprocess.run = lambda cmd, **k: lancer(["sleep", "5"], **k)
        try:
            with contextlib.redirect_stdout(io.StringIO()) as sortie:
                self.avant["pousser"]("essai")
        finally:
            S.ICI, S.GIT_MAX_S, S.EN_SERVICE, S.subprocess.run = ici, duree, service, lancer
        self.assertIn("git en échec", sortie.getvalue())
        self.assertFalse(os.path.exists(verrou))

    def test_enregistrement_coupe_au_milieu(self):
        """De vrais dépôts : `git pull` coupé en plein rebase, puis l'enregistrement suivant part sans rien perdre."""
        r, lancer = self.d.name, subprocess.run

        def sh(*cmd, ici=r):
            lancer(["git", "-c", "user.name=a", "-c", "user.email=a@a", *cmd], cwd=ici, check=True, capture_output=True)
        depot, autre = os.path.join(r, "depot"), os.path.join(r, "autre")
        sh("init", "-q", "--bare", "-b", "main", "origine.git")
        for copie in (depot, autre):
            sh("clone", "-q", "origine.git", copie)
            sh("config", "user.name", "a", ici=copie), sh("config", "user.email", "a@a", ici=copie)

        def ecrire(copie, nom, texte):
            os.makedirs(os.path.join(copie, "donnees"), exist_ok=True)
            with open(os.path.join(copie, "donnees", nom), "a") as f:
                f.write(texte)
        ecrire(depot, "prix", "1\n"), sh("add", ".", ici=depot), sh("commit", "-qm", "1", ici=depot)
        sh("push", "-q", "-u", "origin", "HEAD:main", ici=depot), sh("pull", "-q", "origin", "main", ici=autre)
        ecrire(autre, "autre", "x\n"), sh("add", ".", ici=autre), sh("commit", "-qm", "x", ici=autre)
        sh("push", "-q", "origin", "HEAD:main", ici=autre)

        def coupe(cmd, **k):                     # le premier pull s'arrête juste avant de rejouer notre enregistrement
            if "pull" in cmd and not coupe.fait:
                coupe.fait = True
                lancer(["git", "fetch", "-q"], cwd=depot, check=True)
                lancer(["git", "rebase", "-q", "-i", "origin/main"], cwd=depot, capture_output=True,
                       env={**os.environ, "GIT_SEQUENCE_EDITOR": "sed -i 1ibreak"})
                raise subprocess.TimeoutExpired(cmd, 1)
            return lancer(cmd, **{**k, "capture_output": True})
        coupe.fait = False
        ici, S.ICI, service, S.EN_SERVICE, S.subprocess.run = S.ICI, depot, S.EN_SERVICE, True, coupe
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                ecrire(depot, "prix", "2\n"), self.avant["pousser"]("2")
                self.assertTrue(coupe.fait)
                ecrire(depot, "prix", "3\n"), self.avant["pousser"]("3")
        finally:
            S.ICI, S.EN_SERVICE, S.subprocess.run = ici, service, lancer
        sh("pull", "-q", "origin", "main", ici=autre)
        with open(os.path.join(autre, "donnees", "prix")) as f:
            self.assertEqual(f.read(), "1\n2\n3\n")

    def test_memoire_chaque_heure(self):
        self.minutes(65)
        with open(S.F_RELAIS) as f:
            self.assertGreater(json.load(f)["t"], DEBUT + 3500)


if __name__ == "__main__":
    unittest.main()

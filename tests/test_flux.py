"""Essais du relevé de flux : python3 tests/test_flux.py (aucun accès réseau)."""
import calendar
import gzip
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "flux"))
import collecter as c  # noqa: E402


class Flux(unittest.TestCase):
    def test_profondeur(self):
        achats = [("99.95", "1"), ("99.4", "2"), ("98.5", "1")]
        ventes = [("100.05", "1"), ("100.4", "3")]
        r = c.profondeur(achats, ventes)
        self.assertEqual((r["achat"], r["vente"]), (99.95, 100.05))
        self.assertEqual(r["d_achat"], [100, 100, 299, None])      # rien au-delà de 98,5 : 2 % inconnu
        self.assertEqual(r["d_vente"], [100, None, None, None])    # carnet reçu jusqu'à 0,4 % seulement

    def test_carnets_larges(self):
        """Chaque place a son unité : le même carnet (1 BTC à 99 400, 2 à 100 600) doit donner les mêmes dollars partout."""
        paires = lambda n=1.0, ecrire=str: ([[ecrire(99400), n]], [[ecrire(100600), 2 * n]])
        objets = lambda n=1.0, p="price", q="size": ([{p: "99400", q: n}], [{p: "100600", q: 2 * n}])
        cotes = lambda x: dict(zip(("bids", "asks"), x))
        reponses = {
            "gateio": cotes(objets(10000, "p", "s")), "futures.kraken": {"orderBook": cotes(paires(1.0, float))},
            "hyperliquid": {"levels": objets("1", "px", "sz")}, "deribit": {"result": {"bids": [[99400.0, 99400.0]], "asks": [[100600.0, 201200.0]]}},
            "kucoin": {"data": cotes(paires(1000))}, "dydx": cotes(objets("1")), "bitfinex": [[99400, 3, 1.0], [100600, 1, -2.0]],
            "bitget": {"data": cotes(paires("1"))}, "mexc": {"data": {"bids": [[99400, 10000, 1]], "asks": [[100600, 20000, 1]]}},
            "okx": {"data": [{"bids": [["99400", "100", "0", "1"]], "asks": [["100600", "200", "0", "1"]]}]},
            "coinbase": {"bids": [["99400", "1", 1]], "asks": [["100600", "2", 1]]}, "bitstamp": cotes(paires("1")), "binance": cotes(paires("1")),
        }
        lu = lambda url, *a, **k: next(r for cle, r in reponses.items() if cle in url)
        with mock.patch.object(c, "lire", lu):
            for p in c.PLACES_LARGES:
                x = c.carnet_large(p, "BTC")[0]
                self.assertEqual((x["g"], x["p"], x["achat"], x["vente"]), ("carnet_large", p, 99400, 100600))
                self.assertEqual((x["d_achat"], x["d_vente"]), ([None] * 4, [None] * 4), p)     # carnet trop court : jamais un total partiel
        x = c.profondeur([(99400, 1), (90000, 1)], [(100600, 2), (110000, 1)], c.LARGES)
        self.assertEqual((x["d_achat"], x["d_vente"]), ([99400] * 4, [201200] * 4))
        for place, valeur in (("gate_contrat", 1), ("deribit", 1), ("kucoin_contrat", 1), ("mexc_contrat", 1), ("okx_contrat", 1), ("bitfinex", 1)):
            with mock.patch.object(c, "lire", lu):
                achats, ventes = c.PLACES_LARGES[place]("BTC")
            self.assertAlmostEqual(float(achats[0][1]), valeur, msg=place)
            self.assertAlmostEqual(float(ventes[0][1]), 2 * valeur, msg=place)
        noms = lambda minute: [t[0] for t in c.taches(minute) if t[0].startswith("carnet_large")]
        self.assertEqual((len(noms(59)), len(noms(4)), noms(0), noms(3)), (26, 26, [], []))

    def test_carnet_juste_apres_l_heure(self):
        pres = {"bids": [["99400", "1"], ["98400", "1"]], "asks": [["100600", "2"], ["101600", "2"]]}                # montre jusqu'à 1,6 %
        loin = {"bids": [["99300", "9"], ["90000", "1"]], "asks": [["100700", "9"], ["110000", "1"]]}                  # tranches de 100 dollars
        with mock.patch.object(c, "lire", lambda url: loin if url.endswith("limit=100&interval=100") else pres):
            x = c.carnet_pile("gate_comptant")[0]
        self.assertEqual((x["g"], x["p"], x["achat"], x["vente"]), ("carnet_pile", "gate_comptant", 99400, 100600))
        self.assertEqual((x["d_achat"], x["d_vente"]), ([99400] + [893700] * 3, [201200] + [906300] * 3))               # 1 % au prix près, le reste par tranches
        plus = {"bids": [["99400", "3"], ["98400", "1"]], "asks": [["100600", "2"], ["101600", "2"]]}                # avec les ordres réservés aux particuliers
        with mock.patch.object(c, "lire", lambda url: loin if "interval=100" in url else plus if "/spot/rpi_order_book?" in url else pres):
            x = c.carnet_pile("gate_comptant_entier")[0]
        self.assertEqual((x["p"], x["d_achat"][0], x["d_vente"][0]), ("gate_comptant_entier", 298200, 201200))
        contrat = {"bids": [{"p": "99400", "s": 10000}], "asks": [{"p": "100600", "s": 10000}]}
        vus = []
        with mock.patch.object(c, "lire", lambda url: vus.append(url) or contrat):
            self.assertEqual([c.carnet_pile(p)[0]["p"] for p in ("gate_contrat", "gate_contrat_entier")], ["gate_contrat", "gate_contrat_entier"])
        self.assertEqual([u.split("usdt/")[1].split("?")[0] for u in vus], ["order_book", "rpi_order_book"])
        okx = {"data": [{"bids": [["99400", "100"], ["98800", "100"], ["98700", "9"]], "asks": [["100600", "200"], ["101200", "200"], ["101400", "9"]]}]}
        with mock.patch.object(c, "lire", lambda url: okx):
            x = c.carnet_pile("okx_contrat")[0]
        self.assertEqual((x["d_achat"], x["d_vente"]), ([99400, 99400, 198200, None], [201200, 201200, 403600, None]))
        self.assertEqual([t[0] for t in c.taches(0) if t[0].startswith("carnet")][:3], ["carnet_pile gate_contrat", "carnet_pile gate_comptant", "carnet_pile okx_contrat"])
        self.assertFalse([t for m in range(1, 60) for t in c.taches(m) if t[0].startswith("carnet_pile")])

    def test_liquidations_une_seule_fois(self):
        page = {"data": [{"details": [{"ts": "2", "posSide": "long", "bkPx": "10", "sz": "1"},
                                      {"ts": "1", "posSide": "short", "bkPx": "11", "sz": "2"}]}]}
        avant, c.lire = c.lire, lambda *a, **k: page
        try:
            c._vues.clear()
            self.assertEqual(c.liquidations("BTC")[0]["x"], [[1, "short", 11.0, 2.0], [2, "long", 10.0, 1.0]])
            self.assertEqual(c.liquidations("BTC"), [])
        finally:
            c.lire = avant

    def test_dvol_laisse_l_heure_en_cours(self):
        h = 1_798_099_200
        d = {"result": [[(h + 3600 * k) * 1000, 60 + k] for k in range(-4, 2)]}
        with mock.patch.object(c, "lire", lambda *a, **k: d), mock.patch.object(c.time, "time", lambda: h + 360):
            self.assertEqual(c.dvol("BTC")[0]["x"], [[h - 7200, 58], [h - 3600, 59], [h, 60]])

    def test_options(self):
        t = calendar.timegm((2027, 3, 16, 8, 0, 0))
        o = [dict(instrument_name=f"BTC-26MAR27-{k}-{s}", underlying_price=100000, mark_iv=iv, open_interest=1, volume=2)
             for k, s, iv in ((100000, "C", 50), (90000, "P", 60), (90000, "C", 99), (110000, "C", 55))]
        r = c.resume_options(o, t)[0]
        self.assertEqual((r["j"], r["iv"], r["oi"], r["vol"]), (10.0, {"0.9": 60, "1.0": 50, "1.1": 55}, [3.0, 1.0], [6.0, 2.0]))

    def test_choix_des_comptes(self):
        l = [{"ethAddress": str(i), "accountValue": v, "windowPerformances": [["month", {"pnl": p}]]}
             for i, (v, p) in enumerate([("3e5", "5"), ("3e5", "-7"), ("1e5", "99"), ("3e5", "1")])]
        self.assertEqual(c.choisir(l), {"perdants": ["1"], "gagnants": ["3", "0"]})

    def test_prix500_lighter(self):
        def carnet(url, *a, **k):
            if "orderBookDetails" in url:
                return {"order_book_details": [{"symbol": x, "market_id": i, "market_type": "perp", "status": "active"} for i, x in enumerate(("BTC", "1000PEPE"))]}
            if "market_id=0" in url:
                raise OSError("panne")
            o = lambda p, q: {"price": str(p), "remaining_base_amount": str(q)}
            return {"bids": [o(99, 5), o(98, 100)], "asks": [o(101, 1), o(102, 100)]}
        with mock.patch.object(c, "lire", carnet), mock.patch.dict(c._lighter, heure=0), mock.patch.dict(c._etales, suivis=["BTC", "kPEPE", "INCONNU"]):
            x = c.prix500_lighter()[0]["x"]                                # un carnet en panne ne fait pas perdre l'autre
            self.assertEqual(list(x), ["kPEPE"])
            self.assertEqual((x["kPEPE"][0], x["kPEPE"][1]), (100.0, 98.9899))
            self.assertAlmostEqual(x["kPEPE"][2], 500 / (1 + 399 / 102), 3)
        with mock.patch.dict(c._etales, suivis=[]):
            self.assertEqual(c.prix500_lighter(), [])
        beaucoup, lus = [f"C{i}" for i in range(80)], []                    # un compte lance des ordres partout à la fois : la bourse refuserait tout
        with mock.patch.dict(c._etales, suivis=beaucoup), mock.patch.object(c, "marche_lighter", lambda coin: coin), \
                mock.patch.object(c, "carnet500", lambda numero: lus.append(numero) or [1, 1, 1]):
            self.assertEqual(list(c.prix500_lighter()[0]["x"]), beaucoup[:c.CARNETS_LIGHTER])
            self.assertEqual(len(lus), c.CARNETS_LIGHTER)

    def test_cout_lighter(self):
        def carnet(url, *a, **k):
            if "orderBookDetails" in url:
                return {"order_book_details": [{"symbol": x, "market_id": i, "market_type": "perp", "status": "active"} for i, x in enumerate(("BTC", "NVDA", "SPY"))]}
            if "market_id=2" in url:
                raise OSError("panne")
            o = lambda p, q: {"price": str(p), "remaining_base_amount": str(q)}
            return {"bids": [o(99, 20), o(98, 1)], "asks": [o(101, 20), o(102, 100)]}
        with mock.patch.object(c, "lire", carnet), mock.patch.dict(c._lighter, heure=0):
            x = c.cout_lighter(("NVDA", "SPY", "INCONNUE"))[0]["x"]
            self.assertRaises(ValueError, c.cout_lighter, ("SPY",))
        self.assertEqual((list(x), x["NVDA"][:4]), (["NVDA"], [100.0, 99.0, 101.0, None]))                    # 10 000 $ : trop pour ce côté
        self.assertAlmostEqual(x["NVDA"][4], 10000 / (20 + 7980 / 102), 3)
        par_minute = [sum(len(t[2][0]) for t in c.taches(m) if t[1] is c.cout_lighter) for m in range(60)]
        self.assertEqual((sum(par_minute), max(par_minute)), (23, 4))
        self.assertLess(max(par_minute) + c.CARNETS_LIGHTER + 10, 60)                                          # la limite de Lighter, par minute

    def test_ordres_etales(self):
        def o(n, t, a=0, fin=None):
            return {"time": t * 1000, "hash": f"0x{n:012d}" + "0" * 52, "ended": fin,
                    "action": {"twap": {"a": a, "b": True, "s": "1.5", "m": 30, "r": False}}}
        vus, noms = {}, ["BTC", "HYPE"]
        neufs, finis = c.tri_etales([o(1, 1000), o(2, 9900, 1), o(3, 9950, 10107), o(4, 5000, 110003, "error")], noms, vus, 10000)
        self.assertEqual(neufs, [[9900000, "HYPE", 1, 1.5, 30, 0, "000000000002"],       # 1 : trop ancien au premier passage
                                 [9950000, "@107", 1, 1.5, 30, 0, "000000000003"]])
        self.assertEqual(finis, ["000000000004"])
        neufs, finis = c.tri_etales([o(1, 1000, fin="error"), o(2, 9900, 1), o(5, 8000)], noms, vus, 10060)
        self.assertEqual([n[-1] for n in neufs], ["000000000005"])                      # ensuite, tout numéro inconnu est une nouveauté
        self.assertEqual(finis, ["000000000001"])                                      # une seule fois
        self.assertEqual(set(vus), {"000000000001", "000000000002", "000000000005"})   # ceux qui ont quitté la liste sont oubliés
        attend, arret = o(6, 10050), o(7, 10055)
        attend["action"]["details"] = {"t": {"p": "0.1135", "a": False}, "s": "0.16"}   # part si le prix descend à 0,1135
        arret["action"]["details"] = {"t": None, "s": "0.16"}                           # déjà parti, avec un prix d'arrêt
        neufs, _ = c.tri_etales([attend, arret], noms, vus, 10070)
        self.assertEqual([n[7:] for n in neufs], [[[0.1135, -1]], []])

    def test_part_tenue(self):
        def l(n, statut, taille, fait, dollars, piece="HYPE", t=1):
            return {"twapId": n, "status": {"status": statut}, "state": {"coin": piece, "sz": str(taille), "executedSz": str(fait), "executedNtl": str(dollars), "timestamp": t}}
        h = [l(5, "activated", 100, 0, 0), l(4, "waitingForTrigger", 9, 0, 0), l(1, "finished", 10, 10, 200), l(1, "activated", 10, 0, 0),
             l(2, "terminated", 40, 10, 200), l(3, "error", 30, 0, 0), l(6, "error", 30, 0, 0, "inconnu"),
             l(7, "terminated", 90, 0, 0), l(7, "waitingForTrigger", 90, 0, 0)]                      # 7 : retiré avant d'être parti
        self.assertEqual(c.part_tenue(h, {"HYPE": "20"}), [0.25, 4])          # (200 + 200) / (200 + 800 + 600) ; prix inconnu : ignoré
        self.assertEqual(c.part_tenue(h[:2], {}), [None, 0])                  # pas encore de passé

    def test_parole(self):
        lus = []
        def faux(url, corps=None, delai=12):
            if corps["type"] == "allMids":
                return {"HYPE": "20"}
            lus.append(corps["user"])
            if corps["user"] == "0xpanne":
                raise OSError("coupé")
            return [{"twapId": 1, "status": {"status": "finished"}, "state": {"coin": "HYPE", "sz": "10", "executedSz": "5", "executedNtl": "100", "timestamp": 1}}]
        avant, c.lire = c.lire, faux
        try:
            c._parole.update(attente=[("a", "0x1"), ("b", "0x1"), ("c", "0xpanne")], lus={})
            self.assertEqual(c.parole(attendre=0), [{"g": "parole", "x": [["a", 0.5, 1], ["b", 0.5, 1]]}])
            self.assertEqual(lus, ["0x1", "0xpanne"])                         # un compte est lu une fois
            self.assertEqual(c._parole["attente"], [("c", "0xpanne")])        # une panne est reprise à la minute suivante
            c.lire = lambda *a, **k: 1 / 0
            self.assertRaises(ZeroDivisionError, c.parole, 0)
            self.assertEqual(c._parole["attente"], [("c", "0xpanne")])        # rien n'est perdu si les prix ne répondent pas
        finally:
            c.lire = avant
            c._parole.update(attente=[], lus={})

    def test_prix_obtenus(self):
        d = [{"universe": [{"name": n} for n in "ABCDE"]},
             [{"midPx": "10", "impactPxs": ["9.9", "10.2"], "dayNtlVlm": "2e6"}, {"midPx": None, "impactPxs": None, "dayNtlVlm": "9e9"},
              {"midPx": "1", "impactPxs": ["0.9", "1.1"], "dayNtlVlm": "5"}, {"midPx": "2", "impactPxs": ["1.9", "2.1"], "dayNtlVlm": "2e5"},
              {"midPx": "3", "impactPxs": ["2.9", "3.1"], "dayNtlVlm": "2e4"}]]
        gros, moyen, petit = {"A": [10.0, 9.9, 10.2]}, {"D": [2.0, 1.9, 2.1]}, {"E": [3.0, 2.9, 3.1]}
        avant, c.lire = c.lire, lambda *a, **k: d
        try:
            self.assertEqual(c.prix1m(), [{"g": "prix1m", "x": gros}, {"g": "prix1m_petits", "x": moyen}])
            self.assertEqual([l.get("v") for l in c.prix1m(True)], [{"A": 2000000, "C": 5, "D": 200000, "E": 20000}, None])
            self.assertEqual(c.prix1m(place="xyz"), [{"g": "prix1m_xyz", "x": {**gros, **moyen, **petit}}])
        finally:
            c.lire = avant

    def test_prix_obtenus_kraken(self):
        def lire(url, *a, **k):
            if url.endswith("tickers"):
                return {"tickers": [{"symbol": "PF_XBTUSD", "volumeQuote": 2e5}, {"symbol": "PF_ABCUSD", "volumeQuote": 9e4},
                                    {"symbol": "PF_DEFUSD", "volumeQuote": 2e5, "suspended": True}, {"symbol": "PI_XBTUSD", "volumeQuote": 9e9}]}
            return {"orderBook": {"bids": [[98.0, 100], [99.0, 10]], "asks": [[102.0, 10], [101.0, 40]]}}
        avant, c.lire = c.lire, lire
        try:
            # vente : 990 $ à 99 puis 4 010 $ à 98 ; achat : 4 040 $ à 101 puis 960 $ à 102
            self.assertEqual(c.prix_kraken(), [{"g": "prix_kraken", "x": {"BTC": [100.0, 98.1964, 101.19]}}])
        finally:
            c.lire = avant
        self.assertIsNone(c.prix_obtenu([[100.0, 1]], 5000))

    def test_prix_des_sigles_sur_trois_places(self):
        demandes = []
        def lire(url, corps=None, **k):
            demandes.append(url)
            if "binance" in url:
                return [{"symbol": "AAVEUSDT", "price": "100"}]
            return {"kPEPE": "0.02"} if corps else [{"currency_pair": "SAFE_USDT", "last": "0.05"}, {"currency_pair": "AAVE_USDT", "last": "9"},
                                                    {"currency_pair": "VIDE_USDT", "last": ""}, {"currency_pair": "SAFE_ETH", "last": "1"}]
        avant, c.lire = c.lire, lire
        try:
            self.assertEqual(c.prix_sigles({"AAVE"}), {"AAVE": 100.0})                             # une seule place suffit
            self.assertEqual(len(demandes), 1)
            self.assertEqual(c.prix_sigles({"AAVE", "SAFE"}), {"AAVE": 100.0, "PEPE": 0.02 / 1000, "SAFE": 0.05})
        finally:
            c.lire = avant

    def test_ordres_annonces_sur_cow(self):
        mot = lambda x: (x if isinstance(x, str) else f"{x:x}").rjust(64, "0")
        usdt, jeton = "dac17f958d2ee523a2206206994597c13d831ec7", "ab" * 20
        def annonce(vend, achete, part, mini, n, pas, ts, tx, genre=c.ETALE):
            m = [32, genre, 7, 96, 320, vend, achete, "cd" * 20, part, mini, 0, n, pas, 0, 9]
            return {"data": "0x" + "".join(map(mot, m)), "blockTimestamp": hex(ts), "transactionHash": "0x" + tx * 64, "logIndex": "0x5", "topics": ["0x", "0x" + mot("ef" * 20)]}
        t0 = 1_000_000
        journaux = [annonce(usdt, jeton, 1000 * 10 ** 6, 95 * 10 ** 18, 10, 360, t0, "a"),         # achat : 10 000 $ en une heure
                    annonce(jeton, usdt, 50 * 10 ** 18, 480 * 10 ** 6, 4, 900, t0 - 5000, "b"),    # déjà fini
                    annonce(jeton, usdt, 50 * 10 ** 18, 5 * 10 ** 6, 4, 9000, t0 - 5000, "c"),     # vente sans protection, trop ancienne au premier passage
                    annonce(usdt, "a0b86991c6218b36c1d19d4a2e9eb0ce3606eb48", 1, 1, 9, 900, t0, "d"),   # dollars contre dollars
                    annonce(usdt, jeton, 1, 1, 9, 900, t0, "e", genre="12" * 20)]                  # autre genre de plan
        retires, bloc = set(), [100]
        def lire(url, corps=None, **k):
            if "ticker" in url:
                return [{"symbol": "ABCUSDT", "price": "10"}]
            def un(q):
                m, p = q["method"], q["params"]
                if m == "eth_blockNumber":
                    return hex(bloc[0])
                if m == "eth_getLogs":
                    return journaux if int(p[0]["toBlock"], 16) == 100 else [annonce(jeton, usdt, 50 * 10 ** 18, 5 * 10 ** 6, 4, 9000, t0 + 60, "f")]
                d = p[0]["data"]
                if d == "0x95d89b41":
                    return "0x" + mot(32) + mot(3) + b"Abc".hex().ljust(64, "0")
                if d == "0x313ce567":
                    return hex(6 if p[0]["to"][2:] == usdt else 18)
                return "0x" + mot(len(d)) if d.startswith("0x5500079d") else "0x" + mot(int(d[10:74][-40:] not in retires))
            return [{"id": q["id"], "result": un(q)} for q in reversed(corps)]
        avant, c.lire, heure, c.time.time = c.lire, lire, c.time.time, lambda: t0 + 30
        c._cow.update(bloc=0, ouverts={})
        try:
            r = c.cow()
            self.assertEqual(r, [{"g": "cow", "x": [[t0 * 1000, "ABC", 1, 10000, 60, "aaaaaaaaaa5", 0.95]], "fin": []}])
            self.assertEqual(set(c._cow["ouverts"]), {"aaaaaaaaaa5", "cccccccccc5"})
            self.assertEqual(c.cow(), [])                                                         # aucun bloc neuf : rien
            bloc[0] = 105
            self.assertEqual(c.cow()[0]["x"], [[(t0 + 60) * 1000, "ABC", -1, 2000, 600, "ffffffffff5", 0.01]])
            retires.add("ef" * 20)
            self.assertEqual(sorted(c.cow()[0]["fin"]), ["aaaaaaaaaa5", "cccccccccc5", "ffffffffff5"])   # annulés par leur auteur
            self.assertEqual(c._cow["ouverts"], {})
        finally:
            c.lire, c.time.time = avant, heure

    def test_prix_pour_500_dollars(self):
        def o(contrat, minutes, depuis, **autre):
            return dict({"time": (10000 - depuis) * 1000, "action": {"twap": {"a": contrat, "m": minutes}}}, **autre)
        noms = ["BTC", "ETH", "SOL", "XRP", "HYPE"]
        ordres = [o(4, 30, 60), o(0, 10, 4100), o(1, 10, 4300), o(2, 4, 60), o(3, 60, 60, ended="error"), o(10107, 30, 60)]
        self.assertEqual(c.contrats_vifs(ordres, noms, 10000), {"HYPE"})                # fini, trop court, arrêté, au comptant : non
        self.assertEqual(c.contrats_suivis({"HYPE": 10000, "BTC": 6200, "ETH": 6000, "ARB": 9940}, 10000), ["HYPE", "ARB", "BTC"])      # en cours d'abord

        def reponse(url, corps, delai):
            if corps["coin"] == "SOL":
                raise OSError("coupé")
            return {"levels": [[{"px": "100", "sz": "4"}, {"px": "99", "sz": "9"}], [{"px": "102", "sz": "1"}]]}
        with mock.patch.object(c, "lire", reponse):
            with mock.patch.dict(c._etales, suivis=["BTC", "SOL"]):
                [r] = c.prix500()
            self.assertEqual((r["g"], list(r["x"])), ("prix500", ["BTC"]))
            milieu, vente, achat = r["x"]["BTC"]
            self.assertEqual((milieu, vente, achat), (101, float(f"{500 / (4 + 100 / 99):.6g}"), None))
            with mock.patch.dict(c._etales, suivis=["SOL"]), self.assertRaises(ValueError):
                c.prix500()
            with mock.patch.dict(c._etales, suivis=[]):
                self.assertEqual(c.prix500(), [])

    def test_un_contrat_reste_suivi_une_heure_apres_son_dernier_ordre(self):
        def ordre(n, contrat, depart, **autre):
            return dict({"time": depart * 1000, "hash": f"0x{n:012d}", "user": "0x0", "action": {"twap": {"a": contrat, "b": True, "s": "1", "m": 10, "r": False}}}, **autre)
        liste, heure = [ordre(1, 0, 10_000), ordre(2, 1, 10_000)], [10_060]
        with mock.patch.object(c, "lire", lambda *a, **k: liste), mock.patch.object(c.time, "time", lambda: heure[0]), \
                mock.patch.dict(c._etales, noms=["BTC", "HYPE"], vus={}, su={}, vifs={}, suivis=[]), mock.patch.dict(c._parole, attente=[]):
            c.etales()
            self.assertEqual(c._etales["suivis"], ["BTC", "HYPE"])
            liste[0]["ended"], heure[0] = "error", 10_120                           # le premier est arrêté en route
            self.assertEqual((c.etales()[0]["fin"], c._etales["suivis"]), (["000000000001"], ["HYPE", "BTC"]))
            liste.clear()                                                           # le second a fini : Hypurrscan retire les deux
            heure[0] = 10_660
            c.etales()
            self.assertEqual(c._etales["suivis"], ["HYPE", "BTC"])                  # le dernier fini d'abord
            with tempfile.TemporaryDirectory() as d:                                # le tour suivant s'en souvient
                c.garder(d)
                c._etales["vifs"].clear()
                c.reprendre(d)
            heure[0] = 10_060 + c.APRES
            c.etales()
            self.assertEqual(c._etales["suivis"], ["HYPE"])
            heure[0] = 10_120 + c.APRES
            c.etales()
            self.assertEqual(c._etales["suivis"], [])

    def test_chaque_ordre_est_date_des_qu_il_est_vu(self):
        def ordre(n, depart):
            return {"time": depart * 1000, "hash": f"0x{n:012d}", "user": "0x0", "action": {"twap": {"a": 0, "b": True, "s": "1", "m": 10, "r": False}}}
        liste, heure, passages = [ordre(1, 9_990)], [10_000.0], []

        def dormir(secondes):
            heure[0] += secondes
            passages.append(secondes)
            if len(passages) == 2:
                liste.append(ordre(2, 10_015))
            if len(passages) == 6:
                raise KeyboardInterrupt

        def lire(url, corps=None, delai=12):
            if len(passages) == 3:
                raise OSError("site muet")                                           # une lecture ratée ne coûte que dix secondes
            return liste
        with mock.patch.object(c, "lire", lire), mock.patch.object(c.time, "time", lambda: heure[0]), mock.patch.object(c.time, "sleep", dormir), \
                mock.patch.dict(c._etales, noms=["BTC"], vus={}, su={}, vifs={}, suivis=[]), mock.patch.dict(c._parole, attente=[]):
            self.assertEqual(c.etales()[0]["su"], {"000000000001": 10_000_000})
            with self.assertRaises(KeyboardInterrupt):
                c.guetter()
            l, = c.etales()
            self.assertEqual(([x[6] for x in l["x"]], l["su"]), (["000000000002"], {"000000000002": 10_020_000}))       # vu à la deuxième lecture, écrit à la minute
            with tempfile.TemporaryDirectory() as d:                                # le tour suivant l'annonce de nouveau, avec la même heure
                c.garder(d)
                c._etales["su"].clear()
                c._etales["vus"].clear()
                c.reprendre(d)
            self.assertEqual(c.etales()[0]["su"], {"000000000001": 10_000_000, "000000000002": 10_020_000})
            heure[0] += 3_601
            c.etales()
            self.assertEqual(c._etales["su"], {"000000000001": 10_000_000, "000000000002": 10_020_000})        # toujours dans la liste : même date
            liste.clear()
            c.etales()
            self.assertEqual(c._etales["su"], {})                                   # rien ne s'accumule

    def test_prix_des_marches_de_5_et_15_minutes(self):
        depart = calendar.timegm((2026, 12, 24, 10, 0, 0))
        demandes, heure = [], [depart + 60 * 6 + 1.0]

        def lire(url, corps=None, delai=12):
            demandes.append(url)
            if "gamma" in url:
                return [{"slug": n, "markets": [{"outcomes": '["Down", "Up"]', "clobTokenIds": json.dumps(["bas " + n, "haut " + n])}]}
                        for n in url.split("slug=")[1:] for n in [n.rstrip("&")] if "bnb" not in n]                      # un marché pas encore ouvert
            return [{"asset_id": x["token_id"], "asks": [{"price": "0.6", "size": "100"}, {"price": "0.4" if "haut" in x["token_id"] else "0.5", "size": "50"}]}
                    for x in corps]
        avant = c.lire, c.time.time, c.time.sleep
        c.lire, c.time.time, c.time.sleep = lire, lambda: heure[0], lambda s: heure.__setitem__(0, heure[0] + s)
        try:
            c._jetons.clear()
            lignes = c.updown()
            self.assertEqual([(l["g"], l["lu"] - depart) for l in lignes], [("updown", 370), ("updown", 380)])
            x = lignes[0]["x"]
            self.assertEqual((len(x), "BNB5" in x), (12, False))
            self.assertEqual(x["BTC5"], [0.4, round(25 / (50 + 5 / 0.6), 4), None, 0.5, 0.5, None])                          # 100 $ : carnet trop court
            self.assertEqual(sum("books" in u for u in demandes), 2)                                                        # 28 carnets en une demande
            self.assertIn("btc-updown-5m-" + str(depart + 300), demandes[0])
            self.assertIn("btc-updown-15m-" + str(depart), demandes[0])
            demandes.clear()
            heure[0] = depart + 660.0                                                                                       # tour suivant, déjà connu
            c.updown()
            self.assertNotIn("btc-updown-5m-" + str(depart + 600), "".join(u for u in demandes if "gamma" in u))
            self.assertNotIn("btc-updown-5m-" + str(depart + 300), c._jetons)                                               # les marchés finis sont oubliés
        finally:
            c.lire, c.time.time, c.time.sleep = avant

    def test_petits_achats_derriere_un_gros(self):
        plan = {"achete": "ab" * 20, "ts": 1_000_000, "fin": 1_000_000 + 7200}
        ligne = [1_000_000_000, "ABC", 1, 60000, 120, "n1", None]
        heure, cours, demandes = [1_000_060], {"achat": 5 * 10 ** 18, "vente": 990 * 10 ** 6}, []
        def lire(url, corps=None, **k):
            if "ticker" in url:
                return {"price": "2000"}
            demandes.append(corps)
            v = cours["achat" if corps["sellToken"] == c.USDC else "vente"]
            if v is None:
                raise OSError("pas de liquidité")
            return {"quote": {"buyAmount": str(v)}}
        avant, c.lire, horloge, c.time.time = c.lire, lire, c.time.time, lambda: heure[0]
        c._petits.update(suivis={}, finis=[], vus=[])
        c._cow["jetons"]["ab" * 20], c._cow["noms"]["ab" * 20] = ("ABC", 18), "Abc"
        try:
            for l in (ligne, ligne, ligne[:2] + [-1] + ligne[3:5] + ["vente", None], ligne[:3] + [19000, 120, "petit", None], ligne[:4] + [20, "court", None]):
                c.suivre(plan, l)
            c.suivre({**plan, "ts": 1_000_060 - 3600}, ligne[:5] + ["ancien", None])
            self.assertEqual(list(c._petits["suivis"]), ["n1"])                      # un seul achat, une seule fois
            self.assertEqual(c.petits(), [])                                         # moins de cinq minutes après l'annonce
            heure[0] = 1_000_300
            attendu = {"g": "petit", "quoi": "achat", "n": "n1", "jeton": "0x" + "ab" * 20, "sigle": "Abc", "usd": 60000, "annonce": 1_000_000,
                       "fin": 1_007_200, "recu": str(5 * 10 ** 18), "prix": 200.0, "retour": 990.0, "eth": 2000.0}
            self.assertEqual(c.petits(), [attendu])
            self.assertEqual([(d["sellToken"], d["sellAmountBeforeFee"]) for d in demandes], [(c.USDC, "1000000000"), ("0x" + "ab" * 20, str(5 * 10 ** 18))])
            with tempfile.TemporaryDirectory() as d:                                 # le tour suivant reprend la position
                c.garder(d)
                c._petits.update(suivis={}, finis=[], vus=[])
                c.reprendre(d)
                with open(os.path.join(d, "petits.json"), "w") as f:
                    f.write("{")
                c.reprendre(d)                                                       # fichier coupé : rien n'est perdu ni arrêté
            self.assertEqual(c.petits(), [])
            c.suivre(plan, ligne)
            self.assertEqual(len(c._petits["suivis"]), 1)                            # déjà vu : pas de deuxième achat
            heure[0], cours["vente"] = 1_007_200, None
            self.assertEqual(c.petits(), [])                                         # panne : nouvel essai plus tard
            cours["vente"] = 1100 * 10 ** 6
            self.assertEqual(c.petits(), [])
            heure[0] += 240
            self.assertEqual(c.petits(), [{"g": "petit", "quoi": "vente", "n": "n1", "rend": 1100.0, "eth": 2000.0}])
            self.assertEqual(c._petits["suivis"], {})
            fini = c._petits["finis"][0]
            self.assertEqual([fini[k] for k in ("n", "retour", "rend", "eth_achat", "eth_vente", "fait_achat", "fait_vente")],
                             ["n1", 990.0, 1100.0, 2000.0, 2000.0, 1_000_300, 1_007_440])
            cours["achat"] = None                                                    # jamais de cours : noté raté une heure après l'annonce
            heure[0] = 1_000_300
            c.suivre(plan, ligne[:5] + ["n2", None])
            self.assertEqual(c.petits(), [])
            heure[0] = 1_003_601
            self.assertEqual([(l["quoi"], l["etape"]) for l in c.petits()], [("rate", "achat")])
            self.assertEqual([f.get("etape") for f in c._petits["finis"]], [None, "achat"])
        finally:
            c.lire, c.time.time = avant, horloge
            del c._cow["jetons"]["ab" * 20], c._cow["noms"]["ab" * 20]
            c._petits.update(suivis={}, finis=[], vus=[])

    def test_ecriture_en_plusieurs_fois(self):
        with tempfile.TemporaryDirectory() as d:
            c.ecrire(d, [{"t": 0, "g": "a"}])
            c.ecrire(d, [{"t": 60, "g": "b"}, {"t": 3600, "g": "c"}])
            with gzip.open(os.path.join(d, "1970-01-01", "00.jsonl.gz"), "rt") as f:
                self.assertEqual([json.loads(x)["g"] for x in f], ["a", "b"])
            self.assertTrue(os.path.exists(os.path.join(d, "1970-01-01", "01.jsonl.gz")))

    def test_une_panne_ne_bloque_rien(self):
        r = c.executer(("x", lambda: 1 / 0, ()))
        self.assertEqual((r[0]["g"], r[0]["quoi"]), ("panne", "x"))


class Pots(unittest.TestCase):
    def setUp(self):
        c.pots._etat.update(ouvert=False, notes={}, fermetures={})

    def compte(self, ferme, pot):
        return c.pots.base64.b64encode(c.pots.MARCHE + bytes(75) + c.pots.struct.pack("<qQ", ferme, pot)).decode()

    def test_rien_tant_que_le_programme_est_absent(self):
        with mock.patch.object(c.pots, "solana", return_value={"value": None}) as s:
            self.assertEqual([c.pots.pots_et_cotes(m) for m in range(20)], [[]] * 20)
            self.assertEqual(s.call_count, 2)

    def test_note_seulement_ce_qui_change(self):
        t = 1_800_000_000
        c.pots._etat["ouvert"] = True
        lus = {"proche": self.compte(t + 600, 1), "loin": self.compte(t + 90000, 1)}
        with mock.patch.object(c.pots, "comptes", lambda: dict(lus)), mock.patch.object(c.pots.time, "time", lambda: t):
            self.assertEqual([a for a, _ in c.pots.pots(1)[0]["x"]], ["proche"])
            self.assertEqual(c.pots.pots(2), [{"g": "pots", "n": 2, "x": []}])
            lus["proche"] = self.compte(t + 600, 2)
            self.assertEqual(c.pots.pots(3)[0]["x"], [["proche", lus["proche"]]])
            self.assertEqual([a for a, _ in c.pots.pots(15)[0]["x"]], ["loin"])

    def test_une_panne_des_cotes_garde_les_pots(self):
        with mock.patch.object(c.pots, "pots", return_value=[{"g": "pots"}]), mock.patch.object(c.pots, "cotes", side_effect=OSError("x")):
            self.assertEqual([l["g"] for l in c.pots.pots_et_cotes(5)], ["pots", "panne"])

    def test_cotes_pres_d_une_fermeture_seulement(self):
        t = 1_800_000_000
        e = {"title": "A vs. B", "startTime": "x", "markets": [{"sportsMarketType": "moneyline", "groupItemTitle": "A", "bestBid": .4, "bestAsk": .41},
                                                               {"sportsMarketType": "spreads", "question": "A -1.5"}]}
        with mock.patch.object(c.pots, "lire", return_value=[e]) as l, mock.patch.object(c.pots.time, "time", lambda: t):
            c.pots._etat["fermetures"] = {"m": t + 90000}
            self.assertEqual(c.pots.cotes(5), [])
            c.pots._etat["fermetures"] = {"m": t + 600}
            self.assertEqual(c.pots.cotes(6), [])
            self.assertEqual(l.call_count, 0)
            self.assertEqual(c.pots.cotes(5)[0]["x"][0], ["A vs. B", "x", [["A", .4, .41]], c.pots.SERIES[0]])


if __name__ == "__main__":
    unittest.main()

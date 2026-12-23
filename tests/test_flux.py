"""Essais du relevé de flux : python3 tests/test_flux.py (aucun accès réseau)."""
import calendar
import gzip
import json
import os
import sys
import tempfile
import unittest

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

    def test_prix_obtenus(self):
        d = [{"universe": [{"name": "A"}, {"name": "B"}, {"name": "C"}]},
             [{"midPx": "10", "impactPxs": ["9.9", "10.2"], "dayNtlVlm": "2e6"}, {"midPx": None, "impactPxs": None, "dayNtlVlm": "9e9"},
              {"midPx": "1", "impactPxs": ["0.9", "1.1"], "dayNtlVlm": "5"}]]
        avant, c.lire = c.lire, lambda *a, **k: d
        try:
            self.assertEqual(c.prix1m(), [{"g": "prix1m", "x": {"A": [10.0, 9.9, 10.2]}}])
            self.assertEqual(c.prix1m(True)[0]["v"], {"A": 2000000, "C": 5})
            self.assertEqual(c.prix1m(place="xyz")[0]["g"], "prix1m_xyz")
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


if __name__ == "__main__":
    unittest.main()

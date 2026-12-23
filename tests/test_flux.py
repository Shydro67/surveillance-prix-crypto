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

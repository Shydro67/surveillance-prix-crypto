"""Essais de l'enregistreur de XO Market : python3 tests/test_carnets_xo.py (aucun accès réseau)."""
import asyncio
import gzip
import importlib.util
import json
import os
import tempfile
import time
import unittest

CHEMIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "carnets_xo", "enregistrer.py")
spec = importlib.util.spec_from_file_location("carnets_xo", CHEMIN)
e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e)


def livre(achats, ventes, jeton="monte"):
    return {"event_type": "book", "asset_id": jeton, "timestamp": "1", "bids": [{"price": str(p), "size": str(q)} for p, q in achats],
            "asks": [{"price": str(p), "size": str(q)} for p, q in ventes]}


def changement(prix, parts, cote, jeton="monte"):
    return {"event_type": "price_change", "timestamp": "2", "price_changes": [{"asset_id": jeton, "price": str(prix), "size": str(parts), "side": cote}]}


class Carnets(unittest.TestCase):
    def test_liste_des_manches(self):
        m = {"id": 7, "conditionId": "0xc", "startsAt": "2026-12-29T19:00:00.000Z", "expiresAt": "2026-12-29T19:05:00.000Z", "title": e.JEU,
             "outcomes": [{"outcomeTokenId": "monte"}, {"outcomeTokenId": "baisse"}]}
        self.assertEqual(e.manches({"data": [m, {**m, "title": "ETH 5min Pulse"}]}), [(7, "0xc", 1798570800, 1798571100, ["monte", "baisse"])])

    def test_seuls_les_changements_des_meilleurs_prix_sont_ecrits(self):
        c = e.Carnet(7, "monte")
        self.assertEqual([x[0] for x in c.lire(livre([(0.49, 350)], [(0.51, 350)]), 10)], ["T", "S"])
        self.assertEqual(c.lire(changement(0.45, 20, "BUY"), 10.5), [])                                # plus bas que le meilleur, moins d'une seconde après
        self.assertEqual(c.lire(changement(0.499, 222, "BUY"), 10.6), [["T", 10.6, 7, 0.499, 222.0, 0.51, 350.0, "2"]])
        self.assertEqual(c.lire(changement(0.499, 0, "BUY"), 10.7)[0][3], 0.49)                       # zéro part : le prix disparaît
        self.assertEqual(c.lire(changement(0.2, 5, "BUY", "baisse"), 10.8), [])                       # l'autre jeton n'est pas suivi

    def test_la_photo_garde_les_prix_proches(self):
        c = e.Carnet(7, "monte")
        photo = c.lire(livre([(0.49, 1), (0.45, 2), (0.3, 3)], [(0.51, 1), (0.9, 9)]), 10)[1]
        self.assertEqual(photo[3:], [[[0.49, 1.0], [0.45, 2.0]], [[0.51, 1.0]]])

    def test_echange(self):
        c = e.Carnet(7, "monte")
        self.assertEqual(c.lire({"event_type": "last_trade_price", "asset_id": "baisse", "price": "0.4", "size": "9", "side": "BUY", "timestamp": "3"}, 11),
                         [["L", 11, 7, "D", "0.4", "9", "BUY", "3"]])

    def test_une_coupure_est_ecrite_et_la_suite_reprend(self):
        essais = []

        class Lien:
            def __init__(self, adresse):
                self.adresse = adresse

            async def __aenter__(self):
                essais.append(self.adresse)
                if essais.count(self.adresse) == 1:
                    raise OSError("coupé")
                return self

            async def __aexit__(self, *rien):
                return False

            async def send(self, texte):
                pass

            async def recv(self):
                await asyncio.sleep(0.01)
                return json.dumps({"b": "1", "a": "3"} if self.adresse == e.BITCOIN else livre([(0.49, 1)], [(0.51, 1)]))

        def liste(appels=[]):
            appels.append(1)
            if len(appels) == 1:
                raise OSError("liste coupée")
            t = int(time.time())
            return [(7, "0xc", t - 10, t + 100, ["monte", "baisse"]), (8, "0xd", t + 900, t + 1200, ["x", "y"])]      # la seconde est trop loin

        sortie, dormir = os.path.join(tempfile.mkdtemp(), "x.gz"), asyncio.sleep
        e.asyncio.sleep = lambda s: dormir(min(s, 0.01))
        try:
            asyncio.run(e.main(0.4, sortie, Lien, liste))
        finally:
            e.asyncio.sleep = dormir
        with gzip.open(sortie, "rt") as f:
            lignes = [json.loads(x) for x in f]
        self.assertEqual({x[2] for x in lignes if x[0] == "E"}, {"liste", "xo", "binance"})
        self.assertEqual({x[2] for x in lignes if x[0] == "R"}, {7})
        self.assertTrue({"T", "S", "B"} <= {x[0] for x in lignes})


if __name__ == "__main__":
    unittest.main()

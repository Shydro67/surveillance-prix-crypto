"""Essais de l'enregistreur des actions en jetons : python3 tests/test_carnets_jetons.py (aucun accès réseau)."""
import asyncio
import gzip
import importlib.util
import json
import os
import tempfile
import unittest

CHEMIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "carnets_jetons", "enregistrer.py")
spec = importlib.util.spec_from_file_location("carnets_jetons", CHEMIN)
e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e)


def carnet(genre, achats, ventes):
    return {"channel": "book", "type": genre, "data": [{"symbol": "KOx/USD", "bids": [{"price": p, "qty": q} for p, q in achats],
                                                       "asks": [{"price": p, "qty": q} for p, q in ventes]}]}


ECHANGE = {"channel": "trade", "type": "update", "data": [{"symbol": "KOx/USD", "side": "sell", "price": 69.0, "qty": 2.0, "ord_type": "market",
                                                         "timestamp": "2026-12-28T15:00:00Z"}]}


class Carnets(unittest.TestCase):
    def test_seuls_les_changements_des_premiers_prix_sont_ecrits(self):
        c = e.Carnets()
        self.assertEqual(len(c.lire(carnet("snapshot", [(p, 1) for p in (69, 68, 67, 66)], [(71, 1)]), 1)), 1)
        self.assertEqual(c.lire(carnet("update", [(66, 5)], []), 2), [])                      # quatrième prix : rien
        self.assertEqual(c.lire(carnet("update", [(69, 0)], []), 3), [["c", 3, "KOx/USD", [[68, 1], [67, 1], [66, 5]], [[71, 1]]]])

    def test_un_echange_garde_les_prix_vus_juste_avant(self):
        c = e.Carnets()
        c.lire(carnet("snapshot", [(69.5, 1), (69, 4)], [(71, 1)]), 1)
        self.assertEqual(c.lire(ECHANGE, 2)[0][3:], ["sell", 69.0, 2.0, "market", "2026-12-28T15:00:00Z", 69.5, 71])

    def test_jamais_plus_de_dix_prix_par_cote(self):
        c = e.Carnets()
        c.lire(carnet("snapshot", [(p, 1) for p in range(50, 65)], []), 1)
        self.assertEqual(sorted(c.livres["KOx/USD"]["bids"]), list(range(55, 65)))

    def test_une_coupure_est_ecrite_et_la_suite_reprend(self):
        essais = []

        class Lien:
            async def __aenter__(self):
                essais.append(1)
                if len(essais) == 1:
                    raise OSError("coupé")
                return self

            async def __aexit__(self, *rien):
                return False

            async def send(self, texte):
                pass

            async def recv(self):
                await asyncio.sleep(0.01)
                return json.dumps(carnet("snapshot", [(69, 1)], [(71, 1)]))
        sortie = os.path.join(tempfile.mkdtemp(), "c.gz")
        vrai, e.asyncio.sleep = asyncio.sleep, lambda s, dormir=asyncio.sleep: dormir(min(s, 0.01))
        try:
            asyncio.run(e.main(0.2, sortie, Lien))
        finally:
            e.asyncio.sleep = vrai
        with gzip.open(sortie, "rt") as f:
            genres = [json.loads(x)[0] for x in f]
        self.assertEqual(genres[0], "x")
        self.assertIn("c", genres)


if __name__ == "__main__":
    unittest.main()

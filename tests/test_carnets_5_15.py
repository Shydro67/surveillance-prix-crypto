"""Essais de l'enregistreur de carnets 5 et 15 minutes : python3 tests/test_carnets_5_15.py (aucun accès réseau)."""
import gzip
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "carnets_5_15"))
import enregistrer as e  # noqa: E402


class Carnets(unittest.TestCase):
    def test_tours(self):
        t = e.tours(1797986868)
        self.assertEqual(len(t), 14)
        self.assertIn(("btc", 300, 1797986700), t)
        self.assertIn(("btc", 900, 1797986700), t)

    def test_niveaux_meilleur_en_premier(self):
        brut = [{"price": p, "size": "5"} for p in ("0.1", "0.4", "0.2", "0.3")]
        self.assertEqual([x[0] for x in e.niveaux(brut, True)], [0.4, 0.3, 0.2])
        self.assertEqual([x[0] for x in e.niveaux(brut, False)], [0.1, 0.2, 0.3])

    def test_une_panne_est_ecrite(self):
        sortie = os.path.join(tempfile.mkdtemp(), "c.gz")
        with mock.patch.object(e, "lire", side_effect=OSError("coupé")), mock.patch.object(e.time, "sleep"):
            e.main(0.05, sortie)
        with gzip.open(sortie, "rt") as f:
            ligne = json.loads(f.readline())
        self.assertEqual(ligne[1], "erreur")


if __name__ == "__main__":
    unittest.main()

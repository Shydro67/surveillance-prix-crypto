"""Essais du relevé, sans Internet : python3 -m unittest discover tests."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import surveiller  # noqa: E402


def ticker(dernier, achat, vente):
    return {"c": [str(dernier), "1"], "b": [str(achat), "1", "1"], "a": [str(vente), "1", "1"]}


class PrixKraken(unittest.TestCase):
    def test_dernier_echange_dans_la_fourchette(self):
        self.assertEqual(surveiller.prix_kraken(ticker(100.5, 100, 101)), 100.5)

    def test_dernier_echange_perime(self):
        self.assertEqual(surveiller.prix_kraken(ticker(105, 100, 101)), 101)
        self.assertEqual(surveiller.prix_kraken(ticker(95, 100, 101)), 100)

    def test_carnet_vide_ou_croise(self):
        self.assertEqual(surveiller.prix_kraken(ticker(100, 0, 0)), 100)
        self.assertEqual(surveiller.prix_kraken(ticker(100, 102, 101)), 100)


if __name__ == "__main__":
    unittest.main()

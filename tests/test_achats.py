"""Essais du suivi des achats annoncés : python3 tests/test_achats.py (aucun accès réseau)."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "achats"))
import chaine  # noqa: E402
import suivre as s  # noqa: E402

JETON, QUI = "0x" + "a1" * 20, "0x" + "b2" * 20
USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
h, a = chaine.h, chaine.a


def journal_cow(depart=0, ts=1_000_000, plan=s.PLAN_COW):
    donnees = h(32) + a(plan) + h(7) + h(96) + h(320) + a(USDC) + a(JETON) + a(QUI) + h(500 * 10 ** 6) + h(3 * 10 ** 18) + h(depart) + h(100) + h(600)
    return {"data": "0x" + donnees + h(0) * 2, "topics": ["0x1", "0x" + a(QUI)], "transactionHash": "0xabc", "logIndex": "0x3",
            "blockNumber": hex(500), "blockTimestamp": hex(ts)}


class Annonces(unittest.TestCase):
    def test_plan_cow(self):
        p = s.plan_cow(journal_cow())
        self.assertEqual((p["jeton"], p["vend"], p["quantite"], p["mini"], p["n"]), (JETON, USDC, 50_000 * 10 ** 6, 3 * 10 ** 18, 100))
        self.assertEqual((p["duree"], p["sortie"], p["id"]), (60000, 60000, "0xabc-3"))
        self.assertEqual(s.plan_cow(journal_cow(depart=1_000_600))["sortie"], 60600)          # départ différé
        self.assertEqual(s.plan_cow(journal_cow(depart=900))["sortie"], 60000)                # départ déjà passé
        self.assertIsNone(s.plan_cow(journal_cow(plan="c3" * 20)))                            # autre genre d'ordre

    def test_plan_orbs(self):
        corps = [h(32), a(QUI), a(USDC), a(JETON), h(1050), h(100), h(7), h(1_000_000 + 900), h(1), h(300)]
        corps = corps[:1] + corps[1:]
        p = s.plan_orbs({"data": "0x" + "".join(corps), "topics": ["0x1", h(5), "0x" + a(QUI)], "transactionHash": "0xd", "logIndex": "0x0",
                         "blockNumber": "0x5", "blockTimestamp": hex(1_000_000)})
        self.assertEqual((p["vend"], p["jeton"], p["quantite"], p["n"], p["mini"]), (USDC, JETON, 1050, 11, 7))
        self.assertEqual(p["duree"], 900)                                                     # la date limite de l'ordre passe avant 11 x 392 s

    def test_copies(self):
        for x in ("sUSDe", "TSLAon", "NVDAx", "wstETH", "tBTC", "PT-xyz", "XAUt", "TSLAB", "LLYc", "bCOIN", "jitoSOL", "xNVDAx"):
            self.assertTrue(s.COPIE.search(x), x)
        for x in ("RAIL", "OHM", "IMO", "BITCOIN", "pepecoin", "VVV", "SOLV", "TONCOIN", "Block", "META2"):
            self.assertFalse(s.COPIE.search(x), x)

    def test_retenir(self):
        noms = {"Ethereum" + USDC: ["USDC", 6], "Ethereum" + JETON: ["PETIT", 18]}
        p = s.plan_cow(journal_cow())
        r = s.retenir("Ethereum", [dict(p), {**p, "quantite": 19_000 * 10 ** 6}], noms)
        self.assertEqual([(x["usd"], x["mini"], x["sigle"], x["sortie"]) for x in r], [(50000, 3, "PETIT", 60000)])
        self.assertNotIn("quantite", r[0])

    def test_petits_a_part(self):
        """Un achat est suivi dans un seul des deux dossiers, jamais dans les deux."""
        noms = {"Ethereum" + USDC: ["USDC", 6], "Ethereum" + JETON: ["PETIT", 18]}
        plans = [{**s.plan_cow(journal_cow()), "quantite": x * 10 ** 6} for x in (1_999, 2_000, 19_999, 20_000, 50_000)]
        gros, petits = ([x["usd"] for x in s.retenir("Ethereum", [dict(p) for p in plans], noms, q)] for q in (False, True))
        self.assertEqual((gros, petits), ([20000, 50000], [2000, 19999]))


class Chaine(unittest.TestCase):
    def test_bloc_a_quand_la_duree_d_un_bloc_change(self):
        """Base est passée de 2 à 0,2 seconde par bloc : une durée fixe donnait des prix vieux de plusieurs semaines."""
        def heure(ch, n):
            n = 10_000_000 if n == "latest" else n
            return n, int(2 * n if n <= 5_000_000 else 10_000_000 + (n - 5_000_000) / 5), 0
        with mock.patch.object(chaine, "heure", heure):
            for t in (9_999_000, 10_000_003, 10_600_000):
                self.assertIn(heure("Base", chaine.bloc_a("Base", t))[1] - t, (0, 1, 2, 3))
                self.assertIn(heure("Base", chaine.bloc_a("Base", t, (2_000_000, 4_000_000)))[1] - t, (0, 1, 2, 3))

    def test_multi(self):
        def reponse(ch, methode, params):
            self.assertEqual(params[1], hex(77))
            bons = [h(1) + h(64) + h(32) + h(42), h(0) + h(64) + h(0)]                       # un appel réussi, un appel refusé
            debuts = [64, 64 + len(bons[0]) // 2]
            return "0x" + h(32) + h(2) + "".join(map(h, debuts)) + "".join(bons)
        with mock.patch.object(chaine, "demander", reponse):
            r = chaine.multi("Base", [(JETON, "0x01"), (JETON, "0x02")], 77)
        self.assertEqual((chaine.mot(r[0], 0), r[1]), (42, None))

    def test_cotation_d_un_bassin_a_produit_constant(self):
        bassin = {"quote": "USDC", "genre": "uv2", "par": 0, "pool": "0x1"}
        dec = 10 ** 18
        premier = int(JETON, 16) < int(USDC, 16)
        x, y = 1000 * dec, 50_000 * 10 ** 6
        etat = bytes.fromhex(h(x if premier else y) + h(y if premier else x))
        with mock.patch.object(chaine, "multi", lambda ch, l, bloc: [etat] * len(l)):
            o = chaine.lire("Ethereum", JETON, 18, [bassin], 5, achat={"USDC": 1000 * 10 ** 6})[0]
            r = chaine.lire("Ethereum", JETON, 18, [bassin], 5, vente=o["sort"])[0]
        self.assertAlmostEqual(o["mid"], 50)
        self.assertAlmostEqual(o["prof"], 50_000)
        self.assertAlmostEqual(o["sort"] / dec, 1000 * 997 / (50_000 + 997), places=6)
        self.assertLess(r["sort"], 1000 * 10 ** 6)
        self.assertAlmostEqual(chaine.impact(o, 50_000 * 10 ** 6), 3)                        # doubler la réserve multiplie le prix par quatre


class Tour(unittest.TestCase):
    """Un tour complet, la chaîne remplacée par des réponses toutes faites."""

    def setUp(self):
        self.t = 2_000_000
        self.journaux = [journal_cow(ts=1_990_000)]
        self.panne, self.vendable = False, True
        self.bassins, self.lus = [{"quote": "USDC", "genre": "uv2", "par": 0, "pool": "0x1"}], []
        faux = {"heure": lambda ch, b: (900, self.t, 0), "bloc_a": lambda ch, t, connu=None: 100, "journaux": self.lire_journaux,
                "bassins": lambda ch, j: list(self.bassins),
                "prix_monnaies": lambda ch, b, t: ({"USDC": 1.0}, {}), "cours": lambda m, t: 100.0, "lire": self.lire}
        for nom, f in faux.items():
            p = mock.patch.object(chaine, nom, f)
            p.start()
            self.addCleanup(p.stop)
        for cible, nom, f in ((s, "taxes", lambda ch, j: [0.0, 0.0]), (s.time, "time", lambda: self.t), (s, "print", lambda *x: None)):
            p = mock.patch.object(cible, nom, f, create=True)
            p.start()
            self.addCleanup(p.stop)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = d.name
        with open(os.path.join(self.d, "etat.json"), "w") as f:
            json.dump({"blocs": dict.fromkeys(chaine.NOEUDS, 1), "jetons": {"Ethereum" + USDC: ["USDC", 6], "Ethereum" + JETON: ["PETIT", 18]}}, f)

    def lire_journaux(self, ch, filtre, debut, fin):
        if self.panne:
            raise RuntimeError("nœud muet")
        return self.journaux if ch == "Ethereum" and debut <= 500 <= fin else []

    def lire(self, ch, jeton, dec, liste, bloc, achat=None, vente=None, prix=None):
        self.lus = [b["pool"] for b in liste]
        o = {"p": liste[0], "qd": 6, "mid": 2.0, "prof": 80_000.0, "rq": 80_000 * 10 ** 6}
        if achat:
            o["sort"] = achat["USDC"] * 10 ** 12 // 2                                        # 2 $ le jeton
        if vente:
            o["sort"] = int(vente / 10 ** 12 * 2.1) if self.vendable else 0                  # revendu 2,10 $
        return [o]

    def fichier(self, nom):
        return s.lignes(os.path.join(self.d, nom + ".jsonl"))

    def test_annonce_puis_achat_puis_revente(self):
        self.assertEqual(s.releve(self.d), 0)
        self.assertEqual([len(self.fichier(n)) for n in ("annonces", "entrees", "sorties")], [1, 1, 0])
        e = self.fichier("entrees")[0]
        self.assertEqual((e["etat"], e["mises"]["1000"]["quantite"], e["cout"]), ("ok", 500 * 10 ** 18, 0))
        self.assertAlmostEqual(e["lim"], 3 * 2 / 500)                                        # 3 jetons au moins par morceau de 500 $
        self.assertAlmostEqual(e["imp"], (1 + 50 / 80) ** 2 - 1, places=4)
        self.t = 1_990_000 + 60_000 + 61
        self.assertEqual(s.releve(self.d), 0)
        self.assertEqual(s.releve(self.d), 0)                                                # rien n'est écrit deux fois
        self.assertEqual([len(self.fichier(n)) for n in ("annonces", "entrees", "sorties")], [1, 1, 1])
        self.assertAlmostEqual(self.fichier("sorties")[0]["pnl"]["1000"], .05)

    def test_bassin_v4_garde_pour_la_revente(self):
        v4 = {"quote": "USDC", "genre": "uv4", "par": 3000, "pool": "0x4", "cle": [JETON, USDC, 3000, 60, chaine.ZERO]}
        self.bassins.append(v4)
        s.releve(self.d)
        self.assertEqual(self.fichier("entrees")[0]["v4"], [v4])
        self.bassins.remove(v4)                                                              # DexScreener ne le montre plus
        self.t = 1_990_000 + 60_000 + 61
        s.releve(self.d)
        self.assertEqual(self.lus, ["0x1", "0x4"])

    def test_une_panne_ne_perd_rien(self):
        self.panne = True
        self.assertEqual(s.releve(self.d), 5)
        with open(os.path.join(self.d, "etat.json")) as f:
            self.assertEqual(json.load(f)["blocs"]["Ethereum"], 1)
        self.panne = False
        self.assertEqual(s.releve(self.d), 0)
        self.assertEqual(len(self.fichier("annonces")), 1)

    def test_invendable_attend_un_jour(self):
        s.releve(self.d)
        self.vendable, self.t = False, 1_990_000 + 60_000 + 61
        s.releve(self.d)
        self.assertEqual(self.fichier("sorties"), [])
        self.t += s.PATIENCE
        s.releve(self.d)
        r = self.fichier("sorties")[0]
        self.assertEqual((r["etat"], r["pnl"]["1000"]), ("invendable", -1))


if __name__ == "__main__":
    unittest.main()

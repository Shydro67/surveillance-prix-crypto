"""Essais de la seconde source des ordres étalés : python3 tests/test_officiel.py (aucun accès réseau)."""
import gzip
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "flux"))
import collecter  # noqa: E402
import officiel as o  # noqa: E402

T = 1_798_286_400                                  # début du relevé, en secondes
CONTRATS = {"BTC": ("BTC", 1000.0, 100.0), "HYPE": ("HYPE", 100.0, 60.0), "xyz:NVDA": ("#110002", 100.0, 200.0)}


def etat(depart, coin="BTC", sens="B", taille="100", minutes=60, fait="0", dollars="0"):
    """`depart` en secondes après T."""
    return {"coin": coin, "side": sens, "sz": taille, "minutes": minutes, "timestamp": (T + depart) * 1000, "reduceOnly": False,
            "executedSz": fait, "executedNtl": dollars}


def ligne(numero, statut, quand, **k):
    return {"twapId": numero, "time": T + quand, "status": {"status": statut}, "state": etat(**k)}


def suivi():
    return o.Suivi(CONTRATS, T)


def morceau(s, seconde, compte="a", coin="BTC", sens="B", prix=100.0, taille=1.0):
    s.morceau(compte, coin, sens, (T + seconde) * 1000, prix, taille)


class Officiel(unittest.TestCase):
    def test_un_ordre_neuf_ne_coute_qu_une_question(self):
        s = suivi()
        morceau(s, 102)
        self.assertEqual(s.suivant(), "a")
        s.reponse("a", [ligne(7, "activated", 100, depart=100)], T + 103, {})
        for k in range(1, 5):
            morceau(s, 102 + 30 * k)
        self.assertEqual((s.file, s.n["morceaux"], s.n["expliques"]), ({}, 5, 4))
        l = s.lignes(T + 230)
        self.assertEqual(l[0], {"t": T + 230.0, "g": "etales", "x": [[(T + 100) * 1000, "BTC", 1, 100.0, 60, 0, "hl7"]], "fin": []})
        self.assertEqual(l[1]["x"], [["hl7", None, 0]])                             # compte sans passé
        self.assertEqual([x["g"] for x in s.lignes(T + 290)], ["officiel"])        # rien de neuf : seulement le battement

    def test_second_ordre_du_meme_compte_reconnu_a_son_decalage(self):
        s = suivi()
        morceau(s, 102)
        s.reponse(s.suivant(), [ligne(7, "activated", 100, depart=100)], T + 103, {})
        morceau(s, 117)                                                             # 15 secondes après : un autre ordre
        self.assertEqual(s.suivant(), "a")
        s.reponse("a", [ligne(7, "activated", 100, depart=100), ligne(8, "activated", 115, depart=115, minutes=5)], T + 118, {})
        for k in range(1, 4):
            morceau(s, 102 + 30 * k)
            morceau(s, 117 + 30 * k)
        self.assertEqual(s.file, {})
        self.assertEqual([x[6] for x in s.lignes(T + 240)[0]["x"]], ["hl7", "hl8"])

    def test_plusieurs_vendeurs_un_seul_morceau(self):
        s = suivi()
        morceau(s, 102)
        morceau(s, 102)
        self.assertEqual(s.n["morceaux"], 1)

    def test_les_gros_d_abord(self):
        s = suivi()
        morceau(s, 102, "petit", taille=1)
        morceau(s, 103, "gros", taille=50)
        morceau(s, 104, "gros pour son contrat", "HYPE", taille=20)
        self.assertEqual([s.suivant() for _ in range(3)], ["gros pour son contrat", "gros", "petit"])

    def test_ordre_arrete(self):
        s = suivi()
        morceau(s, 102)
        s.reponse(s.suivant(), [ligne(7, "activated", 100, depart=100)], T + 103, {})
        s.lignes(T + 110)
        morceau(s, 132)
        s.muets(T + 180)
        self.assertEqual(s.file, {})                                                # 48 secondes de silence : normal
        s.muets(T + 210)
        self.assertEqual(s.suivant(), "a")
        s.reponse("a", [ligne(7, "terminated", 140, depart=100, fait="0.1", dollars="10"), ligne(7, "activated", 100, depart=100)], T + 211, {})
        self.assertEqual(s.lignes(T + 220)[0]["fin"], ["hl7"])
        self.assertEqual(s.ordres, {})

    def test_ordre_fini_a_l_heure_sans_question(self):
        s = suivi()
        morceau(s, 102)
        s.reponse(s.suivant(), [ligne(7, "activated", 100, depart=100, minutes=5)], T + 103, {})
        for k in range(1, 10):
            morceau(s, 102 + 30 * k)
        s.muets(T + 100 + 300 + 61)
        self.assertEqual((s.ordres, s.file), ({}, {}))
        self.assertEqual(s.lignes(T + 470)[0]["fin"], [])

    def test_petit_ordre_aux_morceaux_regroupes(self):
        s = suivi()                                                                 # 240 $ en 60 minutes : 2 $ par morceau, donc un échange toutes les 3 minutes
        morceau(s, 102, taille=0.12)
        s.reponse(s.suivant(), [ligne(7, "activated", 100, depart=100, taille="2.4")], T + 103, {})
        s.muets(T + 300)
        self.assertEqual(s.file, {})

    def test_ordre_ancien_suivi_sans_etre_annonce(self):
        s = suivi()
        morceau(s, 102)
        s.reponse(s.suivant(), [ligne(7, "activated", -5390, depart=-5390, minutes=600)], T + 103, {})
        self.assertEqual([x["g"] for x in s.lignes(T + 110)], ["officiel"])        # déjà noté au tour précédent
        morceau(s, 132)
        self.assertEqual(s.n["expliques"], 1)

    def test_ordre_refuse_ou_en_attente_d_un_prix(self):
        s = suivi()
        morceau(s, 102)
        s.reponse(s.suivant(), [ligne(7, "activated", 100, depart=100), ligne(5, "error", 53, depart=50), ligne(5, "activated", 50, depart=50),
                                ligne(6, "waitingForTrigger", 60, depart=60)], T + 103, {})
        self.assertEqual([x[6] for x in s.lignes(T + 110)[0]["x"]], ["hl7"])

    def test_echange_sans_ordre_etale(self):
        s = suivi()                                                                 # position liquidée, ordre à déclenchement
        morceau(s, 102)
        s.reponse(s.suivant(), [], T + 103, {})
        morceau(s, 110)
        self.assertEqual(s.file, {})                                                # pas de seconde question tout de suite
        morceau(s, 132)
        s.reponse(s.suivant(), [], T + 133, {})
        morceau(s, 162)
        self.assertEqual(s.file, {})                                                # deux échecs : dix minutes de silence

    def test_apres_une_coupure(self):
        s = suivi()
        morceau(s, 102)
        s.reponse(s.suivant(), [ligne(7, "activated", 100, depart=100)], T + 103, {})
        s.coupure(T + 170)
        s.muets(T + 200)
        self.assertEqual(s.file, {})

    def test_passe_du_compte(self):
        s = suivi()
        morceau(s, 1002)
        passe = [ligne(1, "finished", 60, depart=0, minutes=5, fait="100", dollars="10000"), ligne(1, "activated", 0, depart=0, minutes=5),
                 ligne(2, "terminated", 90, depart=70, minutes=5, fait="50", dollars="5000"), ligne(2, "activated", 70, depart=70, minutes=5)]
        s.reponse(s.suivant(), [ligne(7, "activated", 1000, depart=1000)] + passe, T + 1003, {})
        self.assertIn(["hl7", 0.75, 2], s.lignes(T + 1010)[1]["x"])

    def test_ordres_semes_au_depart(self):
        def h(age, a=0, compte="A", fin=None, **details):
            return {"time": (T - age) * 1000, "user": compte, "ended": fin, "action": {"twap": {"a": a, "b": True, "s": "100", "m": 600, "r": False}, "details": details}}
        s = suivi()
        s.semer([h(1000), h(300, compte="B"), h(2000, compte="C", fin="error"), h(3000, compte="D", t={"p": "1", "a": True}), h(4000, 110002, "E"), h(5000, 7)],
                ["BTC", "HYPE"], T)
        self.assertEqual([o.couple for o in s.ordres.values()], [("a", "BTC", "B"), ("e", "xyz:NVDA", "B")])
        morceau(s, 22, "a")                                                         # parti 1 000 s plus tôt : 22 = -1000 + 34 x 30 + 2
        self.assertEqual((s.n["expliques"], s.file), (1, {}))
        s.muets(T + 100)
        s.reponse("a", [ligne(3, "terminated", 50, depart=-1000, minutes=600, fait="2", dollars="200"), ligne(3, "activated", -1000, depart=-1000, minutes=600)],
                  T + 101, {})
        self.assertEqual(s.lignes(T + 110)[0], {"t": T + 110.0, "g": "etales", "x": [], "fin": ["hl3"]})
        self.assertEqual([o.couple[0] for o in s.ordres.values()], ["e"])

    def test_table_des_contrats(self):
        perp = ({"universe": [{"name": "BTC"}, {"name": "VIEUX", "isDelisted": True}, {"name": "PETIT"}]},
                [{"dayNtlVlm": "1440000000", "markPx": "87000"}, {"dayNtlVlm": "9e9"}, {"dayNtlVlm": "1000"}])
        xyz = ({"universe": [{"name": "xyz:SP500"}, {"name": "xyz:NVDA"}]}, [{"dayNtlVlm": "0"}, {"dayNtlVlm": "1440000", "markPx": "200"}])
        comptant = ({"universe": [{"name": "PURR/USDC", "index": 0}, {"name": "@107", "index": 107}]},
                    [{"coin": "@107", "dayNtlVlm": "288000", "markPx": "60"}, {"coin": "PURR/USDC", "dayNtlVlm": "5"}])
        self.assertEqual(o.table([(0, perp), (1, xyz)], comptant),
                         {"BTC": ("BTC", 1e6, 87000.0), "xyz:NVDA": ("#110001", 1000.0, 200.0), "@107": ("@107", 200.0, 60.0)})

    def test_fichier_a_part(self):
        with tempfile.TemporaryDirectory() as d:
            collecter.ecrire(d, [{"t": T, "g": "officiel"}], ".officiel.jsonl.gz")
            self.assertEqual(os.listdir(d), ["2026-12-26"])
            nom = os.path.join(d, "2026-12-26", "12.officiel.jsonl.gz")
            with gzip.open(nom, "rt") as f:
                self.assertEqual(f.read(), '{"t":%d,"g":"officiel"}\n' % T)


if __name__ == "__main__":
    unittest.main()

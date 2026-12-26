"""Essais de la seconde source des ordres étalés : python3 tests/test_officiel.py (aucun accès réseau)."""
import contextlib
import gzip
import io
import os
import signal
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "flux"))
import collecter  # noqa: E402
import officiel as o  # noqa: E402

T = 1_798_286_400                                  # début du relevé, en secondes
UNE, DEUX = (102 + ms // 1000 for ms in o.SONDES)  # quand un gros morceau reçu à la seconde 102 fait poser ses deux questions
CONTRATS = {"BTC": ("BTC", 1000.0, 100.0), "HYPE": ("HYPE", 100.0, 60.0), "xyz:NVDA": ("#110002", 100.0, 200.0),
            "ETH": ("ETH", 1e5, 100.0)}             # si échangé que les ordres de ces essais y sont petits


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


def deux(s, seconde, *a, **k):
    """Deux morceaux à 30 secondes d'écart, le second à `seconde` : assez pour poser une question."""
    morceau(s, seconde - 30, *a, **k)
    morceau(s, seconde, *a, **k)


def demande(s, seconde=0):
    """Le compte que le relevé interrogerait à cette seconde."""
    question = s.suivant(T + seconde)
    return question and question[0]


class Officiel(unittest.TestCase):
    def test_un_ordre_neuf_ne_coute_qu_une_question(self):
        s = suivi()
        morceau(s, 102)
        self.assertEqual(s.file, {})                                                # un seul morceau ne dit rien
        morceau(s, 132)
        self.assertEqual(demande(s), "a")
        s.reponse("a", [ligne(7, "activated", 100, depart=100)], T + 133, {})
        for k in range(2, 5):
            morceau(s, 102 + 30 * k)
        self.assertEqual((s.file, s.n["morceaux"], s.n["expliques"]), ({}, 5, 3))
        l = s.lignes(T + 230)
        self.assertEqual(l[0], {"t": T + 230.0, "g": "etales", "x": [[(T + 100) * 1000, "BTC", 1, 100.0, 60, 0, "hl7"]], "fin": [],
                                "su": {"hl7": (T + 133) * 1000}, "su_fin": {}})
        self.assertEqual(l[1]["x"], [["hl7", None, 0]])                             # compte sans passé
        self.assertEqual([x["g"] for x in s.lignes(T + 290)], ["officiel"])        # rien de neuf : seulement le battement

    def test_second_ordre_du_meme_compte_reconnu_a_son_decalage(self):
        s = suivi()
        deux(s, 132)
        s.reponse(demande(s), [ligne(7, "activated", 100, depart=100)], T + 133, {})
        morceau(s, 147)                                                             # 15 secondes après : un autre ordre
        morceau(s, 162)
        morceau(s, 177)
        self.assertEqual(demande(s), "a")
        s.reponse("a", [ligne(7, "activated", 100, depart=100), ligne(8, "activated", 145, depart=145, minutes=5)], T + 178, {})
        for k in range(3, 5):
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
        deux(s, 132, "petit", taille=1)
        deux(s, 133, "gros", taille=50)
        deux(s, 134, "gros pour son contrat", "HYPE", taille=20)
        self.assertEqual([demande(s) for _ in range(3)], ["gros pour son contrat", "gros", "petit"])

    def test_rythme(self):
        self.assertEqual([o.au_rythme(1000 * x) for x in (0, 1, 15, 27, 30, 33, 40, 61, 90, 150, 180)],
                         [False, False, False, True, True, True, False, True, True, True, False])

    def test_morceaux_sans_rythme(self):
        s = suivi()                                                                 # ordres à déclenchement, positions liquidées
        for seconde in (100, 101, 115, 140, 300, 520):
            morceau(s, seconde, taille=50)
        self.assertEqual(s.file, {})

    def test_premier_gros_morceau(self):
        s = suivi()
        morceau(s, 102)
        morceau(s, 102, "petit", "ETH")
        self.assertEqual([demande(s, UNE - 1), demande(s, UNE), demande(s, UNE + 1)], [None, "a", None])
        s.reponse("a", [], T + UNE, {})                                             # la bourse ne montre pas encore cet ordre : la seconde question le trouve
        self.assertEqual(demande(s, DEUX), "a")
        s.reponse("a", [ligne(7, "activated", 100, depart=100)], T + DEUX + .4, {})
        self.assertEqual(s.lignes(T + 120)[0]["su"], {"hl7": (T + DEUX) * 1000 + 400})
        morceau(s, 132)
        self.assertEqual((s.n["expliques"], s.file, s.silence), (1, {}, {}))

    def test_un_vieil_ordre_n_explique_pas_un_morceau_neuf(self):
        s = suivi()                                                                 # même contrat, même sens, même décalage dans la demi-minute, mais fini depuis longtemps
        vieux = [ligne(3, "finished", -7100, depart=-7400, minutes=5, fait="100", dollars="10000"), ligne(3, "activated", -7400, depart=-7400, minutes=5)]
        morceau(s, 102)
        s.reponse(demande(s, UNE), vieux, T + UNE, {})
        self.assertEqual(demande(s, DEUX), "a")
        s.reponse("a", [ligne(7, "activated", 100, depart=100)] + vieux, T + DEUX, {})
        self.assertEqual([x[6] for x in s.lignes(T + 120)[0]["x"]], ["hl7"])

    def test_premier_gros_morceau_trouve_du_premier_coup(self):
        s = suivi()
        morceau(s, 102)
        s.reponse(demande(s, UNE), [ligne(7, "activated", 100, depart=100)], T + UNE, {})
        self.assertIsNone(demande(s, DEUX))                                         # la seconde question ne sert plus

    def test_une_seule_question_pour_tous_les_contrats_d_un_compte(self):
        s = suivi()
        morceau(s, 102, taille=5)
        morceau(s, 102, coin="HYPE", taille=9)
        self.assertEqual([demande(s, UNE), demande(s, UNE)], ["a", None])
        s.reponse("a", [], T + UNE, {})
        self.assertEqual([demande(s, DEUX), demande(s, DEUX)], ["a", None])

    def test_premier_gros_morceau_sans_ordre(self):
        s = suivi()
        morceau(s, 102)
        s.reponse(demande(s, UNE), [], T + UNE, {})
        s.reponse(demande(s, DEUX), [], T + DEUX, {})
        self.assertEqual(list(s.silence.values()), [((T + 122) * 1000, 1)])
        morceau(s, 132)                                                             # le rythme y est : la question vaut encore la peine d'être posée
        self.assertEqual(demande(s, 132), "a")

    def test_les_plus_gros_d_abord(self):
        s = suivi()                                                                 # un premier morceau compte pour un tiers : souvent, ce n'est pas un ordre étalé
        morceau(s, 102, "liquidé", taille=500)
        morceau(s, 103, "liquidé aussi", taille=900)
        deux(s, 107, "petit ordre", "ETH")
        deux(s, 107, "gros ordre", taille=400)
        self.assertEqual([demande(s, 108) for _ in range(5)], ["gros ordre", "liquidé aussi", "liquidé", "petit ordre", None])
        self.assertIsNone(demande(s, 130))                                          # trop tard pour les secondes questions : le deuxième morceau dira tout
        self.assertEqual(s.sondes, [])
        deux(s, 137, "autre petit", "ETH")
        self.assertIsNone(s.suivant(T + 138, o.GROS))                               # presque tout le budget est pris : une petite question attend
        morceau(s, 140, "liquidé encore", taille=5)
        self.assertEqual([s.suivant(T + 144, o.GROS)[0], s.suivant(T + 144, o.GROS), s.suivant(T + 144)[0]], ["liquidé encore", None, "autre petit"])

    def test_petit_ordre_arrete(self):
        s = suivi()
        deux(s, 132, coin="ETH")
        s.reponse(demande(s), [ligne(7, "activated", 100, depart=100, coin="ETH")], T + 133, {})
        s.lignes(T + 140)
        s.muets(T + 180)
        self.assertEqual(s.file, {})                                                # 47 secondes de silence : normal
        s.muets(T + 210)
        self.assertEqual(demande(s), "a")
        s.reponse("a", [ligne(7, "terminated", 140, depart=100, coin="ETH", fait="0.1", dollars="10"), ligne(7, "activated", 100, depart=100, coin="ETH")], T + 211, {})
        l = s.lignes(T + 220)[0]
        self.assertEqual((l["fin"], l["su_fin"], s.ordres), (["hl7"], {"hl7": (T + 211) * 1000}, {}))

    def test_gros_ordre_verifie_au_premier_morceau_manquant(self):
        s, verifie = suivi(), []
        deux(s, 132)
        s.reponse(demande(s), [ligne(7, "activated", 100, depart=100)], T + 133, {})
        morceau(s, 162)

        def jusqu_a(debut, fin):
            for seconde in range(debut, fin):
                s.muets(T + seconde)
                if s.file:
                    verifie.append(seconde)
                    s.reponse(demande(s), [ligne(7, "activated", 100, depart=100)], T + seconde, {})
        jusqu_a(163, 700)
        self.assertEqual(verifie, [198, 209, 240, 331, 632])                        # 35 secondes après le dernier morceau, puis de moins en moins souvent
        morceau(s, 702)                                                             # il tournait bien : le compte repart de zéro
        verifie.clear()
        jusqu_a(703, 740)
        self.assertEqual(verifie, [738])

    def test_prix_a_lire_a_chaque_depart_et_a_chaque_arret(self):
        s = suivi()
        deux(s, 132)
        s.reponse(demande(s), [ligne(7, "activated", 100, depart=100), ligne(6, "terminated", 90, depart=50, fait="2", dollars="200"), ligne(6, "activated", 50, depart=50)],
                  T + 133, {})
        self.assertEqual(s.appris, [("hl7", "depart", "BTC")])                      # le 6 est déjà arrêté : personne ne le suivrait plus
        s.reponse("a", [ligne(7, "terminated", 160, depart=100), ligne(7, "activated", 100, depart=100)], T + 165, {})
        self.assertEqual(s.appris[1:], [("hl7", "arret", "BTC")])
        s.appris.insert(0, ("hl5", "depart", "#110002"))                            # une action : rien à comparer chez Lighter
        self.assertEqual((s.a_lire(1), s.appris), ([("hl7", "depart", "BTC")], []))

    def test_prix_sur_les_deux_bourses(self):
        def refus(coin):
            raise OSError
        with mock.patch.multiple(collecter, carnet500_hl={"BTC": [100.0, 99.9, 100.1]}.get, marche_lighter={"BTC": 1}.get, carnet500={1: [100.2, 100.1, 100.3]}.get):
            l = o.prix_vite("hl7", "depart", "BTC")
            self.assertGreater(l.pop("t"), T)
            self.assertEqual(l, {"g": "vite", "n": "hl7", "quoi": "depart", "x": "BTC", "hl": [100.0, 99.9, 100.1], "lighter": [100.2, 100.1, 100.3]})
            l = o.prix_vite("hl8", "arret", "HYPE")
            self.assertEqual((l["hl"], l["lighter"]), (None, None))                 # pas coté chez Lighter, carnet illisible chez Hyperliquid
            with mock.patch.object(collecter, "marche_lighter", refus):
                self.assertIsNone(o.prix_vite("hl9", "depart", "BTC")["lighter"])

    def test_ordre_fini_a_l_heure_sans_question(self):
        s = suivi()
        deux(s, 132)
        s.reponse(demande(s), [ligne(7, "activated", 100, depart=100, minutes=5)], T + 133, {})
        for k in range(2, 10):
            morceau(s, 102 + 30 * k)
        s.muets(T + 100 + 300 + 61)
        self.assertEqual((s.ordres, s.file), ({}, {}))
        self.assertEqual(s.lignes(T + 470)[0]["fin"], [])

    def test_petit_ordre_aux_morceaux_regroupes(self):
        s = suivi()                                                                 # 480 $ en 60 minutes : 4 $ par morceau, donc un échange toutes les 90 secondes
        morceau(s, 102, taille=0.12)
        morceau(s, 192, taille=0.12)
        s.reponse(demande(s), [ligne(7, "activated", 100, depart=100, taille="4.8")], T + 193, {})
        s.muets(T + 400)
        self.assertEqual(s.file, {})

    def test_ordre_ancien_suivi_sans_etre_annonce(self):
        s = suivi()
        deux(s, 132)
        s.reponse(demande(s), [ligne(7, "activated", -5390, depart=-5390, minutes=600)], T + 133, {})
        self.assertEqual([x["g"] for x in s.lignes(T + 140)], ["officiel"])        # déjà noté au tour précédent
        morceau(s, 162)
        self.assertEqual(s.n["expliques"], 1)

    def test_ordre_refuse_ou_en_attente_d_un_prix(self):
        s = suivi()
        deux(s, 132)
        s.reponse(demande(s), [ligne(7, "activated", 100, depart=100), ligne(5, "error", 53, depart=50), ligne(5, "activated", 50, depart=50),
                               ligne(6, "waitingForTrigger", 60, depart=60)], T + 133, {})
        self.assertEqual([x[6] for x in s.lignes(T + 140)[0]["x"]], ["hl7"])

    def test_echange_sans_ordre_etale(self):
        s = suivi()                                                                 # robot aux ordres à déclenchement, par hasard au même rythme
        deux(s, 132)
        s.reponse(demande(s, 133), [], T + 133, {})
        morceau(s, 150)
        self.assertEqual(s.file, {})                                                # pas de seconde question tout de suite
        morceau(s, 162)
        s.reponse(demande(s, 163), [], T + 163, {})
        morceau(s, 192)
        self.assertEqual(s.file, {})                                                # deux échecs : dix minutes de silence

    def test_apres_une_coupure(self):
        s = suivi()
        deux(s, 132)
        s.reponse(demande(s), [ligne(7, "activated", 100, depart=100)], T + 133, {})
        s.coupure(T + 170)
        s.muets(T + 200)
        self.assertEqual(s.file, {})

    def test_passe_du_compte(self):
        s = suivi()
        deux(s, 1032)
        passe = [ligne(1, "finished", 60, depart=0, minutes=5, fait="100", dollars="10000"), ligne(1, "activated", 0, depart=0, minutes=5),
                 ligne(2, "terminated", 90, depart=70, minutes=5, fait="50", dollars="5000"), ligne(2, "activated", 70, depart=70, minutes=5)]
        s.reponse(demande(s), [ligne(7, "activated", 1000, depart=1000)] + passe, T + 1033, {})
        self.assertIn(["hl7", 0.75, 2], s.lignes(T + 1040)[1]["x"])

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
        self.assertEqual(s.lignes(T + 110)[0], {"t": T + 110.0, "g": "etales", "x": [], "fin": ["hl3"], "su": {}, "su_fin": {"hl3": (T + 101) * 1000}})
        self.assertEqual([o.couple[0] for o in s.ordres.values()], ["e"])

    def test_vieux_ordres_sans_numero(self):
        s = suivi()                                                                 # vu le 26/12/2026 : avant octobre 2025, pas de twapId
        deux(s, 132)
        vieux = [{c: v for c, v in ligne(0, statut, -9e6, depart=-9e6, fait="100", dollars="10000").items() if c != "twapId"} for statut in ("activated", "finished")]
        s.reponse(demande(s), [ligne(7, "activated", 100, depart=100)] + vieux, T + 133, {})
        self.assertEqual(s.lignes(T + 140)[1]["x"], [["hl7", 1.0, 1]])              # ils comptent dans le passé du compte

    def test_reponse_illisible_pas_redemandee(self):
        s, prix = suivi(), {}
        deux(s, 132)
        deux(s, 132, "b", taille=0.1)
        self.assertEqual(o.question(s, prix, lire=lambda _, corps: {"BTC": "1"} if corps["type"] == "allMids" else [{}] * 40), 22)
        s.silence = {c: (1000 * (T + 133) + 600_000, n) for c, (_, n) in s.silence.items()}         # `question` date de maintenant, pas de T
        morceau(s, 162)
        self.assertEqual((s.n["fautes"], prix, [*s.file]), (1, {"BTC": "1"}, ["b"]))

    def test_bourse_muette(self):
        def lire(*_):
            raise OSError
        s = suivi()
        deux(s, 132, "a", taille=2)
        deux(s, 132, "b", taille=1)
        self.assertRaises(OSError, o.question, s, {}, lire=lire)
        self.assertEqual([demande(s), demande(s)], ["b", "a"])                      # la question ratée repasse après les autres

    def test_une_panne_ne_perd_pas_le_tour(self):
        essais, dernier = [], signal.getsignal(signal.SIGTERM)

        def tourner(fin, arret, dossier):
            essais.append(arret)
            arret.wait = lambda secondes: self.assertEqual(secondes, 20)            # sans attendre vraiment
            if len(essais) < 3:
                raise OSError("HTTP Error 429")
        with mock.patch.object(o, "tourner", tourner), contextlib.redirect_stdout(io.StringIO()):
            o.main(100, "nulle part")
        signal.signal(signal.SIGTERM, dernier)
        self.assertEqual(len(essais), 3)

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

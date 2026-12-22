"""Essais du moteur d'alertes : python3 tests/test_alertes.py (rien n'est envoyé, aucun accès réseau)."""
import json
import os
import sys
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import alertes  # noqa: E402
from alertes import Vigie, message  # noqa: E402

MIDI = datetime(2026, 12, 15, 12, 0, tzinfo=ZoneInfo("Europe/Paris")).timestamp()


def jouer(vigie, fin, minutes, prix_a, okx_a=None):
    """Joue `minutes` minutes qui se terminent à `fin` ; prix_a(i) rend les prix de la minute i."""
    out = []
    for i in range(minutes):
        t = fin - (minutes - 1 - i) * 60
        out += [(i, a) for a in vigie.examiner(t, prix_a(i), okx_a(i) if okx_a else None)]
    return out


class Essais(unittest.TestCase):
    def test_chute_lente_une_seule_alerte(self):
        n = 40 * 60   # -9 % en 40 h : jamais 4 % en 1 h
        r = jouer(Vigie(), MIDI, n, lambda i: {"BTC": 50000 * (1 - .09 * i / n)})
        self.assertEqual([(a.genre, a.niveau, a.sonore) for _, a in r], [("chute_48h", 8, True)])

    def test_prix_isole_faux_ignore(self):
        r = jouer(Vigie(), MIDI, 600, lambda i: {"BTC": 60000 if i == 300 else 50000})
        self.assertEqual(r, [])

    def test_faux_sommet_contredit_par_la_deuxieme_source(self):
        # Kraken affiche +10 % pendant 5 minutes, pas OKX : ni alerte de hausse, ni fausse chute ensuite
        r = jouer(Vigie(), MIDI, 600, lambda i: {"BNB": 495 if 300 <= i < 305 else 450}, lambda i: {"BNB": 450.2})
        self.assertEqual({a.genre for _, a in r}, {"ecart_sources"})
        self.assertFalse(any(a.telephone for _, a in r))

    def test_krach_une_seule_notification(self):
        base = {"BTC": 50000, "ETH": 1500, "BNB": 450, "SOL": 60}
        # tout perd 7 % en 10 min, puis se stabilise
        r = jouer(Vigie(), MIDI, 200, lambda i: {a: p * (1 - .07 * min(max(i - 100, 0), 10) / 10) for a, p in base.items()})
        par_minute = {}
        for i, a in r:
            par_minute.setdefault(i, []).append(a)
        sonneries = [i for i, l in par_minute.items() if message(l)[1] == "high"]
        self.assertEqual(len(sonneries), 1)
        self.assertEqual({a.actif for _, a in r if a.genre == "volatilite"}, set(base))
        self.assertEqual(len([a for _, a in r if a.genre == "volatilite"]), 4)

    def test_niveau_plus_grave_sonne_meme_la_nuit(self):
        nuit = datetime(2026, 12, 15, 3, 0, tzinfo=ZoneInfo("Europe/Paris")).timestamp()
        n = 5 * 60    # -13 % en 5 h, qui se termine à 3 h du matin
        r = jouer(Vigie(), nuit, n, lambda i: {"BNB": 450 * (1 - .13 * i / n)})
        chutes = [(a.niveau, a.sonore) for _, a in r if a.genre == "chute_48h"]
        self.assertEqual(chutes, [(8, False), (12, True)])

    def test_rearmement_apres_rebond(self):
        def prix(i):          # -9 %, retour au sommet, puis -9 % encore, sur 30 h
            x = i / 600
            return {"BTC": 50000 * (1 - .09 * (x if x < 1 else 2 - x if x < 2 else x - 2))}
        r = [a for _, a in jouer(Vigie(), MIDI, 1800, prix) if a.genre == "chute_48h"]
        self.assertEqual([a.niveau for a in r], [8, 8])

    def test_memoire_apres_un_relais(self):
        v, n = Vigie(), 2000
        def prix(i):
            return {"BTC": 50000 * (1 - .085 * min(i, 1000) / 1000)}
        r1 = jouer(v, MIDI, n, prix)
        w = Vigie(json.loads(json.dumps(v.etat())))
        for i in range(n):
            w.charger(MIDI - (n - 1 - i) * 60, prix(i))
        r2 = [a for k in range(1, 60) for a in w.examiner(MIDI + k * 60, prix(n))]
        self.assertEqual(([a.genre for _, a in r1], r2), (["chute_48h"], []))

    def test_dollar_decroche(self):
        r = jouer(Vigie(), MIDI, 30, lambda i: {"USDC": 1.0 if i < 10 else .985})
        self.assertEqual([(a.genre, a.sonore) for _, a in r], [("decrochage", True)])

    def test_hausse_silencieuse(self):
        r = jouer(Vigie(), MIDI, 200, lambda i: {"BTC": 50000 * (1 + .06 * min(max(i - 100, 0), 20) / 20)})
        self.assertEqual([(a.genre, a.sens, a.sonore) for _, a in r], [("volatilite", "hausse", False)])

    def test_contexte_dans_le_message(self):
        with open(os.path.join(os.path.dirname(alertes.__file__), "contexte_alertes.json"), encoding="utf-8") as f:
            v = Vigie(contexte=json.load(f))
        n = 40 * 60
        r = jouer(v, MIDI, n, lambda i: {"BNB": 450 * (1 - .09 * i / n)})
        texte, priorite = message([a for _, a in r])
        self.assertEqual(priorite, "high")
        self.assertIn("cas semblables", texte)
        print("\n" + texte)


if __name__ == "__main__":
    unittest.main()

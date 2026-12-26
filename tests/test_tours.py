"""Essais du relevé des tours « hausse ou baisse » de Lighter : python3 tests/test_tours.py (aucun accès réseau)."""
import asyncio
import contextlib
import gzip
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "flux"))
import collecter  # noqa: E402
import tours  # noqa: E402

T = 1_798_286_400


def tour(numero, serie="btc-updown-15m", debut=T, minutes=15):
    return {"tag": serie, "start_at": debut * 1000, "end_at": (debut + 60 * minutes) * 1000, "order_books": [{"market_id": numero}]}


def message(numero, quoi, ventes=(), achats=(), avant=0, apres=0):
    offres = lambda x: [{"price": str(p), "size": str(q)} for p, q in x]
    return {"type": f"{quoi}/order_book", "channel": f"order_book:{numero}",
            "order_book": {"asks": offres(ventes), "bids": offres(achats), "begin_nonce": avant, "nonce": apres}}


def carnets(*evenements, quand=T):
    c = tours.Carnets()
    c.apprendre(evenements or [tour(7)], quand)
    return c


class Tours(unittest.TestCase):
    def test_carnet_tenu_a_jour(self):
        c = carnets()
        self.assertIsNone(c.message(message(7, "subscribed", [(.54, 300), (.52, 9.5), (.6, 1), (.7, 1)], [(.40, 20), (.49, 250.7)], 5, 5)))
        self.assertEqual(c.photo(T + 1)["x"], {"BTC15": [T, [[.52, 9.5], [.54, 300], [.6, 1]], [[.49, 250], [.40, 20]]]})    # du meilleur au moins bon, trois au plus
        self.assertIsNone(c.message(message(7, "update", [(.52, 0), (.53, 40)], [(.49, 100)], 5, 9)))
        self.assertIsNone(c.message(message(7, "update", [], [(.40, "0.0000")], 9, 12)))                                      # une taille nulle retire l'offre
        self.assertEqual(c.photo(T + 2)["x"]["BTC15"], [T, [[.53, 40], [.54, 300], [.6, 1]], [[.49, 100]]])

    def test_message_perdu(self):
        c = carnets()
        self.assertIsNone(c.message(message(7, "update", [(.5, 1)], avant=3, apres=4)))         # rien reçu avant : la photo arrive
        self.assertEqual(c.photo(T)["x"], {})
        c.message(message(7, "subscribed", [(.5, 1)], avant=4, apres=4))
        self.assertEqual(c.message(message(7, "update", [(.5, 2)], avant=6, apres=7)), 7)       # le message de 4 à 6 manque : photo à redemander
        self.assertEqual((c.photo(T)["x"], c.n["ruptures"]), ({}, 1))                           # jamais un carnet faux
        c.message(message(7, "subscribed", [(.5, 3)], avant=8, apres=8))
        self.assertEqual(c.photo(T)["x"], {"BTC15": [T, [[.5, 3]], []]})

    def test_autres_messages(self):
        c = carnets()
        for m in ({"type": "ping"}, {"type": "connected", "session_id": "x"}, {"error": {"code": 30003}}, {"type": "unsubscribed", "channel": "order_book:7"}):
            self.assertIsNone(c.message(m))

    def test_tours_suivis(self):
        c = carnets(tour(7), tour(8, "eth-updown-1h", T - 1800, 60), tour(9, "btc-updown-15m", T + 900), tour(10, "nfl-winner"), quand=T)
        self.assertEqual([c.a_suivre(T + s) for s in (0, 879, 880, 899, 900, 1800)], [{7, 8}, {7, 8}, {7, 8, 9}, {7, 8, 9}, {8, 9}, set()])
        for n in (7, 8, 9):
            c.message(message(n, "subscribed", [(.5, n)]))
        self.assertEqual(sorted(c.photo(T + 890)["x"]), ["BTC15", "ETH60"])                      # le tour suivant est écouté d'avance, pas encore noté
        self.assertEqual(c.photo(T + 900)["x"]["BTC15"], [T + 900, [[.5, 9]], []])
        c.apprendre([], T + 900)
        self.assertEqual(sorted(c.tours), [8, 9])                                                 # un tour fini s'oublie

    def test_ecoute(self):
        """Abonnement, réponse à l'appel de la bourse, carnet redemandé après un message perdu, reprise après une coupure."""
        envoyes, sessions = [], []

        class Prise:
            def __init__(self):
                self.recus = ([message(7, "subscribed", [(.5, 1)], avant=1, apres=1), {"type": "ping"}, message(7, "update", avant=5, apres=6)]
                              if not sessions else [message(7, "subscribed", [(.5, 2)], avant=1, apres=1)])
                sessions.append(self)

            async def send(self, m):
                envoyes.append((len(sessions), json.loads(m)))

            async def recv(self):
                await reel(0)
                if self.recus:
                    return json.dumps(self.recus.pop(0))
                if len(sessions) == 1:
                    raise ConnectionError
                fini.set()
                await reel(60)

        @contextlib.asynccontextmanager
        async def connect(*a, **k):
            yield Prise()

        async def essai():
            tache = asyncio.create_task(tours.ecouter(c))
            await asyncio.wait_for(fini.wait(), 5)
            tache.cancel()

        def dormir(s):
            horloge[0] += s
            return reel(0)

        c, reel, fini, horloge = carnets(), asyncio.sleep, asyncio.Event(), [T + 5]
        with mock.patch.dict(sys.modules, websockets=types.SimpleNamespace(connect=connect)), mock.patch.object(tours.time, "time", lambda: horloge[0]), \
                mock.patch.object(tours.asyncio, "sleep", dormir):
            asyncio.run(essai())
        abonner, quitter = ({"type": quoi, "channel": "order_book/7"} for quoi in ("subscribe", "unsubscribe"))
        self.assertEqual(envoyes, [(1, abonner), (1, {"type": "pong"}), (1, quitter), (1, abonner), (2, abonner)])
        self.assertEqual((dict(c.n), c.photo(T + 9)["x"]["BTC15"][1]), ({"ruptures": 1, "coupures": 1}, [[.5, 2]]))

    def test_releve_et_fichier_a_part(self):
        async def liste(c):
            c.apprendre([tour(7, debut=int(tours.time.time()) - 5)], tours.time.time())
            c.message(message(7, "subscribed", [(.5, 1)]))
            c.n["fautes"] += 1

        async def rien(c):
            pass
        with tempfile.TemporaryDirectory() as d, mock.patch.multiple(tours, PAS=.1, lister=liste, ecouter=rien):
            asyncio.run(tours.relever(.55, d))
            noms = [os.path.join(r, f) for r, _, fs in os.walk(d) for f in fs]
            self.assertTrue(noms and all(n.endswith(".tours.jsonl.gz") for n in noms))
            lignes = [json.loads(l) for n in sorted(noms) for l in gzip.open(n, "rt")]
        self.assertGreaterEqual(len(lignes), 4)
        self.assertEqual({l["g"] for l in lignes[:-1]}, {"tours"})
        self.assertEqual(lignes[1]["x"]["BTC15"][1:], [[[.5, 1]], []])
        self.assertEqual({k: lignes[-1][k] for k in ("g", "coupures", "ruptures", "fautes")}, {"g": "tours_etat", "coupures": 0, "ruptures": 0, "fautes": 1})

    def test_liste_illisible(self):
        """La liste des tours en panne : compté, nouvel essai, et le programme ne s'arrête pas."""
        reponses, c, reel = [OSError(), {"events": [tour(7)]}], tours.Carnets(), asyncio.sleep

        def lire(url):
            r = reponses.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        async def essai():
            tache = asyncio.create_task(tours.lister(c))
            while not c.tours:
                await reel(.01)
            tache.cancel()
        with mock.patch.object(collecter, "lire", lire), mock.patch.object(tours.time, "time", lambda: T), mock.patch.object(tours.asyncio, "sleep", lambda s: reel(0 if s < 100 else 60)):
            asyncio.run(asyncio.wait_for(essai(), 5))
        self.assertEqual((list(c.tours), c.n["fautes"]), ([7], 1))


if __name__ == "__main__":
    unittest.main()
